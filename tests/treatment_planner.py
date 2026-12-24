"""Porous panels, bass traps, the RT60 of a treated room, the audit, the command and the operations of the harness.

Standard library only, on temporary directories. No device, sound or network. The expected numbers are worked out here
from published formulas, not taken from the module.
"""
import cmath
import contextlib
import copy
import functools
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import cli
from garage_audio import treatment_planner as tp
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import check_schema, validate

try:
    import jsonschema
except ImportError:
    jsonschema = None

ROOT = Path(__file__).resolve().parents[1]
NAN, INF = math.nan, math.inf
HUGE = 10 ** 400  # an int that no float can hold
# None is not in here: from Python it stands for a value that is not given.
BAD_NUMBERS = (True, False, NAN, INF, -INF, -1, HUGE, -HUGE, '4', [4], {})
C = 343.0
BANDS = (63, 125, 250, 500, 1000, 2000, 4000)
PRESETS = {'mineral_wool_45kg': 45, 'mineral_wool_60kg': 60, 'rigid_fiberglass_48kg': 48, 'rigid_fiberglass_96kg': 96,
           'recycled_cotton_40kg': 40, 'melamine_foam_10kg': 10}

CLEAR = {'blocks_egress': False, 'blocks_ventilation': False, 'blocks_electrical': False}
COLD = {'near_heat_source': False}
PANEL = {'preset': 'mineral_wool_45kg', 'thickness_mm': 100, 'air_gap_mm': 50, 'width_m': 0.6, 'height_m': 1.2,
         'count': 16, **CLEAR, **COLD}
TRAP = {'depth_mm': 150, 'width_m': 0.6, 'height_m': 1.2, 'count': 4, 'fire_rated': True, **CLEAR, **COLD}
FOAM = {'preset': 'melamine_foam_10kg', 'thickness_mm': 30, 'area_m2': 1, 'count': 20, **CLEAR, **COLD}
ROOM = [6, 5, 2.7]
GOOD = {'room_dimensions_m': ROOM, 'surface_preset': 'drywall_workshop', 'panels': [PANEL], 'bass_traps': [TRAP],
        'target_mode_hz': 57}
# Typical absorption per band from 63 to 4000 Hz, and that of air per metre.
CONCRETE = (0.01, 0.01, 0.01, 0.02, 0.02, 0.02, 0.03)
DRYWALL = (0.20, 0.25, 0.10, 0.06, 0.05, 0.07, 0.09)
AIR = (0.0, 0.0001, 0.0003, 0.0006, 0.0010, 0.0019, 0.0058)


def setUpModule():
    """The integral over all angles takes most of the time, and the same panels come again and again."""
    cached = functools.lru_cache(maxsize=None)(tp._random_absorption)
    patch = mock.patch.object(tp, '_random_absorption', cached)
    patch.start()
    unittest.addModuleCleanup(patch.stop)


def without(data, *keys):
    return {name: value for name, value in data.items() if name not in keys}


def statuses(report):
    return {check['name']: check['status'] for check in report['checks']}


def porous(thickness=100, resistivity=14_000, gap=0, frequencies=None):
    return tp.calculate_porous_absorption(thickness, resistivity, air_gap_mm=gap, frequencies_hz=frequencies)


def octave(report, name='alpha_random'):
    return {row['frequency_hz']: row[name] for row in report['octave_bands']}


def plan(**changes):
    return tp.plan_room_treatment(**{**GOOD, **changes})


def textbook_absorption(frequency, resistivity, thickness_m, gap_m=0.0, angle=0.0):
    """Miki with the coefficients as he printed them, and the closed cotangent form of the surface impedance."""
    x, k0 = frequency / resistivity, 2 * math.pi * frequency / C
    impedance = 1 + (0.070 - 0.107j) * x ** -0.632
    k = k0 * (1 + (0.109 - 0.160j) * x ** -0.618)
    kx = cmath.sqrt(k * k - (k0 * math.sin(angle)) ** 2)
    layer, cot = impedance * k / kx, 1 / cmath.tan(kx * thickness_m)
    if gap_m:
        gap = -1j / math.tan(k0 * math.cos(angle) * gap_m) / math.cos(angle)
        surface = layer * (layer - 1j * gap * cot) / (gap - 1j * layer * cot)
    else:
        surface = -1j * layer * cot
    reflection = (surface * math.cos(angle) - 1) / (surface * math.cos(angle) + 1)
    return 1 - abs(reflection) ** 2


class Case(unittest.TestCase):
    def near(self, value, expected, delta=2e-6):
        self.assertAlmostEqual(value, expected, delta=delta)

    def refused(self, function, *args, code='invalid_argument', **options):
        with self.subTest(function=function.__name__, args=str(args)[:200], options=str(options)[:200]):
            with self.assertRaises(tp.TreatmentPlannerError) as caught:
                function(*args, **options)
            self.assertEqual(tp.error_payload(caught.exception), {'code': code, 'message': str(caught.exception)})
            self.assertTrue(str(caught.exception))
            return str(caught.exception)

    def consistent(self, report):
        """What holds for every report."""
        self.assertIs(report['applied'], False)
        self.assertEqual(report['schema_version'], 1)
        found = {check['status'] for check in report['checks']}
        self.assertLessEqual(found, {'pass', 'warn', 'fail', 'skipped'})
        worst = 'fail' if 'fail' in found else 'warn' if 'warn' in found else 'pass'
        self.assertEqual((report['verdict'], report['ok']), (worst, worst != 'fail'))
        self.assertEqual(bool(report['violations']), worst == 'fail')
        if worst == 'warn':
            self.assertTrue(report['warnings'])
        if worst != 'pass':
            self.assertTrue(report['recommendations'])
        json.dumps(report, allow_nan=False)
        return report


class Materials(Case):
    def test_all_presets(self):
        presets = tp.material_presets()
        self.assertEqual({name: preset['density_kg_m3'] for name, preset in presets.items()}, PRESETS)
        for name, preset in presets.items():
            with self.subTest(name):
                self.assertTrue(5_000 <= preset['flow_resistivity_pa_s_m2'] <= 60_000)
                self.assertIs(type(preset['fire_rated']), bool)
                for field in ('description', 'fire_note', 'moisture_note'):
                    self.assertTrue(preset[field].strip())
                low, high = preset['recommended_thickness_mm']
                self.assertTrue(5 <= low < high <= 600)
        self.assertEqual([name for name, preset in presets.items() if not preset['fire_rated']],
                         ['recycled_cotton_40kg'])

    def test_denser_is_more_resistive(self):
        for light, dense in (('mineral_wool_45kg', 'mineral_wool_60kg'),
                             ('rigid_fiberglass_48kg', 'rigid_fiberglass_96kg')):
            self.assertLess(*(tp.MATERIAL_PRESETS[name]['flow_resistivity_pa_s_m2'] for name in (light, dense)))

    def test_the_view_is_a_copy(self):
        tp.material_presets()['mineral_wool_45kg']['recommended_thickness_mm'][0] = 1
        self.assertEqual(tp.material_presets()['mineral_wool_45kg']['recommended_thickness_mm'], [50, 200])

    def test_a_preset_is_its_flow_resistivity(self):
        for name, preset in tp.material_presets().items():
            low, high = preset['recommended_thickness_mm']
            report = self.consistent(tp.calculate_porous_absorption(low, preset=name))
            self.assertEqual((report['material'], report['inputs']['preset']), (preset, name))
            custom = porous(low, preset['flow_resistivity_pa_s_m2'])
            self.assertEqual((custom['material'], custom['inputs']['preset']), (None, None))
            self.assertEqual(report['absorption'], custom['absorption'])
            for field in ('fire_note', 'moisture_note'):
                self.assertIn(preset[field], report['recommendations'])
            for thickness, status in ((low, 'pass'), (high, 'pass'), (low - 1, 'warn'), (high + 1, 'warn')):
                report = tp.calculate_porous_absorption(thickness, preset=name)
                self.assertEqual(statuses(report)['thickness'], status)


