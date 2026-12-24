"""The decay, schedule, sleep timer and bundle operations of the agent harness, called as the application calls them.

Standard library only, on temporary directories. No device, sound or network. Every value is synthetic.
"""
import copy
import json
import math
import os
import random
import socket
import stat
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import audio_config, dsp_snapshots, listening_scenes, playback_schedules, room_decay, source_routing
from garage_audio import profile_bundles as pb
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

OPERATIONS = {'decay.analyze', 'decay.compare', 'decay.treatment', 'schedule.list', 'schedule.upsert',
              'schedule.delete', 'schedule.evaluate', 'sleep_timer.set', 'sleep_timer.status', 'sleep_timer.clear',
              'bundle.export', 'bundle.inspect', 'bundle.diff', 'bundle.import'}
RATE = 8000
ROOM = {'length_m': 6, 'width_m': 4, 'height_m': 3}
LIVE = {'63': 2.4, '125': 2.2, '250': 2.0, '500': 1.8, '1000': 1.6, '2000': 1.4, '4000': 1.1}
GOOD = {'63': 0.6, '125': 0.6, '250': 0.55, '500': 0.5, '1000': 0.5, '2000': 0.45, '4000': 0.4}
DEAD = {'500': 0.12, '1000': 0.11, '2000': 0.08, '4000': 0.06}
NIGHT = {'id': 'night', 'name': 'Night', 'days': ['mon'], 'start_hhmm': '22:00', 'end_hhmm': '07:00',
         'max_volume_pct': 30}
SCHEDULES, SCENES, SNAPSHOTS = 'playback-schedules.json', pb.SCENES_FILE, pb.SNAPSHOTS_FILE
START = datetime.fromisoformat('2026-01-05T12:00:00+00:00').timestamp()  # a Monday
# Written in pieces, so that this file holds no host-specific value itself.
HOST_TEXT = {'IPv4 address': '.'.join(('10', '1', '2', '3')), 'local host name': 'speaker' + '.loc' + 'al',
             'API key': 's' + 'k-' + 'a1b2c3d4e5f6', 'bearer token': 'Bea' + 'rer abcdef123456',
             'device path': '/d' + 'ev/snd/x', 'home path': '/ho' + 'me/someone/music'}


def impulse(rt60, seconds=0.8, echo_ms=None):
    """An exponential decay with this RT60, optionally with one strong late reflection."""
    source = random.Random(1)
    result = [source.choice((-1, 1)) * 10 ** (-3 * index / RATE / rt60) for index in range(int(RATE * seconds))]
    result[0] = 1.0
    if echo_ms:
        result[round(echo_ms * RATE / 1000)] += 2.0
    return result


def gains(value, key=''):
    """Every number under a key that names a gain, at any depth."""
    if isinstance(value, dict):
        for name, item in value.items():
            yield from gains(item, name if 'gain' in name else key)
    elif isinstance(value, list):
        for item in value:
            yield from gains(item, key)
    elif key and type(value) in (int, float):
        yield value


def scene(name='Evening', gain=-4, identifier='evening'):
    return listening_scenes.create(identifier, name, 'Soft', {'mains': [{'freq': 60, 'q': 4, 'gain': gain}],
                                                             'sub': []}, -3, 50, 90)


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.store = self.new_store('state')
        self.root = self.store.root
        network = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)

    def new_store(self, name):
        root = self.base / name
        root.mkdir(mode=0o700)
        store = Store(root)
        self.addCleanup(store.close)
        store.clock = lambda: self.now
        return store

    now = START

    def run_op(self, operation, store=None, application=None, **args):
        before = copy.deepcopy(args)
        result = (store or self.store).execute(operation, args, application)
        self.assertEqual(args, before)
        json.dumps(result, allow_nan=False)
        return result

    def failure(self, code, operation, store=None, **args):
        with self.subTest(operation=operation, args=str(args)[:100]):
            with self.assertRaises(AgentFailure) as caught:
                (store or self.store).execute(operation, args, None)
            self.assertEqual(caught.exception.code, code, caught.exception.message)
            self.assertTrue(caught.exception.message)
            return caught.exception

    def invalid(self, operation, **args):
        """Refused by the schema, before any domain code runs."""
        with self.subTest(operation=operation, args=str(args)[:100]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def files(self, store=None):
        """The bytes of every stored file, without the conversations and the backups."""
        root = (store or self.store).root
        return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob('*') if path.is_file()
                and path.relative_to(root).parts[0] not in ('agent-sessions', pb.BACKUP_DIRECTORY)}


