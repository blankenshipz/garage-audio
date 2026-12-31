#!/usr/bin/env python3
"""Tests of audit_noise_floor.py. Standard library only.

  python3 -m unittest discover -s examples/noise-floor -p 'test_*.py' -v

What the script prints is compared with what the two advisors return for the same inputs. All values are made up.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
import contextlib
import functools
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'noise-floor' / 'audit_noise_floor.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import feedback_margin_advisor  # noqa: E402
from garage_audio import gain_staging as gain  # noqa: E402
from garage_audio import noise_floor_advisor as noise  # noqa: E402

EXPECTED = {
    'quiet-studio-monitors-pass': 'PASS', 'nearfield-workbench-desk-pass': 'PASS', 'analog-pad-fix-pass': 'PASS',
    'high-gain-rca-hiss-warn': 'WARN', 'horn-low-dynamic-range-warn': 'WARN', 'hot-rca-bookshelf-warn': 'WARN',
    'digital-volume-open-bay-warn': 'WARN', 'open-bay-pa-warn': 'WARN', 'ground-loop-hot-input-fail': 'FAIL',
    'compressor-running-pa-fail': 'FAIL'}
QUIET, DESK, PAD, RCA, HORN, HOT, DIGITAL, BAY, LOOP, COMPRESSOR = EXPECTED
KEYS = {
    'schema_version', 'tool', 'read_only', 'applied', 'live_sound_changed', 'measured', 'status', 'exit_code', 'preset',
    'preset_description', 'replaced', 'inputs', 'gain_staging', 'noise_floor', 'derived', 'audits', 'findings',
    'not_judged', 'recommendations', 'values_note', 'safety_note'}
DERIVED_NUMBERS = {
    'system_noise_db', 'system_snr_db', 'listening_minus_hiss_db', 'hiss_minus_background_db', 'chain_snr_db',
    'max_clean_level_db', 'headroom_above_listening_db'}
NUMBER_OPTIONS = (
    '--dac-max-vrms', '--dac-max-dbu', '--dac-dynamic-range-db', '--digital-trim-db', '--limiter-ceiling-db',
    '--analog-pad-db', '--amp-sensitivity-vrms', '--amp-gain-db', '--speaker-sensitivity', '--speaker-impedance',
    '--distance', '--ambient-dba', '--ambient-dbc', '--listening-dba', '--session-minutes', '--safe-ceiling-dba')
VALUE_OPTIONS = ('--dac-preset', *NUMBER_OPTIONS, '--noise-preset', '--octave-bands')
BANDS = '50,45,40,35,30,28,26,24'
BAND_LIST = [50.0, 45.0, 40.0, 35.0, 30.0, 28.0, 26.0, 24.0]
ERROR = r'\Aerror: [^\n]+\n\Z'

spec = importlib.util.spec_from_file_location('audit_noise_floor', SCRIPT)
auditor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(auditor)


def run(*args, cwd=ROOT):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=cwd, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)


def run_all(commands):
    """run() of every list of arguments, a few at a time; the results are in the order of the commands."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(lambda args: run(*args), commands))


def fresh_call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = auditor.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


call = functools.cache(fresh_call)


def refuse_constant(name):
    raise AssertionError(f'{name} in the JSON')


def strict_json(text):
    return json.loads(text, parse_constant=refuse_constant)


def data(*args):
    code, out, err = call('--json', *args)
    if err:
        raise AssertionError(err)
    result = strict_json(out)
    if code != (result['status'] == 'FAIL') or code != result['exit_code']:
        raise AssertionError(f'exit {code} with status {result["status"]}')
    return result


def text(*args):
    code, out, err = call(*args)
    if err or code not in (0, 1):
        raise AssertionError((code, err))
    return out


def words(value):
    return ' '.join(value.split())


def statuses(result):
    return {item['check']: item['status'] for item in result['findings']}


def troubles(result):
    return {check for check, status in statuses(result).items() if status != 'PASS'}


class Case(unittest.TestCase):
    maxDiff = None

    def assert_refused(self, *args, message=''):
        for more in ((), ('--json',)):
            code, out, err = call(*args, *more)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ERROR)
            self.assertIn(message, err)

    def assert_genuine(self, result):
        """Both embedded results are what the advisors give for the reported inputs."""
        self.assertEqual(result['gain_staging'], gain.analyze_gain_staging(**result['inputs']['gain_staging']))
        self.assertEqual(result['noise_floor'], noise.evaluate_noise_floor(result['inputs']['noise_floor']))

    def assert_override(self, option, given, section, field, value, preset=QUIET):
        """The option changes this input of the advisor and nothing else."""
        before, after = data('--preset', preset), data('--preset', preset, f'{option}={given}')
        expected = {name: dict(inputs) for name, inputs in before['inputs'].items()}
        self.assertNotEqual(expected[section][field], value, 'the test changes nothing')
        expected[section][field] = value
        self.assertEqual(after['inputs'], expected)
        self.assertEqual(after['replaced'], [{
            'section': section, 'input': field, 'option': option, 'given': True,
            'preset_value': before['inputs'][section][field], 'value': value}])
        other = 'noise_floor' if section == 'gain_staging' else 'gain_staging'
        self.assertEqual(after[other], before[other])
        self.assertNotEqual(after[section], before[section])
        self.assert_genuine(after)
        return after