class Porous(Case):
    def test_normal_incidence_against_the_closed_form(self):
        frequencies = [100, 250, 500, 1000, 2000, 4000]
        for resistivity, thickness, gap in ((14_000, 100, 0), (14_000, 100, 50), (36_000, 50, 0), (10_000, 30, 200),
                                            (22_000, 150, 100)):
            for row in porous(thickness, resistivity, gap, frequencies)['absorption']:
                with self.subTest(resistivity=resistivity, thickness=thickness, gap=gap, hz=row['frequency_hz']):
                    # The printed coefficients have three digits, hence the tolerance.
                    self.near(row['alpha_normal'], textbook_absorption(
                        row['frequency_hz'], resistivity, thickness / 1000, gap / 1000), 0.004)

    def test_random_incidence_against_the_closed_form(self):
        steps = 400
        angles = [(index + 0.5) * math.pi / 2 / steps for index in range(steps)]  # the midpoint rule
        for resistivity, thickness, gap in ((14_000, 100, 0), (14_000, 100, 50), (36_000, 50, 100)):
            for row in porous(thickness, resistivity, gap, [125, 500, 2000])['absorption']:
                with self.subTest(resistivity=resistivity, thickness=thickness, gap=gap, hz=row['frequency_hz']):
                    expected = math.fsum(math.sin(2 * angle) * textbook_absorption(
                        row['frequency_hz'], resistivity, thickness / 1000, gap / 1000, angle)
                        for angle in angles) * math.pi / 2 / steps
                    self.near(row['alpha_random'], expected, 0.005)

    def test_everything_stays_between_0_and_1(self):
        frequencies = [20, 57.3, 343, 1715, 3430, 8000, 20_000]  # several are multiples of c / 2d of the gaps
        for resistivity in (1000, 14_000, 200_000):
            for thickness in (5, 100, 600):
                for gap in (0, 50, 100, 1000):
                    report = self.consistent(porous(thickness, resistivity, gap, frequencies))
                    for row in (*report['absorption'], *report['octave_bands']):
                        for name in ('alpha_normal', 'alpha_random'):
                            self.assertTrue(0 <= row[name] <= 1, (resistivity, thickness, gap, row))
                    self.assertTrue(0 <= report['nrc'] <= 1)

    def test_thicker_works_lower(self):
        curves = [octave(porous(thickness)) for thickness in (25, 50, 100, 200)]
        for thin, thick in zip(curves, curves[1:]):
            for band in (63, 125, 250):
                self.assertGreater(thick[band], thin[band])

    def test_an_air_gap_works_lower(self):
        curves = [octave(porous(50, gap=gap)) for gap in (0, 50, 100, 200)]
        for near, far in zip(curves, curves[1:]):
            for band in (63, 125, 250):
                self.assertGreater(far[band], near[band])
        # But less than the same depth filled with material.
        self.assertGreater(octave(porous(150))[125], octave(porous(50, gap=100))[125])

    def test_flow_resistivity_changes_the_curve(self):
        light, dense = (octave(porous(50, resistivity)) for resistivity in (5_000, 40_000))
        self.assertGreater(dense[250], light[250] + 0.1)
        # A thick layer that is too dense reflects in the bass instead of letting the sound in.
        light, dense = (octave(porous(400, resistivity)) for resistivity in (5_000, 100_000))
        self.assertGreater(light[125], dense[125] + 0.1)

    def test_nrc(self):
        for thickness, resistivity, gap in ((25, 14_000, 0), (50, 14_000, 0), (50, 36_000, 50), (100, 22_000, 0)):
            report = porous(thickness, resistivity, gap)
            curve = octave(report)
            mean = sum(curve[band] for band in (250, 500, 1000, 2000)) / 4
            self.near(report['nrc'] * 20, round(report['nrc'] * 20))
            self.assertLessEqual(abs(report['nrc'] - mean), 0.025 + 1e-4)

    def test_quarter_wave(self):
        for thickness, gap in ((100, 0), (50, 50), (50, 200), (5, 0)):
            self.near(porous(thickness, gap=gap)['quarter_wave_hz'], C / (4 * (thickness + gap) / 1000), 0.005)

    def test_frequencies(self):
        report = porous()
        self.assertEqual(tuple(row['frequency_hz'] for row in report['octave_bands']), BANDS)
        third_octaves = [row['frequency_hz'] for row in report['absorption']]
        self.assertEqual((len(third_octaves), third_octaves[0], third_octaves[-1]), (21, 50, 5000))
        report = porous(frequencies=(1000, 30.5, 1000))
        self.assertEqual([row['frequency_hz'] for row in report['absorption']], [1000, 30.5, 1000])
        self.assertEqual(report['absorption'][0], next(row for row in report['octave_bands']
                                                       if row['frequency_hz'] == 1000))

    def test_model_range(self):
        rows = porous(resistivity=10_000, frequencies=[99, 100, 10_000, 10_001])['absorption']
        self.assertEqual([row['in_delany_bazley_range'] for row in rows], [False, True, True, False])
        self.assertEqual(statuses(porous())['model_range'], 'pass')
        self.assertEqual(self.consistent(porous(resistivity=200_000))['verdict'], 'warn')
        self.assertEqual(self.consistent(porous(resistivity=1000))['verdict'], 'warn')

    def test_limits(self):
        for field, low, high in (('thickness_mm', 5, 600), ('flow_resistivity_pa_s_m2', 1000, 200_000),
                                 ('air_gap_mm', 0, 1000)):
            options = {'thickness_mm': 50, 'flow_resistivity_pa_s_m2': 14_000}
            for value in (low, high):
                self.consistent(tp.calculate_porous_absorption(**{**options, field: value}))
            for value in (low - 0.01, high + 0.01, *BAD_NUMBERS):
                self.assertIn(field, self.refused(tp.calculate_porous_absorption, **{**options, field: value}))

    def test_refused(self):
        call = tp.calculate_porous_absorption
        self.refused(call, None, preset='mineral_wool_45kg')
        self.refused(call, 50)
        self.refused(call, 50, 14_000, 'mineral_wool_45kg')
        for preset in ('other', '', 1, True, ['mineral_wool_45kg'], {}):
            self.refused(call, 50, preset=preset)
        for value in ([], [100] * 65, 100, '100', {100: 1}, {100}, [19.9], [20_001], *([bad] for bad in BAD_NUMBERS)):
            self.refused(call, 50, 14_000, frequencies_hz=value)
        call(50, 14_000, frequencies_hz=[100] * 64)


