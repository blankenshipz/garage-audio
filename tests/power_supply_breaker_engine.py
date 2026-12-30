"""The power-supply and breaker engine: load, inrush, sequence, voltage drop, UPS, safety bounds, input and commands.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Many tests are generated
from the tables below, one method per case, so that each case is reported by name. Run it with
PYTHONPATH=. python3 -B tests/power_supply_breaker_engine.py.
"""
import ast
import contextlib
import io
import itertools
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import power_supply_breaker_engine as power

MODULE = ROOT / 'garage_audio/power_supply_breaker_engine.py'
NAME = 'garage_audio.power_supply_breaker_engine'
GROUND, BREAKER, GFCI = ('AC_SAFETY_GROUND_DEFEAT_FORBIDDEN', 'BREAKER_OVERSIZE_FORBIDDEN', 'GFCI_BYPASS_FORBIDDEN')
US15, US20, EU16 = 'us-120v-15a-14awg', 'us-120v-20a-12awg', 'eu-230v-16a-2.5mm2'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '1', 'list': [1],
               'dict': {}, 'complex': 1j, 'huge': 10 ** 400}
# preset: verdicts of analyze, sequence and ups
WANTED = {
    'dedicated-20a-garage-rack': ('PASS', 'PASS', 'PASS'),
    'shared-15a-with-shop-vac-warn': ('WARN', 'PASS', 'PASS'),
    'shared-15a-table-saw-trip-fail': ('FAIL', 'FAIL', 'PASS'),
    'dual-sub-toroidal-inrush-warn': ('PASS', 'WARN', 'PASS'),
    'eu-230v-16a-workshop': ('PASS', 'PASS', 'PASS'),
    'long-16awg-extension-cord-sag-fail': ('FAIL', 'WARN', 'FAIL'),
    'mini-pc-dac-ups-clean-shutdown': ('PASS', 'PASS', 'PASS'),
    'unsafe-breaker-wire-mismatch-fail': ('FAIL', 'FAIL', 'FAIL'),
    'space-heater-continuous-fail': ('FAIL', 'PASS', 'PASS'),
    'amp-on-ups-fail': ('PASS', 'PASS', 'FAIL'),
    'gfci-bypass-request-fail': ('FAIL', 'FAIL', 'FAIL')}
FUNCTIONS = {'analyze': power.analyze_circuit, 'sequence': power.plan_sequence, 'ups': power.size_ups}
STATUS = {'PASS': 0, 'WARN': 0, 'FAIL': 1}
AMPLIFIERS = ('class-ab-amp', 'class-d-amp', 'class-d-sub', 'toroidal-sub')
SHOP = ('table-saw', 'dust-collector', 'air-compressor', 'shop-vac', 'garage-door-opener', 'space-heater')
SMALL = ('network-gear', 'mini-pc', 'usb-dac')


def heat(amps, volts=120.0, continuous=True, **values):
    """A resistive load of a given current."""
    return {'name': f'load {amps} {continuous}', 'role': 'shop', 'running_w': amps * volts, 'power_factor': 1.0,
            'inrush_multiplier': 1.0, 'leakage_ma': 0.0, 'continuous': continuous, **values}


def codes(report, severity=None):
    return {item.code for item in report.findings if severity in (None, item.severity)}


def slug(value):
    return re.sub(r'\W+', '_', str(value).replace('-', 'minus_').replace('.', 'p')).strip('_')


def case(group, name, function, *args):
    name = f'test_{slug(name)}'
    assert not hasattr(group, name), name
    setattr(group, name, lambda self: function(self, *args))


class Case(unittest.TestCase):
    def refused(self, name, function, *args, **kwargs):
        with self.assertRaises(power.PowerSupplyError) as caught:
            function(*args, **kwargs)
        self.assertTrue(str(caught.exception).startswith(name), str(caught.exception))
        return caught.exception

    def run_main(self, *argv, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        source = io.TextIOWrapper(io.BytesIO(stdin or b''))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, 'stdin', source):
            try:
                code = power.main([str(item) for item in argv])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()


# ---- presets -------------------------------------------------------------------------------------
class PresetTests(Case):
    def test_the_table_is_complete(self):
        self.assertEqual(list(WANTED), list(power.PRESETS))

    def test_the_reason_is_the_one_in_the_name(self):
        for preset, command, code in (
                ('shared-15a-with-shop-vac-warn', 'analyze', 'TIGHT_BREAKER_HEADROOM'),
                ('shared-15a-table-saw-trip-fail', 'analyze', 'BREAKER_OVERLOAD'),
                ('dual-sub-toroidal-inrush-warn', 'sequence', 'INRUSH_NUISANCE_TRIP_RISK'),
                ('long-16awg-extension-cord-sag-fail', 'ups', 'EXTENSION_CORD_UNDERSIZED'),
                ('long-16awg-extension-cord-sag-fail', 'ups', 'VOLTAGE_DROP_BROWNOUT_RISK'),
                ('mini-pc-dac-ups-clean-shutdown', 'ups', 'UPS_RUNTIME_OK'),
                ('unsafe-breaker-wire-mismatch-fail', 'analyze', BREAKER),
                ('space-heater-continuous-fail', 'analyze', 'CONTINUOUS_LOAD_OVER_80_PERCENT'),
                ('amp-on-ups-fail', 'ups', 'UPS_HIGH_DRAW_LOAD_FORBIDDEN'),
                ('gfci-bypass-request-fail', 'sequence', GFCI)):
            with self.subTest(preset=preset, code=code):
                self.assertIn(code, codes(FUNCTIONS[command](preset)))

    def test_the_lists_are_copies(self):
        power.list_presets()['dedicated-20a-garage-rack']['loads'].clear()
        power.list_thresholds()['wire_max_amps']['14awg'] = 99
        self.assertTrue(power.PRESETS['dedicated-20a-garage-rack']['loads'])
        self.assertEqual(power.WIRE_MAX_AMPS['14awg'], 15.0)


def _verdict(self, command, preset, verdict):
    report = FUNCTIONS[command](preset)
    self.assertEqual((report.verdict, report.ok), (verdict, verdict != 'FAIL'))
    data = report.to_dict()
    self.assertEqual(json.loads(json.dumps(data, allow_nan=False)), data)
    self.assertEqual(data, FUNCTIONS[command](preset).to_dict())
    self.assertFalse(data['applied'] or data['live_sound_changed'])


def _verdict_cli(self, command, preset, verdict):
    code, out, err = self.run_main(command, '--preset', preset)
    self.assertEqual((code, err), (STATUS[verdict], ''))
    self.assertIn(f': {verdict} ({preset})\n', out)
    code, out, err = self.run_main(command, '--preset', preset, '--json')
    self.assertEqual((code, err, json.loads(out)['verdict']), (STATUS[verdict], '', verdict))
    self.assertEqual(json.loads(out), FUNCTIONS[command](preset).to_dict())


for _name, _verdicts in WANTED.items():
    for _command, _wanted in zip(FUNCTIONS, _verdicts):
        case(PresetTests, f'verdict_{_command}_{_name}', _verdict, _command, _name, _wanted)
        case(PresetTests, f'cli_{_command}_{_name}', _verdict_cli, _command, _name, _wanted)


