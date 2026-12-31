#!/usr/bin/env python3
"""Tests of audit_network_audio.py. Standard library only.

  python3 -m unittest examples/network-audio/test_network_audio.py -v

What the script prints is compared with what the advisor returns for the same inputs.
"""
import ast
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'network-audio' / 'audit_network_audio.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import network_audio_advisor as advisor  # noqa: E402

spec = importlib.util.spec_from_file_location('audit_network_audio', SCRIPT)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)
WIDTH = audit.WIDTH

WIRED, MESH, HIRES = 'wired-gigabit-garage-hub', 'wifi-mesh-hop-jitter', 'hires-six-zones-wifi'
WEAK, VLAN, VLAN_GOOD = 'weak-detached-garage-24ghz', 'cross-vlan-no-mdns-reflector', 'cross-vlan-good-link-no-mdns'
DANTE = 'dante-aoip-over-wifi'
EXPECTED = {WIRED: ('PASS', 0), MESH: ('WARN', 0), HIRES: ('WARN', 0), WEAK: ('FAIL', 1), VLAN: ('FAIL', 1),
            VLAN_GOOD: ('PASS', 0), DANTE: ('FAIL', 1)}
FUNCTIONS = {'stream_bandwidth': advisor.plan_stream_bandwidth, 'wifi_link': advisor.evaluate_wifi_link,
             'jitter_buffer': advisor.evaluate_jitter_buffer}


def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = audit.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*args, **options):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
                          **{'cwd': ROOT, **options})


def data(preset, *args):
    code, out, err = call('--preset', preset, '--json', *args)
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    return json.loads(out)


def text(preset, *args):
    """The text output with every run of white space as one space, so that the wrapping does not matter."""
    code, out, err = call('--preset', preset, *args)
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    return ' '.join(out.split())


class Case(unittest.TestCase):
    def check_preset(self, preset, status_from):
        status, code = EXPECTED[preset]
        result = data(preset)
        self.assertEqual((result['overall_status'], result['exit_code']), (status, code))
        self.assertEqual(result['status_from'], status_from)
        self.assertEqual(call('--preset', preset)[0], code)
        self.assertIn(f'OVERALL STATUS: {status} ', text(preset))

    def check_override(self, preset, args, section, field, value):
        """The option reaches the advisor, and the result is that of a direct call."""
        result = data(preset, *args)
        self.assertEqual(result['inputs'][section][field], value)
        self.assertEqual(result['results'][section]['inputs'][field], value)
        self.assertEqual(result['overrides'], {field: value})
        self.assertEqual(result['results'][section], FUNCTIONS[section](result['inputs'][section]))
        self.assertIn(f"{args[0].replace('--no-', '--')} = ", text(preset, *args))
        return result

    def refused(self, *args, says=''):
        for extra in ((), ('--json',)):
            code, out, err = call(*args, *extra)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
            self.assertIn(says, err)


