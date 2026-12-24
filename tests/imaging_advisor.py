"""Stereo imaging advisor: geometry, levels, comb filter, Haas zones, symmetry, the audit and the examples of its guide.

Synthetic only: nothing here opens a sound device or a network socket. The expected geometry is computed here from first
principles, not with the helpers of the module. Run it with PYTHONPATH=. python3 -B tests/imaging_advisor.py.
"""
import ast
import builtins
import contextlib
import copy
import io
import json
import math
import re
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import cli
from garage_audio import imaging_advisor as ia
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

GUIDE = ROOT / 'docs/imaging-advisor.md'
C = 343.0
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, None, '2', [2], {}, 10 ** 400)
SURFACES = ('left_wall', 'right_wall', 'front_wall', 'back_wall', 'floor', 'ceiling')
ALL_ABSORBED = dict.fromkeys(SURFACES, 1.0)


def at(x, y, z=1.2):
    return {'x_m': x, 'y_m': y, 'z_m': z}


def setup_of(left, right, listener, room=(6.0, 4.0, 2.5), **options):
    return {'room': dict(zip(('length_m', 'width_m', 'height_m'), room)), 'speakers': {'left': left, 'right': right},
            'listener': listener, **options}


def symmetric(**options):
    """An equilateral triangle in the middle of the room."""
    return setup_of(at(1.0, 0.8), at(3.0, 0.8), at(2.0, 0.8 + math.sqrt(3)), **options)


def asymmetric(**options):
    """Everything differs between the channels, the heights too."""
    return setup_of(at(0.7, 0.5, 1.0), at(3.1, 0.9, 1.4), at(1.6, 3.1, 1.25), **options)


BENCH = {'workbench_height_m': 0.9}
CUSTOM = {'absorption': {'left_wall': 0.6, 'floor': 0.35}, 'speed_of_sound_mps': 346.0}


def xyz(point):
    return point['x_m'], point['y_m'], point['z_m']


def planes_of(payload):
    room = payload['room']
    planes = {'left_wall': (0, 0.0), 'right_wall': (0, room['width_m']), 'front_wall': (1, 0.0),
              'back_wall': (1, room['length_m']), 'floor': (2, 0.0), 'ceiling': (2, room['height_m'])}
    if 'workbench_height_m' in payload:
        planes['workbench'] = (2, payload['workbench_height_m'])
    return planes


def bounce(payload, side, surface):
    """(direct, reflected, mirror point) by similar triangles: the distances to the plane divide the way along it."""
    source, seat = xyz(payload['speakers'][side]), xyz(payload['listener'])
    axis, plane = planes_of(payload)[surface]
    a, b = abs(source[axis] - plane), abs(seat[axis] - plane)
    point = [s + (e - s) * a / (a + b) for s, e in zip(source, seat)]
    point[axis] = plane
    along = sum((s - e) ** 2 for index, (s, e) in enumerate(zip(source, seat)) if index != axis)
    return math.sqrt(sum((s - e) ** 2 for s, e in zip(source, seat))), math.sqrt(along + (a + b) ** 2), point


def floor_bounce(excess, direct=4.0, speed=300.0, **options):
    """A setup whose left floor reflection has exactly this excess path."""
    height = math.sqrt(2 * direct * excess + excess ** 2) / 2
    return setup_of(at(4.0, 1.0, height), at(5.0, 1.0, height), at(4.0, 1.0 + direct, height), (10.0, 8.0, 12.0),
                    speed_of_sound_mps=speed, **options)


def with_paths(left_m, right_m, half=1.0, speed=300.0):
    """A setup with these direct paths and the seat in the middle."""
    return setup_of(at(4.0 - half, 6.0 - math.sqrt(left_m ** 2 - half ** 2)),
                    at(4.0 + half, 6.0 - math.sqrt(right_m ** 2 - half ** 2)), at(4.0, 6.0), (10.0, 8.0, 3.0),
                    speed_of_sound_mps=speed)


def find(report, side, surface):
    return next(item for item in report['reflections'] if (item['speaker'], item['surface']) == (side, surface))


def replaced(value, path, new):
    """A deep copy with the value at ``path`` replaced."""
    value = copy.deepcopy(value)
    target = value
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = new
    return value


def walk(value, path=()):
    """(path, value) of everything in a JSON value."""
    yield path, value
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, item in items:
        yield from walk(item, (*path, key))


def round_trip(value):
    return json.loads(json.dumps(value, allow_nan=False))


early, stereo, audit = ia.analyze_early_reflections, ia.evaluate_stereo_symmetry, ia.audit_imaging_plan


class Geometry(unittest.TestCase):
    def test_image_source_of_every_surface(self):
        for payload in (symmetric(), asymmetric(), symmetric(**BENCH), asymmetric(**BENCH, **CUSTOM)):
            report, speed = early(payload), payload.get('speed_of_sound_mps', C)
            planes = planes_of(payload)
            self.assertEqual([(item['speaker'], item['surface']) for item in report['reflections']],
                             [(side, surface) for side in ('left', 'right') for surface in planes])
            size = (payload['room']['width_m'], payload['room']['length_m'], payload['room']['height_m'])
            for item in report['reflections']:
                with self.subTest(speaker=item['speaker'], surface=item['surface'], speed=speed):
                    direct, reflected, point = bounce(payload, item['speaker'], item['surface'])
                    self.assertAlmostEqual(item['d_direct_m'], direct, delta=6e-5)
                    self.assertAlmostEqual(item['d_ref_m'], reflected, delta=6e-5)
                    self.assertAlmostEqual(item['excess_path_m'], reflected - direct, delta=6e-5)
                    self.assertGreaterEqual(item['excess_path_m'], 0)
                    self.assertAlmostEqual(item['delay_ms'], 1000 * (reflected - direct) / speed, delta=6e-5)
                    mirror = xyz(item['mirror_point'])
                    for value, expected, limit in zip(mirror, point, size):
                        self.assertAlmostEqual(value, expected, delta=6e-5)
                        self.assertTrue(0 <= value <= limit)
                    axis, plane = planes[item['surface']]
                    self.assertEqual(mirror[axis], plane)

    def test_path_over_the_mirror_point_is_the_reflected_path(self):
        payload = asymmetric()
        for item in early(payload)['reflections']:
            point = xyz(item['mirror_point'])
            path = math.dist(xyz(payload['speakers'][item['speaker']]), point) + math.dist(point, xyz(payload['listener']))
            self.assertAlmostEqual(path, item['d_ref_m'], delta=2e-4)

    def test_a_symmetric_setup_mirrors(self):
        report, opposite = early(symmetric()), {'left_wall': 'right_wall', 'right_wall': 'left_wall'}
        for surface in SURFACES:
            left, right = find(report, 'left', surface), find(report, 'right', opposite.get(surface, surface))
            for name in ('d_direct_m', 'd_ref_m', 'delay_ms', 'relative_level_db', 'f_null_1_hz'):
                self.assertEqual(left[name], right[name])
            self.assertAlmostEqual(left['mirror_point']['x_m'] + right['mirror_point']['x_m'], 4.0, places=3)

    def test_known_floor_bounce(self):
        # Direct 4 m, 1.5 m high: the image is 3 m below, so the reflected path is 5 m (3-4-5).
        payload = setup_of(at(4, 1, 1.5), at(6, 1, 1.5), at(4, 5, 1.5), (10, 8, 3))
        item = find(early(payload), 'left', 'floor')
        self.assertEqual((item['d_direct_m'], item['d_ref_m'], item['excess_path_m']), (4.0, 5.0, 1.0))
        self.assertEqual(item['mirror_point'], at(4.0, 3.0, 0.0))
        self.assertEqual((item['f_null_1_hz'], item['f_peak_1_hz']), (171.5, 343.0))

    def test_points_at_the_edge_of_the_room(self):
        payload = setup_of(at(0.05, 0.05, 0.05), at(1.45, 0.05, 1.75), at(1.45, 1.45, 0.05), (1.5, 1.5, 1.8))
        for item in early(payload)['reflections']:
            self.assertGreaterEqual(item['excess_path_m'], 0)
        self.assertTrue(audit(early(payload))['ok'])


