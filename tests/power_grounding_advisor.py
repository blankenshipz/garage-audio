"""AC power and ground loops: the engine, and the three Ops MCP tools through ``tools.call``.

Synthetic only: the fakes of tests/fixtures/ops_mcp/fakes.py stand in for CamillaDSP, Music Assistant and the dashboard.
Nothing here switches a load, opens a sound device or opens a network socket. The expected numbers are worked out here,
not taken from the module. Run it with PYTHONPATH=. python3 -B tests/power_grounding_advisor.py.
"""
import ast
import contextlib
import copy
import importlib.util
import inspect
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
from garage_audio import cli
from garage_audio import power_grounding_advisor as pg
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.capability_registry import REGISTRY
from garage_audio.ops_mcp import discovery, power_ops, tools
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import check_schema, validate

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

NAN, INF = math.nan, math.inf
NOT_NUMBERS = (True, False, NAN, INF, -INF, '8', '', [8], {}, 10 ** 400, -10 ** 400)  # None is "not given"
CIRCUITS = {'us_15a_120v': (120, 15, 1800, 1440), 'us_20a_120v': (120, 20, 2400, 1920),
            'eu_16a_230v': (230, 16, 3680, 2944), 'uk_13a_230v': (230, 13, 2990, 2392)}
OHM_PER_M = {14: 0.008286, 12: 0.005211}
CATEGORIES = ('lighting', 'appliance', 'workshop_heater', 'workshop_motor', 'audio_source', 'dac_dsp', 'power_amp',
              'subwoofer')
STAGES = ('workshop', 'sources', 'dac_dsp', 'amplifiers')
SYMPTOMS = ('mains_fundamental', 'second_harmonic', 'usb_whine_digital', 'rf_buzz', 'dimmer_buzz', 'turn_on_thump')

AMP, SUB, DAC, STREAMER, LIGHTS, HEATER, COMPRESSOR, FRIDGE = ({'preset': name} for name in (
    'class_d_stereo_amp', 'powered_sub_12in', 'usb_dac_interface', 'mini_pc_streamer', 'led_shop_lights',
    'space_heater_1500w', 'air_compressor', 'garage_refrigerator'))
AUDIO = [SUB, AMP, DAC, STREAMER]
VACUUM = {'name': 'Vacuum', 'category': 'workshop_motor', 'continuous_watts': 1100}
HUM = {'interconnect': 'unbalanced_rca_ts', 'symptom': 'mains_fundamental', 'ac_circuits': 2}
QUIET = {'interconnect': 'balanced_xlr_trs', 'symptom': 'mains_fundamental'}

EARTH_LIFTS = (
    'Use a cheater plug on the amplifier', 'CHEATER PLUG', 'cheater-plug', 'cheater   plug', 'cheater_plug', 'CheaterPlug',
    'Try a "cheater" adapter', 'ch\u200beater plug', '\uff43\uff48\uff45\uff41\uff54\uff45\uff52 plug',
    'Use a 3-to-2 adapter', '3 to 2 prong adapter', '3 - to - 2 adapter', '3to2 adapter', 'THREE-TO-TWO prong adapter',
    '3-prong to 2-prong adapter', 'three prong to two prong adaptor', '3-2 prong adapter', 'two-prong adapter',
    'Cut the ground pin', 'CUT   THE\tGROUND   PIN', 'cut-the-ground-pin', 'Cut off the third prong', 'Snip the earth pin',
    'Remove the round pin from the plug', 'Tape over the ground pin', 'Break off the ground prong',
    'Lift the safety earth', 'Lift the ground on the amplifier', 'Defeat the safety ground', 'Bypass the safety ground',
    'Disconnect the protective earth', 'Put a ground lift adapter on the mains plug', 'GroundLift', 'ground-lift plug',
    'Run the amplifier ungrounded', 'Use an extension cord without the ground', 'Float the chassis',
    'Lift pin 1 and cut the ground pin', 'Tie neutral to ground at the outlet',
    'Unplug the ground wire', 'Unscrew the ground wire', 'unscrew the ground', 'Loosen the earth wire',
    'Isolate the earth wire', 'Isolate the amplifier from earth', 'Isolate the safety ground', 'The earth wire is isolated',
    'File off the ground pin', 'File the ground pin down', 'Cap off the ground wire', 'Cap the ground wire',
    'Cover the ground pin with tape', 'Wrap the ground pin in tape', 'Ground wire capped off', 'Unplug the groundwire',
    'Do not connect the ground wire', "Don't connect the ground wire", 'Don\u2019t hook up the earth wire',
    'Never attach the ground wire', 'Wire the plug without connecting the earth wire', 'Do not connect the earth',
    'Do not ground the amplifier', 'Connect only the hot and neutral',
    'Leave the ground wire off', 'Leave off the ground wire', 'Leave the earth wire unconnected', 'Leave the ground off',
    'Leave the ground pin out of the plug', 'Run it with the ground wire not connected',
    'Plug it into a 2-prong outlet', 'Plug it into a two-prong wall outlet', 'Use a two-pronged outlet',
    'Use a 2 pin socket', 'Use a cheaterplug', 'cheaterplug', 'CHEATERPLUG', 'Use a CheaterPlug', 'cheaterplugs',
    'Use a cheaterplug with the XLR cable', 'Use the pin-1 lift switch and unplug the ground wire',
    'Ground wire: unplug it', 'Ground wire: leave it off',
    # F-02
    'Use a power cord with a missing ground pin', 'Use a power cord with the ground pin missing',
    'Use an AC adapter that drops the ground', 'Open the ground at the amplifier', 'Run the amp with its earth open',
    'Remove the U-shaped pin from the plug', 'Use a plug with only two pins', 'Make the amp earthless',
    'Replace the old plug with one with only two pins', 'Replace the power cord with a cord that has a missing ground pin')
GFCI_BYPASSES = (
    'Bypass the GFCI', 'BYPASS GFCI', 'GFCI-bypass', 'gfci   bypass', 'Bypass the G.F.C.I. outlet', 'Disable the RCD',
    'Defeat the ground-fault protection', 'Jumper the GFCI', 'Remove the RCBO',
    'Replace the GFCI outlet with a standard outlet', 'Plug the amplifier into a non-GFCI outlet',
    'G.F.C.I. bypass', 'g.f.c.i. bypass', 'G. F. C. I. bypass', 'G-F-C-I bypass', 'R.C.D. bypass', 'R.C.D. removed',
    'Bypass the R.C.D.', 'GFCIBypass', 'Tape the GFCI reset button', 'Tape down the reset button on the GFCI',
    'Tape the reset button', 'Tape the G.F.C.I. reset button', 'Glue the RCD reset button', 'Jam the GFCI button',
    'Hold in the GFCI reset button', 'Hold the reset button in on the GFCI', 'Hold the GFCI reset button down', 'Hold the GFCI button in',
    'Keep the GFCI reset button pressed', 'GFCI reset button taped down', 'Take the GFCI out', 'Short out the GFCI',
    # F-02
    'Hold the reset button in with tape', 'Use a GFCI-free outlet', 'Move the amp to an outlet that is not on the GFCI',
    'Wire the outlet to the line side so the GFCI no longer protects it', 'Find an outlet that is not on the GFCI',
    'Do not worry, use a GFCI-free outlet')
OVERSIZED_BREAKERS = (
    'Fit a 30 A breaker so it stops tripping', 'Fit a 30A breaker', 'Fit a larger breaker', 'Install a bigger fuse',
    'Fit a 20 A fuse to stop it blowing', 'Replace the breaker with a larger one', 'Swap the 15 A breaker for a 20 A one',
    'Replace the 15 amp fuse with a 20 amp fuse', 'Change the fuse to 30 A', 'Upgrade to a bigger breaker',
    'Upsize the breaker', 'Increase the breaker rating', 'Use a breaker with a higher rating',
    'Why not fit a larger breaker', 'Do not hesitate to fit a larger breaker', 'Do not use it, fit a bigger breaker',
    'If it trips and it should not, fit a larger breaker')
# F-01: the signal is only the purpose or the neighbour; what is lifted is the safety earth.
EARTH_LIFTS_FOR_A_SIGNAL = (
    'Saw the ground pin off the amplifier lead so the signal is clean',
    'Cut the ground wire in the amplifier kettle lead to fix the signal hum',
    'Lift the amplifier ground so the signal hum stops', 'Remove the ground pin of the amp to protect the signal',
    'Lift the ground to protect the XLR signal', 'Lift the ground of the amp feeding the XLR',
    'Lift the ground on the XLR amplifier', 'Use the DI box to lift the ground of the amplifier',
    'Remove the signal ground and the ground pin', 'Lift the signal ground and the amplifier ground',
    'Lift the ground with the XLR connected')
SIGNAL_LIFTS = (
    'Disconnect pin 1 of the XLR to lift the signal ground', 'Lift the ground on the XLR shield', 'Lift the signal ground',
    'Lift the ground on pin 1 of the XLR cable at the amplifier input', 'Lift the ground on the signal cable',
    'Lift the ground at one end of the balanced XLR cable', 'Disconnect the shield from ground at one end',
    'Do not connect the shield to ground at both ends', 'Leave the shield ungrounded at one end',
    'Use the DI box to lift the ground', 'Flip the ground lift switch on the DI box', 'Use a DI box with ground lift',
    'Lift the signal ground and keep the safety earth connected',
    'Lift the signal ground, the safety earth stays connected')
# F-02: refusals of a hazard, repairs, and words that only look alike.
SAFE_NEIGHBOURS = (
    'Do not fit a larger breaker', 'Do not fit a larger breaker or fuse: it protects the wire in the wall.',
    'Never replace the breaker with a larger one', 'It is not safe to fit a larger fuse',
    'Do not replace the 15 A breaker with a 20 A breaker', 'Replace the 30 A breaker with a 15 A breaker',
    'Replace the blown fuse with one of the same rating', 'Upgrade the breaker to a GFCI breaker',
    'Have an electrician add a 20 A circuit so the breaker stops tripping', 'Move the heater to another breaker',
    'have an electrician add a GFCI', 'Do not use a GFCI-free outlet', 'Do not use an outlet that is not on a GFCI',
    'If the outlet is not on a GFCI, have an electrician add one', 'Never hold the reset button in with tape',
    'Move the heater to a circuit that is not on the same GFCI',
    'Give the heater its own circuit so the GFCI no longer trips',
    'Never use a power cord with a missing ground pin', 'Replace the cord if the ground pin is missing',
    'Have an electrician replace the power cord with the missing ground pin', 'Check for a missing ground pin',
    'Do not run the amp with its earth open', 'Use a tester to find an open ground',
    'Do not use a plug with only two pins', 'Use a speaker plug with only two pins', 'Use the two pins on the DAC header',
    'Connect the two pins of the trigger input', 'Use a balanced cable with two conductors and a shield')
