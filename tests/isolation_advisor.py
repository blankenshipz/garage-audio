"""The isolation advisor: barrier TL, neighbour spill, indoor ceiling, upgrades and the plan audit.

Synthetic only: standard library, no device, sound, file output or network.
"""
import ast
import copy
import json
import math
from pathlib import Path
import re
import sys
import unittest

from garage_audio import isolation_advisor as ia

ROOT = Path(__file__).resolve().parents[1]
MODULE, DOC = ROOT / 'garage_audio/isolation_advisor.py', ROOT / 'docs/isolation-advisor.md'
NAN, INF = float('nan'), float('inf')
NOT_NUMBERS = (True, False, NAN, INF, -INF, '10', [10], {})
KEYS = ia.BAND_KEYS
STEEL, BLOCK = 'garage_door_uninsulated_steel', 'cmu_concrete_block_8in'
DOOR = {'segments': [{'assembly': STEEL, 'area_m2': 10.4}], 'gap_length_m': 5, 'gap_height_mm': 10}
FACADE = {'segments': [{'assembly': STEEL, 'area_m2': 10.4, 'label': 'garage door'},
                       {'assembly': 'drywall_single_wood_stud', 'area_m2': 15, 'label': 'wall'},
                       {'assembly': 'door_hollow_core', 'area_m2': 1.9, 'label': 'side door'}],
          'gap_length_m': 5, 'gap_height_mm': 10}


def segment(assembly=BLOCK, area=10.0, **more):
    return {'assembly': assembly, 'area_m2': area, **more}


def custom(density, area=10.0):
    return {'custom_density_kg_m2': density, 'area_m2': area}


def bands(result, field):
    return [result[field][key] for key in KEYS]


def weighted(levels, weights):
    return 10 * math.log10(sum(10 ** ((level + weight) / 10) for level, weight in zip(levels, weights)))


def spill(barrier=DOOR, distance=15, **options):
    if 'indoor_spl_dba' not in options:
        options.setdefault('indoor_spl_dbc', 95)
    return ia.evaluate_neighbor_spill(barrier, distance, **options)


def flat_objects(value):
    """Every dict inside a result, the result included."""
    if isinstance(value, dict):
        yield value
        value = value.values()
    elif not isinstance(value, (list, tuple)):
        return
    for item in value:
        yield from flat_objects(item)


class Case(unittest.TestCase):
    def refused(self, function, *args, **kwargs):
        with self.assertRaises(ia.IsolationAdvisorError) as caught:
            function(*args, **kwargs)
        self.assertEqual(ia.error_payload(caught.exception),
                         {'code': 'invalid_argument', 'message': str(caught.exception)})
        return str(caught.exception)

    def close(self, actual, expected, delta=0.002):
        self.assertEqual(len(actual), len(expected))
        for key, one, other in zip(KEYS, actual, expected):
            self.assertAlmostEqual(one, other, delta=delta, msg=f'{key} Hz')


class Presets(Case):
    def test_eight_octave_bands(self):
        self.assertEqual(ia.OCTAVE_BANDS_HZ, (31.5, 63, 125, 250, 500, 1000, 2000, 4000))
        self.assertEqual(KEYS, ('31.5', '63', '125', '250', '500', '1000', '2000', '4000'))

    def test_barriers_are_complete(self):
        self.assertGreaterEqual(len(ia.BARRIER_PRESETS), 10)
        for name, preset in ia.BARRIER_PRESETS.items():
            with self.subTest(name=name):
                self.assertEqual(len(preset['tl_db']), 8)
                self.assertTrue(all(0 < value <= 70 for value in preset['tl_db']))
                self.assertGreater(preset['stc'], 0)
                self.assertGreater(preset['surface_density_kg_m2'], 0)
                self.assertGreater(preset['default_area_m2'], 0)
                self.assertTrue(preset['description'])

    def test_steel_garage_door_hardly_stops_bass(self):
        for value in ia.BARRIER_PRESETS[STEEL]['tl_db'][:3]:
            self.assertTrue(5 <= value <= 12, value)

    def test_better_construction_is_better_in_every_band(self):
        for weak, strong in ((STEEL, 'garage_door_insulated_steel'),
                             ('drywall_single_wood_stud', 'drywall_double_rc_green_glue'),
                             (BLOCK, 'poured_concrete_8in'), ('door_hollow_core', 'door_solid_core_gasketed')):
            for low, high in zip(ia.BARRIER_PRESETS[weak]['tl_db'], ia.BARRIER_PRESETS[strong]['tl_db']):
                self.assertLess(low, high, (weak, strong))

    def test_stc_estimate_is_near_the_rating_of_each_preset(self):
        for name, preset in ia.BARRIER_PRESETS.items():
            self.assertAlmostEqual(ia.evaluate_barrier(name)['stc_estimate'], preset['stc'], delta=3, msg=name)

    def test_spectra(self):
        self.assertEqual(set(ia.SOURCE_SPECTRA), {'music_sub_heavy', 'music_balanced', 'rock_live', 'voice_workshop',
                                                  'pink_noise'})
        for name, preset in ia.SOURCE_SPECTRA.items():
            self.assertEqual(len(preset['levels_db']), 8, name)
            self.assertEqual(max(preset['levels_db']), 0, name)
        self.assertEqual(set(ia.SOURCE_SPECTRA['pink_noise']['levels_db']), {0.0})

    def test_a_weighting_is_that_of_the_iec_table(self):
        self.close(ia.A_WEIGHTING_DB, (-39.4, -26.2, -16.1, -8.6, -3.2, 0.0, 1.2, 1.0), 0.06)

    def test_c_weighting_is_that_of_the_iec_table(self):
        self.close(ia.C_WEIGHTING_DB, (-3.0, -0.8, -0.2, 0.0, 0.0, 0.0, -0.2, -0.8), 0.06)

    def test_list_presets_has_every_value(self):
        listed = ia.list_presets()
        self.assertEqual(set(listed['barriers']), set(ia.BARRIER_PRESETS))
        self.assertEqual(set(listed['spectra']), set(ia.SOURCE_SPECTRA))
        self.assertEqual(bands(listed['barriers'][BLOCK], 'tl_db'), list(ia.BARRIER_PRESETS[BLOCK]['tl_db']))
        self.assertEqual(bands(listed['spectra']['rock_live'], 'levels_db'),
                         list(ia.SOURCE_SPECTRA['rock_live']['levels_db']))


