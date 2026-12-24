"""Ops MCP room treatment and acoustic panel tools, through ``tools.call``.

Synthetic only: the fakes of tests/fixtures/ops_mcp/fakes.py stand in for CamillaDSP, Music Assistant and the dashboard.
Nothing here opens a sound device or a network socket. tests/treatment_planner.py tests the engine. Run it with
PYTHONPATH=. python3 -B tests/ops_mcp_treatment.py.
"""
import ast
import copy
import importlib.util
import inspect
import json
import math
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import treatment_planner as tp
from garage_audio.capability_registry import REGISTRY
from garage_audio.ops_mcp import discovery, tools, treatment_ops
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import check_schema, validate

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

POROUS, PLAN, AUDIT = NAMES = ('treatment_porous', 'treatment_plan', 'treatment_audit')
FIELDS = {POROUS: set(inspect.signature(tp.calculate_porous_absorption).parameters),
          PLAN: set(inspect.signature(tp.plan_room_treatment).parameters), AUDIT: {'plan'}}
REQUIRED = {POROUS: ['thickness_mm'], PLAN: ['room_dimensions_m'], AUDIT: ['plan']}
RESULTS = {POROUS: 'porous', PLAN: 'plan', AUDIT: 'audit'}
ENGINE = {POROUS: 'calculate_porous_absorption', PLAN: 'plan_room_treatment', AUDIT: 'audit_treatment_plan'}
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (True, False, NAN, INF, -INF, '8', [8], {}, 10 ** 400)  # None is "not known" inside the open objects

WOOL = 'mineral_wool_45kg'
CLEAR = {'blocks_egress': False, 'blocks_ventilation': False, 'blocks_electrical': False}
PANEL = {'preset': WOOL, 'thickness_mm': 100, 'air_gap_mm': 100, 'width_m': 0.6, 'height_m': 1.2, 'count': 8,
         'near_heat_source': False, **CLEAR}
TRAP = {'trap_type': 'membrane', 'target_hz': 57, 'depth_mm': 150, 'area_m2': 1, 'count': 4, 'fire_rated': True,
        'near_heat_source': False, **CLEAR}
HELMHOLTZ = {'trap_type': 'helmholtz', 'target_hz': 80, 'perforation_pct': 1, 'hole_diameter_mm': 6, 'panel_thickness_mm': 12,
             'area_m2': 1, 'fire_rated': True, 'near_heat_source': False, **CLEAR}
ROOM = [6, 5, 2.6]
ROOM_OBJECT = {'length_m': 6, 'width_m': 5, 'height_m': 2.6}
SYSTEM = {'room_dimensions_m': ROOM, 'surface_preset': 'drywall_workshop', 'baseline_rt60_s': 1.2, 'target_rt60_s': 0.6,
          'panels': [PANEL], 'bass_traps': [TRAP], 'target_mode_hz': 57}
BLOCKED = {**SYSTEM, 'panels': [{**PANEL, 'blocks_egress': True}]}
VALID = {POROUS: {'preset': WOOL, 'thickness_mm': 100}, PLAN: SYSTEM, AUDIT: {'plan': SYSTEM}}


def replaced(value, path, new):
    """A deep copy with the value at ``path`` replaced."""
    value = copy.deepcopy(value)
    target = value
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = new
    return value


def without(value, *names):
    return {key: item for key, item in value.items() if key not in names}


def nested(depth):
    leaf = 0
    for _ in range(depth):
        leaf = {'a': leaf}
    return leaf


