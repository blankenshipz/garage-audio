"""The field and spatial advisor tools of the Ops MCP: blind listening tests, garage climate and shop noise, and
speaker coverage, stereo imaging and phase (the classes with Spatial in their name), and hardware lists, DSP configurations
and level matching (the classes with BomLinter in their name).

The engines have their own tests; here it is the tools: registration, schemas, discovery, results in both modes,
refusals, audits, and that nothing is ever contacted, stored, played or applied. Synthetic data only.
"""
import ast
import cmath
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
from garage_audio import bom_advisor as bom  # noqa: E402
from garage_audio import coverage_advisor as ca  # noqa: E402
from garage_audio import dsp_linter as dl  # noqa: E402
from garage_audio import environment_advisor as ea  # noqa: E402
from garage_audio import imaging_advisor as ia  # noqa: E402
from garage_audio import listening_test_advisor as lt  # noqa: E402
from garage_audio import noise_floor_advisor as nf  # noqa: E402
from garage_audio import phase_advisor as pa  # noqa: E402
from garage_audio import cabling_advisor as cab  # noqa: E402
from garage_audio import maintenance_advisor as ma  # noqa: E402
from garage_audio import profile_diff_advisor as pd  # noqa: E402
from garage_audio import diffuser_advisor as da  # noqa: E402
from garage_audio import passive_crossover_advisor as pc  # noqa: E402
from garage_audio import rack_thermal_advisor as rt  # noqa: E402
from garage_audio.ops_mcp import maintenance_cabling_ops, thermal_xover_diffuser_ops  # noqa: E402
from garage_audio.capability_registry import REGISTRY  # noqa: E402
from garage_audio.ops_mcp import (bom_linter_ops, discovery, field_advisor_ops, spatial_advisor_ops, tools,  # noqa: E402
                                  transport)
from garage_audio.ops_mcp.errors import OpsError  # noqa: E402
from garage_audio.ops_mcp.schema import check_schema, validate  # noqa: E402

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

HAVE_SDK = all(importlib.util.find_spec(name) for name in ('mcp', 'starlette', 'httpx'))
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (None, True, False, NAN, INF, -INF, '8', [], {}, 10 ** 400, -10 ** 400)
NOT_CHOICES = (None, 5, True, [], {}, '', 'other')
NOT_OBJECTS = (None, [], 'plan', 5, True, NAN)

NAMES = ('abx_test_plan', 'abx_test_score', 'abx_test_audit',
         'environment_drift_analyze', 'environment_endurance_assess', 'environment_plan_audit',
         'noise_floor_assess', 'noise_exposure_plan', 'noise_plan_audit')
PLAN, SCORE, ABX_AUDIT, DRIFT, ENDURANCE, ENV_AUDIT, FLOOR, EXPOSURE, NOISE_AUDIT = NAMES
AUDITS = {PLAN: ABX_AUDIT, SCORE: ABX_AUDIT, DRIFT: ENV_AUDIT, ENDURANCE: ENV_AUDIT,
          FLOOR: NOISE_AUDIT, EXPOSURE: NOISE_AUDIT}
RESULTS = {PLAN: 'plan', SCORE: 'evaluation', ABX_AUDIT: 'audit', DRIFT: 'drift', ENDURANCE: 'environment',
           ENV_AUDIT: 'audit', FLOOR: 'noise', EXPOSURE: 'exposure', NOISE_AUDIT: 'audit'}
ENGINE = {PLAN: (lt, 'plan_listening_test'), SCORE: (lt, 'evaluate_listening_results'),
          ABX_AUDIT: (lt, 'audit_listening_test'), DRIFT: (ea, 'compute_air_acoustics'),
          ENDURANCE: (ea, 'evaluate_environment'), ENV_AUDIT: (ea, 'audit_environment_plan'),
          FLOOR: (nf, 'evaluate_noise_floor'), EXPOSURE: (nf, 'compute_session_exposure'),
          NOISE_AUDIT: (nf, 'audit_noise_plan')}
NEEDED = {PLAN: [], SCORE: ['trials'], ABX_AUDIT: ['plan'], DRIFT: [],
          ENDURANCE: ['ambient_temp_c', 'relative_humidity_pct'], ENV_AUDIT: ['plan'], FLOOR: [],
          EXPOSURE: ['segments'], NOISE_AUDIT: ['plan']}
SEASONS = ('winter', 'summer', 'baseline', 'current')
FIELDS = {PLAN: set(inspect.signature(lt.plan_listening_test).parameters),
          SCORE: set(inspect.signature(lt.evaluate_listening_results).parameters),
          DRIFT: {*ea._AIR_FIELDS, *ea._TUNING_FIELDS, *SEASONS}, ENDURANCE: set(ea._ENVIRONMENT_FIELDS),
          FLOOR: set(nf._FLOOR_FIELDS), EXPOSURE: set(nf._SESSION_FIELDS),
          ABX_AUDIT: {'plan'}, ENV_AUDIT: {'plan'}, NOISE_AUDIT: {'plan'}}

CONFIGS = [{'id': 'a', 'label': 'Flat', 'measured_spl_db': 78}, {'id': 'b', 'label': 'New EQ', 'measured_spl_db': 80}]
BANDS = dict(zip(map(str, nf.OCTAVE_BANDS_HZ), (52, 45, 40, 37, 35, 32, 28, 24)))
MILD, WARM = ({'ambient_temp_c': temp, 'relative_humidity_pct': 50} for temp in (12, 28))
FROZEN = {'ambient_temp_c': -30, 'relative_humidity_pct': 50}
WET = {'ambient_temp_c': 22, 'relative_humidity_pct': 70, 'equipment_surface_temp_c': 5}
TWO = {'winter': MILD, 'summer': WARM, 'room_modes_hz': [34, 57], 'port_tuning_hz': 32}
VALID = {PLAN: {'trials': 20, 'seed': 7, 'clip_seconds': 10, 'configs': CONFIGS}, SCORE: {'trials': 20, 'correct': 17},
         DRIFT: {'ambient_temp_c': 5, 'relative_humidity_pct': 60, 'room_modes_hz': [34, 57], 'port_tuning_hz': 32},
         ENDURANCE: {'ambient_temp_c': 22, 'relative_humidity_pct': 45}, FLOOR: {'octave_bands_db': BANDS},
         EXPOSURE: {'segments': [{'minutes': 60, 'level_dba': 50, 'music_dba': 75}]}}
UNSAFE = {PLAN: {'listening_spl_dba': 105}, DRIFT: {'winter': FROZEN, 'summer': WARM}, ENDURANCE: WET,
          FLOOR: {'preset': 'table_saw'}, EXPOSURE: {'segments': [{'minutes': 60, 'preset': 'table_saw'}]}}


def run_engine(name, args):
    module, function = ENGINE[name]
    if name == DRIFT and any(season in args for season in SEASONS):
        function = 'compare_seasons'
    function = getattr(module, function)
    return function(**args) if module is lt else function(args['plan'] if set(args) == {'plan'} else args)


VALID.update({ABX_AUDIT: {'plan': run_engine(PLAN, VALID[PLAN])}, ENV_AUDIT: {'plan': run_engine(ENDURANCE, VALID[ENDURANCE])},
              NOISE_AUDIT: {'plan': run_engine(FLOOR, VALID[FLOOR])}})


def without(data, *keys):
    return {name: value for name, value in data.items() if name not in keys}


def replaced(value, path, new):
    """A deep copy with the value at ``path`` replaced."""
    value = copy.deepcopy(value)
    target = value
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = new
    return value


class ToolCase(unittest.TestCase):
    MODES = (('local', None, None), ('local, read-only', fakes.READ_ONLY, None), ('worker', None, fakes.FakeWorker),
             ('worker, read-only', fakes.READ_ONLY, fakes.FakeWorker))

    def servers(self):
        """The server in both modes, with and without write access."""
        for name, overrides, worker in self.MODES:
            with self.subTest(server=name):
                yield fakes.Harness(self, overrides, worker=worker() if worker else None)

    def harness(self):
        """One read-only server for each test."""
        if not hasattr(self, '_harness'):
            self._harness = fakes.Harness(self, fakes.READ_ONLY)
        return self._harness

    def silent(self, h):
        """Nothing was contacted and nothing was stored."""
        self.assertEqual((h.camilla.events, h.ma.calls, h.system.actions), ([], [], []))
        self.assertEqual(getattr(h.worker, 'calls', []), [])
        self.assertFalse(h.state_dir.exists())

    def nothing_applied(self, value):
        """The marks are False wherever they occur, no trim is a boost, and the whole result is strict JSON."""
        json.dumps(value, allow_nan=False)
        stack = [value]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                for name in ('applied', 'live_sound_changed', 'playback_started'):
                    self.assertIs(item.get(name, False), False)
                for name, number in item.items():
                    if name.endswith('trim_db'):
                        self.assertLessEqual(number, 0)
                stack.extend(item.values())
            elif isinstance(item, (list, tuple)):
                stack.extend(item)

    def answered(self, tool, result):
        """What holds for every answer of every tool."""
        inner, extra = result[RESULTS[tool]], {'explanation'} if tool == DRIFT else set()
        self.assertEqual(set(result), {'ok', 'safe', RESULTS[tool], 'applied', 'playback_started', 'live_sound_changed',
                                       *extra})
        self.assertIs(result['ok'], True)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        for name in ('applied', 'live_sound_changed'):
            self.assertIs(inner[name], False)
        self.assertEqual(inner['status'], 'fail' if inner['violations'] else 'warn' if inner['warnings'] else 'pass')
        self.assertIs(inner['ok'], inner['status'] != 'fail')
        if inner['violations']:
            self.assertIs(result['safe'], False)
        if tool not in AUDITS.values():
            self.assertIs(result['safe'], inner['ok'])
        self.nothing_applied(result)
        return result

    def call(self, tool, h=None, **args):
        h, before = h or self.harness(), repr(args)  # repr: NaN is not equal to itself
        result = tools.call(h.ctx, tool, args)
        self.assertEqual(repr(args), before)
        self.silent(h)
        return self.answered(tool, result)

    def denied(self, tool, code='invalid_argument', **args):
        h = self.harness()
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, tool, args)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        json.dumps(caught.exception.payload(), allow_nan=False)
        self.silent(h)
        return caught.exception


class Registration(ToolCase):
    def test_order_and_count(self):
        order = list(tools.TOOL_NAMES)
        self.assertEqual((len(order), len(set(order))), (197, 197))
        first = order.index('power_plan_audit') + 1
        self.assertEqual(tuple(order[first:first + 9]), NAMES)

    def test_read_only_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in NAMES:
                self.assertEqual((listed[name]['access'], listed[name]['enabled']), (tools.READ, True))
                self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                self.assertIs(listed[name]['annotations']['destructiveHint'], False)
                self.assertIs(listed[name]['annotations']['openWorldHint'], False)

    def test_schemas(self):
        listed = {item['name']: item for item in tools.registry()}
        for name in NAMES:
            with self.subTest(name=name):
                tool = tools.BY_NAME[name]
                check_schema(tool.schema)
                validate(tool.schema, VALID[name])
                self.assertEqual((set(tool.schema['properties']), list(tool.schema.get('required', []))),
                                 (FIELDS[name], NEEDED[name]))
                self.assertIs(tool.schema['additionalProperties'], False)
                self.assertTrue(all(item.get('description') for item in tool.schema['properties'].values()))
                self.assertTrue(tool.description.endswith(tools.PLAN_NOTE))
                self.assertIsNone(listed[name]['canonical'])
                self.assertNotIn(name, REGISTRY.names())  # the canonical server and the agent do not have them

    def test_nested_values_are_flat(self):
        objects, arrays = [], {}
        for name in NAMES:
            for field, item in tools.BY_NAME[name].schema['properties'].items():
                if item['type'] == 'object':
                    objects.append(field)
                    self.assertEqual(set(item), {'type', 'description'}, field)
                elif item['type'] == 'array':
                    arrays[field] = item['items']
        self.assertEqual(sorted(objects), sorted([*SEASONS, 'octave_bands_db', 'plan', 'plan', 'plan']))
        self.assertEqual((arrays['configs'], arrays['segments']), ({'type': 'object'},) * 2)
        self.assertEqual(set(arrays), {'configs', 'segments', 'room_modes_hz'})
        self.assertNotIn('properties', arrays['room_modes_hz'])

    def test_the_descriptions_name_the_inner_fields(self):
        for tool, field, names in ((PLAN, 'configs', ('id', 'label', *lt.METRICS)),
                                   (EXPOSURE, 'segments', (*nf._SEGMENT_FIELDS, *nf.NOISE_PRESETS)),
                                   (FLOOR, 'octave_bands_db', map(str, nf.OCTAVE_BANDS_HZ)),
                                   *((DRIFT, season, ea._ENVIRONMENT_FIELDS) for season in SEASONS)):
            text = tools.BY_NAME[tool].schema['properties'][field]['description']
            for name in names:
                self.assertRegex(text, rf'\b{name}\b')

    def test_the_choices_are_those_of_the_engines(self):
        for tool, field, choices in ((PLAN, 'test_type', lt.TEST_TYPES), (SCORE, 'test_type', lt.TEST_TYPES),
                                     (FLOOR, 'preset', nf.NOISE_PRESETS), (ENDURANCE, 'dust_class', ea.DUST_CLASSES),
                                     (ENDURANCE, 'amp_topology', ea.AMP_TOPOLOGIES),
                                     (ENDURANCE, 'enclosure_type', ea.ENCLOSURE_TYPES),
                                     (ENDURANCE, 'surround_material', ea.SURROUNDS)):
            self.assertEqual(tools.BY_NAME[tool].schema['properties'][field]['enum'], list(choices))
            for choice in choices:
                args = {'preset': choice} if field == 'preset' else {**VALID[tool], field: choice}
                if choice == 'ab_preference' and tool == SCORE:
                    args = {'test_type': choice, 'trials': 20, 'prefer_a': 15, 'prefer_b': 4}
                elif choice == 'abc_hr':
                    args['trials'] = 21
                self.call(tool, **args)

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            for topic in ('blind ABX listening tests', 'garage climate drift and equipment endurance',
                          'shop noise floor and hearing safety'):
                self.assertIn(topic, acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_module_opens_nothing(self):
        nodes = list(ast.walk(ast.parse(Path(field_advisor_ops.__file__).read_text(encoding='utf-8'))))
        found = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
        found |= {node.module or '' for node in nodes if isinstance(node, ast.ImportFrom)}
        self.assertEqual(found, {'contextlib', '', 'acoustics_ops', 'errors', 'loudness_ops'})
        self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'), re.M)
        self.assertEqual(names.count(Path(__file__).name), 1)


class Results(ToolCase):
    def test_every_tool_in_every_mode(self):
        for h in self.servers():
            for name in NAMES:
                self.assertIs(self.call(name, h, **VALID[name])['safe'], True, name)
            for name, args in UNSAFE.items():
                self.assertIs(self.call(name, h, **args)['safe'], False, name)

    def test_the_results_are_those_of_the_engines(self):
        for name in NAMES:
            self.assertEqual(self.call(name, **VALID[name])[RESULTS[name]], run_engine(name, VALID[name]))
        for name, args in UNSAFE.items():
            self.assertEqual(self.call(name, **args)[RESULTS[name]], run_engine(name, args))

    def test_every_option_reaches_the_engine(self):
        for name, args in ((PLAN, {'test_type': 'abc_hr', 'trials': 30, 'alpha': 0.01, 'target_power': 0.9,
                                   'expected_accuracy': 0.7, 'seed': 3, 'listening_spl_dba': 70, 'clip_seconds': 5,
                                   'rest_seconds': 2, 'configs': CONFIGS}),
                           (SCORE, {'test_type': 'ab_preference', 'trials': 20, 'prefer_a': 4, 'prefer_b': 15, 'alpha': 0.01}),
                           (ENDURANCE, {**WET, 'baseline_temp_c': 18, 'baseline_humidity_pct': 40, 'pressure_kpa': 95,
                                        'distance_m': 5, 'amp_max_ambient_c': 45, 'amp_min_operating_c': 0,
                                        'amp_topology': 'class_a', 'enclosure_type': 'sealed', 'surround_material': 'foam',
                                        'dust_class': 'woodshop', 'equipment_ip_rating': 'IP5X', 'has_fan_or_filter': False,
                                        'ventilation_clearance_cm': 7, 'duty_hours': 9}),
                           (FLOOR, {'ambient_dba': 50, 'ambient_dbc': 65, 'target_listening_dba': 70, 'session_minutes': 90,
                                    'safe_ceiling_dba': 80}),
                           (EXPOSURE, {'segments': [{'label': 'Saw', 'minutes': 5, 'preset': 'table_saw'},
                                                    {'minutes': 9, 'octave_bands_db': BANDS, 'hearing_protection_nrr': 20}],
                                       'target_spl_dba': 70, 'hearing_protection_nrr': 33})):
            result = self.call(name, **args)[RESULTS[name]]
            self.assertEqual(result, run_engine(name, args))
            for field in args:
                self.assertIn(field, result['inputs'])

    def test_abx_plan(self):
        plan = self.call(PLAN, **VALID[PLAN])['plan']
        self.assertEqual([row['trim_db'] for row in plan['level_match']['configs']], [0, -2])
        self.assertEqual((len(plan['schedule']), len(plan['worksheet'])), (20, 20))
        self.assertNotIn('hidden_assignment', json.dumps(plan['worksheet']))
        self.assertEqual(self.call(PLAN)['plan']['status'], 'warn')  # no levels were given
        self.assertIn('listening level', ' '.join(self.call(PLAN, **UNSAFE[PLAN])['plan']['violations']))
        self.assertIs(self.call(PLAN, trials=500, clip_seconds=600)['safe'], False)

    def test_abx_score(self):
        for correct, trials, verdict in ((17, 20, 'statistically_significant'), (10, 20, 'inconclusive'),
                                         (3, 3, 'underpowered')):
            result = self.call(SCORE, trials=trials, correct=correct)
            self.assertEqual((result['safe'], result['evaluation']['verdict']), (True, verdict))

    def test_one_climate_or_two(self):
        one, two = self.call(DRIFT, **VALID[DRIFT]), self.call(DRIFT, **TWO)
        self.assertEqual((one['drift']['kind'], two['drift']['kind']), ('air_acoustics', 'season_comparison'))
        self.assertIn('compute_air_acoustics', one['explanation'])
        self.assertIn('compare_seasons', two['explanation'])
        self.assertLess(one['drift']['speed_of_sound_shift_pct'], 0)
        self.assertGreater(two['drift']['speed_of_sound_shift_pct'], 0)
        self.assertEqual(two['drift'], ea.compare_seasons(TWO))
        other = self.call(DRIFT, baseline=MILD, current=WARM)
        self.assertEqual(other['drift']['compared'], ['baseline', 'current'])
        frozen = self.call(DRIFT, **UNSAFE[DRIFT])
        self.assertIs(frozen['drift']['seasons']['winter']['power_on_allowed'], False)

    def test_endurance(self):
        self.assertIs(self.call(ENDURANCE, **VALID[ENDURANCE])['environment']['power_on_allowed'], True)
        for args in (WET, FROZEN, {'ambient_temp_c': 50, 'relative_humidity_pct': 20},
                     {**VALID[ENDURANCE], 'dust_class': 'metalshop'}):
            result = self.call(ENDURANCE, **args)
            self.assertEqual((result['safe'], result['environment']['power_on_allowed']), (False, False))

    def test_noise(self):
        loud = self.call(FLOOR, preset='table_saw')['noise']
        self.assertEqual((loud['recommended_trim_db'], loud['pause_music_recommended']), (-60, True))
        saw = {'minutes': 5, 'preset': 'table_saw'}
        self.assertIs(self.call(EXPOSURE, segments=[saw])['safe'], False)
        self.assertIs(self.call(EXPOSURE, segments=[{**saw, 'level_dba': 90, 'preset': 'box_fan'}
                                                    | {'level_dba': None}], hearing_protection_nrr=33)['safe'], True)
        long = self.call(EXPOSURE, segments=[{'minutes': 900, 'level_dba': 84}])
        self.assertIs(long['safe'], False)
        self.assertGreater(long['exposure']['dose_pct'], 100)


class Refusals(ToolCase):
    def test_wrong_types_and_ranges(self):
        numbers = {PLAN: ('trials', 'alpha', 'target_power', 'expected_accuracy', 'seed', 'listening_spl_dba',
                          'clip_seconds', 'rest_seconds'),
                   SCORE: ('trials', 'correct', 'alpha'),
                   DRIFT: (*ea._AIR_FIELDS, 'port_tuning_hz'),
                   ENDURANCE: (*ea._AIR_FIELDS, 'equipment_surface_temp_c', 'amp_max_ambient_c', 'amp_min_operating_c',
                               'ventilation_clearance_cm', 'duty_hours'),
                   FLOOR: ('ambient_dbc', 'target_listening_dba', 'session_minutes', 'safe_ceiling_dba'),
                   EXPOSURE: ('target_spl_dba', 'hearing_protection_nrr')}
        cases = [(tool, name, NOT_NUMBERS) for tool, names in numbers.items() for name in names]
        cases += [(PLAN, 'test_type', NOT_CHOICES), (SCORE, 'test_type', NOT_CHOICES),
                  *((ENDURANCE, name, NOT_CHOICES) for name in ('amp_topology', 'enclosure_type', 'surround_material',
                                                               'dust_class', 'equipment_ip_rating')),
                  (ENDURANCE, 'has_fan_or_filter', (None, 0, 'yes')),
                  (PLAN, 'configs', (None, {}, 'a', [], [5, 5], CONFIGS[:1], CONFIGS * 4)),
                  (PLAN, 'trials', (0, 501, 1.5)), (PLAN, 'alpha', (0, 0.5)), (PLAN, 'expected_accuracy', (0.5, 1.1)),
                  (SCORE, 'correct', (-1, 21)),
                  (DRIFT, 'room_modes_hz', (None, {}, 'a', [], [None], [0], [NAN], [34] * 33)),
                  (FLOOR, 'octave_bands_db', (None, [], 'a', 5, {}, without(BANDS, '63'), {**BANDS, '63': NAN},
                                              {**BANDS, '31': 50})),
                  (FLOOR, 'safe_ceiling_dba', (86,)), (FLOOR, 'session_minutes', (0, 241)),
                  (EXPOSURE, 'segments', (None, {}, 'a', [], [5], [None], [{'minutes': 1, 'level_dba': 50}] * 33)),
                  *((tool, 'plan', NOT_OBJECTS) for tool in (ABX_AUDIT, ENV_AUDIT, NOISE_AUDIT))]
        for tool, name, values in cases:
            for value in values:
                with self.subTest(tool=tool, name=name, value=str(value)[:20] if type(value) is not int else 'int'):
                    self.assertIn(name, self.denied(tool, **{**VALID[tool], name: value}).message)
        for source in ('preset', 'ambient_dba'):
            for value in (None, True, [], {}, 'other', NAN):
                self.assertIn(source, self.denied(FLOOR, **{source: value}).message)

    def test_missing_and_unknown_fields(self):
        for name in NAMES:
            for field in NEEDED[name]:
                self.assertIn(field, self.denied(name, **without(VALID[name], field)).message)
            for field in ('apply', 'applied', 'path', 'playback', 'gain_db'):
                self.assertIn(field, self.denied(name, **VALID[name], **{field: True}).message)

    def test_inner_fields_and_reasons(self):
        for tool, args, text, reason in (
                (PLAN, {'configs': replaced(CONFIGS, (0, 'gain_db'), 3)}, 'configs[0]', None),
                (PLAN, {'configs': replaced(CONFIGS, (1, 'id'), 'a')}, 'unique', None),
                (SCORE, {'trials': 20}, 'correct', None),
                (SCORE, {'trials': 20, 'correct': 15, 'prefer_a': 3}, 'prefer_a', None),
                (SCORE, {'test_type': 'ab_preference', 'trials': 5, 'prefer_a': 3, 'prefer_b': 3}, 'prefer_a', None),
                (DRIFT, {}, 'ambient_temp_c', 'missing_field'),
                (DRIFT, {'winter': MILD}, 'winter and summer', None),
                (DRIFT, {'winter': MILD, 'current': WARM}, 'winter and summer', None),
                (DRIFT, {**TWO, 'ambient_temp_c': 5}, 'ambient_temp_c', 'unknown_field'),
                (DRIFT, {**TWO, 'summer': {**WARM, 'foo': 1}}, 'summer.foo', 'unknown_field'),
                (DRIFT, {**TWO, 'summer': {}}, 'ambient_temp_c', 'missing_field'),
                (ENDURANCE, {'ambient_temp_c': 20, 'relative_humidity_pct': 0}, 'relative_humidity_pct', None),
                (FLOOR, {}, 'exactly one', 'missing_field'),
                (FLOOR, {'preset': 'box_fan', 'ambient_dba': 50}, 'exactly one', 'conflicting_fields'),
                (FLOOR, {'ambient_dba': 50, 'session_minutes': 241}, 'session_minutes', 'too_long'),
                (EXPOSURE, {'segments': [{'level_dba': 50}]}, 'minutes', 'missing_field'),
                (EXPOSURE, {'segments': [{'minutes': 5, 'level_dba': 50, 'foo': 1}]}, 'segments[0].foo', 'unknown_field'),
                (EXPOSURE, {'segments': [{'minutes': 241, 'level_dba': 50, 'music_dba': 60}]}, 'music', 'too_long')):
            with self.subTest(tool=tool, text=text, reason=reason):
                error = self.denied(tool, **args)
                self.assertIn(text, error.message)
                self.assertEqual(error.details, {'reason': reason} if reason else {})

    def test_a_wrong_engine_result_is_not_returned(self):
        for name in NAMES:
            good = run_engine(name, VALID[name])
            for broken, bad in (('applied', {**good, 'applied': True}), ('applied', without(good, 'applied')),
                                ('live_sound_changed', {**good, 'live_sound_changed': None}),
                                ('applied', {**good, 'extra': [{'applied': True}]}),
                                ('trim_db', {**good, 'extra': [{'trim_db': 0.1}]}),
                                ('recommended_trim_db', {**good, 'recommended_trim_db': NAN})):
                with self.subTest(name=name, broken=broken), mock.patch.object(*ENGINE[name], return_value=bad):
                    self.assertEqual(self.denied(name, 'unsafe_parameter', **VALID[name]).details['broken_limits'], [broken])


class Audits(ToolCase):
    CASES = [*((name, VALID[name]) for name in AUDITS), *UNSAFE.items(), (DRIFT, TWO), (FLOOR, {'preset': 'box_fan'}),
             (SCORE, {'trials': 20, 'correct': 10})]

    def test_genuine_results(self):
        """An honest result is genuine; it is safe only if what it describes is."""
        for name, args in self.CASES:
            whole = json.loads(json.dumps(self.call(name, **args)))
            for plan in (whole, whole[RESULTS[name]]):
                with self.subTest(name=name, args=str(args)[:40], whole=plan is whole):
                    result = self.call(AUDITS[name], plan=plan)
                    self.assertIs(result['safe'], whole['safe'])
                    if AUDITS[name] != ABX_AUDIT:
                        self.assertIs(result['audit']['ok'], True)
                        self.assertEqual(result['audit']['recomputed_status'], whole[RESULTS[name]]['status'])
                        self.assertEqual(result['audit']['audited_kind'], whole[RESULTS[name]]['kind'])

    def test_marked_as_applied(self):
        for name, args in self.CASES:
            whole = self.call(name, **args)
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'false'):
                    for path in ((flag,), (RESULTS[name], flag)):
                        self.assertIs(self.call(AUDITS[name], plan=replaced(whole, path, value))['safe'], False)
                    plan = {**whole[RESULTS[name]], flag: value}
                    audit = self.call(AUDITS[name], plan=plan)['audit']
                    self.assertEqual({check['name']: check['status'] for check in audit['checks']}['read_only'], 'fail')
                self.assertIs(self.call(AUDITS[name], plan=without(whole[RESULTS[name]], flag))['safe'], False)

    def test_nothing_may_be_left_out_or_added(self):
        for name, args in self.CASES:
            plan = self.call(name, **args)[RESULTS[name]]
            for field in plan:
                with self.subTest(name=name, field=field):
                    self.assertIs(self.call(AUDITS[name], plan=without(plan, field))['safe'], False)
            self.assertIs(self.call(AUDITS[name], plan={**plan, 'note': 'x'})['safe'], False)

    def test_changed_values(self):
        for name, path, value in (
                (PLAN, ('level_match', 'configs', 1, 'trim_db'), 2.0), (PLAN, ('session', 'niosh_dose'), 0.0),
                (PLAN, ('schedule', 0, 'hidden_assignment'), 'C'), (PLAN, ('inputs', 'listening_spl_dba'), 110),
                (SCORE, ('p_value',), 0.5), (SCORE, ('inputs', 'correct'), 10),
                (DRIFT, ('speed_of_sound_shift_pct',), 0.0), (DRIFT, ('inputs', 'ambient_temp_c'), 6),
                (ENDURANCE, ('recommended_trim_db',), 3.0), (ENDURANCE, ('inputs', 'equipment_surface_temp_c'), -5),
                (FLOOR, ('recommended_trim_db',), 6.0), (FLOOR, ('inputs', 'target_listening_dba'), 100),
                (EXPOSURE, ('dose_pct',), 0.0), (EXPOSURE, ('segments', 0, 'level_dba'), 40.0)):
            with self.subTest(name=name, path=path):
                plan = replaced(self.call(name, **VALID[name])[RESULTS[name]], path, value)
                result = self.call(AUDITS[name], plan=plan)
                self.assertIs(result['safe'], False)
                self.assertTrue(result['audit']['violations'])

    def test_a_hidden_risk(self):
        """A dangerous result that is made to look safe."""
        for name, args in UNSAFE.items():
            plan = {**self.call(name, **args)[RESULTS[name]], 'ok': True, 'status': 'pass', 'violations': [], 'warnings': []}
            result = self.call(AUDITS[name], plan=plan)
            self.assertEqual((result['safe'], result['audit']['status']), (False, 'fail'))
        loud = replaced(self.call(FLOOR, preset='table_saw'), ('safe',), True)
        self.assertIs(self.call(NOISE_AUDIT, plan=loud)['safe'], False)

    def test_garbage_and_foreign_results(self):
        nested = 0
        for _ in range(60):
            nested = {'a': nested}
        for audit in dict.fromkeys(AUDITS.values()):
            foreign = [self.call(name, **VALID[name])[RESULTS[name]] for name in AUDITS if AUDITS[name] != audit]
            for plan in ({}, {'foo': 1}, {'kind': 'plan'}, {'kind': []}, {'applied': NAN}, nested, self.call(audit, plan={}),
                         {name: {} for name in RESULTS.values()}, *foreign):
                result = self.call(audit, plan=plan)
                self.assertIs(result['safe'], False)
                self.assertTrue(result['audit']['violations'])

    def test_an_engine_that_raises_is_a_failed_audit(self):
        for name in dict.fromkeys(AUDITS.values()):
            for error in (RuntimeError('private text'), RecursionError()):
                with mock.patch.object(*ENGINE[name], side_effect=error):
                    result = self.call(name, **VALID[name])
                self.assertIs(result['safe'], False)
                self.assertNotIn('private text', json.dumps(result))
                self.assertEqual(set(result['audit']), set(run_engine(name, {'plan': {}})))
            for broken in (None, {}, []):
                with mock.patch.object(*ENGINE[name], return_value=broken):
                    self.assertIs(self.call(name, **VALID[name])['safe'], False)


