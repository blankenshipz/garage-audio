"""Ops MCP speaker protection and limiter calibration tools, through ``tools.call``.

Synthetic only: the fakes of tests/fixtures/ops_mcp/fakes.py stand in for CamillaDSP, Music Assistant and the dashboard.
Nothing here opens a sound device or a network socket. tests/limiter_advisor.py tests the engine. Run it with
PYTHONPATH=. python3 -B tests/ops_mcp_limiter.py.
"""
import ast
import copy
import importlib.util
import inspect
import json
import math
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import limiter_advisor as la
from garage_audio.capability_registry import REGISTRY
from garage_audio.ops_mcp import discovery, limiter_ops, tools
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import check_schema

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

DESIGN, SIMULATE, AUDIT = NAMES = ('limiter_design', 'limiter_simulate', 'limiter_audit')
OPTIONS = set(inspect.signature(la.design_limiter_plan).parameters)
LEVELS = {'digital_drive_dbfs', 'target_spl_db', 'distance_m', 'test_frequencies_hz'}
FIELDS = {DESIGN: {*OPTIONS, 'list_presets'}, SIMULATE: {'plan', *OPTIONS, *LEVELS}, AUDIT: {'plan', 'digital_drive_dbfs'}}
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (True, False, NAN, INF, -INF, '8', None, [8], {}, 10 ** 400)
AMP = {'amp_power_w': 400, 'amp_gain_db': 32}
WOOFER = {'driver_preset': 'garage_pa_10', **AMP}
TWEETER = {'driver_preset': 'compression_tweeter_1in', 'amp_gain_db': 26}
OUT_OF_RANGE = {
    'rms_power_w': (0, 20001), 'impedance_ohms': (1.9, 33), 'sensitivity_db': (39, 131), 'ported_tuning_hz': (9, 201),
    'amp_power_w': (0, 20001), 'amp_gain_db': (-1, 61), 'amp_max_vrms': (0, 1001), 'dac_max_vrms': (0, 101),
    'crest_factor_db': (-1, 25), 'safety_margin_db': (-1, 25), 'tweeter_hpf_hz': (799, 20001),
    'subsonic_hpf_hz': (14, 501)}


def plan_of(**options):
    return la.design_limiter_plan(**(options or WOOFER))


def replaced(value, path, new):
    """A deep copy with the value at ``path`` replaced."""
    value = copy.deepcopy(value)
    target = value
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = new
    return value


def nested(depth):
    leaf = 0
    for _ in range(depth):
        leaf = {'a': leaf}
    return leaf


VALID = {DESIGN: WOOFER, SIMULATE: {'plan': plan_of(), 'digital_drive_dbfs': -20}, AUDIT: {'plan': plan_of()}}
RESULTS = {DESIGN: 'plan', SIMULATE: 'simulation', AUDIT: 'audit'}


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
        """``applied`` is False wherever it occurs, and the whole result is strict JSON."""
        json.dumps(value, allow_nan=False)
        stack = [value]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                self.assertIs(item.get('applied', False), False)
                stack.extend(item.values())
            elif isinstance(item, (list, tuple)):
                stack.extend(item)

    def call(self, tool, h=None, **args):
        h, before = h or fakes.Harness(self, fakes.READ_ONLY), repr(args)  # repr: NaN is not equal to itself
        result = tools.call(h.ctx, tool, args)
        self.assertEqual(repr(args), before)
        self.assertIs(result['ok'], True)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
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

    def unsafe(self, plan, *checks, **args):
        """The audit returns the plan as unsafe, and at least these checks failed."""
        result = self.call(AUDIT, plan=plan, **args)
        self.assertEqual((result['safe'], result['audit']['ok'], result['audit']['safe']), (False, False, False))
        self.assertTrue(result['audit']['violations'])
        self.assertLessEqual(set(checks), {check['name'] for check in result['audit']['checks'] if not check['ok']})


