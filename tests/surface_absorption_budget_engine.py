"""The surface absorption budget engine. Synthetic, standard library only: no network, no audio, no hardware."""
import copy
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import surface_absorption_budget_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.surface_absorption_budget_engine'
DOC = ROOT / 'docs/surface-absorption-budget-engine.md'
SAFE = ('bare_2car_concrete_garage_untreated', 'balanced_mineral_wool_and_traps_target',
        'thin_foam_dead_treble_trap_warning', 'workshop_ceiling_cloud_roi_upgrade')
UNSAFE = {'unsafe_alpha_above_1': 'alpha_out_of_range',
          'unsafe_treatment_exceeds_room_area': 'treatment_area_exceeds_room'}
ROOM = {'length_m': 5.0, 'width_m': 4.0, 'height_m': 2.5}           # V = 50, S = 85


def cli(*args, stdin=None):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, input=stdin, capture_output=True,
                          text=True, timeout=60)


def request(**fields):
    return {'room': dict(ROOM), **fields}


def uniform(alpha, cost=10.0, **fields):
    """A room with one custom material everywhere."""
    values = alpha if isinstance(alpha, list) else [alpha] * 6
    return request(surfaces=[{'material': 'shell', 'area_m2': 85.0}],
                   custom_materials={'shell': {'alpha': values, 'cost_per_m2': cost}}, **fields)


def patch(material='mineral_wool_4in_panel', area=10.0, **fields):
    return {'material': material, 'area_m2': area, **fields}


class Case(unittest.TestCase):
    def refused(self, code, value):
        with self.assertRaises(engine.SurfaceAbsorptionError) as caught:
            engine.audit(value)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(caught.exception.exit_code, 2)


class Library(Case):
    def test_15_materials_8_base_7_treatments(self):
        self.assertEqual((len(engine.MATERIALS), len(engine.BASE_SURFACES), len(engine.TREATMENTS)), (15, 8, 7))

    def test_names(self):
        self.assertEqual(set(engine.MATERIALS), {
            'bare_concrete', 'epoxy_concrete', 'painted_drywall', 'bare_steel_door', 'insulated_garage_door',
            'glass_window', 'wood_shelving', 'exposed_joist_ceiling', 'rubber_gym_mat', 'mineral_wool_2in_panel',
            'mineral_wool_4in_panel', 'mineral_wool_4in_airgap', 'corner_superchunk_bass_trap', 'acoustic_ceiling_cloud',
            'thin_1in_eggcrate_foam'})

    def test_six_coefficients_each(self):
        for name, item in engine.MATERIALS.items():
            self.assertEqual(len(item['alpha']), 6, name)

    def test_coefficients_in_bounds(self):
        for name, item in engine.MATERIALS.items():
            for alpha in item['alpha']:
                self.assertTrue(0 <= alpha < 1, name)

    def test_treatments_have_a_cost(self):
        for name in engine.TREATMENTS:
            self.assertGreater(engine.MATERIALS[name]['cost_per_m2'], 0, name)

    def test_treatments_do_not_fall_with_frequency(self):
        for name, (alpha, _) in engine.TREATMENTS.items():
            self.assertEqual(list(alpha), sorted(alpha), name)

    def test_thin_foam_is_weak_in_the_bass_only(self):
        alpha = engine.TREATMENTS['thin_1in_eggcrate_foam'][0]
        self.assertLess(max(alpha[:2]), 0.2)
        self.assertGreater(min(alpha[4:]), 0.85)

    def test_deep_absorbers_work_in_the_bass(self):
        for name in ('mineral_wool_4in_airgap', 'corner_superchunk_bass_trap'):
            self.assertGreater(min(engine.TREATMENTS[name][0][:2]), 0.75)

    def test_airgap_helps_at_125_hz(self):
        two, four, gap = (engine.TREATMENTS[name][0][0] for name in (
            'mineral_wool_2in_panel', 'mineral_wool_4in_panel', 'mineral_wool_4in_airgap'))
        self.assertLess(two, four)
        self.assertLess(four, gap)


