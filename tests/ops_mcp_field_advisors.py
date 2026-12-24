"""The nine field advisor tools of the Ops MCP: blind listening tests, garage climate and shop noise.

The engines have their own tests; here it is the tools: registration, schemas, discovery, results in both modes,
refusals, audits, and that nothing is ever contacted, stored, played or applied. Synthetic data only.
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
from garage_audio import environment_advisor as ea  # noqa: E402
from garage_audio import listening_test_advisor as lt  # noqa: E402
from garage_audio import noise_floor_advisor as nf  # noqa: E402
from garage_audio.capability_registry import REGISTRY  # noqa: E402
from garage_audio.ops_mcp import discovery, field_advisor_ops, tools, transport  # noqa: E402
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
        self.assertEqual((len(order), len(set(order))), (163, 163))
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


if __name__ == '__main__':
    unittest.main()
