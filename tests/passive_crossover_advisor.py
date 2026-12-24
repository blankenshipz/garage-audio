"""The passive crossover advisor: filter physics, standard values, ratings, refusals, validation, audit and its page.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/passive_crossover_advisor.py.
"""
import ast
import cmath
import contextlib
import copy
import io
import json
import math
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import passive_crossover_advisor as pc

PAGE = ROOT / 'docs/passive-crossover-advisor.md'
MODULE = ROOT / 'garage_audio/passive_crossover_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400, -10 ** 400)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {1: 2})

# Typed in here on their own.
IMPEDANCES = ('tweeter_impedance_ohm', 'tweeter_re_ohm', 'tweeter_z_at_crossover_ohm')
CAP_FIELDS = (*IMPEDANCES, 'dsp_crossover_hz', 'cap_corner_ratio', 'target_corner_hz', 'amp_rated_w', 'cap_type',
              'cap_voltage_rating_v', 'e_series')
NETWORK_FIELDS = ('crossover_hz', 'topology', 'woofer_impedance_ohm', 'tweeter_impedance_ohm', 'tweeter_attenuation_db',
                  'attenuation_db', 'woofer_re_ohm', 'woofer_le_mh', 'amp_rated_w', 'inductor_dcr_ohm')
TOPOLOGIES = ('bw1_6db', 'bw2_12db', 'lr2_12db')
CAP_TYPES = ('polypropylene_film', 'polyester_film', 'non_polarized_electrolytic', 'polarized_electrolytic')
E12 = (10, 12, 15, 18, 22, 27, 33, 39, 47, 56, 68, 82)
E24 = (10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51, 56, 62, 68, 75, 82, 91)
VOLTAGES = (50, 63, 100, 160, 250, 400, 630, 1000)
WATTS = (5, 10, 20, 25, 50, 100, 200, 300)
CAP_FLAGS = ('below_tweeter_floor', 'polarized_cap_forbidden', 'insufficient_voltage_rating', 'passband_droop_high',
             'corner_too_low', 'no_standard_rating')
NETWORK_FLAGS = ('below_tweeter_floor', 'boost_forbidden', 'inductor_loss_high', 'no_standard_rating')
CAP_FIGURES = ('target_corner_hz', 'c_exact_uf', 'standard_cap_uf', 'actual_corner_hz', 'attenuation_db_at_crossover',
               'phase_shift_deg_at_crossover', 'v_peak_v', 'min_cap_voltage_v', 'recommended_cap_voltage_v')
NETWORK_FIGURES = ('woofer_low_pass', 'tweeter_high_pass', 'l_pad', 'zobel', 'v_peak_v', 'min_cap_voltage_v',
                   'recommended_cap_voltage_v', 'inductor_insertion_loss_db')
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
STATUS = {'ok': 'pass', 'warn': 'warn', 'action_required': 'fail'}
RANK = ('pass', 'warn', 'fail')

CAP = {'tweeter_impedance_ohm': 8, 'dsp_crossover_hz': 2500, 'amp_rated_w': 100, 'cap_type': 'polypropylene_film'}
NET = {'crossover_hz': 2500, 'topology': 'lr2_12db', 'woofer_impedance_ohm': 8, 'tweeter_impedance_ohm': 6}
FULL = {**NET, 'tweeter_attenuation_db': -3, 'woofer_re_ohm': 6, 'woofer_le_mh': 0.5, 'amp_rated_w': 50,
        'inductor_dcr_ohm': 0.3}


def cap(**changes):
    return pc.size_tweeter_protection_cap({**CAP, **changes})


def net(**changes):
    return pc.design_passive_network({**NET, **changes})


def full(**changes):
    return pc.design_passive_network({**FULL, **changes})


def without(payload, *names):
    return {key: item for key, item in payload.items() if key not in names}


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def decibels(value):
    return 20 * math.log10(abs(value))


def parallel(*impedances):
    return 1 / sum(1 / item for item in impedances)


def floats(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from floats(item)
    elif isinstance(value, float):
        yield value


PAYLOADS = (
    ('tweeter_protection_cap', CAP),                                                            # suitable
    ('tweeter_protection_cap', {**CAP, 'cap_voltage_rating_v': 63}),                            # 1: too low a rating
    ('tweeter_protection_cap', {'tweeter_re_ohm': 5.6, 'dsp_crossover_hz': 3000}),
    ('tweeter_protection_cap', {**CAP, 'cap_corner_ratio': 0.9, 'e_series': 12}),               # droop
    ('tweeter_protection_cap', {**CAP, 'target_corner_hz': 300, 'amp_rated_w': 9000}),          # low corner
    ('tweeter_protection_cap', {**CAP, 'dsp_crossover_hz': 500}),                               # 5: refused
    ('tweeter_protection_cap', {**CAP, 'cap_type': 'polarized_electrolytic'}),                  # 6: refused
    ('passive_network', FULL),                                                                  # 7: suitable
    ('passive_network', {**NET, 'topology': 'bw1_6db'}),
    ('passive_network', {**FULL, 'topology': 'bw2_12db', 'amp_rated_w': 9000, 'inductor_dcr_ohm': 2}),  # 9: warnings
    ('passive_network', {**NET, 'crossover_hz': 700}),                                          # 10: refused
    ('passive_network', {**FULL, 'tweeter_attenuation_db': 3}),                                 # 11: refused
)
REFUSED = (5, 6, 10, 11)


def make(kind, payload):
    return (pc.size_tweeter_protection_cap if kind == 'tweeter_protection_cap' else pc.design_passive_network)(payload)


def plan(index):
    kind, payload = PAYLOADS[index]
    return {'inputs': copy.deepcopy(payload), 'result': make(kind, payload)}


class ReportTests(unittest.TestCase):
    def reports(self):
        for index, (kind, payload) in enumerate(PAYLOADS):
            yield kind, make(kind, payload)
            yield 'audit', pc.audit_passive_network(plan(index))
        yield 'audit', pc.audit_passive_network(None)

    def test_every_report_is_read_only_plain_json(self):
        for kind, report in self.reports():
            with self.subTest(kind=kind):
                self.assertEqual((report['kind'], report['schema_version']), (kind, 1))
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)
                self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_no_figure_is_a_negative_zero(self):
        zeros = [net(attenuation_db=0), net(attenuation_db=0.0), net(attenuation_db=-0.0), net(inductor_dcr_ohm=0),
                 net(tweeter_attenuation_db=-0.0), net(tweeter_attenuation_db=0.0, attenuation_db=0.0),
                 net(inductor_dcr_ohm=-0.0), net(inductor_dcr_ohm=1e-12), net(attenuation_db=1e-12),
                 net(crossover_hz=-0.0), cap(dsp_crossover_hz=-0.0), cap(cap_corner_ratio=0.001),
                 cap(target_corner_hz=1, dsp_crossover_hz=20000)]
        for report in (*(report for _, report in self.reports()), *zeros):
            for number in floats(report):
                self.assertFalse(number == 0 and math.copysign(1, number) < 0)
            self.assertIsNone(re.search(r'[:\[] ?-0(\.0+)?[,}\]]', json.dumps(report)))

    def test_every_report_is_consistent(self):
        for kind, report in self.reports():
            with self.subTest(kind=kind, status=report['status']):
                self.assertIs(report['ok'], report['status'] != 'fail')
                self.assertEqual(report['status'], 'fail' if report['violations'] else
                                 'warn' if report['warnings'] else 'pass')
                if kind != 'audit':
                    self.assertEqual(report['status'], STATUS[report['severity']])
                    self.assertEqual(report['verdict'], VERDICTS[report['severity']])
                    statuses = [item['status'] for item in report['checks'] if item['status'] != 'skipped']
                    self.assertEqual(max(statuses, key=RANK.index), report['status'])
                    self.assertTrue(set(report['flags'])
                                    <= set(CAP_FLAGS if kind == 'tweeter_protection_cap' else NETWORK_FLAGS))
                    self.assertEqual(len(report['recommendations']), len(set(report['recommendations'])))
                    self.assertTrue(report['recommendations'])

    def test_the_payload_stays_as_it_was_and_the_result_is_repeatable(self):
        for kind, payload in PAYLOADS:
            before = copy.deepcopy(payload)
            report = make(kind, payload)
            self.assertEqual(payload, before)
            again = make(kind, dict(reversed(list(payload.items()))))
            self.assertEqual(json.dumps(again), json.dumps(report))
            self.assertEqual(make(kind, report['inputs']), report)      # the normalised inputs give the same

    def test_the_payloads_raise_every_flag(self):
        flags = {flag for kind, payload in PAYLOADS for flag in make(kind, payload)['flags']}
        self.assertEqual(flags, {*CAP_FLAGS, *NETWORK_FLAGS})

    def test_the_module_imports_only_json_and_math(self):
        tree = ast.parse(MODULE.read_text(encoding='utf-8'))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add('.' * node.level + (node.module or ''))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotIn(node.func.id, ('open', 'exec', 'eval', 'compile', '__import__', 'print', 'input'))
        self.assertEqual(names, {'json', 'math'})
        self.assertTrue(names <= set(sys.stdlib_module_names))


