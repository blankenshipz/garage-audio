"""The SBIR and bench reflection advisor: nulls, zones, coincidence, comb filter, absorbers, cuts, presets and command.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The expected numbers are
worked out here from the formulas, not taken from the module. Run it with
PYTHONPATH=. python3 -B tests/sbir_reflection_advisor.py.
"""
import ast
import contextlib
import dataclasses
import io
import itertools
import json
import math
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import sbir_reflection_advisor as sb

MODULE = ROOT / 'garage_audio/sbir_reflection_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '5', '', [5], {}, (1,), 1j, 10 ** 400, -10 ** 400)
NOT_NAMES = (0, 1, True, '', 'unknown', 'BARE_STEEL', [], ['concrete'], {}, NAN, b'concrete')
C20 = 331.3 * math.sqrt(293.15 / 273.15)
BENCH = {'speaker_height_m': 0.12, 'ear_height_m': 0.42, 'horizontal_distance_m': 0.80}
LOSSES = {'bare_steel': -0.5, 'concrete': -0.5, 'laminate': -1.0, 'hardwood': -1.0, 'plywood': -1.5,
          'rubber_mat': -4.5, 'padded_felt': -8.0, 'angled_absorber': -12.0}
STATUS = {'flush-wall-with-sub-pass': 'PASS', 'mid-bass-wall-null-warn': 'WARN', 'coincident-corner-null-fail': 'FAIL',
          'bare-steel-workbench-comb-fail': 'FAIL', 'angled-stands-front-edge-pass': 'PASS',
          'cold-garage-front-wall-warn': 'WARN'}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs',
               'speed_of_sound_mps', 'critical_band_hz', 'crossover_overlap_hz', 'boundaries', 'coincident_groups',
               'bench', 'eq', 'findings', 'recommendations', 'warnings', 'violations', 'not_judged', 'assumptions',
               'safety_note'}
CUT = {'type': 'Peaking', 'freq_hz': 180.0, 'q': 2.0, 'gain_db': -3.0}
SHELF = {'type': 'Lowshelf', 'freq_hz': 180.0, 'q': 0.7, 'gain_db': -3.0}


def audit(preset=None, **values):
    return sb.audit_reflections(preset, **values)


def with_sub(**values):
    return sb.audit_reflections(**{'sub_crossover_hz': 80, **values})


def zone(distance, crossover=80, **values):
    return audit(front_wall_m=distance, sub_crossover_hz=crossover, **values).boundaries[0].zone


def level_bench(level_db, delay_ms=2.0, surface='bare_steel'):
    """A bench whose reflection has this level, by the ratio of the distances."""
    delta = delay_ms / 1000 * C20
    return {'path_diff_m': delta, 'surface': surface,
            'direct_distance_m': delta / (10 ** ((LOSSES[surface] - level_db) / 20) - 1)}


class Case(unittest.TestCase):
    def codes(self, report):
        return [(item.code, item.severity) for item in report.findings]

    def has(self, report, code, severity):
        self.assertIn((code, severity), self.codes(report))

    def lacks(self, report, *codes):
        self.assertFalse(set(codes) & {code for code, _ in self.codes(report)}, self.codes(report))

    def refused(self, start, function, *args, code=None, **kwargs):
        with self.assertRaises(ValueError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, sb.SbirReflectionAdvisorError)
        self.assertTrue(str(caught.exception).startswith(start), caught.exception)
        if code is not None:
            self.assertEqual(caught.exception.code, code)
        return caught.exception


class SpeedOfSoundTests(Case):
    def test_standard(self):
        self.assertAlmostEqual(sb.speed_of_sound(20), 343.2, 1)

    def test_default_is_20_c(self):
        self.assertEqual(sb.speed_of_sound(), sb.speed_of_sound(20.0))

    def test_freezing(self):
        self.assertAlmostEqual(sb.speed_of_sound(0), 331.3)

    def test_cold(self):
        self.assertAlmostEqual(sb.speed_of_sound(-20), 331.3 * math.sqrt(253.15 / 273.15))

    def test_hot(self):
        self.assertAlmostEqual(sb.speed_of_sound(50), 331.3 * math.sqrt(323.15 / 273.15))

    def test_close_to_the_linear_formula(self):
        for air in range(-20, 31, 5):           # the linear one is only an approximation near 0 C
            self.assertAlmostEqual(sb.speed_of_sound(air), 331.3 + 0.606 * air, delta=0.5)

    def test_rises_with_the_temperature(self):
        speeds = [sb.speed_of_sound(air) for air in range(-40, 61)]
        self.assertEqual(speeds, sorted(set(speeds)))

    def test_bounds_are_allowed(self):
        for air in (-40, 60):
            self.assertGreater(sb.speed_of_sound(air), 300)

    def test_beyond_the_bounds(self):
        for air in (-40.01, 60.01, -273.15, -300, 1000):
            self.refused('temperature_c:', sb.speed_of_sound, air)

    def test_not_a_number(self):
        for value in (*NOT_NUMBERS, None):
            self.refused('temperature_c:', sb.speed_of_sound, value)

    def test_report_has_it(self):
        self.assertAlmostEqual(audit(front_wall_m=1, temperature_c=5).speed_of_sound_mps, sb.speed_of_sound(5))


class NullMathTests(Case):
    def test_first_null_at_1_m(self):
        self.assertAlmostEqual(sb.quarter_wave_nulls_hz(1.0)[0], C20 / 4)

    def test_first_null_at_85_cm_is_about_101_hz(self):
        self.assertAlmostEqual(sb.quarter_wave_nulls_hz(0.85)[0], 100.9, 1)

    def test_odd_harmonics(self):
        first, third, fifth = sb.quarter_wave_nulls_hz(0.7)
        self.assertAlmostEqual(third, 3 * first)
        self.assertAlmostEqual(fifth, 5 * first)

    def test_more_harmonics(self):
        nulls = sb.quarter_wave_nulls_hz(2.0, count=6)
        self.assertEqual([round(null / nulls[0]) for null in nulls], [1, 3, 5, 7, 9, 11])

    def test_first_peak_is_twice_the_null(self):
        self.assertAlmostEqual(sb.half_wave_peaks_hz(0.9)[0], 2 * sb.quarter_wave_nulls_hz(0.9)[0])

    def test_peaks_are_multiples(self):
        peaks = sb.half_wave_peaks_hz(1.3, count=4)
        for order, peak in enumerate(peaks, 1):
            self.assertAlmostEqual(peak, order * C20 / 2.6)

    def test_nulls_cancel_and_peaks_add_up(self):
        """|1 + exp(-j k 2 d)| is 0 at every null and 2 at every peak."""
        def total(frequency):
            phase = 2 * math.pi * frequency / C20 * 2 * 0.77
            return math.hypot(1 + math.cos(phase), math.sin(phase))
        for null in sb.quarter_wave_nulls_hz(0.77):
            self.assertAlmostEqual(total(null), 0)
        for peak in sb.half_wave_peaks_hz(0.77):
            self.assertAlmostEqual(total(peak), 2)

    def test_double_distance_is_half_the_null(self):
        self.assertAlmostEqual(sb.quarter_wave_nulls_hz(0.5)[0], 2 * sb.quarter_wave_nulls_hz(1.0)[0])

    def test_cold_air_lowers_nulls_and_peaks(self):
        self.assertLess(sb.quarter_wave_nulls_hz(1, 0)[0], sb.quarter_wave_nulls_hz(1, 20)[0])
        self.assertLess(sb.half_wave_peaks_hz(1, 0)[0], sb.half_wave_peaks_hz(1, 20)[0])

    def test_distance_for_a_null_is_the_inverse(self):
        for distance in (0.02, 0.3, 1.43, 30):
            null = sb.quarter_wave_nulls_hz(distance, 7)[0]
            self.assertAlmostEqual(sb.distance_for_null_m(null, 7), distance)

    def test_distance_for_an_80_hz_null(self):
        self.assertAlmostEqual(sb.distance_for_null_m(80), C20 / 320)

    def test_invalid_distance(self):
        for value in (*NOT_NUMBERS, None, 0, -1, 0.019, 30.1):
            self.refused('distance_m:', sb.quarter_wave_nulls_hz, value)
            self.refused('distance_m:', sb.half_wave_peaks_hz, value)

    def test_invalid_count(self):
        for value in (0, -1, 101, 1.0, True, None, '3', NAN):
            self.refused('count:', sb.quarter_wave_nulls_hz, 1.0, count=value)
            self.refused('count:', sb.half_wave_peaks_hz, 1.0, count=value)
            self.refused('count:', sb.comb_notches_hz, 1.0, count=value)

    def test_invalid_null(self):
        for value in (*NOT_NUMBERS, None, 0, -80):
            self.refused('null_hz:', sb.distance_for_null_m, value)

    def test_report_of_one_boundary(self):
        item = audit(front_wall_m=0.8, temperature_c=10).boundaries[0]
        speed = sb.speed_of_sound(10)
        self.assertEqual((item.boundary, item.distance_m), ('front_wall', 0.8))
        self.assertAlmostEqual(item.first_null_hz, speed / 3.2)
        self.assertAlmostEqual(item.first_null_at_20c_hz, C20 / 3.2)
        self.assertEqual(item.nulls_hz, sb.quarter_wave_nulls_hz(0.8, 10))
        self.assertEqual(item.peaks_hz, sb.half_wave_peaks_hz(0.8, 10))

    def test_report_of_all_boundaries_in_order(self):
        report = audit(ceiling_m=1.7, floor_m=1.1, side_wall_m=0.7, front_wall_m=0.4)
        self.assertEqual([item.boundary for item in report.boundaries], ['front_wall', 'side_wall', 'floor', 'ceiling'])
        for item, distance in zip(report.boundaries, (0.4, 0.7, 1.1, 1.7)):
            self.assertAlmostEqual(item.first_null_hz, C20 / 4 / distance)

    def test_any_boundary_alone_is_enough(self):
        for name in sb.BOUNDARIES:
            self.assertEqual(len(audit(**{name: 1.0}).boundaries), 1)


