#!/usr/bin/env python3
"""Tests of verify_dac_routing.py. Standard library only.

  python3 -m unittest discover -s examples/dac-routing -p 'test_*.py' -v
"""
import ast
import contextlib
import copy
import getpass
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'dac-routing' / 'verify_dac_routing.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import audio_config, dsp_linter  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load('verify_dac_routing', SCRIPT)

STEREO, SMALL, LARGE = 'stereo-2-0-on-2-out', 'garage-2-1-on-4-out', 'garage-2-1-on-8-out'
BIAMP6, BIAMP8, DUAL = 'active-biamp-2-1-on-6-out', 'active-biamp-2-1-on-8-out', 'dual-sub-2-2-on-4-out'
ZONES, LONG, SPARE = 'four-zone-workshop-on-8-out', 'long-session-limiter-near-cap', 'undeclared-spare-outputs'
HOT, BARE, LOW = 'hot-sub-mono-sum-0db', 'bare-biamp-tweeter-no-hpf', 'biamp-tweeter-hpf-600hz'
PORTED, RANGE, COLLISION = 'ported-sub-missing-subsonic', 'dac-channel-out-of-range', 'duplicate-output-collision'
# Preset: (status, exit status, codes of the findings)
EXPECTED = {
    STEREO: ('PASS', 0, set()), SMALL: ('PASS', 0, set()), LARGE: ('PASS', 0, set()), BIAMP6: ('PASS', 0, set()),
    BIAMP8: ('PASS', 0, set()), DUAL: ('PASS', 0, set()), ZONES: ('PASS', 0, set()),
    LONG: ('WARN', 0, {'SESSION', 'LIMITER_HOT'}), SPARE: ('WARN', 0, {'UNUSED_OUTPUTS'}),
    HOT: ('FAIL', 1, {'SUB_SUM'}), BARE: ('FAIL', 1, {'TWEETER_HPF'}), LOW: ('FAIL', 1, {'TWEETER_HPF'}),
    PORTED: ('FAIL', 1, {'SUBSONIC_HPF'}), RANGE: ('FAIL', 1, {'DAC_RANGE'}), COLLISION: ('FAIL', 1, {'DAC_COLLISION'})}
ONE_ERROR = r'\Aerror: [^\n]+\n\Z'
SUB = 2             # the position of the subwoofer in the 2.1 presets
TWEETER = 2         # and that of the left tweeter in the bi-amp presets


def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = script.main([str(arg) for arg in args])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*args, **options):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
                          **{'cwd': ROOT, **options})


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


def data(*args):
    code, out, err = call(*args, '--json')
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    result = strict_json(out)
    if result['exit_status'] != code:
        raise AssertionError(f"exit {code}, but the JSON says {result['exit_status']}")
    return result


def plan_with(preset=SMALL, output=None, **values):
    """The plan of a preset with other top-level values, or with other values of one output."""
    plan = script.preset_plan(preset)
    (plan if output is None else plan['outputs'][output]).update(values)
    return plan


def codes(report, severity=None):
    return {item['code'] for item in report['findings'] if severity in (None, item['severity'])}