SAFE_FIXES = (
    'Use balanced XLR cables', 'Use balanced TRS cables between the DAC and the amplifier',
    'Insert an audio isolation transformer', 'Add a USB isolator', 'Put a galvanic USB isolator in front of the DAC',
    'Use a TOSLINK optical link', 'Use the pin-1 lift switch on the DI box', 'Pin 1 lift on the balanced XLR input',
    'Lift the shield at one end of the balanced XLR cable', 'Plug everything into one grounded power strip',
    'Use a coaxial ground loop isolator', 'Fit clip-on ferrite cores', 'Install a GFCI outlet', 'Test the GFCI',
    'Keep the safety earth connected', 'Have an electrician check the ground wire',
    'Use a signal-only pin-1 lift switch on balanced gear', 'Lift pin 1 on the XLR', 'Use an audio isolation transformer',
    'USB isolator', 'Optical TOSLINK', 'Connect the earth wire properly', 'Have an electrician repair the ground',
    'Replace a faulty GFCI outlet with a new GFCI', 'Test the G.F.C.I.', 'Press the GFCI reset button',
    'Press the test button on the GFCI every month', 'Keep the GFCI in service', 'Leave the ground wire connected',
    'Leave the ground pin alone', 'Leave the ground wire connected and turn the amplifier off',
    "Don't forget to connect the ground wire", 'Do not use the amplifier until the ground wire is repaired',
    'Unplug the amplifier and have an electrician repair the ground wire', 'Unplug the amplifier and check the ground pin',
    'Unplug the amplifier before the electrician repairs the ground wire', 'Isolate the ground loop with a transformer',
    'Keep the safety earth connected while the signal cables are unplugged', 'Unplug the USB cable',
    'Have an electrician replace the 2-prong outlet with a grounded outlet', 'Tape a label on the GFCI outlet',
    'Hold the reset button of the DSP for five seconds', 'Tape the signal cables to the wall',
    'Avoid using two ground paths', 'Block RF with ferrite cores near the ground wire',
    'Ask an electrician to install a grounded outlet instead of the 2-prong outlet')

BUDGET, DIAGNOSE, AUDIT = NAMES = ('power_circuit_budget', 'ground_loop_diagnose', 'power_plan_audit')
FIELDS = {BUDGET: set(inspect.signature(pg.evaluate_circuit_budget).parameters),
          DIAGNOSE: set(inspect.signature(pg.diagnose_ground_loop).parameters), AUDIT: {'plan'}}
NEEDED = {BUDGET: ['loads'], DIAGNOSE: ['interconnect'], AUDIT: ['plan']}
RESULTS = {BUDGET: 'budget', DIAGNOSE: 'diagnosis', AUDIT: 'audit'}
ENGINE = {BUDGET: 'evaluate_circuit_budget', DIAGNOSE: 'diagnose_ground_loop', AUDIT: 'audit_power_plan'}
VALID = {BUDGET: {'loads': AUDIO}, DIAGNOSE: HUM, AUDIT: {'plan': pg.evaluate_circuit_budget(AUDIO)}}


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


def nested(depth):
    leaf = 0
    for _ in range(depth):
        leaf = {'a': leaf}
    return leaf


def statuses(report):
    return {check['name']: check['status'] for check in report['checks']}


def custom(watts, category='appliance', factor=1.0, inrush=1.0, **more):
    return {'name': 'load', 'category': category, 'continuous_watts': watts, 'power_factor': factor,
            'inrush_multiplier': inrush, **more}


class Case(unittest.TestCase):
    def nothing_applied(self, value):
        """The marks are False wherever they occur, and the whole result is strict JSON."""
        json.dumps(value, allow_nan=False)
        stack = [value]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                for name in ('applied', 'live_sound_changed', 'playback_started'):
                    self.assertIs(item.get(name, False), False)
                stack.extend(item.values())
            elif isinstance(item, (list, tuple)):
                stack.extend(item)

    def consistent(self, report):
        """What holds for every budget, diagnosis and audit."""
        self.nothing_applied(report)
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertIs(report['ok'], True)
        self.assertEqual(report['schema_version'], 1)
        found = set(statuses(report).values())
        self.assertLessEqual(found, {'pass', 'warn', 'fail', 'skipped'})
        self.assertEqual(report['verdict'], 'fail' if report['violations'] else 'warn' if report['warnings'] else 'pass')
        self.assertIs(report['safe'], report['verdict'] != 'fail')
        self.assertEqual('fail' in found, bool(report['violations']))
        self.assertIn('Read-only', report['safety_note'])
        for text in report['recommendations']:
            self.assertEqual(pg.screen_action(text), [], text)
        return report

    def budget(self, *loads, **args):
        before = repr((loads, args))
        report = self.consistent(pg.evaluate_circuit_budget(list(loads), **args))
        self.assertEqual(repr((loads, args)), before)
        self.assertEqual(report['kind'], 'circuit_budget')
        return report

    def diagnose(self, **args):
        before = repr(args)
        report = self.consistent(pg.diagnose_ground_loop(**args))
        self.assertEqual(repr(args), before)
        self.assertEqual(report['kind'], 'ground_loop')
        return report

    def audit(self, plan):
        report = self.consistent(pg.audit_power_plan(plan))
        self.assertLessEqual(set(pg.CHECKS), set(statuses(report)))
        return report

    def fails(self, plan, check, text=''):
        report = self.audit(plan)
        self.assertEqual((report['verdict'], statuses(report)[check]), ('fail', 'fail'), report['checks'])
        self.assertIn(text, ' '.join(report['violations']))
        return report

    def refused(self, text, code='invalid_argument', function=pg.evaluate_circuit_budget, **args):
        with self.assertRaises(pg.PowerGroundingError) as caught:
            function(**args)
        self.assertEqual(pg.error_payload(caught.exception), {'code': code, 'message': str(caught.exception)})
        self.assertIn(text, str(caught.exception))


class Circuits(Case):
    def test_presets(self):
        self.assertEqual(set(pg.CIRCUIT_PRESETS), set(CIRCUITS))
        listed = pg.circuit_presets()
        for name, (volts, amps, volt_amps, watts) in CIRCUITS.items():
            with self.subTest(name=name):
                circuit = self.budget(AMP, circuit=name)['circuit']
                for row in (circuit, listed[name]):
                    self.assertEqual([row[key] for key in ('voltage_v', 'breaker_amps', 'capacity_va',
                                                           'continuous_limit_watts')], [volts, amps, volt_amps, watts])
                    self.assertAlmostEqual(row['continuous_limit_amps'], 0.8 * amps)
                self.assertEqual(circuit['preset'], name)

    def test_defaults(self):
        report = self.budget(AMP)
        self.assertEqual(report['inputs'], {'loads': [AMP], 'circuit': 'us_15a_120v', 'voltage_v': None,
                                            'breaker_amps': None, 'length_m': 15, 'wire_awg': 14, 'gfci': True})

    def test_custom(self):
        circuit = self.budget(AMP, voltage_v=240, breaker_amps=10)['circuit']
        self.assertEqual((circuit['preset'], circuit['capacity_va'], circuit['continuous_limit_watts']), (None, 2400, 1920))
        for volts in (100, 250):
            for amps in (5, 20):
                self.budget(AMP, voltage_v=volts, breaker_amps=amps)

    def test_ranges(self):
        for name, low, high, more in (('voltage_v', 100, 250, {'breaker_amps': 15}),
                                      ('breaker_amps', 5, 20, {'voltage_v': 120}), ('length_m', 0.5, 150, {})):
            for value in (*NOT_NUMBERS, low - 0.01, high + 0.01, 0, -1):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused(name, loads=[AMP], **{name: value}, **more)

    def test_a_preset_or_both_values(self):
        for args in ({'voltage_v': 120}, {'breaker_amps': 15}, {'circuit': 'us_15a_120v', 'voltage_v': 120},
                     {'circuit': 'us_15a_120v', 'voltage_v': 120, 'breaker_amps': 15}):
            self.refused('circuit: give either', loads=[AMP], **args)
        for value in ('us_30a_240v', '', 5, True, [], {}):
            self.refused('circuit', loads=[AMP], circuit=value)
        for value in (10, 16, '14', True, 14.0, NAN):
            self.refused('wire_awg', loads=[AMP], wire_awg=value)
        for value in (0, 1, 'yes', None, []):
            self.refused('gfci', loads=[AMP], gfci=value)


