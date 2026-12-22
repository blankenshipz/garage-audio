"""Graph compiler: sub on output 5, split crossover, alignment, protection and cut-only limits.

Pure compile/validation coverage, no device. The render class runs ``camilladsp --check``
only where the pinned binary exists (the worker image), or where GARAGE_AUDIO_TEST_CAMILLADSP
names a local copy of it.
"""
import array
import copy
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from garage_audio import audio_config, audio_public, audio_tuning
from garage_audio.audio_config import (COMPILER, DEFAULT, DEFAULT_PROTECTION, EQ_LIMITS, EQ_SPEC, SPEC,
                                       Configurations, compile_graph, default_configuration, validate_spec)
from garage_audio.audio_container import MAX_PLAY, Worker, line_graph
from garage_audio.audio_device import LIMITER, SUB_OUTPUTS, hardware_graph, with_limiter

ROOT = Path(__file__).resolve().parents[1]
ALSA = 'hw:CARD=UMC1820,DEV=0'
SUB = dict(DEFAULT, layout='powered-sub-2.1', sub=5)
CUT = {'freq': 60, 'q': 4, 'gain': -12}
BINARY = Path(os.environ.get('GARAGE_AUDIO_TEST_CAMILLADSP', '/opt/garage-audio/dsp/camilladsp'))


def full():
    return dict(SUB, crossover={'mains_highpass_hz': 90, 'sub_lowpass_hz': 70},
                sub_alignment={'trim_db': -3.5, 'delay_ms': 2.5, 'invert': True}, mains_delay_ms=1.25,
                correction={'left': [dict(CUT, freq=120)], 'right': [], 'sub': [CUT] * EQ_LIMITS['max_filters']})


def chain(graph, channel):
    """Filter names applied to one output channel after the route mixer, in pipeline order."""
    names, routed = [], False
    for step in graph['pipeline']:
        if step['type'] == 'Mixer':
            routed = step['name'] == 'route' or routed
        elif routed and channel in step['channels']:
            names += step['names']
    return names