class BassTrap(Case):
    def trap(self, *args, **options):
        report = self.consistent(tp.design_bass_trap(*args, **options))
        return report['trap'], report

    @staticmethod
    def membrane_hz(mass, depth_mm):
        return 60 / math.sqrt(mass * depth_mm / 1000)

    @staticmethod
    def helmholtz_hz(perforation_pct, hole_mm, panel_mm, depth_mm):
        neck = panel_mm / 1000 + 1.6 * hole_mm / 2000
        return C / (2 * math.pi) * math.sqrt(perforation_pct / 100 / (neck * depth_mm / 1000))

    def test_membrane(self):
        for mass, depth in ((10, 100), (5, 200), (7.2, 150), (12, 300)):
            expected = self.membrane_hz(mass, depth)
            trap, report = self.trap(expected, depth_mm=depth, panel_mass_kg_m2=mass)
            self.near(trap['resonance_hz'], expected, 0.001)
            self.near(trap['tuning_error_pct'], 0, 0.001)
            self.assertEqual((trap['trap_type'], trap['solved_for'], trap['assumed']), ('membrane', None, []))
            self.assertEqual(report['verdict'], 'pass')
            self.assertIsNone(trap['perforation_pct'])
            self.assertIsNone(trap['hole_spacing_mm'])

    def test_membrane_solved(self):
        trap, _ = self.trap(50, depth_mm=150)
        self.assertEqual(trap['solved_for'], 'panel_mass_kg_m2')
        self.near(trap['panel_mass_kg_m2'], 1.44 / 0.15)
        trap, _ = self.trap(50, panel_mass_kg_m2=8)
        self.assertEqual(trap['solved_for'], 'depth_mm')
        self.near(trap['depth_mm'], 180)
        trap, _ = self.trap(60)
        self.assertEqual((trap['solved_for'], trap['assumed']), ('panel_mass_kg_m2', ['depth_mm']))
        self.assertEqual(trap['depth_mm'], 100)
        self.near(trap['panel_mass_kg_m2'], 10)

    def test_helmholtz(self):
        for sizes in ((1, 6, 12, 150), (0.5, 5, 9, 100), (3, 10, 18, 250)):
            expected = self.helmholtz_hz(*sizes)
            names = ('perforation_pct', 'hole_diameter_mm', 'panel_thickness_mm', 'depth_mm')
            given = dict(zip(names, sizes))
            trap, _ = self.trap(expected, 'helmholtz', **given)
            self.near(trap['resonance_hz'], expected, 0.001)
            # The holes on a square grid have the open area.
            self.near(math.pi / 4 * (sizes[1] / trap['hole_spacing_mm']) ** 2 * 100, sizes[0], 0.01)
            self.assertIsNone(trap['panel_mass_kg_m2'])
            for name in names:
                with self.subTest(name):
                    trap, _ = self.trap(expected, 'helmholtz', **without(given, name))
                    self.assertEqual((trap['solved_for'], trap['assumed']), (name, []))
                    self.near(trap[name], given[name], 0.001)
        trap, _ = self.trap(60, 'helmholtz')
        self.assertEqual(trap['solved_for'], 'perforation_pct')
        self.assertEqual(sorted(trap['assumed']), ['depth_mm', 'hole_diameter_mm', 'panel_thickness_mm'])
        self.near(trap['resonance_hz'], 60, 0.001)

    def test_quality_and_bandwidth(self):
        for kind in ('membrane', 'helmholtz'):
            for depth in (100, 150, 300):
                trap, _ = self.trap(60, kind, depth_mm=depth)
                self.near(trap['q_factor'], C / (4 * math.pi * 60 * depth / 1000), 0.001)
                self.near(trap['bandwidth_hz'], 60 / trap['q_factor'], 0.01)
                low, high = trap['effective_range_hz']
                self.near(high - low, trap['bandwidth_hz'], 0.01)
                self.near(math.sqrt(low * high), 60, 0.01)
                self.assertTrue(low < 60 < high)

    def test_tuning(self):
        # 10 kg/m2 at 100 mm resonate at 60 Hz.
        for target, status in ((60, 'pass'), (60 / 1.049, 'pass'), (60 / 0.951, 'pass'), (60 / 1.051, 'warn'),
                               (60 / 0.949, 'warn')):
            trap, report = self.trap(target, depth_mm=100, panel_mass_kg_m2=10)
            self.assertEqual(statuses(report)['tuning'], status)
            self.near(trap['tuning_error_pct'], 100 * (60 / target - 1), 0.001)

    def test_geometry(self):
        for args, options, text in (((40,), {'depth_mm': 150, 'panel_mass_kg_m2': 15.1}, 'heavy'),
                                    ((100,), {'depth_mm': 20}, 'Q '), ((100,), {'depth_mm': 400}, 'too deep')):
            report = self.trap(*args, **options)[1]
            self.assertEqual(statuses(report)['geometry'], 'warn')
            self.assertTrue(any(text in warning for warning in report['warnings']), report['warnings'])

    def test_placement(self):
        places = self.trap(60)[1]['placement']
        self.assertEqual([(place['priority'], place['position']) for place in places],
                         [(1, 'tri_corner'), (2, 'wall_ceiling_junction'), (3, 'wall_wall_corner')])
        self.assertTrue(all(place['reason'] for place in places))

    def test_no_solution(self):
        for args, options in (((20,), {}), ((300,), {}), ((50,), {'depth_mm': 10}), ((20, 'helmholtz'), {}),
                              ((300, 'helmholtz'), {'depth_mm': 1000, 'perforation_pct': 0.05})):
            self.assertIn('would need', self.refused(tp.design_bass_trap, *args, code='no_solution', **options))

    def test_refused(self):
        call = tp.design_bass_trap
        for value in (19.9, 300.1, 0, None, *BAD_NUMBERS):
            self.refused(call, value)
        for kind in ('other', '', None, 1, True, ['membrane']):
            self.refused(call, 60, kind)
        for kind, field, low, high in (
                ('membrane', 'depth_mm', 10, 1000), ('membrane', 'panel_mass_kg_m2', 0.5, 50),
                ('helmholtz', 'perforation_pct', 0.05, 30), ('helmholtz', 'hole_diameter_mm', 1, 50),
                ('helmholtz', 'panel_thickness_mm', 1, 50)):
            for value in (low * 0.99, high * 1.01, *BAD_NUMBERS):
                self.assertIn(field, self.refused(call, 60, kind, **{field: value}))
        self.refused(call, 60, 'helmholtz', panel_mass_kg_m2=10)
        for field in ('perforation_pct', 'hole_diameter_mm', 'panel_thickness_mm'):
            self.refused(call, 60, 'membrane', **{field: 5})


