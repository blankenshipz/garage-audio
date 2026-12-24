"""The diffuser advisor: QRD and skyline geometry, weight, mounting safety, validation, audit and its page.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/diffuser_advisor.py.
"""
import ast
import contextlib
import copy
import io
import json
import math
import re
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import diffuser_advisor as da

PAGE = ROOT / 'docs/diffuser-advisor.md'
MODULE = ROOT / 'garage_audio/diffuser_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400, -10 ** 400)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {1: 2})

# Typed in here on their own.
SEQUENCES = {
    7: [0, 1, 4, 2, 2, 4, 1],
    11: [0, 1, 4, 9, 5, 3, 3, 5, 9, 4, 1],
    13: [0, 1, 4, 9, 3, 12, 10, 10, 12, 3, 9, 4, 1],
    17: [0, 1, 4, 9, 16, 8, 2, 15, 13, 13, 15, 2, 8, 16, 9, 4, 1],
    19: [0, 1, 4, 9, 16, 6, 17, 11, 7, 5, 5, 7, 11, 17, 6, 16, 9, 4, 1],
    23: [0, 1, 4, 9, 16, 2, 13, 3, 18, 12, 8, 6, 6, 8, 12, 18, 3, 13, 2, 16, 9, 4, 1],
}
MATRICES = {
    5: [[0, 1, 4, 4, 1], [1, 2, 0, 0, 2], [4, 0, 3, 3, 0], [4, 0, 3, 3, 0], [1, 2, 0, 0, 2]],
    7: [[0, 1, 4, 2, 2, 4, 1], [1, 2, 5, 3, 3, 5, 2], [4, 5, 1, 6, 6, 1, 5], [2, 3, 6, 4, 4, 6, 3],
        [2, 3, 6, 4, 4, 6, 3], [4, 5, 1, 6, 6, 1, 5], [1, 2, 5, 3, 3, 5, 2]],
}
BLOCKS_PRESENT = {5: 16, 7: 48, 11: 120, 13: 144}
DENSITIES = {'plywood': 600, 'mdf': 750, 'pine': 450, 'oak': 700, 'birch_plywood': 680}
COMMON_FIELDS = ('speed_of_sound_m_s', 'temperature_c', 'material', 'material_density_kg_m3', 'listener_distance_m',
                 'mounting', 'joist_lag_bolts', 'drywall_anchor_limit_kg', 'ceiling_unsupported_limit_kg')
QRD_FIELDS = ('order_n', 'design_frequency_hz', 'well_width_m', 'fin_thickness_m', 'periods', 'panel_height_m',
              'back_thickness_m', 'end_cap_thickness_m', *COMMON_FIELDS)
SKYLINE_FIELDS = ('order_n', 'design_frequency_hz', 'block_width_m', 'backing_thickness_m', 'backing_density_kg_m3',
                  *COMMON_FIELDS)
FLAGS = {'band_inverted', 'ceiling_mounting_unsafe', 'upper_limit_below_design', 'near_field_lobing_risk',
         'stud_mounting_required', 'heavy_overhead_panel'}
REFUSALS = {'band_inverted', 'ceiling_mounting_unsafe'}
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
STATUS = {'ok': 'pass', 'warn': 'warn', 'action_required': 'fail'}
RANK = ('pass', 'warn', 'fail')
CHECKS = ['diffusion_band', 'listening_distance', 'mounting']
AUDIT_CHECKS = ['structure', 'read_only', 'figures', 'verdict']

QRD = {'order_n': 7, 'design_frequency_hz': 800, 'well_width_m': 0.05}
SKY = {'order_n': 7, 'design_frequency_hz': 1000, 'block_width_m': 0.05, 'material': 'pine'}


def qrd(**changes):
    return da.design_qrd_diffuser({**QRD, **changes})


def sky(**changes):
    return da.design_skyline_diffuser({**SKY, **changes})


DESIGNS = (qrd, sky)


def without(payload, *names):
    return {key: item for key, item in payload.items() if key not in names}


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def floats(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from floats(item)
    elif isinstance(value, float):
        yield value


def spots(value, path=()):
    """(path, value) of everything inside."""
    for key, item in value.items() if isinstance(value, dict) else enumerate(value):
        yield (*path, key), item
        if isinstance(item, (dict, list)):
            yield from spots(item, (*path, key))


def put(root, path, value):
    for key in path[:-1]:
        root = root[key]
    root[path[-1]] = value


def remove(root, path):
    for key in path[:-1]:
        root = root[key]
    del root[path[-1]]


PAYLOADS = (
    ('qrd_diffuser', QRD),                                                                          # 0: suitable
    ('qrd_diffuser', {**QRD, 'periods': 2, 'temperature_c': 5, 'material': 'oak'}),                 # 1: needs studs
    ('qrd_diffuser', {**QRD, 'mounting': 'ceiling'}),                                               # 2: refused
    ('qrd_diffuser', {**QRD, 'well_width_m': 0.5}),                                                 # 3: refused
    ('qrd_diffuser', {**QRD, 'listener_distance_m': 0.5, 'well_width_m': 0.22}),                    # 4: warnings
    ('skyline_diffuser', SKY),                                                                      # 5: suitable
    ('skyline_diffuser', {**SKY, 'order_n': 11, 'mounting': 'ceiling'}),                            # 6: refused
    ('skyline_diffuser', {**SKY, 'block_width_m': 0.2, 'joist_lag_bolts': True}),                   # 7: refused
    ('skyline_diffuser', {**SKY, 'order_n': 13, 'block_width_m': 0.15, 'mounting': 'ceiling',
                          'joist_lag_bolts': True, 'backing_density_kg_m3': 800}),                  # 8: heavy overhead
    ('skyline_diffuser', {**SKY, 'order_n': 5, 'listener_distance_m': 2, 'material': None,
                          'material_density_kg_m3': 512.5}),                                        # 9: suitable
)
REFUSED = (2, 3, 6, 7)
NAMES = {'qrd_diffuser': 'design_qrd_diffuser', 'skyline_diffuser': 'design_skyline_diffuser'}


def make(kind, payload):
    return getattr(da, NAMES[kind])(payload)


def plan(index):
    kind, payload = PAYLOADS[index]
    return {'inputs': copy.deepcopy(payload), 'result': make(kind, payload)}


class ReportTests(unittest.TestCase):
    def reports(self):
        for index, (kind, payload) in enumerate(PAYLOADS):
            yield kind, make(kind, payload)
            yield 'audit', da.audit_diffuser_plan(plan(index))
        yield 'audit', da.audit_diffuser_plan(None)

    def test_every_report_is_read_only_plain_json(self):
        for kind, report in self.reports():
            with self.subTest(kind=kind):
                self.assertEqual((report['kind'], report['schema_version']), (kind, 1))
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)
                self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_no_figure_is_a_negative_zero(self):
        reports = [report for _, report in self.reports()]
        reports += [qrd(fin_thickness_m=-0.0, end_cap_thickness_m=-0.0, temperature_c=-0.0), sky(temperature_c=-0.0)]
        for report in reports:
            for value in floats(report):
                self.assertFalse(value == 0 and math.copysign(1, value) < 0, report)

    def test_every_design_is_consistent(self):
        for index, (kind, payload) in enumerate(PAYLOADS):
            with self.subTest(index=index):
                report = make(kind, payload)
                worst = max((item['status'] for item in report['checks'] if item['status'] != 'skipped'),
                            key=RANK.index)
                self.assertEqual([item['name'] for item in report['checks']], CHECKS)
                self.assertEqual(report['status'], worst)
                self.assertEqual(STATUS[report['severity']], report['status'])
                self.assertEqual(VERDICTS[report['severity']], report['verdict'])
                self.assertIs(report['ok'], worst != 'fail')
                self.assertIs(report['ok'], not REFUSALS & set(report['flags']))
                self.assertIs(report['verdict'] == 'suitable', not report['flags'])
                self.assertEqual(bool(report['violations']), worst == 'fail')
                self.assertEqual(len(report['flags']), len(set(report['flags'])))
                self.assertEqual(len(report['violations']) + len(report['warnings']), len(report['flags']))
                for flag in ('stud_mounting_required', 'ceiling_mounting_unsafe'):
                    self.assertIs(report[flag], flag in report['flags'])

    def test_the_payloads_raise_every_flag(self):
        self.assertEqual({flag for kind, payload in PAYLOADS for flag in make(kind, payload)['flags']}, FLAGS)

    def test_the_payloads_have_the_expected_verdicts(self):
        for index, (kind, payload) in enumerate(PAYLOADS):
            self.assertIs(make(kind, payload)['ok'], index not in REFUSED, index)

    def test_the_payload_stays_as_it_was(self):
        for index, (kind, payload) in enumerate(PAYLOADS):
            before = copy.deepcopy(payload)
            make(kind, payload)
            self.assertEqual(payload, before, index)

    def test_results_are_repeatable_and_independent(self):
        for kind, payload in PAYLOADS:
            first, second = make(kind, payload), make(kind, payload)
            self.assertEqual(json.dumps(first), json.dumps(second))
            first['inputs']['order_n'] = 0
            first['cut_list'].clear()
            self.assertEqual(make(kind, payload), second)

    def test_the_inputs_of_a_result_give_the_same_result(self):
        for kind, payload in PAYLOADS:
            report = make(kind, payload)
            self.assertEqual(make(kind, report['inputs']), report)

    def test_the_inputs_have_every_field(self):
        self.assertEqual(set(qrd()['inputs']), set(QRD_FIELDS))
        self.assertEqual(set(sky()['inputs']), set(SKYLINE_FIELDS))

    def test_the_module_imports_only_json_and_math(self):
        tree = ast.parse(MODULE.read_text(encoding='utf-8'))
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module)
            elif isinstance(node, ast.Name):
                self.assertNotIn(node.id, ('open', 'exec', 'eval', '__import__', 'print', 'input'))
        self.assertEqual(found, {'json', 'math'})