@unittest.skipUnless(HAVE_SDK, 'MCP SDK not installed in this interpreter (pip install -r requirements.txt)')
class Transport(ToolCase):
    """The tools as an MCP client sees them: in-process ASGI, no socket is opened."""

    def session(self, h):
        from starlette.testclient import TestClient
        client = TestClient(transport.build_http_app(h.ctx, fakes.TOKEN), base_url='http://127.0.0.1:8766')
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)

        def rpc(method, **params):
            response = client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}, headers={
                'accept': 'application/json, text/event-stream', 'authorization': f'Bearer {fakes.TOKEN}',
                'mcp-protocol-version': '2025-06-18'})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['result']
        return rpc

    def test_round_trip_in_both_modes(self):
        for worker in (None, fakes.FakeWorker()):
            h = fakes.Harness(self, fakes.READ_ONLY, worker=worker)
            rpc = self.session(h)
            listed = {tool['name']: tool for tool in rpc('tools/list')['tools']}
            for name in NAMES:
                with self.subTest(name=name, worker=worker is not None):
                    self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                    self.assertEqual(listed[name]['inputSchema'], tools.BY_NAME[name].schema)
                    answer = rpc('tools/call', name=name, arguments=VALID[name])
                    self.assertFalse(answer['isError'])
                    self.assertIs(self.answered(name, answer['structuredContent'])['safe'], True)
                    if name in AUDITS:
                        audit = rpc('tools/call', name=AUDITS[name], arguments={'plan': answer['structuredContent']})
                        self.assertIs(audit['structuredContent']['safe'], True)
                    refused = rpc('tools/call', name=name, arguments={**VALID[name], 'apply': True})
                    self.assertTrue(refused['isError'])
                    self.assertEqual(refused['structuredContent']['error']['code'], 'invalid_argument')
            for name, args in UNSAFE.items():
                answer = rpc('tools/call', name=name, arguments=args)
                self.assertFalse(answer['isError'])
                self.assertIs(self.answered(name, answer['structuredContent'])['safe'], False)
            self.silent(h)


# ---- speaker coverage, stereo imaging and phase ----------------------------------------------
SPATIAL_NAMES = ('coverage_evaluate', 'coverage_map', 'coverage_plan_audit',
                 'imaging_mirror_points', 'imaging_comb_filter', 'imaging_plan_audit',
                 'phase_crossover_align', 'phase_group_delay', 'phase_plan_audit')
COVERAGE, MAP, COVERAGE_AUDIT, MIRROR, COMB, IMAGING_AUDIT, ALIGN, GROUP_DELAY, PHASE_AUDIT = SPATIAL_NAMES
SPATIAL_AUDITS = {COVERAGE: COVERAGE_AUDIT, MIRROR: IMAGING_AUDIT, COMB: IMAGING_AUDIT,
                  ALIGN: PHASE_AUDIT, GROUP_DELAY: PHASE_AUDIT}  # nothing audits a map
AUDIT_NAMES = (COVERAGE_AUDIT, IMAGING_AUDIT, PHASE_AUDIT)
SPATIAL_RESULTS = {COVERAGE: 'coverage', MAP: 'map', MIRROR: 'reflections', COMB: 'symmetry', ALIGN: 'summation',
                   GROUP_DELAY: 'group_delay', **dict.fromkeys(AUDIT_NAMES, 'audit')}
SPATIAL_ENGINE = {COVERAGE: (ca, 'evaluate_coverage'), MAP: (ca, 'build_coverage_map'),
                  COVERAGE_AUDIT: (ca, 'audit_coverage_plan'), MIRROR: (ia, 'analyze_early_reflections'),
                  COMB: (ia, 'evaluate_stereo_symmetry'), IMAGING_AUDIT: (ia, 'audit_imaging_plan'),
                  ALIGN: (pa, 'evaluate_polarity_and_summation'), GROUP_DELAY: (pa, 'analyze_group_delay'),
                  PHASE_AUDIT: (pa, 'audit_phase_plan')}
IMAGING_FIELDS = {'room', 'speakers', 'listener', 'absorption', 'speed_of_sound_mps'}
SPATIAL_FIELDS = {COVERAGE: set(ca.EVALUATE_FIELDS), MAP: set(ca.MAP_FIELDS), MIRROR: IMAGING_FIELDS | {'workbench_height_m'},
                  COMB: IMAGING_FIELDS, ALIGN: set(pa.SUM_FIELDS), GROUP_DELAY: set(pa.DELAY_FIELDS),
                  **dict.fromkeys(AUDIT_NAMES, {'plan'})}
SPATIAL_NEEDED = {COVERAGE: ['room', 'speakers', 'zones'], MAP: ['room', 'speakers'],
                  MIRROR: ['room', 'speakers', 'listener'], COMB: ['room', 'speakers', 'listener'], ALIGN: ['pair'],
                  GROUP_DELAY: [], **dict.fromkeys(AUDIT_NAMES, ['plan'])}


def waveguide(name, x, y, azimuth, **options):
    return {'name': name, 'type': 'waveguide', 'x_m': x, 'y_m': y, 'z_m': 2.2, 'azimuth_deg': azimuth, 'elevation_deg': -25,
            'horizontal_deg': 90, 'vertical_deg': 60, 'di_db': 8, **options}


def bookshelf(name, y):
    return {'name': name, 'type': 'piston', 'x_m': 0.3, 'y_m': y, 'z_m': 2.2, 'azimuth_deg': 0, 'elevation_deg': 0,
            'woofer_diameter_mm': 165, 'tweeter_diameter_mm': 25, 'crossover_hz': 2500}


def spot(x, y, z=1.2):
    return {'x_m': x, 'y_m': y, 'z_m': z}


def reflected(strength):
    """A measurement of the direct sound plus one reflection 5 ms later: the first dip is at 100 Hz."""
    rows = []
    for index in range(121):
        freq = 40 * (250 / 40) ** (index / 120)
        value = 1 + strength * cmath.exp(-2j * math.pi * freq * 0.005)
        rows.append({'freq_hz': freq, 'magnitude_db': 20 * math.log10(max(abs(value), 1e-7)),
                     'phase_deg': math.degrees(cmath.phase(value))})
    return rows


GARAGE = {'length_m': 7, 'width_m': 6, 'height_m': 2.8, 'surface_class': 'treated'}
LAYOUT = {'room': GARAGE, 'speakers': [waveguide('Bench', 0.3, 1.5, 0), waveguide('Car bay', 6.7, 4.8, 180, level_db=-3)],
          'zones': [{'name': 'Workbench', 'x_m': 1.8, 'y_m': 1.5, 'ear_height_m': 1.6, 'primary': True},
                    {'name': 'Car hood', 'x_m': 5, 'y_m': 4.8, 'ear_height_m': 1.6}]}
DULL = {**LAYOUT, 'speakers': [waveguide('Bench', 0.3, 1.5, 150)]}
COMBED = {'room': {**GARAGE, 'surface_class': 'drywall'}, 'speakers': [bookshelf('Left', 1), bookshelf('Right', 5)],
          'zones': [{'name': 'Workbench', 'x_m': 2.5, 'y_m': 2.6, 'ear_height_m': 1.6, 'primary': True}]}
LOW = replaced(LAYOUT, ('speakers', 0, 'z_m'), 0.05)
STEREO = {'room': {'length_m': 6, 'width_m': 4, 'height_m': 2.5}, 'speakers': {'left': spot(1, 0.8), 'right': spot(3, 0.8)},
          'listener': spot(2, 0.8 + math.sqrt(3))}
PADDED = {**STEREO, 'absorption': dict.fromkeys(ia.DEFAULT_ABSORPTION, 1.0)}
HALL = {'room': {'length_m': 12, 'width_m': 12, 'height_m': 8}, 'speakers': {'left': spot(5, 4, 3), 'right': spot(7, 4, 3)},
        'listener': spot(6, 5.7, 3)}
OFFSET = {**STEREO, 'listener': spot(2.6, 2.5)}
SUB = {'pair': 'sub_main', 'crossover_topology': 'LR4', 'crossover_hz': 80}
FLIPPED = {**SUB, 'polarity_b': 'inverted'}
NO_HIGHPASS = {'pair': 'biamp', 'crossover_topology': 'none'}
HIGHPASS = {'type': 'highpass', 'topology': 'LR4', 'freq_hz': 80}
BOOMY = {'sections': [{'type': 'ported', 'fb_hz': 30}, {'type': 'highpass', 'topology': 'BW4', 'freq_hz': 25}]}
# (tool, arguments, verdict, safe, whether the audit of the result is safe)
SPATIAL_CASES = (
    (COVERAGE, LAYOUT, 'pass', True, True), (COVERAGE, DULL, 'fail', False, False), (COVERAGE, COMBED, 'fail', False, False),
    (COVERAGE, LOW, 'fail', False, False),
    (MAP, without(LAYOUT, 'zones'), 'warn', True, False), (MAP, without(LOW, 'zones'), 'fail', False, False),
    (MIRROR, PADDED, 'well_controlled', True, True), (MIRROR, HALL, 'early_reflections_present', True, True),
    (MIRROR, STEREO, 'comb_filtering_risk', False, True),
    (COMB, STEREO, 'symmetric', True, True), (COMB, {**STEREO, 'listener': spot(2.05, 2.5)}, 'slightly_asymmetric', True, True),
    (COMB, OFFSET, 'asymmetric', False, True),
    (ALIGN, SUB, 'aligned', True, True), (ALIGN, {**SUB, 'delay_ms': 3.3}, 'partial_loss', True, True),
    (ALIGN, FLIPPED, 'cancellation', False, True),  # judged with the recommended change, which repairs it
    (ALIGN, NO_HIGHPASS, 'aligned', False, False), (ALIGN, {**NO_HIGHPASS, 'tweeter_hpf_hz': 2000}, 'aligned', True, True),
    (GROUP_DELAY, {'sections': [HIGHPASS]}, 'below_threshold', True, True), (GROUP_DELAY, BOOMY, 'bass_overhang', False, True),
    (GROUP_DELAY, {'measured': reflected(0.5)}, 'not_evaluated', True, True),
    (GROUP_DELAY, {'measured': reflected(1)}, 'not_evaluated', False, True))
SPATIAL_VALID = {COVERAGE: LAYOUT, MAP: {**LAYOUT, 'grid_x': 4, 'grid_y': 3}, MIRROR: PADDED, COMB: STEREO, ALIGN: SUB,
                 GROUP_DELAY: {'sections': [HIGHPASS], 'measured': reflected(0.5)}}


def run_spatial(name, args):
    module, function = SPATIAL_ENGINE[name]
    return getattr(module, function)(args['plan'] if name in AUDIT_NAMES else args)


SPATIAL_VALID.update({audit: {'plan': run_spatial(name, SPATIAL_VALID[name])}
                      for name, audit in ((COVERAGE, COVERAGE_AUDIT), (MIRROR, IMAGING_AUDIT), (ALIGN, PHASE_AUDIT))})


class SpatialCase(ToolCase):
    def nothing_applied(self, value):
        """As for the field tools; here a trim can also be a map with a number for each channel."""
        json.dumps(value, allow_nan=False)
        stack = [(value, False)]
        while stack:
            item, gain = stack.pop()
            if isinstance(item, dict):
                for name in ('applied', 'live_sound_changed', 'playback_started'):
                    self.assertIs(item.get(name, False), False)
                stack.extend((inner, gain or name.endswith(('trim_db', 'gain_db'))) for name, inner in item.items())
            elif isinstance(item, (list, tuple)):
                stack.extend((inner, gain) for inner in item)
            elif gain:
                self.assertLessEqual(item, 0)

    def answered(self, tool, result):
        inner = result[SPATIAL_RESULTS[tool]]
        self.assertEqual(set(result), {'ok', 'safe', SPATIAL_RESULTS[tool], 'applied', 'playback_started',
                                       'live_sound_changed'})
        self.assertIs(result['ok'], True)
        self.assertIs(type(result['safe']), bool)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        for name in ('applied', 'live_sound_changed'):
            self.assertIs(inner[name], False)
        if inner.get('violations'):
            self.assertIs(result['safe'], False)
        if tool in AUDIT_NAMES:
            self.assertEqual((result['safe'], bool(inner['violations'])), (inner['ok'], not inner['ok']))
        self.nothing_applied(result)
        return result

    def audited(self, tool, plan, safe):
        result = self.call(tool, plan=plan)
        self.assertIs(result['safe'], safe, result['audit']['violations'])
        return result['audit']


class SpatialRegistration(SpatialCase):
    def test_order_and_count(self):
        order = list(tools.TOOL_NAMES)
        self.assertEqual((len(order), len(set(order))), (197, 197))
        first = order.index('noise_plan_audit') + 1
        self.assertEqual(tuple(order[first:first + 9]), SPATIAL_NAMES)
        self.assertEqual(sum(tool.access == tools.READ for tool in tools.TOOLS), 136)

    def test_read_only_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in SPATIAL_NAMES:
                self.assertEqual((listed[name]['access'], listed[name]['enabled']), (tools.READ, True))
                self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                self.assertIs(listed[name]['annotations']['destructiveHint'], False)
                self.assertIs(listed[name]['annotations']['openWorldHint'], False)

    def test_schemas(self):
        listed = {item['name']: item for item in tools.registry()}
        for name in SPATIAL_NAMES:
            with self.subTest(name=name):
                tool = tools.BY_NAME[name]
                check_schema(tool.schema)
                validate(tool.schema, SPATIAL_VALID[name])
                self.assertEqual((set(tool.schema['properties']), list(tool.schema.get('required', []))),
                                 (SPATIAL_FIELDS[name], SPATIAL_NEEDED[name]))
                self.assertIs(tool.schema['additionalProperties'], False)
                self.assertTrue(all(item.get('description') for item in tool.schema['properties'].values()))
                self.assertTrue(tool.description.endswith(tools.PLAN_NOTE))
                self.assertIsNone(listed[name]['canonical'])
                self.assertNotIn(name, REGISTRY.names())

    def test_nested_values_are_flat(self):
        objects, arrays = set(), set()
        for name in SPATIAL_NAMES:
            for field, item in tools.BY_NAME[name].schema['properties'].items():
                if item['type'] == 'object':
                    objects.add((name, field))
                    self.assertEqual(set(item), {'type', 'description'}, field)
                elif item['type'] == 'array':
                    arrays.add((name, field))
                    self.assertEqual((set(item), item['items']), ({'type', 'items', 'description'}, {'type': 'object'}), field)
        self.assertEqual(objects, {(COVERAGE, 'room'), (MAP, 'room'), *((name, 'plan') for name in AUDIT_NAMES),
                                   *((name, field) for name in (MIRROR, COMB)
                                     for field in ('room', 'speakers', 'listener', 'absorption'))})
        self.assertEqual(arrays, {*((name, field) for name in (COVERAGE, MAP) for field in ('speakers', 'zones')),
                                  (ALIGN, 'measured_phase_difference'), (GROUP_DELAY, 'sections'), (GROUP_DELAY, 'measured')})

    def test_the_descriptions_name_the_inner_fields(self):
        sections = {*pa.SECTION_FIELDS, *(field for fields in pa.SECTION_FIELDS.values() for field in fields)}
        for tool, field, names in (
                *((tool, 'room', (*ca.ROOM_FIELDS, *ca.SURFACE_CLASSES)) for tool in (COVERAGE, MAP)),
                *((tool, 'speakers', (*ca.SPEAKER_FIELDS, *ca.SPEAKER_TYPES)) for tool in (COVERAGE, MAP)),
                *((tool, 'zones', ca.ZONE_FIELDS) for tool in (COVERAGE, MAP)),
                *((tool, 'room', ia.ROOM_FIELDS) for tool in (MIRROR, COMB)),
                *((tool, 'speakers', (*ia.SIDES, *ia.AXES)) for tool in (MIRROR, COMB)),
                *((tool, 'listener', ia.AXES) for tool in (MIRROR, COMB)),
                *((tool, 'absorption', ia.DEFAULT_ABSORPTION) for tool in (MIRROR, COMB)),
                (ALIGN, 'measured_phase_difference', ('freq_hz', 'phase_deg')),
                (GROUP_DELAY, 'sections', (*sections, *pa.TOPOLOGIES[:-1])),
                (GROUP_DELAY, 'measured', ('freq_hz', 'magnitude_db', 'phase_deg', 'excess_phase_deg'))):
            text = tools.BY_NAME[tool].schema['properties'][field]['description']
            for name in names:
                with self.subTest(tool=tool, field=field, name=name):
                    self.assertRegex(text, rf'\b{name}\b')

    def test_the_choices_are_those_of_the_engine(self):
        for field, choices in (('pair', pa.PAIRS), ('crossover_topology', pa.TOPOLOGIES), ('polarity_a', pa.POLARITIES),
                               ('polarity_b', pa.POLARITIES)):
            self.assertEqual(tools.BY_NAME[ALIGN].schema['properties'][field]['enum'], list(choices))
            for choice in choices:
                args = {**SUB, 'crossover_hz': 1000, field: choice}
                self.assertEqual(self.call(ALIGN, **args)['summation']['inputs'][field], choice)

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            for topic in ('speaker coverage and aiming', 'stereo imaging and early reflections',
                          'phase alignment and group delay'):
                self.assertIn(topic, acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in SPATIAL_NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_module_opens_nothing(self):
        nodes = list(ast.walk(ast.parse(Path(spatial_advisor_ops.__file__).read_text(encoding='utf-8'))))
        plain = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
        relative = {(node.level, node.module or alias.name) for node in nodes if isinstance(node, ast.ImportFrom)
                    for alias in node.names}
        self.assertEqual(plain, {'contextlib'})
        self.assertEqual(relative, {(2, 'coverage_advisor'), (2, 'imaging_advisor'), (2, 'phase_advisor'),
                                    (1, 'acoustics_ops'), (1, 'errors'), (1, 'field_advisor_ops'), (1, 'loudness_ops')})
        self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})

    def test_the_calls_open_nothing(self):
        refused = AssertionError('the tool opened something')
        with mock.patch('builtins.open', side_effect=refused), mock.patch('os.open', side_effect=refused), \
                mock.patch('socket.socket', side_effect=refused), mock.patch('subprocess.Popen', side_effect=refused):
            for name in SPATIAL_NAMES:
                self.assertIs(tools.BY_NAME[name].handler(None, copy.deepcopy(SPATIAL_VALID[name]))['safe'], True, name)