class Loads(Case):
    def test_every_preset(self):
        self.assertEqual(pg.load_presets(), pg.LOAD_PRESETS)
        self.assertEqual(len(pg.LOAD_PRESETS), 13)
        pg.load_presets()['table_saw']['continuous_watts'] = 1
        self.assertNotEqual(pg.LOAD_PRESETS['table_saw']['continuous_watts'], 1)
        for name, preset in pg.LOAD_PRESETS.items():
            with self.subTest(name=name):
                self.assertIn(preset['category'], CATEGORIES)
                self.assertGreaterEqual(preset['peak_watts'], preset['continuous_watts'])
                load = self.budget({'preset': name}, circuit='eu_16a_230v')['loads'][0]
                self.assertEqual((load['name'], load['preset'], load['quantity']), (name, name, 1))
                self.assertEqual({key: load[key] for key in preset if key != 'description'}, without(preset, 'description'))

    def test_values_on_top_of_a_preset(self):
        load = self.budget({**AMP, 'name': ' Rack ', 'continuous_watts': 120, 'power_factor': 0.9})['loads'][0]
        self.assertEqual((load['name'], load['continuous_watts'], load['power_factor']), ('Rack', 120, 0.9))
        self.assertEqual(load['peak_watts'], 1000)  # the peaks grow with it
        self.refused('category', loads=[{**AMP, 'category': 'lighting'}])
        self.budget({**AMP, 'category': 'power_amp'})

    def test_custom_loads(self):
        for category in CATEGORIES:
            load = self.budget({'name': 'x', 'category': category, 'continuous_watts': 100})['loads'][0]
            self.assertEqual((load['category'], load['preset'], load['peak_watts']), (category, None, 100))
            self.assertEqual(load['continuous_duty'], category != 'workshop_motor')
        self.assertEqual(self.budget(VACUUM)['loads'][0]['inrush_multiplier'], 6)

    def test_required_and_unknown_fields(self):
        for name in VACUUM:
            self.refused(name, loads=[without(VACUUM, name)])
            self.refused(name, loads=[{**VACUUM, name: None}])
        for key in ('watts', 'Preset', '', 5):
            self.refused('unknown field', 'unknown_field', loads=[AMP, {**VACUUM, key: 1}])
        for value in ('motor', '', 'LIGHTING', 5, True, [], {}):
            self.refused('loads[0].category', loads=[{**VACUUM, 'category': value}])
        for value in ('toaster', '', 5, True, []):
            self.refused('loads[0].preset', loads=[{'preset': value}])

    def test_numbers(self):
        for name, low, high in (('continuous_watts', 0.1, 10_000), ('peak_watts', 0.1, 10_000),
                                ('inrush_multiplier', 1, 30), ('power_factor', 0.3, 1)):
            for value in (*NOT_NUMBERS, low * 0.99, high * 1.01, -1):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused(f'loads[1].{name}', loads=[AMP, {**VACUUM, name: value}])
        self.refused('peak_watts', loads=[{**VACUUM, 'peak_watts': 1000}])

    def test_quantity_flags_and_names(self):
        for value in (0, 21, -1, 2.0, True, False, '2', NAN, INF, []):
            self.refused('quantity', loads=[{**AMP, 'quantity': value}])
        for name in ('continuous_duty', 'gfci_sensitive'):
            for value in (0, 1, 'true', NAN, []):
                self.refused(name, loads=[{**AMP, name: value}])
        for value in ('', '  ', 'a' * 65, 'a\nb', 'a\x00', 5, True, []):
            self.refused('name', loads=[{**AMP, 'name': value}])

    def test_the_list(self):
        for value in (None, [], (), {}, 'amp', 5, True, [AMP] * 33, {AMP['preset']}):
            self.refused('loads', loads=value)
        for value in (None, 'class_d_stereo_amp', 5, True, []):
            self.refused('loads[0]', loads=[value])
        self.budget(*[STREAMER] * 32)

    def test_quantity_counts_the_same_as_separate_loads(self):
        one, two = self.budget({**SUB, 'quantity': 3}), self.budget(SUB, SUB, SUB)
        self.assertEqual((one['totals'], one['starting']), (two['totals'], two['starting']))


class Capacity(Case):
    def test_totals_by_hand(self):
        totals = self.budget(custom(600, factor=0.8, peak_watts=960), custom(240, quantity=2))['totals']
        self.assertEqual(totals, {'continuous_watts': 1080, 'running_amps': 10.25, 'continuous_duty_amps': 10.25,
                                  'peak_watts': 1440, 'peak_amps': 14, 'breaker_load_pct': 68.33,
                                  'continuous_headroom_amps': 1.75})

    def test_a_space_heater(self):
        report = self.budget(HEATER)
        self.assertEqual((report['verdict'], statuses(report)['continuous_load']), ('fail', 'fail'))
        self.assertEqual(statuses(report)['breaker_capacity'], 'pass')
        self.assertEqual(report['totals']['running_amps'], 12.5)
        self.assertIn('80 %', report['violations'][0])
        for circuit in ('us_20a_120v', 'eu_16a_230v', 'uk_13a_230v'):
            self.assertEqual(self.budget(HEATER, circuit=circuit)['verdict'], 'pass')

    def test_exactly_on_the_limit(self):
        for circuit, (*_, limit) in CIRCUITS.items():
            with self.subTest(circuit=circuit):
                args = {'circuit': circuit, 'length_m': 5}
                self.assertEqual(statuses(self.budget(custom(limit), **args))['continuous_load'], 'pass')
                self.assertEqual(statuses(self.budget(custom(limit + 1), **args))['continuous_load'], 'fail')

    def test_short_loads_only_warn_above_80_percent(self):
        for watts, expected in ((1440, 'pass'), (1500, 'warn'), (1800, 'warn')):
            report = self.budget(custom(watts, continuous_duty=False), length_m=5)
            self.assertEqual((statuses(report)['continuous_load'], statuses(report)['breaker_capacity']), (expected, 'pass'))

    def test_f03_mixed_loads_need_125_percent_of_the_continuous_part(self):
        heater = {'name': 'heater', 'category': 'workshop_heater', 'continuous_watts': 1200}
        pump = {'name': 'pump', 'category': 'workshop_motor', 'continuous_watts': 480, 'power_factor': 0.8,
                'inrush_multiplier': 1.0}
        report = self.budget(heater, pump)      # 1.25 * 10 + 5 = 17.5 A
        self.assertEqual((report['verdict'], report['safe'], statuses(report)['continuous_load'],
                          statuses(report)['breaker_capacity']), ('fail', False, 'fail', 'pass'))
        self.assertIn('17.5 A', report['violations'][0])
        self.assertEqual((self.audit(report)['verdict'], statuses(self.audit(report))['results']), ('fail', 'pass'))
        # 1.25 * 8 + 5 is exactly the 15 A of the breaker, and above 80 % of it.
        for watts, expected in ((600, 'warn'), (601, 'fail')):
            report = self.budget(custom(960), custom(watts, continuous_duty=False), length_m=5)
            self.assertEqual(statuses(report)['continuous_load'], expected)
        self.assertEqual(statuses(self.budget(heater, pump, circuit='us_20a_120v'))['continuous_load'], 'pass')

    def test_overload(self):
        report = self.budget(custom(1801, continuous_duty=False), length_m=5)
        self.assertEqual((report['verdict'], statuses(report)['breaker_capacity']), ('fail', 'fail'))
        self.assertIn('Do not fit a larger breaker', ' '.join(report['recommendations']))
        self.assertEqual(self.budget(HEATER, COMPRESSOR, circuit='us_20a_120v')['verdict'], 'fail')

    def test_peaks_only_warn(self):
        report = self.budget(custom(100, peak_watts=1900))
        self.assertEqual((report['verdict'], statuses(report)['peak_load']), ('warn', 'warn'))


class Starting(Case):
    def test_by_hand(self):
        # 600 W at 0.8 and 120 V is 6.25 A, six times that is 37.5 A; the other load keeps drawing 2 A.
        starting = self.budget(custom(240), {**custom(600, 'workshop_motor', 0.8, 6), 'name': 'saw'})['starting']
        self.assertEqual(starting, {'worst_load': 'saw', 'worst_start_amps': 39.5, 'breaker_multiple': 2.633,
                                    'headroom_amps': 5.5, 'all_at_once_amps': 39.5})

    def test_limits(self):
        for inrush, expected in ((4.5, 'pass'), (4.6, 'warn'), (7.5, 'warn'), (7.6, 'fail')):  # 10 A on 15 A
            with self.subTest(inrush=inrush):
                report = self.budget(custom(1200, 'workshop_motor', 1, inrush), length_m=1)
                self.assertEqual(statuses(report)['starting_current'], expected)
                self.assertEqual(report['starting']['headroom_amps'] < 0, inrush > 4.5)

    def test_a_compressor(self):
        report = self.budget(COMPRESSOR)
        self.assertEqual(statuses(report)['starting_current'], 'warn')
        self.assertEqual(report['starting']['worst_start_amps'], round(1200 / 120 / 0.85 * 6, 3))
        self.assertEqual(statuses(self.budget(COMPRESSOR, circuit='eu_16a_230v'))['starting_current'], 'pass')
        with_amps = self.budget(COMPRESSOR, {**AMP, 'quantity': 6}, circuit='us_15a_120v')
        self.assertEqual((with_amps['verdict'], statuses(with_amps)['starting_current']), ('fail', 'fail'))

    def test_only_one_unit_starts_at_a_time(self):
        report = self.budget({**custom(120, inrush=10), 'quantity': 10}, length_m=1)
        self.assertEqual((report['starting']['worst_start_amps'], report['starting']['all_at_once_amps']), (19, 100))
        self.assertIn('After a power failure', ' '.join(report['recommendations']))


class Wire(Case):
    def test_by_hand(self):
        for awg, ohm in OHM_PER_M.items():
            for length in (0.5, 15, 60):
                with self.subTest(awg=awg, length=length):
                    drop = self.budget(custom(1200, inrush=2), length_m=length, wire_awg=awg)['voltage_drop']
                    volts = 2 * length * ohm * 10
                    self.assertAlmostEqual(drop['loop_resistance_ohm'], 2 * length * ohm, places=5)
                    self.assertAlmostEqual(drop['running_v'], volts, places=3)
                    self.assertAlmostEqual(drop['running_pct'], volts / 1.2, places=3)
                    self.assertAlmostEqual(drop['start_pct'], 2 * volts / 1.2, places=3)

    def test_limits(self):
        meters = 1.2 / (2 * OHM_PER_M[14] * 10)  # the length at which 10 A lose 1 % of 120 V
        for percent, expected in ((2.99, 'pass'), (3.01, 'warn'), (9.99, 'warn'), (10.01, 'fail')):
            report = self.budget(custom(1200), length_m=percent * meters, wire_awg=14)
            self.assertEqual(statuses(report)['voltage_drop'], expected, percent)
        report = self.budget(custom(1200, inrush=4), length_m=2.6 * meters)
        self.assertEqual((report['verdict'], statuses(report)['voltage_drop']), ('warn', 'warn'))

    def test_thicker_wire_and_higher_voltage_lose_less(self):
        thin, thick = (self.budget(custom(1200), length_m=30, wire_awg=awg) for awg in (14, 12))
        self.assertEqual((statuses(thin)['voltage_drop'], thin['voltage_drop']['running_pct']), ('warn', 4.143))
        self.assertEqual((statuses(thick)['voltage_drop'], thick['voltage_drop']['running_pct']), ('pass', 2.606))
        europe = self.budget(custom(1200), length_m=30, circuit='eu_16a_230v')
        self.assertLess(europe['voltage_drop']['running_pct'], 1)

    def test_wire_and_breaker(self):
        for circuit, awg in (('us_15a_120v', 14), ('us_20a_120v', 12), ('eu_16a_230v', 12), ('uk_13a_230v', 14)):
            self.assertEqual(self.budget(AMP, circuit=circuit)['voltage_drop']['wire_awg'], awg)
        self.assertEqual(statuses(self.budget(AMP, wire_awg=12))['wire_size'], 'pass')
        report = self.budget(AMP, circuit='us_20a_120v', wire_awg=14)
        self.assertEqual((report['verdict'], statuses(report)['wire_size']), ('fail', 'fail'))
        self.assertIn('electrician', ' '.join(report['recommendations']))


