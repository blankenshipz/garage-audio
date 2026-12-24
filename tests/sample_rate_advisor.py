"""The sample-rate advisor: conversions, resampler, clock domains, USB bandwidth, bit depth, audit and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/sample_rate_advisor.py.
"""
import ast
import contextlib
import copy
import inspect
import io
import json
import math
import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import sample_rate_advisor as sr

MODULE = ROOT / 'garage_audio/sample_rate_advisor.py'
PAGE = ROOT / 'docs/sample-rate-advisor.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, 10 ** 400, -10 ** 400)
NOT_FLAGS = (0, 1, 1.0, 'true', '', [], {}, [True], NAN)
NOT_TEXTS = (0, 1, 1.5, True, False, '', 'unknown', [], ['uac1'], {}, NAN, b'uac1')
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, -INF, True, False, (), set(), object(), b'bytes', {},
        {1: 2}, {None: None}, 10 ** 400, 1j, len, ValueError('x'))

# Typed in here on their own.
RATE = (8000, 768000)
CAPTURE_SHARED = ('loopback', 'streamer', 'pipe', 'file')
CAPTURE_INDEPENDENT = ('spdif', 'toslink', 'aes', 'adc', 'hdmi', 'usb_capture', 'usb_gadget')
SNR = {'S16_LE': 98.08, 'S24_3_LE': 146.24, 'S24_4_LE': 146.24, 'S32_LE': 194.4, 'F32_LE': 146.24, 'F64_LE': 320.82}
BYTES = {'S16_LE': 2, 'S24_3_LE': 3, 'S24_4_LE': 4, 'S32_LE': 4, 'F32_LE': 4}
SECTIONS = ('sample_rates', 'clock_domains', 'resampler', 'usb_bandwidth', 'bit_depth')
AUDIT_CHECKS = ['structure', *SECTIONS]
PUBLIC = {'analyze_sample_rates', 'recommend_resampler', 'plan_clock_domains', 'budget_usb_bandwidth',
          'evaluate_bit_depth', 'audit_sample_rate_chain', 'main', 'error_payload', 'SampleRateAdvisorError'}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'verdict', 'checks', 'issues',
               'recommendations', 'warnings', 'violations', 'safety_note'}

# Each of these passes.
RATES = {'source_rate_hz': 48000, 'dac_rate_hz': 48000}
RESAMPLER = {'capture_rate_hz': 48000, 'dac_rate_hz': 48000}
CLOCKS = {'capture_type': 'streamer', 'dac_rate_hz': 48000}
USB = {'dac_rate_hz': 48000, 'playback_format': 'S24_3_LE'}
BITS = {'source_format': 'S24_3_LE', 'playback_format': 'S24_3_LE'}
CHAIN = {**RATES, **CLOCKS, **USB, **BITS}
FULL = {'source_rate_hz': 48000, 'stage_rates_hz': [48000], 'processing_rate_hz': 48000, 'dac_rate_hz': 48000,
        'quality': 'balanced', 'capture_type': 'streamer', 'same_device': False, 'clock_relation': 'auto',
        'base_chunksize': 1024, 'current_enable_rate_adjust': False, 'usb_mode': 'auto', 'playback_channels': 2,
        'playback_format': 'S24_3_LE', 'capture_channels': 0, 'capture_format': 'S24_3_LE',
        'source_format': 'S24_3_LE', 'internal_format': 'F64_LE', 'processed': True, 'dither': False,
        'digital_volume_db': 0}
RUNS = (
    (sr.analyze_sample_rates, RATES),
    (sr.analyze_sample_rates, {'source_rate_hz': 44100, 'stage_rates_hz': [48000, 32000], 'dac_rate_hz': 44100}),
    (sr.analyze_sample_rates, {**RATES, 'processing_rate_hz': 96000}),
    (sr.recommend_resampler, RESAMPLER),
    (sr.recommend_resampler, {'capture_rate_hz': 44100, 'dac_rate_hz': 48000, 'quality': 'fast', 'rate_adjust': True}),
    (sr.plan_clock_domains, CLOCKS),
    (sr.plan_clock_domains, {**CLOCKS, 'capture_type': 'spdif', 'current_enable_rate_adjust': False}),
    (sr.plan_clock_domains, {**CLOCKS, 'current_enable_rate_adjust': True}),
    (sr.budget_usb_bandwidth, USB),
    (sr.budget_usb_bandwidth, {**USB, 'usb_mode': 'uac1', 'playback_channels': 8}),
    (sr.budget_usb_bandwidth, {**USB, 'usb_mode': 'none'}),
    (sr.evaluate_bit_depth, BITS),
    (sr.evaluate_bit_depth, {'source_format': 'F64_LE', 'playback_format': 'S16_LE', 'digital_volume_db': -30}),
    (sr.audit_sample_rate_chain, CHAIN),
    (sr.audit_sample_rate_chain, FULL),
    (sr.audit_sample_rate_chain, {**CHAIN, 'source_rate_hz': 44100, 'capture_type': 'adc', 'dither': NAN}),
    (sr.audit_sample_rate_chain, {**CHAIN, 'usb_mode': 'uac1', 'playback_channels': 64}),
    (sr.audit_sample_rate_chain, None),
)
SECTION_RUNS = 13


def rates(source=48000, dac=48000, *stages, **changes):
    return sr.analyze_sample_rates({'source_rate_hz': source, 'dac_rate_hz': dac, 'stage_rates_hz': list(stages),
                                    **changes})


def resampler(capture=48000, dac=48000, **changes):
    return sr.recommend_resampler({'capture_rate_hz': capture, 'dac_rate_hz': dac, **changes})


def clocks(capture='streamer', rate=48000, **changes):
    return sr.plan_clock_domains({'capture_type': capture, 'dac_rate_hz': rate, **changes})


def usb(rate=48000, channels=2, form='S24_3_LE', **changes):
    return sr.budget_usb_bandwidth({'dac_rate_hz': rate, 'playback_channels': channels, 'playback_format': form,
                                    **changes})


def bits(source='S24_3_LE', playback='S24_3_LE', **changes):
    return sr.evaluate_bit_depth({'source_format': source, 'playback_format': playback, **changes})


def audit(**changes):
    return sr.audit_sample_rate_chain({**CHAIN, **changes})


def status(report, name):
    return next(item for item in report['checks'] if item['name'] == name)['status']


def advised(report, text):
    return any(text in item for item in report['recommendations'])


class Case(unittest.TestCase):
    def refused(self, function, spec, code='invalid_argument'):
        with self.assertRaises(sr.SampleRateAdvisorError) as caught:
            function(spec)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.message

    def refuses_each(self, function, spec, name, values):
        for value in values:
            with self.subTest(name=name, value=repr(value)[:40]):
                code = 'too_large' if type(value) is int and value.bit_length() > 64 else 'invalid_argument'
                self.assertIn(name, self.refused(function, {**spec, name: value}, code))

    def keeps_limits(self, function, spec, name, limits):
        for value in limits:
            with self.subTest(name=name, value=value):
                self.assertEqual(function({**spec, name: value})['inputs'][name], value)
        low, high = limits
        self.refuses_each(function, spec, name, (low - 1, high + 1, *NOT_NUMBERS))

    def whole_only(self, function, spec, name, value):
        self.assertEqual(function({**spec, name: value})['inputs'][name], value)
        self.refuses_each(function, spec, name, (float(value), value + 0.5, str(value)))

    def missing(self, function, spec, name):
        for bad in ({key: item for key, item in spec.items() if key != name}, {**spec, name: None}):
            self.assertIn(name, self.refused(function, bad, 'missing_field'))

    def verdict(self, report, expected):
        self.assertEqual((report['verdict'], report['status'], report['ok']), (expected, expected, expected != 'fail'))