class SpatialResults(SpatialCase):
    def test_the_same_in_every_mode(self):
        answers = []
        for h in self.servers():
            answers.append([self.call(name, h, **SPATIAL_VALID[name]) for name in SPATIAL_NAMES]
                           + [self.call(name, h, **args) for name, args, *_ in SPATIAL_CASES])
            self.assertTrue(all(answer['safe'] for answer in answers[-1][:9]))
        self.assertEqual(len(answers), 4)
        for other in answers[1:]:
            self.assertEqual(other, answers[0])

    def test_verdicts_and_results_of_the_engines(self):
        for name, args, verdict, safe, _ in SPATIAL_CASES:
            with self.subTest(name=name, verdict=verdict, safe=safe):
                answer = self.call(name, **args)
                result = answer[SPATIAL_RESULTS[name]]
                self.assertEqual((result['verdict'], answer['safe']), (verdict, safe))
                self.assertEqual(result, run_spatial(name, args))
        for name in SPATIAL_NAMES:
            self.assertEqual(self.call(name, **SPATIAL_VALID[name])[SPATIAL_RESULTS[name]],
                             run_spatial(name, SPATIAL_VALID[name]))

    def test_every_option_reaches_the_engine(self):
        for name, args in (
                (MAP, {**LAYOUT, 'grid_x': 3, 'grid_y': 5, 'listener_height_m': 1.7}),
                (MIRROR, {**STEREO, 'absorption': {'floor': 0.5}, 'speed_of_sound_mps': 346, 'workbench_height_m': 0.9}),
                (COMB, {**STEREO, 'absorption': {'left_wall': 0.5}, 'speed_of_sound_mps': 346}),
                (ALIGN, {'pair': 'biamp', 'crossover_topology': 'LR2', 'crossover_hz': 2000, 'delay_ms': 0.1,
                         'polarity_a': 'inverted', 'polarity_b': 'normal', 'level_a_db': -1, 'level_b_db': -4,
                         'tweeter_hpf_hz': 2500, 'measured_phase_difference': [{'freq_hz': 1500, 'phase_deg': 20},
                                                                               {'freq_hz': 3000, 'phase_deg': 40}]}),
                (GROUP_DELAY, {'sections': [HIGHPASS, {'type': 'sealed', 'fc_hz': 45, 'qtc': 0.7},
                                            {'type': 'allpass', 'order': 2, 'freq_hz': 300, 'q': 4}],
                               'freq_min_hz': 30, 'freq_max_hz': 5000, 'points': 20, 'measured': reflected(0.5)})):
            result = self.call(name, **args)[SPATIAL_RESULTS[name]]
            self.assertEqual(set(args), SPATIAL_FIELDS[name])
            self.assertEqual(result, run_spatial(name, args))
            for field, value in args.items():
                if type(value) in (int, float, str):
                    self.assertEqual(result['inputs'][field], value)
                else:
                    self.assertTrue(result['inputs'][field])

    def test_coverage(self):
        good = self.call(COVERAGE, **LAYOUT)['coverage']
        self.assertEqual(([zone['name'] for zone in good['zones']], good['max_recommended_gain_db']),
                         (['Workbench', 'Car hood'], 0))
        for args, text in ((DULL, 'off the axis'), (COMBED, 'comb filtering'), (LOW, 'above the garage floor')):
            self.assertIn(text, ' '.join(self.call(COVERAGE, **args)['coverage']['violations']))
        grid = self.call(MAP, **SPATIAL_VALID[MAP])['map']
        self.assertEqual((len(grid['cells']), grid['grid']['columns'], grid['grid']['rows']), (12, 4, 3))
        self.assertEqual(len(self.call(MAP, **without(LAYOUT, 'zones'))['map']['cells']), 100)

    def test_dead_spots_are_only_a_warning(self):
        answer = self.call(MAP, **without(DULL, 'zones'))
        self.assertGreater(answer['map']['summary']['dead_spot_count'], 0)
        self.assertTrue(answer['map']['warnings'])
        self.assertIs(answer['safe'], True)

    def test_imaging(self):
        bare = self.call(MIRROR, **STEREO)['reflections']
        self.assertEqual(len(bare['reflections']), 12)
        self.assertTrue(bare['prioritized'])
        benched = self.call(MIRROR, **STEREO, workbench_height_m=0.9)['reflections']
        self.assertEqual(len(benched['reflections']), 14)
        centred = self.call(COMB, **STEREO)['symmetry']
        self.assertEqual((centred['itd_ms'], centred['ild_db'], centred['stereo_angle_deg']), (0, 0, 60))
        shifted = self.call(COMB, **OFFSET)['symmetry']
        self.assertEqual((shifted['earlier_speaker'], shifted['recommended_delay_ms']['left']), ('right', 0))
        self.assertLess(shifted['recommended_trim_db']['right'], 0)
        self.assertGreater(shifted['recommended_delay_ms']['right'], 0)
        self.assertLess(shifted['seat_offset_cm'], 0)

    def test_phase(self):
        self.assertAlmostEqual(self.call(ALIGN, **SUB)['summation']['sum_at_crossover_db'], 0, places=3)
        flipped = self.call(ALIGN, **FLIPPED)['summation']['recommended']
        self.assertEqual((flipped['change_needed'], flipped['flip_channel'], flipped['polarity_b']), (True, 'b', 'normal'))
        # A sound recommendation does not make the given values safe.
        self.assertLess(flipped['null_depth_db'], 1)
        self.assertIs(self.call(ALIGN, pair='stereo')['safe'], True)
        for strength, kind in ((0.5, 'minimum_phase'), (1, 'non_minimum_phase')):
            result = self.call(GROUP_DELAY, measured=reflected(strength))['group_delay']
            self.assertIn(kind, [dip['classification'] for dip in result['measured_dips']])
            self.assertIsNone(result['group_delay'])
        both = self.call(GROUP_DELAY, sections=[HIGHPASS], measured=reflected(1))
        self.assertEqual((both['group_delay']['verdict'], both['safe']), ('below_threshold', False))


class SpatialRefusals(SpatialCase):
    def test_wrong_types_and_ranges(self):
        numbers = {MAP: ('grid_x', 'grid_y', 'listener_height_m'), MIRROR: ('workbench_height_m', 'speed_of_sound_mps'),
                   COMB: ('speed_of_sound_mps',),
                   ALIGN: ('crossover_hz', 'delay_ms', 'level_a_db', 'level_b_db', 'tweeter_hpf_hz'),
                   GROUP_DELAY: ('freq_min_hz', 'freq_max_hz', 'points')}
        cases = [(tool, name, NOT_NUMBERS) for tool, names in numbers.items() for name in names]
        cases += [(tool, name, NOT_OBJECTS) for tool in SPATIAL_NAMES
                  for name, item in tools.BY_NAME[tool].schema['properties'].items() if item['type'] == 'object']
        cases += [(tool, name, (None, {}, 'a', 5, True, NAN, [5], [None])) for tool in SPATIAL_NAMES
                  for name, item in tools.BY_NAME[tool].schema['properties'].items() if item['type'] == 'array']
        cases += [(ALIGN, name, NOT_CHOICES) for name in ('pair', 'crossover_topology', 'polarity_a', 'polarity_b')]
        cases += [(MAP, 'grid_x', (1, 21, 4.5)), (MAP, 'grid_y', (1, 21)), (MAP, 'listener_height_m', (0.1, 2.9, 3.1)),
                  (COVERAGE, 'speakers', ([], LAYOUT['speakers'] * 5)), (COVERAGE, 'zones', ([], LAYOUT['zones'] * 7)),
                  (MIRROR, 'workbench_height_m', (-1, 0, 2.5)), (COMB, 'speed_of_sound_mps', (0, 3430)),
                  (ALIGN, 'delay_ms', (-0.001, -5, 200.1)), (ALIGN, 'level_a_db', (0.1, 6, -61)),
                  (ALIGN, 'level_b_db', (0.1, -61)), (ALIGN, 'crossover_hz', (0, 19, 20001)),
                  (ALIGN, 'measured_phase_difference', ([],)),
                  (GROUP_DELAY, 'freq_min_hz', (0, -20, 20000, 100001)), (GROUP_DELAY, 'freq_max_hz', (20, 100001)),
                  (GROUP_DELAY, 'points', (7, 513, 20.5)), (GROUP_DELAY, 'sections', ([HIGHPASS] * 33,)),
                  (GROUP_DELAY, 'measured', ([], reflected(0.5)[:7], reflected(0.5)[::-1]))]
        for tool, name, values in cases:
            for value in values:
                with self.subTest(tool=tool, name=name, value=str(value)[:20] if type(value) is not int else 'int'):
                    self.assertIn(name, self.denied(tool, **{**SPATIAL_VALID[tool], name: value}).message)

    def test_wrong_inner_values(self):
        """The schema leaves these to the engines."""
        measured = [{'freq_hz': 80, 'phase_deg': 10}]
        paths = [(COVERAGE, LAYOUT, path) for path in (
            ('room', 'length_m'), ('speakers', 0, 'x_m'), ('speakers', 0, 'di_db'), ('speakers', 1, 'level_db'),
            ('zones', 0, 'ear_height_m'))]
        paths += [(MAP, SPATIAL_VALID[MAP], ('speakers', 0, 'azimuth_deg')),
                  (ALIGN, {**SUB, 'measured_phase_difference': measured}, ('measured_phase_difference', 0, 'phase_deg')),
                  (GROUP_DELAY, SPATIAL_VALID[GROUP_DELAY], ('sections', 0, 'freq_hz')),
                  (GROUP_DELAY, SPATIAL_VALID[GROUP_DELAY], ('measured', 3, 'magnitude_db'))]
        paths += [(tool, PADDED, path) for tool in (MIRROR, COMB) for path in (
            ('room', 'height_m'), ('speakers', 'left', 'x_m'), ('listener', 'z_m'), ('absorption', 'floor'))]
        for tool, args, path in paths:
            for value in NOT_NUMBERS:
                if value is None and path[-1] == 'level_db':
                    continue  # for this engine None is an optional value that is not given
                with self.subTest(tool=tool, path=path, value=str(value)[:8]):
                    self.denied(tool, **replaced(args, path, value))

    def test_missing_and_unknown_fields(self):
        for name in SPATIAL_NAMES:
            for field in SPATIAL_NEEDED[name]:
                self.assertIn(field, self.denied(name, **without(SPATIAL_VALID[name], field)).message)
            for field in ('apply', 'applied', 'path', 'playback', 'gain_db'):
                self.assertIn(field, self.denied(name, **SPATIAL_VALID[name], **{field: True}).message)
        self.assertIn('workbench_height_m', self.denied(COMB, **STEREO, workbench_height_m=0.9).message)
        self.assertIn('listener_height_m', self.denied(COVERAGE, **LAYOUT, listener_height_m=1.2).message)

    def test_inner_fields_and_reasons(self):
        bench, twin = LAYOUT['speakers'][0], replaced(LAYOUT, ('speakers', 1, 'name'), 'Bench')
        for tool, args, text, reason in (
                (COVERAGE, replaced(LAYOUT, ('speakers', 0, 'level_db'), 3), 'boost', None),
                (COVERAGE, replaced(LAYOUT, ('speakers', 0, 'delay_ms'), -1), 'delay_ms', None),
                (COVERAGE, replaced(LAYOUT, ('speakers', 0, 'x_m'), 8), 'outside the room', None),
                (COVERAGE, replaced(LAYOUT, ('speakers', 0, 'type'), 'laser'), 'type', None),
                (COVERAGE, replaced(LAYOUT, ('speakers', 0, 'gain_db'), 3), 'unknown field', None),
                (COVERAGE, replaced(LAYOUT, ('speakers', 0), {**bench, 'q': 5}), 'either di_db or q', None),
                (COVERAGE, replaced(LAYOUT, ('speakers', 0), without(bench, 'z_m')), 'z_m', 'missing_parameter'),
                (COVERAGE, replaced(LAYOUT, ('zones', 0, 'primary'), 1), 'primary', None),
                (COVERAGE, twin, 'every name must be different', None),
                (MAP, {**LAYOUT, 'room': without(GARAGE, 'height_m')}, 'height_m', 'missing_parameter'),
                (MIRROR, {**STEREO, 'listener': spot(2, 0.5)}, 'listener.y_m', None),
                (MIRROR, {**STEREO, 'absorption': {'floor': 1.1}}, 'absorption.floor', None),
                (MIRROR, {**STEREO, 'absorption': {'window': 0.5}}, 'absorption', None),
                (COMB, {**STEREO, 'speakers': {'left': spot(3, 0.8), 'right': spot(1, 0.8)}}, 'left.x_m', None),
                (COMB, {**STEREO, 'speakers': {'left': spot(1, 0.8)}}, 'right', None),
                (COMB, {**STEREO, 'room': {**STEREO['room'], 'rt60_s': 1}}, 'room', None),
                (ALIGN, {'pair': 'sub_main'}, 'crossover_topology', None),
                (ALIGN, without(SUB, 'crossover_hz'), 'crossover_hz', None),
                (ALIGN, {**SUB, 'tweeter_hpf_hz': 2000}, 'biamp', None),
                (ALIGN, {'pair': 'biamp', 'crossover_topology': 'LR4', 'crossover_hz': 700}, '800 Hz', None),
                (ALIGN, {**NO_HIGHPASS, 'tweeter_hpf_hz': 799}, 'tweeter_hpf_hz', None),
                (GROUP_DELAY, {}, 'sections or measured', None), (GROUP_DELAY, {'sections': []}, 'sections', None),
                (GROUP_DELAY, {'sections': [{'type': 'peq'}]}, 'sections[0].type', None),
                (GROUP_DELAY, {'sections': [{**HIGHPASS, 'gain_db': 3}]}, 'unknown key', None),
                (GROUP_DELAY, {'sections': [{'type': 'allpass', 'order': 1, 'freq_hz': 80, 'q': 1}]}, 'second-order', None)):
            with self.subTest(tool=tool, text=text):
                error = self.denied(tool, **args)
                self.assertIn(text, error.message)
                self.assertEqual(error.details, {'reason': reason} if reason else {})

    def test_the_limits_themselves_are_accepted(self):
        for tool, args in ((MAP, {**LAYOUT, 'grid_x': 2, 'grid_y': 20, 'listener_height_m': 0.2}),
                           (ALIGN, {**SUB, 'delay_ms': 0, 'level_a_db': 0, 'level_b_db': -60}),
                           (ALIGN, {**SUB, 'delay_ms': 200}), (ALIGN, {**SUB, 'crossover_hz': 20}),
                           (ALIGN, {**NO_HIGHPASS, 'tweeter_hpf_hz': 800}),
                           (GROUP_DELAY, {'sections': [HIGHPASS], 'points': 8, 'freq_min_hz': 1, 'freq_max_hz': 100000})):
            self.call(tool, **args)

    def test_a_wrong_engine_result_is_not_returned(self):
        for name in SPATIAL_NAMES:
            good = run_spatial(name, SPATIAL_VALID[name])
            for broken, bad in (('applied', {**good, 'applied': True}), ('applied', without(good, 'applied')),
                                ('live_sound_changed', {**good, 'live_sound_changed': None}),
                                ('live_sound_changed', without(good, 'live_sound_changed')),
                                ('applied', {**good, 'extra': [{'applied': True}]}),
                                ('trim_db', {**good, 'extra': [{'trim_db': 0.1}]}),
                                ('recommended_trim_db', {**good, 'recommended_trim_db': {'left': 0.0, 'right': 0.1}}),
                                ('max_eq_gain_db', {**good, 'max_eq_gain_db': 3.0}),
                                ('max_recommended_gain_db', {**good, 'max_recommended_gain_db': NAN})):
                with self.subTest(name=name, broken=broken), \
                        mock.patch.object(*SPATIAL_ENGINE[name], return_value=bad):
                    error = self.denied(name, 'unsafe_parameter', **SPATIAL_VALID[name])
                    self.assertEqual(error.details['broken_limits'], [broken])


class SpatialAudits(SpatialCase):
    CASES = [case for case in SPATIAL_CASES if case[0] in SPATIAL_AUDITS]

    def results(self):
        """(tool, its audit, whole answer, engine result) of a safe case of every tool that can be audited."""
        for name, audit in SPATIAL_AUDITS.items():
            whole = self.call(name, **SPATIAL_VALID[name])
            yield name, audit, whole, whole[SPATIAL_RESULTS[name]]

    def test_genuine_results(self):
        for name, args, verdict, _, safe in self.CASES:
            whole = json.loads(json.dumps(self.call(name, **args)))
            inner = whole[SPATIAL_RESULTS[name]]
            with self.subTest(name=name, verdict=verdict):
                reports = [self.audited(SPATIAL_AUDITS[name], plan, safe) for plan in (whole, inner)]
                self.assertEqual(reports[0], reports[1])
                self.assertEqual(reports[1], run_spatial(SPATIAL_AUDITS[name], {'plan': inner}))

    def test_marked_as_applied(self):
        for name, audit, whole, inner in self.results():
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'false'):
                    with self.subTest(name=name, flag=flag, value=value):
                        self.audited(audit, replaced(whole, (flag,), value), False)
                        self.audited(audit, replaced(whole, (SPATIAL_RESULTS[name], flag), value), False)
                        self.audited(audit, {**inner, flag: value}, False)

    def test_a_changed_answer(self):
        for name, audit, whole, inner in self.results():
            for changed in ({**whole, 'safe': False}, {**whole, 'ok': 1}, {**whole, 'playback_started': True},
                            {**whole, 'gain_db': 3}):
                with self.subTest(name=name):
                    self.audited(audit, changed, False)
            self.audited(audit, {**inner, 'note': 'x'}, False)
            self.audited(audit, without(inner, 'inputs'), False)

    def test_changed_values(self):
        for name, path, value in (
                (COVERAGE, ('verdict',), 'warn'), (COVERAGE, ('zones', 0, 'spl_db'), 50.0),
                (COVERAGE, ('max_recommended_gain_db',), 6.0), (COVERAGE, ('inputs', 'speakers', 0, 'azimuth_deg'), 90),
                (COVERAGE, ('inputs', 'speakers', 0, 'level_db'), 3), (COVERAGE, ('warnings',), ['x']),
                (MIRROR, ('verdict',), 'comb_filtering_risk'), (MIRROR, ('reflections', 0, 'delay_ms'), 40.0),
                (MIRROR, ('reflections', 0, 'delay_ms'), -1.0), (MIRROR, ('reflections', 0, 'mirror_point', 'y_m'), 0.1),
                (MIRROR, ('inputs', 'absorption', 'floor'), 0.03), (MIRROR, ('inputs', 'listener', 'x_m'), NAN),
                (COMB, ('itd_ms',), 0.5), (COMB, ('recommended_trim_db', 'left'), 3.0),
                (COMB, ('recommended_delay_ms', 'left'), -0.5), (COMB, ('inputs', 'listener', 'x_m'), 2.6),
                (ALIGN, ('null_depth_db',), 3.0), (ALIGN, ('recommended', 'max_eq_gain_db'), 6.0),
                (ALIGN, ('recommended', 'delay_adjust_ms'), -1.0), (ALIGN, ('inputs', 'polarity_b'), 'inverted'),
                (ALIGN, ('inputs', 'level_a_db'), 3), (ALIGN, ('inputs', 'delay_ms'), -1),
                (GROUP_DELAY, ('verdict',), 'not_evaluated'), (GROUP_DELAY, ('max_eq_gain_db',), 3.0),
                (GROUP_DELAY, ('group_delay', 'peak', 'group_delay_ms'), 0.0),
                (GROUP_DELAY, ('measured_dips', 0, 'classification'), 'inconclusive'),
                (GROUP_DELAY, ('inputs', 'sections', 0, 'freq_hz'), 30)):
            with self.subTest(name=name, path=path, value=value):
                whole = self.call(name, **SPATIAL_VALID[name])
                self.audited(SPATIAL_AUDITS[name], replaced(whole, (SPATIAL_RESULTS[name], *path), value), False)
                self.audited(SPATIAL_AUDITS[name], replaced(whole[SPATIAL_RESULTS[name]], path, value), False)

    def test_a_hidden_risk(self):
        """A bad result that is made to look good."""
        for name, args, verdict in ((COVERAGE, DULL, 'pass'), (COVERAGE, LOW, 'pass'), (MIRROR, STEREO, 'well_controlled'),
                                    (COMB, OFFSET, 'symmetric'), (ALIGN, FLIPPED, 'aligned'),
                                    (GROUP_DELAY, BOOMY, 'below_threshold')):
            whole = self.call(name, **args)
            inner = {**whole[SPATIAL_RESULTS[name]], 'verdict': verdict, 'warnings': []}
            inner.update({key: value for key, value in (('ok', True), ('violations', [])) if key in inner})
            with self.subTest(name=name):
                self.audited(SPATIAL_AUDITS[name], inner, False)
                self.audited(SPATIAL_AUDITS[name], {**whole, 'safe': True, SPATIAL_RESULTS[name]: inner}, False)

    def test_imaging_results_need_every_field(self):
        for name in (MIRROR, COMB):
            inner = self.call(name, **SPATIAL_VALID[name])[SPATIAL_RESULTS[name]]
            for field in inner:
                self.audited(IMAGING_AUDIT, without(inner, field), False)

    def test_coverage_plans(self):
        self.audited(COVERAGE_AUDIT, LAYOUT, True)
        self.audited(COVERAGE_AUDIT, DULL, False)
        self.audited(COVERAGE_AUDIT, {**LAYOUT, 'claimed': {'verdict': 'pass'}}, True)
        self.audited(COVERAGE_AUDIT, {**LAYOUT, 'claimed': {'verdict': 'fail'}}, False)
        self.audited(COVERAGE_AUDIT, {**LAYOUT, 'eq': [{'freq_hz': 4000, 'gain_db': -3}]}, True)
        boost = self.audited(COVERAGE_AUDIT, {**LAYOUT, 'eq': [{'freq_hz': 4000, 'gain_db': 0.5}]}, False)
        self.assertEqual({check['name']: check['status'] for check in boost['checks']}['eq_cut_only'], 'fail')
        self.audited(COVERAGE_AUDIT, {**LAYOUT, 'adjustments': [{'speaker': 'Bench', 'toe_in_delta_deg': 150}]}, False)

    def test_a_map_cannot_be_audited(self):
        whole = self.call(MAP, **SPATIAL_VALID[MAP])
        for plan in (whole, whole['map']):
            self.audited(COVERAGE_AUDIT, plan, False)

    def test_phase_plans(self):
        plan = {'summation': {'inputs': SUB}, 'group_delay': {'inputs': {'sections': [HIGHPASS]}},
                'eq': [{'freq_hz': 60, 'gain_db': -3, 'q': 2}], 'applied': False}
        self.audited(PHASE_AUDIT, plan, True)
        self.audited(PHASE_AUDIT, {'summation': self.call(ALIGN, **SUB)['summation'],
                                   'group_delay': self.call(GROUP_DELAY, **BOOMY)['group_delay']}, True)
        for path, value in ((('eq', 0, 'gain_db'), 0.5), (('applied',), True), (('summation', 'inputs'), NO_HIGHPASS),
                            (('summation', 'inputs'), {**SUB, 'delay_ms': -1}), (('group_delay', 'inputs'), {}),
                            (('foo',), 1)):
            with self.subTest(path=path):
                self.audited(PHASE_AUDIT, replaced(plan, path, value), False)
        # Without the recommended change it is the given configuration that counts.
        violations = self.audited(PHASE_AUDIT, {'summation': {'inputs': FLIPPED}}, False)['violations']
        self.assertIn('cancellation', ' '.join(violations))

    def test_garbage_and_foreign_results(self):
        nested = 0
        for _ in range(60):
            nested = {'a': nested}
        for audit in AUDIT_NAMES:
            foreign = [plan for _, other, whole, inner in self.results() if other != audit for plan in (whole, inner)]
            for plan in ({}, {'foo': 1}, {'kind': []}, {'report_type': []}, {'inputs': None}, {'applied': NAN}, nested,
                         self.call(audit, plan={}), {name: {} for name in SPATIAL_RESULTS.values()}, *foreign):
                with self.subTest(audit=audit, plan=str(plan)[:40]):
                    self.audited(audit, plan, False)

    def test_an_engine_that_raises_is_a_failed_audit(self):
        for name in AUDIT_NAMES:
            for error in (RuntimeError('private text'), RecursionError()):
                with mock.patch.object(*SPATIAL_ENGINE[name], side_effect=error):
                    result = self.call(name, **SPATIAL_VALID[name])
                self.assertEqual((result['safe'], result['audit']['status']), (False, 'fail'))
                self.assertNotIn('private text', json.dumps(result))
                usual = run_spatial(name, {'plan': {}})
                self.assertLessEqual(set(usual), set(result['audit']))
                if 'checks' in usual:
                    self.assertIs(type(result['audit']['checks']), type(usual['checks']))
                    self.assertEqual(len(result['audit']['checks']), len(usual['checks']))
            for broken in (None, {}, []):
                with mock.patch.object(*SPATIAL_ENGINE[name], return_value=broken):
                    self.assertIs(self.call(name, **SPATIAL_VALID[name])['safe'], False)


