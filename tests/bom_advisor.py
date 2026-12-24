"""The BOM advisor: signal-chain compatibility, budget, fail-closed validation, the audit and its documentation.

Synthetic only: nothing here opens a sound device or a network socket, and all hardware is made up. Run it with
PYTHONPATH=. python3 -B tests/bom_advisor.py.
"""
import ast
import contextlib
import copy
import io
import json
import math
import re
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import bom_advisor as bom
from garage_audio import cli
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

MODULE, PAGE = ROOT / 'garage_audio/bom_advisor.py', ROOT / 'docs/bom-advisor.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400, -10 ** 400)
NOT_COUNTS = (*NOT_NUMBERS, 2.0, 2.5)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {}, {1: 2})

# Typed in here on its own: channels and speakers of each topology.
LAYOUTS = {
    '2.0': (2, ('main', 'main')),
    '2.1': (3, ('main', 'main', 'sub')),
    'biamp': (4, ('woofer', 'woofer', 'tweeter', 'tweeter')),
    'biamp_sub': (5, ('woofer', 'woofer', 'tweeter', 'tweeter', 'sub')),
}
BIAMP = ('biamp', 'biamp_sub')
CHAIN_CHECKS = ['dac_channels', 'amp_channels', 'speaker_roles', 'load_impedance', 'power_match', 'sample_rate',
                'input_level', 'connection_type', 'interconnect_length', 'speaker_cable', 'tweeter_protection',
                'spl_headroom', 'measurement_mic', 'electrical_safety']
BUDGET_CHECKS = ['budget', 'essential_categories', 'measurement', 'tweeter_protection', 'allocation']


def amp(channels=2, **changes):
    return {'name': 'Amplifier', 'channels': channels, 'rated_watts_8ohm': 60, 'rated_watts_4ohm': 100,
            'min_load_ohm': 4, 'input_sensitivity_vrms': 1.0, 'input_type': 'balanced', **changes}


def speaker(role='main', **changes):
    return {'name': f'A {role}', 'role': role, 'nominal_ohm': 8, 'rms_watts': 60, 'sensitivity_db_1w1m': 90,
            **changes}


def chain(topology='2.0', dac=None, cables=None, extras=None, **changes):
    """A payload without any trouble. ``dac``, ``cables`` and ``extras`` change single fields."""
    channels, roles = LAYOUTS[topology]
    accessories = {'measurement_mic': True, 'gfci_circuit': True}
    if topology in BIAMP:
        accessories['tweeter_protection_cap_uf'] = 20
    return {'topology': topology,
            'dac': {'channels': channels, 'output_type': 'balanced', 'max_output_vrms': 2.0,
                    'sample_rate_hz': 48000, **(dac or {})},
            'amps': [amp(channels)], 'speakers': [speaker(role) for role in roles],
            'cables': {'interconnect_length_m': 1, 'interconnect_type': 'balanced', 'speaker_run_m': 5,
                       'speaker_awg': 14, **(cables or {})},
            'bringup_accessories': {**accessories, **(extras or {})}, 'distance_m': 3, 'f_protect_hz': 1000,
            **changes}


def item(category, cost, name=None, **changes):
    return {'category': category, 'name': name or f'Some {category}', 'qty': 1, 'unit_price_usd': cost, **changes}


def shopping(*more, topology='2.0', budget_usd=1000, without=(), **changes):
    """A list of 800 without any trouble for a topology without tweeters of its own."""
    items = [item('host_dac', 120), item('amplification', 200), item('speakers', 350), item('cables_wiring', 50),
             item('measurement_calibration', 80)]
    return {'items': [part for part in items if part['category'] not in without] + list(more),
            'budget_usd': budget_usd, 'topology': topology, **changes}


def check(report, name):
    return next(row for row in report['checks'] if row['name'] == name)


def plan(payload, kind='signal_chain'):
    return {'kind': kind, 'inputs': payload, 'result': bom._EVALUATORS[kind](payload)}


def payloads():
    """(kind, payload) of good and bad plans."""
    for topology in LAYOUTS:
        yield 'signal_chain', chain(topology)
        yield 'signal_chain', chain(topology, dac={'channels': 1})
        yield 'bom_budget', shopping(topology=topology)
    yield 'signal_chain', chain('biamp', extras={'tweeter_protection_cap_uf': None})
    yield 'signal_chain', chain(amps=[amp(1)])
    yield 'signal_chain', chain(speakers=[speaker('tweeter', nominal_ohm=2)] * 32, amps=[amp(1)] * 16)
    yield 'signal_chain', {key: chain()[key] for key in ('topology', 'dac', 'amps', 'speakers')}
    yield 'signal_chain', chain(dac={'output_type': 'unbalanced', 'max_output_vrms': 0.1, 'sample_rate_hz': 22050},
                                cables={'interconnect_length_m': 50, 'speaker_run_m': 100, 'speaker_awg': 24})
    yield 'bom_budget', shopping(budget_usd=100)
    yield 'bom_budget', shopping(item('acoustic_treatment', 300, required=False))
    yield 'bom_budget', shopping(without=('speakers', 'measurement_calibration'))
    yield 'bom_budget', {'items': [item('speakers', 0)], 'budget_usd': 1, 'topology': 'biamp'}
    yield 'bom_budget', shopping(*[item('host_dac', 0.1, 'x' * 64, required=False)] * 95)


class Base(unittest.TestCase):
    def status(self, report, name, expected):
        self.assertEqual(check(report, name)['status'], expected, check(report, name)['reason'])

    def refused(self, function, payload, code=None):
        with self.assertRaises(bom.BomAdvisorError) as caught:
            function(payload)
        self.assertEqual(bom.error_payload(caught.exception),
                         {'code': caught.exception.code, 'message': str(caught.exception)})
        if code:
            self.assertEqual(caught.exception.code, code)
        return str(caught.exception)


class Reports(Base):
    def test_every_report_is_read_only_json_and_consistent(self):
        for kind, payload in payloads():
            with self.subTest(kind=kind, payload=str(payload)[:120]):
                before = copy.deepcopy(payload)
                made = plan(payload, kind)
                kept = copy.deepcopy(made)
                for report in (made['result'], bom.audit_bom_plan(made)):
                    self.assertIs(report['applied'], False)
                    self.assertIs(report['live_sound_changed'], False)
                    self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
                    statuses = {row['status'] for row in report['checks']}
                    self.assertEqual(report['status'], next((s for s in ('fail', 'warn') if s in statuses), 'pass'))
                    self.assertIs(report['ok'], report['status'] != 'fail')
                    self.assertEqual(bool(report['violations']), 'fail' in statuses)
                    self.assertIn('Read-only', report['safety_note'])
                self.assertEqual(payload, before)
                self.assertEqual(made, kept)
                self.assertEqual([row['name'] for row in made['result']['checks']],
                                 CHAIN_CHECKS if kind == 'signal_chain' else BUDGET_CHECKS)

    def test_the_same_input_gives_the_same_report(self):
        for kind, payload in payloads():
            self.assertEqual(plan(payload, kind), plan(copy.deepcopy(payload), kind))

    def test_the_report_does_not_share_objects_with_the_input(self):
        payload = chain()
        report = bom.validate_signal_chain(payload)
        report['inputs']['dac']['channels'] = 99
        report['inputs']['amps'].clear()
        self.assertEqual(payload, chain())

    def test_normalised_inputs_give_the_same_report(self):
        for kind, payload in payloads():
            report = bom._EVALUATORS[kind](payload)
            self.assertEqual(bom._EVALUATORS[kind](report['inputs']), report)

    def test_the_module_is_pure_standard_library(self):
        tree = ast.parse(MODULE.read_text())
        names = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
        self.assertEqual(sorted(names), ['math', 're'])
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)])
        calls = {node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name)}
        self.assertFalse(calls & {'open', 'exec', 'eval', '__import__', 'print', 'input'})


