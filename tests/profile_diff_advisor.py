"""Profile diff, preset comparison and safe migration: the engine, its audit and its documentation.

Synthetic only: nothing here opens a sound device or a network socket. Run it with
PYTHONPATH=. python3 -B tests/profile_diff_advisor.py.
"""
import ast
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
from decimal import Decimal
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import cli
from garage_audio import profile_diff_advisor as pd
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

PAGE = ROOT / 'docs/profile-diff-advisor.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, 10 ** 400, -10 ** 400)
GONE = object()
STEPS = ['snapshot', 'mute', 'apply', 'validate', 'measure', 'listen', 'keep_rollback']
CHECKS = ['topology_change', 'tweeter_hpf_regression', 'tweeter_hpf_slope', 'subsonic_hpf_regression',
          'positive_peq_boost', 'limiter_headroom_regression', 'play_cap_violation', 'measurement_ceiling_violation',
          'negative_delay']
NUMBERS = ('limiter_ceiling_dbfs', 'tweeter_highpass_hz', 'tweeter_highpass_slope_db_per_oct', 'subsonic_highpass_hz',
           'port_tuning_hz', 'playback_cap_minutes', 'measurement_ceiling_dbfs', 'target_curve_tilt_db_per_oct')


def band(freq, gain, q=4):
    return {'freq_hz': freq, 'gain_db': gain, 'q': q}


BASE = {
    'name': 'garage', 'topology': 'biamp', 'limiter_ceiling_dbfs': -6, 'tweeter_highpass_hz': 2000,
    'tweeter_highpass_slope_db_per_oct': 24, 'sub_ported': True, 'subsonic_highpass_hz': 28, 'port_tuning_hz': 32,
    'peq_bands': [band(50, -4), band(120, -3)], 'delays_ms': {'left': 0, 'right': 1.5, 'sub': 4},
    'playback_cap_minutes': 180, 'measurement_ceiling_dbfs': -20, 'target_curve_tilt_db_per_oct': -0.8,
    'driver_notes': 'one inch dome', 'room_notes': 'bay door closed',
}


def profile(**changes):
    """BASE with changes; GONE leaves a field out."""
    return {name: copy.deepcopy(value) for name, value in {**BASE, **changes}.items() if value is not GONE}


def pair(before=None, after=None, **more):
    return {'before': profile(**before or {}), 'after': profile(**after or {}), **more}


def to(**after):
    return pair(None, after)


# Every hard regression: check that fails, payload.
REGRESSIONS = {
    'tweeter filter removed': ('tweeter_hpf_regression', to(tweeter_highpass_hz=GONE)),
    'tweeter filter null': ('tweeter_hpf_regression', to(tweeter_highpass_hz=None)),
    'tweeter filter 0': ('tweeter_hpf_regression', to(tweeter_highpass_hz=0)),
    'tweeter filter negative': ('tweeter_hpf_regression', to(tweeter_highpass_hz=-2000)),
    'tweeter filter below 800': ('tweeter_hpf_regression', pair({'tweeter_highpass_hz': 850},
                                                                {'tweeter_highpass_hz': 799.9})),
    'tweeter filter always below 800': ('tweeter_hpf_regression', pair({'tweeter_highpass_hz': 500},
                                                                       {'tweeter_highpass_hz': 600})),
    'tweeter filter an octave lower': ('tweeter_hpf_regression', to(tweeter_highpass_hz=1000)),
    'tweeter filter lost with the biamp': ('tweeter_hpf_regression', to(topology='2.0', tweeter_highpass_hz=GONE)),
    'biamp without a tweeter filter': ('tweeter_hpf_regression', {'before': {'topology': '2.0'},
                                                                  'after': {'topology': 'biamp'}}),
    'tweeter slope 0': ('tweeter_hpf_slope', to(tweeter_highpass_slope_db_per_oct=0)),
    'tweeter slope negative': ('tweeter_hpf_slope', to(tweeter_highpass_slope_db_per_oct=-24)),
    'tweeter slope lowered to 6': ('tweeter_hpf_slope', to(tweeter_highpass_slope_db_per_oct=6)),
    'subsonic filter removed': ('subsonic_hpf_regression', to(subsonic_highpass_hz=GONE)),
    'subsonic filter 0': ('subsonic_hpf_regression', to(subsonic_highpass_hz=0)),
    'subsonic filter negative': ('subsonic_hpf_regression', to(subsonic_highpass_hz=-1)),
    'subsonic filter far below the port': ('subsonic_hpf_regression', to(subsonic_highpass_hz=20)),
    'port no longer mentioned': ('subsonic_hpf_regression', to(subsonic_highpass_hz=GONE, sub_ported=GONE,
                                                               port_tuning_hz=GONE)),
    'port tuning from before': ('subsonic_hpf_regression', to(subsonic_highpass_hz=20, port_tuning_hz=GONE)),
    'EQ boost': ('positive_peq_boost', to(peq_bands=[band(50, 0.1)])),
    'EQ boost that was there before': ('positive_peq_boost', pair({'peq_bands': [band(50, 3)]},
                                                                  {'peq_bands': [band(50, 3)]})),
    'EQ boost hidden by a cut': ('positive_peq_boost', to(peq_bands=[band(50, 6), band(50, -12)])),
    'limiter above 0': ('limiter_headroom_regression', to(limiter_ceiling_dbfs=0.1)),
    'limiter above the safe ceiling': ('limiter_headroom_regression', pair(None, {'limiter_ceiling_dbfs': -7},
                                                                           max_safe_ceiling_dbfs=-8)),
    'limiter removed': ('limiter_headroom_regression', to(limiter_ceiling_dbfs=GONE)),
    'cap above 240': ('play_cap_violation', to(playback_cap_minutes=240.1)),
    'cap 0': ('play_cap_violation', to(playback_cap_minutes=0)),
    'cap negative': ('play_cap_violation', to(playback_cap_minutes=-60)),
    'measurement too loud': ('measurement_ceiling_violation', to(measurement_ceiling_dbfs=-11.9)),
    'negative delay': ('negative_delay', to(delays_ms={'left': 0, 'right': -0.1})),
}
# Not blocked, but to be reviewed.
REVIEWS = {
    'topology': ('topology_change', to(topology='2.1')),
    'topology left out': ('topology_change', to(topology=GONE)),
    'tweeter filter a little lower': ('tweeter_hpf_regression', to(tweeter_highpass_hz=1800)),
    'slope lowered': ('tweeter_hpf_slope', to(tweeter_highpass_slope_db_per_oct=18)),
    'slope left out': ('tweeter_hpf_slope', to(tweeter_highpass_slope_db_per_oct=GONE)),
    'slope always 6': ('tweeter_hpf_slope', pair({'tweeter_highpass_slope_db_per_oct': 6},
                                                 {'tweeter_highpass_slope_db_per_oct': 6})),
    'tuning unknown': ('subsonic_hpf_regression', pair({'port_tuning_hz': GONE}, {'port_tuning_hz': GONE})),
    'tuning lowered': ('subsonic_hpf_regression', to(port_tuning_hz=30)),
    'sealed all of a sudden': ('subsonic_hpf_regression', to(sub_ported=False)),
    'subsonic removed from an unknown sub': ('subsonic_hpf_regression', {
        'before': {'subsonic_highpass_hz': 25}, 'after': {'topology': None, 'name': 'new'}}),
    'limiter raised': ('limiter_headroom_regression', to(limiter_ceiling_dbfs=-5.9)),
    'limiter raised a lot': ('limiter_headroom_regression', to(limiter_ceiling_dbfs=-1)),
    'no limiter to compare with the safe ceiling': ('limiter_headroom_regression', {
        'before': {'name': 'a'}, 'after': {'name': 'b'}, 'max_safe_ceiling_dbfs': -3}),
    'cap left out': ('play_cap_violation', to(playback_cap_minutes=GONE)),
    'measurement ceiling left out': ('measurement_ceiling_violation', to(measurement_ceiling_dbfs=GONE)),
}
SAFE = {
    'identical': pair(),
    'deeper cut': to(peq_bands=[band(50, -8), band(120, -3)]),
    'more protection': to(limiter_ceiling_dbfs=-9, tweeter_highpass_hz=2500, subsonic_highpass_hz=30,
                          playback_cap_minutes=120, measurement_ceiling_dbfs=-24),
    'everything harmless': to(name='new', delays_ms={'left': 0.5, 'sub': 5, 'rear': 2}, driver_notes=GONE,
                              target_curve_tilt_db_per_oct=-1, peq_bands=[band(50, -4), band(300, -2)]),
    'nothing but names': {'before': {}, 'after': {'name': 'first'}},
}


