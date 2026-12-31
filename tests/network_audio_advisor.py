"""The network audio advisor: stream bandwidth, Wi-Fi link, jitter buffer, audit and its page.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/network_audio_advisor.py.
"""
import ast
import contextlib
import copy
import inspect
import io
import json
import math
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import network_audio_advisor as na

PAGE = ROOT / 'docs/network-audio-advisor.md'
MODULE = ROOT / 'garage_audio/network_audio_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, 10 ** 400, -10 ** 400)
NOT_COUNTS = (*NOT_NUMBERS, 0, -1, 1.5, 2.0)
NOT_FLAGS = (0, 1, 0.0, 1.0, 'yes', 'true', '', [], [True], {})
NOT_CHOICES = ('', 'other', 'PCM', 1, 0, True, False, 1.5, ['pcm'], {}, {'pcm': 1}, NAN)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {}, {1: 2})

# Typed in here on their own.
THROUGHPUT = {'ethernet_1000': 900, 'ethernet_100': 94, 'wifi_6': 400, 'wifi_5': 250, 'wifi_4': 60, 'moca': 400}
WIFI = ('wifi_6', 'wifi_5', 'wifi_4')
CODECS = ('pcm', 'flac', 'alac', 'airplay2', 'spotify_ogg_320', 'opus_256', 'aac_256')
OBSTACLES = {'drywall': (3, 4, 5), 'wood_door': (3, 4, 5), 'insulated_exterior_wall': (6, 8, 9), 'brick': (8, 12, 14),
             'concrete_cmu': (12, 18, 20), 'metal_garage_door': (20, 26, 28), 'foil_radiant_barrier': (25, 30, 32)}
BANDS = (2.4, 5.0, 6.0)
WIFI_LIMITS = {'distance_m': (0.001, 1000), 'tx_power_dbm': (-30, 40), 'tx_gain_dbi': (-20, 40),
               'rx_gain_dbi': (-20, 40), 'noise_floor_dbm': (-120, -20)}
BUFFER_LIMITS = {'rtt_ms': (0, 10000), 'jitter_p99_ms': (0, 10000), 'packet_loss_pct': (0, 100),
                 'configured_buffer_ms': (0.001, 100000)}
STREAM_LIMITS = {'sample_rate_hz': (44100, 192000), 'channels': (1, 8), 'zone_count': (1, 64),
                 'measured_throughput_mbps': (0.001, 100000)}
AUDIT_CHECKS = ['structure', 'read_only', 'figures', 'verdict']

STREAM = {'codec': 'flac', 'sample_rate_hz': 48000, 'bit_depth': 24, 'channels': 2, 'zone_count': 4,
          'link_type': 'wifi_5'}
LINK = {'band_ghz': 5.0, 'distance_m': 10, 'tx_power_dbm': 20, 'tx_gain_dbi': 3, 'rx_gain_dbi': 2, 'obstacles': [],
        'noise_floor_dbm': -92, 'bluetooth_coexistence': False, 'shop_emi_risk': False}
BUFFER = {'rtt_ms': 5, 'jitter_p99_ms': 20, 'packet_loss_pct': 0, 'configured_buffer_ms': 150,
          'multi_room_sync': True, 'sample_rate_hz': 48000}


def without(payload, *names):
    return {key: item for key, item in payload.items() if key not in names}


def stream(**changes):
    return na.plan_stream_bandwidth({**STREAM, **changes})


def stream_at(percent, **changes):
    """One zone of 48 kHz, 24-bit stereo PCM (2.48832 Mbps on the wire) that uses this share of a wire."""
    return stream(**{'codec': 'pcm', 'zone_count': 1, 'link_type': 'ethernet_100',
                     'measured_throughput_mbps': 2.48832 * 100 / percent, **changes})


def link(**changes):
    return na.evaluate_wifi_link({**LINK, **changes})


def friis(distance, band):
    return 20 * math.log10(distance) + 20 * math.log10(1000 * band) - 27.55


def link_at(rssi, snr, **changes):
    """5 GHz over 10 m, with the power and the noise that give this RSSI and this SNR."""
    return link(tx_power_dbm=rssi - 5 + friis(10, 5), noise_floor_dbm=rssi - snr, **changes)


def buffer(**changes):
    return na.evaluate_jitter_buffer({**BUFFER, **changes})


def audit(function, payload, result):
    return na.audit_network_audio_plan({'function': function, 'payload': payload}, result)


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def status(report, name):
    return check(report, name)['status']


def spots(value, path=()):
    """(path, value) of everything inside."""
    for key, item in value.items() if isinstance(value, dict) else enumerate(value):
        yield (*path, key), item
        if isinstance(item, (dict, list)):
            yield from spots(item, (*path, key))


def put(root, path, value):
    for key in path[:-1]:
        root = root[key]
    root[path[-1]] = value


def remove(root, path):
    for key in path[:-1]:
        root = root[key]
    del root[path[-1]]