class LimitsTests(unittest.TestCase):
    def test_one_limits_table_drives_schema_and_validation(self):
        self.assertEqual(EQ_LIMITS, {'max_filters': 6, 'gain': (-12, 0), 'q': (.5, 10), 'freq': (20, 1000),
                                     'sub_freq_max': 300})
        self.assertEqual(EQ_LIMITS['gain'][1], 0)  # no boost can be expressed
        for key in ('freq', 'q', 'gain'):
            self.assertEqual((EQ_SPEC['properties'][key]['minimum'], EQ_SPEC['properties'][key]['maximum']),
                             EQ_LIMITS[key])
        correction = SPEC['properties']['correction']['properties']
        for channel in ('left', 'right', 'sub'):
            self.assertEqual(correction[channel]['maxItems'], 6)
        self.assertEqual(correction['sub']['items']['properties']['freq']['maximum'], 300)
        self.assertEqual(correction['left']['items']['properties']['freq']['maximum'], 1000)
        self.assertEqual(COMPILER, 'layout-cut-peq-v3')
        self.assertEqual(MAX_PLAY, 4 * 3600)

    def test_limits_edges(self):
        def spec(channel='left', count=1, **change):
            value = dict(SUB, correction={'left': [], 'right': [], 'sub': []})
            value['correction'][channel] = [dict(CUT, **change) for _ in range(count)]
            return value
        for good in (spec(gain=0), spec(gain=-12), spec(count=6), spec('sub', freq=300), spec(freq=1000), spec(q=.5)):
            validate_spec(good)
        for name, bad in (('boost', spec(gain=.1)), ('tiny boost', spec(gain=1e-9)), ('deep cut', spec(gain=-12.1)),
                          ('seven filters', spec(count=7)), ('sub 400 Hz', spec('sub', freq=400)),
                          ('bool gain', spec(gain=False)), ('nan', spec(gain=float('nan'))),
                          ('string', spec(gain='-3')), ('q', spec(q=10.5)), ('freq', spec(freq=19))):
            with self.subTest(name), self.assertRaises(ValueError):
                validate_spec(bad)

    def test_web_limits_match(self):
        text = (ROOT / 'web/audio-config.js').read_text()
        found = re.search(r'export const EQ_LIMITS=\{max_filters:(\d+),gain:\[(-?[\d.]+),(-?[\d.]+)\],'
                          r'q:\[([\d.]+),([\d.]+)\],freq:\[([\d.]+),([\d.]+)\],sub_freq_max:(\d+)\};', text)
        self.assertIsNotNone(found, 'web/audio-config.js EQ_LIMITS literal changed shape')
        values = [float(v) for v in found.groups()]
        self.assertEqual(values, [EQ_LIMITS['max_filters'], *EQ_LIMITS['gain'], *EQ_LIMITS['q'],
                                  *EQ_LIMITS['freq'], EQ_LIMITS['sub_freq_max']])

    def test_web_refusal_codes_exist(self):
        # The dashboard explains worker refusals by code; a code the dashboard service never sends is dead text.
        from garage_audio import audio_public
        text = (ROOT / 'web/audio-config.js').read_text()
        block = re.search(r'export const REFUSALS=\{(.*?)\};', text, re.S)
        self.assertIsNotNone(block, 'web/audio-config.js REFUSALS literal changed shape')
        codes = set(re.findall(r'^  ([a-z_]+):', block.group(1), re.M))
        self.assertIn('approval_required', codes)
        self.assertLessEqual(codes, set(audio_public.REJECTION_REASONS.values()))

    def test_new_keys_bounds_and_sub_requirement(self):
        validate_spec(full())
        for key, value in (('crossover', {'mains_highpass_hz': 80, 'sub_lowpass_hz': 80}),
                           ('sub_alignment', {'trim_db': 0, 'delay_ms': 0, 'invert': False}),
                           ('mains_delay_ms', 0)):
            with self.subTest(stereo=key), self.assertRaises(ValueError):
                validate_spec(dict(DEFAULT, **{key: value}))
            validate_spec(dict(SUB, **{key: value}))
        bad = [('crossover', {'mains_highpass_hz': 39, 'sub_lowpass_hz': 80}),
               ('crossover', {'mains_highpass_hz': 161, 'sub_lowpass_hz': 80}),
               ('crossover', {'mains_highpass_hz': 80, 'sub_lowpass_hz': 201}),
               ('crossover', {'mains_highpass_hz': 80}),
               ('crossover', {'mains_highpass_hz': 80, 'sub_lowpass_hz': 80, 'order': 8}),
               ('crossover', {'mains_highpass_hz': True, 'sub_lowpass_hz': 80}),
               ('sub_alignment', {'trim_db': .1, 'delay_ms': 0, 'invert': False}),
               ('sub_alignment', {'trim_db': -24.1, 'delay_ms': 0, 'invert': False}),
               ('sub_alignment', {'trim_db': 0, 'delay_ms': 20.1, 'invert': False}),
               ('sub_alignment', {'trim_db': 0, 'delay_ms': -1, 'invert': False}),
               ('sub_alignment', {'trim_db': 0, 'delay_ms': 0, 'invert': 1}),
               ('sub_alignment', {'trim_db': 0, 'delay_ms': 0}),
               ('sub_alignment', {'trim_db': 0, 'delay_ms': 0, 'invert': False, 'mute': False}),
               ('mains_delay_ms', 20.5), ('mains_delay_ms', -.1), ('mains_delay_ms', float('inf')),
               ('mains_delay_ms', None), ('gain_db', 3)]
        for key, value in bad:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                validate_spec(dict(SUB, **{key: value}))
        self.assertEqual(set(SPEC['properties']) - set(DEFAULT),
                         {'correction', 'crossover', 'sub_alignment', 'mains_delay_ms'})
        self.assertEqual(SPEC['required'], list(DEFAULT))