def parse_yaml(text):
    """The value of a snippet. It reads only the block layout that the script writes."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.startswith('#')]

    def scalar(token):
        if token == '{}':
            return {}
        if token.startswith('['):
            return [scalar(item) for item in token[1:-1].split(', ') if item]
        try:
            return json.loads(token)
        except ValueError:
            return token

    def block(at, indent):
        is_list = lines[at][1].startswith('- ')
        result = [] if is_list else {}
        while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- ') == is_list:
            if is_list:
                lines[at] = indent + 2, lines[at][1][2:]
                value, at = block(at, indent + 2)
                result.append(value)
                continue
            key, _, token = lines[at][1].partition(':')
            if key in result:
                raise AssertionError(f'{key} is there twice')
            if token:
                result[key], at = scalar(token.strip()), at + 1
            else:
                result[key], at = block(at + 1, lines[at + 1][0])
        return result, at

    value, end = block(0, 0)
    if end != len(lines):
        raise AssertionError(f'not read: {lines[end:]}')
    return value


class Case(unittest.TestCase):
    maxDiff = None

    def judged(self, plan, status, *expected):
        """The report of a plan that has this status and these findings, and no other."""
        report = script.judge_plan(plan)
        self.assertEqual((report['status'], codes(report)), (status, set(expected)))
        self.assertEqual((report['ok'], report['exit_status']), (status != 'FAIL', int(status == 'FAIL')))
        return report

    def refused(self, *args, says=''):
        for extra in ((), ('--json',)):
            code, out, err = call(*args, *extra)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ONE_ERROR)
            self.assertIn(says, err)

    def invalid(self, plan, says):
        with self.assertRaises(script.RoutingPlanError) as caught:
            script.judge_plan(plan)
        self.assertIn(says, str(caught.exception))


class PresetChecks:
    """The checks that every preset gets. The classes below name the preset."""

    PRESET = None

    def test_library(self):
        status, code, found = EXPECTED[self.PRESET]
        report = script.judge_preset(self.PRESET)
        self.assertEqual((report['status'], report['exit_status'], codes(report)), (status, code, found))
        self.assertEqual(script.PRESETS[self.PRESET][0], status)

    def test_process_text(self):
        status, code, _ = EXPECTED[self.PRESET]
        done = run('--preset', self.PRESET)
        self.assertEqual((done.returncode, done.stderr), (code, ''))
        self.assertTrue(done.stdout.endswith(f'\nStatus: {status}\n'))
        self.assertIn(f'Preset: {self.PRESET}\n', done.stdout)
        self.assertLessEqual(max(map(len, done.stdout.splitlines())), 110)

    def test_process_json(self):
        status, code, _ = EXPECTED[self.PRESET]
        done = run('--preset', self.PRESET, '--json')
        self.assertEqual((done.returncode, done.stderr), (code, ''))
        result = strict_json(done.stdout)
        self.assertEqual((result['preset'], result['status'], result['exit_status']), (self.PRESET, status, code))
        self.assertEqual(result, strict_json(json.dumps(script.judge_preset(self.PRESET))))

    def test_yaml_is_the_linted_configuration(self):
        code, out, err = call('--preset', self.PRESET, '--emit-yaml')
        self.assertEqual((code, err), (EXPECTED[self.PRESET][1], ''))
        parsed = parse_yaml(out)
        self.assertEqual(parsed, script.camilladsp_config(script.preset_plan(self.PRESET)))
        self.assertEqual('# DO NOT LOAD' in out, code == 1)

    def test_yaml_is_cut_only(self):
        out = call('--preset', self.PRESET, '--emit-yaml')[1]
        gains = [float(value) for value in re.findall(r'\bgain: (\S+)', out)]
        limits = [float(value) for value in re.findall(r'\bclip_limit: (\S+)', out)]
        plan = script.PRESETS[self.PRESET][2]
        self.assertGreaterEqual(len(gains), len(plan['outputs']))
        self.assertLessEqual(max(gains), 0)
        self.assertEqual(len(limits), len(plan['outputs']))
        self.assertLessEqual(max(limits), -0.1)


for _name in EXPECTED:
    _class = 'Preset' + ''.join(part.capitalize() for part in _name.split('-')) + 'Test'
    globals()[_class] = type(_class, (PresetChecks, Case), {'PRESET': _name, '__module__': __name__})
del _name, _class


class PresetTableTest(Case):
    def test_every_preset_is_expected(self):
        self.assertEqual(set(script.PRESETS), set(EXPECTED))
        self.assertEqual({status for status, _, _ in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_preset_plan_is_a_copy(self):
        before = copy.deepcopy(script.PRESETS)
        for name in EXPECTED:
            plan = script.preset_plan(name)
            plan['outputs'][0]['sources'][0]['gain_db'] = 99
            plan['outputs'].clear()
        self.assertEqual(script.PRESETS, before)

    def test_plans_are_json(self):
        for name in EXPECTED:
            plan = script.preset_plan(name)
            self.assertEqual(json.loads(json.dumps(plan)), plan)

    def test_failing_presets_also_fail_the_linter(self):
        for name, (status, _, _) in EXPECTED.items():
            linter = script.judge_preset(name)['linter']['status']
            self.assertEqual(linter, 'FAIL' if status == 'FAIL' else 'PASS', name)


class IndexTest(Case):
    def test_last_channel_is_valid(self):
        self.judged(plan_with(SMALL, SUB, dac_channel=3) | {'unused_outputs': [2]}, 'PASS')

    def test_channel_equal_to_the_count_fails(self):
        report = self.judged(plan_with(SMALL, SUB, dac_channel=4) | {'unused_outputs': [2, 3]}, 'FAIL', 'DAC_RANGE')
        finding = report['findings'][0]
        self.assertEqual((finding['output_index'], finding['dac_channel'], finding['jack']), (SUB, 4, 5))
        self.assertIn('channels 0 to 3', finding['message'])

    def test_negative_channel_fails(self):
        self.judged(plan_with(SMALL, SUB, dac_channel=-1) | {'unused_outputs': [2, 3]}, 'FAIL', 'DAC_RANGE')

    def test_collision_names_the_other_output(self):
        report = script.judge_preset(COLLISION)
        self.assertEqual(report['findings'][0]['output_index'], SUB)
        self.assertIn('channel 1 (jack 2) is already used by main_right', report['findings'][0]['message'])

    def test_three_on_one_channel_are_two_collisions(self):
        plan = plan_with(SMALL, SUB, dac_channel=0) | {'unused_outputs': [1, 2, 3]}
        plan['outputs'][1]['dac_channel'] = 0
        self.assertEqual(len(self.judged(plan, 'FAIL', 'DAC_COLLISION')['findings']), 2)

    def test_collision_of_a_tweeter_and_a_ported_subwoofer(self):
        plan = plan_with(BIAMP8, 4, dac_channel=2) | {'unused_outputs': [4, 5, 6, 7]}
        self.judged(plan, 'FAIL', 'DAC_COLLISION')

    def test_order_of_the_outputs_does_not_matter(self):
        plan = plan_with(BIAMP8)
        plan['outputs'].reverse()
        self.judged(plan, 'PASS')

    def test_channel_must_be_whole(self):
        for value in (1.0, '1', True, None, [1]):
            self.invalid(plan_with(SMALL, 0, dac_channel=value), 'outputs[0].dac_channel: must be a whole number')


class SourceChannelTest(Case):
    def sources(self, *captures, gain_db=-6.02):
        return plan_with(SMALL, SUB, sources=[{'capture': item, 'gain_db': gain_db} for item in captures])

    def test_capture_equal_to_the_count_fails(self):
        report = self.judged(self.sources(0, 2), 'FAIL', 'CAPTURE_RANGE')
        self.assertIn('Capture channel 2 does not exist', report['findings'][0]['message'])

    def test_negative_capture_fails(self):
        self.judged(self.sources(0, -1), 'FAIL', 'CAPTURE_RANGE')

    def test_no_source_fails(self):
        self.judged(self.sources(), 'FAIL', 'NO_SOURCE')

    def test_same_capture_twice_warns(self):
        self.judged(self.sources(0, 0), 'WARN', 'DUPLICATE_SOURCE')

    def test_mono_capture(self):
        plan = plan_with(STEREO, capture_channels=1)
        self.judged(plan, 'FAIL', 'CAPTURE_RANGE')
        plan['outputs'][1]['sources'][0]['capture'] = 0
        self.judged(plan, 'PASS')


class UnusedTest(Case):
    def test_lists_every_open_output_with_its_jack(self):
        report = script.judge_preset(SPARE)
        message = report['findings'][0]['message']
        for channel in range(3, 8):
            self.assertIn(f'{channel} (jack {channel + 1})', message)
        self.assertNotIn('2 (jack 3)', message)

    def test_declared_ones_are_no_warning(self):
        self.judged(plan_with(SPARE, unused_outputs=[3, 4, 5, 6, 7]), 'PASS')
        self.judged(plan_with(SPARE, unused_outputs=[3, 4, 5, 6]), 'WARN', 'UNUSED_OUTPUTS')

    def test_wrong_declaration_warns(self):
        self.judged(plan_with(SMALL, unused_outputs=[2, 3]), 'WARN', 'UNUSED_DECLARATION')
        self.judged(plan_with(SMALL, unused_outputs=[3, 4]), 'WARN', 'UNUSED_DECLARATION')


class TweeterTest(Case):
    def corner(self, freq_hz, side=TWEETER):
        return plan_with(BIAMP6, side, filters=[{'type': 'highpass', 'freq_hz': freq_hz}])

    def test_floor_is_that_of_the_crossover_advisor(self):
        self.assertEqual(script.TWEETER_HPF_FLOOR_HZ, 800)

    def test_exactly_800_hz_passes(self):
        self.judged(self.corner(800), 'PASS')

    def test_just_below_800_hz_fails(self):
        report = self.judged(self.corner(799.9), 'FAIL', 'TWEETER_HPF')
        self.assertIn('799.9 Hz', report['findings'][0]['message'])

    def test_missing_fails(self):
        self.judged(plan_with(BIAMP6, TWEETER, filters=[]), 'FAIL', 'TWEETER_HPF')

    def test_a_low_pass_is_no_protection(self):
        self.judged(plan_with(BIAMP6, TWEETER, filters=[{'type': 'lowpass', 'freq_hz': 15000}]), 'FAIL', 'TWEETER_HPF')

    def test_right_tweeter_counts_too(self):
        report = self.judged(self.corner(500, TWEETER + 1), 'FAIL', 'TWEETER_HPF')
        self.assertEqual([item['label'] for item in report['findings']], ['tweeter_right'])

    def test_highest_corner_counts(self):
        filters = [{'type': 'highpass', 'freq_hz': freq} for freq in (100, 2000)]
        self.judged(plan_with(BIAMP6, TWEETER, filters=filters), 'PASS')

    def test_a_bi_amped_woofer_without_low_pass_warns(self):
        self.judged(plan_with(BIAMP6, 0, filters=[]), 'WARN', 'WOOFER_LOWPASS')

    def test_a_shelf_that_undoes_the_high_pass_fails_in_the_linter(self):
        filters = [{'type': 'highpass', 'freq_hz': 800, 'order': 1, 'family': 'butterworth'},
                   {'type': 'highshelf', 'freq_hz': 1500, 'gain_db': -30}]
        report = self.judged(plan_with(BIAMP6, TWEETER, filters=filters), 'FAIL', 'DSP_LINTER')
        self.assertIn('undone', report['findings'][0]['message'])


class SubwooferTest(Case):
    def legs(self, *gains):
        return plan_with(SMALL, SUB, sources=[{'capture': index, 'gain_db': gain} for index, gain in enumerate(gains)])

    def test_exactly_minus_6_db_passes(self):
        report = self.judged(self.legs(-6.0, -6.0), 'PASS')
        self.assertAlmostEqual(report['linter']['report']['inputs']['max_gain_db'], 0.0206, places=4)

    def test_minus_5_9_db_fails(self):
        self.judged(self.legs(-5.9, -5.9), 'FAIL', 'SUB_SUM')

    def test_one_hot_leg_is_enough(self):
        report = self.judged(self.legs(-12.0, -3.0), 'FAIL', 'SUB_SUM')
        self.assertIn('-3 dB', report['findings'][0]['message'])

    def test_deeper_legs_pass_with_the_strict_linter_limit(self):
        self.assertEqual(self.judged(self.legs(-6.02, -6.02), 'PASS')['linter']['report']['inputs']['max_gain_db'], 0)

    def test_single_source_is_exempt(self):
        self.judged(self.legs(0.0), 'PASS')

    def test_single_source_still_needs_a_low_pass(self):
        plan = self.legs(0.0)
        plan['outputs'][SUB]['filters'] = []
        self.judged(plan, 'FAIL', 'SUB_LOWPASS')

    def test_low_pass_is_required(self):
        self.judged(plan_with(SMALL, SUB, filters=[]), 'FAIL', 'SUB_LOWPASS')

    def test_four_legs_at_minus_6_db_fail_in_the_linter(self):
        self.judged(self.legs(-6, -6, -6, -6) | {'capture_channels': 4}, 'FAIL', 'DSP_LINTER')

    def test_every_subwoofer_is_checked(self):
        plan = plan_with(DUAL)
        plan['outputs'][3]['sources'][0]['gain_db'] = 0.0
        report = self.judged(plan, 'FAIL', 'SUB_SUM')
        self.assertEqual(report['findings'][0]['output_index'], 3)

    def test_high_pass_above_the_low_pass_warns(self):
        filters = [{'type': 'highpass', 'freq_hz': 90}, {'type': 'lowpass', 'freq_hz': 80}]
        self.judged(plan_with(SMALL, SUB, filters=filters), 'WARN', 'PASSBAND')


class PortedTest(Case):
    def ported(self, *corners, **more):
        filters = [{'type': 'highpass', 'freq_hz': freq} for freq in corners] + [{'type': 'lowpass', 'freq_hz': 80}]
        return plan_with(SMALL, SUB, filters=filters, ported=True, **more)

    def test_with_subsonic_high_pass_passes(self):
        self.judged(self.ported(27, port_tuning_hz=30), 'PASS')

    def test_without_it_fails(self):
        self.judged(self.ported(port_tuning_hz=30), 'FAIL', 'SUBSONIC_HPF')

    def test_without_it_and_without_tuning_fails(self):
        self.judged(self.ported(), 'FAIL', 'SUBSONIC_HPF', 'PORT_TUNING')

    def test_unknown_tuning_warns(self):
        self.judged(self.ported(27), 'WARN', 'PORT_TUNING')

    def test_corner_at_the_share_of_the_tuning(self):
        self.judged(self.ported(26, port_tuning_hz=40), 'PASS')
        self.judged(self.ported(25.9, port_tuning_hz=40), 'FAIL', 'SUBSONIC_HPF')

    def test_sealed_needs_none(self):
        self.judged(self.ported() | {}, 'FAIL', 'SUBSONIC_HPF', 'PORT_TUNING')
        self.judged(plan_with(SMALL, SUB, ported=False), 'PASS')

    def test_each_subwoofer_is_judged_by_its_own_tuning(self):
        plan = plan_with(DUAL)
        for output, corner, tuning in ((2, 20, 25), (3, 30, 40)):
            plan['outputs'][output].update(
                ported=True, port_tuning_hz=tuning,
                filters=[{'type': 'highpass', 'freq_hz': corner}, {'type': 'lowpass', 'freq_hz': 80}])
        self.judged(plan, 'PASS')
        plan['outputs'][3]['filters'][0]['freq_hz'] = 20
        self.assertEqual(self.judged(plan, 'FAIL', 'SUBSONIC_HPF')['findings'][0]['output_index'], 3)


class BoundsTest(Case):
    def test_limiter_range(self):
        for value, status, found in ((-12.0, 'PASS', ()), (-1.0, 'PASS', ()), (-0.9, 'WARN', ('LIMITER_HOT',)),
                                     (-0.1, 'WARN', ('LIMITER_HOT',)), (-12.1, 'FAIL', ('LIMITER',)),
                                     (-0.09, 'FAIL', ('LIMITER',)), (0.0, 'FAIL', ('LIMITER',)),
                                     (3.0, 'FAIL', ('LIMITER',))):
            with self.subTest(value):
                self.judged(plan_with(SMALL, 0, limiter_dbfs=value), status, *found)

    def test_missing_limiter(self):
        self.judged(plan_with(SMALL, 0, limiter_dbfs=None), 'FAIL', 'LIMITER')
        plan = plan_with(SMALL)
        del plan['outputs'][0]['limiter_dbfs']
        self.judged(plan, 'FAIL', 'LIMITER')

    def test_source_gain(self):
        self.judged(plan_with(SMALL, 0, sources=[{'capture': 0, 'gain_db': 0.0}]), 'PASS')
        self.judged(plan_with(SMALL, 0, sources=[{'capture': 0, 'gain_db': 0.1}]), 'FAIL', 'GAIN_BOOST')

    def test_trim(self):
        self.judged(plan_with(SMALL, 0, trim_db=0.0), 'PASS')
        self.judged(plan_with(SMALL, 0, trim_db=0.1), 'FAIL', 'GAIN_BOOST')

    def test_equalizer_gain(self):
        for kind in ('peaking', 'lowshelf', 'highshelf'):
            for gain, status, found in ((-3.0, 'PASS', ()), (0.0, 'PASS', ()), (0.1, 'FAIL', ('GAIN_BOOST',))):
                with self.subTest(kind=kind, gain=gain):
                    filters = [{'type': kind, 'freq_hz': 1000, 'gain_db': gain}]
                    self.judged(plan_with(STEREO, 0, filters=filters), status, *found)

    def test_a_boost_behind_a_cut_still_fails(self):
        self.judged(plan_with(SMALL, 0, trim_db=3.0, sources=[{'capture': 0, 'gain_db': -10}]), 'FAIL', 'GAIN_BOOST')

    def test_hot_zone_sum_fails_in_the_linter(self):
        sources = [{'capture': index, 'gain_db': 0.0} for index in (0, 1)]
        report = self.judged(plan_with(ZONES, 0, sources=sources), 'FAIL', 'DSP_LINTER')
        self.assertIn('+6.02 dB', report['findings'][0]['message'])

    def test_delay(self):
        self.judged(plan_with(SMALL, 0, delay_ms=0), 'PASS')
        self.judged(plan_with(SMALL, 0, delay_ms=-0.0), 'PASS')
        self.judged(plan_with(SMALL, 0, delay_ms=-0.1), 'FAIL', 'DELAY_NEGATIVE')

    def test_delay_cap(self):
        self.assertEqual(script.MAX_DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'][1])
        self.judged(plan_with(SMALL, 0, delay_ms=20.0), 'PASS')
        for value in (20.001, 25, 5000):
            finding = self.judged(plan_with(SMALL, 0, delay_ms=value), 'FAIL', 'DELAY_CAP')['findings'][0]
            self.assertIn(f'{value} ms exceeds the 20 ms maximum', finding['message'])

    def test_play_cap(self):
        self.judged(plan_with(play_cap_minutes=240), 'PASS')
        self.judged(plan_with(play_cap_minutes=240.1), 'FAIL', 'PLAY_CAP')
        self.judged(plan_with(play_cap_minutes=241), 'FAIL', 'PLAY_CAP')

    def test_session(self):
        self.judged(plan_with(play_cap_minutes=120, session_minutes=120), 'PASS')
        self.judged(plan_with(play_cap_minutes=120, session_minutes=121), 'WARN', 'SESSION')

    def test_failures_come_before_warnings(self):
        report = self.judged(plan_with(SPARE, 0, delay_ms=-1), 'FAIL', 'UNUSED_OUTPUTS', 'DELAY_NEGATIVE')
        self.assertEqual([item['severity'] for item in report['findings']], ['fail', 'warn'])


class LinterTest(Case):
    def test_gets_the_channels_and_the_tuning(self):
        inputs = script.lint_plan(script.preset_plan(BIAMP8))['inputs']
        self.assertEqual((inputs['tweeter_channels'], inputs['ported_sub_channels'], inputs['port_tuning_hz'],
                          inputs['tweeter_hpf_floor_hz']), ([2, 3], [4], 30.0, 800.0))

    def test_checks_the_tweeters_and_the_ported_subwoofer(self):
        checks = {item['name']: item['status'] for item in script.lint_plan(script.preset_plan(BIAMP8))['checks']}
        self.assertEqual(checks, dict.fromkeys(dsp_linter.CHECKS, 'pass'))

    def test_a_linter_failure_makes_the_result_fail(self):
        bad = {**script.lint_plan(script.preset_plan(SMALL)), 'verdict': 'fail', 'violations': ['Made up.'],
               'recommendations': ['Look.']}
        with mock.patch.object(dsp_linter, 'lint_dsp_config', return_value=bad):
            self.judged(script.preset_plan(SMALL), 'FAIL', 'DSP_LINTER')
            code, out, _ = call()
        self.assertEqual(code, 1)
        self.assertIn('Linter cross-check: FAIL', out)
        self.assertTrue(out.endswith('Status: FAIL\n'))

    def test_a_linter_warning_makes_the_result_warn(self):
        bad = {**script.lint_plan(script.preset_plan(SMALL)), 'verdict': 'warn', 'warnings': ['Made up.']}
        with mock.patch.object(dsp_linter, 'lint_dsp_config', return_value=bad):
            self.judged(script.preset_plan(SMALL), 'WARN', 'DSP_LINTER')

    def test_emitted_yaml_passes_the_linter(self):
        for name, (status, _, _) in EXPECTED.items():
            if status != 'FAIL':
                config = parse_yaml(call('--preset', name, '--emit-yaml')[1])
                self.assertEqual(dsp_linter.lint_dsp_config(config)['verdict'], 'pass', name)


class InvalidPlanTest(Case):
    def test_missing_top_level_keys(self):
        for key in ('capture_channels', 'dac_outputs', 'play_cap_minutes', 'outputs'):
            plan = plan_with()
            del plan[key]
            self.invalid(plan, f'plan: {key} is missing')

    def test_missing_output_keys(self):
        for key in ('dac_channel', 'role', 'sources'):
            plan = plan_with()
            del plan['outputs'][1][key]
            self.invalid(plan, f'outputs[1]: {key} is missing')

    def test_missing_source_and_filter_keys(self):
        self.invalid(plan_with(SMALL, 0, sources=[{'capture': 0}]), 'gain_db is missing')
        self.invalid(plan_with(SMALL, 0, sources=[{'gain_db': 0}]), 'capture is missing')
        self.invalid(plan_with(SMALL, 0, filters=[{'type': 'highpass'}]), 'freq_hz is missing')
        self.invalid(plan_with(SMALL, 0, filters=[{'freq_hz': 80}]), 'object with a type')

    def test_unknown_keys(self):
        self.invalid(plan_with(limiter=-1), "plan: unknown key 'limiter'")
        self.invalid(plan_with(SMALL, 0, filter=[]), "outputs[0]: unknown key 'filter'")

    def test_unknown_role_or_filter(self):
        self.invalid(plan_with(SMALL, 0, role='tweter_left'), 'outputs[0].role: must be one of')
        self.invalid(plan_with(SMALL, 0, filters=[{'type': 'bandpass', 'freq_hz': 80}]), 'filters[0].type')

    def test_channel_counts(self):
        for key in ('capture_channels', 'dac_outputs'):
            for value in (0, -2, 65, 2.0, '2', True, None, 10 ** 400):
                self.invalid(plan_with(**{key: value}), f'{key}: must be a whole number from 1 to 64')

    def test_numbers_that_are_not_finite(self):
        for value in (float('nan'), float('inf'), float('-inf'), 10 ** 400, '1', True):
            for key in ('trim_db', 'delay_ms', 'limiter_dbfs'):
                self.invalid(plan_with(SMALL, 0, **{key: value}), f'outputs[0].{key}: must be a finite number')
            self.invalid(plan_with(play_cap_minutes=value), 'play_cap_minutes: must be a finite number')
            self.invalid(plan_with(SMALL, 0, sources=[{'capture': 0, 'gain_db': value}]), 'gain_db: must be a finite')
            self.invalid(plan_with(SMALL, 0, filters=[{'type': 'lowpass', 'freq_hz': value}]), 'freq_hz: must be')

    def test_frequency_order_and_family(self):
        for item, says in (({'freq_hz': 0}, 'freq_hz'), ({'freq_hz': -80}, 'freq_hz'), ({'order': 0}, 'order'),
                           ({'order': 3}, 'must be even'), ({'order': 4.0}, 'order'), ({'family': 'bessel'}, 'family')):
            self.invalid(plan_with(SMALL, 0, filters=[{'type': 'highpass', 'freq_hz': 80, **item}]), says)

    def test_wrong_containers(self):
        for plan in (None, [], 'plan', 3):
            self.invalid(plan, 'plan: must be an object')
        for value in ({}, None, [], 'x'):
            self.invalid(plan_with(outputs=value), 'outputs: must be a list')
        self.invalid(plan_with(outputs=[1]), 'outputs[0]: must be an object')
        self.invalid(plan_with(SMALL, 0, sources={}), 'sources: must be a list')

    def test_port_values(self):
        self.invalid(plan_with(SMALL, SUB, ported=1), 'ported: must be true or false')
        self.invalid(plan_with(SMALL, 0, ported=True), 'only for a subwoofer')
        self.invalid(plan_with(SMALL, SUB, port_tuning_hz=30), 'needs "ported": true')

    def test_labels(self):
        for value in ('', '  ', 'a\nb', 'x' * 41, 'Lautspr\u00e4cher', 5):
            self.invalid(plan_with(SMALL, 0, label=value), 'label: must be 1 to 40 printable')

    def test_judging_does_not_change_the_plan(self):
        plan = plan_with(BIAMP8)
        before = copy.deepcopy(plan)
        script.judge_plan(plan)
        script.apply_overrides(plan, {'limiter_dbfs': -3.0, 'tweeter_hpf_hz': 900.0})
        self.assertEqual(plan, before)


class TextTest(Case):
    def test_header(self):
        out = call('--preset', LONG)[1]
        for line in ('Capture channels: 2', 'DAC outputs: 4', 'Play cap: 240 min, session 300 min',
                     'Open on purpose: 3 (jack 4)'):
            self.assertIn(f'\n{line}\n', out)
        self.assertIn(script.PRESETS[LONG][1], ' '.join(out.split()))

    def test_matrix_columns_are_in_the_order_of_the_signal(self):
        head = next(line for line in call()[1].splitlines() if line.startswith('Output '))
        places = [head.index(name) for name in ('Capture', 'Mixer', 'Filter', 'Delay', 'Limiter', 'DAC Out #')]
        self.assertEqual(places, sorted(places))

    def test_matrix_rows(self):
        out = call('--preset', BIAMP8)[1]
        for label, cells in (('woofer_left', '0 -> 0 -> HP 80 LR4, LP 2000 LR4 -> 0.1 -> -1 -> 0 (jack 1)'),
                             ('tweeter_right', '1 -> 0 -> HP 2000 LR4, trim -4dB -> 0 -> -1 -> 3 (jack 4)'),
                             ('subwoofer', '0 + 1 -> -6.02/-6.02 -> HP 28 BW4, LP 80 LR4 -> 0 -> -1 -> 4 (jack 5)')):
            row = next(line for line in out.splitlines() if line.startswith(label))
            self.assertEqual(' '.join(row.split()), f'{label} {cells}')

    def test_missing_limiter_is_shown(self):
        report = script.judge_plan(plan_with(STEREO, 0, limiter_dbfs=None))
        self.assertRegex(script.render_text(report), r'(?m)^main_left .*-> NONE +-> 0 \(jack 1\)$')

    def test_long_cells_wrap(self):
        filters = [{'type': 'peaking', 'freq_hz': 100.5 + index, 'gain_db': -2.25} for index in range(12)]
        plan = plan_with(STEREO, 0, filters=filters, label='X' * 40, jack_label='LINE OUT 1')
        out = script.render_text(script.judge_plan(plan))
        self.assertLessEqual(max(map(len, out.splitlines())), 110)
        self.assertIn('PK 111.5', ' '.join(out.split()))

    def test_findings_are_grouped(self):
        out = script.render_text(script.judge_plan(plan_with(SPARE, 0, delay_ms=-1)))
        failures, warnings = out.split('\nFailures:\n')[1].split('\nWarnings:\n')
        self.assertIn('[FAIL] DELAY_NEGATIVE: main_left on DAC Out 0 (jack 1)', failures)
        self.assertNotIn('[WARN]', failures)
        self.assertIn('[WARN] UNUSED_OUTPUTS', warnings)

    def test_linter_verdict_is_shown(self):
        self.assertIn('\nLinter cross-check: PASS (garage_audio.dsp_linter)\n', call()[1])
        self.assertIn('\nLinter cross-check: FAIL (garage_audio.dsp_linter)\n', call('--preset', HOT)[1])


class JsonTest(Case):
    def test_top_level(self):
        result = data()
        self.assertEqual((result['schema_version'], result['kind'], result['preset']),
                         (1, 'dac_routing_report', script.DEFAULT_PRESET))
        self.assertEqual((result['read_only'], result['applied'], result['live_sound_changed']), (True, False, False))

    def test_jack_is_the_channel_plus_one(self):
        for name in EXPECTED:
            for output in data('--preset', name)['outputs']:
                self.assertEqual(output['jack'], output['dac_channel'] + 1)

    def test_findings_have_every_field(self):
        for item in data('--preset', BARE)['findings']:
            self.assertEqual(set(item), {'severity', 'code', 'output_index', 'dac_channel', 'jack', 'label', 'message',
                                         'advice'})
            self.assertTrue(item['message'] and item['advice'])

    def test_plan_in_the_result_can_be_judged_again(self):
        for name, (status, _, _) in EXPECTED.items():
            result = data('--preset', name)
            again = script.judge_plan(result['plan'])
            self.assertEqual((again['status'], again['findings'], again['plan']),
                             (status, result['findings'], result['plan']))

    def test_format_json_equals_json(self):
        for args in ((), ('--preset', HOT), ('--all',), ('--list-presets',)):
            expected = call(*args, '--json')
            strict_json(expected[1])
            self.assertEqual(call(*args, '--format', 'json'), expected)
            self.assertEqual(call(*args, '--format', 'json', '--json'), expected)

    def test_format_text_is_the_default(self):
        self.assertEqual(call('--format', 'text'), call())

    def test_a_nan_is_never_printed(self):
        with self.assertRaises(ValueError):
            script.as_json_text({'value': float('nan')})


class AllTest(Case):
    def test_table(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        for name, (status, exit_status, _) in EXPECTED.items():
            self.assertRegex(out, rf'(?m)^{status} +{exit_status} +{name} ')
        self.assertIn('15 presets: 7 PASS, 2 WARN, 6 FAIL', out)
        self.assertIn('\nStatus: FAIL', out)

    def test_json(self):
        result = data('--all')
        self.assertEqual({item['preset']: item['status'] for item in result['reports']},
                         {name: value[0] for name, value in EXPECTED.items()})
        self.assertEqual(result['status_counts'], {'PASS': 7, 'WARN': 2, 'FAIL': 6})

    def test_worst_status_decides(self):
        for names, status, code in (((SMALL,), 'PASS', 0), ((SMALL, LONG), 'WARN', 0), ((LONG, HOT, SMALL), 'FAIL', 1)):
            with mock.patch.object(script, 'PRESETS', {name: script.PRESETS[name] for name in names}):
                result = script.judge_all()
                self.assertEqual((result['status'], result['exit_status']), (status, code))


class ListTest(Case):
    def test_text(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name, (status, _, _) in EXPECTED.items():
            self.assertIn(f'  {name} [{status}]', out)
            self.assertIn(script.PRESETS[name][1], ' '.join(out.split()))

    def test_json(self):
        result = strict_json(call('--list-presets', '--json')[1])
        self.assertEqual({item['preset']: item['expected_status'] for item in result['presets']},
                         {name: value[0] for name, value in EXPECTED.items()})
        self.assertEqual(result['default'], SMALL)

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for name in script.OPTIONS:
            self.assertIn(script.option(name), out)


class OverrideTest(Case):
    def outputs(self, *args):
        return data(*args)['outputs']

    def test_dac_outputs_up_warns(self):
        result = data('--dac-outputs', '6')
        self.assertEqual((result['status'], result['dac_outputs'], codes(result)), ('WARN', 6, {'UNUSED_OUTPUTS'}))
        self.assertEqual(result['overrides'], {'dac_outputs': 6})

    def test_dac_outputs_down(self):
        self.assertEqual(data('--preset', BIAMP8, '--dac-outputs', '5')['status'], 'PASS')
        self.assertEqual(codes(data('--preset', BIAMP8, '--dac-outputs', '4')), {'DAC_RANGE'})

    def test_capture_channels(self):
        self.assertEqual(codes(data('--capture-channels', '1')), {'CAPTURE_RANGE'})
        self.assertEqual(data('--capture-channels', '8')['status'], 'PASS')

    def test_limiter_applies_to_every_output(self):
        self.assertEqual({item['limiter_dbfs'] for item in self.outputs('--limiter-dbfs', '-3')}, {-3.0})
        self.assertEqual(data('--limiter-dbfs', '-12')['status'], 'PASS')
        self.assertEqual(len(data('--limiter-dbfs', '-12.1')['findings']), 3)
        self.assertEqual(data('--limiter-dbfs=0')['status'], 'FAIL')

    def test_tweeter_hpf_boundary(self):
        self.assertEqual(data('--preset', BIAMP6, '--tweeter-hpf-hz', '800')['status'], 'PASS')
        self.assertEqual(codes(data('--preset', BIAMP6, '--tweeter-hpf-hz', '799.9')), {'TWEETER_HPF'})

    def test_tweeter_hpf_repairs_the_failing_presets(self):
        for name in (BARE, LOW):
            self.assertEqual(data('--preset', name, '--tweeter-hpf-hz', '2000')['status'], 'PASS')

    def test_tweeter_hpf_leaves_the_other_outputs(self):
        before, after = self.outputs('--preset', BIAMP8), self.outputs('--preset', BIAMP8, '--tweeter-hpf-hz', '3000')
        self.assertEqual([index for index in range(5) if before[index] != after[index]], [2, 3])

    def test_sub_sum_gain(self):
        self.assertEqual(data('--sub-sum-gain-db', '-6')['status'], 'PASS')
        self.assertEqual(codes(data('--sub-sum-gain-db', '-5.9')), {'SUB_SUM'})
        self.assertEqual(data('--preset', HOT, '--sub-sum-gain-db', '-6.02')['status'], 'PASS')

    def test_sub_delay(self):
        outputs = self.outputs('--preset', DUAL, '--sub-delay-ms', '7.5')
        self.assertEqual([item['delay_ms'] for item in outputs], [4.0, 4.0, 7.5, 7.5])
        self.assertEqual(codes(data('--sub-delay-ms', '-0.1')), {'DELAY_NEGATIVE'})
        self.assertEqual(data('--sub-delay-ms', '20')['status'], 'PASS')
        for value in ('25', '10000'):
            result = data('--sub-delay-ms', value)
            self.assertEqual((result['exit_status'], codes(result)), (1, {'DELAY_CAP'}))

    def test_sub_lowpass(self):
        self.assertEqual(self.outputs('--sub-lowpass-hz', '100')[SUB]['filters'][0]['freq_hz'], 100.0)

    def test_subsonic(self):
        self.assertEqual(data('--preset', PORTED, '--subsonic-hpf-hz', '27')['status'], 'PASS')
        self.assertEqual(codes(data('--preset', LARGE, '--subsonic-hpf-hz', '15')), {'SUBSONIC_HPF'})

    def test_play_cap_and_session(self):
        self.assertEqual(data('--play-cap-min', '240')['status'], 'PASS')
        self.assertEqual(codes(data('--play-cap-min', '241')), {'PLAY_CAP'})
        self.assertEqual(codes(data('--session-min', '181')), {'SESSION'})

    def test_without_a_preset_the_default_one_changes(self):
        self.assertEqual(data('--limiter-dbfs', '-2'), data('--preset', SMALL, '--limiter-dbfs', '-2'))

    def test_overrides_are_in_the_text(self):
        self.assertIn('\nOverrides: --limiter-dbfs -2, --sub-delay-ms 3\n',
                      call('--sub-delay-ms', '3', '--limiter-dbfs', '-2')[1])

    def test_what_the_plan_does_not_have_is_refused(self):
        for preset, args, says in ((SMALL, ('--tweeter-hpf-hz', '2000'), 'a tweeter'),
                                   (STEREO, ('--sub-sum-gain-db', '-7'), 'a subwoofer with two'),
                                   (STEREO, ('--sub-delay-ms', '1'), 'a subwoofer'),
                                   (ZONES, ('--sub-lowpass-hz', '80'), 'a subwoofer'),
                                   (SMALL, ('--subsonic-hpf-hz', '25'), 'a ported subwoofer')):
            self.refused('--preset', preset, *args, says=f'{args[0]}: the plan does not have {says}')


class YamlTest(Case):
    def test_sections_and_order_of_a_chain(self):
        config = parse_yaml(call('--preset', DUAL, '--emit-yaml')[1])
        self.assertEqual(list(config), ['mixers', 'filters', 'processors', 'pipeline'])
        self.assertEqual(config['pipeline'][0], {'type': 'Mixer', 'name': 'dac_routing'})
        kinds = [config['filters'][name]['type'] for name in config['pipeline'][4]['names']]
        self.assertEqual(kinds, ['BiquadCombo', 'Gain', 'Delay', 'Limiter'])

    def test_every_chain_ends_with_its_limiter(self):
        for name in EXPECTED:
            config = parse_yaml(call('--preset', name, '--emit-yaml')[1])
            for step in config['pipeline'][1:]:
                self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')

    def test_one_mapping_for_each_output(self):
        mixer = parse_yaml(call('--preset', BIAMP8, '--emit-yaml')[1])['mixers']['dac_routing']
        self.assertEqual(mixer['channels'], {'in': 2, 'out': 8})
        self.assertEqual([item['dest'] for item in mixer['mapping']], [0, 1, 2, 3, 4])
        self.assertEqual(mixer['mapping'][4]['sources'],
                         [{'channel': 0, 'gain': -6.02}, {'channel': 1, 'gain': -6.02}])

    def test_no_devices_anchors_or_tabs(self):
        for name in EXPECTED:
            out = call('--preset', name, '--emit-yaml')[1]
            self.assertNotRegex(out, r'(?m)^devices:|[&*\t]|hw:')

    def test_a_boost_is_never_printed(self):
        code, out, err = call('--sub-sum-gain-db', '0.1', '--emit-yaml')
        self.assertEqual((code, out), (1, ''))
        self.assertRegex(err, r'\Anote: no YAML: [^\n]+\n\Z')

    def test_labels_and_small_numbers_are_safe(self):
        plan = plan_with(STEREO, 0, label='a: "b" # c\\', delay_ms=0.00001)
        out = script.camilladsp_yaml(script.judge_plan(plan))
        self.assertIn('delay: 0.00001\n', out)
        self.assertEqual(parse_yaml(out)['pipeline'][1]['description'], 'a: "b" # c\\, jack 1')

    def test_filters_of_one_kind_get_different_names(self):
        filters = [{'type': 'peaking', 'freq_hz': freq, 'gain_db': -2} for freq in (50, 60, 70)]
        config = script.camilladsp_config(plan_with(STEREO, 0, filters=filters))
        self.assertEqual([config['filters'][name]['parameters'].get('freq')
                          for name in config['pipeline'][1]['names']], [50, 60, 70, None])

    def test_a_collision_loses_no_filter(self):
        plan = plan_with(DUAL, 3, dac_channel=2)
        config = script.camilladsp_config(plan)
        names = [name for step in config['pipeline'][1:] for name in step['names']]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), set(config['filters']))


class PlanFileTest(Case):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'plan.json'

    def write(self, value):
        self.path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return '--plan-file', str(self.path)

    def test_is_judged_like_the_preset(self):
        for name in (BIAMP8, HOT):
            result = data(*self.write(script.preset_plan(name)))
            expected = data('--preset', name)
            self.assertIsNone(result['preset'])
            self.assertEqual((result['status'], result['findings']), (expected['status'], expected['findings']))

    def test_delay_cap(self):
        for value, code, found in ((20.0, 0, set()), (25, 1, {'DELAY_CAP'}), (5000, 1, {'DELAY_CAP'})):
            result = data(*self.write(plan_with(SMALL, 0, delay_ms=value)))
            self.assertEqual((result['exit_status'], codes(result)), (code, found))

    def test_overrides_and_text(self):
        code, out, _ = call(*self.write(script.preset_plan(HOT)), '--sub-sum-gain-db', '-6.02')
        self.assertEqual(code, 0)
        self.assertIn('Plan: from --plan-file', out)
        self.assertNotIn(str(self.path), out)

    def test_invalid_files(self):
        plan = script.preset_plan(SMALL)
        for value, says in (('{', 'not valid JSON'), ('[]', 'must be an object'), ('{}', 'capture_channels is missing'),
                            (plan | {'dac_outputs': -4}, 'dac_outputs: must be a whole number'),
                            (json.dumps(plan | {'play_cap_minutes': float('nan')}), 'play_cap_minutes: must be')):
            self.refused(*self.write(value), says=says)

    def test_file_that_is_not_there(self):
        self.refused('--plan-file', str(self.path), says='--plan-file: ')
        self.refused('--plan-file', str(self.path.parent), says='--plan-file: ')

    def test_not_with_a_preset(self):
        self.refused(*self.write(script.preset_plan(SMALL)), '--preset', SMALL, says='not allowed with')


class InvalidOptionTest(Case):
    def test_numbers_that_are_not_finite(self):
        for name in script.OPTIONS:
            for value in ('nan', 'inf', '-inf', '1e999', 'x', '', '0x10', '1_0'):
                self.refused(f'{script.option(name)}={value}', says=f'argument {script.option(name)}: must be a ')

    def test_channel_counts(self):
        for name in ('--dac-outputs', '--capture-channels'):
            for value in ('0', '-1', '65', '2.5', '99999999999'):
                self.refused(f'{name}={value}', says='whole number from 1 to 64')

    def test_values_out_of_range(self):
        for args in (('--play-cap-min', '0'), ('--sub-lowpass-hz', '0'), ('--sub-delay-ms', '10001'),
                     ('--limiter-dbfs', '-151')):
            self.refused(*args, says=args[0])

    def test_unknown_preset_option_or_format(self):
        self.refused('--preset', 'nope', says='--preset')
        self.refused('--nope', says='--nope')
        self.refused('--pres', SMALL, says='--pres')
        self.refused('extra', says='extra')
        self.assertEqual(call('--format', 'xml')[:2], (2, ''))

    def test_process(self):
        for args in (('--preset', 'nope'), ('--limiter-dbfs', 'nan', '--json'), ('--dac-outputs', '-4', '--json')):
            done = run(*args)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertRegex(done.stderr, ONE_ERROR)

    def test_error_stays_on_one_line(self):
        self.refused('--preset', 'a\nb\x1b[31m')


class ConflictTest(Case):
    def refused_once(self, *args, says):
        code, out, err = call(*args)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, ONE_ERROR)
        self.assertIn(says, err)

    def test_json_and_format_text(self):
        self.refused_once('--json', '--format', 'text', says='--format text')

    def test_emit_yaml(self):
        for args in (('--all',), ('--json',), ('--format', 'json'), ('--format', 'text'), ('--list-presets',)):
            self.refused_once('--emit-yaml', *args, says=f'--emit-yaml: cannot be combined with {args[0]}')

    def test_all_and_list_presets_refuse_every_value(self):
        for several in ('--all', '--list-presets'):
            for name in script.OPTIONS:
                self.refused(several, f'{script.option(name)}=20', says=f'{several}: cannot be combined with')
            self.refused(several, '--preset', SMALL, says='not allowed with')
        self.refused('--all', '--list-presets', says='not allowed with')


class BrokenPipeTest(Case):
    def closed(self, *args):
        """(exit status, stderr) with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, str(SCRIPT), *args], stdout=writer, stderr=subprocess.PIPE,
                                  text=True, cwd=ROOT, timeout=60)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_text_and_json_keep_the_verdict(self):
        self.assertEqual(self.closed(), (0, ''))
        self.assertEqual(self.closed('--preset', HOT), (1, ''))
        self.assertEqual(self.closed('--preset', HOT, '--json'), (1, ''))

    def test_all_and_yaml_keep_the_verdict(self):
        self.assertEqual(self.closed('--all'), (1, ''))
        self.assertEqual(self.closed('--emit-yaml'), (0, ''))

    def test_list_presets_and_help(self):
        self.assertEqual(self.closed('--list-presets'), (0, ''))
        self.assertEqual(self.closed('--help'), (0, ''))

    def test_reader_that_stops_early(self):
        with subprocess.Popen([sys.executable, str(SCRIPT), '--all', '--json'], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, cwd=ROOT) as process:
            process.stdout.read(1)
            process.stdout.close()
            err = process.stderr.read()
            self.assertEqual((process.wait(timeout=60), err), (1, b''))


