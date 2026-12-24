"""The cabling advisor: wire physics, hum risk, fail-closed validation, the audit and its documentation.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/cabling_advisor.py.
"""
import contextlib
import copy
import io
import json
import math
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import cabling_advisor as ca

PAGE = ROOT / 'docs/cabling-advisor.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400, -10 ** 400)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {1: 2})

SPEAKER = {'awg': 12, 'length_m': 10, 'nominal_impedance_ohm': 8}
SIGNAL = {'topology': 'balanced_xlr', 'length_m': 3, 'source_impedance_ohm': 100, 'capacitance_pf_per_m': 100,
          'parallel_ac_exposure': 'none'}
# Typed in here on their own.
SPEAKER_FIELDS = ('awg', 'conductor', 'length_m', 'length_ft', 'nominal_impedance_ohm', 'min_impedance_ohm',
                  'amp_damping_factor', 'continuous_power_w', 'routing', 'jacket_rating')
SIGNAL_FIELDS = ('topology', 'length_m', 'length_ft', 'source_impedance_ohm', 'load_impedance_ohm',
                 'capacitance_pf_per_m', 'parallel_ac_exposure')
FLAGS = ('cca_conductor', 'undersized_gauge', 'excessive_loss', 'unrated_concealed_cable', 'treble_loss',
         'long_unbalanced_run', 'parallel_ac', 'hum_risk')
VERDICTS = {'ok': 'suitable', 'warn': 'improve', 'action_required': 'do_not_use_as_is'}
STATUS = {'ok': 'pass', 'warn': 'warn', 'action_required': 'fail'}
RANK = ('pass', 'warn', 'fail')


def speaker(**changes):
    return ca.evaluate_speaker_run({**SPEAKER, **changes})


def signal(**changes):
    return ca.evaluate_interconnect_run({**SIGNAL, **changes})


def feet(payload, value):
    """The payload with its length in feet."""
    return {**{key: item for key, item in payload.items() if key != 'length_m'}, 'length_ft': value}


def conductor_ohm_per_m(awg, resistivity=1.724e-8):
    """A single conductor, from the definition of AWG: 36 AWG is 5 mil, 0000 AWG 460 mil, with 39 equal steps."""
    radius = 0.005 * 0.0254 * (0.46 / 0.005) ** ((36 - awg) / 39) / 2
    return resistivity / (math.pi * radius * radius)


def loss_db(ohm, wire):
    return -20 * math.log10(ohm / (ohm + wire))


