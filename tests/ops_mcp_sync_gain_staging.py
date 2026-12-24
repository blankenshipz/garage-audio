"""Ops MCP zone sync, zone calibration, gain staging, DAC channel matrix and audits, through ``tools.call``.

Synthetic only: the fakes of tests/fixtures/ops_mcp/fakes.py stand in for CamillaDSP, Music Assistant and the
dashboard. Nothing here opens a sound device or a network socket. tests/zone_sync.py and tests/gain_staging.py test the
engines. Run it with PYTHONPATH=. python3 -B tests/ops_mcp_sync_gain_staging.py.
"""
import copy
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import gain_staging, zone_sync
from garage_audio.capability_registry import REGISTRY
from garage_audio.ops_mcp import discovery, sync_gain_ops, tools
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import check_schema

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

FIELDS = {
    'zone_sync_plan': {'zones', 'preset_demo', 'mode', 'adjacent_pairs', 'sample_rate_hz'},
    'zone_sync_calibrate': {'reference_zone', 'measurements', 'unit', 'sample_rate_hz'},
    'zone_sync_audit': {'plan'},
    'gain_staging_analyze': set(sync_gain_ops.ANALYSIS_FIELDS),
    'dac_channel_matrix': set(sync_gain_ops.MATRIX_FIELDS),
    'gain_staging_audit': {'plan'}}
NAMES = tuple(FIELDS)
AUDITS = ('zone_sync_audit', 'gain_staging_audit')
NAN, INF = float('nan'), float('inf')
ZONES = [{'zone_id': 'garage', 'preset': 'snapcast_local', 'acoustic_distance_m': 3},
         {'zone_id': 'kitchen', 'preset': 'airplay2'}, {'zone_id': 'patio', 'network_jitter_ms': 100}]
OFFSETS = {'kitchen': [12, 12.2, 11.9, 12.1], 'patio': [-30, -30.1, -29.9]}
VALID = {'zone_sync_plan': {'zones': ZONES}, 'zone_sync_calibrate': {'reference_zone': 'garage', 'measurements': OFFSETS},
         'zone_sync_audit': {'plan': zone_sync.plan_zone_sync(ZONES)}, 'gain_staging_analyze': {'analog_pad_db': -6},
         'dac_channel_matrix': {'topology': '2.1', 'dac_channels': 4},
         'gain_staging_audit': {'plan': gain_staging.plan_channel_matrix('2.1', 4)}}


def zone(name, latency_ms=0, **fields):
    """A zone whose latency is exactly ``latency_ms``, unless ``fields`` add to it."""
    return {'zone_id': name, 'network_jitter_ms': latency_ms, **fields}


def delays(report):
    return {item['zone_id']: item['compensation_delay_ms'] for item in report['zones']}


class Case(unittest.TestCase):
    MODES = (('local', None, None), ('local, read-only', fakes.READ_ONLY, None), ('worker', None, fakes.FakeWorker),
             ('worker, read-only', fakes.READ_ONLY, fakes.FakeWorker))

    def servers(self):
        """The server in both modes, with and without write access."""
        for name, overrides, worker in self.MODES:
            with self.subTest(server=name):
                yield fakes.Harness(self, overrides, worker=worker() if worker else None)

    def call(self, tool, h=None, **args):
        h, before = h or fakes.Harness(self, fakes.READ_ONLY), repr(args)  # repr: NaN is not equal to itself
        result = tools.call(h.ctx, tool, args)
        json.dumps(result, allow_nan=False)
        self.assertEqual(repr(args), before)
        self.assertIs(result['ok'], True)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        if tool in AUDITS:
            self.assertIs(result['safe'], result['audit']['ok'])
        else:
            self.assertEqual((result['eq_policy'], result['do_not_boost']), ('cut_only', True))
        self.silent(h)
        return result

    def refused(self, tool, code='invalid_argument', **args):
        h = fakes.Harness(self, fakes.READ_ONLY)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, tool, args)
        error = caught.exception
        self.assertEqual(error.code, code, error.message)
        json.dumps(error.payload(), allow_nan=False)
        self.silent(h)
        return error

    def refuse_each(self, tool, bad, **others):
        for field, values in bad.items():
            for value in values:
                with self.subTest(field=field, value=str(value)[:40]):
                    self.assertIn(field, self.refused(tool, **{**others, field: value}).message)

    def refuse_unknown(self, tool, *names, **others):
        for name in names:
            with self.subTest(unknown=name):
                self.assertIn(name, self.refused(tool, **others, **{name: 1}).message)

    def silent(self, h):
        """Nothing was contacted and nothing was stored."""
        self.assertEqual((h.camilla.events, h.ma.calls, h.system.actions), ([], [], []))
        self.assertEqual(getattr(h.worker, 'calls', []), [])
        self.assertFalse(h.state_dir.exists())

    def check_sync(self, report):
        """The safety rule, without the audit of the engine."""
        self.assertIs(report['applied'], False)
        self.assertEqual(report['max_gain_db'], 0)
        found = delays(report)
        self.assertEqual((min(found.values()), found[report['anchor_zone_id']]), (0, 0))
        self.assertLessEqual(max(found.values()), 1000)
        for item in report['zones']:
            for name in ('camilladsp_preview', 'snapcast_preview'):
                self.assertEqual((item[name]['applied'], item[name]['max_gain_db']), (False, 0))
        self.assertIs(report['safety']['ok'], True)
        return report

    def broken(self, tool, engine, function, good, change, *names, **args):
        """A wrong result of the engine is refused, naming the failed checks."""
        bad = copy.deepcopy(good)
        change(bad)
        with self.subTest(names=names), mock.patch.object(engine, function, return_value=bad):
            error = self.refused(tool, 'unsafe_parameter', **args)
            self.assertLessEqual(set(names), set(error.details['broken_limits']))
            self.assertIs(error.details['safety_limit'], True)