class RoomPlan(Case):
    def plan(self, verdict=None, **changes):
        report = self.consistent(plan(**changes))
        if verdict:
            self.assertEqual(report['verdict'], verdict, (report['violations'], report['warnings']))
        return report

    def test_a_good_plan(self):
        report = self.plan('pass')
        self.assertEqual(set(statuses(report).values()), {'pass', 'skipped'})
        self.assertEqual(statuses(report)['target_rt60'], 'skipped')

    def test_geometry(self):
        report = self.plan()
        walls = 2 * (6 + 5) * 2.7
        self.near(report['room']['volume_m3'], 81)
        self.near(report['room']['surface_area_m2'], 60 + walls)
        self.near(report['room']['wall_ceiling_area_m2'], 30 + walls)
        self.near(report['treatment']['total_area_m2'], 20 * 0.72)
        self.near(report['treatment']['coverage_pct'], 100 * 14.4 / (30 + walls), 0.001)
        named = {'length_m': 6, 'width_m': 5, 'height_m': 2.7}
        self.assertEqual(self.plan(room_dimensions_m=named), report)
        self.assertEqual(report['inputs']['room_dimensions_m'], named)

    def test_sabine_and_eyring(self):
        """Both formulas, with the absorption the report itself lists for the panels and traps."""
        base, walls, volume = 30, 59.4, 81
        area, factor = 2 * base + walls, 24 * math.log(10) / C
        report = self.plan()
        items = [*report['treatment']['panels'], *report['treatment']['bass_traps']]
        for index, row in enumerate(report['rt60']['bands']):
            self.assertEqual(row['center_hz'], BANDS[index])
            bare = (base * CONCRETE[index] + (base + walls) * DRYWALL[index]) / area
            added = [(item['total_area_m2'], item['absorption'][index]['alpha']) for item in items]
            after = bare + sum(size * (alpha - DRYWALL[index]) for size, alpha in added) / area
            for when, mean in (('baseline', bare), ('treated', after)):
                for name, exposure in (('sabine', mean), ('eyring', -math.log(1 - mean))):
                    expected = factor * volume / (area * exposure + 4 * AIR[index] * volume)
                    self.near(row[f'{when}_{name}_s'] / expected, 1, 1e-3)
                self.assertLess(row[f'{when}_eyring_s'], row[f'{when}_sabine_s'])
            self.near(row['treatment_absorption_m2'], sum(size * alpha for size, alpha in added), 0.002)

    def test_panels_shorten_the_decay(self):
        for surface in ('garage_concrete', 'drywall_workshop'):
            last = None
            for count in (0, 4, 8, 16, 32):
                report = self.plan(surface_preset=surface, bass_traps=[], target_mode_hz=None,
                                   panels=[{**PANEL, 'count': count}] if count else [])
                rows = report['rt60']['bands']
                for row in rows if count else ():
                    self.assertLess(row['treated_eyring_s'], row['baseline_eyring_s'])
                    self.assertLess(row['treated_sabine_s'], row['baseline_sabine_s'])
                now = [row['treated_eyring_s'] for row in rows]
                if last:
                    self.assertTrue(all(value < before for value, before in zip(now, last)))
                last = now

    def test_nothing_added_changes_nothing(self):
        report = self.plan('pass', panels=[], bass_traps=None, target_mode_hz=None)
        for row in report['rt60']['bands']:
            self.assertEqual(row['treated_eyring_s'], row['baseline_eyring_s'])
        self.assertEqual(report['treatment'], {'total_area_m2': 0, 'coverage_pct': 0, 'panels': [], 'bass_traps': []})

    def test_a_measured_baseline(self):
        for seconds in (0.5, 1.2, 4):
            rt60 = self.plan(baseline_rt60_s=seconds)['rt60']
            self.assertEqual(rt60['baseline_source'], 'given')
            self.near(rt60['baseline_mid_s'], seconds, 0.001)
            self.assertLess(rt60['treated_mid_s'], seconds)
        self.assertEqual(self.plan()['rt60']['baseline_source'], 'surface_preset')
        self.assertIn('too short', self.refused(plan, baseline_rt60_s=0.1, room_dimensions_m=[50, 50, 50]))

    def test_traps_work_in_the_bass(self):
        trap = self.plan(target_mode_hz=63)['treatment']['bass_traps'][0]
        self.assertEqual((trap['target_hz'], trap['trap_type']), (63, 'membrane'))
        curve = [row['alpha'] for row in trap['absorption']]
        self.assertEqual(max(curve), curve[0])
        self.assertTrue(all(0 < value <= 0.7 for value in curve))

    def test_target(self):
        treated = self.plan()['rt60']['treated_mid_s']
        for factor, verdict in ((1, 'pass'), (1 / 1.19, 'pass'), (1 / 0.81, 'pass'), (1 / 1.21, 'warn'),
                                (1 / 0.79, 'warn')):
            report = self.plan(verdict, target_rt60_s=treated * factor)
            self.assertEqual(statuses(report)['target_rt60'], verdict)
            self.assertIs(report['target']['met'], verdict == 'pass')
        self.assertEqual(report['target']['needed_extra_absorption_m2'], 0)
        extra = [self.plan(target_rt60_s=value)['target']['needed_extra_absorption_m2'] for value in (0.6, 0.4, 0.3)]
        self.assertTrue(0 < extra[0] < extra[1] < extra[2])
        self.assertEqual(self.plan()['target'], {'rt60_s': None, 'met': None, 'needed_extra_absorption_m2': None})

    def test_coverage(self):
        room = {'room_dimensions_m': [4, 3, 2.4], 'bass_traps': [], 'target_mode_hz': None}  # 45.6 m2 can be treated
        thick = {**without(PANEL, 'width_m', 'height_m'), 'count': 1}
        for area, status in ((45.6 * 0.6, 'pass'), (45.6 * 0.61, 'warn'), (45.6, 'warn'), (45.7, 'fail')):
            report = self.plan(panels=[{**thick, 'area_m2': area}], **room)
            self.assertEqual(statuses(report)['coverage'], status, area)
            self.near(report['treatment']['coverage_pct'], area / 0.456, 0.001)
        self.assertEqual(report['verdict'], 'fail')
        for thickness, status in ((200, 'pass'), (201, 'fail')):  # with the gap, half of the height of 2.4 m
            deep = {**thick, 'thickness_mm': thickness, 'air_gap_mm': 1000, 'area_m2': 1}
            self.assertEqual(statuses(self.plan(panels=[deep], **room))['coverage'], status)

    def test_over_damping(self):
        heavy = {**without(PANEL, 'width_m', 'height_m'), 'count': 1, 'area_m2': 50}
        report = self.plan('warn', panels=[heavy])
        self.assertEqual(statuses(report)['over_damping'], 'warn')
        self.assertLess(min(row['treated_eyring_s'] for row in report['rt60']['bands']), 0.2)
        self.assertTrue(any('over-damped' in text for text in report['warnings']))
        self.assertEqual(statuses(self.plan())['over_damping'], 'pass')

    def test_thin_foam_leaves_the_bass(self):
        foam = {'panels': [FOAM], 'bass_traps': [], 'target_mode_hz': None}
        report = self.plan('warn', **foam)
        self.assertIs(report['treatment']['panels'][0]['treble_only'], True)
        self.assertEqual(statuses(report)['tonal_balance'], 'warn')
        self.assertTrue(any('too thin for bass' in text for text in report['warnings']))
        for changes in ({'panels': [FOAM, PANEL]}, {'bass_traps': [{**TRAP, 'target_hz': 60}]}):
            report = self.plan(**{**foam, **changes})
            self.assertFalse(any('too thin for bass' in text for text in report['warnings']))
        # In a concrete room, much foam makes the bass last much longer than the rest.
        report = self.plan('warn', **foam, surface_preset='garage_concrete')
        self.assertGreater(report['rt60']['treated_bass_ratio'], 1.5)
        self.assertTrue(any('times as long' in text for text in report['warnings']))

    def test_clearance(self):
        for flag, word in (('blocks_egress', 'exit'), ('blocks_ventilation', 'vent'),
                           ('blocks_electrical', 'electrical')):
            for name, item in (('panels', PANEL), ('bass_traps', TRAP)):
                report = self.plan('fail', **{name: [{**item, flag: True}]})
                self.assertEqual(statuses(report)['clearance'], 'fail')
                self.assertIn(f'{name}[0]', report['violations'][0])
                self.assertIn(word, report['violations'][0])
                # Not stated is never passed.
                self.assertEqual(statuses(self.plan(**{name: [without(item, flag)]}))['clearance'], 'skipped')
        hidden = self.plan('fail', panels=[without(PANEL, *CLEAR), {**PANEL, 'blocks_egress': True}])
        self.assertEqual(statuses(hidden)['clearance'], 'fail')

    def test_fire(self):
        cotton = {**PANEL, 'preset': 'recycled_cotton_40kg'}
        custom = {**without(PANEL, 'preset'), 'flow_resistivity_pa_s_m2': 14_000}
        for panel, status in ((PANEL, 'pass'), (cotton, 'warn'), (custom, 'warn'),
                              ({**PANEL, 'fire_rated': False}, 'warn'), ({**custom, 'fire_rated': True}, 'pass')):
            self.assertEqual(statuses(self.plan(panels=[panel]))['fire_safety'], status)
            near = statuses(self.plan(panels=[{**panel, 'near_heat_source': True}]))['fire_safety']
            self.assertEqual(near, 'warn' if status == 'pass' else 'fail')
        self.assertEqual(statuses(self.plan(bass_traps=[without(TRAP, 'fire_rated')]))['fire_safety'], 'warn')

    def test_an_unstated_heat_source_is_not_a_no(self):
        """F-07: only a stated False is taken as "not near heat", and only a fire rating makes the answer less urgent."""
        cotton = {**PANEL, 'preset': 'recycled_cotton_40kg'}
        custom = {**without(PANEL, 'preset'), 'flow_resistivity_pa_s_m2': 14_000}
        for name, item in (('panels', cotton), ('panels', custom), ('panels', {**PANEL, 'fire_rated': False}),
                           ('bass_traps', without(TRAP, 'fire_rated'))):
            for value, expected in (({'near_heat_source': False}, False), ({'near_heat_source': None}, True), ({}, True)):
                with self.subTest(name=name, value=value, rated=item.get('fire_rated')):
                    report = self.plan(**{name: [{**without(item, 'near_heat_source'), **value}]})
                    self.assertEqual(statuses(report)['fire_safety'], 'warn')
                    self.assertEqual(any(text.startswith(f'{name}[0]: it is not stated') and 'heat source' in text
                                         for text in report['warnings']), expected)
        rated = self.plan(panels=[without(PANEL, 'near_heat_source')])
        self.assertEqual(statuses(rated)['fire_safety'], 'pass')

    def test_room_mode(self):
        for changes, status in (({}, 'pass'), ({'bass_traps': []}, 'warn'), ({'target_mode_hz': None}, 'skipped'),
                                ({'bass_traps': [{**TRAP, 'target_hz': 100}]}, 'warn'),
                                ({'bass_traps': [], 'target_mode_hz': 80,
                                  'panels': [{**PANEL, 'thickness_mm': 200, 'air_gap_mm': 900}]}, 'pass')):
            traps = changes.get('bass_traps', [TRAP])
            if changes == {'target_mode_hz': None}:
                changes = {**changes, 'bass_traps': [{**traps[0], 'target_hz': 57}]}
            self.assertEqual(statuses(self.plan(**changes))['target_mode'], status)

    def test_construction(self):
        for changes in ({'panels': [{**PANEL, 'thickness_mm': 20}]}, {'bass_traps': [{**TRAP, 'panel_mass_kg_m2': 3}]}):
            self.assertEqual(statuses(self.plan('warn', **changes))['construction'], 'warn')

    def test_advice(self):
        report = self.plan(panels=[{**PANEL, 'placement': 'ceiling'}])
        self.assertTrue(any('overhead' in text for text in report['recommendations']))
        self.assertTrue(any(text.startswith('mineral_wool_45kg: ') for text in report['recommendations']))

    def test_arguments_are_repeated_and_not_changed(self):
        before = copy.deepcopy(GOOD)
        report = self.plan()
        self.assertEqual(GOOD, before)
        self.assertEqual(report['inputs']['panels'], [PANEL])
        self.assertEqual(tp.plan_room_treatment(**report['inputs']), report)

    def test_arguments_refused(self):
        for value in (None, [], [6, 5], [6, 5, 2.7, 1], 'room', 6, True, {}, {'length_m': 6, 'width_m': 5}, {6, 5, 2.7},
                      {'length_m': 6, 'width_m': 5, 'height_m': 2.7, 'x': 1}, [6, 5, 0.9], [51, 5, 2.7],
                      *([6, bad, 2.7] for bad in (None, *BAD_NUMBERS))):
            self.assertIn('room_dimensions_m', self.refused(plan, room_dimensions_m=value))
        for field, low, high in (('baseline_rt60_s', 0.1, 15), ('target_rt60_s', 0.1, 5), ('target_mode_hz', 20, 300)):
            for value in (low * 0.99, high * 1.01, *BAD_NUMBERS):
                self.assertIn(field, self.refused(plan, **{field: value}))
        for value in ('other', '', None, 1, True, []):
            self.refused(plan, surface_preset=value)
        for name, item in (('panels', PANEL), ('bass_traps', TRAP)):
            for value in ({}, 'x', 1, True, item, [item] * 33, [1], [None], [[]], ['x']):
                self.assertIn(name, self.refused(plan, **{name: value}))

    def test_entries_refused(self):
        for name, item in (('panels', PANEL), ('bass_traps', TRAP)):
            cases = [{'extra': 1}, {1: 1}, {'area_m2': 1}, {'width_m': None}, {'height_m': None}]
            cases += [{'count': value} for value in (0, 501, -1, 1.0, True, '1', NAN, HUGE)]
            cases += [{'width_m': value} for value in (0.04, 20.1, 0, *BAD_NUMBERS)]
            cases += [{'width_m': None, 'height_m': None, 'area_m2': value} for value in (0, 100.1, *BAD_NUMBERS)]
            cases += [{'name': value} for value in ('', ' ', 'x' * 65, 'a\nb', 'a\x1b', 1, True, [])]
            cases += [{'placement': value} for value in ('floor', '', 1, True, [])]
            cases += [{flag: value} for flag in ('fire_rated', 'near_heat_source', *CLEAR)
                      for value in (0, 1, 'false', 'yes', [], {})]
            for changes in cases:
                self.assertIn(f'{name}[1]', self.refused(plan, **{name: [item, {**item, **changes}]}))
        for changes in ({'preset': None}, {'preset': 'other'}, {'flow_resistivity_pa_s_m2': 14_000},
                        {'thickness_mm': None}, {'thickness_mm': 4}, {'thickness_mm': True}, {'air_gap_mm': NAN},
                        {'air_gap_mm': -1}, {'depth_mm': 100}, {'target_hz': 60}):
            self.refused(plan, panels=[{**PANEL, **changes}])
        for changes in ({'trap_type': 'other'}, {'target_hz': 19}, {'target_hz': True}, {'depth_mm': NAN},
                        {'depth_mm': 9}, {'perforation_pct': 1}, {'preset': 'mineral_wool_45kg'}):
            self.refused(plan, bass_traps=[{**TRAP, **changes}])
        self.assertIn('target_hz', self.refused(plan, target_mode_hz=None))
        self.refused(plan, code='no_solution', bass_traps=[{**TRAP, 'depth_mm': 10}])


