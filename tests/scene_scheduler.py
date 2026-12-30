"""The scene scheduler: windows, tiers, the strictest limits, simulation, policy files, CamillaDSP and command line.

Synthetic only: nothing here opens a device or a network socket. Windows are checked against a walk through real dates
and simulations against an evaluation of every minute. Run it with PYTHONPATH=. python3 -B tests/scene_scheduler.py.
"""
import ast
import contextlib
import dataclasses
import datetime
import io
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import listening_scenes, source_routing
from garage_audio import scene_scheduler as ss

MODULE = ROOT / 'garage_audio/scene_scheduler.py'
NAN, INF = math.nan, math.inf
VERDICTS = {'suburban-quiet-hours': 'PASS', 'weekend-shop-door-guard': 'PASS', 'late-night-wrenching': 'PASS',
            'multi-zone-auto-idle': 'PASS', 'daytime-reference-calibration': 'PASS', 'tight-suburban-warn': 'WARN',
            'fail-quiet-hours-bypass': 'FAIL', 'fail-play-cap-exceeded': 'FAIL'}
# 2026-07-06 is a Monday.
DATES = {day: f'2026-07-{6 + index:02d}' for index, day in enumerate(ss.DAYS)}
NOON = DATES['wed'] + 'T12:00:00'
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '-3', 'list': [-3],
               'huge': 10 ** 400}
LIMITS_BAD = {'zero': 0.0, 'above': -0.09, 'positive': 3.0, 'below': -12.01, 'far_below': -40.0}
LIMITS_GOOD = {'highest': -0.1, 'lowest': -12.0, 'middle': -6.0}


def at(day, hhmm):
    return f'{DATES[day]}T{hhmm}:00'


def window(name='night', start='21:00', end='07:00', days='daily', **more):
    return ss.QuietHoursWindow(name, start, end, days, **more)


def rule(id='rule', tier='scheduled_scene', scene='reference', **more):
    return ss.SceneRule(id, more.pop('name', id), tier, scene, **more)


def policy(*rules, quiet=(), **more):
    return ss.SchedulePolicy(name='test', rules=rules, quiet_hours=quiet, **more)


def signals(**more):
    return ss.ContextSignals(**more)


def decide(plan, when=NOON, **more):
    return ss.evaluate_policy(plan, when, signals(**more))


def limits(plan, when=NOON, **more):
    return decide(plan, when, **more).safety_envelope


def in_window(moment, start, end, days):
    """Whether a moment is inside, by going back minute by minute to a start on one of the days."""
    for back in range(24 * 60):
        earlier = moment - datetime.timedelta(minutes=back)
        if back and f'{earlier + datetime.timedelta(minutes=1):%H:%M}' == end:
            return False
        if f'{earlier:%H:%M}' == start:
            return ss.DAYS[earlier.weekday()] in days
    return False


def read_yaml(text):
    """The YAML subset of the module: nested mappings, lists of mappings and flow lists of scalars."""
    lines = [line for line in text.splitlines() if not line.startswith('#')]

    def scalar(word):
        if word.startswith('['):
            return [scalar(part.strip()) for part in word[1:-1].split(',')]
        try:
            return json.loads(word)
        except ValueError:
            return word

    def block(indent):
        found = {}
        while lines and len(lines[0]) - len(lines[0].lstrip()) == indent:
            if lines[0].lstrip().startswith('- '):
                items = []
                while lines and lines[0].startswith(' ' * indent + '- '):
                    lines[0] = lines[0].replace('- ', '  ', 1)
                    items.append(block(indent + 2))
                return items
            key, _, rest = lines.pop(0).strip().partition(':')
            found[key] = scalar(rest.strip()) if rest else block(indent + 2)
        return found

    result = block(0)
    assert not lines, lines
    return result


class Case(unittest.TestCase):
    def refuses(self, call, *args, contains='', **more):
        with self.assertRaises(ss.SceneSchedulerError) as caught:
            call(*args, **more)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertNotIn('\n', str(caught.exception))
        self.assertIn(contains, str(caught.exception))
        return caught.exception

    def codes(self, plan):
        return ss.validate_policy(plan).codes()


# ---- windows -------------------------------------------------------------------------------------
class WindowTests(Case):
    """The boundaries are generated below."""

    def test_friday_covers_only_the_night_that_starts_on_friday(self):
        plan = policy(quiet=[window(days=('fri',))])
        for day, hhmm, wanted in (('fri', '22:00', True), ('sat', '03:00', True), ('fri', '03:00', False),
                                  ('sat', '22:00', False), ('thu', '22:00', False), ('sun', '03:00', False)):
            with self.subTest(day=day, hhmm=hhmm):
                self.assertEqual('QUIET_HOURS_ACTIVE' in decide(plan, at(day, hhmm)).actions, wanted)

    def test_sunday_night_goes_on_on_monday(self):
        plan = policy(quiet=[window(days=('sun',))])
        self.assertEqual(decide(plan, at('mon', '06:59')).winning_tier, 'quiet_hours')
        self.assertEqual(decide(plan, at('mon', '07:00')).winning_tier, 'default_fallback')

    def test_seconds_belong_to_their_minute(self):
        plan = policy(quiet=[window()])
        self.assertEqual(decide(plan, DATES['tue'] + 'T06:59:59.999').winning_tier, 'quiet_hours')
        self.assertEqual(decide(plan, DATES['tue'] + 'T20:59:59').winning_tier, 'default_fallback')

    def test_end_at_midnight(self):
        plan = policy(quiet=[window(start='21:00', end='00:00', days=('fri',))])
        self.assertEqual(decide(plan, at('fri', '23:59')).winning_tier, 'quiet_hours')
        self.assertEqual(decide(plan, at('sat', '00:00')).winning_tier, 'default_fallback')

    def test_start_at_midnight(self):
        plan = policy(quiet=[window(start='00:00', end='06:00', days=('sat',))])
        self.assertEqual(decide(plan, at('sat', '00:00')).winning_tier, 'quiet_hours')
        self.assertEqual(decide(plan, at('fri', '23:59')).winning_tier, 'default_fallback')

    def test_a_rule_crosses_midnight_like_quiet_hours(self):
        plan = policy(rule(start_hhmm='21:00', end_hhmm='07:00', days=('fri',)))
        for day, hhmm, wanted in (('fri', '22:00', 'rule'), ('sat', '03:00', 'rule'),
                                  ('fri', '03:00', ss.POLICY_DEFAULT), ('sat', '22:00', ss.POLICY_DEFAULT)):
            self.assertEqual(decide(plan, at(day, hhmm)).winning_rule_id, wanted)

    def test_days_without_times_are_whole_days(self):
        plan = policy(rule(days='weekend'))
        for day, hhmm, wanted in (('fri', '23:59', False), ('sat', '00:00', True), ('sun', '23:59', True),
                                  ('mon', '00:00', False)):
            self.assertEqual(decide(plan, at(day, hhmm)).winning_rule_id == 'rule', wanted)

    def test_coverage_against_real_dates(self):
        monday = datetime.datetime(2026, 7, 6)
        for start, end, days in (('21:00', '07:00', ('fri',)), ('23:59', '00:01', ('sun',)),
                                 ('08:00', '17:30', ('mon', 'thu')), ('07:00', '06:59', ('sun', 'mon'))):
            mask = ss._coverage(start, end, days)
            for minute in (*range(0, ss.WEEK_MINUTES, 37), 0, 1, 419, 420, ss.WEEK_MINUTES - 1):
                moment = monday + datetime.timedelta(minutes=minute)
                self.assertEqual(bool(mask >> minute & 1), in_window(moment, start, end, days), (start, end, moment))

    def test_equal_start_and_end(self):
        self.refuses(window, start='07:00', end='07:00', contains='differ')
        self.refuses(rule, start_hhmm='07:00', end_hhmm='07:00', contains='differ')

    def test_half_a_window(self):
        self.refuses(rule, start_hhmm='07:00', contains='end_hhmm')
        self.refuses(rule, end_hhmm='07:00', contains='start_hhmm')


def _add_window_tests():
    minutes = {'20:59': False, '21:00': True, '23:59': True, '00:00': True, '06:59': True, '07:00': False}
    for hhmm, inside in minutes.items():
        def boundary(self, hhmm=hhmm, inside=inside):
            trace = decide(policy(quiet=[window()]), at('wed', hhmm))
            self.assertEqual((trace.winning_tier == 'quiet_hours', 'QUIET_HOURS_ACTIVE' in trace.actions),
                             (inside, inside))
        setattr(WindowTests, f"test_boundary_{hhmm.replace(':', '')}", boundary)
    masks = {'weekday': ss.DAYS[:5], 'weekend': ss.DAYS[5:], 'daily': ss.DAYS, 'all': ss.DAYS,
             **{day: (day,) for day in ss.DAYS}}
    for mask, days in masks.items():
        def by_day(self, mask=mask, days=days):
            self.assertEqual(ss.parse_days(mask), days)
            plan = policy(rule(start_hhmm='10:00', end_hhmm='11:00', days=mask))
            self.assertEqual(tuple(day for day in ss.DAYS if decide(plan, at(day, '10:30')).winning_rule_id == 'rule'),
                             days)

        def night(self, mask=mask, days=days):
            plan = policy(quiet=[window(days=mask)])
            found = tuple(day for index, day in enumerate(ss.DAYS)
                          if decide(plan, at(ss.DAYS[(index + 1) % 7], '03:00')).winning_tier == 'quiet_hours')
            self.assertEqual(found, days)
        setattr(WindowTests, f'test_days_{mask}', by_day)
        setattr(WindowTests, f'test_night_after_{mask}', night)
    for index, value in enumerate(('24:00', '7:00', '07:60', '0700', '', None, 700, ' 07:00', '07:00\n', '٠٧:٠٠')):
        def bad(self, value=value):
            self.refuses(window, start=value, contains='HH:MM')
        setattr(WindowTests, f'test_bad_time_{index}', bad)
    for index, value in enumerate(([], (), 'monday', 'MON', ['mon', 'x'], [1], None, {'mon': 1}, [['mon']])):
        def bad_days(self, value=value):
            self.refuses(ss.parse_days, value, contains='days')
        setattr(WindowTests, f'test_bad_days_{index}', bad_days)


