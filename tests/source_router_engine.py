"""The source router: priorities, hysteresis, ducking, exclusive sources, play cap, DAC loss, presets and command line.

Synthetic only: nothing here opens an audio device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/source_router_engine.py.
"""
import ast
import contextlib
import dataclasses
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import source_router_engine as sr

MODULE = ROOT / 'garage_audio/source_router_engine.py'
NAN, INF = math.nan, math.inf
CAP = 14400
MUSIC_KINDS = ('spotify_connect', 'airplay', 'music_assistant', 'vinyl_phono', 'aux_line_in')
CEILINGS = {'measurement_sweep': -12.0, 'speaker_identify': -20.0}
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '-5', 'list': [-5],
               'dict': {}, 'none': None, 'huge': 10 ** 5000}
NOT_BOOLS = {'zero': 0, 'one': 1, 'text': 'true', 'none': None, 'nan': NAN, 'list': [], 'dict': {}}
SOURCE_NUMBERS = ('base_trim_db', 'duck_lower_priority_db', 'signal_threshold_dbfs', 'silence_hold_s',
                  'switch_debounce_s', 'max_level_dbfs')
CONFIG_NUMBERS = ('limiter_ceiling_dbfs', 'sweep_ceiling_dbfs', 'identify_ceiling_dbfs', 'play_cap_minutes',
                  'session_reset_idle_s')
WANTED = {'spotify-vinyl-handoff': ('PASS', 0, []), 'intercom-ducking-music': ('PASS', 0, []),
          'sweep-exclusive-override': ('PASS', 0, []),
          'rapid-source-flapping-warn': ('WARN', 0, ['SOURCE_FLAPPING_WARN']),
          'continuous-handoff-hits-4h-cap': ('WARN', 0, ['PLAY_CAP_STOP']),
          'dac-disconnect-halt-safe': ('FAIL', 1, ['DAC_LOST_TERMINAL_HALT']),
          'positive-duck-or-trim-refused': ('FAIL', 1, ['POSITIVE_GAIN_FORBIDDEN', 'POSITIVE_GAIN_FORBIDDEN']),
          'unsafe-playcap-and-fallback': ('FAIL', 1, ['PLAY_CAP_EXCEEDED', 'UNSAFE_DAC_FALLBACK_FORBIDDEN'])}
# (flaps, ducks, overrides, halts, cap stops, transitions, final state, seconds played, last source)
SUMMARIES = {'spotify-vinyl-handoff': (0, 0, 0, 0, 0, 2, 'PLAYING', 1200, 'vinyl'),
             'intercom-ducking-music': (0, 1, 0, 0, 0, 3, 'PLAYING', 300, 'spotify'),
             'sweep-exclusive-override': (0, 0, 1, 0, 0, 3, 'PLAYING', 120, 'spotify'),
             'rapid-source-flapping-warn': (5, 0, 0, 0, 0, 7, 'PLAYING', 40, 'spotify'),
             'continuous-handoff-hits-4h-cap': (0, 0, 0, 0, 1, 4, 'STOPPED_PLAY_CAP', CAP, None),
             'dac-disconnect-halt-safe': (0, 0, 0, 1, 0, 2, 'HALT_SAFE', 900, None),
             'positive-duck-or-trim-refused': (0, 1, 0, 0, 0, 3, 'PLAYING', 60, 'spotify'),
             'unsafe-playcap-and-fallback': (0, 0, 0, 0, 0, 1, 'PLAYING', 600, 'spotify')}
PATHS = {'spotify-vinyl-handoff': [(0, 'spotify'), (608, 'vinyl')],
         'intercom-ducking-music': [(0, 'spotify'), (120.2, 'door-intercom'), (136.5, 'spotify')],
         'sweep-exclusive-override': [(0, 'spotify'), (60, 'room-sweep'), (90, 'spotify')],
         'rapid-source-flapping-warn': [(0, 'spotify'), (10.5, 'vinyl'), (12.1, 'spotify'), (20.5, 'vinyl'),
                                        (22.1, 'spotify'), (30.5, 'vinyl'), (32.1, 'spotify')],
         'continuous-handoff-hits-4h-cap': [(0, 'spotify'), (4808, 'airplay'), (9608, 'vinyl'), (CAP, None)],
         'dac-disconnect-halt-safe': [(0, 'spotify'), (900, None)],
         'positive-duck-or-trim-refused': [(0, 'spotify'), (30.2, 'door-intercom'), (41.5, 'spotify')],
         'unsafe-playcap-and-fallback': [(0, 'spotify')]}


def source(name, kind='spotify_connect', priority=50, **values):
    return sr.SourceConfig(name, kind, priority, **{'silence_hold_s': 5, 'switch_debounce_s': 0, **values})


A = source('a')
B = source('b', 'airplay', 40)
V = source('v', 'vinyl_phono', 20)
BELL = source('bell', 'intercom_alert', 80, duck_lower_priority_db=-12, silence_hold_s=1)
SWEEP = source('sweep', 'measurement_sweep', 100, silence_hold_s=1)
IDENT = source('ident', 'speaker_identify', 90, silence_hold_s=1)
ALL = (A, B, V, BELL, SWEEP, IDENT)


def change(item, **values):
    return dataclasses.replace(item, **values)


def on(t_s, name, **values):
    return sr.TimelineEvent(t_s, name, active=True, **values)


def off(t_s, name):
    return sr.TimelineEvent(t_s, name, active=False)


def level(t_s, name, dbfs):
    return sr.TimelineEvent(t_s, name, signal_dbfs=dbfs)


def stop(t_s, name=None):
    return sr.TimelineEvent(t_s, name, explicit_stop=True)


def tick(t_s):
    return sr.TimelineEvent(t_s)


def lost(t_s):
    return sr.TimelineEvent(t_s, dac_present=False)


def run(sources, *events, **values):
    return sr.simulate_source_timeline(sr.RouterConfig(tuple(sources), **values), events)


def path(report):
    return [(item.t_s, item.to_source) for item in report.transitions]


def codes(report):
    return [item.code for item in report.findings]


def states(report):
    return [item.state for item in report.transitions]


def reasons(report):
    return [item.reason for item in report.transitions]


class Case(unittest.TestCase):
    def refuses(self, call, start=None):
        with self.assertRaises(sr.SourceRouterError) as caught:
            call()
        self.assertIsInstance(caught.exception, ValueError)
        if start:
            self.assertTrue(caught.exception.message.startswith(start), caught.exception.message)
        return caught.exception