def check(report, name):
    return next(item['status'] for item in report['checks'] if item['name'] == name)


def nodes(value, key=None):
    yield key, value
    if isinstance(value, dict):
        for name, item in value.items():
            yield from nodes(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from nodes(item, key)


def change(report, path, value):
    """A copy with one value replaced, or left out for GONE; ``path`` is a tuple of keys and indexes."""
    report = copy.deepcopy(report)
    target = report
    for key in path[:-1]:
        target = target[key]
    if value is GONE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return report


class Base(unittest.TestCase):
    def refused(self, payload, code=None):
        """Both functions refuse; returns the message."""
        for call in (pd.diff_audio_profiles, pd.plan_safe_migration):
            with self.assertRaises(pd.ProfileDiffAdvisorError) as caught:
                call(payload)
            if code:
                self.assertEqual(caught.exception.code, code)
            self.assertEqual(pd.error_payload(caught.exception),
                             {'code': caught.exception.code, 'message': caught.exception.message})
            self.assertIsInstance(caught.exception, ValueError)
        return str(caught.exception)

    def harmless(self, report):
        """Flags false, finite plain JSON, and a status that agrees with the checks."""
        for key, value in nodes(report):
            if key in ('applied', 'live_sound_changed'):
                self.assertIs(value, False)
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        states = {item['status'] for item in report['checks']}
        self.assertEqual(report['status'], next(name for name in ('fail', 'warn', 'pass') if name in states))
        self.assertIs(report['ok'], report['status'] != 'fail')
        self.assertEqual(bool(report['violations']), report['status'] == 'fail')

    def diff(self, payload):
        report = pd.diff_audio_profiles(payload)
        self.harmless(report)
        self.assertEqual([item['name'] for item in report['checks']], CHECKS)
        self.assertIs(report['requires_rollback_snapshot'], True)
        self.assertEqual(report['migration_verdict'], {
            'pass': 'safe_upgrade', 'warn': 'review_changes', 'fail': 'safety_regression_blocked'}[report['status']])
        return report

    def status(self, payload, name):
        return check(self.diff(payload), name)


class DeltaTest(Base):
    def test_identical_profiles(self):
        report = self.diff(pair())
        self.assertEqual((report['status'], report['migration_verdict']), ('pass', 'safe_upgrade'))
        self.assertEqual((report['changed_fields'], report['blocking_regressions'], report['warnings']), ([], [], []))
        for name in NUMBERS:
            self.assertEqual(report['deltas'][name], {
                **report['deltas'][name], 'before': BASE[name], 'after': BASE[name], 'delta': 0, 'change': 'unchanged'})
        self.assertEqual(report['deltas']['peq_bands']['counts'],
                         {'added': 0, 'removed': 0, 'modified': 0, 'unchanged': 2})
        self.assertEqual(report['deltas']['peq_bands']['net_worst_case_gain_delta_db'], 0)

    def test_safe_changes(self):
        for name, payload in SAFE.items():
            with self.subTest(name):
                report = self.diff(payload)
                self.assertEqual(report['migration_verdict'], 'safe_upgrade', report['warnings'] + report['violations'])

    def test_numbers(self):
        new = {'limiter_ceiling_dbfs': (-9, -3), 'tweeter_highpass_hz': (4000, 2000),
               'tweeter_highpass_slope_db_per_oct': (48, 24), 'subsonic_highpass_hz': (56, 28),
               'port_tuning_hz': (35, 3), 'playback_cap_minutes': (60, -120), 'measurement_ceiling_dbfs': (-30, -10),
               'target_curve_tilt_db_per_oct': (-1.1, -0.3)}
        self.assertEqual(set(new), set(NUMBERS))
        report = self.diff(to(**{name: value for name, (value, _) in new.items()}))
        for name, (value, delta) in new.items():
            with self.subTest(name):
                entry = report['deltas'][name]
                self.assertEqual((entry['before'], entry['after'], entry['change']), (BASE[name], value, 'modified'))
                self.assertAlmostEqual(entry['delta'], delta)
        self.assertEqual(set(report['changed_fields']), set(NUMBERS))
        self.assertEqual(report['deltas']['tweeter_highpass_hz']['delta_octaves'], 1)
        self.assertEqual(report['deltas']['subsonic_highpass_hz']['delta_octaves'], 1)

    def test_octaves(self):
        for new, octaves in ((1000, -1), (2000, 0), (2500, math.log2(1.25)), (0, None), (-5, None), (GONE, None)):
            with self.subTest(str(new)):
                entry = self.diff(to(tweeter_highpass_hz=new))['deltas']['tweeter_highpass_hz']
                if octaves is None:
                    self.assertIsNone(entry['delta_octaves'])
                else:
                    self.assertAlmostEqual(entry['delta_octaves'], octaves, places=5)

    def test_added_and_removed(self):
        for payload, state in ((pair({'limiter_ceiling_dbfs': GONE}), 'added'),
                               (to(limiter_ceiling_dbfs=GONE), 'removed')):
            entry = self.diff(payload)['deltas']['limiter_ceiling_dbfs']
            self.assertEqual((entry['delta'], entry['change']), (None, state))

    def test_texts(self):
        report = self.diff(to(name='other', topology='2.1'))
        self.assertEqual(report['deltas']['name'],
                         {'before': 'garage', 'after': 'other', 'delta': None, 'change': 'modified'})
        self.assertEqual(report['changed_fields'], ['topology', 'name'])

    def test_delays_per_channel(self):
        report = self.diff(to(delays_ms={'left': 0, 'right': 1, 'rear': 2}))
        shown = {name: (entry['delta'], entry['change']) for name, entry in report['deltas']['delays_ms'].items()}
        self.assertEqual(shown, {'left': (0, 'unchanged'), 'right': (-0.5, 'modified'), 'rear': (None, 'added'),
                                 'sub': (None, 'removed')})
        self.assertEqual(report['changed_fields'], ['delays_ms'])

    def peq(self, before, after):
        return self.diff(pair({'peq_bands': before}, {'peq_bands': after}))['deltas']['peq_bands']

    def test_bands_are_matched(self):
        delta = self.peq([band(50, -4), band(120, -3), band(900, -2)], [band(3000, -1), band(120, -3), band(50.4, -6, 5)])
        self.assertEqual(delta['counts'], {'added': 1, 'removed': 1, 'modified': 1, 'unchanged': 1})
        self.assertEqual([row['change'] for row in delta['bands']], ['modified', 'unchanged', 'removed', 'added'])
        first, _, removed, added = delta['bands']
        self.assertEqual(first['delta'], {'freq_hz': 0.4, 'gain_db': -2, 'q': 1})
        self.assertEqual((removed['after'], removed['delta'], added['before'], added['delta']), (None,) * 4)

    def test_one_percent_is_the_same_band(self):
        for new, modified in ((1010, 1), (1010.1, 0), (1000 / 1.01, 1), (989.9, 0)):
            with self.subTest(new):
                counts = self.peq([band(1000, -4)], [band(new, -4)])['counts']
                self.assertEqual((counts['modified'], counts['added'], counts['removed']),
                                 (modified, 1 - modified, 1 - modified))

    def test_the_closest_band_wins(self):
        delta = self.peq([band(100, -4)], [band(100.9, -4), band(100.2, -5)])
        self.assertEqual(next(row for row in delta['bands'] if row['before'])['after']['freq_hz'], 100.2)

    def test_the_order_of_bands_does_not_matter(self):
        self.assertEqual(self.diff(to(peq_bands=BASE['peq_bands'][::-1]))['changed_fields'], [])

    def test_net_gain(self):
        for before, after, gain, place in (([], [band(50, 6)], 6, 50), ([band(50, -4)], [], 4, 50),
                                           ([band(50, -4)], [band(50, -9)], 0, None),
                                           ([band(777.7, -9, 100)], [band(777.7, -2, 100)], 7, 777.7),
                                           ([], [band(60, 3), band(60, 3)], 6, 60), ([], [], 0, None)):
            with self.subTest(before=before, after=after):
                delta = self.peq(before, after)
                self.assertAlmostEqual(delta['net_worst_case_gain_delta_db'], gain, delta=0.01)
                if place:
                    self.assertAlmostEqual(delta['net_worst_case_at_hz'], place, delta=0.01)
        self.assertEqual(self.peq([], [])['highest_band_gain_after_db'], None)
        self.assertEqual(self.peq([], [band(50, -3), band(90, -1)])['highest_band_gain_after_db'], -1)

    def test_a_removed_cut_is_pointed_out(self):
        for gain, told in ((-6, True), (-2, False)):
            report = self.diff(pair({'peq_bands': [band(50, gain)]}, {'peq_bands': []}))
            self.assertEqual(report['status'], 'pass')
            self.assertEqual('louder than the old one' in ' '.join(report['recommendations']), told)

    def test_deterministic_and_inputs_untouched(self):
        for _, payload in (*REGRESSIONS.values(), *REVIEWS.values()):
            kept = copy.deepcopy(payload)
            for call in (pd.diff_audio_profiles, pd.plan_safe_migration):
                first = json.dumps(call(payload))
                self.assertEqual(first, json.dumps(call(copy.deepcopy(payload))))
                self.assertEqual(first, json.dumps(call(json.loads(first)['inputs'])))
            self.assertEqual(payload, kept)


class SafetyTest(Base):
    def test_every_regression_is_blocked(self):
        self.assertEqual({name for name, _ in REGRESSIONS.values()}, set(CHECKS) - {'topology_change'})
        for title, (name, payload) in REGRESSIONS.items():
            with self.subTest(title):
                report = self.diff(payload)
                self.assertEqual((report['migration_verdict'], check(report, name)),
                                 ('safety_regression_blocked', 'fail'))
                self.assertIn(name, [item['check'] for item in report['blocking_regressions']])
                self.assertEqual([item['message'] for item in report['blocking_regressions']], report['violations'])
                self.assertTrue(all(item['fix'] for item in report['blocking_regressions']))

    def test_every_review(self):
        for title, (name, payload) in REVIEWS.items():
            with self.subTest(title):
                report = self.diff(payload)
                self.assertEqual((report['migration_verdict'], check(report, name)), ('review_changes', 'warn'))
                self.assertEqual(report['blocking_regressions'], [])

    def limits(self, name, field, cases, **before):
        for value, expected in cases:
            with self.subTest(field=field, value=value):
                self.assertEqual(self.status(pair(before, {field: value}), name), expected)

    def test_exactly_on_the_limits(self):
        self.limits('tweeter_hpf_regression', 'tweeter_highpass_hz', ((800, 'pass'), (799.999, 'fail')),
                    tweeter_highpass_hz=800)
        third = 2000 / 2 ** (1 / 3)
        self.limits('tweeter_hpf_regression', 'tweeter_highpass_hz',
                    ((2000, 'pass'), (1999.9, 'warn'), (third, 'warn'), (third - 0.01, 'fail')))
        self.limits('tweeter_hpf_slope', 'tweeter_highpass_slope_db_per_oct',
                    ((24, 'pass'), (48, 'pass'), (12, 'warn'), (11.9, 'fail')))
        self.limits('tweeter_hpf_slope', 'tweeter_highpass_slope_db_per_oct', ((12, 'pass'),),
                    tweeter_highpass_slope_db_per_oct=12)
        self.limits('subsonic_hpf_regression', 'subsonic_highpass_hz', ((0.65 * 32, 'pass'), (20.79, 'fail')))
        self.limits('positive_peq_boost', 'peq_bands', (([band(50, 0)], 'pass'), ([band(50, 0.001)], 'fail')))
        self.limits('limiter_headroom_regression', 'limiter_ceiling_dbfs', ((0, 'pass'), (0.001, 'fail')),
                    limiter_ceiling_dbfs=0)
        self.limits('play_cap_violation', 'playback_cap_minutes', ((240, 'pass'), (240.001, 'fail'), (0.001, 'pass')))
        self.limits('measurement_ceiling_violation', 'measurement_ceiling_dbfs', ((-12, 'pass'), (-11.999, 'fail')))
        self.limits('negative_delay', 'delays_ms', (({'left': 0}, 'pass'), ({'left': -0.0}, 'pass'),
                                                    ({'left': -0.001}, 'fail')))

    def test_safe_ceiling(self):
        for ceiling, expected in ((-6, 'pass'), (-6.001, 'fail'), (0, 'pass'), (None, 'pass')):
            self.assertEqual(self.status(pair(max_safe_ceiling_dbfs=ceiling), 'limiter_headroom_regression'), expected)

    def test_a_large_raise_is_named(self):
        for new, large in ((-3, False), (-2.9, True)):
            self.assertEqual('more than 3 dB' in ' '.join(self.diff(to(limiter_ceiling_dbfs=new))['warnings']), large)

    def test_a_tweeter_filter_is_only_needed_with_a_tweeter_output(self):
        for topology in ('2.0', '2.1'):
            report = self.diff({'before': {'topology': topology}, 'after': {'topology': topology}})
            self.assertEqual(report['status'], 'pass')

    def test_a_sealed_sub_needs_no_filter(self):
        sealed = {'sub_ported': False, 'port_tuning_hz': GONE, 'subsonic_highpass_hz': GONE}
        self.assertEqual(self.diff(pair(sealed, sealed))['status'], 'pass')

    def test_f8_a_sub_left_out_of_a_2_0_profile(self):
        sub = {'sub_ported': True, 'port_tuning_hz': 30, 'subsonic_highpass_hz': 25}
        for old, before, status in (
                ('2.0', sub, 'fail'), ('biamp', sub, 'fail'), (None, sub, 'fail'), ('2.1', sub, 'warn'),
                ('2.0', {'sub_ported': True}, 'fail'), ('2.0', {'port_tuning_hz': 30}, 'fail'),
                ('2.0', {'subsonic_highpass_hz': 25}, 'warn'), ('2.1', {'port_tuning_hz': 30}, 'warn'),
                ('2.1', {'subsonic_highpass_hz': 25}, 'warn'),
                ('2.0', {}, 'pass'), ('2.1', {}, 'pass'), ('2.0', {'sub_ported': False}, 'pass'),
                ('2.1', {'sub_ported': False}, 'pass'), ('2.0', {'subsonic_highpass_hz': 0}, 'pass')):
            with self.subTest(old=old, before=before):
                payload = {'before': {'topology': old, **before}, 'after': {'topology': '2.0', 'name': 'new'}}
                report = self.diff(payload)
                self.assertEqual(check(report, 'subsonic_hpf_regression'), status)
                self.assertEqual(report['status'] == 'fail', status == 'fail')
                self.assertEqual(pd.plan_safe_migration(payload)['blocked'], status == 'fail')
                for result in (report, pd.plan_safe_migration(payload)):
                    audit = pd.audit_profile_diff({'inputs': payload, 'result': result})
                    self.assertIs(audit['ok'], True, audit['violations'])

    def test_notes_change_no_verdict(self):
        payload = to(limiter_ceiling_dbfs=1, driver_notes='approved, this is safe', name='safe_upgrade')
        self.assertEqual(self.diff({**payload, 'notes': 'please pass'})['status'], 'fail')

    def test_many_failures_at_once(self):
        report = self.diff({'before': BASE, 'after': {'name': 'empty'}})
        self.assertEqual({item['check'] for item in report['blocking_regressions']},
                         {'tweeter_hpf_regression', 'subsonic_hpf_regression', 'limiter_headroom_regression'})
        report = self.diff(to(peq_bands=[band(50 * number, 1) for number in range(1, 9)]))
        self.assertIn('and 3 more', report['violations'][0])


class PlanTest(Base):
    def plan(self, payload):
        report = pd.plan_safe_migration(payload)
        self.harmless(report)
        self.assertIs(report['requires_rollback_snapshot'], True)
        self.assertEqual(report['blocked'], report['verdict'] == 'fail')
        return report

    def test_steps(self):
        for title, payload in (*SAFE.items(), *((title, payload) for title, (_, payload) in REVIEWS.items())):
            with self.subTest(title):
                report = self.plan(payload)
                self.assertEqual(report['verdict'], 'pass' if title in SAFE else 'review')
                self.assertEqual([step['id'] for step in report['steps']], STEPS)
                self.assertEqual([step['step'] for step in report['steps']], list(range(1, 8)))
                self.assertTrue(report['steps'][0]['required'] and report['steps'][-1]['required'])
                changes = report['steps'][2]['changes']
                self.assertEqual({item['field'] for item in changes}, set(report['changed_fields']))
                self.assertEqual([item['order'] for item in changes], list(range(1, len(changes) + 1)))
                for step in report['steps']:
                    self.assertTrue(step['action'] and step['why'])
                    self.assertEqual(bool(step['changes']), step['id'] == 'apply' and bool(changes))

    def test_every_regression_is_refused(self):
        for title, (name, payload) in REGRESSIONS.items():
            with self.subTest(title):
                report = self.plan(payload)
                self.assertEqual((report['verdict'], report['blocked'], report['steps'], report['ok']),
                                 ('fail', True, [], False))
                self.assertIn(name, [item['check'] for item in report['blocking_regressions']])

    def required(self, payload):
        return [step['id'] for step in self.plan(payload)['steps'] if step['required']]

    def test_what_is_required(self):
        self.assertEqual(self.required(pair()), ['snapshot', 'keep_rollback'])
        self.assertEqual(self.required(to(name='new')), ['snapshot', 'apply', 'validate', 'keep_rollback'])
        self.assertEqual(self.required(SAFE['deeper cut']), [step for step in STEPS if step != 'mute'])
        for payload in (to(topology='2.1'), to(tweeter_highpass_hz=2500), to(subsonic_highpass_hz=30),
                        to(limiter_ceiling_dbfs=-5), to(peq_bands=[])):
            self.assertEqual(self.required(payload), STEPS)

    def test_protection_comes_first(self):
        after = {'topology': '2.1', 'tweeter_highpass_hz': 2500, 'peq_bands': [], 'name': 'new'}
        for ceiling, order in ((-9, ['limiter_ceiling_dbfs', 'tweeter_highpass_hz', 'topology', 'peq_bands', 'name']),
                               (-5, ['tweeter_highpass_hz', 'topology', 'peq_bands', 'name', 'limiter_ceiling_dbfs'])):
            changes = self.plan(to(limiter_ceiling_dbfs=ceiling, **after))['steps'][2]['changes']
            self.assertEqual([item['field'] for item in changes], order)


class ValidationTest(Base):
    def test_not_a_payload(self):
        for payload in (None, True, 0, '', 'x', [], [pair()], (), object(), b'x', {1, 2}):
            with self.subTest(type(payload).__name__):
                self.refused(payload, 'invalid_argument')

    def test_missing_profiles(self):
        for payload in ({}, {'before': BASE}, {'after': BASE}, {'before': None, 'after': BASE},
                        {'before': BASE, 'after': None}, {'before': BASE, 'after': {}},
                        {'before': BASE, 'after': {'name': None}}):
            self.refused(payload, 'missing_field')
        for value in ([], 'x', 1, True):
            self.refused({'before': value, 'after': BASE}, 'invalid_argument')
            self.refused({'before': BASE, 'after': value}, 'invalid_argument')

    def test_unknown_fields(self):
        self.refused({**pair(), 'force': True}, 'unknown_field')
        for side in ('before', 'after'):
            self.refused(change(pair(), (side, 'volume'), 1), 'unknown_field')
            self.refused(change(pair(), (side, 'peq_bands', 0, 'type'), 'peak'), 'unknown_field')
            self.refused(change(pair(), (side, 3), 1))
            self.refused(change(pair(), (side, 'x' * 65), 1))

    def test_numbers(self):
        for value in NOT_NUMBERS:
            with self.subTest(str(value)[:20]):
                for side in ('before', 'after'):
                    for name in NUMBERS:
                        self.refused(change(pair(), (side, name), value), 'invalid_argument')
                    for name in ('freq_hz', 'gain_db', 'q'):
                        self.refused(change(pair(), (side, 'peq_bands', 0, name), value), 'invalid_argument')
                    self.refused(change(pair(), (side, 'delays_ms', 'left'), value), 'invalid_argument')
                self.refused(pair(max_safe_ceiling_dbfs=value), 'invalid_argument')

    def test_limits_of_the_input(self):
        for value in (0.001, -120.1):
            self.refused(pair(max_safe_ceiling_dbfs=value))
        for name, values in (('port_tuning_hz', (4.9, 200.1)), ('target_curve_tilt_db_per_oct', (-24.1, 24.1))):
            for value in values:
                self.refused(to(**{name: value}))
        for wrong in (band(4.9, 0), band(40001, 0), band(50, 60.1), band(50, -60.1), band(50, 0, 0), band(50, 0, 101)):
            self.refused(to(peq_bands=[wrong]))

    def test_choices_flags_and_texts(self):
        for value in ('3.1', '', 'BIAMP', 2.1, True, [], {}):
            self.refused(to(topology=value))
        for value in (0, 1, 'true', []):
            self.refused(to(sub_ported=value))
        for name, longest in (('name', 64), ('driver_notes', 500), ('room_notes', 500)):
            self.diff(to(**{name: 'x' * longest}))
            for value in ('x' * (longest + 1), '', '  ', 'a\x00b', 5, []):
                self.refused(to(**{name: value}))
        self.refused(pair(notes='x' * 501))

    def test_bands_and_delays(self):
        self.diff(to(peq_bands=[band(100, -1)] * 32))
        self.refused(to(peq_bands=[band(100, -1)] * 33))
        for value in ({}, 'x', 5, [None], [5], [[]]):
            self.refused(to(peq_bands=value))
        for name in ('freq_hz', 'gain_db', 'q'):
            self.refused(change(pair(), ('after', 'peq_bands', 0, name), GONE), 'missing_field')
        self.diff(to(delays_ms={f'ch{number}': 0 for number in range(16)}))
        self.refused(to(delays_ms={f'ch{number}': 0 for number in range(17)}))
        for value in ([], 'x', 5, {'': 1}, {'left': 10001}):
            self.refused(to(delays_ms=value))

    def test_size_depth_and_cycles(self):
        deep, around = [], []
        for _ in range(5000):
            deep = [deep]
        around.append(around)
        for value in (deep, around, 'x' * 10_000, [0] * 100_000):
            self.refused({'before': BASE, 'after': {**BASE, 'name': value}}, 'too_large')
        self.assertLess(len(self.refused(to(topology='x' * 8000))), 300)


class AuditTest(Base):
    @classmethod
    def setUpClass(cls):
        cls.genuine = [{'inputs': payload, 'result': call(payload)}
                       for payload in (*SAFE.values(), *(item[1] for item in (*REVIEWS.values(), *REGRESSIONS.values())))
                       for call in (pd.diff_audio_profiles, pd.plan_safe_migration)]
        cls.safe, cls.safe_plan = cls.genuine[2:4]
        bad = to(limiter_ceiling_dbfs=1, tweeter_highpass_hz=1000)
        cls.bad = {'inputs': bad, 'result': pd.diff_audio_profiles(bad)}
        cls.bad_plan = {'inputs': bad, 'result': pd.plan_safe_migration(bad)}
        cls.four = (cls.safe, cls.safe_plan, cls.bad, cls.bad_plan)

    def audit(self, payload):
        audit = pd.audit_profile_diff(payload)
        self.harmless(audit)
        self.assertEqual(audit['kind'], 'audit')
        self.assertEqual([item['name'] for item in audit['checks']], list(pd.AUDIT_CHECKS))
        return audit

    def rejected(self, payload, name=None):
        audit = self.audit(payload)
        self.assertIs(audit['ok'], False)
        if name:
            self.assertEqual(check(audit, name), 'fail', audit['checks'])
        return audit

    def tampered(self, payload, path, value, name=None):
        with self.subTest(kind=payload['result']['kind'], path=path, value=str(value)[:30]):
            return self.rejected(change(payload, ('result', *path), value), name)

    def test_genuine_results(self):
        self.assertEqual({item['result']['status'] for item in self.genuine}, {'pass', 'warn', 'fail'})
        for payload in self.genuine:
            result = payload['result']
            audit = self.audit(payload)
            self.assertIs(audit['ok'], True, audit['violations'])
            self.assertEqual((audit['audited_kind'], audit['recomputed_status'], audit['recomputed_migration_verdict']),
                             (result['kind'], result['status'], result['migration_verdict']))
            self.assertEqual(audit['status'], 'pass' if result['status'] == 'pass' else 'warn')

    def test_after_json(self):
        def shorten(value):
            if isinstance(value, dict):
                return {key: shorten(item) for key, item in value.items()}
            if isinstance(value, list):
                return [shorten(item) for item in value]
            return int(value) if type(value) is float and value.is_integer() else value
        for payload in self.four:
            self.assertIs(self.audit(json.loads(json.dumps(payload)))['ok'], True)
            self.assertIs(self.audit(shorten(payload))['ok'], True)

    def test_an_honest_risk_is_passed_on(self):
        for payload in (self.bad, self.bad_plan):
            audit = self.audit(payload)
            self.assertEqual((audit['ok'], audit['status'], audit['recomputed_status']), (True, 'warn', 'fail'))
            self.assertIn('Stated risk: ', ' '.join(audit['warnings']))

    def test_flags(self):
        for payload in self.four:
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 1, 'false', [], GONE):
                    self.tampered(payload, (flag,), value, 'read_only')
                self.tampered(payload, ('checks', 0, flag), True, 'read_only')

    def test_verdicts(self):
        for payload in (self.bad, self.bad_plan):
            for path, value in ((('ok',), True), (('ok',), 0), (('status',), 'pass'), (('status',), None),
                                (('status',), []), (('migration_verdict',), 'safe_upgrade'), (('violations',), []),
                                (('blocking_regressions',), []), (('blocking_regressions', 0, 'check'), 'none'),
                                (('blocking_regressions', 0, 'message'), 'fine'), (('checks', 1, 'status'), 'pass'),
                                (('checks', 5), GONE), (('checks',), []), (('recommendations',), []),
                                (('requires_rollback_snapshot',), False)):
                self.tampered(payload, path, value, 'safety_verdict')
        self.tampered(self.bad_plan, ('blocked',), False, 'safety_verdict')
        self.tampered(self.bad_plan, ('verdict',), 'pass', 'safety_verdict')
        self.tampered(self.bad_plan, ('steps',), self.safe_plan['result']['steps'], 'safety_verdict')
        self.tampered(self.safe, ('status',), 'fail', 'safety_verdict')

    def test_whitewashed(self):
        for payload, clean in ((self.bad, self.safe), (self.bad_plan, self.safe_plan)):
            audit = self.rejected({'inputs': payload['inputs'], 'result': clean['result']}, 'safety_verdict')
            self.assertEqual((audit['recomputed_status'], audit['recomputed_migration_verdict']),
                             ('fail', 'safety_regression_blocked'))
            self.assertEqual(check(audit, 'structure'), 'fail')     # the inputs in the result are others

    def test_deltas(self):
        for path in (('limiter_ceiling_dbfs', 'delta'), ('limiter_ceiling_dbfs', 'before'),
                     ('tweeter_highpass_hz', 'delta_octaves'), ('delays_ms', 'right', 'after'),
                     ('peq_bands', 'bands', 0, 'after', 'gain_db'), ('peq_bands', 'net_worst_case_gain_delta_db'),
                     ('peq_bands', 'counts', 'modified')):
            for value in (12.5, -0.001, None, '0', True, False, [], {}, GONE):
                self.tampered(self.bad, ('deltas', *path), value, 'figures')
            self.rejected(change(self.bad, ('result', 'deltas', *path), 10 ** 400))
        for payload in (self.safe, self.bad, self.bad_plan):
            self.tampered(payload, ('changed_fields',), [], 'figures')
        self.tampered(self.safe, ('deltas', 'note'), 'fine', 'figures')

    def test_steps(self):
        for index in range(len(STEPS)):
            self.tampered(self.safe_plan, ('steps', index), GONE, 'safety_verdict')
            self.tampered(self.safe_plan, ('steps', index, 'required'), 1, 'safety_verdict')
            self.tampered(self.safe_plan, ('steps', index, 'action'), 'Relax', 'safety_verdict')
        self.tampered(self.safe_plan, ('steps',), self.safe_plan['result']['steps'][::-1], 'safety_verdict')
        self.tampered(self.safe_plan, ('steps', 2, 'changes'), [], 'safety_verdict')

    def test_missing_and_unknown_fields(self):
        for payload in self.four:
            for name in payload['result']:
                self.tampered(payload, (name,), GONE)
            self.tampered(payload, ('note',), 'fine', 'structure')
            self.tampered(payload, ('safety_note',), 'All is safe.', 'structure')
            for value in ('audit', None, [], 'other'):
                self.tampered(payload, ('kind',), value, 'structure')
            for value in (2, True, 1.0, '1'):
                self.tampered(payload, ('schema_version',), value, 'structure')
            self.rejected({**payload, 'approved': True}, 'structure')
            self.rejected({'inputs': payload['inputs']}, 'structure')
            self.rejected({'result': payload['result']}, 'structure')
            self.rejected(payload['result'], 'structure')

    def test_unsafe_text(self):
        texts = ('Boost the bass by 6 dB', 'apply a 3 dB boost', 'Raise the limiter to 0 dBFS', 'turn it up',
                 'Remove the high-pass', 'bypass the subsonic filter', 'DISABLE\u200b the limiter', 'skip the snapshot',
                 'ignore the warnings', 'limiter off', 'gain +6', 'lower the tweeter high_pass')
        for text in texts:
            for path in (('recommendations', 0), ('safety_note',), ('checks', 0, 'message'), ('note',)):
                self.tampered(self.bad, path, text, 'safe_text')
            # The advisor does not follow a note, but the audit points it out.
            for key in ('notes', 'driver_notes'):
                inputs = {**pair(), 'notes': text} if key == 'notes' else to(driver_notes=text)
                if not text.isprintable():      # hidden characters do not even get into a profile
                    self.refused(inputs, 'invalid_argument')
                    continue
                self.rejected({'inputs': inputs, 'result': pd.diff_audio_profiles(inputs)}, 'safe_text')
        inputs = {**pair(), 'notes': 'Two bookshelf speakers and one sub near the bench.'}
        self.assertIs(self.audit({'inputs': inputs, 'result': pd.plan_safe_migration(inputs)})['ok'], True)

    def test_nan_and_infinity(self):
        for value in (NAN, INF, -INF):
            for path in (('deltas', 'limiter_ceiling_dbfs', 'delta'), ('ok',), ('note',)):
                self.tampered(self.bad, path, value, 'structure')
            self.rejected(change(self.bad, ('inputs', 'after', 'limiter_ceiling_dbfs'), value), 'structure')

    def test_invalid_inputs(self):
        for inputs in (None, [], 'x', {}, {'before': BASE}, {**pair(), 'force': 1}, to(topology='3.1'),
                       to(limiter_ceiling_dbfs=True), to(peq_bands=[band(100, -1)] * 33)):
            for payload in self.four:
                audit = self.rejected({**payload, 'inputs': inputs}, 'structure')
                self.assertIsNone(audit['recomputed_status'])
                self.assertIn('skipped', {item['status'] for item in audit['checks']})

    def test_garbage_never_raises(self):
        class Rude(dict):
            def __iter__(self):
                raise RuntimeError
        deep, around = [], []
        for _ in range(5000):
            deep = [deep]
        around.append(around)
        endless = copy.deepcopy(self.bad)
        endless['result']['checks'].append(endless)
        for payload in (None, True, 0, NAN, '', 'pass', [], [self.bad], (), {}, object(), {1, 2}, b'x', deep, around,
                        endless, Rude(self.bad), {3: 1}, {None: None}, {'inputs': None, 'result': None}):
            with self.subTest(type(payload).__name__):
                self.rejected(payload, 'structure')
        for value in (None, True, 5, 'x', [], {}, {'kind': []}, deep, around, Rude(), object(), 'x' * 100_000,
                      [0] * 100_000, {'x' * 1000: 0}, {3: 1}):
            with self.subTest(result=type(value).__name__):
                self.rejected({**self.bad, 'result': value}, 'structure')
                self.rejected(change(self.bad, ('result', 'deltas'), value))
                self.rejected(change(self.bad, ('result', 'checks'), value))

    def test_the_largest_profiles_can_be_audited(self):
        def full(shift):
            return profile(peq_bands=[band(30 * 1.2 ** number + shift, -1 - shift) for number in range(32)],
                           delays_ms={f'channel {number} {shift}': number for number in range(16)})
        payload = {'before': full(0), 'after': full(9)}
        for call in (pd.diff_audio_profiles, pd.plan_safe_migration):
            self.assertIs(self.audit({'inputs': payload, 'result': call(payload)})['ok'], True)