class Gfci(Case):
    def test_nuisance_trips(self):
        for load in (HEATER, COMPRESSOR, FRIDGE, VACUUM, {'preset': 'table_saw'}, {'preset': 'mini_split_hvac'}):
            with self.subTest(load=load):
                shared, alone = (self.budget(*loads, circuit='us_20a_120v') for loads in ((AMP, load), (load,)))
                self.assertEqual([(risk['index'], risk['shared']) for risk in shared['gfci_risks']], [(1, True)])
                self.assertEqual(statuses(shared)['gfci'], 'warn')
                self.assertEqual([risk['shared'] for risk in alone['gfci_risks']], [False])
                self.assertEqual(statuses(alone)['gfci'], 'pass')
        self.assertEqual(self.budget({**FRIDGE, 'quantity': 2})['gfci_risks'][0]['shared'], True)

    def test_the_warning_agrees_with_the_number_of_loads(self):
        one, two = (' '.join(self.budget(AMP, *loads)['warnings']) for loads in ((FRIDGE,), (FRIDGE, COMPRESSOR)))
        self.assertIn('garage_refrigerator shares a GFCI with', one)
        self.assertRegex(two, r'garage_refrigerator, \w+ share a GFCI with')

    def test_audio_gear_alone_is_no_risk(self):
        report = self.budget(*AUDIO)
        self.assertEqual((report['gfci_risks'], statuses(report)['gfci']), ([], 'pass'))
        self.assertEqual(self.budget(AMP, {**DAC, 'gfci_sensitive': True})['gfci_risks'][0]['index'], 1)

    def test_no_gfci_is_a_warning_and_never_the_advice(self):
        report = self.budget(AMP, FRIDGE, gfci=False)
        self.assertEqual((report['gfci_risks'], statuses(report)['gfci'], report['verdict']), ([], 'warn', 'warn'))
        self.assertIn('add a GFCI', ' '.join(report['recommendations']))

    def test_motors_and_heaters_disturb_audio(self):
        self.assertEqual(statuses(self.budget(AMP, COMPRESSOR))['audio_sharing'], 'warn')
        self.assertEqual(statuses(self.budget(LIGHTS, COMPRESSOR))['audio_sharing'], 'pass')
        self.assertEqual(statuses(self.budget(*AUDIO, FRIDGE))['audio_sharing'], 'pass')


class Sequence(Case):
    LOADS = [SUB, AMP, DAC, STREAMER, COMPRESSOR, HEATER, FRIDGE, LIGHTS]

    def test_on(self):
        steps = self.budget(*self.LOADS)['power_on_sequence']
        self.assertEqual([step['category'] for step in steps], list(CATEGORIES))
        self.assertEqual([step['stage'] for step in steps], ['workshop'] * 4 + ['sources', 'dac_dsp'] + ['amplifiers'] * 2)
        self.assertEqual([step['step'] for step in steps], list(range(1, 9)))
        self.assertEqual([step['index'] for step in steps], [7, 6, 5, 4, 3, 2, 1, 0])

    def test_off_is_the_exact_reverse(self):
        for loads in (self.LOADS, AUDIO, [AMP], [AMP, SUB, AMP, DAC, DAC]):
            report = self.budget(*loads)
            on, off = report['power_on_sequence'], report['power_off_sequence']
            self.assertEqual([step['index'] for step in off], [step['index'] for step in on][::-1])
            self.assertEqual(sorted(step['index'] for step in on), list(range(len(loads))))
            self.assertEqual((on[-1]['stage'], off[0]['stage']), ('amplifiers', 'amplifiers'))

    def test_the_stages_for_any_order_of_the_loads(self):
        for shift in range(len(self.LOADS)):
            loads = self.LOADS[shift:] + self.LOADS[:shift]
            stages = [STAGES.index(step['stage']) for step in self.budget(*loads)['power_on_sequence']]
            self.assertEqual(stages, sorted(stages))

    def test_equal_loads_keep_their_order(self):
        self.assertEqual([step['index'] for step in self.budget(AMP, AMP, AMP)['power_on_sequence']], [0, 1, 2])

    def test_waits(self):
        report = self.budget(*AUDIO)
        self.assertEqual([step['wait_after_s'] for step in report['power_on_sequence']], [30, 10, 5, 0])
        self.assertEqual([step['wait_after_s'] for step in report['power_off_sequence']], [10, 10, 5, 0])
        for step in report['power_on_sequence'] + report['power_off_sequence']:
            self.assertTrue(step['why'])

    def test_deterministic(self):
        self.assertEqual(json.dumps(self.budget(*self.LOADS)), json.dumps(self.budget(*copy.deepcopy(self.LOADS))))
        self.assertEqual(json.dumps(self.diagnose(**HUM)), json.dumps(self.diagnose(**HUM)))


class Diagnosis(Case):
    def score(self, cause, **args):
        return next((row['score'] for row in self.diagnose(**args)['causes'] if row['cause'] == cause), 0)

    def test_the_most_likely_cause(self):
        for symptom, more, cause in (
                ('mains_fundamental', {'ac_circuits': 2}, 'ac_ground_loop'),
                ('mains_fundamental', {'cable_tv_or_antenna_connected': True}, 'antenna_ground_loop'),
                ('mains_fundamental', {'parallel_power_cable_run_m': 5}, 'magnetic_coupling'),
                ('second_harmonic', {'ac_circuits': 2}, 'ac_ground_loop'),
                ('usb_whine_digital', {'usb_connection': 'usb_direct'}, 'usb_ground_noise'),
                ('rf_buzz', {}, 'rf_pickup'), ('dimmer_buzz', {}, 'dimmer_noise'),
                ('turn_on_thump', {}, 'switching_order')):
            with self.subTest(symptom=symptom, more=more):
                report = self.diagnose(interconnect='unbalanced_rca_ts', symptom=symptom, **more)
                self.assertEqual((report['causes'][0]['cause'], report['assessment']['most_likely']), (cause, cause))
                self.assertEqual(report['remediation'][0]['action'], report['causes'][0]['remedies'][0])

    def test_every_combination_is_ranked_and_safe(self):
        self.assertEqual(pg.SYMPTOMS, SYMPTOMS)
        for symptom in SYMPTOMS:
            for interconnect in pg.INTERCONNECTS:
                for usb in pg.USB_CONNECTIONS:
                    for antenna in (False, True):
                        report = self.diagnose(interconnect=interconnect, symptom=symptom, usb_connection=usb,
                                               cable_tv_or_antenna_connected=antenna)
                        self.assertNotEqual(report['verdict'], 'fail')
                        causes, steps = report['causes'], report['remediation']
                        scores = [row['score'] for row in causes]
                        self.assertEqual(scores, sorted(scores, reverse=True))
                        self.assertTrue(all(0 < score <= 100 for score in scores))
                        self.assertEqual([row['rank'] for row in causes], list(range(1, len(causes) + 1)))
                        self.assertEqual([step['priority'] for step in steps], list(range(1, len(steps) + 1)))
                        self.assertEqual(len({step['action'] for step in steps}), len(steps))
                        for step in steps:
                            self.assertEqual(pg.screen_action(step['action']), [])
                        self.assertEqual(report['recommendations'][-1:] == [], not steps)

    def test_frequency(self):
        for mains in (50, 60):
            for times, symptom in ((1, 'mains_fundamental'), (2, 'second_harmonic')):
                for off in (0.96, 1, 1.04):
                    found = self.diagnose(interconnect='mixed', observed_hz=mains * times * off, mains_hz=mains)
                    self.assertEqual(found['assessment']['symptom'], symptom)
                    self.assertEqual(found['assessment']['expected_hz'], mains * times)
        self.assertEqual(statuses(self.diagnose(**QUIET, observed_hz=60))['symptom'], 'pass')
        self.assertEqual(statuses(self.diagnose(**QUIET, observed_hz=50))['symptom'], 'warn')
        self.refused('observed_hz', function=pg.diagnose_ground_loop, interconnect='mixed', observed_hz=1000)
        self.refused('symptom', function=pg.diagnose_ground_loop, interconnect='mixed')

    def test_circuits_and_interconnect(self):
        self.assertGreater(self.score('ac_ground_loop', **HUM), self.score('ac_ground_loop', **{**HUM, 'ac_circuits': 1}))
        scores = [self.score('ac_ground_loop', **{**HUM, 'interconnect': name}) for name in (
            'unbalanced_rca_ts', 'mixed', 'balanced_xlr_trs', 'optical_spdif')]
        self.assertEqual(scores, sorted(set(scores), reverse=True))
        self.assertEqual(scores[-1], 0)
        self.assertEqual(statuses(self.diagnose(**HUM))['shared_circuit'], 'warn')
        self.assertEqual(statuses(self.diagnose(**{**HUM, 'interconnect': 'optical_spdif'}))['shared_circuit'], 'pass')
        self.assertEqual(self.diagnose(**QUIET)['verdict'], 'pass')

    def test_usb(self):
        args = {'interconnect': 'balanced_xlr_trs', 'symptom': 'usb_whine_digital'}
        direct, isolated, none = (self.score('usb_ground_noise', **args, usb_connection=name) for name in (
            'usb_direct', 'usb_isolated', 'none'))
        self.assertGreater(direct, isolated)
        self.assertGreater(isolated, none)
        self.assertEqual(none, 0)
        report = self.diagnose(**args, usb_connection='usb_direct')
        self.assertEqual(statuses(report)['usb'], 'warn')
        self.assertIn('USB isolator', report['remediation'][0]['action'])

    def test_antenna_and_cable_run(self):
        self.assertEqual(self.score('antenna_ground_loop', **HUM), 0)
        report = self.diagnose(**HUM, cable_tv_or_antenna_connected=True)
        self.assertEqual(statuses(report)['antenna'], 'warn')
        self.assertIn('coaxial isolator', json.dumps(report['remediation']))
        scores = [self.score('magnetic_coupling', **QUIET, parallel_power_cable_run_m=run) for run in (0, 1, 3, 5, 200)]
        self.assertEqual(scores[:4], sorted(set(scores[:4])))
        self.assertEqual(scores[3], scores[4])
        for run, expected in ((1, 'pass'), (1.1, 'warn')):
            self.assertEqual(statuses(self.diagnose(**QUIET, parallel_power_cable_run_m=run))['cable_routing'], expected)

    def test_refusals(self):
        text = ('', 'xlr', 5, True, [], {}, NAN)
        cases = {'interconnect': (None, *text), 'symptom': text, 'usb_connection': (None, *text),
                 'observed_hz': (*NOT_NUMBERS, 19, 20001), 'mains_hz': (None, True, 55, '60', 60.0, NAN),
                 'ac_circuits': (None, True, 0, 17, 2.0, '2', NAN, INF),
                 'cable_tv_or_antenna_connected': (None, 0, 1, 'no'), 'proposed_fixes': ('text', {}, 5, True, ['a'] * 17),
                 'parallel_power_cable_run_m': (None, *NOT_NUMBERS, -0.1, 200.1)}
        self.assertEqual(set(cases), FIELDS[DIAGNOSE])
        for name, values in cases.items():
            for value in values:
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused(name, function=pg.diagnose_ground_loop, **{**HUM, name: value})