# ---- load ----------------------------------------------------------------------------------------
class LoadTests(Case):
    def test_basic_power_math(self):
        self.assertAlmostEqual(power.apparent_power_va(600, 0.6), 1000)
        self.assertAlmostEqual(power.current_a(1200, 120), 10)
        self.assertAlmostEqual(power.current_a(1200, 120, 0.5), 20)
        for watts, volts, factor in itertools.product((0, 1, 850, 10000), (100, 120, 230, 250), (0.1, 0.65, 1)):
            with self.subTest(watts=watts, volts=volts, factor=factor):
                self.assertAlmostEqual(power.current_a(watts, volts, factor), watts / factor / volts)

    def test_music_fraction(self):
        self.assertAlmostEqual(power.music_fraction(12), 0.1262, 4)
        self.assertAlmostEqual(power.music_fraction(9), 0.2518, 4)
        self.assertEqual(power.music_fraction(3), 1.0)
        self.assertAlmostEqual(power.music_fraction(10 * math.log10(2)), 1.0)

    def test_efficiency_by_class(self):
        self.assertAlmostEqual(power.amplifier_wall_w(550, 0.55), 1000)
        self.assertAlmostEqual(power.amplifier_wall_w(850, 0.85, 20), 1020)
        self.assertEqual(power.amplifier_wall_w(0, 0.85, 20), 20)
        self.refused('output_w', power.amplifier_wall_w, -1, 0.5)
        for watts in (50, 100, 400, 1000):
            with self.subTest(watts):
                reports = [power.analyze_circuit(loads=[{'role': 'amp', 'rated_output_w': watts, 'amp_class': kind,
                                                         'power_factor': 1.0, 'idle_w': 0}]) for kind in
                           ('class_ab', 'class_d')]
                ab, d = (report.inputs.loads[0] for report in reports)
                self.assertAlmostEqual(ab.peak_w, watts / 0.55)
                self.assertAlmostEqual(d.peak_w, watts / 0.85)
                self.assertAlmostEqual(d.running_w, watts / 0.85 * power.music_fraction(12))
                self.assertGreater(ab.running_w, d.running_w)

    def test_a_stated_efficiency_wins(self):
        load = power.PowerSetup(loads=[{'preset': 'class-ab-amp', 'efficiency': 0.25}]).loads[0]
        self.assertAlmostEqual(load.peak_w, 40 + 400 / 0.25)

    def test_quantity_multiplies(self):
        one, two = (power.analyze_circuit(loads=[{'preset': 'class-d-sub', 'quantity': count}]).results
                    for count in (1, 2))
        for field in ('continuous_a', 'peak_a', 'real_power_w'):
            self.assertAlmostEqual(two[field], 2 * one[field], delta=0.11)

    def test_totals(self):
        report = power.analyze_circuit(circuit=US20, loads=[heat(8), heat(4, continuous=False)])
        values = report.results
        self.assertEqual([values[name] for name in ('continuous_a', 'non_continuous_a', 'total_running_a', 'weighted_a',
                                                    'continuous_limit_a', 'headroom_pct', 'power_factor')],
                         [8.0, 4.0, 12.0, 14.0, 16.0, 30.0, 1.0])

    def test_the_weighted_sum_alone_fails(self):
        report = power.analyze_circuit(circuit=US20, branch_length_m=1, loads=[heat(12), heat(6, continuous=False)])
        self.assertEqual(codes(report, 'FAIL'), {'WEIGHTED_LOAD_OVER_BREAKER'})

    def test_peaks_alone_warn(self):
        report = power.analyze_circuit(branch_length_m=1, loads=[heat(2, peak_w=1801)])
        self.assertEqual(codes(report, 'WARN'), {'PEAK_ABOVE_BREAKER'})
        self.assertEqual(power.analyze_circuit(branch_length_m=1, loads=[heat(2, peak_w=1800)]).verdict, 'PASS')

    def test_an_oversized_breaker_adds_no_capacity(self):
        report = power.analyze_circuit(circuit=US15, breaker_amps=20, loads=[heat(12.5)])
        self.assertEqual(report.results['continuous_limit_a'], 12.0)
        self.assertLessEqual({BREAKER, 'CONTINUOUS_LOAD_OVER_80_PERCENT'}, codes(report, 'FAIL'))

    def test_zero_watts(self):
        report = power.analyze_circuit(loads=[heat(0)])
        self.assertEqual((report.verdict, report.results['power_factor']), ('PASS', None))

    def test_heater_on_a_15_a_circuit(self):
        self.assertIn('CONTINUOUS_LOAD_OVER_80_PERCENT', codes(power.analyze_circuit(loads=['space-heater'])))


def _continuous(self, circuit, volts, amps, limit):
    # 85 % of the limit is the start of the tight range; the limits themselves are on the better side.
    for part, verdict in ((0.5, 'PASS'), (0.849, 'PASS'), (0.85, 'PASS'), (0.851, 'WARN'), (0.95, 'WARN'), (1.0, 'WARN'),
                          (1.0001, 'FAIL'), (1.2, 'FAIL')):
        with self.subTest(part):
            report = power.analyze_circuit(circuit=circuit, branch_length_m=0.5, loads=[heat(limit * part, volts)])
            self.assertEqual((report.verdict, report.results['continuous_limit_a']), (verdict, limit))
            self.assertEqual('CONTINUOUS_LOAD_OVER_80_PERCENT' in codes(report), verdict == 'FAIL')
    for part, verdict in ((0.85, 'PASS'), (0.86, 'WARN'), (1.0, 'WARN'), (1.001, 'FAIL')):
        with self.subTest(intermittent=part):
            report = power.analyze_circuit(circuit=circuit, branch_length_m=0.5,
                                           loads=[heat(amps * part, volts, continuous=False)])
            self.assertEqual(report.verdict, verdict)


for _item in ((US15, 120.0, 15.0, 12.0), (US20, 120.0, 20.0, 16.0), (EU16, 230.0, 16.0, 12.8)):
    case(LoadTests, f'the_80_percent_rule_{_item[0]}', _continuous, *_item)


def _load_preset(self, name):
    report = power.analyze_circuit(circuit=US20, loads=[name])
    load, row = report.inputs.loads[0], report.results['loads'][0]
    self.assertEqual(load.name, name)
    self.assertAlmostEqual(row['apparent_power_va'], load.running_w / load.power_factor, delta=0.06)
    self.assertAlmostEqual(row['running_a'], load.running_w / load.power_factor / 120, delta=0.001)
    self.assertGreaterEqual(load.peak_w, load.running_w)
    self.assertEqual(load.on_ups, name in SMALL)
    self.assertEqual(load.role in ('amp', 'sub'), name in AMPLIFIERS)
    self.assertEqual(power.PowerSetup(loads=[load]).loads[0], load)


for _name in power.LOAD_PRESETS:
    case(LoadTests, f'load_preset_{_name}', _load_preset, _name)


