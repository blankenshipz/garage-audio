"""Hardware apply gates: root policy switch, root-held approval record, dead-man trial.

Standard library only; no devices, no DSP binary, no root. The worker is a real Worker in
FILE mode switched to hardware through the same isolated seam the other configuration
tests use; the "root" owner of the policy and approval files is this process's own uid,
injected through ``worker.tuning_owner_uid``. Mocks never establish hardware proof.
"""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from garage_audio import audio_container, audio_public, audio_tuning
from garage_audio.audio_config import (AUDIT_NAME, DEFAULT, MAX_PENDING, MAX_PROPOSALS, OPERATION_SCHEMAS,
                                       DEFAULT_PROTECTION, SCHEMAS, Configurations, compile_graph)
from garage_audio.audio_container import Worker
from garage_audio.audio_device import hardware_graph

ME = os.getuid()
NOW = 1_700_000_000.0
CORRECTION = {'left': [{'freq': 80, 'q': 2, 'gain': -4}], 'right': [{'freq': 120, 'q': 3, 'gain': -2.5}], 'sub': []}


def corrected(**changes):
    return dict(DEFAULT, correction=json.loads(json.dumps(CORRECTION)), **changes)


class Clock:
    """Wall and monotonic time that only move when the test says so."""
    def __init__(self):
        self.wall, self.mono = NOW, 5000.0

    def time(self): return self.wall
    def monotonic(self): return self.mono

    def advance(self, seconds, wall=None):
        self.mono += seconds
        self.wall += seconds if wall is None else wall