class Surface(Case):
    def test_exactly_the_documented_operations(self):
        groups = ('decay', 'schedule', 'sleep_timer', 'bundle')
        self.assertEqual({name for name in SCHEMAS if name.split('.')[0] in groups}, OPERATIONS)
        contract = (Path(__file__).resolve().parents[1] / 'API_CONTRACT.md').read_text()
        for name in OPERATIONS:
            with self.subTest(name):
                check_schema(OPERATION_SCHEMAS[name])
                self.assertIs(OPERATION_SCHEMAS[name]['additionalProperties'], False)
                self.assertTrue(f'| `{name}` |' in contract, 'not in API_CONTRACT.md')

    def test_every_operation_is_dispatched(self):
        bundle = self.run_op('bundle.export')['bundle']
        arguments = {'decay.analyze': ROOM, 'decay.compare': {'before': {'bands': LIVE}, 'after': {'bands': GOOD}},
                     'decay.treatment': ROOM, 'schedule.upsert': NIGHT, 'schedule.delete': {'id': 'night'},
                     'sleep_timer.set': {'duration_minutes': 5},
                     **{f'bundle.{name}': {'bundle': bundle} for name in ('inspect', 'diff', 'import')}}
        for name in SCHEMAS:  # in this order a rule is saved before it is deleted
            if name in OPERATIONS:
                with self.subTest(name):
                    self.invalid(name, **arguments.get(name, {}), unknown=1)
                    self.assertIsInstance(self.run_op(name, **arguments.get(name, {})), dict)

    def test_other_operations_keep_their_argument_types(self):
        self.assertEqual(OPERATION_SCHEMAS['acoustic.record']['properties']['bands']['type'], 'array')
        self.assertEqual(OPERATION_SCHEMAS['routing.delete']['properties']['id']['pattern'],
                         f'^{source_routing.RULE_ID.pattern}$')
        self.assertEqual(OPERATION_SCHEMAS['fleet.plan_sync']['properties']['bundle'], {'type': 'object'})


