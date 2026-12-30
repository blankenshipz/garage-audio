"""The multi-room clock sync engine: latency sums, skew classes, delay solver, drift, safety bounds and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The grids become one test
method for each row, so that the runner counts them. Run it with
python3 -m unittest tests/multiroom_clock_sync_engine.py.
"""
import ast
import contextlib
import io
import itertools
import json
import math
import os
import random
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import multiroom_clock_sync_engine as mr

MODULE = ROOT / 'garage_audio/multiroom_clock_sync_engine.py'
DOC = ROOT / 'docs/multiroom-clock-sync-engine.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '5', '', [5], {}, 1j, b'5', 10 ** 400, -10 ** 400)
STATUS = {
    'garage-plus-driveway-wired-coherent': ('PASS', 'PASS'), 'garage-plus-patio-snapcast-aligned': ('PASS', 'PASS'),
    'garage-fir-vs-kitchen-iir-skew-warn': ('WARN', 'WARN'),
    'garage-plus-bluetooth-patio-echo-fail': ('FAIL', 'WARN'), 'dual-usb-dac-clock-drift-4hr': ('FAIL', 'FAIL'),
    'tight-alsa-buffer-underrun-warn': ('WARN', 'WARN'), 'open-breezeway-three-zone-sync': ('PASS', 'PASS'),
    'unsafe-dsp-delay-over-20ms-fail': ('FAIL', 'FAIL'), 'garage-plus-isolated-bedroom-pass': ('PASS', 'WARN'),
    'critical-chunk-underrun-fail': ('FAIL', 'FAIL')}
PASSING, FAILING = 'garage-plus-driveway-wired-coherent', 'garage-plus-bluetooth-patio-echo-fail'


def grid(*rows):
    """Turn a method into one test for each row."""
    def mark(method):
        method.rows = rows
        return method
    return mark


def expand(cls):
    """Add the tests of all methods with a grid."""
    for name, method in list(vars(cls).items()):
        rows = getattr(method, 'rows', None)
        if rows is None:
            continue
        delattr(cls, name)
        for index, row in enumerate(rows):
            def test(self, method=method, row=row):
                with self.subTest(row=row):
                    method(self, *row)
            test.__name__ = f'{name}_{index:03}'
            test.__qualname__ = f'{cls.__name__}.{test.__name__}'
            setattr(cls, test.__name__, test)
    return cls


def up(value):
    return math.nextafter(value, INF)


def down(value):
    return math.nextafter(value, -INF)


def zone(name='a', **values):
    return {'name': name, **values}


def group(*zones, **values):
    return {'zones': list(zones) or [zone()], **values}


def codes(report):
    return [item.code for item in report.findings]


class Case(unittest.TestCase):
    def refused(self, call, *args, code=None, starts=None, **kwargs):
        with self.assertRaises(mr.MultiroomSyncError) as caught:
            call(*args, **kwargs)
        if code:
            self.assertEqual(caught.exception.code, code)
        if starts:
            self.assertTrue(caught.exception.message.startswith(starts), caught.exception.message)


