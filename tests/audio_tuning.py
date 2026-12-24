"""Synthetic tests for the root-owned tuning policy, approval records and the approval CLI.

Standard library only; no root, no network. The "root" owner is this process's own uid,
injected through the test-only ``owner_uid`` parameters.
"""
import ast
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from garage_audio import audio_tuning as tuning

ROOT = Path(__file__).resolve().parents[1]
ME = os.getuid()
OTHER = ME + 1
NOW = 1_700_000_000
PROPOSAL = 'ab' * 32


def policy(**changes):
    value = tuning.default_tuning()
    protection = changes.pop('protection', {})
    value.update(changes)
    value['protection'].update(protection)
    return value


def write(path, value, mode=0o644):
    path.write_text(value if isinstance(value, str) else json.dumps(value))
    os.chmod(path, mode)
    return path


class Temporary(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)


class TuningPolicyTests(Temporary):
    def load(self, value, mode=0o644, owner=ME):
        return tuning.load_tuning(write(self.root / 'tuning.json', value, mode), owner_uid=owner)

    def test_absent_gives_defaults_with_everything_off(self):
        for path in (self.root / 'tuning.json', self.root / 'missing-directory' / 'tuning.json'):
            loaded = tuning.load_tuning(path, owner_uid=ME)
            self.assertEqual(loaded['status'], 'absent')
            self.assertIs(loaded['hardware_apply'], False)
            self.assertIs(loaded['measurement'], False)
            self.assertEqual(loaded['confirm_seconds'], 900)
            self.assertEqual(loaded['measurement_max_dbfs'], -18.0)
            self.assertEqual(loaded['protection'], {'limiter_db': -1.0, 'soft_clip': False,
                                                    'mains_highpass_hz': None, 'sub_highpass_hz': 20.0})

    def test_valid_file_is_normalized_and_reread_every_call(self):
        loaded = self.load(policy(hardware_apply=True, measurement=True, confirm_seconds=60,
                                  measurement_max_dbfs=-12,
                                  protection={'limiter_db': -3, 'mains_highpass_hz': 80, 'sub_highpass_hz': None}))
        self.assertEqual(loaded['status'], 'present')
        self.assertIs(loaded['hardware_apply'], True)
        self.assertEqual((loaded['measurement_max_dbfs'], loaded['protection']['limiter_db']), (-12.0, -3.0))
        self.assertIsInstance(loaded['protection']['mains_highpass_hz'], float)
        self.assertIsNone(loaded['protection']['sub_highpass_hz'])
        self.assertIs(self.load(policy())['hardware_apply'], False)   # no cache
        (self.root / 'tuning.json').unlink()
        self.assertEqual(tuning.load_tuning(self.root / 'tuning.json', owner_uid=ME)['status'], 'absent')

    def test_default_owner_is_root(self):
        path = write(self.root / 'tuning.json', policy())
        if ME == 0:
            self.assertEqual(tuning.load_tuning(path)['status'], 'present')
        else:
            with self.assertRaises(PermissionError):
                tuning.load_tuning(path)

    def test_wrong_owner_and_writable_modes_raise(self):
        with self.assertRaises(PermissionError):
            self.load(policy(), owner=OTHER)
        for mode in (0o664, 0o646, 0o666):
            with self.assertRaises(PermissionError, msg=oct(mode)):
                self.load(policy(), mode=mode)
        self.assertEqual(self.load(policy(), mode=0o600)['status'], 'present')

    def test_symlink_directory_fifo_and_oversize_raise(self):
        real = write(self.root / 'real.json', policy())
        link = self.root / 'tuning.json'
        link.symlink_to(real)
        with self.assertRaises(PermissionError):
            tuning.load_tuning(link, owner_uid=ME)
        link.unlink()
        link.symlink_to(self.root / 'nowhere.json')        # dangling: present, not "absent"
        with self.assertRaises(PermissionError):
            tuning.load_tuning(link, owner_uid=ME)
        link.unlink()
        link.mkdir()                                       # what Docker makes of a missing bind-mounted file
        with self.assertRaises(PermissionError):
            tuning.load_tuning(link, owner_uid=ME)
        link.rmdir()
        os.mkfifo(link)
        with self.assertRaises(PermissionError):
            tuning.load_tuning(link, owner_uid=ME)
        link.unlink()
        with self.assertRaises(PermissionError):
            self.load(json.dumps(policy()) + ' ' * tuning.MAX_BYTES)

    def test_schema_violations_raise(self):
        bad = [
            dict(policy(), extra=1),
            {k: v for k, v in policy().items() if k != 'measurement'},
            policy(version=2), policy(version=True), policy(version=1.0),
            policy(hardware_apply=1), policy(hardware_apply='true'), policy(measurement=None),
            policy(confirm_seconds=59), policy(confirm_seconds=3601), policy(confirm_seconds=900.0),
            policy(confirm_seconds=True),
            policy(measurement_max_dbfs=-11.9), policy(measurement_max_dbfs=-60.1),
            policy(measurement_max_dbfs=0), policy(measurement_max_dbfs='-18'), policy(measurement_max_dbfs=True),
            policy(protection={'limiter_db': 0}), policy(protection={'limiter_db': -0.05}),
            policy(protection={'limiter_db': None}), policy(protection={'limiter_db': -12.5}),
            policy(protection={'limiter_db': False}),
            policy(protection={'soft_clip': 0}),
            policy(protection={'mains_highpass_hz': 19.9}), policy(protection={'mains_highpass_hz': 121}),
            policy(protection={'mains_highpass_hz': False}),
            policy(protection={'sub_highpass_hz': 9}), policy(protection={'sub_highpass_hz': 41}),
            policy(protection={'unknown': 1}),
            dict(policy(), protection=[]), dict(policy(), protection={'limiter_db': -1.0}),
            [], 'text', None,
        ]
        for value in bad:
            with self.assertRaises(PermissionError, msg=repr(value)[:120]):
                self.load(value)
        for text in ('', '{', '﻿{}'):
            with self.assertRaises(PermissionError, msg=repr(text)):
                self.load(text)
        with self.assertRaises(PermissionError):
            write(self.root / 'tuning.json', '').write_bytes(b'\xff\xfe{}')
            tuning.load_tuning(self.root / 'tuning.json', owner_uid=ME)

    def test_nan_infinity_and_duplicate_keys_raise(self):
        text = json.dumps(policy())
        for broken in (text.replace('-18.0', 'NaN'), text.replace('-18.0', '-Infinity'),
                       text.replace('-18.0', '-1e999'),
                       text[:-1] + ', "hardware_apply": true}',
                       text.replace('"soft_clip": false', '"soft_clip": false, "soft_clip": false')):
            self.assertNotEqual(broken, text)
            with self.assertRaises(PermissionError, msg=broken[:80]):
                self.load(broken)

    def test_errors_name_keys_not_values(self):
        with self.assertRaises(PermissionError) as caught:
            self.load(policy(protection={'mains_highpass_hz': 12345.678}))
        self.assertIn('protection.mains_highpass_hz', str(caught.exception))
        self.assertNotIn('12345', str(caught.exception))

    def test_example_is_valid_and_keeps_both_switches_off(self):
        example = json.loads((ROOT / 'config/audio-tuning.example.json').read_text())
        checked = tuning.validate_tuning(example)
        self.assertEqual(checked, tuning.default_tuning())
        self.assertIs(checked['hardware_apply'], False)
        self.assertIs(checked['measurement'], False)

    def test_hard_cap_constant(self):
        self.assertEqual(tuning.MEASUREMENT_HARD_CAP_DBFS, -12.0)