class QrdTests(unittest.TestCase):
    def test_the_sequence_of_every_prime(self):
        self.assertEqual(da.QRD_ORDERS, tuple(SEQUENCES))
        for order, sequence in SEQUENCES.items():
            with self.subTest(order=order):
                self.assertEqual(qrd(order_n=order)['sequence'], sequence)

    def test_a_textbook_case(self):
        report = qrd(design_frequency_hz=500)
        self.assertEqual(report['depth_step_m'], 0.049)
        self.assertEqual(report['well_depths_m'], [0, 0.049, 0.196, 0.098, 0.098, 0.196, 0.049])
        self.assertEqual(report['max_well_depth_m'], 0.196)
        self.assertEqual(report['upper_frequency_hz'], 3430)
        self.assertEqual(report['min_listening_distance_m'], 2.058)

    def test_the_depths(self):
        for order, sequence in SEQUENCES.items():
            for design in (300, 1234.5):
                with self.subTest(order=order, design=design):
                    report = qrd(order_n=order, design_frequency_hz=design)
                    for residue, depth in zip(sequence, report['well_depths_m'], strict=True):
                        self.assertAlmostEqual(depth, residue * 343 / (2 * order * design), delta=1e-6)
                    self.assertAlmostEqual(report['depth_step_m'], 343 / (2 * order * design), delta=1e-6)
                    self.assertEqual(report['max_well_depth_m'], max(report['well_depths_m']))

    def test_the_band(self):
        for width in (0.02, 0.05, 0.1):
            report = qrd(well_width_m=width)
            self.assertEqual(report['diffusion_band_low_hz'], 400)
            self.assertAlmostEqual(report['diffusion_band_high_hz'], 343 / (2 * width), places=5)
            self.assertEqual(report['upper_frequency_hz'], report['diffusion_band_high_hz'])

    def test_the_panel_width_and_the_fins(self):
        for order in SEQUENCES:
            for periods in (1, 3):
                for fin in (0, 0.004):
                    with self.subTest(order=order, periods=periods, fin=fin):
                        report = qrd(order_n=order, periods=periods, fin_thickness_m=fin)
                        wells = order * periods
                        self.assertEqual((report['well_count'], report['sequence_length'], report['fin_count']),
                                         (wells, wells, wells + 1))
                        self.assertAlmostEqual(report['panel_width_m'], wells * 0.05 + (wells + 1) * fin, places=6)

    def test_the_panel_depth(self):
        for back in (0.003, 0.012, 0.05):
            report = qrd(back_thickness_m=back)
            self.assertAlmostEqual(report['panel_depth_m'], 0.1225 + back, places=6)

    def test_the_periods_repeat_the_sequence(self):
        one = qrd()
        for periods in (2, 10):
            report = qrd(periods=periods)
            self.assertEqual(report['periods'], periods)
            self.assertEqual(report['sequence'], SEQUENCES[7] * periods)
            self.assertEqual(report['well_depths_m'], one['well_depths_m'] * periods)
            self.assertEqual(report['max_well_depth_m'], one['max_well_depth_m'])

    def test_the_cut_list(self):
        for order in SEQUENCES:
            with self.subTest(order=order):
                report = qrd(order_n=order, periods=3, panel_height_m=0.9)
                cuts = report['cut_list']
                self.assertEqual({item['residue']: item['count'] for item in cuts['wells']},
                                 Counter(report['sequence']))
                self.assertEqual({item['depth_m'] for item in cuts['wells']}, set(report['well_depths_m']))
                self.assertEqual([item['residue'] for item in cuts['wells']], sorted(set(SEQUENCES[order])))
                self.assertEqual(cuts['divider_fins'], {'count': 3 * order + 1, 'depth_m': report['max_well_depth_m'],
                                                        'height_m': 0.9, 'thickness_m': 0.006})
                self.assertEqual(cuts['back_panel'], {'width_m': report['panel_width_m'], 'height_m': 0.9,
                                                      'thickness_m': 0.012})
                self.assertEqual(cuts['end_caps'], {'count': 2, 'width_m': report['panel_width_m'],
                                                    'depth_m': report['panel_depth_m'], 'thickness_m': 0.012})

    def test_no_end_caps(self):
        report = qrd(end_cap_thickness_m=0)
        self.assertEqual(report['cut_list']['end_caps']['count'], 0)
        self.assertLess(report['estimated_weight_kg'], qrd()['estimated_weight_kg'])

    def test_the_volume_and_weight(self):
        for order, periods, height, fin, back, cap in ((7, 1, 1.2, 0.006, 0.012, 0.012), (13, 2, 0.6, 0.003, 0.018, 0),
                                                       (23, 1, 2, 0, 0.009, 0.02)):
            with self.subTest(order=order):
                report = qrd(order_n=order, periods=periods, panel_height_m=height, fin_thickness_m=fin,
                             back_thickness_m=back, end_cap_thickness_m=cap)
                wells = order * periods
                deepest = max(SEQUENCES[order]) * 343 / (2 * order * 800)
                width = wells * 0.05 + (wells + 1) * fin
                boards = [width * height * back, *[fin * deepest * height] * (wells + 1),
                          *[width * (deepest + back) * cap] * 2]
                self.assertAlmostEqual(report['material_volume_m3'], sum(boards), delta=1e-6)
                self.assertAlmostEqual(report['estimated_weight_kg'], sum(boards) * 600, delta=1e-5)

    def test_the_defaults(self):
        self.assertEqual(qrd(), qrd(periods=1, fin_thickness_m=0.006, panel_height_m=1.2, back_thickness_m=0.012,
                                    end_cap_thickness_m=0.012, speed_of_sound_m_s=343, material='plywood',
                                    mounting='wall', joist_lag_bolts=False, drywall_anchor_limit_kg=10,
                                    ceiling_unsupported_limit_kg=5))