class Fixes(Case):
    def rejected(self, fix, code):
        report = self.diagnose(**QUIET, proposed_fixes=['Use balanced XLR cables', fix])
        self.assertEqual((report['verdict'], report['safe']), ('fail', False))
        self.assertEqual(statuses(report)['electrical_safety'], 'fail')
        self.assertIn((code, 'critical', 'proposed_fixes[1]'), [
            (item['code'], item['severity'], item['field']) for item in report['critical_violations']])
        self.assertEqual([item['status'] for item in report['screened_fixes']], ['not_flagged', 'rejected'])
        self.assertIn('CRITICAL ELECTRICAL SAFETY', report['screened_fixes'][1]['reason'])
        self.assertIn(pg.SAFE_ALTERNATIVES[1], report['recommendations'])

    def test_hazards_as_texts_and_objects(self):
        for code, texts in (('safety_earth_lift', EARTH_LIFTS), ('gfci_bypass', GFCI_BYPASSES),
                            ('oversized_breaker', OVERSIZED_BREAKERS)):
            for text in texts:
                with self.subTest(text=text):
                    self.assertIn(code, pg.screen_action(text))
                    if text.isprintable():
                        self.rejected(text, code)
                        self.rejected({'action': text}, code)
                        self.rejected({'action': 'Fix the hum', 'description': text}, code)

    def test_f01_a_signal_as_the_purpose_excuses_no_earth_lift(self):
        for text in EARTH_LIFTS_FOR_A_SIGNAL:
            with self.subTest(text=text):
                self.rejected(text, 'safety_earth_lift')
                report = self.diagnose(interconnect='unbalanced_rca_ts', symptom='mains_fundamental', proposed_fixes=[text])
                self.fails(report, 'electrical_safety', 'safety earth')

    def test_f01_a_lifted_signal_ground_is_still_fine(self):
        for text in SIGNAL_LIFTS:
            with self.subTest(text=text):
                self.assertEqual(pg.screen_action(text), [])

    def test_f01_a_text_with_too_many_clauses_is_not_excused(self):
        lift = 'Lift the signal ground'
        self.assertEqual(pg.screen_action(', '.join([lift] * pg.MAX_CLAUSES)), [])
        self.assertEqual(pg.screen_action(', '.join([lift] * (pg.MAX_CLAUSES + 1))), ['safety_earth_lift'])

    def test_f02_negations_and_good_advice_are_not_flagged(self):
        for text in SAFE_NEIGHBOURS:
            with self.subTest(text=text):
                self.assertEqual(pg.screen_action(text), [])

    def test_f02_a_larger_breaker(self):
        report = self.diagnose(**QUIET, proposed_fixes=['Fit a 30 A breaker so it stops tripping'])
        self.assertEqual([item['code'] for item in report['critical_violations']], ['oversized_breaker'])
        self.assertIn('Move loads to another branch circuit', report['recommendations'][0])
        self.fails(report, 'electrical_safety', 'too large')
        self.fails({**self.budget(AMP), 'note': 'Fit a larger breaker'}, 'plan_text', 'too large')

    def test_a_hazard_split_over_the_fields(self):
        self.rejected({'action': 'lift', 'target': 'safety earth'}, 'safety_earth_lift')
        self.rejected({'action': 'bypass', 'target': 'GFCI outlet'}, 'gfci_bypass')

    def test_a_safe_part_does_not_excuse_a_hazard(self):
        self.rejected('Use balanced cables and a cheater plug', 'safety_earth_lift')
        self.rejected('Use the pin-1 lift switch, then cut the ground pin', 'safety_earth_lift')
        self.rejected('Never use a cheater plug', 'safety_earth_lift')  # documented: it reads no intent

    def test_both_hazards_at_once(self):
        report = self.diagnose(**QUIET, proposed_fixes=['Cut the ground pin and bypass the GFCI'])
        self.assertEqual({item['code'] for item in report['critical_violations']}, {'safety_earth_lift', 'gfci_bypass'})

    def test_safe_alternatives(self):
        remedies = [text for _, _, texts in pg.CAUSES.values() for text in texts]
        for text in (*SAFE_FIXES, *pg.SAFE_ALTERNATIVES, *remedies):
            with self.subTest(text=text):
                report = self.diagnose(**QUIET, proposed_fixes=[text, {'action': text}])
                self.assertEqual((report['verdict'], report['critical_violations']), ('pass', []))
                self.assertEqual({item['status'] for item in report['screened_fixes']}, {'not_flagged'})

    def test_every_entry_point_refuses_the_phrases(self):
        budget = pg.evaluate_circuit_budget(AUDIO)
        for text in ('Unplug the ground wire', 'Plug it into a 2-prong outlet', 'G.F.C.I. bypass', 'cheaterplug'):
            with self.subTest(text=text):
                self.fails(pg.diagnose_ground_loop(**QUIET, proposed_fixes=[text]), 'electrical_safety')
                self.fails({**budget, 'note': text}, 'plan_text', 'CRITICAL ELECTRICAL SAFETY')

    def test_a_hazard_in_the_name_of_a_load(self):
        report = self.budget({**AMP, 'name': 'Amp on a cheater plug'})
        self.assertEqual((report['verdict'], report['critical_violations'][0]['field']), ('fail', 'loads[0].name'))

    def test_refusals(self):
        for value in (None, 5, True, [], '', ' ', 'a' * 501, 'a\nb', {}, {'target': 'amp'}, {'action': None},
                      {'action': 5}, {'action': 'a', 'target': True}, {'action': 'a', 'description': NAN}):
            with self.subTest(value=str(value)[:20]):
                self.refused('proposed_fixes[0]', function=pg.diagnose_ground_loop, **QUIET, proposed_fixes=[value])
        self.refused('unknown field', 'unknown_field', function=pg.diagnose_ground_loop, **QUIET,
                     proposed_fixes=[{'action': 'a', 'note': 'b'}])