class Channels(Base):
    def test_a_good_chain_passes_in_every_topology(self):
        for topology, (channels, roles) in LAYOUTS.items():
            with self.subTest(topology):
                report = bom.validate_signal_chain(chain(topology))
                self.assertEqual((report['status'], report['warnings'], report['violations']), ('pass', [], []))
                self.assertIs(report['compatible'], True)
                self.assertEqual((report['required_channels'], report['dac_channels'], report['amp_channels']),
                                 (channels,) * 3)
                self.assertEqual([row['role'] for row in report['speakers']], list(roles))

    def test_too_few_dac_channels_fail(self):
        for topology, (channels, _) in LAYOUTS.items():
            for have in range(1, channels):
                report = bom.validate_signal_chain(chain(topology, dac={'channels': have}))
                self.status(report, 'dac_channels', 'fail')
                self.status(report, 'amp_channels', 'pass')
                self.assertIs(report['compatible'], False)
                self.assertTrue(any(f'at least {channels} output' in line for line in report['recommendations']))

    def test_too_few_amplifier_channels_fail(self):
        for topology, (channels, _) in LAYOUTS.items():
            report = bom.validate_signal_chain(chain(topology, amps=[amp(channels - 1)]))
            self.status(report, 'amp_channels', 'fail')
            self.status(report, 'dac_channels', 'pass')
            self.assertIs(report['compatible'], False)
            self.assertIsNone(report['speakers'][-1]['amp_index'])
            self.assertIsNone(report['speakers'][-1]['max_spl_db'])

    def test_spare_channels_are_fine(self):
        for topology in LAYOUTS:
            report = bom.validate_signal_chain(chain(topology, dac={'channels': 8}, amps=[amp(8)]))
            self.assertEqual(report['status'], 'pass')

    def test_channels_of_several_amplifiers_add_up(self):
        report = bom.validate_signal_chain(chain('biamp_sub', amps=[amp(2), amp(2), amp(1)]))
        self.assertEqual(report['amp_channels'], 5)
        self.assertEqual([row['amp_index'] for row in report['speakers']], [0, 0, 1, 1, 2])
        self.assertEqual(report['status'], 'pass')

    def test_speakers_are_assigned_by_role_and_not_by_place_in_the_list(self):
        roles = ('woofer', 'tweeter', 'woofer', 'tweeter')
        report = bom.validate_signal_chain(chain('biamp', speakers=[speaker(role) for role in roles],
                                                 amps=[amp(name='Low'), amp(name='High')]))
        self.assertEqual([row['amp_name'] for row in report['speakers']], ['Low', 'High', 'Low', 'High'])

    def test_a_missing_role_fails(self):
        for topology, (_, roles) in LAYOUTS.items():
            for gone in set(roles):
                left = [speaker(role) for role in roles if role != gone] or [speaker('sub')]
                with self.subTest(topology=topology, gone=gone):
                    report = bom.validate_signal_chain(chain(topology, speakers=left))
                    self.status(report, 'speaker_roles', 'fail')
                    self.assertIs(report['compatible'], False)
                    self.assertTrue(any(f'the role {gone}' in line for line in report['violations']))

    def test_a_single_speaker_of_a_pair_and_a_foreign_role_warn(self):
        for speakers in ([speaker()], [speaker(), speaker(), speaker('sub')]):
            report = bom.validate_signal_chain(chain(speakers=speakers, amps=[amp(4)]))
            self.status(report, 'speaker_roles', 'warn')
            self.assertIs(report['compatible'], True)


class LoadAndPower(Base):
    def test_a_speaker_below_the_minimum_load_fails(self):
        for ohm, minimum, ok in ((4, 8, False), (3.99, 4, False), (4, 4, True), (8, 8, True), (6, 4, True),
                                 (2, 4, False), (2, 2, True)):
            with self.subTest(ohm=ohm, minimum=minimum):
                report = bom.validate_signal_chain(chain(speakers=[speaker(), speaker(nominal_ohm=ohm)],
                                                         amps=[amp(min_load_ohm=minimum)]))
                self.status(report, 'load_impedance', 'pass' if ok else 'fail')
                self.assertIs(report['speakers'][1]['load_ok'], ok)
                self.assertIs(report['compatible'], ok)

    def test_only_the_amplifier_of_the_speaker_counts(self):
        speakers = [speaker(), speaker(), speaker('sub', nominal_ohm=4)]
        for minimums, status in (((8, 4), 'pass'), ((4, 8), 'fail')):
            amps = [amp(channels, min_load_ohm=ohm) for channels, ohm in zip((2, 1), minimums)]
            self.status(bom.validate_signal_chain(chain('2.1', speakers=speakers, amps=amps)), 'load_impedance', status)

    def test_the_power_over_impedance(self):
        for ohm, watts in ((8, 60), (4, 100), (16, 30), (32, 15), (6, 60 + 40 / 3), (5, 60 + 40 * 0.6), (3, 100)):
            report = bom.validate_signal_chain(chain(speakers=[speaker(nominal_ohm=ohm)] * 2,
                                                     amps=[amp(min_load_ohm=2)]))
            self.assertAlmostEqual(report['speakers'][0]['amp_watts'], watts, 5)

    def test_a_strong_or_weak_amplifier_warns(self):
        for rms, status in ((20, 'warn'), (30, 'pass'), (60, 'pass'), (120, 'pass'), (150, 'warn')):
            report = bom.validate_signal_chain(chain(speakers=[speaker(rms_watts=rms)] * 2))
            self.status(report, 'power_match', status)
            self.assertAlmostEqual(report['speakers'][0]['power_ratio'], 60 / rms, 5)
            self.assertEqual(report['speakers'][0]['usable_watts'], min(60, rms))


class LineLevel(Base):
    def test_the_length_of_an_unbalanced_interconnect(self):
        for length, unbalanced in ((0, 'pass'), (3, 'pass'), (3.01, 'warn'), (10, 'warn')):
            for kind, status in (('unbalanced', unbalanced), ('balanced', 'pass')):
                report = bom.validate_signal_chain(chain(cables={'interconnect_length_m': length,
                                                                 'interconnect_type': kind}))
                self.status(report, 'interconnect_length', status)
                self.assertIs(report['interconnect_balanced'], kind == 'balanced')

    def test_a_balanced_cable_on_unbalanced_gear_is_not_balanced(self):
        for source, target in (('unbalanced', 'unbalanced'), ('balanced', 'unbalanced'), ('unbalanced', 'balanced')):
            report = bom.validate_signal_chain(chain(dac={'output_type': source}, amps=[amp(input_type=target)],
                                                     cables={'interconnect_length_m': 5}))
            self.assertIs(report['interconnect_balanced'], False)
            self.status(report, 'interconnect_length', 'warn')

    def test_the_default_cable_follows_the_gear(self):
        for kind in ('balanced', 'unbalanced'):
            report = bom.validate_signal_chain(chain(dac={'output_type': kind}, amps=[amp(input_type=kind)],
                                                     cables={'interconnect_type': None}))
            self.assertEqual(report['inputs']['cables']['interconnect_type'], kind)

    def test_a_low_dac_level_warns_and_a_very_low_one_fails(self):
        for volts, status in ((2, 'pass'), (1, 'pass'), (0.8, 'pass'), (0.79, 'warn'), (0.5, 'warn'), (0.49, 'fail'),
                              (0.1, 'fail')):
            with self.subTest(volts):
                report = bom.validate_signal_chain(chain(dac={'max_output_vrms': volts}))
                self.status(report, 'input_level', status)
                self.assertIs(report['compatible'], status != 'fail')
                self.assertAlmostEqual(report['amps'][0]['level_ratio'], volts, 6)
                self.assertAlmostEqual(report['amps'][0]['level_margin_db'], 20 * math.log10(volts), 5)

    def test_the_level_is_checked_for_every_amplifier(self):
        report = bom.validate_signal_chain(chain('2.1', amps=[amp(), amp(1, name='Deaf', input_sensitivity_vrms=3)]))
        self.status(report, 'input_level', 'warn')
        self.assertEqual(len(report['warnings']), 1)
        self.assertIn('Deaf', report['warnings'][0])

    def test_an_adapter_warns(self):
        for source in bom.CONNECTIONS:
            for target in bom.CONNECTIONS:
                report = bom.validate_signal_chain(chain(dac={'output_type': source}, amps=[amp(input_type=target)]))
                same = source == target
                self.status(report, 'connection_type', 'pass' if same else 'warn')
                self.assertEqual(report['amps'][0]['adapter'], None if same else f'{source}_to_{target}')
                self.assertIs(report['compatible'], True)

    def test_a_low_sample_rate_warns(self):
        for rate, status in ((22050, 'warn'), (44099, 'warn'), (44100, 'pass'), (192000, 'pass')):
            self.status(bom.validate_signal_chain(chain(dac={'sample_rate_hz': rate})), 'sample_rate', status)


