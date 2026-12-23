"""Built-in listening presets: data, conversion, recognition and the tools that use them.

Standard library only. The worker is a fake that keeps an accepted and a previous configuration;
no device, sound or network. Synthetic results are not acoustic proof.
"""
import copy
import json
import unittest
from unittest import mock

from garage_audio import audio_config, listening_presets as presets
from garage_audio.control_bridge import ControlBridge
from garage_audio.profile import DEFAULT as PROFILE

STEREO = dict(audio_config.DEFAULT)
SUB = {**audio_config.default_configuration([3, 4, 5]), 'headroom_db': -9,
       'crossover': {'mains_highpass_hz': 90, 'sub_lowpass_hz': 70},
       'sub_alignment': {'trim_db': -3, 'delay_ms': 2, 'invert': True},
       'mains_alignment': {'left': {'trim_db': -1, 'delay_ms': 0}, 'right': {'trim_db': 0, 'delay_ms': .5}}}
ROLES_20 = {'schema': 2, 'layout': '2.0', 'headroom_db': -6, 'outputs': {'main_left': 3, 'main_right': 4}}
ROLES_21 = {'schema': 2, 'layout': '2.1', 'headroom_db': -6, 'crossover_hz': 100,
            'outputs': {'main_left': 3, 'main_right': 4, 'sub_1': 5},
            'alignment': {'sub_1': {'trim_db': -2, 'delay_ms': 1, 'invert': False}}}
ROLES_22 = {'schema': 2, 'layout': '2.2', 'headroom_db': -6,
            'outputs': {'main_left': 3, 'main_right': 4, 'sub_1': 5, 'sub_2': 6}}
BIAMP = {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6, 'crossover': {'tweeter_highpass_hz': 2500},
         'outputs': {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}}
LAYOUTS = {'2.0': STEREO, '2.1': SUB, '2.0 roles': ROLES_20, '2.1 roles': ROLES_21, '2.2': ROLES_22, 'bi-amp': BIAMP}
WITH_SUB = ('2.1', '2.1 roles', '2.2')
CUT = {'freq': 80, 'q': 2, 'gain': -4}
WARM, NIGHT, VOCAL = 'builtin:warm-garage', 'builtin:late-night', 'builtin:vocal-clarity'
SOFT = 'builtin:soft-treble'


def rest(spec):
    return {key: value for key, value in spec.items() if key != 'correction'}


def measured(spec):
    """The same configuration with a correction that is no preset."""
    left = {'2.0': 'main_left', '2.1': 'main_left', '2.2': 'main_left', 'bi-amp': 'low_left'}
    if 'outputs' in spec: return {**copy.deepcopy(spec), 'correction': {left[spec['layout']]: [CUT]}}
    return {**copy.deepcopy(spec), 'correction': {'left': [CUT], 'right': [], 'sub': []}}


