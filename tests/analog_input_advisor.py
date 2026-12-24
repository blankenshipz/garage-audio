"""The analog input advisor: phono stage, ADC headroom, hum risk, audit and its page.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/analog_input_advisor.py.
"""
import ast
import copy
import inspect
import json
import math
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import analog_input_advisor as ai

PAGE = ROOT / 'docs/analog-input-advisor.md'
MODULE = ROOT / 'garage_audio/analog_input_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, 10 ** 400, -10 ** 400)
NOT_FLAGS = (0, 1, 0.0, 1.0, 'yes', 'true', '', [], [True], {})
NOT_CHOICES = ('', 'other', 'MM', 1, 0, True, False, 1.5, ['mm'], {}, {'mm': 1}, NAN)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, -INF, True, False, (), set(), object(), b'bytes', {},
        {1: 2}, {None: None}, 10 ** 400, 1j, len, ValueError('x'))

# Typed in here on their own.
DBU_VRMS = math.sqrt(0.6)
CONSUMER, PRO = 0.3162, 1.228
PHONO_LIMITS = {'output_mv_at_5cms': (0.01, 50), 'coil_impedance_ohm': (0.1, 5000), 'recommended_load_pf': (1, 2000),
                'tonearm_cable_pf': (0, 2000), 'preamp_input_pf': (0, 2000), 'preamp_gain_db': (0, 100),
                'preamp_overload_mv_1khz': (0.01, 10000)}
ADC_LIMITS = {'source_nominal_vrms': (0.0001, 100), 'source_peak_crest_db': (0, 40), 'adc_max_input_dbu': (-20, 40),
              'adc_dynamic_range_db': (40, 150), 'input_pad_db': (0, 120), 'preamp_gain_db': (-60, 120),
              'target_nominal_dbfs': (-40, -6)}
HUM_LIMITS = {'cable_length_m': (0.01, 200)}
AUDIT_CHECKS = ['structure', 'phono', 'adc', 'hum', 'subsonic_filter']

PHONO = {'cartridge_type': 'mm', 'output_mv_at_5cms': 4.0, 'recommended_load_pf': [100, 300], 'preamp_gain_db': 38,
         'preamp_overload_mv_1khz': 50.0}
MC = {'cartridge_type': 'mc_low', 'output_mv_at_5cms': 0.4, 'coil_impedance_ohm': 6}
ADC = {'source_standard': 'consumer_minus10dbv'}
HUM = {'connection_type': 'unbalanced_rca', 'cable_length_m': 1.0, 'separate_ac_outlets': False}
PLAN = {'phono': PHONO, 'adc': ADC, 'hum': HUM, 'has_subsonic_filter': True}
RUNS = (
    (ai.plan_phono_stage, PHONO), (ai.plan_phono_stage, MC),
    (ai.plan_phono_stage, {**PHONO, 'recommended_load_pf': 400, 'preamp_gain_db': 50, 'has_ported_sub': True,
                           'preamp_overload_mv_1khz': 10}),
    (ai.evaluate_adc_headroom, ADC), (ai.evaluate_adc_headroom, {'source_standard': 'pro_plus4dbu'}),
    (ai.evaluate_adc_headroom, {'source_nominal_vrms': 0.004}),
    (ai.evaluate_ground_loop_and_hum, HUM),
    (ai.evaluate_ground_loop_and_hum, {**HUM, 'cable_length_m': 9, 'separate_ac_outlets': True, 'is_phono_run': True,
                                       'near_shop_emi': True, 'mains_hz': 50}),
    (ai.audit_analog_input_plan, PLAN),
    (ai.audit_analog_input_plan, {'phono': {**PHONO, 'has_ported_sub': True}, 'adc': {'source_nominal_vrms': NAN}}),
    (ai.audit_analog_input_plan, None),
)


def without(spec, *names):
    return {key: item for key, item in spec.items() if key not in names}


def phono(**changes):
    return ai.plan_phono_stage({**PHONO, **changes})


def mc(**changes):
    return ai.plan_phono_stage({**MC, **changes})


def adc(**changes):
    spec = {**ADC, **changes}
    if 'source_nominal_vrms' in changes:
        del spec['source_standard']
    return ai.evaluate_adc_headroom(spec)


def adc_at(nominal, crest=18, **changes):
    """A source of 1 Vrms and the ADC range that gives this nominal level."""
    return adc(source_nominal_vrms=1.0, source_peak_crest_db=crest,
               adc_max_input_dbu=20 * math.log10(1 / DBU_VRMS) - nominal, **changes)


def hum(**changes):
    return ai.evaluate_ground_loop_and_hum({**HUM, **changes})


def audit(**changes):
    return ai.audit_analog_input_plan({**PLAN, **changes})


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def status(report, name):
    return check(report, name)['status']


def dicts(value):
    if isinstance(value, dict):
        yield value
    for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from dicts(item)


