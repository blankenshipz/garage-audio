"""Network streaming buffer engine: model, flags, verdicts, refusals, YAML, CLI and guide. Synthetic, stdlib only."""
import ast
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import network_streaming_buffer_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402
from garage_audio.dynamic_range_compressor_engine import parse_yaml  # noqa: E402

MODULE = 'garage_audio.network_streaming_buffer_engine'
GUIDE = ROOT / 'docs' / 'network-streaming-buffer-engine.md'
WIRED = 'wired_ethernet_snapcast_4zone_solid'
WEAK = 'weak_detached_garage_wifi_flac_dropouts'
VLAN = 'cross_vlan_spotify_connect_mdns_missing'
TIGHT = 'congested_2_4ghz_airplay_buffer_tight'
SAFE = (WIRED, WEAK, VLAN, TIGHT)
UNSAFE = ('unsafe_packet_loss_150pct', 'unsafe_zero_buffer_ms')
BASE = {'link_type': 'wifi_5ghz', 'rssi_dbm': -55.0, 'packet_loss_pct': 0.0, 'jitter_ms': 2.0, 'rtt_ms': 2.0,
        'protocol': 'spotify_connect', 'bitrate_kbps': 320.0, 'zones': 1, 'receiver_buffer_ms': 1000.0}


def run(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def judge(**changes):
    return engine.diagnose({**BASE, **changes})


def message(report, action):
    return next(item['message'] for item in report['remediation'] if item['action'] == action)


def actions(report):
    return [item['action'] for item in report['remediation']]


class Bandwidth(unittest.TestCase):
    def test_total_is_bitrate_times_zones(self):
        self.assertEqual(engine.total_bandwidth_mbps(1536, 4), 6.144)

    def test_total_in_the_report(self):
        self.assertEqual(judge(bitrate_kbps=1411.2, zones=16)['total_mbps'], 22.5792)

    def test_total_of_one_zone(self):
        self.assertEqual(judge()['total_mbps'], 0.32)

    def test_ethernet_throughput(self):
        self.assertEqual(engine.effective_throughput_mbps('ethernet_1g'), 940)

    def test_powerline_throughput(self):
        self.assertEqual(engine.effective_throughput_mbps('powerline_bridge'), 80)

    def test_wifi_throughput_scales_with_rssi(self):
        self.assertEqual([engine.effective_throughput_mbps('wifi_5ghz', rssi) for rssi in (-40, -50, -70, -90, -100)],
                         [400, 400, 200, 0, 0])

    def test_2_4_ghz_throughput(self):
        self.assertEqual(engine.effective_throughput_mbps('wifi_2_4ghz', -70), 30)

    def test_mesh_is_half_of_5_ghz(self):
        for rssi in (-50, -63, -80):
            self.assertAlmostEqual(engine.effective_throughput_mbps('mesh_backhaul_2hop', rssi) * 2,
                                   engine.effective_throughput_mbps('wifi_5ghz', rssi))

    def test_rssi_does_not_slow_a_wire(self):
        self.assertEqual(judge(link_type='ethernet_1g', rssi_dbm=-90)['effective_throughput_mbps'], 940)

    def test_headroom(self):
        report = judge(rssi_dbm=-70, bitrate_kbps=1000, zones=10)
        self.assertEqual((report['headroom_mbps'], report['headroom_ratio']), (190, 0.95))

    def test_headroom_ratio_is_null_without_throughput(self):
        report = judge(rssi_dbm=-95)
        self.assertIsNone(report['headroom_ratio'])
        self.assertEqual(report['headroom_mbps'], -0.32)


class Buffer(unittest.TestCase):
    def test_formula(self):
        self.assertEqual(engine.recommended_buffer_ms(35, 18, 2.4), 4 * 35 + 3 * 18 + 480)

    def test_floor(self):
        self.assertEqual(engine.recommended_buffer_ms(0, 0, 0), 200)

    def test_floor_is_left_right_above_200(self):
        self.assertEqual(engine.recommended_buffer_ms(50, 0, 0), 200)
        self.assertEqual(engine.recommended_buffer_ms(50.5, 0, 0), 202)

    def test_loss_penalty_is_proportional(self):
        self.assertEqual([engine.loss_penalty_ms(loss) for loss in (0, 0.5, 1, 10)], [0, 100, 200, 2000])

    def test_loss_penalty_is_capped(self):
        self.assertEqual(engine.loss_penalty_ms(100), 2000)

    def test_margin(self):
        self.assertEqual(judge(receiver_buffer_ms=750)['buffer_margin_ms'], 550)
        self.assertEqual(judge(receiver_buffer_ms=150)['buffer_margin_ms'], -50)

    def test_target_is_rounded_up_to_the_step(self):
        self.assertEqual([engine.buffer_target_ms(value) for value in (200, 200.1, 249, 250, 674)],
                         [200, 250, 250, 250, 700])

    def test_every_safe_preset_follows_the_formulas(self):
        for name in SAFE:
            with self.subTest(name):
                report = engine.diagnose_preset(name)
                setup = report['inputs']
                wanted = max(200, 4 * setup['jitter_ms'] + 3 * setup['rtt_ms'] + 200 * setup['packet_loss_pct'])
                self.assertAlmostEqual(report['recommended_buffer_ms'], wanted)
                self.assertAlmostEqual(report['buffer_margin_ms'], setup['receiver_buffer_ms'] - wanted)
                self.assertAlmostEqual(report['total_mbps'], setup['bitrate_kbps'] * setup['zones'] / 1000)


class Flags(unittest.TestCase):
    def flagged(self, flag, **changes):
        return flag in judge(**changes)['flags']

    def test_rssi_boundary(self):
        self.assertFalse(self.flagged(engine.RSSI_FLAG, rssi_dbm=-75))
        self.assertTrue(self.flagged(engine.RSSI_FLAG, rssi_dbm=-75.1))

    def test_rssi_flag_on_every_wireless_link(self):
        for link in ('wifi_5ghz', 'wifi_2_4ghz', 'mesh_backhaul_2hop'):
            with self.subTest(link):
                self.assertTrue(self.flagged(engine.RSSI_FLAG, link_type=link, rssi_dbm=-78))

    def test_no_rssi_flag_on_a_wire(self):
        for link in ('ethernet_1g', 'powerline_bridge'):
            with self.subTest(link):
                self.assertEqual(judge(link_type=link, rssi_dbm=-90)['flags'], [])

    def test_loss_boundary(self):
        self.assertFalse(self.flagged(engine.LOSS_FLAG, packet_loss_pct=0.49))
        self.assertTrue(self.flagged(engine.LOSS_FLAG, packet_loss_pct=0.5))

    def test_loss_flag_on_ethernet(self):
        self.assertTrue(self.flagged(engine.LOSS_FLAG, link_type='ethernet_1g', packet_loss_pct=0.5))

    def test_buffer_boundary(self):
        self.assertFalse(self.flagged(engine.BUFFER_FLAG, receiver_buffer_ms=200))
        self.assertTrue(self.flagged(engine.BUFFER_FLAG, receiver_buffer_ms=199.9))

    def test_hires_bitrate_boundary(self):
        self.assertFalse(self.flagged(engine.HIRES_FLAG, rssi_dbm=-72, bitrate_kbps=1410.9))
        self.assertTrue(self.flagged(engine.HIRES_FLAG, rssi_dbm=-72, bitrate_kbps=1411))

    def test_hires_rssi_boundary(self):
        self.assertFalse(self.flagged(engine.HIRES_FLAG, rssi_dbm=-70, bitrate_kbps=1411))
        self.assertTrue(self.flagged(engine.HIRES_FLAG, rssi_dbm=-70.1, bitrate_kbps=1411))

    def test_hires_by_loss_on_a_strong_signal(self):
        self.assertTrue(self.flagged(engine.HIRES_FLAG, bitrate_kbps=1411, packet_loss_pct=0.5))
        self.assertFalse(self.flagged(engine.HIRES_FLAG, bitrate_kbps=1411, packet_loss_pct=0.4))

    def test_no_hires_flag_on_ethernet(self):
        self.assertFalse(self.flagged(engine.HIRES_FLAG, link_type='ethernet_1g', bitrate_kbps=9216, packet_loss_pct=1))

    def test_mdns_truth_table(self):
        for cross, reflector in ((False, False), (False, True), (True, False), (True, True)):
            with self.subTest(cross=cross, reflector=reflector):
                self.assertEqual(self.flagged(engine.MDNS_FLAG, cross_vlan=cross, mdns_reflector_enabled=reflector),
                                 cross and not reflector)


class Verdicts(unittest.TestCase):
    def verdict(self, **changes):
        return judge(**changes)['verdict']

    def test_solid_on_every_link(self):
        for link in engine.LINKS:
            with self.subTest(link):
                report = judge(link_type=link)
                self.assertEqual((report['verdict'], report['verdict_reasons']), (engine.ROCK_SOLID, []))

    def test_wifi_and_mesh_degrade_with_rssi(self):
        for link in ('wifi_5ghz', 'wifi_2_4ghz', 'mesh_backhaul_2hop'):
            with self.subTest(link):
                self.assertEqual([self.verdict(link_type=link, rssi_dbm=rssi) for rssi in (-75, -80, -80.1)],
                                 [engine.ROCK_SOLID, engine.MARGINAL, engine.CRITICAL])

    def test_ethernet_degrades_with_loss(self):
        self.assertEqual([self.verdict(link_type='ethernet_1g', packet_loss_pct=loss) for loss in (0.49, 0.5, 1.99, 2)],
                         [engine.ROCK_SOLID, engine.MARGINAL, engine.MARGINAL, engine.CRITICAL])

    def test_small_buffer_alone_is_marginal(self):
        self.assertEqual(self.verdict(receiver_buffer_ms=100), engine.MARGINAL)

    def test_small_buffer_with_bad_link_is_critical(self):
        for changes in ({'rssi_dbm': -76}, {'packet_loss_pct': 0.5}):
            with self.subTest(changes):
                report = judge(receiver_buffer_ms=100, **changes)
                self.assertEqual(report['verdict'], engine.CRITICAL)
                self.assertIn('SMALL_BUFFER_ON_BAD_LINK', report['verdict_reasons'])

    def test_exhausted_headroom_is_critical(self):
        report = judge(link_type='powerline_bridge', bitrate_kbps=5000, zones=16)
        self.assertEqual((report['headroom_mbps'], report['verdict']), (0, engine.CRITICAL))
        self.assertIn('HEADROOM_EXHAUSTED', report['verdict_reasons'])

    def test_low_headroom_is_marginal_without_a_flag(self):
        self.assertEqual(self.verdict(link_type='powerline_bridge', bitrate_kbps=2500, zones=16), engine.ROCK_SOLID)
        report = judge(link_type='powerline_bridge', bitrate_kbps=2600, zones=16)
        self.assertEqual((report['verdict'], report['verdict_reasons'], report['flags']),
                         (engine.MARGINAL, ['LOW_HEADROOM'], []))
        self.assertIn('step_down_bitrate', actions(report))

    def test_missing_reflector_is_marginal(self):
        self.assertEqual(self.verdict(cross_vlan=True), engine.MARGINAL)


class Remediation(unittest.TestCase):
    def test_nothing_to_do_when_solid(self):
        self.assertEqual(judge()['remediation'], [])

    def test_exact_buffer_increase(self):
        text = message(engine.diagnose_preset(WEAK), 'increase_receiver_buffer')
        self.assertIn('from 500 ms to 700 ms or more (+200 ms', text)

    def test_following_the_buffer_advice_clears_the_flag(self):
        for name in (WEAK, TIGHT):
            with self.subTest(name):
                target = engine.diagnose_preset(name)['buffer_target_ms']
                self.assertNotIn(engine.BUFFER_FLAG,
                                 engine.diagnose_preset(name, {'receiver_buffer_ms': target})['flags'])

    def test_bitrate_step_down(self):
        text = message(engine.diagnose_preset(WEAK), 'step_down_bitrate')
        self.assertIn('320 kbps', text)
        self.assertIn('from 2.8 to 0.32 Mbps', text)

    def test_no_step_down_from_320(self):
        self.assertNotIn('step_down_bitrate', actions(judge(rssi_dbm=-78)))

    def test_wifi_advice(self):
        text = message(engine.diagnose_preset(WEAK), 'upgrade_link')
        self.assertIn('Ethernet', text)
        self.assertIn('access point', text)

    def test_2_4_ghz_advice_names_5_ghz(self):
        self.assertIn('5 GHz', message(engine.diagnose_preset(TIGHT), 'upgrade_link'))

    def test_wire_advice(self):
        self.assertIn('cable', message(judge(link_type='ethernet_1g', packet_loss_pct=1), 'check_wired_link'))
        self.assertIn('powerline', message(judge(link_type='powerline_bridge', packet_loss_pct=1), 'check_wired_link'))

    def test_mdns_advice(self):
        text = message(engine.diagnose_preset(VLAN), 'enable_mdns_reflector')
        self.assertIn('mDNS reflector', text)
        self.assertIn('5353', text)

    def test_dlna_needs_ssdp(self):
        text = message(judge(protocol='dlna_flac', cross_vlan=True), 'enable_mdns_reflector')
        self.assertIn('SSDP', text)
        self.assertIn('1900', text)

    def test_camilladsp_advice(self):
        text = message(engine.diagnose_preset(WEAK), 'smooth_camilladsp')
        self.assertIn('chunksize: 4096 and queuelimit: 8', text)

    def test_named_flags_are_raised_ones_and_every_flag_has_advice(self):
        for name in SAFE:
            with self.subTest(name):
                report = engine.diagnose_preset(name)
                named = {flag for item in report['remediation'] for flag in item['flags']}
                self.assertEqual(named, set(report['flags']))

    def test_smoothing_tiers(self):
        for loss, jitter, wanted in ((0, 9.9, 'calm'), (0, 10, 'elevated'), (0.5, 0, 'elevated'), (0, 50, 'severe'),
                                     (2, 0, 'severe')):
            with self.subTest(loss=loss, jitter=jitter):
                self.assertEqual(engine.smoothing(loss, jitter), (wanted, *engine.SMOOTHING[wanted]))

    def test_chunksizes_are_powers_of_two(self):
        for chunksize, queuelimit in engine.SMOOTHING.values():
            self.assertEqual(chunksize & (chunksize - 1), 0)
            self.assertGreaterEqual(queuelimit, 1)


class Refusals(unittest.TestCase):
    def refused(self, code, **changes):
        with self.subTest(changes), self.assertRaises(engine.NetworkStreamingBufferError) as caught:
            judge(**changes)
        self.assertEqual(caught.exception.code, code)

    def test_unknown_link(self):
        self.refused('unknown_link_type', link_type='carrier_pigeon')
        self.refused('unknown_link_type', link_type=['wifi_5ghz'])

    def test_unknown_protocol(self):
        self.refused('unknown_protocol', protocol='roon')

    def test_rssi_range(self):
        self.refused('rssi_out_of_range', rssi_dbm=0.1)
        self.refused('rssi_out_of_range', rssi_dbm=-120.1)
        self.refused('rssi_out_of_range', link_type='ethernet_1g', rssi_dbm=5)
        self.assertTrue(judge(rssi_dbm=0)['ok'] and judge(rssi_dbm=-120)['ok'])

    def test_missing_rssi(self):
        for link in engine.WIRELESS:
            self.refused('missing_rssi', link_type=link, rssi_dbm=None)

    def test_rssi_is_optional_on_a_wire(self):
        for link in ('ethernet_1g', 'powerline_bridge'):
            self.assertIsNone(judge(link_type=link, rssi_dbm=None)['inputs']['rssi_dbm'])

    def test_loss_range(self):
        self.refused('packet_loss_out_of_range', packet_loss_pct=-0.1)
        self.refused('packet_loss_out_of_range', packet_loss_pct=100.1)
        self.assertEqual(judge(packet_loss_pct=100)['verdict'], engine.CRITICAL)

    def test_negative_jitter_and_round_trip(self):
        self.refused('jitter_out_of_range', jitter_ms=-0.1)
        self.refused('rtt_out_of_range', rtt_ms=-0.1)

    def test_bitrate(self):
        self.refused('bitrate_out_of_range', bitrate_kbps=0)
        self.refused('bitrate_out_of_range', bitrate_kbps=-320)

    def test_zones(self):
        for zones in (0, -1, 17, 2.5, True, '4', math.nan, math.inf):
            self.refused('zones_out_of_range', zones=zones)
        self.assertEqual([judge(zones=zones)['inputs']['zones'] for zones in (1, 16)], [1, 16])

    def test_receiver_buffer(self):
        self.refused('receiver_buffer_out_of_range', receiver_buffer_ms=0)
        self.refused('receiver_buffer_out_of_range', receiver_buffer_ms=-1)

    def test_positive_gain(self):
        self.refused('unsafe_gain', dsp_gain_db=0.1)
        self.assertEqual(judge(dsp_gain_db=0)['inputs']['dsp_gain_db'], 0)

    def test_limiter_range(self):
        self.refused('unsafe_limiter', limiter_dbfs=0)
        self.refused('unsafe_limiter', limiter_dbfs=-0.09)
        self.refused('unsafe_limiter', limiter_dbfs=-12.1)

    def test_not_finite_or_not_a_number(self):
        for field in engine.NUMBERS:
            for value in (math.nan, math.inf, -math.inf, 'x', True, [1], 10 ** 400):
                self.refused('invalid_number', **{field: value})

    def test_booleans(self):
        self.refused('invalid_boolean', cross_vlan=1)
        self.refused('invalid_boolean', mdns_reflector_enabled='yes')

    def test_unknown_field(self):
        self.refused('unknown_field', ssid='garage')

    def test_missing_field(self):
        self.refused('missing_field', jitter_ms=None)

    def test_inputs_must_be_an_object(self):
        for value in (None, [], 'x'):
            with self.assertRaises(engine.NetworkStreamingBufferError):
                engine.diagnose(value)

    def test_unknown_preset(self):
        with self.assertRaises(engine.NetworkStreamingBufferError) as caught:
            engine.diagnose_preset('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')

    def test_huge_values_are_refused(self):
        self.refused('jitter_out_of_range', jitter_ms=1e308)
        self.refused('bitrate_out_of_range', bitrate_kbps=1e308)


class Presets(unittest.TestCase):
    def test_wired_is_solid_without_flags(self):
        report = engine.diagnose_preset(WIRED)
        self.assertEqual((report['verdict'], report['flags']), (engine.ROCK_SOLID, []))

    def test_weak_wifi_drops_out(self):
        report = engine.diagnose_preset(WEAK)
        self.assertEqual(report['verdict'], engine.CRITICAL)
        self.assertLessEqual({engine.RSSI_FLAG, engine.HIRES_FLAG}, set(report['flags']))

    def test_cross_vlan_has_only_the_discovery_flag(self):
        self.assertEqual(engine.diagnose_preset(VLAN)['flags'], [engine.MDNS_FLAG])

    def test_cross_vlan_is_solid_with_a_reflector(self):
        report = engine.diagnose_preset(VLAN, {'mdns_reflector_enabled': True})
        self.assertEqual(report['verdict'], engine.ROCK_SOLID)

    def test_tight_buffer_is_marginal(self):
        report = engine.diagnose_preset(TIGHT)
        self.assertEqual((report['verdict'], report['flags']), (engine.MARGINAL, [engine.BUFFER_FLAG]))

    def test_same_input_same_report_and_no_change_of_presets(self):
        before = json.dumps(engine.PRESETS)
        self.assertEqual(engine.diagnose_preset(WEAK), engine.diagnose_preset(WEAK))
        self.assertEqual(json.dumps(engine.PRESETS), before)


class Yaml(unittest.TestCase):
    def test_linter_has_nothing_to_say_to_any_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                report = lint_dsp_config(parse_yaml(engine.emit_camilladsp_yaml(engine.preset_inputs(name))))
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_gain_limiter_and_buffers_of_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                report = engine.diagnose_preset(name)
                config = parse_yaml(engine.emit_camilladsp_yaml(report['inputs']))
                self.assertLessEqual(config['filters']['stream_trim']['parameters']['gain'], 0)
                limit = config['filters']['safety_limiter']['parameters']['clip_limit']
                self.assertTrue(-12 <= limit <= -0.1)
                self.assertEqual((config['devices']['chunksize'], config['devices']['queuelimit']),
                                 (report['recommended_chunksize'], report['recommended_queuelimit']))

    def test_limiter_is_last_on_both_channels(self):
        step = engine.build_camilladsp_config(BASE)['pipeline'][-1]
        self.assertEqual((step['channels'], step['names'][-1]), ([0, 1], 'safety_limiter'))

    def test_extreme_allowed_values(self):
        for gain in (0, -0.0, -1e-9, -60):
            for limit in (-0.1, -12):
                with self.subTest(gain=gain, limit=limit):
                    text = engine.emit_camilladsp_yaml({**BASE, 'dsp_gain_db': gain, 'limiter_dbfs': limit})
                    self.assertIn(f'clip_limit: {float(limit)}', text)
                    self.assertNotIn('gain: -0.0\n', text)

    def test_unsafe_values_give_no_yaml(self):
        for changes in ({'dsp_gain_db': 3}, {'limiter_dbfs': 0}):
            with self.assertRaises(engine.NetworkStreamingBufferError):
                engine.emit_camilladsp_yaml({**BASE, **changes})


class CommandLine(unittest.TestCase):
    def refused(self, code, *args):
        with self.subTest(args):
            result = run(*args, '--json')
            self.assertEqual((result.returncode, result.stderr), (2, ''))
            report = json.loads(result.stdout)
            self.assertEqual((report['refused'], report['ok'], report['error']['code']), (True, False, code))

    def test_json_keys(self):
        result = run('--preset', WEAK, '--json')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        report = json.loads(result.stdout)
        self.assertLessEqual({
            'preset', 'inputs', 'total_mbps', 'effective_throughput_mbps', 'headroom_mbps', 'recommended_buffer_ms',
            'buffer_margin_ms', 'verdict', 'flags', 'remediation', 'recommended_chunksize', 'recommended_queuelimit',
            'read_only'}, set(report))
        self.assertIs(report['read_only'], True)
        self.assertEqual(report, engine.diagnose_preset(WEAK))

    def test_every_safe_preset_exits_0(self):
        for name in SAFE:
            with self.subTest(name):
                result = run('--preset', name)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(engine.diagnose_preset(name)['verdict'], result.stdout)

    def test_default_preset(self):
        self.assertEqual(json.loads(run('--json').stdout)['preset'], WIRED)

    def test_list_presets(self):
        result = run('--list-presets')
        self.assertEqual(result.returncode, 0)
        self.assertEqual([line.split()[1] for line in result.stdout.splitlines()], list(SAFE + UNSAFE))

    def test_list_presets_as_json(self):
        found = json.loads(run('--list-presets', '--json').stdout)['presets']
        self.assertEqual([item['name'] for item in found if item['verdict'] == 'REFUSED'], list(UNSAFE))

    def test_unsafe_presets(self):
        self.refused('packet_loss_out_of_range', '--preset', UNSAFE[0])
        self.refused('receiver_buffer_out_of_range', '--preset', UNSAFE[1])

    def test_unsafe_preset_gives_no_yaml(self):
        for name in UNSAFE:
            result = run('--preset', name, '--emit-yaml')
            self.assertEqual((result.returncode, result.stdout), (2, ''))
            self.assertIn('error: ', result.stderr)

    def test_emitted_yaml_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name):
                result = run('--preset', name, '--emit-yaml')
                self.assertEqual(result.returncode, 0, result.stderr)
                report = lint_dsp_config(parse_yaml(result.stdout))
                self.assertEqual((report['violations'], report['warnings']), ([], []))

    def test_yaml_in_json(self):
        report = json.loads(run('--json', '--emit-yaml').stdout)
        self.assertEqual(parse_yaml(report['camilladsp_yaml'])['devices']['chunksize'], 1024)

    def test_overrides(self):
        report = json.loads(run('--link-type', 'mesh_backhaul_2hop', '--rssi-dbm', '-70', '--zones', '2', '--cross-vlan',
                                '--json').stdout)
        self.assertEqual((report['effective_throughput_mbps'], report['total_mbps']), (100, 3.072))
        self.assertEqual(report['flags'], [engine.MDNS_FLAG])

    def test_override_turns_a_preset_value_off(self):
        self.assertEqual(json.loads(run('--preset', VLAN, '--no-cross-vlan', '--json').stdout)['flags'], [])

    def test_unsafe_overrides(self):
        for code, option, value in (
                ('unknown_link_type', '--link-type', 'token_ring'), ('unknown_protocol', '--protocol', 'x'),
                ('rssi_out_of_range', '--rssi-dbm', '1'), ('packet_loss_out_of_range', '--packet-loss-pct', '-1'),
                ('jitter_out_of_range', '--jitter-ms', '-1'), ('rtt_out_of_range', '--rtt-ms', '-1'),
                ('bitrate_out_of_range', '--bitrate-kbps', '0'), ('zones_out_of_range', '--zones', '17'),
                ('zones_out_of_range', '--zones', '1.5'), ('receiver_buffer_out_of_range', '--receiver-buffer-ms', '0'),
                ('unsafe_gain', '--dsp-gain-db', '0.5'), ('unsafe_limiter', '--limiter-dbfs', '0'),
                ('missing_rssi', '--link-type', 'wifi_5ghz'), ('invalid_number', '--jitter-ms', 'nan'),
                ('invalid_number', '--rtt-ms', 'inf'), ('unknown_preset', '--preset', 'nope')):
            self.refused(code, option, value)

    def test_wrong_arguments(self):
        self.refused('invalid_arguments', '--bogus')
        self.refused('invalid_arguments', '--zones', 'four')
        self.refused('invalid_arguments', '--pre', WIRED)

    def test_refusal_as_text_is_one_line(self):
        result = run('--preset', 'bad\n\x1b[31m')
        self.assertEqual((result.returncode, result.stdout, len(result.stderr.splitlines())), (2, '', 1))
        self.assertNotIn('\x1b', result.stderr)


