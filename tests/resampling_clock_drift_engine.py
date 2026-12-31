"""The resampling and clock drift engine: drift, buffers, profiles, hard bounds, CamillaDSP output, command line, page.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Standard library only.
Run with PYTHONPATH=. python3 -B tests/resampling_clock_drift_engine.py.
"""
import contextlib
import io
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter
from garage_audio import dsp_pipeline_budget_engine as budget
from garage_audio import resampling_clock_drift_engine as engine

DOC = ROOT / 'docs/resampling-clock-drift-engine.md'
MODULE = 'garage_audio.resampling_clock_drift_engine'
VALID = ('pi4_spotify_44k1_to_48k_dac', 'n100_hires_96k_balanced', 'high_drift_100ppm_loopback_guard',
         'low_latency_video_sync_48k')
UNSAFE = {'unsafe_limiter': 'limiter_dbfs', 'invalid_zero_chunksize': 'chunksize'}
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, None, '80', [80], {}, 1j, 10 ** 400)
ORDER = ('VeryFast', 'Fast', 'Balanced', 'Accurate')


def run(*argv):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


def main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def codes(**parameters):
    return [item['code'] for item in engine.analyze(**parameters)['warnings']]


def preset(name, **changes):
    return engine.analyze(**{**engine.preset_parameters(name), **changes})


def _read_back(text):
    """The mapping that the YAML of the module says: nested blocks, with values and list entries as JSON."""
    root = {}
    stack = [(-1, root, None, None)]        # indent, mapping, its parent and its key there
    for line in text.splitlines():
        indent, body = len(line) - len(line.lstrip()), line.strip()
        while indent <= stack[-1][0]:
            stack.pop()
        _, mapping, parent, key = stack[-1]
        if body.startswith('- '):
            if not isinstance(parent[key], list):
                parent[key] = []
            parent[key].append(json.loads(body[2:]))
        elif body.endswith(':'):
            mapping[body[:-1]] = {}
            stack.append((indent, mapping[body[:-1]], mapping, body[:-1]))
        else:
            name, value = body.split(': ', 1)
            mapping[name] = json.loads(value)
    return root


class Drift(unittest.TestCase):
    def test_playback_drift_known_values(self):
        for rate, ppm, expected in ((48000, 50, 2.4), (44100, 100, 4.41), (96000, 20, 1.92), (192000, 1000, 192.0)):
            self.assertAlmostEqual(engine.drift_samples_per_s(rate, ppm), expected, places=12)

    def test_drift_matches_exact_fractions_at_every_rate(self):
        for rate in engine.SAMPLE_RATES_HZ:
            for ppm in (1, 5, 37, 200, 1000):
                drift = engine.analyze(playback_rate_hz=rate, clock_drift_ppm=ppm)['drift']
                self.assertAlmostEqual(drift['playback_samples_per_s'], float(Fraction(rate * ppm, 10 ** 6)), places=8)

    def test_capture_side_uses_the_capture_rate(self):
        drift = engine.analyze(capture_rate_hz=44100, playback_rate_hz=48000, clock_drift_ppm=50)['drift']
        self.assertEqual((drift['capture_samples_per_s'], drift['playback_samples_per_s']), (2.205, 2.4))

    def test_conversion_ratio(self):
        self.assertAlmostEqual(engine.analyze()['drift']['conversion_ratio'], 160 / 147, places=8)

    def test_underrun_time_known_value(self):
        # 2048 frames at 2.4 frames per second.
        self.assertAlmostEqual(engine.analyze()['without_rate_adjust']['time_to_underrun_s'], 853.333333, places=6)

    def test_overrun_time_uses_the_room_above_the_target(self):
        result = engine.analyze(target_level=1536)['without_rate_adjust']
        self.assertEqual(result['capacity_frames'], 4096)
        self.assertAlmostEqual(result['time_to_overrun_s'], 2560 / 2.4, places=5)
        self.assertAlmostEqual(result['time_to_underrun_s'], 1536 / 2.4, places=5)

    def test_first_dropout_is_the_nearer_end(self):
        for target, key in ((1300, 'time_to_underrun_s'), (2800, 'time_to_overrun_s')):
            result = engine.analyze(target_level=target)['without_rate_adjust']
            self.assertEqual(result['first_dropout_s'], result[key])

    def test_simulated_buffer_runs_empty_at_the_stated_time(self):
        level, seconds = 512.0, 0
        while level > 0:
            level -= 48000 * (1 + 1000e-6) - 48000
            seconds += 1
        stated = engine.time_to_dropout(512, 1024, engine.drift_samples_per_s(48000, 1000))[0]
        self.assertLess(abs(seconds - stated), 1)

    def test_zero_ppm_has_no_time(self):
        result = engine.analyze(clock_drift_ppm=0)
        self.assertEqual(result['drift']['playback_samples_per_s'], 0)
        for key in ('time_to_underrun_s', 'time_to_overrun_s', 'first_dropout_s'):
            self.assertIsNone(result['without_rate_adjust'][key])

    def test_twice_the_drift_is_half_the_time(self):
        slow, fast = (engine.analyze(clock_drift_ppm=ppm)['without_rate_adjust']['first_dropout_s'] for ppm in (50, 100))
        self.assertAlmostEqual(slow, 2 * fast, places=5)

    def test_asynchronous(self):
        for capture, ppm, expected in ((48000, 0, False), (48000, 5, True), (44100, 0, True)):
            self.assertIs(engine.analyze(capture_rate_hz=capture, clock_drift_ppm=ppm)['drift']['asynchronous'], expected)


