"""The multi-subwoofer, loudness and zone sync operations of the agent harness, called as the application calls them.

Standard library only, on a temporary directory. No device, sound or network. Every value is synthetic.
"""
import copy
import json
import math
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import loudness_planner, multisub_optimizer, zone_sync
from garage_audio.agent_harness import MAX_DOORWAYS, OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

REQUIRED = {'multisub.optimize': [], 'multisub.simulate': [], 'multisub.audit': ['plan'],
            'loudness.contour': ['listening_spl_db'], 'loudness.budget': [], 'loudness.plan': [],
            'sync.plan': ['zones'], 'sync.calibrate': ['reference_zone', 'measurements'], 'sync.audit': ['plan']}
# The result keys that API_CONTRACT.md documents.
RESULTS = {
    'multisub.optimize': 'applied,sample_rate_hz,source,subwoofers,shared_peq,subsonic_filters,before,after,'
                         'improvement,camilladsp,notes,safety_rule,safety',
    'multisub.simulate': 'applied,aligned,seat_std_db,flatness_std_db,spread_db,seat_spread_db,headroom_delta_db,'
                         'summation_loss_db,sub_names,freqs_hz,mean_db,seats,notes',
    'multisub.audit': 'applied,status,safe,violations,warnings,checked_subwoofers,checked_peq_bands',
    'loudness.contour': 'applied,listening_spl_db,reference_spl_db,strength,max_cut_db,sample_rate_hz,frequencies_hz,'
                        'curve_db,max_gain_db,min_gain_db,level_change_1khz_db,filters,predicted_db,fit_rms_db,'
                        'camilladsp_preview,notes',
    'loudness.budget': 'applied,inputs,distance_loss_db,speaker_summing_db,spl_1w_at_seat_db,'
                       'continuous_power_limit_watts,max_continuous_spl_db,max_peak_spl_db,reachable_peak_spl_db,'
                       'target_peak_spl_db,required_avg_watts,required_peak_watts,headroom_margin_db,'
                       'thermal_margin_db,clipping_risk,thermal_overload_risk,required_attenuation_db,'
                       'limiter_threshold_dbfs,safe_volume_trim_dbfs,guidance',
    'loudness.plan': 'applied,preset,description,loudness,budget,headroom_with_loudness_db,notes,safety_rule,safety',
    'sync.plan': 'applied,mode,sample_rate_hz,zone_count,anchor_zone_id,min_compensation_delay_ms,'
                 'max_compensation_delay_ms,max_residual_error_ms,max_gain_db,anchor_latency_ms,'
                 'group_latency_limit_ms,excessive_group_latency,zones,bleed_assessments,warnings,notes,safety_rule,'
                 'safety',
    'sync.calibrate': 'applied,reference_zone,unit,sample_rate_hz,zone_count,anchor_zone_id,'
                      'min_compensation_delay_ms,max_compensation_delay_ms,max_residual_error_ms,max_gain_db,zones,'
                      'warnings,notes,safety_rule,safety',
    'sync.audit': 'status,passed,errors,warnings,checks,applied',
}
NOT_NUMBERS = (True, '1', None, [], math.nan, math.inf, -math.inf)
FREQS = [20, 25, 31.5, 40, 50, 63, 80, 100, 120]
ROOM = {'dimensions_m': [5, 4, 2.5], 'subs_m': [[.3, .3, .3], [.3, 3.7, .3]], 'seats_m': [[3, 1.5, 1], [3, 2.5, 1]]}
PEQ = {'type': 'Peaking', 'freq_hz': 50, 'gain_db': -6, 'q': 2}
HIGHPASS = {'type': 'ButterworthHighpass', 'freq_hz': 21, 'order': 4}
ZONES = [{'zone_id': 'garage', 'snapcast_buffer_ms': 400}, {'zone_id': 'patio', 'snapcast_buffer_ms': 100}]
TRIALS = {'kitchen': [10, 10, 10], 'patio': [-5, -5, -5]}


def curve(delay_ms=0, level_db=0):
    """A flat curve that arrives this much later."""
    return {'mag_db': [level_db] * len(FREQS), 'phase_deg': [-.36 * freq * delay_ms for freq in FREQS]}


def responses(*subs):
    """One list of curves per sub, by default two equal subs at one seat."""
    return {'freqs_hz': FREQS, 'responses': [list(sub) for sub in subs or ([curve()], [curve()])]}


def sub(**changes):
    return {'delay_ms': 0, 'polarity': 'normal', 'trim_db': 0, 'enclosure': 'sealed', **changes}


ARGUMENTS = {'multisub.optimize': {'responses': responses()}, 'multisub.simulate': {'responses': responses()},
             'multisub.audit': {'plan': {'subwoofers': [sub(), sub()]}}, 'loudness.contour': {'listening_spl_db': 60},
             'loudness.budget': {}, 'loudness.plan': {}, 'sync.plan': {'zones': ZONES},
             'sync.calibrate': {'reference_zone': 'garage', 'measurements': TRIALS}, 'sync.audit': {'plan': {}}}


def without(data, key):
    return {name: value for name, value in data.items() if name != key}


def broken(function, change):
    """The function with a bug: its result is changed before anybody sees it."""
    def call(*args, **options):
        result = copy.deepcopy(function(*args, **options))
        change(result)
        return result
    return call


