"""The gain staging and microphone check operations of the agent harness, called as the application calls them.

Standard library only, on a temporary directory. No device, sound or network. Every value is synthetic.
"""
import builtins
import copy
import io
import json
import math
import os
import re
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import gain_staging, measurement_qa
from garage_audio.agent_harness import (MAX_CALIBRATION_CHARS, MAX_CALIBRATION_LINE, OPERATION_SCHEMAS, SCHEMAS,
                                        AgentFailure, Store)
from garage_audio.ops_mcp.schema import check_schema

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {'gain_staging.analyze': [], 'gain_staging.matrix': [], 'gain_staging.audit': ['plan'],
            'mic_check.calibration': [], 'mic_check.sweep': ['sweep'], 'mic_check.session': ['sweeps']}
# The result keys that API_CONTRACT.md documents.
RESULTS = {
    'gain_staging.analyze': 'applied,schema_version,inputs,dac_output,amp_interface,noise_floor,recommendations,'
                            'warnings',
    'gain_staging.matrix': 'applied,schema_version,topology,dac_channels,index_base,channel_indexing,tweeter_hpf_hz,'
                           'channels,tweeter_protection,camilladsp_preview,warnings',
    'gain_staging.audit': 'applied,status,checks,violations,warnings',
    'mic_check.calibration': 'applied,schema_version,ok,verdict,summary,checks,violations,warnings,recommendations',
    'mic_check.sweep': 'applied,schema_version,ok,verdict,safety_violation,label,metrics,band_snr_db,checks,'
                       'violations,warnings,recommendations',
    'mic_check.session': 'applied,schema_version,ok,ready_for_peq,verdict,safety_violation,sweep_count,'
                         'repeatability,outlier_sweeps,sweep_reports,calibration_verdict,violations,warnings,'
                         'recommendations',
}
NOT_NUMBERS = (True, '1', None, [], math.nan, math.inf, -math.inf)
HUGE = 10 ** 400  # an int that no float can hold
# Topology: (its channels, its roles in the order of the default channels)
ROLES = {'stereo': ['left', 'right'], '2.1': ['left', 'right', 'sub'], '2.2': ['left', 'right', 'sub_1', 'sub_2'],
         'biamp_2way': ['woofer_left', 'woofer_right', 'tweeter_left', 'tweeter_right'],
         'biamp_2way_sub': ['woofer_left', 'woofer_right', 'tweeter_left', 'tweeter_right', 'sub'],
         'multi_zone': ['zone1_left', 'zone1_right', 'zone2_left', 'zone2_right']}
BIAMP = {'topology': 'biamp_2way', 'dac_channels': 4}

POINTS = [[20 * 1000 ** (index / 30), math.sin(index / 5)] for index in range(31)]
BANDS = {'bass': {'signal_db': -20, 'noise_db': -60}, 'mid': {'snr_db': 40, 'level_db': -18}}
SWEEP = {'playback_level_dbfs': -20, 'peak_input_dbfs': -12, 'noise_floor_dbfs': -60, 'loopback_drift_ms': 0.1,
         'timing_jitter_ms': -0.1, 'thd_pct': 0.5, 'label': 'left', 'bands': BANDS}


def calibration(rows=POINTS, header='* 0 deg calibration\n"Sens Factor =-1.5dB"\n'):
    """The contents of a calibration file."""
    return header + ''.join(f'{freq:.3f}\t{offset:.3f}\n' for freq, offset in rows)


def sweep(**changes):
    return {**SWEEP, **changes}


def plain(peak=-12, **changes):
    """A sweep with only its levels, so that the peaks are compared."""
    return {'playback_level_dbfs': -20, 'peak_input_dbfs': peak, 'noise_floor_dbfs': -60, **changes}


ARGUMENTS = {'gain_staging.analyze': {}, 'gain_staging.matrix': {}, 'gain_staging.audit': {'plan': {}},
             'mic_check.calibration': {'calibration_text': calibration()}, 'mic_check.sweep': {'sweep': SWEEP},
             'mic_check.session': {'sweeps': [SWEEP, SWEEP]}}


def without(data, key):
    return {name: value for name, value in data.items() if name != key}


def statuses(report):
    """{check: its status}, of a microphone check."""
    return {check['name']: check['status'] for check in report['checks']}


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
        self.temporary = Path(temporary.name).resolve()
        self.root = self.temporary / 'state'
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
        self.assertEqual(repr(args), repr(before))  # by their text, because NaN is not equal to itself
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
        for value in (low - 1e-6, high + 1e-6, HUGE, *NOT_NUMBERS):
            self.invalid(operation, **args, **{field: value})
        for value in (low, high):
            with self.subTest(operation=operation, field=field, value=value):
                self.run_op(operation, **args, **{field: value})


class Surface(Case):
    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.split('.')[0] in ('gain_staging', 'mic_check')},
                             set(REQUIRED))
        contract = (ROOT / 'API_CONTRACT.md').read_text()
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
        self.assertEqual(set(ARGUMENTS), set(REQUIRED))
        for name, args in ARGUMENTS.items():
            with self.subTest(name):
                self.assertEqual(self.run_op(name, **args), self.run_op(name, **args))
                self.invalid(name, **args, unknown=1)
                self.invalid(name, **args, applied=True)
                for field in REQUIRED[name]:
                    self.invalid(name, **without(args, field))

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(), re.MULTILINE)
        self.assertEqual(names.count(Path(__file__).name), 1)
        self.assertEqual(names[names.index('agent_harness_multisub_loudness_sync.py') + 1], Path(__file__).name)