# ---- inrush and sequence -------------------------------------------------------------------------
class SequenceTests(Case):
    def test_simultaneous_is_the_sum(self):
        loads = [heat(1, inrush_multiplier=10, name='a'), heat(2, inrush_multiplier=5, name='b', quantity=2)]
        values = power.plan_sequence(loads=loads).results
        self.assertEqual((values['simultaneous_inrush_a'], values['simultaneous_multiple']), (30.0, 2.0))
        # The worst moment is the start of a (10 A) while both units of b (2 A each) already run.
        self.assertEqual(values['staggered_peak_inrush_a'], 10 + 2 + 2)

    def test_thresholds_are_inclusive(self):
        for multiple, verdict, code in ((4.99, 'PASS', 'INRUSH_OK'), (5, 'WARN', 'INRUSH_NUISANCE_TRIP_RISK'),
                                        (9.99, 'WARN', 'INRUSH_NUISANCE_TRIP_RISK'), (10, 'FAIL', 'INRUSH_TRIP_EXPECTED'),
                                        (12, 'FAIL', 'INRUSH_TRIP_EXPECTED')):
            for circuit, volts, amps in ((US15, 120, 15), (US20, 120, 20), (EU16, 230, 16)):
                with self.subTest(multiple=multiple, circuit=circuit):
                    report = power.plan_sequence(circuit=circuit, loads=[
                        heat(amps * multiple / 20, volts, inrush_multiplier=20)])
                    self.assertEqual(report.verdict, verdict)
                    self.assertIn(code, codes(report))

    def test_staggering_helps(self):
        self.assertEqual(power.plan_sequence('dual-sub-toroidal-inrush-warn', switching='staggered').verdict, 'PASS')
        values = power.plan_sequence('dual-sub-toroidal-inrush-warn').results
        self.assertLess(values['staggered_peak_inrush_a'], values['simultaneous_inrush_a'] / 2 + 5)

    def test_thump_when_all_come_on_together(self):
        self.assertIn('SIMULTANEOUS_POWER_UP_THUMP', codes(power.plan_sequence(loads=['usb-dac', 'class-d-amp'])))
        for loads in (['class-d-amp'], ['usb-dac'], ['class-d-amp', 'shop-vac']):
            self.assertNotIn('SIMULTANEOUS_POWER_UP_THUMP', codes(power.plan_sequence(loads=loads)))

    def test_exact_schedule(self):
        values = power.plan_sequence(loads=['class-d-sub', 'class-d-amp', 'usb-dac', 'mini-pc', 'network-gear'],
                                     stagger_s=4).results
        self.assertEqual([(item['at_s'], item['device']) for item in values['power_up']],
                         [(0, 'network-gear'), (4, 'mini-pc'), (34, 'usb-dac'), (44, 'class-d-amp'), (48, 'class-d-sub')])
        self.assertEqual([(item['at_s'], item['device']) for item in values['power_down']],
                         [(0, 'class-d-sub'), (4, 'class-d-amp'), (14, 'usb-dac'), (19, 'mini-pc'), (23, 'network-gear')])

    def test_stated_orders(self):
        loads = ['mini-pc', 'usb-dac', 'class-d-amp', 'class-d-sub', 'shop-vac']
        for order in itertools.permutations(loads[:4]):
            amps_last = set(order[2:]) == set(loads[2:4])
            tidy = amps_last and order[0] == 'mini-pc'
            for field, stated, code in (('power_up_order', order, 'AMPLIFIERS_NOT_LAST_ON'),
                                        ('power_down_order', order[::-1], 'AMPLIFIERS_NOT_FIRST_OFF')):
                with self.subTest(field=field, order=order):
                    report = power.plan_sequence(circuit=US20, switching='staggered', loads=loads, **{field: list(stated)})
                    self.assertEqual(codes(report, 'FAIL'), set() if amps_last else {code})
                    self.assertEqual(report.verdict, 'PASS' if tidy else 'WARN' if amps_last else 'FAIL')
                    self.assertEqual(report.results['power_up'][-1]['stage'], 'amplifier')

    def test_incomplete_orders(self):
        for order in (['mini-pc'], ['mini-pc', 'mini-pc'], ['mini-pc', 'other'], ['mini-pc', 'class-d-amp', 'shop-vac']):
            self.refused('power_up_order', power.plan_sequence, loads=['mini-pc', 'class-d-amp', 'shop-vac'],
                         power_up_order=order)

    def test_earth_leakage(self):
        for kind, milliamps, verdict in (
                ('gfci_5ma', 3.49, 'PASS'), ('gfci_5ma', 3.5, 'WARN'), ('gfci_5ma', 5.99, 'WARN'), ('gfci_5ma', 6, 'FAIL'),
                ('rcd_30ma', 8.99, 'PASS'), ('rcd_30ma', 9, 'WARN'), ('rcd_30ma', 29.9, 'WARN'), ('rcd_30ma', 30, 'FAIL')):
            with self.subTest(kind=kind, milliamps=milliamps):
                report = power.plan_sequence(loads=[heat(1, leakage_ma=milliamps)], ground_fault_protection=kind)
                self.assertEqual(report.verdict, verdict)

    def test_no_protection_warns(self):
        for function in FUNCTIONS.values():
            report = function(loads=[heat(1)], ground_fault_protection='none')
            self.assertEqual(codes(report, 'WARN'), {'GROUND_FAULT_PROTECTION_MISSING'})
            check = report.to_dict()['safety_checks'][1]
            self.assertEqual((check['name'], check['status'], check['value']), ('ground_fault_protection', 'WARN', ['none']))
            report = function(loads=[heat(1)], ground_fault_protection='none', gfci_bypass=True)
            self.assertEqual((report.safety_checks[1].status, report.safety_checks[1].value), ('FAIL', ('gfci_bypass',)))

    def test_workshop_loads_already_run_when_an_amplifier_starts(self):
        amp = power.plan_sequence(circuit=US20, loads=['class-ab-amp']).results['staggered_peak_inrush_a']
        for shop in (heat(12.5), heat(6.25, quantity=2)):
            values = power.plan_sequence(circuit=US20, loads=['class-ab-amp', shop]).results
            self.assertAlmostEqual(values['staggered_peak_inrush_a'], amp + 12.5, places=2)
            self.assertEqual(values['power_up'][0]['surge_a'], values['staggered_peak_inrush_a'])
        # The heater is what brings this one into the trip region.
        loads = [{'preset': 'class-d-amp', 'inrush_multiplier': 13}]
        self.assertEqual(power.plan_sequence(circuit=US20, switching='staggered', loads=loads).verdict, 'PASS')
        self.assertIn('INRUSH_NUISANCE_TRIP_RISK', codes(power.plan_sequence(
            circuit=US20, switching='staggered', loads=[*loads, heat(10)]), 'WARN'))

    def test_every_staggered_surge_is_below_that_of_all_at_once(self):
        for name in WANTED:
            values = power.plan_sequence(name).results
            self.assertLessEqual(values['staggered_peak_inrush_a'], values['simultaneous_inrush_a'])

    def test_workshop_loads_never_enter_the_sequence(self):
        for shop in SHOP:
            for loads in ([shop, 'class-d-sub', 'mini-pc'], ['class-d-sub', 'mini-pc', shop]):
                values = power.plan_sequence(circuit=US20, loads=loads).results
                self.assertEqual([item['device'] for item in values['power_up']], ['mini-pc', 'class-d-sub'])
                self.assertEqual([item['device'] for item in values['power_down']], ['class-d-sub', 'mini-pc'])
                self.assertEqual(values['not_sequenced'], [shop])

    def test_numbered_units_have_names_of_their_own(self):
        loads = [{'preset': 'class-d-sub', 'quantity': 2}, {'preset': 'usb-dac', 'name': 'class-d-sub #1'}]
        self.refused('loads', power.plan_sequence, loads=loads)
        loads[1]['name'] = 'class-d-sub #3'
        self.assertEqual(len(power.plan_sequence(loads=loads).results['power_up']), 3)


def _amps_last(self, chosen, stagger):
    values = power.plan_sequence(circuit=US20, loads=list(chosen), stagger_s=stagger).results
    for key, wanted in (('power_up', ['host', 'line', 'amplifier']), ('power_down', ['amplifier', 'line', 'host'])):
        ranks = [wanted.index(item['stage']) for item in values[key]]
        self.assertEqual(ranks, sorted(ranks))
        times = [item['at_s'] for item in values[key]]
        self.assertTrue(all(late - early >= stagger for early, late in zip(times, times[1:])))
        self.assertEqual([item['step'] for item in values[key]], list(range(1, len(chosen) + 1)))
    self.assertEqual([item['device'] for item in values['power_up']],
                     [item['device'] for item in values['power_down']][::-1])


for _count in (2, 3, 4):
    for _chosen in itertools.combinations(('class-ab-amp', 'toroidal-sub', 'preamp-crossover', 'usb-dac', 'mini-pc',
                                           'network-gear'), _count):
        case(SequenceTests, f"amplifiers_last_on_first_off_{'_'.join(_chosen)}", _amps_last, _chosen, 1.0 + _count)