class Case(unittest.TestCase):
    MODES = (('local', None, None), ('local, read-only', fakes.READ_ONLY, None), ('worker', None, fakes.FakeWorker),
             ('worker, read-only', fakes.READ_ONLY, fakes.FakeWorker))

    def servers(self):
        """The server in both modes, with and without write access."""
        for name, overrides, worker in self.MODES:
            with self.subTest(server=name):
                yield fakes.Harness(self, overrides, worker=worker() if worker else None)

    def silent(self, h):
        """Nothing was contacted and nothing was stored."""
        self.assertEqual((h.camilla.events, h.ma.calls, h.system.actions), ([], [], []))
        self.assertEqual(getattr(h.worker, 'calls', []), [])
        self.assertFalse(h.state_dir.exists())

    def nothing_applied(self, value):
        """No mark is anything but False, wherever it occurs, and the whole result is strict JSON."""
        json.dumps(value, allow_nan=False)
        stack = [value]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                for mark in ('applied', 'live_sound_changed'):
                    self.assertIs(item.get(mark, False), False)
                stack.extend(item.values())
            elif isinstance(item, (list, tuple)):
                stack.extend(item)

    def call(self, tool, h=None, **args):
        h, before = h or fakes.Harness(self, fakes.READ_ONLY), repr(args)  # repr: NaN is not equal to itself
        result = tools.call(h.ctx, tool, args)
        self.assertEqual(repr(args), before)
        self.assertEqual(set(result), {'ok', 'safe', RESULTS[tool], 'applied', 'playback_started', 'live_sound_changed'})
        self.assertIs(result['ok'], True)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        self.assertIs(result[RESULTS[tool]]['applied'], False)
        self.assertIs(result['safe'], result[RESULTS[tool]]['verdict'] != 'fail')
        self.assertIs(result['safe'], result[RESULTS[tool]]['ok'])
        self.nothing_applied(result)
        self.silent(h)
        return result

    def refused(self, tool, code='invalid_argument', **args):
        h, before = fakes.Harness(self, fakes.READ_ONLY), repr(args)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, tool, args)
        self.assertEqual(repr(args), before)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        json.dumps(caught.exception.payload(), allow_nan=False)
        self.silent(h)
        return caught.exception

    def porous(self, **args):
        return self.call(POROUS, **args)['porous']

    def plan(self, **args):
        return self.call(PLAN, **{'room_dimensions_m': ROOM, **args})['plan']

    def unsafe(self, plan):
        """The audit returns the plan as a structured failure."""
        result = self.call(AUDIT, plan=plan)
        report = result['audit']
        self.assertEqual((result['safe'], report['ok'], report['verdict']), (False, False, 'fail'))
        self.assertTrue(report['violations'] and report['recommendations'])
        self.assertEqual([check['name'] for check in report['checks']], list(tp.CHECKS))
        self.assertIn('fail', {check['status'] for check in report['checks']})
        return report


