"""The latency and codec advisor: chain latency, codec quality, A/V lip-sync and audit.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/latency_codec_advisor.py.
"""
import ast
import copy
import inspect
import json
import math
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import latency_codec_advisor as lc

MODULE = ROOT / 'garage_audio/latency_codec_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, 10 ** 400, -10 ** 400)
NOT_TEXTS = (0, 1, 1.5, True, False, '', 'unknown', [], ['music'], {}, NAN, b'music')
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, -INF, True, False, (), set(), object(), b'bytes', {},
        {1: 2}, {None: None}, 10 ** 400, 1j, len, ValueError('x'))

# Typed in here on their own.
LATENCY_LIMITS = {
    'sample_rate_hz': (8000, 384000), 'alsa_period_frames': (1, 65536), 'alsa_periods': (1, 64),
    'dsp_chunksize': (1, 65536), 'fir_taps': (0, 1048576), 'dac_group_delay_ms': (0, 100),
    'listener_distance_m': (0, 1000), 'extra_buffer_ms': (0, 60000)}
CODEC_LIMITS = {'pipeline_sample_rate_hz': (8000, 384000)}
LIP_SYNC_LIMITS = {'tv_video_delay_ms': (0, 5000), 'audio_chain_ms': (0, 10000), 'tolerance_ms': (0.001, 500)}
TRANSPORTS = {'wired_pcm': 0, 'spotify_connect': 200, 'airplay2': 250, 'airplay2_buffered': 2000, 'snapcast': 1000,
              'bt_aptx_ll': 40, 'bt_aac': 200, 'bt_sbc': 220, 'bt_ldac': 200}
CODECS = {
    'pcm_48k_24': (2304, True, 48000), 'flac_44k_16': (900, True, 44100), 'alac_airplay': (900, True, 44100),
    'spotify_320_ogg': (320, False, 44100), 'aac_256': (256, False, 44100), 'bt_ldac_990': (990, False, 96000),
    'bt_ldac_330': (330, False, 48000), 'bt_aptx_hd': (576, False, 48000), 'bt_aptx_ll': (352, False, 48000),
    'bt_aac': (256, False, 44100), 'bt_sbc': (328, False, 44100)}
BLUETOOTH = tuple(name for name in CODECS if name.startswith('bt_'))
STAGES = ['transport', 'alsa_buffer', 'camilladsp', 'fir', 'dac_group_delay', 'acoustic_flight', 'extra_buffer']
SECTIONS = ('latency', 'codec', 'lip_sync')
AUDIT_CHECKS = ['structure', *SECTIONS]
PUBLIC = {'budget_chain_latency', 'evaluate_codec_quality', 'plan_av_lip_sync_delay', 'audit_latency_codec_plan',
          'error_payload', 'LatencyCodecAdvisorError'}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'verdict', 'checks', 'issues',
               'recommendations', 'warnings', 'violations', 'safety_note'}

# 1 ms of ALSA, 1 of CamillaDSP and 1 of the DAC: 3 ms.
SMALL = {'transport': 'wired_pcm', 'alsa_period_frames': 48, 'alsa_periods': 1, 'dsp_chunksize': 24,
         'listener_distance_m': 0}
# Headphones on an interface with small buffers: 2.666667 + 2.666667 + 0.5 = 5.833333 ms.
MONITOR = {'transport': 'wired_pcm', 'alsa_period_frames': 64, 'alsa_periods': 2, 'dsp_chunksize': 64,
           'dac_group_delay_ms': 0.5, 'listener_distance_m': 0, 'use_case': 'live_monitor'}
# Each of these passes.
CHAIN = {'transport': 'wired_pcm'}
CODEC = {'codec': 'pcm_48k_24'}
SYNC = {'tv_video_delay_ms': 85, 'audio_chain_ms': 67}
PLAN = {'latency': CHAIN, 'codec': CODEC, 'lip_sync': SYNC}
RUNS = (
    (lc.budget_chain_latency, CHAIN),
    (lc.budget_chain_latency, {'transport': 'snapcast', 'fir_taps': 65536, 'use_case': 'tv_video'}),
    (lc.budget_chain_latency, {**CHAIN, 'use_case': 'live_monitor'}),
    (lc.evaluate_codec_quality, CODEC),
    (lc.evaluate_codec_quality, {'codec': 'bt_ldac_990', 'rf_environment': 'congested'}),
    (lc.evaluate_codec_quality, {'codec': 'bt_sbc', 'pipeline_sample_rate_hz': 44100}),
    (lc.plan_av_lip_sync_delay, SYNC),
    (lc.plan_av_lip_sync_delay, {'tv_video_delay_ms': 25, 'audio_chain_ms': 100}),
    (lc.plan_av_lip_sync_delay, {'tv_video_delay_ms': 25, 'audio_chain_ms': 1000, 'tolerance_ms': 5}),
    (lc.audit_latency_codec_plan, PLAN),
    (lc.audit_latency_codec_plan, {'latency': {'transport': 'snapcast', 'use_case': 'tv_video'},
                                   'codec': {'codec': NAN}, 'lip_sync': SYNC}),
    (lc.audit_latency_codec_plan, None),
)
SECTION_RUNS = 9


def chain(**changes):
    return lc.budget_chain_latency({**CHAIN, **changes})


def small(**changes):
    return lc.budget_chain_latency({**SMALL, **changes})


def codec(name='pcm_48k_24', **changes):
    return lc.evaluate_codec_quality({'codec': name, **changes})


def sync(video=85, audio=67, **changes):
    return lc.plan_av_lip_sync_delay({'tv_video_delay_ms': video, 'audio_chain_ms': audio, **changes})


def audit(**changes):
    return lc.audit_latency_codec_plan({**PLAN, **changes})


def status(report, name):
    return next(item for item in report['checks'] if item['name'] == name)['status']


def advised(report, text):
    return any(text in item for item in report['recommendations'])