class Latency(unittest.TestCase):
    def test_total_known_value(self):
        # (1024 + 2048 + 96) / 48 frames per ms
        self.assertAlmostEqual(engine.analyze()['latency']['total_ms'], 66.0, places=6)

    def test_parts_add_up(self):
        for name in VALID:
            latency = preset(name)['latency']
            parts = latency['chunk_ms'] + latency['target_level_ms'] + latency['resampler_ms']
            self.assertAlmostEqual(latency['total_ms'], parts, places=5)

    def test_scales_with_chunksize(self):
        first, second = (engine.buffer_latency(size, 2048, 'Balanced', 48000) for size in (1024, 2048))
        self.assertAlmostEqual(second['chunk_ms'], 2 * first['chunk_ms'], places=5)
        self.assertAlmostEqual(second['total_ms'] - first['total_ms'], 1024 / 48, places=5)

    def test_scales_with_target_level(self):
        first, second = (engine.analyze(target_level=level)['latency'] for level in (1500, 2460))
        self.assertAlmostEqual(second['total_ms'] - first['total_ms'], 20.0, places=5)
        self.assertEqual(first['chunk_ms'], second['chunk_ms'])

    def test_twice_the_rate_is_half_the_latency(self):
        slow, fast = (engine.buffer_latency(1024, 2048, 'Fast', rate)['total_ms'] for rate in (48000, 96000))
        self.assertAlmostEqual(slow, 2 * fast, places=5)

    def test_queuelimit_does_not_change_the_latency(self):
        self.assertEqual(engine.analyze(queuelimit=4)['latency'], engine.analyze(queuelimit=8)['latency'])


