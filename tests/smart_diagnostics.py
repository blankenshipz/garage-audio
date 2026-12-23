"""Smart diagnostics: every root cause, the safe fixes, and both tools through ControlBridge.call.

Standard library only, on the harness of capability_registry.py: no device, sound or network
beyond a loopback fake of Music Assistant.
Run it with PYTHONPATH=. python3 -B tests/smart_diagnostics.py. Synthetic, not acoustic proof.
"""
import copy
import json
import unittest
from types import SimpleNamespace

import capability_registry as shared  # by module, so that its own tests do not run here again
from garage_audio import control_schema
from garage_audio.capability_registry import BRIDGE, CONTROL, READ, REGISTRY, CapabilityRegistry
from garage_audio.control_bridge import ControlBridge
from garage_audio.smart_diagnostics import REASONS, ROOT_CAUSES, SAFE_FIXES, analyze, run_safe_remediation

EXTENDED = control_schema.extend(REGISTRY)
IDLE = {'state': 'off', 'reason': 'receiver_stopped_or_unknown', 'readiness': 'waiting_for_play',
        'receiver_available': True, 'observer_available': True, 'receiver_volume': 30, 'device_open': False,
        'device_mode': 'hardware', 'guardian_alive': True, 'network_admitted': True, 'standby': False,
        'owned_children': [], 'signal': None}
SIGNAL = {'age_seconds': .1, 'clipped_samples': 0, 'peak_dbfs': [-12.0, -13.0], 'rms_dbfs': [-24.0, -25.0]}
PLAYING = {**IDLE, 'state': 'playing', 'reason': 'fresh_trusted_receiver_delta', 'readiness': 'playing',
           'device_open': True, 'owned_children': [10, 11], 'signal': SIGNAL}
CONFIG = {'revision': 3, 'configuration': {'layout': 'stereo'}, 'previous': {'layout': 'stereo'}, 'trial': None,
          'proposal_id': 'accepted', 'tuning_policy_status': 'absent', 'configuration_required': False}
FORBIDDEN = {'audio_volume_set', 'playback_play', 'dsp_eq_set', 'dsp_filters_apply', 'audio_layout_apply'}


def snapshot(worker=None, player=None, config=None, **more):
    return {'worker': {**IDLE, **(worker or {})},
            'player': {'state': 'idle', 'available': True, 'volume_level': 30, 'volume_muted': False, **(player or {})},
            'config': {**CONFIG, **(config or {})}, 'queue': {'state': 'idle'},
            'alsa': {'cards': [{'index': 0, 'id': 'Interface', 'name': 'x'}]}, 'measurement': {'state': 'idle'},
            'recovery': {'state': 'ready'}, **more}


class Case(unittest.TestCase):
    def cause(self, value, code, severity='blocked'):
        before = copy.deepcopy(value)
        result = analyze(value)
        self.assertEqual(value, before, 'analyze changed its input')
        self.assertEqual((result['root_cause'], result['severity']), (code, severity), result)
        self.assertIs(result['healthy'], severity == 'ok')
        self.assertEqual(result['root_causes'][0]['code'], code)
        self.assertEqual(result['summary'], ROOT_CAUSES[code])
        self.assertTrue(result['evidence'])
        json.dumps(result, allow_nan=False)
        for action in result['recommended_actions']:  # every recommendation is a call the bridge accepts
            self.assertEqual(set(action), {'tool', 'arguments', 'reason', 'auto_safe'})
            EXTENDED.validate(action['tool'], action['arguments'])
            if action['auto_safe']:
                self.assertIn(action['tool'], SAFE_FIXES)
        return result

    def safe(self, result):
        return [a['tool'] for a in result['recommended_actions'] if a['auto_safe']]

    def codes(self, result):
        return [c['code'] for c in result['root_causes']]