class PriorityTests(Case):
    def test_higher_replaces_lower(self):
        self.assertEqual(path(run((A, V), on(0, 'v'), on(10, 'a'))), [(0, 'v'), (10, 'a')])

    def test_lower_does_not_replace_higher(self):
        self.assertEqual(path(run((A, V), on(0, 'a'), on(10, 'v'), tick(50))), [(0, 'a')])

    def test_order_of_the_config_does_not_beat_priority(self):
        self.assertEqual(run((V, A), on(0, 'v'), on(1, 'a')).summary.active_source_at_end, 'a')

    def test_three_levels_fall_back_in_order(self):
        report = run((V, B, A), on(0, 'v'), on(1, 'b'), on(2, 'a'), stop(3, 'a'), stop(4, 'b'), stop(5, 'v'))
        self.assertEqual(path(report), [(0, 'v'), (1, 'b'), (2, 'a'), (3, 'b'), (4, 'v'), (5, None)])

    def test_tie_keeps_the_one_that_is_heard(self):
        for first, second in ('ab', 'ba'):
            report = run((A, change(B, priority=50)), on(0, first), on(1, second), tick(20))
            self.assertEqual(path(report), [(0, first)])

    def test_tie_without_a_heard_one_goes_by_the_config(self):
        for order in ((B, V), (V, B)):
            items = (A, *(change(item, priority=30) for item in order))
            report = run(items, on(0, 'a'), on(1, 'b'), on(1, 'v'), stop(9, 'a'))
            self.assertEqual(report.summary.active_source_at_end, order[0].id)

    def test_negative_priorities(self):
        report = run((change(A, priority=-1), change(V, priority=-2)), on(0, 'v'), on(1, 'a'))
        self.assertEqual(report.summary.active_source_at_end, 'a')

    def test_measurement_beats_a_higher_number(self):
        report = run((change(A, priority=999), change(SWEEP, priority=1)), on(0, 'a'), on(5, 'sweep'))
        self.assertEqual(states(report), ['PLAYING', 'EXCLUSIVE_OVERRIDE'])

    def test_music_does_not_replace_a_low_measurement(self):
        report = run((change(A, priority=999), change(SWEEP, priority=1)), on(0, 'sweep'), on(5, 'a'), tick(9))
        self.assertEqual(path(report), [(0, 'sweep')])

    def test_sweep_and_identify_by_priority(self):
        report = run(ALL, on(0, 'ident'), on(5, 'sweep'), stop(6, 'sweep'))
        self.assertEqual(path(report), [(0, 'ident'), (5, 'sweep'), (6, 'ident')])
        self.assertEqual(report.summary.exclusive_overrides, 3)

    def test_repeated_events_change_nothing(self):
        self.assertEqual(path(run((A,), *(on(t, 'a') for t in range(10)))), [(0, 'a')])

    def test_reasons_of_a_takeover_and_a_release(self):
        report = run((A, V), on(0, 'v'), on(1, 'a'), stop(2, 'a'), off(3, 'v'), tick(9))
        self.assertEqual(reasons(report), ['SOURCE_START', 'PRIORITY_TAKEOVER', 'EXPLICIT_STOP',
                                           'SILENCE_HOLD_EXPIRED'])

    def test_no_events(self):
        report = run((A,))
        self.assertEqual((report.verdict, report.summary.final_state, report.transitions), ('PASS', 'IDLE', ()))

    def test_only_ticks(self):
        self.assertEqual(run((A,), tick(0), tick(9999)).summary.total_cumulative_play_s, 0)

    def test_inputs_are_deterministic(self):
        events = [on(0, 'v'), on(1, 'a'), on(2, 'bell'), off(3, 'bell'), on(5, 'sweep'), stop(8), tick(400)]
        self.assertEqual(run(ALL, *events).to_dict(), run(ALL, *events).to_dict())

    def test_log_is_linked_and_ordered(self):
        report = run(ALL, on(0, 'v'), on(1, 'a'), on(2, 'bell'), on(3, 'sweep'), stop(4, 'sweep'), stop(9))
        for before, after in zip(report.transitions, report.transitions[1:]):
            self.assertEqual(after.from_source, before.to_source)
            self.assertLessEqual(before.t_s, after.t_s)
            self.assertLessEqual(before.cumulative_play_s, after.cumulative_play_s)


class SignalTests(Case):
    def test_threshold_is_inclusive(self):
        self.assertEqual(run((A,), level(0, 'a', -55)).summary.final_state, 'PLAYING')

    def test_below_the_threshold(self):
        self.assertEqual(run((A,), level(0, 'a', -55.001)).summary.final_state, 'IDLE')

    def test_own_threshold(self):
        self.assertEqual(run((change(A, signal_threshold_dbfs=-40),), level(0, 'a', -41)).summary.final_state, 'IDLE')

    def test_active_and_quiet_is_silence(self):
        self.assertEqual(run((A,), on(0, 'a', signal_dbfs=-80)).summary.final_state, 'IDLE')

    def test_active_and_loud(self):
        self.assertEqual(run((A,), on(0, 'a', signal_dbfs=-20)).summary.final_state, 'PLAYING')

    def test_inactive_beats_a_level(self):
        event = sr.TimelineEvent(0, 'a', signal_dbfs=-20, active=False)
        self.assertEqual(run((A,), event).summary.final_state, 'IDLE')

    def test_falling_level_starts_the_hold(self):
        self.assertEqual(path(run((A,), level(0, 'a', -20), level(10, 'a', -90), tick(20))), [(0, 'a'), (15, None)])

    def test_repeated_silence_does_not_extend_the_hold(self):
        report = run((A,), on(0, 'a'), *(off(t, 'a') for t in range(10, 16)))
        self.assertEqual(path(report), [(0, 'a'), (15, None)])


class HysteresisTests(Case):
    def gap(self, seconds, hold=5):
        return run((change(A, silence_hold_s=hold), V), on(0, 'v'), on(1, 'a'), off(100, 'a'),
                   on(100 + seconds, 'a'), tick(200))

    def test_gap_below_the_hold(self):
        self.assertEqual(path(self.gap(4.999)), [(0, 'v'), (1, 'a')])

    def test_gap_equal_to_the_hold(self):
        self.assertEqual(path(self.gap(5)), [(0, 'v'), (1, 'a'), (105, 'v'), (105, 'a')])

    def test_gap_above_the_hold(self):
        self.assertEqual(path(self.gap(5.001)), [(0, 'v'), (1, 'a'), (105, 'v'), (105.001, 'a')])

    def test_boundary_with_binary_fractions(self):
        report = run((change(A, silence_hold_s=0.2),), on(0, 'a'), off(0.1, 'a'), tick(0.3))
        self.assertEqual(path(report), [(0, 'a'), (0.3, None)])

    def test_hold_of_zero_releases_at_once(self):
        report = run((change(A, silence_hold_s=0), V), on(0, 'v'), on(1, 'a'), off(2, 'a'))
        self.assertEqual(path(report)[-1], (2, 'v'))

    def test_many_short_gaps_do_not_flap(self):
        events = [event for t in range(10, 200, 10) for event in (off(t, 'a'), on(t + 4, 'a'))]
        report = run((A, V), on(0, 'a'), on(1, 'v'), *events)
        self.assertEqual((report.summary.flap_count, report.summary.transition_count), (0, 1))

    def test_each_gap_has_its_own_hold(self):
        report = run((A,), on(0, 'a'), off(10, 'a'), on(14, 'a'), off(15, 'a'), tick(19.9))
        self.assertEqual(report.summary.final_state, 'PLAYING')

    def test_hold_counts_as_playing(self):
        self.assertEqual(run((A,), on(0, 'a'), off(10, 'a'), tick(60)).summary.total_cumulative_play_s, 15)

    def test_explicit_stop_has_no_hold(self):
        self.assertEqual(path(run((A, V), on(0, 'a'), on(1, 'v'), stop(10, 'a')))[-1], (10, 'v'))

    def test_explicit_stop_of_one_leaves_the_others(self):
        self.assertEqual(path(run((A, V), on(0, 'a'), on(1, 'v'), stop(10, 'v'), tick(50))), [(0, 'a')])

    def test_explicit_stop_of_all(self):
        self.assertEqual(path(run((A, V), on(0, 'a'), on(1, 'v'), stop(10), tick(50))), [(0, 'a'), (10, None)])

    def test_explicit_stop_during_the_hold(self):
        self.assertEqual(path(run((A,), on(0, 'a'), off(10, 'a'), stop(11), tick(50)))[-1], (11, None))

    def test_silent_lower_source_that_was_never_heard_is_skipped(self):
        report = run((A, change(V, silence_hold_s=100)), on(0, 'a'), on(1, 'v'), off(5, 'v'), stop(10, 'a'))
        self.assertEqual(path(report), [(0, 'a'), (10, None)])

    def test_release_without_a_later_event_is_not_simulated(self):
        self.assertEqual(run((A,), on(0, 'a'), off(10, 'a')).summary.final_state, 'PLAYING')