class SyncPlan(Case):
    def plan(self, **args):
        return self.check_sync(self.call('zone_sync_plan', **args)['plan'])

    def test_same_result_as_the_engine(self):
        for options in ({}, {'mode': 'video_lipsync'}, {'sample_rate_hz': 96000}, {'sample_rate_hz': 44100.5},
                        {'adjacent_pairs': [{'zone_a': 'garage', 'zone_b': 'patio', 'doorway_distance_m': 2}]}):
            with self.subTest(options=options):
                self.assertEqual(self.plan(zones=ZONES, **options), zone_sync.plan_zone_sync(ZONES, **options))

    def test_the_slowest_zone_is_the_anchor(self):
        plan = self.plan(zones=[zone('a', 10), zone('b', 60), zone('c', 35)])
        self.assertEqual((plan['anchor_zone_id'], delays(plan)), ('b', {'a': 50, 'b': 0, 'c': 25}))
        self.assertEqual([item['compensation_samples'] for item in plan['zones']], [2400, 0, 1200])

    def test_preset_demo(self):
        plan = self.plan(preset_demo=True)
        self.assertEqual(plan, zone_sync.plan_zone_sync(zone_sync.demo_zone_sync_zones()))
        self.assertEqual(set(delays(plan)), {'garage', 'kitchen', 'patio'})
        self.assertEqual(self.plan(preset_demo=True, mode='open_doorway')['mode'], 'open_doorway')
        self.assertEqual(self.plan(preset_demo=False, zones=ZONES), self.plan(zones=ZONES))

    def test_exactly_one_source_of_zones(self):
        for args in ({}, {'preset_demo': False}, {'preset_demo': True, 'zones': ZONES}, {'mode': 'music'},
                     {'preset_demo': True, 'zones': []}):
            with self.subTest(args=str(args)[:50]):
                self.assertIn('exactly one', self.refused('zone_sync_plan', **args).message)

    def test_zone_count(self):
        for count in (2, 16):
            self.assertEqual(self.plan(zones=[zone(f'z{i}', i) for i in range(count)])['zone_count'], count)
        for count in (0, 1, 17):
            with self.subTest(count=count):
                error = self.refused('zone_sync_plan', zones=[zone(f'z{i}', i) for i in range(count)])
                self.assertIn('2 to 16', error.message)

    def test_modes(self):
        zones = [zone('a', 200), zone('b', 100)]
        for mode, slow in (('music', False), ('video_lipsync', True), ('open_doorway', False)):
            with self.subTest(mode=mode):
                plan = self.plan(zones=zones, mode=mode)
                self.assertEqual((plan['mode'], plan['excessive_group_latency']), (mode, slow))
                self.assertEqual(bool([text for text in plan['warnings'] if 'picture' in text]), slow)

    def test_doorways(self):
        pair = {'zone_a': 'a', 'zone_b': 'b'}
        for distance, issue in ((.2, 'none'), (3, 'comb_filtering'), (15, 'haas_echo')):
            with self.subTest(distance=distance):
                plan = self.plan(zones=[zone('a', 20), zone('b')], mode='open_doorway',
                                 adjacent_pairs=[{**pair, 'doorway_distance_m': distance}])
                bleed, = plan['bleed_assessments']
                self.assertEqual((bleed['issue'], bleed['bleed_sensitivity']), (issue, 'high'))
                self.assertEqual(bool(plan['warnings']), issue != 'none')
        inside = self.plan(zones=[zone('a', 20, adjacent_to=[{'zone_id': 'b', 'doorway_distance_m': 3}]), zone('b')])
        self.assertEqual(inside['bleed_assessments'][0]['issue'], 'comb_filtering')
        alone = self.plan(zones=[zone('a'), zone('b')], mode='open_doorway')
        self.assertIn('No adjacent zones', ' '.join(alone['warnings']))

    def test_bad_doorways(self):
        good = {'zone_a': 'garage', 'zone_b': 'patio', 'doorway_distance_m': 2}
        for change in ({'zone_b': 'attic'}, {'zone_b': 'garage'}, {'zone_b': None}, {'doorway_distance_m': -1},
                       {'doorway_distance_m': 1001}, {'doorway_distance_m': None}, {'doorway_distance_m': NAN},
                       {'door': 1}):
            with self.subTest(change=change):
                self.assertIn('adjacent_pairs[0]',
                              self.refused('zone_sync_plan', zones=ZONES, adjacent_pairs=[{**good, **change}]).message)
        self.refuse_each('zone_sync_plan', {'adjacent_pairs': ({}, 'garage', [1], None)}, zones=ZONES)

    def test_zones_too_far_apart(self):
        self.assertEqual(max(delays(self.plan(zones=[zone('a', 1000), zone('b')])).values()), 1000)
        error = self.refused('zone_sync_plan', zones=[zone('a', 1000.1), zone('b')])
        self.assertEqual(error.details['reason'], 'delay_too_long')

    def test_bad_zones(self):
        for bad in ({}, {'zone_id': ''}, {'zone_id': 5}, {'zone_id': 'x' * 65}, {'zone_id': 'garage'},
                    zone('x', -1), zone('x', NAN), zone('x', INF), zone('x', '5'), zone('x', True), zone('x', 60001),
                    zone('x', fir_taps=1.5), zone('x', chunksize=-1), zone('x', sample_rate_hz=7999),
                    zone('x', acoustic_distance_m=1001), zone('x', preset='vinyl'), {'zone_id': 'x', 'latency_ms': 5},
                    zone('x', delay_ms=5), zone('x', gain_db=3)):
            with self.subTest(bad=str(bad)[:60]):
                error = self.refused('zone_sync_plan', zones=[ZONES[0], bad])
                self.assertIn('zones[1]', error.message)
                self.assertNotIn('reason', error.details)

    def test_invalid_arguments(self):
        self.refuse_each('zone_sync_plan', {
            'zones': (None, {}, 'garage', 3, [1, 2], [ZONES[0], None]), 'mode': ('party', '', None, 1, ['music']),
            'sample_rate_hz': (7999, 384001, '48000', None, True, NAN)}, **VALID['zone_sync_plan'])
        self.refuse_each('zone_sync_plan', {'preset_demo': (1, 'true', None)})
        self.refuse_unknown('zone_sync_plan', 'apply', 'gain_db', 'reference_zone', **VALID['zone_sync_plan'])

    def test_an_unsafe_plan_is_not_returned(self):
        good = zone_sync.plan_zone_sync(ZONES)
        for change, *names in (
                (lambda plan: plan.update(applied=True), 'applied', 'not_applied'),
                (lambda plan: plan['zones'][0].update(compensation_delay_ms=-1), 'delay_bounds'),
                (lambda plan: plan['zones'][0].update(compensation_delay_ms=NAN), 'delay_bounds', 'finite_numbers'),
                (lambda plan: plan.update(max_gain_db=1), 'zero_gain'),
                (lambda plan: plan['zones'][0]['snapcast_preview'].update(client_latency_change_ms=9), 'preview')):
            self.broken('zone_sync_plan', zone_sync, 'plan_zone_sync', good, change, *names, zones=ZONES)


