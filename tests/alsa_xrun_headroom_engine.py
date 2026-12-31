"""ALSA XRUN headroom engine. Synthetic and offline: formulas, flags, refusals, configuration and command line."""
import ast
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import alsa_xrun_headroom_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

GOOD = 'mini_pc_48k_1024_rate_adjust_rock_solid'
DRIFT = 'no_rate_adjust_50ppm_4hr_clock_xrun_warn'
CPU = 'sbc_arm_tiny_128_chunk_65k_fir_cpu_xrun_warn'
PORTED = 'desktop_x86_rt_512_low_latency_ported_safe'
SAFE = (GOOD, DRIFT, CPU, PORTED)
UNSAFE = ('unsafe_6hr_session_exceeds_play_cap', 'unsafe_chunksize_16_too_small')
RATES = (44100, 48000, 88200, 96000, 192000)
CHUNKS = (64, 128, 1000, 1024, 4096, 16384)
TIERS = ('sbc_arm', 'mini_pc_n100', 'desktop_x86')
NUMERIC = ('sample_rate_hz', 'chunksize', 'queuelimit', 'target_level', 'async_clock_drift_ppm', 'session_minutes',
           'channel_count', 'biquad_count', 'fir_taps', 'limiter_db', 'fb_hz', 'sub_hpf_hz')
INTEGERS = ('sample_rate_hz', 'chunksize', 'queuelimit', 'target_level', 'channel_count', 'biquad_count', 'fir_taps')
BOOLEANS = ('enable_rate_adjust', 'rt_prio_enabled', 'allow_xrun_unsafe_buffer')