class ApprovalTests(Temporary):
    def setUp(self):
        super().setUp()
        self.directory = self.root / 'approvals'
        self.directory.mkdir(mode=0o755)
        os.chmod(self.directory, 0o755)
        self.evidence = self.root / 'evidence'
        self.evidence.mkdir()
        self.ledger = self.evidence / tuning.LEDGER_NAME
        self.now = NOW
        self.approvals = self.make()

    def make(self, owner=ME, ledger='default'):
        return tuning.Approvals(self.directory, self.ledger if ledger == 'default' else ledger,
                                owner_uid=owner, clock=lambda: self.now)

    def issue(self, action='apply', minutes=10, **fields):
        if action == 'apply':
            fields.setdefault('proposal_id', PROPOSAL)
        if action == 'measure':
            fields.setdefault('max_level_dbfs', -18.0)
        record = tuning.new_record(action, minutes, now=NOW, **fields)
        tuning.write_record(self.directory, record, owner_uid=ME)
        return record

    def raw(self, value, name=None, mode=0o644):
        name = name or f"{value['action']}-{value['nonce']}.json"
        return write(self.directory / name, value, mode)

    def test_apply_record_found_once(self):
        record = self.issue()
        path = self.directory / tuning.record_name(record)
        self.assertEqual(path.stat().st_mode & 0o777, 0o644)
        self.assertEqual(set(json.loads(path.read_text())),
                         {'version', 'action', 'nonce', 'issued', 'expires', 'proposal_id'})
        found = self.approvals.find_apply(PROPOSAL)
        self.assertEqual(found['nonce'], record['nonce'])
        self.assertIsNone(self.approvals.find_measure())
        self.assertIsNone(self.approvals.find_dsp())
        self.assertEqual(self.approvals.consume(found['nonce'])['uses'], 1)
        self.assertTrue(self.ledger.is_file())
        self.assertIsNone(self.approvals.find_apply(PROPOSAL))
        self.assertIsNone(self.approvals.consume(found['nonce']))       # reused nonce
        self.assertIsNone(self.make().find_apply(PROPOSAL))             # survives a restart
        self.assertEqual(list(self.evidence.iterdir()), [self.ledger])  # no temporary left behind

    def test_wrong_or_malformed_proposal_id(self):
        self.issue()
        for wanted in ('cd' * 32, PROPOSAL.upper(), PROPOSAL[:-1], PROPOSAL + '0', '', None, 5, PROPOSAL.encode()):
            self.assertIsNone(self.approvals.find_apply(wanted), repr(wanted))
        self.assertIsNotNone(self.approvals.find_apply(PROPOSAL))

    def test_expired_and_not_yet_valid(self):
        self.issue(minutes=10)
        self.now = NOW + 599
        self.assertIsNotNone(self.approvals.find_apply(PROPOSAL))
        self.now = NOW + 600                                            # issued <= now < expires
        self.assertIsNone(self.approvals.find_apply(PROPOSAL))
        self.now = NOW - 1
        self.assertIsNone(self.approvals.find_apply(PROPOSAL))

    def test_record_expiring_between_find_and_consume_is_not_consumed(self):
        record = self.issue(minutes=1)
        self.assertIsNotNone(self.approvals.find_apply(PROPOSAL))
        self.now = NOW + 60
        self.assertIsNone(self.approvals.consume(record['nonce']))
        self.assertFalse(self.ledger.exists())

    def test_revoked_record_cannot_be_consumed(self):
        record = self.issue()
        (self.directory / tuning.record_name(record)).unlink()
        self.assertIsNone(self.approvals.consume(record['nonce']))

    def test_over_long_lifetime_rejected(self):
        for action, limit in (('apply', 900), ('measure', 1800), ('dsp', 1800)):
            with self.assertRaises(ValueError):
                tuning.new_record(action, limit / 60 + 1, proposal_id=PROPOSAL, max_level_dbfs=-18, now=NOW)
            value = tuning.new_record(action, limit / 60, proposal_id=PROPOSAL, max_level_dbfs=-18, now=NOW)
            self.raw(dict(value, nonce='1' * 32, expires=NOW + limit + 1))
            self.raw(dict(value, nonce='2' * 32, expires=NOW))          # zero lifetime
            self.raw(dict(value, nonce='3' * 32, issued=NOW - 10, expires=NOW - 20))
            self.assertEqual(self.approvals.records(action), [], action)
            self.raw(value)
            self.assertEqual([r['nonce'] for r in self.approvals.records(action)], [value['nonce']], action)

    def test_wrong_ownership_modes_symlink_and_oversize(self):
        record = self.issue()
        path = self.directory / tuning.record_name(record)
        self.assertIsNone(self.make(owner=OTHER).find_apply(PROPOSAL))
        for mode in (0o664, 0o646):
            os.chmod(path, mode)
            self.assertIsNone(self.approvals.find_apply(PROPOSAL), oct(mode))
        os.chmod(path, 0o644)
        self.assertIsNotNone(self.approvals.find_apply(PROPOSAL))
        path.write_text(json.dumps(record) + ' ' * tuning.MAX_BYTES)
        self.assertIsNone(self.approvals.find_apply(PROPOSAL))
        path.unlink()
        outside = write(self.root / 'outside.json', record)
        path.symlink_to(outside)
        self.assertIsNone(self.approvals.find_apply(PROPOSAL))
        path.unlink()
        path.mkdir()
        self.assertIsNone(self.approvals.find_apply(PROPOSAL))

    def test_directory_must_be_a_root_owned_real_directory(self):
        self.issue()
        os.chmod(self.directory, 0o775)
        self.assertIsNone(self.approvals.find_apply(PROPOSAL))
        os.chmod(self.directory, 0o755)
        self.assertIsNotNone(self.approvals.find_apply(PROPOSAL))
        link = self.root / 'link'
        link.symlink_to(self.directory)
        self.assertEqual(tuning.Approvals(link, self.ledger, owner_uid=ME, clock=lambda: NOW).records(), [])
        self.assertEqual(tuning.Approvals(self.root / 'none', self.ledger, owner_uid=ME).records(), [])
        with self.assertRaises(PermissionError):
            tuning.write_record(link, tuning.new_record('dsp', 5, now=NOW), owner_uid=ME)

    def test_schema_and_file_name_binding(self):
        good = tuning.new_record('apply', 10, proposal_id=PROPOSAL, now=NOW)
        bad = [dict(good, extra=1), {k: v for k, v in good.items() if k != 'proposal_id'},
               dict(good, version=2), dict(good, action='other'), dict(good, action='dsp'),
               dict(good, nonce='A' * 32), dict(good, nonce='a' * 31), dict(good, issued=float(NOW)),
               dict(good, issued=True), dict(good, expires=str(NOW + 60)), dict(good, proposal_id='x' * 64),
               dict(good, max_level_dbfs=-18.0)]
        for index, value in enumerate(bad):
            self.raw(value, name=f'apply-{index:032x}.json')
        self.raw(good, name='apply-' + 'f' * 32 + '.json')              # name does not carry its nonce
        self.raw(good, name='measure-' + good['nonce'] + '.json')       # name claims another action
        self.raw(good, name='note.json')
        write(self.directory / ('apply-' + 'e' * 32 + '.json'),
              json.dumps(good)[:-1] + ', "proposal_id": "' + PROPOSAL + '"}')   # duplicate key
        self.assertEqual(self.approvals.records(), [])
        self.assertIsNone(self.approvals.find_apply(PROPOSAL))
        self.raw(good)
        self.assertIsNotNone(self.approvals.find_apply(PROPOSAL))

    def test_measure_grant_level_cap_and_reuse_limit(self):
        with self.assertRaises(ValueError):
            tuning.new_record('measure', 30, max_level_dbfs=-11.0, now=NOW)   # above the worker hard cap
        with self.assertRaises(ValueError):
            tuning.new_record('measure', 30, max_level_dbfs=float('nan'), now=NOW)
        record = self.issue('measure', 30, max_level_dbfs=-15.0)
        self.assertIsNone(self.approvals.find_measure(-18.0))           # record above the policy cap
        self.assertIsNone(self.approvals.find_measure(float('nan')))
        self.assertIsNone(self.approvals.find_measure('-12'))
        self.assertEqual(self.approvals.find_measure(-15.0)['max_level_dbfs'], -15.0)
        self.assertEqual(self.approvals.find_measure(0.0)['nonce'], record['nonce'])   # clamped to hard cap
        self.assertEqual(self.approvals.find_measure()['nonce'], record['nonce'])
        for expected in (1, 2, 3):
            self.assertEqual(self.approvals.consume(record['nonce'])['uses'], expected)
        self.assertEqual(self.approvals.find_measure()['uses'], 3)
        with patch.dict(tuning.MAX_USES, {'measure': 4}):
            self.assertEqual(self.approvals.consume(record['nonce'])['uses'], 4)
            self.assertIsNone(self.approvals.find_measure())
            self.assertIsNone(self.approvals.consume(record['nonce']))
        self.assertEqual(tuning.MAX_USES, {'apply': 1, 'measure': 200})
        self.now = NOW + 1800
        self.assertIsNone(self.approvals.find_measure())

    def test_dsp_session_grant_is_not_consumable(self):
        record = self.issue('dsp', 30)
        self.assertEqual(self.approvals.find_dsp()['nonce'], record['nonce'])
        self.assertIsNone(self.approvals.consume(record['nonce']))
        self.assertIsNotNone(self.approvals.find_dsp())
        self.now = NOW + 1800
        self.assertIsNone(self.approvals.find_dsp())

    def test_untrusted_ledger_means_no_approval(self):
        record = self.issue()
        for content in ('{', '[]', '{"version": 2, "consumed": {}}', '{"version": 1, "consumed": {"x": 1}}',
                        '{"version": 1, "consumed": {}, "consumed": {}}'):
            self.ledger.write_text(content)
            self.assertIsNone(self.approvals.find_apply(PROPOSAL), content)
            self.assertIsNone(self.approvals.consume(record['nonce']), content)
        self.ledger.unlink()
        self.ledger.mkdir()
        self.assertIsNone(self.approvals.find_apply(PROPOSAL))
        self.ledger.rmdir()
        self.assertIsNotNone(self.approvals.find_apply(PROPOSAL))

    def test_consume_fails_closed_when_ledger_cannot_be_written(self):
        record = self.issue()
        missing = tuning.Approvals(self.directory, self.root / 'no-such-directory' / 'ledger.json',
                                   owner_uid=ME, clock=lambda: NOW)
        self.assertIsNotNone(missing.find_apply(PROPOSAL))
        self.assertIsNone(missing.consume(record['nonce']))
        self.assertIsNone(self.make(ledger=None).consume(record['nonce']))
        with patch.object(tuning.os, 'fsync', side_effect=OSError('disk')):
            self.assertIsNone(self.approvals.consume(record['nonce']))
        self.assertIsNotNone(self.approvals.find_apply(PROPOSAL))       # nothing was recorded
        for junk in (None, 5, 'zz', record['nonce'].upper(), '../' + record['nonce']):
            self.assertIsNone(self.approvals.consume(junk))

    def test_ledger_is_synced_before_consume_returns(self):
        record = self.issue()
        synced = []
        real = os.fsync
        with patch.object(tuning.os, 'fsync', side_effect=lambda fd: (synced.append(fd), real(fd))[1]):
            self.assertIsNotNone(self.approvals.consume(record['nonce']))
        self.assertGreaterEqual(len(synced), 2)                         # file, then its directory
        self.assertEqual(json.loads(self.ledger.read_text())['consumed'][record['nonce']]['uses'], 1)

    def test_ledger_entries_outlive_their_record_then_are_pruned(self):
        first = self.issue()
        self.assertIsNotNone(self.approvals.consume(first['nonce']))
        self.now = NOW + 3600
        second = tuning.new_record('apply', 10, proposal_id=PROPOSAL, now=self.now)
        tuning.write_record(self.directory, second, owner_uid=ME)
        self.assertIsNotNone(self.approvals.consume(second['nonce']))
        self.assertEqual(set(json.loads(self.ledger.read_text())['consumed']), {first['nonce'], second['nonce']})
        self.now = NOW + 600 + tuning.LEDGER_RETENTION + 1
        third = tuning.new_record('apply', 10, proposal_id=PROPOSAL, now=self.now)
        tuning.write_record(self.directory, third, owner_uid=ME)
        self.assertIsNotNone(self.approvals.consume(third['nonce']))
        self.assertEqual(set(json.loads(self.ledger.read_text())['consumed']), {second['nonce'], third['nonce']})

    def test_concurrent_instances_do_not_lose_ledger_updates(self):
        # A new instance per caller, as the worker does; the slow read widens the window for a lost update.
        records = [self.issue('measure', 10) for _ in range(4)]
        read, start, results = tuning.Approvals._read_ledger, threading.Barrier(8), []

        def slow_read(approvals):
            value = read(approvals)
            time.sleep(.01)
            return value

        def use(nonce):
            approvals = self.make()
            start.wait(10)
            results.append(approvals.consume(nonce))

        with patch.object(tuning.Approvals, '_read_ledger', slow_read):
            threads = [threading.Thread(target=use, args=(record['nonce'],)) for record in records * 2]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        self.assertEqual(sorted(result['uses'] for result in results), [1] * 4 + [2] * 4)
        consumed = json.loads(self.ledger.read_text())['consumed']
        self.assertEqual({nonce: entry['uses'] for nonce, entry in consumed.items()},
                         {record['nonce']: 2 for record in records})

    def test_too_many_records_and_listing_failures_mean_no_approval(self):
        self.issue()
        with patch.object(tuning, 'MAX_RECORDS', 1):
            self.assertIsNotNone(self.approvals.find_apply(PROPOSAL))
            self.issue('dsp', 5)
            self.assertIsNone(self.approvals.find_apply(PROPOSAL))
        with patch.object(tuning.os, 'listdir', side_effect=OSError('io')):
            self.assertEqual(self.approvals.records(), [])
        broken = tuning.Approvals(self.directory, self.ledger, owner_uid=ME,
                                  clock=lambda: (_ for _ in ()).throw(RuntimeError('clock')))
        self.assertIsNone(broken.find_apply(PROPOSAL))


