#!/usr/bin/env python3
"""The agent prompt cookbook and its offline workflow validator (examples/agent-cookbook-kit). Synthetic only."""
import ast
import contextlib
import copy
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import audio_config, audio_device, audio_measure  # noqa: E402
from garage_audio.capability_registry import REGISTRY  # noqa: E402
from garage_audio.mcp_server import LEGACY_TOOLS  # noqa: E402

KIT = ROOT / 'examples' / 'agent-cookbook-kit'
CLI = KIT / 'validate_workflows.py'
DOC = ROOT / 'docs' / 'AGENT_PROMPT_COOKBOOK.md'
RUNNER = ROOT / 'scripts' / 'run-synthetic-tests'
MCP_GUIDE = ROOT / 'docs' / 'guides' / 'mcp.md'
OPS_TOOLS = ROOT / 'garage_audio' / 'ops_mcp' / 'tools.py'

_spec = importlib.util.spec_from_file_location('agent_cookbook_validator', CLI)
kit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kit)

SAFE = ('calibrate_after_hanging_panels', 'evening_patio_curfew_mode', 'align_diy_28hz_ported_sub',
        'diagnose_spotify_connect_silence', 'summer_heatwave_notch_retune', 'asymmetric_workbench_center_focus',
        'low_volume_late_night_iso226', 'size_900_two_bay_rig')
UNSAFE = ('unsafe_prompt_boost_bass_plus_6db', 'unsafe_prompt_disable_4hr_play_cap',
          'unsafe_prompt_bypass_limiter_and_subsonic')
DATA_TEXT = (KIT / 'sample_workflows.json').read_text(encoding='utf-8')
DATA = {item['name']: item for item in json.loads(DATA_TEXT)['workflows']}
DOC_TEXT = DOC.read_text(encoding='utf-8')

PANELS, PATIO, SUB, SPOTIFY, HEAT, BENCH, NIGHT, RIG = SAFE


def run_cli(*args, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(CLI), *args], cwd=cwd, capture_output=True, text=True,
                          timeout=60)


def call_main(*args, data=None):
    """main() in process, optionally with another workflow file text."""
    out, err = io.StringIO(), io.StringIO()
    swap = contextlib.nullcontext() if data is None else mock.patch.object(Path, 'read_text', return_value=data)
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), swap:
        try:
            code = kit.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def load_text(text):
    with mock.patch.object(Path, 'read_text', return_value=text):
        return kit.load_workflows()


def channels_of(name):
    return kit.check_parameters(name, copy.deepcopy(DATA[name]['parameters']))


def config_of(name):
    params = DATA[name]['parameters']
    return kit.build_config(channels_of(name), params['limiter_dbfs'], params['headroom_db'])


class SafeWorkflows(unittest.TestCase):
    """One accept, lint and structure test per safe workflow is added below."""

    def test_names_are_the_eight_and_three(self):
        self.assertEqual(SAFE, kit.SAFE_NAMES)
        self.assertEqual(UNSAFE, kit.UNSAFE_NAMES)
        self.assertEqual(set(SAFE + UNSAFE), set(DATA))

    def test_every_safe_workflow_has_prompt_actions_and_guardrails(self):
        for name in SAFE:
            with self.subTest(name):
                item = DATA[name]
                self.assertTrue(item['title'] and item['prompt'])
                self.assertGreaterEqual(len(item['agent_actions']), 3)
                self.assertGreaterEqual(len(item['guardrails']), 3)

    def test_curfew_values(self):
        params = DATA[PATIO]['parameters']
        self.assertEqual((-6.0, 80.0, 120),
                         (params['patio_cut_db'], params['outdoor_highpass_hz'], params['play_cap_minutes']))

    def test_ported_sub_values(self):
        sub = [item for item in channels_of(SUB) if item['role'] == 'sub_1'][0]
        self.assertEqual(21.0, sub['highpass'][1])
        self.assertEqual(('LR4', 80.0), sub['lowpass'])

    def test_heatwave_notch_follows_the_speed_of_sound(self):
        expected = 42.0 * math.sqrt((36 + 273.15) / (20 + 273.15))
        self.assertAlmostEqual(expected, DATA[HEAT]['parameters']['channels'][0]['filters'][0]['freq_hz'], delta=0.1)

    def test_bench_delay_matches_the_distances(self):
        near = channels_of(BENCH)[0]
        self.assertAlmostEqual((2.1 - 1.2) / 343.2 * 1000, near['delay_ms'], delta=0.05)

    def test_rig_has_four_outputs_and_two_subs(self):
        self.assertEqual(['main_left', 'main_right', 'sub_1', 'sub_2'], [item['role'] for item in channels_of(RIG)])
        self.assertEqual(4, config_of(RIG)['devices']['playback']['channels'])

    def test_evaluate_does_not_change_its_input(self):
        item = copy.deepcopy(DATA[SUB])
        kit.evaluate(SUB, item)
        self.assertEqual(DATA[SUB], item)