class Profiles(unittest.TestCase):
    def test_taps(self):
        self.assertEqual({name: spec[0] for name, spec in engine.PROFILES.items()},
                         {'VeryFast': 64, 'Fast': 128, 'Balanced': 192, 'Accurate': 256})

    def test_latency_known_values(self):
        for name, taps in zip(ORDER, (64, 128, 192, 256)):
            self.assertAlmostEqual(engine.resampler_latency_ms(name, 48000), taps / 2 / 48, places=9)

    def test_latency_matches_the_budget_engine(self):
        for name in ORDER[1:]:
            for rate in budget.SAMPLE_RATES_HZ:
                self.assertEqual(engine.resampler_latency_ms(name, rate), budget.resampler_latency_ms(name, rate))

    def test_better_profiles_cost_more_on_every_host(self):
        for tier in engine.HOST_TIERS:
            rows = [engine.analyze(host_tier=tier)['profiles'][name] for name in ORDER]
            for key in ('taps', 'latency_ms', 'aliasing_rejection_db', 'cpu_percent'):
                values = [row[key] for row in rows]
                self.assertTrue(all(a < b for a, b in zip(values, values[1:])), (tier, key, values))

    def test_selected_profile_is_reported(self):
        for name in ORDER:
            report = engine.analyze(resampler_profile=name)
            self.assertEqual(report['resampler'], {'type': 'AsyncSinc', 'profile': name, **report['profiles'][name]})
            self.assertEqual(report['config']['devices']['resampler'], {'type': 'AsyncSinc', 'profile': name})

    def test_cpu_matches_the_budget_engine(self):
        for tier, (name, _) in engine.HOST_TIERS.items():
            for profile in ORDER[1:]:
                pipeline = budget.Pipeline(resampler=profile, limiters=2, biquads=6)
                self.assertAlmostEqual(engine.estimate_cpu_percent(tier, 2, 48000, profile, 1024, 6),
                                       budget.estimate_cpu_percent(pipeline, name), places=9)

    def test_faster_hosts_have_less_load(self):
        loads = [engine.estimate_cpu_percent(tier, 2, 48000, 'Balanced') for tier in
                 ('pi4', 'pi5', 'n100', 'x86_desktop')]
        self.assertEqual(loads, sorted(loads, reverse=True))

    def test_cpu_rises_with_channels_and_rate(self):
        base = engine.estimate_cpu_percent('pi4', 2, 48000, 'Balanced')
        self.assertGreater(engine.estimate_cpu_percent('pi4', 4, 48000, 'Balanced'), base)
        self.assertAlmostEqual(engine.estimate_cpu_percent('pi4', 2, 96000, 'Balanced'), 2 * base, places=9)

    def test_overload_warns(self):
        self.assertEqual(codes(channels=8, playback_rate_hz=192000, chunksize=4096, target_level=8192), ['CPU_HIGH'])

    def test_estimates_are_labelled(self):
        note = engine.analyze()['estimate_note']
        for word in ('CPU', 'rejection', 'latency', 'jitter', 'estimates'):
            self.assertIn(word, note)


class Bounds(unittest.TestCase):
    def test_target_window_known_value(self):
        # One chunk, 4 ms of 48 frames, and four periods of 2.4 frames rounded up.
        bounds = engine.analyze()['safe_bounds']
        self.assertEqual(bounds['target_level_min'], 1024 + 192 + 10)
        self.assertEqual(bounds['target_level_max'], 4096 - 1226)
        self.assertEqual(bounds['recommended_target_level'], 2048)

    def test_target_warns_only_outside_the_window(self):
        for level, expected in ((1225, True), (1226, False), (2870, False), (2871, True)):
            self.assertEqual('TARGET_LEVEL_UNSAFE' in codes(target_level=level), expected, level)

    def test_no_window_warns(self):
        bounds = engine.analyze(queuelimit=2, target_level=1024)['safe_bounds']
        self.assertGreater(bounds['target_level_min'], bounds['target_level_max'])
        self.assertIsNone(bounds['recommended_target_level'])
        self.assertIsNone(bounds['adjust_period_max_s'])
        self.assertEqual(codes(queuelimit=2, target_level=1024), ['NO_SAFE_TARGET_LEVEL'])

    def test_adjust_period_maximum_known_value(self):
        # 2048 - 1024 - 192 = 832 frames to spare, 48 frames per second, four periods.
        self.assertEqual(engine.analyze(clock_drift_ppm=1000)['safe_bounds']['adjust_period_max_s'], 4.333)

    def test_adjust_period_too_long_warns(self):
        self.assertEqual(codes(clock_drift_ppm=1000, adjust_period_s=4.3), [])
        self.assertIn('ADJUST_PERIOD_UNSAFE', codes(clock_drift_ppm=1000, adjust_period_s=5))
        self.assertEqual(codes(clock_drift_ppm=0.001, adjust_period_s=30), [])
        self.assertEqual(codes(clock_drift_ppm=0.001, adjust_period_s=31), ['ADJUST_PERIOD_UNSAFE'])

    def test_adjust_period_too_short_warns(self):
        self.assertEqual(codes(adjust_period_s=0.4), ['ADJUST_PERIOD_UNSAFE'])
        self.assertEqual(codes(adjust_period_s=0.5), [])

    def test_shortest_period_grows_with_the_chunk(self):
        bounds = engine.analyze(chunksize=4800, target_level=9600)['safe_bounds']
        self.assertEqual(bounds['adjust_period_min_s'], 2.0)

    def test_jitter_allowance_falls_with_the_host(self):
        jitter = [engine.analyze(host_tier=tier)['safe_bounds']['jitter_allowance_samples']
                  for tier in ('pi4', 'pi5', 'n100', 'x86_desktop')]
        self.assertEqual(jitter, [192, 120, 96, 48])

    def test_more_drift_narrows_the_window(self):
        lows = [engine.analyze(clock_drift_ppm=ppm)['safe_bounds']['target_level_min'] for ppm in (0, 100, 500, 1000)]
        self.assertEqual(lows, sorted(set(lows)))

    def test_window_survives_the_worst_case(self):
        # From either end of the window: a late wake-up, one chunk and four periods of drift stay inside the buffer.
        for ppm in (5, 200, 1000):
            bounds = engine.analyze(clock_drift_ppm=ppm)['safe_bounds']
            loss = 1024 + 192 + 4 * 48000 * ppm / 1e6
            self.assertGreaterEqual(bounds['target_level_min'] - loss, 0)
            self.assertLessEqual(bounds['target_level_max'] + loss, 4096)