class Formulas(Case):
    def test_bands(self):
        self.assertEqual(engine.BANDS_HZ, (125, 250, 500, 1000, 2000, 4000))

    def test_volume_and_surface(self):
        self.assertAlmostEqual(engine.room_volume_m3(5, 4, 2.5), 50)
        self.assertAlmostEqual(engine.room_surface_m2(5, 4, 2.5), 85)

    def test_report_volume_and_surface(self):
        room = engine.audit(request())['room']
        self.assertEqual((room['volume_m3'], room['surface_area_m2']), (50.0, 85.0))

    def test_sabine_by_hand(self):
        self.assertAlmostEqual(engine.sabine_rt60_s(100, 16.1), 1.0)

    def test_eyring_by_hand(self):
        # -ln(1 - 0.5) = 0.693147; 16.1 / 69.3147 = 0.232274
        self.assertAlmostEqual(engine.eyring_rt60_s(100, 100, 0.5), 0.232274, 6)

    def test_all_six_bands_by_hand(self):
        # V = 50, S = 85: Sabine = 8.05 / (85 alpha), Eyring = 8.05 / (85 * -ln(1 - alpha))
        expected = ((0.02, 1.7, 4.7353, 4.6878), (0.05, 4.25, 1.8941, 1.8464), (0.1, 8.5, 0.9471, 0.8989),
                    (0.2, 17.0, 0.4735, 0.4244), (0.3, 25.5, 0.3157, 0.2655), (0.5, 42.5, 0.1894, 0.1366))
        report = engine.audit(uniform([row[0] for row in expected]))
        for band, (alpha, sabins, sabine, eyring) in zip(engine.BANDS_HZ, expected):
            found = report['before'][str(band)]
            self.assertAlmostEqual(found['alpha_bar'], alpha, 6)
            self.assertAlmostEqual(found['sabins'], sabins, 4)
            self.assertAlmostEqual(found['sabine_rt60_s'], sabine, 3)
            self.assertAlmostEqual(found['eyring_rt60_s'], eyring, 3)

    def test_mixed_surfaces_by_hand(self):
        # 65 m2 concrete and 20 m2 joists at 125 Hz: 0.65 + 4.0 sabins
        report = engine.audit(request(surfaces=[patch('bare_concrete', 65.0), patch('exposed_joist_ceiling', 20.0)]))
        self.assertAlmostEqual(report['before']['125']['sabins'], 4.65)
        self.assertAlmostEqual(report['before']['125']['sabine_rt60_s'], 8.05 / 4.65, 3)

    def test_eyring_is_shorter_than_sabine(self):
        for name in SAFE:
            report = engine.audit(name)
            for state in ('before', 'after'):
                for band in report[state].values():
                    self.assertLess(band['eyring_rt60_s'], band['sabine_rt60_s'])

    def test_formulas_agree_for_low_absorption(self):
        self.assertAlmostEqual(engine.eyring_rt60_s(50, 85, 1e-6) / engine.sabine_rt60_s(50, 85e-6), 1, 5)

    def test_no_absorption_is_infinite(self):
        self.assertEqual(engine.sabine_rt60_s(50, 0), math.inf)
        self.assertEqual(engine.eyring_rt60_s(50, 85, 0), math.inf)

    def test_total_absorption_does_not_crash(self):
        self.assertEqual(engine.eyring_rt60_s(50, 85, 1.0), 0.0)
        self.assertEqual(engine.eyring_rt60_s(50, 85, 1.2), 0.0)

    def test_zero_alpha_room_is_valid_json(self):
        report = engine.audit(uniform(0.0, treatments=[patch()]))
        self.assertIsNone(report['before']['500']['eyring_rt60_s'])
        self.assertIsNone(report['midband_rt60_reduction_ms'])
        self.assertIsNone(report['cost_per_100ms_usd'])
        json.dumps(report, allow_nan=False)

    def test_alpha_just_below_1(self):
        json.dumps(engine.audit(uniform(math.nextafter(1.0, 0) if hasattr(math, 'nextafter') else 1 - 2 ** -53)),
                   allow_nan=False)