class Staging(Case):
    """What the tests of the gain staging operations share."""
    def analyze(self, **args):
        result = self.run_op('gain_staging.analyze', **args)
        given, advice = result['inputs'], result['recommendations']
        for level in (given['digital_trim_db'], given['limiter_ceiling_db'], given['analog_pad_db'],
                      advice['recommended_digital_trim_db'], advice['recommended_limiter_ceiling_db']):
            self.assertLessEqual(level, 0)
        self.assertTrue(advice['remediation_steps'])
        return result

    def matrix(self, **args):
        """A matrix that only cuts and demands a high-pass for every tweeter."""
        result = self.run_op('gain_staging.matrix', **args)
        preview = result['camilladsp_preview']
        mixer, = preview['mixers'].values()
        self.assertIs(preview['applied'], False)
        self.assertEqual((result['index_base'], result['channel_indexing']), (0, '0-based'))
        self.assertEqual(mixer['channels'], {'in': 2, 'out': result['dac_channels']})
        self.assertEqual(mixer['mapping'], [{'dest': channel['dac_channel_0based'], 'sources': channel['sources']}
                                            for channel in result['channels']])
        used = [channel['dac_channel_0based'] for channel in result['channels']]
        self.assertEqual(len(used), len(set(used)))
        self.assertTrue(all(0 <= channel < result['dac_channels'] for channel in used))
        tweeters = []
        for channel in result['channels']:
            trim, role, sources = channel['trim_db'], channel['role'], channel['sources']
            self.assertEqual(channel['dac_channel_1based'], channel['dac_channel_0based'] + 1)
            self.assertLessEqual(trim, 0)
            self.assertEqual(channel['is_subwoofer'], 'sub' in role)
            if channel['is_subwoofer']:
                self.assertEqual([source['channel'] for source in sources], [0, 1])
                for source in sources:
                    self.assertAlmostEqual(source['gain'], gain_staging.MONO_SUM_DB + trim, 6)
                self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in sources), 1)
            else:
                self.assertEqual(sources, [{'channel': int(role.endswith('right')), 'gain': trim}])
            self.assertEqual(channel['is_tweeter'], 'tweeter' in role)
            self.assertIs(channel['tweeter_protection_required'], channel['is_tweeter'])
            if channel['is_tweeter']:
                tweeters.append(channel['dac_channel_0based'])
                self.assertGreaterEqual(channel['min_hpf_hz'], 800)
            else:
                self.assertIsNone(channel['min_hpf_hz'])
        protection = result['tweeter_protection']
        self.assertEqual((protection['required'], protection['tweeter_channels']), (bool(tweeters), tweeters))
        if tweeters:
            self.assertGreaterEqual(protection['min_hpf_hz'], 800)
            self.assertIn(protection['warning'], result['warnings'])
        return result

    def audit_passes(self, plan):
        report = self.run_op('gain_staging.audit', plan=plan)
        self.assertEqual((report['status'], report['violations']), ('pass', []))
        self.assertEqual([check['name'] for check in report['checks']], list(gain_staging.CHECKS))
        self.assertTrue(all(check['ok'] for check in report['checks']))
        return report

    def audit_fails(self, check, plan):
        with self.subTest(check=check, plan=str(plan)[:200]):
            report = self.run_op('gain_staging.audit', plan=plan)
            self.assertEqual(report['status'], 'fail')
            self.assertTrue(report['violations'])
            self.assertIn(check, [item['name'] for item in report['checks'] if not item['ok']])