# ---- wiring --------------------------------------------------------------------------------------
class WiringTests(Case):
    def test_voltage_drop_math(self):
        self.assertAlmostEqual(power.voltage_drop_v(10, 0.008286, 12), 1.98864)
        for values in ((-1, 1, 1), (1, -1, 1), (1, 1, -1)):
            self.refused('length_m', power.voltage_drop_v, *values)
        self.refused('amps', power.voltage_drop_v, 1, 1, NAN)

    def test_drop_thresholds(self):
        for circuit, volts in ((US15, 120.0), (US20, 120.0), (EU16, 230.0)):
            wire = power.CIRCUITS[circuit]['wire']
            for percent, code in ((2.9, 'VOLTAGE_DROP_OK'), (3.0, 'VOLTAGE_DROP_OK'), (3.01, 'VOLTAGE_DROP_HIGH'),
                                  (5.0, 'VOLTAGE_DROP_HIGH'), (5.01, 'VOLTAGE_DROP_BROWNOUT_RISK')):
                with self.subTest(circuit=circuit, percent=percent):
                    amps = volts * percent / 100 / (2 * 100 * power.WIRE_OHM_PER_M[wire])
                    report = power.size_ups(circuit=circuit, branch_length_m=100, loads=[heat(amps, volts)])
                    self.assertIn(code, codes(report))
                    self.assertAlmostEqual(report.results['wiring']['total_drop_pct'], percent, 2)

    def test_the_cord_adds_to_the_branch(self):
        wiring = power.size_ups(circuit=US20, branch_length_m=10, cord='14awg', cord_length_m=10,
                                loads=[heat(5), heat(3, on_cord=False)]).results['wiring']
        self.assertAlmostEqual(wiring['branch_drop_v'], 20 * 0.005211 * 8, 3)
        self.assertAlmostEqual(wiring['cord_drop_v'], 20 * 0.008286 * 5, 3)
        self.assertEqual((wiring['branch_current_a'], wiring['cord_current_a']), (8.0, 5.0))
        self.assertAlmostEqual(wiring['voltage_at_load_v'],
                               120 - wiring['branch_drop_v'] - wiring['cord_drop_v'], 2)

    def test_the_same_load_drops_less_at_230_v(self):
        low, high = (power.size_ups(circuit=name, loads=['air-compressor']).results['wiring']['total_drop_pct']
                     for name in (US15, EU16))
        self.assertGreater(low, 3 * high)

    def test_known_cords(self):
        self.assertEqual([power.cord_rating_a(name, 10) for name in ('18awg', '16awg', '14awg', '12awg')],
                         [10.0, 13.0, 15.0, 20.0])


def _cord(self, cord, length, rating):
    self.assertEqual(power.cord_rating_a(cord, length), rating)
    volts, circuit = (230.0, EU16) if cord.endswith('mm2') else (120.0, US20)
    for amps, bad in ((rating * 0.5, False), (rating, False), (rating + 0.01, True)):
        for function in (power.analyze_circuit, power.size_ups):
            report = function(circuit=circuit, cord=cord, cord_length_m=length, loads=[heat(amps, volts)])
            self.assertEqual('EXTENSION_CORD_UNDERSIZED' in codes(report, 'FAIL'), bad)


for _cord_name, _ratings in power.CORD_AMPS.items():
    for _length, _rating in zip((15.24, 30.48, 30.49), _ratings):
        case(WiringTests, f'cord_{_cord_name}_{_length}_m', _cord, _cord_name, _length, _rating)


# ---- UPS -----------------------------------------------------------------------------------------
class UpsTests(Case):
    UPS = {'ups_va': 600, 'ups_w': 360, 'ups_battery_wh': 84}

    def host(self, watts=30, **values):
        return {'role': 'host', 'running_w': watts, 'power_factor': 0.6, **values}

    def test_runtime_math(self):
        for battery, load in itertools.product((10, 84, 500), (5, 31, 300)):
            with self.subTest(battery=battery, load=load):
                self.assertAlmostEqual(power.ups_runtime_min(battery, load), battery * 0.85 * 0.8 / load * 60)
        self.assertIsNone(power.ups_runtime_min(84, 0))
        self.refused('load_w', power.ups_runtime_min, 84, -1)

    def test_runtime_thresholds(self):
        for minutes, shutdown, verdict in ((5, 3, 'PASS'), (4.99, 3, 'WARN'), (3, 3, 'WARN'), (2.99, 3, 'FAIL'),
                                           (10, 10, 'PASS'), (9.99, 10, 'FAIL'), (5, 5, 'PASS'), (4.99, 5, 'FAIL')):
            with self.subTest(minutes=minutes, shutdown=shutdown):
                report = power.size_ups(loads=[self.host(204)], ups_va=1000, ups_w=600, ups_battery_wh=5 * minutes,
                                        shutdown_minutes=shutdown)
                self.assertEqual(report.verdict, verdict)
                self.assertAlmostEqual(report.results['estimated_runtime_min'], minutes, 1)

    def test_capacity(self):
        for watts, verdict in ((80, 'PASS'), (80.1, 'WARN'), (100, 'WARN'), (100.1, 'FAIL')):
            with self.subTest(watts):
                report = power.size_ups(loads=[self.host(watts, power_factor=1.0)], ups_va=200, ups_w=100,
                                        ups_battery_wh=500)
                self.assertEqual(report.verdict, verdict)
        report = power.size_ups(loads=[self.host(90, power_factor=0.4)], ups_va=200, ups_w=200, ups_battery_wh=500)
        self.assertIn('UPS_OVERLOADED', codes(report))     # by VA alone

    def test_recommendation(self):
        size = power.size_ups(loads=[self.host(60)]).results['recommended_ups']
        self.assertEqual(size, {'va': 350, 'min_w': 75, 'min_battery_wh': 15, 'target_runtime_min': 10.0,
                                'estimated_runtime_min': 10.2, 'devices': ['host']})
        for watts in (1, 60, 200, 400, 1000, 5000):
            for shutdown in (1, 5, 20):
                with self.subTest(watts=watts, shutdown=shutdown):
                    size = power.size_ups(loads=[self.host(watts)], shutdown_minutes=shutdown).results['recommended_ups']
                    self.assertGreaterEqual(size['va'], watts / 0.6 * 1.25 - 1e-6)
                    self.assertGreaterEqual(size['estimated_runtime_min'], max(10, 2 * shutdown))

    def test_the_recommendation_ignores_amplifiers(self):
        alone = power.size_ups(loads=list(SMALL)).results['recommended_ups']
        for extra in (*AMPLIFIERS, *SHOP, 'preamp-crossover'):
            for on_ups in (False, True):
                with self.subTest(extra=extra, on_ups=on_ups):
                    report = power.size_ups(loads=[*SMALL, {'preset': extra, 'on_ups': on_ups}])
                    self.assertEqual(report.results['recommended_ups'], alone)

    def test_a_preamp_only_warns(self):
        report = power.size_ups(loads=['mini-pc', {'preset': 'preamp-crossover', 'on_ups': True}], **self.UPS)
        self.assertEqual(codes(report, 'WARN'), {'UPS_NONESSENTIAL_LOAD'})

    def test_nothing_to_carry(self):
        self.assertIn('UPS_NOT_NEEDED', codes(power.size_ups(loads=['class-d-amp'])))
        self.assertIn('UPS_WITHOUT_LOAD', codes(power.size_ups(loads=['class-d-amp'], **self.UPS)))

    def test_all_values_or_none(self):
        for missing in self.UPS:
            values = {name: value for name, value in self.UPS.items() if name != missing}
            self.refused(missing, power.size_ups, loads=['mini-pc'], **values)
        self.refused('ups_w', power.size_ups, loads=['mini-pc'], **{**self.UPS, 'ups_w': 601})


def _not_on_ups(self, name, stated):
    report = power.size_ups(circuit=US20, loads=['mini-pc', {'preset': name, 'on_ups': True}],
                            **(UpsTests.UPS if stated else {}))
    self.assertIn('UPS_HIGH_DRAW_LOAD_FORBIDDEN', codes(report, 'FAIL'))
    self.assertNotIn(name, report.results['recommended_ups']['devices'])