def floats(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from floats(item)
    elif isinstance(value, float):
        yield value


PAYLOADS = (
    ('speaker_run', SPEAKER),
    ('speaker_run', {'awg': 16, 'conductor': 'cca', 'length_ft': 40, 'nominal_impedance_ohm': 8,
                     'min_impedance_ohm': 4, 'continuous_power_w': 100, 'routing': 'overhead_garage'}),
    ('speaker_run', {'awg': 12, 'length_ft': 60, 'nominal_impedance_ohm': 4, 'routing': 'in_wall'}),
    ('speaker_run', {'awg': 10, 'length_m': 60, 'nominal_impedance_ohm': 4}),
    ('speaker_run', {'awg': 10, 'length_m': 0.01, 'nominal_impedance_ohm': 16, 'continuous_power_w': 0.001}),
    ('interconnect_run', SIGNAL),
    ('interconnect_run', {'topology': 'unbalanced_rca', 'length_ft': 30, 'source_impedance_ohm': 200,
                          'capacitance_pf_per_m': 100, 'parallel_ac_exposure': 'near_240v_compressor_or_welder'}),
    ('interconnect_run', {'topology': 'unbalanced_ts', 'length_m': 6, 'source_impedance_ohm': 10_000,
                          'load_impedance_ohm': 1e6, 'capacitance_pf_per_m': 100, 'parallel_ac_exposure': 'none'}),
    ('interconnect_run', {'topology': 'balanced_trs', 'length_m': 0.01, 'source_impedance_ohm': 0.01,
                          'capacitance_pf_per_m': 0.1, 'parallel_ac_exposure': 'fluorescent_ballast'}),
)


def make(kind, payload):
    return (ca.evaluate_speaker_run if kind == 'speaker_run' else ca.evaluate_interconnect_run)(payload)


def plan(index):
    kind, payload = PAYLOADS[index]
    return {'inputs': copy.deepcopy(payload), 'result': make(kind, payload)}


class ReportTests(unittest.TestCase):
    def reports(self):
        for index, (kind, payload) in enumerate(PAYLOADS):
            yield kind, make(kind, payload)
            yield 'audit', ca.audit_cabling_plan(plan(index))
        yield 'audit', ca.audit_cabling_plan(None)

    def test_every_report_is_read_only_plain_json_without_negative_zero(self):
        for kind, report in self.reports():
            with self.subTest(kind=kind):
                self.assertEqual((report['kind'], report['schema_version']), (kind, 1))
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)
                text = json.dumps(report, allow_nan=False)
                self.assertEqual(json.loads(text), report)
                self.assertIsNone(re.search(r'-0(\.0+)?(?![\d.])', text))
                for number in floats(report):
                    self.assertFalse(number == 0 and math.copysign(1, number) < 0)

    def test_every_report_is_consistent(self):
        for kind, report in self.reports():
            with self.subTest(kind=kind, status=report['status']):
                self.assertIs(report['ok'], report['status'] != 'fail')
                self.assertEqual(report['status'], 'fail' if report['violations'] else
                                 'warn' if report['warnings'] else 'pass')
                if kind != 'audit':
                    self.assertEqual(report['status'], STATUS[report['severity']])
                    self.assertEqual(report['verdict'], VERDICTS[report['severity']])
                    worst = max((check['status'] for check in report['checks']), key=RANK.index)
                    self.assertEqual(worst, report['status'])
                    self.assertTrue(set(report['flags']) <= set(FLAGS))
                    self.assertEqual(len(report['recommendations']), len(set(report['recommendations'])))
                    self.assertTrue(report['recommendations'])

    def test_the_payload_stays_as_it_was_and_the_result_is_repeatable(self):
        for kind, payload in PAYLOADS:
            before = copy.deepcopy(payload)
            report = make(kind, payload)
            self.assertEqual(payload, before)
            self.assertEqual(make(kind, payload), report)
            self.assertEqual(make(kind, report['inputs']), report)     # the normalised inputs give the same