class Porous(Case):
    def test_same_result_as_the_engine(self):
        for args in (VALID[POROUS], {'thickness_mm': 50, 'flow_resistivity_pa_s_m2': 14_000}, {
                **VALID[POROUS], 'air_gap_mm': 50, 'frequencies_hz': [63, 125.5]}):
            with self.subTest(args=args):
                self.assertEqual(self.porous(**args), tp.calculate_porous_absorption(**args))

    def test_every_preset(self):
        for name, preset in tp.MATERIAL_PRESETS.items():
            with self.subTest(name=name):
                report = self.porous(thickness_mm=100, preset=name)
                self.assertEqual(report['inputs']['flow_resistivity_pa_s_m2'], preset['flow_resistivity_pa_s_m2'])
                self.assertEqual(report['material']['fire_rated'], preset['fire_rated'])

    def test_a_flow_resistivity_gives_the_same_as_its_preset(self):
        own = self.porous(thickness_mm=100, flow_resistivity_pa_s_m2=14_000)
        self.assertIsNone(own['material'])
        self.assertEqual(own['absorption'], self.porous(**VALID[POROUS])['absorption'])

    def test_an_air_gap_helps_the_bass(self):
        flat, spaced = (self.porous(thickness_mm=50, preset=WOOL, air_gap_mm=gap) for gap in (0, 100))
        self.assertEqual(flat, self.porous(thickness_mm=50, preset=WOOL))
        self.assertLess(spaced['quarter_wave_hz'], flat['quarter_wave_hz'])
        self.assertGreater(spaced['octave_bands'][1]['alpha_random'], flat['octave_bands'][1]['alpha_random'])

    def test_frequencies(self):
        self.assertEqual([row['frequency_hz'] for row in self.porous(**VALID[POROUS])['absorption']], list(tp.THIRD_OCTAVES_HZ))
        rows = self.porous(**VALID[POROUS], frequencies_hz=[20, 1000, 20_000])['absorption']
        self.assertEqual([row['frequency_hz'] for row in rows], [20, 1000, 20_000])
        self.assertTrue(all(0 <= row[name] <= 1 for row in rows for name in ('alpha_normal', 'alpha_random')))
        for bad in ([], [100] * 65, [19.9], [20_001], [100, None], None, 100, '100', {}, *([value] for value in NOT_NUMBERS)):
            with self.subTest(bad=repr(bad)[:40]):
                self.assertIn('frequencies_hz', self.refused(POROUS, **VALID[POROUS], frequencies_hz=bad).message)

    def test_an_unusual_thickness_is_a_warning(self):
        result = self.call(POROUS, preset=WOOL, thickness_mm=10)
        self.assertEqual((result['safe'], result['porous']['verdict']), (True, 'warn'))
        self.assertTrue(result['porous']['warnings'])

    def test_exactly_one_material(self):
        for more in ({}, {'preset': WOOL, 'flow_resistivity_pa_s_m2': 14_000}):
            self.assertIn('material', self.refused(POROUS, thickness_mm=100, **more).message)

    def test_wrong_values(self):
        cases = {'thickness_mm': (VALID[POROUS], (4.9, 601)), 'air_gap_mm': (VALID[POROUS], (-0.1, 1001)),
                 'flow_resistivity_pa_s_m2': ({'thickness_mm': 100}, (999, 200_001))}
        for name, (args, values) in cases.items():
            for value in (*values, None, *NOT_NUMBERS):
                with self.subTest(name=name, value=repr(value)[:20]):
                    self.assertIn(name, self.refused(POROUS, **{**args, name: value}).message)
        for value in (None, '', 'wool', 5, True, [], [WOOL]):
            with self.subTest(preset=value):
                self.assertIn('preset', self.refused(POROUS, thickness_mm=100, preset=value).message)