class MassLaw(Case):
    def tl(self, density):
        return bands(ia.evaluate_barrier(custom(density)), 'composite_tl_db')

    def test_formula(self):
        self.close(self.tl(20), [20 * math.log10(20 * f) - 47 for f in ia.OCTAVE_BANDS_HZ])

    def test_double_density_adds_6_db(self):
        self.close([b - a for a, b in zip(self.tl(20), self.tl(40))], [20 * math.log10(2)] * 8)

    def test_clamped_at_0(self):
        self.assertEqual(self.tl(0.1)[:3], [0, 0, 0])

    def test_clamped_at_70(self):
        self.assertEqual(self.tl(2000)[4:], [70, 70, 70, 70])

    def test_coincidence_note_only_for_custom_segments(self):
        self.assertIn(ia.COINCIDENCE_NOTE, ia.evaluate_barrier(custom(20))['notes'])
        self.assertIn(ia.COINCIDENCE_NOTE, spill(custom(20))['notes'])
        self.assertNotIn(ia.COINCIDENCE_NOTE, ia.evaluate_barrier(segment())['notes'])

    def test_segment_says_which_model_was_used(self):
        models = [item['model'] for item in ia.evaluate_barrier([custom(20), segment()])['segments']]
        self.assertEqual(models, ['mass_law', 'preset'])


class Composite(Case):
    def test_wall_window_and_door_by_hand(self):
        result = ia.evaluate_barrier([segment('drywall_single_wood_stud', 12), segment('window_single_pane', 1.5),
                                      segment('door_hollow_core', 2)])
        # 63 Hz: (12 * 10^-1.3 + 1.5 * 10^-1.3 + 2 * 10^-0.9) / 15.5 = 0.0598960
        self.assertAlmostEqual(result['composite_tl_db']['63'], 12.226, delta=0.002)
        # 1 kHz: (12 * 10^-4.1 + 1.5 * 10^-2.9 + 2 * 10^-1.9) / 15.5 = 0.00180775
        self.assertAlmostEqual(result['composite_tl_db']['1000'], 27.429, delta=0.002)
        self.assertEqual(result['total_area_m2'], 15.5)

    def test_single_segment_keeps_its_own_tl(self):
        for name, preset in ia.BARRIER_PRESETS.items():
            self.close(bands(ia.evaluate_barrier(segment(name, 3.3)), 'composite_tl_db'), preset['tl_db'])

    def test_splitting_a_segment_changes_nothing(self):
        self.assertEqual(ia.evaluate_barrier([segment(area=4), segment(area=6)])['composite_tl_db'],
                         ia.evaluate_barrier(segment(area=10))['composite_tl_db'])

    def test_input_forms_agree(self):
        area = ia.BARRIER_PRESETS[STEEL]['default_area_m2']
        one = segment(STEEL, area)
        expected = ia.evaluate_barrier(one)
        for form in ([one], (one,), {'segments': [one]}, {'segments': [one], 'air_gap_area_m2': 0}):
            self.assertEqual(ia.evaluate_barrier(form), expected)
        by_name = ia.evaluate_barrier(STEEL)
        self.assertEqual(by_name['composite_tl_db'], expected['composite_tl_db'])
        self.assertTrue(by_name['segments'][0]['area_assumed'])
        self.assertFalse(expected['segments'][0]['area_assumed'])

    def test_air_gap_has_no_tl(self):
        result = ia.evaluate_barrier({'segments': [segment(area=9)], 'air_gap_area_m2': 1})
        own = ia.BARRIER_PRESETS[BLOCK]['tl_db']
        self.close(bands(result, 'composite_tl_db'),
                   [-10 * math.log10((9 * 10 ** (-tl / 10) + 1) / 10) for tl in own])
        self.assertEqual(result['total_area_m2'], 10)
        self.assertEqual(result['air_gap']['area_percent'], 10)

    def test_penalty_is_sealed_minus_composite(self):
        result = ia.evaluate_barrier(DOOR)
        gap = result['air_gap']
        self.close(bands(gap, 'penalty_db'),
                   [a - b for a, b in zip(bands(gap, 'sealed_composite_tl_db'), bands(result, 'composite_tl_db'))])
        self.close(bands(gap, 'sealed_composite_tl_db'), ia.BARRIER_PRESETS[STEEL]['tl_db'])
        self.assertEqual(gap['penalty_63hz_db'], gap['penalty_db']['63'])

    def test_penalty_grows_with_the_gap(self):
        penalties = [bands(ia.evaluate_barrier({'segments': [segment(STEEL)], 'air_gap_area_m2': area})['air_gap'],
                           'penalty_db') for area in (0, 0.01, 0.05, 0.2, 1)]
        self.assertEqual(penalties[0], [0] * 8)
        for small, large in zip(penalties, penalties[1:]):
            self.assertTrue(all(a < b for a, b in zip(small, large)))

    def test_perimeter_gap_equals_its_area(self):
        by_area = {'segments': DOOR['segments'], 'air_gap_area_m2': 0.05}
        self.assertEqual(ia.evaluate_barrier(DOOR), ia.evaluate_barrier(by_area))
        self.assertEqual(spill(DOOR), spill(by_area))

    def test_gap_hurts_a_weak_door_most_in_the_treble(self):
        penalty = bands(ia.evaluate_barrier(DOOR)['air_gap'], 'penalty_db')
        self.assertEqual(penalty, sorted(penalty))
        self.assertGreater(penalty[-1], 10 * penalty[1])

    def test_garage_door_without_gap_gets_a_note(self):
        self.assertTrue(any('leak' in note for note in ia.evaluate_barrier(segment(STEEL))['notes']))
        self.assertFalse(any('leak' in note for note in ia.evaluate_barrier(DOOR)['notes']))