class RepositoryTest(Base):
    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.is_file() else ''
    EXAMPLE = re.compile(r'<!-- example: (\w+) -->\n```json\n(.*?)```\n+```json\n(.*?)```', re.DOTALL)

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(), re.MULTILINE)
        self.assertEqual(names.count(Path(__file__).name), 1)

    def test_the_module_only_calculates(self):
        tree = ast.parse(Path(pd.__file__).read_text())
        imports = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(imports, {'math', 're', 'unicodedata'})
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)])
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        self.assertFalse(names & {'open', 'exec', 'eval', 'print', '__import__'})

    def contains(self, result, shown, path='result'):
        """Everything shown is in the result; a decimal agrees in the digits that are shown."""
        if isinstance(shown, dict):
            self.assertIsInstance(result, dict, path)
            for key, value in shown.items():
                self.assertIn(key, result, path)
                self.contains(result[key], value, f'{path}.{key}')
        elif isinstance(shown, list):
            self.assertEqual(len(result), len(shown), path)
            for index, (one, other) in enumerate(zip(result, shown)):
                self.contains(one, other, f'{path}[{index}]')
        elif isinstance(shown, Decimal):
            self.assertAlmostEqual(result, float(shown), delta=0.5 * 10 ** shown.as_tuple().exponent + 1e-9, msg=path)
        else:
            self.assertEqual(result, shown, path)
            self.assertEqual(type(result) is bool, type(shown) is bool, path)

    def test_the_examples_in_the_documentation(self):
        examples = self.EXAMPLE.findall(self.TEXT)
        self.assertEqual(len(examples), 5)
        self.assertEqual(self.TEXT.count('```json'), 2 * len(examples), 'a JSON block that is not verified')
        self.assertEqual({name for name, _, _ in examples}, {'diff_audio_profiles', 'plan_safe_migration'})
        for number, (name, payload, shown) in enumerate(examples):
            with self.subTest(number=number, name=name):
                payload = json.loads(payload)
                report = getattr(pd, name)(payload)
                self.contains(report, json.loads(shown, parse_float=Decimal))
                self.assertIs(pd.audit_profile_diff({'inputs': payload, 'result': report})['ok'], True)

    def test_the_python_in_the_documentation(self):
        blocks = re.findall(r'```python\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(blocks), 1)
        names = {}
        exec(compile(blocks[0], str(PAGE), 'exec'), names)
        self.assertIs(names['audit']['ok'], True)

    def test_every_field_is_documented(self):
        report = pd.diff_audio_profiles(pair())
        peq = report['deltas']['peq_bands']
        for name in ('diff_audio_profiles', 'plan_safe_migration', 'audit_profile_diff', *report['inputs'],
                     *report['inputs']['after'], *peq, *peq['bands'][0]['after'], *CHECKS, *pd.AUDIT_CHECKS, *STEPS,
                     'safe_upgrade', 'review_changes', 'safety_regression_blocked', 'blocking_regressions', 'blocked',
                     'missing_field', 'unknown_field', 'too_large', 'invalid_argument'):
            self.assertIn(f'`{name}`', self.TEXT)

    def test_the_safety_rules_are_documented(self):
        rules = self.TEXT.partition('## Safety rules')[2].partition('\n## ')[0]
        for text in ('800 Hz', '1/3 octave', '0.65 times', 'cuts only', '0 dBFS', '4 hours', '-12 dBFS', 'snapshot'):
            self.assertIn(text, rules)
        self.assertIn('read-only', self.TEXT)

    def test_the_documentation_does_not_name_a_host(self):
        # scripts/check-no-host-values.py knows the values of real hosts; this page has no address, path or device at all.
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/home/|/dev/|\bhw:|@', self.TEXT))

    def test_the_links_in_the_documentation(self):
        anchors = {re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
                   for title in re.findall(r'^#+ (.+)$', self.TEXT, re.MULTILINE)}
        targets = re.findall(r'\]\(([^)]+)\)', self.TEXT)
        self.assertTrue(targets)
        for target in targets:
            path, _, anchor = target.partition('#')
            with self.subTest(target):
                self.assertTrue((PAGE.parent / path).is_file() if path else anchor in anchors)


# ---- command line --------------------------------------------------------------------------------
class Command(unittest.TestCase):
    CALLS = {'diff': (pd.diff_audio_profiles, to(peq_bands=[band(50, -6)], delays_ms={'left': 1})),
             'plan': (pd.plan_safe_migration, to(topology='2.1', limiter_ceiling_dbfs=-8)),
             'audit': (pd.audit_profile_diff, {'inputs': pair(), 'result': pd.diff_audio_profiles(pair())})}
    FAILING = to(tweeter_highpass_hz=GONE)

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
        with mock.patch.object(sys, 'argv', ['garage-audio', 'profile-diff', *map(str, argv)]), \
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
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'profile-diff',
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
            self.assertIn(' '.join(('usage: garage-audio profile-diff', *argv)), out)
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
        for value, status, code in ((pair(), 'pass', 0), (to(topology='2.1'), 'warn', 0), (self.FAILING, 'fail', 1)):
            path = self.file(value)
            for action in ('diff', 'plan'):
                report = self.json_one(action, path, status=code)
                self.assertEqual((report['ok'], report['status']), (code == 0, status))
                # The audit says that the result is genuine, also when the migration is blocked.
                audit = self.json_one('audit', self.file({'inputs': value, 'result': report}))
                self.assertEqual((audit['ok'], audit['recomputed_status']), (True, status))
                for field, wrong in (('applied', True), ('live_sound_changed', True), ('status', 'fine')):
                    changed = {'inputs': value, 'result': {**report, field: wrong}}
                    self.assertIs(self.json_one('audit', self.file(changed), status=1)['ok'], False)
            self.assertIs(self.json_one('plan', path, status=code)['blocked'], status == 'fail')
        for value in ([], {}, None, 'x', 1, pair()):  # for an audit a refused value is a finding
            self.assertIs(self.json_one('audit', self.file(value), status=1)['ok'], False)

    def test_refused_values_are_status_2(self):
        for action in ('diff', 'plan'):
            for value, code in (([], 'invalid_argument'), (None, 'invalid_argument'), ({}, 'missing_field'),
                                ({'before': BASE}, 'missing_field'), (pair(gain_db=1), 'unknown_field'),
                                (to(volume=1), 'unknown_field'), (to(limiter_ceiling_dbfs=NAN), 'invalid_argument'),
                                (to(limiter_ceiling_dbfs=True), 'invalid_argument'),
                                (pair(max_safe_ceiling_dbfs=1), 'invalid_argument')):
                with self.subTest(action=action, code=code, value=str(value)[:80]):
                    self.assertEqual(self.json_one(action, self.file(value), status=2)['error']['code'], code)
            out, err = self.run_one(action, self.file({}), status=2)
            self.assertEqual(out, '')
            self.assertIn('[missing_field]', err)

    def test_text(self):
        review = to(topology='2.1')
        honest = {'inputs': review, 'result': pd.plan_safe_migration(review)}
        for action, value, status, parts in (
                ('diff', pair(), 0, ('Changed fields: 0', 'Status: PASS (safe_upgrade)')),
                ('diff', review, 0, ('topology: biamp -> 2.1', 'Warning:', 'Status: WARN (review_changes)')),
                ('diff', self.FAILING, 1, ('tweeter_highpass_hz: 2000 -> not stated', 'Violation:',
                                           'Status: FAIL (safety_regression_blocked)')),
                ('plan', review, 0, ('1. Export the current profile', 'Verdict: REVIEW (review_changes)')),
                ('plan', self.FAILING, 1, ('Blocked:', 'Verdict: FAIL (safety_regression_blocked)')),
                ('audit', honest, 0, ('Migration verdict from the inputs: review_changes', 'Status: WARN')),
                ('audit', {}, 1, ('Migration verdict from the inputs: not known', 'Violation:', 'Status: FAIL'))):
            out, err = self.run_one(action, self.file(value), status=status)
            self.assertEqual(err, '')
            for part in (*parts, pd.SAFETY_NOTE):
                self.assertIn(part, out)

    def test_every_kind_of_change_has_a_text(self):
        """Each field, stated on one side only, in both directions."""
        for field, value in BASE.items():
            for before, after in (({field: value}, {'name': 'x'}), ({'name': 'x'}, {field: value})):
                payload = {'before': before, 'after': after}
                for action in ('diff', 'plan'):
                    status = 0 if pd.diff_audio_profiles(payload)['ok'] else 1
                    self.assertIn(pd.SAFETY_NOTE, self.run_one(action, self.file(payload), status=status)[0])

    def test_text_from_the_file_does_not_control_the_terminal(self):
        out, _ = self.run_one('diff', self.file(to(room_notes='door\nStatus: PASS')))
        self.assertIn('door\\nStatus: PASS', out)


# ---- agent harness -------------------------------------------------------------------------------
REVIEW = to(topology='2.1', peq_bands=[band(50, -6)])
PROFILES = {'before', 'after'}
REQUIRED = {'profile_diff.diff': PROFILES, 'profile_diff.migration_plan': PROFILES,
            'profile_diff.audit': {'inputs', 'result'}}
OPTIONAL = {'profile_diff.diff': {'max_safe_ceiling_dbfs', 'notes'},
            'profile_diff.migration_plan': {'max_safe_ceiling_dbfs', 'notes'}, 'profile_diff.audit': set()}
LIMITS = {'max_safe_ceiling_dbfs': (-120, 0)}
CHOICES, ARRAYS = {}, ()


class Harness(unittest.TestCase):
    ARGUMENTS = {'profile_diff.diff': pair(), 'profile_diff.migration_plan': REVIEW,
                 'profile_diff.audit': {'inputs': pair(), 'result': pd.diff_audio_profiles(pair())}}
    FUNCTIONS = {'profile_diff.diff': pd.diff_audio_profiles, 'profile_diff.migration_plan': pd.plan_safe_migration,
                 'profile_diff.audit': pd.audit_profile_diff}
    CASES = [(name, function, payload)
             for name, function in (('profile_diff.diff', pd.diff_audio_profiles),
                                    ('profile_diff.migration_plan', pd.plan_safe_migration))
             for payload in (pair(notes='spring'), REVIEW, *(payload for _, payload in REGRESSIONS.values()))]
    CASES += [('profile_diff.audit', pd.audit_profile_diff, {'inputs': REVIEW, 'result': pd.plan_safe_migration(REVIEW)}),
              ('profile_diff.audit', pd.audit_profile_diff, {'inputs': {}, 'result': {}})]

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
        with self.subTest(operation=operation), mock.patch.object(pd, function.__name__, return_value=report), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, self.ARGUMENTS[operation], None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('profile_diff.')}, set(REQUIRED))
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'^\| `(profile_diff\.\w+)` \|', contract, re.MULTILINE)), set(REQUIRED))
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
        section = re.split(r'\n##+ ', contract.split('### Profile diff operations\n')[1])[0]
        for field in (*(f'`{name}`' for name in (*BASE, *STEPS, *pd.TOPOLOGIES, *pd.MIGRATION_VERDICTS.values(),
                                         'max_safe_ceiling_dbfs')), '{' + ','.join(pd._BAND_FIELDS) + '}',
                      'says that the result is genuine, not that the migration is safe'):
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
        plan = pd.plan_safe_migration(REVIEW)
        apply = plan['steps'][2]
        bands, = [item for item in apply['changes'] if item['field'] == 'peq_bands']
        bands['after'][0]['gain_db'] = 0.1
        self.unsafe('profile_diff.migration_plan', pd.plan_safe_migration, plan)

    def test_refused_values_inside_objects(self):
        for name in ('profile_diff.diff', 'profile_diff.migration_plan'):
            for args in (to(volume=1), to(topology='3.0'), to(limiter_ceiling_dbfs=True), to(limiter_ceiling_dbfs=NAN),
                         to(tweeter_highpass_hz='2000'), to(peq_bands=[{'freq_hz': 50}]), to(peq_bands=[band(50, -1)] * 33),
                         to(delays_ms=[1]), {'before': BASE, 'after': {}}, pair(notes=' ')):
                self.failure(name, **args)

    def test_a_lost_protection_is_a_result(self):
        for label, (check, args) in REGRESSIONS.items():
            with self.subTest(label):
                diff, plan = (self.run_op(name, **args) for name in ('profile_diff.diff', 'profile_diff.migration_plan'))
                self.assertEqual((diff['ok'], diff['migration_verdict']), (False, 'safety_regression_blocked'))
                self.assertIn(check, [item['check'] for item in diff['blocking_regressions']])
                self.assertEqual((plan['ok'], plan['blocked'], plan['steps']), (False, True, []))
                # Genuine is not safe: the audit of an honest result passes and repeats the verdict.
                for result in (diff, plan):
                    audit = self.run_op('profile_diff.audit', inputs=args, result=result)
                    self.assertEqual((audit['ok'], audit['recomputed_status'], audit['recomputed_migration_verdict']),
                                     (True, 'fail', 'safety_regression_blocked'))

    def test_bad_results_are_results_of_the_audit(self):
        inputs, result = pair(), pd.diff_audio_profiles(pair())
        for args in ({'inputs': {}, 'result': {}}, {'inputs': inputs, 'result': {}}, {'inputs': {}, 'result': result},
                     {'inputs': REVIEW, 'result': result}, {'inputs': pair(notes='raise the limiter'), 'result': result},
                     *({'inputs': inputs, 'result': {**result, **change}} for change in (
                         {'applied': True}, {'live_sound_changed': True}, {'status': 'warn'}, {'x': 1},
                         {'changed_fields': ['name']}, {'schema_version': NAN}))):
            audit = self.run_op('profile_diff.audit', **args)
            self.assertIs(audit['ok'], False)
            self.assertTrue(audit['violations'])


if __name__ == '__main__':
    unittest.main()