class Plan(Case):
    def test_same_result_as_the_engine(self):
        for args in ({'room_dimensions_m': ROOM}, SYSTEM, BLOCKED, {**SYSTEM, 'panels': [], 'bass_traps': [HELMHOLTZ, TRAP]},
                     {'room_dimensions_m': ROOM_OBJECT, 'panels': [{**PANEL, 'name': 'side', 'fire_rated': None}]}):
            with self.subTest(args=str(args)[:80]):
                self.assertEqual(self.plan(**args), tp.plan_room_treatment(**args))

    def test_every_option_reaches_the_engine(self):
        self.assertEqual({*treatment_ops.PLAN_OPTIONS, 'room_dimensions_m'}, FIELDS[PLAN])
        self.assertEqual({*treatment_ops.POROUS_OPTIONS, 'thickness_mm'}, FIELDS[POROUS])
        self.assertEqual(set(SYSTEM), FIELDS[PLAN])
        self.assertEqual(self.plan(**SYSTEM)['inputs'], {**SYSTEM, 'room_dimensions_m': ROOM_OBJECT})

    def test_both_forms_of_the_room(self):
        self.assertEqual(self.plan(room_dimensions_m=ROOM), self.plan(room_dimensions_m=ROOM_OBJECT))
        self.assertAlmostEqual(self.plan()['room']['volume_m3'], 78)

    def test_treatment_shortens_the_rt60(self):
        rt60 = self.plan(**SYSTEM)['rt60']
        self.assertEqual((rt60['baseline_source'], rt60['baseline_mid_s']), ('given', 1.2))
        self.assertLess(rt60['treated_mid_s'], 1.2)
        for row in rt60['bands'][2:]:  # below 250 Hz drywall itself absorbs, and what a panel covers no longer does
            for model in ('sabine', 'eyring'):
                self.assertLess(row[f'treated_{model}_s'], row[f'baseline_{model}_s'])
        bare = self.plan()['rt60']
        self.assertEqual((bare['baseline_source'], bare['treated_mid_s']), ('surface_preset', bare['baseline_mid_s']))

    def test_target_rt60(self):
        self.assertEqual(self.plan()['target'], {'rt60_s': None, 'met': None, 'needed_extra_absorption_m2': None})
        missed = self.plan(target_rt60_s=0.3)
        self.assertIs(missed['target']['met'], False)
        self.assertGreater(missed['target']['needed_extra_absorption_m2'], 0)
        self.assertEqual(missed['verdict'], 'warn')
        self.assertIs(self.plan(target_rt60_s=missed['rt60']['treated_mid_s'])['target']['met'], True)

    def test_bass_traps(self):
        membrane, helmholtz = self.plan(bass_traps=[TRAP, HELMHOLTZ])['treatment']['bass_traps']
        self.assertEqual((membrane['solved_for'], helmholtz['solved_for']), ('panel_mass_kg_m2', 'depth_mm'))
        self.assertAlmostEqual(membrane['resonance_hz'], 57, places=2)
        self.assertAlmostEqual(helmholtz['resonance_hz'], 80, places=2)
        trap = self.plan(bass_traps=[without(TRAP, 'target_hz')], target_mode_hz=57)
        self.assertEqual(trap['treatment']['bass_traps'][0]['target_hz'], 57)
        self.assertIn('target_hz', self.refused(PLAN, room_dimensions_m=ROOM, bass_traps=[without(TRAP, 'target_hz')]).message)

    def test_a_trap_without_a_solution(self):
        error = self.refused(PLAN, room_dimensions_m=ROOM, bass_traps=[{**TRAP, 'target_hz': 20, 'depth_mm': 10}])
        self.assertEqual(error.details, {'reason': 'no_solution'})
        self.assertIn('bass_traps[0].panel_mass_kg_m2', error.message)

    def test_an_unsafe_treatment_is_a_result(self):
        for name, panel in (('exit', {'blocks_egress': True}), ('vent', {'blocks_ventilation': True}),
                            ('electrical', {'blocks_electrical': True}), ('heat', {
                                'preset': 'recycled_cotton_40kg', 'near_heat_source': True}), ('covers', {'count': 500})):
            with self.subTest(name=name):
                result = self.call(PLAN, room_dimensions_m=ROOM, panels=[{**PANEL, **panel}])
                self.assertEqual((result['safe'], result['plan']['verdict']), (False, 'fail'))
                self.assertIn(name, ' '.join(result['plan']['violations']))

    def test_unstated_clearance_is_never_passed(self):
        checks = {check['name']: check for check in self.plan(panels=[without(PANEL, *CLEAR)])['checks']}
        self.assertEqual(checks['clearance']['status'], 'skipped')
        self.assertEqual({check['name']: check for check in self.plan(panels=[PANEL])['checks']}['clearance']['status'], 'pass')

    def test_wrong_rooms(self):
        for bad in (None, 5, True, 'big', [], [6, 5], [6, 5, 2.6, 1], [6, 5, True], [6, 5, None], [6, 5, '2'], [6, 5, 0.9],
                    [51, 5, 2.6], [6, 5, NAN], [6, 5, INF], [ROOM], {}, without(ROOM_OBJECT, 'height_m'),
                    {**ROOM_OBJECT, 'depth_m': 3}, *({**ROOM_OBJECT, 'width_m': value} for value in (None, 0, *NOT_NUMBERS))):
            with self.subTest(bad=repr(bad)[:60]):
                self.assertIn('room_dimensions_m', self.refused(PLAN, room_dimensions_m=bad).message)

    def test_wrong_top_level_values(self):
        for name, values in {'baseline_rt60_s': (0, 15.1), 'target_rt60_s': (0, 5.1), 'target_mode_hz': (19, 301)}.items():
            for value in (*values, None, *NOT_NUMBERS):
                with self.subTest(name=name, value=repr(value)[:20]):
                    self.assertIn(name, self.refused(PLAN, **{**SYSTEM, name: value}).message)
        for value in (None, '', 'marble', 5, True, []):
            self.assertIn('surface_preset', self.refused(PLAN, **{**SYSTEM, 'surface_preset': value}).message)

    def test_wrong_types_of_the_lists(self):
        for name, entry in (('panels', PANEL), ('bass_traps', TRAP)):
            for value in (None, {}, entry, 'thick', 5, True, [None], [5], ['a'], [[entry]], [True], [entry] * 33):
                with self.subTest(name=name, value=repr(value)[:40]):
                    self.assertIn(name, self.refused(PLAN, **{**SYSTEM, name: value}).message)

    def test_unknown_inner_fields(self):
        for name, entry in (('panels', PANEL), ('bass_traps', TRAP)):
            for field, value in (('foo', 1), ('foo', None), ('applied', False), ('gain_db', 3), ('x' * 10_000, 1)):
                with self.subTest(name=name, field=field[:10]):
                    error = self.refused(PLAN, **{**SYSTEM, name: [entry, {**entry, field: value}]})
                    self.assertTrue(error.message.startswith(f'{name}[1]: has an unknown field'), error.message)
                    self.assertLess(len(error.message), 500)
        self.refused(PLAN, **{**SYSTEM, 'panels': [{**PANEL, 'trap_type': 'membrane'}]})
        self.assertIn('is not for a membrane trap', self.refused(
            PLAN, **{**SYSTEM, 'bass_traps': [{**TRAP, 'perforation_pct': 1}]}).message)

    def test_inner_values(self):
        flags = ('fire_rated', 'near_heat_source', *CLEAR)
        sized = {**without(PANEL, 'width_m', 'height_m'), 'area_m2': 1}
        own = {**without(PANEL, 'preset'), 'flow_resistivity_pa_s_m2': 14_000}
        cases = [('panels', PANEL, field) for field in ('thickness_mm', 'air_gap_mm', 'width_m', 'height_m', 'count')]
        cases += [('panels', sized, 'area_m2'), ('panels', own, 'flow_resistivity_pa_s_m2')]
        cases += [('bass_traps', TRAP, field) for field in ('target_hz', 'depth_mm', 'panel_mass_kg_m2', 'area_m2', 'count')]
        cases += [('bass_traps', HELMHOLTZ, field) for field in ('perforation_pct', 'hole_diameter_mm', 'panel_thickness_mm')]
        cases = [(*case, (*NOT_NUMBERS, -1, 1e9)) for case in cases]
        cases += [(name, entry, flag, (0, 1, 'yes', NAN, [], {})) for name, entry in (('panels', PANEL), ('bass_traps', TRAP))
                  for flag in flags]
        cases += [(name, entry, field, ('', 5, True, NAN, [], {})) for name, entry, field in (
            ('panels', PANEL, 'preset'), ('panels', PANEL, 'placement'), ('panels', PANEL, 'name'),
            ('bass_traps', TRAP, 'trap_type'), ('bass_traps', TRAP, 'placement'), ('bass_traps', TRAP, 'name'))]
        self.assertEqual({field for name, _, field, _ in cases if name == 'panels'}, set(tp.PANEL_FIELDS))
        self.assertEqual({field for name, _, field, _ in cases if name == 'bass_traps'}
                         | {'width_m', 'height_m'}, set(tp.TRAP_FIELDS))
        for name, entry, field, values in cases:
            for value in values:
                with self.subTest(name=name, field=field, value=repr(value)[:20]):
                    error = self.refused(PLAN, **{**SYSTEM, name: [{**entry, field: value}]})
                    self.assertTrue(error.message.startswith(f'{name}[0].{field}: '), error.message)

    def test_missing_inner_fields(self):
        for field, broken in (('thickness_mm', without(PANEL, 'thickness_mm')), ('material', without(PANEL, 'preset')),
                              ('area_m2', without(PANEL, 'width_m')), ('area_m2', {**PANEL, 'area_m2': 1}),
                              ('area_m2', without(PANEL, 'width_m', 'height_m'))):
            with self.subTest(field=field):
                self.assertIn(field, self.refused(PLAN, room_dimensions_m=ROOM, panels=[broken]).message)
        self.assertIn('area_m2', self.refused(PLAN, room_dimensions_m=ROOM, bass_traps=[without(TRAP, 'area_m2')]).message)