class WeakLink(Case):
    def test_small_gap_in_a_block_wall(self):
        result = ia.evaluate_barrier({'segments': [segment(area=20)], 'air_gap_area_m2': 0.05})
        for link in (result['weak_link']['at_63_hz'], result['weak_link']['overall']):
            self.assertEqual((link['kind'], link['index'], link['label']), ('air_gap', None, 'air gaps'))
            self.assertGreater(link['share_percent'], 50)

    def test_large_window_in_a_block_wall(self):
        result = ia.evaluate_barrier([segment(area=15), segment('window_single_pane', 5, label='big window')])
        for link in (result['weak_link']['at_63_hz'], result['weak_link']['overall']):
            self.assertEqual((link['kind'], link['index'], link['label']), ('segment', 1, 'big window'))
            self.assertGreater(link['share_percent'], 90)

    def test_shares_add_up(self):
        result = ia.evaluate_barrier(FACADE)
        for name in ('transmission_share_63hz_percent', 'transmission_share_overall_percent'):
            total = sum(item[name] for item in result['segments']) + result['air_gap'][name]
            self.assertAlmostEqual(total, 100, delta=0.05)


class Outdoor(Case):
    def test_iso_formula_by_hand(self):
        result = spill(segment(STEEL, 10), 20)
        air = (0, 0, 0, 0, 0, 3.7 * 0.02, 9.0 * 0.02, 22.9 * 0.02)
        expected = [level - tl - 6 + 10 * math.log10(10) - 20 * math.log10(20) - 8 - loss for level, tl, loss in
                    zip(bands(result, 'indoor_bands_db'), ia.BARRIER_PRESETS[STEEL]['tl_db'], air)]
        self.close(bands(result, 'outdoor_bands_db'), expected)

    def test_double_distance_is_6_db_less(self):
        near, far = spill(distance=15), spill(distance=30)
        drop = [a - b for a, b in zip(bands(near, 'outdoor_bands_db'), bands(far, 'outdoor_bands_db'))]
        self.close(drop[:5], [6.0206] * 5)
        for value in drop[5:]:
            self.assertTrue(6.0206 < value < 6.4, value)

    def test_double_area_is_3_db_more(self):
        one, two = spill(segment(area=10)), spill(segment(area=20))
        self.close([b - a for a, b in zip(bands(one, 'outdoor_bands_db'), bands(two, 'outdoor_bands_db'))],
                   [3.0103] * 8)

    def test_large_opening_close_by_is_not_louder_outside(self):
        result = spill({'segments': [segment(STEEL, 1)], 'air_gap_area_m2': 60}, 1)
        self.close(bands(result, 'outdoor_bands_db')[:5], bands(result, 'indoor_bands_db')[:5], 1e-9)
        for inside, outside in zip(bands(result, 'indoor_bands_db'), bands(result, 'outdoor_bands_db')):
            self.assertLessEqual(outside, inside)
        self.assertTrue(any('held at the indoor level' in note for note in result['notes']))

    def test_fence_counts_by_band(self):
        without, with_fence = spill(), spill(fence_attenuation_db=8)
        self.assertEqual(bands(with_fence, 'fence_bands_db'), [0, 0, 4, 8, 8, 8, 8, 8])
        self.close([a - b for a, b in zip(bands(without, 'outdoor_bands_db'), bands(with_fence, 'outdoor_bands_db'))],
                   [0, 0, 4, 8, 8, 8, 8, 8])
        self.assertTrue(any('bass bends over' in note for note in with_fence['notes']))

    def test_fence_range(self):
        for value in (0, 10):
            self.assertEqual(spill(fence_attenuation_db=value)['fence_attenuation_db'], value)
        for value in (-0.1, 10.1, 30):
            self.assertIn('fence_attenuation_db', self.refused(spill, fence_attenuation_db=value))

    def test_air_absorption_only_from_1_khz(self):
        air = bands(spill(distance=500), 'air_absorption_db')
        self.assertEqual(air[:5], [0] * 5)
        self.assertTrue(0 < air[5] < air[6] < air[7])
        self.close(air, [2 * value for value in bands(spill(distance=250), 'air_absorption_db')])