class SpeakerPhysicsTests(unittest.TestCase):
    def test_12_awg_copper_has_the_resistance_of_the_tables(self):
        self.assertAlmostEqual(1000 * conductor_ohm_per_m(12), 5.21, delta=0.01)
        self.assertAlmostEqual(speaker(length_m=1000)['round_trip_resistance_ohm'] / 2, 5.21, delta=0.01)

    def test_the_resistance_of_every_gauge(self):
        # Ohm per 1000 ft of solid copper, from published wire tables.
        table = {10: 0.9989, 12: 1.588, 14: 2.525, 16: 4.016, 18: 6.385, 20: 10.15, 22: 16.14}
        for awg in range(10, 23):
            wire = ca.evaluate_speaker_run(feet({**SPEAKER, 'awg': awg}, 1000))['round_trip_resistance_ohm']
            with self.subTest(awg=awg):
                self.assertAlmostEqual(wire, 2 * conductor_ohm_per_m(awg) * 304.8, places=6)
                if awg in table:
                    self.assertAlmostEqual(wire / 2 / table[awg], 1, delta=0.005)

    def test_loss_damping_and_heat(self):
        for awg, length, nominal, lowest, factor, power in (
                (12, 18.288, 8, 4, 200, 100), (16, 7.5, 4, 3.2, 50, 300), (22, 30, 16, 16, 1000, 1), (10, 1, 2, 0.5, 1, 50)):
            with self.subTest(awg=awg):
                report = speaker(awg=awg, length_m=length, nominal_impedance_ohm=nominal, min_impedance_ohm=lowest,
                                 amp_damping_factor=factor, continuous_power_w=power)
                wire = 2 * length * conductor_ohm_per_m(awg)
                expected = {
                    'round_trip_resistance_ohm': wire, 'loss_db_nominal': loss_db(nominal, wire),
                    'loss_db_min': loss_db(lowest, wire), 'damping_factor_amp': factor,
                    'damping_factor_speaker': nominal / (nominal / factor + wire),
                    'cable_loss_pct': 100 * wire / (nominal + wire), 'cable_loss_w': power * wire / (nominal + wire),
                    'governing_impedance_ohm': lowest}
                for name, value in expected.items():
                    self.assertAlmostEqual(report[name], value, places=5, msg=name)

    def test_defaults_and_values_that_are_not_given(self):
        report = speaker()
        self.assertIsNone(report['loss_db_min'])
        self.assertIsNone(report['cable_loss_w'])
        self.assertEqual((report['governing_impedance_ohm'], report['damping_factor_amp']), (8, 200))
        self.assertEqual({name: report['inputs'][name] for name in ('conductor', 'routing', 'jacket_rating')},
                         {'conductor': 'copper', 'routing': 'exposed', 'jacket_rating': 'none'})
        self.assertEqual(speaker(**dict.fromkeys(('conductor', 'length_ft', 'min_impedance_ohm', 'amp_damping_factor',
                                                  'continuous_power_w', 'routing', 'jacket_rating'))), report)

    def test_feet_and_metres_are_equivalent(self):
        for evaluate, payload in ((ca.evaluate_speaker_run, SPEAKER), (ca.evaluate_interconnect_run, SIGNAL)):
            metric = evaluate({**payload, 'length_m': 12.192})
            imperial = evaluate(feet(payload, 40))
            self.assertAlmostEqual(metric['length_ft'], 40, places=5)
            self.assertAlmostEqual(imperial['length_m'], 12.192, places=6)
            for name in set(metric) - {'inputs'}:
                self.assertEqual(metric[name], imperial[name], name)

    def test_cca_has_1_58_times_the_resistance_of_copper(self):
        for awg in range(10, 23):
            ratio = (speaker(awg=awg, conductor='cca', length_m=100)['round_trip_resistance_ohm']
                     / speaker(awg=awg, length_m=100)['round_trip_resistance_ohm'])
            self.assertAlmostEqual(ratio, 1.58, places=4)
            if awg <= 20:   # like copper about 2 AWG thinner
                thinner = speaker(awg=awg + 2, length_m=100)['round_trip_resistance_ohm']
                self.assertAlmostEqual(ratio * conductor_ohm_per_m(awg) * 200 / thinner, 1, delta=0.01)