class SpeakerCable(Base):
    @staticmethod
    def loss(awg, length, ohm):
        area_mm2 = math.pi / 4 * (0.127 * 92 ** ((36 - awg) / 39)) ** 2
        wire = 0.01724 * 2 * length / area_mm2      # ohm mm2 / m, there and back
        return wire, 20 * math.log10(ohm / (ohm + wire))

    def test_the_loss_follows_the_formula(self):
        for awg in (4, 10, 12, 14, 16, 18, 24):
            for length in (1, 5, 20):
                for ohm in (4, 8):
                    report = bom.validate_signal_chain(chain(speakers=[speaker(nominal_ohm=ohm)] * 2,
                                                             cables={'speaker_awg': awg, 'speaker_run_m': length}))
                    wire, loss = self.loss(awg, length, ohm)
                    with self.subTest(awg=awg, length=length, ohm=ohm):
                        self.assertAlmostEqual(report['speaker_cable']['wire_resistance_ohm'], wire, 5)
                        self.assertAlmostEqual(report['speaker_cable']['worst_loss_db'], loss, 5)
                        self.assertAlmostEqual(report['speakers'][0]['cable_loss_db'], loss, 5)
                        self.assertAlmostEqual(report['speakers'][0]['damping_factor'], ohm / (0.04 + wire), 1)
                        self.status(report, 'speaker_cable', 'warn' if loss <= -0.5 else 'pass')

    def test_the_resistance_agrees_with_a_published_table(self):
        for awg, ohm_per_km in ((10, 3.277), (12, 5.211), (14, 8.286), (16, 13.17), (18, 20.95)):
            report = bom.validate_signal_chain(chain(cables={'speaker_awg': awg, 'speaker_run_m': 100}))
            self.assertAlmostEqual(report['speaker_cable']['wire_resistance_ohm'] * 5 / ohm_per_km, 1, 2)

    def test_the_recommended_gauge_is_the_thinnest_that_is_enough(self):
        for awg, length, ohm in ((18, 10, 4), (24, 5, 8), (18, 20, 8), (16, 30, 4), (22, 40, 8)):
            report = bom.validate_signal_chain(chain(speakers=[speaker(nominal_ohm=ohm)] * 2,
                                                     cables={'speaker_awg': awg, 'speaker_run_m': length}))
            expected = next(size for size in (18, 16, 14, 12, 10, 8, 6) if self.loss(size, length, ohm)[1] > -0.5)
            self.status(report, 'speaker_cable', 'warn')
            self.assertEqual(report['speaker_cable']['recommended_speaker_awg'], expected)
            self.assertLess(expected, awg)
            self.assertIn(f'Use AWG {expected} or thicker speaker cable.', report['recommendations'])

    def test_a_hopeless_run_has_no_gauge(self):
        report = bom.validate_signal_chain(chain(speakers=[speaker(nominal_ohm=2)] * 2, amps=[amp(min_load_ohm=2)],
                                                 cables={'speaker_awg': 16, 'speaker_run_m': 100}))
        self.assertIsNone(report['speaker_cable']['recommended_speaker_awg'])
        self.assertTrue(any('closer' in line for line in report['recommendations']))

    def test_the_lowest_impedance_decides(self):
        report = bom.validate_signal_chain(chain('2.1', speakers=[speaker(), speaker(), speaker('sub', nominal_ohm=4)]))
        self.assertAlmostEqual(report['speaker_cable']['worst_loss_db'], self.loss(14, 5, 4)[1], 5)

    def test_no_cable_loses_nothing(self):
        report = bom.validate_signal_chain(chain(cables={'speaker_run_m': 0}))
        self.assertEqual(report['speaker_cable']['worst_loss_db'], 0)
        self.assertEqual(report['speakers'][0]['damping_factor'], 200)


class TweeterProtection(Base):
    def tweeters(self, ohm=8, capacitor=None, topology='biamp', **changes):
        speakers = [speaker(role, nominal_ohm=ohm if role == 'tweeter' else 8) for role in LAYOUTS[topology][1]]
        return bom.validate_signal_chain(chain(topology, speakers=speakers,
                                               extras={'tweeter_protection_cap_uf': capacitor}, **changes))

    def test_a_missing_capacitor_warns_before_the_first_power_up(self):
        for topology in BIAMP:
            report = self.tweeters(topology=topology)
            self.status(report, 'tweeter_protection', 'warn')
            self.assertIn('must be installed before the first power-up', check(report, 'tweeter_protection')['reason'])
            self.assertTrue(any('in series with every tweeter' in line and '19.9 uF' in line
                                for line in report['recommendations']))
            self.assertIs(report['tweeter_protection']['required'], True)

    def test_the_recommended_value(self):
        for ohm, freq, shown in ((4, 1000, 39.79), (8, 1000, 19.89), (4, 600, 66.31), (8, 600, 33.16)):
            row = self.tweeters(ohm, f_protect_hz=freq)['tweeter_protection']['tweeters'][0]
            self.assertAlmostEqual(row['recommended_cap_uf'], shown, 2)
            self.assertAlmostEqual(row['recommended_cap_uf'], 1e6 / (2 * math.pi * freq * ohm), 5)
            self.assertIsNone(row['installed_ok'])

    def test_the_default_corner_is_1_khz(self):
        self.assertEqual(self.tweeters(f_protect_hz=None)['tweeter_protection']['f_protect_hz'], 1000)

    def test_an_installed_capacitor(self):
        for value, status, word in ((20, 'pass', 'suits'), (10, 'pass', 'suits'), (39, 'pass', 'suits'),
                                    (9.9, 'warn', 'too small'), (1, 'warn', 'too small'), (40, 'warn', 'too large'),
                                    (500, 'warn', 'too large')):
            with self.subTest(value):
                report = self.tweeters(capacitor=value)
                self.status(report, 'tweeter_protection', status)
                self.assertIn(word, check(report, 'tweeter_protection')['reason'])
                row = report['tweeter_protection']['tweeters'][0]
                self.assertAlmostEqual(row['installed_corner_hz'], 1e6 / (2 * math.pi * value * 8), 4)
                self.assertIs(row['installed_ok'], status == 'pass')

    def test_a_topology_without_tweeters_skips_it(self):
        for topology in ('2.0', '2.1'):
            report = bom.validate_signal_chain(chain(topology))
            self.status(report, 'tweeter_protection', 'skipped')
            self.assertEqual(report['tweeter_protection']['tweeters'], [])

    def test_a_tweeter_in_the_wrong_topology_still_needs_protection(self):
        report = bom.validate_signal_chain(chain(speakers=[speaker(), speaker('tweeter')]))
        self.status(report, 'tweeter_protection', 'warn')


    def test_f02_a_capacitor_without_a_listed_tweeter_does_not_pass(self):
        for topology in BIAMP:
            for value in (20, 1000):
                payload = chain(topology, speakers=[speaker('woofer'), speaker('woofer')],
                                extras={'tweeter_protection_cap_uf': value})
                report = bom.validate_signal_chain(payload)
                self.status(report, 'tweeter_protection', 'warn')
                reason = check(report, 'tweeter_protection')['reason']
                self.assertEqual(reason, 'No speaker with the role tweeter is listed, so the capacitor cannot be '
                                         'checked.')
                self.assertIn(reason, report['warnings'])
                self.assertEqual(report['tweeter_protection']['tweeters'], [])
                self.assertIs(bom.audit_bom_plan(plan(payload))['ok'], True)
        report = bom.validate_signal_chain(chain('biamp', speakers=[speaker('woofer')],
                                                 extras={'tweeter_protection_cap_uf': None}))
        self.assertIn('none is stated', check(report, 'tweeter_protection')['reason'])
        self.assertNotIn('cannot be checked', check(report, 'tweeter_protection')['reason'])


class Level(Base):
    def test_the_formula(self):
        for watts, rms, distance, sensitivity in ((50, 100, 1, 90), (100, 60, 3, 87), (60, 60, 0.5, 104),
                                                  (1, 60, 30, 85)):
            report = bom.validate_signal_chain(chain(
                amps=[amp(rated_watts_8ohm=watts)], distance_m=distance,
                speakers=[speaker(rms_watts=rms, sensitivity_db_1w1m=sensitivity)] * 2))
            one = sensitivity + 10 * math.log10(min(watts, rms)) - 20 * math.log10(distance)
            both = one + 10 * math.log10(2)
            self.assertAlmostEqual(report['speakers'][0]['max_spl_db'], one, 5)
            self.assertAlmostEqual(report['spl']['system_max_spl_db'], both, 5)
            self.assertAlmostEqual(report['spl']['distance_attenuation_db'], 20 * math.log10(distance), 5)
            for reference in (85, 95):
                self.assertAlmostEqual(report['spl']['headroom_db'][str(reference)], both - reference, 5)
            self.status(report, 'spl_headroom', 'pass' if both - 85 >= 10 else 'warn')

    def test_the_weakest_role_limits_the_system(self):
        speakers = [speaker(), speaker(), speaker('sub', sensitivity_db_1w1m=80)]
        report = bom.validate_signal_chain(chain('2.1', speakers=speakers))
        self.assertEqual(report['spl']['limiting_role'], 'sub')
        self.assertEqual(report['spl']['system_max_spl_db'], report['spl']['role_max_spl_db']['sub'])
        self.assertEqual(set(report['spl']['role_max_spl_db']), {'main', 'sub'})

    def test_the_default_distance_is_3_m(self):
        self.assertEqual(bom.validate_signal_chain(chain(distance_m=None)), bom.validate_signal_chain(chain()))


class Accessories(Base):
    def test_the_measurement_microphone(self):
        for value, status in ((True, 'pass'), (False, 'warn'), (None, 'warn')):
            self.status(bom.validate_signal_chain(chain(extras={'measurement_mic': value})), 'measurement_mic', status)

    def test_ground_fault_protection(self):
        for value, status in ((True, 'pass'), (False, 'warn'), (None, 'skipped')):
            report = bom.validate_signal_chain(chain(extras={'gfci_circuit': value}))
            self.status(report, 'electrical_safety', status)
            self.assertEqual(any('GFCI' in line for line in report['recommendations']), value is not True)


