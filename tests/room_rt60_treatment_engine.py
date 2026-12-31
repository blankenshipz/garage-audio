"""The room RT60 engine: materials, reverberation formulas, clarity, flutter echo, the treatment planner and its limits.

Synthetic only: nothing here opens a device or a network socket, and all rooms are made up. The formulas are worked out
here again by other means where that is possible. Run it with
PYTHONPATH=. python3 -B tests/room_rt60_treatment_engine.py.
"""
import ast
import contextlib
import io
import itertools
import json
import math
import os
import random
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import room_rt60_treatment_engine as rt

MODULE = ROOT / 'garage_audio/room_rt60_treatment_engine.py'
GUIDE = ROOT / 'docs/room-rt60-treatment-engine.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '3', 'empty': '',
               'none': None, 'list': [3], 'dict': {}, 'complex': 1j, 'bytes': b'3', 'huge': 10 ** 400}
NOT_NAMES = (None, 0, True, '', 'unknown', 'FLOOR', [], {}, NAN, b'floor')
BANDS = (125, 250, 500, 1000, 2000, 4000)
SURFACES = ('floor', 'ceiling', 'front_wall', 'back_wall', 'left_wall', 'right_wall')
WALLS = SURFACES[2:]
MATERIALS = ('poured_concrete_slab', 'bare_concrete_wall', 'painted_cmu_block', 'gypsum_drywall_studs',
             'insulated_steel_garage_door', 'uninsulated_metal_garage_door', 'plywood_osb_sheathing',
             'exposed_wood_joists', 'glass_window', 'rubber_gym_matting', 'mineral_wool_2in_panel',
             'mineral_wool_4in_panel', 'superchunk_corner_bass_trap', 'perforated_slat_panel', 'carpet_on_pad')
NRC = {'poured_concrete_slab': 0.0, 'bare_concrete_wall': 0.05, 'painted_cmu_block': 0.05, 'gypsum_drywall_studs': 0.05,
       'insulated_steel_garage_door': 0.05, 'uninsulated_metal_garage_door': 0.10, 'plywood_osb_sheathing': 0.15,
       'exposed_wood_joists': 0.15, 'glass_window': 0.15, 'rubber_gym_matting': 0.10, 'mineral_wool_2in_panel': 0.95,
       'mineral_wool_4in_panel': 1.0, 'superchunk_corner_bass_trap': 1.0, 'perforated_slat_panel': 0.65,
       'carpet_on_pad': 0.55}
TARGETS = {'garage_workshop_balanced': (0.45, 0.65), 'music_listening_room': (0.35, 0.50),
           'home_gym_energetic': (0.55, 0.75), 'studio_nearfield': (0.25, 0.35)}
# preset: (target, verdict as it is, verdict after the plan)
PRESETS = {'two_car_bare_concrete_garage': ('garage_workshop_balanced', 'FAIL', 'PASS'),
           'drywall_woodshop_garage': ('garage_workshop_balanced', 'FAIL', 'PASS'),
           'home_gym_rubber_floor': ('home_gym_energetic', 'FAIL', 'PASS'),
           'basement_listening_room': ('music_listening_room', 'FAIL', 'PASS'),
           'metal_barn_workshop': ('garage_workshop_balanced', 'FAIL', 'PASS'),
           'treated_garage_studio': ('studio_nearfield', 'WARN', 'PASS'),
           'single_car_project_bay': ('garage_workshop_balanced', 'FAIL', 'PASS'),
           'three_car_open_shop': ('garage_workshop_balanced', 'FAIL', 'PASS'),
           'cinder_block_band_room': ('music_listening_room', 'FAIL', 'PASS')}
BARE = 'two_car_bare_concrete_garage'
STUDIO = 'treated_garage_studio'
METRICS = {'sabine_rt60_s', 'eyring_rt60_s', 'fitzroy_rt60_s', 'arau_puchades_rt60_s', 'effective_rt60_s', 'edt_s',
           'critical_distance_m', 'direct_to_reverberant_db', 'c50_db', 'c80_db', 'mean_absorption', 'model_selected'}
MODELS = {'eyring', 'fitzroy', 'arau_puchades'}


def room(material='bare_concrete_wall', length=6.0, width=5.0, height=2.5, **values):
    """A plain room; ``surfaces`` replaces single materials."""
    surfaces = {**dict.fromkeys(SURFACES, material), **values.pop('surfaces', {})}
    return {'length_m': length, 'width_m': width, 'height_m': height, 'surfaces': surfaces, **values}


def alphas(name):
    return tuple(rt.MATERIALS[name]['alpha_by_band'].values())


def flutter(alpha_a, alpha_b=None, span=5.0):
    return rt.flutter_echo([alpha_a] * 3, [alpha_a if alpha_b is None else alpha_b] * 3, span)


def json_numbers(value):
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, float):
            yield item