class Case(unittest.TestCase):
    def refused(self, function, spec, code='invalid_argument'):
        with self.assertRaises(lc.LatencyCodecAdvisorError) as caught:
            function(spec)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.message

    def refuses_each(self, function, spec, name, values):
        for value in values:
            with self.subTest(name=name, value=repr(value)[:40]):
                code = 'too_large' if type(value) is int and value.bit_length() > 64 else 'invalid_argument'
                self.assertIn(name, self.refused(function, {**spec, name: value}, code))

    def keeps_limits(self, function, spec, name, limits):
        for value in limits[name]:
            with self.subTest(name=name, value=value):
                self.assertEqual(function({**spec, name: value})['inputs'][name], value)
        low, high = limits[name]
        step = 1 if type(low) is int else 0.0001
        self.refuses_each(function, spec, name, (low - step, high + step, -1, *NOT_NUMBERS))

    def whole_only(self, function, spec, name, value):
        self.assertEqual(function({**spec, name: value})['inputs'][name], value)
        self.refuses_each(function, spec, name, (float(value), value + 0.5, str(value)))

    def missing(self, function, spec, name):
        for bad in ({key: item for key, item in spec.items() if key != name}, {**spec, name: None}):
            self.assertIn(name, self.refused(function, bad, 'missing_field'))

    def verdict(self, report, expected):
        self.assertEqual((report['verdict'], report['status'], report['ok']), (expected, expected, expected != 'fail'))


class StageTests(Case):
    def stage(self, name, expected, **changes):
        self.assertAlmostEqual(chain(**changes)['stages'][name], expected, places=6)

    def transport(self, name):
        report = chain(transport=name)
        self.assertEqual(report['stages']['transport'], TRANSPORTS[name])
        # 16 + 21.333333 + 1 + 8.746356
        self.assertAlmostEqual(report['total_ms'], TRANSPORTS[name] + 47.079689, places=6)

    def test_wired_pcm(self):
        self.transport('wired_pcm')

    def test_spotify_connect(self):
        self.transport('spotify_connect')

    def test_airplay2(self):
        self.transport('airplay2')

    def test_airplay2_buffered(self):
        self.transport('airplay2_buffered')

    def test_snapcast(self):
        self.transport('snapcast')

    def test_bt_aptx_ll(self):
        self.transport('bt_aptx_ll')

    def test_bt_aac(self):
        self.transport('bt_aac')

    def test_bt_sbc(self):
        self.transport('bt_sbc')

    def test_bt_ldac(self):
        self.transport('bt_ldac')

    def test_the_transport_table(self):
        self.assertEqual(lc.TRANSPORT_LATENCY_MS, TRANSPORTS)

    def test_all_stages_of_the_defaults(self):
        self.assertEqual(chain()['stages'], {
            'transport': 0.0, 'alsa_buffer': 16.0, 'camilladsp': 21.333333, 'fir': 0.0, 'dac_group_delay': 1.0,
            'acoustic_flight': 8.746356, 'extra_buffer': 0.0})

    def test_the_order_of_the_stages(self):
        self.assertEqual(list(chain()['stages']), STAGES)

    def test_alsa_buffer(self):
        self.stage('alsa_buffer', 1024 / 44.1, sample_rate_hz=44100, alsa_period_frames=512, alsa_periods=2)

    def test_alsa_buffer_grows_with_the_periods(self):
        self.stage('alsa_buffer', 32, alsa_periods=6)

    def test_camilladsp_counts_two_chunks(self):
        self.stage('camilladsp', 42.666667, dsp_chunksize=1024)

    def test_camilladsp_at_another_rate(self):
        self.stage('camilladsp', 10.666667, sample_rate_hz=96000)

    def test_fir_0_taps(self):
        self.stage('fir', 0, fir_taps=0)

    def test_fir_1_tap(self):
        self.stage('fir', 0, fir_taps=1)

    def test_fir_2_taps(self):
        self.stage('fir', 0.010417, fir_taps=2)         # half a sample

    def test_fir_3_taps(self):
        self.stage('fir', 0.020833, fir_taps=3)         # one sample

    def test_fir_odd(self):
        self.stage('fir', 42.666667, fir_taps=4097)     # 2048 samples

    def test_fir_even(self):
        self.stage('fir', 42.65625, fir_taps=4096)      # 2047.5 samples

    def test_fir_at_another_rate(self):
        self.stage('fir', 46.439909, fir_taps=4097, sample_rate_hz=44100)

    def test_dac_group_delay(self):
        self.stage('dac_group_delay', 0.75, dac_group_delay_ms=0.75)

    def test_acoustic_flight(self):
        self.stage('acoustic_flight', 10, listener_distance_m=3.43)
        self.stage('acoustic_flight', 1000, listener_distance_m=343)

    def test_no_distance(self):
        self.stage('acoustic_flight', 0, listener_distance_m=0)

    def test_extra_buffer(self):
        self.stage('extra_buffer', 123.5, extra_buffer_ms=123.5)

    def test_the_total_is_the_sum(self):
        report = chain(transport='snapcast', sample_rate_hz=96000, alsa_period_frames=480, alsa_periods=4,
                       dsp_chunksize=960, fir_taps=1921, dac_group_delay_ms=2, listener_distance_m=6.86,
                       extra_buffer_ms=5)
        self.assertEqual(report['stages'], dict(zip(STAGES, (1000, 20, 20, 10, 2, 20, 5))))
        self.assertEqual(report['total_ms'], 1077)

    def test_the_small_chain(self):
        self.assertEqual(small()['total_ms'], 3)

    def test_the_largest_chain(self):
        report = lc.budget_chain_latency({'transport': 'airplay2_buffered', **{
            name: high for name, (_, high) in LATENCY_LIMITS.items()}, 'sample_rate_hz': 8000})
        self.assertAlmostEqual(report['total_ms'], 2000 + 524288 + 16384 + 65535.9375 + 100 + 2915.451895 + 60000,
                               places=6)
        self.verdict(report, 'fail')