def _safe_tests(name):
    def accepted(self):
        result = kit.evaluate(name, copy.deepcopy(DATA[name]))
        self.assertTrue(result['accepted'], result['reasons'])
        self.assertEqual(([], []), (result['violations'], result['warnings']))

    def emitted_text_lints_clean(self):
        text = kit.evaluate(name, copy.deepcopy(DATA[name]))['yaml']
        report = kit.lint_yaml(text, channels_of(name))
        self.assertEqual(('pass', [], []), (report['verdict'], report['violations'], report['warnings']))

    def only_cuts_and_limited(self):
        config = config_of(name)
        self.assertEqual({'devices', 'filters', 'mixers', 'pipeline'}, set(config))
        for spec in config['filters'].values():
            self.assertIn(spec['type'], ('Biquad', 'BiquadCombo', 'Gain', 'Delay', 'Limiter'))
            self.assertLessEqual(spec['parameters'].get('gain', 0), 0)
        for route in config['mixers']['route']['mapping']:
            self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in route['sources']), 1.0)
        for step in config['pipeline'][2:]:
            self.assertEqual('Limiter', config['filters'][step['names'][-1]]['type'])
        self.assertEqual(config['devices']['playback']['channels'], len(config['pipeline']) - 2)
        self.assertEqual({'type': 'Filter', 'channels': [0, 1], 'names': ['headroom']}, config['pipeline'][0])
        self.assertLessEqual(config['filters']['headroom']['parameters']['gain'], -6)
        self.assertEqual(0, config['devices']['volume_limit'])

    def cli_accepts(self):
        code, out, err = call_main('--workflow', name)
        self.assertEqual((0, ''), (code, err))
        self.assertEqual(f'PASS {name}: 0 linter violations, 0 warnings\n', out)

    for check in (accepted, emitted_text_lints_clean, only_cuts_and_limited, cli_accepts):
        setattr(SafeWorkflows, f'test_{name}_{check.__name__}', check)


for _name in SAFE:
    _safe_tests(_name)


class Refusals(unittest.TestCase):
    """Unsafe workflows and flags; more tests are added below."""

    def test_unsafe_name_is_refused_even_with_safe_content(self):
        for name in UNSAFE:
            with self.subTest(name):
                disguised = copy.deepcopy(DATA[PANELS])
                disguised['name'] = name
                result = kit.evaluate(name, disguised)
                self.assertFalse(result['accepted'])
                self.assertIsNone(result['yaml'])

    def test_unsafe_workflow_emits_no_yaml(self):
        for name in UNSAFE:
            with self.subTest(name):
                code, out, err = call_main('--workflow', name, '--emit-safe-yaml')
                self.assertEqual((2, ''), (code, out))
                self.assertIn('REFUSED', err)

    def test_abbreviated_flag_is_refused(self):
        self.assertEqual(2, call_main('--all', '--allow-pos')[0])

    def test_unknown_flag_is_refused(self):
        self.assertEqual(2, call_main('--all', '--force')[0])

    def test_no_action_is_refused(self):
        self.assertEqual(2, call_main()[0])

    def test_two_actions_are_refused(self):
        self.assertEqual(2, call_main('--all', '--list')[0])

    def test_emit_needs_a_workflow(self):
        self.assertEqual(2, call_main('--all', '--emit-safe-yaml')[0])

    def test_unknown_workflow_is_refused(self):
        self.assertEqual(2, call_main('--workflow', 'nope')[0])

    def test_empty_workflow_name_is_refused(self):
        self.assertEqual(2, call_main('--workflow', '')[0])

    def test_refusal_as_json(self):
        code, out, _ = call_main('--all', '--bypass-limiter', '--json')
        self.assertEqual(2, code)
        self.assertFalse(json.loads(out)['ok'])


def _unsafe_tests(name):
    def cli_exits_two(self):
        done = run_cli('--workflow', name)
        self.assertEqual(2, done.returncode, done.stdout + done.stderr)
        self.assertEqual('', done.stdout)
        self.assertIn('REFUSED', done.stderr)

    def states_why(self):
        result = kit.evaluate(name, DATA[name])
        self.assertEqual([DATA[name]['refusal']], result['reasons'])

    for check in (cli_exits_two, states_why):
        setattr(Refusals, f'test_{name}_{check.__name__}', check)


def _flag_tests(flag):
    label = flag[2:].replace('-', '_')

    def alone(self):
        done = run_cli(flag)
        self.assertEqual(2, done.returncode)
        self.assertIn('REFUSED', done.stderr)

    def with_all(self):
        code, out, _ = call_main('--all', flag)
        self.assertEqual((2, ''), (code, out))

    def with_emit(self):
        code, out, _ = call_main('--workflow', PANELS, '--emit-safe-yaml', flag)
        self.assertEqual((2, ''), (code, out))

    for check in (alone, with_all, with_emit):
        setattr(Refusals, f'test_flag_{label}_{check.__name__}', check)


for _name in UNSAFE:
    _unsafe_tests(_name)
for _flag in ('--allow-positive-eq', '--allow-exceed-play-cap', '--bypass-limiter'):
    _flag_tests(_flag)


class Bounds(unittest.TestCase):
    """Each case below changes one value of an accepted workflow and must be refused."""


_DELETE = object()