class Case(unittest.TestCase):
    def refused(self, start, function, *args, **kwargs):
        with self.assertRaises(rt.RoomRT60TreatmentError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        self.assertNotIn('\n', str(caught.exception))
        return caught.exception


# ---- materials -----------------------------------------------------------------------------------
class MaterialTests(Case):
    def test_the_library(self):
        self.assertEqual(set(rt.list_materials()), set(MATERIALS))

    def test_unknown_names(self):
        for name in NOT_NAMES:
            self.refused('material:', rt.get_material, name)

    def test_a_copy(self):
        rt.get_material('glass_window')['alpha_by_band'][125] = 0.9
        rt.list_materials()['glass_window']['alpha_by_band'][125] = 0.9
        self.assertEqual(rt.get_material('glass_window')['alpha_by_band'][125], 0.35)

    def test_nrc_rounds_to_the_nearest_step(self):
        for value, wanted in ((0.074, 0.05), (0.075, 0.10), (0.12, 0.10), (0.13, 0.15), (0.99, 1.0), (0.01, 0.0)):
            self.assertEqual(rt.noise_reduction_coefficient(dict.fromkeys(BANDS, value)), wanted)

    def test_nrc_takes_only_four_bands(self):
        value = {**dict.fromkeys(BANDS, 0.5), 125: 0.01, 4000: 0.99}
        self.assertEqual(rt.noise_reduction_coefficient(value), 0.5)

    def test_nrc_refuses(self):
        for value in (None, {}, [0.5] * 6, {250: 0.5}):
            self.refused('alpha_by_band:', rt.noise_reduction_coefficient, value)
        self.refused('alpha_by_band[500]', rt.noise_reduction_coefficient, {**dict.fromkeys(BANDS, 0.5), 500: True})

    def test_deeper_wool_takes_more_bass(self):
        thin, thick, corner = (alphas(name)[0] for name in MATERIALS[10:13])
        self.assertLess(thin, thick)
        self.assertLess(thick, corner)

    def test_a_panel_resonates_in_the_bass(self):
        for name in ('gypsum_drywall_studs', 'plywood_osb_sheathing', 'glass_window'):
            self.assertEqual(max(alphas(name)), alphas(name)[0])


def _add_material_tests():
    for name in MATERIALS:
        def bands(self, name=name):
            self.assertEqual(tuple(rt.get_material(name)['alpha_by_band']), BANDS)

        def bounds(self, name=name):
            for value in alphas(name):
                self.assertIs(type(value), float)
                self.assertTrue(0.005 <= value <= 0.99)

        def metadata(self, name=name):
            found = rt.get_material(name)
            self.assertEqual(set(found), {'display_name', 'category', 'typical_use', 'alpha_by_band', 'nrc'})
            self.assertTrue(all(found[key] for key in ('display_name', 'category', 'typical_use')))

        def nrc(self, name=name):
            self.assertEqual(rt.get_material(name)['nrc'], NRC[name])
            mean = sum(rt.get_material(name)['alpha_by_band'][band] for band in (250, 500, 1000, 2000)) / 4
            self.assertLessEqual(abs(NRC[name] - mean), 0.025 + 1e-9)

        def in_a_room(self, name=name):
            report = rt.analyze_room(room(name))
            for band, wanted in zip(BANDS, alphas(name)):
                found = report['acoustics']['bands'][str(band)]
                self.assertAlmostEqual(found['mean_absorption'], wanted, places=4)
                self.assertEqual(found['model_selected'], 'eyring')

        for test in (bands, bounds, metadata, nrc, in_a_room):
            setattr(MaterialTests, f'test_{name}_{test.__name__}', test)


# ---- formulas ------------------------------------------------------------------------------------
class ReverberationTests(Case):
    AREAS = (30.0, 25.0, 60.0)

    def test_sabine_by_hand(self):
        self.assertAlmostEqual(rt.sabine_rt60(100, 130, 0.1), 0.161 * 100 / 13)
        self.assertAlmostEqual(rt.sabine_rt60(100, 130, 0.1, 0.005), 0.161 * 100 / 15)

    def test_eyring_by_hand(self):
        self.assertAlmostEqual(rt.eyring_rt60(100, 130, 0.5), 16.1 / (130 * math.log(2)))
        self.assertAlmostEqual(rt.eyring_rt60(100, 130, 0.5, 0.005), 16.1 / (130 * math.log(2) + 2))

    def test_fitzroy_by_hand(self):
        wanted = sum(area / 115 * 0.161 * 80 / (-115 * math.log(1 - alpha))
                     for area, alpha in zip(self.AREAS, (0.1, 0.2, 0.4)))
        self.assertAlmostEqual(rt.fitzroy_rt60(80, self.AREAS, (0.1, 0.2, 0.4)), wanted)

    def test_arau_puchades_by_hand(self):
        wanted = math.prod((0.161 * 80 / (-115 * math.log(1 - alpha))) ** (area / 115)
                           for area, alpha in zip(self.AREAS, (0.1, 0.2, 0.4)))
        self.assertAlmostEqual(rt.arau_puchades_rt60(80, self.AREAS, (0.1, 0.2, 0.4)), wanted)

    def test_sabine_is_never_below_eyring(self):
        for alpha in (0.005, 0.05, 0.3, 0.7, 0.99):
            self.assertGreater(rt.sabine_rt60(80, 115, alpha), rt.eyring_rt60(80, 115, alpha))

    def test_arau_puchades_is_never_above_fitzroy(self):
        for values in itertools.product((0.01, 0.1, 0.5, 0.95), repeat=3):
            self.assertLessEqual(rt.arau_puchades_rt60(80, self.AREAS, values, 0.001),
                                 rt.fitzroy_rt60(80, self.AREAS, values, 0.001) * (1 + 1e-12))

    def test_all_fall_with_absorption(self):
        for function, args in ((rt.sabine_rt60, lambda a: (80, 115, a)), (rt.eyring_rt60, lambda a: (80, 115, a)),
                               (rt.fitzroy_rt60, lambda a: (80, self.AREAS, (0.1, a, 0.2))),
                               (rt.arau_puchades_rt60, lambda a: (80, self.AREAS, (0.1, a, 0.2)))):
            values = [function(*args(alpha)) for alpha in (0.01, 0.05, 0.2, 0.5, 0.9, 0.99)]
            self.assertEqual(values, sorted(values, reverse=True))
            self.assertEqual(len(set(values)), len(values))

    def test_all_fall_with_the_air(self):
        for function, args in ((rt.sabine_rt60, (80, 115, 0.1)), (rt.eyring_rt60, (80, 115, 0.1)),
                               (rt.fitzroy_rt60, (80, self.AREAS, (0.1, 0.2, 0.3))),
                               (rt.arau_puchades_rt60, (80, self.AREAS, (0.1, 0.2, 0.3)))):
            self.assertGreater(function(*args), function(*args, 0.006))

    def test_a_rubber_floor_in_concrete_diverges(self):
        """Two hard axes and one that absorbs: the mean absorption alone promises too short a decay."""
        areas, values = (30.0, 25.0, 66.0), (0.03, 0.03, 0.30)
        total = sum(areas)
        eyring = rt.eyring_rt60(82, total, sum(a * b for a, b in zip(areas, values)) / total)
        fitzroy, arau = rt.fitzroy_rt60(82, areas, values), rt.arau_puchades_rt60(82, areas, values)
        self.assertGreater(fitzroy, 1.8 * eyring)
        self.assertGreater(arau, 1.2 * eyring)
        self.assertGreater(fitzroy, arau)

    def test_a_wool_ceiling_diverges_in_a_room(self):
        found = rt.analyze_room(room(surfaces={'floor': 'rubber_gym_matting', 'ceiling': 'mineral_wool_4in_panel'}))
        band = found['acoustics']['bands']['1000']
        self.assertEqual(band['model_selected'], 'arau_puchades')
        self.assertGreater(band['fitzroy_rt60_s'], 2 * band['eyring_rt60_s'])
        self.assertGreater(band['effective_rt60_s'], 1.2 * band['eyring_rt60_s'])

    def test_wrong_lists(self):
        for function in (rt.fitzroy_rt60, rt.arau_puchades_rt60):
            for areas, values in (((1, 2), (0.1, 0.1)), ((1, 2, 3), (0.1, 0.1)), (None, (0.1,) * 3), ((1, 2, 3), 0.1)):
                self.refused('areas_m2:', function, 80, areas, values)
            self.refused('areas_m2:', function, 80, (1, 0, 3), (0.1,) * 3)
            self.refused('alpha:', function, 80, (1, 2, 3), (0.1, 1.0, 0.1))

    def test_a_larger_room_decays_longer(self):
        self.assertGreater(rt.sabine_rt60(200, 210, 0.1), rt.sabine_rt60(100, 130, 0.1))


def _add_uniform_tests():
    areas = ReverberationTests.AREAS
    for number, alpha in enumerate((0.005, 0.01, 0.02, 0.03, 0.05, 0.2, 0.6, 0.99)):
        def agree(self, alpha=alpha):
            eyring = rt.eyring_rt60(80, 115, alpha, 0.001)
            self.assertAlmostEqual(rt.fitzroy_rt60(80, areas, (alpha,) * 3, 0.001) / eyring, 1, places=12)
            self.assertAlmostEqual(rt.arau_puchades_rt60(80, areas, (alpha,) * 3, 0.001) / eyring, 1, places=12)
            if alpha <= 0.05:
                self.assertAlmostEqual(rt.sabine_rt60(80, 115, alpha, 0.001) / eyring, 1, delta=0.6 * alpha)

        setattr(ReverberationTests, f'test_an_even_room_{number}', agree)


class ModelTests(Case):
    def test_an_even_room(self):
        name, value, reason = rt.select_model(1.0, 1.05, 1.02, 1.49)
        self.assertEqual((name, value), ('eyring', 1.0))
        self.assertIn('1.49', reason)

    def test_an_uneven_room(self):
        self.assertEqual(rt.select_model(1.0, 1.32, 1.2, 1.5)[:2], ('fitzroy', 1.32))

    def test_a_very_uneven_room(self):
        self.assertEqual(rt.select_model(1.0, 1.33, 1.2, 9.0)[:2], ('arau_puchades', 1.2))

    def test_contrast(self):
        self.assertEqual(rt.absorption_contrast((0.2, 0.2, 0.2)), 1)
        self.assertAlmostEqual(rt.absorption_contrast((0.1, 0.19, 0.1)), 2)

    def test_contrast_refuses(self):
        for value in (None, [], 0.1, 'x'):
            self.refused('alphas:', rt.absorption_contrast, value)
        self.refused('alphas:', rt.absorption_contrast, [0.1, NAN])

    def test_select_refuses(self):
        for index, name in enumerate(('eyring_s', 'fitzroy_s', 'arau_puchades_s', 'contrast')):
            for value in (0, -1, NAN, True, None):
                values = [1.0, 1.0, 1.0, 1.0]
                values[index] = value
                self.refused(name, rt.select_model, *values)


class AirTests(Case):
    # dB/km from table 2 of ISO 9613-2, by temperature and humidity. It has 3981 Hz where the engine takes 4000 Hz.
    TABLE = {(10, 70): (0.4, 1.0, 1.9, 3.7, 9.7, 32.8), (20, 70): (0.3, 1.1, 2.8, 5.0, 9.0, 22.9),
             (30, 70): (0.3, 1.0, 3.1, 7.4, 12.7, 23.1), (15, 50): (0.5, 1.2, 2.2, 4.2, 10.8, 36.2)}

    def test_rises_with_the_frequency(self):
        values = [rt.air_attenuation(band) for band in BANDS]
        self.assertEqual(values, sorted(values))
        self.assertGreater(values[0], 0)

    def test_dry_air_takes_more_treble(self):
        self.assertGreater(rt.air_attenuation(4000, 20, 15), rt.air_attenuation(4000, 20, 60))

    def test_refuses(self):
        for value in (0, -1, NAN, True, None):
            self.refused('frequency_hz', rt.air_attenuation, value)
        self.refused('temperature_c', rt.air_attenuation, 1000, 51)
        self.refused('relative_humidity_pct', rt.air_attenuation, 1000, 20, 4)

    def test_speed_of_sound(self):
        self.assertAlmostEqual(rt.speed_of_sound(20), 343.2, places=1)
        self.assertAlmostEqual(rt.speed_of_sound(0), 331.3)


def _add_air_tests():
    for (temperature, humidity), row in AirTests.TABLE.items():
        def table(self, temperature=temperature, humidity=humidity, row=row):
            for band, wanted in zip(BANDS, row):
                found = rt.air_attenuation(band, temperature, humidity) * 10000 / math.log(10)
                self.assertAlmostEqual(found, wanted, delta=0.051 + 0.015 * wanted)

        setattr(AirTests, f'test_iso_table_{temperature}_c_{humidity}_pct', table)


class ListenerTests(Case):
    def test_schroeder_by_hand(self):
        self.assertAlmostEqual(rt.schroeder_frequency(0.5, 50), 200)

    def test_schroeder_monotonic(self):
        self.assertGreater(rt.schroeder_frequency(2, 50), rt.schroeder_frequency(1, 50))
        self.assertGreater(rt.schroeder_frequency(1, 50), rt.schroeder_frequency(1, 100))

    def test_critical_distance_by_hand(self):
        self.assertAlmostEqual(rt.critical_distance(2, 100, 0.5), 0.057 * 20)

    def test_critical_distance_monotonic(self):
        base = rt.critical_distance(2, 100, 0.5)
        self.assertGreater(rt.critical_distance(4, 100, 0.5), base)
        self.assertGreater(rt.critical_distance(2, 150, 0.5), base)
        self.assertLess(rt.critical_distance(2, 100, 0.6), base)

    def test_critical_distance_is_that_of_the_room_constant(self):
        volume, surface, alpha = 100, 130, 0.01
        constant = surface * alpha / (1 - alpha)
        wanted = math.sqrt(2 * constant / (16 * math.pi))
        found = rt.critical_distance(2, volume, rt.sabine_rt60(volume, surface, alpha))
        self.assertAlmostEqual(found / wanted, 1, delta=0.02)

    def test_direct_ratio(self):
        self.assertEqual(rt.direct_to_reverberant_db(1.5, 1.5), 0)
        self.assertAlmostEqual(rt.direct_to_reverberant_db(1, 10), -20)
        self.assertAlmostEqual(rt.direct_to_reverberant_db(1, 1) - rt.direct_to_reverberant_db(1, 2), 6.0206, places=4)

    def test_clarity_by_integration(self):
        """Sum the energy of the decay in small steps, with the direct sound in the early part."""
        for rt60, limit, ratio in ((0.5, 50, None), (0.5, 80, None), (1.4, 50, -6.0), (0.3, 80, 3.0)):
            step, rate = 1e-5, 6 * math.log(10) / rt60
            energy = [math.exp(-rate * (index + 0.5) * step) * rate * step for index in range(int(4 * rt60 / step))]
            split = round(limit / 1000 / step)
            early = sum(energy[:split]) + (0 if ratio is None else 10 ** (ratio / 10))
            self.assertAlmostEqual(rt.clarity_db(rt60, limit, ratio), 10 * math.log10(early / sum(energy[split:])),
                                   places=3)

    def test_clarity_falls_with_the_decay(self):
        for limit in (50, 80):
            values = [rt.clarity_db(time, limit, -5) for time in (0.05, 0.2, 0.5, 1, 3, 10)]
            self.assertEqual(values, sorted(values, reverse=True))

    def test_c80_is_above_c50(self):
        for time, ratio in itertools.product((0.05, 0.5, 5), (None, -20, 0, 10)):
            self.assertGreater(rt.clarity_db(time, 80, ratio), rt.clarity_db(time, 50, ratio))

    def test_the_direct_sound_helps(self):
        values = [rt.clarity_db(1, 50, ratio) for ratio in (None, -20, -5, 0, 10)]
        self.assertEqual(values, sorted(values))

    def test_clarity_stays_finite(self):
        for time, ratio in itertools.product((1e-6, 1e-3, 1, 1e6), (None, -200, 0, 200)):
            self.assertTrue(math.isfinite(rt.clarity_db(time, 50, ratio)))

    def test_edt_by_the_decay_curve(self):
        """Ten decibel below the whole energy, by bisection on the backward integral."""
        for rt60, ratio in ((0.6, -10.0), (1.2, 0.0), (0.4, 5.0)):
            direct = 10 ** (ratio / 10)
            low, high = 0.0, rt60
            for _ in range(100):
                middle = (low + high) / 2
                level = 10 * math.log10(10 ** (-6 * middle / rt60) / (1 + direct))
                low, high = (middle, high) if level > -10 else (low, middle)
            self.assertAlmostEqual(rt.early_decay_time(rt60, ratio), 6 * low)

    def test_edt_edges(self):
        self.assertEqual(rt.early_decay_time(0.7), 0.7)
        self.assertEqual(rt.early_decay_time(0.7, 20), 0)
        self.assertLess(rt.early_decay_time(0.7, 0), 0.7)

    def test_a_ratio_out_of_range(self):
        for function, args in ((rt.clarity_db, (1, 50)), (rt.early_decay_time, (1,))):
            for value in (201, -201, NAN, INF, True, '3'):
                self.refused('direct_to_reverberant', function, *args, value)


def _add_formula_refusal_tests():
    """Each argument of each formula against everything that is no positive number."""
    cases = {'sabine_rt60': {'volume_m3': 80, 'surface_m2': 115, 'alpha': 0.1},
             'eyring_rt60': {'volume_m3': 80, 'surface_m2': 115, 'alpha': 0.1},
             'schroeder_frequency': {'rt60_s': 1, 'volume_m3': 80},
             'critical_distance': {'directivity_q': 2, 'volume_m3': 80, 'rt60_s': 1},
             'direct_to_reverberant_db': {'critical_distance_m': 1, 'listening_distance_m': 2},
             'clarity_db': {'rt60_s': 1, 'early_ms': 50}, 'early_decay_time': {'rt60_s': 1}}
    for function, values in cases.items():
        for name in values:
            def refuses(self, function=function, values=values, name=name):
                for value in (*NOT_NUMBERS.values(), 0, -1):
                    self.refused(name, getattr(rt, function), **{**values, name: value})

            setattr(ListenerTests, f'test_{function}_refuses_{name}', refuses)


class FlutterTests(Case):
    def test_by_hand(self):
        found = rt.flutter_echo([0.1, 0.2, 0.3], [0.5, 0.5, 0.5], 5, 340)
        product = (0.45 + 0.4 + 0.35) / 3
        self.assertAlmostEqual(found['reflection_product'], product)
        self.assertAlmostEqual(found['round_trip_ms'], 10 / 0.34)
        self.assertAlmostEqual(found['flutter_decay_s'], 60 * 10 / 340 / (-10 * math.log10(product)))

    def test_every_severity(self):
        self.assertEqual([flutter(alpha)['severity'] for alpha in (0.03, 0.10, 0.20, 0.50)],
                         ['critical', 'high', 'moderate', 'low'])

    def test_falls_with_absorption_on_either_side(self):
        for pairs in (((0.05, 0.05), (0.05, 0.3), (0.05, 0.9)), ((0.05, 0.05), (0.3, 0.05), (0.9, 0.05))):
            values = [flutter(*pair)['flutter_decay_s'] for pair in pairs]
            self.assertEqual(values, sorted(values, reverse=True))

    def test_both_sides_count_alike(self):
        self.assertEqual(flutter(0.1, 0.4), flutter(0.4, 0.1))

    def test_a_longer_span_rings_longer(self):
        self.assertGreater(flutter(0.05, span=10)['flutter_decay_s'], flutter(0.05, span=2.5)['flutter_decay_s'])

    def test_one_absorbing_wall_is_enough(self):
        self.assertEqual(flutter(0.02, 0.95)['severity'], 'low')

    def test_axes_of_a_room(self):
        found = rt.analyze_room(room(surfaces={'left_wall': 'mineral_wool_2in_panel'}))['acoustics']['flutter_echo']
        self.assertEqual({axis: item['severity'] for axis, item in found['axes'].items()},
                         {'x': 'low', 'y': 'critical', 'z': 'high'})
        self.assertEqual(found['overall_severity'], 'critical')
        self.assertEqual({axis: item['span_m'] for axis, item in found['axes'].items()}, {'x': 5, 'y': 6, 'z': 2.5})

    def test_the_surfaces_of_the_axes(self):
        axes = rt.analyze_room(BARE)['acoustics']['flutter_echo']['axes']
        self.assertEqual({axis: item['surfaces'] for axis, item in axes.items()},
                         {'x': ['left_wall', 'right_wall'], 'y': ['front_wall', 'back_wall'],
                          'z': ['floor', 'ceiling']})

    def test_refuses(self):
        for value in (None, [0.1], [0.1] * 4, 0.1):
            self.refused('alphas_a', rt.flutter_echo, value, [0.1] * 3, 5)
            self.refused('alphas_b', rt.flutter_echo, [0.1] * 3, value, 5)
        for value in (NAN, True, 0, 1, None):
            self.refused('alphas_a', rt.flutter_echo, [0.1, value, 0.1], [0.1] * 3, 5)
        for value in (0, -1, NAN, INF, True, '5'):
            self.refused('span_m', rt.flutter_echo, [0.1] * 3, [0.1] * 3, value)
            self.refused('sound_speed_mps', rt.flutter_echo, [0.1] * 3, [0.1] * 3, 5, value)


# ---- room ----------------------------------------------------------------------------------------
class RoomTests(Case):
    def test_geometry(self):
        found = rt.load_room(room(length=6, width=5, height=2.5))
        self.assertEqual((found.volume, found.surface_area, found.wall_area), (75, 115, 55))
        self.assertEqual({name: found.area(name) for name in SURFACES},
                         {'floor': 30, 'ceiling': 30, 'front_wall': 12.5, 'back_wall': 12.5, 'left_wall': 15,
                          'right_wall': 15})

    def test_defaults(self):
        found = rt.load_room(room())
        self.assertEqual((found.speaker_directivity_q, found.listening_distance_m, found.temperature_c,
                          found.relative_humidity_pct, found.overrides), (2.0, 2.5, 20.0, 50.0, ()))

    def test_an_override_takes_its_area(self):
        door = {'surface': 'front_wall', 'material': 'glass_window', 'area_m2': 5.0}
        plain, changed = (rt.load_room(room(overrides=items)).absorption() for items in ([], [door]))
        for index in range(6):
            difference = 5 * (alphas('glass_window')[index] - alphas('bare_concrete_wall')[index])
            self.assertAlmostEqual(changed['front_wall'][index] - plain['front_wall'][index], difference)
        self.assertEqual(changed['back_wall'], plain['back_wall'])

    def test_a_whole_wall_as_an_override(self):
        door = {'surface': 'front_wall', 'material': 'glass_window', 'area_m2': 12.5}
        by_override = rt.load_room(room(overrides=[door])).absorption()
        by_surface = rt.load_room(room(surfaces={'front_wall': 'glass_window'})).absorption()
        for found, wanted in zip(by_override['front_wall'], by_surface['front_wall']):
            self.assertAlmostEqual(found, wanted)

    def test_overrides_larger_than_the_wall(self):
        half = {'surface': 'front_wall', 'material': 'glass_window', 'area_m2': 6.3}
        self.refused('overrides:', rt.load_room, room(overrides=[half, half]))
        self.refused('overrides:', rt.load_room, {'height_m': 1.5}, BARE)

    def test_wrong_overrides(self):
        good = {'surface': 'floor', 'material': 'rubber_gym_matting', 'area_m2': 3}
        for name in good:
            self.refused(f'overrides[0].{name}', rt.load_room,
                         room(overrides=[{key: value for key, value in good.items() if key != name}]))
        for name in ('surface', 'material'):
            for value in NOT_NAMES:
                self.refused(f'overrides[0].{name}', rt.load_room, room(overrides=[{**good, name: value}]))
        for value in (*NOT_NUMBERS.values(), 0, -1):
            self.refused('overrides[0].area_m2', rt.load_room, room(overrides=[{**good, 'area_m2': value}]))
        for value in ('', 'x' * 65, 'a\nb', 3, None):
            self.refused('overrides[0].label', rt.load_room, room(overrides=[{**good, 'label': value}]))
        for value in (None, {}, 'x', [good] * 33):
            self.refused('overrides:', rt.load_room, room(overrides=value))
        for value in (None, 3, [good]):
            self.refused('overrides[0]', rt.load_room, room(overrides=[value]))
        self.refused('overrides[0]', rt.load_room, room(overrides=[{**good, 'gain_db': 3}]))

    def test_wrong_surfaces(self):
        for name in SURFACES:
            for value in NOT_NAMES:
                self.refused(f'surfaces.{name}', rt.load_room, room(surfaces={name: value}))
            given = room()
            del given['surfaces'][name]
            self.assertEqual(self.refused(f'surfaces.{name}', rt.load_room, given).code, 'missing_field')
        self.refused('surfaces', rt.load_room, {**room(), 'surfaces': []})
        self.refused('surfaces', rt.load_room, room(surfaces={'roof': 'glass_window'}))

    def test_unknown_field(self):
        self.assertEqual(self.refused('room', rt.load_room, {**room(), 'boost_db': 3}).code, 'unknown_field')
        self.assertNotIn('\n', self.refused('room', rt.load_room, {**room(), 'a\nb': 3}).message)

    def test_nothing_given(self):
        self.refused('room', rt.load_room)
        self.refused('length_m', rt.load_room, {})
        for value in ([], 'x', 3):
            self.refused('room', rt.load_room, value)

    def test_unknown_preset(self):
        for name in NOT_NAMES[1:]:
            self.refused('preset', rt.load_room, None, name)

    def test_values_over_a_preset(self):
        found = rt.load_room({'length_m': 8, 'surfaces': {'ceiling': 'exposed_wood_joists'}}, BARE)
        self.assertEqual((found.length_m, found.width_m), (8, 6.1))
        self.assertEqual((found.surfaces['ceiling'], found.surfaces['floor']),
                         ('exposed_wood_joists', 'poured_concrete_slab'))
        self.assertEqual(len(found.overrides), 1)
        self.assertEqual(rt.load_room({'overrides': []}, BARE).overrides, ())

    def test_the_listener_is_in_the_room(self):
        diagonal = math.hypot(6, 5, 2.5)
        rt.load_room(room(listening_distance_m=diagonal - 0.01))
        self.refused('listening_distance_m', rt.load_room, room(listening_distance_m=diagonal + 0.01))

    def test_round_trip(self):
        for name in PRESETS:
            first = rt.load_room(preset=name)
            again = rt.load_room(json.loads(json.dumps(first.to_dict())))
            self.assertEqual(first, again)

    def test_the_given_dict_is_not_changed(self):
        given = room(overrides=[{'surface': 'floor', 'material': 'carpet_on_pad', 'area_m2': 3}])
        before = json.dumps(given)
        rt.plan_room_treatment(given)
        self.assertEqual(json.dumps(given), before)

    def test_deep_and_cyclic_values(self):
        value = []
        for _ in range(100_000):
            value = [value]
        self.assertEqual(self.refused('room', rt.load_room, room(overrides=value)).code, 'too_deep')
        cycle = {}
        cycle['a'] = cycle
        self.assertEqual(self.refused('room', rt.load_room, cycle).code, 'too_deep')


def _add_room_number_tests():
    names = {'length_m': (1, 40), 'width_m': (1, 40), 'height_m': (1, 12), 'listening_distance_m': (0.1, 60),
             'speaker_directivity_q': (0.01, 100), 'temperature_c': (-20, 50), 'relative_humidity_pct': (5, 100)}
    for name, (low, high) in names.items():
        for title, value in {**NOT_NUMBERS, 'below': low - 1e-6, 'above': high + 1e-6, 'negative': -30}.items():
            def refuses(self, name=name, value=value):
                self.refused(name, rt.load_room, {**room(), name: value})

            setattr(RoomTests, f'test_{name}_refuses_{title}', refuses)

        def bounds(self, name=name, low=low, high=high):
            for value in (low, high):
                self.assertEqual(rt._number(value, name), value)

        setattr(RoomTests, f'test_{name}_bounds', bounds)


# ---- analysis ------------------------------------------------------------------------------------
class AnalysisTests(Case):
    KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'verdict', 'target_met', 'room', 'target',
            'acoustics', 'findings', 'notes', 'safety', 'dsp_handoff', 'assumptions', 'safety_note'}

    def test_keys(self):
        found = rt.analyze_room(BARE)
        self.assertEqual(set(found), self.KEYS)
        self.assertEqual((found['applied'], found['live_sound_changed']), (False, False))

    def test_every_band_has_every_result(self):
        found = rt.analyze_room(BARE)['acoustics']
        self.assertEqual(tuple(found['bands']), tuple(map(str, BANDS)))
        for band in found['bands'].values():
            self.assertLessEqual(METRICS, set(band))
            self.assertIn(band['model_selected'], MODELS)
            self.assertTrue(band['model_reason'])
        self.assertLessEqual(METRICS, set(found['mid_band']))

    def test_the_mid_band_is_the_mean(self):
        found = rt.analyze_room('home_gym_rubber_floor')['acoustics']
        for name in ('sabine_rt60_s', 'eyring_rt60_s', 'fitzroy_rt60_s', 'arau_puchades_rt60_s', 'effective_rt60_s'):
            mean = (found['bands']['500'][name] + found['bands']['1000'][name]) / 2
            self.assertAlmostEqual(found['mid_band'][name], mean, delta=1e-4)

    def test_the_whole_chain_again(self):
        """The bare garage, worked out here from the areas."""
        length, width, height, door = 6.1, 6.1, 2.7, 10.4
        volume, floor, wall = length * width * height, length * width, length * height
        times = []
        for index in (2, 3):
            slab, concrete, steel = (alphas(name)[index] for name in (
                'poured_concrete_slab', 'bare_concrete_wall', 'insulated_steel_garage_door'))
            axes = (concrete, (2 * wall * concrete + door * (steel - concrete)) / (2 * wall), (slab + concrete) / 2)
            areas, total = (2 * wall, 2 * wall, 2 * floor), 4 * wall + 2 * floor
            air = 4 * rt.air_attenuation(BANDS[index]) * volume
            single = [0.161 * volume / (-total * math.log(1 - alpha) + air) for alpha in axes]
            mean = sum(area * alpha for area, alpha in zip(areas, axes)) / total
            times.append((0.161 * volume / (total * mean + air), 0.161 * volume / (-total * math.log(1 - mean) + air),
                          sum(area / total * time for area, time in zip(areas, single)),
                          math.prod(time ** (area / total) for area, time in zip(areas, single))))
        mid = rt.analyze_room(BARE)['acoustics']['mid_band']
        for index, name in enumerate(('sabine_rt60_s', 'eyring_rt60_s', 'fitzroy_rt60_s', 'arau_puchades_rt60_s')):
            self.assertAlmostEqual(mid[name], (times[0][index] + times[1][index]) / 2, places=3)

    def test_the_listener_values_follow_from_the_decay(self):
        found = rt.analyze_room(BARE)
        mid, volume = found['acoustics']['mid_band'], 6.1 * 6.1 * 2.7
        time = mid['effective_rt60_s']
        self.assertAlmostEqual(found['acoustics']['schroeder_hz'], 2000 * math.sqrt(time / volume), delta=0.02)
        self.assertAlmostEqual(mid['critical_distance_m'], 0.057 * math.sqrt(2 * volume / time), places=3)
        self.assertAlmostEqual(mid['direct_to_reverberant_db'], 20 * math.log10(mid['critical_distance_m'] / 3),
                               delta=2e-3)
        self.assertAlmostEqual(mid['c50_db'], rt.clarity_db(time, 50, mid['direct_to_reverberant_db']), places=3)
        self.assertAlmostEqual(mid['c80_db'], rt.clarity_db(time, 80, mid['direct_to_reverberant_db']), places=3)

    def test_sitting_closer_is_clearer(self):
        near, far = (rt.analyze_room(room(listening_distance_m=distance))['acoustics']['mid_band']
                     for distance in (0.5, 4))
        for name in ('c50_db', 'c80_db', 'direct_to_reverberant_db'):
            self.assertGreater(near[name], far[name])
        self.assertLess(near['edt_s'], far['edt_s'])
        self.assertEqual(near['effective_rt60_s'], far['effective_rt60_s'])

    def test_a_narrow_speaker_is_clearer(self):
        wide, narrow = (rt.analyze_room(room(speaker_directivity_q=q))['acoustics']['mid_band'] for q in (1, 10))
        self.assertGreater(narrow['c50_db'], wide['c50_db'])

    def test_dry_air_shortens_the_treble(self):
        dry, damp = (rt.analyze_room(room(relative_humidity_pct=value))['acoustics']['bands']['4000']
                     for value in (15, 60))
        self.assertLess(dry['effective_rt60_s'], damp['effective_rt60_s'])

    def test_verdicts_at_the_edges(self):
        base = rt._Field(rt.load_room(preset=BARE)).report(rt.load_room(preset=BARE).absorption())
        base['flutter_echo']['overall_severity'] = 'low'
        base['mid_band'].update(c50_db=5.0, c80_db=9.0)
        target = rt.TARGETS['garage_workshop_balanced']
        for time, wanted, met in ((0.4499, 'WARN', False), (0.45, 'PASS', True), (0.65, 'PASS', True),
                                  (0.6501, 'WARN', False), (0.8125, 'WARN', False), (0.8126, 'FAIL', False)):
            base['mid_band']['effective_rt60_s'] = time
            self.assertEqual(rt._judge(base, target)[:2], (wanted, met), time)

    def test_flutter_alone_warns(self):
        field = rt.load_room(preset=BARE)
        base = rt._Field(field).report(field.absorption())
        base['mid_band'].update(effective_rt60_s=0.5, c50_db=5.0, c80_db=9.0)
        for severity, wanted in zip(rt.SEVERITIES, ('PASS', 'PASS', 'WARN', 'WARN')):
            base['flutter_echo']['overall_severity'] = severity
            self.assertEqual(rt._judge(base, rt.TARGETS['garage_workshop_balanced'])[:2], (wanted, True))

    def test_low_clarity_warns(self):
        field = rt.load_room(preset=BARE)
        base = rt._Field(field).report(field.absorption())
        base['flutter_echo']['overall_severity'] = 'low'
        for values in ({'c50_db': 1.9, 'c80_db': 9.0}, {'c50_db': 5.0, 'c80_db': 4.9}):
            base['mid_band'].update(effective_rt60_s=0.5, **values)
            self.assertEqual(rt._judge(base, rt.TARGETS['garage_workshop_balanced'])[:2], ('WARN', False))

    def test_a_dry_room_warns(self):
        found = rt.analyze_room(room('mineral_wool_4in_panel'))
        self.assertEqual((found['verdict'], found['target_met']), ('WARN', False))
        self.assertIn('RT60_TOO_SHORT', [item['code'] for item in found['findings']])

    def test_a_long_bass_is_noted(self):
        self.assertTrue(rt.analyze_room(room('mineral_wool_2in_panel'))['notes'])
        self.assertEqual(rt.analyze_room(BARE)['notes'], [])

    def test_unknown_targets(self):
        for name in NOT_NAMES:
            self.refused('target', rt.analyze_room, BARE, name)
            self.refused('target', rt.plan_room_treatment, BARE, name)

    def test_takes_a_spec_a_dict_and_a_name(self):
        spec = rt.load_room(preset=BARE)
        self.assertEqual(rt.analyze_room(spec), rt.analyze_room(BARE))
        self.assertEqual(rt.analyze_room(spec.to_dict()), rt.analyze_room(BARE))