class DebounceTests(Case):
    SLOW = change(A, switch_debounce_s=2)

    def test_takeover_waits(self):
        self.assertEqual(path(run((self.SLOW, V), on(0, 'v'), on(10, 'a'), tick(20))), [(0, 'v'), (12, 'a')])

    def test_just_before_the_end(self):
        self.assertEqual(path(run((self.SLOW, V), on(0, 'v'), on(10, 'a'), tick(11.999))), [(0, 'v')])

    def test_exactly_at_the_end(self):
        self.assertEqual(path(run((self.SLOW, V), on(0, 'v'), on(10, 'a'), tick(12)))[-1], (12, 'a'))

    def test_blip_is_ignored(self):
        self.assertEqual(path(run((self.SLOW, V), on(0, 'v'), on(10, 'a'), off(11.9, 'a'), tick(99))), [(0, 'v')])

    def test_two_blips_are_not_added_up(self):
        report = run((self.SLOW, V), on(0, 'v'), on(10, 'a'), off(11.5, 'a'), on(12, 'a'), off(13.5, 'a'), tick(99))
        self.assertEqual(path(report), [(0, 'v')])

    def test_first_source_starts_at_once(self):
        self.assertEqual(path(run((self.SLOW,), on(3, 'a'))), [(3, 'a')])

    def test_a_started_source_is_not_debounced_again(self):
        report = run((self.SLOW, V), on(0, 'a'), on(1, 'v'), tick(5))
        self.assertEqual(path(report), [(0, 'a')])

    def test_waiting_source_starts_when_the_other_ends(self):
        report = run((A, change(V, switch_debounce_s=60)), on(0, 'a'), on(5, 'v'), stop(10, 'a'))
        self.assertEqual(path(report), [(0, 'a'), (10, 'v')])

    def test_return_within_the_hold_needs_no_debounce(self):
        report = run((self.SLOW, V), on(0, 'a'), on(1, 'v'), off(10, 'a'), on(14, 'a'), off(15, 'a'), on(19, 'a'))
        self.assertEqual(path(report), [(0, 'a')])


class FlappingTests(Case):
    def flaps(self, count, gap=10, **values):
        events = [on(0, 'v')]
        for index in range(count + 1):
            events += [on(1 + index * 2 * gap, 'a'), off(1 + index * 2 * gap + gap, 'a')]
        return run((change(A, silence_hold_s=0), V), *events, **values)

    def test_one_change_is_no_flap(self):
        self.assertEqual(run((A, V), on(0, 'v'), on(1, 'a')).summary.flap_count, 0)

    def test_return_within_the_window(self):
        report = run((A, V), on(0, 'v'), on(1, 'a'), off(10, 'a'), tick(20))
        self.assertEqual(report.summary.flap_count, 1)

    def test_window_is_inclusive(self):
        report = run((change(A, silence_hold_s=0), V), on(0, 'v'), on(1, 'a'), off(61, 'a'))
        self.assertEqual(report.summary.flap_count, 1)

    def test_return_after_the_window(self):
        report = run((change(A, silence_hold_s=0), V), on(0, 'v'), on(1, 'a'), off(61.001, 'a'))
        self.assertEqual(report.summary.flap_count, 0)

    def test_dropouts_of_a_single_source(self):
        report = run((change(A, silence_hold_s=0.5),),
                     *(e for t in range(0, 40, 10) for e in (on(t, 'a'), off(t + 5, 'a'))))
        self.assertEqual((report.summary.flap_count, codes(report)), (3, ['SOURCE_FLAPPING_WARN']))

    def test_restart_after_an_explicit_stop_is_no_flap(self):
        report = run((A,), *(e for t in range(0, 80, 10) for e in (on(t, 'a'), stop(t + 5))))
        self.assertEqual((report.summary.flap_count, report.verdict), (0, 'PASS'))

    def test_intercom_and_sweep_are_no_flaps(self):
        events = [e for t in range(5, 100, 10) for e in (on(t, 'bell'), stop(t + 2, 'bell'), on(t + 3, 'sweep'),
                                                         stop(t + 4, 'sweep'))]
        report = run(ALL, on(0, 'a'), *events)
        self.assertEqual((report.summary.flap_count, report.verdict), (0, 'PASS'))
        self.assertEqual((report.summary.duck_events, report.summary.exclusive_overrides), (10, 10))

    def test_below_the_threshold(self):
        report = self.flaps(1, flap_warn_threshold=4)
        self.assertEqual((report.summary.flap_count, report.verdict), (3, 'PASS'))

    def test_equal_to_the_threshold(self):
        report = self.flaps(1, flap_warn_threshold=3)
        self.assertEqual((report.summary.flap_count, report.verdict, report.exit_code), (3, 'WARN', 0))

    def test_recommendation_names_the_settings(self):
        text = self.flaps(3).findings[0].recommendation
        self.assertIn('longer silence_hold_s', text)
        self.assertIn('switch_debounce_s', text)

    def test_one_finding_for_many_flaps(self):
        self.assertEqual(codes(self.flaps(20)), ['SOURCE_FLAPPING_WARN'])

    def test_longer_hold_cures_it(self):
        document = sr.list_presets()['rapid-source-flapping-warn']
        document['config']['sources'][0]['silence_hold_s'] = 5
        self.assertEqual(sr.simulate_document(document).verdict, 'PASS')

    def test_longer_debounce_cures_it(self):
        events = [e for t in range(10, 60, 10) for e in (on(t, 'a'), off(t + 1, 'a'))]
        quick = change(A, silence_hold_s=0)
        self.assertEqual(run((quick, V), on(0, 'v'), *events).verdict, 'WARN')
        self.assertEqual(run((change(quick, switch_debounce_s=2), V), on(0, 'v'), *events).verdict, 'PASS')


class DuckingTests(Case):
    def test_duck_and_restore(self):
        report = run(ALL, on(0, 'a'), on(10, 'bell'), off(20, 'bell'), tick(30))
        self.assertEqual(states(report), ['PLAYING', 'DUCKED', 'PLAYING'])
        self.assertEqual([item.duck_db for item in report.transitions], [0, -12, 0])
        self.assertEqual(path(report), [(0, 'a'), (10, 'bell'), (21, 'a')])
        self.assertEqual(reasons(report), ['SOURCE_START', 'DUCK_START', 'DUCK_RESTORE'])

    def test_background_and_gains(self):
        report = run((change(A, base_trim_db=-3), change(BELL, base_trim_db=-6)), on(0, 'a'), on(1, 'bell'))
        last = report.transitions[-1]
        self.assertEqual((last.background_source, last.active_gain_db, last.background_gain_db), ('a', -6, -15))
        self.assertFalse(last.exclusive_mute or last.outputs_muted)

    def test_short_pause_keeps_the_duck(self):
        report = run(ALL, on(0, 'a'), on(10, 'bell'), off(12, 'bell'), on(12.9, 'bell'), tick(20))
        self.assertEqual(states(report), ['PLAYING', 'DUCKED'])

    def test_sequential_ducks(self):
        report = run(ALL, on(0, 'a'), *(e for t in (10, 20, 30) for e in (on(t, 'bell'), stop(t + 5, 'bell'))))
        self.assertEqual((report.summary.duck_events, report.summary.active_source_at_end), (3, 'a'))

    def test_intercom_alone_is_playing(self):
        report = run(ALL, on(0, 'bell'))
        self.assertEqual((states(report), report.summary.duck_events), (['PLAYING'], 0))

    def test_music_that_starts_under_the_intercom_is_ducked(self):
        report = run(ALL, on(0, 'bell'), on(1, 'a'))
        self.assertEqual((report.transitions[-1].state, report.transitions[-1].background_source), ('DUCKED', 'a'))

    def test_music_that_ends_under_the_intercom(self):
        report = run(ALL, on(0, 'a'), on(1, 'bell'), stop(2, 'a'), stop(3, 'bell'))
        self.assertEqual(states(report), ['PLAYING', 'DUCKED', 'PLAYING', 'IDLE'])
        self.assertEqual(reasons(report)[2], 'EXPLICIT_STOP')

    def test_music_changes_under_the_intercom(self):
        report = run(ALL, on(0, 'v'), on(1, 'bell'), on(2, 'a'), stop(3, 'bell'))
        self.assertEqual([item.background_source for item in report.transitions], [None, 'v', 'a', None])
        self.assertEqual((reasons(report)[2], report.summary.duck_events), ('DUCK_CHANGE', 1))

    def test_track_gap_under_the_intercom_keeps_the_original(self):
        report = run(ALL, on(0, 'a'), on(0, 'v'), on(1, 'bell'), off(2, 'a'), stop(4, 'bell'), on(5, 'a'))
        self.assertEqual(path(report), [(0, 'a'), (1, 'bell'), (4, 'a')])

    def nested(self, outer, inner):
        high = change(BELL, id='alarm', priority=85, duck_lower_priority_db=outer)
        return run((A, change(BELL, duck_lower_priority_db=inner), high), on(0, 'a'), on(1, 'bell'), on(2, 'alarm'),
                   stop(3, 'alarm'), stop(4, 'bell'))

    def test_nested_deeper_cut(self):
        self.assertEqual([item.duck_db for item in self.nested(-20, -12).transitions], [0, -12, -20, -12, 0])

    def test_nested_shallower_cut_never_raises_the_music(self):
        self.assertEqual([item.duck_db for item in self.nested(-6, -12).transitions], [0, -12, -12, -12, 0])

    def test_nested_cuts_restore_the_original(self):
        report = self.nested(-20, -12)
        self.assertEqual((report.summary.active_source_at_end, report.summary.duck_events), ('a', 2))

    def test_two_intercoms_without_music(self):
        high = change(BELL, id='alarm', priority=85, duck_lower_priority_db=-9)
        last = run((BELL, high), on(0, 'bell'), on(1, 'alarm')).transitions[-1]
        self.assertEqual((last.state, last.duck_db, last.background_source), ('DUCKED', -9, 'bell'))

    def test_intercom_below_the_music_is_not_heard(self):
        report = run((A, change(BELL, priority=10)), on(0, 'a'), on(1, 'bell'), tick(9))
        self.assertEqual(path(report), [(0, 'a')])

    def test_any_source_with_a_duck_is_laid_over(self):
        report = run((change(A, duck_lower_priority_db=-10), V), on(0, 'v'), on(1, 'a'))
        self.assertEqual((report.transitions[-1].state, report.transitions[-1].duck_db), ('DUCKED', -10))

    def test_intercom_with_a_duck_of_zero(self):
        report = run((A, change(BELL, duck_lower_priority_db=0)), on(0, 'a'), on(1, 'bell'))
        self.assertEqual((states(report)[-1], report.transitions[-1].duck_db, report.verdict), ('DUCKED', 0, 'PASS'))

    def test_positive_duck_is_refused_and_not_applied(self):
        report = run((A, change(BELL, duck_lower_priority_db=3)), on(0, 'a'), on(1, 'bell'))
        self.assertEqual((codes(report), report.transitions[-1].duck_db), (['POSITIVE_GAIN_FORBIDDEN'], 0))

    def test_positive_trim_is_refused_and_not_applied(self):
        report = run((change(A, base_trim_db=3),), on(0, 'a'))
        self.assertEqual((codes(report), report.transitions[-1].active_gain_db), (['POSITIVE_GAIN_FORBIDDEN'], 0))


