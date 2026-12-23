"""Ops MCP listening scenes and guided room tuning, through ``tools.call``.

Synthetic only: the fakes of tests/fixtures/ops_mcp/fakes.py stand in for CamillaDSP, Music Assistant and the
dashboard. Nothing here opens a sound device or a network socket.
Run it with PYTHONPATH=. python3 -B tests/ops_mcp_scenes_tuning.py.
"""
import copy
import importlib.util
import json
import math
import stat
import unittest
from pathlib import Path

from garage_audio import control_schema, guided_tuning as engine, listening_scenes
from garage_audio.agent_runtime import LABELS
from garage_audio.capability_registry import PLAY_CAP_SECONDS, REGISTRY
from garage_audio.ops_mcp import discovery, scenes, tools
from garage_audio.ops_mcp.errors import OpsError, SafetyError

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

SCENES = {'scene_list': 'read', 'scene_preview': 'read', 'scene_save': 'write', 'scene_delete': 'write',
          'scene_apply': 'write', 'scene_revert': 'write'}
TUNING = {'guided_tuning_start': 'write', 'guided_tuning_status': 'read', 'guided_tuning_next': 'write',
          'guided_tuning_ab': 'write', 'guided_tuning_commit': 'write', 'guided_tuning_rollback': 'write',
          'guided_tuning_cancel': 'write'}
MOVIE = {'id': 'movie', 'name': 'Movie', 'description': 'For films', 'sub_trim_db': -3, 'max_volume_pct': 60,
         'duration_minutes': 240, 'filters': {'mains': [{'freq': 60, 'q': 4, 'gain': -4}], 'sub': []}}
ARGS = {'scene_preview': {'id': 'late_night'}, 'scene_save': MOVIE, 'scene_delete': {'id': 'movie'},
        'scene_apply': {'id': 'late_night'}, 'guided_tuning_ab': {'slot': 'candidate'}}


def curve(height):
    """Points at 1/24 octave from 20 to 1000 Hz with one resonance at 60 Hz."""
    return [[hz, height * math.exp(-(math.log2(hz / 60) / .15) ** 2)]
            for hz in (20 * 2 ** (index / 24) for index in range(136))]


def measured(**changes):
    return {'measurement': {'source': 'synthetic', 'level_dbfs': -30,
                            'channels': {'left': curve(9), 'right': curve(8)}, **changes}}


class Replies(fakes.FakeWorker):
    """A dashboard that gives one prepared reply."""

    def __init__(self, reply):
        super().__init__()
        self.reply, self.envelopes = reply, []

    def envelope(self, operation, args=None, timeout=None):
        self.envelopes.append((operation, args))
        assert timeout >= 60, timeout
        if isinstance(self.reply, Exception):
            raise self.reply
        return copy.deepcopy(self.reply)


class Case(unittest.TestCase):
    def call(self, h, tool, **args):
        result = tools.call(h.ctx, tool, args)
        json.dumps(result, allow_nan=False)
        return result

    def refused(self, h, tool, code, **args):
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, tool, args)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        json.dumps(caught.exception.payload(), allow_nan=False)
        return caught.exception

    def files(self, h):
        """Every file of the state directory with its content."""
        return {str(p.relative_to(h.state_dir)): p.read_bytes() for p in h.state_dir.rglob('*') if p.is_file()}

    def silent(self, h):
        """Nothing outside the state directory was touched."""
        self.assertEqual((h.camilla.events, h.ma.calls, h.system.actions), ([], [], []))