class LatencyVerdictTests(Case):
    def judged(self, use_case, total, expected):
        report = small(use_case=use_case, extra_buffer_ms=total - 3)
        self.assertAlmostEqual(report['total_ms'], total, places=6)
        self.verdict(report, expected)
        self.assertEqual(status(report, 'total_latency'), expected)

    def test_music_at_500(self):
        self.judged('music', 500, 'pass')

    def test_music_above_500(self):
        self.judged('music', 500.00001, 'warn')

    def test_music_at_2500(self):
        self.judged('music', 2500, 'warn')

    def test_music_above_2500(self):
        self.judged('music', 2500.00001, 'fail')

    def test_tv_at_45(self):
        self.judged('tv_video', 45, 'pass')

    def test_tv_above_45(self):
        self.judged('tv_video', 45.00001, 'warn')

    def test_tv_at_125(self):
        self.judged('tv_video', 125, 'warn')

    def test_tv_above_125(self):
        self.judged('tv_video', 125.00001, 'fail')

    def test_monitor_at_10(self):
        self.judged('live_monitor', 10, 'pass')

    def test_monitor_above_10(self):
        self.judged('live_monitor', 10.00001, 'warn')

    def test_monitor_at_20(self):
        self.judged('live_monitor', 20, 'warn')

    def test_monitor_above_20(self):
        self.judged('live_monitor', 20.00001, 'fail')

    def test_monitoring_with_small_buffers_and_headphones_passes(self):
        report = lc.budget_chain_latency(MONITOR)
        self.assertAlmostEqual(report['total_ms'], 5.833333, places=6)
        self.verdict(report, 'pass')
        self.assertEqual(report['recommendations'], [])

    def test_monitoring_with_a_near_speaker_passes(self):
        report = lc.budget_chain_latency({**MONITOR, 'listener_distance_m': 1})
        self.assertAlmostEqual(report['total_ms'], 8.748785, places=6)
        self.verdict(report, 'pass')

    def test_monitoring_with_medium_buffers_warns(self):
        report = lc.budget_chain_latency({**MONITOR, 'alsa_period_frames': 128, 'dsp_chunksize': 128,
                                          'listener_distance_m': 1})
        self.assertAlmostEqual(report['total_ms'], 14.082119, places=6)
        self.verdict(report, 'warn')
        self.assertTrue(advised(report, 'monitor in hardware'))

    def test_monitoring_with_the_default_buffers_fails(self):
        report = chain(use_case='live_monitor')
        self.assertAlmostEqual(report['total_ms'], 47.079689, places=6)
        self.verdict(report, 'fail')
        self.assertIn('CamillaDSP chunk size', report['recommendations'][0])
        self.assertTrue(advised(report, 'monitor in hardware'))

    def test_monitoring_without_a_wire_fails(self):
        for name in set(TRANSPORTS) - {'wired_pcm'}:
            with self.subTest(name=name):
                self.verdict(lc.budget_chain_latency({**MONITOR, 'transport': name}), 'fail')

    def test_a_rounding_error_does_not_decide(self):
        self.judged('tv_video', 45.0000001, 'pass')

    def test_music_is_the_default(self):
        report = chain()
        self.assertEqual((report['use_case'], report['thresholds']), ('music', {'pass_ms': 500, 'warn_ms': 2500}))

    def test_thresholds_of_tv_video(self):
        self.assertEqual(chain(use_case='tv_video')['thresholds'], {'pass_ms': 45, 'warn_ms': 125})

    def test_thresholds_of_live_monitor(self):
        self.assertEqual(chain(use_case='live_monitor')['thresholds'], {'pass_ms': 10, 'warn_ms': 20})

    def test_transports_with_music(self):
        for name in TRANSPORTS:
            with self.subTest(name=name):
                self.verdict(chain(transport=name), 'warn' if name in ('airplay2_buffered', 'snapcast') else 'pass')

    def test_a_pass_needs_no_advice(self):
        self.assertEqual((chain()['issues'], chain()['recommendations']), ([], []))

    def test_the_largest_stage_comes_first(self):
        report = chain(use_case='tv_video', fir_taps=65536)
        self.assertIn('FIR taps', report['recommendations'][0])
        self.assertEqual(report['issues'][0]['recommendation'], report['recommendations'][0])

    def test_small_stages_get_no_advice(self):
        self.assertFalse(advised(chain(transport='snapcast'), 'speakers closer'))

    def test_every_transport_with_a_delay_has_advice(self):
        for name in set(TRANSPORTS) - {'wired_pcm'}:
            with self.subTest(name=name):
                self.assertTrue(advised(chain(transport=name, use_case='live_monitor'), f'The {name} transport'))

    def test_a_wired_input_is_never_the_trouble(self):
        for use_case in lc.USE_CASES:
            self.assertFalse(advised(chain(use_case=use_case, extra_buffer_ms=9000), 'transport'))

    def test_every_stage_has_advice(self):
        for change, text in (({'alsa_period_frames': 65536}, 'ALSA period'), ({'dsp_chunksize': 65536}, 'chunk size'),
                             ({'fir_taps': 1048576}, 'FIR taps'), ({'extra_buffer_ms': 9000}, 'extra buffer'),
                             ({'listener_distance_m': 1000}, 'speakers closer')):
            with self.subTest(text=text):
                self.assertIn(text, chain(**change)['recommendations'][0])
        self.assertIn('DAC', small(dac_group_delay_ms=100, use_case='tv_video')['recommendations'][0])

    def test_video_points_to_the_lip_sync_plan(self):
        self.assertTrue(advised(small(use_case='tv_video'), 'Give 3 ms as audio_chain_ms'))

    def test_the_lip_sync_plan_takes_the_total_it_is_pointed_to(self):
        for extra, expected in ((9997, True), (9997.001, False), (60000, False)):
            with self.subTest(extra=extra):
                report = small(use_case='tv_video', extra_buffer_ms=extra)
                self.assertEqual(advised(report, 'audio_chain_ms'), expected)
                if expected:
                    self.verdict(sync(0, report['total_ms']), 'fail')

    def test_a_message_does_not_round_down_to_the_bound(self):
        self.assertIn('45.01 ms', small(use_case='tv_video', extra_buffer_ms=42.00001)['warnings'][0])