class ConversionTests(Case):
    def kind(self, source, dac, kind, ratio):
        found = rates(source, dac)['end_to_end']
        self.assertEqual((found['kind'], found['ratio']), (kind, ratio))

    def test_exact(self):
        for rate in (32000, 44100, 48000, 88200, 96000, 176400, 192000, 352800, 384000):
            with self.subTest(rate=rate):
                self.kind(rate, rate, 'exact', '1/1')

    def test_44100_to_88200(self):
        self.kind(44100, 88200, 'integer_multiple', '2/1')

    def test_44100_to_176400(self):
        self.kind(44100, 176400, 'integer_multiple', '4/1')

    def test_44100_to_352800(self):
        self.kind(44100, 352800, 'integer_multiple', '8/1')

    def test_48000_to_96000(self):
        self.kind(48000, 96000, 'integer_multiple', '2/1')

    def test_48000_to_384000(self):
        self.kind(48000, 384000, 'integer_multiple', '8/1')

    def test_a_multiple_of_three(self):
        self.kind(32000, 96000, 'integer_multiple', '3/1')

    def test_96000_to_48000(self):
        self.kind(96000, 48000, 'integer_divisor', '1/2')

    def test_176400_to_44100(self):
        self.kind(176400, 44100, 'integer_divisor', '1/4')

    def test_44100_to_48000(self):
        self.kind(44100, 48000, 'non_integer', '160/147')

    def test_48000_to_44100(self):
        self.kind(48000, 44100, 'non_integer', '147/160')

    def test_44100_to_96000(self):
        self.kind(44100, 96000, 'non_integer', '320/147')

    def test_one_family_can_be_non_integer(self):
        self.kind(32000, 48000, 'non_integer', '3/2')

    def test_nearly_a_multiple(self):
        self.kind(48000, 96001, 'non_integer', '96001/48000')


class RateChainTests(Case):
    def test_equal_rates_pass(self):
        report = rates()
        self.verdict(report, 'pass')
        self.assertEqual((report['conversions'], report['conversions_needed']), (0, 0))

    def test_one_integer_conversion_passes(self):
        for source, dac in ((44100, 88200), (96000, 48000)):
            report = rates(source, dac)
            self.verdict(report, 'pass')
            self.assertEqual((report['conversions'], report['conversions_needed']), (1, 1))

    def test_one_non_integer_conversion_warns(self):
        report = rates(44100, 48000)
        self.verdict(report, 'warn')
        self.assertEqual([issue['check'] for issue in report['issues']], ['conversion_ratio'])
        self.assertTrue(advised(report, 'If the DAC supports 44100 Hz or a multiple'))

    def test_a_round_trip_through_a_stage(self):
        report = rates(44100, 44100, 48000)
        self.verdict(report, 'warn')
        self.assertEqual((report['conversions'], report['conversions_needed']), (2, 0))
        self.assertEqual(status(report, 'multi_stage'), 'warn')
        self.assertTrue(advised(report, 'nothing has to be resampled'))
        self.assertTrue(advised(report, 'Take out the stages'))

    def test_a_round_trip_through_the_dsp(self):
        report = rates(44100, 44100, processing_rate_hz=48000)
        self.assertEqual((status(report, 'multi_stage'), status(report, 'processing_rate')), ('warn', 'warn'))
        self.assertEqual(report['conversions'], 2)

    def test_two_integer_steps_instead_of_one(self):
        report = rates(44100, 176400, 88200)
        self.assertEqual((report['conversions'], report['conversions_needed']), (2, 1))
        self.assertEqual([issue['check'] for issue in report['issues']], ['multi_stage'])
        self.assertTrue(advised(report, 'go to 176400 Hz in one step'))

    def test_a_stage_unlike_both_neighbours(self):
        report = rates(44100, 48000, 96000)
        self.assertEqual((report['conversions'], status(report, 'multi_stage')), (2, 'warn'))

    def test_stages_at_the_source_rate_pass(self):
        self.verdict(rates(44100, 88200, 44100, 44100), 'pass')

    def test_a_stage_at_the_dac_rate_is_one_conversion(self):
        report = rates(44100, 88200, 88200)
        self.verdict(report, 'pass')
        self.assertEqual(report['conversions'], 1)

    def test_a_lower_stage_loses_treble(self):
        report = rates(96000, 96000, 48000)
        self.assertEqual(status(report, 'audio_bandwidth'), 'warn')
        self.assertIn('above 24000 Hz', ' '.join(report['warnings']))

    def test_a_higher_stage_loses_none(self):
        self.assertEqual(status(rates(48000, 48000, 96000), 'audio_bandwidth'), 'pass')

    def test_the_lower_end_is_no_loss_on_the_way(self):
        self.assertEqual(status(rates(96000, 48000), 'audio_bandwidth'), 'pass')

    def test_a_processing_rate_other_than_the_dac_rate(self):
        report = rates(44100, 88200, processing_rate_hz=44100)
        self.assertEqual([issue['check'] for issue in report['issues']], ['processing_rate'])
        self.assertEqual(report['recommended_samplerate_hz'], 88200)

    def test_the_processing_rate_defaults_to_the_dac_rate(self):
        self.assertEqual(rates(44100, 88200)['inputs']['processing_rate_hz'], 88200)

    def test_the_capture_rate_is_the_last_stage(self):
        self.assertEqual(rates(44100, 48000)['capture_rate_hz'], 44100)
        self.assertEqual(rates(44100, 48000, 88200, 96000)['capture_rate_hz'], 96000)

    def test_the_steps(self):
        report = rates(44100, 88200, 48000)
        self.assertEqual([(step['from'], step['to'], step['from_hz'], step['to_hz'], step['kind'])
                          for step in report['steps']],
                         [('source', 'stage_1', 44100, 48000, 'non_integer'),
                          ('stage_1', 'processing', 48000, 88200, 'non_integer'),
                          ('processing', 'dac', 88200, 88200, 'exact')])


class RateInputTests(Case):
    def test_source_limits(self):
        self.keeps_limits(sr.analyze_sample_rates, RATES, 'source_rate_hz', RATE)

    def test_dac_limits(self):
        self.keeps_limits(sr.analyze_sample_rates, RATES, 'dac_rate_hz', RATE)

    def test_processing_limits(self):
        self.keeps_limits(sr.analyze_sample_rates, RATES, 'processing_rate_hz', RATE)

    def test_no_zero_or_negative_rate(self):
        for name in ('source_rate_hz', 'dac_rate_hz', 'processing_rate_hz'):
            self.refuses_each(sr.analyze_sample_rates, RATES, name, (0, -48000))

    def test_whole_rates_only(self):
        for name in ('source_rate_hz', 'dac_rate_hz', 'processing_rate_hz'):
            self.whole_only(sr.analyze_sample_rates, RATES, name, 44100)

    def test_the_source_is_required(self):
        self.missing(sr.analyze_sample_rates, RATES, 'source_rate_hz')

    def test_the_dac_is_required(self):
        self.missing(sr.analyze_sample_rates, RATES, 'dac_rate_hz')

    def test_stages_are_a_list(self):
        self.refuses_each(sr.analyze_sample_rates, RATES, 'stage_rates_hz', (48000, '48000', {}, True, 1.5))

    def test_bad_values_in_the_stages(self):
        for bad in (0, -1, 7999, 768001, True, NAN, INF, '48000', 48000.0, None, [48000]):
            with self.subTest(bad=bad):
                self.assertIn('stage_rates_hz[1]',
                              self.refused(sr.analyze_sample_rates, {**RATES, 'stage_rates_hz': [48000, bad]}))

    def test_eight_stages_at_most(self):
        self.assertEqual(len(rates(48000, 48000, *[48000] * 8)['steps']), 10)
        self.refuses_each(sr.analyze_sample_rates, RATES, 'stage_rates_hz', ([48000] * 9,))

    def test_a_tuple_of_stages(self):
        self.assertEqual(sr.analyze_sample_rates({**RATES, 'stage_rates_hz': (48000,)}), rates(48000, 48000, 48000))