class Decay(Case):
    def run_op(self, operation, **args):
        result = super().run_op(operation, **args)
        if operation.startswith('decay.'):
            self.assertEqual(super().run_op(operation, **args), result)  # the same every time
            self.assertEqual(os.listdir(self.root), ['agent-sessions'])  # nothing was stored
            self.assertTrue(all(gain <= 0 for gain in gains(result)))
            self.assertIn('Never boost', result['safety_rule'])
        return result

    def test_impulse_response(self):
        result = self.run_op('decay.analyze', samples=impulse(0.5), sample_rate_hz=RATE)
        self.assertEqual((result['source'], result['room_type'], result['room']), ('impulse_response', 'garage', None))
        self.assertAlmostEqual(result['broadband']['rt60_s'], 0.5, delta=0.02)
        self.assertEqual(result['broadband']['clarity_source'], 'measured')
        self.assertAlmostEqual(result['broadband']['c80_db'], 10 * math.log10(10 ** (.48 / 0.5) - 1), delta=0.5)
        self.assertGreater(result['broadband']['c80_db'], result['broadband']['c50_db'])
        self.assertTrue(result['bands'])
        self.assertEqual(result['echoes']['reflections'], [])
        echo = self.run_op('decay.analyze', samples=impulse(0.5, echo_ms=60), sample_rate_hz=RATE)
        self.assertTrue(any(abs(item['delay_ms'] - 60) < 1 for item in echo['echoes']['reflections']))

    def test_band_map(self):
        result = self.run_op('decay.analyze', bands=LIVE)
        self.assertEqual(result['source'], 'octave_band_map')
        self.assertEqual({str(band['center_hz']): band['rt60_s'] for band in result['bands']}, LIVE)
        self.assertEqual(result['broadband']['rt60_metric'], 'mid_band_mean')
        self.assertIs(result['target']['compliant'], False)
        self.assertIs(self.run_op('decay.analyze', bands=GOOD)['target']['compliant'], True)
        detailed = self.run_op('decay.analyze', bands={'500': {'t30_s': 0.5, 'c50_db': 4}, '1000': 0.4},
                               broadband=0.45, room_type='living_room')
        self.assertEqual((detailed['room_type'], detailed['broadband']['rt60_s']), ('living_room', 0.45))
        self.assertEqual((detailed['bands'][0]['rt60_s'], detailed['bands'][0]['c50_db']), (0.5, 4))

    def test_room_estimate(self):
        result = self.run_op('decay.analyze', **ROOM, surface=0.1)
        self.assertEqual((result['source'], result['room']['volume_m3'], result['room']['surface_area_m2']),
                         ('room_estimate', 72, 108))
        factor = 24 * math.log(10) / 343 * 72 / 108
        for band in result['room']['bands']:
            self.assertAlmostEqual(band['sabine_rt60_s'], factor / 0.1, 3)
            self.assertAlmostEqual(band['eyring_rt60_s'], factor / -math.log(0.9), 3)
        times = {surface: self.run_op('decay.analyze', **ROOM, surface=surface)['broadband']['rt60_s']
                 for surface in room_decay.SURFACES}
        self.assertGreater(times['concrete'], times['drywall'])
        self.assertGreater(times['drywall'], times['treated'])
        self.assertEqual(self.run_op('decay.analyze', **ROOM)['room']['surface'], 'drywall')  # that of a garage

    def test_refused_analyses(self):
        samples = {'samples': impulse(0.5, 0.2), 'sample_rate_hz': RATE}
        for args in ({}, {'room_type': 'garage'}, {'length_m': 6}, {'length_m': 6, 'width_m': 4},
                     {'surface': 'concrete'}, {'samples': [1, 0]}, {'sample_rate_hz': RATE}, {'broadband': 0.5},
                     {**samples, 'bands': GOOD}, {**samples, 'broadband': 0.5}, {**samples, **ROOM},
                     {'bands': GOOD, **ROOM}, {'bands': GOOD, 'surface': 'concrete'}, {**ROOM, 'broadband': 0.5},
                     {'samples': [0, 0, 0], 'sample_rate_hz': RATE}):
            self.failure('invalid_request', 'decay.analyze', **args)
        for args in ({'bands': {}}, {'bands': {'100': 0.5}}, {'bands': {'500': 0}}, {'bands': {'500': -1}},
                     {'bands': {'500': True}}, {'bands': {'500': {'gain_db': 3}}}, {'bands': [0.5]},
                     {'samples': [], 'sample_rate_hz': RATE}, {'samples': ['1'], 'sample_rate_hz': RATE},
                     {'samples': [math.nan], 'sample_rate_hz': RATE}, {'samples': [1], 'sample_rate_hz': 100},
                     {**ROOM, 'surface': 'velvet'}, {**ROOM, 'surface': 1}, {**ROOM, 'height_m': 0},
                     {**ROOM, 'room_type': 'cathedral'}):
            self.invalid('decay.analyze', **args)

    def test_the_number_of_samples_is_limited_at_run_time(self):
        for name in ('decay.analyze', 'decay.treatment'):
            self.assertNotIn('maxItems', OPERATION_SCHEMAS[name]['properties']['samples'])
        samples = impulse(0.3, 0.4)
        self.run_op('decay.analyze', samples=samples, sample_rate_hz=RATE)
        with mock.patch.object(room_decay, 'MAX_SAMPLES', len(samples) - 1):
            for name in ('decay.analyze', 'decay.treatment'):
                self.failure('invalid_request', name, samples=samples, sample_rate_hz=RATE)

    def test_compare(self):
        better = self.run_op('decay.compare', before={'bands': LIVE}, after={'bands': GOOD})
        self.assertEqual(better['verdict'], 'improved')
        self.assertLess(better['broadband']['change_s'], 0)
        self.assertGreater(better['compliance']['score_change'], 0)
        self.assertEqual(better['compliance']['bands_regressed_hz'], [])
        worse = self.run_op('decay.compare', before={'bands': GOOD}, after={'bands': LIVE})
        self.assertEqual(worse['verdict'], 'regressed')
        self.assertEqual(worse['broadband']['change_s'], -better['broadband']['change_s'])
        self.assertEqual(worse['compliance']['bands_regressed_hz'],
                         better['compliance']['bands_newly_compliant_hz'])
        # A shorter decay is not always better.
        self.assertEqual(self.run_op('decay.compare', before={'bands': GOOD}, after={'bands': DEAD})['verdict'],
                         'regressed')
        self.assertEqual(self.run_op('decay.compare', before={'bands': GOOD}, after={'bands': GOOD})['verdict'],
                         'unchanged')

    def test_compare_takes_what_analyze_returns(self):
        profiles = [self.run_op('decay.analyze', **args) for args in (
            {'samples': impulse(1.2, 1.6), 'sample_rate_hz': RATE}, {'bands': GOOD})]
        result = self.run_op('decay.compare', before=profiles[0], after=profiles[1], room_type='studio_control')
        self.assertEqual(result['room_type'], 'studio_control')
        self.assertTrue(any('impulse response' in note for note in result['notes']))

    def test_refused_comparisons(self):
        good = {'bands': GOOD}
        for bad in ({}, {'bands': {}}, {'bands': {'100': 1}}, {'bands': {'500': 'long'}}, {'samples': [1, 0]},
                    {'bands': {'8000': 0.4}}):  # the last one has no band in common
            self.failure('invalid_request', 'decay.compare', before=good, after=bad)
            self.failure('invalid_request', 'decay.compare', before=bad, after=good)
        for args in ({}, {'before': good}, {'before': good, 'after': None}, {'before': [], 'after': good},
                     {'before': good, 'after': good, 'room_type': 'cave'}):
            self.invalid('decay.compare', **args)

    def test_treatment_never_boosts(self):
        cases = ({**ROOM, 'surface': 'concrete'}, {**ROOM, 'surface': 'treated'}, {'bands': LIVE}, {'bands': GOOD},
                 {'bands': DEAD}, {'bands': LIVE, **ROOM}, {'profile': {'bands': LIVE}},
                 {'samples': impulse(1.2, 1.6, echo_ms=60), 'sample_rate_hz': RATE})
        for args in cases:
            for room_type in room_decay.ROOM_TYPES:
                with self.subTest(args=str(args)[:80], room_type=room_type):
                    result = self.run_op('decay.treatment', **args, room_type=room_type)
                    self.assertIs(result['applied'], False)
                    self.assertEqual(result['max_recommended_eq_gain_db'], 0.0)
                    self.assertEqual(result['safety_checks'], {'cut_only_verified': True, 'max_eq_gain_db': 0.0})
                    self.assertTrue(all(item['eq_can_fix'] is False for item in result['physical_treatment_required']))
                    for cut in result['dsp_cut_only_candidates']:
                        self.assertIn(cut['band_hz'], room_decay.LOW_BANDS_HZ)
                        self.assertLessEqual(max(cut['suggested_gain_db']), 0)

    def test_treatment_advice(self):
        result = self.run_op('decay.treatment', **ROOM, surface='concrete')
        self.assertIn('bass_trap', [item['type'] for item in result['treatments']])
        self.assertTrue(all(item['area_m2'] for item in result['treatments'] if item['type'] == 'bass_trap'))
        self.assertTrue(result['dsp_cut_only_candidates'])
        after = result['estimated_result']['after']['eyring']['broadband_rt60_s']
        self.assertLess(after, result['broadband']['rt60_s'])
        self.assertIsNone(self.run_op('decay.treatment', bands=LIVE)['estimated_result'])
        profile = self.run_op('decay.analyze', bands=LIVE)
        self.assertEqual(self.run_op('decay.treatment', profile=profile), self.run_op('decay.treatment', bands=LIVE))
        dead = self.run_op('decay.treatment', bands=DEAD)
        self.assertIn('over_damped_room', [item['id'] for item in dead['diagnoses']])

    def test_refused_treatments(self):
        for args in ({}, {'surface': 'concrete'}, {'length_m': 6}, {'bands': LIVE, 'length_m': 6},
                     {'bands': LIVE, 'surface': 'concrete'}, {'profile': {'bands': LIVE}, 'bands': LIVE},
                     {'profile': {}}, {'samples': [1, 0]}):
            self.failure('invalid_request', 'decay.treatment', **args)

    def test_unsafe_advice_is_not_returned(self):
        real = room_decay.recommend_treatments

        def broken(change):
            def call(*args, **options):
                advice = real(*args, **options)
                change(advice)
                return advice
            return call
        for change in (lambda advice: advice.update(max_recommended_eq_gain_db=0.1),
                       lambda advice: advice['dsp_cut_only_candidates'][0].update(max_gain_db=3),
                       lambda advice: advice['dsp_cut_only_candidates'][0].update(suggested_gain_db=[-6, 2]),
                       lambda advice: advice['physical_treatment_required'][0].update(eq_can_fix=True)):
            with mock.patch.object(room_decay, 'recommend_treatments', broken(change)):
                self.failure('safety_violation', 'decay.treatment', bands=LIVE)