@expand
class LatencyTests(Case):
    @grid(*((t, 331.3 + 0.606 * t) for t in (-40, -20, -10, 0, 5, 10, 15, 20, 25, 30, 35, 40, 50, 60)))
    def test_speed_of_sound(self, celsius, expected):
        self.assertAlmostEqual(mr.speed_of_sound_m_s(celsius), expected, places=9)

    @grid(*itertools.product((0, 0.5, 1, 3, 10, 34.342, 100), (-20, 0, 20, 40)))
    def test_acoustic_delay(self, metres, celsius):
        self.assertAlmostEqual(mr.acoustic_delay_ms(metres, celsius), 1000 * metres / (331.3 + 0.606 * celsius),
                               places=9)

    def test_known_acoustic_delay(self):
        self.assertAlmostEqual(mr.acoustic_delay_ms(3.4342, 20), 10.0, places=9)
        self.assertGreater(mr.acoustic_delay_ms(10, -10), mr.acoustic_delay_ms(10, 35))

    @grid(*itertools.product((64, 256, 1024, 4096), (1, 2, 4), (44100, 48000, 96000)))
    def test_buffers(self, frames, count, rate):
        found = mr.zone_latency(mr.Zone('a', chunksize=frames, queue_depth=count, period_size=frames, periods=count,
                                        sample_rate_hz=rate))
        expected = frames / rate * 1000 * count
        self.assertAlmostEqual(found.chunk_buffer_ms, expected, places=9)
        self.assertAlmostEqual(found.alsa_buffer_ms, expected, places=9)
        self.assertAlmostEqual(mr.buffer_ms(frames, count, rate), expected, places=9)

    @grid(*((seed,) for seed in range(40)))
    def test_sum(self, seed):
        rng = random.Random(seed)
        jitter, codec, filters, radio = (rng.uniform(0, 100) for _ in range(4))
        metres, celsius, rate = rng.uniform(0, 50), rng.uniform(-20, 45), rng.choice((44100, 48000, 96000))
        chunk, depth, period, periods = rng.randint(16, 8192), rng.randint(1, 4), rng.randint(16, 4096), \
            rng.randint(1, 8)
        dsp, player = rng.uniform(0, 20), rng.uniform(0, 300)
        found = mr.zone_latency(mr.Zone(
            'a', network_jitter_ms=jitter, codec_decode_ms=codec, filter_delay_ms=filters, wireless_latency_ms=radio,
            distance_m=metres, sample_rate_hz=rate, chunksize=chunk, queue_depth=depth, period_size=period,
            periods=periods, dsp_delay_ms=dsp, player_delay_ms=player), celsius)
        expected = (jitter + codec + filters + radio + chunk / rate * 1000 * depth + period * periods / rate * 1000
                    + metres / (331.3 + 0.606 * celsius) * 1000)
        self.assertAlmostEqual(found.total_ms, expected, places=7)
        self.assertAlmostEqual(found.arrival_ms, expected + dsp + player, places=7)

    @grid(('wired', 0, 0), ('snapcast_wifi', 2, 10), ('airplay2', 20, 50), ('bluetooth', 120, 200))
    def test_links(self, link, low, high):
        found = mr.zone_latency(mr.Zone('a', link=link)).wireless_ms
        self.assertTrue(low <= found <= high)
        for value in (0, 7.5, 180):
            self.assertEqual(mr.zone_latency(mr.Zone('a', link=link, wireless_latency_ms=value)).wireless_ms, value)

    @grid((0, 'FAIL'), (1.9, 'FAIL'), (down(2.0), 'FAIL'), (2.0, 'WARN'), (up(2.0), 'WARN'), (3, 'WARN'),
          (4.999, 'WARN'), (down(5.0), 'WARN'), (5.0, 'PASS'), (up(5.0), 'PASS'), (21.3, 'PASS'))
    def test_underrun_limits(self, value, expected):
        self.assertEqual(mr.classify_chunk_buffer(value), expected)

    @grid((95, 1, 'FAIL'), (96, 1, 'WARN'), (97, 1, 'WARN'), (239, 1, 'WARN'), (240, 1, 'PASS'), (241, 1, 'PASS'),
          (47, 2, 'FAIL'), (48, 2, 'WARN'), (60, 4, 'PASS'), (59, 4, 'WARN'))
    def test_underrun_in_a_report(self, chunk, depth, expected):
        report = mr.analyze_group(group(zone(chunksize=chunk, queue_depth=depth)))
        self.assertEqual(report.status, expected)
        self.assertEqual(report.zones[0].underrun_status, expected)


SKEWS = ((0, 0), (0.5, 0), (down(1.0), 0), (1.0, 0), (up(1.0), 1), (1.001, 1), (5, 1), (down(10.0), 1), (10.0, 1),
         (up(10.0), 2), (10.001, 2), (20, 2), (down(30.0), 2), (30.0, 2), (up(30.0), 3), (30.001, 3), (500, 3))