class SkylineTests(unittest.TestCase):
    def test_typed_in_matrices(self):
        for order, matrix in MATRICES.items():
            self.assertEqual(sky(order_n=order)['residue_matrix'], matrix)
        self.assertEqual(sky()['residue_matrix'][1], [1, 2, 5, 3, 3, 5, 2])

    def test_the_matrix_of_every_prime(self):
        self.assertEqual(da.SKYLINE_ORDERS, tuple(BLOCKS_PRESENT))
        for order in BLOCKS_PRESENT:
            matrix = sky(order_n=order)['residue_matrix']
            self.assertEqual(len(matrix), order)
            for i, row in enumerate(matrix):
                self.assertEqual(row, [(i ** 2 + j ** 2) % order for j in range(order)])
                self.assertEqual(row, [line[i] for line in matrix])     # symmetrical

    def test_the_heights(self):
        for order in BLOCKS_PRESENT:
            for design in (700, 2345.6):
                with self.subTest(order=order, design=design):
                    report = sky(order_n=order, design_frequency_hz=design)
                    step = 343 / (2 * order * design)
                    self.assertAlmostEqual(report['height_step_m'], step, delta=1e-6)
                    for residues, heights in zip(report['residue_matrix'], report['height_matrix_m'], strict=True):
                        for residue, height in zip(residues, heights, strict=True):
                            self.assertAlmostEqual(height, residue * step, delta=1e-6)
                    self.assertEqual(report['max_block_height_m'], max(map(max, report['height_matrix_m'])))

    def test_the_block_counts(self):
        for order, present in BLOCKS_PRESENT.items():
            report = sky(order_n=order)
            self.assertEqual((report['block_count'], report['blocks_present']), (order * order, present))
            self.assertEqual(present, sum(residue > 0 for row in report['residue_matrix'] for residue in row))

    def test_the_footprint_and_depth(self):
        for order in BLOCKS_PRESENT:
            report = sky(order_n=order, block_width_m=0.04, backing_thickness_m=0.02)
            self.assertAlmostEqual(report['panel_width_m'], order * 0.04, places=6)
            self.assertEqual(report['panel_length_m'], report['panel_width_m'])
            self.assertAlmostEqual(report['footprint_m2'], (order * 0.04) ** 2, places=6)
            self.assertAlmostEqual(report['panel_depth_m'], report['max_block_height_m'] + 0.02, delta=2e-6)

    def test_the_band_starts_at_the_design_frequency(self):
        report = sky(design_frequency_hz=1500, block_width_m=0.04)
        self.assertEqual((report['diffusion_band_low_hz'], report['diffusion_band_high_hz']), (1500, 4287.5))
        self.assertEqual(report['upper_frequency_hz'], 4287.5)

    def test_the_lumber(self):
        self.assertEqual(sky()['total_lumber_length_m'], 4.116)     # 8 * (1 + .. + 6) steps of 0.0245 m
        for order in BLOCKS_PRESENT:
            report = sky(order_n=order)
            total = sum(map(sum, report['height_matrix_m']))
            self.assertAlmostEqual(report['total_lumber_length_m'], total, delta=1e-6 * order ** 2)
            self.assertEqual(report['stock_cross_section_m'], 0.05)

    def test_the_cut_list(self):
        for order in BLOCKS_PRESENT:
            with self.subTest(order=order):
                report = sky(order_n=order)
                blocks = report['cut_list']['blocks']
                counts = Counter(residue for row in report['residue_matrix'] for residue in row if residue)
                self.assertEqual({item['residue']: item['count'] for item in blocks}, counts)
                self.assertEqual(sum(item['count'] for item in blocks), report['blocks_present'])
                for item in blocks:
                    self.assertAlmostEqual(item['height_m'], item['residue'] * 343 / (2 * order * 1000), delta=1e-6)
                side = report['panel_width_m']
                self.assertEqual(report['cut_list']['backing'], {'width_m': side, 'length_m': side,
                                                                 'thickness_m': 0.018})

    def test_the_weights(self):
        for order in BLOCKS_PRESENT:
            for backing_density in (None, 800):
                with self.subTest(order=order, backing_density=backing_density):
                    report = sky(order_n=order, backing_density_kg_m3=backing_density)
                    length = sum((i * i + j * j) % order for i in range(order) for j in range(order)) \
                        * 343 / (2 * order * 1000)
                    blocks, backing = length * 0.05 ** 2, (order * 0.05) ** 2 * 0.018
                    self.assertAlmostEqual(report['block_volume_m3'], blocks, delta=1e-6)
                    self.assertAlmostEqual(report['backing_volume_m3'], backing, delta=1e-6)
                    self.assertAlmostEqual(report['blocks_weight_kg'], blocks * 450, delta=1e-5)
                    self.assertAlmostEqual(report['backing_weight_kg'], backing * (backing_density or 450), delta=1e-5)
                    self.assertAlmostEqual(report['estimated_weight_kg'],
                                           report['blocks_weight_kg'] + report['backing_weight_kg'], delta=2e-6)

    def test_the_backing_density_changes_only_the_backing(self):
        same, heavy = sky(), sky(backing_density_kg_m3=900)
        self.assertEqual((same['backing_density_kg_m3'], heavy['backing_density_kg_m3']), (450, 900))
        self.assertEqual(heavy['material_density_kg_m3'], 450)
        self.assertEqual(heavy['blocks_weight_kg'], same['blocks_weight_kg'])
        self.assertAlmostEqual(heavy['backing_weight_kg'], 2 * same['backing_weight_kg'], places=5)

    def test_the_defaults(self):
        self.assertEqual(sky(), sky(backing_thickness_m=0.018, speed_of_sound_m_s=343, mounting='wall'))
        self.assertEqual(da.design_skyline_diffuser(without(SKY, 'material')), sky(material='plywood'))


