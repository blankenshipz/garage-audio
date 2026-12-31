#!/usr/bin/env python3
"""Tests of verify_amp_load.py. Standard library only.

  python3 -m unittest discover -s examples/impedance-load -p 'test_*.py'
"""
import ast
import contextlib
import copy
import importlib.util
import io
import json
import math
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
SCRIPT = ROOT / 'examples' / 'impedance-load' / 'verify_amp_load.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import amp_matching, audio_config, audio_device, cabling_advisor, source_routing  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load('verify_amp_load', SCRIPT)

PAIR, SINGLE = 'pair-8ohm-parallel-shop', 'single-8ohm-bookshelf'
QUAD, KILLER = 'quad-8ohm-series-parallel', 'quad-8ohm-parallel-amp-killer'
BRIDGED, BRIDGED_BAD = 'bridged-8ohm-sub', 'bridged-4ohm-sub-overload'
LONG, TIGHT, MISMATCH = 'long-16awg-run', 'tight-margin-6ohm', 'series-mismatch-8-and-4'
UNSAFE = 'unsafe-limiter-and-play-cap'
# Preset: (status, exit status, the codes that are not PASS, the checks that are not PASS, Z_nom, Z_min, limit)
EXPECTED = {
    PAIR: ('PASS', 0, set(), set(), 4, 3.2, 2),
    SINGLE: ('PASS', 0, set(), set(), 8, 6.4, 4),
    QUAD: ('PASS', 0, set(), set(), 8, 6.4, 4),
    KILLER: ('FAIL', 1, {'LOAD_BELOW_AMP_MINIMUM', 'DAMPING_LOW'}, {'amplifier_load', 'cable'}, 2, 1.6, 4),
    BRIDGED: ('PASS', 0, set(), set(), 8, 6.4, 4),
    BRIDGED_BAD: ('FAIL', 1, {'LOAD_BELOW_AMP_MINIMUM'}, {'amplifier_load'}, 4, 3.2, 8),
    LONG: ('WARN', 0, {'CABLE_LOSS_HIGH', 'DAMPING_LOW'}, {'cable'}, 8, 6.4, 4),
    TIGHT: ('WARN', 0, {'LOAD_MARGIN_TIGHT'}, {'amplifier_load'}, 6, 4.3, 4),
    MISMATCH: ('WARN', 0, {'SERIES_MISMATCH'}, {'speaker_match'}, 12, 9.6, 4),
    UNSAFE: ('FAIL', 1, {'LIMITER_OUT_OF_RANGE', 'PLAY_CAP_OUT_OF_RANGE'}, {'dsp_safety'}, 8, 6.4, 4)}
CHECK_NAMES = ['amplifier_load', 'speaker_match', 'cable', 'power', 'dsp_safety']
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
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, timeout=60,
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


def figures(part, *args):
    return data(*args)['computed'][part]


def impedances(*args):
    found = figures('load', *args)
    return found['z_nom_ohm'], found['z_min_ohm']


def inputs_of(preset=PAIR, **values):
    return {**copy.deepcopy(script.PRESETS[preset]['inputs']), **values}


def wire_ohm(awg, feet):
    """Copper there and back, worked out here and not by the module."""
    diameter = 0.127e-3 * 92 ** ((36 - awg) / 39)
    return 2 * feet * 0.3048 * 1.724e-8 / (math.pi * diameter ** 2 / 4)


class Case(unittest.TestCase):
    maxDiff = None

    def refused(self, *args, says=''):
        for extra in ((), ('--json',)):
            code, out, err = call(*args, *extra)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ONE_ERROR)
            self.assertIn(says, err)

    def status(self, check, *args):
        return data(*args)['checks'][check]['status']

    def close(self, found, expected, places=5):
        for one, other in zip(found, expected, strict=True):
            self.assertAlmostEqual(one, other, places)


