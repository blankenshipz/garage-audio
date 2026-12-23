"""Ops MCP room profile, room modes, measurement plan, guided session state machine, averaging, and the
measurement resources/prompt. Synthetic only (fakes and a simulated room).
"""
import importlib.util
import json
import math
import os
import stat
import threading
import unittest
from pathlib import Path

from garage_audio.ops_mcp import content, measure_session, room_model, tools
from garage_audio.ops_mcp.errors import OpsError

FIXTURES = Path(__file__).parent / 'fixtures/ops_mcp'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fakes = _load('ops_mcp_fakes', FIXTURES / 'fakes.py')
try:
    import numpy  # noqa: F401
    sim = _load('ops_mcp_room_sim', FIXTURES / 'room_sim.py')
except ImportError:
    sim = None

PROFILE = {'dimensions_m': {'length': 5.0, 'width': 3.7, 'height': 2.6},
           'speakers': {'left': {'x': 0.9, 'y': 0.6, 'z': 1.0}, 'right': {'x': 2.8, 'y': 0.6, 'z': 1.0},
                        'sub': {'x': 0.4, 'y': 0.4, 'z': 0.2}},
           'listening_positions': {'main': {'x': 1.85, 'y': 3.1, 'ear_height': 1.1}},
           'seating': {'width': 1.8, 'depth': 0.9}}


NAN, INF = float('nan'), float('inf')


def call(h, tool, **args):
    return tools.call(h.ctx, tool, args)


class RoomProfile(unittest.TestCase):
    def test_partial_updates_units_and_remove(self):
        h = fakes.Harness(self)
        first = call(h, 'room_profile_get')
        self.assertEqual(first['profile'], {})
        self.assertIn('dimensions_m.length', first['missing'])
        call(h, 'room_profile_update', set={'dimensions_m': {'length': 16.4, 'width': 12.1}}, units='ft')
        call(h, 'room_profile_update', set={'dimensions_m': {'height': 260}}, units='cm')
        call(h, 'room_profile_update', set={'notes': 'garage door on the back wall', 'obstacles': ['workbench']})
        profile = call(h, 'room_profile_get')['profile']
        self.assertAlmostEqual(profile['dimensions_m']['length'], 16.4 * 0.3048, places=3)
        self.assertAlmostEqual(profile['dimensions_m']['width'], 12.1 * 0.3048, places=3)
        self.assertAlmostEqual(profile['dimensions_m']['height'], 2.6, places=3)
        self.assertEqual(profile['obstacles'], ['workbench'])
        call(h, 'room_profile_update', remove=['notes'])
        self.assertNotIn('notes', call(h, 'room_profile_get')['profile'])
        path = Path(h.config.state_dir) / room_model.PROFILE_FILE
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_positions_must_be_inside_the_room(self):
        h = fakes.Harness(self)
        call(h, 'room_profile_update', set={'dimensions_m': {'length': 5, 'width': 4, 'height': 2.5}})
        with self.assertRaises(OpsError):
            call(h, 'room_profile_update', set={'speakers': {'left': {'x': 7, 'y': 1, 'z': 1}}})
        with self.assertRaises(OpsError):  # schema: unknown fields are rejected
            call(h, 'room_profile_update', set={'windows': 3})
        self.assertNotIn('speakers', call(h, 'room_profile_get')['profile'])

    def test_remove_reports_paths_that_do_not_exist(self):
        h = fakes.Harness(self)
        call(h, 'room_profile_update', set={**PROFILE, 'notes': 'brick walls', 'obstacles': ['workbench']})
        before = call(h, 'room_profile_get')['profile']
        for path in ('notes.x', 'obstacles.0', 'speakers.lefft', 'speakers.sub2', 'shape', 'shape.x', 'windows'):
            with self.subTest(path=path):
                out = call(h, 'room_profile_update', remove=[path])
                self.assertEqual(out['not_removed'], [path])
                after = call(h, 'room_profile_get')['profile']
                self.assertEqual({**after, 'updated_at': 0}, {**before, 'updated_at': 0})
        out = call(h, 'room_profile_update', remove=['speakers.lefft', 'speakers.sub', 'notes'])
        self.assertEqual(out['not_removed'], ['speakers.lefft'])
        self.assertEqual(set(out['profile']['speakers']), {'left', 'right'})
        self.assertNotIn('notes', out['profile'])
        self.assertNotIn('not_removed', call(h, 'room_profile_update', remove=['obstacles']))

    def test_seating_is_bounded(self):
        h = fakes.Harness(self)
        for key in ('width', 'depth'):
            for bad in (0, 0.29, 10.1):
                with self.subTest(key=key, value=bad):
                    with self.assertRaises(OpsError) as caught:
                        room_model.validate_profile({'seating': {key: bad}})
                    self.assertEqual(caught.exception.code, 'invalid_argument')
                    with self.assertRaises(OpsError) as caught:
                        call(h, 'room_profile_update', set={'seating': {key: bad}})
                    self.assertEqual(caught.exception.code, 'invalid_argument')
            for good in (0.3, 0.9, 10):
                with self.subTest(key=key, value=good):
                    out = call(h, 'room_profile_update', set={'seating': {key: good}})
                    self.assertEqual(out['profile']['seating'][key], good)