class Design(Case):
    def test_same_result_as_the_engine(self):
        full = {'driver_type': 'subwoofer', 'rms_power_w': 300, 'impedance_ohms': 4, 'sensitivity_db': 90,
                'enclosure': 'ported', 'ported_tuning_hz': 32, 'amp_power_w': 500, 'amp_gain_db': 29, 'amp_max_vrms': 40,
                'dac_preset': 'balanced_pro_4dbu', 'crest_factor_db': 7, 'safety_margin_db': 3.1, 'subsonic_hpf_hz': 30}
        for options in (WOOFER, TWEETER, full, {**full, 'dac_max_vrms': 1.5}, {**TWEETER, 'tweeter_hpf_hz': 2500}):
            with self.subTest(options=options):
                result, plan = self.call(DESIGN, **options), la.design_limiter_plan(**options)
                self.assertEqual((result['plan'], result['audit']), (plan, la.audit_limiter_plan(plan)))
                self.assertIs(result['audit']['safe'], True)
                self.assertNotIn('presets', result)

    def test_the_plan_is_complete(self):
        plan = self.call(DESIGN, **WOOFER)['plan']
        self.assertEqual(plan['limiter']['clip_limit'], -8.99)  # 3.01 dB below the thermal limit
        self.assertLessEqual({'lookahead_ms', 'attack_ms', 'release_ms'}, set(plan['limiter']['timing']))
        self.assertLessEqual({'rms_ceiling_dbfs', 'peak_ceiling_dbfs', 'amp_ceiling_dbfs'}, set(plan['limiter']))
        self.assertEqual(plan['camilladsp_preview']['pipeline'][0]['names'], ['subsonic_hpf', 'protect_limiter'])
        self.assertTrue(plan['warnings'] and plan['recommendations'])

    def test_every_preset(self):
        for name, preset in la.DRIVER_PRESETS.items():
            with self.subTest(preset=name):
                result = self.call(DESIGN, driver_preset=name, **AMP)
                plan = result['plan']
                self.assertEqual((plan['driver_type'], plan['enclosure']), (preset['driver_type'], preset['enclosure']))
                self.assertEqual(plan['parameters']['rms_power_w'], preset['rms_power_w'])
                self.assertIs(plan['limiter']['enabled'], True)
                self.assertLessEqual(plan['limiter']['clip_limit'], 0)
                self.assertIs(self.call(AUDIT, plan=plan)['safe'], True)
                self.assertIs(self.call(AUDIT, plan=result)['safe'], True)

    def test_list_presets(self):
        with mock.patch.object(la, 'design_limiter_plan', side_effect=AssertionError):
            result = self.call(DESIGN, list_presets=True)
        self.assertEqual(result['presets'], la.DRIVER_PRESETS)
        self.assertEqual(set(result), {'ok', 'presets', 'applied', 'playback_started', 'live_sound_changed'})
        result['presets']['garage_pa_10']['rms_power_w'] = 1  # a copy
        self.assertEqual(la.DRIVER_PRESETS['garage_pa_10']['rms_power_w'], 200)
        both = self.call(DESIGN, list_presets=True, **WOOFER)
        self.assertEqual((both['plan'], both['presets']), (plan_of(), la.DRIVER_PRESETS))
        self.assertIs(self.call(AUDIT, plan=both)['safe'], True)
        self.assertIs(self.call(SIMULATE, plan=both, digital_drive_dbfs=-20)['safe'], True)
        self.assertEqual(self.call(DESIGN, list_presets=False, **WOOFER), self.call(DESIGN, **WOOFER))
        self.assertEqual(self.refused(DESIGN, list_presets=False).details['reason'], 'missing_parameter')

    def test_a_tweeter_has_a_highpass(self):
        plan = self.call(DESIGN, **TWEETER)['plan']
        self.assertEqual([entry['name'] for entry in plan['filters']], ['tweeter_hpf'])
        self.assertGreaterEqual(plan['filters'][0]['freq_hz'], 800)
        self.assertGreaterEqual(plan['camilladsp_preview']['filters']['tweeter_hpf']['parameters']['freq'], 800)
        self.assertEqual(self.call(DESIGN, **TWEETER, tweeter_hpf_hz=800)['plan']['filters'][0]['freq_hz'], 800)
        self.refused(DESIGN, **TWEETER, tweeter_hpf_hz=799.9)
        error = self.refused(DESIGN, driver_type='tweeter', rms_power_w=40, impedance_ohms=8, amp_gain_db=26)
        self.assertEqual(error.details['reason'], 'tweeter_hpf_required')

    def test_a_ported_box_has_subsonic_protection(self):
        for name in ('garage_pa_10', 'ported_sub_15'):
            with self.subTest(preset=name):
                floor = 0.75 * la.DRIVER_PRESETS[name]['ported_tuning_hz']
                entry, = self.call(DESIGN, driver_preset=name, **AMP)['plan']['filters']
                self.assertEqual((entry['name'], entry['required'], entry['enabled']), ('subsonic_hpf', True, True))
                self.assertGreaterEqual(entry['freq_hz'], floor)
                error = self.refused(DESIGN, driver_preset=name, **AMP, subsonic_hpf_hz=floor - 1)
                self.assertEqual(error.details['reason'], 'hpf_too_low')

    def test_refusals_of_the_engine(self):
        for reason, options in (('missing_parameter', {}), ('missing_parameter', {'driver_preset': 'garage_pa_10'}),
                                ('missing_parameter', {'driver_type': 'woofer', **AMP}),
                                (None, {**TWEETER, 'enclosure': 'ported'}),
                                (None, {**WOOFER, 'enclosure': 'sealed', 'ported_tuning_hz': 40})):
            with self.subTest(options=options):
                self.assertEqual(self.refused(DESIGN, **options).details.get('reason'), reason)


