"""The speaker layout of the device policy, the bi-amp crossover and speaker identification, as agent tools.

The tools run against the real worker configuration store and the real public status check, under
device policies of every layout.

Standard library only, on the harness of agent_tuning_tools.py: no device, sound or network.
Run it with PYTHONPATH=. python3 -B tests/agent_layout_tools.py. Synthetic, not acoustic proof.
"""
import copy
import unittest

import agent_tuning_tools as shared  # by module, so that its own tests do not run here again
from capability_registry import CUT
from garage_audio import audio_config, audio_device, audio_measure, audio_public, audio_tuning
from garage_audio.audio_config import (BIAMP_CROSSOVER_LIMITS, CROSSOVER_TYPES, LAYOUTS, Configurations,
                                       compile_graph)
from garage_audio.capability_registry import BOUNDS, MEASURE, REGISTRY, TUNE
from garage_audio.control_bridge import ControlBridge

APPLY, CROSSOVER, IDENTIFY = 'audio_layout_apply', 'audio_biamp_crossover_set', 'speaker_identify'
DIRECT = 'audio.config.apply_direct'
QUAD = [3, 4, 5, 6]
HIGH_LOW = {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}


class LayoutCase(shared.ToolCase):
    def execute(self, operation, args):
        if operation != 'audio.status':
            return super().execute(operation, args)
        self.operations.append(operation)
        # As audio_container.Worker.status, through the check the dashboard makes.
        w = self.worker
        device = {} if w.device_policy is None else {'policy_outputs': list(w.outputs), 'policy_channels': w.channels}
        return {'ok': True, 'error': None, 'result': audio_public._status({
            **device, 'state': 'off', 'device_mode': w.mode, 'device_open': False, 'physical_verified': False,
            'outputs': audio_config.routed_outputs(self.spec())})}

    def device(self, layout, outputs=QUAD):
        """A worker that starts fresh under this device policy."""
        w = self.worker
        w.mode, w.outputs = 'hardware', list(outputs)
        w.device_policy = {'outputs': w.outputs, 'capabilities': {'channels': 12}, 'layout': layout}
        w.configurations.path.unlink(missing_ok=True)
        w.configurations = Configurations(w)

    def replace_policy(self, layout, outputs):
        """The policy changed under an active configuration, without a restart of the store."""
        self.worker.outputs = outputs
        self.worker.device_policy = {**self.worker.device_policy, 'layout': layout, 'outputs': outputs}
        self.tools.execute = lambda op, args: ({'ok': True, 'error': None, 'result': {'policy_outputs': outputs}}
                                               if op == 'audio.status' else self.execute(op, args))

    def floor(self, hertz):
        self.policy(hardware_apply=True, protection={**audio_tuning.default_tuning()['protection'],
                                                     'tweeter_highpass_hz': hertz})

    def apply(self, **args):
        return self.ok(self.tools, APPLY, **args)

    def refuse(self, code, tool=APPLY, **args):
        """Refused, with nothing proposed or applied."""
        before, self.operations = copy.deepcopy(self.worker.configurations.state), []
        error = self.refused(self.tools, tool, code, **args)
        self.assertFalse({'audio.config.propose', DIRECT} & set(self.operations))
        self.assertEqual(self.worker.configurations.state, before)
        return error

    def required(self):
        return self.worker.configurations.get()['configuration_required']