class Calibrate(Case):
    def calibration(self, measurements, **args):
        result = self.call('zone_sync_calibrate', reference_zone='garage', measurements=measurements, **args)
        return self.check_sync(result['calibration'])

    def zones(self, *args, **options):
        return {item['zone_id']: item for item in self.calibration(*args, **options)['zones']}

    def test_same_result_as_the_engine(self):
        for measurements, options in (
                (OFFSETS, {}), ([{'zone_id': 'kitchen', 'offsets_ms': [5, 6, 5]}], {}),
                ({'kitchen': [480, 481, 480]}, {'unit': 'samples', 'sample_rate_hz': 96000})):
            with self.subTest(options=options):
                self.assertEqual(self.calibration(measurements, **options),
                                 zone_sync.calibrate_zone_offsets('garage', measurements, **options))

    def test_offsets_by_zone(self):
        report = self.calibration({'kitchen': [12, 12, 12], 'patio': [-30, -30, -30]})
        self.assertEqual((report['anchor_zone_id'], delays(report)), ('kitchen', {'garage': 12, 'kitchen': 0, 'patio': 42}))
        self.assertEqual(report['warnings'], [])

    def test_list_and_units(self):
        expected = {'garage': 10, 'kitchen': 0}
        for measurements, options in (
                ([{'zone_id': 'kitchen', 'offsets_ms': [10] * 3}], {}),
                ([{'zone_id': 'kitchen', 'offsets_ms': [10] * 3}], {'unit': 'samples'}),  # the name of the key wins
                ([{'zone_id': 'kitchen', 'offsets_samples': [480] * 3}], {}),
                ([{'zone_id': 'kitchen', 'offsets': [480] * 3}], {'unit': 'samples'}),
                ({'kitchen': [480] * 3}, {'unit': 'samples'}),
                ({'kitchen': [960] * 3}, {'unit': 'samples', 'sample_rate_hz': 96000})):
            with self.subTest(measurements=measurements, options=options):
                self.assertEqual(delays(self.calibration(measurements, **options)), expected)

    def test_outliers_are_left_out(self):
        kitchen = self.zones({'kitchen': [10, 10.1, 9.9, 10, 10.1, 9.9, 10, 300]})['kitchen']
        self.assertEqual((kitchen['outlier_count'], kitchen['median_offset_ms'], kitchen['confidence']), (1, 10, 'high'))

    def test_drift_and_few_trials_are_warnings(self):
        report = self.calibration({'kitchen': [0, 10, 20, 30, 40]})
        self.assertIn('clock drift', ' '.join(report['warnings']))
        self.assertEqual((report['zones'][1]['excessive_drift'], report['zones'][1]['confidence']), (True, 'low'))
        self.assertIn('only 1 trial', ' '.join(self.calibration({'kitchen': [5]})['warnings']))

    def test_too_far_apart(self):
        error = self.refused('zone_sync_calibrate', reference_zone='garage', measurements={'kitchen': [1001] * 3})
        self.assertEqual(error.details['reason'], 'delay_too_long')

    def test_bad_measurements(self):
        many = {f'z{i}': [1] for i in range(16)}
        for bad in ({}, [], many, {'garage': [1]}, {'kitchen': []}, {'kitchen': 5}, {'kitchen': [NAN]},
                    {'kitchen': [INF]}, {'kitchen': ['1']}, {'kitchen': [True]}, {'kitchen': [60001]}, {'': [1]},
                    {'kitchen': [1] * 10001}, [{'zone_id': 'kitchen'}], [{'offsets_ms': [1]}],
                    [{'zone_id': 'kitchen', 'offsets_ms': [1], 'offsets': [1]}],
                    [{'zone_id': 'kitchen', 'offsets_ms': [1], 'gain_db': 1}],
                    [{'zone_id': 'kitchen', 'offsets_ms': [1]}] * 2):
            with self.subTest(bad=str(bad)[:60]):
                self.refused('zone_sync_calibrate', reference_zone='garage', measurements=bad)
        self.assertEqual(self.calibration({f'z{i}': [i] * 3 for i in range(15)})['zone_count'], 16)

    def test_invalid_arguments(self):
        valid = VALID['zone_sync_calibrate']
        self.refuse_each('zone_sync_calibrate', {
            'reference_zone': ('', 'x' * 65, 5, None, '\n'), 'measurements': (None, 'kitchen', 3, [1]),
            'unit': ('s', '', None, 1), 'sample_rate_hz': (7999, 384001, '48000', None)}, **valid)
        for name in valid:
            self.assertIn(name, self.refused('zone_sync_calibrate',
                                             **{key: value for key, value in valid.items() if key != name}).message)
        self.refuse_unknown('zone_sync_calibrate', 'zones', 'mode', 'apply', **valid)

    def test_an_unsafe_calibration_is_not_returned(self):
        good = zone_sync.calibrate_zone_offsets('garage', OFFSETS)
        for change, name in ((lambda plan: plan.update(applied=True), 'applied'),
                             (lambda plan: plan['zones'][0].update(compensation_delay_ms=1001), 'delay_bounds')):
            self.broken('zone_sync_calibrate', zone_sync, 'calibrate_zone_offsets', good, change, name,
                        **VALID['zone_sync_calibrate'])