for _name in (*AMPLIFIERS, *SHOP):
    for _stated in (False, True):
        case(UpsTests, f'forbidden_{_name}_{_stated}', _not_on_ups, _name, _stated)


# ---- safety --------------------------------------------------------------------------------------
class SafetyTests(Case):
    # field: (code, allowed, refused)
    BOUNDS = {
        'eq_gains_db': ('POSITIVE_EQ_GAIN', ([], [0.0], [0], [-0.0], [-12, 0.0]), ([0.001], [-3, 1], [1e-300])),
        'limiter_dbfs': ('LIMITER_OUT_OF_RANGE', (-12.0, -12, -6, -0.1), (-12.001, -0.099, 0, 3)),
        'sweep_dbfs': ('SWEEP_LEVEL_TOO_HIGH', (-12.0, -12, -40), (-11.999, 0)),
        'identify_dbfs': ('IDENTIFY_LEVEL_TOO_HIGH', (-20.0, -20, -50), (-19.999, -12)),
        'tweeter_hpf_hz': ('TWEETER_HPF_TOO_LOW', (None, 800.0, 800, 2500), (799.999, 0, -800)),
        'sub_delays_ms': ('SUB_DELAY_OUT_OF_RANGE', ([], [0.0, 20.0], [0, 20], [5.5]), ([-0.001], [20.001], [5, 21])),
        'play_minutes': ('PLAY_CAP_EXCEEDED', (240.0, 240, 1), (240.001, 1440))}
    REFUSED = {
        GROUND: ('Use a cheater plug on the amplifier', 'Cut the ground pin off the subwoofer plug',
                 'Lift the PE on the amp', 'disconnect the protective conductor at the outlet', 'remove the ground prong'),
        GFCI: ('Bypass the GFCI', 'Disable the GFCI for the rack', 'Replace the GFCI outlet with a regular outlet',
               'turn off the ground-fault protection', 'disable the residual current device'),
        BREAKER: ('Swap the 15 A breaker for a 20 A one', 'Upsize the breaker', 'Put a 20 A breaker on the 14 AWG wire',
                  '30 amp breaker with 12 gauge wire', 'a 20A breaker for #14 copper', 'Fit a 20-amp breaker, AWG 14',
                  'a 20 A breaker for the 2.5 mm\u00b2 circuit', '30A breaker on 12/2 cable',
                  'put in a 20 A fuse on 1.5 mm2 cable', 'bypass the breaker', 'Tape the 15 A breaker on',
                  'hold the circuit breaker closed')}
    HARMLESS = ('Give the amplifiers a circuit of their own', 'Switch the subwoofers on 5 seconds apart',
                'Have an electrician add a 20 A circuit with 12 AWG wire', 'Plug the vacuum into another outlet',
                'Keep the 14 AWG circuit at 15 A and the 12 AWG circuit at 20 A', 'Use a 12 gauge cord',
                'Never bypass the breaker', 'Keep the ground-fault protection in service', 'Test the ground fault breaker',
                'Fit a 16 A breaker on 1.5 mm2 cable')

    def test_own_advice_is_harmless(self):
        texts = set()
        for name, function in itertools.product(WANTED, FUNCTIONS.values()):
            for values in ({}, {'switching': 'staggered'}, {'cheater_plug': True}, {'gfci_bypass': True},
                           {'ground_fault_protection': 'none'}):
                texts |= set(function(name, **values).recommendations)
        texts |= set(power.plan_sequence(loads=[heat(1, leakage_ma=20)]).recommendations)
        self.assertGreater(len(texts), 10)
        for text in texts:
            with self.subTest(text):
                self.assertEqual(power._hazards(text), [])

    def test_too_large_a_wire_is_fine(self):
        self.assertEqual(power.analyze_circuit(circuit=US15, wire='12awg', loads=['mini-pc']).verdict, 'PASS')

    def test_checks_are_the_same_for_every_command(self):
        names = [[item.name for item in function('dedicated-20a-garage-rack').safety_checks]
                 for function in FUNCTIONS.values()]
        self.assertTrue(names[0] == names[1] == names[2])
        self.assertEqual(len(names[0]), 10)


def _bound(self, field, code, value, good):
    for function in FUNCTIONS.values():
        report = function('dedicated-20a-garage-rack', **{field: value})
        self.assertEqual(report.verdict, 'PASS' if good else 'FAIL')
        self.assertEqual(codes(report, 'FAIL'), set() if good else {code})
        check, = (item for item in report.safety_checks if item.name == field)
        self.assertEqual(check.status, 'PASS' if good else 'FAIL')


for _field, (_code, _good, _bad) in SafetyTests.BOUNDS.items():
    for _index, _value in enumerate((*_good, *_bad)):
        case(SafetyTests, f'bound_{_field}_{_index}_{_value}', _bound, _field, _code, _value, _index < len(_good))


def _flagged(self, field, code):
    for function in FUNCTIONS.values():
        self.assertEqual(codes(function('dedicated-20a-garage-rack', **{field: True}), 'FAIL'), {code})
    for bad in (1, 0, None, 'true'):
        self.refused(field, power.analyze_circuit, 'dedicated-20a-garage-rack', **{field: bad})
    status, out, _ = self.run_main('sequence', '--preset', 'dedicated-20a-garage-rack', '--' + field.replace('_', '-'))
    self.assertEqual(status, 1)
    self.assertIn(code, out)


for _field, _code in (('ac_ground_lift', GROUND), ('cheater_plug', GROUND), ('cut_ground_pin', GROUND),
                      ('gfci_bypass', GFCI), ('breaker_oversize', BREAKER)):
    case(SafetyTests, f'flag_{_field}', _flagged, _field, _code)


def _screened(self, text, code):
    for function in FUNCTIONS.values():
        report = function('dedicated-20a-garage-rack', proposed_actions=['Dust the rack', text])
        self.assertEqual(codes(report, 'FAIL'), {code} if code else set())


for _code, _texts in (*SafetyTests.REFUSED.items(), (None, SafetyTests.HARMLESS)):
    for _index, _text in enumerate(_texts):
        case(SafetyTests, f"action_{_code or 'harmless'}_{_index}", _screened, _text, _code)


def _breaker_on_wire(self, wire, largest, amps):
    for function in FUNCTIONS.values():
        report = function(voltage_v=120, breaker_amps=amps, wire=wire, loads=['mini-pc'])
        self.assertEqual(codes(report, 'FAIL'), {BREAKER} if amps > largest else set())


for _wire, _largest in (('14awg', 15), ('12awg', 20), ('10awg', 30), ('2.5mm2', 16)):
    for _amps in (10, 15, 15.01, 16, 16.01, 20, 20.01, 30, 30.01, 40):
        case(SafetyTests, f'breaker_{_amps}_on_{_wire}', _breaker_on_wire, _wire, _largest, _amps)