# ---- presets and targets -------------------------------------------------------------------------
class PresetTests(Case):
    def test_the_list(self):
        self.assertEqual(set(rt.list_presets()), set(PRESETS))

    def test_a_copy(self):
        rt.list_presets()[BARE]['room']['length_m'] = 1
        self.assertEqual(rt.list_presets()[BARE]['room']['length_m'], 6.1)


def _add_preset_tests():
    for name, (target, before, after) in PRESETS.items():
        def values(self, name=name, target=target):
            found = rt.list_presets()[name]
            self.assertEqual(found['target'], target)
            self.assertTrue(found['description'])
            rt.load_room(found['room'])

        def analyze(self, name=name, target=target, before=before):
            found = rt.analyze_room(name, target)
            self.assertEqual((found['verdict'], found['ok']), (before, before != 'FAIL'))
            self.assertTrue(all(map(math.isfinite, json_numbers(found))))

        def plan(self, name=name, target=target, after=after):
            found = rt.plan_room_treatment(name, target)
            self.assertEqual((found['verdict'], found['target_met']), (after, after == 'PASS'))
            low, high = TARGETS[target]
            self.assertTrue(low <= found['after']['mid_band']['effective_rt60_s'] <= high)
            self.assertIn(found['after']['flutter_echo']['overall_severity'], ('low', 'moderate'))

        def improves(self, name=name, target=target):
            found = rt.plan_room_treatment(name, target)
            for band in map(str, BANDS):
                old, new = found['before']['bands'][band], found['after']['bands'][band]
                for model in ('sabine', 'eyring', 'fitzroy', 'arau_puchades'):
                    self.assertLess(new[f'{model}_rt60_s'], old[f'{model}_rt60_s'])
            old, new = found['before'], found['after']
            for key in ('c50_db', 'c80_db', 'critical_distance_m', 'direct_to_reverberant_db'):
                self.assertGreater(new['mid_band'][key], old['mid_band'][key])
            self.assertLess(new['schroeder_hz'], old['schroeder_hz'])

        def before_is_the_analysis(self, name=name, target=target):
            self.assertEqual(rt.plan_room_treatment(name, target)['before'], rt.analyze_room(name, target)['acoustics'])

        def limits(self, name=name, target=target):
            PlannerTests.check_limits(self, rt.plan_room_treatment(name, target))

        def same_again(self, name=name, target=target):
            first, second = (json.dumps(rt.plan_room_treatment(name, target)) for _ in range(2))
            self.assertEqual(first, second)

        def round_trip(self, name=name, target=target):
            for found in (rt.analyze_room(name, target), rt.plan_room_treatment(name, target)):
                self.assertEqual(json.loads(json.dumps(found, allow_nan=False)), found)

        def after_again(self, name=name, target=target):
            PlannerTests.check_after(self, name, rt.plan_room_treatment(name, target))

        for test in (values, analyze, plan, improves, before_is_the_analysis, limits, same_again, round_trip,
                     after_again):
            setattr(PresetTests, f'test_{name}_{test.__name__}', test)