class Case(unittest.TestCase):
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
        result = self.store.execute(operation, args, None)
        self.assertEqual(args, before)
        self.assertEqual(self.files(), self.stored)
        self.assertIs(result['applied'], False)
        self.assertEqual(set(result), set(RESULTS[operation].split(',')))
        json.dumps(result, allow_nan=False)
        return result

    def failure(self, code, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]):
            with self.assertRaises(AgentFailure) as caught:
                self.store.execute(operation, args, None)
            self.assertEqual(caught.exception.code, code, caught.exception.message)
            self.assertTrue(caught.exception.message)
            self.assertEqual(self.files(), self.stored)

    def invalid(self, operation, **args):
        """Refused by the schema, before any domain code runs."""
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def outside(self, operation, field, low, high, **args):
        """Both ends of the range are accepted by the schema; what is beyond them or no number is not."""
        for value in (low - 1e-6, high + 1e-6, 10 ** 400, *NOT_NUMBERS):
            self.invalid(operation, **args, **{field: value})
        for value in (low, high):
            with self.subTest(operation=operation, field=field, value=value):
                self.run_op(operation, **args, **{field: value})


class Surface(Case):
    def test_exactly_the_documented_operations(self):
        self.assertEqual({name for name in SCHEMAS if name.split('.')[0] in ('multisub', 'loudness', 'sync')},
                         set(REQUIRED))
        contract = (Path(__file__).resolve().parents[1] / 'API_CONTRACT.md').read_text()
        for name, required in REQUIRED.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(sorted(schema.get('required', [])), sorted(required))
                self.assertEqual(set(schema['properties']), {field for part in SCHEMAS[name] for field in part})
                rows = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                self.assertEqual(len(rows), 1)
                self.assertIn('`{' + RESULTS[name] + '}`', rows[0])

    def test_every_operation_is_dispatched_and_deterministic(self):
        for name, args in ARGUMENTS.items():
            with self.subTest(name):
                self.assertEqual(self.run_op(name, **args), self.run_op(name, **args))
                self.invalid(name, **args, unknown=1)
                self.invalid(name, **args, applied=True)
                for field in REQUIRED[name]:
                    self.invalid(name, **without(args, field))

    def test_other_operations_keep_their_argument_types(self):
        self.assertEqual(OPERATION_SCHEMAS['bundle.import']['properties']['mode']['enum'], ['merge', 'replace'])
        self.assertEqual(OPERATION_SCHEMAS['sync.plan']['properties']['mode']['enum'], list(zone_sync.SYNC_MODES))