class GaugeTests(unittest.TestCase):
    @staticmethod
    def enough(awg, length, ohm, factor=1.0):
        wire = 2 * length * conductor_ohm_per_m(awg) * factor
        return loss_db(ohm, wire) <= 0.5 and wire / ohm <= 0.05

    def test_the_recommended_gauge_is_the_thinnest_that_is_enough(self):
        seen = set()
        for length in (0.5, 1, 2, 3, 5, 7.62, 10, 15, 18.288, 25, 40, 80, 300):
            for ohm in (2, 3.2, 4, 6, 8, 16):
                for payload in ({'nominal_impedance_ohm': ohm}, {'nominal_impedance_ohm': 16, 'min_impedance_ohm': ohm}):
                    report = speaker(length_m=length, **payload)
                    best = report['recommended_copper_awg']
                    seen.add(best)
                    with self.subTest(length=length, ohm=ohm, best=best):
                        self.assertIn(best, range(10, 23))
                        self.assertIs(report['recommended_awg_meets_limits'], self.enough(best, length, ohm))
                        if not report['recommended_awg_meets_limits']:
                            self.assertEqual(best, 10)
                        if best != 22:
                            self.assertFalse(self.enough(best + 1, length, ohm))
        self.assertGreater(len(seen), 8)

    def test_the_recommendation_is_about_copper_and_not_about_the_cable_at_hand(self):
        self.assertEqual({speaker(awg=awg, conductor=conductor, length_m=15)['recommended_copper_awg']
                          for awg in range(10, 23) for conductor in ('copper', 'cca')}, {16})  # 0.395 of 0.4 ohm

    def test_gauge_flags_follow_the_limits(self):
        seen = set()
        for conductor, factor in (('copper', 1.0), ('cca', 1.58)):
            for awg in range(10, 23):
                for length in (2, 8, 20, 60):
                    report = speaker(awg=awg, conductor=conductor, length_m=length, min_impedance_ohm=5)
                    loss = loss_db(5, 2 * length * conductor_ohm_per_m(awg) * factor)
                    severity = ('ok' if self.enough(awg, length, 5, factor) else
                                'action_required' if loss > 1 else 'warn')
                    seen.add(severity)
                    with self.subTest(conductor=conductor, awg=awg, length=length):
                        self.assertIs('undersized_gauge' in report['flags'], severity != 'ok')
                        self.assertIs('excessive_loss' in report['flags'], severity == 'action_required')
                        check = next(item for item in report['checks'] if item['name'] == 'wire_gauge')
                        self.assertEqual(check['status'], STATUS[severity])
                        worst = 'warn' if severity == 'ok' and conductor == 'cca' else severity
                        self.assertEqual((report['severity'], report['verdict']), (worst, VERDICTS[worst]))
        self.assertEqual(seen, set(VERDICTS))

    def test_a_hopeless_run_says_so(self):
        report = speaker(awg=10, length_m=60, nominal_impedance_ohm=4)
        self.assertEqual((report['recommended_copper_awg'], report['recommended_awg_meets_limits']), (10, False))
        self.assertIn('undersized_gauge', report['flags'])
        self.assertIn('Not even 10 AWG', report['recommendations'][0])

    def test_the_minimum_impedance_decides(self):
        self.assertEqual(speaker(awg=14, length_m=15)['verdict'], 'suitable')
        self.assertEqual(speaker(awg=14, length_m=15, min_impedance_ohm=4)['verdict'], 'improve')


class SpeakerSafetyTests(unittest.TestCase):
    def test_cca_is_flagged_even_if_thick_enough(self):
        report = speaker(awg=10, conductor='cca', length_m=2)
        self.assertEqual((report['flags'], report['severity']), (['cca_conductor'], 'warn'))
        self.assertTrue(any('pure copper' in text for text in report['recommendations']))
        self.assertNotIn('cca_conductor', speaker()['flags'])

    def test_the_jacket_of_every_routing(self):
        for routing in ('exposed', 'conduit', 'in_wall', 'overhead_garage'):
            for rating in ('none', 'cl2', 'cl3', 'cmr', 'plenum'):
                with self.subTest(routing=routing, rating=rating):
                    report = speaker(routing=routing, jacket_rating=rating)
                    unrated = routing in ('in_wall', 'overhead_garage') and rating == 'none'
                    self.assertEqual(report['flags'], ['unrated_concealed_cable'] if unrated else [])
                    self.assertEqual(report['verdict'], 'improve' if unrated else 'suitable')
                    self.assertIs(any('CL2 or CL3' in text for text in report['recommendations']), unrated)

    def test_an_unstated_jacket_counts_as_unrated(self):
        self.assertEqual(speaker(routing='in_wall')['flags'], ['unrated_concealed_cable'])