class LevelsAndCombFilter(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(ia.DEFAULT_ABSORPTION, {
            'left_wall': 0.05, 'right_wall': 0.05, 'front_wall': 0.05, 'back_wall': 0.05, 'floor': 0.03, 'ceiling': 0.05,
            'workbench': 0.10})
        self.assertEqual(early(symmetric(**BENCH))['absorption_used'], ia.DEFAULT_ABSORPTION)
        self.assertNotIn('workbench', early(symmetric())['absorption_used'])
        self.assertEqual(early(symmetric())['speed_of_sound_mps'], C)

    def test_level_and_comb_filter_formulas(self):
        for payload in (symmetric(), asymmetric(**BENCH, **CUSTOM), asymmetric(speed_of_sound_mps=300, absorption={})):
            absorption = {**ia.DEFAULT_ABSORPTION, **payload.get('absorption', {})}
            speed = payload.get('speed_of_sound_mps', C)
            for item in early(payload)['reflections']:
                with self.subTest(speaker=item['speaker'], surface=item['surface'], speed=speed):
                    direct, reflected, _ = bounce(payload, item['speaker'], item['surface'])
                    alpha, excess = absorption[item['surface']], reflected - direct
                    level = 20 * math.log10(direct / reflected) + 10 * math.log10(1 - alpha)
                    amplitude = direct / reflected * math.sqrt(1 - alpha)
                    self.assertEqual(item['absorption'], alpha)
                    self.assertAlmostEqual(item['relative_level_db'], level, delta=6e-4)
                    self.assertLess(item['relative_level_db'], 0)
                    self.assertIs(item['fully_absorbed'], False)
                    self.assertAlmostEqual(item['f_null_1_hz'], speed / (2 * excess), delta=6e-3)
                    self.assertAlmostEqual(item['f_peak_1_hz'], speed / excess, delta=6e-3)
                    self.assertAlmostEqual(item['cancellation_depth_db'], 20 * math.log10(1 - amplitude), delta=6e-4)
                    self.assertAlmostEqual(item['constructive_peak_db'], 20 * math.log10(1 + amplitude), delta=6e-4)

    def test_absorption_changes_only_its_surface(self):
        before, after = early(symmetric()), early(symmetric(absorption={'floor': 0.5}))
        for old, new in zip(before['reflections'], after['reflections']):
            if old['surface'] == 'floor':
                drop = 10 * math.log10((1 - 0.5) / (1 - 0.03))
                self.assertAlmostEqual(new['relative_level_db'] - old['relative_level_db'], drop, delta=2e-3)
                self.assertEqual(new['delay_ms'], old['delay_ms'])
            else:
                self.assertEqual(new, old)

    def test_full_absorption_has_no_level(self):
        report = early(symmetric(absorption=ALL_ABSORBED))
        for item in report['reflections']:
            self.assertIsNone(item['relative_level_db'])
            self.assertIs(item['fully_absorbed'], True)
            self.assertIs(item['prioritized'], False)
            self.assertEqual((item['cancellation_depth_db'], item['constructive_peak_db']), (0.0, 0.0))
        self.assertEqual((report['prioritized'], report['verdict'], report['summary']['strongest']),
                         ([], 'well_controlled', None))
        self.assertNotIn('inf', json.dumps(report, allow_nan=False).lower())
        self.assertTrue(audit(round_trip(report))['ok'])

    def test_speed_of_sound(self):
        slow, fast = early(asymmetric(speed_of_sound_mps=300)), early(asymmetric(speed_of_sound_mps=400))
        for a, b in zip(slow['reflections'], fast['reflections']):
            self.assertAlmostEqual(a['delay_ms'] / b['delay_ms'], 4 / 3, places=3)
            self.assertAlmostEqual(b['f_null_1_hz'] / a['f_null_1_hz'], 4 / 3, places=3)
            for name in ('d_ref_m', 'relative_level_db', 'mirror_point', 'cancellation_depth_db'):
                self.assertEqual(a[name], b[name])
        self.assertAlmostEqual(stereo(asymmetric(speed_of_sound_mps=300))['itd_ms']
                               / stereo(asymmetric(speed_of_sound_mps=400))['itd_ms'], 4 / 3, places=3)

    def test_nearly_no_excess_path(self):
        # A grazing workbench: no useful null, and the cancellation stays finite.
        payload = symmetric(workbench_height_m=1.1999, absorption={'workbench': 0})
        item = find(early(payload), 'left', 'workbench')
        self.assertIsNone(item['f_null_1_hz'])
        self.assertIsNone(item['f_peak_1_hz'])
        self.assertEqual(item['cancellation_depth_db'], -60.0)
        self.assertTrue(audit(round_trip(early(payload)))['ok'])


class HaasZones(unittest.TestCase):
    CASES = ((0.999, 'summing'), (1.0, 'severe_comb_filtering'), (4.999, 'severe_comb_filtering'),
             (5.0, 'early_image_shift'), (19.999, 'early_image_shift'), (20.0, 'spaciousness_haas_boundary'),
             (34.999, 'spaciousness_haas_boundary'), (35.0, 'spaciousness_haas_boundary'), (35.001, 'discrete_echo'))

    def test_boundaries(self):
        for delay, zone in self.CASES:
            with self.subTest(delay=delay):
                report = early(floor_bounce(delay * 0.3))  # 300 m/s is 0.3 m per ms
                item = find(report, 'left', 'floor')
                self.assertEqual((item['delay_ms'], item['haas_zone']), (delay, zone))
                self.assertTrue(audit(round_trip(report))['ok'])

    def test_zone_counts(self):
        for payload in (symmetric(**BENCH), floor_bounce(10.6)):
            report = early(payload)
            counts = report['summary']['zone_counts']
            self.assertEqual(set(counts), {zone for _, zone in self.CASES})
            for zone, count in counts.items():
                self.assertEqual(count, sum(item['haas_zone'] == zone for item in report['reflections']))
            self.assertEqual(sum(counts.values()), report['summary']['reflection_count'])

    def test_strong_echo_warning(self):
        def echoes(**options):
            return [text for text in early(floor_bounce(10.6, direct=8.0, **options))['warnings'] if 'echo' in text]
        self.assertEqual(len(echoes()), 1)
        self.assertIn('left speaker, floor', echoes()[0])
        self.assertEqual(echoes(absorption=ALL_ABSORBED), [])


class Prioritized(unittest.TestCase):
    def test_selection_order_and_fields(self):
        payloads = (symmetric(), asymmetric(**BENCH), asymmetric(**CUSTOM), floor_bounce(6.0), floor_bounce(10.6),
                    symmetric(absorption={'floor': 0.95, 'ceiling': 0.99}))
        for payload in payloads:
            report = early(payload)
            expected = {(item['speaker'], item['surface']) for item in report['reflections']
                        if item['delay_ms'] <= 20 and item['relative_level_db'] >= -15}
            listed = report['prioritized']
            self.assertEqual({(item['speaker'], item['surface']) for item in listed}, expected)
            self.assertEqual(len(listed), len(expected))
            self.assertEqual([item['rank'] for item in listed], list(range(1, len(listed) + 1)))
            levels = [item['relative_level_db'] for item in listed]
            self.assertEqual(levels, sorted(levels, reverse=True))
            for item in listed:
                source = find(report, item['speaker'], item['surface'])
                self.assertTrue(source['prioritized'])
                for name in set(item) - {'rank', 'recommendations'}:
                    self.assertEqual(item[name], source[name])
                self.assertTrue(item['recommendations'])

    def test_limits_are_included(self):
        for delay, listed in ((20.0, True), (20.001, False)):
            self.assertIs(find(early(floor_bounce(delay * 0.3)), 'left', 'floor')['prioritized'], listed)
        for level, listed in ((-15.0, True), (-15.002, False)):
            alpha = 1 - 10 ** ((level - 20 * math.log10(4.0 / 5.5)) / 10)
            item = find(early(floor_bounce(1.5, absorption={'floor': alpha})), 'left', 'floor')
            self.assertEqual((item['relative_level_db'], item['prioritized']), (level, listed))

    def test_advice_is_physical_and_never_a_boost(self):
        words = {'floor': 'rug', 'ceiling': 'cloud', 'workbench': 'desk pad', 'front_wall': 'front wall',
                 'back_wall': 'back wall', 'left_wall': 'left wall', 'right_wall': 'right wall'}
        seen = set()
        for payload in (symmetric(**BENCH), asymmetric(**BENCH)):
            for item in early(payload)['prioritized']:
                text = ' '.join(item['recommendations'])
                seen.add(item['surface'])
                self.assertIn(words[item['surface']], text)
                self.assertNotRegex(text.lower(), r'boost|\beq\b|equali[sz]|gain|turn up|\d ?db')
                self.assertIn(f'x {item["mirror_point"]["x_m"]:.2f}', text)
        self.assertEqual(seen, set(words))
        self.assertIn('Never boost a null', early(symmetric())['safety_rule'])

    def test_verdicts(self):
        self.assertEqual(early(symmetric())['verdict'], 'comb_filtering_risk')
        only_side = {**ALL_ABSORBED, 'left_wall': 0.05}
        report = early(setup_of(at(2.5, 0.8), at(4.5, 0.8), at(3.5, 2.5), (6, 7, 2.5), absorption=only_side))
        self.assertEqual(report['verdict'], 'early_reflections_present')
        self.assertEqual(early(symmetric(absorption=ALL_ABSORBED))['verdict'], 'well_controlled')

    def test_workbench_needs_speaker_and_ears_above_it(self):
        def benches(left=1.2, right=1.2, ear=1.2, height=0.9):
            report = early(setup_of(at(1, 0.8, left), at(3, 0.8, right), at(2, 2.5, ear), workbench_height_m=height))
            self.assertTrue(audit(round_trip(report))['ok'])
            skipped = [text for text in report['warnings'] if 'not modelled' in text]
            sides = [item['speaker'] for item in report['reflections'] if item['surface'] == 'workbench']
            self.assertEqual(bool(skipped), len(sides) < 2)
            return sides
        self.assertEqual(benches(), ['left', 'right'])
        self.assertEqual(benches(left=0.8), ['right'])
        self.assertEqual(benches(right=0.9), ['left'])  # level with the top is not above it
        self.assertEqual(benches(ear=0.8), [])
        self.assertEqual(benches(height=1.5), [])


class Symmetry(unittest.TestCase):
    def test_symmetric(self):
        report = stereo(symmetric())
        self.assertEqual((report['delta_d_lr_m'], report['itd_ms'], report['ild_db'], report['delta_t_sidewall_diff_ms'],
                          report['sidewall_level_diff_db'], report['seat_offset_cm']), (0,) * 6)
        self.assertEqual((report['earlier_speaker'], report['louder_speaker'], report['verdict']), (None, None, 'symmetric'))
        self.assertEqual(report['phantom_center'], {'shift_direction': 'centre', 'severity': 'negligible'})
        self.assertEqual(report['recommended_delay_ms'], {'left': 0.0, 'right': 0.0})
        self.assertEqual(report['recommended_trim_db'], {'left': 0.0, 'right': 0.0})
        self.assertAlmostEqual(report['stereo_angle_deg'], 60, delta=0.01)
        self.assertIs(report['angle_ok'], True)
        self.assertEqual((report['warnings'], report['recommendations']), ([], []))

    def test_signs_and_corrections(self):
        for seat_x, near, far, sign in ((1.7, 'left', 'right', -1), (2.3, 'right', 'left', 1)):
            with self.subTest(near=near):
                payload = setup_of(at(1, 0.8), at(3, 0.8), at(seat_x, 2.6))
                report = stereo(payload)
                paths = {side: math.dist(xyz(payload['speakers'][side]), xyz(payload['listener']))
                         for side in ('left', 'right')}
                self.assertAlmostEqual(report['delta_d_lr_m'], paths['left'] - paths['right'], delta=6e-5)
                self.assertAlmostEqual(report['itd_ms'], 1000 * (paths['left'] - paths['right']) / C, delta=6e-5)
                self.assertAlmostEqual(report['ild_db'], 20 * math.log10(paths['right'] / paths['left']), delta=6e-4)
                self.assertEqual(math.copysign(1, report['itd_ms']), sign)
                self.assertEqual(math.copysign(1, report['ild_db']), -sign)
                self.assertEqual((report['earlier_speaker'], report['louder_speaker'],
                                  report['phantom_center']['shift_direction']), (near, near, near))
                delay, trim = report['recommended_delay_ms'], report['recommended_trim_db']
                self.assertEqual((delay[far], trim[far]), (0.0, 0.0))
                self.assertGreater(delay[near], 0)
                self.assertLess(trim[near], 0)
                # With the correction both channels arrive together and equally loud.
                self.assertAlmostEqual(1000 * paths[near] / C + delay[near], 1000 * paths[far] / C, delta=2e-4)
                self.assertAlmostEqual(trim[near] - 20 * math.log10(paths[near]), -20 * math.log10(paths[far]), delta=1e-3)
                self.assertAlmostEqual(report['seat_offset_cm'], 100 * (2.0 - seat_x), delta=0.06)
                self.assertIn('to the ' + far, ' '.join(report['recommendations']))
                self.assertEqual(report['verdict'], 'asymmetric')

    def test_seat_offset_equalizes_the_paths(self):
        payload = asymmetric()
        offset = stereo(payload)['seat_offset_cm']
        moved = replaced(payload, ('listener', 'x_m'), payload['listener']['x_m'] + offset / 100)
        self.assertLess(abs(stereo(moved)['delta_d_lr_m']), 0.001)

    def test_no_seat_offset_inside_the_room(self):
        report = stereo(setup_of(at(1, 0.5), at(1.5, 3), at(2, 3.5)))
        self.assertIsNone(report['seat_offset_cm'])
        self.assertIn('Best: place both speakers equally far from the seat', report['recommendations'])
        self.assertTrue(audit(round_trip(report))['ok'])

    def test_severity_limits(self):
        for itd, severity in ((0.0, 'negligible'), (0.099, 'negligible'), (0.1, 'slight'), (0.299, 'slight'),
                              (0.3, 'moderate'), (0.699, 'moderate'), (0.7, 'severe')):
            report = stereo(with_paths(4.0, 4.0 + 0.3 * itd))
            self.assertEqual((abs(report['itd_ms']), report['phantom_center']['severity']), (itd, severity))
        # Close to the speakers and with fast sound the level difference decides.
        for ild, severity in ((0.499, 'negligible'), (0.5, 'slight'), (1.499, 'slight'), (1.5, 'moderate'),
                              (2.999, 'moderate'), (3.0, 'severe')):
            report = stereo(with_paths(0.5, 0.5 * 10 ** (ild / 20), half=0.3, speed=400.0))
            self.assertEqual((report['ild_db'], report['phantom_center']['severity']), (ild, severity))

    def test_verdict_follows_the_severity(self):
        for itd, verdict in ((0.05, 'symmetric'), (0.2, 'slightly_asymmetric'), (0.5, 'asymmetric'), (0.8, 'asymmetric')):
            self.assertEqual(stereo(with_paths(4.0, 4.0 + 0.3 * itd))['verdict'], verdict)

    def test_angle(self):
        def angle(half, depth):
            return stereo(setup_of(at(4 - half, 1), at(4 + half, 1), at(4, 1 + depth), (10, 8, 2.5)))
        for half, depth, word in ((0.5, 3, 'narrow'), (1, math.sqrt(3), None), (2, 1.5, 'wide')):
            report = angle(half, depth)
            self.assertAlmostEqual(report['stereo_angle_deg'], 2 * math.degrees(math.atan(half / depth)), delta=0.006)
            self.assertIs(report['angle_ok'], word is None)
            texts = [text for text in report['warnings'] if 'stereo angle' in text]
            self.assertEqual(len(texts), word is not None)
            if word:
                self.assertIn(word, texts[0])
                self.assertIn('apart' if word == 'narrow' else 'together', ' '.join(report['recommendations']))
        for degrees, ok in ((54.9, False), (55.1, True), (64.9, True), (65.1, False)):
            self.assertIs(angle(1, 1 / math.tan(math.radians(degrees / 2)))['angle_ok'], ok)

    def test_angle_is_seen_from_above(self):
        payload = asymmetric()
        (lx, ly, _), (rx, ry, _) = (xyz(payload['speakers'][side]) for side in ('left', 'right'))
        x, y, _ = xyz(payload['listener'])
        a, b = (lx - x, ly - y), (rx - x, ry - y)
        cosine = (a[0] * b[0] + a[1] * b[1]) / (math.hypot(*a) * math.hypot(*b))
        self.assertAlmostEqual(stereo(payload)['stereo_angle_deg'], math.degrees(math.acos(cosine)), delta=0.006)

    def test_side_walls(self):
        # Centred between the speakers, but the left wall is 1 m nearer than the right one.
        payload = setup_of(at(1, 0.8), at(3, 0.8), at(2, 2.5), (6, 5, 2.5))
        report = stereo(payload)
        delays = {}
        for side in ('left', 'right'):
            direct, reflected, _ = bounce(payload, side, side + '_wall')
            delays[side] = 1000 * (reflected - direct) / C
            self.assertAlmostEqual(report['sidewall_delays_ms'][side], delays[side], delta=6e-5)
        self.assertAlmostEqual(report['delta_t_sidewall_diff_ms'], delays['left'] - delays['right'], delta=2e-4)
        self.assertLess(report['delta_t_sidewall_diff_ms'], -0.5)
        self.assertGreater(report['sidewall_level_diff_db'], 0)
        self.assertEqual((report['itd_ms'], report['verdict']), (0.0, 'slightly_asymmetric'))
        self.assertIn('1.50 m each', ' '.join(report['recommendations']))

    def test_side_wall_absorption(self):
        for alpha, difference in ((0.9, 10 * math.log10(0.1 / 0.95)), (1.0, None)):
            report = stereo(symmetric(absorption={'left_wall': alpha}))
            if difference is None:
                self.assertIsNone(report['sidewall_level_diff_db'])
            else:
                self.assertAlmostEqual(report['sidewall_level_diff_db'], difference, delta=2e-3)
            self.assertEqual(report['verdict'], 'slightly_asymmetric')
            self.assertIn('One side wall reflects much more than the other', report['warnings'])
        both = stereo(symmetric(absorption={'left_wall': 1, 'right_wall': 1}))
        self.assertEqual((both['sidewall_level_diff_db'], both['verdict']), (None, 'symmetric'))

    def test_mirroring_the_room_swaps_the_channels(self):
        payload = asymmetric()
        width = payload['room']['width_m']

        def flip(point):
            return {**point, 'x_m': width - point['x_m']}
        mirrored = {**payload, 'listener': flip(payload['listener']), 'speakers': {
            'left': flip(payload['speakers']['right']), 'right': flip(payload['speakers']['left'])}}
        one, other = stereo(payload), stereo(mirrored)
        for name in ('itd_ms', 'ild_db', 'delta_t_sidewall_diff_ms', 'seat_offset_cm'):
            self.assertAlmostEqual(one[name], -other[name], places=3)
        for name in ('recommended_delay_ms', 'recommended_trim_db'):
            self.assertEqual((one[name]['left'], one[name]['right']), (other[name]['right'], other[name]['left']))
        self.assertEqual(one['verdict'], other['verdict'])


class Validation(unittest.TestCase):
    def refuses(self, payload, message='', functions=(early, stereo)):
        for function in functions:
            with self.subTest(function=function.__name__, message=message):
                with self.assertRaises(ia.ImagingAdvisorError) as caught:
                    function(payload)
                self.assertEqual(caught.exception.code, 'invalid_argument')
                self.assertIn(message, caught.exception.message)
                self.assertEqual(ia.error_payload(caught.exception),
                                 {'code': 'invalid_argument', 'message': caught.exception.message})

    def test_not_a_number(self):
        payload = symmetric(absorption={'floor': 0.1}, speed_of_sound_mps=343)
        numbers = [path for path, value in walk(payload) if type(value) in (int, float)]
        self.assertEqual(len(numbers), 14)
        for path in numbers:
            for bad in NOT_NUMBERS:
                self.refuses(replaced(payload, path, bad), path[-1])
        for bad in NOT_NUMBERS:
            self.refuses(symmetric(workbench_height_m=bad), 'workbench_height_m', (early,))

    def test_missing_unknown_and_wrong_types(self):
        payload = symmetric(absorption={'floor': 0.1})
        for path, value in walk(payload):
            if not isinstance(value, dict):
                continue
            self.refuses(replaced(payload, (*path, 'secret_name'), 1))
            for bad in (None, [], 'text', 3):
                self.refuses(replaced(payload, path, bad) if path else bad)
            for key in value if path != ('absorption',) else ():
                broken = copy.deepcopy(payload)
                target = broken
                for step in path:
                    target = target[step]
                del target[key]
                if key != 'absorption':
                    self.refuses(broken, key)
        with self.assertRaises(ia.ImagingAdvisorError) as caught:
            early({**payload, 'secret_name': 1})
        self.assertNotIn('secret_name', caught.exception.message)

    def test_room_limits(self):
        for name, low, high in (('length_m', 1.5, 30), ('width_m', 1.5, 30), ('height_m', 1.8, 12)):
            for bad in (low - 0.01, high + 0.01, 0, -3):
                self.refuses(replaced(symmetric(), ('room', name), bad), f'room.{name}')
        early(setup_of(at(1, 1), at(29, 1), at(15, 20), (30, 30, 12)))

    def test_points_stay_clear_of_the_surfaces(self):
        for path in (('speakers', 'left'), ('speakers', 'right'), ('listener',)):
            for axis, size in (('x_m', 4.0), ('y_m', 6.0), ('z_m', 2.5)):
                for bad in (-1, 0, 0.049, size - 0.049, size, size + 1):
                    self.refuses(replaced(symmetric(), (*path, axis), bad), axis)

    def test_positions(self):
        self.refuses(setup_of(at(1.0, 0.8), at(1.29, 0.8), at(2, 2.5)), 'm apart')
        early(setup_of(at(1.0, 0.8), at(1.31, 0.8), at(2, 2.5)))
        self.refuses(setup_of(at(1, 0.8), at(3, 0.8), at(1, 1.09)), 'from both speakers')
        self.refuses(setup_of(at(1, 0.8), at(3, 0.8), at(3, 1.0)), 'from both speakers')
        self.refuses(setup_of(at(3, 0.8), at(1, 0.8), at(2, 2.5)), 'left.x_m')
        self.refuses(setup_of(at(2, 0.8, 0.5), at(2, 0.8, 2), at(2, 2.5)), 'left.x_m')
        for y in (0.4, 0.8, 1.0):  # behind, level with the left, level with the right
            self.refuses(setup_of(at(1, 0.8), at(3, 1.0), at(2, y)), 'listener.y_m')

    def test_options(self):
        for bad in (-0.01, 1.01):
            self.refuses(symmetric(absorption={'ceiling': bad}), 'absorption.ceiling')
        for bad in (299.9, 400.1, 0, -343):
            self.refuses(symmetric(speed_of_sound_mps=bad), 'speed_of_sound_mps')
        for bad in (0, 0.049, 2.451, 2.5, -1):
            self.refuses(symmetric(workbench_height_m=bad), 'workbench_height_m', (early,))
        self.refuses(symmetric(**BENCH), 'accepts only', (stereo,))

    def test_payload_is_not_changed_and_inputs_repeat_it(self):
        payload = symmetric(**BENCH, **CUSTOM)
        before = copy.deepcopy(payload)
        report = early(payload)
        self.assertEqual(payload, before)
        self.assertEqual(report['inputs'], payload)
        self.assertEqual(early(report['inputs']), report)


class Audit(unittest.TestCase):
    # The stereo comparison does not depend on these, so another value describes the same result.
    UNUSED = {('inputs', 'room', 'length_m'), ('inputs', 'room', 'height_m'), ('inputs', 'absorption', 'floor')}

    @classmethod
    def setUpClass(cls):
        cls.early = round_trip(early(asymmetric(**BENCH, **CUSTOM)))
        cls.stereo = round_trip(stereo(asymmetric(**CUSTOM)))

    def rejected(self, plan, *checks):
        result = audit(plan)
        self.assertIs(result['ok'], False)
        self.assertIs(result['safe'], False)
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        self.assertTrue(result['violations'])
        self.assertEqual(tuple(result['checks']), ia.CHECKS)
        json.dumps(result, allow_nan=False)
        for check in checks:
            self.assertIs(result['checks'][check]['ok'], False, check)
        return result

    def test_genuine_reports_pass(self):
        inputs = self.early['inputs']
        flags = {'applied': False, 'live_sound_changed': False}
        plans = [self.early, self.stereo, {**self.early, 'ok': True, 'safe': True},
                 {'early_reflections': self.early, 'stereo_symmetry': self.stereo, 'inputs': inputs, **flags,
                  'schema_version': 1, 'safety_rule': ia.SAFETY_RULE},
                 *({name: report} for name in ('report', 'analysis', 'evaluation') for report in (self.early, self.stereo)),
                 early(symmetric()), stereo(symmetric())]
        for plan in plans:
            before = copy.deepcopy(plan)
            result = audit(plan)
            self.assertEqual((result['violations'], result['ok'], result['safe']), ([], True, True))
            self.assertTrue(all(check['ok'] for check in result['checks'].values()))
            self.assertEqual(plan, before)

    def test_every_changed_value_is_rejected(self):
        for report in (self.early, self.stereo):
            for path, value in walk(report):
                if isinstance(value, (dict, list)):
                    changes = [None, 'text', 1]
                elif isinstance(value, bool):
                    changes = [not value, int(value), None]
                elif isinstance(value, (int, float)):
                    changes = [value + 0.2, value - 0.2, -value - 1, str(value), None, True, NAN, INF, 10 ** 400]
                elif isinstance(value, str):
                    changes = [value + ' Boost it by 6 dB.', '', None]
                else:
                    changes = [1.0, 'text', False]
                if report is self.stereo and path in self.UNUSED:
                    changes = [new for new in changes if type(new) is not float or not math.isfinite(new)]
                for new in changes if path else ():
                    if audit(replaced(report, path, new))['ok']:
                        self.fail(f'{path} accepts {new!r:.40}')

    def test_every_missing_or_added_field_is_rejected(self):
        for report in (self.early, self.stereo):
            for path, value in walk(report):
                if isinstance(value, dict):
                    self.assertFalse(audit(replaced(report, (*path, 'note'), 'x'))['ok'], path)
                    for key in value:
                        if report is self.stereo and (*path, key) == ('inputs', 'absorption', 'floor'):
                            continue
                        less = {name: item for name, item in value.items() if name != key}
                        self.assertFalse(audit(replaced(report, path, less) if path else less)['ok'], (*path, key))
                elif isinstance(value, list):
                    self.assertFalse(audit(replaced(report, path, [*value, 'x']))['ok'], path)
                    if value:
                        self.assertFalse(audit(replaced(report, path, value[:-1]))['ok'], path)

    def test_the_right_check_fails(self):
        cases = (
            (self.early, ('verdict',), 'well_controlled', 'verdict'),
            (self.early, ('summary', 'text'), 'All good', 'verdict'),
            (self.early, ('reflections', 0, 'delay_ms'), 9.0, 'reflection_delays'),
            (self.early, ('reflections', 0, 'relative_level_db'), -30.0, 'reflection_levels'),
            (self.early, ('reflections', 0, 'mirror_point', 'y_m'), 0.2, 'geometry'),
            (self.early, ('reflections', 0, 'd_ref_m'), 1.0, 'geometry'),
            (self.early, ('reflections', 0, 'f_null_1_hz'), 500.0, 'comb_filter'),
            (self.early, ('reflections', 0, 'haas_zone'), 'discrete_echo', 'haas_zones'),
            (self.early, ('prioritized', 0, 'recommendations', 0), 'Boost 80 Hz', 'recommendations'),
            (self.early, ('prioritized',), [], 'recommendations'),
            (self.early, ('inputs', 'room', 'width_m'), 99, 'inputs'),
            (self.early, ('inputs', 'room', 'width_m'), 4.1, 'geometry'),
            (self.early, ('report_type',), 'stereo_symmetry', 'inputs'),
            (self.early, ('report_type',), 'other', 'structure'),
            (self.stereo, ('itd_ms',), 0.0, 'stereo_symmetry'),
            (self.stereo, ('phantom_center', 'severity'), 'negligible', 'stereo_symmetry'),
            (self.stereo, ('seat_offset_cm',), 0.0, 'recommendations'),
            (self.stereo, ('verdict',), 'symmetric', 'verdict'),
        )
        for report, path, new, check in cases:
            with self.subTest(path=path, new=new):
                self.rejected(replaced(report, path, new), check)

    def test_flags(self):
        for name, check in (('applied', 'applied_flag'), ('live_sound_changed', 'live_sound_flag')):
            for report in (self.early, self.stereo):
                for bad in (True, 1, 0, None, 'false'):
                    self.rejected({**report, name: bad}, check)
                    self.rejected({'report': report, name: bad}, check)
                self.rejected({key: value for key, value in report.items() if key != name}, check)

    def test_dangerous_advice(self):
        for side in ('left', 'right'):
            self.rejected(replaced(self.stereo, ('recommended_delay_ms', side), -0.5), 'negative_delays')
            self.rejected(replaced(self.stereo, ('recommended_trim_db', side), 0.5), 'eq_boosts')
            self.rejected(replaced(self.stereo, ('recommended_trim_db', side), '+3 dB'), 'eq_boosts')
        for extra, check in (({'eq': [{'gain_db': 3.0}]}, 'eq_boosts'), ({'boost': 6}, 'eq_boosts'),
                             ({'delay_ms': -1}, 'negative_delays'), ({'apply_now': True}, 'live_sound_flag'),
                             ({'playback_started': True}, 'live_sound_flag'), ({'preamp': 1}, 'eq_boosts')):
            self.rejected({**self.early, **extra}, check)
            self.rejected({'report': self.early, **extra}, check)

    def test_wrapper_fields_are_checked_too(self):
        for name, bad in (('safety_rule', 'Boost the null by 6 dB'), ('schema_version', 99), ('schema_version', True),
                          ('ok', 'Boost 80 Hz'), ('safe', 1), ('note', 'x'), ('inputs', None), ('analysis', []),
                          ('inputs', symmetric())):
            self.rejected({'report': self.early, name: bad})
        for name in ('ok', 'safe'):
            self.rejected({**self.early, name: 'Boost 80 Hz'}, 'structure')
        self.rejected({'stereo_symmetry': self.early}, 'structure')
        self.rejected({'report': {'report': self.early}}, 'structure')

    def test_not_a_report(self):
        for plan in (None, True, 3, NAN, 'text', [], [self.early], (), {}, {1: 2}, {'inputs': symmetric()}, symmetric(),
                     object(), b'x'):
            self.rejected(plan, 'structure')

    def test_not_finite_and_huge_numbers(self):
        for bad in (NAN, INF, -INF, 10 ** 400, -10 ** 400, 1e10):
            self.rejected(replaced(self.early, ('reflections', 0, 'delay_ms'), bad), 'finite_numbers')
            self.rejected(replaced(self.stereo, ('inputs', 'room', 'width_m'), bad), 'finite_numbers')

    def test_oversized_deep_cyclic_and_hostile(self):
        deep = 0
        for _ in range(5000):
            deep = {'a': deep}
        cycle = {}
        cycle['report'] = cycle

        class Hostile(dict):
            def items(self):
                raise RuntimeError('no')

        for plan in ({**self.early, 'x': deep}, {'report': [0] * 60_000}, {'report': [[0] * 300] * 300}, cycle,
                     Hostile(self.early), {'report': Hostile(self.early)}):
            self.rejected(plan, 'structure')

    def test_messages_do_not_repeat_the_plan(self):
        result = self.rejected({**self.early, 'private-word': 'private-word', 'verdict': 'private-word'})
        self.assertNotIn('private-word', json.dumps(result))


class ReadOnly(unittest.TestCase):
    def test_every_result_is_marked(self):
        report, other = early(asymmetric(**BENCH)), stereo(asymmetric())
        for result in (report, other, audit(report), audit(other), audit(None)):
            self.assertIs(result['applied'], False)
            self.assertIs(result['live_sound_changed'], False)
            self.assertEqual(round_trip(result), result)

    def test_imports_and_calls(self):
        tree = ast.parse(Path(ia.__file__).read_text(encoding='utf-8'))
        plain, package, calls = set(), set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                plain |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                package |= {(node.level, node.module, alias.name) for alias in node.names}
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                calls.add(node.func.id)
        self.assertEqual(plain, {'math', 're'})
        # From the package only two constants, no functions.
        self.assertEqual(package, {(1, 'room_acoustics', 'SPEED_MPS'), (1, 'room_acoustics', 'SPEED_OF_SOUND_MPS')})
        self.assertFalse(calls & {'open', 'exec', 'eval', 'compile', 'input', 'print', '__import__'})

    def test_only_the_standard_library_is_needed(self):
        # -I -S: no site-packages, so a third-party import anywhere below the module fails.
        code = 'import sys; sys.path.insert(0, sys.argv[1]); import garage_audio.imaging_advisor'
        done = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(ROOT)], capture_output=True, text=True,
                              timeout=60, check=False)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))

    def test_nothing_is_opened(self):
        refuse = mock.Mock(side_effect=AssertionError('opened something'))
        with mock.patch.object(builtins, 'open', refuse), mock.patch.object(socket, 'socket', refuse), \
                mock.patch.object(subprocess, 'Popen', refuse):
            self.assertTrue(audit(early(asymmetric(**BENCH)))['ok'])
            self.assertTrue(audit(stereo(asymmetric()))['ok'])
        refuse.assert_not_called()