class Registration(Case):
    def test_registry_has_the_control_schema_specs(self):
        self.assertEqual({s.name for s in control_schema.SCENE_TOOLS}, set(SCENES))
        for spec in control_schema.SCENE_TOOLS:
            self.assertEqual(REGISTRY.get(spec.name), spec)  # every field, so the two copies cannot drift
        self.assertEqual(control_schema.extend(REGISTRY).names(), REGISTRY.names())  # no second copy, same order

    def test_ops_tools(self):
        listed = {item['name']: item for item in tools.registry()}
        self.assertEqual({n: listed[n]['access'] for n in (*SCENES, *TUNING)}, {**SCENES, **TUNING})
        for name in SCENES:
            self.assertEqual(tools.BY_NAME[name].schema, REGISTRY.get(name).input_schema)
            self.assertEqual(listed[name]['canonical'], name)
        for name in TUNING:  # no handler in the control bridge, so the canonical server and the agent lack them
            self.assertIsNone(listed[name]['canonical'])
            self.assertNotIn(name, REGISTRY.names())
        self.assertLessEqual({n for n, access in SCENES.items() if access == 'write'}, set(LABELS))

    def test_domains_and_availability(self):
        for worker in (None, fakes.FakeWorker()):
            result = self.call(fakes.Harness(self, worker=worker), 'system_capabilities')
            for domain, names in (('snapshots_presets', SCENES), ('calibration', TUNING)):
                listed = {t['name']: t for t in result['domains'][domain]['tools']}
                self.assertLessEqual(set(names), set(listed))
                for name in names:
                    self.assertEqual(sum(name in group for _, group in discovery.DOMAINS.values()), 1)
                    self.assertEqual(listed[name]['available_in_current_mode'],
                                     worker is not None or name not in scenes.WORKER_ONLY)

    def test_gates(self):
        for worker in (None, fakes.FakeWorker()):
            h = fakes.Harness(self, fakes.READ_ONLY, worker=worker)
            for name, access in {**SCENES, **TUNING}.items():
                if access == 'write':
                    self.refused(h, name, 'write_disabled', **ARGS.get(name, {}))
            self.assertEqual(self.call(h, 'guided_tuning_status')['phase'], 'none')
            self.assertFalse(h.state_dir.exists())
            self.silent(h)
        self.assertEqual(len(self.call(fakes.Harness(self, fakes.READ_ONLY), 'scene_list')['scenes']), 5)