class ResamplerTests(Case):
    def gives(self, expected, *args, **changes):
        report = resampler(*args, **changes)
        self.verdict(report, 'pass')
        self.assertEqual(report['resampler'], expected)
        return report

    def sinc(self, profile, *args, **changes):
        return self.gives({'type': 'AsyncSinc', 'profile': profile}, *args, **changes)

    def poly(self, *args, **changes):
        return self.gives({'type': 'AsyncPoly', 'interpolation': 'Cubic'}, *args, **changes)

    def test_none_for_equal_rates(self):
        for quality in ('fast', 'balanced', 'accurate'):
            self.gives(None, quality=quality)

    def test_none_if_the_clock_can_be_tuned(self):
        self.gives(None, rate_adjust=True, clock_tunable=True)

    def test_a_tunable_clock_does_not_replace_a_conversion(self):
        self.sinc('Balanced', 44100, 48000, rate_adjust=True, clock_tunable=True)

    def test_equal_rates_with_rate_adjust(self):
        self.sinc('Balanced', rate_adjust=True)
        self.sinc('Accurate', rate_adjust=True, quality='accurate')
        self.poly(rate_adjust=True, quality='fast')

    def test_an_integer_multiple(self):
        self.poly(44100, 88200, quality='fast')
        self.sinc('Balanced', 44100, 88200)
        self.sinc('Accurate', 44100, 88200, quality='accurate')

    def test_poly_does_not_hide_its_limits(self):
        for dac in (48000, 96000):
            reason = self.poly(48000, dac, rate_adjust=True, quality='fast')['reason']
            self.assertIn('no anti-aliasing filter', reason)
            self.assertIn('less exact in the treble', reason)

    def test_never_poly_for_a_lower_rate(self):
        self.sinc('Fast', 96000, 48000, quality='fast')
        self.sinc('Balanced', 96000, 48000)

    def test_non_integer_is_raised_to_balanced(self):
        for source, dac in ((44100, 48000), (48000, 44100), (44100, 96000)):
            report = self.sinc('Balanced', source, dac, quality='fast')
            self.assertIn('raised', report['reason'])

    def test_non_integer_balanced(self):
        self.assertNotIn('raised', self.sinc('Balanced', 44100, 48000)['reason'])

    def test_non_integer_accurate(self):
        self.sinc('Accurate', 44100, 48000, quality='accurate')

    def test_synchronous_is_mentioned_without_rate_adjust_only(self):
        self.assertTrue(advised(resampler(44100, 48000), 'Synchronous'))
        self.assertFalse(advised(resampler(44100, 48000, rate_adjust=True), 'Synchronous'))
        self.assertFalse(advised(resampler(), 'Synchronous'))

    def test_the_kind_is_reported(self):
        self.assertEqual(resampler(44100, 48000)['conversion'], 'non_integer')

    def test_rate_limits(self):
        for name in ('capture_rate_hz', 'dac_rate_hz'):
            self.keeps_limits(sr.recommend_resampler, RESAMPLER, name, RATE)
            self.whole_only(sr.recommend_resampler, RESAMPLER, name, 44100)

    def test_required(self):
        for name in RESAMPLER:
            self.missing(sr.recommend_resampler, RESAMPLER, name)

    def test_unknown_quality(self):
        self.refuses_each(sr.recommend_resampler, RESAMPLER, 'quality', (*NOT_TEXTS, 'Balanced', 'VeryFast'))

    def test_flags(self):
        for name in ('rate_adjust', 'clock_tunable'):
            self.refuses_each(sr.recommend_resampler, RESAMPLER, name, NOT_FLAGS)


class ClockTests(Case):
    def one(self, *args, **changes):
        report = clocks(*args, **changes)
        self.assertEqual((report['clock_domains'], report['enable_rate_adjust'], report['adjust_period']),
                         (1, False, 10))
        self.assertEqual(report['target_level'], report['chunksize'])
        return report

    def two(self, *args, **changes):
        report = clocks(*args, **changes)
        self.assertEqual((report['clock_domains'], report['enable_rate_adjust'], report['adjust_period']),
                         (2, True, 5))
        self.assertEqual(report['target_level'], 2 * report['chunksize'])
        return report

    def test_one_clock(self):
        for name in CAPTURE_SHARED:
            with self.subTest(name=name):
                self.verdict(self.one(name), 'pass')

    def test_two_clocks(self):
        for name in CAPTURE_INDEPENDENT:
            with self.subTest(name=name):
                self.verdict(self.two(name), 'pass')

    def test_the_capture_types(self):
        self.assertEqual(sr.CAPTURE_TYPES, CAPTURE_SHARED + CAPTURE_INDEPENDENT)

    def test_the_same_device_is_one_clock(self):
        for name in CAPTURE_INDEPENDENT:
            self.one(name, same_device=True)

    def test_a_word_clock(self):
        self.one('spdif', clock_relation='shared')

    def test_stated_as_independent(self):
        for name in CAPTURE_SHARED:
            self.two(name, clock_relation='independent')

    def test_the_same_device_is_never_independent(self):
        self.assertIn('contradicts', self.refused(
            sr.plan_clock_domains, {**CLOCKS, 'same_device': True, 'clock_relation': 'independent'}))

    def test_tunable_clocks(self):
        self.assertEqual([name for name in sr.CAPTURE_TYPES if clocks(name)['clock_tunable']],
                         ['loopback', 'usb_gadget'])

    def test_rate_adjust_off_with_two_clocks_fails(self):
        for name in CAPTURE_INDEPENDENT:
            report = self.two(name, current_enable_rate_adjust=False)
            self.verdict(report, 'fail')
            self.assertTrue(advised(report, 'enable_rate_adjust to true'))

    def test_rate_adjust_on_with_two_clocks_passes(self):
        self.verdict(self.two('adc', current_enable_rate_adjust=True), 'pass')

    def test_rate_adjust_on_with_one_clock_warns(self):
        report = self.one('streamer', current_enable_rate_adjust=True)
        self.verdict(report, 'warn')
        self.assertTrue(advised(report, 'enable_rate_adjust to false'))

    def test_rate_adjust_on_a_loopback_does_no_harm(self):
        self.verdict(self.one('loopback', current_enable_rate_adjust=True), 'pass')

    def test_rate_adjust_off_with_one_clock_passes(self):
        self.verdict(self.one('streamer', current_enable_rate_adjust=False), 'pass')

    def test_the_loopback_timer_is_mentioned(self):
        self.assertTrue(advised(clocks('loopback'), 'system timer'))
        for relation in ('shared', 'independent'):
            self.assertFalse(advised(clocks('loopback', clock_relation=relation), 'system timer'))

    def test_a_live_pipe_is_mentioned(self):
        self.assertTrue(advised(clocks('pipe'), 'live recorder'))

    def test_a_resampler_is_only_advised_without_a_tunable_clock(self):
        self.assertTrue(advised(clocks('spdif'), 'asynchronous resampler'))
        self.assertFalse(advised(clocks('usb_gadget'), 'asynchronous resampler'))


class ChunksizeTests(Case):
    def chunk(self, rate, expected, ms, **changes):
        report = clocks(rate=rate, **changes)
        self.assertEqual(report['chunksize'], expected)
        self.assertAlmostEqual(report['chunk_ms'], ms, places=6)

    def test_at_44100(self):
        self.chunk(44100, 1024, 23.219955)

    def test_at_48000(self):
        self.chunk(48000, 1024, 21.333333)

    def test_at_88200(self):
        self.chunk(88200, 2048, 23.219955)

    def test_at_96000(self):
        self.chunk(96000, 2048, 21.333333)

    def test_at_176400(self):
        self.chunk(176400, 4096, 23.219955)

    def test_at_192000(self):
        self.chunk(192000, 4096, 21.333333)

    def test_at_384000(self):
        self.chunk(384000, 8192, 21.333333)

    def test_at_32000(self):
        self.chunk(32000, 512, 16)

    def test_another_base(self):
        self.chunk(96000, 512, 5.333333, base_chunksize=256)

    def test_a_base_that_is_no_power_of_two(self):
        self.chunk(48000, 1024, 21.333333, base_chunksize=1000)
        self.chunk(48000, 512, 10.666667, base_chunksize=700)

    def test_always_a_power_of_two_near_the_base_duration(self):
        for rate in (8000, 11025, 22050, 44100, 48000, 64000, 88200, 352800, 768000):
            for base in (64, 100, 1024, 3000, 8192):
                with self.subTest(rate=rate, base=base):
                    chunk = clocks(rate=rate, base_chunksize=base)['chunksize']
                    self.assertEqual(chunk & (chunk - 1), 0)
                    ratio = chunk / rate / (base / 48000)
                    self.assertTrue(1 / math.sqrt(2) <= ratio <= math.sqrt(2))

    def test_the_target_level_in_ms(self):
        self.assertAlmostEqual(clocks('spdif')['target_level_ms'], 42.666667, places=6)
        self.assertAlmostEqual(clocks()['target_level_ms'], 21.333333, places=6)