class ExclusiveTests(Case):
    def test_exclusive_music_mutes_only_lower_sources(self):
        report = run((change(B, exclusive=True), A, V), on(0, 'v'), on(1, 'b'), on(2, 'a'))
        self.assertEqual(states(report), ['PLAYING', 'EXCLUSIVE_OVERRIDE', 'PLAYING'])

    def test_exclusive_intercom_mutes(self):
        report = run((A, change(BELL, exclusive=True)), on(0, 'a'), on(1, 'bell'))
        self.assertEqual((states(report)[-1], report.summary.duck_events), ('EXCLUSIVE_OVERRIDE', 0))

    def test_track_gap_during_a_sweep_keeps_the_original(self):
        report = run(ALL, on(0, 'a'), on(0, 'v'), on(10, 'sweep'), off(11, 'a'), stop(13, 'sweep'), on(14, 'a'))
        self.assertEqual(path(report), [(0, 'a'), (10, 'sweep'), (13, 'a')])

    def test_restore_after_the_hold(self):
        self.assertEqual(path(run(ALL, on(0, 'a'), on(10, 'sweep'), off(20, 'sweep'), tick(30)))[-1], (21, 'a'))

    def test_restores_the_duck(self):
        report = run(ALL, on(0, 'a'), on(1, 'bell'), on(2, 'sweep'), stop(3, 'sweep'), stop(4, 'bell'))
        self.assertEqual(states(report), ['PLAYING', 'DUCKED', 'EXCLUSIVE_OVERRIDE', 'DUCKED', 'PLAYING'])
        self.assertEqual([item.duck_db for item in report.transitions], [0, -12, None, -12, 0])


def _add_exclusive_tests():
    for kind, name in (('measurement_sweep', 'sweep'), ('speaker_identify', 'ident')):
        for music in (*MUSIC_KINDS, 'intercom_alert'):
            def mutes(self, name=name, music=music):
                report = run((change(A, kind=music, base_trim_db=-2), SWEEP, IDENT), on(0, 'a'), on(10, name),
                             stop(20, name))
                self.assertEqual(states(report), ['PLAYING', 'EXCLUSIVE_OVERRIDE', 'PLAYING'])
                muted, restored = report.transitions[1:]
                self.assertEqual((muted.exclusive_mute, muted.duck_db, muted.background_source), (True, None, None))
                self.assertEqual((restored.to_source, restored.reason, restored.exclusive_mute, restored.duck_db,
                                  restored.active_gain_db), ('a', 'EXCLUSIVE_RESTORE', False, 0, -2))
                self.assertEqual((report.verdict, report.summary.exclusive_overrides), ('PASS', 1))

            setattr(ExclusiveTests, f'test_{kind}_mutes_{music}', mutes)

        def alone(self, name=name):
            report = run(ALL, on(0, name), stop(5, name))
            self.assertEqual(states(report), ['EXCLUSIVE_OVERRIDE', 'IDLE'])

        def default(self, kind=kind):
            self.assertIs(sr.SourceConfig('x', kind, 1).exclusive, True)

        def misconfigured(self, name=name):
            item = change(SWEEP if name == 'sweep' else IDENT, exclusive=False)
            report = run((A, item), on(0, 'a'), on(1, name))
            self.assertEqual((codes(report), report.verdict), (['EXCLUSIVE_REQUIRED'], 'FAIL'))
            self.assertTrue(report.transitions[-1].exclusive_mute)

        setattr(ExclusiveTests, f'test_{kind}_alone', alone)
        setattr(ExclusiveTests, f'test_{kind}_is_exclusive_by_default', default)
        setattr(ExclusiveTests, f'test_{kind}_not_exclusive_is_flagged_and_enforced', misconfigured)
    for music in (*MUSIC_KINDS, 'intercom_alert'):
        def not_exclusive(self, music=music):
            self.assertIs(sr.SourceConfig('x', music, 1).exclusive, False)

        setattr(ExclusiveTests, f'test_{music}_is_not_exclusive_by_default', not_exclusive)