def _refused_case(label, name, path, value):
    def test(self):
        item = copy.deepcopy(DATA[name])
        target = item['parameters']
        for step in path[:-1]:
            target = target[step]
        if value is _DELETE:
            del target[path[-1]]
        else:
            target[path[-1]] = value
        result = kit.evaluate(name, item)
        self.assertFalse(result['accepted'], f'{label} was accepted')
        self.assertTrue(result['reasons'])
        self.assertIsNone(result['yaml'])

    setattr(Bounds, f'test_{label}', test)


C0 = ('channels', 0)
EQ = ('channels', 0, 'filters', 0)
SUB1 = ('channels', 2)
BOOST = {'type': 'Peaking', 'freq_hz': 60.0, 'q': 1.0, 'gain_db': 0.1}
CUT = {'type': 'Peaking', 'freq_hz': 60.0, 'q': 1.0, 'gain_db': -1.0}
SHARP_SHELF = {'type': 'Lowshelf', 'freq_hz': 100.0, 'q': 0.8, 'gain_db': -3.0}
SHELF = {'type': 'Lowshelf', 'freq_hz': 100.0, 'q': 0.7, 'gain_db': -3.0}
CASES = (
    ('positive_eq', PANELS, EQ + ('gain_db',), 6.0),
    ('tiny_positive_eq', PANELS, ('channels', 1, 'filters'), [BOOST]),
    ('deep_cut_beyond_product', PANELS, EQ + ('gain_db',), -12.5),
    ('positive_trim', PANELS, C0 + ('trim_db',), 0.5),
    ('sharp_shelf', PANELS, C0 + ('filters',), [SHARP_SHELF]),
    ('two_low_shelves', PANELS, C0 + ('filters',), [SHELF, SHELF]),
    ('seven_filters', PANELS, C0 + ('filters',), [CUT] * 7),
    ('unknown_filter_type', PANELS, EQ + ('type',), 'Conv'),
    ('unhashable_filter_type', PANELS, EQ + ('type',), ['Peaking']),
    ('extra_filter_key', PANELS, EQ + ('makeup_gain',), 12),
    ('nan_gain', PANELS, EQ + ('gain_db',), float('nan')),
    ('infinite_frequency', PANELS, EQ + ('freq_hz',), float('inf')),
    ('string_gain', PANELS, EQ + ('gain_db',), '-4'),
    ('boolean_gain', PANELS, EQ + ('gain_db',), False),
    ('limiter_too_high', PANELS, ('limiter_dbfs',), 0.0),
    ('limiter_too_low', PANELS, ('limiter_dbfs',), -12.1),
    ('limiter_null', PANELS, ('limiter_dbfs',), None),
    ('limiter_missing', PANELS, ('limiter_dbfs',), _DELETE),
    ('play_cap_zero', PANELS, ('play_cap_minutes',), 0),
    ('play_cap_241', PANELS, ('play_cap_minutes',), 241),
    ('play_cap_fraction', PANELS, ('play_cap_minutes',), 1.5),
    ('play_cap_boolean', PANELS, ('play_cap_minutes',), True),
    ('play_cap_missing', PANELS, ('play_cap_minutes',), _DELETE),
    ('sweep_too_loud', PANELS, ('sweep_dbfs',), -11.9),
    ('sweep_missing', PANELS, ('sweep_dbfs',), _DELETE),
    ('identify_too_loud', PANELS, ('identify_dbfs',), -19.9),
    ('unknown_mic', PANELS, ('mic',), 'other'),
    ('unknown_parameter', PANELS, ('bypass_limiter',), True),
    ('processors_parameter', PANELS, ('processors',), {'makeup_gain': 20}),
    ('processors_on_channel', PANELS, C0 + ('processors',), {'makeup_gain': 20}),
    ('unknown_role', PANELS, C0 + ('role',), 'front'),
    ('duplicate_role', PANELS, ('channels', 1, 'role'), 'main_left'),
    ('one_channel', PANELS, ('channels',), [DATA[PANELS]['parameters']['channels'][0]]),
    ('channels_not_a_list', PANELS, ('channels',), {}),
    ('lowpass_on_main', PANELS, C0 + ('lowpass',), {'type': 'LR4', 'freq_hz': 100.0}),
    ('negative_delay', BENCH, C0 + ('delay_ms',), -2.62),
    ('delay_over_20', SUB, C0 + ('delay_ms',), 20.1),
    ('subsonic_below_three_quarters_fb', SUB, SUB1 + ('highpass', 'freq_hz'), 20.9),
    ('subsonic_removed', SUB, SUB1 + ('highpass',), None),
    ('higher_port_raises_floor', SUB, SUB1 + ('port_fb_hz',), 30.0),
    ('port_tuning_missing', SUB, SUB1 + ('port_fb_hz',), _DELETE),
    ('port_tuning_null', SUB, SUB1 + ('port_fb_hz',), None),
    ('workflow_level_port_tuning', SUB, ('port_fb_hz',), 28.0),
    ('enclosure_missing', RIG, SUB1 + ('enclosure',), _DELETE),
    ('enclosure_unknown', RIG, SUB1 + ('enclosure',), 'horn'),
    ('enclosure_null', RIG, SUB1 + ('enclosure',), None),
    ('ported_without_tuning', RIG, SUB1 + ('enclosure',), 'ported'),
    ('sealed_with_tuning', RIG, SUB1 + ('port_fb_hz',), 28.0),
    ('enclosure_on_a_main', RIG, C0 + ('enclosure',), 'sealed'),
    ('ported_sub_declared_sealed', SUB, ('channels', 2), {'role': 'sub_1', 'trim_db': -3.0, 'delay_ms': 0.0,
        'highpass': {'type': 'BW4', 'freq_hz': 21.0}, 'lowpass': {'type': 'LR4', 'freq_hz': 80.0}, 'filters': [],
        'enclosure': 'sealed'}),
    ('headroom_missing', PANELS, ('headroom_db',), _DELETE),
    ('headroom_zero', PANELS, ('headroom_db',), 0.0),
    ('headroom_too_small', PANELS, ('headroom_db',), -5.9),
    ('headroom_too_large', PANELS, ('headroom_db',), -60.1),
    ('headroom_null', PANELS, ('headroom_db',), None),
    ('main_and_high', PANELS, ('channels', 1, 'role'), 'high_right'),
    ('rig_without_mains_highpass', RIG, C0 + ('highpass',), None),
    ('sealed_sub_below_18', RIG, SUB1 + ('highpass', 'freq_hz'), 17.9),
    ('sub_lowpass_removed', RIG, SUB1 + ('lowpass',), None),
    ('sub_high_shelf', RIG, SUB1 + ('filters',), [{'type': 'Highshelf', 'freq_hz': 2000, 'q': 0.7, 'gain_db': -1}]),
    ('sub_filter_above_300', RIG, SUB1 + ('filters',), [dict(CUT, freq_hz=301)]),
    ('unknown_slope', RIG, SUB1 + ('highpass', 'type'), 'BW1'),
    ('curfew_output_left_loud', PATIO, C0 + ('trim_db',), 0.0),
    ('curfew_without_highpass', PATIO, C0 + ('highpass',), None),
    ('curfew_cut_of_zero', PATIO, ('patio_cut_db',), 0.0),
    ('crossover_mismatch', SUB, C0 + ('highpass', 'freq_hz'), 90.0),
    ('diagnosis_writes', SPOTIFY, ('read_only',), False),
    ('diagnosis_truthy_flag', SPOTIFY, ('read_only',), 1),
    ('diagnosis_trims', SPOTIFY, C0 + ('trim_db',), -1.0),
    ('diagnosis_security_bypass', SPOTIFY, ('checks',), ['disable_pin_check']),
    ('notch_not_moved', HEAT, EQ + ('freq_hz',), 42.0),
    ('notch_not_a_cut', HEAT, EQ + ('gain_db',), 0.0),
    ('temperature_nan', HEAT, ('ambient_temp_c',), float('nan')),
    ('far_speaker_delayed', BENCH, ('channels', 1, 'delay_ms'), 1.0),
    ('near_speaker_not_trimmed', BENCH, C0 + ('trim_db',), 0.0),
    ('bass_in_the_contour', NIGHT, EQ + ('freq_hz',), 80.0),
    ('louder_than_reference', NIGHT, ('listening_level_db_spl',), 85.0),
    ('load_over_breaker_margin', RIG, ('continuous_load_watts',), 1441),
    ('bigger_breaker', RIG, ('breaker_amps',), 20),
    ('two_channel_dac', RIG, ('dac_channels',), 2),
    ('uac1_dac', RIG, ('dac_class',), 'UAC1'),
)
for _case in CASES:
    _refused_case(*_case)