class Analyze(Staging):
    def test_defaults(self):
        result = self.analyze()
        self.assertEqual(result, gain_staging.analyze_gain_staging())
        given = result['inputs']
        self.assertEqual((given['dac_preset'], given['dac_level_source'], given['dac_max_vrms']),
                         ('consumer_2vrms', 'dac_preset', 2))
        self.assertEqual([given[name] for name in (
            'digital_trim_db', 'limiter_ceiling_db', 'analog_pad_db', 'amp_input_sensitivity_vrms', 'amp_gain_db',
            'speaker_sensitivity_db_1w1m', 'speaker_impedance_ohm', 'distance_m')], [0, -1, 0, 1.4, 26, 88, 8, 2.5])
        noise = 88 + 20 * math.log10(2) - 112 + 26 - 10 * math.log10(8)
        self.assertAlmostEqual(result['noise_floor']['idle_spl_1m_db'], noise, 5)
        self.assertAlmostEqual(result['noise_floor']['idle_spl_listening_db'], noise - 20 * math.log10(2.5), 5)

    def test_presets_and_own_levels(self):
        for preset, values in gain_staging.DAC_PRESETS.items():
            with self.subTest(preset):
                given = self.analyze(dac_preset=preset)['inputs']
                self.assertEqual((given['dac_preset'], given['dac_level_source']), (preset, 'dac_preset'))
                self.assertAlmostEqual(given['dac_max_vrms'], values['max_vrms'], 6)
                self.assertEqual(given['dac_dynamic_range_db'], values['dynamic_range_db'])
        volts = self.analyze(dac_max_vrms=1.2, dac_preset='balanced_pro_4dbu')
        self.assertEqual((volts['inputs']['dac_max_vrms'], volts['inputs']['dac_level_source']), (1.2, 'dac_max_vrms'))
        level = self.analyze(dac_max_dbu=0)
        self.assertEqual((level['inputs']['dac_preset'], level['inputs']['dac_level_source']), (None, 'dac_max_dbu'))
        self.assertAlmostEqual(level['dac_output']['peak_0dbfs_vrms'], math.sqrt(0.6), 6)
        both = self.analyze(dac_max_vrms=math.sqrt(0.6), dac_max_dbu=0)  # they agree
        self.assertAlmostEqual(both['inputs']['dac_max_dbu'], 0, 6)

    def test_a_dac_that_overdrives_the_amplifier_is_a_result(self):
        result = self.analyze(dac_max_vrms=4, amp_input_sensitivity_vrms=1)
        amp = result['amp_interface']
        self.assertIs(amp['clips_amp_before_0dbfs'], True)
        self.assertAlmostEqual(amp['overdrive_db'], 20 * math.log10(4), 5)
        self.assertAlmostEqual(amp['digital_clip_point_dbfs'], -20 * math.log10(4), 5)
        self.assertIn('overdrives', ' '.join(result['warnings']))
        self.audit_fails('amp_clipping', result)
        # What it recommends is enough, and so is a pad.
        advice = result['recommendations']
        self.assertLessEqual(advice['recommended_digital_trim_db'], -20 * math.log10(4))
        for cure in ({'digital_trim_db': advice['recommended_digital_trim_db'],
                      'limiter_ceiling_db': advice['recommended_limiter_ceiling_db']}, {'analog_pad_db': -12.05}):
            with self.subTest(cure=cure):
                cured = self.analyze(dac_max_vrms=4, amp_input_sensitivity_vrms=1, **cure)
                self.assertIs(cured['amp_interface']['clips_amp_before_0dbfs'], False)
                self.audit_passes(cured)

    def test_too_little_level_and_hiss(self):
        weak = self.analyze(dac_max_vrms=0.1)
        self.assertEqual((weak['amp_interface']['under_drives_amp'], weak['amp_interface']['clips_amp_before_0dbfs']),
                         (True, False))
        self.assertEqual(weak['recommendations']['recommended_digital_trim_db'], 0)  # never a boost
        noisy = self.analyze(dac_dynamic_range_db=80, analog_pad_db=-6)
        trimmed = self.analyze(dac_dynamic_range_db=80, digital_trim_db=-6)
        self.assertEqual(trimmed['noise_floor']['hiss_risk'], 'moderate')
        # A pad lowers the noise of the DAC, a digital trim does not.
        self.assertAlmostEqual(trimmed['noise_floor']['idle_spl_1m_db'] - noisy['noise_floor']['idle_spl_1m_db'], 6, 5)

    def test_limits(self):
        for field, low, high in (('dac_max_vrms', 1e-6, 100), ('dac_max_dbu', -60, 40), ('digital_trim_db', -200, 0),
                                 ('limiter_ceiling_db', -200, 0), ('analog_pad_db', -200, 0), ('amp_gain_db', 0, 100),
                                 ('amp_input_sensitivity_vrms', 1e-6, 100)):
            self.outside('gain_staging.analyze', field, low, high)
        for field, high in (('dac_dynamic_range_db', 150), ('speaker_sensitivity_db_1w1m', 130),
                            ('speaker_impedance_ohm', 10000), ('distance_m', 1000)):
            for value in (0, -1, high + 1e-6, HUGE, *NOT_NUMBERS):
                self.invalid('gain_staging.analyze', **{field: value})
            self.analyze(**{field: high})
        for preset in ('tape_deck', '', 1, None):
            self.invalid('gain_staging.analyze', dac_preset=preset)
        self.invalid('gain_staging.analyze', topology='stereo')

    def test_levels_that_contradict_each_other(self):
        for vrms, dbu in ((2, 0), (1, 4), (math.sqrt(0.6), 0.02)):
            self.failure('invalid_request', 'gain_staging.analyze', dac_max_vrms=vrms, dac_max_dbu=dbu)

    def test_the_planner_checks_its_limits_too(self):
        with mock.patch('garage_audio.agent_harness._valid', return_value=True):
            for args in ({'digital_trim_db': 1}, {'limiter_ceiling_db': 0.1}, {'analog_pad_db': math.nan},
                         {'distance_m': 0}, {'dac_preset': 'tape_deck'}, {'amp_gain_db': True}):
                self.failure('invalid_request', 'gain_staging.analyze', **args)
            for args in ({'tweeter_hpf_hz': 799}, {'dac_channels': 19}, {'index_base': 2}, {'topology': 'mono'}):
                self.failure('invalid_request', 'gain_staging.matrix', **{**BIAMP, **args})

    def test_an_unsafe_result_is_not_returned(self):
        bugs = [lambda plan: plan.update(applied=True), lambda plan: plan['inputs'].update(applied=True),
                lambda plan: plan['noise_floor'].update(idle_spl_1m_db=math.nan)]
        bugs += [lambda plan, part=part, name=name, value=value: plan[part].update({name: value})
                 for part, name in (('inputs', 'digital_trim_db'), ('inputs', 'limiter_ceiling_db'),
                                    ('inputs', 'analog_pad_db'), ('recommendations', 'recommended_digital_trim_db'),
                                    ('recommendations', 'recommended_limiter_ceiling_db'))
                 for value in (0.1, math.nan)]
        for index, bug in enumerate(bugs):
            with self.subTest(bug=index), mock.patch.object(
                    gain_staging, 'analyze_gain_staging', broken(gain_staging.analyze_gain_staging, bug)):
                self.failure('safety_violation', 'gain_staging.analyze')