class HardwareApply(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        self.clock = Clock()
        self.worker = Worker(self.root, self.root / 'evidence')
        self.addCleanup(self.close, self.worker)
        w = self.worker
        # The guardian runs the dead-man every 50 ms; stop it so each test drives expiry itself
        # (test_guardian_runs_the_dead_man starts it again).
        w.closed.set(); w.guardian.join(5)
        self.assertFalse(w.guardian.is_alive())
        w.mode = 'hardware'  # Isolated seam; no device admission.
        w.tuning_policy = self.root / 'tuning' / 'tuning.json'
        w.approvals = self.root / 'approvals'
        w.tuning_owner_uid = ME
        w.tuning_policy.parent.mkdir()
        w.approvals.mkdir(mode=0o755)
        os.chmod(w.approvals, 0o755)
        self.store = self.fresh()

    @staticmethod
    def close(worker):
        worker.closed.set(); worker.halt('test_exit')

    def fresh(self):
        """A new Configurations on the same evidence directory: what a worker restart sees."""
        self.worker.configurations = Configurations(self.worker, clock=self.clock.time, monotonic=self.clock.monotonic)
        return self.worker.configurations

    def policy(self, **changes):
        value = audio_tuning.default_tuning()
        value.update(changes)
        self.worker.tuning_policy.write_text(json.dumps(value))
        os.chmod(self.worker.tuning_policy, 0o644)

    def approve(self, proposal_id, minutes=10, issued=None):
        record = audio_tuning.new_record('apply', minutes, proposal_id=proposal_id,
                                         now=self.clock.wall if issued is None else issued)
        audio_tuning.write_record(self.worker.approvals, record, owner_uid=ME)
        return record

    def validated(self, spec):
        """Propose and mark validated (camilladsp --check is not available here)."""
        proposal = self.store.execute('audio.config.propose', {'configuration': spec})
        self.store.proposals[proposal['proposal_id']]['validated'] = True
        return {'proposal_id': proposal['proposal_id']}

    def applied(self, spec=None, **policy):
        self.policy(hardware_apply=True, **policy)
        args = self.validated(spec or corrected())
        record = self.approve(args['proposal_id'])
        return args, record, self.store.execute('audio.config.apply', args)

    def audit(self):
        path = self.worker.evidence / AUDIT_NAME
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def saved(self):
        return json.loads((self.worker.evidence / 'accepted-configuration.json').read_text())

    def assert_unchanged(self):
        self.assertEqual(self.store.state['revision'], 0)
        self.assertEqual(self.store.state['configuration'], DEFAULT)
        self.assertFalse((self.worker.evidence / 'accepted-configuration.json').exists())
        self.assertEqual(self.audit(), [])

    # --- operations and schemas -------------------------------------------------------

    def test_confirm_and_revert_are_public_operations(self):
        for op in ('audio.config.confirm', 'audio.config.revert'):
            self.assertEqual(SCHEMAS[op], (['proposal_id'], []))
            self.assertEqual(OPERATION_SCHEMAS[op]['required'], ['proposal_id'])
            self.assertIs(OPERATION_SCHEMAS[op]['additionalProperties'], False)
            self.assertIn(op, audio_public.SCHEMAS)
            self.assertIn(op, audio_public.OPERATION_SCHEMAS)
            with self.assertRaises(ValueError): self.store.execute(op, {})
            with self.assertRaises(ValueError): self.store.execute(op, {'proposal_id': 'a' * 64, 'approved': True})
            with self.assertRaises(ValueError): self.store.execute(op, {'proposal_id': 'A' * 64})

    def test_play_cap_is_unchanged(self):
        self.assertEqual(audio_container.MAX_PLAY, 4 * 3600)

    def test_readback_shows_switches_and_active_protection(self):
        # What the dashboard Tuning panel displays; display only, nothing is decided from it.
        state = self.store.execute('audio.config.get', {})
        self.assertEqual((state['measurement_available'], state['protection']), (False, DEFAULT_PROTECTION))
        protection = {'limiter_db': -3.0, 'soft_clip': True, 'mains_highpass_hz': 60.0, 'sub_highpass_hz': None}
        self.policy(measurement=True, protection=protection)
        state = self.store.execute('audio.config.get', {})
        self.assertEqual((state['measurement_available'], state['hardware_apply_available']), (True, False))
        self.assertEqual(state['protection'], protection)
        self.policy(measurement=True, surprise=1)  # unusable policy: no switch on, no protection claimed
        state = self.store.execute('audio.config.get', {})
        self.assertEqual((state['measurement_available'], state['protection']), (False, None))

    # --- gate 1: the root policy switch -------------------------------------------------

    def test_flag_absent_false_or_invalid_policy_refuses_apply(self):
        args = self.validated(corrected())
        self.approve(args['proposal_id'])  # even with a valid approval waiting

        def refused(status):
            with self.assertRaisesRegex(PermissionError, 'hardware apply disabled by root policy'):
                self.store.execute('audio.config.apply', args)
            state = self.store.execute('audio.config.get', {})
            self.assertIs(state['hardware_apply_available'], False)
            self.assertEqual(state['tuning_policy_status'], status)
            self.assert_unchanged()

        refused('absent')
        self.policy(hardware_apply=False)
        refused('present')
        self.policy(hardware_apply=True, surprise=1)  # unknown key
        refused('invalid')
        self.policy(hardware_apply=True)
        os.chmod(self.worker.tuning_policy, 0o666)  # writable by others: not a root-held switch
        refused('invalid')
        self.policy(hardware_apply=True)
        self.worker.tuning_owner_uid = ME + 1  # owned by someone other than the required owner
        refused('invalid')
        self.worker.tuning_owner_uid = ME
        self.worker.tuning_policy.write_text(json.dumps(dict(audio_tuning.default_tuning(), hardware_apply=1)))
        refused('invalid')
        # The approval was never consumed by a refused attempt.
        self.policy(hardware_apply=True)
        self.assertIs(self.store.execute('audio.config.get', {})['hardware_apply_available'], True)
        self.assertEqual(self.store.execute('audio.config.apply', args)['revision'], 1)

    def test_rollback_operation_is_gated_like_apply(self):
        args, _, _ = self.applied()
        self.store.execute('audio.config.confirm', args)
        back = self.validated(dict(DEFAULT))
        self.policy(hardware_apply=False)
        with self.assertRaisesRegex(PermissionError, 'disabled by root policy'):
            self.store.execute('audio.config.rollback', back)
        self.policy(hardware_apply=True)
        with self.assertRaisesRegex(PermissionError, 'human approval required'):
            self.store.execute('audio.config.rollback', back)
        self.approve(back['proposal_id'])
        result = self.store.execute('audio.config.rollback', back)
        self.assertEqual(result['configuration'], DEFAULT)
        self.assertEqual(result['trial']['proposal_id'], back['proposal_id'])

    # --- gate 2: the approval record ----------------------------------------------------

    def test_no_approval_wrong_id_expired_or_unowned_approval_refused(self):
        self.policy(hardware_apply=True)
        args = self.validated(corrected())
        other = self.validated(corrected(headroom_db=-9))

        def refused():
            with self.assertRaisesRegex(PermissionError, 'human approval required'):
                self.store.execute('audio.config.apply', args)
            self.assert_unchanged()

        refused()  # no record at all
        self.approve(other['proposal_id'])  # a record for a different proposal
        refused()
        self.approve(args['proposal_id'], minutes=5, issued=self.clock.wall - 600)  # expired
        refused()
        self.approve(args['proposal_id'], minutes=5, issued=self.clock.wall + 600)  # not yet valid
        refused()
        record = audio_tuning.new_record('apply', 10, proposal_id=args['proposal_id'], now=self.clock.wall)
        record['expires'] = record['issued'] + 3600  # longer than an apply approval may live
        (self.worker.approvals / audio_tuning.record_name(record)).write_text(json.dumps(record))
        refused()
        self.worker.tuning_owner_uid = ME + 1  # records not written by the required owner
        self.policy(hardware_apply=True)
        self.approve(args['proposal_id'])
        with self.assertRaises(PermissionError): self.store.execute('audio.config.apply', args)
        self.assert_unchanged()

    def test_agent_supplied_arguments_cannot_stand_in_for_approval(self):
        self.policy(hardware_apply=True)
        args = self.validated(corrected())
        for extra in ({'user_confirmed': True}, {'approval': 'yes'}, {'nonce': 'a' * 32}):
            with self.assertRaises(ValueError): self.store.execute('audio.config.apply', dict(args, **extra))
        self.assert_unchanged()

    def test_reused_nonce_is_refused(self):
        args, record, _ = self.applied()
        self.store.execute('audio.config.revert', args)
        # The same record is still on disk and unexpired, and the same configuration proposed
        # again has a new id (new base revision); rewrite the record for it with the OLD nonce.
        again = self.validated(corrected())
        self.assertNotEqual(again['proposal_id'], args['proposal_id'])
        with self.assertRaisesRegex(PermissionError, 'human approval required'):
            self.store.execute('audio.config.apply', again)
        (self.worker.approvals / audio_tuning.record_name(record)).write_text(
            json.dumps(dict(record, proposal_id=again['proposal_id'])))
        with self.assertRaisesRegex(PermissionError, 'human approval required'):
            self.store.execute('audio.config.apply', again)
        self.assertEqual(self.store.state['configuration'], DEFAULT)
        # A restarted worker reads the consumed ledger from the evidence volume.
        self.store = self.fresh()
        again = self.validated(corrected())
        (self.worker.approvals / audio_tuning.record_name(record)).write_text(
            json.dumps(dict(record, proposal_id=again['proposal_id'])))
        with self.assertRaisesRegex(PermissionError, 'human approval required'):
            self.store.execute('audio.config.apply', again)

    def test_approval_is_consumed_before_the_change(self):
        self.policy(hardware_apply=True)
        args = self.validated(corrected())
        record = self.approve(args['proposal_id'])
        with patch.object(self.store, 'commit', side_effect=RuntimeError('injected')) as commit:
            with self.assertRaises(RuntimeError): self.store.execute('audio.config.apply', args)
            commit.assert_called_once()
        ledger = json.loads((self.worker.evidence / audio_tuning.LEDGER_NAME).read_text())
        self.assertEqual(ledger['consumed'][record['nonce']]['uses'], 1)
        with self.assertRaisesRegex(PermissionError, 'human approval required'):
            self.store.execute('audio.config.apply', args)
        self.assert_unchanged()
        # commit itself never runs in hardware mode without a trial built from an approval.
        with self.assertRaises(PermissionError):
            self.store.commit(self.store.proposals[args['proposal_id']]['proposal'], args['proposal_id'], 0)

    # --- other apply preconditions --------------------------------------------------------

    def test_unvalidated_stale_unknown_and_wrong_outputs_refused(self):
        self.policy(hardware_apply=True)
        plain = self.store.execute('audio.config.propose', {'configuration': corrected()})
        args = {'proposal_id': plain['proposal_id']}
        self.approve(args['proposal_id'])
        with self.assertRaisesRegex(ValueError, 'validate exact proposal'): self.store.execute('audio.config.apply', args)
        with self.assertRaisesRegex(ValueError, 'unknown proposal'):
            self.store.execute('audio.config.apply', {'proposal_id': 'c' * 64})
        # A 2.1 proposal against a stereo device policy: refused before the approval is used.
        sub = self.validated(dict(DEFAULT, layout='powered-sub-2.1', sub=5))
        record = self.approve(sub['proposal_id'])
        with self.assertRaisesRegex(PermissionError, 'device policy'): self.store.execute('audio.config.apply', sub)
        self.assertIsNotNone(self.store._approvals().find_apply(sub['proposal_id']))
        self.assertEqual(record['proposal_id'], sub['proposal_id'])
        swapped = self.validated(dict(DEFAULT, left=4, right=3))
        self.approve(swapped['proposal_id'])
        with self.assertRaisesRegex(PermissionError, 'device policy'): self.store.execute('audio.config.apply', swapped)
        self.assert_unchanged()

    def test_any_positive_gain_is_rejected_at_propose(self):
        for channel, gain in (('left', .1), ('right', 3), ('left', 1e-9)):
            spec = corrected(); spec['correction'][channel][0]['gain'] = gain
            with self.subTest(gain=gain), self.assertRaises(ValueError):
                self.store.execute('audio.config.propose', {'configuration': spec})
        spec = dict(DEFAULT, layout='powered-sub-2.1', sub=5, sub_alignment={'trim_db': .5, 'delay_ms': 0, 'invert': False})
        with self.assertRaises(ValueError): self.store.execute('audio.config.propose', {'configuration': spec})
        with self.assertRaises(ValueError):
            self.store.execute('audio.config.propose', {'configuration': dict(DEFAULT, headroom_db=-5)})
        self.assertEqual(self.store.proposals, {})

    def test_hardware_validate_is_allowed_and_uses_policy_protection(self):
        import subprocess
        self.policy(protection=dict(audio_tuning.default_tuning()['protection'], mains_highpass_hz=45.0))
        proposal = self.store.execute('audio.config.propose', {'configuration': corrected()})
        args = {'proposal_id': proposal['proposal_id']}
        with patch('garage_audio.audio_config.subprocess.run', return_value=subprocess.CompletedProcess([], 0, b'', b'')):
            self.assertTrue(self.store.execute('audio.config.validate', args)['validated'])
        graph = json.loads((self.worker.evidence / (args['proposal_id'] + '.yaml')).read_text())
        self.assertEqual(graph['filters']['protect_main_hp']['parameters']['freq'], 45.0)
        self.assertEqual(graph['devices']['playback']['type'], 'File')  # never a device
        self.assertEqual(self.worker.children, [])
        self.assertEqual(self.store.execute('audio.config.get', {})['pending'],
                         [{'proposal_id': args['proposal_id'], 'diff': proposal['diff']}])
        # An unusable policy or a route outside the device policy fails validation early.
        self.worker.tuning_policy.write_text('{')
        with patch('garage_audio.audio_config.subprocess.run', side_effect=AssertionError('not run')):
            with self.assertRaisesRegex(PermissionError, 'tuning policy invalid'):
                self.store.execute('audio.config.validate', args)
            self.policy()
            sub = self.store.execute('audio.config.propose', {'configuration': dict(DEFAULT, layout='powered-sub-2.1', sub=5)})
            with self.assertRaisesRegex(PermissionError, 'device policy'):
                self.store.execute('audio.config.validate', {'proposal_id': sub['proposal_id']})

    # --- the applied trial ----------------------------------------------------------------

    def test_valid_approval_persists_trial_and_correction_survives_restart_and_play(self):
        args, record, result = self.applied()
        self.assertEqual(result['configuration'], corrected())
        self.assertEqual(result['previous'], DEFAULT)
        self.assertEqual(result['trial'], {'proposal_id': args['proposal_id'], 'seconds_remaining': 900.0})
        self.assertEqual(result['approval_requirement'], 'root-held-record')
        self.assertIsNone(result['loaded'])  # nothing is loaded by apply; the next Play compiles it
        self.assertEqual((self.worker.state, self.worker.reason), ('off', 'configuration_apply'))
        saved = self.saved()
        self.assertEqual(saved['trial'], {'proposal_id': args['proposal_id'], 'nonce': record['nonce'],
                                          'expires_unix': NOW + 900})
        self.assertEqual(saved['previous'], DEFAULT)
        self.assertEqual(os.stat(self.worker.evidence / 'accepted-configuration.json').st_mode & 0o777, 0o600)
        # The "lost at next Play" regression: a restarted worker still has the correction,
        # and the graph Play compiles from that state contains the filters.
        restarted = self.fresh()
        self.assertEqual(restarted.state['configuration'], corrected())
        graph = hardware_graph(compile_graph(restarted.state['configuration'], '/unused'),
                               'hw:CARD=UMC1820,DEV=0', self.worker.outputs)
        self.assertEqual(graph['filters']['left_correction_0']['parameters'], {'type': 'Peaking', **CORRECTION['left'][0]})
        self.assertEqual(graph['filters']['right_correction_0']['parameters']['gain'], -2.5)
        self.assertIn({'type': 'Filter', 'channels': [2], 'names': ['left_correction_0']}, graph['pipeline'])
        self.assertEqual(graph['pipeline'][-1]['names'], ['protect_limiter'])
        self.assertEqual(restarted.execute('audio.config.get', {})['trial']['seconds_remaining'], 900.0)
        self.assertEqual(self.audit(), [{'op': 'apply', 'proposal_id': args['proposal_id'], 'nonce': record['nonce'],
                                         'revision': 1, 'time': NOW}])

    def test_start_owned_compiles_the_applied_correction(self):
        args, _, _ = self.applied()
        self.store.execute('audio.config.confirm', args)
        seen = {}

        def capture(graph, alsa, outputs, policy=None):
            seen['graph'] = graph
            raise RuntimeError('graph captured before any device')
        with patch.object(self.worker, 'network_valid', return_value=True), \
             patch('garage_audio.audio_device.hardware_graph', side_effect=capture), \
             patch('garage_audio.audio_device.DeviceLease') as lease:
            with self.assertRaisesRegex(RuntimeError, 'graph captured'): self.worker.start_owned(None)
            lease.assert_not_called()
        self.assertEqual(seen['graph']['filters']['left_correction_0']['parameters']['gain'], -4)

    def test_second_apply_during_trial_is_refused(self):
        args, _, _ = self.applied()
        second = self.validated(corrected(headroom_db=-9))
        self.approve(second['proposal_id'])
        with self.assertRaisesRegex(ValueError, 'trial pending'): self.store.execute('audio.config.apply', second)
        self.assertIsNotNone(self.store._approvals().find_apply(second['proposal_id']))  # not consumed
        self.assertEqual(self.store.state['configuration'], corrected())
        self.assertEqual(self.store.state['trial']['proposal_id'], args['proposal_id'])
        with self.assertRaises(ValueError): self.store.execute('audio.config.apply', args)  # stale and already used
        self.store.execute('audio.config.confirm', args)
        self.assertEqual(self.store.execute('audio.config.apply', second)['revision'], 2)

    def test_confirm_keeps_the_configuration(self):
        args, record, _ = self.applied()
        with self.assertRaisesRegex(ValueError, 'no trial pending'):
            self.store.execute('audio.config.confirm', {'proposal_id': 'd' * 64})
        self.clock.advance(899)
        result = self.store.execute('audio.config.confirm', args)
        self.assertIsNone(result['trial'])
        self.assertEqual((result['revision'], result['configuration']), (1, corrected()))
        self.assertIsNone(self.saved()['trial'])
        self.clock.advance(100000)
        self.assertIs(self.store.expire_trial(), False)
        self.assertEqual(self.fresh().state['configuration'], corrected())
        with self.assertRaisesRegex(ValueError, 'no trial pending'): self.store.execute('audio.config.confirm', args)
        self.assertEqual([entry['op'] for entry in self.audit()], ['apply', 'confirm'])
        self.assertEqual(self.audit()[1]['nonce'], record['nonce'])

    def test_revert_restores_previous_and_cannot_be_used_to_come_back(self):
        args, record, _ = self.applied()
        with self.assertRaisesRegex(ValueError, 'nothing to revert'):
            self.store.execute('audio.config.revert', {'proposal_id': 'd' * 64})
        self.worker.state = 'playing'
        result = self.store.execute('audio.config.revert', args)
        self.assertEqual((result['revision'], result['configuration'], result['previous'], result['trial']),
                         (2, DEFAULT, None, None))
        self.assertEqual((self.worker.state, self.worker.reason), ('off', 'configuration_reverted'))
        self.assertEqual(self.saved()['configuration'], DEFAULT)
        self.assertEqual(self.fresh().state['configuration'], DEFAULT)
        # Reverting is one-way: neither revert nor confirm brings the reverted configuration back.
        for op in ('audio.config.revert', 'audio.config.confirm', 'audio.config.apply'):
            with self.assertRaises(ValueError): self.store.execute(op, args)
        self.assertEqual(self.store.state['configuration'], DEFAULT)
        self.assertEqual(self.audit()[-1], {'op': 'revert', 'proposal_id': args['proposal_id'], 'nonce': record['nonce'],
                                            'revision': 2, 'time': NOW})

    def test_revert_after_confirm_needs_no_approval(self):
        args, _, _ = self.applied()
        self.store.execute('audio.config.confirm', args)
        self.policy(hardware_apply=False)  # even with the switch off: it only returns to the earlier state
        result = self.store.execute('audio.config.revert', args)
        self.assertEqual((result['revision'], result['configuration']), (2, DEFAULT))

    # --- dead-man -------------------------------------------------------------------------

    def test_unconfirmed_trial_reverts_at_the_deadline(self):
        args, record, _ = self.applied(confirm_seconds=120)
        self.assertEqual(self.store.execute('audio.config.get', {})['trial']['seconds_remaining'], 120.0)
        self.clock.advance(119)
        self.assertIs(self.store.expire_trial(), False)
        self.assertEqual(self.store.state['configuration'], corrected())
        self.worker.state = 'playing'
        self.clock.advance(1)
        self.assertIs(self.store.expire_trial(), True)
        self.assertEqual((self.worker.state, self.worker.reason), ('off', 'configuration_trial_expired'))
        self.assertEqual(self.store.state['configuration'], DEFAULT)
        self.assertEqual((self.saved()['configuration'], self.saved()['trial'], self.saved()['revision']), (DEFAULT, None, 2))
        self.assertIs(self.store.expire_trial(), False)
        with self.assertRaises(ValueError): self.store.execute('audio.config.confirm', args)
        self.assertEqual(self.audit()[-1], {'op': 'expire', 'proposal_id': args['proposal_id'], 'nonce': record['nonce'],
                                            'revision': 2, 'time': NOW + 120})

    def test_either_clock_alone_expires_the_trial(self):
        self.applied(confirm_seconds=120)
        self.clock.advance(120, wall=-5000)  # wall clock stepped back: the monotonic deadline still fires
        self.assertIs(self.store.expire_trial(), True)
        self.assertEqual(self.store.state['configuration'], DEFAULT)
        store = self.store
        self.store = self.fresh()
        args = self.validated(corrected())
        self.approve(args['proposal_id'])
        self.store.execute('audio.config.apply', args)
        self.clock.advance(0, wall=120)  # wall clock stepped forward: reverts early, never late
        self.assertIs(self.store.expire_trial(), True)
        self.assertIsNot(store, self.store)

    def test_late_confirm_reverts_instead(self):
        args, _, _ = self.applied(confirm_seconds=60)
        self.clock.advance(60)
        with self.assertRaisesRegex(ValueError, 'expired'): self.store.execute('audio.config.confirm', args)
        self.assertEqual(self.store.state['configuration'], DEFAULT)
        self.assertEqual(self.saved()['configuration'], DEFAULT)

    def test_restart_after_the_deadline_reverts(self):
        args, _, _ = self.applied(confirm_seconds=120)
        self.clock.advance(0, wall=121)  # the old process's monotonic clock is gone; wall time decides
        restarted = self.fresh()
        self.assertEqual(restarted.state['configuration'], DEFAULT)
        self.assertEqual(restarted.state['revision'], 2)
        self.assertIsNone(restarted.trial_deadline)
        self.assertEqual(self.worker.reason, 'configuration_trial_expired')
        self.assertEqual(self.saved()['configuration'], DEFAULT)
        self.assertEqual(self.audit()[-1]['op'], 'expire')
        self.assertEqual(self.fresh().state['revision'], 2)  # and only once

    def test_restart_inside_the_window_keeps_the_deadline(self):
        self.applied(confirm_seconds=120)
        self.clock.advance(100)
        restarted = self.fresh()
        self.assertEqual(restarted.state['configuration'], corrected())
        self.assertEqual(restarted.execute('audio.config.get', {})['trial']['seconds_remaining'], 20.0)
        self.clock.advance(19)
        self.assertIs(restarted.expire_trial(), False)
        self.clock.advance(1)
        self.assertIs(restarted.expire_trial(), True)
        self.assertEqual(restarted.state['configuration'], DEFAULT)

    def test_restart_cannot_stretch_the_window_and_bad_bookkeeping_reverts(self):
        self.applied(confirm_seconds=120)
        self.clock.advance(0, wall=-10 ** 6)  # wall clock far in the past at restart
        restarted = self.fresh()
        self.assertLessEqual(restarted.execute('audio.config.get', {})['trial']['seconds_remaining'], 3600)
        self.clock.advance(3600)
        self.assertIs(restarted.expire_trial(), True)
        for broken in ({'proposal_id': 'a' * 64}, 'yes', {'proposal_id': 'a' * 64, 'nonce': 'b' * 32, 'expires_unix': None},
                       {'proposal_id': 'a' * 64, 'nonce': 'b' * 32, 'expires_unix': 10 ** 400},
                       {'proposal_id': 'a' * 64, 'nonce': 'b' * 32, 'expires_unix': float('inf')}):
            with self.subTest(trial=broken):
                path = self.worker.evidence / 'accepted-configuration.json'
                state = {'revision': 7, 'configuration': corrected(), 'previous': dict(DEFAULT),
                         'binding': self.store.binding, 'proposal_id': 'a' * 64, 'trial': broken}
                path.write_text(json.dumps(state).replace('Infinity', '1e999'))
                self.assertEqual(self.fresh().state['configuration'], DEFAULT)
        state.update(previous=None, trial={'proposal_id': 'a' * 64, 'nonce': 'b' * 32, 'expires_unix': NOW})
        path.write_text(json.dumps(state))
        store = self.fresh()  # set aside, not a crash at every start
        self.assertEqual(store.state['configuration'], DEFAULT)
        self.assertEqual(store.reset_reason, 'configuration_reset_invalid')
        self.assertFalse(path.exists())

    def test_expiry_survives_a_storage_fault_and_a_busy_lock(self):
        self.applied(confirm_seconds=60)
        self.clock.advance(60)
        with self.store.lock:
            self.assertIs(self.store.expire_trial(), False)  # never waits: the guardian retries next loop
        with patch('garage_audio.audio_config.os.replace', side_effect=OSError('injected')):
            with self.assertRaises(OSError): self.store.expire_trial()
        self.assertEqual(self.store.state['configuration'], DEFAULT)  # reverted in memory regardless
        self.assertEqual(self.worker.reason, 'configuration_trial_expired')
        # The file still holds the expired trial, so a restart reverts again.
        self.assertEqual(self.fresh().state['configuration'], DEFAULT)

    def test_guardian_runs_the_dead_man(self):
        self.applied(confirm_seconds=60)
        self.worker.closed.clear()
        self.worker.guardian = threading.Thread(target=self.worker.guard, daemon=True)
        self.worker.guardian.start()
        threading.Event().wait(.2)  # several loops inside the window: nothing happens
        with self.store.lock:
            self.assertEqual(self.store.state['configuration'], corrected())
        done = threading.Event()
        real = self.store._revert_locked

        def observed(*args, **kwargs):
            try: return real(*args, **kwargs)
            finally: done.set()
        with patch.object(self.store, '_revert_locked', side_effect=observed):
            self.clock.advance(60)
            self.assertTrue(done.wait(5), 'guardian did not expire the trial')
        with self.store.lock:
            self.assertEqual(self.store.state['configuration'], DEFAULT)
        self.assertEqual(self.worker.reason, 'configuration_trial_expired')
        self.assertTrue(self.worker.guardian.is_alive())
        # A failing dead-man call must not stop the guardian's other duties.
        with patch.object(self.store, 'expire_trial', side_effect=RuntimeError('injected')) as failing:
            for _ in range(100):
                if failing.call_count >= 2: break
                threading.Event().wait(.05)
            self.assertGreaterEqual(failing.call_count, 2)
            self.assertTrue(self.worker.guardian.is_alive())

    # --- proposals and readback -----------------------------------------------------------

    def test_oldest_unvalidated_proposal_is_evicted_at_capacity(self):
        first = self.validated(corrected(headroom_db=-6.5))
        ids = [self.store.execute('audio.config.propose', {'configuration': corrected(headroom_db=-7 - i / 10)})['proposal_id']
               for i in range(MAX_PROPOSALS - 1)]
        self.assertEqual(len(self.store.proposals), MAX_PROPOSALS)
        newest = self.store.execute('audio.config.propose', {'configuration': corrected(headroom_db=-30)})['proposal_id']
        self.assertEqual(len(self.store.proposals), MAX_PROPOSALS)
        self.assertIn(first['proposal_id'], self.store.proposals)  # validated: kept
        self.assertNotIn(ids[0], self.store.proposals)  # oldest unvalidated: evicted
        self.assertIn(ids[1], self.store.proposals)
        self.assertIn(newest, self.store.proposals)
        # Proposing the same thing again neither duplicates it nor drops its validation.
        again = self.store.execute('audio.config.propose', {'configuration': corrected(headroom_db=-6.5)})
        self.assertEqual((again['proposal_id'], again['validated']), (first['proposal_id'], True))
        self.assertEqual(len(self.store.proposals), MAX_PROPOSALS)
        # All validated: still never a dead end.
        for record in self.store.proposals.values(): record['validated'] = True
        self.store.execute('audio.config.propose', {'configuration': corrected(headroom_db=-31)})
        self.assertEqual(len(self.store.proposals), MAX_PROPOSALS)

    def test_get_lists_at_most_four_current_validated_proposals_within_the_reply_limit(self):
        full = [{'freq': 123.456 + i, 'q': 2.3456, 'gain': -11.2345} for i in range(6)]
        self.worker.outputs = [3, 4, 5]
        self.store = self.fresh()
        ids = []
        for i in range(6):
            spec = dict(DEFAULT, layout='powered-sub-2.1', sub=5, headroom_db=-10 - i,
                        correction={'left': full, 'right': full, 'sub': full},
                        crossover={'mains_highpass_hz': 90.5, 'sub_lowpass_hz': 70.5},
                        sub_alignment={'trim_db': -3.5, 'delay_ms': 2.25, 'invert': True}, mains_delay_ms=1.5)
            ids.append(self.validated(spec)['proposal_id'])
        self.store.execute('audio.config.propose', {'configuration': dict(DEFAULT, layout='powered-sub-2.1', sub=5, headroom_db=-40)})
        state = self.store.execute('audio.config.get', {})
        self.assertEqual([entry['proposal_id'] for entry in state['pending']], ids[-MAX_PENDING:])
        self.assertEqual(set(state['pending'][0]), {'proposal_id', 'diff'})
        self.assertEqual(state['pending'][0]['diff']['headroom_db'], {'before': -6, 'after': -12})
        # Worst case: the largest configuration applied over itself, loaded, with four full diffs.
        self.policy(hardware_apply=True)
        self.approve(ids[-1])
        self.store.execute('audio.config.apply', {'proposal_id': ids[-1]})
        self.assertEqual(self.store.execute('audio.config.get', {})['pending'], [])  # stale after the apply
        big = self.store.state['configuration']
        self.store.state['previous'] = big
        self.worker.loaded_configuration = big
        for i in range(4):
            self.validated(dict(DEFAULT, layout='powered-sub-2.1', sub=5, headroom_db=-20 - i))
        reply = json.dumps({'ok': True, 'result': self.store.execute('audio.config.get', {})}).encode() + b'\n'
        self.assertLessEqual(len(reply), audio_public.MAX_REPLY)

    # --- saved state that cannot be used ---------------------------------------------------

    def aside(self):
        names = [p.name for p in self.worker.evidence.iterdir() if p.name.startswith('accepted-configuration.json')]
        return sorted(names)

    def test_changed_policy_outputs_reset_to_the_policy_default(self):
        args, _, _ = self.applied()  # a pending trial for the old outputs goes with it
        original = self.store.path.read_bytes()
        self.worker.outputs = [3, 4, 5]
        store = self.store = self.fresh()
        reason = 'configuration_reset_policy_outputs_changed'
        self.assertEqual(store.state, {'revision': 0, 'configuration': dict(DEFAULT, layout='powered-sub-2.1', sub=5), 'previous': None})
        self.assertEqual((store.reset_reason, store.get()['reset_reason'], self.worker.status()['reason']), (reason,) * 3)
        self.assertEqual(audio_public._status(self.worker.status())['reason'], reason)
        self.assertEqual(self.aside(), ['accepted-configuration.json.superseded-1'])
        self.assertEqual((store.path.parent / self.aside()[0]).read_bytes(), original)
        self.assertEqual(self.audit()[-1]['op'], reason)
        self.assertIsNone(store.trial_deadline)
        with self.assertRaisesRegex(ValueError, 'no trial pending'): store.execute('audio.config.confirm', args)
        hardware_graph(compile_graph(store.state['configuration'], '/unused'), 'hw:CARD=UMC1820,DEV=0', [3, 4, 5])
        # The next accepted change clears the notice; a second reset keeps the first file.
        self.applied(dict(DEFAULT, layout='powered-sub-2.1', sub=5, headroom_db=-9))
        self.assertIsNone(self.store.get()['reset_reason'])
        self.worker.outputs = [3, 4]
        self.assertEqual(self.fresh().state['configuration'], DEFAULT)
        self.assertEqual(self.aside(), ['accepted-configuration.json.superseded-1', 'accepted-configuration.json.superseded-1-1'])
        self.assertIsNone(self.fresh().reset_reason)

    def test_unusable_saved_state_is_moved_aside(self):
        path = self.worker.evidence / 'accepted-configuration.json'
        good = {'revision': 2, 'configuration': corrected(), 'previous': dict(DEFAULT), 'binding': self.store.binding, 'proposal_id': 'a' * 64}
        cases = [b'', b'{', b'\xff\xfe', b'[]', b'null', b'[' * 100000,
                 *(json.dumps(value).encode() for value in (
                     dict(good, configuration=dict(DEFAULT, headroom_db=0)), dict(good, configuration=None),
                     dict(good, previous={'layout': 'stereo'}), dict(good, binding={'kind': 'file'}),
                     dict(good, revision='../2'), dict(good, revision=True),
                     dict(good, proposal_id=float('nan')), dict(good, configuration=dict(DEFAULT, headroom_db=-10 ** 400)),
                     dict(good, previous=None, trial={'proposal_id': 'a' * 64, 'nonce': 'b' * 32, 'expires_unix': NOW + 60}), {k: v for k, v in good.items() if k != 'binding'}))]
        for index, data in enumerate(cases):
            with self.subTest(data=data[:60]):
                path.write_bytes(data)
                store = self.fresh()
                self.assertEqual((store.state['configuration'], store.state['revision']), (DEFAULT, 0))
                self.assertEqual(store.reset_reason, 'configuration_reset_invalid')
                name = f'accepted-configuration.json.invalid-{int(NOW)}' + (f'-{index}' if index else '')
                self.assertEqual((self.worker.evidence / name).read_bytes(), data)
                self.assertFalse(path.exists())
        path.write_text('{')
        with patch('garage_audio.audio_config.os.replace', side_effect=OSError('read-only')):
            self.assertEqual(self.fresh().state['configuration'], DEFAULT)  # still no crash
        path.write_text(json.dumps(good))
        store = self.fresh()
        self.assertEqual((store.state, store.reset_reason), (good, None))

    def test_file_mode_keeps_any_valid_virtual_route(self):
        self.worker.mode = 'file'
        path = self.worker.evidence / 'accepted-configuration.json'
        saved = {'revision': 1, 'configuration': dict(DEFAULT, layout='powered-sub-2.1', left=7, right=8, sub=9),
                 'previous': None, 'binding': self.fresh().binding}
        path.write_text(json.dumps(saved))
        store = self.fresh()
        self.assertEqual((store.state, store.reset_reason), (saved, None))
        saved['configuration'] = {'layout': 'powered-sub-2.1', 'headroom_db': -6, 'outputs': {'sub': 9, 'left': 7, 'right': 8}}
        path.write_text(json.dumps(saved))
        self.assertEqual(self.fresh().state['configuration']['outputs'], {'main_left': 7, 'main_right': 8, 'sub_1': 9})
        self.assertEqual(self.worker.status()['outputs'], [7, 8, 9])

    def test_four_role_readback_stays_within_the_reply_limit(self):
        full = [{'freq': 123.456 + i, 'q': 2.3456, 'gain': -11.2345} for i in range(6)]
        roles = ('main_left', 'main_right', 'sub_1', 'sub_2')

        def spec(headroom):
            return {'schema': 2, 'layout': '2.2', 'headroom_db': headroom, 'outputs': dict(zip(roles, (3, 4, 5, 6))),
                    'sub_feed': 'stereo', 'crossover_hz': 77.5, 'crossover': {'mains_highpass_hz': 90.5, 'sub_lowpass_hz': 70.5},
                    'alignment': {role: {'trim_db': -3.25, 'delay_ms': 12.25} for role in roles},
                    'correction': {role: [dict(eq) for eq in full] for role in roles}}
        self.worker.outputs = [3, 4, 5, 6]
        self.applied(spec(-10.5))
        self.store.state['previous'] = self.worker.loaded_configuration = self.store.state['configuration']
        changed = spec(-20.5)
        for role in roles:
            for eq in changed['correction'][role]: eq['gain'] = -9.8765
        for i in range(4): self.validated(dict(changed, headroom_db=-20.5 - i))
        state = self.store.execute('audio.config.get', {})
        size = len(json.dumps({'ok': True, 'result': state}).encode()) + 1
        self.assertLessEqual(size, audio_public.MAX_REPLY)
        self.assertGreaterEqual(len(state['pending']), 1)
        self.assertEqual(state['pending'][-1]['diff']['headroom_db']['after'], -23.5)  # newest kept

    def test_file_mode_is_unchanged_no_approval_no_trial(self):
        import subprocess
        worker = Worker(self.root / 'file', self.root / 'file-evidence')
        self.addCleanup(self.close, worker)
        store = worker.configurations
        proposal = store.execute('audio.config.propose', {'configuration': corrected()})
        self.assertEqual(proposal['approval_requirement'], 'none-file-only')
        args = {'proposal_id': proposal['proposal_id']}
        with patch('garage_audio.audio_tuning.load_tuning', side_effect=AssertionError('not read in FILE mode')), \
             patch('garage_audio.audio_tuning.Approvals', side_effect=AssertionError('not read in FILE mode')):
            with patch('garage_audio.audio_config.subprocess.run', return_value=subprocess.CompletedProcess([], 0, b'', b'')):
                store.execute('audio.config.validate', args)
            result = store.execute('audio.config.apply', args)
            self.assertEqual((result['revision'], result['trial'], result['hardware_apply_available']), (1, None, False))
            self.assertEqual(result['tuning_policy_status'], 'not_applicable')
            self.assertEqual((result['measurement_available'], result['protection']), (False, DEFAULT_PROTECTION))
            self.assertNotIn('trial', json.loads(store.path.read_text()))
            self.assertIs(store.expire_trial(), False)
            with self.assertRaisesRegex(ValueError, 'no trial pending'): store.execute('audio.config.confirm', args)
            self.assertFalse((worker.evidence / AUDIT_NAME).exists())


if __name__ == '__main__': unittest.main()