class Multisub(Case):
    def assert_safe(self, plan):
        self.assertIs(plan['safety']['safe'], True)
        self.assertEqual(plan['safety']['violations'], [])
        for entry in plan['subwoofers']:
            self.assertTrue(0 <= entry['delay_ms'] <= 25)
            self.assertIn(entry['polarity'], ('normal', 'inverted'))
            self.assertTrue(-12 <= entry['trim_db'] <= 0)
        for band in [*plan['shared_peq'], *(band for entry in plan['subwoofers'] for band in entry['peq'])]:
            self.assertTrue(-12 <= band['gain_db'] <= 0)
        report = self.run_op('multisub.audit', plan=plan)
        self.assertEqual((report['status'], report['safe'], report['violations']), ('pass', True, []))

    def audit_fails(self, reason, plan, **args):
        with self.subTest(reason):
            report = self.run_op('multisub.audit', plan=plan, **args)
            self.assertEqual((report['status'], report['safe']), ('fail', False))
            self.assertIn(reason, ' '.join(report['violations']))

    def test_optimize_aligns_measured_subs(self):
        plan = self.run_op('multisub.optimize', responses=responses([curve()], [curve(5)]))
        self.assert_safe(plan)
        self.assertEqual(plan['source']['kind'], 'measurement')
        # The sub that is heard first is delayed, never the late one advanced.
        self.assertEqual([entry['delay_ms'] for entry in plan['subwoofers']], [5, 0])
        self.assertEqual([entry['trim_db'] for entry in plan['subwoofers']], [0, 0])
        self.assertEqual(len({entry['polarity'] for entry in plan['subwoofers']}), 1)
        self.assertLess(plan['after']['flatness_std_db'], plan['before']['flatness_std_db'])
        reversed_sub = {'mag_db': [0] * len(FREQS), 'phase_deg': [180] * len(FREQS)}
        plan = self.run_op('multisub.optimize', responses=responses([curve()], [reversed_sub]))
        self.assert_safe(plan)
        self.assertEqual({entry['polarity'] for entry in plan['subwoofers']}, {'normal', 'inverted'})

    def test_optimize_a_room(self):
        plan = self.run_op('multisub.optimize', **ROOM, rt60_s=0.4, max_peq=2, sample_rate_hz=96000)
        self.assert_safe(plan)
        self.assertEqual((plan['sample_rate_hz'], plan['source']['kind']), (96000, 'synthetic'))
        self.assertEqual(plan['source']['room']['rt60_s'], 0.4)
        self.assertLessEqual(len(plan['shared_peq']), 2)
        self.assertLessEqual(plan['after']['seat_std_db'], plan['before']['seat_std_db'])
        result = self.run_op('multisub.simulate', **ROOM, rt60_s=0.4, alignment=plan)
        self.assertEqual({name: result[name] for name in plan['after']}, plan['after'])

    def test_a_ported_sub_always_gets_its_high_pass(self):
        for tuning, ported in ((30, (True, True)), ([30, None], (True, False)), ({'sub_2': 30}, (False, True))):
            with self.subTest(tuning=tuning):
                plan = self.run_op('multisub.optimize', responses=responses(), ported_tuning_hz=tuning)
                self.assert_safe(plan)
                self.assertEqual([entry['subsonic_hpf'] for entry in plan['subwoofers']],
                                 [HIGHPASS if one else None for one in ported])
                self.assertEqual(len(plan['subsonic_filters']), sum(ported))
        low = self.run_op('multisub.optimize', responses=responses(), ported_tuning_hz=10)
        self.assertEqual(low['subwoofers'][0]['subsonic_hpf']['freq_hz'], 15)  # the floor
        for tuning in ([30] * 3, {'other': 30}, {'sub_1': 5}, {'sub_1': True}):
            self.failure('invalid_request', 'multisub.optimize', responses=responses(), ported_tuning_hz=tuning)

    def test_simulate(self):
        def levels(*subs, **args):
            alignment = {'alignment': list(subs)} if subs else {}
            return self.run_op('multisub.simulate', responses=responses(), **alignment, **args)
        plain = levels()
        self.assertEqual((plain['aligned'], plain['sub_names'], plain['freqs_hz']), (False, ['sub_1', 'sub_2'], FREQS))
        for level in plain['mean_db']:
            self.assertAlmostEqual(level, 20 * math.log10(2), 2)
        self.assertEqual((plain['seat_std_db'], plain['flatness_std_db'], plain['headroom_delta_db']), (0, 0, 0))
        trimmed = levels({'trim_db': -6}, {'trim_db': -6})
        self.assertIs(trimmed['aligned'], True)
        self.assertAlmostEqual(trimmed['headroom_delta_db'], -6, 2)
        self.assertLess(max(levels({}, {'polarity': 'inverted'})['mean_db']), -100)  # they cancel
        delayed = dict(zip(FREQS, levels({}, {'delay_ms': 10})['mean_db']))
        self.assertLess(delayed[50], -100)  # half a period
        self.assertAlmostEqual(delayed[100], 20 * math.log10(2), 2)  # a whole one
        shared = levels(shared_peq=[PEQ])
        self.assertIs(shared['aligned'], True)
        self.assertAlmostEqual(dict(zip(FREQS, shared['mean_db']))[50], 20 * math.log10(2) - 6, 2)

    def test_simulate_refuses_an_unsafe_alignment(self):
        unsafe = ({'delay_ms': -0.01}, {'delay_ms': 25.01}, {'trim_db': 0.01}, {'trim_db': -12.01}, {'polarity': 1},
                  {'polarity': -1}, {'polarity': 'reversed'}, {'delay_ms': True}, {'delay_ms': '1'},
                  {'delay_ms': math.nan}, {'trim_db': -math.inf}, {'enclosure': 'ported'}, {'port_tuning_hz': 30},
                  {'port_tuning_hz': 30, 'subsonic_hpf': {**HIGHPASS, 'freq_hz': 15}},
                  {'peq': [{**PEQ, 'gain_db': 0.1}]}, {'unknown': 1})
        for change in unsafe:
            self.failure('safety_violation', 'multisub.simulate', responses=responses(), alignment=[{}, change])
            self.failure('safety_violation', 'multisub.simulate', responses=responses(),
                         alignment={'subwoofers': [{}, change]})
        for change in ({'gain_db': 3}, {'gain_db': math.nan}, {'gain_db': True}, {'type': 'Highshelf'}, {'q': 0},
                       {'freq_hz': 5}):
            self.failure('safety_violation', 'multisub.simulate', responses=responses(),
                         shared_peq=[{**PEQ, **change}])
        for change in ({'delay_ms': 0}, {'delay_ms': 25}, {'trim_db': -12}, {'peq': [{**PEQ, 'gain_db': 0}]},
                       {'port_tuning_hz': 30, 'subsonic_hpf': HIGHPASS}):
            with self.subTest(allowed=change):
                self.run_op('multisub.simulate', responses=responses(), alignment=[{}, change])

    def test_simulate_needs_an_alignment_that_fits(self):
        plan = self.run_op('multisub.optimize', responses=responses())
        for args in ({'alignment': [{}, {}, {}]}, {'alignment': plan, 'shared_peq': []},
                     {'alignment': plan, 'sample_rate_hz': 44100},
                     {'alignment': [{'name': 'left'}, {'name': 'right'}]}):
            self.failure('invalid_request', 'multisub.simulate', responses=responses(), **args)
        for args in ({'alignment': [{}]}, {'alignment': [{}] * 5}, {'alignment': [1, 2]}, {'alignment': 'plan'},
                     {'alignment': None}, {'shared_peq': [PEQ] * 7}, {'shared_peq': PEQ}, {'shared_peq': [1]}):
            self.invalid('multisub.simulate', responses=responses(), **args)

    def test_refused_systems(self):
        good, seat = responses(), [curve()]
        bad = [without(good, 'freqs_hz'), {}, {**good, 'freqs_hz': FREQS[::-1]},
               {**good, 'freqs_hz': [True, *FREQS[1:]]}, {**good, 'freqs_hz': [*FREQS[:-1], math.inf]},
               {**good, 'freqs_hz': [freq * 100 for freq in FREQS]}, {**good, 'extra': 1},
               {**good, 'sub_names': ['same', 'same']}, responses(seat), responses(*[seat] * 5),
               responses(seat, [curve()] * 2), responses([curve()] * 7, [curve()] * 7),
               responses(seat, [without(curve(), 'phase_deg')]), responses(seat, [curve(level_db=-math.inf)]),
               *(responses(seat, [{**curve(), 'mag_db': [value] * len(FREQS)}]) for value in (True, '0', math.nan))]
        for operation in ('multisub.optimize', 'multisub.simulate'):
            for args in ({}, {'rt60_s': 0.5}, without(ROOM, 'subs_m'), without(ROOM, 'seats_m'),
                         {'responses': good, 'preset': 'garage_dual_corners'}, {'responses': good, **ROOM},
                         {'responses': good, 'rt60_s': 0.5}, {'preset': 'garage_dual_corners', **ROOM},
                         {**ROOM, 'dimensions_m': [1, 4, 2.5]}, {**ROOM, 'dimensions_m': [5, 4, 9]},
                         {**ROOM, 'seats_m': [[5.1, 1, 1]]}, *({'responses': item} for item in bad)):
                self.failure('invalid_request', operation, **args)
            for change in ({'dimensions_m': [5, 4]}, {'dimensions_m': [5, 4, True]}, {'dimensions_m': [5, 4, math.nan]},
                           {'dimensions_m': [5, 4, 21]}, {'subs_m': ROOM['subs_m'][:1]}, {'seats_m': []},
                           {'subs_m': [[.3, .3, .3]] * 5}, {'seats_m': [[3, 1, 1]] * 7},
                           {'seats_m': [[-1, 1, 1]]}, {'seats_m': [['3', 1, 1]]}):
                self.invalid(operation, **{**ROOM, **change})
            for value in (0.04, 10.1, *NOT_NUMBERS):
                self.invalid(operation, **ROOM, rt60_s=value)
            for value in (7999, 384001, 48000.5, *NOT_NUMBERS):
                self.invalid(operation, responses=good, sample_rate_hz=value)
            for args in ({'preset': 'cathedral'}, {'preset': 1}, {'responses': []}, {'responses': None}):
                self.invalid(operation, **args)

    def test_refused_optimizer_settings(self):
        for value in (-1, 7, 1.5, *NOT_NUMBERS):
            self.invalid('multisub.optimize', responses=responses(), max_peq=value)
        for value in (9.9, 80.1, True, '30', math.nan, math.inf, [30], [30, 90], [30, True], [30] * 5):
            self.invalid('multisub.optimize', responses=responses(), ported_tuning_hz=value)
        self.invalid('multisub.optimize', responses=responses(), alignment=[{}, {}])

    def test_presets(self):
        for preset in multisub_optimizer.ROOM_PRESETS:
            with self.subTest(preset):
                result = self.run_op('multisub.simulate', preset=preset)
                self.assertIs(result['aligned'], False)
                self.assertTrue(all(len(seat['level_db']) == len(result['freqs_hz']) for seat in result['seats']))
        self.assertNotEqual(self.run_op('multisub.simulate', preset='garage_dual_corners')['mean_db'],
                            self.run_op('multisub.simulate', preset='garage_dual_corners',
                                        dimensions_m=[5, 4, 2.5])['mean_db'])

    def test_audit_reports_an_unsafe_plan(self):
        report = self.run_op('multisub.audit', plan={'subwoofers': [sub(), sub(peq=[PEQ])], 'shared_peq': [PEQ]})
        self.assertEqual((report['status'], report['checked_subwoofers'], report['checked_peq_bands']), ('pass', 2, 2))
        for field, values in (('delay_ms', (-0.01, 25.01)), ('trim_db', (0.01, -12.01)),
                              ('polarity', (1, -1, 0, 'reversed', None))):
            for value in (*values, *(NOT_NUMBERS if field != 'polarity' else ())):
                self.audit_fails(f'subwoofers[1].{field}', {'subwoofers': [sub(), sub(**{field: value})]})
        for gain in (0.1, 6, -12.1, *NOT_NUMBERS):
            band = {**PEQ, 'gain_db': gain}
            self.audit_fails('shared_peq[0].gain_db', {'subwoofers': [sub(), sub()], 'shared_peq': [band]})
            self.audit_fails('subwoofers[1].peq[0].gain_db', {'subwoofers': [sub(), sub(peq=[band])]})
        self.audit_fails('at most 6 bands', {'subwoofers': [sub(), sub()], 'shared_peq': [PEQ] * 7})
        self.audit_fails('applied', {'subwoofers': [sub(), sub()], 'applied': True})
        for plan in ({}, {'subwoofers': []}, {'subwoofers': [sub()]}, {'subwoofers': [sub()] * 5},
                     {'subwoofers': [1, 2]}, {'subwoofers': 'x'}):
            self.audit_fails('', plan)

    def test_audit_needs_the_high_pass_of_a_ported_sub(self):
        ported = sub(enclosure='ported', port_tuning_hz=30)
        safe = {**ported, 'subsonic_hpf': HIGHPASS}
        self.assertEqual(self.run_op('multisub.audit', plan={'subwoofers': [safe, safe]})['violations'], [])
        self.audit_fails('without its subsonic high-pass', {'subwoofers': [safe, ported]})
        self.audit_fails('too low', {'subwoofers': [safe, {**safe, 'subsonic_hpf': {**HIGHPASS, 'freq_hz': 15}}]})
        self.audit_fails('order 2 or 4', {'subwoofers': [safe, {**safe, 'subsonic_hpf': {**HIGHPASS, 'order': 1}}]})
        # What the caller knows about the subs counts, whatever the plan says.
        plan = {'subwoofers': [sub(), sub()]}
        self.assertEqual(self.run_op('multisub.audit', plan=plan)['status'], 'pass')
        self.audit_fails('without its subsonic high-pass', plan, ported_tuning_hz=30)
        self.audit_fails('unknown sub', plan, ported_tuning_hz={'other': 30})

    def test_audit_ignores_what_a_plan_says_about_itself(self):
        plan = self.run_op('multisub.optimize', responses=responses(), ported_tuning_hz=30)
        changed = copy.deepcopy(plan)
        changed['subwoofers'][0]['trim_db'] = 3
        self.assertIs(changed['safety']['safe'], True)
        self.audit_fails('(a boost)', changed)
        self.failure('safety_violation', 'multisub.simulate', responses=responses(), alignment=changed)
        changed = copy.deepcopy(plan)
        changed['camilladsp']['filters'].popitem()
        self.audit_fails('does not match', changed)
        for value in (None, [], 'plan', 1):
            self.invalid('multisub.audit', plan=value)

    def test_an_unsafe_result_is_not_returned(self):
        def change(**values):
            return lambda plan: plan['subwoofers'][0].update(values)
        for bug in (change(delay_ms=-1), change(delay_ms=25.1), change(delay_ms=math.nan), change(trim_db=1),
                    change(polarity=1), change(subsonic_hpf=None), change(peq=[{**PEQ, 'gain_db': 1}]),
                    lambda plan: plan.update(shared_peq=[{**PEQ, 'gain_db': 1}]),
                    lambda plan: plan.update(applied=True), lambda plan: plan['safety'].update(safe=False)):
            with mock.patch.object(multisub_optimizer, 'optimize_multisub',
                                   broken(multisub_optimizer.optimize_multisub, bug)):
                self.failure('safety_violation', 'multisub.optimize', responses=responses(), ported_tuning_hz=30)


