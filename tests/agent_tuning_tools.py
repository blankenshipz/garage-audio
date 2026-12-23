"""Speaker alignment, DSP snapshots, activity log, player grouping and the sleep timer.

The DSP tools run against the real worker configuration store, the others against a scripted
dashboard and a loopback fake of Music Assistant.

Standard library only, on the harness of capability_registry.py: no device, sound or network.
Run it with PYTHONPATH=. python3 -B tests/agent_tuning_tools.py. Synthetic, not acoustic proof.
"""
import copy
import json
import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import capability_registry as shared  # by module, so that its own tests do not run here again
from capability_registry import CUT, PLAYER, SUB, BridgeCase, FakeMA, WorkerCase
from garage_audio import control_bridge, dsp_model, dsp_snapshots
from garage_audio.audio_config import DEFAULT, routed_outputs, validate_spec
from garage_audio.capability_registry import BOUNDS, PLAY_CAP_SECONDS, READ, REGISTRY, SILENCE, obj
from garage_audio.control_bridge import ControlBridge

HIGH = {'type': 'Highshelf', 'freq': 8000, 'q': .7, 'gain': -3}
LOW = {'type': 'Lowshelf', 'freq': 80, 'q': .7, 'gain': -3}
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

    def test_the_activity_log_shows_the_numbers(self):
        self.align(left={'delay_ms': .4, 'trim_db': -2}, sub={'delay_ms': 0})
        entry = self.ok(self.tools, 'activity_list')['entries'][0]
        self.assertEqual((entry['tool'], entry['arguments']), ('audio_speaker_align_set', {
            'speakers.left.delay_ms': .4, 'speakers.left.trim_db': -2, 'speakers.sub.delay_ms': 0}))

    def test_the_owner_switch_still_refuses(self):
        self.policy()  # hardware_apply false
        self.unchanged()
        error = self.align_refused('audio_operation_rejected', left={'delay_ms': 1})
        self.assertEqual(error['details']['reason'], 'hardware_apply_disabled')


class Shelves(ToolCase):
    """The tool schema has one flat filter, wider than each type; dsp_model refuses the rest."""

    def correction(self):
        return self.ok(self.tools, 'dsp_status')['configuration']['correction']

    def test_shelves_are_applied_and_shown(self):
        self.ok(self.tools, 'dsp_eq_set', channel='left', filters=[HIGH])
        self.assertEqual(self.correction(), {'left': [HIGH], 'right': [], 'sub': []})
        self.ok(self.tools, 'dsp_eq_set', channel='mains', filters=[CUT, HIGH])
        self.ok(self.tools, 'dsp_eq_set', channel='sub', filters=[LOW])
        self.assertEqual(self.correction(), {'left': [CUT, HIGH], 'right': [CUT, HIGH], 'sub': [LOW]})
        self.ok(self.tools, 'dsp_filters_apply', left=[LOW, HIGH], sub=[])
        self.assertEqual(self.correction(), {'left': [LOW, HIGH], 'right': [CUT, HIGH], 'sub': []})

    def test_what_the_schema_refuses(self):
        self.eq(-2)
        self.unchanged()
        self.operations.clear()
        for code, change in (('out_of_range', {'gain': 1}), ('out_of_range', {'freq': 16001}),
                             ('out_of_range', {'q': .39}), ('invalid_arguments', {'type': 'Notch'}),
                             ('invalid_arguments', {'type': None})):
            with self.subTest(change=change):
                filters = [dict(HIGH, **change)]
                self.refused(self.tools, 'dsp_eq_set', code, channel='left', filters=filters)
                self.refused(self.tools, 'dsp_filters_apply', code, right=filters)
        self.assertEqual(self.operations, [])

    def test_what_only_dsp_model_refuses(self):
        self.eq(-2)
        self.unchanged()
        self.operations.clear()
        untyped = {'freq': 8000, 'q': 1.0, 'gain': -2}
        for channel, filters, reason in (
                ('left', [dict(untyped, type='Peaking')], 'freq'), ('left', [untyped], 'freq'),
                ('left', [dict(CUT, q=.4)], 'q '), ('left', [HIGH, dict(HIGH, freq=4000)], 'a second Highshelf'),
                ('left', [LOW, LOW], 'a second Lowshelf'), ('left', [dict(HIGH, q=.9)], 'q '),
                ('left', [dict(LOW, freq=501)], 'freq'), ('left', [dict(HIGH, freq=999)], 'freq'),
                ('sub', [dict(HIGH, freq=300)], 'a sub does not take a Highshelf')):
            with self.subTest(channel=channel, filters=filters):
                for tool, args in (('dsp_eq_set', {'channel': channel, 'filters': filters}),
                                   ('dsp_filters_apply', {'right': [CUT], channel: filters})):
                    error = self.refused(self.tools, tool, 'outside_safe_limits', **args)
                    self.assertIn(reason, ' '.join(error['details']['problems']))
        # Above 300 Hz a sub filter of any type is refused before that.
        for filters in ([HIGH], [dict(LOW, freq=301)]):
            self.refused(self.tools, 'dsp_eq_set', 'out_of_range', channel='sub', filters=filters)
        self.assertEqual(set(self.operations), {'audio.config.get'})  # read, never proposed


