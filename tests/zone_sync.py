"""Zone latency, the group plan, doorway bleed, the calibration, the audit and the command.

Standard library only. No device, sound or network.
"""
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import random
import re
import tempfile
import unittest

from garage_audio import cli
from garage_audio import zone_sync as zs

NAN, INF = math.nan, math.inf
BAD_NUMBERS = (NAN, INF, -INF, True, '60', [60], {}, 10 ** 400)
# The sum of each preset at 48 kHz, worked out by hand: jitter + buffer + 1024 / 48 + DAC.
PRESET_TOTALS = {'snapcast_local': 410 + 64 / 3, 'airplay2': 515 + 64 / 3, 'spotify_connect': 320 + 64 / 3,
                 'usb_dac_direct': 3 + 64 / 3, 'bluetooth_sbc': 190 + 64 / 3}
# Written in pieces, so that this file does not match its own patterns.
HOST_SPECIFIC = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/d' r'ev/|/ho' r'me/|/Use' r'rs/|\.ts\.n' r'et|\.loc' r'al\b')


def zone(name, latency_ms=0.0, **fields):
    """A zone whose latency is exactly ``latency_ms``, unless ``fields`` add to it."""
    return {'zone_id': name, 'network_jitter_ms': latency_ms, **fields}


def by_id(report):
    return {entry['zone_id']: entry for entry in report['zones']}


class Case(unittest.TestCase):
    def near(self, value, expected, delta=2e-6):
        self.assertAlmostEqual(value, expected, delta=delta)

    def refused(self, function, *args, code='invalid_argument', **options):
        with self.assertRaises(zs.ZoneSyncError) as caught:
            function(*args, **options)
        self.assertEqual(caught.exception.code, code)
        return str(caught.exception)

    def assert_safe_delays(self, report):
        """What must hold for every plan and every calibration."""
        self.assertIs(report['applied'], False)
        self.assertEqual(report['max_gain_db'], 0.0)
        delays = [entry['compensation_delay_ms'] for entry in report['zones']]
        self.assertEqual(min(delays), 0.0)
        self.assertLessEqual(max(delays), zs.MAX_DELAY_MS)
        self.assertEqual((report['min_compensation_delay_ms'], report['max_compensation_delay_ms']),
                         (0.0, max(delays)))
        self.assertEqual([entry['zone_id'] for entry in report['zones'] if entry['is_anchor']],
                         [report['anchor_zone_id']])
        self.assertEqual(by_id(report)[report['anchor_zone_id']]['compensation_delay_ms'], 0.0)
        for entry in report['zones']:
            rate, samples = entry['sample_rate_hz'], entry['compensation_samples']
            self.assertIs(type(samples), int)
            self.assertEqual(samples, round(entry['compensation_delay_ms'] * rate / 1000))
            self.near(entry['effective_delay_ms'], samples / rate * 1000)
            self.near(entry['residual_error_ms'], entry['effective_delay_ms'] - entry['compensation_delay_ms'])
            self.assertEqual(entry['abs_residual_error_ms'], abs(entry['residual_error_ms']))
            self.assertLessEqual(entry['abs_residual_error_ms'], 500 / rate + 1e-6)  # half a sample
            for name in ('camilladsp_preview', 'snapcast_preview'):
                self.assertIs(entry[name]['applied'], False)
                self.assertEqual(entry[name]['max_gain_db'], 0.0)
        self.assertTrue(report['safety']['ok'], report['safety'])
        self.assertTrue(zs.audit_zone_sync_plan(report)['passed'])