class Simulate(Case):
    def test_same_result_as_the_engine(self):
        for level in ({'digital_drive_dbfs': -6}, {'digital_drive_dbfs': 0, 'test_frequencies_hz': [30, 100.5]},
                      {'target_spl_db': 105, 'distance_m': 3}):
            with self.subTest(level=level):
                expected = la.simulate_protection_margin(plan_of(), **level)
                for source in (WOOFER, {'plan': plan_of()}, {'plan': self.call(DESIGN, **WOOFER)},
                               {'plan': {'ok': True, 'applied': False, 'plan': plan_of()}},
                               {'plan': json.loads(json.dumps(plan_of()))}):
                    self.assertEqual(self.call(SIMULATE, **source, **level)['simulation'], expected)

    def test_a_low_level_is_safe(self):
        result = self.call(SIMULATE, **WOOFER, digital_drive_dbfs=-20)
        self.assertIs(result['safe'], True)
        self.assertEqual(result['safety_checks'], dict.fromkeys(('thermal', 'peak', 'amplifier', 'excursion', 'plan_audit'),
                                                                True))
        self.assertEqual(result['simulation']['limiter']['gain_reduction_db'], 0)

    def failed(self, **args):
        result = self.call(SIMULATE, **args)
        self.assertIs(result['safe'], all(result['safety_checks'].values()))
        return result['simulation'], {name for name, passed in result['safety_checks'].items() if not passed}

    def test_a_high_drive_overheats_the_driver(self):
        raised = replaced(plan_of(), ('limiter', 'clip_limit'), -7.98)
        simulation, failed = self.failed(plan=raised, digital_drive_dbfs=0)
        self.assertAlmostEqual(simulation['limiter']['gain_reduction_db'], 7.98)
        self.assertGreater(simulation['thermal']['power_pct_of_rating'], 100)
        self.assertEqual(failed, {'thermal', 'plan_audit'})

    def test_a_designed_plan_survives_full_drive(self):
        for margin in (0, 2, 3.1):
            with self.subTest(margin=margin):
                self.assertEqual(self.failed(**WOOFER, safety_margin_db=margin, digital_drive_dbfs=0)[1], set())

    def test_every_limit_counts(self):
        off = replaced(plan_of(), ('limiter', 'enabled'), False)
        self.assertEqual(self.failed(plan=off, digital_drive_dbfs=0)[1], {'thermal', 'amplifier', 'plan_audit'})
        weak = replaced(replaced(plan_of(), ('parameters', 'amp_max_vrms'), 10), ('voltages', 'amp_max_vrms'), 10)
        self.assertIn('amplifier', self.failed(plan=weak, digital_drive_dbfs=0)[1])
        no_crest = {'driver_type': 'woofer', 'rms_power_w': 200, 'impedance_ohms': 8, 'amp_gain_db': 32,
                    'crest_factor_db': 0, 'safety_margin_db': 0}
        raised = replaced(plan_of(**no_crest), ('limiter', 'clip_limit'), 0)
        self.assertIn('peak', self.failed(plan=raised, digital_drive_dbfs=0)[1])
        for plan in (replaced(plan_of(), ('filters',), []), replaced(plan_of(**TWEETER), ('filters', 0, 'freq_hz'), 500)):
            self.assertEqual(self.failed(plan=plan, digital_drive_dbfs=-40)[1], {'excursion', 'plan_audit'})

    def test_a_plan_marked_applied_is_never_safe(self):
        self.assertEqual(self.failed(plan=plan_of() | {'applied': True}, digital_drive_dbfs=-40)[1], {'plan_audit'})

    def test_plan_or_driver_but_not_both(self):
        for extra in (WOOFER, {'safety_margin_db': 2}, {'driver_preset': 'garage_pa_10'}):
            self.assertIn('not both', self.refused(SIMULATE, plan=plan_of(), digital_drive_dbfs=-6, **extra).message)
        self.assertEqual(self.refused(SIMULATE, digital_drive_dbfs=-6).details['reason'], 'missing_parameter')

    def test_levels(self):
        for level in ({}, {'digital_drive_dbfs': -6, 'target_spl_db': 90, 'distance_m': 1}, {'target_spl_db': 90},
                      {'distance_m': 1}):
            with self.subTest(level=level):
                self.refused(SIMULATE, **WOOFER, **level)
        for name, values in {'digital_drive_dbfs': (0.1, -201), 'target_spl_db': (-1, 181), 'distance_m': (0, 1001)}.items():
            others = {} if name == 'digital_drive_dbfs' else {'target_spl_db': 90, 'distance_m': 1}
            for value in (*values, *NOT_NUMBERS):
                with self.subTest(name=name, value=repr(value)[:20]):
                    self.assertIn(name, self.refused(SIMULATE, **{**WOOFER, **others, name: value}).message)

    def test_frequencies(self):
        for values in ([], [100] * 257, [0.5], [40001], 100, '100', {}, None, *([100, bad] for bad in NOT_NUMBERS)):
            with self.subTest(values=repr(values)[:40]):
                error = self.refused(SIMULATE, **WOOFER, digital_drive_dbfs=-6, test_frequencies_hz=values)
                self.assertIn('test_frequencies_hz', error.message)
        result = self.call(SIMULATE, **WOOFER, digital_drive_dbfs=-6, test_frequencies_hz=[100] * 256)
        self.assertEqual(len(result['simulation']['excursion']['frequency_bands']), 256)

    def test_unreadable_plans(self):
        plan = plan_of()
        cases = [replaced(plan, path, bad) for bad in (True, NAN, INF, 10 ** 400, '8')
                 for path in (('parameters', 'rms_power_w'), ('parameters', 'amp_gain_db'), ('limiter', 'clip_limit'),
                              ('voltages', 'rms_limit_vrms'), ('filters', 0, 'freq_hz'))]
        cases += [replaced(plan, path, 1) for path in (
            ('gain_db',), ('parameters', 'rms_power'), ('limiter', 'makeup_db'), ('limiter', 'timing', 'hold_ms'),
            ('filters', 0, 'boost_db'), ('plan',))]
        cases += [replaced(plan, ('filters', 0, 'order'), True), replaced(plan, ('parameters', 'impedance_ohms'), 1),
                  replaced(plan, ('camilladsp_preview', 'filters', 'protect_limiter', 'parameters', 'clip_limit'), NAN),
                  replaced(plan, ('camilladsp_preview', 'extra'), nested(200)), {}, {'plan': plan, 'path': 'x'},
                  {key: value for key, value in plan.items() if key != 'limiter'}, self.call(DESIGN, list_presets=True)]
        for index, case in enumerate(cases):
            with self.subTest(index=index):
                error = self.refused(SIMULATE, plan=case, digital_drive_dbfs=-6)
                self.assertEqual(error.details['reason'], 'invalid_plan')