class Matrix(Staging):
    def test_every_topology(self):
        self.assertEqual(set(ROLES), set(gain_staging.TOPOLOGIES))
        self.assertEqual(self.matrix(), gain_staging.plan_channel_matrix())
        for topology, roles in ROLES.items():
            with self.subTest(topology):
                result = self.matrix(topology=topology, dac_channels=len(roles))
                self.assertEqual([channel['role'] for channel in result['channels']], roles)
                self.assertEqual([channel['dac_channel_0based'] for channel in result['channels']],
                                 list(range(len(roles))))
                self.audit_passes(result)
                if len(roles) > 2:
                    self.failure('invalid_request', 'gain_staging.matrix', topology=topology,
                                 dac_channels=len(roles) - 1)
                spare = self.matrix(topology=topology, dac_channels=18)
                self.assertIn('Not used and silent', ' '.join(spare['warnings']))

    def test_multi_zone(self):
        for count in range(2, 10):
            with self.subTest(count=count):
                result = self.matrix(topology='multi_zone', multi_zone_count=count, dac_channels=2 * count)
                self.assertEqual([channel['role'] for channel in result['channels']],
                                 [f'zone{zone}_{side}' for zone in range(1, count + 1) for side in ('left', 'right')])
                self.audit_passes(result)
        self.failure('invalid_request', 'gain_staging.matrix', topology='multi_zone', multi_zone_count=3,
                     dac_channels=5)
        for topology in ROLES:
            if topology != 'multi_zone':
                self.failure('invalid_request', 'gain_staging.matrix', topology=topology, dac_channels=8,
                             multi_zone_count=2)
        for value in (1, 10, 2.5, HUGE, *NOT_NUMBERS):
            self.invalid('gain_staging.matrix', topology='multi_zone', dac_channels=18, multi_zone_count=value)

    def test_channel_map(self):
        zero = {'left': 3, 'right': 2, 'sub': 0}
        args = {'topology': '2.1', 'dac_channels': 4}
        result = self.matrix(**args, channel_map=zero)
        self.assertEqual({channel['role']: channel['dac_channel_0based'] for channel in result['channels']}, zero)
        self.audit_passes(result)
        # Counted from 1 it is the same plan, which always counts from 0.
        one = {role: channel + 1 for role, channel in zero.items()}
        self.assertEqual(self.matrix(**args, channel_map=one, index_base=1), result)
        for base, bad in ((0, -1), (0, 4), (1, 0), (1, 5), (0, HUGE), (0, 1.0), *((0, value) for value in NOT_NUMBERS)):
            channels = {'left': base + 1, 'right': base + 2, 'sub': bad}
            self.failure('invalid_request', 'gain_staging.matrix', **args, channel_map=channels, index_base=base)
        for channels in ({**zero, 'sub': 3}, without(zero, 'sub'), {}, {**zero, 'centre': 1}, {**zero, 1: 1}):
            self.failure('invalid_request', 'gain_staging.matrix', **args, channel_map=channels)
        for channels in ([3, 2, 0], 'left', None, 1):
            self.invalid('gain_staging.matrix', **args, channel_map=channels)
        for base in (-1, 2, 0.5, *NOT_NUMBERS):
            self.invalid('gain_staging.matrix', **args, index_base=base)

    def test_trims(self):
        args = {'topology': 'biamp_2way_sub', 'dac_channels': 5}
        trims = {'tweeter_left': -4.5, 'sub': -3, 'woofer_right': -200, 'woofer_left': 0}
        result = self.matrix(**args, channel_trims_db=trims)
        self.assertEqual({channel['role']: channel['trim_db'] for channel in result['channels']},
                         {**trims, 'tweeter_right': 0})
        self.audit_passes(result)
        self.assertEqual(self.matrix(**args, channel_trims_db={}), self.matrix(**args))
        for trim in (0.01, 6, -200.1, HUGE, *NOT_NUMBERS):
            for role in ('sub', 'tweeter_left'):
                self.failure('invalid_request', 'gain_staging.matrix', **args, channel_trims_db={role: trim})
        self.failure('invalid_request', 'gain_staging.matrix', **args, channel_trims_db={'left': -1})
        for trims in ([-1], -1, 'sub', None):
            self.invalid('gain_staging.matrix', **args, channel_trims_db=trims)

    def test_tweeters_need_a_high_pass(self):
        self.outside('gain_staging.matrix', 'tweeter_hpf_hz', 800, 20000, **BIAMP)
        for frequency in (0, 80, 799.99, 20001):
            self.invalid('gain_staging.matrix', **BIAMP, tweeter_hpf_hz=frequency)
        stated = self.matrix(**BIAMP, tweeter_hpf_hz=2500)
        self.assertEqual((stated['tweeter_hpf_hz'], stated['tweeter_protection']['tweeter_channels']), (2500, [2, 3]))
        self.assertEqual(self.audit_passes(stated)['warnings'], [])
        self.assertIn('tweeter_hpf_hz', ' '.join(self.audit_passes(self.matrix(**BIAMP))['warnings']))
        self.assertIn('no use here', ' '.join(self.matrix(tweeter_hpf_hz=2500)['warnings']))

    def test_limits(self):
        for value in (1, 19, 2.5, HUGE, *NOT_NUMBERS):
            self.invalid('gain_staging.matrix', dac_channels=value)
        for value in ('5.1', '', 2.1, None):
            self.invalid('gain_staging.matrix', topology=value)
        self.invalid('gain_staging.matrix', digital_trim_db=-1)

    def test_an_unsafe_result_is_not_returned(self):
        def channel(index, **values):
            return lambda plan: plan['channels'][index].update(values)

        def mapping(plan):
            return next(iter(plan['camilladsp_preview']['mixers'].values()))['mapping']
        bugs = (lambda plan: plan.update(applied=True), lambda plan: plan['camilladsp_preview'].update(applied=True),
                channel(0, trim_db=0.1), channel(0, trim_db=math.nan), channel(0, sources=[{'channel': 0, 'gain': 1}]),
                lambda plan: mapping(plan)[0]['sources'][0].update(gain=3),
                lambda plan: mapping(plan)[4]['sources'][0].update(gain=-3),
                lambda plan: mapping(plan)[0].update(dest=1), channel(0, dac_channel_0based=1),
                channel(2, min_hpf_hz=799), channel(2, tweeter_protection_required=False),
                lambda plan: plan['tweeter_protection'].update(required=False),
                lambda plan: plan.update(tweeter_hpf_hz=100))
        for index, bug in enumerate(bugs):
            with self.subTest(bug=index), mock.patch.object(
                    gain_staging, 'plan_channel_matrix', broken(gain_staging.plan_channel_matrix, bug)):
                self.failure('safety_violation', 'gain_staging.matrix', topology='biamp_2way_sub', dac_channels=5)