class RateAdjust(unittest.TestCase):
    def test_disabled_on_a_loopback_warns_with_the_time(self):
        report = preset('high_drift_100ppm_loopback_guard', enable_rate_adjust=False)
        self.assertEqual([item['code'] for item in report['warnings']], ['RATE_ADJUST_DISABLED'])
        self.assertAlmostEqual(report['without_rate_adjust']['first_dropout_s'], 2048 / 4.8, places=5)
        self.assertIn('7.1 min at 100 ppm', report['warnings'][0]['message'])

    def test_disabled_with_different_rates_and_no_drift_warns(self):
        report = engine.analyze(clock_drift_ppm=0, enable_rate_adjust=False)
        self.assertEqual([item['code'] for item in report['warnings']], ['RATE_ADJUST_DISABLED'])
        self.assertIn('14.2 min at 50 ppm', report['warnings'][0]['message'])

    def test_disabled_and_synchronous_is_fine(self):
        self.assertEqual(codes(capture_rate_hz=48000, clock_drift_ppm=0, enable_rate_adjust=False), [])

    def test_enabled_does_not_warn(self):
        self.assertEqual(codes(clock_drift_ppm=200), [])

    def test_setting_reaches_the_configuration(self):
        for value in (True, False):
            self.assertIs(engine.analyze(enable_rate_adjust=value)['config']['devices']['enable_rate_adjust'], value)