class Presets(Case):
    def assert_preset(self, name, *checks):
        """The status, and exactly which checks do not pass."""
        result = data('--preset', name)
        self.assertEqual((result['preset'], result['status']), (name, EXPECTED[name]))
        self.assertEqual(troubles(result), set(checks))
        return result

    def test_names(self):
        self.assertEqual(tuple(auditor.PRESETS), tuple(EXPECTED))

    def test_status_and_exit_status_of_every_preset(self):
        results = run_all([('--preset', name) for name in EXPECTED])
        for (name, status), done in zip(EXPECTED.items(), results, strict=True):
            with self.subTest(name):
                self.assertEqual((done.returncode, done.stderr), (int(status == 'FAIL'), ''))
                self.assertIn(f'\nOVERALL STATUS: {status}\n', done.stdout)

    def test_stated_status_is_the_real_one(self):
        for name, (status, *_) in auditor.PRESETS.items():
            with self.subTest(name):
                self.assertEqual(data('--preset', name)['status'], status)

    def test_name_ends_with_the_status(self):
        for name, status in EXPECTED.items():
            self.assertTrue(name.endswith('-' + status.lower()))

    def test_default_preset(self):
        self.assertEqual(call(), call('--preset', QUIET))
        self.assertEqual(data()['preset'], QUIET)

    def test_quiet_monitors(self):
        result = self.assert_preset(QUIET)
        self.assertEqual(result['gain_staging']['noise_floor']['hiss_risk'], 'inaudible')

    def test_desk(self):
        self.assertEqual(self.assert_preset(DESK)['noise_floor']['ambient_source'], 'ambient_dba')

    def test_pad_fix(self):
        self.assert_preset(PAD)

    def test_high_gain_rca_warns_about_hiss_only(self):
        self.assertEqual(self.assert_preset(RCA, 'hiss')['gain_staging']['noise_floor']['hiss_risk'], 'moderate')

    def test_horn_hiss_is_audible_and_not_masked(self):
        result = self.assert_preset(HORN, 'hiss', 'hiss_against_background')
        self.assertEqual(result['gain_staging']['noise_floor']['hiss_risk'], 'audible')
        self.assertIs(result['derived']['hiss_masked_by_background'], False)

    def test_hot_rca_overdrives_mildly(self):
        result = self.assert_preset(HOT, 'overdrive', 'gain_staging_audit')
        self.assertAlmostEqual(result['gain_staging']['amp_interface']['overdrive_db'], 3.1, 1)

    def test_digital_volume_leaves_little_snr_and_level(self):
        result = self.assert_preset(DIGITAL, 'overdrive', 'masking', 'system_snr', 'level_in_reach')
        self.assertTrue(result['gain_staging']['amp_interface']['under_drives_amp'])

    def test_open_bay_warns_about_the_background_only(self):
        self.assert_preset(BAY, 'masking', 'system_snr')

    def test_hot_input_fails_for_the_overdrive_only(self):
        result = self.assert_preset(LOOP, 'overdrive', 'gain_staging_audit')
        self.assertEqual(statuses(result)['gain_staging_audit'], 'WARN')

    def test_compressor_fails_for_the_tool_noise(self):
        result = self.assert_preset(COMPRESSOR, 'tool_noise', 'combined_level', 'dynamic_range', 'masking',
                                    'system_snr')
        self.assertEqual(statuses(result)['tool_noise'], 'FAIL')
        self.assertTrue(result['noise_floor']['pause_music_recommended'])

    def test_pad_fix_is_the_rca_chain_with_a_pad(self):
        before, after = (data('--preset', name)['inputs'] for name in (RCA, PAD))
        self.assertEqual(before['noise_floor'], after['noise_floor'])
        self.assertEqual({key for key, value in before['gain_staging'].items() if value != after['gain_staging'][key]},
                         {'digital_trim_db', 'analog_pad_db'})

    def test_pad_lowers_the_hiss_of_the_rca_chain(self):
        before, after = (data('--preset', name)['gain_staging']['noise_floor']['idle_spl_listening_db']
                         for name in (RCA, PAD))
        self.assertAlmostEqual(before - after, 12, 5)

    def test_pa_presets_differ_only_in_the_background(self):
        before, after = (data('--preset', name)['inputs'] for name in (BAY, COMPRESSOR))
        self.assertEqual(before['gain_staging'], after['gain_staging'])

    def test_presets_only_set_inputs_of_the_advisors(self):
        for _, _, chain, background in auditor.PRESETS.values():
            self.assertLessEqual(set(chain), set(auditor.GAIN_DEFAULTS))
            self.assertLessEqual(set(background), set(auditor.NOISE_DEFAULTS))


class Listing(Case):
    def test_text(self):
        out = text('--list-presets')
        for name, status in EXPECTED.items():
            self.assertRegex(out, rf'\n  {name} +{status}  \S')
        self.assertIn('not measurements', out)

    def test_text_has_one_line_per_preset(self):
        self.assertEqual(len(text('--list-presets').splitlines()), 1 + len(EXPECTED))

    def test_text_marks_one_default(self):
        lines = [line for line in text('--list-presets').splitlines() if line.endswith('(default)')]
        self.assertEqual([line.split()[0] for line in lines], [QUIET])

    def test_json(self):
        listing = strict_json(call('--list-presets', '--json')[1])
        self.assertEqual({item['preset']: item['expected_status'] for item in listing['presets']}, EXPECTED)
        self.assertEqual((listing['default'], listing['schema_version']), (QUIET, 1))
        self.assertIs(listing['illustrative_values'], True)

    def test_format_json(self):
        self.assertEqual(call('--list-presets', '--format', 'json'), call('--list-presets', '--json'))

    def test_exit_status_is_0_despite_failing_presets(self):
        for done in run_all([('--list-presets',), ('--list-presets', '--json')]):
            self.assertEqual(done.returncode, 0)

    def test_refuses_values(self):
        self.assert_refused('--list-presets', '--distance', '2', message='--distance: cannot be combined')

    def test_refuses_a_preset(self):
        self.assert_refused('--list-presets', '--preset', QUIET, message='not allowed with')