class Audit(Staging):
    def setUp(self):
        super().setUp()
        self.analysis = self.analyze(analog_pad_db=-6)
        self.plan = self.matrix(topology='biamp_2way_sub', dac_channels=5, tweeter_hpf_hz=2500)

    def changed(self, change):
        plan = copy.deepcopy(self.plan)
        change(plan)
        return plan

    def test_results_of_the_other_operations_pass(self):
        for plan in (self.analysis, self.plan, {'analysis': self.analysis, 'matrix': self.plan}):
            self.audit_passes(plan)
        applicable = {check['name']: check['applicable'] for check in self.audit_passes(self.analysis)['checks']}
        self.assertEqual((applicable['amp_clipping'], applicable['tweeter_protection']), (True, False))

    def test_a_boost_fails(self):
        for value in (0.01, 6, HUGE, *NOT_NUMBERS):
            for name in ('digital_trim_db', 'limiter_ceiling_db', 'analog_pad_db'):
                plan = copy.deepcopy(self.analysis)
                plan['inputs'][name] = value
                self.audit_fails('zero_gain', plan)
                self.audit_fails('zero_gain', {'analysis': plan, 'matrix': self.plan})
            self.audit_fails('zero_gain', self.changed(lambda plan: plan['channels'][0].update(trim_db=value)))
            self.audit_fails('zero_gain', {**self.plan, 'channel_trims_db': {'sub': value}})

    def test_a_tweeter_without_protection_fails(self):
        for value in (799.99, 80, 0, -1, *NOT_NUMBERS):
            self.audit_fails('tweeter_protection', self.changed(
                lambda plan: plan['channels'][2].update(min_hpf_hz=value)))
            self.audit_fails('tweeter_protection', self.changed(
                lambda plan: plan['tweeter_protection'].update(min_hpf_hz=value)))
            if value is not None:  # not stated is only a warning
                self.audit_fails('tweeter_protection', {**self.plan, 'tweeter_hpf_hz': value})
        self.audit_fails('tweeter_protection', self.changed(
            lambda plan: plan['channels'][2].update(tweeter_protection_required=False)))
        # Its role is enough, whatever the plan says.
        self.audit_fails('tweeter_protection', self.changed(
            lambda plan: plan['channels'][2].update(is_tweeter=False, min_hpf_hz=None)))

    def test_a_sum_that_can_clip_fails(self):
        def mixer_gain(plan, *gains):
            mixer, = plan['camilladsp_preview']['mixers'].values()
            for source, gain in zip(mixer['mapping'][4]['sources'], gains):
                source['gain'] = gain
        for gains in ((-3, -3), (-3,), (-5.9, -5.9), (0, -200)):
            self.audit_fails('mono_sum', self.changed(lambda plan: mixer_gain(plan, *gains)))
            self.audit_fails('mono_sum', self.changed(lambda plan: [
                source.update(gain=gain) for source, gain in zip(plan['channels'][4]['sources'], gains)]))
        self.audit_passes(self.changed(lambda plan: mixer_gain(plan, -6.0206, -6.0206)))
        self.audit_passes(self.changed(lambda plan: mixer_gain(plan, -12, -12)))

    def test_applied_fails(self):
        for value in (True, 1, 'false', None, 0):
            self.audit_fails('not_applied', {**self.analysis, 'applied': value})
            self.audit_fails('not_applied', {**self.plan, 'applied': value})
            self.audit_fails('not_applied', self.changed(
                lambda plan: plan['camilladsp_preview'].update(applied=value)))
        self.audit_fails('not_applied', without(self.plan, 'applied'))

    def test_clipping_is_worked_out_again(self):
        clipping = self.analyze()
        self.audit_fails('amp_clipping', clipping)
        clipping['amp_interface']['clips_amp_before_0dbfs'] = False
        self.audit_fails('amp_clipping', clipping)

    def test_channels_that_do_not_fit_fail(self):
        for channel in (0, 5, -1, *NOT_NUMBERS):
            self.audit_fails('channel_assignment', self.changed(
                lambda plan: plan['channels'][1].update(dac_channel_0based=channel)))
        self.audit_fails('channel_assignment', {**self.plan, 'dac_channels': 19})
        self.audit_fails('structure', {**self.plan, 'topology': 'stereo'})

    def test_odd_plans_are_a_result(self):
        deep = {}
        for _ in range(100):
            deep = {'plan': deep}
        for plan in ({}, {'analysis': None}, {'matrix': []}, {'analysis': {}, 'matrix': {}}, {'channels': 'x'},
                     {'channels': [None, 1]}, {'inputs': 5}, {'camilladsp_preview': {'mixers': {'m': None}}},
                     {'topology': []}, {'note': math.nan}, {'note': HUGE}, {1: 2}, deep,
                     {**self.plan, 'tweeter_protection': 1}, {**self.plan, 'channels': [{'sources': [{}]}]}):
            with self.subTest(plan=str(plan)[:200]):
                report = self.run_op('gain_staging.audit', plan=plan)
                self.assertEqual(report['status'], 'fail')
                self.assertTrue(report['violations'])
        for value in (None, [], 'plan', 1, True):
            self.invalid('gain_staging.audit', plan=value)