class Repository(unittest.TestCase):
    def test_runner_lists_this_file_once_and_last(self):
        text = (ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8')
        tests = next(ast.literal_eval(node.value) for node in ast.parse(text).body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        name = 'network_streaming_buffer_engine.py'
        self.assertEqual(tests.count(name), 1)
        self.assertGreater(tests.index(name), tests.index('port_velocity_advisor.py'))

    def test_engine_imports_nothing_that_could_act(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        found = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertEqual(found, {'argparse', 'json', 'math', 'sys'})
        self.assertNotIn('open', {node.func.id for node in ast.walk(tree)
                                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)})

    def test_relative_links_of_the_guide(self):
        links = re.findall(r'\]\(([^)#\s]+)[^)]*\)', GUIDE.read_text(encoding='utf-8'))
        relative = [link for link in links if '://' not in link]
        self.assertTrue(relative)
        for link in relative:
            self.assertTrue((GUIDE.parent / link).exists(), link)

    def test_examples_of_the_guide_are_real_output(self):
        blocks = re.findall(r'```console\n\$ python3 -m (\S+) ?(.*)\n([^`]*)```', GUIDE.read_text(encoding='utf-8'))
        self.assertGreaterEqual(len(blocks), 4)
        for module, arguments, wanted in blocks:
            with self.subTest(arguments):
                result = run(*shlex.split(arguments))
                self.assertEqual((module, result.stdout + result.stderr), (MODULE, wanted))

    def test_guide_names_every_flag_verdict_preset_and_code(self):
        text = GUIDE.read_text(encoding='utf-8')
        codes = [row[3] for row in engine.NUMBERS.values()]
        for name in (engine.RSSI_FLAG, engine.LOSS_FLAG, engine.BUFFER_FLAG, engine.HIRES_FLAG, engine.MDNS_FLAG,
                     engine.ROCK_SOLID, engine.MARGINAL, engine.CRITICAL, *engine.PRESETS, *engine.LINKS, *codes):
            self.assertIn(name, text)


if __name__ == '__main__':
    unittest.main()