class ClockInputTests(Case):
    def test_rate_limits(self):
        self.keeps_limits(sr.plan_clock_domains, CLOCKS, 'dac_rate_hz', RATE)

    def test_chunksize_limits(self):
        self.keeps_limits(sr.plan_clock_domains, CLOCKS, 'base_chunksize', (64, 8192))

    def test_whole_numbers_only(self):
        self.whole_only(sr.plan_clock_domains, CLOCKS, 'dac_rate_hz', 44100)
        self.whole_only(sr.plan_clock_domains, CLOCKS, 'base_chunksize', 512)

    def test_required(self):
        for name in CLOCKS:
            self.missing(sr.plan_clock_domains, CLOCKS, name)

    def test_unknown_capture_type(self):
        self.refuses_each(sr.plan_clock_domains, CLOCKS, 'capture_type', (*NOT_TEXTS, 'SPDIF'))

    def test_unknown_clock_relation(self):
        self.refuses_each(sr.plan_clock_domains, CLOCKS, 'clock_relation', NOT_TEXTS)

    def test_flags(self):
        for name in ('same_device', 'current_enable_rate_adjust'):
            self.refuses_each(sr.plan_clock_domains, CLOCKS, name, NOT_FLAGS)


class BandwidthTests(Case):
    def test_throughput_of_each_format(self):
        for form, size in BYTES.items():
            with self.subTest(form=form):
                self.assertAlmostEqual(usb(form=form)['total_mbps'], 2 * 48000 * size * 8 / 1e6, places=6)

    def test_playback_and_capture_add_up(self):
        report = usb(48000, 8, 'S32_LE', capture_channels=2, capture_format='S16_LE')
        self.assertEqual((report['playback_mbps'], report['capture_mbps'], report['total_mbps']),
                         (12.288, 1.536, 13.824))

    def test_the_capture_format_defaults_to_the_playback_format(self):
        self.assertEqual(usb(capture_channels=2)['capture_mbps'], usb()['playback_mbps'])

    def test_the_classes(self):
        self.assertEqual(sr.USB_CLASSES, {'uac1': (12000000, 8500000, 1000, 1023),
                                          'uac2': (480000000, 300000000, 8000, 3072)})

    def test_uac1_stereo_passes(self):
        report = usb(96000, usb_mode='uac1')
        self.verdict(report, 'pass')
        self.assertEqual((report['total_mbps'], report['classes']['uac1']['packet_bytes']), (4.608, 576))

    def test_uac1_exactly_at_the_ceiling_warns(self):
        # 12500 Hz * 85 bytes * 8 bits = 8.5 Mbit/s; packets of 13 samples stay small.
        report = usb(12500, 20, 'S16_LE', capture_channels=15, capture_format='S24_3_LE', usb_mode='uac1')
        self.assertEqual((report['total_mbps'], report['classes']['uac1']['utilization_pct']), (8.5, 100))
        self.verdict(report, 'warn')

    def test_uac1_just_above_the_ceiling_fails(self):
        report = usb(12501, 20, 'S16_LE', capture_channels=15, capture_format='S24_3_LE', usb_mode='uac1')
        self.assertLessEqual(report['classes']['uac1']['packet_bytes'], 1023)
        self.verdict(report, 'fail')

    def test_uac1_just_below_the_ceiling_warns(self):
        self.verdict(usb(12499, 20, 'S16_LE', capture_channels=15, capture_format='S24_3_LE', usb_mode='uac1'), 'warn')

    def test_uac1_exactly_80_percent_passes(self):
        # 10000 Hz * 85 bytes * 8 bits = 6.8 Mbit/s.
        report = usb(10000, 20, 'S16_LE', capture_channels=15, capture_format='S24_3_LE', usb_mode='uac1')
        self.assertEqual(report['classes']['uac1']['utilization_pct'], 80)
        self.verdict(report, 'pass')

    def test_uac1_just_above_80_percent_warns(self):
        self.verdict(usb(10001, 20, 'S16_LE', capture_channels=15, capture_format='S24_3_LE', usb_mode='uac1'), 'warn')

    def test_uac1_packet_at_1023_bytes(self):
        # 31 samples of 11 channels with 3 bytes; the total stays below 8.5 Mbit/s.
        report = usb(31000, 11, usb_mode='uac1')
        self.assertEqual(report['classes']['uac1']['packet_bytes'], 1023)
        self.verdict(report, 'warn')

    def test_uac1_packet_above_1023_bytes_fails(self):
        report = usb(32000, 16, 'S16_LE', usb_mode='uac1')
        self.assertEqual(report['classes']['uac1']['packet_bytes'], 1024)
        self.assertLess(report['total_mbps'], 8.5)
        self.verdict(report, 'fail')

    def test_uac1_the_packet_alone_can_warn(self):
        report = usb(34000, 8, usb_mode='uac1')         # 816 bytes, 76.8 % of the rate
        self.assertEqual(status(report, 'usb_bandwidth'), 'pass')
        report = usb(35000, 8, usb_mode='uac1')         # 840 bytes, 79.06 % of the rate
        self.assertLess(report['classes']['uac1']['utilization_pct'], 80)
        self.verdict(report, 'warn')

    def test_the_largest_packet_counts(self):
        self.assertEqual(usb(44100, usb_mode='uac1')['classes']['uac1']['packet_bytes'], 45 * 6)
        self.assertEqual(usb(44100, usb_mode='uac2')['classes']['uac2']['packet_bytes'], 6 * 6)

    def test_each_direction_has_its_own_packet(self):
        load = usb(48000, 2, capture_channels=4)['classes']['uac1']
        self.assertEqual(load['packet_bytes'], 48 * 12)

    def test_uac1_duplex_at_96000_fails(self):
        report = usb(96000, capture_channels=2, usb_mode='uac1')
        self.assertEqual(report['total_mbps'], 9.216)
        self.verdict(report, 'fail')
        self.assertTrue(advised(report, 'USB Audio Class 2'))

    def test_uac2_eight_channels_at_192000(self):
        report = usb(192000, 8, 'S32_LE', usb_mode='uac2')
        self.assertEqual(report['total_mbps'], 49.152)
        self.verdict(report, 'pass')

    def test_uac2_exactly_at_the_ceiling_warns(self):
        # 312500 Hz * 120 bytes * 8 bits = 300 Mbit/s, 40 samples of 60 bytes each way.
        report = usb(312500, 15, 'S32_LE', capture_channels=15, usb_mode='uac2')
        self.assertEqual((report['total_mbps'], report['classes']['uac2']['packet_bytes']), (300, 2400))
        self.verdict(report, 'warn')

    def test_uac2_just_above_the_ceiling_fails(self):
        report = usb(312501, 15, 'S32_LE', capture_channels=15, usb_mode='uac2')
        self.assertLess(report['classes']['uac2']['packet_bytes'], 3072)
        self.verdict(report, 'fail')
        self.assertFalse(advised(report, 'Class 2'))

    def test_uac2_exactly_80_percent_passes(self):
        report = usb(250000, 15, 'S32_LE', capture_channels=15, usb_mode='uac2')
        self.assertEqual(report['classes']['uac2']['utilization_pct'], 80)
        self.verdict(report, 'pass')

    def test_uac2_just_above_80_percent_warns(self):
        self.verdict(usb(250001, 15, 'S32_LE', capture_channels=15, usb_mode='uac2'), 'warn')

    def test_uac2_packet_at_3072_bytes(self):
        report = usb(192000, 32, 'S32_LE', usb_mode='uac2')
        self.assertEqual(report['classes']['uac2']['packet_bytes'], 3072)
        self.verdict(report, 'warn')

    def test_uac2_packet_above_3072_bytes_fails(self):
        report = usb(192000, 33, 'S32_LE', usb_mode='uac2')
        self.assertLess(report['total_mbps'], 300)
        self.verdict(report, 'fail')

    def test_auto_takes_uac1_if_that_passes(self):
        self.assertEqual(usb()['judged_mode'], 'uac1')

    def test_auto_takes_uac2_if_uac1_is_tight_or_too_small(self):
        for channels in (7, 12):
            report = usb(48000, channels)
            self.assertNotEqual(report['classes']['uac1']['status'], 'pass')
            self.assertEqual(report['judged_mode'], 'uac2')
            self.verdict(report, 'pass')

    def test_auto_fails_if_nothing_fits(self):
        self.verdict(usb(384000, 64, 'S32_LE'), 'fail')

    def test_none_judges_nothing(self):
        report = usb(384000, 64, 'S32_LE', usb_mode='none')
        self.verdict(report, 'pass')
        self.assertIsNone(report['judged_mode'])