# ---- time ----------------------------------------------------------------------------------------
class TimeTests(Case):
    PLAN = policy(quiet=[window()])

    def tier(self, when, zone='local'):
        return decide(dataclasses.replace(self.PLAN, timezone=zone), when).winning_tier

    def test_local_keeps_the_clock_time_of_an_offset(self):
        for offset in ('', 'Z', '-04:00', '+09:00'):
            self.assertEqual(self.tier(DATES['sat'] + 'T22:30:00' + offset), 'quiet_hours')

    def test_an_offset_is_converted_into_the_zone(self):
        self.assertEqual(self.tier('2026-07-11T22:30:00-04:00', '-04:00'), 'quiet_hours')
        self.assertEqual(self.tier('2026-07-12T02:30:00Z', 'UTC-04:00'), 'quiet_hours')
        self.assertEqual(self.tier('2026-07-11T22:30:00-04:00', '-08:00'), 'default_fallback')

    def test_the_day_moves_with_the_zone(self):
        trace = decide(policy(timezone='UTC'), '2026-07-11T22:30:00-04:00')
        self.assertEqual((trace.day, trace.hhmm, trace.at), ('sun', '02:30', '2026-07-12T02:30:00+00:00'))

    def test_a_naive_time_is_in_the_zone(self):
        self.assertEqual(decide(policy(timezone='+02:00'), NOON).at, NOON + '+02:00')

    def test_a_zone_name_with_daylight_saving_time(self):
        try:
            plan = policy(timezone='America/New_York')
        except ss.SceneSchedulerError:
            self.skipTest('no time zone data here')
        self.assertEqual(decide(plan, '2026-07-11T12:00:00Z').hhmm, '08:00')
        self.assertEqual(decide(plan, '2026-01-11T12:00:00Z').hhmm, '07:00')

    def test_both_nights_of_a_clock_change(self):
        try:
            plan = policy(quiet=(window(days='sat'),), timezone='America/New_York')
        except ss.SceneSchedulerError:
            self.skipTest('no time zone data here')
        # 2026-03-08 has no 02:30, 2026-11-01 has 01:30 twice. The window ends at 07:00 on the clock both times.
        for when, hhmm, tier in (('2026-03-08T06:59:00Z', '01:59', 'quiet_hours'),
                                 ('2026-03-08T07:00:00Z', '03:00', 'quiet_hours'),
                                 ('2026-03-08T10:59:00Z', '06:59', 'quiet_hours'),
                                 ('2026-03-08T11:00:00Z', '07:00', 'default_fallback'),
                                 ('2026-11-01T05:30:00Z', '01:30', 'quiet_hours'),
                                 ('2026-11-01T06:30:00Z', '01:30', 'quiet_hours'),
                                 ('2026-11-01T11:59:00Z', '06:59', 'quiet_hours'),
                                 ('2026-11-01T12:00:00Z', '07:00', 'default_fallback')):
            with self.subTest(when=when):
                found = decide(plan, when)
                self.assertEqual((found.day, found.hhmm, found.winning_tier), ('sun', hhmm, tier))

    def test_an_offset_after_a_date_is_no_time(self):
        for when in ('2026-07-11+04:00', '2026-07-11-04:00', '20260711T22:30', '2026-07-11x22:30'):
            with self.subTest(when=when):
                self.refuses(ss.evaluate_policy, self.PLAN, when, contains='at:')
        self.assertEqual(decide(self.PLAN, '2026-07-11 22:30').hhmm, '22:30')

    def test_bad_zones(self):
        for label in ('', 'Mars/Base', '../etc', '+25:00', 'EST5EDT4X', None, 4, 'America', '/etc/localtime'):
            with self.subTest(label=label):
                self.refuses(policy, timezone=label, contains='timezone')

    def test_a_datetime_is_the_same_as_its_text(self):
        moment = datetime.datetime(2026, 7, 11, 22, 30)
        self.assertEqual(decide(self.PLAN, moment), decide(self.PLAN, moment.isoformat()))

    def test_now_by_default(self):
        before = datetime.datetime.now(datetime.timezone.utc)
        found = datetime.datetime.fromisoformat(ss.evaluate_policy(policy(timezone='UTC')).at)
        self.assertLessEqual(before, found)
        self.assertLessEqual(found, datetime.datetime.now(datetime.timezone.utc))

    def test_bad_times(self):
        for when in ('', 'now', '2026-07-11', '2026-13-01T00:00:00', '2026-07-11T25:00:00', 5, NAN, [], True,
                     '0001-01-01T00:00:00+14:00', '9999-12-31T23:59:59-12:00', datetime.date(2026, 7, 11), 'x\ny:'):
            with self.subTest(when=when):
                self.refuses(ss.evaluate_policy, self.PLAN, when, contains='at:')


# ---- which scene wins ----------------------------------------------------------------------------
class TierTests(Case):
    def test_order_of_the_tiers(self):
        self.assertEqual(ss.TIERS, ('emergency_override', 'quiet_hours', 'door_open_spill', 'scheduled_scene',
                                    'default_fallback'))
        self.assertEqual([ss.TIER_RANK[tier] for tier in ss.TIERS], [0, 1, 2, 3, 4])

    def test_each_tier_beats_the_next(self):
        rules = [rule(f'z{9 - index}-rule', tier, priority=1000 - index) for index, tier in enumerate(ss.TIERS)]
        for index, tier in enumerate(ss.TIERS):
            trace = decide(policy(*rules[index:]), garage_door_open=True, emergency_override=index == 0)
            with self.subTest(tier=tier):
                self.assertEqual((trace.winning_tier, trace.winning_rule_id), (tier, rules[index].id))

    def test_a_tier_beats_any_priority(self):
        plan = policy(rule('a', priority=1), rule('z', 'door_open_spill', 'speech_podcast', priority=1000))
        self.assertEqual(decide(plan, garage_door_open=True).winning_rule_id, 'z')

    def test_the_lowest_priority_number_wins(self):
        plan = policy(rule('a', priority=20), rule('b', scene='late_night', priority=10))
        self.assertEqual(decide(plan).winning_scene_id, 'late_night')

    def test_the_id_decides_a_tie(self):
        rules = [rule(name) for name in ('b', 'c', 'a', 'a1')]
        for order in (rules, rules[::-1], rules[2:] + rules[:2]):
            self.assertEqual(decide(policy(*order)).winning_rule_id, 'a')

    def test_priority_is_compared_as_a_number(self):
        self.assertEqual(decide(policy(rule('a', priority=100), rule('b', priority=9))).winning_rule_id, 'b')

    def test_a_window_wins_over_a_rule_of_its_tier(self):
        plan = policy(rule('a', 'quiet_hours', 'speech_podcast', priority=1), quiet=[window()])
        self.assertEqual(decide(plan, at('mon', '23:00')).winning_rule_id, 'quiet_hours:night')

    def test_two_windows_by_name(self):
        plan = policy(quiet=[window('b', scene_id='speech_podcast'), window('a')])
        self.assertEqual(decide(plan, at('mon', '23:00')).winning_rule_id, 'quiet_hours:a')

    def test_nothing_matches(self):
        trace = decide(policy(default_scene_id='background_ambient'))
        self.assertEqual((trace.winning_scene_id, trace.winning_rule_id, trace.winning_tier, trace.actions),
                         ('background_ambient', ss.POLICY_DEFAULT, 'default_fallback', ()))

    def test_a_disabled_rule(self):
        trace = decide(policy(rule(enabled=False, limiter_dbfs=-9.0)))
        self.assertEqual((trace.winning_rule_id, trace.safety_envelope.effective_limiter_dbfs),
                         (ss.POLICY_DEFAULT, -1.0))
        self.assertEqual(self.evaluation(trace, 'rule').reason, 'disabled')

    @staticmethod
    def evaluation(trace, name):
        return next(item for item in trace.rule_evaluations if item.rule_id == name)

    def test_sources(self):
        plan = policy(rule(sources=('spotify', 'line_in')))
        for source in ss.CANONICAL_SOURCES:
            self.assertEqual(decide(plan, active_source=source).winning_rule_id == 'rule',
                             source in ('spotify', 'line_in'), source)

    def test_a_rule_for_any_source(self):
        for source in ss.CANONICAL_SOURCES:
            self.assertEqual(decide(policy(rule(sources=('any',))), active_source=source).winning_rule_id, 'rule')

    def test_required_door(self):
        for wanted in (True, False):
            for door in (True, False):
                trace = decide(policy(rule(require_door_open=wanted)), garage_door_open=door)
                self.assertEqual(trace.winning_rule_id == 'rule', wanted == door)

    def test_the_door_tier_needs_an_open_door(self):
        plan = policy(rule(tier='door_open_spill'))
        self.assertEqual(decide(plan).winning_rule_id, ss.POLICY_DEFAULT)
        self.assertEqual(decide(plan, garage_door_open=True).winning_rule_id, 'rule')

    def test_ambient_noise_limits_are_included(self):
        plan = policy(rule(min_ambient_db=50, max_ambient_db=60))
        for noise, wanted in ((None, False), (49.9, False), (50, True), (60.0, True), (60.1, False)):
            self.assertEqual(decide(plan, ambient_noise_db=noise).winning_rule_id == 'rule', wanted, noise)

    def test_the_trace_names_every_rule_once(self):
        plan = ss.get_preset('suburban-quiet-hours')
        trace = decide(plan, at('mon', '22:00'))
        self.assertEqual(sorted(item.rule_id for item in trace.rule_evaluations),
                         sorted([*(item.id for item in plan.rules), 'quiet_hours:night', ss.DOOR_GUARD,
                                 ss.EMERGENCY_BUILTIN, ss.POLICY_DEFAULT]))
        self.assertEqual([item.rule_id for item in trace.rule_evaluations if item.won], [trace.winning_rule_id])
        self.assertTrue(all(item.reason for item in trace.rule_evaluations))

    def test_every_missed_condition_is_named(self):
        plan = policy(rule(start_hhmm='01:00', end_hhmm='02:00', sources=('optical',), require_door_open=True,
                           min_ambient_db=90))
        reason = self.evaluation(decide(plan, ambient_noise_db=40), 'rule').reason
        for part in ('outside its time', 'source any', 'open garage door', 'below 90 dB'):
            self.assertIn(part, reason)

    def test_evaluations_are_in_winning_order(self):
        found = [(item.tier_rank, item.priority, item.rule_id)
                 for item in decide(ss.get_preset('multi-zone-auto-idle')).rule_evaluations]
        self.assertEqual(found, sorted(found))