class ZoneTests(Case):
    def test_flush(self):
        for distance in (0.02, 0.1, 0.25, 0.30):
            self.assertEqual(zone(distance), 'flush')

    def test_just_not_flush(self):
        self.assertEqual(zone(0.301), 'mid_bass')

    def test_flush_passes_without_a_subwoofer(self):
        self.assertEqual(zone(0.30, None), 'flush')

    def test_flush_in_cold_air(self):
        self.assertEqual(zone(0.30, temperature_c=-40), 'flush')

    def test_flush_null_never_reaches_a_crossover_overlap(self):
        lowest = sb.quarter_wave_nulls_hz(sb.FLUSH_M, sb.LIMITS['temperature_c'][0])[0]
        self.assertGreater(lowest, sb.LIMITS['sub_crossover_hz'][1] * (1 + sb.CROSSOVER_OVERLAP))

    def test_mid_bass(self):
        for distance in (0.4, 0.6, 0.85):
            self.assertEqual(zone(distance), 'mid_bass')

    def test_crossover_overlap(self):
        for distance in (0.9, 1.07, 1.2, 1.4):
            self.assertEqual(zone(distance), 'crossover_overlap')

    def test_overlap_limits_are_inclusive(self):
        for factor in (0.75, 1.25):
            self.assertEqual(zone(sb.distance_for_null_m(80 * factor)), 'crossover_overlap')

    def test_just_above_the_overlap(self):
        self.assertEqual(zone(sb.distance_for_null_m(100.01)), 'mid_bass')

    def test_just_below_the_overlap(self):
        self.assertEqual(zone(sb.distance_for_null_m(59.99)), 'pulled_out')

    def test_pulled_out(self):
        for distance in (1.5, 2.2, 5, 30):
            self.assertEqual(zone(distance), 'pulled_out')

    def test_without_a_subwoofer_60_hz_is_the_limit(self):
        self.assertEqual(zone(sb.distance_for_null_m(60), None), 'mid_bass')
        self.assertEqual(zone(sb.distance_for_null_m(59.99), None), 'pulled_out')

    def test_300_hz_is_still_critical(self):
        self.assertEqual(zone(sb.distance_for_null_m(300, 60), temperature_c=60), 'mid_bass')

    def test_above_the_mid_bass_in_hot_air(self):
        self.assertEqual(zone(0.301, temperature_c=60), 'above_mid_bass')

    def test_above_the_mid_bass_passes(self):
        report = with_sub(front_wall_m=0.301, temperature_c=60)
        self.has(report, 'NULL_ABOVE_MID_BASS', 'PASS')
        self.assertEqual(report.status, 'PASS')

    def test_a_high_crossover_takes_a_null_away(self):
        self.assertEqual((zone(1.0, 80), zone(1.0, 120)), ('crossover_overlap', 'pulled_out'))

    def test_a_low_crossover_keeps_the_60_hz_limit(self):
        self.assertEqual(zone(sb.distance_for_null_m(55), 40), 'pulled_out')
        self.assertEqual(zone(sb.distance_for_null_m(61), 40), 'mid_bass')
        self.assertEqual(zone(sb.distance_for_null_m(45), 40), 'crossover_overlap')

    def test_critical_flag(self):
        for distance, critical in ((0.2, False), (0.7, True), (1.1, True), (2, False)):
            self.assertIs(with_sub(front_wall_m=distance).boundaries[0].critical, critical)

    def test_bands_in_the_report(self):
        report = with_sub(front_wall_m=1).to_dict()
        self.assertEqual((report['critical_band_hz'], report['crossover_overlap_hz']), ([80, 300], [60, 100]))

    def test_bands_without_a_subwoofer(self):
        report = audit(front_wall_m=1).to_dict()
        self.assertEqual((report['critical_band_hz'], report['crossover_overlap_hz']), ([60, 300], None))

    def test_mid_bass_warns(self):
        report = with_sub(front_wall_m=0.6)
        self.has(report, 'NULL_IN_MID_BASS', 'WARN')
        self.assertEqual((report.status, report.ok), ('WARN', True))

    def test_overlap_warns(self):
        self.has(with_sub(front_wall_m=1.1), 'NULL_AT_CROSSOVER', 'WARN')

    def test_flush_finding_passes(self):
        report = with_sub(front_wall_m=0.2)
        self.assertEqual(self.codes(report), [('FLUSH_PLACEMENT', 'PASS')])

    def test_pulled_out_passes_and_names_the_third_harmonic(self):
        report = with_sub(front_wall_m=2)
        self.has(report, 'NULL_BELOW_BAND', 'PASS')
        self.assertIn('129 Hz', report.findings[0].message)

    def test_a_low_null_off_to_the_side_is_not_promised(self):
        """A floor null that is far below the band by the formula is in the mid-bass at a normal seat."""
        delta = math.hypot(3, 1.5 + 1.2) - math.hypot(3, 1.5 - 1.2)     # floor 1.5 m, ears 1.2 m, seat 3 m away
        self.assertTrue(80 < C20 / 2 / delta < 300)
        for name in ('side_wall_m', 'floor_m', 'ceiling_m'):
            report = with_sub(**{name: 1.5})
            self.has(report, 'NULL_BELOW_BAND', 'PASS')
            self.assertIn('the real null is higher', report.findings[0].message)
            self.assertIn('the real null is higher', with_sub(**{name: 0.85}).recommendations()[0])
        self.assertNotIn('the real null', with_sub(front_wall_m=1.5).findings[0].message)
        self.assertNotIn('the real null', with_sub(front_wall_m=0.85).recommendations()[0])
        self.assertIn('can still be in it', sb.ASSUMPTIONS[0])

    def test_two_critical_boundaries_warn_twice(self):
        report = with_sub(front_wall_m=0.5, side_wall_m=0.8)
        self.assertEqual([severity for _, severity in self.codes(report)], ['WARN', 'WARN', 'PASS'])

    def test_one_critical_among_good_ones(self):
        self.assertEqual(with_sub(front_wall_m=0.2, side_wall_m=0.8, floor_m=1.6).status, 'WARN')

    def test_cold_air_can_move_a_null_into_the_overlap(self):
        self.assertEqual((zone(0.84), zone(0.84, temperature_c=0)), ('mid_bass', 'crossover_overlap'))

    def test_cold_air_can_clear_and_hot_air_can_bring_back_a_null(self):
        self.assertEqual(zone(1.40, temperature_c=0), 'pulled_out')
        self.assertEqual(zone(1.40, temperature_c=35), 'crossover_overlap')

    def test_the_message_compares_with_20_c_only_if_it_matters(self):
        self.assertIn('at 20 C', with_sub(front_wall_m=0.84, temperature_c=0).findings[0].message)
        self.assertNotIn('at 20 C', with_sub(front_wall_m=0.84, temperature_c=18).findings[0].message)


