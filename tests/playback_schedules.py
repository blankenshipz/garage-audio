"""Quiet hours and the stored sleep timer: the engine, its private file, and the six tools through ControlBridge.call.

Every time is fixed. Scenes run against the real worker configuration store, playback and volume against a
loopback fake of Music Assistant. Standard library only: no device, sound or network. Run it with
PYTHONPATH=. python3 -B tests/playback_schedules.py. Synthetic, not acoustic proof.
"""
import copy
import json
import os
import stat
import unittest
from datetime import datetime
from unittest.mock import patch

import capability_registry as shared  # by module, so that its own tests do not run here again
from capability_registry import CUT, SUB, WorkerCase
from garage_audio import control_schema, playback_schedules as schedules, private_records
from garage_audio.capability_registry import CONTROL, READ, REGISTRY, TUNE, CapabilityError
from garage_audio.control_bridge import ControlBridge
from garage_audio.ops_mcp.schema import check_schema, validate

TOOLS = {'schedule_list': READ, 'schedule_save': CONTROL, 'schedule_delete': CONTROL, 'schedule_evaluate': TUNE,
         'sleep_timer_set': CONTROL, 'sleep_timer_cancel': CONTROL}
NIGHT = {'id': 'night', 'name': 'Night', 'days': 'all', 'start_hhmm': '22:00', 'end_hhmm': '07:00',
         'max_volume_pct': 30}
STOP = {'id': 'silence', 'name': 'Silence', 'days': 'all', 'start_hhmm': '23:00', 'end_hhmm': '06:00',
        'action': 'stop_playback'}
# 2026-01-05 is a Monday.
MONDAY_NIGHT, MONDAY_NOON = '2026-01-05T22:30:00+00:00', '2026-01-05T12:00:00+00:00'
LATE = '2026-01-05T23:30:00+00:00'
START = datetime.fromisoformat(MONDAY_NIGHT).timestamp()