class Audit(Case):
    def audit(self, value, verdict):
        with self.subTest(plan=repr(value)[:200]):
            report = self.consistent(tp.audit_treatment_plan(value))
            self.assertEqual(report['verdict'], verdict)
            self.assertEqual(tuple(check['name'] for check in report['checks']), tp.CHECKS)
            return report

    def unreadable(self, value):
        report = self.audit(value, 'fail')
        if report:
            self.assertEqual(statuses(report), {'structure': 'fail', **dict.fromkeys(tp.CHECKS[1:], 'skipped')})
            self.assertEqual(len(report['violations']), 1)
        return report

    def test_pass(self):
        self.audit(GOOD, 'pass')
        self.audit({**GOOD, 'applied': False, 'schema_version': 1}, 'pass')

    def test_warn(self):
        for changes, check in (({'panels': [without(PANEL, 'blocks_egress')]}, 'structure'),
                               ({'bass_traps': [without(TRAP, 'blocks_electrical')]}, 'structure'),
                               ({'surface_preset': None}, 'structure'), ({'target_rt60_s': 0.3}, 'target_rt60'),
                               ({'panels': [{**PANEL, 'fire_rated': False}]}, 'fire_safety'),
                               ({'bass_traps': []}, 'target_mode')):
            self.assertEqual(statuses(self.audit({**GOOD, **changes}, 'warn'))[check], 'warn')

    def test_an_unstated_heat_source(self):
        """F-07: the plan of the review, with every clearance stated but not whether there is heat."""
        panel = {'preset': 'mineral_wool_45kg', 'thickness_mm': 100, 'area_m2': 1.2, 'count': 6, **CLEAR}
        room = {'room_dimensions_m': [6, 5, 2.6], 'surface_preset': 'drywall_workshop'}
        for preset, fire in (('mineral_wool_45kg', 'pass'), ('recycled_cotton_40kg', 'warn')):
            for value in ({}, {'near_heat_source': None}):
                report = self.audit({**room, 'panels': [{**panel, 'preset': preset, **value}]}, 'warn')
                self.assertEqual((statuses(report)['structure'], statuses(report)['fire_safety']), ('warn', fire))
                self.assertIn('near a heat source', report['warnings'][0])
        stated = self.audit({**room, 'panels': [{**panel, **COLD}]}, 'pass')
        self.assertEqual(statuses(stated)['structure'], 'pass')
        trap = self.audit({**GOOD, 'bass_traps': [without(TRAP, 'near_heat_source')]}, 'warn')
        self.assertEqual(statuses(trap)['structure'], 'warn')

    def test_fail(self):
        for changes, check in (({'panels': [{**PANEL, 'blocks_ventilation': True}]}, 'clearance'),
                               ({'panels': [{**PANEL, 'count': 200}]}, 'coverage'),
                               ({'bass_traps': [{**without(TRAP, 'fire_rated'), 'near_heat_source': True}]},
                                'fire_safety')):
            self.assertEqual(statuses(self.audit({**GOOD, **changes}, 'fail'))[check], 'fail')

    def test_malformed_plans(self):
        loop = {}
        loop['panels'] = loop
        deep = []
        for _ in range(5000):
            deep = [deep]

        class Hostile(dict):
            def items(self):
                raise RuntimeError('no')
        report = json.loads(json.dumps(plan()))
        for value in (None, {}, [], [GOOD], (), 'plan', b'plan', 1, 1.5, True, NAN, INF, object(), loop, Hostile(GOOD),
                      deep, {'room_dimensions_m': deep}, {**GOOD, 'panels': deep}, {**GOOD, 'panels': [deep]},
                      {**GOOD, 'panels': [{**PANEL, 'name': deep}]}, {**report, 'rt60': deep}, {'inputs': deep},
                      without(GOOD, 'room_dimensions_m'), {**GOOD, 'room_dimensions_m': None},
                      {**GOOD, 'panels': [], 'bass_traps': []}, without(GOOD, 'panels', 'bass_traps'),
                      {**GOOD, 'extra': 1}, {**GOOD, 1: 1}, {**GOOD, 'panels': [{**PANEL, 'extra': 1}]},
                      {**GOOD, 'applied': True}, {**GOOD, 'applied': 0}, {**GOOD, 'applied': None},
                      {**GOOD, 'applied': 'false'}, {**GOOD, 'schema_version': 2}, {**GOOD, 'schema_version': True},
                      {**GOOD, 'schema_version': 1.0}, {'inputs': None}, {'inputs': []}, {'inputs': {}},
                      {'inputs': GOOD, 'panels': []}, {'inputs': {**GOOD, 'x': 1}}):
            self.unreadable(value)

    def test_junk_anywhere(self):
        def paths(value, path=()):
            if path:
                yield path
            items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
            for key, item in items:
                yield from paths(item, (*path, key))

        for path in paths(GOOD):
            for junk in (*BAD_NUMBERS, None, '', object(), [None], {'type': []}, {1: 2}):
                value = copy.deepcopy(GOOD)
                target = value
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = junk
                report = self.consistent(tp.audit_treatment_plan(value))
                # Only a flag can be true or false, and an entry can be left out.
                if junk is not None and not isinstance(junk, bool) and path != ('panels',):
                    self.assertEqual(report['verdict'], 'fail', (path, junk))

    def test_a_result_can_be_audited(self):
        report = plan()
        self.audit(report, 'pass')
        self.audit(json.loads(json.dumps(report)), 'pass')
        # The verdict of the plan does not count.
        bad = plan(panels=[{**PANEL, 'blocks_egress': True}])
        self.audit({**bad, 'ok': True, 'verdict': 'pass', 'violations': [], 'checks': []}, 'fail')

    def test_a_tampered_result(self):
        report = json.loads(json.dumps(plan(target_rt60_s=0.6)))
        for part, name, value in (('room', 'volume_m3', 80), ('rt60', 'treated_mid_s', 0.6),
                                  ('treatment', 'coverage_pct', 5), ('target', 'met', None)):
            tampered = copy.deepcopy(report)
            self.assertNotEqual(tampered[part][name], value)
            tampered[part][name] = value
            self.assertIn(f'{part}: does not match', self.unreadable(tampered)['violations'][0])
            for junk in (None, [], {}, NAN):
                self.unreadable({**report, part: junk})
        for change in (lambda data: data['rt60']['bands'][0].update(treated_eyring_s=0.4),
                       lambda data: data['treatment']['panels'][0].update(blocks_egress=None),
                       lambda data: data['inputs']['panels'][0].update(count=8),
                       lambda data: data['inputs'].update(surface_preset='treated_studio')):
            tampered = copy.deepcopy(report)
            change(tampered)
            self.unreadable(tampered)
        self.unreadable({**report, 'applied': True})
        self.unreadable({**report, 'extra': 1})

    def test_the_plan_is_not_changed(self):
        value = plan()
        before = copy.deepcopy(value)
        tp.audit_treatment_plan(value)
        self.assertEqual(value, before)