def load_cli():
    loader = importlib.machinery.SourceFileLoader('approve_audio_change', str(ROOT / 'scripts/approve-audio-change'))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class ApproveCliTests(Temporary):
    def setUp(self):
        super().setUp()
        self.cli = load_cli()
        self.directory = self.root / 'var' / 'approvals'
        self.policy = self.root / 'tuning.json'

    def run_cli(self, *argv, euid=0, **overrides):
        options = dict(directory=self.directory, policy=self.policy, owner_uid=ME, check_source=False)
        options.update(overrides)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(self.cli.os, 'geteuid', return_value=euid), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = self.cli.main(list(argv), **options)
        return status, out.getvalue(), err.getvalue()

    def approvals(self):
        return tuning.Approvals(self.directory, self.root / 'ledger.json', owner_uid=ME)

    def test_refuses_without_root_before_touching_anything(self):
        status, out, err = self.run_cli('apply', PROPOSAL, euid=1000)
        self.assertEqual(status, 1)
        self.assertIn('root', err)
        self.assertFalse(self.directory.exists())
        if ME != 0:
            done = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/approve-audio-change'), 'list'],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
            self.assertIn('must be run as root', done.stderr)

    def test_apply_creates_directory_and_one_valid_record(self):
        write(self.policy, policy(hardware_apply=True))
        status, out, err = self.run_cli('apply', PROPOSAL)
        self.assertEqual(status, 0, err)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o755)
        files = list(self.directory.iterdir())
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o644)
        record = self.approvals().find_apply(PROPOSAL)
        self.assertEqual(record['expires'] - record['issued'], 600)
        self.assertIn(PROPOSAL, out)
        self.assertIn('Compare this id with the one on the dashboard Tuning panel, '
                      'not with what the agent told you.', out)
        self.assertNotIn('note:', out)

    def test_apply_refuses_bad_ids_and_long_lifetimes(self):
        for argv in (('apply', PROPOSAL[:12]), ('apply', PROPOSAL.upper()), ('apply', PROPOSAL, '--minutes', '16'),
                     ('apply', PROPOSAL, '--minutes', '0'), ('apply', PROPOSAL, '--minutes', 'nan'),
                     ('measure', '--minutes', '31'), ('dsp', '--minutes', '31')):
            status, out, err = self.run_cli(*argv)
            self.assertEqual(status, 1, argv)
            self.assertIn('refused', err)
        self.assertFalse(self.directory.exists())

    def test_note_when_policy_switch_is_off_or_absent(self):
        status, out, _ = self.run_cli('apply', PROPOSAL)
        self.assertEqual(status, 0)
        self.assertIn('note: the tuning policy', out)
        self.assertIn('does not exist', out)
        write(self.policy, policy())
        status, out, _ = self.run_cli('measure')
        self.assertEqual(status, 0)
        self.assertIn('"measurement": false', out)

    def test_invalid_policy_refuses(self):
        write(self.policy, policy(confirm_seconds=1))
        for argv in (('apply', PROPOSAL), ('measure',)):
            status, out, err = self.run_cli(*argv)
            self.assertEqual(status, 1)
            self.assertIn('tuning policy invalid', err)
        self.assertFalse(self.directory.exists())

    def test_measure_level_follows_policy_cap(self):
        write(self.policy, policy(measurement=True, measurement_max_dbfs=-24))
        status, out, err = self.run_cli('measure', '--max-dbfs', '-18')
        self.assertEqual(status, 1)
        self.assertIn('--max-dbfs', err)
        status, out, err = self.run_cli('measure')
        self.assertEqual(status, 0, err)
        record = self.approvals().find_measure(-24.0)
        self.assertEqual((record['max_level_dbfs'], record['expires'] - record['issued']), (-24.0, 1800))
        write(self.policy, policy(measurement=True, measurement_max_dbfs=-12))
        self.assertEqual(self.run_cli('measure', '--minutes', '5', '--max-dbfs', '-12')[0], 0)
        self.assertEqual(self.run_cli('measure', '--max-dbfs', '-11')[0], 1)
        self.assertEqual(self.run_cli('measure', '--max-dbfs', 'nan')[0], 1)
        self.assertEqual(sorted(r['max_level_dbfs'] for r in self.approvals().records('measure')), [-24.0, -12.0])

    def test_dsp_list_revoke_and_prune(self):
        self.assertEqual(self.run_cli('list')[0], 0)                    # no directory yet
        self.assertEqual(self.run_cli('revoke')[0], 0)
        self.assertEqual(self.run_cli('dsp')[0], 0)
        self.assertEqual(self.run_cli('apply', PROPOSAL)[0], 0)
        expired = tuning.new_record('apply', 1, proposal_id=PROPOSAL, now=NOW)
        tuning.write_record(self.directory, expired, owner_uid=ME)
        (self.directory / 'unrelated.txt').write_text('kept')
        status, out, _ = self.run_cli('list')
        self.assertEqual(status, 0)
        self.assertIn('2 valid record(s)', out)
        self.assertIn(PROPOSAL, out)
        self.assertEqual(len(list(self.directory.iterdir())), 4)        # list does not prune
        self.assertEqual(self.run_cli('dsp', '--minutes', '1')[0], 0)
        self.assertFalse((self.directory / tuning.record_name(expired)).exists())
        self.assertEqual(len(self.approvals().records()), 3)
        status, out, _ = self.run_cli('revoke')
        self.assertEqual(status, 0)
        self.assertIn('3 record(s) deleted', out)
        self.assertEqual([p.name for p in self.directory.iterdir()], ['unrelated.txt'])
        self.assertEqual(self.approvals().records(), [])

    def test_existing_unsafe_directory_is_refused(self):
        self.directory.parent.mkdir()
        self.directory.mkdir()
        os.chmod(self.directory, 0o777)
        status, out, err = self.run_cli('dsp')
        self.assertEqual(status, 1)
        self.assertIn('root-owned', err)
        self.assertEqual(list(self.directory.iterdir()), [])
        os.chmod(self.directory, 0o755)
        self.assertEqual(self.run_cli('dsp', owner_uid=OTHER)[0], 1)

    def test_source_trust_check(self):
        tree = self.root / 'release'
        (tree / 'scripts').mkdir(parents=True)
        script = tree / 'scripts' / 'tool'
        script.write_text('x')
        for path in (tree, tree / 'scripts'):
            os.chmod(path, 0o755)
        os.chmod(script, 0o755)
        check = self.cli.untrusted_source
        self.assertEqual(check([script, tree / 'missing'], uids=(ME,), top=tree), [])
        self.assertEqual(check([script], uids=(OTHER,), top=tree), sorted(map(str, (tree, tree / 'scripts', script))))
        os.chmod(script, 0o775)
        self.assertEqual(check([script], uids=(ME,), top=tree), [str(script)])
        os.chmod(script, 0o755)
        os.chmod(tree, 0o757)                                           # a writable ancestor is enough
        self.assertEqual(check([script], uids=(ME,), top=tree), [str(tree)])
        os.chmod(tree, 0o755)
        link = tree / 'scripts' / 'link'
        link.symlink_to(script)
        self.assertEqual(check([link], uids=(ME,), top=tree), [str(link)])

    def test_untrusted_checkout_is_refused_before_import(self):
        with patch.object(self.cli, 'untrusted_source', return_value=['/somewhere/writable']):
            status, out, err = self.run_cli('dsp', check_source=True)
        self.assertEqual(status, 1)
        self.assertIn('refusing to run as root from files a non-root user can change', err)
        self.assertFalse(self.directory.exists())
        if ME != 0:                                                     # this checkout is not root-owned
            with self.assertRaises(PermissionError):
                self.cli.load_library(check=True)

    def test_script_is_isolated_stdlib_only_and_offline(self):
        text = (ROOT / 'scripts/approve-audio-change').read_text()
        self.assertTrue(text.startswith('#!/usr/bin/python3 -I\n'))
        self.assertTrue(os.access(ROOT / 'scripts/approve-audio-change', os.X_OK))
        allowed = {'argparse', 'os', 'pathlib', 'stat', 'sys', 'time', 'json', 'math', 're', 'secrets',
                   'threading', 'garage_audio', 'garage_audio.host_config'}
        for source in (text, (ROOT / 'garage_audio/audio_tuning.py').read_text()):
            imported = set()
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    imported.add(node.module)
            self.assertLessEqual(imported, allowed)
            self.assertNotIn('os.environ', source)
            self.assertNotIn('getenv', source)