class Calibration(Case):
    def check(self, verdict, **args):
        report = self.run_op('mic_check.calibration', **args)
        self.assertEqual((report['verdict'], report['ok']), (verdict, verdict != 'fail'), report)
        self.assertEqual((bool(report['violations']), bool(report['warnings']) or verdict != 'warn'),
                         (verdict == 'fail', True))
        return report

    def test_a_good_calibration(self):
        report = self.check('pass', calibration_text=calibration(), expected_orientation='0deg')
        self.assertEqual(set(statuses(report).values()), {'pass'})
        summary = report['summary']
        self.assertEqual([summary[name] for name in ('row_count', 'freq_min_hz', 'freq_max_hz', 'sens_factor_db',
                                                     'detected_orientation')], [31, 20, 20000, -1.5, '0deg'])
        # What is not in the file is skipped, not passed.
        report = self.check('pass', calibration_text=calibration(header=''))
        self.assertEqual([name for name, status in statuses(report).items() if status == 'skipped'],
                         ['sens_factor', 'orientation'])

    def test_points(self):
        expected = self.check('pass', points=POINTS)
        self.assertEqual(expected['summary']['row_count'], 31)
        for points in ([[*row, 10] for row in POINTS],
                       [{'freq_hz': freq, 'offset_db': offset} for freq, offset in POINTS],
                       [{'freq_hz': freq, 'offset_db': offset, 'phase_deg': None} for freq, offset in POINTS],
                       [{'freq_hz': freq, 'offset_db': offset, 'phase_deg': 5} for freq, offset in POINTS]):
            self.assertEqual(self.check('pass', points=points), expected)
        report = self.check('warn', points=POINTS, expected_orientation='0deg')  # points have no heading
        self.assertEqual(statuses(report)['orientation'], 'warn')

    def test_orientation(self):
        for header, orientation in (('* 0 deg\n', '0deg'), ('* 90 deg\n', '90deg')):
            for expected in ('0deg', '90deg'):
                with self.subTest(header=header, expected=expected):
                    report = self.check('pass' if expected == orientation else 'fail', expected_orientation=expected,
                                        calibration_text=calibration(header=header))
                    self.assertEqual(report['summary']['detected_orientation'], orientation)
        self.check('warn', calibration_text=calibration(header=''), expected_orientation='90deg')
        for value in ('45deg', '', 0, 90, None):
            self.invalid('mic_check.calibration', calibration_text=calibration(), expected_orientation=value)

    def test_implausible_calibrations(self):
        def shifted(level):
            return [[freq, level] for freq, _ in POINTS]

        def jump(level):
            return [*shifted(0)[:-1], [20000, level]]
        for verdict, check, points in (
                ('fail', 'row_count', []), ('fail', 'row_count', POINTS[::4]), ('warn', 'row_count', POINTS[::2]),
                ('fail', 'monotonic', [POINTS[1], POINTS[0], *POINTS[2:]]),
                ('fail', 'monotonic', [POINTS[0], *POINTS]), ('fail', 'monotonic', [[0, 0], *POINTS]),
                ('warn', 'offset_bounds', shifted(16)), ('fail', 'offset_bounds', shifted(-26)),
                ('warn', 'offset_steps', jump(4)), ('fail', 'offset_steps', jump(-7)),
                ('warn', 'coverage_low', [[22, 0], *POINTS[1:]]), ('fail', 'coverage_low', POINTS[2:]),
                ('warn', 'coverage_high', [*POINTS[:-1], [19000, 0]]), ('fail', 'coverage_high', POINTS[:-1])):
            with self.subTest(check=check, verdict=verdict):
                self.assertEqual(statuses(self.check(verdict, points=points))[check], verdict)
                if points:
                    text = calibration(points)
                    self.assertEqual(statuses(self.check(verdict, calibration_text=text))[check], verdict)
        for row in ('100 nan', '100 inf', '100', '100 1 2 3', '100,5 1,5'):
            with self.subTest(row=row):
                report = self.check('fail', calibration_text=calibration() + row + '\n')
                self.assertEqual(statuses(report)['row_format'], 'fail')
        for level, verdict in ((15, 'pass'), (20, 'warn'), (31, 'fail')):
            self.check(verdict, calibration_text=calibration(header=f'Sens Factor = {level}dB\n'))

    def test_a_path_is_only_text(self):
        good = self.temporary / 'synthetic.txt'
        good.write_text(calibration())
        self.check('pass', calibration_text=good.read_text())
        for path in (str(good), f'file://{good}', '/etc/hostname', '../synthetic.txt', ''):
            patches = [mock.patch.object(owner, name, side_effect=AssertionError('No file may be opened'))
                       for owner, name in ((builtins, 'open'), (io, 'open'), (os, 'open'), (Path, 'open'),
                                           (Path, 'read_text'), (Path, 'read_bytes'))]
            calls = {'mic_check.calibration': {'calibration_text': path},
                     'mic_check.session': {'calibration_text': path, 'sweeps': [SWEEP, SWEEP]}}
            for operation, args in calls.items():
                with self.subTest(operation=operation, path=path):
                    opened = [patch.start() for patch in patches]
                    try:
                        result = self.store.execute(operation, args, None)
                    finally:
                        for patch in reversed(patches):
                            patch.stop()
                    for function in opened:
                        function.assert_not_called()
                    self.assertEqual(self.run_op(operation, **args), result)
                    if operation == 'mic_check.session':
                        self.assertEqual((result['calibration_verdict'], result['ready_for_peq']), ('fail', False))
                    else:
                        self.assertEqual((result['verdict'], result['summary']['row_count']), ('fail', 0))

    def test_exactly_one_calibration(self):
        self.failure('invalid_request', 'mic_check.calibration')
        self.failure('invalid_request', 'mic_check.calibration', expected_orientation='0deg')
        self.failure('invalid_request', 'mic_check.calibration', calibration_text=calibration(), points=POINTS)
        self.failure('invalid_request', 'mic_check.calibration', calibration_text='', points=[])

    def test_text_that_is_too_long(self):
        def padded(size):
            return calibration() + '\n' * (size - len(calibration()))
        comment = '*' * MAX_CALIBRATION_LINE
        self.assertEqual((MAX_CALIBRATION_CHARS, MAX_CALIBRATION_LINE), (262144, 256))
        self.check('pass', calibration_text=padded(MAX_CALIBRATION_CHARS))
        self.check('pass', calibration_text=calibration(header=comment + '\n'))
        for text in (padded(MAX_CALIBRATION_CHARS + 1), calibration(header=comment + '*\n'),
                     calibration() + comment + '*'):
            self.failure('invalid_request', 'mic_check.calibration', calibration_text=text)
            self.failure('invalid_request', 'mic_check.session', calibration_text=text, sweeps=[SWEEP, SWEEP])

    def test_bad_points(self):
        for row in ([], [100], [100, 0, 0, 0], {}, {'freq_hz': 100}, {'offset_db': 0}, [1e7, 0],
                    {'freq_hz': 100, 'offset_db': HUGE},
                    *({'freq_hz': 100, 'offset_db': value} for value in NOT_NUMBERS),
                    *({'freq_hz': value, 'offset_db': 0} for value in NOT_NUMBERS),
                    {'freq_hz': 100, 'offset_db': 0, 'phase_deg': 'x'}):
            self.failure('invalid_request', 'mic_check.calibration', points=[*POINTS, row])
        for points in ({}, 'points', None, 1, [1], ['100 0'], [None], [['100', 0]], [[True, 0]], [[100, HUGE]]):
            self.invalid('mic_check.calibration', points=points)
        for text in (None, 1, [], {}, '\0'):
            self.invalid('mic_check.calibration', calibration_text=text)