class Audit(Case):
    def test_same_result_as_the_engine(self):
        report = self.plan(**SYSTEM)
        for plan in (SYSTEM, report, json.loads(json.dumps(report)), report['inputs'], BLOCKED, {**SYSTEM, 'applied': False}, {}):
            with self.subTest(plan=str(plan)[:60]):
                self.assertEqual(self.call(AUDIT, plan=plan)['audit'], tp.audit_treatment_plan(plan))

    def test_every_form_of_a_safe_plan(self):
        report = self.plan(**SYSTEM)
        for plan in (SYSTEM, report, json.loads(json.dumps(report)), report['inputs']):
            result = self.call(AUDIT, plan=plan)
            self.assertEqual((result['safe'], result['audit']['violations']), (True, []))
            self.assertEqual(result['audit']['checks'][0]['status'], 'pass')

    def test_a_plan_that_leaves_things_open_is_a_warning(self):
        audit = self.call(AUDIT, plan={'room_dimensions_m': ROOM, 'panels': [without(PANEL, *CLEAR)]})
        self.assertEqual((audit['safe'], audit['audit']['verdict'], audit['audit']['checks'][0]['status']),
                         (True, 'warn', 'warn'))

    def test_an_unstated_heat_source_is_a_warning(self):
        for preset, status in ((WOOL, 'pass'), ('recycled_cotton_40kg', 'warn')):
            panel = {**without(PANEL, 'near_heat_source'), 'preset': preset}
            audit = self.call(AUDIT, plan={**SYSTEM, 'panels': [panel]})['audit']
            checks = {check['name']: check for check in audit['checks']}
            self.assertEqual((checks['structure']['status'], checks['fire_safety']['status']), ('warn', status))
            self.assertIn('near a heat source', checks['structure']['message'])

    def test_a_blocked_exit_fails_whatever_the_plan_claims(self):
        report = self.plan(**BLOCKED)
        for plan in (BLOCKED, report, {**report, 'ok': True, 'verdict': 'pass', 'violations': [], 'checks': []}):
            self.assertIn('blocks an exit', ' '.join(self.unsafe(plan)['violations']))

    def test_tampered_results(self):
        report = self.plan(**SYSTEM)
        for path, bad in ((('applied',), True), (('applied',), None), (('applied',), 0), (('schema_version',), 2),
                          (('rt60', 'treated_mid_s'), 0.6), (('rt60', 'bands', 0, 'treated_eyring_s'), NAN),
                          (('treatment', 'coverage_pct'), 1), (('room', 'volume_m3'), 500), (('target', 'met'), 'yes'),
                          (('target',), None), (('inputs', 'panels', 0, 'count'), 9), (('inputs',), None),
                          (('inputs', 'extra'), 1), (('extra',), 1), (('live_sound_changed',), True)):
            with self.subTest(path=path, bad=bad):
                self.unsafe(replaced(report, path, bad))

    def test_unreadable_plans_are_results(self):
        cases = [{}, {'a': 1}, {'plan': SYSTEM}, {'inputs': []}, {'inputs': {}}, {'room_dimensions_m': ROOM},
                 without(SYSTEM, 'room_dimensions_m'), {**SYSTEM, 'panels': [], 'bass_traps': []}, {**SYSTEM, 'gain_db': 3},
                 {**SYSTEM, 'applied': True}, {**SYSTEM, 'panels': {}}, {**SYSTEM, 'panels': [[]]}, {**SYSTEM, 'bass_traps': 'a'},
                 {**SYSTEM, 'surface_preset': ['x']}, {**SYSTEM, 'panels': [{**PANEL, 'foo': 1}]}, {'a': [0] * 100_001},
                 nested(5000), {**SYSTEM, 'room_dimensions_m': nested(5000)}, {**SYSTEM, 'panels': [nested(5000)]},
                 {**SYSTEM, 'panels': [{**PANEL, 'name': nested(5000)}]}, {**self.plan(**SYSTEM), 'room': nested(5000)},
                 self.call(PLAN, **SYSTEM)]
        cases += [replaced(SYSTEM, path, bad) for bad in NOT_NUMBERS for path in (
            ('room_dimensions_m', 0), ('panels', 0, 'thickness_mm'), ('bass_traps', 0, 'target_hz'), ('target_rt60_s',))]
        for index, plan in enumerate(cases):
            with self.subTest(index=index):
                self.unsafe(plan)

    def test_an_engine_that_raises_is_a_failure(self):
        for error in (RuntimeError('private text'), RecursionError(), tp.TreatmentPlannerError('x')):
            with self.subTest(error=error), mock.patch.object(tp, 'audit_treatment_plan', side_effect=error):
                report = self.unsafe(SYSTEM)
                self.assertNotIn('private text', json.dumps(report))
                self.assertEqual(set(report), set(tp._report(tp._Findings())))
                self.assertEqual([check['status'] for check in report['checks']],
                                 ['fail', *['skipped'] * (len(tp.CHECKS) - 1)])

    def test_a_plan_that_is_no_object(self):
        for plan in (None, [], [SYSTEM], 'plan', 5, True, NAN):
            self.assertIn('plan', self.refused(AUDIT, plan=plan).message)


