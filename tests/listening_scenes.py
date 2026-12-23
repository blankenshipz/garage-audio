"""Listening scenes: the engine, its private store, and the six tools through ControlBridge.call.

The tools run against the real worker configuration store; the volume ceiling runs against a loopback
fake of Music Assistant. Standard library only, on the harness of capability_registry.py: no device,
sound or network. Run it with PYTHONPATH=. python3 -B tests/listening_scenes.py. Synthetic, not
acoustic proof.
"""
import copy
import json
import os
import stat
import unittest
from unittest.mock import patch

import capability_registry as shared  # by module, so that its own tests do not run here again
from capability_registry import CUT, SUB, WorkerCase
from garage_audio import control_schema, listening_presets, listening_scenes as scenes, private_records
from garage_audio.audio_config import DEFAULT, routed_outputs, validate_spec
from garage_audio.capability_registry import CONTROL, READ, REGISTRY, TUNE, CapabilityError
from garage_audio.control_bridge import ControlBridge
from garage_audio.ops_mcp.schema import check_schema, validate

BUILTINS = ['reference', 'late_night', 'speech_podcast', 'garage_party', 'background_ambient']
TOOLS = {'scene_list': READ, 'scene_preview': READ, 'scene_save': CONTROL, 'scene_delete': CONTROL,
         'scene_apply': TUNE, 'scene_revert': TUNE}
BOOST = {'freq': 80, 'q': 2, 'gain': 3}
MOVIE = {'id': 'movie', 'name': 'Movie', 'description': 'For films', 'sub_trim_db': -3, 'max_volume_pct': 60,
         'duration_minutes': 240, 'filters': {'mains': [CUT], 'sub': [dict(CUT, freq=40)]}}