class SyncAudit(Case):
    def unsafe(self, plan, check, text=''):
        result = self.call('zone_sync_audit', plan=plan)
        audit = result['audit']
        self.assertEqual((result['safe'], audit['ok'], audit['passed'], audit['checks'][check]), (False,) * 4)
        self.assertTrue(any(text in item for item in audit['errors']), audit['errors'])

    def changed(self, change, check, text=''):
        plan = zone_sync.plan_zone_sync(ZONES)
        change(plan)
        self.unsafe(plan, check, text)

    def test_plans_of_the_other_tools_pass(self):
        plan = self.call('zone_sync_plan', preset_demo=True)['plan']
        calibration = self.call('zone_sync_calibrate', **VALID['zone_sync_calibrate'])['calibration']
        for given in (plan, calibration, {'ok': True, 'plan': plan}, {'calibration': calibration}):
            result = self.call('zone_sync_audit', plan=json.loads(json.dumps(given)))
            self.assertEqual((result['safe'], result['audit']['passed'], result['audit']['errors']), (True, True, []))
            self.assertEqual(result['audit'], zone_sync.audit_zone_sync_plan(given))

    def test_hand_made_plan(self):
        zones = [{'zone_id': 'a', 'sample_rate_hz': 48000, 'compensation_delay_ms': 0},
                 {'zone_id': 'b', 'sample_rate_hz': 48000, 'compensation_delay_ms': 20}]
        self.assertIs(self.call('zone_sync_audit', plan={'applied': False, 'max_gain_db': 0, 'zones': zones})['safe'], True)
        self.unsafe({'zones': zones}, 'not_applied', 'applied: is missing')

    def test_delays(self):
        for value in (-1, -.001, 1000.1, NAN, INF, '5', None):
            with self.subTest(value=value):
                self.changed(lambda plan: plan['zones'][0].update(compensation_delay_ms=value), 'delay_bounds',
                             'zones[0].compensation_delay_ms')
        self.changed(lambda plan: plan['zones'][0].update(compensation_samples=1), 'delay_bounds')
        self.changed(lambda plan: plan.update(extra_preview={'delay': 60000}), 'preview', 'extra_preview.delay')
        self.changed(lambda plan: [item.update(compensation_delay_ms=5, compensation_samples=240)
                                   for item in plan['zones']], 'anchoring', 'slowest zone')

    def test_gains(self):
        self.changed(lambda plan: plan.update(max_gain_db=3), 'zero_gain', 'max_gain_db')
        self.changed(lambda plan: plan['zones'][1].update(gain_db=.1), 'zero_gain', 'zones[1].gain_db')
        self.changed(lambda plan: plan['zones'][1].update(trim_db=NAN), 'zero_gain', 'zones[1].trim_db')

    def test_marked_as_applied(self):
        for value in (True, 'no', None, 0):
            self.changed(lambda plan: plan.update(applied=value), 'not_applied', 'applied')
        self.changed(lambda plan: plan['zones'][0]['camilladsp_preview'].update(applied=True), 'not_applied')

    def test_other_errors(self):
        self.changed(lambda plan: plan.update(anchor_latency_ms=INF), 'finite_numbers', 'anchor_latency_ms')
        self.changed(lambda plan: plan['zones'][0].update(zone_id='kitchen'), 'zone_ids', 'used twice')
        self.changed(lambda plan: plan['zones'][0].update(sample_rate_hz=0), 'sample_rates')
        self.changed(lambda plan: plan['zones'][0]['snapcast_preview'].update(client_latency_change_ms=50), 'preview')

    def test_malformed_plans(self):
        deep = {}
        for _ in range(60):
            deep = {'x': deep}
        for plan in ({}, {'zones': 'all'}, {'zones': [1, 2]}, {'zones': ZONES[:1]}, {'zones': ZONES * 6}, deep):
            with self.subTest(plan=str(plan)[:40]):
                self.unsafe(plan, 'structure')

    def test_invalid_arguments(self):
        self.assertIn('plan', self.refused('zone_sync_audit').message)
        self.refuse_each('zone_sync_audit', {'plan': (None, [], 'demo', 1, True)})
        self.refuse_unknown('zone_sync_audit', 'zones', plan={})