class LatencyInputTests(Case):
    def limits(self, name):
        self.keeps_limits(lc.budget_chain_latency, CHAIN, name, LATENCY_LIMITS)

    def whole(self, name, value):
        self.whole_only(lc.budget_chain_latency, CHAIN, name, value)

    def test_the_defaults(self):
        self.assertEqual(chain()['inputs'], {
            'transport': 'wired_pcm', 'sample_rate_hz': 48000, 'alsa_period_frames': 256, 'alsa_periods': 3,
            'dsp_chunksize': 512, 'fir_taps': 0, 'dac_group_delay_ms': 1.0, 'listener_distance_m': 3.0,
            'extra_buffer_ms': 0.0, 'use_case': 'music'})

    def test_none_is_the_default(self):
        self.assertEqual(chain(**dict.fromkeys((*LATENCY_LIMITS, 'use_case'))), chain())

    def test_sample_rate_limits(self):
        self.limits('sample_rate_hz')

    def test_period_frames_limits(self):
        self.limits('alsa_period_frames')

    def test_periods_limits(self):
        self.limits('alsa_periods')

    def test_chunksize_limits(self):
        self.limits('dsp_chunksize')

    def test_fir_taps_limits(self):
        self.limits('fir_taps')

    def test_dac_delay_limits(self):
        self.limits('dac_group_delay_ms')

    def test_distance_limits(self):
        self.limits('listener_distance_m')

    def test_extra_buffer_limits(self):
        self.limits('extra_buffer_ms')

    def test_just_outside_of_the_float_limits(self):
        for name in ('dac_group_delay_ms', 'listener_distance_m', 'extra_buffer_ms'):
            self.refuses_each(lc.budget_chain_latency, CHAIN, name, (-0.001, LATENCY_LIMITS[name][1] + 0.001))

    def test_sample_rate_is_whole(self):
        self.whole('sample_rate_hz', 48000)

    def test_period_frames_are_whole(self):
        self.whole('alsa_period_frames', 2)

    def test_periods_are_whole(self):
        self.whole('alsa_periods', 2)

    def test_chunksize_is_whole(self):
        self.whole('dsp_chunksize', 2)

    def test_fir_taps_are_whole(self):
        self.whole('fir_taps', 2)

    def test_a_whole_number_for_a_float(self):
        self.assertIs(type(chain(dac_group_delay_ms=2)['inputs']['dac_group_delay_ms']), float)

    def test_no_negative_zero(self):
        self.assertNotIn('-0.0', json.dumps(chain(extra_buffer_ms=-0.0)))

    def test_transport_is_required(self):
        self.missing(lc.budget_chain_latency, CHAIN, 'transport')

    def test_unknown_transports(self):
        self.refuses_each(lc.budget_chain_latency, CHAIN, 'transport', (*NOT_TEXTS, 'WIRED_PCM', ' wired_pcm'))

    def test_unknown_use_cases(self):
        self.refuses_each(lc.budget_chain_latency, CHAIN, 'use_case', (*NOT_TEXTS, 'Music', 'tv'))


class CodecTableTests(Case):
    def row(self, name):
        report = codec(name)
        self.assertEqual((report['bitrate_kbps'], report['lossless'], report['source_sample_rate_hz']), CODECS[name])
        self.assertEqual(report['codec'], name)

    def test_pcm(self):
        self.row('pcm_48k_24')

    def test_flac(self):
        self.row('flac_44k_16')

    def test_alac(self):
        self.row('alac_airplay')

    def test_spotify(self):
        self.row('spotify_320_ogg')

    def test_aac_256(self):
        self.row('aac_256')

    def test_ldac_990(self):
        self.row('bt_ldac_990')

    def test_ldac_330(self):
        self.row('bt_ldac_330')

    def test_aptx_hd(self):
        self.row('bt_aptx_hd')

    def test_aptx_ll(self):
        self.row('bt_aptx_ll')

    def test_bt_aac(self):
        self.row('bt_aac')

    def test_bt_sbc(self):
        self.row('bt_sbc')

    def test_no_other_codec(self):
        self.assertEqual(set(lc.CODECS), set(CODECS))

    def test_tiers(self):
        self.assertEqual({name: codec(name)['quality_tier'] for name in CODECS}, {
            'pcm_48k_24': 'lossless', 'flac_44k_16': 'lossless', 'alac_airplay': 'lossless', 'spotify_320_ogg': 'high',
            'aac_256': 'high', 'bt_ldac_990': 'high', 'bt_aptx_hd': 'high', 'bt_ldac_330': 'standard',
            'bt_aptx_ll': 'standard', 'bt_aac': 'standard', 'bt_sbc': 'basic'})

    def test_the_tier_is_lossless_only_for_lossless(self):
        for name, (_, lossless, _) in CODECS.items():
            self.assertEqual(codec(name)['quality_tier'] == 'lossless', lossless)

    def test_every_codec_has_an_upgrade_text(self):
        for name, (_, lossless, _) in CODECS.items():
            with self.subTest(name=name):
                report = codec(name)
                self.assertTrue(report['upgrade_recommendation'])
                self.assertEqual(advised(report, report['upgrade_recommendation']), not lossless)

    def test_sbc_is_told_about_better_ones(self):
        text = codec('bt_sbc')['upgrade_recommendation']
        for word in ('aptX', 'LDAC', 'wired'):
            self.assertIn(word, text)


class ResamplingTests(Case):
    def test_each_codec_at_its_own_rate(self):
        for name, (_, _, rate) in CODECS.items():
            with self.subTest(name=name):
                report = codec(name, pipeline_sample_rate_hz=rate, rf_environment='clean')
                self.assertIs(report['resampling_required'], False)
                self.verdict(report, 'pass')

    def test_each_codec_at_another_rate(self):
        for name, (_, _, rate) in CODECS.items():
            with self.subTest(name=name):
                report = codec(name, pipeline_sample_rate_hz=rate + 1, rf_environment='clean')
                self.assertIs(report['resampling_required'], True)
                self.assertEqual(status(report, 'resampling'), 'warn')
                self.verdict(report, 'warn')

    def test_the_default_rate(self):
        for name, (_, _, rate) in CODECS.items():
            self.assertEqual(codec(name)['resampling_required'], rate != 48000)

    def test_the_advice(self):
        report = codec('flac_44k_16')
        self.assertTrue(advised(report, 'Set the pipeline to 44100 Hz'))
        self.assertTrue(advised(report, 'high-quality resampler'))