class Guide(unittest.TestCase):
    """A comment ``<!-- example: NAME KIND -->`` marks the next ``json`` block of the guide.

    KIND is ``input``, or the report type of an excerpt from the result for that input. An excerpt may leave out fields and
    the end of a list; what it shows must be exact.
    """
    FUNCTIONS = {'early_reflections': early, 'stereo_symmetry': stereo}

    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text(encoding='utf-8')
        cls.blocks = {(name, kind): json.loads(body) for name, kind, body in re.findall(
            r'<!-- example: (\S+) (\S+) -->\n+```json\n(.*?)\n```', cls.text, re.S)}

    def shows(self, excerpt, actual, path):
        if isinstance(excerpt, dict):
            self.assertIsInstance(actual, dict, path)
            for name, value in excerpt.items():
                self.assertIn(name, actual, path)
                self.shows(value, actual[name], f'{path}.{name}')
        elif isinstance(excerpt, list):
            self.assertLessEqual(len(excerpt), len(actual), path)
            for index, value in enumerate(excerpt):
                self.shows(value, actual[index], f'{path}[{index}]')
        else:
            self.assertEqual((type(excerpt), excerpt), (type(actual), actual), path)

    def test_examples(self):
        self.assertEqual(len(self.blocks), self.text.count('```json'), 'a json block has no marker')
        self.assertEqual({name for name, _ in self.blocks}, {'bare-garage', 'workbench', 'off-centre'})
        for (name, kind), block in self.blocks.items():
            if kind == 'input':
                self.assertGreater(sum(key[0] == name for key in self.blocks), 1, name)
                continue
            payload = self.blocks[name, 'input']
            if kind == 'stereo_symmetry':
                payload = {key: value for key, value in payload.items() if key != 'workbench_height_m'}
            report = self.FUNCTIONS[kind](payload)
            self.shows(block, report, f'{name} {kind}')
            self.assertTrue(audit(round_trip(report))['ok'])

    def test_absorption_table(self):
        table = dict(re.findall(r'^\| `(\w+)` \| (0\.\d+) \|', self.text, re.M))
        self.assertEqual({name: float(value) for name, value in table.items()}, ia.DEFAULT_ABSORPTION)

    def test_names_of_zones_and_checks(self):
        for name in (*(zone for _, zone in HaasZones.CASES), *ia.CHECKS, *ia.WRAPPERS, *ia.SEVERITIES, *ia.VERDICTS):
            self.assertIn(f'`{name}`', self.text)