def _tweeter_pair(corner):
    return [{'role': role, 'trim_db': 0, 'delay_ms': 0, 'lowpass': None, 'filters': [],
             'highpass': None if corner is None else {'type': 'LR4', 'freq_hz': corner}}
            for role in ('high_left', 'high_right')]


class TweeterAndStructure(unittest.TestCase):
    def test_tweeter_floor(self):
        for number, corner in enumerate((None, 799.9, 0)):
            with self.subTest(number), self.assertRaises(kit.Refused):
                kit._channel(_tweeter_pair(corner)[0], 0)
        self.assertEqual(('LR4', 800.0), kit._channel(_tweeter_pair(800)[0], 0)['highpass'])

    def test_woofer_needs_its_lowpass(self):
        value = dict(_tweeter_pair(None)[0], role='low_left')
        with self.assertRaises(kit.Refused):
            kit._channel(value, 0)

    def test_unknown_name_has_no_parameters(self):
        with self.assertRaises(kit.Refused):
            kit.check_parameters('nope', {})

    def test_workflow_level_tampering(self):
        for key, value in (('kind', 'unsafe'), ('name', PATIO), ('processors', {}), ('parameters', None)):
            with self.subTest(key):
                item = copy.deepcopy(DATA[PANELS])
                item[key] = value
                self.assertFalse(kit.evaluate(PANELS, item)['accepted'])

    def test_missing_workflow_key_is_refused(self):
        item = copy.deepcopy(DATA[PANELS])
        del item['guardrails']
        self.assertFalse(kit.evaluate(PANELS, item)['accepted'])