class Audit(Case):
    def test_same_result_as_the_engine(self):
        for plan in (plan_of(), plan_of(**TWEETER), {}):
            self.assertEqual(self.call(AUDIT, plan=plan)['audit'], la.audit_limiter_plan(plan))
        result = self.call(AUDIT, plan=plan_of(), digital_drive_dbfs=-6)
        self.assertEqual(result['audit'], la.audit_limiter_plan(plan_of(), -6))
        self.assertIs(result['safe'], True)

    def test_tampered_plans(self):
        plan, tweeter = plan_of(), plan_of(**TWEETER)
        preview = ('camilladsp_preview', 'filters')
        for check, bad in (
                ('not_applied', replaced(plan, ('applied',), True)),
                ('not_applied', replaced(plan, ('camilladsp_preview', 'applied'), True)),
                ('limiter', replaced(plan, ('limiter', 'enabled'), False)),
                ('limiter', replaced(plan, ('limiter', 'clip_limit'), 1)),
                ('limiter', replaced(plan, ('camilladsp_preview', 'pipeline', 0, 'names'), ['subsonic_hpf'])),
                ('driver_limit', replaced(plan, ('limiter', 'clip_limit'), -3)),
                ('driver_limit', replaced(plan, (*preview, 'protect_limiter', 'parameters', 'clip_limit'), -3)),
                ('tweeter_hpf', replaced(tweeter, ('filters', 0, 'freq_hz'), 799)),
                ('tweeter_hpf', replaced(tweeter, (*preview, 'tweeter_hpf', 'parameters', 'freq'), 500)),
                ('tweeter_hpf', replaced(tweeter, ('filters',), [])),
                ('subsonic_hpf', replaced(plan, ('filters',), [])),
                ('subsonic_hpf', replaced(plan, ('camilladsp_preview', 'pipeline', 0, 'names'), ['protect_limiter'])),
                ('zero_gain', replaced(plan, ('gain_db',), 3)), ('zero_gain', replaced(plan, ('limiter', 'boost'), 0.1)),
                ('zero_gain', replaced(plan, ('limiter', 'makeup_db'), True)),
                ('digital_drive', replaced(plan, ('digital_drive_dbfs',), 1)),
                ('parameters', replaced(plan, ('parameters', 'rms_power_w'), True)),
                ('structure', replaced(plan, ('driver_type',), 'horn')),
                *(('finite_numbers', replaced(plan, path, bad)) for bad in (NAN, INF, -INF, 10 ** 400) for path in (
                    ('limiter', 'clip_limit'), ('parameters', 'amp_gain_db'), ('extra',)))):
            for given in (bad, {'ok': True, 'applied': False, 'plan': bad}):
                with self.subTest(check=check, given=str(given)[:80]):
                    self.unsafe(given, check)

    def test_a_stated_margin_does_not_excuse_an_overload(self):
        plan = plan_of()
        for path in (('limiter', 'clip_limit'), ('camilladsp_preview', 'filters', 'protect_limiter', 'parameters',
                                                  'clip_limit')):
            plan = replaced(plan, path, -7.98)
        for margin in (0, None, 2, 3.5):
            with self.subTest(margin=margin):
                self.unsafe(replaced(plan, ('parameters', 'safety_margin_db'), margin), 'driver_limit')

    def test_unreadable_plans_are_results(self):
        for plan in ({}, {'plan': None}, {'applied': False}, {'plan': []}, {**plan_of(), 'filters': 5},
                     {**plan_of(), 'limiter': 'on'}, {**plan_of(), 'extra': nested(200)}, {'a': [0] * 100_001},
                     self.call(DESIGN, list_presets=True), {'safe': True, 'ok': True, 'violations': []}):
            with self.subTest(plan=str(plan)[:60]):
                self.unsafe(plan)

    def test_a_plan_that_is_no_object(self):
        for plan in (None, [], [plan_of()], 'plan', 5, True, NAN):
            self.assertIn('plan', self.refused(AUDIT, plan=plan).message)
        for drive in (0.1, -201, *NOT_NUMBERS):
            self.assertIn('digital_drive_dbfs', self.refused(AUDIT, plan=plan_of(), digital_drive_dbfs=drive).message)


