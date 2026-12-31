"""Tests of garage_audio.usb_clock_sync_engine. Synthetic, offline, standard library only."""
import ast
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import usb_clock_sync_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml  # noqa: E402

UMIK, LOOPBACK, HUB, SAME, FAULTY = engine.SAFE_PRESETS
BASE = {'samplerate_hz': 48000, 'clock_domain': 'independent_usb_crystals', 'drift_ppm': 100.0,
        'enable_rate_adjust': True, 'chunksize': 1024, 'target_level': 2048, 'capture_channels': 2,
        'playback_channels': 2, 'bit_depth': 24, 'usb_topology': 'dedicated_root_port', 'device_ma': 200.0}
DOC = ROOT / 'docs' / 'usb-clock-sync-engine.md'


def spec(**changes):
    return {**BASE, **changes}


def analyze(**changes):
    return engine.analyze(spec(**changes))


def codes(report):
    return [item['code'] for item in report['flags']]


def cli(*args):
    return subprocess.run([sys.executable, '-m', 'garage_audio.usb_clock_sync_engine', *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


class DriftTest(unittest.TestCase):
    def test_frames_per_second_at_48k(self):
        self.assertAlmostEqual(engine.drift_frames_per_sec(48000, 100), 4.8, places=12)

    def test_frames_per_second_at_44k1(self):
        self.assertAlmostEqual(engine.drift_frames_per_sec(44100, 45), 1.9845, places=12)

    def test_frames_per_second_at_192k(self):
        self.assertAlmostEqual(engine.drift_frames_per_sec(192000, 50), 9.6, places=12)

    def test_sign_does_not_change_the_rate(self):
        self.assertEqual(engine.drift_frames_per_sec(48000, -100), engine.drift_frames_per_sec(48000, 100))

    def test_no_drift_is_zero_frames(self):
        self.assertEqual(engine.drift_frames_per_sec(48000, 0), 0)

    def test_headroom_when_the_buffer_fills(self):        # 4 * 1024 - 1024
        self.assertEqual(engine.buffer_headroom_frames(1024, 1024, 10), 3072)

    def test_headroom_when_the_buffer_drains(self):
        self.assertEqual(engine.buffer_headroom_frames(1024, 1024, -10), 1024)

    def test_headroom_without_drift_is_the_nearer_side(self):
        self.assertEqual(engine.buffer_headroom_frames(1024, 3000, 0), 1096)

    def test_time_to_overrun(self):                       # 3072 / 4.8
        self.assertAlmostEqual(engine.time_to_xrun_s(48000, 100, 1024, 1024), 640.0, places=9)

    def test_time_to_underrun(self):                      # 1024 / 4.8
        self.assertAlmostEqual(engine.time_to_xrun_s(48000, -100, 1024, 1024), 213.3333333, places=6)

    def test_no_drift_never_ends(self):
        self.assertIsNone(engine.time_to_xrun_s(48000, 0, 1024, 1024))

    def test_vanishing_drift_stays_valid_json(self):
        for drift in (1e-300, 1e-310, 5e-324):
            json.dumps(analyze(drift_ppm=drift, enable_rate_adjust=False), allow_nan=False)
        self.assertIsNone(engine.time_to_xrun_s(48000, 5e-324, 1024, 1024))

    def test_empty_buffer_underruns_at_once(self):
        self.assertEqual(analyze(target_level=0, drift_ppm=-10, enable_rate_adjust=False)['clock']['time_to_xrun_s'], 0)

    def test_direction(self):
        self.assertEqual([analyze(drift_ppm=ppm)['clock']['direction'] for ppm in (5, -5, 0)],
                         ['overrun', 'underrun', None])

    def test_rate_adjust_absorbs_the_drift(self):
        clock = analyze()['clock']
        self.assertTrue(clock['drift_absorbed'])
        self.assertIsNone(clock['time_to_xrun_s'])
        self.assertAlmostEqual(clock['uncorrected_time_to_xrun_s'], 426.667)


class ClockFlagTest(unittest.TestCase):
    def test_disabled_for_every_async_domain(self):
        for domain in engine.ASYNC_DOMAINS:
            self.assertIn('RATE_ADJUST_DISABLED_ASYNC_DOMAINS', codes(analyze(
                clock_domain=domain, enable_rate_adjust=False)))

    def test_disabled_is_right_for_sync_domains(self):
        for domain in engine.SYNC_DOMAINS:
            self.assertEqual(codes(analyze(clock_domain=domain, enable_rate_adjust=False, drift_ppm=0)), [])

    def test_imminent_below_an_hour_only(self):           # 2048 / (48000 * ppm / 1e6) = 3600 at 11.85 ppm
        for ppm, expected in ((11.9, True), (11.8, False)):
            found = codes(analyze(drift_ppm=ppm, enable_rate_adjust=False))
            self.assertEqual('CLOCK_DRIFT_XRUN_IMMINENT' in found, expected, ppm)

    def test_not_imminent_with_rate_adjust(self):
        self.assertEqual(codes(analyze()), [])

    def test_usb_rate_adjust_needs_an_async_resampler(self):
        for resampler in (None, 'Synchronous'):
            report = analyze(resampler=resampler)
            self.assertEqual(codes(report), ['RATE_ADJUST_WITHOUT_ASYNC_RESAMPLER', 'CLOCK_DRIFT_XRUN_IMMINENT'])
            self.assertAlmostEqual(report['clock']['time_to_xrun_s'], 426.667)

    def test_loopback_rate_adjust_needs_no_resampler(self):
        report = analyze(clock_domain='alsa_loopback_software', resampler=None)
        self.assertEqual(codes(report), [])
        self.assertTrue(report['clock']['drift_absorbed'])

    def test_fault_above_500_ppm_only(self):
        for ppm, expected in ((500, False), (-500, False), (500.1, True), (-501, True)):
            self.assertEqual('EXCESSIVE_DRIFT_HARDWARE_FAULT' in codes(analyze(drift_ppm=ppm)), expected, ppm)

    def test_fault_sets_the_status(self):
        self.assertEqual(analyze(drift_ppm=-900)['status'], 'FAULT')

    def test_same_clock_resampling_is_information(self):
        for changes in ({}, {'enable_rate_adjust': False, 'resampler': 'AsyncSinc'}):
            report = analyze(clock_domain='same_hardware_clock', drift_ppm=0, **changes)
            self.assertEqual(codes(report), ['SAME_CLOCK_UNNECESSARY_RESAMPLING'])
            self.assertEqual((report['status'], report['flags'][0]['severity']), ('OK', 'info'))

    def test_drift_on_one_clock_is_suspect(self):
        self.assertIn('SYNC_LOCK_SUSPECT', codes(analyze(clock_domain='word_clock_synced', enable_rate_adjust=False)))


class RecommendationTest(unittest.TestCase):
    def plan(self, **changes):
        return analyze(**changes)['recommendation']

    def test_async_domains_adjust(self):
        for domain in engine.ASYNC_DOMAINS:
            plan = self.plan(clock_domain=domain, enable_rate_adjust=False)
            self.assertIs(plan['enable_rate_adjust'], True)
            self.assertEqual(plan['resampler'], {'type': 'AsyncSinc', 'profile': 'Balanced'})

    def test_sync_domains_do_not(self):
        for domain in engine.SYNC_DOMAINS:
            plan = self.plan(clock_domain=domain)
            self.assertIs(plan['enable_rate_adjust'], False)
            self.assertIsNone(plan['resampler'])

    def test_period_steps(self):
        for ppm, period in ((0, 10), (50, 10), (-50.1, 5), (200, 5), (201, 3), (5000, 3)):
            self.assertEqual(self.plan(drift_ppm=ppm)['adjust_period'], period, ppm)

    def test_target_level(self):
        self.assertEqual(self.plan()['target_level'], 2048)
        self.assertEqual(self.plan(clock_domain='same_hardware_clock')['target_level'], 1536)

    def test_target_level_is_whole_and_in_range(self):
        for power in range(6, 15):
            for domain in engine.CLOCK_DOMAINS:
                target = self.plan(chunksize=2 ** power, target_level=0, clock_domain=domain)['target_level']
                self.assertIs(type(target), int)
                self.assertTrue(1.5 * 2 ** power <= target <= 2 * 2 ** power)

    def test_changes_name_what_differs(self):
        self.assertEqual(analyze(adjust_period=5)['changes'], [])
        self.assertEqual(engine.analyze_preset(LOOPBACK)['changes'], ['enable_rate_adjust', 'target_level', 'resampler'])


class UsbTest(unittest.TestCase):
    def test_bandwidth(self):                             # 4 * 24 * 48000 and 16 * 24 * 96000
        self.assertAlmostEqual(engine.bandwidth_mbps(2, 2, 24, 48000), 4.608)
        self.assertAlmostEqual(engine.bandwidth_mbps(8, 8, 24, 96000), 36.864)

    def test_largest_bandwidth_is_contention(self):       # 64 * 32 * 192000
        report = analyze(capture_channels=32, playback_channels=32, bit_depth=32, samplerate_hz=192000)
        self.assertAlmostEqual(report['usb']['bandwidth_mbps'], 393.216)
        self.assertEqual(codes(report), ['USB_HUB_CONTENTION_RISK'])

    def test_storage_hub_is_contention(self):
        self.assertEqual(codes(analyze(usb_topology=engine.STORAGE_HUB)), ['USB_HUB_CONTENTION_RISK'])

    def test_light_load_is_no_contention(self):
        for topology in engine.TOPOLOGIES[:2]:
            self.assertEqual(codes(analyze(usb_topology=topology)), [])

    def test_power_budgets(self):
        root, powered, shared = engine.TOPOLOGIES
        self.assertEqual({(name, version): engine.power_budget_ma(name, version) for name in engine.TOPOLOGIES
                          for version in engine.USB_VERSIONS},
                         {(root, '2.0'): 500, (root, '3.0'): 900, (powered, '2.0'): 500, (powered, '3.0'): 500,
                          (shared, '2.0'): 100, (shared, '3.0'): 300})

    def test_brownout_above_the_budget_only(self):
        for draw, expected in ((500, False), (500.5, True)):
            self.assertEqual('USB_POWER_BROWNOUT_RISK' in codes(analyze(device_ma=draw)), expected)

    def test_usb3_port_gives_more(self):
        self.assertEqual(codes(analyze(device_ma=900, port_usb_version='3.0')), [])
        self.assertEqual(codes(analyze(device_ma=901, port_usb_version='3.0')), ['USB_POWER_BROWNOUT_RISK'])

    def test_storage_hub_budget_is_smaller(self):
        report = analyze(device_ma=301, usb_topology=engine.STORAGE_HUB)
        self.assertIn('USB_POWER_BROWNOUT_RISK', codes(report))
        self.assertEqual(report['usb']['margin_ma'], -1)


class RefusalTest(unittest.TestCase):
    def refuse(self, field, *values):
        for value in values:
            with self.subTest(field=field, value=repr(value)[:40]), self.assertRaises(engine.UsbClockSyncError) as got:
                analyze(**{field: value})
            self.assertTrue(got.exception.message.startswith(field), got.exception.message)

    def test_sample_rate(self):
        self.refuse('samplerate_hz', 0, 8000, 47999, 384000, 48000.0, '48000', True, None, [])

    def test_capture_channels(self):
        self.refuse('capture_channels', 0, -1, 33, 2.0, True)

    def test_playback_channels(self):
        self.refuse('playback_channels', 0, -1, 33, None)

    def test_bit_depth(self):
        self.refuse('bit_depth', 0, 8, 20, 64, 24.0)

    def test_chunksize_range(self):
        self.refuse('chunksize', 0, 32, 63, 32768, -1024)

    def test_chunksize_power_of_two(self):
        self.refuse('chunksize', 65, 1000, 16383)

    def test_adjust_period(self):
        self.refuse('adjust_period', 0, 0.0, -0.0, -5, 1e9)

    def test_target_level(self):
        self.refuse('target_level', -1, 4097, 10.5)

    def test_drift(self):
        self.refuse('drift_ppm', 5000.1, -5000.1, 9000)

    def test_device_power(self):
        self.refuse('device_ma', -1, 3000.1)

    def test_gain_boost(self):
        self.refuse('gain_db', 0.01, 6)

    def test_limiter(self):
        self.refuse('limiter_dbfs', 3, 0, -0.09, -12.1)

    def test_bounds_themselves_are_allowed(self):
        for changes in ({'drift_ppm': 5000}, {'drift_ppm': -5000}, {'device_ma': 0}, {'device_ma': 3000},
                        {'limiter_dbfs': -12}, {'limiter_dbfs': -0.1}, {'gain_db': 0}, {'target_level': 4096},
                        {'chunksize': 64, 'target_level': 0}, {'chunksize': 16384}, {'capture_channels': 32}):
            self.assertTrue(analyze(**changes)['ok'], changes)

    def test_numbers_must_be_finite_numbers(self):
        for field in ('drift_ppm', 'adjust_period', 'device_ma', 'gain_db', 'limiter_dbfs'):
            self.refuse(field, math.nan, math.inf, -math.inf, 10 ** 400, '1', None, True, [])

    def test_unknown_names(self):
        for field in ('clock_domain', 'usb_topology', 'port_usb_version', 'resampler'):
            self.refuse(field, 'unknown', 1, ['AsyncSinc'], {})

    def test_rate_adjust_must_be_boolean(self):
        self.refuse('enable_rate_adjust', 1, 'true', None)

    def test_missing_unknown_and_wrong_type(self):
        bad = [spec(extra=1), {**BASE, 5: 1}, {name: BASE[name] for name in BASE if name != 'drift_ppm'}, [], None]
        for value in bad:
            with self.assertRaises(engine.UsbClockSyncError):
                engine.analyze(value)

    def test_yaml_is_refused_too(self):
        for name in engine.UNSAFE_PRESETS:
            for function in (engine.emit_camilladsp_yaml, engine.build_camilladsp_config):
                with self.assertRaises(engine.UsbClockSyncError) as got:
                    function(engine.get_preset(name))
                self.assertEqual(got.exception.code, 'unsafe_value')

    def test_unknown_preset(self):
        for name in ('nope', None, []):
            with self.assertRaises(engine.UsbClockSyncError) as got:
                engine.get_preset(name)
            self.assertEqual(got.exception.code, 'unknown_preset')


class YamlTest(unittest.TestCase):
    def test_every_safe_preset_lints_clean(self):
        for name in engine.SAFE_PRESETS:
            lint = lint_dsp_config(parse_emitted_yaml(engine.emit_camilladsp_yaml(engine.get_preset(name))))
            self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []), name)

    def test_text_is_the_built_configuration(self):
        for name in engine.SAFE_PRESETS:
            given = engine.get_preset(name)
            self.assertEqual(parse_emitted_yaml(engine.emit_camilladsp_yaml(given)),
                             engine.build_camilladsp_config(given))

    def test_channel_counts_that_differ_lint_clean(self):
        for inputs, outputs in ((1, 2), (2, 1), (1, 32), (32, 1), (32, 32), (3, 7)):
            report = analyze(capture_channels=inputs, playback_channels=outputs, gain_db=0, limiter_dbfs=-0.1)
            self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_devices_carry_the_recommendation(self):
        config, plan = engine.build_camilladsp_config(spec(drift_ppm=300)), analyze(drift_ppm=300)['recommendation']
        for field in ('enable_rate_adjust', 'adjust_period', 'target_level', 'resampler'):
            self.assertEqual(config['devices'][field], plan[field])

    def test_no_resampler_on_one_clock(self):
        self.assertNotIn('resampler', engine.build_camilladsp_config(spec(clock_domain='same_hardware_clock'))['devices'])

    def test_every_output_ends_with_the_limiter(self):
        config = engine.build_camilladsp_config(spec(playback_channels=5))
        self.assertEqual(config['pipeline'][-1],
                         {'type': 'Filter', 'channels': [0, 1, 2, 3, 4], 'names': ['safety_cut', 'limiter']})

    def test_nothing_boosts(self):
        config = engine.build_camilladsp_config(spec(playback_channels=5, gain_db=-4))
        self.assertEqual(config['filters']['safety_cut']['parameters']['gain'], -4)
        self.assertTrue(all(source['gain'] == 0 for row in config['mixers']['route']['mapping']
                            for source in row['sources']))

    def test_sample_formats(self):
        for bits, name in ((16, 'S16_LE'), (24, 'S24_3_LE'), (32, 'S32_LE')):
            self.assertEqual(engine.build_camilladsp_config(spec(bit_depth=bits))['devices']['playback']['format'], name)

    def test_only_placeholder_devices(self):
        text = engine.emit_camilladsp_yaml(BASE)
        self.assertEqual(re.findall(r'hw:\w+', text), ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])

    def test_faults_are_noted_in_the_text(self):
        self.assertIn('# Not cured by this file: EXCESSIVE_DRIFT_HARDWARE_FAULT',
                      engine.analyze_preset(FAULTY)['camilladsp_yaml'])