# ---- limits --------------------------------------------------------------------------------------
class EnvelopeTests(Case):
    def test_defaults(self):
        plan = policy(default_limiter_dbfs=-2, default_max_volume_pct=55, play_cap_min=100, auto_idle_mute_min=20)
        self.assertEqual(limits(plan), ss.SafetyEnvelope(-2.0, 0.0, 100.0, 55, 100, 100.0, 20, False, True))

    def test_each_limit_from_another_rule(self):
        plan = policy(rule('a', limiter_dbfs=-5.0), rule('b', bass_cut_db=-7.0), rule('c', max_volume_pct=33),
                      rule('d', play_cap_min=44), rule('e', auto_idle_mute_min=5))
        trace = decide(plan)
        self.assertEqual(trace.safety_envelope, ss.SafetyEnvelope(-5.0, -7.0, 100.0, 33, 44, 44.0, 5, False, True))
        self.assertEqual(trace.bound_sources, {'limiter': ['a'], 'bass_cut': ['b'], 'max_volume': ['c'],
                                               'play_cap': ['d'], 'auto_idle_mute': ['e']})

    def test_a_loser_still_tightens(self):
        plan = policy(rule('a', priority=1, limiter_dbfs=-1.0), rule('b', priority=2, limiter_dbfs=-8.0))
        trace = decide(plan)
        self.assertEqual((trace.winning_rule_id, trace.safety_envelope.effective_limiter_dbfs), ('a', -8.0))

    def test_a_rule_never_loosens_a_default(self):
        plan = policy(rule(limiter_dbfs=-0.1, max_volume_pct=100, play_cap_min=240, auto_idle_mute_min=600),
                      default_limiter_dbfs=-4, default_max_volume_pct=50, play_cap_min=60, auto_idle_mute_min=10)
        self.assertEqual(limits(plan), ss.SafetyEnvelope(-4.0, 0.0, 100.0, 50, 60, 60.0, 10, False, True))

    def test_equal_limits_name_both(self):
        trace = decide(policy(rule('a', limiter_dbfs=-5), rule('b', limiter_dbfs=-5)))
        self.assertEqual(trace.bound_sources['limiter'], ['a', 'b'])

    def test_nothing_cuts(self):
        self.assertEqual(decide(policy(rule())).bound_sources['bass_cut'], [])

    def test_quiet_hours_and_an_open_door_take_the_deepest_cut(self):
        for quiet, door in ((-6.0, -4.0), (-3.0, -9.0)):
            plan = policy(quiet=[window(bass_cut_db=quiet, limiter_dbfs=-6.0)], door_open_bass_cut_db=door,
                          door_open_limiter_dbfs=-8.0)
            trace = decide(plan, at('mon', '22:00'), garage_door_open=True)
            self.assertEqual(trace.safety_envelope.effective_bass_cut_db, min(quiet, door))
            self.assertEqual(trace.safety_envelope.effective_limiter_dbfs, -8.0)
            self.assertEqual(trace.actions, ('DOOR_OPEN_SPILL_GUARD', 'QUIET_HOURS_ACTIVE'))
            self.assertEqual(trace.winning_scene_id, 'late_night')

    def test_the_shelf_is_the_highest_of_the_rules_that_cut(self):
        plan = policy(rule('a', bass_cut_db=-8, bass_shelf_hz=60), rule('b', bass_cut_db=-2, bass_shelf_hz=150),
                      rule('c', bass_shelf_hz=400))
        self.assertEqual((limits(plan).effective_bass_cut_db, limits(plan).bass_shelf_hz), (-8.0, 150.0))

    def test_an_open_door_without_a_door_rule_keeps_the_scene(self):
        plan = policy(rule(), door_open_bass_cut_db=-6.0, door_open_limiter_dbfs=-4.0)
        closed, opened = decide(plan), decide(plan, garage_door_open=True)
        self.assertEqual(closed.winning_scene_id, opened.winning_scene_id)
        self.assertEqual((closed.safety_envelope.effective_bass_cut_db, closed.safety_envelope.effective_limiter_dbfs,
                          closed.actions), (0.0, -1.0, ()))
        self.assertEqual((opened.safety_envelope.effective_bass_cut_db, opened.safety_envelope.effective_limiter_dbfs,
                          opened.actions), (-6.0, -4.0, ('DOOR_OPEN_SPILL_GUARD',)))
        self.assertEqual(opened.bound_sources['bass_cut'], [ss.DOOR_GUARD])

    def test_an_open_door_never_loosens(self):
        plan = policy(default_limiter_dbfs=-7, door_open_limiter_dbfs=-2)
        self.assertEqual(limits(plan, garage_door_open=True).effective_limiter_dbfs, -7.0)

    def test_play_cap_boundary(self):
        for elapsed, stopped, left in ((0, False, 240.0), (239.9, False, 0.1), (240.0, True, 0.0), (250.0, True, 0.0)):
            with self.subTest(elapsed=elapsed):
                trace = decide(policy(), session_elapsed_min=elapsed)
                envelope = trace.safety_envelope
                self.assertEqual('AUTO_STOP_PLAY_CAP' in trace.actions, stopped)
                self.assertEqual((envelope.muted, envelope.playback_allowed), (stopped, not stopped))
                self.assertAlmostEqual(envelope.remaining_play_cap_min, left)

    def test_a_shorter_play_cap_boundary(self):
        plan = policy(rule(play_cap_min=60))
        self.assertTrue(limits(plan, session_elapsed_min=59.99).playback_allowed)
        self.assertFalse(limits(plan, session_elapsed_min=60).playback_allowed)

    def test_idle_boundary(self):
        plan = policy(auto_idle_mute_min=30)
        for idle, muted in ((0, False), (29.9, False), (30, True), (31, True)):
            with self.subTest(idle=idle):
                trace = decide(plan, idle_minutes=idle)
                self.assertEqual(('AUTO_IDLE_MUTE' in trace.actions, trace.safety_envelope.muted), (muted, muted))
                self.assertTrue(trace.safety_envelope.playback_allowed)

    def test_no_idle_mute(self):
        self.assertFalse(limits(policy(), idle_minutes=100000).muted)

    def test_all_actions_together(self):
        trace = decide(policy(quiet=[window()], auto_idle_mute_min=5), at('mon', '22:00'), garage_door_open=True,
                       idle_minutes=5, session_elapsed_min=240)
        self.assertEqual(trace.actions, ss.ACTIONS)

    def test_wrong_values_are_pulled_inside_the_bounds(self):
        plan = policy(default_limiter_dbfs=3, play_cap_min=360, door_open_bass_cut_db=6)
        trace = decide(plan, garage_door_open=True, session_elapsed_min=240)
        self.assertEqual((trace.verdict, trace.ok), ('FAIL', False))
        self.assertEqual((trace.safety_envelope.effective_limiter_dbfs, trace.safety_envelope.effective_bass_cut_db,
                          trace.safety_envelope.effective_play_cap_min), (-0.1, 0.0, 240))
        self.assertIn('AUTO_STOP_PLAY_CAP', trace.actions)
        self.assertEqual(limits(policy(default_limiter_dbfs=-30)).effective_limiter_dbfs, -12.0)
        self.assertEqual(limits(policy(play_cap_min=0)).effective_play_cap_min, 1)

    def test_a_boost_does_not_hide_a_cut(self):
        plan = policy(rule('a', bass_cut_db=6), rule('b', bass_cut_db=-3))
        self.assertEqual(limits(plan).effective_bass_cut_db, -3.0)

    def test_the_same_input_gives_the_same_decision(self):
        plan = ss.get_preset('weekend-shop-door-guard')
        first, second = (decide(plan, at('sat', '14:00'), garage_door_open=True) for _ in range(2))
        self.assertEqual(json.dumps(first.to_dict()), json.dumps(second.to_dict()))


class EmergencyTests(Case):
    PLAN = policy(rule('announce', 'emergency_override', 'speech_podcast', limiter_dbfs=-3.0, max_volume_pct=90),
                  quiet=[window(limiter_dbfs=-8.0, bass_cut_db=-6.0, max_volume_pct=30)])

    def test_the_flag_is_needed(self):
        self.assertEqual(decide(self.PLAN).winning_rule_id, ss.POLICY_DEFAULT)
        self.assertEqual(decide(self.PLAN, emergency_override=True).winning_rule_id, 'announce')

    def test_it_wins_over_quiet_hours(self):
        trace = decide(self.PLAN, at('mon', '23:00'), emergency_override=True)
        self.assertEqual((trace.winning_tier, trace.winning_scene_id), ('emergency_override', 'speech_podcast'))

    def test_it_loosens_no_limit(self):
        for more in ({}, {'garage_door_open': True}):
            normal, urgent = (limits(self.PLAN, at('mon', '23:00'), emergency_override=flag, **more)
                              for flag in (False, True))
            self.assertEqual(normal, urgent)

    def test_without_a_rule_there_is_a_scene_for_speech(self):
        trace = decide(policy(quiet=[window()]), at('mon', '23:00'), emergency_override=True)
        self.assertEqual((trace.winning_rule_id, trace.winning_scene_id), (ss.EMERGENCY_BUILTIN, 'speech_podcast'))

    def test_the_play_cap_still_stops(self):
        trace = decide(self.PLAN, emergency_override=True, session_elapsed_min=240)
        self.assertIn('AUTO_STOP_PLAY_CAP', trace.actions)
        self.assertFalse(trace.safety_envelope.playback_allowed)

    def test_hard_bounds_hold_with_a_wrong_rule(self):
        plan = policy(rule('loud', 'emergency_override', 'speech_podcast', limiter_dbfs=6, bass_cut_db=9,
                           play_cap_min=999), default_limiter_dbfs=0)
        trace = decide(plan, emergency_override=True)
        self.assertEqual(trace.verdict, 'FAIL')
        self.assertEqual((trace.safety_envelope.effective_limiter_dbfs, trace.safety_envelope.effective_bass_cut_db,
                          trace.safety_envelope.effective_play_cap_min), (-0.1, 0.0, 240))