class Layout(LayoutCase):
    def test_biamp_from_placeholder_to_a_protected_graph(self):
        self.device('bi-amp')
        self.assertEqual((self.spec()['layout'], self.required()), ('stereo', True))
        result = self.apply(tweeter_highpass_hz=2500)
        self.assertEqual(self.spec(), {'schema': 2, 'layout': 'bi-amp', 'outputs': HIGH_LOW, 'headroom_db': -6,
                                       'crossover': {'tweeter_highpass_hz': 2500}})
        self.assertEqual((result['changed'], result['undo'], result['next'], result['outputs'], result['layout']),
                         (True, 'dsp_revert', 'speaker_identify', HIGH_LOW, 'bi-amp'))
        self.assertIs(self.required(), False)
        self.assertEqual(self.operations[-3:], ['audio.config.propose', 'audio.config.validate', DIRECT])
        graph = compile_graph(self.spec(), self.root / 'graph.f32')
        self.assertTrue(audio_device._tweeters_protected(graph, [2, 3]))
        self.assertFalse(audio_device._tweeters_protected(graph, [4, 5]))  # the check can fail: these are woofers

    def test_outputs_follow_the_policy_order(self):
        self.device('bi-amp', [7, 2, 5, 1])
        self.apply(tweeter_highpass_hz=3000, woofer_lowpass_hz=2800, crossover_type='BW4', headroom_db=-12)
        self.assertEqual(self.spec()['outputs'], {'high_left': 7, 'high_right': 2, 'low_left': 5, 'low_right': 1})
        self.assertEqual((self.spec()['crossover'], self.spec()['headroom_db']),
                         ({'tweeter_highpass_hz': 3000, 'woofer_lowpass_hz': 2800, 'type': 'BW4'}, -12))

    def test_biamp_needs_a_safe_tweeter_highpass(self):
        self.device('bi-amp')
        for args in ({}, {'woofer_lowpass_hz': 2500}, {'crossover_type': 'LR4', 'headroom_db': -10}):
            self.refuse('tweeter_highpass_required', **args)
        self.assertEqual(self.refuse('out_of_range', tweeter_highpass_hz=799)['details']['minimum'], 800)
        for value in (None, '2500', True, float('nan')):
            self.refuse('invalid_arguments', tweeter_highpass_hz=value)
        self.floor(2000)
        self.assertEqual(self.refuse('tweeter_below_protection_floor', tweeter_highpass_hz=1999)['details'],
                         {'minimum': 2000})
        self.apply(tweeter_highpass_hz=2000)

    def test_an_unreadable_floor_is_not_guessed(self):
        self.device('bi-amp')
        self.policy('{')
        self.refuse('tuning_policy_invalid', tweeter_highpass_hz=2500)

    def test_the_worker_refuses_for_itself(self):
        self.device('bi-amp')
        store = self.worker.configurations
        with self.assertRaises(ValueError) as missing:
            store.execute('audio.config.propose', {'configuration': dict(self.BIAMP, crossover={})})
        self.floor(4000)
        identity = store.execute('audio.config.propose', {'configuration': self.BIAMP})['proposal_id']
        with self.assertRaises(ValueError) as low:
            store.execute('audio.config.validate', {'proposal_id': identity})
        self.assertEqual([audio_public.rejection_reason(str(e.exception)) for e in (missing, low)],
                         ['tweeter_highpass_required', 'tweeter_below_protection_floor'])

    def test_two_subs(self):
        self.device('2.2')
        self.apply()
        self.assertEqual(self.spec(), {'schema': 2, 'layout': '2.2', 'headroom_db': -6, 'crossover_hz': 80, 'outputs': {
            'main_left': 3, 'main_right': 4, 'sub_1': 5, 'sub_2': 6}})
        self.apply(sub_feed='stereo', crossover_hz=100)
        self.assertEqual((self.spec()['sub_feed'], self.spec()['crossover_hz']), ('stereo', 100))
        self.refuse('out_of_range', crossover_hz=161)

    def test_stereo_and_one_sub(self):
        self.device('2.0', [3, 4])
        self.apply(headroom_db=-10)
        self.assertEqual(self.spec(), {'schema': 2, 'layout': '2.0', 'headroom_db': -10,
                                       'outputs': {'main_left': 3, 'main_right': 4}})
        self.device('2.1', [3, 4, 5])
        self.apply(crossover_hz=90)
        self.assertEqual(self.spec(), {'schema': 2, 'layout': '2.1', 'headroom_db': -6, 'crossover_hz': 90,
                                       'outputs': {'main_left': 3, 'main_right': 4, 'sub_1': 5}})

    def test_arguments_of_another_layout_are_refused(self):
        biamp = {'tweeter_highpass_hz': 2500, 'woofer_lowpass_hz': 2500, 'crossover_type': 'LR4'}
        sub = {'crossover_hz': 80, 'sub_feed': 'mono'}
        for layout, outputs, foreign in (('bi-amp', QUAD, sub), ('2.2', QUAD, biamp), ('2.0', [3, 4], {**biamp, **sub}),
                                         ('2.1', [3, 4, 5], {**biamp, 'sub_feed': 'stereo'})):
            self.device(layout, outputs)
            for name, value in foreign.items():
                with self.subTest(layout=layout, name=name):
                    args = {'tweeter_highpass_hz': 2500} if layout == 'bi-amp' else {}
                    error = self.refuse('invalid_arguments', **{**args, name: value})
                    self.assertEqual(error['details'], {'layout': layout, 'not_used': [name]})

    def test_layout_outputs_and_limits_are_no_arguments(self):
        self.device('2.2')
        for name, value in (('layout', 'bi-amp'), ('outputs', QUAD), ('limiter_db', 0), ('schema', 2)):
            self.refuse('invalid_arguments', **{name: value})
        for value in (0, -5.9, -61):
            self.refuse('out_of_range', headroom_db=value)

    def test_a_second_call_keeps_the_tuning(self):
        self.device('bi-amp')
        self.apply(tweeter_highpass_hz=2500, headroom_db=-20)
        self.align(high_left={'delay_ms': .2}, low_right={'trim_db': -3})
        self.eq(-2)
        before = copy.deepcopy(self.spec())
        self.assertTrue(before['alignment'] and before['correction'])
        self.assertIs(self.apply(tweeter_highpass_hz=2500)['changed'], False)
        self.apply(tweeter_highpass_hz=3000)
        self.assertEqual(self.spec(), {**before, 'crossover': {'tweeter_highpass_hz': 3000}})  # headroom stays too

    def test_a_second_call_keeps_the_sub_settings(self):
        for layout, outputs, feed in (('2.1', [3, 4, 5], {}), ('2.2', QUAD, {'sub_feed': 'stereo'})):
            with self.subTest(layout=layout):
                self.device(layout, outputs)
                self.apply(crossover_hz=100, **feed)
                before = copy.deepcopy(self.spec())
                self.assertIs(self.apply()['changed'], False)
                self.apply(headroom_db=-12)
                self.assertEqual(self.spec(), {**before, 'headroom_db': -12})
                self.ok(self.tools, 'audio_crossover_set', mains_highpass_hz=90, sub_lowpass_hz=70)
                split = copy.deepcopy(self.spec())
                self.assertEqual(split['crossover'], {'mains_highpass_hz': 90, 'sub_lowpass_hz': 70})
                self.apply(headroom_db=-15)
                self.assertEqual(self.spec(), {**split, 'headroom_db': -15})
        self.apply(sub_feed='mono')  # one given setting leaves the other alone
        self.assertEqual(self.spec(), {**split, 'headroom_db': -15, 'sub_feed': 'mono'})

    def test_the_sub_settings_of_the_older_form_are_kept(self):
        self.device('2.1', [3, 4, 5])
        self.ok(self.tools, 'audio_crossover_set', frequency_hz=110)
        self.assertNotIn('outputs', self.spec())
        self.apply(headroom_db=-12)
        self.assertEqual((self.spec()['schema'], self.spec()['crossover_hz']), (2, 110))

    def test_split_corners_alone_get_no_shared_corner(self):
        split = {'mains_highpass_hz': 90, 'sub_lowpass_hz': 70}
        spec = {'schema': 2, 'layout': '2.2', 'headroom_db': -6, 'crossover': split,
                'outputs': dict(zip(LAYOUTS['2.2'], QUAD))}
        self.on_hardware(spec)
        self.assertIs(self.apply()['changed'], False)
        self.apply(headroom_db=-12)
        self.assertEqual(self.spec(), {**spec, 'headroom_db': -12})

    def test_a_given_crossover_replaces_the_active_one(self):
        self.device('2.2')
        self.apply(crossover_hz=100, sub_feed='stereo')
        self.apply(crossover_hz=90)
        self.assertEqual((self.spec()['crossover_hz'], self.spec()['sub_feed']), (90, 'stereo'))
        self.ok(self.tools, 'audio_crossover_set', mains_highpass_hz=95, sub_lowpass_hz=70)
        self.apply(crossover_hz=85)
        self.assertEqual((self.spec()['crossover_hz'], self.spec()['sub_feed']), (85, 'stereo'))
        self.assertNotIn('crossover', self.spec())

    def test_the_sub_settings_of_other_speakers_are_dropped(self):
        for layout, outputs in (('2.1', [3, 4, 5]), ('2.2', [4, 3, 5, 6])):  # another layout, then other outputs
            with self.subTest(layout=layout, outputs=outputs):
                self.on_hardware({'schema': 2, 'layout': '2.2', 'outputs': dict(zip(LAYOUTS['2.2'], QUAD)),
                                  'headroom_db': -6, 'crossover_hz': 100, 'sub_feed': 'stereo',
                                  'crossover': {'mains_highpass_hz': 90, 'sub_lowpass_hz': 70}})
                self.replace_policy(layout, outputs)
                self.apply()
                self.assertEqual(self.spec(), {'schema': 2, 'layout': layout, 'headroom_db': -6, 'crossover_hz': 80,
                                               'outputs': dict(zip(LAYOUTS[layout], outputs))})

    def test_the_tuning_of_the_older_form_is_kept_by_role(self):
        self.device('2.1', [3, 4, 5])
        self.assertNotIn('outputs', self.spec())
        self.align(left={'delay_ms': 1}, sub={'trim_db': -4})
        self.ok(self.tools, 'dsp_eq_set', channel='left', filters=[CUT])
        self.apply()
        self.assertEqual(self.spec()['alignment'], {'main_left': {'trim_db': 0, 'delay_ms': 1},
                                                    'sub_1': {'trim_db': -4, 'delay_ms': 0, 'invert': False}})
        self.assertEqual(self.spec()['correction'], {'main_left': [CUT]})

    def test_the_tuning_of_other_speakers_is_dropped(self):
        for layout, outputs in (('2.2', QUAD), ('bi-amp', [4, 3, 5, 6])):  # another layout, then other outputs
            with self.subTest(layout=layout, outputs=outputs):
                self.on_hardware({**self.BIAMP, 'alignment': {'low_left': {'trim_db': -1, 'delay_ms': 1}},
                                  'correction': {'low_left': [CUT]}})
                self.replace_policy(layout, outputs)
                self.apply(**({'tweeter_highpass_hz': 2500} if layout == 'bi-amp' else {}))
                self.assertEqual((self.spec()['layout'], list(self.spec()['outputs'].values())), (layout, outputs))
                self.assertFalse({'alignment', 'correction'} & set(self.spec()))

    def test_without_a_device_policy_nothing_is_guessed(self):
        self.device('bi-amp')
        self.worker.mode, self.worker.device_policy = 'file', None
        self.worker.configurations = Configurations(self.worker)
        self.refuse('no_device_policy', tweeter_highpass_hz=2500)
        self.device('bi-amp')
        real = self.execute
        for operation, field, value in (('audio.status', 'policy_outputs', None), ('audio.config.get', 'policy_layout', None),
                                        ('audio.status', 'policy_outputs', [3, 4]),
                                        ('audio.config.get', 'policy_layout', 'quad'),
                                        ('audio.config.get', 'policy_layout', ['bi-amp'])):
            def execute(op, args):
                reply = real(op, args)
                if op == operation:
                    reply['result'].pop(field)
                    if value is not None: reply['result'][field] = value
                return reply
            with self.subTest(field=field, value=value):
                self.tools = ControlBridge(execute, environ={})
                self.refuse('no_device_policy', tweeter_highpass_hz=2500)

    def test_the_owner_switch_and_a_pending_trial_still_refuse(self):
        self.device('2.2')
        self.policy()  # hardware_apply false
        before = copy.deepcopy(self.worker.configurations.state)
        error = self.refused(self.tools, APPLY, 'audio_operation_rejected', crossover_hz=90)
        self.assertEqual(error['details']['reason'], 'hardware_apply_disabled')
        self.assertEqual(self.worker.configurations.state, before)
        real = self.execute
        def execute(op, args):
            reply = real(op, args)
            if op == 'audio.config.get': reply['result']['trial'] = {'seconds_remaining': 9}
            return reply
        self.tools = ControlBridge(execute, environ={})
        self.refuse('trial_pending')