class PresetTest(unittest.TestCase):
    def check(self, name, status, frames, seconds, uncorrected, flags):
        report = engine.analyze_preset(name)
        clock = report['clock']
        self.assertEqual(report['status'], status)
        self.assertAlmostEqual(clock['drift_frames_per_sec'], frames)
        self.assertEqual((clock['time_to_xrun_s'], clock['uncorrected_time_to_xrun_s']), (seconds, uncorrected))
        self.assertEqual(codes(report), flags)

    def test_umik(self):                                  # 2048 / 2.976
        self.check(UMIK, 'OK', 2.976, None, 688.172, [])

    def test_loopback(self):                              # 1024 / 1.9845
        self.check(LOOPBACK, 'RISK', 1.9845, 515.999, 515.999,
                   ['RATE_ADJUST_DISABLED_ASYNC_DOMAINS', 'CLOCK_DRIFT_XRUN_IMMINENT'])

    def test_hub(self):                                   # 4096 / 3.36
        self.check(HUB, 'RISK', 3.36, None, 1219.048, ['USB_HUB_CONTENTION_RISK', 'USB_POWER_BROWNOUT_RISK'])

    def test_same_interface(self):
        self.check(SAME, 'OK', 0, None, None, [])

    def test_faulty_crystal(self):                        # 2048 / 38.4
        self.check(FAULTY, 'FAULT', 38.4, None, 53.333, ['EXCESSIVE_DRIFT_HARDWARE_FAULT'])

    def test_results_repeat_and_presets_are_copies(self):
        engine.get_preset(UMIK)['drift_ppm'] = 1
        self.assertEqual(engine.analyze_preset(UMIK), engine.analyze_preset(UMIK))
        self.assertEqual(engine.get_preset(UMIK)['drift_ppm'], 62)

    def test_input_is_not_changed(self):
        given = spec()
        engine.analyze(given)
        self.assertEqual(given, BASE)