class Loudness(Case):
    def assert_cut_only(self, contour):
        self.assertEqual(contour['max_gain_db'], 0)
        for gain in (*contour['curve_db'], *(band['gain_db'] for band in contour['filters'])):
            self.assertTrue(contour['max_cut_db'] <= gain <= 0, gain)
        self.assertLessEqual(max(contour['predicted_db']), 0)
        # The filters together, between the points of the curve too.
        freqs = [20 * 1000 ** (index / 200) for index in range(201)]
        response = loudness_planner.filters_response_db(contour['filters'], freqs, contour['sample_rate_hz'])
        self.assertLessEqual(max(response), 0.01)

    def assert_budget(self, budget):
        for name in ('limiter_threshold_dbfs', 'safe_volume_trim_dbfs', 'required_attenuation_db'):
            self.assertLessEqual(budget[name], 0, name)
        self.assertLessEqual(budget['limiter_threshold_dbfs'], -1)  # always some room below full scale
        self.assertEqual(budget['clipping_risk'], budget['headroom_margin_db'] < 0)

    def test_contour(self):
        depths = []
        for level in (45, 55, 65, 75):
            with self.subTest(level=level):
                contour = self.run_op('loudness.contour', listening_spl_db=level)
                self.assert_cut_only(contour)
                self.assertEqual((contour['reference_spl_db'], contour['strength'], contour['max_cut_db']),
                                 (80, 0.75, -12))
                gains = dict(zip(contour['frequencies_hz'], contour['curve_db']))
                self.assertEqual(gains[1000], contour['level_change_1khz_db'])
                self.assertLess(gains[1000], gains[50])  # the midrange is lowered, the bass is not raised
                depths.append(gains[1000])
        self.assertEqual(depths, sorted(depths))  # the quieter, the more
        for args in ({'listening_spl_db': 80}, {'listening_spl_db': 85, 'reference_spl_db': 70},
                     {'listening_spl_db': 60, 'strength': 0}, {'listening_spl_db': 60, 'max_cut_db': 0}):
            with self.subTest(flat=args):
                contour = self.run_op('loudness.contour', **args)
                self.assertEqual((set(contour['curve_db']), contour['filters']), ({0}, []))
        limited = self.run_op('loudness.contour', listening_spl_db=45, strength=1, max_cut_db=-3)
        self.assert_cut_only(limited)
        self.assertEqual(limited['min_gain_db'], -3)

    def test_contour_limits(self):
        for field, low, high in (('reference_spl_db', 70, 85), ('strength', 0, 1), ('max_cut_db', -24, 0)):
            self.outside('loudness.contour', field, low, high, listening_spl_db=60)
        self.outside('loudness.contour', 'listening_spl_db', 45, 85)
        for value in (44099, 192001, 48000.5, *NOT_NUMBERS):
            self.invalid('loudness.contour', listening_spl_db=60, sample_rate_hz=value)
        self.invalid('loudness.contour', listening_spl_db=60, amp_power_watts=100)

    def test_budget(self):
        budget = self.run_op('loudness.budget')
        self.assert_budget(budget)
        one_watt = 88 - 20 * math.log10(3) + 10 * math.log10(2)
        self.assertAlmostEqual(budget['spl_1w_at_seat_db'], one_watt, 2)
        self.assertAlmostEqual(budget['max_peak_spl_db'], one_watt + 20, 2)
        self.assertAlmostEqual(budget['headroom_margin_db'], one_watt + 20 - (78 + 12), 2)
        self.assertEqual((budget['clipping_risk'], budget['thermal_overload_risk'], budget['required_attenuation_db'],
                          budget['limiter_threshold_dbfs'], budget['safe_volume_trim_dbfs']), (False, False, 0, -1, -1))
        self.assertEqual(self.run_op('loudness.budget', **budget['inputs']), budget)  # null included

    def test_a_target_out_of_reach_is_a_result(self):
        loud = {'target_avg_spl_db': 100, 'amp_power_watts': 50, 'thermal_power_limit_watts': 20}
        budget = self.run_op('loudness.budget', **loud)
        self.assert_budget(budget)
        self.assertEqual((budget['clipping_risk'], budget['thermal_overload_risk']), (True, True))
        self.assertAlmostEqual(budget['required_attenuation_db'],
                               min(budget['headroom_margin_db'], budget['thermal_margin_db']), 2)
        self.assertTrue(budget['guidance'])
        # What the budget asks for is enough.
        target = 100 + budget['required_attenuation_db'] - 0.01
        lower = self.run_op('loudness.budget', **{**loud, 'target_avg_spl_db': target})
        self.assertEqual((lower['clipping_risk'], lower['thermal_overload_risk']), (False, False))
        plan = self.run_op('loudness.plan', **loud)
        self.assertIs(plan['safety']['safe'], False)
        self.assertEqual([name for name, passed in plan['safety']['checks'].items() if not passed],
                         ['headroom', 'clipping', 'thermal'])

    def test_no_budget_allows_a_gain(self):
        previous = 0
        for target in range(40, 121, 8):
            with self.subTest(target=target):
                budget = self.run_op('loudness.budget', target_avg_spl_db=target)
                self.assert_budget(budget)
                self.assertLessEqual(budget['limiter_threshold_dbfs'], previous)  # stricter with less headroom
                previous = budget['limiter_threshold_dbfs']
        for args in ({'pre_attenuation_db': -60}, {'thermal_power_limit_watts': 0.001}, {'amp_power_watts': 100000},
                     {'sensitivity_db_1w1m': 115, 'boundary_gain_db': 6, 'speaker_count': 1}):
            with self.subTest(args=args):
                self.assert_budget(self.run_op('loudness.budget', **args))

    def test_budget_limits(self):
        for field, low, high in (('sensitivity_db_1w1m', 70, 115), ('crest_factor_db', 6, 20),
                                 ('target_avg_spl_db', 40, 120), ('pre_attenuation_db', -60, 0)):
            self.outside('loudness.budget', field, low, high)
        for field, high in (('amp_power_watts', 100000), ('distance_m', 1000), ('thermal_power_limit_watts', 100000)):
            for value in (0, -1, high + 1, *NOT_NUMBERS):
                if value is not None or field != 'thermal_power_limit_watts':
                    self.invalid('loudness.budget', **{field: value})
            self.run_op('loudness.budget', **{field: high})
        for field, values in (('speaker_count', (0, 3, 1.5)), ('boundary_gain_db', (-3, 1, 9))):
            for value in (*values, *NOT_NUMBERS):
                self.invalid('loudness.budget', **{field: value})
        self.invalid('loudness.budget', listening_spl_db=60)

    def test_plan(self):
        plan = self.run_op('loudness.plan')
        self.assertEqual((plan['preset'], plan['loudness']['listening_spl_db'],
                          plan['budget']['inputs']['target_avg_spl_db']), (None, 65, 65))
        self.assertEqual(self.run_op('loudness.plan', listening_spl_db=70)['budget']['inputs']['target_avg_spl_db'], 70)
        for preset, values in loudness_planner.LISTENING_PRESETS.items():
            with self.subTest(preset):
                plan = self.run_op('loudness.plan', preset=preset)
                self.assertIs(plan['safety']['safe'], True)
                self.assert_cut_only(plan['loudness'])
                self.assert_budget(plan['budget'])
                self.assertEqual(plan['loudness'], self.run_op('loudness.contour', **{
                    name: values[name] for name in ('listening_spl_db', 'reference_spl_db', 'strength')}))
                self.assertAlmostEqual(plan['headroom_with_loudness_db'], plan['budget']['headroom_margin_db']
                                       + plan['loudness']['level_change_1khz_db'], 2)
        own = self.run_op('loudness.plan', preset='late_night', listening_spl_db=50, thermal_power_limit_watts=None)
        self.assertEqual((own['loudness']['listening_spl_db'], own['budget']['inputs']['crest_factor_db']), (50, 14))
        for args in ({'preset': 'party'}, {'preset': None}, {'listening_spl_db': 44}, {'max_cut_db': 1},
                     {'pre_attenuation_db': 0.1}, {'target_avg_spl_db': math.nan}, {'strength': True},
                     {'gain_db': 3}):
            self.invalid('loudness.plan', **args)

    def test_the_planner_checks_its_limits_too(self):
        with mock.patch('garage_audio.agent_harness._valid', return_value=True):
            for args in ({'max_cut_db': 1}, {'strength': 1.1}, {'strength': math.nan}, {'reference_spl_db': True}):
                self.failure('invalid_request', 'loudness.contour', listening_spl_db=60, **args)
                self.failure('invalid_request', 'loudness.plan', **args)
            for args in ({'pre_attenuation_db': 1}, {'amp_power_watts': 0}, {'boundary_gain_db': 4}):
                self.failure('invalid_request', 'loudness.budget', **args)
                self.failure('invalid_request', 'loudness.plan', **args)

    def test_an_unsafe_result_is_not_returned(self):
        contour_bugs = [lambda contour: contour.update(max_gain_db=0.1), lambda contour: contour.update(applied=True),
                        lambda contour: contour['curve_db'].__setitem__(0, 1),
                        lambda contour: contour['predicted_db'].__setitem__(0, math.nan),
                        lambda contour: contour['filters'][0].update(gain_db=2)]
        budget_bugs = [lambda budget, name=name: budget.update({name: 0.1}) for name in
                       ('limiter_threshold_dbfs', 'safe_volume_trim_dbfs', 'required_attenuation_db')]
        for operation, function, bugs, part in (
                ('loudness.contour', 'compute_cut_only_loudness_curve', contour_bugs, 'loudness'),
                ('loudness.budget', 'compute_spl_budget', budget_bugs, 'budget')):
            for bug in bugs:
                real, plan = getattr(loudness_planner, function), loudness_planner.plan_safe_listening
                with mock.patch.object(loudness_planner, function, broken(real, bug)):
                    self.failure('safety_violation', operation, **ARGUMENTS[operation])
                if part == 'loudness' and bug is contour_bugs[1]:
                    continue  # the plan has its own "applied", changed below
                with mock.patch.object(loudness_planner, 'plan_safe_listening',
                                       broken(plan, lambda result: bug(result[part]))):
                    self.failure('safety_violation', 'loudness.plan')
        for bug in (lambda plan: plan.update(applied=True),
                    lambda plan: plan['safety']['checks'].update(cut_only=False)):
            with mock.patch.object(loudness_planner, 'plan_safe_listening',
                                   broken(loudness_planner.plan_safe_listening, bug)):
                self.failure('safety_violation', 'loudness.plan')