class PackagingTests(unittest.TestCase):
    def run_check(self, *args):
        return subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/check-host-config'), *args],
                              capture_output=True, text=True, timeout=60, cwd=ROOT)

    def test_check_host_config_accepts_the_example(self):
        done = self.run_check('--tuning', 'config/audio-tuning.example.json')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('ok   tuning policy', done.stdout)
        self.assertIn('hardware_apply disabled, measurement disabled', done.stdout)

    def test_check_host_config_reports_enabled_switches_and_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'tuning.json'
            path.write_text(json.dumps(policy(hardware_apply=True, protection={'mains_highpass_hz': 77.5})))
            done = self.run_check('--tuning', str(path))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn('hardware_apply ENABLED, measurement disabled, mains high-pass set', done.stdout)
            self.assertNotIn('77.5', done.stdout)
            path.write_text(json.dumps(policy(protection={'limiter_db': 0})))
            done = self.run_check('--tuning', str(path))
            self.assertEqual(done.returncode, 1)
            self.assertIn('FAIL tuning policy', done.stdout)
            self.assertIn('protection.limiter_db', done.stdout)
            done = self.run_check('--tuning', str(Path(directory) / 'missing.json'))
            self.assertEqual(done.returncode, 1)

    def test_worker_image_and_manifest_carry_the_module(self):
        name = 'garage_audio/audio_tuning.py'
        for dockerfile in ('Dockerfile.audio', 'Dockerfile.audio.cached'):
            copies = [line for line in (ROOT / dockerfile).read_text().splitlines() if line.startswith('COPY')]
            self.assertTrue(any(name in line and '/app/garage_audio/' in line for line in copies), dockerfile)
        generator = (ROOT / 'scripts/gen-audio-boot-inputs.py').read_text()
        self.assertIn(f"'{name}'", generator)
        self.assertIn(name, json.loads((ROOT / 'config/audio-boot-inputs.json').read_text())['files'])

    def test_listed_as_a_synthetic_test(self):
        self.assertIn("'audio_tuning.py'", (ROOT / 'scripts/run-synthetic-tests').read_text())


if __name__ == '__main__':
    unittest.main()