class BandwidthInputTests(Case):
    def test_limits(self):
        for name, limits in (('dac_rate_hz', RATE), ('playback_channels', (1, 64)), ('capture_channels', (0, 64))):
            self.keeps_limits(sr.budget_usb_bandwidth, USB, name, limits)

    def test_whole_numbers_only(self):
        for name in ('dac_rate_hz', 'playback_channels', 'capture_channels'):
            self.whole_only(sr.budget_usb_bandwidth, USB, name, 8000 if name == 'dac_rate_hz' else 2)

    def test_required(self):
        for name in USB:
            self.missing(sr.budget_usb_bandwidth, USB, name)

    def test_unknown_mode(self):
        self.refuses_each(sr.budget_usb_bandwidth, USB, 'usb_mode', (*NOT_TEXTS, 'uac3', 'UAC1'))

    def test_unknown_formats(self):
        for name in ('playback_format', 'capture_format'):
            self.refuses_each(sr.budget_usb_bandwidth, USB, name, (*NOT_TEXTS, 'S24_LE', 's16_le', 'F64_LE'))

    def test_the_defaults(self):
        self.assertEqual(sr.budget_usb_bandwidth(USB)['inputs'], {
            'usb_mode': 'auto', 'dac_rate_hz': 48000, 'playback_channels': 2, 'playback_format': 'S24_3_LE',
            'capture_channels': 0, 'capture_format': 'S24_3_LE'})


class BitDepthTests(Case):
    def test_16_bits(self):
        report = bits('S16_LE', 'S16_LE')
        self.assertEqual((report['theoretical_snr_db'], report['noise_floor_dbfs']), (98.08, -98.08))

    def test_24_bits(self):
        self.assertEqual(bits()['theoretical_snr_db'], 146.24)

    def test_32_bits(self):
        self.assertEqual(bits(playback='S32_LE')['theoretical_snr_db'], 194.4)

    def test_every_playback_format(self):
        for form in BYTES:
            with self.subTest(form=form):
                self.assertEqual(bits(playback=form)['theoretical_snr_db'], SNR[form])

    def test_every_source_format(self):
        for form, snr in SNR.items():
            with self.subTest(form=form):
                self.assertEqual(bits(form)['source_snr_db'], snr)

    def test_float64_inside_covers_every_format(self):
        for form in BYTES:
            report = bits(playback=form)
            self.assertEqual((report['internal_snr_db'], status(report, 'dsp_headroom')), (320.82, 'pass'))

    def test_float32_inside(self):
        for form, headroom, expected in (('S16_LE', 48.16, 'pass'), ('S24_3_LE', 0, 'pass'),
                                         ('S32_LE', -48.16, 'warn')):
            with self.subTest(form=form):
                report = bits(playback=form, internal_format='F32_LE')
                self.assertAlmostEqual(report['dsp_headroom_db'], headroom, places=6)
                self.assertEqual(status(report, 'dsp_headroom'), expected)

    def test_a_good_chain_passes(self):
        self.verdict(bits(), 'pass')

    def test_nothing_fails(self):
        self.verdict(bits('F64_LE', 'S16_LE', digital_volume_db=-150), 'warn')


class DitherTests(Case):
    def needs(self, report, expected):
        self.assertIs(report['dither_needed'], expected)
        self.assertEqual(report['recommended_dither'],
                         {'type': 'Flat', 'bits': 16, 'amplitude': 2.0} if expected else None)

    def test_more_bits_to_16_without_dither(self):
        for source in ('S24_3_LE', 'S24_4_LE', 'S32_LE', 'F32_LE', 'F64_LE'):
            with self.subTest(source=source):
                report = bits(source, 'S16_LE', processed=False)
                self.needs(report, True)
                self.assertEqual(status(report, 'dither'), 'warn')
                self.assertTrue(advised(report, 'Dither filter of 16 bits'))

    def test_with_dither(self):
        report = bits('S24_3_LE', 'S16_LE', dither=True)
        self.needs(report, True)
        self.verdict(report, 'pass')

    def test_16_bits_through_a_dsp(self):
        report = bits('S16_LE', 'S16_LE')
        self.needs(report, True)
        self.assertEqual(status(report, 'dither'), 'warn')

    def test_16_bits_untouched(self):
        report = bits('S16_LE', 'S16_LE', processed=False)
        self.needs(report, False)
        self.verdict(report, 'pass')

    def test_16_bits_turned_down(self):
        self.needs(bits('S16_LE', 'S16_LE', processed=False, digital_volume_db=-1), True)

    def test_24_and_32_bits_need_none(self):
        for form in ('S24_3_LE', 'S24_4_LE', 'S32_LE', 'F32_LE'):
            report = bits('F64_LE', form)
            self.needs(report, False)
            self.assertEqual(status(report, 'dither'), 'pass')

    def test_a_report_shares_no_filter(self):
        bits('S24_3_LE', 'S16_LE')['recommended_dither'].clear()
        self.needs(bits('S24_3_LE', 'S16_LE'), True)


class VolumeTests(Case):
    def effective(self, expected, level, *args, **changes):
        report = bits(*args, dither=True, **changes)
        self.assertAlmostEqual(report['effective_snr_db'], expected, places=6)
        self.assertEqual(status(report, 'effective_snr'), level)
        return report

    def test_minus_30_into_16_bits(self):
        report = self.effective(68.08, 'warn', 'S16_LE', 'S16_LE', digital_volume_db=-30)
        self.assertTrue(advised(report, 'Play in a 24-bit format'))
        self.assertTrue(advised(report, 'turn down the analogue gain'))

    def test_minus_30_into_24_bits(self):
        report = self.effective(116.24, 'pass', digital_volume_db=-30)
        self.assertEqual(report['limited_by'], 'playback')

    def test_full_volume_into_16_bits(self):
        self.effective(98.08, 'pass', 'S24_3_LE', 'S16_LE')

    def test_exactly_90_passes(self):
        self.effective(90, 'pass', 'S16_LE', 'S16_LE', digital_volume_db=-8.08)

    def test_just_below_90_warns(self):
        self.effective(89.999, 'warn', 'S16_LE', 'S16_LE', digital_volume_db=-8.081)

    def test_24_bits_turned_down_a_lot(self):
        report = self.effective(86.24, 'warn', digital_volume_db=-60)
        self.assertTrue(advised(report, 'Attenuate less'))

    def test_the_source_can_limit(self):
        self.assertEqual(self.effective(98.08, 'pass', 'S16_LE')['limited_by'], 'source')

    def test_the_attenuation_is_only_named_if_it_limits(self):
        for source, named in (('S16_LE', False), ('S24_3_LE', True)):
            report = bits(source, digital_volume_db=-20)
            message = next(item for item in report['checks'] if item['name'] == 'effective_snr')['message']
            self.assertEqual('20 dB of digital attenuation' in message, named)

    def test_the_internal_format_can_limit(self):
        report = self.effective(146.24, 'pass', 'S32_LE', 'S32_LE', internal_format='F32_LE')
        self.assertEqual(report['limited_by'], 'internal')


class BitDepthInputTests(Case):
    def test_volume_limits(self):
        self.keeps_limits(sr.evaluate_bit_depth, BITS, 'digital_volume_db', (-150, 0))
        self.refuses_each(sr.evaluate_bit_depth, BITS, 'digital_volume_db', (0.001, -150.001, 30))

    def test_required(self):
        for name in BITS:
            self.missing(sr.evaluate_bit_depth, BITS, name)

    def test_unknown_formats(self):
        for name in ('source_format', 'internal_format', 'playback_format'):
            self.refuses_each(sr.evaluate_bit_depth, BITS, name, (*NOT_TEXTS, 'S24_LE', 16, 24))

    def test_no_integer_inside(self):
        self.refuses_each(sr.evaluate_bit_depth, BITS, 'internal_format', ('S16_LE', 'S32_LE'))

    def test_no_float64_dac(self):
        self.refuses_each(sr.evaluate_bit_depth, BITS, 'playback_format', ('F64_LE',))

    def test_flags(self):
        for name in ('processed', 'dither'):
            self.refuses_each(sr.evaluate_bit_depth, BITS, name, NOT_FLAGS)