class Tools(Case):
    def test_every_tool_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in NAMES:
                with self.subTest(name=name):
                    self.assertIs(listed[name]['enabled'], True)
                    self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                    self.assertIs(listed[name]['annotations']['destructiveHint'], False)
                    self.assertIs(self.call(name, h, **VALID[name])['safe'], True)

    def test_missing_and_unknown_fields(self):
        for name in NAMES:
            for field in REQUIRED[name]:
                with self.subTest(name=name, missing=field):
                    self.assertIn(field, self.refused(name, **without(VALID[name], field)).message)
            for field in ('apply', 'applied', 'path', 'playback', 'gain_db'):
                with self.subTest(name=name, field=field):
                    self.assertIn(field, self.refused(name, **VALID[name], **{field: True}).message)

    def test_the_codes_of_the_engine(self):
        for code, details in (('invalid_argument', {}), ('other', {'reason': 'other'})):
            for name in (POROUS, PLAN):
                with self.subTest(name=name, code=code), \
                        mock.patch.object(tp, ENGINE[name], side_effect=tp.TreatmentPlannerError('no', code)):
                    error = self.refused(name, **VALID[name])
                    self.assertEqual((error.message, error.details), ('no', details))

    def test_a_wrong_engine_result_is_not_returned(self):
        for name in NAMES:
            result = getattr(tp, ENGINE[name])(**VALID[name])
            for mark in ('applied', 'live_sound_changed'):
                cases = [{**result, mark: value} for value in (True, None, 0)] + [{**result, 'checks': [{mark: True}]}]
                for bad in cases + ([without(result, mark)] if mark == 'applied' else []):
                    with self.subTest(name=name, mark=mark), mock.patch.object(tp, ENGINE[name], return_value=bad):
                        error = self.refused(name, 'unsafe_parameter', **VALID[name])
                        self.assertEqual(error.details['broken_limits'], [mark])

    def test_registration_and_schemas(self):
        listed, order = {item['name']: item for item in tools.registry()}, list(tools.TOOL_NAMES)
        self.assertEqual((len(tools.TOOLS), len(set(order))), (151, 151))
        first = order.index('enclosure_audit') + 1
        self.assertEqual(tuple(order[first:first + 3]), NAMES)
        for name, fields in FIELDS.items():
            with self.subTest(name=name):
                schema = tools.BY_NAME[name].schema
                check_schema(schema)
                validate(schema, VALID[name])
                for bad in ({}, {**VALID[name], 'extra': 1}, []):
                    with self.assertRaises(OpsError):
                        validate(schema, bad)
                self.assertIs(tools.BY_NAME[name].access, tools.READ)
                self.assertEqual((listed[name]['access'], listed[name]['canonical']), ('read', None))
                self.assertNotIn(name, REGISTRY.names())  # the canonical server and the agent do not have them
                self.assertEqual((set(schema['properties']), schema['required']), (fields, REQUIRED[name]))
                self.assertIs(schema['additionalProperties'], False)
                self.assertTrue(all(item.get('description') for item in schema['properties'].values()))
                self.assertTrue(tools.BY_NAME[name].description.endswith(tools.PLAN_NOTE))

    def test_the_nested_schemas_are_open_and_flat(self):
        """A deep schema here makes tests/schema_validator_reference.py slow; the engine checks the rest."""
        shapes = {(PLAN, 'panels'): {'type': 'array', 'items': {'type': 'object'}},
                  (PLAN, 'bass_traps'): {'type': 'array', 'items': {'type': 'object'}}, (AUDIT, 'plan'): {'type': 'object'},
                  (PLAN, 'room_dimensions_m'): {'anyOf': [{'type': 'object'}, {'type': 'array', 'items': {'type': 'number'}}]}}
        for (name, field), shape in shapes.items():
            self.assertEqual(without(tools.BY_NAME[name].schema['properties'][field], 'description'), shape)
        for name in NAMES:
            self.assertEqual(json.dumps(tools.BY_NAME[name].schema).count('"properties"'), 1)

    def test_the_descriptions_name_every_inner_field(self):
        properties = tools.BY_NAME[PLAN].schema['properties']
        for name, fields in (('panels', tp.PANEL_FIELDS), ('bass_traps', tp.TRAP_FIELDS), ('room_dimensions_m', ROOM_OBJECT)):
            for field in fields:
                self.assertRegex(properties[name]['description'], rf'\b{field}\b')
        self.assertEqual(properties['surface_preset']['enum'], list(tp.SURFACE_PRESETS))
        self.assertEqual(tools.BY_NAME[POROUS].schema['properties']['preset']['enum'], list(tp.MATERIAL_PRESETS))

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            self.assertIn('room treatment and acoustic panels', acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_module_opens_nothing(self):
        nodes = list(ast.walk(ast.parse(Path(treatment_ops.__file__).read_text(encoding='utf-8'))))
        found = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
        found |= {node.module or '' for node in nodes if isinstance(node, ast.ImportFrom)}
        self.assertEqual(found, {'contextlib', '', 'acoustics_ops', 'errors', 'loudness_ops'})
        self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',", (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'), re.M)
        self.assertEqual(names.count(Path(__file__).name), 1)

    def test_the_example_in_the_guide(self):
        """The arguments that the guide shows for a plan work together."""
        page = (ROOT / 'docs/guides/mcp.md').read_text(encoding='utf-8')
        row = next(line for line in page.splitlines() if line.startswith('| `treatment_plan` |'))
        shown = {name: json.loads(value) for name, value in re.findall(r'`(\w+): ([^`]+)`', row)}
        self.assertEqual(set(shown), FIELDS[PLAN])
        self.assertIs(self.call(PLAN, **shown)['safe'], True)


if __name__ == '__main__':
    unittest.main()
