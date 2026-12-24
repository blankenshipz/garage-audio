"""The bass trap advisor: corner and tuned traps, physics, shop safety, validation, audit and its page.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/bass_trap_advisor.py.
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
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import bass_trap_advisor as bt

PAGE = ROOT / 'docs/bass-trap-advisor.md'
MODULE = ROOT / 'garage_audio/bass_trap_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400, -10 ** 400)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, -INF, True, False, (), set(), object(), b'bytes', {1: 2},
        {'a': NAN}, 10 ** 400, 1j, len, ValueError)

# Typed in here on their own.
RESISTIVITY = {'mineral_wool': 15000, 'rockwool_rockboard_60': 25000, 'oc703': 25000, 'oc705': 50000,
               'light_fiberglass': 8000, 'fiberglass_r19': 5000, 'polyester_fiber': 5000, 'open_cell_foam': 10000,
               'melamine_foam': 10000}
FOAMS = ('open_cell_foam', 'melamine_foam')
SHEDDING = ('mineral_wool', 'rockwool_rockboard_60', 'oc703', 'oc705', 'light_fiberglass', 'fiberglass_r19')
COMBUSTIBLE_FACINGS = ('fabric_untreated', 'plastic_film', 'kraft_paper', 'wood_slats')
FIRE, FIBER, MOISTURE = 'fire_rating_missing_or_unsafe', 'fiber_encapsulation_required', 'moisture_wicking_risk'
DENSE, STUDS = 'flow_resistivity_too_high_for_depth', 'stud_mounting_required'
FLAGS = {FIRE, FIBER, MOISTURE, DENSE, STUDS, 'flow_resistance_high', 'flow_resistance_low', 'low_corner_coverage',
         'target_modes_below_cutoff', 'cavity_not_sealed', 'cavity_seal_unknown', 'cavity_undamped',
         'cavity_too_deep_for_model', 'target_outside_bandwidth', 'target_outside_typical_range',
         'open_area_out_of_range', 'slat_span_too_long'}
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
STATUS = {'ok': 'pass', 'warn': 'warn', 'action_required': 'fail'}
RANK = ('pass', 'warn', 'fail')

SAFE = {'fire_rating_class_a': True, 'encapsulation': 'breathable_fabric', 'slab_clearance_mm': 20}
CHUNK = {'geometry': 'superchunk', 'leg_depth_m': 0.6, 'material': 'light_fiberglass', **SAFE}
PANEL = {'geometry': 'straddling_panel', 'face_width_m': 0.6, 'thickness_m': 0.05, 'material': 'oc703', **SAFE}
MEMBRANE = {'trap_type': 'membrane', 'm_surface_kg_m2': 5, 'd_cavity_m': 0.1, 'sealed': True,
            'cavity_fill': 'mineral_wool', **SAFE}
SLATS = {'trap_type': 'helmholtz_slat', 't_slat_m': 0.019, 'slot_width_m': 0.005, 'slat_width_m': 0.095,
         'd_cavity_m': 0.1, 'sealed': True, 'cavity_fill': 'mineral_wool', **SAFE}
BASES = (CHUNK, PANEL, MEMBRANE, SLATS)

# (lowest, highest) of every numeric field.
COMMON_LIMITS = {'speed_of_sound_m_s': (300, 380), 'temperature_c': (-20, 60), 'slab_clearance_mm': (0, 3000)}
CORNER_LIMITS = {'face_width_m': (0.1, 2.2), 'air_gap_m': (0, 0.5), 'flow_resistivity_pa_s_m2': (500, 200000),
                 'room_height_m': (1.5, 10), 'treated_height_m': (0.1, 10), 'dihedral_corners_treated': (0, 4),
                 'tri_corners_treated': (0, 8), **COMMON_LIMITS}
TUNED_LIMITS = {'d_cavity_m': (0.01, 1), 'target_mode_hz': (15, 400), 'panel_width_m': (0.1, 4),
                'panel_height_m': (0.1, 4), 'wall_load_limit_kg': (0.5, 100), **COMMON_LIMITS}
LIMITS = ((CHUNK, {**CORNER_LIMITS, 'leg_depth_m': (0.1, 1.5)}),
          (PANEL, {**CORNER_LIMITS, 'thickness_m': (0.01, 0.5)}),
          (MEMBRANE, {**TUNED_LIMITS, 'm_surface_kg_m2': (0.2, 60)}),
          (SLATS, {**TUNED_LIMITS, 't_slat_m': (0.002, 0.1), 'slot_width_m': (0.0005, 0.1), 'slat_width_m': (0.01, 0.5),
                   'slat_density_kg_m3': (100, 3000), 'slat_span_m': (0.1, 4)}))
COMMON_ENUMS = ('facing', 'encapsulation', 'frame_material')
COMMON_BOOLEANS = ('fire_rating_class_a', 'near_sparks_or_heaters', 'moisture_barrier', 'slab_damp')
INSTEAD = {'face_width_m': 'leg_depth_m', 'flow_resistivity_pa_s_m2': 'material'}   # only one of each may be given


def design(base, **changes):
    payload = {**base, **changes}
    return (bt.design_corner_bass_trap if 'geometry' in payload else bt.design_tuned_bass_trap)(payload)


def chunk(**changes):
    return design(CHUNK, **changes)


def panel(**changes):
    return design(PANEL, **changes)


def membrane(**changes):
    return design(MEMBRANE, **changes)


def slats(**changes):
    return design(SLATS, **changes)


def with_field(base, field, value):
    """The payload with a field, and without the one that it takes the place of."""
    payload = {**base, field: value}
    if INSTEAD.get(field) in payload:
        del payload[INSTEAD[field]]
    return payload


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def spots(value, path=()):
    """(path, value) of everything inside."""
    for key, item in value.items() if isinstance(value, dict) else enumerate(value):
        yield (*path, key), item
        if isinstance(item, (dict, list)):
            yield from spots(item, (*path, key))


def parent(root, path):
    for key in path[:-1]:
        root = root[key]
    return root


PAYLOADS = (
    CHUNK,                                                                                          # 0: suitable
    {**CHUNK, 'room_height_m': 2.7, 'treated_height_m': 2, 'dihedral_corners_treated': 2, 'tri_corners_treated': 1,
     'target_modes_hz': [28.6, 114.3], 'temperature_c': 5},                                         # 1: warns
    {**CHUNK, 'material': 'open_cell_foam', 'fire_rating_class_a': None, 'slab_damp': True,
     'slab_clearance_mm': 0},                                                                       # 2: refused
    {**CHUNK, 'material': 'oc705', 'encapsulation': 'none'},                                        # 3: refused
    {**PANEL, 'air_gap_m': 0.1},                                                                    # 4: suitable
    {'geometry': 'straddling_panel', 'face_width_m': 0.6, 'thickness_m': 0.1,
     'flow_resistivity_pa_s_m2': 9000},                                                             # 5: little is known
    {**MEMBRANE, 'target_mode_hz': 85.8},                                                           # 6: suitable
    {**MEMBRANE, 'sealed': False, 'panel_height_m': 4, 'mounting': 'adhesive'},                     # 7: refused
    {**SLATS, 'target_mode_hz': 300, 'slat_span_m': 1.2, 'cavity_fill': None},                      # 8: warns
    {'trap_type': 'helmholtz_slat', 't_slat_m': 0.01, 'slot_width_m': 0.05, 'slat_width_m': 0.05,
     'd_cavity_m': 0.5},                                                                            # 9: little is known
)


class Base(unittest.TestCase):
    def refuses(self, payload, code='invalid_argument', mentions=''):
        function = bt.design_corner_bass_trap if isinstance(payload, dict) and 'geometry' in payload else (
            bt.design_tuned_bass_trap)
        with self.assertRaises(bt.BassTrapAdvisorError) as caught:
            function(payload)
        self.assertEqual(caught.exception.code, code)
        self.assertIn(mentions, caught.exception.message)

    def flagged(self, report, flag, status, name):
        """The flag is set, and its check has this status."""
        self.assertIn(flag, report['flags'])
        self.assertEqual(check(report, name)['status'], status)
        if status == 'fail':
            self.assertIs(report['ok'], False)
            self.assertEqual(report['verdict'], 'do_not_use_as_is')

    def clear(self, report, flag, name, status='pass'):
        self.assertNotIn(flag, report['flags'])
        self.assertEqual(check(report, name)['status'], status)


class ReportTests(Base):
    def test_no_result_ever_says_that_something_was_applied(self):
        for index, payload in enumerate(PAYLOADS):
            result = design(payload)
            for report in (result, bt.audit_bass_trap_plan(payload, result), bt.audit_bass_trap_plan(None, None)):
                with self.subTest(index=index, kind=report['kind']):
                    self.assertIs(report['applied'], False)
                    self.assertIs(report['live_sound_changed'], False)

    def test_the_verdict_follows_from_the_checks(self):
        for index, payload in enumerate(PAYLOADS):
            with self.subTest(index=index):
                report = design(payload)
                worst = max((item['status'] for item in report['checks'] if item['status'] != 'skipped'), key=RANK.index)
                self.assertEqual(report['status'], worst)
                self.assertEqual(STATUS[report['severity']], worst)
                self.assertEqual(VERDICTS[report['severity']], report['verdict'])
                self.assertIs(report['ok'], worst != 'fail')
                self.assertEqual(bool(report['violations']), worst == 'fail')

    def test_the_examples_have_the_expected_severity(self):
        self.assertEqual([design(payload)['severity'] for payload in PAYLOADS],
                         ['ok', 'warn', 'action_required', 'action_required', 'ok', 'warn', 'ok', 'action_required',
                          'warn', 'warn'])

    def test_every_flag_can_occur_and_is_known(self):
        seen = set()
        for payload in (*PAYLOADS, {**PANEL, 'thickness_m': 0.01}, {**PANEL, 'thickness_m': 0.11},
                        {**CHUNK, 'dihedral_corners_treated': 0}):
            flags = design(payload)['flags']
            self.assertEqual(len(flags), len(set(flags)))
            seen |= set(flags)
        self.assertEqual(seen, FLAGS)

    def test_a_design_is_deterministic_plain_json_and_leaves_its_payload_alone(self):
        for index, payload in enumerate(PAYLOADS):
            with self.subTest(index=index):
                given = copy.deepcopy(payload)
                report = design(given)
                self.assertEqual(given, payload)
                self.assertEqual(report, design(payload))
                self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_the_inputs_of_a_result_give_the_same_result(self):
        for index, payload in enumerate(PAYLOADS):
            with self.subTest(index=index):
                report = design(payload)
                self.assertEqual(design(report['inputs']), report)

    def test_the_module_is_pure(self):
        found = set()
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module)
            elif isinstance(node, ast.Name):
                self.assertNotIn(node.id, ('open', 'exec', 'eval', 'compile', '__import__', 'print', 'input'))
        self.assertEqual(found, {'json', 'math'})   # so no os, socket, subprocess or pathlib

    def test_the_error_payload(self):
        error = bt.BassTrapAdvisorError('text', 'code')
        self.assertIsInstance(error, ValueError)
        self.assertEqual(bt.error_payload(error), {'code': 'code', 'message': 'text'})
        self.assertEqual(bt.BassTrapAdvisorError('text').code, 'invalid_argument')


class CornerGeometryTests(Base):
    def test_a_superchunk_by_hand(self):
        report = chunk()
        self.assertEqual(report['kind'], 'corner_bass_trap')
        self.assertEqual(report['face_width_m'], 0.848528)
        self.assertEqual(report['triangle'], {'max_depth_m': 0.6, 'average_depth_m': 0.3,
                                              'depth_square_to_face_m': 0.424264})
        self.assertEqual(report['triangle_filled_with'], 'porous')
        self.assertEqual(report['porous_depth_m'], 0.3)
        self.assertEqual(report['effective_depth_m'], 0.848528)
        self.assertAlmostEqual(report['cutoff_hz'], 101.0573, places=3)
        self.assertAlmostEqual(report['quarter_wave_hz'], 202.1147, places=3)

    def test_face_width_and_leg_depth_give_the_same_superchunk(self):
        for leg in (0.1, 0.35, 0.6, 1.2):
            by_leg = chunk(leg_depth_m=leg)
            by_face = chunk(leg_depth_m=None, face_width_m=leg * math.sqrt(2))
            by_leg.pop('inputs'), by_face.pop('inputs')
            with self.subTest(leg=leg):
                self.assertEqual(by_leg, by_face)

    def test_a_straddling_panel_by_hand(self):
        report = panel()
        self.assertEqual(report['triangle_filled_with'], 'air')
        self.assertEqual(report['porous_depth_m'], 0.05)
        self.assertEqual(report['layer_depth_m'], 0.35)
        self.assertEqual(report['effective_depth_m'], 0.7)
        self.assertEqual(report['quarter_wave_hz'], 245)
        self.assertEqual(report['cutoff_hz'], 122.5)
        self.assertAlmostEqual(report['normalized_flow_resistance'], 25000 * 0.05 / 413, places=6)

    def test_the_air_gap_adds_to_the_depth_but_not_to_the_resistance(self):
        for make in (chunk, panel):
            near, far = make(), make(air_gap_m=0.1)
            self.assertAlmostEqual(far['layer_depth_m'], near['layer_depth_m'] + 0.1, places=6)
            self.assertAlmostEqual(far['effective_depth_m'], near['effective_depth_m'] + 0.2, places=6)
            self.assertEqual(far['normalized_flow_resistance'], near['normalized_flow_resistance'])
            self.assertLess(far['cutoff_hz'], near['cutoff_hz'])

    def test_the_cutoff_is_an_octave_below_the_quarter_wave(self):
        for make in (chunk, panel):
            report = make(air_gap_m=0.07)
            self.assertAlmostEqual(report['quarter_wave_hz'], 2 * report['uncorrected_cutoff_hz'], places=5)
            self.assertAlmostEqual(report['uncorrected_cutoff_hz'], 343 / (4 * report['effective_depth_m']), places=3)

    def test_deeper_traps_reach_lower(self):
        for make, field, sizes in ((chunk, 'leg_depth_m', (0.2, 0.4, 0.6, 0.8)),
                                   (panel, 'face_width_m', (0.3, 0.6, 1.2, 2.2)),
                                   (panel, 'thickness_m', (0.02, 0.05, 0.08, 0.1))):
            cutoffs = [make(**{field: size})['cutoff_hz'] for size in sizes]
            with self.subTest(field=field):
                self.assertEqual(cutoffs, sorted(set(cutoffs), reverse=True))

    def test_the_speed_of_sound(self):
        self.assertEqual(chunk()['speed_of_sound_m_s'], 343)
        self.assertEqual(chunk(temperature_c=0)['speed_of_sound_m_s'], 331.3)
        self.assertAlmostEqual(chunk(temperature_c=20)['speed_of_sound_m_s'], 343.2, places=1)
        self.assertAlmostEqual(chunk(speed_of_sound_m_s=350)['cutoff_hz'], chunk()['cutoff_hz'] * 350 / 343, places=5)


class FlowTests(Base):
    def test_the_material_table(self):
        self.assertEqual(bt.MATERIAL_FLOW_RESISTIVITY, RESISTIVITY)
        for material, value in RESISTIVITY.items():
            self.assertEqual(panel(material=material)['flow_resistivity_pa_s_m2'], value)

    def test_light_fiberglass_has_the_lower_resistivity(self):
        for dense in ('mineral_wool', 'oc703', 'oc705'):
            self.assertLess(RESISTIVITY['light_fiberglass'], RESISTIVITY[dense])
            self.assertLess(chunk()['normalized_flow_resistance'], chunk(material=dense)['normalized_flow_resistance'])

    def test_a_denser_material_has_more_resistance(self):
        values = [panel(material=None, flow_resistivity_pa_s_m2=sigma)['normalized_flow_resistance']
                  for sigma in (500, 5000, 20000, 200000)]
        self.assertEqual(values, sorted(set(values)))

    def test_a_stated_resistivity_counts_like_a_material(self):
        self.assertEqual(panel(material=None, flow_resistivity_pa_s_m2=25000)['cutoff_hz'], panel()['cutoff_hz'])

    def test_a_dense_deep_superchunk_is_flagged(self):
        report = chunk(material='oc705')
        self.flagged(report, DENSE, 'warn', 'flow_resistance')
        self.assertIs(report['ok'], True)
        self.assertEqual(report['cutoff_correction'], 2)
        self.assertAlmostEqual(report['cutoff_hz'], 2 * report['uncorrected_cutoff_hz'], places=5)
        self.assertTrue(any('lighter material' in text for text in report['recommendations']))

    def test_the_correction_between_its_limits(self):
        report = chunk(material='oc703')
        self.assertAlmostEqual(report['cutoff_correction'], math.sqrt(25000 * 0.3 / 413 / 8), places=5)
        self.assertEqual(chunk()['cutoff_correction'], 1)

    def test_the_levels_of_flow_resistance(self):
        for wanted, flag in ((0.9, 'flow_resistance_low'), (1.1, None), (3.9, None), (5.9, None),
                             (6.1, 'flow_resistance_high'), (7.9, 'flow_resistance_high'), (8.1, DENSE)):
            report = panel(thickness_m=0.1, material=None, flow_resistivity_pa_s_m2=wanted * 4130)
            with self.subTest(wanted=wanted):
                self.assertAlmostEqual(report['normalized_flow_resistance'], wanted, places=5)
                self.assertEqual({item for item in report['flags'] if item.startswith('flow')}, {flag} - {None})

    def test_the_absorption_by_hand(self):
        # R is about 3, so the match is 1; at the cutoff itself 1.2 / 1.5 is left.
        report = panel(target_modes_hz=[122.5, 245])
        self.assertEqual([mode['absorption'] for mode in report['target_modes']], [0.8, 1.067])
        self.assertIs(report['absorption_is_estimate'], True)

    def test_the_absorption_never_falls_with_frequency_and_is_bounded(self):
        for material in RESISTIVITY:
            for make in (chunk, panel):
                values = list(make(material=material)['absorption_by_band'].values())
                modes = [mode['absorption'] for mode in make(
                    material=material, target_modes_hz=[15, 30, 60, 120, 240, 400])['target_modes']]
                for row in (values, modes):
                    with self.subTest(material=material, row=row):
                        self.assertEqual(row, sorted(row))
                        self.assertTrue(all(0 <= value <= 1.2 for value in row))

    def test_the_bands(self):
        self.assertEqual(list(chunk()['absorption_by_band']), ['63', '80', '100', '125', '160', '200', '250'])

    def test_a_bad_match_absorbs_less(self):
        self.assertLess(chunk(material='oc705')['absorption_by_band']['125'], chunk()['absorption_by_band']['125'])
        self.assertLess(panel(material=None, flow_resistivity_pa_s_m2=500)['absorption_by_band']['250'],
                        panel()['absorption_by_band']['250'])


class CoverageAndModeTests(Base):
    def test_the_fractions(self):
        coverage = chunk(room_height_m=2.4, treated_height_m=1.2, dihedral_corners_treated=2,
                         tri_corners_treated=4)['coverage']
        self.assertEqual(coverage['dihedral_corner_fraction'], 0.5)
        self.assertEqual(coverage['tri_corner_fraction'], 0.5)
        self.assertEqual(coverage['corner_length_fraction'], 0.25)
        self.assertEqual(coverage['treated_corner_length_m'], 2.4)
        self.assertAlmostEqual(coverage['treated_face_area_m2'], 2.4 * 0.6 * math.sqrt(2), places=5)

    def test_the_treated_height_defaults_to_the_room(self):
        coverage = chunk(room_height_m=3, dihedral_corners_treated=4)['coverage']
        self.assertEqual((coverage['treated_height_m'], coverage['corner_length_fraction']), (3, 1))

    def test_low_coverage(self):
        for changes, low in (({'dihedral_corners_treated': 0}, True), ({'dihedral_corners_treated': 1}, False),
                             ({'tri_corners_treated': 1}, True), ({'tri_corners_treated': 2}, False),
                             ({'dihedral_corners_treated': 1, 'room_height_m': 3, 'treated_height_m': 1}, True)):
            report = chunk(**changes)
            with self.subTest(changes=changes):
                self.assertEqual('low_corner_coverage' in report['flags'], low)
                self.assertEqual(check(report, 'coverage')['status'], 'warn' if low else 'pass')

    def test_unknown_coverage_is_skipped_not_passed(self):
        report = chunk()
        self.clear(report, 'low_corner_coverage', 'coverage', 'skipped')
        self.assertIsNone(report['coverage']['dihedral_corner_fraction'])

    def test_a_treated_height_above_the_room_is_refused(self):
        self.refuses({**CHUNK, 'room_height_m': 2.4, 'treated_height_m': 2.5}, mentions='treated_height_m')
        chunk(room_height_m=2.4, treated_height_m=2.4)

    def test_target_modes(self):
        report = chunk(target_modes_hz=[57.2, 114.3])
        self.flagged(report, 'target_modes_below_cutoff', 'warn', 'target_modes')
        self.assertEqual([mode['reached'] for mode in report['target_modes']], [False, True])
        self.clear(chunk(target_modes_hz=[114.3]), 'target_modes_below_cutoff', 'target_modes')
        self.clear(chunk(), 'target_modes_below_cutoff', 'target_modes', 'skipped')

    def test_the_list_of_modes_is_checked(self):
        for modes in ([], [50] * 33, 50, '50', {'50': 50}, True):
            with self.subTest(modes=str(modes)[:20]):
                self.refuses({**CHUNK, 'target_modes_hz': modes}, mentions='target_modes_hz')
        self.assertEqual(len(chunk(target_modes_hz=[50] * 32)['target_modes']), 32)
        self.assertEqual(chunk(target_modes_hz=(50, 60)), chunk(target_modes_hz=[50, 60]))

    def test_every_mode_is_checked(self):
        for mode in (*NOT_NUMBERS, None, 14.9, 400.1):
            with self.subTest(mode=str(mode)[:20]), self.assertRaises(bt.BassTrapAdvisorError):
                chunk(target_modes_hz=[60, mode])


class MembraneTests(Base):
    def test_the_resonance_by_hand(self):
        report = membrane()
        self.assertEqual(report['kind'], 'tuned_bass_trap')
        self.assertAlmostEqual(report['resonance_hz'], 84.852814, places=6)
        self.assertEqual(membrane(m_surface_kg_m2=10, d_cavity_m=0.1)['resonance_hz'], 60)

    def test_the_formula(self):
        for mass in (0.2, 3.6, 7.2, 60):
            for depth in (0.01, 0.15, 1):
                with self.subTest(mass=mass, depth=depth):
                    self.assertAlmostEqual(membrane(m_surface_kg_m2=mass, d_cavity_m=depth)['resonance_hz'],
                                           60 / math.sqrt(mass * depth), places=5)

    def test_more_mass_or_depth_lowers_the_resonance(self):
        for field, values in (('m_surface_kg_m2', (2, 4, 8)), ('d_cavity_m', (0.05, 0.1, 0.2))):
            found = [membrane(**{field: value})['resonance_hz'] for value in values]
            self.assertEqual(found, sorted(set(found), reverse=True))
            self.assertAlmostEqual(found[0], 2 * found[2], places=5)

    def test_the_speed_of_sound_does_not_matter(self):
        self.assertEqual(membrane(temperature_c=-10)['resonance_hz'], membrane()['resonance_hz'])

    def test_the_weight(self):
        report = membrane(panel_width_m=1.2, panel_height_m=2)
        self.assertEqual((report['front_area_m2'], report['front_weight_kg']), (2.4, 12))
        self.assertEqual(membrane()['front_weight_kg'], 3.6)

    def test_the_result_has_no_slat_figures(self):
        self.assertFalse({'open_area_ratio', 'end_correction_m', 'effective_slot_depth_m'} & set(membrane()))


class SlatTests(Base):
    def test_a_trap_by_hand(self):
        report = slats()
        self.assertEqual(report['open_area_ratio'], 0.05)
        self.assertAlmostEqual(report['end_correction_m'], 0.0081016, places=6)
        self.assertAlmostEqual(report['effective_slot_depth_m'], 0.0271016, places=6)
        self.assertAlmostEqual(report['resonance_hz'], 234.48, places=1)

    def test_the_formula_and_the_end_correction(self):
        for thickness in (0.01, 0.03):
            for slot in (0.002, 0.01, 0.1):
                for cavity in (0.05, 0.2):
                    report = slats(t_slat_m=thickness, slot_width_m=slot, d_cavity_m=cavity)
                    area = slot / (slot + 0.095)
                    delta = -2 * slot / math.pi * math.log(math.sin(math.pi * area / 2))
                    with self.subTest(thickness=thickness, slot=slot, cavity=cavity):
                        self.assertGreater(delta, 0)
                        self.assertAlmostEqual(report['end_correction_m'], delta, places=8)
                        self.assertAlmostEqual(report['resonance_hz'], 343 / math.tau * math.sqrt(
                            area / (cavity * (thickness + delta))), places=4)

    def test_more_open_area_raises_the_resonance(self):
        for field, values in (('slot_width_m', (0.002, 0.005, 0.01, 0.03)), ('slat_width_m', (0.3, 0.15, 0.08, 0.04))):
            reports = [slats(**{field: value}) for value in values]
            for name in ('open_area_ratio', 'resonance_hz'):
                found = [report[name] for report in reports]
                with self.subTest(field=field, name=name):
                    self.assertEqual(found, sorted(set(found)))

    def test_thicker_slats_and_a_deeper_cavity_lower_the_resonance(self):
        for field, values in (('t_slat_m', (0.01, 0.02, 0.04)), ('d_cavity_m', (0.05, 0.1, 0.2))):
            found = [slats(**{field: value})['resonance_hz'] for value in values]
            self.assertEqual(found, sorted(set(found), reverse=True))

    def test_warm_air_raises_the_resonance(self):
        self.assertLess(slats(temperature_c=0)['resonance_hz'], slats(temperature_c=30)['resonance_hz'])

    def test_the_weight_leaves_out_the_slots(self):
        self.assertAlmostEqual(slats()['surface_density_kg_m2'], 0.95 * 0.019 * 500, places=6)
        self.assertAlmostEqual(slats(slat_density_kg_m3=1000)['front_weight_kg'], 2 * slats()['front_weight_kg'],
                               places=5)

    def test_the_bounds_of_the_open_area(self):
        for slot, slat, outside in ((0.0005, 0.2, True), (0.001, 0.15, False), (0.03, 0.08, False), (0.05, 0.05, True)):
            report = slats(slot_width_m=slot, slat_width_m=slat)
            with self.subTest(slot=slot, slat=slat):
                self.assertEqual('open_area_out_of_range' in report['flags'], outside)
                self.assertEqual(check(report, 'open_area')['status'], 'warn' if outside else 'pass')

    def test_the_span_of_the_slats(self):
        self.clear(slats(), 'slat_span_too_long', 'slat_span', 'skipped')
        self.clear(slats(slat_span_m=0.9), 'slat_span_too_long', 'slat_span')
        self.flagged(slats(slat_span_m=1), 'slat_span_too_long', 'warn', 'slat_span')


class ResonatorTests(Base):
    def test_q_and_bandwidth(self):
        for make, filled, empty in ((membrane, 4, 12), (slats, 3, 15)):
            for fill, quality in (('mineral_wool', filled), ('none', empty), (None, empty)):
                report = make(cavity_fill=fill)
                f0 = report['resonance_hz']
                with self.subTest(trap=report['trap_type'], fill=fill):
                    self.assertEqual(report['q_estimate'], quality)
                    self.assertAlmostEqual(report['bandwidth_hz'], f0 / quality, places=5)
                    self.assertAlmostEqual(report['band_high_hz'] - report['band_low_hz'], f0 / quality, places=5)
                    self.assertAlmostEqual(math.sqrt(report['band_high_hz'] * report['band_low_hz']), f0, places=4)

    def test_an_unsealed_cavity_is_refused(self):
        for make in (membrane, slats):
            report = make(sealed=False)
            self.flagged(report, 'cavity_not_sealed', 'fail', 'airtight_seal')
            self.assertIs(report['resonance_usable'], False)

    def test_an_unknown_seal_is_a_warning(self):
        report = membrane(sealed=None)
        self.flagged(report, 'cavity_seal_unknown', 'warn', 'airtight_seal')
        self.assertIs(report['ok'], True)
        self.clear(membrane(), 'cavity_seal_unknown', 'airtight_seal')

    def test_an_empty_cavity_is_a_warning(self):
        for fill in (None, 'none'):
            self.flagged(membrane(cavity_fill=fill), 'cavity_undamped', 'warn', 'cavity_damping')
        self.clear(membrane(), 'cavity_undamped', 'cavity_damping')

    def test_a_cavity_that_is_too_deep(self):
        self.flagged(membrane(d_cavity_m=1, m_surface_kg_m2=0.2), 'cavity_too_deep_for_model', 'warn', 'cavity_depth')
        self.clear(membrane(), 'cavity_too_deep_for_model', 'cavity_depth')

    def test_the_target(self):
        report = membrane(target_mode_hz=85.8)
        self.clear(report, 'target_outside_bandwidth', 'target_mode')
        self.assertIs(report['targeting']['within_bandwidth'], True)
        self.assertAlmostEqual(report['targeting']['detuning_percent'], 100 * (84.852814 / 85.8 - 1), places=3)
        report = membrane(target_mode_hz=57.2)
        self.flagged(report, 'target_outside_bandwidth', 'warn', 'target_mode')
        self.assertIs(report['targeting']['within_bandwidth'], False)
        self.assertIsNone(membrane()['targeting'])
        self.assertIsNone(membrane()['cavity_depth_for_target_m'])

    def test_the_suggested_cavity_hits_the_target(self):
        for make, target in ((membrane, 57.2), (slats, 114.3)):
            depth = make(target_mode_hz=target)['cavity_depth_for_target_m']
            report = make(target_mode_hz=target, d_cavity_m=depth)
            self.assertAlmostEqual(report['resonance_hz'], target, places=2)
            self.assertNotIn('target_outside_bandwidth', report['flags'])

    def test_an_unusual_target(self):
        for target, unusual in ((34.9, True), (35, False), (160, False), (160.1, True)):
            with self.subTest(target=target):
                self.assertEqual('target_outside_typical_range' in membrane(target_mode_hz=target)['flags'], unusual)


class FireTests(Base):
    def test_foam_without_a_rating_is_always_refused(self):
        for foam in FOAMS:
            for rated in (None, False):
                for near in (None, False, True):
                    for report in (chunk(material=foam, fire_rating_class_a=rated, near_sparks_or_heaters=near),
                                   membrane(cavity_fill=foam, fire_rating_class_a=rated, near_sparks_or_heaters=near)):
                        with self.subTest(foam=foam, rated=rated, near=near, kind=report['kind']):
                            self.flagged(report, FIRE, 'fail', 'fire_rating')

    def test_rated_foam_passes(self):
        self.clear(chunk(material='melamine_foam'), FIRE, 'fire_rating')

    def test_a_combustible_facing(self):
        for facing in COMBUSTIBLE_FACINGS:
            with self.subTest(facing=facing):
                self.flagged(chunk(facing=facing, fire_rating_class_a=None), FIRE, 'warn', 'fire_rating')
                self.flagged(chunk(facing=facing, fire_rating_class_a=None, near_sparks_or_heaters=True), FIRE, 'fail',
                             'fire_rating')

    def test_untreated_fabric_contradicts_a_rating(self):
        self.flagged(chunk(facing='fabric_untreated'), FIRE, 'warn', 'fire_rating')
        self.flagged(chunk(facing='fabric_untreated', near_sparks_or_heaters=True), FIRE, 'fail', 'fire_rating')

    def test_combustible_fibers(self):
        self.flagged(chunk(material='polyester_fiber', fire_rating_class_a=None), FIRE, 'warn', 'fire_rating')
        self.flagged(chunk(material='polyester_fiber', fire_rating_class_a=None, near_sparks_or_heaters=True), FIRE,
                     'fail', 'fire_rating')

    def test_bare_insulation_near_sparks(self):
        for facing in (None, 'none'):
            self.flagged(chunk(facing=facing, fire_rating_class_a=None, near_sparks_or_heaters=True), FIRE, 'warn',
                         'fire_rating')

    def test_a_part_that_is_stated_to_be_unrated(self):
        self.flagged(chunk(facing='fabric_class_a', fire_rating_class_a=False), FIRE, 'warn', 'fire_rating')
        self.flagged(chunk(facing='fabric_class_a', fire_rating_class_a=False, near_sparks_or_heaters=True), FIRE,
                     'fail', 'fire_rating')

    def test_an_unrated_front_or_material(self):
        for make, changes in ((membrane, {}), (slats, {}), (panel, {'material': None, 'flow_resistivity_pa_s_m2': 9000})):
            self.flagged(make(fire_rating_class_a=None, **changes), FIRE, 'warn', 'fire_rating')
            self.flagged(make(fire_rating_class_a=None, near_sparks_or_heaters=True, **changes), FIRE, 'fail',
                         'fire_rating')

    def test_class_a_fabric_over_mineral_wool_passes(self):
        self.clear(chunk(material='mineral_wool', facing='fabric_class_a', near_sparks_or_heaters=True), FIRE,
                   'fire_rating')

    def test_nothing_known_is_skipped_not_passed(self):
        self.clear(chunk(fire_rating_class_a=None), FIRE, 'fire_rating', 'skipped')


class FiberAndMoistureTests(Base):
    def test_bare_fibers_are_refused(self):
        for material in SHEDDING:
            with self.subTest(material=material):
                self.flagged(chunk(material=material, encapsulation='none'), FIBER, 'fail', 'fiber_encapsulation')
                self.flagged(slats(cavity_fill=material, encapsulation='none'), FIBER, 'fail', 'fiber_encapsulation')

    def test_an_encapsulation_that_is_not_stated_is_a_warning(self):
        self.flagged(chunk(encapsulation=None), FIBER, 'warn', 'fiber_encapsulation')

    def test_a_facing_is_no_encapsulation(self):
        self.flagged(chunk(encapsulation='none', facing='fabric_class_a'), FIBER, 'fail', 'fiber_encapsulation')

    def test_encapsulated_fibers_pass(self):
        for how in ('breathable_fabric', 'thin_membrane'):
            self.clear(chunk(encapsulation=how), FIBER, 'fiber_encapsulation')

    def test_materials_that_do_not_shed(self):
        for material in set(RESISTIVITY) - set(SHEDDING):
            self.clear(chunk(material=material, encapsulation='none'), FIBER, 'fiber_encapsulation')

    def test_an_unnamed_material_is_a_warning(self):
        for how in (None, 'none'):
            self.flagged(panel(material=None, flow_resistivity_pa_s_m2=9000, encapsulation=how), FIBER, 'warn',
                         'fiber_encapsulation')

    def test_only_a_sealed_membrane_box_encloses_its_fill(self):
        self.clear(membrane(encapsulation=None), FIBER, 'fiber_encapsulation')
        self.flagged(membrane(encapsulation='none', sealed=False), FIBER, 'fail', 'fiber_encapsulation')
        self.flagged(slats(encapsulation='none'), FIBER, 'fail', 'fiber_encapsulation')

    def test_a_damp_slab_without_clearance_is_refused(self):
        for clearance in (0, 11.9):
            report = chunk(slab_clearance_mm=clearance, slab_damp=True)
            self.flagged(report, MOISTURE, 'fail', 'moisture')
            self.assertIn('mold', check(report, 'moisture')['message'])

    def test_untreated_wood_can_rot(self):
        report = chunk(slab_clearance_mm=0, slab_damp=True, frame_material='untreated_wood')
        self.flagged(report, MOISTURE, 'fail', 'moisture')
        self.assertIn('untreated wood can rot', check(report, 'moisture')['message'])

    def test_other_contact_with_the_slab_is_a_warning(self):
        for changes in ({'slab_clearance_mm': 0}, {'slab_clearance_mm': 0, 'slab_damp': False},
                        {'slab_clearance_mm': None, 'slab_damp': True}):
            with self.subTest(changes=changes):
                self.flagged(membrane(**changes), MOISTURE, 'warn', 'moisture')

    def test_clearance_or_a_barrier_is_enough(self):
        self.clear(chunk(slab_clearance_mm=12, slab_damp=True), MOISTURE, 'moisture')
        self.clear(chunk(slab_clearance_mm=0, slab_damp=True, moisture_barrier=True), MOISTURE, 'moisture')

    def test_an_unknown_clearance_is_skipped_not_passed(self):
        self.clear(chunk(slab_clearance_mm=None), MOISTURE, 'moisture', 'skipped')


class MountingTests(Base):
    HEAVY = {'panel_width_m': 1.2, 'panel_height_m': 2}     # 12 kg

    def test_a_heavy_panel_needs_studs(self):
        for mounting in ('drywall_anchors', 'adhesive'):
            self.flagged(membrane(**self.HEAVY, mounting=mounting), STUDS, 'fail', 'mounting')
        self.flagged(membrane(**self.HEAVY), STUDS, 'warn', 'mounting')

    def test_studs_and_the_floor_carry_it(self):
        self.clear(membrane(**self.HEAVY, mounting='studs'), STUDS, 'mounting')
        report = membrane(**self.HEAVY, mounting='freestanding')
        self.clear(report, STUDS, 'mounting')
        self.assertTrue(any('tipping' in text for text in report['recommendations']))

    def test_the_limit(self):
        self.clear(membrane(**self.HEAVY, mounting='adhesive', wall_load_limit_kg=12), STUDS, 'mounting')
        self.flagged(membrane(**self.HEAVY, mounting='adhesive', wall_load_limit_kg=11.9), STUDS, 'fail', 'mounting')
        self.clear(membrane(mounting='adhesive'), STUDS, 'mounting')


class ValidationTests(Base):
    def test_every_number_has_its_limits(self):
        for base, limits in LIMITS:
            for field, (low, high) in limits.items():
                whole = field.endswith('corners_treated')
                step = 1 if whole else 1e-6
                with self.subTest(trap=base.get('geometry') or base['trap_type'], field=field):
                    for value in (low, high):
                        self.assertEqual(design(with_field(base, field, value))['inputs'][field], value)
                    for value in (low - step, high + step):
                        self.refuses(with_field(base, field, value), mentions=f'payload.{field}')

    def test_booleans_are_not_numbers(self):
        for base, limits in LIMITS:
            for field in limits:
                for value in (True, False):
                    with self.subTest(trap=base.get('geometry') or base['trap_type'], field=field, value=value):
                        self.refuses(with_field(base, field, value), mentions=f'payload.{field}')
        for value in (True, False):
            self.refuses({**CHUNK, 'target_modes_hz': [value]}, mentions='target_modes_hz[0]')

    def test_other_things_are_not_numbers_either(self):
        for base, limits in LIMITS:
            for field in limits:
                for value in NOT_NUMBERS:
                    with self.subTest(field=field, value=str(value)[:20]):
                        self.refuses(with_field(base, field, value),
                                     'too_large' if type(value) is int else 'invalid_argument', field)

    def test_corner_counts_are_whole(self):
        for field in ('dihedral_corners_treated', 'tri_corners_treated'):
            for value in (2.0, 1.5):
                self.refuses({**CHUNK, field: value}, mentions='whole number')

    def test_bad_names_of_a_choice(self):
        for base in BASES:
            own = ('geometry', 'material') if 'geometry' in base else ('trap_type', 'mounting', 'cavity_fill')
            for field in (*own, *COMMON_ENUMS):
                for value in ('unknown', '', 'NONE', 1, True, [], ['none'], {}):
                    with self.subTest(field=field, value=value):
                        self.refuses({**base, field: value}, mentions=f'payload.{field}: must be one of')

    def test_true_and_false_only(self):
        for base in BASES:
            for field in (*COMMON_BOOLEANS, *(('sealed',) if 'trap_type' in base else ())):
                for value in (0, 1, 1.0, 'true', []):
                    with self.subTest(field=field, value=value):
                        self.refuses({**base, field: value}, mentions=f'payload.{field}: must be true or false')

    def test_required_fields(self):
        for base, fields in ((CHUNK, ('leg_depth_m', 'material')), (PANEL, ('face_width_m', 'thickness_m', 'material')),
                             (MEMBRANE, ('trap_type', 'm_surface_kg_m2', 'd_cavity_m')),
                             (SLATS, ('t_slat_m', 'slot_width_m', 'slat_width_m', 'd_cavity_m'))):
            for field in fields:
                with self.subTest(field=field):
                    self.refuses({key: item for key, item in base.items() if key != field}, 'missing_field', field)
                    self.refuses({**base, field: None}, 'missing_field', field)
        for function in (bt.design_corner_bass_trap, bt.design_tuned_bass_trap):
            with self.assertRaises(bt.BassTrapAdvisorError) as caught:
                function({})
            self.assertEqual(caught.exception.code, 'missing_field')

    def test_conflicting_fields(self):
        for payload in ({**CHUNK, 'face_width_m': 0.8}, {**CHUNK, 'flow_resistivity_pa_s_m2': 9000},
                        *({**base, 'speed_of_sound_m_s': 343, 'temperature_c': 20} for base in BASES)):
            self.refuses(payload, 'conflicting_fields', 'only one of')

    def test_unknown_fields(self):
        for base, fields in ((CHUNK, ('leg_depth', 'thickness_m', 'trap_type', 'applied')), (PANEL, ('leg_depth_m',)),
                             (MEMBRANE, ('t_slat_m', 'material')), (SLATS, ('m_surface_kg_m2', 'facings'))):
            for field in fields:
                for value in (1, None):
                    with self.subTest(field=field, value=value):
                        self.refuses({**base, field: value}, 'unknown_field', f'payload.{field}')

    def test_none_counts_as_not_given(self):
        for base in BASES:
            self.assertEqual(design(base, temperature_c=None, facing=None, slab_damp=None), design(base))

    def test_a_payload_that_is_no_object(self):
        for function in (bt.design_corner_bass_trap, bt.design_tuned_bass_trap):
            for junk in JUNK:
                with self.subTest(junk=str(junk)[:20]), self.assertRaises(bt.BassTrapAdvisorError):
                    function(junk)

    def test_cycles_and_deep_nesting(self):
        endless, deep = [], 50.0
        endless.append(endless)
        for _ in range(5000):
            deep = [deep]
        own = dict(CHUNK)
        own['target_modes_hz'] = own
        for payload in ({**CHUNK, 'target_modes_hz': endless}, {**CHUNK, 'target_modes_hz': deep}, own):
            self.refuses(payload, 'too_large')

    def test_too_much(self):
        self.refuses({**CHUNK, 'target_modes_hz': [50] * 1000}, 'too_large')
        self.refuses({**CHUNK, 'material': 'x' * 8193}, 'too_large')

    def test_odd_field_names(self):
        for key in (1, None, 'x' * 65, 'a\nb', ('a',)):
            self.refuses({**CHUNK, key: 1}, mentions='field name')


class AuditTests(Base):
    def passes(self, inputs, result):
        audit = bt.audit_bass_trap_plan(inputs, result)
        self.assertIs(audit['ok'], True, audit['errors'])
        self.assertEqual(audit['errors'], [])
        return audit

    def fails(self, inputs, result, name=None):
        audit = bt.audit_bass_trap_plan(inputs, result)
        self.assertIs(audit['ok'], False)
        self.assertEqual(audit['status'], 'fail')
        self.assertTrue(audit['errors'])
        if name:
            self.assertEqual(check(audit, name)['status'], 'fail')
        return audit

    def forged(self, index, name, **changes):
        return self.fails(PAYLOADS[index], {**design(PAYLOADS[index]), **changes}, name)

    def test_genuine_results_pass(self):
        for index, payload in enumerate(PAYLOADS):
            with self.subTest(index=index):
                result = design(payload)
                audit = self.passes(payload, result)
                self.assertEqual(audit['audited_kind'], result['kind'])
                self.assertEqual(audit['recomputed_severity'], result['severity'])
                self.assertEqual(audit['recomputed_verdict'], result['verdict'])
                self.assertEqual([item['name'] for item in audit['checks']], list(bt.AUDIT_CHECKS))

    def test_an_honest_refusal_is_genuine_but_warns(self):
        audit = self.passes(PAYLOADS[2], design(PAYLOADS[2]))
        self.assertEqual(audit['status'], 'warn')
        self.assertEqual(audit['recomputed_verdict'], 'do_not_use_as_is')
        self.assertTrue(all(text.startswith('Stated risk: ') for text in audit['warnings']))

    def test_the_audit_is_deterministic_and_changes_nothing(self):
        for index, payload in enumerate(PAYLOADS):
            result = design(payload)
            before = copy.deepcopy((payload, result))
            first = bt.audit_bass_trap_plan(payload, result)
            self.assertEqual(first, bt.audit_bass_trap_plan(payload, result))
            self.assertEqual((payload, result), before)
            self.assertEqual(json.loads(json.dumps(first, allow_nan=False)), first)

    def test_a_result_that_went_through_json_passes(self):
        for payload in PAYLOADS:
            result = json.loads(json.dumps(design(payload)))
            self.passes(json.loads(json.dumps(payload)), result)
            self.passes(result['inputs'], result)

    def test_whole_floats_and_rounding_noise_are_accepted(self):
        result = design(PANEL)
        self.passes(PANEL, {**result, 'schema_version': 1.0, 'quarter_wave_hz': 245,
                            'cutoff_hz': result['cutoff_hz'] * (1 + 1e-12)})
        self.fails(PANEL, {**result, 'cutoff_hz': result['cutoff_hz'] * (1 + 1e-6)}, 'figures')

    def test_every_changed_value_is_found(self):
        for index, payload in enumerate(PAYLOADS):
            for path, old in spots(design(payload)):
                if isinstance(old, (dict, list)):
                    continue
                new = (not old if isinstance(old, bool) else old * 1.01 + 1 if isinstance(old, (int, float))
                       else 'forged')
                result = design(payload)
                parent(result, path)[path[-1]] = new
                with self.subTest(index=index, path=path):
                    self.fails(payload, result)

    def test_every_missing_field_is_found(self):
        for index, payload in enumerate(PAYLOADS):
            for path, _ in spots(design(payload)):
                result = design(payload)
                del parent(result, path)[path[-1]]
                with self.subTest(index=index, path=path):
                    self.fails(payload, result)

    def test_every_extra_field_is_found(self):
        self.forged(0, 'structure', extra=1)
        for path, old in spots(design(PAYLOADS[1])):
            if isinstance(old, dict):
                result = design(PAYLOADS[1])
                parent(result, path)[path[-1]]['extra'] = None
                with self.subTest(path=path):
                    self.fails(PAYLOADS[1], result)

    def test_forged_figures(self):
        self.forged(0, 'figures', cutoff_hz=40.0)
        self.forged(4, 'figures', quarter_wave_hz=100.0)
        self.forged(6, 'figures', resonance_hz=85.8)
        self.forged(7, 'figures', front_weight_kg=5.0)
        self.forged(3, 'figures', normalized_flow_resistance=3.0)

    def test_a_forged_verdict(self):
        for changes in ({'ok': True}, {'ok': 0}, {'status': 'pass'}, {'severity': 'ok'}, {'verdict': 'suitable'}):
            with self.subTest(changes=changes):
                self.forged(2, 'verdict', **changes)

    def test_removed_safety_flags(self):
        for index, flag in ((2, FIRE), (2, MOISTURE), (3, FIBER), (3, DENSE), (7, STUDS), (7, 'cavity_not_sealed')):
            flags = design(PAYLOADS[index])['flags']
            self.assertIn(flag, flags)
            with self.subTest(flag=flag):
                self.forged(index, 'verdict', flags=[item for item in flags if item != flag])
        self.forged(0, 'verdict', flags=[FIRE])
        self.forged(2, 'verdict', violations=[])

    def test_a_result_that_was_made_to_look_safe(self):
        clean = design(CHUNK, material='open_cell_foam')
        audit = self.fails({**CHUNK, 'material': 'open_cell_foam', 'fire_rating_class_a': False}, clean, 'verdict')
        self.assertEqual(audit['recomputed_verdict'], 'do_not_use_as_is')

    def test_applied_and_live_sound_changed(self):
        for name in ('applied', 'live_sound_changed'):
            for value in (True, None, 0, 0.0, 1, '', 'false', [], {}):
                with self.subTest(name=name, value=value):
                    self.assertIn(f'result.{name}', self.forged(0, 'read_only', **{name: value})['errors'][0])
            result = design(CHUNK)
            del result[name]
            self.fails(CHUNK, result, 'read_only')

    def test_applied_deep_inside(self):
        result = design(CHUNK)
        result['coverage']['applied'] = True
        self.fails(CHUNK, result, 'read_only')

    def test_the_result_of_other_inputs(self):
        self.fails({**CHUNK, 'leg_depth_m': 0.5}, design(CHUNK), 'figures')
        self.fails(MEMBRANE, design(CHUNK), 'structure')
        self.fails(CHUNK, design(MEMBRANE), 'structure')

    def test_inputs_without_or_with_two_kinds(self):
        for inputs in ({}, SAFE, {**CHUNK, 'trap_type': 'membrane'}, {'inputs': CHUNK}):
            audit = self.fails(inputs, design(CHUNK), 'structure')
            self.assertIsNone(audit['audited_kind'])
            self.assertIsNone(audit['recomputed_verdict'])

    def test_refused_inputs_name_the_code(self):
        for changes, code in (({'leg_depth_m': True}, 'invalid_argument'), ({'leg_depth_m': NAN}, 'invalid_argument'),
                              ({'leg_depth_m': None}, 'missing_field'), ({'extra': 1}, 'unknown_field'),
                              ({'face_width_m': 0.8}, 'conflicting_fields'), ({'leg_depth_m': 10 ** 400}, 'too_large')):
            audit = self.fails({**CHUNK, **changes}, design(CHUNK), 'structure')
            with self.subTest(code=code):
                self.assertTrue(audit['errors'][0].startswith(f'[{code}]'))
                self.assertEqual(check(audit, 'figures')['status'], 'skipped')

    def test_junk_in_every_field_of_a_result(self):
        for index in (1, 8):
            for field, old in design(PAYLOADS[index]).items():
                for odd in (*JUNK, *NOT_NUMBERS):
                    if type(odd) is type(old) and odd == old or odd == () and old == []:
                        continue        # no change; a tuple is a list in JSON
                    if type(old) in (int, float) and type(odd) in (int, float) and odd == old:
                        continue        # 1 is 1.0
                    with self.subTest(index=index, field=field, odd=str(odd)[:20]):
                        self.fails(PAYLOADS[index], {**design(PAYLOADS[index]), field: odd})

    def test_junk_arguments_never_raise(self):
        endless, deep = {}, []
        endless['inputs'] = endless
        for _ in range(5000):
            deep = [deep]
        genuine = design(CHUNK)
        for junk in (*JUNK, endless, deep, {'result': deep}, {**CHUNK, 'material': deep}, {'geometry': []}):
            for inputs, result in ((junk, genuine), (CHUNK, junk), (junk, junk)):
                with self.subTest(junk=str(type(junk))):
                    self.fails(inputs, result)

    def test_objects_that_misbehave_never_raise(self):
        class Bad(dict):
            def get(self, *_):
                raise RuntimeError

            __iter__ = __len__ = items = __eq__ = __repr__ = __str__ = get
            __hash__ = None

        for inputs, result in ((Bad(), design(CHUNK)), (CHUNK, Bad(a=1)), (CHUNK, {**design(CHUNK), 'flags': Bad()})):
            self.fails(inputs, result)

    def test_an_internal_error_fails_closed(self):
        for error in (RuntimeError('x'), RecursionError(), KeyError('x')):
            with mock.patch.object(bt, '_differences', side_effect=error):
                audit = self.fails(CHUNK, design(CHUNK), 'structure')
            self.assertIn('[unreadable]', audit['errors'][0])

    def test_many_differences_are_summarised(self):
        result = {**design(CHUNK), 'absorption_by_band': dict.fromkeys(('63', '80', '100', '125', '160', '200', '250'), 9)}
        audit = self.fails(CHUNK, result, 'figures')
        self.assertIn('figures: 2 more differences.', audit['errors'])
        self.assertEqual(len(audit['errors']), 6)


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

    def test_the_tables_agree_with_the_module(self):
        for material, value in RESISTIVITY.items():
            self.assertIn(f'| `{material}` | {value} |', self.TEXT)
        for leg in (0.3, 0.45, 0.6, 0.9):
            cells = [f"{report['normalized_flow_resistance']:.1f} / {report['cutoff_hz']:.0f}" for report in (
                chunk(leg_depth_m=leg, material=name) for name in ('light_fiberglass', 'oc703', 'oc705'))]
            self.assertIn(f"| {leg:.2f} | {' | '.join(cells)} |", self.TEXT)
        for name, report in (('Superchunk, `light_fiberglass`', chunk()), ('Panel, `oc703`', panel()),
                             ('Superchunk, `oc705`', chunk(material='oc705'))):
            cells = [f'{value:.2f}' for value in report['absorption_by_band'].values()]
            self.assertIn(f"| {name} | {' | '.join(cells)} |", self.TEXT)
        for length in (6.0, 5.5, 3.0, 2.7, 2.4):
            cells = [f'{number * 343 / (2 * length):.1f}' for number in (1, 2, 3)]
            self.assertIn(f"| {length} m | {' | '.join(cells)} |", self.TEXT)

    def test_every_name_is_described(self):
        names = {*FLAGS, *VERDICTS, *VERDICTS.values(), *STATUS.values(), *RESISTIVITY, *bt.FACINGS, *bt.FRAMES,
                 *bt.ENCAPSULATIONS, *bt.MOUNTINGS, *bt.AUDIT_CHECKS, 'skipped', 'errors', 'invalid_argument',
                 'unknown_field', 'missing_field', 'conflicting_fields', 'too_large', 'BassTrapAdvisorError',
                 'error_payload(error)', 'design_corner_bass_trap(payload)', 'design_tuned_bass_trap(payload)',
                 'audit_bass_trap_plan(inputs, result)'}
        for _, limits in LIMITS:
            names |= set(limits)
        for payload in PAYLOADS:
            result = design(payload)
            for report in (result, bt.audit_bass_trap_plan(payload, result)):
                names |= {report['kind'], *(item['name'] for item in report['checks'])}
                names |= {key for path, _ in spots(report) for key in path if isinstance(key, str) and not key.isdigit()}
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', self.TEXT)

    def test_the_safety_rules_are_stated(self):
        rules = self.TEXT.split('## Safety rules')[1].split('\n## ')[0]
        for text in ('Never use bare foam', 'ASTM E84 Class A', 'grinding, welding, heaters', 'respirator', 'on all sides',
                     'moisture barrier', 'into the studs', 'local fire code'):
            self.assertIn(text, rules)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'bass_trap_advisor.py'"), 1)


if __name__ == '__main__':
    unittest.main()