class SoundAndMaterialTests(unittest.TestCase):
    def test_the_temperature(self):
        for design in DESIGNS:
            for temperature, speed in ((0, 331.3), (20, 343.21), (-20, 318.94), (40, 354.73)):
                self.assertAlmostEqual(design(temperature_c=temperature)['speed_of_sound_m_s'], speed, delta=0.02)

    def test_the_temperature_is_the_same_as_its_speed(self):
        speed = 331.3 * math.sqrt(1 + 12 / 273.15)
        for design in DESIGNS:
            warm, given = design(temperature_c=12), design(speed_of_sound_m_s=speed)
            self.assertIsNone(warm['inputs']['speed_of_sound_m_s'])
            self.assertEqual(without(warm, 'inputs'), without(given, 'inputs'))

    def test_the_speed_scales_the_geometry(self):
        self.assertAlmostEqual(qrd(speed_of_sound_m_s=360)['max_well_depth_m'], 4 * 360 / (14 * 800), places=6)
        self.assertAlmostEqual(sky(speed_of_sound_m_s=360)['max_block_height_m'], 6 * 360 / 14000, places=6)

    def test_the_presets(self):
        self.assertEqual(da.MATERIAL_KG_M3, DENSITIES)
        for design in DESIGNS:
            for material, density in DENSITIES.items():
                report = design(material=material)
                self.assertEqual(report['material_density_kg_m3'], density)
                self.assertEqual(report['inputs']['material'], material)

    def test_an_explicit_density(self):
        for design in DESIGNS:
            report = design(material=None, material_density_kg_m3=750)
            self.assertIsNone(report['inputs']['material'])
            self.assertEqual(without(report, 'inputs'), without(design(material='mdf'), 'inputs'))

    def test_the_weight_is_proportional_to_the_density(self):
        for design in DESIGNS:
            light, heavy = (design(material=None, material_density_kg_m3=density)['estimated_weight_kg']
                            for density in (300, 900))
            self.assertAlmostEqual(heavy, 3 * light, delta=1e-5)


class DistanceAndBandTests(unittest.TestCase):
    def test_three_wavelengths(self):
        for design in DESIGNS:
            for frequency in (250, 1000, 3000):
                self.assertAlmostEqual(design(design_frequency_hz=frequency)['min_listening_distance_m'],
                                       3 * 343 / frequency, places=6)

    def test_a_listener_who_is_too_close(self):
        for design in DESIGNS:
            report = design(listener_distance_m=0.5)
            self.assertEqual(report['flags'], ['near_field_lobing_risk'])
            self.assertEqual((report['ok'], report['verdict']), (True, 'improve'))
            self.assertEqual(check(report, 'listening_distance')['status'], 'warn')

    def test_exactly_the_minimum_is_enough(self):
        for design in DESIGNS:
            for frequency in (700, 1000, 1300):         # also where the distance is rounded
                needed = design(design_frequency_hz=frequency)['min_listening_distance_m']
                for distance, status in ((needed, 'pass'), (needed + 1e-6, 'pass'), (needed - 1e-6, 'warn')):
                    report = design(design_frequency_hz=frequency, listener_distance_m=distance)
                    self.assertEqual(check(report, 'listening_distance')['status'], status, (frequency, distance))

    def test_an_unknown_distance_is_skipped(self):
        for design in DESIGNS:
            report = design()
            self.assertEqual(check(report, 'listening_distance')['status'], 'skipped')
            self.assertTrue(any('listener_distance_m' in text for text in report['recommendations']))
            self.assertEqual(report['verdict'], 'suitable')

    def test_wells_below_the_design_frequency(self):
        report = qrd(well_width_m=0.3, panel_height_m=0.2)          # up to 571.7 Hz; the band starts at 400 Hz
        self.assertEqual(report['flags'], ['upper_limit_below_design'])
        self.assertEqual((report['ok'], report['verdict']), (True, 'improve'))

    def test_wells_without_a_band(self):
        report = qrd(well_width_m=0.5, panel_height_m=0.1)          # up to 343 Hz
        self.assertEqual(report['flags'], ['band_inverted', 'upper_limit_below_design'])
        self.assertEqual((report['ok'], report['verdict']), (False, 'do_not_use_as_is'))
        self.assertEqual(check(report, 'diffusion_band')['status'], 'fail')

    def test_the_borders_of_the_qrd_band(self):
        self.assertEqual(qrd(design_frequency_hz=3430, panel_height_m=0.2)['flags'], [])
        self.assertEqual(qrd(design_frequency_hz=3430.1, panel_height_m=0.2)['flags'], ['upper_limit_below_design'])
        self.assertIn('band_inverted', qrd(design_frequency_hz=6860, panel_height_m=0.2)['flags'])
        self.assertNotIn('band_inverted', qrd(design_frequency_hz=6859.9, panel_height_m=0.2)['flags'])

    def test_blocks_without_a_band(self):
        self.assertEqual(sky(design_frequency_hz=3429.9)['flags'], [])
        for frequency in (3430, 5000):
            report = sky(design_frequency_hz=frequency)
            self.assertEqual(report['flags'], ['band_inverted'])
            self.assertEqual((report['ok'], report['severity']), (False, 'action_required'))