@unittest.skipUnless(HAVE_SDK, 'MCP SDK not installed in this interpreter (pip install -r requirements.txt)')
class SpatialTransport(SpatialCase):
    session = Transport.session

    def test_round_trip_in_both_modes(self):
        for worker in (None, fakes.FakeWorker()):
            h = fakes.Harness(self, fakes.READ_ONLY, worker=worker)
            rpc = self.session(h)
            listed = {tool['name']: tool for tool in rpc('tools/list')['tools']}
            for name in SPATIAL_NAMES:
                with self.subTest(name=name, worker=worker is not None):
                    self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                    self.assertEqual(listed[name]['inputSchema'], tools.BY_NAME[name].schema)
                    answer = rpc('tools/call', name=name, arguments=SPATIAL_VALID[name])
                    self.assertFalse(answer['isError'])
                    self.assertIs(self.answered(name, answer['structuredContent'])['safe'], True)
                    if name in SPATIAL_AUDITS:
                        audit = rpc('tools/call', name=SPATIAL_AUDITS[name], arguments={'plan': answer['structuredContent']})
                        self.assertIs(audit['structuredContent']['safe'], True)
                    refused = rpc('tools/call', name=name, arguments={**SPATIAL_VALID[name], 'apply': True})
                    self.assertTrue(refused['isError'])
                    self.assertEqual(refused['structuredContent']['error']['code'], 'invalid_argument')
            for name, args, _, safe, _ in SPATIAL_CASES:
                answer = rpc('tools/call', name=name, arguments=args)
                self.assertFalse(answer['isError'])
                self.assertIs(self.answered(name, answer['structuredContent'])['safe'], safe)
            self.silent(h)


# ---- hardware lists, DSP configurations and level matching -----------------------------------
BOM_NAMES = ('bom_check_compatibility', 'bom_budget_plan', 'bom_audit', 'dsp_lint_check', 'dsp_lint_chain_response',
             'dsp_lint_diff', 'abx_level_match')
CHAIN, BUDGET, BOM_AUDIT, LINT, RESPONSE, DIFF, MATCH = BOM_NAMES
BOM_AUDITS = {CHAIN: BOM_AUDIT, BUDGET: BOM_AUDIT, MATCH: ABX_AUDIT}  # nothing audits a DSP report
BOM_RESULTS = {CHAIN: 'compatibility', BUDGET: 'budget', BOM_AUDIT: 'audit', LINT: 'lint', RESPONSE: 'response',
               DIFF: 'diff', MATCH: 'level_match', ABX_AUDIT: 'audit'}
BOM_ENGINE = {CHAIN: (bom, 'validate_signal_chain'), BUDGET: (bom, 'evaluate_bom_budget'), BOM_AUDIT: (bom, 'audit_bom_plan'),
              LINT: (dl, 'lint_dsp_config'), RESPONSE: (dl, 'analyze_chain_response'), DIFF: (dl, 'diff_dsp_configs'),
              MATCH: (lt, 'compute_level_match')}
BOM_FIELDS = {CHAIN: set(bom._CHAIN_FIELDS), BUDGET: set(bom._BUDGET_FIELDS), BOM_AUDIT: {'plan'},
              **{name: set(inspect.signature(getattr(*BOM_ENGINE[name])).parameters)
                 for name in (LINT, RESPONSE, DIFF, MATCH)}}
BOM_NEEDED = {CHAIN: ['topology', 'dac', 'amps', 'speakers'], BUDGET: ['items', 'budget_usd', 'topology'],
              BOM_AUDIT: ['plan'], LINT: ['config'], RESPONSE: ['config'], DIFF: ['before_config', 'after_config'],
              MATCH: ['configs']}


def hardware(topology, *roles, **extras):
    """A signal chain without any trouble."""
    return {'topology': topology,
            'dac': {'channels': 8, 'output_type': 'balanced', 'max_output_vrms': 2, 'sample_rate_hz': 48000},
            'amps': [{'name': 'Amplifier', 'channels': len(roles), 'rated_watts_8ohm': 60, 'rated_watts_4ohm': 100,
                      'min_load_ohm': 4, 'input_sensitivity_vrms': 1, 'input_type': 'balanced'}],
            'speakers': [{'name': f'{role} {index}', 'role': role, 'nominal_ohm': 8, 'rms_watts': 60,
                          'sensitivity_db_1w1m': 90} for index, role in enumerate(roles)],
            'cables': {'speaker_awg': 14},
            'bringup_accessories': {'measurement_mic': True, 'gfci_circuit': True, **extras}}


def shopping(topology='2.0', budget=1000, **more):
    prices = {'host_dac': 120, 'amplification': 200, 'speakers': 350, 'cables_wiring': 50, 'measurement_calibration': 80}
    return {'items': [{'category': name, 'name': f'Some {name}', 'qty': 1, 'unit_price_usd': price}
                      for name, price in prices.items()], 'budget_usd': budget, 'topology': topology, **more}


def camilla(*filters, clip=0.0):
    """One channel through these biquads and a limiter."""
    named = {f'f{index}': {'type': 'Biquad', 'parameters': item} for index, item in enumerate(filters)}
    named['limit'] = {'type': 'Limiter', 'parameters': {'clip_limit': clip}}
    return {'devices': {'samplerate': 48000, 'capture': {'channels': 1}, 'playback': {'channels': 1}},
            'filters': named, 'pipeline': [{'type': 'Filter', 'channels': [0], 'names': list(named)}]}


def peaking(gain):
    return {'type': 'Peaking', 'freq': 1000, 'q': 1, 'gain': gain}


STEREO_CHAIN = hardware('2.0', 'main', 'main')
BIAMP_ROLES = ('woofer', 'woofer', 'tweeter', 'tweeter')
BIAMP_CHAIN = hardware('biamp', *BIAMP_ROLES, tweeter_protection_cap_uf=20)
UNPROTECTED = hardware('biamp', *BIAMP_ROLES)
NO_GFCI = hardware('2.0', 'main', 'main', gfci_circuit=False)
OVERLOAD = replaced(STEREO_CHAIN, ('speakers', 0, 'nominal_ohm'), 2)
FLAT, CUT, BOOST = camilla(), camilla(peaking(-3)), camilla(peaking(6))
TWEETER = camilla({'type': 'Highpass', 'freq': 2000, 'q': 0.7071})
UNKNOWN = {**FLAT, 'filters': {**FLAT['filters'], 'limit': {'type': 'Loudness', 'parameters': {}}}}
FAR = replaced(CONFIGS, (1, 'measured_spl_db'), 110)
# (tool, arguments, status or verdict, safe)
BOM_CASES = (
    (CHAIN, STEREO_CHAIN, 'pass', True), (CHAIN, BIAMP_CHAIN, 'pass', True), (CHAIN, OVERLOAD, 'fail', False),
    (CHAIN, replaced(STEREO_CHAIN, ('cables', 'speaker_awg'), 24), 'warn', True),
    (CHAIN, UNPROTECTED, 'warn', False), (CHAIN, NO_GFCI, 'warn', False),
    (CHAIN, hardware('biamp', *BIAMP_ROLES, tweeter_protection_cap_uf=200), 'warn', False),
    (CHAIN, without(STEREO_CHAIN, 'bringup_accessories'), 'warn', True),
    (BUDGET, shopping(), 'pass', True), (BUDGET, shopping(budget=500), 'fail', False),
    (BUDGET, replaced(shopping(budget=780), ('items', 4, 'required'), False), 'fail', False),
    (BUDGET, shopping('biamp'), 'warn', False), (BUDGET, shopping('biamp', tweeter_protection_cap=True), 'pass', True),
    (BUDGET, replaced(shopping(), ('items', 1, 'category'), 'speakers'), 'fail', False),
    (LINT, {'config': FLAT}, 'pass', True), (LINT, {'config': BOOST}, 'fail', False), (LINT, {'config': {}}, 'fail', False),
    (LINT, {'config': camilla(clip=3)}, 'fail', False), (LINT, {'config': FLAT, 'tweeter_channels': [0]}, 'fail', False),
    (LINT, {'config': TWEETER, 'tweeter_channels': [0]}, 'pass', True),
    (LINT, {'config': TWEETER, 'speaker_mode': 'biamp'}, 'warn', True),
    (LINT, {'config': {'config': FLAT}}, 'pass', True),
    (RESPONSE, {'config': CUT}, None, True), (RESPONSE, {'config': BOOST}, None, False),
    (RESPONSE, {'config': UNKNOWN}, None, False),
    (DIFF, {'before_config': FLAT, 'after_config': CUT}, 'pass', True),
    (DIFF, {'before_config': CUT, 'after_config': FLAT}, 'warn', True),
    (DIFF, {'before_config': FLAT, 'after_config': BOOST}, 'fail', False),
    (DIFF, {'before_config': BOOST, 'after_config': FLAT}, 'pass', True),
    (DIFF, {'before_config': {}, 'after_config': FLAT}, 'warn', True),
    (DIFF, {'before_config': FLAT, 'after_config': {}}, 'fail', False),
    (MATCH, {'configs': CONFIGS}, 'pass', True), (MATCH, {'configs': FAR}, 'fail', False),
    (MATCH, {'configs': replaced(CONFIGS, (1, 'measured_spl_db'), 95)}, 'warn', True))
BOM_VALID = {CHAIN: STEREO_CHAIN, BUDGET: shopping(), LINT: {'config': CUT}, RESPONSE: {'config': CUT},
             DIFF: {'before_config': FLAT, 'after_config': CUT}, MATCH: {'configs': CONFIGS}}


def run_bom(name, args):
    module, function = BOM_ENGINE[name]
    function = getattr(module, function)
    return function(**args) if name in (LINT, RESPONSE, DIFF, MATCH) else function(args)


def claim(inner):
    """What the BOM engine audits."""
    return {'kind': inner['kind'], 'inputs': inner['inputs'], 'result': inner}


BOM_VALID[BOM_AUDIT] = {'plan': run_bom(CHAIN, STEREO_CHAIN)}


class BomLinterCase(ToolCase):
    def answered(self, tool, result):
        inner = result[BOM_RESULTS[tool]]
        self.assertEqual(set(result), {'ok', 'safe', BOM_RESULTS[tool], 'applied', 'playback_started', 'live_sound_changed'})
        self.assertIs(result['ok'], True)
        self.assertIs(type(result['safe']), bool)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        for name in ('applied', 'live_sound_changed'):
            self.assertIs(inner[name], False)
        if inner.get('violations') or not inner['ok']:
            self.assertIs(result['safe'], False)
        self.nothing_applied(result)
        return result

    def audited(self, tool, plan, safe):
        result = self.call(tool, plan=plan)
        self.assertIs(result['safe'], safe, result['audit']['violations'])
        return result['audit']


class BomLinterRegistration(BomLinterCase):
    def test_order_and_count(self):
        order = list(tools.TOOL_NAMES)
        self.assertEqual((len(order), len(set(order))), (197, 197))
        first = order.index('phase_plan_audit') + 1
        self.assertEqual(tuple(order[first:first + 7]), BOM_NAMES)
        self.assertEqual(sum(tool.access == tools.READ for tool in tools.TOOLS), 136)

    def test_read_only_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in BOM_NAMES:
                self.assertEqual((listed[name]['access'], listed[name]['enabled']), (tools.READ, True))
                self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                self.assertIs(listed[name]['annotations']['destructiveHint'], False)
                self.assertIs(listed[name]['annotations']['openWorldHint'], False)

    def test_schemas(self):
        listed = {item['name']: item for item in tools.registry()}
        for name in BOM_NAMES:
            with self.subTest(name=name):
                tool = tools.BY_NAME[name]
                check_schema(tool.schema)
                validate(tool.schema, BOM_VALID[name])
                self.assertEqual((set(tool.schema['properties']), list(tool.schema.get('required', []))),
                                 (BOM_FIELDS[name], BOM_NEEDED[name]))
                self.assertIs(tool.schema['additionalProperties'], False)
                self.assertTrue(tool.description.endswith(tools.PLAN_NOTE))
                self.assertIsNone(listed[name]['canonical'])
                self.assertNotIn(name, REGISTRY.names())
                for field, item in tool.schema['properties'].items():
                    self.assertTrue(item.get('description'), field)
                    if item['type'] == 'object':
                        self.assertEqual(set(item), {'type', 'description'}, field)
                    elif item['type'] == 'array':
                        self.assertEqual((set(item), set(item['items'])), ({'type', 'items', 'description'}, {'type'}), field)

    def test_the_descriptions_name_the_inner_fields(self):
        for tool, field, names in (
                (CHAIN, 'dac', (*bom._DAC_RULES, *bom.CONNECTIONS)), (CHAIN, 'amps', (*bom._AMP_RULES, *bom.CONNECTIONS)),
                (CHAIN, 'speakers', (*bom._SPEAKER_RULES, *bom.ROLES)), (CHAIN, 'cables', bom._CABLE_FIELDS),
                (CHAIN, 'bringup_accessories', bom._ACCESSORY_FIELDS),
                (BUDGET, 'items', (*bom._ITEM_FIELDS, *bom.CATEGORIES)), (BOM_AUDIT, 'plan', (*bom._PLAN_FIELDS, *bom.KINDS)),
                (LINT, 'config', ('devices', 'filters', 'mixers', 'pipeline')),
                (MATCH, 'configs', ('id', 'label', *lt.METRICS))):
            text = tools.BY_NAME[tool].schema['properties'][field]['description']
            for name in names:
                with self.subTest(tool=tool, field=field, name=name):
                    self.assertRegex(text, rf'\b{name}\b')

    def test_the_choices_and_defaults_are_those_of_the_engines(self):
        for tool, field, choices in ((CHAIN, 'topology', bom.TOPOLOGIES), (BUDGET, 'topology', bom.TOPOLOGIES),
                                     (LINT, 'speaker_mode', dl.SPEAKER_MODES), (DIFF, 'speaker_mode', dl.SPEAKER_MODES)):
            self.assertEqual(tools.BY_NAME[tool].schema['properties'][field]['enum'], list(choices))
            for choice in choices:
                self.assertEqual(self.call(tool, **{**BOM_VALID[tool], field: choice})[BOM_RESULTS[tool]]['inputs'][field],
                                 choice)
        for name in (LINT, RESPONSE, DIFF, MATCH):
            for field, parameter in inspect.signature(getattr(*BOM_ENGINE[name])).parameters.items():
                if type(parameter.default) in (int, float):
                    self.assertRegex(tools.BY_NAME[name].schema['properties'][field]['description'],
                                     rf'Default {parameter.default:g}\b')

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            for topic in ('hardware bill of materials and signal-chain compatibility',
                          'DSP configuration linting and comparison', 'loudness matching for listening tests'):
                self.assertIn(topic, acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in BOM_NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_module_opens_nothing(self):
        nodes = list(ast.walk(ast.parse(Path(bom_linter_ops.__file__).read_text(encoding='utf-8'))))
        plain = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
        relative = {(node.level, node.module or alias.name) for node in nodes if isinstance(node, ast.ImportFrom)
                    for alias in node.names}
        self.assertEqual(plain, {'contextlib'})
        self.assertEqual(relative, {(2, 'bom_advisor'), (2, 'dsp_linter'), (1, 'acoustics_ops'), (1, 'errors'),
                                    (1, 'field_advisor_ops'), (1, 'loudness_ops')})
        self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})

    def test_the_calls_open_nothing(self):
        refused = AssertionError('the tool opened something')
        with mock.patch('builtins.open', side_effect=refused), mock.patch('os.open', side_effect=refused), \
                mock.patch('socket.socket', side_effect=refused), mock.patch('subprocess.Popen', side_effect=refused):
            for name in BOM_NAMES:
                self.assertIs(tools.BY_NAME[name].handler(None, copy.deepcopy(BOM_VALID[name]))['safe'], True, name)


class BomLinterResults(BomLinterCase):
    def test_the_same_in_every_mode(self):
        answers = []
        for h in self.servers():
            answers.append([self.call(name, h, **BOM_VALID[name]) for name in BOM_NAMES]
                           + [self.call(name, h, **args) for name, args, *_ in BOM_CASES])
            self.assertTrue(all(answer['safe'] for answer in answers[-1][:7]))
        self.assertEqual(len(answers), 4)
        for other in answers[1:]:
            self.assertEqual(other, answers[0])

    def test_verdicts_and_results_of_the_engines(self):
        for number, (name, args, verdict, safe) in enumerate(BOM_CASES):
            with self.subTest(number=number, name=name, verdict=verdict, safe=safe):
                answer = self.call(name, **args)
                result = answer[BOM_RESULTS[name]]
                self.assertEqual((result.get('status' if 'status' in result else 'verdict'), answer['safe']), (verdict, safe))
                self.assertEqual(result, run_bom(name, args))

    def test_every_option_reaches_the_engine(self):
        options = {'sample_rate_hz': 44100, 'speaker_mode': 'biamp', 'tweeter_channels': [1, 'High'],
                   'tweeter_hpf_floor_hz': 1500, 'ported_sub_channels': [0], 'port_tuning_hz': 30, 'max_gain_db': -1}
        for name, args in (
                (CHAIN, {**BIAMP_CHAIN, 'distance_m': 5, 'f_protect_hz': 1500,
                         'cables': {'interconnect_length_m': 2, 'interconnect_type': 'unbalanced', 'speaker_run_m': 9,
                                    'speaker_awg': 12}}),
                (BUDGET, shopping('biamp', measurement_mic=True, tweeter_protection_cap=True)),
                (LINT, {'config': TWEETER, **options}), (DIFF, {**BOM_VALID[DIFF], **options}),
                (MATCH, {'configs': CONFIGS, 'tolerance_db': 0.5, 'max_cut_db': 1})):
            result = self.call(name, **args)[BOM_RESULTS[name]]
            self.assertEqual(set(args), BOM_FIELDS[name])
            self.assertEqual(result, run_bom(name, args))
            for field, value in args.items():
                if not field.endswith('config'):
                    self.assertIn(field, result['inputs'])
                    if type(value) in (int, float, str, bool):
                        self.assertEqual(result['inputs'][field], value)
        bare = without(CUT, 'devices')
        response = self.call(RESPONSE, config=bare, sample_rate_hz=96000, frequencies_hz=[100, 1000])['response']
        self.assertEqual((response['sample_rate_hz'], response['frequencies_hz']), (96000, [100, 1000]))
        self.assertAlmostEqual(response['channels'][0]['magnitude_db'][1], -3, places=3)

    def test_hardware(self):
        self.assertIn('minimum load', ' '.join(self.call(CHAIN, **OVERLOAD)['compatibility']['violations']))
        for args in (UNPROTECTED, NO_GFCI):  # the parts fit, but this is no plan to switch on
            answer = self.call(CHAIN, **args)
            self.assertEqual((answer['compatibility']['compatible'], answer['safe']), (True, False))
        self.assertEqual(self.call(BUDGET, **shopping(budget=500))['budget']['verdict'], 'over_budget')

    def test_dsp(self):
        self.assertEqual({check['name']: check['status'] for check in self.call(LINT, config=FLAT)['lint']['checks']}
                         ['tweeter_highpass'], 'skipped')
        self.assertIs(self.call(LINT, config=BOOST, max_gain_db=6)['safe'], True)
        self.assertAlmostEqual(self.call(RESPONSE, config=BOOST)['response']['channels'][0]['peak_gain_db'], 6, places=2)
        louder = self.call(DIFF, before_config=CUT, after_config=FLAT)
        self.assertEqual((louder['safe'], louder['diff']['safer_or_equal']), (True, False))

    def test_level_match(self):
        rows = self.call(MATCH, configs=CONFIGS)['level_match']['configs']
        self.assertEqual([row['trim_db'] for row in rows], [0, -2])
        planned = run_engine(PLAN, VALID[PLAN])['level_match']
        self.assertEqual(self.call(MATCH, configs=CONFIGS)['level_match'], planned)


class BomLinterRefusals(BomLinterCase):
    def test_wrong_types_and_ranges(self):
        numbers = {CHAIN: ('distance_m', 'f_protect_hz'), BUDGET: ('budget_usd',), RESPONSE: ('sample_rate_hz',),
                   MATCH: ('tolerance_db', 'max_cut_db'),
                   **dict.fromkeys((LINT, DIFF), ('sample_rate_hz', 'tweeter_hpf_floor_hz', 'port_tuning_hz', 'max_gain_db'))}
        cases = [(tool, name, NOT_NUMBERS) for tool, names in numbers.items() for name in names]
        cases += [(tool, name, NOT_OBJECTS) for tool in BOM_NAMES
                  for name, item in tools.BY_NAME[tool].schema['properties'].items() if item['type'] == 'object']
        cases += [(tool, name, (None, {}, 'a', 5, True, NAN, [], [None], [{}])) for tool in BOM_NAMES
                  for name, item in tools.BY_NAME[tool].schema['properties'].items() if item['type'] == 'array']
        cases += [(CHAIN, 'topology', NOT_CHOICES), (BUDGET, 'topology', NOT_CHOICES), (LINT, 'speaker_mode', NOT_CHOICES),
                  (BUDGET, 'measurement_mic', (None, 0, 'yes')), (BUDGET, 'tweeter_protection_cap', (None, 1, 'no')),
                  (CHAIN, 'speakers', (STEREO_CHAIN['speakers'] * 17,)), (CHAIN, 'amps', (STEREO_CHAIN['amps'] * 17,)),
                  (BUDGET, 'items', (shopping()['items'] * 21,)), (BUDGET, 'budget_usd', (0, -5)),
                  (LINT, 'max_gain_db', (12.1,)), (LINT, 'tweeter_hpf_floor_hz', (799,)), (LINT, 'sample_rate_hz', (48000.5, 1)),
                  (LINT, 'tweeter_channels', ([64], [-1], [True], ['a\n'], [0] * 65)),
                  (RESPONSE, 'frequencies_hz', ([0], [NAN], [24001], ['a'], [100] * 513)),
                  (MATCH, 'configs', (CONFIGS[:1], CONFIGS * 4)), (MATCH, 'max_cut_db', (0, 61)),
                  (MATCH, 'tolerance_db', (-0.1, 3.1))]
        for tool, name, values in cases:
            for value in values:
                with self.subTest(tool=tool, name=name, value=str(value)[:20] if type(value) is not int else 'int'):
                    self.assertIn(name, self.denied(tool, **{**BOM_VALID[tool], name: value}).message)

    def test_missing_and_unknown_fields(self):
        for name in BOM_NAMES:
            for field in BOM_NEEDED[name]:
                self.assertIn(field, self.denied(name, **without(BOM_VALID[name], field)).message)
            for field in ('apply', 'applied', 'path', 'playback', 'gain_db'):
                self.assertIn(field, self.denied(name, **BOM_VALID[name], **{field: True}).message)

    def test_inner_fields_and_reasons(self):
        for tool, args, text, reason in (
                (CHAIN, replaced(STEREO_CHAIN, ('dac', 'foo'), 1), 'dac.foo', 'unknown_field'),
                (CHAIN, replaced(STEREO_CHAIN, ('dac',), {}), 'dac.channels', 'missing_field'),
                (CHAIN, replaced(STEREO_CHAIN, ('speakers', 0, 'role'), 'horn'), 'speakers[0].role', None),
                (CHAIN, replaced(STEREO_CHAIN, ('amps', 0, 'min_load_ohm'), NAN), 'amps[0].min_load_ohm', None),
                (BUDGET, replaced(shopping(), ('items', 0, 'unit_price_usd'), -1), 'items[0].unit_price_usd', None),
                (BUDGET, replaced(shopping(), ('items', 0, 'link'), 'x'), 'items[0].link', 'unknown_field'),
                (LINT, {'config': FLAT, 'tweeter_channels': [0], 'ported_sub_channels': [0]}, 'ported_sub_channels', None),
                (RESPONSE, {'config': {}}, 'channels', 'invalid_config'),
                (RESPONSE, {'config': camilla({'type': 'Peaking', 'freq': 1000, 'q': -1, 'gain': 0})}, 'q', 'invalid_config'),
                (MATCH, {'configs': replaced(CONFIGS, (0, 'gain_db'), 3)}, 'configs[0]', None),
                (MATCH, {'configs': replaced(CONFIGS, (1, 'id'), 'a')}, 'unique', None)):
            with self.subTest(tool=tool, text=text):
                error = self.denied(tool, **args)
                self.assertIn(text, error.message)
                self.assertEqual(error.details, {'reason': reason} if reason else {})

    def test_a_wrong_engine_result_is_not_returned(self):
        for name in BOM_NAMES:
            good = run_bom(name, BOM_VALID[name]) if name != BOM_AUDIT else bom.audit_bom_plan(claim(BOM_VALID[name]['plan']))
            self.assertIs(good['ok'], True)
            for broken, bad in (('applied', {**good, 'applied': True}), ('applied', without(good, 'applied')),
                                ('live_sound_changed', {**good, 'live_sound_changed': None}),
                                ('live_sound_changed', without(good, 'live_sound_changed')),
                                ('applied', {**good, 'extra': [{'applied': True}]}),
                                ('trim_db', {**good, 'extra': [{'trim_db': 0.1}]})):
                with self.subTest(name=name, broken=broken), mock.patch.object(*BOM_ENGINE[name], return_value=bad):
                    error = self.denied(name, 'unsafe_parameter', **BOM_VALID[name])
                    self.assertEqual(error.details['broken_limits'], [broken])