class PlayCapTests(Case):
    def test_just_before(self):
        report = run((A,), on(0, 'a'), tick(CAP - 0.001))
        self.assertEqual((report.summary.final_state, report.verdict), ('PLAYING', 'PASS'))

    def test_exactly(self):
        report = run((A,), on(0, 'a'), tick(CAP))
        self.assertEqual((report.summary.final_state, codes(report)), ('STOPPED_PLAY_CAP', ['PLAY_CAP_STOP']))
        last = report.transitions[-1]
        self.assertEqual((last.t_s, last.reason, last.to_source, last.cumulative_play_s, last.outputs_muted),
                         (CAP, 'PLAY_CAP_STOP', None, CAP, True))

    def test_stops_at_the_cap_and_not_at_the_next_event(self):
        report = run((A,), on(100, 'a'), tick(99999))
        self.assertEqual((report.transitions[-1].t_s, report.summary.total_cumulative_play_s), (CAP + 100, CAP))

    def test_warns_only(self):
        report = run((A,), on(0, 'a'), tick(CAP))
        self.assertEqual((report.verdict, report.ok, report.exit_code), ('WARN', True, 0))

    def handoff(self, *middle):
        return run(ALL, on(0, 'a'), on(5000, 'b'), stop(5000, 'a'), *middle, on(10000, 'v'), stop(10000, 'b'),
                   tick(20000))

    def test_changes_of_the_source_do_not_reset(self):
        self.assertEqual(path(self.handoff()), [(0, 'a'), (5000, 'b'), (10000, 'v'), (CAP, None)])

    def test_intercom_and_sweep_do_not_reset(self):
        report = self.handoff(on(6000, 'bell'), stop(6100, 'bell'), on(7000, 'sweep'), stop(7100, 'sweep'))
        self.assertEqual(path(report)[-1], (CAP, None))

    def test_many_changes_do_not_reset(self):
        events = [e for t in range(0, 15000, 1000) for e in
                  ((on(t, 'a'), stop(t, 'b')) if t % 2000 == 0 else (on(t, 'b'), stop(t, 'a')))]
        self.assertEqual(path(run(ALL, *events, tick(16000)))[-1], (CAP, None))

    def test_short_idle_pauses_the_counter_only(self):
        report = run((A,), on(0, 'a'), stop(7200), on(7499, 'a'), tick(20000))
        self.assertEqual(path(report)[-1], (CAP + 299, None))

    def test_idle_of_exactly_the_reset_time(self):
        report = run((A,), on(0, 'a'), stop(7200), on(7500, 'a'), tick(20000))
        self.assertEqual((reasons(report)[2], report.summary.final_state), ('SESSION_RESET', 'PLAYING'))
        self.assertEqual((report.summary.session_play_s, report.summary.total_cumulative_play_s), (12500, 19700))

    def test_silence_resets_after_hold_and_idle_time(self):
        report = run((A,), on(0, 'a'), off(100, 'a'), tick(404.9))
        self.assertNotIn('SESSION_RESET', reasons(report))
        report = run((A,), on(0, 'a'), off(100, 'a'), tick(405))
        self.assertEqual(report.transitions[-1].t_s, 405)

    def test_explicit_stop_alone_does_not_reset(self):
        self.assertEqual(run((A,), on(0, 'a'), stop(100), tick(399)).summary.session_play_s, 100)

    def test_idle_is_not_the_sum_of_gaps(self):
        events = [e for t in range(0, 2000, 400) for e in (on(t, 'a'), stop(t + 200))]
        self.assertEqual(run((A,), *events).summary.session_play_s, 1000)

    def test_expired_hold_of_an_unheard_source_does_not_reset(self):
        report = run((A, change(V, silence_hold_s=60)), on(0, 'a'), on(1, 'v'), off(90, 'v'), stop(100, 'a'),
                     tick(200))
        self.assertEqual((report.summary.session_play_s, reasons(report)), (100, ['SOURCE_START', 'EXPLICIT_STOP']))

    def test_own_reset_time(self):
        report = run((A,), on(0, 'a'), stop(100), tick(110), session_reset_idle_s=10)
        self.assertEqual(report.summary.session_play_s, 0)

    def test_stays_stopped_while_there_is_a_signal(self):
        report = run(ALL, on(0, 'a'), tick(CAP), on(CAP + 10, 'v'), on(CAP + 20, 'bell'), on(CAP + 30, 'sweep'),
                     tick(99999))
        self.assertEqual((len(report.transitions), report.summary.final_state), (2, 'STOPPED_PLAY_CAP'))

    def test_new_signal_too_early_restarts_the_idle_time(self):
        report = run((A,), on(0, 'a'), stop(CAP), on(CAP + 299, 'a'), stop(CAP + 300), tick(CAP + 599))
        self.assertEqual(report.summary.final_state, 'STOPPED_PLAY_CAP')

    def test_reset_after_the_cap(self):
        report = run((A,), on(0, 'a'), stop(CAP + 50), tick(CAP + 350), on(CAP + 400, 'a'), tick(CAP + 500))
        self.assertEqual(states(report), ['PLAYING', 'STOPPED_PLAY_CAP', 'IDLE', 'PLAYING'])
        self.assertEqual((report.summary.session_play_s, report.transitions[2].t_s), (100, CAP + 350))

    def test_second_session_has_its_own_cap(self):
        report = run((A,), on(0, 'a'), stop(CAP), on(CAP + 300, 'a'), tick(40000))
        self.assertEqual((report.summary.play_cap_stops, codes(report)), (2, ['PLAY_CAP_STOP'] * 2))
        self.assertEqual(report.summary.total_cumulative_play_s, 2 * CAP)

    def test_a_ducked_or_exclusive_output_is_stopped(self):
        for name in ('bell', 'sweep'):
            report = run(ALL, on(0, 'a'), on(CAP - 5, name), tick(CAP))
            self.assertEqual(report.summary.final_state, 'STOPPED_PLAY_CAP')

    def test_shorter_cap(self):
        self.assertEqual(path(run((A,), on(0, 'a'), tick(99), play_cap_minutes=1))[-1], (60, None))

    def test_longer_cap_is_not_applied(self):
        report = run((A,), on(0, 'a'), tick(18000), play_cap_minutes=300)
        self.assertEqual((codes(report), report.transitions[-1].t_s), (['PLAY_CAP_EXCEEDED', 'PLAY_CAP_STOP'], CAP))
        self.assertEqual(report.exit_code, 1)

    def test_fractions_reach_the_cap(self):
        report = run((A,), on(0, 'a'), *(tick(t / 10) for t in range(1, 601)), play_cap_minutes=1)
        self.assertEqual(path(report)[-1], (60, None))

    def test_same_cap_as_the_rest_of_the_product(self):
        from garage_audio.capability_registry import PLAY_CAP_SECONDS
        self.assertEqual(sr.PLAY_CAP_MINUTES * 60, PLAY_CAP_SECONDS)


class DacLossTests(Case):
    def test_halts_at_once(self):
        report = run((A,), on(0, 'a'), lost(10))
        last = report.transitions[-1]
        self.assertEqual((last.t_s, last.state, last.reason, last.from_source, last.to_source, last.outputs_muted),
                         (10, 'HALT_SAFE', 'DAC_LOST_TERMINAL_HALT', 'a', None, True))
        self.assertEqual((report.verdict, report.exit_code, codes(report)), ('FAIL', 1, ['DAC_LOST_TERMINAL_HALT']))

    def test_halts_from_each_state(self):
        for events in ((), (on(0, 'a'), on(1, 'bell')), (on(0, 'sweep'),)):
            self.assertEqual(run(ALL, *events, lost(10)).summary.final_state, 'HALT_SAFE')

    def test_halts_after_the_cap(self):
        report = run((A,), on(0, 'a'), lost(CAP + 1))
        self.assertEqual(states(report), ['PLAYING', 'STOPPED_PLAY_CAP', 'HALT_SAFE'])

    def test_does_not_restart(self):
        report = run(ALL, on(0, 'a'), lost(10), tick(11), on(12, 'a'), stop(20), on(1000, 'sweep'), on(9999, 'v'))
        self.assertEqual((len(report.transitions), report.summary.final_state), (2, 'HALT_SAFE'))
        self.assertEqual(report.summary.total_cumulative_play_s, 10)

    def test_second_loss_is_not_counted(self):
        report = run((A,), on(0, 'a'), lost(10), tick(20), lost(30))
        self.assertEqual((report.summary.halt_events, len(report.findings)), (1, 1))

    def test_loss_in_an_event_of_a_source(self):
        report = run((A,), on(0, 'a', dac_present=False))
        self.assertEqual(path(report), [(0, None)])

    def test_loss_with_an_explicit_stop(self):
        event = sr.TimelineEvent(5, explicit_stop=True, dac_present=False)
        self.assertEqual(run((A,), on(0, 'a'), event).summary.final_state, 'HALT_SAFE')

    def test_no_play_cap_after_the_halt(self):
        self.assertEqual(run((A,), on(0, 'a'), lost(10), tick(99999)).summary.play_cap_stops, 0)

    def test_fallback_is_refused_and_not_used(self):
        report = run((A,), on(0, 'a'), lost(10), on(11, 'a'), fallback_to_uncalibrated_output=True)
        self.assertEqual(codes(report), ['UNSAFE_DAC_FALLBACK_FORBIDDEN', 'DAC_LOST_TERMINAL_HALT'])
        self.assertEqual(report.summary.final_state, 'HALT_SAFE')

    def test_fallback_is_refused_without_a_loss(self):
        report = run((A,), fallback_to_uncalibrated_output=True)
        self.assertEqual((codes(report), report.exit_code), (['UNSAFE_DAC_FALLBACK_FORBIDDEN'], 1))

    def test_unsafe_level_after_the_halt_is_still_found(self):
        self.assertIn('UNSAFE_MEASUREMENT_LEVEL', codes(run(ALL, lost(0), level(1, 'sweep', -3))))


