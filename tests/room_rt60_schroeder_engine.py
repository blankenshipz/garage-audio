"""The RT60, Schroeder and critical distance engine: formulas, refusals, configuration, command line and guide.

Synthetic only: nothing here opens a device or a network socket, and all rooms are made up. Expected values are worked
out here again and not taken from the module. Run it with python3 -m unittest tests/room_rt60_schroeder_engine.py.
"""
import ast
import copy
import dataclasses
import json
import math
import os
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
from garage_audio import room_rt60_schroeder_engine as rt
from garage_audio.dsp_linter import lint_dsp_config

MODULE = 'garage_audio.room_rt60_schroeder_engine'
GUIDE = ROOT / 'docs/room-rt60-schroeder-engine.md'
ENVIRONMENT = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1', 'COLUMNS': '100'}
NAN, INF = math.nan, math.inf
CLOSED, OPENED, TREATED, SMALL = SAFE = (
    'bare_two_car_door_closed', 'bare_two_car_door_open', 'treated_workshop_mineral_wool', 'small_single_car_concrete')
UNSAFE = ('unsafe_invalid_absorption', 'unsafe_positive_eq_boost')


def cli(*arguments):
    return subprocess.run([sys.executable, '-m', MODULE, *arguments], cwd=ROOT, env=ENVIRONMENT, text=True,
                          capture_output=True, timeout=120)


def box(alphas=(0.1,) * 6, **changes):
    """A 5 x 4 x 2.5 m room (50 m3, 85 m2). ``alphas`` are for front, rear, left, right, floor, ceiling."""
    return {'room': {'length_m': 5, 'width_m': 4, 'height_m': 2.5}, 'listening_distance_m': 2, 'speaker_q': 2,
            'materials': {f'm{index}': [alpha] * 6 for index, alpha in enumerate(alphas)},
            'surfaces': {face: {'material': f'm{index}'} for index, face in enumerate(rt.FACES)}, **changes}