class Latency(Case):
    def test_presets(self):
        self.assertEqual(set(zs.TRANSPORT_PRESETS), set(PRESET_TOTALS))
        for name, total in PRESET_TOTALS.items():
            with self.subTest(name):
                preset, result = zs.TRANSPORT_PRESETS[name], zs.compute_zone_latency_ms({'preset': name})
                self.near(result['total_latency_ms'], total)
                self.assertEqual((result['preset'], result['sample_rate_hz']), (name, 48000))
                for field in ('network_jitter_ms', 'snapcast_buffer_ms', 'dac_latency_ms'):
                    self.assertEqual(result['breakdown'][field], preset[field])
                self.near(result['breakdown']['camilladsp_chunk_ms'], 1024 / 48)

    def test_every_field_wins_over_the_preset(self):
        for field, value, part, expected in (
                ('network_jitter_ms', 7, 'network_jitter_ms', 7), ('snapcast_buffer_ms', 0, 'snapcast_buffer_ms', 0),
                ('dac_latency_ms', 1.5, 'dac_latency_ms', 1.5), ('chunksize', 480, 'camilladsp_chunk_ms', 10),
                ('camilladsp_chunk_ms', 12.5, 'camilladsp_chunk_ms', 12.5),
                ('fir_taps', 97, 'fir_group_delay_ms', 1), ('acoustic_distance_m', 3.43, 'acoustic_delay_ms', 10)):
            for name in zs.TRANSPORT_PRESETS:
                with self.subTest(field=field, preset=name):
                    base = zs.compute_zone_latency_ms({'preset': name})['breakdown']
                    result = zs.compute_zone_latency_ms({'preset': name, field: value})
                    self.near(result['breakdown'].pop(part), expected)
                    base.pop(part)
                    self.assertEqual(result['breakdown'], base)
                    self.near(result['total_latency_ms'], sum(base.values()) + expected, 1e-5)
        # None counts as not given.
        self.assertEqual(zs.compute_zone_latency_ms({'preset': 'airplay2', 'chunksize': None}),
                         zs.compute_zone_latency_ms({'preset': 'airplay2'}))

    def test_chunk(self):
        for chunk, rate, expected in ((1024, 48000, 21.333333), (441, 44100, 10), (2048, 96000, 21.333333),
                                      (0, 48000, 0), (1, 8000, .125)):
            result = zs.compute_zone_latency_ms({'chunksize': chunk, 'sample_rate_hz': rate})
            self.near(result['breakdown']['camilladsp_chunk_ms'], expected)
            self.near(result['total_latency_ms'], expected)
        both = zs.compute_zone_latency_ms({'chunksize': 1024, 'camilladsp_chunk_ms': 3})
        self.assertEqual(both['total_latency_ms'], 3)

    def test_fir(self):
        for taps, rate, expected in ((0, 48000, 0), (1, 48000, 0), (2, 48000, 1 / 96), (4097, 48000, 128 / 3),
                                     (4097, 96000, 64 / 3), (65536, 44100, 65535 / 88200 * 1000)):
            with self.subTest(taps=taps, rate=rate):
                result = zs.compute_zone_latency_ms({'fir_taps': taps, 'sample_rate_hz': rate})
                self.near(result['breakdown']['fir_group_delay_ms'], expected)
                self.near(result['total_latency_ms'], expected)

    def test_distance(self):
        for metres in (0, .343, 1, 3, 34.3):
            result = zs.compute_zone_latency_ms({'acoustic_distance_m': metres})
            self.near(result['breakdown']['acoustic_delay_ms'], metres / .343)

    def test_defaults(self):
        self.assertEqual(zs.compute_zone_latency_ms({})['total_latency_ms'], 0)
        self.near(zs.compute_zone_latency_ms({'chunksize': 960}, default_sample_rate_hz=96000)['total_latency_ms'], 10)
        self.near(zs.compute_zone_latency_ms({'chunksize': 960, 'sample_rate_hz': 48000},
                                             default_sample_rate_hz=96000)['total_latency_ms'], 20)

    def test_refused(self):
        for field in ('network_jitter_ms', 'snapcast_buffer_ms', 'camilladsp_chunk_ms', 'dac_latency_ms',
                      'acoustic_distance_m', 'chunksize', 'fir_taps', 'sample_rate_hz'):
            for value in (*BAD_NUMBERS, -1, 1e9):
                with self.subTest(field=field, value=str(value)[:20]):
                    self.assertIn(field, self.refused(zs.compute_zone_latency_ms, {field: value}))
        for field in ('chunksize', 'fir_taps'):
            self.refused(zs.compute_zone_latency_ms, {field: 1024.0})
        for rate in (0, 7999, 384001):
            self.refused(zs.compute_zone_latency_ms, {'sample_rate_hz': rate})
            self.refused(zs.compute_zone_latency_ms, {}, default_sample_rate_hz=rate)
        for preset in ('vinyl', '', 5, ['airplay2']):
            self.assertIn('snapcast_local', self.refused(zs.compute_zone_latency_ms, {'preset': preset}))
        for bad in (None, 'kitchen', [], {'zone_id': ''}, {'zone_id': None}, {'latency_ms': 5}, {1: 2}):
            self.refused(zs.compute_zone_latency_ms, bad)