# ---- validation ----------------------------------------------------------------------------------
class ValidationTests(Case):
    PARTY = dict(scene='garage_party', start_hhmm='13:00', end_hhmm='20:00')
    GUARD = {'door_open_bass_cut_db': -3.0}

    def test_a_plain_policy(self):
        result = ss.validate_policy(policy())
        self.assertEqual((result.verdict, result.ok, result.codes()), ('PASS', True, {'SAFETY_BOUNDS_OK'}))

    def test_result_as_json(self):
        found = ss.validate_policy(policy(play_cap_min=241)).to_dict()
        self.assertEqual((found['ok'], found['verdict'], found['findings'][0]['code']),
                         (False, 'FAIL', 'PLAY_CAP_OUT_OF_BOUNDS'))
        self.assertEqual(set(found['findings'][0]), {'code', 'severity', 'subject', 'message', 'remediation'})
        json.dumps(found, allow_nan=False)

    def test_every_problem_has_advice(self):
        for plan in ss.PRESETS.values():
            for item in ss.validate_policy(plan).findings:
                self.assertTrue(item.severity == 'PASS' or item.remediation, item)

    def test_the_worst_comes_first(self):
        found = [item.severity for item in ss.validate_policy(policy(
            rule(**self.PARTY), rule('b', scene='late_night'), play_cap_min=241)).findings]
        self.assertEqual(found, sorted(found, key=ss.SEVERITIES.index, reverse=True))
        self.assertEqual({'WARN', 'FAIL'}, set(found))

    def test_play_cap_bounds(self):
        for minutes, ok in ((-1, False), (0, False), (1, True), (240, True), (241, False), (360, False)):
            for plan in (policy(play_cap_min=minutes), policy(rule(play_cap_min=minutes))):
                self.assertEqual('PLAY_CAP_OUT_OF_BOUNDS' not in self.codes(plan), ok, minutes)
                self.assertEqual(ss.validate_policy(plan).ok, ok)

    def test_disabled_rules_are_checked_too(self):
        plan = policy(rule(enabled=False, bass_cut_db=1, limiter_dbfs=0, play_cap_min=300))
        self.assertEqual(self.codes(plan), {'POSITIVE_GAIN', 'LIMITER_OUT_OF_BOUNDS', 'PLAY_CAP_OUT_OF_BOUNDS'})

    def test_a_loud_scene_above_the_quiet_hours(self):
        for tier in ('emergency_override', 'quiet_hours'):
            plan = policy(rule(tier=tier, **self.PARTY), quiet=[window()], **self.GUARD)
            self.assertIn('QUIET_HOURS_BYPASS', self.codes(plan))
            self.assertEqual(ss.validate_policy(plan).verdict, 'FAIL')

    def test_a_quiet_scene_may_have_a_high_tier(self):
        plan = policy(rule(tier='emergency_override', scene='speech_podcast'), quiet=[window()])
        self.assertEqual(ss.validate_policy(plan).verdict, 'PASS')

    def test_a_loud_scene_in_the_window(self):
        plan = policy(quiet=[window(scene_id='garage_party')])
        self.assertIn('QUIET_HOURS_LOUD_SCENE', self.codes(plan))
        self.assertIn('QUIET_HOURS_LEAK', {item.code for item in decide(plan, at('mon', '23:00')).findings})

    def test_a_party_by_day(self):
        plan = policy(rule(**self.PARTY), quiet=[window()], **self.GUARD)
        self.assertEqual(self.codes(plan), {'SAFETY_BOUNDS_OK'})

    def test_a_party_into_the_quiet_hours(self):
        plan = policy(rule(scene='garage_party', start_hhmm='18:00', end_hhmm='21:01'), quiet=[window()], **self.GUARD)
        self.assertIn('LOUD_SCENE_OVERLAPS_QUIET_HOURS', self.codes(plan))
        self.assertEqual(ss.validate_policy(plan).verdict, 'WARN')
        self.assertEqual(decide(plan, at('mon', '21:00')).winning_scene_id, 'late_night')

    def test_a_late_party_without_quiet_hours(self):
        plan = policy(rule(scene='garage_party', start_hhmm='20:00', end_hhmm='02:00'), **self.GUARD)
        self.assertIn('LATE_PARTY_UNPROTECTED', self.codes(plan))

    def test_quiet_hours_on_other_days_do_not_protect(self):
        plan = policy(rule(scene='garage_party', start_hhmm='20:00', end_hhmm='23:00', days=('sat',)),
                      quiet=[window(days='weekday')], **self.GUARD)
        self.assertIn('LATE_PARTY_UNPROTECTED', self.codes(plan))

    def test_a_loud_default(self):
        self.assertIn('LATE_PARTY_UNPROTECTED', self.codes(policy(default_scene_id='garage_party', **self.GUARD)))
        self.assertEqual(self.codes(policy(default_scene_id='garage_party', quiet=[window()], **self.GUARD)),
                         {'SAFETY_BOUNDS_OK'})

    def test_a_custom_scene_is_loud_from_its_volume(self):
        for volume, loud in ((79, False), (80, True), (100, True)):
            plan = policy(rule(tier='quiet_hours', scene='my-club', max_volume_pct=volume))
            self.assertEqual('QUIET_HOURS_BYPASS' in self.codes(plan), loud)

    def test_a_party_without_door_limits(self):
        party = rule(**self.PARTY)
        self.assertIn('DOOR_SPILL_UNGUARDED', self.codes(policy(party)))
        for plan in (policy(party, door_open_limiter_dbfs=-4.0), policy(party, **self.GUARD),
                     policy(rule(require_door_open=False, **self.PARTY))):
            self.assertNotIn('DOOR_SPILL_UNGUARDED', self.codes(plan))

    def test_a_disabled_party(self):
        self.assertEqual(self.codes(policy(rule(enabled=False, **self.PARTY))), {'SAFETY_BOUNDS_OK'})

    def test_priority_tie(self):
        self.assertIn('PRIORITY_TIE', self.codes(policy(rule('a'), rule('b', scene='late_night'))))

    def test_no_tie_if_they_cannot_meet(self):
        for one, two in (({'priority': 1}, {}), ({'sources': ('spotify',)}, {'sources': ('optical',)}),
                         ({'require_door_open': True}, {'require_door_open': False}),
                         ({'max_ambient_db': 50}, {'min_ambient_db': 51}), ({'days': 'weekday'}, {'days': 'weekend'}),
                         ({'enabled': False}, {})):
            plan = policy(rule('a', **one), rule('b', scene='late_night', **two))
            self.assertNotIn('PRIORITY_TIE', self.codes(plan), (one, two))

    def test_a_rule_that_never_matches(self):
        self.assertIn('RULE_NEVER_MATCHES', self.codes(policy(rule(tier='door_open_spill', require_door_open=False))))

    def test_a_loose_quiet_limiter(self):
        plan = policy(quiet=[window(limiter_dbfs=-1.0)], default_limiter_dbfs=-3.0)
        self.assertIn('QUIET_LIMITER_LOOSER', self.codes(plan))

    def test_a_very_deep_cut(self):
        self.assertEqual(ss.validate_policy(policy(rule(bass_cut_db=-30))).verdict, 'WARN')

    def test_only_policies(self):
        for value in (None, {}, 'x', rule()):
            for call in (ss.validate_policy, ss.evaluate_policy, ss.simulate_schedule):
                self.refuses(call, value, contains='policy')


PLACES = {'default': lambda **v: policy(default_limiter_dbfs=v['limiter']),
          'door': lambda **v: policy(door_open_limiter_dbfs=v['limiter']),
          'window': lambda **v: policy(quiet=[window(limiter_dbfs=v['limiter'])], default_limiter_dbfs=-0.1),
          'rule': lambda **v: policy(rule(limiter_dbfs=v['limiter']))}
GAIN_PLACES = {'door': lambda gain: policy(door_open_bass_cut_db=gain),
               'window': lambda gain: policy(quiet=[window(bass_cut_db=gain)]),
               'rule': lambda gain: policy(rule(bass_cut_db=gain))}


def _add_validation_tests():
    for place, build in PLACES.items():
        for name, value in {**LIMITS_BAD, **LIMITS_GOOD}.items():
            def limiter(self, build=build, value=value, good=name in LIMITS_GOOD):
                result = ss.validate_policy(build(limiter=value))
                self.assertEqual((result.verdict, 'LIMITER_OUT_OF_BOUNDS' in result.codes()),
                                 ('PASS' if good else 'FAIL', not good))
                found = limits(build(limiter=value), at('mon', '23:00'), garage_door_open=True).effective_limiter_dbfs
                self.assertTrue(-12.0 <= found <= -0.1)
            setattr(ValidationTests, f'test_limiter_{place}_{name}', limiter)
    for place, build in GAIN_PLACES.items():
        for name, value in {'tiny': 1e-9, 'one': 1, 'six': 6.0, 'zero': 0, 'cut': -6.0}.items():
            def gain(self, build=build, value=value):
                plan = build(value)
                self.assertEqual('POSITIVE_GAIN' in ss.validate_policy(plan).codes(), value > 0)
                self.assertEqual(ss.validate_policy(plan).ok, value <= 0)
                if value > 0:
                    self.refuses(ss.assert_cut_only, plan, contains='gain')
                else:
                    self.assertTrue(ss.assert_cut_only(plan))
                self.assertLessEqual(limits(plan, at('mon', '23:00'), garage_door_open=True).effective_bass_cut_db, 0)
            setattr(ValidationTests, f'test_gain_{place}_{name}', gain)


# ---- strict types --------------------------------------------------------------------------------
class TypeTests(Case):
    """The refusals of single fields are generated below."""

    def test_records_are_frozen_and_plain(self):
        found = [value for value in vars(ss).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreater(len(found), 9)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)
            self.assertTrue(callable(item.to_dict), item)

    def test_scene_ids(self):
        for scene in (*listening_scenes.BUILTIN_IDS, 'a', '0', 'my-scene_2', 'a' * 40):
            self.assertEqual(rule(scene=scene).scene_id, scene)
        for scene in ('', 'A', '-a', '_a', 'a' * 41, 'a b', 'a\n', None, 1, 'é', 'a:b'):
            self.refuses(rule, scene=scene, contains='scene_id')

    def test_rule_ids(self):
        for name in ('', 'Rule', 'a:b', None, 3, 'a' * 41):
            self.refuses(rule, name, name='x', contains='rule.id')

    def test_texts(self):
        for text in ('', '  ', 'a\nb', 'a\x1b[0m', 'x' * 61, None, 5, '\u202eabc'):
            self.refuses(rule, name=text, contains='name')
            self.refuses(ss.QuietHoursWindow, text, '21:00', '07:00', contains='name')

    def test_the_same_id_twice(self):
        self.refuses(policy, rule(), rule(), contains='same')
        self.refuses(policy, quiet=[window(), window()], contains='same')

    def test_too_many(self):
        self.refuses(policy, *(rule(f'r{index}') for index in range(65)), contains='at most 64')
        self.refuses(policy, quiet=[window(f'w{index}') for index in range(17)], contains='at most 16')

    def test_wrong_entries(self):
        self.refuses(policy, window(), contains='SceneRule')
        self.refuses(policy, quiet=[rule()], contains='QuietHoursWindow')
        self.refuses(ss.SchedulePolicy, name='x', rules='abc', contains='rules')

    def test_ambient_limits_in_order(self):
        self.refuses(rule, min_ambient_db=60, max_ambient_db=50, contains='above')

    def test_shelf_range(self):
        for value in (19.9, 501, 0, -100):
            self.refuses(rule, bass_shelf_hz=value, contains='bass_shelf_hz')

    def test_minus_zero(self):
        self.assertEqual(str(rule(bass_cut_db=-0.0).bass_cut_db), '0.0')

    def test_context(self):
        for more in ({'active_source': 'radio'}, {'active_source': None}, {'session_elapsed_min': -1},
                     {'idle_minutes': -0.1}, {'garage_door_open': 1}, {'emergency_override': 'yes'},
                     {'ambient_noise_db': True}):
            self.refuses(signals, **more, contains=next(iter(more)))

    def test_context_as_a_dict(self):
        found = ss.evaluate_policy(policy(), NOON, {'garage_door_open': True})
        self.assertEqual(found.context, signals(garage_door_open=True))
        self.refuses(ss.evaluate_policy, policy(), NOON, {'door': True}, contains='unknown field')
        self.refuses(ss.evaluate_policy, policy(), NOON, 'open', contains='context')

    def test_days_and_sources_are_ordered(self):
        self.assertEqual(rule(days=['sun', 'mon', 'mon']).days, ('mon', 'sun'))
        self.assertEqual(rule(sources=['optical', 'spotify']).sources, ('spotify', 'optical'))
        for value in ([], 'spotify', ['Spotify'], [None]):
            self.refuses(rule, sources=value, contains='sources')


NUMBER_FIELDS = {'context_elapsed': lambda v: signals(session_elapsed_min=v),
                 'context_idle': lambda v: signals(idle_minutes=v),
                 'context_noise': lambda v: signals(ambient_noise_db=v),
                 'window_limiter': lambda v: window(limiter_dbfs=v), 'window_cut': lambda v: window(bass_cut_db=v),
                 'rule_limiter': lambda v: rule(limiter_dbfs=v), 'rule_cut': lambda v: rule(bass_cut_db=v),
                 'rule_shelf': lambda v: rule(bass_shelf_hz=v), 'rule_noise': lambda v: rule(min_ambient_db=v),
                 'policy_limiter': lambda v: policy(default_limiter_dbfs=v),
                 'policy_door_cut': lambda v: policy(door_open_bass_cut_db=v),
                 'policy_door_limiter': lambda v: policy(door_open_limiter_dbfs=v)}
WHOLE_FIELDS = {'window_volume': lambda v: window(max_volume_pct=v), 'rule_volume': lambda v: rule(max_volume_pct=v),
                'rule_priority': lambda v: rule(priority=v), 'rule_idle': lambda v: rule(auto_idle_mute_min=v),
                'policy_volume': lambda v: policy(default_max_volume_pct=v),
                'policy_idle': lambda v: policy(auto_idle_mute_min=v), 'policy_schema': lambda v: policy(schema=v),
                'policy_cap': lambda v: policy(play_cap_min=v), 'rule_cap': lambda v: rule(play_cap_min=v)}