class CliTest(unittest.TestCase):
    def run_input(self, text, *args):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'input.json'
            path.write_text(text, encoding='utf-8')
            return cli('--input', str(path), *args)

    def test_safe_presets_exit_0(self):
        for name in engine.SAFE_PRESETS:
            result = cli('--preset', name)
            self.assertEqual((result.returncode, result.stderr), (0, ''), name)
            self.assertIn(name, result.stdout)

    def test_unsafe_presets_exit_2(self):
        for name in engine.UNSAFE_PRESETS:
            for option in ((), ('--json',), ('--emit-yaml',)):
                result = cli('--preset', name, *option)
                self.assertEqual(result.returncode, 2)
                self.assertTrue(result.stderr.startswith('error: '))
                self.assertNotIn('devices:', result.stdout)

    def test_unknown_preset_exits_2(self):
        self.assertEqual(cli('--preset', 'nope').returncode, 2)

    def test_json_structure(self):
        result = cli('--preset', HUB, '--json')
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(set(report), {
            'preset', 'schema_version', 'kind', 'ok', 'status', 'applied', 'live_sound_changed', 'inputs', 'clock',
            'recommendation', 'changes', 'usb', 'flags', 'lint', 'camilladsp_yaml', 'note'})
        self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))
        self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})
        self.assertEqual(report, engine.analyze_preset(HUB))

    def test_json_error(self):
        report = json.loads(cli('--preset', 'unsafe_drift_9000ppm', '--json').stdout)
        self.assertEqual((report['ok'], report['status'], report['error']['code']), (False, 'REFUSED', 'unsafe_value'))

    def test_emit_yaml_is_only_the_yaml(self):
        result = cli('--preset', UMIK, '--emit-yaml')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, engine.analyze_preset(UMIK)['camilladsp_yaml'])

    def test_list_presets(self):
        result = cli('--list-presets')
        self.assertEqual(result.returncode, 0)
        self.assertEqual([line.split()[0] for line in result.stdout.splitlines()], list(engine.PRESETS))

    def test_list_presets_json(self):
        rows = json.loads(cli('--list-presets', '--json').stdout)['presets']
        self.assertEqual([row['name'] for row in rows if row['refused']], list(engine.UNSAFE_PRESETS))

    def test_input_file(self):
        result = self.run_input(json.dumps(BASE), '--json')
        self.assertEqual(json.loads(result.stdout), engine.analyze(BASE))

    def test_unsafe_input_values_exit_2(self):
        for changes in ({'samplerate_hz': 22050}, {'capture_channels': 0}, {'playback_channels': 33}, {'bit_depth': 8},
                        {'chunksize': 1000}, {'adjust_period': 0}, {'target_level': -1}, {'drift_ppm': -5001},
                        {'device_ma': 3001}, {'gain_db': 1}, {'limiter_dbfs': -13}, {'drift_ppm': math.nan},
                        {'clock_domain': 'sundial'}, {'usb_topology': 'daisy_chain'}):
            with self.subTest(changes=changes):
                self.assertEqual(self.run_input(json.dumps(spec(**changes))).returncode, 2)

    def test_bad_files_exit_2(self):
        for text in ('', '{', '[]', 'null', ' ' * 70000):
            self.assertEqual(self.run_input(text).returncode, 2)
        self.assertEqual(cli('--input', 'does-not-exist.json').returncode, 2)

    def test_wrong_arguments_exit_2(self):
        for args in ((), ('--json',), ('--preset', UMIK, '--input', 'x'), ('--preset', UMIK, '--json', '--emit-yaml'),
                     ('--list-presets', '--emit-yaml')):
            self.assertEqual(cli(*args).returncode, 2, args)


class RepositoryTest(unittest.TestCase):
    def test_registered_as_the_last_synthetic_test(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', '') == 'TESTS')
        self.assertEqual(tests[-1], 'usb_clock_sync_engine.py')
        self.assertEqual(tests.count('usb_clock_sync_engine.py'), 1)
        start = tests.index('group_delay_advisor.py')
        self.assertEqual(tests[start:start + 3], (
            'group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_guide_examples_are_verbatim(self):
        blocks = re.findall(r'```console\n\$ python3 -m garage_audio\.usb_clock_sync_engine ([^\n]*)\n(.*?)```',
                            DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 4)
        for args, output in blocks:
            result = cli(*args.split())
            self.assertEqual(result.stdout + result.stderr, output, args)


if __name__ == '__main__':
    unittest.main()