@expand
class SkewTests(Case):
    @grid(*SKEWS, *((-value, kind) for value, kind in SKEWS))
    def test_limits(self, value, kind):
        self.assertEqual(mr.classify_skew(value), mr.SKEW_CLASSES[kind])

    @grid(*itertools.product((0.999, 1.0, 1.001, 9.999, 10.0, 10.001, 29.999, 30.0, 30.001),
                             (0.0, 0.1, 33.3, 123.456), (False, True)))
    def test_pairs(self, skew, base, swapped):
        """Also with float noise from the sums."""
        zones = [zone('a', filter_delay_ms=base), zone('b', filter_delay_ms=base + skew)]
        report = mr.analyze_group(group(*(zones[::-1] if swapped else zones)))
        kind = sum(skew > limit for limit in (1, 10, 30))
        self.assertAlmostEqual(report.pairs[0].skew_ms, skew, places=8)
        self.assertEqual(report.pairs[0].classification, mr.SKEW_CLASSES[kind])
        self.assertEqual(report.status, ('PASS', 'WARN', 'WARN', 'FAIL')[kind])

    @grid(*((count,) for count in range(1, 17)))
    def test_number_of_pairs(self, count):
        report = mr.analyze_group(group(*(zone(f'z{i}', filter_delay_ms=i) for i in range(count))))
        self.assertEqual(len(report.pairs), count * (count - 1) // 2)
        for pair in report.pairs:
            one, two = (int(name[1:]) for name in pair.zones)
            self.assertAlmostEqual(pair.skew_ms, two - one)

    @grid(*itertools.product((True, False), (True, False), (5, 20, 200)))
    def test_overlap(self, one, two, skew):
        report = mr.analyze_group(group(zone('a', acoustic_overlap=one, clock_ppm=50),
                                        zone('b', acoustic_overlap=two, filter_delay_ms=skew)))
        self.assertEqual(report.pairs[0].overlapping, one and two)
        self.assertEqual(report.pairs[0].classification, mr.classify_skew(skew))
        self.assertEqual(report.status, 'FAIL' if one and two else 'PASS')

    def test_configured_delays_count(self):
        report = mr.analyze_group(group(zone('a', dsp_delay_ms=15, player_delay_ms=100),
                                        zone('b', filter_delay_ms=115)))
        self.assertEqual((report.pairs[0].skew_ms, report.status), (0, 'PASS'))


@expand
class AlignTests(Case):
    @grid(*((seed,) for seed in range(60)))
    def test_random_groups(self, seed):
        rng = random.Random(seed)
        zones = [zone(f'z{i}', filter_delay_ms=rng.uniform(0, rng.choice((1, 25, 200))), distance_m=rng.uniform(0, 20),
                      link=rng.choice(list(mr.LINKS))) for i in range(rng.randint(1, 16))]
        report = mr.align_group(group(*zones))
        latest = max(item.total_ms for item in report.zones)
        for item, source in zip(report.delays, report.zones):
            self.assertGreaterEqual(item.required_delay_ms, 0)
            self.assertAlmostEqual(item.required_delay_ms, latest - source.total_ms, places=8)
            self.assertAlmostEqual(item.aligned_ms, latest, places=8)
            self.assertEqual(item.residual_skew_ms, 0)
            self.assertTrue(0 <= item.camilladsp_delay_ms <= 20)
            self.assertEqual(item.camilladsp_delay_ms + item.player_delay_ms, item.required_delay_ms)
            self.assertEqual(item.applied_in == 'player_server', item.required_delay_ms > 20)
        self.assertEqual(min(item.required_delay_ms for item in report.delays), 0)
        self.assertTrue(all(pair.skew_ms == 0 for pair in report.pairs))
        # The solved delays hold up when they are configured.
        for source, item in zip(zones, report.delays):
            source.update(dsp_delay_ms=item.camilladsp_delay_ms, player_delay_ms=item.player_delay_ms)
        self.assertEqual(mr.analyze_group(group(*zones)).status, 'PASS')

    @grid((0, 'none'), (0.001, 'camilladsp'), (1, 'camilladsp'), (19.999, 'camilladsp'), (20.0, 'camilladsp'),
          (20.000001, 'player_server'), (20.001, 'player_server'), (160, 'player_server'))
    def test_split(self, offset, place):
        for base in (0.0, 0.1, 47.3):
            early, late = mr.solve_delays([('a', base), ('b', base + offset)])
            self.assertEqual((early.applied_in, late.applied_in), (place, 'none'))
            self.assertAlmostEqual(early.required_delay_ms, offset, places=8)
            self.assertEqual(early.camilladsp_delay_ms, early.required_delay_ms if place == 'camilladsp' else 0)

    def test_player_delay_warns(self):
        report = mr.align_group(group(zone('a'), zone('b', filter_delay_ms=21)))
        self.assertEqual(report.status, 'WARN')
        self.assertIn('DELAY_IN_PLAYER', codes(report))

    def test_replaces_configured_delays(self):
        plain = mr.align_group(group(zone('a'), zone('b', filter_delay_ms=5)))
        delayed = mr.align_group(group(zone('a', dsp_delay_ms=7, player_delay_ms=9), zone('b', filter_delay_ms=5)))
        self.assertEqual(plain.delays, delayed.delays)

    @grid((None,), (5,), ('ab',), ({'a': 1},), ([1],), (['ab'],), ([('a',)],), ([('a', 1, 2)],), ([],), ([('a', -1)],), ([('a', 1), ('A', 2)],), *(([('a', value)],) for value in NOT_NUMBERS))
    def test_solver_refuses(self, latencies):
        self.refused(mr.solve_delays, latencies)


@expand
class DriftTests(Case):
    @grid(*itertools.product((0, 0.5, 1, 2.5, 20, 100, -20), (1, 60, 120, 239.9, 240)))
    def test_drift(self, ppm, minutes):
        seconds = minutes * 60 * abs(ppm) / 1e6
        self.assertAlmostEqual(mr.clock_drift_ms(ppm, minutes), seconds * 1000, places=9)

    def test_one_ppm_is_3_6_ms_per_hour(self):
        """3600 s * 1e-6 = 0.0036 s."""
        self.assertAlmostEqual(mr.drift_ms_per_hour(1), 3.6)

    @grid(*((value,) for value in (0, -1, up(240.0), 241, 1e9, *NOT_NUMBERS)))
    def test_bad_session(self, minutes):
        self.refused(mr.clock_drift_ms, 1, minutes, starts='session_min')

    @grid((1e308, 1), (4e307, 240), (-1e308, 240))
    def test_drift_does_not_overflow(self, ppm, minutes):
        self.refused(mr.clock_drift_ms, ppm, minutes, starts='ppm')

    @grid(*((value,) for value in NOT_NUMBERS))
    def test_bad_ppm(self, ppm):
        self.refused(mr.drift_ms_per_hour, ppm)

    @grid(*((drift, minutes, sum(drift > limit for limit in (1, 10, 30)))
            for drift in (0.9, 1.0, 1.1, 9.9, 10.0, 10.1, 29.9, 30.0, 30.1) for minutes in (60, 240)))
    def test_classes(self, drift, minutes, kind):
        ppm = drift / (3.6 * minutes / 60)
        for signed in (ppm, -ppm):
            pair = mr.analyze_group(group(zone('a', clock_ppm=signed), zone('b'), play_cap_min=minutes)).pairs[0]
            self.assertAlmostEqual(pair.drift_ms, drift, places=8)
            self.assertEqual(pair.drift_classification, mr.SKEW_CLASSES[kind])

    @grid((1, 15), (-1, 25), (0, 20))
    def test_peak(self, sign, at_end):
        """A late zone with a fast clock catches up; with a slow one it falls behind."""
        ppm = sign * 5 / 14.4
        pair = mr.analyze_group(group(zone('a', filter_delay_ms=20, clock_ppm=ppm), zone('b'))).pairs[0]
        self.assertAlmostEqual(pair.peak_skew_ms, max(20, at_end), places=8)

    def test_skew_and_drift_add_up(self):
        report = mr.analyze_group(group(zone('a', filter_delay_ms=20, clock_ppm=-20 / 14.4), zone('b')))
        self.assertIn('PEAK_AUDIBLE_ECHO_FAIL', codes(report))
        self.assertEqual(report.status, 'FAIL')

    def test_alignment_does_not_hide_drift(self):
        self.assertEqual(mr.align_group(mr.preset_group('dual-usb-dac-clock-drift-4hr')).status, 'FAIL')


@expand
class SafetyTests(Case):
    @grid((-1e-9, False), (-5, False), (down(0.0), False), (-0.0, True), (0.0, True), (0, True), (0.001, True),
          (10, True), (down(20.0), True), (20.0, True), (20, True), (up(20.0), False), (20.001, False), (25, False),
          (1e6, False))
    def test_dsp_delay(self, value, safe):
        self.assertIs(mr.dsp_delay_is_safe(value), safe)
        for run in (mr.analyze_group, mr.align_group):
            report = run(group(zone(dsp_delay_ms=value)))
            self.assertEqual(report.ok, safe)
            self.assertEqual('UNSAFE_DSP_DELAY' in codes(report), not safe)

    @grid((-1e-6,), (-10,), (-100,), (-1.7e308,))
    def test_a_negative_dsp_delay_advances_nothing(self, value):
        """It fails, and neither makes the arrival negative nor hides the skew of a late zone."""
        report = mr.analyze_group(group(zone('a', dsp_delay_ms=value, filter_delay_ms=10), zone('b')))
        self.assertEqual(report.zones[0].arrival_ms, report.zones[0].total_ms)
        self.assertEqual(report.pairs[0].skew_ms, 10)
        self.assertLessEqual({'UNSAFE_DSP_DELAY', 'SKEW_COMB_FILTER_RISK'}, set(codes(report)))

    def test_extreme_dsp_delays_fail_as_a_judgement(self):
        report = mr.analyze_group(group(zone('a', dsp_delay_ms=-1.7e308), zone('b', dsp_delay_ms=1.7e308)))
        self.assertEqual(codes(report).count('UNSAFE_DSP_DELAY'), 2)
        json.dumps(report.to_dict(), allow_nan=False)

    @grid(('eq_gain_db', 0.0, True), ('eq_gain_db', -6, True), ('eq_gain_db', up(0.0), False), ('eq_gain_db', 3, False),
          ('limiter_dbfs', -12.0, True), ('limiter_dbfs', down(-12.0), False), ('limiter_dbfs', -0.1, True),
          ('limiter_dbfs', up(-0.1), False), ('limiter_dbfs', 0, False), ('limiter_dbfs', -6, True),
          ('sweep_dbfs', -12.0, True), ('sweep_dbfs', up(-12.0), False), ('sweep_dbfs', -40, True),
          ('sweep_dbfs', 0, False), ('identify_dbfs', -20.0, True), ('identify_dbfs', up(-20.0), False),
          ('identify_dbfs', -50, True), ('identify_dbfs', -12, False), ('tweeter_hpf_hz', 800.0, True),
          ('tweeter_hpf_hz', down(800.0), False), ('tweeter_hpf_hz', 2500, True), ('tweeter_hpf_hz', 0, False),
          ('tweeter_hpf_hz', None, True), ('play_cap_min', 240.0, True), ('play_cap_min', 240, True),
          ('play_cap_min', down(240.0), True), ('play_cap_min', up(240.0), False), ('play_cap_min', 241, False),
          ('play_cap_min', 1, True))
    def test_bounds(self, name, value, safe):
        for run in (mr.analyze_group, mr.align_group):
            report = run(group(**{name: value}))
            self.assertEqual(report.status, 'PASS' if safe else 'FAIL')
            self.assertEqual(f'UNSAFE_{name.upper()}' in codes(report), not safe)

    @grid((0,), (-1,), (-0.0,))
    def test_play_cap_must_be_positive(self, value):
        self.refused(mr.Group, [zone()], play_cap_min=value, starts='play_cap_min')

    @grid(*itertools.product((*mr.SAFETY_LIMITS, 'temperature_c'), NOT_NUMBERS))
    def test_no_numbers_in_a_group(self, name, value):
        self.refused(mr.analyze_group, group(**{name: value}), starts=name)


NUMBERS = ('sample_rate_hz', 'network_jitter_ms', 'codec_decode_ms', 'filter_delay_ms', 'wireless_latency_ms',
           'player_delay_ms', 'distance_m', 'clock_ppm', 'dsp_delay_ms')


@expand
class ValidationTests(Case):
    @grid(*itertools.product((*NUMBERS, *mr.INTEGER_LIMITS), NOT_NUMBERS))
    def test_no_numbers_in_a_zone(self, name, value):
        self.refused(mr.analyze_group, group(zone(**{name: value})), starts=f'zones[0].{name}')

    @grid(*((name, bound, step) for name, limits in mr.LIMITS.items() if name != 'temperature_c'
            for bound, step in zip(limits, (down, up))))
    def test_ranges(self, name, bound, step):
        mr.Zone('a', **{name: bound})
        self.refused(mr.Zone, 'a', **{name: step(bound)}, starts=name)

    @grid(*((name, bound, step) for name, limits in mr.INTEGER_LIMITS.items() for bound, step in zip(limits, (-1, 1))))
    def test_integer_ranges(self, name, bound, step):
        mr.Zone('a', **{name: bound})
        for value in (bound + step, float(bound)):
            self.refused(mr.Zone, 'a', **{name: value}, starts=name)

    @grid((0,), (-0.0,), (-48000,), (7999,))
    def test_sample_rate(self, value):
        self.refused(mr.Zone, 'a', sample_rate_hz=value, starts='sample_rate_hz')

    @grid((None,), (1,), (True,), ('',), (' ',), (' a',), ('a ',), ('a\nb',), ('\x1b[31m',), ('\ud800',), ('x' * 65,),
          ([],))
    def test_names(self, value):
        self.refused(mr.analyze_group, group(zone(value)))
        self.refused(mr.analyze_group, group(name=value))

    @grid(('a', 'a'), ('Garage', 'garage'), ('stra\xdfe', 'STRASSE'))
    def test_duplicate_names(self, one, two):
        self.refused(mr.analyze_group, group(zone(one), zone('other'), zone(two)), code='duplicate_zone')

    @grid((None,), ([],), (3,), ('text',), ({'zones': []},), ({'zones': {}},), ({'zones': [1]},), ({'zones': [None]},),
          ({},), ({'zones': [{}]},), ({'zones': [zone(f'z{i}') for i in range(17)]},), (group(description=1),),
          (group(zone(link='wifi')),), (group(zone(link=None)),), (group(zone(acoustic_overlap=1)),),
          (group(zone(acoustic_overlap=None)),), (group(eq_gain_db=None),), (group(zone(distance_m=None)),))
    def test_shapes(self, value):
        self.refused(mr.analyze_group, value)

    @grid((None,), (5,), ('ab',), ({'zones': []},), ([None],))
    def test_compare_refuses(self, value):
        self.refused(mr.compare_groups, value)

    def test_zone_latency_takes_a_dict(self):
        self.assertEqual(mr.zone_latency(zone()), mr.zone_latency(mr.Zone('a')))
        self.refused(mr.zone_latency, None, starts='zone')

    @grid((group(delay=1),), (group(zone(dsp_delay=1)),), (group(zone(__class__=1)),), ({'zones': [], 10 ** 5000: 1},),
          ({'zones': [], None: 1},))
    def test_unknown_fields(self, value):
        self.refused(mr.analyze_group, value, code='unknown_field')


@expand
class JsonInputTests(Case):
    @grid(('NaN',), ('Infinity',), ('-Infinity',), ('1e999',), ('9' * 400,), ('9' * 5000,), ('true',), ('"1"',))
    def test_numbers(self, literal):
        self.refused(mr.load_group, '{"zones": [{"name": "a", "distance_m": %s}]}' % literal)

    @grid(('',), ('{',), ('nul',), ('[]',), ('1',), ('{"zones": []} x',), (b'\xff',), ('\ufeff{}',), (None,), (1,),
          ('{"zones": [{"name": "a", "name": "b"}]}',), ('"\ud800"',))
    def test_bad_json(self, data):
        self.refused(mr.load_group, data)

    @grid((9,), (1000,), (100000,))
    def test_depth(self, depth):
        for opening in ('[', '{"a":'):
            self.refused(mr.load_group, opening * depth,
                         code='input_too_deep' if len(opening) * depth <= mr.MAX_INPUT_BYTES else 'input_too_large')

    def test_depth_at_the_limit(self):
        self.refused(mr.load_group, '[' * 8 + ']' * 8, starts='group')

    def test_brackets_in_texts_do_not_nest(self):
        data = json.dumps(group(zone('[{' * 20), zone('"' + '\\"[' * 10)))
        self.assertEqual(len(mr.load_group(data).zones), 2)

    def test_size(self):
        data = json.dumps(group()).encode()
        fits = data + b' ' * (mr.MAX_INPUT_BYTES - len(data))
        self.assertEqual(mr.load_group(fits), mr.load_group(data))
        self.refused(mr.load_group, fits + b' ', code='input_too_large')

    def test_a_report_is_valid_input(self):
        for name in mr.PRESETS:
            inputs = mr.analyze_group(mr.preset_group(name)).to_dict()['inputs']
            self.assertEqual(mr.load_group(json.dumps(inputs)), mr.preset_group(name))


@expand
class PresetTests(Case):
    @grid(*((name, *found) for name, found in STATUS.items()))
    def test_verdicts(self, name, configured, aligned):
        value = mr.preset_group(name)
        self.assertEqual((mr.analyze_group(value).status, mr.align_group(value).status), (configured, aligned))
        suffix = name.rsplit('-', 1)[1].upper()
        if suffix in mr.SEVERITIES:
            self.assertEqual(configured, suffix)

    def test_all_are_tested(self):
        self.assertEqual(list(STATUS), list(mr.PRESETS))

    @grid(('garage-plus-patio-snapcast-aligned',), ('open-breezeway-three-zone-sync',))
    def test_synced_presets_use_delays(self, name):
        value = mr.preset_group(name)
        self.assertTrue(any(item.dsp_delay_ms > 0 for item in value.zones))
        self.assertLess(mr.analyze_group(value).worst_pair.skew_ms, 0.1)

    def test_unsafe_preset_fails_only_for_the_delay(self):
        report = mr.analyze_group(mr.preset_group('unsafe-dsp-delay-over-20ms-fail'))
        self.assertEqual([item.code for item in report.findings if item.severity == 'FAIL'], ['UNSAFE_DSP_DELAY'])

    def test_list_is_a_copy(self):
        mr.list_presets()[PASSING]['zones'][0]['name'] = 'changed'
        self.assertEqual(mr.PRESETS[PASSING]['zones'][0]['name'], 'garage')

    def test_unknown(self):
        for name in ('', 'unknown', None, 1, []):
            self.refused(mr.preset_group, name, starts='preset')


def run_main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = mr.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


@expand
class CommandLineTests(Case):
    def file(self, data):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'group.json'
        path.write_bytes(data if type(data) is bytes else json.dumps(data).encode())
        return str(path)

    @grid(*((name, command, status) for name, found in STATUS.items() for command, status in zip(
        ('analyze', 'align', 'compare'), (*found, found[0]))))
    def test_presets(self, name, command, status):
        for extra in ((), ('--json',)):
            code, out, err = run_main(command, '--preset', name, *extra)
            self.assertEqual((code, err), (int(status == 'FAIL'), ''))
            self.assertEqual(run_main(command, '--preset', name, *extra)[1], out)
            self.assertIn(status, out)
        self.assertEqual(json.loads(out)['status'], status)

    @grid(('analyze',), ('align',), ('compare',))
    def test_all(self, command):
        code, out, _ = run_main(command, '--all', '--json')
        found = json.loads(out)
        self.assertEqual((code, found['status']), (1, 'FAIL'))
        self.assertEqual([item['name'] for item in found['groups' if command == 'compare' else 'reports']],
                         list(mr.PRESETS))

    def test_input(self):
        good, bad = self.file(group(zone('a'), zone('b'))), self.file(group(zone(dsp_delay_ms=21)))
        self.assertEqual(run_main('analyze', '--input', good)[0], 0)
        self.assertEqual(run_main('analyze', '--input', bad)[0], 1)
        self.assertEqual(run_main('compare', '--input', good, '--input', bad, '--preset', PASSING)[0], 1)

    @grid((b'{',), (b'[' * 100,), (b' ' * (mr.MAX_INPUT_BYTES + 1),),
          (b'{"zones": [{"name": "a", "distance_m": NaN}]}',),
          (b'\xff',), (b'{"zones": [{"name": "a"}, {"name": "a"}]}',))
    def test_bad_input(self, data):
        path = self.file(data)
        code, out, err = run_main('analyze', '--input', path)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1))
        code, out, err = run_main('analyze', '--input', path, '--json')
        self.assertEqual((code, set(json.loads(out)), err), (2, {'code', 'message'}, ''))

    @grid((), ('unknown',), ('analyze',), ('analyze', '--preset', 'unknown'),
          ('analyze', '--all', '--preset', PASSING),
          ('analyze', '--input', '/nonexistent/group.json'), ('analyze', '--input', '/'), ('analyze', '--input', 'a\0b'),
          ('presets', '--all'), ('analyze', '--pre', PASSING))
    def test_bad_arguments(self, *argv):
        code, out, err = run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1))
        self.assertTrue(err.startswith('error: '))

    def test_lists(self):
        code, out, _ = run_main('presets', '--json')
        self.assertEqual((code, list(json.loads(out))), (0, list(mr.PRESETS)))
        code, out, _ = run_main('thresholds', '--json')
        self.assertEqual((code, json.loads(out)), (0, mr.thresholds()))
        self.assertEqual(json.loads(out)['dsp_delay_ms'], {'min': 0.0, 'max': 20.0})
        for command in ('presets', 'thresholds'):
            self.assertEqual(run_main(command)[0], 0)

    def test_a_terminal_without_unicode(self):
        path = self.file(group(zone('K\xfcche')))
        raw = io.BytesIO()
        with mock.patch.object(sys, 'stdout', io.TextIOWrapper(raw, encoding='ascii')):
            self.assertEqual(mr.main(['analyze', '--input', path]), 0)
            self.assertIn(b'K\\xfcche', raw.getvalue())