class RoomModel(Case):
    def total(self, areas):
        return sum(item['area_m2'] for item in areas)

    def areas(self, report):
        return {item['material']: item['area_m2'] for item in report['surfaces_after']}

    def test_default_surfaces(self):
        areas = engine.default_surfaces(6.0, 6.0, 2.7)
        self.assertEqual(areas['bare_concrete'], 36)
        self.assertEqual(areas['exposed_joist_ceiling'], 36)
        self.assertAlmostEqual(areas['insulated_garage_door'], 10.4)
        self.assertAlmostEqual(areas['painted_drywall'], 54.4)

    def test_default_surfaces_of_a_tiny_room(self):
        self.assertTrue(all(area > 0 for area in engine.default_surfaces(0.1, 0.1, 0.1).values()))

    def test_total_stays_s(self):
        for name in SAFE:
            report = engine.audit(name)
            for key in ('surfaces_before', 'surfaces_after'):
                self.assertAlmostEqual(self.total(report[key]), report['room']['surface_area_m2'], 2)

    def test_covers_replaces_that_surface(self):
        areas = self.areas(engine.audit(request(treatments=[patch(covers='exposed_joist_ceiling')])))
        self.assertAlmostEqual(areas['exposed_joist_ceiling'], 10)
        self.assertAlmostEqual(areas['bare_concrete'], 20)

    def test_without_covers_takes_the_largest(self):
        before = engine.default_surfaces(5.0, 4.0, 2.5)
        areas = self.areas(engine.audit(request(treatments=[patch()])))
        largest = max(before, key=before.get)
        self.assertAlmostEqual(areas[largest], before[largest] - 10, 3)

    def test_spills_to_the_next_largest(self):
        report = engine.audit(request(treatments=[patch(area=60.0)]))
        self.assertAlmostEqual(self.total(report['surfaces_after']), 85, 3)

    def test_stated_places_come_first(self):
        report = engine.audit(request(treatments=[patch(area=60.0), patch(area=20.0, covers='bare_concrete')]))
        self.assertNotIn('bare_concrete', self.areas(report))

    def test_covers_too_small_is_refused(self):
        self.refused('covered_area_too_small', request(treatments=[patch(area=21.0, covers='bare_concrete')]))

    def test_whole_surface_is_allowed(self):
        report = engine.audit(request(treatments=[patch(area=85.0)]))
        self.assertEqual(self.areas(report), {'mineral_wool_4in_panel': 85.0})

    def test_after_sabins_by_hand(self):
        # 10 m2 of 0.97 in place of 0.02 at 1000 Hz
        report = engine.audit(request(treatments=[patch(covers='bare_concrete')]))
        self.assertAlmostEqual(report['after']['1000']['sabins'] - report['before']['1000']['sabins'], 9.5, 3)

    def test_same_material_is_added_up(self):
        report = engine.audit(request(surfaces=[patch('bare_concrete', 40.0), patch('bare_concrete', 45.0)]))
        self.assertEqual(report['surfaces_before'], [{'material': 'bare_concrete', 'area_m2': 85.0}])

    def test_small_rounding_is_scaled_to_s(self):
        report = engine.audit(request(surfaces=[patch('bare_concrete', 84.8)]))
        self.assertAlmostEqual(report['surfaces_before'][0]['area_m2'], 85.0)

    def test_area_mismatch_is_refused(self):
        for area in (80.0, 90.0, 0.0):
            self.refused('surface_area_mismatch', request(surfaces=[patch('bare_concrete', area)]))

    def test_request_is_not_changed(self):
        value = request(treatments=[patch()])
        kept = copy.deepcopy(value)
        engine.audit(value)
        self.assertEqual(value, kept)