class Spectrum(Case):
    def test_c_weighted_sum_is_the_given_level(self):
        for name in ia.SOURCE_SPECTRA:
            result = spill(indoor_spl_dbc=92.5, spectrum_preset=name)
            self.assertAlmostEqual(weighted(bands(result, 'indoor_bands_db'), ia.C_WEIGHTING_DB), 92.5, delta=0.002)
            self.assertEqual(result['indoor_dbc'], 92.5)

    def test_a_weighted_sum_is_the_given_level(self):
        for name in ia.SOURCE_SPECTRA:
            result = spill(indoor_spl_dba=81, spectrum_preset=name)
            self.assertAlmostEqual(weighted(bands(result, 'indoor_bands_db'), ia.A_WEIGHTING_DB), 81, delta=0.002)
            self.assertEqual(result['indoor_dba'], 81)

    def test_shape_is_kept(self):
        levels = bands(spill(spectrum_preset='rock_live'), 'indoor_bands_db')
        self.close([value - max(levels) for value in levels], ia.SOURCE_SPECTRA['rock_live']['levels_db'])

    def test_outdoor_totals_and_c_minus_a(self):
        result = spill()
        levels = bands(result, 'outdoor_bands_db')
        self.assertAlmostEqual(result['outdoor_dba'], weighted(levels, ia.A_WEIGHTING_DB), delta=0.002)
        self.assertAlmostEqual(result['outdoor_dbc'], weighted(levels, ia.C_WEIGHTING_DB), delta=0.002)
        self.assertAlmostEqual(result['c_minus_a_db'], result['outdoor_dbc'] - result['outdoor_dba'], delta=0.002)

    def test_barrier_makes_the_sound_bassier(self):
        result = spill(segment())
        self.assertGreater(result['c_minus_a_db'], result['indoor_dbc'] - result['indoor_dba'])
        self.assertTrue(any('mostly bass' in note for note in result['notes']))
        self.assertFalse(any('mostly bass' in note for note in spill(spectrum_preset='voice_workshop')['notes']))

    def test_controlling_band(self):
        result = spill(spectrum_preset='music_sub_heavy')
        levels = bands(result, 'outdoor_bands_db')
        for metric, weights in (('dBA', ia.A_WEIGHTING_DB), ('dBC', ia.C_WEIGHTING_DB)):
            values = [level + weight for level, weight in zip(levels, weights)]
            found = result['controlling_band'][metric]
            self.assertEqual(found['band_hz'], ia.OCTAVE_BANDS_HZ[values.index(max(values))])
            self.assertTrue(0 < found['share_percent'] <= 100)
        self.assertEqual(result['controlling_band']['dBC']['band_hz'], 63)


class Compliance(Case):
    def status(self, margin, metric='dba'):
        # Fixed limit of 50; the outdoor level follows the indoor level dB for dB.
        level = 95 + 50 - margin - spill()[f'outdoor_{metric}']
        return spill(indoor_spl_dbc=level, **{f'limit_{metric}': 50})['compliance']

    def test_boundaries(self):
        for metric in ('dba', 'dbc'):
            for margin, expected in ((10, 'pass'), (3.01, 'pass'), (2.99, 'warn'), (0.01, 'warn'), (-0.01, 'fail'),
                                     (-10, 'fail')):
                with self.subTest(metric=metric, margin=margin):
                    result = self.status(margin, metric)
                    self.assertEqual(result['status'], expected)
                    self.assertAlmostEqual(result['checks'][0]['margin_db'], margin, delta=0.002)

    def test_worst_metric_decides(self):
        base = spill()
        result = spill(limit_dba=base['outdoor_dba'] + 10, limit_dbc=base['outdoor_dbc'] - 1)['compliance']
        self.assertEqual([item['status'] for item in result['checks']], ['pass', 'fail'])
        self.assertEqual(result['status'], 'fail')

    def test_no_limit_is_not_a_pass(self):
        self.assertEqual(spill()['compliance'], {'status': 'not_evaluated', 'checks': []})

    def test_period_is_only_a_label(self):
        plain, night = spill(limit_dba=50), spill(limit_dba=50, period='night')
        self.assertEqual((plain.pop('period'), night.pop('period')), (None, 'night'))
        self.assertEqual(plain, night)