class PlacementAdviceTests(Case):
    def test_pullout_distance_for_80_hz(self):
        self.assertAlmostEqual(with_sub(front_wall_m=0.85).boundaries[0].pullout_distance_m, 1.44)

    def test_pullout_distance_without_a_subwoofer(self):
        self.assertAlmostEqual(audit(front_wall_m=0.85).boundaries[0].pullout_distance_m, 1.44)

    def test_pullout_distance_is_shorter_for_a_higher_crossover(self):
        self.assertAlmostEqual(audit(front_wall_m=0.85, sub_crossover_hz=120).boundaries[0].pullout_distance_m, 0.96)

    def test_following_the_pullout_advice_always_passes(self):
        for air, crossover in itertools.product((-40, -7, 0, 20, 33, 60), (None, 40, 63, 80, 100, 137, 200)):
            place = {'sub_crossover_hz': crossover, 'temperature_c': air}
            distance = audit(front_wall_m=1, **place).boundaries[0].pullout_distance_m
            for further in (0, 0.5, 3):
                self.assertEqual(audit(front_wall_m=distance + further, **place).status, 'PASS', (place, distance))

    def test_following_the_flush_advice_always_passes(self):
        for air, crossover in itertools.product((-40, 20, 60), (None, 40, 80, 200)):
            self.assertEqual(audit(front_wall_m=0.30, sub_crossover_hz=crossover, temperature_c=air).status, 'PASS')

    def test_advice_names_both_distances(self):
        text = with_sub(front_wall_m=0.85).recommendations()[0]
        self.assertIn('0.30 m or less from the front wall', text)
        self.assertIn('1.44 m or more', text)

    def test_advice_for_a_wall_is_to_move(self):
        self.assertTrue(with_sub(side_wall_m=0.85).recommendations()[0].startswith('Move the speaker'))

    def test_advice_for_floor_and_ceiling_is_the_height(self):
        for name in ('floor_m', 'ceiling_m'):
            self.assertTrue(with_sub(**{name: 0.85}).recommendations()[0].startswith('Change the height'))

    def test_crossover_advice_works(self):
        for distance in (0.96, 1.0, 1.2, 1.4):
            text = with_sub(front_wall_m=distance).recommendations()[0]
            crossover = float(re.search(r'raise the crossover to (\d+) Hz', text)[1])
            self.assertLessEqual(crossover, 120)
            self.assertEqual(audit(front_wall_m=distance, sub_crossover_hz=crossover).status, 'PASS')

    def test_no_crossover_advice_above_120_hz(self):
        self.assertNotIn('raise the crossover', with_sub(front_wall_m=0.85).recommendations()[0])

    def test_advice_to_add_a_subwoofer(self):
        text = audit(front_wall_m=1.2).recommendations()[0]
        crossover = float(re.search(r'add a subwoofer with a crossover at (\d+) Hz', text)[1])
        self.assertEqual(audit(front_wall_m=1.2, sub_crossover_hz=crossover).status, 'PASS')

    def test_advice_never_boosts(self):
        self.assertIn('Never boost the null.', with_sub(front_wall_m=0.85).recommendations()[0])

    def test_no_advice_for_a_pass(self):
        self.assertEqual(with_sub(front_wall_m=0.2).recommendations(), ())


class AbsorberTests(Case):
    def test_quarter_wave_thickness(self):
        self.assertAlmostEqual(sb.absorber_for_null(200).quarter_wave_thickness_m, C20 / 800)

    def test_panel_and_gap_are_an_eighth_each(self):
        absorber = sb.absorber_for_null(200)
        self.assertAlmostEqual(absorber.spaced_panel_m, C20 / 1600)
        self.assertAlmostEqual(absorber.spaced_air_gap_m, C20 / 1600)

    def test_panel_and_gap_reach_a_quarter_wave(self):
        absorber = sb.absorber_for_null(137, -5)
        self.assertAlmostEqual(absorber.spaced_panel_m + absorber.spaced_air_gap_m, absorber.quarter_wave_thickness_m)

    def test_depth_at_the_null_is_the_distance(self):
        for distance in (0.4, 0.85, 2):
            item = audit(front_wall_m=distance, temperature_c=3).boundaries[0]
            self.assertAlmostEqual(item.absorber.quarter_wave_thickness_m, distance)

    def test_practical_from_120_hz(self):
        self.assertTrue(sb.absorber_for_null(120).practical)

    def test_not_practical_below_120_hz(self):
        for null in (119.9, 100, 40):
            self.assertFalse(sb.absorber_for_null(null).practical)

    def test_colder_air_needs_less_depth(self):
        self.assertLess(sb.absorber_for_null(200, -20).quarter_wave_thickness_m,
                        sb.absorber_for_null(200, 40).quarter_wave_thickness_m)

    def test_low_null_warns_about_thin_foam(self):
        text = with_sub(front_wall_m=0.85).recommendations()[0]
        self.assertIn('not practical below 120 Hz', text)
        self.assertIn('thin foam does nothing', text)

    def test_higher_null_names_both_builds(self):
        text = with_sub(front_wall_m=0.5).recommendations()[0]
        self.assertIn('0.50 m of porous material, or 0.25 m with an air gap of 0.25 m', text)
        self.assertNotIn('foam', text)

    def test_invalid_null(self):
        for value in (*NOT_NUMBERS, 0, -1, None):
            self.refused('null_hz:', sb.absorber_for_null, value)

    def test_is_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            sb.absorber_for_null(200).practical = False