class Flags(Case):
    def test_window_edges(self):
        self.assertEqual([engine.band_status(value) for value in (0.34, 0.35, 0.65, 0.66)],
                         ['below_window', 'in_window', 'in_window', 'above_window'])

    def test_over_reverberant_edge(self):
        self.assertEqual(engine.find_flags([0.75] * 6), [])
        self.assertEqual(engine.find_flags([0.5, 0.5, 0.76, 0.5, 0.5, 0.5]), ['OVER_REVERBERANT_BAND'])

    def test_dead_treble(self):
        self.assertIn('OVER_DAMPED_DEAD_TREBLE', engine.find_flags([0.81, 0.81, 0.5, 0.3, 0.24, 0.24]))

    def test_dead_treble_needs_all_four_bands(self):
        for values in ([0.80, 0.9, 0.5, 0.3, 0.2, 0.2], [0.9, 0.80, 0.5, 0.3, 0.2, 0.2],
                       [0.9, 0.9, 0.5, 0.3, 0.25, 0.2], [0.9, 0.9, 0.5, 0.3, 0.2, 0.25]):
            self.assertNotIn('OVER_DAMPED_DEAD_TREBLE', engine.find_flags(values))

    def test_tilt_edge(self):
        self.assertNotIn('BASS_TREBLE_TILT_IMBALANCE', engine.find_flags([0.55, 0.5, 0.5, 0.5, 0.25, 0.3]))
        self.assertEqual(engine.find_flags([0.70, 0.5, 0.5, 0.5, 0.31, 0.3]), ['BASS_TREBLE_TILT_IMBALANCE'])

    def test_tilt_without_a_ratio(self):
        self.assertIsNone(engine.tilt_ratio([math.inf] * 6))
        self.assertIsNone(engine.tilt_ratio([0.0] * 6))
        self.assertIn('BASS_TREBLE_TILT_IMBALANCE', engine.find_flags([math.inf, 1, 1, 1, 1, 1]))

    def test_untreated_room_judges_before(self):
        report = engine.audit(SAFE[0])
        self.assertEqual(report['audited_state'], 'before')
        self.assertEqual(report['before'], report['after'])
        self.assertEqual(report['flags'], report['flags_before'])

    def test_both_states_are_reported(self):
        report = engine.audit(SAFE[1])
        self.assertEqual((report['flags_before'], report['flags']), (['OVER_REVERBERANT_BAND'], []))


class Roi(Case):
    def test_cost_per_100ms(self):
        self.assertAlmostEqual(engine.cost_per_100ms(500, 250), 200)

    def test_no_reduction_has_no_cost(self):
        for reduction in (0, 0.0, -50, None, math.inf, math.nan):
            self.assertIsNone(engine.cost_per_100ms(500, reduction))

    def test_tiny_reduction_does_not_overflow(self):
        self.assertIsNone(engine.cost_per_100ms(1e6, 5e-324 * 100))

    def test_free_treatment(self):
        self.assertEqual(engine.cost_per_100ms(0, 100), 0)

    def test_area_and_cost_by_hand(self):
        report = engine.audit(SAFE[1])
        self.assertEqual(report['treatment_area_m2'], 21.0)
        self.assertEqual(report['estimated_cost_usd'], 10 * 95 + 7 * 75 + 4 * 140)

    def test_own_price(self):
        self.assertEqual(engine.audit(request(treatments=[patch(cost_per_m2=12.5)]))['estimated_cost_usd'], 125.0)

    def test_midband_reduction(self):
        report = engine.audit('workshop_ceiling_cloud_roi_upgrade')
        middle = [sum(report[state][band]['eyring_rt60_s'] for band in ('500', '1000')) / 2 for state in ('before', 'after')]
        self.assertAlmostEqual(report['midband_rt60_reduction_ms'], (middle[0] - middle[1]) * 1000, delta=0.2)
        self.assertAlmostEqual(report['cost_per_100ms_usd'],
                               1710 / (report['midband_rt60_reduction_ms'] / 100), delta=0.05)

    def test_treatment_that_makes_it_worse(self):
        report = engine.audit(uniform(0.5, treatments=[patch('rubber_gym_mat')]))
        self.assertLess(report['midband_rt60_reduction_ms'], 0)
        self.assertIsNone(report['cost_per_100ms_usd'])

    def test_no_treatment(self):
        report = engine.audit(request())
        self.assertEqual((report['treatment_area_m2'], report['estimated_cost_usd'], report['midband_rt60_reduction_ms']),
                         (0, 0, 0))
        self.assertIsNone(report['cost_per_100ms_usd'])