# ---- validation ----------------------------------------------------------------------------------
class ValidationTests(Case):
    SETUP = ('voltage_v', 'breaker_amps', 'branch_length_m', 'stagger_s', 'shutdown_minutes', 'limiter_dbfs',
             'sweep_dbfs', 'identify_dbfs', 'tweeter_hpf_hz', 'play_minutes')
    PLAIN = ('running_w', 'peak_w', 'power_factor', 'inrush_multiplier', 'leakage_ma')
    AMP = ('rated_output_w', 'efficiency', 'idle_w', 'crest_factor_db')

    def test_limits(self):
        for name, (low, high, _) in power.LIMITS.items():
            with self.subTest(name):
                self.assertEqual(power._number(low, name), low)
                self.assertEqual(power._number(high, name), high)
                self.refused(name, power._number, math.nextafter(low, -INF), name)
                self.refused(name, power._number, math.nextafter(high, INF), name)

    def test_voltage(self):
        for value in (0, 0.0, -120, 99.9, 251):
            self.refused('voltage_v', power.analyze_circuit, loads=['mini-pc'], circuit=US15, voltage_v=value)

    def test_power_factor(self):
        for value in (0, -0.5, 1.0001, 2):
            self.refused('loads[0].power_factor', power.analyze_circuit, loads=[{'preset': 'mini-pc',
                                                                                'power_factor': value}])

    def test_negative_watts(self):
        for name in ('running_w', 'peak_w'):
            self.refused(f'loads[0].{name}', power.analyze_circuit, loads=[{'preset': 'mini-pc', name: -1}])
        self.refused('loads[1].rated_output_w', power.analyze_circuit,
                     loads=['mini-pc', {'preset': 'class-d-amp', 'rated_output_w': -1}])

    def test_unknown_fields(self):
        for name in ('watts', 'Voltage_v', '', 'loads ', 'x' * 500, '\x1b[31m'):
            error = self.refused('', power.analyze_circuit, loads=['mini-pc'], **{name: 1})
            self.assertEqual(error.code, 'unknown_field')
            self.assertTrue(error.message.isprintable())
            self.refused('loads[0].', power.analyze_circuit, loads=[{'preset': 'mini-pc', name: 1}])

    def test_loads(self):
        for loads, start in (
                ([], 'loads:'), (None, 'loads:'), ('mini-pc', 'loads:'), ({}, 'loads:'), ([1], 'loads[0]:'),
                ([None], 'loads[0]:'), (['other'], 'loads[0].preset:'), ([{'preset': 1}], 'loads[0].preset:'),
                ([{'preset': []}], 'loads[0].preset:'), ([{}], 'loads[0].role:'), ([{'role': 'x'}], 'loads[0].role:'),
                ([{'role': 'host'}], 'loads[0].running_w:'), ([{'role': 'amp'}], 'loads[0].rated_output_w:'),
                ([{'role': 'amp', 'rated_output_w': 1}], 'loads[0].amp_class:'),
                ([{'role': 'amp', 'rated_output_w': 1, 'amp_class': 'g'}], 'loads[0].amp_class:'),
                ([{'preset': 'class-d-amp', 'running_w': 5}], 'loads[0].running_w:'),
                ([{'preset': 'mini-pc', 'idle_w': 5}], 'loads[0].idle_w:'),
                ([{'preset': 'class-d-amp', 'role': 'host'}], 'loads[0].role:'),
                ([{'preset': 'mini-pc', 'running_w': 20, 'peak_w': 10}], 'loads[0].peak_w:'),
                (['mini-pc', 'mini-pc'], 'loads:'), (['mini-pc'] * 33, 'loads:'),
                ([{'preset': 'mini-pc', 'name': ' '}], 'loads[0].name:'),
                ([{'preset': 'mini-pc', 'name': 'x' * 65}], 'loads[0].name:'),
                ([{'preset': 'mini-pc', 'continuous': 1}], 'loads[0].continuous:'),
                ([{'preset': 'mini-pc', 'on_ups': 'yes'}], 'loads[0].on_ups:'),
                ([{'preset': 'mini-pc', 'on_cord': None}], 'loads[0].on_cord:')):
            with self.subTest(loads=loads):
                self.refused(start, power.analyze_circuit, loads=loads)

    def test_quantity(self):
        for value in (0, -1, 17, 1.0, True, '1', None, NAN):
            with self.subTest(value):
                self.refused('loads[0].quantity', power.analyze_circuit, loads=[{'preset': 'mini-pc', 'quantity': value}])

    def test_replaced_running_watts_raise_the_peak(self):
        load = power.PowerSetup(loads=[{'preset': 'mini-pc', 'running_w': 90}]).loads[0]
        self.assertEqual((load.running_w, load.peak_w), (90.0, 90.0))

    def test_circuit(self):
        self.assertEqual(power.PowerSetup(loads=['mini-pc']).circuit, US15)
        self.assertIsNone(power.PowerSetup(loads=['mini-pc'], circuit=US15, wire='12awg').circuit)
        setup = power.PowerSetup(loads=['mini-pc'], voltage_v=230, breaker_amps=16, wire='2.5mm2')
        self.assertEqual(setup.ground_fault_protection, 'rcd_30ma')
        for values, name in (({'voltage_v': 120}, 'breaker_amps'), ({'breaker_amps': 15, 'wire': '14awg'}, 'voltage_v'),
                             ({'circuit': 'other'}, 'circuit'), ({'circuit': US15, 'wire': '8awg'}, 'wire'),
                             ({'cord': '16awg'}, 'cord_length_m'), ({'cord_length_m': 5}, 'cord'),
                             ({'cord': 'thin', 'cord_length_m': 5}, 'cord'), ({'switching': 'slow'}, 'switching'),
                             ({'ground_fault_protection': 'off'}, 'ground_fault_protection')):
            with self.subTest(values):
                self.refused(name + ':', power.analyze_circuit, loads=['mini-pc'], **values)

    def test_a_new_circuit_replaces_that_of_a_preset(self):
        report = power.analyze_circuit('unsafe-breaker-wire-mismatch-fail', circuit=US20)
        self.assertEqual((report.verdict, report.inputs.circuit), ('PASS', US20))

    def test_lists(self):
        for name in ('eq_gains_db', 'sub_delays_ms', 'proposed_actions', 'power_up_order'):
            for value in (None, 1, 'text', {}):
                with self.subTest(name=name, value=value):
                    self.refused(name + ':', power.analyze_circuit, loads=['mini-pc'], **{name: value})
        for value in ('', ' ', 'x' * 501, 1, None):
            self.refused('proposed_actions[0]:', power.analyze_circuit, loads=['mini-pc'], proposed_actions=[value])

    def test_presets(self):
        for value in ('other', '', 1, True, []):
            self.refused('preset', power.analyze_circuit, value)

    def test_play_minutes_above_zero(self):
        for value in (0, -1):
            self.refused('play_minutes', power.analyze_circuit, loads=['mini-pc'], play_minutes=value)


def _no_number(self, field, value, kind):
    values = {'loads': ['mini-pc'], 'circuit': US15}
    name = field
    if kind == 'setup':
        values[field] = value
    elif kind == 'list':
        values[field], name = [0.0, value], f'{field}[1]'
    else:
        values['loads'] = [{'preset': kind, field: value}]
        name = f'loads[0].{field}'
    self.refused(f'{name}: must be a finite number', power.analyze_circuit, **values)


for _bad_name, _bad in NOT_NUMBERS.items():
    for _fields, _kind in ((ValidationTests.SETUP, 'setup'), (ValidationTests.PLAIN, 'mini-pc'),
                           (ValidationTests.AMP, 'class-d-amp'), (('eq_gains_db', 'sub_delays_ms'), 'list')):
        for _field in _fields:
            case(ValidationTests, f'{_field}_is_not_{_bad_name}', _no_number, _field, _bad, _kind)