class LocalScenes(Case):
    def test_reading_creates_nothing(self):
        h = fakes.Harness(self)
        result = self.call(h, 'scene_list')
        self.assertEqual([s['id'] for s in result['scenes']], [s['id'] for s in listening_scenes.BUILTINS])
        self.assertEqual((result['active'], result['revert_available'], result['mode']), (None, False, 'local'))
        self.refused(h, 'scene_delete', 'scene_not_found', id='movie')
        self.refused(h, 'scene_delete', 'scene_builtin', id='late_night')
        self.refused(h, 'scene_save', 'scene_builtin', id='late_night', name='x')
        self.assertFalse(h.state_dir.exists())
        self.silent(h)

    def test_save_list_replace_delete(self):
        h = fakes.Harness(self)
        self.assertIs(self.call(h, 'scene_save', **MOVIE)['created'], True)
        path = h.state_dir / scenes.SCENES_FILE
        self.assertEqual([stat.S_IMODE(p.stat().st_mode) for p in (h.state_dir, path)], [0o700, 0o600])
        self.assertEqual(self.call(h, 'scene_list')['scenes'][-1], {**MOVIE, 'kind': 'custom'})
        self.assertIs(self.call(h, 'scene_save', id='movie', name='Films')['created'], False)
        self.assertEqual(self.call(h, 'scene_list')['scenes'][-1]['name'], 'Films')
        self.assertEqual(self.call(h, 'scene_delete', id='movie')['scene']['id'], 'movie')
        self.assertEqual(len(self.call(h, 'scene_list')['scenes']), 5)
        self.silent(h)

    def test_damaged_store_is_reported_and_left_alone(self):
        h = fakes.Harness(self)
        self.call(h, 'scene_save', **MOVIE)
        (h.state_dir / scenes.SCENES_FILE).write_text('{')
        before = self.files(h)
        listed = self.call(h, 'scene_list')
        self.assertEqual((len(listed['scenes']), listed['custom_scenes_error']['code']), (5, 'scenes_unreadable'))
        error = self.refused(h, 'scene_save', 'scenes_unreadable', **MOVIE)
        self.assertNotIn('dashboard', json.dumps(error.payload()))
        self.refused(h, 'scene_delete', 'scenes_unreadable', id='movie')
        self.assertEqual(self.files(h), before)

    def test_unsafe_scenes_are_refused(self):
        h = fakes.Harness(self)
        for change in ({'filters': {'mains': [{'freq': 60, 'q': 4, 'gain': 0.5}]}},
                       {'filters': {'sub': [{'freq': 60, 'q': 4, 'gain': 3}]}}, {'sub_trim_db': 1},
                       {'max_volume_pct': 101}, {'duration_minutes': PLAY_CAP_SECONDS // 60 + 1}):
            with self.subTest(change=change):
                self.refused(h, 'scene_save', 'invalid_argument', **{**MOVIE, **change})
        # Inside the schema, outside the limit of this filter type: refused by the scene rules themselves.
        self.assertIsInstance(self.refused(h, 'scene_save', 'safety_limit', **{
            **MOVIE, 'filters': {'sub': [{'freq': 900, 'q': 4, 'gain': -3}]}}), SafetyError)
        self.assertFalse(h.state_dir.exists())

    def test_changes_of_the_sound_need_worker_mode(self):
        h = fakes.Harness(self)
        for name in sorted(scenes.WORKER_ONLY):
            self.assertIn('worker mode', self.refused(h, name, 'worker_not_configured', **ARGS.get(name, {})).message)
        self.assertFalse(h.state_dir.exists())
        self.silent(h)


class WorkerScenes(Case):
    def dashboard(self, **kw):
        h = fakes.Harness(self, worker=fakes.FakeWorker(), **kw)
        h.worker.use_dashboard(h.root)
        return h

    def test_every_tool_is_forwarded(self):
        h = fakes.Harness(self, worker=Replies({'ok': True, 'result': {'changed': False}, 'error': None}))
        for name in SCENES:
            self.assertEqual(self.call(h, name, **ARGS.get(name, {}))['mode'], 'worker')
            self.assertEqual(h.worker.envelopes[-1], (name, ARGS.get(name, {})))
        self.assertFalse((h.state_dir / scenes.SCENES_FILE).exists())
        self.silent(h)

    def test_the_real_bridge_applies_and_reverts(self):
        h = self.dashboard()
        before = copy.deepcopy(h.worker.configuration)
        self.assertTrue(self.call(h, 'scene_save', **MOVIE)['created'])
        preview = self.call(h, 'scene_preview', id='movie')
        self.assertTrue(preview['can_apply'] and preview['would_change'])
        self.assertEqual(h.worker.configuration, before)
        applied = self.call(h, 'scene_apply', id='movie')
        self.assertEqual((applied['changed'], applied['playback_started'], applied['undo']),
                         (True, False, 'scene_revert'))
        self.assertEqual(applied['worker_proposal_id'], h.worker.proposal_id)
        gains = [f['gain'] for items in h.worker.configuration['correction'].values() for f in items]
        self.assertTrue(gains and all(gain <= 0 for gain in gains))
        self.assertEqual(self.call(h, 'scene_list')['active']['id'], 'movie')
        reverted = self.call(h, 'scene_revert')
        self.assertEqual((reverted['reverted'], reverted['undo']), (True, 'room_revert_correction'))
        self.assertFalse(any((h.worker.configuration.get('correction') or {}).values()))
        self.call(h, 'room_revert_correction', proposal_id=reverted['worker_proposal_id'])  # the advice works
        self.assertTrue(any(h.worker.configuration['correction'].values()))
        self.assertEqual(self.call(h, 'scene_delete', id='movie')['scene']['id'], 'movie')
        self.refused(h, 'scene_apply', 'scene_not_found', id='movie')
        self.assertEqual((h.worker.runs, h.worker.identified), (0, []))
        self.silent(h)

    def test_lost_replies(self):
        for failure in (OpsError('worker_unavailable', 'no answer', cause='no_reply'),
                        {'ok': True, 'result': 'secret-text'}):
            h = fakes.Harness(self, worker=Replies(failure))
            for name, access in SCENES.items():
                error = self.refused(h, name, 'worker_unavailable', **ARGS.get(name, {}))
                self.assertEqual(error.details.get('outcome'), 'unknown' if access == 'write' else None, name)
                self.assertNotIn('secret-text', json.dumps(error.payload()))
            self.assertEqual(len(h.worker.envelopes), len(SCENES))  # nothing is tried twice

    def test_refusals_are_translated(self):
        def reply(code, **error):
            return {'ok': False, 'result': None, 'error': {'code': code, 'message': 'x', **error}}
        h = fakes.Harness(self, worker=Replies(reply('outside_safe_limits')))
        self.assertIsInstance(self.refused(h, 'scene_apply', 'safety_limit', id='movie'), SafetyError)
        h.worker.reply = reply('no_scene_snapshot', requirements=['dsp_revert undoes the last DSP change'])
        error = self.refused(h, 'scene_revert', 'no_scene_snapshot')
        self.assertEqual(error.details['requirements'], ['room_revert_correction undoes the last DSP change'])
        h.worker.reply = reply('service_unavailable')
        self.refused(h, 'scene_list', 'worker_unavailable')

    def test_boost_never_reaches_the_dashboard(self):
        h = fakes.Harness(self, worker=Replies(None))
        self.refused(h, 'scene_save', 'invalid_argument',
                     **{**MOVIE, 'filters': {'mains': [{'freq': 60, 'q': 4, 'gain': 1}]}})
        self.assertEqual(h.worker.envelopes, [])

    def test_require_approval_is_not_bypassed(self):
        h = self.dashboard(approvals=())
        before = copy.deepcopy(h.worker.configuration)
        for name in ('scene_apply', 'scene_revert'):
            self.refused(h, name, 'not_available_with_approval', **ARGS.get(name, {}))
        self.assertEqual(h.worker.configuration, before)
        self.assertTrue(self.call(h, 'scene_save', **MOVIE)['saved'])  # changes no sound


class GuidedTuning(Case):
    def to_audition(self, h, **start):
        self.assertEqual(self.call(h, 'guided_tuning_start', **start)['phase'], 'preflight')
        for phase, given in (('baseline_measure', {}), ('analyze_room', {'input': measured()}),
                             ('propose_correction', {}), ('ab_audition', {})):
            status = self.call(h, 'guided_tuning_next', **given)
            self.assertEqual(status['phase'], phase)
        return status

    def test_start_to_commit_in_both_modes(self):
        for worker in (None, fakes.FakeWorker()):
            with self.subTest(worker=worker is not None):
                h = fakes.Harness(self, worker=worker)
                self.assertEqual(self.call(h, 'guided_tuning_status')['next_action']['tool'], 'guided_tuning_start')
                self.assertFalse(h.state_dir.exists())
                status = self.to_audition(h, profile_name='evening', measurement_level_dbfs=-12,
                                          identify_level_dbfs=-20,
                                          target_curve={'low_hz': 20, 'high_hz': 1000, 'tilt_db': 0})
                self.assertEqual(status['next_action']['tool'], 'guided_tuning_ab')
                self.assertEqual((status['ab']['active_slot'], status['guardrails']['baseline_captured']),
                                 ('baseline', True))
                gains = [f['gain'] for c in status['candidate']['configuration']['correction'].values() for f in c]
                self.assertTrue(gains and all(-12 <= gain <= 0 for gain in gains))
                for slot in ('candidate', 'baseline'):
                    self.assertEqual(self.call(h, 'guided_tuning_ab', slot=slot)['ab']['active_slot'], slot)
                before = self.files(h)
                self.assertEqual(self.call(h, 'guided_tuning_status')['phase'], 'ab_audition')
                self.assertEqual(self.files(h), before)
                done = self.call(h, 'guided_tuning_commit')
                self.assertEqual((done['phase'], done['result']['profile_name']), ('committed', 'evening'))
                self.assertEqual((done['live_sound_changed'], done['acoustic_improvement_verified']), (False, False))
                self.assertEqual({name.split('/')[0] for name in self.files(h)}, {'guided-tuning'})
                self.assertEqual(stat.S_IMODE((h.state_dir / 'guided-tuning').stat().st_mode), 0o700)
                self.silent(h)
                self.assertEqual(getattr(worker, 'calls', []), [])

    def test_rollback_and_cancel(self):
        for tool, phase in (('guided_tuning_rollback', 'rolled_back'), ('guided_tuning_cancel', 'cancelled')):
            h = fakes.Harness(self)
            self.to_audition(h)
            self.call(h, 'guided_tuning_ab', slot='candidate')
            ended = self.call(h, tool)
            self.assertEqual((ended['phase'], ended['ab']['active_slot']), (phase, 'baseline'))
            self.assertFalse((h.state_dir / 'guided-tuning' / engine.PROFILE_DIRECTORY).exists())
            self.refused(h, 'guided_tuning_next', 'session_finished')
            self.assertEqual(self.call(h, 'guided_tuning_start')['phase'], 'preflight')

    def test_refusals_keep_code_message_and_requirements(self):
        h = fakes.Harness(self)
        for name in ('next', 'commit', 'rollback', 'cancel'):
            self.refused(h, 'guided_tuning_' + name, 'no_session')
        self.assertFalse(h.state_dir.exists())
        self.call(h, 'guided_tuning_start')
        self.refused(h, 'guided_tuning_start', 'session_active')
        self.refused(h, 'guided_tuning_ab', 'invalid_transition', slot='candidate')
        self.call(h, 'guided_tuning_next')
        error = self.refused(h, 'guided_tuning_next', 'measurement_required')
        with self.assertRaises(engine.GuidedTuningError) as caught:
            engine.advance_step(h.state_dir / 'guided-tuning')
        self.assertEqual((error.message, error.details['requirements']),
                         (caught.exception.message, caught.exception.requirements))

    def test_levels_above_the_ceilings_are_safety_errors(self):
        h = fakes.Harness(self)
        for args, code, cap in (({'measurement_level_dbfs': -11.9}, 'measurement_level_refused', -12),
                                ({'identify_level_dbfs': -19.9}, 'identify_level_refused', -20)):
            error = self.refused(h, 'guided_tuning_start', code, **args)
            self.assertIsInstance(error, SafetyError)
            self.assertEqual((error.details['maximum_dbfs'], error.details['safety_limit']), (cap, True))
        self.assertFalse(h.state_dir.exists())
        self.call(h, 'guided_tuning_start')
        self.call(h, 'guided_tuning_next')
        self.refused(h, 'guided_tuning_next', 'measurement_level_refused', input=measured(level_dbfs=-6))
        self.assertEqual(self.call(h, 'guided_tuning_status')['phase'], 'baseline_measure')

    def test_unsafe_corrections_are_safety_errors(self):
        h = fakes.Harness(self)
        base = self.call(h, 'guided_tuning_start')
        self.call(h, 'guided_tuning_next')
        self.call(h, 'guided_tuning_next', input=measured())
        boost = {'left': [{'freq': 60, 'q': 4, 'gain': 2}]}
        self.assertIsInstance(self.refused(h, 'guided_tuning_next', 'eq_boost_refused',
                                           input={'analysis': {'filters': boost}}), SafetyError)
        self.call(h, 'guided_tuning_next')
        record = json.loads((h.state_dir / 'guided-tuning' / engine.SESSION_FILE).read_text())
        state = record['baseline']['state']
        for candidate, code in (({**state['configuration'], 'correction': boost}, 'eq_boost_refused'),
                                ({**state, 'limiter_enabled': False}, 'limiter_required')):
            self.assertIsInstance(self.refused(h, 'guided_tuning_next', code, input={'candidate': candidate}),
                                  SafetyError)
        self.assertEqual(self.call(h, 'guided_tuning_status')['session_id'], base['session_id'])
        biamp = {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6, 'crossover': {'tweeter_highpass_hz': 300},
                 'outputs': {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}}
        self.assertIsInstance(self.refused(fakes.Harness(self), 'guided_tuning_start', 'tweeter_highpass_refused',
                                           baseline=biamp), SafetyError)

    def test_arguments_are_closed(self):
        h = fakes.Harness(self)
        for name, args in (('start', {'adapter': 'live'}), ('start', {'profile_name': '../x'}),
                           ('next', {'input': {'path': '/x'}}), ('ab', {'slot': 'other'}), ('ab', {}),
                           ('commit', {'profile_name': 'a/b'}), ('status', {'x': 1})):
            with self.subTest(name=name, args=args):
                self.refused(h, 'guided_tuning_' + name, 'invalid_argument', **args)
        self.assertFalse(h.state_dir.exists())

    def test_a_state_directory_others_can_read_is_refused(self):
        h = fakes.Harness(self)
        h.state_dir.mkdir()
        h.state_dir.chmod(0o755)
        self.refused(h, 'guided_tuning_start', 'state_dir_unsafe')
        self.assertEqual(self.files(h), {})


if __name__ == '__main__':
    unittest.main()