class DamagedProfile(unittest.TestCase):
    # (path of the damaged value, the value, the paths reported)
    CASES = [((section,), bad, [section])
             for section in ('dimensions_m', 'speakers', 'listening_positions', 'seating')
             for bad in ([], [1, 2], 'text', 3, None, True)]
    CASES += [(path, bad, ['.'.join(path)])
              for path in (('dimensions_m', 'length'), ('dimensions_m', 'width'), ('dimensions_m', 'height'),
                           ('speakers', 'sub', 'x'), ('speakers', 'left', 'z'),
                           ('listening_positions', 'main', 'x'), ('listening_positions', 'main', 'ear_height'),
                           ('seating', 'width'), ('seating', 'depth'))
              for bad in ('3.1', NAN, INF, True, None, [], {}, -1, 10 ** 400, 1e308)]
    CASES += [(path, bad, ['.'.join(path)])
              for path in (('speakers', 'sub'), ('listening_positions', 'main'))
              for bad in ([], 'text', 3, None, True)]
    CASES += [(('dimensions_m', 'length'), 0, ['dimensions_m.length']),
              (('dimensions_m', 'depth'), 3, ['dimensions_m.depth']),
              (('speakers', 'lefft'), {'x': 1}, ['speakers.lefft']),
              (('listening_positions', 'main', 'label'), 4, ['listening_positions.main.label']),
              (('notes',), ['a'], ['notes']), (('shape',), {}, ['shape']), (('windows',), 3, ['windows']),
              (('updated_at',), True, ['updated_at']), (('updated_at',), NAN, ['updated_at']),
              (('obstacles',), 'workbench', ['obstacles']), (('obstacles',), {'0': 'a'}, ['obstacles']),
              (('obstacles',), ['workbench', 3, None, 'car'], ['obstacles.1', 'obstacles.2'])]

    def store(self, h, text):
        directory = Path(h.config.state_dir)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / room_model.PROFILE_FILE
        path.write_text(text if isinstance(text, str) else json.dumps(text))
        return path

    @staticmethod
    def damaged(path, bad):
        profile = json.loads(json.dumps({**PROFILE, 'notes': 'brick', 'obstacles': ['workbench'], 'updated_at': 5.5}))
        parent = profile
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = bad
        return profile

    def test_every_tool_survives_and_update_repairs(self):
        h = fakes.Harness(self)
        for path, bad, ignored in self.CASES:
            with self.subTest(path=path, bad=str(bad)[:20]):
                self.store(h, self.damaged(path, bad))
                got = call(h, 'room_profile_get')
                self.assertEqual(got['ignored'], ignored)
                json.dumps(got, allow_nan=False)
                try:
                    json.dumps(call(h, 'room_modes'), allow_nan=False)
                    self.assertTrue({'length', 'width', 'height'} <= set(got['profile']['dimensions_m']))
                except OpsError as error:
                    self.assertEqual(error.code, 'room_incomplete')
                call(h, 'room_modes', dimensions_m=PROFILE['dimensions_m'])
                call(h, 'measure_plan')
                call(h, 'measure_session_start', positions=4, replace=True)
                out = call(h, 'room_profile_update', set=PROFILE)
                self.assertEqual(out['ignored'], ignored)
                for section, value in PROFILE.items():
                    self.assertEqual(out['profile'][section], value)
                after = call(h, 'room_profile_get')
                self.assertNotIn('ignored', after)
                self.assertEqual(after['profile'], out['profile'])
                self.assertNotIn('ignored', call(h, 'room_profile_update', set={'notes': 'ok'}))

    def test_undamaged_fields_are_kept(self):
        clean, dropped = room_model.sanitize(self.damaged(('speakers', 'sub', 'x'), 'left'))
        expected = self.damaged(('speakers', 'sub'), {'y': 0.4, 'z': 0.2})
        self.assertEqual((clean, dropped), (expected, ['speakers.sub.x']))

    def test_an_object_with_nothing_usable_is_missing(self):
        h = fakes.Harness(self)
        self.store(h, {'speakers': {'sub': {'x': 'left'}}})
        got = call(h, 'room_profile_get')
        self.assertEqual(got['profile'], {})
        self.assertEqual(got['ignored'], ['speakers.sub.x'])
        self.assertIn('speakers.sub', got['missing'])

    def test_removing_a_malformed_field_succeeds(self):
        h = fakes.Harness(self)
        self.store(h, {'speakers': [1], 'notes': 'brick'})
        out = call(h, 'room_profile_update', remove=['speakers'])
        self.assertEqual(out['ignored'], ['speakers'])
        self.assertNotIn('not_removed', out)
        self.assertNotIn('ignored', call(h, 'room_profile_get'))

    def test_unreadable_file_still_fails(self):
        h = fakes.Harness(self)
        for text in ('{"notes": ', '', '[]', '"text"', '3', 'null'):
            path = self.store(h, text)
            for tool, args in (('room_profile_get', {}), ('room_modes', {}), ('measure_plan', {}),
                               ('measure_session_start', {}), ('room_profile_update', {'set': PROFILE})):
                with self.subTest(text=text, tool=tool):
                    with self.assertRaises(OpsError) as caught:
                        call(h, tool, **args)
                    self.assertEqual(caught.exception.code, 'unreadable')
            self.assertEqual(path.read_text(), text)

    def test_every_field_of_the_tool_schema_is_kept(self):
        def example(schema):
            if schema['type'] == 'object':
                return {key: example(item) for key, item in schema['properties'].items()}
            return {'array': ['a'], 'string': 'a', 'number': 2.0}[schema['type']]
        profile = example(tools.PROFILE)
        self.assertEqual(room_model.sanitize(profile), (profile, []))


class RoomModes(unittest.TestCase):
    def test_axial_modes(self):
        modes = room_model.axial_modes({'length': 5.0, 'width': 3.7, 'height': 2.6}, 100)
        expected = sorted([(n * 343.0 / 10.0) for n in (1, 2)] + [343.0 / 7.4, 2 * 343.0 / 7.4] + [343.0 / 5.2])
        got = [m['freq_hz'] for m in modes]
        self.assertEqual(len(got), len(expected))
        for g, e in zip(got, expected):
            self.assertAlmostEqual(g, e, delta=0.5)

    def test_advice_for_bad_seat_and_corner_sub(self):
        h = fakes.Harness(self)
        profile = json.loads(json.dumps(PROFILE))
        profile['listening_positions']['main']['y'] = 2.5   # exactly half the length
        profile['listening_positions']['main']['ear_height'] = 1.3  # half the height
        call(h, 'room_profile_update', set=profile)
        out = call(h, 'room_modes')
        text = ' '.join(out['advice'])
        self.assertIn('middle of the room length', text)
        self.assertIn('half the ceiling height', text)
        self.assertIn('corner', text)
        length1 = [m for m in out['seat_coupling'] if m['axis'] == 'length' and m['order'] == 1][0]
        self.assertLess(length1['at_seat'], 0.1)
        self.assertIn('null', length1['effect'])
        self.assertIn('schroeder_hz_estimate', out)

    def test_what_if_dimensions_and_missing(self):
        h = fakes.Harness(self)
        with self.assertRaises(OpsError) as caught:
            call(h, 'room_modes')
        self.assertEqual(caught.exception.code, 'room_incomplete')
        out = call(h, 'room_modes', dimensions_m={'length': 20, 'width': 13, 'height': 8}, units='ft')
        self.assertAlmostEqual(out['axial_modes'][0]['freq_hz'], 343.0 / (2 * 20 * 0.3048), delta=0.2)
        self.assertEqual(call(h, 'room_profile_get')['profile'], {})  # what-if does not store


