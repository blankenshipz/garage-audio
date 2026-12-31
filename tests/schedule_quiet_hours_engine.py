"""Weekly schedule, quiet hours, door interlock and play cap engine. Synthetic: no audio device, network or host."""
import copy
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import schedule_quiet_hours_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.schedule_quiet_hours_engine'
GUIDE = ROOT / 'docs/schedule-quiet-hours-engine.md'
UNSAFE = ('unsafe_play_cap_300min', 'unsafe_positive_evening_boost')
EVENING = 'evening_door_open_interlock_active'
Error = engine.ScheduleEngineError


def slot(name='a', days='mon..sun', start='00:00', end='24:00', allowed=True, **values):
    return {'name': name, 'days': days, 'start_hhmm': start, 'end_hhmm': end, 'playback_allowed': allowed, **values}


def week(*slots, **values):
    return {'slots': list(slots), **values}


def ask(day='mon', time='12:00', door=False, elapsed=0.0):
    return {'day': day, 'time': time, 'door_open': door, 'elapsed_play_minutes': elapsed}


def cli(*args, stdin=None):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, input=stdin, text=True,
                          capture_output=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


class Base(unittest.TestCase):
    def refused(self, schedule, text='', code=None):
        with self.assertRaises(Error) as caught:
            engine.report(schedule)
        self.assertIn(text, str(caught.exception))
        if code:
            self.assertEqual(caught.exception.code, code)


class Days(Base):
    def test_weekday_range(self):
        self.assertEqual(engine.parse_days('mon..fri'), ['mon', 'tue', 'wed', 'thu', 'fri'])

    def test_weekend_range(self):
        self.assertEqual(engine.parse_days('sat..sun'), ['sat', 'sun'])

    def test_range_over_the_week_boundary(self):
        self.assertEqual(engine.parse_days('sun..tue'), ['mon', 'tue', 'sun'])

    def test_range_of_one_day(self):
        self.assertEqual(engine.parse_days('wed..wed'), ['wed'])

    def test_list_is_put_in_order(self):
        self.assertEqual(engine.parse_days(['sun', 'mon']), ['mon', 'sun'])

    def test_range_and_list_give_the_same_audit(self):
        self.assertEqual(engine.audit(week(slot(days='sat..sun'))), engine.audit(week(slot(days=['sat', 'sun']))))

    def test_invalid_days(self):
        for days in ('mon', 'Mon..fri', 'mon..xyz', 'mon-fri', 'mon..', '..', '', [], ['funday'], ['mon', 'mon'],
                     [1], [True], None, 5, {'mon': 1}):
            with self.subTest(days=days):
                self.refused(week(slot(days=days)), 'days', 'invalid_day')


class Times(Base):
    def test_valid(self):
        self.assertEqual([engine.parse_hhmm(text) for text in ('00:00', '07:05', '23:59')], [0, 425, 1439])

    def test_invalid_start(self):
        for text in ('24:30', '7:00', '22:60', 'abc', '24:00', '', '07:00 ', '07:00\n', '-1:00', '٠٧:٠٠', 700, None):
            with self.subTest(text=text):
                self.refused(week(slot(start=text)), 'start_hhmm', 'invalid_time')

    def test_invalid_end(self):
        for text in ('24:01', '24:30', '7:00', '22:60', 'abc', None):
            with self.subTest(text=text):
                self.refused(week(slot(end=text)), 'end_hhmm', 'invalid_time')

    def test_slot_length(self):
        for start, end, minutes in (('07:00', '08:30', 90), ('22:00', '07:00', 540), ('22:00', '24:00', 120),
                                    ('22:00', '00:00', 120), ('06:00', '06:00', 1440), ('00:00', '24:00', 1440)):
            with self.subTest(start=start, end=end):
                self.assertEqual(engine.slot_minutes(slot(start=start, end=end)), minutes)