class ProtectionCapTests(unittest.TestCase):
    def test_a_textbook_case(self):
        report = cap()
        self.assertEqual((report['ok'], report['verdict'], report['flags']), (True, 'suitable', []))
        self.assertAlmostEqual(report['c_exact_uf'], 15.915494, places=6)      # 1e6 / (2 pi * 8 * 1250)
        self.assertEqual((report['target_corner_hz'], report['standard_cap_uf']), (1250, 16))
        self.assertEqual((report['v_peak_v'], report['min_cap_voltage_v'], report['recommended_cap_voltage_v']),
                         (40, 80, 100))

    def test_against_the_impedance_of_the_circuit(self):
        for impedance in (3.2, 4, 6, 8, 16):
            for crossover in (800, 1800, 2500, 6000, 20000):
                for ratio in (0.2, 0.5, 0.8):
                    with self.subTest(impedance=impedance, crossover=crossover, ratio=ratio):
                        report = cap(tweeter_impedance_ohm=impedance, dsp_crossover_hz=crossover, cap_corner_ratio=ratio)
                        corner = ratio * crossover
                        self.assertAlmostEqual(report['target_corner_hz'], corner, places=5)
                        # At the corner the reactance equals the resistance.
                        reactance = 1 / (2 * math.pi * corner * report['c_exact_uf'] * 1e-6)
                        self.assertAlmostEqual(reactance / impedance, 1, places=5)
                        farad = report['standard_cap_uf'] * 1e-6
                        actual = 1 / (2 * math.pi * impedance * farad)
                        self.assertAlmostEqual(report['actual_corner_hz'], actual, places=5)
                        gain = impedance / (impedance + 1 / (2j * math.pi * crossover * farad))
                        self.assertAlmostEqual(report['attenuation_db_at_crossover'], decibels(gain), places=5)
                        self.assertAlmostEqual(report['phase_shift_deg_at_crossover'], math.degrees(cmath.phase(gain)),
                                               places=5)

    def test_the_target_corner_and_the_ratio_agree(self):
        by_ratio, by_corner = cap(cap_corner_ratio=0.4), cap(target_corner_hz=1000)
        for field in CAP_FIGURES:
            self.assertEqual(by_ratio[field], by_corner[field])
        self.assertEqual(cap(cap_corner_ratio=0.5)['c_exact_uf'], cap()['c_exact_uf'])
        self.assertIsNone(by_corner['inputs']['cap_corner_ratio'])

    def test_the_impedance_fields_are_aliases(self):
        base = without(CAP, 'tweeter_impedance_ohm')
        for name in IMPEDANCES:
            self.assertEqual(pc.size_tweeter_protection_cap({**base, name: 8}), cap())
        self.assertEqual(cap(tweeter_re_ohm=8.0, tweeter_z_at_crossover_ohm=8), cap())

    def test_the_tweeter_floor(self):
        for crossover in (0, 1, 80, 500, 799, 799.999):
            for extra in ({}, {'target_corner_hz': 5000}):
                with self.subTest(crossover=crossover, extra=extra):
                    report = cap(dsp_crossover_hz=crossover, **extra)
                    self.assertEqual((report['ok'], report['verdict'], report['flags']),
                                     (False, 'do_not_use_as_is', ['below_tweeter_floor']))
                    self.assertEqual(check(report, 'tweeter_floor')['status'], 'fail')
                    for field in CAP_FIGURES:
                        self.assertIsNone(report[field])
        for crossover in (800, 800.0, 800.001):
            report = cap(dsp_crossover_hz=crossover)
            self.assertEqual((report['ok'], report['flags']), (True, []))
            self.assertIsNotNone(report['standard_cap_uf'])

    def test_a_polarized_capacitor_is_refused(self):
        for changes in ({}, {'amp_rated_w': None}, {'cap_voltage_rating_v': 1000}, {'dsp_crossover_hz': 20000}):
            report = cap(cap_type='polarized_electrolytic', **changes)
            self.assertEqual((report['ok'], report['flags']), (False, ['polarized_cap_forbidden']))
            for field in CAP_FIGURES:
                self.assertIsNone(report[field])
        both = cap(cap_type='polarized_electrolytic', dsp_crossover_hz=500)
        self.assertEqual(both['flags'], ['below_tweeter_floor', 'polarized_cap_forbidden'])
        for kind in CAP_TYPES[:3]:
            self.assertEqual((cap(cap_type=kind)['ok'], cap(cap_type=kind)['flags']), (True, []))
        self.assertTrue(any('tolerance' in text for text in cap(cap_type=CAP_TYPES[2])['recommendations']))

    def test_an_unknown_type_did_not_pass_and_still_warns_of_polarized_ones(self):
        report = cap(cap_type=None)
        self.assertEqual(check(report, 'cap_type')['status'], 'skipped')
        self.assertTrue(any('never a polarized' in text for text in report['recommendations']))

    def test_the_voltage_has_twice_the_peak_as_margin(self):
        for power in (1, 25, 50, 75, 100, 250, 1000):
            for impedance in (4, 6, 8):
                with self.subTest(power=power, impedance=impedance):
                    report = cap(amp_rated_w=power, tweeter_impedance_ohm=impedance)
                    rms = math.sqrt(power * impedance)
                    self.assertAlmostEqual(report['v_peak_v'], rms * math.sqrt(2), places=5)
                    self.assertAlmostEqual(report['min_cap_voltage_v'], 2 * rms * math.sqrt(2), places=5)
                    self.assertEqual(report['recommended_cap_voltage_v'],
                                     min(item for item in VOLTAGES if item >= 2 * rms * math.sqrt(2)))

    def test_a_stated_voltage_rating(self):
        for rating, enough in ((63, False), (79.99, False), (80, True), (100, True)):
            report = cap(cap_voltage_rating_v=rating)
            self.assertIs(report['ok'], enough)
            self.assertEqual(report['flags'], [] if enough else ['insufficient_voltage_rating'])
            self.assertEqual(report['recommended_cap_voltage_v'], 100)
        unknown = cap(cap_voltage_rating_v=63, amp_rated_w=None)
        self.assertEqual((unknown['verdict'], check(unknown, 'cap_voltage')['status']), ('improve', 'warn'))
        skipped = cap(amp_rated_w=None)
        self.assertEqual(check(skipped, 'cap_voltage')['status'], 'skipped')
        self.assertEqual([skipped[name] for name in CAP_FIGURES[-3:]], [None] * 3)

    def test_no_standard_voltage(self):
        self.assertEqual(cap(amp_rated_w=10000)['recommended_cap_voltage_v'], 1000)    # exactly 800 V needed
        report = cap(amp_rated_w=10000, tweeter_impedance_ohm=16)                       # 1131 V
        self.assertEqual((report['ok'], report['flags'], report['recommended_cap_voltage_v']),
                         (True, ['no_standard_rating'], None))
        self.assertEqual(cap(amp_rated_w=10000, tweeter_impedance_ohm=16, cap_voltage_rating_v=1200)['flags'], [])
        self.assertEqual(cap(amp_rated_w=10000, tweeter_impedance_ohm=16, cap_voltage_rating_v=1000)['flags'],
                         ['insufficient_voltage_rating'])

    def test_droop_and_low_corner_agree_with_the_figures(self):
        seen = set()
        for step in range(5, 100):
            report = cap(cap_corner_ratio=step / 100)
            self.assertIs('passband_droop_high' in report['flags'], report['attenuation_db_at_crossover'] < -1)
            self.assertIs('corner_too_low' in report['flags'], report['actual_corner_hz'] < 2500 / 4)
            self.assertIs(report['ok'], True)
            self.assertEqual(report['verdict'], 'improve' if report['flags'] else 'suitable')
            seen |= set(report['flags'])
        self.assertEqual(seen, {'passband_droop_high', 'corner_too_low'})