class Refusals(Case):
    def test_room_dimensions(self):
        for name in ROOM:
            for value in (0, -1, 0.0, 1e9, math.nan, math.inf, True, '5', None, 10 ** 400):
                self.refused('invalid_room', {'room': {**ROOM, name: value}})

    def test_alpha_out_of_range(self):
        for alpha in (-0.01, 1.0, 1.14, math.nan, True, '0.5'):
            self.refused('alpha_out_of_range', uniform([0.1, 0.1, alpha, 0.1, 0.1, 0.1]))

    def test_alpha_needs_six_numbers(self):
        for values in ([0.1] * 5, [0.1] * 7, 0.1, None):
            self.refused('invalid_input', request(custom_materials={'x': {'alpha': values}}))

    def test_negative_area(self):
        self.refused('negative_area', request(treatments=[patch(area=-1.0)]))
        self.refused('negative_area', request(surfaces=[patch('bare_concrete', -85.0)]))

    def test_negative_cost(self):
        self.refused('negative_cost', request(treatments=[patch(cost_per_m2=-1)]))
        self.refused('negative_cost', uniform(0.1, cost=-1))

    def test_more_treatment_than_room(self):
        self.refused('treatment_area_exceeds_room', request(treatments=[patch(area=85.01)]))
        self.refused('treatment_area_exceeds_room', request(treatments=[patch(area=50.0), patch(area=50.0)]))

    def test_thin_foam_only(self):
        self.refused('thin_foam_only_refused', request(allow_thin_foam_only=True))
        self.refused('invalid_input', request(allow_thin_foam_only=1))
        engine.audit(request(allow_thin_foam_only=False))

    def test_unknown_material(self):
        for name in ('egg_boxes', '', None, 3, []):
            self.refused('unknown_material', request(treatments=[patch(name)]))
        self.refused('unknown_material', request(surfaces=[patch('egg_boxes', 85.0)]))
        self.refused('unknown_material', request(treatments=[patch(covers='egg_boxes')]))

    def test_base_surface_is_no_treatment(self):
        self.refused('not_a_treatment', request(treatments=[patch('bare_concrete')]))

    def test_gain_boost(self):
        for gain in (0.01, 6, math.inf):
            self.refused('gain_boost_refused', request(camilladsp_gain_db=gain))

    def test_shelf_q(self):
        for q in (0.7072, 1.0, 0, -1, math.nan):
            self.refused('shelf_q_out_of_range', request(shelf_q=q))

    def test_limiter(self):
        for limit in (-12.01, -0.09, 0, 3):
            self.refused('limiter_out_of_range', request(limiter_dbfs=limit))

    def test_dsp_limits_are_allowed(self):
        for limit in (-12.0, -0.1):
            engine.audit(request(limiter_dbfs=limit, shelf_q=0.7071, camilladsp_gain_db=-3))

    def test_unknown_fields(self):
        for value in (request(boost=1), {'room': {**ROOM, 'depth': 1}}, request(treatments=[patch(colour='red')]),
                      request(custom_materials={'x': {'alpha': [0.1] * 6, 'nrc': 1}})):
            self.refused('unknown_field', value)

    def test_malformed(self):
        for value in ([], 5, {}, {'room': None}, {'room': {'length_m': 5}}, request(surfaces={}), request(treatments=None),
                      request(treatments=[1]), request(treatments=[{'material': 'rubber_gym_mat'}]),
                      request(custom_materials=[]), request(treatments=[patch(area='1')]),
                      request(treatments=[patch(area=0.1)] * 65)):
            self.refused('invalid_input', value)

    def test_built_in_material_cannot_be_replaced(self):
        self.refused('invalid_input', request(custom_materials={'bare_concrete': {'alpha': [0.9] * 6}}))

    def test_unknown_preset(self):
        self.refused('unknown_preset', 'nope')

    def test_unsafe_presets(self):
        for name, code in UNSAFE.items():
            self.refused(code, name)


class Presets(Case):
    def test_names(self):
        self.assertEqual(set(engine.PRESETS), {*SAFE, *UNSAFE})

    def test_bare_garage(self):
        report = engine.audit(SAFE[0])
        self.assertEqual(report['flags'], ['OVER_REVERBERANT_BAND'])
        self.assertTrue(all(band['eyring_rt60_s'] > 1 for band in report['before'].values()))

    def test_balanced(self):
        report = engine.audit(SAFE[1])
        self.assertEqual({band['status'] for band in report['after'].values()}, {'in_window'})

    def test_thin_foam(self):
        report = engine.audit(SAFE[2])
        self.assertIn('OVER_DAMPED_DEAD_TREBLE', report['flags'])
        self.assertIn('BASS_TREBLE_TILT_IMBALANCE', report['flags'])
        self.assertIn('foam', report['recommendation'])

    def test_workshop(self):
        report = engine.audit(SAFE[3])
        self.assertIn('OVER_REVERBERANT_BAND', report['flags_before'])
        self.assertEqual(report['flags'], [])
        self.assertGreater(report['cost_per_100ms_usd'], 0)

    def test_deterministic(self):
        for name in SAFE:
            self.assertEqual(engine.audit(name), engine.audit(name))

    def test_preset_request_is_a_copy(self):
        engine.preset_request(SAFE[0])['room']['length_m'] = -1
        self.assertEqual(engine.audit(SAFE[0])['room']['length_m'], 6.0)