class TargetTests(Case):
    def test_the_list(self):
        self.assertEqual({name: tuple(item['rt60_s']) for name, item in rt.list_targets().items()}, TARGETS)

    def test_a_copy(self):
        rt.list_targets()['studio_nearfield']['description'] = ''
        self.assertTrue(rt.list_targets()['studio_nearfield']['description'])


def _add_target_tests():
    for name, (low, high) in TARGETS.items():
        def clarity(self, name=name, high=high):
            """Even without direct sound the longest allowed decay has the clarity of the target."""
            found = rt.list_targets()[name]
            for field, limit in (('c50_db', 50), ('c80_db', 80)):
                self.assertLess(found[field][0], found[field][1])
                self.assertGreaterEqual(rt.clarity_db(high, limit), found[field][0])

        def plan(self, name=name, low=low, high=high):
            found = rt.plan_room_treatment(BARE, name, max_wall_coverage_pct=80)
            self.assertEqual((found['verdict'], found['target']['name']), ('PASS', name))
            self.assertTrue(low <= found['after']['mid_band']['effective_rt60_s'] <= high)

        for test in (clarity, plan):
            setattr(TargetTests, f'test_{name}_{test.__name__}', test)


# ---- planner -------------------------------------------------------------------------------------
class PlannerTests(Case):
    PLACES = {'front_left': ('front_wall', 'left_wall'), 'front_right': ('front_wall', 'right_wall'),
              'back_left': ('back_wall', 'left_wall'), 'back_right': ('back_wall', 'right_wall')}

    def check_limits(self, found):
        """Everything stays within the budget, the coverage and what each surface has."""
        spec = rt.load_room({name: found['room'][name] for name in rt.ROOM_FIELDS})
        traps, panels, clouds = found['treatment']['items']
        limits, bill = found['constraints'], found['treatment']
        self.assertLessEqual(bill['wall_coverage_pct'], limits['max_wall_coverage_pct'] + 1e-3)
        self.assertLessEqual(bill['ceiling_coverage_pct'], 60)
        if limits['max_budget_usd'] is not None:
            self.assertLessEqual(bill[f"{limits['cost_tier']}_usd"][1], limits['max_budget_usd'])
        blocked = {name for name in SURFACES
                   if rt.MATERIALS[spec.surfaces[name]]['category'] in ('opening', 'absorber')}
        for wall in WALLS:
            modules = sum(count for place, count in traps['placement'].items() if wall in PlannerTests.PLACES[place])
            used = panels['placement'].get(wall, 0) * 0.72 + modules * 0.43 * 0.6
            free = 0 if wall in blocked else spec.area(wall) - spec.covered_area(wall)
            self.assertLessEqual(used, free + 1e-6, wall)
        free = 0 if 'ceiling' in blocked else spec.area('ceiling') - spec.covered_area('ceiling')
        self.assertLessEqual(clouds['count'] * 0.72, free + 1e-6)
        for count in traps['placement'].values():
            self.assertLessEqual(count * 0.6, spec.height_m + 1e-9)

    def check_after(self, name, found):
        """The decay after the plan, from the bill of materials alone."""
        spec = rt.load_room(preset=name) if isinstance(name, str) else rt.load_room(name)
        area = spec.absorption()
        wool, wedge = alphas('mineral_wool_4in_panel'), alphas('superchunk_corner_bass_trap')
        traps, panels, clouds = (item['placement'] for item in found['treatment']['items'])
        for index, band in enumerate(BANDS):
            for wall, count in (*panels.items(), *clouds.items()):
                area[wall][index] += count * 0.72 * (wool[index] - alphas(spec.surfaces[wall])[index])
            for corner, count in traps.items():
                for wall in PlannerTests.PLACES[corner]:
                    area[wall][index] += count * 0.43 * 0.6 * (
                        wedge[index] / math.sqrt(2) - alphas(spec.surfaces[wall])[index])
            mean = sum(area[wall][index] for wall in SURFACES) / spec.surface_area
            wanted = rt.eyring_rt60(spec.volume, spec.surface_area, mean, rt.air_attenuation(band))
            self.assertAlmostEqual(found['after']['bands'][str(band)]['eyring_rt60_s'], wanted, delta=1e-4)

    def test_keys(self):
        found = rt.plan_room_treatment(BARE)
        self.assertEqual(set(found), (AnalysisTests.KEYS - {'acoustics'}) | {
            'constraints', 'before', 'after', 'change', 'treatment', 'limited_by', 'constraint_notes'})
        for part in ('before', 'after'):
            self.assertEqual(set(found[part]),
                             {'bands', 'mid_band', 'bass_ratio', 'schroeder_hz', 'flutter_echo'})

    def test_unconstrained_uses_every_product(self):
        found = rt.plan_room_treatment(BARE)
        self.assertTrue(all(item['count'] > 0 for item in found['treatment']['items']))
        self.assertEqual((found['limited_by'], found['constraint_notes']), ([], []))
        self.assertIsNone(found['constraints']['max_budget_usd'])

    def test_the_bill_adds_up(self):
        for item in (bill := rt.plan_room_treatment(BARE)['treatment'])['items']:
            self.assertEqual(sum(item['placement'].values()), item['count'])
            self.assertTrue(item['guidance'])
        self.assertEqual(bill['total_count'], sum(item['count'] for item in bill['items']))
        for tier in ('diy_usd', 'commercial_usd'):
            for end in (0, 1):
                self.assertAlmostEqual(bill[tier][end], sum(item[tier][end] for item in bill['items']))
            self.assertLess(*bill[tier])
        self.assertLess(bill['diy_usd'][1], bill['commercial_usd'][1])
        walls = 4 * 6.1 * 2.7
        traps, panels, clouds = (item['mounted_area_m2'] for item in bill['items'])
        self.assertAlmostEqual(bill['wall_coverage_pct'], 100 * (traps + panels) / walls, places=3)
        self.assertAlmostEqual(bill['ceiling_coverage_pct'], 100 * clouds / 6.1 ** 2, places=3)

    def test_the_sizes_of_the_products(self):
        products = rt.PRODUCTS
        self.assertAlmostEqual(products['wall_panel']['effective_area_m2'], 0.72)
        self.assertAlmostEqual(products['ceiling_cloud']['effective_area_m2'], 0.72)
        leg, _, height = products['corner_bass_trap']['dimensions_m']
        self.assertAlmostEqual(products['corner_bass_trap']['effective_area_m2'], math.hypot(leg, leg) * height)
        for item in products.values():
            self.assertIn(item['material'], MATERIALS)

    def test_zero_budget(self):
        found = rt.plan_room_treatment(BARE, max_budget_usd=0)
        self.assertEqual((found['treatment']['total_count'], found['verdict'], found['ok']), (0, 'FAIL', False))
        self.assertEqual(found['before'], found['after'])
        self.assertEqual(found['treatment']['diy_usd'], [0, 0])
        self.assertIn('budget', found['limited_by'])
        self.assertIn('Nothing is added.', found['notes'])

    def test_zero_wall_coverage_leaves_the_ceiling(self):
        found = rt.plan_room_treatment(BARE, max_wall_coverage_pct=0)
        self.assertEqual([item['count'] > 0 for item in found['treatment']['items']], [False, False, True])
        self.assertIn('wall_coverage', found['limited_by'])

    def test_a_larger_budget_never_decays_longer(self):
        times = [rt.plan_room_treatment(BARE, max_budget_usd=budget)['after']['mid_band']['arau_puchades_rt60_s']
                 for budget in (0, 100, 300, 600, 1000, 1500, 2000)]
        self.assertEqual(times, sorted(times, reverse=True))

    def test_the_bought_tier_gets_less_for_the_same_money(self):
        own, bought = (rt.plan_room_treatment(BARE, max_budget_usd=1500, cost_tier=tier) for tier in rt.COST_TIERS)
        self.assertGreater(own['treatment']['total_count'], bought['treatment']['total_count'])
        for found in (own, bought):
            self.check_limits(found)

    def test_a_budget_that_is_just_enough(self):
        needed = rt.plan_room_treatment(BARE)
        price = needed['treatment']['diy_usd'][1]
        self.assertEqual(rt.plan_room_treatment(BARE, max_budget_usd=price)['treatment'], needed['treatment'])
        less = rt.plan_room_treatment(BARE, max_budget_usd=price - 1)
        self.assertLess(less['treatment']['diy_usd'][1], price)

    def test_traps_do_not_eat_a_tight_budget(self):
        """Where the preference for corners misses the target, a plan without it is used."""
        found = rt.plan_room_treatment(BARE, max_budget_usd=600)
        self.assertEqual(found['verdict'], 'FAIL')
        self.assertGreater(found['treatment']['items'][1]['count'], found['treatment']['items'][0]['count'])

    def test_a_treated_room_needs_nothing(self):
        found = rt.plan_room_treatment(room('carpet_on_pad'), 'studio_nearfield')
        self.assertEqual(found['treatment']['total_count'], 0)

    def test_a_dry_room_is_not_made_drier(self):
        found = rt.plan_room_treatment(room('mineral_wool_2in_panel'), 'home_gym_energetic')
        self.assertEqual((found['treatment']['total_count'], found['verdict'], found['target_met']), (0, 'WARN', False))

    def test_nothing_on_doors_windows_and_absorbers(self):
        for material in ('insulated_steel_garage_door', 'uninsulated_metal_garage_door', 'glass_window'):
            found = rt.plan_room_treatment(room(surfaces={'front_wall': material}))
            traps, panels, _ = found['treatment']['items']
            self.assertNotIn('front_wall', panels['placement'])
            self.assertFalse({'front_left', 'front_right'} & set(traps['placement']))
            self.check_limits(found)

    def test_a_room_of_glass_takes_nothing(self):
        found = rt.plan_room_treatment(room('glass_window', 12, 10, 4), max_wall_coverage_pct=100)
        self.assertEqual((found['treatment']['total_count'], found['verdict']), (0, 'FAIL'))
        self.assertEqual(found['limited_by'], ['walls', 'corners', 'ceiling'])

    def test_a_wall_that_is_nearly_all_door(self):
        door = {'surface': 'front_wall', 'material': 'glass_window', 'area_m2': 12.0}
        found = rt.plan_room_treatment(room(overrides=[door]), 'studio_nearfield', max_wall_coverage_pct=100)
        self.assertNotIn('front_wall', found['treatment']['items'][1]['placement'])
        self.check_limits(found)

    def test_the_smallest_room(self):
        given = room('poured_concrete_slab', 1, 1, 1, listening_distance_m=0.5)
        self.check_limits(rt.plan_room_treatment(given, max_wall_coverage_pct=100))

    def test_a_large_room_at_its_limits(self):
        found = rt.plan_room_treatment(room('poured_concrete_slab', 30, 25, 10), 'studio_nearfield',
                                       max_wall_coverage_pct=100)
        self.assertEqual(found['verdict'], 'FAIL')
        self.assertEqual(found['limited_by'], ['walls', 'corners', 'ceiling'])
        self.check_limits(found)
        self.check_after(room('poured_concrete_slab', 30, 25, 10), found)

    def test_flutter_is_mitigated(self):
        found = rt.plan_room_treatment(BARE)
        for axis in 'xyz':
            old, new = (found[part]['flutter_echo']['axes'][axis] for part in ('before', 'after'))
            self.assertLess(new['flutter_decay_s'], old['flutter_decay_s'])
            self.assertIn(old['severity'], ('high', 'critical'))
            self.assertIn(new['severity'], ('low', 'moderate'))

    def test_flutter_is_treated_when_the_decay_is_fine(self):
        """Slats hold the mean decay inside the target, but the two bare side walls still face each other."""
        given = room('perforated_slat_panel', 12, 9, 4, surfaces={
            'left_wall': 'bare_concrete_wall', 'right_wall': 'bare_concrete_wall', 'floor': 'poured_concrete_slab'})
        found = rt.plan_room_treatment(given)
        self.assertTrue(0.45 <= found['before']['mid_band']['effective_rt60_s'] <= 0.65)
        self.assertEqual(set(found['treatment']['items'][1]['placement']), {'left_wall', 'right_wall'})
        old, new = (found[part]['flutter_echo']['axes']['x']['flutter_decay_s'] for part in ('before', 'after'))
        self.assertLess(new, 0.8 * old)
        # Flutter is left, but more panels would make the room too dry.
        self.assertEqual((found['verdict'], found['target_met']), ('WARN', True))
        self.assertIn('too_dry', found['limited_by'])
        drier = rt.plan_room_treatment(given, 'music_listening_room')
        self.assertEqual(drier['after']['flutter_echo']['axes']['x']['severity'], 'moderate')
        self.assertEqual(drier['verdict'], 'PASS')

    def test_opposite_walls_fill_up_together(self):
        panels = rt.plan_room_treatment(room())['treatment']['items'][1]['placement']
        for pair in (('left_wall', 'right_wall'), ('front_wall', 'back_wall')):
            self.assertLessEqual(abs(panels.get(pair[0], 0) - panels.get(pair[1], 0)), 2)

    def test_low_ceiling_is_noted(self):
        found = rt.plan_room_treatment(room(height=2.2, listening_distance_m=2))
        self.assertTrue(any('head clearance' in text for text in found['notes']))

    def test_the_change(self):
        found = rt.plan_room_treatment(BARE)
        for name, value in found['change'].items():
            self.assertAlmostEqual(value, found['after']['mid_band'][name] - found['before']['mid_band'][name],
                                   delta=2e-4)

    def test_wrong_tier(self):
        for value in NOT_NAMES:
            self.refused('cost_tier', rt.plan_room_treatment, BARE, cost_tier=value)

    def test_the_grid(self):
        self.assertEqual(rt._grid(6.0, 2.4), 20)
        self.assertEqual(rt._grid(1.2, 0.6), 1)
        self.assertEqual(rt._grid(0.5, 5), 0)
        for width, height in itertools.product((0.6, 1.3, 2.9, 6.1), repeat=2):
            self.assertLessEqual(rt._grid(width, height) * 0.72, width * height + 1e-9)