# ---- command -------------------------------------------------------------------------------------
class Command(Case):
    POROUS = ('porous', '--preset', 'mineral_wool_45kg', '--thickness-mm', 100)
    ROOM = ('plan', '--room', 6, 5, 2.7)

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        self.work = self.directory / 'work'
        self.work.mkdir()

    def file(self, value):
        path = self.directory / f'plan-{len(list(self.directory.iterdir()))}.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_all(self, commands, status=0):
        """(stdout, stderr) of every command, run in this process because that is much faster."""
        finished, before = [], sorted(self.directory.rglob('*'))
        for argv in commands:
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(sys, 'argv', ['garage-audio', 'treatment', *map(str, argv)]), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    code = cli.main()
                except SystemExit as stop:
                    code = stop.code
            self.assertEqual(code, status, (argv, out.getvalue() + err.getvalue()))
            finished.append((out.getvalue(), err.getvalue()))
        self.assertEqual(sorted(self.directory.rglob('*')), before)
        return finished

    def test_as_a_process(self):
        """The real exit status and output, and nothing is written to the working or the home directory."""
        path = self.file(GOOD)
        for argv, status in ((('plan', '--plan-json', path, '--json'), 0),
                             (('audit', '--plan-json', '{}', '--json'), 1),
                             (('trap', '--target-hz', 10, '--json'), 2)):
            done = subprocess.run(
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'treatment',
                 *map(str, argv)], cwd=self.work, capture_output=True, text=True, timeout=60, check=False,
                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(self.work)})
            self.assertEqual((done.returncode, done.stderr), (status, ''), argv)
            self.assertIs(json.loads(done.stdout)['ok'], status == 0)
        self.assertEqual(list(self.work.iterdir()), [])

    def json_all(self, commands, status=0):
        return [json.loads(out) for out, _ in self.run_all([(*argv, '--json') for argv in commands], status)]

    def test_results_are_those_of_the_module(self):
        panels, traps = [PANEL], [TRAP]
        reports = self.json_all([
            (*self.POROUS, '--air-gap-mm', 50, '--frequency-hz', 100, '--frequency-hz', 315),
            ('porous', '--flow-resistivity', 20_000, '--thickness-mm', 50),
            ('porous', '--list-presets'),
            ('trap', '--target-hz', 50, '--depth-mm', 150),
            ('trap', '--target-hz', 60, '--trap-type', 'helmholtz', '--perforation-pct', 1, '--hole-diameter-mm', 8,
             '--panel-thickness-mm', 18),
            ('trap', '--target-hz', 60, '--panel-mass-kg-m2', 8),
            (*self.ROOM, '--surface', 'drywall_workshop', '--baseline-rt60', 1.4, '--target-rt60', 0.7,
             '--target-mode-hz', 57, '--panels-json', json.dumps(panels), '--traps-json', self.file(traps)),
            ('plan', '--plan-json', self.file(GOOD)),
            ('plan', '--plan-json', json.dumps(GOOD), '--room', 5, 4, 2.5, '--traps-json', '[]')])
        self.assertEqual(reports, [json.loads(json.dumps(expected)) for expected in (
            tp.calculate_porous_absorption(100, preset='mineral_wool_45kg', air_gap_mm=50, frequencies_hz=[100, 315]),
            tp.calculate_porous_absorption(50, 20_000),
            {'ok': True, 'applied': False, 'presets': tp.material_presets()},
            tp.design_bass_trap(50, depth_mm=150),
            tp.design_bass_trap(60, 'helmholtz', perforation_pct=1, hole_diameter_mm=8, panel_thickness_mm=18),
            tp.design_bass_trap(60, panel_mass_kg_m2=8),
            tp.plan_room_treatment(ROOM, 1.4, 0.7, 'drywall_workshop', panels, traps, 57),
            tp.plan_room_treatment(**GOOD), plan(room_dimensions_m=[5, 4, 2.5], bass_traps=[]))])

    def test_text(self):
        path = self.file(GOOD)
        texts = [out for out, _ in self.run_all([
            self.POROUS, ('trap', '--target-hz', 50, '--depth-mm', 150), ('plan', '--plan-json', path),
            ('audit', '--plan-json', path), ('porous', '--list-presets')])]
        for text, parts in zip(texts, (('NRC 0.', 'works best from'),
                                       ('50.0 Hz', '9.6 kg/m2 (worked out)', 'tri_corner'),
                                       ('Room of 81.0 m3', '16.1 %'), ('structure', 'tonal_balance'))):
            for part in (*parts, 'Verdict: PASS', 'Read-only: nothing was changed'):
                self.assertIn(part, text)
        self.assertEqual([line.split()[0] for line in texts[-1].splitlines()], list(PRESETS))

    def test_unsafe_plans_are_status_1(self):
        bad = {**GOOD, 'panels': [{**PANEL, 'blocks_egress': True}]}
        printed = json.dumps(plan(panels=bad['panels']))
        for report in self.json_all([('plan', '--plan-json', self.file(bad)), ('audit', '--plan-json', self.file(bad)),
                                     ('audit', '--plan-json', self.file(printed)), ('audit', '--plan-json', '[]'),
                                     ('audit', '--plan-json', '{}'), ('audit', '--plan-json', '{"panels": NaN}')], 1):
            self.assertEqual((report['ok'], report['verdict'], report['applied']), (False, 'fail', False))
        text = self.run_all([('audit', '--plan-json', self.file(bad))], 1)[0][0]
        self.assertIn('Verdict: FAIL', text)
        self.assertIn('Violation: panels[0]: blocks an exit.', text)

    def test_a_printed_plan_can_be_audited(self):
        printed = self.run_all([('plan', '--plan-json', self.file(GOOD), '--json')])[0][0]
        self.assertEqual(self.json_all([('audit', '--plan-json', self.file(printed))])[0]['verdict'], 'pass')

    def test_unreadable_files_are_status_1(self):
        cases = [(('audit', '--plan-json', self.directory / 'gone.json'), 'file_unreadable'),
                 (('audit', '--plan-json', self.directory), 'file_unreadable'),
                 (('plan', '--plan-json', self.file('not JSON')), 'invalid_file'),
                 ((*self.ROOM, '--panels-json', self.file('[' * 100_000)), 'invalid_file')]
        for (_, code), report in zip(cases, self.json_all([argv for argv, _ in cases], 1)):
            self.assertEqual((report['ok'], report['error']['code']), (False, code))
        out, err = self.run_all([cases[0][0]], 1)[0]
        self.assertEqual(out, '')
        self.assertIn('[file_unreadable]', err)

    def test_refused_values_are_status_2(self):
        cases = (
            (('porous', '--preset', 'mineral_wool_45kg'), 'missing_parameter'),
            (('porous', '--thickness-mm', 50), 'invalid_argument'),
            ((*self.POROUS, '--flow-resistivity', 14_000), 'invalid_argument'),
            ((*self.POROUS, '--air-gap-mm', 'nan'), 'invalid_argument'),
            ((*self.POROUS, '--frequency-hz', 'inf'), 'invalid_argument'),
            (('trap', '--target-hz', 10), 'invalid_argument'),
            (('trap', '--target-hz', 20), 'no_solution'),
            (('trap', '--target-hz', 60, '--perforation-pct', 1), 'invalid_argument'),
            (('plan',), 'missing_parameter'),
            (('plan', '--room', 6, 5, 0), 'invalid_argument'),
            ((*self.ROOM, '--panels-json', '{}'), 'invalid_argument'),
            ((*self.ROOM, '--panels-json', '[{"thickness_mm": true}]'), 'invalid_argument'),
            ((*self.ROOM, '--traps-json', '[{'), 'invalid_json'),
            (('plan', '--plan-json', '{"extra": 1}'), 'invalid_argument'),
            (('audit', '--plan-json', '{'), 'invalid_json'))
        for (argv, code), report in zip(cases, self.json_all([argv for argv, _ in cases], 2)):
            with self.subTest(argv):
                self.assertEqual((report['ok'], report['error']['code']), (False, code))
                self.assertTrue(report['error']['message'])
        out, err = self.run_all([('trap', '--target-hz', 10)], 2)[0]
        self.assertEqual(out, '')
        self.assertIn('garage-audio treatment trap: target_hz', err)
        self.assertIn('[invalid_argument]', err)

    def test_usage_errors_are_status_2(self):
        for out, err in self.run_all([(), ('apply',), ('audit',), ('trap',), ('porous', '--preset', 'other'),
                                      ('porous', '--thick', 50), ('plan', '--room', 6, 5),
                                      ('trap', '--target-hz', 'x')], 2):
            self.assertEqual(out, '')
            self.assertIn('usage:', err)

    def test_choices_match_the_module(self):
        helps = [' '.join(out.split()) for out, _ in self.run_all([
            ('porous', '--help'), ('trap', '--help'), ('plan', '--help')])]
        for text, names in zip(helps, (tp.MATERIAL_PRESETS, tp.TRAP_TYPES, tp.SURFACE_PRESETS)):
            self.assertIn('{' + ','.join(names) + '}', text)