class CoincidenceTests(Case):
    def test_equal_distances(self):
        self.assertEqual(sb.coincident_groups({'a': 1, 'b': 1}), (('a', 'b'),))

    def test_exactly_15_percent(self):
        self.assertEqual(sb.coincident_groups({'a': 1.0, 'b': 0.85}), (('b', 'a'),))

    def test_15_percent_is_inclusive_at_any_scale(self):
        for hundredths in range(3, 3001):
            far = hundredths / 100
            self.assertEqual(len(sb.coincident_groups({'a': far, 'b': far * 0.85})), 1, far)
            self.assertEqual(sb.coincident_groups({'a': far, 'b': far * 0.8499}), (), far)

    def test_just_over_15_percent(self):
        self.assertEqual(sb.coincident_groups({'a': 1.0, 'b': 0.8499}), ())

    def test_the_longer_distance_is_the_reference(self):
        self.assertEqual(sb.coincident_groups({'a': 1.0, 'b': 1.17}), (('a', 'b'),))

    def test_three_together(self):
        self.assertEqual(sb.coincident_groups({'a': 1.0, 'b': 0.95, 'c': 0.9}), (('c', 'b', 'a'),))

    def test_a_chain_is_two_groups(self):
        self.assertEqual(sb.coincident_groups({'a': 1.0, 'b': 1.15, 'c': 1.3}), (('a', 'b'), ('b', 'c')))

    def test_two_separate_pairs(self):
        self.assertEqual(sb.coincident_groups({'a': 0.5, 'b': 2.0, 'c': 0.52, 'd': 2.1}), (('a', 'c'), ('b', 'd')))

    def test_groups_match_all_pairs(self):
        grid = (0.5, 0.58, 0.67, 0.8, 1.0)
        for values in itertools.product(grid, repeat=4):
            distances = dict(zip('abcd', values))
            pairs = {frozenset(pair) for group in sb.coincident_groups(distances)
                     for pair in itertools.combinations(group, 2)}
            wanted = {frozenset((one, two)) for one, two in itertools.combinations('abcd', 2)
                      if abs(distances[one] - distances[two]) / max(distances[one], distances[two]) <= 0.15}
            self.assertEqual(pairs, wanted, distances)

    def test_none_and_one(self):
        self.assertEqual((sb.coincident_groups({}), sb.coincident_groups({'a': 1})), ((), ()))

    def test_invalid(self):
        self.refused('distances:', sb.coincident_groups, [1, 1])
        self.refused('distance_m:', sb.coincident_groups, {'a': 1, 'b': NAN})

    def test_two_critical_walls_fail(self):
        report = with_sub(front_wall_m=0.8, side_wall_m=0.85)
        self.has(report, 'COINCIDENT_MID_BASS_NULLS', 'FAIL')
        self.assertEqual((report.status, report.ok), ('FAIL', False))

    def test_three_critical_walls_are_one_group(self):
        report = with_sub(front_wall_m=0.8, side_wall_m=0.85, floor_m=0.82)
        self.assertEqual(len(report.coincident_groups), 1)
        self.assertEqual(report.coincident_groups[0].boundaries, ('front_wall', 'floor', 'side_wall'))
        self.assertIn('so 3 nulls stack up', report.to_dict()['violations'][0])

    def test_threshold_in_a_report(self):
        self.assertEqual(with_sub(front_wall_m=0.8, side_wall_m=0.68).status, 'FAIL')
        self.assertEqual(with_sub(front_wall_m=0.8, side_wall_m=0.67).status, 'WARN')

    def test_group_values(self):
        group = with_sub(front_wall_m=0.8, side_wall_m=0.72).coincident_groups[0]
        self.assertEqual(group.distances_m, (0.72, 0.8))
        self.assertAlmostEqual(group.spread, 0.1)
        self.assertAlmostEqual(group.first_nulls_hz[1], C20 / 3.2)

    def test_two_flush_surfaces_only_warn(self):
        report = with_sub(front_wall_m=0.2, side_wall_m=0.2)
        self.has(report, 'COINCIDENT_NULLS', 'WARN')
        self.assertEqual(report.status, 'WARN')

    def test_below_the_crossover_the_subwoofer_plays(self):
        report = with_sub(front_wall_m=2.0, side_wall_m=2.1)
        self.has(report, 'COINCIDENT_NULLS_BELOW_BAND', 'PASS')
        self.assertEqual(report.status, 'PASS')

    def test_stacked_nulls_below_the_band_name_the_next_ones(self):
        message = with_sub(front_wall_m=2.0, side_wall_m=2.1).findings[-1].message
        self.assertIn(f'at {3 * C20 / 8.4:.0f} to {3 * C20 / 8:.0f} Hz', message)

    def test_a_third_wall_that_is_not_critical_cannot_make_a_pair_fail(self):
        """Only 1.35 m is critical; 1.5 and 1.55 m are pulled out."""
        report = with_sub(front_wall_m=1.35, side_wall_m=1.5, floor_m=1.55)
        self.assertEqual([group.severity for group in report.coincident_groups], ['WARN'])
        self.assertEqual(report.status, 'WARN')

    def test_the_same_without_a_subwoofer_warns(self):
        self.has(audit(front_wall_m=2.0, side_wall_m=2.1), 'COINCIDENT_NULLS', 'WARN')

    def test_one_critical_and_one_pulled_out_warns(self):
        report = with_sub(front_wall_m=1.35, side_wall_m=1.5)
        self.has(report, 'COINCIDENT_NULLS', 'WARN')
        self.assertEqual(report.status, 'WARN')

    def test_staggered_passes(self):
        report = with_sub(front_wall_m=0.2, side_wall_m=1.6, floor_m=2.2)
        self.has(report, 'BOUNDARIES_STAGGERED', 'PASS')
        self.assertEqual((report.status, report.coincident_groups), ('PASS', ()))

    def test_one_boundary_is_not_judged(self):
        report = with_sub(front_wall_m=0.2)
        self.assertTrue(any(text.startswith('coincident_nulls:') for text in report.not_judged))
        self.lacks(report, 'BOUNDARIES_STAGGERED')

    def test_the_order_of_the_walls_does_not_matter(self):
        for one, two in itertools.permutations(sb.BOUNDARIES, 2):
            self.assertEqual(with_sub(**{one: 0.8, two: 0.85}).status, 'FAIL')

    def test_advice_is_an_asymmetric_ratio_and_comes_first(self):
        text = with_sub(front_wall_m=0.8, side_wall_m=0.85).recommendations()[0]
        self.assertIn('asymmetrically', text)
        self.assertIn('1.3 times', text)

    def test_the_advised_ratio_separates(self):
        self.assertEqual(sb.coincident_groups({'a': 1.0, 'b': 1.3, 'c': 1.69}), ())


class BenchGeometryTests(Case):
    def test_distances(self):
        direct, reflected, delta, _ = sb.bench_geometry(0.12, 0.42, 0.80)
        self.assertAlmostEqual(direct, math.hypot(0.8, 0.3))
        self.assertAlmostEqual(reflected, math.hypot(0.8, 0.54))
        self.assertAlmostEqual(delta, reflected - direct)

    def test_path_difference_for_many_places(self):
        for speaker, ear, across in itertools.product((0.01, 0.2, 3), (0.01, 0.5, 3), (0.1, 1, 10)):
            direct, reflected, delta, _ = sb.bench_geometry(speaker, ear, across)
            self.assertAlmostEqual(delta, reflected - direct, 12)
            self.assertGreater(delta, 0)

    def test_reflection_point_has_equal_angles(self):
        point = sb.bench_geometry(0.2, 0.5, 0.9)[3]
        self.assertAlmostEqual(0.2 / point, 0.5 / (0.9 - point))

    def test_reflection_point_gives_the_reflected_path(self):
        _, reflected, _, point = sb.bench_geometry(0.2, 0.5, 0.9)
        self.assertAlmostEqual(math.hypot(point, 0.2) + math.hypot(0.9 - point, 0.5), reflected)

    def test_equal_heights_reflect_half_way(self):
        self.assertAlmostEqual(sb.bench_geometry(0.4, 0.4, 1)[3], 0.5)

    def test_a_higher_speaker_has_a_longer_detour(self):
        self.assertGreater(sb.bench_geometry(0.3, 0.42, 0.8)[2], sb.bench_geometry(0.12, 0.42, 0.8)[2])

    def test_delay(self):
        self.assertAlmostEqual(sb.arrival_delay_ms(0.34321), 1.0, 4)

    def test_delay_is_longer_in_cold_air(self):
        self.assertGreater(sb.arrival_delay_ms(1, 0), sb.arrival_delay_ms(1, 20))

    def test_first_notch(self):
        self.assertAlmostEqual(sb.comb_notches_hz(0.1)[0], C20 / 0.2)

    def test_notches_are_odd_multiples(self):
        notches = sb.comb_notches_hz(0.25)
        self.assertEqual([round(notch / notches[0]) for notch in notches], [1, 3, 5, 7, 9])

    def test_spacing_is_the_difference_of_the_notches(self):
        bench = audit(**BENCH).bench
        self.assertAlmostEqual(bench.notch_spacing_hz, bench.notches_hz[1] - bench.notches_hz[0])
        self.assertAlmostEqual(bench.notch_spacing_hz, C20 / bench.path_diff_m)

    def test_level_without_a_loss(self):
        self.assertAlmostEqual(sb.reflected_to_direct_db(1, 2), -6.0206, 4)

    def test_level_with_a_loss(self):
        self.assertAlmostEqual(sb.reflected_to_direct_db(1, 2, -4.5), -10.5206, 4)

    def test_level_of_equal_paths(self):
        self.assertEqual(sb.reflected_to_direct_db(1, 1), 0)

    def test_a_reflection_cannot_be_shorter(self):
        self.refused('reflected_distance_m:', sb.reflected_to_direct_db, 2, 1)

    def test_a_surface_cannot_amplify(self):
        for value in (0.1, 6, *NOT_NUMBERS):
            self.refused('surface_loss_db:', sb.reflected_to_direct_db, 1, 2, value)

    def test_invalid_heights_and_distances(self):
        for index, name in enumerate(BENCH):
            for value in (*NOT_NUMBERS, None, 0, -0.1, 100):
                args = list(BENCH.values())
                args[index] = value
                self.refused(name + ':', sb.bench_geometry, *args)

    def test_invalid_path_difference(self):
        for value in (*NOT_NUMBERS, None, 0, -0.1):
            self.refused('path_diff_m:', sb.arrival_delay_ms, value)
            self.refused('path_diff_m:', sb.comb_notches_hz, value)

    def test_all_corners_of_the_limits_can_be_audited(self):
        for corner in itertools.product(*(sb.LIMITS[name][:2] for name in BENCH), (-40, 60)):
            report = audit(**dict(zip((*BENCH, 'temperature_c'), corner)))
            json.dumps(report.to_dict(), allow_nan=False)
        directs = (*sb.LIMITS['direct_distance_m'][:2], None)
        for delta, direct in itertools.product(sb.LIMITS['path_diff_m'][:2], directs):
            json.dumps(audit(path_diff_m=delta, direct_distance_m=direct).to_dict(), allow_nan=False)