def _add_type_tests():
    for name, build in NUMBER_FIELDS.items():
        def number(self, build=build):
            for label, value in NOT_NUMBERS.items():
                with self.subTest(label):
                    self.refuses(build, value, contains='finite number')
        setattr(TypeTests, f'test_number_{name}', number)
    for name, build in WHOLE_FIELDS.items():
        def whole(self, build=build, cap=name.endswith('cap')):
            for label, value in {**NOT_NUMBERS, 'float': 5.0}.items():
                with self.subTest(label):
                    self.refuses(build, value)
            if not cap:                         # a play cap outside its bounds can be loaded and fails
                for value in (0, -1, 10 ** 6):
                    self.refuses(build, value)
        setattr(TypeTests, f'test_whole_{name}', whole)


# ---- cut only ------------------------------------------------------------------------------------
class CutOnlyTests(Case):
    def test_accepts(self):
        for value in (0, -3, -0.5, [], [-1, 0], None, {}, {'gain': -1}, {'gain': None}, {'freq': 100, 'q': 5},
                      {'filters': [{'type': 'Highshelf', 'gain': -3.0}]}, {'peq_gains_db': [-1, -2]}):
            self.assertTrue(ss.assert_cut_only(value), value)

    def test_refuses(self):
        for value in (0.001, 3, [-1, 2], {'gain': 1}, {'a': [{'b': {'gain': 0.1}}]}, {'sub_trim_db': 2},
                      {'loudness_override_db': 3}, {'bass_boost_db': 1}, {'peq_gains_db': [-1, 1]}, {'GAIN': 2},
                      {'gains': [[0, 1]]}, {'bass_cut_db': 1}, {'filters': [{'gain': -1}, {'gain': 2}]}):
            with self.subTest(value=value):
                self.assertEqual(self.refuses(ss.assert_cut_only, value).code, 'not_cut_only')

    def test_refuses_what_is_no_number(self):
        for label, value in NOT_NUMBERS.items():
            if label != 'list':                 # a list of cuts is fine
                self.refuses(ss.assert_cut_only, {'gain': value})

    def test_a_second_rule(self):
        self.refuses(ss.assert_cut_only, policy(rule('a', bass_cut_db=-3), rule('b', bass_cut_db=3)))

    def test_decisions_and_their_json(self):
        for plan in ss.PRESETS.values():
            trace = decide(plan, garage_door_open=True)
            self.assertTrue(ss.assert_cut_only(trace.safety_envelope))
            self.assertTrue(ss.assert_cut_only(trace))
            self.assertTrue(ss.assert_cut_only(trace.to_dict()))

    def test_an_endless_or_deep_value(self):
        endless = {}
        endless['a'] = endless
        deep = []
        for _ in range(100000):
            deep = [deep]
        for value in (endless, deep):
            self.assertEqual(self.refuses(ss.assert_cut_only, value).code, 'too_large')
        while deep:
            deep = deep[0]

    def test_a_large_value(self):
        self.refuses(ss.assert_cut_only, [0] * 30000, contains='parts')


# ---- simulation ----------------------------------------------------------------------------------
class SimulationTests(Case):
    def test_transitions_at_exact_minutes(self):
        plan = policy(rule(start_hhmm='08:13', end_hhmm='17:47'), quiet=[window(start='21:01', end='06:59')])
        found = ss.simulate_schedule(plan)
        self.assertEqual([item.hhmm for item in found.transitions], ['06:59', '08:13', '17:47', '21:01'])
        self.assertEqual([item.offset_min for item in found.transitions], [419, 493, 1067, 1261])

    def test_a_window_of_one_minute(self):
        found = ss.simulate_schedule(policy(rule(scene='late_night', start_hhmm='12:34', end_hhmm='12:35')))
        self.assertEqual([item.hhmm for item in found.transitions], ['12:34', '12:35'])
        self.assertIn('RAPID_ALTERNATION', found.codes())

    def test_transitions_say_from_and_to(self):
        plan = policy(rule(scene='late_night', start_hhmm='12:00', end_hhmm='13:00', days=('mon',)))
        first = ss.simulate_schedule(plan).transitions[0]
        self.assertEqual((first.from_scene_id, first.to_scene_id, first.from_rule_id, first.to_rule_id, first.day),
                         ('reference', 'late_night', ss.POLICY_DEFAULT, 'rule', 'mon'))

    def test_no_transition_without_a_change(self):
        found = ss.simulate_schedule(policy(rule(days='daily')), '7d')
        self.assertEqual((len(found.segments), found.transitions), (1, ()))

    def test_a_hidden_window_gives_no_transition(self):
        plan = policy(rule('a', priority=1), rule('b', start_hhmm='10:00', end_hhmm='11:00'))
        self.assertEqual(ss.simulate_schedule(plan).transitions, ())

    def test_a_limit_alone_is_a_transition(self):
        plan = policy(rule('a', priority=1), rule('b', start_hhmm='10:00', end_hhmm='11:00', limiter_dbfs=-5))
        self.assertEqual(len(ss.simulate_schedule(plan).transitions), 2)

    def test_the_start(self):
        plan = policy(quiet=[window()])
        found = ss.simulate_schedule(plan, '24h', at('fri', '20:30') + '.5')
        self.assertEqual([item.offset_min for item in found.segments], [0, 30, 630])
        self.assertEqual([item.duration_min for item in found.segments], [30, 600, 810])
        self.assertEqual(found.start_at, at('fri', '20:30'))

    def test_the_default_start_is_fixed(self):
        self.assertEqual(ss.simulate_schedule(policy()).start_at, '2026-01-05T00:00:00')
        self.assertEqual(ss.simulate_schedule(policy()).segments[0].day, 'mon')

    def test_a_week_starts_in_the_middle_and_wraps(self):
        found = ss.simulate_schedule(policy(rule(days=('mon',))), '7d', at('wed', '12:00'))
        self.assertEqual([(item.day, item.hhmm) for item in found.transitions], [('mon', '00:00'), ('tue', '00:00')])

    def test_weekend_rules_need_a_week(self):
        plan = policy(rule(days='weekend'))
        self.assertEqual(len(ss.simulate_schedule(plan, '24h').transitions), 0)
        self.assertEqual(len(ss.simulate_schedule(plan, '7d').transitions), 1)

    def test_gaps(self):
        found = ss.simulate_schedule(policy(rule(start_hhmm='06:00', end_hhmm='22:00')))
        self.assertEqual([(gap['start_hhmm'], gap['duration_min']) for gap in found.coverage_gaps],
                         [('00:00', 360), ('22:00', 120)])
        self.assertEqual((found.summary['fallback_min'], found.verdict), (480, 'PASS'))
        self.assertIn('COVERAGE_GAPS', found.codes())

    def test_no_gaps(self):
        found = ss.simulate_schedule(policy(rule()))
        self.assertEqual(found.coverage_gaps, ())
        self.assertNotIn('COVERAGE_GAPS', found.codes())

    @staticmethod
    def many(count, gap=20):
        return policy(*(rule(f'r{index}', scene='late_night', start_hhmm=f'12:{index * gap:02d}',
                             end_hhmm=f'12:{index * gap + 10:02d}') for index in range(count)))

    def test_flapping_needs_more_than_four_in_an_hour(self):
        four, five = ss.simulate_schedule(self.many(2)), ss.simulate_schedule(self.many(3))
        self.assertEqual((four.summary['max_transitions_per_hour'], 'FLAPPING' in four.codes()), (4, False))
        self.assertEqual((five.summary['max_transitions_per_hour'], 'FLAPPING' in five.codes()), (6, True))
        self.assertEqual(five.verdict, 'WARN')
        self.assertTrue(any('mon 12:00' in text for text in five.warnings))

    def test_the_busiest_hour_slides(self):
        self.assertEqual(ss._busiest_hour([0, 50, 59, 60, 70, 109]), (5, 50))
        self.assertEqual(ss._busiest_hour([0, 60]), (1, 0))
        self.assertEqual(ss._busiest_hour([]), (0, 0))

    def test_rapid_alternation_boundary(self):
        for minutes, wanted in ((9, True), (10, False)):
            plan = policy(rule(scene='late_night', start_hhmm='12:00', end_hhmm=f'12:{minutes:02d}'))
            self.assertEqual('RAPID_ALTERNATION' in ss.simulate_schedule(plan).codes(), wanted)

    def test_a_leak(self):
        plan = policy(rule('party', 'emergency_override', 'garage_party'), quiet=[window()], door_open_bass_cut_db=-3)
        found = ss.simulate_schedule(plan, context=signals(emergency_override=True))
        self.assertIn('QUIET_HOURS_LEAK', found.codes())
        self.assertEqual(found.verdict, 'FAIL')

    def test_a_limiter_leak(self):
        found = ss.simulate_schedule(policy(quiet=[window(limiter_dbfs=-20)]))
        self.assertIn('QUIET_HOURS_LIMITER_LEAK', found.codes())

    def test_no_leak_when_the_quiet_hours_win(self):
        plan = policy(rule(scene='garage_party'), quiet=[window()], door_open_bass_cut_db=-3)
        self.assertNotIn('QUIET_HOURS_LEAK', ss.simulate_schedule(plan, '7d').codes())

    def test_quiet_minutes(self):
        self.assertEqual(ss.simulate_schedule(policy(quiet=[window()])).summary['quiet_hours_min'], 600)
        self.assertEqual(ss.simulate_schedule(policy(quiet=[window()]), '7d').summary['quiet_hours_min'], 4200)

    def test_the_context_counts(self):
        plan = policy(rule(sources=('optical',)))
        self.assertEqual(ss.simulate_schedule(plan, context=signals(active_source='optical')).coverage_gaps, ())

    def test_bad_spans(self):
        for span in ('', '1h', 24, None, '24H'):
            self.refuses(ss.simulate_schedule, policy(), span, contains='span')

    def test_json(self):
        found = ss.simulate_schedule(ss.get_preset('suburban-quiet-hours'), '7d').to_dict()
        self.assertEqual(set(found), {
            'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'verdict', 'policy_name', 'span',
            'start_at', 'context', 'segments', 'transitions', 'coverage_gaps', 'summary', 'findings', 'warnings', 'safety_note'})
        self.assertEqual(json.loads(json.dumps(found, allow_nan=False)), found)