class Budget(Base):
    def test_a_good_list(self):
        for topology in ('2.0', '2.1'):
            report = bom.evaluate_bom_budget(shopping(topology=topology))
            self.assertEqual((report['status'], report['verdict']), ('pass', 'within_budget'))
            self.assertIs(report['within_budget'], True)
            self.assertEqual((report['total_cost_usd'], report['budget_delta_usd'], report['budget_delta_pct']),
                             (800, -200, -20))
            self.assertIsNone(report['tweeter_protection_planned'])

    def test_totals_and_categories(self):
        report = bom.evaluate_bom_budget(shopping(
            item('speakers', 12.34, qty=3), item('acoustic_treatment', 0.1, qty=3, required=False)))
        self.assertEqual(report['total_cost_usd'], 837.32)
        self.assertEqual((report['required_cost_usd'], report['optional_cost_usd']), (837.02, 0.3))
        self.assertEqual(report['categories']['speakers']['cost_usd'], 387.02)
        self.assertEqual(report['categories']['speakers']['items'], 2)
        self.assertEqual(report['largest_category'], 'speakers')
        self.assertEqual(set(report['categories']), set(bom.CATEGORIES))
        self.assertAlmostEqual(sum(row['cost_usd'] for row in report['categories'].values()), 837.32)
        self.assertAlmostEqual(sum(row['percent_of_total'] for row in report['categories'].values()), 100, 4)
        for row in report['categories'].values():
            self.assertAlmostEqual(row['percent_of_total'], 100 * row['cost_usd'] / 837.32, 5)
            self.assertAlmostEqual(row['percent_of_budget'], row['cost_usd'] / 10, 5)

    def test_cents_add_up(self):
        report = bom.evaluate_bom_budget(shopping(*[item('cables_wiring', 0.1)] * 10, budget_usd=801))
        self.assertEqual((report['total_cost_usd'], report['budget_delta_usd']), (801, 0))
        self.assertIs(report['within_budget'], True)

    def test_required_items_over_the_budget_fail(self):
        report = bom.evaluate_bom_budget(shopping(budget_usd=640))
        self.assertEqual((report['status'], report['verdict']), ('fail', 'over_budget'))
        self.assertIs(report['within_budget'], False)
        self.assertEqual((report['budget_delta_usd'], report['budget_delta_pct']), (160, 25))
        self.assertEqual(report['drop_candidates'], [])

    def test_optional_items_over_the_budget_warn(self):
        report = bom.evaluate_bom_budget(shopping(item('acoustic_treatment', 100, 'Panels', required=False),
                                                  budget_usd=850))
        self.assertEqual((report['status'], report['verdict']), ('warn', 'over_budget_optional'))
        self.assertIs(report['within_budget'], False)
        self.assertEqual([row['name'] for row in report['drop_candidates']], ['Panels'])
        self.assertEqual(report['cost_after_drops_usd'], 800)

    def test_few_and_small_items_are_dropped(self):
        extras = [item('acoustic_treatment', cost, f'Extra {cost}', required=False) for cost in (10, 40, 60, 90)]
        for budget, names in ((1000, []), (992, ['Extra 10']), (950, ['Extra 60']), (890, ['Extra 90', 'Extra 40']),
                              (800, ['Extra 90', 'Extra 60', 'Extra 40', 'Extra 10'])):
            report = bom.evaluate_bom_budget(shopping(*extras, budget_usd=budget))
            self.assertEqual([row['name'] for row in report['drop_candidates']], names, budget)
            self.assertLessEqual(report['cost_after_drops_usd'], budget)

    def test_needed_things_are_never_dropped(self):
        optional = shopping(item('cables_wiring', 20, 'Tweeter capacitor', required=False),
                            topology='biamp', budget_usd=10)
        for part in optional['items']:
            part['required'] = False
        report = bom.evaluate_bom_budget(optional)
        self.assertEqual((report['drop_candidates'], report['verdict']), ([], 'over_budget'))

    def test_a_microphone_can_be_dropped_only_if_there_is_another(self):
        for owned, dropped in ((None, 0), (False, 0), (True, 1)):
            payload = shopping(item('measurement_calibration', 80, required=False), budget_usd=720,
                               without=('measurement_calibration',), measurement_mic=owned)
            self.assertEqual(len(bom.evaluate_bom_budget(payload)['drop_candidates']), dropped)

    def test_a_missing_essential_category_fails(self):
        for name in ('host_dac', 'amplification', 'speakers', 'cables_wiring'):
            report = bom.evaluate_bom_budget(shopping(without=(name,)))
            self.assertEqual((report['status'], report['verdict']), ('fail', 'incomplete'))
            self.assertEqual(report['missing_categories'], [name])
            self.assertIn(name, report['violations'][0])
            self.status(report, 'allocation', 'skipped')

    def test_something_at_hand_costs_nothing(self):
        report = bom.evaluate_bom_budget(shopping(item('speakers', 0), without=('speakers',)))
        self.assertEqual((report['missing_categories'], report['verdict']), ([], 'within_budget'))
        self.status(report, 'allocation', 'skipped')

    def test_a_missing_microphone_warns(self):
        for owned, status in ((None, 'warn'), (False, 'warn'), (True, 'pass')):
            report = bom.evaluate_bom_budget(shopping(without=('measurement_calibration',), measurement_mic=owned))
            self.status(report, 'measurement', status)
            self.assertIs(report['measurement_planned'], status == 'pass')
            self.assertEqual(report['verdict'], 'within_budget')

    def test_missing_protection_capacitors_warn_for_biamp(self):
        for topology in BIAMP:
            for payload, planned in (
                    (shopping(topology=topology), False),
                    (shopping(topology=topology, tweeter_protection_cap=False), False),
                    (shopping(topology=topology, tweeter_protection_cap=True), True),
                    (shopping(item('cables_wiring', 9, 'Film capacitors'), topology=topology), True),
                    (shopping(item('cables_wiring', 9, 'Series cap'), topology=topology), True),
                    (shopping(item('cables_wiring', 9, 'Capable cable'), topology=topology), False),
                    (shopping(item('speakers', 9, 'Capacitor'), topology=topology), False)):
                report = bom.evaluate_bom_budget(payload)
                self.assertIs(report['tweeter_protection_planned'], planned)
                self.status(report, 'tweeter_protection', 'pass' if planned else 'warn')

    def test_f01_a_stated_lack_of_capacitors_wins_over_names(self):
        for topology in BIAMP:
            for name in ('Speaker wire', 'Wire end caps', 'Film capacitors', 'Tweeter protection capacitor'):
                with self.subTest(topology=topology, name=name):
                    payload = shopping(item('cables_wiring', 9, name), topology=topology, tweeter_protection_cap=False)
                    report = bom.evaluate_bom_budget(payload)
                    self.assertIs(report['tweeter_protection_planned'], False)
                    self.status(report, 'tweeter_protection', 'warn')
                    self.assertIs(bom.audit_bom_plan(plan(payload, 'bom_budget'))['ok'], True)

    def test_f01_only_capacitors_count_by_name(self):
        for planned, names in (
                (True, ('Film capacitors', 'Series cap', 'Tweeter protection capacitor', '4.7 uF capacitors',
                        'Tweeter protection', 'CAPS 20uF', 'End caps and film capacitors', 'No-name film capacitor',
                        'Capacitor kit, no soldering')),
                (False, ('Wire end caps', 'End-cap', 'Cap screws M4', 'Socket head cap screw', 'Banana plug dust caps',
                         'Dust cap', 'No tweeter protection yet', 'Crossover without capacitors', 'Missing series cap',
                         'Tweeter protection: missing', 'Capable cable'))):
            for name in names:
                with self.subTest(name):
                    report = bom.evaluate_bom_budget(shopping(item('cables_wiring', 9, name), topology='biamp'))
                    self.assertIs(report['tweeter_protection_planned'], planned)
                    self.status(report, 'tweeter_protection', 'pass' if planned else 'warn')

    def test_f01_other_caps_can_be_dropped(self):
        for name, dropped in (('Wire end caps', ['Wire end caps']), ('Film capacitors', [])):
            report = bom.evaluate_bom_budget(shopping(item('cables_wiring', 20, name, required=False),
                                                      topology='biamp', budget_usd=800))
            self.assertEqual([row['name'] for row in report['drop_candidates']], dropped)

    def test_bottlenecks(self):
        report = bom.evaluate_bom_budget({'budget_usd': 2000, 'topology': '2.0', 'items': [
            item('host_dac', 500), item('amplification', 60), item('speakers', 340), item('cables_wiring', 50),
            item('measurement_calibration', 50)]})
        self.assertEqual([(row['category'], row['issue'], row['amount_usd']) for row in report['bottlenecks']],
                         [('host_dac', 'overspend', 200), ('amplification', 'underspend', 40)])
        self.status(report, 'allocation', 'warn')
        self.assertEqual(len(report['warnings']), 2)

    def test_a_list_that_costs_nothing(self):
        report = bom.evaluate_bom_budget({'budget_usd': 1, 'topology': '2.0', 'measurement_mic': True, 'items': [
            item(name, 0) for name in bom.ESSENTIAL_CATEGORIES]})
        self.assertEqual((report['status'], report['total_cost_usd']), ('pass', 0))
        self.assertIsNone(report['largest_category'])