class Analyze(Case):
    BAD = {'dac_preset': ('boombox', '', None, 1), 'dac_max_vrms': (0, -1, 101, '2', NAN, True),
           'dac_max_dbu': (-61, 41, '4'), 'dac_dynamic_range_db': (0, 151, None), 'digital_trim_db': (.1, 6, -201, NAN),
           'limiter_ceiling_db': (.1, INF, '-1'), 'analog_pad_db': (.1, 10, -201), 'amp_input_sensitivity_vrms': (0, 101),
           'amp_gain_db': (-1, 101), 'speaker_sensitivity_db_1w1m': (0, 131), 'speaker_impedance_ohm': (0, -8, 10001),
           'distance_m': (0, 1001, 'far')}

    def analysis(self, **args):
        return self.call('gain_staging_analyze', **args)['analysis']

    def test_same_result_as_the_engine(self):
        every = {'dac_preset': 'balanced_pro_4dbu', 'dac_max_vrms': 3, 'dac_dynamic_range_db': 110, 'digital_trim_db': -2,
                 'limiter_ceiling_db': -3, 'analog_pad_db': -10, 'amp_input_sensitivity_vrms': 1, 'amp_gain_db': 30,
                 'speaker_sensitivity_db_1w1m': 95, 'speaker_impedance_ohm': 4, 'distance_m': 1}
        for args in ({}, every, {'dac_max_dbu': 4}, *({'dac_preset': name} for name in gain_staging.DAC_PRESETS)):
            with self.subTest(args=args):
                self.assertEqual(self.analysis(**args), gain_staging.analyze_gain_staging(**args))
        self.assertEqual({key: self.analysis(**every)['inputs'][key] for key in every}, every)

    def test_clipping_is_a_result(self):
        analysis = self.analysis(dac_max_vrms=4, amp_input_sensitivity_vrms=1)
        self.assertIs(analysis['amp_interface']['clips_amp_before_0dbfs'], True)
        self.assertIn('overdrives', ' '.join(analysis['warnings']))
        advice = analysis['recommendations']
        self.assertLess(advice['recommended_digital_trim_db'], -12)
        fixed = self.analysis(dac_max_vrms=4, amp_input_sensitivity_vrms=1,
                              digital_trim_db=advice['recommended_digital_trim_db'],
                              limiter_ceiling_db=advice['recommended_limiter_ceiling_db'])
        self.assertIs(fixed['amp_interface']['clips_amp_before_0dbfs'], False)

    def test_under_drive_and_hiss_are_results(self):
        self.assertIs(self.analysis(analog_pad_db=-40)['amp_interface']['under_drives_amp'], True)
        noisy = self.analysis(dac_dynamic_range_db=70, speaker_sensitivity_db_1w1m=105)
        self.assertEqual(noisy['noise_floor']['hiss_risk'], 'audible')

    def test_limits_of_the_ranges(self):
        for args in ({'dac_max_vrms': 1e-6, 'digital_trim_db': -200, 'analog_pad_db': -200, 'limiter_ceiling_db': -200},
                     {'dac_max_vrms': 100, 'amp_input_sensitivity_vrms': 1e-6, 'limiter_ceiling_db': 0}):
            with self.subTest(args=args):
                advice = self.analysis(**args)['recommendations']
                self.assertLessEqual(max(advice['recommended_digital_trim_db'],
                                         advice['recommended_limiter_ceiling_db']), 0)

    def test_invalid_arguments(self):
        self.assertEqual(set(self.BAD), FIELDS['gain_staging_analyze'])
        self.refuse_each('gain_staging_analyze', self.BAD)
        self.assertIn('give only one', self.refused('gain_staging_analyze', dac_max_vrms=2, dac_max_dbu=20).message)
        self.refuse_unknown('gain_staging_analyze', 'gain_db', 'topology', 'apply')

    def test_an_unsafe_analysis_is_not_returned(self):
        good = gain_staging.analyze_gain_staging()
        for change, name in (
                (lambda plan: plan.update(applied=True), 'applied'),
                (lambda plan: plan['recommendations'].update(recommended_digital_trim_db=1), 'zero_gain'),
                (lambda plan: plan['inputs'].update(limiter_ceiling_db=1), 'limiter_ceiling'),
                (lambda plan: plan['noise_floor'].update(idle_spl_1m_db=NAN), 'finite_numbers')):
            self.broken('gain_staging_analyze', gain_staging, 'analyze_gain_staging', good, change, name)