class Plan(unittest.TestCase):
    def test_plan_scaled_described_and_bounded(self):
        h = fakes.Harness(self)
        call(h, 'room_profile_update', set=PROFILE)
        for count in (4, 6, 8):
            with self.subTest(count=count):
                out = call(h, 'measure_plan', positions=count, radius_m=0.3)
                positions = out['positions']
                self.assertEqual(len(positions), count + 1)
                self.assertEqual(positions[0]['role'], 'main')
                ids = [p['id'] for p in positions]
                self.assertEqual(len(set(ids)), len(ids))
                for p in positions[1:]:
                    r = math.hypot(p['offset_m']['right'], p['offset_m']['forward'])
                    self.assertAlmostEqual(r, 0.3, places=2)
                    self.assertEqual(p['height_m'], 1.1)
                    self.assertRegex(p['description'], r'\d+ cm')
                    self.assertRegex(p['description_imperial'], r'\d+ (in|ft)')
                    self.assertIn('seat', p['description'])
        out = call(h, 'measure_plan', positions=4, radius_m=0.3)
        self.assertIn('about 30 cm to the left of the centre of the seat', out['positions'][1]['description'])
        self.assertIn('about 1 ft to the left of the center of the seat', out['positions'][1]['description_imperial'])
        self.assertIn('straight up', out['mic_orientation'])
        self.assertIn('horizontally', call(h, 'measure_plan', mic_orientation='0')['mic_orientation'])
        with self.assertRaises(OpsError):
            call(h, 'measure_plan', positions=9)
        with self.assertRaises(OpsError):
            call(h, 'measure_plan', positions=3)

    def test_radius_limited_by_seating_and_walls_warned(self):
        h = fakes.Harness(self)
        profile = json.loads(json.dumps(PROFILE))
        profile['seating'] = {'width': 0.6}
        profile['listening_positions']['main']['x'] = 0.45  # the left position ends 15 cm from the wall
        call(h, 'room_profile_update', set=profile)
        out = call(h, 'measure_plan', positions=4, radius_m=1.0)
        self.assertEqual(out['radius_m'], 0.3)
        self.assertTrue(out['warnings'])

    def room(self, seat=None, dims=True, **positions):
        """A harness whose stored profile has the 5 x 3.7 x 2.6 m room and these seats."""
        h = fakes.Harness(self)
        if seat:
            positions['main'] = seat
        profile = {'listening_positions': positions} if positions else {}
        if dims:
            profile['dimensions_m'] = PROFILE['dimensions_m']
        call(h, 'room_profile_update', set=profile)
        return h

    def refused(self, h, tool, **args):
        with self.assertRaises(OpsError) as caught:
            call(h, tool, **args)
        self.assertEqual(caught.exception.code, 'invalid_argument')
        return caught.exception

    def outside(self, out):
        return [p['id'] for p in out['positions'] if p['outside_room']]

    def test_position_behind_the_back_wall_is_outside(self):
        out = call(self.room({'x': 1.85, 'y': 4.9}), 'measure_plan')
        self.assertEqual([p['id'] for p in out['positions']], [f'P{i}' for i in range(len(out['positions']))])
        self.assertEqual(out['positions'][4]['room_m']['y'], 5.2)
        for p in out['positions']:
            self.assertIs(p['outside_room'], p['id'] == 'P4', p['id'])
        self.assertEqual([w for w in out['warnings'] if w.startswith('P4 ')],
                         ['P4 would be outside the room (back wall); skip it'])
        self.assertIn('P1 is within 20 cm of a wall; move it inward or skip it', out['warnings'])

    def test_corner_seat_keeps_every_position(self):
        out = call(self.room({'x': 0.3, 'y': 4.8}), 'measure_plan', positions=8, radius_m=1.5)
        self.assertEqual([p['id'] for p in out['positions']], [f'P{i}' for i in range(9)])
        for p in out['positions'][1:]:  # not moved
            self.assertAlmostEqual(math.hypot(p['offset_m']['right'], p['offset_m']['forward']), 1.5, places=2)
        self.assertEqual(self.outside(out), ['P1', 'P4', 'P5', 'P7', 'P8'])
        self.assertIn('P1 would be outside the room (left wall); skip it', out['warnings'])
        self.assertIn('P4 would be outside the room (back wall); skip it', out['warnings'])
        self.assertIn('P7 would be outside the room (left wall and back wall); skip it', out['warnings'])
        warned = [w.split()[0] for w in out['warnings']]
        self.assertEqual(len(set(warned)), len(warned))  # one warning per position

    def test_each_wall_is_named(self):
        for seat, ident, wall in (({'x': 0.25, 'y': 2.5}, 'P1', 'left'), ({'x': 3.45, 'y': 2.5}, 'P2', 'right'),
                                  ({'x': 1.85, 'y': 0.25}, 'P3', 'front'), ({'x': 1.85, 'y': 4.75}, 'P4', 'back')):
            with self.subTest(wall=wall):
                out = call(self.room(seat), 'measure_plan', positions=4, radius_m=0.3)
                self.assertEqual(self.outside(out), [ident])
                self.assertEqual(out['warnings'], [f'{ident} would be outside the room ({wall} wall); skip it'])

    def test_position_exactly_on_a_wall_is_not_outside(self):
        out = call(self.room({'x': 0.3, 'y': 4.7}), 'measure_plan', positions=4, radius_m=0.3)
        self.assertEqual(self.outside(out), [])
        self.assertEqual(out['warnings'], [f'{p} is within 20 cm of a wall; move it inward or skip it'
                                           for p in ('P1', 'P4')])

    def test_unknown_room_or_seat_is_not_judged(self):
        for h, located in ((self.room({'x': 0.1, 'y': 0.1}, dims=False), True), (self.room(), False)):
            with self.subTest(located=located):
                out = call(h, 'measure_plan')
                self.assertEqual(out['warnings'], [])
                for p in out['positions']:
                    self.assertNotIn('outside_room', p)
                    self.assertEqual('room_m' in p, located)

    def test_main_seat_near_a_wall_is_kept(self):
        for seat in ({'x': 1.85, 'y': 4.9}, {'x': 1.85, 'y': 5.0}, {'x': 0.0, 'y': 0.0}):
            with self.subTest(seat=seat):
                out = call(self.room(seat), 'measure_plan')
                self.assertIs(out['positions'][0]['outside_room'], False)
                (warning,) = [w for w in out['warnings'] if w.startswith('P0 ')]
                self.assertIn("keep it where the listener's head is", warning)
                self.assertIn('strong bass', warning)
                self.assertNotIn('skip', warning)
                self.assertNotIn('outside', warning)

    def test_listening_position_must_be_stored(self):
        h = self.room({'x': 1.85, 'y': 3.1}, seat2={'x': 1.0, 'y': 3.1})
        for tool in ('measure_plan', 'room_modes', 'measure_session_start'):
            with self.subTest(tool=tool):
                error = self.refused(h, tool, listening_position='seat5')
                self.assertEqual(error.details['stored_listening_positions'], ['main', 'seat2'])
                self.assertIn('seat5', error.message)
                self.assertIn('room_profile_update', error.message)
        self.assertEqual(call(h, 'measure_plan', listening_position='seat2')['positions'][0]['room_m']['x'], 1.0)
        self.assertTrue(call(h, 'room_modes', listening_position='seat2')['seat_coupling'])
        h = self.room()  # no stored seat at all
        self.assertEqual(self.refused(h, 'measure_plan', listening_position='seat5')
                         .details['stored_listening_positions'], [])
        self.assertTrue(call(h, 'measure_plan')['positions'])
        self.assertEqual(call(h, 'room_modes')['seat_coupling'], [])
        self.assertEqual(call(h, 'measure_session_start')['phase'], 'await_placement')

    def test_ear_height_must_be_below_the_ceiling(self):
        low = {'length': 5.0, 'width': 3.7, 'height': 1.9}
        h = fakes.Harness(self)
        call(h, 'room_profile_update', set={'dimensions_m': low})
        for tool in ('measure_plan', 'measure_session_start'):
            for ear in (1.9, 2.5):
                with self.subTest(tool=tool, ear=ear):
                    self.assertIn('ear height', self.refused(h, tool, ear_height_m=ear).message)
        self.assertEqual(call(h, 'measure_plan', ear_height_m=1.8)['ear_height_m'], 1.8)
        # Stored at the ceiling: every tool that uses the stored value refuses, an argument overrides it.
        call(h, 'room_profile_update', set={'listening_positions': {'main': {'x': 1.85, 'y': 3.1, 'ear_height': 1.9}}})
        for tool in ('measure_plan', 'measure_session_start', 'room_modes'):
            with self.subTest(tool=tool, ear='stored'):
                self.refused(h, tool)
        self.assertEqual(call(h, 'measure_plan', ear_height_m=1.1)['ear_height_m'], 1.1)
        # The default (1.1 m) fits every room the profile accepts, so only the function can be given a lower one.
        with self.assertRaises(OpsError) as caught:
            room_model.plan({'dimensions_m': {**low, 'height': 1.1}}, count=4, radius=0.3)
        self.assertEqual(caught.exception.code, 'invalid_argument')

    def test_refused_start_keeps_the_active_session(self):
        h = self.room({'x': 1.85, 'y': 3.1})
        sid = call(h, 'measure_session_start')['session_id']
        self.refused(h, 'measure_session_start', replace=True, listening_position='seat5')
        self.assertEqual(call(h, 'measure_session_status')['session_id'], sid)