class RefusalTests(Case):
    FUNCTIONS = ((sr.analyze_sample_rates, RATES), (sr.recommend_resampler, RESAMPLER), (sr.plan_clock_domains, CLOCKS),
                 (sr.budget_usb_bandwidth, USB), (sr.evaluate_bit_depth, BITS))

    def test_no_dict(self):
        for function, _ in self.FUNCTIONS:
            for bad in (None, [], (), 'text', 1, 1.5, True):
                with self.subTest(function=function.__name__, bad=bad):
                    self.assertIn('must be an object', self.refused(function, bad))

    def test_an_empty_dict(self):
        for function, _ in self.FUNCTIONS:
            self.refused(function, {}, 'missing_field')

    def test_an_unknown_field(self):
        for function, spec in self.FUNCTIONS:
            for value in (1, None):
                self.assertIn('surprise', self.refused(function, {**spec, 'surprise': value}, 'unknown_field'))

    def test_odd_field_names(self):
        for function, spec in self.FUNCTIONS:
            for key in (1, None, (1,), 'a\nb', 'x' * 65):
                self.assertIn('field name', self.refused(function, {**spec, key: 1}))

    def test_cyclic_deep_and_oversized(self):
        ring = []
        ring.append(ring)
        for function, spec in self.FUNCTIONS:
            for bad in (ring, [0] * 5000, 'x' * 10001, 1 << 65):
                self.refused(function, {**spec, 'extra': bad}, 'too_large')

    def test_a_subclass_of_dict(self):
        class Row(dict):
            pass
        for function, spec in self.FUNCTIONS:
            self.assertIn('not plain JSON', self.refused(function, Row(spec)))

    def test_none_is_not_given(self):
        for function, spec in self.FUNCTIONS:
            report = function(spec)
            blank = {**dict.fromkeys(report['inputs']), **spec}
            self.assertEqual(function(blank), report)

    def test_the_error_is_a_value_error(self):
        self.assertTrue(issubclass(sr.SampleRateAdvisorError, ValueError))
        self.assertEqual(sr.SampleRateAdvisorError('x').code, 'invalid_argument')

    def test_the_error_payload(self):
        self.assertEqual(sr.error_payload(sr.SampleRateAdvisorError('text', 'code')),
                         {'code': 'code', 'message': 'text', 'applied': False, 'live_sound_changed': False})


class ReportTests(Case):
    def test_the_common_fields(self):
        for function, spec in RUNS:
            with self.subTest(spec=spec):
                report = function(spec)
                self.assertLessEqual(REPORT_KEYS, set(report))
                self.assertEqual(report['schema_version'], 1)
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)
                self.assertIn('nothing was changed', report['safety_note'])

    def test_the_kinds(self):
        self.assertEqual([report['kind'] for report in (rates(), clocks(), resampler(), usb(), bits(), audit())],
                         [*SECTIONS, 'sample_rate_audit'])

    def test_plain_json(self):
        for function, spec in RUNS:
            report = function(spec)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_the_verdict_matches_the_issues(self):
        for function, spec in RUNS:
            report = function(spec)
            levels = {issue['severity'] for issue in report['issues']}
            self.verdict(report, 'fail' if 'fail' in levels else 'warn' if levels else 'pass')
            self.assertEqual(len(report['issues']), len(report['warnings']) + len(report['violations']))

    def test_every_issue_has_advice(self):
        for function, spec in RUNS:
            report = function(spec)
            for issue in report['issues']:
                self.assertIn(issue['recommendation'], report['recommendations'])

    def test_no_advice_twice(self):
        for function, spec in RUNS:
            advice = function(spec)['recommendations']
            self.assertEqual(len(advice), len(set(advice)))

    def test_the_input_is_not_changed(self):
        for function, spec in RUNS:
            before = copy.deepcopy(spec)
            function(spec)
            self.assertEqual(repr(spec), repr(before))

    def test_the_same_input_gives_the_same_report(self):
        for function, spec in RUNS:
            self.assertEqual(json.dumps(function(copy.deepcopy(spec))), json.dumps(function(spec)))

    def test_the_inputs_can_be_given_again(self):
        for function, spec in RUNS[:SECTION_RUNS]:
            report = function(spec)
            self.assertEqual(function(report['inputs']), report)


class AuditTests(Case):
    def test_a_good_chain(self):
        for report in (audit(), sr.audit_sample_rate_chain(FULL)):
            self.verdict(report, 'pass')
            self.assertEqual([(item['name'], item['status']) for item in report['checks']],
                             [(name, 'pass') for name in AUDIT_CHECKS])

    def test_full_has_every_field(self):
        self.assertEqual(set(FULL), set(sr._AUDIT_FIELDS))

    def test_the_settings_for_one_clock(self):
        self.assertEqual(audit()['recommended_camilladsp'], {
            'samplerate': 48000, 'capture_samplerate': 48000, 'chunksize': 1024, 'resampler': None,
            'enable_rate_adjust': False, 'target_level': 1024, 'adjust_period': 10, 'format': 'S24_3_LE',
            'dither': None})

    def test_the_settings_for_spdif_at_another_rate(self):
        report = audit(source_rate_hz=44100, dac_rate_hz=96000, capture_type='spdif', playback_format='S16_LE')
        self.verdict(report, 'warn')
        self.assertEqual(report['recommended_camilladsp'], {
            'samplerate': 96000, 'capture_samplerate': 44100, 'chunksize': 2048,
            'resampler': {'type': 'AsyncSinc', 'profile': 'Balanced'}, 'enable_rate_adjust': True, 'target_level': 4096,
            'adjust_period': 5, 'format': 'S16_LE', 'dither': {'type': 'Flat', 'bits': 16, 'amplitude': 2.0}})

    def test_equal_rates_with_two_clocks_get_a_resampler(self):
        report = audit(capture_type='adc')
        self.verdict(report, 'pass')
        self.assertEqual(report['recommended_camilladsp']['resampler'], {'type': 'AsyncSinc', 'profile': 'Balanced'})

    def test_a_loopback_with_its_own_clock_needs_no_resampler(self):
        found = audit(capture_type='loopback', clock_relation='independent')['recommended_camilladsp']
        self.assertEqual((found['enable_rate_adjust'], found['resampler']), (True, None))

    def test_the_quality_reaches_the_resampler(self):
        found = audit(capture_type='adc', quality='accurate')['recommended_camilladsp']
        self.assertEqual(found['resampler']['profile'], 'Accurate')

    def test_the_settings_fit_the_last_stage(self):
        report = audit(source_rate_hz=44100, stage_rates_hz=[48000], dac_rate_hz=44100)
        found = report['recommended_camilladsp']
        self.assertEqual((found['capture_samplerate'], found['samplerate']), (48000, 44100))
        self.assertIsNotNone(found['resampler'])
        self.verdict(report, 'warn')

    def test_the_settings_use_the_dac_rate(self):
        self.assertEqual(audit(processing_rate_hz=96000)['recommended_camilladsp']['samplerate'], 48000)

    def test_a_resampler_counts_as_processing(self):
        sound = {'source_format': 'S16_LE', 'playback_format': 'S16_LE', 'processed': False}
        self.verdict(audit(**sound), 'pass')
        for change in ({'source_rate_hz': 96000}, {'capture_type': 'adc'}):
            report = audit(**sound, **change)
            self.assertEqual(status(report, 'bit_depth'), 'warn')
            self.assertIsNotNone(report['recommended_camilladsp']['dither'])

    def test_warnings(self):
        for section, changes in (('sample_rates', {'source_rate_hz': 44100}),
                                 ('clock_domains', {'current_enable_rate_adjust': True}),
                                 ('usb_bandwidth', {'usb_mode': 'uac1', 'playback_channels': 6}),
                                 ('bit_depth', {'digital_volume_db': -100})):
            with self.subTest(section=section):
                report = audit(**changes)
                self.verdict(report, 'warn')
                self.assertEqual({issue['check'] for issue in report['issues']}, {section})
                self.assertTrue(report['warnings'][0].startswith(f'{section}.'))
                self.assertIsNotNone(report['recommended_camilladsp'])

    def test_rate_adjust_off_fails_but_the_settings_are_given(self):
        report = audit(capture_type='toslink', current_enable_rate_adjust=False)
        self.verdict(report, 'fail')
        self.assertIs(report['recommended_camilladsp']['enable_rate_adjust'], True)

    def test_too_much_for_usb_fails_without_settings(self):
        report = audit(usb_mode='uac1', playback_channels=8)
        self.verdict(report, 'fail')
        self.assertIsNone(report['recommended_camilladsp'])
        self.assertEqual(report['bandwidth'],
                         {'usb_mode': 'uac1', 'total_mbps': 9.216, 'usable_mbps': 8.5, 'utilization_pct': 108.423529})

    def test_a_dac_without_usb(self):
        report = audit(usb_mode='none', playback_channels=64)
        self.verdict(report, 'pass')
        self.assertEqual((report['bandwidth']['usb_mode'], report['bandwidth']['usable_mbps']), (None, None))

    def test_a_dac_without_usb_is_still_validated(self):
        self.verdict(audit(usb_mode='none', playback_channels=0), 'fail')

    def test_the_dynamic_range_summary(self):
        self.assertEqual(audit(digital_volume_db=-30)['dynamic_range'], {
            'playback_bits': 24, 'theoretical_snr_db': 146.24, 'noise_floor_dbfs': -146.24, 'effective_snr_db': 116.24,
            'dsp_headroom_db': 174.58})

    def test_the_sections_are_the_reports(self):
        found = audit()['sections']
        self.assertEqual(found, {'sample_rates': rates(), 'clock_domains': clocks(), 'usb_bandwidth': usb(),
                                 'bit_depth': bits(), 'resampler': resampler()})

    def test_advice_for_failures_comes_first(self):
        report = audit(source_rate_hz=44100, usb_mode='uac1', playback_channels=8)
        self.assertIn('Use fewer channels', report['recommendations'][0])

    def test_required_fields(self):
        for name in ('source_rate_hz', 'dac_rate_hz', 'capture_type', 'source_format', 'playback_format'):
            with self.subTest(name=name):
                report = sr.audit_sample_rate_chain({key: item for key, item in CHAIN.items() if key != name})
                self.verdict(report, 'fail')
                self.assertTrue(any(f'spec.{name}: is required' in text for text in report['violations']))
                self.assertIsNone(report['recommended_camilladsp'])