class Data(unittest.TestCase):
    def test_every_filter_is_a_cut_inside_the_worker_limits(self):
        limits, shelf = audio_config.EQ_LIMITS, audio_config.SHELF_LIMITS
        for preset in presets.PRESETS:
            for name, top in (('mains', limits['freq'][1]), ('sub', limits['sub_freq_max'])):
                with self.subTest(preset=preset['id'], channel=name):
                    self.assertLessEqual(len(preset[name]), limits['max_filters'])
                    for eq in preset[name]:
                        if 'type' in eq:
                            self.assertEqual((name, eq['type']), ('mains', 'Highshelf'))
                            self.assertTrue(shelf['high_freq'][0] <= eq['freq'] <= shelf['high_freq'][1], eq)
                            self.assertTrue(shelf['q'][0] <= eq['q'] <= shelf['q'][1], eq)
                            self.assertTrue(shelf['gain'][0] <= eq['gain'] <= 0, eq)
                            continue
                        self.assertEqual(set(eq), {'freq', 'q', 'gain'})
                        self.assertTrue(limits['freq'][0] <= eq['freq'] <= top, eq)
                        self.assertTrue(limits['q'][0] <= eq['q'] <= limits['q'][1], eq)
                        self.assertTrue(limits['gain'][0] <= eq['gain'] <= 0, eq)
        self.assertEqual(limits['sub_freq_max'], 300)

    def test_ids_are_unique_and_never_look_like_a_saved_profile(self):
        ids = [preset['id'] for preset in presets.PRESETS]
        self.assertEqual(ids, ['flat', WARM, NIGHT, VOCAL, SOFT])
        self.assertEqual(len(set(ids)), len(ids))
        for identifier in ids:
            self.assertLessEqual(len(identifier), 32)  # the audio_preset_apply schema
            self.assertNotRegex(identifier, r'\A[a-f0-9]{32}\Z')
            self.assertNotEqual(identifier, presets.CUSTOM)

    def test_earlier_presets_are_unchanged(self):
        """Saved configurations are recognised by these exact filters."""
        self.assertEqual({p['id']: (p['mains'], p['sub']) for p in presets.PRESETS if p['id'] != SOFT}, {
            'flat': ([], []),
            WARM: ([{'freq': 1000, 'q': .5, 'gain': -3}], []),
            NIGHT: ([{'freq': 60, 'q': .7, 'gain': -6}, {'freq': 120, 'q': .7, 'gain': -3}],
                    [{'freq': 35, 'q': .7, 'gain': -9}, {'freq': 70, 'q': .7, 'gain': -6}]),
            VOCAL: ([{'freq': 250, 'q': .9, 'gain': -3}, {'freq': 120, 'q': .7, 'gain': -2}],
                    [{'freq': 80, 'q': .7, 'gain': -3}])})

    def test_the_self_check_covers_every_layout_and_the_round_trip(self):
        self.assertEqual([spec['layout'] for spec in presets.CHECK_SPECS], ['stereo', 'powered-sub-2.1', '2.2', 'bi-amp'])
        kept = presets.PRESETS
        self.addCleanup(setattr, presets, 'PRESETS', kept)
        presets.PRESETS = (*kept, {**presets.get(SOFT), 'id': 'twin'})  # the same filters under a second id
        with self.assertRaisesRegex(ValueError, '^twin: stereo: identified as ' + SOFT):
            presets._self_check()
        presets.PRESETS = kept
        for base in presets.CHECK_SPECS:
            with self.subTest(layout=base['layout']), \
                    mock.patch.object(presets, 'CHECK_SPECS', ({**base, 'headroom_db': 0},)), \
                    self.assertRaisesRegex(ValueError, f"^flat: {base['layout']}: "):
                presets._self_check()

    def test_the_self_check_names_a_bad_preset(self):
        kept = presets.PRESETS
        self.addCleanup(setattr, presets, 'PRESETS', kept)
        for name, eq in (('mains', dict(CUT, gain=1)), ('sub', dict(CUT, freq=301)), ('mains', dict(CUT, q=.1))):
            presets.PRESETS = ({'id': 'bad', 'name': 'Bad', 'summary': '', 'mains': [], 'sub': [], name: [eq]},)
            with self.assertRaisesRegex(ValueError, '^bad: '):
                presets._self_check()
        presets.PRESETS = (kept[0], kept[0])
        with self.assertRaisesRegex(ValueError, 'unique'):
            presets._self_check()

    def test_public_copies(self):
        listed = presets.list_public()
        json.dumps(listed, allow_nan=False)
        self.assertEqual(set(listed[1]), {'id', 'name', 'summary', 'filters'})
        listed[1]['filters']['mains'][0]['gain'] = 9
        self.assertEqual(presets.get(WARM)['mains'][0]['gain'], -3)
        self.assertIsNone(presets.get('loud'))