class PresetTest(Case):
    def test_the_presets_are_the_expected_ones(self):
        self.assertEqual(set(audit.PRESETS), set(EXPECTED))

    def test_wired_passes(self):
        self.check_preset(WIRED, [])

    def test_mesh_warns(self):
        self.check_preset(MESH, ['jitter_buffer.packet_loss', 'jitter_buffer.buffer_size'])

    def test_hires_warns(self):
        self.check_preset(HIRES, ['stream_bandwidth.utilization'])

    def test_weak_garage_fails(self):
        self.check_preset(WEAK, ['wifi_link.rssi', 'wifi_link.snr', 'jitter_buffer.packet_loss'])

    def test_cross_vlan_fails_by_the_loss(self):
        self.check_preset(VLAN, ['jitter_buffer.packet_loss'])

    def test_cross_vlan_on_a_good_link_passes(self):
        self.check_preset(VLAN_GOOD, [])

    def test_dante_over_wifi_fails_by_the_buffer(self):
        self.check_preset(DANTE, ['jitter_buffer.buffer_size'])

    def test_dante_fails_by_the_network_need_and_not_only_by_the_floor(self):
        report = data(DANTE)['results']['jitter_buffer']
        self.assertGreater(report['network_need_ms'], report['inputs']['configured_buffer_ms'])

    def test_all_statuses_are_covered(self):
        self.assertEqual({status for status, _ in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_protocols_are_covered(self):
        self.assertEqual({preset['protocol'] for preset in audit.PRESETS.values()},
                         {'AirPlay 2', 'Spotify Connect', 'Snapcast', 'Dante/AoIP'})

    def test_protocol_and_description_are_shown(self):
        for name, preset in audit.PRESETS.items():
            shown = text(name)
            self.assertIn(f"Protocol: {preset['protocol']}", shown)
            self.assertIn(preset['description'], shown)

    def test_default_preset(self):
        self.assertEqual(call(), call('--preset', WIRED))

    def test_presets_are_not_changed_by_a_run(self):
        before = copy.deepcopy(audit.PRESETS)
        data(MESH, '--rtt-ms', '1', '--obstacles', 'none', '--link-type', 'wifi_6')
        self.assertEqual(audit.PRESETS, before)


class HonestyTest(Case):
    def test_missing_reflector_is_stated_as_not_checked(self):
        for preset in (VLAN, VLAN_GOOD):
            notes = data(preset)['notes']['not_checked']
            self.assertIn('NOT CHECKED', notes['label'])
            self.assertTrue(any(item.startswith('mDNS reflector: none') for item in notes['conditions']))
            self.assertRegex(text(preset), r'NOT CHECKED by the advisor [^:]*: - mDNS reflector: none')

    def test_dante_conditions_are_stated(self):
        shown = text(DANTE)
        self.assertIn('Dante over Wi-Fi: not supported by vendor guidance', shown)
        self.assertIn('PTP clock sync, IGMP snooping and DSCP priority: not known', shown)

    def test_dante_floor_is_explained_with_the_figures_of_the_advisor(self):
        self.assertIn(f'floor of {advisor.SINGLE_FLOOR_MS:g} ms ({advisor.SYNC_FLOOR_MS:g} ms in sync)', text(DANTE))

    def test_dante_on_a_wire_drops_the_wifi_condition(self):
        self.assertNotIn('Dante over Wi-Fi', text(DANTE, '--link-type', 'ethernet_1000'))

    def test_every_preset_has_a_labeled_note(self):
        for preset in EXPECTED:
            self.assertTrue(data(preset)['notes']['not_checked']['conditions'])
            self.assertIn(audit.NOT_CHECKED_LABEL, text(preset))

    def test_stated_conditions_never_change_the_status(self):
        with mock.patch.dict(audit.PRESETS[VLAN_GOOD], stated=['everything: broken']):
            self.assertEqual(data(VLAN_GOOD)['overall_status'], 'PASS')

    def test_missing_reflector_passes_with_good_figures(self):
        self.assertEqual(data(VLAN, '--packet-loss-pct', '0', '--zone-count', '1')['overall_status'], 'PASS')

    def test_headline_points_to_what_was_not_checked(self):
        for preset in EXPECTED:
            self.assertIn('(figures of the advisor only, see NOT CHECKED)', text(preset))

    def test_limits_of_the_advisor_are_listed(self):
        shown = text(WIRED)
        for word in ('multicast', 'mDNS', 'VLANs', 'IGMP snooping', 'QoS/DSCP', 'mesh hops', 'clock drift'):
            self.assertIn(word, audit.ADVISOR_LIMITS[0])
        for limit in (*audit.ADVISOR_LIMITS, advisor.SAFETY_NOTE):
            self.assertIn(limit, shown)

    def test_values_are_called_illustrative(self):
        for preset in EXPECTED:
            self.assertIn('ILLUSTRATIVE', text(preset))

    def test_no_check_is_named_after_something_unmodelled(self):
        for preset in EXPECTED:
            for report in data(preset)['results'].values():
                for check in report['checks'] if report else ():
                    self.assertNotRegex(json.dumps(check).lower(), 'mdns|vlan|igmp|qos|dscp|dante|ptp')


class AdvisorTest(Case):
    def test_results_equal_direct_calls(self):
        for preset in EXPECTED:
            result = data(preset)
            for section, function in FUNCTIONS.items():
                payload = result['inputs'][section]
                self.assertEqual(result['results'][section], None if payload is None else function(payload))

    def test_audits_equal_direct_calls_and_are_ok(self):
        for preset in EXPECTED:
            result = data(preset)
            for section, function in FUNCTIONS.items():
                if result['inputs'][section] is None:
                    self.assertIsNone(result['audits'][section])
                    continue
                direct = advisor.audit_network_audio_plan(
                    {'function': function.__name__, 'payload': result['inputs'][section]}, result['results'][section])
                self.assertEqual(result['audits'][section], direct)
                self.assertIs(direct['ok'], True)
                self.assertEqual(direct['recomputed_status'], result['results'][section]['status'])

    def test_overall_status_is_the_worst(self):
        for preset in EXPECTED:
            result = data(preset)
            statuses = [report['status'] for report in result['results'].values() if report]
            worst = 'fail' if 'fail' in statuses else 'warn' if 'warn' in statuses else 'pass'
            self.assertEqual(result['overall_status'], worst.upper())

    def test_preset_payloads_reach_the_advisor_unchanged(self):
        for name, preset in audit.PRESETS.items():
            inputs = data(name)['inputs']
            self.assertEqual(inputs['stream_bandwidth'], preset['stream_bandwidth'])
            self.assertEqual(inputs['wifi_link'], preset['wifi_link'])
            self.assertEqual(inputs['jitter_buffer'], {
                **preset['jitter_buffer'], 'sample_rate_hz': preset['stream_bandwidth']['sample_rate_hz']})

    def test_a_refused_audit_stops_the_run(self):
        with mock.patch.object(advisor, 'audit_network_audio_plan',
                               return_value={'ok': False, 'violations': ['made up.']}):
            self.refused('--preset', MESH, says='the audit refuses the result of stream_bandwidth: made up.')

    def test_a_forged_result_is_refused(self):
        forged = {**advisor.evaluate_wifi_link({'band_ghz': 5, 'distance_m': 5}), 'rssi_dbm': -1.0}
        sections = {**audit.SECTIONS, 'wifi_link': ('Wi-Fi', mock.Mock(__name__='evaluate_wifi_link',
                                                                      return_value=forged))}
        with mock.patch.object(audit, 'SECTIONS', sections):
            self.refused('--preset', MESH, says='the audit refuses the result of wifi_link')

    def test_changed_limits_of_the_advisor_take_effect(self):
        self.assertEqual(data(WIRED)['overall_status'], 'PASS')
        with mock.patch.object(advisor, 'MAX_PASS_UTILIZATION_PCT', 0.1):
            self.assertEqual(data(WIRED)['overall_status'], 'WARN')
            self.assertIn('pass up to 0.1 %', text(WIRED))

    def test_changed_wifi_and_buffer_limits_take_effect(self):
        with mock.patch.object(advisor, 'MIN_RSSI_DBM', -10.0):
            self.assertIn('wifi_link.rssi', data(VLAN_GOOD)['status_from'])
        with mock.patch.object(advisor, 'SYNC_FLOOR_MS', 5000.0):
            self.assertEqual(data(WIRED)['status_from'], ['jitter_buffer.buffer_size'])

    def test_no_limit_or_formula_of_the_advisor_is_in_the_code(self):
        tree = ast.parse(SCRIPT.read_text())
        code = [node for node in tree.body
                if not (isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == 'PRESETS')]
        numbers = {abs(node.value) for part in code for node in ast.walk(part)
                   if isinstance(node, ast.Constant) and type(node.value) in (int, float)}
        # Schema, exit statuses, indexes, widths and cuts of messages.
        self.assertLessEqual(numbers, {0, 1, 2, 20, 26, 40, WIDTH})
        self.assertFalse([node for part in code for node in ast.walk(part) if isinstance(node, ast.BinOp)
                          and isinstance(node.op, (ast.Div, ast.Sub, ast.Pow))])

    def test_messages_and_recommendations_of_the_advisor_are_shown(self):
        for preset in EXPECTED:
            shown, result = text(preset), data(preset)
            for report in filter(None, result['results'].values()):
                for check in report['checks']:
                    self.assertIn(f"{check['status'].upper()} {check['name']}: {check['message']}", shown)
                for advice in report['recommendations']:
                    self.assertIn(advice, result['recommendations'])
                    self.assertIn(advice, shown)


class StreamOverrideTest(Case):
    def test_codec(self):
        result = self.check_override(WIRED, ['--codec', 'opus_256'], 'stream_bandwidth', 'codec', 'opus_256')
        self.assertEqual(result['results']['stream_bandwidth']['encoded_kbps_per_stream'], 256)

    def test_every_codec_is_accepted(self):
        for codec in advisor.CODECS:
            self.assertEqual(data(WIRED, '--codec', codec)['inputs']['stream_bandwidth']['codec'], codec)

    def test_sample_rate(self):
        result = self.check_override(WIRED, ['--sample-rate-hz', '96000'], 'stream_bandwidth', 'sample_rate_hz', 96000)
        self.assertEqual(result['results']['jitter_buffer']['configured_buffer_frames'], 96000)

    def test_bit_depth(self):
        for depth in advisor.BIT_DEPTHS:
            result = self.check_override(WIRED, ['--bit-depth', str(depth)], 'stream_bandwidth', 'bit_depth', depth)
            self.assertIs(type(result['inputs']['stream_bandwidth']['bit_depth']), int)

    def test_channels(self):
        self.check_override(WIRED, ['--channels', '8'], 'stream_bandwidth', 'channels', 8)

    def test_zone_count(self):
        self.check_override(HIRES, ['--zone-count', '1'], 'stream_bandwidth', 'zone_count', 1)

    def test_link_type(self):
        self.check_override(MESH, ['--link-type', 'wifi_6'], 'stream_bandwidth', 'link_type', 'wifi_6')

    def test_every_link_type_is_accepted(self):
        for link in advisor.PRACTICAL_THROUGHPUT_MBPS:
            self.assertEqual(data(MESH, '--link-type', link)['inputs']['stream_bandwidth']['link_type'], link)

    def test_measured_throughput(self):
        result = self.check_override(HIRES, ['--measured-throughput-mbps', '30'], 'stream_bandwidth',
                                     'measured_throughput_mbps', 30)
        self.assertEqual(result['overall_status'], 'FAIL')

    def test_another_link_type_drops_the_measured_throughput(self):
        result = data(MESH, '--link-type', 'wifi_6')
        self.assertEqual(result['results']['stream_bandwidth']['throughput_source'], 'lookup')
        self.assertIn('was dropped', result['notes']['changes'][0])
        self.assertIn('was dropped', text(MESH, '--link-type', 'wifi_6'))

    def test_the_same_link_type_keeps_the_measured_throughput(self):
        result = data(MESH, '--link-type', 'wifi_5')
        self.assertEqual(result['inputs']['stream_bandwidth']['measured_throughput_mbps'], 60)
        self.assertEqual(result['notes']['changes'], [])

    def test_a_given_throughput_stays_with_another_link_type(self):
        result = data(MESH, '--link-type', 'wifi_6', '--measured-throughput-mbps', '80')
        self.assertEqual(result['results']['stream_bandwidth']['practical_throughput_mbps'], 80)
        self.assertEqual(result['notes']['changes'], [])


class WifiOverrideTest(Case):
    def test_band(self):
        for band in advisor.BANDS_GHZ:
            self.check_override(MESH, ['--band-ghz', f'{band:g}'], 'wifi_link', 'band_ghz', band)

    def test_distance(self):
        self.check_override(MESH, ['--distance-m', '4.5'], 'wifi_link', 'distance_m', 4.5)

    def test_tx_power(self):
        self.check_override(MESH, ['--tx-power-dbm', '-5'], 'wifi_link', 'tx_power_dbm', -5)

    def test_tx_gain(self):
        self.check_override(MESH, ['--tx-gain-dbi', '6'], 'wifi_link', 'tx_gain_dbi', 6)

    def test_rx_gain(self):
        self.check_override(MESH, ['--rx-gain-dbi', '-2.5'], 'wifi_link', 'rx_gain_dbi', -2.5)

    def test_noise_floor(self):
        self.check_override(MESH, ['--noise-floor-dbm', '-70'], 'wifi_link', 'noise_floor_dbm', -70)

    def test_obstacles_with_counts(self):
        result = self.check_override(MESH, ['--obstacles', 'drywall,brick:2'], 'wifi_link', 'obstacles',
                                     [{'type': 'drywall', 'count': 1}, {'type': 'brick', 'count': 2}])
        self.assertEqual([row['count'] for row in result['results']['wifi_link']['obstacle_breakdown']], [1, 2])
        self.assertIn('1 x drywall, 2 x brick', text(MESH, '--obstacles', 'drywall,brick:2'))

    def test_repeated_obstacles_are_added(self):
        result = data(MESH, '--obstacles', 'brick, brick:2')
        self.assertEqual(result['results']['wifi_link']['inputs']['obstacles'], [{'type': 'brick', 'count': 3}])

    def test_no_obstacles(self):
        result = self.check_override(WEAK, ['--obstacles', 'none'], 'wifi_link', 'obstacles', [])
        self.assertEqual(result['results']['wifi_link']['obstacle_loss_db'], 0)

    def test_every_obstacle_type_is_accepted(self):
        listed = ','.join(advisor.OBSTACLE_LOSS_DB)
        rows = data(MESH, '--obstacles', listed)['results']['wifi_link']['obstacle_breakdown']
        self.assertEqual([row['type'] for row in rows], list(advisor.OBSTACLE_LOSS_DB))

    def test_bluetooth(self):
        self.check_override(MESH, ['--bluetooth-coexistence'], 'wifi_link', 'bluetooth_coexistence', True)
        self.check_override(MESH, ['--no-bluetooth-coexistence'], 'wifi_link', 'bluetooth_coexistence', False)

    def test_bluetooth_warns_at_2_4_ghz_only(self):
        for band, status in (('2.4', 'WARN'), ('5', 'PASS')):
            result = data(VLAN_GOOD, '--band-ghz', band, '--bluetooth-coexistence')
            self.assertEqual(result['overall_status'], status)

    def test_shop_emi(self):
        result = self.check_override(MESH, ['--shop-emi-risk'], 'wifi_link', 'shop_emi_risk', True)
        self.assertEqual(result['results']['wifi_link']['emi_noise_penalty_db'], advisor.EMI_NOISE_PENALTY_DB)
        self.check_override(MESH, ['--no-shop-emi-risk'], 'wifi_link', 'shop_emi_risk', False)

    def test_wire_has_no_wifi_section(self):
        for args in ((WIRED,), (WEAK, '--link-type', 'moca')):
            result = data(*args)
            self.assertIsNone(result['results']['wifi_link'])
            self.assertIsNone(result['inputs']['wifi_link'])
            self.assertIn('not judged, the streams use a wire', text(*args))

    def test_wifi_options_need_a_wifi_link(self):
        self.refused('--distance-m', '5', '--shop-emi-risk', says='--distance-m, --shop-emi-risk: the link type')

    def test_wired_preset_on_wifi_needs_the_link(self):
        self.refused('--link-type', 'wifi_5', says='add --band-ghz and --distance-m')
        self.refused('--link-type', 'wifi_5', '--band-ghz', '5', says='add --distance-m')

    def test_wired_preset_on_wifi_with_the_link(self):
        result = data(WIRED, '--link-type', 'wifi_5', '--band-ghz', '5', '--distance-m', '5')
        self.assertEqual(result['results']['wifi_link'],
                         advisor.evaluate_wifi_link({'band_ghz': 5, 'distance_m': 5}))


class BufferOverrideTest(Case):
    def test_rtt(self):
        self.check_override(MESH, ['--rtt-ms', '0'], 'jitter_buffer', 'rtt_ms', 0)

    def test_jitter(self):
        self.check_override(MESH, ['--jitter-p99-ms', '12.5'], 'jitter_buffer', 'jitter_p99_ms', 12.5)

    def test_loss(self):
        self.check_override(MESH, ['--packet-loss-pct', '3'], 'jitter_buffer', 'packet_loss_pct', 3)

    def test_buffer(self):
        self.check_override(MESH, ['--configured-buffer-ms', '1e3'], 'jitter_buffer', 'configured_buffer_ms', 1000)

    def test_sync(self):
        for option, value, floor in (('--multi-room-sync', True, advisor.SYNC_FLOOR_MS),
                                     ('--no-multi-room-sync', False, advisor.SINGLE_FLOOR_MS)):
            result = self.check_override(WIRED, [option], 'jitter_buffer', 'multi_room_sync', value)
            self.assertEqual(result['results']['jitter_buffer']['buffer_floor_ms'], floor)

    def test_a_better_mesh_passes(self):
        result = data(MESH, '--configured-buffer-ms', '1000', '--packet-loss-pct', '0.1')
        self.assertEqual((result['overall_status'], result['exit_code']), ('PASS', 0))


class BoundaryTest(Case):
    def status(self, section, preset, *args):
        return data(preset, *args)['results'][section]['status']

    def utilization(self, percent):
        """The status at a utilization: one zone needs a fixed rate, and the throughput is set to suit."""
        need = data(WIRED, '--zone-count', '1')['results']['stream_bandwidth']['aggregate_mbps']
        return self.status('stream_bandwidth', WIRED, '--zone-count', '1', '--measured-throughput-mbps',
                           repr(need / percent * 100))

    def test_utilization_at_the_pass_limit(self):
        limit = advisor.MAX_PASS_UTILIZATION_PCT
        self.assertEqual([self.utilization(limit), self.utilization(limit + 0.01)], ['pass', 'warn'])

    def test_utilization_at_the_warn_limit(self):
        limit = advisor.MAX_WARN_UTILIZATION_PCT
        self.assertEqual([self.utilization(limit), self.utilization(limit + 0.01)], ['warn', 'fail'])

    def wifi_check(self, name, *args):
        checks = data(MESH, '--obstacles', 'none', *args)['results']['wifi_link']['checks']
        return next(check['status'] for check in checks if check['name'] == name)

    def test_rssi_at_the_limits(self):
        base = data(MESH, '--obstacles', 'none', '--tx-power-dbm', '0')['results']['wifi_link']['rssi_dbm']
        for limit, at, below in ((advisor.TARGET_RSSI_DBM, 'pass', 'warn'), (advisor.MIN_RSSI_DBM, 'warn', 'fail')):
            for change, status in ((0, at), (-0.001, below)):
                power = f'{limit - base + change:.6f}'
                self.assertEqual(self.wifi_check('rssi', '--tx-power-dbm', power), status)

    def test_snr_at_the_limits(self):
        rssi = data(MESH, '--obstacles', 'none')['results']['wifi_link']['rssi_dbm']
        for limit, at, below in ((advisor.TARGET_SNR_DB, 'pass', 'warn'), (advisor.MIN_SNR_DB, 'warn', 'fail')):
            for change, status in ((0, at), (0.001, below)):
                noise = f'{rssi - limit + change:.6f}'
                self.assertEqual(self.wifi_check('snr', '--noise-floor-dbm', noise), status)

    def test_loss_at_the_limits(self):
        for limit, below, at in ((advisor.WARN_LOSS_PCT, 'pass', 'warn'), (advisor.FAIL_LOSS_PCT, 'warn', 'fail')):
            self.assertEqual(self.status('jitter_buffer', WIRED, '--packet-loss-pct', f'{limit - 0.001}'), below)
            self.assertEqual(self.status('jitter_buffer', WIRED, '--packet-loss-pct', f'{limit}'), at)

    def test_buffer_at_the_minimum(self):
        minimum = data(MESH)['results']['jitter_buffer']['min_safe_buffer_ms']
        self.assertEqual(self.status('jitter_buffer', MESH, '--configured-buffer-ms', f'{minimum}'), 'warn')
        self.assertEqual(self.status('jitter_buffer', MESH, '--configured-buffer-ms', f'{minimum - 0.01}'), 'fail')

    def test_buffer_at_the_target(self):
        target = advisor.SYNC_FLOOR_MS * advisor.TARGET_HEADROOM
        self.assertEqual(self.status('jitter_buffer', WIRED, '--configured-buffer-ms', f'{target}'), 'pass')
        self.assertEqual(self.status('jitter_buffer', WIRED, '--configured-buffer-ms', f'{target - 0.01}'), 'warn')

    def test_ends_of_the_number_ranges(self):
        for option, limits in (('--measured-throughput-mbps', advisor.THROUGHPUT_MBPS),
                               ('--distance-m', advisor.DISTANCE_M), ('--tx-power-dbm', advisor.TX_POWER_DBM),
                               ('--tx-gain-dbi', advisor.GAIN_DBI), ('--rx-gain-dbi', advisor.GAIN_DBI),
                               ('--noise-floor-dbm', advisor.NOISE_DBM), ('--rtt-ms', advisor.DELAY_MS),
                               ('--jitter-p99-ms', advisor.DELAY_MS), ('--packet-loss-pct', advisor.LOSS_PCT),
                               ('--configured-buffer-ms', advisor.BUFFER_MS)):
            for limit, outside in zip(limits, (limits[0] - 0.0005, limits[1] + 0.0005)):
                with self.subTest(option=option, limit=limit):
                    self.assertIn(call('--preset', MESH, f'{option}={limit}')[0], (0, 1))
                    self.refused('--preset', MESH, f'{option}={outside}', says=f'argument {option}:')

    def test_ends_of_the_whole_number_ranges(self):
        for option, limits in (('--sample-rate-hz', advisor.SAMPLE_RATES_HZ), ('--channels', advisor.CHANNELS),
                               ('--zone-count', advisor.ZONES)):
            for limit, outside in zip(limits, (limits[0] - 1, limits[1] + 1)):
                with self.subTest(option=option, limit=limit):
                    self.assertIn(call('--preset', MESH, option, str(limit))[0], (0, 1))
                    self.refused('--preset', MESH, option, str(outside), says=f'argument {option}:')

    def test_ends_of_the_obstacle_count(self):
        low, high = advisor.OBSTACLE_COUNT
        for count in (low, high):
            self.assertIn(call('--preset', MESH, '--obstacles', f'brick:{count}')[0], (0, 1))
        for count in (low - 1, high + 1):
            self.refused('--preset', MESH, '--obstacles', f'brick:{count}', says='is not a whole number')

    def test_total_of_an_obstacle_type_is_limited_by_the_advisor(self):
        self.refused('--preset', MESH, '--obstacles', f'brick:{advisor.OBSTACLE_COUNT[1]},brick', says='total of brick')


class InvalidInputTest(Case):
    def test_unknown_preset(self):
        self.refused('--preset', 'nope', says='argument --preset: invalid choice')

    def test_unknown_flag(self):
        self.refused('--volume', '3', says='unrecognized arguments')

    def test_abbreviated_flag(self):
        self.refused('--pre', WIRED, says='unrecognized arguments')

    def test_positional_argument(self):
        self.refused(WIRED, says='unrecognized arguments')

    def test_missing_values(self):
        for option in ['--preset', *(audit.option(name) for name, section in audit.FIELDS.items()
                                     if 'action' not in audit.OPTIONS[section][name])]:
            self.refused(option, says=f'argument {option}: expected one argument')

    def test_nan_infinity_and_text_as_numbers(self):
        for option in ('--measured-throughput-mbps', '--distance-m', '--band-ghz', '--noise-floor-dbm', '--rtt-ms',
                       '--jitter-p99-ms', '--packet-loss-pct', '--configured-buffer-ms', '--bit-depth'):
            for value in ('nan', 'inf', '-inf', 'Infinity', 'ten', '', '1_0', '0x10', '1,5', ' 5', '٣'):
                self.refused('--preset', MESH, f'{option}={value}', says='is not a finite number')

    def test_overflowing_number(self):
        self.refused('--preset', MESH, '--rtt-ms', '1e999', says='is not from')

    def test_bad_whole_numbers(self):
        for option in ('--zone-count', '--channels', '--sample-rate-hz'):
            for value in ('nan', '2.0', '-1', '', '9' * 5000):
                self.refused(f'{option}={value}', says='is not a whole number')

    def test_bad_choices(self):
        for option in ('--codec', '--link-type'):
            self.refused(option, 'nope', says='invalid choice')

    def test_bad_band_and_bit_depth(self):
        self.refused('--preset', MESH, '--band-ghz', '3', says='is not one of 2.4, 5, 6')
        self.refused('--bit-depth', '20', says='is not one of 16, 24, 32')

    def test_bad_obstacles(self):
        for value in ('lava', '', 'drywall,', 'drywall,none', 'Brick', ':2'):
            self.refused('--preset', MESH, f'--obstacles={value}', says='is not one of')
        for value in ('brick:', 'brick:x', 'brick:1.5', 'brick:-1', 'brick:1:2'):
            self.refused('--preset', MESH, '--obstacles', value, says='is not a whole number')

    def test_flag_with_a_value(self):
        self.refused('--preset', MESH, '--shop-emi-risk=yes', says='--shop-emi-risk')

    def test_control_characters_stay_on_one_line(self):
        self.refused('--a\nb\x1b[31m')

    def test_as_a_process(self):
        result = run('--preset', 'nope')
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertRegex(result.stderr, r'\Aerror: [^\n]+\n\Z')


class ListAndHelpTest(Case):
    def test_list(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name, (status, _) in EXPECTED.items():
            self.assertIn(f"  {name} [{status}] {audit.PRESETS[name]['protocol']}: ", out)
        self.assertIn('not discovery, VLANs or QoS', ' '.join(out.split()))

    def test_list_as_json(self):
        code, out, err = call('--list-presets', '--json')
        listed = json.loads(out)
        self.assertEqual((code, err, listed['default']), (0, '', WIRED))
        self.assertEqual({row['name']: (row['overall_status'], row['exit_code']) for row in listed['presets']},
                         EXPECTED)
        for row in listed['presets']:
            self.assertEqual(set(row), {'name', 'protocol', 'description', 'overall_status', 'exit_code',
                                        'not_checked'})

    def test_list_refuses_other_options(self):
        self.refused('--list-presets', '--preset', WIRED, says='cannot be combined with --preset')
        self.refused('--list-presets', '--rtt-ms', '0', says='cannot be combined with --rtt-ms')

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for word in (*EXPECTED, '--preset', '--list-presets', '--json', 'exit status:'):
            self.assertIn(word, out)
        for name in audit.FIELDS:
            self.assertIn(audit.option(name), out)

    def test_every_field_of_the_advisor_has_an_option(self):
        fields = {'stream_bandwidth': advisor._STREAM_FIELDS, 'wifi_link': advisor._WIFI_FIELDS,
                  'jitter_buffer': advisor._BUFFER_FIELDS}
        for section, names in fields.items():
            shared = {'sample_rate_hz'} if section == 'jitter_buffer' else set()
            self.assertEqual(set(audit.OPTIONS[section]) | shared, set(names))


class OutputTest(Case):
    def test_json_structure(self):
        for preset in EXPECTED:
            result = data(preset)
            self.assertEqual(list(result), [
                'schema_version', 'kind', 'read_only', 'overall_status', 'exit_code', 'status_from', 'preset',
                'overrides', 'inputs', 'results', 'audits', 'recommendations', 'notes'])
            self.assertEqual((result['schema_version'], result['kind'], result['read_only']),
                             (audit.SCHEMA_VERSION, 'network_audio_audit', True))
            self.assertEqual(set(result['preset']), {'name', 'protocol', 'description'})
            self.assertEqual(set(result['notes']),
                             {'illustrative', 'changes', 'not_checked', 'advisor_limits', 'safety'})
            for part in ('inputs', 'results', 'audits'):
                self.assertEqual(list(result[part]), list(FUNCTIONS))

    def test_json_exit_code_is_that_of_the_process(self):
        for preset, (_, code) in EXPECTED.items():
            result = run('--preset', preset, '--json')
            self.assertEqual((result.returncode, json.loads(result.stdout)['exit_code'], result.stderr),
                             (code, code, ''))

    def test_json_refuses_nan(self):
        with mock.patch.object(audit, 'run_audit', return_value={'exit_code': 0, 'x': float('nan')}):
            with self.assertRaises(ValueError):
                audit.main(['--json'])

    def test_text_is_wrapped(self):
        for args in (*(('--preset', name) for name in EXPECTED), ('--list-presets',), ('--help',),
                     ('--preset', MESH, '--obstacles', ','.join(advisor.OBSTACLE_LOSS_DB))):
            with mock.patch('shutil.get_terminal_size', return_value=os.terminal_size((100, 24))):
                lines = call(*args)[1].splitlines()
            self.assertLessEqual(max(map(len, lines)), WIDTH, args)

    def test_text_shows_every_section_with_its_status(self):
        for preset in EXPECTED:
            shown, results = text(preset), data(preset)['results']
            for section, (title, _) in audit.SECTIONS.items():
                if results[section]:
                    self.assertIn(f"{title}: {results[section]['status'].upper()}", shown)
            self.assertEqual(shown.count('Audit of this result: ok'), len([x for x in results.values() if x]))

    def test_text_shows_key_figures(self):
        shown, results = text(MESH), data(MESH)['results']
        self.assertIn(f"{results['stream_bandwidth']['wire_kbps_per_stream']:.2f} kbps", shown)
        self.assertIn(f"{results['wifi_link']['fspl_db']:.2f} dB free space", shown)
        self.assertIn(f"Recommended {results['jitter_buffer']['recommended_buffer_ms']} ms", shown)

    def test_no_recommendations(self):
        self.assertEqual(data(VLAN_GOOD)['recommendations'], [])
        self.assertIn('Recommendations: - none', text(VLAN_GOOD))

    def test_deterministic(self):
        for preset in EXPECTED:
            for extra in ((), ('--json',)):
                self.assertEqual(call('--preset', preset, *extra), call('--preset', preset, *extra))

    def test_process_output_does_not_depend_on_the_directory_or_the_hash_seed(self):
        outputs = set()
        with tempfile.TemporaryDirectory() as folder:
            for seed, cwd in (('1', ROOT), ('2', folder)):
                outputs.add(run('--preset', DANTE, '--json', cwd=cwd,
                                env={'PYTHONHASHSEED': seed}).stdout)
        self.assertEqual(len(outputs), 1)
        self.assertEqual(outputs, {call('--preset', DANTE, '--json')[1]})


class ReadOnlyTest(Case):
    ALL = [('--preset', name, *extra) for name in EXPECTED for extra in ((), ('--json',))] + [('--list-presets',)]

    def test_no_network(self):
        refuse = mock.Mock(side_effect=AssertionError('the network was used'))
        with mock.patch.multiple(socket, socket=refuse, create_connection=refuse, getaddrinfo=refuse,
                                 gethostbyname=refuse):
            for args in self.ALL:
                self.assertIn(call(*args)[0], (0, 1))
        refuse.assert_not_called()

    def test_no_file_is_opened_and_no_process_is_started(self):
        refuse = mock.Mock(side_effect=AssertionError('a file or a process was used'))
        with mock.patch('builtins.open', refuse), mock.patch('io.open', refuse), mock.patch('os.open', refuse), \
                mock.patch('subprocess.Popen', refuse), mock.patch('os.system', refuse):
            for args in self.ALL:
                self.assertIn(call(*args)[0], (0, 1))
        refuse.assert_not_called()

    def test_a_process_leaves_no_files(self):
        def files():
            return {path for folder in (ROOT / 'garage_audio', SCRIPT.parent) for path in folder.rglob('*')}
        before = files()
        with tempfile.TemporaryDirectory() as folder:
            run('--preset', WEAK, cwd=folder)
            self.assertEqual(os.listdir(folder), [])
        self.assertEqual(files(), before)

    def test_only_the_standard_library_and_the_advisor_are_imported(self):
        names = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text())):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module)
        self.assertEqual(names, {'argparse', 'json', 'pathlib', 're', 'sys', 'textwrap', 'garage_audio'})

    def test_script_is_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        self.assertTrue(SCRIPT.read_text().startswith('#!/usr/bin/env python3\n'))


if __name__ == '__main__':
    unittest.main()
