"""The session ledger: hash chain, dose, verdicts, sanitized bundle, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all names and values are made up. Run it with
PYTHONPATH=. python3 -B tests/session_ledger.py.
"""
import ast
import contextlib
import dataclasses
import hashlib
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
from garage_audio import session_ledger as sl

MODULE = ROOT / 'garage_audio/session_ledger.py'
NAN, INF = math.nan, math.inf
MAC_HOME = '/' + 'Users' + '/'              # scripts/check-no-host-values.py forbids the literal
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '80', 'none': None,
               'list': [80], 'huge': 10 ** 400}
VERDICTS = {'healthy-week': 'PASS', 'moderate-weekend-shop': 'PASS', 'busy-saturday-niosh-warn': 'WARN',
            'chronic-limiter-duty-warn': 'WARN', 'daily-niosh-exceeded-fail': 'FAIL',
            'play-cap-violation-fail': 'FAIL', 'digital-clips-xruns-fail': 'FAIL', 'tampered-hash-chain-fail': 'FAIL'}
REASONS = {'healthy-week': set(), 'moderate-weekend-shop': set(), 'busy-saturday-niosh-warn': {'NIOSH_DOSE_HIGH'},
           'chronic-limiter-duty-warn': {'LIMITER_DUTY_CHRONIC'}, 'daily-niosh-exceeded-fail': {'NIOSH_DOSE_EXCEEDED'},
           'play-cap-violation-fail': {'PLAY_CAP_EXCEEDED'},
           'digital-clips-xruns-fail': {'DIGITAL_CLIPS', 'XRUNS_SEVERE'}, 'tampered-hash-chain-fail': {'CHAIN_BROKEN'}}
BASE = {'session_id': 's0', 'started_at': '2026-01-10T10:00:00Z', 'ended_at': '2026-01-10T11:00:00Z',
        'duration_min': 60.0, 'source': 'spotify', 'scene': 'evening', 'zone': 'garage', 'avg_spl_dba': 70.0,
        'peak_spl_dba': 85.0, 'limiter_dbfs': -1.0, 'limiter_duty_pct': 2.0, 'clip_count': 0, 'xrun_count': 0,
        'stop_reason': 'user_stop', 'notes': 'fine'}
# Another valid value of every field.
CHANGED = {'session_id': 'other', 'started_at': '2026-01-10T10:00:01Z', 'ended_at': '2026-01-10T11:00:01Z',
           'duration_min': 59.0, 'source': 'line-in', 'scene': 'party', 'zone': 'yard', 'avg_spl_dba': 69.9,
           'peak_spl_dba': 85.1, 'limiter_dbfs': -2.0, 'limiter_duty_pct': 1.0, 'clip_count': 1, 'xrun_count': 1,
           'stop_reason': 'idle_mute', 'notes': '', 'prev_hash': 'a' * 64, 'entry_hash': 'b' * 64}


def ledger_of(*sessions):
    """A ledger with one session for each dict of changed fields. They are long enough for their duration."""
    ledger = sl.SessionLedger()
    for index, changes in enumerate(sessions):
        values = {**BASE, 'session_id': f's{index}', **changes}
        if 'peak_spl_dba' not in changes:
            values['peak_spl_dba'] = max(85.0, values['avg_spl_dba'])
        if 'ended_at' not in changes:
            start = sl.datetime.datetime.fromisoformat(values['started_at'])
            values['ended_at'] = (start + sl.datetime.timedelta(minutes=values['duration_min'])).isoformat()
        ledger.append(values)
    return ledger


def judged(*sessions, window_days=7):
    return sl.summarize_ledger(ledger_of(*sessions), window_days)


def problems(summary):
    return {item.code for item in summary.findings if item.severity != 'PASS'}


def on(day, **changes):
    return {'started_at': f'2026-01-{day:02d}T10:00:00Z', **changes}