# ---- agent harness -------------------------------------------------------------------------------
REQUIRED = {'treatment.porous': ['thickness_mm'], 'treatment.plan': ['room_dimensions_m'], 'treatment.audit': ['plan']}
OPTIONAL = {
    'treatment.porous': ['preset', 'flow_resistivity_pa_s_m2', 'air_gap_mm', 'frequencies_hz'],
    'treatment.plan': ['baseline_rt60_s', 'target_rt60_s', 'surface_preset', 'panels', 'bass_traps', 'target_mode_hz'],
    'treatment.audit': []}
# The result keys that API_CONTRACT.md documents.
RESULTS = {
    'treatment.porous': 'applied,schema_version,ok,verdict,inputs,material,model,quarter_wave_hz,nrc,octave_bands,'
                        'absorption,checks,violations,warnings,recommendations',
    'treatment.plan': 'applied,schema_version,ok,verdict,inputs,room,rt60,treatment,target,checks,violations,warnings,'
                      'recommendations',
    'treatment.audit': 'applied,schema_version,ok,verdict,checks,violations,warnings,recommendations'}
SLAB = {'thickness_mm': 100, 'preset': 'mineral_wool_45kg'}
ARGUMENTS = {'treatment.porous': SLAB, 'treatment.plan': GOOD, 'treatment.audit': {'plan': GOOD}}