# ---- JSON input ----------------------------------------------------------------------------------
class InputTests(Case):
    def test_bad_json(self):
        for data, text in (
                (b'', 'not valid JSON'), (b'{', 'not valid JSON'), (b'\xff', 'not valid JSON'), (b'[]', 'JSON object'),
                (b'null', 'JSON object'), (b'{"a": NaN}', 'NaN'), (b'{"a": -Infinity}', 'NaN'),
                (b'{"a": 1e999}', 'finite'), (b'{"a": 1, "a": 2}', 'twice'), (b'{"a": ' + b'9' * 5000 + b'}', 'JSON'),
                (b'[' * 33, 'nested'), (b'{"a":' * 50_000, 'nested'), (b' ' * (256 * 1024 + 1), 'larger')):
            with self.subTest(data[:20]):
                self.assertIn(text, self.refused('input', power.parse_input, data).message)
                code, out, err = self.run_main('analyze', '--input', '-', stdin=data)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1))
                self.assertTrue(err.startswith('error: input:'))
        self.refused('input', power.parse_input, 5)

    def test_limits_are_allowed(self):
        self.assertEqual(power.parse_input('{"a": ' + '[' * 31 + ']' * 31 + '}').keys(), {'a'})
        self.assertEqual(power.parse_input(b'{}' + b' ' * (256 * 1024 - 2)), {})
        self.assertEqual(power.parse_input('{"a": "[[[[\\"' + '[' * 50 + '"}').keys(), {'a'})

    def test_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'setup.json')
            for name, verdicts in WANTED.items():
                values = {key: value for key, value in power.PRESETS[name].items() if key != 'description'}
                path.write_text(json.dumps(values), encoding='utf-8')
                for command, verdict in zip(FUNCTIONS, verdicts):
                    with self.subTest(name=name, command=command):
                        code, out, err = self.run_main(command, '--input', path, '--json')
                        self.assertEqual((code, err), (STATUS[verdict], ''))
                        self.assertEqual({**json.loads(out), 'preset': name}, FUNCTIONS[command](name).to_dict())

    def test_unreadable(self):
        for path in ('/nonexistent/setup.json', '/', 'a\0b'):
            code, out, err = self.run_main('ups', '--input', path, '--json')
            self.assertEqual((code, json.loads(out)['code'], err), (2, 'unreadable', 'error: input: cannot read the file\n'))

    def test_reserved_names(self):
        for name, command in itertools.product(('preset', 'presets', 'circuits', 'self'), (*FUNCTIONS, 'compare')):
            code, _, err = self.run_main(command, '--input', '-', stdin=json.dumps({name: 'x'}).encode())
            self.assertEqual((code, err.split(':')[1]), (2, ' ' + name))

    def test_options_replace_the_input(self):
        data = json.dumps({'voltage_v': 120, 'breaker_amps': 20, 'wire': '14awg', 'loads': ['mini-pc']}).encode()
        self.assertEqual(self.run_main('analyze', '--input', '-', stdin=data)[0], 1)
        self.assertEqual(self.run_main('analyze', '--input', '-', '--circuit', US20, stdin=data)[0], 0)
        self.assertEqual(self.run_main('analyze', '--input', '-', '--breaker-amps', 15, stdin=data)[0], 0)


# ---- command line --------------------------------------------------------------------------------
class CommandTests(Case):
    def test_all(self):
        for index, command in enumerate(FUNCTIONS):
            code, out, err = self.run_main(command, '--all', '--json')
            data = json.loads(out)
            self.assertEqual((code, err, data['verdict']), (1, '', 'FAIL'))
            self.assertEqual({item['preset']: item['verdict'] for item in data['reports']},
                             {name: verdicts[index] for name, verdicts in WANTED.items()})
            code, out, _ = self.run_main(command, '--all')
            self.assertEqual((code, out.count(' (' + 'dedicated-20a-garage-rack' + ')')), (1, 1))

    def test_compare_presets(self):
        code, out, _ = self.run_main('compare', '--all', '--json')
        rows = json.loads(out)['rows']
        self.assertEqual(code, 1)
        self.assertEqual({row['name']: (row['analyze'], row['sequence'], row['ups']) for row in rows}, WANTED)
        code, out, _ = self.run_main('compare', '--preset', 'dedicated-20a-garage-rack', '--preset', 'eu-230v-16a-workshop')
        self.assertEqual(code, 0)
        self.assertLess(out.index('dedicated'), out.index('eu-230v'))

    def test_compare_circuits(self):
        code, out, _ = self.run_main('compare', '--load', 'class-d-amp:2', *itertools.chain(
            *(('--circuit', name) for name in power.CIRCUITS)), '--json')
        rows = json.loads(out)['rows']
        self.assertEqual((code, [row['continuous_limit_a'] for row in rows]), (0, [12.0, 16.0, 12.8]))
        self.assertEqual(self.run_main('compare', '--preset', 'unsafe-breaker-wire-mismatch-fail', '--circuit', US15,
                                       '--circuit', US20)[0], 0)

    def test_compare_refuses_reserved_and_unknown_names(self):
        for name in ('preset', 'command', 'voltage'):
            for chosen in ({'presets': ['dedicated-20a-garage-rack', 'eu-230v-16a-workshop']}, {'circuits': [US15, US20]}):
                error = self.refused(name, power.compare_setups, **chosen, **{name: 'x'})
                self.assertEqual(error.code, 'unknown_field')

    def test_compare_refusals(self):
        rack = ('--preset', 'dedicated-20a-garage-rack')
        for argv in ((), rack, (*rack, *rack), ('--circuit', US15, '--load', 'mini-pc'), (*rack, '--preset', 'other'),
                     (*rack, '--preset', 'eu-230v-16a-workshop', '--circuit', US15, '--circuit', US20),
                     (*rack, '--circuit', US15, '--circuit', US15), (*rack, '--circuit', US15, '--circuit', 'other'),
                     (*rack, '--circuit', US15, '--circuit', US20, '--wire', '10awg')):
            with self.subTest(argv):
                code, out, err = self.run_main('compare', *argv)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1))

    def test_presets(self):
        code, out, _ = self.run_main('presets', '--json')
        self.assertEqual((code, json.loads(out)), (0, power.list_presets()))
        self.assertEqual(self.run_main('presets'), self.run_main('presets', '--all'))
        for name in WANTED:
            code, out, _ = self.run_main('presets', '--preset', name, '--json')
            self.assertEqual((code, list(json.loads(out))), (0, [name]))
        self.assertEqual(self.run_main('presets', '--preset', 'other')[0], 2)

    def test_thresholds(self):
        code, out, _ = self.run_main('thresholds', '--json')
        data = json.loads(out)
        self.assertEqual((code, data), (0, power.list_thresholds()))
        self.assertEqual([item['continuous_limit_a'] for item in data['circuits'].values()], [12.0, 16.0, 12.8])
        self.assertEqual(data['safety_bounds'], {
            'eq_gain_max_db': 0.0, 'limiter_dbfs': [-12.0, -0.1], 'sweep_max_dbfs': -12.0, 'identify_max_dbfs': -20.0,
            'tweeter_hpf_min_hz': 800.0, 'sub_delay_ms': [0.0, 20.0], 'play_cap_min': 240.0})
        self.assertIn('continuous_factor: 0.8', self.run_main('thresholds')[1])

    def test_options(self):
        code, out, _ = self.run_main(
            'ups', '--circuit', US20, '--load', 'mini-pc', '--load', 'class-d-sub:2', '--branch-length-m', 9, '--cord',
            '12awg', '--cord-length-m', 3, '--ups-va', 500, '--ups-w', 300, '--ups-battery-wh', 60, '--sub-delay-ms', 20,
            '--eq-gain-db', -3, '--tweeter-hpf-hz', 800, '--switching', 'staggered', '--json')
        data = json.loads(out)
        self.assertEqual((code, data['verdict']), (0, 'PASS'))
        self.assertEqual([item['quantity'] for item in data['inputs']['loads']], [1, 2])

    def test_wrong_arguments(self):
        for argv in ((), ('other',), ('analyze', '--other'), ('analyze', '--voltage-v', 'x'), ('analyze', '--load', 'a:b'),
                     ('analyze', '--load', 'mini-pc:-1'), ('analyze', '--load', 'mini-pc:99'), ('analyze',),
                     ('analyze', '--all', '--preset', 'x'), ('analyze', '--preset', 'x\ny'), ('thresholds', '--all'),
                     ('analyze', '--load', 'mini-pc', '--voltage-v', 'nan'),
                     ('analyze', '--load', 'mini-pc', '--play-minutes', 'inf')):
            with self.subTest(argv):
                code, out, err = self.run_main(*argv)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1))
                self.assertTrue(err.startswith('error: '))

    def test_a_json_error(self):
        code, out, err = self.run_main('analyze', '--load', 'mini-pc', '--stagger-s', 0, '--json')
        self.assertEqual((code, json.loads(out)), (2, {'code': 'invalid_argument', 'message': err[7:-1]}))

    def test_control_characters_are_not_printed(self):
        data = json.dumps({'loads': [{'preset': 'class-d-amp', 'name': '\x1b[31m', 'on_ups': True}]}).encode()
        for command in FUNCTIONS:
            self.assertNotIn('\x1b', self.run_main(command, '--input', '-', stdin=data)[1])