class PolicyTests(Case):
    def test_defaults_pass(self):
        self.assertEqual(sr.check_policy(sr.RouterConfig(ALL)), ())

    def test_each_finding_is_complete(self):
        config = sr.RouterConfig((change(A, base_trim_db=1), change(SWEEP, exclusive=False, max_level_dbfs=0)),
                                 0, 0, 0, 999, True)
        found = sr.check_policy(config)
        self.assertEqual(len(found), 8)
        for item in found:
            self.assertEqual(item.severity, 'FAIL')
            self.assertTrue(item.message and item.recommendation)

    def test_fail_beats_warn(self):
        report = run((change(A, base_trim_db=1),), on(0, 'a'), tick(CAP))
        self.assertEqual((codes(report), report.verdict), (['POSITIVE_GAIN_FORBIDDEN', 'PLAY_CAP_STOP'], 'FAIL'))

    def test_one_finding_for_each_loud_source(self):
        report = run(ALL, *(level(t, name, -5) for t in range(5) for name in ('sweep', 'ident')))
        self.assertEqual([(item.source_id, item.t_s) for item in report.findings], [('sweep', 0), ('ident', 0)])

    def test_stricter_configured_ceiling_counts(self):
        report = run((SWEEP,), level(0, 'sweep', -15), sweep_ceiling_dbfs=-18)
        self.assertEqual(codes(report), ['UNSAFE_MEASUREMENT_LEVEL'])

    def test_looser_configured_ceiling_does_not_count(self):
        report = run((IDENT,), level(0, 'ident', -15), identify_ceiling_dbfs=-10)
        self.assertEqual(codes(report), ['UNSAFE_MEASUREMENT_LEVEL'] * 2)

    def test_loud_music_is_left_to_the_limiter(self):
        self.assertEqual(run((change(A, max_level_dbfs=0),), level(0, 'a', 0)).verdict, 'PASS')


def _add_policy_tests():
    def add(name, code, make):
        def check(self):
            report = make()
            self.assertEqual(codes(report), [code] if code else [])
            self.assertEqual(report.exit_code, 1 if code else 0)

        setattr(PolicyTests, f'test_{name}', check)

    tiny = 1e-9
    for field in ('base_trim_db', 'duck_lower_priority_db'):
        for label, value in (('minus_60', -60), ('minus_tiny', -tiny), ('zero', 0), ('plus_tiny', tiny), ('plus_3', 3)):
            for kind in sr.SOURCE_KINDS:
                add(f'{field}_{label}_{kind}', 'POSITIVE_GAIN_FORBIDDEN' if value > 0 else None,
                    lambda field=field, value=value, kind=kind: run((change(A, kind=kind, exclusive=None,
                                                                            **{field: value}),)))
    for label, value in (('minus_20', -20), ('below_low', -12 - tiny), ('low', -12), ('middle', -1), ('high', -0.1),
                         ('above_high', -0.1 + tiny), ('zero', 0), ('plus_3', 3)):
        add(f'limiter_{label}', None if -12 <= value <= -0.1 else 'UNSAFE_LIMITER_CEILING',
            lambda value=value: run((A,), limiter_ceiling_dbfs=value))
    for label, value in (('tiny', 0.001), ('239', 239), ('240', 240), ('above', 240 + tiny), ('300', 300)):
        add(f'play_cap_{label}', 'PLAY_CAP_EXCEEDED' if value > 240 else None,
            lambda value=value: run((A,), play_cap_minutes=value))
    for kind, ceiling in CEILINGS.items():
        field = 'sweep_ceiling_dbfs' if kind == 'measurement_sweep' else 'identify_ceiling_dbfs'
        for label, value in (('below', ceiling - 5), ('equal', ceiling), ('above', ceiling + tiny), ('zero', 0)):
            code = 'UNSAFE_MEASUREMENT_LEVEL' if value > ceiling else None
            item = change(A, kind=kind, exclusive=True)
            add(f'{kind}_signal_{label}', code, lambda item=item, value=value: run((item,), level(0, 'a', value)))
            add(f'{kind}_max_level_{label}', code,
                lambda item=item, value=value: run((change(item, max_level_dbfs=value),)))
            add(f'{field}_{label}', code, lambda field=field, value=value: run((A,), **{field: value}))


class ValidationTests(Case):
    def test_shortest_source(self):
        item = sr.SourceConfig('x', 'airplay', 1)
        self.assertEqual((item.base_trim_db, item.duck_lower_priority_db, item.max_level_dbfs), (0, 0, None))

    def test_numbers_become_floats(self):
        self.assertIs(type(sr.SourceConfig('x', 'airplay', 1, base_trim_db=-3).base_trim_db), float)

    def test_zero_times_are_fine_for_sources(self):
        sr.SourceConfig('x', 'airplay', 1, silence_hold_s=0, switch_debounce_s=0)

    def test_everything_is_frozen(self):
        report = run((A,), on(0, 'a'))
        for item in (A, report, report.config, report.summary, report.transitions[0], tick(0)):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(item, dataclasses.fields(item)[0].name, 1)

    def test_duplicate_ids(self):
        self.assertEqual(self.refuses(lambda: sr.RouterConfig((A, change(V, id='a')))).code, 'duplicate_id')

    def test_no_sources(self):
        self.refuses(lambda: sr.RouterConfig(()), 'sources')

    def test_too_many_sources(self):
        self.refuses(lambda: sr.RouterConfig([change(A, id=f's{n}') for n in range(65)]), 'sources')

    def test_sources_of_a_wrong_type(self):
        for value in (None, 'a', {}, A, 1, [1], [None]):
            self.refuses(lambda value=value: sr.RouterConfig(value), 'sources')

    def test_events_of_a_wrong_type(self):
        for value in (None, 'a', {}, 1, [1], [None], tick(0)):
            self.refuses(lambda value=value: sr.simulate_source_timeline(sr.RouterConfig((A,)), value), 'events')

    def test_config_of_a_wrong_type(self):
        for value in (None, 'a', [], 1):
            self.refuses(lambda value=value: sr.simulate_source_timeline(value, []), 'config')

    def test_time_goes_back(self):
        error = self.refuses(lambda: run((A,), tick(5), tick(4.999)), 'events[1].t_s')
        self.assertEqual(error.code, 'non_monotonic_time')

    def test_time_goes_back_after_a_halt(self):
        self.refuses(lambda: run((A,), lost(5), tick(4)), 'events[1].t_s')

    def test_equal_times_are_fine(self):
        self.assertEqual(path(run((A, V), on(5, 'v'), on(5, 'a'))), [(5, 'v'), (5, 'a')])

    def test_unknown_source(self):
        self.assertEqual(self.refuses(lambda: run((A,), on(0, 'x')), 'events[0].source_id').code, 'unknown_source')

    def test_unknown_source_after_a_halt(self):
        self.refuses(lambda: run((A,), lost(0), on(1, 'x')), 'events[1].source_id')

    def test_signal_without_a_source(self):
        self.refuses(lambda: sr.TimelineEvent(0, signal_dbfs=-20), 'source_id')
        self.refuses(lambda: sr.TimelineEvent(0, active=False), 'source_id')

    def test_source_without_a_signal(self):
        self.refuses(lambda: sr.TimelineEvent(0, 'a'), 'signal_dbfs')

    def test_stop_and_active(self):
        self.refuses(lambda: sr.TimelineEvent(0, 'a', active=True, explicit_stop=True), 'active')

    def test_message_names_the_place(self):
        config = {'sources': [A.to_dict(), {**V.to_dict(), 'priority': 1.5}]}
        self.refuses(lambda: sr.RouterConfig.from_dict(config), 'config.sources[1].priority')

    def test_message_is_short_and_ascii(self):
        message = self.refuses(lambda: change(A, kind='\ud800\u00e9' * 999)).message
        self.assertTrue(message.isascii())
        self.assertLess(len(message), 300)

    def test_large_integer_inside_a_list(self):
        self.refuses(lambda: change(A, priority=[10 ** 5000]), 'priority')

    def test_missing_fields(self):
        for name in ('id', 'kind', 'priority'):
            data = A.to_dict()
            del data[name]
            self.assertEqual(self.refuses(lambda: sr.SourceConfig.from_dict(data)).code, 'missing_field')
        self.assertEqual(self.refuses(lambda: sr.RouterConfig.from_dict({})).code, 'missing_field')
        self.assertEqual(self.refuses(lambda: sr.TimelineEvent.from_dict({})).code, 'missing_field')

    def test_unknown_fields(self):
        for cls, data in ((sr.SourceConfig, A.to_dict()), (sr.RouterConfig, {'sources': [A]}),
                          (sr.TimelineEvent, {'t_s': 0})):
            self.assertEqual(self.refuses(lambda: cls.from_dict({**data, 'gain': 1})).code, 'unknown_field')
            self.assertEqual(self.refuses(lambda: cls.from_dict({**data, 1: 1})).code, 'unknown_field')

    def test_error_payload(self):
        self.assertEqual(sr.error_payload(sr.SourceRouterError('a', 'b')), {'code': 'b', 'message': 'a'})

    def test_plain_dicts_give_the_same_report(self):
        events = [on(0, 'a'), on(5, 'bell'), stop(9, 'bell')]
        config = sr.RouterConfig(ALL)
        plain = sr.simulate_source_timeline(json.loads(json.dumps(config.to_dict())), [e.to_dict() for e in events])
        self.assertEqual(plain, sr.simulate_source_timeline(config, events))