class StandardValueTests(unittest.TestCase):
    def standard(self, exact, series=24):
        """The capacitor chosen for one that should have ``exact`` uF."""
        report = pc.size_tweeter_protection_cap({'tweeter_impedance_ohm': 8, 'dsp_crossover_hz': 20000,
                                                 'target_corner_hz': 1e6 / (2 * math.pi * 8 * exact), 'e_series': series})
        self.assertAlmostEqual(report['c_exact_uf'], exact, places=5)
        return report['standard_cap_uf']

    def test_standard_values_stay(self):
        for series, steps in ((12, E12), (24, E24)):
            for decade in (0.1, 1, 10):
                for step in steps:
                    with self.subTest(series=series, step=step, decade=decade):
                        self.assertAlmostEqual(self.standard(step * decade, series), step * decade, places=6)

    def test_the_border_between_neighbours_is_their_geometric_mean(self):
        for series, steps in ((12, E12), (24, E24)):
            for decade in (0.1, 1, 10):
                for low, high in zip(steps, (*steps[1:], 100)):
                    middle = math.sqrt(low * high) * decade
                    with self.subTest(series=series, low=low, decade=decade):
                        self.assertAlmostEqual(self.standard(middle * 0.9999, series), low * decade, places=6)
                        self.assertAlmostEqual(self.standard(middle * 1.0001, series), high * decade, places=6)

    def test_around_the_decades(self):
        for exact, series, standard in ((9.5, 24, 9.1), (9.6, 24, 10), (9.999, 24, 10), (10.001, 24, 10), (10.4, 24, 10),
                                        (10.6, 24, 11), (95.3, 24, 91), (95.5, 24, 100), (9.0, 12, 8.2), (9.1, 12, 10),
                                        (90.5, 12, 82), (90.6, 12, 100), (14.0, 24, 15), (14.0, 12, 15), (13.3, 12, 12)):
            with self.subTest(exact=exact, series=series):
                self.assertEqual(self.standard(exact, series), standard)

    def test_the_smaller_one_of_an_exact_tie(self):
        # No two neighbours of E12 or E24 have a tie that a float can hit, so this one is made up: 20 / 10 = 40 / 20.
        with mock.patch.dict(pc.E_SERIES, {24: (10, 40)}):
            for scale in (0.01, 1, 100):
                self.assertEqual(pc._nearest(20 * scale), 10 * scale)

    def test_every_standard_field_of_a_network(self):
        def nearest(value):
            decade = 10 ** (math.floor(math.log10(value)) - 1)
            return min((step * decade for step in (*E24, 100)), key=lambda item: max(item / value, value / item))
        for topology in TOPOLOGIES:
            for crossover in (800, 1777, 3100, 9000):
                report = full(topology=topology, crossover_hz=crossover, attenuation_db=4.4, tweeter_attenuation_db=None)
                pairs = [(leg['inductor_mh'], leg['inductor_standard_mh']) for leg in
                         (report['woofer_low_pass'], report['tweeter_high_pass'])]
                pairs += [(leg['capacitor_uf'], leg['capacitor_standard_uf']) for leg in
                          (report['woofer_low_pass'], report['tweeter_high_pass'])]
                pairs += [(report[part][f'{name}_ohm'], report[part][f'{name}_standard_ohm']) for part, name in
                          (('l_pad', 'r_series'), ('l_pad', 'r_parallel'), ('zobel', 'r_z'))]
                pairs.append((report['zobel']['c_z_uf'], report['zobel']['c_z_standard_uf']))
                for exact, standard in pairs:
                    with self.subTest(topology=topology, crossover=crossover, exact=exact):
                        if exact is None:
                            self.assertIsNone(standard)
                        else:
                            self.assertAlmostEqual(standard, nearest(exact), places=6)