class Analysis(Case):
    def test_healthy_states(self):
        self.cause(snapshot(PLAYING, {'state': 'playing'}), 'healthy_playing', 'ok')
        result = self.cause(snapshot(), 'idle_waiting_for_play', 'ok')
        self.assertEqual(result['recommended_actions'], [])
        self.cause(snapshot({'state': 'paused', 'readiness': 'paused'}), 'playback_paused', 'ok')
        self.cause(snapshot({'reason': 'playback_cap_reached'}), 'idle_waiting_for_play', 'ok')

    def test_worker_faults(self):
        for reason, code in REASONS.items():
            with self.subTest(reason=reason):
                self.assertEqual(self.safe(self.cause(snapshot({'reason': reason}), code)),
                                 ['recovery_run'] if code == 'guardian_fault' else [])

    def test_an_old_halt_reason_does_not_count_while_playing(self):
        self.cause(snapshot({**PLAYING, 'reason': 'owned_child_exited'}), 'healthy_playing', 'ok')

    def test_receiver_inactive(self):
        for worker in ({'receiver_available': False}, {'readiness': 'receiver_unavailable'},
                       {'readiness': 'observation_unavailable', 'observer_available': False}):
            self.assertEqual(self.safe(self.cause(snapshot(worker), 'receiver_inactive')), [])

    def test_network_and_guardian(self):
        lost = {'network_admitted': False, 'readiness': 'network_unavailable', 'receiver_available': False}
        result = self.cause(snapshot(lost), 'network_unavailable')
        self.assertEqual(self.codes(result), ['network_unavailable'])  # the receiver loss is only a consequence
        self.assertEqual(self.safe(result), ['recovery_run'])
        for state in ('waiting_for_dhcp', 'backoff', 'starting', 'terminal', 'exhausted', 'stopped', 'unavailable'):
            result = self.cause(snapshot(lost, recovery={'state': state}), 'network_unavailable')
            self.assertEqual(self.safe(result), [], state)
        dead = snapshot({**PLAYING, 'guardian_alive': False})
        self.assertEqual(self.safe(self.cause(dead, 'guardian_fault')), [])  # never interrupts playback

    def test_dac_missing(self):
        self.cause(snapshot(alsa={'cards': []}), 'dac_missing')
        self.cause(snapshot({**PLAYING, 'device_open': False}), 'dac_missing')
        self.cause(snapshot(expected_card='Other'), 'dac_missing')
        self.cause(snapshot(expected_card='Interface'), 'idle_waiting_for_play', 'ok')
        self.cause({'recovery': {'state': 'waiting_for_device'}, 'worker': IDLE}, 'dac_missing')
        for value in (snapshot(alsa={'cards': None}), snapshot({'device_mode': 'file'}, alsa={'cards': []})):
            self.cause(value, 'idle_waiting_for_play', 'ok')  # cards not visible, or no interface needed

    def test_muted_or_zero_volume(self):
        result = self.cause(snapshot(PLAYING, {'volume_muted': True}), 'muted_or_zero_volume')
        self.assertEqual(self.safe(result), ['audio_mute_set'])
        self.assertEqual(result['recommended_actions'][0]['arguments'], {'muted': False})
        for player in ({'volume_level': 0}, {'volume_level': 0, 'volume_muted': True},
                       {'volume_level': None, 'volume_muted': True}, {'volume_level': 101, 'volume_muted': True}):
            self.assertEqual(self.safe(self.cause(snapshot(PLAYING, player), 'muted_or_zero_volume')), [])
        self.assertEqual(self.safe(self.cause(snapshot({'receiver_volume': 0}), 'muted_or_zero_volume')), [])

    def test_measurement(self):
        measuring = {'state': 'measuring', 'readiness': 'measuring', 'receiver_available': False}
        self.assertEqual(self.safe(self.cause(snapshot(measuring, {'state': 'playing'}), 'measurement_preempting')),
                         ['measurement_abort'])
        self.assertEqual(self.safe(self.cause(snapshot(measuring), 'measurement_preempting', 'degraded')), [])

    def test_trial(self):
        def trial(seconds, **worker):
            return snapshot(worker, config={'trial': {'proposal_id': 'p', 'seconds_remaining': seconds}})
        self.assertEqual(self.safe(self.cause(trial(60), 'trial_unconfirmed', 'degraded')), [])
        self.assertEqual(self.safe(self.cause(trial(0), 'trial_unconfirmed', 'degraded')), ['dsp_revert'])
        self.assertEqual(self.safe(self.cause(trial(0, **PLAYING), 'trial_unconfirmed', 'degraded')), [])
        broken = self.cause(trial(60, reason='owned_child_exited'), 'owned_child_exited')
        self.assertEqual((self.codes(broken)[1], self.safe(broken)), ('trial_unconfirmed', ['dsp_revert']))

    def test_policy_and_layout(self):
        for status in ('invalid', 'stale'):
            self.cause(snapshot(config={'tuning_policy_status': status}), 'policy_stale')
        self.cause(snapshot(config={'configuration_required': True}), 'layout_unconfigured')

    def test_signal_stream_and_standby(self):
        quiet = {**SIGNAL, 'peak_dbfs': [-120, -119]}
        self.cause(snapshot({**PLAYING, 'signal': quiet}), 'silent_signal', 'degraded')
        self.cause(snapshot({**PLAYING, 'signal': None}), 'signal_unverified', 'degraded')
        self.cause(snapshot(player={'state': 'playing'}), 'stream_not_reaching_worker')
        self.cause(snapshot({'readiness': 'awaiting_source'}, {'state': 'playing'}), 'idle_waiting_for_play', 'ok')
        self.cause(snapshot({'standby': True, 'readiness': 'standby'}), 'worker_standby')

    def test_music_assistant(self):
        value = {**snapshot(PLAYING), 'player': {'error': {'code': 'ma_unreachable'}}}
        self.cause(value, 'music_assistant_unavailable', 'degraded')
        self.cause(snapshot(player={'available': False}), 'music_assistant_unavailable', 'degraded')
        value['player'] = {'error': {'code': 'ma_not_configured'}}  # optional: not a fault by itself
        self.cause(value, 'healthy_playing', 'ok')

    def test_blocked_comes_before_degraded(self):
        result = self.cause(snapshot({'reason': 'owned_child_exited'}, {'volume_muted': True},
                                     {'trial': {'seconds_remaining': 5}}), 'owned_child_exited')
        self.assertEqual(self.codes(result), ['owned_child_exited', 'muted_or_zero_volume', 'trial_unconfirmed'])

    def test_missing_and_malformed_readings(self):
        for value in ({}, None, {'worker': None}, {'worker': {'error': {'code': 'audio_unavailable'}}}):
            self.cause(value, 'worker_unreachable')
        self.cause({'worker': IDLE}, 'idle_waiting_for_play', 'ok')
        self.cause({'worker': PLAYING}, 'healthy_playing', 'ok')
        for junk in ([], 'x', 7, {'state': ['x'], 'reason': {}, 'trial': 4, 'signal': 'x', 'cards': [1]}):
            for key in snapshot():
                analyze({**snapshot(), key: junk, 'logs': junk})

    def test_logs_corroborate_and_are_never_quoted(self):
        lines = ['x owned_child_exited secret-text', 'my_guardian_fault_x', 5]
        result = self.cause(snapshot({'reason': 'owned_child_exited'}, logs=lines), 'owned_child_exited')
        self.assertIn('Recent logs mention owned_child_exited, which agrees with the readings.', result['evidence'])
        self.assertNotIn('secret-text', json.dumps(result))
        self.assertNotIn('guardian_fault', json.dumps(result))
        self.cause(snapshot(logs=lines), 'idle_waiting_for_play', 'ok')  # an old line alone is no fault