def _add_planner_tests():
    for name in PRESETS:
        for budget in (0, 250, 900):
            def tight(self, name=name, budget=budget):
                found = rt.plan_room_treatment(name, PRESETS[name][0], max_budget_usd=budget)
                self.check_limits(found)
                self.check_after(name, found)

            setattr(PlannerTests, f'test_budget_{budget}_{name}', tight)
        for coverage in (0, 5, 100):
            def covered(self, name=name, coverage=coverage):
                found = rt.plan_room_treatment(name, 'studio_nearfield', max_wall_coverage_pct=coverage)
                self.check_limits(found)
                if found['after']['mid_band']['effective_rt60_s'] > 0.35:
                    self.assertTrue(found['constraint_notes'])

            setattr(PlannerTests, f'test_coverage_{coverage}_{name}', covered)
    for name, high in (('max_budget_usd', 1e7), ('max_wall_coverage_pct', 100)):
        for title, value in {**NOT_NUMBERS, 'negative': -0.01, 'above': high + 0.01}.items():
            if name == 'max_budget_usd' and value is None:
                continue                    # no limit

            def refuses(self, name=name, value=value):
                self.refused(name, rt.plan_room_treatment, BARE, **{name: value})

            setattr(PlannerTests, f'test_{name}_refuses_{title}', refuses)


# ---- safety --------------------------------------------------------------------------------------
class SafetyTests(Case):
    CUT = {'freq_hz': 60.0, 'gain_db': -4.0, 'q': 5.0}

    def test_defaults(self):
        self.assertEqual(rt.load_safety().to_dict(), {
            'limiter_dbfs': -1.0, 'sweep_dbfs': -12.0, 'identify_dbfs': -20.0, 'play_cap_min': 240.0, 'delay_ms': 0.0,
            'peq_filters': []})

    def test_unknown_field(self):
        self.assertEqual(self.refused('safety', rt.load_safety, {'boost_db': 3}).code, 'unknown_field')
        for value in ([], 'x', 3, True):
            self.refused('safety', rt.load_safety, value)

    def test_cut_only_takes_cuts(self):
        for value in (0, 0.0, -0.0, -3, [], [-1, 0.0, -24], self.CUT, [self.CUT, -2]):
            self.assertTrue(rt.assert_cut_only(value))

    def test_cut_only_refuses_boosts(self):
        for value in (1e-12, 3, [0, -1, 0.1], {**self.CUT, 'gain_db': 0.5}, [self.CUT, {'gain_db': 1}],
                      *NOT_NUMBERS.values()):
            if value == []:
                continue
            self.assertEqual(self.refused('gain_db', rt.assert_cut_only, value).code, 'unsafe_gain')

    def test_a_stated_boost_is_refused(self):
        for value in (0.1, 6, NAN, INF, True, '0', None, -24.1):
            self.refused('peq_filters[0].gain_db', rt.load_safety, {'peq_filters': [{**self.CUT, 'gain_db': value}]})

    def test_wrong_filters(self):
        for value in (None, {}, 'x', [self.CUT] * 33):
            self.refused('peq_filters', rt.load_safety, {'peq_filters': value})
        for name in self.CUT:
            self.refused(f'peq_filters[0].{name}', rt.load_safety,
                         {'peq_filters': [{key: value for key, value in self.CUT.items() if key != name}]})
        self.refused('peq_filters[0]', rt.load_safety, {'peq_filters': [{**self.CUT, 'type': 'Highshelf'}]})
        for name, value in (('freq_hz', 0), ('freq_hz', 20001), ('q', 0), ('q', True)):
            self.refused(f'peq_filters[0].{name}', rt.load_safety, {'peq_filters': [{**self.CUT, name: value}]})

    def test_refused_by_both_actions(self):
        for action in (rt.analyze_room, rt.plan_room_treatment):
            self.refused('limiter_dbfs', action, BARE, safety={'limiter_dbfs': 0})

    def test_round_trip(self):
        first = rt.load_safety({'delay_ms': 3, 'peq_filters': [self.CUT]})
        self.assertEqual(rt.load_safety(json.loads(json.dumps(first.to_dict()))), first)

    def test_the_bounds_in_the_report(self):
        self.assertEqual(rt.analyze_room(BARE)['safety']['bounds'], {
            'limiter_dbfs': [-12.0, -0.1], 'sweep_dbfs': [-90.0, -12.0], 'identify_dbfs': [-90.0, -20.0],
            'delay_ms': [0.0, 20.0], 'play_cap_min': [0.0, 240.0], 'peq_gain_db': [-24.0, 0.0]})


def _add_safety_tests():
    cases = {'limiter_dbfs': ((-12.0, -6, -0.1), (-12.01, -0.09, 0, 1)),
             'sweep_dbfs': ((-12.0, -40), (-11.99, 0, -91)), 'identify_dbfs': ((-20.0, -60), (-19.99, 0, -91)),
             'play_cap_min': ((0.5, 240, 240.0), (240.01, 0, -1, 1440)), 'delay_ms': ((0, 0.0, 20.0), (-0.001, 20.001))}
    for name, (good, bad) in cases.items():
        for index, value in enumerate(good):
            def takes(self, name=name, value=value):
                self.assertEqual(rt.analyze_room(BARE, safety={name: value})['safety'][name], value)

            setattr(SafetyTests, f'test_{name}_takes_{index}', takes)
        for index, value in enumerate(bad):
            def refuses(self, name=name, value=value):
                self.refused(name, rt.load_safety, {name: value})

            setattr(SafetyTests, f'test_{name}_out_of_bounds_{index}', refuses)
        for title, value in NOT_NUMBERS.items():
            def refuses_type(self, name=name, value=value):
                self.refused(name, rt.load_safety, {name: value})

            setattr(SafetyTests, f'test_{name}_refuses_{title}', refuses_type)