class Yaml(Case):
    def test_linter_is_clean_for_every_safe_preset(self):
        for name in SAFE:
            report = lint_dsp_config(engine.parse_yaml(engine.emit_camilladsp_yaml(name)))
            self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []), name)

    def test_cut_only_shelf_and_limiter(self):
        for name in SAFE:
            config = engine.parse_yaml(engine.emit_camilladsp_yaml(name))
            shelf = config['filters']['glare_shelf']['parameters']
            self.assertEqual(shelf['type'], 'Highshelf')
            self.assertLessEqual(shelf['gain'], 0)
            self.assertLessEqual(shelf['q'], 0.7071)
            self.assertLessEqual(config['filters']['trim']['parameters']['gain'], 0)
            self.assertTrue(-12 <= config['filters']['output_limiter']['parameters']['clip_limit'] <= -0.1)
            for step in config['pipeline']:
                self.assertEqual(step['names'][-1], 'output_limiter')

    def test_shelf_follows_the_treble(self):
        self.assertEqual(engine.glare_shelf_gain_db([1] * 4 + [0.65, 0.65]), 0)
        self.assertEqual(engine.glare_shelf_gain_db([1] * 4 + [1.65, 1.65]), -3)
        self.assertEqual(engine.glare_shelf_gain_db([math.inf] * 6), -4)
        self.assertEqual(engine.audit(SAFE[0])['camilladsp']['glare_shelf_gain_db'], -4)
        self.assertEqual(engine.audit(SAFE[1])['camilladsp']['glare_shelf_gain_db'], 0)

    def test_builder_refuses_unsafe_values(self):
        for fields in ({'shelf_gain_db': 0.1}, {'gain_db': 1}, {'shelf_q': 0.8}, {'limiter_dbfs': 0}):
            with self.assertRaises(engine.SurfaceAbsorptionError):
                engine.build_camilladsp_config(**fields)

    def test_render_refuses_a_changed_config(self):
        config = engine.build_camilladsp_config()
        config['filters']['trim']['parameters']['gain'] = 3.0
        with self.assertRaises(engine.SurfaceAbsorptionError) as caught:
            engine.render_yaml(config)
        self.assertEqual(caught.exception.code, 'unsafe_config')

    def test_broken_yaml_is_refused(self):
        for text in ('', 'nonsense', 'a:\n'):
            with self.assertRaises(engine.SurfaceAbsorptionError):
                engine.parse_yaml(text)


