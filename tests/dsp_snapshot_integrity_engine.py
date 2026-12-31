"""The DSP snapshot integrity engine: hashes, linter, drift, retention, rollback, refusals, command line and page.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
python3 -m unittest tests/dsp_snapshot_integrity_engine.py.
"""
import ast
import contextlib
import copy
import hashlib
import io
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_snapshot_integrity_engine as engine
from garage_audio.crossover_designer_engine import dump_yaml
from garage_audio.dsp_linter import lint_dsp_config

PAGE = ROOT / 'docs/dsp-snapshot-integrity-engine.md'
MODULE = ROOT / 'garage_audio/dsp_snapshot_integrity_engine.py'
COMMAND = 'python3 -m garage_audio.dsp_snapshot_integrity_engine'
SAFE = {'golden_match_clean_3_backups': 'MATCH_CLEAN',
        'live_drifted_safe_cut_only': 'DRIFT_SAFE_CUT_ONLY',
        'live_safety_violation_needs_rollback': 'DRIFT_SAFETY_VIOLATION',
        'corrupt_archive_fallback_to_older_golden': 'CORRUPT_HASH_MISMATCH'}
UNSAFE = {'unsafe_delete_last_golden': 'allow_delete_last_golden_refused',
          'unsafe_malformed_sha256': 'malformed_sha256'}
KEYS = {'preset', 'classification', 'flags', 'live_sha256', 'active_golden_snapshot_id', 'active_golden_sha256',
        'snapshots', 'valid_golden_count', 'recommended_rollback_target_id', 'recommendation', 'read_only'}
SNAPSHOT_KEYS = {'id', 'is_golden', 'sha256_ok', 'computed_sha256', 'linter_violations', 'linter_warnings', 'valid'}


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def config(cut=-3.0, limit=-3.0, limiter=True, pad=None):
    """A stereo configuration written by hand. ``pad`` is a gain before the filters."""
    lines = ['devices:', '  samplerate: 48000', '  chunksize: 1024',
             '  capture:', '    type: Alsa', '    channels: 2', '    device: "hw:Loopback,1"',
             '  playback:', '    type: Alsa', '    channels: 2', '    device: "hw:0"', 'filters:']
    names = ['room']
    if pad is not None:
        lines += ['  pad:', '    type: Gain', '    parameters:', f'      gain: {pad}']
        names.insert(0, 'pad')
    lines += ['  room:', '    type: Biquad', '    parameters:', '      type: Peaking', '      freq: 60.0',
              f'      gain: {cut}', '      q: 4.0']
    if limiter:
        lines += ['  guard:', '    type: Limiter', '    parameters:', f'      clip_limit: {limit}']
        names.append('guard')
    lines.append('pipeline:')
    for channel in (0, 1):
        lines += ['  - type: Filter', f'    channels: [{channel}]', f"    names: [{', '.join(names)}]"]
    return '\n'.join(lines) + '\n'


CLEAN, CLEAN_2, CLEAN_3 = config(), config(-4.0), config(-5.0)
BOOST, NO_LIMITER, HIGH_LIMITER = config(6.0), config(limiter=False), config(limit=3.0)
WARNED = config(3.0, pad=-6.0)              # a boost that headroom covers


def snap(name, day, text=CLEAN, golden=True, recorded=None):
    return {'snapshot_id': name, 'created_at_utc': f'2026-01-{day:02}T12:00:00Z', 'is_golden': golden,
            'yaml_text': text, 'recorded_sha256': recorded or sha(text)}


def request(*snapshots, live=CLEAN, **more):
    return {'snapshots': list(snapshots) or [snap('a', 1, CLEAN_2), snap('b', 2)], 'live_yaml_text': live, **more}


def audit(*snapshots, **more):
    return engine.audit_snapshot_archive(request(*snapshots, **more))