# ---- presets -------------------------------------------------------------------------------------
class PresetTests(Case):
    def test_names(self):
        self.assertEqual(list(ss.PRESETS), list(VERDICTS))

    def test_unknown(self):
        for name in ('', 'x', None, 3, []):
            self.refuses(ss.get_preset, name, contains='preset')

    def test_the_list_is_a_copy(self):
        ss.list_presets()['suburban-quiet-hours']['rules'].clear()
        self.assertTrue(ss.list_presets()['suburban-quiet-hours']['rules'])

    def test_suburban(self):
        plan = ss.get_preset('suburban-quiet-hours')
        self.assertEqual((plan.play_cap_min, plan.auto_idle_mute_min), (240, 30))
        for day, hhmm, scene in (('mon', '09:00', 'background_ambient'), ('mon', '19:00', 'reference'),
                                 ('sat', '14:00', 'garage_party'), ('sat', '21:00', 'late_night'),
                                 ('sun', '06:59', 'late_night')):
            self.assertEqual(decide(plan, at(day, hhmm)).winning_scene_id, scene)

    def test_door_guard(self):
        plan = ss.get_preset('weekend-shop-door-guard')
        closed, opened = (decide(plan, at('sat', '14:00'), garage_door_open=door) for door in (False, True))
        self.assertEqual((closed.winning_scene_id, opened.winning_scene_id), ('garage_party', 'background_ambient'))
        self.assertEqual(opened.safety_envelope.effective_bass_cut_db, -6.0)
        self.assertLess(opened.safety_envelope.effective_limiter_dbfs, closed.safety_envelope.effective_limiter_dbfs)

    def test_late_night_limiter(self):
        for item in ss.simulate_schedule(ss.get_preset('late-night-wrenching'), '7d').segments:
            self.assertLessEqual(item.safety_envelope.effective_limiter_dbfs, -6.0)

    def test_multi_zone(self):
        plan = ss.get_preset('multi-zone-auto-idle')
        for source, name in (('line_in', 'garage-vinyl'), ('optical', 'garage-tv'), ('airplay', 'patio-stream'),
                             ('bluetooth', 'patio-bluetooth'), ('any', ss.POLICY_DEFAULT)):
            self.assertEqual(decide(plan, active_source=source).winning_rule_id, name)
        self.assertTrue(limits(plan, idle_minutes=15).muted)

    def test_calibration(self):
        plan = ss.get_preset('daytime-reference-calibration')
        self.assertEqual(decide(plan, ambient_noise_db=40).winning_scene_id, 'reference')
        self.assertEqual(decide(plan, ambient_noise_db=70).winning_scene_id, 'background_ambient')

    def test_wrong_presets_are_wrong_as_named(self):
        self.assertLessEqual({'QUIET_HOURS_BYPASS', 'POSITIVE_GAIN', 'LIMITER_OUT_OF_BOUNDS'},
                             self.codes(ss.get_preset('fail-quiet-hours-bypass')))
        self.assertLessEqual({'PLAY_CAP_OUT_OF_BOUNDS', 'LIMITER_OUT_OF_BOUNDS'},
                             self.codes(ss.get_preset('fail-play-cap-exceeded')))


def _add_preset_tests():
    for name, verdict in VERDICTS.items():
        plan, label = ss.PRESETS[name], name.replace('-', '_')

        def judged(self, plan=plan, verdict=verdict):
            self.assertEqual(ss.validate_policy(plan).verdict, verdict)
            for day in ss.DAYS:
                for hhmm in ('03:00', '14:00', '21:30'):
                    self.assertEqual(decide(plan, at(day, hhmm), garage_door_open=day == 'sat').verdict, verdict)

        def simulated(self, plan=plan, verdict=verdict):
            for span, minutes in ss.SPANS.items():
                found = ss.simulate_schedule(plan, span)
                self.assertEqual((found.verdict, sum(item.duration_min for item in found.segments)), (verdict, minutes))
                self.assertEqual(sum(found.summary['scene_minutes'].values()), minutes)
                self.assertEqual(len(found.transitions), len(found.segments) - 1)

        def every_minute(self, plan=plan):
            """The day around Saturday night, one minute after the other, gives the same transitions."""
            start = datetime.datetime.fromisoformat(at('sat', '09:17'))
            context, validation = signals(active_source='bluetooth'), ss.validate_policy(plan)
            changes, before = [], None
            for minute in range(ss.DAY_MINUTES):
                now = ss._state(ss._decide(plan, start + datetime.timedelta(minutes=minute), context, validation))
                if before is not None and now != before:
                    changes.append(minute)
                before = now
            found = ss.simulate_schedule(plan, '24h', start, context)
            self.assertEqual([item.offset_min for item in found.transitions], changes)

        def round_trip(self, plan=plan):
            text = json.dumps(plan.to_dict(), allow_nan=False)
            self.assertEqual(ss.load_policy_json(text), plan)

        def safe(self, plan=plan):
            for more in ({}, {'garage_door_open': True}, {'emergency_override': True}, {'idle_minutes': 500},
                         {'session_elapsed_min': 400}):
                for hhmm in ('03:00', '15:00', '22:00'):
                    envelope = limits(plan, at('sat', hhmm), **more)
                    self.assertTrue(-12.0 <= envelope.effective_limiter_dbfs <= -0.1)
                    self.assertLessEqual(envelope.effective_bass_cut_db, 0)
                    self.assertTrue(1 <= envelope.effective_play_cap_min <= 240)
                    self.assertTrue(1 <= envelope.effective_max_volume_pct <= 100)
        for kind, test in (('verdict', judged), ('simulation', simulated), ('every_minute', every_minute),
                           ('round_trip', round_trip), ('bounds', safe)):
            setattr(PresetTests, f'test_{kind}_{label}', test)