class MountingTests(unittest.TestCase):
    HEAVY = {'order_n': 13, 'block_width_m': 0.05}      # about 17 kg
    HUGE = {'order_n': 13, 'block_width_m': 0.15}       # about 156 kg

    def test_a_light_wall_panel(self):
        for design in DESIGNS:
            report = design()
            self.assertLess(report['estimated_weight_kg'], 10)
            self.assertIs(report['stud_mounting_required'], False)
            self.assertEqual(check(report, 'mounting')['status'], 'pass')

    def test_a_heavy_wall_panel_needs_studs(self):
        for report in (qrd(periods=2), sky(**self.HEAVY)):
            self.assertGreater(report['estimated_weight_kg'], 10)
            self.assertEqual(report['flags'], ['stud_mounting_required'])
            self.assertIs(report['stud_mounting_required'], True)
            self.assertIs(report['ceiling_mounting_unsafe'], False)
            self.assertEqual((report['ok'], report['verdict']), (True, 'improve'))
            self.assertTrue(any('stud' in text for text in report['recommendations']))

    def test_bolts_clear_the_stud_flag(self):
        for report in (qrd(periods=2, joist_lag_bolts=True), sky(**self.HEAVY, joist_lag_bolts=True)):
            self.assertEqual((report['flags'], report['verdict']), ([], 'suitable'))
            self.assertIs(report['stud_mounting_required'], False)

    def test_a_heavy_ceiling_panel_is_refused(self):
        for report in (qrd(mounting='ceiling'), sky(**self.HEAVY, mounting='ceiling')):
            self.assertEqual(report['flags'], ['ceiling_mounting_unsafe'])
            self.assertIs(report['ceiling_mounting_unsafe'], True)
            self.assertIs(report['stud_mounting_required'], False)
            self.assertEqual((report['ok'], report['verdict']), (False, 'do_not_use_as_is'))
            self.assertIn('fall on people', report['violations'][0])
            self.assertTrue(any('lag bolts' in text for text in report['recommendations']))

    def test_bolts_clear_the_ceiling_flag(self):
        for report in (qrd(mounting='ceiling', joist_lag_bolts=True),
                       sky(**self.HEAVY, mounting='ceiling', joist_lag_bolts=True)):
            self.assertEqual((report['ok'], report['flags']), (True, []))
            self.assertIs(report['ceiling_mounting_unsafe'], False)

    def test_a_light_ceiling_panel(self):
        report = sky(order_n=5, mounting='ceiling')
        self.assertLess(report['estimated_weight_kg'], 5)
        self.assertEqual((report['ok'], report['flags']), (True, []))

    def test_a_ceiling_panel_always_gets_the_safety_cable(self):
        for changes in ({'order_n': 5}, self.HEAVY, {**self.HEAVY, 'joist_lag_bolts': True}):
            self.assertTrue(any(text.startswith('Add a safety cable')
                                for text in sky(**changes, mounting='ceiling')['recommendations']))
        self.assertFalse(any('cable' in text for text in sky()['recommendations']))

    def test_every_panel_has_to_be_weighed(self):
        for kind, payload in PAYLOADS:
            self.assertTrue(any('Weigh the finished panel' in text for text in make(kind, payload)['recommendations']))

    def test_a_very_heavy_overhead_panel(self):
        report = sky(**self.HUGE, design_frequency_hz=700, mounting='ceiling', joist_lag_bolts=True)
        self.assertGreater(report['estimated_weight_kg'], 50)
        self.assertEqual((report['flags'], report['verdict']), (['heavy_overhead_panel'], 'improve'))

    def test_a_high_limit_does_not_hide_a_heavy_overhead_panel(self):
        report = qrd(periods=8, mounting='ceiling', ceiling_unsupported_limit_kg=100)
        self.assertTrue(50 < report['estimated_weight_kg'] < 100)
        self.assertEqual(report['flags'], ['heavy_overhead_panel'])

    def test_a_very_heavy_panel_on_a_wall_is_not_overhead(self):
        report = sky(**self.HUGE, design_frequency_hz=700, joist_lag_bolts=True)
        self.assertEqual(report['flags'], [])

    def test_custom_limits(self):
        weight = qrd()['estimated_weight_kg']
        for mounting, field, flag in (('wall', 'drywall_anchor_limit_kg', 'stud_mounting_required'),
                                      ('ceiling', 'ceiling_unsupported_limit_kg', 'ceiling_mounting_unsafe')):
            for limit, flags in ((weight, []), (weight + 1, []), (weight - 1e-6, [flag]), (0.5, [flag])):
                with self.subTest(mounting=mounting, limit=limit):
                    self.assertEqual(qrd(mounting=mounting, **{field: limit})['flags'], flags)

    def test_each_limit_counts_only_for_its_mounting(self):
        self.assertEqual(qrd(ceiling_unsupported_limit_kg=0.5)['flags'], [])
        self.assertEqual(qrd(mounting='ceiling', drywall_anchor_limit_kg=100)['flags'], ['ceiling_mounting_unsafe'])

    def test_the_worst_check_decides(self):
        report = qrd(periods=2, mounting='ceiling', listener_distance_m=0.5)
        self.assertEqual(report['flags'], ['near_field_lobing_risk', 'ceiling_mounting_unsafe'])
        self.assertEqual((report['severity'], report['status']), ('action_required', 'fail'))
        self.assertEqual((len(report['violations']), len(report['warnings'])), (1, 1))