def parse_yaml(text):
    """The block YAML that the module writes. A duplicate key or a number with an exponent is an error."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.startswith(('#', '---'))]

    def scalar(word):
        if word.startswith('['):
            return [scalar(part.strip()) for part in word[1:-1].split(',')]
        if word in ('true', 'false'):
            return word == 'true'
        if re.fullmatch(r'-?\d+', word):
            return int(word)
        if re.fullmatch(r'-?\d+\.\d+', word):
            return float(word)
        if not re.fullmatch(r'[A-Za-z]\w*', word):
            raise AssertionError(f'unexpected value {word}')
        return word

    def block(at, indent):
        if lines[at][1].startswith('- '):
            found = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = (indent + 2, lines[at][1][2:])
                value, at = block(at, indent + 2)
                found.append(value)
            return found, at
        found = {}
        while at < len(lines) and lines[at][0] == indent:
            key, _, rest = lines[at][1].partition(':')
            if key in found:
                raise AssertionError(f'{key} twice')
            if rest:
                found[key], at = scalar(rest.strip()), at + 1
            else:
                found[key], at = block(at + 1, lines[at + 1][0])
        return found, at

    value, end = block(0, 0)
    if end != len(lines):
        raise AssertionError(f'cannot read line {lines[end]}')
    return value


class Case(unittest.TestCase):
    def near(self, found, wanted, places=6):
        self.assertAlmostEqual(found, wanted, places=places)

    def refused(self, start, function, *args, code=None):
        with self.assertRaises(rt.RoomRt60Error) as caught:
            function(*args)
        self.assertIn(start, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)


class FormulaTests(Case):
    def test_sabine_by_hand(self):
        self.near(rt.sabine_rt60(100, 10), 1.61)

    def test_sabine_with_air_by_hand(self):
        self.near(rt.sabine_rt60(100, 10, 0.005), 16.1 / 12)

    def test_sabine_without_absorption_never_ends(self):
        self.assertEqual(rt.sabine_rt60(100, 0), INF)

    def test_eyring_by_hand(self):
        # S = 100, alpha = 1 - 1/e: the exponent is 1.
        self.near(rt.eyring_rt60(100, 100, 1 - math.exp(-1)), 0.161)

    def test_eyring_with_air_by_hand(self):
        self.near(rt.eyring_rt60(100, 100, 1 - math.exp(-1), 0.005), 16.1 / 102)

    def test_eyring_of_a_fully_open_room_is_zero(self):
        self.assertEqual(rt.eyring_rt60(100, 100, 1), 0)
        self.assertEqual(rt.eyring_rt60(100, 100, 1.0, 0.005), 0)

    def test_eyring_is_strictly_below_sabine(self):
        for step in range(1, 100):
            for air in (0, 0.0058):
                self.assertLess(rt.eyring_rt60(100, 130, step / 100, air), rt.sabine_rt60(100, 1.3 * step, air))

    def test_eyring_approaches_sabine_for_hard_rooms(self):
        self.near(rt.eyring_rt60(100, 130, 1e-6) / rt.sabine_rt60(100, 130e-6), 1, 5)

    def test_fitzroy_by_hand(self):
        # Exponents 1 and 2 on 40% and 60% of 100 m2: 0.4 * 0.161 + 0.6 * 0.0805.
        found = rt.fitzroy_rt60(100, [(40, 1 - math.exp(-1)), (60, 1 - math.exp(-2))])
        self.near(found, 0.1127)

    def test_fitzroy_with_air_by_hand(self):
        found = rt.fitzroy_rt60(100, [(40, 1 - math.exp(-1)), (60, 1 - math.exp(-2))], 0.005)
        self.near(found, 0.4 * 16.1 / 102 + 0.6 * 16.1 / 202)

    def test_fitzroy_equals_eyring_when_uniform(self):
        self.near(rt.fitzroy_rt60(50, [(20, .2), (25, .2), (40, .2)], .002), rt.eyring_rt60(50, 85, .2, .002))

    def test_fitzroy_is_above_eyring_when_not_uniform(self):
        areas = (20, 25, 40)
        for alphas in ((.5, .5, .02), (.1, .1, .11), (.02, .8, .3), (.6, .02, .02)):
            mean = sum(area * alpha for area, alpha in zip(areas, alphas)) / 85
            self.assertGreater(rt.fitzroy_rt60(50, list(zip(areas, alphas))), rt.eyring_rt60(50, 85, mean), alphas)

    def test_fitzroy_can_be_below_eyring_only_in_nearly_dead_rooms(self):
        """1 / -ln(1 - a) is convex only up to a = 1 - e^-2 = 0.865. The guide states this limit."""
        mean = (.90 + .999) / 2
        self.assertLess(rt.fitzroy_rt60(50, [(40, .90), (40, .999)]), rt.eyring_rt60(50, 80, mean))

    def test_schroeder_by_hand(self):
        self.near(rt.schroeder_hz(1, 100), 200)
        self.near(rt.schroeder_hz(0.5, 50), 200)
        self.assertEqual(rt.schroeder_hz(0, 50), 0)

    def test_critical_distance_by_hand(self):
        self.near(rt.critical_distance_m(1, 100, 1), 0.57)
        self.near(rt.critical_distance_m(4, 100, 1), 1.14)
        self.near(rt.critical_distance_m(1, 100, 0.25), 1.14)

    def test_direct_equals_reverberant_at_the_critical_distance(self):
        distance = rt.critical_distance_m(5, 100, 0.7)
        self.assertEqual(rt.direct_to_reverberant_db(distance, distance), 0)

    def test_twice_the_distance_costs_six_decibels(self):
        self.near(rt.direct_to_reverberant_db(1, 2), 10 * math.log10(0.25))
        self.near(rt.direct_to_reverberant_db(2, 1), 6.0206, 4)

    def test_functions_refuse_bad_values(self):
        for value in (0, -1, NAN, INF, True, '1', None, 10 ** 400):
            self.refused('volume_m3', rt.sabine_rt60, value, 1)
            self.refused('volume_m3', rt.schroeder_hz, 1, value)
            self.refused('speaker_q', rt.critical_distance_m, value, 1, 1)
            self.refused('distance_m', rt.direct_to_reverberant_db, 1, value)
        for value in (-0.01, 1.01, NAN):
            self.refused('alpha_bar', rt.eyring_rt60, 1, 1, value)
        self.refused('air_m', rt.sabine_rt60, 1, 1, -1)
        self.refused('axes', rt.fitzroy_rt60, 1, [])


class BassTests(Case):
    def test_ratio_by_hand(self):
        self.near(rt.bass_ratio([1, 2, .5, 1.5, 9, 9]), 1.5)

    def test_classes(self):
        for ratio, name in ((1.21, 'boomy_bass'), (1.2, 'balanced'), (1, 'balanced'), (.9, 'balanced'),
                            (.89, 'bright_harsh'), (None, 'undefined')):
            self.assertEqual(rt.classify_bass(ratio), name)

    def test_no_ratio_without_a_midband(self):
        self.assertIsNone(rt.bass_ratio([1, 1, 0, 0, 0, 0]))
        self.assertIsNone(rt.bass_ratio([INF, 1, 1, 1, 0, 0]))

    def test_a_boomy_room(self):
        data = box()
        data['materials'] = {f'm{i}': [.05, .05, .2, .2, .2, .2] for i in range(6)}
        self.assertEqual(rt.analyze(data)['bass_class'], 'boomy_bass')

    def test_a_flat_room_is_balanced(self):
        report = rt.analyze(box())
        self.assertEqual((report['bass_ratio'], report['bass_class']), (1, 'balanced'))


class MaterialTests(Case):
    def test_all_materials(self):
        self.assertEqual(set(rt.MATERIALS), {
            'bare_concrete', 'painted_cinderblock', 'drywall_on_studs', 'steel_garage_door', 'insulated_garage_door',
            'exposed_wood_joists', 'open_door_aperture', 'mineral_wool_2in', 'mineral_wool_4in', 'heavy_shop_curtain',
            'parked_vehicle_area'})
        self.assertEqual(rt.BANDS_HZ, (125, 250, 500, 1000, 2000, 4000))
        for name, values in rt.MATERIALS.items():
            self.assertEqual(len(values), 6, name)
            self.assertTrue(all(0 < value <= 1 for value in values), name)

    def test_an_open_door_absorbs_everything(self):
        self.assertEqual(rt.MATERIALS['open_door_aperture'], (1,) * 6)

    def test_order_of_materials(self):
        wool2, wool4 = rt.MATERIALS['mineral_wool_2in'], rt.MATERIALS['mineral_wool_4in']
        self.assertGreater(wool4[0], 2 * wool2[0])
        self.assertTrue(all(value <= .03 for value in rt.MATERIALS['bare_concrete']))
        self.assertGreater(rt.MATERIALS['insulated_garage_door'][0], rt.MATERIALS['steel_garage_door'][0])


class RoomTests(Case):
    def test_volume_and_surface(self):
        room = rt.analyze(box())['room']
        self.assertEqual((room['volume_m3'], room['surface_m2'], room['door']), (50, 85, None))

    def test_bands_by_hand(self):
        bands = rt.analyze(box())['bands']
        self.near(bands[0]['rt60_sabine_s'], .161 * 50 / 8.5, 4)
        self.near(bands[0]['rt60_eyring_s'], .161 * 50 / (-85 * math.log(.9)), 4)

    def test_air_only_in_the_two_highest_bands(self):
        bands = rt.analyze(box())['bands']
        self.assertEqual([band['air_sabins_m2'] > 0 for band in bands], [False] * 4 + [True] * 2)
        self.near(bands[5]['rt60_sabine_s'], .161 * 50 / (8.5 + 4 * .0058 * 50), 4)
        self.near(bands[4]['rt60_eyring_s'], .161 * 50 / (-85 * math.log(.9) + 4 * .0019 * 50), 4)

    def test_axes_are_the_opposing_pairs(self):
        # x: 2 x 10 m2, y: 2 x 12.5 m2, z: 2 x 20 m2
        band = rt.analyze(box((.1, .3, .4, .4, .02, .04)))['bands'][0]
        wanted = sum(area / 85 * .161 * 50 / (-85 * math.log(1 - alpha))
                     for area, alpha in ((20, .2), (25, .4), (40, .03)))
        self.near(band['rt60_fitzroy_s'], wanted, 4)

    def test_patches_replace_the_base(self):
        data = box()
        data['surfaces']['left']['patches'] = [{'material': 'mineral_wool_4in', 'area_m2': 5}]
        self.near(rt.analyze(data)['bands'][2]['surface_sabins_m2'], 8 + 5 * .99, 4)

    def test_model_order_on_all_presets(self):
        for name in SAFE:
            for band in rt.analyze(name)['bands']:
                self.assertLess(band['rt60_eyring_s'], band['rt60_sabine_s'])
                self.assertGreaterEqual(band['rt60_fitzroy_s'], band['rt60_eyring_s'])

    def test_metrics_use_the_chosen_model(self):
        for model in rt.MODELS:
            report = rt.analyze({**rt.preset_data(TREATED), 'model': model})
            mid = (report['bands'][2][f'rt60_{model}_s'] + report['bands'][3][f'rt60_{model}_s']) / 2
            volume = 7.3 * 6.1 * 2.7
            self.near(report['rt60_mid_s'], mid, 3)
            self.near(report['schroeder_hz'], 2000 * math.sqrt(mid / volume), 1)
            self.near(report['critical_distance_mid_m'], .057 * math.sqrt(5 * volume / mid), 2)

    def test_critical_distance_per_band(self):
        for band in rt.analyze(CLOSED)['bands']:
            distance = .057 * math.sqrt(5 * 6.1 * 6.1 * 2.7 / band['rt60_eyring_s'])
            self.near(band['critical_distance_m'], distance, 3)
            self.near(band['direct_to_reverberant_db'], 10 * math.log10((distance / 2.5) ** 2), 2)

    def test_listening_at_the_critical_distance(self):
        distance = rt.critical_distance_m(2, 50, rt.rt60_bands(box())[2])
        self.near(rt.analyze(box(listening_distance_m=distance))['direct_to_reverberant_mid_db'], 0)

    def test_flutter_between_floor_and_ceiling(self):
        flutter = rt.analyze(TREATED)['flutter']
        self.assertTrue(flutter['risk'])
        self.assertEqual(flutter['hardest_faces'], ['floor', 'ceiling'])
        self.assertGreater(flutter['fitzroy_to_eyring'], 1.5)

    def test_no_flutter_in_a_uniform_room(self):
        self.assertFalse(rt.analyze(box())['flutter']['risk'])

    def test_a_fully_open_room_is_reported_without_infinite_values(self):
        report = rt.analyze(box((1,) * 6))
        self.assertEqual(report['rt60_mid_s'], 0)
        self.assertEqual(report['schroeder_hz'], 0)
        self.assertIsNone(report['critical_distance_mid_m'])
        self.assertEqual(report['bass_class'], 'undefined')
        json.dumps(report, allow_nan=False)
        self.assertIn('Dc', rt.format_report(report))

    def test_a_room_without_any_absorption_is_refused(self):
        self.refused('no end', rt.analyze, box((0,) * 6), code='no_absorption')

    def test_one_axis_without_absorption(self):
        report = rt.analyze(box((.3, .3, .3, .3, 0, 0)))
        self.assertIsNone(report['bands'][0]['rt60_fitzroy_s'])
        self.assertTrue(report['flutter']['risk'])
        self.refused('no end', rt.analyze, box((.3, .3, .3, .3, 0, 0), model='fitzroy'), code='no_absorption')


class DoorTests(Case):
    def test_opening_lowers_every_band_and_extends_the_critical_distance(self):
        for name in SAFE:
            report = rt.compare_door(name)
            for band in [*report['bands'], report['midband']]:
                self.assertGreater(band['rt60_drop_s'], 0)
                self.assertGreater(band['critical_distance_gain_m'], 0)
                self.assertGreater(band['direct_to_reverberant_gain_db'], 0)

    def test_drop_by_hand(self):
        door = {'face': 'rear', 'width_m': 3, 'height_m': 2, 'material': 'm0'}
        band = rt.compare_door(box(door=door))['bands'][0]
        closed, opened = (8.05 / (-85 * math.log(1 - sabins / 85)) for sabins in (8.5, 8.5 + 6 * .9))
        self.near(band['rt60_drop_s'], closed - opened, 4)
        self.near(band['critical_distance_gain_m'], .057 * (math.sqrt(100 / opened) - math.sqrt(100 / closed)), 4)
        self.near(band['critical_distance_factor'], math.sqrt(closed / opened), 4)

    def test_comparison_matches_the_two_presets(self):
        report = rt.compare_door(CLOSED)
        self.assertEqual(report['closed']['rt60_mid_s'], rt.analyze(CLOSED)['rt60_mid_s'])
        self.assertEqual(report['open']['rt60_mid_s'], rt.analyze(OPENED)['rt60_mid_s'])
        self.assertEqual(report['bands'], rt.compare_door(OPENED)['bands'])

    def test_a_room_without_a_door_cannot_be_compared(self):
        self.refused('door', rt.compare_door, box(), code='missing_field')

    def test_the_door_must_fit(self):
        door = {'face': 'rear', 'width_m': 4.1, 'height_m': 2, 'material': 'steel_garage_door'}
        self.refused('larger', rt.parse_setup, box(door=door))
        rt.parse_setup(box(door={**door, 'face': 'left'}))
        self.refused('larger', rt.parse_setup, box(door={**door, 'width_m': 3, 'height_m': 2.6}))
        self.refused('door.face', rt.parse_setup, box(door={**door, 'face': 'ceiling'}))
        self.refused('door.open', rt.parse_setup, box(door={**door, 'width_m': 3, 'open': 1}))

    def test_door_and_patches_share_the_wall(self):
        data = box(door={'face': 'rear', 'width_m': 3, 'height_m': 2, 'material': 'steel_garage_door'})
        data['surfaces']['rear']['patches'] = [{'material': 'm0', 'area_m2': 4.1}]
        self.refused('surfaces.rear', rt.parse_setup, data)


class TreatmentTests(Case):
    def test_sabine_by_hand(self):
        # A = 8.5; 0.7 s needs 0.161 * 50 / 0.7 = 11.5: 3 sabins, each m2 of wool adds 0.99 - 0.1.
        found = rt.size_treatment(box(model='sabine', treatment={'target_rt60_s': .7}))
        self.near(found['added_sabins_m2'], 3, 3)
        self.near(found['panel_area_m2'], 3 / .89, 3)
        self.assertEqual(found['status'], 'fits')

    def test_eyring_by_hand(self):
        found = rt.size_treatment(box(treatment={'target_rt60_s': .7}))
        needed = 85 * (1 - math.exp(-.161 * 50 / .7 / 85)) - 8.5
        self.near(found['added_sabins_m2'], needed, 3)

    def test_the_covered_absorption_counts(self):
        hard, soft = (rt.size_treatment(box((.1, .1, .1, .1, .1, alpha), model='sabine',
                                            treatment={'target_rt60_s': .5})) for alpha in (.02, .2))
        self.near(hard['net_absorption_per_m2'], .97)
        self.near(soft['net_absorption_per_m2'], .79)

    def test_the_result_reaches_the_target(self):
        for name in SAFE:
            data = rt.preset_data(name)
            area = rt.size_treatment(data)['panel_area_m2']
            data['surfaces']['ceiling']['patches'].append({'material': 'mineral_wool_4in', 'area_m2': area})
            self.near(rt.analyze(data)['rt60_mid_s'], .45, 3)

    def test_nothing_is_added_at_or_below_the_target(self):
        at = sum(rt.rt60_bands(box())[2:4]) / 2
        for target in (at, 5):
            found = rt.size_treatment(box(treatment={'target_rt60_s': target}))
            self.assertEqual((found['added_sabins_m2'], found['panel_area_m2'], found['status']),
                             (0, 0, 'already_at_target'))

    def test_more_than_the_face_has(self):
        found = rt.size_treatment(box(treatment={'target_rt60_s': .2, 'cover': 'front'}))
        self.assertEqual(found['status'], 'more_than_this_face')
        self.assertGreater(found['panel_area_m2'], found['free_area_m2'])

    def test_fitzroy_cannot_be_reached_from_the_wrong_axis(self):
        found = rt.size_treatment(box(model='fitzroy', treatment={'target_rt60_s': .3, 'cover': 'front'}))
        self.assertEqual((found['status'], found['panel_area_m2']), ('not_reachable', None))

    def test_wool_on_a_surface_that_absorbs_as_much(self):
        found = rt.size_treatment(box((.05,) * 5 + (1,), treatment={'target_rt60_s': .1}))
        self.assertEqual((found['status'], found['added_sabins_m2']), ('not_reachable', None))


class InputTests(Case):
    def test_room_dimensions(self):
        for field in ('length_m', 'width_m', 'height_m'):
            for value in (0, -3, NAN, INF, -INF, True, '5', None, 10 ** 400, 1e300, 1e-300):
                data = box()
                data['room'][field] = value
                self.refused(f'room.{field}', rt.parse_setup, data)

    def test_absorption(self):
        for value in (-.01, 1.0001, NAN, INF, '0.1', True):
            self.refused('materials.m0', rt.parse_setup, box((value,) + (.1,) * 5))
        for value in (0, 1):
            rt.parse_setup(box((value,) + (.1,) * 5))

    def test_speaker_q(self):
        for value in (0, -2, NAN, INF):
            self.refused('speaker_q', rt.parse_setup, box(speaker_q=value))

    def test_listening_distance(self):
        for value in (0, -1, NAN, INF):
            self.refused('listening_distance_m', rt.parse_setup, box(listening_distance_m=value))

    def test_unknown_materials_and_presets(self):
        data = box()
        data['surfaces']['floor']['material'] = 'lava'
        self.refused('surfaces.floor', rt.parse_setup, data, code='unknown_material')
        self.refused('preset', rt.analyze, 'nowhere', code='unknown_preset')

    def test_materials_have_six_bands_and_new_names(self):
        self.refused('materials.x', rt.parse_setup, box(materials={'x': [.1] * 5}))
        self.refused('built in', rt.parse_setup, box(materials={'bare_concrete': [.5] * 6}))

    def test_unknown_and_missing_fields(self):
        self.refused('unknown', rt.parse_setup, box(colour='red'), code='unknown_field')
        for name in ('room', 'surfaces', 'listening_distance_m'):
            data = box()
            del data[name]
            self.refused(name, rt.parse_setup, data, code='missing_field')
        data = box()
        del data['surfaces']['floor']
        self.refused('surfaces.floor', rt.parse_setup, data, code='missing_field')

    def test_names_cannot_add_lines_to_the_yaml(self):
        for name in ('a\nfilters:', '', 'x' * 65, 3):
            self.refused('name', rt.parse_setup, box(name=name))

    def test_every_field_of_the_wrong_type_is_refused(self):
        for name in rt._FIELDS:
            for value in (3.5j, [[]], 'text\n', {'x': 1}):
                self.refused('', rt.parse_setup, box(**{name: value}))

    def test_json(self):
        self.assertEqual(rt.parse_json('{"a": 1}'), {'a': 1})
        for text in ('', '{', '[]', '3', '{"a": 1, "a": 2}', '{"a": {"b": 1, "b": 1}}', '{"a": NaN}',
                     '{"a": -Infinity}', '[' * 100000, b'\xff\xff'):
            self.refused('input', rt.parse_json, text, code='invalid_json')

    def test_a_number_that_overflows_is_refused(self):
        self.refused('speaker_q', rt.parse_setup, box(speaker_q=rt.parse_json('{"q": 1e999}')['q']))

    def test_input_is_not_changed(self):
        data = box()
        before = copy.deepcopy(data)
        rt.dsp_config(data)
        self.assertEqual(data, before)


class ConfigTests(Case):
    def shelf(self, **changes):
        return box(eq=[{'type': 'lowshelf', 'freq_hz': 120, 'q': .7071, 'gain_db': -3, **changes}])

    def test_boost_is_refused(self):
        for kind in rt.FILTER_TYPES:
            for gain in (1e-9, .1, 12):
                self.refused('boost', rt.parse_setup, self.shelf(type=kind, gain_db=gain), code='unsafe_request')
        rt.dsp_config(self.shelf(gain_db=0))

    def test_shelf_q(self):
        for kind in ('lowshelf', 'highshelf'):
            self.refused('shelf Q', rt.parse_setup, self.shelf(type=kind, q=.70711), code='unsafe_request')
            rt.dsp_config(self.shelf(type=kind))
        rt.dsp_config(self.shelf(type='peaking', q=4))

    def test_limiter(self):
        for value in (0, -.09, -12.01, 3):
            self.refused('limiter_dbfs', rt.parse_setup, box(limiter_dbfs=value), code='unsafe_request')
        for value in (-12, -.1):
            limiter = rt.build_config(box(limiter_dbfs=value))['filters']['output_limiter']
            self.assertEqual(limiter['parameters']['clip_limit'], value)

    def test_automatic_cuts(self):
        data = box()
        data['materials'] = {f'm{i}': [.02, .02, .05, .05, .05, .05] for i in range(6)}
        report = rt.analyze(data)
        low, high = (item['parameters'] for name, item in rt.build_config(data)['filters'].items() if 'cut' in name)
        self.assertEqual((low['type'], high['type']), ('Lowshelf', 'Highshelf'))
        self.near(low['gain'], -5 * math.log10(report['bass_ratio']), 1)
        self.near(high['gain'], -5 * math.log10(report['rt60_mid_s'] / .45), 1)

    def test_automatic_cuts_are_limited(self):
        gains = [item['parameters']['gain'] for name, item in rt.build_config(box((.001,) * 6))['filters'].items()
                 if 'cut' in name]
        self.assertEqual(gains, [-4])

    def test_a_dry_room_gets_the_limiter_only(self):
        self.assertEqual(list(rt.dsp_config(box((.5,) * 6))['config']['filters']), ['output_limiter'])

    def test_stated_filters_replace_the_automatic_ones(self):
        filters = rt.build_config(self.shelf())['filters']
        self.assertEqual(list(filters), ['reverb_cut_1', 'output_limiter'])
        self.assertEqual(filters['reverb_cut_1']['parameters'],
                         {'type': 'Lowshelf', 'freq': 120, 'q': .7071, 'gain': -3})
        self.assertEqual(list(rt.build_config(box(eq=[]))['filters']), ['output_limiter'])

    def test_a_narrow_cut_above_the_schroeder_frequency_gets_a_note(self):
        for freq, wanted in ((40, False), (3000, True)):
            notes = rt.dsp_config(self.shelf(type='peaking', q=6, freq_hz=freq))['notes']
            self.assertEqual(any('narrow and above' in note for note in notes), wanted)

    def test_yaml_has_no_exponents(self):
        self.assertEqual(rt._scalar(1e-05), '0.00001')
        self.assertEqual([rt._scalar(value) for value in (20000.0, -12.0, True, 3)], ['20000.0', '-12.0', 'true', '3'])
        text = rt.dsp_config(self.shelf(gain_db=-1e-7))['yaml']
        self.assertEqual(parse_yaml(text)['filters']['reverb_cut_1']['parameters']['gain'], 0)

    def test_sample_format_of_each_version(self):
        for version, name in (('2.1', 'S32LE'), ('4.1', 'S32_LE')):
            devices = rt.dsp_config(CLOSED, version)['config']['devices']
            self.assertEqual(devices['capture'], {'type': 'Stdin', 'channels': 2, 'format': name})
            self.assertEqual(devices['playback'], {'type': 'Stdout', 'channels': 2, 'format': name})
        self.refused('camilladsp', rt.dsp_config, CLOSED, '3')

    def test_a_warning_of_the_linter_is_a_refusal(self):
        for verdict, warnings in (('warn', ['w']), ('pass', ['w']), ('fail', [])):
            result = {'verdict': verdict, 'violations': [], 'warnings': warnings}
            with mock.patch.object(rt, 'lint_dsp_config', return_value=result):
                self.refused('linter', rt.dsp_config, CLOSED, code='lint_failed')


def _preset_config(self, name):
    report = rt.dsp_config(name)
    config = parse_yaml(report['yaml'])
    self.assertEqual(config, report['config'])
    lint = lint_dsp_config(config, speaker_mode='stereo')
    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
    self.assertEqual(config['pipeline'][-1]['names'][-1], 'output_limiter')
    self.assertEqual(config['pipeline'][-1]['channels'], [0, 1])
    self.assertTrue(-12 <= config['filters'].pop('output_limiter')['parameters']['clip_limit'] <= -.1)
    for item in config['filters'].values():
        self.assertLessEqual(item['parameters']['gain'], 0)
        self.assertLessEqual(item['parameters']['q'], .7071)


for _name in SAFE:
    setattr(ConfigTests, f'test_preset_{_name}', lambda self, name=_name: _preset_config(self, name))


class CommandTests(Case):
    def refusal(self, *arguments, text='error: '):
        done = cli(*arguments)
        self.assertEqual(done.returncode, 2, done.stdout)
        self.assertIn(text, done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        return done

    def file(self, content):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'room.json'
        path.write_text(content if isinstance(content, str) else json.dumps(content))
        return str(path)

    def test_presets(self):
        found = json.loads(cli('presets', '--json').stdout)['presets']
        self.assertEqual({item['name']: item['safe'] for item in found},
                         {**dict.fromkeys(SAFE, True), **dict.fromkeys(UNSAFE, False)})

    def test_unsafe_presets_are_refused_by_every_command(self):
        for name in UNSAFE:
            for command in rt._COMMANDS:
                done = self.refusal(command, '--preset', name)
                self.assertEqual(done.stdout, '')

    def test_refusal_as_json(self):
        done = self.refusal('emit-yaml', '--preset', 'unsafe_positive_eq_boost', '--json')
        self.assertEqual(json.loads(done.stdout)['error']['code'], 'unsafe_request')

    def test_json_of_every_command(self):
        for command, kind in (('analyze', 'analyze'), ('compare-door', 'compare-door'), ('treatment', 'treatment'),
                              ('emit-yaml', 'emit-yaml')):
            done = cli(command, '--preset', CLOSED, '--json')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            report = json.loads(done.stdout)
            self.assertEqual((report['kind'], report['name'], report['applied']), (kind, CLOSED, False))

    def test_all(self):
        for command in rt._COMMANDS:
            done = cli(command, '--all', '--json')
            self.assertEqual(done.returncode, 0)
            self.assertEqual([item['name'] for item in json.loads(done.stdout)['reports']], list(SAFE))

    def test_emitted_yaml_passes_the_linter(self):
        done = cli('emit-yaml', '--preset', SMALL, '--limiter-dbfs', '-3')
        config = parse_yaml(done.stdout)
        self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -3)
        self.assertEqual(lint_dsp_config(config, speaker_mode='stereo')['verdict'], 'pass')

    def test_input_file(self):
        done = cli('analyze', '--input', self.file(box()), '--json')
        self.assertEqual(json.loads(done.stdout), json.loads(json.dumps(rt.analyze(box()))))

    def test_options_replace_values(self):
        done = cli('analyze', '--preset', CLOSED, '--json', '--model', 'sabine', '--speaker-q', '3',
                   '--listening-distance-m', '1.5', '--target-rt60-s', '0.8', '--cover', 'left')
        report = json.loads(done.stdout)
        self.assertEqual((report['model'], report['speaker_q'], report['listening_distance_m'],
                          report['treatment']['target_rt60_mid_s'], report['treatment']['cover']),
                         ('sabine', 3, 1.5, .8, 'left'))

    def test_unsafe_files(self):
        bad_room, bad_floor = box(), box()
        bad_room['room']['height_m'] = -2.5
        bad_floor['surfaces']['floor']['material'] = 'lava'
        shelf = {'type': 'highshelf', 'freq_hz': 4000, 'q': .9, 'gain_db': -2}
        for data, text in ((bad_room, 'room.height_m'), (bad_floor, 'surfaces.floor'),
                           (box((1.5,) * 6), 'materials.m0'), (box(speaker_q=0), 'speaker_q'),
                           (box(listening_distance_m=0), 'listening_distance_m'), (box(limiter_dbfs=0), 'limiter_dbfs'),
                           (box(eq=[shelf]), 'shelf Q'), (box(eq=[{**shelf, 'q': .5, 'gain_db': 1}]), 'boost')):
            with self.subTest(text):
                self.refusal('analyze', '--input', self.file(data), text=text)

    def test_malformed_files(self):
        for content in ('{', '[]', '{"room": NaN}', '{"room": 1, "room": 2}', ' ' * (rt.MAX_INPUT_BYTES + 1)):
            self.refusal('analyze', '--input', self.file(content), text='error: input')

    def test_unreadable_paths(self):
        for path in (str(ROOT), str(ROOT / 'missing.json'), os.devnull):
            self.refusal('analyze', '--input', path, text='error: input')

    def test_unsafe_options(self):
        for option, value in (('--speaker-q', '0'), ('--speaker-q', 'nan'), ('--listening-distance-m', '-1'),
                              ('--target-rt60-s', '0'), ('--limiter-dbfs', '0'), ('--limiter-dbfs', '-12.5')):
            self.refusal('emit-yaml', '--preset', CLOSED, option, value)

    def test_wrong_arguments(self):
        for arguments in ((), ('analyze',), ('analyze', '--preset', 'nowhere'), ('play',),
                          ('analyze', '--all', '--preset', CLOSED), ('analyze', '--preset', CLOSED, '--model', 'x')):
            self.refusal(*arguments)


class ModuleTests(Case):
    def test_standard_library_only(self):
        tree = ast.parse((ROOT / 'garage_audio/room_rt60_schroeder_engine.py').read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertTrue({item.name for item in node.names} <= set(sys.stdlib_module_names))
            elif isinstance(node, ast.ImportFrom) and not node.level:
                self.assertIn(node.module, sys.stdlib_module_names)

    def test_presets_are_copies(self):
        rt.preset_data(CLOSED)['room']['length_m'] = 1
        self.assertEqual(rt.preset_data(CLOSED)['room']['length_m'], 6.1)
        self.assertFalse(dataclasses.replace(rt.parse_setup(CLOSED)).door.open)


class GuideTests(Case):
    def test_examples_print_what_the_guide_shows(self):
        blocks = re.findall(r'^```console\n(.*?)^```$', GUIDE.read_text(), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 6)
        for block in blocks:
            command, _, expected = block.partition('\n')
            with self.subTest(command):
                self.assertTrue(command.startswith(f'$ python3 -m {MODULE} '), command)
                done = cli(*shlex.split(command)[4:])
                self.assertEqual(done.stdout + done.stderr, expected)

    def test_input_example(self):
        text = re.search(r'^```json\n(.*?)^```$', GUIDE.read_text(), re.M | re.S)[1]
        self.assertEqual(rt.dsp_config(rt.parse_json(text))['lint']['verdict'], 'pass')

    def test_material_table(self):
        rows = {}
        for line in GUIDE.read_text().splitlines():
            cells = [cell.strip(' `') for cell in line.strip('|').split('|')]
            if cells[0] in rt.MATERIALS:
                rows[cells[0]] = tuple(float(cell) for cell in cells[1:7])
        self.assertEqual(rows, rt.MATERIALS)


if __name__ == '__main__':
    unittest.main()