class Refusals(unittest.TestCase):
    def refused(self, name, *values, **others):
        for value in values:
            with self.subTest(name=name, value=repr(value)[:40]):
                with self.assertRaises(engine.ResamplingClockDriftError) as caught:
                    engine.analyze(**{**others, name: value})
                self.assertTrue(str(caught.exception).startswith(name + ': '), caught.exception)
                self.assertEqual(caught.exception.parameter, name)

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(engine.ResamplingClockDriftError, ValueError))

    def test_things_that_are_not_numbers(self):
        optional = ('port_tuning_hz', 'subsonic_hpf_hz')
        for name, default in engine.DEFAULTS.items():
            if type(default) in (int, float) or name in optional:
                self.refused(name, *(value for value in NOT_NUMBERS if value is not None or name not in optional))

    def test_sample_rates(self):
        for name in ('capture_rate_hz', 'playback_rate_hz'):
            self.refused(name, 0, -48000, 22050, 48001, 384000, 48000.0)

    def test_drift(self):
        self.refused('clock_drift_ppm', -1, -0.001, 1000.1, 5e-324)

    def test_channels(self):
        self.refused('channels', 0, 1, 9, 2.0)

    def test_buffers(self):
        self.refused('chunksize', 0, -1024, 15, 65537, 1024.0)
        self.refused('queuelimit', 0, -1, 65)
        self.refused('target_level', 0, -1, 4096, 5000)

    def test_adjust_period(self):
        self.refused('adjust_period_s', 0, -1, 0.05, 601)

    def test_choices(self):
        self.refused('host_tier', 'pi3', '', None, 4, ['pi4'])
        self.refused('resampler_profile', 'balanced', 'None', None, True)
        self.refused('enable_rate_adjust', 1, 0, None, 'yes')

    def test_limiter(self):
        self.refused('limiter_dbfs', 0, -0.05, 3, -12.01)

    def test_eq_only_cuts(self):
        self.refused('peq_gains_db', [0.01], [-3, 1], [-25], [math.nan], [True], ['-3'], '-3', -3, None, [-1] * 9)
        self.refused('shelf_gain_db', 0.01, 6, -25)

    def test_shelf_q(self):
        self.refused('shelf_q', 0.7072, 1, 0, -0.5)

    def test_delays(self):
        self.refused('delays_ms', [-0.1], [20.1], [0, 0, 0], [math.inf], None, 1)

    def test_subsonic(self):
        self.refused('subsonic_hpf_hz', 17.9, 101)
        self.refused('subsonic_hpf_hz', 27.9, port_tuning_hz=40)
        self.refused('subsonic_hpf_hz', 17.9, port_tuning_hz=20)
        self.refused('port_tuning_hz', 0, -30, 101)

    def test_unknown_parameter(self):
        self.refused('boost_db', 3)

    def test_both_ends_of_the_bounds_are_allowed(self):
        for name, values in {'limiter_dbfs': (-12, -0.1), 'shelf_q': (0.1, 0.7071), 'shelf_gain_db': (-24, 0),
                             'delays_ms': ([0, 20],), 'clock_drift_ppm': (0, 0.001, 1000), 'channels': (2, 8),
                             'target_level': (1, 4095)}.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    self.assertEqual(engine.analyze(**{name: value})['lint']['verdict'], 'pass')

    def test_unsafe_configuration_is_caught_behind_the_validation(self):
        for change in (lambda c: c['filters']['limiter']['parameters'].update(clip_limit=0.0),
                       lambda c: c['filters']['headroom']['parameters'].update(gain=1.0),
                       lambda c: c['filters']['shelf']['parameters'].update(q=1.0),
                       lambda c: c['filters']['subsonic']['parameters'].update(freq=15.0),
                       lambda c: c['pipeline'].pop()):
            config = preset('high_drift_100ppm_loopback_guard')['config']
            self.assertTrue(engine.assert_safe_config(config, 30.0))
            change(config)
            with self.assertRaises(engine.ResamplingClockDriftError):
                engine.assert_safe_config(config, 30.0)


