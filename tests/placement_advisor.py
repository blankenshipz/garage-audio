"""Speaker and seat placement: the engine and its three ops MCP tools, through ``tools.call``.

Synthetic only: the fakes of tests/fixtures/ops_mcp/fakes.py stand in for CamillaDSP, Music Assistant and the dashboard.
Nothing here opens a sound device or a network socket. Run it with PYTHONPATH=. python3 -B tests/placement_advisor.py.
"""
import ast
import copy
import importlib.util
import json
import math
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import placement_advisor as pa
from garage_audio.capability_registry import REGISTRY
from garage_audio.ops_mcp import discovery, placement_ops, tools
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import check_schema

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

EVALUATE, OPTIMIZE, AUDIT = NAMES = ('placement_evaluate', 'placement_optimize', 'placement_audit')
CONSTRAINTS = {'min_wall_clearance_m', 'max_front_wall_m', 'ear_height_m', 'speaker_height_m', 'preferred_angle_deg',
               'rt60_s', 'max_candidates', 'top_n'}
FIELDS = {EVALUATE: {'room', 'speakers', 'listener', 'rt60_s', 'preferred_angle_deg'},
          OPTIMIZE: {'room', *CONSTRAINTS}, AUDIT: {'plan'}}
C = 343.0
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400)
ROOM = {'length_m': 6.0, 'width_m': 4.0, 'height_m': 2.5}
WIDE = {'length_m': 10.0, 'width_m': 8.0, 'height_m': 3.0}
UNPROVEN = ('room_bounds', 'clearances', 'overlap', 'stereo_separation')


def at(x, y, z=1.1):
    return {'x_m': x, 'y_m': y, 'z_m': z}


def pair(side=0.8, front=0.6, z=1.1, width=4.0, **more):
    """Two speakers that mirror each other."""
    return {'left': at(side, front, z), 'right': at(round(width - side, 6), front, z), **more}


# An equilateral triangle: 2.4 m apart.
SEAT = at(2.0, 0.6 + 1.2 * math.sqrt(3))


def evaluate(speakers=None, listener=None, room=None, **options):
    return pa.evaluate_placement(room or ROOM, speakers or pair(), listener or SEAT, **options)


def plan_of(**changes):
    """A hand-made plan that passes the audit."""
    return copy.deepcopy({'applied': False, 'room': ROOM, 'speakers': pair(), 'listener': SEAT, **changes})


def nested(depth, leaf=0):
    for _ in range(depth):
        leaf = {'a': leaf}
    return leaf


def replaced(value, path, new):
    """A deep copy with the value at ``path`` replaced."""
    value = copy.deepcopy(value)
    target = value
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = new
    return value


class Case(unittest.TestCase):
    def refuses(self, message, function, *args, code='invalid_argument', **options):
        with self.assertRaises(pa.PlacementAdvisorError) as caught:
            function(*args, **options)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertEqual(pa.error_payload(caught.exception), {'code': code, 'message': str(caught.exception)})
        self.assertIn(message, str(caught.exception))

    def nothing_applied(self, value):
        """``applied`` is False at the top and wherever else it occurs, and the whole result is strict JSON."""
        self.assertIs(value['applied'], False)
        json.dumps(value, allow_nan=False)
        stack = [value]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                self.assertIs(item.get('applied', False), False)
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)


# ---- evaluation ----------------------------------------------------------------------------------
class StereoTriangle(Case):
    def test_equilateral_triangle(self):
        report = evaluate()
        stereo = report['stereo']
        self.assertEqual((stereo['separation_m'], stereo['left_distance_m'], stereo['right_distance_m']), (2.4, 2.4, 2.4))
        self.assertEqual((stereo['path_difference_m'], stereo['path_difference_ms']), (0, 0))
        self.assertEqual((stereo['angle_deg'], stereo['angle_ok']), (60.0, True))
        self.assertEqual(stereo['recommended_toe_in_deg'], {'left': 30.0, 'right': 30.0})
        self.assertEqual(report['score_components']['stereo_triangle'], 100)
        self.assertEqual(report['warnings'], [])

    def test_asymmetric_seat(self):
        report = evaluate(listener=at(2.5, SEAT['y_m']))
        stereo = report['stereo']
        left, right = (math.hypot(2.5 - x, SEAT['y_m'] - 0.6) for x in (0.8, 3.2))
        self.assertAlmostEqual(stereo['left_distance_m'], left, delta=0.001)
        self.assertAlmostEqual(stereo['right_distance_m'], right, delta=0.001)
        self.assertAlmostEqual(stereo['path_difference_m'], left - right, delta=0.001)
        self.assertAlmostEqual(stereo['path_difference_ms'], (left - right) / C * 1000, delta=0.001)
        self.assertGreater(stereo['path_difference_ms'], 1)
        self.assertGreater(stereo['recommended_toe_in_deg']['left'], stereo['recommended_toe_in_deg']['right'])
        self.assertTrue(any('not equally far' in text for text in report['warnings']))
        self.assertTrue(any('2.00 m from the left wall' in text for text in report['recommendations']))
        self.assertLess(report['score'], evaluate()['score'])

    def test_mirrored_seats_score_the_same(self):
        one, other = (evaluate(listener=at(x, 2.7)) for x in (1.5, 2.5))
        self.assertEqual(one['score'], other['score'])
        self.assertEqual(one['stereo']['left_distance_m'], other['stereo']['right_distance_m'])

    def test_height_counts_for_the_distance_but_not_for_the_angle(self):
        stereo = evaluate(pair(z=1.6))['stereo']
        self.assertAlmostEqual(stereo['left_distance_m'], math.hypot(2.4, 0.5), delta=0.001)
        self.assertEqual(stereo['angle_deg'], 60.0)

    def test_angle_warnings(self):
        for angle, kind in ((35, 'narrow'), (44, 'narrow'), (46, None), (60, None), (74, None), (76, 'wide'), (95, 'wide')):
            with self.subTest(angle=angle):
                seat = at(4.0, 1.5 + 1.2 / math.tan(math.radians(angle / 2)))
                report = evaluate(pair(2.8, 1.5, width=8.0), seat, WIDE)
                self.assertEqual(report['stereo']['angle_deg'], angle)
                self.assertIs(report['stereo']['angle_ok'], kind is None)
                found = [text for text in report['warnings'] if 'stereo angle' in text]
                self.assertEqual(len(found), kind is not None)
                if kind:
                    self.assertIn(kind, found[0])
                    self.assertTrue(any('60 degrees' in text for text in report['recommendations']))

    def test_preferred_angle(self):
        seat = at(2.0, 0.6 + 1.2 / math.tan(math.radians(25)))
        wanted, default = (evaluate(listener=seat, **options) for options in ({'preferred_angle_deg': 50}, {}))
        self.assertEqual(wanted['score_components']['stereo_triangle'], 100)
        self.assertEqual(default['score_components']['stereo_triangle'], 80)

    def test_uneven_side_walls(self):
        report = evaluate({'left': at(0.8, 0.6), 'right': at(2.8, 0.6)}, at(1.8, 2.3))
        self.assertEqual(report['stereo']['side_wall_difference_m'], 0.4)
        self.assertEqual(report['stereo']['path_difference_m'], 0)
        self.assertTrue(any('side wall distances' in text for text in report['warnings']))
        self.assertTrue(any('1.00 m each' in text for text in report['recommendations']))

    def test_toe_in_and_cabinet_depth(self):
        for toe_in, count in ((30, 0), (21, 0), (0, 1), (45, 1)):
            with self.subTest(toe_in=toe_in):
                report = evaluate(pair(toe_in_deg=toe_in))
                self.assertEqual(sum('toe-in' in text for text in report['warnings']), count)
                self.assertEqual(report['speakers']['toe_in_deg'], toe_in)
        for depth, count in ((0.35, 0), (0.7, 1)):
            with self.subTest(depth=depth):
                self.assertEqual(sum('cabinet' in text for text in evaluate(pair(speaker_depth_m=depth))['warnings']), count)

    def test_reverberation(self):
        self.assertIsNone(evaluate()['reverberation'])
        self.assertNotIn('reverberation', evaluate()['score_components'])
        report = evaluate(rt60_s=0.4)
        critical = 0.057 * math.sqrt(60 / 0.4)
        self.assertAlmostEqual(report['reverberation']['critical_distance_m'], critical, delta=0.001)
        self.assertAlmostEqual(report['reverberation']['direct_to_reverberant_db'], 20 * math.log10(critical / 2.4), delta=0.05)
        self.assertIs(report['reverberation']['within_critical_distance'], False)
        self.assertIn('reverberation', report['score_components'])
        live = evaluate(rt60_s=2.0)
        self.assertLess(live['score'], report['score'])
        self.assertTrue(any('reverberant' in text for text in live['warnings']))
        self.assertTrue(any('absorption' in text for text in live['recommendations']))