# ---- command line --------------------------------------------------------------------------------
class Command(unittest.TestCase):
    CALLS = {'reflections': (ia.analyze_early_reflections, asymmetric(**BENCH, **CUSTOM)),
             'symmetry': (ia.evaluate_stereo_symmetry, asymmetric(**CUSTOM)),
             'audit': (ia.audit_imaging_plan, ia.analyze_early_reflections(asymmetric(**BENCH)))}

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()

    def file(self, value):
        path = self.directory / f'input-{len(list(self.directory.iterdir()))}.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_one(self, *argv, status=0, stdin=b''):
        """(stdout, stderr), run in this process because that is much faster. No file is written or changed."""
        before = sorted((path, path.read_bytes()) for path in self.directory.iterdir())
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', ['garage-audio', 'imaging', *map(str, argv)]), \
                mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(stdin))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main()
            except SystemExit as stop:
                code = stop.code
        self.assertEqual(code, status, (argv, out.getvalue() + err.getvalue()))
        self.assertEqual(sorted((path, path.read_bytes()) for path in self.directory.iterdir()), before)
        return out.getvalue(), err.getvalue()

    def json_one(self, *argv, **options):
        return json.loads(self.run_one(*argv, '--json', **options)[0])

    def test_as_a_process_that_writes_nothing(self):
        work = self.directory / 'work'
        work.mkdir()
        action, (_, value) = next(iter(self.CALLS.items()))
        for argv, expected in (((action, '-'), 0), (('audit', self.file({})), 1), ((action,), 2)):
            done = subprocess.run(
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'imaging',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(value), capture_output=True, text=True,
                timeout=60, check=False,
                env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)
            self.assertIs(json.loads(done.stdout).get('ok', True), expected == 0)
            self.assertEqual(list(work.iterdir()), [])

    def test_json_is_the_report_of_the_module(self):
        for action, (function, value) in self.CALLS.items():
            expected, path, data = json.loads(json.dumps(function(value))), self.file(value), json.dumps(value).encode()
            for argv, stdin in (((path,), b''), (('--input', path), b''), (('-',), data), (('--input', '-'), data)):
                with self.subTest(action=action, argv=argv):
                    self.assertEqual(self.json_one(action, *argv, stdin=stdin), expected)

    def test_help(self):
        for argv in ((), *((action,) for action in self.CALLS)):
            out, err = self.run_one(*argv, '--help')
            self.assertEqual(err, '')
            self.assertIn(' '.join(('usage: garage-audio imaging', *argv)), out)
        self.assertIn('writes nothing, plays nothing', ' '.join(self.run_one('--help')[0].split()))

    def test_unreadable_files_are_status_1(self):
        broken = [(self.directory / 'gone.json', 'file_unreadable'), (self.directory, 'file_unreadable'),
                  (self.file('not JSON'), 'invalid_file'), (self.file('[' * 100_000), 'invalid_file'),
                  (self.file(' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)), 'invalid_file')]
        for action in self.CALLS:
            for path, code in broken:
                with self.subTest(action=action, path=path.name):
                    self.assertEqual(self.json_one(action, path, status=1)['error']['code'], code)
            for data in (b'\xff{', b'', b' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)):
                self.assertEqual(self.json_one(action, '-', stdin=data, status=1)['error']['code'], 'invalid_file')
            out, err = self.run_one(action, self.directory / 'gone.json', status=1)
            self.assertEqual(out, '')
            self.assertIn('[file_unreadable]', err)

    def test_usage_errors_are_status_2(self):
        for action, (_, value) in self.CALLS.items():
            path = self.file(value)
            for argv in ((), (path, '--input', path)):
                self.assertEqual(self.json_one(action, *argv, status=2)['error']['code'], 'missing_parameter')
                out, err = self.run_one(action, *argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('[missing_parameter]', err)
            for argv in ((action, path, path), (action, path, '--in', 'x'), (action, path, '--apply')):
                out, err = self.run_one(*argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('usage:', err)
        for argv in ((), ('apply',)):
            out, err = self.run_one(*argv, status=2)
            self.assertEqual(out, '')
            self.assertIn('usage:', err)

    def test_exit_status(self):
        # The analyses only describe: every verdict is status 0.
        absorbed = {'absorption': ALL_ABSORBED}
        for action, value, verdict in (('reflections', symmetric(), 'comb_filtering_risk'),
                                       ('reflections', symmetric(**absorbed), 'well_controlled'),
                                       ('symmetry', symmetric(), 'symmetric'), ('symmetry', asymmetric(), 'slightly_asymmetric')):
            report = self.json_one(action, self.file(value))
            self.assertEqual(report['verdict'], verdict)
            self.assertNotIn('ok', report)
            # What is printed can be audited, and does not pass once it is changed.
            printed = self.run_one(action, self.file(value), '--json')[0]
            self.assertIs(self.json_one('audit', '-', stdin=printed.encode())['ok'], True)
            for change in ({'applied': True}, {'verdict': 'fine'}, {'live_sound_changed': True}):
                self.assertIs(self.json_one('audit', self.file({**report, **change}), status=1)['ok'], False)
        for value in ([], {}, None, 'x', 1):  # for an audit a refused value is a finding
            self.assertIs(self.json_one('audit', self.file(value), status=1)['ok'], False)

    def test_refused_values_are_status_2(self):
        for action in ('reflections', 'symmetry'):
            for value in ([], {}, None, {**symmetric(), 'gain_db': 1}, replaced(symmetric(), ('listener', 'x_m'), NAN),
                          replaced(symmetric(), ('room', 'length_m'), True)):
                self.assertEqual(self.json_one(action, self.file(value), status=2)['error']['code'], 'invalid_argument')
            out, err = self.run_one(action, self.file({}), status=2)
            self.assertEqual(out, '')
            self.assertIn('[invalid_argument]', err)
        self.json_one('symmetry', self.file(symmetric(**BENCH)), status=2)

    def test_text(self):
        report = ia.analyze_early_reflections(symmetric())
        for action, value, status, parts in (
                ('reflections', symmetric(**BENCH), 0, ('left speaker, floor', 'Warning:', 'Verdict: comb_filtering_risk')),
                ('reflections', symmetric(absorption=ALL_ABSORBED), 0, ('absorbed', 'Verdict: well_controlled')),
                ('symmetry', symmetric(), 0, ('Direct paths: left 2.00 m', 'Phantom centre', 'Verdict: symmetric')),
                ('symmetry', asymmetric(), 0, ('Recommended:', 'Verdict: slightly_asymmetric')),
                ('audit', report, 0, ('eq_boosts', 'Verdict: PASS')),
                ('audit', {**report, 'applied': True}, 1, ('Violation:', 'Verdict: FAIL'))):
            out, err = self.run_one(action, self.file(value), status=status)
            self.assertEqual(err, '')
            for part in (*parts, ia.SAFETY_RULE):
                self.assertIn(part, out)


# ---- agent harness -------------------------------------------------------------------------------
SETUP = {'room', 'speakers', 'listener'}
REQUIRED = {'imaging.early_reflections': SETUP, 'imaging.stereo_symmetry': SETUP, 'imaging.audit_plan': {'plan'}}
OPTIONAL = {'imaging.early_reflections': {'workbench_height_m', 'absorption', 'speed_of_sound_mps'},
            'imaging.stereo_symmetry': {'absorption', 'speed_of_sound_mps'}, 'imaging.audit_plan': set()}
LIMITS = {'workbench_height_m': (0.05, 12), 'speed_of_sound_mps': (300, 400)}
CHOICES, ARRAYS = {}, ()


class Harness(unittest.TestCase):
    ARGUMENTS = {'imaging.early_reflections': symmetric(), 'imaging.stereo_symmetry': symmetric(),
                 'imaging.audit_plan': {'plan': ia.analyze_early_reflections(symmetric())}}
    FUNCTIONS = {'imaging.early_reflections': ia.analyze_early_reflections,
                 'imaging.stereo_symmetry': ia.evaluate_stereo_symmetry, 'imaging.audit_plan': ia.audit_imaging_plan}
    CASES = [('imaging.early_reflections', ia.analyze_early_reflections, asymmetric(**BENCH, **CUSTOM)),
             ('imaging.early_reflections', ia.analyze_early_reflections, symmetric(absorption=ALL_ABSORBED)),
             ('imaging.stereo_symmetry', ia.evaluate_stereo_symmetry, asymmetric(**CUSTOM)),
             ('imaging.audit_plan', ia.audit_imaging_plan, {'plan': ia.evaluate_stereo_symmetry(asymmetric())}),
             ('imaging.audit_plan', ia.audit_imaging_plan, {'plan': {}})]

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / 'state'
        self.root.mkdir(mode=0o700)
        self.store = Store(self.root)
        self.addCleanup(self.store.close)
        network = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        self.stored = self.files()

    def files(self):
        return sorted((str(path.relative_to(self.root)), path.read_bytes() if path.is_file() else None)
                      for path in self.root.rglob('*'))

    def run_op(self, operation, **args):
        """The result, without an application; nothing is stored, and the arguments stay as they are."""
        before = repr(args)
        result = self.store.execute(operation, args, None)
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        self.assertEqual(repr(args), before)
        self.assertEqual(self.files(), self.stored)
        return result

    def invalid(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def failure(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(caught.exception.code, 'invalid_request')
        self.assertEqual(self.files(), self.stored)

    def unsafe(self, operation, function, report):
        """A result of the module that is not safe is never returned."""
        with self.subTest(operation=operation), mock.patch.object(ia, function.__name__, return_value=report), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, self.ARGUMENTS[operation], None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('imaging.')}, set(REQUIRED))
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'^\| `(imaging\.\w+)` \|', contract, re.MULTILINE)), set(REQUIRED))
        for name, required in REQUIRED.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(set(schema['required']), required)
                self.assertEqual(set(schema['properties']), required | OPTIONAL[name])
                row, = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                _, _, needed, optional, _, _ = row.split('|')
                for arguments, cell in ((required, needed), (OPTIONAL[name], optional)):
                    for argument in arguments:
                        self.assertIn(f'`{argument}`', cell)
                keys = re.search(r'`\{([\w,]+)\}` \|$', row)[1].split(',')
                self.assertEqual(len(keys), len(set(keys)))
                self.assertEqual(set(self.run_op(name, **self.ARGUMENTS[name])), set(keys))

    def test_the_schemas_are_flat(self):
        """As the contract says: plain objects, checked by the operation."""
        for name in REQUIRED:
            for argument, rule in OPERATION_SCHEMAS[name]['properties'].items():
                with self.subTest(name=name, argument=argument):
                    if argument in LIMITS:
                        self.assertEqual((rule['minimum'], rule['maximum']), LIMITS[argument])
                    elif argument in CHOICES:
                        self.assertEqual(rule, {'type': 'string', 'enum': list(CHOICES[argument])})
                    elif argument in ARRAYS:
                        self.assertEqual(rule, {'type': 'array', 'items': {'type': 'object'}})
                    elif argument == 'notes':
                        self.assertEqual((rule['type'], rule['maxLength']), ('string', 500))
                    else:
                        self.assertEqual(rule, {'type': 'object'})

    def test_the_fields_in_the_contract(self):
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        section = re.split(r'\n##+ ', contract.split('### Stereo imaging operations\n')[1])[0]
        for field in (*(f'`{name}`' for name in (*ia.ROOM_FIELDS, *ia.AXES, *ia.SIDES, *ia.DEFAULT_ABSORPTION, *ia.WRAPPERS, *ia.VERDICTS,
                                         'comb_filtering_risk', 'early_reflections_present', 'well_controlled')),
                      '(1.5 to 30)', '(1.8 to 12)'):
            self.assertIn(field, section)

    def test_results_are_those_of_the_module(self):
        for operation, function, args in self.CASES:
            payload = args['plan'] if set(args) == {'plan'} else args
            with self.subTest(operation=operation, args=str(args)[:200]):
                self.assertEqual(self.run_op(operation, **args), function(payload))

    def test_wrong_arguments_are_refused(self):
        for name, args in self.ARGUMENTS.items():
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in REQUIRED[name]:
                self.invalid(name, **{key: value for key, value in args.items() if key != field})
            for field in REQUIRED[name] | OPTIONAL[name]:
                if field in LIMITS:
                    low, high = LIMITS[field]
                    wrong = (None, 'x', True, {}, [], NAN, INF, -INF, 10 ** 400, low - 1, high + 1)
                elif field in CHOICES or field == 'notes':
                    wrong = (None, 1, True, {}, [], '', 'x' * 501)
                elif field in ARRAYS:
                    wrong = (None, 'x', 1, True, {}, [1], [None])
                else:
                    wrong = (None, 'x', 1, True, [], [{}])
                for value in wrong:
                    self.invalid(name, **{**args, field: value})

    def test_a_result_that_is_not_safe_is_never_returned(self):
        for operation, function in self.FUNCTIONS.items():
            honest = self.run_op(operation, **self.ARGUMENTS[operation])
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'no'):
                    self.unsafe(operation, function, {**honest, flag: value})
            self.unsafe(operation, function, {key: value for key, value in honest.items()
                                              if key != 'live_sound_changed'})
        name, function = 'imaging.stereo_symmetry', ia.evaluate_stereo_symmetry
        for change in ({'recommended_trim_db': {'left': 0.1, 'right': 0}}, {'recommended_trim_db': {'left': NAN}},
                       {'recommended_delay_ms': {'left': -0.1, 'right': 0}}):
            self.unsafe(name, function, {**function(symmetric()), **change})

    def test_refused_values_inside_objects(self):
        for name in ('imaging.early_reflections', 'imaging.stereo_symmetry'):
            for path, value in ((('room', 'length_m'), True), (('room', 'length_m'), 31), (('room', 'x'), 1),
                                (('listener', 'x_m'), NAN), (('listener', 'y_m'), 0.1), (('speakers', 'left'), None),
                                (('speakers', 'left', 'x_m'), 3.5)):
                args = copy.deepcopy(symmetric())
                target = args
                for step in path[:-1]:
                    target = target[step]
                target[path[-1]] = value
                self.failure(name, **args)
            self.failure(name, **symmetric(absorption={'floor': 1.1}))
            self.failure(name, **symmetric(absorption={'sofa': 0.5}))
        self.failure('imaging.early_reflections', **symmetric(workbench_height_m=2.49))  # the room is 2.5 m high
        self.invalid('imaging.stereo_symmetry', **symmetric(**BENCH))

    def test_bad_plans_are_results(self):
        report = ia.analyze_early_reflections(symmetric())
        for plan in ({}, {'x': 1}, {'report': None}, {**report, 'applied': True}, {**report, 'live_sound_changed': True},
                     {**report, 'verdict': 'well_controlled'}, {**report, 'reflections': []}, {**report, 'gain_db': 3},
                     {**report, 'speed_of_sound_mps': NAN}, {**report, 'inputs': {}}):
            result = self.run_op('imaging.audit_plan', plan=plan)
            self.assertIs(result['ok'], False)
            self.assertTrue(result['violations'])
        for name in ('imaging.early_reflections', 'imaging.stereo_symmetry'):
            result = self.run_op(name, **asymmetric())
            self.assertNotIn('ok', result)
            self.assertIs(self.run_op('imaging.audit_plan', plan=result)['ok'], True)


if __name__ == '__main__':
    unittest.main()