def cli(*args):
    return subprocess.run([sys.executable, '-m', 'garage_audio.dsp_snapshot_integrity_engine', *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


class Hashes(unittest.TestCase):
    def test_known_digest(self):
        self.assertEqual(engine.sha256_text('abc'), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')

    def test_utf8_bytes_are_hashed(self):
        self.assertEqual(engine.sha256_text('# Höhe\n'), hashlib.sha256(b'# H\xc3\xb6he\n').hexdigest())

    def test_correct_hashes(self):
        report = audit()
        self.assertTrue(all(row['sha256_ok'] for row in report['snapshots']))
        self.assertEqual([row['computed_sha256'] for row in report['snapshots']], [sha(CLEAN_2), sha(CLEAN)])

    def test_one_changed_character_is_found(self):
        row = audit(snap('a', 1, CLEAN.replace('60.0', '61.0'), recorded=sha(CLEAN)))['snapshots'][0]
        self.assertFalse(row['sha256_ok'] or row['valid'])
        self.assertTrue(row['linter_ok'])

    def test_line_ends_and_trailing_newline_count(self):
        for text in (CLEAN.replace('\n', '\r\n'), CLEAN + '\n', CLEAN.rstrip('\n')):
            with self.subTest(size=len(text)):
                self.assertFalse(audit(snap('a', 1, text, recorded=sha(CLEAN)))['snapshots'][0]['sha256_ok'])
                self.assertEqual(audit(live=text)['classification'], 'DRIFT_SAFE_CUT_ONLY')

    def test_emptied_file_is_corrupt_not_a_crash(self):
        report = audit(snap('a', 1), snap('b', 2, '', recorded=sha(CLEAN)))
        self.assertEqual(report['corrupt_snapshot_ids'], ['b'])
        self.assertEqual(report['snapshots'][1]['linter_violations'], 1)


class Yaml(unittest.TestCase):
    def test_reads_the_serializer_of_the_repository(self):
        for name in SAFE:
            for record in engine.preset_request(name)['snapshots']:
                self.assertEqual(dump_yaml(engine.parse_yaml(record['yaml_text'])), record['yaml_text'])

    def test_scalars(self):
        for text, value in (('1', 1), ('-3.5', -3.5), ('+6.0', 6.0), ('1e3', 1000.0), ('.5', 0.5), ('true', True),
                            ('False', False), ('null', None), ('~', None), ("'it''s'", "it's"), ('"a # b"', 'a # b'),
                            ('hw:0', 'hw:0'), ('{}', {}), ('[]', []), ('[1, "a, b", c]', [1, 'a, b', 'c'])):
            with self.subTest(text=text):
                found = engine.parse_yaml(f'key: {text}\n')['key']
                self.assertEqual((type(found), found), (type(value), value))

    def test_comments_do_not_reach_the_value(self):
        self.assertEqual(engine.parse_yaml('---\n# top\na: -3.0 # was +6\nb: x#y\n'), {'a': -3.0, 'b': 'x#y'})

    def test_lists_at_both_indentations(self):
        expected = {'names': ['a', 'b'], 'steps': [{'x': 1, 'y': 2}, {'x': 3}]}
        for pad in ('', '  ', '    '):
            text = f'names:\n{pad}- a\n{pad}- b\nsteps:\n{pad}- x: 1\n{pad}  y: 2\n{pad}-\n{pad}  x: 3\n'
            with self.subTest(pad=len(pad)):
                self.assertEqual(engine.parse_yaml(text), expected)

    def test_windows_line_ends(self):
        self.assertEqual(engine.parse_yaml(CLEAN.replace('\n', '\r\n')), engine.parse_yaml(CLEAN))

    def test_everything_else_is_refused(self):
        for text in ('', '# only\n', '- a\n', 'a\n', 'a: 1\na: 2\n', 'a: 1\n  b: 2\n', 'a:\n    b: 1\n  c: 2\n',
                     'a: &x 1\n', 'a: *x\n', 'a: !t 1\n', 'a: |\n  b\n', 'a: {b: 1}\n', 'a: [1, [2]]\n',
                     'a: [1,\n 2]\n', 'a: [1, 2,]\n', 'a:\t1\n', 'a: 010\n', 'a: 0x10\n', 'a: 1_000\n', 'a: .inf\n', 'a: 1e999\n',
                     'a: b: c\n', 'a: "b\n', "a: 'b\n", 'a: 1\n---\nb: 2\n', '<<: 1\n', 'a:\n  -\n', 'a: \x00\n',
                     'a: x "y # z"\n'):
            with self.subTest(text=text), self.assertRaises(engine.YamlSubsetError):
                engine.parse_yaml(text)

    def test_deep_nesting_is_refused(self):
        for text in (''.join(' ' * at + 'a:\n' for at in range(5000)), 'a:\n  ' + '- ' * 5000 + 'b\n'):
            with self.assertRaises(engine.YamlSubsetError):
                engine.parse_yaml(text)


class Linter(unittest.TestCase):
    def test_counts_are_those_of_the_linter(self):
        for text in (CLEAN, BOOST, NO_LIMITER, HIGH_LIMITER, WARNED):
            direct, report = lint_dsp_config(engine.parse_yaml(text)), audit(snap('a', 1, text), live=text)
            expected = len(direct['violations']), len(direct['warnings'])
            row = report['snapshots'][0]
            self.assertEqual((row['linter_violations'], row['linter_warnings']), expected)
            self.assertEqual((report['live_linter_violations'], report['live_linter_warnings']), expected)

    def test_fixtures_are_what_they_say(self):
        found = [engine.lint_yaml_text(text) for text in (CLEAN, BOOST, NO_LIMITER, HIGH_LIMITER, WARNED)]
        self.assertEqual([bool(item['violations']) for item in found], [False, True, True, True, False])
        self.assertEqual([bool(item['warnings']) for item in found], [False, True, False, False, True])

    def test_unreadable_yaml_is_a_violation(self):
        report = audit(snap('a', 1, 'a: [\n'), snap('b', 2), live=': nonsense')
        self.assertEqual(report['snapshots'][0]['linter_violations'], 1)
        self.assertFalse(report['snapshots'][0]['valid'])
        self.assertEqual(report['classification'], 'DRIFT_SAFETY_VIOLATION')
        self.assertIn('cannot be read', report['live_linter_messages'][0])

    def test_readable_yaml_that_is_no_configuration(self):
        for text in ('a: 1\n', 'filters: 3\npipeline: x\n', 'devices:\nfilters:\npipeline:\n'):
            self.assertTrue(engine.lint_yaml_text(text)['violations'], text)

    def test_a_crash_of_the_linter_is_a_violation(self):
        with mock.patch.object(engine, 'lint_dsp_config', side_effect=RuntimeError):
            self.assertEqual(audit()['classification'], 'DRIFT_SAFETY_VIOLATION')

    def test_the_linter_sees_every_configuration(self):
        with mock.patch.object(engine, 'lint_dsp_config', wraps=lint_dsp_config) as spy:
            audit(snap('a', 1), snap('b', 2, golden=False), live=CLEAN_2)
        self.assertEqual(spy.call_count, 3)


class Classification(unittest.TestCase):
    def test_match_clean(self):
        report = audit()
        self.assertEqual((report['classification'], report['flags']), ('MATCH_CLEAN', []))
        self.assertEqual(report['live_sha256'], report['active_golden_sha256'])

    def test_match_with_a_non_golden_snapshot_is_drift(self):
        self.assertEqual(audit(snap('a', 1, CLEAN_2), snap('b', 2, golden=False))['classification'],
                         'DRIFT_SAFE_CUT_ONLY')

    def test_match_with_an_older_golden_snapshot_is_drift(self):
        self.assertEqual(audit(snap('a', 1), snap('b', 2, CLEAN_2))['classification'], 'DRIFT_SAFE_CUT_ONLY')

    def test_safe_drift_offers_both_ways(self):
        report = audit(live=CLEAN_3)
        self.assertEqual((report['classification'], report['flags']), ('DRIFT_SAFE_CUT_ONLY', []))
        self.assertIn('promote', report['recommendation'])
        self.assertIn('roll back to b', report['recommendation'])

    def test_unsafe_live(self):
        for text in (BOOST, NO_LIMITER, HIGH_LIMITER):
            report = audit(live=text)
            self.assertEqual(report['classification'], 'DRIFT_SAFETY_VIOLATION')
            self.assertIn('SAFETY_REGRESSION_ROLLBACK_REQUIRED', report['flags'])
            self.assertIn('roll back to b', report['recommendation'])

    def test_live_equal_to_an_unsafe_golden_is_a_violation(self):
        report = audit(snap('a', 1), snap('b', 2, BOOST), live=BOOST)
        self.assertEqual(report['active_golden_snapshot_id'], 'b')
        self.assertEqual(report['classification'], 'DRIFT_SAFETY_VIOLATION')
        self.assertEqual(report['recommended_rollback_target_id'], 'a')

    def test_corruption_comes_first(self):
        report = audit(snap('a', 1), snap('b', 2, CLEAN_2, recorded='0' * 64))
        self.assertEqual((report['classification'], report['live_classification']),
                         ('CORRUPT_HASH_MISMATCH', 'MATCH_CLEAN'))
        self.assertIn('ARCHIVED_SNAPSHOT_CORRUPT', report['flags'])

    def test_corruption_does_not_hide_an_unsafe_live_configuration(self):
        report = audit(snap('a', 1), snap('b', 2, recorded='0' * 64), live=BOOST)
        self.assertEqual(report['classification'], 'CORRUPT_HASH_MISMATCH')
        self.assertEqual(report['flags'][:2], ['ARCHIVED_SNAPSHOT_CORRUPT', 'SAFETY_REGRESSION_ROLLBACK_REQUIRED'])
        self.assertIn('fails the DSP linter', report['recommendation'])

    def test_a_corrupt_non_golden_snapshot_counts(self):
        report = audit(snap('a', 1), snap('b', 2, golden=False, recorded='f' * 64))
        self.assertEqual(report['classification'], 'CORRUPT_HASH_MISMATCH')

    def test_warnings_of_the_live_configuration(self):
        report = audit(snap('a', 1), snap('b', 2, WARNED), live=WARNED)
        self.assertEqual(report['classification'], 'MATCH_CLEAN')
        self.assertIn('LIVE_LINTER_WARN', report['flags'])
        self.assertIn('linter warnings', report['recommendation'])
        self.assertEqual(report['recommended_rollback_target_id'], 'a')

    def test_no_golden_snapshot(self):
        report = audit(snap('a', 1, golden=False))
        self.assertEqual(report['classification'], 'DRIFT_SAFE_CUT_ONLY')
        self.assertIsNone(report['active_golden_snapshot_id'])
        self.assertIsNone(report['active_golden_sha256'])
        self.assertIn('NO_ACTIVE_GOLDEN_SNAPSHOT', report['flags'])
        self.assertNotIn('roll back', report['recommendation'])


class Rollback(unittest.TestCase):
    def test_newest_by_time_not_by_position(self):
        report = audit(snap('new', 9), snap('old', 1, CLEAN_2))
        self.assertEqual(report['recommended_rollback_target_id'], 'new')
        self.assertEqual([row['id'] for row in report['snapshots']], ['new', 'old'])

    def test_same_time_is_decided_by_the_id(self):
        pair = snap('a', 1), snap('b', 1, CLEAN_2)
        self.assertEqual({audit(*order)['active_golden_snapshot_id'] for order in (pair, pair[::-1])}, {'b'})

    def test_corrupt_newest_falls_back(self):
        report = audit(snap('a', 1), snap('b', 2, CLEAN_2), snap('c', 3, CLEAN_3, recorded=sha(CLEAN)))
        self.assertEqual(report['active_golden_snapshot_id'], 'b')
        self.assertEqual(report['recommended_rollback_target_id'], 'b')
        self.assertIn('Do not restore c', report['recommendation'])

    def test_several_corrupt_goldens_are_skipped(self):
        bad = [snap(name, day, recorded='0' * 64) for name, day in (('b', 2), ('c', 3))]
        self.assertEqual(audit(snap('a', 1), *bad)['recommended_rollback_target_id'], 'a')

    def test_goldens_with_findings_are_no_target(self):
        for text in (BOOST, WARNED):
            report = audit(snap('a', 1), snap('b', 2, text))
            self.assertEqual(report['recommended_rollback_target_id'], 'a')
            self.assertEqual(report['active_golden_snapshot_id'], 'b')

    def test_other_snapshots_are_no_target(self):
        self.assertEqual(audit(snap('a', 1), snap('b', 2, golden=False))['recommended_rollback_target_id'], 'a')

    def test_text_is_unchanged(self):
        text = '# tuned by ear\n' + CLEAN.replace('\n', '\r\n')
        self.assertEqual(engine.rollback_yaml(request(snap('a', 1, text))), text)

    def test_without_a_target_there_is_no_text(self):
        with self.assertRaises(engine.SnapshotIntegrityError) as caught:
            engine.rollback_yaml(request(snap('a', 1, BOOST)))
        self.assertEqual(caught.exception.code, 'no_valid_rollback_target')


class Retention(unittest.TestCase):
    def flags(self, *snapshots, **more):
        report = audit(*snapshots, **more)
        return report['valid_golden_count'], [flag for flag in report['flags']
                                              if 'RETENTION' in flag or 'TARGET' in flag]

    def test_two_are_enough(self):
        self.assertEqual(self.flags(), (2, []))

    def test_one_is_low(self):
        self.assertEqual(self.flags(snap('a', 1)), (1, ['LOW_GOLDEN_RETENTION_WARN']))

    def test_none_has_both_flags(self):
        both = ['LOW_GOLDEN_RETENTION_WARN', 'NO_VALID_ROLLBACK_TARGET']
        self.assertEqual(self.flags(snap('a', 1, golden=False)), (0, both))
        self.assertEqual(self.flags(snap('a', 1, recorded='0' * 64)), (0, both))

    def test_only_valid_goldens_count(self):
        self.assertEqual(self.flags(snap('a', 1), snap('b', 2, BOOST), snap('c', 3, WARNED), snap('d', 4, golden=False),
                                    snap('e', 5, recorded='0' * 64)), (1, ['LOW_GOLDEN_RETENTION_WARN']))

    def test_a_higher_minimum(self):
        self.assertEqual(self.flags(min_golden_retention=3), (2, ['LOW_GOLDEN_RETENTION_WARN']))

    def test_one_does_not_lower_the_floor(self):
        self.assertEqual(self.flags(snap('a', 1), min_golden_retention=1), (1, ['LOW_GOLDEN_RETENTION_WARN']))
        self.assertEqual(audit(min_golden_retention=1)['required_golden_count'], 2)

    def test_unsafe_live_without_a_target(self):
        report = audit(snap('a', 1, BOOST), live=BOOST)
        self.assertIsNone(report['recommended_rollback_target_id'])
        self.assertIn('mute', report['recommendation'])


class Refusals(unittest.TestCase):
    def refused(self, payload, code):
        with self.assertRaises(engine.SnapshotIntegrityError) as caught:
            engine.audit_snapshot_archive(payload)
        self.assertEqual(caught.exception.code, code)

    def test_delete_last_golden(self):
        self.refused(request(allow_delete_last_golden=True), 'allow_delete_last_golden_refused')

    def test_unsafe_drift(self):
        self.refused(request(allow_unsafe_drift=True), 'allow_unsafe_drift_refused')

    def test_false_is_fine_and_other_types_are_not(self):
        for name in ('allow_delete_last_golden', 'allow_unsafe_drift'):
            self.assertEqual(audit(**{name: False})['classification'], 'MATCH_CLEAN')
            for value in (1, 'true', None, []):
                self.refused(request(**{name: value}), 'invalid_request')

    def test_empty_archive(self):
        self.refused({'snapshots': [], 'live_yaml_text': CLEAN}, 'empty_archive')

    def test_duplicate_ids(self):
        self.refused(request(snap('a', 1), snap('a', 2)), 'duplicate_snapshot_id')

    def test_malformed_hashes(self):
        good = sha(CLEAN)
        for value in ('', good[:-1], good + '0', good.upper(), 'g' * 64, ' ' + good[1:], good + '\n',
                      '\u0660' * 64, None, 5):
            record = {**snap('a', 1), 'recorded_sha256': value}
            with self.subTest(value=value):
                self.refused(request(record), 'malformed_sha256')

    def test_blank_live_configuration(self):
        for value in ('', ' ', '\n\t\r\n'):
            self.refused(request(live=value), 'empty_live_config')

    def test_retention(self):
        for value in (0, -1, 1.5, '2', True, None):
            self.refused(request(min_golden_retention=value), 'invalid_retention')

    def test_missing_fields(self):
        for name in engine.SNAPSHOT_FIELDS:
            record = snap('a', 1)
            del record[name]
            self.refused(request(record), 'missing_field')
        for name in engine.REQUIRED_FIELDS:
            payload = request()
            del payload[name]
            self.refused(payload, 'missing_field')

    def test_unknown_fields(self):
        self.refused(request(force=True), 'unknown_field')
        self.refused(request({**snap('a', 1), 'note': 'x'}), 'unknown_field')
        self.refused(request({**snap('a', 1), 7: 'x'}), 'unknown_field')

    def test_ids(self):
        for value in ('', '  ', 'a\nb', 'x' * 129, 7, None):
            self.refused(request({**snap('a', 1), 'snapshot_id': value}), 'invalid_snapshot')

    def test_times(self):
        for value in ('', '2026-01-01', '2026-01-01T12:00:00', '2026-02-30T12:00:00Z', '2026-1-1T12:00:00Z',
                      '2026-01-01T12:00:00+01:00', '2026-01-01T24:00:00Z', '2026-01-01T12:00:00Z\n', 7, None):
            self.refused(request({**snap('a', 1), 'created_at_utc': value}), 'invalid_snapshot')

    def test_golden_must_be_a_bool(self):
        for value in (1, 'true', None):
            self.refused(request({**snap('a', 1), 'is_golden': value}), 'invalid_snapshot')

    def test_texts(self):
        for value in (None, 5, b'a: 1', ['a'], '\ud800', 'x' * (engine.MAX_YAML_BYTES + 1)):
            self.refused(request({**snap('a', 1), 'yaml_text': value}), 'invalid_request')
            self.refused(request(live=value), 'invalid_request')

    def test_containers(self):
        for value in (None, [], 'text', 5):
            self.refused(value, 'invalid_request')
            self.refused(request(value), 'invalid_request')
        for value in (None, {}, 'text', (snap('a', 1),)):
            self.refused({'snapshots': value, 'live_yaml_text': CLEAN}, 'invalid_request')
        self.refused(request(*[snap(str(at), 1) for at in range(engine.MAX_SNAPSHOTS + 1)]), 'invalid_request')


class Presets(unittest.TestCase):
    def test_names(self):
        self.assertEqual(engine.PRESETS, (*SAFE, *UNSAFE))

    def test_classifications(self):
        for name, expected in SAFE.items():
            self.assertEqual(engine.audit_snapshot_archive(engine.preset_request(name))['classification'], expected)

    def test_three_backups(self):
        report = engine.audit_snapshot_archive(engine.preset_request('golden_match_clean_3_backups'))
        self.assertGreaterEqual(report['valid_golden_count'], 3)
        self.assertEqual(report['flags'], [])

    def test_violation_preset(self):
        report = engine.audit_snapshot_archive(engine.preset_request('live_safety_violation_needs_rollback'))
        self.assertIn('SAFETY_REGRESSION_ROLLBACK_REQUIRED', report['flags'])
        text = ' '.join(report['live_linter_messages'])
        self.assertIn('the limiter allows +3', text)
        self.assertIn('boosts by 6.00 dB', text)

    def test_corrupt_preset(self):
        report = engine.audit_snapshot_archive(engine.preset_request('corrupt_archive_fallback_to_older_golden'))
        goldens = sorted((row for row in report['snapshots'] if row['is_golden']),
                         key=lambda row: row['created_at_utc'])
        self.assertFalse(goldens[-1]['sha256_ok'])
        self.assertEqual(report['recommended_rollback_target_id'], goldens[-2]['id'])
        self.assertTrue(goldens[-2]['valid'])

    def test_intact_goldens_lint_clean(self):
        for name in SAFE:
            for record in engine.preset_request(name)['snapshots']:
                if record['is_golden'] and sha(record['yaml_text']) == record['recorded_sha256']:
                    report = lint_dsp_config(engine.parse_yaml(record['yaml_text']))
                    self.assertEqual((report['violations'], report['warnings']), ([], []))

    def test_unsafe_presets_are_refused(self):
        for name, code in UNSAFE.items():
            with self.assertRaises(engine.SnapshotIntegrityError) as caught:
                engine.audit_snapshot_archive(engine.preset_request(name))
            self.assertEqual(caught.exception.code, code)

    def test_requests_are_new_copies(self):
        engine.preset_request('golden_match_clean_3_backups')['snapshots'].clear()
        self.assertEqual(len(engine.preset_request('golden_match_clean_3_backups')['snapshots']), 4)


class CommandLine(unittest.TestCase):
    def test_json(self):
        for name, expected in SAFE.items():
            done = cli('--preset', name, '--json')
            report = json.loads(done.stdout)
            self.assertEqual((done.returncode, done.stderr, report['classification']), (0, '', expected))
            self.assertLessEqual(KEYS, set(report))
            self.assertEqual((report['preset'], report['read_only'], report['applied']), (name, True, False))
            for row in report['snapshots']:
                self.assertLessEqual(SNAPSHOT_KEYS, set(row))

    def test_emitted_yaml_is_the_target_and_lints_clean(self):
        for name in SAFE:
            done, report = cli('--preset', name, '--emit-yaml'), json.loads(cli('--preset', name, '--json').stdout)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            target = next(row for row in report['snapshots'] if row['id'] == report['recommended_rollback_target_id'])
            self.assertEqual(sha(done.stdout), target['recorded_sha256'])
            linted = lint_dsp_config(engine.parse_yaml(done.stdout))
            self.assertEqual((linted['violations'], linted['warnings']), ([], []))

    def test_emit_without_a_target(self):
        payload, out, err = request(snap('a', 1, BOOST)), io.StringIO(), io.StringIO()
        with mock.patch.object(engine, 'preset_request', return_value=payload), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(engine.main(['--emit-yaml']), 2)
        self.assertEqual(out.getvalue(), '')
        self.assertIn('error [no_valid_rollback_target]', err.getvalue())

    def test_unsafe_presets(self):
        for name, code in UNSAFE.items():
            for option in ((), ('--emit-yaml',)):
                done = cli('--preset', name, *option)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn(f'error [{code}]', done.stderr)
            done = cli('--preset', name, '--json')
            self.assertEqual((done.returncode, json.loads(done.stdout)['error']['code']), (2, code))

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split()[:2] for line in done.stdout.splitlines()],
                         [*map(list, SAFE.items()), *([name, 'REFUSED'] for name in UNSAFE)])

    def test_list_presets_as_json(self):
        listed = json.loads(cli('--list-presets', '--json').stdout)
        self.assertEqual([row['name'] for row in listed['presets']], [*SAFE, *UNSAFE])
        self.assertEqual([row['error_code'] for row in listed['presets']], [None] * 4 + list(UNSAFE.values()))

    def test_default_preset(self):
        self.assertEqual(json.loads(cli('--json').stdout)['preset'], 'golden_match_clean_3_backups')

    def test_text_report(self):
        done = cli('--preset', 'corrupt_archive_fallback_to_older_golden')
        self.assertEqual(done.returncode, 0)
        for part in ('CORRUPT_HASH_MISMATCH', 'ARCHIVED_SNAPSHOT_CORRUPT', 'sha256 MISMATCH', 'Read-only'):
            self.assertIn(part, done.stdout)

    def test_invalid_arguments(self):
        for args in (('--preset',), ('--preset', 'nope'), ('--preset', ''), ('--apply',), ('extra',), ('--js',),
                     ('--json', '--emit-yaml'), ('--list-presets', '--emit-yaml'),
                     ('--list-presets', '--preset', 'golden_match_clean_3_backups')):
            with self.subTest(args=args):
                done = cli(*args)
                self.assertEqual(done.returncode, 2)
                self.assertNotIn('Traceback', done.stderr)
                self.assertTrue('error' in done.stderr or json.loads(done.stdout)['error']['code'])

    def test_output_is_deterministic(self):
        self.assertEqual(cli('--json').stdout, cli('--json').stdout)


class ReadOnly(unittest.TestCase):
    def test_the_request_is_not_changed(self):
        payload = request(snap('b', 2), snap('a', 1, BOOST), live=BOOST)
        before = copy.deepcopy(payload)
        engine.audit_snapshot_archive(payload)
        self.assertEqual(payload, before)

    def test_imports(self):
        found = set()
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add('.' * node.level + (node.module or ''))
        self.assertEqual(found, {'argparse', 'hashlib', 'json', 'math', 're', 'sys', 'datetime',
                                 '.crossover_designer_engine', '.dsp_linter'})

    def test_no_file_is_opened(self):
        with mock.patch('builtins.open', side_effect=AssertionError), contextlib.redirect_stdout(io.StringIO()):
            for name in SAFE:
                self.assertEqual(engine.main(['--preset', name]), 0)


class Repository(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = PAGE.read_text(encoding='utf-8')

    def test_runner_lists_this_file_once_and_keeps_its_order(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', '') == 'TESTS')
        self.assertEqual(tests.count('dsp_snapshot_integrity_engine.py'), 1)
        at = tests.index('group_delay_advisor.py')
        self.assertEqual(tests[at + 1:at + 3], ('thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_page_links_resolve(self):
        links = [link for link in re.findall(r'\]\(([^)]+)\)', self.page) if '://' not in link]
        self.assertTrue(links)
        for link in links:
            path, _, anchor = link.partition('#')
            target = (PAGE.parent / path).resolve() if path else PAGE
            self.assertTrue(target.is_file(), link)
            if anchor:
                headings = re.findall(r'^#+ (.+)$', target.read_text(encoding='utf-8'), re.MULTILINE)
                self.assertIn(anchor, [re.sub(r'[^\w\- ]', '', text.lower()).replace(' ', '-') for text in headings])

    def test_page_names_every_result_flag_preset_and_code(self):
        codes = set(re.findall(r"_refuse\('(\w+)'", MODULE.read_text(encoding='utf-8'))) | set(UNSAFE.values())
        for word in (*engine.CLASSIFICATIONS, *engine.FLAGS, *codes, 'allow_unsafe_drift_refused'):
            self.assertTrue(f'`{word}`' in self.page, word)
        for name in engine.PRESETS:
            self.assertTrue(name in self.page, name)

    def test_page_examples_are_real_output(self):
        examples = re.findall(r'```console\n\$ (.+)\n((?:.*\n)*?)```', self.page)
        self.assertGreaterEqual(len(examples), 4)
        for command, shown in examples:
            self.assertTrue(command.startswith(COMMAND), command)
            done = cli(*command[len(COMMAND):].split())
            with self.subTest(command=command):
                self.assertEqual(done.stdout + done.stderr, shown)


if __name__ == '__main__':
    unittest.main()