class Sweep(Case):
    def check(self, verdict, check=None, **changes):
        with self.subTest(verdict=verdict, changes=changes):
            report = self.run_op('mic_check.sweep', sweep=sweep(**changes))
            self.assertEqual((report['verdict'], report['ok']), (verdict, verdict != 'fail'), report['checks'])
            if check:
                self.assertEqual(statuses(report)[check], verdict)
                self.assertTrue(report['recommendations'])
            return report

    def test_a_good_sweep(self):
        report = self.check('pass')
        self.assertEqual((report['safety_violation'], report['label']), (False, 'left'))
        self.assertEqual((report['violations'], report['warnings'], report['recommendations']), ([], [], []))
        self.assertEqual(report['metrics']['broadband_snr_db'], 48)
        self.assertEqual(report['band_snr_db'], {'bass': 40, 'mid': 40})
        self.assertEqual(report['metrics']['band_level_db'], {'bass': -20, 'mid': -18})
        # Only the two levels: what was not measured is skipped, not passed.
        report = self.run_op('mic_check.sweep', sweep=without(plain(), 'noise_floor_dbfs'))
        self.assertEqual({name for name, status in statuses(report).items() if status == 'skipped'},
                         {'snr', 'loopback_drift', 'timing_jitter', 'thd'})

    def test_playback_above_the_ceiling(self):
        for level in (-60, -12.0):
            self.assertIs(self.check('pass', playback_level_dbfs=level)['safety_violation'], False)
        for level in (-11.999999, -11, 0, 6):
            self.assertIs(self.check('fail', 'playback_level', playback_level_dbfs=level)['safety_violation'], True)

    def test_levels(self):
        for peak, verdict in ((-3.1, 'pass'), (-3, 'warn'), (-0.5, 'fail'), (0, 'fail'), (1, 'fail')):
            self.check(verdict, None if verdict == 'pass' else 'input_overload', peak_input_dbfs=peak)
        for peak, verdict in ((-35, 'pass'), (-36, 'warn'), (-45, 'warn'), (-46, 'fail')):
            self.check(verdict, None if verdict == 'pass' else 'input_level', peak_input_dbfs=peak,
                       noise_floor_dbfs=-100)

    def test_noise_timing_and_distortion(self):
        for noise, verdict in ((-37, 'pass'), (-36, 'warn'), (-27, 'warn'), (-26, 'fail')):
            self.check(verdict, None if verdict == 'pass' else 'snr_broadband', noise_floor_dbfs=noise)
        for band in ('sub_bass', 'bass', 'mid', 'treble'):
            self.check('fail', f'snr_{band}', bands={band: {'signal_db': -20, 'noise_db': -30}})
            self.check('warn', f'snr_{band}', bands={band: {'snr_db': 20}})
        # Of two ratios of one band, the worse one counts.
        self.check('fail', 'snr_mid', bands={'mid': {'signal_db': -20, 'noise_db': -30, 'snr_db': 60}})
        for sign in (1, -1):
            for field, check in (('loopback_drift_ms', 'loopback_drift'), ('timing_jitter_ms', 'timing_jitter')):
                self.check('pass', **{field: sign * 0.5})
                self.check('warn', check, **{field: sign * 2})
                self.check('fail', check, **{field: sign * 2.1})
        self.check('warn', 'thd', thd_pct=5)
        self.check('fail', 'thd', thd_pct=5.1)

    def test_unusable_sweeps(self):
        bad = [{}, *(without(SWEEP, key) for key in ('playback_level_dbfs', 'peak_input_dbfs'))]
        for key in ('playback_level_dbfs', 'peak_input_dbfs', 'noise_floor_dbfs', 'loopback_drift_ms',
                    'timing_jitter_ms', 'thd_pct'):
            required = key in ('playback_level_dbfs', 'peak_input_dbfs')
            bad += [sweep(**{key: value}) for value in (*NOT_NUMBERS, HUGE, {}) if required or value is not None]
        bad += [sweep(thd_pct=-1), sweep(label='x' * 65), sweep(label='a\nb'), sweep(label=[])]
        bad += [sweep(bands=bands) for bands in (
            [], 'mid', {'ultrasonic': {'snr_db': 40}}, {'mid': 40}, {'mid': {}}, {'mid': {'signal_db': -20}},
            {'mid': {'noise_db': -60}}, {'mid': {'snr_db': True}}, {'mid': {'level_db': math.nan}})]
        for item in bad:
            self.failure('invalid_request', 'mic_check.sweep', sweep=item)
            self.failure('invalid_request', 'mic_check.session', sweeps=[SWEEP, item])
        for value in (None, [], [SWEEP], 'sweep', 1, True):
            self.invalid('mic_check.sweep', sweep=value)