class BiampCrossover(LayoutCase):
    def setUp(self):
        super().setUp()
        self.device('bi-amp')
        self.apply(tweeter_highpass_hz=2500, crossover_type='BW4')

    def set(self, **args):
        return self.ok(self.tools, CROSSOVER, **args)

    def test_only_what_is_given_changes(self):
        before = copy.deepcopy(self.spec())
        result = self.set(woofer_lowpass_hz=2000)
        wanted = {'tweeter_highpass_hz': 2500, 'type': 'BW4', 'woofer_lowpass_hz': 2000}
        self.assertEqual(self.spec(), {**before, 'crossover': wanted})
        self.assertEqual((result['crossover'], result['floor_hz'], result['lowered'], result['undo']),
                         (wanted, 800, False, 'dsp_revert'))
        self.set(crossover_type='LR4')
        self.assertEqual(self.spec()['crossover'], {**wanted, 'type': 'LR4'})

    def test_lowering_is_reported_and_stops_at_the_floor(self):
        self.assertIs(self.set(tweeter_highpass_hz=3000)['lowered'], False)
        self.floor(2000)
        result = self.set(tweeter_highpass_hz=2000)
        self.assertEqual((result['floor_hz'], result['lowered']), (2000, True))
        error = self.refuse('tweeter_below_protection_floor', CROSSOVER, tweeter_highpass_hz=1999)
        self.assertEqual(error['details'], {'minimum': 2000})
        self.floor(2200)  # the owner raised the floor above the active corner
        self.refuse('tweeter_below_protection_floor', CROSSOVER, woofer_lowpass_hz=1000)

    def test_bad_arguments_never_reach_the_worker(self):
        for value in (799, 8001):
            self.refuse('out_of_range', CROSSOVER, tweeter_highpass_hz=value)
        self.refuse('out_of_range', CROSSOVER, woofer_lowpass_hz=399)
        for args in ({}, {'tweeter_highpass_hz': None}, {'crossover_type': 'none'}, {'crossover_hz': 80}):
            self.refuse('invalid_arguments', CROSSOVER, **args)

    def test_other_layouts_are_refused(self):
        self.device('bi-amp')  # still the placeholder
        self.refuse('not_biamp', CROSSOVER, tweeter_highpass_hz=2500)
        self.device('2.1', [3, 4, 5])
        self.refuse('not_biamp', CROSSOVER, tweeter_highpass_hz=2500)

    def test_a_snapshot_restore_still_never_moves_the_tweeter_highpass(self):
        identifier = self.save()['id']
        self.set(tweeter_highpass_hz=3000)
        error = self.refuse('snapshot_not_compatible', 'dsp_snapshot_restore', id=identifier)
        self.assertEqual(error['details']['differs'], ['tweeter_highpass'])


