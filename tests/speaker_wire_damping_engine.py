"""The speaker wire damping engine: wire tables, loss, damping, ripple, verdicts, recommendations and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The expected numbers are
worked out here again. Run it with PYTHONPATH=. python3 -B tests/speaker_wire_damping_engine.py.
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
from garage_audio import speaker_wire_damping_engine as sw

MODULE = ROOT / 'garage_audio/speaker_wire_damping_engine.py'
PAGE = ROOT / 'docs/speaker-wire-damping-engine.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '8', 'empty': '',
               'list': [8], 'dict': {}, 'complex': 1j, 'bytes': b'8', 'huge': 10 ** 400}
COPPER = {10: 0.9989, 12: 1.588, 14: 2.525, 16: 4.016, 18: 6.385, 20: 10.15, 22: 16.14}
ALPHA = {'copper': 0.00393, 'cca': 0.00403}
TEMPERATURES = (-20, -5, 0, 20, 30, 45, 55, 60)
VERDICTS = {'short-bench-14awg-copper': 'PASS', 'rafter-run-50ft-12awg-copper': 'PASS',
            'rafter-run-50ft-16awg-cca-warn': 'WARN', 'driveway-90ft-4ohm-18awg-fail': 'FAIL',
            'passive-subwoofer-40ft-10awg': 'PASS', 'biamp-tweeter-vs-woofer-split': 'PASS',
            'hot-attic-55c-derating': 'PASS', 'overcurrent-ampacity-fail': 'FAIL'}
BASE = {'length_ft': 20.0, 'awg': 12, 'nominal_ohm': 8.0, 'z_min_ohm': 6.0, 'z_max_ohm': 30.0,
        'amp_damping_factor': 200.0}
RUN = {name: value for name, value in BASE.items() if name != 'awg'}
ARGS = ('--length-ft', '20', '--awg', '12', '--nominal-ohm', '8')
# field: (accepted, refused)
SAFETY = {'eq_gain_db': ((0.0, 0, -0.1, -12.0), (0.01, 1e-9, 3.0)),
          'limiter_dbfs': ((-12.0, -6.0, -0.1), (-12.01, -0.09, 0.0, 1.0)),
          'sweep_dbfs': ((-12.0, -30.0), (-11.99, 0.0)),
          'identify_dbfs': ((-20.0, -40.0), (-19.99, -12.0, 0.0)),
          'tweeter_hpf_hz': ((800.0, 2500), (799.99, 0.0, -800.0)),
          'sub_delay_ms': ((0.0, 7.5, 20.0), (-0.01, 20.01, 100.0)),
          'playback_minutes': ((1, 240.0), (0.0, -1.0, 240.01))}


def expected_loop(length, awg, material='copper', ambient=20.0, connectors=0.0):
    """The loop resistance, worked out here again."""
    unit = COPPER[awg] / (0.63 if material == 'cca' else 1.0)
    return 2 * length * unit / 1000 * (1 + ALPHA[material] * (ambient - 20)) + connectors


class Case(unittest.TestCase):
    """Helpers for refusals."""

    def refuses(self, name, function, *args, **values):
        with self.assertRaises(sw.SpeakerWireDampingError) as caught:
            function(*args, **values)
        self.assertTrue(caught.exception.message.startswith(name + ':'), caught.exception.message)
        self.assertIsInstance(caught.exception, ValueError)
        return caught.exception


class WireTests(Case):
    def test_copper_table(self):
        self.assertEqual(sw.AWGS, tuple(COPPER))
        for awg, ohm in COPPER.items():
            with self.subTest(awg=awg):
                self.assertEqual(sw.resistance_per_1000ft(awg), ohm)
                self.assertAlmostEqual(sw.resistance_per_m(awg), ohm / 304.8, places=15)

    def test_table_agrees_with_the_geometry(self):
        for awg in COPPER:
            with self.subTest(awg=awg):
                diameter = 0.127 * 92 ** ((36 - awg) / 39)
                area = math.pi * diameter ** 2 / 4
                self.assertAlmostEqual(sw.awg_diameter_mm(awg), diameter, places=12)
                self.assertAlmostEqual(sw.awg_area_mm2(awg), area, places=12)
                derived = 1.7241e-8 / (area * 1e-6) * 304.8
                self.assertLess(abs(derived / COPPER[awg] - 1), 0.001)

    def test_known_diameters(self):
        for awg, diameter in {10: 2.588, 12: 2.053, 14: 1.628, 16: 1.291, 18: 1.024, 20: 0.812, 22: 0.644}.items():
            with self.subTest(awg=awg):
                self.assertAlmostEqual(sw.awg_diameter_mm(awg), diameter, delta=0.0006)

    def test_cca_ratio(self):
        for awg in COPPER:
            with self.subTest(awg=awg):
                ratio = sw.resistance_per_1000ft(awg, 'cca') / sw.resistance_per_1000ft(awg)
                self.assertAlmostEqual(ratio, 1 / 0.63, places=12)
                self.assertTrue(1.55 <= ratio <= 1.6)

    def test_material_names(self):
        for name, awg in itertools.product(('copper', 'COPPER', 'OFHC', 'ofhc', 'ETP', 'etp', 'Etp'), (10, 16, 22)):
            with self.subTest(name=name, awg=awg):
                self.assertEqual(sw.resistance_per_1000ft(awg, name), COPPER[awg])
        self.assertEqual(sw.resistance_per_1000ft(16, 'CCA'), sw.resistance_per_1000ft(16, 'cca'))

    def test_temperature(self):
        for material, ambient, awg in itertools.product(ALPHA, TEMPERATURES, (10, 14, 18, 22)):
            with self.subTest(material=material, ambient=ambient, awg=awg):
                factor = 1 + ALPHA[material] * (ambient - 20)
                self.assertAlmostEqual(sw.temperature_factor(ambient, material), factor, places=14)
                self.assertAlmostEqual(sw.resistance_per_1000ft(awg, material, ambient),
                                       sw.resistance_per_1000ft(awg, material) * factor, places=12)
        self.assertAlmostEqual(sw.temperature_factor(60), 1.1572)
        self.assertAlmostEqual(sw.temperature_factor(-20), 0.8428)

    def test_loop(self):
        for length, awg, material, ambient, connectors in itertools.product(
                (0.5, 25, 90), COPPER, ALPHA, (-20, 20, 60), (0.0, 0.02)):
            with self.subTest(length=length, awg=awg, material=material, ambient=ambient, connectors=connectors):
                self.assertAlmostEqual(sw.loop_resistance(length, awg, material, ambient, connectors),
                                       expected_loop(length, awg, material, ambient, connectors), places=12)

    def test_ampacity(self):
        chassis = {10: 55, 12: 41, 14: 32, 16: 22, 18: 16, 20: 11, 22: 7}
        for awg in COPPER:
            with self.subTest(awg=awg):
                copper, cca = sw.ampacity(awg), sw.ampacity(awg, 'cca')
                self.assertLess(copper, chassis[awg])
                self.assertLessEqual(cca, copper * math.sqrt(0.63))
                self.assertEqual(sw.ampacity(awg, 'copper', -20), copper)
                self.assertEqual(sw.ampacity(awg, 'copper', 30), copper)
                self.assertAlmostEqual(sw.ampacity(awg, 'copper', 55), copper * math.sqrt(20 / 45))
                self.assertLess(sw.ampacity(awg, 'copper', 60), sw.ampacity(awg, 'copper', 55))
        for table in (sw.COPPER_AMPACITY_A, sw.CCA_AMPACITY_A):
            self.assertEqual(list(table.values()), sorted(table.values(), reverse=True))


class MathTests(Case):
    def test_insertion_loss(self):
        for load, source in itertools.product((2, 3.2, 4, 8, 24), (0, 0.05, 0.2, 1.0, 4.0)):
            with self.subTest(load=load, source=source):
                loss = sw.insertion_loss_db(load, source)
                self.assertAlmostEqual(loss, -20 * math.log10(load / (load + source)), places=12)
                self.assertGreaterEqual(loss, 0)
        self.assertAlmostEqual(sw.insertion_loss_db(8, 8), 6.0206, places=4)

    def test_power_lost(self):
        for load, loop in itertools.product((3.2, 4, 8), (0, 0.1, 0.5, 4.0)):
            with self.subTest(load=load, loop=loop):
                amps = 10 / (load + loop)
                self.assertAlmostEqual(sw.power_lost_pct(load, loop), 100 * amps ** 2 * loop / (10 * amps), places=12)
        self.assertEqual(sw.power_lost_pct(8, 8), 50)

    def test_damping(self):
        for nominal, factor, loop in itertools.product((4, 8, 16), (10, 100, 1000), (0, 0.08, 0.4)):
            with self.subTest(nominal=nominal, factor=factor, loop=loop):
                amp = sw.amp_output_resistance(nominal, factor)
                self.assertAlmostEqual(amp, nominal / factor)
                self.assertAlmostEqual(sw.effective_damping_factor(nominal, amp, loop),
                                       1 / (1 / factor + loop / nominal), places=9)
        self.assertIsNone(sw.effective_damping_factor(8, 0, 0))
        self.assertIsNone(sw.effective_damping_factor(8, 5e-324, 0))

    def test_ripple(self):
        for low, high, source in itertools.product((2, 3.2, 6), (6, 24, 80), (0, 0.05, 0.3, 2.0)):
            with self.subTest(low=low, high=high, source=source):
                ripple = sw.ripple_db(low, high, source)
                self.assertAlmostEqual(ripple, 20 * math.log10((high / (high + source)) / (low / (low + source))))
                self.assertAlmostEqual(ripple, sw.insertion_loss_db(low, source) - sw.insertion_loss_db(high, source))
                self.assertGreaterEqual(ripple, 0)
        self.assertAlmostEqual(sw.ripple_db(3.2, 24, 0.5), 1.081938, places=5)
        self.assertEqual(sw.ripple_db(8, 8, 1), 0)
        self.refuses('z_min_ohm', sw.ripple_db, 9, 8, 1)

    def test_current(self):
        for power, load in itertools.product((1, 100, 1000), (2, 3.2, 8)):
            with self.subTest(power=power, load=load):
                self.assertAlmostEqual(sw.rms_current(power, load) ** 2 * load, power)

    def test_refuses_what_is_no_number(self):
        calls = {'ambient_c': lambda bad: sw.temperature_factor(bad), 'length_ft': lambda bad: sw.loop_resistance(bad, 12),
                 'load_ohm': lambda bad: sw.insertion_loss_db(bad, 1), 'source_ohm': lambda bad: sw.insertion_loss_db(8, bad),
                 'z_min_ohm': lambda bad: sw.ripple_db(bad, 8, 1), 'power_w': lambda bad: sw.rms_current(bad, 8),
                 'amp_damping_factor': lambda bad: sw.amp_output_resistance(8, bad)}
        for (name, call), (label, bad) in itertools.product(calls.items(), NOT_NUMBERS.items()):
            with self.subTest(name=name, bad=label):
                self.refuses(name, call, bad)


class VerdictTests(Case):
    def test_exact_boundaries(self):
        cases = [(sw.loss_verdict, 0.5, 1.0, 1), (lambda value: sw.loss_verdict(value, 'reference'), 0.25, 1.0, 1),
                 (sw.damping_verdict, 20.0, 10.0, -1), (sw.ripple_verdict, 0.25, 0.5, 1)]
        for index, (verdict, warn, fail, sign) in enumerate(cases):
            for value, wanted in ((warn, 'PASS'), (warn - sign * 1e-6, 'PASS'), (warn + sign * 1e-6, 'WARN'),
                                  (fail, 'WARN'), (fail - sign * 1e-6, 'WARN'), (fail + sign * 1e-6, 'FAIL')):
                with self.subTest(case=index, value=value):
                    self.assertEqual(verdict(value), wanted)
        self.assertEqual(sw.damping_verdict(None), 'PASS')

    def test_current_boundary(self):
        for awg, material in itertools.product(COPPER, ALPHA):
            limit = sw.ampacity(awg, material)
            for factor, wanted in ((1, 'PASS'), (0.999, 'PASS'), (1.001, 'FAIL')):
                with self.subTest(awg=awg, material=material, factor=factor):
                    power = (limit * factor) ** 2 * 8
                    report = sw.analyze(**{**BASE, 'z_min_ohm': 8, 'awg': awg, 'material': material, 'length_ft': 0.5,
                                           'power_w': power})
                    found = {item['check']: item['verdict'] for item in report['findings']}
                    self.assertEqual(found['current'], wanted)

    def test_boundaries_through_analyze(self):
        # A source resistance that puts one number right on its limit, in an amplifier and no wire to speak of.
        for limit, before, after in ((0.5, 'PASS', 'WARN'), (1.0, 'WARN', 'FAIL')):
            source = 8 * (10 ** (limit / 20) - 1)
            for change, wanted in ((-1e-4, before), (1e-4, after)):
                with self.subTest(limit=limit, change=change):
                    report = sw.analyze(length_ft=1e-9, awg=10, nominal_ohm=100, z_min_ohm=8, z_max_ohm=8,
                                        amp_output_ohm=source + change, connector_ohm=0)
                    self.assertEqual(report['verdict'], wanted)


    def test_float_noise_on_the_limits(self):
        for noise in (-1e-12, 0, 1e-12):
            with self.subTest(noise=noise):
                self.assertEqual([sw.loss_verdict(0.5 + noise), sw.loss_verdict(0.25 + noise, 'reference'),
                                  sw.damping_verdict(20 + noise), sw.ripple_verdict(0.25 + noise),
                                  sw.current_verdict(15 + noise, 15)], ['PASS'] * 5)
                self.assertEqual([sw.loss_verdict(1 + noise), sw.damping_verdict(10 + noise),
                                  sw.ripple_verdict(0.5 + noise)], ['WARN'] * 3)

    def test_every_check_exactly_on_its_limit(self):
        def ratio(limit):
            return 10 ** (limit / 20)
        for limit, target, wanted in ((0.5, 'standard', 'PASS'), (0.25, 'reference', 'PASS'), (1.0, 'standard', 'WARN')):
            for load in (2, 3.2, 6.2, 8):
                with self.subTest(check='loss', limit=limit, load=load):
                    self.assertEqual(self.check('loss', load * (ratio(limit) - 1), target, load, load), wanted)
        for limit, wanted in ((20, 'PASS'), (10, 'WARN')):
            for nominal in (3, 4, 6, 8, 16):
                with self.subTest(check='damping', limit=limit, nominal=nominal):
                    self.assertEqual(self.check('damping', nominal / limit, 'standard', 2, nominal, nominal), wanted)
        for limit, wanted in ((0.25, 'PASS'), (0.5, 'WARN')):
            for low, high in ((3.2, 24), (6, 30), (7, 14)):
                with self.subTest(check='ripple', limit=limit, low=low):
                    gain = ratio(limit)             # solved for the source: (1 + s / low) / (1 + s / high) = gain
                    source = (gain - 1) / (1 / low - gain / high)
                    self.assertEqual(self.check('ripple', source, 'standard', low, high), wanted)

    @staticmethod
    def check(name, source, target, low, high, nominal=100):
        report = sw.analyze(length_ft=1e-12, awg=10, nominal_ohm=nominal, z_min_ohm=low, z_max_ohm=high,
                            amp_output_ohm=source, connector_ohm=0, target=target)
        return next(item['verdict'] for item in report['findings'] if item['check'] == name)

    def test_what_is_no_number_never_passes(self):
        calls = {'loss_db': sw.loss_verdict, 'damping_factor': sw.damping_verdict, 'ripple_db': sw.ripple_verdict,
                 'current_a': lambda bad: sw.current_verdict(bad, 5), 'ampacity_a': lambda bad: sw.current_verdict(5, bad)}
        for (name, call), (label, bad) in itertools.product(calls.items(), NOT_NUMBERS.items()):
            with self.subTest(name=name, bad=label):
                self.refuses(name, call, bad)


class AnalyzeTests(Case):
    def test_grid(self):
        for length, awg, material, ambient, (nominal, low, high) in itertools.product(
                (5, 50, 100), COPPER, ALPHA, (-20, 55), ((8, 6, 30), (4, 3.2, 24))):
            with self.subTest(length=length, awg=awg, material=material, ambient=ambient, nominal=nominal):
                report = sw.analyze(length_ft=length, awg=awg, material=material, ambient_c=ambient, connector_ohm=0.02,
                                    nominal_ohm=nominal, z_min_ohm=low, z_max_ohm=high, amp_damping_factor=100)
                found = report['results']
                loop = expected_loop(length, awg, material, ambient, 0.02)
                source = loop + nominal / 100
                losses = [20 * math.log10((load + source) / load) for load in (low, nominal, high)]
                factor, ripple = nominal / source, losses[0] - losses[2]
                for name, wanted in (('loop_ohm', loop), ('source_ohm', source), ('loss_z_min_db', losses[0]),
                                     ('loss_nominal_db', losses[1]), ('loss_z_max_db', losses[2]),
                                     ('effective_damping_factor', factor), ('ripple_db', ripple),
                                     ('power_lost_pct', 100 * loop / (low + loop))):
                    self.assertAlmostEqual(found[name], wanted, places=5, msg=name)
                fail = losses[0] > 1 or factor < 10 or ripple > 0.5
                warn = losses[0] > 0.5 or factor < 20 or ripple > 0.25
                self.assertEqual(report['verdict'], 'FAIL' if fail else 'WARN' if warn else 'PASS')
                self.assertEqual(report['ok'], not fail)
                self.assertEqual(bool(report['recommendations']), report['verdict'] != 'PASS')

    def test_meters(self):
        for feet in (1, 33, 164):
            with self.subTest(feet=feet):
                values = {name: value for name, value in BASE.items() if name != 'length_ft'}
                metric = sw.analyze(**values, length_m=feet * 0.3048)
                self.assertEqual(metric['results'], sw.analyze(**values, length_ft=feet)['results'])
        self.assertEqual(sw.analyze(**{**values, 'length_m': 1524})['results']['length_ft'], 5000)

    def test_amplifier_either_way(self):
        values = {name: value for name, value in BASE.items() if name != 'amp_damping_factor'}
        self.assertEqual(sw.analyze(**values, amp_output_ohm=0.04)['results'], sw.analyze(**BASE)['results'])
        self.assertIn('amp_damping_factor', sw.analyze(**values)['assumed'])

    def test_unlimited_damping(self):
        for tiny in (0, 1e-320):
            report = sw.analyze(length_ft=1e-320, awg=10, nominal_ohm=8, amp_output_ohm=tiny, connector_ohm=0)
            self.assertIsNone(report['results']['effective_damping_factor'])
            json.dumps(report, allow_nan=False)

    def test_assumed_impedances(self):
        for nominal in (0.5, 4, 8, 1000):
            with self.subTest(nominal=nominal):
                report = sw.analyze(length_ft=1, awg=10, nominal_ohm=nominal)
                self.assertAlmostEqual(report['inputs']['z_min_ohm'], 0.8 * nominal)
                self.assertAlmostEqual(report['inputs']['z_max_ohm'], 5 * nominal)
                self.assertLessEqual({'z_min_ohm', 'z_max_ohm'}, set(report['assumed']))

    def test_inputs_give_the_same_report(self):
        for name in VERDICTS:
            report = sw.analyze(name)
            for item in report.get('reports', [report]):
                with self.subTest(name=name, label=item['label']):
                    again = sw.analyze(**item['inputs'])
                    self.assertEqual((again['results'], again['findings']), (item['results'], item['findings']))

    def test_power_is_optional(self):
        report = sw.analyze(**BASE)
        self.assertIsNone(report['results']['current_a'])
        self.assertTrue(report['not_judged'])
        self.assertEqual(sw.analyze(**BASE, power_w=10)['not_judged'], [])

    def test_material_is_echoed(self):
        report = sw.analyze(**BASE, material='OFHC')
        self.assertEqual((report['inputs']['material'], report['results']['conductor']), ('ofhc', 'copper'))

    def test_runs(self):
        report = sw.analyze(**RUN, runs=[{'awg': 10}, {'awg': 22, 'length_m': 50, 'label': 'long'}])
        self.assertEqual([item['verdict'] for item in report['reports']], ['PASS', 'FAIL'])
        self.assertEqual((report['verdict'], report['ok']), ('FAIL', False))
        self.assertNotIn('length_ft', report['reports'][1]['inputs'])

    def test_explains_bass_and_midrange(self):
        text = ' '.join(sw.analyze(**BASE)['explanation'])
        self.assertIn('muddies the bass', text)
        self.assertIn('tilts the midrange', text)


class ValidationTests(Case):
    def test_not_numbers(self):
        for name, (label, bad) in itertools.product(sw.NUMBERS, NOT_NUMBERS.items()):
            with self.subTest(name=name, bad=label):
                values = {key: value for key, value in BASE.items()
                          if not any(name in pair and key in pair for pair in sw.EITHER)}
                self.refuses(name, sw.analyze, **{**values, name: bad})

    def test_ranges(self):
        for name, (low, high, _) in sw.LIMITS.items():
            for bad in (low - 0.001, high * 1.001 + 0.001, *((low,) if name in sw.ABOVE else ())):
                with self.subTest(name=name, bad=bad):
                    values = {key: value for key, value in BASE.items()
                              if not any(name in pair and key in pair for pair in sw.EITHER)}
                    self.refuses(name, sw.analyze, **{**values, name: bad})

    def test_ambient_ends(self):
        for ambient in (-20, 60):
            self.assertEqual(sw.analyze(**BASE, ambient_c=ambient)['inputs']['ambient_c'], ambient)
        for ambient in (-20.001, 60.001):
            self.refuses('ambient_c', sw.analyze, **BASE, ambient_c=ambient)

    def test_awg(self):
        for bad in (0, -12, 8, 9, 11, 13, 24, 12.0, '12', True, NAN, [12], 10 ** 400):
            with self.subTest(bad=type(bad).__name__):
                self.refuses('awg', sw.analyze, **{**BASE, 'awg': bad})
                self.refuses('awg', sw.recommend, **{**BASE, 'awg': bad})

    def test_material(self):
        for bad in ('', 'silver', ' copper', 'copper ', 0, True, ['copper'], {}, NAN, b'copper'):
            with self.subTest(bad=bad):
                self.refuses('material', sw.analyze, **BASE, material=bad)

    def test_names(self):
        for name, bad in itertools.product(('target', 'preset'), ('', 'x', 'STANDARD', 1, True, [], {})):
            with self.subTest(name=name, bad=bad):
                self.refuses(name, sw.analyze, **{**BASE, name: bad})
        for bad in ('', 'a\n', '\x1b[31m', 'é', '\ud800', 'x' * 61, 1, []):
            with self.subTest(label=ascii(bad)):
                self.refuses('label', sw.analyze, **BASE, label=bad)

    def test_safety(self):
        for name, (accepted, refused) in SAFETY.items():
            for value, function in itertools.product(accepted, (sw.analyze, sw.recommend, sw.compare)):
                with self.subTest(name=name, value=value, function=function.__name__):
                    report = function(**{**BASE, name: value})
                    self.assertEqual(report['inputs'][name], value)
            for value, function in itertools.product(refused, (sw.analyze, sw.recommend, sw.compare)):
                with self.subTest(name=name, value=value, function=function.__name__):
                    self.refuses(name, function, **{**BASE, name: value})

    def test_safety_covers_every_field(self):
        self.assertEqual(set(SAFETY), set(sw.SAFETY_LIMITS))

    def test_exclusive_missing_and_unknown(self):
        self.refuses('length_m', sw.analyze, **BASE, length_m=3)
        self.refuses('amp_output_ohm', sw.analyze, **BASE, amp_output_ohm=0.1)
        self.refuses('z_min_ohm', sw.analyze, **{**BASE, 'z_min_ohm': 31})
        for name in ('length_ft', 'awg', 'nominal_ohm'):
            with self.subTest(name=name):
                values = {key: value for key, value in BASE.items() if key != name}
                self.assertEqual(self.refuses(name, sw.analyze, **values).code, 'missing_field')
        self.assertEqual(self.refuses("'gauge'", sw.analyze, **BASE, gauge=12).code, 'unknown_field')
        self.refuses("'gauge'", sw.analyze, runs=[{**BASE, 'gauge': 12}])

    def test_minimum_impedance_is_the_lowest(self):
        for function in (sw.analyze, sw.recommend, sw.compare):
            with self.subTest(function=function.__name__):
                error = self.refuses('z_min_ohm', function, **{**BASE, 'z_min_ohm': 8.01})
                self.assertIn('nominal_ohm', error.message)
                self.assertIn('z_max_ohm', self.refuses('z_min_ohm', function, **{**BASE, 'z_max_ohm': 5.9}).message)
                function(**{**BASE, 'z_min_ohm': 8})

    def test_bad_runs(self):
        for bad in ([], {}, 'x', 1, [1], [None], [BASE] * 65):
            with self.subTest(bad=str(bad)[:20]):
                self.refuses('runs', sw.analyze, runs=bad)
        self.refuses('runs', sw.analyze, 'short-bench-14awg-copper', runs=[BASE])


class RecommendTests(Case):
    """A gauge as a number: a thinner wire has a higher one, and 0 stands for none."""

    def gauges(self, **values):
        found = sw.recommend(**values)['recommended']
        return [found[material]['awg'] or 0 for material in ('copper', 'cca')]

    def test_it_is_the_thinnest_that_passes(self):
        for length, power, target, (nominal, low, high) in itertools.product(
                (5, 20, 45), (None, 50, 900), sw.TARGETS, ((8, 6.4, 25), (4, 3.4, 12), (16, 13, 60))):
            values = {'length_ft': length, 'power_w': power, 'target': target, 'nominal_ohm': nominal, 'z_min_ohm': low,
                      'z_max_ohm': high, 'amp_damping_factor': 400}
            with self.subTest(**values):
                for material, item in sw.recommend(**values)['recommended'].items():
                    passing = [awg for awg in COPPER
                               if sw.analyze(**values, awg=awg, material=material)['verdict'] == 'PASS']
                    self.assertEqual(item['awg'], max(passing, default=None))
                    self.assertEqual(item['verdict'], 'PASS' if passing else 'FAIL')

    def assert_never_thinner(self, series):
        for before, after in itertools.pairwise(series):
            for first, second in zip(before, after):
                self.assertLessEqual(second, first)

    def test_longer_is_never_thinner(self):
        for (nominal, low, high), power, ambient in itertools.product(
                ((8, 6, 30), (4, 3.2, 24), (16, 12, 16)), (None, 400), (-20, 20, 60)):
            with self.subTest(nominal=nominal, power=power, ambient=ambient):
                self.assert_never_thinner([self.gauges(
                    length_ft=length, nominal_ohm=nominal, z_min_ohm=low, z_max_ohm=high, power_w=power,
                    ambient_c=ambient, amp_damping_factor=500) for length in (1, 3, 6, 10, 15, 25, 40, 60, 100, 200)])

    def test_lower_impedance_is_never_thinner(self):
        for length, power, amplifier in itertools.product(
                (3, 10, 25, 60), (None, 300), ({'amp_damping_factor': 300}, {'amp_output_ohm': 0.02})):
            with self.subTest(length=length, power=power, amplifier=amplifier):
                fixed = {'length_ft': length, 'power_w': power, **amplifier}
                self.assert_never_thinner([self.gauges(nominal_ohm=8, z_min_ohm=low, z_max_ohm=30, **fixed)
                                           for low in (8, 7, 6, 5, 4, 3.2, 2)])
                self.assert_never_thinner([self.gauges(nominal_ohm=nominal, **fixed)
                                           for nominal in (32, 16, 12, 8, 6, 4, 2)])

    def test_hotter_or_louder_is_never_thinner(self):
        for length in (5, 20, 40):
            with self.subTest(length=length):
                values = {**RUN, 'length_ft': length}
                self.assert_never_thinner([self.gauges(**values, ambient_c=ambient, power_w=400)
                                           for ambient in TEMPERATURES])
                self.assert_never_thinner([self.gauges(**values, power_w=power) for power in (1, 100, 500, 2000, 8000)])

    def test_cca_and_reference_are_never_thinner(self):
        for length in (2, 5, 10, 20, 40, 80):
            with self.subTest(length=length):
                values = {'length_ft': length, 'nominal_ohm': 8, 'z_min_ohm': 7, 'z_max_ohm': 8, 'amp_damping_factor': 900}
                copper, cca = self.gauges(**values)
                self.assertLessEqual(cca, copper)
                self.assert_never_thinner([[copper, cca], self.gauges(**values, target='reference')])

    def test_reference_matters(self):
        values = {'length_ft': 20, 'nominal_ohm': 8, 'z_min_ohm': 8, 'z_max_ohm': 8, 'amp_damping_factor': 900}
        self.assertLess(self.gauges(**values, target='reference')[0], self.gauges(**values)[0])

    def test_no_gauge(self):
        report = sw.recommend(**{**RUN, 'length_ft': 500})
        self.assertEqual((report['verdict'], report['ok']), ('FAIL', False))
        self.assertIsNone(report['recommended']['copper']['awg'])
        self.assertIn('No gauge', report['recommendations'][0])

    def test_no_gauge_because_of_the_amplifier(self):
        report = sw.recommend(**{**RUN, 'amp_damping_factor': 10})
        self.assertEqual(report['verdict'], 'FAIL')
        self.assertIn('No wire can meet', report['recommendations'][0])

    def test_no_gauge_because_of_the_current(self):
        values = {'length_ft': 1, 'nominal_ohm': 4, 'amp_damping_factor': 500, 'power_w': 20000}
        for report in (sw.recommend(**values), sw.compare(**values), sw.analyze(**values, awg=10)):
            with self.subTest(kind=report['kind']):
                text = ' '.join(report['recommendations'])
                self.assertIn('Use less power', text)
                self.assertNotIn('Shorten', text)   # which would not change the current
        both = sw.recommend(**{**values, 'amp_damping_factor': 10})['recommendations']
        self.assertEqual(len(both), 2)

    def test_only_copper_is_enough(self):
        report = sw.recommend('passive-subwoofer-40ft-10awg')
        self.assertEqual([item['awg'] for item in report['recommended'].values()], [10, None])
        self.assertEqual(report['verdict'], 'PASS')

    def test_ampacity_decides(self):
        report = sw.recommend('overcurrent-ampacity-fail')
        self.assertEqual(report['recommended']['copper']['awg'], 12)
        self.assertEqual(report['recommended']['copper']['thinner_misses'], ['current'])


class CompareTests(Case):
    def test_rows_agree_with_analyze(self):
        for name in VERDICTS:
            report = sw.compare(name)
            for item in report.get('reports', [report]):
                self.assertEqual(len(item['wires']), 14)
                for row in item['wires']:
                    with self.subTest(name=name, awg=row['awg'], material=row['material']):
                        single = sw.analyze(**item['inputs'], awg=row['awg'], material=row['material'])
                        self.assertEqual(row['verdict'], single['verdict'])
                        self.assertEqual(row['ripple_db'], single['results']['ripple_db'])
                        self.assertEqual(row['missed'], [check['check'] for check in single['findings']
                                                         if check['verdict'] != 'PASS'])

    def test_verdict_is_the_best(self):
        for length, wanted in ((10, 'PASS'), (90, 'WARN'), (900, 'FAIL')):
            with self.subTest(length=length):
                self.assertEqual(sw.compare(**{**RUN, 'length_ft': length})['verdict'], wanted)


class PresetTests(Case):
    def test_verdicts(self):
        self.assertEqual(set(sw.PRESETS), set(VERDICTS))
        for name, verdict in VERDICTS.items():
            with self.subTest(name=name):
                self.assertEqual(sw.analyze(name)['verdict'], verdict)

    def test_the_overcurrent_is_only_that(self):
        found = {item['check']: item['verdict'] for item in sw.analyze('overcurrent-ampacity-fail')['findings']}
        self.assertEqual(found, {'loss': 'PASS', 'damping': 'PASS', 'ripple': 'PASS', 'current': 'FAIL'})

    def test_values_replace(self):
        report = sw.analyze('rafter-run-50ft-12awg-copper', length_m=1, amp_output_ohm=0.01, awg=None)
        self.assertNotIn('length_ft', report['inputs'])
        self.assertNotIn('amp_damping_factor', report['inputs'])
        self.assertEqual(report['inputs']['awg'], 12)

    def test_list_is_a_copy(self):
        sw.list_presets()['short-bench-14awg-copper']['runs'][0]['awg'] = 22
        self.assertEqual(sw.analyze('short-bench-14awg-copper')['inputs']['awg'], 14)


class InputTests(Case):
    def test_accepts(self):
        self.assertEqual(sw.parse_request(json.dumps(BASE).encode()), BASE)
        self.assertEqual(sw.parse_request(b'{"label": "[[[[[[[[[[\\"{{{{"}'), {'label': '[[[[[[[[[["{{{{'})

    def test_refuses(self):
        cases = {'empty': b'', 'text': b'x', 'utf8': b'"\xff"', 'nan': b'{"awg": NaN}', 'inf': b'{"awg": -Infinity}',
                 'twice': b'{"awg": 12, "awg": 14}', 'twice_inside': b'{"runs": [{"awg": 12, "awg": 12}]}',
                 'digits': b'{"awg": ' + b'9' * 5000 + b'}', 'large': b' ' * 65537, 'unfinished': b'{"awg": 12',
                 'nine': b'[' * 9 + b']' * 9, 'deep': b'[' * 60000, 'deep_objects': b'{"a":' * 10000, 'more': b'{} {}'}
        for name, data in cases.items():
            with self.subTest(name=name):
                self.refuses('input', sw.parse_request, data)
        sw.parse_request(b'[' * 8 + b']' * 8)
        sw.parse_request(b' ' * 65534 + b'{}')


class CommandLineTests(Case):
    def run_main(self, *args, stdin=b''):
        out, err = io.StringIO(), io.StringIO()
        with (contextlib.redirect_stdout(out), contextlib.redirect_stderr(err),
              mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(stdin)))):
            try:
                status = sw.main([str(item) for item in args])
            except SystemExit as stopped:
                status = stopped.code
        return status, out.getvalue(), err.getvalue()

    def bad(self, *args, stdin=b''):
        status, out, err = self.run_main(*args, stdin=stdin)
        self.assertEqual((status, out), (2, ''), args)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        return err

    def test_presets_everywhere(self):
        for command, name, as_json in itertools.product(('analyze', 'recommend', 'compare'), VERDICTS, (False, True)):
            with self.subTest(command=command, name=name, json=as_json):
                wanted = getattr(sw, command)(name)
                status, out, err = self.run_main(command, '--preset', name, *(['--json'] if as_json else []))
                self.assertEqual((status, err), (0 if wanted['ok'] else 1, ''))
                self.assertEqual((status, out, err), self.run_main(command, '--preset', name,
                                                                   *(['--json'] if as_json else [])))
                if as_json:
                    self.assertEqual(json.loads(out), wanted)
                else:
                    self.assertIn(wanted['verdict'], out)
                    self.assertIn('muddies the bass', out)

    def test_all(self):
        for command in ('analyze', 'recommend', 'compare'):
            with self.subTest(command=command):
                status, out, _ = self.run_main(command, '--all', '--json')
                report = json.loads(out)
                self.assertEqual(status, 1)
                self.assertEqual({item['preset'] for item in report['reports']}, set(VERDICTS))
                self.assertIn('Summary: FAIL', self.run_main(command, '--all')[1])

    def test_presets_command(self):
        status, out, _ = self.run_main('presets', '--json')
        self.assertEqual(status, 0)
        self.assertEqual({item['name']: item['verdict'] for item in json.loads(out)['presets']}, VERDICTS)
        self.assertEqual(self.run_main('presets', '--all'), self.run_main('presets'))
        self.assertEqual(len(self.run_main('presets', '--preset', 'hot-attic-55c-derating')[1].splitlines()), 1)
        self.assertIn('error: preset:', self.bad('presets', '--preset', 'x'))

    def test_thresholds_command(self):
        status, out, _ = self.run_main('thresholds', '--json')
        self.assertEqual((status, json.loads(out)), (0, sw.thresholds()))
        self.assertIn('Damping factor   WARN below 20, FAIL below 10', self.run_main('thresholds')[1])

    def test_every_option(self):
        values = {'length_m': 5, 'awg': 14, 'material': 'CCA', 'target': 'reference', 'label': 'left', 'nominal_ohm': 6,
                  'z_min_ohm': 5, 'z_max_ohm': 20, 'amp_output_ohm': 0.02, 'connector_ohm': 0.03, 'ambient_c': -10,
                  'power_w': 40, 'eq_gain_db': -3, 'limiter_dbfs': -6, 'sweep_dbfs': -12, 'identify_dbfs': -20,
                  'tweeter_hpf_hz': 800, 'sub_delay_ms': 20, 'playback_minutes': 240}
        args = [text for name, value in values.items() for text in ('--' + name.replace('_', '-'), value)]
        status, out, err = self.run_main('analyze', *args, '--json')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(json.loads(out), sw.analyze(**values))
        for name in set(sw.FIELDS) - set(values):
            self.assertIn(name, {'length_ft', 'amp_damping_factor'})

    def test_refused_values(self):
        for name in sw.NUMBERS:
            for bad in ('nan', 'inf', '1e9', '1e999'):
                with self.subTest(name=name, bad=bad):
                    args = ['analyze', '--awg', '12', '--nominal-ohm', '8']
                    args += [] if name in ('length_ft', 'length_m') else ['--length-ft', '20']
                    self.assertIn(f'error: {name}:', self.bad(*args, '--' + name.replace('_', '-'), bad))
        self.assertIn('length_ft', self.bad('analyze', '--awg', '12', '--nominal-ohm', '8', '--length-ft', '-5'))
        self.assertIn('length_ft', self.bad('analyze', '--awg', '12', '--nominal-ohm', '8', '--length-ft', '0'))

    def test_wrong_arguments(self):
        for args in ((), ('x',), ('analyze', '--x'), ('analyze', *ARGS, '--awg', '12.5'), ('analyze', *ARGS, '--awg', '13'),
                     ('analyze', '--all', '--preset', 'x'), ('analyze', '--input', '-', '--all'), ('analyze',),
                     ('analyze', '--preset', 'x'), ('thresholds', '--all'), ('analyze', *ARGS, '--material', 'tin')):
            with self.subTest(args=args):
                self.bad(*args)

    def test_json_error(self):
        status, out, err = self.run_main('analyze', *ARGS, '--awg', '13', '--json')
        self.assertEqual((status, json.loads(out)['code']), (2, 'invalid_argument'))
        self.assertTrue(err.startswith('error: awg:'))

    def test_input(self):
        data = json.dumps(BASE).encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'run.json')
            path.write_bytes(data)
            for args, stdin in ((('--input', path), b''), (('--input', '-'), data)):
                status, out, _ = self.run_main('analyze', *args, '--json', stdin=stdin)
                self.assertEqual((status, json.loads(out)), (0, sw.analyze(**BASE)))
            err = self.bad('analyze', '--input', Path(folder, 'missing.json'))
            self.assertNotIn(folder, err)
            self.assertIn('error: input:', self.bad('analyze', '--input', folder))
        out = self.run_main('analyze', '--input', '-', '--length-m', '9', '--json', stdin=data)[1]
        self.assertEqual(json.loads(out)['inputs']['length_m'], 9)
        out = self.run_main('analyze', '--input', '-', '--json', stdin=b'{"preset": "hot-attic-55c-derating"}')[1]
        self.assertEqual(json.loads(out), sw.analyze('hot-attic-55c-derating'))
        several = json.dumps({**RUN, 'runs': [{'awg': 10}, {'awg': 22, 'length_ft': 200}]}).encode()
        self.assertEqual(self.run_main('analyze', '--input', '-', stdin=several)[0], 1)

    def test_adversarial_input(self):
        cases = {'deep': b'[' * 60000, 'deep_field': b'{"awg": ' + b'[' * 50 + b']' * 50 + b'}', 'list': b'[]',
                 'null': b'null', 'number': b'1', 'large': b'"' + b'x' * 70000 + b'"', 'twice': b'{"awg":12,"awg":12}',
                 'surrogate': b'{"\\ud800": 1}', 'newline_key': b'{"a\\nb": 1}', 'empty': b'', 'utf8': b'\xff',
                 'nul_preset': b'{"preset": "\\u0000"}'}
        for field, value in itertools.product(('length_ft', 'nominal_ohm', 'z_min_ohm', 'awg', 'power_w'),
                                              ('true', '"8"', 'NaN', 'Infinity', '1e999', '[]', '{}', '-1', '0')):
            cases[f'{field}={value}'] = json.dumps({**BASE, field: 'VALUE'}).replace('"VALUE"', value).encode()
        for name, data in cases.items():
            with self.subTest(name=name):
                self.bad('analyze', '--input', '-', stdin=data)

    def test_safety_flags(self):
        for name, (accepted, refused) in SAFETY.items():
            option = '--' + name.replace('_', '-')
            for value in accepted:
                with self.subTest(name=name, value=value):
                    self.assertEqual(self.run_main('analyze', *ARGS, f'{option}={value}')[0], 0)
            for value in refused:
                with self.subTest(name=name, value=value):
                    self.assertIn(name, self.bad('analyze', *ARGS, f'{option}={value}'))

    def test_no_escape_sequences_on_the_terminal(self):
        for text in ('\x1b[31mx', '\x07', '\udcff'):
            with self.subTest(text=ascii(text)):
                self.assertTrue(self.bad('analyze', *ARGS, text).rstrip('\n').isprintable())

    def test_ampacity_is_described_honestly(self):
        text = self.run_main('thresholds')[1]
        self.assertIn('Copper 14, 12 and 10 AWG equal the overcurrent limits of NEC 240.4(D); all others are not a code '
                      'rating.', text)
        self.assertIn(sw.thresholds()['current_a']['basis'], text)

    def test_help(self):
        for args in (('--help',), ('analyze', '--help'), ('thresholds', '--help')):
            status, out, err = self.run_main(*args)
            self.assertEqual((status, err), (0, ''))
            self.assertIn('usage:', out)


class ProcessTests(Case):
    """The module as a command of its own, also with a reader that is gone."""

    COMMAND = (sys.executable, '-B', '-m', 'garage_audio.speaker_wire_damping_engine')
    CASES = {'pass': (('analyze', '--preset', 'short-bench-14awg-copper'), 0),
             'warn': (('analyze', '--preset', 'rafter-run-50ft-16awg-cca-warn', '--json'), 0),
             'fail': (('analyze', '--preset', 'driveway-90ft-4ohm-18awg-fail'), 1),
             'all': (('compare', '--all', '--json'), 1), 'recommend': (('recommend', '--all'), 1),
             'invalid': (('analyze', *ARGS, '--awg', '13', '--json'), 2),
             'presets': (('presets',), 0), 'thresholds': (('thresholds', '--json'), 0), 'help': (('--help',), 0),
             'sub_help': (('analyze', '--help'), 0)}

    def test_closed_reader(self):
        for name, (args, wanted) in self.CASES.items():
            with self.subTest(name=name):
                reader, writer = os.pipe()
                os.close(reader)
                try:
                    done = subprocess.run([*self.COMMAND, *args], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=writer,
                                          stderr=subprocess.PIPE, timeout=60)
                finally:
                    os.close(writer)
                self.assertEqual(done.returncode, wanted)
                if name == 'invalid':               # the reason still belongs on stderr, and nothing else
                    self.assertRegex(done.stderr, rb'\Aerror: awg: [^\n]+\n\Z')
                else:
                    self.assertEqual(done.stderr, b'')

    def test_reader_stops_after_one_line(self):
        for name in ('fail', 'all', 'recommend', 'warn'):
            args, wanted = self.CASES[name]
            with self.subTest(name=name):
                with subprocess.Popen([*self.COMMAND, *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                    process.stdout.readline()
                    process.stdout.close()
                    self.assertEqual(process.stderr.read(), b'')
                    self.assertEqual(process.wait(60), wanted)

    def test_closed_reader_of_both(self):
        for args, wanted in ((('analyze', '--awg', '13'), 2), (('analyze', '--x'), 2), self.CASES['invalid']):
            with self.subTest(args=args):
                reader, writer = os.pipe()
                os.close(reader)
                try:
                    done = subprocess.run([*self.COMMAND, *args], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=writer,
                                          stderr=writer, timeout=60)
                finally:
                    os.close(writer)
                self.assertEqual(done.returncode, wanted)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_full_disk(self):
        for name in ('pass', 'fail', 'invalid', 'help'):
            with self.subTest(name=name), open('/dev/full', 'wb') as full:
                done = subprocess.run([*self.COMMAND, *self.CASES[name][0]], cwd=ROOT, stdin=subprocess.DEVNULL,
                                      stdout=full, stderr=subprocess.PIPE, timeout=60)
                self.assertEqual(done.returncode, 2)
                self.assertRegex(done.stderr, rb'\Aerror: output: [^\n]+\n\Z')

    def test_same_bytes_with_any_hash_seed(self):
        for args in (('compare', '--all', '--json'), ('thresholds',)):
            with self.subTest(args=args):
                outputs = {subprocess.run([sys.executable, '-B', '-c', 'import sys; from garage_audio import '
                                           'speaker_wire_damping_engine as sw; sys.exit(sw.main(sys.argv[1:]))', *args],
                                          cwd=ROOT, env={'PYTHONHASHSEED': seed}, capture_output=True,
                                          timeout=60).stdout for seed in ('0', '1', '2')}
                self.assertEqual(len(outputs), 1)
                self.assertTrue(outputs.pop())

    def test_deep_input_has_no_traceback(self):
        done = subprocess.run([*self.COMMAND, 'analyze', '--input', '-'], cwd=ROOT, input=b'[' * 60000,
                              capture_output=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (2, b''))
        self.assertRegex(done.stderr, rb'\Aerror: input: [^\n]+\n\Z')


class GuideTests(Case):
    """The guide says what the engine does. Every ``console`` block is a command and all that it prints."""

    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.exists() else ''
    PREFIX = 'python3 -m garage_audio.speaker_wire_damping_engine '
    EXAMPLE = re.compile(r'^```console\n\$ ([^\n]+)\n(.*?)^```\n\nExit status: `(\d)`$', re.M | re.S)

    def rows(self, header):
        """The cells of the table that starts with this header."""
        lines = self.TEXT.split(header + '\n', 1)[1].split('\n')[1:]
        return [[cell.strip() for cell in line.strip('|').split('|')]
                for line in itertools.takewhile(lambda line: line.startswith('|'), lines)]

    def test_outputs_are_verbatim(self):
        examples = self.EXAMPLE.findall(self.TEXT)
        self.assertGreaterEqual(len(examples), 12)
        self.assertEqual(len(examples), self.TEXT.count('```console'))
        self.assertEqual({status for _, _, status in examples}, {'0', '1', '2'})
        for command, output, status in examples:
            with self.subTest(command=command):
                self.assertTrue(command.startswith(self.PREFIX))
                done = subprocess.run([sys.executable, '-B', *shlex.split(command)[1:]], cwd=ROOT, timeout=60,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                self.assertEqual(done.stdout.decode(), output)
                self.assertEqual(done.returncode, int(status))

    def test_other_commands_work(self):
        commands = [line for block in re.findall(r'^```sh\n(.*?)^```$', self.TEXT, re.M | re.S)
                    for line in block.splitlines()]
        self.assertGreaterEqual(len(commands), 6)
        for command in commands:
            with self.subTest(command=command):
                if command.startswith(self.PREFIX):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(sw.main(shlex.split(command)[3:]), 0)
                else:
                    self.assertEqual(command, 'python3 scripts/run-synthetic-tests speaker_wire_damping_engine.py')

    def test_json_example(self):
        block, = re.findall(r'^```json\n(.*?)^```$', self.TEXT, re.M | re.S)
        self.assertEqual(sw.analyze(**sw.parse_request(block.encode()))['verdict'], 'PASS')

    def test_tables(self):
        self.assertEqual({row[0].strip('`'): row[2] for row in self.rows('| Preset | Scenario | Verdict |')}, VERDICTS)
        header = '| AWG | Copper ohm/1000 ft | Copper ohm/m | CCA ohm/1000 ft | CCA ohm/m | Copper A | CCA A |'
        self.assertEqual(self.rows(header), [
            [str(awg), f'{COPPER[awg]:.4f}', f'{COPPER[awg] / 304.8:.6f}', f'{COPPER[awg] / 0.63:.4f}',
             f'{COPPER[awg] / 0.63 / 304.8:.6f}', f'{sw.ampacity(awg):g}', f"{sw.ampacity(awg, 'cca'):g}"]
            for awg in COPPER])
        bounds = {row[1].strip('`'): row[2] for row in self.rows('| Setting | Field | Allowed |')}
        self.assertEqual(set(bounds), set(sw.SAFETY_LIMITS))
        for name, (low, high, _) in sw.SAFETY_LIMITS.items():
            stated = [float(number) for number in re.findall(r'-?\d+(?:\.\d+)?', bounds[name])]
            with self.subTest(name=name):
                self.assertLessEqual(set(stated), {low, high})
                self.assertTrue(stated)

    def test_links(self):
        web = set(re.findall(r'https?://[^\s)]+', self.TEXT))
        self.assertEqual(web, {'https://github.com/blankenshipz/garage-audio/issues',
                               'https://github.com/blankenshipz/garage-audio/pulls'})

    def test_name_is_unique_in_any_case(self):
        names = [path.name.casefold() for path in PAGE.parent.iterdir()]
        self.assertEqual(names.count(PAGE.name.casefold()), 1)


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_no_host_values(self):
        for text in (self.TEXT, json.dumps(sw.list_presets()), json.dumps(sw.thresholds())):
            self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\.local\b|\bhw:|://', text))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("    'speaker_wire_damping_engine.py',\n"), 1)


if __name__ == '__main__':
    unittest.main()