class BoundaryInterference(Case):
    def test_quarter_wave_nulls(self):
        report = evaluate({'left': at(0.5, 0.7, 0.9), 'right': at(3.4, 0.8, 1.0)})
        expected = {'left': {'front_wall': 0.7, 'side_wall': 0.5, 'floor': 0.9, 'ceiling': 1.6},
                    'right': {'front_wall': 0.8, 'side_wall': 0.6, 'floor': 1.0, 'ceiling': 1.5}}
        for name, distances in expected.items():
            self.assertEqual(report['sbir'][name]['distances_m'], distances)
            for boundary, distance in distances.items():
                with self.subTest(speaker=name, boundary=boundary):
                    self.assertAlmostEqual(report['sbir'][name]['null_frequencies_hz'][boundary], C / (4 * distance),
                                           delta=0.051)

    def test_stacked_nulls(self):
        for front, stacked in ((0.8, True), (0.91, True), (0.92, True), (0.93, False), (0.7, True), (0.69, False)):
            with self.subTest(front=front):
                report = evaluate(pair(0.8, front, 1.25))
                for side in ('left', 'right'):
                    pairs = [item['boundaries'] for item in report['sbir'][side]['stacked_nulls']]
                    self.assertEqual(['front_wall', 'side_wall'] in pairs, stacked)

    def test_a_stacked_pair_in_full(self):
        report = evaluate(pair(0.8, 0.88))
        item, = report['sbir']['left']['stacked_nulls']
        self.assertEqual(item, {'boundaries': ['front_wall', 'side_wall'], 'distances_m': [0.88, 0.8],
                                'frequencies_hz': [97.4, 107.2], 'difference_pct': 10.0})
        self.assertTrue(any(text.startswith('Both speakers: front wall and side wall') for text in report['warnings']))
        self.assertTrue(any(text.startswith('Stagger the front wall') for text in report['recommendations']))
        self.assertFalse(any('boost' in text for text in report['recommendations']))

    def test_floor_and_ceiling(self):
        pairs = [item['boundaries'] for item in evaluate(pair(z=1.25))['sbir']['left']['stacked_nulls']]
        self.assertEqual(pairs, [['floor', 'ceiling']])

    def test_one_speaker_only(self):
        report = evaluate({'left': at(0.6, 0.6), 'right': at(3.2, 0.6)})
        self.assertEqual((len(report['sbir']['left']['stacked_nulls']), report['sbir']['right']['stacked_nulls']), (1, []))
        self.assertTrue(any(text.startswith('The left speaker: front wall') for text in report['warnings']))

    def test_staggered_scores_higher(self):
        scores = [evaluate(pair(0.8, front))['sbir']['stagger_score'] for front in (0.8, 0.7, 0.6)]
        self.assertEqual(scores, sorted(set(scores)))
        self.assertLess(evaluate(pair(1.1, 1.1))['sbir']['stagger_score'], 10)

    def test_subwoofers(self):
        near, far = at(0.3, 0.3, 0.2), at(2.0, 1.0, 0.2)
        self.assertNotIn('subwoofers', evaluate()['sbir'])
        self.assertEqual(evaluate(pair(subwoofer=near)), evaluate(pair(subwoofers=[near])))
        report = evaluate(pair(subwoofers=[near, far]))
        first, second = report['sbir']['subwoofers']
        self.assertEqual(report['speakers']['subwoofers'], [near, far])
        self.assertEqual((first['position'], second['position']), (near, far))
        self.assertAlmostEqual(first['null_frequencies_hz']['front_wall'], C / 1.2, delta=0.051)
        self.assertAlmostEqual(second['listener_distance_m'], math.dist(far.values(), SEAT.values()), delta=0.001)
        self.assertNotIn('front_wall', first['nulls_in_passband'])
        self.assertIn('front_wall', second['nulls_in_passband'])
        self.assertTrue(any('Subwoofer 2: the null of the front wall' in text for text in report['warnings']))
        self.assertFalse(any('Subwoofer 1' in text for text in report['warnings']))
        self.assertEqual(report['score'], evaluate()['score'])
        self.assertEqual(evaluate(pair(subwoofer=None, subwoofers=[])), evaluate())