class InterconnectTests(unittest.TestCase):
    def test_capacitance_corner_and_treble_loss(self):
        for length, source, load, per_metre in ((9.144, 200, 10_000, 100), (6, 10_000, 1e6, 100), (100, 600, 600, 50),
                                                (15.24, 150, 20_000, 164)):
            with self.subTest(length=length):
                report = signal(length_m=length, source_impedance_ohm=source, load_impedance_ohm=load,
                                capacitance_pf_per_m=per_metre)
                farads = per_metre * 1e-12 * length
                ohm = 1 / (1 / source + 1 / load)
                gain = abs(1 / (1 + 2j * math.pi * 20_000 * ohm * farads))      # of the low-pass
                corner = 1 / (math.tau * ohm * farads)
                self.assertAlmostEqual(report['total_capacitance_pf'], per_metre * length, places=5)
                self.assertAlmostEqual(report['effective_resistance_ohm'], ohm, places=5)
                self.assertAlmostEqual(report['corner_hz'] / corner, 1, places=9)
                self.assertAlmostEqual(report['attenuation_20khz_db'], -20 * math.log10(gain), places=5)

    def test_the_default_load_is_10_kilohm(self):
        self.assertEqual(signal(), signal(load_impedance_ohm=10_000))

    def test_treble_thresholds(self):
        seen = set()
        for source in (100, 3000, 4000, 9000, 11_000, 100_000):
            report = signal(length_m=5, source_impedance_ohm=source, load_impedance_ohm=1e8, capacitance_pf_per_m=150)
            loss = report['attenuation_20khz_db']
            severity = 'action_required' if loss >= 3 else 'warn' if loss > 0.5 else 'ok'
            seen.add(severity)
            with self.subTest(source=source, loss=loss):
                self.assertEqual(report['severity'], severity)
                self.assertEqual(report['flags'], [] if severity == 'ok' else ['treble_loss'])
        self.assertEqual(seen, set(VERDICTS))

    def test_the_hum_risk_of_every_combination(self):
        low, moderate, high = 'low', 'moderate', 'high'
        cases = {   # unbalanced short, unbalanced long, balanced short, balanced long
            'none': (low, moderate, low, low),
            'near_120v_branch': (moderate, high, low, moderate),
            'fluorescent_ballast': (moderate, high, low, moderate),
            'near_240v_compressor_or_welder': (high, high, moderate, high)}
        for exposure, risks in cases.items():
            for column, risk in enumerate(risks):
                balanced, long = column >= 2, column % 2
                for topology in ('balanced_xlr', 'balanced_trs') if balanced else ('unbalanced_rca', 'unbalanced_ts'):
                    length = (30.0, 30.01)[long] if balanced else (5.0, 5.01)[long]
                    with self.subTest(exposure=exposure, topology=topology, length=length):
                        report = signal(topology=topology, length_m=length, parallel_ac_exposure=exposure)
                        self.assertEqual((report['hum_risk'], report['balanced']), (risk, balanced))
                        self.assertEqual(report['severity'], {low: 'ok', moderate: 'warn', high: 'action_required'}[risk])
                        self.assertEqual(report['flags'], [
                            flag for flag, on in (('long_unbalanced_run', long and not balanced),
                                                  ('parallel_ac', exposure != 'none'), ('hum_risk', risk != low)) if on])

    def test_the_advice_against_hum(self):
        def has(report, text):
            return any(text in advice for advice in report['recommendations'])
        bad = signal(topology='unbalanced_rca', length_m=9, parallel_ac_exposure='near_240v_compressor_or_welder')
        for text in ('balanced line', 'isolation transformer', 'never lift a safety ground', '90 degrees', '30 cm'):
            self.assertTrue(has(bad, text), text)
        balanced = signal(parallel_ac_exposure='near_240v_compressor_or_welder')
        self.assertTrue(has(balanced, '90 degrees'))
        self.assertFalse(has(balanced, 'Convert'))
        self.assertFalse(has(signal(), '90 degrees'))