class Snapshots(ToolCase):
    def test_restore_goes_back_several_changes(self):
        self.eq(-2)
        wanted = copy.deepcopy(self.spec())
        saved = self.save(note='for films')
        self.assertEqual((saved['name'], saved['note'], saved['layout'], saved['revision']),
                         ('Movie night', 'for films', '2.1', 1))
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
                self.assertIs(self.ok(self.tools, 'dsp_snapshot_list')['snapshots'][0]['compatible'], False)
                self.assertEqual(self.worker.configurations.state, before)
                self.ok(self.tools, 'dsp_snapshot_delete', id=identifier)

    def test_restore_on_biamp_changes_only_the_tuning(self):
        self.on_hardware(self.BIAMP)
        wanted = copy.deepcopy(self.spec())
        identifier = self.save()['id']
        self.align(left={'delay_ms': 1})
        listed, = self.ok(self.tools, 'dsp_snapshot_list')['snapshots']
        self.assertEqual((listed['matches_active'], listed['compatible']), (False, True))
        self.ok(self.tools, 'dsp_snapshot_restore', id=identifier)
        self.assertEqual(self.spec(), wanted)

    def test_a_snapshot_in_the_older_form_fits_the_same_speakers_by_role(self):
        self.on_hardware(SUB)
        self.eq(-2)
        wanted, identifier = copy.deepcopy(self.spec()), self.save()['id']
        self.assertNotIn('outputs', wanted)
        self.on_hardware({'layout': '2.1', 'headroom_db': -9,
                          'outputs': {'main_left': 3, 'main_right': 4, 'sub_1': 5}})
        self.assertIs(self.ok(self.tools, 'dsp_snapshot_list')['snapshots'][0]['compatible'], True)
        self.ok(self.tools, 'dsp_snapshot_restore', id=identifier)
        self.assertEqual(self.spec(), wanted)

    def test_a_malformed_configuration_is_refused_as_such(self):
        identifier = self.save()['id']
        self.unchanged()
        for configuration in ({'layout': SUB['layout']}, {**SUB, 'layout': ['2.1']}, {**SUB, 'correction': 3}):
            data = json.loads(self.store.read_text())
            data['snapshots'][0]['configuration'] = configuration
            self.store.write_text(json.dumps(data))
            self.refused(self.tools, 'dsp_snapshot_restore', 'outside_safe_limits', id=identifier)
            self.assertIs(self.ok(self.tools, 'dsp_snapshot_list')['snapshots'][0]['compatible'], False)
        for error in (KeyError('left'), TypeError('x')):
            with patch.object(control_bridge.audio_config, 'validate_spec', side_effect=error):
                with self.assertRaises(control_bridge.CapabilityError) as caught:
                    ControlBridge._allowed(SUB)
            self.assertEqual(caught.exception.code, 'outside_safe_limits')

    def test_a_record_that_could_not_be_read_back_is_never_written(self):
        state = {'revision': 1, 'configuration': SUB}
        tools = ControlBridge(lambda *_: {'ok': True, 'error': None, 'result': state}, environ={}, audit_path=self.audit)
        for first in (True, False):  # without and with an earlier snapshot in the file
            before = None if first else self.store.read_bytes()
            for revision in ('7', None, 1.0, True):
                state['revision'] = revision
                self.refused(tools, 'dsp_snapshot_save', 'snapshots_not_saved', name='bad')
                self.assertEqual(self.store.read_bytes() if self.store.exists() else None, before)
            state['revision'] = 7
            self.ok(tools, 'dsp_snapshot_save', name=f'good {first}')
        self.assertEqual(len(self.ok(tools, 'dsp_snapshot_list')['snapshots']), 2)

    def test_parallel_changes_lose_nothing(self):
        kept, errors = self.save('kept')['id'], []

        def work(index):
            for turn in range(6):
                saved = self.tools.call('dsp_snapshot_save', {'name': f'{index}-{turn}'})
                replies = [saved, self.tools.call('dsp_snapshot_restore', {'id': kept}),
                           self.tools.call('dsp_snapshot_list')]
                if turn % 2 and saved['ok']:
                    replies.append(self.tools.call('dsp_snapshot_delete', {'id': saved['result']['id']}))
                errors.extend(r['error'] for r in replies if not r['ok'])
        threads = [threading.Thread(target=work, args=(i,), daemon=True) for i in range(3)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(30)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors, [])
        self.assertEqual({s['name'] for s in self.ok(self.tools, 'dsp_snapshot_list')['snapshots']},
                         {'kept', *(f'{i}-{t}' for i in range(3) for t in (0, 2, 4))})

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

    def test_the_directory_must_be_private(self):
        self.save()
        before = self.store.read_bytes()
        self.addCleanup(self.root.chmod, 0o700)
        for mode in (0o777, 0o770, 0o755):
            self.root.chmod(mode)
            self.refused(self.tools, 'dsp_snapshot_list', 'snapshots_unreadable')
            self.refused(self.tools, 'dsp_snapshot_save', 'snapshots_unreadable', name='second')
        self.root.chmod(0o700)
        self.assertEqual(self.store.read_bytes(), before)

    def test_a_missing_directory_is_empty_and_cannot_be_written(self):
        tools = ControlBridge(self.execute, environ={}, audit_path=self.root / 'gone' / 'control-audit.jsonl')
        self.assertEqual(self.ok(tools, 'dsp_snapshot_list')['snapshots'], [])
        self.refused(tools, 'dsp_snapshot_restore', 'snapshot_not_found', id='a' * 32)
        self.refused(tools, 'dsp_snapshot_save', 'snapshots_not_saved', name='x')
        self.assertFalse((self.root / 'gone').exists())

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
        self.assertIsNone(result['snapshots'][0]['compatible'])
        self.assertEqual(result['active_error']['code'], 'audio_unavailable')

    def test_the_tools_reach_both_audiences(self):
        names = {'audio_speaker_align_set', *(f'dsp_snapshot_{x}' for x in ('list', 'save', 'restore', 'delete')),
                 'activity_list', 'playback_players_list', 'playback_group_set', 'playback_sleep_timer_set',
                 'playback_sleep_timer_get'}
        for audience in ('mcp', 'agent'):
            self.assertLessEqual(names, {s.name for s in REGISTRY.select(audience)})