class Sync(Case):
    def assert_safe(self, plan):
        delays = {zone['zone_id']: zone['compensation_delay_ms'] for zone in plan['zones']}
        self.assertTrue(all(0 <= delay <= zone_sync.MAX_DELAY_MS for delay in delays.values()))
        self.assertEqual((min(delays.values()), delays[plan['anchor_zone_id']], plan['max_gain_db']), (0, 0, 0))
        self.assertEqual((plan['min_compensation_delay_ms'], plan['max_compensation_delay_ms']),
                         (0, max(delays.values())))
        self.assertIs(plan['safety']['passed'], True)
        for zone in plan['zones']:
            for preview in (zone['camilladsp_preview'], zone['snapcast_preview']):
                self.assertEqual((preview['applied'], preview['max_gain_db']), (False, 0))
        report = self.run_op('sync.audit', plan=plan)
        self.assertEqual((report['status'], report['passed'], report['errors']), ('pass', True, []))
        self.assertTrue(all(report['checks'].values()))
        return delays

    def audit_fails(self, check, plan):
        with self.subTest(check=check, plan=str(plan)[:200]):
            report = self.run_op('sync.audit', plan=plan)
            self.assertEqual((report['status'], report['passed']), ('fail', False))
            self.assertTrue(report['errors'])
            self.assertIs(report['checks'][check], False)

    def test_plan(self):
        plan = self.run_op('sync.plan', zones=ZONES)
        self.assertEqual(self.assert_safe(plan), {'garage': 0, 'patio': 300})
        self.assertEqual((plan['mode'], plan['zone_count'], plan['anchor_zone_id'], plan['anchor_latency_ms']),
                         ('music', 2, 'garage', 400))
        patio = plan['zones'][1]
        self.assertEqual((patio['compensation_samples'], patio['snapcast_preview']['client_latency_change_ms']),
                         (14400, -300))
        # Half of a linear-phase filter, one chunk, and 3.43 m of air.
        plan = self.run_op('sync.plan', zones=[
            {'zone_id': 'fir', 'fir_taps': 4801}, {'zone_id': 'chunk', 'chunksize': 960},
            {'zone_id': 'air', 'acoustic_distance_m': 3.43, 'name': None}])
        self.assertEqual(self.assert_safe(plan), {'fir': 0, 'chunk': 30, 'air': 40})

    def test_plan_with_presets_and_doorways(self):
        zones = [{'zone_id': name, 'preset': name} for name in zone_sync.TRANSPORT_PRESETS]
        pair = {'zone_a': 'airplay2', 'zone_b': 'bluetooth_sbc', 'doorway_distance_m': 3.43}
        plan = self.run_op('sync.plan', zones=zones, mode='open_doorway', adjacent_pairs=[pair])
        self.assert_safe(plan)
        self.assertEqual((plan['anchor_zone_id'], plan['excessive_group_latency']), ('airplay2', True))
        bleed, = plan['bleed_assessments']
        self.assertAlmostEqual(bleed['doorway_delay_ms'], 10, 3)
        self.assertEqual(bleed['issue'], 'comb_filtering')
        self.assertIs(self.run_op('sync.plan', zones=ZONES, mode='video_lipsync')['excessive_group_latency'], True)
        many = [{'zone_id': f'zone {index}', 'dac_latency_ms': index} for index in range(16)]
        self.assert_safe(self.run_op('sync.plan', zones=many))

    def test_a_delay_that_is_too_long_is_refused(self):
        def zones(latency): return [{'zone_id': 'a', 'snapcast_buffer_ms': latency}, {'zone_id': 'b'}]
        self.assertEqual(self.assert_safe(self.run_op('sync.plan', zones=zones(1000))), {'a': 0, 'b': 1000})
        self.failure('invalid_request', 'sync.plan', zones=zones(1000.1))
        self.failure('invalid_request', 'sync.calibrate', reference_zone='a', measurements={'b': [1000.1] * 3})

    def test_refused_plans(self):
        for change in ({'zone_id': ''}, {'zone_id': 'x' * 65}, {'zone_id': 5}, {'zone_id': 'garage'}, {'unknown': 1},
                       {'preset': 'telepathy'}, {'dac_latency_ms': -1}, {'acoustic_distance_m': 1001},
                       {'fir_taps': 1.5}, {'chunksize': -1}, {'sample_rate_hz': 100}, {'adjacent_to': 'garage'},
                       {'adjacent_to': [{'zone_id': 'cellar', 'doorway_distance_m': 1}]},
                       *({'network_jitter_ms': value} for value in NOT_NUMBERS if value is not None)):
            self.failure('invalid_request', 'sync.plan', zones=[ZONES[0], {**ZONES[1], **change}])
        self.failure('invalid_request', 'sync.plan', zones=[ZONES[0], {'dac_latency_ms': 5}])
        pair = {'zone_a': 'garage', 'zone_b': 'patio', 'doorway_distance_m': 2}
        for change in ({'zone_b': 'garage'}, {'zone_b': 'cellar'}, {'doorway_distance_m': -1},
                       {'doorway_distance_m': math.nan}, {'doorway_distance_m': True}, {'unknown': 1}):
            self.failure('invalid_request', 'sync.plan', zones=ZONES, adjacent_pairs=[{**pair, **change}])
        for zones in ([], ZONES[:1], [{'zone_id': str(index)} for index in range(17)], ['garage', 'patio'], {}, None):
            self.invalid('sync.plan', zones=zones)
        for args in ({'mode': 'party'}, {'mode': None}, {'adjacent_pairs': pair}, {'adjacent_pairs': [1]},
                     {'adjacent_pairs': [pair] * (MAX_DOORWAYS + 1)}):
            self.invalid('sync.plan', zones=ZONES, **args)
        self.outside('sync.plan', 'sample_rate_hz', 8000, 384000, zones=ZONES)

    def test_calibrate(self):
        plan = self.run_op('sync.calibrate', reference_zone='garage', measurements=TRIALS)
        self.assertEqual(self.assert_safe(plan), {'garage': 10, 'kitchen': 0, 'patio': 15})
        self.assertEqual({zone['zone_id']: zone['confidence'] for zone in plan['zones']},
                         {'garage': 'reference', 'kitchen': 'high', 'patio': 'high'})
        expected = plan['zones']
        for key, scale, args in (('offsets_ms', 1, {}), ('offsets_samples', 48, {}), ('offsets', 1, {}),
                                 ('offsets', 48, {'unit': 'samples'})):
            with self.subTest(key=key, **args):
                rows = [{'zone_id': name, key: [scale * value for value in values]} for name, values in TRIALS.items()]
                self.assertEqual(self.run_op('sync.calibrate', reference_zone='garage', measurements=rows,
                                             **args)['zones'], expected)
        outlier = self.run_op('sync.calibrate', reference_zone='garage',
                              measurements={'patio': [10, 10.1, 9.9, 10, 500]})
        self.assertEqual(self.assert_safe(outlier), {'garage': 10, 'patio': 0})
        self.assertEqual(outlier['zones'][1]['outlier_count'], 1)
        single = self.run_op('sync.calibrate', reference_zone='garage', measurements={'patio': [10]})
        self.assertEqual(single['zones'][1]['confidence'], 'low')
        self.assertTrue(single['warnings'])

    def test_refused_calibrations(self):
        def calibrate(measurements, **args):
            return {'reference_zone': 'garage', 'measurements': measurements, **args}
        for measurements in ({'patio': []}, {'patio': 5}, {'garage': [1]}, {'': [1]}, {'patio': [60001]},
                             *({'patio': [value]} for value in NOT_NUMBERS), [{}], [{'zone_id': 'patio'}],
                             [{'zone_id': 'patio', 'offsets_ms': [1], 'offsets': [1]}],
                             [{'zone_id': 'patio', 'offsets_ms': [1]}] * 2, [{'offsets_ms': [1]}],
                             [{'zone_id': 'patio', 'offsets_ms': [1], 'unknown': 1}]):
            self.failure('invalid_request', 'sync.calibrate', **calibrate(measurements))
        for measurements in ({}, [], [1], None, 'patio', {str(index): [1] for index in range(16)},
                             [{'zone_id': str(index), 'offsets_ms': [1]} for index in range(16)]):
            self.invalid('sync.calibrate', **calibrate(measurements))
        for args in ({'unit': 's'}, {'unit': None}, {'reference_zone': ''}, {'reference_zone': 'x' * 65},
                     {'reference_zone': 1}):
            self.invalid('sync.calibrate', **calibrate(TRIALS, **args))
        self.outside('sync.calibrate', 'sample_rate_hz', 8000, 384000, **calibrate(TRIALS))

    def test_audit_reports_an_unsafe_plan(self):
        good = {'applied': False, 'max_gain_db': 0, 'zones': [
            {'zone_id': 'a', 'sample_rate_hz': 48000, 'compensation_delay_ms': 0},
            {'zone_id': 'b', 'sample_rate_hz': 48000, 'compensation_delay_ms': 20}]}
        self.assertEqual(self.run_op('sync.audit', plan=good)['status'], 'pass')

        def zone(**changes): return {**good, 'zones': [good['zones'][0], {**good['zones'][1], **changes}]}
        for delay in (-0.01, 1000.01, *NOT_NUMBERS):
            self.audit_fails('delay_bounds', zone(compensation_delay_ms=delay))
        for gain in (0.01, 6, *NOT_NUMBERS):
            self.audit_fails('zero_gain', {**good, 'max_gain_db': gain})
            self.audit_fails('zero_gain', zone(gain_db=gain))
        for check, plan in (('zero_gain', without(good, 'max_gain_db')), ('not_applied', without(good, 'applied')),
                            ('not_applied', {**good, 'applied': True}), ('zone_ids', zone(zone_id='a')),
                            ('sample_rates', zone(sample_rate_hz=0)), ('delay_bounds', zone(compensation_samples=1)),
                            ('anchoring', {**good, 'zones': [{**item, 'compensation_delay_ms': 20}
                                                             for item in good['zones']]}),
                            ('anchoring', {**good, 'anchor_zone_id': 'b'}), ('finite_numbers', zone(note=math.nan)),
                            ('structure', {**good, 'zones': good['zones'][:1]}), ('structure', {**good, 'mode': 'x'}),
                            ('structure', {})):
            self.audit_fails(check, plan)
        for value in (None, [], 'plan', 1):
            self.invalid('sync.audit', plan=value)

    def test_audit_ignores_what_a_plan_says_about_itself(self):
        plan = self.run_op('sync.plan', zones=ZONES)
        self.assertIs(plan['safety']['passed'], True)
        changed = copy.deepcopy(plan)
        changed['zones'][1]['camilladsp_preview']['filters']['zone_sync_delay']['parameters']['delay'] = 1
        self.audit_fails('preview', changed)
        changed = copy.deepcopy(plan)
        changed['zones'][1]['compensation_delay_ms'] = -300
        self.audit_fails('delay_bounds', changed)

    def test_an_unsafe_result_is_not_returned(self):
        bugs = [lambda plan, delay=delay: plan['zones'][0].update(compensation_delay_ms=delay)
                for delay in (-1, 1000.1, math.nan)]
        bugs += [lambda plan: plan.update(max_gain_db=0.1), lambda plan: plan.update(applied=True),
                 lambda plan: plan['safety'].update(passed=False)]
        for operation, function in (('sync.plan', 'plan_zone_sync'), ('sync.calibrate', 'calibrate_zone_offsets')):
            for bug in bugs:
                with mock.patch.object(zone_sync, function, broken(getattr(zone_sync, function), bug)):
                    self.failure('safety_violation', operation, **ARGUMENTS[operation])


if __name__ == '__main__':
    unittest.main()