class ReadOnlyTest(Case):
    RUNS = ((), ('--json',), ('--all',), ('--all', '--json'), ('--list-presets',), ('--emit-yaml',), ('--help',),
            ('--preset', 'x'))

    @staticmethod
    def snapshot(folder):
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
                for path in sorted(folder.rglob('*'))}

    def test_writes_no_file_and_no_bytecode(self):
        folders = (SCRIPT.parent, ROOT / 'garage_audio')
        before = [self.snapshot(path) for path in folders]
        with tempfile.TemporaryDirectory() as folder:
            for args in self.RUNS:
                run(*args, cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual([self.snapshot(path) for path in folders], before)

    def test_opens_no_file_socket_or_process(self):
        with mock.patch('builtins.open', side_effect=AssertionError), \
                mock.patch.object(os, 'open', side_effect=AssertionError), \
                mock.patch.object(subprocess, 'Popen', side_effect=AssertionError), \
                mock.patch.object(socket, 'socket', side_effect=AssertionError):
            for args, code in (((), 0), (('--all', '--json'), 1), (('--list-presets',), 0), (('--emit-yaml',), 0)):
                self.assertEqual(call(*args)[0], code)

    def test_output_is_deterministic(self):
        for args in self.RUNS:
            self.assertEqual(call(*args), call(*args))
        outputs = {run('--all', '--json', env={'PYTHONHASHSEED': seed}).stdout for seed in ('1', '2')}
        self.assertEqual(len(outputs), 1)


class SourceTest(Case):
    def test_imports_only_the_standard_library_and_garage_audio(self):
        found = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module.split('.')[0])
        self.assertLessEqual(found - {'garage_audio'}, set(sys.stdlib_module_names))

    def test_every_code_is_documented(self):
        used = set(re.findall(r"found\.add\([^,]+, '([A-Z_]+)'", SCRIPT.read_text(encoding='utf-8')))
        self.assertGreaterEqual(len(used), 19)
        for code in used:
            self.assertRegex(script.__doc__, rf'\b{code}\b')