class RadioTests(Case):
    def radio(self, environment, name):
        report = codec(name, pipeline_sample_rate_hz=CODECS[name][2], rf_environment=environment)
        self.assertEqual(report['verdict'], status(report, 'rf_stability'))
        return report['verdict'], report['rf_risk']

    def test_clean(self):
        for name in BLUETOOTH:
            with self.subTest(name=name):
                self.assertEqual(self.radio('clean', name), ('pass', 'low'))

    def test_moderate(self):
        for name in BLUETOOTH:
            with self.subTest(name=name):
                self.assertEqual(self.radio('moderate', name),
                                 ('warn', 'medium') if name == 'bt_ldac_990' else ('pass', 'low'))

    def test_congested(self):
        for name in BLUETOOTH:
            with self.subTest(name=name):
                self.assertEqual(self.radio('congested', name),
                                 ('fail', 'high') if name == 'bt_ldac_990' else ('warn', 'medium'))

    def test_no_risk_without_bluetooth(self):
        for name in set(CODECS) - set(BLUETOOTH):
            for environment in ('clean', 'moderate', 'congested'):
                with self.subTest(name=name, environment=environment):
                    self.assertEqual(self.radio(environment, name), ('pass', 'none'))

    def test_wifi_is_mentioned_without_bluetooth(self):
        for name in CODECS:
            self.assertEqual(advised(codec(name), 'over Wi-Fi'), name not in BLUETOOTH)

    def test_advice_for_ldac_990(self):
        advice = codec('bt_ldac_990', rf_environment='congested')['issues'][0]['recommendation']
        for word in ('660', '330', 'aptX', 'wired'):
            self.assertIn(word, advice)

    def test_a_failing_radio_and_a_resampler(self):
        report = codec('bt_ldac_990', rf_environment='congested')
        self.verdict(report, 'fail')
        self.assertEqual((len(report['violations']), len(report['warnings'])), (1, 1))


class CodecInputTests(Case):
    def test_the_defaults(self):
        self.assertEqual(codec()['inputs'], {'codec': 'pcm_48k_24', 'pipeline_sample_rate_hz': 48000,
                                             'rf_environment': 'moderate'})

    def test_none_is_the_default(self):
        self.assertEqual(codec(pipeline_sample_rate_hz=None, rf_environment=None), codec())

    def test_rate_limits(self):
        self.keeps_limits(lc.evaluate_codec_quality, CODEC, 'pipeline_sample_rate_hz', CODEC_LIMITS)

    def test_the_rate_is_whole(self):
        self.whole_only(lc.evaluate_codec_quality, CODEC, 'pipeline_sample_rate_hz', 44100)

    def test_codec_is_required(self):
        self.missing(lc.evaluate_codec_quality, CODEC, 'codec')

    def test_unknown_codecs(self):
        self.refuses_each(lc.evaluate_codec_quality, CODEC, 'codec', (*NOT_TEXTS, 'bt_ldac', 'PCM_48K_24'))

    def test_unknown_environments(self):
        self.refuses_each(lc.evaluate_codec_quality, CODEC, 'rf_environment', (*NOT_TEXTS, 'Clean', 'busy'))


class LipSyncTests(Case):
    def planned(self, report, verdict, offset, delay, direction):
        self.verdict(report, verdict)
        self.assertEqual((report['offset_ms'], report['recommended_dsp_delay_ms'], report['direction']),
                         (offset, delay, direction))

    def test_early(self):
        self.planned(sync(85, 25), 'pass', -60, 60, 'audio_early')

    def test_early_within_the_tolerance(self):
        report = sync(85, 80)
        self.planned(report, 'pass', -5, 5, 'audio_early')
        self.assertEqual((report['within_tolerance'], report['residual_offset_ms']), (True, 0))
        self.assertTrue(any('within the tolerance' in text for text in report['recommendations']))

    def test_early_at_the_tolerance(self):
        self.planned(sync(85, 70), 'pass', -15, 15, 'audio_early')
        report = sync(85, 69.999)
        self.planned(report, 'pass', -15.001, 15.001, 'audio_early')
        self.assertEqual((report['within_tolerance'], report['residual_offset_ms']), (False, 0))

    def test_very_early(self):
        self.planned(sync(5000, 0), 'pass', -5000, 5000, 'audio_early')

    def test_early_audio_gets_the_delay_as_advice(self):
        self.assertTrue(advised(sync(85, 24.5), 'Set a delay of 60.5 ms'))

    def test_the_delay_leaves_nothing(self):
        self.assertEqual(sync(85, 25)['residual_offset_ms'], 0)

    def test_aligned(self):
        report = sync(85, 85)
        self.planned(report, 'pass', 0, 0, 'aligned')
        self.assertEqual(report['recommendations'], [])

    def test_both_zero(self):
        self.planned(sync(0, 0), 'pass', 0, 0, 'aligned')

    def test_late_within_the_tolerance(self):
        report = sync(25, 35)
        self.planned(report, 'pass', 10, 0, 'audio_late')
        self.assertEqual((report['within_tolerance'], report['residual_offset_ms']), (True, 10))

    def test_at_the_tolerance(self):
        self.planned(sync(25, 40), 'pass', 15, 0, 'audio_late')

    def test_above_the_tolerance(self):
        report = sync(25, 40.001)
        self.planned(report, 'warn', 15.001, 0, 'audio_late')
        self.assertIs(report['within_tolerance'], False)

    def test_another_tolerance(self):
        self.verdict(sync(25, 30, tolerance_ms=5), 'pass')
        self.verdict(sync(25, 30.001, tolerance_ms=5), 'warn')

    def test_at_125(self):
        self.planned(sync(25, 150), 'warn', 125, 0, 'audio_late')

    def test_above_125(self):
        self.planned(sync(25, 150.001), 'fail', 125.001, 0, 'audio_late')

    def test_a_wide_tolerance_passes_with_advice(self):
        report = sync(0, 200, tolerance_ms=200)
        self.verdict(report, 'pass')
        self.assertTrue(advised(report, 'smaller tolerance'))
        self.verdict(sync(0, 200.001, tolerance_ms=200), 'fail')

    def test_a_wide_tolerance_for_early_audio_passes_with_advice(self):
        report = sync(200, 0, tolerance_ms=200)
        self.planned(report, 'pass', -200, 200, 'audio_early')
        self.assertTrue(advised(report, 'smaller tolerance'))
        self.assertFalse(advised(sync(45, 0, tolerance_ms=200), 'smaller tolerance'))

    def test_the_tolerance_is_rounded_like_the_offset(self):
        self.verdict(sync(0, 5.0000007, tolerance_ms=5.0000007), 'pass')

    def test_a_message_has_the_exact_offset(self):
        self.assertIn('15.001 ms late, within the tolerance of 15.001 ms',
                      sync(0, 15.001, tolerance_ms=15.001)['checks'][0]['message'])
        self.assertIn('0.000001 ms late', sync(0, 0.000001)['checks'][0]['message'])

    def test_a_rounding_error_does_not_decide(self):
        self.assertGreater(0.1 + 0.2, 0.3)
        self.planned(sync(0, 0.1 + 0.2, tolerance_ms=0.3), 'pass', 0.3, 0, 'audio_late')

    def test_late_audio_is_never_delayed(self):
        for late in (0.001, 1, 15, 16, 125, 126, 5000):
            self.assertEqual(sync(100, 100 + late)['recommended_dsp_delay_ms'], 0)

    def test_the_delay_is_never_negative(self):
        for video in range(0, 200, 7):
            for audio in range(0, 200, 11):
                early = video - audio
                self.assertEqual(sync(video, audio)['recommended_dsp_delay_ms'], max(early, 0))

    def test_what_helps_late_audio(self):
        for audio in (100, 500):
            report = sync(25, audio)
            for word in ('cannot advance', 'Bluetooth', 'aptX Low Latency', 'AirPlay', 'Snapcast', 'FIR taps',
                         'A/V sync', 'delay the picture'):
                with self.subTest(audio=audio, word=word):
                    self.assertTrue(advised(report, word))

    def test_bt1359_status(self):
        for offset, expected in ((0, 'undetectable'), (-45, 'undetectable'), (-45.001, 'acceptable'),
                                 (-90, 'acceptable'), (-90.001, 'unacceptable'), (125, 'undetectable'),
                                 (125.001, 'acceptable'), (185, 'acceptable'), (185.001, 'unacceptable')):
            with self.subTest(offset=offset):
                self.assertEqual(sync(1000, 1000 + offset)['bt1359_status'], expected)

    def test_with_the_total_of_a_chain(self):
        total = chain()['total_ms']
        self.assertAlmostEqual(sync(85, total)['recommended_dsp_delay_ms'], 37.920311, places=6)


