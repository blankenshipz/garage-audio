#!/usr/bin/env python3
"""Tests of verify_power_sequence.py. Standard library only.

  python3 -m unittest discover -s examples/amp-sequencing -p 'test_*.py'
"""
import ast
import contextlib
import copy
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
SCRIPT = ROOT / 'examples' / 'amp-sequencing' / 'verify_power_sequence.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import audio_device, power_grounding_advisor, source_routing  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load('verify_power_sequence', SCRIPT)

STRIP, PDU, TRIGGER = 'single-strip-hand-sequenced', 'sequenced-rack-pdu', '12v-trigger-relay-chain'
PLUGS, EARLY_OFF = 'smart-plug-automation-host-ready', 'manual-early-dac-off-thump'
EARLY_AMP, SHORT = 'amp-before-dac-ready', 'short-dac-settle'
DUAL, OUTAGE, NO_MUTE = ('dual-class-ab-subs-15a-simultaneous', 'post-outage-restore-on-smart-plugs',
                         'no-boot-mute-policy')
# Preset: (status, exit status, the codes that are not PASS, the checks that are not PASS)
EXPECTED = {
    STRIP: ('PASS', 0, set(), set()),
    PDU: ('PASS', 0, set(), set()),
    TRIGGER: ('PASS', 0, set(), set()),
    PLUGS: ('WARN', 0, {'RESTORE_ON_BEHIND_TRIGGER'}, {'post_outage'}),
    EARLY_OFF: ('FAIL', 1, {'UPSTREAM_OFF_WHILE_AMP_ON', 'POWER_DOWN_ORDER', 'DISCHARGE_NEGATIVE'},
                {'power_down_order', 'settle_discharge'}),
    EARLY_AMP: ('FAIL', 1, {'AMP_ON_BEFORE_UPSTREAM_READY', 'SETTLE_TOO_SHORT'},
                {'power_up_order', 'settle_discharge'}),
    SHORT: ('WARN', 0, {'SETTLE_SHORT'}, {'settle_discharge'}),
    DUAL: ('WARN', 0, {'INRUSH_BREAKER_RISK'}, {'inrush_stagger'}),
    OUTAGE: ('FAIL', 1, {'RESTORE_ON_AMPS_WITH_HOST', 'OUTAGE_INRUSH_BREAKER_RISK'}, {'post_outage'}),
    NO_MUTE: ('WARN', 0, {'BOOT_MUTE_MISSING'}, {'dsp_safety'})}
CHECK_NAMES = ['power_up_order', 'power_down_order', 'settle_discharge', 'inrush_stagger', 'post_outage', 'dsp_safety']
ONE_ERROR = r'\Aerror: [^\n]+\n\Z'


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
    if result['exit_code'] != code or (code == 1) != (result['status'] == 'FAIL'):
        raise AssertionError(f'exit {code} does not fit the JSON')
    return result


def text(*args):
    """The text output with every run of white space as one space, so that the wrapping does not matter."""
    code, out, err = call(*args)
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    return ' '.join(out.split())


def findings(result):
    return [item for check in result['checks'].values() for item in check['findings']]


def codes(result, severity=None):
    return {item['code'] for item in findings(result)
            if (item['severity'] != 'PASS' if severity is None else item['severity'] == severity)}


def delays(*args):
    return data(*args)['computed']['delays']


def inrush(*args):
    return data(*args)['computed']['inrush']


def device(inputs, name):
    return next(item for item in inputs['devices'] if item['name'] == name)


def inputs_of(preset=STRIP, **values):
    return {**copy.deepcopy(script.PRESETS[preset]['inputs']), **values}


def with_other(on=0, off=None, load='garage_refrigerator', **values):
    inputs = inputs_of(**values)
    inputs['devices'].append(script._device('shop', 'other_load', on, off, load))
    return inputs


class Case(unittest.TestCase):
    maxDiff = None

    def refused(self, *args, says=''):
        for extra in ((), ('--json',)):
            code, out, err = call(*args, *extra)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ONE_ERROR)
            self.assertIn(says, err)

    def severity(self, result, code):
        found = [item['severity'] for item in findings(result) if item['code'] == code]
        self.assertTrue(found, f'{code} is not in {codes(result, "PASS") | codes(result)}')
        return found[0]

    def status(self, check, *args):
        return data(*args)['checks'][check]['status']