class ValidationTests(unittest.TestCase):
    def refused(self, evaluate, payload, code=None):
        with self.assertRaises(ca.CablingAdvisorError) as caught:
            evaluate(payload)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertEqual(ca.error_payload(caught.exception),
                         {'code': caught.exception.code, 'message': str(caught.exception)})
        if code:
            self.assertEqual(caught.exception.code, code)

    CASES = ((ca.evaluate_speaker_run, SPEAKER, SPEAKER_FIELDS), (ca.evaluate_interconnect_run, SIGNAL, SIGNAL_FIELDS))

    def test_strange_values_are_refused_in_every_field(self):
        for evaluate, payload, fields in self.CASES:
            for field in fields:
                base = feet(payload, 10) if field == 'length_ft' else payload
                for odd in (*NOT_NUMBERS, 0, -1, -0.0, 'copper ', '', (), set(), object(), b'1'):
                    with self.subTest(field=field, odd=str(odd)[:20]):
                        self.refused(evaluate, {**base, field: odd})

    def test_limits(self):
        cases = (
            (0, 'awg', 10, 22, 9, 23), (0, 'length_m', 0.01, 1000, 0.0099, 1000.1),
            (0, 'length_ft', 0.04, 3280, 0.039, 3280.1), (0, 'nominal_impedance_ohm', 2, 16, 1.99, 16.01),
            (0, 'min_impedance_ohm', 0.1, 8, 0.099, 8.01), (0, 'amp_damping_factor', 0.1, 1e6, 0.09, 1.1e6),
            (0, 'continuous_power_w', 0.001, 1e5, 0.0009, 100_001),
            (1, 'length_m', 0.01, 1000, 0.0099, 1000.1), (1, 'length_ft', 0.04, 3280, 0.039, 3280.1),
            (1, 'source_impedance_ohm', 0.01, 1e6, 0.009, 1.1e6), (1, 'load_impedance_ohm', 1, 1e8, 0.9, 1.1e8),
            (1, 'capacitance_pf_per_m', 0.1, 1e5, 0.09, 100_001))
        for which, field, low, high, below, above in cases:
            evaluate, payload, _ = self.CASES[which]
            base = feet(payload, 10) if field == 'length_ft' else payload
            for value in (low, high):
                with self.subTest(field=field, value=value):
                    self.assertEqual(evaluate({**base, field: value})['inputs'][field], value)
            for value in (below, above):
                with self.subTest(field=field, value=value):
                    self.refused(evaluate, {**base, field: value}, 'invalid_argument')

    def test_a_gauge_is_a_whole_number(self):
        for odd in (12.0, 12.5, '12', '12 AWG'):
            self.refused(ca.evaluate_speaker_run, {**SPEAKER, 'awg': odd}, 'invalid_argument')

    def test_exactly_one_length(self):
        for evaluate, payload, _ in self.CASES:
            self.refused(evaluate, {**payload, 'length_ft': 10}, 'invalid_argument')
            self.refused(evaluate, {**payload, 'length_m': None}, 'missing_field')
            self.refused(evaluate, {key: item for key, item in payload.items() if key != 'length_m'}, 'missing_field')

    def test_required_and_unknown_fields(self):
        for evaluate, payload, _ in self.CASES:
            for field in payload:
                with self.subTest(field=field):
                    self.refused(evaluate, {key: item for key, item in payload.items() if key != field}, 'missing_field')
                    self.refused(evaluate, {**payload, field: None}, 'missing_field')
            for field in ('gauge', 'AWG', 'applied', '', 'x' * 60):
                self.refused(evaluate, {**payload, field: 1}, 'unknown_field')
                self.refused(evaluate, {**payload, field: None}, 'unknown_field')
            self.refused(evaluate, {**payload, 1: 2})
            self.refused(evaluate, {**payload, 'x' * 100: 2})

    def test_a_minimum_above_the_nominal_impedance(self):
        self.refused(ca.evaluate_speaker_run, {**SPEAKER, 'min_impedance_ohm': 8.1}, 'invalid_argument')
        self.assertEqual(speaker(min_impedance_ohm=8)['loss_db_min'], speaker()['loss_db_nominal'])

    def test_choices(self):
        for which, fields in ((0, ('conductor', 'routing', 'jacket_rating')), (1, ('topology', 'parallel_ac_exposure'))):
            evaluate, payload, _ = self.CASES[which]
            for field in fields:
                for odd in ('silver', 'COPPER', 'CL2', 'None', 'XLR', ['none'], {'none': 1}):
                    with self.subTest(field=field, odd=odd):
                        self.refused(evaluate, {**payload, field: odd}, 'invalid_argument')

    def test_what_is_no_object(self):
        endless = {}
        endless['awg'] = endless
        for evaluate, *_ in self.CASES:
            for odd in (*JUNK, {}, endless):
                with self.subTest(odd=str(odd)[:20]):
                    self.refused(evaluate, odd)

    def test_payloads_that_are_too_large(self):
        for evaluate, payload, _ in self.CASES:
            for odd in ('x' * (1024 * 1024 + 1), [0] * 5000, ['\u20ac' * 8000] * 30, 2 ** 65):
                with self.subTest(kind=type(odd).__name__):
                    self.refused(evaluate, {**payload, 'length_m': odd}, 'too_large')


