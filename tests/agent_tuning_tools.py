"""Speaker alignment and named DSP snapshots, against the real worker configuration store.

Standard library only, on the harness of capability_registry.py: no device, sound or network.
Run it with PYTHONPATH=. python3 -B tests/agent_tuning_tools.py. Synthetic, not acoustic proof.
"""
import copy
import json
import os
import unittest
from unittest.mock import patch

from capability_registry import CUT, SUB, WorkerCase
from garage_audio import dsp_model, dsp_snapshots
from garage_audio.audio_config import DEFAULT, routed_outputs, validate_spec
from garage_audio.capability_registry import REGISTRY
from garage_audio.control_bridge import ControlBridge

NEUTRAL = {'trim_db': 0, 'delay_ms': 0}
FIXED = ('layout', 'outputs', 'crossover')


class ToolCase(WorkerCase):
    def setUp(self):
        super().setUp()
        self.operations = []
        self.audit = self.root / 'control-audit.jsonl'
        self.store = self.root / 'dsp-snapshots.json'
        self.tools = ControlBridge(self.execute, environ={}, audit_path=self.audit)

    def execute(self, operation, args):
        self.operations.append(operation)
        return super().execute(operation, args)

    def align(self, **speakers):
        return self.ok(self.tools, 'audio_speaker_align_set', speakers=speakers)

    def align_refused(self, code, **speakers):
        return self.refused(self.tools, 'audio_speaker_align_set', code, speakers=speakers)

    def on_hardware(self, spec):
        """Accept ``spec`` under a device policy that matches it."""
        spec = validate_spec(spec)
        self.worker.outputs = routed_outputs(spec)
        self.worker.device_policy = {'outputs': self.worker.outputs, 'capabilities': {'channels': 12},
                                     **({'layout': spec['layout']} if len(self.worker.outputs) == 4 else {})}
        self.worker.configurations.path.unlink(missing_ok=True)
        self.accept(spec, 'hardware')

    def save(self, name='Movie night', **more):
        return self.ok(self.tools, 'dsp_snapshot_save', name=name, **more)

    def eq(self, gain):
        return self.ok(self.tools, 'dsp_eq_set', channel='mains', filters=[dict(CUT, gain=gain)])

    def unchanged(self):
        """Check on exit that the accepted configuration and its revision did not move."""
        before = copy.deepcopy(self.worker.configurations.state)
        self.addCleanup(lambda: self.assertEqual(self.worker.configurations.state, before))