class Remediation(Case):
    def setUp(self):
        self.calls = []

    def execute(self, tool, arguments):
        self.calls.append((tool, arguments))
        return {'ok': True, 'result': {}, 'error': None}

    def test_runs_the_fix_once(self):
        diagnosis = analyze(snapshot(PLAYING, {'volume_muted': True}))
        diagnosis['recommended_actions'] *= 2
        result = run_safe_remediation(diagnosis, self.execute)
        self.assertEqual(self.calls, [('audio_mute_set', {'muted': False})])
        self.assertIs(result['actions_taken'][0]['ok'], True)
        self.assertEqual(result['actions_skipped'][-1]['skipped'], 'already_attempted')

    def test_dry_run(self):
        result = run_safe_remediation(analyze(snapshot(PLAYING, {'volume_muted': True})), self.execute, dry_run=True)
        self.assertEqual((self.calls, result['actions_taken']), ([], []))
        self.assertEqual(result['actions_skipped'][0]['skipped'], 'dry_run')

    def test_a_forged_diagnosis_gets_nothing_unsafe(self):
        diagnosis = analyze(snapshot(PLAYING, {'volume_muted': True}))
        forged = [(tool, {}) for tool in sorted(FORBIDDEN)] + [
            ('audio_volume_set', {'level': 100}), ('audio_mute_set', {'muted': True}), ('audio_mute_set', {'muted': 0}),
            ('audio_mute_set', {'muted': False, 'level': 9}), ('recovery_run', {'action': 'auto', 'force': True}),
            ('recovery_run', {'action': 'auto', 'force': False}), ('dsp_revert', {}), ('measurement_abort', {}),
            ('no_such_tool', {}), (['x'], {}), (None, None)]
        diagnosis['recommended_actions'] = [
            {'tool': t, 'arguments': a, 'reason': '', 'auto_safe': True} for t, a in forged] + [None, 'x']
        result = run_safe_remediation(diagnosis, self.execute)
        self.assertEqual(self.calls, [])
        self.assertEqual(len(result['actions_skipped']), len(forged) + 2)
        for junk in (None, {}, {'recommended_actions': 'x', 'root_causes': 4}):
            self.assertEqual(run_safe_remediation(junk, self.execute)['actions_taken'], [])

    def test_failures_are_reported(self):
        diagnosis = analyze(snapshot(PLAYING, {'volume_muted': True}))
        def broken(tool, arguments): raise RuntimeError('secret-text')
        for execute in (broken, lambda t, a: None, lambda t, a: {'ok': False, 'error': {'code': 'x'}}):
            result = run_safe_remediation(diagnosis, execute)
            self.assertIs(result['actions_taken'][0]['ok'], False)
            self.assertNotIn('secret-text', json.dumps(result))