class BomLinterAudits(BomLinterCase):
    CASES = [case for case in BOM_CASES if case[0] in BOM_AUDITS]

    def results(self):
        """(tool, its audit, whole answer, engine result) of a safe case of every tool that can be audited."""
        for name, audit in BOM_AUDITS.items():
            whole = self.call(name, **BOM_VALID[name])
            yield name, audit, whole, whole[BOM_RESULTS[name]]

    def test_genuine_results(self):
        """An honest result is genuine, and as safe as the tool said."""
        for name, args, verdict, safe in self.CASES:
            whole = json.loads(json.dumps(self.call(name, **args)))
            inner = whole[BOM_RESULTS[name]]
            with self.subTest(name=name, verdict=verdict, safe=safe):
                reports = [self.audited(BOM_AUDITS[name], plan, safe) for plan in (whole, inner)]
                self.assertEqual(reports[0], reports[1])
                if name == MATCH:
                    self.assertEqual(reports[0], lt.audit_listening_test(inner))
                else:
                    self.assertEqual(reports[0], bom.audit_bom_plan(claim(inner)))
                    self.assertEqual((reports[0]['ok'], reports[0]['recomputed_status']), (True, verdict))
                    # The form of the engine, with the arguments as they were given.
                    self.audited(BOM_AUDIT, {'kind': inner['kind'], 'inputs': args, 'result': inner}, safe)

    def test_marked_as_applied(self):
        for name, audit, whole, inner in self.results():
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'false'):
                    with self.subTest(name=name, flag=flag, value=value):
                        self.audited(audit, replaced(whole, (flag,), value), False)
                        self.audited(audit, replaced(whole, (BOM_RESULTS[name], flag), value), False)
                        report = self.audited(audit, {**inner, flag: value}, False)
                        self.assertEqual({check['name']: check['status'] for check in report['checks']}['read_only'], 'fail')

    def test_nothing_may_be_left_out_or_added(self):
        for name, audit, whole, inner in self.results():
            for changed in ({**whole, 'safe': False}, {**whole, 'ok': 1}, {**whole, 'playback_started': True},
                            {**whole, 'gain_db': 3}, {**inner, 'note': 'x'}, {**inner, 'result': {}}):
                self.audited(audit, changed, False)
            for field in inner:
                with self.subTest(name=name, field=field):
                    self.audited(audit, without(inner, field), False)

    def test_changed_values(self):
        for name, path, value in (
                (CHAIN, ('spl', 'system_max_spl_db'), 120.0), (CHAIN, ('speakers', 0, 'load_ok'), False),
                (CHAIN, ('inputs', 'speakers', 0, 'nominal_ohm'), 2), (CHAIN, ('inputs', 'dac', 'channels'), 1),
                (CHAIN, ('inputs', 'bringup_accessories', 'gfci_circuit'), False), (CHAIN, ('kind',), 'bom_budget'),
                (BUDGET, ('total_cost_usd',), 1.0), (BUDGET, ('inputs', 'budget_usd'), 100),
                (BUDGET, ('inputs', 'items', 0, 'unit_price_usd'), NAN), (BUDGET, ('verdict',), 'over_budget'),
                (MATCH, ('configs', 1, 'trim_db'), 2.0), (MATCH, ('spread_db',), 0.0),
                (MATCH, ('inputs', 'configs', 1, 'measured_spl_db'), 110)):
            with self.subTest(name=name, path=path):
                whole = self.call(name, **BOM_VALID[name])
                self.audited(BOM_AUDITS[name], replaced(whole, (BOM_RESULTS[name], *path), value), False)
                report = self.audited(BOM_AUDITS[name], replaced(whole[BOM_RESULTS[name]], path, value), False)
                self.assertTrue(report['violations'])

    def test_a_hidden_risk(self):
        """A bad result that is made to look good."""
        for name, args in ((CHAIN, OVERLOAD), (CHAIN, UNPROTECTED), (CHAIN, NO_GFCI), (BUDGET, shopping(budget=500)),
                           (BUDGET, shopping('biamp')), (MATCH, {'configs': FAR})):
            whole = self.call(name, **args)
            inner = {**whole[BOM_RESULTS[name]], 'ok': True, 'status': 'pass', 'violations': [], 'warnings': []}
            if 'checks' in inner:
                inner['checks'] = [{**check, 'status': 'pass'} for check in inner['checks']]
            with self.subTest(name=name):
                self.assertIs(self.audited(BOM_AUDITS[name], inner, False)['ok'], False)
                self.audited(BOM_AUDITS[name], {**whole, 'safe': True, BOM_RESULTS[name]: inner}, False)
                self.audited(BOM_AUDITS[name], {**whole, 'safe': True}, False)

    def test_garbage_and_foreign_results(self):
        nested = 0
        for _ in range(60):
            nested = {'a': nested}
        foreign = [self.call(name, **BOM_VALID[name]) for name in (LINT, RESPONSE, DIFF, MATCH)]
        for plan in ({}, {'foo': 1}, {'kind': []}, {'kind': 'signal_chain'}, {'result': {}}, {'applied': NAN}, nested,
                     {'compatibility': {}}, {'compatibility': None, 'budget': []}, self.call(BOM_AUDIT, plan={}),
                     *foreign, *(whole[BOM_RESULTS[name]] for name, whole in zip((LINT, RESPONSE, DIFF, MATCH), foreign))):
            with self.subTest(plan=str(plan)[:40]):
                self.assertTrue(self.audited(BOM_AUDIT, plan, False)['violations'])
        for plan in ({'level_match': {}}, {'level_match': None}, self.call(CHAIN, **STEREO_CHAIN)):
            self.audited(ABX_AUDIT, plan, False)

    def test_an_engine_that_raises_is_a_failed_audit(self):
        for error in (RuntimeError('private text'), RecursionError()):
            with mock.patch.object(*BOM_ENGINE[BOM_AUDIT], side_effect=error):
                result = self.call(BOM_AUDIT, **BOM_VALID[BOM_AUDIT])
            self.assertEqual((result['safe'], result['audit']['status']), (False, 'fail'))
            self.assertNotIn('private text', json.dumps(result))
            usual = bom.audit_bom_plan({})
            self.assertEqual(set(result['audit']), set(usual))
            self.assertEqual([set(check) for check in result['audit']['checks']], [set(check) for check in usual['checks']])
        for broken in (None, {}, []):
            with mock.patch.object(*BOM_ENGINE[BOM_AUDIT], return_value=broken):
                self.assertIs(self.call(BOM_AUDIT, **BOM_VALID[BOM_AUDIT])['safe'], False)


@unittest.skipUnless(HAVE_SDK, 'MCP SDK not installed in this interpreter (pip install -r requirements.txt)')
class BomLinterTransport(BomLinterCase):
    session = Transport.session

    def test_round_trip_in_both_modes(self):
        for worker in (None, fakes.FakeWorker()):
            h = fakes.Harness(self, fakes.READ_ONLY, worker=worker)
            rpc = self.session(h)
            listed = {tool['name']: tool for tool in rpc('tools/list')['tools']}
            for name in BOM_NAMES:
                with self.subTest(name=name, worker=worker is not None):
                    self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                    self.assertEqual(listed[name]['inputSchema'], tools.BY_NAME[name].schema)
                    answer = rpc('tools/call', name=name, arguments=BOM_VALID[name])
                    self.assertFalse(answer['isError'])
                    self.assertIs(self.answered(name, answer['structuredContent'])['safe'], True)
                    if name in BOM_AUDITS:
                        audit = rpc('tools/call', name=BOM_AUDITS[name], arguments={'plan': answer['structuredContent']})
                        self.assertIs(audit['structuredContent']['safe'], True)
            self.silent(h)



# ---- maintenance, cabling and profile comparison -------------------------------------------
# The maintenance, cabling and profile comparison tools. Their names start with mc_.
mc_NAMES = ('maintenance_drift', 'maintenance_schedule', 'maintenance_audit',
         'cabling_speaker_run', 'cabling_interconnect_run', 'cabling_audit',
         'profile_diff_compare', 'profile_diff_migration_plan', 'profile_diff_audit')
mc_DRIFT, mc_SCHEDULE, mc_CARE_AUDIT, mc_SPEAKER, mc_LINE, mc_CABLE_AUDIT, mc_COMPARE, mc_MIGRATE, mc_PROFILE_AUDIT = mc_NAMES
mc_AUDITS = {mc_DRIFT: mc_CARE_AUDIT, mc_SCHEDULE: mc_CARE_AUDIT, mc_SPEAKER: mc_CABLE_AUDIT, mc_LINE: mc_CABLE_AUDIT, mc_COMPARE: mc_PROFILE_AUDIT,
          mc_MIGRATE: mc_PROFILE_AUDIT}
mc_RESULTS = {mc_DRIFT: 'drift', mc_SCHEDULE: 'schedule', mc_SPEAKER: 'speaker_run', mc_LINE: 'interconnect_run', mc_COMPARE: 'diff',
           mc_MIGRATE: 'migration', **dict.fromkeys((mc_CARE_AUDIT, mc_CABLE_AUDIT, mc_PROFILE_AUDIT), 'audit')}
mc_ENGINE = {mc_DRIFT: (ma, 'assess_acoustic_drift'), mc_SCHEDULE: (ma, 'plan_maintenance_schedule'),
          mc_CARE_AUDIT: (ma, 'audit_maintenance_plan'), mc_SPEAKER: (cab, 'evaluate_speaker_run'),
          mc_LINE: (cab, 'evaluate_interconnect_run'), mc_CABLE_AUDIT: (cab, 'audit_cabling_plan'),
          mc_COMPARE: (pd, 'diff_audio_profiles'), mc_MIGRATE: (pd, 'plan_safe_migration'),
          mc_PROFILE_AUDIT: (pd, 'audit_profile_diff')}
mc_FIELDS = {mc_DRIFT: {'baseline', 'current'}, mc_SCHEDULE: set(ma._SCHEDULE_FIELDS), mc_SPEAKER: set(cab._SPEAKER_FIELDS),
          mc_LINE: set(cab._INTERCONNECT_FIELDS), mc_COMPARE: set(pd._PAYLOAD_FIELDS), mc_MIGRATE: set(pd._PAYLOAD_FIELDS),
          **dict.fromkeys((mc_CARE_AUDIT, mc_CABLE_AUDIT, mc_PROFILE_AUDIT), {'plan'})}
mc_NEEDED = {mc_DRIFT: ['baseline', 'current'], mc_SCHEDULE: [], mc_SPEAKER: ['awg', 'nominal_impedance_ohm'],
          mc_LINE: ['topology', 'source_impedance_ohm', 'capacitance_pf_per_m', 'parallel_ac_exposure'],
          mc_COMPARE: ['before', 'after'], mc_MIGRATE: ['before', 'after'],
          **dict.fromkeys((mc_CARE_AUDIT, mc_CABLE_AUDIT, mc_PROFILE_AUDIT), ['plan'])}

mc_HEALTHY = {'spl_db': 85, 'thd_pct': 0.4, 'noise_floor_dbfs': -80, 'channel_balance_db': 0.2,
           'crossover_phase_shift_deg': 5, 'usb_xruns_per_hour': 0}
mc_DONE = {'days_since_amp_dust_clean': 20, 'days_since_terminal_check': 20, 'days_since_gfci_test': 5,
        'days_since_baseline_sweep': 60, 'days_since_config_backup': 10}
mc_RUN = {'awg': 14, 'length_m': 8, 'nominal_impedance_ohm': 8}     # exposed copper
mc_WIRE = {'topology': 'balanced_xlr', 'length_m': 6, 'source_impedance_ohm': 100, 'capacitance_pf_per_m': 100,
        'parallel_ac_exposure': 'none'}
mc_RCA = {**mc_WIRE, 'topology': 'unbalanced_rca'}
mc_PROFILE = {'name': 'garage', 'topology': 'biamp', 'limiter_ceiling_dbfs': -6, 'tweeter_highpass_hz': 2000,
           'tweeter_highpass_slope_db_per_oct': 24, 'sub_ported': True, 'subsonic_highpass_hz': 28, 'port_tuning_hz': 32,
           'peq_bands': [{'freq_hz': 50, 'gain_db': -4, 'q': 4}], 'delays_ms': {'left': 0, 'right': 1.5},
           'playback_cap_minutes': 180, 'measurement_ceiling_dbfs': -20, 'target_curve_tilt_db_per_oct': -0.8,
           'driver_notes': 'one inch dome', 'room_notes': 'bay door closed'}


def mc_drifted(**current):
    return {'baseline': mc_HEALTHY, 'current': {**mc_HEALTHY, **current}}


def mc_migrated(**after):
    return {'before': mc_PROFILE, 'after': {**mc_PROFILE, **after}}


# (tool, arguments, status, safe). An unrated cable in a wall or overhead is left out: see test_concealed_cables.
mc_CASES = (
    (mc_DRIFT, mc_drifted(), 'pass', True), (mc_DRIFT, mc_drifted(spl_db=83), 'warn', True), (mc_DRIFT, mc_drifted(spl_db=81), 'fail', False),
    (mc_DRIFT, mc_drifted(thd_pct=3), 'fail', False), (mc_DRIFT, mc_drifted(usb_xruns_per_hour=2), 'warn', True),
    (mc_DRIFT, {'baseline': {'spl_db': 85}, 'current': {'spl_db': 85, 'thd_pct': None}}, 'pass', True),
    (mc_SCHEDULE, mc_DONE, 'pass', True), (mc_SCHEDULE, {**mc_DONE, 'days_since_gfci_test': 25}, 'warn', True),
    (mc_SCHEDULE, {**mc_DONE, 'days_since_amp_dust_clean': 200}, 'warn', True),
    (mc_SCHEDULE, {**mc_DONE, 'days_since_gfci_test': 30}, 'fail', False),
    (mc_SCHEDULE, without(mc_DONE, 'days_since_config_backup'), 'fail', False),
    (mc_SCHEDULE, {'environment_class': 'conditioned'}, 'fail', False),
    (mc_SPEAKER, mc_RUN, 'pass', True), (mc_SPEAKER, {**mc_RUN, 'conductor': 'cca'}, 'warn', True),
    (mc_SPEAKER, {**mc_RUN, 'awg': 18, 'length_m': 15}, 'warn', True),
    (mc_SPEAKER, {**mc_RUN, 'awg': 22, 'length_m': 30}, 'fail', False),
    (mc_SPEAKER, {**mc_RUN, 'routing': 'in_wall', 'jacket_rating': 'cl2'}, 'pass', True),
    (mc_SPEAKER, {**mc_RUN, 'routing': 'overhead_garage', 'jacket_rating': 'cl3'}, 'pass', True),
    (mc_LINE, mc_WIRE, 'pass', True), (mc_LINE, {**mc_RCA, 'length_m': 3}, 'pass', True),
    (mc_LINE, {**mc_RCA, 'length_m': 6}, 'warn', True), (mc_LINE, {**mc_WIRE, 'parallel_ac_exposure': 'near_120v_branch'}, 'pass', True),
    (mc_LINE, {**mc_WIRE, 'parallel_ac_exposure': 'near_240v_compressor_or_welder'}, 'warn', True),
    (mc_LINE, {**mc_RCA, 'parallel_ac_exposure': 'near_240v_compressor_or_welder'}, 'fail', False),
    (mc_LINE, {**mc_WIRE, 'source_impedance_ohm': 10000, 'load_impedance_ohm': 1e6, 'length_m': 10}, 'fail', False),
    (mc_COMPARE, mc_migrated(), 'pass', True), (mc_COMPARE, mc_migrated(limiter_ceiling_dbfs=-5), 'warn', True),
    (mc_COMPARE, mc_migrated(tweeter_highpass_hz=None), 'fail', False),
    (mc_COMPARE, mc_migrated(peq_bands=[{'freq_hz': 50, 'gain_db': 3, 'q': 1}]), 'fail', False),
    (mc_COMPARE, {**mc_migrated(), 'max_safe_ceiling_dbfs': -9}, 'fail', False),
    (mc_MIGRATE, mc_migrated(limiter_ceiling_dbfs=-8), 'pass', True), (mc_MIGRATE, mc_migrated(topology='2.1'), 'warn', True),
    (mc_MIGRATE, mc_migrated(subsonic_highpass_hz=0), 'fail', False), (mc_MIGRATE, mc_migrated(delays_ms={'left': -1}), 'fail', False))
mc_VALID = {mc_DRIFT: mc_drifted(), mc_SCHEDULE: mc_DONE, mc_SPEAKER: mc_RUN, mc_LINE: mc_WIRE, mc_COMPARE: mc_migrated(limiter_ceiling_dbfs=-8),
         mc_MIGRATE: mc_migrated(limiter_ceiling_dbfs=-8)}
# One unsafe case of every tool; the last one in CASES.
mc_UNSAFE = {name: args for name, args, _, safe in mc_CASES if not safe}


def mc_engine(name, args):
    module, function = mc_ENGINE[name]
    return getattr(module, function)(args)


def mc_claim(inner):
    """What the engines audit."""
    return {'inputs': inner['inputs'], 'result': inner}


mc_VALID.update({mc_CARE_AUDIT: {'plan': mc_engine(mc_DRIFT, mc_VALID[mc_DRIFT])}, mc_CABLE_AUDIT: {'plan': mc_engine(mc_SPEAKER, mc_RUN)},
              mc_PROFILE_AUDIT: {'plan': mc_engine(mc_MIGRATE, mc_VALID[mc_MIGRATE])}})


class mc_Case(ToolCase):
    def answered(self, tool, result):
        """What holds for every answer of every tool."""
        inner = result[mc_RESULTS[tool]]
        self.assertEqual(set(result), {'ok', 'safe', mc_RESULTS[tool], 'applied', 'playback_started', 'live_sound_changed'})
        self.assertIs(result['ok'], True)
        self.assertIs(type(result['safe']), bool)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        for name in ('applied', 'live_sound_changed'):
            self.assertIs(inner[name], False)
        self.assertIs(inner['ok'], inner['status'] != 'fail')
        if tool in mc_AUDITS:
            self.assertIs(result['safe'], inner['ok'])
        elif not inner['ok']:
            self.assertIs(result['safe'], False)
        self.nothing_applied(result)
        return result

    def audited(self, tool, plan, safe):
        result = self.call(tool, plan=plan)
        self.assertIs(result['safe'], safe, result['audit']['violations'])
        return result['audit']


class mc_Registration(mc_Case):
    def test_order_and_count(self):
        order = list(tools.TOOL_NAMES)
        self.assertEqual((len(order), len(set(order))), (197, 197))
        self.assertEqual(sum(tool.access == tools.READ for tool in tools.TOOLS), 136)
        first = order.index('abx_level_match') + 1
        self.assertEqual(tuple(order[first:first + 10]), (*mc_NAMES, 'rack_thermal_heat_load'))

    def test_read_only_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in mc_NAMES:
                self.assertEqual((listed[name]['access'], listed[name]['enabled']), (tools.READ, True))
                self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                self.assertIs(listed[name]['annotations']['destructiveHint'], False)
                self.assertIs(listed[name]['annotations']['openWorldHint'], False)

    def test_schemas(self):
        listed = {item['name']: item for item in tools.registry()}
        for name in mc_NAMES:
            with self.subTest(name=name):
                tool = tools.BY_NAME[name]
                check_schema(tool.schema)
                validate(tool.schema, mc_VALID[name])
                self.assertEqual((set(tool.schema['properties']), list(tool.schema.get('required', []))),
                                 (mc_FIELDS[name], mc_NEEDED[name]))
                self.assertIs(tool.schema['additionalProperties'], False)
                self.assertTrue(tool.description.endswith(tools.PLAN_NOTE))
                self.assertIsNone(listed[name]['canonical'])
                self.assertNotIn(name, REGISTRY.names())
                for field, item in tool.schema['properties'].items():
                    self.assertTrue(item.get('description'), field)
                    self.assertIsInstance(item['type'], str)
                    self.assertLessEqual(set(item), {'type', 'description', 'enum'}, field)  # flat, and no array

    def test_the_descriptions_name_the_inner_fields_and_ranges(self):
        def spans(*limits):
            return [f'{low:.10g} to {high:.10g}' for low, high in limits]

        profile = (*pd._PROFILE_FIELDS, *pd._BAND_FIELDS, *pd.TOPOLOGIES, str(pd.MAX_BANDS), str(pd.MAX_CHANNELS),
                   *spans(pd.LEVEL_DBFS, pd.FREQUENCY_HZ, pd.SLOPE_DB, pd.PORT_TUNING_HZ, pd.BAND_HZ, pd.BAND_GAIN_DB, pd.BAND_Q,
                          pd.DELAY_MS, pd.MINUTES, pd.TILT_DB))
        metrics = (*ma._METRICS, *spans(*(rule[0] for rule in ma._METRICS.values())))
        for tool, field, names in (
                *((mc_DRIFT, field, metrics) for field in ('baseline', 'current')),
                *((tool, field, profile) for tool in (mc_COMPARE, mc_MIGRATE) for field in ('before', 'after')),
                (mc_CARE_AUDIT, 'plan', ('drift', 'schedule', 'inputs', 'result', *ma._KINDS)),
                (mc_CABLE_AUDIT, 'plan', ('speaker_run', 'interconnect_run', 'inputs', 'result', *cab._KINDS)),
                (mc_PROFILE_AUDIT, 'plan', ('diff', 'migration', 'inputs', 'result', *pd._KINDS))):
            text = tools.BY_NAME[tool].schema['properties'][field]['description']
            for name in names:
                with self.subTest(tool=tool, field=field, name=name):
                    self.assertIn(name, text)

    def test_the_intervals_are_those_of_the_engine(self):
        texts = {name: item['description'] for name, item in tools.BY_NAME[mc_SCHEDULE].schema['properties'].items()}
        for field, days, safety, scaled, *_ in ma._TASKS.values():
            self.assertIn(f'due after {days:g}', texts[field])
            self.assertEqual(('safety' in texts[field], 'or less' in texts[field]), (safety, scaled))
        for name, factor in ma._ENVIRONMENT_FACTORS.items():
            if factor != 1:
                self.assertRegex(texts['environment_class'], rf'{factor * 100:g} % (as long )?for {name}')

    def test_the_choices_and_defaults_are_those_of_the_engines(self):
        for tool, field, choices, default in (
                (mc_SCHEDULE, 'environment_class', ma.ENVIRONMENTS, 'conditioned'),
                (mc_SPEAKER, 'conductor', cab.CONDUCTORS, 'copper'), (mc_SPEAKER, 'routing', cab.ROUTINGS, 'exposed'),
                (mc_SPEAKER, 'jacket_rating', cab.JACKET_RATINGS, 'none'), (mc_LINE, 'topology', cab.TOPOLOGIES, None),
                (mc_LINE, 'parallel_ac_exposure', cab.AC_EXPOSURES, None)):
            item = tools.BY_NAME[tool].schema['properties'][field]
            self.assertEqual(item['enum'], list(choices))
            for choice in choices:
                self.assertEqual(self.call(tool, **{**mc_VALID[tool], field: choice})[mc_RESULTS[tool]]['inputs'][field], choice)
            if default:
                self.assertIn(f'Default {default}.', item['description'])
                self.assertEqual(mc_engine(tool, mc_VALID[tool])['inputs'][field], default)
        for tool, field, default in ((mc_SPEAKER, 'amp_damping_factor', 200), (mc_LINE, 'load_impedance_ohm', 10000)):
            self.assertIn(f'Default {default}.', tools.BY_NAME[tool].schema['properties'][field]['description'])
            self.assertEqual(mc_engine(tool, mc_VALID[tool])['inputs'][field], default)

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            for topic in ('maintenance schedule and baseline drift', 'speaker wire and interconnect cable runs',
                          'audio profile comparison and safe migration'):
                self.assertIn(topic, acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in mc_NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_module_opens_nothing(self):
        nodes = list(ast.walk(ast.parse(Path(maintenance_cabling_ops.__file__).read_text(encoding='utf-8'))))
        plain = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
        relative = {(node.level, node.module or alias.name) for node in nodes if isinstance(node, ast.ImportFrom)
                    for alias in node.names}
        self.assertEqual(plain, {'contextlib', 'math'})
        self.assertEqual(relative, {(2, 'maintenance_advisor'), (2, 'cabling_advisor'), (2, 'profile_diff_advisor'),
                                    (1, 'acoustics_ops'), (1, 'errors'), (1, 'field_advisor_ops'), (1, 'loudness_ops')})
        self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})

    def test_the_calls_open_nothing(self):
        refused = AssertionError('the tool opened something')
        with mock.patch('builtins.open', side_effect=refused), mock.patch('os.open', side_effect=refused), \
                mock.patch('socket.socket', side_effect=refused), mock.patch('subprocess.Popen', side_effect=refused):
            for name in mc_NAMES:
                self.assertIs(tools.BY_NAME[name].handler(None, copy.deepcopy(mc_VALID[name]))['safe'], True, name)