class BenchReportTests(Case):
    def test_steel_bench(self):
        bench = audit(**BENCH, surface='bare_steel').bench
        delta = math.hypot(0.8, 0.54) - math.hypot(0.8, 0.3)
        self.assertAlmostEqual(bench.path_diff_m, delta)
        self.assertAlmostEqual(bench.delay_ms, 1000 * delta / C20)
        self.assertAlmostEqual(bench.first_notch_hz, C20 / 2 / delta)
        self.assertAlmostEqual(bench.reflected_to_direct_db,
                               -20 * math.log10(math.hypot(0.8, 0.54) / math.hypot(0.8, 0.3)) - 0.5)
        self.assertEqual((bench.severity, bench.window), ('FAIL', 'very_early'))

    def test_notch_depth(self):
        bench = audit(**BENCH).bench
        self.assertAlmostEqual(bench.notch_depth_db,
                               20 * math.log10(1 - 10 ** (bench.reflected_to_direct_db / 20)))

    def test_bench_alone_is_enough(self):
        report = audit(**BENCH)
        self.assertEqual((report.boundaries, report.eq.suggestions), ((), ()))
        self.assertEqual(report.status, 'FAIL')

    def test_a_missing_surface_is_the_strongest_reflection(self):
        report = audit(**BENCH)
        self.assertEqual(report.bench.surface, 'bare_steel')
        self.assertEqual(report.bench.surface_loss_db, max(sb.SURFACES.values()))
        self.assertTrue(any(text.startswith('surface:') for text in report.not_judged))

    def test_a_stated_surface_is_not_listed(self):
        self.assertFalse(any(text.startswith('surface:') for text in audit(**BENCH, surface='concrete').not_judged))

    def test_path_difference_gives_the_same_as_the_geometry(self):
        direct, _, delta, _ = sb.bench_geometry(*BENCH.values())
        one, two = audit(**BENCH).bench, audit(path_diff_m=delta, direct_distance_m=direct).bench
        self.assertAlmostEqual(one.reflected_to_direct_db, two.reflected_to_direct_db)
        self.assertEqual((one.notches_hz, one.delay_ms, one.severity), (two.notches_hz, two.delay_ms, two.severity))

    def test_path_difference_alone_counts_only_the_surface(self):
        report = audit(path_diff_m=0.3, surface='rubber_mat')
        self.assertEqual(report.bench.reflected_to_direct_db, -4.5)
        self.assertIsNone(report.bench.reflected_distance_m)
        self.assertTrue(any(text.startswith('direct_distance:') for text in report.not_judged))

    def test_path_difference_has_no_reflection_point(self):
        report = audit(path_diff_m=0.3)
        self.assertIsNone(report.bench.reflection_point_m)
        self.assertIn('front edge of the bench, so that', report.recommendations()[0])

    def test_minus_6_db_fails(self):
        self.assertEqual(audit(**level_bench(-6)).status, 'FAIL')

    def test_below_minus_6_db_warns(self):
        report = audit(**level_bench(-6.01))
        self.has(report, 'BENCH_REFLECTION', 'WARN')
        self.assertEqual((report.status, report.ok), ('WARN', True))

    def test_minus_10_db_warns(self):
        self.assertEqual(audit(**level_bench(-10)).status, 'WARN')

    def test_below_minus_10_db_passes(self):
        report = audit(**level_bench(-10.01))
        self.has(report, 'BENCH_REFLECTION_WEAK', 'PASS')
        self.assertEqual(report.status, 'PASS')

    def test_windows(self):
        for delay, window in ((0.5, 'very_early'), (5, 'very_early'), (5.01, 'early'), (10, 'early'), (10.01, 'late')):
            self.assertEqual(audit(path_diff_m=delay / 1000 * C20).bench.window, window)

    def test_10_ms_still_fails(self):
        self.assertEqual(audit(**level_bench(-3, 10)).status, 'FAIL')

    def test_later_than_10_ms_is_not_a_comb_problem(self):
        report = audit(**level_bench(-3, 10.01))
        self.has(report, 'BENCH_REFLECTION_LATE', 'PASS')

    def test_a_comb_above_20_khz_passes(self):
        report = audit(path_diff_m=0.005)
        self.has(report, 'BENCH_COMB_INAUDIBLE', 'PASS')
        self.assertGreater(report.bench.first_notch_hz, 20000)

    def test_a_comb_just_below_20_khz_fails(self):
        self.assertEqual(audit(path_diff_m=C20 / 2 / 19999).status, 'FAIL')

    def test_no_bench_is_not_judged(self):
        report = with_sub(front_wall_m=0.2)
        self.assertIsNone(report.bench)
        self.assertTrue(any(text.startswith('workbench:') for text in report.not_judged))

    def test_advice_names_all_mitigations(self):
        text = audit(**BENCH).recommendations()[0]
        for part in ('isolation stand', 'tilt', 'front edge', 'cover the reflection point', 'cannot remove a comb'):
            self.assertIn(part, text)

    def test_advice_has_the_reflection_point(self):
        self.assertIn(f'less than {0.8 * 0.12 / 0.54:.2f} m in front', audit(**BENCH).recommendations()[0])

    def test_the_named_surfaces_pass(self):
        text = audit(**BENCH).recommendations()[0]
        named = re.search(r'Enough at this geometry: ([a-z, ]+)\.', text)[1].split(', ')
        for surface in LOSSES:
            passes = audit(**BENCH, surface=surface).status == 'PASS'
            self.assertEqual(passes, surface.replace('_', ' ') in named, surface)

    def test_bench_and_walls_are_judged_together(self):
        report = with_sub(front_wall_m=0.2, side_wall_m=1.6, **BENCH)
        self.assertEqual(report.status, 'FAIL')
        self.has(report, 'BOUNDARIES_STAGGERED', 'PASS')