def cli(*args):
    """(exit status, stdout, stderr) in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = engine.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def process(*args):
    return subprocess.run([sys.executable, '-m', 'garage_audio.alsa_xrun_headroom_engine', *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


def strict(text):
    def refuse(name):
        raise AssertionError(f'{name} in JSON')
    return json.loads(text, parse_constant=refuse)


def lint(report):
    fb = report['inputs']['fb_hz']
    channels = list(range(report['inputs']['channel_count']))
    options = {} if fb is None else {'ported_sub_channels': channels, 'port_tuning_hz': fb}
    return lint_dsp_config(report['camilladsp_config'], **options)


class Timing(unittest.TestCase):
    def each(self):
        for rate in RATES:
            for chunk in CHUNKS:
                with self.subTest(rate=rate, chunk=chunk):
                    yield rate, chunk, engine.analyze(sample_rate_hz=rate, chunksize=chunk, queuelimit=3,
                                                      target_level=3000, async_clock_drift_ppm=37.5,
                                                      session_minutes=90.0)

    def test_period_ms(self):
        for rate, chunk, report in self.each():
            self.assertEqual(report['period_ms'], (chunk / rate) * 1000.0)

    def test_queue_ms(self):
        for rate, chunk, report in self.each():
            self.assertEqual(report['queue_ms'], (3 * chunk / rate) * 1000.0)

    def test_target_level_ms(self):
        for rate, _, report in self.each():
            self.assertEqual(report['target_level_ms'], (3000 / rate) * 1000.0)

    def test_drift_samples_per_sec(self):
        for rate, _, report in self.each():
            self.assertEqual(report['drift_samples_per_sec'], rate * (37.5 / 1e6))

    def test_session_drift_samples(self):
        for rate, _, report in self.each():
            self.assertEqual(report['session_drift_samples'], rate * (37.5 / 1e6) * (90.0 * 60.0))

    def test_known_values_at_48k(self):
        report = engine.analyze(GOOD)
        self.assertAlmostEqual(report['period_ms'], 21.3333333, 6)
        self.assertAlmostEqual(report['queue_ms'], 85.3333333, 6)
        self.assertAlmostEqual(report['target_level_ms'], 42.6666667, 6)
        self.assertAlmostEqual(report['drift_samples_per_sec'], 2.4, 9)
        self.assertAlmostEqual(report['session_drift_samples'], 17280, 6)

    def test_target_level_zero(self):
        self.assertEqual(engine.analyze(target_level=0)['target_level_ms'], 0.0)


class ClockDrift(unittest.TestCase):
    def minutes(self, **values):
        return engine.analyze(**{'enable_rate_adjust': False, **values})['minutes_until_clock_xrun']

    def test_exact_minutes_without_rate_adjust(self):
        for rate in RATES:
            for chunk, target in ((1024, 2048), (4096, 1024), (512, 0)):
                with self.subTest(rate=rate, chunk=chunk, target=target):
                    self.assertEqual(self.minutes(sample_rate_hz=rate, chunksize=chunk, target_level=target),
                                     (max(chunk, target) / (rate * (50.0 / 1e6))) / 60.0)

    def test_worked_example(self):
        self.assertAlmostEqual(self.minutes(), 2048 / 2.4 / 60, 9)

    def test_none_with_rate_adjust(self):
        for ppm in (0.0, 50.0, 500.0):
            self.assertIsNone(self.minutes(enable_rate_adjust=True, async_clock_drift_ppm=ppm))

    def test_none_without_drift(self):
        self.assertIsNone(self.minutes(async_clock_drift_ppm=0.0))

    def test_practically_zero_drift_stays_finite(self):
        for ppm in (5e-324, 1e-310, 1e-300):
            self.assertNotEqual(self.minutes(async_clock_drift_ppm=ppm), math.inf)

    def test_flag_depends_on_the_session(self):
        for session, expected in ((14.0, False), (15.0, True)):
            report = engine.analyze(enable_rate_adjust=False, session_minutes=session)
            self.assertEqual('CLOCK_DRIFT_XRUN_RISK' in report['flags'], expected)

    def test_flag_needs_strictly_less(self):
        edge = self.minutes()
        self.assertNotIn('CLOCK_DRIFT_XRUN_RISK',
                         engine.analyze(enable_rate_adjust=False, session_minutes=edge)['flags'])

    def test_rate_adjust_clears_the_flag(self):
        self.assertNotIn('CLOCK_DRIFT_XRUN_RISK', engine.analyze(DRIFT, enable_rate_adjust=True)['flags'])


class Cpu(unittest.TestCase):
    def test_tiers_are_ordered(self):
        for values in ({}, {'fir_taps': 8192}, {'biquad_count': 0, 'fir_taps': 65536}, {'channel_count': 16}):
            with self.subTest(values):
                arm, mini, desktop = (engine.analyze(host_cpu_tier=tier, **values)['cpu_period_utilization_pct']
                                      for tier in TIERS)
                self.assertGreater(arm, mini)
                self.assertGreater(mini, desktop)
                self.assertGreater(desktop, 0)

    def test_utilization_formula(self):
        for name in SAFE:
            report = engine.analyze(name)
            self.assertEqual(report['cpu_period_utilization_pct'],
                             100.0 * report['est_compute_ms'] / report['period_ms'])

    def test_iir_cost_is_linear(self):
        one = engine.estimate_compute_ms('sbc_arm', 1024, 1, 1, 0)
        self.assertAlmostEqual(one, 1024 * engine.IIR_NS / 1e6)
        self.assertAlmostEqual(engine.estimate_compute_ms('sbc_arm', 1024, 4, 16, 0), 64 * one)

    def test_fir_cost_formula(self):
        expected = (2 * 256 * 8 * engine.FFT_NS + 512 * 129 * engine.MAC_NS) / 1e6
        self.assertAlmostEqual(engine.estimate_compute_ms('sbc_arm', 128, 1, 0, 65536), expected)

    def test_partitions_are_rounded_up(self):
        at, above = (engine.estimate_compute_ms('sbc_arm', 128, 1, 0, taps) for taps in (128, 129))
        self.assertAlmostEqual(above - at, 129 * engine.MAC_NS / 1e6)

    def test_no_filters_cost_nothing(self):
        self.assertEqual(engine.analyze(biquad_count=0)['cpu_period_utilization_pct'], 0.0)

    def test_larger_chunks_make_fir_cheaper(self):
        small, large = (engine.analyze(chunksize=chunk, fir_taps=65536)['cpu_period_utilization_pct']
                        for chunk in (128, 1024))
        self.assertGreater(small, large)

    def test_estimate_is_deterministic(self):
        self.assertEqual(engine.analyze(CPU), engine.analyze(CPU))


class Flags(unittest.TestCase):
    def flags(self, preset=None, **values):
        return engine.analyze(preset, **values)['flags']

    def test_good_preset(self):
        self.assertEqual(self.flags(GOOD), ['ALSA_BUFFER_HEADROOM_SAFE', 'PLAY_CAP_4HR_COMPLIANT'])

    def test_drift_preset(self):
        self.assertEqual(self.flags(DRIFT), ['CLOCK_DRIFT_XRUN_RISK', 'PLAY_CAP_4HR_COMPLIANT'])

    def test_cpu_preset(self):
        self.assertEqual(self.flags(CPU), ['XRUN_CPU_BUDGET_RISK', 'PLAY_CAP_4HR_COMPLIANT'])
        self.assertGreater(engine.analyze(CPU)['cpu_period_utilization_pct'], 35.0)

    def test_ported_preset(self):
        self.assertEqual(self.flags(PORTED), ['ALSA_BUFFER_HEADROOM_SAFE', 'PLAY_CAP_4HR_COMPLIANT'])

    def test_cpu_flag_follows_the_budget(self):
        for taps in (0, 16384, 32768, 65536):
            report = engine.analyze(CPU, fir_taps=taps)
            self.assertEqual('XRUN_CPU_BUDGET_RISK' in report['flags'], report['cpu_period_utilization_pct'] > 35.0)

    def test_short_period_without_rt(self):
        self.assertIn('XRUN_CPU_BUDGET_RISK', self.flags(chunksize=128, rt_prio_enabled=False))
        self.assertNotIn('XRUN_CPU_BUDGET_RISK', self.flags(chunksize=128))

    def test_five_ms_period_without_rt_is_enough(self):
        self.assertNotIn('XRUN_CPU_BUDGET_RISK', self.flags(chunksize=240, rt_prio_enabled=False))
        self.assertIn('XRUN_CPU_BUDGET_RISK', self.flags(chunksize=239, rt_prio_enabled=False))

    def test_tiny_chunk_warning(self):
        for chunk, rt, expected in ((511, False, True), (512, False, False), (128, True, False)):
            self.assertEqual('NON_RT_TINY_CHUNK_WARN' in self.flags(chunksize=chunk, rt_prio_enabled=rt), expected)

    def test_safe_flag_excludes_the_risks(self):
        for rt in (True, False):
            for adjust in (True, False):
                for chunk in (64, 256, 1024):
                    flags = self.flags(chunksize=chunk, rt_prio_enabled=rt, enable_rate_adjust=adjust)
                    risk = {'CLOCK_DRIFT_XRUN_RISK', 'XRUN_CPU_BUDGET_RISK'} & set(flags)
                    self.assertEqual('ALSA_BUFFER_HEADROOM_SAFE' in flags, not risk)

    def test_play_cap_flag_is_always_there(self):
        for minutes in (0.5, 1, 240, 240.0):
            self.assertIn('PLAY_CAP_4HR_COMPLIANT', self.flags(session_minutes=minutes))

    def test_both_risks_together(self):
        self.assertLessEqual({'CLOCK_DRIFT_XRUN_RISK', 'XRUN_CPU_BUDGET_RISK'},
                             set(self.flags(CPU, enable_rate_adjust=False)))

    def test_status(self):
        self.assertEqual([engine.analyze(name)['status'] for name in SAFE], ['pass', 'warn', 'warn', 'pass'])


class Recommendations(unittest.TestCase):
    def test_minimum_of_each_tier_with_rt(self):
        for tier, chunk in zip(TIERS, (1024, 512, 256)):
            self.assertEqual(engine.analyze(host_cpu_tier=tier)['recommended_chunksize'], chunk)

    def test_minimum_without_rt(self):
        for tier in TIERS:
            report = engine.analyze(host_cpu_tier=tier, rt_prio_enabled=False)
            self.assertEqual(report['recommended_chunksize'], 1024)

    def test_target_is_two_chunks(self):
        for name in SAFE:
            for tier in TIERS:
                report = engine.analyze(name, host_cpu_tier=tier)
                self.assertEqual(report['recommended_target_level'], 2 * report['recommended_chunksize'])

    def test_high_load_raises_the_chunksize(self):
        report = engine.analyze(CPU)
        self.assertEqual(report['recommended_chunksize'], 2048)
        self.assertLessEqual(report['recommended_cpu_period_utilization_pct'], 35.0)

    def test_chunksize_is_a_power_of_two_within_the_limits(self):
        report = engine.analyze(CPU, sample_rate_hz=192000, channel_count=32, biquad_count=256, fir_taps=131072)
        self.assertEqual(report['recommended_chunksize'], 16384)
        self.assertEqual(report['recommended_target_level'], 32768)
        self.assertGreater(report['recommended_cpu_period_utilization_pct'], 35.0)
        self.assertTrue(any('fewer filters' in note for note in report['config_notes']))

    def test_queuelimit(self):
        for given, expected in ((1, 4), (4, 4), (9, 9), (16, 16)):
            self.assertEqual(engine.analyze(queuelimit=given)['recommended_queuelimit'], expected)

    def test_rate_adjust_follows_the_drift(self):
        for ppm, expected in ((0.0, False), (0.1, True), (500.0, True)):
            report = engine.analyze(async_clock_drift_ppm=ppm)
            self.assertIs(report['recommended_enable_rate_adjust'], expected)


class Refusals(unittest.TestCase):
    def refused(self, start, *args, **values):
        with self.assertRaises(engine.AlsaXrunHeadroomError) as caught:
            engine.analyze(*args, **values)
        self.assertTrue(str(caught.exception).startswith(start), caught.exception)
        options = []
        for name, value in values.items():
            options.append('--' + name.replace('_', '-'))
            if value is not True:
                options[-1] += f'={value}'
        done = process(*options, *(['--preset', args[0]] if args else []))
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertIn(start, done.stderr)
        self.assertNotIn('Traceback', done.stderr)

    def edges(self, name, good, bad):
        for value in good:
            engine.analyze(**{name: value})
        for value in bad:
            with self.subTest(value=value):
                self.refused(name, **{name: value})

    def test_session(self):
        self.edges('session_minutes', (0.1, 1.0, 240, 240.0), (240.001, 360.0, 0.0, -1.0))

    def test_session_of_240_from_the_command_line(self):
        self.assertEqual(process('--session-minutes', '240').returncode, 0)

    def test_unsafe_buffer(self):
        self.refused('allow_xrun_unsafe_buffer', allow_xrun_unsafe_buffer=True)

    def test_sample_rate(self):
        self.edges('sample_rate_hz', RATES, (0, 8000, 47999, 176400, 384000))

    def test_chunksize(self):
        self.edges('chunksize', (64, 16384), (63, 16385, 0, -1024))

    def test_queuelimit(self):
        self.edges('queuelimit', (1, 16), (0, 17))

    def test_target_level(self):
        self.edges('target_level', (0, 32768), (-1, 32769))

    def test_drift(self):
        self.edges('async_clock_drift_ppm', (0, 500.0), (-0.001, 500.001))

    def test_tier(self):
        self.edges('host_cpu_tier', TIERS, ('mainframe', ''))

    def test_channels(self):
        self.edges('channel_count', (1, 2, 16, 32), (0, 33))

    def test_biquads(self):
        self.edges('biquad_count', (0, 256), (-1, 257))

    def test_fir_taps(self):
        self.edges('fir_taps', (0, 131072), (-1, 131073))

    def test_limiter(self):
        self.edges('limiter_db', (-12, -12.0, -0.1), (-12.001, -0.099, 0.0, 3.0))

    def test_enclosure(self):
        self.refused('enclosure_type', enclosure_type='bandpass')

    def test_ported_needs_the_tuning(self):
        self.refused('fb_hz', enclosure_type='ported')

    def test_ported_highpass_too_low(self):
        self.refused('sub_hpf_hz', enclosure_type='ported', fb_hz=40.0, sub_hpf_hz=29.9)
        self.refused('sub_hpf_hz', enclosure_type='ported', fb_hz=20.0, sub_hpf_hz=17.9)

    def test_not_finite(self):
        for name in ('session_minutes', 'async_clock_drift_ppm', 'limiter_db'):
            for value in (math.nan, math.inf, -math.inf):
                with self.subTest(name=name, value=value):
                    self.refused(name, **{name: value})

    def test_not_numbers(self):
        for name in NUMERIC:
            for value in (True, False, '48', [1], 1j, math.nan, math.inf, 10 ** 400):
                with self.subTest(name=name, value=type(value)), \
                        self.assertRaisesRegex(engine.AlsaXrunHeadroomError, f'^{name}: '):
                    engine.analyze(**{'enclosure_type': 'ported', 'fb_hz': 30.0, name: value})

    def test_none_is_refused_where_a_value_is_needed(self):
        for name in engine.DEFAULTS:
            if name not in ('fb_hz', 'sub_hpf_hz'):
                with self.subTest(name), self.assertRaisesRegex(engine.AlsaXrunHeadroomError, f'^{name}: '):
                    engine.analyze(**{name: None})

    def test_not_integers(self):
        for name in INTEGERS:
            with self.subTest(name), self.assertRaisesRegex(engine.AlsaXrunHeadroomError, f'^{name}: '):
                engine.analyze(**{name: 1024.0})

    def test_not_booleans(self):
        for name in BOOLEANS:
            for value in (0, 1, 'true', None):
                with self.subTest(name=name, value=value), \
                        self.assertRaisesRegex(engine.AlsaXrunHeadroomError, f'^{name}: '):
                    engine.analyze(**{name: value})

    def test_unknown_field_and_preset(self):
        with self.assertRaisesRegex(engine.AlsaXrunHeadroomError, '^volume: '):
            engine.analyze(volume=1)
        for preset in ('nope', '', 1, []):
            with self.subTest(preset=preset), self.assertRaisesRegex(engine.AlsaXrunHeadroomError, '^preset: '):
                engine.analyze(preset)

    def test_unsafe_presets(self):
        self.refused('session_minutes', UNSAFE[0])
        self.refused('chunksize', UNSAFE[1])


class Config(unittest.TestCase):
    def test_linter_is_clean_for_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                report = engine.analyze(name)
                result = lint(report)
                self.assertEqual((result['verdict'], result['violations'], result['warnings']), ('pass', [], []))
                self.assertEqual(report['dsp_linter'],
                                 {'verdict': 'pass', 'safe': True, 'violations': [], 'warnings': []})

    def test_linter_is_clean_for_every_channel_count(self):
        for count in (1, 2, 3, 8, 32):
            for name in (GOOD, PORTED):
                with self.subTest(count=count, name=name):
                    self.assertEqual(lint(engine.analyze(name, channel_count=count))['verdict'], 'pass')

    def test_requested_values_when_safe(self):
        devices = engine.build_camilladsp_config(PORTED, queuelimit=2)['devices']
        self.assertEqual([devices[key] for key in ('samplerate', 'chunksize', 'queuelimit', 'target_level',
                                                   'enable_rate_adjust')], [48000, 512, 2, 1024, True])

    def test_recommended_values_when_risky(self):
        for values in ({'preset': DRIFT}, {'preset': CPU}, {'chunksize': 256, 'sample_rate_hz': 44100,
                                                             'rt_prio_enabled': False}):
            with self.subTest(values):
                report = engine.analyze(**values)
                for key in ('chunksize', 'queuelimit', 'target_level', 'enable_rate_adjust'):
                    self.assertEqual(report['camilladsp_config']['devices'][key], report[f'recommended_{key}'])
                self.assertTrue(report['config_notes'])

    def test_emitted_settings_clear_the_risks(self):
        for name in (DRIFT, CPU):
            devices = engine.build_camilladsp_config(name)['devices']
            again = engine.analyze(name, **{key: devices[key] for key in ('chunksize', 'queuelimit', 'target_level',
                                                                         'enable_rate_adjust')})
            self.assertIn('ALSA_BUFFER_HEADROOM_SAFE', again['flags'])

    def test_target_level_that_camilladsp_rejects(self):
        for target, expected in ((8192, 8192), (8193, 2048), (32768, 2048), (1024, 1024), (1023, 2048), (0, 2048)):
            with self.subTest(target):
                report = engine.analyze(target_level=target)
                self.assertEqual(report['camilladsp_config']['devices']['target_level'], expected)
                self.assertEqual(bool(report['config_notes']), expected != target)

    def test_placeholders(self):
        devices = engine.build_camilladsp_config()['devices']
        self.assertEqual(devices['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')
        self.assertEqual(devices['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')

    def test_no_gain_is_above_zero(self):
        def gains(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key == 'gain':
                        yield item
                    yield from gains(item)
            elif isinstance(value, list):
                for item in value:
                    yield from gains(item)
        for name in SAFE:
            for count in (1, 2, 4):
                found = list(gains(engine.build_camilladsp_config(name, channel_count=count)))
                self.assertTrue(all(gain <= 0 for gain in found))
                self.assertEqual(bool(found), count != 2)

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            for count in (1, 2, 5):
                config = engine.build_camilladsp_config(name, channel_count=count, limiter_db=-3.0)
                step = config['pipeline'][-1]
                self.assertEqual(step['channels'], list(range(count)))
                last = config['filters'][step['names'][-1]]
                self.assertEqual((last['type'], last['parameters']['clip_limit']), ('Limiter', -3.0))

    def test_sealed_highpass(self):
        config = engine.build_camilladsp_config(GOOD)
        self.assertEqual(config['filters']['subsonic_highpass']['parameters'],
                         {'type': 'ButterworthHighpass', 'freq': 20.0, 'order': 4})
        self.assertIn('subsonic_highpass', config['pipeline'][-1]['names'])

    def test_ported_highpass_floor(self):
        for fb, expected in ((20.0, 18.0), (24.0, 18.0), (32.0, 24.0), (60.0, 45.0)):
            with self.subTest(fb):
                config = engine.build_camilladsp_config(PORTED, fb_hz=fb)
                self.assertEqual(config['filters']['subsonic_highpass']['parameters']['freq'], expected)
                engine.analyze(PORTED, fb_hz=fb, sub_hpf_hz=expected)

    def test_sealed_ignores_the_tuning(self):
        report = engine.analyze(PORTED, enclosure_type='sealed')
        self.assertIsNone(report['inputs']['fb_hz'])
        self.assertEqual(report['inputs']['sub_hpf_hz'], 20.0)

    def test_changed_configuration_is_refused(self):
        def boost(config):
            config['mixers']['outputs']['mapping'][0]['sources'][0]['gain'] = 1.0

        def loud(config):
            config['filters']['output_limiter']['parameters']['clip_limit'] = 0.0

        def order(config):
            config['pipeline'][-1]['names'].reverse()

        def bare(config):
            config['pipeline'].pop()

        for change in (boost, loud, order, bare, dict.clear):
            config = copy.deepcopy(engine.build_camilladsp_config())
            change(config)
            with self.subTest(change), self.assertRaises(engine.AlsaXrunHeadroomError):
                engine.render_yaml(config)

    def test_ported_yaml_with_a_low_highpass_is_refused(self):
        config = engine.build_camilladsp_config(PORTED)
        engine.render_yaml(config, 32.0)
        with self.assertRaises(engine.AlsaXrunHeadroomError):
            engine.render_yaml(config, 60.0)

    def test_inputs_are_not_changed(self):
        before = copy.deepcopy((engine.PRESETS, engine.DEFAULTS))
        for name in SAFE:
            engine.analyze(name, channel_count=2)
        self.assertEqual((engine.PRESETS, engine.DEFAULTS), before)


class CommandLine(unittest.TestCase):
    def test_safe_presets_exit_0(self):
        for name in SAFE:
            done = process('--preset', name)
            self.assertEqual((done.returncode, done.stderr), (0, ''))

    def test_unsafe_presets_exit_2_in_every_format(self):
        for name in UNSAFE:
            for extra in ((), ('--json',), ('--emit-yaml',)):
                status, out, err = cli('--preset', name, *extra)
                self.assertEqual((status, out), (2, ''))
                self.assertIn('refused', err)

    def test_unknown_preset(self):
        done = process('--preset', 'nope')
        self.assertEqual(done.returncode, 2)
        self.assertIn('preset', done.stderr)

    def test_default_preset(self):
        self.assertEqual(cli('--json'), cli('--json', '--preset', GOOD))

    def test_list_presets(self):
        status, out, _ = cli('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, [*SAFE, *UNSAFE]))
        self.assertEqual(set(engine.PRESETS), {*SAFE, *UNSAFE})
        self.assertEqual(list(strict(cli('--list-presets', '--json')[1])), [*SAFE, *UNSAFE])

    def test_json_fields(self):
        for name in SAFE:
            status, out, _ = cli('--preset', name, '--json')
            report = strict(out)
            self.assertEqual((status, report), (0, engine.analyze(name)))
            for key in ('inputs', 'period_ms', 'queue_ms', 'target_level_ms', 'drift_samples_per_sec',
                        'session_drift_samples', 'minutes_until_clock_xrun', 'est_compute_ms',
                        'cpu_period_utilization_pct', 'recommended_chunksize', 'recommended_queuelimit',
                        'recommended_target_level', 'recommended_enable_rate_adjust', 'flags', 'camilladsp_config'):
                self.assertIn(key, report)
            self.assertEqual(report['dsp_linter']['verdict'], 'pass')

    def test_emit_yaml(self):
        status, out, _ = cli('--preset', PORTED, '--emit-yaml')
        self.assertEqual(status, 0)
        for line in ('  samplerate: 48000', '  chunksize: 512', '  queuelimit: 4', '  target_level: 1024',
                     '  enable_rate_adjust: true', '    device: "hw:PLAYBACK_PLACEHOLDER"', '      freq: 24.0',
                     '      clip_limit: -1.0', '    names: ["subsonic_highpass", "output_limiter"]'):
            self.assertIn(line, out.splitlines())

    def test_emit_yaml_says_what_was_replaced(self):
        out = cli('--preset', DRIFT, '--emit-yaml')[1]
        self.assertIn('# NOTE: Recommended buffer settings', out)
        self.assertIn('  enable_rate_adjust: true', out.splitlines())

    def test_yaml_parses_to_the_configuration(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML is not installed')
        for name in SAFE:
            report = engine.analyze(name)
            self.assertEqual(yaml.safe_load(report['camilladsp_yaml']), report['camilladsp_config'])

    def test_every_option_overrides_the_preset(self):
        values = {'sample_rate_hz': 96000, 'chunksize': 2048, 'queuelimit': 6, 'target_level': 4096,
                  'async_clock_drift_ppm': 20.0, 'session_minutes': 30.0, 'host_cpu_tier': 'sbc_arm',
                  'channel_count': 2, 'biquad_count': 8, 'fir_taps': 1024, 'limiter_db': -2.0,
                  'enclosure_type': 'ported', 'fb_hz': 40.0, 'sub_hpf_hz': 35.0}
        options = [f"--{name.replace('_', '-')}={value}" for name, value in values.items()]
        status, out, err = cli('--preset', PORTED, '--json', '--no-enable-rate-adjust', '--no-rt-prio-enabled',
                               *options)
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(strict(out)['inputs'], {**values, 'enable_rate_adjust': False, 'rt_prio_enabled': False,
                                                 'allow_xrun_unsafe_buffer': False})

    def test_positive_switches(self):
        out = cli('--preset', DRIFT, '--json', '--enable-rate-adjust', '--rt-prio-enabled')[1]
        self.assertIsNone(strict(out)['minutes_until_clock_xrun'])

    def test_malformed_options(self):
        for options in (('--chunksize', '1024.5'), ('--limiter-db', 'loud'), ('--chunk', '1024'), ('--nope',)):
            self.assertEqual(cli(*options)[0], 2)

    def test_text_report(self):
        out = cli('--preset', DRIFT)[1]
        self.assertIn('in 14.2 minutes', out)
        self.assertIn('CLOCK_DRIFT_XRUN_RISK', out)


class Repository(unittest.TestCase):
    def test_registered_in_the_runner(self):
        text = (ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8')
        found = re.search(r"^TESTS = (\((?:[^()#'\"]|#[^\n]*|'[^'\n]*'|\"[^\"\n]*\")*\))", text, re.M)
        TESTS = ast.literal_eval(found[1])
        self.assertIn('alsa_xrun_headroom_engine.py', TESTS)

    def test_imports_only_the_standard_library(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for item in node.names:
                    self.assertIn(item.name.split('.')[0], sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                self.assertIn(node.module.split('.')[0], sys.stdlib_module_names)

    def test_documentation_shows_the_real_output(self):
        text = (ROOT / 'docs' / 'alsa-xrun-headroom-engine.md').read_text(encoding='utf-8')
        examples = re.findall(r'^\$ python3 -m garage_audio\.alsa_xrun_headroom_engine(.*)\n((?:(?!```|\$ ).*\n)+)',
                              text, re.M)
        self.assertGreaterEqual(len(examples), 4)
        for options, shown in examples:
            with self.subTest(options):
                _, out, err = cli(*options.split())
                self.assertEqual(shown, out + err)


if __name__ == '__main__':
    unittest.main()