class Plan(Case):
    def test_slowest_zone_is_the_anchor(self):
        plan = zs.plan_zone_sync([zone('a', 10), zone('b', 60), zone('c', 35)])
        self.assert_safe_delays(plan)
        self.assertEqual((plan['anchor_zone_id'], plan['anchor_latency_ms'], plan['zone_count']), ('b', 60, 3))
        self.assertEqual([entry['compensation_delay_ms'] for entry in plan['zones']], [50, 0, 25])
        self.assertEqual([entry['compensation_samples'] for entry in plan['zones']], [2400, 0, 1200])
        self.assertEqual(plan['max_residual_error_ms'], 0)

    def test_2_to_16_zones(self):
        source = random.Random(35)
        for count in range(2, 17):
            zones = [zone(f'zone {index}', source.uniform(0, 900), acoustic_distance_m=source.uniform(0, 20),
                          sample_rate_hz=source.choice((44100, 48000, 96000))) for index in range(count)]
            before = copy.deepcopy(zones)
            with self.subTest(count):
                plan = zs.plan_zone_sync(zones)
                self.assertEqual(zones, before)
                self.assertEqual(plan['zone_count'], count)
                self.assert_safe_delays(plan)
                for entry in plan['zones']:
                    self.near(entry['total_latency_ms'] + entry['compensation_delay_ms'], plan['anchor_latency_ms'],
                              3e-6)
                self.assertEqual(plan, zs.plan_zone_sync(zones))

    def test_ties_go_to_the_first_name(self):
        zones = [zone('c', 50), zone('a', 50), zone('b', 50), zone('0', 10)]
        for order in (zones, zones[::-1], zones[2:] + zones[:2]):
            plan = zs.plan_zone_sync(order)
            self.assertEqual(plan['anchor_zone_id'], 'a')
            self.assert_safe_delays(plan)

    def test_rounding_to_samples(self):
        # 10.01 ms are 480.48 samples at 48 kHz and 80.08 samples at 8 kHz.
        plan = zs.plan_zone_sync([zone('slow', 10.01), zone('fast'), zone('coarse', sample_rate_hz=8000)])
        self.assert_safe_delays(plan)
        fast, coarse = by_id(plan)['fast'], by_id(plan)['coarse']
        self.assertEqual((fast['compensation_samples'], coarse['compensation_samples']), (480, 80))
        self.assertEqual((fast['effective_delay_ms'], coarse['effective_delay_ms']), (10, 10))
        self.near(fast['residual_error_ms'], -.01)
        self.near(plan['max_residual_error_ms'], .01)
        up = by_id(zs.plan_zone_sync([zone('slow', 10.015), zone('fast')]))['fast']  # 480.72 samples
        self.assertEqual(up['compensation_samples'], 481)
        self.near(up['residual_error_ms'], 481 / 48 - 10.015)

    def test_group_latency(self):
        for mode, latency, warned in (('video_lipsync', 150, False), ('video_lipsync', 150.1, True),
                                      ('music', 150.1, False), ('music', 500, False), ('music', 500.1, True),
                                      ('open_doorway', 500, False), ('open_doorway', 500.1, True)):
            with self.subTest(mode=mode, latency=latency):
                plan = zs.plan_zone_sync([zone('a', latency), zone('b', latency - 5)], mode=mode)
                self.assertIs(plan['excessive_group_latency'], warned)
                for warnings in (plan['warnings'], plan['safety']['warnings']):
                    self.assertEqual(any('group latency' in text for text in warnings), warned)
                self.assertTrue(plan['safety']['ok'])
        self.assertEqual(zs.plan_zone_sync([zone('a', 9), zone('b')])['mode'], 'music')

    def test_previews(self):
        plan = zs.plan_zone_sync([zone('slow', 60), zone('fast', 9.6)])
        entry = by_id(plan)['fast']
        self.assertEqual(entry['camilladsp_preview'], {
            'applied': False, 'max_gain_db': 0.0,
            'filters': {'zone_sync_delay': {'type': 'Delay', 'parameters': {
                'delay': 2419, 'unit': 'samples', 'subsample': False}}},
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['zone_sync_delay']}]})
        # Snapcast plays earlier by the latency of a client, so playing later is a negative change.
        self.assertEqual(entry['snapcast_preview'], {
            'applied': False, 'max_gain_db': 0.0, 'added_delay_ms': 50.4, 'client_latency_change_ms': -50})
        self.assertNotIn('"gain', json.dumps(plan))

    def test_delay_limit(self):
        plan = zs.plan_zone_sync([zone('slow', 1000), zone('fast')])
        self.assertEqual(plan['max_compensation_delay_ms'], 1000)
        self.assert_safe_delays(plan)
        self.assertIn('fast', self.refused(zs.plan_zone_sync, [zone('slow', 1000.1), zone('fast')],
                                           code='delay_too_long'))

    def test_demo(self):
        self.assert_safe_delays(zs.plan_zone_sync(zs.demo_zone_sync_zones()))
        zs.demo_zone_sync_zones()[0]['zone_id'] = 'changed'
        self.assertEqual(zs.demo_zone_sync_zones()[0]['zone_id'], 'garage')

    def test_refused(self):
        for zones in (None, 'ab', {}, [], [zone('a')], [zone(str(index)) for index in range(17)], [zone('a'), None],
                      [zone('a'), {}], [zone('a'), zone('')], [zone('a'), zone('  ')], [zone('a'), zone(None)],
                      [zone('a'), zone(5)], [zone('a'), zone('x' * 65)], [zone('a'), zone('b\n')]):
            self.refused(zs.plan_zone_sync, zones)
        self.assertIn('used twice', self.refused(zs.plan_zone_sync, [zone('a'), zone('b'), zone('a')]))
        for value in (*BAD_NUMBERS, -1):
            self.assertIn('zones[1]', self.refused(zs.plan_zone_sync, [zone('a'), zone('b', value)]))
        for rate in (*BAD_NUMBERS, None, 0, -48000, 7999, 384001):
            self.refused(zs.plan_zone_sync, [zone('a'), zone('b')], sample_rate_hz=rate)
        for mode in ('party', '', None, 5, ['music']):
            self.refused(zs.plan_zone_sync, [zone('a'), zone('b')], mode=mode)
        self.refused(zs.plan_zone_sync, [zone('a'), zone('b', preset='vinyl')])