class Averaging(unittest.TestCase):
    LOOPBACK = {'timing_source': 'loopback', 'timing_confidence': 'high'}

    def rec(self, db, phase=None, ident='x', timing=LOOPBACK):
        points = []
        for i in range(97):
            f = 20.0 * 2 ** (i / 12.0)
            if f > 20000:
                break
            p = {'frequency_hz': f, 'db': db}
            if phase is not None:
                p['phase_deg'] = phase
            points.append(p)
        return {'id': ident, 'points': points, 'timing': timing}

    def test_vector_refuses_mixed_or_low_confidence_timing(self):
        acoustic = {'timing_source': 'acoustic_reference', 'timing_confidence': 'low'}
        low_loop = {'timing_source': 'loopback', 'timing_confidence': 'low'}
        cases = {'mixed sources': (self.LOOPBACK, {'timing_source': 'rew', 'timing_confidence': 'high'}),
                 'acoustic (always low)': (acoustic, acoustic), 'low loopback': (self.LOOPBACK, low_loop),
                 'no timing': (self.LOOPBACK, None)}
        for name, (t1, t2) in cases.items():
            records = [self.rec(0.0, 0.0, 'a', t1), self.rec(0.0, 5.0, 'b', t2)]
            with self.subTest(name), self.assertRaises(OpsError) as caught:
                measure_session.average_records(records, 'vector')
            self.assertEqual(caught.exception.code, 'timing_low_confidence')
            self.assertTrue(measure_session.vector_timing_issues(records))
            # Explicit acceptance computes the average; power averaging never needs timing.
            points, _ = measure_session.average_records(records, 'vector', allow_low_confidence=True)
            self.assertTrue(points)
            measure_session.average_records(records, 'power')
        self.assertEqual(measure_session.vector_timing_issues([self.rec(0.0, 0.0), self.rec(0.0, 0.0)]), [])

    def test_vector_low_confidence_result_is_flagged(self):
        h = fakes.Harness(self)
        acoustic = {'timing_source': 'acoustic_reference', 'timing_confidence': 'low'}
        ids = [h.ctx.history.save({'kind': 'measurement', 'source': 'builtin_sweep', 'channel': 'left', 'label': 't',
                                   **{k: v for k, v in self.rec(0.0, 10.0 * n, timing=acoustic).items() if k != 'id'}})['id']
               for n in range(2)]
        with self.assertRaises(OpsError) as caught:
            call(h, 'measure_average', measurement_ids=ids, method='vector')
        self.assertEqual(caught.exception.code, 'timing_low_confidence')
        out = call(h, 'measure_average', measurement_ids=ids, method='vector', allow_low_confidence=True)
        self.assertTrue(out['low_confidence'])
        self.assertTrue(out['low_confidence_reasons'])
        stored = h.ctx.history.get(out['measurement_id'])
        self.assertTrue(stored['low_confidence'])
        self.assertIn('LOW-CONFIDENCE', stored['notes'])
        plain = call(h, 'measure_average', measurement_ids=ids)  # power: no flag
        self.assertNotIn('low_confidence', plain)

    def test_power_average(self):
        points, spread = measure_session.average_records([self.rec(0.0), self.rec(-10.0)], 'power')
        expected = 10 * math.log10((1 + 0.1) / 2)
        for p in points:
            self.assertAlmostEqual(p['db'], expected, places=2)
        self.assertAlmostEqual(spread['median_std_db'], 5.0, places=1)

    def test_vector_average_cancels_opposite_phase(self):
        points, _ = measure_session.average_records([self.rec(0.0, 0.0), self.rec(0.0, 180.0)], 'vector')
        self.assertTrue(all(p['db'] < -60 for p in points))
        same, _ = measure_session.average_records([self.rec(0.0, 10.0), self.rec(-6.0206, 10.0)], 'vector')
        self.assertTrue(all(abs(p['db'] - 20 * math.log10(0.75)) < 0.01 for p in same))
        self.assertTrue(all(abs(p['phase_deg'] - 10.0) < 0.01 for p in same))

    def test_vector_needs_phase_and_overlap(self):
        with self.assertRaises(OpsError):
            measure_session.average_records([self.rec(0.0), self.rec(0.0, 0.0)], 'vector')
        narrow = {'id': 'n', 'points': [{'frequency_hz': 15000.0, 'db': 0.0}, {'frequency_hz': 25000.0, 'db': 0.0}]}
        with self.assertRaises(OpsError):
            measure_session.average_records([self.rec(0.0), narrow], 'power')
        with self.assertRaises(OpsError):
            measure_session.average_records([self.rec(0.0)], 'power')

    def test_average_tool_stores_history(self):
        h = fakes.Harness(self)
        ids = []
        for level in (75.0, 69.0):
            text = fakes.rew_export(fakes.synthetic_response(level=level))
            ids.append(call(h, 'room_import_measurement', text=text, channel='left')['measurement_id'])
        out = call(h, 'measure_average', measurement_ids=ids)
        self.assertEqual(out['channel'], 'left')
        avg = h.ctx.history.get(out['measurement_id'])
        self.assertEqual(avg['source'], 'power_average')
        self.assertAlmostEqual(avg['points'][100]['db'], 10 * math.log10((10 ** 7.5 + 10 ** 6.9) / 2), places=2)
        right = call(h, 'room_import_measurement', text=fakes.rew_export(fakes.synthetic_response()),
                     channel='right')['measurement_id']
        with self.assertRaises(OpsError):  # mixed channels need an explicit label channel
            call(h, 'measure_average', measurement_ids=[ids[0], right])
        mixed = call(h, 'measure_average', measurement_ids=[ids[0], right], channel='sum')
        self.assertEqual(mixed['channel'], 'sum')