class Engine(unittest.TestCase):
    def refused(self, code, function, *args, **kwargs):
        with self.assertRaises(CapabilityError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_builtins_are_valid_and_only_cut(self):
        self.assertEqual([s['id'] for s in scenes.BUILTINS], BUILTINS)
        for scene in scenes.BUILTINS:
            self.assertEqual(scenes.problems(scene), [])
            self.assertTrue(all(f['gain'] <= 0 for group in scene['filters'].values() for f in group))
            for base in listening_presets.CHECK_SPECS:
                before = copy.deepcopy(base)
                planned, _, _ = scenes.plan(scene, base)
                self.assertEqual(base, before)
                same = lambda s: {k: v for k, v in s.items() if k not in ('correction', 'alignment', 'sub_alignment')}
                self.assertEqual(same(planned), same(validate_spec(base, 32)))

    def test_create_refuses_everything_unsafe(self):
        self.assertEqual(scenes.problems(scenes.create(**MOVIE)), [])
        self.assertEqual(scenes.create('a', 'A')['filters'], {'mains': [], 'sub': []})
        shelf = {'type': 'Highshelf', 'freq': 4000, 'q': .7, 'gain': -3}
        for change in ({'filters': {'mains': [BOOST]}}, {'filters': {'sub': [BOOST]}}, {'filters': {'sub': [shelf]}},
                       {'filters': {'mains': [dict(shelf, gain=.1)]}}, {'filters': {'left': []}}, {'filters': []},
                       {'filters': {'mains': [CUT] * 7}}, {'filters': {'mains': [dict(CUT, gain=float('nan'))]}},
                       {'sub_trim_db': 1}, {'sub_trim_db': -13}, {'sub_trim_db': True},
                       {'max_volume_pct': 0}, {'max_volume_pct': 101}, {'max_volume_pct': 40.5},
                       {'duration_minutes': 0}, {'duration_minutes': -5}, {'duration_minutes': 241},
                       {'id': 'Bad Id'}, {'id': '../x'}, {'id': ''}, {'name': '  '}, {'name': 'a\u202eb'},
                       {'name': 'x' * 61}, {'description': 'x' * 301}):
            with self.subTest(change):
                self.assertTrue(self.refused('outside_safe_limits', scenes.create, **{**MOVIE, **change}).details)
        for identifier in BUILTINS:
            self.refused('scene_builtin', scenes.create, **{**MOVIE, 'id': identifier})
        self.assertTrue(scenes.problems({**scenes.create(**MOVIE), 'limiter_db': 0}))

    def test_a_scene_never_raises_the_users_sub_trim(self):
        spec = dict(SUB, sub_alignment={'trim_db': -8, 'delay_ms': 2, 'invert': True})
        planned, notes, trim = scenes.plan(scenes.find('late_night'), spec)
        self.assertEqual((planned['sub_alignment'], trim), (spec['sub_alignment'], {'own': -8, 'applied': -8}))
        self.assertIn('your own -8 dB', ' '.join(notes))

    def test_two_subs_keep_their_difference(self):
        planned, _, _ = scenes.plan(scenes.find('late_night'), validate_spec(WorkerCase.DUAL))
        self.assertEqual([planned['alignment'][r]['trim_db'] for r in ('sub_1', 'sub_2')], [-4, -6])
        self.assertIs(planned['alignment']['sub_2']['invert'], True)

    def test_without_a_sub_the_rest_applies(self):
        planned, notes, trim = scenes.plan(scenes.find('late_night'), dict(DEFAULT))
        self.assertEqual((len(notes), trim, planned['correction']['sub']), (2, None, []))


class Schemas(unittest.TestCase):
    def test_tools_are_declared_with_input_and_output_schemas(self):
        registry = control_schema.extend(REGISTRY)
        self.assertEqual({t.name: t.access_level for t in control_schema.SCENE_TOOLS}, TOOLS)
        self.assertEqual(set(control_schema.SCENE_OUTPUTS), set(TOOLS))
        for name in TOOLS:
            self.assertEqual(registry.get(name).handler_key, 'bridge:' + name)
            check_schema(registry.get(name).input_schema)
        inputs = registry.get('scene_save').input_schema['properties']
        self.assertEqual(inputs['duration_minutes']['maximum'], 240)
        for forbidden in ('limiter_db', 'protection', 'headroom_db', 'level_dbfs', 'crossover', 'tweeter_highpass_hz'):
            self.assertNotIn(forbidden, inputs)


class SceneCase(WorkerCase):
    def setUp(self):
        super().setUp()
        self.operations, self.lost = [], None
        self.path, self.now = self.root / 'listening-scenes.json', 1000.0
        self.tools = self.new_bridge()

    def new_bridge(self, environ=None):
        return ControlBridge(self.execute, environ=environ or {}, audit_path=self.root / 'control-audit.jsonl',
                             clock=lambda: self.now)

    def execute(self, operation, args):
        self.operations.append(operation)
        reply = super().execute(operation, args)
        if operation == self.lost:  # the worker did it, but its answer never arrived
            return {'ok': False, 'result': None, 'error': {'code': 'audio_unavailable', 'message': 'm'}}
        return reply

    def ok(self, bridge, tool, **args):
        result = super().ok(bridge, tool, **args)
        if tool in TOOLS:
            validate(control_schema.SCENE_OUTPUTS[tool], json.loads(json.dumps(result, allow_nan=False)))
        return result

    def apply(self, identifier):
        return self.ok(self.tools, 'scene_apply', id=identifier)

    def active(self):
        return self.ok(self.tools, 'scene_list')['active']

    def with_sub(self, **more):
        self.accept({**SUB, **more}, 'hardware')


class Custom(SceneCase):
    def test_list_shows_the_builtins(self):
        result = self.ok(self.tools, 'scene_list')
        self.assertEqual([(s['id'], s['kind']) for s in result['scenes']], [(i, 'builtin') for i in BUILTINS])
        self.assertEqual((result['active'], result['revert_available'], result['custom_scenes_error']),
                         (None, False, None))
        self.assertFalse(self.path.exists())
        result['scenes'][0]['filters']['mains'].append('x')
        self.assertEqual(scenes.BUILTINS[0]['filters']['mains'], [])

    def test_create_update_delete(self):
        saved = self.ok(self.tools, 'scene_save', **MOVIE)
        self.assertEqual((saved['created'], saved['scene']), (True, {**MOVIE, 'kind': 'custom'}))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.tools = self.new_bridge()  # it is in the file, not in memory
        self.assertEqual(self.ok(self.tools, 'scene_list')['scenes'][-1], {**MOVIE, 'kind': 'custom'})
        updated = self.ok(self.tools, 'scene_save', id='movie', name='Films')
        self.assertEqual((updated['created'], updated['scene']['name'], updated['scene']['sub_trim_db']),
                         (False, 'Films', None))  # replaced as a whole
        self.assertEqual(len(self.ok(self.tools, 'scene_list')['scenes']), 6)
        self.assertEqual(self.ok(self.tools, 'scene_delete', id='movie')['scene']['id'], 'movie')
        for tool in ('scene_delete', 'scene_apply', 'scene_preview'):
            self.refused(self.tools, tool, 'scene_not_found', id='movie')
        self.assertFalse({o for o in self.operations if o != 'audio.config.get'})

    def test_builtins_cannot_be_saved_over_or_deleted(self):
        for identifier in BUILTINS:
            self.refused(self.tools, 'scene_save', 'scene_builtin', **{**MOVIE, 'id': identifier})
            self.refused(self.tools, 'scene_delete', 'scene_builtin', id=identifier)
        self.assertFalse(self.path.exists())

    def test_unsafe_arguments_are_refused(self):
        for code, change in (('out_of_range', {'filters': {'mains': [BOOST]}}),
                             ('out_of_range', {'filters': {'sub': [BOOST]}}), ('out_of_range', {'sub_trim_db': .5}),
                             ('out_of_range', {'duration_minutes': 241}), ('out_of_range', {'duration_minutes': 0}),
                             ('out_of_range', {'duration_minutes': -1}), ('out_of_range', {'max_volume_pct': 101}),
                             ('out_of_range', {'max_volume_pct': 0}), ('invalid_arguments', {'max_volume_pct': '50'}),
                             ('invalid_arguments', {'limiter_db': 0}), ('invalid_arguments', {'id': '../x'}),
                             ('outside_safe_limits', {'filters': {'sub': [dict(CUT, freq=900)]}})):
            with self.subTest(change):
                self.refused(self.tools, 'scene_save', code, **{**MOVIE, **change})
        self.assertFalse(self.path.exists())

    def test_the_store_is_bounded(self):
        with patch.object(scenes, 'MAX_SCENES', 1):
            self.ok(self.tools, 'scene_save', **MOVIE)
            self.refused(self.tools, 'scene_save', 'scene_limit', id='other', name='Other')
            self.ok(self.tools, 'scene_save', **MOVIE)  # an update still works

    def test_a_failed_write_keeps_the_old_file(self):
        self.ok(self.tools, 'scene_save', **MOVIE)
        before = self.path.read_bytes()
        with patch.object(private_records.os, 'replace', side_effect=OSError):
            self.refused(self.tools, 'scene_save', 'scenes_not_saved', id='other', name='Other')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_a_damaged_file_is_reported_and_left_alone(self):
        self.ok(self.tools, 'scene_save', **MOVIE)
        good = json.loads(self.path.read_text())
        boosted, doubled, shadow, state = (copy.deepcopy(good) for _ in range(4))
        boosted['scenes'][0]['filters']['mains'][0]['gain'] = 6
        doubled['scenes'] *= 2
        shadow['scenes'][0]['id'] = 'reference'
        state['active'] = {'id': 'x'}
        spec = copy.deepcopy(self.spec())
        for text in ('{', '[]', '{}', *map(json.dumps, (boosted, doubled, shadow, state, {**good, 'schema': 2}))):
            with self.subTest(text[:40]):
                self.path.write_text(text)
                listed = self.ok(self.tools, 'scene_list')
                self.assertEqual((len(listed['scenes']), listed['custom_scenes_error']['code']), (5, 'scenes_unreadable'))
                self.assertEqual(self.ok(self.tools, 'scene_preview', id='reference')['blocked_by']['code'],
                                 'scenes_unreadable')
                for tool, args in (('scene_save', MOVIE), ('scene_delete', {'id': 'movie'}), ('scene_revert', {}),
                                   ('scene_apply', {'id': 'late_night'}), ('scene_preview', {'id': 'movie'})):
                    self.refused(self.tools, tool, 'scenes_unreadable', **args)
                self.assertEqual(self.path.read_text(), text)
        self.assertEqual(self.spec(), spec)

    def test_an_unsafe_file_is_not_followed(self):
        self.ok(self.tools, 'scene_save', **MOVIE)
        self.path.chmod(0o644)
        self.refused(self.tools, 'scene_save', 'scenes_unreadable', **MOVIE)
        self.path.unlink()
        target = self.root / 'target'
        target.write_text('keep')
        os.symlink(target, self.path)
        self.refused(self.tools, 'scene_save', 'scenes_unreadable', **MOVIE)
        self.assertEqual(target.read_text(), 'keep')

    def test_without_a_store_reads_still_work(self):
        self.tools = ControlBridge(self.execute, environ={})
        self.assertEqual(len(self.ok(self.tools, 'scene_list')['scenes']), 5)
        preview = self.ok(self.tools, 'scene_preview', id='late_night')
        self.assertEqual((preview['can_apply'], preview['blocked_by']['code'], preview['safety']['passed']),
                         (False, 'scenes_unavailable', True))
        for tool, args in (('scene_save', MOVIE), ('scene_delete', {'id': 'movie'}), ('scene_revert', {}),
                           ('scene_apply', {'id': 'late_night'})):
            self.assertTrue(self.refused(self.tools, tool, 'scenes_unavailable', **args)['requirements'])
        self.assertNotIn('audio.config.propose', self.operations)


class Apply(SceneCase):
    def test_preview_is_exact_and_changes_nothing(self):
        self.with_sub()
        self.ok(self.tools, 'scene_save', **MOVIE)
        for identifier in (*BUILTINS, 'movie'):
            self.operations.clear()
            files = {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
            state = copy.deepcopy(self.worker.configurations.state)
            preview = self.ok(self.tools, 'scene_preview', id=identifier)
            self.assertEqual(self.worker.configurations.state, state)
            self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}, files)
            self.assertEqual(set(self.operations), {'audio.config.get'})
            self.assertEqual((preview['can_apply'], preview['safety']['passed'], preview['would_start_playback']),
                             (True, True, False))
            applied = self.apply(identifier)
            for key in ('before', 'after', 'diff'):
                self.assertEqual(applied[key], preview[key], (identifier, key))
            self.assertEqual(applied['changed'], preview['would_change'])

    def test_preview_reports_what_blocks_it(self):
        trial = {'configuration': dict(DEFAULT), 'revision': 1, 'trial': {'seconds_remaining': 9}}
        with patch.object(self.tools, '_dsp_state', return_value=trial):
            preview = self.ok(self.tools, 'scene_preview', id='reference')
        self.assertEqual((preview['can_apply'], preview['blocked_by']['code'], preview['after']),
                         (False, 'trial_pending', None))

    def test_apply_and_revert_in_one_call_each(self):
        self.with_sub()
        self.ok(self.tools, 'dsp_eq_set', channel='mains', filters=[CUT])
        original = copy.deepcopy(self.spec())
        result = self.apply('late_night')
        self.assertEqual((result['changed'], result['undo'], result['playback_started']), (True, 'scene_revert', False))
        self.assertEqual((result['before']['scene'], result['after']['scene']), (None, 'late_night'))
        self.assertEqual((result['before']['sub_trim_db'], result['after']['sub_trim_db']), (0, -4))
        self.assertIn('replaces the present correction', ' '.join(result['notes']))
        self.assertEqual(self.spec()['correction']['left'][0]['type'], 'Lowshelf')
        stored = json.loads(self.path.read_text())['revert']
        self.assertEqual((stored['id'], stored['configuration']), (result['snapshot_id'], original))
        listed = self.ok(self.tools, 'scene_list')
        self.assertEqual((listed['active']['id'], listed['active']['matches_configuration'],
                          listed['revert_available']), ('late_night', True, True))
        self.tools = self.new_bridge()  # the way back survives a restart
        reverted = self.ok(self.tools, 'scene_revert')
        self.assertEqual((reverted['reverted'], reverted['active'], reverted['snapshot_id']),
                         (True, None, result['snapshot_id']))
        self.assertEqual(self.spec(), original)
        listed = self.ok(self.tools, 'scene_list')
        self.assertEqual((listed['active'], listed['revert_available']), (None, False))
        self.refused(self.tools, 'scene_revert', 'no_scene_snapshot')

    def test_scenes_do_not_pile_up_and_revert_goes_one_step(self):
        self.with_sub(sub_alignment={'trim_db': -1, 'delay_ms': 0, 'invert': False})
        self.apply('speech_podcast')
        first = copy.deepcopy(self.spec())
        self.assertEqual(first['sub_alignment']['trim_db'], -6)
        self.apply('reference')
        self.assertEqual(self.spec()['sub_alignment']['trim_db'], -1)  # the user's own trim, not -6 and not 0
        self.assertEqual(self.ok(self.tools, 'scene_revert')['active']['id'], 'speech_podcast')
        self.assertEqual((self.spec(), self.active()['matches_configuration']), (first, True))
        self.apply('reference')
        self.assertEqual(self.spec()['sub_alignment']['trim_db'], -1)

    def test_applying_the_active_scene_again_keeps_the_way_back(self):
        self.with_sub()
        original = copy.deepcopy(self.spec())
        first = self.apply('late_night')
        again = self.apply('late_night')
        self.assertEqual((again['changed'], again['snapshot_id']), (False, first['snapshot_id']))
        self.ok(self.tools, 'scene_revert')
        self.assertEqual(self.spec(), original)

    def test_no_snapshot_no_apply(self):
        self.with_sub()
        before = copy.deepcopy(self.worker.configurations.state)
        with patch.object(private_records, 'write', side_effect=OSError):
            self.refused(self.tools, 'scene_apply', 'scenes_not_saved', id='late_night')
        self.assertEqual(self.worker.configurations.state, before)
        self.assertNotIn('audio.config.propose', self.operations[-2:])

    def test_a_refused_change_leaves_the_scene_state_as_it_was(self):
        self.with_sub()
        self.apply('speech_podcast')
        before, spec = self.path.read_bytes(), copy.deepcopy(self.spec())
        self.policy(hardware_apply=False)
        self.assertEqual(self.refused(self.tools, 'scene_apply', 'audio_operation_rejected', id='late_night')
                         ['details']['reason'], 'hardware_apply_disabled')
        self.refused(self.tools, 'scene_revert', 'audio_operation_rejected')
        self.assertEqual((self.path.read_bytes(), self.spec()), (before, spec))

    def test_a_lost_answer_keeps_the_snapshot(self):
        self.with_sub()
        original, self.lost = copy.deepcopy(self.spec()), 'audio.config.apply_direct'
        self.refused(self.tools, 'scene_apply', 'audio_unavailable', id='late_night')
        self.lost = None
        self.assertNotEqual(self.spec(), original)
        self.assertEqual(self.active()['id'], 'late_night')
        self.ok(self.tools, 'scene_revert')
        self.assertEqual(self.spec(), original)

    def test_later_changes_show_and_revert_never_changes_the_speakers(self):
        self.with_sub()
        self.apply('late_night')
        self.ok(self.tools, 'dsp_eq_set', channel='mains', filters=[CUT])
        self.assertIs(self.active()['matches_configuration'], False)
        self.worker.outputs = [3, 4]
        self.accept(dict(DEFAULT), 'hardware')
        self.refused(self.tools, 'scene_revert', 'snapshot_not_compatible')
        self.assertIs(self.ok(self.tools, 'scene_list')['revert_available'], True)

    def test_biamp_keeps_its_tweeter_highpass(self):
        spec = validate_spec(self.BIAMP)
        self.worker.outputs = routed_outputs(spec)
        self.worker.device_policy = {'outputs': self.worker.outputs, 'capabilities': {'channels': 12}, 'layout': 'bi-amp'}
        self.accept(spec, 'hardware')
        for identifier in BUILTINS:
            self.apply(identifier)
            self.assertEqual({k: self.spec()[k] for k in ('crossover', 'headroom_db', 'outputs')},
                             {k: spec[k] for k in ('crossover', 'headroom_db', 'outputs')})

    def test_expiry_is_reported_and_changes_nothing(self):
        self.with_sub()
        self.apply('garage_party')
        self.assertEqual((self.active()['expires_at'], self.active()['expired']), (1000.0 + 240 * 60, False))
        spec, self.now = copy.deepcopy(self.spec()), 1000.0 + 240 * 60
        self.assertIs(self.active()['expired'], True)
        self.assertEqual(self.spec(), spec)

    def test_apply_never_starts_playback(self):
        self.with_sub()
        self.operations.clear()
        for identifier in BUILTINS:
            self.apply(identifier)
        self.ok(self.tools, 'scene_revert')
        self.assertEqual(set(self.operations), {'audio.config.get', 'audio.config.propose', 'audio.config.validate',
                                                'audio.config.apply_direct'})

    def test_without_music_assistant_the_ceiling_is_reported_as_not_applied(self):
        volume = self.apply('late_night')
        self.assertEqual((volume['volume']['error']['code'], volume['volume']['lowered_to']), ('ma_not_configured', None))
        self.assertIn('could not be applied', ' '.join(volume['notes']))

    def test_the_audit_log_has_changes_but_no_text(self):
        self.ok(self.tools, 'scene_save', **MOVIE)
        self.ok(self.tools, 'scene_preview', id='movie')
        self.apply('movie')
        text = (self.root / 'control-audit.jsonl').read_text()
        self.assertEqual([json.loads(x)['tool'] for x in text.splitlines()], ['scene_save', 'scene_apply'])
        self.assertNotIn('Movie', text)