class Command(Case):
    def refusal(self, code, *args, stdin=None):
        done = cli(*args, '--json', stdin=stdin)
        self.assertEqual((done.returncode, done.stderr), (2, ''))
        self.assertEqual(json.loads(done.stdout)['error']['code'], code)

    def test_json_keys(self):
        done = cli('--preset', SAFE[2], '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        report = json.loads(done.stdout)
        self.assertLessEqual({
            'preset', 'room', 'bands_hz', 'before', 'after', 'flags', 'target_window_s', 'treatment_area_m2',
            'estimated_cost_usd', 'midband_rt60_reduction_ms', 'cost_per_100ms_usd', 'recommendation', 'read_only'},
            set(report))
        self.assertIs(report['read_only'], True)
        self.assertEqual(report['target_window_s'], [0.35, 0.65])
        self.assertEqual(set(report['room']), {'length_m', 'width_m', 'height_m', 'volume_m3', 'surface_area_m2'})
        for state in ('before', 'after'):
            self.assertEqual(list(report[state]), [str(band) for band in report['bands_hz']])
            for band in report[state].values():
                self.assertLessEqual({'sabins', 'alpha_bar', 'sabine_rt60_s', 'eyring_rt60_s'}, set(band))

    def test_safe_presets_exit_0(self):
        for name in SAFE:
            done = cli('--preset', name)
            self.assertEqual((done.returncode, done.stderr), (0, ''), name)
            self.assertIn(name, done.stdout)

    def test_default_preset(self):
        self.assertEqual(json.loads(cli('--json').stdout)['preset'], engine.DEFAULT_PRESET)

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        for name in engine.PRESETS:
            self.assertIn(name, done.stdout)

    def test_list_presets_json(self):
        listing = json.loads(cli('--list-presets', '--json').stdout)['presets']
        self.assertEqual({item['name']: item['refused'] for item in listing}, {**dict.fromkeys(SAFE), **UNSAFE})

    def test_emit_yaml(self):
        done = cli('--preset', SAFE[1], '--emit-yaml')
        self.assertEqual((done.returncode, done.stdout), (0, engine.emit_camilladsp_yaml(SAFE[1])))

    def test_unsafe_presets_exit_2(self):
        for name, code in UNSAFE.items():
            self.refusal(code, '--preset', name)

    def test_refusal_without_json_goes_to_stderr(self):
        for args in ((), ('--emit-yaml',)):
            done = cli('--preset', 'unsafe_alpha_above_1', *args)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertEqual(json.loads(done.stderr)['error']['code'], 'alpha_out_of_range')

    def test_invalid_arguments(self):
        for args in (('--boost',), ('--preset',), ('extra',), ('--emit-yaml',), ('--preset', 'x', '--list-presets')):
            self.refusal('invalid_arguments', *args)
        self.assertEqual(cli('--list-presets', '--emit-yaml').returncode, 2)

    def test_unknown_preset(self):
        self.refusal('unknown_preset', '--preset', 'nope')

    def test_input(self):
        done = cli('--input', '-', '--json', stdin=json.dumps(request()))
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout), engine.audit(request()))

    def test_unsafe_input_exits_2(self):
        for code, value in (('gain_boost_refused', request(camilladsp_gain_db=3)),
                            ('shelf_q_out_of_range', request(shelf_q=1)),
                            ('limiter_out_of_range', request(limiter_dbfs=0)),
                            ('thin_foam_only_refused', request(allow_thin_foam_only=True)),
                            ('invalid_room', {'room': {**ROOM, 'height_m': 0}}),
                            ('unknown_material', request(treatments=[patch('egg_boxes')])),
                            ('negative_area', request(treatments=[patch(area=-1)])),
                            ('negative_cost', request(treatments=[patch(cost_per_m2=-1)]))):
            self.refusal(code, '--input', '-', stdin=json.dumps(value))

    def test_malformed_input_exits_2(self):
        for text in ('', '{', '[]', 'null', '"' + SAFE[0] + '"', '{"room": 1, "room": 2}', '[' * 50000, ' ' * 70000):
            self.refusal('invalid_input', '--input', '-', stdin=text)
        self.refusal('invalid_input', '--input', 'no/such/file.json')


class Repository(Case):
    def test_runner_lists_it_once_and_last(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'surface_absorption_budget_engine.py'"), 1)
        self.assertIn("    'bass_trap_advisor.py',\n    'surface_absorption_budget_engine.py',\n)\n", text)

    def test_doc_links_resolve(self):
        links = re.findall(r'\]\(([^)#]+)', DOC.read_text(encoding='utf-8'))
        self.assertTrue(links)
        for link in links:
            self.assertTrue((DOC.parent / link).is_file(), link)

    def test_doc_examples_are_the_real_output(self):
        text = DOC.read_text(encoding='utf-8')
        own = re.search(r'```json\n(\{\n  "room".*?)\n```', text, re.S)[1]
        examples = re.findall(rf'```sh\npython3 -m {re.escape(MODULE)} ([^\n]*)\n```\n\n```\w+\n(.*?)\n```', text, re.S)
        self.assertEqual(len(examples), 5)
        for args, shown in examples:
            done = cli(*args.replace('my-garage.json', '-').split(), stdin=own)
            self.assertEqual((done.stdout + done.stderr).rstrip('\n'), shown, args)

    def test_doc_names_every_material_and_preset(self):
        text = DOC.read_text(encoding='utf-8')
        for name in (*engine.MATERIALS, *engine.PRESETS):
            self.assertIn(f'`{name}`', text)
        self.assertIn('15 materials: 8 base surfaces and 7 treatments', text)


if __name__ == '__main__':
    unittest.main()
