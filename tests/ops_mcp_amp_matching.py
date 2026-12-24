"""Ops MCP amplifier matching and cable loss tools, through ``tools.call``.

Synthetic only: the fakes of tests/fixtures/ops_mcp/fakes.py stand in for CamillaDSP, Music Assistant and the dashboard.
Nothing here opens a sound device or a network socket. tests/amp_matching.py tests the engine. Run it with
PYTHONPATH=. python3 -B tests/ops_mcp_amp_matching.py.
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
from garage_audio import amp_matching as am
from garage_audio.capability_registry import REGISTRY
from garage_audio.ops_mcp import amp_matching_ops, discovery, tools
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import check_schema, validate

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

EVALUATE, CABLE, AUDIT = NAMES = ('amp_match_evaluate', 'amp_match_cable_loss', 'amp_match_audit')
FIELDS = {EVALUATE: set(inspect.signature(am.evaluate_amp_matching).parameters),
          CABLE: set(inspect.signature(am.calculate_cable_loss).parameters), AUDIT: {'plan'}}
REQUIRED = {EVALUATE: ['amplifier', 'speakers'], CABLE: ['awg', 'length'], AUDIT: ['plan']}
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (True, False, NAN, INF, -INF, '8', [8], {}, 10 ** 400)  # None is "not known" inside the open objects
AMP = {'min_rated_impedance_ohm': 2, 'rated_power_8ohm_w': 100, 'rated_power_4ohm_w': 180, 'damping_factor': 200}
AMP_4 = {**AMP, 'min_rated_impedance_ohm': 4}
SPEAKER = {'nominal_impedance_ohm': 8, 'rms_power_w': 80, 'sensitivity_db_1w1m': 88}
PAIR = [{**SPEAKER, 'count': 2}]
SYSTEM = {'amplifier': AMP, 'speakers': PAIR, 'wiring': 'parallel', 'cable': {'awg': 14, 'length': 10},
          'target_spl_db': 85}
OVERLOAD = {**SYSTEM, 'amplifier': AMP_4}
VALID = {EVALUATE: SYSTEM, CABLE: {'awg': 14, 'length': 5}, AUDIT: {'plan': SYSTEM}}
RESULTS = {EVALUATE: 'evaluation', CABLE: 'cable_loss', AUDIT: 'audit'}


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

    def evaluation(self, **args):
        """The evaluation of a call, whose ``safe`` follows the verdict."""
        result = self.call(EVALUATE, **{'amplifier': AMP, 'speakers': PAIR, **args})
        self.assertIs(result['safe'], result['evaluation']['verdict'] != 'fail')
        return result['evaluation']

    def cable(self, **args):
        result = self.call(CABLE, **args)
        self.assertIs(result['safe'], result['cable_loss']['verdict'] != 'fail')
        return result['cable_loss']['cable']

    def unsafe(self, plan):
        """The audit returns the plan as a structured failure."""
        result = self.call(AUDIT, plan=plan)
        report = result['audit']
        self.assertEqual((result['safe'], report['ok'], report['verdict']), (False, False, 'fail'))
        self.assertTrue(report['violations'] and report['recommendations'])
        self.assertEqual([check['name'] for check in report['checks']], list(am.CHECKS))
        self.assertIn('fail', {check['status'] for check in report['checks']})
        return report


class Evaluate(Case):
    def test_same_result_as_the_engine(self):
        second = {'name': 'side', 'nominal_impedance_ohm': 6, 'min_impedance_ohm': 5, 'max_impedance_ohm': 30,
                  'rms_power_w': 50, 'peak_power_w': 120, 'sensitivity_db_2v83_1m': 90}
        full = {'amplifier': {'name': 'main', 'min_rated_impedance_ohm': 2, 'rated_power_8ohm_w': 100,
                              'output_impedance_ohm': 0.05}, 'speakers': [SPEAKER, second] * 2, 'wiring': 'series_parallel',
                'cable': {'awg': 12, 'length': 30, 'length_unit': 'ft', 'conductor_material': 'cca', 'target_loss_db': 0.4,
                          'target_resistance_pct': 4}, 'distance_m': 3, 'target_spl_db': 90, 'crest_factor_db': 10,
                'room_gain_db': 2}
        for args in (SYSTEM, OVERLOAD, {**full, 'speakers_per_string': 2}, {'amplifier': AMP, 'speakers': [SPEAKER]},
                     {'amplifier': {**AMP, 'name': None}, 'speakers': [{**SPEAKER, 'peak_power_w': None}]}):
            with self.subTest(args=str(args)[:80]):
                self.assertEqual(self.evaluation(**args), am.evaluate_amp_matching(**args))

    def test_every_option_reaches_the_engine(self):
        options = {'wiring': 'series_parallel', 'speakers_per_string': 3, 'cable': {'awg': 12, 'length': 4}, 'distance_m': 5,
                   'target_spl_db': 70, 'crest_factor_db': 9, 'room_gain_db': 1}
        self.assertEqual(set(options), set(amp_matching_ops.EVALUATE_OPTIONS))
        self.assertEqual({*options, 'amplifier', 'speakers'}, FIELDS[EVALUATE])
        inputs = self.evaluation(speakers=[{**SPEAKER, 'count': 6}], **options)['inputs']
        self.assertEqual({name: inputs[name] for name in options}, options)

    def test_wiring(self):
        four = [{**SPEAKER, 'count': 4}]
        for wiring, size, ohm, strings in (('parallel', None, 2, 4), ('series', None, 32, 1), ('series_parallel', None, 8, 2),
                                           ('series_parallel', 2, 8, 2)):
            with self.subTest(wiring=wiring, size=size):
                more = {} if size is None else {'speakers_per_string': size}
                load = self.evaluation(speakers=four, wiring=wiring, **more)['load']
                self.assertEqual((load['wiring'], load['nominal_impedance_ohm'], load['parallel_strings']),
                                 (wiring, ohm, strings))
                self.assertAlmostEqual(load['min_impedance_ohm'], 0.8 * ohm)
        six = self.evaluation(speakers=[{**SPEAKER, 'count': 6}], wiring='series_parallel', speakers_per_string=3)['load']
        self.assertEqual((six['nominal_impedance_ohm'], six['parallel_strings']), (12, 2))
        self.assertEqual(self.evaluation()['load']['wiring'], 'parallel')
        for bad in ({'wiring': 'parallel', 'speakers_per_string': 2}, {'speakers_per_string': 2},
                    {'wiring': 'series_parallel', 'speakers_per_string': 3}, {'wiring': 'series_parallel'},
                    {'wiring': 'series_parallel', 'speakers_per_string': 1},
                    {'wiring': 'series_parallel', 'speakers_per_string': 33}):
            with self.subTest(bad=bad):
                error = self.refused(EVALUATE, amplifier=AMP, speakers=PAIR, **bad)
                self.assertIn('speakers_per_string', error.message)

    def test_an_overload_is_a_result(self):
        for count, severity in ((2, 'overload'), (4, 'short_circuit'), (8, 'short_circuit')):
            with self.subTest(count=count):
                speakers = [{**SPEAKER, 'count': count}]
                result = self.call(EVALUATE, amplifier=AMP_4, speakers=speakers)
                evaluation = result['evaluation']
                self.assertEqual((result['safe'], evaluation['ok'], evaluation['verdict']), (False, False, 'fail'))
                self.assertEqual((evaluation['load']['amp_overload'], evaluation['load']['overload_severity']),
                                 (True, severity))
                self.assertIn('below the 4 ohm minimum', evaluation['violations'][0])
                self.assertTrue(evaluation['recommendations'])
        self.assertEqual(self.evaluation(amplifier=AMP_4, wiring='series')['load']['overload_severity'], 'none')

    def test_other_verdicts(self):
        good = self.call(EVALUATE, **{**SYSTEM, 'cable': {'awg': 12, 'length': 5}})
        self.assertEqual((good['safe'], good['evaluation']['verdict']), (True, 'pass'))
        thin = self.call(EVALUATE, **{**SYSTEM, 'cable': {'awg': 16, 'length': 10}})
        self.assertEqual((thin['safe'], thin['evaluation']['verdict']), (True, 'warn'))
        self.assertEqual(thin['evaluation']['cable']['recommended_awg'], 14)
        self.assertEqual(self.evaluation(speakers=[{**SPEAKER, 'rms_power_w': 5}])['verdict'], 'fail')   # too much power
        self.assertEqual(self.evaluation(target_spl_db=125)['verdict'], 'fail')                          # too loud
        self.assertEqual(self.evaluation(cable={'awg': 22, 'length': 100})['verdict'], 'fail')           # too thin
        self.assertIsNone(self.evaluation()['cable'])

    def test_unknown_inner_fields(self):
        for path, args in (
                ('amplifier.foo', {'amplifier': {**AMP, 'foo': 1}}), ('amplifier.applied', {'amplifier': {'applied': False}}),
                ('amplifier.rms_power_w', {'amplifier': {**AMP, 'rms_power_w': 5}}),
                ('speakers[0].bar', {'speakers': [{**SPEAKER, 'bar': None}]}),
                ('speakers[1].bar', {'speakers': [SPEAKER, {**SPEAKER, 'bar': True}]}),
                ('cable.gauge', {'cable': {'awg': 14, 'length': 5, 'gauge': 14}})):
            with self.subTest(path=path):
                error = self.refused(EVALUATE, **{**SYSTEM, **args})
                self.assertTrue(error.message.startswith(f'{path}: unknown field'), error.message)
                self.assertEqual(error.details['reason'], 'unknown_field')
        self.assertLess(len(self.refused(EVALUATE, **{**SYSTEM, 'amplifier': {'x' * 10_000: 1}}).message), 300)

    def test_wrong_types(self):
        for name, values in {'amplifier': (None, [], [AMP], 'amp', 5, True), 'cable': (None, [], 'cable', 14, False),
                             'speakers': (None, [], {}, SPEAKER, 'speaker', 5, True, [None], [5], ['a'], [[SPEAKER]], [True]),
                             'wiring': (None, '', 'both', 5, True, []), 'speakers_per_string': (None, 2.5, '2', True)}.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    self.assertIn(name, self.refused(EVALUATE, **{**SYSTEM, name: value}).message)

    def test_the_handler_checks_without_the_schema(self):
        for name, values in {'amplifier': (None, []), 'cable': (None, []), 'speakers': (None, [], (), {}, [None])}.items():
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaises(OpsError) as caught:
                    amp_matching_ops.evaluate(None, {**SYSTEM, name: value})
                self.assertEqual(caught.exception.code, 'invalid_argument')
                self.assertIn(name, caught.exception.message)

    def test_inner_numbers(self):
        objects = {'amplifier': (AMP, am.AMPLIFIER_FIELDS), 'speakers': (SPEAKER, am.SPEAKER_FIELDS),
                   'cable': (SYSTEM['cable'], am.CABLE_FIELDS)}
        for name, (good, fields) in objects.items():
            for field in fields:
                text = field in ('name', 'length_unit', 'conductor_material')
                bad = (True, False, 5, [], {}, '', NAN) if text else (*NOT_NUMBERS, -1, 0, 1e9)
                for value in bad:
                    with self.subTest(name=name, field=field, value=repr(value)[:20]):
                        broken = {**good, field: value}
                        error = self.refused(EVALUATE, **{**SYSTEM, name: [broken] if name == 'speakers' else broken})
                        self.assertIn(field, error.message)

    def test_missing_inner_fields(self):
        for name, good, fields in (('amplifier', AMP, ('min_rated_impedance_ohm',)), ('cable', SYSTEM['cable'], (
                'awg', 'length')), ('speakers', SPEAKER, SPEAKER)):
            for field in fields:
                with self.subTest(name=name, field=field):
                    broken = {key: value for key, value in good.items() if key != field}
                    error = self.refused(EVALUATE, **{**SYSTEM, name: [broken] if name == 'speakers' else broken})
                    self.assertIn(field, error.message)
        self.refused(EVALUATE, amplifier={'min_rated_impedance_ohm': 4}, speakers=PAIR)
        self.refused(EVALUATE, amplifier={**AMP, 'output_impedance_ohm': 0.1}, speakers=PAIR)
        self.refused(EVALUATE, amplifier=AMP, speakers=[{**SPEAKER, 'sensitivity_db_2v83_1m': 88}])
        self.refused(EVALUATE, amplifier=AMP, speakers=[SPEAKER] * 33)
        self.refused(EVALUATE, amplifier=AMP, speakers=[{**SPEAKER, 'count': 64}, SPEAKER])

    def test_room_numbers(self):
        for name, values in {'distance_m': (0, 1001), 'target_spl_db': (29, 141), 'crest_factor_db': (-1, 31),
                             'room_gain_db': (-0.1, 12.1)}.items():
            for value in (*values, None, *NOT_NUMBERS):
                with self.subTest(name=name, value=repr(value)[:20]):
                    self.assertIn(name, self.refused(EVALUATE, **{**SYSTEM, name: value}).message)


class CableLoss(Case):
    def test_same_result_as_the_engine(self):
        full = {'awg': 12, 'length': 40, 'length_unit': 'ft', 'conductor_material': 'cca', 'load_impedance_ohm': 6,
                'load_min_impedance_ohm': 4, 'load_max_impedance_ohm': 40, 'amp_damping_factor': 250,
                'damping_reference_ohm': 4, 'target_loss_db': 0.3, 'target_resistance_pct': 3}
        self.assertEqual({*full, 'amp_output_impedance_ohm'}, FIELDS[CABLE])
        self.assertEqual({'awg', 'length', *amp_matching_ops.CABLE_OPTIONS}, FIELDS[CABLE])
        for args in (VALID[CABLE], full, {'awg': 16, 'length': 2.5, 'amp_output_impedance_ohm': 0.02}):
            with self.subTest(args=args):
                self.assertEqual(self.call(CABLE, **args)['cable_loss'], am.calculate_cable_loss(**args))

    def test_the_numbers(self):
        cable = self.cable(awg=18, length=50, length_unit='ft', load_impedance_ohm=4)  # the example of docs/amp-matching.md
        for name, value in {'length_m': 15.24, 'resistance_ohm': 0.638451, 'power_loss_db': 1.28626,
                            'effective_damping_factor': 5.567532, 'max_length_m': 4.774054}.items():
            self.assertAlmostEqual(cable[name], value, places=6)
        self.assertEqual((cable['meets_target'], cable['recommended_awg']), (False, 12))
        ohm = cable['resistance_ohm']
        self.assertAlmostEqual(cable['power_loss_db'], 20 * math.log10(1 + ohm / 4), places=5)
        self.assertAlmostEqual(cable['effective_damping_factor'], 4 / (0.08 + ohm), places=5)

    def test_the_recommendations_hold(self):
        args = {'length': 15, 'load_impedance_ohm': 4}
        advised = self.cable(awg=20, **args)['recommended_awg']
        self.assertTrue(self.cable(awg=advised, **args)['meets_target'])
        self.assertFalse(self.cable(awg=advised + 1, **args)['meets_target'])
        longest = self.cable(awg=14, length=1)['max_length_m']
        self.assertTrue(self.cable(awg=14, length=longest * 0.999)['meets_target'])
        self.assertFalse(self.cable(awg=14, length=longest * 1.001)['meets_target'])
        self.assertIsNone(self.cable(awg=10, length=500)['recommended_awg'])

    def test_units_and_materials(self):
        self.assertEqual(self.cable(awg=14, length=100, length_unit='ft'), self.cable(awg=14, length=30.48))
        self.assertEqual(self.cable(awg=14, length=5), self.cable(awg=14, length=5, length_unit='m',
                                                                  conductor_material='copper'))
        copper, cca = (self.cable(awg=14, length=5, conductor_material=name) for name in ('copper', 'cca'))
        self.assertAlmostEqual(cca['resistance_ohm'] / copper['resistance_ohm'], 2.76 / 1.724, places=4)
        self.assertLess(cca['max_length_m'], copper['max_length_m'])
        self.assertGreater(cca['power_loss_db'], copper['power_loss_db'])

    def test_a_cable_that_is_too_thin_is_a_result(self):
        result = self.call(CABLE, awg=22, length=100, load_impedance_ohm=4)
        self.assertEqual((result['safe'], result['cable_loss']['ok'], result['cable_loss']['verdict']), (False, False, 'fail'))
        self.assertTrue(result['cable_loss']['violations'])
        warned = self.call(CABLE, awg=18, length=15.24, load_impedance_ohm=4)
        self.assertEqual((warned['safe'], warned['cable_loss']['verdict']), (True, 'warn'))

    def test_invalid_arguments(self):
        cases = {'awg': (9, 23, 14.5), 'length': (0, -1, 1000.1), 'load_impedance_ohm': (0, 1001),
                 'load_min_impedance_ohm': (0, 13), 'load_max_impedance_ohm': (7, 1001), 'amp_damping_factor': (0, 100_001),
                 'damping_reference_ohm': (0, 1001), 'amp_output_impedance_ohm': (0, 101), 'target_loss_db': (0, 3.1),
                 'target_resistance_pct': (0, 41)}
        self.assertEqual({*cases, 'length_unit', 'conductor_material'}, FIELDS[CABLE])
        for name, values in cases.items():
            more = {'amp_damping_factor': 100} if name == 'damping_reference_ohm' else {}
            for value in (*values, None, *NOT_NUMBERS):
                with self.subTest(name=name, value=repr(value)[:20]):
                    error = self.refused(CABLE, **{**VALID[CABLE], **more, name: value})
                    self.assertIn(name.removeprefix('load_'), error.message)
        for name in ('length_unit', 'conductor_material'):
            for value in ('', 'mm', None, 5, True, []):
                with self.subTest(name=name, value=value):
                    self.assertIn(name, self.refused(CABLE, **VALID[CABLE], **{name: value}).message)
        self.refused(CABLE, **VALID[CABLE], damping_reference_ohm=8)
        self.refused(CABLE, **VALID[CABLE], amp_damping_factor=100, amp_output_impedance_ohm=0.1)
        self.refused(CABLE, awg=14, length=3281, length_unit='ft')
        self.cable(awg=14, length=3280, length_unit='ft')


class Audit(Case):
    def test_same_result_as_the_engine(self):
        report = self.evaluation(**SYSTEM)
        for plan in (SYSTEM, report, json.loads(json.dumps(report)), OVERLOAD, {**SYSTEM, 'applied': False}, {}):
            with self.subTest(plan=str(plan)[:60]):
                self.assertEqual(self.call(AUDIT, plan=plan)['audit'], am.audit_amp_matching_plan(plan))

    def test_valid_plans(self):
        good = {**SYSTEM, 'cable': {'awg': 12, 'length': 5}}
        for plan in (good, self.evaluation(**good)):
            result = self.call(AUDIT, plan=plan)
            self.assertEqual((result['safe'], result['audit']['verdict'], result['audit']['violations']), (True, 'pass', []))
        result = self.call(AUDIT, plan={'amplifier': AMP, 'speakers': PAIR})
        self.assertEqual((result['safe'], result['audit']['verdict']), (True, 'warn'))

    def test_an_overload_fails_whatever_it_claims(self):
        report = self.evaluation(**OVERLOAD)
        for plan in (OVERLOAD, report, {**report, 'ok': True, 'verdict': 'pass', 'violations': [], 'checks': []}):
            self.assertIn('below the 4 ohm minimum', self.unsafe(plan)['violations'][0])

    def test_a_minimum_above_the_nominal_impedance_hides_no_overload(self):
        plan = {**SYSTEM, 'amplifier': AMP_4, 'speakers': [{**SPEAKER, 'min_impedance_ohm': 12, 'count': 3}]}
        self.assertIn('min_impedance_ohm: must not be above the nominal', self.unsafe(plan)['violations'][0])

    def test_too_much_power_below_the_lowest_rating(self):
        plan = {**SYSTEM, 'amplifier': {'min_rated_impedance_ohm': 4, 'rated_power_8ohm_w': 100}, 'cable': None,
                'speakers': [{**SPEAKER, 'nominal_impedance_ohm': 4, 'min_impedance_ohm': 4, 'rms_power_w': 40}]}
        self.assertIn('can get 200.0 W, 5.0 times', self.unsafe(plan)['violations'][0])

    def test_tampered_results(self):
        report = self.evaluation(**SYSTEM)
        for path, bad in ((('applied',), True), (('applied',), None), (('applied',), 0), (('schema_version',), 2),
                          (('load', 'min_impedance_ohm'), 8), (('load', 'overload_severity'), 'overload'),
                          (('power', 'speaker_power_w'), 1), (('spl', 'headroom_db'), 50), (('cable', 'awg'), 10),
                          (('cable',), None), (('inputs', 'amplifier', 'min_rated_impedance_ohm'), 4), (('inputs',), None),
                          (('inputs', 'speakers', 0, 'count'), 3), (('extra',), 1), (('load', 'min_impedance_ohm'), NAN)):
            with self.subTest(path=path, bad=bad):
                self.unsafe(replaced(report, path, bad))

    def test_unreadable_plans_are_results(self):
        cases = [{}, {'plan': None}, {'plan': SYSTEM}, {'inputs': []}, {'inputs': {}}, {'amplifier': AMP}, {'a': [0] * 100_001},
                 {**SYSTEM, 'gain_db': 3}, {**SYSTEM, 'amplifier': []}, {**SYSTEM, 'speakers': {}}, {**SYSTEM, 'speakers': []},
                 {**SYSTEM, 'speakers': [[]]}, {**SYSTEM, 'wiring': ['parallel']}, {**SYSTEM, 'cable': 'thick'},
                 nested(5000), {**SYSTEM, 'amplifier': nested(5000)}, {**SYSTEM, 'cable': {'awg': nested(5000), 'length': 1}},
                 {**self.evaluation(**SYSTEM), 'load': nested(5000)}, self.call(EVALUATE, **SYSTEM)]
        cases += [replaced(SYSTEM, path, bad) for bad in NOT_NUMBERS for path in (
            ('amplifier', 'min_rated_impedance_ohm'), ('speakers', 0, 'rms_power_w'), ('cable', 'awg'), ('target_spl_db',))]
        for index, plan in enumerate(cases):
            with self.subTest(index=index):
                self.unsafe(plan)

    def test_an_engine_that_raises_is_a_failure(self):
        for error in (RuntimeError('private text'), RecursionError(), am.AmpMatchingError('x')):
            with self.subTest(error=error), mock.patch.object(am, 'audit_amp_matching_plan', side_effect=error):
                report = self.unsafe(SYSTEM)
                self.assertNotIn('private text', json.dumps(report))
                self.assertEqual(set(report), set(am._report(am._Findings())))
                self.assertEqual([check['status'] for check in report['checks']], ['fail', *['skipped'] * 4])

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
                    result = self.call(name, h, **VALID[name])
                    self.assertEqual(set(result), {'ok', 'safe', RESULTS[name], 'applied', 'playback_started',
                                                   'live_sound_changed'})

    def test_missing_and_unknown_fields(self):
        for name in NAMES:
            for field in REQUIRED[name]:
                with self.subTest(name=name, missing=field):
                    args = {key: value for key, value in VALID[name].items() if key != field}
                    self.assertIn(field, self.refused(name, **args).message)
            for field in ('apply', 'applied', 'path', 'playback', 'gain_db'):
                with self.subTest(name=name, field=field):
                    self.assertIn(field, self.refused(name, **VALID[name], **{field: True}).message)

    def test_the_codes_of_the_engine(self):
        for code, details in (('invalid_argument', {}), ('other', {'reason': 'other'})):
            for name, function in ((EVALUATE, 'evaluate_amp_matching'), (CABLE, 'calculate_cable_loss')):
                with self.subTest(name=name, code=code), \
                        mock.patch.object(am, function, side_effect=am.AmpMatchingError('no', code)):
                    error = self.refused(name, **VALID[name])
                    self.assertEqual((error.message, error.details), ('no', details))

    def test_a_wrong_engine_result_is_not_returned(self):
        good = {EVALUATE: ('evaluate_amp_matching', am.evaluate_amp_matching(**SYSTEM)),
                CABLE: ('calculate_cable_loss', am.calculate_cable_loss(**VALID[CABLE])),
                AUDIT: ('audit_amp_matching_plan', am.audit_amp_matching_plan(SYSTEM))}
        for name, (function, result) in good.items():
            missing = {key: value for key, value in result.items() if key != 'applied'}
            for bad in (*({**result, 'applied': value} for value in (True, None, 0)), missing,
                        {**result, 'checks': [{'applied': True}]}):
                with self.subTest(name=name, applied=bad.get('applied')), mock.patch.object(am, function, return_value=bad):
                    self.assertEqual(self.refused(name, 'unsafe_parameter', **VALID[name]).details['broken_limits'],
                                     ['applied'])

    def test_registration_and_schemas(self):
        listed, order = {item['name']: item for item in tools.registry()}, list(tools.TOOL_NAMES)
        self.assertEqual(len(tools.TOOLS), 197)
        first = order.index('limiter_audit') + 1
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
                self.assertEqual(set(schema['properties']), fields)
                self.assertEqual(schema['required'], REQUIRED[name])
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(json.dumps(schema).count('"properties"'), 1)  # the handler and the engine check the rest
                self.assertTrue(all(item.get('description') for item in schema['properties'].values()))
                self.assertTrue(tools.BY_NAME[name].description.endswith(tools.PLAN_NOTE))
        for name, field, kind in ((EVALUATE, 'amplifier', 'object'), (EVALUATE, 'cable', 'object'),
                                  (AUDIT, 'plan', 'object'), (EVALUATE, 'speakers', 'array')):
            item = dict(tools.BY_NAME[name].schema['properties'][field])
            item.pop('description')
            self.assertEqual(item, {'type': kind, **({'items': {'type': 'object'}} if kind == 'array' else {})})

    def test_the_descriptions_name_every_inner_field(self):
        properties = tools.BY_NAME[EVALUATE].schema['properties']
        for name, fields in (('amplifier', am.AMPLIFIER_FIELDS), ('speakers', am.SPEAKER_FIELDS), ('cable', am.CABLE_FIELDS)):
            for field in fields:
                self.assertRegex(properties[name]['description'], rf'\b{field}\b')
        for name, field, allowed in ((EVALUATE, 'wiring', am.WIRING_MODES), (CABLE, 'length_unit', am.LENGTH_UNITS),
                                     (CABLE, 'conductor_material', am.CONDUCTOR_MATERIALS)):
            self.assertEqual(tools.BY_NAME[name].schema['properties'][field]['enum'], list(allowed))

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            self.assertIn('amplifier matching and cable loss', acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_module_opens_nothing(self):
        nodes = list(ast.walk(ast.parse(Path(amp_matching_ops.__file__).read_text(encoding='utf-8'))))
        found = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
        found |= {node.module or '' for node in nodes if isinstance(node, ast.ImportFrom)}
        self.assertEqual(found, {'contextlib', '', 'acoustics_ops', 'errors', 'loudness_ops'})
        relative = {alias.name for node in nodes if isinstance(node, ast.ImportFrom) and not node.module
                    for alias in node.names}
        self.assertEqual(relative, {'amp_matching'})
        self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})


if __name__ == '__main__':
    unittest.main()