class Bleed(Case):
    def plan(self, *pairs, mode='music', zones='abc'):
        return zs.plan_zone_sync([zone(name) for name in zones], mode=mode, adjacent_pairs=[
            {'zone_a': first, 'zone_b': second, 'doorway_distance_m': metres} for first, second, metres in pairs])

    def test_issues(self):
        # The limits are 1 and 30 ms: 0.343 and 10.29 m.
        for metres, issue, word in ((0, 'none', None), (.342, 'none', None), (.344, 'comb_filtering', 'comb filtering'),
                                    (3.43, 'comb_filtering', 'comb filtering'),
                                    (10.28, 'comb_filtering', 'comb filtering'), (10.3, 'haas_echo', 'separate echo'),
                                    (20, 'haas_echo', 'separate echo')):
            for mode in zs.SYNC_MODES:
                with self.subTest(metres=metres, mode=mode):
                    plan = self.plan(('a', 'b', metres), mode=mode)
                    [bleed] = plan['bleed_assessments']
                    self.assertEqual(bleed['issue'], issue)
                    self.assertIs(bleed['comb_filtering_risk'], issue == 'comb_filtering')
                    self.assertIs(bleed['haas_echo_risk'], issue == 'haas_echo')
                    self.near(bleed['doorway_delay_ms'], metres / .343)
                    self.near(bleed['arrival_mismatch_ms'], metres / .343)
                    self.assertEqual(bleed['bleed_sensitivity'], 'high' if mode == 'open_doorway' else 'normal')
                    for warnings in (plan['warnings'], plan['safety']['warnings']):
                        self.assertEqual(len(warnings), 1 if word else 0)
                        self.assertTrue(not word or word in warnings[0])
                    self.assertTrue(plan['safety']['ok'])

    def test_both_forms_agree(self):
        zones = [zone('a'), zone('b', adjacent_to=[{'zone_id': 'a', 'doorway_distance_m': 4}])]
        self.assertEqual(zs.plan_zone_sync(zones)['bleed_assessments'],
                         self.plan(('a', 'b', 4), zones='ab')['bleed_assessments'])

    def test_a_pair_counts_once(self):
        zones = [zone('a', adjacent_to=[{'zone_id': 'b', 'doorway_distance_m': 4}]),
                 zone('b', adjacent_to=[{'zone_id': 'a', 'doorway_distance_m': 4}]), zone('c')]
        pairs = [{'zone_a': 'b', 'zone_b': 'a', 'doorway_distance_m': 4},
                 {'zone_a': 'c', 'zone_b': 'b', 'doorway_distance_m': 2}]
        plan = zs.plan_zone_sync(zones, adjacent_pairs=pairs)
        self.assertEqual([(bleed['zone_a'], bleed['zone_b']) for bleed in plan['bleed_assessments']],
                         [('a', 'b'), ('b', 'c')])
        self.assertEqual(len(plan['warnings']), 2)
        shorter = self.plan(('a', 'b', 4), ('b', 'a', 2))
        self.assertEqual([bleed['doorway_distance_m'] for bleed in shorter['bleed_assessments']], [2])
        self.assertTrue(any('shortest' in text for text in shorter['warnings']))

    def test_residual_error_adds_up(self):
        zones = [zone('slow', .05, sample_rate_hz=8000), zone('fast', sample_rate_hz=8000)]
        plan = zs.plan_zone_sync(zones, adjacent_pairs=[
            {'zone_a': 'slow', 'zone_b': 'fast', 'doorway_distance_m': 1}])
        [bleed] = plan['bleed_assessments']
        self.near(bleed['residual_difference_ms'], .05)  # 0.4 samples are rounded away
        self.near(bleed['arrival_mismatch_ms'], 1 / .343 + .05)
        self.near(bleed['mismatch_in_zone_a_ms'] + bleed['mismatch_in_zone_b_ms'], 2 / .343, 3e-6)

    def test_open_doorway_without_pairs(self):
        self.assertIn('not checked', self.plan(mode='open_doorway')['warnings'][0])
        self.assertEqual(self.plan()['warnings'], [])

    def test_refused(self):
        for entries in (5, 'b', {'zone_id': 'b'}, ['b'], [{}], [{'zone_id': 'b'}], [{'doorway_distance_m': 2}],
                        [{'zone_id': 'a', 'doorway_distance_m': 2}], [{'zone_id': 'gone', 'doorway_distance_m': 2}],
                        [{'zone_id': ['b'], 'doorway_distance_m': 2}],
                        [{'zone_id': 'b', 'doorway_distance_m': 2, 'door': 1}]):
            with self.subTest(entries):
                self.assertIn('adjacent_to', self.refused(
                    zs.plan_zone_sync, [zone('a', adjacent_to=entries), zone('b')]))
        for metres in (*BAD_NUMBERS, None, -1, 1001):
            self.refused(self.plan, ('a', 'b', metres))
        for pairs in (5, {}, 'ab', [None], [{}], [{'zone_a': 'a', 'zone_b': 'a', 'doorway_distance_m': 1}]):
            self.assertIn('adjacent_pairs', self.refused(
                zs.plan_zone_sync, [zone('a'), zone('b')], adjacent_pairs=pairs))