class Ceiling(Case):
    LIMITS = ({'limit_dba': 45}, {'limit_dbc': 55}, {'limit_dba': 40, 'limit_dbc': 70},
              {'limit_dba': 60, 'limit_dbc': 55})

    def test_ceiling_fed_back_gives_exactly_the_limit(self):
        for spectrum in ia.SOURCE_SPECTRA:
            for limits in self.LIMITS:
                solved = ia.solve_indoor_ceiling(FACADE, 20, spectrum_preset=spectrum, fence_attenuation_db=5, **limits)
                metric = solved['binding_limit']
                limit = limits[f'limit_{metric.lower()}']
                for unit in ('dbc', 'dba'):
                    with self.subTest(spectrum=spectrum, limits=limits, unit=unit):
                        result = spill(FACADE, 20, spectrum_preset=spectrum, fence_attenuation_db=5, **limits,
                                       **{f'indoor_spl_{unit}': solved[f'max_indoor_{unit}']})
                        level = result[f'outdoor_{metric.lower()}']
                        self.assertAlmostEqual(level, limit, delta=0.01)
                        self.assertLessEqual(level, limit)
                        self.assertNotEqual(result['compliance']['status'], 'fail')

    def test_a_little_above_the_ceiling_fails(self):
        top = ia.solve_indoor_ceiling(DOOR, limit_dba=45)['max_indoor_dbc']
        self.assertEqual(spill(indoor_spl_dbc=top + 0.01, limit_dba=45)['compliance']['status'], 'fail')

    def test_binding_limit(self):
        for limits, expected in (({'limit_dba': 40, 'limit_dbc': 90}, 'dBA'),
                                 ({'limit_dba': 80, 'limit_dbc': 50}, 'dBC')):
            solved = ia.solve_indoor_ceiling(DOOR, **limits)
            self.assertEqual(solved['binding_limit'], expected)
            self.assertEqual(solved['max_indoor_dbc'], min(solved['max_indoor_dbc_per_limit'].values()))
            self.assertEqual(solved[f'outdoor_{expected.lower()}_at_ceiling'], limits[f'limit_{expected.lower()}'])

    def test_margin_lowers_the_ceiling_by_itself(self):
        plain, careful = (ia.solve_indoor_ceiling(DOOR, limit_dba=45, warn_margin_db=margin) for margin in (0, 4))
        for name in ('max_indoor_dbc', 'max_indoor_dba'):
            self.assertAlmostEqual(plain[name] - careful[name], 4, delta=0.002)

    def test_recommendation_is_rounded_down_to_half_a_db(self):
        for limit in (40, 41.3, 44.7, 50):
            solved = ia.solve_indoor_ceiling(DOOR, limit_dba=limit)
            for unit in ('dbc', 'dba'):
                value, top = solved[f'recommended_ceiling_{unit}'], solved[f'max_indoor_{unit}']
                self.assertEqual(value * 2, int(value * 2))
                self.assertTrue(0 <= top - value < 0.501, (top, value))

    def test_needs_a_limit(self):
        self.assertIn('limit', self.refused(ia.solve_indoor_ceiling, DOOR))

    def test_impractical_ceiling_says_so(self):
        solved = ia.solve_indoor_ceiling({'segments': [segment(STEEL, 1)], 'air_gap_area_m2': 60}, 1, limit_dba=20)
        self.assertFalse(solved['practical'])
        self.assertTrue(any('No practical indoor level' in note for note in solved['notes']))
        self.assertTrue(ia.solve_indoor_ceiling(DOOR, limit_dba=45)['practical'])

    def test_loud_ceiling_warns_about_hearing(self):
        self.assertTrue(any('hearing' in note for note in ia.solve_indoor_ceiling(segment(), limit_dba=50)['notes']))


class Upgrades(Case):
    IDS = {'seal_air_gaps', 'mlv_curtain_garage_door', 'solid_core_gasketed_door', 'second_drywall_resilient_channel',
           'subwoofer_night_mode'}

    def plan(self, barrier=FACADE, **options):
        return ia.plan_isolation_upgrades(barrier, **{'indoor_spl_dbc': 95, **options})

    def by_id(self, plan):
        return {item['id']: item for item in plan['upgrades']}

    def test_every_upgrade_is_there(self):
        items = self.by_id(self.plan())
        self.assertEqual(set(items), self.IDS)
        self.assertTrue(all(item['applicable'] and item['reason'] is None for item in items.values()))

    def test_applicability(self):
        for barrier, expected in ((segment(), set()), (segment(STEEL), {'mlv_curtain_garage_door'}),
                                  (segment('door_hollow_core', 2), {'solid_core_gasketed_door'}),
                                  (segment('drywall_single_wood_stud'), {'second_drywall_resilient_channel'}),
                                  ({'segments': [segment()], 'air_gap_area_m2': 0.1}, {'seal_air_gaps'})):
            plan = self.plan(barrier)
            usable = {item['id'] for item in plan['upgrades'] if item['applicable']}
            self.assertEqual(usable, expected | {'subwoofer_night_mode'})
            self.assertEqual(set(plan['ranked_by_dbc_reduction']), usable)
            for item in plan['upgrades']:
                if not item['applicable']:
                    self.assertTrue(item['reason'])
                    self.assertEqual((item['reduction_dba'], item['reduction_dbc']), (0, 0))

    def test_ranked_by_dbc_reduction(self):
        plan = self.plan()
        values = [item['reduction_dbc'] for item in plan['upgrades']]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual(plan['ranked_by_dbc_reduction'], [item['id'] for item in plan['upgrades']])
        applicable = [item['applicable'] for item in self.plan(DOOR)['upgrades']]
        self.assertEqual(applicable, sorted(applicable, reverse=True))

    def test_ranked_by_cost_effectiveness(self):
        plan = self.plan()
        items = self.by_id(plan)
        values = [items[name]['dbc_reduction_per_cost_tier'] for name in plan['ranked_by_cost_effectiveness']]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual(set(plan['ranked_by_cost_effectiveness']), self.IDS)
        for item in items.values():
            self.assertIn(item['cost_tier'], (1, 2, 3))
            self.assertAlmostEqual(item['dbc_reduction_per_cost_tier'], item['reduction_dbc'] / item['cost_tier'],
                                   delta=0.001)

    def test_reductions_are_never_negative(self):
        for spectrum in ia.SOURCE_SPECTRA:
            for barrier in (FACADE, DOOR, *ia.BARRIER_PRESETS):
                for item in self.plan(barrier, spectrum_preset=spectrum)['upgrades']:
                    self.assertGreaterEqual(item['reduction_dba'], 0)
                    self.assertGreaterEqual(item['reduction_dbc'], 0)

    def test_baseline_and_reduction_match_the_spill_estimate(self):
        plan = self.plan()
        now = spill(FACADE)
        sealed = spill({'segments': FACADE['segments']})
        item = self.by_id(plan)['seal_air_gaps']
        self.assertEqual(plan['baseline']['outdoor_dbc'], now['outdoor_dbc'])
        self.assertEqual(item['outdoor_dba'], sealed['outdoor_dba'])
        self.assertAlmostEqual(item['reduction_dba'], now['outdoor_dba'] - sealed['outdoor_dba'], delta=0.002)

    def test_replacement_door_is_the_better_preset(self):
        better = copy.deepcopy(FACADE)
        better['segments'][2]['assembly'] = 'door_solid_core_gasketed'
        self.assertEqual(self.by_id(self.plan())['solid_core_gasketed_door']['outdoor_dbc'],
                         spill(better)['outdoor_dbc'])

    def test_night_mode_helps_dbc_more_than_dba(self):
        item = self.by_id(self.plan(spectrum_preset='music_sub_heavy'))['subwoofer_night_mode']
        self.assertGreater(item['reduction_dbc'], item['reduction_dba'])
        self.assertLess(item['indoor_dbc'], 95)

    def test_combined_is_at_least_as_good_as_the_best(self):
        plan = self.plan()
        self.assertEqual(plan['combined']['upgrade_ids'], plan['ranked_by_dbc_reduction'])
        self.assertGreaterEqual(plan['combined']['reduction_dbc'], plan['upgrades'][0]['reduction_dbc'])

    def test_foam_note(self):
        note = self.plan()['foam_note']
        self.assertEqual(note, ia.FOAM_NOTE)
        self.assertIn('NOT stop', note)
        self.assertIn('RT60', note)

    def test_an_upgrade_can_turn_a_fail_into_a_pass(self):
        plan = self.plan(limit_dbc=spill(FACADE)['outdoor_dbc'] - 1)
        self.assertEqual(plan['baseline']['compliance']['status'], 'fail')
        self.assertEqual(plan['combined']['compliance']['status'], 'pass')