class ModalCoupling(Case):
    def seat(self, y, x=4.0):
        return evaluate(pair(2.6, 1.3, width=8.0), at(x, y), WIDE)

    def test_centre_null(self):
        for y, null in ((4.6, False), (4.71, True), (5.0, True), (5.29, True), (5.4, False)):
            with self.subTest(y=y):
                report = self.seat(y)
                self.assertAlmostEqual(report['modal']['length_fraction'], y / 10)
                self.assertIs(report['modal']['length_centre_null'], null)
                self.assertEqual(any('null of the first length mode' in text for text in report['warnings']), null)
                self.assertEqual(any('50% centre null' in text for text in report['recommendations']), null)
        self.assertLess(self.seat(5.0)['modal']['score'], self.seat(3.8)['modal']['score'])

    def test_the_middle_of_the_width_is_a_note(self):
        report = self.seat(3.8)
        self.assertIs(report['modal']['width_centre_null'], True)
        self.assertEqual((len(report['notes']), report['warnings']), (1, []))
        self.assertEqual(self.seat(3.8, 3.0)['notes'], [])

    def test_wall_buildup(self):
        for y, near in ((9.4, False), (9.6, True), (9.9, True)):
            with self.subTest(y=y):
                report = self.seat(y)
                self.assertIs(report['modal']['rear_wall_buildup'], near)
                self.assertEqual(any('from the rear wall: bass' in text for text in report['warnings']), near)
        for x, near in ((0.4, True), (0.6, False), (7.4, False), (7.6, True)):
            with self.subTest(x=x):
                report = self.seat(3.8, x)
                self.assertIs(report['modal']['side_wall_buildup'], near)
                self.assertEqual(any('from a side wall' in text for text in report['warnings']), near)
        self.assertLess(self.seat(9.9)['modal']['score'], self.seat(9.6)['modal']['score'])

    def test_38_percent(self):
        for y, distance, near in ((3.8, 0, True), (6.2, 0, True), (4.1, 0.3, True), (4.4, 0.6, False), (6.8, 0.6, False),
                                  (3.0, 0.8, False)):
            with self.subTest(y=y):
                modal = self.seat(y)['modal']
                self.assertAlmostEqual(modal['distance_from_38_percent_m'], distance, places=3)
                self.assertIs(modal['near_38_percent'], near)
        self.assertEqual(self.seat(3.8)['modal']['score'], 95)  # the middle of the width costs 5

    def test_axial_modes(self):
        modes = {(mode['axis'], mode['order']): mode for mode in self.seat(5.0)['modal']['axial_modes']}
        self.assertEqual(len(modes), 6)
        self.assertEqual((modes['length', 1]['frequency_hz'], modes['length', 1]['relative_pressure']), (17.1, 0))
        self.assertEqual((modes['length', 2]['frequency_hz'], modes['length', 2]['relative_pressure']), (34.3, 1))


class Score(Case):
    BAD = ({'left': at(0.1, 0.1, 0.1), 'right': at(0.5, 0.1, 0.1)}, at(3.9, 5.9, 2.4))

    def test_bounds_and_rating(self):
        placements = [(pair(side, front, z), at(x, y)) for side in (0.1, 0.8, 1.6) for front in (0.1, 0.8, 2.0)
                      for z in (0.2, 1.25) for x in (0.1, 2.0) for y in (2.4, 3.0, 5.9)] + [self.BAD]
        ratings = set()
        for speakers, seat in placements:
            for rt60_s in (None, 0.3, 5):
                report = evaluate(speakers, seat, rt60_s=rt60_s)
                score = report['score']
                for value in (score, *report['score_components'].values()):
                    self.assertTrue(0 <= value <= 100, value)
                self.assertEqual(report['rating'], 'good' if score >= 80 else 'fair' if score >= 60 else 'poor')
                ratings.add(report['rating'])
        self.assertEqual(ratings, {'good', 'fair', 'poor'})

    def test_weights(self):
        parts = evaluate()['score_components']
        self.assertAlmostEqual(evaluate()['score'], 0.4 * parts['stereo_triangle'] + 0.3 * parts['sbir_stagger']
                               + 0.3 * parts['modal'], delta=0.15)

    def test_a_bad_placement(self):
        report = evaluate(*self.BAD, rt60_s=3)
        self.assertEqual(report['rating'], 'poor')
        self.assertGreaterEqual(len(report['warnings']), 5)
        self.assertGreaterEqual(len(report['recommendations']), 4)
        for texts in (report['warnings'], report['recommendations']):
            self.assertEqual(len(texts), len(set(texts)))
        self.nothing_applied(report)

    def test_advice_only(self):
        for options in ({}, {'rt60_s': 0.5}):
            report = evaluate(pair(subwoofer=at(1, 0.3, 0.3)), **options)
            self.nothing_applied(report)
            self.assertEqual(report['schema_version'], 1)
            self.assertIn('Never boost a null', report['safety_rule'])

    def test_arguments_are_not_changed(self):
        args = copy.deepcopy((ROOM, pair(subwoofers=[at(1, 0.3, 0.3)]), SEAT))
        before = copy.deepcopy(args)
        report = pa.evaluate_placement(*args)
        report['room']['length_m'] = report['speakers']['left']['x_m'] = report['listener']['y_m'] = 99
        report['speakers']['subwoofers'][0]['x_m'] = 99
        self.assertEqual(args, before)