class FilterTests(unittest.TestCase):
    CORNER_DB = {'bw1_6db': 10 * math.log10(0.5), 'bw2_12db': 10 * math.log10(0.5), 'lr2_12db': 20 * math.log10(0.5)}

    def test_the_closed_forms(self):
        for topology, (l_factor, c_factor) in {'bw1_6db': (1, 1), 'bw2_12db': (2 ** 0.5, 2 ** -0.5),
                                               'lr2_12db': (2, 0.5)}.items():
            for crossover in (800, 2500, 5000):
                for woofer, tweeter in ((8, 8), (4, 6), (3.4, 16)):
                    report = net(topology=topology, crossover_hz=crossover, woofer_impedance_ohm=woofer,
                                 tweeter_impedance_ohm=tweeter)
                    for name, impedance in (('woofer_low_pass', woofer), ('tweeter_high_pass', tweeter)):
                        leg = report[name]
                        with self.subTest(topology=topology, crossover=crossover, leg=name, impedance=impedance):
                            henry = l_factor * impedance / (2 * math.pi * crossover)
                            farad = c_factor / (2 * math.pi * crossover * impedance)
                            if topology == 'bw1_6db' and name == 'tweeter_high_pass':
                                self.assertIsNone(leg['inductor_mh'])
                            else:
                                self.assertAlmostEqual(leg['inductor_mh'], henry * 1e3, places=5)
                            if topology == 'bw1_6db' and name == 'woofer_low_pass':
                                self.assertIsNone(leg['capacitor_uf'])
                            else:
                                self.assertAlmostEqual(leg['capacitor_uf'], farad * 1e6, places=5)

    def gain(self, leg, impedance, frequency, high_pass):
        """The ladder of a series and a shunt part, solved with complex impedances."""
        omega = 2j * math.pi * frequency
        inductor = None if leg['inductor_mh'] is None else omega * leg['inductor_mh'] * 1e-3
        capacitor = None if leg['capacitor_uf'] is None else 1 / (omega * leg['capacitor_uf'] * 1e-6)
        series, shunt = (capacitor, inductor) if high_pass else (inductor, capacitor)
        load = impedance if shunt is None else parallel(shunt, impedance)
        return load / (load + series)

    def test_the_circuit_has_the_named_response(self):
        slope = {'bw1_6db': 20, 'bw2_12db': 40, 'lr2_12db': 40}
        for topology in TOPOLOGIES:
            report = net(topology=topology)
            for name, impedance, high_pass in (('woofer_low_pass', 8, False), ('tweeter_high_pass', 6, True)):
                with self.subTest(topology=topology, leg=name):
                    leg = report[name]
                    self.assertAlmostEqual(decibels(self.gain(leg, impedance, 2500, high_pass)), self.CORNER_DB[topology],
                                           places=3)
                    passed, stopped = (250000, 25) if high_pass else (25, 250000)
                    self.assertAlmostEqual(decibels(self.gain(leg, impedance, passed, high_pass)), 0, places=2)
                    self.assertAlmostEqual(decibels(self.gain(leg, impedance, stopped, high_pass)), -2 * slope[topology],
                                           places=1)

    def test_the_legs_add_up(self):
        for topology, sign in (('bw1_6db', 1), ('lr2_12db', -1)):       # LR2 with the tweeter reversed is flat
            report = net(topology=topology)
            for frequency in (200, 1500, 2500, 4000, 15000):
                total = (self.gain(report['woofer_low_pass'], 8, frequency, False)
                         + sign * self.gain(report['tweeter_high_pass'], 6, frequency, True))
                self.assertAlmostEqual(abs(total), 1, places=5)
        for topology in ('bw2_12db', 'lr2_12db'):
            self.assertTrue(any('reverse the polarity' in text for text in net(topology=topology)['recommendations']))
        self.assertFalse(any('reverse the polarity' in text for text in net(topology='bw1_6db')['recommendations']))

    def test_the_tweeter_floor(self):
        for crossover in (0, 100, 799.99):
            report = full(crossover_hz=crossover)
            self.assertEqual((report['ok'], report['flags']), (False, ['below_tweeter_floor']))
            for field in NETWORK_FIGURES:
                self.assertIsNone(report[field])
        for topology in TOPOLOGIES:
            self.assertEqual((net(topology=topology, crossover_hz=800)['ok']), True)

    def test_the_loss_in_the_inductor(self):
        for woofer in (4, 8):
            for dcr in (0.05, 0.2, 0.4, 1, 8):
                report = net(woofer_impedance_ohm=woofer, inductor_dcr_ohm=dcr)
                loss = decibels(woofer / (woofer + dcr))
                self.assertAlmostEqual(report['inductor_insertion_loss_db'], loss, places=5)
                self.assertEqual(report['flags'], ['inductor_loss_high'] if loss < -0.5 else [])
                self.assertTrue(report['ok'])
        self.assertEqual(net(inductor_dcr_ohm=0)['inductor_insertion_loss_db'], 0)
        self.assertAlmostEqual(net(inductor_dcr_ohm=8)['inductor_insertion_loss_db'], -6.0206, places=4)
        self.assertIsNone(net()['inductor_insertion_loss_db'])
        self.assertEqual(check(net(), 'inductor_loss')['status'], 'skipped')


class PadTests(unittest.TestCase):
    def test_the_pad_as_a_circuit(self):
        for impedance in (4, 6, 8):
            for cut in (0.5, 1, 3, 6, 12, 40):
                with self.subTest(impedance=impedance, cut=cut):
                    power = 60
                    pad = net(tweeter_impedance_ohm=impedance, attenuation_db=cut, amp_rated_w=power)['l_pad']
                    series, shunt = pad['r_series_ohm'], pad['r_parallel_ohm']
                    below = parallel(shunt, impedance)
                    self.assertAlmostEqual(series + below, impedance, places=5)     # the filter sees the same
                    self.assertAlmostEqual(decibels(below / (series + below)), -cut, delta=1e-4)
                    self.assertAlmostEqual(pad['voltage_ratio'], 10 ** (cut / 20), places=5)
                    self.assertEqual(pad['cut_db'], cut)
                    current = math.sqrt(power / impedance)
                    voltage = current * below
                    self.assertAlmostEqual(pad['r_series_dissipation_w'], current ** 2 * series, places=3)
                    self.assertAlmostEqual(pad['r_parallel_dissipation_w'], voltage ** 2 / shunt, places=3)
                    split = pad['r_series_dissipation_w'] + pad['r_parallel_dissipation_w'] + voltage ** 2 / impedance
                    self.assertAlmostEqual(split, power, places=3)

    def test_known_values(self):
        pad = net(tweeter_impedance_ohm=8, attenuation_db=20 * math.log10(2), amp_rated_w=100)['l_pad']
        self.assertAlmostEqual(pad['r_series_ohm'], 4, places=5)
        self.assertAlmostEqual(pad['r_parallel_ohm'], 8, places=5)
        self.assertAlmostEqual(pad['r_series_dissipation_w'], 50, places=5)
        self.assertAlmostEqual(pad['r_parallel_dissipation_w'], 25, places=5)

    def test_both_spellings_of_a_cut_give_the_same(self):
        for cut in (0, 0.5, 3, 40):
            reports = [full(tweeter_attenuation_db=-cut), full(tweeter_attenuation_db=None, attenuation_db=cut),
                       full(tweeter_attenuation_db=-cut, attenuation_db=cut)]
            self.assertEqual(reports[0], reports[1])
            self.assertEqual(reports[0], reports[2])
            self.assertEqual(reports[0]['inputs']['tweeter_attenuation_db'], -cut)

    def test_a_boost_is_refused(self):
        for boost in (1e-9, 0.1, 3, 40):
            for fields in ({'tweeter_attenuation_db': boost}, {'tweeter_attenuation_db': None, 'attenuation_db': -boost},
                           {'tweeter_attenuation_db': boost, 'attenuation_db': -boost}):
                with self.subTest(fields=fields):
                    report = full(**fields)
                    self.assertEqual((report['ok'], report['verdict'], report['flags']),
                                     (False, 'do_not_use_as_is', ['boost_forbidden']))
                    for field in NETWORK_FIGURES:
                        self.assertIsNone(report[field])
        self.assertEqual(full(tweeter_attenuation_db=3, crossover_hz=500)['flags'],
                         ['below_tweeter_floor', 'boost_forbidden'])

    def test_no_cut_needs_no_pad(self):
        for fields in ({}, {'attenuation_db': 0}, {'tweeter_attenuation_db': 0}, {'attenuation_db': 0.009}):
            report = net(**fields)
            self.assertIsNone(report['l_pad'])
            self.assertTrue(report['ok'])
            self.assertEqual(check(report, 'attenuation')['status'], 'pass')
        self.assertIsNotNone(net(attenuation_db=0.01)['l_pad'])