class Audit(Base):
    def test_full_week(self):
        result = engine.audit(week(slot()))
        self.assertEqual(result['minutes_per_week'], 10080)
        self.assertEqual((result['covered_minutes'], result['overlap_minutes'], result['gap_minutes']), (10080, 0, 0))
        self.assertEqual((result['status'], result['overlaps'], result['gaps']), ('OK', [], []))

    def test_equal_start_and_end_every_day_is_a_full_week(self):
        self.assertEqual(engine.audit(week(slot(start='06:00', end='06:00')))['status'], 'OK')

    def test_equal_start_and_end_on_one_day(self):
        result = engine.audit(week(slot(days=['sun'], start='06:00', end='06:00')))
        self.assertEqual(result['covered_minutes'], 1440)
        self.assertEqual(result['gaps'][0]['range'], 'mon 06:00-sun 06:00')

    def test_one_minute(self):
        result = engine.audit(week(slot(days=['wed'], start='12:00', end='12:01')))
        self.assertEqual((result['covered_minutes'], result['gap_minutes']), (1, 10079))
        self.assertEqual(result['status'], 'WARNING')

    def test_one_minute_gap(self):
        result = engine.audit(week(slot(start='00:01')))
        self.assertEqual(result['gap_minutes'], 7)
        self.assertEqual(result['gaps'][0], {'code': 'UNCOVERED_GAP', 'range': 'mon 00:00-mon 00:01', 'minutes': 1})

    def test_adjacent_slots_do_not_overlap(self):
        result = engine.audit(week(slot('a', end='12:00'), slot('b', start='12:00')))
        self.assertEqual((result['status'], result['overlap_minutes']), ('OK', 0))

    def test_adjacent_across_midnight_and_week(self):
        result = engine.audit(week(slot('day', start='07:00', end='22:00'), slot('night', start='22:00', end='07:00')))
        self.assertEqual((result['status'], result['covered_minutes']), ('OK', 10080))

    def test_partial_overlap(self):
        result = engine.audit(week(slot('a', ['tue'], '10:00', '12:00'), slot('b', ['tue'], '11:30', '13:00')))
        self.assertEqual((result['overlap_minutes'], result['covered_minutes']), (30, 180))
        self.assertEqual(result['overlaps'][0]['code'], 'OVERLAP_CONFLICT')
        self.assertEqual(result['overlaps'][0]['slots'], ['a', 'b'])
        self.assertEqual(result['overlaps'][0]['ranges'], ['tue 11:30-tue 12:00'])

    def test_one_minute_overlap(self):
        result = engine.audit(week(slot('a', ['tue'], '10:00', '12:01'), slot('b', ['tue'], '12:00', '13:00')))
        self.assertEqual(result['overlap_minutes'], 1)

    def test_contained_overlap(self):
        self.assertEqual(engine.audit(week(slot(), slot('b', ['wed'], '10:00', '11:00')))['overlap_minutes'], 60)

    def test_three_slots_count_a_minute_once(self):
        result = engine.audit(week(slot('a'), slot('b', ['wed'], '10:00', '12:00'),
                                   slot('c', ['wed'], '11:00', '13:00')))
        self.assertEqual(result['overlap_minutes'], 180)
        self.assertEqual([item['slots'] for item in result['overlaps']], [['a', 'b'], ['a', 'b', 'c'], ['a', 'c']])

    def test_overlap_from_the_night_before(self):
        result = engine.audit(week(slot('night', ['fri'], '22:00', '07:00'), slot('early', ['sat'], '06:00', '09:00')))
        self.assertEqual(result['overlaps'][0]['ranges'], ['sat 06:00-sat 07:00'])

    def test_overlap_over_the_week_boundary_is_one_range(self):
        result = engine.audit(week(slot('a', ['sun'], '22:00', '02:00'), slot('b', ['sun'], '23:00', '03:00')))
        self.assertEqual(result['overlaps'][0]['ranges'], ['sun 23:00-mon 02:00'])
        self.assertEqual(result['overlap_minutes'], 180)

    def test_gap_over_the_week_boundary_is_one_range(self):
        result = engine.audit(week(slot(days='tue..sat')))
        self.assertEqual(result['gaps'], [{'code': 'UNCOVERED_GAP', 'range': 'sun 00:00-mon 24:00', 'minutes': 2880}])

    def test_overlap_of_the_whole_week(self):
        result = engine.audit(week(slot('a'), slot('b')))
        self.assertEqual(result['overlap_minutes'], 10080)
        self.assertEqual(result['overlaps'][0]['ranges'], ['mon 00:00-sun 24:00'])

    def test_covered_and_gap_add_up(self):
        for name in engine.SAFE_PRESETS:
            result = engine.audit(engine.get_preset(name))
            self.assertEqual(result['covered_minutes'] + result['gap_minutes'], 10080)

    def test_reported_winner_is_the_resolved_one(self):
        schedule = week(slot('quiet_open', master_trim_db=-2.0, door_open_extra_trim_db=-20.0),
                        slot('quiet_closed', master_trim_db=-6.0))
        item = engine.audit(schedule)['overlaps'][0]
        self.assertEqual((item['winner_door_closed'], item['winner_door_open']), ('quiet_closed', 'quiet_open'))
        for door, name in ((False, 'quiet_closed'), (True, 'quiet_open')):
            self.assertEqual(engine.resolve(schedule, ask(door=door))['slot'], name)

    def test_audit_and_resolve_agree_on_coverage(self):
        schedule = week(slot('night', ['fri', 'sun'], '21:30', '02:15'), slot('day', 'tue..thu', '08:00', '00:00'))
        checked = engine.validate_schedule(schedule)['slots']
        timeline = engine._timeline(checked)
        for minute in range(0, engine.WEEK_MINUTES, 15):
            covered = tuple(i for i, item in enumerate(checked) if engine._covers(item, minute))
            self.assertEqual(covered, timeline[minute], minute)