class HandoffTests(Case):
    LOW, HIGH = {'freq_hz': 60.0, 'gain_db': -4.0, 'q': 5.0}, {'freq_hz': 3000.0, 'gain_db': -2.0, 'q': 2.0}

    def test_the_boundary_is_the_schroeder_frequency(self):
        found = rt.analyze_room(BARE)
        self.assertEqual(found['dsp_handoff']['boundary_hz'], found['acoustics']['schroeder_hz'])
        plan = rt.plan_room_treatment(BARE)
        self.assertEqual(plan['dsp_handoff']['boundary_hz'], plan['after']['schroeder_hz'])

    def test_who_does_what(self):
        found = rt.analyze_room(BARE)['dsp_handoff']
        self.assertEqual(found['above_boundary']['solved_by'], 'physical treatment')
        self.assertIn('reverberation decay', found['above_boundary']['scope'])
        self.assertIn('flutter echo', found['above_boundary']['scope'])
        self.assertEqual(found['below_boundary']['solved_by'], 'cut-only PEQ')
        self.assertTrue(all(text.startswith('Never') for text in found['never']))

    def test_every_gain_of_every_preset(self):
        for name in PRESETS:
            for found in (rt.analyze_room(name), rt.plan_room_treatment(name)):
                peq = found['dsp_handoff']['peq']
                self.assertTrue(rt.assert_cut_only(peq['filters']))
                self.assertEqual((peq['cut_only'], peq['max_gain_db']), (True, 0.0))
                for item in peq['filters']:
                    self.assertLess(item['freq_hz'], found['dsp_handoff']['boundary_hz'])
                gains = re.findall(r'gain: (\S+)', found['dsp_handoff']['camilladsp']['yaml'])
                self.assertTrue(all(float(gain) <= 0 for gain in gains))

    def test_neutral_places_without_a_measurement(self):
        found = rt.analyze_room(BARE)['dsp_handoff']['peq']
        self.assertEqual(found['source'], 'neutral_placeholders')
        self.assertEqual({item['gain_db'] for item in found['filters']}, {0.0})

    def test_stated_filters_are_split_at_the_boundary(self):
        found = rt.analyze_room(BARE, safety={'peq_filters': [self.HIGH, self.LOW]})['dsp_handoff']
        self.assertEqual(found['peq']['source'], 'stated')
        self.assertEqual(found['peq']['filters'], [self.LOW])
        self.assertEqual(found['peq']['withheld_above_boundary'], [self.HIGH])
        self.assertNotIn('3000', found['camilladsp']['yaml'])
        self.assertIn('gain: -4.0', found['camilladsp']['yaml'])

    def test_only_withheld_filters(self):
        found = rt.analyze_room(BARE, safety={'peq_filters': [self.HIGH]})['dsp_handoff']['peq']
        self.assertEqual((found['source'], found['filters']), ('stated', []))

    def test_axial_modes(self):
        found = rt.dsp_handoff(rt.load_room(room(length=6, width=5, height=2.5)), 80)
        speed = rt.speed_of_sound(20)
        self.assertEqual(found['axial_modes_hz'],
                         sorted(round(value, 1) for value in (speed / 12, speed / 10, speed / 6, speed / 5)))

    def test_the_snippet(self):
        text = rt.render_camilladsp_yaml([self.LOW], -3, 4.5)
        self.assertIn('clip_limit: -3.0', text)
        self.assertIn('delay: 4.5', text)
        self.assertIn('names: [room_mode_1, room_delay, room_limiter]', text)
        self.assertNotIn('room_delay', rt.render_camilladsp_yaml([]))

    def test_the_snippet_refuses(self):
        self.refused('peq_filters[0].gain_db', rt.render_camilladsp_yaml, [{**self.LOW, 'gain_db': 1}])
        self.refused('limiter_dbfs', rt.render_camilladsp_yaml, [], 0)
        self.refused('delay_ms', rt.render_camilladsp_yaml, [], -1, 21)

    def test_the_limiter_is_in_the_report(self):
        found = rt.plan_room_treatment(BARE, safety={'limiter_dbfs': -6, 'delay_ms': 2})['dsp_handoff']['camilladsp']
        self.assertEqual((found['limiter_dbfs'], found['delay_ms'], found['validated'], found['applied']),
                         (-6, 2, True, False))
        self.assertIn('clip_limit: -6.0', found['yaml'])

    def test_wrong_boundary(self):
        for value in (0, -1, NAN, True, None):
            self.refused('schroeder_hz', rt.dsp_handoff, rt.load_room(preset=BARE), value)