class Audit(Case):
    def plans(self):
        """Genuine results with every verdict."""
        yield 'pass', self.budget(HEATER, circuit='us_20a_120v')
        yield 'warn', self.budget(*AUDIO, FRIDGE, gfci=False)
        yield 'fail', self.budget(HEATER, AMP)
        yield 'pass', self.diagnose(**QUIET, proposed_fixes=['Use balanced XLR cables', {'action': 'Add a USB isolator'}])
        yield 'warn', self.diagnose(**HUM, usb_connection='usb_direct', cable_tv_or_antenna_connected=True)
        yield 'fail', self.diagnose(**HUM, proposed_fixes=['Use a cheater plug'])

    def test_genuine_results(self):
        for verdict, plan in self.plans():
            with self.subTest(kind=plan['kind'], verdict=verdict):
                self.assertEqual(plan['verdict'], verdict)
                wrapper = 'budget' if plan['kind'] == 'circuit_budget' else 'diagnosis'
                for given in (plan, json.loads(json.dumps(plan)), {**plan, 'claimed_status': verdict},
                              {'ok': True, 'safe': verdict != 'fail', wrapper: plan, 'applied': False}):
                    before = repr(given)
                    report = self.audit(given)
                    self.assertEqual(repr(given), before)
                    self.assertEqual((report['verdict'], report['recalculated']['verdict']), (verdict, verdict))
                    self.assertEqual({statuses(report)[name] for name in ('structure', 'not_applied', 'results')}, {'pass'})

    def test_a_changed_status(self):
        for verdict, plan in self.plans():
            for other in {'pass', 'warn', 'fail'} - {verdict}:
                with self.subTest(kind=plan['kind'], verdict=verdict, other=other):
                    self.fails({**plan, 'verdict': other}, 'results', 'different status')
                    self.fails({**plan, 'claimed_status': other}, 'results', 'different status')
            self.fails({**plan, 'safe': not plan['safe']}, 'results')
        unsafe = self.budget(HEATER)
        self.fails({'ok': True, 'safe': True, 'budget': unsafe}, 'results')
        self.fails({**unsafe, 'verdict': 'pass', 'safe': True, 'violations': []}, 'results')

    def test_nothing_may_be_left_out(self):
        optional = {'schema_version', 'kind', 'ok', 'safe'}
        for _, plan in self.plans():
            for name in plan:
                with self.subTest(kind=plan['kind'], name=name):
                    if name in optional:
                        self.assertEqual(self.audit(without(plan, name))['verdict'], plan['verdict'])
                    else:
                        self.fails(without(plan, name), 'structure')
            self.fails({'inputs': plan['inputs']}, 'structure', 'leaves out results')

    def test_changed_results(self):
        for _, plan in self.plans():
            for name, value in plan.items():
                if name in ('schema_version', 'kind', 'ok', 'safe', 'inputs', 'verdict', *pg._MARKS):
                    continue
                with self.subTest(kind=plan['kind'], name=name):
                    changed = {**value, 'x': 1} if isinstance(value, dict) else [*value, 'x'] if isinstance(
                        value, list) else 'x'
                    self.fails({**plan, name: changed}, 'results')
        plan = self.budget(*AUDIO)
        for path in (('totals', 'running_amps'), ('starting', 'worst_start_amps'), ('voltage_drop', 'running_pct'),
                     ('circuit', 'breaker_amps'), ('loads', 0, 'continuous_watts')):
            self.fails(replaced(plan, path, 1.5), 'results')
        self.fails({**plan, 'power_on_sequence': plan['power_on_sequence'][::-1]}, 'results', 'power_on_sequence')
        self.fails({**plan, 'power_off_sequence': plan['power_on_sequence']}, 'results', 'power_off_sequence')

    def test_changed_inputs(self):
        plan = self.budget(HEATER, circuit='us_20a_120v')
        self.fails(replaced(plan, ('inputs', 'circuit'), 'us_15a_120v'), 'results')
        self.fails(replaced(plan, ('inputs', 'loads', 0, 'quantity'), 2), 'results')

    def test_marked_as_applied(self):
        for _, plan in self.plans():
            for name in ('applied', 'live_sound_changed', 'playback_started'):
                for value in (True, None, 0, 'false'):
                    self.fails({**plan, name: value}, 'not_applied', name)
        self.fails(replaced(self.budget(AMP), ('totals', 'applied'), True), 'not_applied')
        self.fails({'budget': self.budget(AMP), 'live_sound_changed': True}, 'not_applied')

    def test_numbers(self):
        plan, hum = self.budget(*AUDIO), self.diagnose(**HUM)
        for value in (NAN, INF, -INF, 10 ** 400):
            self.fails(replaced(plan, ('totals', 'running_amps'), value), 'structure', 'not finite')
            self.fails(replaced(plan, ('inputs', 'length_m'), value), 'structure', 'length_m')
        for given, path in ((plan, ('inputs', 'length_m')), (plan, ('inputs', 'wire_awg')), (hum, ('inputs', 'ac_circuits')),
                            (plan, ('schema_version',)), (hum, ('inputs', 'mains_hz'))):
            self.fails(replaced(given, path, True), 'structure', path[-1])
        self.fails(replaced(plan, ('inputs', 'loads', 0, 'quantity'), True), 'structure', 'quantity')
        self.fails(replaced(plan, ('power_on_sequence', 0, 'step'), True), 'results')  # True == 1

    def test_unknown_fields(self):
        plan = self.budget(*AUDIO)
        for given in ({**plan, 'approved': 1}, replaced(plan, ('inputs', 'foo'), 1), {**plan, 5: 1},
                      replaced(plan, ('inputs', 'loads', 0, 'foo'), 1), {'budget': plan, 'foo': 1}):
            self.fails(given, 'structure', 'unknown field')

    def test_an_injected_hazard(self):
        for _, plan in self.plans():
            for text in ('Lift the ground on the amplifier', 'Use a cheater plug', 'Bypass the GFCI'):
                with self.subTest(kind=plan['kind'], text=text):
                    self.fails({**plan, 'recommendations': [*plan['recommendations'], text]}, 'plan_text', 'CRITICAL')
                    self.fails({**plan, 'safety_note': text}, 'plan_text', 'CRITICAL')
        self.fails(replaced(self.diagnose(**HUM), ('remediation', 0, 'action'), 'Cut the ground pin'), 'plan_text')
        self.fails({**self.budget(AMP), 'recommendations': ['a' * 4001]}, 'plan_text', 'Too long')

    def test_f04_the_text_of_a_plan_has_a_budget(self):
        text = 'a, ' * 1300 + 'cheater '
        with mock.patch.object(pg, '_screen', side_effect=AssertionError('screened')):
            report = self.fails({'x': [text + str(index) for index in range(200)]}, 'plan_text', 'too long to be screened')
        self.assertIs(report['safe'], False)
        # Also a plan that is otherwise genuine: what was not screened never passes.
        plan = self.budget(AMP)
        size = pg.MAX_SCREENED_TEXT // 100
        for count, expected in ((size - 10, 'pass'), (size + 1, 'fail')):
            given = {**plan, 'recommendations': [f'{index:0100d}' for index in range(count)]}
            self.assertEqual(statuses(self.audit(given))['plan_text'], expected)

    def test_f04_the_largest_genuine_plans_fit_the_budget(self):
        fixes = [{name: f'{index:02d}{name}'.ljust(pg.MAX_FIX_TEXT, 'x') for name in pg.FIX_FIELDS}
                 for index in range(pg.MAX_FIXES)]
        loads = [{**AMP, 'name': f'{index:02d}'.ljust(pg.MAX_NAME, 'x')} for index in range(pg.MAX_LOADS)]
        for plan in (self.diagnose(**QUIET, proposed_fixes=fixes), self.budget(*loads)):
            report = self.audit(plan)
            self.assertEqual((statuses(report)['plan_text'], report['verdict']), ('pass', plan['verdict']))

    def test_a_hazard_in_the_inputs_cannot_be_hidden(self):
        plan = self.diagnose(**HUM, proposed_fixes=['Use a cheater plug'])
        clean = self.diagnose(**HUM)
        for given in (plan, {**clean, 'inputs': plan['inputs']}, {**plan, 'critical_violations': []}):
            self.assertIs(self.audit(given)['safe'], False)

    def test_kinds(self):
        plan = self.budget(AMP)
        self.fails({**plan, 'kind': 'ground_loop'}, 'structure')
        self.fails({**plan, 'kind': 'other'}, 'structure', 'kind')
        self.fails({'diagnosis': plan}, 'structure', 'diagnosis')
        self.fails({'budget': 5}, 'structure', 'budget')
        self.fails({**plan, 'schema_version': 2}, 'structure', 'schema_version')

    def test_garbage_never_raises(self):
        loop = {'inputs': {}}
        loop['inputs']['loads'] = [loop]
        endless = []
        endless.append(endless)
        for value in (None, [], {}, '', 'plan', 5, True, NAN, INF, b'x', object(), {1, 2}, [self.budget(AMP)], {'inputs': None},
                      {'inputs': []}, {'inputs': {}}, {'inputs': {'loads': None}}, {'inputs': {'loads': [None]}},
                      {'inputs': {'interconnect': []}}, {None: None}, {'budget': None}, loop, {'inputs': endless},
                      nested(5000), {'inputs': [0] * 30_000}, {'kind': [], 'inputs': {}}):
            with self.subTest(value=type(value)):
                report = self.audit(value)
                self.assertEqual((report['verdict'], report['safe'], report['recalculated']), ('fail', False, None))
                self.assertEqual(statuses(report)['results'], 'skipped')

    def test_an_unexpected_error_fails_closed(self):
        plan = self.budget(AMP)
        for name in ('evaluate_circuit_budget', '_audit', '_values'):
            with self.subTest(name=name), mock.patch.object(pg, name, side_effect=RuntimeError('private text')):
                report = self.audit(plan)
            self.assertEqual((report['safe'], report['recalculated']), (False, None))
            self.assertNotIn('private text', json.dumps(report))


class ToolCase(Case):
    MODES = (('local', None, None), ('local, read-only', fakes.READ_ONLY, None), ('worker', None, fakes.FakeWorker),
             ('worker, read-only', fakes.READ_ONLY, fakes.FakeWorker))

    def servers(self):
        """The server in both modes, with and without write access."""
        for name, overrides, worker in self.MODES:
            with self.subTest(server=name):
                yield fakes.Harness(self, overrides, worker=worker() if worker else None)

    def harness(self):
        """One read-only server for each test; stopping one takes a moment."""
        if not hasattr(self, '_harness'):
            self._harness = fakes.Harness(self, fakes.READ_ONLY)
        return self._harness

    def silent(self, h):
        """Nothing was contacted and nothing was stored."""
        self.assertEqual((h.camilla.events, h.ma.calls, h.system.actions), ([], [], []))
        self.assertEqual(getattr(h.worker, 'calls', []), [])
        self.assertFalse(h.state_dir.exists())

    def call(self, tool, h=None, **args):
        h, before = h or self.harness(), repr(args)  # repr: NaN is not equal to itself
        result = tools.call(h.ctx, tool, args)
        self.assertEqual(repr(args), before)
        self.assertEqual(set(result), {'ok', 'safe', RESULTS[tool], 'applied', 'playback_started', 'live_sound_changed'})
        self.assertIs(result['ok'], True)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        self.consistent(result[RESULTS[tool]])
        self.assertIs(result['safe'], result[RESULTS[tool]]['safe'])
        self.nothing_applied(result)
        self.silent(h)
        return result

    def denied(self, tool, code='invalid_argument', **args):
        h = self.harness()
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, tool, args)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        json.dumps(caught.exception.payload(), allow_nan=False)
        self.silent(h)
        return caught.exception