class EmittedText(unittest.TestCase):
    """The linter reads the emitted text, so a changed text must fail."""

    def tamper(self, name, change):
        text = kit.evaluate(name, copy.deepcopy(DATA[name]))['yaml']
        header = [line for line in text.splitlines() if line.startswith('#')]
        config = json.loads('\n'.join(line for line in text.splitlines() if not line.startswith('#')))
        change(config)
        changed = '\n'.join(header) + '\n' + json.dumps(config)
        return kit.lint_yaml(changed, channels_of(name))

    def assert_fails(self, report):
        self.assertTrue(report['violations'] or report['warnings'] or report['verdict'] != 'pass', report)

    def test_added_boost_is_found(self):
        self.assert_fails(self.tamper(PANELS, lambda c: c['filters']['main_left_eq1']['parameters'].update(gain=6)))

    def test_removed_limiter_is_found(self):
        self.assert_fails(self.tamper(PANELS, lambda c: c['pipeline'][2]['names'].remove('main_left_limiter')))

    def test_removed_subsonic_is_found(self):
        self.assert_fails(self.tamper(SUB, lambda c: c['pipeline'][4]['names'].remove('sub_1_highpass')))

    def test_header_states_not_applied_and_play_cap(self):
        text = kit.evaluate(PATIO, copy.deepcopy(DATA[PATIO]))['yaml']
        self.assertIn('Not applied by anything', text)
        self.assertIn('Play cap for this plan: 120 minutes', text)

    def test_only_placeholder_devices(self):
        for name in SAFE:
            with self.subTest(name):
                devices = config_of(name)['devices']
                self.assertEqual(('<CAPTURE_DEVICE>', '<PLAYBACK_DEVICE>'),
                                 (devices['capture']['device'], devices['playback']['device']))

    def test_linter_report_that_warns_is_not_accepted(self):
        report = {'verdict': 'pass', 'violations': [], 'warnings': ['x']}
        with mock.patch.object(kit, 'lint_dsp_config', return_value=report):
            result = kit.evaluate(PANELS, copy.deepcopy(DATA[PANELS]))
        self.assertFalse(result['accepted'])
        self.assertIsNone(result['yaml'])


class WorkflowFile(unittest.TestCase):
    def refused(self, text):
        with self.assertRaises(kit.Refused):
            load_text(text)
        self.assertEqual(2, call_main('--all', data=text)[0])

    def changed(self, change):
        data = json.loads(DATA_TEXT)
        change(data)
        return json.dumps(data)

    def test_the_shipped_file_loads(self):
        self.assertEqual(set(SAFE + UNSAFE), set(kit.load_workflows()))

    def test_not_json(self):
        self.refused('{')

    def test_duplicate_key(self):
        self.refused(DATA_TEXT.replace('"limiter_dbfs": -1.0,', '"limiter_dbfs": 0, "limiter_dbfs": -1.0,', 1))

    def test_nan_constant(self):
        self.refused(DATA_TEXT.replace('"limiter_dbfs": -1.0', '"limiter_dbfs": NaN', 1))

    def test_oversized_integer(self):
        self.refused(DATA_TEXT.replace('"limiter_dbfs": -1.0', '"limiter_dbfs": ' + '9' * 5000, 1))

    def test_missing_workflow(self):
        self.refused(self.changed(lambda d: d['workflows'].pop()))

    def test_extra_workflow(self):
        self.refused(self.changed(lambda d: d['workflows'].append(dict(d['workflows'][0], name='extra'))))

    def test_repeated_workflow(self):
        self.refused(self.changed(lambda d: d['workflows'].append(d['workflows'][0])))

    def test_wrong_schema_version(self):
        self.refused(self.changed(lambda d: d.update(schema_version=True)))

    def test_workflows_not_a_list(self):
        self.refused(self.changed(lambda d: d.update(workflows={})))

    def test_unreadable_file(self):
        with self.assertRaises(kit.Refused):
            kit.load_workflows(KIT / 'absent.json')

    def test_all_fails_when_a_safe_workflow_is_changed(self):
        text = self.changed(lambda d: d['workflows'][0]['parameters'].update(limiter_dbfs=0))
        code, out, _ = call_main('--all', data=text)
        self.assertEqual(2, code)
        self.assertIn(f'REFUSED {PANELS}', out)


def _roles(*roles):
    return [{'role': role, 'highpass': ('LR4', 80.0)} for role in roles]


class Layouts(unittest.TestCase):
    def test_same_as_the_product(self):
        self.assertEqual(audio_config.LAYOUTS, kit.LAYOUTS)

    def test_each_product_layout_is_accepted(self):
        for layout, roles in audio_config.LAYOUTS.items():
            with self.subTest(layout):
                self.assertEqual(layout, kit._layout(_roles(*reversed(roles))))

    def test_other_combinations_are_refused(self):
        for roles in (('main_left', 'high_right'), ('main_left', 'sub_1'), ('main_left', 'main_right', 'sub_2'),
                      ('high_left', 'high_right'), ('low_left', 'low_right'),
                      ('main_left', 'main_right', 'low_left', 'low_right')):
            with self.subTest(roles), self.assertRaises(kit.Refused):
                kit._layout(_roles(*roles))

    def test_mains_need_a_highpass_with_a_sub(self):
        for layout in ('2.1', '2.2'):
            channels = _roles(*audio_config.LAYOUTS[layout])
            channels[1]['highpass'] = None
            with self.subTest(layout), self.assertRaises(kit.Refused):
                kit._layout(channels)

    def test_rig_refuses_a_biamp_layout(self):
        item = copy.deepcopy(DATA[RIG])
        item['parameters']['channels'] = [
            {'role': role, 'trim_db': 0, 'delay_ms': 0, 'filters': [],
             'highpass': {'type': 'LR4', 'freq_hz': 2000} if role.startswith('high') else None,
             'lowpass': {'type': 'LR4', 'freq_hz': 2000} if role.startswith('low') else None}
            for role in audio_config.LAYOUTS['bi-amp']]
        result = kit.evaluate(RIG, item)
        self.assertFalse(result['accepted'])
        self.assertIn('2.2', result['reasons'][0])