class Engine(unittest.TestCase):
    def refused(self, code, function, *args, **kwargs):
        with self.assertRaises(CapabilityError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def active(self, day, time, zone='UTC', **change):
        """Whether the rule applies on this day of January 2026 (5 is a Monday)."""
        rule = schedules.create_rule(**{**NIGHT, **change})
        return schedules.is_active(rule, schedules.local_time(f'2026-01-{day:02}T{time}+00:00', zone))

    def test_overnight_window(self):
        for time, expected in (('21:59:59', False), ('22:00:00', True), ('23:59:59', True), ('00:00:00', True),
                               ('06:59:59', True), ('07:00:00', False), ('12:00:00', False)):
            self.assertIs(self.active(6, time), expected, time)

    def test_the_morning_belongs_to_the_day_before(self):
        for day, time, expected in ((9, '06:00:00', False), (9, '22:00:00', True), (10, '06:59:00', True),
                                    (10, '22:00:00', False), (11, '06:00:00', False)):
            self.assertIs(self.active(day, time, days=['fri']), expected, (day, time))
        self.assertTrue(self.active(12, '01:00:00', days=['sun']))  # Monday morning, over the end of the week
        self.assertFalse(self.active(11, '01:00:00', days=['sun']))

    def test_daytime_window_and_days(self):
        day = {'start_hhmm': '13:00', 'end_hhmm': '15:00', 'days': ['sat', 'sun']}
        for date, time, expected in ((10, '13:00:00', True), (11, '14:59:59', True), (11, '15:00:00', False),
                                     (12, '14:00:00', False), (10, '12:59:59', False)):
            self.assertIs(self.active(date, time, **day), expected, (date, time))
        self.assertTrue(self.active(6, '23:59:59', start_hhmm='20:00', end_hhmm='00:00'))
        self.assertFalse(self.active(6, '00:00:00', start_hhmm='20:00', end_hhmm='00:00'))
        self.assertFalse(self.active(6, '23:00:00', enabled=False))

    def test_the_time_zone_decides(self):
        self.assertFalse(self.active(5, '21:30:00'))
        self.assertTrue(self.active(5, '21:30:00', 'Europe/Berlin'))
        self.assertEqual(schedules.local_time(0, 'UTC').isoformat(), '1970-01-01T00:00:00+00:00')
        self.assertIsNotNone(schedules.local_time(0).utcoffset())  # the zone of the host
        for text in ('2026-01-05T22:30:00', '2026-01-05', 'soon', '', '0001-01-01T00:00:00+14:00', float('nan'), 1e30):
            self.refused('invalid_time', schedules.local_time, text, 'UTC')
        for zone in ('Mars/Base', '../etc/passwd', '/etc/localtime', 'Europe', ''):
            self.refused('timezone_unknown', schedules.local_time, 0, zone)

    def test_daylight_saving_follows_the_wall_clock(self):
        rule = schedules.create_rule(**NIGHT)
        for text, expected in (('2026-03-29T04:59:00+00:00', True), ('2026-03-29T05:00:00+00:00', False),
                               ('2026-03-28T05:59:00+00:00', True), ('2026-03-28T06:00:00+00:00', False)):
            self.assertIs(schedules.is_active(rule, schedules.local_time(text, 'Europe/Berlin')), expected, text)

    def test_rules_outside_the_model_are_refused(self):
        for change in ({'id': 'Night'}, {'id': 'a\n'}, {'name': ' '}, {'name': 'a\u202eb'}, {'name': 'x' * 61},
                       {'days': []}, {'days': ['mon', 'mon']}, {'days': ['Mon']}, {'days': 'mon'}, {'days': [['mon']]},
                       {'start_hhmm': '24:00'}, {'start_hhmm': '9:00'}, {'end_hhmm': '07:60'}, {'end_hhmm': '07:00\n'},
                       {'end_hhmm': '22:00'}, {'max_volume_pct': 0}, {'max_volume_pct': 101}, {'max_volume_pct': 30.0},
                       {'max_volume_pct': True}, {'scene_id': '../x'}, {'action': 'play'}, {'enabled': 1}):
            with self.subTest(change):
                self.refused('invalid_schedule', schedules.create_rule, **{**NIGHT, **change})
        self.assertEqual(schedules.create_rule(**{**NIGHT, 'days': ['sun', 'mon']})['days'], ['mon', 'sun'])

    def test_timers_outside_the_play_cap_are_refused(self):
        for minutes in (0, -1, 241, 30.0, True, '30', None):
            with self.subTest(minutes):
                self.refused('invalid_schedule', schedules.create_timer, 0, minutes)
        self.refused('invalid_schedule', schedules.create_timer, 0, 30, action='play')
        self.assertEqual(schedules.create_timer(100, 240)['expires_at'], 100 + 4 * 3600)

    def test_the_strictest_rule_counts(self):
        rules = [schedules.create_rule(**{**NIGHT, **c}) for c in (
            {'scene_id': 'late_night'}, {'id': 'b', 'max_volume_pct': 20, 'scene_id': 'reference'})]
        data, moment = {'rules': rules, 'sleep_timer': None}, schedules.local_time(LATE, 'UTC')
        found = schedules.evaluate(data, moment)
        self.assertEqual((found['volume_ceiling_pct'], found['volume_sources'], found['scene_id'],
                          found['scenes_not_used'], found['playback_action']),
                         (20, ['b'], 'late_night', ['reference'], None))
        data['sleep_timer'] = schedules.create_timer(moment.timestamp() - 3600, 60)
        self.assertEqual(schedules.evaluate(data, moment)['playback_action'], 'pause')
        rules.append(schedules.create_rule(**STOP))
        found = schedules.evaluate(data, moment)
        self.assertEqual((found['playback_action'], found['playback_sources']), ('stop', ['silence', 'sleep_timer']))
        self.assertEqual(schedules.evaluate(data, moment), found)

    def test_a_clock_that_was_set_back_does_not_extend_the_timer(self):
        timer = schedules.create_timer(10000, 1)
        self.assertEqual(schedules.public_timer(timer, 0)['remaining_seconds'], 60)


class Schemas(unittest.TestCase):
    def test_tools_are_declared_with_input_and_output_schemas(self):
        registry = control_schema.extend(REGISTRY)
        self.assertEqual({t.name: t.access_level for t in control_schema.SCHEDULE_TOOLS}, TOOLS)
        self.assertEqual(set(control_schema.SCHEDULE_OUTPUTS), set(TOOLS))
        for spec in control_schema.SCHEDULE_TOOLS:
            self.assertEqual(REGISTRY.get(spec.name), spec)  # every field, so the two copies cannot drift
        for name in TOOLS:
            self.assertEqual(registry.get(name).handler_key, 'bridge:' + name)
            check_schema(registry.get(name).input_schema)
        self.assertEqual(set(registry.get('schedule_save').input_schema['properties']), set(schedules.RULE_FIELDS))


class ScheduleCase(WorkerCase, shared.MusicAssistant):
    """The real worker configuration store, scripted transport, and a loopback Music Assistant."""

    def setUp(self):
        super().setUp()
        self.operations, self.state, self.broken = [], 'playing', set()
        self.path, self.now = self.root / 'playback-schedules.json', START
        self.tools = self.new_bridge()
        self.server.player.update(volume_level=70, state='playing')

    def new_bridge(self, **options):
        return ControlBridge(self.execute, clock=lambda: self.now, **{
            'environ': self.environ, 'audit_path': self.root / 'control-audit.jsonl', 'timezone': 'UTC', **options})

    def execute(self, operation, args):
        self.operations.append(operation)
        if operation in self.broken:
            return {'ok': False, 'result': None, 'error': {'code': 'audio_unavailable', 'message': 'm'}}
        if operation in ('audio.status', 'audio.stop', 'audio.pause'):
            self.state = {'audio.stop': 'off', 'audio.pause': 'paused'}.get(operation, self.state)
            return {'ok': True, 'result': {'state': self.state}, 'error': None}
        return super().execute(operation, args)

    def ok(self, bridge, tool, **args):
        result = super().ok(bridge, tool, **args)
        if tool in TOOLS:
            validate(control_schema.SCHEDULE_OUTPUTS[tool], json.loads(json.dumps(result, allow_nan=False)))
        return result

    def save(self, rule=NIGHT, **change):
        return self.ok(self.tools, 'schedule_save', **{**rule, **change})

    def evaluate(self, now=LATE, **args):
        return self.ok(self.tools, 'schedule_evaluate', now=now, **args)

    def outcome(self, now=LATE, apply=True):
        return {a['action']: a['status'] for a in self.evaluate(now, apply=apply)['actions']}

    def commands(self):
        """What Music Assistant was told to do; reads are left out."""
        return [name for name, _ in self.server.calls if '/cmd/' in name or name.startswith('player_queues/')]


class Rules(ScheduleCase):
    def test_create_update_delete(self):
        self.assertFalse(self.path.exists())
        self.assertEqual(self.ok(self.tools, 'schedule_list'),
                         {'rules': [], 'sleep_timer': None, 'timezone': 'UTC', 'schedules_error': None})
        saved = self.save()
        rule = {**NIGHT, 'enabled': True, 'days': list(schedules.DAYS), 'scene_id': None, 'action': 'cap_and_scene'}
        self.assertEqual((saved['created'], saved['rule'], saved['notes']), (True, rule, []))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.tools = self.new_bridge()  # it is in the file, not in memory
        self.assertEqual(self.ok(self.tools, 'schedule_list')['rules'], [rule])
        updated = self.ok(self.tools, 'schedule_save', id='night', name='N', days=['fri'], start_hhmm='01:00',
                          end_hhmm='02:00')
        self.assertEqual((updated['created'], updated['rule']['max_volume_pct']), (False, None))  # as a whole
        self.assertIn('no effect', updated['notes'][0])
        self.assertEqual(len(self.ok(self.tools, 'schedule_list')['rules']), 1)
        self.assertEqual(self.ok(self.tools, 'schedule_delete', id='night')['rule'], updated['rule'])
        self.assertTrue(self.refused(self.tools, 'schedule_delete', 'schedule_not_found', id='night')['requirements'])
        self.assertEqual((self.commands(), self.operations), ([], []))  # keeping rules touches no sound

    def test_unsafe_arguments_are_refused(self):
        for code, change in (('invalid_schedule', {'end_hhmm': '22:00'}), ('invalid_arguments', {'start_hhmm': '25:00'}),
                             ('invalid_arguments', {'days': ['mon', 'mon']}), ('invalid_arguments', {'days': ['xyz']}),
                             ('invalid_arguments', {'days': []}), ('out_of_range', {'max_volume_pct': 0}),
                             ('out_of_range', {'max_volume_pct': 101}), ('invalid_arguments', {'max_volume_pct': 20.5}),
                             ('invalid_arguments', {'action': 'play'}), ('invalid_arguments', {'limiter_db': 0}),
                             ('scene_not_found', {'scene_id': 'nowhere'})):
            with self.subTest(change):
                self.refused(self.tools, 'schedule_save', code, **{**NIGHT, **change})
        self.assertFalse(self.path.exists())

    def test_scenes_are_builtin_or_custom(self):
        self.save(scene_id='late_night')
        self.ok(self.tools, 'scene_save', id='mine', name='Mine')
        self.save(scene_id='mine')
        self.assertIn('not used', self.save(STOP, scene_id='mine')['notes'][0])

    def test_the_33rd_rule_is_refused(self):
        for number in range(32):
            self.save(id=f'r{number}')
        self.assertEqual(self.refused(self.tools, 'schedule_save', 'schedule_limit', **NIGHT)['details'], {'maximum': 32})
        self.assertFalse(self.save(id='r0', name='Changed')['created'])  # an update still works

    def test_a_failed_write_keeps_the_old_file(self):
        self.save()
        before = self.path.read_bytes()
        for step in ('fsync', 'replace'):
            with patch.object(private_records.os, step, side_effect=OSError):
                self.refused(self.tools, 'schedule_save', 'schedules_not_saved', **STOP)
                self.refused(self.tools, 'sleep_timer_set', 'schedules_not_saved', duration_minutes=5)
            self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_a_damaged_file_is_reported_and_left_alone(self):
        self.save()
        self.ok(self.tools, 'sleep_timer_set', duration_minutes=5)
        good = json.loads(self.path.read_text())
        louder, doubled, empty, longer = (copy.deepcopy(good) for _ in range(4))
        louder['rules'][0]['max_volume_pct'] = 101
        doubled['rules'] *= 2
        empty['rules'][0]['end_hhmm'] = '22:00'
        longer['sleep_timer']['expires_at'] += 1
        for text in ('', '{', '[]', '{}', '[' * 5000,
                     *map(json.dumps, (louder, doubled, empty, longer, {**good, 'schema': 2}))):
            with self.subTest(text[:40]):
                self.path.write_text(text)
                listed = self.ok(self.tools, 'schedule_list')
                self.assertEqual((listed['rules'], listed['schedules_error']['code']), ([], 'schedules_unreadable'))
                for tool, args in (('schedule_save', NIGHT), ('schedule_delete', {'id': 'night'}),
                                   ('schedule_evaluate', {'apply': True}), ('sleep_timer_set', {'duration_minutes': 5}),
                                   ('sleep_timer_cancel', {})):
                    self.refused(self.tools, tool, 'schedules_unreadable', **args)
                self.assertEqual(self.path.read_text(), text)
        self.assertEqual(self.commands(), [])

    def test_an_unsafe_file_is_not_followed(self):
        target = self.root / 'target'
        target.write_text('keep')
        os.symlink(target, self.path)
        self.refused(self.tools, 'schedule_save', 'schedules_unreadable', **NIGHT)
        self.assertEqual(target.read_text(), 'keep')

    def test_without_a_store(self):
        self.tools = self.new_bridge(audit_path=None)
        self.assertEqual(self.ok(self.tools, 'schedule_list')['schedules_error']['code'], 'schedules_unavailable')
        for tool, args in (('schedule_save', NIGHT), ('schedule_delete', {'id': 'x'}), ('schedule_evaluate', {}),
                           ('sleep_timer_set', {'duration_minutes': 5}), ('sleep_timer_cancel', {})):
            self.refused(self.tools, tool, 'schedules_unavailable', **args)


class Evaluate(ScheduleCase):
    def test_the_default_is_a_dry_run(self):
        self.save(scene_id='late_night')
        self.save(STOP, start_hhmm='23:45')
        self.ok(self.tools, 'sleep_timer_set', duration_minutes=60)
        files = {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file() and 'audit' not in p.name}
        for now in (LATE, '2026-01-05T23:50:00+00:00'):
            result = self.evaluate(now)
            self.assertEqual((result['applied'], result['sleep_timer_cleared'], result['playback_started']), (False,) * 3)
        self.assertEqual({a['action']: a['status'] for a in result['actions']},
                         {'playback_stop': 'planned', 'volume_cap': 'planned', 'scene_apply': 'skipped'})
        self.assertEqual(self.commands(), [])
        self.assertEqual(set(self.operations), {'audio.status', 'audio.config.get'})
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()
                          if p.is_file() and 'audit' not in p.name}, files)

    def test_outside_every_window_nothing_happens(self):
        self.save()
        self.save(STOP)
        result = self.evaluate(MONDAY_NOON, apply=True)
        self.assertEqual((result['active_rules'], result['actions'], result['volume_ceiling_pct'],
                          result['playback_action']), ([], [], None, None))
        self.assertEqual((self.commands(), self.operations), ([], []))

    def test_the_cap_only_lowers(self):
        self.save()
        self.assertEqual(self.outcome(), {'volume_cap': 'done'})
        self.assertEqual(self.server.player['volume_level'], 30)
        self.assertEqual(self.outcome(), {'volume_cap': 'unchanged'})
        self.server.player['volume_level'] = 10
        self.assertEqual(self.outcome(), {'volume_cap': 'unchanged'})
        self.outcome(MONDAY_NOON)  # nor when the window is over
        self.assertEqual(self.server.player['volume_level'], 10)
        self.assertEqual(self.sent('players/cmd/volume_set'), [{'player_id': shared.PLAYER, 'volume_level': 30}])

    def test_the_lowest_cap_counts(self):
        self.save()
        self.save(id='quieter', max_volume_pct=15)
        self.assertEqual(self.evaluate(apply=True)['volume_ceiling_pct'], 15)
        self.assertEqual(self.server.player['volume_level'], 15)

    def test_a_scene_is_applied_once_and_stays_in_its_limits(self):
        self.accept(SUB, 'hardware')
        before = copy.deepcopy(self.spec())
        self.save(scene_id='late_night')
        self.operations.clear()
        result = self.evaluate(apply=True)
        self.assertEqual([a['status'] for a in result['actions']], ['done', 'done'])
        self.assertIn('stops current playback', ' '.join(result['notes']))
        changed = {k for k in before | self.spec() if before.get(k) != self.spec().get(k)}
        self.assertLessEqual(changed, {'correction', 'sub_alignment', 'alignment'})
        self.assertEqual(self.outcome(), {'volume_cap': 'unchanged', 'scene_apply': 'unchanged'})
        self.assertEqual(self.operations.count('audio.config.apply_direct'), 1)
        self.ok(self.tools, 'scene_revert')
        self.assertEqual(self.spec(), before)

    def test_what_cannot_be_done_is_skipped_with_the_reason(self):
        self.ok(self.tools, 'scene_save', id='mine', name='Mine', filters={'mains': [CUT]})
        self.save(scene_id='mine')
        self.ok(self.tools, 'scene_delete', id='mine')
        self.server.failing.add('players/cmd/volume_set')
        cap, scene = self.evaluate(apply=True)['actions']
        self.assertEqual((cap['status'], cap['error']['code']), ('skipped', 'ma_command_failed'))
        self.assertEqual((scene['status'], scene['error']['code']), ('skipped', 'scene_not_found'))
        self.tools = self.new_bridge(environ={})
        cap = self.evaluate(apply=True)['actions'][0]
        self.assertEqual((cap['status'], cap['error']['code']), ('skipped', 'ma_not_configured'))
        self.assertTrue(cap['reason'])

    def test_a_stop_wins(self):
        self.save(scene_id='late_night')
        self.save(STOP)
        self.assertEqual(self.outcome(), {'playback_stop': 'done', 'volume_cap': 'done', 'scene_apply': 'skipped'})
        self.assertEqual(self.state, 'off')
        self.assertNotIn('audio.config.propose', self.operations)
        self.server.player['state'] = 'idle'
        self.assertEqual(self.outcome()['playback_stop'], 'unchanged')
        self.assertEqual(self.operations.count('audio.stop'), 1)

    def test_an_unknown_state_is_stopped(self):
        self.save(STOP)
        self.state = 'off'
        self.server.failing.add('players/all')
        self.assertEqual(self.outcome()['playback_stop'], 'done')

    def test_nothing_ever_starts_playback(self):
        self.accept(SUB, 'hardware')
        self.save(scene_id='late_night')
        self.save(STOP, days=['tue'])
        self.ok(self.tools, 'sleep_timer_set', duration_minutes=30)
        for self.state in ('off', 'paused', 'playing'):
            for player in ('idle', 'paused', 'playing'):
                self.server.player['state'] = player
                for now in (MONDAY_NOON, MONDAY_NIGHT, LATE, '2026-01-06T23:30:00+00:00'):
                    self.assertIs(self.evaluate(now, apply=True)['playback_started'], False)
        self.assertLessEqual(set(self.commands()), {'players/cmd/volume_set', 'players/cmd/pause', 'players/cmd/stop'})
        self.assertLessEqual({o for o in self.operations if not o.startswith('audio.config.')},
                             {'audio.status', 'audio.stop', 'audio.pause'})
        self.assertEqual(self.server.player['volume_level'], 30)

    def test_time_and_zone(self):
        self.save()
        self.assertEqual(len(self.ok(self.tools, 'schedule_evaluate')['active_rules']), 1)  # the clock: 22:30
        shifted = self.evaluate(MONDAY_NIGHT, timezone='America/New_York')
        self.assertEqual((shifted['active_rules'], shifted['timezone'], shifted['evaluated_at']),
                         ([], 'America/New_York', '2026-01-05T17:30:00-05:00'))
        self.refused(self.tools, 'schedule_evaluate', 'invalid_time', now='2026-01-05T22:30:00')
        self.refused(self.tools, 'schedule_evaluate', 'timezone_unknown', timezone='Mars/Base')
        self.tools = self.new_bridge(timezone=None)
        self.assertEqual(self.ok(self.tools, 'schedule_evaluate')['timezone'], 'host_local')

    def test_the_audit_log_has_each_change_but_no_text(self):
        self.save()
        self.outcome()
        text = (self.root / 'control-audit.jsonl').read_text()
        self.assertEqual([json.loads(x)['tool'] for x in text.splitlines()],
                         ['schedule_save', 'audio_volume_set', 'schedule_evaluate'])
        self.assertNotIn('Night', text)