class CompileTests(unittest.TestCase):
    def test_stereo_default_has_limiter_on_outputs_3_4_only(self):
        graph = compile_graph(DEFAULT, '/unused.f32')
        self.assertEqual([row['dest'] for row in graph['mixers']['route']['mapping']], [2, 3])
        self.assertEqual(graph['pipeline'][-1], {'type': 'Filter', 'channels': [2, 3], 'names': [LIMITER]})
        self.assertEqual(graph['filters'][LIMITER], {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False}})
        self.assertEqual(set(graph['filters']), {'headroom', LIMITER})  # no high-pass of any kind
        self.assertEqual(chain(graph, 2), [LIMITER])
        self.assertEqual(chain(graph, 4), [])

    def test_sub_layout_order_and_values(self):
        graph = compile_graph(SUB, '/unused.f32')
        self.assertEqual([row['dest'] for row in graph['mixers']['route']['mapping']], [2, 3, 4])
        self.assertEqual(chain(graph, 2), ['hp', 'hp', LIMITER])
        self.assertEqual(chain(graph, 3), ['hp', 'hp', LIMITER])
        self.assertEqual(chain(graph, 4), ['lp', 'lp', 'protect_sub_hp', LIMITER])
        self.assertEqual(graph['filters']['hp']['parameters'], {'type': 'Highpass', 'freq': 80, 'q': math.sqrt(.5)})
        self.assertEqual(graph['filters']['lp']['parameters'], {'type': 'Lowpass', 'freq': 80, 'q': math.sqrt(.5)})
        self.assertEqual(graph['filters']['protect_sub_hp']['parameters'],
                         {'type': 'Highpass', 'freq': 20.0, 'q': math.sqrt(.5)})
        self.assertEqual(graph['pipeline'][-1]['channels'], [2, 3, 4])
        self.assertEqual(graph['pipeline'][:2], line_graph('/unused.f32')['pipeline'])  # headroom, then route

    def test_split_crossover_alignment_correction_and_policy_protection(self):
        protection = {'limiter_db': -3.0, 'soft_clip': True, 'mains_highpass_hz': 60, 'sub_highpass_hz': 25}
        graph = compile_graph(full(), '/unused.f32', protection)
        filters = graph['filters']
        self.assertEqual(chain(graph, 2), ['hp', 'hp', 'protect_main_hp', 'mains_delay', 'left_correction_0', LIMITER])
        self.assertEqual(chain(graph, 3), ['hp', 'hp', 'protect_main_hp', 'mains_delay', LIMITER])
        self.assertEqual(chain(graph, 4), ['lp', 'lp', 'protect_sub_hp', 'sub_trim', 'sub_delay',
                                           *[f'sub_correction_{i}' for i in range(6)], LIMITER])
        self.assertEqual((filters['hp']['parameters']['freq'], filters['lp']['parameters']['freq']), (90, 70))
        self.assertEqual((filters['protect_main_hp']['parameters']['freq'],
                          filters['protect_sub_hp']['parameters']['freq']), (60, 25))
        self.assertEqual(filters['sub_trim'], {'type': 'Gain', 'parameters': {'gain': -3.5, 'inverted': True, 'scale': 'dB'}})
        self.assertEqual(filters['sub_delay'], {'type': 'Delay', 'parameters': {'delay': 2.5, 'unit': 'ms', 'subsample': False}})
        self.assertEqual(filters['mains_delay']['parameters'], {'delay': 1.25, 'unit': 'ms', 'subsample': False})
        self.assertEqual(filters[LIMITER]['parameters'], {'clip_limit': -3.0, 'soft_clip': True})
        self.assertEqual(filters['sub_correction_5']['parameters'], {'type': 'Peaking', **CUT})
        # Nothing in the compiled graph can add level: every gain-bearing parameter is <= 0.
        for name, item in filters.items():
            if 'gain' in item['parameters']:
                self.assertLessEqual(item['parameters']['gain'], 0, name)
        for row in graph['mixers']['route']['mapping']:
            for source in row['sources']:
                self.assertLessEqual(source['gain'], 0)
        json.dumps(graph, allow_nan=False)

    def test_zero_delay_and_null_protection_emit_no_filter(self):
        spec = dict(SUB, sub_alignment={'trim_db': 0, 'delay_ms': 0, 'invert': False}, mains_delay_ms=0)
        graph = compile_graph(spec, '/unused.f32', dict(DEFAULT_PROTECTION, sub_highpass_hz=None))
        self.assertEqual(chain(graph, 4), ['lp', 'lp', 'sub_trim', LIMITER])
        self.assertEqual(chain(graph, 2), ['hp', 'hp', LIMITER])
        # A mains protective high-pass also applies to a stereo layout.
        stereo = compile_graph(DEFAULT, '/unused.f32', dict(DEFAULT_PROTECTION, mains_highpass_hz=45))
        self.assertEqual(chain(stereo, 3), ['protect_main_hp', LIMITER])

    def test_protection_cannot_be_disabled_or_malformed(self):
        self.assertEqual(DEFAULT_PROTECTION, audio_tuning.default_tuning()['protection'])
        for change in ({'limiter_db': None}, {'limiter_db': 0}, {'limiter_db': 0.5}, {'limiter_db': -13},
                       {'limiter_db': True}, {'soft_clip': 0}, {'mains_highpass_hz': 10}, {'mains_highpass_hz': 200},
                       {'sub_highpass_hz': 80}, {'sub_highpass_hz': float('nan')}, {'bypass': True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                compile_graph(SUB, '/unused.f32', dict(DEFAULT_PROTECTION, **change))
        with self.assertRaises(ValueError):
            compile_graph(SUB, '/unused.f32', {'limiter_db': -1.0})
        with self.assertRaises(ValueError):
            compile_graph(SUB, '/unused.f32', None)

    def test_default_protection_is_not_mutated(self):
        before = copy.deepcopy(DEFAULT_PROTECTION)
        compile_graph(full(), '/unused.f32')
        self.assertEqual(DEFAULT_PROTECTION, before)


class HardwareGraphTests(unittest.TestCase):
    def test_compiled_graphs_pass(self):
        self.assertEqual(hardware_graph(compile_graph(DEFAULT, '/unused'), ALSA)['pipeline'][-1]['names'], [LIMITER])
        graph = hardware_graph(compile_graph(full(), '/unused'), ALSA, SUB_OUTPUTS)
        self.assertEqual(graph['pipeline'][-1], {'type': 'Filter', 'channels': [2, 3, 4], 'names': [LIMITER]})
        hardware_graph(with_limiter(line_graph('/unused')), ALSA)

    def test_missing_or_weakened_limiter_is_refused(self):
        def removed(graph):
            graph['pipeline'].pop(); del graph['filters'][LIMITER]
        def step_only_removed(graph): graph['pipeline'].pop()
        def not_last(graph):
            graph['filters']['late'] = {'type': 'Gain', 'parameters': {'gain': 0}}
            graph['pipeline'].append({'type': 'Filter', 'channels': [4], 'names': ['late']})
        def mixer_after(graph): graph['pipeline'].append({'type': 'Mixer', 'name': 'route'})
        def one_output_uncovered(graph): graph['pipeline'][-1]['channels'] = [2, 3]
        def bypassed(graph): graph['pipeline'][-1]['bypassed'] = True
        def earlier_step_bypassed(graph): graph['pipeline'][2]['bypassed'] = True
        def wrong_type(graph): graph['filters'][LIMITER] = {'type': 'Gain', 'parameters': {'gain': 0}}
        def too_high(graph): graph['filters'][LIMITER]['parameters']['clip_limit'] = 0
        def far_too_high(graph): graph['filters'][LIMITER]['parameters']['clip_limit'] = 20
        def not_a_number(graph): graph['filters'][LIMITER]['parameters']['clip_limit'] = None
        def extra_parameter(graph): graph['filters'][LIMITER]['parameters']['mute'] = True
        def followed_by_filter_in_same_step(graph): graph['pipeline'][-1]['names'].append('hp')
        def referenced_twice(graph): graph['pipeline'].insert(2, {'type': 'Filter', 'channels': [2], 'names': [LIMITER]})
        for change in (removed, step_only_removed, not_last, mixer_after, one_output_uncovered, bypassed,
                       earlier_step_bypassed, wrong_type, too_high, far_too_high, not_a_number, extra_parameter,
                       followed_by_filter_in_same_step, referenced_twice):
            graph = compile_graph(SUB, '/unused')
            change(graph)
            with self.subTest(change.__name__), self.assertRaisesRegex(PermissionError, 'speaker protection missing'):
                hardware_graph(graph, ALSA, SUB_OUTPUTS)
        with self.assertRaisesRegex(PermissionError, 'speaker protection missing'):
            hardware_graph(line_graph('/unused'), ALSA)

    def test_with_limiter_has_no_off(self):
        for level in (None, 0, -.05, -12.5, True, '−1'):
            with self.subTest(level=level), self.assertRaises(ValueError):
                with_limiter(line_graph('/unused'), level)
        with self.assertRaises(ValueError):
            with_limiter(line_graph('/unused'), -1.0, soft_clip=None)

    def test_route_and_headroom_checks_are_kept(self):
        with self.assertRaisesRegex(PermissionError, 'output map'):
            hardware_graph(compile_graph(SUB, '/unused'), ALSA)
        graph = compile_graph(DEFAULT, '/unused')
        graph['filters']['headroom']['parameters']['gain'] = -5
        with self.assertRaisesRegex(ValueError, 'headroom'):
            hardware_graph(graph, ALSA)


class StateAndStatusTests(unittest.TestCase):
    def test_saved_v1_state_without_new_keys_loads(self):
        with tempfile.TemporaryDirectory() as root:
            worker = Worker(root, Path(root) / 'evidence')
            try:
                binding = worker.configurations.binding
                self.assertEqual(binding, {'revision': 'file-12-v1', 'kind': 'file', 'wiring': 'declared-virtual'})
                old = dict(SUB, correction={'left': [{'freq': 80, 'q': 2, 'gain': -6}], 'right': [], 'sub': []})
                for configuration in (dict(DEFAULT), old):
                    saved = {'revision': 3, 'configuration': configuration, 'previous': dict(DEFAULT),
                             'binding': binding, 'proposal_id': 'a' * 64}
                    (worker.evidence / 'accepted-configuration.json').write_text(json.dumps(saved))
                    loaded = Configurations(worker)
                    self.assertEqual(loaded.state, saved)
                    self.assertEqual(loaded.get()['compiler_revision'], 'layout-cut-peq-v3')
                    self.assertEqual(compile_graph(loaded.state['configuration'], '/unused')['pipeline'][-1]['names'], [LIMITER])
            finally:
                worker.closed.set(); worker.halt('test_exit')

    def test_hardware_binding_string_unchanged(self):
        with tempfile.TemporaryDirectory() as root:
            worker = Worker(root, Path(root) / 'evidence')
            try:
                worker.mode = 'hardware'
                self.assertEqual(Configurations(worker).binding,
                                 {'revision': 'hardware-unverified-v1', 'kind': 'hardware', 'wiring': 'unverified'})
            finally:
                worker.closed.set(); worker.halt('test_exit')

    def test_default_configuration_follows_policy_outputs(self):
        self.assertEqual(default_configuration([3, 4, 5]), SUB)
        policy = json.loads((ROOT / 'config/audio-device-policy.example.json').read_text())
        self.assertEqual(policy['outputs'], [3, 4, 5])
        self.assertEqual(policy['identity']['serial'], '<SERIAL>')
        pinned = json.loads((ROOT / 'config/audio-device-policy.json').read_text())
        self.assertEqual(pinned['outputs'], [3, 4])

    def test_status_accepts_any_hardware_headroom_in_range(self):
        base = {'state': 'off', 'device_mode': 'hardware', 'device_open': False, 'physical_verified': False,
                'outputs': [3, 4, 5]}
        for headroom in (-6, -9, -12.5, -60):
            self.assertEqual(audio_public._status(dict(base, headroom_db=headroom))['headroom_db'], headroom)
        for headroom in (-5.9, 0, -60.1, True, '-6', float('nan')):
            with self.subTest(headroom=headroom), self.assertRaises(ValueError):
                audio_public._status(dict(base, headroom_db=headroom))


class WorkerPolicyTests(unittest.TestCase):
    """start_owned seam only: the device lease is patched, nothing is opened or played."""

    def worker(self, root, outputs=(3, 4, 5)):
        worker = Worker(root, Path(root) / 'evidence')
        worker.mode, worker.outputs = 'hardware', list(outputs)
        worker.configurations = Configurations(worker)
        worker.tuning_policy = Path(root) / 'tuning' / 'tuning.json'
        self.addCleanup(lambda: (worker.closed.set(), worker.halt('test_exit')))
        return worker

    def start(self, worker):
        """Runs start_owned up to the (patched) device lease; returns the admitted graph or the error."""
        seen = {}
        def admit(graph, alsa, outputs, policy=None):
            seen['graph'] = copy.deepcopy(hardware_graph(graph, alsa, outputs, policy=policy))
            return seen['graph']
        with patch.object(worker, 'network_valid', return_value=True), \
             patch('garage_audio.audio_device.hardware_graph', side_effect=admit), \
             patch('garage_audio.audio_device.DeviceLease', side_effect=RuntimeError('stop before device')) as lease:
            try:
                worker.start_owned(None)
            except RuntimeError as error:
                self.assertEqual(str(error), 'stop before device')
            except PermissionError as error:
                lease.assert_not_called()
                return error
        return seen['graph']

    def test_absent_policy_uses_default_protection(self):
        with tempfile.TemporaryDirectory() as root:
            worker = self.worker(root)
            self.assertEqual(Path(Worker(root, Path(root) / 'e2').tuning_policy), audio_tuning.TUNING_POLICY)
            graph = self.start(worker)
            self.assertEqual(chain(graph, 4), ['lp', 'lp', 'protect_sub_hp', LIMITER])
            self.assertEqual(graph['filters'][LIMITER]['parameters'], {'clip_limit': -1.0, 'soft_clip': False})
            self.assertEqual(graph['devices']['playback']['type'], 'Alsa')

    def test_owner_policy_protection_reaches_the_graph_and_is_reread(self):
        with tempfile.TemporaryDirectory() as root:
            worker = self.worker(root)
            policy = dict(audio_tuning.default_tuning(), status='present')
            policy['protection'] = {'limiter_db': -4.0, 'soft_clip': False, 'mains_highpass_hz': 70.0, 'sub_highpass_hz': 30.0}
            with patch('garage_audio.audio_tuning.load_tuning', return_value=policy) as load:
                graph = self.start(worker)
                load.assert_called_once_with(worker.tuning_policy, owner_uid=0)
                self.start(worker)
                self.assertEqual(load.call_count, 2)  # re-read on every start
            self.assertEqual(chain(graph, 2), ['hp', 'hp', 'protect_main_hp', LIMITER])
            self.assertEqual(graph['filters']['protect_main_hp']['parameters']['freq'], 70.0)
            self.assertEqual(graph['filters']['protect_sub_hp']['parameters']['freq'], 30.0)
            self.assertEqual(graph['filters'][LIMITER]['parameters']['clip_limit'], -4.0)

    def test_invalid_policy_refuses_playback(self):
        with tempfile.TemporaryDirectory() as root:
            worker = self.worker(root)
            worker.tuning_policy.parent.mkdir()
            for name, write in (('bad json', lambda p: p.write_text('{')),
                                ('unknown key', lambda p: p.write_text(json.dumps(dict(audio_tuning.default_tuning(), extra=1)))),
                                ('group writable', lambda p: (p.write_text(json.dumps(audio_tuning.default_tuning())), p.chmod(0o664))),
                                ('directory', lambda p: p.mkdir())):
                with self.subTest(name):
                    path = worker.tuning_policy
                    if path.is_dir(): path.rmdir()
                    elif path.exists(): path.unlink()
                    write(path)
                    error = self.start(worker)
                    self.assertIsInstance(error, PermissionError)
                    self.assertEqual(str(error), 'tuning_policy_invalid')
                    self.assertEqual((worker.state, worker.reason), ('off', 'tuning_policy_invalid'))
                    self.assertEqual(worker.children, [])
                    self.assertIsNone(worker.device_lease)
                    # The specific reason survives the event handler's generic start-failure halt.
                    worker.startup_failed = 'tuning_policy_invalid'
                    worker.halt('output_start_failed')
                    self.assertEqual(worker.reason, 'tuning_policy_invalid')
                    self.assertEqual(audio_public._status(worker.status())['reason'], 'tuning_policy_invalid')

    def test_file_mode_ignores_the_policy_file(self):
        with tempfile.TemporaryDirectory() as root:
            worker = Worker(root, Path(root) / 'evidence')
            self.addCleanup(lambda: (worker.closed.set(), worker.halt('test_exit')))
            with patch('garage_audio.audio_tuning.load_tuning', side_effect=AssertionError('not read in FILE mode')), \
                 patch.object(worker, 'network_valid', return_value=True), \
                 patch('garage_audio.audio_container.subprocess.Popen', side_effect=RuntimeError('stop before children')):
                with self.assertRaisesRegex(RuntimeError, 'stop before children'):
                    worker.start_owned(None)
            written = json.loads(next(worker.evidence.glob('*-1.yaml')).read_text())
            self.assertEqual(written['pipeline'][-1], {'type': 'Filter', 'channels': [2, 3], 'names': [LIMITER]})
            self.assertEqual(written['filters'][LIMITER]['parameters'], {'clip_limit': -1.0, 'soft_clip': False})


@unittest.skipUnless(BINARY.exists(), 'pinned CamillaDSP binary required')
class RenderCheckTests(unittest.TestCase):
    def check(self, graph):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'graph.yaml'
            path.write_text(json.dumps(graph, allow_nan=False))  # JSON is a strict YAML subset
            env = dict(os.environ)
            if Path('/opt/garage-audio/dsp/lib').is_dir(): env['LD_LIBRARY_PATH'] = '/opt/garage-audio/dsp/lib'
            result = subprocess.run([str(BINARY), '--check', str(path)], capture_output=True, timeout=20, env=env)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace')[-400:])

    def test_stereo_and_sub_graphs_pass_camilladsp_check(self):
        protection = {'limiter_db': -3.0, 'soft_clip': True, 'mains_highpass_hz': 60, 'sub_highpass_hz': 25}
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / 'out.f32'
            for name, graph in (('stereo', compile_graph(DEFAULT, output)), ('sub', compile_graph(SUB, output)),
                                ('full', compile_graph(full(), output, protection)),
                                ('line+limiter', with_limiter(line_graph(output)))):
                with self.subTest(name):
                    self.check(graph)

    def test_limiter_clamps_an_over_level_render_and_unused_outputs_stay_zero(self):
        # FILE render only (stdin in, 12-channel float file out): +12 dBFS float input is +6 dBFS
        # after headroom and must leave every routed output at or below the -1 dBFS clamp.
        with tempfile.TemporaryDirectory() as root:
            output, config = Path(root) / 'out.f32', Path(root) / 'graph.yaml'
            config.write_text(json.dumps(compile_graph(SUB, output), allow_nan=False))
            frames = 24000
            pcm = array.array('f', [4 * math.sin(2 * math.pi * 1000 * i / 48000) for i in range(frames) for _ in (0, 1)])
            env = dict(os.environ)
            if Path('/opt/garage-audio/dsp/lib').is_dir(): env['LD_LIBRARY_PATH'] = '/opt/garage-audio/dsp/lib'
            result = subprocess.run([str(BINARY), str(config)], input=pcm.tobytes(), capture_output=True, timeout=60, env=env)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace')[-400:])
            rendered = array.array('f'); rendered.frombytes(output.read_bytes())
        self.assertGreater(len(rendered), 12 * 4096)
        peaks = [max(abs(v) for v in rendered[channel::12]) for channel in range(12)]
        limit = 10 ** (-1 / 20)
        for channel in (2, 3):
            self.assertAlmostEqual(peaks[channel], limit, places=4)  # the clamp is what bounds it
        self.assertLessEqual(peaks[4], limit + 1e-6)
        self.assertEqual([peaks[c] for c in range(12) if c not in (2, 3, 4)], [0.0] * 9)

    def test_check_rejects_a_bad_limiter_parameter(self):
        # Proves --check really parses the Limiter block (unknown fields are denied upstream).
        graph = compile_graph(DEFAULT, '/tmp/unused.f32')
        graph['filters'][LIMITER]['parameters']['unknown_field'] = 1
        with self.assertRaises(AssertionError):
            self.check(graph)


if __name__ == '__main__': unittest.main()