class EqualizerTests(Case):
    def cuts(self, **values):
        return with_sub(**values).eq.suggestions

    def test_peak_cut_is_at_the_half_wave_peak(self):
        cut, = self.cuts(front_wall_m=0.85)
        self.assertEqual((cut.type, cut.gain_db, cut.boundaries), ('Peaking', -3.0, ('front_wall',)))
        self.assertAlmostEqual(cut.freq_hz, C20 / 1.7, 1)

    def test_shelf_for_a_flush_wall(self):
        cut, = self.cuts(front_wall_m=0.25)
        self.assertEqual((cut.type, cut.gain_db), ('Lowshelf', -3.0))
        self.assertAlmostEqual(cut.freq_hz, C20 / 2, 1)

    def test_shelf_corner_is_where_the_gain_is_3_db(self):
        phase = 2 * math.pi * self.cuts(front_wall_m=0.25)[0].freq_hz / C20 * 0.5
        self.assertAlmostEqual(20 * math.log10(math.hypot(1 + math.cos(phase), math.sin(phase))), 3.01, 2)

    def test_no_shelf_below_the_crossover(self):
        report = audit(front_wall_m=0.30, sub_crossover_hz=200)
        self.assertEqual(report.eq.suggestions, ())
        self.assertIn('143 Hz would only cut below 200 Hz', report.eq.skipped[0])
        self.assertEqual(list(report.to_dict()['eq']['camilladsp_filters']), ['sbir_limiter'])
        self.assertEqual(audit(front_wall_m=0.30, sub_crossover_hz=140).eq.suggestions[0].type, 'Lowshelf')

    def test_every_cut_is_in_the_band_of_the_speaker(self):
        for front, side, crossover, air in itertools.product((0.02, 0.2, 0.3, 0.7, 1.1), (0.25, 0.9, 1.6),
                                                             (None, 40, 80, 150, 200), (-40, 20, 60)):
            report = audit(front_wall_m=front, side_wall_m=side, sub_crossover_hz=crossover, temperature_c=air)
            sb.assert_cut_only(report.eq.suggestions, report.eq.limiter_dbfs)
            for cut in report.eq.suggestions:
                self.assertLess(cut.gain_db, 0)
                self.assertTrue(max(60, crossover or 0) - 0.1 <= cut.freq_hz <= 500, cut)

    def test_one_shelf_for_a_corner(self):
        cut, = self.cuts(front_wall_m=0.2, side_wall_m=0.3)
        self.assertEqual((cut.type, cut.gain_db, cut.boundaries), ('Lowshelf', -4.5, ('front_wall', 'side_wall')))

    def test_deepest_shelf_is_6_db(self):
        for more in ({}, {'ceiling_m': 0.29}):
            self.assertEqual(self.cuts(front_wall_m=0.2, side_wall_m=0.3, floor_m=0.25, **more)[0].gain_db, -6.0)

    def test_shelf_frequency_is_limited(self):
        self.assertEqual(self.cuts(front_wall_m=0.02)[0].freq_hz, 500)

    def test_coincident_peaks_share_one_cut(self):
        cut, = self.cuts(front_wall_m=0.8, side_wall_m=0.85)
        self.assertEqual((cut.gain_db, set(cut.boundaries)), (-4.5, {'front_wall', 'side_wall'}))
        self.assertAlmostEqual(cut.freq_hz, C20 / 2 / math.sqrt(0.8 * 0.85), 1)

    def test_no_cut_next_to_a_null_of_another_wall(self):
        report = with_sub(front_wall_m=1.0, side_wall_m=0.5)
        self.assertNotIn('front_wall', [name for cut in report.eq.suggestions for name in cut.boundaries])
        self.assertTrue(any('null of the side wall' in text for text in report.eq.skipped))

    def test_no_peak_cut_ever_hits_a_null(self):
        for values in itertools.product((0.2, 0.45, 0.7, 1.0), (0.5, 0.9, 1.4), (0.6, 1.2, 1.9)):
            report = with_sub(**dict(zip(sb.BOUNDARIES, values)))
            peaks = {item.boundary: item.peaks_hz[0] for item in report.boundaries}
            for cut in report.eq.suggestions:
                for name in cut.boundaries if cut.type == 'Peaking' else ():
                    for item in report.boundaries:
                        for null in item.nulls_hz:
                            self.assertGreater(abs(peaks[name] - null) / null, 0.10)

    def test_no_cut_below_the_crossover(self):
        report = with_sub(front_wall_m=2.5)
        self.assertEqual(report.eq.suggestions, ())
        self.assertIn('outside 80 to 500 Hz', report.eq.skipped[0])

    def test_no_cut_above_500_hz(self):
        self.assertEqual(self.cuts(front_wall_m=0.32), ())

    def test_nothing_is_ever_boosted(self):
        for values in itertools.product((0.05, 0.3, 0.6, 1.3), (0.2, 0.9, 2.0), (0.25, 1.0, 1.5), (None, 1.1)):
            for cut in with_sub(**dict(zip(sb.BOUNDARIES, values))).eq.suggestions:
                self.assertLess(cut.gain_db, 0)
                self.assertGreaterEqual(cut.gain_db, -6)

    def test_warnings_explain_why_a_null_is_not_boosted(self):
        text = ' '.join(audit(**BENCH).to_dict()['eq']['warnings'])
        for part in ('Never boost a quarter-wave null', 'headroom', 'excursion', 'distortion', 'still cancel'):
            self.assertIn(part, text)

    def test_filters_of_the_report(self):
        filters = with_sub(front_wall_m=0.85, limiter_dbfs=-3).to_dict()['eq']['camilladsp_filters']
        self.assertEqual(filters, {
            'sbir_cut_1': {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 201.9, 'q': 2.0, 'gain': -3.0}},
            'sbir_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -3.0, 'soft_clip': False}}})

    def test_the_limiter_is_there_without_a_cut(self):
        self.assertEqual(list(audit(**BENCH).to_dict()['eq']['camilladsp_filters']), ['sbir_limiter'])

    def test_filters_take_dicts(self):
        filters = sb.camilladsp_filters([CUT, SHELF], -2)
        self.assertEqual(list(filters), ['sbir_cut_1', 'sbir_cut_2', 'sbir_limiter'])
        self.assertEqual(filters['sbir_cut_2']['parameters']['type'], 'Lowshelf')

    def test_filters_refuse_a_boost(self):
        self.refused('suggestions[0]:', sb.camilladsp_filters, [{**CUT, 'gain_db': 1}])

    def test_the_audit_uses_the_guard(self):
        kept, sb.CUT_GAINS_DB = sb.CUT_GAINS_DB, (3.0, 3.0, 3.0)
        try:
            self.refused('suggestions[0]:', with_sub, front_wall_m=0.85, code='unsafe_filter')
        finally:
            sb.CUT_GAINS_DB = kept

    def test_limits_match_the_correction_limits(self):
        from garage_audio import audio_config
        peak, shelf = audio_config.EQ_LIMITS, audio_config.SHELF_LIMITS
        self.assertEqual(sb.FILTER_LIMITS, {
            'Peaking': {'freq_hz': peak['freq'], 'q': peak['q'], 'gain_db': peak['gain']},
            'Lowshelf': {'freq_hz': shelf['low_freq'], 'q': shelf['q'], 'gain_db': shelf['gain']}})


class CutOnlyGuardTests(Case):
    def bad(self, item, limiter=-1.0):
        return self.refused('suggestions[0]:', sb.assert_cut_only, [item], limiter, code='unsafe_filter')

    def test_accepts_cuts(self):
        self.assertEqual(sb.assert_cut_only([CUT, SHELF]), (CUT, SHELF))

    def test_accepts_a_dataclass(self):
        cut = sb.CutSuggestion(**CUT)
        self.assertEqual(sb.assert_cut_only((cut,)), (cut,))

    def test_accepts_nothing(self):
        self.assertEqual(sb.assert_cut_only([]), ())

    def test_accepts_0_db(self):
        sb.assert_cut_only([{**CUT, 'gain_db': 0}])

    def test_refuses_a_boost(self):
        for gain in (1e-9, 0.1, 3, 12):
            self.bad({**CUT, 'gain_db': gain})

    def test_refuses_a_boost_in_a_dataclass(self):
        self.bad(sb.CutSuggestion('Peaking', 100.0, 2.0, 3.0))

    def test_refuses_a_boost_after_a_cut(self):
        self.refused('suggestions[1]:', sb.assert_cut_only, [CUT, {**CUT, 'gain_db': 2}])

    def test_refuses_gains_that_are_no_numbers(self):
        for value in (*NOT_NUMBERS, None):
            self.bad({**CUT, 'gain_db': value})

    def test_refuses_frequencies_that_are_no_numbers(self):
        for value in (*NOT_NUMBERS, None, 0, -100):
            self.bad({**CUT, 'freq_hz': value})

    def test_refuses_q_that_is_no_number(self):
        for value in (*NOT_NUMBERS, None, 0, -1):
            self.bad({**CUT, 'q': value})

    def test_refuses_a_missing_value(self):
        for name in CUT:
            self.bad({key: value for key, value in CUT.items() if key != name})

    def test_refuses_a_shelf_that_overshoots(self):
        self.bad({**SHELF, 'q': 0.8})

    def test_refuses_a_cut_that_is_too_deep(self):
        self.bad({**CUT, 'gain_db': -12.1})

    def test_refuses_other_types(self):
        for kind in ('Highshelf', 'Gain', 'peaking', '', None, 1, [], ['Peaking']):
            self.bad({**CUT, 'type': kind})

    def test_refuses_other_objects(self):
        for item in (None, 3, 'Peaking', [CUT]):
            self.bad(item)

    def test_refuses_no_list(self):
        for value in (None, CUT, 'x', 1):
            self.refused('suggestions:', sb.assert_cut_only, value)

    def test_limiter_bounds(self):
        for value in (-12, -12.0, -6, -0.1):
            sb.assert_cut_only([CUT], value)

    def test_refuses_an_unsafe_limiter(self):
        for value in (-12.01, -0.09, 0, 1, None, *NOT_NUMBERS):
            self.refused('limiter_dbfs:', sb.assert_cut_only, [CUT], value)


class ValidationTests(Case):
    def test_nothing_given(self):
        self.refused('front_wall_m: is required', audit, code='missing_field')

    def test_only_general_values(self):
        self.refused('front_wall_m:', audit, temperature_c=20, sub_crossover_hz=80, code='missing_field')

    def test_unknown_argument(self):
        self.refused('rear_wall_m:', audit, rear_wall_m=1, code='unknown_field')

    def test_unknown_preset(self):
        for value in NOT_NAMES:
            self.refused('preset:', audit, value)

    def test_unknown_surface(self):
        for value in NOT_NAMES:
            self.refused('surface:', audit, **BENCH, surface=value)

    def test_incomplete_geometry(self):
        for count in (1, 2):
            for names in itertools.combinations(BENCH, count):
                missing = next(name for name in BENCH if name not in names)
                self.refused(missing + ': is required', audit, **{name: BENCH[name] for name in names},
                             code='missing_field')

    def test_incomplete_geometry_next_to_a_wall(self):
        self.refused('ear_height_m:', audit, front_wall_m=1, speaker_height_m=0.1, horizontal_distance_m=1)

    def test_both_kinds_of_bench(self):
        self.refused('path_diff_m:', audit, **BENCH, path_diff_m=0.1, code='conflict')

    def test_geometry_with_a_direct_distance(self):
        self.refused('direct_distance_m:', audit, **BENCH, direct_distance_m=1, code='conflict')

    def test_direct_distance_alone(self):
        self.refused('path_diff_m: is required', audit, front_wall_m=1, direct_distance_m=1, code='missing_field')

    def test_surface_without_a_bench(self):
        self.refused('speaker_height_m: is required', audit, front_wall_m=1, surface='concrete', code='missing_field')

    def test_limiter_bounds(self):
        for value in (-12, -0.1):
            self.assertEqual(audit(front_wall_m=1, limiter_dbfs=value).eq.limiter_dbfs, value)
        for value in (-12.1, -0.05, 0, 3):
            self.refused('limiter_dbfs:', audit, front_wall_m=1, limiter_dbfs=value)

    def test_crossover_bounds(self):
        for value in (40, 200):
            audit(front_wall_m=1, sub_crossover_hz=value)
        for value in (0, -80, 39.9, 200.1):
            self.refused('sub_crossover_hz:', audit, front_wall_m=1, sub_crossover_hz=value)

    def test_none_is_not_given(self):
        values = dict.fromkeys(field.name for field in dataclasses.fields(sb.ReflectionSetup))
        self.assertEqual(audit(**{**values, 'front_wall_m': 1}), audit(front_wall_m=1))

    def test_whole_numbers_are_fine(self):
        self.assertEqual(audit(front_wall_m=1), audit(front_wall_m=1.0))

    def test_the_setup_validates_itself(self):
        self.refused('front_wall_m:', sb.ReflectionSetup, front_wall_m=0)
        self.refused('temperature_c:', sb.ReflectionSetup, front_wall_m=1, temperature_c=None)

    def test_error_payload(self):
        error = self.refused('front_wall_m:', audit, front_wall_m=-1)
        self.assertEqual(sb.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})