PIPES = tuple((argv, code) for command in ('analyze', 'align', 'compare') for argv, code in (
    ((command, '--preset', PASSING), 0), ((command, '--preset', PASSING, '--json'), 0),
    ((command, '--preset', 'dual-usb-dac-clock-drift-4hr'), 1), ((command, '--all', '--json'), 1),
    ((command, '--preset', 'tight-alsa-buffer-underrun-warn'), 0),
    ((command, '--preset', 'unknown', '--json'), 2))) + tuple(
        (argv, 0) for argv in (('presets',), ('presets', '--json'), ('thresholds',), ('thresholds', '--json'),
                               ('--help',), ('analyze', '--help')))


@expand
class BrokenPipeTests(Case):
    @staticmethod
    def closed_pipe():
        read, write = os.pipe()
        os.close(read)
        return write

    @grid(*PIPES)
    def test_subprocess(self, argv, code):
        write = self.closed_pipe()
        try:
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.multiroom_clock_sync_engine', *argv],
                                  cwd=ROOT, stdout=write, stderr=subprocess.PIPE, timeout=60)
        finally:
            os.close(write)
        self.assertEqual((done.returncode, done.stderr), (code, b''))

    @grid(*PIPES)
    def test_in_process(self, argv, code):
        err = io.StringIO()
        with os.fdopen(self.closed_pipe(), 'w') as target, mock.patch.object(sys, 'stdout', target), \
                contextlib.redirect_stderr(err):
            try:
                found = mr.main(list(argv))
            except SystemExit as stop:
                found = stop.code
        self.assertEqual((found, err.getvalue()), (code, ''))

    def test_closed_stdout(self):
        for name, code in ((PASSING, 0), (FAILING, 1)):
            with mock.patch.object(sys, 'stdout', None):
                self.assertEqual(mr.main(['analyze', '--preset', name]), code)

    @grid(('analyze', '--preset', 'unknown'), ('analyze', '--bogus'), ('unknown',), (), ('compare',),
          ('analyze', '--input', '/nonexistent/group.json'))
    def test_stderr_is_gone(self, *argv):
        """Exit status 2, also at the end of the interpreter, and no error text on stdout."""
        command = [sys.executable, '-B', '-m', 'garage_audio.multiroom_clock_sync_engine', *argv]
        write = self.closed_pipe()
        try:
            broken = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=write, timeout=60)
            both = subprocess.run(command, cwd=ROOT, stdout=write, stderr=write, timeout=60)
        finally:
            os.close(write)
        closed = subprocess.run(['sh', '-c', 'exec "$@" 2>&-', 'sh', *command], cwd=ROOT, stdout=subprocess.PIPE,
                                timeout=60)
        self.assertEqual((broken.returncode, broken.stdout), (2, b''))
        self.assertEqual(both.returncode, 2)
        self.assertEqual((closed.returncode, closed.stdout), (2, b''))

    def test_broken_stderr(self):
        with os.fdopen(self.closed_pipe(), 'w') as target, mock.patch.object(sys, 'stderr', target):
            self.assertEqual(mr.main(['analyze', '--preset', 'unknown']), 2)