class Schema(Case):
    def test_keys(self):
        for name in EXPECTED:
            self.assertEqual(set(data('--preset', name)), KEYS)

    def test_constants(self):
        self.assertEqual((data()['schema_version'], data()['tool']), (1, 'audit_noise_floor'))

    def test_types(self):
        types = {'schema_version': int, 'exit_code': int, 'status': str, 'preset': str, 'preset_description': str,
                 'replaced': list, 'inputs': dict, 'gain_staging': dict, 'noise_floor': dict, 'derived': dict,
                 'audits': dict, 'findings': list, 'not_judged': list, 'recommendations': list, 'values_note': str,
                 'safety_note': str}
        for name in EXPECTED:
            for key, kind in types.items():
                self.assertIs(type(data('--preset', name)[key]), kind, key)

    def test_read_only_flags(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertIs(result['read_only'], True)
            for flag in ('applied', 'live_sound_changed', 'measured'):
                self.assertIs(result[flag], False)
            self.assertIs(result['gain_staging']['applied'], False)
            self.assertIs(result['noise_floor']['applied'], False)
            self.assertIs(result['noise_floor']['live_sound_changed'], False)

    def test_inputs_are_always_complete(self):
        for name in EXPECTED:
            inputs = data('--preset', name)['inputs']
            self.assertEqual(set(inputs), {'gain_staging', 'noise_floor'})
            self.assertEqual(set(inputs['gain_staging']), set(auditor.GAIN_DEFAULTS))
            self.assertEqual(set(inputs['noise_floor']), set(auditor.NOISE_DEFAULTS))

    def test_findings(self):
        for name in EXPECTED:
            for item in data('--preset', name)['findings']:
                self.assertEqual(set(item), {'source', 'status', 'check', 'message'})
                self.assertIn(item['status'], ('PASS', 'WARN', 'FAIL'))
                self.assertIn(item['source'], ('gain_staging', 'noise_floor', 'derived'))

    def test_checks_are_unique(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(len(statuses(result)), len(result['findings']))

    def test_worst_finding_decides(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(result['status'], max(statuses(result).values(), key=['PASS', 'WARN', 'FAIL'].index))

    def test_derived_is_marked(self):
        derived = data()['derived']
        self.assertIs(derived['derived'], True)
        self.assertEqual(set(derived), DERIVED_NUMBERS | {'derived', 'formulas', 'hiss_masked_by_background'})
        self.assertEqual(set(derived['formulas']), DERIVED_NUMBERS | {'hiss_masked_by_background'})
        for name in DERIVED_NUMBERS:
            self.assertIs(type(derived[name]), float)
        self.assertIs(type(derived['hiss_masked_by_background']), bool)

    def test_every_derived_figure_is_documented(self):
        for name in data()['derived']['formulas']:
            self.assertIn(name, auditor.__doc__)

    def test_nothing_replaced_without_options(self):
        for name in EXPECTED:
            self.assertEqual(data('--preset', name)['replaced'], [])

    def test_format_json_is_json(self):
        self.assertEqual(call('--format', 'json'), call('--json'))
        self.assertEqual(call('--format', 'json', '--json'), call('--json'))

    def test_format_text_is_the_default(self):
        self.assertEqual(call('--format', 'text'), call())

    def test_skipped_checks_are_not_judged(self):
        result = data('--ambient-dba', '40')
        self.assertEqual([item['check'] for item in result['not_judged']], ['noise_criterion', 'rumble'])
        self.assertFalse({'noise_criterion', 'rumble'} & set(statuses(result)))
        self.assertEqual(data()['not_judged'], [])


class RoundTrip(Case):
    def test_every_preset_is_genuine(self):
        for name in EXPECTED:
            with self.subTest(name):
                self.assert_genuine(data('--preset', name))

    def test_own_inputs_of_the_advisor_results_give_them_again(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(noise.evaluate_noise_floor(result['noise_floor']['inputs']), result['noise_floor'])

    def test_audits_are_those_of_the_advisors(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(result['audits'], {
                'gain_staging': gain.audit_gain_staging_plan(result['gain_staging']),
                'noise_floor': noise.audit_noise_plan(result['noise_floor'])})

    def test_noise_audit_passes_for_every_preset(self):
        for name in EXPECTED:
            self.assertIs(data('--preset', name)['audits']['noise_floor']['ok'], True)

    def test_gain_audit_only_refuses_overdrive(self):
        for name in EXPECTED:
            result = data('--preset', name)
            failed = [check['name'] for check in result['audits']['gain_staging']['checks'] if not check['ok']]
            clips = result['gain_staging']['amp_interface']['clips_amp_before_0dbfs']
            self.assertEqual(failed, ['amp_clipping'] if clips else [])

    def test_noise_checks_are_taken_over(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for check in result['noise_floor']['checks']:
                if check['status'] == 'skipped':
                    self.assertIn(check['name'], [item['check'] for item in result['not_judged']])
                else:
                    self.assertEqual(statuses(result)[check['name']], check['status'].upper())

    def test_status_is_never_better_than_an_advisor(self):
        for name in EXPECTED:
            result = data('--preset', name)
            order = ['PASS', 'WARN', 'FAIL'].index
            self.assertGreaterEqual(order(result['status']), order(result['noise_floor']['status'].upper()))
            if result['gain_staging']['warnings']:
                self.assertNotEqual(result['status'], 'PASS')

    def test_script_and_function_agree(self):
        for name in EXPECTED:
            self.assertEqual(data('--preset', name), json.loads(json.dumps(auditor.build_report(name))))

    def test_a_grid_is_genuine(self):
        for pad in ('0', '-6', '-20'):
            for distance in ('0.5', '3'):
                for ambient in ('20', '55', '82'):
                    self.assert_genuine(data('--analog-pad-db', pad, '--distance', distance, '--ambient-dba', ambient))

    def test_advisors_are_called_once(self):
        with mock.patch.object(gain, 'analyze_gain_staging', wraps=gain.analyze_gain_staging) as chain, \
                mock.patch.object(noise, 'evaluate_noise_floor', wraps=noise.evaluate_noise_floor) as background, \
                mock.patch.object(gain, 'audit_gain_staging_plan', wraps=gain.audit_gain_staging_plan) as audit, \
                mock.patch.object(noise, 'audit_noise_plan', wraps=noise.audit_noise_plan) as noise_audit:
            auditor.build_report()
        self.assertEqual([item.call_count for item in (chain, background, audit, noise_audit)], [1, 1, 1, 1])


class Derived(Case):
    def everywhere(self):
        for name in EXPECTED:
            with self.subTest(name):
                result = data('--preset', name)
                yield (result['derived'], result['gain_staging']['noise_floor']['idle_spl_listening_db'],
                       result['noise_floor']['ambient_dba'], result['noise_floor']['target_listening_dba'], result)

    def test_system_noise(self):
        for derived, hiss, ambient, _, _ in self.everywhere():
            self.assertAlmostEqual(derived['system_noise_db'],
                                   10 * math.log10(10 ** (hiss / 10) + 10 ** (ambient / 10)), 5)

    def test_system_snr(self):
        for derived, _, _, listening, _ in self.everywhere():
            self.assertAlmostEqual(derived['system_snr_db'], listening - derived['system_noise_db'], 5)

    def test_differences(self):
        for derived, hiss, ambient, listening, _ in self.everywhere():
            self.assertAlmostEqual(derived['hiss_minus_background_db'], hiss - ambient, 5)
            self.assertAlmostEqual(derived['listening_minus_hiss_db'], listening - hiss, 5)
            self.assertIs(derived['hiss_masked_by_background'], hiss < ambient)

    def test_chain(self):
        for derived, hiss, _, listening, result in self.everywhere():
            clean = min(result['gain_staging']['dac_output']['post_limiter_vrms'],
                        result['gain_staging']['amp_interface']['amp_input_sensitivity_vrms'])
            chain = 20 * math.log10(clean / result['gain_staging']['noise_floor']['post_pad_noise_vrms'])
            self.assertAlmostEqual(derived['chain_snr_db'], chain, 5)
            self.assertAlmostEqual(derived['max_clean_level_db'], hiss + chain, 5)
            self.assertAlmostEqual(derived['headroom_above_listening_db'], hiss + chain - listening, 5)

    def test_chain_snr_is_the_dynamic_range_less_the_limiter(self):
        self.assertAlmostEqual(data()['derived']['chain_snr_db'], 116 - 1, 5)

    def test_a_digital_trim_costs_chain_snr(self):
        before, after = data()['derived'], data('--digital-trim-db', '-21')['derived']
        self.assertAlmostEqual(before['chain_snr_db'] - after['chain_snr_db'], 20, 5)

    def test_a_pad_costs_no_chain_snr(self):
        before, after = data()['derived'], data('--analog-pad-db', '-14')['derived']
        self.assertAlmostEqual(before['chain_snr_db'], after['chain_snr_db'], 5)
        self.assertAlmostEqual(before['max_clean_level_db'] - after['max_clean_level_db'], 4, 5)

    def test_clipping_limits_the_clean_level_to_the_amplifier(self):
        # 1.4 Vrms with a gain of 26 dB into 8 ohm, at 88 dB and 2.5 m.
        level = 88 + 20 * math.log10(1.4) + 26 - 10 * math.log10(8) - 20 * math.log10(2.5)
        self.assertAlmostEqual(data('--preset', HOT)['derived']['max_clean_level_db'], level, 5)

    def test_equal_levels_add_3_db(self):
        hiss = data('--preset', HORN)['gain_staging']['noise_floor']['idle_spl_listening_db']
        derived = data('--preset', HORN, '--ambient-dba', repr(hiss))['derived']
        self.assertAlmostEqual(derived['system_noise_db'] - hiss, 10 * math.log10(2), 5)
        self.assertIs(derived['hiss_masked_by_background'], False)

    def test_extreme_values_do_not_overflow(self):
        for args in (('--distance', '1e-300'), ('--speaker-impedance', '1e-300'),
                     ('--analog-pad-db', '-200', '--dac-max-vrms', '1e-6')):
            self.assertTrue(math.isfinite(data(*args)['derived']['system_noise_db']))


class GainOverrides(Case):
    SECTION = 'gain_staging'

    def test_dac_preset(self):
        result = self.assert_override('--dac-preset', 'consumer_2vrms', self.SECTION, 'dac_preset', 'consumer_2vrms')
        self.assertEqual(result['gain_staging']['inputs']['dac_dynamic_range_db'], 112)

    def test_dac_preset_keeps_a_stated_dynamic_range(self):
        result = self.assert_override('--dac-preset', 'usb_dongle_1vrms', self.SECTION, 'dac_preset',
                                      'usb_dongle_1vrms', preset=RCA)
        self.assertEqual(result['gain_staging']['inputs']['dac_dynamic_range_db'], 92)

    def test_every_dac_preset(self):
        for name in gain.DAC_PRESETS:
            self.assertEqual(data('--dac-preset', name)['gain_staging']['inputs']['dac_preset'], name)

    def test_dac_max_vrms(self):
        result = self.assert_override('--dac-max-vrms', '3', self.SECTION, 'dac_max_vrms', 3.0)
        self.assertEqual(result['gain_staging']['inputs']['dac_level_source'], 'dac_max_vrms')

    def test_dac_max_dbu(self):
        result = self.assert_override('--dac-max-dbu', '12', self.SECTION, 'dac_max_dbu', 12.0)
        self.assertAlmostEqual(result['gain_staging']['dac_output']['peak_0dbfs_dbu'], 12, 5)

    def test_dac_dynamic_range(self):
        self.assert_override('--dac-dynamic-range-db', '100', self.SECTION, 'dac_dynamic_range_db', 100.0)

    def test_digital_trim(self):
        result = self.assert_override('--digital-trim-db', '-5', self.SECTION, 'digital_trim_db', -5.0)
        self.assertEqual(result['gain_staging']['noise_floor'], data()['gain_staging']['noise_floor'])

    def test_limiter_ceiling(self):
        self.assert_override('--limiter-ceiling-db', '-3', self.SECTION, 'limiter_ceiling_db', -3.0)

    def test_analog_pad(self):
        self.assert_override('--analog-pad-db', '-12', self.SECTION, 'analog_pad_db', -12.0)

    def test_amp_sensitivity(self):
        self.assert_override('--amp-sensitivity-vrms', '1.8', self.SECTION, 'amp_input_sensitivity_vrms', 1.8)

    def test_amp_gain(self):
        self.assert_override('--amp-gain-db', '30', self.SECTION, 'amp_gain_db', 30.0)

    def test_speaker_sensitivity(self):
        self.assert_override('--speaker-sensitivity', '95', self.SECTION, 'speaker_sensitivity_db_1w1m', 95.0)

    def test_speaker_impedance(self):
        self.assert_override('--speaker-impedance', '4', self.SECTION, 'speaker_impedance_ohm', 4.0)

    def test_distance(self):
        self.assert_override('--distance', '2', self.SECTION, 'distance_m', 2.0)

    def test_agreeing_dac_levels(self):
        result = data('--dac-max-vrms', '2', '--dac-max-dbu', '8.24')
        self.assertEqual(result['gain_staging']['inputs']['dac_max_vrms'], 2)

    def test_pad_repairs_the_hot_input(self):
        self.assertEqual(data('--preset', LOOP, '--analog-pad-db', '-14')['status'], 'PASS')

    def test_negative_number_after_a_space(self):
        self.assertEqual(call('--analog-pad-db', '-12'), call('--analog-pad-db=-12'))


class NoiseOverrides(Case):
    SECTION = 'noise_floor'

    def test_noise_preset(self):
        self.assert_override('--noise-preset', 'box_fan', self.SECTION, 'preset', 'box_fan')

    def test_every_noise_preset(self):
        for name in noise.NOISE_PRESETS:
            self.assertEqual(data('--noise-preset', name)['noise_floor']['preset'], name)

    def test_listening_level(self):
        self.assert_override('--listening-dba', '70', self.SECTION, 'target_listening_dba', 70.0)

    def test_session_minutes(self):
        self.assert_override('--session-minutes', '30', self.SECTION, 'session_minutes', 30.0)

    def test_safe_ceiling(self):
        self.assert_override('--safe-ceiling-dba', '80', self.SECTION, 'safe_ceiling_dba', 80.0)

    def test_ambient_dbc_over_a_given_level(self):
        self.assert_override('--ambient-dbc', '55', self.SECTION, 'ambient_dbc', 55.0, preset=DESK)

    def test_ambient_dba_over_a_given_level_drops_its_dbc(self):
        result = data('--preset', DESK, '--ambient-dba', '45')
        self.assertEqual((result['inputs']['noise_floor']['ambient_dba'],
                          result['inputs']['noise_floor']['ambient_dbc']), (45, None))
        self.assertEqual([(item['option'], item['given'], item['preset_value'], item['value'])
                          for item in result['replaced']],
                         [('--ambient-dba', True, 38, 45), ('--ambient-dbc', False, 52, None)])

    def test_ambient_dba_replaces_a_noise_preset(self):
        result = data('--ambient-dba', '45')
        self.assertEqual(result['noise_floor']['ambient_source'], 'ambient_dba')
        self.assertEqual([(item['option'], item['given'], item['value']) for item in result['replaced']],
                         [('--noise-preset', False, None), ('--ambient-dba', True, 45)])
        self.assert_genuine(result)

    def test_octave_bands_replace_a_noise_preset(self):
        result = data('--octave-bands', BANDS)
        self.assertEqual(result['noise_floor']['ambient_source'], 'octave_bands_db')
        self.assertEqual(result['inputs']['noise_floor']['octave_bands_db'], BAND_LIST)
        self.assertIsNone(result['inputs']['noise_floor']['preset'])
        self.assert_genuine(result)

    def test_noise_preset_replaces_a_given_level_and_its_dbc(self):
        inputs = data('--preset', DESK, '--noise-preset', 'box_fan')['inputs']['noise_floor']
        self.assertEqual([inputs[name] for name in ('preset', 'ambient_dba', 'ambient_dbc')], ['box_fan', None, None])

    def test_new_source_with_its_own_dbc(self):
        for args in (('--ambient-dba', '45'), ('--octave-bands', BANDS)):
            result = data(*args, '--ambient-dbc', '60')
            self.assertEqual(result['noise_floor']['ambient_dbc'], 60)
            self.assert_genuine(result)

    def test_source_overrides_leave_the_other_values(self):
        for args in (('--ambient-dba', '45'), ('--octave-bands', BANDS), ('--noise-preset', 'box_fan')):
            result = data('--preset', DESK, *args)
            self.assertEqual(result['gain_staging'], data('--preset', DESK)['gain_staging'])
            self.assertEqual(result['noise_floor']['session_minutes'], 180)
            self.assertEqual(result['noise_floor']['target_listening_dba'], 72)

    def test_two_sources_are_refused(self):
        sources = {'--noise-preset': 'box_fan', '--ambient-dba': '45', '--octave-bands': BANDS}
        for left_out in sources:
            pair = [part for option, value in sources.items() if option != left_out for part in (option, value)]
            self.assert_refused(*pair, message='give only one source')
        self.assert_refused(*(part for item in sources.items() for part in item), message='give only one source')

    def test_ambient_dbc_with_the_noise_preset_of_a_preset_is_refused(self):
        self.assert_refused('--ambient-dbc', '55', message='--ambient-dbc: does not go with the noise preset')

    def test_ambient_dbc_with_a_given_noise_preset_is_refused(self):
        self.assert_refused('--preset', DESK, '--noise-preset', 'box_fan', '--ambient-dbc', '70',
                            message='does not go with the noise preset box_fan')

    def test_impossible_dbc_is_refused(self):
        self.assert_refused('--ambient-dba', '60', '--ambient-dbc', '50', message='--ambient-dbc: is impossible')


class Boundaries(Case):
    def test_overdrive_of_6_db_is_mild(self):
        result = data('--dac-max-vrms', repr(10 ** 0.3), '--analog-pad-db', '0', '--amp-sensitivity-vrms', '1')
        self.assertEqual(result['gain_staging']['amp_interface']['overdrive_db'], 6)
        self.assertEqual(result['status'], 'WARN')

    def test_overdrive_above_6_db_fails(self):
        result = data('--dac-max-vrms', repr(10 ** (6.01 / 20)), '--analog-pad-db', '0', '--amp-sensitivity-vrms', '1')
        self.assertEqual(statuses(result)['overdrive'], 'FAIL')

    def test_dac_level_equal_to_the_input_passes(self):
        result = data('--dac-max-vrms', '1.4', '--analog-pad-db', '0')
        self.assertEqual(statuses(result)['overdrive'], 'PASS')
        self.assertEqual(result['status'], 'PASS')

    def test_under_drive_begins_below_minus_6_db(self):
        for level, status in ((-5.99, 'PASS'), (-6.01, 'WARN')):
            result = data('--dac-max-vrms', repr(10 ** (level / 20)), '--analog-pad-db', '0', '--amp-sensitivity-vrms',
                          '1')
            self.assertEqual(statuses(result)['overdrive'], status)

    def test_limiter_ceiling(self):
        for ceiling, status in (('0.0', 'FAIL'), ('-0.05', 'FAIL'), ('-0.1', 'PASS'), ('-12.0', 'PASS'),
                                ('-12.1', 'WARN'), ('-30.0', 'WARN')):
            with self.subTest(ceiling):
                result = data('--limiter-ceiling-db', ceiling)
                self.assertEqual((statuses(result)['limiter_ceiling'], result['status']), (status, status))
                self.assertEqual(result['exit_code'], int(status == 'FAIL'))      # data() compares it with main()

    def test_limiter_ceiling_messages(self):
        for ceiling, parts in (
                ('0', ('safety bound requires a limiter ceiling between -12.0 and -0.1 dBFS',
                       'no protection against inter-sample clipping')),
                ('-30', ('below the Garage Audio stored range of -12.0 to -0.1 dBFS',))):
            message, = (item['message'] for item in data('--limiter-ceiling-db', ceiling)['findings']
                        if item['check'] == 'limiter_ceiling')
            for part in parts:
                self.assertIn(part, message)

    def test_limiter_bound_is_that_of_the_feedback_advisor(self):
        self.assertEqual(auditor.LIMITER_CEILING_DB, feedback_margin_advisor.LIMITS['limiter_dbfs'][:2])

    def test_hiss_risk(self):
        # The hiss of the default preset, lifted by the sensitivity of the speaker, which changes it dB for dB.
        base = data()['gain_staging']['noise_floor']['idle_spl_listening_db']
        for hiss, risk, status in ((19.9, 'low', 'PASS'), (20.1, 'moderate', 'WARN'), (30.1, 'audible', 'WARN')):
            result = data('--speaker-sensitivity', repr(88 + hiss - base))
            self.assertEqual(result['gain_staging']['noise_floor']['hiss_risk'], risk)
            self.assertEqual(statuses(result)['hiss'], status)

    def test_hiss_against_background(self):
        hiss = data('--preset', DESK)['gain_staging']['noise_floor']['idle_spl_listening_db'] + 9
        for margin, status in ((-1, 'PASS'), (2.9, 'PASS'), (3.1, 'WARN')):
            result = data('--preset', DESK, '--speaker-sensitivity', '95', '--ambient-dba', repr(hiss - margin))
            self.assertAlmostEqual(result['derived']['hiss_minus_background_db'], margin, 5)
            self.assertEqual(statuses(result)['hiss_against_background'], status)
            self.assertEqual(result['status'], status)      # nothing else is wrong

    def test_small_snr(self):
        for ambient, status in (('54.9', 'PASS'), ('55.1', 'WARN')):
            result = data('--ambient-dba', ambient)
            self.assertEqual((statuses(result)['system_snr'], result['status']), (status, status))

    def test_level_in_reach(self):
        reach = data()['derived']['max_clean_level_db']
        for spare, status in ((0.1, 'PASS'), (-0.1, 'WARN')):
            result = data('--analog-pad-db', repr(-10 - (reach - 75) + spare))
            self.assertAlmostEqual(result['derived']['headroom_above_listening_db'], spare, 5)
            self.assertEqual(statuses(result)['level_in_reach'], status)

    def test_tool_noise_begins_at_80_dba(self):
        self.assertEqual(data('--ambient-dba', '79.9')['status'], 'WARN')
        self.assertEqual(statuses(data('--ambient-dba', '80'))['tool_noise'], 'FAIL')

    def test_dose_above_100_percent_fails(self):
        result = data('--listening-dba', '95')
        self.assertEqual((result['status'], statuses(result)['niosh_dose']), ('FAIL', 'FAIL'))

    def test_rumble_warns(self):
        result = data('--ambient-dba', '40', '--ambient-dbc', '61')
        self.assertEqual(troubles(result), {'rumble'})

    def test_limits_of_the_background_options(self):
        for option, low, high in (('--listening-dba', 30, 110), ('--safe-ceiling-dba', 30, 85),
                                  ('--ambient-dba', 0, 140)):
            for value in (low, high):
                self.assertIn(call(f'{option}={value}')[0], (0, 1))
            for value in (low - 0.1, high + 0.1):
                self.assert_refused(f'{option}={value}', message=f'{option}: must be a number from')

    def test_limit_of_the_session(self):
        self.assertEqual(call('--session-minutes', '240')[0], 0)
        self.assert_refused('--session-minutes', '240.1', message='--session-minutes: must be at most 240')

    def test_limits_of_the_chain_options(self):
        for option, value, outside in (('--distance', '1000', '1001'), ('--amp-gain-db', '100', '101'),
                                       ('--dac-dynamic-range-db', '150', '151'), ('--digital-trim-db', '-200', '-201'),
                                       ('--speaker-sensitivity', '130', '131'), ('--dac-max-vrms', '100', '101')):
            self.assertIn(call(f'{option}={value}')[0], (0, 1))
            self.assert_refused(f'{option}={outside}', message=f'{option}: must be a number')


class Judgement(Case):
    def test_failed_gain_audit_fails(self):
        bad = {'ok': False, 'applied': False, 'checks': [{'name': 'zero_gain', 'ok': False, 'applicable': True}],
               'violations': ['made up'], 'warnings': []}
        with mock.patch.object(gain, 'audit_gain_staging_plan', return_value=bad):
            result = auditor.build_report()
        self.assertEqual((result['status'], result['exit_code']), ('FAIL', 1))
        self.assertEqual(troubles(result), {'gain_staging_audit'})

    def test_failed_noise_audit_fails(self):
        with mock.patch.object(noise, 'audit_noise_plan', return_value={'ok': False, 'violations': ['made up']}):
            result = auditor.build_report()
        self.assertEqual((result['status'], result['exit_code']), ('FAIL', 1))
        self.assertEqual(troubles(result), {'noise_floor_audit'})

    def test_pause_comes_first_if_tools_run(self):
        result = data('--preset', COMPRESSOR)
        self.assertIn('Pause the music', result['recommendations'][0])

    def test_advice_of_both_advisors_is_there(self):
        for name in EXPECTED:
            result = data('--preset', name)
            for step in (*result['gain_staging']['recommendations']['remediation_steps'],
                         *result['noise_floor']['recommendations']):
                if step != 'No change is needed.':
                    self.assertIn(step, result['recommendations'])

    def test_advice_is_not_repeated(self):
        for name in EXPECTED:
            advice = data('--preset', name)['recommendations']
            self.assertEqual(len(advice), len(set(advice)))

    def test_masked_hiss_is_still_judged(self):
        result = data('--preset', RCA)
        self.assertIs(result['derived']['hiss_masked_by_background'], True)
        self.assertEqual(statuses(result)['hiss'], 'WARN')
        self.assertTrue(any('Do not count on the background' in step for step in result['recommendations']))

    def test_missing_level_is_not_made_up_with_digital_gain(self):
        self.assertTrue(any('Do not make up for the missing level' in step
                            for step in data('--preset', DIGITAL)['recommendations']))

    def test_every_cut_is_a_cut(self):
        for name in EXPECTED:
            result = data('--preset', name)
            chain = result['gain_staging']
            for value in (result['noise_floor']['recommended_trim_db'],
                          *(chain['inputs'][key] for key in ('digital_trim_db', 'analog_pad_db', 'limiter_ceiling_db')),
                          chain['recommendations']['recommended_digital_trim_db'],
                          chain['recommendations']['recommended_limiter_ceiling_db']):
                self.assertLessEqual(value, 0)


class Text(Case):
    def test_marks_the_values_as_illustrative(self):
        for name in EXPECTED:
            self.assertIn('ILLUSTRATIVE, MADE-UP EXAMPLE VALUES, not measurements', text('--preset', name))

    def test_sections(self):
        for title in ('Gain structure', 'Hiss of the DAC', 'Background noise', 'Derived from both', 'Checks',
                      'Recommendations', 'Safety note'):
            self.assertIn(f'\n{title}:\n', text())

    def test_key_figures(self):
        for name in EXPECTED:
            result, out = data('--preset', name), words(text('--preset', name))
            hiss = result['gain_staging']['noise_floor']
            self.assertIn(f"At the listener {hiss['idle_spl_listening_db']:.1f} dB SPL: {hiss['hiss_risk']}", out)
            self.assertIn(f"Level {result['noise_floor']['ambient_dba']:.1f} dBA", out)
            self.assertIn(f"System SNR {result['derived']['system_snr_db']:.1f} dB", out)
            self.assertIn(f"Overdrive {result['gain_staging']['amp_interface']['overdrive_db']:+.2f} dB", out)

    def test_every_finding_and_advice(self):
        for name in EXPECTED:
            result, out = data('--preset', name), words(text('--preset', name))
            for item in result['findings']:
                self.assertIn(words(f"[{item['status']}] {item['check']}: {item['message']}"), out)
            for line in (*result['recommendations'], result['safety_note']):
                self.assertIn(words(line), out)

    def test_nothing_to_recommend(self):
        self.assertIn('Recommendations:\n  - none\n', text('--preset', DESK))

    def test_replaced_values(self):
        out = text('--octave-bands', BANDS, '--distance', '2')
        self.assertIn('\n  --distance: 2 instead of 1.2\n', out)
        self.assertIn('\n  --noise-preset: none instead of idle_garage\n', out)
        self.assertIn(f'\n  --octave-bands: {BANDS} instead of none\n', out)
        self.assertNotIn('Replaced:', text())

    def test_pause(self):
        self.assertIn('Trim of the music pause the music', words(text('--preset', COMPRESSOR)))

    def test_not_judged(self):
        self.assertIn('[not judged] noise_criterion', text('--preset', DESK))

    def test_width(self):
        for name in EXPECTED:
            for line in text('--preset', name).splitlines():
                self.assertLessEqual(len(line), auditor.WIDTH)

    def test_help(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for part in (*EXPECTED, *VALUE_OPTIONS, *gain.DAC_PRESETS, *noise.NOISE_PRESETS, '--list-presets', '--json',
                     '--format', 'FAIL if', 'WARN if', 'Exit status', 'Read-only', 'Not a measurement',
                     'listening level - system noise'):
            self.assertIn(part, done.stdout)


class Invalid(Case):
    def assert_every_number_refuses(self, value, message='is not a finite number'):
        for option in NUMBER_OPTIONS:
            self.assert_refused(f'{option}={value}', message=message)

    def test_nan(self):
        self.assert_every_number_refuses('nan')

    def test_infinity(self):
        self.assert_every_number_refuses('inf')
        self.assert_every_number_refuses('-inf')

    def test_overflow(self):
        self.assert_every_number_refuses('1e999')

    def test_words(self):
        self.assert_every_number_refuses('loud')

    def test_empty_and_other_notations(self):
        for value in ('', ' ', '1_0', '0x1', '1,5', '1 m', 'True', '\u0661'):
            self.assert_refused(f'--distance={value}', message='is not a finite number')

    def test_missing_values(self):
        for option in ('--preset', '--format', *VALUE_OPTIONS):
            self.assert_refused(option, message=f'{option}: expected one argument')

    def test_zero_and_negative_distance(self):
        for value in ('0', '-0', '-1', '-0.5'):
            self.assert_refused('--distance', value, message='--distance: must be a number above 0')

    def test_boosts(self):
        for option in ('--digital-trim-db', '--analog-pad-db', '--limiter-ceiling-db'):
            for value in ('0.001', '3'):
                self.assert_refused(option, value, message=f'{option}: must be a number from -200 to 0')

    def test_zero_and_negative_quantities(self):
        for option in ('--dac-max-vrms', '--dac-dynamic-range-db', '--amp-sensitivity-vrms', '--speaker-sensitivity',
                       '--speaker-impedance', '--session-minutes'):
            for value in ('0', '-1'):
                self.assert_refused(option, value, message=f'{option}: must be a number')

    def test_negative_amplifier_gain(self):
        self.assert_refused('--amp-gain-db', '-1', message='--amp-gain-db: must be a number from 0')

    def test_ceiling_cannot_be_raised(self):
        self.assert_refused('--safe-ceiling-dba', '90', message='--safe-ceiling-dba: must be a number from 30 to 85')

    def test_unknown_names(self):
        for option in ('--preset', '--dac-preset', '--noise-preset', '--format'):
            self.assert_refused(option, 'garden-shed', message='garden-shed')

    def test_dac_levels_that_disagree(self):
        self.assert_refused('--dac-max-vrms', '2', '--dac-max-dbu', '16', message='--dac-max-vrms and --dac-max-dbu')

    def test_formats_that_disagree(self):
        for args in (('--json', '--format', 'text'), ('--format', 'text', '--json')):
            code, out, err = call(*args)
            self.assertEqual((code, out), (2, ''))
            self.assertRegex(err, ERROR)

    def test_octave_bands_of_another_number(self):
        for value in ('40', '1,2,3,4,5,6,7', '1,2,3,4,5,6,7,8,9'):
            self.assert_refused(f'--octave-bands={value}', message='needs 8 levels')

    def test_octave_bands_that_are_no_numbers(self):
        for value in ('nan', 'inf', 'x', ''):
            self.assert_refused(f'--octave-bands={value},45,40,35,30,28,26,24', message='is not a finite number')

    def test_octave_bands_out_of_range(self):
        for value in ('-1', '141'):
            self.assert_refused(f'--octave-bands={value},45,40,35,30,28,26,24', message='--octave-bands at 63 Hz: must')

    def test_unknown_option(self):
        self.assert_refused('--apply', message='unrecognized arguments: --apply')

    def test_abbreviated_options(self):
        for args in (('--dist', '1'), ('--pre', QUIET), ('--list',)):
            self.assert_refused(*args, message='unrecognized arguments')

    def test_positional_argument(self):
        self.assert_refused(QUIET, message='unrecognized arguments')

    def test_line_breaks_stay_on_one_line(self):
        self.assert_refused('--preset', 'a\nb')
        self.assert_refused('--distance', '1\n2')
        self.assert_refused('a\nb')

    def test_errors_name_options_and_not_fields(self):
        for option, value in (('--amp-sensitivity-vrms', '0'), ('--speaker-sensitivity', '0'),
                              ('--speaker-impedance', '0'), ('--listening-dba', '0'), ('--distance', '0')):
            self.assertTrue(call(option, value)[2].startswith(f'error: {option}: must be'), option)


class Process(Case):
    def closed_pipe(self, *args):
        """(exit status, stderr) if nobody reads stdout any more, as after "| head"."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                                  stdout=writer, stderr=subprocess.PIPE, text=True, timeout=120)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_a_closed_pipe_keeps_the_exit_status(self):
        for args, code in (((), 0), (('--preset', LOOP), 1), (('--list-presets',), 0)):
            for more in ((), ('--json',)):
                with self.subTest(args=args, more=more):
                    self.assertEqual(self.closed_pipe(*args, *more), (code, ''))

    def test_json(self):
        done = run('--json', '--preset', RCA, '--analog-pad-db', '-12')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(strict_json(done.stdout), data('--preset', RCA, '--analog-pad-db', '-12'))

    def test_invalid_inputs(self):
        commands = [('--distance', 'nan'), ('--distance', '-1'), ('--preset', 'x'), ('--unknown',),
                    ('--analog-pad-db', '3'), ('--ambient-dbc', '50'), ('--json', '--format', 'text'),
                    ('--ambient-dba', '40', '--octave-bands', BANDS)]
        for args, done in zip(commands, run_all(commands), strict=True):
            with self.subTest(args):
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, ERROR)

    def test_deterministic(self):
        commands = [(), ('--json',), ('--list-presets',)]
        for args, first, second in zip(commands, run_all(commands), run_all(commands), strict=True):
            self.assertEqual(first.stdout, second.stdout)
            self.assertEqual(first.stdout, call(*args)[1])

    def test_works_from_another_directory_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            done = run('--json', cwd=folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, call('--json')[1], ''))

    def test_leaves_no_bytecode(self):
        run()       # unittest itself may cache this test file, but nothing may cache the script
        self.assertEqual(list(SCRIPT.parent.glob('__pycache__/audit_noise_floor*')), [])

    def test_opens_no_connection_and_no_file_for_writing(self):
        # An audit hook sees every open and every socket from the start of the script on.
        code = ('import runpy, sys\n'
                'def hook(event, args):\n'
                '    if event.startswith(("socket.", "subprocess.", "os.")) and event not in ("os.listdir", '
                '"os.scandir"):\n'
                '        raise RuntimeError(event)\n'
                '    if event == "open" and isinstance(args[1], str) and set(args[1]) & set("wax+"):\n'
                '        raise RuntimeError("write")\n'
                'path = sys.argv[1]\n'
                'sys.argv = [path, "--json"]\n'
                'sys.addaudithook(hook)\n'
                'runpy.run_path(path, run_name="__main__")\n')
        done = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPT)], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, cwd=ROOT, timeout=120)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(strict_json(done.stdout), data())

    def test_imports_only_the_standard_library_and_the_advisors(self):
        tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
        modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(modules - {'garage_audio'}, modules & sys.stdlib_module_names)
        self.assertIn('garage_audio', modules)


class HostValues(Case):
    @classmethod
    def setUpClass(cls):
        checker_spec = importlib.util.spec_from_file_location('check_no_host_values',
                                                              ROOT / 'scripts' / 'check-no-host-values.py')
        checker = importlib.util.module_from_spec(checker_spec)
        checker_spec.loader.exec_module(checker)
        cls.pattern = checker.PATTERN

    def test_files(self):
        for path in (SCRIPT, Path(__file__)):
            self.assertIsNone(self.pattern.search(path.read_text(encoding='utf-8')), path.name)

    def test_output(self):
        for args in (('--help',), ('--list-presets',), *(('--preset', name) for name in EXPECTED),
                     *(('--json', '--preset', name) for name in EXPECTED)):
            out = call(*args)[1]
            self.assertIsNone(self.pattern.search(out))
            self.assertNotIn(str(ROOT), out)
            self.assertNotIn(str(Path(sys.executable).parent), out)


if __name__ == '__main__':
    unittest.main()