def _add_validation_tests():
    """One test per numeric field, for values that are no numbers and for values out of range."""
    def make(name):
        def base():
            if name in BENCH:
                return dict(BENCH)
            return {'path_diff_m': 0.1} if name in ('path_diff_m', 'direct_distance_m') else {'side_wall_m': 1.0,
                                                                                               'front_wall_m': 0.2}

        def not_a_number(self):
            for value in NOT_NUMBERS:
                self.refused(name + ': must be a finite number', audit, **{**base(), name: value})

        def out_of_range(self):
            low, high, _ = sb.LIMITS[name]
            for value in (low - 1e-3 if low < 0 else low / 2, high + 1e-3, -1e6, 1e6):
                self.refused(name + ':', audit, **{**base(), name: value})

        def limits(self):
            for value in sb.LIMITS[name][:2]:
                self.assertEqual(getattr(audit(**{**base(), name: value}).setup, name), value)
        return not_a_number, out_of_range, limits

    for field in dataclasses.fields(sb.ReflectionSetup):
        if field.name in sb.LIMITS:
            for test in make(field.name):
                setattr(ValidationTests, f'test_{field.name}_{test.__name__}', test)


def _add_surface_tests():
    def make(surface, loss):
        def level(self):
            bench = audit(**BENCH, surface=surface).bench
            spreading = 20 * math.log10(math.hypot(0.8, 0.3) / math.hypot(0.8, 0.54))
            self.assertAlmostEqual(bench.reflected_to_direct_db, spreading + loss)
            self.assertEqual(bench.surface_loss_db, loss)

        def tier(self):
            total = 20 * math.log10(math.hypot(0.8, 0.3) / math.hypot(0.8, 0.54)) + loss
            wanted = 'FAIL' if total >= -6 else 'WARN' if total >= -10 else 'PASS'
            self.assertEqual(audit(**BENCH, surface=surface).status, wanted)
        return level, tier

    for surface, loss in LOSSES.items():
        for test in make(surface, loss):
            setattr(BenchReportTests, f'test_{surface}_{test.__name__}', test)


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(list(sb.PRESETS), list(STATUS))

    def test_names_end_with_their_status(self):
        for name in sb.PRESETS:
            self.assertEqual(audit(name).status.lower(), name.rsplit('-', 1)[1])

    def test_list_is_a_copy(self):
        sb.list_presets()['flush-wall-with-sub-pass']['front_wall_m'] = 9
        self.assertEqual(sb.PRESETS['flush-wall-with-sub-pass']['front_wall_m'], 0.20)

    def test_every_preset_has_a_description(self):
        for values in sb.list_presets().values():
            self.assertTrue(values['description'])

    def test_flush_wall(self):
        report = audit('flush-wall-with-sub-pass')
        self.assertLessEqual(report.setup.front_wall_m, 0.25)
        self.assertEqual([item.zone for item in report.boundaries], ['flush'] + 3 * ['pulled_out'])
        self.has(report, 'BOUNDARIES_STAGGERED', 'PASS')

    def test_mid_bass_wall(self):
        report = audit('mid-bass-wall-null-warn')
        self.assertAlmostEqual(report.boundaries[0].first_null_hz, 101, 0)
        self.has(report, 'NULL_IN_MID_BASS', 'WARN')

    def test_coincident_corner(self):
        report = audit('coincident-corner-null-fail')
        self.assertEqual(len(report.coincident_groups[0].boundaries), 3)
        self.has(report, 'COINCIDENT_MID_BASS_NULLS', 'FAIL')

    def test_steel_bench(self):
        report = audit('bare-steel-workbench-comb-fail')
        self.has(report, 'STRONG_BENCH_REFLECTION', 'FAIL')
        self.assertEqual([item.severity for item in report.findings].count('FAIL'), 1)
        self.assertAlmostEqual(report.bench.first_notch_hz, 1549, delta=1)

    def test_angled_stands(self):
        report = audit('angled-stands-front-edge-pass')
        self.has(report, 'BENCH_REFLECTION_WEAK', 'PASS')
        self.assertLess(report.bench.reflected_to_direct_db, -10)

    def test_cold_garage(self):
        report = audit('cold-garage-front-wall-warn')
        self.has(report, 'NULL_AT_CROSSOVER', 'WARN')
        self.assertLess(report.boundaries[0].first_null_hz, 100)
        self.assertGreater(report.boundaries[0].first_null_at_20c_hz, 100)

    def test_a_stated_value_replaces_the_one_of_the_preset(self):
        self.assertEqual(audit('mid-bass-wall-null-warn', front_wall_m=0.2).status, 'PASS')

    def test_none_keeps_the_value_of_the_preset(self):
        self.assertEqual(audit('mid-bass-wall-null-warn', front_wall_m=None), audit('mid-bass-wall-null-warn'))

    def test_a_path_difference_replaces_the_geometry(self):
        report = audit('bare-steel-workbench-comb-fail', path_diff_m=0.2, direct_distance_m=1)
        self.assertIsNone(report.setup.speaker_height_m)
        self.assertEqual((report.bench.path_diff_m, report.bench.surface), (0.2, 'bare_steel'))

    def test_a_better_surface_mends_the_bench(self):
        self.assertEqual(audit('bare-steel-workbench-comb-fail', surface='angled_absorber').status, 'PASS')