class Overnight(Base):
    NIGHT = slot('night', ['fri'], '22:00', '07:00', False)

    def active(self, item, day, time):
        return engine.resolve(week(item), ask(day, time))['slot'] is not None

    def test_across_midnight(self):
        for day, time, expected in (('fri', '21:59', False), ('fri', '22:00', True), ('fri', '23:59', True),
                                    ('sat', '00:00', True), ('sat', '06:59', True), ('sat', '07:00', False)):
            with self.subTest(day=day, time=time):
                self.assertIs(self.active(self.NIGHT, day, time), expected)

    def test_does_not_cover_its_own_morning(self):
        self.assertFalse(self.active(self.NIGHT, 'fri', '03:00'))

    def test_sunday_into_monday(self):
        item = {**self.NIGHT, 'days': ['sun']}
        for day, time, expected in (('sun', '22:00', True), ('mon', '00:00', True), ('mon', '06:59', True),
                                    ('mon', '07:00', False), ('sun', '03:00', False)):
            with self.subTest(day=day, time=time):
                self.assertIs(self.active(item, day, time), expected)

    def test_sunday_minutes(self):
        result = engine.audit(week({**self.NIGHT, 'days': ['sun']}))
        self.assertEqual((result['covered_minutes'], result['gaps'][0]['range']), (540, 'mon 07:00-sun 22:00'))

    def test_every_night(self):
        self.assertEqual(engine.audit(week({**self.NIGHT, 'days': 'mon..sun'}))['covered_minutes'], 7 * 540)