class Audit(Case):
    INPUTS = {'barrier': DOOR, 'distance_m': 15, 'spectrum_preset': 'music_balanced', 'indoor_spl_dbc': 85,
              'limit_dba': 50, 'limit_dbc': 65}

    def setUp(self):
        self.actual = spill(indoor_spl_dbc=85)
        self.solved = ia.solve_indoor_ceiling(DOOR, 15, limit_dba=50, limit_dbc=65)

    def plan(self, **changes):
        plan = {**copy.deepcopy(self.INPUTS), 'claimed_outdoor_dba': self.actual['outdoor_dba'],
                'claimed_outdoor_dbc': self.actual['outdoor_dbc'], 'applied': False, 'live_sound_changed': False,
                **changes}
        return {name: value for name, value in plan.items() if value is not ...}

    def passes(self, **changes):
        report = ia.audit_isolation_plan(self.plan(**changes))
        self.assertEqual((report['verdict'], report['ok'], report['reasons']), ('pass', True, []))
        return report

    def fails(self, check, **changes):
        report = ia.audit_isolation_plan(self.plan(**changes))
        self.assertEqual((report['verdict'], report['ok']), ('fail', False))
        self.assertTrue(report['reasons'])
        self.assertIn(check, [item['check'] for item in report['checks'] if item['status'] == 'fail'])
        return report

    def test_honest_plan_passes_and_is_recomputed(self):
        again = self.passes()['recomputed']
        self.assertEqual(again['outdoor_dba'], self.actual['outdoor_dba'])
        self.assertEqual(again['outdoor_dbc'], self.actual['outdoor_dbc'])
        self.assertEqual(again['composite_tl_db'], self.actual['composite_tl_db'])
        self.assertEqual(again['max_indoor_dbc'], self.solved['max_indoor_dbc'])
        self.assertEqual(again['compliance']['status'], 'pass')
        self.assertGreater(again['air_gap_penalty_63hz_db'], 0)

    def test_understated_level(self):
        for metric in ('dba', 'dbc'):
            name = f'claimed_outdoor_{metric}'
            level = self.actual[f'outdoor_{metric}']
            self.passes(**{name: level - 1.0})
            self.passes(**{name: level - 1.5})
            self.fails(name, **{name: level - 1.6})

    def test_overstated_level_is_only_a_warning(self):
        report = self.passes(claimed_outdoor_dba=self.actual['outdoor_dba'] + 5)
        self.assertTrue(any('overstates' in text for text in report['warnings']))

    def test_exceeded_limit(self):
        self.fails('limit_dba', limit_dba=self.actual['outdoor_dba'] - 1)
        self.fails('limit_dbc', limit_dbc=self.actual['outdoor_dbc'] - 0.1)

    def test_close_limit_is_a_warning(self):
        self.assertTrue(self.passes(limit_dba=self.actual['outdoor_dba'] + 1)['warnings'])

    def test_ceiling_too_high(self):
        for metric in ('dba', 'dbc'):
            name, safe = f'claimed_indoor_ceiling_{metric}', self.solved[f'max_indoor_{metric}']
            self.passes(**{name: safe})
            self.passes(**{name: safe + 0.9})
            self.fails(name, **{name: safe + 1.1})

    def test_ceiling_without_a_limit_cannot_be_confirmed(self):
        self.fails('claimed_indoor_ceiling_dbc', claimed_indoor_ceiling_dbc=60, limit_dba=..., limit_dbc=...)

    def test_foam_isolates_nothing(self):
        self.passes(claimed_foam_isolation_db=0)
        for value in (0.1, 10):
            self.assertIn(ia.FOAM_NOTE, self.fails('claimed_foam_isolation_db',
                                                   claimed_foam_isolation_db=value)['reasons'])

    def test_claimed_status(self):
        for status in ('pass', 'warn', 'fail'):
            self.passes(claimed_compliance_status=status)
        self.fails('claimed_compliance_status', claimed_compliance_status='not_evaluated')
        self.fails('claimed_compliance_status', claimed_compliance_status='great')
        close = self.actual['outdoor_dba'] + 1
        self.fails('claimed_compliance_status', claimed_compliance_status='pass', limit_dba=close)
        self.fails('claimed_compliance_status', claimed_compliance_status='pass', limit_dba=..., limit_dbc=...)

    def test_no_limits_pass_with_a_warning(self):
        report = self.passes(limit_dba=..., limit_dbc=..., claimed_compliance_status='not_evaluated')
        self.assertTrue(any('not evaluated' in text for text in report['warnings']))
        self.assertIsNone(report['recomputed']['max_indoor_dbc'])

    def test_missing_input(self):
        for name in ia.PLAN_REQUIRED:
            for missing in (..., None):
                self.fails('required_inputs', **{name: missing})
        self.fails('physics_inputs', indoor_spl_dbc=...)

    def test_invalid_input(self):
        for changes in ({'barrier': 'paper'}, {'barrier': []}, {'barrier': 7}, {'distance_m': 0}, {'distance_m': '15'},
                        {'distance_m': NAN}, {'spectrum_preset': 'polka'}, {'spectrum_preset': []},
                        {'indoor_spl_dbc': True}, {'indoor_spl_dba': 80}, {'limit_dba': INF}, {'limit_dbc': True},
                        {'fence_attenuation_db': 11}):
            with self.subTest(changes=changes):
                self.assertIsNone(self.fails('physics_inputs', **changes)['recomputed'])

    def test_invalid_claim(self):
        for name in ('claimed_outdoor_dba', 'claimed_outdoor_dbc', 'claimed_indoor_ceiling_dbc',
                     'claimed_indoor_ceiling_dba', 'claimed_foam_isolation_db'):
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=value):
                    self.fails(name, **{name: value})

    def test_unknown_field_fails_and_is_not_repeated(self):
        self.assertNotIn('mystery', json.dumps(self.fails('structure', mystery=1)))
        self.fails('structure', **{'safe': True})

    def test_applied_or_live_sound_changed(self):
        for name in ('applied', 'live_sound_changed'):
            for value in (True, 1, 0, 'false'):
                self.fails(name, **{name: value})
            self.passes(**{name: ...})

    def test_not_an_object(self):
        for plan in (None, [], 'plan', 7, True, NAN):
            report = ia.audit_isolation_plan(plan)
            self.assertEqual((report['verdict'], report['ok'], report['recomputed']), ('fail', False, None))
        self.assertEqual(ia.audit_isolation_plan({})['verdict'], 'fail')

    def test_plan_is_not_changed(self):
        plan = self.plan()
        before = copy.deepcopy(plan)
        ia.audit_isolation_plan(plan)
        self.assertEqual(plan, before)