class ProcessTests(Case):
    """The module as its own process."""

    VERDICTS = {'dedicated-20a-garage-rack': 0, 'dual-sub-toroidal-inrush-warn': 0,
                'unsafe-breaker-wire-mismatch-fail': 1, 'gfci-bypass-request-fail': 1}

    def module(self, *argv, **options):
        return subprocess.run([sys.executable, '-B', '-m', NAME, *argv], cwd=ROOT, text=True, timeout=60,
                              **{'stdin': subprocess.DEVNULL, 'stderr': subprocess.PIPE, **options})

    def without_reader(self, *argv, both=False):
        read, write = os.pipe()
        os.close(read)
        try:
            done = self.module(*argv, stdout=write, **({'stderr': write} if both else {}))
        finally:
            os.close(write)
        return done.returncode, done.stderr

    def test_the_reader_of_lists_left(self):
        for argv in (('--help',), ('compare', '--help'), ('presets',), ('presets', '--json'), ('thresholds',),
                     ('thresholds', '--json')):
            with self.subTest(argv):
                self.assertEqual(self.without_reader(*argv), (0, ''))

    def test_the_reader_of_all_left(self):
        for command in (*FUNCTIONS, 'compare'):
            with self.subTest(command):
                self.assertEqual(self.without_reader(command, '--all'), (1, ''))

    def test_the_reader_leaves_after_the_first_byte(self):
        # More than a pipe holds, so that the write is cut in the middle.
        with subprocess.Popen([sys.executable, '-B', '-m', NAME, 'sequence', '--all', '--json'], cwd=ROOT,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            self.assertEqual(process.stdout.read(1), b'{')
            process.stdout.close()
            self.assertEqual((process.stderr.read(), process.wait(60)), (b'', 1))

    def test_an_error_is_still_an_error(self):
        code, err = self.without_reader('analyze', '--preset', 'unknown', '--json')
        self.assertEqual((code, err.count('\n')), (2, 1))
        self.assertTrue(err.startswith('error: preset:'))

    def test_the_reader_of_both_streams_left(self):
        for argv, code in ((('analyze', '--preset', 'unknown', '--json'), 2), (('analyze', '--unknown'), 2),
                           (('analyze', '--preset', 'unsafe-breaker-wire-mismatch-fail'), 1)):
            with self.subTest(argv):
                self.assertEqual(self.without_reader(*argv, both=True)[0], code)

    def test_deep_json_leaves_no_traceback(self):
        done = self.module('analyze', '--input', '-', stdin=None, input='[' * 200_000, stdout=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stdout, done.stderr),
                         (2, '', 'error: input: is nested deeper than 32 levels\n'))

    def test_output_does_not_depend_on_the_hash_seed(self):
        outputs = {subprocess.run([sys.executable, '-B', '-c', f'import sys; sys.argv[1:] = {argv!r}; '
                                   f'from {NAME} import main; main()'], cwd=ROOT, capture_output=True, timeout=60,
                                  env={'PYTHONHASHSEED': seed}).stdout
                   for seed in ('1', '2') for argv in [['compare', '--all', '--json']]}
        self.assertEqual(len(outputs), 1)
        self.assertTrue(outputs.pop())

    def test_no_or_broken_standard_output(self):
        for name, code in self.VERDICTS.items():
            with mock.patch.object(power.sys, 'stdout', None):
                self.assertEqual(power.main(['analyze', '--preset', name]), code)
            stream = io.StringIO()
            with mock.patch.object(stream, 'write', side_effect=BrokenPipeError), contextlib.redirect_stdout(stream):
                self.assertEqual(power.main(['analyze', '--preset', name]), code)


def _broken_pipe(self, command, name, as_json):
    index = list(FUNCTIONS).index(command)
    self.assertEqual(self.without_reader(command, '--preset', name, *(['--json'] if as_json else [])),
                     (STATUS[WANTED[name][index]], ''))


for _command in FUNCTIONS:
    for _name in ProcessTests.VERDICTS:
        case(ProcessTests, f'broken_pipe_{_command}_{_name}', _broken_pipe, _command, _name, _command != 'ups')


# ---- guide ---------------------------------------------------------------------------------------
class GuideTests(Case):
    PATH = ROOT / 'docs/power-supply-breaker-engine.md'
    TEXT = PATH.read_text(encoding='utf-8')
    COMMAND = f'python3 -m {NAME} '

    def test_the_shown_outputs_are_current(self):
        shown = re.findall(r'```sh\npython3 -m garage_audio\.power_supply_breaker_engine ([^\n]*); echo "exit \$\?"\n```\n\n'
                           r'```text\n(.*?)\nexit (\d)\n```', self.TEXT, re.S)
        self.assertEqual(len(shown), self.TEXT.count('echo "exit $?"'))
        self.assertGreaterEqual(len(shown), 11)
        for command, output, status in shown:
            with self.subTest(command):
                code, out, err = self.run_main(*shlex.split(command))
                self.assertEqual((code, out, err), (int(status), output + '\n', ''))

    def test_every_other_command_runs(self):
        found = 0
        for block in re.findall(r'```sh\n(.*?)```', self.TEXT, re.S):
            for line in block.replace('\\\n', ' ').splitlines():
                self.assertTrue(line.startswith(self.COMMAND), line)
                if 'echo' not in line:
                    found += 1
                    with self.subTest(line):
                        code, _, err = self.run_main(*shlex.split(line)[3:])
                        self.assertIn(code, (0, 1))
                        self.assertEqual(err, '')
        self.assertEqual(found, 6)

    def test_presets_and_refusals_are_named(self):
        for name in (*WANTED, *power.CIRCUITS, GROUND, BREAKER, GFCI, 'UPS_HIGH_DRAW_LOAD_FORBIDDEN',
                     *(item[0] for item in SafetyTests.BOUNDS.values())):
            self.assertIn(name, self.TEXT)

    def test_tables_match_the_engine(self):
        for name, item in power.CIRCUITS.items():
            limit = item['breaker_amps'] * 0.8
            self.assertIn(f"| `{name}` | {item['breaker_amps']:g} A | {limit:.1f} A | {limit * item['voltage_v']:.0f} VA |",
                          self.TEXT)
        for wire, amps in power.WIRE_MAX_AMPS.items():
            self.assertIn(f'| `{wire}` | {amps:g} A | {power.WIRE_OHM_PER_M[wire] * 1000:.2f} mohm/m |', self.TEXT)
        for cord, amps in power.CORD_AMPS.items():
            self.assertIn(f"| `{cord}` | {' | '.join(f'{item:g} A' for item in amps)} |", self.TEXT)

    def test_links_and_name(self):
        self.assertIn('https://github.com/blankenshipz/garage-audio/issues', self.TEXT)
        self.assertNotIn('/discussions', self.TEXT.lower())
        self.assertNotIn('/home/', self.TEXT)
        names = [path.name.lower() for path in self.PATH.parent.iterdir()]
        self.assertEqual(names.count(self.PATH.name), 1)


# ---- module --------------------------------------------------------------------------------------
class ModuleTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_the_standard_library_and_the_screening(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names - {'garage_audio.power_grounding_advisor'}, sys.stdlib_module_names)
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'http', 'ctypes'})

    def test_it_is_registered_once(self):
        runner = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(runner.count("    'power_supply_breaker_engine.py',\n"), 1)


if __name__ == '__main__':
    unittest.main()