class Validation(Base):
    """Fail closed: bad input is refused and never guessed at."""

    def chain_with(self, path, value):
        payload = chain('biamp')
        target = payload
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        return payload

    CHAIN_NUMBERS = [('dac', 'max_output_vrms'), ('distance_m',), ('f_protect_hz',),
                     ('cables', 'interconnect_length_m'), ('cables', 'speaker_run_m'),
                     ('bringup_accessories', 'tweeter_protection_cap_uf'),
                     *(('amps', 0, name) for name in ('rated_watts_8ohm', 'rated_watts_4ohm', 'min_load_ohm',
                                                      'input_sensitivity_vrms')),
                     *(('speakers', 0, name) for name in ('nominal_ohm', 'rms_watts', 'sensitivity_db_1w1m'))]
    CHAIN_COUNTS = [('dac', 'channels'), ('dac', 'sample_rate_hz'), ('amps', 0, 'channels'), ('cables', 'speaker_awg')]

    def test_what_is_no_number_is_refused(self):
        for path in self.CHAIN_NUMBERS:
            for value in (*NOT_NUMBERS, -1, -0.001):
                with self.subTest(path=path, value=str(value)[:20]):
                    self.assertIn(path[-1], self.refused(bom.validate_signal_chain, self.chain_with(path, value)))

    def test_what_is_no_whole_number_is_refused(self):
        for path in self.CHAIN_COUNTS:
            for value in (*NOT_COUNTS, 0, -1):
                with self.subTest(path=path, value=str(value)[:20]):
                    self.assertIn(path[-1], self.refused(bom.validate_signal_chain, self.chain_with(path, value)))

    def test_zero_is_refused_where_it_makes_no_sense(self):
        for path in self.CHAIN_NUMBERS:
            if path[0] == 'cables':
                bom.validate_signal_chain(self.chain_with(path, 0))
            else:
                self.refused(bom.validate_signal_chain, self.chain_with(path, 0))

    def test_limits_are_included(self):
        for path, limits in ((('distance_m',), bom.DISTANCE_M), (('f_protect_hz',), bom.PROTECT_HZ),
                             (('amps', 0, 'min_load_ohm'), bom.IMPEDANCE_OHM),
                             (('speakers', 0, 'rms_watts'), bom.WATTS), (('cables', 'speaker_awg'), bom.AWG)):
            for limit in limits:
                bom.validate_signal_chain(self.chain_with(path, limit))
            self.refused(bom.validate_signal_chain, self.chain_with(path, limits[0] - 1))
            self.refused(bom.validate_signal_chain, self.chain_with(path, limits[1] + 1))

    def test_unknown_fields_are_refused_at_every_level(self):
        for path in ((), ('dac',), ('amps', 0), ('speakers', 0), ('cables',), ('bringup_accessories',)):
            for key in ('extra', 1, None, 10 ** 5000):
                self.refused(bom.validate_signal_chain, self.chain_with((*path, key), 1), 'unknown_field')
        self.refused(bom.evaluate_bom_budget, shopping(extra=1), 'unknown_field')
        self.refused(bom.evaluate_bom_budget, shopping(item('speakers', 1, extra=1)), 'unknown_field')

    def test_missing_fields_are_refused(self):
        for path in (('topology',), ('dac',), ('amps',), ('speakers',), *(('dac', name) for name in chain()['dac']),
                     *(('amps', 0, name) for name in amp()), *(('speakers', 0, name) for name in speaker())):
            self.refused(bom.validate_signal_chain, self.chain_with(path, None), 'missing_field')
        for name in ('items', 'budget_usd', 'topology'):
            self.refused(bom.evaluate_bom_budget, shopping(**{name: None}), 'missing_field')
        for name in ('category', 'name', 'qty', 'unit_price_usd'):
            self.refused(bom.evaluate_bom_budget, shopping({**item('speakers', 1), name: None}), 'missing_field')

    def test_a_payload_that_is_no_object_is_refused(self):
        for function in (bom.validate_signal_chain, bom.evaluate_bom_budget):
            for value in JUNK:
                self.refused(function, value)

    def test_wrong_types_inside_are_refused(self):
        for name in ('dac', 'amps', 'speakers', 'cables', 'bringup_accessories'):
            for value in ('text', 1, True, [], [1], [None], ['dac']):
                self.refused(bom.validate_signal_chain, chain(**{name: value}) if name in ('amps', 'speakers')
                             else {**chain(), name: value})
        for value in ('text', 1, True, {}, [], [1], [None], [[]]):
            self.refused(bom.evaluate_bom_budget, {**shopping(), 'items': value})

    def test_lists_that_are_too_long_are_refused(self):
        for name, entry, most in (('amps', amp(), 16), ('speakers', speaker(), 32)):
            bom.validate_signal_chain(chain(**{name: [entry] * most}))
            self.refused(bom.validate_signal_chain, chain(**{name: [entry] * (most + 1)}))
        bom.evaluate_bom_budget({**shopping(), 'items': [item('speakers', 1)] * 100})
        self.refused(bom.evaluate_bom_budget, {**shopping(), 'items': [item('speakers', 1)] * 101})

    def test_choices_flags_and_names(self):
        for path in (('topology',), ('dac', 'output_type'), ('amps', 0, 'input_type'), ('speakers', 0, 'role'),
                     ('cables', 'interconnect_type')):
            for value in ('', 'other', 'MAIN', 2.0, True, [], {}):
                self.refused(bom.validate_signal_chain, self.chain_with(path, value))
        for name in ('measurement_mic', 'gfci_circuit'):
            for value in (0, 1, 'true', 1.0, []):
                self.refused(bom.validate_signal_chain, self.chain_with(('bringup_accessories', name), value))
        for value in ('', ' ', 'x' * 65, 'two\nlines', 'bell\x07', 1, True, ['x']):
            self.refused(bom.validate_signal_chain, self.chain_with(('amps', 0, 'name'), value))
            self.refused(bom.validate_signal_chain, self.chain_with(('speakers', 0, 'name'), value))
            self.refused(bom.evaluate_bom_budget, shopping({**item('speakers', 1), 'name': value}))

    def test_budget_values(self):
        for value in (*NOT_NUMBERS, -1, -0.01):
            self.refused(bom.evaluate_bom_budget, shopping(item('speakers', value)))
            self.refused(bom.evaluate_bom_budget, shopping(budget_usd=value))
        self.refused(bom.evaluate_bom_budget, shopping(budget_usd=0))
        for value in (*NOT_COUNTS, 0, -1, 1001):
            self.refused(bom.evaluate_bom_budget, shopping(item('speakers', 1, qty=value)))
        for value in ('other', '', 1, True, []):
            self.refused(bom.evaluate_bom_budget, shopping({**item('speakers', 1), 'category': value}))
            self.refused(bom.evaluate_bom_budget, shopping(topology=value))
        for value in (0, 1, 'yes', []):
            self.refused(bom.evaluate_bom_budget, shopping(item('speakers', 1, required=value)))
            self.refused(bom.evaluate_bom_budget, shopping(measurement_mic=value))
            self.refused(bom.evaluate_bom_budget, shopping(tweeter_protection_cap=value))

    def test_a_refused_payload_is_not_changed(self):
        payload = self.chain_with(('speakers', 0, 'nominal_ohm'), -8)
        before = copy.deepcopy(payload)
        self.refused(bom.validate_signal_chain, payload)
        self.assertEqual(payload, before)