class Case(unittest.TestCase):
    def refused(self, call, *args, code='invalid_argument', **kwargs):
        with self.assertRaises(ai.AnalogInputAdvisorError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.message

    def near(self, value, expected):
        self.assertAlmostEqual(value, expected, delta=1.01e-6)

    def refuses_each(self, call, name, values):
        for value in values:
            with self.subTest(name=name, value=repr(value)[:40]):
                code = 'too_large' if type(value) is int and value.bit_length() > 64 else 'invalid_argument'
                self.assertIn(name, self.refused(call, code=code, **{name: value}))

    def keeps_limits(self, call, name, limits):
        low, high = limits[name]
        for value in (low, high):
            with self.subTest(name=name, value=value):
                self.assertEqual(call(**{name: value})['inputs'][name], value)
        self.refuses_each(call, name, (low - 0.001, high + 0.001, *NOT_NUMBERS))

    def missing(self, function, spec, names):
        for name in names:
            for bad in (without(spec, name), {**spec, name: None}):
                with self.subTest(name=name, given=name in bad):
                    self.assertIn(name, self.refused(function, bad, code='missing_field'))


class PhonoGainTests(Case):
    def test_mm_to_consumer(self):
        self.near(phono()['ideal_gain_db'], 20 * math.log10(0.3162 / 0.004))
        self.assertAlmostEqual(phono()['ideal_gain_db'], 37.96, places=2)

    def test_low_output_mc_to_consumer(self):
        self.assertAlmostEqual(mc()['ideal_gain_db'], 57.96, places=2)

    def test_a_tenth_of_the_output_needs_20_db_more(self):
        self.near(mc()['ideal_gain_db'] - phono()['ideal_gain_db'], 20)

    def test_pro_needs_11_8_db_more(self):
        more = phono(target_line_standard='pro_plus4dbu')['ideal_gain_db'] - phono()['ideal_gain_db']
        self.assertAlmostEqual(more, 20 * math.log10(PRO / CONSUMER), places=5)
        self.assertAlmostEqual(more, 11.8, places=1)

    def test_the_consumer_target(self):
        report = phono()
        self.assertEqual(report['target_vrms'], CONSUMER)
        self.assertAlmostEqual(report['target_dbv'], -10, places=2)
        self.near(report['target_dbu'], 20 * math.log10(CONSUMER / DBU_VRMS))

    def test_the_pro_target(self):
        report = phono(target_line_standard='pro_plus4dbu')
        self.assertEqual(report['target_vrms'], PRO)
        self.assertAlmostEqual(report['target_dbu'], 4, places=2)

    def test_the_nominal_output(self):
        report = phono(preamp_gain_db=40)
        self.near(report['nominal_output_vrms'], 0.4)
        self.near(report['nominal_output_dbv'], 20 * math.log10(0.4))
        self.near(report['nominal_output_dbu'], 20 * math.log10(0.4 / DBU_VRMS))

    def test_the_deviation(self):
        self.near(phono(preamp_gain_db=40)['gain_deviation_db'], 40 - 20 * math.log10(CONSUMER / 0.004))

    def test_no_gain_is_skipped(self):
        report = phono(preamp_gain_db=None)
        self.assertEqual(status(report, 'gain'), 'skipped')
        for name in ('nominal_output_vrms', 'nominal_output_dbu', 'nominal_output_dbv', 'gain_deviation_db'):
            self.assertIsNone(report[name])

    def test_exactly_6_db_off_passes(self):
        ideal = 20 * math.log10(CONSUMER / 0.004)
        for gain in (ideal - 6, ideal + 6):
            self.assertEqual(status(phono(preamp_gain_db=gain), 'gain'), 'pass')

    def test_more_than_6_db_off_warns(self):
        ideal = 20 * math.log10(CONSUMER / 0.004)
        for gain, word in ((ideal - 6.00001, 'below'), (ideal + 6.00001, 'above')):
            report = phono(preamp_gain_db=gain)
            self.assertEqual((status(report, 'gain'), report['status']), ('warn', 'warn'))
            self.assertIn(f'6.01 dB {word}', check(report, 'gain')['message'])

    def test_no_gain_at_all_is_a_number(self):
        self.near(phono(preamp_gain_db=0)['nominal_output_vrms'], 0.004)


class PhonoOverloadTests(Case):
    def at(self, margin):
        return phono(preamp_overload_mv_1khz=4 * 10 ** (margin / 20))

    def test_the_margin(self):
        self.near(phono()['overload_margin_db'], 20 * math.log10(12.5))

    def test_exactly_18_db_passes(self):
        self.assertEqual(status(self.at(18), 'overload_margin'), 'pass')

    def test_just_below_18_db_warns(self):
        report = self.at(17.99999)
        self.assertEqual((status(report, 'overload_margin'), report['ok']), ('warn', True))
        self.assertIn('17.99 dB', check(report, 'overload_margin')['message'])

    def test_exactly_12_db_warns(self):
        self.assertEqual(status(self.at(12), 'overload_margin'), 'warn')

    def test_just_below_12_db_fails(self):
        report = self.at(11.99999)
        self.assertEqual((status(report, 'overload_margin'), report['status'], report['ok']), ('fail', 'fail', False))

    def test_an_overload_below_the_output(self):
        report = phono(preamp_overload_mv_1khz=2)
        self.assertLess(report['overload_margin_db'], 0)
        self.assertEqual(report['status'], 'fail')

    def test_no_overload_is_skipped(self):
        report = phono(preamp_overload_mv_1khz=None)
        self.assertEqual((status(report, 'overload_margin'), report['overload_margin_db']), ('skipped', None))


class PhonoLoadTests(Case):
    def test_the_defaults_add_to_200_pf(self):
        self.assertEqual(phono()['total_capacitance_pf'], 200)

    def test_the_sum(self):
        self.assertEqual(phono(tonearm_cable_pf=150, preamp_input_pf=47)['total_capacitance_pf'], 197)

    def test_the_ends_of_the_range_pass(self):
        for cable in (0, 200):
            self.assertEqual(status(phono(tonearm_cable_pf=cable), 'capacitive_load'), 'pass')

    def test_outside_of_the_range_warns(self):
        for cable, preamp, word in ((0, 99.9, 'below'), (200.1, 100, 'above')):
            report = phono(tonearm_cable_pf=cable, preamp_input_pf=preamp)
            self.assertEqual((status(report, 'capacitive_load'), report['status']), ('warn', 'warn'))
            self.assertIn(word, check(report, 'capacitive_load')['message'])

    def test_one_number_allows_25_percent(self):
        report = phono(recommended_load_pf=200)
        self.assertEqual((report['recommended_min_pf'], report['recommended_max_pf']), (150, 250))
        for cable, expected in ((50, 'pass'), (150, 'pass'), (49.9, 'warn'), (150.1, 'warn')):
            with self.subTest(cable=cable):
                self.assertEqual(status(phono(recommended_load_pf=200, tonearm_cable_pf=cable), 'capacitive_load'),
                                 expected)

    def test_a_range_of_one_value(self):
        self.assertEqual(status(phono(recommended_load_pf=[200, 200]), 'capacitive_load'), 'pass')

    def test_a_tuple_is_a_range(self):
        self.assertEqual(phono(recommended_load_pf=(100, 300)), phono())

    def test_no_recommendation_is_noted(self):
        report = phono(recommended_load_pf=None)
        self.assertEqual((status(report, 'capacitive_load'), report['status']), ('skipped', 'pass'))
        self.assertIn('200 pF', check(report, 'capacitive_load')['message'])
        self.assertTrue(any('Look up the recommended load' in text for text in report['recommendations']))

    def test_capacitance_is_not_judged_for_mc(self):
        for cartridge in ('mc_low', 'mc_high'):
            report = mc(cartridge_type=cartridge, recommended_load_pf=[1, 2])
            self.assertEqual((status(report, 'capacitive_load'), report['total_capacitance_pf']), ('skipped', None))

    def test_47k_for_mm_and_high_output_mc(self):
        for cartridge in ('mm', 'mc_high'):
            self.assertEqual(phono(cartridge_type=cartridge, coil_impedance_ohm=100)['recommended_load_ohm'], 47000)

    def test_low_output_mc_loads(self):
        for coil, load in ((0.1, 100), (6, 100), (10, 100), (10.01, 110), (12.3, 130), (40, 400), (5000, 50000)):
            with self.subTest(coil=coil):
                report = mc(coil_impedance_ohm=coil)
                self.assertEqual((report['recommended_load_ohm'], report['status']), (load, 'pass'))
                self.assertGreaterEqual(load, 10 * coil)

    def test_an_unknown_coil_warns(self):
        report = mc(coil_impedance_ohm=None)
        self.assertEqual((report['recommended_load_ohm'], status(report, 'resistive_load')), (100, 'warn'))

    def test_an_unknown_coil_does_not_matter_for_mm(self):
        self.assertEqual(status(phono(), 'resistive_load'), 'pass')


class PhonoFilterTests(Case):
    def test_always_recommended(self):
        report = phono()
        self.assertEqual((report['subsonic_filter_hz'], report['subsonic_filter_priority']), ([18, 20], 'recommended'))
        self.assertEqual(report['status'], 'pass')
        self.assertTrue(any('18 to 20 Hz' in text for text in report['recommendations']))

    def test_a_ported_sub_without_a_filter_warns(self):
        for stated in (None, False):
            report = phono(has_ported_sub=True, has_subsonic_filter=stated)
            self.assertEqual((status(report, 'subsonic_filter'), report['status']), ('warn', 'warn'))
            self.assertEqual(report['subsonic_filter_priority'], 'critical')
            self.assertIn('excursion', report['warnings'][0])

    def test_a_ported_sub_with_a_filter_passes(self):
        self.assertEqual(phono(has_ported_sub=True, has_subsonic_filter=True)['status'], 'pass')


class PhonoInputTests(Case):
    def test_defaults(self):
        inputs = ai.plan_phono_stage({'cartridge_type': 'mm', 'output_mv_at_5cms': 5})['inputs']
        self.assertEqual(inputs, {
            'cartridge_type': 'mm', 'output_mv_at_5cms': 5, 'target_line_standard': 'consumer_minus10dbv',
            'coil_impedance_ohm': None, 'recommended_load_pf': None, 'tonearm_cable_pf': 100, 'preamp_input_pf': 100,
            'preamp_gain_db': None, 'preamp_overload_mv_1khz': None, 'has_ported_sub': False,
            'has_subsonic_filter': None})

    def test_missing_fields(self):
        self.missing(ai.plan_phono_stage, PHONO, ('cartridge_type', 'output_mv_at_5cms'))

    def test_bad_cartridge(self):
        self.refuses_each(phono, 'cartridge_type', NOT_CHOICES)

    def test_bad_target(self):
        self.refuses_each(phono, 'target_line_standard', (*NOT_CHOICES, 'aux_1vrms'))

    def test_output(self):
        self.keeps_limits(phono, 'output_mv_at_5cms', PHONO_LIMITS)
        self.refuses_each(phono, 'output_mv_at_5cms', (0, -4))

    def test_coil(self):
        self.keeps_limits(phono, 'coil_impedance_ohm', PHONO_LIMITS)
        self.refuses_each(phono, 'coil_impedance_ohm', (0, -6))

    def test_cable_capacitance(self):
        self.keeps_limits(phono, 'tonearm_cable_pf', PHONO_LIMITS)

    def test_preamp_capacitance(self):
        self.keeps_limits(phono, 'preamp_input_pf', PHONO_LIMITS)

    def test_gain(self):
        self.keeps_limits(phono, 'preamp_gain_db', PHONO_LIMITS)

    def test_overload(self):
        self.keeps_limits(phono, 'preamp_overload_mv_1khz', PHONO_LIMITS)
        self.refuses_each(phono, 'preamp_overload_mv_1khz', (0, -50))

    def test_recommended_load(self):
        for value in (1, 2000, [1, 2000]):
            self.assertEqual(phono(recommended_load_pf=value)['inputs']['recommended_load_pf'], value)
        self.refuses_each(phono, 'recommended_load_pf',
                          (0, -1, 2001, NAN, INF, True, '200', '', {}, [], [100], [1, 2, 3], [300, 100], [0, 100],
                           [100, 2001], [True, 100], [100, NAN], [None, 100], ['100', 200], [[100], 200]))

    def test_flags(self):
        for name in ('has_ported_sub', 'has_subsonic_filter'):
            self.refuses_each(phono, name, NOT_FLAGS)


class AdcLevelTests(Case):
    def test_the_presets(self):
        for name, vrms in (('consumer_minus10dbv', 0.3162), ('pro_plus4dbu', 1.228), ('aux_1vrms', 1),
                           ('aux_2vrms', 2)):
            with self.subTest(name=name):
                report = adc(source_standard=name)
                self.assertEqual(report['source_vrms'], vrms)
                self.near(report['source_dbu'], 20 * math.log10(vrms / DBU_VRMS))

    def test_a_preset_equals_its_voltage(self):
        self.assertEqual(without(adc(), 'inputs'), without(adc(source_nominal_vrms=0.3162), 'inputs'))

    def test_0_dbu(self):
        self.near(adc(source_nominal_vrms=0.7745966692414834)['source_dbu'], 0)

    def test_consumer_into_the_default_adc(self):
        report, source = adc(), 20 * math.log10(CONSUMER / DBU_VRMS)
        self.near(report['nominal_dbfs'], source - 18)
        self.near(report['peak_dbfs'], source)
        self.near(report['headroom_db'], -source)
        self.near(report['estimated_snr_db'], 110 + source - 18)
        self.assertEqual(report['status'], 'pass')

    def test_pro_into_the_default_adc_clips(self):
        self.assertEqual(adc(source_standard='pro_plus4dbu')['status'], 'fail')

    def test_gain_and_pad(self):
        self.near(adc(preamp_gain_db=12, input_pad_db=5)['effective_input_dbu'],
                  20 * math.log10(CONSUMER / DBU_VRMS) + 7)

    def test_the_adc_range(self):
        self.near(adc(adc_max_input_dbu=10)['nominal_dbfs'] - adc(adc_max_input_dbu=20)['nominal_dbfs'], 10)

    def test_the_snr_is_never_negative(self):
        report = adc(source_nominal_vrms=0.0001, adc_max_input_dbu=40, adc_dynamic_range_db=40)
        self.assertEqual(report['estimated_snr_db'], 0)


class AdcVerdictTests(Case):
    def test_peak_of_exactly_minus_1_warns(self):
        report = adc_at(-19)
        self.assertEqual((report['peak_dbfs'], status(report, 'clip_risk')), (-1, 'warn'))

    def test_peak_just_above_minus_1_fails(self):
        report = adc_at(-18.99999)
        self.assertEqual((status(report, 'clip_risk'), report['ok']), ('fail', False))
        self.assertIn('-0.99 dBFS', check(report, 'clip_risk')['message'])

    def test_peak_of_exactly_minus_3_passes(self):
        report = adc_at(-21)
        self.assertEqual((report['peak_dbfs'], report['status']), (-3, 'pass'))

    def test_peak_just_above_minus_3_warns(self):
        self.assertEqual(status(adc_at(-20.99999), 'clip_risk'), 'warn')

    def test_nominal_of_exactly_minus_30_passes(self):
        self.assertEqual(adc_at(-30)['status'], 'pass')

    def test_nominal_just_below_minus_30_warns(self):
        report = adc_at(-30.00001)
        self.assertEqual((status(report, 'nominal_level'), report['status']), ('warn', 'warn'))
        self.assertIn('-30.01 dBFS', check(report, 'nominal_level')['message'])

    def test_too_low_and_clipping_at_once(self):
        report = adc_at(-31, crest=35)
        self.assertEqual((status(report, 'clip_risk'), status(report, 'nominal_level')), ('fail', 'warn'))

    def test_verdict_equals_status(self):
        for nominal in (-10, -20, -25):
            self.assertEqual(adc_at(nominal)['verdict'], adc_at(nominal)['status'])


class AdcTrimTests(Case):
    def test_the_change_to_the_target(self):
        self.near(adc_at(-25)['change_to_target_db'], 7)
        self.near(adc_at(-25, target_nominal_dbfs=-20)['change_to_target_db'], 5)

    def test_the_target_is_reached_if_the_peaks_allow_it(self):
        report = adc_at(-25, crest=12)
        self.assertEqual((report['recommended_change_db'], report['target_limited_by_peaks']), (7, False))

    def test_the_default_target_would_clip_and_is_limited(self):
        report = adc_at(-25)
        self.assertEqual((report['recommended_change_db'], report['target_limited_by_peaks']), (4, True))

    def test_a_crest_of_15_is_just_not_limited(self):
        self.assertFalse(adc_at(-25, crest=15)['target_limited_by_peaks'])
        self.assertTrue(adc_at(-25, crest=15.01)['target_limited_by_peaks'])

    def test_too_loud_engages_a_pad(self):
        report = adc_at(-11)
        self.assertEqual(report['adjustments'], [{'control': 'pad', 'change_db': 10}])
        self.assertEqual((report['recommended_preamp_gain_db'], report['recommended_input_pad_db']), (0, 10))

    def test_too_loud_lowers_the_gain_first(self):
        report = adc_at(-11, preamp_gain_db=0)
        louder = adc(source_nominal_vrms=1.0, preamp_gain_db=6,
                     adc_max_input_dbu=20 * math.log10(1 / DBU_VRMS) + 17)
        self.assertEqual(report['nominal_dbfs'], louder['nominal_dbfs'])
        self.assertEqual(louder['adjustments'], [{'control': 'gain', 'change_db': -6}, {'control': 'pad',
                                                                                       'change_db': 4}])

    def test_enough_gain_needs_no_pad(self):
        report = adc(source_nominal_vrms=1.0, preamp_gain_db=20, adc_max_input_dbu=20 * math.log10(1 / DBU_VRMS) + 31)
        self.assertEqual(report['adjustments'], [{'control': 'gain', 'change_db': -10}])

    def test_too_quiet_raises_the_gain(self):
        report = adc_at(-35)
        self.assertEqual(report['adjustments'], [{'control': 'gain', 'change_db': 14}])
        self.assertIn('Raise the preamp gain by 14.0 dB', report['recommendations'][0])

    def test_too_quiet_removes_the_pad_first(self):
        report = adc(source_nominal_vrms=1.0, input_pad_db=10, adc_max_input_dbu=20 * math.log10(1 / DBU_VRMS) + 30)
        self.assertEqual(report['nominal_dbfs'], -40)
        self.assertEqual(report['adjustments'], [{'control': 'pad', 'change_db': -10}, {'control': 'gain',
                                                                                       'change_db': 9}])

    def test_nothing_to_do(self):
        report = adc_at(-21)
        self.assertEqual((report['recommended_change_db'], report['adjustments'], report['recommendations']),
                         (0, [], []))

    def test_a_small_change_of_a_good_level_is_no_advice(self):
        self.assertEqual(adc_at(-21.9)['recommendations'], [])
        self.assertEqual(len(adc_at(-22)['recommendations']), 1)

    def test_a_low_level_that_the_peaks_need(self):
        report = adc_at(-33, crest=30)
        self.assertEqual((report['status'], report['adjustments']), ('warn', []))
        self.assertIn('Keep the level', report['recommendations'][0])

    def test_following_the_advice_never_leaves_a_clip_warning(self):
        for vrms in (0.0001, 0.004, 0.3162, 1.228, 7.77, 100):
            for crest in (0, 10, 18, 40):
                for maximum in (-20, 5.3, 40):
                    for gain, pad in ((0, 0), (23.45, 0), (0, 13.37), (-60, 0), (12, 7)):
                        spec = {'source_nominal_vrms': vrms, 'source_peak_crest_db': crest,
                                'adc_max_input_dbu': maximum, 'preamp_gain_db': gain, 'input_pad_db': pad}
                        report = ai.evaluate_adc_headroom(spec)
                        if report['recommended_preamp_gain_db'] > 120:
                            continue
                        again = ai.evaluate_adc_headroom({
                            **spec, 'preamp_gain_db': report['recommended_preamp_gain_db'],
                            'input_pad_db': report['recommended_input_pad_db']})
                        with self.subTest(spec=spec):
                            self.assertEqual(status(again, 'clip_risk'), 'pass')
                            self.assertLess(abs(again['recommended_change_db']), 0.11)


class AdcInputTests(Case):
    def test_defaults(self):
        self.assertEqual(adc()['inputs'], {
            'source_nominal_vrms': None, 'source_standard': 'consumer_minus10dbv', 'source_peak_crest_db': 18,
            'adc_max_input_dbu': 18, 'adc_dynamic_range_db': 110, 'input_pad_db': 0, 'preamp_gain_db': 0,
            'target_nominal_dbfs': -18})

    def test_one_source_is_required(self):
        for spec in ({}, {'source_standard': None}, {'source_nominal_vrms': None, 'input_pad_db': 1}):
            self.assertIn('source_standard', self.refused(ai.evaluate_adc_headroom, spec, code='missing_field'))

    def test_two_sources_are_refused(self):
        self.assertIn('not both', self.refused(ai.evaluate_adc_headroom, {**ADC, 'source_nominal_vrms': 1}))

    def test_bad_standard(self):
        self.refuses_each(adc, 'source_standard', NOT_CHOICES)

    def test_source_voltage(self):
        self.keeps_limits(adc, 'source_nominal_vrms', ADC_LIMITS)
        self.refuses_each(adc, 'source_nominal_vrms', (0, -1))

    def test_crest(self):
        self.keeps_limits(adc, 'source_peak_crest_db', ADC_LIMITS)

    def test_adc_maximum(self):
        self.keeps_limits(adc, 'adc_max_input_dbu', ADC_LIMITS)

    def test_dynamic_range(self):
        self.keeps_limits(adc, 'adc_dynamic_range_db', ADC_LIMITS)
        self.refuses_each(adc, 'adc_dynamic_range_db', (0, -110))

    def test_pad(self):
        self.keeps_limits(adc, 'input_pad_db', ADC_LIMITS)

    def test_gain(self):
        self.keeps_limits(adc, 'preamp_gain_db', ADC_LIMITS)

    def test_target(self):
        self.keeps_limits(adc, 'target_nominal_dbfs', ADC_LIMITS)
        self.refuses_each(adc, 'target_nominal_dbfs', (0, 18))


class HumTests(Case):
    def test_a_short_unbalanced_cable_is_low(self):
        report = hum()
        self.assertEqual((report['risk_score'], report['verdict'], report['status']), (2, 'low', 'pass'))

    def test_a_balanced_cable_scores_0(self):
        for connection in ('balanced_trs', 'balanced_xlr'):
            report = hum(connection_type=connection)
            self.assertEqual((report['risk_score'], report['score_factors']), (0, []))

    def test_the_length_limits(self):
        for length, points in ((3, 0), (3.001, 1), (7, 1), (7.001, 2), (200, 2)):
            with self.subTest(length=length):
                self.assertEqual(hum(cable_length_m=length)['risk_score'], 2 + points)

    def test_separate_outlets(self):
        self.assertEqual(hum(separate_ac_outlets=True)['risk_score'], 4)

    def test_shop_emi(self):
        self.assertEqual(hum(near_shop_emi=True)['risk_score'], 4)

    def test_a_phono_run_without_a_ground_wire(self):
        for wire, score in ((True, 2), (False, 4), (None, 4)):
            self.assertEqual(hum(is_phono_run=True, has_phono_ground_wire=wire)['risk_score'], score)

    def test_the_ground_wire_does_not_matter_for_line_level(self):
        self.assertEqual(hum(has_phono_ground_wire=False)['risk_score'], 2)

    def test_the_verdict_limits(self):
        cases = (({}, 2, 'low', 'pass'), ({'cable_length_m': 4}, 3, 'moderate', 'warn'),
                 ({'cable_length_m': 4, 'near_shop_emi': True}, 5, 'moderate', 'warn'),
                 ({'cable_length_m': 8, 'near_shop_emi': True}, 6, 'high', 'fail'))
        for changes, score, verdict, level in cases:
            with self.subTest(score=score):
                report = hum(**changes)
                self.assertEqual((report['risk_score'], report['verdict'], report['status'], report['ok']),
                                 (score, verdict, level, level != 'fail'))

    def test_the_worst_case(self):
        report = hum(cable_length_m=8, near_shop_emi=True, separate_ac_outlets=True, is_phono_run=True)
        self.assertEqual(report['risk_score'], 10)
        self.assertEqual(sum(item['points'] for item in report['score_factors']), 10)

    def test_the_frequencies(self):
        for mains, harmonics in ((60, [120, 180]), (50, [100, 150])):
            report = hum(mains_hz=mains)
            self.assertEqual((report['hum_fundamental_hz'], report['hum_harmonics_hz']), (mains, harmonics))

    def mitigated(self, text, **changes):
        report = hum(**changes)
        self.assertEqual(report['mitigations'], report['recommendations'])
        return any(text in item for item in report['mitigations'])

    def test_star_grounding(self):
        self.assertTrue(self.mitigated('star grounding', separate_ac_outlets=True))
        self.assertFalse(self.mitigated('star grounding'))

    def test_a_short_phono_cable(self):
        for length, phono_run, expected in ((1.5, True, True), (1.49, True, False), (5, False, False)):
            self.assertEqual(self.mitigated('1.5 m', cable_length_m=length, is_phono_run=phono_run), expected)

    def test_isolation_for_long_unbalanced_runs(self):
        self.assertTrue(self.mitigated('ground lift', cable_length_m=3.1))
        self.assertFalse(self.mitigated('ground lift', cable_length_m=3))
        self.assertFalse(self.mitigated('ground lift', cable_length_m=9, connection_type='balanced_xlr'))

    def test_the_phono_ground_wire(self):
        self.assertTrue(self.mitigated('ground post', is_phono_run=True))
        self.assertFalse(self.mitigated('ground post', is_phono_run=True, has_phono_ground_wire=True))

    def test_shop_equipment(self):
        self.assertTrue(self.mitigated('dimmers', near_shop_emi=True))
        self.assertFalse(self.mitigated('dimmers'))

    def test_cable_routing_is_always_named(self):
        self.assertTrue(self.mitigated('90 degrees', connection_type='balanced_xlr'))


class HumInputTests(Case):
    def test_defaults(self):
        self.assertEqual(hum()['inputs'], {
            'connection_type': 'unbalanced_rca', 'cable_length_m': 1, 'separate_ac_outlets': False,
            'has_phono_ground_wire': None, 'is_phono_run': False, 'near_shop_emi': False, 'mains_hz': 60})

    def test_missing_fields(self):
        self.missing(ai.evaluate_ground_loop_and_hum, HUM, tuple(HUM))

    def test_bad_connection(self):
        self.refuses_each(hum, 'connection_type', NOT_CHOICES)

    def test_length(self):
        self.keeps_limits(hum, 'cable_length_m', HUM_LIMITS)
        self.refuses_each(hum, 'cable_length_m', (0, -1))

    def test_flags(self):
        for name in ('separate_ac_outlets', 'has_phono_ground_wire', 'is_phono_run', 'near_shop_emi'):
            self.refuses_each(hum, name, NOT_FLAGS)

    def test_mains(self):
        self.refuses_each(hum, 'mains_hz', (*NOT_NUMBERS, 0, -60, 55, 60.0, 50.0, 400))


class SpecTests(Case):
    CALLS = ((ai.plan_phono_stage, PHONO), (ai.evaluate_adc_headroom, ADC), (ai.evaluate_ground_loop_and_hum, HUM))

    def test_not_a_dict(self):
        for function, _ in self.CALLS:
            for bad in (None, [], [1], 'text', 1, 1.5, True, ()):
                with self.subTest(function=function.__name__, bad=bad):
                    self.assertIn('must be an object', self.refused(function, bad))

    def test_an_empty_spec(self):
        for function, _ in self.CALLS:
            self.refused(function, {}, code='missing_field')

    def test_unknown_fields(self):
        for function, spec in self.CALLS:
            for value in (1, None):
                self.assertIn('surprise', self.refused(function, {**spec, 'surprise': value}, code='unknown_field'))

    def test_field_names_that_are_no_short_text(self):
        for function, spec in self.CALLS:
            for key in (1, None, 'x' * 65, 'a\nb', (1,)):
                self.assertIn('field name', self.refused(function, {**spec, key: 1}))

    def test_too_large(self):
        cycle, deep = {}, []
        cycle['again'] = cycle
        for _ in range(5000):
            deep = [deep]
        for function, spec in self.CALLS:
            for bad in (cycle, deep, [0] * 5000, 'x' * 20000, ['x' * 9999] * 200):
                self.refused(function, {**spec, 'surprise': bad}, code='too_large')

    def test_not_plain_json(self):
        class Fake(dict):
            pass
        for function, spec in self.CALLS:
            for bad in (object(), {1}, b'x', Fake(), 1j):
                self.refused(function, {**spec, 'surprise': bad})
            self.refused(function, Fake(spec))

    def test_the_error(self):
        error = ai.AnalogInputAdvisorError('text', 'some_code')
        self.assertIsInstance(error, ValueError)
        self.assertEqual((str(error), error.message, error.code), ('text', 'text', 'some_code'))
        self.assertEqual(ai.error_payload(error), {'code': 'some_code', 'message': 'text'})
        self.assertEqual(ai.AnalogInputAdvisorError('text').code, 'invalid_argument')


class ReportTests(Case):
    def test_nothing_is_ever_applied(self):
        for function, spec in RUNS:
            for item in dicts(function(spec)):
                if 'kind' in item:
                    self.assertIs(item['applied'], False)
                    self.assertIs(item['live_sound_changed'], False)

    def test_ready_for_json(self):
        for function, spec in RUNS:
            report = function(spec)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_the_same_input_gives_the_same_result(self):
        for function, spec in RUNS:
            self.assertEqual(json.dumps(function(spec)), json.dumps(function(copy.deepcopy(spec))))

    def test_the_reported_inputs_give_the_same_result(self):
        for function, spec in RUNS[:8]:
            report = function(spec)
            self.assertEqual(function(report['inputs']), report)

    def test_the_input_is_not_changed(self):
        for function, spec in RUNS:
            before = repr(spec)
            function(spec)
            self.assertEqual(repr(spec), before)

    def test_a_changed_result_does_not_leak_into_the_next(self):
        for function, spec in RUNS:
            first = function(spec)
            before = json.dumps(first)
            for item in dicts(first):
                for value in item.values():
                    if isinstance(value, list):
                        value.append('changed')
            self.assertEqual(json.dumps(function(spec)), before)

    def test_ok_status_and_messages_agree(self):
        for function, spec in RUNS:
            report = function(spec)
            expected = 'fail' if report['violations'] else 'warn' if report['warnings'] else 'pass'
            self.assertEqual((report['status'], report['ok']), (expected, expected != 'fail'))
            for level, name in (('fail', 'violations'), ('warn', 'warnings')):
                self.assertEqual([item['message'] for item in report['issues'] if item['severity'] == level],
                                 report[name])

    def test_every_trouble_has_advice(self):
        for function, spec in RUNS:
            report = function(spec)
            for issue in report['issues']:
                self.assertIn(issue['recommendation'], report['recommendations'])
            self.assertEqual(len(set(report['recommendations'])), len(report['recommendations']))

    def test_the_common_fields(self):
        for function, spec in RUNS:
            report = function(spec)
            self.assertEqual(report['schema_version'], 1)
            self.assertEqual(report['safety_note'], ai.SAFETY_NOTE)
            self.assertTrue(all(item['message'] for item in report['checks']))

    def test_the_kinds(self):
        self.assertEqual({function(spec)['kind'] for function, spec in RUNS},
                         {'phono_stage', 'adc_headroom', 'ground_loop_and_hum', 'analog_input_audit'})

    def test_never_lift_the_safety_ground(self):
        self.assertIn('never disconnect the safety ground', ai.SAFETY_NOTE)


class AuditTests(Case):
    def test_a_good_plan_passes(self):
        report = audit()
        self.assertEqual((report['verdict'], report['status'], report['ok'], report['issues']),
                         ('pass', 'pass', True, []))
        self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)

    def test_the_sections_are_the_reports(self):
        sections = audit()['sections']
        self.assertEqual(sections['adc'], adc())
        self.assertEqual(sections['hum'], hum())
        self.assertEqual(sections['phono'], phono(has_subsonic_filter=True))

    def test_one_section_is_enough(self):
        for name in ('phono', 'adc', 'hum'):
            report = ai.audit_analog_input_plan({name: PLAN[name]})
            self.assertEqual(report['verdict'], 'pass')
            for other in {'phono', 'adc', 'hum'} - {name}:
                self.assertEqual((status(report, other), report['sections'][other]), ('skipped', None))

    def test_no_section(self):
        for spec in ({}, {'has_subsonic_filter': True}, {'phono': None, 'adc': None}):
            report = ai.audit_analog_input_plan(spec)
            self.assertEqual((report['verdict'], status(report, 'structure')), ('fail', 'fail'))

    def test_unknown_fields(self):
        report = audit(surprise=1)
        self.assertEqual((report['verdict'], status(report, 'structure')), ('fail', 'fail'))
        self.assertIn('surprise', report['violations'][0])
        self.assertIsNotNone(report['sections']['adc'])

    def test_many_unknown_fields_are_cut(self):
        report = ai.audit_analog_input_plan({**PLAN, **{f'extra{index}': 1 for index in range(1000)}})
        self.assertEqual(len(report['violations']), 6)
        self.assertIn('995 more', report['violations'][-1])

    def test_a_refused_section_is_named(self):
        for name, bad in (('phono', {'output_mv_at_5cms': NAN}), ('adc', {'source_nominal_vrms': INF}),
                          ('hum', {'cable_length_m': True}), ('phono', []), ('adc', 'text'), ('hum', 0),
                          ('adc', False), ('phono', {}), ('adc', {**ADC, 'surprise': 1})):
            with self.subTest(name=name, bad=bad):
                report = audit(**{name: bad})
                self.assertEqual((report['verdict'], status(report, name), report['sections'][name]),
                                 ('fail', 'fail', None))
                self.assertTrue(any(text.startswith(f'{name}: ') for text in report['violations']))
                others = [item for key, item in report['sections'].items() if key != name]
                self.assertNotIn(None, others)

    def test_a_clipping_adc_fails(self):
        report = audit(adc={'source_standard': 'pro_plus4dbu'})
        self.assertEqual((report['verdict'], status(report, 'adc')), ('fail', 'fail'))
        self.assertIn('adc.clip_risk', report['violations'][0])

    def test_an_adc_warning_warns(self):
        self.assertEqual(audit(adc={'source_nominal_vrms': 0.05})['verdict'], 'warn')

    def test_the_overload_limits(self):
        for margin, expected in ((18, 'pass'), (17.999, 'warn'), (12, 'warn'), (11.999, 'fail')):
            with self.subTest(margin=margin):
                report = audit(phono={**PHONO, 'preamp_overload_mv_1khz': 4 * 10 ** (margin / 20)})
                self.assertEqual((report['verdict'], status(report, 'phono')), (expected, expected))

    def test_high_hum_only_warns(self):
        report = audit(hum={**HUM, 'cable_length_m': 9, 'near_shop_emi': True})
        self.assertEqual((report['sections']['hum']['status'], status(report, 'hum'), report['verdict']),
                         ('fail', 'warn', 'warn'))

    def test_a_refused_hum_section_still_fails(self):
        self.assertEqual(audit(hum={})['verdict'], 'fail')

    def test_a_ported_sub_without_a_filter_fails(self):
        ported = {**PHONO, 'has_ported_sub': True}
        for stated in (None, False):
            report = audit(phono=ported, has_subsonic_filter=stated)
            self.assertEqual((report['verdict'], status(report, 'subsonic_filter')), ('fail', 'fail'))
            self.assertEqual(len(report['issues']), 1)
        self.assertEqual(audit(phono=ported)['verdict'], 'pass')

    def test_the_filter_in_the_phono_section(self):
        ported = {**PHONO, 'has_ported_sub': True, 'has_subsonic_filter': True}
        self.assertEqual(audit(phono=ported, has_subsonic_filter=None)['verdict'], 'pass')

    def test_a_filter_that_is_stated_both_ways_is_missing(self):
        for nested, top in ((True, False), (False, True)):
            spec = {**PHONO, 'has_ported_sub': True, 'has_subsonic_filter': nested}
            self.assertEqual(status(audit(phono=spec, has_subsonic_filter=top), 'subsonic_filter'), 'fail')

    def test_no_ported_sub_needs_no_filter(self):
        report = audit(has_subsonic_filter=None)
        self.assertEqual(report['verdict'], 'pass')
        self.assertTrue(any('18 to 20 Hz' in text for text in report['recommendations']))

    def test_a_source_that_is_no_vinyl(self):
        report = audit(phono={**PHONO, 'has_ported_sub': True}, has_subsonic_filter=None, source_is_vinyl=False)
        self.assertEqual((report['verdict'], status(report, 'subsonic_filter')), ('pass', 'skipped'))

    def test_vinyl_without_a_phono_section(self):
        for stated, expected in ((None, 'warn'), (False, 'warn'), (True, 'pass')):
            report = ai.audit_analog_input_plan({'adc': ADC, 'source_is_vinyl': True, 'has_subsonic_filter': stated})
            self.assertEqual((report['verdict'], status(report, 'subsonic_filter')), (expected, expected))

    def test_bad_flags(self):
        for name in ('has_subsonic_filter', 'source_is_vinyl'):
            for bad in NOT_FLAGS:
                with self.subTest(name=name, bad=bad):
                    report = audit(**{name: bad})
                    self.assertEqual(status(report, 'structure'), 'fail')
                    self.assertIn(name, report['violations'][0])

    def test_a_bad_filter_flag_does_not_count_as_a_filter(self):
        report = audit(phono={**PHONO, 'has_ported_sub': True}, has_subsonic_filter=1)
        self.assertEqual(status(report, 'subsonic_filter'), 'fail')

    def test_advice_for_failures_comes_first(self):
        report = audit(phono={**PHONO, 'preamp_gain_db': 60}, adc={'source_standard': 'pro_plus4dbu'})
        self.assertIn('Raise the pad', report['recommendations'][0])

    def assert_fails_closed(self, spec):
        try:
            report = ai.audit_analog_input_plan(spec)
        except Exception as error:
            self.fail(f'raised {error!r}')
        self.assertEqual((report['verdict'], report['status'], report['ok']), ('fail', 'fail', False))
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertTrue(report['issues'])
        self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)
        json.dumps(report, allow_nan=False)

    def test_junk_never_raises(self):
        for junk in JUNK:
            with self.subTest(junk=repr(junk)[:40]):
                self.assert_fails_closed(junk)
                self.assert_fails_closed({'unknown': junk})
                for name in ('phono', 'adc', 'hum'):
                    if junk is not None:
                        self.assert_fails_closed({**PLAN, name: junk})
                    self.assert_fails_closed({**PLAN, name: {**PLAN[name], 'unknown': junk}})

    def test_junk_in_every_field(self):
        for name in ('phono', 'adc', 'hum'):
            for field in PLAN[name]:
                for junk in (NAN, INF, -INF, {}, [], object(), 10 ** 400, 'text', -1):
                    with self.subTest(field=field, junk=repr(junk)[:40]):
                        self.assert_fails_closed({**PLAN, name: {**PLAN[name], field: junk}})

    def test_cyclic_deep_and_oversized(self):
        cycle, ring, deep = {}, [], []
        cycle['phono'] = cycle
        ring.append(ring)
        for _ in range(5000):
            deep = [deep]
        for bad in (cycle, ring, deep, [0] * 50000, 'x' * 600000, ['x' * 10000] * 200, 1 << 5000):
            with self.subTest(bad=type(bad)):
                self.assert_fails_closed(bad)
                for name in ('phono', 'adc', 'hum'):
                    self.assert_fails_closed({**PLAN, name: bad})

    def test_odd_field_names(self):
        for key in (1, None, (1,), 'a\nb', '\ud800', 'x' * 10000):
            self.assert_fails_closed({**PLAN, key: 1})

    def test_an_object_that_raises(self):
        class Hostile(dict):
            def __getattribute__(self, name):
                raise RuntimeError('secret')
        self.assert_fails_closed(Hostile(PLAN))
        self.assert_fails_closed({**PLAN, 'adc': Hostile(ADC)})

    def test_an_unexpected_error_fails_closed(self):
        with mock.patch.dict(ai._SECTIONS, {'adc': mock.Mock(side_effect=RuntimeError('secret'))}):
            report = audit()
        self.assertEqual((report['verdict'], status(report, 'adc')), ('fail', 'fail'))
        self.assertIn('RuntimeError', report['violations'][0])
        self.assertNotIn('secret', json.dumps(report))

    def test_an_unexpected_error_outside_of_a_section(self):
        with mock.patch.object(ai, '_audit_filter', side_effect=RecursionError('secret')):
            report = audit()
        self.assertEqual((report['verdict'], report['sections']), ('fail', {'phono': None, 'adc': None, 'hum': None}))
        self.assertIn('RecursionError', report['violations'][0])
        self.assertNotIn('secret', json.dumps(report))


class PurityTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_the_standard_library_is_imported(self):
        names = set()
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.fail(f'unexpected import from {node.module}')
        self.assertEqual(names, {'json', 'math'})

    def test_no_name_that_reaches_outside(self):
        names = {node.id for node in ast.walk(self.TREE) if isinstance(node, ast.Name)}
        names |= {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)}
        self.assertFalse(names & {'open', 'socket', 'subprocess', 'os', 'sys', 'exec', 'eval', '__import__', 'print',
                                  'input', 'environ', 'urlopen', 'Path', 'write', 'write_text', 'system'})

    def test_nothing_is_opened_while_it_runs(self):
        with mock.patch('builtins.open') as opened, mock.patch('socket.socket') as connected, \
                mock.patch('subprocess.Popen') as started:
            for function, spec in RUNS:
                function(spec)
        for used in (opened, connected, started):
            used.assert_not_called()

    def test_the_public_names(self):
        public = {node.name for node in self.TREE.body
                  if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_')}
        self.assertEqual(public, {'plan_phono_stage', 'evaluate_adc_headroom', 'evaluate_ground_loop_and_hum',
                                  'audit_analog_input_plan', 'error_payload', 'AnalogInputAdvisorError'})

    def test_the_limits_are_constants(self):
        self.assertEqual((ai.PHONO_LIMITS, ai.ADC_LIMITS, ai.HUM_LIMITS), (PHONO_LIMITS, ADC_LIMITS, HUM_LIMITS))


class DocumentationTests(Case):
    def page(self):
        if not PAGE.exists():
            raise unittest.SkipTest('docs/analog-input-advisor.md is not written yet')
        return PAGE.read_text(encoding='utf-8')

    def test_every_public_function_with_its_signature(self):
        text = self.page()
        for name in ('plan_phono_stage', 'evaluate_adc_headroom', 'evaluate_ground_loop_and_hum',
                     'audit_analog_input_plan', 'error_payload'):
            with self.subTest(name=name):
                self.assertIn(f'`{name}{inspect.signature(getattr(ai, name))}`', text)

    def test_the_read_only_statement(self):
        text = self.page()
        for part in ('"applied": false', '"live_sound_changed": false'):
            self.assertIn(part, text)

    def test_every_input_is_described(self):
        text = self.page()
        names = {'has_subsonic_filter', 'source_is_vinyl', *ai._PHONO_FIELDS, *ai._ADC_FIELDS, *ai._HUM_FIELDS,
                 *ai.CARTRIDGE_TYPES, *ai.SOURCE_STANDARDS_VRMS, *ai.CONNECTION_TYPES}
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', text)

    def test_the_limits(self):
        text = self.page()
        for limits in (PHONO_LIMITS, ADC_LIMITS, HUM_LIMITS):
            for name, (low, high) in limits.items():
                with self.subTest(name=name):
                    rows = [row for row in text.splitlines() if row.startswith('| ') and f'`{name}`' in row]
                    self.assertTrue(any(f'{low} to {high}' in row for row in rows))

    def test_links_point_to_existing_targets(self):
        for target in re.findall(r'\]\(([^)#]+)[^)]*\)', self.page()):
            if '://' not in target:
                with self.subTest(target=target):
                    self.assertTrue((PAGE.parent / target).is_file())

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'analog_input_advisor.py'"), 1)


if __name__ == '__main__':
    unittest.main()