class Schedules(Case):
    def stored(self):
        return json.loads((self.root / SCHEDULES).read_text())

    def evaluate(self, now):
        result = self.run_op('schedule.evaluate', now=now, timezone='UTC')
        self.assertEqual((result['applied'], result['playback_started']), (False, False))
        return result

    def test_a_rule_is_saved_at_once(self):
        self.assertEqual(self.run_op('schedule.list'), {'rule_count': 0, 'max_rules': 32, 'rules': [],
                                                        'sleep_timer': None, 'timezone': 'host_local'})
        self.assertFalse((self.root / SCHEDULES).exists())
        result = self.run_op('schedule.upsert', **NIGHT)
        rule = {**NIGHT, 'enabled': True, 'scene_id': None, 'action': 'cap_and_scene'}
        self.assertEqual(result, {'created': True, 'rule': rule, 'notes': []})
        self.assertEqual(self.stored()['rules'], [rule])
        self.assertEqual(stat.S_IMODE((self.root / SCHEDULES).stat().st_mode), 0o600)
        self.assertEqual(sorted(os.listdir(self.root)), ['agent-sessions', SCHEDULES])  # no temporary file is left
        other = Store(self.root)  # a restart
        self.addCleanup(other.close)
        self.assertEqual(self.run_op('schedule.list', store=other)['rules'], [rule])
        # A rule of the list can be saved again as it is, and replaces the old one as a whole.
        self.assertIs(self.run_op('schedule.upsert', **rule)['created'], False)
        changed = {key: value for key, value in rule.items() if key != 'max_volume_pct'}
        result = self.run_op('schedule.upsert', **changed)
        self.assertIsNone(result['rule']['max_volume_pct'])
        self.assertIn('no effect', result['notes'][0])
        self.assertEqual(self.run_op('schedule.list')['rule_count'], 1)

    def test_a_failed_write_keeps_the_old_file(self):
        self.run_op('schedule.upsert', **NIGHT)
        before = self.files()
        with mock.patch.object(playback_schedules.private_records, 'write', side_effect=OSError('disk full')):
            self.failure('storage_invalid', 'schedule.upsert', **{**NIGHT, 'id': 'other'})
            self.failure('storage_invalid', 'schedule.delete', id='night')
            self.failure('storage_invalid', 'sleep_timer.set', duration_minutes=5)
        self.assertEqual(self.files(), before)

    def test_a_damaged_file_is_left_alone(self):
        (self.root / SCHEDULES).write_text('{"rules": 1}')
        (self.root / SCHEDULES).chmod(0o600)
        before = self.files()
        for name, args in (('schedule.list', {}), ('schedule.evaluate', {}), ('schedule.upsert', NIGHT),
                           ('schedule.delete', {'id': 'night'}), ('sleep_timer.set', {'duration_minutes': 5}),
                           ('sleep_timer.status', {}), ('sleep_timer.clear', {})):
            self.failure('storage_invalid', name, **args)
        self.assertEqual(self.files(), before)

    def test_refused_rules(self):
        for change in ({'max_volume_pct': 0}, {'max_volume_pct': 101}, {'max_volume_pct': 30.5}, {'days': []},
                       {'days': ['monday']}, {'days': ['mon', 'mon']}, {'days': 'weekdays'}, {'enabled': 1},
                       {'action': 'play'}, {'start_hhmm': '24:00'}, {'end_hhmm': '7:00'}, {'id': 'Night'},
                       {'id': '../x'}, {'name': ''}, {'name': 'x' * 61}, {'gain_db': 3}):
            self.invalid('schedule.upsert', **{**NIGHT, **change})
        for field in ('id', 'name', 'days', 'start_hhmm', 'end_hhmm'):
            self.invalid('schedule.upsert', **{key: value for key, value in NIGHT.items() if key != field})
        for change in ({'end_hhmm': '22:00'}, {'name': '   '}, {'name': 'a\u202eb'}):
            self.failure('invalid_request', 'schedule.upsert', **{**NIGHT, **change})
        self.assertEqual(self.files(), {})

    def test_the_scene_of_a_rule_must_exist(self):
        self.failure('not_found', 'schedule.upsert', **NIGHT, scene_id='evening')
        listening_scenes.SceneStore(self.root / SCENES).save(scene())
        for identifier in ('evening', sorted(listening_scenes.BUILTIN_IDS)[0]):
            self.assertEqual(self.run_op('schedule.upsert', **NIGHT, scene_id=identifier)['rule']['scene_id'],
                             identifier)
        result = self.run_op('schedule.upsert', **NIGHT, scene_id='evening', action='stop_playback')
        self.assertIn('not used', result['notes'][0])

    def test_the_number_of_rules_is_limited(self):
        for index in range(playback_schedules.MAX_RULES):
            self.run_op('schedule.upsert', **{**NIGHT, 'id': f'rule-{index}'})
        self.failure('storage_limit', 'schedule.upsert', **NIGHT)
        self.assertIs(self.run_op('schedule.upsert', **{**NIGHT, 'id': 'rule-3'})['created'], False)

    def test_delete(self):
        rule = self.run_op('schedule.upsert', **NIGHT)['rule']
        before = self.files()
        self.failure('not_found', 'schedule.delete', id='other')
        self.assertEqual(self.files(), before)
        self.assertEqual(self.run_op('schedule.delete', id='night'), {'deleted': True, 'id': 'night', 'rule': rule})
        self.assertEqual(self.stored()['rules'], [])
        self.failure('not_found', 'schedule.delete', id='night')

    def test_a_window_past_midnight_belongs_to_its_first_day(self):
        self.run_op('schedule.upsert', **NIGHT)
        before = self.files()
        for now, active in (('2026-01-05T21:59:59', False), ('2026-01-05T22:00:00', True),
                            ('2026-01-06T06:59:59', True), ('2026-01-06T07:00:00', False),
                            ('2026-01-05T03:00:00', False), ('2026-01-06T23:00:00', False)):
            with self.subTest(now=now):
                result = self.evaluate(now + '+00:00')
                self.assertEqual([rule['id'] for rule in result['active_rules']], ['night'] if active else [])
                self.assertEqual(result['volume_ceiling_pct'], 30 if active else None)
        # The offset fixes the moment; the rules are read in the time zone.
        self.assertTrue(self.evaluate('2026-01-05T17:30:00-05:00')['active_rules'])
        self.assertFalse(self.evaluate('2026-01-05T22:30:00+05:00')['active_rules'])
        self.assertEqual(self.files(), before)

    def test_the_strictest_rule_counts(self):
        listening_scenes.SceneStore(self.root / SCENES).save(scene())
        rules = ({'id': 'a', 'max_volume_pct': 40, 'scene_id': 'evening'}, {'id': 'b', 'max_volume_pct': 20},
                 {'id': 'off', 'max_volume_pct': 1, 'enabled': False}, {'id': 'c', 'action': 'stop_playback'})
        for rule in rules:
            self.run_op('schedule.upsert', **{**NIGHT, 'max_volume_pct': None, **rule, 'days': 'all'})
        result = self.evaluate('2026-01-07T23:00:00+00:00')
        self.assertEqual((result['volume_ceiling_pct'], result['volume_sources']), (20, ['b']))
        self.assertEqual((result['playback_action'], result['playback_sources']), ('stop', ['c']))
        self.assertEqual((result['scene_id'], result['scene_sources']), ('evening', ['a']))

    def test_unusable_times(self):
        for name, args in (('schedule.evaluate', {'now': 'tomorrow'}), ('schedule.list', {'timezone': 'Nowhere/None'}),
                           ('schedule.evaluate', {'now': '2026-01-05T22:00:00'}), ('sleep_timer.status', {'now': 'x'})):
            self.failure('invalid_request', name, **args)

    def test_the_stores_of_a_running_application_are_shared(self):
        shared = playback_schedules.ScheduleStore(self.root / SCHEDULES)
        application = types.SimpleNamespace(control=types.SimpleNamespace(schedules=shared, timezone='UTC'))
        with mock.patch.object(shared, 'save', wraps=shared.save) as save:
            self.run_op('schedule.upsert', application=application, **NIGHT)
        save.assert_called_once()
        self.assertEqual(self.run_op('schedule.list', application=application)['timezone'], 'UTC')