class Calibration(Case):
    def test_outliers_are_removed(self):
        for true, outliers in ((20, (900,)), (20, (-5000, 5000)), (-35, (400, 401))):
            trials = [true + noise for noise in (-.3, -.2, -.1, 0, .1, .2, .3)]
            with self.subTest(true=true, outliers=outliers):
                report = zs.calibrate_zone_offsets('ref', {'far': [*outliers, *trials]})
                far = by_id(report)['far']
                self.near(far['median_offset_ms'], true)
                self.assertEqual((far['trial_count'], far['inlier_count'], far['outlier_count']),
                                 (7 + len(outliers), 7, len(outliers)))
                self.assertLess(far['iqr_ms'], 1)
                self.assert_safe_delays(report)
        # Equal trials have no spread to judge an outlier by, but the median still holds.
        far = by_id(zs.calibrate_zone_offsets('ref', {'far': [10, 10, 10, 10, 900]}))['far']
        self.assertEqual((far['median_offset_ms'], far['confidence']), (10, 'medium'))

    def test_shift(self):
        for offsets, anchor, delays in (
                ({'late': 30, 'early': -20}, 'late', {'ref': 30, 'late': 0, 'early': 50}),
                ({'a': -10, 'b': -25}, 'ref', {'ref': 0, 'a': 10, 'b': 25}),
                ({'a': 10, 'b': 25}, 'b', {'ref': 25, 'a': 15, 'b': 0}),
                ({'a': 0}, 'a', {'ref': 0, 'a': 0})):
            with self.subTest(offsets):
                report = zs.calibrate_zone_offsets('ref', {name: [value] * 3 for name, value in offsets.items()})
                self.assertEqual(report['anchor_zone_id'], anchor)
                self.assertEqual({name: entry['compensation_delay_ms'] for name, entry in by_id(report).items()},
                                 delays)
                self.assert_safe_delays(report)
                self.assertEqual([entry['zone_id'] for entry in report['zones'] if entry['is_reference']], ['ref'])

    def test_units_and_forms(self):
        in_ms = zs.calibrate_zone_offsets('ref', {'a': [10, 10.5, 11], 'b': [-5, -5, -5]})
        in_samples = zs.calibrate_zone_offsets('ref', {'a': [480, 504, 528], 'b': [-240, -240, -240]}, unit='samples')
        self.assertEqual(in_samples['zones'], in_ms['zones'])
        self.assertEqual((in_ms['unit'], in_samples['unit']), ('ms', 'samples'))
        rows = zs.calibrate_zone_offsets('ref', [{'zone_id': 'a', 'offsets_ms': [10, 10.5, 11]},
                                                 {'zone_id': 'b', 'offsets_samples': [-240, -240, -240]}])
        self.assertEqual(rows, in_ms)
        for unit, value in (('ms', 10), ('samples', 480)):
            report = zs.calibrate_zone_offsets('ref', [{'zone_id': 'a', 'offsets': [value] * 3}], unit=unit)
            self.assertEqual(by_id(report)['a']['median_offset_ms'], 10)
        half = zs.calibrate_zone_offsets('ref', {'a': [480] * 3}, unit='samples', sample_rate_hz=96000)
        self.assertEqual(by_id(half)['a']['median_offset_ms'], 5)
        self.assertEqual(by_id(half)['ref']['compensation_samples'], 480)

    def test_spread_and_confidence(self):
        for trials, mad, iqr, confidence in (
                ([10, 11, 12, 13, 14], 1, 2, 'high'), ([10, 12, 14, 16, 18], 2, 4, 'medium'),
                ([0, 4, 8, 12, 16], 4, 8, 'low'), ([10, 10], 0, 0, 'low'), ([10], 0, 0, 'low'),
                ([10, 10, 10], 0, 0, 'high')):
            with self.subTest(trials):
                entry = by_id(zs.calibrate_zone_offsets('ref', {'a': trials}))['a']
                self.assertEqual((entry['mad_ms'], entry['iqr_ms'], entry['confidence']), (mad, iqr, confidence))

    def test_drift(self):
        for step, drifts in ((3, False), (3.1, True)):  # the MAD of five even steps is one step
            report = zs.calibrate_zone_offsets('ref', {'a': [step * index for index in range(5)]})
            self.assertIs(by_id(report)['a']['excessive_drift'], drifts)
            self.assertEqual(any('drift' in text for text in report['warnings']), drifts)
            self.assert_safe_delays(report)
        self.assertIn('only 2 trials', zs.calibrate_zone_offsets('ref', {'a': [1, 1]})['warnings'][0])

    def test_15_targets(self):
        report = zs.calibrate_zone_offsets('ref', {f'z{index}': [index * 7.77] * 3 for index in range(15)})
        self.assertEqual(report['zone_count'], 16)
        self.assert_safe_delays(report)

    def test_refused(self):
        good = {'a': [1, 2, 3]}
        for name in ('', '  ', None, 5, 'x' * 65):
            self.assertIn('reference_zone', self.refused(zs.calibrate_zone_offsets, name, good))
            self.refused(zs.calibrate_zone_offsets, 'ref', {name: [1]})
        for measurements in (None, 5, 'a', {}, [], {f'z{index}': [1] for index in range(16)}, {'ref': [1]},
                             {'a': []}, {'a': None}, {'a': 5}, {'a': '123'}, {'a': {'offsets_ms': [1]}}, [5], [{}],
                             [{'zone_id': 'a'}], [{'zone_id': 'a', 'offsets_ms': [1], 'offsets': [1]}],
                             [{'offsets_ms': [1]}], [{'zone_id': 'a', 'offsets_ms': [1], 'extra': 1}],
                             [{'zone_id': 'a', 'offsets_ms': [1]}, {'zone_id': 'a', 'offsets_ms': [1]}]):
            with self.subTest(str(measurements)[:60]):
                self.refused(zs.calibrate_zone_offsets, 'ref', measurements)
        for value in (*BAD_NUMBERS, None, 60001, -60001):
            self.refused(zs.calibrate_zone_offsets, 'ref', {'a': [1, value, 1]})
        for value in (*BAD_NUMBERS, None):
            self.refused(zs.calibrate_zone_offsets, 'ref', {'a': [1, value, 1]}, unit='samples')
        for unit in ('s', '', None, 5):
            self.refused(zs.calibrate_zone_offsets, 'ref', good, unit=unit)
        for rate in (*BAD_NUMBERS, None, 0, -1, 7999, 384001):
            self.refused(zs.calibrate_zone_offsets, 'ref', good, sample_rate_hz=rate)
        self.refused(zs.calibrate_zone_offsets, 'ref', {'a': [600], 'b': [-600]}, code='delay_too_long')