class Configuration(unittest.TestCase):
    def test_every_valid_preset_is_ok(self):
        for name in VALID:
            report = preset(name)
            self.assertEqual((report['status'], report['warnings']), ('ok', []), name)

    def test_presets_are_the_documented_ones(self):
        self.assertEqual(set(engine.PRESETS), {*VALID, *UNSAFE})

    def test_unsafe_presets_are_refused(self):
        for name, parameter in UNSAFE.items():
            with self.assertRaises(engine.ResamplingClockDriftError) as caught:
                preset(name)
            self.assertEqual(caught.exception.parameter, parameter)

    def test_yaml_reads_back_and_lints_clean(self):
        for name in VALID:
            with self.subTest(name=name):
                report = preset(name)
                written = _read_back(report['yaml'])
                self.assertEqual(written, report['config'])
                lint = dsp_linter.lint_dsp_config(written, **engine.lint_options(report['inputs']))
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_every_filter_at_once_lints_clean(self):
        for rate in engine.SAMPLE_RATES_HZ:
            report = engine.analyze(playback_rate_hz=rate, channels=8, peq_gains_db=[-6] * 8, shelf_gain_db=-6,
                                    delays_ms=[0, 1, 2, 3, 4, 5, 6, 20], port_tuning_hz=35)
            self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []}, rate)
            self.assertEqual(_read_back(report['yaml']), report['config'])

    def test_devices(self):
        devices = engine.analyze()['config']['devices']
        self.assertEqual({key: devices[key] for key in ('samplerate', 'capture_samplerate', 'chunksize', 'queuelimit',
                                                        'target_level', 'adjust_period', 'enable_rate_adjust')},
                         {'samplerate': 48000, 'capture_samplerate': 44100, 'chunksize': 1024, 'queuelimit': 4,
                          'target_level': 2048, 'adjust_period': 1.0, 'enable_rate_adjust': True})
        self.assertEqual([devices[side]['device'] for side in ('capture', 'playback')],
                         ['hw:CHANGE_ME_CAPTURE', 'hw:CHANGE_ME_PLAYBACK'])

    def test_limiter_is_last_on_every_channel(self):
        config = engine.analyze(channels=4, delays_ms=[1, 0, 2], limiter_dbfs=-3)['config']
        for channel in range(4):
            chain = [name for step in config['pipeline'] if channel in step['channels'] for name in step['names']]
            self.assertEqual(chain[-1], 'limiter')
            self.assertEqual(f'delay_{channel}' in chain, channel in (0, 2))
        self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -3.0)

    def test_subsonic_highpass_follows_the_port(self):
        for tuning, expected in ((20, 18.0), (30, 21.0), (40, 28.0)):
            config = engine.analyze(port_tuning_hz=tuning)['config']
            self.assertEqual(config['filters']['subsonic']['parameters']['freq'], expected)
        self.assertNotIn('subsonic', engine.analyze()['config']['filters'])
        self.assertEqual(engine.analyze(subsonic_hpf_hz=25)['config']['filters']['subsonic']['parameters']['freq'], 25)

    def test_no_filter_has_a_positive_gain(self):
        report = engine.analyze(peq_gains_db=[0, -3], shelf_gain_db=-1)
        gains = [item['parameters'].get('gain', 0) for item in report['config']['filters'].values()]
        self.assertLessEqual(max(gains), 0)

    def test_input_and_presets_are_not_changed(self):
        gains = [-3]
        engine.analyze(peq_gains_db=gains)['inputs']['peq_gains_db'].append(1)
        engine.list_presets()['n100_hires_96k_balanced']['parameters'].clear()
        self.assertEqual((gains, engine.DEFAULTS['peq_gains_db']), ([-3], []))
        self.assertTrue(engine.PRESETS['n100_hires_96k_balanced']['parameters'])