class SleepTimer(Case):
    def test_set_status_clear(self):
        idle = {'active': False, 'sleep_timer': None, 'max_duration_minutes': 240}
        self.assertEqual(self.run_op('sleep_timer.status'), idle)
        result = self.run_op('sleep_timer.set', duration_minutes=30, reason='Bedtime')
        timer = {'duration_minutes': 30, 'started_at': START, 'expires_at': START + 1800, 'action': 'pause',
                 'reason': 'Bedtime'}
        self.assertEqual(result, {'replaced': False, 'sleep_timer': {**timer, 'active': True, 'expired': False,
                                                                     'remaining_seconds': 1800}})
        self.assertEqual(json.loads((self.root / SCHEDULES).read_text())['sleep_timer'], timer)
        self.assertIs(self.run_op('sleep_timer.set', duration_minutes=20, action='stop')['replaced'], True)
        self.now += 300
        status = self.run_op('sleep_timer.status')
        self.assertEqual((status['active'], status['sleep_timer']['remaining_seconds']), (True, 900))
        cleared = self.run_op('sleep_timer.clear')
        self.assertEqual((cleared['cleared'], cleared['was_active'], cleared['removed']['action']),
                         (True, True, 'stop'))
        self.assertEqual(self.run_op('sleep_timer.status'), idle)
        self.assertEqual(self.run_op('sleep_timer.clear'), {'cleared': False, 'was_active': False, 'removed': None})

    def test_an_expired_timer_stays_until_it_is_cleared(self):
        self.run_op('sleep_timer.set', duration_minutes=1)
        self.now += 60
        self.assertIs(self.run_op('sleep_timer.status')['active'], False)
        result = self.run_op('schedule.evaluate')
        self.assertEqual((result['playback_action'], result['playback_sources'], result['applied']),
                         ('pause', ['sleep_timer'], False))
        cleared = self.run_op('sleep_timer.clear')
        self.assertEqual((cleared['cleared'], cleared['was_active']), (True, False))

    def test_the_play_cap_is_the_ceiling(self):
        self.assertEqual(playback_schedules.MAX_TIMER_MINUTES, 240)
        for minutes in (1, 240):
            self.assertIs(self.run_op('sleep_timer.set', duration_minutes=minutes)['sleep_timer']['active'], True)
        before = self.files()
        for minutes in (241, 10 ** 9, 0, -1, 30.5, True, '30', None, math.inf):
            self.invalid('sleep_timer.set', duration_minutes=minutes)
        self.invalid('sleep_timer.set')
        self.invalid('sleep_timer.set', duration_minutes=5, action='play')
        # The store refuses it too, whatever the schema says.
        with mock.patch('garage_audio.agent_harness._valid', return_value=True):
            for minutes in (241, 0, -1):
                self.failure('invalid_request', 'sleep_timer.set', duration_minutes=minutes)
        self.assertEqual(self.files(), before)

    def test_the_start_cannot_stretch_the_timer(self):
        def at(offset): return datetime.fromtimestamp(START + offset).astimezone().isoformat()
        for offset in (60, 86400, -600):  # in the future twice, and over already
            self.failure('invalid_request', 'sleep_timer.set', duration_minutes=10, now=at(offset))
        self.assertEqual(self.files(), {})
        result = self.run_op('sleep_timer.set', duration_minutes=10, now=at(-300))
        self.assertEqual(result['sleep_timer']['remaining_seconds'], 300)

    def test_a_moving_clock(self):
        """The timer starts when it is set, however often the clock is read for it."""
        ticks = iter(range(100))
        self.store.clock = lambda: START + next(ticks) / 1000 + 0.0000004
        self.assertIs(self.run_op('sleep_timer.set', duration_minutes=240)['sleep_timer']['active'], True)