class Audit(Base):
    def rejected(self, payload, name=None):
        report = bom.audit_bom_plan(payload)
        self.assertIs(report['ok'], False, str(payload)[:200])
        self.assertEqual(report['status'], 'fail')
        self.assertTrue(report['violations'])
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertEqual([row['name'] for row in report['checks']],
                         ['structure', 'read_only', 'inputs', 'figures', 'verdict'])
        json.dumps(report, allow_nan=False)
        if name:
            self.status(report, name, 'fail')
        return report

    def test_genuine_results_are_ok(self):
        for kind, payload in payloads():
            for made in (plan(payload, kind), json.loads(json.dumps(plan(payload, kind)))):
                with self.subTest(kind=kind, payload=str(payload)[:120]):
                    report = bom.audit_bom_plan(made)
                    self.assertIs(report['ok'], True, report['violations'])
                    self.assertEqual(report['audited_kind'], kind)
                    self.assertEqual(report['recomputed_status'], made['result']['status'])

    def test_the_normalised_inputs_audit_as_well(self):
        for kind, payload in payloads():
            made = plan(payload, kind)
            self.assertIs(bom.audit_bom_plan({**made, 'inputs': made['result']['inputs']})['ok'], True)

    def test_whole_floats_may_come_back_as_integers(self):
        made = json.loads(re.sub(r'(\d)\.0(?=[,}\]])', r'\1', json.dumps(plan(chain()))))
        self.assertIs(type(made['result']['speakers'][0]['nominal_ohm']), int)
        self.assertIs(bom.audit_bom_plan(made)['ok'], True)

    def test_an_honest_failure_is_ok_and_passes_on_its_risks(self):
        for kind, payload in (('signal_chain', chain(dac={'channels': 1})), ('bom_budget', shopping(budget_usd=100))):
            made = plan(payload, kind)
            report = bom.audit_bom_plan(made)
            self.assertEqual((report['ok'], report['status'], report['recomputed_status']), (True, 'warn', 'fail'))
            for text in made['result']['violations']:
                self.assertIn(f'Stated risk: {text}', report['warnings'])

    def test_a_tampered_field_is_rejected(self):
        bad = {'signal_chain': chain('biamp', amps=[amp(4, min_load_ohm=16)],
                                     extras={'tweeter_protection_cap_uf': None}),
               'bom_budget': shopping(budget_usd=100)}
        changes = {
            'signal_chain': {'ok': True, 'status': 'pass', 'compatible': True, 'violations': [], 'warnings': [],
                             'checks': [], 'recommendations': [], 'safety_note': '', 'required_channels': 2,
                             'dac_channels': 8, 'amp_channels': 8, 'speakers': [], 'spl': {}, 'kind': 'bom_budget',
                             'schema_version': 2, 'interconnect_balanced': False, 'topology': '2.0', 'inputs': {}},
            'bom_budget': {'ok': True, 'status': 'pass', 'verdict': 'within_budget', 'within_budget': True,
                           'total_cost_usd': 99.0, 'budget_delta_usd': -1.0, 'violations': [], 'checks': [],
                           'required_cost_usd': 0.0, 'budget_usd': 10000.0, 'missing_categories': ['speakers'],
                           'cost_after_drops_usd': 1.0, 'measurement_planned': False, 'items': []}}
        for kind, payload in bad.items():
            for key, value in changes[kind].items():
                with self.subTest(kind=kind, key=key):
                    made = plan(payload, kind)
                    self.assertNotEqual(made['result'][key], value)
                    made['result'][key] = value
                    self.rejected(made)

    def test_every_missing_field_is_rejected(self):
        for kind, payload in (('signal_chain', chain()), ('bom_budget', shopping())):
            for key in bom._EVALUATORS[kind](payload):
                made = plan(payload, kind)
                del made['result'][key]
                self.rejected(made)

    def test_a_hidden_risk_is_named(self):
        made = plan(chain(amps=[amp(min_load_ohm=16)]))
        made['result'].update(status='pass', ok=True, compatible=True, violations=[])
        report = self.rejected(made, 'verdict')
        self.assertTrue(any('minimum load' in line for line in report['violations']))

    def test_tampering_deep_inside_is_rejected(self):
        def set_check(result):
            result['checks'][3]['status'] = 'warn'

        def set_load(result):
            result['speakers'][0]['load_ok'] = 1

        def set_spl(result):
            result['spl']['headroom_db']['85'] += 0.001

        def set_input(result):
            result['inputs']['dac']['channels'] = 8

        def add_field(result):
            result['spl']['note'] = 'loud'
        for change in (set_check, set_load, set_spl, set_input, add_field):
            with self.subTest(change.__name__):
                made = plan(chain())
                change(made['result'])
                self.rejected(made)

    def test_the_result_of_other_inputs_is_rejected(self):
        self.rejected({**plan(chain()), 'inputs': chain(distance_m=4)}, 'figures')
        self.rejected({**plan(chain()), 'kind': 'bom_budget'}, 'inputs')

    def test_only_false_means_not_applied(self):
        for kind, payload in (('signal_chain', chain()), ('bom_budget', shopping())):
            for flag in ('applied', 'live_sound_changed'):
                for value in (0, 0.0, True, None, 1, '', 'false', []):
                    made = plan(payload, kind)
                    made['result'][flag] = value
                    self.rejected(made, 'read_only')
                made = plan(payload, kind)
                del made['result'][flag]
                self.rejected(made, 'read_only')

    def test_the_wrapper(self):
        made = plan(chain())
        self.rejected({**made, 'note': 1}, 'structure')
        self.rejected({**made, 'applied': False}, 'structure')
        for key in made:
            self.rejected({name: value for name, value in made.items() if name != key}, 'structure')
            for value in JUNK:
                self.rejected({**made, key: value})
        self.rejected({**made, 'kind': 'audit'}, 'structure')

    def test_nan_and_infinities_are_rejected(self):
        for value in (NAN, INF, -INF):
            made = plan(chain())
            made['result']['spl']['system_max_spl_db'] = value
            self.rejected(made, 'structure')
            made = plan(shopping(), 'bom_budget')
            made['result']['total_cost_usd'] = value
            self.rejected(made, 'structure')
            self.rejected({**plan(chain()), 'inputs': chain(distance_m=value)}, 'structure')

    def test_a_bool_is_no_number(self):
        made = plan(chain(amps=[amp(1), amp(1)]))
        for path in (('schema_version',), ('amps', 0, 'channels'), ('speakers', 1, 'amp_index')):
            changed = copy.deepcopy(made)
            target = changed['result']
            for key in path[:-1]:
                target = target[key]
            self.assertEqual(target[path[-1]], 1)
            target[path[-1]] = True
            self.rejected(changed, 'figures')
        made = plan(shopping(budget_usd=1), 'bom_budget')
        made['result']['budget_usd'] = True
        self.rejected(made, 'figures')

    def test_invalid_inputs_are_rejected(self):
        for inputs in ({}, chain(distance_m=-1), chain(extra=1), chain(dac={'channels': True}), chain(amps=[])):
            report = self.rejected({**plan(chain()), 'inputs': inputs}, 'inputs')
            self.assertIsNone(report['recomputed_status'])
            self.status(report, 'verdict', 'skipped')

    def test_large_and_deep_plans_are_rejected(self):
        deep = []
        for _ in range(5000):
            deep = [deep]
        for value in (deep, [0] * 20_000, [[0] * 100] * 200, 'x' * 20_000, {'k' * 65: 1}, {1: 1}, {1, 2}, object()):
            self.rejected({**plan(chain()), 'result': {'x': value}}, 'structure')
            self.rejected({**plan(chain()), 'inputs': {'x': value}}, 'structure')

    def test_junk_never_raises(self):
        for value in JUNK:
            self.rejected(value, 'structure')

    def test_many_differences_are_summarised(self):
        made = plan(chain())
        for key in list(made['result']):
            if key not in ('applied', 'live_sound_changed'):
                del made['result'][key]
        self.assertLessEqual(len(self.rejected(made)['violations']), 2 * (bom.MAX_DIFFERENCES + 1))


