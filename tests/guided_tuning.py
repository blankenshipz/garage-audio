"""Guided room tuning: phases, persistence, safety limits, adapters and the tune command.

Standard library only. Measurements are computed curves and the hardware is a list that records
what was applied; no device, sound or network. Synthetic results are not acoustic proof.
"""
import contextlib
import copy
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from garage_audio import audio_config, cli, guided_tuning as gt

ROOT = Path(__file__).resolve().parents[1]
SUB = audio_config.default_configuration([3, 4, 5])
BIAMP = {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6, 'crossover': {'tweeter_highpass_hz': 2500},
         'outputs': {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}}
PROTECTION = dict(audio_config.DEFAULT_PROTECTION)
CUT = {'freq': 60, 'q': 4, 'gain': -4}


def curve(peak=60, height=9, low=20, high=1000, rolloff=None, null=None):
    """Points at 1/24 octave: one resonance, optionally a low roll-off and a narrow dip."""
    points = []
    for index in range(int(24 * math.log2(high / low)) + 1):
        hz = low * 2 ** (index / 24)
        db = height * math.exp(-(math.log2(hz / peak) / .15) ** 2)
        if rolloff and hz < rolloff: db -= 24 * math.log2(rolloff / hz)
        if null: db -= 15 * math.exp(-(math.log2(hz / null) / .08) ** 2)
        points.append([hz, db])
    return points


def measured(**changes):
    return {'measurement': {'source': 'synthetic', 'level_dbfs': -30,
                            'channels': {'left': curve(), 'right': curve(60, 8)}, **changes}}