class Bundles(Case):
    def setUp(self):
        super().setUp()
        self.fill(self.root)
        self.target = self.new_store('target')

    def fill(self, root, **changes):
        listening_scenes.SceneStore(root / SCENES).save(scene(**changes))
        if not (root / SNAPSHOTS).exists():
            dsp_snapshots.SnapshotStore(root / SNAPSHOTS).save('Before', dict(audio_config.DEFAULT), 7, 'note')

    def export(self, store=None):
        return self.run_op('bundle.export', store=store, name='My room')['bundle']

    def changed(self, change, sign=True):
        """The exported bundle after a change of its sections, with a digest that fits unless ``sign`` is false."""
        bundle = copy.deepcopy(self.export())
        change(bundle['sections'])
        if sign:
            bundle['digest'] = audio_config.digest(bundle['sections'])
        return bundle

    def refused(self, code, reason, bundle):
        """An invalid bundle is a result of inspect and a refusal of diff and import. Nothing is written."""
        report = self.run_op('bundle.inspect', bundle=bundle)
        self.assertIs(report['valid'], False)
        self.assertEqual(report['safety_summary']['status'], 'refused')
        self.assertIn(reason, report['safety_summary']['violations'])
        self.assertIn(reason, [error['code'] for error in report['errors']])
        before = self.files(self.target)
        for operation, args in (('bundle.diff', {}), ('bundle.import', {'mode': 'merge'}),
                                ('bundle.import', {'mode': 'replace'})):
            error = self.failure(code, operation, store=self.target, bundle=bundle, **args)
            self.assertIn(reason, ' '.join(error.requirements))
        self.assertEqual(self.files(self.target), before)
        self.assertFalse((self.target.root / pb.BACKUP_DIRECTORY).exists())
        return report

    def test_export_and_inspect(self):
        before = self.files()
        result = self.run_op('bundle.export', name='My room')
        self.assertEqual(set(result), {'bundle', 'counts', 'removed', 'omitted', 'warnings'})
        self.assertEqual((result['counts']['listening_scenes'], result['counts']['dsp_snapshots']), (1, 1))
        self.assertEqual(self.files(), before)
        bundle = result['bundle']
        self.assertEqual(bundle['digest'], audio_config.digest(bundle['sections']))
        self.assertEqual(self.run_op('bundle.export', bundle_name='My room')['bundle'], bundle)
        report = self.run_op('bundle.inspect', bundle=bundle)
        self.assertEqual(set(report), {'valid', 'bundle_name', 'digest', 'counts', 'safety_summary', 'errors',
                                       'warnings'})
        self.assertEqual((report['valid'], report['bundle_name'], report['digest'], report['errors']),
                         (True, 'My room', bundle['digest'], []))
        self.assertEqual(report['counts'], result['counts'])
        self.assertEqual((report['safety_summary']['status'], report['safety_summary']['eq_gain_max_db']),
                         ('passed', 0))

    def test_refused_arguments(self):
        self.failure('invalid_request', 'bundle.export', name='a', bundle_name='b')
        self.failure('invalid_request', 'bundle.export', name=HOST_TEXT['IPv4 address'])
        self.invalid('bundle.export', name='')
        for bundle in ('bundle.json', None, []):  # a path is never opened
            for name in ('inspect', 'diff', 'import'):
                self.invalid('bundle.' + name, bundle=bundle)
        self.invalid('bundle.import', bundle=self.export(), mode='overwrite')

    def test_round_trip(self):
        for mode in pb.MODES:
            with self.subTest(mode=mode):
                target, bundle = self.new_store('target-' + mode), self.export()
                self.fill(target.root, name='Local', identifier='local')
                before = self.files(target)
                self.assertIs(self.run_op('bundle.inspect', store=target, bundle=bundle)['valid'], True)
                diff = self.run_op('bundle.diff', store=target, bundle=bundle)
                self.assertIs(diff['applied'], False)
                self.assertEqual(diff['sections']['listening_scenes'], {
                    'added': ['evening'], 'updated': [], 'unchanged': [], 'removed_if_replace': ['local']})
                self.assertEqual(self.files(target), before)

                result = self.run_op('bundle.import', store=target, bundle=bundle, mode=mode)
                removed = ['local'] if mode == 'replace' else []
                self.assertEqual((result['changed'], result['mode'], result['playback_touched']), (True, mode, False))
                self.assertEqual(result['changes']['listening_scenes'], {
                    'added': ['evening'], 'updated': [], 'unchanged': [], 'removed': removed})
                self.assertEqual({item['id'] for item in json.loads(self.files(target)[SCENES])['scenes']},
                                 {'evening', 'local'} - set(removed))
                if mode == 'replace':
                    self.assertEqual(self.export(target)['digest'], bundle['digest'])
                # The backup holds the previous files, byte for byte.
                self.assertEqual(os.listdir(target.root / pb.BACKUP_DIRECTORY), [result['backup_id'] + '.json'])
                self.assertIs(pb.rollback_import(target.root, result['backup_id'])['ok'], True)
                self.assertEqual(self.files(target), before)

    def test_merge_is_the_default_and_repeating_changes_nothing(self):
        bundle = self.export()
        self.assertEqual(self.run_op('bundle.import', store=self.target, bundle=bundle)['mode'], 'merge')
        before = self.files(self.target)
        again = self.run_op('bundle.import', store=self.target, bundle=bundle)
        self.assertEqual((again['changed'], again['backup_id'], again['files']), (False, None, []))
        self.assertEqual(self.files(self.target), before)
        self.assertEqual(len(os.listdir(self.target.root / pb.BACKUP_DIRECTORY)), 1)

    def test_a_changed_bundle_does_not_match_its_digest(self):
        def rename(sections): sections['listening_scenes'][0]['name'] = 'Other'
        report = self.refused('invalid_request', 'digest_mismatch', self.changed(rename, sign=False))
        self.assertEqual(report['safety_summary']['violations'], ['digest_mismatch'])
        for digest in ('0' * 64, '', None, 5):
            report = self.refused('invalid_request', 'digest_mismatch', {**self.export(), 'digest': digest})
            self.assertEqual(report['digest'], digest if digest == '0' * 64 else None)

    def test_a_new_digest_does_not_make_a_bundle_safe(self):
        def boost(sections): sections['listening_scenes'][0]['filters']['mains'][0]['gain'] = 3
        def volume(sections): sections['listening_scenes'][0]['max_volume_pct'] = 101
        def duration(sections): sections['listening_scenes'][0]['duration_minutes'] = 241
        for change, reason in ((boost, 'eq_boost'), (volume, 'volume_ceiling_out_of_range'),
                               (duration, 'duration_out_of_range')):
            with self.subTest(reason):
                self.refused('safety_violation', reason, self.changed(change))
        self.refused('invalid_request', 'unknown_format', {})
        self.refused('invalid_request', 'unsupported_schema_version', {**self.export(), 'schema_version': 99})
        self.refused('invalid_request', 'invalid_structure', {**self.export(), 'extra': 1})

    def test_host_values_are_refused_and_not_repeated(self):
        for label, text in HOST_TEXT.items():
            with self.subTest(label):
                def note(sections): sections['dsp_snapshots'][0]['note'] = 'see ' + text
                report = self.refused('safety_violation', 'host_specific', self.changed(note))
                self.assertNotIn(text, json.dumps(report))
                self.assertIn(label, json.dumps(report))
                named = {**self.export(), 'bundle_name': text}
                report = self.refused('invalid_request', 'invalid_structure', named)
                self.assertIsNone(report['bundle_name'])
                self.assertNotIn(text, json.dumps(report))
        def field(sections): sections['dsp_snapshots'][0]['hostname'] = 'x'
        self.refused('safety_violation', 'host_specific', self.changed(field))

    def test_export_masks_host_values(self):
        store = self.new_store('private')
        text = HOST_TEXT['IPv4 address']
        dsp_snapshots.SnapshotStore(store.root / SNAPSHOTS).save('Before', dict(audio_config.DEFAULT), 7, 'at ' + text)
        result = self.run_op('bundle.export', store=store)
        self.assertNotIn(text, json.dumps(result))
        self.assertEqual(result['removed'], ['dsp_snapshots[0].note'])
        self.assertIs(self.run_op('bundle.inspect', bundle=result['bundle'])['valid'], True)

    def test_a_failed_import_puts_everything_back(self):
        self.fill(self.target.root, name='Local')
        before, replace, failed = self.files(self.target), os.replace, []

        def fail_once(source, target, **options):
            if target == SNAPSHOTS and not failed:
                failed.append((self.target.root / SCENES).read_bytes())
                raise OSError('disk full')
            return replace(source, target, **options)
        with mock.patch.object(pb.os, 'replace', fail_once):
            error = self.failure('storage_invalid', 'bundle.import', store=self.target, bundle=self.export(),
                                 mode='replace')
        self.assertNotEqual(failed, [before[SCENES]])  # the scenes had been replaced already
        self.assertEqual(self.files(self.target), before)
        backup = os.listdir(self.target.root / pb.BACKUP_DIRECTORY)[0].removesuffix('.json')
        self.assertIn(backup, ' '.join(error.requirements))

    def test_no_import_without_a_backup(self):
        self.fill(self.target.root, name='Local')
        before = self.files(self.target)
        with mock.patch.object(pb.os, 'replace', side_effect=OSError('disk full')):
            self.failure('storage_invalid', 'bundle.import', store=self.target, bundle=self.export())
        self.assertEqual(self.files(self.target), before)
        self.assertEqual(os.listdir(self.target.root / pb.BACKUP_DIRECTORY), [])

    def test_a_damaged_state_file_is_left_alone(self):
        path = self.target.root / SCENES
        path.write_text('{}')
        path.chmod(0o600)
        for name in ('diff', 'import'):
            self.failure('storage_invalid', 'bundle.' + name, store=self.target, bundle=self.export())
        self.assertEqual(self.files(self.target), {SCENES: b'{}'})


if __name__ == '__main__':
    unittest.main()