DOC_TEXT = DOC.read_text(encoding='utf-8')
BLOCKS = re.findall(r'^```(\w+)\n(.*?)^```$', DOC_TEXT, re.M | re.S)
EXAMPLES = tuple((code, output) for (kind, code), (_, output) in zip(BLOCKS, BLOCKS[1:]) if kind == 'sh')


@expand
class DocumentationTests(Case):
    """docs/multiroom-clock-sync-engine.md shows what the engine really prints, and its tables hold."""

    @grid(*EXAMPLES)
    def test_output_is_verbatim(self, command, output):
        with tempfile.TemporaryDirectory() as directory:
            os.symlink(ROOT / 'garage_audio', Path(directory) / 'garage_audio')
            own = [code for kind, code in BLOCKS if kind == 'json' and '"my-place"' in code]
            self.assertEqual(len(own), 1)
            (Path(directory) / 'my-zones.json').write_text(own[0], encoding='utf-8')
            done = subprocess.run(['sh', '-c', command.replace('python3 ', f'{shlex.quote(sys.executable)} -B ')],
                                  cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        self.assertEqual(done.stdout.decode(), output)

    def test_examples_are_there(self):
        commands = ' '.join(command for command, _ in EXAMPLES)
        self.assertEqual(len(EXAMPLES), DOC_TEXT.count('```sh\n'))
        for part in ('analyze --preset garage-plus-driveway', 'align --preset garage-plus-patio-snapcast',
                     'analyze --preset garage-fir-vs-kitchen', 'analyze --preset garage-plus-bluetooth',
                     'analyze --preset open-breezeway', 'analyze --preset dual-usb-dac', 'compare --all',
                     'align --input my-zones.json', 'presets'):
            self.assertIn(part, commands)
        self.assertEqual({output.splitlines()[-1] for _, output in EXAMPLES} - {'}'}, {'exit 0', 'exit 1', 'exit 2'})

    def test_python_example(self):
        index = [kind for kind, _ in BLOCKS].index('python')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(BLOCKS[index][1], str(DOC), 'exec'), {})
        self.assertEqual(out.getvalue(), BLOCKS[index + 1][1])

    @grid((-10,), (0,), (20,), (35,))
    def test_temperature_table(self, celsius):
        ways = ' | '.join(f'{mr.acoustic_delay_ms(metres, celsius):.2f} ms' for metres in (3, 10, 30))
        self.assertIn(f'| {celsius} °C | {mr.speed_of_sound_m_s(celsius):.2f} m/s | {ways} |', DOC_TEXT)

    @grid((1, '1.2'), (10, '12'), (30, '36'), (240, '288'))
    def test_drift_table(self, minutes, shown):
        drift = mr.clock_drift_ms(20, minutes)
        self.assertIn(f'| {minutes} min | {shown} ms | `{mr.classify_skew(drift)}` |', DOC_TEXT)
        self.assertAlmostEqual(drift, float(shown))

    def test_other_numbers(self):
        self.assertEqual(f'{1 / 14.4:.3f}', '0.069')
        self.assertEqual(f'{mr.acoustic_delay_ms(1):.2f}, {2 * mr.acoustic_delay_ms(1):.1f}', '2.91, 5.8')
        self.assertEqual(f'{mr.acoustic_delay_ms(30, -10) - mr.acoustic_delay_ms(30, 35):.1f}', '7.1')
        self.assertEqual([round((taps - 1) / 2 / 48, 3) for taps in (1025, 2049)], [10.667, 21.333])

    def test_fields_and_limits_are_documented(self):
        for kind in (mr.Zone, mr.Group):
            for name in kind.__dataclass_fields__:
                self.assertIn(f'`{name}`', DOC_TEXT)
        for name in (*mr.SKEW_CLASSES, *mr.LINKS, *mr.PLACEMENTS, 'UNSAFE_DSP_DELAY',
                     *(f'UNSAFE_{name.upper()}' for name in mr.SAFETY_LIMITS)):
            self.assertIn(f'`{name}`', DOC_TEXT)

    def test_no_host_values_and_no_external_links(self):
        self.assertNotRegex(DOC_TEXT, r'/home/|https?://|\b\d{1,3}(\.\d{1,3}){3}\b')


class ModuleTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'http'})

    def test_imports_alone_and_silently(self):
        done = subprocess.run([sys.executable, '-B', '-S', '-c', 'import garage_audio.multiroom_clock_sync_engine'],
                              cwd=ROOT, capture_output=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b'', b''))

    def test_touches_the_system_only_for_a_broken_pipe(self):
        used = {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'devnull', 'O_WRONLY', 'dup2', 'close'})

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'multiroom_clock_sync_engine.py'"), 1)


if __name__ == '__main__':
    unittest.main()