class Matrix(Case):
    def matrix(self, **args):
        matrix = self.call('dac_channel_matrix', **args)['matrix']
        self.assertEqual((matrix['applied'], matrix['camilladsp_preview']['applied']), (False, False))
        for mixer in matrix['camilladsp_preview']['mixers'].values():
            for entry in mixer['mapping']:
                self.assertLessEqual(max(source['gain'] for source in entry['sources']), 0)
        return matrix

    def test_same_result_as_the_engine(self):
        for topology in gain_staging.TOPOLOGIES:
            with self.subTest(topology=topology):
                args = {'topology': topology, 'dac_channels': 8}
                self.assertEqual(self.matrix(**args), gain_staging.plan_channel_matrix(**args))
        self.assertEqual(self.matrix(), gain_staging.plan_channel_matrix())

    def test_map_trims_and_index_base(self):
        args = {'topology': '2.1', 'dac_channels': 4, 'channel_map': {'left': 3, 'right': 4, 'sub': 1},
                'channel_trims_db': {'sub': -3}, 'index_base': 1}
        matrix = self.matrix(**args)
        self.assertEqual(matrix, gain_staging.plan_channel_matrix(**args))
        self.assertEqual({item['role']: item['dac_channel_0based'] for item in matrix['channels']},
                         {'left': 2, 'right': 3, 'sub': 0})
        self.assertEqual([source['gain'] for source in matrix['channels'][2]['sources']], [-9.0206] * 2)

    def test_tweeters(self):
        matrix = self.matrix(topology='biamp_2way', dac_channels=4)
        self.assertEqual((matrix['tweeter_protection']['tweeter_channels'], matrix['tweeter_protection']['min_hpf_hz']),
                         ([2, 3], 800))
        self.assertIn('high-pass', ' '.join(matrix['warnings']))
        self.assertEqual(self.matrix(topology='biamp_2way', dac_channels=4, tweeter_hpf_hz=2500)['tweeter_hpf_hz'], 2500)

    def test_zones(self):
        self.assertEqual(len(self.matrix(topology='multi_zone', dac_channels=18, multi_zone_count=9)['channels']), 18)
        self.assertEqual(len(self.matrix(topology='multi_zone', dac_channels=4)['channels']), 4)
        self.refused('dac_channel_matrix', multi_zone_count=2)

    def test_reasons_of_the_engine(self):
        for reason, args in (('insufficient_channels', {'topology': '2.1'}),
                             ('channel_collision', {'channel_map': {'left': 0, 'right': 0}}),
                             ('channel_out_of_range', {'channel_map': {'left': 0, 'right': 2}}),
                             ('channel_out_of_range', {'channel_map': {'left': 0, 'right': 1}, 'index_base': 1})):
            with self.subTest(args=args):
                self.assertEqual(self.refused('dac_channel_matrix', **args).details['reason'], reason)

    def test_invalid_arguments(self):
        self.refuse_each('dac_channel_matrix', {
            'topology': ('5.1', '', None, 2.1), 'dac_channels': (1, 19, 2.5, '2', None), 'index_base': (-1, 2, '0', True),
            'multi_zone_count': (1, 10, 2.5), 'tweeter_hpf_hz': (799, 20001, '2000', NAN),
            'channel_map': ([0, 1], 'left', {}, {'left': 0}, {'left': 0, 'right': 1, 'sub': 2}, {'left': 0, 'right': '1'},
                            {'left': 0, 'right': True}, {'left': 0, 'right': 1.5}),
            'channel_trims_db': ([0], {'sub': -1}, {'left': .1}, {'left': NAN}, {'left': None}, {'left': -201})})
        self.refuse_unknown('dac_channel_matrix', 'gain_db', 'dac_preset', 'apply')

    def test_an_unsafe_matrix_is_not_returned(self):
        good = gain_staging.plan_channel_matrix('biamp_2way_sub', 8)
        for change, name in (
                (lambda plan: plan.update(applied=True), 'applied'),
                (lambda plan: plan['camilladsp_preview'].update(applied=True), 'not_applied'),
                (lambda plan: plan['channels'][0].update(trim_db=1), 'zero_gain'),
                (lambda plan: plan['channels'][2].update(min_hpf_hz=None), 'tweeter_protection'),
                (lambda plan: plan['channels'][1].update(dac_channel_0based=0), 'channel_assignment'),
                (lambda plan: plan['channels'][4]['sources'][0].update(gain=0), 'mono_sum')):
            self.broken('dac_channel_matrix', gain_staging, 'plan_channel_matrix', good, change, name)