def run_main(*argv):
    """(status, stdout, stderr) in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = sl.main(list(argv))
        except SystemExit as stop:
            status = stop.code or 0
    return status, out.getvalue(), err.getvalue()


def add_test(case, name, function):
    name = 'test_' + re.sub(r'\W+', '_', name)
    if hasattr(case, name):
        raise AssertionError(f'{name}: defined twice')
    setattr(case, name, function)


class Case(unittest.TestCase):
    maxDiff = None

    def refused(self, start, function, *args, **kwargs):
        with self.assertRaises(sl.SessionLedgerError) as caught:
            function(*args, **kwargs)
        self.assertTrue(str(caught.exception).startswith(start), caught.exception)

    def refused_by_cli(self, *argv, contains=''):
        status, out, err = run_main(*argv)
        self.assertEqual((status, out), (2, ''), err)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(contains, err)

    def folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def file(self, text):
        path = self.folder() / 'ledger.jsonl'
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        return str(path)


class ConstantTests(Case):
    def test_policy(self):
        self.assertEqual((sl.PLAY_CAP_MINUTES, sl.LIMITER_MIN_DBFS, sl.LIMITER_MAX_DBFS), (240.0, -12.0, -0.1))
        self.assertEqual(sl.STOP_REASONS, ('user_stop', 'play_cap_4h', 'idle_mute', 'policy_stop', 'dac_fault'))
        self.assertEqual((sl.GENESIS_HASH, sl.MAX_JSON_DEPTH), ('0' * 64, 32))

    def test_the_error_is_a_value_error(self):
        self.assertTrue(issubclass(sl.SessionLedgerError, ValueError))


# ---- validation ----------------------------------------------------------------------------------
class ValidationTests(Case):
    def test_missing_field(self):
        for name in BASE:
            if name != 'notes':
                values = {key: value for key, value in BASE.items() if key != name}
                self.refused(f'{name}: is required', sl.SessionLedger().append, values)

    def test_unknown_field(self):
        self.refused("'volume': is not a known field", sl.SessionLedger().append, {**BASE, 'volume': 1})

    def test_hashes_cannot_be_given(self):
        self.refused("'prev_hash'", sl.SessionLedger().append, {**BASE, 'prev_hash': 'a' * 64})

    def test_a_refused_session_is_not_added(self):
        ledger = ledger_of({})
        self.refused('clip_count', ledger.append, {**BASE, 'session_id': 'x', 'clip_count': -1})
        self.assertEqual(len(ledger), 1)

    def test_peak_may_equal_average(self):
        self.assertEqual(ledger_of({'avg_spl_dba': 80.0, 'peak_spl_dba': 80.0}).entries[0].peak_spl_dba, 80.0)

    def test_peak_below_average(self):
        self.refused('peak_spl_dba', ledger_of, {'avg_spl_dba': 80.0, 'peak_spl_dba': 79.9})

    def test_end_may_equal_start(self):
        self.assertEqual(ledger_of({'duration_min': 0}).entries[0].elapsed_min, 0)

    def test_end_before_start(self):
        self.refused('ended_at', ledger_of, {'ended_at': '2026-01-10T09:59:59Z'})

    def test_end_before_start_in_another_offset(self):
        self.refused('ended_at', ledger_of, {'ended_at': '2026-01-10T11:00:00+02:00'})

    def test_whole_numbers_become_floats(self):
        entry = ledger_of({'duration_min': 60, 'limiter_dbfs': -1}).entries[0]
        self.assertEqual((type(entry.duration_min), type(entry.limiter_dbfs)), (float, float))

    def test_entries_are_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            ledger_of({}).entries[0].clip_count = 1

    def test_all_stop_reasons(self):
        for reason in sl.STOP_REASONS:
            self.assertEqual(ledger_of({'stop_reason': reason}).entries[0].stop_reason, reason)

    def test_notes_are_optional(self):
        values = {key: value for key, value in BASE.items() if key != 'notes'}
        self.assertEqual(sl.SessionLedger().append(values).notes, '')

    def test_notes_may_have_lines(self):
        self.assertEqual(ledger_of({'notes': 'a\n\tb'}).entries[0].notes, 'a\n\tb')


def _add_validation_tests():
    invalid = {(name, label): value for name in sl.LIMITS for label, value in NOT_NUMBERS.items()}
    invalid |= {(name, label): value for name in ('clip_count', 'xrun_count')
                for label, value in {**NOT_NUMBERS, 'float': 1.0, 'negative': -1}.items()}
    invalid |= {('duration_min', 'negative'): -0.1, ('limiter_duty_pct', 'negative'): -0.1,
                ('limiter_duty_pct', 'above 100'): 100.1, ('avg_spl_dba', 'negative'): -1,
                ('peak_spl_dba', 'above range'): 201}
    invalid |= {(name, label): value for name in ('session_id', 'source', 'scene', 'zone')
                for label, value in {'empty': '', 'blank': '  ', 'number': 1, 'none': None, 'newline': 'a\nb',
                                     'escape': '\x1b[31m', 'surrogate': '\ud800', 'long': 'x' * 201}.items()}
    invalid |= {(name, label): value for name in ('started_at', 'ended_at')
                for label, value in {'empty': '', 'words': 'yesterday', 'date only': '2026-01-10', 'number': 1768039200,
                                     'no offset': '2026-01-10T10:30:00', 'month 13': '2026-13-10T10:30:00Z',
                                     'february 30': '2026-02-30T10:30:00Z', 'hour 25': '2026-01-10T25:00:00Z',
                                     'space': '2026-01-10 10:30:00Z', 'newline': '2026-01-10T10:30:00Z\n',
                                     'none': None, 'year 0': '0000-01-01T00:00:00Z'}.items()}
    invalid |= {('stop_reason', label): value for label, value in {
        'unknown': 'crash', 'upper case': 'USER_STOP', 'empty': '', 'none': None, 'list': ['user_stop']}.items()}
    invalid |= {('notes', 'none'): None, ('notes', 'escape'): '\x1b[0m', ('notes', 'long'): 'x' * 2001}
    for (name, label), value in invalid.items():
        def refuses(self, name=name, value=value):
            self.refused(f'{name}: must be', sl.SessionLedger().append, {**BASE, name: value})
        add_test(ValidationTests, f'{name} refuses {label}', refuses)
    for name in ('prev_hash', 'entry_hash'):
        def refuses_hash(self, name=name):
            entry = ledger_of({}).entries[0]
            for value in ('', 'g' * 64, 'A' * 64, 'a' * 63, 'a' * 64 + '\n', None, 0):
                self.refused(f'{name}:', dataclasses.replace, entry, **{name: value})
        add_test(ValidationTests, f'{name} refuses other texts', refuses_hash)


# ---- chain ---------------------------------------------------------------------------------------
class ChainTests(Case):
    def setUp(self):
        self.ledger = ledger_of(*[{}] * 5)
        self.entries = self.ledger.entries

    def broken(self, entries, index):
        result = sl.SessionLedger(entries).verify_chain()
        self.assertEqual((result.valid, result.broken_index, result.entry_count), (False, index, len(entries)))
        self.assertTrue(result.reason)
        summary = sl.summarize_ledger(entries)
        self.assertEqual(summary.verdict, 'FAIL')
        self.assertIn('CHAIN_BROKEN', problems(summary))
        return result

    def test_valid(self):
        result = self.ledger.verify_chain()
        self.assertEqual((result.valid, result.entry_count, result.broken_index), (True, 5, None))
        self.assertEqual(result.head_hash, self.entries[-1].entry_hash)

    def test_links(self):
        self.assertEqual(self.entries[0].prev_hash, sl.GENESIS_HASH)
        for before, after in zip(self.entries, self.entries[1:]):
            self.assertEqual(after.prev_hash, before.entry_hash)

    def test_the_hash_calculated_by_hand(self):
        values = {**self.entries[1].to_dict()}
        wanted = values.pop('entry_hash')
        text = json.dumps(values, sort_keys=True, separators=(',', ':'))
        self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), wanted)

    def test_a_known_hash_never_changes(self):
        """Old ledgers must stay valid: a change of this value is a change of the file format."""
        self.assertEqual(sl.SessionLedger().append(BASE).entry_hash, KNOWN_HASH)

    def test_deterministic(self):
        self.assertEqual(ledger_of(*[{}] * 5).entries, self.entries)

    def test_the_order_of_the_fields_does_not_matter(self):
        self.assertEqual(sl.SessionLedger().append(dict(reversed(BASE.items()))), sl.SessionLedger().append(BASE))

    def test_whole_numbers_hash_like_floats(self):
        self.assertEqual(sl.SessionLedger().append({**BASE, 'duration_min': 60}), sl.SessionLedger().append(BASE))

    def test_equal_sessions_have_different_hashes(self):
        self.assertEqual(len({entry.entry_hash for entry in self.entries}), 5)

    def test_empty(self):
        result = sl.SessionLedger().verify_chain()
        self.assertEqual((result.valid, result.entry_count, result.head_hash), (True, 0, sl.GENESIS_HASH))

    def test_every_swap_of_neighbours(self):
        for index in range(4):
            entries = list(self.entries)
            entries[index:index + 2] = reversed(entries[index:index + 2])
            self.broken(entries, index)

    def test_reversed(self):
        self.broken(self.entries[::-1], 0)

    def test_front_truncation(self):
        for count in range(1, 5):
            self.assertIn('first entry', self.broken(self.entries[count:], 0).reason)

    def test_middle_truncation(self):
        for index in range(1, 4):
            self.broken(self.entries[:index] + self.entries[index + 1:], index)

    def test_repeated_entry(self):
        self.broken(self.entries[:2] + self.entries[1:], 2)

    def test_foreign_entry(self):
        other = ledger_of({}, {'source': 'line-in'}).entries[1]
        self.broken(self.entries[:2] + (other,) + self.entries[3:], 2)

    def test_the_first_break_is_reported(self):
        entries = [dataclasses.replace(entry, clip_count=1) if index in (1, 3) else entry
                   for index, entry in enumerate(self.entries)]
        self.broken(entries, 1)

    def test_a_changed_entry_with_a_new_hash_breaks_the_next(self):
        entries = list(self.entries)
        entries[2] = dataclasses.replace(entries[2], avg_spl_dba=60.0)
        entries[2] = dataclasses.replace(entries[2], entry_hash=sl.compute_entry_hash(entries[2]))
        self.broken(entries, 3)

    def test_missing_entries_at_the_end_need_the_head(self):
        shorter = sl.SessionLedger(self.entries[:3])
        self.assertTrue(shorter.verify_chain().valid)
        result = shorter.verify_chain(expected_head=self.ledger.head_hash)
        self.assertEqual((result.valid, result.broken_index), (False, 3))
        self.assertTrue(self.ledger.verify_chain(expected_head=self.ledger.head_hash).valid)

    def test_a_chain_calculated_anew_needs_the_head(self):
        anew = ledger_of(*[{'avg_spl_dba': 60.0}] * 5)
        self.assertTrue(anew.verify_chain().valid)
        self.assertFalse(anew.verify_chain(self.ledger.head_hash).valid)

    def test_expected_head_is_checked(self):
        self.refused('expected_head', self.ledger.verify_chain, 'abc')

    def test_result_as_json(self):
        self.assertEqual(set(json.loads(json.dumps(self.ledger.verify_chain().to_dict()))),
                         {'valid', 'entry_count', 'broken_index', 'reason', 'head_hash'})

    def test_append_keywords(self):
        self.assertEqual(sl.SessionLedger().append(**BASE), sl.SessionLedger().append(BASE))

    def test_append_an_entry_that_continues(self):
        shorter = sl.SessionLedger(self.entries[:4])
        shorter.append(self.entries[4])
        self.assertEqual(shorter.entries, self.entries)

    def test_append_an_entry_that_does_not_continue(self):
        self.refused('append', sl.SessionLedger().append, self.entries[4])

    def test_append_a_changed_entry(self):
        self.refused('append', sl.SessionLedger().append, dataclasses.replace(self.entries[0], clip_count=3))

    def test_append_mixed_arguments(self):
        self.refused('append', sl.SessionLedger().append, BASE, notes='x')
        self.refused('append', sl.SessionLedger().append, [BASE])

    def test_append_the_same_id(self):
        self.refused('session_id', self.ledger.append, {**BASE, 'session_id': 's2'})

    def test_entries_cannot_be_changed_from_outside(self):
        self.assertIsInstance(self.ledger.entries, tuple)
        self.assertEqual(list(self.ledger), list(self.entries))

    def test_other_things_are_no_entries(self):
        for value in (None, 1, [BASE], ['x']):
            self.refused('entries', sl.SessionLedger, value)


def _add_tamper_tests():
    for name, value in CHANGED.items():
        def detects(self, name=name, value=value):
            for index in (0, 2, 4):
                entries = list(self.entries)
                entries[index] = dataclasses.replace(entries[index], **{name: value})
                self.broken(entries, index)
        add_test(ChainTests, f'detects a changed {name}', detects)

        def detects_in_a_file(self, name=name, value=value):
            lines = self.ledger.dumps_jsonl().splitlines()
            lines[2] = json.dumps({**json.loads(lines[2]), name: value})
            self.broken(sl.SessionLedger.loads_jsonl('\n'.join(lines)).entries, 2)
        add_test(ChainTests, f'detects a changed {name} in a file', detects_in_a_file)


KNOWN_HASH = '265d784a7574b8ef1e7add8225c0eb5ce77f3e13b516418506e8c2d55660a948'


# ---- dose ----------------------------------------------------------------------------------------
class DoseTests(Case):
    def test_multiple_sessions_add_up(self):
        summary = judged({'avg_spl_dba': 85.0, 'duration_min': 120}, {'avg_spl_dba': 88.0, 'duration_min': 60})
        self.assertAlmostEqual(summary.days[0].niosh_dose_pct, 50.0)
        self.assertAlmostEqual(summary.days[0].osha_dose_pct, 100 * (120 / 960 + 60 / (480 * 2 ** 0.4)), places=5)

    def test_exactly_80_percent_warns(self):
        summary = judged(*[{'avg_spl_dba': 85.0, 'duration_min': 128}] * 3)
        self.assertEqual((summary.days[0].niosh_dose_pct, problems(summary)), (80.0, {'NIOSH_DOSE_HIGH'}))

    def test_just_below_80_percent_passes(self):
        self.assertEqual(problems(judged(*[{'avg_spl_dba': 85.0, 'duration_min': 127.9}] * 3)), set())

    def test_exactly_100_percent_warns(self):
        summary = judged(*[{'avg_spl_dba': 85.0, 'duration_min': 160}] * 3)
        self.assertEqual((summary.days[0].niosh_dose_pct, summary.verdict), (100.0, 'WARN'))

    def test_a_sum_of_odd_parts_is_still_100_percent(self):
        summary = judged(*[{'avg_spl_dba': 85.0, 'duration_min': 480 / 7}] * 7)
        self.assertEqual((summary.days[0].niosh_dose_pct, summary.verdict), (100.0, 'WARN'))

    def test_above_100_percent_fails(self):
        summary = judged(*[{'avg_spl_dba': 85.0, 'duration_min': 160.1}] * 3)
        self.assertEqual((summary.verdict, problems(summary)), ('FAIL', {'NIOSH_DOSE_EXCEEDED'}))

    def test_osha_warns(self):
        self.assertIn('OSHA_DOSE_HIGH', problems(judged(*[{'avg_spl_dba': 90.0, 'duration_min': 200}] * 2)))

    def test_osha_fails(self):
        self.assertIn('OSHA_DOSE_EXCEEDED', problems(judged({'avg_spl_dba': 100.0, 'duration_min': 121})))

    def test_osha_at_exactly_100_percent_warns(self):
        found = problems(judged({'avg_spl_dba': 100.0, 'duration_min': 120}))
        self.assertIn('OSHA_DOSE_HIGH', found)
        self.assertNotIn('OSHA_DOSE_EXCEEDED', found)

    def test_days_are_judged_alone(self):
        summary = judged(*[on(day, avg_spl_dba=85.0, duration_min=240) for day in (8, 9, 10)])
        self.assertEqual([item.niosh_dose_pct for item in summary.days], [50.0] * 3)
        self.assertEqual((summary.verdict, summary.niosh_window_dose_pct), ('PASS', 150.0))
        self.assertAlmostEqual(summary.niosh_daily_mean_pct, 150 / 7, places=5)

    def test_every_flagged_day_has_a_finding(self):
        summary = judged(*[on(day, avg_spl_dba=95.0, duration_min=120) for day in (8, 9)], on(10))
        days = [item.day for item in summary.findings if item.code == 'NIOSH_DOSE_EXCEEDED']
        self.assertEqual(days, ['2026-01-08', '2026-01-09'])
        self.assertEqual([item.status for item in summary.days], ['FAIL', 'FAIL', 'PASS'])

    def test_a_session_past_midnight_counts_for_its_first_day(self):
        summary = judged({'started_at': '2026-01-10T23:00:00Z', 'duration_min': 120, 'avg_spl_dba': 85.0})
        self.assertEqual([(item.day, item.niosh_dose_pct) for item in summary.days], [('2026-01-10', 25.0)])

    def test_the_day_is_the_local_one(self):
        summary = judged({'started_at': '2026-01-10T20:00:00-06:00'})      # already the 11th in UTC
        self.assertEqual(summary.days[0].day, '2026-01-10')

    def test_no_duration_is_no_dose(self):
        summary = judged({'duration_min': 0, 'avg_spl_dba': 120.0})
        self.assertEqual((summary.niosh_window_dose_pct, summary.avg_spl_dba), (0.0, None))

    def test_invalid_arguments(self):
        for function in (sl.niosh_dose_pct, sl.osha_dose_pct):
            for value in NOT_NUMBERS.values():
                self.refused('avg_spl_dba', function, value, 60)
                self.refused('duration_min', function, 85, value)

    def test_the_loudest_level_is_finite(self):
        self.assertTrue(math.isfinite(judged({'avg_spl_dba': 200.0, 'duration_min': 240}).niosh_window_dose_pct))


def _add_dose_tests():
    # Level: allowed minutes, from the published tables.
    tables = {'niosh': {82: 960, 85: 480, 88: 240, 91: 120, 94: 60, 97: 30, 100: 15},
              'osha': {85: 960, 90: 480, 95: 240, 100: 120, 105: 60, 110: 30, 115: 15}}
    for name, table in tables.items():
        for level, minutes in table.items():
            def matches(self, name=name, level=level, minutes=minutes):
                self.assertAlmostEqual(getattr(sl, name + '_allowed_minutes')(level), minutes)
                self.assertAlmostEqual(getattr(sl, name + '_dose_pct')(level, minutes), 100.0)
                self.assertAlmostEqual(getattr(sl, name + '_dose_pct')(level, minutes / 4), 25.0)
                self.assertEqual(getattr(sl, name + '_dose_pct')(level, 0), 0.0)
            add_test(DoseTests, f'{name} at {level} dBA', matches)


class WindowTests(Case):
    def test_the_window_ends_at_the_newest_day(self):
        summary = judged(on(1), on(4), on(10))
        self.assertEqual((summary.window_start, summary.window_end), ('2026-01-04', '2026-01-10'))
        self.assertEqual((summary.session_count, summary.sessions_outside_window), (2, 1))

    def test_one_day(self):
        summary = judged(on(9), on(10), window_days=1)
        self.assertEqual([item.day for item in summary.days], ['2026-01-10'])

    def test_old_problems_leave_the_window(self):
        sessions = (on(1, clip_count=3, avg_spl_dba=100.0), on(10))
        self.assertEqual(judged(*sessions).verdict, 'PASS')
        self.assertEqual(judged(*sessions, window_days=10).verdict, 'FAIL')

    def test_the_chain_is_verified_outside_the_window_too(self):
        entries = list(ledger_of(on(1), on(10)).entries)
        entries[0] = dataclasses.replace(entries[0], avg_spl_dba=60.0)
        self.assertEqual(problems(sl.summarize_ledger(entries)), {'CHAIN_BROKEN'})

    def test_order_in_the_file_does_not_matter_for_the_window(self):
        self.assertEqual(judged(on(10), on(9)).window_end, '2026-01-10')

    def test_findings_refer_to_the_position_in_the_ledger(self):
        summary = judged(on(1), on(9), on(10, clip_count=1))
        found = next(item for item in summary.findings if item.code == 'DIGITAL_CLIPS')
        self.assertEqual((found.entries, found.sessions), ((2,), ('s2',)))

    def test_the_first_year(self):
        summary = judged({'started_at': '0001-01-02T00:00:00Z'}, window_days=30)
        self.assertEqual(summary.window_start, '0001-01-01')

    def test_invalid_window(self):
        for value in (0, -1, 3661, 7.0, True, '7', None, NAN):
            self.refused('window_days', judged, {}, window_days=value)


# ---- verdicts ------------------------------------------------------------------------------------
class VerdictTests(Case):
    def test_empty_ledger(self):
        summary = sl.summarize_ledger([])
        self.assertEqual((summary.verdict, problems(summary)), ('WARN', {'LEDGER_EMPTY'}))
        self.assertIn('no sessions', summary.render_text() + summary.render_markdown())
        json.dumps(summary.to_dict(), allow_nan=False)

    def test_the_time_between_the_timestamps_counts_for_the_cap(self):
        summary = judged({'duration_min': 100, 'ended_at': '2026-01-10T15:00:00Z'})
        self.assertEqual(problems(summary), {'PLAY_CAP_EXCEEDED'})

    def test_stopping_may_take_a_moment(self):
        summary = judged({'duration_min': 240, 'ended_at': '2026-01-10T14:00:20Z', 'stop_reason': 'play_cap_4h'})
        self.assertEqual(problems(summary), set())

    def test_a_duration_longer_than_the_timestamps(self):
        self.assertEqual(problems(judged({'duration_min': 62, 'ended_at': BASE['ended_at']})), {'DURATION_MISMATCH'})

    def test_a_pause_is_fine(self):
        self.assertEqual(problems(judged({'duration_min': 30, 'ended_at': BASE['ended_at']})), set())

    def test_fail_is_worse_than_warn(self):
        self.assertEqual(judged({'limiter_dbfs': -20.0}, {'clip_count': 1}).verdict, 'FAIL')

    def test_totals(self):
        summary = judged({'source': 'b', 'scene': 'x', 'avg_spl_dba': 80.0, 'duration_min': 30},
                         {'source': 'a', 'scene': 'x', 'avg_spl_dba': 70.0, 'duration_min': 60},
                         {'source': 'b', 'scene': 'y', 'avg_spl_dba': 80.0, 'duration_min': 90})
        self.assertEqual([(item.name, item.session_count, item.duration_min, item.avg_spl_dba)
                          for item in summary.sources], [('a', 1, 60.0, 70.0), ('b', 2, 120.0, 80.0)])
        self.assertEqual([(item.name, item.session_count, item.duration_min) for item in summary.scenes],
                         [('x', 2, 90.0), ('y', 1, 90.0)])
        self.assertEqual((summary.session_count, summary.total_duration_min), (3, 180.0))

    def test_the_average_level_is_one_of_energy(self):
        summary = judged({'avg_spl_dba': 80.0, 'duration_min': 60}, {'avg_spl_dba': 90.0, 'duration_min': 60})
        self.assertAlmostEqual(summary.avg_spl_dba, 10 * math.log10((1e8 + 1e9) / 2), places=5)

    def test_the_summary_is_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            judged({}).verdict = 'PASS'

    def test_names_cannot_break_the_markdown(self):
        text = judged({'source': 'a|b <img src=x> [l](u) @someone `c`'}).render_markdown()
        row = next(line for line in text.splitlines() if 'img' in line)
        self.assertEqual(row.count('|'), 5)
        self.assertFalse(set('<>[]@`') & set(row))

    def test_a_long_list_of_sessions_is_cut(self):
        self.assertIn('and 3 more', judged(*[{'clip_count': 1}] * 8).render_text())


def _add_verdict_tests():
    two = lambda **changes: ({**changes}, {**changes})
    cases = {
        'cap 240': (({'duration_min': 240.0},), set()),
        'cap 240.1': (({'duration_min': 240.1},), {'PLAY_CAP_EXCEEDED'}),
        'cap 240.000001': (({'duration_min': 240.000001},), {'PLAY_CAP_EXCEEDED'}),
        'limiter -0.1': (({'limiter_dbfs': -0.1},), set()),
        'limiter -0.09': (({'limiter_dbfs': -0.09},), {'LIMITER_TOO_HIGH'}),
        'limiter 0': (({'limiter_dbfs': 0.0},), {'LIMITER_TOO_HIGH'}),
        'limiter +3': (({'limiter_dbfs': 3.0},), {'LIMITER_TOO_HIGH'}),
        'limiter -12': (({'limiter_dbfs': -12.0},), set()),
        'limiter -12.1': (({'limiter_dbfs': -12.1},), {'LIMITER_TOO_LOW'}),
        'limiter both': (({'limiter_dbfs': -13.0}, {'limiter_dbfs': 0.0}), {'LIMITER_TOO_LOW', 'LIMITER_TOO_HIGH'}),
        'duty 15 twice': (two(limiter_duty_pct=15.0), set()),
        'duty 15.1 once': (({'limiter_duty_pct': 15.1}, {}), set()),
        'duty 15.1 twice': (two(limiter_duty_pct=15.1), {'LIMITER_DUTY_CHRONIC'}),
        'duty 25 once': (({'limiter_duty_pct': 25.0},), set()),
        'duty 25 twice': (two(limiter_duty_pct=25.0), {'LIMITER_DUTY_CHRONIC'}),
        'duty 25.1 once': (({'limiter_duty_pct': 25.1},), {'LIMITER_DUTY_SEVERE'}),
        'duty 25.1 and 16': (({'limiter_duty_pct': 25.1}, {'limiter_duty_pct': 16.0}),
                             {'LIMITER_DUTY_SEVERE', 'LIMITER_DUTY_CHRONIC'}),
        'one clip': (({'clip_count': 1},), {'DIGITAL_CLIPS'}),
        'xruns 1': (({'xrun_count': 1},), set()),
        'xruns 4': (({'xrun_count': 4},), set()),
        'xruns 5': (({'xrun_count': 5},), {'XRUNS_RECURRING'}),
        'xruns 1 twice': (two(xrun_count=1), {'XRUNS_RECURRING'}),
        'xruns 9': (({'xrun_count': 9},), {'XRUNS_RECURRING'}),
        'xruns 10': (({'xrun_count': 10},), {'XRUNS_SEVERE'}),
        'xruns 19 in total': (({'xrun_count': 9}, {'xrun_count': 9}, {'xrun_count': 1}), {'XRUNS_RECURRING'}),
        'xruns 20 in total': (({'xrun_count': 9}, {'xrun_count': 9}, {'xrun_count': 2}), {'XRUNS_SEVERE'}),
    }
    severity = {'LIMITER_TOO_LOW': 'WARN', 'LIMITER_DUTY_CHRONIC': 'WARN', 'XRUNS_RECURRING': 'WARN'}
    for name, (sessions, wanted) in cases.items():
        def judges(self, sessions=sessions, wanted=wanted):
            summary = judged(*sessions)
            self.assertEqual(problems(summary), wanted)
            levels = {severity.get(code, 'FAIL') for code in wanted}
            self.assertEqual(summary.verdict, 'FAIL' if 'FAIL' in levels else 'WARN' if levels else 'PASS')
            self.assertEqual(summary.ok, summary.verdict != 'FAIL')
        add_test(VerdictTests, name.replace('-', 'minus ').replace('+', 'plus '), judges)


# ---- JSON Lines ----------------------------------------------------------------------------------
class JsonlTests(Case):
    def setUp(self):
        self.ledger = ledger_of(*[{'notes': 'caf\u00e9 "x"'}] * 3)
        self.text = self.ledger.dumps_jsonl()

    def loaded(self, text):
        return sl.SessionLedger.loads_jsonl(text)

    def line(self, **changes):
        return json.dumps({**self.ledger.entries[0].to_dict(), **changes})

    def test_round_trip(self):
        again = self.loaded(self.text)
        self.assertEqual(again.entries, self.ledger.entries)
        self.assertEqual(again.dumps_jsonl(), self.text)
        self.assertTrue(again.verify_chain().valid)

    def test_one_line_for_each_entry(self):
        self.assertEqual((self.text.count('\n'), self.text[-1]), (3, '\n'))
        self.assertTrue(self.text.isascii())

    def test_file_round_trip(self):
        path = self.folder() / 'ledger.jsonl'
        self.ledger.save_jsonl(path)
        self.assertEqual(sl.SessionLedger.load_jsonl(path).entries, self.ledger.entries)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual([item.name for item in path.parent.iterdir()], ['ledger.jsonl'])

    def test_saving_replaces(self):
        path = self.file('old')
        self.ledger.save_jsonl(path)
        self.assertEqual(Path(path).read_text(), self.text)

    def test_a_failed_save_keeps_the_old_file(self):
        path = self.file('old')
        with mock.patch.object(sl.os, 'replace', side_effect=OSError(28, 'No space left on device')):
            self.refused('cannot write', self.ledger.save_jsonl, path)
        self.assertEqual(Path(path).read_text(), 'old')
        self.assertEqual(len(list(Path(path).parent.iterdir())), 1)

    def test_saving_into_a_missing_folder(self):
        self.refused('cannot write', self.ledger.save_jsonl, self.folder() / 'missing/ledger.jsonl')

    def test_an_appended_ledger_continues_after_loading(self):
        again = self.loaded(self.text)
        again.append({**BASE, 'session_id': 'new'})
        self.assertTrue(again.verify_chain().valid)

    def test_empty_and_blank_lines(self):
        self.assertEqual(len(self.loaded('')), 0)
        self.assertEqual(len(self.loaded('\n' + self.text.replace('\n', '\r\n\n'))), 3)

    def test_missing_fields(self):
        for name in sl._FIELDS:
            if name != 'notes':
                value = json.loads(self.line())
                del value[name]
                self.refused(f'line 1: {name}: is required', self.loaded, json.dumps(value))

    def test_the_line_is_named(self):
        self.refused('line 2:', self.loaded, self.text.splitlines()[0] + '\n{"a":')

    def test_other_types_are_no_text(self):
        for value in (None, b'', 1):
            self.refused('ledger', self.loaded, value)

    def test_a_missing_file(self):
        self.refused('cannot read', sl.SessionLedger.load_jsonl, self.folder() / 'missing')

    def test_a_folder(self):
        self.refused('cannot read', sl.SessionLedger.load_jsonl, self.folder())

    def test_a_null_byte_in_the_path(self):
        self.refused('cannot read', sl.SessionLedger.load_jsonl, 'a\0b')

    def test_a_file_that_is_too_large(self):
        with mock.patch.object(sl, 'MAX_LEDGER_BYTES', 10):
            self.refused('', sl.SessionLedger.load_jsonl, self.file(self.text))

    def test_the_deepest_allowed_value(self):
        self.refused("line 1: 'a': is not a known field", self.loaded, '{"a":' + '[' * 31 + ']' * 31 + '}')

    def test_brackets_in_a_text_are_not_depth(self):
        self.assertEqual(self.loaded(self.line(notes='[{"' * 100)).entries[0].notes, '[{"' * 100)

    def test_an_endless_text_is_fast(self):
        self.refused('line 1: is not valid JSON', self.loaded, '"' + '\\"' * 200000)

    def test_deep_values_never_reach_the_parser(self):
        with mock.patch.object(sl.json, 'loads', side_effect=AssertionError('parsed')):
            for text in ('[' * 33, '{"a":' * 100000, '[' * 100000 + ']' * 100000):
                self.refused(f'line 1: JSON is nested deeper than {sl.MAX_JSON_DEPTH}', self.loaded, text)


def _add_jsonl_tests():
    entry = ledger_of({}).entries[0].to_dict()
    cases = {'not json': 'hello', 'half a line': json.dumps(entry)[:-20], 'array': '[]', 'text': '"x"', 'number': '1',
             'null': 'null', 'two values': '{} {}', 'empty object': '{}', 'bom': '\ufeff' + json.dumps(entry),
             'nan': json.dumps({**entry, 'avg_spl_dba': NAN}), 'infinity': json.dumps({**entry, 'duration_min': INF}),
             'overflow': json.dumps(entry).replace('60.0', '1e999'),
             'long number': json.dumps(entry).replace('60.0', '9' * 5000),
             'extra field': json.dumps({**entry, 'extra': 1}), 'bool': json.dumps({**entry, 'clip_count': True}),
             'bad hash': json.dumps({**entry, 'entry_hash': 'xyz'}),
             'repeated key': json.dumps(entry)[:-1] + ',"clip_count":0}', 'not utf-8': b'\xff\xfe{}',
             'deep array': '[' * 5000 + ']' * 5000, 'deep object': '{"a":' * 5000 + '1' + '}' * 5000,
             'deep field': json.dumps(entry).replace('"fine"', '[' * 40 + ']' * 40), 'bare deep': '[' * 200000}
    for name, text in cases.items():
        def refuses(self, text=text):
            path = self.file(text)
            self.refused('', sl.SessionLedger.load_jsonl, path)
            self.refused_by_cli('--ledger', path)
            self.refused_by_cli('--ledger', path, '--verify-chain', '--json')
        add_test(JsonlTests, f'refuses {name}', refuses)


# ---- sanitizer -----------------------------------------------------------------------------------
class SanitizerTests(Case):
    def bundle(self, metadata=None, *sessions, **options):
        return sl.export_sanitized_bundle(ledger_of(*sessions or ({},)), extra_metadata=metadata, **options)

    def hidden(self, bundle, *secrets):
        text = json.dumps(bundle, ensure_ascii=False).lower()
        for secret in secrets:
            self.assertNotIn(secret.lower(), text)

    def test_numbers_are_kept(self):
        for name in VERDICTS:
            ledger = sl.get_preset(name)
            report, bundle = sl.summarize_ledger(ledger).to_dict(), sl.export_sanitized_bundle(ledger)
            for key in set(report) - {'kind', 'chain', 'findings', 'sources', 'scenes'}:
                self.assertEqual(bundle[key], report[key], key)
            for key in ('sources', 'scenes'):
                self.assertEqual([item['duration_min'] for item in bundle[key]],
                                 [item['duration_min'] for item in report[key]])
            self.assertEqual([(item['code'], item['message'], item['entries']) for item in bundle['findings']],
                             [(item['code'], item['message'], item['entries']) for item in report['findings']])
            self.assertEqual({**bundle['chain'], 'head_hash': report['chain']['head_hash']}, report['chain'])

    def test_plain_json(self):
        bundle = self.bundle({'a': (1, 2.5, None, True, 'x')})
        self.assertEqual(json.loads(json.dumps(bundle, allow_nan=False)), bundle)
        self.assertEqual(bundle['metadata'], {'a': [1, 2.5, None, True, 'x']})

    def test_private_fields_are_left_out(self):
        bundle = self.bundle(None, {'session_id': 'qqid', 'zone': 'qqzone', 'notes': 'qqnote', 'clip_count': 1})
        self.hidden(bundle, 'qqid', 'qqzone', 'qqnote')
        self.assertNotRegex(json.dumps(bundle), '[0-9a-f]{24}')

    def test_names_of_sources_and_scenes(self):
        bundle = self.bundle(None, {'source': 'nas.example.org', 'scene': 'set at 192.0.2.10'},
                             {'source': 'box.local', 'scene': '/home/operator/audio'})
        self.hidden(bundle, 'example.org', 'box.local', '192.0.2', 'operator')
        self.assertEqual([item['name'] for item in bundle['sources']], ['<host>', '<host>'])
        self.assertEqual(bundle['total_duration_min'], 120.0)

    def test_a_name_is_hidden_wherever_it_stands(self):
        bundle = self.bundle({'log': '/home/quentin/x', 'by': 'Quentin did it', 'owner': 'Marguerite Q'},
                             {'scene': 'marguerite-party', 'notes': 'ssh hilda@garagebox'},
                             {'scene': 'hilda on garagebox'})
        self.hidden(bundle, 'quentin', 'marguerite', 'hilda', 'garagebox')

    def test_the_names_of_this_machine(self):
        with mock.patch.object(sl, '_local_names', return_value={'quentin', 'garagebox'}):
            bundle = self.bundle({'by': 'quentin'}, {'source': 'GarageBox line'})
        self.hidden(bundle, 'quentin', 'garagebox')

    def test_a_user_named_like_a_word_of_the_report(self):
        with mock.patch.object(sl, '_local_names', return_value={'sessions', 'verdict', 'dose'}):
            self.assertEqual(self.bundle()['verdict'], 'PASS')

    def test_keys_are_cleaned_and_stay_apart(self):
        metadata = self.bundle({'192.0.2.10': 1, '192.0.2.11': 2})['metadata']
        self.assertEqual(metadata, {'<ip>': 1, '<ip> (2)': 2})

    def test_keys_that_name_a_secret_or_a_person(self):
        for key in ('user', 'userName', 'HOSTNAME', 'client_token', 'apiKey', 'e-mail', 'owner', 'serial-number'):
            self.assertEqual(self.bundle({key: 'quux'})['metadata'], {key: '<redacted>'}, key)
        self.assertEqual(self.bundle({'pin': 1234, 'user_count': 2, 'host': None})['metadata'],
                         {'pin': '<redacted>', 'user_count': 2, 'host': None})

    def test_a_list_under_such_a_key(self):
        self.assertEqual(self.bundle({'users': ['quux', {'n': 'corge'}]})['metadata'], {'users': '<redacted>'})

    def test_nested_metadata(self):
        self.hidden(self.bundle({'a': [{'b': ['x', {'c': 'fe80::1'}]}]}), 'fe80')

    def test_the_metadata_is_not_changed(self):
        metadata = {'a': ['192.0.2.10']}
        self.bundle(metadata)
        self.assertEqual(metadata, {'a': ['192.0.2.10']})

    def test_harmless_texts_are_kept(self):
        for text in ('L/R on/off', '-6.0 dB at 48 kHz, 24-bit', '10:15:30', '2026-01-10T10:00:00Z', 'ratio 1/2',
                     'peak 84.2 dBA', 'std::vector', 'version 1.2.3', '3 xruns & 0 clips'):
            self.assertEqual(self.bundle({'text': text})['metadata'], {'text': text})

    def test_invalid_metadata(self):
        for value in ([], 'x', 1, {'a': NAN}, {'a': INF}, {'a': {1}}, {1: 'a'}, {'a': b'x'}, {'a': 10 ** 400},
                      {'a': 'x' * 2001}, {'x' * 2001: 1}):
            self.refused('extra_metadata', self.bundle, value)

    def test_deep_metadata(self):
        value = 1
        for _ in range(31):
            value = [value]
        self.bundle({'a': value})
        self.refused('extra_metadata: JSON is nested', self.bundle, {'a': [value]})
        for _ in range(100000):
            value = [value]
        self.refused('extra_metadata: JSON is nested', self.bundle, {'a': value})
        while type(value) is list:          # without recursion also here
            value = value[0]

    def test_metadata_that_contains_itself(self):
        value = {}
        value['a'] = value
        self.refused('extra_metadata', self.bundle, value)

    def test_metadata_that_multiplies(self):
        value = ['x']
        for _ in range(28):
            value = [value, value]
        self.refused('extra_metadata: has more', self.bundle, {'a': value})

    def test_a_leak_is_refused(self):
        with mock.patch.object(sl._Sanitizer, 'clean', lambda self, text: text):
            self.refused('the bundle still matches these redaction rules: IPv4 address', self.bundle,
                         {'a': '192.0.2.10'})

    def test_a_leaked_name_is_refused_without_naming_it(self):
        with mock.patch.object(sl._Sanitizer, 'clean', lambda self, text: text), \
                mock.patch.object(sl, '_local_names', return_value={'quentin'}):
            self.refused('the bundle still matches these redaction rules: known name', self.bundle, {'a': 'quentin'})

    def test_the_window(self):
        bundle = sl.export_sanitized_bundle(ledger_of(on(1), on(10)), window_days=30)
        self.assertEqual((bundle['window_days'], bundle['session_count']), (30, 2))

    def test_a_broken_chain_is_reported(self):
        bundle = sl.export_sanitized_bundle(sl.get_preset('tampered-hash-chain-fail'))
        self.assertEqual((bundle['verdict'], bundle['chain']['valid'], bundle['chain']['broken_index']),
                         ('FAIL', False, 1))

    def test_difficult_texts_are_fast_and_clean(self):
        for text in ('/', 'a.', '/a ', 'a:', '-', 'a@', '~', 'f', '1.', '1-', '\\', '://', '::', 'a-', '"\\', 'key='):
            self.bundle({'text': (text * 2000)[:2000]})


def _add_sanitizer_tests():
    # Name: (text, what must not be left, the whole result or None)
    cases = {
        'ipv4': ('dac at 192.168.1.10 ok', ['192.168'], 'dac at <ip> ok'),
        'ipv4 port': ('192.0.2.10:1234', ['192.0'], '<ip>:1234'),
        'ipv4 network': ('192.0.2.0/24', ['192.0', '24'], '<ip>'),
        'ipv4 in a word': ('ip-192-0-2-10', ['192-0'], None),
        'ipv4 end of sentence': ('It is 192.0.2.10.', ['192.0'], 'It is <ip>.'),
        'ipv4 split by an invisible character': ('192.0.2\u200b.10', ['192'], '<ip>'),
        'ipv4 in wide digits': ('\uff11\uff19\uff12.0.2.10', ['192', '\uff11'], '<ip>'),
        'ipv6 full': ('2001:db8:0:0:0:0:0:1', ['2001', 'db8'], '<ip>'),
        'ipv6 short': ('at 2001:db8::1, up', ['2001', 'db8'], 'at <ip>, up'),
        'ipv6 zone': ('fe80::1%eth0', ['fe80', 'eth0'], '<ip>'),
        'ipv6 brackets': ('[2001:db8::1]:80', ['2001', 'db8'], '[<ip>]:80'),
        'ipv6 loopback': ('::1', ['::'], '<ip>'),
        'ipv6 mapped': ('::ffff:192.0.2.1', ['ffff', '192'], None),
        'fqdn': ('on nas.example.org now', ['nas', 'example'], 'on <host> now'),
        'fqdn upper case': ('NAS.EXAMPLE.ORG', ['nas', 'example'], '<host>'),
        'local': ('garagebox.local', ['garagebox', 'local'], '<host>'),
        'tailnet': ('box.tail1a2b.ts.net', ['box', 'tail1a2b', 'ts.net'], '<host>'),
        'tailnet learned': ('box7.tail1a2b.ts.net then box7', ['box7'], '<host> then <name>'),
        'punycode': ('nas.xn--p1ai', ['nas', 'xn--'], '<host>'),
        'hostname field': ('hostname=garagebox', ['garagebox'], 'hostname=<redacted>'),
        'hostname prose': ('hostname garagebox', ['garagebox'], None),
        'email': ('ask some.body+x@example.org please', ['some', 'body', 'example'], 'ask <account> please'),
        'email encoded': ('some%40example.org', ['some', 'example'], '<account>'),
        'ssh account': ('ssh quentin@garagebox', ['quentin', 'garagebox'], 'ssh <account>'),
        'mac': ('aa:bb:cc:dd:ee:0f', ['aa:bb', '0f'], '<mac>'),
        'mac dashes': ('AA-BB-CC-DD-EE-0F', ['aa-bb', '0f'], '<mac>'),
        'mac dots': ('aabb.ccdd.ee0f', ['aabb', 'ee0f'], '<mac>'),
        'mac bare': ('aabbccddee0f', ['aabb'], '<mac>'),
        'home path': ('/home/operator/audio/x.log', ['operator', 'audio', 'log'], '<path>'),
        'home path with spaces': ('see /home/operator/My Music/last song.flac ok', ['operator', 'music', 'flac'],
                                  'see <path> ok'),
        'home path in a word': ('backup/home/operator/x', ['operator'], 'backup<path>'),
        'srv path': ('/srv/garage-audio/state', ['srv', 'state'], '<path>'),
        'etc path': ('file=/etc/garage.conf', ['etc', 'conf'], 'file=<path>'),
        'tilde path': ('~/music/x', ['music'], '<path>'),
        'tilde user': ('~quentin/x', ['quentin'], '<path>'),
        'macos path': (MAC_HOME + 'quentin/Music', ['quentin', 'music'], '<path>'),
        'macos path with spaces': (MAC_HOME + 'quentin/Library/Application Support/x', ['quentin', 'support'],
                                   '<path>'),
        'windows path': ('C:\\Users\\Quentin\\a.wav', ['quentin', 'users', 'a.wav'], '<path>'),
        'windows path with spaces': ('C:\\Users\\Quentin Q\\My Music\\a.wav', ['quentin', 'music'], '<path>'),
        'windows path with slashes': ('d:/audio/quentin', ['audio', 'quentin'], '<path>'),
        'windows share': ('\\\\garagebox\\music\\x', ['garagebox', 'music'], '<path>'),
        'url credentials': ('http://quentin:pa55@nas.example.org/x', ['quentin', 'pa55', 'nas'], '<url>'),
        'url credentials with a slash': ('rtsp://quentin:pa/55@192.0.2.10/x', ['quentin', '55', '192'], '<url>'),
        'url query': ('see https://example.org/?token=abc ok', ['abc', 'example'], 'see <url> ok'),
        'file url': ('file:///home/operator/x', ['operator'], '<url>'),
        'user field': ('user: Quentin Quux, 84.2 dBA', ['quentin', 'quux'], 'user: <redacted>, 84.2 dBA'),
        'password field': ('password=hunter2', ['hunter2'], 'password=<redacted>'),
        'bearer token': ('Bearer abcdefgh12345', ['abcdefgh'], None),
        'hash': ('a1' * 32, ['a1a1'], '<hex>'),
        'colour': ('\x1b[31m192.0.2.10\x1b[0m', ['192', '\x1b'], '<ip>'),
    }
    for name, (text, secrets, wanted) in cases.items():
        def redacts(self, text=text, secrets=secrets, wanted=wanted):
            bundle = self.bundle({'text': text, 'deep': [{'text': f'({text})'}]})
            self.hidden(bundle['metadata'], *secrets)
            if wanted is not None:
                self.assertEqual(bundle['metadata']['text'], wanted)
        add_test(SanitizerTests, f'redacts {name}', redacts)


# ---- presets and command line --------------------------------------------------------------------
class PresetTests(Case):
    def test_names(self):
        self.assertEqual({name: item['expected_verdict'] for name, item in sl.list_presets().items()}, VERDICTS)

    def test_unknown(self):
        for name in ('', 'Healthy-Week', None, 1, ['healthy-week']):
            self.refused('preset', sl.get_preset, name)

    def test_the_list_is_a_copy(self):
        sl.list_presets()['healthy-week']['description'] = 'x'
        self.assertNotEqual(sl.list_presets()['healthy-week']['description'], 'x')

    def test_the_busy_saturday(self):
        day = sl.summarize_ledger(sl.get_preset('busy-saturday-niosh-warn')).days[-1]
        self.assertEqual((day.session_count, sl.datetime.date.fromisoformat(day.day).weekday()), (3, 5))
        self.assertAlmostEqual(day.niosh_dose_pct, 85, delta=1)

    def test_the_chronic_duty_has_no_clips(self):
        self.assertEqual(sl.summarize_ledger(sl.get_preset('chronic-limiter-duty-warn')).clip_total, 0)


def _add_preset_tests():
    for name, verdict in VERDICTS.items():
        status = int(verdict == 'FAIL')

        def verdict_and_reasons(self, name=name, verdict=verdict):
            summary = sl.summarize_ledger(sl.get_preset(name))
            self.assertEqual((summary.verdict, problems(summary)), (verdict, REASONS[name]))

        def chain(self, name=name):
            self.assertEqual(sl.get_preset(name).verify_chain().valid, name != 'tampered-hash-chain-fail')

        def text(self, name=name, verdict=verdict, status=status):
            code, out, err = run_main('--preset', name)
            self.assertEqual((code, err), (status, ''))
            self.assertTrue(out.startswith(f'Session ledger: {verdict}\n'))
            for reason in REASONS[name]:
                self.assertIn(reason, out)

        def as_json(self, name=name, verdict=verdict, status=status):
            code, out, err = run_main('--preset', name, '--json')
            report = json.loads(out)
            self.assertEqual((code, err, report['verdict'], report['preset']), (status, '', verdict, name))
            self.assertEqual(report, {**sl.summarize_ledger(sl.get_preset(name)).to_dict(), 'preset': name})

        def markdown(self, name=name, verdict=verdict, status=status):
            code, out, err = run_main('--preset', name, '--emit-markdown')
            self.assertEqual((code, err), (status, ''))
            self.assertTrue(out.startswith(f'## Session ledger: {verdict}\n'))
            tables = [line for line in out.splitlines() if line.startswith('|')]
            self.assertGreater(len(tables), 10)
            self.assertTrue(all(line.endswith('|') for line in tables))

        def through_a_file(self, name=name, status=status):
            path = self.file(sl.get_preset(name).dumps_jsonl())
            code, out, _ = run_main('--ledger', path, '--json')
            self.assertEqual(code, status)
            self.assertEqual({**json.loads(out), 'preset': name},
                             json.loads(run_main('--preset', name, '--json')[1]))

        def verified(self, name=name):
            broken = name == 'tampered-hash-chain-fail'
            code, out, _ = run_main('--preset', name, '--verify-chain')
            self.assertEqual((code, 'BROKEN at entry 1' in out), (int(broken), broken))

        def sanitized(self, name=name, verdict=verdict, status=status):
            path = self.folder() / 'bundle.json'
            self.assertEqual(run_main('--preset', name, '--sanitize-out', str(path))[0], status)
            self.assertEqual(json.loads(path.read_text()), sl.export_sanitized_bundle(sl.get_preset(name)))

        def broken_pipe(self, name=name, status=status):
            read, write = os.pipe()
            os.close(read)
            try:
                done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.session_ledger', '--preset', name],
                                      cwd=ROOT, stdout=write, stderr=subprocess.PIPE, text=True, timeout=60)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (status, ''))

        for part in (verdict_and_reasons, chain, text, as_json, markdown, through_a_file, verified, sanitized,
                     broken_pipe):
            add_test(PresetTests, f'{name} {part.__name__}', part)


class CommandLineTests(Case):
    def module(self, *argv, **options):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.session_ledger', *argv], cwd=ROOT, text=True,
                              timeout=60, **options)

    def closed_pipe(self, *argv, both=False):
        read, write = os.pipe()
        os.close(read)
        try:
            return self.module(*argv, stdout=write, stderr=write if both else subprocess.PIPE)
        finally:
            os.close(write)

    def test_as_a_module(self):
        done = self.module('--preset', 'healthy-week', '--json', capture_output=True)
        self.assertEqual((done.returncode, done.stderr, json.loads(done.stdout)['ok']), (0, '', True))

    def test_list(self):
        code, out, err = run_main('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name in VERDICTS:
            self.assertIn(name, out)

    def test_list_as_json(self):
        self.assertEqual(json.loads(run_main('--list-presets', '--json')[1]), sl.list_presets())

    def test_list_as_markdown(self):
        self.assertEqual(run_main('--list-presets', '--emit-markdown')[1].count('\n'), 10)

    def test_all(self):
        code, out, err = run_main('--all')
        self.assertEqual((code, err, out.count('Session ledger: ')), (1, '', 8))

    def test_all_as_json(self):
        code, out, _ = run_main('--all', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['ok']), (1, False))
        self.assertEqual({item['preset']: item['verdict'] for item in report['reports']}, VERDICTS)

    def test_all_as_markdown(self):
        out = run_main('--all', '--emit-markdown')[1]
        self.assertEqual(re.findall(r'(?m)^# (.*)', out), list(VERDICTS))

    def test_all_chains(self):
        code, out, _ = run_main('--all', '--verify-chain', '--json')
        self.assertEqual((code, [item['ok'] for item in json.loads(out)['reports']]), (1, [True] * 7 + [False]))

    def test_verify_chain_forms(self):
        report = json.loads(run_main('--preset', 'healthy-week', '--verify-chain', '--json')[1])
        self.assertEqual((report['valid'], report['entry_count']), (True, 5))
        self.assertIn('## Hash chain: valid', run_main('--preset', 'healthy-week', '--verify-chain',
                                                       '--emit-markdown')[1])

    def test_verify_chain_does_not_judge_the_sessions(self):
        self.assertEqual(run_main('--preset', 'play-cap-violation-fail', '--verify-chain')[0], 0)

    def test_window_days(self):
        path = self.file(ledger_of(on(1, clip_count=1), on(10)).dumps_jsonl())
        self.assertEqual(run_main('--ledger', path)[0], 0)
        self.assertEqual(run_main('--ledger', path, '--window-days', '10')[0], 1)

    def test_invalid_window_days(self):
        for value in ('0', '-1', '1.5', 'x', '', '99999', '9' * 5000):
            self.refused_by_cli('--preset', 'healthy-week', f'--window-days={value}', contains='--window-days')

    def test_invalid_arguments(self):
        for argv in ((), ('--json',), ('--preset',), ('--unknown',), ('--preset', 'x', '--all'), ('--pre', 'x'),
                     ('--all', '--list-presets'), ('--all', '--json', '--emit-markdown'), ('--all', 'x\ny')):
            self.refused_by_cli(*argv)

    def test_unknown_preset(self):
        self.refused_by_cli('--preset', 'nothing', '--json', contains='preset')

    def test_missing_ledger(self):
        self.refused_by_cli('--ledger', str(self.folder() / 'missing\nfile'), contains='cannot read')

    def test_empty_ledger(self):
        self.assertEqual(run_main('--ledger', self.file(''))[0], 0)

    def test_deep_json_in_a_process(self):
        done = self.module('--ledger', self.file('{"a":' * 100000), capture_output=True)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertRegex(done.stderr, r'\Aerror: line 1: JSON is nested deeper [^\n]+\n\Z')

    def test_sanitize_out(self):
        ledger = ledger_of({'source': 'nas.example.org', 'notes': 'by quentin', 'clip_count': 1})
        path = self.folder() / 'bundle.json'
        code, out, _ = run_main('--ledger', self.file(ledger.dumps_jsonl()), '--sanitize-out', str(path), '--json')
        self.assertEqual((code, json.loads(out)['sanitized_bundle']), (1, str(path)))
        self.assertNotRegex(path.read_text(), 'example|quentin')
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_sanitize_out_never_replaces_a_file(self):
        path = self.file(ledger_of({}).dumps_jsonl())
        before = Path(path).read_bytes()
        self.refused_by_cli('--ledger', path, '--sanitize-out', path, contains='already exists')
        self.assertEqual(Path(path).read_bytes(), before)

    def test_sanitize_out_into_a_missing_folder(self):
        self.refused_by_cli('--preset', 'healthy-week', '--sanitize-out', str(self.folder() / 'a/b'),
                            contains='cannot write')

    def test_sanitize_out_never_follows_a_link(self):
        folder = self.folder()
        (folder / 'target').write_text('keep')
        for name, target in (('link', 'target'), ('dangling', 'nowhere')):
            (folder / name).symlink_to(target)
            self.refused_by_cli('--preset', 'healthy-week', '--sanitize-out', str(folder / name),
                                contains='already exists')
        self.assertEqual((folder / 'target').read_text(), 'keep')
        self.assertFalse((folder / 'nowhere').exists())

    def test_a_failed_bundle_leaves_no_file(self):
        path = self.folder() / 'bundle.json'
        with mock.patch.object(sl.json, 'dumps', side_effect=OSError(28, 'No space left on device')):
            self.refused('cannot write ', sl._write_bundle, str(path), {})
        self.assertFalse(path.exists())

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_an_output_that_cannot_be_written(self):
        for argv in (('--preset', 'healthy-week'), ('--preset', 'play-cap-violation-fail', '--json'), ('--help',)):
            with open('/dev/full', 'w') as full:
                done = self.module(*argv, stdout=full, stderr=subprocess.PIPE)
            self.assertEqual(done.returncode, 2, argv)
            self.assertRegex(done.stderr, r'\Aerror: cannot write the output: [^\n]+\n\Z')

    def test_sanitize_out_needs_one_ledger(self):
        for option in ('--all', '--list-presets'):
            self.refused_by_cli(option, '--sanitize-out', str(self.folder() / 'b'), contains='--sanitize-out')

    def test_help(self):
        code, out, err = run_main('--help')
        self.assertEqual((code, err), (0, ''))
        for option in ('--list-presets', '--preset', '--all', '--ledger', '--verify-chain', '--sanitize-out',
                       '--window-days', '--json', '--emit-markdown'):
            self.assertIn(option, out)

    def test_broken_pipe_for_other_output(self):
        for argv, status in ((('--all', '--json'), 1), (('--list-presets',), 0), (('--help',), 0),
                             (('--preset', 'tampered-hash-chain-fail', '--verify-chain'), 1)):
            done = self.closed_pipe(*argv)
            self.assertEqual((done.returncode, done.stderr), (status, ''), argv)

    def test_broken_pipe_does_not_hide_a_refusal(self):
        done = self.closed_pipe('--preset', 'nothing')
        self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1))

    def test_broken_pipe_for_errors_too(self):
        self.assertEqual(self.closed_pipe('--preset', 'nothing', both=True).returncode, 2)

    def test_broken_pipe_keeps_the_bundle(self):
        path = self.folder() / 'bundle.json'
        self.assertEqual(self.closed_pipe('--preset', 'healthy-week', '--sanitize-out', str(path)).returncode, 0)
        self.assertEqual(json.loads(path.read_text())['verdict'], 'PASS')

    def test_an_output_that_knows_only_ascii(self):
        path = self.file(ledger_of({'source': 'caf\u00e9'}).dumps_jsonl())
        done = self.module('--ledger', path, capture_output=True, env={**os.environ, 'PYTHONIOENCODING': 'ascii'})
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('caf\\xe9', done.stdout)

    def test_a_closed_stdout(self):
        with mock.patch.object(sl.sys, 'stdout', None):
            self.assertEqual(sl.main(['--preset', 'play-cap-violation-fail']), 1)


class SourceTests(Case):
    def test_imports_only_the_standard_library(self):
        for node in ast.walk(ast.parse(MODULE.read_text())):
            names = [item.name for item in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
            for name in names:
                self.assertIn(name.partition('.')[0], sys.stdlib_module_names)

    def test_no_host_values(self):
        pattern = '|'.join(('za' + 'ch', r'192\.168\.' + '68', MAC_HOME, 'garage-' + 'server', 'D72E' + '24B7',
                            'enp2' + 's0', '02:ad' + ':ed'))
        for path in (MODULE, Path(__file__)):
            self.assertIsNone(re.search(pattern, path.read_text(), re.IGNORECASE), path.name)


_add_validation_tests()
_add_tamper_tests()
_add_dose_tests()
_add_verdict_tests()
_add_jsonl_tests()
_add_sanitizer_tests()
_add_preset_tests()


if __name__ == '__main__':
    unittest.main()