class AuditTests(unittest.TestCase):
    def fails(self, payload):
        audit = ca.audit_cabling_plan(payload)
        self.assertIs(audit['ok'], False)
        self.assertEqual(audit['status'], 'fail')
        self.assertTrue(audit['violations'])
        self.assertIs(audit['applied'], False)
        self.assertIs(audit['live_sound_changed'], False)
        self.assertEqual([check['name'] for check in audit['checks']], ['structure', 'read_only', 'figures', 'verdict'])
        json.dumps(audit, allow_nan=False)
        return audit

    def failed_check(self, payload, name):
        audit = self.fails(payload)
        self.assertEqual(next(check['status'] for check in audit['checks'] if check['name'] == name), 'fail')
        return audit

    def test_genuine_results_pass_also_after_json(self):
        for index, (kind, _) in enumerate(PAYLOADS):
            honest = plan(index)
            whole = json.loads(json.dumps(honest), parse_float=lambda text: int(float(text)) if float(text).is_integer()
                               else float(text))   # a JSON writer that turns 60.0 into 60
            normalised = {'inputs': honest['result']['inputs'], 'result': honest['result']}
            for payload in (honest, json.loads(json.dumps(honest)), whole, normalised):
                with self.subTest(index=index):
                    audit = ca.audit_cabling_plan(payload)
                    self.assertTrue(audit['ok'], audit['violations'])
                    self.assertEqual((audit['kind'], audit['audited_kind']), ('audit', kind))
                    self.assertEqual(audit['recomputed_severity'], honest['result']['severity'])
                    self.assertEqual(audit['recomputed_verdict'], honest['result']['verdict'])
                    risks = honest['result']['violations'] + honest['result']['warnings']
                    self.assertEqual(audit['warnings'], [f'Stated risk: {text}' for text in risks])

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
                        self.assertIs(ca.audit_cabling_plan(forged)['ok'], False)

    def test_tampered_figures(self):
        for index, changes in ((1, {'round_trip_resistance_ohm': 0.1, 'loss_db_min': 0.2, 'recommended_copper_awg': 16,
                                    'damping_factor_speaker': 200.0, 'cable_loss_w': None,
                                    'recommended_awg_meets_limits': 1}),
                               (6, {'hum_risk': 'low', 'attenuation_20khz_db': 0.0, 'corner_hz': 1.0, 'balanced': True,
                                    'total_capacitance_pf': 1.0})):
            for field, value in changes.items():
                with self.subTest(field=field):
                    forged = plan(index)
                    forged['result'][field] = value
                    self.failed_check(forged, 'figures')

    def test_tampered_verdicts(self):
        for index in (1, 6):
            for change in ({'severity': 'ok'}, {'severity': 'warn'}, {'verdict': 'suitable'}, {'ok': True}, {'ok': 0},
                           {'status': 'pass'}, {'flags': []}, {'violations': []}, {'recommendations': []},
                           {'warnings': ['none']}, {'checks': []}):
                with self.subTest(index=index, change=change):
                    forged = plan(index)
                    forged['result'].update(change)
                    self.failed_check(forged, 'verdict')
        forged = plan(1)
        forged['result']['severity'] = 'ok'
        self.assertTrue(any('does not state' in text for text in self.fails(forged)['violations']))
        forged = plan(0)
        forged['result']['flags'].append('cca_conductor')   # a trouble that is not there is no better
        self.failed_check(forged, 'verdict')

    def test_a_result_for_other_inputs(self):
        self.fails({'inputs': PAYLOADS[0][1], 'result': plan(1)['result']})
        self.fails({'inputs': PAYLOADS[5][1], 'result': plan(0)['result']})
        self.fails({'inputs': {}, 'result': plan(0)['result']})
        self.failed_check({'inputs': {**SPEAKER, 'length_m': 10.5}, 'result': plan(0)['result']}, 'structure')

    def test_unknown_fields(self):
        for value in (None, 1, False):
            forged = plan(0)
            forged['result']['extra'] = value
            self.failed_check(forged, 'structure')
        for extra in ({'extra': 1}, {'extra': None}, {'applied': 0}, {'applied': False}, {'applied': True}):
            with self.subTest(extra=extra):
                self.failed_check({**plan(0), **extra}, 'structure')

    def test_flags_must_be_false_everywhere(self):
        for index in (0, 5):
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
        for index, fields in ((0, SPEAKER), (5, SIGNAL)):
            for field in fields:
                for odd in (*NOT_NUMBERS, *JUNK):
                    if odd == fields[field]:
                        continue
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
        large = ['\u20ac' * 8000] * 30        # over 1 MiB as JSON, but each text is short enough
        for junk in (*JUNK, {}, endless, {'inputs': honest['inputs']}, {'result': result},
                     {**honest, 'result': [0] * 5000}, {**honest, 'inputs': [0] * 5000},
                     {**honest, 'result': {**result, 'kind': 'audit'}},
                     {**honest, 'result': {**result, 'kind': ['speaker_run']}},
                     {**honest, 'result': {**result, 'safety_note': 'x' * (1024 * 1024 + 1)}},
                     {**honest, 'result': {**result, 'warnings': large}}, {**honest, 'inputs': {'awg': large}},
                     *({**honest, 'result': odd} for odd in JUNK), *({**honest, 'inputs': odd} for odd in JUNK)):
            with self.subTest(junk=str(junk)[:60]):
                self.fails(junk)

    def test_junk_in_every_field_never_raises(self):
        for index in (1, 6):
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
        forged = plan(1)
        for field, value in forged['result'].items():
            if type(value) is float:
                forged['result'][field] = value + 1
        audit = self.failed_check(forged, 'figures')
        self.assertTrue(any('more differences' in text for text in audit['violations']))