class Schema(unittest.TestCase):
    def test_extend_copies(self):
        before, names = REGISTRY.fingerprint(), [t.name for t in (
            *control_schema.DIAGNOSTIC_TOOLS, *control_schema.SCENE_TOOLS, *control_schema.SCHEDULE_TOOLS)]
        self.assertEqual(EXTENDED.names(), [n for n in REGISTRY.names() if n not in names] + names)
        self.assertEqual(REGISTRY.fingerprint(), before)
        self.assertEqual(control_schema.extend(EXTENDED).names(), EXTENDED.names())
        self.assertEqual(EXTENDED.get('ma_search').name, 'playback_search')  # aliases are kept
        self.assertEqual([EXTENDED.get(n).access_level for n in names[:2]], [READ, CONTROL])
        for name in names:
            self.assertIs(EXTENDED.get(name).input_schema['additionalProperties'], False)

    def test_every_handler_has_a_tool(self):
        handlers = {BRIDGE + n[3:] for n in dir(ControlBridge) if n.startswith('do_')}
        self.assertEqual(handlers - {s.handler_key for s in EXTENDED}, set())


class Bridge(shared.MusicAssistant):
    """Both tools through ControlBridge.call, with a scripted worker and a loopback Music Assistant."""

    def setUp(self):
        super().setUp()
        self.worker, self.config = dict(PLAYING), copy.deepcopy(CONFIG)
        self.dashboard.results.update({
            'audio.status': lambda _: dict(self.worker), 'audio.config.get': lambda _: copy.deepcopy(self.config),
            'audio.measure.status': {'state': 'idle'}, 'audio.measure.abort': self.abort,
            'audio.config.revert': self.revert})
        self.server.player['state'] = 'playing'
        self.live.sound_cards = self.root / 'cards'
        self.live.sound_cards.write_text(' 0 [Interface      ]: USB-Audio - Interface\n')

    def abort(self, _):
        self.worker = dict(PLAYING)
        return {'state': 'aborted'}

    def revert(self, _):
        self.config.update(trial=None, previous=None, revision=4)
        self.worker = dict(IDLE)
        return self.config

    def operations(self):
        return [name for name, _ in self.dashboard.calls]

    def commands(self):
        return [name for name, _ in self.server.calls if name.startswith('players/cmd/')]

    def test_analyze_only_reads(self):
        self.server.player['volume_muted'] = True
        result = self.ok(self.live, 'diagnostics_analyze')
        self.assertEqual((result['root_cause'], result['unavailable_readings']), ('muted_or_zero_volume', {}))
        self.assertEqual(self.commands(), [])
        self.assertLessEqual(set(self.operations()), {'audio.status', 'audio.config.get', 'audio.measure.status'})
        self.assertFalse((self.root / 'audit.jsonl').exists())
        self.refused(self.live, 'diagnostics_analyze', 'invalid_arguments', extra=1)
        self.refused(self.live, 'diagnostics_remediate', 'invalid_arguments', dry_run='yes')

    def test_analyze_survives_every_failure(self):
        for operation in ('audio.status', 'audio.config.get', 'audio.measure.status'):
            self.dashboard.failing[operation] = {'code': 'audio_unavailable'}
        self.server.failing.add('players/all')
        result = self.ok(self.live, 'diagnostics_analyze')
        self.assertEqual(result['root_cause'], 'worker_unreachable')
        self.assertLessEqual({'worker', 'config', 'player', 'measurement'}, set(result['unavailable_readings']))
        self.assertEqual(self.ok(self.live, 'diagnostics_remediate')['actions_taken'], [])
        self.assertEqual(self.ok(self.bridge(), 'diagnostics_analyze')['root_cause'], 'worker_unreachable')

    def test_logs_need_the_host_and_can_be_left_out(self):
        reads = []
        self.live.host = SimpleNamespace()
        self.live.do_recovery_status = lambda: {'state': 'ready'}
        self.live.do_logs_read = lambda **a: reads.append(a) or {'lines': ['owned_child_exited']}
        self.assertIn('logs mention', ' '.join(self.ok(self.live, 'diagnostics_analyze')['evidence']))
        self.ok(self.live, 'diagnostics_analyze', include_logs=False)
        self.assertEqual(reads, [{'lines': 100, 'errors_only': True}])

    def test_remediate_unmutes_and_keeps_the_volume(self):
        self.server.player['volume_muted'] = True
        dry = self.ok(self.live, 'diagnostics_remediate', dry_run=True)
        self.assertEqual((dry['actions_taken'], self.commands(), dry['resolved']), ([], [], False))
        result = self.ok(self.live, 'diagnostics_remediate')
        self.assertEqual(self.commands(), ['players/cmd/volume_mute'])
        self.assertEqual(self.server.player['volume_level'], 20)
        self.assertEqual((result['before']['root_cause'], result['after']['root_cause'], result['resolved']),
                         ('muted_or_zero_volume', 'healthy_playing', True))
        audit = [json.loads(x)['tool'] for x in (self.root / 'audit.jsonl').read_text().splitlines()]
        self.assertEqual(audit, ['diagnostics_remediate', 'audio_mute_set', 'diagnostics_remediate'])

    def test_remediate_never_raises_a_zero_volume_or_presses_play(self):
        self.server.player.update(volume_level=0, volume_muted=True)
        self.assertEqual(self.ok(self.live, 'diagnostics_remediate')['actions_taken'], [])
        self.server.player.update(volume_level=20, volume_muted=False)
        self.worker = {**IDLE, 'reason': 'owned_child_exited'}
        result = self.ok(self.live, 'diagnostics_remediate')
        self.assertEqual((result['actions_taken'], result['resolved']), ([], False))
        self.assertIn('playback_play', [a['tool'] for a in result['remaining_actions']])
        self.assertEqual((self.commands(), self.server.player['volume_level']), ([], 20))

    def test_remediate_aborts_a_blocking_measurement(self):
        self.worker = {**IDLE, 'state': 'measuring', 'readiness': 'measuring'}
        result = self.ok(self.live, 'diagnostics_remediate')
        self.assertEqual([a['tool'] for a in result['actions_taken']], ['measurement_abort'])
        self.assertIs(result['resolved'], True)

    def test_remediate_reverts_only_a_broken_trial(self):
        self.config['trial'] = {'proposal_id': 'trial', 'seconds_remaining': 60}
        self.assertEqual(self.ok(self.live, 'diagnostics_remediate')['actions_taken'], [])
        self.worker = {**IDLE, 'reason': 'owned_child_exited'}
        result = self.ok(self.live, 'diagnostics_remediate')
        self.assertEqual([(a['tool'], a['ok']) for a in result['actions_taken']], [('dsp_revert', True)])
        self.assertIn(('audio.config.revert', {'proposal_id': 'trial'}), self.dashboard.calls)

    def test_a_trial_that_was_just_confirmed_is_not_reverted(self):
        trial = {'proposal_id': 'accepted', 'seconds_remaining': 60}
        self.worker, reads = {**IDLE, 'reason': 'owned_child_exited'}, []
        def config(_):
            reads.append(1)
            return {**self.config, 'trial': trial if len(reads) == 1 else None}
        self.dashboard.results['audio.config.get'] = config
        action = self.ok(self.live, 'diagnostics_remediate')['actions_taken'][0]
        self.assertEqual((action['ok'], action['error']['code']), (False, 'no_trial_pending'))
        self.assertNotIn('audio.config.revert', self.operations())

    def test_recovery_goes_through_the_guarded_tool_without_force(self):
        self.worker = {**IDLE, 'network_admitted': False, 'readiness': 'network_unavailable'}
        self.live.do_recovery_status = lambda: {'state': 'ready', 'waiting_for_dhcp': False}
        asked = []
        self.live.do_recovery_run = lambda **a: asked.append(a) or {'ok': True}
        self.ok(self.live, 'diagnostics_remediate')
        self.assertEqual(asked, [{'action': 'auto', 'force': False}])
        del self.live.do_recovery_run  # without the host service the real tool refuses, and that is reported
        action = self.ok(self.live, 'diagnostics_remediate')['actions_taken'][0]
        self.assertEqual((action['ok'], action['error']['code']), (False, 'host_service_required'))

    def test_existing_tools_are_listed_and_work(self):
        names = [t['name'] for t in self.ok(self.live, 'system_capabilities')['tools']]
        self.assertEqual(names, EXTENDED.names())
        self.assertEqual(self.ok(self.live, 'audio_volume_get')['level'], 20)
        custom = self.bridge(registry=CapabilityRegistry([REGISTRY.get('audio_volume_get')]))
        self.assertEqual(len(custom.registry), 3 + len(control_schema.SCENE_TOOLS) + len(control_schema.SCHEDULE_TOOLS))
        self.assertEqual(self.bridge(registry=EXTENDED).registry.names(), EXTENDED.names())


# Only the harness of MusicAssistant is wanted here, not its own tests.
for _name in [n for n in dir(shared.MusicAssistant) if n.startswith('test_')]:
    setattr(Bridge, _name, None)


if __name__ == '__main__':
    unittest.main()