class Conversion(unittest.TestCase):
    def test_only_the_correction_changes(self):
        for layout, base in LAYOUTS.items():
            for start in (base, measured(base)):
                for preset in presets.PRESETS:
                    with self.subTest(layout=layout, preset=preset['id'], corrected='correction' in start):
                        before = copy.deepcopy(start)
                        spec, notes = presets.apply(preset, start)
                        self.assertEqual(start, before)  # the argument is not modified
                        self.assertEqual(rest(spec), rest(start))
                        self.assertEqual(audio_config.validate_spec(spec), spec)
                        audio_config.compile_graph(spec, '/dev/null')
                        skipped = bool(preset['sub']) and layout not in WITH_SUB
                        self.assertEqual(['no subwoofer is routed' in note for note in notes], [True] * skipped)

    def test_the_filters_reach_the_right_speakers(self):
        night = presets.get(NIGHT)
        mains, sub = night['mains'], night['sub']
        for layout, expected in {
                '2.0': {'left': mains, 'right': mains, 'sub': []}, '2.1': {'left': mains, 'right': mains, 'sub': sub},
                '2.0 roles': {'main_left': mains, 'main_right': mains},
                '2.1 roles': {'main_left': mains, 'main_right': mains, 'sub_1': sub},
                '2.2': {'main_left': mains, 'main_right': mains, 'sub_1': sub, 'sub_2': sub},
                'bi-amp': dict.fromkeys(BIAMP['outputs'], mains)}.items():
            with self.subTest(layout=layout):
                self.assertEqual(presets.apply(night, LAYOUTS[layout])[0]['correction'], expected)

    def test_soft_treble_is_one_high_shelf_on_every_main_speaker(self):
        soft, shelf = presets.get(SOFT), {'type': 'Highshelf', 'freq': 4000, 'q': .7, 'gain': -3}
        self.assertEqual((soft['mains'], soft['sub']), ([shelf], []))
        for layout, base in LAYOUTS.items():
            with self.subTest(layout=layout):
                spec, notes = presets.apply(soft, base)
                self.assertEqual((notes, presets.identify(spec)), ([], SOFT))
                self.assertEqual({name for name, filters in spec['correction'].items() if filters},
                                 {'left', 'right'} if 'outputs' not in base else
                                 {role for role in base['outputs'] if not role.startswith('sub_')})
                compiled = [f['parameters'] for name, f in audio_config.compile_graph(spec, '/dev/null')['filters'].items()
                            if '_correction_' in name]
                self.assertEqual(compiled, [shelf] * (4 if layout == 'bi-amp' else 2))

    def test_an_incompatible_configuration_is_refused(self):
        with self.assertRaises(presets.PresetIncompatible) as caught:
            presets.apply(presets.get(WARM), BIAMP, {'tweeter_highpass_hz': 3000})
        self.assertIn('2500', caught.exception.problems[0])
        self.assertEqual(presets.apply(presets.get('flat'), measured(BIAMP), {'tweeter_highpass_hz': 3000})[0], BIAMP)

    def test_identify_round_trips(self):
        for layout, base in LAYOUTS.items():
            for start in (base, measured(base)):
                for preset in presets.PRESETS:
                    with self.subTest(layout=layout, preset=preset['id']):
                        self.assertEqual(presets.identify(presets.apply(preset, start)[0]), preset['id'])
            self.assertEqual(presets.identify(base), 'flat')
            self.assertEqual(presets.identify(measured(base)), 'custom')

    def test_identify_needs_the_whole_correction_and_survives_nonsense(self):
        self.assertEqual(presets.identify({**STEREO, 'correction': {'left': [], 'right': [], 'sub': []}}), 'flat')
        spec = presets.apply(presets.get(NIGHT), SUB)[0]
        spec['correction']['sub'] = []
        self.assertEqual(presets.identify(spec), 'custom')
        for value in ({}, {'layout': 'x'}, None):
            self.assertEqual(presets.identify(value), 'custom')


class Worker:
    """Application.execute for these tools: one accepted and one previous configuration."""

    def __init__(self, configuration):
        self.calls, self.proposal, self.profiles, self.extra = [], None, {}, {}
        self.state = {'revision': 0, 'configuration': configuration, 'previous': None}

    def __call__(self, operation, args):
        self.calls.append(operation)
        return {'ok': True, 'result': copy.deepcopy(getattr(self, operation.replace('.', '_'))(args)), 'error': None}

    def audio_config_get(self, _):
        return {**self.state, 'trial': None, 'protection': None, 'binding': {'kind': 'hardware'},
                'tuning_policy_status': 'absent', **self.extra}

    def audio_config_propose(self, args):
        self.proposal = audio_config.validate_spec(args['configuration'])
        return {'proposal_id': 'a' * 64, 'diff': {}}

    def audio_config_validate(self, _):
        return {}

    def audio_config_apply_direct(self, _):
        self.state = {'revision': self.state['revision'] + 1, 'configuration': self.proposal,
                      'previous': self.state['configuration']}
        return self.state

    def profiles_list(self, _):
        return [{'id': key, 'profile': value} for key, value in self.profiles.items()]

    def profiles_get(self, args):
        return {'id': args['id'], 'profile': self.profiles[args['id']], **self.extra}