class HostileAuditTests(Case):
    def fails_closed(self, spec):
        try:
            report = sr.audit_sample_rate_chain(spec)
        except Exception as error:
            self.fail(f'raised {error!r}')
        self.verdict(report, 'fail')
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertIsNone(report['recommended_camilladsp'])
        self.assertTrue(report['issues'])
        self.assertTrue(report['recommendations'])
        self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)
        json.dumps(report, allow_nan=False)
        return report

    def test_junk_for_the_spec(self):
        for junk in JUNK:
            with self.subTest(junk=repr(junk)[:40]):
                report = self.fails_closed(junk)
                self.assertEqual(report['sections'], dict.fromkeys(SECTIONS))
                self.assertEqual((report['bandwidth'], report['dynamic_range']), (None, None))

    def test_junk_in_every_field(self):
        for field in FULL:
            for junk in (NAN, INF, -INF, {}, [NAN], object(), 10 ** 400, 'text', -1000, 1.5):
                with self.subTest(field=field, junk=repr(junk)[:40]):
                    self.fails_closed({**FULL, field: junk})

    def test_booleans_for_numbers(self):
        for field in ('source_rate_hz', 'processing_rate_hz', 'dac_rate_hz', 'base_chunksize', 'playback_channels',
                      'capture_channels', 'digital_volume_db'):
            for junk in (True, False):
                self.fails_closed({**FULL, field: junk})

    def test_an_unknown_field(self):
        self.assertIn('surprise: unknown field', self.fails_closed({**CHAIN, 'surprise': 1})['violations'][0])

    def test_derived_fields_are_not_accepted(self):
        for name in ('rate_adjust', 'clock_tunable', 'capture_rate_hz'):
            self.fails_closed({**CHAIN, name: FULL['dac_rate_hz']})

    def test_a_refused_section_leaves_the_others(self):
        report = self.fails_closed({**CHAIN, 'dither': 'yes'})
        self.assertEqual([name for name in SECTIONS if report['sections'][name] is None], ['bit_depth'])

    def test_a_summary_is_none_if_its_own_section_is_refused(self):
        # The bandwidth needs the DAC rate but not the source rate, and the dynamic range needs neither.
        for field, bandwidth, dynamic_range in (
                ('source_rate_hz', True, True), ('processing_rate_hz', True, True), ('dac_rate_hz', False, True),
                ('playback_channels', False, True), ('source_format', True, False), ('playback_format', False, False)):
            with self.subTest(field=field):
                report = self.fails_closed({**CHAIN, field: True})
                self.assertEqual(report['bandwidth'], audit()['bandwidth'] if bandwidth else None)
                self.assertEqual(report['dynamic_range'], audit()['dynamic_range'] if dynamic_range else None)

    def test_refused_rates_skip_the_resampler(self):
        report = self.fails_closed({**CHAIN, 'source_rate_hz': 0})
        self.assertEqual(status(report, 'resampler'), 'skipped')

    def test_cyclic_deep_and_oversized(self):
        cycle, deep = {}, []
        cycle['quality'] = cycle
        for _ in range(5000):
            deep = [deep]
        for bad in (cycle, deep, [0] * 50000, 'x' * 600000, 1 << 5000):
            self.fails_closed(bad)
            self.fails_closed({**CHAIN, 'quality': bad})

    def test_odd_field_names(self):
        for key in (1, None, (1,), 'a\nb', '\ud800', 'x' * 10000):
            self.fails_closed({**CHAIN, key: 1})

    def test_subclasses_of_plain_types(self):
        class Whole(int):
            pass

        class Text(str):
            pass
        self.fails_closed({**CHAIN, 'dac_rate_hz': Whole(48000)})
        self.fails_closed({**CHAIN, 'capture_type': Text('streamer')})

    def test_random_values_never_raise(self):
        pick = random.Random(133)
        values = (*JUNK, *sr.CAPTURE_TYPES, *sr.FORMATS, *sr.USB_MODES, 'fast', 44100, 48000, 96000, 2, -1, [44100])
        for _ in range(2000):
            spec = {**FULL, **{pick.choice(tuple(FULL)): pick.choice(values) for _ in range(pick.randrange(4))}}
            report = sr.audit_sample_rate_chain(spec)
            json.dumps(report, allow_nan=False)
            self.assertIn(report['verdict'], ('pass', 'warn', 'fail'))

    def test_an_unexpected_error_in_a_section(self):
        for error in (RuntimeError, RecursionError, MemoryError):
            broken = (mock.Mock(side_effect=error('secret')), ())
            with mock.patch.dict(sr._SECTIONS, {'usb_bandwidth': broken}):
                report = self.fails_closed(CHAIN)
            self.assertIn(error.__name__, report['violations'][0])
            self.assertNotIn('secret', json.dumps(report))

    def test_an_unexpected_error_outside_of_a_section(self):
        with mock.patch.object(sr, '_audit', side_effect=RuntimeError('secret')):
            report = self.fails_closed(CHAIN)
        self.assertIn('RuntimeError', report['violations'][0])
        self.assertNotIn('secret', json.dumps(report))