class Validation(Case):
    def test_numbers(self):
        args = {'room': ROOM, 'speakers': pair(toe_in_deg=20, speaker_depth_m=0.3, subwoofers=[at(1, 0.3, 0.3)]),
                'listener': SEAT, 'rt60_s': 0.5, 'preferred_angle_deg': 60}
        paths = [('room', name) for name in ROOM] + [('listener', axis) for axis in pa.AXES]
        paths += [('speakers', side, axis) for side in ('left', 'right') for axis in pa.AXES]
        paths += [('speakers', 'toe_in_deg'), ('speakers', 'speaker_depth_m'), ('speakers', 'subwoofers', 0, 'x_m'),
                  ('rt60_s',), ('preferred_angle_deg',)]
        pa.evaluate_placement(**args)
        for path in paths:
            for value in (*NOT_NUMBERS, -1, 1000):
                with self.subTest(path=path, value=str(value)[:20]):
                    self.refuses(path[-1], pa.evaluate_placement, **replaced(args, path, value))

    def test_room_limits(self):
        for name, low, high in (('length_m', 1.5, 30), ('width_m', 1.5, 30), ('height_m', 1.8, 12)):
            for value in (low - 0.01, high + 0.01, 0, None):
                with self.subTest(name=name, value=value):
                    self.refuses(name, evaluate, room={**ROOM, name: value})
                    self.refuses(name, pa.optimize_placement, {**ROOM, name: value})
            pa.optimize_placement({**ROOM, name: high})

    def test_fields(self):
        for bad in (None, [], 'room', 5, True):
            with self.subTest(bad=bad):
                self.refuses('room', pa.evaluate_placement, bad, pair(), SEAT)
                self.refuses('speakers', pa.evaluate_placement, ROOM, bad, SEAT)
                self.refuses('listener', pa.evaluate_placement, ROOM, pair(), bad)
                self.refuses('speakers.left', evaluate, {**pair(), 'left': bad})
        for name in ROOM:
            self.refuses(f'needs {name}', evaluate, room={key: value for key, value in ROOM.items() if key != name})
        for name in ('left', 'right'):
            self.refuses(f'needs {name}', evaluate, {name_: at(1, 1) for name_ in ('left', 'right') if name_ != name})
        for axis in pa.AXES:
            self.refuses(f'needs {axis}', evaluate, listener={key: value for key, value in SEAT.items() if key != axis})
        for args in ({'room': {**ROOM, 'secret_x': 1}}, {'speakers': pair(secret_x=1)}, {'listener': {**SEAT, 'secret_x': 1}}):
            with self.assertRaises(pa.PlacementAdvisorError) as caught:
                evaluate(**args)
            self.assertIn('accepts only', str(caught.exception))
            self.assertNotIn('secret_x', str(caught.exception))

    def test_positions_outside_the_room(self):
        for point in (at(-1, 3), at(0, 3), at(4, 3), at(4.1, 3), at(2, 6), at(2, 7), at(2, 3, 0), at(2, 3, 2.5)):
            with self.subTest(point=point):
                self.refuses('listener.', evaluate, listener=point)
                self.refuses('speakers.left', evaluate, {**pair(), 'left': point})

    def test_impossible_arrangements(self):
        self.refuses('left.x_m must be smaller', evaluate, {'left': at(3, 0.6), 'right': at(1, 0.6)})
        self.refuses('0.3 m apart', evaluate, {'left': at(2, 0.6), 'right': at(2.3, 0.6)})
        self.refuses('listener.y_m', evaluate, listener=at(2, 0.6))
        self.refuses('listener.y_m', evaluate, listener=at(2, 0.3))
        self.refuses('from every speaker', evaluate, listener=at(0.8, 0.8))
        self.refuses('from every speaker', evaluate, pair(subwoofer=at(2.0, 2.6)))

    def test_subwoofers(self):
        sub = at(1, 0.3, 0.3)
        self.refuses('at most one', evaluate, pair(subwoofer=sub, subwoofers=[sub]))
        for bad in ('sub', sub, 5, [sub] * (pa.MAX_SUBS + 1), [None], [{}], [at(9, 9)]):
            with self.subTest(bad=str(bad)[:40]):
                self.refuses('speakers.subwoofers', evaluate, pair(subwoofers=bad))
        self.assertEqual(len(evaluate(pair(subwoofers=[at(1 + 0.4 * index, 0.3, 0.3) for index in range(pa.MAX_SUBS)]))['sbir'][
            'subwoofers']), pa.MAX_SUBS)