class CommandLine(unittest.TestCase):
    def test_valid_presets_exit_0_with_json(self):
        for name in VALID:
            done = run('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (0, ''), name)
            self.assertEqual(json.loads(done.stdout), preset(name))

    def test_unsafe_presets_exit_2(self):
        for name, parameter in UNSAFE.items():
            done = run('--preset', name)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertTrue(done.stderr.startswith(f'error: {parameter}: '), done.stderr)

    def test_refusal_as_json(self):
        code, out, err = main('--preset', 'unsafe_limiter', '--json')
        self.assertEqual((code, json.loads(out)['status'], json.loads(out)['parameter']), (2, 'refused', 'limiter_dbfs'))
        self.assertTrue(err)

    def test_warning_exits_1(self):
        done = run('--preset', 'high_drift_100ppm_loopback_guard', '--no-enable-rate-adjust', '--json')
        self.assertEqual(done.returncode, 1)
        self.assertEqual(json.loads(done.stdout)['warnings'][0]['code'], 'RATE_ADJUST_DISABLED')

    def test_json_is_strict_and_deterministic(self):
        def refuse(text):
            raise AssertionError(text)

        first, second = (main('--clock-drift-ppm', '0', '--json')[1] for _ in range(2))
        self.assertEqual(first, second)
        self.assertIsNone(json.loads(first, parse_constant=refuse)['without_rate_adjust']['first_dropout_s'])

    def test_yaml_is_only_the_configuration(self):
        for name in VALID:
            code, out, err = main('--preset', name, '--yaml')
            self.assertEqual((code, err), (0, ''))
            self.assertEqual(_read_back(out), preset(name)['config'])
        code, out, err = main('--no-enable-rate-adjust', '--yaml')
        self.assertEqual(code, 1)
        self.assertIn('RATE_ADJUST_DISABLED', err)
        self.assertFalse(_read_back(out)['devices']['enable_rate_adjust'])

    def test_bad_flags_exit_2_without_a_traceback(self):
        for argv, name in ((('--chunksize', '0'), 'chunksize'), (('--chunksize', '10.5'), 'chunksize'),
                           (('--queuelimit', '0'), 'queuelimit'), (('--target-level', '4096'), 'target_level'),
                           (('--capture-rate-hz', '22050'), 'capture_rate_hz'),
                           (('--clock-drift-ppm', 'nan'), 'clock_drift_ppm'),
                           (('--clock-drift-ppm', '-5'), 'clock_drift_ppm'),
                           (('--limiter-dbfs', '0'), 'limiter_dbfs'), (('--peq-gains-db', '3'), 'peq_gains_db'),
                           (('--shelf-q', '1'), 'shelf_q'), (('--delays-ms', '0,21'), 'delays_ms'),
                           (('--delays-ms', 'a'), 'delays_ms'), (('--channels', '1'), 'channels'),
                           (('--port-tuning-hz', '40', '--subsonic-hpf-hz', '20'), 'subsonic_hpf_hz'),
                           (('--preset', 'nope'), 'preset')):
            code, out, err = main(*argv)
            self.assertEqual((code, out), (2, ''), argv)
            self.assertTrue(err.startswith(f'error: {name}: '), err)
        for argv in (('--nope',), ('--json', '--yaml')):
            self.assertEqual(main(*argv)[0], 2)

    def test_refused_flag_through_the_entry_point(self):
        done = run('--limiter-dbfs', '0')
        self.assertEqual(done.returncode, 2)
        self.assertNotIn('Traceback', done.stderr)

    def test_flags_override_the_preset(self):
        code, out, _ = main('--preset', 'n100_hires_96k_balanced', '--resampler-profile', 'Accurate',
                            '--peq-gains-db=-1,-2,-3', '--host-tier', 'x86_desktop', '--json')
        inputs = json.loads(out)['inputs']
        self.assertEqual((code, inputs['resampler_profile'], inputs['peq_gains_db'], inputs['host_tier'],
                          inputs['playback_rate_hz']), (0, 'Accurate', [-1, -2, -3], 'x86_desktop', 96000))

    def test_list_presets(self):
        code, out, _ = main('--list-presets')
        self.assertEqual(code, 0)
        for name in engine.PRESETS:
            self.assertIn(name, out)
        self.assertEqual(json.loads(main('--list-presets', '--json')[1]), engine.list_presets())

    def test_help_documents_the_exit_status(self):
        code, out, _ = main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status: 0 ok, 1 warnings, 2 refused.', ' '.join(out.split()))


class Page(unittest.TestCase):
    def test_examples_are_real(self):
        text = DOC.read_text()
        blocks = re.findall(r'^```sh\n(.*?)^```\n\n```text\n(.*?)^```$', text, re.M | re.S)
        self.assertEqual(len(blocks), text.count('```sh\n'))
        self.assertGreaterEqual(len(blocks), 8)
        for command, expected in blocks:
            command = command.strip()
            self.assertTrue(command.endswith('; echo "exit $?"'), command)
            argv = shlex.split(command.removesuffix('; echo "exit $?"'))
            self.assertEqual(argv[:3], ['python3', '-m', MODULE], command)
            done = run(*argv[3:])
            self.assertEqual(f'{done.stdout}{done.stderr}exit {done.returncode}\n', expected, command)

    def test_bounds_and_numbers_of_the_page(self):
        text = DOC.read_text()
        for tier, (_, jitter) in engine.HOST_TIERS.items():
            self.assertRegex(text, rf'{jitter:g} ms on\s+`{tier}`')
        for name in ORDER:
            self.assertIn(f'| `{name}` | {engine.PROFILES[name][0]} | {engine.resampler_latency_ms(name, 48000):.2f} ms | '
                          f'{engine.REJECTION_DB[name]:g} dB |', text)
        report = engine.analyze(capture_rate_hz=44100, playback_rate_hz=48000, clock_drift_ppm=50)
        self.assertIn(f"# {report['without_rate_adjust']['first_dropout_s']}", text)
        self.assertIn(f"# {report['safe_bounds']['target_level_min']}\n", text)


if __name__ == '__main__':
    unittest.main()