class Activity(BridgeCase):
    def setUp(self):
        super().setUp()
        self.now = 1_000_000.0
        self.audit, self.older = self.root / 'audit.jsonl', self.root / 'audit.1'
        self.live = self.bridge(clock=lambda: self.now)

    def entry(self, **changes):
        return {'time': self.now, 'tool': 'playback_stop', 'access': 'silence', 'ok': True, 'code': None,
                'arguments': {}, **changes}

    def write(self, path, *lines):
        path.write_bytes(b''.join((x if isinstance(x, bytes) else json.dumps(x).encode()) + b'\n' for x in lines))
        path.chmod(0o600)

    def times(self, **args):
        return [e['time'] for e in self.ok(self.live, 'activity_list', **args)['entries']]

    def test_it_returns_the_action_just_taken_without_text(self):
        self.assertEqual(self.ok(self.live, 'activity_list'), {'available': True, 'entries': [], 'truncated': False})
        self.ok(self.live, 'dsp_snapshot_list')
        self.live.call('playback_play', {'uri': 'library://private/name', 'radio_mode': True})
        self.live.call('audio_volume_set', {'level': 30})
        self.ok(self.live, 'playback_stop')
        result = self.ok(self.live, 'activity_list')
        self.assertEqual(result['entries'], [
            self.entry(), self.entry(tool='audio_volume_set', access='control', ok=False, code='ma_not_configured',
                                     arguments={'level': 30}),
            self.entry(tool='playback_play', access='playback', ok=False, code='ma_not_configured',
                       arguments={'radio_mode': True})])
        self.assertNotIn('private', json.dumps(result))
        self.assertEqual(result, self.ok(self.live, 'activity_list'))  # reading is not an action
        self.assertEqual(REGISTRY.get('activity_list').access_level, READ)

    def test_nested_text_and_lists_are_never_logged(self):
        text = {'type': 'string'}
        inner = obj({'gain': {'type': 'number'}, 'on': {'type': 'boolean'}, 'name': text,
                     'ids': {'type': 'array', 'items': text}, 'levels': {'type': 'array', 'items': {'type': 'number'}}})
        many = {f'n{x}': {'type': 'number'} for x in range(control_bridge.MAX_AUDIT_VALUES + 10)}
        spec = SimpleNamespace(name='test_tool', access_level='tune', input_schema=obj(
            {'part': obj({'deep': inner}), 'open': {'type': 'object'}, 'items': {'type': 'array'}}))
        reply = {'ok': True, 'result': None, 'error': None}
        self.live._audit(spec, {'part': {'deep': {'gain': -1.5, 'on': True, 'name': 'secret', 'ids': ['secret'],
                                                  'levels': [12345]}},
                                'open': {'secret': 1}, 'items': [{'secret': 1}]}, reply)
        spec.input_schema = obj(many)
        self.live._audit(spec, dict.fromkeys(many, 1), reply)
        bounded, nested = self.ok(self.live, 'activity_list')['entries']
        self.assertEqual(nested['arguments'], {'part.deep.gain': -1.5, 'part.deep.on': True})
        self.assertEqual(len(bounded['arguments']), control_bridge.MAX_AUDIT_VALUES)
        for word in ('secret', '12345'):
            self.assertNotIn(word, self.audit.read_text())

    def test_a_real_rotation_loses_no_line(self):
        with patch.object(control_bridge, 'MAX_AUDIT_BYTES', 300):
            count = 0
            while not self.older.exists():
                self.now += 1
                count += 1
                self.ok(self.live, 'playback_stop')
                self.assertLess(count, 20)
        self.assertEqual(self.times(), [1_000_000.0 + x for x in range(count, 0, -1)])
        self.assertEqual({p.stat().st_mode & 0o777 for p in (self.audit, self.older)}, {0o600})

    def test_limit_and_time_window(self):
        self.write(self.older, self.entry(time=self.now - 5000), self.entry(time=self.now - 4000))
        self.write(self.audit, *(self.entry(time=self.now - x) for x in (300, 200, 60)))
        self.assertEqual(self.times(), [self.now - x for x in (60, 200, 300, 4000, 5000)])
        self.assertEqual(self.times(limit=2), [self.now - 60, self.now - 200])
        self.assertIs(self.ok(self.live, 'activity_list', limit=4)['truncated'], True)
        self.assertIs(self.ok(self.live, 'activity_list', limit=5)['truncated'], False)
        self.assertEqual(self.times(since_seconds=200), [self.now - 60, self.now - 200])
        self.assertEqual(self.times(since_seconds=4000, limit=200), [self.now - x for x in (60, 200, 300, 4000)])
        for args in ({'limit': 0}, {'limit': 201}, {'since_seconds': 59}, {'since_seconds': 604801}):
            self.refused(self.live, 'activity_list', 'out_of_range', **args)
        self.audit.unlink()  # just after a rotation only the older file exists
        self.assertEqual(self.times(), [self.now - 4000, self.now - 5000])

    def test_lines_that_audit_did_not_write_are_skipped(self):
        good = self.entry()
        self.write(self.audit, good, b'', b'{', b'[]', b'null', b'\xff\xfe', b'[' * 50000, {**good, 'note': 'secret'},
                   {**good, 'arguments': {'name': 'secret'}}, {**good, 'tool': 'secret text'}, {**good, 'ok': 'secret'},
                   {**good, 'code': 'secret text'}, {**good, 'access': 'secret'}, {**good, 'time': 'secret'},
                   {**good, 'time': float('nan')}, {**good, 'arguments': {'x': float('inf')}},
                   {**good, 'arguments': {'x': 10 ** 400}}, {**good, 'arguments': None})
        with self.audit.open('ab') as stream:
            stream.write(json.dumps(good).encode()[:40])  # cut by a power loss
        self.assertEqual(self.ok(self.live, 'activity_list', limit=200)['entries'], [good])

    def test_the_read_is_bounded(self):
        line = len(json.dumps(self.entry())) + 1
        count = control_bridge.MAX_ACTIVITY_BYTES // line + 50
        self.write(self.older, self.entry(tool='too_old'))
        self.write(self.audit, *(self.entry(time=1_000_000.0 + x) for x in range(count)))
        lines, truncated = self.live._audit_lines()
        self.assertIs(truncated, True)
        self.assertLessEqual(sum(len(x) + 1 for x in lines), control_bridge.MAX_ACTIVITY_BYTES)
        self.assertGreater(len(lines), count - 60)
        self.assertEqual(json.loads(lines[0])['time'], 1_000_000.0 + count - 1)
        json.loads(lines[-1])  # the cut first line is dropped
        with patch.object(control_bridge, 'MAX_ACTIVITY_BYTES', self.audit.stat().st_size + 10):  # both files share it
            self.assertEqual(len(self.live._audit_lines()[0]), count)

    def test_links_and_open_files_are_refused(self):
        target = self.root / 'elsewhere'
        self.write(target, self.entry())
        for path in (self.audit, self.older):
            path.symlink_to(target)
            self.refused(self.live, 'activity_list', 'activity_unreadable')
            path.unlink()
        self.write(self.audit, self.entry())
        self.audit.chmod(0o644)
        self.refused(self.live, 'activity_list', 'activity_unreadable')
        self.audit.unlink()
        os.mkfifo(self.audit, 0o600)
        self.refused(self.live, 'activity_list', 'activity_unreadable')  # and does not hang

    def test_without_an_audit_path(self):
        tools = ControlBridge(self.dashboard, environ={})
        self.assertEqual(self.ok(tools, 'activity_list'), {'available': False, 'entries': []})