# ---- JSON ----------------------------------------------------------------------------------------
class JsonTests(Case):
    def test_takes_an_object(self):
        self.assertEqual(rt.parse_json('{"a": [1, {"b": "[{"}]}'), {'a': [1, {'b': '[{'}]})
        self.assertEqual(rt.parse_json(b'{}'), {})

    def test_size(self):
        padding = rt.MAX_JSON_BYTES - 8
        self.assertEqual(rt.MAX_JSON_BYTES, 256 * 1024)
        rt.parse_json('{"a":"' + 'x' * padding + '"}')
        for data in ('{"a":"' + 'x' * (padding + 1) + '"}', b' ' * (rt.MAX_JSON_BYTES + 1)):
            self.assertEqual(self.refused('json', rt.parse_json, data).code, 'too_large')

    def test_size_in_bytes_and_not_characters(self):
        text = '{"a":"' + '\u00e9' * (rt.MAX_JSON_BYTES // 2) + '"}'
        self.assertLess(len(text), rt.MAX_JSON_BYTES)
        self.assertEqual(self.refused('json', rt.parse_json, text).code, 'too_large')

    def test_depth(self):
        rt.parse_json('{"a":' + '[' * 15 + ']' * 15 + '}')
        for text in ('{"a":' + '[' * 16 + ']' * 16 + '}', '{"a":' * 17 + '1' + '}' * 17, '[' * 200_000):
            self.assertEqual(self.refused('json', rt.parse_json, text).code, 'too_deep')

    def test_depth_is_checked_before_the_parser(self):
        with mock.patch.object(rt.json, 'loads', side_effect=AssertionError):
            self.refused('json', rt.parse_json, '[' * 100_000 + ']' * 100_000)

    def test_brackets_in_texts_do_not_count(self):
        for inner in ('[' * 50, '\\"' + '[' * 50, '\\\\'):
            rt.parse_json('{"a": "' + inner + '"}')

    def test_check_depth(self):
        value = 1
        for _ in range(16):
            value = {'a': value}
        self.assertIs(rt.check_depth(value), value)
        self.assertEqual(self.refused('value', rt.check_depth, [value]).code, 'too_deep')

    def test_invalid(self):
        for text in ('', '{', '{"a":}', '[]', '3', 'null', '"x"', '{"a":NaN}', '{"a":Infinity}', '{"a":-Infinity}',
                     '{"a":1,"a":2}', '{"a":' + '9' * 10_000 + '}', b'\xff{}', '\ufeff{}', ']' * 5):
            self.assertEqual(self.refused('json', rt.parse_json, text).code, 'invalid_json')

    def test_wrong_type(self):
        for value in (None, 3, {}, []):
            self.refused('json', rt.parse_json, value)

    def test_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'room.json'
            path.write_text('{"length_m": 7}', encoding='utf-8')
            self.assertEqual(rt.read_json_file(str(path)), {'length_m': 7})
            path.write_bytes(b' ' * (rt.MAX_JSON_BYTES + 1))
            self.assertEqual(self.refused('json', rt.read_json_file, str(path)).code, 'too_large')
            for wrong in (folder, str(path) + '-missing', 'a\0b'):
                error = self.refused('json', rt.read_json_file, wrong)
                self.assertEqual(error.code, 'file_unreadable')
                self.assertNotIn(folder, error.message)

    def test_error_payload(self):
        self.assertEqual(rt.error_payload(rt.RoomRT60TreatmentError('x: y', 'z')), {'code': 'z', 'message': 'x: y'})


# ---- command line --------------------------------------------------------------------------------
class CommandLineTests(Case):
    ROOM_JSON = json.dumps(room())
    # a room that is only warned about, and one that passes
    WARN = ('analyze', '--preset', STUDIO)
    PASS = ('plan', '--preset', STUDIO)
    FAIL = ('analyze', '--preset', BARE)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = rt.main(list(argv))
            except SystemExit as leave:
                code = leave.code
        return code, out.getvalue(), err.getvalue()

    def value(self, *argv, code=0):
        found, out, err = self.run_main(*argv, '--json')
        self.assertEqual((found, err), (code, ''), out)
        return json.loads(out)

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def module(self, *argv, **options):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.room_rt60_treatment_engine', *argv], cwd=ROOT,
                              timeout=60, **{'capture_output': True, 'text': True, **options})

    def test_exit_status(self):
        for argv, code, verdict in ((self.PASS, 0, 'PASS'), (self.WARN, 0, 'WARN'), (self.FAIL, 1, 'FAIL')):
            found = self.value(*argv, code=code)
            self.assertEqual((found['verdict'], found['ok']), (verdict, code == 0))
            self.assertEqual(self.run_main(*argv)[0], code)

    def test_materials(self):
        self.assertEqual(set(self.value('materials')['materials']), set(MATERIALS))
        code, out, _ = self.run_main('materials')
        self.assertEqual(code, 0)
        for name in MATERIALS:
            self.assertIn(name, out)

    def test_presets(self):
        found = self.value('presets')
        self.assertEqual((set(found['presets']), set(found['targets'])), (set(PRESETS), set(TARGETS)))
        code, out, _ = self.run_main('presets')
        self.assertEqual(code, 0)
        for name in (*PRESETS, *TARGETS):
            self.assertIn(name, out)

    def test_json_is_that_of_the_function(self):
        found = self.value('plan', '--preset', BARE)
        self.assertEqual(found.pop('preset'), BARE)
        self.assertEqual(found, rt.plan_room_treatment(BARE))

    def test_the_target_of_the_preset(self):
        self.assertEqual(self.value(*self.PASS)['target']['name'], 'studio_nearfield')
        self.assertEqual(self.value(*self.PASS, '--target', 'music_listening_room')['target']['name'],
                         'music_listening_room')
        self.assertEqual(self.value('analyze', '--spec-json', self.ROOM_JSON, code=1)['target']['name'],
                         'garage_workshop_balanced')

    def test_spec_json(self):
        found = self.value('analyze', '--spec-json', self.ROOM_JSON, code=1)
        self.assertEqual((found['room']['volume_m3'], found['preset']), (75, None))

    def test_spec_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'room.json'
            path.write_text(self.ROOM_JSON, encoding='utf-8')
            self.assertEqual(self.value('analyze', '--spec-file', str(path), code=1),
                             self.value('analyze', '--spec-json', self.ROOM_JSON, code=1))
            self.assertNotIn(folder, self.bad('analyze', '--spec-file', folder))

    def test_a_spec_over_a_preset(self):
        found = self.value('plan', '--preset', BARE, '--spec-json', '{"surfaces": {"floor": "carpet_on_pad"}}')
        self.assertEqual((found['room']['surfaces']['floor'], found['room']['length_m']), ('carpet_on_pad', 6.1))

    def test_options_over_a_spec(self):
        found = self.value('plan', '--spec-json', self.ROOM_JSON, '--length-m', '7', '--floor', 'carpet_on_pad')
        self.assertEqual((found['room']['length_m'], found['room']['surfaces']['floor']), (7, 'carpet_on_pad'))

    def test_overrides(self):
        found = self.value('plan', '--preset', BARE, '--override', 'floor:rubber_gym_matting:12', '--override',
                           'front_wall:glass_window:1.5')
        self.assertEqual([(item['surface'], item['area_m2']) for item in found['room']['overrides']],
                         [('floor', 12), ('front_wall', 1.5)])

    def test_wrong_overrides(self):
        for text in ('', 'floor', 'floor:glass_window', 'floor:glass_window:x', 'floor:glass_window:nan',
                     'roof:glass_window:1', 'floor:glass:1', 'floor:glass_window:1:2', 'floor:glass_window:999'):
            self.assertIn('override', self.bad(*self.FAIL, '--override', text))

    def test_constraints(self):
        found = self.value('plan', '--preset', BARE, '--max-budget-usd', '500', '--max-wall-coverage-pct', '20',
                           '--cost-tier', 'commercial', code=1)
        self.assertEqual({key: found['constraints'][key] for key in ('max_budget_usd', 'max_wall_coverage_pct',
                                                                     'cost_tier')},
                         {'max_budget_usd': 500, 'max_wall_coverage_pct': 20, 'cost_tier': 'commercial'})
        self.assertLessEqual(found['treatment']['commercial_usd'][1], 500)

    def test_wrong_constraints(self):
        for option, value in (('--max-budget-usd', '-1'), ('--max-budget-usd', 'nan'), ('--max-budget-usd', 'inf'),
                              ('--max-wall-coverage-pct', '100.1'), ('--max-wall-coverage-pct', '-1'),
                              ('--cost-tier', 'free')):
            self.assertIn(option[2:].replace('-', '_'), self.bad(*self.PASS, option, value))

    def test_safety_json_and_options(self):
        found = self.value(*self.PASS, '--safety-json', '{"limiter_dbfs": -3, "delay_ms": 5}', '--delay-ms', '7',
                           '--peq', '60:-3:4')
        self.assertEqual((found['safety']['limiter_dbfs'], found['safety']['delay_ms']), (-3, 7))
        self.assertEqual(found['safety']['peq_filters'], [{'freq_hz': 60, 'gain_db': -3, 'q': 4}])

    def test_unsafe_options(self):
        for option, value, name in (
                ('--limiter-dbfs', '0', 'limiter_dbfs'), ('--limiter-dbfs', '-12.5', 'limiter_dbfs'),
                ('--sweep-dbfs', '-11', 'sweep_dbfs'), ('--identify-dbfs', '-19', 'identify_dbfs'),
                ('--play-cap-min', '241', 'play_cap_min'), ('--play-cap-min', '0', 'play_cap_min'),
                ('--delay-ms', '20.1', 'delay_ms'), ('--delay-ms', '-1', 'delay_ms'), ('--delay-ms', 'nan', 'delay_ms'),
                ('--peq', '60:3:4', 'peq_filters'), ('--peq', '60:3', 'peq'), ('--peq', '60:x:4', 'peq'),
                ('--safety-json', '{"limiter_dbfs": true}', 'limiter_dbfs'), ('--safety-json', '[]', 'safety_json')):
            for command in (self.PASS, self.FAIL):
                self.assertIn(f'error: {name}', self.bad(*command, option, value))

    def test_wrong_numbers_of_the_room(self):
        for option in ('--length-m', '--width-m', '--height-m', '--listening-distance-m', '--speaker-directivity-q'):
            for value in ('0', '-1', 'nan', 'inf', '-inf', '1e400'):
                self.assertIn(option[2:].replace('-', '_'), self.bad(*self.FAIL, f'{option}={value}'))
            self.bad(*self.FAIL, option, 'high')

    def test_wrong_json(self):
        for text in ('', '{', '[]', '{"length_m": NaN}', '{"length_m": true}', '{"length_m": "6"}', '{"x": 1}',
                     '{"surfaces": 3}', '{"length_m": 6, "length_m": 7}'):
            self.bad(*self.FAIL, '--spec-json', text)

    def test_deep_json(self):
        for text in ('[' * 50_000, '{"a":' * 20_000 + '1' + '}' * 20_000):
            for option in ('--spec-json', '--safety-json'):
                self.assertIn('levels deep', self.bad(*self.FAIL, option, text))

    def test_deep_and_large_files_as_a_module(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'room.json'
            for text, wanted in (('[' * 200_000 + ']' * 50_000, 'levels deep'), (' ' * 300_000, 'larger than')):
                path.write_text(text, encoding='utf-8')
                done = self.module('analyze', '--spec-file', str(path))
                self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
                self.assertIn(wanted, done.stderr)

    def test_wrong_arguments(self):
        for argv in ((), ('unknown',), ('analyze', '--boost', '3'), ('analyze', '--preset'), ('materials', 'x'),
                     ('analyze', '--pre', BARE), ('analyze', '--max-budget-usd', '3'), ('analyze',), ('plan',),
                     ('analyze', '--preset', 'unknown'), ('analyze', '--preset', BARE, '--target', 'unknown'),
                     ('analyze', '--spec-json', '{}', '--spec-file', 'x')):
            self.bad(*argv)

    def test_errors_as_json(self):
        code, out, err = self.run_main(*self.FAIL, '--length-m', '0', '--json')
        self.assertEqual((code, err, json.loads(out)['code']), (2, '', 'invalid_argument'))
        self.assertTrue(json.loads(out)['message'].startswith('length_m:'))

    def test_help(self):
        for argv in (('--help',), ('plan', '--help')):
            code, out, err = self.run_main(*argv)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('Exit status', out)

    def test_text_shows_all_parts(self):
        out = self.run_main('plan', '--preset', BARE, '--max-budget-usd', '500', '--peq', '3000:-2:2')[1]
        for part in ('Room treatment plan: FAIL', 'Target', 'Before:', 'After:', 'Sabine', 'Eyring', 'Fitzroy', 'Arau',
                     'C50', 'C80', 'Schroeder', 'Critical distance', 'Flutter echo', 'Bill of materials:', 'Coverage',
                     'DIY', 'Bought', 'Limited by:', 'DSP handoff', 'Withheld', 'Never boost', 'clip_limit',
                     'Read-only'):
            self.assertIn(part, out)
        out = self.run_main(*self.FAIL)[1]
        for part in ('Room reverberation: FAIL', '[FAIL]', 'Checks:', 'Assumptions:'):
            self.assertIn(part, out)

    def test_as_a_module(self):
        done = self.module(*self.FAIL, '--json')
        self.assertEqual((done.returncode, done.stderr, json.loads(done.stdout)['verdict']), (1, '', 'FAIL'))

    def test_a_closed_stdout(self):
        for argv, code in ((self.PASS, 0), (self.FAIL, 1), (('materials',), 0)):
            with mock.patch.object(rt.sys, 'stdout', None):
                self.assertEqual(rt.main(list(argv)), code)

    def test_a_broken_stdout_without_a_descriptor(self):
        class Broken(io.StringIO):
            def write(self, _):
                raise BrokenPipeError

        for argv, code in ((self.PASS, 0), (self.FAIL, 1), ((*self.FAIL, '--length-m', '0', '--json'), 2)):
            with mock.patch.object(rt.sys, 'stdout', Broken()):
                self.assertEqual(rt.main(list(argv)), code)


def _add_command_line_tests():
    for name, (target, before, after) in PRESETS.items():
        for command, verdict in (('analyze', before), ('plan', after)):
            def as_json(self, name=name, command=command, target=target, verdict=verdict):
                found = self.value(command, '--preset', name, code=int(verdict == 'FAIL'))
                self.assertEqual((found['preset'], found['target']['name'], found['verdict']), (name, target, verdict))

            def as_text(self, name=name, command=command, verdict=verdict):
                code, out, err = self.run_main(command, '--preset', name)
                self.assertEqual((code, err), (int(verdict == 'FAIL'), ''))
                self.assertIn(f': {verdict}\n', out)
                self.assertTrue(out.isascii())

            setattr(CommandLineTests, f'test_{command}_{name}_json', as_json)
            setattr(CommandLineTests, f'test_{command}_{name}_text', as_text)
    left = {'pass': (CommandLineTests.PASS, 0), 'warn': (CommandLineTests.WARN, 0), 'fail': (CommandLineTests.FAIL, 1),
            'pass_json': ((*CommandLineTests.PASS, '--json'), 0), 'fail_json': ((*CommandLineTests.FAIL, '--json'), 1),
            'refusal_json': ((*CommandLineTests.FAIL, '--length-m', '0', '--json'), 2),
            'materials': (('materials',), 0), 'presets': (('presets', '--json'), 0), 'help': (('--help',), 0),
            'plan_help': (('plan', '--help'), 0)}
    for title, (argv, code) in left.items():
        def reader_left(self, argv=argv, code=code):
            read, write = os.pipe()
            os.close(read)
            try:
                done = self.module(*argv, capture_output=False, stdout=write, stderr=subprocess.PIPE)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (code, ''))

        setattr(CommandLineTests, f'test_a_reader_that_left_{title}', reader_left)

    def errors_unread(self):
        for argv in ((*self.FAIL, '--length-m', '0'), ('unknown',)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = self.module(*argv, capture_output=False, stdout=write, stderr=write)
            finally:
                os.close(write)
            self.assertEqual(done.returncode, 2)

    CommandLineTests.test_a_reader_of_the_errors_that_left = errors_unread


# ---- hostile and extreme values ------------------------------------------------------------------
class AdversarialTests(Case):
    SHAPES = {'smallest': (1, 1, 1), 'largest': (40, 40, 12), 'tunnel': (40, 1, 1), 'shaft': (1, 1, 12),
              'slot': (1, 40, 12), 'flat': (40, 40, 1)}

    def check_sound(self, acoustics):
        """What holds in every room, whatever its shape and materials."""
        self.assertTrue(all(map(math.isfinite, json_numbers(acoustics))))
        for band in (*acoustics['bands'].values(), acoustics['mid_band']):
            self.assertGreater(band['effective_rt60_s'], 0)
            self.assertGreaterEqual(band['sabine_rt60_s'], band['eyring_rt60_s'])
            self.assertGreaterEqual(band['fitzroy_rt60_s'], band['arau_puchades_rt60_s'])
            self.assertTrue(0 <= band['edt_s'] <= band['effective_rt60_s'])
            self.assertGreaterEqual(band['c80_db'], band['c50_db'])

    def test_extreme_shapes(self):
        """The hardest and the softest material, and both facing each other, in every shape."""
        hard, soft = 'poured_concrete_slab', 'superchunk_corner_bass_trap'
        for (title, shape), (rest, floor) in itertools.product(
                self.SHAPES.items(), ((hard, hard), (soft, soft), (hard, soft), (soft, hard))):
            with self.subTest(title, rest=rest, floor=floor):
                self.check_sound(rt.analyze_room(room(rest, *shape, listening_distance_m=0.5,
                                                      surfaces={'floor': floor}))['acoustics'])

    def test_the_ends_of_the_absorption(self):
        for alpha in rt.ALPHA:
            eyring = rt.eyring_rt60(80, 115, alpha)
            self.assertAlmostEqual(rt.fitzroy_rt60(80, (30, 25, 60), (alpha,) * 3) / eyring, 1)
            self.assertIn(flutter(alpha)['severity'], ('low', 'critical'))
        self.refused('alpha', rt.eyring_rt60, 80, 115, math.nextafter(0.99, 1))
        # Every surface at 0.99, and every one of them covered to the edge: the mean must not round above 0.99.
        spec = room('mineral_wool_2in_panel', 6.1, 5.3, 2.7)
        spec['overrides'] = [{'surface': name, 'material': 'mineral_wool_4in_panel',
                              'area_m2': rt.load_room(spec).area(name)} for name in SURFACES]
        found = rt.analyze_room(spec)['acoustics']
        self.check_sound(found)
        self.assertEqual(found['bands']['1000']['mean_absorption'], 0.99)

    def test_openings_that_fill_a_wall_exactly(self):
        """Many parts whose sum is the wall, up to rounding, are the same as a wall of that material."""
        parts = [{'surface': 'left_wall', 'material': 'glass_window', 'area_m2': 6.1 * 2.7 / 30} for _ in range(30)]
        found = rt.plan_room_treatment(room(length=6.1, height=2.7, overrides=parts), max_wall_coverage_pct=100)
        whole = rt.analyze_room(room(length=6.1, height=2.7, surfaces={'left_wall': 'glass_window'}))
        self.assertEqual(found['before'], whole['acoustics'])
        self.assertNotIn('left_wall', found['treatment']['items'][1]['placement'])
        self.assertFalse({'front_left', 'back_left'} & set(found['treatment']['items'][0]['placement']))
        parts.append({'surface': 'left_wall', 'material': 'glass_window', 'area_m2': 0.01})
        self.refused('overrides', rt.load_room, room(length=6.1, height=2.7, overrides=parts))

    def test_the_listener_at_the_ends(self):
        diagonal = math.hypot(6, 5, 2.5)
        near, far = (rt.analyze_room(room(listening_distance_m=distance))['acoustics']
                     for distance in (0.1, diagonal))
        for found in (near, far):
            self.check_sound(found)
        self.assertGreater(near['mid_band']['direct_to_reverberant_db'], 0)
        self.assertGreater(near['mid_band']['c50_db'], far['mid_band']['c50_db'] + 10)
        for distance in (math.nextafter(0.1, 0), math.nextafter(diagonal, 99)):
            self.refused('listening_distance_m', rt.load_room, room(listening_distance_m=distance))

    def test_sabine_is_too_short_in_the_gym(self):
        """Rubber below and concrete around: the side walls ring on, and the mean absorption hides that."""
        found = rt.analyze_room('home_gym_rubber_floor', 'home_gym_energetic')['acoustics']
        band = found['bands']['1000']
        self.assertGreater(band['absorption_contrast'], 1.5)
        self.assertGreater(band['arau_puchades_rt60_s'], band['sabine_rt60_s'])
        self.assertGreater(band['effective_rt60_s'], 1.1 * band['sabine_rt60_s'])
        axes = found['flutter_echo']['axes']
        self.assertGreater(min(axes[axis]['flutter_decay_s'] for axis in 'xy'), 3 * axes['z']['flutter_decay_s'])

    def test_no_formula_overflows(self):
        """Every corner of the accepted ranges gives a finite result, and a step beyond is refused."""
        ends, soft = rt.POSITIVE, (rt.LEAST_ALPHA, 0.99)
        cases = [(rt.sabine_rt60, (ends, ends, soft, (0, *ends))), (rt.eyring_rt60, (ends, ends, soft, (0, *ends))),
                 (rt.schroeder_frequency, (ends, ends)), (rt.critical_distance, (ends,) * 3),
                 (rt.direct_to_reverberant_db, (ends, ends)), (rt.air_attenuation, (ends, (-20, 50), (5, 100))),
                 (rt.clarity_db, (ends, ends, (None, -200, 200))), (rt.early_decay_time, (ends, (None, -200, 200)))]
        for function, ranges in cases:
            for values in itertools.product(*ranges):
                self.assertTrue(math.isfinite(function(*values)), (function.__name__, values))
            for value in (ends[0] / 2, ends[1] * 2, 5e-324, 1e308):
                self.assertRaises(rt.RoomRT60TreatmentError, function, value, *(items[0] for items in ranges[1:]))
        for function in (rt.fitzroy_rt60, rt.arau_puchades_rt60):
            for volume, area, alpha in itertools.product(ends, (ends[0], ends[1] / 4), soft):
                self.assertTrue(math.isfinite(function(volume, (area, ends[0], ends[1] / 4), (alpha, *soft))))
            self.refused('surface_m2', function, 80, (ends[1],) * 3, (0.1,) * 3)

    def test_flutter_between_perfect_mirrors(self):
        """1 - alpha rounds to 1 here, which once gave a division by zero."""
        found = rt.flutter_echo([1e-9] * 3, [1e-9] * 3, 5)
        self.assertAlmostEqual(found['loss_per_round_trip_db'] / (20e-9 / math.log(10)), 1, places=6)
        self.assertEqual(found['severity'], 'critical')
        for value in (1e-17, 5e-324):
            self.refused('alphas_a', rt.flutter_echo, [value] * 3, [0.1] * 3, 5)

    def test_a_plan_never_lengthens_the_decay(self):
        """One panel made these rooms so uneven that the longer Fitzroy was selected."""
        slab, dry, carpet = 'poured_concrete_slab', 'gypsum_drywall_studs', 'carpet_on_pad'
        flutter_only = {
            'length_m': 12.59, 'width_m': 1.41, 'height_m': 11.82, 'listening_distance_m': 11.48,
            'surfaces': dict(zip(SURFACES, ('rubber_gym_matting', slab, slab, carpet, dry, dry))),
            'overrides': [{'surface': 'right_wall', 'material': carpet, 'area_m2': 74.4069}]}
        joists, metal = 'exposed_wood_joists', 'uninsulated_metal_garage_door'
        too_long = {
            'length_m': 2.92, 'width_m': 9.7, 'height_m': 2.75, 'listening_distance_m': 8.21,
            'surfaces': dict(zip(SURFACES, (dry, joists, carpet, metal, joists, 'insulated_steel_garage_door'))),
            'overrides': [{'surface': 'front_wall', 'material': 'plywood_osb_sheathing', 'area_m2': 13.3375}]}
        for given, coverage in ((flutter_only, 5), (too_long, 35)):
            found = rt.plan_room_treatment(given, max_budget_usd=100, max_wall_coverage_pct=coverage)
            self.assertLessEqual(found['change']['effective_rt60_s'], 0)
            self.assertIn('model', found['limited_by'])
            self.assertEqual(len(found['limited_by']), len(found['constraint_notes']))

    def test_random_rooms(self):
        """Any room, limit and target: the plan fits, is paid for, and never decays longer or gets less clear."""
        source = random.Random(212)
        for number in range(250):
            length, width, height = (round(source.uniform(1, source.choice((3, 8, 14))), 2) for _ in range(3))
            height = min(height, 12.0)
            given = room(length=length, width=width, height=height, listening_distance_m=1.0,
                         surfaces={name: source.choice(MATERIALS) for name in SURFACES})
            if source.random() < 0.5:
                given['overrides'] = [{'surface': 'back_wall', 'material': source.choice(MATERIALS),
                                       'area_m2': width * height * source.choice((0.3, 0.97, 1))}]
            limits = {'max_budget_usd': source.choice((None, 0, 99.99, 600, 5000)),
                      'max_wall_coverage_pct': source.choice((0, 4.5, 35, 100)),
                      'cost_tier': source.choice(rt.COST_TIERS)}
            with self.subTest(number, room=given, limits=limits):
                found = rt.plan_room_treatment(given, source.choice(tuple(TARGETS)), **limits)
                PlannerTests.check_limits(self, found)
                for part in ('before', 'after'):
                    self.check_sound(found[part])
                self.assertLessEqual(found['change']['effective_rt60_s'], 0)
                self.assertGreaterEqual(found['change']['c50_db'], 0)
                low = found['target']['rt60_s'][0]
                if found['treatment']['total_count']:
                    self.assertGreaterEqual(found['after']['mid_band']['effective_rt60_s'], low)
                else:
                    self.assertEqual(found['before'], found['after'])

    def test_a_zero_budget_changes_nothing(self):
        for name, tier in itertools.product(PRESETS, rt.COST_TIERS):
            found = rt.plan_room_treatment(name, 'studio_nearfield', 0, 100, tier)
            self.assertEqual((found['treatment']['total_count'], found['before']), (0, found['after']))
            self.assertEqual(set(found['change'].values()), {0.0})

    def test_a_cent_below_the_price(self):
        """The cheapest piece is one panel for at most 60 USD."""
        for budget, count in ((59.99, 0), (60, 1)):
            found = rt.plan_room_treatment(BARE, max_budget_usd=budget)
            self.assertEqual(found['treatment']['total_count'], count)

    def test_one_step_beyond_every_safety_bound(self):
        for name, (low, high) in {'limiter_dbfs': (-12.0, -0.1), 'sweep_dbfs': (-90.0, -12.0),
                                  'identify_dbfs': (-90.0, -20.0), 'delay_ms': (0.0, 20.0)}.items():
            for value in (low, high):
                self.assertEqual(getattr(rt.load_safety({name: value}), name), value)
            for value in (math.nextafter(low, -INF), math.nextafter(high, INF)):
                self.refused(name, rt.load_safety, {name: value})
        self.refused('play_cap_min', rt.load_safety, {'play_cap_min': math.nextafter(240, INF)})
        self.refused('peq_filters[0].gain_db', rt.load_safety,
                     {'peq_filters': [{'freq_hz': 60, 'gain_db': 5e-324, 'q': 5}]})

    def test_the_snippet_has_no_exponents(self):
        """Some YAML parsers read 1e-05 as a text."""
        for gain, delay, wanted in ((-1e-5, 1e-5, ('-0.00001', '0.00001')), (-1e-9, 1e-9, ('0.0', '0.0')),
                                    (-3.25, 0.5, ('-3.25', '0.5'))):
            text = rt.render_camilladsp_yaml([{'freq_hz': 60, 'gain_db': gain, 'q': 5}], -1, delay)
            self.assertEqual((re.search(r'gain: (\S+)', text)[1], re.search(r'delay: (\S+)', text)[1]), wanted)
            self.assertNotRegex(text, r'\de[-+]?\d')

    def test_hostile_json(self):
        for text, code in (('{"a":"\\ud800"}', None), (']' * 90_000 + '[' * 90_000, 'invalid_json'),
                           ('{"a":1}' + '[' * 90_000, 'too_deep'), ('{"a":"' + '[' * 90_000, 'invalid_json'),
                           ('{"a":1e999}', None), (b'\xff\xfe{\x00}\x00', 'invalid_json'),
                           (b'{"a":"\xc3"}', 'invalid_json'),
                           ('{"a":1}\x00', 'invalid_json')):
            if code is None:                # valid JSON, so the room has to refuse it
                self.assertEqual(self.refused('room', rt.load_room, rt.parse_json(text)).code, 'unknown_field')
            else:
                self.assertEqual(self.refused('json', rt.parse_json, text).code, code)
        self.refused('length_m', rt.load_room, rt.parse_json('{"length_m":1e999}'), BARE)
        error = self.refused('room', rt.load_room, rt.parse_json('{"\\ud800\\n":1}'))
        self.assertTrue(error.message.isascii())

    def test_hostile_files_on_the_command_line(self):
        run = CommandLineTests.run_main
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'room.json'
            for data in (b'\xff\xfe', b'', b'{"length_m":', b'\x00' * 50, b'{"a":' * 60_000, b' ' * 300_000,
                         b'{"length_m":true}', b'{"length_m":-Infinity}'):
                path.write_bytes(data)
                code, out, err = run(self, 'plan', '--preset', BARE, '--spec-file', str(path))
                self.assertEqual((code, out, err.count('\n')), (2, '', 1), data[:20])
                code, out, err = run(self, 'plan', '--preset', BARE, '--spec-file', str(path), '--json')
                self.assertEqual((code, set(json.loads(out)), err), (2, {'code', 'message'}, ''), data[:20])


# ---- the guide -----------------------------------------------------------------------------------
class GuideTests(Case):
    """docs/room-rt60-treatment-engine.md shows what the engine really prints."""

    TEXT = GUIDE.read_text(encoding='utf-8')
    COMMAND = 'python3 -m garage_audio.room_rt60_treatment_engine '
    BLOCKS = re.findall(r'^```(\w+)\n(.*?)^```$', TEXT, re.M | re.S)

    def run_line(self, line):
        self.assertTrue(line.startswith(self.COMMAND), line)
        return CommandLineTests.run_main(self, *shlex.split(line[len(self.COMMAND):]))

    def test_every_command_runs(self):
        lines = [line for kind, body in self.BLOCKS if kind == 'sh' for line in body.splitlines()]
        self.assertGreaterEqual(len(lines), 7)
        for line in lines:
            code, _, err = self.run_line(line)
            self.assertIn(code, (0, 1), line)
            self.assertEqual(err, '', line)

    def test_the_outputs_are_verbatim(self):
        """A text block follows its command. [...] stands for lines left out, and the last line is the status."""
        shown = 0
        for (kind, command), (after, output) in zip(self.BLOCKS, self.BLOCKS[1:]):
            if after != 'text':
                continue
            self.assertEqual(kind, 'sh')
            code, out, _ = self.run_line(command.strip())
            *parts, status = output.split('\n[exit status ')
            self.assertEqual((len(parts), status), (1, f'{code}]\n'), command)
            position, out = 0, '\n' + out
            for part in parts[0].split('\n[...]\n'):
                found = out.find('\n' + part + '\n', position)
                self.assertGreaterEqual(found, 0, f'{command}{part}')
                position = found + len(part)
            shown += 1
        self.assertGreaterEqual(shown, 5)

    def test_the_python_example_runs(self):
        code = [body for kind, body in self.BLOCKS if kind == 'python']
        self.assertEqual(len(code), 1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(code[0], GUIDE.name, 'exec'), {})
        self.assertIn(f'```python\n{code[0]}```\n\nIt prints `{out.getvalue().strip()}`', self.TEXT)

    def test_the_tables_have_every_name(self):
        for name in (*MATERIALS, *PRESETS, *TARGETS):
            self.assertIn(f'| `{name}` |', self.TEXT)
        for name in MATERIALS:
            row = re.search(rf'^\| `{name}` \|(.*)\|$', self.TEXT, re.M)[1]
            self.assertEqual([float(cell) for cell in row.split('|')[:7]], [*alphas(name), NRC[name]], name)


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_no_host_values(self):
        texts = [self.TEXT, *(json.dumps(rt.plan_room_treatment(name)) for name in PRESETS)]
        for text in texts:
            self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\.local\b|\bhw:|://',
                                        text))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("    'room_rt60_treatment_engine.py',\n"), 1)


_add_material_tests()
_add_uniform_tests()
_add_air_tests()
_add_formula_refusal_tests()
_add_room_number_tests()
_add_preset_tests()
_add_target_tests()
_add_planner_tests()
_add_safety_tests()
_add_command_line_tests()


if __name__ == '__main__':
    unittest.main()