class Tools(unittest.TestCase):
    def setUp(self):
        self.worker = Worker(copy.deepcopy(SUB))
        self.bridge = ControlBridge(self.worker, environ={})

    def ok(self, tool, **args):
        reply = self.bridge.call(tool, args)
        self.assertTrue(reply['ok'], reply)
        json.dumps(reply, allow_nan=False)
        return reply['result']

    def refused(self, code, tool, **args):
        reply = self.bridge.call(tool, args)
        self.assertFalse(reply['ok'], reply)
        self.assertEqual(reply['error']['code'], code)
        return reply['error']

    def tone(self):
        status, compared = self.ok('dsp_status')['tone'], self.ok('audio_ab_compare', action='status')['tone']
        self.assertEqual(status, compared)
        return tuple(status[key] for key in ('active', 'previous', 'tone_only'))

    def test_the_list_has_builtin_and_saved_presets(self):
        self.worker.profiles['b' * 32] = {**copy.deepcopy(PROFILE), 'name': 'Mine'}
        listed = self.ok('audio_preset_list')['presets']
        self.assertEqual([(p['id'], p['kind']) for p in listed],
                         [(p['id'], 'builtin') for p in presets.PRESETS] + [('b' * 32, 'saved')])
        for preset in listed[:-1]:
            self.assertEqual(set(preset), {'id', 'name', 'kind', 'summary', 'filters'})
            self.assertEqual(set(preset['filters']), {'mains', 'sub'})
        self.assertEqual(listed[-1], {'id': 'b' * 32, 'name': 'Mine', 'kind': 'saved', 'verified_acoustically': False})

    def test_apply_compare_and_swap(self):
        self.assertEqual(self.tone(), ('flat', None, False))
        result = self.ok('audio_preset_apply', preset=WARM)
        self.assertEqual((result['changed'], result['preset'], result['notes'], result['playback_stopped']),
                         (True, WARM, [], True))
        self.assertEqual(rest(self.worker.state['configuration']), SUB)
        self.assertEqual(self.tone(), (WARM, 'flat', True))
        self.assertIs(self.ok('audio_preset_apply', preset=WARM)['changed'], False)
        self.ok('audio_preset_apply', preset=NIGHT)
        self.assertEqual(self.tone(), (NIGHT, WARM, True))
        self.ok('audio_ab_compare', action='swap')
        self.assertEqual(self.tone(), (WARM, NIGHT, True))
        self.ok('audio_preset_apply', preset='flat')
        self.assertEqual(self.worker.state['configuration'], SUB)
        self.assertFalse([name for name in self.worker.calls if 'play' in name])  # playback is never resumed

    def test_a_measured_correction_is_custom_and_one_swap_away(self):
        self.ok('dsp_eq_set', channel='mains', filters=[CUT])
        own = copy.deepcopy(self.worker.state['configuration'])
        self.ok('audio_preset_apply', preset=VOCAL)
        self.assertEqual(self.tone(), (VOCAL, 'custom', True))
        self.ok('audio_ab_compare', action='swap')
        self.assertEqual(self.worker.state['configuration'], own)

    def test_any_other_difference_is_not_tone_only(self):
        self.ok('audio_sub_trim_set', trim_db=-6)
        self.assertEqual(self.tone(), ('flat', 'flat', False))
        self.worker.state['previous'] = {**measured(SUB), 'headroom_db': -12}
        self.assertEqual(self.tone(), ('flat', 'custom', False))

    def test_an_empty_correction_is_no_difference(self):
        self.worker.state['previous'] = {**SUB, 'correction': {'left': [], 'right': [], 'sub': []}}
        self.assertEqual(self.tone(), ('flat', 'flat', False))

    def test_an_unreadable_previous_configuration_or_null_correction_does_not_raise(self):
        for previous in ('text', ['list'], 7):
            self.worker.state['previous'] = previous
            tone = self.ok('dsp_status')['tone']
            self.assertEqual(tone, {'active': 'flat', 'previous': None, 'tone_only': False})
        for base in (SUB, ROLES_21):
            self.worker.state['configuration'] = copy.deepcopy(base)
            self.worker.state['previous'] = {**base, 'correction': None}
            self.assertEqual(self.tone(), ('flat', 'custom', False))
            self.worker.state.update(configuration={**base, 'correction': None}, previous=measured(base))
            self.assertEqual(self.tone(), ('custom', 'custom', True))

    def test_a_stereo_system_gets_a_note(self):
        self.worker.state['configuration'] = dict(STEREO)
        notes = self.ok('audio_preset_apply', preset=NIGHT)['notes']
        self.assertEqual(len(notes), 1)
        self.assertIn('no subwoofer is routed', notes[0])
        self.assertEqual(self.tone(), (NIGHT, 'flat', True))

    def test_refusals(self):
        for unknown in ('loud', 'builtin:loud', 'custom'):
            self.refused('unknown_preset', 'audio_preset_apply', preset=unknown)
        self.worker.profiles['b' * 32] = copy.deepcopy(PROFILE)
        self.worker.extra = {'candidate_stale': True}
        self.refused('preset_stale', 'audio_preset_apply', preset='b' * 32)
        self.worker.state['configuration'] = copy.deepcopy(BIAMP)
        self.worker.extra = {'protection': {'tweeter_highpass_hz': 3000}}
        error = self.refused('preset_not_supported', 'audio_preset_apply', preset=WARM)
        self.assertEqual(len(error['details']['problems']), 1)
        self.worker.extra = {'trial': {'seconds_remaining': 5}}
        self.refused('trial_pending', 'audio_preset_apply', preset=WARM)
        self.assertEqual(self.worker.state['revision'], 0)

    def test_a_saved_profile_still_applies(self):
        self.worker.profiles['b' * 32] = copy.deepcopy(PROFILE)
        result = self.ok('audio_preset_apply', preset='b' * 32)
        self.assertEqual((result['changed'], result['preset']), (True, 'b' * 32))
        self.assertIs(self.tone()[2], False)


if __name__ == '__main__':
    unittest.main()