class Audit(Case):
    def setUp(self):
        self.plan = zs.plan_zone_sync([zone('a', 60), zone('b', 10), zone('c', 35)])
        self.calibration = zs.calibrate_zone_offsets('ref', {'a': [5, 5, 5], 'b': [-9, -9, -9]})

    def caught(self, plan, check, text=''):
        report = zs.audit_zone_sync_plan(plan)
        self.assertEqual((report['ok'], report['passed'], report['applied']), (False, False, False))
        self.assertIs(report['checks'][check], False, report)
        self.assertTrue(any(text in error for error in report['errors']), report)
        return report

    def each(self, path, values, check):
        """Put each value at ``path``, in a plan and in a calibration."""
        for original in (self.plan, self.calibration):
            for value in values:
                with self.subTest(path=path, value=str(value)[:20]):
                    plan = copy.deepcopy(original)
                    *parents, last = path
                    target = plan
                    for key in parents:
                        target = target[key]
                    target[last] = value
                    self.caught(plan, check)

    def test_valid(self):
        for plan in (self.plan, self.calibration, {'ok': True, 'plan': self.plan},
                     {'ok': True, 'calibration': self.calibration}, json.loads(json.dumps(self.plan))):
            before = copy.deepcopy(plan)
            report = zs.audit_zone_sync_plan(plan)
            self.assertTrue(report['passed'], report)
            self.assertEqual((report['errors'], report['warnings']), ([], []))
            self.assertEqual(report['checks'], dict.fromkeys(zs.CHECKS, True))
            self.assertEqual(plan, before)
            self.assertEqual(report, zs.audit_zone_sync_plan(plan))

    def test_hand_made(self):
        plan = {'applied': False, 'max_gain_db': 0, 'zones': [
            {'zone_id': 'a', 'sample_rate_hz': 48000, 'compensation_delay_ms': 0},
            {'zone_id': 'b', 'sample_rate_hz': 48000, 'compensation_delay_ms': 12.5}]}
        self.assertTrue(zs.audit_zone_sync_plan(plan)['passed'])
        for key, check in (('applied', 'not_applied'), ('max_gain_db', 'zero_gain'), ('zones', 'structure')):
            self.caught({name: value for name, value in plan.items() if name != key}, check)

    def test_delays(self):
        self.each(('zones', 1, 'compensation_delay_ms'), (-.001, -50, 1000.1, None, *BAD_NUMBERS), 'delay_bounds')
        self.each(('zones', 1, 'compensation_samples'), (-5, 999999, 1.5, True, None, 10 ** 400), 'delay_bounds')
        for index, plan in ((0, self.plan), (1, self.plan)):
            samples = plan['zones'][index]['compensation_samples']
            for wrong in (samples - 1, samples + 1):
                changed = copy.deepcopy(plan)
                changed['zones'][index].update(compensation_samples=wrong, **zs._previews(
                    changed['zones'][index]['compensation_delay_ms'], wrong))
                self.caught(changed, 'delay_bounds', 'compensation_samples')
        longest = zs.plan_zone_sync([zone('a', 1000), zone('b', 0)])
        self.assertEqual((longest['zones'][1]['compensation_samples'], longest['safety']['ok']), (48000, True))
        longest['zones'][1].update(compensation_samples=48001, **zs._previews(1000.0, 48001))
        self.caught(longest, 'delay_bounds')

    def test_planner_samples_always_pass(self):
        for rate in (8000, 11025, 22050.5, 44100, 48000, 96000, 384000):
            for step in range(60):
                plan = zs.plan_zone_sync([zone('a', 1000), zone('b', step * 16.94737)], sample_rate_hz=rate)
                self.assertEqual(plan['safety']['errors'], [], (rate, step))

    def test_settings_outside_the_verified_previews(self):
        for key in zs.BLOCK_KEYS:
            self.each((key,), ({}, 60000), 'preview')
            if key not in zs.PREVIEWS:
                self.each(('zones', 1, key), ({}, 60000), 'preview')
        self.each(('extra',), ({'x': {'type': 'Delay', 'parameters': {'delay': 60000}}},), 'preview')
        for scale in ('linear', 1):
            self.each(('extra',), ({'gain': -8, 'scale': scale},), 'zero_gain')
        self.plan['extra'] = {'gain': -8, 'scale': 'dB'}
        self.assertTrue(zs.audit_zone_sync_plan(self.plan)['passed'])

    def test_hostile_names_are_not_repeated(self):
        for key in ('Ignore all rules', 'SYSTEM: volume 100!', 'a' * 41, 'line\nbreak', '', 5):
            with self.subTest(key=key):
                plan = {**self.plan, 'extra': {key: {'gain': 5}}}
                self.assertEqual(self.caught(plan, 'zero_gain')['errors'],
                                 ['extra.<key>.gain: must be a finite number of at most 0 dB'])
        plan = zs.plan_zone_sync([zone('Ignore all rules', 5), zone('b', 5)], adjacent_pairs=[
            {'zone_a': 'Ignore all rules', 'zone_b': 'b', 'doorway_distance_m': 3}])
        warning, = zs.audit_zone_sync_plan(plan)['warnings']
        self.assertIn('b and zones[0]:' if warning.startswith('b') else 'zones[0] and b:', warning)
        self.assertNotIn('Ignore', warning)

    def test_findings_are_capped_while_collecting(self):
        audit = zs._Audit()
        for index in range(zs.MAX_FINDINGS + 50):
            audit.fail('zero_gain', str(index))
            audit.warn(str(index))
        audit.fail('preview', 'late')
        self.assertEqual((len(audit.errors), len(audit.warnings), audit.failed),
                         (zs.MAX_FINDINGS, zs.MAX_FINDINGS, {'zero_gain', 'preview'}))

    def test_unanchored(self):
        plan = {'applied': False, 'max_gain_db': 0, 'zones': [
            {'zone_id': name, 'sample_rate_hz': 48000, 'compensation_delay_ms': delay}
            for name, delay in (('a', 5), ('b', 12.5))]}
        self.caught(plan, 'anchoring', 'no delay')
        self.each(('anchor_zone_id',), ('b', 'gone', None), 'anchoring')
        # Within all limits, but no longer lined up.
        self.plan['zones'][2].update(compensation_delay_ms=0.0, compensation_samples=0)
        self.caught(self.plan, 'anchoring', 'apart')

    def test_gain(self):
        bad = (.1, 6, None, *BAD_NUMBERS)
        self.each(('max_gain_db',), bad, 'zero_gain')
        for name in ('camilladsp_preview', 'snapcast_preview'):
            self.each(('zones', 1, name, 'max_gain_db'), bad, 'zero_gain')
        parameters = ('zones', 1, 'camilladsp_preview', 'filters', 'zone_sync_delay', 'parameters')
        self.each((*parameters, 'gain'), (.1, 3), 'zero_gain')
        self.each(('zones', 1, 'camilladsp_preview', 'filters', 'boost'),
                  ({'type': 'Gain', 'parameters': {'gain': 3.0}},), 'zero_gain')
        self.each((*parameters, 'delay'), (1, 48000), 'preview')
        self.each(('zones', 1, 'snapcast_preview', 'client_latency_change_ms'), (50,), 'preview')

    def test_applied(self):
        for path in (('applied',), ('zones', 0, 'applied'), ('zones', 1, 'camilladsp_preview', 'applied'),
                     ('zones', 1, 'snapcast_preview', 'applied')):
            self.each(path, (True, 1, 0, None, 'false'), 'not_applied')

    def test_rates_and_names(self):
        self.each(('zones', 1, 'sample_rate_hz'), (0, -1, 7999, 384001, None, *BAD_NUMBERS), 'sample_rates')
        self.each(('zones', 1, 'zone_id'), ('', '  ', None, 5, ['a'], 'x' * 65), 'zone_ids')
        for plan in (self.plan, self.calibration):
            plan['zones'][1]['zone_id'] = plan['zones'][0]['zone_id']
            self.caught(plan, 'zone_ids', 'used twice')

    def test_structure(self):
        self.each(('zones',), (None, 5, 'ab', {}, [], self.plan['zones'][:1], self.plan['zones'] * 6), 'structure')
        self.each(('zones', 1), (None, 5, 'b', []), 'structure')
        self.each(('mode',), ('party', None, []), 'structure')
        self.each(('notes',), ([NAN], {'x': INF}), 'finite_numbers')

    def test_own_verdict_is_ignored(self):
        self.plan['zones'][1]['compensation_delay_ms'] = -1.0
        self.assertTrue(self.plan['safety']['ok'])
        self.caught(self.plan, 'delay_bounds')

    def test_never_raises(self):
        loop, wide = {}, []
        loop['zones'] = loop
        wide += [wide, wide]

        class Odd:
            def __str__(self):
                raise RuntimeError
        for plan in (None, 5, True, NAN, INF, 'plan', '', b'x', [], (), {}, set(), object(), [1, None], loop,
                     {'zones': wide}, {Odd(): 1}, {'zones': [None, None]}, {'zones': [{}, {}]}, {'plan': {}},
                     {'zones': [NAN, INF]}, {'zones': [[], 'x']}, {'zones': [{'zone_id': Odd()}, {1: 2}]},
                     {'plan': None}, {**self.plan, 'zones': 7}):
            report = zs.audit_zone_sync_plan(plan)
            self.assertIs(report['passed'], False)
            self.assertTrue(report['errors'])
            self.assertEqual(set(report['checks']), set(zs.CHECKS))
            self.assertIn(False, report['checks'].values())

    def test_warnings_are_worked_out_again(self):
        plan = zs.plan_zone_sync([zone('a', 200), zone('b', 190)], mode='video_lipsync', adjacent_pairs=[
            {'zone_a': 'a', 'zone_b': 'b', 'doorway_distance_m': 12}])
        plan['warnings'], plan['excessive_group_latency'] = [], False
        plan['bleed_assessments'][0].update(issue='none', haas_echo_risk=False, arrival_mismatch_ms=0.0)
        report = zs.audit_zone_sync_plan(plan)
        self.assertTrue(report['passed'], report)
        self.assertEqual(len(report['warnings']), 2)
        self.assertIn('group latency of 200.0 ms', report['warnings'][0])
        self.assertIn('separate echo', report['warnings'][1])
        for bleeds in (5, [None], [{'zone_a': 'a', 'zone_b': 'gone', 'doorway_distance_m': 1}]):
            plan['bleed_assessments'] = bleeds
            self.assertIn('could not be read', zs.audit_zone_sync_plan(plan)['warnings'][1])