class ZobelAndRatingTests(unittest.TestCase):
    def test_the_zobel_parts(self):
        for resistance, inductance in ((6, 0.5), (3.2, 0.25), (5.6, 1.4), (7, 0.05)):
            zobel = net(woofer_re_ohm=resistance, woofer_le_mh=inductance)['zobel']
            self.assertAlmostEqual(zobel['r_z_ohm'], 1.25 * resistance, places=6)
            farad = inductance * 1e-3 / (1.25 * resistance) ** 2
            self.assertAlmostEqual(zobel['c_z_uf'], farad * 1e6, places=5)
        zobel = net(woofer_re_ohm=6, woofer_le_mh=0.5)['zobel']
        self.assertEqual((zobel['r_z_ohm'], zobel['c_z_uf'], zobel['c_z_standard_uf']), (7.5, 8.888889, 9.1))
        self.assertIsNone(net()['zobel'])

    def test_the_zobel_levels_the_impedance(self):
        zobel = net(woofer_re_ohm=6, woofer_le_mh=0.5)['zobel']
        for frequency in (20, 100, 1000, 2500, 3855, 5000, 20000):
            omega = 2j * math.pi * frequency
            woofer = 6 + omega * 0.5e-3
            branch = zobel['r_z_ohm'] + 1 / (omega * zobel['c_z_uf'] * 1e-6)
            self.assertTrue(5.99 < abs(parallel(woofer, branch)) < 7.8)
        self.assertGreater(abs(6 + 2j * math.pi * 20000 * 0.5e-3), 60)

    def test_the_zobel_power_against_a_frequency_sweep(self):
        for topology in TOPOLOGIES:
            for crossover in (800, 2500, 6000):
                for inductance in (0.1, 0.5, 2):
                    with self.subTest(topology=topology, crossover=crossover, inductance=inductance):
                        report = full(topology=topology, crossover_hz=crossover, woofer_le_mh=inductance)
                        zobel, worst = report['zobel'], 0
                        for step in range(2001):
                            ratio = 10 ** (step / 400 - 2.5)
                            s = 1j * ratio
                            low_pass = 1 / {'bw1_6db': 1 + s, 'bw2_12db': 1 + math.sqrt(2) * s + s * s,
                                            'lr2_12db': (1 + s) ** 2}[topology]
                            volts = math.sqrt(50 * 8) * abs(low_pass)
                            reactance = 1 / (2j * math.pi * ratio * crossover * zobel['c_z_uf'] * 1e-6)
                            current = volts / abs(zobel['r_z_ohm'] + reactance)
                            worst = max(worst, current ** 2 * zobel['r_z_ohm'])
                        self.assertAlmostEqual(zobel['r_z_dissipation_w'] / worst, 1, delta=0.002)

    def test_every_rating_has_twice_the_margin(self):
        for power in (5, 20, 50, 120, 300):
            report = full(amp_rated_w=power)
            peak = math.sqrt(2 * power * 8)             # the larger impedance of 8 and 6
            self.assertAlmostEqual(report['v_peak_v'], peak, places=5)
            self.assertAlmostEqual(report['min_cap_voltage_v'], 2 * peak, places=5)
            self.assertEqual(report['recommended_cap_voltage_v'], min(item for item in VOLTAGES if item >= 2 * peak))
            for part, name in (('l_pad', 'r_series'), ('l_pad', 'r_parallel'), ('zobel', 'r_z')):
                with self.subTest(power=power, name=name):
                    values = report[part]
                    needed = 2 * values[f'{name}_dissipation_w']
                    self.assertAlmostEqual(values[f'{name}_min_wattage_w'], needed, places=5)
                    self.assertEqual(values[f'{name}_recommended_wattage_w'],
                                     min((item for item in WATTS if item >= needed), default=None))
        self.assertEqual(full(woofer_impedance_ohm=4, tweeter_impedance_ohm=16)['v_peak_v'], 40)

    def test_no_power_gives_no_rating(self):
        report = full(amp_rated_w=None)
        self.assertEqual(check(report, 'ratings')['status'], 'skipped')
        self.assertEqual([report[name] for name in ('v_peak_v', 'min_cap_voltage_v', 'recommended_cap_voltage_v')],
                         [None] * 3)
        for part, name in (('l_pad', 'r_series'), ('l_pad', 'r_parallel'), ('zobel', 'r_z')):
            self.assertIsNotNone(report[part][f'{name}_ohm'])
            for field in ('dissipation_w', 'min_wattage_w', 'recommended_wattage_w'):
                self.assertIsNone(report[part][f'{name}_{field}'])

    def test_no_standard_rating(self):
        report = net(amp_rated_w=1000, attenuation_db=6)
        self.assertEqual((report['ok'], report['flags'], report['verdict']), (True, ['no_standard_rating'], 'improve'))
        self.assertIsNone(report['l_pad']['r_series_recommended_wattage_w'])
        self.assertIsNotNone(report['recommended_cap_voltage_v'])
        self.assertIn('r_series', report['warnings'][0])
        report = net(amp_rated_w=10000, woofer_impedance_ohm=16)
        self.assertIsNone(report['recommended_cap_voltage_v'])
        self.assertIn('capacitors', report['warnings'][0])