def _add_preset_tests():
    def make(name, status):
        def has_its_status(self):
            report = audit(name)
            self.assertEqual((report.status, report.ok, report.preset), (status, status != 'FAIL', name))

        def survives_json(self):
            report = audit(name).to_dict()
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

        def inputs_give_the_same_report(self):
            first = audit(name)
            again = audit(**json.loads(json.dumps(first.to_dict()['inputs'])))
            self.assertEqual(dataclasses.replace(first, preset=None), again)
        return has_its_status, survives_json, inputs_give_the_same_report

    for name, status in STATUS.items():
        for test in make(name, status):
            setattr(PresetTests, f"test_{name.replace('-', '_')}_{test.__name__}", test)


class ReportTests(Case):
    def test_keys(self):
        for values in (BENCH, {'front_wall_m': 1}):
            self.assertEqual(set(audit(**values).to_dict()), REPORT_KEYS)

    def test_nothing_is_applied(self):
        report = with_sub(front_wall_m=1).to_dict()
        self.assertEqual((report['applied'], report['live_sound_changed'], report['kind']),
                         (False, False, 'sbir_reflection'))

    def test_warnings_and_violations(self):
        report = audit('coincident-corner-null-fail').to_dict()
        self.assertEqual((len(report['warnings']), len(report['violations'])), (3, 1))

    def test_failures_come_first(self):
        report = audit('coincident-corner-null-fail').to_dict()
        failed = next(item for item in report['findings'] if item['severity'] == 'FAIL')
        self.assertEqual(report['recommendations'][0], failed['recommendation'])

    def test_missing_boundaries_are_not_judged(self):
        text = ' '.join(audit(front_wall_m=1).not_judged)
        for name in ('side_wall:', 'floor:', 'ceiling:', 'sub_crossover:'):
            self.assertIn(name, text)

    def test_a_full_setup_has_nothing_left(self):
        self.assertEqual(audit('flush-wall-with-sub-pass', **BENCH, surface='concrete').not_judged, ())

    def test_everything_is_frozen(self):
        report = audit('bare-steel-workbench-comb-fail')
        for item in (report, report.setup, report.boundaries[0], report.bench, report.eq, report.eq.suggestions[0],
                     report.findings[0], audit('coincident-corner-null-fail').coincident_groups[0]):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(item, dataclasses.fields(item)[0].name, None)

    def test_same_values_same_report(self):
        self.assertEqual(audit('mid-bass-wall-null-warn').to_dict(), audit('mid-bass-wall-null-warn').to_dict())

    def test_the_status_is_the_worst_finding(self):
        for front, side, surface in itertools.product((0.2, 0.8, 1.6), (0.22, 0.85, 2.5), LOSSES):
            report = with_sub(front_wall_m=front, side_wall_m=side, **BENCH, surface=surface)
            self.assertEqual(report.status, max((item.severity for item in report.findings),
                                                key=('PASS', 'WARN', 'FAIL').index))


class CommandLineTests(Case):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = sb.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def module(self, *argv):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.sbir_reflection_advisor', *argv], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)

    def test_exit_status_of_every_preset(self):
        for name, status in STATUS.items():
            code, out, err = self.run_main('--preset', name)
            self.assertEqual((code, err), (1 if status == 'FAIL' else 0, ''))
            self.assertTrue(out.startswith(f'Boundary and bench reflections: {status}\n'))

    def test_json_is_the_report(self):
        for name in STATUS:
            self.assertEqual(json.loads(self.run_main('--preset', name, '--json')[1]), audit(name).to_dict())

    def test_list_presets(self):
        code, out, err = self.run_main('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name in STATUS:
            self.assertIn(name, out)

    def test_list_presets_as_json(self):
        self.assertEqual(json.loads(self.run_main('--list-presets', '--json')[1]), sb.list_presets())

    def test_overrides(self):
        code, out, _ = self.run_main('--preset', 'mid-bass-wall-null-warn', '--front-wall-m', '0.2', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['status'], report['inputs']['front_wall_m']), (0, 'PASS', 0.2))

    def test_every_field_has_an_option(self):
        values = {'front_wall_m': 0.2, 'side_wall_m': 1.6, 'floor_m': 1.2, 'ceiling_m': 2.1, 'temperature_c': -5.0,
                  'sub_crossover_hz': 90.0, **BENCH, 'surface': 'plywood', 'limiter_dbfs': -4.0}
        for more, less in (({}, ()), ({'path_diff_m': 0.2, 'direct_distance_m': 1.1}, BENCH)):
            wanted = {name: value for name, value in {**values, **more}.items() if name not in less}
            argv = [part for name, value in wanted.items() for part in ('--' + name.replace('_', '-'), str(value))]
            inputs = json.loads(self.run_main(*argv, '--json')[1])['inputs']
            self.assertEqual({name: value for name, value in inputs.items() if value is not None}, wanted)

    def test_negative_temperature(self):
        out = self.run_main('--front-wall-m', '1', '--temperature-c', '-20')[1]
        self.assertIn('318.9 m/s at -20 C', out)

    def test_text_shows_all_parts(self):
        out = self.run_main('--preset', 'bare-steel-workbench-comb-fail')[1]
        for part in ('Speed of sound', 'Front wall', 'Side wall', 'Bench ', 'Comb notches', 'Possible cut', 'Limiter',
                     'Checks:', 'Not judged:', 'Recommendations:', 'Equalizer:', 'Assumptions:', 'Read-only'):
            self.assertIn(part, out)

    def test_text_without_a_bench(self):
        self.assertNotIn('Comb notches', self.run_main('--front-wall-m', '1')[1])

    def test_nothing_given(self):
        self.assertIn('front_wall_m: is required', self.bad())

    def test_unknown_preset(self):
        self.assertIn('preset:', self.bad('--preset', 'unknown'))

    def test_unknown_surface(self):
        self.assertIn('surface:', self.bad('--preset', 'bare-steel-workbench-comb-fail', '--surface', 'ice'))

    def test_nan_and_infinity(self):
        for value in ('nan', 'inf', '1e999'):
            self.assertIn('front_wall_m:', self.bad('--front-wall-m', value))

    def test_zero_and_negative(self):
        for value in ('0', '-1'):
            self.assertIn('floor_m:', self.bad('--floor-m', value))

    def test_not_a_number(self):
        self.bad('--front-wall-m', 'near')

    def test_missing_value(self):
        self.bad('--front-wall-m')

    def test_unknown_option(self):
        self.bad('--front-wall-m', '1', '--rear', '2')

    def test_no_abbreviations(self):
        self.bad('--front-wall', '1')

    def test_unsafe_limiter(self):
        self.assertIn('limiter_dbfs:', self.bad('--front-wall-m', '1', '--limiter-dbfs', '0'))

    def test_incomplete_bench(self):
        self.assertIn('ear_height_m:', self.bad('--speaker-height-m', '0.2'))

    def test_invalid_value_with_json(self):
        code, out, err = self.run_main('--front-wall-m', '0', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))
        self.assertTrue(err.startswith('error: front_wall_m:'))

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)

    def test_as_a_module(self):
        for name, wanted in (('flush-wall-with-sub-pass', 0), ('mid-bass-wall-null-warn', 0),
                             ('coincident-corner-null-fail', 1)):
            done = self.module('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (wanted, ''))
            self.assertEqual(json.loads(done.stdout)['status'], STATUS[name])

    def test_invalid_as_a_module(self):
        done = self.module('--preset', 'unknown')
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: preset:'))


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_opens_nothing(self):
        called = {node.func.id for node in ast.walk(self.TREE)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {'open', 'exec', 'eval', '__import__', 'compile', 'input'})

    def test_no_host_values(self):
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\bhw:|://', self.TEXT))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen(self):
        found = [value for value in vars(sb).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreater(len(found), 7)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'sbir_reflection_advisor.py'"), 1)


_add_validation_tests()
_add_surface_tests()
_add_preset_tests()


if __name__ == '__main__':
    unittest.main()