class PresetTest(Case):
    def check_preset(self, name):
        status, code, expected, checks = EXPECTED[name]
        result = data('--preset', name)
        self.assertEqual((result['preset'], result['status'], result['exit_code']), (name, status, code))
        self.assertEqual(codes(result), expected)
        self.assertEqual({key for key, check in result['checks'].items() if check['status'] != 'PASS'}, checks)
        code_of_text, out, err = call('--preset', name)
        self.assertEqual((code_of_text, err), (code, ''))
        self.assertTrue(out.endswith(f'\nSTATUS: {status}\n'))

    def test_single_strip(self):
        self.check_preset(STRIP)

    def test_rack_pdu(self):
        self.check_preset(PDU)

    def test_trigger_chain(self):
        self.check_preset(TRIGGER)

    def test_smart_plugs_with_trigger(self):
        self.check_preset(PLUGS)

    def test_early_dac_off(self):
        self.check_preset(EARLY_OFF)

    def test_early_amp(self):
        self.check_preset(EARLY_AMP)

    def test_short_settle(self):
        self.check_preset(SHORT)

    def test_dual_class_ab(self):
        self.check_preset(DUAL)

    def test_post_outage(self):
        self.check_preset(OUTAGE)

    def test_no_boot_mute(self):
        self.check_preset(NO_MUTE)

    def test_the_table_is_complete(self):
        self.assertEqual(list(script.PRESETS), list(EXPECTED))
        self.assertEqual({value[0] for value in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_names_are_kebab_case(self):
        for name in script.PRESETS:
            self.assertRegex(name, r'\A[a-z0-9]+(-[a-z0-9]+)+\Z')

    def test_every_preset_is_valid(self):
        for preset in script.PRESETS.values():
            script.validate(preset['inputs'])

    def test_default_preset(self):
        self.assertEqual(data(), data('--preset', STRIP))

    def test_all(self):
        result = data('--all')
        self.assertEqual((result['status'], result['exit_code']), ('FAIL', 1))
        self.assertEqual([(item['preset'], item['status']) for item in result['verifications']],
                         [(name, value[0]) for name, value in EXPECTED.items()])

    def test_all_equals_the_single_results(self):
        for item in data('--all')['verifications']:
            self.assertEqual(item, data('--preset', item['preset']))

    def test_all_as_text(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        for name, value in EXPECTED.items():
            self.assertRegex(out, rf'(?m)^{value[0]} +{name} ')
        self.assertTrue(out.endswith('\nWORST STATUS: FAIL\n'))

    def test_list_presets(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name, value in EXPECTED.items():
            self.assertRegex(out, rf'(?m)^  {name} \[{value[0]}\]')

    def test_list_presets_as_json(self):
        code, out, err = call('--list-presets', '--json')
        listing = strict_json(out)
        self.assertEqual((code, err, listing['schema_version'], listing['default']), (0, '', 1, STRIP))
        self.assertEqual({item['preset']: (item['status'], item['exit_code']) for item in listing['presets']},
                         {name: value[:2] for name, value in EXPECTED.items()})

    def test_presets_as_processes(self):
        for name in (PDU, DUAL, OUTAGE):
            done = run('--preset', name)
            self.assertEqual((done.returncode, done.stderr), (EXPECTED[name][1], ''))


class PowerUpTest(Case):
    def test_roles_are_in_the_order_for_switching_on(self):
        self.assertEqual(script.ROLES, ('host_dsp', 'usb_dac', 'preamp_mixer', 'active_sub', 'main_amp', 'tweeter_amp',
                                        'other_load'))

    def test_the_sequence_is_in_the_order_of_time(self):
        events = data('--preset', PDU)['computed']['sequence']['power_on']
        self.assertEqual([item['role'] for item in events], list(script.ROLES[:-1]))
        self.assertEqual([item['at_s'] for item in events], sorted(item['at_s'] for item in events))

    def test_amp_before_the_host_fails(self):
        result = data('--power-on', 'sub:29.9')
        self.assertEqual(self.severity(result, 'AMP_ON_BEFORE_UPSTREAM_READY'), 'FAIL')
        self.assertEqual(result['checks']['power_up_order']['status'], 'FAIL')

    def test_amp_before_the_dac_fails(self):
        result = data('--power-on', 'usb_dac:50')
        self.assertIn('usb_dac is only ready at 52 s', text('--power-on', 'usb_dac:50'))
        self.assertEqual(self.severity(result, 'AMP_ON_BEFORE_UPSTREAM_READY'), 'FAIL')

    def test_amp_before_the_mixer_fails(self):
        self.assertIn('AMP_ON_BEFORE_UPSTREAM_READY', codes(data('--power-on', 'mixer:60'), 'FAIL'))

    def test_every_amplifier_role_fails(self):
        for name in ('sub', 'main', 'tweeter'):
            found = [item for item in findings(data('--preset', PDU, '--power-on', f'{name}:5'))
                     if item['code'] == 'AMP_ON_BEFORE_UPSTREAM_READY']
            self.assertEqual([item['message'].split()[0] for item in found], [name])

    def test_every_early_amp_is_named(self):
        found = data('--preset', EARLY_AMP)['checks']['power_up_order']['findings']
        self.assertEqual([item['message'].split()[0] for item in found], ['sub', 'main'])

    def test_the_boot_time_counts_and_not_only_the_switch(self):
        self.assertEqual(self.status('power_up_order', '--host-boot-s', 60), 'FAIL')
        self.assertEqual(self.status('power_up_order', '--preset', EARLY_AMP, '--host-boot-s', 5), 'PASS')

    def test_amp_exactly_when_ready_is_in_order_but_not_settled(self):
        result = data('--power-on', 'sub:30')
        self.assertEqual(codes(result), {'SETTLE_TOO_SHORT'})

    def test_the_remedy_names_a_time(self):
        found = data('--preset', EARLY_AMP)['checks']['power_up_order']['findings'][0]
        self.assertIn('at 33 s or later', found['remedy'])

    def test_wrong_order_of_upstream_devices_warns(self):
        result = data('--power-on', 'mixer:1')
        self.assertEqual((codes(result), result['status']), ({'POWER_UP_ORDER'}, 'WARN'))

    def test_wrong_order_of_amplifiers_warns(self):
        result = data('--power-on', 'main:36')
        self.assertEqual((codes(result), result['status']), ({'POWER_UP_ORDER'}, 'WARN'))

    def test_tweeter_before_main_warns(self):
        self.assertEqual(codes(data('--preset', PDU, '--power-on', 'tweeter:37.5')), {'POWER_UP_ORDER'})

    def test_equal_times_are_in_order(self):
        result = data('--power-on', 'usb_dac:0', '--power-on', 'mixer:0')
        self.assertEqual(result['status'], 'PASS')

    def test_two_devices_of_a_role_have_no_order(self):
        result = data('--preset', OUTAGE, '--power-on', 'sub_left:39', '--power-on', 'sub_right:36')
        self.assertEqual(result['checks']['power_up_order']['status'], 'PASS')

    def test_other_load_after_an_amp_warns(self):
        result = script.evaluate(with_other(on=60))
        self.assertEqual(codes(result), {'OTHER_LOAD_ON_AFTER_AMP'})

    def test_other_load_first_passes(self):
        self.assertEqual(script.evaluate(with_other(on=0))['status'], 'PASS')


class PowerDownTest(Case):
    def test_the_sequence_is_the_reverse(self):
        events = data('--preset', PDU)['computed']['sequence']['power_off']
        self.assertEqual([item['role'] for item in events], list(script.ROLES[-2::-1]))

    def test_dac_off_while_an_amp_is_on_fails(self):
        result = data('--power-off', 'usb_dac:2')
        self.assertEqual(self.severity(result, 'UPSTREAM_OFF_WHILE_AMP_ON'), 'FAIL')

    def test_host_off_while_an_amp_is_on_fails(self):
        self.assertIn('UPSTREAM_OFF_WHILE_AMP_ON', codes(data('--power-off', 'host:1'), 'FAIL'))

    def test_mixer_off_while_an_amp_is_on_fails(self):
        self.assertIn('UPSTREAM_OFF_WHILE_AMP_ON', codes(data('--power-off', 'mixer:2.9'), 'FAIL'))

    def test_only_the_amps_that_are_still_on_are_named(self):
        found = data('--power-off', 'usb_dac:2')['checks']['power_down_order']['findings'][0]
        self.assertIn('while sub is still on', found['message'])

    def test_a_late_tweeter_fails_too(self):
        self.assertIn('UPSTREAM_OFF_WHILE_AMP_ON', codes(data('--preset', PDU, '--power-off', 'tweeter:15'), 'FAIL'))

    def test_wrong_order_of_amplifiers_warns(self):
        result = data('--power-off', 'main:5')
        self.assertEqual((codes(result), result['status']), ({'POWER_DOWN_ORDER'}, 'WARN'))

    def test_wrong_order_of_upstream_devices_warns(self):
        result = data('--power-off', 'host:15')
        self.assertEqual((codes(result), result['status']), ({'POWER_DOWN_ORDER'}, 'WARN'))

    def test_all_amps_off_at_once_is_in_order(self):
        self.assertEqual(data('--power-off', 'sub:0')['status'], 'PASS')

    def test_off_at_the_same_moment_is_not_enough_discharge(self):
        self.assertEqual(codes(data('--power-off', 'mixer:3')), {'DISCHARGE_SHORT'})

    def test_other_load_off_before_an_amp_warns(self):
        self.assertEqual(codes(script.evaluate(with_other(off=1))), {'OTHER_LOAD_OFF_BEFORE_AMP'})

    def test_other_load_may_stay_on(self):
        result = script.evaluate(with_other(off=None))
        self.assertNotIn('shop', [item['device'] for item in result['computed']['sequence']['power_off']])


class DelayTest(Case):
    def settle(self, seconds):
        result = data('--dac-settle-s', seconds)
        self.assertEqual(result['computed']['delays']['dac_settle_s'], seconds)
        return result['checks']['settle_discharge']['status']

    def discharge(self, seconds):
        result = data('--amp-discharge-s', seconds)
        self.assertEqual(result['computed']['delays']['amp_discharge_s'], seconds)
        return result['checks']['settle_discharge']['status']

    def test_settle_of_0(self):
        self.assertEqual(self.settle(0), 'FAIL')

    def test_settle_just_below_1(self):
        self.assertEqual(self.settle(0.999), 'FAIL')

    def test_settle_of_exactly_1(self):
        self.assertEqual(self.settle(1.0), 'WARN')

    def test_settle_just_below_3(self):
        self.assertEqual(self.settle(2.999), 'WARN')

    def test_settle_of_exactly_3(self):
        self.assertEqual(self.settle(3.0), 'PASS')

    def test_settle_codes(self):
        self.assertEqual([codes(data('--dac-settle-s', value)) for value in (0.5, 2, 4)],
                         [{'SETTLE_TOO_SHORT'}, {'SETTLE_SHORT'}, set()])

    def test_settle_limits_with_times_that_are_no_binary_fractions(self):
        for boot, on, status in ((30.1, 33.1, 'PASS'), (30.3, 31.3, 'WARN'), (0.1 + 0.2, 3.3, 'PASS')):
            inputs = inputs_of()
            device(inputs, 'host')['ready_after_s'] = boot
            device(inputs, 'mixer')['power_on'] = device(inputs, 'usb_dac')['power_on'] = 0.0
            for name in ('usb_dac', 'mixer'):
                device(inputs, name)['ready_after_s'] = 0.0
            device(inputs, 'sub')['power_on'], device(inputs, 'main')['power_on'] = on, on + 3
            self.assertEqual(script.evaluate(inputs)['checks']['settle_discharge']['status'], status, (boot, on))

    def test_discharge_of_0(self):
        self.assertEqual(self.discharge(0), 'WARN')

    def test_discharge_just_below_2(self):
        self.assertEqual(self.discharge(1.999), 'WARN')

    def test_discharge_of_exactly_2(self):
        self.assertEqual(self.discharge(2.0), 'PASS')

    def test_discharge_below_0(self):
        result = data('--power-off', 'mixer:2.999')
        self.assertEqual(result['computed']['delays']['amp_discharge_s'], -0.001)
        self.assertEqual(self.severity(result, 'DISCHARGE_NEGATIVE'), 'FAIL')

    def test_the_last_ready_device_counts(self):
        found = delays('--host-boot-s', 1)
        self.assertEqual((found['last_ready_device'], found['upstream_ready_s'], found['dac_settle_s']),
                         ('mixer', 5.0, 35.0))

    def test_the_first_amp_counts(self):
        found = delays()
        self.assertEqual((found['first_amp_on_device'], found['first_amp_on_s'], found['dac_settle_s']),
                         ('sub', 40.0, 10.0))

    def test_the_last_amp_off_counts(self):
        found = delays()
        self.assertEqual((found['last_amp_off_device'], found['first_upstream_off_device'], found['amp_discharge_s']),
                         ('sub', 'mixer', 11.0))

    def test_without_a_mixer_the_dac_counts(self):
        self.assertEqual(delays('--preset', PLUGS)['first_upstream_off_device'], 'usb_dac')

    def test_smallest_amp_step(self):
        self.assertEqual([delays('--preset', name)['smallest_amp_step_s'] for name in (PDU, TRIGGER, DUAL)],
                         [3.0, 2.5, 0.0])

    def test_one_amp_has_no_step(self):
        inputs = inputs_of()
        inputs['devices'].pop()
        self.assertIsNone(script.evaluate(inputs)['computed']['delays']['smallest_amp_step_s'])


class InrushTest(Case):
    def test_currents_of_a_class_ab_amp(self):
        event = data()['computed']['sequence']['power_on'][-1]
        self.assertAlmostEqual(event['running_amps'], 200 / (120 * 0.7), places=3)
        self.assertAlmostEqual(event['start_amps'], 10 * 200 / (120 * 0.7), places=3)

    def test_simultaneous_start(self):
        group = inrush('--preset', DUAL)['groups'][-1]
        starting = 2 * 10 * 200 / (120 * 0.7) + 2 * 8 * 80 / (120 * 0.65)
        running = (15 + 10 + 15) / (120 * 0.6)
        self.assertEqual(group['devices'], ['sub_left', 'sub_right', 'main_low', 'main_high'])
        self.assertAlmostEqual(group['starting_amps'], starting, places=2)
        self.assertAlmostEqual(group['already_running_amps'], running, places=2)
        self.assertAlmostEqual(group['total_amps'], starting + running, places=2)
        self.assertAlmostEqual(group['breaker_multiple'], (starting + running) / 15, places=3)

    def test_what_is_on_counts_with_its_running_current(self):
        groups = inrush()['groups']
        self.assertAlmostEqual(groups[-1]['already_running_amps'],
                               40 / (120 * 0.6) + 80 / (120 * 0.65), places=2)

    def test_stagger_fixes_the_dual_rig(self):
        for step in (2, 2.5, 3):
            self.assertEqual(data('--preset', DUAL, '--stagger-s', step)['status'], 'PASS')

    def test_the_limit_of_simultaneous(self):
        self.assertEqual(self.status('inrush_stagger', '--preset', DUAL, '--stagger-s', 0), 'WARN')
        groups = inrush('--preset', DUAL, '--stagger-s', 1.5)['groups']
        self.assertEqual([len(group['devices']) for group in groups[-4:]], [1, 1, 1, 1])

    def test_just_below_the_limit_is_simultaneous(self):
        groups = inrush('--preset', DUAL, '--stagger-s', 1.499)['groups']
        self.assertEqual([group['devices'] for group in groups[-3:]],
                         [['sub_left', 'sub_right'], ['sub_right', 'main_low'], ['main_low', 'main_high']])

    def test_exactly_1_5_with_times_that_are_no_binary_fractions(self):
        groups = inrush('--power-on', 'sub:40.1', '--power-on', 'main:41.6')['groups']
        self.assertEqual(groups[-1]['devices'], ['main'])

    def test_a_part_of_another_group_is_left_out(self):
        groups = inrush('--power-on', 'sub:42')['groups']
        self.assertEqual([group['devices'] for group in groups[-2:]], [['mixer'], ['sub', 'main']])

    def test_upstream_and_amps_can_start_together(self):
        self.assertIn(['mixer', 'sub'], [group['devices'] for group in inrush('--power-on', 'sub:5')['groups']])

    def test_20_a_breaker_takes_more(self):
        found = inrush('--preset', DUAL, '--breaker-amps', 20)
        self.assertAlmostEqual(found['worst_multiple'], inrush('--preset', DUAL)['worst_multiple'] * 15 / 20, places=5)
        self.assertEqual((found['warn_above_amps'], found['fail_above_amps']), (60.0, 100.0))

    def test_15_a_limits(self):
        found = inrush('--preset', DUAL)
        self.assertEqual((found['warn_above_amps'], found['fail_above_amps']), (45.0, 75.0))

    def test_small_breaker_fails(self):
        result = data('--preset', DUAL, '--breaker-amps', 10)
        self.assertEqual((self.severity(result, 'INRUSH_BREAKER_RISK'), result['exit_code']), ('FAIL', 1))

    def test_230_v_halves_the_current(self):
        low, high = (inrush('--preset', DUAL, '--voltage-v', value) for value in (120, 230))
        self.assertAlmostEqual(high['worst_multiple'], low['worst_multiple'] * 120 / 230, places=3)

    def test_230_v_circuit_passes(self):
        self.assertEqual(data('--preset', DUAL, '--circuit', 'eu_16a_230v')['status'], 'PASS')

    def test_20_a_with_two_large_amps_fails(self):
        args = ('--preset', DUAL, '--circuit', 'us_20a_120v', '--watts', 'main_low:400', '--watts', 'main_high:400')
        self.assertIn('INRUSH_BREAKER_RISK', codes(data(*args), 'FAIL'))
        self.assertEqual(self.status('inrush_stagger', *args, '--stagger-s', 3), 'PASS')

    def test_severity_at_the_limits(self):
        self.assertEqual([script.start_severity(value) for value in (0, 3.0, 3.001, 5.0, 5.001)],
                         ['PASS', 'PASS', 'WARN', 'WARN', 'FAIL'])

    def test_inrush_multiplier_override(self):
        self.assertAlmostEqual(inrush('--inrush', 'main:20')['groups'][-1]['starting_amps'],
                               20 * 200 / (120 * 0.7), places=2)

    def test_one_large_load_needs_another_remedy(self):
        found = [item for item in findings(data('--inrush', 'main:20', '--breaker-amps', 15))
                 if item['code'] == 'INRUSH_BREAKER_RISK']
        self.assertEqual(len(found), 1)
        self.assertIn('own circuit', found[0]['remedy'])
        self.assertIn('main starts:', found[0]['message'])

    def test_several_loads_get_the_advice_to_stagger(self):
        self.assertIn('2 to 3 s apart', ' '.join(data('--preset', DUAL)['recommendations']))

    def test_quantity_counts(self):
        inputs = inputs_of()
        device(inputs, 'main')['quantity'] = 2
        group = script.evaluate(inputs)['computed']['inrush']['groups'][-1]
        self.assertAlmostEqual(group['starting_amps'], 2 * 10 * 200 / (120 * 0.7), places=2)

    def test_small_amps_together_pass_with_a_hint(self):
        result = data('--preset', TRIGGER, '--stagger-s', 0)
        self.assertEqual(result['status'], 'PASS')
        self.assertIn('AMPS_TOGETHER_WITHIN_LIMIT', codes(result, 'PASS'))

    def test_running_load_of_the_advisor_fails(self):
        result = data('--watts', 'main:1500')
        self.assertLessEqual({'RUNNING_LOAD_TOO_HIGH', 'LASTING_LOAD_TOO_HIGH'}, codes(result, 'FAIL'))

    def test_80_percent_rule(self):
        result = data('--watts', 'main:950', '--inrush', 'main:1')
        self.assertEqual(codes(result), {'LASTING_LOAD_TOO_HIGH'})

    def test_other_load_counts(self):
        result = script.evaluate(with_other(load='air_compressor'))
        self.assertEqual(result['computed']['inrush']['groups'][0]['devices'], ['host', 'shop'])
        self.assertIn('INRUSH_BREAKER_RISK', codes(result, 'WARN'))


class OutageTest(Case):
    def recovery(self, *args):
        return data(*args)['computed']['post_outage']

    def test_off_passes(self):
        result = data('--restore-policy', 'off')
        self.assertEqual((result['status'], self.severity(result, 'RESTORE_OFF')), ('PASS', 'PASS'))

    def test_last_warns(self):
        result = data('--restore-policy', 'last')
        self.assertEqual((result['status'], codes(result)), ('WARN', {'RESTORE_LAST_STATE_UNKNOWN'}))

    def test_last_warns_behind_a_trigger_too(self):
        self.assertEqual(codes(data('--restore-policy', 'last', '--host-ready-trigger')),
                         {'RESTORE_LAST_STATE_UNKNOWN'})

    def test_on_fails(self):
        result = data('--restore-policy', 'on')
        self.assertEqual((result['exit_code'], codes(result)), (1, {'RESTORE_ON_AMPS_WITH_HOST'}))

    def test_on_fails_for_every_preset_without_a_trigger(self):
        for name in EXPECTED:
            self.assertEqual(self.status('post_outage', '--preset', name, '--restore-policy', 'on',
                                         '--host-ready-trigger', 'no'), 'FAIL')

    def test_on_behind_a_trigger_warns(self):
        result = data('--restore-policy', 'on', '--host-ready-trigger', 'yes')
        self.assertEqual((result['exit_code'], codes(result)), (0, {'RESTORE_ON_BEHIND_TRIGGER'}))

    def test_a_trigger_fixes_the_smart_plugs(self):
        self.assertEqual(data('--preset', OUTAGE, '--host-ready-trigger')['status'], 'WARN')

    def test_restore_off_fixes_the_smart_plugs(self):
        self.assertEqual(data('--preset', OUTAGE, '--restore-policy', 'off')['status'], 'PASS')

    def test_nothing_returns_with_off(self):
        found = self.recovery()
        self.assertEqual((found['returns_at_once'], found['total_amps'], found['amps_return_with_host']),
                         ([], 0.0, False))

    def test_everything_returns_with_on(self):
        found = self.recovery('--preset', OUTAGE)
        self.assertEqual(found['returns_at_once'],
                         [item['name'] for item in script.PRESETS[OUTAGE]['inputs']['devices']])
        self.assertTrue(found['amps_return_with_host'])
        self.assertEqual(found['total_amps'], found['everything_at_once_amps'])

    def test_the_trigger_holds_the_amps(self):
        found = self.recovery('--preset', PLUGS)
        self.assertEqual((found['returns_at_once'], found['amps_return_with_host']), (['host', 'usb_dac'], False))
        self.assertLess(found['total_amps'], found['everything_at_once_amps'])

    def test_sum_of_all_starting_currents(self):
        expected = (2 * 2000 / 0.7 + 2 * 640 / 0.65 + 10 * (15 + 10 + 15) / 0.6) / 120
        self.assertAlmostEqual(self.recovery('--preset', OUTAGE)['total_amps'], expected, places=2)

    def test_the_stagger_does_not_help_after_an_outage(self):
        result = data('--preset', OUTAGE, '--stagger-s', 3)
        self.assertEqual(result['checks']['inrush_stagger']['status'], 'PASS')
        self.assertEqual(self.severity(result, 'OUTAGE_INRUSH_BREAKER_RISK'), 'WARN')

    def test_a_small_breaker_fails_after_an_outage(self):
        result = data('--preset', OUTAGE, '--breaker-amps', 10)
        self.assertEqual(self.severity(result, 'OUTAGE_INRUSH_BREAKER_RISK'), 'FAIL')
        self.assertEqual(result['checks']['inrush_stagger']['status'], 'PASS')

    def test_the_circuit_can_take_it(self):
        self.assertIn('OUTAGE_INRUSH_OK', codes(data('--preset', OUTAGE, '--circuit', 'eu_16a_230v'), 'PASS'))


class DspSafetyTest(Case):
    def test_limiter_at_both_ends(self):
        for value in audio_device.LIMITER_DB:
            result = data('--limiter-dbfs', value)
            self.assertEqual((result['status'], result['inputs']['limiter_dbfs']), ('PASS', value))

    def test_limiter_too_high_is_invalid(self):
        for value in ('-0.09', '0', '3'):
            self.refused('--limiter-dbfs', value, says='--limiter-dbfs: must be a finite number from -12 to -0.1 dBFS')

    def test_limiter_too_low_is_invalid(self):
        self.refused('--limiter-dbfs', '-12.01', says='--limiter-dbfs')

    def test_play_cap_at_both_ends(self):
        for value in source_routing.PLAY_MINUTES:
            self.assertEqual(data('--play-cap-min', value)['status'], 'PASS')

    def test_play_cap_over_240_is_invalid(self):
        self.refused('--play-cap-min', '241', says='--play-cap-min: must be a whole number from 1 to 240 min')

    def test_play_cap_of_0_is_invalid(self):
        self.refused('--play-cap-min', '0', says='--play-cap-min')

    def test_play_cap_is_whole(self):
        self.refused('--play-cap-min', '239.5', says='is not a whole number')

    def test_missing_boot_mute_warns(self):
        result = data('--boot-mute', 'no')
        self.assertEqual((result['exit_code'], codes(result)), (0, {'BOOT_MUTE_MISSING'}))

    def test_boot_mute_fixes_the_preset(self):
        for args in (('--boot-mute',), ('--boot-mute', 'yes'), ('--boot-mute', 'YES')):
            self.assertEqual(data('--preset', NO_MUTE, *args)['status'], 'PASS')


class OverrideTest(Case):
    def test_overrides_are_reported(self):
        result = data('--stagger-s', 2, '--power-on', 'sub:41', '--boot-mute', 'no')
        self.assertEqual(result['overrides'], {'power_on': {'sub': 41.0}, 'stagger_s': 2.0, 'boot_mute': False})

    def test_no_overrides(self):
        result = data()
        self.assertEqual((result['overrides'], result['notes']['changes']), ({}, []))

    def test_stagger_moves_all_but_the_first_amp(self):
        inputs = data('--preset', PDU, '--stagger-s', 2)['inputs']
        self.assertEqual([device(inputs, name)['power_on'] for name in ('sub', 'main', 'tweeter')], [36.0, 38.0, 40.0])

    def test_stagger_restores_the_order_of_the_roles(self):
        result = data('--power-on', 'main:36', '--stagger-s', 3)
        self.assertEqual([device(result['inputs'], name)['power_on'] for name in ('sub', 'main')], [36.0, 39.0])

    def test_settle_keeps_the_steps(self):
        inputs = data('--preset', PDU, '--dac-settle-s', 4)['inputs']
        self.assertEqual([device(inputs, name)['power_on'] for name in ('sub', 'main', 'tweeter')], [34.0, 37.0, 40.0])

    def test_settle_does_not_move_upstream_devices(self):
        inputs = data('--dac-settle-s', 4)['inputs']
        self.assertEqual([device(inputs, name)['power_on'] for name in ('host', 'usb_dac', 'mixer')], [0.0, 2.0, 4.0])

    def test_settle_fixes_short_settle(self):
        self.assertEqual(data('--preset', SHORT, '--dac-settle-s', 5)['status'], 'PASS')

    def test_settle_fixes_the_early_amp(self):
        self.assertEqual(data('--preset', EARLY_AMP, '--dac-settle-s', 3)['status'], 'PASS')

    def test_settle_follows_the_boot_time(self):
        found = delays('--host-boot-s', 90, '--dac-settle-s', 3)
        self.assertEqual((found['upstream_ready_s'], found['first_amp_on_s']), (90.0, 93.0))

    def test_discharge_moves_the_upstream_devices(self):
        inputs = data('--amp-discharge-s', 5)['inputs']
        self.assertEqual([device(inputs, name)['power_off'] for name in ('mixer', 'usb_dac', 'host')],
                         [8.0, 10.0, 14.0])

    def test_discharge_fixes_the_fail_of_the_early_dac(self):
        result = data('--preset', EARLY_OFF, '--amp-discharge-s', 2)
        self.assertEqual((result['status'], codes(result)), ('WARN', {'POWER_DOWN_ORDER'}))

    def test_moves_are_noted(self):
        out = text('--stagger-s', 2, '--dac-settle-s', 5, '--amp-discharge-s', 3)
        for part in ('switches the amplifiers on at 40 s (sub), 42 s (main)', 'every amplifier by -5 s',
                     'every upstream device by -8 s'):
            self.assertIn(part, out)

    def test_circuit(self):
        inputs = data('--circuit', 'uk_13a_230v')['inputs']
        self.assertEqual((inputs['voltage_v'], inputs['breaker_amps']), (230.0, 13.0))

    def test_breaker_goes_over_the_circuit(self):
        inputs = data('--circuit', 'eu_16a_230v', '--breaker-amps', 10)['inputs']
        self.assertEqual((inputs['voltage_v'], inputs['breaker_amps']), (230.0, 10.0))

    def test_watts(self):
        self.assertEqual(device(data('--watts', 'sub:150')['inputs'], 'sub')['watts'], 150.0)

    def test_presets_are_not_changed(self):
        before = copy.deepcopy(script.PRESETS)
        data('--power-on', 'sub:50', '--stagger-s', 1, '--dac-settle-s', 9, '--amp-discharge-s', 1, '--watts', 'sub:9')
        data('--all')
        self.assertEqual(script.PRESETS, before)


class RecommendationTest(Case):
    def test_the_recommended_sequence_passes(self):
        for name in EXPECTED:
            inputs = inputs_of(name)
            inputs['devices'] = script.recommended_devices(inputs['devices'])
            checks = script.evaluate(inputs)['checks']
            self.assertEqual([checks[key]['status'] for key in CHECK_NAMES[:4]], ['PASS'] * 4, name)

    def test_it_passes_with_other_loads(self):
        for off in (None, 0):
            inputs = with_other(on=99, off=off)
            inputs['devices'] = script.recommended_devices(inputs['devices'])
            self.assertEqual(script.evaluate(inputs)['status'], 'PASS')

    def test_it_can_be_pasted_as_options(self):
        plan = data('--preset', EARLY_AMP)['computed']['recommended_sequence']
        args = [part for field in ('power_on', 'power_off') for item in plan[field]
                for part in (script.option(field), f"{item['device']}:{item['at_s']}")]
        self.assertEqual(data('--preset', EARLY_AMP, *args)['status'], 'PASS')

    def test_pass_has_no_recommendations(self):
        self.assertEqual(data()['recommendations'], [])
        self.assertIn('None. The sequence can stay as it is.', text())

    def test_every_problem_has_a_remedy(self):
        for item in data('--all')['verifications']:
            for finding in findings(item):
                self.assertEqual(finding['remedy'] is None, finding['severity'] == 'PASS')

    def test_recommendations_are_not_repeated(self):
        found = data('--preset', EARLY_AMP)['recommendations']
        self.assertEqual(len(found), len(set(found)))


class ModuleValuesTest(Case):
    def test_start_limits(self):
        self.assertEqual(power_grounding_advisor.START_MULTIPLE, (3.0, 5.0))
        found = inrush()
        self.assertEqual((found['warn_above_amps'] / 15, found['fail_above_amps'] / 15),
                         power_grounding_advisor.START_MULTIPLE)

    def test_limiter_and_play_cap(self):
        self.assertEqual(script.NUMBERS['limiter_dbfs'][:2], audio_device.LIMITER_DB)
        self.assertEqual(script.WHOLE['play_cap_min'][:2], source_routing.PLAY_MINUTES)
        self.assertEqual((audio_device.LIMITER_DB, source_routing.PLAY_MINUTES[1]), ((-12.0, -0.1), 240))

    def test_loads_are_those_of_the_advisor(self):
        for preset in script.PRESETS.values():
            for item in preset['inputs']['devices']:
                if item['load']:
                    typical = power_grounding_advisor.LOAD_PRESETS[item['load']]
                    self.assertEqual((item['watts'], item['inrush_multiplier'], item['power_factor']),
                                     tuple(typical[key] for key in ('continuous_watts', 'inrush_multiplier',
                                                                    'power_factor')))

    def test_categories_fit_the_loads(self):
        categories = {**script.UPSTREAM, **script.AMPLIFIERS}
        self.assertLessEqual(set(categories.values()), set(power_grounding_advisor.AUDIO_CATEGORIES))
        for preset in script.PRESETS.values():
            for item in preset['inputs']['devices']:
                if item['load']:
                    self.assertEqual(categories[item['role']],
                                     power_grounding_advisor.LOAD_PRESETS[item['load']]['category'])

    def test_circuits_are_those_of_the_advisor(self):
        for name, circuit in power_grounding_advisor.CIRCUIT_PRESETS.items():
            inputs = data('--circuit', name)['inputs']
            self.assertEqual((inputs['voltage_v'], inputs['breaker_amps']),
                             (circuit['voltage_v'], circuit['breaker_amps']))

    def test_all_at_once_equals_the_advisor(self):
        inputs = inputs_of(DUAL)
        self.assertAlmostEqual(script.evaluate(inputs)['computed']['post_outage']['everything_at_once_amps'],
                               script.circuit_budget(inputs)['starting']['all_at_once_amps'], places=2)

    def test_the_advisor_also_switches_amplifiers_last(self):
        stages = [item['stage'] for item in script.circuit_budget(inputs_of(PDU))['power_on_sequence']]
        self.assertEqual(stages, ['sources', 'dac_dsp', 'dac_dsp', 'amplifiers', 'amplifiers', 'amplifiers'])


class InvalidInputTest(Case):
    def test_unknown_preset(self):
        for name in ('x', '', STRIP.upper(), STRIP[:-1]):
            self.refused('--preset', name, says='--preset')

    def test_not_a_number(self):
        for name in ('--dac-settle-s', '--amp-discharge-s', '--stagger-s', '--host-boot-s', '--voltage-v',
                     '--breaker-amps', '--limiter-dbfs'):
            for value in ('nan', 'inf', '-inf', 'x', ''):
                self.refused(name, value, says=name)

    def test_infinity_as_a_number(self):
        self.refused('--dac-settle-s', '1e999', says='must be a finite number')

    def test_negative_times(self):
        for name in ('--dac-settle-s', '--amp-discharge-s', '--stagger-s', '--host-boot-s'):
            self.refused(name, '-1', says=f'{name}: must be a finite number from 0')

    def test_negative_event_times(self):
        for name in ('--power-on', '--power-off'):
            self.refused(name, 'sub:-1', says=f'{name}: sub must be a finite number from 0 to 3600 s')

    def test_event_times_that_are_no_numbers(self):
        for value in ('sub:nan', 'sub:inf', 'sub:', 'sub', ':5', 'sub:1:2', ''):
            self.refused('--power-on', value, says='--power-on')

    def test_unknown_device(self):
        for name in ('--power-on', '--power-off', '--watts', '--inrush'):
            self.refused(name, 'tweeter:5', says=f"{name}: unknown device 'tweeter'")

    def test_the_same_device_twice(self):
        self.refused('--power-on', 'sub:40', '--power-on', 'sub:41', says='names the same device twice')

    def test_moved_past_the_longest_time(self):
        self.refused('--host-boot-s', '3600', '--dac-settle-s', '600', says='--power-on: sub must be')

    def test_breaker_out_of_range(self):
        for value in ('0', '4.9', '20.1', '-15'):
            self.refused('--breaker-amps', value, says='--breaker-amps: must be a finite number from 5 to 20 A')

    def test_voltage_out_of_range(self):
        for value in ('0', '99', '251'):
            self.refused('--voltage-v', value, says='--voltage-v')

    def test_watts_and_inrush_out_of_range(self):
        for name, value in (('--watts', '0'), ('--watts', '10001'), ('--inrush', '0.9'), ('--inrush', '31')):
            self.refused(name, f'sub:{value}', says=f'{name}: sub must be')

    def test_unknown_choices(self):
        for name, value in (('--restore-policy', 'maybe'), ('--circuit', 'us_30a_120v'), ('--format', 'yaml')):
            self.refused(name, value, says=name)

    def test_yes_or_no(self):
        for name in ('--boot-mute', '--host-ready-trigger'):
            self.refused(name, 'maybe', says='is not yes or no')

    def test_json_with_format_text(self):
        for args in ((), ('--all',), ('--list-presets',)):
            self.assertEqual(call(*args, '--json', '--format', 'text'),
                             (2, '', 'error: --json: cannot be combined with --format text\n'))

    def test_all_with_values(self):
        for args in (('--stagger-s', '2'), ('--boot-mute',), ('--power-on', 'sub:5')):
            self.refused('--all', *args, says='--all: cannot be combined')
            self.refused('--list-presets', *args, says='--list-presets: cannot be combined')

    def test_modes_exclude_each_other(self):
        self.refused('--all', '--preset', STRIP, says='not allowed with')
        self.refused('--all', '--list-presets', says='not allowed with')

    def test_unknown_option_abbreviation_and_argument(self):
        for args in (('--boost', '3'), ('--stagger', '2'), ('extra',)):
            self.refused(*args, says=args[0])

    def test_missing_value(self):
        self.refused('--stagger-s', says='--stagger-s')

    def test_control_characters_stay_on_one_line(self):
        self.refused('--preset', 'a\nb\x1b[31m\rc')
        self.assertNotIn('\x1b', call('--power-on', '\x1b[31m:5')[2])

    def test_the_process_exits_with_2(self):
        for args in (('--limiter-dbfs', '0'), ('--play-cap-min', '241', '--json')):
            done = run(*args)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertRegex(done.stderr, ONE_ERROR)


class ValidateTest(Case):
    def invalid(self, inputs, field):
        with self.assertRaises(script.PowerSequenceError) as caught:
            script.validate(inputs)
        self.assertEqual(caught.exception.field, field)

    def test_other_types(self):
        for field, value in (('voltage_v', True), ('breaker_amps', '15'), ('limiter_dbfs', float('nan')),
                             ('play_cap_min', 60.0), ('boot_mute', 1), ('host_ready_trigger', None),
                             ('restore_policy', ['on']), ('devices', None)):
            self.invalid(inputs_of(**{field: value}), field)

    def test_other_fields(self):
        for inputs in ({**inputs_of(), 'boost_db': 3}, {}, None, []):
            self.invalid(inputs, 'inputs')

    def test_needed_roles(self):
        for role in ('host_dsp', 'usb_dac'):
            inputs = inputs_of()
            inputs['devices'] = [item for item in inputs['devices'] if item['role'] != role]
            self.invalid(inputs, 'devices')

    def test_needs_an_amplifier(self):
        inputs = inputs_of()
        inputs['devices'] = inputs['devices'][:3]
        self.invalid(inputs, 'devices')

    def test_bad_devices(self):
        for field, value in (('name', 'host'), ('name', 'A b'), ('name', 5), ('role', 'amp'), ('role', None),
                             ('load', 'toaster'), ('quantity', 0), ('quantity', 1.0), ('quantity', 21)):
            inputs = inputs_of()
            inputs['devices'][-1][field] = value
            self.invalid(inputs, 'devices')

    def test_bad_numbers_of_a_device(self):
        for field, value in (('power_on', -1), ('power_on', float('nan')), ('power_off', None),
                             ('power_off', float('inf')), ('watts', 0), ('power_factor', 0.2), ('ready_after_s', '1')):
            inputs = inputs_of()
            inputs['devices'][-1][field] = value
            self.invalid(inputs, field)

    def test_too_many_devices(self):
        inputs = inputs_of()
        inputs['devices'] *= 4
        self.invalid(inputs, 'devices')

    def test_unknown_circuit(self):
        with self.assertRaises(script.PowerSequenceError):
            script.verify(STRIP, {'circuit': 'x'})


class OutputTest(Case):
    KEYS = ['schema_version', 'kind', 'read_only', 'applied', 'preset', 'description', 'status', 'exit_code',
            'overrides', 'inputs', 'checks', 'computed', 'recommendations', 'notes']

    def test_keys(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(list(result), self.KEYS)
            self.assertEqual(list(result['checks']), CHECK_NAMES)
            self.assertEqual(list(result['computed']),
                             ['sequence', 'delays', 'inrush', 'post_outage', 'recommended_sequence'])

    def test_header(self):
        result = data()
        self.assertEqual((result['schema_version'], result['kind'], result['read_only'], result['applied']),
                         (1, 'power_sequence_verification', True, False))

    def test_notes(self):
        notes = data()['notes']
        self.assertIn('ILLUSTRATIVE', notes['illustrative'])
        self.assertTrue(notes['safety'].startswith('Read-only: nothing was switched or changed.'))

    def test_findings(self):
        for item in data('--all')['verifications']:
            for check in item['checks'].values():
                self.assertEqual(list(check), ['title', 'status', 'findings'])
                self.assertTrue(check['findings'])
                for finding in check['findings']:
                    self.assertEqual(list(finding), ['severity', 'code', 'message', 'remedy'])
                    self.assertRegex(finding['code'], r'\A[A-Z][A-Z_]+\Z')

    def test_the_worst_finding_decides(self):
        for item in data('--all')['verifications']:
            for check in item['checks'].values():
                self.assertEqual(check['status'], script.worst(found['severity'] for found in check['findings']))
            self.assertEqual(item['status'], script.worst(check['status'] for check in item['checks'].values()))

    def test_fail_beats_warn(self):
        result = data('--preset', NO_MUTE, '--restore-policy', 'on')
        self.assertEqual((result['status'], codes(result, 'WARN')), ('FAIL', {'BOOT_MUTE_MISSING'}))

    def test_worst(self):
        self.assertEqual([script.worst(items) for items in ([], ['PASS', 'WARN'], ['FAIL', 'WARN', 'PASS'])],
                         ['PASS', 'WARN', 'FAIL'])

    def test_format_json_is_json(self):
        self.assertEqual(call('--format', 'json'), call('--json'))
        self.assertEqual(call('--format', 'json', '--json'), call('--json'))

    def test_format_text_is_the_default(self):
        self.assertEqual(call('--format', 'text'), call())

    def test_text_has_every_section(self):
        for name in EXPECTED:
            out = call('--preset', name)[1]
            places = [out.index(f'\n{number}. {title}: ') for number, title in enumerate(script.CHECKS.values(), 1)]
            places += [out.index('\nRecommendations:\n'), out.index('\nSTATUS: ')]
            self.assertEqual(places, sorted(places))

    def test_text_has_every_finding(self):
        for name in EXPECTED:
            out = text('--preset', name)
            for item in findings(data('--preset', name)):
                self.assertIn(f"[{item['severity']}] {item['code']}: {item['message']}", out)

    def test_text_is_plain_and_not_too_wide(self):
        for args in (('--all',), ('--list-presets',), *(('--preset', name) for name in EXPECTED)):
            out = call(*args)[1]
            self.assertTrue(out.isascii())
            self.assertLessEqual(max(map(len, out.splitlines())), script.WIDTH)

    def test_values_are_called_illustrative(self):
        for args in ((), ('--json',), ('--all',), ('--all', '--json'), ('--list-presets',), ('--help',)):
            self.assertIn('illustrative', call(*args)[1].lower())


class BrokenPipeTest(Case):
    def closed_reader(self, *args):
        """(exit status, stderr) with a reader that has gone before anything is written."""
        process = subprocess.Popen([sys.executable, str(SCRIPT), *args], cwd=ROOT, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE)
        process.stdout.close()
        with process.stderr:
            err = process.stderr.read()
        return process.wait(timeout=60), err

    def test_text(self):
        self.assertEqual(self.closed_reader(), (0, b''))

    def test_all_keeps_the_exit_status(self):
        self.assertEqual(self.closed_reader('--all', '--json'), (1, b''))

    def test_list_presets(self):
        self.assertEqual(self.closed_reader('--list-presets'), (0, b''))

    def test_help(self):
        self.assertEqual(self.closed_reader('--help'), (0, b''))

    def test_reader_stops_after_one_line(self):
        process = subprocess.Popen([sys.executable, str(SCRIPT), '--all', '--json'], cwd=ROOT,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(process.stdout.readline(), b'{\n')
        process.stdout.close()
        with process.stderr:
            self.assertEqual(process.stderr.read(), b'')
        self.assertEqual(process.wait(timeout=60), 1)


class ReadOnlyTest(Case):
    def test_writes_no_file_and_no_bytecode(self):
        folders = (SCRIPT.parent, ROOT / 'garage_audio')
        with tempfile.TemporaryDirectory() as folder:
            before = [sorted(path.rglob('*')) for path in folders]
            env = {'TMPDIR': folder, 'HOME': folder}
            for args in (('--json',), ('--all',), ('--preset', 'x')):
                run(*args, cwd=folder, env=env)
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertEqual([sorted(path.rglob('*')) for path in folders], before)

    def test_bytecode_is_off(self):
        self.assertIn('sys.dont_write_bytecode = True', SCRIPT.read_text(encoding='utf-8'))

    def test_opens_no_file_socket_or_process(self):
        with mock.patch('builtins.open', side_effect=AssertionError), \
                mock.patch('io.open', side_effect=AssertionError), \
                mock.patch('os.open', side_effect=AssertionError), \
                mock.patch.object(subprocess, 'Popen', side_effect=AssertionError), \
                mock.patch.object(socket, 'socket', side_effect=AssertionError):
            for args, code in (((), 0), (('--json',), 0), (('--all',), 1), (('--list-presets',), 0)):
                self.assertEqual(call(*args)[0], code)

    def test_imports_only_the_standard_library_and_garage_audio(self):
        found = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module.split('.')[0])
                self.assertFalse([alias.name for alias in node.names if alias.name.startswith('_')])
        self.assertLessEqual(found - {'garage_audio'}, set(sys.stdlib_module_names))
        self.assertFalse(found & {'socket', 'subprocess', 'urllib', 'http', 'tempfile', 'shutil'})


class HostValuesTest(Case):
    # Names of accounts and machines that are also plain words in a text.
    PLAIN_WORDS = {'root', 'user', 'runner', 'build', 'test', 'audio', 'garage', 'box', 'speaker', 'localhost', 'host'}

    def check(self, content):
        for folder in ('home', 'Users'):
            self.assertNotIn(f'/{folder}/', content)
        self.assertNotIn(str(ROOT), content)
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b', content))
        try:
            import pwd
            user = pwd.getpwuid(os.getuid()).pw_name
        except (ImportError, KeyError):             # another system, or an account without a name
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
        for args in ((), ('--json',), ('--all',), ('--all', '--json'), ('--list-presets',), ('--help',),
                     ('--preset', 'x')):
            self.check(''.join(call(*args)[1:]))

    def test_output_does_not_depend_on_the_account(self):
        done = run('--json', env={'HOME': '/nonexistent/sentinel', 'USER': 'sentinel', 'LOGNAME': 'sentinel'})
        self.assertEqual(done.stdout, call('--json')[1])


class HelpTest(Case):
    def test_exit_statuses(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        self.assertRegex(out, r'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')

    def test_every_option(self):
        out = call('--help')[1]
        for name in (*map(script.option, script.FIELDS), '--preset', '--all', '--list-presets', '--json', '--format'):
            self.assertRegex(out, rf'(?m)^  {name}\b')

    def test_every_preset(self):
        out = call('--help')[1]
        for name in EXPECTED:
            self.assertIn(f'\n  {name}: ', out)

    def test_the_examples_of_the_docstring_run(self):
        lines = re.findall(r'(?m)^  python3 examples/amp-sequencing/verify_power_sequence\.py ?(.*)$', script.__doc__)
        self.assertGreater(len(lines), 4)
        for line in lines:
            code, out, err = call(*line.split())
            self.assertIn(code, (0, 1))
            self.assertEqual((bool(out), err), (True, ''))


if __name__ == '__main__':
    unittest.main()