class ValidationTests(unittest.TestCase):
    CASES = ((da.design_qrd_diffuser, QRD, QRD_FIELDS), (da.design_skyline_diffuser, SKY, SKYLINE_FIELDS))

    def refused(self, evaluate, payload, code=None):
        with self.assertRaises(da.DiffuserAdvisorError) as caught:
            evaluate(payload)
        error = caught.exception
        self.assertIsInstance(error, ValueError)
        self.assertEqual(da.error_payload(error), {'code': error.code, 'message': error.message})
        self.assertEqual(str(error), error.message)
        self.assertLess(len(error.message), 600)
        if code:
            self.assertEqual(error.code, code, error.message)

    @staticmethod
    def base(payload, field):
        """The payload without what excludes the field."""
        return without(payload, 'material') if field == 'material_density_kg_m3' else payload

    def test_unsupported_orders(self):
        for evaluate, payload, _ in self.CASES:
            for odd in (-7, 0, 1, 2, 3, 4, 6, 8, 9, 15, 21, 25, 29, 31, 7.0, 7.5, '7', True, False, [7], NAN):
                with self.subTest(odd=odd):
                    self.refused(evaluate, {**payload, 'order_n': odd}, 'invalid_argument')

    def test_each_design_has_its_own_orders(self):
        self.refused(da.design_qrd_diffuser, {**QRD, 'order_n': 5}, 'invalid_argument')
        for order in (17, 19, 23):
            self.refused(da.design_skyline_diffuser, {**SKY, 'order_n': order}, 'invalid_argument')

    def test_strange_values_are_refused_in_every_field(self):
        for evaluate, payload, fields in self.CASES:
            for field in fields:
                for odd in (*NOT_NUMBERS, -1000, 'pine ', '', (), set(), object(), b'1'):
                    if field == 'joist_lag_bolts' and type(odd) is bool:
                        continue
                    with self.subTest(field=field, odd=str(odd)[:20]):
                        self.refused(evaluate, {**self.base(payload, field), field: odd})

    def test_limits(self):
        common = (('design_frequency_hz', 50, 10_000, 49.9, 10_001), ('speed_of_sound_m_s', 300, 380, 299.9, 380.1),
                  ('temperature_c', -20, 60, -20.1, 60.1), ('material_density_kg_m3', 100, 2000, 99.9, 2000.1),
                  ('listener_distance_m', 0.1, 50, 0.09, 50.1), ('drywall_anchor_limit_kg', 0.5, 100, 0.4, 100.1),
                  ('ceiling_unsupported_limit_kg', 0.5, 100, 0.4, 100.1))
        for evaluate, payload, cases in (
                (da.design_qrd_diffuser, QRD,
                 (*common, ('well_width_m', 0.005, 0.5, 0.0049, 0.51), ('fin_thickness_m', 0, 0.05, -0.001, 0.051),
                  ('periods', 1, 10, 0, 11), ('panel_height_m', 0.1, 4, 0.09, 4.1),
                  ('back_thickness_m', 0.003, 0.05, 0.002, 0.051), ('end_cap_thickness_m', 0, 0.05, -0.001, 0.051))),
                (da.design_skyline_diffuser, SKY,
                 (*common, ('block_width_m', 0.005, 0.5, 0.0049, 0.51),
                  ('backing_thickness_m', 0.003, 0.05, 0.002, 0.051),
                  ('backing_density_kg_m3', 100, 2000, 99.9, 2000.1)))):
            for field, low, high, below, above in cases:
                base = self.base(payload, field)
                for value in (low, high):
                    with self.subTest(field=field, value=value):
                        json.dumps(evaluate({**base, field: value}), allow_nan=False)
                for value in (below, above):
                    with self.subTest(field=field, value=value):
                        self.refused(evaluate, {**base, field: value}, 'invalid_argument')

    def test_the_corners_of_the_input_space_pass_their_audit(self):
        for design in (50, 10_000):
            for width in (0.005, 0.5):
                for evaluate, payload in (
                        (da.design_qrd_diffuser, {'order_n': 23, 'well_width_m': width, 'periods': 10,
                                                  'panel_height_m': 4, 'fin_thickness_m': 0}),
                        (da.design_skyline_diffuser, {'order_n': 13, 'block_width_m': width})):
                    payload['design_frequency_hz'] = design
                    report = json.loads(json.dumps(evaluate(payload), allow_nan=False))
                    self.assertGreater(report['estimated_weight_kg'], 0)
                    self.assertTrue(da.audit_diffuser_plan({'inputs': payload, 'result': report})['ok'])

    def test_periods_are_whole(self):
        for odd in (1.0, 2.5, '2', True):
            self.refused(da.design_qrd_diffuser, {**QRD, 'periods': odd}, 'invalid_argument')

    def test_bolts_are_true_or_false(self):
        for evaluate, payload, _ in self.CASES:
            for odd in (0, 1, 'true', 'yes', [], 1.0):
                self.refused(evaluate, {**payload, 'joist_lag_bolts': odd}, 'invalid_argument')

    def test_choices(self):
        for evaluate, payload, _ in self.CASES:
            for field, values in (('material', ('Plywood', 'steel', '', ['pine'])),
                                  ('mounting', ('floor', 'WALL', '', ['wall']))):
                for odd in values:
                    self.refused(evaluate, {**payload, field: odd}, 'invalid_argument')

    def test_unknown_fields(self):
        for evaluate, payload, _ in self.CASES:
            for field in ('order', 'Order_N', 'applied', 'live_sound_changed', '', 'x' * 60):
                for value in (1, None, False):
                    with self.subTest(field=field, value=value):
                        self.refused(evaluate, {**payload, field: value}, 'unknown_field')
            self.refused(evaluate, {**payload, 1: 2}, 'invalid_argument')
            self.refused(evaluate, {**payload, 'x' * 100: 2}, 'invalid_argument')

    def test_fields_of_the_other_design(self):
        self.refused(da.design_qrd_diffuser, {**QRD, 'block_width_m': 0.05}, 'unknown_field')
        self.refused(da.design_skyline_diffuser, {**SKY, 'periods': 2}, 'unknown_field')

    def test_missing_fields(self):
        for evaluate, payload, _ in self.CASES:
            self.refused(evaluate, {}, 'missing_field')
            for name in without(payload, 'material'):
                with self.subTest(name=name):
                    self.refused(evaluate, without(payload, name), 'missing_field')
                    self.refused(evaluate, {**payload, name: None}, 'missing_field')

    def test_none_is_not_given(self):
        for evaluate, payload, fields in self.CASES:
            self.assertEqual(evaluate({**dict.fromkeys(fields), **payload}), evaluate(payload))

    def test_conflicting_fields(self):
        for evaluate, payload, _ in self.CASES:
            for pair in ({'speed_of_sound_m_s': 343, 'temperature_c': 20},
                         {'material': 'pine', 'material_density_kg_m3': 450}):
                self.refused(evaluate, {**payload, **pair}, 'conflicting_fields')
                for name in pair:
                    evaluate({**payload, **pair, name: None})

    def test_what_is_no_object(self):
        endless = {}
        endless['order_n'] = [endless]
        for evaluate, *_ in self.CASES:
            for odd in (*JUNK, {}, endless):
                with self.subTest(odd=str(odd)[:20]):
                    self.refused(evaluate, odd)

    def test_payloads_that_are_too_large(self):
        nested = []
        for _ in range(20):
            nested = [nested]
        for evaluate, payload, _ in self.CASES:
            for odd in ('x' * (1024 * 1024 + 1), [0] * 5000, ['\u20ac' * 8000] * 30, 2 ** 65, nested):
                with self.subTest(kind=type(odd).__name__):
                    self.refused(evaluate, {**payload, 'listener_distance_m': odd}, 'too_large')