class Volume(SceneCase, shared.MusicAssistant):
    """The volume ceiling, with a loopback Music Assistant."""

    def setUp(self):
        super().setUp()
        self.tools = self.new_bridge(self.environ)
        self.server.calls.clear()

    def commands(self):
        return [(name, args.get('volume_level')) for name, args in self.server.calls if name != 'players/all']

    def test_the_ceiling_only_lowers(self):
        self.server.player['volume_level'] = 70
        self.assertEqual(self.ok(self.tools, 'scene_preview', id='late_night')['volume'],
                         {'ceiling': 40, 'current': 70, 'lowered_to': 40, 'error': None})
        self.assertEqual(self.commands(), [])
        self.assertEqual(self.apply('late_night')['volume']['lowered_to'], 40)
        self.assertEqual(self.commands(), [('players/cmd/volume_set', 40)])  # and no play command
        self.assertIsNone(self.apply('garage_party')['volume']['lowered_to'])
        self.assertIsNone(self.apply('reference')['volume'])
        self.ok(self.tools, 'scene_revert')
        self.assertEqual(self.server.player['volume_level'], 40)  # never raised again
        self.assertEqual(len(self.commands()), 1)

    def test_a_failed_volume_change_is_reported(self):
        self.server.player['volume_level'] = 70
        self.server.failing.add('players/cmd/volume_set')
        result = self.apply('late_night')
        self.assertEqual((result['volume']['lowered_to'], result['volume']['error']['code']), (None, 'ma_command_failed'))
        self.assertIn('check the volume', ' '.join(result['notes']))


# Only the harness of MusicAssistant is wanted here, not its own tests.
for _name in [n for n in dir(shared.MusicAssistant) if n.startswith('test_')]:
    setattr(Volume, _name, None)


if __name__ == '__main__':
    unittest.main()