class Resolve(Base):
    def test_end_belongs_to_the_next_slot(self):
        schedule = week(slot('a', end='12:00'), slot('b', start='12:00'))
        self.assertEqual(engine.resolve(schedule, ask(time='11:59'))['slot'], 'a')
        self.assertEqual(engine.resolve(schedule, ask(time='12:00'))['slot'], 'b')

    def test_settings_are_reported(self):
        policy = engine.resolve(week(slot(master_trim_db=-3, bass_shelf_cut_db=-2, bass_shelf_q=0.5, limiter_dbfs=-4,
                                          play_cap_minutes=90, neighbor_limit_dba=50)), ask())
        self.assertEqual([policy[name] for name in engine.SETTINGS], [-3, -2, 0.5, -4, 90, 0, 50])

    def test_defaults(self):
        policy = engine.resolve(week(slot()), ask())
        self.assertEqual([policy[name] for name in engine.SETTINGS], [0, 0, 0.7071, -1, 240, 0, None])

    def test_gap(self):
        policy = engine.resolve(week(slot(days=['tue'])), ask())
        self.assertEqual((policy['slot'], policy['playback_allowed'], policy['stop_reason']),
                         (None, False, 'NO_SCHEDULE_COVERAGE'))
        self.assertEqual(policy['remaining_play_minutes'], 0.0)
        self.assertIsNone(engine.dsp_config(policy))

    def test_gap_comes_before_the_cap(self):
        self.assertEqual(engine.resolve(week(slot(days=['tue'])), ask(elapsed=999))['stop_reason'],
                         'NO_SCHEDULE_COVERAGE')

    def test_blocked_wins_an_overlap(self):
        policy = engine.resolve(week(slot('loud', master_trim_db=-20), slot('quiet', allowed=False)), ask())
        self.assertEqual((policy['slot'], policy['matching_slots']), ('quiet', ['loud', 'quiet']))

    def test_lowest_trim_wins_an_overlap(self):
        self.assertEqual(engine.resolve(week(slot('a', limiter_dbfs=-9), slot('b', master_trim_db=-1)), ask())['slot'],
                         'b')

    def test_lowest_limiter_breaks_a_tie(self):
        self.assertEqual(engine.resolve(week(slot('a'), slot('b', limiter_dbfs=-2)), ask())['slot'], 'b')

    def test_shortest_cap_breaks_a_tie(self):
        self.assertEqual(engine.resolve(week(slot('a'), slot('b', play_cap_minutes=60)), ask())['slot'], 'b')

    def test_order_of_slots_does_not_matter(self):
        slots = [slot('b'), slot('a')]
        for order in (slots, slots[::-1]):
            self.assertEqual(engine.resolve(week(*order), ask())['slot'], 'a')

    def test_query_of_the_schedule(self):
        self.assertEqual(engine.resolve(week(slot(), query=ask('sat')))['query']['day'], 'sat')

    def test_a_query_is_needed(self):
        with self.assertRaises(Error):
            engine.resolve(week(slot()))


class Door(Base):
    SLOT = slot(master_trim_db=-4.0, door_open_extra_trim_db=-6.0)

    def test_open_door_stacks(self):
        policy = engine.resolve(week(self.SLOT), ask(door=True))
        self.assertEqual((policy['door_extra_applied_db'], policy['effective_master_trim_db']), (-6.0, -10.0))

    def test_closed_door_adds_nothing(self):
        policy = engine.resolve(week(self.SLOT), ask())
        self.assertEqual((policy['door_extra_applied_db'], policy['effective_master_trim_db']), (0.0, -4.0))

    def test_never_above_the_master_trim(self):
        for master in (0.0, -0.1, -1.2345674, -60.0):
            for extra in (0.0, -1e-9, -0.1, -60.0):
                policy = engine.resolve(week(slot(master_trim_db=master, door_open_extra_trim_db=extra)),
                                        ask(door=True))
                self.assertLessEqual(policy['effective_master_trim_db'], master)

    def test_sum_without_float_noise(self):
        policy = engine.resolve(week(slot(master_trim_db=-0.1, door_open_extra_trim_db=-0.2)), ask(door=True))
        self.assertEqual(policy['effective_master_trim_db'], -0.3)

    def test_quiet_hours_stay_blocked(self):
        for door in (True, False):
            policy = engine.resolve(week(slot(allowed=False)), ask(door=door))
            self.assertEqual((policy['playback_allowed'], policy['stop_reason']), (False, 'QUIET_HOURS_BLOCKED'))

    def test_door_trim_reaches_the_configuration(self):
        made = engine.dsp_config(engine.resolve(week(self.SLOT), ask(door=True)))
        self.assertEqual(made['config']['filters']['master_trim']['parameters']['gain'], -10.0)