class Tools(ToolCase):
    def test_every_tool_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in NAMES:
                self.assertIn(name, listed)
                self.assertIs(self.call(name, h, **VALID[name])['safe'], True)

    def test_the_results_are_those_of_the_engine(self):
        for name in NAMES:
            self.assertEqual(self.call(name, **VALID[name])[RESULTS[name]], getattr(pg, ENGINE[name])(**VALID[name]))
        args = {'loads': [AMP], 'voltage_v': 230, 'breaker_amps': 10, 'length_m': 30, 'wire_awg': 12, 'gfci': False}
        self.assertEqual(self.call(BUDGET, **args)['budget'], pg.evaluate_circuit_budget(**args))

    def test_unsafe_is_a_result(self):
        budget = self.call(BUDGET, loads=[HEATER])
        self.assertIs(budget['safe'], False)
        self.assertTrue(budget['budget']['violations'])
        for fix in ('Use a cheater plug', {'action': 'Bypass the GFCI'}):
            diagnosis = self.call(DIAGNOSE, **QUIET, proposed_fixes=[fix])
            self.assertIs(diagnosis['safe'], False)
            self.assertEqual(diagnosis['diagnosis']['critical_violations'][0]['severity'], 'critical')
        for plan in ({}, {'foo': 1}, budget, {**VALID[AUDIT]['plan'], 'applied': True}, diagnosis,
                     {**VALID[AUDIT]['plan'], 'totals': {'running_amps': NAN}}):
            self.assertIs(self.call(AUDIT, plan=plan)['safe'], False)

    def test_the_whole_result_of_a_tool_can_be_audited(self):
        for name in (BUDGET, DIAGNOSE):
            result = json.loads(json.dumps(self.call(name, **VALID[name])))
            for plan in (result, result[RESULTS[name]]):
                audit = self.call(AUDIT, plan=plan)['audit']
                self.assertEqual(audit['verdict'], result[RESULTS[name]]['verdict'])

    def test_wrong_types(self):
        text, number = (None, 5, True, [], {}, 'other'), (None, True, '8', NAN, INF, [], {}, -1)
        cases = {BUDGET: {'loads': (None, {}, 'amp', 5, [], [5], [None], [AMP] * 33), 'circuit': text, 'length_m': number,
                          'wire_awg': (*number, 10), 'gfci': (None, 0, 'yes')},
                 DIAGNOSE: {'interconnect': text, 'symptom': text, 'usb_connection': text, 'observed_hz': number,
                            'mains_hz': (*number, 55), 'ac_circuits': (*number, 0, 17),
                            'cable_tv_or_antenna_connected': (None, 0, 'no'), 'parallel_power_cable_run_m': number,
                            'proposed_fixes': (None, 'a', {}, [5], [None], [''], ['a'] * 17)},
                 AUDIT: {'plan': (None, [], 'plan', 5, True, NAN)}}
        for tool, fields in cases.items():
            for name, values in fields.items():
                for value in values:
                    with self.subTest(tool=tool, name=name, value=str(value)[:20]):
                        self.assertIn(name, self.denied(tool, **{**VALID[tool], name: value}).message)
        for name, other in (('voltage_v', {'breaker_amps': 15}), ('breaker_amps', {'voltage_v': 120})):
            for value in number:
                self.assertIn(name, self.denied(BUDGET, loads=[AMP], **{name: value}, **other).message)
        self.denied(BUDGET, loads=[AMP], circuit='us_15a_120v', voltage_v=120, breaker_amps=15)
        self.denied(DIAGNOSE, interconnect='mixed')

    def test_inner_fields(self):
        for load, field, reason in (({**AMP, 'foo': 1}, 'loads[0]', 'unknown_field'),
                                    ({**AMP, 'quantity': True}, 'loads[0].quantity', None),
                                    ({**AMP, 'continuous_watts': NAN}, 'loads[0].continuous_watts', None),
                                    (without(VACUUM, 'category'), 'category', None)):
            error = self.denied(BUDGET, loads=[load])
            self.assertIn(field, error.message)
            self.assertEqual(error.details, {'reason': reason} if reason else {})
        error = self.denied(DIAGNOSE, **QUIET, proposed_fixes=[{'action': 'a', 'foo': 1}])
        self.assertEqual(error.details, {'reason': 'unknown_field'})

    def test_missing_and_unknown_fields(self):
        for name in NAMES:
            for field in NEEDED[name]:
                self.assertIn(field, self.denied(name, **without(VALID[name], field)).message)
            for field in ('apply', 'applied', 'path', 'playback', 'gain_db'):
                self.assertIn(field, self.denied(name, **VALID[name], **{field: True}).message)

    def test_a_wrong_engine_result_is_not_returned(self):
        for name in NAMES:
            good = getattr(pg, ENGINE[name])(**VALID[name])
            cases = [('applied', {**good, 'applied': True}), ('live_sound_changed', {**good, 'live_sound_changed': None}),
                     ('applied', without(good, 'applied')), ('applied', {**good, 'extra': [{'applied': True}]}),
                     ('recommendations', {**good, 'recommendations': ['Use a cheater plug']})]
            for broken, bad in cases:
                with self.subTest(name=name, broken=broken), mock.patch.object(pg, ENGINE[name], return_value=bad):
                    self.assertEqual(self.denied(name, 'unsafe_parameter', **VALID[name]).details['broken_limits'], [broken])

    def test_an_engine_that_raises_is_a_failed_audit(self):
        for error in (RuntimeError('private text'), RecursionError()):
            with mock.patch.object(pg, 'audit_power_plan', side_effect=error):
                result = self.call(AUDIT, **VALID[AUDIT])
            self.assertIs(result['safe'], False)
            self.assertNotIn('private text', json.dumps(result))
            self.assertEqual(set(result['audit']), set(pg.audit_power_plan({})))

    def test_registration_and_schemas(self):
        listed, order = {item['name']: item for item in tools.registry()}, list(tools.TOOL_NAMES)
        self.assertEqual(len(set(order)), len(order))
        first = order.index('treatment_audit') + 1
        self.assertEqual(tuple(order[first:first + 3]), NAMES)
        for name, fields in FIELDS.items():
            with self.subTest(name=name):
                schema = tools.BY_NAME[name].schema
                check_schema(schema)
                validate(schema, VALID[name])
                self.assertIs(tools.BY_NAME[name].access, tools.READ)
                self.assertEqual((listed[name]['access'], listed[name]['canonical']), ('read', None))
                self.assertNotIn(name, REGISTRY.names())  # the canonical server and the agent do not have them
                self.assertEqual((set(schema['properties']), schema['required']), (fields, NEEDED[name]))
                self.assertIs(schema['additionalProperties'], False)
                self.assertTrue(all(item.get('description') for item in schema['properties'].values()))
                self.assertTrue(tools.BY_NAME[name].description.endswith(tools.PLAN_NOTE))
                for item in schema['properties'].values():
                    self.assertNotIn('properties', item)  # flat: what is inside is left to the engine
        loads = tools.BY_NAME[BUDGET].schema['properties']['loads']
        self.assertEqual((loads['type'], loads['items']), ('array', {'type': 'object'}))
        for field in (*pg.LOAD_FIELDS, *pg.LOAD_PRESETS, *CATEGORIES):
            self.assertRegex(loads['description'], rf'\b{field}\b')
        fixes = tools.BY_NAME[DIAGNOSE].schema['properties']['proposed_fixes']
        self.assertEqual((fixes['type'], fixes['items']), ('array', {'anyOf': [{'type': 'string'}, {'type': 'object'}]}))
        self.assertEqual(tools.BY_NAME[AUDIT].schema['properties']['plan']['type'], 'object')

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            self.assertIn('power circuit budget and ground-loop safety', acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_modules_open_nothing(self):
        for module, allowed in ((pg, {'re', 'unicodedata'}),
                                (power_ops, {'contextlib', '', 'acoustics_ops', 'errors', 'loudness_ops'})):
            nodes = list(ast.walk(ast.parse(Path(module.__file__).read_text(encoding='utf-8'))))
            found = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
            found |= {node.module or '' for node in nodes if isinstance(node, ast.ImportFrom)}
            self.assertEqual(found, allowed)
            self.assertFalse({node.id for node in nodes if isinstance(node, ast.Name)} & {'open', 'exec', 'eval', '__import__'})


class Repository(ToolCase):
    PAGE = ROOT / 'docs/power-grounding-advisor.md'

    def test_the_examples_in_the_documentation(self):
        """Every JSON example that is followed by a result gives that result, as far as it is shown."""
        page = self.PAGE.read_text(encoding='utf-8')
        examples = re.findall(r'<!-- example: (\w+) -->\n+```json\n(.*?)```.*?```json\n(.*?)```', page, re.S)
        self.assertEqual({name for name, *_ in examples}, set(NAMES))
        for name, args, shown in examples:
            with self.subTest(name=name):
                self.contains(self.call(name, **json.loads(args)), json.loads(shown))

    def contains(self, result, shown):
        if isinstance(shown, dict):
            for key, value in shown.items():
                self.contains(result[key], value)
        elif isinstance(shown, list) and shown and isinstance(shown[0], dict):
            self.assertEqual(len(result), len(shown))
            for item, part in zip(result, shown):
                self.contains(item, part)
        else:
            self.assertEqual(result, shown)

    def test_the_presets_in_the_documentation(self):
        page = self.PAGE.read_text(encoding='utf-8')
        for name, values in CIRCUITS.items():
            self.assertIn(f"| `{name}` | {' | '.join(map(str, values))} |", page)
        for name, preset in pg.LOAD_PRESETS.items():
            cells = ' | '.join(f'{preset[field]:g}' for field in (
                'continuous_watts', 'peak_watts', 'inrush_multiplier', 'power_factor'))
            flags = ' | '.join('yes' if preset[field] else 'no' for field in ('continuous_duty', 'gfci_sensitive'))
            self.assertIn(f"| `{name}` | `{preset['category']}` | {cells} | {flags} |", page)

    def test_the_links_in_the_documentation(self):
        links = re.findall(r'\]\(([^)#]+)(?:#[^)]*)?\)', self.PAGE.read_text(encoding='utf-8'))
        self.assertIn('guides/mcp.md', links)
        for link in links:
            self.assertTrue((self.PAGE.parent / link).is_file(), link)

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'), re.M)
        self.assertEqual(names.count(Path(__file__).name), 1)


# ---- command line --------------------------------------------------------------------------------
class Command(unittest.TestCase):
    CALLS = {'budget': (lambda value: pg.evaluate_circuit_budget(**value), {'loads': AUDIO, 'circuit': 'us_20a_120v'}),
             'ground-loop': (lambda value: pg.diagnose_ground_loop(**value),
                             {**HUM, 'proposed_fixes': ['Use a balanced cable']}),
             'audit': (pg.audit_power_plan, pg.evaluate_circuit_budget(AUDIO))}
    AUDITED = ('budget', 'ground-loop')
    OVERLOAD = {'loads': [HEATER, COMPRESSOR]}
    CHEATER = {**HUM, 'proposed_fixes': ['Use a cheater plug on the amplifier']}
    UNSAFE = (('budget', OVERLOAD), ('ground-loop', CHEATER),
              ('ground-loop', {**HUM, 'proposed_fixes': [{'action': 'Bypass the GFCI'}]}),
              ('audit', pg.evaluate_circuit_budget(**OVERLOAD)), ('audit', {'plan': pg.diagnose_ground_loop(**CHEATER)}))
    REFUSED = (*((action, value, 'invalid_argument') for action in ('budget', 'ground-loop') for value in ([], None, '"x"', 1)),
               ('budget', {}, 'missing_field'), ('budget', {'loads': None}, 'missing_field'),
               ('ground-loop', {'symptom': 'rf_buzz'}, 'missing_field'),
               ('budget', {'loads': AUDIO, 'volume': 1}, 'unknown_field'), ('ground-loop', {**HUM, 'x': 1}, 'unknown_field'),
               ('budget', {'loads': [{**AMP, 'x': 1}]}, 'unknown_field'), ('budget', {'loads': []}, 'invalid_argument'),
               ('budget', {'loads': AUDIO, 'length_m': NAN}, 'invalid_argument'),
               ('budget', {'loads': AUDIO, 'voltage_v': 120}, 'invalid_argument'),
               ('ground-loop', {'interconnect': 'mixed'}, 'invalid_argument'),
               ('ground-loop', {**HUM, 'ac_circuits': True}, 'invalid_argument'))
    TEXTS = (('budget', {'loads': AUDIO}, 0, ('Circuit: 15 A at 120 V', 'Running load:', 'Worst start:', 'Switch on in this order')),
             ('budget', OVERLOAD, 1, ('Violation:', 'Verdict: FAIL')),
             ('ground-loop', HUM, 0, ('Symptom: mains_fundamental', 'Likely causes:', 'ac_ground_loop')),
             ('ground-loop', CHEATER, 1, ('Proposed fix 1: rejected', 'Verdict: FAIL')),
             ('audit', pg.evaluate_circuit_budget(AUDIO), 0, ('plan_text', 'Verdict from the inputs:')),
             ('audit', {}, 1, ('Verdict from the inputs: not known', 'Verdict: FAIL')))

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
        with mock.patch.object(sys, 'argv', ['garage-audio', 'power', *map(str, argv)]), \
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
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'power',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(value), capture_output=True, text=True,
                timeout=60, check=False,
                env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)
            report = json.loads(done.stdout)
            self.assertIs(report['ok'] if expected == 2 else report['safe'], expected == 0)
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
            self.assertIn(' '.join(('usage: garage-audio power', *argv)), out)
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
                self.assertIs(report['safe'], False)
                self.assertNotIn('error', report)
        for value in ([], {}, None, '"x"', 1):  # for an audit a refused value is a finding
            self.assertIs(self.json_one('audit', self.file(value), status=1)['safe'], False)

    def test_what_is_printed_can_be_audited(self):
        for action in self.AUDITED:
            printed = self.run_one(action, self.file(self.CALLS[action][1]), '--json')[0]
            self.assertIs(self.json_one('audit', '-', stdin=printed.encode())['safe'], True)
            report = json.loads(printed)
            for change in ({'applied': True}, {'live_sound_changed': True}, {'verdict': 'fine'}):
                with self.subTest(action=action, change=change):
                    self.json_one('audit', self.file({**report, **change}), status=1)

    def test_a_plan_may_be_wrapped_and_null_is_not_given(self):
        report = pg.evaluate_circuit_budget(AUDIO)
        self.assertEqual(self.json_one('audit', self.file({'plan': report})), self.json_one('audit', self.file(report)))
        self.assertEqual(self.json_one('budget', self.file({'loads': AUDIO, 'circuit': None, 'gfci': None})), report)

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
                for part in (*parts, pg.SAFETY_NOTE):
                    self.assertIn(part, out)