class Harness(Case):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / 'state'
        self.root.mkdir(mode=0o700)
        self.store = Store(self.root)
        self.addCleanup(self.store.close)
        network = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        self.stored = self.files()

    def files(self):
        return sorted((str(path.relative_to(self.root)), path.read_bytes() if path.is_file() else None)
                      for path in self.root.rglob('*'))

    def run_op(self, operation, **args):
        """The result, which is only advice: nothing is applied or stored, and the arguments stay as they are."""
        before = copy.deepcopy(args)
        result = self.consistent(self.store.execute(operation, args, None))
        self.assertEqual(repr(args), repr(before))
        self.assertEqual(self.files(), self.stored)
        self.assertEqual(set(result), set(RESULTS[operation].split(',')))
        return result

    def failure(self, operation, **args):
        """Accepted by the schema and refused by the calculation."""
        with self.subTest(operation=operation, args=str(args)[:200]):
            with self.assertRaises(AgentFailure) as caught:
                self.store.execute(operation, args, None)
            self.assertEqual(caught.exception.code, 'invalid_request')
            self.assertTrue(caught.exception.message)
            self.assertEqual(self.files(), self.stored)

    def invalid(self, operation, **args):
        """Refused by the schema, before any calculation; a caller sees invalid_arguments."""
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('treatment')}, set(REQUIRED))
        contract = (ROOT / 'API_CONTRACT.md').read_text()
        for name, required in REQUIRED.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(sorted(schema['required']), sorted(required))
                self.assertEqual(set(schema['properties']), {*required, *OPTIONAL[name]})
                rows = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                self.assertEqual(len(rows), 1)
                self.assertIn('`{' + RESULTS[name] + '}`', rows[0])

    def test_dispatch(self):
        for name, args in ARGUMENTS.items():
            result = self.run_op(name, **args)
            self.assertEqual(result['verdict'], 'pass')
            self.assertEqual(result, self.run_op(name, **args))
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in REQUIRED[name]:
                self.invalid(name, **without(args, field))
        self.assertEqual(self.run_op('treatment.porous', **SLAB), tp.calculate_porous_absorption(**SLAB))
        self.assertEqual(self.run_op('treatment.plan', **GOOD), tp.plan_room_treatment(**GOOD))

    def test_a_result_survives_json_and_an_audit(self):
        result = json.loads(json.dumps(self.run_op('treatment.plan', **GOOD)))
        self.assertEqual(self.run_op('treatment.audit', plan=result)['verdict'], 'pass')
        result['rt60']['treated_mid_s'] = 0.4
        self.assertEqual(self.run_op('treatment.audit', plan=result)['verdict'], 'fail')

    def test_unsafe_and_unreadable_plans_are_results(self):
        unsafe = {**GOOD, 'panels': [{**PANEL, 'blocks_electrical': True}]}
        self.assertEqual(self.run_op('treatment.plan', **unsafe)['verdict'], 'fail')
        self.assertEqual(self.run_op('treatment.audit', plan=unsafe)['verdict'], 'fail')
        for value in ({}, {'panels': 1}, {**GOOD, 'baseline_rt60_s': NAN}, {**GOOD, 'panels': [{}]},
                      {**GOOD, 'applied': True}):
            self.assertEqual(statuses(self.run_op('treatment.audit', plan=value))['structure'], 'fail')
        for value in (None, [], 'plan', 1, True):
            self.invalid('treatment.audit', plan=value)

    def test_nested_values_refused(self):
        for changes in ({'room_dimensions_m': [6, 5]}, {'room_dimensions_m': {}}, {'room_dimensions_m': [6, 5, 0]},
                        {'room_dimensions_m': {'length_m': 6, 'width_m': 5, 'height_m': True}}, {'panels': [{}]},
                        {'panels': [{**PANEL, 'count': True}]}, {'panels': [{**PANEL, 'thickness_mm': NAN}]},
                        {'panels': [{**PANEL, 'extra': 1}]}, {'bass_traps': [{}]},
                        {'bass_traps': [{**TRAP, 'depth_mm': INF}]}, {'bass_traps': [{**TRAP, 'depth_mm': 10}]}):
            self.failure('treatment.plan', **{**GOOD, **changes})
        self.failure('treatment.porous', thickness_mm=50)
        self.failure('treatment.porous', **SLAB, flow_resistivity_pa_s_m2=14_000)

    def test_schema_violations(self):
        custom = {'thickness_mm': 50, 'flow_resistivity_pa_s_m2': 14_000}
        for name, args, field, low, high in (
                ('treatment.porous', custom, 'thickness_mm', 5, 600),
                ('treatment.porous', custom, 'flow_resistivity_pa_s_m2', 1000, 200_000),
                ('treatment.porous', custom, 'air_gap_mm', 0, 1000),
                ('treatment.plan', GOOD, 'baseline_rt60_s', 0.1, 15), ('treatment.plan', GOOD, 'target_rt60_s', 0.1, 5),
                ('treatment.plan', without(GOOD, 'bass_traps'), 'target_mode_hz', 20, 300)):
            for value in (low - 1e-6, high + 1e-6, True, '1', None, [], NAN, INF, -INF, HUGE):
                self.invalid(name, **{**args, field: value})
            for value in (low, high):
                if (field, value) != ('baseline_rt60_s', low):  # possible, but not for every room
                    self.run_op(name, **{**args, field: value})
        for value in ([], [100] * 65, 100, [True], ['100'], [NAN], [19], [20_001], None):
            self.invalid('treatment.porous', **SLAB, frequencies_hz=value)
        for value in ('other', None, 1, ['mineral_wool_45kg']):
            self.invalid('treatment.porous', thickness_mm=50, preset=value)
        for changes in ({'room_dimensions_m': 6}, {'room_dimensions_m': None}, {'room_dimensions_m': [6, 5, '2.7']},
                        {'room_dimensions_m': [6, 5, True]}, {'panels': PANEL}, {'panels': None}, {'panels': [1]},
                        {'panels': [PANEL] * 33}, {'bass_traps': TRAP}, {'bass_traps': [TRAP] * 33},
                        {'surface_preset': 'other'}, {'surface_preset': None}):
            self.invalid('treatment.plan', **{**GOOD, **changes})

    def test_an_applied_result_is_never_returned(self):
        with mock.patch.object(tp, 'plan_room_treatment', return_value={'applied': True}), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute('treatment.plan', copy.deepcopy(GOOD), None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_nested_payloads_are_flat_in_the_schema(self):
        properties = OPERATION_SCHEMAS['treatment.plan']['properties']
        for name in ('panels', 'bass_traps'):
            self.assertEqual(properties[name], {'type': 'array', 'items': {'type': 'object'}, 'minItems': 0,
                                                'maxItems': 32})
        self.assertEqual(OPERATION_SCHEMAS['treatment.audit']['properties']['plan'], {'type': 'object'})
        for name in REQUIRED:
            self.assertLess(len(json.dumps(OPERATION_SCHEMAS[name])), 2000)

    def test_schemas_are_fast(self):
        largest = {**GOOD, 'panels': [PANEL] * 32, 'bass_traps': [TRAP] * 32}
        for name, args in {**ARGUMENTS, 'treatment.plan': largest, 'treatment.audit': {'plan': largest}}.items():
            with self.subTest(name):
                schema, begun = OPERATION_SCHEMAS[name], time.process_time()
                for _ in range(200):
                    validate(schema, args)
                # Usually far below 0.2 s. CPU time, and a wide margin, because the machine may be busy.
                self.assertLess(time.process_time() - begun, 5)

    @unittest.skipIf(jsonschema is None, 'jsonschema is not installed')
    def test_jsonschema_agrees_with_the_validator_in_the_tree(self):
        cases = [(name, args) for name, args in ARGUMENTS.items()]
        cases += [('treatment.porous', {**SLAB, **changes}) for changes in (
            {'thickness_mm': 4}, {'thickness_mm': True}, {'preset': 'other'}, {'frequencies_hz': []}, {'extra': 1})]
        cases += [('treatment.plan', {**GOOD, **changes}) for changes in (
            {'room_dimensions_m': {}}, {'room_dimensions_m': 6}, {'panels': [1]}, {'panels': [PANEL] * 33},
            {'panels': []}, {'target_mode_hz': 19}, {'surface_preset': None})]
        cases += [('treatment.audit', {}), ('treatment.audit', {'plan': []}), ('treatment.audit', {'plan': {}})]
        for name, args in cases:
            with self.subTest(name=name, args=str(args)[:200]):
                try:
                    validate(OPERATION_SCHEMAS[name], args)
                    accepted = True
                except (ValueError, OpsError):
                    accepted = False
                self.assertIs(jsonschema.Draft202012Validator(OPERATION_SCHEMAS[name]).is_valid(args), accepted)


class Repository(unittest.TestCase):
    PAGE = ROOT / 'docs/treatment-planner.md'
    # What the page does not show yet: {example: {the text before it: a warning that is there now too}}.
    ADDED_WARNINGS = {'treatment.audit': {
        None: 'The plan does not state for everything whether it is near a heat source.',
        'panels[0]: the material is not fire-rated.': 'panels[0]: it is not stated whether this material without a known '
                                                      'fire rating is near a heat source.'}}

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(), re.MULTILINE)
        self.assertEqual(names.count(Path(__file__).name), 1)

    def test_the_examples_in_the_documentation(self):
        """Every JSON example that is followed by a result gives that result, as far as it is shown."""
        examples = re.findall(r'<!-- example: (treatment\.\w+) -->\n+```json\n(.*?)```.*?```json\n(.*?)```',
                              self.PAGE.read_text(), re.DOTALL)
        self.assertEqual([name for name, *_ in examples], list(REQUIRED))
        with tempfile.TemporaryDirectory(prefix='garage-automation-') as root:
            store = Store(Path(root).resolve())
            self.addCleanup(store.close)
            for name, args, shown in examples:
                with self.subTest(name):
                    shown = json.loads(shown)
                    for before, text in self.ADDED_WARNINGS.get(name, {}).items():
                        if text not in shown['warnings']:
                            shown['warnings'].insert(0 if before is None else shown['warnings'].index(before) + 1, text)
                    self.contains(store.execute(name, json.loads(args), None), shown)

    def contains(self, result, shown):
        if isinstance(shown, dict):
            for key, value in shown.items():
                self.contains(result[key], value)
        else:
            self.assertEqual(result, shown)

    def test_the_presets_in_the_documentation(self):
        rows = re.findall(r'^\| `(\w+)` \| ([\d ]+) \| (\d+) to (\d+) mm \| (Yes|\*\*No\*\*) \|', self.PAGE.read_text(),
                          re.MULTILINE)
        self.assertEqual(
            {name: (int(flow.replace(' ', '')), (int(low), int(high)), fire == 'Yes')
             for name, flow, low, high, fire in rows},
            {name: (preset['flow_resistivity_pa_s_m2'], preset['recommended_thickness_mm'], preset['fire_rated'])
             for name, preset in tp.MATERIAL_PRESETS.items()})

    def test_the_links_in_the_documentation(self):
        text = self.PAGE.read_text()
        anchors = {re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
                   for title in re.findall(r'^#+ (.+)$', text, re.MULTILINE)}
        for target in re.findall(r'\]\(([^)]+)\)', text):
            path, _, anchor = target.partition('#')
            with self.subTest(target):
                self.assertTrue((self.PAGE.parent / path).is_file() if path else anchor in anchors)


if __name__ == '__main__':
    unittest.main()