class CommandLineTests(Case):
    def run_main(self, text=None, argv=()):
        out = io.StringIO()
        with mock.patch('sys.stdin', io.StringIO(text)), contextlib.redirect_stdout(out):
            code = sr.main(list(argv))
        return code, json.loads(out.getvalue())

    def refuses(self, code, *args):
        found, payload = self.run_main(*args)
        self.assertEqual((found, payload['code'], payload['applied']), (2, code, False))

    def test_pass(self):
        self.assertEqual(self.run_main(json.dumps(CHAIN)), (0, audit()))

    def test_warn(self):
        code, report = self.run_main(json.dumps({**CHAIN, 'source_rate_hz': 44100}), ['-'])
        self.assertEqual((code, report['status']), (0, 'warn'))

    def test_fail(self):
        code, report = self.run_main(json.dumps({**CHAIN, 'usb_mode': 'uac1', 'playback_channels': 64}))
        self.assertEqual((code, report['status']), (1, 'fail'))

    def test_invalid_values(self):
        for text in ('null', '[]', '{}', '{"source_rate_hz": NaN}', json.dumps({**CHAIN, 'surprise': 1})):
            code, report = self.run_main(text)
            self.assertEqual((code, report['status']), (1, 'fail'))

    def test_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'chain.json'
            path.write_text(json.dumps(CHAIN), encoding='utf-8')
            self.assertEqual(self.run_main('', [str(path)]), (0, audit()))
            self.assertEqual([item.name for item in Path(folder).iterdir()], ['chain.json'])

    def test_unreadable_files(self):
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / 'binary.json'
            binary.write_bytes(b'\xff\xfe\x00')
            for path in (folder, f'{folder}/missing.json', str(binary)):
                self.refuses('unreadable', '', [path])

    def test_no_json(self):
        for text in ('', '{', 'text', '{} {}', '[' * 200000):
            self.refuses('invalid_json', text)

    def test_a_field_twice(self):
        self.refuses('invalid_json', '{"dac_rate_hz": 48000, "dac_rate_hz": 96000}')

    def test_too_large(self):
        self.refuses('too_large', ' ' * (1024 * 1024 + 1))

    def test_wrong_arguments(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            sr.main(['one', 'two'])
        self.assertEqual(caught.exception.code, 2)

    def test_as_a_module(self):
        for changes, code in (({}, 0), ({'capture_type': 'unknown'}, 1)):
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.sample_rate_advisor', '-'], cwd=ROOT,
                                  input=json.dumps({**CHAIN, **changes}), capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, done.stderr), (code, ''))
            self.assertEqual(json.loads(done.stdout)['ok'], code == 0)


class PurityTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))
    COMMAND_LINE = ('_load', 'main')

    def names(self, tree):
        return ({node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
                | {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)})

    def test_only_four_standard_modules_are_imported(self):
        names = set()
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.fail(f'unexpected import from {node.module}')
        self.assertEqual(names, {'argparse', 'json', 'math', 'sys'})

    def test_no_name_that_reaches_outside(self):
        self.assertFalse(self.names(self.TREE) & {'socket', 'subprocess', 'os', 'exec', 'eval', '__import__', 'input',
                                                  'environ', 'urlopen', 'Path', 'write', 'write_text', 'system'})

    def test_only_the_command_line_reads_and_prints(self):
        for node in self.TREE.body:
            if isinstance(node, ast.FunctionDef) and node.name not in self.COMMAND_LINE:
                self.assertFalse(self.names(node) & {'open', 'print', 'sys', 'stdin', 'argparse'}, node.name)

    def test_the_file_is_opened_for_reading_only(self):
        calls = [node for node in ast.walk(self.TREE) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == 'open']
        self.assertEqual(len(calls), 1)
        self.assertEqual((len(calls[0].args), [item.arg for item in calls[0].keywords]), (1, ['encoding']))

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
        self.assertEqual(public, PUBLIC)

    def test_every_function_takes_one_spec(self):
        for function in {function for function, _ in RUNS}:
            self.assertEqual(list(inspect.signature(function).parameters), ['spec'])

    def test_the_docstring_has_the_choices(self):
        for name in (*sr.CAPTURE_TYPES, *sr.USB_MODES, *sr.FORMATS, *sr.CLOCK_RELATIONS[1:], *sr._AUDIT_FIELDS):
            if name not in ('source_format', 'internal_format', 'playback_format', 'capture_format', 'processed',
                            'dither', 'usb_mode'):      # described in their functions
                with self.subTest(name=name):
                    self.assertIn(f'``{name}``', sr.__doc__)

    def test_the_docstring_has_the_limits(self):
        text = ' '.join(sr.__doc__.split())
        for part in ('8000 to 768000', '``base_chunksize`` 64 to 8192', '``playback_channels`` 1 to 64',
                     '``capture_channels`` 0 to 64', '``digital_volume_db`` -150 to 0', '8.5 Mbit/s', '300 Mbit/s',
                     '1023 bytes', 'Read-only', '6.02 * bits + 1.76'):
            self.assertIn(part, text)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'sample_rate_advisor.py'"), 1)


class DocumentationTests(Case):
    TEXT = PAGE.read_text(encoding='utf-8')

    def rows(self, start):
        """The rows of the first table behind a text, each as a list of cells."""
        table = re.search(r'^\|.*?(?=\n\n)', self.TEXT[self.TEXT.index(start):], re.DOTALL | re.MULTILINE)[0]
        return [[cell.strip() for cell in line.strip('|').split('|')] for line in table.split('\n')[2:]]

    def test_the_examples_give_the_shown_output(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), self.TEXT.count('```python'))
        self.assertEqual(len(examples), 6)
        for code, shown in examples:
            with self.subTest(code=code[:200]):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    exec(compile(code, str(PAGE), 'exec'), {})
                self.assertEqual(out.getvalue(), shown)

    def test_the_chunk_table(self):
        rows = self.rows('### Chunk size')
        self.assertEqual(len(rows), 6)
        for rate, chunk, chunk_ms, target, target_ms in rows:
            report = clocks('adc', int(rate.split()[0]))
            self.assertEqual((chunk, chunk_ms, target, target_ms), (
                str(report['chunksize']), f"{report['chunk_ms']:.2f} ms", str(report['target_level']),
                f"{report['target_level_ms']:.2f} ms"))

    def test_the_resampler_table(self):
        rows = self.rows('### Resampler for typical')
        self.assertEqual(len(rows), 10)
        for name, kind, *cells in rows:
            capture, dac = map(int, re.match(r'(\d+) to (\d+) Hz', name).groups())
            for quality, cell in zip(('fast', 'balanced', 'accurate'), cells, strict=True):
                report = resampler(capture, dac, quality=quality, rate_adjust='adjust on' in name)
                found = report['resampler']
                self.assertEqual((f"`{report['conversion']}`", ' '.join(f'`{item}`' for item in found.values())
                                  if found else 'None'), (kind, cell))

    def test_the_channel_tables(self):
        for start, duplex in (('Playback only:', False), ('Playback and capture at once', True)):
            rows = self.rows(start)
            self.assertEqual(len(rows), 6)
            for rate, *cells in rows:
                kinds = [(mode, form) for mode in ('uac1', 'uac2') for form in ('S16_LE', 'S24_3_LE', 'S32_LE')]
                for (mode, form), cell in zip(kinds, cells, strict=True):
                    levels = [usb(int(rate.split()[0]), count, form, usb_mode=mode,
                                  capture_channels=count if duplex else 0)['status'] for count in range(1, 65)]
                    passing, playing = levels.count('pass'), 64 - levels.count('fail')
                    with self.subTest(rate=rate, mode=mode, form=form, duplex=duplex):
                        self.assertEqual(cell, f'{passing} / {playing}')
                        self.assertEqual(levels, ['pass'] * passing + ['warn'] * (playing - passing)
                                         + ['fail'] * (64 - playing))

    def test_the_bit_depth_tables(self):
        self.assertEqual(self.rows('| Format | Significant'),
                         [[f'`{form}`', str(sr.FORMATS[form][0]), f'{snr:.2f} dB'] for form, snr in SNR.items()])
        rows = self.rows('| `digital_volume_db` | Into')
        self.assertEqual(len(rows), 6)
        for volume, *cells in rows:
            self.assertEqual(cells, [f"{bits('F64_LE', form, digital_volume_db=int(volume))['effective_snr_db']:.2f} dB"
                                     for form in ('S16_LE', 'S24_3_LE', 'S32_LE')])

    def test_the_input_tables_have_every_field(self):
        for heading, fields in (('Rate', sr._RATE_FIELDS), ('Resampler', sr._RESAMPLER_FIELDS),
                                ('Clock', sr._CLOCK_FIELDS), ('USB', sr._USB_FIELDS),
                                ('Bit depth', sr._BIT_DEPTH_FIELDS)):
            self.assertEqual({row[0] for row in self.rows(f'### {heading} input')}, {f'`{name}`' for name in fields})


if __name__ == '__main__':
    unittest.main()