class ValidationTests(unittest.TestCase):
    CASES = ((pc.size_tweeter_protection_cap, CAP, CAP_FIELDS), (pc.design_passive_network, FULL, NETWORK_FIELDS))

    def refused(self, evaluate, payload, code=None):
        with self.assertRaises(pc.PassiveCrossoverAdvisorError) as caught:
            evaluate(payload)
        error = caught.exception
        self.assertIsInstance(error, ValueError)
        self.assertEqual(pc.error_payload(error), {'code': error.code, 'message': error.message})
        self.assertEqual(str(error), error.message)
        self.assertLess(len(error.message), 600)
        if code:
            self.assertEqual(error.code, code, error.message)
        return error

    @staticmethod
    def base(payload, field):
        """The payload without what excludes the field."""
        away = {'target_corner_hz': ('cap_corner_ratio',), 'attenuation_db': ('tweeter_attenuation_db',),
                **{name: IMPEDANCES for name in IMPEDANCES}}
        return without(payload, *away.get(field, ()))

    def test_strange_values_are_refused_in_every_field(self):
        for evaluate, payload, fields in self.CASES:
            for field in fields:
                for odd in (*NOT_NUMBERS, -1000, 'film ', '', (), set(), object(), b'1'):
                    with self.subTest(field=field, odd=str(odd)[:20]):
                        self.refused(evaluate, {**self.base(payload, field), field: odd})

    def test_limits(self):
        ohm, watt = (0.1, 200, 0.09, 200.1), (0.001, 10_000, 0, 10_001)
        for evaluate, payload, cases in (
                (pc.size_tweeter_protection_cap, CAP,
                 (*((name, *ohm) for name in IMPEDANCES), ('dsp_crossover_hz', 0, 20_000, -1, 20_001),
                  ('cap_corner_ratio', 0.001, 0.999, 0, 1), ('target_corner_hz', 1, 2499, 0.9, 20_001),
                  ('amp_rated_w', *watt), ('cap_voltage_rating_v', 1, 10_000, 0.9, 10_001), ('e_series', 12, 24, 6, 48))),
                (pc.design_passive_network, FULL,
                 (('crossover_hz', 0, 20_000, -1, 20_001),
                  *((name, *ohm) for name in ('woofer_impedance_ohm', 'tweeter_impedance_ohm', 'woofer_re_ohm')),
                  ('tweeter_attenuation_db', -40, 40, -40.1, 40.1), ('attenuation_db', -40, 40, -40.1, 40.1),
                  ('woofer_le_mh', 0.001, 100, 0, 100.1), ('amp_rated_w', *watt), ('inductor_dcr_ohm', 0, 100, -0.1, 101)))):
            for field, low, high, below, above in cases:
                base = self.base(payload, field)
                for value in (low, high):
                    with self.subTest(field=field, value=value):
                        json.dumps(evaluate({**base, field: value}), allow_nan=False)
                for value in (below, above):
                    with self.subTest(field=field, value=value):
                        self.refused(evaluate, {**base, field: value}, 'invalid_argument')

    def test_the_corners_of_the_input_space_give_finite_figures(self):
        for impedance in (0.1, 200):
            for crossover in (800, 20_000):
                for ratio in (0.001, 0.999):
                    report = cap(tweeter_impedance_ohm=impedance, dsp_crossover_hz=crossover, cap_corner_ratio=ratio,
                                 amp_rated_w=0.001)
                    self.assertGreater(report['standard_cap_uf'], 0)
                for topology in TOPOLOGIES:
                    for inductance in (0.001, 100):
                        report = full(woofer_impedance_ohm=impedance, tweeter_impedance_ohm=impedance, topology=topology,
                                      crossover_hz=crossover, tweeter_attenuation_db=-0.01, woofer_re_ohm=impedance,
                                      woofer_le_mh=inductance, amp_rated_w=10_000)
                        json.dumps(report, allow_nan=False)
                        self.assertGreater(report['zobel']['c_z_standard_uf'], 0)
                        self.assertGreater(report['l_pad']['r_series_standard_ohm'], 0)

    def test_unknown_fields(self):
        for evaluate, payload, _ in self.CASES:
            for field in ('impedance', 'Crossover_Hz', 'applied', 'live_sound_changed', '', 'x' * 60):
                for value in (1, None, False):
                    with self.subTest(field=field, value=value):
                        self.refused(evaluate, {**payload, field: value}, 'unknown_field')
            self.refused(evaluate, {**payload, 1: 2}, 'invalid_argument')
            self.refused(evaluate, {**payload, 'x' * 100: 2}, 'invalid_argument')
        self.refused(pc.size_tweeter_protection_cap, {**CAP, 'topology': 'bw1_6db'}, 'unknown_field')
        self.refused(pc.design_passive_network, {**NET, 'cap_type': 'polarized_electrolytic'}, 'unknown_field')

    def test_missing_fields(self):
        for evaluate, payload, names in (
                (pc.size_tweeter_protection_cap, CAP, ('tweeter_impedance_ohm', 'dsp_crossover_hz')),
                (pc.design_passive_network, FULL, ('crossover_hz', 'topology', 'woofer_impedance_ohm',
                                                   'tweeter_impedance_ohm', 'woofer_re_ohm', 'woofer_le_mh'))):
            self.refused(evaluate, {}, 'missing_field')
            for name in names:
                with self.subTest(name=name):
                    self.refused(evaluate, without(payload, name), 'missing_field')
                    self.refused(evaluate, {**payload, name: None}, 'missing_field')

    def test_none_is_not_given(self):
        for evaluate, payload, fields in self.CASES:
            self.assertEqual(evaluate({**{name: None for name in fields}, **payload}), evaluate(payload))

    def test_values_that_contradict_each_other(self):
        for payload in ({**CAP, 'tweeter_re_ohm': 6}, {**CAP, 'tweeter_z_at_crossover_ohm': 8.001},
                        {**CAP, 'cap_corner_ratio': 0.5, 'target_corner_hz': 1250}):
            self.refused(pc.size_tweeter_protection_cap, payload, 'conflicting_fields')
        for level, cut in ((-3, -3), (3, 3), (-3, 4), (0, 3), (-3, 0)):
            self.refused(pc.design_passive_network, {**NET, 'tweeter_attenuation_db': level, 'attenuation_db': cut},
                         'conflicting_fields')
        for corner in (2500, 2501, 20_000):
            self.refused(pc.size_tweeter_protection_cap, {**CAP, 'target_corner_hz': corner}, 'invalid_argument')

    def test_choices(self):
        for odd in ('film', 'POLYPROPYLENE_FILM', 'electrolytic', 'None', ['polyester_film']):
            self.refused(pc.size_tweeter_protection_cap, {**CAP, 'cap_type': odd}, 'invalid_argument')
        for odd in ('bw3_18db', 'LR2_12DB', 'lr4_24db', '', ['bw1_6db']):
            self.refused(pc.design_passive_network, {**NET, 'topology': odd}, 'invalid_argument')
        for odd in (24.0, 12.0, 'E24', 96, 0):
            self.refused(pc.size_tweeter_protection_cap, {**CAP, 'e_series': odd}, 'invalid_argument')

    def test_what_is_no_object(self):
        endless = {}
        endless['crossover_hz'] = [endless]
        for evaluate, *_ in self.CASES:
            for odd in (*JUNK, {}, endless):
                with self.subTest(odd=str(odd)[:20]):
                    self.refused(evaluate, odd)

    def test_payloads_that_are_too_large(self):
        for evaluate, payload, _ in self.CASES:
            for odd in ('x' * (1024 * 1024 + 1), [0] * 5000, ['\u20ac' * 8000] * 30, 2 ** 65):
                with self.subTest(kind=type(odd).__name__):
                    self.refused(evaluate, {**payload, 'amp_rated_w': odd}, 'too_large')