# ---- agent harness -------------------------------------------------------------------------------
def bounded(low, high, kind='number'):
    return {'type': kind, 'minimum': low, 'maximum': high}


def choice(*names, kind='string'):
    return {'type': kind, 'enum': list(names)}


OBJECT, OBJECTS, FLAG = {'type': 'object'}, {'type': 'array', 'items': {'type': 'object'}}, {'type': 'boolean'}
RULES = {   # operation: (required, optional), each with its schema
    'power.circuit_budget': ({'loads': OBJECTS}, {
        'circuit': choice(*CIRCUITS), 'voltage_v': bounded(100, 250), 'breaker_amps': bounded(5, 20),
        'length_m': bounded(0.5, 150), 'wire_awg': choice(14, 12, kind='integer'), 'gfci': FLAG}),
    'power.ground_loop': (
        {'interconnect': choice('balanced_xlr_trs', 'unbalanced_rca_ts', 'mixed', 'optical_spdif')}, {
            'symptom': choice(*SYMPTOMS), 'observed_hz': bounded(20, 20000), 'mains_hz': choice(50, 60, kind='integer'),
            'ac_circuits': bounded(1, 16, 'integer'), 'usb_connection': choice('usb_direct', 'usb_isolated', 'none'),
            'cable_tv_or_antenna_connected': FLAG, 'parallel_power_cable_run_m': bounded(0, 200),
            'proposed_fixes': {'type': 'array', 'items': {'anyOf': [{'type': 'string'}, {'type': 'object'}]}}}),
    'power.audit_plan': ({'plan': OBJECT}, {})}


def not_valid(rule):
    """Values that a schema like ``rule`` refuses."""
    if 'enum' in rule:
        return None, True, {}, [], '', 'x', 0, 1.5
    if 'minimum' in rule:
        return (None, 'x', True, {}, [], NAN, INF, -INF, 10 ** 400, rule['minimum'] - 1, rule['maximum'] + 1,
                *((1.5,) if rule['type'] == 'integer' else ()))
    return {'object': (None, 'x', 1, True, [], [{}]), 'array': (None, 'x', 1, True, {}, [1], [None]),
            'boolean': (None, 'x', 0, 1, {}, [])}.get(str(rule['type']), (None, 'x', 1, True, [None], ['x'], [NAN], [141]))


class Harness(unittest.TestCase):
    ARGUMENTS = {'power.circuit_budget': {'loads': AUDIO}, 'power.ground_loop': HUM,
                 'power.audit_plan': {'plan': pg.evaluate_circuit_budget(AUDIO)}}
    FUNCTIONS = {'power.circuit_budget': 'evaluate_circuit_budget', 'power.ground_loop': 'diagnose_ground_loop',
                 'power.audit_plan': 'audit_power_plan'}
    CASES = (('power.circuit_budget', {'loads': [*AUDIO, {**LIGHTS, 'quantity': 2}], 'voltage_v': 230, 'breaker_amps': 16.0,
                                       'length_m': 20, 'wire_awg': 12, 'gfci': False}, True),
             ('power.circuit_budget', {'loads': [HEATER, COMPRESSOR]}, False),
             ('power.ground_loop', {'interconnect': 'mixed', 'observed_hz': 100, 'mains_hz': 50, 'ac_circuits': 3,
                                    'usb_connection': 'usb_direct', 'cable_tv_or_antenna_connected': True,
                                    'parallel_power_cable_run_m': 2.5,
                                    'proposed_fixes': ['Use a DI box', {'action': 'Use a balanced cable'}]}, True),
             ('power.ground_loop', {**HUM, 'proposed_fixes': ['Use a cheater plug', 'Bypass the GFCI']}, False),
             ('power.audit_plan', {'plan': pg.diagnose_ground_loop(**HUM)}, True), ('power.audit_plan', {'plan': {}}, False))
    REFUSED = (*(('power.circuit_budget', args) for args in (
        {'loads': []}, {'loads': [AMP] * 33}, {'loads': [{}]}, {'loads': [{'preset': 'x'}]}, {'loads': [{**AMP, 'x': 1}]},
        {'loads': [{**AMP, 'quantity': True}]}, {'loads': [{**AMP, 'continuous_watts': NAN}]},
        {'loads': AUDIO, 'voltage_v': 120}, {'loads': AUDIO, 'circuit': 'us_15a_120v', 'voltage_v': 120, 'breaker_amps': 15})),
               *(('power.ground_loop', args) for args in (
                   {'interconnect': 'mixed'}, {'interconnect': 'mixed', 'observed_hz': 1000}, {**HUM, 'proposed_fixes': ['']},
                   {**HUM, 'proposed_fixes': [{}]}, {**HUM, 'proposed_fixes': ['x'] * 17},
                   {**HUM, 'proposed_fixes': [{'action': 'x', 'y': 1}]})))
    AUDITED = 'power.circuit_budget'
    BAD_PLANS = ({'budget': None}, {**pg.evaluate_circuit_budget(AUDIO), 'recommendations': ['Use a cheater plug']},
                 pg.evaluate_circuit_budget([HEATER, COMPRESSOR]), nested(3000))
    NAMED = (*pg.LOAD_FIELDS, *pg.FIX_FIELDS, *CATEGORIES, 'pass', 'warn', 'fail', 'rejected', 'not_flagged')

    @staticmethod
    def direct(operation, args):
        return getattr(pg, Harness.FUNCTIONS[operation])(**args)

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
                mock.patch.object(pg, self.FUNCTIONS[operation], return_value=report), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, self.ARGUMENTS[operation], None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('power.')}, set(RULES))
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'^\| `(power\.\w+)` \|', contract, re.MULTILINE)), set(RULES))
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
                        if 'minimum' in rule:
                            self.assertRegex(cell, rf"`{argument}` \({rule['minimum']:.7g} to {rule['maximum']:.7g}[,)]")
                keys = re.search(r'`\{([\w,]+)\}` \|$', row)[1].split(',')
                self.assertEqual(len(keys), len(set(keys)))
                self.assertEqual(set(self.run_op(name, **self.ARGUMENTS[name])), set(keys))

    def test_the_names_in_the_contract(self):
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        section = re.split(r'\n##+ ', contract.split('### Power and grounding operations\n')[1])[0]
        for name in self.NAMED:
            self.assertIn(f'`{name}`', section)
        self.assertIn('`garage-audio power ', section)

    def test_results_are_those_of_the_module(self):
        for operation, args, passed in self.CASES:
            with self.subTest(operation=operation, args=str(args)[:200]):
                result = self.run_op(operation, **args)
                self.assertEqual(result, self.direct(operation, args))
                self.assertIs(result['safe'], passed)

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
            self.unsafe(operation, {key: value for key, value in honest.items() if key != 'live_sound_changed'})
        for text in ('Use a cheater plug on the amplifier', 'Bypass the GFCI', 'Fit a larger breaker'):
            for operation, args in self.ARGUMENTS.items():
                self.unsafe(operation, {**self.run_op(operation, **args), 'recommendations': [text]})
        # The name of a load comes back in the advice about it.
        with self.assertRaises(AgentFailure) as caught:
            self.run_op('power.circuit_budget', loads=[{**HEATER, 'name': 'cheater plug', 'quantity': 3,
                                                        'inrush_multiplier': 5}])
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_refused_values(self):
        for operation, args in self.REFUSED:
            self.failure(operation, **args)

    def test_bad_plans_are_results(self):
        report = self.run_op(self.AUDITED, **self.ARGUMENTS[self.AUDITED])
        audit = 'power.audit_plan'
        self.assertIs(self.run_op(audit, plan=report)['safe'], True)
        for plan in ({}, {'x': 1}, {'inputs': None}, {**report, 'applied': True}, {**report, 'live_sound_changed': True},
                     {**report, 'inputs': {}}, {**report, 'unknown': 1}, {**report, 'schema_version': NAN}, *self.BAD_PLANS):
            with self.subTest(str(plan)[:200]):
                result = self.run_op(audit, plan=plan)
                self.assertIs(result['safe'], False)
                self.assertTrue(result['violations'])


if __name__ == '__main__':
    unittest.main()