class LipSyncInputTests(Case):
    def limits(self, name):
        self.keeps_limits(lc.plan_av_lip_sync_delay, SYNC, name, LIP_SYNC_LIMITS)

    def test_video_limits(self):
        self.limits('tv_video_delay_ms')

    def test_audio_limits(self):
        self.limits('audio_chain_ms')

    def test_tolerance_limits(self):
        self.limits('tolerance_ms')

    def test_no_zero_tolerance(self):
        self.refuses_each(lc.plan_av_lip_sync_delay, SYNC, 'tolerance_ms', (0, 0.0, -0.0, -15))

    def test_video_is_required(self):
        self.missing(lc.plan_av_lip_sync_delay, SYNC, 'tv_video_delay_ms')

    def test_audio_is_required(self):
        self.missing(lc.plan_av_lip_sync_delay, SYNC, 'audio_chain_ms')

    def test_the_default_tolerance(self):
        self.assertEqual(sync()['inputs'], {'tv_video_delay_ms': 85, 'audio_chain_ms': 67, 'tolerance_ms': 15})
        self.assertEqual(sync(tolerance_ms=None), sync())


class RefusalTests(Case):
    FUNCTIONS = ((lc.budget_chain_latency, CHAIN), (lc.evaluate_codec_quality, CODEC),
                 (lc.plan_av_lip_sync_delay, SYNC))

    def test_no_dict(self):
        for function, _ in self.FUNCTIONS:
            for junk in JUNK:
                if type(junk) is not dict:
                    with self.subTest(function=function.__name__, junk=repr(junk)[:40]):
                        self.refused(function, junk, 'too_large' if junk == 10 ** 400 else 'invalid_argument')

    def test_an_empty_dict(self):
        for function, _ in self.FUNCTIONS:
            self.refused(function, {}, 'missing_field')

    def test_an_unknown_field(self):
        for function, spec in self.FUNCTIONS:
            for value in (1, None):
                self.assertIn('spec.surprise', self.refused(function, {**spec, 'surprise': value}, 'unknown_field'))

    def test_odd_field_names(self):
        for function, spec in self.FUNCTIONS:
            for key in (1, None, (1,), 'a\nb', '\ud800', 'x' * 65):
                self.refused(function, {**spec, key: 1})

    def test_cyclic_and_deep(self):
        cycle, deep = {}, []
        cycle['transport'] = cycle
        for _ in range(5000):
            deep = [deep]
        for function, spec in self.FUNCTIONS:
            self.refused(function, cycle, 'too_large')
            self.refused(function, {**spec, 'x': deep}, 'too_large')

    def test_oversized(self):
        for function, spec in self.FUNCTIONS:
            for value in ([0] * 1000, 'x' * 10001, 1 << 64):
                self.refused(function, {**spec, 'x': value}, 'too_large')
            self.refused(function, {**spec, 'x': ['\u1234' * 9999] * 20}, 'too_large')

    def test_a_subclass_of_dict(self):
        class Odd(dict):
            pass
        for function, spec in self.FUNCTIONS:
            self.refused(function, Odd(spec))

    def test_the_error_payload(self):
        error = lc.LatencyCodecAdvisorError('text', 'some_code')
        self.assertIsInstance(error, ValueError)
        self.assertEqual(lc.error_payload(error), {'code': 'some_code', 'message': 'text', 'applied': False,
                                                   'live_sound_changed': False})

    def test_the_default_code(self):
        self.assertEqual(lc.LatencyCodecAdvisorError('text').code, 'invalid_argument')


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
        self.assertEqual([lc.budget_chain_latency(CHAIN)['kind'], codec()['kind'], sync()['kind'], audit()['kind']],
                         ['chain_latency', 'codec_quality', 'av_lip_sync', 'latency_codec_audit'])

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
            first = function(spec)
            self.assertEqual(function(copy.deepcopy(spec)), first)
            self.assertEqual(json.dumps(function(spec)), json.dumps(first))

    def test_the_inputs_can_be_given_again(self):
        for function, spec in RUNS[:SECTION_RUNS]:
            report = function(spec)
            self.assertEqual(function(report['inputs']), report)

    def test_a_report_shares_nothing_with_the_next(self):
        first, wanted = chain(), chain()
        first['stages'].clear()
        first['thresholds'].clear()
        first['checks'].clear()
        self.assertEqual(chain(), wanted)