class AuditTests(unittest.TestCase):
    def fails(self, payload):
        audit = da.audit_diffuser_plan(payload)
        self.assertIs(audit['ok'], False)
        self.assertEqual(audit['status'], 'fail')
        self.assertTrue(audit['violations'])
        self.assertIs(audit['applied'], False)
        self.assertIs(audit['live_sound_changed'], False)
        self.assertEqual([item['name'] for item in audit['checks']], AUDIT_CHECKS)
        json.dumps(audit, allow_nan=False)
        return audit

    def failed_check(self, payload, name):
        audit = self.fails(payload)
        self.assertEqual(check(audit, name)['status'], 'fail', audit['violations'])
        return audit

    def test_genuine_results_pass_also_after_json(self):
        for index, (kind, _) in enumerate(PAYLOADS):
            honest = plan(index)
            whole = json.loads(json.dumps(honest), parse_float=lambda text: int(float(text)) if float(text).is_integer()
                               else float(text))        # a JSON writer that turns 800.0 into 800
            normalised = {'inputs': honest['result']['inputs'], 'result': honest['result']}
            named = {**honest, 'function': NAMES[kind]}
            for payload in (honest, json.loads(json.dumps(honest)), whole, normalised, named):
                with self.subTest(index=index):
                    before = copy.deepcopy(payload)
                    audit = da.audit_diffuser_plan(payload)
                    self.assertEqual(payload, before)
                    self.assertTrue(audit['ok'], audit['violations'])
                    self.assertEqual((audit['kind'], audit['audited_kind']), ('audit', kind))
                    self.assertEqual(audit['recomputed_severity'], honest['result']['severity'])
                    self.assertEqual(audit['recomputed_verdict'], honest['result']['verdict'])
                    risks = honest['result']['violations'] + honest['result']['warnings']
                    self.assertEqual(audit['warnings'], [f'Stated risk: {text}' for text in risks])

    def test_an_honest_refusal_is_genuine_but_never_suitable(self):
        for index in REFUSED:
            audit = da.audit_diffuser_plan(plan(index))
            self.assertEqual((audit['ok'], audit['status'], audit['recomputed_verdict']),
                             (True, 'warn', 'do_not_use_as_is'))

    def test_every_field_is_checked(self):
        """Each value of each result, removed or replaced one at a time."""
        for index in (1, 2, 6, 9):
            honest = plan(index)
            for path, old in spots(honest['result']):
                changes = ['remove', NAN, INF, 'other']
                if type(old) is not bool:
                    changes.append(True)
                if type(old) in (int, float):
                    changes += [old * 1.001 + 0.001, -old - 1]
                for change in changes:
                    forged = copy.deepcopy(honest)
                    if change == 'remove':
                        remove(forged['result'], path)
                    else:
                        put(forged['result'], path, change)
                    with self.subTest(index=index, path=path, change=change):
                        self.assertIs(da.audit_diffuser_plan(forged)['ok'], False)

    def test_tampered_figures(self):
        for index in (1, 6):
            for field, value in plan(index)['result'].items():
                if type(value) is float:
                    with self.subTest(index=index, field=field):
                        forged = plan(index)
                        forged['result'][field] = value * 1.01
                        self.failed_check(forged, 'figures')

    def test_tampered_sequence_entries(self):
        for position in range(14):
            for field in ('sequence', 'well_depths_m'):
                forged = plan(1)
                forged['result'][field][position] += 1
                audit = self.failed_check(forged, 'figures')
                self.assertTrue(any(f'{field}[{position}]' in text for text in audit['violations']))

    def test_tampered_matrix_entries(self):
        for row in range(7):
            for column in range(7):
                for field in ('residue_matrix', 'height_matrix_m'):
                    forged = plan(5)
                    forged['result'][field][row][column] += 1
                    audit = self.failed_check(forged, 'figures')
                    self.assertTrue(any(f'{field}[{row}][{column}]' in text for text in audit['violations']))

    def test_lists_of_another_length(self):
        for index, field in ((1, 'sequence'), (1, 'well_depths_m'), (5, 'residue_matrix'), (5, 'height_matrix_m')):
            for change in (lambda items: items.pop(), lambda items: items.append(copy.copy(items[0])),
                           lambda items: items.clear()):
                forged = plan(index)
                change(forged['result'][field])
                self.failed_check(forged, 'figures')

    def test_tampered_cut_lists(self):
        for index in (1, 6):
            for path, value in spots(plan(index)['result']['cut_list']):
                if type(value) in (int, float):
                    with self.subTest(index=index, path=path):
                        forged = plan(index)
                        put(forged['result']['cut_list'], path, value + 1)
                        self.failed_check(forged, 'figures')

    def test_tampered_mounting_fields(self):
        for index in (0, 1, 2, 6):
            for field in ('stud_mounting_required', 'ceiling_mounting_unsafe'):
                old = plan(index)['result'][field]
                for value in (not old, int(old), None, str(old)):
                    with self.subTest(index=index, field=field, value=value):
                        forged = plan(index)
                        forged['result'][field] = value
                        self.failed_check(forged, 'figures')

    def test_a_removed_risk_flag(self):
        for index, (kind, payload) in enumerate(PAYLOADS):
            for flag in make(kind, payload)['flags']:
                with self.subTest(index=index, flag=flag):
                    forged = plan(index)
                    forged['result']['flags'].remove(flag)
                    self.failed_check(forged, 'verdict')

    def test_an_added_flag(self):
        forged = plan(0)
        forged['result']['flags'].append('heavy_overhead_panel')
        self.failed_check(forged, 'verdict')

    def test_tampered_verdicts(self):
        for index in (1, *REFUSED):
            honest = plan(index)['result']
            for change in ({'severity': 'ok'}, {'severity': 'critical'}, {'verdict': 'suitable'},
                           {'ok': not honest['ok']}, {'ok': int(honest['ok'])}, {'status': 'pass'}, {'flags': []}, {'recommendations': []},
                           {'warnings': ['none']}, {'violations': ['none']}, {'checks': []}):
                with self.subTest(index=index, change=change):
                    forged = plan(index)
                    forged['result'].update(change)
                    self.failed_check(forged, 'verdict')

    def test_tampered_checks(self):
        for position in range(3):
            for field in ('name', 'status', 'message'):
                forged = plan(6)
                forged['result']['checks'][position][field] = 'pass '
                self.failed_check(forged, 'verdict')
        forged = plan(6)
        forged['result']['checks'].reverse()
        self.failed_check(forged, 'verdict')

    def test_a_refused_design_that_claims_to_be_ok(self):
        """The whole result of a safe design, put on the inputs of a refused one."""
        for index, change in ((2, {'mounting': 'wall'}), (3, {'well_width_m': 0.05}), (6, {'order_n': 5}),
                              (7, {'block_width_m': 0.05})):
            honest = plan(index)
            result = make(PAYLOADS[index][0], {**honest['inputs'], **change})
            self.assertTrue(result['ok'])
            for claimed in (result, {**result, 'inputs': honest['result']['inputs']}):
                with self.subTest(index=index):
                    audit = self.failed_check({'inputs': honest['inputs'], 'result': claimed}, 'verdict')
                    self.assertEqual(audit['recomputed_verdict'], 'do_not_use_as_is')
                    self.assertTrue(any('does not state' in text for text in audit['violations']))

    def test_only_rounding_may_differ(self):
        for factor, genuine in ((1 + 1e-12, True), (1 + 1e-7, False)):
            for index in (0, 5):
                forged = plan(index)
                forged['result']['estimated_weight_kg'] *= factor
                self.assertIs(da.audit_diffuser_plan(forged)['ok'], genuine)

    def test_a_bool_is_no_number(self):
        forged = plan(0)
        self.assertEqual(forged['result']['sequence'][1], 1)
        forged['result']['sequence'][1] = True
        self.failed_check(forged, 'figures')
        forged = plan(0)
        self.assertEqual(forged['result']['well_depths_m'][0], 0)
        forged['result']['well_depths_m'][0] = False
        self.failed_check(forged, 'figures')

    def test_a_result_for_other_inputs(self):
        self.fails({'inputs': PAYLOADS[0][1], 'result': plan(5)['result']})
        self.fails({'inputs': PAYLOADS[5][1], 'result': plan(0)['result']})
        self.fails({'inputs': {}, 'result': plan(0)['result']})
        self.failed_check({'inputs': {**QRD, 'listener_distance_m': 9}, 'result': qrd()}, 'structure')

    def test_the_function_has_to_match(self):
        for index, wrong in ((0, 'design_skyline_diffuser'), (5, 'design_qrd_diffuser')):
            for odd in (wrong, 'audit_diffuser_plan', '', 1, True, [NAMES[PAYLOADS[index][0]]]):
                with self.subTest(index=index, odd=odd):
                    self.fails({**plan(index), 'function': odd})
            self.assertTrue(da.audit_diffuser_plan({**plan(index), 'function': None})['ok'])    # not given

    def test_the_kind_has_to_match(self):
        for index, wrong in ((0, 'skyline_diffuser'), (5, 'qrd_diffuser')):
            for odd in (wrong, 'audit', '', None, 1, ['qrd_diffuser']):
                forged = plan(index)
                forged['result']['kind'] = odd
                self.fails(forged)

    def test_unknown_fields(self):
        for value in (None, 1, False):
            for index in (0, 5):
                for part in ('result', 'inputs'):
                    forged = plan(index)
                    forged[part]['extra'] = value
                    self.failed_check(forged, 'structure')
                forged = plan(index)
                forged['result']['cut_list']['extra'] = value
                self.failed_check(forged, 'figures')

    def test_unknown_keys_in_the_payload(self):
        for extra in ({'extra': 1}, {'extra': None}, {'applied': 0}, {'applied': False}, {'applied': True}, {'': 1}):
            with self.subTest(extra=extra):
                self.failed_check({**plan(0), **extra}, 'structure')

    def test_applied_must_be_false_everywhere(self):
        for index in (0, 5):
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, 0, 0.0, 1, None, 'false', '', [], [False], {}):
                    for place in (lambda result: result, lambda result: result['inputs'],
                                  lambda result: result['cut_list'], lambda result: result['checks'][0]):
                        with self.subTest(index=index, flag=flag, value=value):
                            forged = plan(index)
                            place(forged['result'])[flag] = value
                            self.failed_check(forged, 'read_only')

    def test_applied_must_be_stated(self):
        for index in (0, 5):
            for flag in ('applied', 'live_sound_changed'):
                forged = plan(index)
                del forged['result'][flag]
                self.failed_check(forged, 'read_only')

    def test_strange_inputs(self):
        for index in (0, 5):
            for field in PAYLOADS[index][1]:
                for odd in (*NOT_NUMBERS, *JUNK):
                    with self.subTest(field=field, odd=str(odd)[:20]):
                        forged = plan(index)
                        forged['inputs'][field] = odd
                        self.fails(forged)

    def test_the_schema_version(self):
        for odd in (True, 2, 0, '1', None):
            forged = plan(0)
            forged['result']['schema_version'] = odd
            self.failed_check(forged, 'structure')

    def test_what_cannot_be_read_fails_and_never_raises(self):
        endless = {}
        endless['result'] = endless
        honest = plan(0)
        result = honest['result']
        for junk in (*JUNK, {}, endless, {'inputs': honest['inputs']}, {'result': result}, {**honest, 1: 2},
                     {**honest, 'result': [0] * 5000}, {**honest, 'inputs': [0] * 5000},
                     *({**honest, 'result': odd} for odd in JUNK), *({**honest, 'inputs': odd} for odd in JUNK)):
            with self.subTest(junk=str(junk)[:60]):
                audit = self.fails(junk)
                self.assertIsNone(audit['recomputed_verdict'])

    def test_payloads_over_one_mebibyte(self):
        honest = plan(0)
        large = ['\u20ac' * 8000] * 30          # over 1 MiB as JSON, but each text is short enough
        audit = self.fails({**honest, 'result': {**honest['result'], 'warnings': large}})
        self.assertIn(f'larger than {1024 * 1024} bytes', audit['violations'][0])
        self.assertEqual([item['status'] for item in audit['checks']], ['fail', 'skipped', 'skipped', 'skipped'])
        self.fails({**honest, 'inputs': {'material': large}})
        self.fails({**honest, 'result': {**honest['result'], 'safety_note': 'x' * (1024 * 1024 + 1)}})

    def test_an_unexpected_error_fails_closed(self):
        honest = plan(0)
        for name in ('_walk', '_differences', '_hidden_risks'):
            for error in (RuntimeError('boom'), RecursionError(), MemoryError()):
                with self.subTest(name=name), mock.patch.object(da, name, side_effect=error):
                    self.fails(honest)

    def test_junk_in_every_field_never_raises(self):
        for index in (1, 6):
            for field in plan(index)['result']:
                for odd in (*JUNK, *NOT_NUMBERS):
                    forged = plan(index)
                    old = forged['result'][field]
                    if odd == old and type(odd) is type(old) or odd == () and old == []:
                        continue        # no change; a tuple is a list in JSON
                    with self.subTest(index=index, field=field, odd=str(odd)[:20]):
                        forged['result'][field] = odd
                        self.fails(forged)

    def test_many_differences_are_summarised(self):
        forged = plan(0)
        forged['result']['sequence'] = [9] * 7
        audit = self.failed_check(forged, 'figures')
        self.assertIn('figures: 2 more differences.', audit['violations'])
        self.assertEqual(len(audit['violations']), 6)