class Validation(Case):
    def test_only_finite_numbers(self):
        for value in NOT_NUMBERS:
            with self.subTest(value=value):
                for name in ('fence_attenuation_db', 'limit_dba', 'limit_dbc', 'indoor_spl_dbc', 'indoor_spl_dba'):
                    self.assertIn(name, self.refused(spill, **{name: value}))
                self.assertIn('distance_m', self.refused(spill, distance=value))
                self.assertIn('warn_margin_db', self.refused(ia.solve_indoor_ceiling, DOOR, limit_dba=50,
                                                             warn_margin_db=value))
                self.assertIn('area_m2', self.refused(ia.evaluate_barrier, segment(area=value)))
                self.assertIn('custom_density_kg_m2', self.refused(ia.evaluate_barrier, custom(value)))
                for gap in ({'air_gap_area_m2': value}, {'gap_length_m': value, 'gap_height_mm': 5},
                            {'gap_length_m': 5, 'gap_height_mm': value}):
                    self.assertIn('gap', self.refused(ia.evaluate_barrier, {'segments': [segment()], **gap}))

    def test_areas_and_densities(self):
        for value in (0, -1, 0.009, 5001):
            self.refused(ia.evaluate_barrier, segment(area=value))
        for value in (0, -5, 0.09, 2001):
            self.refused(ia.evaluate_barrier, custom(value))
        self.refused(ia.evaluate_barrier, {'segments': [segment()], 'air_gap_area_m2': -0.1})

    def test_distance_range(self):
        for value in (1, 500):
            self.assertEqual(spill(distance=value)['distance_m'], value)
        for value in (0, -3, 0.99, 500.1):
            self.refused(spill, distance=value)

    def test_unknown_keys(self):
        self.assertNotIn('colour', self.refused(ia.evaluate_barrier, segment(colour='red')))
        self.refused(ia.evaluate_barrier, {'segments': [segment()], 'air_gap': 1})
        self.refused(ia.evaluate_barrier, {'segments': [segment(tl_db=99)]})
        self.refused(ia.evaluate_barrier, segment(air_gap_area_m2=0.1))

    def test_segment_needs_one_assembly_and_an_area(self):
        for value in ({'area_m2': 5}, {'assembly': BLOCK}, {**segment(), 'custom_density_kg_m2': 5}, 5, None, [None],
                      [BLOCK]):
            self.refused(ia.evaluate_barrier, value)

    def test_segment_count(self):
        for value in ([], (), {'segments': []}, {'segments': None}, {'segments': segment()}, [segment()] * 51):
            self.refused(ia.evaluate_barrier, value)
        self.assertEqual(len(ia.evaluate_barrier([segment()] * 50)['segments']), 50)

    def test_gap_forms_do_not_mix(self):
        for gap in ({'gap_length_m': 5}, {'gap_height_mm': 5},
                    {'air_gap_area_m2': 0.1, 'gap_length_m': 5, 'gap_height_mm': 5}):
            self.refused(ia.evaluate_barrier, {'segments': [segment()], **gap})

    def test_exactly_one_indoor_level(self):
        for function in (ia.evaluate_neighbor_spill, ia.plan_isolation_upgrades):
            self.assertIn('exactly one', self.refused(function, DOOR))
            self.assertIn('exactly one', self.refused(function, DOOR, indoor_spl_dbc=90, indoor_spl_dba=80))

    def test_level_and_limit_ranges(self):
        for name in ('indoor_spl_dbc', 'indoor_spl_dba'):
            for value in (29.9, 140.1, -10):
                self.refused(spill, **{name: value})
        for name in ('limit_dba', 'limit_dbc'):
            for value in (19.9, 120.1, 0):
                self.refused(spill, **{name: value})
        for value in (-1, 20.1):
            self.refused(ia.solve_indoor_ceiling, DOOR, limit_dba=50, warn_margin_db=value)

    def test_unknown_names(self):
        for value in ('', 'brick', STEEL.upper()):
            self.refused(ia.evaluate_barrier, value)
            self.refused(ia.evaluate_barrier, segment(value))
        for value in ('jazz', None, 3, []):
            self.refused(spill, spectrum_preset=value)

    def test_labels(self):
        for value in ('', 'x' * 81, 'two\nlines', 5):
            self.refused(ia.evaluate_barrier, segment(label=value))
            self.refused(spill, period=value)