class RoomsMA(FakeMA):
    """FakeMA with a scripted player list."""

    def answer(self, status, value):
        if self.server.calls and self.server.calls[-1][0] == 'players/all' and 'result' in value:
            value = {**value, 'result': self.server.players}
        super().answer(status, value)


class Grouping(shared.MusicAssistant):
    def setUp(self):
        super().setUp()
        self.server.RequestHandlerClass = RoomsMA
        self.garage = {'player_id': PLAYER, 'display_name': 'Garage', 'available': True, 'state': 'playing',
                       'volume_level': 20, 'group_members': [], 'synced_to': None, 'ip': 'private'}
        self.server.players = [self.garage, *({'player_id': x, 'name': x.title(), 'available': x != 'attic',
                                               'state': 'idle', 'volume_level': 40} for x in ('kitchen', 'patio', 'attic'))]

    def commands(self):
        return [call for call in self.server.calls if call[0].startswith('players/cmd/')]

    def group(self, *members):
        return self.ok(self.live, 'playback_group_set', member_player_ids=list(members))

    def group_refused(self, code, *members):
        return self.refused(self.live, 'playback_group_set', code, member_player_ids=list(members))

    def test_players_list(self):
        self.garage['group_members'] = [PLAYER, 'kitchen']
        self.server.players[1]['synced_to'] = PLAYER
        players = self.ok(self.live, 'playback_players_list')['players']
        self.assertEqual(players[:2], [
            {'player_id': PLAYER, 'name': 'Garage', 'available': True, 'state': 'playing', 'volume_level': 20,
             'group_childs': ['kitchen'], 'synced_to': None, 'is_garage_player': True},
            {'player_id': 'kitchen', 'name': 'Kitchen', 'available': True, 'state': 'idle', 'volume_level': 40,
             'group_childs': [], 'synced_to': PLAYER, 'is_garage_player': False}])
        bridge = self.bridge({**self.environ, 'GARAGE_MA_PLAYER_ID': ''})  # helps to find the id during setup
        self.assertEqual({p['is_garage_player'] for p in self.ok(bridge, 'playback_players_list')['players']}, {False})
        self.assertEqual(self.commands(), [])

    def test_the_players_list_is_bounded_and_keeps_the_garage(self):
        self.assertIs(self.ok(self.live, 'playback_players_list')['truncated'], False)
        self.server.players = [{'player_id': f'p{x}', 'available': True} for x in range(60)] + [self.garage]
        result = self.ok(self.live, 'playback_players_list')
        self.assertEqual((len(result['players']), result['truncated']), (50, True))
        self.assertEqual([p['player_id'] for p in result['players'][:2]], [PLAYER, 'p0'])

    def test_a_garage_player_that_follows_another_one_is_refused(self):
        self.garage['synced_to'] = 'kitchen'
        for members in (['patio'], ['kitchen'], []):
            error = self.group_refused('garage_player_grouped', *members)
            self.assertEqual(error['details'], {'synced_to': 'kitchen'})
        self.assertEqual(self.commands(), [])
        self.assertNotIn('kitchen', (self.root / 'audit.jsonl').read_text())

    def test_the_leader_is_always_the_garage_player(self):
        result = self.group('kitchen', 'patio')
        self.assertEqual(self.commands(), [('players/cmd/group_many', {
            'target_player': PLAYER, 'child_player_ids': ['kitchen', 'patio']})])  # and nothing starts playback
        self.assertEqual(result, {'submitted': True, 'members': ['kitchen', 'patio'], 'audible_playback_claimed': False,
                                  'play_cap': {'limit_seconds': 14400, 'extendable': False, 'remaining_seconds': 1234.5}})
        self.assertEqual({op for op, _ in self.dashboard.calls}, {'audio.status'})
        self.assertEqual(set(REGISTRY.get('playback_group_set').input_schema['properties']), {'member_player_ids'})
        self.assertNotIn('kitchen', (self.root / 'audit.jsonl').read_text())

    def test_bad_members_are_refused_before_any_command(self):
        error = self.group_refused('ma_player_not_found', 'kitchen', 'attic', 'nowhere')
        self.assertEqual(error['details']['players'], ['attic', 'nowhere'])  # not available, not known
        self.group_refused('invalid_arguments', PLAYER)
        self.group_refused('invalid_arguments', 'kitchen', 'kitchen')
        self.group_refused('invalid_arguments', '')
        self.group_refused('invalid_arguments', 'x' * 129)
        self.group_refused('invalid_arguments', *(f'p{x}' for x in range(9)))
        self.server.players.remove(self.garage)
        self.group_refused('ma_player_not_found', 'kitchen')
        self.assertEqual(self.commands(), [])

    def test_an_empty_list_ungroups_every_other_room(self):
        self.assertIs(self.group()['submitted'], False)
        self.assertEqual(self.commands(), [])
        for field in ('group_members', 'group_childs'):  # the newer and the older name
            self.garage.pop('group_members', None)
            self.garage[field] = [PLAYER, 'kitchen', 'patio']
            self.server.calls.clear()
            result = self.group()
            self.assertEqual((result['submitted'], result['members'], result['ungrouped']), (True, [], ['kitchen', 'patio']))
            self.assertEqual(self.commands(), [('players/cmd/ungroup', {'player_id': x}) for x in ('kitchen', 'patio')])

    def test_a_music_assistant_failure_is_structured(self):
        self.garage['group_members'] = [PLAYER, 'kitchen', 'patio']
        self.server.failing.update({'players/cmd/group_many', 'players/cmd/ungroup'})
        replies = [self.group_refused('ma_command_failed', 'kitchen'), self.group_refused('ma_command_failed')]
        self.assertEqual(replies[1]['details'], {'players': ['kitchen', 'patio'], 'ungrouped': []})
        self.assertNotIn('secret', json.dumps(replies))