class PlayCap(Base):
    def cap(self, elapsed, minutes=240):
        policy = engine.resolve(week(slot(play_cap_minutes=minutes)), ask(elapsed=elapsed))
        return policy['playback_allowed'], policy['stop_reason'], policy['remaining_play_minutes']

    def test_start(self):
        self.assertEqual(self.cap(0), (True, None, 240.0))

    def test_fraction(self):
        self.assertEqual(self.cap(239.5), (True, None, 0.5))

    def test_at_the_cap(self):
        self.assertEqual(self.cap(240), (False, 'PLAY_CAP_REACHED', 0.0))

    def test_above_the_cap(self):
        self.assertEqual(self.cap(300.25), (False, 'PLAY_CAP_REACHED', 0.0))

    def test_shorter_cap_of_a_slot(self):
        self.assertEqual(self.cap(89.75, 90), (True, None, 0.25))
        self.assertEqual(self.cap(90, 90), (False, 'PLAY_CAP_REACHED', 0.0))

    def test_quiet_hours_come_before_the_cap(self):
        policy = engine.resolve(week(slot(allowed=False)), ask(elapsed=500))
        self.assertEqual(policy['stop_reason'], 'QUIET_HOURS_BLOCKED')

    def test_cap_limits(self):
        self.assertEqual(self.cap(0, 0.5), (True, None, 0.5))
        for minutes in (240.0001, 241, 300, 0, -1):
            with self.subTest(minutes=minutes):
                self.refused(week(slot(play_cap_minutes=minutes)), 'play_cap_minutes', 'unsafe_value')

    def test_no_override(self):
        self.refused(week(slot(), allow_play_cap_override=True), 'cannot be overridden', 'play_cap_override')
        self.refused(week(slot(allow_play_cap_override=True)), 'cannot be overridden', 'play_cap_override')

    def test_override_false_is_accepted(self):
        engine.report(week(slot(allow_play_cap_override=False), allow_play_cap_override=False))

    def test_override_must_be_a_bool(self):
        for value in (1, 'yes', None):
            self.refused(week(slot(), allow_play_cap_override=value), 'allow_play_cap_override')