class AuditTests(Case):
    WARN = {'latency': {'transport': 'snapcast'}, 'codec': {'codec': 'flac_44k_16'},
            'lip_sync': {'tv_video_delay_ms': 25, 'audio_chain_ms': 100}}
    FAIL = {'latency': {'transport': 'snapcast', 'use_case': 'tv_video'},
            'codec': {'codec': 'bt_ldac_990', 'rf_environment': 'congested'},
            'lip_sync': {'tv_video_delay_ms': 25, 'audio_chain_ms': 1000}}

    def test_a_good_plan(self):
        report = audit()
        self.verdict(report, 'pass')
        self.assertEqual([(item['name'], item['status']) for item in report['checks']],
                         [(name, 'pass') for name in AUDIT_CHECKS])

    def test_the_sections_are_the_reports(self):
        self.assertEqual(audit()['sections'], {'latency': chain(), 'codec': codec(), 'lip_sync': sync()})

    def test_one_section_is_enough(self):
        for name in SECTIONS:
            with self.subTest(name=name):
                report = lc.audit_latency_codec_plan({name: PLAN[name]})
                self.verdict(report, 'pass')
                for other in SECTIONS:
                    self.assertEqual(status(report, other), 'pass' if other == name else 'skipped')
                    self.assertEqual(report['sections'][other] is None, other != name)

    def test_none_is_not_given(self):
        self.assertEqual(audit(codec=None), lc.audit_latency_codec_plan({'latency': CHAIN, 'lip_sync': SYNC}))

    def test_no_section(self):
        for spec in ({}, dict.fromkeys(SECTIONS)):
            report = lc.audit_latency_codec_plan(spec)
            self.verdict(report, 'fail')
            self.assertIn('at least one of latency, codec, lip_sync', report['violations'][0])

    def test_the_worst_section_counts(self):
        rank = ('pass', 'warn', 'fail')
        plans = (PLAN, self.WARN, self.FAIL)
        for first in range(3):
            for second in range(3):
                for third in range(3):
                    with self.subTest(levels=(first, second, third)):
                        report = audit(latency=plans[first]['latency'], codec=plans[second]['codec'],
                                       lip_sync=plans[third]['lip_sync'])
                        self.verdict(report, rank[max(first, second, third)])
                        self.assertEqual([status(report, name) for name in SECTIONS],
                                         [rank[first], rank[second], rank[third]])

    def test_issues_name_their_section(self):
        for name, issue in (('latency', 'total_latency'), ('codec', 'rf_stability'), ('lip_sync', 'lip_sync')):
            report = audit(**{name: self.FAIL[name]})
            self.assertTrue(report['violations'][0].startswith(f'{name}.{issue}: '))
            self.assertEqual(report['issues'][0]['check'], name)

    def test_an_unknown_field_fails(self):
        report = audit(surprise=1)
        self.verdict(report, 'fail')
        self.assertIn('surprise: unknown field', report['violations'][0])
        self.assertNotIn(None, report['sections'].values())

    def test_many_unknown_fields_are_cut(self):
        report = audit(**{f'extra{index}': 1 for index in range(1000)})
        self.assertEqual(len(report['violations']), 6)
        self.assertIn('995 more', report['violations'][-1])

    def test_a_refused_section_is_named(self):
        for name in SECTIONS:
            for bad in ({}, [], 'text', 0, False, {**PLAN[name], 'surprise': 1}, {**PLAN[name], 'surprise': NAN}):
                with self.subTest(name=name, bad=bad):
                    report = audit(**{name: bad})
                    self.verdict(report, 'fail')
                    self.assertIsNone(report['sections'][name])
                    self.assertTrue(report['violations'][0].startswith(f'{name}: the section is refused'))
                    self.assertEqual([other for other in SECTIONS if report['sections'][other] is None], [name])

    def test_advice_for_failures_comes_first(self):
        report = audit(latency=self.WARN['latency'], lip_sync=self.FAIL['lip_sync'])
        self.assertIn('cannot advance audio', report['recommendations'][0])

    def test_advice_without_an_issue_is_kept(self):
        self.assertTrue(advised(audit(), 'Set a delay of 18 ms'))