class Identify(LayoutCase):
    """The tool against a scripted worker; tests/speaker_identify.py runs the worker operation itself."""
    RUN = {'run_id': 'a' * 32, 'seconds': 2.55, 'config_revision': 1, 'correction': 'active', 'program_sha256': 'b' * 64}

    def setUp(self):
        super().setUp()
        self.sent, self.refusal = [], None

    def execute(self, operation, args):
        if not operation.startswith('audio.measure.'):
            return super().execute(operation, args)
        self.sent.append((operation, copy.deepcopy(args)))
        if self.refusal:
            return {'ok': False, 'result': None, 'error': {
                'code': 'audio_operation_rejected', 'message': 'rejected', 'requirements': [],
                'reason': audio_public.rejection_reason(self.refusal)}}
        return {'ok': True, 'error': None, 'result': audio_public._measure(operation, dict(self.RUN))}

    def test_the_worker_gets_exactly_a_role_and_a_level(self):
        before, self.operations = copy.deepcopy(self.worker.configurations.state), []
        for args, level in (({}, -30), ({'level_dbfs': -20}, -20), ({'level_dbfs': -60}, -60)):
            with self.subTest(args=args):
                self.sent.clear()
                result = self.ok(self.tools, IDENTIFY, speaker='high_left', **args)
                self.assertEqual(self.sent, [(audio_measure.IDENTIFY, {'role': 'high_left', 'level_dbfs': level})])
                self.assertEqual(result, {**self.RUN, 'speaker': 'high_left', 'asked': 'Which speaker did you hear?',
                                          'changes_routing': False})
        self.assertEqual(self.operations, [])  # nothing but the tones: no configuration is read or written
        self.assertEqual(self.worker.configurations.state, before)

    def test_bad_arguments_never_reach_the_worker(self):
        for level in (-19, -19.9, -12, 0, -61):
            error = self.refuse('out_of_range', IDENTIFY, speaker='low_left', level_dbfs=level)
            self.assertTrue({'minimum', 'maximum'} & set(error['details']))
        for args in ({}, {'speaker': 'left'}, {'speaker': 'tweeter'}, {'speaker': None}, {'speaker': ['sub_1']},
                     {'speaker': 'low_left', 'level_dbfs': None}, {'speaker': 'low_left', 'freq_hz': 60}):
            with self.subTest(args=args):
                self.refuse('invalid_arguments', IDENTIFY, **args)
        self.assertEqual(self.sent, [])

    def test_worker_refusals_have_a_stable_reason_and_a_hint(self):
        for text, reason, hint in (
                ('speaker role is not routed', 'role_not_routed', 'audio_layout_apply'),
                ('level -20.0 dBFS is above the allowed -25.0 dBFS', 'level_above_cap', 'lower level_dbfs'),
                ('pause playback first', 'playback_active', 'playback_stop'),
                ('wait 2 s between measurement runs', 'measurement_interval', 'Wait'),
                ('measurement disabled by root policy', 'measurement_disabled', 'owner')):
            with self.subTest(reason=reason):
                self.refusal = text
                error = self.refuse('audio_operation_rejected', IDENTIFY, speaker='sub_2')
                self.assertEqual(error['details'], {'reason': reason})
                self.assertIn(hint, error['requirements'][0])

    def test_the_unconfigured_placeholder_points_to_the_layout_tool(self):
        self.device('bi-amp')
        self.assertIs(self.required(), True)
        # The refusal the worker makes for the stereo placeholder's own roles, from the real check.
        policy = {**self.worker.device_policy, 'identity': {'alsa_card': 'Fake', 'pcm': 0}}
        with self.assertRaises(PermissionError) as caught:
            audio_device.hardware_graph(compile_graph(self.spec(), self.root / 'graph.f32'),
                                        audio_device.alsa_device(policy), policy['outputs'], policy)
        self.refusal = str(caught.exception)
        error = self.refuse('audio_operation_rejected', IDENTIFY, speaker='main_left')
        self.assertEqual(error['details'], {'reason': 'layout_unconfigured'})
        self.assertIn('audio_layout_apply', error['requirements'][0])
        for text in (self.refusal + ' ', self.refusal.replace('OUT', '/dev/')):
            self.assertIsNone(audio_public.rejection_reason(text))