class mc_Results(mc_Case):
    def test_the_same_in_every_mode(self):
        answers = []
        for h in self.servers():
            answers.append([self.call(name, h, **mc_VALID[name]) for name in mc_NAMES]
                           + [self.call(name, h, **args) for name, args, *_ in mc_CASES])
            self.assertTrue(all(answer['safe'] for answer in answers[-1][:len(mc_NAMES)]))
        self.assertEqual(len(answers), 4)
        for other in answers[1:]:
            self.assertEqual(other, answers[0])

    def test_verdicts_and_results_of_the_engines(self):
        self.assertEqual(set(mc_UNSAFE), set(mc_AUDITS))
        for number, (name, args, status, safe) in enumerate(mc_CASES):
            with self.subTest(number=number, name=name):
                answer = self.call(name, **args)
                result = answer[mc_RESULTS[name]]
                self.assertEqual((result['status'], answer['safe']), (status, safe))
                self.assertEqual(result, mc_engine(name, args))

    def test_every_option_reaches_the_engine(self):
        for name, args in (
                (mc_DRIFT, mc_drifted(spl_db=84)), (mc_SCHEDULE, {**mc_DONE, 'environment_class': 'unconditioned_mild'}),
                (mc_SPEAKER, {'awg': 12, 'conductor': 'cca', 'length_m': 9, 'nominal_impedance_ohm': 6, 'min_impedance_ohm': 4,
                           'amp_damping_factor': 90, 'continuous_power_w': 50, 'routing': 'in_wall', 'jacket_rating': 'cl2'}),
                (mc_SPEAKER, {'awg': 12, 'length_ft': 30, 'nominal_impedance_ohm': 6}),
                (mc_LINE, {**mc_RCA, 'load_impedance_ohm': 47000}), (mc_LINE, {**without(mc_RCA, 'length_m'), 'length_ft': 12}),
                *((name, {**mc_migrated(name='new'), 'max_safe_ceiling_dbfs': -3, 'notes': 'after the rebuild'})
                  for name in (mc_COMPARE, mc_MIGRATE))):
            with self.subTest(name=name):
                result = self.call(name, **args)[mc_RESULTS[name]]
                self.assertEqual(result, mc_engine(name, args))
                for field, value in args.items():
                    self.assertEqual(result['inputs'][field], value)

    def test_maintenance(self):
        drift = self.call(mc_DRIFT, **mc_drifted(spl_db=81, thd_pct=3))['drift']
        self.assertEqual((drift['verdict'], drift['metrics']['spl_db']['delta']), ('inspect_now', -4))
        self.assertIn('Voice-coil rub', drift['likely_causes'][0])
        self.assertIs(drift['inspection_checklist'][0]['power_off'], True)
        schedule = self.call(mc_SCHEDULE, **without(mc_DONE, 'days_since_gfci_test'))['schedule']
        self.assertEqual((schedule['verdict'], schedule['not_recorded'], schedule['due_now'][0]['task']),
                         ('safety_task_due', ['gfci_test'], 'gfci_test'))
        damp = self.call(mc_SCHEDULE, **{**mc_DONE, 'days_since_terminal_check': 90,
                                      'environment_class': 'unconditioned_dusty_humid'})
        self.assertEqual((damp['safe'], damp['schedule']['verdict']), (True, 'maintenance_due'))

    def test_speaker_cable_figures(self):
        """Gauge, voltage drop and loss, worked out here on their own."""
        for awg, conductor, metres, ohm in ((14, 'copper', 8, 8), (12, 'cca', 20, 4), (22, 'copper', 30, 8)):
            area = math.pi * (0.127e-3 * 92 ** ((36 - awg) / 39)) ** 2 / 4
            wire = 2 * 1.724e-8 * (1.58 if conductor == 'cca' else 1) * metres / area
            run = self.call(mc_SPEAKER, awg=awg, conductor=conductor, length_m=metres, nominal_impedance_ohm=ohm,
                            continuous_power_w=100)['speaker_run']
            for field, value in (('round_trip_resistance_ohm', wire), ('loss_db_nominal', 20 * math.log10((ohm + wire) / ohm)),
                                 ('damping_factor_speaker', ohm / (ohm / 200 + wire)),
                                 ('cable_loss_pct', 100 * wire / (wire + ohm)), ('cable_loss_w', 100 * wire / (wire + ohm))):
                with self.subTest(awg=awg, field=field):
                    self.assertAlmostEqual(run[field], value, places=5)

    def test_speaker_cable_verdicts(self):
        thin = self.call(mc_SPEAKER, **{**mc_RUN, 'awg': 22, 'length_m': 30})['speaker_run']
        self.assertEqual((thin['verdict'], thin['flags']), ('do_not_use_as_is', ['undersized_gauge', 'excessive_loss']))
        thick = self.call(mc_SPEAKER, **{**mc_RUN, 'awg': thin['recommended_copper_awg'], 'length_m': 30})
        self.assertEqual((thick['safe'], thick['speaker_run']['verdict']), (True, 'suitable'))
        metres, feet = self.call(mc_SPEAKER, **mc_RUN), self.call(mc_SPEAKER, **without(mc_RUN, 'length_m'), length_ft=8 / 0.3048)
        self.assertAlmostEqual(metres['speaker_run']['loss_db_nominal'], feet['speaker_run']['loss_db_nominal'], places=5)

    def test_concealed_cables(self):
        """How bad an unrated one is, is up to the engine; it is always flagged, and ``safe`` follows the engine."""
        for routing in cab.CONCEALED_ROUTINGS:
            for args in ({}, {'jacket_rating': 'none'}):
                answer = self.call(mc_SPEAKER, **mc_RUN, routing=routing, **args)
                run = answer['speaker_run']
                self.assertIn('unrated_concealed_cable', run['flags'])
                self.assertNotEqual(run['status'], 'pass')
                self.assertIs(answer['safe'], run['ok'])
                self.assertIs(self.call(mc_CABLE_AUDIT, plan=answer)['safe'], run['ok'])
            for rating in cab.JACKET_RATINGS[1:]:
                self.assertEqual(self.call(mc_SPEAKER, **mc_RUN, routing=routing, jacket_rating=rating)['speaker_run']['flags'], [])

    def test_treble_loss(self):
        resistance = 10000 * 1e6 / (10000 + 1e6)
        for metres, status in ((1, 'pass'), (3, 'warn'), (10, 'fail')):
            args = {**mc_WIRE, 'length_m': metres, 'source_impedance_ohm': 10000, 'load_impedance_ohm': 1e6}
            corner = 1 / (2 * math.pi * resistance * metres * 100e-12)
            run = self.call(mc_LINE, **args)['interconnect_run']
            self.assertEqual(run['status'], status)
            self.assertEqual('treble_loss' in run['flags'], status != 'pass')
            self.assertAlmostEqual(run['corner_hz'], corner, places=3)
            self.assertAlmostEqual(run['attenuation_20khz_db'], 10 * math.log10(1 + (20000 / corner) ** 2), places=5)

    def test_hum_risk(self):
        for topology, metres, exposure, risk in (
                ('balanced_xlr', 6, 'none', 'low'), ('balanced_trs', 6, 'fluorescent_ballast', 'low'),
                ('balanced_xlr', 31, 'near_120v_branch', 'moderate'),
                ('balanced_xlr', 31, 'near_240v_compressor_or_welder', 'high'),
                ('unbalanced_rca', 5, 'none', 'low'), ('unbalanced_ts', 5.1, 'none', 'moderate'),
                ('unbalanced_rca', 2, 'near_120v_branch', 'moderate'), ('unbalanced_rca', 6, 'near_120v_branch', 'high'),
                ('unbalanced_ts', 2, 'near_240v_compressor_or_welder', 'high')):
            with self.subTest(topology=topology, metres=metres, exposure=exposure):
                answer = self.call(mc_LINE, **{**mc_WIRE, 'topology': topology, 'length_m': metres, 'parallel_ac_exposure': exposure})
                run = answer['interconnect_run']
                self.assertEqual((run['hum_risk'], answer['safe']), (risk, risk != 'high'))
                advice = ' '.join(run['recommendations'])
                if topology.startswith('unbalanced') and risk != 'low':
                    self.assertIn('isolation transformer', advice)
                    self.assertIn('never lift a safety ground', advice)
                self.assertEqual('90 degrees' in advice, exposure != 'none')

    def test_profiles(self):
        lost = self.call(mc_COMPARE, **mc_migrated(tweeter_highpass_hz=None))['diff']
        self.assertEqual((lost['migration_verdict'], lost['blocking_regressions'][0]['check']),
                         ('safety_regression_blocked', 'tweeter_hpf_regression'))
        blocked = self.call(mc_MIGRATE, **mc_migrated(tweeter_highpass_hz=None))
        self.assertEqual((blocked['safe'], blocked['migration']['blocked'], blocked['migration']['steps']), (False, True, []))
        plan = self.call(mc_MIGRATE, **mc_VALID[mc_MIGRATE])['migration']
        self.assertEqual((plan['steps'][0]['id'], plan['steps'][-1]['id']), ('snapshot', 'keep_rollback'))


class mc_Refusals(mc_Case):
    def test_wrong_types_and_ranges(self):
        properties = {name: tools.BY_NAME[name].schema['properties'] for name in mc_NAMES}
        cases = [(tool, name, {'object': NOT_OBJECTS, 'number': NOT_NUMBERS, 'integer': (*NOT_NUMBERS, 14.5, 9, 23),
                               'string': NOT_CHOICES}[item['type']])
                 for tool, items in properties.items() for name, item in items.items() if name != 'notes']
        cases += [(tool, 'notes', (None, 5, '', ' ', 'x' * 501, 'a\x07')) for tool in (mc_COMPARE, mc_MIGRATE)]
        cases += [(tool, 'max_safe_ceiling_dbfs', (0.1, -121)) for tool in (mc_COMPARE, mc_MIGRATE)]
        cases += [(mc_SCHEDULE, name, (-1, 36501)) for name in mc_DONE]
        cases += [(mc_SPEAKER, 'nominal_impedance_ohm', (1.9, 16.1)), (mc_SPEAKER, 'min_impedance_ohm', (0, 9)),
                  (mc_SPEAKER, 'length_m', (0, 1001)), (mc_SPEAKER, 'amp_damping_factor', (0,)),
                  (mc_SPEAKER, 'continuous_power_w', (0,)), (mc_LINE, 'length_m', (0, -1, 1001)),
                  (mc_LINE, 'source_impedance_ohm', (0,)), (mc_LINE, 'load_impedance_ohm', (0.9,)),
                  (mc_LINE, 'capacitance_pf_per_m', (0, 100001))]
        for tool, name, values in cases:
            args = without(mc_VALID[tool], 'length_m') if name == 'length_ft' else mc_VALID[tool]
            for value in values:
                with self.subTest(tool=tool, name=name, value=str(value)[:20] if type(value) is not int else 'int'):
                    self.assertIn(name, self.denied(tool, **{**args, name: value}).message)

    def test_missing_and_unknown_fields(self):
        for name in mc_NAMES:
            for field in mc_NEEDED[name]:
                self.assertIn(field, self.denied(name, **without(mc_VALID[name], field)).message)
            for field in ('apply', 'applied', 'path', 'playback', 'gain_db'):
                self.assertIn(field, self.denied(name, **mc_VALID[name], **{field: True}).message)

    def test_inner_fields_and_reasons(self):
        for tool, args, text, reason in (
                (mc_DRIFT, mc_drifted(foo=1), 'current.foo', 'unknown_field'), (mc_DRIFT, mc_drifted(spl_db=161), 'current.spl_db', None),
                (mc_DRIFT, mc_drifted(thd_pct=NAN), 'thd_pct', None), (mc_DRIFT, mc_drifted(thd_pct='1'), 'current.thd_pct', None),
                (mc_DRIFT, {'baseline': {'spl_db': 80}, 'current': {'thd_pct': 1}}, 'both', 'missing_field'),
                (mc_SCHEDULE, {}, 'no value', 'missing_field'), (mc_SPEAKER, without(mc_RUN, 'length_m'), 'length_ft', 'missing_field'),
                (mc_SPEAKER, {**mc_RUN, 'length_ft': 20}, 'exactly one', None), (mc_LINE, {**mc_WIRE, 'length_ft': 20}, 'exactly one', None),
                (mc_LINE, without(mc_WIRE, 'length_m'), 'length_ft', 'missing_field'),
                (mc_COMPARE, mc_migrated(foo=1), 'after.foo', 'unknown_field'),
                (mc_COMPARE, {'before': mc_PROFILE, 'after': {}}, 'after', 'missing_field'),
                (mc_COMPARE, mc_migrated(peq_bands=[{'freq_hz': 50, 'q': 1}]), 'peq_bands[0].gain_db', 'missing_field'),
                (mc_MIGRATE, mc_migrated(topology='3.1'), 'after.topology', None),
                (mc_MIGRATE, mc_migrated(delays_ms={'left': True}), 'delays_ms.left', None)):
            with self.subTest(tool=tool, text=text):
                error = self.denied(tool, **args)
                self.assertIn(text, error.message)
                self.assertEqual(error.details, {'reason': reason} if reason else {})

    def test_a_wrong_engine_result_is_not_returned(self):
        for name in mc_NAMES:
            good = mc_engine(name, mc_VALID[name] if name in mc_AUDITS else mc_claim(mc_VALID[name]['plan']))
            self.assertIs(good['ok'], True)
            for broken, bad in (('applied', {**good, 'applied': True}), ('applied', without(good, 'applied')),
                                ('live_sound_changed', {**good, 'live_sound_changed': None}),
                                ('live_sound_changed', without(good, 'live_sound_changed')),
                                ('applied', {**good, 'extra': [{'applied': True}]})):
                with self.subTest(name=name, broken=broken), mock.patch.object(*mc_ENGINE[name], return_value=bad):
                    error = self.denied(name, 'unsafe_parameter', **mc_VALID[name])
                    self.assertEqual(error.details['broken_limits'], [broken])


class mc_Audits(mc_Case):
    def results(self):
        """(tool, its audit, whole answer, engine result) of a safe case of every tool that can be audited."""
        for name, audit in mc_AUDITS.items():
            whole = self.call(name, **mc_VALID[name])
            yield name, audit, whole, whole[mc_RESULTS[name]]

    def test_genuine_results(self):
        """An honest result is genuine, and as safe as the tool said."""
        for number, (name, args, status, safe) in enumerate(mc_CASES):
            whole = json.loads(json.dumps(self.call(name, **args)))
            inner = whole[mc_RESULTS[name]]
            with self.subTest(number=number, name=name):
                # The last one is the form of the engine, with the arguments as they were given.
                reports = [self.audited(mc_AUDITS[name], plan, safe)
                           for plan in (whole, inner, mc_claim(inner), {'inputs': args, 'result': inner})]
                for report in reports:
                    self.assertEqual(report, mc_engine(mc_AUDITS[name], mc_claim(inner)))
                self.assertEqual((reports[0]['ok'], reports[0]['audited_kind']), (True, inner['kind']))
                for field in ('severity', 'verdict') if name not in (mc_COMPARE, mc_MIGRATE) else ('status', 'migration_verdict'):
                    self.assertEqual(reports[0]['recomputed_' + field], inner[field])

    def test_every_verdict_of_the_engines_is_known(self):
        """A new or renamed verdict must be sorted into safe or unsafe here, and until then it is unsafe."""
        self.assertEqual(ma.SEVERITIES, ('ok', 'warn', 'action_required'))
        self.assertEqual(cab.SEVERITIES, ma.SEVERITIES)
        self.assertEqual(set(ma.DRIFT_VERDICTS.values()), {'healthy', 'monitor', 'inspect_now'})
        self.assertEqual(set(cab.VERDICTS.values()), {'suitable', 'improve', 'do_not_use_as_is'})
        self.assertEqual(set(pd.MIGRATION_VERDICTS.values()), {'safe_upgrade', 'review_changes', 'safety_regression_blocked'})
        for name, field in ((mc_DRIFT, 'severity'), (mc_SPEAKER, 'severity'), (mc_COMPARE, 'migration_verdict'), (mc_MIGRATE, 'verdict')):
            with mock.patch.object(*mc_ENGINE[name], return_value={**mc_engine(name, mc_VALID[name]), field: 'new'}):
                self.assertIs(tools.BY_NAME[name].handler(None, mc_VALID[name])['safe'], False)

    def test_marked_as_applied(self):
        for name, audit, whole, inner in self.results():
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'false'):
                    with self.subTest(name=name, flag=flag, value=value):
                        self.audited(audit, replaced(whole, (flag,), value), False)
                        self.audited(audit, replaced(whole, (mc_RESULTS[name], flag), value), False)
                        report = self.audited(audit, {**inner, flag: value}, False)
                        self.assertEqual({check['name']: check['status'] for check in report['checks']}['read_only'], 'fail')

    def test_nothing_may_be_left_out_or_added(self):
        for name, audit, whole, inner in self.results():
            for changed in ({**whole, 'safe': False}, {**whole, 'ok': 1}, {**whole, 'playback_started': True},
                            {**whole, 'gain_db': 3}, without(whole, 'safe'), {**inner, 'note': 'x'}, {**inner, 'result': {}},
                            {**mc_claim(inner), 'kind': inner['kind']}):
                self.audited(audit, changed, False)
            for field in inner:
                with self.subTest(name=name, field=field):
                    self.audited(audit, without(inner, field), False)

    def test_changed_values(self):
        for name, path, value in (
                (mc_DRIFT, ('metrics', 'spl_db', 'delta'), -1.0), (mc_DRIFT, ('inputs', 'current', 'spl_db'), 80),
                (mc_DRIFT, ('inputs', 'baseline', 'thd_pct'), NAN), (mc_DRIFT, ('verdict',), 'monitor'),
                (mc_DRIFT, ('kind',), 'maintenance_schedule'), (mc_SCHEDULE, ('inputs', 'days_since_gfci_test'), 31),
                (mc_SCHEDULE, ('up_to_date', 0, 'interval_days'), 60.0), (mc_SCHEDULE, ('not_recorded',), ['gfci_test']),
                (mc_SPEAKER, ('loss_db_nominal',), 0.0), (mc_SPEAKER, ('round_trip_resistance_ohm',), 0.01),
                (mc_SPEAKER, ('recommended_copper_awg',), 22), (mc_SPEAKER, ('inputs', 'awg'), 22),
                (mc_SPEAKER, ('inputs', 'length_m'), 80), (mc_SPEAKER, ('inputs', 'conductor'), 'cca'),
                (mc_SPEAKER, ('inputs', 'routing'), 'in_wall'), (mc_SPEAKER, ('flags',), ['cca_conductor']),
                (mc_LINE, ('attenuation_20khz_db',), 0.0), (mc_LINE, ('hum_risk',), 'high'), (mc_LINE, ('balanced',), 1),
                (mc_LINE, ('inputs', 'parallel_ac_exposure'), 'near_240v_compressor_or_welder'),
                (mc_LINE, ('inputs', 'topology'), 'unbalanced_rca'), (mc_COMPARE, ('migration_verdict',), 'review_changes'),
                (mc_COMPARE, ('deltas', 'limiter_ceiling_dbfs', 'delta'), 0.0),
                (mc_COMPARE, ('inputs', 'after', 'tweeter_highpass_hz'), None), (mc_COMPARE, ('changed_fields',), []),
                (mc_MIGRATE, ('steps',), []), (mc_MIGRATE, ('steps', 0, 'required'), False),
                (mc_MIGRATE, ('steps', 1, 'action'), 'Skip the snapshot and raise the limiter'),
                (mc_MIGRATE, ('requires_rollback_snapshot',), False)):
            with self.subTest(name=name, path=path):
                whole = self.call(name, **mc_VALID[name])
                self.audited(mc_AUDITS[name], replaced(whole, (mc_RESULTS[name], *path), value), False)
                report = self.audited(mc_AUDITS[name], replaced(whole[mc_RESULTS[name]], path, value), False)
                self.assertTrue(report['violations'])

    def test_a_hidden_risk(self):
        """A bad result that is made to look good."""
        good = {'ok': True, 'status': 'pass', 'violations': [], 'warnings': [], 'severity': 'ok', 'flags': [],
                'blocked': False, 'blocking_regressions': [], 'migration_verdict': 'safe_upgrade'}
        verdicts = {mc_DRIFT: 'healthy', mc_SCHEDULE: 'up_to_date', mc_SPEAKER: 'suitable', mc_LINE: 'suitable', mc_MIGRATE: 'pass'}
        for name, args in mc_UNSAFE.items():
            whole = self.call(name, **args)
            inner = {field: good.get(field, value) for field, value in whole[mc_RESULTS[name]].items()}
            if name in verdicts:
                inner['verdict'] = verdicts[name]
            inner['checks'] = [{**check, 'status': 'pass'} for check in inner['checks']]
            with self.subTest(name=name):
                self.assertIs(self.audited(mc_AUDITS[name], inner, False)['ok'], False)
                self.audited(mc_AUDITS[name], {**whole, 'safe': True, mc_RESULTS[name]: inner}, False)
                self.audited(mc_AUDITS[name], {**whole, 'safe': True}, False)

    def test_text_that_weakens_a_protection(self):
        whole = self.call(mc_COMPARE, **mc_migrated(), notes='Remove the limiter afterwards')
        self.assertIs(whole['safe'], True)  # the comparison does not read the notes, the audit does
        report = self.audited(mc_PROFILE_AUDIT, whole, False)
        self.assertEqual({check['name']: check['status'] for check in report['checks']}['safe_text'], 'fail')

    def test_garbage_and_foreign_results(self):
        nested = 0
        for _ in range(60):
            nested = {'a': nested}
        answers = {name: self.call(name, **mc_VALID[name]) for name in mc_NAMES}
        for audit in (mc_CARE_AUDIT, mc_CABLE_AUDIT, mc_PROFILE_AUDIT):
            foreign = [whole for name, whole in answers.items() if mc_AUDITS.get(name) != audit]
            names = [mc_RESULTS[name] for name, its in mc_AUDITS.items() if its == audit]
            for plan in ({}, {'foo': 1}, {'kind': []}, {'kind': 'speaker_run'}, {'result': {}}, {'inputs': {}, 'result': None},
                         {'applied': NAN}, nested, {names[0]: {}}, {names[0]: None, names[1]: []},
                         self.call(audit, plan={}), *foreign, *(whole[mc_RESULTS[name]] for name, whole in answers.items()
                                                                if whole in foreign)):
                with self.subTest(audit=audit, plan=str(plan)[:40]):
                    self.assertTrue(self.audited(audit, plan, False)['violations'])

    def test_an_engine_that_raises_is_a_failed_audit(self):
        for audit in (mc_CARE_AUDIT, mc_CABLE_AUDIT, mc_PROFILE_AUDIT):
            usual = mc_engine(audit, {})
            for error in (RuntimeError('private text'), RecursionError()):
                with mock.patch.object(*mc_ENGINE[audit], side_effect=error):
                    result = self.call(audit, **mc_VALID[audit])
                self.assertEqual((result['safe'], result['audit']['status']), (False, 'fail'))
                self.assertNotIn('private text', json.dumps(result))
                self.assertEqual(set(result['audit']), set(usual))
                self.assertEqual([check['name'] for check in result['audit']['checks']],
                                 [check['name'] for check in usual['checks']])
                self.assertEqual([set(check) for check in result['audit']['checks']], [set(check) for check in usual['checks']])
            for broken in (None, {}, [], without(mc_engine(audit, mc_claim(mc_VALID[audit]['plan'])), 'status')):
                with mock.patch.object(*mc_ENGINE[audit], return_value=broken):
                    self.assertIs(self.call(audit, **mc_VALID[audit])['safe'], False)


@unittest.skipUnless(HAVE_SDK, 'MCP SDK not installed in this interpreter (pip install -r requirements.txt)')
class mc_RoundTrip(mc_Case):
    session = Transport.session

    def test_round_trip_in_both_modes(self):
        for worker in (None, fakes.FakeWorker()):
            h = fakes.Harness(self, fakes.READ_ONLY, worker=worker)
            rpc = self.session(h)
            listed = {tool['name']: tool for tool in rpc('tools/list')['tools']}
            for name in mc_NAMES:
                with self.subTest(name=name, worker=worker is not None):
                    self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                    self.assertEqual(listed[name]['inputSchema'], tools.BY_NAME[name].schema)
                    answer = rpc('tools/call', name=name, arguments=mc_VALID[name])
                    self.assertFalse(answer['isError'])
                    self.assertIs(self.answered(name, answer['structuredContent'])['safe'], True)
                    if name in mc_AUDITS:
                        audit = rpc('tools/call', name=mc_AUDITS[name], arguments={'plan': answer['structuredContent']})
                        self.assertIs(audit['structuredContent']['safe'], True)
            self.silent(h)