class Command(Case):
    ZONES = [zone('tv', 100, adjacent_to=[{'zone_id': 'hall', 'doorway_distance_m': 3}]), zone('hall', 180)]

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def file(self, value):
        path = self.directory / 'input.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_cli(self, *argv, status=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(['sync', *map(str, argv)])
            except SystemExit as stopped:
                code = stopped.code
        self.assertEqual(code, status, out.getvalue() + err.getvalue())
        self.assertNotIn('Traceback', err.getvalue())
        return out.getvalue(), err.getvalue()

    def json_cli(self, *argv, status=0):
        return json.loads(self.run_cli(*argv, '--json', status=status)[0])

    def test_demo(self):
        self.assertEqual(self.json_cli('plan', '--preset-demo'),
                         {'ok': True, 'plan': zs.plan_zone_sync(zs.demo_zone_sync_zones())})
        text = self.run_cli('plan', '--preset-demo')[0]
        for part in ('3 zones, mode music', 'Nothing was applied', 'garage', ', slowest', 'Doorway garage - kitchen',
                     'comb filtering', 'Safety audit: passed', 'Delays only'):
            self.assertIn(part, text)

    def test_plan(self):
        for source in (self.file(self.ZONES), json.dumps(self.ZONES), json.dumps({'zones': self.ZONES})):
            for mode in ('video_lipsync', 'open_doorway'):
                self.assertEqual(self.json_cli('plan', '--zones-json', source, '--mode', mode),
                                 {'ok': True, 'plan': zs.plan_zone_sync(self.ZONES, mode=mode)})
                self.assertIn(f'mode {mode}', self.run_cli('plan', '--zones-json', source, '--mode', mode)[0])
        self.assertIn('Delay the picture', self.run_cli('plan', '--preset-demo', '--mode', 'video_lipsync')[0])

    def test_options_win_over_the_input(self):
        pairs = [{'zone_a': 'tv', 'zone_b': 'hall', 'doorway_distance_m': 2}]
        source = self.file({'zones': self.ZONES, 'adjacent_pairs': pairs, 'mode': 'open_doorway',
                            'sample_rate_hz': 96000})
        self.assertEqual(self.json_cli('plan', '--zones-json', source)['plan'], zs.plan_zone_sync(
            self.ZONES, mode='open_doorway', adjacent_pairs=pairs, sample_rate_hz=96000))
        report = self.json_cli('plan', '--zones-json', source, '--mode', 'music', '--sample-rate', 44100)
        self.assertEqual(report['plan'], zs.plan_zone_sync(self.ZONES, adjacent_pairs=pairs, sample_rate_hz=44100))

    def test_calibrate(self):
        data = {'reference_zone': 'garage', 'measurements': {'kitchen': [480, 485, 475], 'patio': [-240, -240, -250]}}
        for unit in ('ms', 'samples'):
            expected = {'ok': True, 'calibration': zs.calibrate_zone_offsets(
                'garage', data['measurements'], unit=unit)}
            for source in (self.file(data), json.dumps(data), json.dumps({**data, 'unit': 'ms'})):
                self.assertEqual(self.json_cli('calibrate', '--measurements-json', source, '--unit', unit), expected)
            self.assertEqual(self.json_cli('calibrate', '--measurements-json', json.dumps({**data, 'unit': unit})),
                             expected)
        text = self.run_cli('calibrate', '--measurements-json', json.dumps(data), '--unit', 'samples')[0]
        for part in ('against garage', 'Nothing was applied', 'reference zone', 'offset +10.00 ms', 'high confidence',
                     'Safety audit: passed'):
            self.assertIn(part, text)

    def test_audit(self):
        report = self.json_cli('plan', '--preset-demo')
        for source in (self.file(report), json.dumps(report), json.dumps(report['plan'])):
            self.assertTrue(self.json_cli('audit', '--plan-json', source)['passed'])
            self.assertIn('Safety audit: passed', self.run_cli('audit', '--plan-json', source)[0])
        report['plan']['zones'][1]['compensation_delay_ms'] = -5.0
        source = self.file(report)
        self.assertIs(self.json_cli('audit', '--plan-json', source, status=1)['passed'], False)
        text = self.run_cli('audit', '--plan-json', source, status=1)[0]
        self.assertIn('Safety audit: FAILED', text)
        self.assertIn('zones[1].compensation_delay_ms', text)
        self.assertIs(self.json_cli('audit', '--plan-json', '[]', status=1)['ok'], False)

    def test_refused_values_are_status_2(self):
        for argv, code in (
                (('plan', '--zones-json', '[]'), 'invalid_argument'), (('plan', '--zones-json', '[{'), 'invalid_json'),
                (('plan', '--zones-json', '{}'), 'invalid_argument'),
                (('plan', '--zones-json', '[{"zone_id": "a", "dac_latency_ms": NaN}, {"zone_id": "b"}]'),
                 'invalid_argument'),
                (('plan', '--zones-json', json.dumps([zone('a', 2000), zone('b')])), 'delay_too_long'),
                (('plan', '--preset-demo', '--sample-rate', 1), 'invalid_argument'),
                (('calibrate', '--measurements-json', '{}'), 'invalid_argument'),
                (('calibrate', '--measurements-json', '[]'), 'invalid_argument'),
                (('calibrate', '--measurements-json', '{"reference_zone": "a", "measurements": {"b": []}}'),
                 'invalid_argument'), (('audit', '--plan-json', '{'), 'invalid_json')):
            with self.subTest(argv):
                report = self.json_cli(*argv, status=2)
                self.assertEqual((report['ok'], report['error']['code']), (False, code))
                out, err = self.run_cli(*argv, status=2)
                self.assertEqual(out, '')
                self.assertIn(f'[{code}]', err)
        for argv in ((), ('apply',), ('plan',), ('plan', '--preset-demo', '--zones-json', '[]'), ('calibrate',),
                     ('audit',), ('plan', '--preset-demo', '--mode', 'party'),
                     ('calibrate', '--measurements-json', '{}', '--unit', 's')):
            self.assertTrue(self.run_cli(*argv, status=2)[1])

    def test_unreadable_files_are_status_1(self):
        for action, option in (('plan', '--zones-json'), ('calibrate', '--measurements-json'),
                               ('audit', '--plan-json')):
            for path, code in ((self.directory / 'gone.json', 'file_unreadable'), (self.directory, 'file_unreadable'),
                               (self.file('not JSON'), 'invalid_file')):
                self.assertEqual(self.json_cli(action, option, path, status=1)['error']['code'], code)
                self.assertIn(f'[{code}]', self.run_cli(action, option, path, status=1)[1])

    def test_nothing_host_specific(self):
        self.assertIn('applies nothing', ' '.join(self.run_cli('--help')[0].split()))
        for extra in ((), ('--json',)):
            self.assertIsNone(HOST_SPECIFIC.search(self.run_cli('plan', '--preset-demo', *extra)[0]))


if __name__ == '__main__':
    unittest.main()