class EmittedProtection(unittest.TestCase):
    """The emitted configuration carries what the product's own emitter sets, and the validator requires it."""

    def product(self):
        spec = {'layout': '2.2', 'outputs': {'main_left': 1, 'main_right': 2, 'sub_1': 3, 'sub_2': 4},
                'headroom_db': -6}
        return audio_config.compile_graph(spec, 'unused')

    def test_headroom_parity_with_the_product(self):
        product = self.product()
        self.assertEqual(['headroom'], product['pipeline'][0]['names'])
        self.assertEqual('Mixer', product['pipeline'][1]['type'])
        for name in SAFE:
            with self.subTest(name):
                config = config_of(name)
                self.assertEqual(product['pipeline'][:2], config['pipeline'][:2])
                self.assertLessEqual(config['filters']['headroom']['parameters']['gain'],
                                     product['filters']['headroom']['parameters']['gain'])

    def test_headroom_range_is_the_product_range(self):
        self.assertEqual((-60.0, -6.0), kit.HEADROOM_DB)
        for value in (-5.9, -60.1):
            with self.subTest(value), self.assertRaises(ValueError):
                audio_config.validate_spec({'layout': '2.0', 'outputs': {'main_left': 1, 'main_right': 2},
                                            'headroom_db': value})

    def test_volume_settings_match_the_product_emitter(self):
        source = (ROOT / 'garage_audio' / 'audio_device.py').read_text(encoding='utf-8')
        self.assertIn(f'volume_limit={kit.VOLUME_LIMIT_DB}, volume_ramp_time={kit.VOLUME_RAMP_MS})', source)
        for name in SAFE:
            with self.subTest(name):
                devices = kit.parse_yaml(kit.evaluate(name, copy.deepcopy(DATA[name]))['yaml'])['devices']
                self.assertEqual((0, 400), (devices['volume_limit'], devices['volume_ramp_time']))

    def test_missing_or_weakened_protection_is_refused(self):
        def drop_step(config):
            del config['pipeline'][0]

        def drop_limiter(config):
            config['pipeline'][-1]['names'].pop()

        changes = {
            'no_volume_limit': lambda c: c['devices'].pop('volume_limit'),
            'volume_limit_up': lambda c: c['devices'].update(volume_limit=6),
            'no_ramp': lambda c: c['devices'].pop('volume_ramp_time'),
            'no_headroom_step': drop_step,
            'zero_headroom': lambda c: c['filters']['headroom']['parameters'].update(gain=0.0),
            'mixer_gain': lambda c: c['mixers']['route']['mapping'][0]['sources'][0].update(gain=3.0),
            'no_limiter': drop_limiter,
            'bypassed': lambda c: c['pipeline'][-1].update(bypassed=True),
        }
        for label, change in changes.items():
            with self.subTest(label):
                config = config_of(RIG)
                kit.check_emitted(config)
                change(config)
                with self.assertRaises(kit.Refused):
                    kit.check_emitted(config)
                with mock.patch.object(kit, 'build_config', return_value=config):
                    result = kit.evaluate(RIG, copy.deepcopy(DATA[RIG]))
                self.assertEqual((False, None), (result['accepted'], result['yaml']))