# ---- CamillaDSP ----------------------------------------------------------------------------------
class CamillaTests(Case):
    def patch(self, plan=None, when=NOON, **more):
        return ss.build_camilladsp_override_patch(decide(plan or policy(), when, **more))

    def test_filters(self):
        found = self.patch(policy(rule(bass_cut_db=-6, bass_shelf_hz=80, limiter_dbfs=-4)))
        self.assertEqual(found['filters'], {
            'scene_bass_trim': {'type': 'Biquad',
                                'parameters': {'type': 'Lowshelf', 'freq': 80.0, 'q': 0.7, 'gain': -6.0}},
            'scene_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -4.0, 'soft_clip': False}}})
        self.assertEqual(found['pipeline'], [{'type': 'Filter', 'channels': [0, 1],
                                              'names': ['scene_bass_trim', 'scene_limiter']}])

    def test_volume_ceiling(self):
        found = self.patch(policy(default_max_volume_pct=33))['metadata']
        self.assertEqual((found['volume_ceiling_pct'], found['mute'], found['playback_allowed']), (33, False, True))

    def test_mute(self):
        for more, action, allowed in (({'session_elapsed_min': 240}, 'AUTO_STOP_PLAY_CAP', False),
                                      ({'idle_minutes': 30}, 'AUTO_IDLE_MUTE', True)):
            found = self.patch(policy(auto_idle_mute_min=30), **more)
            meta = found['metadata']
            self.assertEqual((meta['mute'], meta['volume_ceiling_pct'], meta['actions'], meta['playback_allowed']),
                             (True, 0, [action], allowed))
            self.assertIs(found['filters']['scene_mute']['parameters']['mute'], True)
            self.assertEqual(found['pipeline'][0]['names'][-1], 'scene_limiter')

    def test_channels(self):
        trace = decide(policy())
        self.assertEqual(ss.build_camilladsp_override_patch(trace, [4])['pipeline'][0]['channels'], [4])
        for channels in ([], None, [-1], [True], ['0'], 3):
            self.refuses(ss.build_camilladsp_override_patch, trace, channels, contains='channels')

    def test_only_a_trace(self):
        self.refuses(ss.build_camilladsp_override_patch, {}, contains='trace')

    def test_a_tampered_patch(self):
        def gain(patch): patch['filters']['scene_bass_trim']['parameters']['gain'] = 3.0
        def text_gain(patch): patch['filters']['scene_bass_trim']['parameters']['gain'] = '3'
        def nested_gain(patch): patch['filters']['scene_bass_trim']['parameters']['gain'] = {'value': 3}
        def no_gain(patch): del patch['filters']['scene_bass_trim']['parameters']['gain']
        def limiter(patch): patch['filters']['scene_limiter']['parameters']['clip_limit'] = 0.0
        def low_limiter(patch): patch['filters']['scene_limiter']['parameters']['clip_limit'] = -13.0
        def no_limit(patch): del patch['filters']['scene_limiter']['parameters']['clip_limit']
        def kind(patch): patch['filters']['scene_bass_trim']['parameters']['type'] = 'Highpass'
        def other(patch): patch['filters']['x'] = {'type': 'Conv', 'parameters': {}}
        def name(patch): patch['filters']['a: b'] = patch['filters']['scene_limiter']
        def order(patch): patch['pipeline'][0]['names'].reverse()
        def unknown(patch): patch['pipeline'][0]['names'].insert(0, 'missing')
        def no_steps(patch): patch['pipeline'] = []
        def extra(patch): patch['devices'] = {}
        for change in (gain, text_gain, nested_gain, no_gain, limiter, low_limiter, no_limit, kind, other, name, order,
                       unknown, no_steps, extra):
            with self.subTest(change.__name__):
                patch = self.patch(policy(rule(bass_cut_db=-3)))
                change(patch)
                self.refuses(ss.format_camilladsp_yaml, patch)

    def test_a_patch_with_a_hidden_boost_or_without_its_limiter(self):
        def trim(**more): return lambda patch: patch['filters']['scene_bass_trim']['parameters'].update(more)
        def mute(**more): return lambda patch: patch['filters']['scene_mute']['parameters'].update(more)
        def step(**more): return lambda patch: patch['pipeline'][0].update(more)
        changes = {'linear': mute(gain=-3.0, scale='linear', mute=False), 'text mute': mute(mute='yes'),
                   'resonant': trim(q=20.0), 'no q': trim(q=None), 'far shelf': trim(freq=20000.0),
                   'slope': trim(slope=6.0), 'bypassed': step(bypassed=True), 'mixer': step(type='Mixer'),
                   'no channels': step(channels=[]), 'text channel': step(channels=['0']),
                   'list type': lambda patch: patch['filters']['scene_mute'].update(type=[])}
        for name, change in changes.items():
            with self.subTest(name):
                patch = self.patch(session_elapsed_min=240)
                ss.format_camilladsp_yaml(patch)
                change(patch)
                self.refuses(ss.format_camilladsp_yaml, patch, contains='patch')

    def test_yaml_reads_back(self):
        for name, plan in ss.PRESETS.items():
            for more in ({}, {'garage_door_open': True}, {'session_elapsed_min': 240}):
                patch = self.patch(plan, at('sat', '22:00'), **more)
                found = read_yaml(ss.format_camilladsp_yaml(patch))
                self.assertEqual(found, {key: patch[key] for key in ('filters', 'pipeline')}, name)
                self.assertTrue(ss.assert_cut_only(found))

    def test_yaml_numbers_have_no_exponent(self):
        text = ss.format_camilladsp_yaml(self.patch(policy(rule(bass_cut_db=-0.00001))))
        self.assertIn('gain: -0.00001\n', text)

    def test_yaml_words_are_quoted(self):
        self.assertEqual([ss._scalar(value) for value in ('no', 'a b', 'late_night', '1', True, None, 3, -6.0)],
                         ['"no"', '"a b"', 'late_night', '"1"', 'true', 'null', '3', '-6.0'])

    def test_a_policy_name_cannot_add_a_line(self):
        plan = ss.SchedulePolicy(name='x: "y" #\\')
        text = ss.format_camilladsp_yaml(self.patch(plan))
        self.assertEqual(len([line for line in text.splitlines() if line.startswith('#')]), 11)
        read_yaml(text)

    def test_the_wrong_preset_gives_a_safe_patch(self):
        found = self.patch(ss.get_preset('fail-quiet-hours-bypass'), at('sat', '23:00'), emergency_override=True)
        self.assertEqual(found['metadata']['verdict'], 'FAIL')
        self.assertLessEqual(found['filters']['scene_bass_trim']['parameters']['gain'], 0)
        self.assertLessEqual(found['filters']['scene_limiter']['parameters']['clip_limit'], -0.1)


# ---- policy files --------------------------------------------------------------------------------
class FileCase(Case):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)

    def file(self, content, name='policy.json'):
        path = self.dir / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path


FULL = {'schema': 1, 'name': 'full',
        'quiet_hours': [{'name': 'night', 'start_hhmm': '21:00', 'end_hhmm': '07:00', 'days': ['fri']}],
        'rules': [{'id': 'one', 'name': 'One', 'priority_tier': 'scheduled_scene', 'scene_id': 'reference'}]}


def edited(change):
    data = json.loads(json.dumps(FULL))
    change(data)
    return json.dumps(data)


class PolicyFileTests(FileCase):
    def test_save_and_load(self):
        plan, path = ss.get_preset('multi-zone-auto-idle'), self.dir / 'saved.json'
        ss.save_policy_json(plan, path)
        self.assertEqual(ss.load_policy_json(path), plan)
        self.assertEqual(ss.load_policy_json(str(path)), plan)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(os.listdir(self.dir), ['saved.json'])

    def test_save_replaces_a_file(self):
        path = self.file('old')
        ss.save_policy_json(policy(), path)
        self.assertEqual(ss.load_policy_json(path), policy())

    def test_save_refuses_other_targets(self):
        target, link = self.file('old', 'target'), self.dir / 'link'
        link.symlink_to(target)
        for path in (self.dir, link, self.dir / 'missing' / 'x.json', os.devnull, 'a\0b'):
            self.refuses(ss.save_policy_json, policy(), path, contains='save:')
        self.assertEqual(target.read_text(), 'old')

    def test_a_failed_save_leaves_nothing(self):
        path = self.file('old')
        with mock.patch.object(ss.os, 'replace', side_effect=OSError(28, 'No space left')):
            self.refuses(ss.save_policy_json, policy(), path, contains='No space left')
        self.assertEqual((os.listdir(self.dir), path.read_text()), (['policy.json'], 'old'))

    def test_short_form(self):
        plan = ss.load_policy_json(json.dumps(FULL))
        self.assertEqual((plan.quiet_hours[0].days, plan.rules[0].enabled, plan.play_cap_min), (('fri',), True, 240))

    def test_day_masks_in_json(self):
        plan = ss.load_policy_json(edited(lambda d: d['quiet_hours'][0].update(days='weekend')))
        self.assertEqual(plan.quiet_hours[0].days, ('sat', 'sun'))

    def test_a_failing_policy_can_be_loaded(self):
        plan = ss.load_policy_json(edited(lambda d: d.update(play_cap_min=360)))
        self.assertEqual(ss.validate_policy(plan).verdict, 'FAIL')

    def test_missing_file(self):
        self.refuses(ss.load_policy_json, self.dir / 'none.json', contains='cannot be read')

    def test_no_regular_file(self):
        os.mkfifo(self.dir / 'pipe')
        for path in (self.dir / 'pipe', Path(os.devnull)):
            self.refuses(ss.load_policy_json, path, contains='regular file')
        self.refuses(ss.load_policy_json, self.dir, contains='cannot be read')

    def test_a_file_that_is_too_large(self):
        text = json.dumps(FULL)
        self.assertEqual(ss.load_policy_json(text + ' ' * (ss.MAX_POLICY_BYTES - len(text))).name, 'full')
        for value in (text + ' ' * ss.MAX_POLICY_BYTES, self.file(text + ' ' * ss.MAX_POLICY_BYTES)):
            self.assertEqual(self.refuses(ss.load_policy_json, value).code, 'too_large')

    def test_deep_json(self):
        for depth in (ss.MAX_JSON_DEPTH + 1, 1000, 100000):
            for text in ('[' * depth + ']' * depth, '{"a":' * depth + '1' + '}' * depth, '[' * depth):
                if len(text) <= ss.MAX_POLICY_BYTES:
                    self.assertIn('nested deeper', str(self.refuses(ss.load_policy_json, text)))

    def test_the_parser_never_sees_deep_json(self):
        with mock.patch.object(ss.json, 'loads', side_effect=AssertionError):
            self.refuses(ss.load_policy_json, '[' * 17 + ']' * 17, contains='nested deeper')

    def test_depth_at_the_limit(self):
        ss._check_depth('[' * 16 + ']' * 16)
        ss._check_depth('[]' * 1000)

    def test_brackets_in_texts_do_not_count(self):
        ss._check_depth(json.dumps(['[' * 50, '\\"' + '{' * 50]))
        plan = ss.load_policy_json(edited(lambda d: d.update(description='[' * 50 + '"' + '{' * 50)))
        self.assertEqual(len(plan.description), 101)

    def test_only_paths_and_texts(self):
        for value in (None, 3, b'{}', {}):
            self.refuses(ss.load_policy_json, value, contains='path')


MALFORMED = {
    'empty': '{', 'word': '{x}', 'trailing': '{"schema": 1,}', 'two': '{} {}', 'list': '[]',
    'no_schema': '{"name": "x"}',
    'no_name': '{"schema": 1}', 'twice': '{"schema": 1, "schema": 1, "name": "x"}',
    'nan': edited(lambda d: d.update(default_limiter_dbfs=NAN)),
    'inf': edited(lambda d: d.update(default_limiter_dbfs=INF)),
    'minus_inf': edited(lambda d: d.update(default_limiter_dbfs=-INF)),
    'overflow': edited(lambda d: None).replace('"full"', '"full", "default_limiter_dbfs": -1e999'),
    'long_int': edited(lambda d: None).replace('"full"', '"full", "play_cap_min": ' + '9' * 5000),
    'schema_2': edited(lambda d: d.update(schema=2)), 'schema_true': edited(lambda d: d.update(schema=True)),
    'schema_float': edited(lambda d: d.update(schema=1.0)),
    'unknown_field': edited(lambda d: d.update(limiter=-1)),
    'unknown_rule_field': edited(lambda d: d['rules'][0].update(gain=3)),
    'unknown_window_field': edited(lambda d: d['quiet_hours'][0].update(id='x')),
    'cap_true': edited(lambda d: d.update(play_cap_min=True)),
    'cap_float': edited(lambda d: d.update(play_cap_min=60.0)),
    'cap_null': edited(lambda d: d.update(play_cap_min=None)),
    'cap_text': edited(lambda d: d.update(play_cap_min='60')),
    'cut_true': edited(lambda d: d['rules'][0].update(bass_cut_db=True)),
    'cut_null': edited(lambda d: d['rules'][0].update(bass_cut_db=None)),
    'limiter_false': edited(lambda d: d['quiet_hours'][0].update(limiter_dbfs=False)),
    'volume_0': edited(lambda d: d['rules'][0].update(max_volume_pct=0)),
    'volume_101': edited(lambda d: d.update(default_max_volume_pct=101)),
    'enabled_1': edited(lambda d: d['rules'][0].update(enabled=1)),
    'tier': edited(lambda d: d['rules'][0].update(priority_tier='highest')),
    'source': edited(lambda d: d['rules'][0].update(sources=['radio'])),
    'day': edited(lambda d: d['quiet_hours'][0].update(days=['someday'])),
    'time': edited(lambda d: d['quiet_hours'][0].update(end_hhmm='25:00')),
    'rule_without_id': edited(lambda d: d['rules'][0].pop('id')),
    'window_without_end': edited(lambda d: d['quiet_hours'][0].pop('end_hhmm')),
    'rules_object': edited(lambda d: d.update(rules={})), 'rules_null': edited(lambda d: d.update(rules=None)),
    'rule_text': edited(lambda d: d.update(rules=['x'])), 'rule_null': edited(lambda d: d.update(rules=[None])),
    'same_rule': edited(lambda d: d['rules'].append(d['rules'][0])),
    'control_character': edited(lambda d: d.update(name='a\nerror: b')),
    'lone_surrogate': '{"schema": 1, "name": "\\ud800"}', 'zone': edited(lambda d: d.update(timezone='Mars/Base')),
    'long_key': edited(lambda d: d.update({'x\n' * 500: 1})), 'deep': '[' * 5000 + ']' * 5000}


# ---- command line --------------------------------------------------------------------------------
class CommandLineTests(FileCase):
    PASS, FAIL = ('--preset', 'suburban-quiet-hours'), ('--preset', 'fail-play-cap-exceeded')
    NIGHT = ('--at', '2026-07-11T22:30:00-04:00')

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = ss.main([str(part) for part in argv])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def report(self, *argv, code=0):
        found, out, err = self.run_main(*argv, '--json')
        self.assertEqual((found, err), (code, ''))
        return json.loads(out)

    @staticmethod
    def module(*argv, **options):
        options = {'capture_output': True, **options}
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.scene_scheduler', *argv], cwd=ROOT, text=True,
                              timeout=60, **options)

    def test_list_presets(self):
        code, out, _ = self.run_main('--list-presets')
        self.assertEqual(code, 0)
        for name, verdict in VERDICTS.items():
            self.assertRegex(out, rf'(?m)^  {verdict}  {name} ')

    def test_list_presets_json(self):
        self.assertEqual(self.report('--list-presets'), ss.list_presets())

    def test_json_is_the_decision(self):
        plan = ss.get_preset('suburban-quiet-hours')
        self.assertEqual(self.report(*self.PASS, *self.NIGHT),
                         ss.evaluate_policy(plan, '2026-07-11T22:30:00-04:00').to_dict())

    def test_json_fields(self):
        found = self.report(*self.PASS, *self.NIGHT)
        self.assertEqual(set(found), {
            'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'policy_name', 'at', 'day', 'hhmm',
            'context', 'winning_scene_id', 'winning_rule_id', 'winning_tier', 'safety_envelope', 'actions', 'verdict', 'findings',
            'rule_evaluations', 'bound_sources', 'safety_note'})
        self.assertEqual(set(found['safety_envelope']), {
            'effective_limiter_dbfs', 'effective_bass_cut_db', 'bass_shelf_hz', 'effective_max_volume_pct',
            'effective_play_cap_min', 'remaining_play_cap_min', 'effective_auto_idle_mute_min', 'muted',
            'playback_allowed'})
        self.assertEqual(set(found['bound_sources']),
                         {'limiter', 'bass_cut', 'max_volume', 'play_cap', 'auto_idle_mute'})
        self.assertEqual((found['applied'], found['live_sound_changed']), (False, False))

    def test_json_is_stable(self):
        self.assertEqual(self.run_main(*self.PASS, *self.NIGHT, '--json'),
                         self.run_main(*self.PASS, *self.NIGHT, '--json'))

    def test_text(self):
        code, out, err = self.run_main(*self.PASS, *self.NIGHT, '--door-open')
        self.assertEqual((code, err), (0, ''))
        for part in ('Scene schedule: PASS', 'late_night', 'limiter -6 dBFS', 'DOOR_OPEN_SPILL_GUARD', 'Set by:',
                     '* quiet_hours:night', '[PASS]', 'Read-only'):
            self.assertIn(part, out)

    def test_all(self):
        code, out, _ = self.run_main('--all', *self.NIGHT)
        self.assertEqual((code, out.count('Scene schedule: ')), (1, len(VERDICTS)))
        for name, verdict in VERDICTS.items():
            self.assertRegex(out, rf'(?m)^  {verdict}  {name}$')

    def test_all_json(self):
        found = self.report('--all', *self.NIGHT, code=1)
        self.assertEqual({item['policy_name']: item['verdict'] for item in found['reports']}, VERDICTS)
        self.assertEqual((found['verdict'], found['ok']), ('FAIL', False))

    def test_all_simulated(self):
        found = self.report('--all', '--simulate', '24h', code=1)
        self.assertEqual({item['kind'] for item in found['reports']}, {'scene_schedule_simulation'})

    def test_simulate(self):
        for span, minutes in ss.SPANS.items():
            found = self.report(*self.PASS, '--simulate', span)
            self.assertEqual((found['span'], found['summary']['total_min']), (span, minutes))

    def test_simulate_text(self):
        code, out, _ = self.run_main(*self.PASS, '--simulate', '24h', *self.NIGHT)
        self.assertEqual(code, 0)
        self.assertIn('Timeline:', out)
        self.assertIn('sat 22:30', out)

    def test_simulate_with_signals(self):
        found = self.report(*self.PASS, '--simulate', '24h', '--door-open')
        self.assertTrue(all('DOOR_OPEN_SPILL_GUARD' in item['actions'] for item in found['segments']))

    def test_signals(self):
        found = self.report(*self.PASS, '--door-open', '--ambient-db', '51.5', '--source', 'airplay', '--elapsed-min',
                            '12', '--idle-min', '3', '--emergency-override')
        self.assertEqual(found['context'], {'garage_door_open': True, 'ambient_noise_db': 51.5,
                                            'active_source': 'airplay', 'session_elapsed_min': 12.0,
                                            'idle_minutes': 3.0, 'emergency_override': True})
        self.assertEqual(found['winning_tier'], 'emergency_override')

    def test_elapsed(self):
        for minutes, stopped in (('239.9', False), ('240', True), ('250', True)):
            found = self.report(*self.PASS, '--elapsed-min', minutes)
            self.assertEqual('AUTO_STOP_PLAY_CAP' in found['actions'], stopped)

    def test_idle(self):
        for minutes, muted in (('29.9', False), ('30', True)):
            self.assertEqual(self.report(*self.PASS, '--idle-min', minutes)['safety_envelope']['muted'], muted)

    def test_emit_yaml(self):
        code, out, err = self.run_main(*self.PASS, *self.NIGHT, '--emit-yaml')
        self.assertEqual((code, err), (0, ''))
        found = read_yaml(out)
        self.assertEqual(found['filters']['scene_bass_trim']['parameters']['gain'], -6.0)
        self.assertEqual(found['filters']['scene_limiter']['parameters']['clip_limit'], -6.0)
        self.assertTrue(ss.assert_cut_only(found))

    def test_emit_yaml_keeps_the_verdict(self):
        code, out, _ = self.run_main(*self.FAIL, '--emit-yaml')
        self.assertEqual(code, 1)
        self.assertIn('# verdict: FAIL', out)
        self.assertLessEqual(read_yaml(out)['filters']['scene_limiter']['parameters']['clip_limit'], -0.1)

    def test_emit_yaml_in_json(self):
        found = self.report(*self.PASS, *self.NIGHT, '--emit-yaml')
        self.assertEqual(found['camilladsp_yaml'], self.run_main(*self.PASS, *self.NIGHT, '--emit-yaml')[1])

    def test_policy_file(self):
        path = self.file(json.dumps(FULL))
        self.assertEqual(self.report('--policy', path, '--at', at('sat', '03:00'))['winning_scene_id'], 'late_night')

    def test_policy_text_is_no_path(self):
        self.assertIn('cannot be read', self.bad('--policy', json.dumps(FULL)))

    def test_save_policy(self):
        path = self.dir / 'saved.json'
        self.assertEqual(self.run_main(*self.PASS, '--save-policy', path)[0], 0)
        self.assertEqual(ss.load_policy_json(path), ss.get_preset('suburban-quiet-hours'))
        copy = self.dir / 'copy.json'
        self.assertEqual(self.run_main('--policy', path, '--save-policy', copy)[0], 0)
        self.assertEqual(path.read_bytes(), copy.read_bytes())

    def test_save_a_failing_policy(self):
        path = self.dir / 'saved.json'
        self.assertEqual(self.run_main(*self.FAIL, '--save-policy', path)[0], 1)
        self.assertEqual(self.run_main('--policy', path)[0], 1)

    def test_wrong_arguments_save_nothing(self):
        path = self.dir / 'saved.json'
        self.bad(*self.PASS, '--save-policy', path, '--at', 'never')
        self.assertFalse(path.exists())

    def test_save_into_nowhere(self):
        self.assertIn('save:', self.bad(*self.PASS, '--save-policy', self.dir / 'no' / 'x.json'))

    def test_exclusive_modes(self):
        for argv in ((), ('--all', *self.PASS), ('--all', '--list-presets'), (*self.PASS, '--policy', 'x'),
                     ('--all', '--save-policy', 'x'), ('--list-presets', '--save-policy', 'x'),
                     ('--all', '--emit-yaml'), (*self.PASS, '--simulate', '24h', '--emit-yaml')):
            with self.subTest(argv=argv):
                self.bad(*argv)

    def test_wrong_arguments(self):
        for argv in (('--simulate', '48h'), ('--source', 'radio'), ('--ambient-db', 'loud'), ('--ambient-db', 'nan'),
                     ('--elapsed-min', '-1'), ('--elapsed-min', 'inf'), ('--idle-min', 'nan'), ('--idle-min',),
                     ('--at', 'yesterday'), ('--at', 'a\nb'), ('--at', '2026-07-11'), ('--door',), ('two\nlines',)):
            with self.subTest(argv=argv):
                self.bad(*self.PASS, *argv)

    def test_unknown_preset(self):
        self.assertIn('preset:', self.bad('--preset', 'unknown'))

    def test_an_error_with_json(self):
        code, out, err = self.run_main('--preset', 'unknown', '--json')
        self.assertEqual((code, set(json.loads(out)), err.count('\n')), (2, {'code', 'message'}, 1))

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)

    def test_as_a_module(self):
        for argv, code in ((self.PASS, 0), (('--preset', 'tight-suburban-warn'), 0), (self.FAIL, 1)):
            done = self.module(*argv, '--json')
            self.assertEqual((done.returncode, done.stderr), (code, ''))
            self.assertEqual(json.loads(done.stdout)['verdict'], VERDICTS[argv[1]])

    def test_deep_json_as_a_module(self):
        done = self.module('--policy', str(self.file('[' * 100000 + ']' * 100000)))
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: policy: is nested deeper'))

    def test_a_reader_that_left(self):
        for argv, code in ((self.PASS, 0), ((*self.PASS, '--json'), 0), (self.FAIL, 1), ((*self.FAIL, '--json'), 1),
                           (('--all', '--simulate', '7d'), 1), ((*self.FAIL, '--emit-yaml'), 1),
                           (('--list-presets',), 0), (('--help',), 0)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = self.module(*argv, capture_output=False, stdout=write, stderr=subprocess.PIPE)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (code, ''), argv)

    def test_an_error_nobody_reads(self):
        for argv in (('--preset', 'unknown'), ('--nonsense',)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = self.module(*argv, capture_output=False, stdout=subprocess.PIPE, stderr=write)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stdout), (2, ''), argv)

    def test_a_name_the_terminal_cannot_show(self):
        path = self.file(json.dumps({**ss.get_preset(self.PASS[1]).to_dict(), 'name': 'caf\u00e9'}))
        out = io.TextIOWrapper(io.BytesIO(), 'ascii')
        with mock.patch.object(ss.sys, 'stdout', out):
            self.assertEqual(ss.main(['--policy', str(path), '--at', NOON]), 0)
        self.assertIn(b'(caf\\xe9)', out.buffer.getvalue())

    def test_a_closed_stdout(self):
        for argv, code in ((self.PASS, 0), (self.FAIL, 1)):
            with mock.patch.object(ss.sys, 'stdout', None):
                self.assertEqual(ss.main(list(argv)), code)

    def test_broken_pipe_while_printing(self):
        def broken(*_, file=None, **__):
            if file is None:                    # and not for the error on stderr
                raise BrokenPipeError

        for argv, code in ((self.PASS, 0), (self.FAIL, 1), (('--preset', 'unknown', '--json'), 2)):
            with open(os.devnull, 'w') as target, mock.patch.object(ss.sys, 'stdout', target), \
                    mock.patch.object(ss, 'print', broken, create=True):
                self.assertEqual(ss.main(list(argv)), code)