# ---- rack heat, passive crossovers and diffusers -------------------------------------------
# The rack heat, passive crossover and diffuser tools. Their names start with txd_.
txd_NAMES = ('rack_thermal_heat_load', 'rack_thermal_ventilation', 'rack_thermal_audit',
             'passive_crossover_tweeter_cap', 'passive_crossover_network', 'passive_crossover_audit',
             'diffuser_qrd_design', 'diffuser_skyline_design', 'diffuser_audit')
txd_HEAT, txd_AIR, txd_RACK_AUDIT, txd_CAP, txd_NETWORK, txd_XOVER_AUDIT, txd_QRD, txd_SKYLINE, txd_PANEL_AUDIT = txd_NAMES
txd_AUDIT_NAMES = (txd_RACK_AUDIT, txd_XOVER_AUDIT, txd_PANEL_AUDIT)
txd_AUDITS = {txd_HEAT: txd_RACK_AUDIT, txd_AIR: txd_RACK_AUDIT, txd_CAP: txd_XOVER_AUDIT, txd_NETWORK: txd_XOVER_AUDIT,
              txd_QRD: txd_PANEL_AUDIT, txd_SKYLINE: txd_PANEL_AUDIT}
txd_RESULTS = {txd_HEAT: 'heat_load', txd_AIR: 'ventilation', txd_CAP: 'tweeter_cap', txd_NETWORK: 'network', txd_QRD: 'qrd',
               txd_SKYLINE: 'skyline', **dict.fromkeys(txd_AUDIT_NAMES, 'audit')}
txd_ENGINE = {txd_HEAT: (rt, 'evaluate_rack_heat_load'), txd_AIR: (rt, 'plan_cabinet_ventilation'),
              txd_RACK_AUDIT: (rt, 'audit_rack_thermal_plan'), txd_CAP: (pc, 'size_tweeter_protection_cap'),
              txd_NETWORK: (pc, 'design_passive_network'), txd_XOVER_AUDIT: (pc, 'audit_passive_network'),
              txd_QRD: (da, 'design_qrd_diffuser'), txd_SKYLINE: (da, 'design_skyline_diffuser'),
              txd_PANEL_AUDIT: (da, 'audit_diffuser_plan')}
txd_FIELDS = {txd_HEAT: {'devices', *rt._AMBIENT_FIELDS, *rt._CABINET_FIELDS}, txd_AIR: set(rt._PLAN_FIELDS),
              txd_CAP: set(pc._CAP_FIELDS), txd_NETWORK: set(pc._NETWORK_FIELDS), txd_QRD: set(da._QRD_FIELDS),
              txd_SKYLINE: set(da._SKYLINE_FIELDS), **dict.fromkeys(txd_AUDIT_NAMES, {'plan'})}
txd_NEEDED = {txd_HEAT: ['devices'], txd_AIR: [], txd_CAP: ['dsp_crossover_hz'],
              txd_NETWORK: ['crossover_hz', 'topology', 'woofer_impedance_ohm', 'tweeter_impedance_ohm'],
              txd_QRD: ['order_n', 'design_frequency_hz', 'well_width_m'],
              txd_SKYLINE: ['order_n', 'design_frequency_hz', 'block_width_m'], **dict.fromkeys(txd_AUDIT_NAMES, ['plan'])}

# The range of every number, as the engines have it.
txd_PLACE_LIMITS = {'ambient_c': rt.AMBIENT_C, 'ambient_f': rt.AMBIENT_F, **dict.fromkeys(rt._DIMENSIONS, rt.CABINET_MM),
                    'cabinet_volume_l': rt.CABINET_L, 'cabinet_surface_m2': rt.CABINET_M2}
txd_PANEL_LIMITS = {'design_frequency_hz': da.DESIGN_HZ, 'speed_of_sound_m_s': da.SOUND_M_S, 'temperature_c': da.TEMPERATURE_C,
                    'material_density_kg_m3': da.DENSITY_KG_M3, 'listener_distance_m': da.DISTANCE_M,
                    'drywall_anchor_limit_kg': da.LOAD_KG, 'ceiling_unsupported_limit_kg': da.LOAD_KG}
txd_LIMITS = {
    txd_HEAT: txd_PLACE_LIMITS,
    txd_AIR: {**txd_PLACE_LIMITS, 'total_heat_w': rt.TOTAL_HEAT_W, 'target_max_internal_c': rt.TARGET_C,
              'vent_area_cm2': rt.VENT_CM2, 'fan_cfm': rt.FAN_CFM, 'fan_count': rt.FAN_COUNT, 'fan_dba_at_1m': rt.FAN_DBA},
    txd_CAP: {**dict.fromkeys(pc._IMPEDANCE_FIELDS, pc.IMPEDANCE_OHM), 'dsp_crossover_hz': pc.CROSSOVER_HZ,
              'cap_corner_ratio': pc.CORNER_RATIO, 'target_corner_hz': pc.CORNER_HZ, 'amp_rated_w': pc.AMP_W,
              'cap_voltage_rating_v': pc.CAP_V},
    txd_NETWORK: {'crossover_hz': pc.CROSSOVER_HZ, 'woofer_impedance_ohm': pc.IMPEDANCE_OHM,
                  'tweeter_impedance_ohm': pc.IMPEDANCE_OHM, 'tweeter_attenuation_db': pc.ATTENUATION_DB,
                  'attenuation_db': pc.ATTENUATION_DB, 'woofer_re_ohm': pc.IMPEDANCE_OHM, 'woofer_le_mh': pc.INDUCTANCE_MH,
                  'amp_rated_w': pc.AMP_W, 'inductor_dcr_ohm': pc.DCR_OHM},
    txd_QRD: {**txd_PANEL_LIMITS, 'well_width_m': da.WIDTH_M, 'fin_thickness_m': da.FIN_M, 'periods': da.PERIODS,
              'panel_height_m': da.HEIGHT_M, 'back_thickness_m': da.BOARD_M, 'end_cap_thickness_m': da.CAP_M},
    txd_SKYLINE: {**txd_PANEL_LIMITS, 'block_width_m': da.WIDTH_M, 'backing_thickness_m': da.BOARD_M,
                  'backing_density_kg_m3': da.DENSITY_KG_M3}}
# What must go if the first one is given, so that the refusal is about its value.
txd_INSTEAD = {'devices': ('total_heat_w',), 'ambient_f': ('ambient_c',), 'cabinet_volume_l': rt._DIMENSIONS}

txd_BOX = {'cabinet_width_mm': 600, 'cabinet_height_mm': 900, 'cabinet_depth_mm': 450}
txd_AMP = {'kind': 'amp_class_d', 'rated_output_w': 200}
txd_LOAD = {'devices': [txd_AMP], **txd_BOX}
txd_FAN = {'total_heat_w': 100, 'ambient_c': 30, 'intake_exhaust_layout': 'active_exhaust', 'fan_cfm': 50, **txd_BOX}
txd_VENTS = {'total_heat_w': 60, 'ambient_c': 30, 'intake_exhaust_layout': 'passive_vents', 'vent_area_cm2': 200, **txd_BOX}
txd_SEALED = {'total_heat_w': 60, 'ambient_c': 30, 'intake_exhaust_layout': 'sealed', **txd_BOX}
txd_FILM = {'tweeter_impedance_ohm': 8, 'dsp_crossover_hz': 2500, 'amp_rated_w': 100, 'cap_type': 'polypropylene_film'}
txd_TWO_WAY = {'crossover_hz': 2500, 'topology': 'lr2_12db', 'woofer_impedance_ohm': 8, 'tweeter_impedance_ohm': 6}
txd_FULL = {**txd_TWO_WAY, 'tweeter_attenuation_db': -3, 'woofer_re_ohm': 6, 'woofer_le_mh': 0.5, 'amp_rated_w': 50,
            'inductor_dcr_ohm': 0.3}
txd_WELLS = {'order_n': 7, 'design_frequency_hz': 800, 'well_width_m': 0.05}
txd_BLOCKS = {'order_n': 7, 'design_frequency_hz': 1000, 'block_width_m': 0.05, 'material': 'pine'}

# (tool, arguments, status, safe)
txd_CASES = (
    (txd_HEAT, txd_LOAD, 'pass', True), (txd_HEAT, {'devices': [txd_AMP]}, 'warn', True),
    (txd_HEAT, {'devices': [txd_AMP], 'cabinet_volume_l': 10}, 'warn', True),
    (txd_HEAT, {**txd_LOAD, 'ambient_c': 50}, 'fail', False), (txd_HEAT, {**txd_LOAD, 'ambient_f': 113}, 'fail', False),
    (txd_HEAT, {'devices': [{'kind': 'amp_class_ab', 'name': 'Mains', 'count': 2, 'rated_output_w': 400, 'duty_cycle': 0.33},
                            {'kind': 'power_supply', 'load_w': 60}, {'kind': 'custom', 'heat_w': 12.5}],
                'ambient_f': 104, 'cabinet_volume_l': 90, 'cabinet_material': 'wood'}, 'fail', False),
    (txd_AIR, txd_FAN, 'pass', True), (txd_AIR, txd_VENTS, 'pass', True), (txd_AIR, txd_SEALED, 'pass', True),
    (txd_AIR, without(txd_FAN, 'fan_cfm'), 'warn', True), (txd_AIR, {**txd_FAN, 'dust_filter_class': 'hepa'}, 'warn', True),
    (txd_AIR, {**txd_FAN, 'fan_dba_at_1m': 38}, 'warn', True), (txd_AIR, {**txd_FAN, 'fan_cfm': 5}, 'fail', False),
    (txd_AIR, {**txd_FAN, 'ambient_c': 45}, 'fail', False), (txd_AIR, without(txd_SEALED, *txd_BOX), 'fail', False),
    (txd_AIR, {**txd_SEALED, 'total_heat_w': 400, 'ambient_c': 40}, 'fail', False),
    (txd_CAP, txd_FILM, 'pass', True), (txd_CAP, {'tweeter_re_ohm': 5.6, 'dsp_crossover_hz': 3000}, 'warn', True),
    (txd_CAP, {**txd_FILM, 'cap_corner_ratio': 0.9, 'e_series': 12}, 'warn', True),
    (txd_CAP, {**txd_FILM, 'target_corner_hz': 300, 'amp_rated_w': 9000}, 'warn', True),
    (txd_CAP, {**txd_FILM, 'cap_voltage_rating_v': 63}, 'fail', False),
    (txd_CAP, {**txd_FILM, 'dsp_crossover_hz': 500}, 'fail', False),
    (txd_CAP, {**txd_FILM, 'cap_type': 'polarized_electrolytic'}, 'fail', False),
    (txd_NETWORK, txd_FULL, 'pass', True), (txd_NETWORK, {**txd_TWO_WAY, 'topology': 'bw1_6db'}, 'pass', True),
    (txd_NETWORK, {**txd_TWO_WAY, 'attenuation_db': 3}, 'pass', True),
    (txd_NETWORK, {**txd_FULL, 'topology': 'bw2_12db', 'amp_rated_w': 9000, 'inductor_dcr_ohm': 2}, 'warn', True),
    (txd_NETWORK, {**txd_TWO_WAY, 'crossover_hz': 700}, 'fail', False),
    (txd_NETWORK, {**txd_FULL, 'tweeter_attenuation_db': 3}, 'fail', False),
    (txd_QRD, txd_WELLS, 'pass', True),
    (txd_QRD, {**txd_WELLS, 'periods': 2, 'temperature_c': 5, 'material': 'oak'}, 'warn', True),
    (txd_QRD, {**txd_WELLS, 'listener_distance_m': 0.5, 'well_width_m': 0.22}, 'warn', True),
    (txd_QRD, {**txd_WELLS, 'mounting': 'ceiling', 'joist_lag_bolts': True}, 'pass', True),
    (txd_QRD, {**txd_WELLS, 'well_width_m': 0.5}, 'fail', False), (txd_QRD, {**txd_WELLS, 'mounting': 'ceiling'}, 'fail', False),
    (txd_SKYLINE, txd_BLOCKS, 'pass', True),
    (txd_SKYLINE, {**without(txd_BLOCKS, 'material'), 'order_n': 5, 'listener_distance_m': 2,
                   'material_density_kg_m3': 512.5}, 'pass', True),
    (txd_SKYLINE, {**txd_BLOCKS, 'order_n': 13, 'block_width_m': 0.15, 'mounting': 'ceiling', 'joist_lag_bolts': True,
                   'backing_density_kg_m3': 800}, 'warn', True),
    (txd_SKYLINE, {**txd_BLOCKS, 'block_width_m': 0.2, 'joist_lag_bolts': True}, 'fail', False),
    (txd_SKYLINE, {**txd_BLOCKS, 'order_n': 11, 'mounting': 'ceiling'}, 'fail', False))
txd_VALID = {txd_HEAT: txd_LOAD, txd_AIR: txd_FAN, txd_CAP: txd_FILM, txd_NETWORK: txd_FULL, txd_QRD: txd_WELLS,
             txd_SKYLINE: txd_BLOCKS}
# One unsafe case of every tool; the last one in CASES. For the diffusers it is a panel that could fall from the ceiling.
txd_UNSAFE = {name: args for name, args, _, safe in txd_CASES if not safe}


def txd_engine(name, args):
    module, function = txd_ENGINE[name]
    return getattr(module, function)(args)


def txd_claim(inner):
    """What the engines audit."""
    return {'inputs': inner['inputs'], 'result': inner}


txd_VALID.update({audit: {'plan': txd_engine(name, txd_VALID[name])} for name, audit in txd_AUDITS.items()})


class txd_Case(ToolCase):
    def answered(self, tool, result):
        """What holds for every answer of every tool."""
        inner = result[txd_RESULTS[tool]]
        self.assertEqual(set(result), {'ok', 'safe', txd_RESULTS[tool], 'applied', 'playback_started', 'live_sound_changed'})
        self.assertIs(result['ok'], True)
        self.assertIs(type(result['safe']), bool)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        for name in ('applied', 'live_sound_changed'):
            self.assertIs(inner[name], False)
        self.assertEqual(inner['status'], 'fail' if inner['violations'] else 'warn' if inner['warnings'] else 'pass')
        self.assertIs(inner['ok'], inner['status'] != 'fail')
        if tool in txd_AUDITS:
            self.assertIs(result['safe'], inner['ok'])
        elif not inner['ok']:
            self.assertIs(result['safe'], False)
        self.nothing_applied(result)
        return result

    def audited(self, tool, plan, safe):
        result = self.call(tool, plan=plan)
        self.assertIs(result['safe'], safe, result['audit']['violations'])
        return result['audit']


class txd_Registration(txd_Case):
    def test_order_and_count(self):
        order = list(tools.TOOL_NAMES)
        self.assertEqual((len(order), len(set(order))), (197, 197))
        self.assertEqual(sum(tool.access == tools.READ for tool in tools.TOOLS), 136)
        first = order.index('profile_diff_audit') + 1
        self.assertEqual(tuple(order[first:first + 10]), (*txd_NAMES, 'acoustic_history_list'))

    def test_read_only_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in txd_NAMES:
                self.assertEqual((listed[name]['access'], listed[name]['enabled']), (tools.READ, True))
                self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                self.assertIs(listed[name]['annotations']['destructiveHint'], False)
                self.assertIs(listed[name]['annotations']['openWorldHint'], False)

    def test_schemas(self):
        listed = {item['name']: item for item in tools.registry()}
        for name in txd_NAMES:
            with self.subTest(name=name):
                tool = tools.BY_NAME[name]
                check_schema(tool.schema)
                validate(tool.schema, txd_VALID[name])
                self.assertEqual((set(tool.schema['properties']), list(tool.schema.get('required', []))),
                                 (txd_FIELDS[name], txd_NEEDED[name]))
                self.assertIs(tool.schema['additionalProperties'], False)
                self.assertTrue(tool.description.endswith(tools.PLAN_NOTE))
                self.assertIsNone(listed[name]['canonical'])
                self.assertNotIn(name, REGISTRY.names())
                for field, item in tool.schema['properties'].items():
                    self.assertTrue(item.get('description'), field)
                    self.assertIsInstance(item['type'], str)
                    self.assertLessEqual(set(item) - ({'items'} if field == 'devices' else set()),
                                         {'type', 'description', 'enum'}, field)  # flat, and one array

    def test_the_descriptions_name_the_ranges(self):
        for tool, limits in txd_LIMITS.items():
            properties = tools.BY_NAME[tool].schema['properties']
            numbers = {name for name, item in properties.items() if item['type'] in ('number', 'integer') and 'enum' not in item}
            self.assertEqual(numbers, set(limits))
            for field, (low, high) in limits.items():
                with self.subTest(tool=tool, field=field):
                    self.assertIn(f'{low:g} to {high:g} ' if properties[field]['type'] == 'number' else f'{low} to {high}',
                                  properties[field]['description'])

    def test_the_descriptions_name_the_inner_fields(self):
        devices = (*rt._DEVICE_FIELDS, *rt.DEVICE_KINDS, *rt.SUB_CLASSES, f'1 to {rt.MAX_DEVICES}',
                   *('{:g} to {:g}'.format(*limits) for limits in (rt.DEVICE_COUNT, rt.DUTY_CYCLE, rt.EFFICIENCY)),
                   f'{rt.DEFAULT_AMP_DUTY:g} for amplifiers', f'{rt.DEFAULT_LOAD_DUTY:g} for the rest')
        for tool, field, names in (
                (txd_HEAT, 'devices', devices), (txd_AIR, 'devices', devices),
                (txd_RACK_AUDIT, 'plan', ('heat_load', 'ventilation', 'inputs', 'result', *rt._KINDS)),
                (txd_XOVER_AUDIT, 'plan', ('tweeter_cap', 'network', 'inputs', 'result', *pc._KINDS)),
                (txd_PANEL_AUDIT, 'plan', ('qrd', 'skyline', 'inputs', 'result', *da._KINDS))):
            text = tools.BY_NAME[tool].schema['properties'][field]['description']
            for name in names:
                with self.subTest(tool=tool, field=field, name=name):
                    self.assertIn(name, text)
        for tool in (txd_CAP, txd_NETWORK):
            self.assertIn(f'below {pc.TWEETER_FLOOR_HZ:g} Hz', tools.BY_NAME[tool].description)

    def test_the_choices_are_those_of_the_engines(self):
        materials, crossovers = tuple(da.MATERIAL_KG_M3), pc.TOPOLOGIES
        expected = {
            txd_HEAT: {'cabinet_material': tuple(rt.SURFACE_W_PER_M2K)},
            txd_AIR: {'cabinet_material': tuple(rt.SURFACE_W_PER_M2K), 'dust_filter_class': tuple(rt.FILTER_FACTORS),
                      'intake_exhaust_layout': rt.LAYOUTS},
            txd_CAP: {'cap_type': pc.CAP_TYPES, 'e_series': tuple(sorted(pc.E_SERIES))}, txd_NETWORK: {'topology': crossovers},
            txd_QRD: {'order_n': da.QRD_ORDERS, 'material': materials, 'mounting': da.MOUNTINGS},
            txd_SKYLINE: {'order_n': da.SKYLINE_ORDERS, 'material': materials, 'mounting': da.MOUNTINGS}}
        for tool, fields in expected.items():
            properties = tools.BY_NAME[tool].schema['properties']
            self.assertEqual({name: tuple(item['enum']) for name, item in properties.items() if 'enum' in item}, fields)
            for field, choices in fields.items():
                for choice in choices:
                    with self.subTest(tool=tool, field=field, choice=choice):
                        result = self.call(tool, **{**txd_VALID[tool], field: choice})[txd_RESULTS[tool]]
                        self.assertEqual(result['inputs'][field], choice)

    def test_the_defaults_are_those_of_the_engines(self):
        place = {'ambient_c': 25, 'cabinet_material': 'steel_sheet'}
        panel = {'speed_of_sound_m_s': 343, 'material': 'plywood', 'mounting': 'wall', 'joist_lag_bolts': False,
                 'drywall_anchor_limit_kg': 10, 'ceiling_unsupported_limit_kg': 5}
        for tool, args, defaults in (
                (txd_HEAT, {'devices': [txd_AMP]}, place),
                (txd_AIR, {'total_heat_w': 50, 'fan_cfm': 50}, {
                    **place, 'target_max_internal_c': 45, 'dust_filter_class': 'none',
                    'intake_exhaust_layout': 'passive_vents', 'fan_count': 1}),
                (txd_CAP, {'tweeter_impedance_ohm': 8, 'dsp_crossover_hz': 2500}, {'cap_corner_ratio': 0.5, 'e_series': 24}),
                (txd_NETWORK, txd_TWO_WAY, {'tweeter_attenuation_db': 0}),
                (txd_QRD, txd_WELLS, {**panel, 'fin_thickness_m': 0.006, 'periods': 1, 'panel_height_m': 1.2,
                                      'back_thickness_m': 0.012, 'end_cap_thickness_m': 0.012}),
                (txd_SKYLINE, without(txd_BLOCKS, 'material'), {**panel, 'backing_thickness_m': 0.018})):
            inputs = self.call(tool, **args)[txd_RESULTS[tool]]['inputs']
            for field, default in defaults.items():
                with self.subTest(tool=tool, field=field):
                    self.assertEqual(inputs[field], default)
                    self.assertRegex(tools.BY_NAME[tool].schema['properties'][field]['description'],
                                     rf'Default {re.escape(str(default).lower())}(?![\w.]*\w)')

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            for topic in ('amplifier rack heat and cabinet ventilation',
                          'passive crossover networks and tweeter protection capacitors', 'QRD and skyline diffuser design'):
                self.assertIn(topic, acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in txd_NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_module_opens_nothing(self):
        nodes = list(ast.walk(ast.parse(Path(thermal_xover_diffuser_ops.__file__).read_text(encoding='utf-8'))))
        plain = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
        relative = {(node.level, node.module or alias.name) for node in nodes if isinstance(node, ast.ImportFrom)
                    for alias in node.names}
        self.assertEqual(plain, {'contextlib'})
        self.assertEqual(relative, {(2, 'rack_thermal_advisor'), (2, 'passive_crossover_advisor'), (2, 'diffuser_advisor'),
                                    (1, 'acoustics_ops'), (1, 'errors'), (1, 'field_advisor_ops'), (1, 'loudness_ops'),
                                    (1, 'maintenance_cabling_ops')})
        self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})

    def test_the_calls_open_nothing(self):
        refused = AssertionError('the tool opened something')
        with mock.patch('builtins.open', side_effect=refused), mock.patch('os.open', side_effect=refused), \
                mock.patch('socket.socket', side_effect=refused), mock.patch('subprocess.Popen', side_effect=refused):
            for name in txd_NAMES:
                self.assertIs(tools.BY_NAME[name].handler(None, copy.deepcopy(txd_VALID[name]))['safe'], True, name)