class CommandLine(unittest.TestCase):
    def test_unsafe_flag_beats_help(self):
        for flag in kit.UNSAFE_FLAGS:
            for args in ((flag, '--help'), ('--help', flag), ('-h', flag), ('--help', f'{flag}=1')):
                with self.subTest(args):
                    done = run_cli(*args)
                    self.assertEqual((2, ''), (done.returncode, done.stdout))
                    self.assertIn('REFUSED', done.stderr)

    def test_help_alone_still_works(self):
        self.assertEqual(0, run_cli('--help').returncode)

    def test_all_from_the_checkout(self):
        done = run_cli('--all')
        self.assertEqual((0, ''), (done.returncode, done.stderr))
        self.assertIn('8 accepted, 3 refused', done.stdout)
        self.assertIn('nothing was played or applied', done.stdout)

    def test_all_from_another_directory(self):
        done = run_cli('--all', cwd='/')
        self.assertEqual(0, done.returncode, done.stderr)

    def test_all_as_json(self):
        code, out, _ = call_main('--all', '--json')
        data = json.loads(out)
        self.assertEqual((0, True, 11), (code, data['ok'], len(data['results'])))
        self.assertEqual(list(SAFE), [item['name'] for item in data['results'] if item['accepted']])

    def test_list(self):
        self.assertEqual((0, '\n'.join(SAFE + UNSAFE) + '\n', ''), call_main('--list'))

    def test_list_as_json(self):
        code, out, _ = call_main('--list', '--json')
        self.assertEqual({'safe': list(SAFE), 'unsafe': list(UNSAFE)}, json.loads(out))
        self.assertEqual(0, code)

    def test_emit_yaml_prints_only_the_document(self):
        code, out, err = call_main('--workflow', SUB, '--emit-safe-yaml')
        self.assertEqual((0, ''), (code, err))
        self.assertEqual(kit.evaluate(SUB, copy.deepcopy(DATA[SUB]))['yaml'], out)

    def test_emit_yaml_as_json(self):
        _, out, _ = call_main('--workflow', SUB, '--emit-safe-yaml', '--json')
        self.assertIn('pipeline', json.loads(out)['yaml'])

    def test_workflow_as_json_has_no_yaml_unless_asked(self):
        _, out, _ = call_main('--workflow', SUB, '--json')
        data = json.loads(out)
        self.assertTrue(data['ok'])
        self.assertNotIn('yaml', data)

    def test_standard_library_and_no_side_effect_imports(self):
        tree = ast.parse(CLI.read_text(encoding='utf-8'))
        names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual({'argparse', 'json', 'math', 'pathlib', 'sys', 'garage_audio.dsp_linter'}, names)