def _add_validation_tests():
    def add(name, call, start):
        def check(self):
            self.assertIn(self.refuses(call).message.split(':')[0], start)

        setattr(ValidationTests, f'test_refuses_{name}', check)

    def config(**values):
        return sr.RouterConfig((A,), **values)

    for label, value in NOT_NUMBERS.items():
        for field in SOURCE_NUMBERS:
            if (field, label) != ('max_level_dbfs', 'none'):
                add(f'source_{field}_{label}', lambda f=field, v=value: change(A, **{f: v}), field)
        for field in CONFIG_NUMBERS:
            add(f'config_{field}_{label}', lambda f=field, v=value: config(**{f: v}), field)
        add(f'event_t_s_{label}', lambda v=value: sr.TimelineEvent(v), 't_s')
        if label != 'none':
            add(f'event_signal_dbfs_{label}', lambda v=value: sr.TimelineEvent(0, 'a', v), 'signal_dbfs')
        add(f'priority_{label}', lambda v=value: change(A, priority=v), 'priority')
        add(f'flap_warn_threshold_{label}', lambda v=value: config(flap_warn_threshold=v), 'flap_warn_threshold')
        add(f'id_{label}', lambda v=-1 if value == '-5' else value: change(A, id=v), 'id')
        add(f'kind_{label}', lambda v=value: change(A, kind=v), 'kind')
        if label != 'none':
            add(f'source_id_{label}', lambda v=value: sr.TimelineEvent(0, v, active=True), 'source_id')
    for label, value in NOT_BOOLS.items():
        add(f'fallback_{label}', lambda v=value: config(fallback_to_uncalibrated_output=v),
            'fallback_to_uncalibrated_output')
        add(f'dac_present_{label}', lambda v=value: sr.TimelineEvent(0, dac_present=v), 'dac_present')
        add(f'explicit_stop_{label}', lambda v=value: sr.TimelineEvent(0, explicit_stop=v), 'explicit_stop')
        if label != 'none':
            add(f'exclusive_{label}', lambda v=value: change(A, exclusive=v), 'exclusive')
            add(f'active_{label}', lambda v=value: sr.TimelineEvent(0, 'a', active=v), 'active')
    for field in ('silence_hold_s', 'switch_debounce_s'):
        add(f'negative_{field}', lambda f=field: change(A, **{f: -0.001}), field)
    for field in ('play_cap_minutes', 'session_reset_idle_s'):
        for label, value in (('negative', -1), ('zero', 0), ('minus_zero', -0.0)):
            add(f'{label}_{field}', lambda f=field, v=value: config(**{f: v}), field)
    for label, value in (('zero', 0), ('negative', -1), ('float', 3.0)):
        add(f'{label}_flap_threshold', lambda v=value: config(flap_warn_threshold=v), 'flap_warn_threshold')
    add('float_priority', lambda: change(A, priority=1.0), 'priority')
    add('negative_t_s', lambda: sr.TimelineEvent(-0.001), 't_s')
    for label, value in (('empty', ''), ('space', 'a b'), ('newline', 'a\n'), ('escape', '\x1b[31m'),
                         ('long', 'a' * 65), ('dash', '-a'), ('not_ascii', '\u00e9'), ('surrogate', '\ud800')):
        add(f'id_with_{label}', lambda v=value: change(A, id=v), 'id')
    for label, value in (('upper', 'AIRPLAY'), ('unknown', 'bluetooth'), ('empty', ''), ('space', 'airplay ')):
        add(f'kind_{label}_text', lambda v=value: change(A, kind=v), 'kind')


class PresetTests(Case):
    def test_names_and_order(self):
        self.assertEqual(list(sr.PRESETS), list(WANTED))

    def test_list_is_a_copy(self):
        sr.list_presets()['spotify-vinyl-handoff']['config'].clear()
        self.assertEqual(sr.run_preset('spotify-vinyl-handoff').verdict, 'PASS')

    def test_unknown_names(self):
        for name in ('', 'unknown', None, 1, [], {}, True, 'SPOTIFY-VINYL-HANDOFF'):
            self.assertEqual(self.refuses(lambda: sr.run_preset(name), 'preset').code, 'unknown_preset')

    def test_intercom_cut(self):
        self.assertEqual(sr.run_preset('intercom-ducking-music').transitions[1].duck_db, -12)

    def test_sweep_level(self):
        events = sr.PRESETS['sweep-exclusive-override']['events']
        self.assertEqual([e['signal_dbfs'] for e in events
                          if e.get('source_id') == 'room-sweep' and 'signal_dbfs' in e], [-15])


def _add_preset_tests():
    for name, (verdict, code, found) in WANTED.items():
        slug = name.replace('-', '_')

        def judged(self, name=name, verdict=verdict, code=code):
            report = sr.run_preset(name)
            self.assertEqual((report.verdict, report.exit_code, report.ok), (verdict, code, code == 0))

        def findings(self, name=name, found=found):
            self.assertEqual(codes(sr.run_preset(name)), found)

        def summary(self, name=name):
            result = sr.run_preset(name).summary.to_dict()
            del result['session_play_s']
            self.assertEqual(tuple(result.values()), SUMMARIES[name])

        def transitions(self, name=name):
            self.assertEqual(path(sr.run_preset(name)), PATHS[name])

        def round_trip(self, name=name):
            data = sr.run_preset(name).to_dict()
            self.assertEqual(json.loads(json.dumps(data, allow_nan=False)), data)
            again = sr.simulate_source_timeline(data['config'], sr.PRESETS[name]['events'], name)
            self.assertEqual(again.to_dict(), data)

        def never_boosts(self, name=name):
            for item in sr.run_preset(name).transitions:
                for gain in (item.duck_db, item.active_gain_db, item.background_gain_db):
                    self.assertTrue(gain is None or gain <= 0)
                self.assertIn(item.state, sr.STATES)

        def text(self, name=name, verdict=verdict, found=found):
            result = CommandLineTests.run_main(self, '--preset', name)
            self.assertEqual((result[0], result[2]), (WANTED[name][1], ''))
            self.assertTrue(result[1].startswith(f'Source router: {verdict} ({name})\n'))
            for item in found:
                self.assertIn(item, result[1])

        def as_json(self, name=name):
            code, out, err = CommandLineTests.run_main(self, '--preset', name, '--json')
            self.assertEqual((code, json.loads(out), err), (WANTED[name][1], sr.run_preset(name).to_dict(), ''))

        def as_input(self, name=name):
            report = sr.simulate_document(sr.list_presets()[name])
            self.assertEqual({**report.to_dict(), 'preset': name}, sr.run_preset(name).to_dict())

        for label, test in (('verdict', judged), ('findings', findings), ('summary', summary),
                            ('transitions', transitions), ('round_trip', round_trip), ('never_boosts', never_boosts),
                            ('text', text), ('json', as_json), ('as_input', as_input)):
            setattr(PresetTests, f'test_{slug}_{label}', test)