class Rig:
    """A live system in memory."""

    def __init__(self, configuration=audio_config.DEFAULT, protection=PROTECTION, **checks):
        self.state = {'configuration': copy.deepcopy(configuration), 'protection': dict(protection)}
        self.original = copy.deepcopy(self.state['configuration'])
        self.checks = {'hardware': True, 'dac': True, 'microphone': True, **checks}
        self.applied, self.contexts, self.answer = [], [], lambda slot: {'ok': True, 'zero_pop': True}
        self.adapter = gt.Adapter('rig', live=True, preflight=lambda context: self.checks,
                                  capture_baseline=lambda: copy.deepcopy(self.state),
                                  measure=lambda context: measured()['measurement'], apply=self.apply)

    def apply(self, state, context):
        self.contexts.append(context)
        answer = self.answer(context['slot'])
        self.state = state
        self.applied.append(context['slot'])
        return answer


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name).resolve() / 'state'
        self.file = self.dir / gt.SESSION_FILE

    def refused(self, code, call, *args, **kwargs):
        with self.assertRaises(gt.GuidedTuningError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        json.dumps(caught.exception.payload(), allow_nan=False)
        return caught.exception

    def to(self, phase, adapter=None, inputs=None, **start):
        """Start a session and advance it to a phase."""
        status = gt.start_session(self.dir, adapter=adapter, **start)
        while status['phase'] != phase:
            given = (inputs or measured()) if status['phase'] == 'baseline_measure' else None
            status = gt.advance_step(self.dir, given, adapter=adapter)
        return status

    def edit(self, change):
        record = json.loads(self.file.read_text())
        change(record)
        self.file.write_text(json.dumps(record))

    def no_temporary_files(self):
        self.assertEqual([str(p) for p in self.dir.rglob('*') if p.name.endswith('.tmp')], [])


class HappyPath(Case):
    def test_from_start_to_a_saved_profile(self):
        rig = Rig()
        a = rig.adapter
        status = gt.start_session(self.dir, {'low_hz': 20, 'high_hz': 1000, 'tilt_db': 0}, 'evening', -20, adapter=a)
        self.assertEqual((status['phase'], status['completed_steps']), ('preflight', []))
        self.assertEqual({c['status'] for c in status['checks']}, {'pass'})
        self.assertEqual(status['baseline']['source'], 'adapter')
        self.assertEqual(rig.applied, [])
        self.assertEqual(gt.advance_step(self.dir, adapter=a)['phase'], 'baseline_measure')
        self.assertEqual(gt.advance_step(self.dir, adapter=a)['phase'], 'analyze_room')  # adapter.measure
        status = gt.advance_step(self.dir, adapter=a)
        self.assertEqual(status['phase'], 'propose_correction')
        analysis = status['analysis']
        for channel in ('left', 'right'):
            peak = analysis['channels'][channel]['modal_peaks'][0]
            self.assertAlmostEqual(peak['frequency_hz'], 60, delta=2)
            self.assertTrue(peak['correctable'])
            self.assertLess(peak['proposed_change_db'], -1)
            self.assertTrue(analysis['recommended_filters'][channel])
            fit = analysis['channels'][channel]['fit_rms_db']
            self.assertLess(fit['after'], fit['before'])
        self.assertFalse(analysis['delay']['available'])  # magnitude says nothing about time
        status = gt.advance_step(self.dir, adapter=a)
        self.assertEqual((status['phase'], status['ab']['active_slot']), ('ab_audition', 'baseline'))
        self.assertEqual(rig.applied, [])  # proposing never applies
        gains = [f['gain'] for c in status['candidate']['configuration']['correction'].values() for f in c]
        self.assertTrue(gains and all(-12 <= gain <= 0 for gain in gains))
        gt.set_ab_slot(self.dir, 'candidate', adapter=a)
        self.assertEqual(rig.state['configuration'], status['candidate']['configuration'])
        self.assertTrue(rig.state['limiter_enabled'])
        gt.set_ab_slot(self.dir, 'baseline', adapter=a)
        self.assertEqual(rig.state['configuration'], rig.original)
        self.assertFalse(gt.set_ab_slot(self.dir, 'baseline', adapter=a)['result']['changed'])
        self.assertEqual(rig.applied, ['candidate', 'baseline'])
        done = gt.commit_session(self.dir, adapter=a)
        self.assertEqual((done['phase'], done['terminal'], done['completed_steps']), ('committed', True, list(gt.STEPS)))
        self.assertEqual(rig.state['configuration'], status['candidate']['configuration'])  # commit makes it active
        profile = json.loads((self.dir / gt.PROFILE_DIRECTORY / 'evening.json').read_text())
        snapshot = json.loads((self.dir / gt.PROFILE_DIRECTORY / 'evening.snapshot.json').read_text())
        self.assertEqual(profile['state']['configuration'], rig.state['configuration'])
        self.assertEqual(profile['snapshot_id'], snapshot['snapshot_id'])
        self.assertEqual(profile['baseline']['state']['configuration'], rig.original)
        self.assertTrue(profile['auditioned'])
        self.assertFalse(profile['acoustic_improvement_verified'])
        self.no_temporary_files()

    def test_the_offline_default_touches_nothing_and_says_so(self):
        status = self.to('ab_audition')
        self.assertEqual(status['baseline']['source'], 'placeholder')
        self.assertEqual({c['check']: c['status'] for c in status['checks']}['dac'], 'not_checked')
        result = gt.set_ab_slot(self.dir, 'candidate')['result']
        self.assertEqual((result['applied_live'], result['zero_pop']), (False, None))
        self.assertTrue(gt.commit_session(self.dir)['result']['profile_name'].startswith('guided-'))

    def test_every_reply_is_json_and_has_the_same_keys(self):
        none = gt.get_status(self.dir)
        self.assertEqual((none['phase'], none['session_id'], none['next_action']['operation']),
                         ('none', None, 'start_session'))
        self.assertFalse(self.dir.exists())  # reading creates nothing
        status = self.to('ab_audition')
        json.dumps(status, allow_nan=False)
        self.assertEqual(set(status) - set(none), {'created_unix', 'updated_unix', 'result'})
        self.assertEqual(status['guardrails']['play_cap_seconds'], 4 * 3600)

    def test_sub_suggestions(self):
        inputs = measured(channels={'left': curve(150, 5, rolloff=140), 'right': curve(150, 5, rolloff=140),
                                    'sub': curve(45, 8, high=300)}, arrival_ms={'left': 5, 'right': 5, 'sub': 9})
        baseline = {**SUB, 'mains_delay_ms': 1}
        analysis = self.to('propose_correction', inputs=inputs, baseline=baseline)['analysis']
        self.assertTrue(analysis['crossover']['change'])
        self.assertTrue(80 < analysis['crossover']['crossover_hz'] <= 160)
        # The mains already had 1 ms, so they need 5 ms in all.
        self.assertEqual(analysis['delay']['delay_ms'], {'left': 5, 'right': 5, 'sub': 0})
        candidate = gt.advance_step(self.dir)['candidate']
        self.assertEqual(set(candidate['diff']), {'correction'})  # suggestions are not applied

    def test_mains_that_reach_the_crossover_keep_it(self):
        inputs = measured(channels={'left': curve(150, 5, rolloff=80), 'right': curve(150, 5, rolloff=80)})
        crossover = self.to('propose_correction', inputs=inputs, baseline=SUB)['analysis']['crossover']
        self.assertEqual((crossover['change'], crossover['crossover_hz']), (False, 80))

    def test_a_dip_is_reported_and_never_filled(self):
        inputs = measured(channels={'left': curve(null=200)})
        analysis = self.to('propose_correction', inputs=inputs)['analysis']
        self.assertAlmostEqual(analysis['channels']['left']['nulls'][0]['frequency_hz'], 200, delta=6)
        self.assertIn('null', [f['code'] for f in analysis['findings']])

    def test_supplied_filters_and_candidate(self):
        self.to('analyze_room')
        status = gt.advance_step(self.dir, {'analysis': {'filters': {'left': [CUT]}}})
        self.assertEqual(status['analysis']['recommended_filters'], {'left': [CUT]})
        candidate = {**audio_config.DEFAULT, 'headroom_db': -9}
        status = gt.advance_step(self.dir, {'candidate': candidate})
        self.assertEqual(status['candidate']['configuration'], candidate)

    def test_flat_room_gives_no_candidate(self):
        self.to('propose_correction', inputs=measured(channels={'left': curve(height=0)}))
        self.refused('no_useful_cut', gt.advance_step, self.dir)

    def test_an_existing_correction_is_not_replaced_silently(self):
        baseline = {**audio_config.DEFAULT, 'correction': {'left': [CUT], 'right': [], 'sub': []}}
        status = self.to('propose_correction', baseline=baseline)
        self.assertIn('warn', [c['status'] for c in status['checks']])
        self.refused('uncorrected_baseline_required', gt.advance_step, self.dir)


class Persistence(Case):
    def test_resume_in_a_new_process_and_after_a_reload(self):
        expected = self.to('ab_audition')
        done = subprocess.run([sys.executable, '-m', 'garage_audio.cli', 'tune', 'status', '--json', '--state-dir',
                               str(self.dir)], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        expected.pop('result')
        self.assertEqual(json.loads(done.stdout), expected)
        # A second copy of the module, so that the classes the other tests hold stay the same.
        spec = importlib.util.spec_from_file_location('garage_audio.guided_tuning_again', gt.__file__)
        again = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(again)
        self.assertEqual(again.get_status(self.dir), expected)
        self.assertEqual(again.commit_session(self.dir)['phase'], 'committed')

    def test_private_files_and_no_leftovers(self):
        self.to('ab_audition')
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.dir.stat().st_mode & 0o777, 0o700)
        self.assertEqual([p.name for p in self.dir.iterdir()], [gt.SESSION_FILE])

    def test_stale_temporary_files_are_removed_but_only_ours(self):
        self.to('baseline_measure')
        ours, other = self.dir / f'.guided-tuning-{"a" * 32}.tmp', self.dir / f'{"b" * 32}.tmp'
        for path in (ours, other): path.write_text('{"cut')
        gt.get_status(self.dir)
        self.assertTrue(ours.exists())  # a read changes nothing
        gt.advance_step(self.dir, measured())
        self.assertFalse(ours.exists())
        self.assertTrue(other.exists())  # another writer of the directory may still need it

    def test_a_failed_write_keeps_the_old_record(self):
        self.to('baseline_measure')
        before = self.file.read_bytes()
        with mock.patch.object(gt.os, 'replace', side_effect=OSError('full')):
            self.refused('storage_failed', gt.advance_step, self.dir, measured())
        self.assertEqual(self.file.read_bytes(), before)
        self.no_temporary_files()

    def test_the_file_and_the_directory_are_synced(self):
        with mock.patch.object(gt.os, 'fsync', wraps=os.fsync) as sync:
            gt.start_session(self.dir)
        self.assertGreaterEqual(sync.call_count, 2)

    def test_damaged_records_are_reported_and_left_alone(self):
        gt.start_session(self.dir)
        good = json.loads(self.file.read_text())
        for text in ('', '{"schema": 1', '[]', '{"schema": NaN}', '{}', '[' * 100000,
                     json.dumps({**good, 'schema': 99}), json.dumps({**good, 'schema': True}),
                     json.dumps({**good, 'extra': 1}), json.dumps({**good, 'phase': 'ab_audition'}),
                     json.dumps({**good, 'phase': []}), json.dumps({**good, 'baseline': None}),
                     json.dumps({**good, 'active_slot': 'candidate'})):
            with self.subTest(text[:40]):
                self.file.write_text(text)
                self.refused('session_unreadable', gt.get_status, self.dir)
                # With an intact baseline the session can still be ended, so it counts as open.
                code = 'session_active' if '"active_slot": "candidate"' in text else 'session_unreadable'
                self.refused(code, gt.start_session, self.dir)
                self.assertEqual(self.file.read_text(), text)

    def test_an_unsafe_directory_is_refused(self):
        self.dir.mkdir(mode=0o755)
        self.dir.chmod(0o755)
        self.refused('state_dir_unusable', gt.start_session, self.dir)

    def test_a_second_writer_is_refused(self):
        gt.start_session(self.dir)
        with gt._exclusive(self.dir):
            self.refused('session_busy', gt.advance_step, self.dir)
            self.assertEqual(gt.get_status(self.dir)['phase'], 'preflight')


class Leaving(Case):
    def test_rollback_restores_the_baseline(self):
        for slot in gt.SLOTS:
            with self.subTest(slot):
                rig = Rig(SUB)
                self.to('ab_audition', adapter=rig.adapter)
                gt.set_ab_slot(self.dir, slot, adapter=rig.adapter)
                status = gt.rollback_session(self.dir, adapter=rig.adapter)
                self.assertEqual((status['phase'], status['ab']['active_slot']), ('rolled_back', 'baseline'))
                self.assertEqual(rig.applied[-1], 'baseline')
                self.assertEqual(rig.state['configuration'], rig.original)

    def test_cancel_restores_only_when_needed(self):
        rig = Rig()
        self.to('ab_audition', adapter=rig.adapter)
        self.assertFalse(gt.cancel_session(self.dir, adapter=rig.adapter)['result']['baseline_restored'])
        self.assertEqual(rig.applied, [])
        self.to('ab_audition', adapter=rig.adapter)
        gt.set_ab_slot(self.dir, 'candidate', adapter=rig.adapter)
        status = gt.cancel_session(self.dir, adapter=rig.adapter)
        self.assertEqual((status['phase'], status['result']['baseline_restored']), ('cancelled', True))
        self.assertEqual(rig.state['configuration'], rig.original)

    def test_a_terminal_session_is_final_and_can_be_replaced(self):
        first = gt.start_session(self.dir)['session_id']
        gt.cancel_session(self.dir)
        for call in (gt.advance_step, gt.commit_session, gt.rollback_session, gt.cancel_session):
            self.refused('session_finished', call, self.dir)
        self.refused('session_finished', gt.set_ab_slot, self.dir, 'baseline')
        self.assertNotEqual(gt.start_session(self.dir)['session_id'], first)
        self.assertEqual(json.loads((self.dir / gt.PREVIOUS_FILE).read_text())['session_id'], first)

    def test_an_offline_caller_cannot_claim_to_restore_a_live_system(self):
        rig = Rig()
        self.to('ab_audition', adapter=rig.adapter)
        gt.set_ab_slot(self.dir, 'candidate', adapter=rig.adapter)
        for call in (gt.rollback_session, gt.cancel_session, gt.commit_session):
            self.refused('adapter_mismatch', call, self.dir)
        self.assertEqual(gt.get_status(self.dir)['ab']['active_slot'], 'candidate')
        gt.cancel_session(self.dir, adapter=rig.adapter)


class Adapters(Case):
    def test_a_failed_check_blocks_until_it_passes(self):
        rig = Rig(microphone={'ok': False, 'detail': 'not connected'})
        gt.start_session(self.dir, adapter=rig.adapter)
        self.assertIn('microphone', self.refused('preflight_failed', gt.advance_step, self.dir, adapter=rig.adapter).message)
        rig.checks['microphone'] = None  # a live check without an answer is no pass
        self.refused('preflight_failed', gt.advance_step, self.dir, adapter=rig.adapter)
        rig.checks['microphone'] = True
        self.assertEqual(gt.advance_step(self.dir, adapter=rig.adapter)['phase'], 'baseline_measure')

    def test_callbacks_that_raise(self):
        rig = Rig()
        boom = mock.Mock(side_effect=RuntimeError('boom'))
        rig.adapter.capture_baseline = boom
        self.refused('baseline_capture_failed', gt.start_session, self.dir, adapter=rig.adapter)
        self.assertFalse(self.file.exists())
        rig = Rig()
        self.to('baseline_measure', adapter=rig.adapter)
        rig.adapter.measure = boom
        self.refused('measurement_failed', gt.advance_step, self.dir, adapter=rig.adapter)
        gt.cancel_session(self.dir)
        rig.adapter.preflight = boom
        gt.start_session(self.dir, adapter=rig.adapter)
        self.refused('preflight_failed', gt.advance_step, self.dir, adapter=rig.adapter)

    def test_a_live_adapter_must_capture_and_apply(self):
        self.refused('adapter_invalid', gt.Adapter, 'half', live=True)
        self.refused('invalid_arguments', gt.start_session, self.dir, baseline=SUB, adapter=Rig().adapter)

    def test_the_baseline_is_on_disk_before_anything_is_applied(self):
        rig, seen = Rig(), []

        def look(slot):
            seen.append(json.loads(self.file.read_text()))
            return {'ok': True, 'zero_pop': True}
        rig.answer = look
        self.to('ab_audition', adapter=rig.adapter)
        gt.set_ab_slot(self.dir, 'candidate', adapter=rig.adapter)
        self.assertEqual(seen[0]['baseline']['state']['configuration'], rig.original)
        self.assertEqual(seen[0]['pending_slot'], 'candidate')
        self.assertTrue(rig.contexts[0]['zero_pop'])

    def test_a_failed_switch_returns_to_the_baseline(self):
        for answer in (None, {'ok': False}, {'ok': True, 'zero_pop': False}):
            with self.subTest(answer):
                rig = Rig()
                rig.answer = lambda slot: answer if slot == 'candidate' else {'ok': True}
                self.to('ab_audition', adapter=rig.adapter)
                error = self.refused('apply_failed', gt.set_ab_slot, self.dir, 'candidate', adapter=rig.adapter)
                self.assertTrue(error.details['baseline_restored'])
                self.assertEqual(rig.state['configuration'], rig.original)
                ab = gt.get_status(self.dir)['ab']
                self.assertEqual((ab['active_slot'], ab['pending_slot'], ab['auditioned']), ('baseline', None, False))
                gt.cancel_session(self.dir, adapter=rig.adapter)

    def test_an_uncertain_switch_is_remembered_and_cancel_repairs_it(self):
        rig = Rig()
        self.to('ab_audition', adapter=rig.adapter)
        rig.answer = lambda slot: {'ok': False}
        self.refused('apply_failed', gt.set_ab_slot, self.dir, 'candidate', adapter=rig.adapter)
        self.refused('apply_failed', gt.cancel_session, self.dir, adapter=rig.adapter)
        status = gt.get_status(self.dir)
        self.assertEqual(status['phase'], 'ab_audition')
        self.assertIsNotNone(status['ab']['pending_slot'])
        self.assertEqual(status['next_action']['operation'], 'cancel_session')
        rig.answer = lambda slot: {'ok': True}
        self.assertTrue(gt.cancel_session(self.dir, adapter=rig.adapter)['result']['baseline_restored'])
        self.assertEqual(rig.state['configuration'], rig.original)


class Safety(Case):
    def test_levels(self):
        for level in (-11.9, 0, math.nan, math.inf, True, '-20', 10 ** 400):
            self.refused('measurement_level_refused', gt.start_session, self.dir, measurement_level_dbfs=level)
        for level in (-19.9, math.nan):
            self.refused('identify_level_refused', gt.start_session, self.dir, identify_level_dbfs=level)
        self.assertFalse(self.file.exists())
        status = gt.start_session(self.dir, measurement_level_dbfs=-12, identify_level_dbfs=-20)
        self.assertEqual(status['guardrails']['measurement_level_dbfs'], -12)
        gt.advance_step(self.dir)
        self.refused('measurement_level_refused', gt.advance_step, self.dir, measured(level_dbfs=-6))
        self.refused('identify_level_refused', gt.advance_step, self.dir, measured(identify_level_dbfs=-15))
        self.assertEqual(gt.get_status(self.dir)['phase'], 'baseline_measure')

    def test_boosts(self):
        self.to('analyze_room')
        for kind in ({}, {'type': 'Lowshelf', 'q': .5}):
            for gain in (.1, 6, math.nan, math.inf, None, True):
                bad = {**CUT, **kind, 'gain': gain}
                self.refused('eq_boost_refused', gt.advance_step, self.dir, {'analysis': {'filters': {'left': [bad]}}})
        gt.advance_step(self.dir)
        boosted = {**audio_config.DEFAULT, 'correction': {'left': [{**CUT, 'gain': 3}], 'right': [], 'sub': []}}
        self.refused('eq_boost_refused', gt.advance_step, self.dir, {'candidate': boosted})
        self.assertEqual(gt.get_status(self.dir)['phase'], 'propose_correction')

    def test_a_boosted_baseline_is_refused(self):
        bad = {**audio_config.DEFAULT, 'correction': {'left': [{**CUT, 'gain': 1}], 'right': [], 'sub': []}}
        self.refused('eq_boost_refused', gt.start_session, self.dir, baseline=bad)

    def test_tweeter_floor(self):
        def biamp(hz): return {**BIAMP, 'crossover': {'tweeter_highpass_hz': hz}}
        for hz in (799, 0, None, math.nan):
            self.refused('tweeter_highpass_refused', gt.start_session, self.dir, baseline=biamp(hz))
        policy = {**PROTECTION, 'tweeter_highpass_hz': 2000}
        self.refused('tweeter_highpass_refused', gt.start_session, self.dir,
                     baseline={'configuration': biamp(1500), 'protection': policy})
        self.refused('tweeter_highpass_refused', gt.start_session, self.dir, baseline=biamp(1500), tweeter_floor_hz=2000)
        # A lower request does not lower either floor.
        self.refused('tweeter_highpass_refused', gt.start_session, self.dir, baseline=biamp(700), tweeter_floor_hz=100)
        status = self.to('propose_correction', baseline=BIAMP, tweeter_floor_hz=2000)
        self.assertEqual(status['guardrails']['tweeter_highpass_min_hz'], 2000)
        self.refused('tweeter_highpass_refused', gt.advance_step, self.dir, {'candidate': biamp(1999)})

    def test_limiter_and_protection(self):
        base = dict(audio_config.DEFAULT)
        for state in ({'configuration': base, 'protection': {**PROTECTION, 'limiter_db': None}},
                      {'configuration': base, 'protection': {**PROTECTION, 'limiter_db': 0}},
                      {'configuration': base, 'protection': PROTECTION, 'limiter_enabled': False}):
            self.refused('limiter_required', gt.start_session, self.dir, baseline=state)
        self.to('propose_correction')
        cut = {**base, 'headroom_db': -9}
        self.refused('limiter_required', gt.advance_step, self.dir,
                     {'candidate': {'configuration': cut, 'limiter_enabled': False}})
        self.refused('protection_change_refused', gt.advance_step, self.dir,
                     {'candidate': {'configuration': cut, 'protection': {**PROTECTION, 'limiter_db': -.5}}})

    def test_a_candidate_keeps_routing_and_headroom(self):
        self.to('propose_correction', baseline={**audio_config.DEFAULT, 'headroom_db': -9})
        self.refused('eq_boost_refused', gt.advance_step, self.dir, {'candidate': dict(audio_config.DEFAULT)})
        self.refused('routing_change_refused', gt.advance_step, self.dir,
                     {'candidate': {**audio_config.DEFAULT, 'headroom_db': -9, 'left': 7}})
        self.refused('unsafe_configuration', gt.advance_step, self.dir, {'candidate': {'layout': 'stereo'}})

    def test_tampered_candidate(self):
        def boost(record): record['candidate']['state']['configuration']['correction']['left'][0]['gain'] = 6
        def limiter(record): record['candidate']['state']['limiter_enabled'] = False
        def level(record): record['measurement_level_dbfs'] = 0
        def quiet(record): record['candidate']['state']['configuration']['correction']['left'][0]['gain'] = -1
        for change, code in ((boost, 'eq_boost_refused'), (limiter, 'limiter_required'),
                             (level, 'measurement_level_refused'), (quiet, 'session_tampered')):
            with self.subTest(change.__name__):
                rig = Rig()
                self.to('ab_audition', adapter=rig.adapter)
                gt.set_ab_slot(self.dir, 'candidate', adapter=rig.adapter)
                gt.set_ab_slot(self.dir, 'baseline', adapter=rig.adapter)
                gt.set_ab_slot(self.dir, 'candidate', adapter=rig.adapter)
                applied = len(rig.applied)
                self.edit(change)
                self.refused(code, gt.get_status, self.dir)
                self.refused(code, gt.set_ab_slot, self.dir, 'candidate', adapter=rig.adapter)
                self.refused(code, gt.commit_session, self.dir, adapter=rig.adapter)
                self.assertEqual(len(rig.applied), applied)
                # The way back stays open, and never applies what was changed.
                status = gt.cancel_session(self.dir, adapter=rig.adapter)
                self.assertEqual((status['discarded'], status['candidate']), (code, None))
                self.assertEqual(rig.state['configuration'], rig.original)
                self.assertEqual(gt.get_status(self.dir)['phase'], 'cancelled')

    def test_a_tampered_baseline_is_never_applied(self):
        rig = Rig()
        self.to('ab_audition', adapter=rig.adapter)
        self.edit(lambda record: record['baseline']['state']['configuration'].update(left=9))
        for call in (gt.rollback_session, gt.cancel_session):
            self.refused('session_tampered', call, self.dir, adapter=rig.adapter)
        self.assertEqual(rig.applied, [])


class Transitions(Case):
    def test_without_a_session(self):
        for call in (gt.advance_step, gt.commit_session, gt.rollback_session, gt.cancel_session):
            self.refused('no_session', call, self.dir)
        self.refused('no_session', gt.set_ab_slot, self.dir, 'candidate')
        self.assertFalse(self.dir.exists())

    def test_starting_twice(self):
        first = gt.start_session(self.dir)
        error = self.refused('session_active', gt.start_session, self.dir)
        self.assertEqual(error.details['session_id'], first['session_id'])
        self.assertEqual(gt.get_status(self.dir)['session_id'], first['session_id'])

    def test_too_early_and_too_far(self):
        status = gt.start_session(self.dir)
        while True:
            if status['phase'] == 'ab_audition': break
            self.refused('invalid_transition', gt.set_ab_slot, self.dir, 'candidate')
            self.refused('invalid_transition', gt.commit_session, self.dir)
            if status['phase'] == 'baseline_measure': self.refused('measurement_required', gt.advance_step, self.dir)
            status = gt.advance_step(self.dir, measured() if status['phase'] == 'baseline_measure' else None)
        self.refused('decision_required', gt.advance_step, self.dir)

    def test_bad_arguments(self):
        self.refused('invalid_arguments', gt.start_session, self.dir, {'low_hz': 20})
        for name in ('../escape', 'a.snapshot', '', 'x' * 61, 5):
            self.refused('invalid_arguments', gt.start_session, self.dir, profile_name=name)
        gt.start_session(self.dir)
        self.refused('invalid_arguments', gt.set_ab_slot, self.dir, 'other')
        self.refused('invalid_arguments', gt.advance_step, self.dir, measured())  # belongs to a later step
        gt.advance_step(self.dir)
        points = curve()
        for channels in ({}, {'centre': points}, {'left': points[:2]}, {'left': points[::-1]},
                         {'left': [[20, 0], [30, math.nan], [40, 0]]}, {'left': [[20, 0], 5, [40, 0]]},
                         {'left': {'a': points}, 'right': {'b': points}}):
            self.refused('invalid_arguments', gt.advance_step, self.dir, measured(channels=channels))
        self.refused('channel_not_routed', gt.advance_step, self.dir, measured(channels={'sub': points}))

    def test_a_narrow_measurement_is_reported(self):
        self.to('analyze_room', inputs=measured(channels={'left': curve(high=35)}))
        self.refused('analysis_failed', gt.advance_step, self.dir)

    def test_profile_names_are_not_overwritten(self):
        self.to('ab_audition', profile_name='room')
        gt.commit_session(self.dir)
        self.to('ab_audition', profile_name='room')
        self.refused('profile_exists', gt.commit_session, self.dir)
        self.assertEqual(gt.commit_session(self.dir, 'room-2')['profile_name'], 'room-2')

    def test_an_interrupted_commit_can_be_repeated(self):
        self.to('ab_audition', profile_name='room')
        with mock.patch.object(gt, '_step', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt): gt.commit_session(self.dir)
        self.assertEqual(gt.get_status(self.dir)['phase'], 'ab_audition')
        self.assertEqual(gt.commit_session(self.dir)['phase'], 'committed')


class Cli(Case):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(['tune', *args, '--state-dir', str(self.dir)])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def json(self, expected, *args):
        code, out, _ = self.run_cli(*args, '--json')
        self.assertEqual(code, expected, out)
        return json.loads(out)

    def input(self, value):
        path = self.dir.parent / 'input.json'
        path.write_text(json.dumps(value))
        return str(path)

    def test_every_action_as_json(self):
        self.assertEqual(self.json(0, 'status')['phase'], 'none')
        target = '{"low_hz": 20, "high_hz": 1000, "tilt_db": -2}'
        status = self.json(0, 'start', '--target-curve', target, '--profile-name', 'one', '--measurement-level', '-20')
        self.assertEqual((status['ok'], status['phase'], status['target_curve']['tilt_db']), (True, 'preflight', -2))
        self.assertEqual(self.json(0, 'next')['phase'], 'baseline_measure')
        self.assertEqual(self.json(0, 'next', '--input', self.input(measured()))['phase'], 'analyze_room')
        self.assertEqual(self.json(0, 'next')['phase'], 'propose_correction')
        self.assertEqual(self.json(0, 'next')['phase'], 'ab_audition')
        for slot in ('candidate', 'baseline'):
            self.assertEqual(self.json(0, 'ab', slot)['ab']['active_slot'], slot)
        done = self.json(0, 'commit', '--profile-name', 'two')
        self.assertEqual((done['phase'], done['result']['profile']), ('committed', 'guided-tuning-profiles/two.json'))
        for action, phase in (('rollback', 'rolled_back'), ('cancel', 'cancelled')):
            self.json(0, 'start', '--target-curve', self.input(json.loads(target)))
            self.assertEqual(self.json(0, action)['phase'], phase)

    def test_refusals_exit_1(self):
        for action in (('next',), ('ab', 'candidate'), ('commit',), ('rollback',), ('cancel',)):
            reply = self.json(1, *action)
            self.assertEqual((reply['ok'], reply['error']['code']), (False, 'no_session'))
            self.assertEqual(set(reply['error']), {'code', 'message', 'requirements'})
        self.assertEqual(self.json(1, 'start', '--measurement-level', '-6')['error']['code'], 'measurement_level_refused')
        self.json(0, 'start')
        self.assertEqual(self.json(1, 'start')['error']['code'], 'session_active')
        self.assertEqual(self.json(1, 'commit')['error']['code'], 'invalid_transition')
        self.file.write_text('{')
        self.assertEqual(self.json(1, 'status')['error']['code'], 'session_unreadable')

    def test_usage_errors_exit_2(self):
        for args in (('start', '--target-curve', '{"low_hz": 1}'), ('start', '--target-curve', '{nope'),
                     ('start', '--target-curve', '/nonexistent/target.json'), ('start', '--profile-name', '../x'),
                     ('next', '--input', '/nonexistent/input.json')):
            self.assertEqual(self.json(2, *args)['error']['code'], 'invalid_arguments')
        for args in ((), ('ab',), ('ab', 'other'), ('start', '--measurement-level', 'loud'), ('unknown',)):
            self.assertEqual(self.run_cli(*args)[0], 2)

    def test_text_output(self):
        self.assertIn('No tuning session', self.run_cli('status')[1])
        self.run_cli('start')
        self.assertIn('not your configuration', self.run_cli('status')[1])
        self.run_cli('next')
        code, out, err = self.run_cli('next')
        self.assertEqual((code, out), (1, ''))
        self.assertIn('[measurement_required]', err)
        self.run_cli('next', '--input', self.input(measured()))
        self.assertIn('cut ', self.run_cli('next')[1])

    def test_the_default_directory(self):
        for environment, folder in (({'GARAGE_DASHBOARD_DATA_DIR': str(self.dir)}, self.dir),
                                    ({}, self.dir.parent / 'state')):
            with mock.patch.dict(os.environ, environment), contextlib.chdir(self.dir.parent):
                if not environment: os.environ.pop('GARAGE_DASHBOARD_DATA_DIR', None)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(['tune', 'start']), 0)
                    self.assertTrue((folder / gt.SESSION_FILE).exists())
                    self.assertEqual(cli.main(['tune', 'cancel']), 0)


if __name__ == '__main__':
    unittest.main()