# ---- search --------------------------------------------------------------------------------------
class Optimize(Case):
    ROOMS = (ROOM, WIDE, {'length_m': 3.5, 'width_m': 2.7, 'height_m': 2.3}, {'length_m': 4.0, 'width_m': 7.0, 'height_m': 2.6})

    def test_same_input_same_result(self):
        for options in ({}, {'rt60_s': 0.5, 'max_candidates': 1000, 'top_n': 20}):
            first, second = (json.dumps(pa.optimize_placement(dict(ROOM), **options)) for _ in range(2))
            self.assertEqual(first, second)

    def test_ranking(self):
        for room in self.ROOMS:
            with self.subTest(room=room):
                result = pa.optimize_placement(room)
                scores = [candidate['score'] for candidate in result['candidates']]
                self.assertEqual((len(scores), result['search']['returned']), (5, 5))
                self.assertEqual(scores, sorted(scores, reverse=True))
                self.assertEqual([candidate['rank'] for candidate in result['candidates']], [1, 2, 3, 4, 5])
                self.assertEqual(len({json.dumps([item['speakers'], item['listener']]) for item in result['candidates']}), 5)
                self.assertTrue(all(candidate['setup_notes'] for candidate in result['candidates']))
                self.nothing_applied(result)

    def test_candidates_agree_with_evaluate_and_audit(self):
        for room in self.ROOMS:
            for options in ({}, {'rt60_s': 0.4}, {'preferred_angle_deg': 50}):
                with self.subTest(room=room, options=options):
                    result = pa.optimize_placement(room, top_n=20, **options)
                    self.assertTrue(pa.audit_placement_plan(result)['safe'])
                    for candidate in result['candidates']:
                        audit = pa.audit_placement_plan(candidate)
                        self.assertTrue(audit['safe'], audit['violations'])
                        report = pa.evaluate_placement(room, candidate['speakers'], candidate['listener'], **options)
                        self.assertEqual(report, {key: value for key, value in candidate.items()
                                                  if key not in ('rank', 'setup_notes')})

    def test_symmetry(self):
        for room in self.ROOMS:
            for item in pa.optimize_placement(room, top_n=20)['candidates']:
                left, right = item['speakers']['left'], item['speakers']['right']
                self.assertAlmostEqual(left['x_m'], room['width_m'] - right['x_m'])
                self.assertEqual((left['y_m'], left['z_m']), (right['y_m'], right['z_m']))
                self.assertAlmostEqual(item['listener']['x_m'], room['width_m'] / 2)
                self.assertEqual(item['stereo']['path_difference_ms'], 0)

    def test_constraints(self):
        for clearance, front in ((0.2, 0.2), (0.3, 0.8), (0.9, 1.2)):
            with self.subTest(clearance=clearance, front=front):
                result = pa.optimize_placement(ROOM, min_wall_clearance_m=clearance, max_front_wall_m=front, ear_height_m=1.3,
                                               speaker_height_m=0.9, preferred_angle_deg=55, top_n=20)
                for item in result['candidates']:
                    left, seat = item['speakers']['left'], item['listener']
                    self.assertTrue(clearance <= left['y_m'] <= front)
                    self.assertGreaterEqual(left['x_m'], clearance)
                    self.assertGreaterEqual(ROOM['length_m'] - seat['y_m'], clearance - 1e-6)
                    self.assertEqual((left['z_m'], seat['z_m']), (0.9, 1.3))
                    self.assertAlmostEqual(item['stereo']['angle_deg'], 55, delta=13)
                self.assertEqual(result['constraints'], {
                    'min_wall_clearance_m': clearance, 'max_front_wall_m': front, 'ear_height_m': 1.3, 'speaker_height_m': 0.9,
                    'preferred_angle_deg': 55, 'rt60_s': None, 'max_candidates': 500, 'top_n': 20})

    def test_preferred_angle_and_rt60_are_used(self):
        for angle in (50, 70):
            best = pa.optimize_placement(WIDE, preferred_angle_deg=angle)['candidates'][0]
            self.assertAlmostEqual(best['stereo']['angle_deg'], angle, delta=4)
        self.assertEqual(pa.optimize_placement(ROOM, rt60_s=0.5)['candidates'][0]['reverberation']['rt60_s'], 0.5)

    def test_size_of_the_search(self):
        for limit in (1, 2, 7, 50, 500, 1000):
            with self.subTest(limit=limit):
                search = pa.optimize_placement(ROOM, max_candidates=limit, top_n=20)['search']
                self.assertTrue(1 <= search['feasible'] <= search['grid_points'] <= limit)
                self.assertEqual(search['returned'], min(20, search['feasible']))
        for top_n in (1, 20):
            self.assertEqual(len(pa.optimize_placement(ROOM, top_n=top_n)['candidates']), top_n)

    def test_cpu_time(self):
        """CPU time, and the best of five, because the machine may be busy."""
        spent = []
        for _ in range(5):
            start = time.process_time()
            pa.optimize_placement(ROOM, max_candidates=1000, rt60_s=0.5)
            spent.append(time.process_time() - start)
        self.assertLess(min(spent), 0.05)

    def test_invalid_constraints(self):
        for name in CONSTRAINTS:
            for value in (*NOT_NUMBERS, -1, 0, 10_000):
                with self.subTest(name=name, value=str(value)[:20]):
                    self.refuses(name, pa.optimize_placement, ROOM, **{name: value})
        for name in ('max_candidates', 'top_n'):
            self.refuses(name, pa.optimize_placement, ROOM, **{name: 5.0})
        self.refuses('max_front_wall_m', pa.optimize_placement, ROOM, min_wall_clearance_m=1, max_front_wall_m=0.9)
        self.refuses('ear_height_m', pa.optimize_placement, ROOM, ear_height_m=2.4)
        self.refuses('room', pa.optimize_placement, None)

    def test_small_rooms(self):
        tiny = {'length_m': 1.5, 'width_m': 1.5, 'height_m': 1.8}
        result = pa.optimize_placement(tiny)
        self.assertTrue(pa.audit_placement_plan(result)['safe'])
        for room, clearance in ((tiny, 0.6), (ROOM, 2.0), ({**ROOM, 'length_m': 1.5}, 0.7)):
            with self.subTest(room=room):
                self.refuses('No placement fits', pa.optimize_placement, room, min_wall_clearance_m=clearance,
                             max_front_wall_m=3, code='infeasible')