class CommandLineTests(Case):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = sr.main(list(argv))
            except SystemExit as end:
                code = end.code
        return code, out.getvalue(), err.getvalue()

    def file(self, content):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        target = Path(folder.name) / 'input.json'
        target.write_bytes(content if type(content) is bytes else json.dumps(content).encode())
        return str(target)

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        return err

    def bad_file(self, content):
        return self.bad('--input', self.file(content))

    def test_all(self):
        code, out, err = self.run_main('--all')
        self.assertEqual((code, err), (1, ''))
        for name, (verdict, _, _) in WANTED.items():
            self.assertIn(f'  {verdict}  {name}', out)

    def test_all_json(self):
        code, out, _ = self.run_main('--all', '--json')
        data = json.loads(out)
        self.assertEqual((code, data['ok'], data['verdict'], data['exit_code']), (1, False, 'FAIL', 1))
        self.assertEqual([item['preset'] for item in data['reports']], list(WANTED))

    def test_all_without_a_failure(self):
        some = {name: value for name, value in sr.PRESETS.items() if WANTED[name][0] != 'FAIL'}
        with mock.patch.object(sr, 'PRESETS', some):
            code, out, _ = self.run_main('--all', '--json')
        self.assertEqual((code, json.loads(out)['verdict']), (0, 'WARN'))

    def test_list_presets(self):
        code, out, _ = self.run_main('--list-presets')
        self.assertEqual(code, 0)
        for name in WANTED:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        code, out, _ = self.run_main('--list-presets', '--json')
        self.assertEqual((code, json.loads(out)), (0, sr.list_presets()))

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)

    def test_wrong_arguments(self):
        for argv in ((), ('--json',), ('--unknown',), ('--preset',), ('--input',), ('--all', '--list-presets'),
                     ('--all', '--preset', 'x'), ('--pre', 'x'), ('extra',)):
            self.bad(*argv)

    def test_unknown_preset(self):
        self.assertIn('preset: must be one of', self.bad('--preset', 'unknown'))

    def test_error_as_json(self):
        code, out, err = self.run_main('--preset', 'unknown', '--json')
        self.assertEqual((code, json.loads(out)['code']), (2, 'unknown_preset'))
        self.assertTrue(err.startswith('error: '))

    def test_input_of_each_verdict(self):
        for name, (verdict, code, _) in WANTED.items():
            result = self.run_main('--input', self.file(sr.PRESETS[name]), '--json')
            self.assertEqual((result[0], json.loads(result[1])['verdict']), (code, verdict))

    def test_missing_file(self):
        self.assertIn('cannot be read', self.bad('--input', self.file({}) + '.missing'))

    def test_folder(self):
        self.assertIn('cannot be read', self.bad('--input', str(ROOT)))

    def test_path_with_a_null_character(self):
        self.assertIn('cannot be read', self.bad('--input', 'a\0b'))

    def test_malformed_json(self):
        for content in (b'', b'{', b'{"a": 1,}', b'[1] 2', b'\xff\xfe', b"{'a': 1}", b'"open'):
            self.assertIn('is not valid JSON', self.bad_file(content))

    def test_too_many_digits(self):
        self.assertIn('is not valid JSON', self.bad_file(b'9' * 5000))

    def test_json_constants(self):
        for word in ('NaN', 'Infinity', '-Infinity'):
            self.assertIn(f'{word} is not a valid number', self.bad_file(f'{{"config": {word}}}'.encode()))

    def test_overflowing_number(self):
        text = json.dumps(sr.PRESETS['spotify-vinyl-handoff']).replace('1200', '1e999')
        self.assertIn('t_s: must be a finite number', self.bad_file(text.encode()))

    def test_duplicate_key(self):
        self.assertIn('same key twice', self.bad_file(b'{"config": {}, "config": {}}'))

    def test_wrong_documents(self):
        good = sr.PRESETS['spotify-vinyl-handoff']
        for document in ([], None, 1, 'a', {}, {'config': good['config']}, {'events': []}, {**good, 'extra': 1},
                         {**good, 'description': 1}, {**good, 'events': {}}, {**good, 'config': []}):
            self.bad_file(document)

    def test_size_limit(self):
        good = json.dumps(sr.PRESETS['spotify-vinyl-handoff']).encode()
        limit = 1024 * 1024
        self.assertEqual(self.run_main('--input', self.file(good.ljust(limit)))[0], 0)
        self.assertIn('is larger than', self.bad_file(good.ljust(limit + 1)))

    def test_depth_limit(self):
        self.assertIn('must be an object', self.bad_file(b'[' * 20 + b']' * 20))
        self.assertIn('nested deeper than 20', self.bad_file(b'[' * 21 + b']' * 21))
        self.assertIn('nested deeper than 20', self.bad_file(b'{"a":' * 21 + b'1' + b'}' * 21))

    def test_very_deep_input(self):
        self.assertIn('nested deeper than 20', self.bad_file(b'[' * 500_000))

    def test_brackets_in_texts_are_no_depth(self):
        document = {**sr.PRESETS['spotify-vinyl-handoff'], 'description': '\\"[{' * 50}
        self.assertEqual(self.run_main('--input', self.file(document))[0], 0)

    def test_siblings_are_no_depth(self):
        self.assertEqual(sr.parse_document(b'[' + b'[],' * 50 + b'[]]'), [[]] * 51)


CLOSED = {'pass': (('--preset', 'spotify-vinyl-handoff'), 0), 'warn': (('--preset', 'rapid-source-flapping-warn'), 0),
          'fail': (('--preset', 'dac-disconnect-halt-safe'), 1), 'all': (('--all',), 1),
          'list': (('--list-presets',), 0), 'error': (('--preset', 'unknown'), 2)}


class BrokenPipeTests(Case):
    def closed(self, argv, stream):
        """Run the command with a pipe without a reader as stdout or stderr."""
        read, write = os.pipe()
        os.close(read)
        streams = {'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE, stream: write}
        try:
            return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.source_router_engine', *argv], cwd=ROOT,
                                  text=True, timeout=60, **streams)
        finally:
            os.close(write)

    def test_help(self):
        done = self.closed(('--help',), 'stdout')
        self.assertEqual((done.returncode, done.stderr), (0, ''))

    def test_errors_on_a_closed_stderr(self):
        for argv in (('--preset', 'unknown'), ('--unknown',)):
            done = self.closed(argv, 'stderr')
            self.assertEqual((done.returncode, done.stdout), (2, ''))

    def test_no_streams_at_all(self):
        for argv, code in CLOSED.values():
            with mock.patch.object(sys, 'stdout', None), mock.patch.object(sys, 'stderr', None):
                self.assertEqual(sr.main(list(argv)), code)

    def test_other_errors_are_not_hidden(self):
        with mock.patch.object(sr, 'print', side_effect=OSError(28, 'full'), create=True), \
                self.assertRaises(OSError):
            sr.main(['--list-presets'])


def _add_broken_pipe_tests():
    for name, (argv, code) in CLOSED.items():
        for suffix in ((), ('--json',)):
            def check(self, argv=argv + suffix, code=code):
                done = self.closed(argv, 'stdout')
                self.assertEqual(done.returncode, code)
                if code == 2:
                    self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')
                else:
                    self.assertEqual(done.stderr, '')

            setattr(BrokenPipeTests, f"test_{name}{'_json' if suffix else ''}", check)


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                names.add(node.module)
        self.assertLessEqual({name.split('.')[0] for name in names}, sys.stdlib_module_names)

    def test_uses_no_network_and_no_processes(self):
        for word in ('socket', 'subprocess', 'urllib', 'environ', 'getenv'):
            self.assertNotIn(word, self.TEXT)

    def test_all_json_refuses_nan(self):
        calls = [node for node in ast.walk(self.TREE) if isinstance(node, ast.Call)
                 and ast.unparse(node.func) == 'json.dumps']
        printed = [node for node in calls if any(item.arg == 'indent' for item in node.keywords)]
        self.assertTrue(printed)
        for node in printed:
            self.assertIn('allow_nan=False', ast.unparse(node))

    def test_limits(self):
        self.assertEqual((sr.MAX_GAIN_DB, sr.LIMITER_RANGE_DBFS, sr.SWEEP_CEILING_DBFS, sr.IDENTIFY_CEILING_DBFS,
                          sr.PLAY_CAP_MINUTES), (0, (-12, -0.1), -12, -20, 240))


_add_exclusive_tests()
_add_policy_tests()
_add_validation_tests()
_add_preset_tests()
_add_broken_pipe_tests()

if __name__ == '__main__':
    unittest.main()