class Refusals(Base):
    def test_positive_gains(self):
        for field in ('master_trim_db', 'bass_shelf_cut_db', 'door_open_extra_trim_db'):
            for value in (0.001, 3, 6.0):
                with self.subTest(field=field, value=value):
                    self.refused(week(slot(**{field: value})), field, 'unsafe_value')

    def test_shelf_q(self):
        for value in (0.7072, 1, 0, -0.5):
            self.refused(week(slot(bass_shelf_q=value)), 'bass_shelf_q', 'unsafe_value')

    def test_limiter(self):
        for value in (0, -0.09, 1, -12.01, -20):
            self.refused(week(slot(limiter_dbfs=value)), 'limiter_dbfs', 'unsafe_value')

    def test_limits_are_inclusive(self):
        for values in ({'bass_shelf_q': 0.7071}, {'limiter_dbfs': -12.0}, {'limiter_dbfs': -0.1},
                       {'play_cap_minutes': 240}):
            engine.report(week(slot(**values)))

    def test_neighbor_limit(self):
        for value in (0, -5, 141):
            self.refused(week(slot(neighbor_limit_dba=value)), 'neighbor_limit_dba', 'unsafe_value')

    def test_not_a_number(self):
        for field in engine.SETTINGS:
            for value in (math.nan, math.inf, -math.inf, True, False, '-1', [], 10 ** 400):
                with self.subTest(field=field, value=type(value)):
                    self.refused(week(slot(**{field: value})), field)

    def test_elapsed(self):
        for value in (-0.1, -5, math.nan, math.inf, True, '5', None):
            with self.subTest(value=value):
                self.refused(week(slot(), query=ask(elapsed=value)), 'elapsed_play_minutes')

    def test_query(self):
        for query in (ask(day='monday'), ask(day=None), ask(time='25:00'), ask(time='24:00'), ask(door=1),
                      {'day': 'mon'}, {'time': '10:00'}, {}, [], {**ask(), 'x': 1}):
            with self.subTest(query=query):
                self.refused(week(slot(), query=query), 'query')

    def test_playback_allowed_must_be_a_bool(self):
        for value in (1, 0, 'true', None):
            self.refused(week(slot(allowed=value)), 'playback_allowed')

    def test_duplicate_names(self):
        self.refused(week(slot('a'), slot('a')), 'twice', 'duplicate_name')

    def test_names(self):
        for name in ('', ' ', 'a\nb', 'x' * 81, 5, None):
            self.refused(week(slot(name)), 'name')

    def test_slot_lists(self):
        for slots in ([], None, {}, 'x', [slot(str(index)) for index in range(65)]):
            self.refused({'slots': slots}, 'slots')
        self.refused({}, 'slots')

    def test_required_fields(self):
        for field in engine.REQUIRED:
            item = slot()
            del item[field]
            self.refused(week(item), field)

    def test_unknown_fields(self):
        self.refused(week(slot(gain_db=-3)), 'unknown field')
        self.refused(week(slot(), volume=1), 'unknown field')
        self.refused(week('x'), 'must be an object')
        self.refused([], 'must be an object')

    def test_second_slot_is_checked_too(self):
        self.refused(week(slot('a'), slot('b', master_trim_db=1)), 'slots[1].master_trim_db')


class Dsp(Base):
    def lint(self, made):
        lint = lint_dsp_config(made['config'])
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
        self.assertEqual(made['config']['pipeline'][-1]['names'][-1], 'output_limiter')

    def test_every_safe_preset(self):
        for name in engine.SAFE_PRESETS:
            with self.subTest(name=name):
                made = engine.report(engine.get_preset(name), name)['camilladsp']
                self.lint(made)
                self.assertEqual(made['lint'], {'verdict': 'pass', 'violations': 0, 'warnings': 0})
                for item in made['config']['filters'].values():
                    self.assertLessEqual(item['parameters'].get('gain', 0.0), 0.0)
                    self.assertLessEqual(item['parameters'].get('q', 0.0), 0.7071)

    def test_extremes(self):
        for shelf, q in ((-24.0, 0.7071), (-24.0, 0.1), (-0.01, 0.7071)):
            for limiter in (-12.0, -0.1):
                item = slot(master_trim_db=-60, door_open_extra_trim_db=-60, bass_shelf_cut_db=shelf, bass_shelf_q=q,
                            limiter_dbfs=limiter)
                made = engine.dsp_config(engine.resolve(week(item), ask(door=True)))
                self.lint(made)
                self.assertEqual(made['config']['filters']['output_limiter']['parameters']['clip_limit'], limiter)

    def test_no_cut_leaves_only_the_limiter(self):
        made = engine.dsp_config(engine.resolve(week(slot()), ask()))
        self.assertEqual(list(made['config']['filters']), ['output_limiter'])
        self.lint(made)

    def test_blocked_slot_still_has_a_marked_configuration(self):
        made = engine.dsp_config(engine.resolve(week(slot(allowed=False)), ask()))
        self.assertFalse(made['playback_allowed'])
        self.assertIn('playback_allowed: false (QUIET_HOURS_BLOCKED)', made['yaml'])

    def test_yaml_holds_the_configuration(self):
        made = engine.report(engine.get_preset(EVENING))['camilladsp']
        for line in ('gain: -12.0', 'type: "Lowshelf"', 'q: 0.7', 'gain: -4.0', 'clip_limit: -3.0',
                     'names: ["master_trim", "bass_shelf", "output_limiter"]', 'device: "hw:PLAYBACK_PLACEHOLDER"'):
            self.assertIn(line, made['yaml'])

    def test_slot_name_cannot_leave_the_comment(self):
        made = engine.dsp_config(engine.resolve(week(slot('x"\u00e9 # y')), ask()))
        self.assertEqual(made['yaml'].split('---')[0].count('\n'), 3)