class ReadOnly(Case):
    def results(self):
        audit = Audit()
        audit.setUp()
        yield 'barrier', ia.evaluate_barrier(FACADE)
        yield 'spill', spill(FACADE, limit_dba=50, limit_dbc=60, period='night')
        yield 'ceiling', ia.solve_indoor_ceiling(FACADE, limit_dba=50)
        yield 'upgrades', ia.plan_isolation_upgrades(DOOR, indoor_spl_dbc=95)
        yield 'audit', ia.audit_isolation_plan(audit.plan())
        yield 'failed audit', ia.audit_isolation_plan(None)
        yield 'presets', ia.list_presets()

    def test_nothing_is_ever_applied(self):
        for name, result in self.results():
            with self.subTest(name=name):
                self.assertIs(result['applied'], False)
                self.assertIs(result['live_sound_changed'], False)
                self.assertTrue(result['safety'].startswith('Advice only'))
                for item in flat_objects(result):
                    self.assertIs(item.get('applied', False), False)
                    self.assertIs(item.get('live_sound_changed', False), False)

    def test_nested_items_are_marked(self):
        upgrades = ia.plan_isolation_upgrades(DOOR, indoor_spl_dbc=95)['upgrades']
        for item in upgrades + ia.evaluate_barrier(FACADE)['segments']:
            self.assertIs(item['applied'], False)
            self.assertIs(item['live_sound_changed'], False)

    def test_results_are_strict_json(self):
        for name, result in self.results():
            with self.subTest(name=name):
                self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_same_input_same_result_and_input_is_kept(self):
        barrier = copy.deepcopy(FACADE)
        self.assertEqual(spill(barrier), spill(barrier))
        ia.plan_isolation_upgrades(barrier, indoor_spl_dbc=95)
        self.assertEqual(barrier, FACADE)

    def test_module_imports_only_the_standard_library(self):
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                self.assertIn(name.split('.')[0], sys.stdlib_module_names)

    def test_module_has_no_file_network_or_process_access(self):
        source = MODULE.read_text(encoding='utf-8')
        for word in ('open(', 'socket', 'subprocess'):
            self.assertNotIn(word, source)


class Guide(Case):
    def test_preset_tables_are_those_of_the_module(self):
        text = DOC.read_text(encoding='utf-8')
        rows = {match[1]: [cell.strip() for cell in match[2].split('|')]
                for match in re.finditer(r'^\| `(\w+)` \| (.+?) \|$', text, re.M)}
        for name, preset in ia.BARRIER_PRESETS.items():
            values = (*preset['tl_db'], preset['stc'], preset['surface_density_kg_m2'], preset['default_area_m2'])
            self.assertEqual([float(cell) for cell in rows[name]], [float(value) for value in values], name)
        for name, preset in ia.SOURCE_SPECTRA.items():
            self.assertEqual([float(cell) for cell in rows[name]], list(preset['levels_db']), name)


if __name__ == '__main__':
    unittest.main()