class SleepTimer(ScheduleCase):
    def test_set_status_replace_cancel(self):
        first = self.ok(self.tools, 'sleep_timer_set', duration_minutes=30, reason='Bedtime')
        self.assertEqual((first['replaced'], first['sleep_timer']), (False, {
            'duration_minutes': 30, 'started_at': START, 'expires_at': START + 1800, 'action': 'pause',
            'reason': 'Bedtime', 'active': True, 'expired': False, 'remaining_seconds': 1800}))
        self.now += 600
        self.tools = self.new_bridge()  # it survives a restart
        self.assertEqual(self.ok(self.tools, 'schedule_list')['sleep_timer']['remaining_seconds'], 1200)
        self.assertIs(self.ok(self.tools, 'sleep_timer_set', duration_minutes=240, action='stop')['replaced'], True)
        cancelled = self.ok(self.tools, 'sleep_timer_cancel')
        self.assertEqual((cancelled['was_active'], cancelled['removed']['duration_minutes']), (True, 240))
        self.assertEqual(self.ok(self.tools, 'sleep_timer_cancel'), {'was_active': False, 'removed': None})
        self.assertIsNone(self.ok(self.tools, 'schedule_list')['sleep_timer'])
        self.assertEqual(self.commands(), [])

    def test_the_play_cap_is_the_limit(self):
        for code, minutes in (('out_of_range', 0), ('out_of_range', -5), ('out_of_range', 241),
                              ('invalid_arguments', 30.5), ('invalid_arguments', True), ('invalid_arguments', '30')):
            self.refused(self.tools, 'sleep_timer_set', code, duration_minutes=minutes)
        self.assertFalse(self.path.exists())

    def test_expiry_acts_once(self):
        for action, state in (('pause', 'paused'), ('stop', 'off')):
            with self.subTest(action):
                self.server.calls.clear()
                self.state, self.now = 'playing', START
                self.ok(self.tools, 'sleep_timer_set', duration_minutes=30, action=action)
                self.now = START + 1799
                self.assertEqual(self.ok(self.tools, 'schedule_evaluate', apply=True)['actions'], [])
                self.now = START + 1800
                expired = self.ok(self.tools, 'schedule_list')['sleep_timer']
                self.assertEqual((expired['active'], expired['expired'], expired['remaining_seconds']), (False, True, 0))
                result = self.ok(self.tools, 'schedule_evaluate', apply=True)
                self.assertEqual((result['playback_action'], result['sleep_timer_cleared'],
                                  result['actions'][0]['status']), (action, True, 'done'))
                self.assertEqual(self.commands(), ['players/cmd/' + action])
                self.assertEqual(self.ok(self.tools, 'schedule_evaluate', apply=True)['actions'], [])
                self.assertIsNone(self.ok(self.tools, 'schedule_list')['sleep_timer'])

    def test_a_failed_stop_keeps_the_timer(self):
        self.ok(self.tools, 'sleep_timer_set', duration_minutes=1, action='stop')
        self.now += 60
        self.broken.add('audio.stop')
        result = self.ok(self.tools, 'schedule_evaluate', apply=True)
        self.assertEqual((result['actions'][0]['status'], result['sleep_timer_cleared']), ('skipped', False))
        self.broken.clear()
        self.assertIs(self.ok(self.tools, 'schedule_evaluate', apply=True)['sleep_timer_cleared'], True)

    def test_an_expired_timer_that_is_cancelled_was_not_active(self):
        self.ok(self.tools, 'sleep_timer_set', duration_minutes=1)
        self.now += 60
        cancelled = self.ok(self.tools, 'sleep_timer_cancel')
        self.assertEqual((cancelled['was_active'], cancelled['removed']['expired']), (False, True))

    def test_a_new_timer_is_not_removed_with_the_old_one(self):
        old, new = schedules.create_timer(0, 1), schedules.create_timer(5, 1)
        self.tools.schedules.set_timer(new)
        self.tools.schedules.finish_timer(old)
        self.assertEqual(self.tools.schedules.read()['sleep_timer'], new)


# Only the harness of MusicAssistant is wanted here, not its own tests.
for _name in [n for n in dir(shared.MusicAssistant) if n.startswith('test_')]:
    setattr(ScheduleCase, _name, None)


if __name__ == '__main__':
    unittest.main()
