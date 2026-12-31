"""Tests of the ALSA buffer latency and xrun-risk engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import copy
import io
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import alsa_buffer_latency_engine as alsa
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.alsa_buffer_latency_engine'
DOC = ROOT / 'docs' / 'alsa-buffer-latency-engine.md'
SAFE = ('mini_pc_48k_streaming_sweet_spot', 'sbc_pi_48k_high_stability_streaming', 'measurement_96k_low_jitter_sweep',
        'sbc_pi_192k_small_chunk_xrun_advisory')
UNSAFE = ('unsafe_chunksize_below_64_xrun_storm', 'unsafe_unsupported_samplerate', 'unsafe_limiter_bypass')
FOLLOW = {'enable_rate_adjust': True, 'resampler': True}


def report_of(**params):
    return alsa.evaluate(params)


def metric(name, **params):
    return report_of(**params)['metrics'][name]


def flags(**params):
    return report_of(**params)['flags']


def config_of(**params):
    return parse_emitted_yaml(alsa.render_yaml(params))


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = alsa.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


class EquationTests(unittest.TestCase):
    def test_chunk_duration(self):
        self.assertAlmostEqual(alsa.chunk_duration_ms(1024, 48000), 21.333333, places=5)

    def test_chunk_duration_exact(self):
        self.assertEqual(alsa.chunk_duration_ms(480, 48000), 10.0)

    def test_chunk_duration_at_44100(self):
        self.assertAlmostEqual(alsa.chunk_duration_ms(441, 44100), 10.0, places=12)

    def test_wakeup_rate(self):
        self.assertEqual(alsa.wakeup_rate_hz(1024, 48000), 46.875)

    def test_wakeup_rate_is_the_inverse_of_the_duration(self):
        for rate in alsa.SAMPLE_RATES_HZ:
            self.assertAlmostEqual(alsa.wakeup_rate_hz(256, rate) * alsa.chunk_duration_ms(256, rate), 1000, places=9)

    def test_total_latency(self):
        self.assertAlmostEqual(alsa.total_buffer_latency_ms(1024, 1024, 48000), 42.666667, places=5)

    def test_total_latency_with_another_target(self):
        self.assertEqual(alsa.total_buffer_latency_ms(960, 480, 48000), 30.0)

    def test_max_queued_latency(self):
        self.assertAlmostEqual(alsa.max_queued_latency_ms(1024, 4, 48000), 106.666667, places=5)

    def test_max_queued_latency_queue_of_one(self):
        self.assertEqual(alsa.max_queued_latency_ms(480, 1, 48000), 20.0)

    def test_usb_bandwidth_stereo(self):
        self.assertEqual(alsa.usb_bandwidth_mbps(2, 32, 48000), 3.072)

    def test_usb_bandwidth_by_depth(self):
        self.assertEqual([alsa.usb_bandwidth_mbps(2, bits, 96000) for bits in (16, 24, 32)], [3.072, 4.608, 6.144])

    def test_usb_bandwidth_maximum(self):
        self.assertEqual(alsa.usb_bandwidth_mbps(32, 32, 192000), 196.608)

    def test_asrc_ratio(self):
        self.assertAlmostEqual(alsa.asrc_ratio(48000, 44100), 160 / 147, places=12)
        self.assertEqual(alsa.asrc_ratio(48000, 96000), 0.5)

    def test_report_uses_the_equations(self):
        found = report_of(samplerate=88200, chunksize=882, queuelimit=2, target_level=1764)['metrics']
        self.assertEqual(found, {'chunk_duration_ms': 10.0, 'wakeup_rate_hz': 100.0, 'total_buffer_latency_ms': 30.0,
                                 'max_queued_latency_ms': 30.0, 'usb_bandwidth_mbps': 5.6448,
                                 'capture_bandwidth_mbps': 5.6448})

    def test_capture_bandwidth_uses_the_capture_side(self):
        self.assertEqual(metric('capture_bandwidth_mbps', capture_samplerate=96000, capture_channels=4), 12.288)


class DefaultTests(unittest.TestCase):
    def test_defaults(self):
        found = alsa.evaluate()['settings']
        self.assertEqual((found['samplerate'], found['chunksize'], found['queuelimit'], found['target_level'],
                          found['host_tier'], found['use_case'], found['bit_depth'], found['limiter_dbfs']),
                         (48000, 1024, 4, 1024, 'mini_pc', 'streaming_music', 32, -1.0))

    def test_target_level_follows_the_chunksize(self):
        self.assertEqual(report_of(chunksize=512)['settings']['target_level'], 512)

    def test_capture_rate_follows_the_playback_rate(self):
        self.assertEqual(report_of(samplerate=96000)['settings']['capture_samplerate'], 96000)

    def test_input_is_not_changed(self):
        params = {'chunksize': 512}
        alsa.evaluate(params)
        self.assertEqual(params, {'chunksize': 512})

    def test_deterministic(self):
        self.assertEqual(alsa.evaluate(SAFE[0]), alsa.evaluate(SAFE[0]))

    def test_nothing_is_applied(self):
        report = alsa.evaluate()
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)


class XrunRiskTests(unittest.TestCase):
    def check(self, tier, chunk, rate, wanted):
        self.assertEqual(alsa.xrun_risk(tier, chunk, rate), wanted)

    def test_sbc_below_the_limit(self):
        self.check('sbc_pi', 479, 48000, alsa.HIGH_XRUN_RISK)

    def test_sbc_at_the_limit(self):
        self.check('sbc_pi', 480, 48000, alsa.MODERATE_XRUN_RISK)

    def test_sbc_below_the_moderate_limit(self):
        self.check('sbc_pi', 719, 48000, alsa.MODERATE_XRUN_RISK)

    def test_sbc_at_the_moderate_limit(self):
        self.check('sbc_pi', 720, 48000, alsa.LOW_XRUN_RISK)

    def test_mini_pc_below_the_limit(self):
        self.check('mini_pc', 191, 48000, alsa.HIGH_XRUN_RISK)

    def test_mini_pc_at_the_limit(self):
        self.check('mini_pc', 192, 48000, alsa.MODERATE_XRUN_RISK)

    def test_mini_pc_at_the_moderate_limit(self):
        self.check('mini_pc', 287, 48000, alsa.MODERATE_XRUN_RISK)
        self.check('mini_pc', 288, 48000, alsa.LOW_XRUN_RISK)

    def test_desktop_below_the_limit(self):
        self.check('desktop_rt', 71, 48000, alsa.HIGH_XRUN_RISK)

    def test_desktop_at_the_limit(self):
        self.check('desktop_rt', 72, 48000, alsa.MODERATE_XRUN_RISK)

    def test_desktop_at_the_moderate_limit(self):
        self.check('desktop_rt', 107, 48000, alsa.MODERATE_XRUN_RISK)
        self.check('desktop_rt', 108, 48000, alsa.LOW_XRUN_RISK)

    def test_same_chunk_on_every_tier(self):
        self.assertEqual([alsa.xrun_risk(tier, 256, 48000) for tier in alsa.HOST_TIERS],
                         [alsa.HIGH_XRUN_RISK, alsa.MODERATE_XRUN_RISK, alsa.LOW_XRUN_RISK])

    def test_higher_rate_raises_the_risk(self):
        self.check('mini_pc', 512, 48000, alsa.LOW_XRUN_RISK)
        self.check('mini_pc', 512, 192000, alsa.HIGH_XRUN_RISK)

    def test_risk_is_a_flag_but_no_refusal(self):
        report = report_of(chunksize=64, **FOLLOW)
        self.assertEqual((report['ok'], report['verdict'], report['flags']), (True, 'warn', [alsa.HIGH_XRUN_RISK]))

    def test_moderate_risk_is_a_flag(self):
        self.assertEqual(flags(chunksize=200, **FOLLOW), [alsa.MODERATE_XRUN_RISK])

    def test_low_risk_is_no_flag(self):
        self.assertEqual(flags(**FOLLOW), [])


class AdvisoryTests(unittest.TestCase):
    def test_high_latency(self):
        self.assertIn(alsa.HIGH_INTERACTIVE_LATENCY, flags(chunksize=8192))

    def test_latency_at_the_limit(self):
        self.assertEqual(flags(chunksize=4800, **FOLLOW), [])
        self.assertEqual(flags(chunksize=4800, target_level=4801, **FOLLOW), [alsa.HIGH_INTERACTIVE_LATENCY])

    def test_lip_sync_at_the_limit(self):
        self.assertEqual(flags(use_case='video_lip_sync', chunksize=1080, **FOLLOW), [])
        self.assertEqual(flags(use_case='video_lip_sync', chunksize=1081, **FOLLOW), [alsa.LIP_SYNC_LATENCY])

    def test_lip_sync_only_for_video(self):
        self.assertNotIn(alsa.LIP_SYNC_LATENCY, flags(chunksize=2048))

    def test_usb_bandwidth_exceeded(self):
        self.assertEqual(flags(samplerate=192000, chunksize=4096, playback_channels=32, **FOLLOW),
                         [alsa.USB_BANDWIDTH_EXCEEDED])

    def test_usb_bandwidth_below_the_budget(self):
        self.assertEqual(flags(samplerate=192000, chunksize=4096, playback_channels=31, **FOLLOW), [])

    def test_every_flag_has_advice(self):
        report = report_of(samplerate=192000, chunksize=64, playback_channels=32, capture_samplerate=44100)
        self.assertEqual(len(report['flags']), 4)
        self.assertEqual(len(report['advice']), 4)


class ClockTests(unittest.TestCase):
    def test_loopback_needs_rate_adjust_at_equal_rates(self):
        report = alsa.evaluate()
        self.assertEqual(report['flags'], [alsa.ASRC_RATE_ADJUST_REQUIRED])
        self.assertEqual(report['asrc'], {'asrc_ratio': 1.0, 'rate_conversion_required': False,
                                          'clocks_asynchronous': True, 'asrc_required': True})

    def test_rate_adjust_absorbs_the_drift(self):
        self.assertEqual(flags(enable_rate_adjust=True), [])

    def test_resampler_alone_does_not_follow(self):
        self.assertEqual(flags(resampler=True), [alsa.RESAMPLER_WITHOUT_RATE_ADJUST])

    def test_one_clock_needs_nothing(self):
        report = report_of(synchronous_capture=True)
        self.assertEqual(report['flags'], [])
        self.assertIs(report['asrc']['asrc_required'], False)

    def test_other_rate_needs_a_resampler(self):
        report = report_of(capture_samplerate=44100, enable_rate_adjust=True)
        self.assertEqual(report['flags'], [alsa.RESAMPLER_REQUIRED])
        self.assertEqual(report['asrc']['asrc_ratio'], 1.088435)

    def test_other_rate_needs_a_resampler_with_one_clock_too(self):
        self.assertEqual(flags(capture_samplerate=96000, synchronous_capture=True), [alsa.RESAMPLER_REQUIRED])

    def test_other_rate_without_anything(self):
        self.assertEqual(flags(capture_samplerate=44100), [alsa.RESAMPLER_REQUIRED, alsa.ASRC_RATE_ADJUST_REQUIRED])

    def test_other_rate_with_everything(self):
        self.assertEqual(flags(capture_samplerate=44100, **FOLLOW), [])


class TunerTests(unittest.TestCase):
    def check(self, use_case, wanted):
        found = [alsa.recommend(tier, use_case) for tier in ('sbc_pi', 'mini_pc', 'desktop_rt')]
        self.assertEqual([item['chunksize'] for item in found], wanted)
        self.assertEqual([item['target_level'] for item in found], wanted)
        self.assertEqual({item['queuelimit'] for item in found}, {4})

    def test_streaming(self):
        self.check('streaming_music', [2048, 1024, 512])

    def test_measurement(self):
        self.check('measurement_sweep', [2048, 1024, 1024])

    def test_video(self):
        self.check('video_lip_sync', [1024, 512, 256])

    def test_every_recommendation_has_a_low_risk(self):
        for tier in alsa.HOST_TIERS:
            for use_case in alsa.USE_CASES:
                for rate in alsa.SAMPLE_RATES_HZ:
                    found = alsa.recommend(tier, use_case, rate)
                    self.assertEqual(alsa.xrun_risk(tier, found['chunksize'], found['samplerate']), alsa.LOW_XRUN_RISK)
                    self.assertEqual(found['xrun_risk'], alsa.LOW_XRUN_RISK)

    def test_every_recommendation_is_accepted(self):
        for tier in alsa.HOST_TIERS:
            for rate in alsa.SAMPLE_RATES_HZ:
                found = alsa.recommend(tier, 'streaming_music', rate)
                settings = {key: found[key] for key in ('samplerate', 'chunksize', 'queuelimit', 'target_level')}
                self.assertEqual(flags(host_tier=tier, **settings, **FOLLOW), [])

    def test_scaling(self):
        self.assertEqual([alsa.recommend('mini_pc', 'streaming_music', rate)['chunksize']
                          for rate in alsa.SAMPLE_RATES_HZ], [1024, 1024, 2048, 2048, 4096])

    def test_scaling_stays_within_the_limits(self):
        self.assertEqual(alsa.scaled_chunksize(8192, 192000), 8192)
        self.assertEqual(alsa.scaled_chunksize(32, 48000), 64)

    def test_single_board_computer_leaves_192_khz(self):
        found = alsa.recommend('sbc_pi', 'streaming_music', 192000)
        self.assertEqual((found['samplerate'], found['chunksize']), (48000, 2048))
        self.assertEqual(alsa.recommend('sbc_pi', 'streaming_music', 96000)['samplerate'], 96000)

    def test_unknown_values(self):
        for args in (('phone', 'streaming_music', 48000), ('mini_pc', 'karaoke', 48000),
                     ('mini_pc', 'streaming_music', 32000)):
            with self.assertRaises(alsa.BufferLatencyError):
                alsa.recommend(*args)


class PresetTests(unittest.TestCase):
    def check(self, name, wanted, risk, found_flags=()):
        report = alsa.evaluate(name)
        found = report['metrics']
        for value, number in zip((found['chunk_duration_ms'], found['wakeup_rate_hz'],
                                  found['total_buffer_latency_ms']), wanted):
            self.assertAlmostEqual(value, number, places=2)
        self.assertEqual((report['xrun_risk'], report['flags']), (risk, list(found_flags)))
        return report

    def test_mini_pc(self):
        report = self.check(SAFE[0], (21.333, 46.875, 42.667), alsa.LOW_XRUN_RISK)
        self.assertEqual((report['settings']['capture_channels'], report['settings']['playback_channels']), (2, 4))

    def test_sbc(self):
        self.check(SAFE[1], (42.667, 23.4375, 85.333), alsa.LOW_XRUN_RISK)

    def test_measurement(self):
        report = self.check(SAFE[2], (10.667, 93.75, 21.333), alsa.LOW_XRUN_RISK)
        self.assertEqual((report['settings']['limiter_dbfs'], report['settings']['use_case']),
                         (-12.0, 'measurement_sweep'))
        self.assertNotIn('resampler', parse_emitted_yaml(report['yaml'])['devices'])

    def test_small_chunks(self):
        report = self.check(SAFE[3], (1.333, 750, 2.667), alsa.HIGH_XRUN_RISK, [alsa.HIGH_XRUN_RISK])
        best = report['recommendation']
        self.assertEqual((best['samplerate'], best['chunksize'], best['xrun_risk']), (48000, 2048, alsa.LOW_XRUN_RISK))

    def test_names(self):
        self.assertEqual(tuple(alsa.PRESETS), SAFE + UNSAFE)
        self.assertEqual(tuple(item['name'] for item in alsa.list_presets() if item['refused']), UNSAFE)

    def test_unsafe_presets_are_refused(self):
        for name in UNSAFE:
            with self.subTest(name), self.assertRaises(alsa.UnsafeRequestError):
                alsa.evaluate(name)

    def test_presets_are_copies(self):
        alsa.preset_params(SAFE[0])['chunksize'] = 1
        self.assertEqual(alsa.preset_params(SAFE[0])['chunksize'], 1024)

    def test_unknown_preset(self):
        with self.assertRaises(alsa.BufferLatencyError) as caught:
            alsa.evaluate('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')


class YamlTests(unittest.TestCase):
    def assert_safe(self, config):
        outputs = config['devices']['playback']['channels']
        report = lint_dsp_config(config, speaker_mode='stereo' if outputs == 2 else None)
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        limited = []
        for step in config['pipeline']:
            if step['type'] == 'Filter':
                kinds = [config['filters'][name]['type'] for name in step['names']]
                self.assertEqual((kinds[-1], kinds.count('Limiter')), ('Limiter', 1))
                limited += step['channels']
        self.assertEqual(limited, list(range(outputs)))
        for item in config['filters'].values():
            self.assertLessEqual(item['parameters'].get('gain', 0), 0)
        for mixer in config.get('mixers', {}).values():
            for row in mixer['mapping']:
                self.assertTrue(all(source['gain'] <= 0 for source in row['sources']))
                self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in row['sources']), 1 + 1e-9)

    def test_presets(self):
        for name in SAFE:
            with self.subTest(name):
                self.assert_safe(parse_emitted_yaml(alsa.evaluate(name)['yaml']))

    def test_report_has_the_lint_verdict(self):
        for name in SAFE:
            self.assertEqual(alsa.evaluate(name)['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_channel_counts(self):
        for captured, played in ((1, 1), (1, 2), (2, 1), (2, 3), (3, 2), (5, 2), (8, 8), (32, 1), (1, 32), (32, 32)):
            with self.subTest(captured=captured, played=played):
                self.assert_safe(config_of(capture_channels=captured, playback_channels=played, trim_db=-3))

    def test_mixer_only_with_other_channel_counts(self):
        self.assertNotIn('mixers', config_of())
        self.assertEqual(config_of(playback_channels=4)['pipeline'][0], {'type': 'Mixer', 'name': 'route'})

    def test_mixer_repeats_the_inputs(self):
        mapping = config_of(playback_channels=4)['mixers']['route']['mapping']
        self.assertEqual([row['sources'][0]['channel'] for row in mapping], [0, 1, 0, 1])

    def test_mixer_sums_every_input(self):
        mapping = config_of(playback_channels=1)['mixers']['route']['mapping']
        self.assertEqual([(item['channel'], item['gain']) for item in mapping[0]['sources']],
                         [(0, -6.0206), (1, -6.0206)])

    def test_mixer_warns_about_tweeters(self):
        self.assertIn('bare tweeter', alsa.render_yaml({'playback_channels': 4}))
        self.assertNotIn('bare tweeter', alsa.render_yaml())

    def test_buffers(self):
        devices = config_of(samplerate=96000, chunksize=512, queuelimit=3, target_level=700)['devices']
        self.assertEqual([devices[key] for key in ('samplerate', 'chunksize', 'queuelimit', 'target_level')],
                         [96000, 512, 3, 700])

    def test_rate_adjust_with_two_clocks(self):
        devices = config_of(capture_samplerate=44100)['devices']
        self.assertEqual((devices['enable_rate_adjust'], devices['capture_samplerate'], devices['resampler']),
                         (True, 44100, {'type': 'AsyncSinc', 'profile': 'Balanced'}))

    def test_no_rate_adjust_with_one_clock(self):
        devices = config_of(synchronous_capture=True)['devices']
        self.assertFalse({'enable_rate_adjust', 'capture_samplerate', 'resampler'} & set(devices))
        self.assertEqual(devices['capture']['device'], devices['playback']['device'])

    def test_devices_are_placeholders(self):
        devices = config_of()['devices']
        self.assertEqual((devices['capture']['device'], devices['playback']['device']),
                         ('hw:Loopback,1,0', 'hw:USB_DAC,0'))

    def test_playback_format(self):
        self.assertEqual([config_of(bit_depth=bits)['devices']['playback']['format'] for bits in (16, 24, 32)],
                         ['S16_LE', 'S24_3_LE', 'S32_LE'])

    def test_trim(self):
        config = config_of(trim_db=-4.5)
        self.assertEqual(config['filters']['trim']['parameters'], {'gain': -4.5, 'scale': 'dB'})
        self.assertEqual(config['pipeline'][0]['names'], ['trim', 'limiter'])
        self.assertNotIn('trim', config_of()['filters'])

    def test_limiter_range(self):
        for value in (-12.0, -12, -0.1):
            self.assertEqual(config_of(limiter_dbfs=value)['filters']['limiter']['parameters']['clip_limit'], value)

    def test_build_config_is_the_emitted_configuration(self):
        self.assertEqual(alsa.build_config({'playback_channels': 4}), config_of(playback_channels=4))

    def test_audit_finds_a_removed_limiter(self):
        config = alsa.build_config()
        config['pipeline'].pop()
        self.assertTrue(alsa.audit_yaml(alsa.to_yaml(config))[1])

    def test_audit_finds_a_wrong_order(self):
        config = alsa.build_config({'trim_db': -3})
        config['pipeline'][0]['names'].reverse()
        self.assertIn('pipeline: the limiter must be last.', alsa.audit_yaml(alsa.to_yaml(config))[1])

    def test_audit_finds_a_boost(self):
        config = copy.deepcopy(alsa.build_config({'trim_db': -3}))
        config['filters']['trim']['parameters']['gain'] = 3.0
        self.assertIn('trim: boosts.', alsa.audit_yaml(alsa.to_yaml(config))[1])


class RefusalTests(unittest.TestCase):
    def refuse(self, field, *values, error=alsa.BufferLatencyError):
        for value in values:
            with self.subTest(value=value), self.assertRaises(error) as caught:
                alsa.evaluate({field: value})
            self.assertIn(field, caught.exception.message)

    def test_chunksize(self):
        self.refuse('chunksize', 63, 32, 0, -1024, 8193, error=alsa.UnsafeRequestError)

    def test_chunksize_ends_are_allowed(self):
        self.assertEqual([report_of(chunksize=size)['ok'] for size in (64, 8192)], [True, True])

    def test_queuelimit(self):
        self.refuse('queuelimit', 0, -1, 17, error=alsa.UnsafeRequestError)
        self.assertEqual([report_of(queuelimit=size)['ok'] for size in (1, 16)], [True, True])

    def test_target_level(self):
        self.refuse('target_level', 0, -1, 1024 * 5 + 1, error=alsa.UnsafeRequestError)
        self.assertEqual([report_of(target_level=size)['ok'] for size in (1, 1024 * 5)], [True, True])

    def test_samplerate(self):
        self.refuse('samplerate', 32000, 12345, 0, 176400, 384000, 48000.0, True, None, '48000',
                    error=alsa.UnsafeRequestError)

    def test_capture_samplerate(self):
        self.refuse('capture_samplerate', 32000, 0, 48000.0, True, error=alsa.UnsafeRequestError)

    def test_channels(self):
        for field in ('capture_channels', 'playback_channels'):
            self.refuse(field, 0, 33, -2, error=alsa.UnsafeRequestError)

    def test_frame_counts_are_whole_numbers(self):
        for field in ('chunksize', 'queuelimit', 'target_level', 'capture_channels', 'playback_channels'):
            self.refuse(field, True, 2.0, 100.5, math.nan, math.inf, '4', [4])

    def test_bit_depth(self):
        self.refuse('bit_depth', 8, 20, 64, 32.0, True, None, '32')

    def test_choices(self):
        self.refuse('host_tier', 'phone', '', None, 1, ['mini_pc'])
        self.refuse('use_case', 'karaoke', '', None, True)

    def test_limiter(self):
        self.refuse('limiter_dbfs', 0.0, -0.05, 3, -12.1, None, error=alsa.UnsafeRequestError)
        self.refuse('limiter_dbfs', math.nan, -math.inf, True, '-1', 10 ** 400)

    def test_trim(self):
        self.refuse('trim_db', 0.1, 6, -60.1, error=alsa.UnsafeRequestError)
        self.refuse('trim_db', math.nan, math.inf, False, '-3')

    def test_trim_of_zero_is_allowed(self):
        self.assertEqual(math.copysign(1, report_of(trim_db=-0.0)['settings']['trim_db']), 1)

    def test_switches_are_booleans(self):
        for field in ('enable_rate_adjust', 'resampler', 'synchronous_capture'):
            self.refuse(field, 1, 'yes', None)

    def test_unsafe_options(self):
        for name in alsa.UNSAFE_OPTIONS:
            self.refuse(name, True, 1, 'yes', error=alsa.UnsafeRequestError)

    def test_unknown_field_and_type(self):
        for value in ({'gain': 3}, [], 5):
            with self.assertRaises(alsa.BufferLatencyError):
                alsa.evaluate(value)

    def test_name(self):
        self.refuse('name', '', 'a\nb: 1', 'x' * 65, None)


class CommandLineTests(unittest.TestCase):
    def assert_refused(self, *args):
        code, out, err = run_main(*args)
        self.assertEqual((code, out), (2, ''), args)
        self.assertTrue(err.startswith('refused: '), err)
        code, out, _ = run_main(*args, '--json')
        self.assertEqual((code, json.loads(out)['ok']), (2, False), args)

    def test_no_arguments(self):
        code, out, err = cli()
        self.assertEqual((code, err), (0, ''))
        self.assertIn('custom: warn, LOW_XRUN_RISK', out)

    def test_safe_presets(self):
        for name in SAFE:
            code, out, err = run_main('--preset', name)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('dsp_linter: pass, 0 violations, 0 warnings', out)

    def test_unsafe_presets_in_a_process(self):
        for name in UNSAFE:
            code, out, err = cli('--preset', name)
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err.startswith('refused: '))

    def test_unsafe_presets_with_json(self):
        for name in UNSAFE:
            self.assert_refused('--preset', name)

    def test_allow_xrun_storm(self):
        self.assert_refused('--allow-xrun-storm')

    def test_allow_positive_eq(self):
        self.assert_refused('--allow-positive-eq')

    def test_bypass_limiter(self):
        self.assert_refused('--bypass-limiter')

    def test_unsafe_flags_win_over_everything(self):
        for flag in ('--allow-xrun-storm', '--allow-positive-eq', '--bypass-limiter'):
            for other in (('--list-presets',), ('--all-presets',), ('--preset', SAFE[0]), ('--chunksize', '512')):
                self.assert_refused(*other, flag)

    def test_unsafe_values(self):
        for args in (('--chunksize', '32'), ('--chunksize', '9000'), ('--samplerate', '12345'),
                     ('--capture-samplerate', '22050'), ('--queuelimit', '0'), ('--queuelimit', '17'),
                     ('--target-level', '0'), ('--playback-channels', '33'), ('--capture-channels', '0'),
                     ('--limiter-dbfs', '0'), ('--limiter-dbfs', '-13'), ('--trim-db', '1'), ('--bit-depth', '20'),
                     ('--host-tier', 'phone'), ('--use-case', 'karaoke')):
            self.assert_refused(*args)

    def test_unusable_values(self):
        for args in (('--chunksize', 'abc'), ('--chunksize', '1024.5'), ('--limiter-dbfs', 'nan'),
                     ('--trim-db', 'inf'), ('--preset', 'nope'), ('--boost',), ('--preset', SAFE[0], '--all-presets'),
                     ('--all-presets', '--chunksize', '64'), ('--list-presets', '--emit-yaml')):
            self.assert_refused(*args)

    def test_unknown_preset_code(self):
        self.assertEqual(json.loads(run_main('--preset', 'nope', '--json')[1])['error']['code'], 'unknown_preset')

    def test_json_is_the_report(self):
        for name in SAFE:
            code, out, _ = run_main('--preset', name, '--json')
            self.assertEqual((code, json.loads(out)), (0, alsa.evaluate(name)))

    def test_emit_yaml(self):
        for name in SAFE:
            code, out, _ = run_main('--preset', name, '--emit-yaml')
            self.assertEqual((code, out), (0, alsa.evaluate(name)['yaml']))

    def test_list_presets(self):
        code, out, _ = run_main('--list-presets')
        self.assertEqual((code, tuple(line.split()[0] for line in out.splitlines())), (0, SAFE + UNSAFE))
        self.assertEqual(json.loads(run_main('--list-presets', '--json')[1])['presets'], alsa.list_presets())

    def test_all_presets(self):
        code, out, err = cli('--all-presets')
        self.assertEqual((code, err), (0, ''))
        for name in SAFE + UNSAFE:
            self.assertIn(f'{name}: ', out)

    def test_all_presets_json(self):
        code, out, _ = run_main('--all-presets', '--json')
        found = json.loads(out)
        self.assertEqual((code, tuple(item['name'] for item in found['reports']),
                          tuple(item['name'] for item in found['refused'])), (0, SAFE, UNSAFE))

    def test_every_option_reaches_the_settings(self):
        args = ('--samplerate 96000 --chunksize 512 --queuelimit 3 --target-level 600 --capture-samplerate 44100 '
                '--capture-channels 1 --playback-channels 3 --bit-depth 24 --host-tier desktop_rt '
                '--use-case video_lip_sync --trim-db -2.5 --limiter-dbfs -0.5 --enable-rate-adjust --resampler '
                '--synchronous-capture --json').split()
        self.assertEqual(json.loads(run_main(*args)[1])['settings'], {
            'samplerate': 96000, 'chunksize': 512, 'queuelimit': 3, 'target_level': 600, 'capture_samplerate': 44100,
            'capture_channels': 1, 'playback_channels': 3, 'bit_depth': 24, 'host_tier': 'desktop_rt',
            'use_case': 'video_lip_sync', 'trim_db': -2.5, 'limiter_dbfs': -0.5, 'enable_rate_adjust': True,
            'resampler': True, 'synchronous_capture': True})

    def test_option_replaces_a_value_of_the_preset(self):
        found = json.loads(run_main('--preset', SAFE[0], '--chunksize', '64', '--json')[1])['settings']
        self.assertEqual((found['chunksize'], found['target_level'], found['playback_channels']), (64, 64, 4))


class DocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding='utf-8')

    def test_diagram(self):
        diagram = re.search(r'```mermaid\n(.*?)\n```', self.text, re.DOTALL)[1]
        for word in ('capture clock', 'ASRC', 'chunksize / queuelimit / target_level', 'UAC2', 'xrun budget'):
            self.assertIn(word, diagram)

    def test_equations(self):
        for line in ('= 1000 * chunksize / samplerate', '= samplerate / chunksize',
                     '= 1000 * (chunksize + target_level) / samplerate',
                     '= 1000 * (chunksize * (queuelimit + 1)) / samplerate',
                     '= playback_channels * (bit_depth / 8) * samplerate * 8 / 1e6',
                     '= samplerate / capture_samplerate'):
            self.assertIn(line, self.text)

    def test_commands_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```', self.text, re.DOTALL)
        self.assertGreaterEqual(len(found), 8)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))

    def test_tuner_table(self):
        for use_case in alsa.USE_CASES:
            row = next(line for line in self.text.splitlines() if line.startswith(f'| `{use_case}` |'))
            for cell, tier in zip(row.split('|')[2:], alsa.HOST_TIERS):
                best = alsa.recommend(tier, use_case)
                self.assertEqual(cell.strip(), f"{best['chunksize']} / {best['queuelimit']} / {best['target_level']}, "
                                               f"{best['total_buffer_latency_ms']:.1f} ms")

    def test_preset_table(self):
        for name in SAFE:
            row = next(line for line in self.text.splitlines() if line.startswith(f'| `{name}` |'))
            report = alsa.evaluate(name)
            self.assertIn(f"{report['metrics']['total_buffer_latency_ms']:.2f} ms", row)
            self.assertIn(report['xrun_risk'], row)

    def test_every_flag_and_option_is_explained(self):
        for word in (*alsa.RISKS, alsa.USB_BANDWIDTH_EXCEEDED, alsa.ASRC_RATE_ADJUST_REQUIRED, alsa.RESAMPLER_REQUIRED,
                     alsa.RESAMPLER_WITHOUT_RATE_ADJUST, alsa.HIGH_INTERACTIVE_LATENCY, alsa.LIP_SYNC_LATENCY,
                     *(f"--{name.replace('_', '-')}" for name in alsa.UNSAFE_OPTIONS)):
            self.assertIn(word, self.text)

    def test_no_host_values(self):
        for text in (self.text, Path(alsa.__file__).read_text(encoding='utf-8')):
            self.assertIsNone(re.search(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/(?:home|Users)/|\.ts\.net', text))
            self.assertNotIn('/discuss' + 'ions', text)


class RepositoryTests(unittest.TestCase):
    def test_registered_in_synthetic_tests(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        TESTS = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('alsa_buffer_latency_engine.py', TESTS)
        self.assertEqual(TESTS.count('alsa_buffer_latency_engine.py'), 1)
        place = TESTS.index('group_delay_advisor.py')
        self.assertEqual(TESTS[place:place + 3],
                         ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(alsa.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random', 'time'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))


if __name__ == '__main__':
    unittest.main()