class HostValuesTest(Case):
    """Nothing of the machine that the script was written or runs on."""

    # Names of accounts and machines that are also plain words in a text.
    PLAIN_WORDS = {'root', 'user', 'runner', 'build', 'test', 'audio', 'garage', 'workshop', 'speaker', 'localhost',
                   'box'}

    def check(self, content):
        for folder in ('home', 'Users'):
            self.assertNotIn(f'/{folder}/', content)
        self.assertNotRegex(content, r'\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b')
        self.assertNotIn(str(ROOT), content)
        try:
            user = getpass.getuser()
        except (KeyError, OSError):                 # an account without a name
            user = ''
        for name in {user, socket.gethostname()} - {''} - self.PLAIN_WORDS:
            self.assertIsNone(re.search(rf'(?<!\w){re.escape(name)}(?!\w)', content, re.IGNORECASE))

    def test_sources(self):
        pattern = load('check_no_host_values', ROOT / 'scripts' / 'check-no-host-values.py').PATTERN
        for path in (SCRIPT, Path(__file__).resolve()):
            content = path.read_text(encoding='utf-8')
            self.check(content)
            self.assertIsNone(pattern.search(content))

    def test_outputs(self):
        for args in ReadOnlyTest.RUNS:
            self.check(''.join(call(*args)[1:]))


if __name__ == '__main__':
    unittest.main()