@unittest.skipIf(sim is None, 'numpy (measurement extra) not installed')
class Session(unittest.TestCase):
    def setUp(self):
        self.h = sim.harness(fakes, self)
        call(self.h, 'room_profile_update', set=PROFILE)

    def sweep(self, sid, channel, **extra):
        return call(self.h, 'measure_sweep', channel=channel, session_id=sid,
                    sweep_seconds=1.5, **extra)

    def test_full_guided_flow_and_handoff(self):
        h = self.h
        started = call(h, 'measure_session_start', positions=4, radius_m=0.3, channels=['left', 'right'])
        sid = started['session_id']
        self.assertEqual(started['phase'], 'await_placement')
        self.assertIn('warning', started)  # no calibration
        self.assertIn('Wait for the user to confirm', started['next_step'])
        with self.assertRaises(OpsError) as caught:  # nothing plays before the placement is confirmed
            self.sweep(sid, 'left')
        self.assertEqual(caught.exception.code, 'session_state')
        with self.assertRaises(OpsError):
            call(h, 'measure_session_confirm_placement', session_id=sid, position_id='P1')
        self.assertEqual(h.room.played, [])
        gains = {}
        for index in range(5):
            pid = f'P{index}'
            # Each position hears the left speaker at a slightly different level.
            gains[pid] = -6.0 + 0.8 * index
            h.room.speakers[0].gain_db = gains[pid]
            h.room._irs.clear()
            view = call(h, 'measure_session_confirm_placement', session_id=sid, position_id=pid)
            self.assertEqual(view['phase'], 'await_noise_check')
            with self.assertRaises(OpsError):
                self.sweep(sid, 'left')
            noise = call(h, 'measure_noise_check', session_id=sid, seconds=1)
            self.assertEqual(noise['verdict'], 'ok')
            self.assertEqual(noise['session']['phase'], 'await_sweeps')
            if index == 0:
                self.assertIn('measure_level_check', noise['session']['next_step'])
                for channel in ('left', 'right'):
                    level = call(h, 'measure_level_check', channel=channel, session_id=sid)
                    self.assertTrue(level['ok'])
            first = self.sweep(sid, 'left')
            self.assertEqual(first['session']['phase'], 'await_sweeps')
            second = self.sweep(sid, 'right')
            self.assertEqual(second['session']['phase'], 'position_review')
            self.assertIn('action=next', second['session']['next_step'])
            stored = h.ctx.history.get(first['measurement_id'])
            self.assertEqual((stored['position_id'], stored['session_id']), (pid, sid))
            if index == 1:  # redo one channel: the old measurement is superseded
                redo = call(h, 'measure_session_advance', session_id=sid, action='redo_channel', channel='right')
                self.assertEqual(redo['phase'], 'await_sweeps')
                self.sweep(sid, 'right')
            if index == 2:  # a fresh context on the same state dir resumes the same step
                resumed = fakes.Harness(self, {'state_dir': str(h.state_dir)})
                status = tools.call(resumed.ctx, 'measure_session_status', {})
                self.assertEqual((status['session_id'], status['phase'], status['current_position']),
                                 (sid, 'position_review', 'P2'))
            nxt = call(h, 'measure_session_advance', session_id=sid, action='next')
        self.assertEqual(nxt['phase'], 'ready_to_finish')
        session_file = Path(h.config.state_dir) / measure_session.SESSION_DIR / f'{sid}.json'
        self.assertEqual(stat.S_IMODE(session_file.stat().st_mode), 0o600)
        finished = call(h, 'measure_session_finish', session_id=sid)
        self.assertEqual(finished['status'], 'finished')
        averages = finished['result']['averages']
        self.assertEqual(averages['left']['positions'], 5)
        self.assertEqual(averages['left']['method'], 'power')
        # The power average at 1 kHz matches the analytic average of the five per-position levels.
        left = h.ctx.history.get(averages['left']['measurement_id'])
        base = sim.Speaker(3.0, 0.0, h.room.speakers[0].resonances).response_db(1000.0)
        expected = 10 * math.log10(sum(10 ** ((g + base) / 10) for g in gains.values()) / len(gains))
        at_1k = min(left['points'], key=lambda p: abs(math.log(p['frequency_hz'] / 1000.0)))
        self.assertAlmostEqual(at_1k['db'], expected, delta=0.3)
        # Hand-off to the existing EQ tools.
        comparison = call(h, 'room_compare_to_target', measurement_id=averages['left']['measurement_id'])
        self.assertGreater(comparison['largest_deviations'][0]['deviation_db'], 5.0)  # the 50 Hz peak
        peq = call(h, 'room_propose_peq', measurement_id=averages['left']['measurement_id'], channel='left')
        self.assertIn('proposal_id', peq)
        main_ids = list(finished['result']['main_position_measurement_ids'].values())
        alignment = call(h, 'room_propose_alignment', measurement_ids=main_ids)
        self.assertAlmostEqual(alignment['delay_ms']['left'], 0.6, delta=0.1)
        with self.assertRaises(OpsError):
            call(h, 'measure_session_advance', session_id=sid, action='next')

    def test_noisy_room_blocks_until_accepted_and_skip_rules(self):
        h = self.h
        h.ctx.measure_capture = sim.default_room(noise_dbfs=-30.0, loop=(3, 1))
        sid = call(h, 'measure_session_start', positions=4, channels=['left'])['session_id']
        with self.assertRaises(OpsError):  # the main position cannot be skipped
            call(h, 'measure_session_advance', session_id=sid, action='skip_position')
        call(h, 'measure_session_confirm_placement', session_id=sid, position_id='P0')
        noisy = call(h, 'measure_noise_check', session_id=sid, seconds=1)
        self.assertEqual(noisy['verdict'], 'too_noisy')
        self.assertEqual(noisy['session']['phase'], 'await_noise_check')
        accepted = call(h, 'measure_noise_check', session_id=sid, seconds=1, accept_noisy=True)
        self.assertEqual(accepted['session']['phase'], 'await_sweeps')
        self.sweep(sid, 'left')
        call(h, 'measure_session_advance', session_id=sid, action='next', accept_quality=True)
        skipped = call(h, 'measure_session_advance', session_id=sid, action='skip_position')
        self.assertEqual(skipped['current_position'], 'P2')
        with self.assertRaises(OpsError) as caught:
            call(h, 'measure_session_finish', session_id=sid)
        self.assertEqual(caught.exception.code, 'session_state')
        partial = call(h, 'measure_session_finish', session_id=sid, allow_partial=True)
        self.assertTrue(partial['result']['partial'])
        self.assertEqual(partial['result']['averages']['left']['method'], 'single')

    def _two_positions(self, h):
        sid = call(h, 'measure_session_start', positions=4, channels=['left', 'right'])['session_id']
        for pid in ('P0', 'P1'):
            call(h, 'measure_session_confirm_placement', session_id=sid, position_id=pid)
            call(h, 'measure_noise_check', session_id=sid, seconds=1)
            for channel in ('left', 'right'):
                timing = self.sweep(sid, channel)['timing']
                self.assertEqual((timing['timing_source'], timing['timing_confidence']), ('loopback', 'high'))
            call(h, 'measure_session_advance', session_id=sid, action='next', accept_quality=True)
        return sid

    def test_finish_vector_refuses_low_confidence_without_partial_saves(self):
        h = self.h
        sid = self._two_positions(h)
        status = call(h, 'measure_session_status', session_id=sid)
        weak = status['positions'][1]['channels']['right']['measurement_id']
        real_get = h.ctx.history.get

        def get(ident):  # one right-channel sweep with low-confidence timing (e.g. a weak loopback)
            record = real_get(ident)
            if ident == weak:
                record = {**record, 'timing': {**record['timing'], 'timing_confidence': 'low'}}
            return record
        h.ctx.history.get = get
        before = h.ctx.history.list(1000)
        with self.assertRaises(OpsError) as caught:
            call(h, 'measure_session_finish', session_id=sid, method='vector', allow_partial=True)
        self.assertEqual(caught.exception.code, 'timing_low_confidence')
        self.assertEqual(h.ctx.history.list(1000), before)  # left (fine) was not saved either
        self.assertEqual(call(h, 'measure_session_status', session_id=sid)['status'], 'active')
        flagged = call(h, 'measure_session_finish', session_id=sid, method='vector', allow_partial=True,
                       allow_low_confidence=True)
        averages = flagged['result']['averages']
        self.assertNotIn('low_confidence', averages['left'])
        self.assertTrue(averages['right']['low_confidence'])

    def test_finish_vector_with_loopback_timing(self):
        h = self.h
        sid = self._two_positions(h)
        finished = call(h, 'measure_session_finish', session_id=sid, method='vector', allow_partial=True)
        for channel in ('left', 'right'):
            with self.subTest(channel=channel):
                self.assertEqual(finished['result']['averages'][channel]['method'], 'vector')
                self.assertNotIn('low_confidence', finished['result']['averages'][channel])

    def test_quality_redo_must_be_handled(self):
        h = self.h
        h.ctx.measure_capture = sim.default_room(loop=(3, 1), disconnected=True)
        sid = call(h, 'measure_session_start', positions=4, channels=['left'])['session_id']
        call(h, 'measure_session_confirm_placement', session_id=sid, position_id='P0')
        h.ctx.measure_capture = sim.default_room(loop=(3, 1))  # noise check ok, then the mic "falls out"
        call(h, 'measure_noise_check', session_id=sid, seconds=1)
        h.ctx.measure_capture = sim.default_room(loop=(3, 1), disconnected=True)
        result = self.sweep(sid, 'left')
        self.assertEqual(result['quality']['status'], 'redo')
        self.assertIn('Redo', result['session']['next_step'])
        with self.assertRaises(OpsError) as caught:
            call(h, 'measure_session_advance', session_id=sid, action='next')
        self.assertEqual(caught.exception.code, 'session_quality')
        again = call(h, 'measure_session_advance', session_id=sid, action='redo_position')
        self.assertEqual(again['phase'], 'await_placement')

    def _ready_for_sweeps(self, h):
        sid = call(h, 'measure_session_start', positions=4, channels=['left'])['session_id']
        call(h, 'measure_session_confirm_placement', session_id=sid, position_id='P0')
        call(h, 'measure_noise_check', session_id=sid, seconds=1)
        return sid

    def _paused_sweep(self, h, sid, during):
        """Run a session sweep whose playback pauses so ``during()`` runs while it is in flight."""
        room, inside, release = h.ctx.measure_capture, threading.Event(), threading.Event()

        class Paused:
            def __getattr__(self, name):
                return getattr(room, name)

            def play_and_record(self, **kwargs):
                inside.set()
                release.wait(10)
                return room.play_and_record(**kwargs)

        h.ctx.measure_capture = Paused()
        out = {}

        def run():
            try:
                out['result'] = self.sweep(sid, 'left')
            except OpsError as error:
                out['error'] = error
        worker = threading.Thread(target=run)
        worker.start()
        self.assertTrue(inside.wait(10))
        try:
            during()
        finally:
            release.set()
            worker.join(30)
            h.ctx.measure_capture = room
        self.assertFalse(worker.is_alive())
        return out

    def test_advance_refused_while_this_session_is_measuring(self):
        h = self.h
        sid = self._ready_for_sweeps(h)
        refused = {}

        def during():
            for action in ('redo_position', 'redo_channel', 'skip_position', 'next'):
                with self.assertRaises(OpsError) as caught:
                    call(h, 'measure_session_advance', session_id=sid, action=action, channel='left')
                refused[action] = caught.exception.code
        out = self._paused_sweep(h, sid, during)
        self.assertEqual(set(refused.values()), {'busy'}, refused)
        self.assertEqual(out['result']['session']['phase'], 'position_review')  # attached normally
        p0 = call(h, 'measure_session_status', session_id=sid)['positions'][0]
        self.assertEqual(p0['channels']['left']['measurement_id'], out['result']['measurement_id'])

    def test_result_discarded_when_the_step_changed_during_the_sweep(self):
        # Another server process (its own runtime, so no in-process busy check) redoes the position while
        # this one is sweeping: the finished sweep must not be attached to the redone position.
        h = self.h
        sid = self._ready_for_sweeps(h)
        other = fakes.Harness(self, {'state_dir': str(h.state_dir)})
        redo = {}

        def during():
            redo['view'] = tools.call(other.ctx, 'measure_session_advance', {'session_id': sid,
                                                                             'action': 'redo_position'})
        out = self._paused_sweep(h, sid, during)
        self.assertEqual(redo['view']['phase'], 'await_placement')
        result = out['result']
        self.assertIn('not attached', result['session_note'])
        status = call(h, 'measure_session_status', session_id=sid)
        self.assertEqual(status['phase'], 'await_placement')  # placement and noise check still required
        p0 = status['positions'][0]
        self.assertEqual((p0['state'], p0['channels']), ('pending', {}))
        h.ctx.history.get(result['measurement_id'])  # still stored in the history
        with self.assertRaises(OpsError):
            self.sweep(sid, 'left')

    def test_one_active_session_and_cancel(self):
        h = self.h
        sid = call(h, 'measure_session_start', positions=4)['session_id']
        with self.assertRaises(OpsError) as caught:
            call(h, 'measure_session_start', positions=4)
        self.assertEqual(caught.exception.code, 'session_active')
        replaced = call(h, 'measure_session_start', positions=5, replace=True)
        self.assertNotEqual(replaced['session_id'], sid)
        self.assertEqual(call(h, 'measure_session_status', session_id=sid)['status'], 'cancelled')
        cancelled = call(h, 'measure_session_cancel', session_id=replaced['session_id'])
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertIsNone(cancelled['aborted_running_measurement'])
        with self.assertRaises(OpsError):
            call(h, 'measure_session_confirm_placement', session_id=replaced['session_id'], position_id='P0')

    def test_session_uses_calibration_and_orientation(self):
        h = self.h
        text = '"Sens Factor =-1dB, SERNO: 0000000"\n' + '\n'.join(f'{f} 0.0' for f in (20, 100, 1000, 10000, 20000))
        cal = call(h, 'measure_import_calibration', text=text, name='mic 0deg')
        started = call(h, 'measure_session_start', positions=4, channels=['left'], calibration_id=cal['calibration_id'])
        self.assertIn('horizontally', started['plan']['mic_orientation'])
        self.assertNotIn('warning', started)
        sid = started['session_id']
        call(h, 'measure_session_confirm_placement', session_id=sid, position_id='P0')
        call(h, 'measure_noise_check', session_id=sid, seconds=1)
        result = self.sweep(sid, 'left')
        self.assertTrue(result['calibration_applied'])

    def test_bad_ids_and_unknown_channels(self):
        h = self.h
        for bad in ('../x', 'nope'):
            with self.subTest(bad=bad), self.assertRaises(OpsError):
                call(h, 'measure_session_status', session_id=bad)
        sid = call(h, 'measure_session_start', positions=4, channels=['left'])['session_id']
        call(h, 'measure_session_confirm_placement', session_id=sid, position_id='P0')
        call(h, 'measure_noise_check', session_id=sid, seconds=1)
        with self.assertRaises(OpsError) as caught:
            self.sweep(sid, 'right')
        self.assertEqual(caught.exception.code, 'invalid_argument')