class Presets(Base):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), (*engine.SAFE_PRESETS, *UNSAFE))

    def test_suburban(self):
        result = engine.report(engine.get_preset('suburban_weekday_and_weekend'))
        self.assertEqual((result['audit']['status'], result['audit']['covered_minutes']), ('OK', 10080))
        self.assertTrue(result['resolved']['playback_allowed'])

    def test_evening(self):
        policy = engine.report(engine.get_preset(EVENING))['resolved']
        self.assertEqual((policy['effective_master_trim_db'], policy['remaining_play_minutes']), (-12.0, 135.0))

    def test_late_night(self):
        policy = engine.report(engine.get_preset('late_night_quiet_hours_blocked'))['resolved']
        self.assertEqual((policy['query']['day'], policy['stop_reason']), ('mon', 'QUIET_HOURS_BLOCKED'))

    def test_overlapping(self):
        result = engine.report(engine.get_preset('overlapping_schedule_audit_warning'))['audit']
        self.assertEqual((result['status'], result['overlap_minutes'], result['gap_minutes']), ('WARNING', 600, 480))
        self.assertEqual(result['overlaps'][1]['ranges'], ['fri 22:00-sat 02:00', 'sat 22:00-sun 02:00'])

    def test_unsafe(self):
        self.refused(engine.get_preset(UNSAFE[0]), 'play_cap_minutes', 'unsafe_value')
        self.refused(engine.get_preset(UNSAFE[1]), 'master_trim_db', 'unsafe_value')

    def test_unknown(self):
        for name in ('nope', '', None, []):
            with self.assertRaises(Error):
                engine.get_preset(name)

    def test_copies(self):
        engine.get_preset(EVENING)['slots'].clear()
        self.assertTrue(engine.PRESETS[EVENING]['slots'])

    def test_deterministic_and_input_unchanged(self):
        schedule = engine.get_preset('overlapping_schedule_audit_warning')
        before = copy.deepcopy(schedule)
        self.assertEqual(json.dumps(engine.report(schedule)), json.dumps(engine.report(schedule)))
        self.assertEqual(schedule, before)

    def test_reported_slots_can_be_used_again(self):
        first = engine.report(engine.get_preset('suburban_weekday_and_weekend'))
        self.assertEqual(engine.report({'slots': first['slots']})['audit'], first['audit'])