class Documentation(Base):
    TEXT = PAGE.read_text()

    def contains(self, result, shown, path='result'):
        """What is shown must be in the result; lists must have the same length."""
        if isinstance(shown, dict):
            for key, value in shown.items():
                self.assertIn(key, result, path)
                self.contains(result[key], value, f'{path}.{key}')
        elif isinstance(shown, list):
            self.assertEqual(len(result), len(shown), path)
            for left, right in zip(result, shown):
                self.contains(left, right, path)
        else:
            self.assertEqual(result, shown, path)

    def test_the_examples_give_the_shown_results(self):
        examples = re.findall(r'<!-- example: (\w+) -->\n+```json\n(.*?)```\n+```json\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), 6)
        self.assertEqual(2 * len(examples), self.TEXT.count('```json'))
        seen = set()
        for name, payload, shown in examples:
            payload = json.loads(payload)
            seen.add((name, payload['topology']))
            with self.subTest(name=name, topology=payload['topology']):
                self.contains(getattr(bom, name)(payload), json.loads(shown))
        self.assertEqual(seen, {(name, topology) for name in ('validate_signal_chain', 'evaluate_bom_budget')
                                for topology in ('2.0', '2.1', 'biamp')})

    def test_the_claims_beside_the_examples(self):
        payloads_shown = [json.loads(text) for text in re.findall(r'-->\n+```json\n(.*?)```', self.TEXT, re.DOTALL)]
        budget = next(row for row in payloads_shown if row['topology'] == '2.1' and 'items' in row)
        self.assertEqual(bom.evaluate_bom_budget({**budget, 'budget_usd': 800})['verdict'], 'over_budget')
        biamp = next(row for row in payloads_shown if row['topology'] == 'biamp' and 'dac' in row)
        biamp['bringup_accessories']['tweeter_protection_cap_uf'] = 33
        self.assertEqual(bom.validate_signal_chain(biamp)['status'], 'pass')

    def test_the_python_examples_run(self):
        examples = re.findall(r'```python\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), 2)
        printed = []
        for example in examples:
            exec(compile(example, str(PAGE), 'exec'), {'print': lambda *parts: printed.append(parts)})
        self.assertEqual(printed[0], ('warn', True))
        self.assertEqual(printed[-1][0]['code'], 'unknown_field')

    def test_every_field_check_and_verdict_is_described(self):
        for name in (*bom._CHAIN_FIELDS, *bom._DAC_RULES, *bom._AMP_RULES, *bom._SPEAKER_RULES, *bom._CABLE_FIELDS,
                     *bom._ACCESSORY_FIELDS, *bom._BUDGET_FIELDS, *bom._ITEM_FIELDS, *bom.CATEGORIES,
                     *bom.TOPOLOGIES, *bom.ROLES, *bom.CHAIN_CHECKS, *bom.BUDGET_CHECKS, *bom.AUDIT_CHECKS,
                     'incomplete', 'over_budget', 'over_budget_optional', 'within_budget'):
            self.assertIn(f'`{name}`', self.TEXT)
        for name, (low, high) in bom.CATEGORY_SHARES_PCT.items():
            self.assertRegex(self.TEXT, rf'\| `{name}` \|[^|]*\| {low} to {high} % \|')

    def test_the_synthetic_runner_has_this_suite_once(self):
        lines = (ROOT / 'scripts/run-synthetic-tests').read_text().splitlines()
        self.assertEqual(lines.count("    'bom_advisor.py',"), 1)


# ---- command line --------------------------------------------------------------------------------
class Command(unittest.TestCase):
    CALLS = {'chain': (bom.validate_signal_chain, chain('biamp')), 'budget': (bom.evaluate_bom_budget, shopping()),
             'audit': (bom.audit_bom_plan, plan(chain()))}
    AUDITED = {'chain': 'signal_chain', 'budget': 'bom_budget'}     # action: the kind of its result
    UNSAFE = (('chain', chain(dac={'channels': 1})), ('chain', chain(speakers=[speaker(nominal_ohm=2)] * 2)),
              ('budget', shopping(budget_usd=100)), ('budget', shopping(without=('speakers',))),
              ('audit', {**plan(chain()), 'kind': 'bom_budget'}), ('audit', plan(chain())['result']))
    REFUSED = (*((action, value, 'invalid_argument') for action in ('chain', 'budget') for value in ([], None, '"x"', 1)),
               ('chain', {}, 'missing_field'), ('budget', {}, 'missing_field'),
               ('chain', {**chain(), 'dac': {}}, 'missing_field'), ('chain', chain(gain_db=1), 'unknown_field'),
               ('chain', chain(dac={'gain_db': 1}), 'unknown_field'), ('chain', chain('2.0', amps=[]), 'invalid_argument'),
               ('chain', {**chain(), 'topology': '5.1'}, 'invalid_argument'),
               ('chain', chain(distance_m=NAN), 'invalid_argument'), ('chain', chain(distance_m=31), 'invalid_argument'),
               ('budget', shopping(budget_usd=True), 'invalid_argument'), ('budget', shopping(x=1), 'unknown_field'),
               ('budget', shopping(item('tools', 1)), 'invalid_argument'))
    TEXTS = (('chain', chain('biamp'), 0, ('Topology: biamp, needs 4 channels', 'Protection capacitor for A tweeter: about '
                                           '19.9 uF', 'Highest level: ', 'Compatible: yes', 'Status: PASS')),
             ('chain', chain(amps=[amp(1)]), 1, ('A main (main): no amplifier channel', 'Compatible: no', 'Violation:',
                                                 'Status: FAIL')),
             ('budget', shopping(), 0, ('Total cost: 800.00 USD, 200.00 USD under the budget', 'speakers: 350.00 USD',
                                        'Verdict: within budget')),
             ('budget', shopping(budget_usd=100), 1, ('700.00 USD over the budget', 'Verdict: over budget', 'Status: FAIL')),
             ('audit', plan(chain()), 0, ('figures', 'Status from the inputs: PASS')),
             ('audit', {}, 1, ('Status from the inputs: NOT KNOWN', 'Violation:', 'Status: FAIL')))

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()

    def file(self, value):
        path = self.directory / f'input-{len(list(self.directory.iterdir()))}.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_one(self, *argv, status=0, stdin=b''):
        """(stdout, stderr), run in this process because that is much faster. No file is written or changed."""
        before = sorted((path, path.read_bytes()) for path in self.directory.iterdir())
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', ['garage-audio', 'bom', *map(str, argv)]), \
                mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(stdin))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main()
            except SystemExit as stop:
                code = stop.code
        self.assertEqual(code, status, (argv, out.getvalue() + err.getvalue()))
        self.assertEqual(sorted((path, path.read_bytes()) for path in self.directory.iterdir()), before)
        return out.getvalue(), err.getvalue()

    def json_one(self, *argv, **options):
        return json.loads(self.run_one(*argv, '--json', **options)[0])

    def test_as_a_process_that_writes_nothing(self):
        work = self.directory / 'work'
        work.mkdir()
        action, (_, value) = next(iter(self.CALLS.items()))
        for argv, expected in (((action, '-'), 0), (('audit', self.file({})), 1), ((action,), 2)):
            done = subprocess.run(
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'bom',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(value), capture_output=True, text=True,
                timeout=60, check=False,
                env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)
            report = json.loads(done.stdout)
            self.assertIs(report['ok'] if expected == 2 else report['ok'], expected == 0)
            self.assertEqual(list(work.iterdir()), [])

    def test_json_is_the_report_of_the_module(self):
        for action, (function, value) in self.CALLS.items():
            expected, path, data = json.loads(json.dumps(function(value))), self.file(value), json.dumps(value).encode()
            for argv, stdin in (((path,), b''), (('--input', path), b''), (('-',), data), (('--input', '-'), data)):
                with self.subTest(action=action, argv=argv):
                    self.assertEqual(self.json_one(action, *argv, stdin=stdin), expected)

    def test_help(self):
        for argv in ((), *((action,) for action in self.CALLS)):
            out, err = self.run_one(*argv, '--help')
            self.assertEqual(err, '')
            self.assertIn(' '.join(('usage: garage-audio bom', *argv)), out)
        self.assertIn('Read-only: writes nothing', ' '.join(self.run_one('--help')[0].split()))

    def test_unreadable_files_are_status_1(self):
        broken = [(self.directory / 'gone.json', 'file_unreadable'), (self.directory, 'file_unreadable'),
                  (self.file('not JSON'), 'invalid_file'), (self.file('[' * 100_000), 'invalid_file'),
                  (self.file(' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)), 'invalid_file')]
        for action in self.CALLS:
            for path, code in broken:
                with self.subTest(action=action, path=path.name):
                    self.assertEqual(self.json_one(action, path, status=1)['error']['code'], code)
            for data in (b'\xff{', b'', b' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)):
                self.assertEqual(self.json_one(action, '-', stdin=data, status=1)['error']['code'], 'invalid_file')
            out, err = self.run_one(action, self.directory / 'gone.json', status=1)
            self.assertEqual(out, '')
            self.assertIn('[file_unreadable]', err)

    def test_usage_errors_are_status_2(self):
        for action, (_, value) in self.CALLS.items():
            path = self.file(value)
            for argv in ((), (path, '--input', path)):
                self.assertEqual(self.json_one(action, *argv, status=2)['error']['code'], 'missing_parameter')
                out, err = self.run_one(action, *argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('[missing_parameter]', err)
            for argv in ((action, path, path), (action, path, '--in', 'x'), (action, path, '--apply')):
                out, err = self.run_one(*argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('usage:', err)
        for argv in ((), ('apply',)):
            out, err = self.run_one(*argv, status=2)
            self.assertEqual(out, '')
            self.assertIn('usage:', err)

    def test_an_unsafe_result_is_status_1(self):
        for action, value in self.UNSAFE:
            with self.subTest(action=action, value=str(value)[:200]):
                report = self.json_one(action, self.file(value), status=1)
                self.assertIs(report['ok'], False)
                self.assertNotIn('error', report)
        for value in ([], {}, None, '"x"', 1):  # for an audit a refused value is a finding
            self.assertIs(self.json_one('audit', self.file(value), status=1)['ok'], False)

    def test_what_is_printed_can_be_audited(self):
        for action, kind in self.AUDITED.items():
            value = self.CALLS[action][1]
            made = {'kind': kind, 'inputs': value, 'result': self.json_one(action, self.file(value))}
            self.assertIs(self.json_one('audit', '-', stdin=json.dumps(made).encode())['ok'], True)
            self.assertEqual(self.json_one('audit', self.file({'plan': made})), self.json_one('audit', self.file(made)))
            for change in ({'applied': True}, {'live_sound_changed': True}, {'status': 'fine'}):
                with self.subTest(action=action, change=change):
                    self.json_one('audit', self.file({**made, 'result': {**made['result'], **change}}), status=1)

    def test_an_honest_audit_of_a_failure_is_status_0(self):
        for value, kind in ((chain(dac={'channels': 1}), 'signal_chain'), (shopping(budget_usd=100), 'bom_budget')):
            report = self.json_one('audit', self.file(plan(value, kind)))
            self.assertEqual((report['ok'], report['status'], report['recomputed_status']), (True, 'warn', 'fail'))

    def test_null_is_not_given(self):
        value = {**chain(), 'cables': None, 'distance_m': None}
        self.assertEqual(self.json_one('chain', self.file(value)), bom.validate_signal_chain(value))

    def test_a_name_cannot_control_the_terminal(self):
        value = {**chain(), 'topology': '\x1b[2J'}
        for text in self.run_one('chain', self.file(value), status=2):
            self.assertNotIn('\x1b', text)

    def test_refused_values_are_status_2(self):
        for action, value, code in self.REFUSED:
            with self.subTest(action=action, value=str(value)[:200]):
                self.assertEqual(self.json_one(action, self.file(value), status=2)['error']['code'], code)
                out, err = self.run_one(action, self.file(value), status=2)
                self.assertEqual(out, '')
                self.assertIn(f'[{code}]', err)

    def test_text(self):
        for action, value, status, parts in self.TEXTS:
            with self.subTest(action=action, value=str(value)[:200]):
                out, err = self.run_one(action, self.file(value), status=status)
                self.assertEqual(err, '')
                for part in (*parts, bom.SAFETY_NOTE):
                    self.assertIn(part, out)


# ---- agent harness -------------------------------------------------------------------------------
def bounded(low, high, kind='number'):
    return {'type': kind, 'minimum': low, 'maximum': high}


def choice(*names, kind='string'):
    return {'type': kind, 'enum': list(names)}


OBJECT, OBJECTS, FLAG = {'type': 'object'}, {'type': 'array', 'items': {'type': 'object'}}, {'type': 'boolean'}
TOPOLOGY = choice(*LAYOUTS)
RULES = {   # operation: (required, optional), each with its schema
    'bom.validate_signal_chain': ({'topology': TOPOLOGY, 'dac': OBJECT, 'amps': OBJECTS, 'speakers': OBJECTS}, {
        'cables': OBJECT, 'bringup_accessories': OBJECT, 'distance_m': bounded(0.5, 30),
        'f_protect_hz': bounded(100, 20_000)}),
    'bom.evaluate_budget': ({'items': OBJECTS, 'budget_usd': bounded(1, 10_000_000), 'topology': TOPOLOGY},
                            {'measurement_mic': FLAG, 'tweeter_protection_cap': FLAG}),
    'bom.audit_plan': ({'plan': OBJECT}, {})}


def not_valid(rule):
    """Values that a schema like ``rule`` refuses."""
    if 'enum' in rule:
        return None, True, {}, [], '', 'x', 0, 1.5
    if rule['type'] in ('number', 'integer'):
        low, high = (rule.get(name, rule.get(other)) for name, other in (('minimum', 'exclusiveMinimum'),
                                                                         ('maximum', 'exclusiveMaximum')))
        return (None, 'x', True, {}, [], NAN, INF, -INF, 10 ** 400, low - 1, high + 1,
                *(rule[name] for name in ('exclusiveMinimum', 'exclusiveMaximum') if name in rule),
                *((1.5,) if rule['type'] == 'integer' else ()))
    return {'object': (None, 'x', 1, True, [], [{}]), 'array': (None, 'x', 1, True, {}, [1], [None]),
            'boolean': (None, 'x', 0, 1, {}, [])}[rule['type']]


class Harness(unittest.TestCase):
    ARGUMENTS = {'bom.validate_signal_chain': chain(), 'bom.evaluate_budget': shopping(),
                 'bom.audit_plan': {'plan': plan(chain())}}
    FUNCTIONS = {'bom.validate_signal_chain': 'validate_signal_chain', 'bom.evaluate_budget': 'evaluate_bom_budget',
                 'bom.audit_plan': 'audit_bom_plan'}
    CASES = (*(('bom.validate_signal_chain', chain(topology), True) for topology in LAYOUTS),
             ('bom.validate_signal_chain', {key: chain()[key] for key in ('topology', 'dac', 'amps', 'speakers')}, True),
             ('bom.validate_signal_chain', chain(dac={'channels': 1}), False),
             ('bom.validate_signal_chain', chain(speakers=[speaker(nominal_ohm=2)] * 2), False),
             ('bom.evaluate_budget', shopping(topology='biamp', measurement_mic=True, tweeter_protection_cap=False), True),
             ('bom.evaluate_budget', shopping(budget_usd=100), False),
             ('bom.evaluate_budget', shopping(without=('speakers',)), False),
             ('bom.audit_plan', {'plan': plan(shopping(), 'bom_budget')}, True),
             ('bom.audit_plan', {'plan': plan(chain(dac={'channels': 1}))}, True),  # genuine
             ('bom.audit_plan', {'plan': {}}, False))
    REFUSED = (*(('bom.validate_signal_chain', args) for args in (
        {**chain(), 'dac': {}}, chain(dac={'x': 1}), chain(dac={'channels': True}), chain(dac={'max_output_vrms': NAN}),
        chain(amps=[]), chain(amps=[amp()] * 17), chain(amps=[{}]), chain(speakers=[]), chain(speakers=[speaker()] * 33),
        chain(speakers=[speaker('centre')]), chain(cables={'speaker_awg': 3}), chain(cables={'x': 1}),
        chain(extras={'gfci_circuit': 1}))),
               *(('bom.evaluate_budget', {**shopping(), 'items': items}) for items in (
                   [], [{}], [item('speakers', 1)] * 101, [item('tools', 1)], [item('speakers', -1)],
                   [item('speakers', 1, qty=1.5)], [item('speakers', 1, x=1)])))
    BAD_PLANS = (plan(chain())['result'], {'plan': plan(chain())}, {**plan(chain()), 'kind': 'x'},
                 {**plan(chain()), 'inputs': {}}, {**plan(chain()), 'inputs': chain('biamp')},
                 {**plan(chain()), 'unknown': 1},
                 *({**plan(chain()), 'result': {**plan(chain())['result'], **change}} for change in (
                     {'applied': True}, {'live_sound_changed': True}, {'compatible': False}, {'unknown': 1},
                     {'schema_version': NAN})))
    NAMED = (*LAYOUTS, *bom._DAC_RULES, *bom._AMP_RULES, *bom._SPEAKER_RULES, *bom._CABLE_FIELDS, *bom._ACCESSORY_FIELDS,
             *bom._ITEM_FIELDS, *bom.CATEGORIES, *bom.ROLES, *bom.CONNECTIONS, *bom.KINDS, 'inputs', 'result', 'pass',
             'warn', 'fail', 'incomplete', 'over_budget', 'over_budget_optional', 'within_budget')

    @staticmethod
    def direct(operation, args):
        return getattr(bom, Harness.FUNCTIONS[operation])(args['plan'] if operation == 'bom.audit_plan' else args)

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
        """The result, without an application; nothing is stored, and the arguments stay as they are."""
        before = repr(args)
        result = self.store.execute(operation, args, None)
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        self.assertEqual(repr(args), before)
        self.assertEqual(self.files(), self.stored)
        return result

    def invalid(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def failure(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(caught.exception.code, 'invalid_request')
        self.assertEqual(self.files(), self.stored)

    def unsafe(self, operation, report):
        """A result of the module that is not safe is never returned."""
        with self.subTest(operation=operation), \
                mock.patch.object(bom, self.FUNCTIONS[operation], return_value=report), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, self.ARGUMENTS[operation], None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('bom')}, set(RULES))
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'^\| `(bom\.\w+)` \|', contract, re.MULTILINE)), set(RULES))
        for name, (required, optional) in RULES.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(set(schema['required']), set(required))
                self.assertEqual(schema['properties'], {**required, **optional})
                row, = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                _, _, needed, others, _, _ = row.split('|')
                for arguments, cell in ((required, needed), (optional, others)):
                    for argument, rule in arguments.items():
                        self.assertIn(f'`{argument}`', cell)
                        if 'minimum' in rule and argument != 'seed':  # its limit is that of any integer
                            self.assertRegex(cell, rf"`{argument}` \({rule['minimum']:.10g} to {rule['maximum']:.10g}[,)]")
                keys = re.search(r'`\{([\w,]+)\}` \|$', row)[1].split(',')
                self.assertEqual(len(keys), len(set(keys)))
                self.assertEqual(set(self.run_op(name, **self.ARGUMENTS[name])), set(keys))

    def test_the_names_in_the_contract(self):
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        section = re.split(r'\n##+ ', contract.split('### BOM operations\n')[1])[0]
        for name in self.NAMED:
            self.assertIn(f'`{name}`', section)
        self.assertIn('`garage-audio bom ', section)

    def test_results_are_those_of_the_module(self):
        for operation, args, passed in self.CASES:
            with self.subTest(operation=operation, args=str(args)[:200]):
                result = self.run_op(operation, **args)
                self.assertEqual(result, self.direct(operation, args))
                self.assertIs(result['ok'], passed)

    def test_wrong_arguments_are_refused(self):
        for name, args in self.ARGUMENTS.items():
            required, optional = RULES[name]
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in required:
                self.invalid(name, **{key: value for key, value in args.items() if key != field})
            for field, rule in {**required, **optional}.items():
                for value in not_valid(rule):
                    self.invalid(name, **{**args, field: value})

    def test_a_result_that_is_not_safe_is_never_returned(self):
        for operation, args in self.ARGUMENTS.items():
            honest = self.run_op(operation, **args)
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'no'):
                    self.unsafe(operation, {**honest, flag: value})
                self.unsafe(operation, {key: value for key, value in honest.items() if key != flag})

    def test_refused_values(self):
        for operation, args in self.REFUSED:
            self.failure(operation, **args)

    def test_bad_plans_are_results(self):
        for made in ({}, {'x': 1}, *self.BAD_PLANS):
            with self.subTest(str(made)[:200]):
                result = self.run_op('bom.audit_plan', plan=made)
                self.assertIs(result['ok'], False)
                self.assertTrue(result['violations'])


if __name__ == '__main__':
    unittest.main()