# The cases above reuse the MusicAssistant fixture, not its tests.
for _name in [n for n in dir(shared.MusicAssistant) if n.startswith('test_')]:
    setattr(Grouping, _name, None)


class FakeTimer:
    def __init__(self, seconds, function):
        self.seconds, self.function, self.daemon, self.started, self.cancelled = seconds, function, False, False, False

    def start(self): self.started = True
    def cancel(self): self.cancelled = True


class SleepTimer(BridgeCase):
    def setUp(self):
        super().setUp()
        self.timers, self.now = [], 50.0
        self.live = self.bridge(timer_factory=self.timer, clock=lambda: 1000.0, monotonic=lambda: self.now)

    def timer(self, *args):
        self.timers.append(FakeTimer(*args))
        return self.timers[-1]

    def set(self, minutes):
        return self.ok(self.live, 'playback_sleep_timer_set', minutes=minutes)

    def get(self):
        return self.ok(self.live, 'playback_sleep_timer_get')

    def operations(self):
        return [op for op, _ in self.dashboard.calls]

    def test_firing_stops_the_worker_first(self):
        result = self.set(30)
        self.assertEqual((result['active'], result['minutes'], result['last_ended']), (True, 30, None))
        self.assertEqual(result['remaining_seconds'], 1800)
        self.now += 100
        self.assertEqual(self.get()['remaining_seconds'], 1700)
        timer, = self.timers
        self.assertEqual((timer.seconds, timer.daemon, timer.started), (1800, True, True))
        self.assertNotIn('audio.stop', self.operations())
        self.dashboard.calls.clear()
        with patch.object(self.live, '_transport', side_effect=lambda command: self.dashboard.calls.append((command, {}))):
            timer.function()
        self.assertEqual(self.operations(), ['audio.stop', 'stop'])
        status = self.get()
        self.assertEqual((status['active'], status['minutes'], status['remaining_seconds'], status['last_ended']),
                         (False, None, None, {'time': 1000.0, 'stopped': True, 'code': None}))
        self.assertEqual([(e['tool'], e['arguments']) for e in self.ok(self.live, 'activity_list')['entries']],
                         [('playback_stop', {}), ('playback_sleep_timer_set', {'minutes': 30})])

    def test_a_failed_stop_is_reported(self):
        self.set(1)
        self.dashboard.failing['audio.stop'] = {'code': 'audio_unavailable'}
        self.timers[0].function()
        self.assertEqual(self.get()['last_ended'], {'time': 1000.0, 'stopped': False, 'code': 'audio_unavailable'})

    def test_a_failed_stop_is_tried_again_a_few_times(self):
        self.set(1)
        self.dashboard.failing['audio.stop'] = {'code': 'audio_unavailable'}
        for seconds in control_bridge.SLEEP_RETRY_SECONDS:
            self.timers[-1].function()
            status = self.get()
            self.assertEqual((status['active'], status['remaining_seconds'], status['last_ended']['stopped']),
                             (True, seconds, False))
            self.assertEqual((self.timers[-1].seconds, self.timers[-1].daemon, self.timers[-1].started),
                             (seconds, True, True))
        self.timers[-1].function()
        self.assertIs(self.get()['active'], False)  # it gives up; the play cap is left
        self.assertEqual((len(self.timers), self.operations().count('audio.stop')), (4, 4))
        self.assertEqual(set(self.operations()), {'audio.status', 'audio.stop'})

    def test_a_retry_ends_with_success_or_a_cancel(self):
        self.dashboard.failing['audio.stop'] = {'code': 'audio_unavailable'}
        self.set(1)
        self.timers[0].function()
        self.set(0)
        self.assertTrue(self.timers[1].cancelled)
        self.timers[1].function()  # was already firing
        self.assertEqual((self.get()['active'], self.operations().count('audio.stop')), (False, 1))
        self.set(1)
        self.timers[2].function()
        del self.dashboard.failing['audio.stop']
        self.timers[3].function()
        status = self.get()
        self.assertEqual((status['active'], status['last_ended']['stopped'], len(self.timers)), (False, True, 4))

    def test_a_cancel_or_new_timer_during_a_failing_stop_counts(self):
        for minutes, active in ((0, False), (20, True)):
            self.timers.clear()
            self.set(1)

            def stop():
                self.set(minutes)
                raise control_bridge.CapabilityError('audio_unavailable', 'm')
            with patch.object(self.live, 'do_playback_stop', stop):
                self.timers[0].function()
            status = self.get()
            self.assertEqual((status['active'], status['minutes']), (active, minutes or None))
            self.assertEqual(len(self.timers), 1 + active)

    def test_a_timer_that_fires_inside_start_does_not_deadlock(self):
        class Immediate(FakeTimer):
            def start(self): self.function()
        for failing, stops in (({}, 1), ({'audio.stop': {'code': 'audio_unavailable'}}, 4)):
            self.dashboard.calls.clear()
            self.dashboard.failing.clear()
            self.dashboard.failing.update(failing)
            live, replies = self.bridge(timer_factory=Immediate), []
            thread = threading.Thread(target=lambda: replies.append(
                live.call('playback_sleep_timer_set', {'minutes': 1})), daemon=True)
            thread.start()
            thread.join(10)
            self.assertFalse(thread.is_alive())
            result = replies[0]['result']
            self.assertEqual((result['active'], result['last_ended']['stopped']), (False, not failing))
            self.assertEqual(self.operations().count('audio.stop'), stops)

    def test_cancel_and_replace(self):
        self.set(30)
        self.set(10)
        self.assertEqual([t.cancelled for t in self.timers], [True, False])
        self.assertIs(self.set(0)['active'], False)
        self.assertEqual([t.cancelled for t in self.timers], [True, True])
        for timer in self.timers:  # one that was already firing when it was cancelled does nothing
            timer.function()
        self.set(5)
        self.timers[0].function()
        self.assertIs(self.get()['active'], True)
        self.assertNotIn('audio.stop', self.operations())
        self.assertIs(self.set(0)['active'], False)
        self.set(0)  # nothing to cancel

    def test_a_timer_that_cannot_start_keeps_the_earlier_one(self):
        self.set(30)
        with patch.object(FakeTimer, 'start', side_effect=RuntimeError('no threads')):
            self.refused(self.live, 'playback_sleep_timer_set', 'service_unavailable', minutes=10)
        self.assertEqual((self.get()['minutes'], self.timers[0].cancelled), (30, False))

    def test_out_of_range_sets_nothing(self):
        for minutes in (-1, 241):
            self.refused(self.live, 'playback_sleep_timer_set', 'out_of_range', minutes=minutes)
        for minutes in (1.5, True, '30', None):
            self.refused(self.live, 'playback_sleep_timer_set', 'invalid_arguments', minutes=minutes)
        self.assertEqual(self.timers, [])
        self.set(240)

    def test_the_play_cap_is_only_read(self):
        self.assertEqual(BOUNDS['sleep_minutes'][1] * 60, PLAY_CAP_SECONDS)
        cap = {'limit_seconds': 14400, 'extendable': False, 'remaining_seconds': 1234.5}
        for value in (self.set(240), self.get(), self.set(0)):
            self.assertEqual(value['play_cap'], cap)
        self.assertEqual(set(self.operations()), {'audio.status'})
        self.assertEqual(REGISTRY.get('playback_sleep_timer_set').access_level, SILENCE)

    def test_a_real_timer_runs_as_a_daemon_and_can_be_cancelled(self):
        live = self.bridge()
        self.ok(live, 'playback_sleep_timer_set', minutes=240)
        timer = live.sleep[0]
        self.assertTrue(timer.is_alive() and timer.daemon)
        self.ok(live, 'playback_sleep_timer_set', minutes=0)
        timer.join(5)
        self.assertFalse(timer.is_alive())


class PlayCap(ToolCase):
    def execute(self, operation, args):
        self.operations.append(operation)
        if operation == 'audio.stop':
            self.worker.halt('user_stop')
        return {'ok': True, 'result': self.worker.status(), 'error': None}

    def test_the_worker_deadline_is_never_raised(self):
        timers = []
        tools = ControlBridge(self.execute, environ={}, audit_path=self.audit,
                              timer_factory=lambda *a: timers.append(FakeTimer(*a)) or timers[-1])
        self.worker.deadline = before = time.monotonic() + 100  # sooner than the sleep timer
        for minutes in (240, 0, 240):
            cap = self.ok(tools, 'playback_sleep_timer_set', minutes=minutes)['play_cap']
            self.assertTrue(0 < cap['remaining_seconds'] <= 100, cap)
            self.assertEqual(self.worker.deadline, before)
        timers[-1].function()
        self.assertEqual(self.worker.deadline, 0)
        self.assertIs(self.ok(tools, 'playback_sleep_timer_get')['last_ended']['stopped'], True)
        self.assertEqual(set(self.operations), {'audio.status', 'audio.stop'})


if __name__ == '__main__':
    unittest.main()