class AuditTests(unittest.TestCase):
    def fails(self, payload):
        audit = pc.audit_passive_network(payload)
        self.assertIs(audit['ok'], False)
        self.assertEqual(audit['status'], 'fail')
        self.assertTrue(audit['violations'])
        self.assertIs(audit['applied'], False)
        self.assertIs(audit['live_sound_changed'], False)
        self.assertEqual([item['name'] for item in audit['checks']], ['structure', 'read_only', 'figures', 'verdict'])
        json.dumps(audit, allow_nan=False)
        return audit

    def failed_check(self, payload, name):
        audit = self.fails(payload)
        self.assertEqual(check(audit, name)['status'], 'fail')
        return audit

    def test_genuine_results_pass_also_after_json(self):
        for index, (kind, _) in enumerate(PAYLOADS):
            honest = plan(index)
            whole = json.loads(json.dumps(honest), parse_float=lambda text: int(float(text)) if float(text).is_integer()
                               else float(text))        # a JSON writer that turns 80.0 into 80
            normalised = {'inputs': honest['result']['inputs'], 'result': honest['result']}
            named = {**honest, 'function': {'passive_network': 'design_passive_network'}.get(
                kind, 'size_tweeter_protection_cap')}
            for payload in (honest, json.loads(json.dumps(honest)), whole, normalised, named):
                with self.subTest(index=index):
                    before = copy.deepcopy(payload)
                    audit = pc.audit_passive_network(payload)
                    self.assertEqual(payload, before)
                    self.assertTrue(audit['ok'], audit['violations'])
                    self.assertEqual((audit['kind'], audit['audited_kind']), ('audit', kind))
                    self.assertEqual(audit['recomputed_severity'], honest['result']['severity'])
                    self.assertEqual(audit['recomputed_verdict'], honest['result']['verdict'])
                    risks = honest['result']['violations'] + honest['result']['warnings']
                    self.assertEqual(audit['warnings'], [f'Stated risk: {text}' for text in risks])

    def test_an_honest_refusal_is_genuine_but_never_suitable(self):
        for index in REFUSED:
            audit = pc.audit_passive_network(plan(index))
            self.assertEqual((audit['ok'], audit['status'], audit['recomputed_verdict']),
                             (True, 'warn', 'do_not_use_as_is'))
            self.assertTrue(audit['warnings'])

    def test_a_refused_design_that_claims_to_be_ok(self):
        """The whole result of a safe design, put on the inputs of a refused one."""
        for index in REFUSED:
            inputs = plan(index)['inputs']
            safe = {**inputs}
            safe.update({5: {'dsp_crossover_hz': 2500}, 6: {'cap_type': 'polypropylene_film'}, 10: {'crossover_hz': 2500},
                         11: {'tweeter_attenuation_db': -3}}[index])
            result = make(PAYLOADS[index][0], safe)
            self.assertTrue(result['ok'])
            for claimed in (result, {**result, 'inputs': plan(index)['result']['inputs']}):
                with self.subTest(index=index):
                    audit = self.failed_check({'inputs': inputs, 'result': claimed}, 'verdict')
                    self.assertEqual(audit['recomputed_verdict'], 'do_not_use_as_is')
                    self.assertTrue(any('does not state' in text for text in audit['violations']))
            forged = plan(index)
            forged['result'].update(ok=True)
            self.failed_check(forged, 'verdict')

    def test_every_field_is_checked(self):
        """Each value of each result, removed or replaced one at a time."""
        def spots(value, path=()):
            for key, item in value.items() if isinstance(value, dict) else enumerate(value):
                yield (*path, key), item
                if isinstance(item, (dict, list)):
                    yield from spots(item, (*path, key))
        for index in range(len(PAYLOADS)):
            honest = plan(index)
            for path, old in spots(honest['result']):
                changes = ['remove', NAN, INF, 'other']
                if type(old) is not bool:
                    changes.append(True)
                if type(old) in (int, float):
                    changes += [old * 1.001 + 0.001, -old - 1]
                for change in changes:
                    forged = copy.deepcopy(honest)
                    parent = forged['result']
                    for key in path[:-1]:
                        parent = parent[key]
                    if change == 'remove':
                        del parent[path[-1]]
                    else:
                        parent[path[-1]] = change
                    with self.subTest(index=index, path=path, change=change):
                        self.assertIs(pc.audit_passive_network(forged)['ok'], False)

    def test_tampered_figures(self):
        for index, fields in ((0, CAP_FIGURES), (7, NETWORK_FIGURES)):
            for field in fields:
                for value in (None, 1.0, 9999.0):
                    with self.subTest(field=field, value=value):
                        forged = plan(index)
                        forged['result'][field] = value
                        self.failed_check(forged, 'figures')
        for part in ('woofer_low_pass', 'tweeter_high_pass', 'l_pad', 'zobel'):
            for field in plan(7)['result'][part]:
                with self.subTest(part=part, field=field):
                    forged = plan(7)
                    forged['result'][part][field] *= 1.01
                    self.failed_check(forged, 'figures')

    def test_only_rounding_may_differ(self):
        for factor, genuine in ((1 + 1e-12, True), (1 + 1e-7, False)):
            forged = plan(0)
            forged['result']['c_exact_uf'] *= factor
            self.assertIs(pc.audit_passive_network(forged)['ok'], genuine)

    def test_tampered_verdicts(self):
        for index in (1, *REFUSED):
            for change in ({'severity': 'ok'}, {'severity': 'warn'}, {'verdict': 'suitable'}, {'ok': True}, {'ok': 0},
                           {'status': 'pass'}, {'flags': []}, {'violations': []}, {'recommendations': []},
                           {'warnings': ['none']}, {'checks': []}):
                with self.subTest(index=index, change=change):
                    forged = plan(index)
                    forged['result'].update(change)
                    self.failed_check(forged, 'verdict')
        forged = plan(0)
        forged['result']['flags'].append('corner_too_low')      # a trouble that is not there is no better
        self.failed_check(forged, 'verdict')

    def test_a_result_for_other_inputs(self):
        self.fails({'inputs': PAYLOADS[0][1], 'result': plan(7)['result']})
        self.fails({'inputs': PAYLOADS[7][1], 'result': plan(0)['result']})
        self.fails({'inputs': {}, 'result': plan(0)['result']})
        self.failed_check({'inputs': {**CAP, 'amp_rated_w': 101}, 'result': cap()}, 'structure')

    def test_the_function_has_to_match(self):
        for odd in ('design_passive_network', 'audit_passive_network', '', None, 1, ['size_tweeter_protection_cap']):
            with self.subTest(odd=odd):
                payload = {**plan(0), 'function': odd}
                if odd is None:         # not given
                    self.assertTrue(pc.audit_passive_network(payload)['ok'])
                else:
                    self.fails(payload)

    def test_unknown_fields(self):
        for value in (None, 1, False):
            for index in (0, 7):
                forged = plan(index)
                forged['result']['extra'] = value
                self.failed_check(forged, 'structure')
                forged = plan(index)
                forged['inputs']['extra'] = value
                self.failed_check(forged, 'structure')
        for extra in ({'extra': 1}, {'extra': None}, {'applied': 0}, {'applied': False}, {'applied': True}):
            with self.subTest(extra=extra):
                self.failed_check({**plan(0), **extra}, 'structure')

    def test_flags_must_be_false_everywhere(self):
        for index in (0, 7):
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, 0, 0.0, 1, None, 'false', '', [], [False], {}):
                    for place in (lambda result: result, lambda result: result['inputs'],
                                  lambda result: result['checks'][0]):
                        with self.subTest(index=index, flag=flag, value=value):
                            forged = plan(index)
                            place(forged['result'])[flag] = value
                            self.failed_check(forged, 'read_only')
                forged = plan(index)
                del forged['result'][flag]
                self.failed_check(forged, 'read_only')
                for value in (True, False):
                    forged = plan(index)
                    forged['inputs'][flag] = value
                    self.fails(forged)

    def test_strange_inputs(self):
        for index in (0, 7):
            for field in PAYLOADS[index][1]:
                for odd in (*NOT_NUMBERS, *JUNK):
                    with self.subTest(field=field, odd=str(odd)[:20]):
                        forged = plan(index)
                        forged['inputs'][field] = odd
                        self.fails(forged)
        for odd in (True, 1.0, 2, '1'):
            forged = plan(0)
            forged['result']['schema_version'] = odd
            self.failed_check(forged, 'structure')

    def test_what_cannot_be_read_fails_and_never_raises(self):
        endless = {}
        endless['result'] = endless
        honest = plan(0)
        result = honest['result']
        large = ['\u20ac' * 8000] * 30          # over 1 MiB as JSON, but each text is short enough
        for junk in (*JUNK, {}, endless, {'inputs': honest['inputs']}, {'result': result},
                     {**honest, 'result': [0] * 5000}, {**honest, 'inputs': [0] * 5000},
                     {**honest, 'result': {**result, 'kind': 'audit'}},
                     {**honest, 'result': {**result, 'kind': ['passive_network']}},
                     {**honest, 'result': {**result, 'safety_note': 'x' * (1024 * 1024 + 1)}},
                     {**honest, 'result': {**result, 'warnings': large}}, {**honest, 'inputs': {'cap_type': large}},
                     *({**honest, 'result': odd} for odd in JUNK), *({**honest, 'inputs': odd} for odd in JUNK)):
            with self.subTest(junk=str(junk)[:60]):
                self.fails(junk)
        audit = self.fails({**honest, 'result': {**result, 'warnings': large}})
        self.assertIn(f'larger than {1024 * 1024} bytes', audit['violations'][0])
        self.assertEqual([item['status'] for item in audit['checks']], ['fail', 'skipped', 'skipped', 'skipped'])

    def test_an_unexpected_error_fails_closed(self):
        honest = plan(0)
        for name in ('_walk', '_differences', '_hidden_risks'):
            with self.subTest(name=name), mock.patch.object(pc, name, side_effect=RuntimeError('boom')):
                self.fails(honest)

    def test_junk_in_every_field_never_raises(self):
        for index in (1, 7):
            for field in plan(index)['result']:
                for odd in (*JUNK, *NOT_NUMBERS):
                    forged = plan(index)
                    old = forged['result'][field]
                    if odd == old and type(odd) is type(old) or odd == () and old == []:
                        continue        # no change; a tuple is a list in JSON
                    with self.subTest(index=index, field=field, odd=str(odd)[:20]):
                        forged['result'][field] = odd
                        self.fails(forged)

    def test_many_differences_are_summarised(self):
        forged = plan(0)
        for field, value in forged['result'].items():
            if type(value) is float:
                forged['result'][field] = value + 1
        audit = self.failed_check(forged, 'figures')
        self.assertTrue(any('more differences' in text for text in audit['violations']))