class Alignment(ToolCase):
    def test_left_only_delay_keeps_the_other_speakers(self):
        self.ok(self.tools, 'audio_sub_trim_set', trim_db=-3)
        result = self.align(left={'delay_ms': .4})
        self.assertEqual(self.spec()['mains_alignment'], {'left': {'trim_db': 0, 'delay_ms': .4}, 'right': NEUTRAL})
        self.assertEqual(self.spec()['sub_alignment'], {'trim_db': -3, 'delay_ms': 0, 'invert': False})
        self.assertEqual(result['alignment'], dsp_model.alignment_of(self.spec()))
        self.assertEqual((result['changed'], result['undo'], result['physically_verified'], result['notes']),
                         (True, 'dsp_revert', False, []))
        self.assertEqual(self.operations[-3:], ['audio.config.propose', 'audio.config.validate', 'audio.config.apply_direct'])
        self.assertIsNone(self.worker.configurations.state['trial'])
        self.assertIs(self.align(left={'delay_ms': .4})['changed'], False)
        self.ok(self.tools, 'dsp_revert')
        self.assertNotIn('mains_alignment', self.spec())

    def test_a_shared_mains_delay_is_split_correctly(self):
        self.on_hardware(dict(SUB, mains_delay_ms=2))
        self.align(right={'trim_db': -1})
        self.assertEqual(self.spec()['mains_alignment'], {'left': {'trim_db': 0, 'delay_ms': 2},
                                                          'right': {'trim_db': -1, 'delay_ms': 2}})

    def test_stereo_and_unrouted_speakers(self):
        self.on_hardware(dict(DEFAULT))
        self.align(main_left={'trim_db': -2}, right={'delay_ms': 1})
        self.assertEqual(self.spec()['mains_alignment'], {'left': {'trim_db': -2, 'delay_ms': 0},
                                                          'right': {'trim_db': 0, 'delay_ms': 1}})
        self.unchanged()
        for name in ('sub', 'sub_2', 'high_left'):
            error = self.align_refused('channel_not_routed', left={'delay_ms': 2}, **{name: {'delay_ms': 1}})
            self.assertEqual(error['details']['routed'], ['main_left', 'main_right'])

    def test_sub_moves_both_subs_and_a_role_moves_one(self):
        self.on_hardware(self.DUAL)
        self.align(sub={'delay_ms': 3, 'trim_db': -4})  # sub_2 stays 2 dB lower, 1 ms later and inverted
        self.assertEqual(self.spec()['alignment'], {'sub_1': {'trim_db': -4, 'delay_ms': 3, 'invert': False},
                                                    'sub_2': {'trim_db': -6, 'delay_ms': 4, 'invert': True}})
        self.align(sub_2={'delay_ms': 0})
        self.assertEqual(self.spec()['alignment']['sub_1']['delay_ms'], 3)
        self.assertEqual(self.spec()['alignment']['sub_2'], {'trim_db': -6, 'delay_ms': 0, 'invert': True})
        self.unchanged()
        self.align_refused('invalid_arguments', sub={'delay_ms': 1}, sub_1={'delay_ms': 2})
        # In range as asked, but the coupled second sub would leave the limits: refused, not clamped.
        self.align_refused('outside_safe_limits', sub={'trim_db': -23})

    def test_out_of_range_never_reaches_the_worker(self):
        for values in ({'trim_db': 1}, {'trim_db': .1}, {'trim_db': -24.1}, {'delay_ms': 21}, {'delay_ms': -.1}):
            for name in ('left', 'sub', 'high_left'):
                self.align_refused('out_of_range', **{name: values})
        for speakers in ({}, {'left': {}}, {'left': {'invert': True}}, {'centre': {'delay_ms': 1}},
                         {'left': {'delay_ms': '1'}}, {'left': {'delay_ms': float('nan')}}):
            self.align_refused('invalid_arguments', **speakers)
        self.assertEqual((self.operations, self.worker.configurations.state['revision']), ([], 0))
        self.align(left={'trim_db': -24, 'delay_ms': 20})  # the limits themselves are allowed

    def test_biamp_keeps_its_tweeter_highpass_and_outputs(self):
        self.on_hardware(self.BIAMP)
        before = copy.deepcopy(self.spec())
        self.align(high_left={'delay_ms': .2})
        self.align(left={'delay_ms': 1, 'trim_db': -1})
        self.assertEqual(self.spec()['alignment'], {'high_left': {'trim_db': -1, 'delay_ms': 1.2},
                                                    'low_left': {'trim_db': -1, 'delay_ms': 1}})
        self.assertEqual([self.spec()[k] for k in FIXED], [before[k] for k in FIXED])
        self.align_refused('channel_not_routed', sub={'delay_ms': 1})

    def test_the_owner_switch_still_refuses(self):
        self.policy()  # hardware_apply false
        self.unchanged()
        error = self.align_refused('audio_operation_rejected', left={'delay_ms': 1})
        self.assertEqual(error['details']['reason'], 'hardware_apply_disabled')