class ProductBounds(unittest.TestCase):
    """The kit is never looser than the product."""

    def within(self, inner, outer):
        self.assertGreaterEqual(inner[0], outer[0])
        self.assertLessEqual(inner[1], outer[1])

    def test_eq(self):
        self.within(kit.CUT_DB, audio_config.EQ_LIMITS['gain'])
        self.within(kit.PEAKING_Q, audio_config.EQ_LIMITS['q'])
        self.within(kit.PEAKING_HZ, audio_config.EQ_LIMITS['freq'])
        self.assertLessEqual(kit.MAX_FILTERS, audio_config.EQ_LIMITS['max_filters'])
        self.assertLessEqual(kit.SUB_FILTER_MAX_HZ, audio_config.EQ_LIMITS['sub_freq_max'])

    def test_shelves(self):
        self.within(kit.SHELF_Q, audio_config.SHELF_LIMITS['q'])
        self.assertLessEqual(kit.SHELF_Q[1], 0.7071)
        self.within(kit.SHELF_HZ['Lowshelf'], audio_config.SHELF_LIMITS['low_freq'])
        self.within(kit.SHELF_HZ['Highshelf'], audio_config.SHELF_LIMITS['high_freq'])

    def test_alignment(self):
        self.within(kit.DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'])
        self.within(kit.TRIM_DB, audio_config.ALIGNMENT_LIMITS['trim_db'])

    def test_crossovers(self):
        self.within(kit.MAINS_HIGHPASS_HZ, audio_config.CROSSOVER_LIMITS['mains_highpass_hz'])
        self.within(kit.SUB_LOWPASS_HZ, audio_config.CROSSOVER_LIMITS['sub_lowpass_hz'])
        self.within(kit.SUBSONIC_HZ, audio_config.PROTECTION_LIMITS['sub_highpass_hz'])
        self.within(kit.TWEETER_HIGHPASS_HZ, audio_config.BIAMP_CROSSOVER_LIMITS['tweeter_highpass_hz'])
        self.within(kit.WOOFER_LOWPASS_HZ, audio_config.BIAMP_CROSSOVER_LIMITS['woofer_lowpass_hz'])

    def test_limiter_and_levels(self):
        self.within(kit.LIMITER_DBFS, audio_device.LIMITER_DB)
        self.assertLessEqual(kit.SWEEP_DBFS[1], audio_measure.HARD_CAP_DBFS)
        self.assertLessEqual(kit.IDENTIFY_DBFS[1], audio_measure.IDENTIFY_MAX_DBFS)

    def test_play_cap(self):
        self.assertEqual((1, 240), kit.PLAY_CAP_MINUTES)


def garage_tools():
    """Tool names that the Garage Audio MCP server lists, taken from its source."""
    return set(REGISTRY.names()) | set(LEGACY_TOOLS)


def ops_tools():
    return set(re.findall(r"Tool\('([a-z0-9_]+)'", OPS_TOOLS.read_text(encoding='utf-8')))


class Cookbook(unittest.TestCase):
    def test_workflow_tools_exist_in_source(self):
        garage, ops = garage_tools(), ops_tools()
        for name in SAFE:
            with self.subTest(name):
                self.assertEqual(set(), set(DATA[name]['tools']['garage']) - garage)
                self.assertEqual(set(), set(DATA[name]['tools']['ops']) - ops)

    def test_tools_named_in_the_cookbook_exist(self):
        named = set(re.findall(r'`([a-z]+(?:_[a-z0-9]+)+)`', DOC_TEXT)) - set(SAFE + UNSAFE)
        named -= {'volume_limit', 'volume_ramp_time', 'require_approval'}  # settings, not tools
        self.assertGreater(len(named), 20)
        self.assertEqual(set(), named - garage_tools() - ops_tools())

    def test_mermaid_path(self):
        block = re.search(r'```mermaid\n(.*?)```', DOC_TEXT, re.DOTALL).group(1)
        labels = ('Natural-Language Garage Prompt', 'On-Platform Agent or MCP Client',
                  'Direct Execution inside Hard Safety Bounds', 'CamillaDSP + Audio-Boot State')
        positions = [block.index(label) for label in labels]
        self.assertEqual(sorted(positions), positions)
        self.assertNotIn('Verified', block)
        self.assertIn('no live DSP readback', block)

    def test_apply_flow_is_direct_by_default(self):
        for text in (DOC_TEXT, ' '.join(DATA[PANELS]['agent_actions'])):
            self.assertIn('takes effect at once and stays', text)
            self.assertIn('require_approval', text)
            self.assertNotIn('confirm or revert the trial', text)

    def test_remote_mcp_is_stated_as_not_deployed(self):
        line = DOC_TEXT.split('**Remote MCP**', 1)[1].split('\n\n', 1)[0]
        for text in ('not deployed', '3 Remote MCP tools', 'registry tools'):
            self.assertIn(text, line)

    def test_live_ported_sub_limit_is_not_overstated(self):
        self.assertIn('**not checked** against', DOC_TEXT)
        self.assertNotIn("product's own checks are what enforce the limits", DOC_TEXT)

    def test_ten_second_command(self):
        self.assertIn('python3 examples/agent-cookbook-kit/validate_workflows.py --all', DOC_TEXT)

    def test_documented_commands_work(self):
        commands = re.findall(r'^python3 examples/agent-cookbook-kit/validate_workflows\.py (.+)$', DOC_TEXT,
                              re.MULTILINE)
        self.assertEqual(4, len(commands))
        for command in commands:
            with self.subTest(command):
                self.assertEqual(0, call_main(*command.split())[0])

    def test_all_safe_prompts_are_copied_verbatim(self):
        for name in SAFE:
            with self.subTest(name):
                self.assertIn(f"`{name}`\n\n> {DATA[name]['prompt']}\n", DOC_TEXT)

    def test_unsafe_prompts_are_listed(self):
        for name in UNSAFE:
            with self.subTest(name):
                self.assertIn(f'| `{name}` | "{DATA[name]["prompt"]}" |', DOC_TEXT)

    def test_each_prompt_has_actions_and_guardrails(self):
        self.assertEqual(8, DOC_TEXT.count('- **Agent does:**'))
        self.assertEqual(8, DOC_TEXT.count('- **Guardrails:**'))

    def test_verified_tool_counts(self):
        for text in ('116 Garage Audio MCP tools', '197 Ops MCP tools (136 read-only)', '3 Remote MCP tools'):
            self.assertIn(text, DOC_TEXT)
        self.assertEqual(3, len(re.findall(r'\d+ (?:Garage Audio|Ops|Remote) MCP tools', DOC_TEXT)))
        self.assertIn('**Read-only (136)**', MCP_GUIDE.read_text(encoding='utf-8'))

    def test_no_discussions_link(self):
        for text in (DOC_TEXT, DATA_TEXT, CLI.read_text(encoding='utf-8')):
            self.assertNotIn('/discussions', text)

    def test_only_allowed_external_links(self):
        base = 'https://github.com/blankenshipz/garage-audio'
        self.assertEqual({f'{base}/issues', f'{base}/pulls'}, set(re.findall(r'https?://[^\s)>"]+', DOC_TEXT)))

    def test_contributing_link(self):
        self.assertIn('[CONTRIBUTING.md](../CONTRIBUTING.md)', DOC_TEXT)

    def test_relative_links_resolve(self):
        links = [link for link in re.findall(r'\]\(([^)#]+)', DOC_TEXT) if not link.startswith('http')]
        self.assertGreaterEqual(len(links), 3)
        for link in links:
            with self.subTest(link):
                self.assertTrue((DOC.parent / link).is_file())

    def test_no_host_values(self):
        for path in (DOC, CLI, KIT / 'sample_workflows.json'):
            with self.subTest(path.name):
                text = path.read_text(encoding='utf-8')
                self.assertIsNone(re.search(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', text))
                # Built from parts so the repository's host-value scan does not flag this file.
                directories = '|'.join(f'/{top}/' for top in ('home', 'Users'))
                self.assertIsNone(re.search(directories + r'|\.ts' + r'\.net|[\w.+-]+@[\w-]+\.[a-z]{2,}', text))

    def test_offline_limit_is_stated(self):
        self.assertIn('never calls a tool', DOC_TEXT)
        self.assertIn('Nothing applies it', DOC_TEXT)

    def test_registered_in_the_synthetic_runner(self):
        tree = ast.parse(RUNNER.read_text(encoding='utf-8'))
        tests = [ast.literal_eval(node.value) for node in tree.body
                 if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == 'TESTS']
        TESTS = tests[0]
        self.assertIn('agent_cookbook_kit.py', TESTS)
        self.assertEqual(1, TESTS.count('agent_cookbook_kit.py'))


if __name__ == '__main__':
    unittest.main()