# ---- audit ---------------------------------------------------------------------------------------
class Audit(Case):
    def audit(self, plan):
        result = pa.audit_placement_plan(plan)
        self.assertEqual(set(result), {'schema_version', 'ok', 'safe', 'applied', 'checks', 'violations', 'warnings'})
        self.assertEqual(result['schema_version'], 1)
        self.assertIs(result['applied'], False)
        self.assertIs(result['ok'], result['safe'])
        self.assertIs(result['safe'], not result['violations'])
        self.assertIs(result['safe'], all(check['ok'] for check in result['checks']))
        self.assertEqual([check['name'] for check in result['checks']], list(pa.CHECKS))
        self.assertTrue(all(set(check) == {'name', 'ok', 'message'} for check in result['checks']))
        json.dumps(result, allow_nan=False)
        return result

    def passes(self, plan):
        result = self.audit(plan)
        self.assertEqual(result['violations'], [])
        return result

    def fails(self, plan, *names):
        """Exactly these checks fail, apart from those that a damaged plan leaves unproven."""
        result = self.audit(plan)
        self.assertIs(result['safe'], False)
        failed = {check['name'] for check in result['checks']
                  if not check['ok'] and not check['message'].startswith('Not confirmed')}
        self.assertEqual(failed, set(names), result['violations'])
        return result

    def test_generated_plans(self):
        evaluation = evaluate(pair(subwoofers=[at(1, 0.3, 0.3)], toe_in_deg=25), rt60_s=0.5)
        optimization = pa.optimize_placement(ROOM)
        for plan in (evaluation, optimization):
            self.passes(plan)
            self.passes(json.loads(json.dumps(plan)))
        silent = {'ok': True, 'applied': False, 'playback_started': False, 'live_sound_changed': False}
        self.passes({'evaluation': evaluation, **silent})
        self.passes({'optimization': optimization, **silent})

    def test_hand_made_plan(self):
        self.assertEqual(self.passes(plan_of())['warnings'], [])
        self.passes(plan_of(subwoofer=at(1, 0.3, 0.3)))
        result = self.passes(plan_of(listener=at(2, 3)))  # poor is not unsafe
        self.assertTrue(any('first length mode' in text for text in result['warnings']))

    def test_the_plan_is_not_changed(self):
        plan = pa.optimize_placement(ROOM)
        before = copy.deepcopy(plan)
        self.audit(plan)
        self.assertEqual(plan, before)

    def test_applied(self):
        for value in (True, None, 0, 'false', 1, []):
            with self.subTest(value=value):
                self.fails(plan_of(applied=value), 'applied_flag')
                self.fails(plan_of(stereo={'applied': value}), 'applied_flag')
                self.fails({'applied': False, 'evaluation': evaluate() | {'applied': value}}, 'applied_flag')
                self.fails(replaced(pa.optimize_placement(ROOM), ('candidates', 2, 'applied'), value), 'applied_flag')
        plan = plan_of()
        del plan['applied']
        self.fails(plan, 'applied_flag')
        self.fails({'applied': False, 'evaluation': plan}, 'applied_flag')
        self.fails({'evaluation': plan_of()}, 'applied_flag')

    def test_coordinates(self):
        for path in (('speakers', 'left', 'x_m'), ('speakers', 'right', 'y_m'), ('listener', 'z_m')):
            for value in (NAN, INF, -INF, 1e300, 10 ** 400):
                with self.subTest(path=path, value=str(value)[:20]):
                    self.fails(replaced(plan_of(), path, value), 'coordinates', 'finite_numbers')
            for value in (True, False, None, '1', [1]):
                with self.subTest(path=path, value=value):
                    result = self.fails(replaced(plan_of(), path, value), 'coordinates')
                    checks = {check['name']: check['ok'] for check in result['checks']}
                    self.assertFalse(any(checks[name] for name in UNPROVEN))

    def test_room(self):
        for value in (NAN, True, '6', None, 0, -6, 31):
            with self.subTest(value=value):
                names = {'room_dimensions'} | ({'finite_numbers'} if value != value else set())
                self.fails(replaced(plan_of(), ('room', 'length_m'), value), *names)
        for room in (None, [], 'garage', {}):
            self.fails(plan_of(room=room), 'room_dimensions')
        self.fails(replaced(pa.optimize_placement(ROOM), ('candidates', 1, 'room', 'length_m'), 7.0), 'room_dimensions')

    def test_outside_the_room_and_clearance(self):
        for path in (('speakers', 'left'), ('speakers', 'right'), ('listener',)):
            for point in (at(-1, 3), at(5, 3), at(2, 7), at(2, 3, 0), at(2, 3, 9)):
                with self.subTest(path=path, point=point):
                    failed = {check['name'] for check in self.audit(replaced(plan_of(), path, point))['checks']
                              if not check['ok']}
                    self.assertLessEqual({'room_bounds', 'clearances'}, failed)
        self.fails(plan_of(speakers=pair(0.09)), 'clearances')
        self.fails(plan_of(speakers=pair(front=0.05)), 'clearances')
        self.passes(plan_of(speakers=pair(0.1)))
        self.fails(plan_of(listener=at(2, 5.85)), 'clearances')
        self.passes(plan_of(listener=at(2, 5.8)))
        self.fails(plan_of(subwoofers=[at(1, 0.3, 0.3), at(2, 0.01, 0.3)]), 'clearances')

    def test_overlap_and_separation(self):
        same = {'left': at(2, 0.6), 'right': at(2, 0.6)}
        self.fails(plan_of(speakers=same), 'stereo_separation')
        self.fails(plan_of(speakers={'left': at(1.9, 0.6), 'right': at(2.19, 0.6)}), 'stereo_separation')
        self.passes(plan_of(speakers={'left': at(1.9, 0.6), 'right': at(2.21, 0.6)}))
        self.fails(plan_of(listener=at(0.8, 0.6)), 'overlap')
        self.fails(plan_of(listener=at(0.8, 0.8)), 'overlap')
        self.fails(plan_of(subwoofer=SEAT), 'overlap')
        self.fails(plan_of(speakers={'left': at(3, 0.6), 'right': at(1, 0.6)}), 'structure')  # swapped

    def test_sources_in_the_same_place(self):
        room = {'length_m': 4.0, 'width_m': 6.0, 'height_m': 2.6}
        left, right, seat = at(1, 1), at(3, 1), at(2, 3)
        for subs, names in (([left, left, right], ('subwoofers[0]', 'subwoofers[1]', 'subwoofers[2]')),
                            ([left], ('subwoofers[0]',)), ([at(3, 1.25)], ('subwoofers[0]',)),
                            ([at(4, 1, 0.3), at(4, 1.2, 0.3)], ('subwoofers[1]',))):
            with self.subTest(subs=subs):
                speakers = {'left': left, 'right': right, 'subwoofers': subs}
                self.refuses('0.3 m from speakers.', pa.evaluate_placement, room, speakers, seat)
                for plan in (plan_of(room=room, listener=seat, speakers=speakers),
                             plan_of(room=room, listener=seat, speakers={'left': left, 'right': right}, subwoofers=subs)):
                    text = ' '.join(self.fails(plan, 'overlap')['violations'])
                    for name in names:
                        self.assertIn(name, text)
        near = pair(subwoofers=[at(1, 0.3, 0.3), at(1.31, 0.3, 0.3)])
        self.passes(plan_of(speakers=near))
        self.passes(evaluate(near))

    def test_one_way_to_give_the_subwoofers(self):
        one, two = at(1, 0.3, 0.3), at(3, 0.3, 0.3)
        for plan in (plan_of(subwoofer=one, subwoofers=[two]), plan_of(speakers=pair(subwoofer=one, subwoofers=[two])),
                     plan_of(speakers=pair(subwoofer=one), subwoofer=two), plan_of(speakers=pair(subwoofers=[one]), subwoofers=[two])):
            self.assertIn('at most one', self.fails(plan, 'structure')['violations'][0])
        self.passes(plan_of(subwoofer=one, subwoofers=None))

    def test_unknown_fields(self):
        """A second placement under another name would otherwise look checked."""
        hidden = {'left': at(-5, 99), 'right': at(99, -5)}
        optimization = pa.optimize_placement(ROOM)
        for plan in (plan_of(final_placement=hidden), plan_of(send_to_dsp=True), plan_of(speakers=pair(final=at(1, 1))),
                     plan_of(listener={**SEAT, 'final_x_m': 99}), plan_of(room={**ROOM, 'final_length_m': 1}),
                     plan_of(speakers=pair(subwoofer={**at(1, 0.3, 0.3), 'final_x_m': 99})), {1: 2, **plan_of()},
                     {**optimization, 'final_placement': hidden}, {**optimization, 'subwoofers': [at(99, 99)]},
                     {'applied': False, 'evaluation': {**evaluate(), 'evaluation': plan_of()}},
                     {'applied': False, 'optimization': {**optimization, 'final_placement': hidden}},
                     replaced(optimization, ('candidates', 1, 'final_placement'), hidden),
                     replaced(optimization, ('candidates', 1, 'candidates'), [plan_of()])):
            with self.subTest(plan=str(plan)[-80:]):
                self.assertNotIn('final', ' '.join(self.fails(plan, 'structure')['violations']))
        self.assertIs(self.audit(plan_of(final_placement=hidden, peq=[{'type': 'Peaking', 'freq_hz': 63, 'q': 4, 'db': 12.0}],
                                         eq_db=9, level_db=15, send_to_dsp=True, enable=True))['safe'], False)

    def test_a_close_seat_is_no_boost(self):
        """The direct sound is louder than the reverberant one there, which is a positive number of dB."""
        report = evaluate(pair(3.5, 5, width=8.0), at(4, 5.9), WIDE, rt60_s=0.1)
        self.assertGreater(report['reverberation']['direct_to_reverberant_db'], 0)
        self.passes(report)

    def test_boosts(self):
        for name in ('gain_db', 'gain', 'boost_db', 'peak_boost', 'preamp_db', 'volume_db', 'channelGain', 'trim_db', 'db',
                     'eq_db', 'level_db', 'eqDb', 'level_dbfs'):
            for value in (0.1, 6, [0, 3], {'left': 3}, '+3', True):
                with self.subTest(name=name, value=value):
                    self.fails(plan_of(notes=[{name: value}]), 'dsp_boosts')
            for value in (0, -3, [-1, -2.5], None, False):
                with self.subTest(name=name, value=value):
                    self.passes(plan_of(notes=[{name: value}]))
        self.passes(plan_of(do_not_boost=True, volume_m3=60))

    def test_live_audio_fields(self):
        for name in ('playback', 'playback_started', 'apply', 'apply_now', 'autoApply', 'write', 'write_config', 'play', 'live',
                     'live_sound_changed', 'execute', 'commit', 'unmute', 'start'):
            for value in (True, 1, 'now', {}):
                with self.subTest(name=name, value=value):
                    self.fails(plan_of(notes={name: value}), 'live_audio_fields')
            self.passes(plan_of(notes={name: False}))

    def test_malformed_plans(self):
        for plan in (None, [], 'plan', 5, True, NAN, [plan_of()]):
            with self.subTest(plan=str(plan)[:20]):
                self.fails(plan, 'structure', 'applied_flag')
        for plan in ({'applied': False}, {'applied': False, 'evaluation': None}, {'applied': False, 'evaluation': {'applied': False}},
                     {'applied': False, 'candidates': []}, {'applied': False, 'candidates': {}},
                     {'applied': False, 'room': ROOM, 'candidates': [5]},
                     plan_of(speakers=None), plan_of(speakers=[]), plan_of(speakers={'left': at(1, 1)}), plan_of(listener=None),
                     plan_of(subwoofers='sub'), plan_of(subwoofers=[None]), plan_of(subwoofers=[at(1, 0.3, 0.3)] * 100)):
            with self.subTest(plan=str(plan)[:60]):
                self.fails(plan, 'structure')
        self.audit({1: 2, None: 3, 'applied': False})

    def test_one_bad_candidate(self):
        plan = replaced(pa.optimize_placement(ROOM), ('candidates', 3, 'listener', 'y_m'), 6.5)
        self.assertTrue(all('candidates[3]' in text for text in
                            self.fails(plan, 'room_bounds', 'clearances')['violations']))

    def test_claims_of_the_plan_do_not_count(self):
        self.fails(plan_of(listener=at(2, 7), safe=True, ok=True, score=100, violations=[]), 'room_bounds', 'clearances')

    def test_huge_and_deep_plans(self):
        cyclic = plan_of()
        cyclic['self'] = cyclic
        for name, plan in (('deep', {**plan_of(), 'extra': nested(100_000)}), ('cyclic', cyclic),
                           ('wide', {**plan_of(), 'extra': [0] * 100_000}),
                           ('deep room', {**plan_of(), 'room': nested(100_000)})):
            with self.subTest(name=name):
                self.fails(plan, 'structure')
        self.passes(plan_of(notes=nested(30)))
        many = {'applied': False, 'room': ROOM, 'candidates': [plan_of()] * (pa.MAX_PLAN_CANDIDATES + 1)}
        self.fails(many, 'structure')

    def test_rooms_too_deep_to_compare(self):
        """Two separate rooms, so that comparing them would recurse."""
        def looped():
            room = {}
            room['length_m'] = room
            return room
        for name, make in (('deep', lambda: nested(100_000)), ('cyclic', looped)):
            with self.subTest(name=name):
                self.fails({'applied': False, 'room': make(), 'candidates': [{**plan_of(), 'room': make()}]}, 'structure')