class OutsidePositions(unittest.TestCase):
    """The guided session with a position behind the back wall; needs no numpy."""

    def setUp(self):
        self.h = fakes.Harness(self)
        call(self.h, 'room_profile_update', set={'dimensions_m': PROFILE['dimensions_m'],
                                                 'listening_positions': {'main': {'x': 1.85, 'y': 4.9}}})

    def edit(self, sid, change):
        """Apply ``change`` to the stored session file."""
        path = Path(self.h.config.state_dir) / measure_session.SESSION_DIR / f'{sid}.json'
        session = json.loads(path.read_text())
        change(session)
        path.write_text(json.dumps(session))

    def at_p4(self):
        """Start a session, store P0 as done (a sweep needs numpy) and skip to P4: (start response, P4 view)."""
        started = call(self.h, 'measure_session_start')
        sid = started['session_id']

        def finish_main(session):
            session['positions']['P0']['state'] = 'done'
            session['current'] = 1
        self.edit(sid, finish_main)
        for _ in range(3):
            view = call(self.h, 'measure_session_advance', session_id=sid, action='skip_position')
            if view['current_position'] != 'P4':
                self.assertIn('ask the user to put the mic', view['next_step'])
        self.assertEqual((view['current_position'], view['phase']), ('P4', 'await_placement'))
        return started, view

    def test_start_reports_the_plan_warnings(self):
        started = call(self.h, 'measure_session_start')
        self.assertIn('P4 would be outside the room (back wall); skip it', started['plan']['warnings'])
        for warning in started['plan']['warnings']:
            self.assertIn(warning, started['warning'])
        self.assertIn('no active 90-degree microphone calibration', started['warning'])  # still there
        self.assertIn('ask the user to put the mic', started['next_step'])  # P0 is always placed

    def test_agent_is_told_to_skip_an_outside_position(self):
        started, view = self.at_p4()
        self.assertIn('P4', view['next_step'])
        self.assertIn('outside the room', view['next_step'])
        self.assertIn('do not ask the user to place the mic there', view['next_step'])
        self.assertIn('measure_session_advance with action=skip_position', view['next_step'])
        self.assertNotIn('measure_session_confirm_placement', view['next_step'])
        after = call(self.h, 'measure_session_advance', session_id=started['session_id'], action='skip_position')
        self.assertEqual(after['current_position'], 'P5')
        self.assertEqual({p['id']: p['state'] for p in after['positions']}['P4'], 'skipped')
        self.assertIn('ask the user to put the mic', after['next_step'])

    def test_session_stored_by_an_older_version(self):
        sid = self.at_p4()[0]['session_id']

        def make_legacy(session):
            for position in session['plan']['positions']:
                del position['outside_room']
        self.edit(sid, make_legacy)
        text = call(self.h, 'measure_session_status', session_id=sid)['next_step']
        self.assertIn('Position P4', text)
        self.assertIn('ask the user to put the mic', text)
        self.assertIn('measure_session_confirm_placement', text)
        self.assertNotIn('outside the room', text)

    def test_refused_start_keeps_the_active_session(self):
        sid = call(self.h, 'measure_session_start')['session_id']
        before = call(self.h, 'measure_session_status')
        low = {**PROFILE['dimensions_m'], 'height': 1.9}
        call(self.h, 'room_profile_update', set={'dimensions_m': low})
        for args in ({'listening_position': 'seat5'}, {'ear_height_m': 1.9}):
            with self.subTest(args=args):
                with self.assertRaises(OpsError) as caught:
                    call(self.h, 'measure_session_start', replace=True, **args)
                self.assertEqual(caught.exception.code, 'invalid_argument')
                self.assertEqual(call(self.h, 'measure_session_status'), before)
        self.assertEqual((before['session_id'], before['status']), (sid, 'active'))