class DocumentationTests(unittest.TestCase):
    TEXT = PAGE.read_text(encoding='utf-8')

    def test_the_examples_print_what_the_page_shows(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), self.TEXT.count('```python'))
        self.assertGreaterEqual(len(examples), 6)
        for code, shown in examples:
            with self.subTest(code=code[:200]), contextlib.redirect_stdout(io.StringIO()) as printed:
                exec(compile(code, str(PAGE), 'exec'), {})
            self.assertEqual(printed.getvalue(), shown)

    def test_every_name_is_described(self):
        names = {*SPEAKER_FIELDS, *SIGNAL_FIELDS, *FLAGS, *VERDICTS, *VERDICTS.values(), *STATUS.values(), 'skipped',
                 *ca.CONDUCTORS, *ca.ROUTINGS, *ca.JACKET_RATINGS, *ca.TOPOLOGIES, *ca.AC_EXPOSURES, *ca.HUM_RISKS,
                 *ca.AUDIT_CHECKS, 'invalid_argument', 'unknown_field', 'missing_field', 'too_large',
                 'CablingAdvisorError'}
        for index in range(len(PAYLOADS)):
            report = plan(index)
            for result in (report['result'], ca.audit_cabling_plan(report)):
                names |= {*result, result['kind'], *(check['name'] for check in result['checks']), *result['checks'][0]}
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', self.TEXT)
        for name in ('evaluate_speaker_run', 'evaluate_interconnect_run', 'audit_cabling_plan'):
            self.assertIn(f'`{name}(payload)`', self.TEXT)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count('cabling_advisor.py'), 1)


if __name__ == '__main__':
    unittest.main()