def _add_malformed_tests():
    for name, text in MALFORMED.items():
        def loading(self, text=text):
            self.refuses(ss.load_policy_json, text)

        def command(self, text=text):
            self.assertLess(len(self.bad('--policy', self.file(text))), 300)
        setattr(PolicyFileTests, f'test_malformed_{name}', loading)
        setattr(CommandLineTests, f'test_malformed_{name}', command)
    for name, data in {'latin1': b'{"schema": 1, "name": "\xe9"}', 'nothing': b'', 'null': b'null', 'number': b'3',
                       'binary': bytes(range(256)), 'bom': b'\xef\xbb\xbf{}'}.items():
        def raw(self, data=data):
            self.bad('--policy', self.file(data))
        setattr(CommandLineTests, f'test_raw_{name}', raw)


# ---- the module itself ---------------------------------------------------------------------------
class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library_and_this_package(self):
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                self.assertLessEqual({alias.name for alias in node.names}, sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                self.assertIn(node.module, sys.stdlib_module_names)

    def test_reads_no_environment(self):
        used = {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)}
        self.assertFalse(used & {'environ', 'environb', 'getenv', 'system', 'popen'})

    def test_limits_of_the_repository(self):
        self.assertEqual((ss.PLAY_CAP_MAX_MIN, ss.LIMITER_MIN_DBFS, ss.LIMITER_MAX_DBFS), (240, -12.0, -0.1))
        self.assertEqual(ss.PLAY_CAP_MAX_MIN, listening_scenes.MAX_DURATION_MINUTES)
        self.assertEqual(ss.VOLUME_PCT, listening_scenes.VOLUME_CEILING)
        self.assertIs(ss.CANONICAL_SOURCES, source_routing.CANONICAL_SOURCES)
        self.assertEqual(ss.BUILTIN_IDS, {'reference', 'late_night', 'speech_podcast', 'garage_party',
                                          'background_ambient'})
        self.assertLessEqual({*ss.HIGH_SPL_SCENES, ss.EMERGENCY_SCENE}, ss.BUILTIN_IDS)

    def test_the_presets_use_built_in_scenes(self):
        for plan in ss.PRESETS.values():
            self.assertLessEqual({plan.default_scene_id, *(item.scene_id for item in (*plan.rules, *plan.quiet_hours))},
                                 ss.BUILTIN_IDS)

    def test_no_host_values(self):
        # The parts are joined here so that this file does not hold them itself.
        named = [''.join(parts) for parts in (('za', 'ch'), ('garage-', 'server'), ('D72E', '24B7'), ('enp', '2s0'),
                                              ('02:ad', ':ed'), ('192.', '168.'), ('/Us', 'ers/'), ('/ho', 'me/'))]
        shape = re.compile(r'\b\d{1,3}(\.\d{1,3}){3}\b|\.ts\.net|\.local\b|\bhw:|:/' + '/')
        for text in (self.TEXT, Path(__file__).read_text(encoding='utf-8').replace(r'\.ts\.net|\.local\b|\bhw:', ''),
                     json.dumps(ss.list_presets())):
            for value in named:
                self.assertNotIn(value.lower(), text.lower())
            self.assertIsNone(shape.search(text))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)


_add_window_tests()
_add_validation_tests()
_add_type_tests()
_add_preset_tests()
_add_malformed_tests()


if __name__ == '__main__':
    unittest.main()