class Surface(unittest.TestCase):
    def test_the_identify_schema_matches_the_worker(self):
        spec = REGISTRY.get(IDENTIFY)
        worker = audio_measure.DIRECT_OPERATION_SCHEMAS[audio_measure.IDENTIFY]['properties']
        properties = spec.input_schema['properties']
        self.assertEqual((spec.access_level, spec.category, spec.input_schema['required']),
                         (MEASURE, 'measurement', ['speaker']))
        self.assertEqual(sorted(properties['speaker']['enum']), worker['role']['enum'])
        self.assertEqual(properties['level_dbfs'], {'type': 'number', 'minimum': -60, 'maximum': -20})
        self.assertEqual(properties['level_dbfs']['maximum'], worker['level_dbfs']['maximum'])
        self.assertGreaterEqual(properties['level_dbfs']['minimum'], worker['level_dbfs']['minimum'])
        self.assertTrue(spec.description.startswith('AUDIBLE: three short tones on one driver'))
        for text in ('60 Hz', '800 Hz', '440 Hz', '-20 dBFS'):
            self.assertIn(text, spec.safety_notes)
        for audience in ('mcp', 'agent'):
            self.assertIn(IDENTIFY, {s.name for s in REGISTRY.select(audience)})

    def test_schemas(self):
        for name in (APPLY, CROSSOVER):
            spec = REGISTRY.get(name)
            properties = spec.input_schema['properties']
            self.assertEqual((spec.access_level, spec.input_schema['required']), (TUNE, []))
            for key, limits in BIAMP_CROSSOVER_LIMITS.items():
                self.assertEqual((properties[key], BOUNDS[key]),
                                 ({'type': 'number', 'minimum': limits[0], 'maximum': limits[1]}, limits))
            self.assertEqual(properties['crossover_type']['enum'], list(CROSSOVER_TYPES))
            for audience in ('mcp', 'agent'):
                self.assertIn(name, {s.name for s in REGISTRY.select(audience)})
        self.assertEqual(REGISTRY.get(CROSSOVER).input_schema['minProperties'], 1)

    def test_the_public_status_checks_the_policy_outputs(self):
        base = {'state': 'off', 'device_mode': 'hardware', 'device_open': False, 'physical_verified': False}
        good = {**base, 'policy_channels': 8, 'policy_outputs': QUAD}
        self.assertEqual(audio_public._status(good), {**base, 'policy_outputs': QUAD})
        self.assertEqual(audio_public._status({**base, 'outputs': [3, 4]}), {**base, 'outputs': [3, 4]})
        for value in (None, '34', [3], [1, 2, 3, 4, 5], [3, 3], [0, 1], [8, 9], [3, True], [3, 4.0]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                audio_public._status({**good, 'policy_outputs': value})


if __name__ == '__main__':
    unittest.main()