class ResourcesAndPrompt(unittest.TestCase):
    def test_measurement_resources(self):
        h = fakes.Harness(self)
        self.assertEqual(content.read_resource(h.ctx, 'garage-audio://room/profile')['profile'], {})
        self.assertIsNone(content.read_resource(h.ctx, 'garage-audio://measure/session')['session'])
        call(h, 'room_profile_update', set=PROFILE)
        plan = content.read_resource(h.ctx, 'garage-audio://measure/plan')
        self.assertIsNone(plan['session_id'])
        self.assertGreaterEqual(len(plan['plan']['positions']), 5)
        sid = call(h, 'measure_session_start', positions=4)['session_id']
        self.assertEqual(content.read_resource(h.ctx, 'garage-audio://measure/plan')['session_id'], sid)
        self.assertEqual(content.read_resource(h.ctx, 'garage-audio://measure/session')['phase'], 'await_placement')

    def test_guided_prompt_requires_confirmation(self):
        text = content.get_prompt('guided-room-measurement', {'channels': 'left,right', 'units': 'imperial'})['text']
        self.assertIn('left,right', text)
        self.assertIn('imperial', text)
        self.assertNotIn('user_confirmed', text)   # consent is a human approval record, not an argument
        self.assertIn('approval_required', text)
        self.assertIn('never try to run it yourself', text)
        self.assertIn('measure_abort', text)
        self.assertIn('Never assume the mic is placed', text)
        with self.assertRaises(OpsError):
            content.get_prompt('guided-room-measurement', {'volume': 'max'})


if __name__ == '__main__':
    unittest.main()