class CommandLine(Base):
    def cli_refused(self, *args, stdin=None, code=None):
        status, out, err = cli(*args, '--json', stdin=stdin)
        self.assertEqual((status, err), (2, ''))
        error = json.loads(out)
        self.assertFalse(error['ok'])
        if code:
            self.assertEqual(error['error']['code'], code)

    def test_json_report(self):
        status, out, err = cli('--preset', EVENING, '--json')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(json.loads(out), engine.report(engine.get_preset(EVENING), EVENING))

    def test_warning_and_blocked_are_exit_0(self):
        status, out, _ = cli('--preset', 'overlapping_schedule_audit_warning')
        self.assertEqual(status, 0)
        self.assertIn('Audit: WARNING', out)
        self.assertIn('QUIET_HOURS_BLOCKED', out)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            self.cli_refused('--preset', name, code='unsafe_value')

    def test_error_is_json_on_stderr_without_json(self):
        status, out, err = cli('--preset', UNSAFE[0])
        self.assertEqual((status, out), (2, ''))
        self.assertEqual(json.loads(err)['error']['code'], 'unsafe_value')

    def test_unsafe_input(self):
        for values in ({'play_cap_minutes': 241}, {'master_trim_db': 1}, {'bass_shelf_q': 0.8}, {'limiter_dbfs': 0},
                       {'end_hhmm': '24:30'}, {'days': 'mon..foo'}, {'allow_play_cap_override': True}):
            with self.subTest(values=values):
                self.cli_refused('--input', '-', stdin=json.dumps(week({**slot(), **values})))

    def test_invalid_input(self):
        for text in ('', '[]', '{', '{"slots": NaN}', '{"slots": [], "slots": []}'):
            self.cli_refused('--input', '-', stdin=text, code='invalid_input')

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'week.json')
            path.write_text(json.dumps(week(slot())))
            status, out, _ = cli('--input', str(path), '--day', 'sun', '--time', '23:59', '--json')
        self.assertEqual((status, json.loads(out)['resolved']['slot']), (0, 'a'))

    def test_input_replaces_the_slots_of_a_preset(self):
        status, out, _ = cli('--preset', EVENING, '--input', '-', '--json', stdin=json.dumps(week(slot('mine'))))
        self.assertEqual((status, json.loads(out)['resolved']['slot']), (0, 'mine'))

    def test_query_options(self):
        status, out, _ = cli('--preset', EVENING, '--door-closed', '--elapsed-minutes', '180', '--json')
        policy = json.loads(out)['resolved']
        self.assertEqual((status, policy['effective_master_trim_db'], policy['stop_reason']),
                         (0, -6.0, 'PLAY_CAP_REACHED'))

    def test_refused_queries(self):
        for args in (('--elapsed-minutes', '-5'), ('--elapsed-minutes', 'nan'), ('--elapsed-minutes', 'x'),
                     ('--day', 'funday'), ('--time', '7:00')):
            with self.subTest(args=args):
                self.cli_refused('--preset', EVENING, *args)

    def test_usage(self):
        for args in ((), ('--preset', 'nope'), ('--bogus',), ('--preset', EVENING, '--audit', '--day', 'mon')):
            self.cli_refused(*args)
        self.assertEqual(cli('--preset', EVENING, '--yaml', '--audit')[0], 2)

    def test_audit_only(self):
        status, out, _ = cli('--preset', EVENING, '--audit', '--json')
        result = json.loads(out)
        self.assertEqual((status, result['resolved'], result['camilladsp']), (0, None, None))

    def test_yaml(self):
        status, out, _ = cli('--preset', EVENING, '--yaml')
        self.assertEqual((status, out), (0, engine.report(engine.get_preset(EVENING))['camilladsp']['yaml']))

    def test_yaml_without_a_slot(self):
        status, out, err = cli('--preset', 'overlapping_schedule_audit_warning', '--day', 'sat', '--time', '18:00',
                               '--yaml')
        self.assertEqual((status, out, json.loads(err)['error']['code']), (2, '', 'no_slot'))

    def test_list_presets(self):
        status, out, _ = cli('--list-presets', '--json')
        self.assertEqual((status, [item['name'] for item in json.loads(out)['presets']]), (0, list(engine.PRESETS)))


class Guide(Base):
    def test_examples_show_the_real_output(self):
        text = GUIDE.read_text(encoding='utf-8')
        found = re.findall(r'```sh\npython3 -m ' + re.escape(MODULE) + r' ([^\n]*)\n```\n\n```(?:text|json|yaml)\n'
                           r'(.*?)```\n\nExit code (\d)', text, re.DOTALL)
        self.assertGreaterEqual(len(found), 6)
        for args, shown, code in found:
            with self.subTest(args=args):
                status, out, err = cli(*args.split())
                self.assertEqual(status, int(code))
                for part in shown.split('...\n'):       # trimmed output
                    self.assertIn(part, out + err)


if __name__ == '__main__':
    unittest.main()