class Session(Case):
    def check(self, verdict, sweeps, **args):
        report = self.run_op('mic_check.session', sweeps=sweeps, **args)
        self.assertEqual((report['verdict'], report['ok']), (verdict, verdict != 'fail'), report['violations'])
        self.assertEqual(report['ready_for_peq'], verdict != 'fail')
        self.assertEqual((report['sweep_count'], len(report['sweep_reports'])), (len(sweeps), len(sweeps)))
        self.assertTrue(all(item['applied'] is False for item in report['sweep_reports']))
        return report

    def test_sweeps_that_agree(self):
        report = self.check('pass', [sweep(label=name) for name in ('one', 'two', 'three')])
        self.assertEqual((report['safety_violation'], report['outlier_sweeps'], report['calibration_verdict']),
                         (False, [], None))
        self.assertEqual({band: entry['std_dev_db'] for band, entry in report['repeatability'].items()},
                         {'bass': 0, 'mid': 0})
        self.assertEqual(report['sweep_reports'][1], self.run_op('mic_check.sweep', sweep=sweep(label='two')))
        self.assertEqual(self.check('pass', [plain(-12), plain(-12.5)])['repeatability']['broadband']['median_db'],
                         -12.25)
        self.check('pass', [SWEEP] * 16)

    def test_an_outlier(self):
        report = self.check('fail', [plain(-12), plain(-12.2), plain(-20, label='moved'), plain(-12.1)])
        outlier, = report['outlier_sweeps']
        self.assertEqual((outlier['index'], outlier['label'], outlier['band'], outlier['status']),
                         (2, 'moved', 'broadband', 'fail'))
        self.assertAlmostEqual(outlier['deviation_db'], -20 + 12.15, 5)
        self.assertEqual(report['repeatability']['broadband']['status'], 'fail')
        # In one band only, although every peak is the same.
        quiet = sweep(bands={**BANDS, 'mid': {'snr_db': 40, 'level_db': -30}})
        report = self.check('fail', [SWEEP, SWEEP, quiet])
        self.assertEqual([(entry['index'], entry['band']) for entry in report['outlier_sweeps']], [(2, 'mid')])
        report = self.check('warn', [plain(-12), plain(-12), plain(-14)])
        self.assertEqual([entry['status'] for entry in report['outlier_sweeps']], ['warn'])

    def test_a_sweep_above_the_ceiling(self):
        for position in range(3):
            sweeps = [SWEEP] * 3
            sweeps[position] = sweep(playback_level_dbfs=-11.9)
            report = self.check('fail', sweeps)
            self.assertEqual((report['safety_violation'], report['ready_for_peq']), (True, False))
            self.assertEqual([item['safety_violation'] for item in report['sweep_reports']],
                             [index == position for index in range(3)])
        self.assertIs(self.check('pass', [sweep(playback_level_dbfs=-12.0)] * 2)['safety_violation'], False)

    def test_a_calibration(self):
        for verdict, text in (('pass', calibration()), ('warn', calibration(POINTS[::2])),
                              ('fail', calibration(POINTS[:5])), ('fail', '')):
            with self.subTest(verdict=verdict, size=len(text)):
                inline = self.check(verdict, [SWEEP, SWEEP], calibration_text=text)
                self.assertEqual(inline['calibration_verdict'], verdict)
                given = self.run_op('mic_check.calibration', calibration_text=text)
                self.assertEqual(self.check(verdict, [SWEEP, SWEEP], calibration_report=given), inline)
                for finding in given['violations']:
                    self.assertIn(f'Calibration: {finding}', inline['violations'])
        report = self.run_op('mic_check.calibration', calibration_text=calibration())
        self.check('fail', [SWEEP, SWEEP], calibration_report={**report, 'ok': False})
        self.failure('invalid_request', 'mic_check.session', sweeps=[SWEEP, SWEEP], calibration_text=calibration(),
                     calibration_report=report)
        for bad in ({}, {'verdict': 'good'}, {'verdict': []}, {'verdict': 'warn', 'warnings': 'x'},
                    {'verdict': 'fail', 'violations': [1]}):
            self.failure('invalid_request', 'mic_check.session', sweeps=[SWEEP, SWEEP], calibration_report=bad)
        for args in ({'calibration_report': 'pass'}, {'calibration_report': None}, {'calibration_report': []},
                     {'calibration_text': None}, {'calibration_text': 1}, {'points': POINTS},
                     {'expected_orientation': '0deg'}):
            self.invalid('mic_check.session', sweeps=[SWEEP, SWEEP], **args)

    def test_the_number_of_sweeps(self):
        for sweeps in ([], [SWEEP], [SWEEP] * 17, SWEEP, None, 'sweeps', [SWEEP, None], [SWEEP, 1], [SWEEP, []]):
            self.invalid('mic_check.session', sweeps=sweeps)


class BuggyMicChecks(Case):
    def test_an_applied_result_is_not_returned(self):
        for operation, function in (('mic_check.calibration', 'audit_calibration_file'),
                                    ('mic_check.sweep', 'audit_sweep_quality'),
                                    ('mic_check.session', 'audit_measurement_session')):
            for value in (True, 1, None, 'false'):
                with self.subTest(operation=operation, applied=value), mock.patch.object(
                        measurement_qa, function,
                        broken(getattr(measurement_qa, function), lambda report: report.update(applied=value))):
                    self.failure('safety_violation', operation, **ARGUMENTS[operation])


if __name__ == '__main__':
    unittest.main()