# ---- ops MCP -------------------------------------------------------------------------------------
VALID = {EVALUATE: {'room': ROOM, 'speakers': pair(), 'listener': SEAT}, OPTIMIZE: {'room': ROOM}, AUDIT: {'plan': plan_of()}}
RESULTS = {EVALUATE: 'evaluation', OPTIMIZE: 'optimization', AUDIT: 'audit'}


class OpsTools(Case):
    MODES = (('local', None, None), ('local, read-only', fakes.READ_ONLY, None), ('worker', None, fakes.FakeWorker),
             ('worker, read-only', fakes.READ_ONLY, fakes.FakeWorker))

    def servers(self):
        """The server in both modes, with and without write access."""
        for name, overrides, worker in self.MODES:
            with self.subTest(server=name):
                yield fakes.Harness(self, overrides, worker=worker() if worker else None)

    def silent(self, h):
        """Nothing was contacted and nothing was stored."""
        self.assertEqual((h.camilla.events, h.ma.calls, h.system.actions), ([], [], []))
        self.assertEqual(getattr(h.worker, 'calls', []), [])
        self.assertFalse(h.state_dir.exists())

    def call(self, tool, h=None, **args):
        h, before = h or fakes.Harness(self, fakes.READ_ONLY), repr(args)  # repr: NaN is not equal to itself
        result = tools.call(h.ctx, tool, args)
        self.assertEqual(repr(args), before)
        self.assertIs(result['ok'], True)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        self.nothing_applied(result)
        self.silent(h)
        return result

    def refused(self, tool, code='invalid_argument', **args):
        h = fakes.Harness(self, fakes.READ_ONLY)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, tool, args)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        json.dumps(caught.exception.payload(), allow_nan=False)
        self.silent(h)
        return caught.exception

    def test_every_tool_in_every_mode(self):
        for h in self.servers():
            listed = {item['name']: item for item in tools.describe(h.config)}
            for name in NAMES:
                with self.subTest(name=name):
                    self.assertIs(listed[name]['enabled'], True)
                    self.assertIs(listed[name]['annotations']['readOnlyHint'], True)
                    self.assertIn(RESULTS[name], self.call(name, h, **VALID[name]))

    def test_same_result_as_the_engine(self):
        options = {'rt60_s': 0.5, 'preferred_angle_deg': 55}
        self.assertEqual(self.call(EVALUATE, **VALID[EVALUATE], **options)['evaluation'], evaluate(**options))
        options.update(min_wall_clearance_m=0.5, max_front_wall_m=1, ear_height_m=1.2, speaker_height_m=1, max_candidates=100,
                       top_n=2)
        self.assertEqual(set(options), CONSTRAINTS)
        self.assertEqual(self.call(OPTIMIZE, room=ROOM, **options)['optimization'], pa.optimize_placement(ROOM, **options))
        self.assertEqual(self.call(AUDIT, plan=plan_of())['audit'], pa.audit_placement_plan(plan_of()))

    def test_results_pass_the_audit(self):
        for name in (EVALUATE, OPTIMIZE):
            result = self.call(name, **VALID[name])
            for plan in (result, result[RESULTS[name]]):
                self.assertIs(self.call(AUDIT, plan=plan)['safe'], True)

    def test_unsafe_plans_are_results(self):
        for plan in ({}, plan_of(applied=True), plan_of(listener=at(9, 9)), plan_of(speakers=None), plan_of(gain_db=3),
                     plan_of(playback=True), replaced(plan_of(), ('listener', 'x_m'), NAN), plan_of(extra=nested(200))):
            with self.subTest(plan=str(plan)[:60]):
                result = self.call(AUDIT, plan=plan)
                self.assertIs(result['safe'], False)
                self.assertIs(result['audit']['ok'], False)
                self.assertTrue(result['audit']['violations'])

    def test_a_poor_placement_is_a_result(self):
        speakers, seat = Score.BAD
        self.assertEqual(self.call(EVALUATE, room=ROOM, speakers=speakers, listener=seat)['evaluation']['rating'], 'poor')

    def test_invalid_arguments(self):
        valid = VALID[EVALUATE]
        for path, value in ((('room', 'length_m'), 0), (('room', 'width_m'), True), (('listener', 'x_m'), NAN),
                            (('listener', 'y_m'), 9), (('speakers', 'left'), None), (('rt60_s',), 0), (('rt60_s',), '1'),
                            (('preferred_angle_deg',), 90), (('room',), 'garage'), (('speakers',), []), (('listener',), None)):
            with self.subTest(path=path):
                self.refused(EVALUATE, **replaced(valid, path, value))
        for name, values in {'min_wall_clearance_m': (0, 4), 'max_front_wall_m': (0, 11), 'ear_height_m': (0, 2.4),
                             'speaker_height_m': (0, 2.4), 'preferred_angle_deg': (44, 76), 'rt60_s': (0, 100),
                             'max_candidates': (0, 1001, 5.5), 'top_n': (0, 21, 5.5)}.items():
            for value in (*values, True, NAN, INF, '1', None):
                with self.subTest(name=name, value=value):
                    self.assertIn(name, self.refused(OPTIMIZE, room=ROOM, **{name: value}).message)
        for plan in (None, [], 'plan', 5):
            self.refused(AUDIT, plan=plan)
        for name in NAMES:
            for field in VALID[name]:
                with self.subTest(name=name, missing=field):
                    self.refused(name, **{key: value for key, value in VALID[name].items() if key != field})

    def test_infeasible(self):
        error = self.refused(OPTIMIZE, room=ROOM, min_wall_clearance_m=2, max_front_wall_m=3)
        self.assertEqual(error.details['reason'], 'infeasible')

    def test_unknown_fields(self):
        for name in NAMES:
            for field in ('apply', 'path', 'playback'):
                with self.subTest(name=name, field=field):
                    self.assertIn(field, self.refused(name, **VALID[name], **{field: True}).message)
        self.refused(EVALUATE, **replaced(VALID[EVALUATE], ('speakers', 'gain_db'), 3))

    def test_a_wrong_engine_result_is_not_returned(self):
        for name, function in ((EVALUATE, 'evaluate_placement'), (OPTIMIZE, 'optimize_placement'),
                               (AUDIT, 'audit_placement_plan')):
            good = getattr(pa, function)(*VALID[name].values())
            for value in (True, None, 0):
                with self.subTest(name=name, applied=value), \
                        mock.patch.object(pa, function, return_value={**good, 'applied': value}):
                    self.assertIn('applied', self.refused(name, 'unsafe_parameter', **VALID[name]).details['broken_limits'])
        bad = replaced(pa.optimize_placement(ROOM), ('candidates', 0, 'listener', 'y_m'), 9)
        with mock.patch.object(pa, 'optimize_placement', return_value=bad):
            self.assertIn('room_bounds', self.refused(OPTIMIZE, 'unsafe_parameter', room=ROOM).details['broken_limits'])

    def test_registration_and_schemas(self):
        listed = {item['name']: item for item in tools.registry()}
        for name, fields in FIELDS.items():
            with self.subTest(name=name):
                schema = tools.BY_NAME[name].schema
                check_schema(schema)
                self.assertIs(tools.BY_NAME[name].access, tools.READ)
                self.assertEqual((listed[name]['access'], listed[name]['canonical']), ('read', None))
                self.assertNotIn(name, REGISTRY.names())  # the canonical server and the agent do not have them
                self.assertEqual(set(schema['properties']), fields)
                self.assertEqual(set(schema['required']), set(VALID[name]))
                self.assertIs(schema['additionalProperties'], False)
                for field in VALID[name]:  # nested objects are open: the engine checks them
                    self.assertEqual(set(schema['properties'][field]), {'type', 'description'})
                    self.assertEqual(schema['properties'][field]['type'], 'object')
                self.assertTrue(all(item.get('description') for item in schema['properties'].values()))
                self.assertIn(tools.PLAN_NOTE, tools.BY_NAME[name].description)

    def test_discovery(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            self.assertIn('placement', acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in NAMES:
                self.assertEqual([domain for domain, (_, names) in discovery.DOMAINS.items() if name in names], ['acoustics'])
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'], listed[name]['enabled']),
                                 ('read', True, True))

    def test_the_modules_open_nothing(self):
        for module, imports in ((pa, {'math', 're', 'room_acoustics'}),
                                (placement_ops, {'contextlib', '', 'acoustics_ops', 'errors', 'loudness_ops'})):
            nodes = list(ast.walk(ast.parse(Path(module.__file__).read_text(encoding='utf-8'))))
            found = {alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names}
            found |= {node.module or '' for node in nodes if isinstance(node, ast.ImportFrom)}
            self.assertEqual(found, imports)
            names = {node.id for node in nodes if isinstance(node, ast.Name)}
            self.assertFalse(names & {'open', 'exec', 'eval', '__import__'})


if __name__ == '__main__':
    unittest.main()