class PresetTest(Case):
    def check_preset(self, name):
        status, code, expected, checks, nominal, lowest, limit = EXPECTED[name]
        result = data('--preset', name)
        self.assertEqual((result['preset'], result['status'], result['exit_code']), (name, status, code))
        self.assertEqual(codes(result), expected)
        self.assertEqual({key for key, check in result['checks'].items() if check['status'] != 'PASS'}, checks)
        found = result['computed']['load']
        self.close((found['z_nom_ohm'], found['z_min_ohm'], found['amp_effective_min_ohm']), (nominal, lowest, limit))
        done = run('--preset', name)
        self.assertEqual((done.returncode, done.stderr), (code, ''))
        self.assertTrue(done.stdout.endswith(f'\nSTATUS: {status}\n'))

    def test_pair_in_parallel(self):
        self.check_preset(PAIR)

    def test_single(self):
        self.check_preset(SINGLE)

    def test_quad_series_parallel(self):
        self.check_preset(QUAD)

    def test_quad_parallel(self):
        self.check_preset(KILLER)

    def test_bridged_8_ohm(self):
        self.check_preset(BRIDGED)

    def test_bridged_4_ohm(self):
        self.check_preset(BRIDGED_BAD)

    def test_long_run(self):
        self.check_preset(LONG)

    def test_tight_margin(self):
        self.check_preset(TIGHT)

    def test_series_mismatch(self):
        self.check_preset(MISMATCH)

    def test_unsafe_limits(self):
        self.check_preset(UNSAFE)

    def test_the_table_is_complete(self):
        self.assertEqual(list(script.PRESETS), list(EXPECTED))
        self.assertEqual(len(EXPECTED), 10)
        self.assertEqual({value[0] for value in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_names_are_kebab_case(self):
        for name in script.PRESETS:
            self.assertRegex(name, r'\A[a-z0-9]+(-[a-z0-9]+)+\Z')
            self.assertNotIn(name, script.TOPOLOGIES)

    def test_every_preset_is_valid(self):
        for preset in script.PRESETS.values():
            script.validate(preset['inputs'])

    def test_both_quads_have_the_same_amplifier_and_speakers(self):
        one, other = inputs_of(QUAD), inputs_of(KILLER)
        self.assertEqual({key for key in one if one[key] != other[key]}, {'topology', 'speakers_per_string'})

    def test_default_preset(self):
        self.assertEqual(data(), data('--preset', PAIR))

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
        self.assertEqual((code, err, listing['kind'], listing['default']), (0, '', 'amp_load_presets', PAIR))
        self.assertEqual({item['preset']: (item['status'], item['exit_code']) for item in listing['presets']},
                         {name: value[:2] for name, value in EXPECTED.items()})


class ImpedanceTest(Case):
    def test_single(self):
        self.close(impedances('--preset', SINGLE, '--speaker-nom-ohm', 4), (4, 3.2))

    def test_two_in_parallel(self):
        self.close(impedances(), (4, 3.2))

    def test_three_in_parallel(self):
        self.close(impedances('--speakers', 3), (8 / 3, 6.4 / 3))

    def test_four_in_parallel(self):
        self.close(impedances('--speakers', 4), (2, 1.6))

    def test_two_4_ohm_in_parallel(self):
        self.close(impedances('--speaker-nom-ohm', 4), (2, 1.6))

    def test_two_in_series(self):
        self.close(impedances('--topology', 'series'), (16, 12.8))

    def test_five_in_series(self):
        self.close(impedances('--topology', 'series', '--speakers', 5), (40, 32))

    def test_four_in_series_parallel(self):
        self.close(impedances('--topology', 'series-parallel', '--speakers', 4), (8, 6.4))

    def test_six_in_strings_of_two(self):
        self.close(impedances('--preset', QUAD, '--speakers', 6), (16 / 3, 12.8 / 3))

    def test_six_in_strings_of_three(self):
        self.close(impedances('--preset', QUAD, '--speakers', 6, '--speakers-per-string', 3), (12, 9.6))

    def test_nine_in_strings_of_three(self):
        self.close(impedances('--preset', QUAD, '--speakers', 9, '--speakers-per-string', 3), (8, 6.4))

    def test_strings_are_reported(self):
        found = figures('load', '--preset', QUAD, '--speakers', 6)
        self.assertEqual((found['speakers_in_series'], found['parallel_strings']), (2, 3))

    def test_stated_dip_scales_the_network(self):
        self.close(impedances('--speaker-min-ohm', 5), (4, 2.5))
        self.close(impedances('--topology', 'series', '--speaker-min-ohm', 5), (16, 10))
        self.close(impedances('--preset', QUAD, '--speaker-min-ohm', 5), (8, 5))

    def test_assumed_dip_is_marked(self):
        self.assertTrue(figures('load')['z_min_assumed'])
        self.assertFalse(figures('load', '--speaker-min-ohm', 6.4)['z_min_assumed'])
        self.assertIn('assumed dip to 80% of nominal', text())
        self.assertIn('stated dip', text('--speaker-min-ohm', 6))

    def test_dip_equal_to_nominal(self):
        self.close(impedances('--speaker-min-ohm', 8), (4, 4))

    def test_different_speakers_in_parallel(self):
        self.close(impedances('--speaker-ohms', '8,4'), (8 / 3, 6.4 / 3))

    def test_different_speakers_in_series(self):
        self.close(impedances('--topology', 'series', '--speaker-ohms', '8,4,6'), (18, 14.4))

    def test_different_speakers_in_series_parallel(self):
        self.close(impedances('--topology', 'series-parallel', '--speaker-ohms', '8,4,8,4'), (6, 4.8))

    def test_equal_list_is_the_same_as_a_count(self):
        self.assertEqual(figures('load', '--speaker-ohms', '8,8'), figures('load'))

    def test_formulas_for_many_counts(self):
        for count in range(2, 13):
            for ohm in (2, 4, 6, 8, 16):
                self.close(impedances('--speakers', count, '--speaker-nom-ohm', ohm), (ohm / count, .8 * ohm / count))
                self.close(impedances('--topology', 'series', '--speakers', count, '--speaker-nom-ohm', ohm),
                           (ohm * count, .8 * ohm * count))


class LoadCheckTest(Case):
    def load_status(self, *args):
        return self.status('amplifier_load', *args)

    def test_exactly_the_minimum_warns_and_does_not_fail(self):
        self.assertEqual(self.load_status('--preset', TIGHT, '--speaker-min-ohm', 4), 'WARN')

    def test_just_below_the_minimum_fails(self):
        self.assertEqual(self.load_status('--preset', TIGHT, '--speaker-min-ohm', 3.999), 'FAIL')

    def test_exactly_1_15_times_passes(self):
        self.assertEqual(self.load_status('--preset', TIGHT, '--speaker-min-ohm', 4.6), 'PASS')

    def test_just_below_1_15_times_warns(self):
        self.assertEqual(self.load_status('--preset', TIGHT, '--speaker-min-ohm', 4.599), 'WARN')

    def test_only_the_dip_is_too_low(self):
        args = ('--preset', SINGLE, '--speaker-nom-ohm', 4)
        self.assertEqual(self.load_status(*args), 'FAIL')
        self.assertIn('The nominal 4.00 ohm are not, but the dip is below it.', text(*args))

    def test_even_the_nominal_is_too_low(self):
        self.assertIn('Even the nominal 2.00 ohm are below it.', text('--preset', KILLER))

    def test_repeating_fractions_on_the_limit_do_not_fail(self):
        self.assertEqual(self.load_status('--speakers', 3, '--amp-min-ohm', 6.4 / 3), 'WARN')

    def test_the_pair_fails_on_a_4_ohm_amplifier(self):
        self.assertEqual(self.load_status('--amp-min-ohm', 4), 'FAIL')

    def test_the_message_names_the_risk(self):
        self.assertIn('overheat, shut down or fail from overcurrent', text('--preset', KILLER))

    def test_tight_margin_advice(self):
        advice = ' '.join(data('--preset', TIGHT)['recommendations'])
        self.assertIn('temperature', advice)
        self.assertIn('limiter', advice)

    def test_safer_wiring_is_named(self):
        self.assertIn('--topology series-parallel --speakers-per-string 2', text('--preset', KILLER))
        self.assertIn('--topology series:', text('--amp-min-ohm', 4))

    def test_safer_wiring_passes(self):
        for args in (('--preset', KILLER), ('--amp-min-ohm', 4), ('--preset', KILLER, '--speakers', 6),
                     ('--speakers', 9, '--amp-min-ohm', 8)):
            advice = data(*args)['recommendations'][0]
            options = re.search(r'with (--topology .*?): that', advice)[1].split()
            self.assertEqual(self.load_status(*args, *options), 'PASS')

    def test_no_wiring_helps_a_single_speaker(self):
        self.assertIn('Use speakers with a higher impedance', data('--preset', BRIDGED_BAD)['recommendations'][0])

    def test_different_speakers_are_not_sent_into_series(self):
        advice = data('--speaker-ohms', '8,4', '--amp-min-ohm', 4)['recommendations'][0]
        self.assertNotIn('--topology', advice)

    def test_the_cable_is_no_protection(self):
        self.assertEqual(self.load_status('--preset', KILLER, '--awg', 18, '--length-ft', 1000), 'FAIL')

    def test_margin_ratio(self):
        self.assertAlmostEqual(figures('load', '--preset', TIGHT)['margin_ratio'], 1.075)


class BridgedTest(Case):
    def limit(self, *args):
        return figures('load', *args)['amp_effective_min_ohm']

    def test_4_ohm_stable_becomes_8(self):
        self.assertEqual(self.limit('--amp-mode', 'bridged-mono', '--amp-min-ohm', 4), 8)

    def test_2_ohm_stable_becomes_4(self):
        self.assertEqual(self.limit('--amp-mode', 'bridged-mono', '--amp-min-ohm', 2), 4)

    def test_8_ohm_becomes_16(self):
        self.assertEqual(self.limit('--amp-mode', 'bridged-mono', '--amp-min-ohm', 8), 16)

    def test_stereo_is_not_doubled(self):
        self.assertEqual(self.limit('--amp-mode', 'stereo', '--amp-min-ohm', 4), 4)

    def test_warning_limit_is_doubled_too(self):
        self.assertAlmostEqual(figures('load', '--preset', BRIDGED)['warn_below_ohm'], 4.6)

    def test_bridging_turns_a_good_load_into_a_fail(self):
        self.assertEqual(self.status('amplifier_load', '--preset', SINGLE), 'PASS')
        self.assertEqual(self.status('amplifier_load', '--preset', SINGLE, '--amp-mode', 'bridged-mono'), 'FAIL')

    def test_8_ohm_on_a_bridged_4_ohm_amplifier_without_a_dip(self):
        self.assertEqual(self.status('amplifier_load', '--preset', SINGLE, '--amp-mode', 'bridged-mono',
                                     '--speaker-min-ohm', 8), 'WARN')

    def test_stereo_does_not_save_the_4_ohm_sub_because_of_its_dip(self):
        self.assertEqual(self.status('amplifier_load', '--preset', BRIDGED_BAD, '--amp-mode', 'stereo'), 'FAIL')

    def test_the_text_explains_the_doubling(self):
        self.assertIn('8 ohm minimum of the bridged amplifier (2 x 4 ohm per channel)', text('--preset', BRIDGED_BAD))


class MismatchTest(Case):
    def match(self, *args):
        return self.status('speaker_match', *args)

    def test_different_in_series_warns(self):
        self.assertEqual(self.match('--topology', 'series', '--speaker-ohms', '8,4'), 'WARN')

    def test_equal_in_series_passes(self):
        self.assertEqual(self.match('--topology', 'series', '--speaker-ohms', '8,8'), 'PASS')
        self.assertEqual(self.match('--topology', 'series'), 'PASS')

    def test_different_in_parallel_passes(self):
        self.assertEqual(self.match('--speaker-ohms', '8,4'), 'PASS')

    def test_different_within_a_string_warns(self):
        result = data('--topology', 'series-parallel', '--speaker-ohms', '8,8,8,4')
        found = [item for item in findings(result) if item['code'] == 'SERIES_MISMATCH']
        self.assertEqual(len(found), 1)
        self.assertIn('String 2', found[0]['message'])

    def test_every_uneven_string_warns(self):
        result = data('--topology', 'series-parallel', '--speaker-ohms', '8,4,8,4')
        self.assertEqual([item['code'] for item in result['checks']['speaker_match']['findings']],
                         ['SERIES_MISMATCH'] * 2)

    def test_different_strings_of_equal_speakers_pass(self):
        self.assertEqual(self.match('--topology', 'series-parallel', '--speaker-ohms', '8,8,4,4'), 'PASS')

    def test_the_voltage_split_is_named(self):
        self.assertIn('8 ohm 67 %, 4 ohm 33 %', text('--preset', MISMATCH))

    def test_voltage_shares(self):
        speakers = figures('power', '--preset', MISMATCH)['speakers']
        self.close([item['voltage_share'] for item in speakers], (2 / 3, 1 / 3))

    def test_uniform_speakers_replace_the_list(self):
        result = data('--preset', MISMATCH, '--speaker-nom-ohm', 8)
        self.assertEqual((result['checks']['speaker_match']['status'], result['inputs']['speaker_ohms'],
                          result['inputs']['speakers']),
                         ('PASS', None, 2))


class CableTest(Case):
    def test_resistance_of_every_gauge(self):
        for awg in (10, 12, 14, 16, 18):
            found = figures('cable', '--awg', awg, '--length-ft', 50)
            self.assertAlmostEqual(found['r_wire_ohm'], wire_ohm(awg, 50), 5)

    def test_known_resistance_of_12_awg(self):
        """12 AWG copper has 1.588 ohm per 1000 ft of a single conductor."""
        self.assertAlmostEqual(figures('cable', '--awg', 12, '--length-ft', 500)['r_wire_ohm'], 1.588, 2)

    def test_resistance_grows_with_the_length(self):
        short, long = (figures('cable', '--length-ft', feet)['r_wire_ohm'] for feet in (10, 100))
        self.assertAlmostEqual(long, 10 * short, 4)

    def test_loss(self):
        for ohm in (4, 8):
            found = figures('cable', '--preset', LONG, '--speaker-nom-ohm', ohm)
            self.assertAlmostEqual(found['loss_db'], 20 * math.log10(1 + wire_ohm(16, 100) / ohm), 5)

    def test_loss_uses_the_impedance_of_the_network(self):
        found = figures('cable', '--preset', KILLER)
        self.assertAlmostEqual(found['loss_db'], 20 * math.log10(1 + wire_ohm(12, 30) / 2), 5)

    def test_the_amplifier_is_not_in_the_loss(self):
        self.assertEqual(figures('cable', '--amp-output-ohm', 1)['loss_db'], figures('cable')['loss_db'])

    def test_damping_factor(self):
        found = figures('cable', '--preset', LONG)
        self.assertAlmostEqual(found['damping_factor'], 8 / (0.08 + wire_ohm(16, 100)), 4)

    def test_default_output_impedance_is_that_of_amp_matching(self):
        default = amp_matching.calculate_cable_loss(14, 5)['cable']['amp_output_impedance_ohm']
        self.assertEqual(figures('cable')['r_amp_ohm'], default)

    def test_output_impedance_from_the_damping_factor(self):
        self.assertAlmostEqual(figures('cable', '--amp-damping-factor', 200)['r_amp_ohm'], 0.04)

    def test_stated_output_impedance(self):
        result = data('--amp-output-ohm', 0.02)
        self.assertEqual((result['computed']['cable']['r_amp_ohm'], result['inputs']['amp_damping_factor']),
                         (0.02, None))

    def test_loss_on_both_sides_of_the_limit(self):
        # 0.5 dB at 8 ohm is 0.4741 ohm.
        feet = (10 ** (0.5 / 20) - 1) * 8 / wire_ohm(16, 1)
        self.assertNotIn('CABLE_LOSS_HIGH', codes(data('--preset', LONG, '--length-ft', feet - .1)))
        self.assertIn('CABLE_LOSS_HIGH', codes(data('--preset', LONG, '--length-ft', feet + .1)))

    def test_damping_on_both_sides_of_the_limit(self):
        spare = 8 / 20 - wire_ohm(16, 15)
        args = ('--preset', SINGLE, '--amp-output-ohm')
        self.assertEqual(self.status('cable', *args, f'{spare:.10f}'), 'PASS')
        self.assertEqual(self.status('cable', *args, f'{spare + .001:.10f}'), 'WARN')

    def test_loss_and_damping_only_warn(self):
        self.assertEqual(self.status('cable', '--preset', LONG, '--awg', 18, '--length-ft', 3000), 'WARN')

    def test_recommended_gauge_fixes_the_run(self):
        advice = data('--preset', LONG)['recommendations']
        self.assertEqual(advice, ['Use 12 AWG or thicker for this run.'])
        self.assertEqual(self.status('cable', '--preset', LONG, '--awg', 12), 'PASS')
        self.assertEqual(self.status('cable', '--preset', LONG, '--awg', 14), 'WARN')

    def test_too_long_for_any_gauge(self):
        self.assertIn('move the amplifier closer', text('--preset', LONG, '--length-ft', 1000))

    def test_amplifier_with_a_high_output_impedance(self):
        self.assertIn('Even without a cable the damping factor is too low',
                      text('--preset', SINGLE, '--amp-output-ohm', 2))

    def test_agrees_with_the_cabling_advisor(self):
        found = figures('cable', '--preset', LONG)
        other = cabling_advisor.evaluate_speaker_run({
            'awg': 16, 'conductor': 'copper', 'length_ft': 100.0, 'nominal_impedance_ohm': 8.0,
            'amp_damping_factor': 100.0})
        self.assertAlmostEqual(found['r_wire_ohm'], other['round_trip_resistance_ohm'], 5)
        self.assertAlmostEqual(found['damping_factor'], other['damping_factor_speaker'], 3)


class PowerTest(Case):
    def power(self, watts, *args):
        """The findings for a single speaker of 100 W RMS."""
        return data('--preset', SINGLE, '--speaker-rms-watts', 100, '--amp-watts', watts, *args)['checks']['power']

    def test_equal_speakers_share_equally(self):
        for topology in ('parallel', 'series', 'series-parallel'):
            speakers = figures('power', '--topology', topology, '--speakers', 4, '--amp-watts', 100)['speakers']
            self.assertEqual([item['watts'] for item in speakers], [25] * 4)

    def test_in_series_the_higher_impedance_gets_more(self):
        speakers = figures('power', '--preset', MISMATCH, '--amp-watts', 60)['speakers']
        self.close([item['watts'] for item in speakers], (40, 20), 3)

    def test_in_parallel_the_lower_impedance_gets_more(self):
        speakers = figures('power', '--speaker-ohms', '8,4', '--amp-watts', 60)['speakers']
        self.close([item['watts'] for item in speakers], (20, 40), 3)

    def test_strings_share_by_their_impedance(self):
        speakers = figures('power', '--topology', 'series-parallel', '--speaker-ohms', '8,8,4,4', '--amp-watts',
                           60)['speakers']
        self.close([item['watts'] for item in speakers], (10, 10, 20, 20), 3)
        self.assertEqual([item['string'] for item in speakers], [1, 1, 2, 2])

    def test_shares_add_up(self):
        for size, ohms in ((1, [8, 4, 6]), (3, [8, 4, 6]), (2, [8, 4, 6, 16])):
            self.assertAlmostEqual(sum(item[2] for item in script.shares(ohms, size)), 1)

    def test_exactly_1_5_times_passes(self):
        self.assertEqual(self.power(150)['status'], 'PASS')

    def test_above_1_5_times_warns(self):
        found = self.power(150.1)
        self.assertEqual((found['status'], found['findings'][0]['code']), ('WARN', 'OVERPOWERED'))

    def test_exactly_4_times_warns(self):
        self.assertEqual(self.power(400)['status'], 'WARN')

    def test_above_4_times_fails(self):
        found = self.power(400.1)
        self.assertEqual((found['status'], found['findings'][0]['code']), ('FAIL', 'OVERPOWERED'))

    def test_exactly_half_passes(self):
        self.assertEqual(self.power(50)['status'], 'PASS')

    def test_below_half_warns_of_clipping(self):
        found = self.power(49.9)
        self.assertEqual((found['status'], found['findings'][0]['code']), ('WARN', 'UNDERPOWERED_CLIPPING_RISK'))

    def test_the_most_loaded_speaker_decides(self):
        found = data('--speaker-ohms', '8,4', '--amp-watts', 150, '--speaker-rms-watts', 60)
        self.assertEqual(found['checks']['power']['status'], 'WARN')
        self.assertAlmostEqual(found['computed']['power']['highest_ratio'], 100 / 60, 5)
        self.assertAlmostEqual(found['computed']['power']['lowest_ratio'], 50 / 60, 5)

    def test_text_lists_different_speakers(self):
        self.assertIn('Speaker 1 8 ohm, 33.3 W of 60 W RMS Speaker 2 4 ohm, 16.7 W', text('--preset', MISMATCH))


class LimiterTest(Case):
    def limiter(self, value):
        return data('--limiter-dbfs', value)

    def test_both_ends_pass(self):
        for value in ('-12', '-12.0', '-0.1', '-6'):
            self.assertEqual(self.limiter(value)['status'], 'PASS')

    def test_just_above_fails(self):
        for value in ('-0.0999999', '-0.05', '0', '3'):
            result = self.limiter(value)
            self.assertEqual((codes(result), result['exit_code']), ({'LIMITER_OUT_OF_RANGE'}, 1))

    def test_just_below_fails(self):
        for value in ('-12.0000001', '-12.1', '-60'):
            self.assertEqual(codes(self.limiter(value), 'FAIL'), {'LIMITER_OUT_OF_RANGE'})

    def test_impossible_values_are_invalid(self):
        for value in ('24.1', '100', '-120.1'):
            self.refused('--limiter-dbfs', value, says='--limiter-dbfs')

    def test_the_process_exits_with_1(self):
        done = run('--limiter-dbfs', '0')
        self.assertEqual((done.returncode, done.stderr), (1, ''))


class EqTest(Case):
    def test_no_gain_and_cuts_pass(self):
        for value in ('0', '-0.0', '-3', '-12'):
            self.assertEqual(data('--eq-gain-db', value)['status'], 'PASS')

    def test_any_boost_fails(self):
        for value in ('0.0001', '0.1', '6'):
            result = data('--eq-gain-db', value)
            self.assertEqual((codes(result), result['exit_code']), ({'EQ_BOOST'}, 1))

    def test_too_deep_a_cut_warns(self):
        self.assertEqual(codes(data('--eq-gain-db', '-12.1'), 'WARN'), {'EQ_CUT_TOO_DEEP'})

    def test_impossible_values_are_invalid(self):
        self.refused('--eq-gain-db', '25', says='--eq-gain-db')

    def test_no_minus_zero(self):
        self.assertNotIn('-0 dB is', text('--eq-gain-db', '-0'))


class PlayCapTest(Case):
    def test_both_ends_pass(self):
        for value in (1, 60, 240):
            self.assertEqual(data('--play-cap-min', value)['status'], 'PASS')

    def test_241_fails(self):
        result = data('--play-cap-min', 241)
        self.assertEqual((codes(result), result['exit_code']), ({'PLAY_CAP_OUT_OF_RANGE'}, 1))

    def test_0_fails(self):
        self.assertEqual(codes(data('--play-cap-min', 0), 'FAIL'), {'PLAY_CAP_OUT_OF_RANGE'})

    def test_impossible_values_are_invalid(self):
        for value in ('-1', '10081', '240.5', '1e2'):
            self.refused('--play-cap-min', value, says='--play-cap-min')


class CompareTest(Case):
    def test_two_presets(self):
        result = data('--compare', KILLER, QUAD)
        self.assertEqual((result['kind'], result['names'], result['status']),
                         ('amp_load_comparison', [KILLER, QUAD], 'FAIL'))
        self.assertEqual((result['a']['status'], result['b']['status']), ('FAIL', 'PASS'))

    def test_the_sides_are_the_single_results(self):
        result = data('--compare', KILLER, QUAD)
        self.assertEqual(result['a'], data('--preset', KILLER))
        self.assertEqual(result['b'], data('--preset', QUAD))

    def test_difference(self):
        difference = data('--compare', KILLER, QUAD)['difference']
        self.assertEqual(list(difference), list(script.COMPARED))
        self.close((difference['z_nom_ohm'], difference['z_min_ohm'], difference['margin_ratio']), (6, 4.8, 1.2))

    def test_the_other_way_round_changes_the_sign(self):
        one, other = (data('--compare', *names)['difference'] for names in ((KILLER, QUAD), (QUAD, KILLER)))
        self.assertEqual(one, {key: -value for key, value in other.items()})

    def test_with_itself(self):
        self.assertEqual(set(data('--compare', QUAD, QUAD)['difference'].values()), {0})

    def test_worst_side_decides_the_exit_status(self):
        self.assertEqual(data('--compare', SINGLE, LONG)['status'], 'WARN')
        self.assertEqual(data('--compare', SINGLE, QUAD)['status'], 'PASS')
        self.assertEqual(data('--compare', QUAD, UNSAFE)['exit_code'], 1)

    def test_topologies_of_a_preset(self):
        result = data('--preset', QUAD, '--compare', 'parallel', 'series-parallel')
        self.assertEqual([result[side]['computed']['load']['z_nom_ohm'] for side in 'ab'], [2, 8])
        self.assertEqual([result[side]['preset'] for side in 'ab'], [QUAD, QUAD])
        self.assertTrue(result['same_amplifier'])

    def test_topologies_of_the_default_preset(self):
        result = data('--compare', 'parallel', 'series')
        self.assertEqual([result[side]['computed']['load']['z_nom_ohm'] for side in 'ab'], [4, 16])

    def test_a_topology_takes_the_values_of_the_other_preset(self):
        self.assertEqual(data('--compare', KILLER, 'series-parallel')['b']['computed'],
                         data('--preset', QUAD)['computed'])

    def test_options_apply_to_both_sides(self):
        result = data('--compare', KILLER, QUAD, '--amp-min-ohm', 1)
        self.assertEqual([result[side]['inputs']['amp_min_ohm'] for side in 'ab'], [1, 1])
        self.assertEqual(result['a']['checks']['amplifier_load']['status'], 'PASS')

    def test_string_size_is_only_for_the_side_that_has_strings(self):
        result = data('--compare', 'parallel', 'series-parallel', '--speakers', 6, '--speakers-per-string', 3)
        self.assertEqual([result[side]['inputs']['speakers_per_string'] for side in 'ab'], [None, 3])

    def test_different_amplifiers_are_noted(self):
        result = data('--compare', BRIDGED, BRIDGED_BAD)
        self.assertFalse(result['same_amplifier'])
        self.assertIn('do not have the same amplifier', result['notes']['changes'][0])

    def test_equal_watts_are_noted(self):
        self.assertIn('Both sides count with 120 W', text('--compare', KILLER, QUAD))

    def test_text(self):
        code, out, err = call('--compare', KILLER, QUAD)
        self.assertEqual((code, err), (1, ''))
        self.assertRegex(out, r'(?m)^  Z_nom +2\.00 ohm +8\.00 ohm +\+6\.00 ohm$')
        self.assertRegex(out, r'(?m)^  STATUS +FAIL +PASS$')
        self.assertIn(f'\nA: {KILLER}: ', out)
        self.assertIn(f'\nB: {QUAD}: ', out)
        self.assertTrue(out.endswith('\nWORST STATUS: FAIL\n'))

    def test_as_a_process(self):
        done = run('--compare', KILLER, QUAD, '--json')
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertEqual(strict_json(done.stdout), data('--compare', KILLER, QUAD))

    def test_unknown_name(self):
        self.refused('--compare', QUAD, 'nonsense', says="--compare: 'nonsense'")

    def test_one_name_only(self):
        self.refused('--compare', QUAD, says='--compare')

    def test_preset_without_a_topology(self):
        self.refused('--preset', PAIR, '--compare', QUAD, KILLER, says='--preset')

    def test_topology_twice(self):
        self.refused('--compare', 'parallel', 'series', '--topology', 'series', says='--topology')

    def test_topology_that_does_not_fit(self):
        self.refused('--compare', 'parallel', 'series-parallel', says='--speakers')

    def test_not_with_the_other_modes(self):
        self.refused('--all', '--compare', QUAD, KILLER, says='--compare')
        self.refused('--list-presets', '--compare', QUAD, KILLER, says='--compare')


class OverrideTest(Case):
    def test_overrides_are_reported(self):
        result = data('--awg', 10, '--length-ft', 40)
        self.assertEqual(result['overrides'], {'awg': 10, 'length_ft': 40})
        self.assertEqual((result['inputs']['awg'], result['inputs']['length_ft']), (10, 40))
        self.assertIn('Overrides: --awg 10 --length-ft 40', text('--awg', 10, '--length-ft', 40))

    def test_no_overrides(self):
        self.assertEqual(data()['overrides'], {})
        self.assertNotIn('Overrides:', text())

    def test_every_option_reaches_the_inputs(self):
        for name, value in (('speakers', 3), ('speaker_nom_ohm', 6.0), ('speaker_min_ohm', 5.5),
                            ('speaker_rms_watts', 80.0), ('amp_mode', 'bridged-mono'), ('amp_min_ohm', 3.0),
                            ('amp_watts', 90.0), ('amp_damping_factor', 300.0), ('amp_output_ohm', 0.1), ('awg', 16),
                            ('length_ft', 12.5), ('limiter_dbfs', -3.0), ('eq_gain_db', -2.0), ('play_cap_min', 90),
                            ('topology', 'series'), ('speaker_ohms', [8.0, 4.0])):
            given = '8,4' if name == 'speaker_ohms' else value
            self.assertEqual(data(script.option(name), given)['inputs'][name], value)

    def test_leaving_series_parallel_drops_the_string_size(self):
        self.assertIsNone(data('--preset', QUAD, '--topology', 'series')['inputs']['speakers_per_string'])

    def test_stale_watts_are_noted(self):
        notes = data('--topology', 'series')['notes']['changes']
        self.assertEqual(len(notes), 1)
        self.assertIn('--amp-watts', notes[0])
        self.assertEqual(data('--topology', 'series', '--amp-watts', 30)['notes']['changes'], [])

    def test_a_new_nominal_drops_the_stated_dip(self):
        result = data('--preset', TIGHT, '--speaker-nom-ohm', 8)
        self.assertIsNone(result['inputs']['speaker_min_ohm'])
        self.assertIn('stated dip', result['notes']['changes'][0])

    def test_presets_are_not_changed(self):
        before = copy.deepcopy(script.PRESETS)
        for args in (('--speaker-ohms', '8,4'), ('--preset', MISMATCH, '--speaker-nom-ohm', 4), ('--all',)):
            call(*args)
        self.assertEqual(script.PRESETS, before)


class ModuleValuesTest(Case):
    def test_safety_limits_are_those_of_garage_audio(self):
        self.assertIs(script.LIMITER_DB, audio_device.LIMITER_DB)
        self.assertIs(script.PLAY_MINUTES, source_routing.PLAY_MINUTES)
        self.assertIs(script.EQ_LIMITS, audio_config.EQ_LIMITS)

    def test_values_of_the_safety_limits(self):
        self.assertEqual((script.LIMITER_DB, script.PLAY_MINUTES, script.EQ_LIMITS['gain']),
                         ((-12.0, -0.1), (1, 240), (-12, 0)))

    def test_advisor_limits(self):
        self.assertEqual((amp_matching.MIN_IMPEDANCE_RATIO, amp_matching.OVERPOWER_RATIO,
                          amp_matching.UNDERPOWER_RATIO, cabling_advisor.MAX_LOSS_DB), (0.8, (1.5, 4.0), 0.5, 0.5))

    def test_topologies_are_the_wirings_of_the_advisor(self):
        self.assertEqual({name.replace('-', '_') for name in script.TOPOLOGIES} - {'single'},
                         set(amp_matching.WIRING_MODES))


class InvalidInputTest(Case):
    def test_unknown_preset(self):
        self.refused('--preset', 'nonsense', says='--preset')

    def test_not_a_number(self):
        for value in ('nan', 'inf', 'abc', '', '1e999', '0x10', '1_0'):
            for name in ('--speaker-nom-ohm', '--amp-min-ohm', '--amp-watts', '--length-ft', '--limiter-dbfs',
                         '--eq-gain-db'):
                self.refused(name, value, says=name)

    def test_minus_infinity(self):
        self.refused('--limiter-dbfs=-inf', says='--limiter-dbfs')

    def test_zero_and_negative(self):
        for name in ('--speaker-nom-ohm', '--speaker-min-ohm', '--amp-min-ohm', '--amp-watts', '--speaker-rms-watts',
                     '--length-ft', '--amp-output-ohm', '--amp-damping-factor', '--speakers'):
            for value in ('0', '-1'):
                self.refused(name, value, says=name)

    def test_too_large(self):
        for name, value in (('--speaker-nom-ohm', 1001), ('--amp-min-ohm', 8.1), ('--amp-watts', 20001),
                            ('--length-ft', 3281), ('--speakers', 65)):
            self.refused(name, value, says=name)

    def test_unknown_gauge(self):
        for value in ('13', '20', '8', '-2', '12.0'):
            self.refused('--awg', value, says='--awg')

    def test_unknown_choices(self):
        self.refused('--topology', 'star', says='--topology')
        self.refused('--topology', 'series_parallel', says='--topology')
        self.refused('--amp-mode', 'bridged', says='--amp-mode')

    def test_counts_that_do_not_fit_the_topology(self):
        self.refused('--topology', 'single', says='--speakers')
        self.refused('--preset', SINGLE, '--speakers', 2, says='--speakers')
        self.refused('--speakers', 1, says='--speakers')
        self.refused('--topology', 'series', '--speakers', 1, says='--speakers')

    def test_series_parallel_needs_full_strings(self):
        for count in (1, 2, 3, 5, 7):
            self.refused('--preset', QUAD, '--speakers', count, says='--speakers')
        self.refused('--preset', QUAD, '--speakers-per-string', 3, says='--speakers')
        self.refused('--preset', QUAD, '--speakers-per-string', 4, says='--speakers')

    def test_a_string_has_two_or_more(self):
        self.refused('--preset', QUAD, '--speakers-per-string', 1, says='--speakers-per-string')

    def test_string_size_without_strings(self):
        self.refused('--speakers-per-string', 2, says='--speakers-per-string')

    def test_dip_above_nominal(self):
        self.refused('--speaker-min-ohm', 8.1, says='--speaker-min-ohm')

    def test_list_with_the_options_for_equal_speakers(self):
        for name in ('--speakers', '--speaker-nom-ohm', '--speaker-min-ohm'):
            self.refused('--speaker-ohms', '8,4', name, 2, says='--speaker-ohms')

    def test_bad_lists(self):
        for value in ('8,', ',', '8;4', '8,nan', '8,0', '8,-4', '8,2000', ','.join(['8'] * 65)):
            self.refused('--speaker-ohms', value)

    def test_list_that_does_not_fit_the_topology(self):
        self.refused('--speaker-ohms', '8')
        self.refused('--topology', 'series-parallel', '--speaker-ohms', '8,8,4')

    def test_count_alone_on_a_preset_with_a_list(self):
        self.refused('--preset', MISMATCH, '--speakers', 3, says='--speaker-nom-ohm')

    def test_damping_factor_and_output_impedance(self):
        self.refused('--amp-damping-factor', 100, '--amp-output-ohm', 0.1, says='--amp-output-ohm')

    def test_network_that_makes_no_sense(self):
        self.refused('--speakers', 64, '--speaker-nom-ohm', 1, says='network')
        self.refused('--topology', 'series', '--speakers', 64, '--speaker-nom-ohm', 100, says='network')

    def test_json_with_format_text(self):
        code, out, err = call('--json', '--format', 'text')
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, ONE_ERROR)

    def test_all_and_list_with_values(self):
        self.refused('--all', '--awg', 12, says='--all')
        self.refused('--list-presets', '--awg', 12, says='--list-presets')

    def test_modes_exclude_each_other(self):
        self.refused('--all', '--list-presets')
        self.refused('--preset', PAIR, '--all')

    def test_abbreviation_unknown_option_and_argument(self):
        for args in (('--speak', '2'), ('--list',), ('--boost', '3'), ('extra',)):
            self.refused(*args, says=args[0])

    def test_missing_value(self):
        self.refused('--awg', says='--awg')

    def test_control_characters_stay_on_one_line(self):
        self.refused('--preset', 'a\nb\x1b[31m\rc')
        self.refused('--compare', 'a\nb\x1b[31m', QUAD)
        self.assertNotIn('\x1b', call('--compare', '\x1b[31m', QUAD)[2])

    def test_the_process_exits_with_2(self):
        for args in (('--speakers', 0), ('--amp-watts', 'nan', '--json'), ('--compare', 'x', 'y')):
            done = run(*args)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertRegex(done.stderr, ONE_ERROR)


class ValidateTest(Case):
    def invalid(self, inputs, field):
        with self.assertRaises(script.AmpLoadError) as caught:
            script.validate(inputs)
        self.assertEqual(caught.exception.field, field)

    def test_other_types(self):
        for field, value in (('amp_min_ohm', True), ('awg', '12'), ('awg', 12.0), ('limiter_dbfs', float('nan')),
                             ('play_cap_min', 60.0), ('topology', ['series']), ('amp_mode', None), ('speakers', True),
                             ('speaker_ohms', (8.0, 8.0)), ('amp_watts', None), ('speaker_nom_ohm', None),
                             ('amp_damping_factor', None)):
            self.invalid(inputs_of(**{field: value}), field)

    def test_other_fields(self):
        for inputs in ({**inputs_of(), 'boost_db': 3}, {}, None, []):
            self.invalid(inputs, 'inputs')

    def test_unknown_preset_and_override(self):
        for args, field in ((('nonsense',), 'preset'), ((PAIR, {'boost_db': 3}), 'overrides')):
            with self.assertRaises(script.AmpLoadError) as caught:
                script.verify(*args)
            self.assertEqual(caught.exception.field, field)


class OutputTest(Case):
    HEADER = ['schema_version', 'kind', 'read_only', 'applied', 'status', 'exit_code']

    def test_keys(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(list(result), [*self.HEADER, 'preset', 'description', 'overrides', 'inputs', 'checks',
                                            'computed', 'recommendations', 'notes'])
            self.assertEqual(list(result['checks']), CHECK_NAMES)
            self.assertEqual(list(result['computed']), ['load', 'cable', 'power'])

    def test_keys_of_all_and_compare(self):
        self.assertEqual(list(data('--all')), [*self.HEADER, 'notes', 'verifications'])
        self.assertEqual(list(data('--compare', QUAD, KILLER)),
                         [*self.HEADER, 'names', 'same_amplifier', 'a', 'b', 'difference', 'notes'])

    def test_header(self):
        for args, kind in (((), 'amp_load_verification'), (('--all',), 'amp_load_verifications')):
            result = data(*args)
            self.assertEqual((result['schema_version'], result['kind'], result['read_only'], result['applied']),
                             (1, kind, True, False))

    def test_findings(self):
        for item in data('--all')['verifications']:
            for check in item['checks'].values():
                self.assertEqual(list(check), ['title', 'status', 'findings'])
                self.assertTrue(check['findings'])
                for finding in check['findings']:
                    self.assertEqual(list(finding), ['severity', 'code', 'message', 'remedy'])
                    self.assertRegex(finding['code'], r'\A[A-Z][A-Z_]+\Z')
                    self.assertEqual(finding['remedy'] is None, finding['severity'] == 'PASS')

    def test_the_worst_finding_decides(self):
        for item in data('--all')['verifications']:
            for check in item['checks'].values():
                self.assertEqual(check['status'], script.worst(found['severity'] for found in check['findings']))
            self.assertEqual(item['status'], script.worst(check['status'] for check in item['checks'].values()))

    def test_fail_beats_warn(self):
        result = data('--preset', LONG, '--limiter-dbfs', 0)
        self.assertEqual((result['status'], codes(result, 'WARN')), ('FAIL', {'CABLE_LOSS_HIGH', 'DAMPING_LOW'}))

    def test_worst(self):
        self.assertEqual([script.worst(items) for items in ([], ['PASS', 'WARN'], ['FAIL', 'WARN', 'PASS'])],
                         ['PASS', 'WARN', 'FAIL'])

    def test_recommendations_are_not_repeated(self):
        for item in data('--all')['verifications']:
            self.assertEqual(len(item['recommendations']), len(set(item['recommendations'])))
            self.assertEqual(bool(item['recommendations']), item['status'] != 'PASS')

    def test_format(self):
        self.assertEqual(call('--format', 'json'), call('--json'))
        self.assertEqual(call('--format', 'json', '--json'), call('--json'))
        self.assertEqual(call('--format', 'text'), call())

    def test_text_has_every_section_and_finding(self):
        for name in EXPECTED:
            out, flat = call('--preset', name)[1], text('--preset', name)
            places = [out.index(f'\n{number}. {title}: ') for number, title in enumerate(script.CHECKS.values(), 1)]
            places += [out.index('\nRecommendations:\n'), out.index('\nSTATUS: ')]
            self.assertEqual(places, sorted(places))
            for item in findings(data('--preset', name)):
                self.assertIn(f"[{item['severity']}] {item['code']}: {item['message']}", flat)

    def test_text_is_plain_and_not_too_wide(self):
        for args in (('--all',), ('--list-presets',), ('--compare', KILLER, QUAD),
                     *(('--preset', name) for name in EXPECTED)):
            out = call(*args)[1]
            self.assertTrue(out.isascii())
            self.assertLessEqual(max(map(len, out.splitlines())), script.WIDTH)

    def test_values_are_called_illustrative(self):
        for args in ((), ('--json',), ('--all',), ('--all', '--json'), ('--list-presets',), ('--help',),
                     ('--compare', QUAD, KILLER)):
            self.assertIn('illustrative', call(*args)[1].lower())

    def test_safety_note(self):
        self.assertTrue(data()['notes']['safety'].startswith('Read-only: nothing was played or changed.'))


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

    def test_fail_keeps_the_exit_status(self):
        self.assertEqual(self.closed_reader('--preset', KILLER), (1, b''))

    def test_all_keeps_the_exit_status(self):
        self.assertEqual(self.closed_reader('--all', '--json'), (1, b''))

    def test_compare_keeps_the_exit_status(self):
        self.assertEqual(self.closed_reader('--compare', KILLER, QUAD), (1, b''))

    def test_list_presets_and_help(self):
        self.assertEqual(self.closed_reader('--list-presets'), (0, b''))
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
            for args in (('--json',), ('--all',), ('--compare', KILLER, QUAD), ('--preset', 'x')):
                run(*args, cwd=folder, env=env)
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertEqual([sorted(path.rglob('*')) for path in folders], before)

    def test_opens_no_file_socket_or_process(self):
        with mock.patch('builtins.open', side_effect=AssertionError), \
                mock.patch('io.open', side_effect=AssertionError), \
                mock.patch('os.open', side_effect=AssertionError), \
                mock.patch.object(subprocess, 'Popen', side_effect=AssertionError), \
                mock.patch.object(socket, 'socket', side_effect=AssertionError):
            for args, code in (((), 0), (('--json',), 0), (('--all',), 1), (('--list-presets',), 0),
                               (('--compare', KILLER, QUAD), 1)):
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
                     ('--compare', KILLER, QUAD), ('--preset', 'x')):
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
        for name in (*map(script.option, script.FIELDS), '--preset', '--all', '--list-presets', '--compare', '--json',
                     '--format'):
            self.assertRegex(out, rf'(?m)^  {name}\b')

    def test_every_input_has_an_option(self):
        self.assertEqual(set(script.FIELDS), set(script.BASE))

    def test_every_preset(self):
        out = call('--help')[1]
        for name in EXPECTED:
            self.assertIn(f'\n  {name}: ', out)

    def test_the_mismatch_warning_is_documented(self):
        self.assertIn('different speakers in one series string warn', ' '.join(call('--help')[1].split()))

    def test_the_examples_of_the_docstring_run(self):
        lines = re.findall(r'(?m)^  python3 examples/impedance-load/verify_amp_load\.py ?(.*)$', script.__doc__)
        self.assertGreater(len(lines), 6)
        for line in lines:
            code, out, err = call(*line.split())
            self.assertIn(code, (0, 1))
            self.assertEqual((bool(out), err), (True, ''))


if __name__ == '__main__':
    unittest.main()