def altered(value):
    """Another value, of the same type if that is possible."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + 1
    return value + 'x' if isinstance(value, str) else 'other'


PLANS = (
    ('plan_stream_bandwidth', STREAM),                                                           # 0: pass
    ('plan_stream_bandwidth', {**STREAM, 'codec': 'pcm', 'zone_count': 1,
                               'link_type': 'moca', 'measured_throughput_mbps': 6}),             # 1: 41 %
    ('plan_stream_bandwidth', {**STREAM, 'codec': 'pcm', 'zone_count': 32,
                               'link_type': 'wifi_4'}),                                          # 2: too much
    ('evaluate_wifi_link', LINK),                                                                # 3: pass
    ('evaluate_wifi_link', {**LINK, 'band_ghz': 2.4, 'bluetooth_coexistence': True,
                            'obstacles': ['drywall']}),                                          # 4: Bluetooth
    ('evaluate_wifi_link', {**LINK, 'obstacles': {'metal_garage_door': 1, 'concrete_cmu': 1},
                            'shop_emi_risk': True}),                                             # 5: too weak
    ('evaluate_jitter_buffer', BUFFER),                                                          # 6: pass
    ('evaluate_jitter_buffer', {**BUFFER, 'configured_buffer_ms': 100}),                         # 7: tight
    ('evaluate_jitter_buffer', {**BUFFER, 'packet_loss_pct': 3, 'configured_buffer_ms': 50}),    # 8: fails
)
STATUSES = ('pass', 'warn', 'fail') * 3
FUNCTIONS = {'plan_stream_bandwidth': STREAM, 'evaluate_wifi_link': LINK, 'evaluate_jitter_buffer': BUFFER}


def plan(index):
    """(function, payload, result), all of them copies."""
    function, payload = PLANS[index]
    return function, copy.deepcopy(payload), getattr(na, function)(copy.deepcopy(payload))


class Case(unittest.TestCase):
    def refused(self, call, *args, code='invalid_argument', **kwargs):
        with self.assertRaises(na.NetworkAudioAdvisorError) as caught:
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

    def keeps_limits(self, call, name, low, high, step):
        for value in (low, high):
            with self.subTest(name=name, value=value):
                self.assertEqual(call(**{name: value})['inputs'][name], value)
        self.refuses_each(call, name, (low - step, high + step))

    def missing(self, function, payload, names):
        for name in names:
            for bad in (without(payload, name), {**payload, name: None}):
                with self.subTest(name=name, given=name in bad):
                    self.assertIn(name, self.refused(function, bad, code='missing_field'))


class BitrateTests(Case):
    def pcm(self, rate, depth, channels):
        return stream(codec='pcm', sample_rate_hz=rate, bit_depth=depth, channels=channels)['pcm_kbps']

    def test_pcm_cd(self):
        self.near(self.pcm(44100, 16, 2), 1411.2)

    def test_pcm_48_24_stereo(self):
        self.near(self.pcm(48000, 24, 2), 2304)

    def test_pcm_96_24_stereo(self):
        self.near(self.pcm(96000, 24, 2), 4608)

    def test_pcm_mono(self):
        self.near(self.pcm(48000, 16, 1), 768)

    def test_pcm_six_channels(self):
        self.near(self.pcm(48000, 24, 6), 6912)

    def test_pcm_at_the_upper_limits(self):
        self.near(self.pcm(192000, 32, 8), 49152)

    def test_pcm_at_32_bits(self):
        self.near(self.pcm(44100, 32, 2), 2822.4)

    def test_pcm_is_not_compressed(self):
        report = stream(codec='pcm')
        self.assertEqual(report['pcm_kbps'], report['encoded_kbps_per_stream'])

    def test_flac(self):
        self.near(stream()['encoded_kbps_per_stream'], 1612.8)
        self.near(stream(sample_rate_hz=44100, bit_depth=16)['encoded_kbps_per_stream'], 987.84)
        self.near(stream(sample_rate_hz=96000)['encoded_kbps_per_stream'], 3225.6)

    def test_alac(self):
        self.near(stream(codec='alac')['encoded_kbps_per_stream'], 1658.88)
        self.near(stream(codec='alac', sample_rate_hz=44100, bit_depth=16)['encoded_kbps_per_stream'], 1016.064)

    def test_airplay2_counts_as_alac(self):
        for changes in ({}, {'sample_rate_hz': 44100, 'bit_depth': 16}, {'channels': 6}):
            one, two = stream(codec='alac', **changes), stream(codec='airplay2', **changes)
            for name in ('encoded_kbps_per_stream', 'wire_kbps_per_stream', 'aggregate_mbps', 'utilization_pct'):
                self.assertEqual(one[name], two[name])

    def test_the_fixed_stereo_rates(self):
        for codec, rate in (('spotify_ogg_320', 320), ('opus_256', 256), ('aac_256', 256)):
            with self.subTest(codec=codec):
                self.assertEqual(stream(codec=codec)['encoded_kbps_per_stream'], rate)

    def test_the_fixed_rates_scale_with_the_channels(self):
        for codec, channels, rate in (('spotify_ogg_320', 1, 160), ('opus_256', 1, 128), ('opus_256', 6, 768),
                                      ('aac_256', 8, 1024)):
            with self.subTest(codec=codec, channels=channels):
                self.assertEqual(stream(codec=codec, channels=channels)['encoded_kbps_per_stream'], rate)

    def test_the_fixed_rates_ignore_the_format(self):
        report = stream(codec='opus_256', sample_rate_hz=192000, bit_depth=32)
        self.assertEqual(report['encoded_kbps_per_stream'], 256)
        self.near(report['pcm_kbps'], 12288)

    def test_framing(self):
        for codec, wire in (('pcm', 2488.32), ('flac', 1741.824), ('alac', 1791.5904), ('spotify_ogg_320', 345.6),
                            ('opus_256', 276.48)):
            with self.subTest(codec=codec):
                report = stream(codec=codec)
                self.assertEqual(report['framing_factor'], 1.08)
                self.near(report['wire_kbps_per_stream'], wire)


class UtilizationTests(Case):
    def test_the_zones_add_up(self):
        for zones, total in ((1, 1.741824), (4, 6.967296), (64, 111.476736)):
            with self.subTest(zones=zones):
                self.near(stream(zone_count=zones)['aggregate_mbps'], total)

    def test_every_link(self):
        for name, practical in THROUGHPUT.items():
            with self.subTest(link=name):
                usable = practical / 2 if name in WIFI else practical
                report = stream(link_type=name)
                self.assertEqual(report['practical_throughput_mbps'], practical)
                self.assertEqual(report['usable_throughput_mbps'], usable)
                self.assertEqual(report['throughput_source'], 'lookup')
                self.near(report['utilization_pct'], 6.967296 / usable * 100)

    def test_wifi_is_half_duplex(self):
        for name in THROUGHPUT:
            with self.subTest(link=name):
                report = stream(link_type=name)
                self.assertIs(report['half_duplex'], name in WIFI)
                self.assertEqual(report['airtime_factor'], 0.5 if name in WIFI else 1)

    def test_wifi_6_needs_twice_the_share_of_moca(self):
        self.near(stream(link_type='wifi_6')['utilization_pct'], 2 * stream(link_type='moca')['utilization_pct'])

    def test_a_measured_throughput_replaces_the_table(self):
        report = stream(link_type='ethernet_1000', measured_throughput_mbps=50)
        self.assertEqual((report['practical_throughput_mbps'], report['usable_throughput_mbps']), (50, 50))
        self.assertEqual(report['throughput_source'], 'measured')
        self.near(report['utilization_pct'], 13.934592)

    def test_a_measured_wifi_throughput_is_halved_too(self):
        report = stream(measured_throughput_mbps=50)
        self.assertEqual((report['practical_throughput_mbps'], report['usable_throughput_mbps']), (50, 25))
        self.near(report['utilization_pct'], 27.869184)

    def test_headroom(self):
        self.near(stream()['headroom_mbps'], 125 - 6.967296)
        self.near(stream(measured_throughput_mbps=2)['headroom_mbps'], 1 - 6.967296)

    def test_only_a_table_value_asks_for_a_measurement(self):
        self.assertIn('iperf3', ' '.join(stream()['recommendations']))
        self.assertEqual(stream(measured_throughput_mbps=200)['recommendations'], [])

    def test_exactly_30_percent_passes(self):
        report = stream_at(30)
        self.assertEqual((report['utilization_pct'], report['status']), (30, 'pass'))

    def test_just_above_30_percent_warns(self):
        report = stream_at(30.0001)
        self.assertEqual((report['status'], report['ok']), ('warn', True))
        self.assertIn('30.01 %', report['warnings'][0])

    def test_just_below_30_percent_passes(self):
        self.assertEqual(stream_at(29.9999)['status'], 'pass')

    def test_exactly_50_percent_warns(self):
        report = stream_at(50)
        self.assertEqual((report['utilization_pct'], report['status']), (50, 'warn'))

    def test_just_above_50_percent_fails(self):
        report = stream_at(50.0001)
        self.assertEqual((report['status'], report['ok'], len(report['violations'])), ('fail', False, 1))

    def test_the_boundaries_on_wifi(self):
        for percent, expected in ((30, 'pass'), (30.001, 'warn'), (50, 'warn'), (50.001, 'fail')):
            with self.subTest(percent=percent):
                report = stream_at(percent, link_type='wifi_6',
                                   measured_throughput_mbps=2 * 2.48832 * 100 / percent)
                self.assertEqual(report['status'], expected)

    def test_more_zones_go_from_pass_to_fail(self):
        # 2.48832 Mbps each on 30 usable Mbps: 8.29 % for each zone.
        for zones, expected in ((3, 'pass'), (4, 'warn'), (6, 'warn'), (7, 'fail')):
            with self.subTest(zones=zones):
                self.assertEqual(stream(codec='pcm', link_type='wifi_4', zone_count=zones)['status'], expected)

    def test_the_limits_are_reported(self):
        report = stream()
        self.assertEqual((report['max_pass_utilization_pct'], report['max_warn_utilization_pct']), (30, 50))

    def test_advice_on_a_busy_link(self):
        advice = ' '.join(stream(codec='pcm', link_type='wifi_4', zone_count=20)['recommendations'])
        for text in ('Ethernet', 'fewer zones', 'FLAC'):
            self.assertIn(text, advice)


class StreamInputTests(Case):
    def test_defaults(self):
        report = na.plan_stream_bandwidth({'codec': 'pcm', 'zone_count': 1, 'link_type': 'moca'})
        self.assertEqual(report['inputs'], {'codec': 'pcm', 'sample_rate_hz': 48000, 'bit_depth': 24, 'channels': 2,
                                            'zone_count': 1, 'link_type': 'moca', 'measured_throughput_mbps': None})

    def test_missing_fields(self):
        self.missing(na.plan_stream_bandwidth, STREAM, ('codec', 'zone_count', 'link_type'))

    def test_every_codec_and_link_is_accepted(self):
        for codec in CODECS:
            for name in THROUGHPUT:
                self.assertEqual(stream(codec=codec, link_type=name)['inputs']['codec'], codec)

    def test_bad_codec(self):
        self.refuses_each(stream, 'codec', NOT_CHOICES)

    def test_bad_link(self):
        self.refuses_each(stream, 'link_type', (*NOT_CHOICES, 'wifi_7', 'ethernet'))

    def test_bad_sample_rate(self):
        self.refuses_each(stream, 'sample_rate_hz', (*NOT_COUNTS, 48000.0, 48))

    def test_the_sample_rate_limits(self):
        self.keeps_limits(stream, 'sample_rate_hz', 44100, 192000, 1)

    def test_bad_bit_depth(self):
        self.refuses_each(stream, 'bit_depth', (*NOT_COUNTS, 8, 20, 24.0, 64))

    def test_bad_channels(self):
        self.refuses_each(stream, 'channels', NOT_COUNTS)

    def test_the_channel_limits(self):
        self.keeps_limits(stream, 'channels', 1, 8, 1)

    def test_bad_zone_count(self):
        self.refuses_each(stream, 'zone_count', NOT_COUNTS)

    def test_the_zone_limits(self):
        self.keeps_limits(stream, 'zone_count', 1, 64, 1)

    def test_bad_measured_throughput(self):
        self.refuses_each(stream, 'measured_throughput_mbps', (*NOT_NUMBERS, 0, 0.0, -1, 0.0009))

    def test_the_throughput_limits(self):
        self.keeps_limits(stream, 'measured_throughput_mbps', 0.001, 100000, 0.0005)


class PathLossTests(Case):
    def loss(self, distance, band):
        return link(distance_m=distance, band_ghz=band)['fspl_db']

    def test_2_4_ghz_at_1_m(self):
        self.near(self.loss(1, 2.4), friis(1, 2.4))
        self.assertAlmostEqual(self.loss(1, 2.4), 40.0542, places=4)

    def test_5_ghz_at_10_m(self):
        self.near(self.loss(10, 5), friis(10, 5))
        self.assertAlmostEqual(self.loss(10, 5), 66.4294, places=4)

    def test_6_ghz_at_20_m(self):
        self.near(self.loss(20, 6), friis(20, 6))
        self.assertAlmostEqual(self.loss(20, 6), 74.0336, places=4)

    def test_below_1_m_the_exact_formula_is_used(self):
        for distance, band in ((0.5, 5), (0.1, 2.4), (0.999, 6)):
            with self.subTest(distance=distance, band=band):
                self.near(self.loss(distance, band),
                          20 * math.log10(4 * math.pi * distance * band * 1e9 / 299792458))

    def test_the_two_formulas_meet_at_1_m(self):
        for band in BANDS:
            self.assertAlmostEqual(self.loss(1, band), self.loss(0.9999999, band), delta=0.003)

    def test_twice_the_distance_costs_6_db(self):
        self.assertAlmostEqual(self.loss(20, 5) - self.loss(10, 5), 6.0206, places=4)

    def test_ten_times_the_distance_costs_20_db(self):
        self.assertAlmostEqual(self.loss(100, 2.4) - self.loss(10, 2.4), 20, places=5)

    def test_a_higher_band_loses_more(self):
        self.assertLess(self.loss(10, 2.4), self.loss(10, 5))
        self.assertLess(self.loss(10, 5), self.loss(10, 6))

    def test_the_link_budget(self):
        report = link()
        self.near(report['rssi_dbm'], 25 - friis(10, 5))
        self.near(report['snr_db'], 25 - friis(10, 5) + 92)
        self.assertEqual(report['eirp_dbm'], 23)

    def test_power_and_gains_add_db_for_db(self):
        for name in ('tx_power_dbm', 'tx_gain_dbi', 'rx_gain_dbi'):
            with self.subTest(name=name):
                report = link(**{name: LINK[name] + 6})
                self.near(report['rssi_dbm'], link()['rssi_dbm'] + 6)
                self.near(report['snr_db'], link()['snr_db'] + 6)

    def test_the_receiving_antenna_is_not_radiated_power(self):
        self.assertEqual(link(rx_gain_dbi=9)['eirp_dbm'], 23)
        self.assertEqual(link(tx_gain_dbi=-2)['eirp_dbm'], 18)


class ObstacleTests(Case):
    def test_every_type_and_band(self):
        for kind, losses in OBSTACLES.items():
            for band, loss in zip(BANDS, losses):
                with self.subTest(kind=kind, band=band):
                    clear, report = link(band_ghz=band), link(band_ghz=band, obstacles=[kind])
                    self.assertEqual(report['obstacle_loss_db'], loss)
                    self.near(report['rssi_dbm'], clear['rssi_dbm'] - loss)

    def test_the_types_are_these(self):
        self.assertEqual(set(na.OBSTACLE_LOSS_DB), set(OBSTACLES))

    def test_a_higher_band_never_loses_less(self):
        for kind in OBSTACLES:
            losses = [link(band_ghz=band, obstacles=[kind])['obstacle_loss_db'] for band in BANDS]
            self.assertEqual(losses, sorted(losses))

    def test_concrete_block(self):
        self.assertEqual([link(band_ghz=band, obstacles=['concrete_cmu'])['obstacle_loss_db'] for band in BANDS],
                         [12, 18, 20])

    def test_a_metal_garage_door(self):
        self.assertEqual([link(band_ghz=band, obstacles=['metal_garage_door'])['obstacle_loss_db'] for band in BANDS],
                         [20, 26, 28])

    def test_a_metal_door_turns_a_good_link_into_a_warning(self):
        self.assertEqual(link()['status'], 'pass')
        self.assertEqual(link(obstacles=['metal_garage_door'])['status'], 'warn')

    def test_no_obstacles(self):
        for payload in (LINK, without(LINK, 'obstacles'), {**LINK, 'obstacles': None}, {**LINK, 'obstacles': {}}):
            report = na.evaluate_wifi_link(payload)
            self.assertEqual((report['obstacle_loss_db'], report['obstacle_breakdown'],
                              report['inputs']['obstacles']), (0, [], []))

    def test_counts(self):
        report = link(obstacles=[{'type': 'drywall', 'count': 3}, {'type': 'brick', 'count': 2}])
        self.assertEqual(report['obstacle_loss_db'], 3 * 4 + 2 * 12)
        self.assertEqual(report['obstacle_breakdown'],
                         [{'type': 'drywall', 'count': 3, 'loss_each_db': 4, 'loss_db': 12},
                          {'type': 'brick', 'count': 2, 'loss_each_db': 12, 'loss_db': 24}])

    def test_the_count_defaults_to_one(self):
        self.assertEqual(link(obstacles=[{'type': 'brick'}]), link(obstacles=['brick']))
        self.assertEqual(link(obstacles=[{'type': 'brick', 'count': None}]), link(obstacles=['brick']))

    def test_all_forms_give_the_same_result(self):
        expected = link(obstacles={'drywall': 2, 'brick': 1})
        for form in (['drywall', 'brick', 'drywall'], ('brick', 'drywall', 'drywall'),
                     [{'type': 'brick'}, {'type': 'drywall', 'count': 2}],
                     ['drywall', {'type': 'drywall'}, {'type': 'brick', 'count': 1}], {'brick': 1, 'drywall': 2}):
            with self.subTest(form=form):
                self.assertEqual(link(obstacles=form), expected)

    def test_unknown_types(self):
        self.refused(link, obstacles=['steel'])
        self.refused(link, obstacles=[{'type': 'steel'}])
        self.refused(link, obstacles={'steel': 1}, code='unknown_field')

    def test_bad_entries(self):
        for bad in ([1], [None], [True], [['drywall']], [''], ['Drywall'], 'drywall', 5, True, NAN):
            with self.subTest(bad=bad):
                self.refused(link, obstacles=bad)
        self.refused(link, obstacles=[{'count': 1}], code='missing_field')
        self.refused(link, obstacles=[{'type': 'brick', 'loss': 1}], code='unknown_field')

    def test_bad_counts(self):
        for count in (*NOT_COUNTS, 65):
            with self.subTest(count=repr(count)[:40]):
                code = 'too_large' if type(count) is int and count.bit_length() > 64 else 'invalid_argument'
                self.refused(link, obstacles={'brick': count}, code=code)
                self.refused(link, obstacles=[{'type': 'brick', 'count': count}], code=code)

    def test_the_limit_holds_for_the_total(self):
        self.assertEqual(link(obstacles=['drywall'] * 64)['obstacle_loss_db'], 256)
        self.refused(link, obstacles=['drywall'] * 65)


class LinkJudgementTests(Case):
    def test_rssi_of_exactly_minus_65_passes(self):
        report = link_at(-65, 27)
        self.assertEqual((report['rssi_dbm'], report['status']), (-65, 'pass'))

    def test_rssi_just_below_minus_65_warns(self):
        report = link_at(-65.0001, 27)
        self.assertEqual((status(report, 'rssi'), status(report, 'snr'), report['ok']), ('warn', 'pass', True))
        self.assertIn('-65.01 dBm', report['warnings'][0])

    def test_rssi_of_exactly_minus_75_warns(self):
        report = link_at(-75, 27)
        self.assertEqual((report['rssi_dbm'], report['status']), (-75, 'warn'))

    def test_rssi_just_below_minus_75_fails(self):
        report = link_at(-75.0001, 27)
        self.assertEqual((status(report, 'rssi'), status(report, 'snr'), report['ok']), ('fail', 'pass', False))

    def test_snr_of_exactly_25_passes(self):
        report = link_at(-60, 25)
        self.assertEqual((report['snr_db'], report['status']), (25, 'pass'))

    def test_snr_just_below_25_warns(self):
        report = link_at(-60, 24.9999)
        self.assertEqual((status(report, 'rssi'), status(report, 'snr')), ('pass', 'warn'))
        self.assertIn('24.99 dB', report['warnings'][0])

    def test_snr_of_exactly_18_warns(self):
        report = link_at(-60, 18)
        self.assertEqual((report['snr_db'], report['status']), (18, 'warn'))

    def test_snr_just_below_18_fails(self):
        report = link_at(-60, 17.9999)
        self.assertEqual((status(report, 'rssi'), status(report, 'snr'), report['ok']), ('pass', 'fail', False))

    def test_a_strong_signal_does_not_make_up_for_noise(self):
        self.assertEqual(link(noise_floor_dbm=-50)['status'], 'fail')

    def test_the_noise_floor_lowers_the_snr_only(self):
        report = link(noise_floor_dbm=-82)
        self.assertEqual(report['rssi_dbm'], link()['rssi_dbm'])
        self.near(report['snr_db'], link()['snr_db'] - 10)

    def test_shop_emi_adds_10_db_of_noise(self):
        report = link(shop_emi_risk=True)
        self.assertEqual((report['emi_noise_penalty_db'], report['effective_noise_floor_dbm']), (10, -82))
        self.assertEqual(report['rssi_dbm'], link()['rssi_dbm'])
        self.near(report['snr_db'], link()['snr_db'] - 10)
        self.assertIn('welder', ' '.join(report['recommendations']))

    def test_no_emi_adds_nothing(self):
        self.assertEqual((link()['emi_noise_penalty_db'], link()['effective_noise_floor_dbm']), (0, -92))

    def test_shop_emi_can_decide(self):
        self.assertEqual([link_at(-60, 27, shop_emi_risk=emi)['status'] for emi in (False, True)], ['pass', 'fail'])

    def test_bluetooth_warns_at_2_4_ghz(self):
        report = link(band_ghz=2.4, bluetooth_coexistence=True)
        self.assertEqual((report['status'], status(report, 'bluetooth_coexistence'), len(report['warnings'])),
                         ('warn', 'warn', 1))

    def test_bluetooth_does_not_matter_at_5_and_6_ghz(self):
        for band in (5, 6):
            self.assertEqual(link(band_ghz=band, bluetooth_coexistence=True)['status'], 'pass')

    def test_2_4_ghz_without_bluetooth_passes(self):
        self.assertEqual(link(band_ghz=2.4)['status'], 'pass')

    def test_bluetooth_does_not_hide_a_failure(self):
        report = link(band_ghz=2.4, bluetooth_coexistence=True, noise_floor_dbm=-40)
        self.assertEqual((report['status'], len(report['warnings'])), ('fail', 1))

    def test_the_limits_are_reported(self):
        report = link()
        self.assertEqual([report[name] for name in ('minimum_rssi_dbm', 'target_rssi_dbm', 'minimum_snr_db',
                                                    'target_snr_db')], [-75, -65, 18, 25])

    def test_a_failure_advises_a_wire(self):
        self.assertIn('wired Ethernet', link_at(-80, 30)['recommendations'][0])


class LinkInputTests(Case):
    def test_defaults(self):
        report = na.evaluate_wifi_link({'band_ghz': 5, 'distance_m': 10})
        self.assertEqual(report, link())
        self.assertEqual(report['inputs'], LINK)

    def test_missing_fields(self):
        self.missing(na.evaluate_wifi_link, LINK, ('band_ghz', 'distance_m'))

    def test_bad_band(self):
        self.refuses_each(link, 'band_ghz', (*NOT_NUMBERS, 0, -5, 2.5, 5.8, 2400, '5'))

    def test_a_whole_band_becomes_a_float(self):
        for band in (5, 6):
            self.assertIs(type(link(band_ghz=band)['inputs']['band_ghz']), float)

    def test_bad_numbers(self):
        for name in WIFI_LIMITS:
            self.refuses_each(link, name, NOT_NUMBERS)

    def test_the_limits(self):
        for name, (low, high) in WIFI_LIMITS.items():
            self.keeps_limits(link, name, low, high, 0.0005)

    def test_distance_must_be_above_zero(self):
        self.refuses_each(link, 'distance_m', (0, 0.0, -0.0, -1))

    def test_bad_flags(self):
        for name in ('bluetooth_coexistence', 'shop_emi_risk'):
            self.refuses_each(link, name, NOT_FLAGS)


class BufferTests(Case):
    def quiet(self, **changes):
        return buffer(**{'rtt_ms': 0, 'jitter_p99_ms': 0, **changes})

    def test_the_floor_of_synchronized_rooms(self):
        report = self.quiet()
        self.assertEqual((report['buffer_floor_ms'], report['min_safe_buffer_ms'], report['network_need_ms']),
                         (60, 60, 0))

    def test_the_floor_of_a_single_room(self):
        report = self.quiet(multi_room_sync=False)
        self.assertEqual((report['buffer_floor_ms'], report['min_safe_buffer_ms']), (30, 30))

    def test_the_network_term(self):
        report = buffer()                   # 4 * 20 + 2 * 5
        self.assertEqual((report['network_need_ms'], report['min_safe_buffer_ms']), (90, 90))

    def test_jitter_counts_four_times_and_rtt_twice(self):
        self.assertEqual(buffer(jitter_p99_ms=21)['network_need_ms'], 94)
        self.assertEqual(buffer(rtt_ms=6)['network_need_ms'], 92)

    def test_the_larger_of_floor_and_network_decides(self):
        for jitter, expected in ((12, 60), (12.5, 60), (13, 62)):  # 4 * jitter + 10
            with self.subTest(jitter=jitter):
                self.assertEqual(buffer(jitter_p99_ms=jitter)['min_safe_buffer_ms'], expected)

    def test_the_same_network_with_and_without_sync(self):
        self.assertEqual([buffer(jitter_p99_ms=10, multi_room_sync=sync)['min_safe_buffer_ms']
                          for sync in (True, False)], [60, 50])

    def test_the_allowance_starts_at_half_a_percent(self):
        for loss, allowance in ((0, 0), (0.4999, 0), (0.5, 40), (1.9, 40), (50, 40)):
            with self.subTest(loss=loss):
                report = buffer(packet_loss_pct=loss)
                self.assertEqual((report['loss_allowance_ms'], report['min_safe_buffer_ms']),
                                 (allowance, 90 + allowance))

    def test_the_allowance_is_not_added_to_the_floor(self):
        self.assertEqual(self.quiet(packet_loss_pct=1)['min_safe_buffer_ms'], 60)

    def test_a_headroom_of_exactly_1_warns(self):
        report = buffer(configured_buffer_ms=90)
        self.assertEqual((report['headroom_ratio'], report['status']), (1, 'warn'))

    def test_just_below_the_minimum_fails(self):
        for configured in (89.999, 89.99999999):
            with self.subTest(configured=configured):
                report = buffer(configured_buffer_ms=configured)
                self.assertEqual((report['status'], report['ok']), ('fail', False))

    def test_a_headroom_of_exactly_1_35_passes(self):
        report = buffer(configured_buffer_ms=121.5)
        self.assertEqual((report['headroom_ratio'], report['status']), (1.35, 'pass'))

    def test_a_headroom_just_below_1_35_warns(self):
        report = buffer(configured_buffer_ms=121.499)
        self.assertEqual((report['status'], report['ok']), ('warn', True))
        self.assertIn('1.34 times', report['warnings'][0])

    def test_the_headroom(self):
        self.near(buffer()['headroom_ratio'], 150 / 90)
        self.assertEqual(buffer()['target_headroom_ratio'], 1.35)

    def test_the_recommended_buffer_passes(self):
        for changes, expected in (({}, 122), ({'jitter_p99_ms': 0}, 81), ({'packet_loss_pct': 0.5}, 176)):
            with self.subTest(changes=changes):
                self.assertEqual(buffer(**changes)['recommended_buffer_ms'], expected)
                self.assertEqual(status(buffer(**changes, configured_buffer_ms=expected), 'buffer_size'), 'pass')

    def test_frames(self):
        for rate, configured, minimum in ((48000, 7200, 4320), (44100, 6615, 3969), (192000, 28800, 17280)):
            with self.subTest(rate=rate):
                report = buffer(sample_rate_hz=rate)
                self.assertEqual((report['configured_buffer_frames'], report['min_safe_buffer_frames']),
                                 (configured, minimum))

    def test_fractions_of_a_frame(self):
        self.near(buffer(sample_rate_hz=44100, configured_buffer_ms=100.5)['configured_buffer_frames'], 4432.05)

    def test_the_loss_limits(self):
        for loss, expected in ((0, 'pass'), (0.4999, 'pass'), (0.5, 'warn'), (1.9999, 'warn'), (2, 'fail'),
                               (100, 'fail')):
            with self.subTest(loss=loss):
                report = buffer(packet_loss_pct=loss, configured_buffer_ms=1000)
                self.assertEqual((status(report, 'packet_loss'), report['status']), (expected, expected))
                self.assertEqual(status(report, 'buffer_size'), 'pass')

    def test_no_buffer_makes_up_for_a_high_loss(self):
        report = buffer(packet_loss_pct=2, configured_buffer_ms=100000)
        self.assertEqual((report['status'], report['ok']), ('fail', False))

    def test_a_small_buffer_and_a_high_loss_are_both_reported(self):
        self.assertEqual(len(buffer(packet_loss_pct=5, configured_buffer_ms=10)['violations']), 2)


class BufferInputTests(Case):
    def test_defaults(self):
        report = na.evaluate_jitter_buffer(without(BUFFER, 'multi_room_sync', 'sample_rate_hz'))
        self.assertEqual(report, buffer())
        self.assertEqual(report['inputs'], BUFFER)

    def test_missing_fields(self):
        self.missing(na.evaluate_jitter_buffer, BUFFER, BUFFER_LIMITS)

    def test_bad_numbers(self):
        for name in BUFFER_LIMITS:
            self.refuses_each(buffer, name, (*NOT_NUMBERS, -1, -0.001))

    def test_the_limits(self):
        for name, (low, high) in BUFFER_LIMITS.items():
            self.keeps_limits(buffer, name, low, high, 0.0005)

    def test_the_buffer_must_be_above_zero(self):
        self.refuses_each(buffer, 'configured_buffer_ms', (0, 0.0, -0.0))

    def test_bad_sync_flag(self):
        self.refuses_each(buffer, 'multi_room_sync', NOT_FLAGS)

    def test_bad_sample_rate(self):
        self.refuses_each(buffer, 'sample_rate_hz', (*NOT_COUNTS, 44099, 192001, 48000.0))


class PayloadTests(Case):
    def test_not_a_dict(self):
        for name in FUNCTIONS:
            for bad in (None, [], [1], 'text', 1, 1.5, True, ()):
                with self.subTest(name=name, bad=bad):
                    self.refused(getattr(na, name), bad)

    def test_an_empty_payload(self):
        for name in FUNCTIONS:
            self.refused(getattr(na, name), {}, code='missing_field')

    def test_unknown_fields(self):
        for name, payload in FUNCTIONS.items():
            for field in ('volume', 'Codec', 'distance', ''):
                with self.subTest(name=name, field=field):
                    self.refused(getattr(na, name), {**payload, field: None}, code='unknown_field')

    def test_field_names_that_are_no_short_text(self):
        for name, payload in FUNCTIONS.items():
            for field in (1, None, ('a',), 'x' * 65, 'a\nb'):
                with self.subTest(name=name, field=field):
                    self.refused(getattr(na, name), {**payload, field: 1})

    def test_too_large(self):
        deep = []
        for _ in range(20):
            deep = [deep]
        for name, payload in FUNCTIONS.items():
            for bad in ([0] * 1001, 'x' * 10001, 1 << 65, deep):
                with self.subTest(name=name, bad=repr(bad)[:20]):
                    self.refused(getattr(na, name), {**payload, 'extra': bad}, code='too_large')

    def test_the_error(self):
        with self.assertRaises(ValueError) as caught:
            na.plan_stream_bandwidth({})
        self.assertEqual(na.error_payload(caught.exception),
                         {'code': 'missing_field', 'message': 'payload.codec: is required'})


class ReportTests(Case):
    def test_the_status_of_every_plan(self):
        self.assertEqual(tuple(plan(index)[2]['status'] for index in range(len(PLANS))), STATUSES)

    def test_nothing_is_ever_applied(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            for report in (result, audit(function, payload, result), audit(function, payload, None)):
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)

    def test_ready_for_json(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            for report in (result, audit(function, payload, result)):
                self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_the_same_input_gives_the_same_result(self):
        for index in range(len(PLANS)):
            self.assertEqual(json.dumps(plan(index)), json.dumps(plan(index)))

    def test_the_reported_inputs_give_the_same_result(self):
        for index in range(len(PLANS)):
            function, _, result = plan(index)
            self.assertEqual(getattr(na, function)(result['inputs']), result)

    def test_the_input_is_not_changed(self):
        for function, payload in PLANS:
            before = copy.deepcopy(payload)
            getattr(na, function)(payload)
            self.assertEqual(payload, before)

    def test_a_changed_result_does_not_leak_into_the_next(self):
        report = link(obstacles=['brick'])
        report['inputs']['obstacles'].clear()
        report['obstacle_breakdown'][0]['loss_each_db'] = 0
        self.assertEqual(link(obstacles=['brick'])['obstacle_loss_db'], 12)

    def test_ok_status_and_messages_agree(self):
        for index in range(len(PLANS)):
            report = plan(index)[2]
            self.assertIs(report['ok'], report['status'] != 'fail')
            self.assertEqual(bool(report['violations']), report['status'] == 'fail')
            for level, name in (('fail', 'violations'), ('warn', 'warnings')):
                self.assertEqual([item['message'] for item in report['checks'] if item['status'] == level],
                                 report[name])

    def test_kinds_and_check_names(self):
        for index, kind, names in ((0, 'stream_bandwidth', ['utilization']),
                                   (3, 'wifi_link', ['rssi', 'snr', 'bluetooth_coexistence']),
                                   (6, 'jitter_buffer', ['packet_loss', 'buffer_size'])):
            report = plan(index)[2]
            self.assertEqual((report['schema_version'], report['kind']), (1, kind))
            self.assertEqual([item['name'] for item in report['checks']], names)

    def test_every_trouble_has_advice(self):
        for index in range(len(PLANS)):
            report = plan(index)[2]
            if report['status'] != 'pass':
                self.assertTrue(report['recommendations'])

    def test_the_safety_note(self):
        self.assertIn('Read-only', link()['safety_note'])


class AuditTests(Case):
    def test_genuine_results_are_accepted(self):
        for index, expected in enumerate(STATUSES):
            with self.subTest(index=index):
                report = audit(*plan(index))
                self.assertTrue(report['ok'])
                self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)
                self.assertEqual((report['kind'], report['audited_function'], report['recomputed_status']),
                                 ('audit', PLANS[index][0], expected))
                self.assertIs(report['recomputed_ok'], expected != 'fail')
                self.assertEqual(report['status'], 'pass' if expected == 'pass' else 'warn')

    def test_an_honest_failure_is_a_stated_risk(self):
        report = audit(*plan(8))
        self.assertEqual((report['ok'], report['recomputed_ok'], report['errors']), (True, False, []))
        self.assertTrue(report['warnings'][0].startswith('Stated risk: The packet loss is 3 %'))

    def test_a_result_that_went_through_json(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            self.assertTrue(audit(function, json.loads(json.dumps(payload)), json.loads(json.dumps(result)))['ok'])

    def test_whole_numbers_may_lose_their_point(self):
        function, payload, result = plan(6)
        self.assertTrue(audit(function, payload, {**result, 'buffer_floor_ms': 60})['ok'])

    def test_every_changed_value_is_found(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            for path, value in list(spots(result)):
                with self.subTest(index=index, path=path):
                    changed = copy.deepcopy(result)
                    put(changed, path, altered(value))
                    self.assertFalse(audit(function, payload, changed)['ok'])

    def test_every_missing_value_is_found(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            for path, _ in list(spots(result)):
                with self.subTest(index=index, path=path):
                    changed = copy.deepcopy(result)
                    remove(changed, path)
                    self.assertFalse(audit(function, payload, changed)['ok'])

    def test_nan_infinity_and_wrong_types_anywhere(self):
        for index in (0, 5, 8):
            function, payload, result = plan(index)
            for path, _ in list(spots(result)):
                for bad in (NAN, INF, -INF, object()):
                    with self.subTest(index=index, path=path, bad=bad):
                        changed = copy.deepcopy(result)
                        put(changed, path, bad)
                        self.assertFalse(audit(function, payload, changed)['ok'])

    def test_a_boolean_is_no_number(self):
        function, payload, result = plan(6)
        self.assertFalse(audit(function, payload, {**result, 'schema_version': True})['ok'])
        self.assertFalse(audit(function, payload, {**result, 'loss_allowance_ms': False})['ok'])
        payload['configured_buffer_ms'] = 90
        result = na.evaluate_jitter_buffer(payload)
        self.assertEqual(result['headroom_ratio'], 1)
        self.assertTrue(audit(function, payload, result)['ok'])
        self.assertFalse(audit(function, payload, {**result, 'headroom_ratio': True})['ok'])

    def test_a_number_is_no_boolean(self):
        function, payload, result = plan(0)
        self.assertFalse(audit(function, payload, {**result, 'ok': 1})['ok'])
        self.assertFalse(audit(function, payload, {**result, 'half_duplex': 1})['ok'])

    def test_extra_fields(self):
        function, payload, result = plan(5)
        self.assertFalse(audit(function, payload, {**result, 'note': 'fine'})['ok'])
        for path in (('inputs',), ('checks', 0), ('obstacle_breakdown', 0)):
            with self.subTest(path=path):
                changed = copy.deepcopy(result)
                put(changed, (*path, 'note'), 'fine')
                self.assertFalse(audit(function, payload, changed)['ok'])

    def test_the_check_that_finds_it(self):
        function, payload, result = plan(3)
        for name, field in (('structure', 'kind'), ('read_only', 'applied'), ('figures', 'rssi_dbm'),
                            ('verdict', 'status')):
            report = audit(function, payload, {**result, field: altered(result[field])})
            self.assertEqual([item['name'] for item in report['checks'] if item['status'] == 'fail'], [name])

    def test_a_small_difference_in_a_figure(self):
        function, payload, result = plan(0)
        result['utilization_pct'] += 1e-6
        self.assertFalse(audit(function, payload, result)['ok'])

    def test_a_failure_dressed_up_as_a_pass(self):
        function, payload, result = plan(2)
        report = audit(function, payload, {**result, 'ok': True, 'status': 'pass', 'violations': []})
        self.assertEqual((report['ok'], report['recomputed_status'], len(report['errors'])), (False, 'fail', 3))

    def test_the_flags_must_be_false(self):
        function, payload, result = plan(0)
        for flag in ('applied', 'live_sound_changed'):
            for bad in (True, 'false', '', 0, 0.0, None, [], {}, NAN):
                with self.subTest(flag=flag, bad=bad):
                    self.assertEqual(status(audit(function, payload, {**result, flag: bad}), 'read_only'), 'fail')

    def test_a_missing_flag(self):
        function, payload, result = plan(0)
        for flag in ('applied', 'live_sound_changed'):
            self.assertEqual(status(audit(function, payload, without(result, flag)), 'read_only'), 'fail')

    def test_a_hidden_flag(self):
        function, payload, result = plan(0)
        result['checks'][0]['applied'] = True
        self.assertEqual(status(audit(function, payload, result), 'read_only'), 'fail')

    def test_the_flags_are_checked_even_if_the_inputs_are_refused(self):
        report = audit('unknown', {}, {**plan(0)[2], 'applied': True})
        self.assertEqual([item['status'] for item in report['checks']], ['fail', 'fail', 'skipped', 'skipped'])

    def test_mismatched_function_or_payload(self):
        for one in range(len(PLANS)):
            for two in range(len(PLANS)):
                if one != two:
                    self.assertFalse(audit(*plan(one)[:2], plan(two)[2])['ok'])

    def test_unknown_function(self):
        for bad in ('', 'audit_network_audio_plan', 'error_payload', '__import__', None, 1, True, [], {}):
            with self.subTest(bad=bad):
                report = audit(bad, STREAM, stream())
                self.assertEqual((report['ok'], report['audited_function'], report['recomputed_ok']),
                                 (False, None, None))

    def test_bad_inputs_object(self):
        good = {'function': 'plan_stream_bandwidth', 'payload': STREAM}
        self.assertTrue(na.audit_network_audio_plan(good, stream())['ok'])
        for bad in ({}, without(good, 'function'), without(good, 'payload'), {**good, 'extra': 1},
                    {**good, 'payload': [STREAM]}, [good], 'plan_stream_bandwidth', None):
            with self.subTest(bad=bad):
                self.assertFalse(na.audit_network_audio_plan(bad, stream())['ok'])

    def test_an_invalid_payload(self):
        for changes in ({'zone_count': 0}, {'zone_count': True}, {'measured_throughput_mbps': NAN},
                        {'codec': 'mp3'}, {'extra': 1}, {'sample_rate_hz': INF}):
            with self.subTest(changes=changes):
                report = audit('plan_stream_bandwidth', {**STREAM, **changes}, stream())
                self.assertEqual((report['ok'], report['recomputed_status']), (False, None))
                self.assertEqual(status(report, 'structure'), 'fail')

    def test_junk_never_raises(self):
        for one in JUNK:
            for two in JUNK:
                try:
                    reports = [na.audit_network_audio_plan(one, two), audit('evaluate_wifi_link', one, two),
                               na.audit_network_audio_plan(one, link()), audit('evaluate_wifi_link', LINK, two)]
                except Exception as error:
                    self.fail(f'raised {error!r} for {one!r} and {two!r}')
                for report in reports:
                    self.assertEqual((report['ok'], report['status']), (False, 'fail'))
                    json.dumps(report, allow_nan=False)

    def test_cyclic_deep_and_oversized(self):
        cycle, ring, deep = {}, [], []
        cycle['checks'] = cycle
        ring.append(ring)
        for _ in range(5000):
            deep = [deep]
        for bad in (cycle, ring, deep, [0] * 50000, 'x' * 600000, ['x' * 10000] * 200, 1 << 5000):
            with self.subTest(bad=type(bad)):
                self.assertFalse(audit('evaluate_wifi_link', LINK, {**link(), 'checks': bad})['ok'])
                self.assertFalse(audit('evaluate_wifi_link', bad, link())['ok'])
                self.assertFalse(na.audit_network_audio_plan(bad, bad)['ok'])

    def test_an_unexpected_error_fails_closed(self):
        with mock.patch.dict(na._FUNCTIONS, {'evaluate_wifi_link': mock.Mock(side_effect=RuntimeError('secret'))}):
            report = audit('evaluate_wifi_link', LINK, link())
        self.assertFalse(report['ok'])
        self.assertIn('RuntimeError', report['errors'][0])
        self.assertNotIn('secret', json.dumps(report))

    def test_a_long_list_of_differences_is_cut(self):
        function, payload, result = plan(0)
        for name in ('pcm_kbps', 'encoded_kbps_per_stream', 'wire_kbps_per_stream', 'aggregate_mbps',
                     'usable_throughput_mbps', 'utilization_pct', 'headroom_mbps'):
            result[name] += 1
        report = audit(function, payload, result)
        self.assertEqual((len(report['errors']), report['errors'][-1]), (6, '2 more of this kind.'))

    def test_errors_equal_violations(self):
        function, payload, result = plan(0)
        report = audit(function, payload, {**result, 'status': 'warn'})
        self.assertTrue(report['errors'])
        self.assertEqual(report['errors'], report['violations'])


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
            for index in range(len(PLANS)):
                self.assertTrue(audit(*plan(index))['ok'])
        for used in (opened, connected, started):
            used.assert_not_called()


class DocumentationTests(Case):
    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.exists() else ''

    def section(self, title):
        return self.TEXT.split(f'\n## {title}\n')[1].split('\n## ')[0].splitlines()

    def test_the_page_exists(self):
        self.assertTrue(self.TEXT.startswith('# Network audio advisor\n'))

    def test_the_examples_print_what_the_page_shows(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), 5)
        self.assertEqual(self.TEXT.count('```python'), 5)
        for code, expected in examples:
            with self.subTest(code=code[:200]):
                printed = io.StringIO()
                with contextlib.redirect_stdout(printed):
                    exec(compile(code, str(PAGE), 'exec'), {})
                self.assertEqual(printed.getvalue(), expected)

    def test_every_public_function_with_its_signature(self):
        public = {node.name for node in PurityTests.TREE.body
                  if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_')}
        functions = {*na._FUNCTIONS, 'audit_network_audio_plan', 'error_payload'}
        self.assertEqual(public, {*functions, 'NetworkAudioAdvisorError'})
        for name in functions:
            with self.subTest(name=name):
                self.assertIn(f'`{name}{inspect.signature(getattr(na, name))}`', self.TEXT)

    def test_the_read_only_statement_and_the_formulas(self):
        for text in ('It is read-only', '"applied": false', '"live_sound_changed": false', 'There is no command',
                     '- 27.55', '* 1.08', '4 * p99 jitter + 2 * round trip'):
            with self.subTest(text=text):
                self.assertIn(text, self.TEXT)

    def test_the_limits(self):
        for title, limits in (('Bandwidth input', STREAM_LIMITS), ('Wi-Fi input', WIFI_LIMITS),
                              ('Buffer input', {**BUFFER_LIMITS, 'sample_rate_hz': (44100, 192000)})):
            for name, (low, high) in limits.items():
                with self.subTest(title=title, name=name):
                    rows = [row for row in self.section(title)
                            if row.startswith('| ') and f'`{name}`' in row.split('|')[1]]
                    self.assertEqual(len(rows), 1)
                    self.assertIn(f'{low} to {high}', rows[0])

    def test_the_throughput_table(self):
        for name, practical in THROUGHPUT.items():
            usable = practical // 2 if name in WIFI else practical
            self.assertIn(f'| `{name}` | {practical} | {usable} |', self.TEXT)

    def test_the_obstacle_table(self):
        for name, losses in OBSTACLES.items():
            self.assertIn(f'| `{name}` | {losses[0]} | {losses[1]} | {losses[2]} |', self.TEXT)

    def test_every_name_is_described(self):
        names = {'pass', 'warn', 'fail', 'skipped', 'invalid_argument', 'unknown_field', 'missing_field', 'too_large',
                 'NetworkAudioAdvisorError', 'measured', 'lookup', *CODECS}
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            for report in (result, audit(function, payload, result)):
                names |= {report['kind'], *payload, *(item['name'] for item in report['checks'])}
                names |= {key for path, _ in spots(report) for key in path if isinstance(key, str)}
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', self.TEXT)

    def test_links_point_to_existing_targets(self):
        def anchors(text):
            return {re.sub(r'[^\w -]', '', line.lstrip('# ').lower()).replace(' ', '-')
                    for line in text.splitlines() if line.startswith('#')}
        targets = re.findall(r'\]\(([^)]+)\)', self.TEXT)
        self.assertTrue(targets)
        for target in targets:
            with self.subTest(target=target):
                name, _, anchor = target.partition('#')
                path = PAGE.parent / name if name else PAGE
                self.assertTrue(path.is_file())
                if anchor:
                    self.assertIn(anchor, anchors(path.read_text(encoding='utf-8')))

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'network_audio_advisor.py'"), 1)


if __name__ == '__main__':
    unittest.main()