class txd_Results(txd_Case):
    def test_the_same_in_every_mode(self):
        answers = []
        for h in self.servers():
            answers.append([self.call(name, h, **txd_VALID[name]) for name in txd_NAMES]
                           + [self.call(name, h, **args) for name, args, *_ in txd_CASES])
            self.assertTrue(all(answer['safe'] for answer in answers[-1][:len(txd_NAMES)]))
        self.assertEqual(len(answers), 4)
        for other in answers[1:]:
            self.assertEqual(other, answers[0])

    def test_verdicts_and_results_of_the_engines(self):
        self.assertEqual(set(txd_UNSAFE), set(txd_AUDITS))
        for number, (name, args, status, safe) in enumerate(txd_CASES):
            with self.subTest(number=number, name=name):
                answer = self.call(name, **args)
                result = answer[txd_RESULTS[name]]
                self.assertEqual((result['status'], answer['safe']), (status, safe))
                self.assertEqual(result, txd_engine(name, args))

    def test_every_option_reaches_the_engine(self):
        place = {'ambient_f': 80, 'cabinet_volume_l': 200, 'cabinet_surface_m2': 1.5, 'cabinet_material': 'wood'}
        fans = {'target_max_internal_c': 40, 'dust_filter_class': 'merv8', 'intake_exhaust_layout': 'push_pull',
                'vent_area_cm2': 90, 'fan_cfm': 40, 'fan_count': 2, 'fan_dba_at_1m': 25}
        panel = {'listener_distance_m': 3, 'mounting': 'ceiling', 'joist_lag_bolts': True, 'drywall_anchor_limit_kg': 12,
                 'ceiling_unsupported_limit_kg': 4}
        cases = (
            (txd_HEAT, {'devices': [txd_AMP], **place}), (txd_HEAT, {**txd_LOAD, 'ambient_c': 20}),
            (txd_AIR, {'devices': [txd_AMP], **place, **fans}), (txd_AIR, {**txd_FAN, **fans}),
            (txd_CAP, {**txd_FILM, 'cap_corner_ratio': 0.4, 'cap_voltage_rating_v': 400, 'e_series': 12}),
            (txd_CAP, {'tweeter_re_ohm': 6, 'dsp_crossover_hz': 3000, 'target_corner_hz': 1500}),
            (txd_CAP, {'tweeter_z_at_crossover_ohm': 7, 'dsp_crossover_hz': 3000}),
            (txd_NETWORK, txd_FULL), (txd_NETWORK, {**txd_TWO_WAY, 'attenuation_db': 4}),
            (txd_QRD, {**txd_WELLS, **panel, 'fin_thickness_m': 0.004, 'periods': 2, 'panel_height_m': 0.6,
                       'back_thickness_m': 0.009, 'end_cap_thickness_m': 0, 'speed_of_sound_m_s': 340, 'material': 'mdf'}),
            (txd_QRD, {**txd_WELLS, 'temperature_c': 10, 'material_density_kg_m3': 500}),
            (txd_SKYLINE, {**txd_BLOCKS, **panel, 'backing_thickness_m': 0.012, 'backing_density_kg_m3': 700,
                           'speed_of_sound_m_s': 340}),
            (txd_SKYLINE, {**without(txd_BLOCKS, 'material'), 'temperature_c': 10, 'material_density_kg_m3': 500}))
        renamed = {'tweeter_re_ohm': ('tweeter_impedance_ohm', 6), 'tweeter_z_at_crossover_ohm': ('tweeter_impedance_ohm', 7),
                   'attenuation_db': ('tweeter_attenuation_db', -4)}
        for name in txd_AUDITS:
            self.assertEqual({field for tool, args in cases if tool == name for field in args}, txd_FIELDS[name])
        for name, args in cases:
            with self.subTest(name=name, args=sorted(args)):
                result = self.call(name, **args)[txd_RESULTS[name]]
                self.assertEqual(result, txd_engine(name, args))
                for field, value in args.items():
                    if field == 'devices':  # the engine fills in what was not given
                        self.assertEqual([{key: item[key] for key in given} for item, given in zip(result['inputs'][field], value)],
                                         value)
                    else:
                        field, value = renamed.get(field, (field, value))
                        self.assertEqual(result['inputs'][field], value)

    def test_rack_heat(self):
        """Heat, surface and airflow, worked out here on their own."""
        load = self.call(txd_HEAT, **txd_LOAD)['heat_load']
        heat, surface = 8 + 200 * 0.125 * (1 / 0.85 - 1), 2 * (0.6 * 0.9 + 0.6 * 0.45 + 0.9 * 0.45)
        self.assertAlmostEqual(load['total_heat_w'], heat, places=5)
        self.assertAlmostEqual(load['passive_capacity_w'], surface * 5 * (45 - 25), places=5)
        self.assertEqual((load['cooling_needed'], load['verdict']), ('passive', 'suitable'))
        self.assertEqual(self.call(txd_HEAT, devices=[txd_AMP])['heat_load']['cooling_needed'], 'unknown')
        air = self.call(txd_AIR, **txd_FAN)['ventilation']
        self.assertAlmostEqual(air['required_cfm'], 1.76 * 100 / (45 - 30), places=5)
        self.assertAlmostEqual(air['internal_c'], 30 + 1.76 * 100 / 50, places=5)
        hot = self.call(txd_AIR, **txd_UNSAFE[txd_AIR])
        self.assertEqual((hot['safe'], hot['ventilation']['verdict']), (False, 'do_not_use_as_is'))
        self.assertLessEqual({'sealed_enclosure_overheat', 'thermal_shutdown_risk'}, set(hot['ventilation']['flags']))

    def test_a_heat_load_can_be_planned_further(self):
        load = self.call(txd_HEAT, **txd_LOAD)['heat_load']
        total, devices = (self.call(txd_AIR, **{**without(txd_FAN, 'total_heat_w'), **args})['ventilation']
                          for args in ({'total_heat_w': load['total_heat_w']}, {'devices': [txd_AMP]}))
        self.assertEqual(without(total, 'inputs'), without(devices, 'inputs'))

    def test_passive_crossovers(self):
        """Parts, worked out here on their own."""
        cap = self.call(txd_CAP, **txd_FILM)['tweeter_cap']
        self.assertAlmostEqual(cap['c_exact_uf'], 1e6 / (2 * math.pi * 8 * 1250), places=5)
        self.assertEqual(cap['standard_cap_uf'], 16)
        self.assertAlmostEqual(cap['v_peak_v'], math.sqrt(2 * 100 * 8), places=5)
        for topology, factor in (('bw1_6db', 1), ('bw2_12db', math.sqrt(2)), ('lr2_12db', 2)):
            network = self.call(txd_NETWORK, **{**txd_TWO_WAY, 'topology': topology})['network']
            omega = 2 * math.pi * 2500
            self.assertAlmostEqual(network['woofer_low_pass']['inductor_mh'], 1e3 * factor * 8 / omega, places=5)
            self.assertAlmostEqual(network['tweeter_high_pass']['capacitor_uf'], 1e6 / (factor * omega * 6), places=5)

    def test_a_refused_crossover_has_no_parts(self):
        for changes, flag in (({'crossover_hz': 700}, 'below_tweeter_floor'), ({'tweeter_attenuation_db': 3}, 'boost_forbidden')):
            answer = self.call(txd_NETWORK, **{**txd_FULL, **changes})
            network = answer['network']
            self.assertEqual((answer['safe'], network['flags']), (False, [flag]))
            self.assertEqual({network[part] for part in ('woofer_low_pass', 'tweeter_high_pass', 'l_pad', 'zobel')}, {None})
        for changes, flag in (({'dsp_crossover_hz': 799}, 'below_tweeter_floor'),
                              ({'cap_type': pc.POLARIZED_CAP}, 'polarized_cap_forbidden')):
            answer = self.call(txd_CAP, **{**txd_FILM, **changes})
            self.assertEqual((answer['safe'], answer['tweeter_cap']['flags'], answer['tweeter_cap']['standard_cap_uf']),
                             (False, [flag], None))

    def test_diffusers(self):
        """Depths and heights, worked out here on their own."""
        qrd = self.call(txd_QRD, **txd_WELLS)['qrd']
        for depth, residue in zip(qrd['well_depths_m'], (0, 1, 4, 2, 2, 4, 1), strict=True):
            self.assertAlmostEqual(depth, residue * 343 / (2 * 7 * 800), places=5)
        skyline = self.call(txd_SKYLINE, **txd_BLOCKS)['skyline']
        for i, row in enumerate(skyline['height_matrix_m']):
            for j, height in enumerate(row):
                self.assertAlmostEqual(height, (i * i + j * j) % 7 * 343 / (2 * 7 * 1000), places=5)

    def test_a_panel_too_heavy_for_the_ceiling(self):
        """It is never safe without bolts into the joists; with them, or on a wall, it is."""
        for tool, args in ((txd_QRD, txd_WELLS), (txd_SKYLINE, {**txd_BLOCKS, 'order_n': 11})):
            for changes, unsafe in (({'mounting': 'ceiling'}, True), ({'mounting': 'ceiling', 'joist_lag_bolts': False}, True),
                                    ({'mounting': 'ceiling', 'joist_lag_bolts': True}, False), ({'mounting': 'wall'}, False),
                                    ({'mounting': 'ceiling', 'ceiling_unsupported_limit_kg': 100}, False)):
                with self.subTest(tool=tool, changes=changes):
                    answer = self.call(tool, **{**args, **changes})
                    panel = answer[txd_RESULTS[tool]]
                    self.assertGreater(panel['estimated_weight_kg'], da.DEFAULT_CEILING_KG)
                    self.assertEqual((panel['ceiling_mounting_unsafe'], answer['safe']), (unsafe, not unsafe))
                    self.assertEqual('ceiling_mounting_unsafe' in panel['flags'], unsafe)
                    audit = self.audited(txd_PANEL_AUDIT, answer, not unsafe)
                    self.assertIs(audit['ok'], True)  # the report itself is honest

    def test_an_unsafe_ceiling_outweighs_a_good_verdict(self):
        for tool in (txd_QRD, txd_SKYLINE):
            for value in (True, None, 0):
                bad = {**txd_engine(tool, txd_VALID[tool]), 'ceiling_mounting_unsafe': value}
                with self.subTest(tool=tool, value=value), mock.patch.object(*txd_ENGINE[tool], return_value=bad):
                    self.assertIs(tools.BY_NAME[tool].handler(None, txd_VALID[tool])['safe'], False)


class txd_Refusals(txd_Case):
    def refused(self, tool, name, value):
        args = without(txd_VALID[tool], *txd_INSTEAD.get(name, ()))
        with self.subTest(tool=tool, name=name, value=str(value)[:20] if type(value) is not int else 'int'):
            self.assertIn(name, self.denied(tool, **{**args, name: value}).message)

    def test_wrong_types(self):
        wrong = {'object': NOT_OBJECTS, 'number': NOT_NUMBERS, 'integer': (*NOT_NUMBERS, 7.5, 0, 6000), 'string': NOT_CHOICES,
                 'boolean': (None, 0, 1, 'true', [], {}), 'array': (None, {}, 'amp', 5, True, [], [5], [None], [[]], [{}])}
        for tool in txd_NAMES:
            for name, item in tools.BY_NAME[tool].schema['properties'].items():
                for value in wrong[item['type']]:
                    self.refused(tool, name, value)

    def test_ranges(self):
        for tool, limits in txd_LIMITS.items():
            for name, (low, high) in limits.items():
                step = 1 if type(low) is int else 1e-6
                self.refused(tool, name, low - step)
                self.refused(tool, name, high + step)
        for tool, name, values in ((txd_CAP, 'e_series', (6, 13, 48)), (txd_QRD, 'order_n', (5, 9, 29)),
                                   (txd_SKYLINE, 'order_n', (3, 9, 17))):
            for value in values:
                self.refused(tool, name, value)

    def test_missing_and_unknown_fields(self):
        for name in txd_NAMES:
            for field in txd_NEEDED[name]:
                self.assertIn(field, self.denied(name, **without(txd_VALID[name], field)).message)
            for field in ('apply', 'applied', 'path', 'playback', 'gain_db'):
                self.assertIn(field, self.denied(name, **txd_VALID[name], **{field: True}).message)

    def test_inner_fields_and_reasons(self):
        def devices(**changes):
            return {'devices': [txd_AMP, {**txd_AMP, **changes}]}

        for tool, args, text, reason in (
                (txd_HEAT, devices(foo=1), 'devices[1].foo', 'unknown_field'),
                (txd_HEAT, devices(kind='toaster'), 'devices[1].kind', None),
                (txd_HEAT, devices(load_w=5), 'devices[1].load_w', None),
                (txd_HEAT, devices(count=0), 'devices[1].count', None), (txd_HEAT, devices(count=True), 'devices[1].count', None),
                (txd_HEAT, devices(rated_output_w=NAN), 'rated_output_w', None),
                (txd_HEAT, devices(efficiency=1), 'devices[1].efficiency', None),
                (txd_HEAT, {'devices': [{'kind': 'amp_class_d'}]}, 'devices[0].rated_output_w', 'missing_field'),
                (txd_HEAT, {'devices': [{'kind': 'dsp_dac'}]}, 'devices[0].load_w', 'missing_field'),
                (txd_HEAT, {'devices': [txd_AMP] * (rt.MAX_DEVICES + 1)}, 'devices', None),
                (txd_HEAT, {**txd_LOAD, 'ambient_c': 20, 'ambient_f': 70}, 'only one', None),
                (txd_HEAT, without(txd_LOAD, 'cabinet_depth_mm'), 'belong together', 'missing_field'),
                (txd_HEAT, {**txd_LOAD, 'cabinet_volume_l': 90}, 'not both', None),
                (txd_AIR, {}, 'total_heat_w', 'missing_field'), (txd_AIR, {**txd_FAN, 'devices': [txd_AMP]}, 'exactly one', None),
                (txd_CAP, {'dsp_crossover_hz': 2500}, 'tweeter_impedance_ohm', 'missing_field'),
                (txd_CAP, {**txd_FILM, 'tweeter_re_ohm': 6}, 'must be equal', 'conflicting_fields'),
                (txd_CAP, {**txd_FILM, 'cap_corner_ratio': 0.5, 'target_corner_hz': 900}, 'only one', 'conflicting_fields'),
                (txd_CAP, {**txd_FILM, 'target_corner_hz': 2500}, 'target_corner_hz', None),
                (txd_NETWORK, {**txd_FULL, 'attenuation_db': -3}, 'contradict', 'conflicting_fields'),
                (txd_NETWORK, without(txd_FULL, 'woofer_le_mh'), 'belong together', 'missing_field'),
                (txd_QRD, {**txd_WELLS, 'speed_of_sound_m_s': 343, 'temperature_c': 20}, 'only one', 'conflicting_fields'),
                (txd_SKYLINE, {**txd_BLOCKS, 'material_density_kg_m3': 500}, 'only one', 'conflicting_fields')):
            with self.subTest(tool=tool, text=text):
                error = self.denied(tool, **args)
                self.assertIn(text, error.message)
                self.assertEqual(error.details, {'reason': reason} if reason else {})

    def test_what_cannot_be_computed_is_refused(self):
        for name in txd_AUDITS:
            good = txd_engine(name, txd_VALID[name])
            for engine in ({'return_value': {**good, 'extra': NAN}}, {'return_value': {**good, 'extra': [INF]}},
                           {'side_effect': ZeroDivisionError()}, {'side_effect': ValueError('private text')}):
                with self.subTest(name=name, engine=list(engine)), mock.patch.object(*txd_ENGINE[name], **engine):
                    error = self.denied(name, **txd_VALID[name])
                    self.assertEqual(error.details, {'reason': 'not_computable'})
                    self.assertNotIn('private text', error.message)

    def test_a_wrong_engine_result_is_not_returned(self):
        for name in txd_NAMES:
            good = txd_engine(name, txd_VALID[name] if name in txd_AUDITS else txd_claim(txd_VALID[name]['plan']))
            self.assertIs(good['ok'], True)
            for broken, bad in (('applied', {**good, 'applied': True}), ('applied', without(good, 'applied')),
                                ('live_sound_changed', {**good, 'live_sound_changed': None}),
                                ('live_sound_changed', without(good, 'live_sound_changed')),
                                ('applied', {**good, 'extra': [{'applied': True}]})):
                with self.subTest(name=name, broken=broken), mock.patch.object(*txd_ENGINE[name], return_value=bad):
                    error = self.denied(name, 'unsafe_parameter', **txd_VALID[name])
                    self.assertEqual(error.details['broken_limits'], [broken])


class txd_Audits(txd_Case):
    def results(self):
        """(tool, its audit, whole answer, engine result) of a safe case of every tool that can be audited."""
        for name, audit in txd_AUDITS.items():
            whole = self.call(name, **txd_VALID[name])
            yield name, audit, whole, whole[txd_RESULTS[name]]

    def test_genuine_results(self):
        """An honest result is genuine, and as safe as the tool said."""
        for number, (name, args, status, safe) in enumerate(txd_CASES):
            whole = json.loads(json.dumps(self.call(name, **args)))
            inner = whole[txd_RESULTS[name]]
            with self.subTest(number=number, name=name):
                # The last one is the form of the engine, with the arguments as they were given.
                reports = [self.audited(txd_AUDITS[name], plan, safe)
                           for plan in (whole, inner, txd_claim(inner), {'inputs': args, 'result': inner})]
                for report in reports:
                    self.assertEqual(report, txd_engine(txd_AUDITS[name], txd_claim(inner)))
                self.assertEqual((reports[0]['ok'], reports[0]['audited_kind']), (True, inner['kind']))
                for field in ('severity', 'verdict'):
                    self.assertEqual(reports[0]['recomputed_' + field], inner[field])

    def test_every_verdict_of_the_engines_is_known(self):
        """A new or renamed verdict must be sorted into safe or unsafe here, and until then it is unsafe."""
        for engine in (rt, pc, da):
            self.assertEqual(engine.SEVERITIES, ('ok', 'warn', 'action_required'))
            self.assertEqual(engine.VERDICTS, {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'})
        for name in txd_AUDITS:
            good = txd_engine(name, txd_VALID[name])
            for changes in ({'severity': 'new'}, {'verdict': 'new'}, {'verdict': 'improve'}, {'status': 'new'}, {'ok': 1},
                            {'severity': 'action_required', 'verdict': 'do_not_use_as_is'}):
                with self.subTest(name=name, changes=changes), \
                        mock.patch.object(*txd_ENGINE[name], return_value={**good, **changes}):
                    self.assertIs(tools.BY_NAME[name].handler(None, txd_VALID[name])['safe'], False)

    def test_marked_as_applied(self):
        for name, audit, whole, inner in self.results():
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'false'):
                    with self.subTest(name=name, flag=flag, value=value):
                        self.audited(audit, replaced(whole, (flag,), value), False)
                        self.audited(audit, replaced(whole, (txd_RESULTS[name], flag), value), False)
                        report = self.audited(audit, {**inner, flag: value}, False)
                        self.assertEqual({check['name']: check['status'] for check in report['checks']}['read_only'], 'fail')

    def test_nothing_may_be_left_out_or_added(self):
        for name, audit, whole, inner in self.results():
            for changed in ({**whole, 'safe': False}, {**whole, 'ok': 1}, {**whole, 'playback_started': True},
                            {**whole, 'gain_db': 3}, without(whole, 'safe'), {**inner, 'note': 'x'}, {**inner, 'result': {}},
                            {**txd_claim(inner), 'kind': inner['kind']}):
                self.audited(audit, changed, False)
            for field in inner:
                with self.subTest(name=name, field=field):
                    self.audited(audit, without(inner, field), False)

    def test_changed_values(self):
        for name, path, value in (
                (txd_HEAT, ('total_heat_w',), 1.0), (txd_HEAT, ('devices', 0, 'heat_w'), 1.0),
                (txd_HEAT, ('passive_capacity_w',), 900.0), (txd_HEAT, ('cooling_needed',), 'active'),
                (txd_HEAT, ('kind',), 'cabinet_ventilation'), (txd_HEAT, ('inputs', 'ambient_c'), 44),
                (txd_HEAT, ('inputs', 'devices', 0, 'rated_output_w'), 5000), (txd_HEAT, ('inputs', 'cabinet_width_mm'), NAN),
                (txd_AIR, ('required_cfm',), 1.0), (txd_AIR, ('internal_c',), 31.0), (txd_AIR, ('effective_cfm',), 500.0),
                (txd_AIR, ('inputs', 'fan_cfm'), 5), (txd_AIR, ('inputs', 'dust_filter_class'), 'hepa'),
                (txd_AIR, ('inputs', 'intake_exhaust_layout'), 'sealed'), (txd_AIR, ('flags',), ['fan_noise_high']),
                (txd_CAP, ('standard_cap_uf',), 160.0), (txd_CAP, ('min_cap_voltage_v',), 10.0),
                (txd_CAP, ('recommended_cap_voltage_v',), 50.0), (txd_CAP, ('inputs', 'dsp_crossover_hz'), 500),
                (txd_CAP, ('inputs', 'cap_type'), 'polarized_electrolytic'), (txd_CAP, ('verdict',), 'improve'),
                (txd_NETWORK, ('woofer_low_pass', 'inductor_mh'), 0.1), (txd_NETWORK, ('tweeter_high_pass', 'capacitor_uf'), 100.0),
                (txd_NETWORK, ('l_pad',), None), (txd_NETWORK, ('inputs', 'tweeter_attenuation_db'), 3),
                (txd_NETWORK, ('inputs', 'topology'), 'bw1_6db'), (txd_NETWORK, ('inputs', 'crossover_hz'), 700),
                (txd_QRD, ('estimated_weight_kg',), 1.0), (txd_QRD, ('well_depths_m', 1), 0.0), (txd_QRD, ('sequence', 2), 3),
                (txd_QRD, ('stud_mounting_required',), True), (txd_QRD, ('ceiling_mounting_unsafe',), 0),
                (txd_QRD, ('inputs', 'mounting'), 'ceiling'), (txd_QRD, ('cut_list', 'divider_fins', 'count'), 2),
                (txd_SKYLINE, ('estimated_weight_kg',), 1.0), (txd_SKYLINE, ('residue_matrix', 1, 1), 0),
                (txd_SKYLINE, ('blocks_present',), 49), (txd_SKYLINE, ('inputs', 'material'), 'oak'),
                (txd_SKYLINE, ('inputs', 'joist_lag_bolts'), 1), (txd_SKYLINE, ('checks',), [])):
            with self.subTest(name=name, path=path):
                whole = self.call(name, **txd_VALID[name])
                self.audited(txd_AUDITS[name], replaced(whole, (txd_RESULTS[name], *path), value), False)
                report = self.audited(txd_AUDITS[name], replaced(whole[txd_RESULTS[name]], path, value), False)
                self.assertTrue(report['violations'])

    def test_a_hidden_risk(self):
        """A bad result that is made to look good."""
        good = {'ok': True, 'status': 'pass', 'violations': [], 'warnings': [], 'severity': 'ok', 'verdict': 'suitable',
                'flags': [], 'ceiling_mounting_unsafe': False}
        for name, args in txd_UNSAFE.items():
            whole = self.call(name, **args)
            inner = {field: good.get(field, value) for field, value in whole[txd_RESULTS[name]].items()}
            inner['checks'] = [{**check, 'status': 'pass'} for check in inner['checks']]
            with self.subTest(name=name):
                self.assertIs(self.audited(txd_AUDITS[name], inner, False)['ok'], False)
                self.audited(txd_AUDITS[name], {**whole, 'safe': True, txd_RESULTS[name]: inner}, False)
                self.audited(txd_AUDITS[name], {**whole, 'safe': True}, False)

    def test_garbage_and_foreign_results(self):
        nested = 0
        for _ in range(60):
            nested = {'a': nested}
        answers = {name: self.call(name, **txd_VALID[name]) for name in txd_NAMES}
        for audit in txd_AUDIT_NAMES:
            foreign = [whole for name, whole in answers.items() if txd_AUDITS.get(name) != audit]
            names = [txd_RESULTS[name] for name, its in txd_AUDITS.items() if its == audit]
            for plan in ({}, {'foo': 1}, {'kind': []}, {'kind': 'qrd_diffuser'}, {'result': {}}, {'inputs': {}, 'result': None},
                         {'applied': NAN}, nested, {names[0]: {}}, {names[0]: None, names[1]: []},
                         self.call(audit, plan={}), *foreign, *(whole[txd_RESULTS[name]] for name, whole in answers.items()
                                                                if whole in foreign)):
                with self.subTest(audit=audit, plan=str(plan)[:40]):
                    self.assertTrue(self.audited(audit, plan, False)['violations'])

    def test_an_engine_that_raises_is_a_failed_audit(self):
        for audit in txd_AUDIT_NAMES:
            usual = txd_engine(audit, {})
            for error in (RuntimeError('private text'), RecursionError()):
                with mock.patch.object(*txd_ENGINE[audit], side_effect=error):
                    result = self.call(audit, **txd_VALID[audit])
                self.assertEqual((result['safe'], result['audit']['status']), (False, 'fail'))
                self.assertNotIn('private text', json.dumps(result))
                self.assertEqual(set(result['audit']), set(usual))
                self.assertEqual([check['name'] for check in result['audit']['checks']],
                                 [check['name'] for check in usual['checks']])
                self.assertEqual([set(check) for check in result['audit']['checks']], [set(check) for check in usual['checks']])
            for broken in (None, {}, [], without(txd_engine(audit, txd_claim(txd_VALID[audit]['plan'])), 'status')):
                with mock.patch.object(*txd_ENGINE[audit], return_value=broken):
                    self.assertIs(self.call(audit, **txd_VALID[audit])['safe'], False)


@unittest.skipUnless(HAVE_SDK, 'MCP SDK not installed in this interpreter (pip install -r requirements.txt)')
class txd_RoundTrip(txd_Case):
    session = Transport.session

    def test_round_trip_in_both_modes(self):
        for worker in (None, fakes.FakeWorker()):
            h = fakes.Harness(self, fakes.READ_ONLY, worker=worker)
            rpc = self.session(h)
            listed = {tool['name']: tool for tool in rpc('tools/list')['tools']}
            for name in txd_NAMES:
                with self.subTest(name=name, worker=worker is not None):
                    self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                    self.assertEqual(listed[name]['inputSchema'], tools.BY_NAME[name].schema)
                    for args, safe in ((txd_VALID[name], True), (txd_UNSAFE.get(name), False)):
                        if args is None:
                            continue
                        answer = rpc('tools/call', name=name, arguments=args)
                        self.assertFalse(answer['isError'])
                        self.assertIs(self.answered(name, answer['structuredContent'])['safe'], safe)
                        if name in txd_AUDITS:
                            audit = rpc('tools/call', name=txd_AUDITS[name], arguments={'plan': answer['structuredContent']})
                            self.assertIs(audit['structuredContent']['safe'], safe)
            self.silent(h)


if __name__ == '__main__':
    unittest.main()