class HostileAuditTests(Case):
    def fails_closed(self, spec):
        try:
            report = lc.audit_latency_codec_plan(spec)
        except Exception as error:
            self.fail(f'raised {error!r}')
        self.verdict(report, 'fail')
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertTrue(report['issues'])
        self.assertTrue(report['recommendations'])
        self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)
        json.dumps(report, allow_nan=False)

    def test_junk_for_the_plan(self):
        for junk in JUNK:
            with self.subTest(junk=repr(junk)[:40]):
                self.fails_closed(junk)
                self.fails_closed({'unknown': junk})

    def test_junk_for_a_section(self):
        for junk in JUNK:
            for name in SECTIONS:
                with self.subTest(name=name, junk=repr(junk)[:40]):
                    if junk is not None:
                        self.fails_closed({**PLAN, name: junk})
                    self.fails_closed({**PLAN, name: {**PLAN[name], 'unknown': junk}})

    def test_junk_in_every_field(self):
        for name, report in audit()['sections'].items():
            for field in report['inputs']:
                for junk in (NAN, INF, -INF, True, False, {}, [], [NAN], object(), 10 ** 400, 'text', -1000):
                    with self.subTest(field=field, junk=repr(junk)[:40]):
                        self.fails_closed({**PLAN, name: {**PLAN[name], field: junk}})

    def test_cyclic_deep_and_oversized(self):
        cycle, ring, deep = {}, [], []
        cycle['latency'] = cycle
        ring.append(ring)
        for _ in range(5000):
            deep = [deep]
        for bad in (cycle, ring, deep, [0] * 50000, 'x' * 600000, 1 << 5000):
            with self.subTest(bad=type(bad)):
                self.fails_closed(bad)
                for name in SECTIONS:
                    self.fails_closed({**PLAN, name: bad})

    def test_odd_field_names(self):
        for key in (1, None, (1,), 'a\nb', '\ud800', 'x' * 10000):
            self.fails_closed({**PLAN, key: 1})

    def test_random_junk_never_raises(self):
        pick = random.Random(128)
        fields = [field for report in audit()['sections'].values() for field in report['inputs']]
        values = (*JUNK, *TRANSPORTS, *CODECS, 'music', 'clean', 48000, 0.5, -1)

        def junk(depth):
            kind = pick.randrange(4) if depth else 3
            if kind < 2:
                return {pick.choice((*fields, *SECTIONS, 1, None)): junk(depth - 1) for _ in range(pick.randrange(5))}
            return [junk(depth - 1) for _ in range(3)] if kind == 2 else pick.choice(values)

        for _ in range(2000):
            spec = {name: junk(2) for name in SECTIONS}
            report = lc.audit_latency_codec_plan(spec)
            json.dumps(report, allow_nan=False)
            self.assertIn(report['verdict'], ('pass', 'warn', 'fail'))
            self.assertIs(report['applied'], False)

    def test_an_object_that_raises(self):
        class Hostile(dict):
            def __getattribute__(self, name):
                raise RuntimeError('secret')
        self.fails_closed(Hostile(PLAN))
        self.fails_closed({**PLAN, 'latency': Hostile(CHAIN)})

    def test_hostile_keys_are_never_compared(self):
        for name in SECTIONS:
            for answer in (SystemExit('secret'), KeyboardInterrupt(), None):
                class Key:
                    def __hash__(self):
                        return hash(name)

                    def __eq__(self, other):
                        if answer is None:
                            return True
                        raise answer
                with self.subTest(name=name, answer=repr(answer)):
                    self.fails_closed({Key(): PLAN[name]})
                    self.fails_closed({name: {Key(): 1}})
                    # The value behind a hostile key is not taken for a section.
                    self.assertIsNone(lc.audit_latency_codec_plan({Key(): PLAN[name]})['sections'][name])

    def test_hostile_classes_are_never_compared(self):
        class Raises(type):
            __hash__ = type.__hash__

            def __eq__(cls, other):
                raise SystemExit('secret')

        class Equal(type):
            __hash__ = type.__hash__

            def __eq__(cls, other):
                return True

        class First(metaclass=Raises):
            pass

        class Endless(metaclass=Equal):
            def __len__(self):
                return 1

            def __iter__(self):
                raise SystemExit('iterated')
        for value in (First(), Endless()):
            self.fails_closed(value)
            for name, report in audit()['sections'].items():
                self.fails_closed({**PLAN, name: value})
                for field in report['inputs']:
                    self.fails_closed({**PLAN, name: {**PLAN[name], field: value}})

    def test_subclasses_of_plain_types(self):
        class Whole(int):
            pass

        class Real(float):
            pass

        class Text(str):
            pass

        class Row(list):
            pass
        for value in (Whole(1), Real(1), Text('music'), Row()):
            for name, report in audit()['sections'].items():
                for field in report['inputs']:
                    with self.subTest(value=type(value).__name__, field=field):
                        self.fails_closed({**PLAN, name: {**PLAN[name], field: value}})
        self.fails_closed({Text('latency'): CHAIN})

    def test_errors_of_the_interpreter_in_a_section(self):
        for error in (RecursionError, MemoryError):
            with mock.patch.dict(lc._SECTIONS, {'codec': mock.Mock(side_effect=error)}):
                report = audit()
            self.verdict(report, 'fail')
            self.assertIn(error.__name__, report['violations'][0])

    def test_an_unexpected_error_in_a_section(self):
        with mock.patch.dict(lc._SECTIONS, {'latency': mock.Mock(side_effect=RuntimeError('secret'))}):
            report = audit()
        self.assertEqual((report['verdict'], status(report, 'latency')), ('fail', 'fail'))
        self.assertIn('RuntimeError', report['violations'][0])
        self.assertNotIn('secret', json.dumps(report))

    def test_an_unexpected_error_outside_of_a_section(self):
        with mock.patch.object(lc, '_audit_top', side_effect=RecursionError('secret')):
            report = audit()
        self.assertEqual((report['verdict'], report['sections']), ('fail', dict.fromkeys(SECTIONS)))
        self.assertIn('RecursionError', report['violations'][0])
        self.assertNotIn('secret', json.dumps(report))


class PurityTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_json_and_math_are_imported(self):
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
        self.assertEqual(public, PUBLIC)

    def test_every_function_takes_one_spec(self):
        for function in {function for function, _ in RUNS}:
            self.assertEqual(list(inspect.signature(function).parameters), ['spec'])

    def test_the_limits_are_constants(self):
        self.assertEqual((lc.LATENCY_LIMITS, lc.CODEC_LIMITS, lc.LIP_SYNC_LIMITS),
                         (LATENCY_LIMITS, CODEC_LIMITS, LIP_SYNC_LIMITS))

    def test_the_docstring_has_the_limits(self):
        text = ' '.join(lc.__doc__.split())
        for limits in (LATENCY_LIMITS, CODEC_LIMITS, LIP_SYNC_LIMITS):
            for name, (low, high) in limits.items():
                with self.subTest(name=name):
                    self.assertIn(f'``{name}`` {low} to {high}', text)

    def test_the_docstring_has_the_transports(self):
        text = ' '.join(lc.__doc__.split())
        for name, latency in TRANSPORTS.items():
            self.assertIn(f'``{name}`` {latency}', text)

    def test_the_docstring_says_what_it_cannot_know(self):
        for word in ('nominal', 'not a measurement', 'clock drift', 'ITU-R BT.1359', 'Read-only'):
            self.assertIn(word, lc.__doc__)


if __name__ == '__main__':
    unittest.main()