class GainAudit(Case):
    def unsafe(self, plan, check, text=''):
        result = self.call('gain_staging_audit', plan=plan)
        checks = {item['name']: item['ok'] for item in result['audit']['checks']}
        self.assertEqual((result['safe'], result['audit']['ok'], checks[check]), (False,) * 3)
        self.assertTrue(any(text in item for item in result['audit']['violations']), result['audit']['violations'])

    def analysis(self, change, check, text=''):
        plan = gain_staging.analyze_gain_staging(analog_pad_db=-6)
        change(plan)
        self.unsafe(plan, check, text)

    def matrix(self, change, check, text=''):
        plan = gain_staging.plan_channel_matrix('biamp_2way_sub', 8, tweeter_hpf_hz=2000)
        change(plan)
        self.unsafe(plan, check, text)

    def test_plans_of_the_other_tools_pass(self):
        analysis = self.call('gain_staging_analyze', analog_pad_db=-6)['analysis']
        matrix = self.call('dac_channel_matrix', topology='biamp_2way', dac_channels=4)['matrix']
        for plan in (analysis, matrix, {'analysis': analysis, 'matrix': matrix}, {'ok': True, 'matrix': matrix}):
            result = self.call('gain_staging_audit', plan=json.loads(json.dumps(plan)))
            self.assertEqual((result['safe'], result['audit']['violations']), (True, []))
            self.assertEqual(result['audit'], gain_staging.audit_gain_staging_plan(plan))

    def test_overdrive(self):
        self.unsafe(self.call('gain_staging_analyze', dac_max_vrms=4)['analysis'], 'amp_clipping', 'must be false')
        self.analysis(lambda plan: plan['inputs'].update(dac_max_vrms=10), 'amp_clipping', 'the DAC delivers')
        self.analysis(lambda plan: plan['inputs'].update(dac_max_dbu=24), 'amp_clipping', 'the DAC delivers')

    def test_boosts(self):
        for name in ('digital_trim_db', 'analog_pad_db'):
            self.analysis(lambda plan: plan['inputs'].update({name: 3}), 'zero_gain', name)
        self.analysis(lambda plan: plan['inputs'].update(limiter_ceiling_db=.5), 'limiter_ceiling')
        self.matrix(lambda plan: plan['channels'][0].update(trim_db=6), 'zero_gain', 'channels[0].trim_db')
        self.matrix(lambda plan: plan.update(channel_trims_db={'sub': 2}), 'zero_gain', 'channel_trims_db.sub')
        self.matrix(lambda plan: plan['channels'][4]['sources'][0].update(gain=-1), 'mono_sum')

    def test_missing_tweeter_highpass(self):
        self.matrix(lambda plan: plan['channels'][2].pop('min_hpf_hz'), 'tweeter_protection', 'channels[2]')
        self.matrix(lambda plan: plan['channels'][2].update(tweeter_protection_required=False), 'tweeter_protection')
        self.matrix(lambda plan: plan['tweeter_protection'].update(required=False), 'tweeter_protection')
        self.matrix(lambda plan: plan.update(tweeter_hpf_hz=500), 'tweeter_protection', '800')
        self.matrix(lambda plan: plan.update(tweeter_hpf_hz=1e12), 'tweeter_protection', '20000')

    def test_channels(self):
        self.matrix(lambda plan: plan['channels'][1].update(dac_channel_0based=0), 'channel_assignment', 'used twice')
        self.matrix(lambda plan: plan.update(dac_channels=40), 'channel_assignment', 'dac_channels')

    def test_marked_as_applied(self):
        for change in (lambda plan: plan.update(applied=True), lambda plan: plan.pop('applied')):
            self.analysis(change, 'not_applied', 'applied')
            self.matrix(change, 'not_applied', 'applied')

    def test_non_finite_numbers(self):
        for value in (NAN, INF, -INF):
            self.analysis(lambda plan: plan['noise_floor'].update(idle_spl_1m_db=value), 'finite_numbers')
            self.analysis(lambda plan: plan['inputs'].update(digital_trim_db=value), 'zero_gain')
            self.matrix(lambda plan: plan['channels'][0].update(trim_db=value), 'zero_gain')

    def test_malformed_plans(self):
        deep = {}
        for _ in range(60):
            deep = {'x': deep}
        for plan in ({}, {'analysis': 3}, {'matrix': []}, {'channels': 'all'}, {'channels': [1]}, {'inputs': 5}, deep):
            with self.subTest(plan=str(plan)[:40]):
                self.unsafe(plan, 'structure')

    def test_invalid_arguments(self):
        self.assertIn('plan', self.refused('gain_staging_audit').message)
        self.refuse_each('gain_staging_audit', {'plan': (None, [], 'stereo', 1, True)})
        self.refuse_unknown('gain_staging_audit', 'matrix', plan={})