class Snapshots(ToolCase):
    def test_restore_goes_back_several_changes(self):
        self.eq(-2)
        wanted = copy.deepcopy(self.spec())
        saved = self.save(note='for films')
        self.assertEqual((saved['name'], saved['note'], saved['layout'], saved['revision']),
                         ('Movie night', 'for films', SUB['layout'], 1))
        self.assertEqual(self.worker.configurations.state['revision'], 1)  # saving changes no sound
        self.eq(-3); self.eq(-5)
        self.ok(self.tools, 'dsp_revert')
        self.assertNotEqual(self.spec(), wanted)  # one step back is not enough
        self.assertIs(self.ok(self.tools, 'dsp_snapshot_list')['snapshots'][0]['matches_active'], False)
        result = self.ok(self.tools, 'dsp_snapshot_restore', id=saved['id'])
        self.assertEqual(self.spec(), wanted)
        self.assertEqual((list(result['diff']), result['undo'], result['physically_verified']),
                         (['correction'], 'dsp_revert', False))
        self.assertIs(self.ok(self.tools, 'dsp_snapshot_list')['snapshots'][0]['matches_active'], True)
        again = self.ok(self.tools, 'dsp_snapshot_restore', id=saved['id'])
        self.assertEqual((again['changed'], again['physically_verified']), (False, False))
        self.ok(self.tools, 'dsp_snapshot_delete', id=saved['id'])
        self.assertEqual(self.ok(self.tools, 'dsp_snapshot_list')['snapshots'], [])
        for tool in ('dsp_snapshot_restore', 'dsp_snapshot_delete'):
            self.refused(self.tools, tool, 'snapshot_not_found', id=saved['id'])

    def test_restore_never_changes_layout_outputs_polarity_or_tweeter(self):
        dual, biamp = validate_spec(self.DUAL), validate_spec(self.BIAMP)
        flipped, moved, corner, slope = (copy.deepcopy(x) for x in (dual, dual, biamp, biamp))
        flipped['alignment']['sub_2']['invert'] = False
        moved['outputs'].update(sub_1=6, sub_2=5)
        corner['crossover']['tweeter_highpass_hz'] = 3000
        slope['crossover']['type'] = 'BW2'
        for saved, active, differs in ((biamp, dual, ['layout', 'outputs', 'polarity', 'tweeter_highpass']),
                                       (flipped, dual, ['polarity']), (moved, dual, ['outputs']),
                                       (corner, biamp, ['tweeter_highpass']), (slope, biamp, ['tweeter_highpass']),
                                       (SUB, dict(DEFAULT), ['layout', 'outputs', 'polarity'])):
            with self.subTest(differs):
                self.on_hardware(saved)
                identifier = self.save()['id']
                self.on_hardware(active)
                before = copy.deepcopy(self.worker.configurations.state)
                error = self.refused(self.tools, 'dsp_snapshot_restore', 'snapshot_not_compatible', id=identifier)
                self.assertEqual(error['details']['differs'], differs)
                self.assertEqual(self.worker.configurations.state, before)
                self.ok(self.tools, 'dsp_snapshot_delete', id=identifier)

    def test_restore_on_biamp_changes_only_the_tuning(self):
        self.on_hardware(self.BIAMP)
        wanted = copy.deepcopy(self.spec())
        identifier = self.save()['id']
        self.align(left={'delay_ms': 1})
        self.ok(self.tools, 'dsp_snapshot_restore', id=identifier)
        self.assertEqual(self.spec(), wanted)

    def test_the_worker_still_checks_its_own_policy(self):
        identifier = self.save()['id']
        self.eq(-2)
        self.unchanged()
        self.worker.outputs = [3, 4, 6]  # the owner's device policy changed under an active configuration
        error = self.refused(self.tools, 'dsp_snapshot_restore', 'audio_operation_rejected', id=identifier)
        self.assertEqual(error['details']['reason'], 'outputs_differ_from_policy')

    def test_the_owner_switch_still_refuses(self):
        identifier = self.save()['id']
        self.eq(-2)
        self.policy()
        self.unchanged()
        error = self.refused(self.tools, 'dsp_snapshot_restore', 'audio_operation_rejected', id=identifier)
        self.assertEqual(error['details']['reason'], 'hardware_apply_disabled')

    def test_a_pending_trial_blocks_save_and_restore(self):
        identifier = self.save()['id']
        get = lambda operation, args: {'ok': True, 'error': None, 'result': {
            'revision': 1, 'configuration': SUB, 'trial': {'seconds_remaining': 9}}}
        tools = ControlBridge(get, environ={}, audit_path=self.audit)
        self.refused(tools, 'dsp_snapshot_save', 'trial_pending', name='x')
        self.refused(tools, 'dsp_snapshot_restore', 'trial_pending', id=identifier)

    def test_an_edited_file_cannot_carry_a_boost(self):
        identifier = self.save()['id']
        self.unchanged()
        for change in ({'correction': {'left': [dict(CUT, gain=3)], 'right': [], 'sub': []}}, {'headroom_db': 0},
                       {'sub_alignment': {'trim_db': 1, 'delay_ms': 0, 'invert': False}}):
            data = json.loads(self.store.read_text())
            data['snapshots'][0]['configuration'] = {**SUB, **change}
            self.store.write_text(json.dumps(data))
            self.refused(self.tools, 'dsp_snapshot_restore', 'outside_safe_limits', id=identifier)
        self.assertNotIn('audio.config.propose', self.operations)

    def test_names_and_limits(self):
        first = self.save('Movie night')
        for name in ('Movie night', ' movie NIGHT '):
            self.refused(self.tools, 'dsp_snapshot_save', 'snapshot_name_taken', name=name)
        for args in ({'name': ''}, {'name': '   '}, {'name': 'x' * 61}, {'name': 'x', 'note': 'n' * 201}):
            self.refused(self.tools, 'dsp_snapshot_save', 'invalid_arguments', **args)
        for index in range(dsp_snapshots.MAX_SNAPSHOTS - 1):
            self.save(f'{index} ' + 'é' * 57, note='é' * 200)
        before = self.store.read_bytes()
        error = self.refused(self.tools, 'dsp_snapshot_save', 'snapshot_limit', name='one more')
        self.assertEqual((error['details']['maximum'], error['details']['oldest']['id']), (32, first['id']))
        self.assertEqual(self.store.read_bytes(), before)  # nothing was pruned
        self.ok(self.tools, 'dsp_snapshot_delete', id=first['id'])
        self.save('one more')

    def test_the_file_size_is_bounded(self):
        self.save()
        before = self.store.read_bytes()
        with patch.object(dsp_snapshots, 'MAX_BYTES', len(before) + 10):
            self.refused(self.tools, 'dsp_snapshot_save', 'snapshot_limit', name='second')
        self.assertEqual(self.store.read_bytes(), before)

    def test_an_unreadable_file_is_reported_and_left_alone(self):
        good = self.save()
        record = json.loads(self.store.read_text())['snapshots'][0]
        wrap = lambda *records: json.dumps({'schema': 1, 'snapshots': list(records)}).encode()
        for content in (b'', b'{', b'[]', b'null', b'\xff\xfe', b'[' * 100000, b'{"schema": 2, "snapshots": []}',
                        wrap(record, record), wrap({**record, 'extra': 1}), wrap({**record, 'configuration': {}}),
                        wrap({**record, 'name': 3}), b' ' * (dsp_snapshots.MAX_BYTES + 1)):
            with self.subTest(content[:30]):
                self.store.write_bytes(content)
                for tool, args in (('dsp_snapshot_list', {}), ('dsp_snapshot_save', {'name': 'new'}),
                                   ('dsp_snapshot_restore', {'id': good['id']}), ('dsp_snapshot_delete', {'id': good['id']})):
                    self.refused(self.tools, tool, 'snapshots_unreadable', **args)
                self.assertEqual(self.store.read_bytes(), content)

    def test_the_file_is_private_and_links_are_not_followed(self):
        self.save()
        self.assertEqual(self.store.stat().st_mode & 0o777, 0o600)
        self.save('second')  # a replaced file is private too
        self.assertEqual(self.store.stat().st_mode & 0o777, 0o600)
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.endswith('.tmp')], [])
        self.store.chmod(0o644)
        self.refused(self.tools, 'dsp_snapshot_list', 'snapshots_unreadable')
        self.store.chmod(0o600)
        target = self.root / 'elsewhere.json'
        os.rename(self.store, target)
        self.store.symlink_to(target)
        before = target.read_bytes()
        self.refused(self.tools, 'dsp_snapshot_save', 'snapshots_unreadable', name='third')
        self.assertTrue(self.store.is_symlink())
        self.assertEqual(target.read_bytes(), before)

    def test_a_failed_write_keeps_the_earlier_file(self):
        self.save()
        before = self.store.read_bytes()
        with patch('garage_audio.private_records.os.replace', side_effect=OSError('disk')):
            self.refused(self.tools, 'dsp_snapshot_save', 'snapshots_not_saved', name='second')
        self.assertEqual(self.store.read_bytes(), before)
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.endswith('.tmp')], [])

    def test_names_and_notes_stay_out_of_the_audit_log(self):
        saved = self.save('Private-name', note='Private-note')
        self.refused(self.tools, 'dsp_snapshot_save', 'snapshot_name_taken', name='Private-name')
        self.ok(self.tools, 'dsp_snapshot_restore', id=saved['id'])
        self.ok(self.tools, 'dsp_snapshot_delete', id=saved['id'])
        text = self.audit.read_text()
        self.assertNotIn('rivate', text)
        self.assertEqual([json.loads(line)['arguments'] for line in text.splitlines()], [{}] * 4)

    def test_without_a_state_directory(self):
        tools = ControlBridge(self.execute, environ={})
        for tool, args in (('dsp_snapshot_list', {}), ('dsp_snapshot_save', {'name': 'x'}),
                           ('dsp_snapshot_restore', {'id': 'a' * 32}), ('dsp_snapshot_delete', {'id': 'a' * 32})):
            self.refused(tools, tool, 'snapshots_unavailable', **args)

    def test_the_list_survives_a_worker_that_does_not_answer(self):
        self.save()
        down = lambda operation, args: {'ok': False, 'result': None, 'error': {'code': 'audio_unavailable', 'message': 'm'}}
        result = self.ok(ControlBridge(down, environ={}, audit_path=self.audit), 'dsp_snapshot_list')
        self.assertIsNone(result['snapshots'][0]['matches_active'])
        self.assertEqual(result['active_error']['code'], 'audio_unavailable')

    def test_the_tools_reach_both_audiences(self):
        names = {'audio_speaker_align_set', *(f'dsp_snapshot_{x}' for x in ('list', 'save', 'restore', 'delete'))}
        for audience in ('mcp', 'agent'):
            self.assertLessEqual(names, {s.name for s in REGISTRY.select(audience)})


if __name__ == '__main__':
    unittest.main()