class DocumentationTests(unittest.TestCase):
    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.exists() else ''

    def test_the_examples_print_what_the_page_shows(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), self.TEXT.count('```python'))
        self.assertGreaterEqual(len(examples), 5)
        for code, shown in examples:
            with self.subTest(code=code[:200]), contextlib.redirect_stdout(io.StringIO()) as printed:
                exec(compile(code, str(PAGE), 'exec'), {})
            self.assertEqual(printed.getvalue(), shown)

    def test_the_tables_agree_with_the_module(self):
        for ratio in (0.25, 0.35, 0.5, 0.7):
            level, phase = -10 * math.log10(1 + ratio ** 2), math.degrees(math.atan(ratio))
            self.assertIn(f'| {ratio:g} | {level:.2f} dB | {phase:.1f} degrees |', self.TEXT)
        for crossover in (1500, 2000, 2500, 3000, 4000):
            cells = [cap(tweeter_impedance_ohm=impedance, dsp_crossover_hz=crossover)['standard_cap_uf']
                     for impedance in (4, 6, 8)]
            self.assertIn(f'| {crossover} Hz | ' + ' | '.join(f'{cell:g}' for cell in cells) + ' |', self.TEXT)
        for power in (25, 50, 100, 200, 400):
            report = cap(amp_rated_w=power)
            self.assertIn(f"| {power} W | {report['v_peak_v']:.1f} | {report['min_cap_voltage_v']:.1f} | "
                          f"{report['recommended_cap_voltage_v']:g} |", self.TEXT)
        for cut in (1, 2, 3, 6, 10):
            pad = net(tweeter_impedance_ohm=8, attenuation_db=cut, amp_rated_w=100)['l_pad']
            series, shunt = pad['r_series_dissipation_w'], pad['r_parallel_dissipation_w']
            self.assertIn(f"| {cut} dB | {pad['r_series_ohm']:.2f} | {pad['r_parallel_ohm']:.2f} | {series:.0f} %, "
                          f'{shunt:.0f} %, {100 - series - shunt:.0f} % |', self.TEXT)

    def test_every_name_is_described(self):
        names = {*CAP_FIELDS, *NETWORK_FIELDS, *CAP_FLAGS, *NETWORK_FLAGS, *VERDICTS, *VERDICTS.values(),
                 *STATUS.values(), *TOPOLOGIES, *pc.TOPOLOGIES, *CAP_TYPES, *pc.CAP_TYPES, *pc.AUDIT_CHECKS, 'skipped',
                 'function', 'invalid_argument', 'unknown_field', 'missing_field', 'conflicting_fields', 'too_large',
                 'PassiveCrossoverAdvisorError', 'error_payload(error)'}
        for index in range(len(PAYLOADS)):
            report = plan(index)
            for result in (report['result'], pc.audit_passive_network(report)):
                names |= {*result, result['kind'], *(item['name'] for item in result['checks']), *result['checks'][0]}
                for value in result.values():
                    if isinstance(value, dict):
                        names |= set(value)
        self.assertIn('r_z_recommended_wattage_w', names)
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', self.TEXT)

    def test_every_public_function_is_described(self):
        tree = ast.parse(MODULE.read_text(encoding='utf-8'))
        public = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))
                  and not node.name.startswith('_')}
        self.assertEqual(public, {'size_tweeter_protection_cap', 'design_passive_network', 'audit_passive_network',
                                  'error_payload', 'PassiveCrossoverAdvisorError'})
        for name in ('size_tweeter_protection_cap', 'design_passive_network', 'audit_passive_network'):
            self.assertIn(f'`{name}(payload)`', self.TEXT)

    def test_the_safety_rules_are_stated(self):
        rules = self.TEXT.split('## Safety rules')[1].split('\n## ')[0]
        for text in ('Disconnect the power', 'Discharge the capacitors', '800 Hz', 'No polarized electrolytic',
                     'only cuts', 'twice the peak voltage', 'twice their power'):
            self.assertIn(text, rules)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'passive_crossover_advisor.py'"), 1)
        self.assertEqual(text.count('passive_crossover_advisor.py'), 1)


if __name__ == '__main__':
    unittest.main()