class Server(Case):
    def test_every_tool_in_every_mode(self):
        for h in self.servers():
            enabled = {item['name']: item for item in tools.describe(h.config)}
            for name in NAMES:
                with self.subTest(name=name):
                    self.assertIs(enabled[name]['enabled'], True)
                    self.assertIs(enabled[name]['annotations']['readOnlyHint'], True)
                    self.assertIs(enabled[name]['annotations']['openWorldHint'], False)
                    self.call(name, h, **VALID[name])

    def test_registration_and_schemas(self):
        listed = {item['name']: item for item in tools.registry()}
        order = list(tools.TOOL_NAMES)
        first = order.index('loudness_plan_audit') + 1
        self.assertEqual(tuple(order[first:first + len(NAMES)]), NAMES)
        for name, fields in FIELDS.items():
            with self.subTest(name=name):
                schema, text = tools.BY_NAME[name].schema, json.dumps(tools.BY_NAME[name].schema)
                self.assertEqual((listed[name]['access'], listed[name]['canonical']), ('read', None))
                self.assertNotIn(name, REGISTRY.names())  # the canonical server and the agent do not have them
                check_schema(schema)
                self.assertEqual(set(schema['properties']), fields)
                self.assertIs(schema['additionalProperties'], False)
                for keyword in ('"pattern"', '"maxItems"', '"minItems"'):
                    self.assertNotIn(keyword, text)
                self.assertEqual(text.count('"properties"'), 1)  # nested objects are open: the engines check them
                self.assertTrue(all(item.get('description') for item in schema['properties'].values()))
                self.assertIn(tools.PLAN_NOTE, tools.BY_NAME[name].description)

    def test_system_capabilities(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            self.assertIn('multi-zone sync and gain staging', acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in NAMES:
                self.assertEqual(sum(name in names for _, names in discovery.DOMAINS.values()), 1)
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'],
                                  listed[name]['enabled'], listed[name]['reason']), ('read', True, True, None))


if __name__ == '__main__':
    unittest.main()