class DocumentationTests(unittest.TestCase):
    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.exists() else ''

    def test_the_examples_print_what_the_page_shows(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), self.TEXT.count('```python'))
        self.assertGreaterEqual(len(examples), 5)
        for code, shown in examples:
            with self.subTest(code=code[:200]), contextlib.redirect_stdout(io.StringIO()) as printed:
                exec(compile(code, str(PAGE), 'exec'), {})
            self.assertEqual(printed.getvalue(), shown)

    def test_the_size_tables_agree_with_the_module(self):
        for order, frequency in ((7, 500), (7, 800), (7, 1000), *((order, 800) for order in (11, 13, 17, 19, 23))):
            report = qrd(order_n=order, design_frequency_hz=frequency)
            self.assertIn(f"| {order} | {frequency} | {report['max_well_depth_m']:.3f} | {report['panel_width_m']:.3f} | "
                          f"{report['min_listening_distance_m']:.2f} | {report['estimated_weight_kg']:.1f} |", self.TEXT)
        for order in BLOCKS_PRESENT:
            report = sky(order_n=order)
            self.assertIn(f"| {order} | {report['blocks_present']} | {report['max_block_height_m']:.3f} | "
                          f"{report['panel_width_m']:.2f} | {report['total_lumber_length_m']:.2f} | "
                          f"{report['estimated_weight_kg']:.1f} |", self.TEXT)

    def test_the_other_tables_agree_with_the_module(self):
        for order in SEQUENCES:
            self.assertIn(f"| {order} | {' '.join(map(str, qrd(order_n=order)['sequence']))} |", self.TEXT)
        matrix = '\n'.join(' '.join(map(str, row)) for row in sky()['residue_matrix'])
        self.assertIn(f'```text\n{matrix}\n```', self.TEXT)
        for material, density in da.MATERIAL_KG_M3.items():
            self.assertIn(f'| `{material}` | {density:g} |', self.TEXT)
        for severity, verdict in VERDICTS.items():
            self.assertIn(f"| `{verdict}` | `{severity}` | `{STATUS[severity]}` | "
                          f"`{'false' if severity == 'action_required' else 'true'}` |", self.TEXT)

    def test_every_name_is_described(self):
        names = {*QRD_FIELDS, *SKYLINE_FIELDS, *FLAGS, *VERDICTS, *VERDICTS.values(), *STATUS.values(), *DENSITIES,
                 *da.MATERIAL_KG_M3, *da.MOUNTINGS, *CHECKS, *da.AUDIT_CHECKS, 'skipped', 'function',
                 'invalid_argument', 'unknown_field', 'missing_field', 'conflicting_fields', 'too_large',
                 'DiffuserAdvisorError', 'error_payload(error)'}
        for index in range(len(PAYLOADS)):
            report = plan(index)
            for result in (report['result'], da.audit_diffuser_plan(report)):
                names |= {*result, result['kind'], *(item['name'] for item in result['checks']), *result['checks'][0]}
            names |= {key for path, _ in spots(report['result']['cut_list']) for key in path if isinstance(key, str)}
        self.assertIn('divider_fins', names)
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', self.TEXT)

    def test_every_public_function_is_described(self):
        tree = ast.parse(MODULE.read_text(encoding='utf-8'))
        public = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))
                  and not node.name.startswith('_')}
        functions = {'design_qrd_diffuser', 'design_skyline_diffuser', 'audit_diffuser_plan'}
        self.assertEqual(public, {*functions, 'error_payload', 'DiffuserAdvisorError'})
        for name in functions:
            self.assertIn(f'`{name}(payload)`', self.TEXT)

    def test_the_safety_rules_are_stated(self):
        rules = self.TEXT.split('## Safety rules')[1].split('\n## ')[0]
        for text in ('Weigh the finished panel', 'screw into the studs', 'lag bolts into the joists', 'safety cable',
                     'drywall anchors or glue alone overhead', 'hearing protection', 'dust mask'):
            self.assertIn(text, rules)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'diffuser_advisor.py'"), 1)
        self.assertEqual(text.count('diffuser_advisor.py'), 1)


if __name__ == '__main__':
    unittest.main()