class Tools(Case):
    def test_every_tool_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in NAMES:
                with self.subTest(name=name):
                    self.assertIs(listed[name]['enabled'], True)
                    self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                    self.assertIn(RESULTS[name], self.call(name, h, **VALID[name]))

    def test_invalid_driver_arguments(self):
        for name, values in OUT_OF_RANGE.items():
            for value in (*values, *NOT_NUMBERS):
                for tool, more in ((DESIGN, {}), (SIMULATE, {'digital_drive_dbfs': -6})):
                    with self.subTest(tool=tool, name=name, value=repr(value)[:20]):
                        self.assertIn(name, self.refused(tool, **{**WOOFER, **more, name: value}).message)
        for name in ('driver_preset', 'driver_type', 'enclosure', 'dac_preset'):
            for value in ('unknown', '', None, 5, True, [], {}):
                with self.subTest(name=name, value=value):
                    self.assertIn(name, self.refused(DESIGN, **{**WOOFER, name: value}).message)
        for value in (1, 'true', None):
            self.assertIn('list_presets', self.refused(DESIGN, list_presets=value).message)
        self.assertEqual(set(OUT_OF_RANGE) | {'driver_preset', 'driver_type', 'enclosure', 'dac_preset'}, OPTIONS)

    def test_missing_and_unknown_fields(self):
        self.refused(AUDIT)
        for name in NAMES:
            for field in ('apply', 'path', 'playback', 'driver', 'gain_db'):
                with self.subTest(name=name, field=field):
                    self.assertIn(field, self.refused(name, **VALID[name], **{field: True}).message)

    def test_a_wrong_engine_result_is_not_returned(self):
        plan = plan_of()
        good = {'design_limiter_plan': plan, 'audit_limiter_plan': la.audit_limiter_plan(plan),
                'simulate_protection_margin': la.simulate_protection_margin(plan, digital_drive_dbfs=-20)}
        for name, function in ((DESIGN, 'design_limiter_plan'), (SIMULATE, 'simulate_protection_margin'),
                               (AUDIT, 'audit_limiter_plan')):
            for value in (True, None, 0):
                with self.subTest(name=name, applied=value), \
                        mock.patch.object(la, function, return_value={**good[function], 'applied': value}):
                    self.assertIn('applied', self.refused(name, 'unsafe_parameter', **VALID[name]).details['broken_limits'])
        for path, new, broken in ((('camilladsp_preview', 'applied'), True, 'applied'),
                                  (('limiter', 'clip_limit'), -1, 'driver_limit'), (('filters',), [], 'subsonic_hpf')):
            with self.subTest(path=path), mock.patch.object(la, 'design_limiter_plan', return_value=replaced(plan, path, new)):
                self.assertIn(broken, self.refused(DESIGN, 'unsafe_parameter', **WOOFER).details['broken_limits'])

    def test_registration_and_schemas(self):
        listed, order = {item['name']: item for item in tools.registry()}, list(tools.TOOL_NAMES)
        self.assertEqual(len(order), 172)
        first = order.index('placement_audit') + 1
        self.assertEqual(tuple(order[first:first + 3]), NAMES)
        for name, fields in FIELDS.items():
            with self.subTest(name=name):
                schema = tools.BY_NAME[name].schema
                check_schema(schema)
                self.assertIs(tools.BY_NAME[name].access, tools.READ)
                self.assertEqual((listed[name]['access'], listed[name]['canonical']), ('read', None))
                self.assertNotIn(name, REGISTRY.names())  # the canonical server and the agent do not have them
                self.assertEqual(set(schema['properties']), fields)
                self.assertEqual(schema['required'], ['plan'] if name == AUDIT else [])
                self.assertIs(schema['additionalProperties'], False)
                if 'plan' in fields:  # open: the engine and the handler check it
                    self.assertEqual(set(schema['properties']['plan']), {'type', 'description'})
                    self.assertEqual(schema['properties']['plan']['type'], 'object')
                self.assertEqual(json.dumps(schema).count('"properties"'), 1)
                self.assertTrue(all(item.get('description') for item in schema['properties'].values()))
                self.assertIn(tools.PLAN_NOTE, tools.BY_NAME[name].description)

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            self.assertIn('speaker protection and limiter calibration', acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_module_opens_nothing(self):
        nodes = list(ast.walk(ast.parse(Path(limiter_ops.__file__).read_text(encoding='utf-8'))))
        found = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
        found |= {node.module or '' for node in nodes if isinstance(node, ast.ImportFrom)}
        self.assertEqual(found, {'contextlib', '', 'acoustics_ops', 'errors', 'loudness_ops'})
        self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})
        # The engine can read files, but only for its command line.
        used = {node.attr for node in nodes if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id == 'limiter_advisor'}
        self.assertEqual(used, {'DESIGN_OPTIONS', 'DRIVER_PRESETS', 'LimiterAdvisorError', 'design_limiter_plan',
                                'simulate_protection_margin', 'audit_limiter_plan'})


if __name__ == '__main__':
    unittest.main()
