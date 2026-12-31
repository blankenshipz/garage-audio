#!/usr/bin/env python3
"""Tests of verify_mic_calibration.py. Standard library only: no network, no audio device.

  python3 -m unittest discover -s examples/mic-calibration -p 'test_*.py' -v

All calibration files here are made up and written to temporary folders.
"""
import ast
import contextlib
import functools
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'mic-calibration' / 'verify_mic_calibration.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import audio_measure, calibration, sweep_advisor as sweep  # noqa: E402

# Preset: (status, the checks that are no PASS). Written by hand.
EXPECTED = {
    'umik1-room-sweep': ('PASS', {}),
    'ecm8000-xlr-phantom': ('PASS', {}),
    'box-fan-short-sweep': ('WARN', {'effective_snr': 'WARN'}),
    'rate-mismatch-44k1-48k': ('WARN', {'rate_match': 'WARN'}),
    'zero-degree-file-room-sweep': ('WARN', {'orientation_file': 'WARN'}),
    'sweep-above-ceiling': ('FAIL', {'measurement_ceiling': 'FAIL'}),
    'identify-above-ceiling': ('FAIL', {'identify_ceiling': 'FAIL'}),
    'emm6-missing-phantom': ('FAIL', {'phantom_power': 'FAIL'}),
    'air-compressor-running': ('FAIL', {'ambient_noise': 'FAIL', 'effective_snr': 'WARN'}),
    'truncated-cal-file': ('FAIL', {'cal_import': 'FAIL', 'cal_format': 'FAIL', 'cal_row_count': 'WARN',
                                    'cal_coverage_high': 'FAIL'})}
UMIK, ECM, FAN, RATES, ZERO, LOUD, IDENTIFY, NO_PHANTOM, COMPRESSOR, TRUNCATED = EXPECTED
ERROR = r'\Aerror: [^\n]+\n\Z'
KEYS = {'schema_version', 'applied', 'live_sound_changed', 'preset', 'description', 'status', 'exit_code', 'overrides',
        'inputs', 'ceilings', 'figures', 'calibration', 'checks', 'notes', 'safety_note'}
HEADER = '"Sens Factor =-1.35dB, 90deg"'

spec = importlib.util.spec_from_file_location('verify_mic_calibration', SCRIPT)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


def run(*args, cwd=ROOT, **more):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=cwd, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120, **more)


def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = verifier.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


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
        raise AssertionError(f"exit {code} with status {result['status']}")
    return result


def statuses(result):
    return {check['name']: check['status'] for check in result['checks']}


def troubles(result):
    return {name: status for name, status in statuses(result).items() if status != 'PASS'}


def message(result, name):
    return next(check['message'] for check in result['checks'] if check['name'] == name)


def rows(count=31, low=20.0, high=20000.0):
    """[frequency, dB] on a logarithmic grid, with small corrections."""
    return [[round(low * (high / low) ** (index / (count - 1)), 3), round(0.05 * index, 2)] for index in range(count)]


def cal(points=None, header=HEADER, separator='\t', end='\n'):
    lines = [header] if header else []
    lines += [separator.join(map(str, row)) for row in (rows() if points is None else points)]
    return end.join(lines) + end


class Case(unittest.TestCase):
    maxDiff = None

    def assert_refused(self, *args, text=''):
        for more in ((), ('--json',)):
            code, out, err = call(*args, *more)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ERROR)
            self.assertIn(text, err)

    @contextlib.contextmanager
    def file(self, content, name='mic.txt'):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / name
            path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
            yield str(path)

    def check_file(self, content, *args, name='mic.txt'):
        with self.file(content, name) as path:
            return data('--cal-file', path, *args)

    def assert_file(self, content, expected, *args, name='mic.txt'):
        result = self.check_file(content, *args, name=name)
        self.assertEqual(troubles(result), expected)
        return result


class Presets(Case):
    def assert_preset(self, name):
        result = data('--preset', name)
        status, expected = EXPECTED[name]
        self.assertEqual((result['preset'], result['status'], result['exit_code']), (name, status, int(status == 'FAIL')))
        self.assertEqual(troubles(result), expected)
        return result

    def test_names(self):
        self.assertEqual(tuple(verifier.PRESETS), tuple(EXPECTED))

    def test_umik1_room_sweep(self):
        plan = self.assert_preset(UMIK)['inputs']
        self.assertEqual((plan['mic_type'], plan['orientation'], plan['measurement_type']), ('usb', '90deg', 'room_omni'))

    def test_ecm8000_with_phantom(self):
        result = self.assert_preset(ECM)
        self.assertEqual((result['inputs']['mic_type'], result['inputs']['phantom_48v']), ('xlr', True))
        self.assertTrue(result['calibration']['phase_column'])

    def test_box_fan(self):
        self.assertLess(self.assert_preset(FAN)['figures']['effective_snr_db'], 25)

    def test_rate_mismatch(self):
        self.assertIn('44100 Hz and the DAC at 48000 Hz', message(self.assert_preset(RATES), 'rate_match'))

    def test_zero_degree_file(self):
        self.assertEqual(self.assert_preset(ZERO)['calibration']['orientation'], '0deg')

    def test_sweep_above_ceiling(self):
        self.assertGreater(self.assert_preset(LOUD)['inputs']['sweep_dbfs'], -12)

    def test_identify_above_ceiling(self):
        level = self.assert_preset(IDENTIFY)['inputs']['identify_dbfs']
        self.assertTrue(-20 < level <= -12)

    def test_missing_phantom(self):
        self.assertIn('+48 V', message(self.assert_preset(NO_PHANTOM), 'phantom_power'))

    def test_air_compressor(self):
        self.assertLess(self.assert_preset(COMPRESSOR)['figures']['base_snr_db'], 0)

    def test_truncated_file(self):
        self.assertIn('line 20', message(self.assert_preset(TRUNCATED), 'cal_import'))

    def test_default_preset(self):
        self.assertEqual(data(), data('--preset', UMIK))

    def test_all(self):
        result = data('--all')
        self.assertEqual({item['preset']: item['status'] for item in result['results']},
                         {name: status for name, (status, _) in EXPECTED.items()})
        self.assertEqual((result['status'], result['exit_code']), ('FAIL', 1))

    def test_all_is_the_same_as_one_by_one(self):
        self.assertEqual(data('--all')['results'], [data('--preset', name) for name in EXPECTED])

    def test_all_as_table(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        self.assertEqual(re.findall(r'^Overall: (\w+)$', out, re.M), [status for status, _ in EXPECTED.values()])
        self.assertTrue(out.endswith('All presets: FAIL\n'))

    def test_all_with_an_option(self):
        result = data('--all', '--sweep-dbfs', '-5')
        self.assertEqual({item['status'] for item in result['results']}, {'FAIL'})

    def test_list_as_table(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(re.findall(r'^(PASS|WARN|FAIL)  (\S+)', out, re.M),
                         [(status, name) for name, (status, _) in EXPECTED.items()])
        self.assertEqual(out.count('(default)'), 1)

    def test_list_as_json(self):
        code, out, err = call('--list-presets', '--json')
        result = strict_json(out)
        self.assertEqual((code, err, result['default']), (0, '', UMIK))
        self.assertEqual({item['name']: (item['status'], item['exit_code']) for item in result['presets']},
                         {name: (status, int(status == 'FAIL')) for name, (status, _) in EXPECTED.items()})

    def test_example_files_are_marked_as_synthetic(self):
        for name, preset in verifier.PRESETS.items():
            self.assertIn('SYNTHETIC', preset['cal_text'], name)


class Ceilings(Case):
    def level(self, option, value, name):
        return statuses(data(option, value))[name]

    def test_constants_are_those_of_the_project(self):
        self.assertEqual(data()['ceilings'], {'measurement_dbfs': -12.0, 'identify_dbfs': -20.0})
        self.assertEqual((audio_measure.HARD_CAP_DBFS, audio_measure.IDENTIFY_MAX_DBFS), (-12.0, -20.0))

    def test_sweep_on_the_ceiling(self):
        self.assertEqual(data('--sweep-dbfs', '-12.0')['status'], 'PASS')

    def test_sweep_just_above(self):
        result = data('--sweep-dbfs', '-11.99')
        self.assertEqual((result['status'], troubles(result)), ('FAIL', {'measurement_ceiling': 'FAIL'}))

    def test_sweep_just_below(self):
        self.assertEqual(data('--sweep-dbfs', '-12.01')['status'], 'PASS')

    def test_sweep_above_by_a_rounding_error(self):
        result = data('--sweep-dbfs', '-11.999999999')
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn('-11.999999999 dBFS', message(result, 'measurement_ceiling'))

    def test_sweep_far_above(self):
        for value in ('0', '-6', '3', '60'):
            self.assertEqual(self.level('--sweep-dbfs', value, 'measurement_ceiling'), 'FAIL', value)

    def test_identify_on_the_ceiling(self):
        self.assertEqual(data('--identify-dbfs', '-20.0')['status'], 'PASS')

    def test_identify_just_above(self):
        result = data('--identify-dbfs', '-19.99')
        self.assertEqual((result['status'], troubles(result)), ('FAIL', {'identify_ceiling': 'FAIL'}))

    def test_identify_just_below(self):
        self.assertEqual(data('--identify-dbfs', '-20.01')['status'], 'PASS')

    def test_identify_at_the_sweep_ceiling(self):
        self.assertEqual(self.level('--identify-dbfs', '-12', 'identify_ceiling'), 'FAIL')

    def test_sweep_does_not_use_the_identify_ceiling(self):
        self.assertEqual(self.level('--sweep-dbfs', '-15', 'measurement_ceiling'), 'PASS')

    def test_both_above(self):
        result = data('--sweep-dbfs', '-1', '--identify-dbfs', '-1')
        self.assertEqual(troubles(result), {'measurement_ceiling': 'FAIL', 'identify_ceiling': 'FAIL'})

    def test_every_preset_fails_above_a_ceiling(self):
        for option, value in (('--sweep-dbfs', '-11.9'), ('--identify-dbfs', '-19.9')):
            for result in data('--all', option, value)['results']:
                self.assertEqual(result['status'], 'FAIL', (option, result['preset']))

    def test_no_other_option_helps(self):
        result = data('--sweep-dbfs', '-11.9', '--ambient-db-spl', '0', '--averages', '256', '--sweep-samples', '8388608',
                      '--measurement-type', 'on_axis_speaker', '--orientation', '0deg')
        self.assertEqual(statuses(result)['measurement_ceiling'], 'FAIL')
        self.assertEqual(result['ceilings'], {'measurement_dbfs': -12.0, 'identify_dbfs': -20.0})

    def test_unsupported_rate_does_not_hide_the_ceiling(self):
        result = data('--sweep-dbfs', '-11.9', '--dac-rate-hz', '192000')
        self.assertEqual(statuses(result)['measurement_ceiling'], 'FAIL')

    def test_no_option_for_a_ceiling(self):
        for option in ('--ceiling', '--max-dbfs', '--force', '--sweep-ceiling-dbfs'):
            self.assert_refused(option, '0', text='unrecognized')

    def test_no_preset_has_a_ceiling(self):
        for preset in verifier.PRESETS.values():
            self.assertFalse([key for key in preset if 'ceiling' in key or 'max' in key])

    def test_fix_never_asks_for_more_level(self):
        self.assertIn('-12 dBFS or less', next(check['fix'] for check in data('--preset', LOUD)['checks'] if check['fix']))

    def test_margins(self):
        figures = data('--sweep-dbfs', '-15', '--identify-dbfs', '-18')['figures']
        self.assertEqual((figures['sweep_margin_db'], figures['identify_margin_db']), (3, -2))


class Noise(Case):
    # 262144 samples at 48000 Hz give 10 * log10(5.461) = 7.373 dB.
    def test_base_and_effective_snr(self):
        figures = data('--ambient-db-spl', '55', '--target-sweep-spl', '80')['figures']
        self.assertEqual(figures['base_snr_db'], 25)
        self.assertAlmostEqual(figures['effective_snr_db'], 32.373, places=3)

    def test_same_as_the_advisor(self):
        report = sweep.plan_measurement_sweep({
            'mode': 'measurement', 'sweep_level_dbfs': -18.0, 'sample_rate_hz': 48000, 'sweep_length_samples': 262144,
            'averages': 2, 'ambient_noise_dba': 60.0, 'expected_spl_at_mic_dba': 75.0, 'sub_low_hz': 20.0,
            'high_hz': 20000.0})
        result = data('--ambient-db-spl', '60', '--target-sweep-spl', '75', '--averages', '2')
        self.assertEqual(result['figures']['effective_snr_db'], report['effective_snr_db'])
        self.assertEqual(statuses(result)['effective_snr'].lower(), report['checks'][2]['status'])

    def test_limit_of_the_warning(self):
        self.assertEqual(data('--ambient-db-spl', '50', '--target-sweep-spl', '67.63')['status'], 'PASS')
        result = data('--ambient-db-spl', '50', '--target-sweep-spl', '67.62')
        self.assertEqual(troubles(result), {'effective_snr': 'WARN'})

    def test_sweep_equal_to_the_noise_fails(self):
        result = data('--ambient-db-spl', '70', '--target-sweep-spl', '70')
        self.assertEqual(statuses(result)['ambient_noise'], 'FAIL')

    def test_sweep_just_above_the_noise_warns(self):
        result = data('--ambient-db-spl', '70', '--target-sweep-spl', '70.1')
        self.assertEqual(troubles(result), {'effective_snr': 'WARN'})

    def test_hvac_hum_with_a_75_db_sweep(self):
        self.assertEqual(data('--ambient-db-spl', '55', '--target-sweep-spl', '75')['status'], 'PASS')

    def test_more_noise_never_helps(self):
        previous, order = None, []
        for ambient in range(30, 100, 5):
            result = data('--ambient-db-spl', str(ambient))
            snr = result['figures']['effective_snr_db']
            if previous is not None:
                self.assertAlmostEqual(previous - snr, 5, places=5)
            previous = snr
            order.append(verifier.STATUSES.index(result['status']))
        self.assertEqual(order, sorted(order))
        self.assertEqual(set(order), {0, 1, 2})

    def test_averages_help(self):
        low, high = (data('--preset', FAN, '--averages', count) for count in ('1', '4'))
        self.assertAlmostEqual(high['figures']['effective_snr_db'] - low['figures']['effective_snr_db'], 6.0206, places=3)
        self.assertEqual((low['status'], high['status']), ('WARN', 'PASS'))

    def test_longer_sweep_helps(self):
        self.assertEqual(data('--preset', FAN, '--sweep-samples', '1048576')['status'], 'PASS')

    def test_averages_do_not_rescue_a_buried_sweep(self):
        self.assertEqual(data('--preset', COMPRESSOR, '--averages', '256')['status'], 'FAIL')

    def test_level_moves_with_the_sweep(self):
        result = data('--sweep-dbfs', '-24')
        self.assertEqual(result['inputs']['target_sweep_spl'], 72)
        self.assertIn('moved with the sweep level, to 72 dB', result['notes'][0])

    def test_given_level_does_not_move(self):
        result = data('--sweep-dbfs', '-24', '--target-sweep-spl', '78')
        self.assertEqual(result['inputs']['target_sweep_spl'], 78)
        self.assertNotIn('moved', ' '.join(result['notes']))

    def test_moved_level_stays_in_range(self):
        self.assertEqual(data('--sweep-dbfs', '-150')['inputs']['target_sweep_spl'], 0)

    def test_very_quiet_sweep_fails(self):
        self.assertEqual(statuses(data('--sweep-dbfs', '-80'))['ambient_noise'], 'FAIL')


class Hardware(Case):
    def test_xlr_without_phantom(self):
        result = data('--preset', ECM, '--no-phantom-48v')
        self.assertEqual((result['status'], troubles(result)), ('FAIL', {'phantom_power': 'FAIL'}))

    def test_xlr_with_phantom(self):
        self.assertEqual(data('--preset', NO_PHANTOM, '--phantom-48v')['status'], 'PASS')

    def test_usb_with_phantom(self):
        self.assertEqual(troubles(data('--phantom-48v')), {'phantom_power': 'WARN'})

    def test_usb_without_phantom(self):
        self.assertIn('Not applicable', message(data('--no-phantom-48v'), 'phantom_power'))

    def test_changed_to_xlr(self):
        self.assertEqual(troubles(data('--mic-type', 'xlr')), {'phantom_power': 'FAIL'})
        self.assertEqual(troubles(data('--mic-type', 'xlr', '--phantom-48v')), {})

    def test_changed_to_usb(self):
        self.assertEqual(troubles(data('--preset', ECM, '--mic-type', 'usb')), {'phantom_power': 'WARN'})

    def test_equal_rates(self):
        for rate in ('44100', '48000', '96000'):
            self.assertEqual(data('--mic-rate-hz', rate, '--dac-rate-hz', rate)['status'], 'PASS', rate)

    def test_mismatch_either_way(self):
        for mic, dac in (('44100', '48000'), ('48000', '44100'), ('48000', '96000')):
            self.assertEqual(troubles(data('--mic-rate-hz', mic, '--dac-rate-hz', dac)), {'rate_match': 'WARN'})

    def test_mismatch_fixed(self):
        self.assertEqual(data('--preset', RATES, '--mic-rate-hz', '48000')['status'], 'PASS')

    def test_drift_is_named_for_usb_only(self):
        self.assertIn('drift', message(data('--mic-rate-hz', '44100'), 'rate_match'))
        self.assertNotIn('drift', message(data('--preset', ECM, '--mic-rate-hz', '44100'), 'rate_match'))

    def test_own_clock_is_named_for_usb_only(self):
        self.assertIn('own clock', message(data(), 'rate_match'))
        self.assertNotIn('own clock', message(data('--preset', ECM), 'rate_match'))

    def test_unsupported_dac_rate(self):
        result = data('--dac-rate-hz', '192000', '--mic-rate-hz', '192000')
        self.assertEqual(troubles(result), {'supported_rates': 'FAIL'})
        self.assertIn('at 48000 Hz', ' '.join(result['notes']))

    def test_unsupported_microphone_rate(self):
        result = data('--mic-rate-hz', '16000')
        self.assertEqual(troubles(result), {'supported_rates': 'FAIL', 'rate_match': 'WARN'})
        self.assertIn('microphone rate of 16000 Hz', message(result, 'supported_rates'))


class Orientation(Case):
    def test_microphone_does_not_suit_the_measurement(self):
        result = data('--measurement-type', 'on_axis_speaker')
        self.assertEqual(troubles(result), {'orientation_use': 'WARN'})
        self.assertIn('needs 0deg', message(result, 'orientation_use'))

    def test_microphone_turned_away_from_file_and_measurement(self):
        self.assertEqual(troubles(data('--orientation', '0deg')), {'orientation_use': 'WARN', 'orientation_file': 'WARN'})

    def test_zero_degree_file_used_on_axis(self):
        result = data('--preset', ZERO, '--orientation', '0deg', '--measurement-type', 'on_axis_speaker')
        self.assertEqual(result['status'], 'PASS')

    def test_header_of_a_file(self):
        result = self.assert_file(cal(), {})
        self.assertEqual((result['calibration']['orientation'], result['calibration']['orientation_source']),
                         ('90deg', 'header'))

    def test_header_with_the_other_orientation(self):
        self.assert_file(cal(header='* 0deg'), {'orientation_file': 'WARN'})

    def test_name_of_the_file(self):
        result = self.assert_file(cal(header='"Sens Factor =-1.35dB"'), {}, name='example_90deg.txt')
        self.assertEqual(result['calibration']['orientation_source'], 'file name')

    def test_name_with_the_other_orientation(self):
        self.assert_file(cal(header=None), {'orientation_file': 'WARN'}, name='example_0deg.txt')

    def test_header_wins_over_the_name(self):
        result = self.assert_file(cal(), {}, name='example_0deg.txt')
        self.assertEqual(result['calibration']['orientation'], '90deg')

    def test_not_stated(self):
        result = self.assert_file(cal(header=None), {'orientation_file': 'WARN'})
        self.assertIn('not stated', message(result, 'orientation_file'))
        self.assertIsNone(result['calibration']['orientation'])

    def test_both_stated(self):
        result = self.assert_file(cal(header='* 0deg and 90deg'), {'orientation_file': 'WARN'}, name='a_90deg.txt')
        self.assertIn('ambiguous', message(result, 'orientation_file'))

    def test_degree_sign_in_latin_1(self):
        self.assert_file(cal(header='* 90\u00b0').encode('latin-1'), {})


class CalibrationFormat(Case):
    def assert_good(self, content, points=31, **facts):
        result = self.assert_file(content, {})
        self.assertEqual(result['calibration']['row_count'], points)
        self.assertEqual({key: result['calibration'][key] for key in facts}, facts)
        return result

    def assert_bad_format(self, content):
        found = troubles(self.check_file(content))
        self.assertEqual(found.get('cal_format'), 'FAIL')
        return found

    def test_tabs(self):
        self.assert_good(cal(), freq_min_hz=20, freq_max_hz=20000, phase_column=False)

    def test_spaces(self):
        self.assert_good(cal(separator='   '))

    def test_commas(self):
        self.assert_good(cal(separator=','))

    def test_comma_and_space(self):
        self.assert_good(cal(separator=', '))

    def test_every_comment_sign_before_the_rows(self):
        for sign in ('*', '#', ';', '//', '"', '!'):
            with self.subTest(sign=sign):
                self.assert_good(cal(header=f'{sign} a comment, 90deg'))

    def test_every_comment_sign_between_the_rows(self):
        lines = cal().splitlines()
        for sign in ('*', '#', ';', '//', '"', '!'):
            with self.subTest(sign=sign):
                self.assert_good('\n'.join([*lines[:9], f'{sign} 5 a comment', *lines[9:]]))

    def test_comment_with_numbers_is_no_row(self):
        self.assert_good('*1000Hz\t-37.6\n* 90deg\n' + cal(header=None))

    def test_column_names(self):
        self.assert_good('* 90deg\nFreq(Hz) SPL(dB)\n' + cal(header=None))

    def test_phase_column(self):
        for separator in ('\t', ' ', ',', ', '):
            with self.subTest(separator=separator):
                self.assert_good(cal([[*row, -1.5] for row in rows()], separator=separator), phase_column=True)

    def test_phase_does_not_count_as_a_correction(self):
        self.assert_good(cal([[*row, 179.0] for row in rows()]), max_abs_offset_db=1.5)

    def test_byte_order_mark(self):
        for header in (HEADER, None):
            content = b'\xef\xbb\xbf' + cal(header=header).encode()
            result = self.check_file(content, name='mic_90deg.txt')
            self.assertEqual((result['status'], result['calibration']['row_count']), ('PASS', 31))

    def test_windows_line_ends(self):
        self.assert_good(cal(end='\r\n'))

    def test_blank_lines_and_indents(self):
        self.assert_good(cal().replace('\n', '\n\n  '))

    def test_no_line_end_at_the_end(self):
        self.assert_good(cal().rstrip())

    def test_exponents_and_signs(self):
        self.assert_good(cal([*rows()[:-1], ['2.0e4', '+1.5']]))

    def test_example_of_the_repository_style(self):
        self.assert_good(verifier.UMIK_90, sens_factor_db=-1.35)

    def test_decimal_commas_are_refused(self):
        self.assert_bad_format(cal().replace('.', ','))

    def test_unclear_commas_are_refused(self):
        points = [[20 + index * 1000, '0,5'] for index in range(21)]
        self.assert_bad_format(cal(points, header='* 90deg', separator=','))

    def test_one_column(self):
        self.assertEqual(self.assert_bad_format('\n'.join(str(row[0]) for row in rows()))['cal_row_count'], 'FAIL')

    def test_four_columns(self):
        self.assert_bad_format(cal([[*row, 0, 0] for row in rows()]))

    def test_words_between_the_rows(self):
        self.assert_bad_format(cal([*rows()[:10], ['broken', 'row'], *rows()[10:]]))

    def test_not_a_number_and_infinity(self):
        for value in ('nan', 'inf', '-inf', 'NaN'):
            with self.subTest(value=value):
                self.assert_bad_format(cal([*rows()[:10], [200, value], *rows()[11:]]))

    def test_bad_line_is_named(self):
        result = self.check_file(cal([*rows()[:3], ['40'], *rows()[4:]]))
        self.assertIn('line 5', message(result, 'cal_format'))
        self.assertIn('line 5', message(result, 'cal_import'))

    def test_content_is_not_repeated(self):
        with self.file(cal([*rows(), ['private-words', 'x']], header='* SERNO: 0000000, 90deg')) as path:
            for more in ((), ('--json',)):
                out = call('--cal-file', path, *more)[1]
                self.assertNotIn('private-words', out)
                self.assertNotIn('0000000', out)


class CalibrationContent(Case):
    def test_frequency_goes_back(self):
        points = rows()
        points[10], points[11] = points[11], points[10]
        result = self.check_file(cal(points))
        self.assertEqual(troubles(result), {'cal_import': 'FAIL', 'cal_monotonic': 'FAIL'})

    def test_duplicate_frequency(self):
        points = rows()
        points.insert(10, points[10])
        self.assertEqual(statuses(self.check_file(cal(points)))['cal_monotonic'], 'FAIL')

    def test_falling_frequencies(self):
        self.assertEqual(statuses(self.check_file(cal(rows()[::-1])))['cal_monotonic'], 'FAIL')

    def test_frequency_zero_and_below(self):
        for value in (0, -5):
            result = self.check_file(cal([[value, 0], *rows()]))
            self.assertEqual(statuses(result)['cal_monotonic'], 'FAIL', value)

    def test_low_coverage(self):
        for low, status in ((10, 'PASS'), (20, 'PASS'), (20.1, 'WARN'), (25, 'WARN'), (25.1, 'FAIL'), (100, 'FAIL')):
            with self.subTest(low=low):
                expected = {} if status == 'PASS' else {'cal_coverage_low': status}
                self.assert_file(cal(rows(low=low)), expected)

    def test_high_coverage(self):
        for high, status in ((24000, 'PASS'), (20000, 'PASS'), (19999, 'WARN'), (18000, 'WARN'), (17999, 'FAIL'),
                             (8000, 'FAIL')):
            with self.subTest(high=high):
                expected = {} if status == 'PASS' else {'cal_coverage_high': status}
                self.assert_file(cal(rows(high=high)), expected)

    def test_row_count(self):
        for count, status in ((20, 'PASS'), (19, 'WARN'), (10, 'WARN'), (9, 'FAIL'), (2, 'FAIL')):
            with self.subTest(count=count):
                expected = {} if status == 'PASS' else {'cal_row_count': status}
                self.assert_file(cal(rows(count)), expected)

    def test_one_row(self):
        found = troubles(self.check_file(cal(rows()[:1])))
        self.assertEqual((found['cal_import'], found['cal_row_count']), ('FAIL', 'FAIL'))

    def test_steps(self):
        for value, status in ((3, 'PASS'), (3.1, 'WARN'), (6, 'WARN'), (6.1, 'FAIL'), (-6.1, 'FAIL')):
            with self.subTest(value=value):
                points = [[row[0], 0] for row in rows()]
                points[15][1] = value
                self.assert_file(cal(points), {} if status == 'PASS' else {'cal_correction_steps': status})

    def test_correction_size(self):
        for value, status in ((15, 'PASS'), (15.1, 'WARN'), (-20, 'WARN'), (20.1, 'FAIL'), (-30, 'FAIL')):
            with self.subTest(value=value):     # the same offset everywhere, so that there is no step
                points = [[row[0], value] for row in rows()]
                self.assert_file(cal(points), {} if status == 'PASS' else {'cal_correction_size': status})

    def test_huge_spike(self):
        points = rows()
        points[15][1] = 90
        self.assertEqual(troubles(self.check_file(cal(points))),
                         {'cal_correction_size': 'FAIL', 'cal_correction_steps': 'FAIL'})

    def test_sens_factor_is_read(self):
        for text, value in (('Sens Factor =-1.35dB', -1.35), ('Sens Factor = 2 dB', 2), ('sens factor=-12.07dB', -12.07)):
            with self.subTest(text=text):
                result = self.assert_file(cal(header=f'"{text}, 90deg"'), {})
                self.assertEqual(result['calibration']['sens_factor_db'], value)

    def test_sens_factor_without_quotes(self):
        self.assertEqual(self.assert_file(cal(header='Sens Factor =-1.35dB, 90deg'), {})['calibration']['sens_factor_db'],
                         -1.35)

    def test_implausible_sens_factor_warns(self):
        for value, status in ((15, 'PASS'), (-15.1, 'WARN'), (31, 'WARN'), (-200, 'WARN')):
            with self.subTest(value=value):
                self.assert_file(cal(header=f'"Sens Factor ={value}dB, 90deg"'),
                                 {} if status == 'PASS' else {'cal_sens_factor': status})

    def test_unreadable_sens_factor_fails(self):
        for value in ('', 'abc', 'nan'):
            with self.subTest(value=value):
                self.assert_file(cal(header=f'"Sens Factor ={value}, 90deg"'), {'cal_sens_factor': 'FAIL'})

    def test_missing_sens_factor_passes(self):
        self.assertIn('no Sens Factor', message(self.assert_file(cal(header='* 90deg'), {}), 'cal_sens_factor'))

    def test_calibrator_offset(self):
        for value, status in (('20', 'PASS'), ('-20', 'PASS'), ('20.1', 'WARN'), ('-60', 'WARN')):
            self.assertEqual(statuses(data('--sens-offset', value))['spl_offset'], status, value)

    def test_calibrator_offset_is_judged_with_a_broken_file(self):
        result = self.check_file(b'\0', '--sens-offset', '60')
        self.assertEqual(statuses(result)['spl_offset'], 'WARN')


class DamagedFiles(Case):
    def test_empty(self):
        for content in ('', '\n\n', '* only a comment\n'):
            with self.subTest(content=content):
                found = troubles(self.check_file(content))
                self.assertEqual((found['cal_import'], found['cal_row_count']), ('FAIL', 'FAIL'))

    def test_cut_at_every_place(self):
        text = cal()
        for size in range(0, len(text) - 12, 23):
            self.assertEqual(self.check_file(text[:size])['status'], 'FAIL', size)

    def test_binary(self):
        result = self.check_file(bytes(range(256)) * 20)
        self.assertEqual(statuses(result)['cal_format'], 'FAIL')
        self.assertIn('not plain text', message(result, 'cal_format'))

    def test_binary_without_a_zero_byte(self):
        self.assertEqual(self.check_file(bytes(range(128, 256)) * 20)['status'], 'FAIL')

    def test_utf_16(self):
        self.assertEqual(self.check_file(cal().encode('utf-16'))['status'], 'FAIL')

    def test_web_page_instead_of_a_file(self):
        self.assertEqual(self.check_file('<!DOCTYPE html>\n<html><body>Not found</body></html>\n')['status'], 'FAIL')

    def test_too_large(self):
        result = self.check_file('* 90deg\n' * (calibration.MAX_TEXT // 8 + 1))
        self.assertIn('larger than', message(result, 'cal_format'))

    def test_too_many_rows(self):
        content = '\n'.join(f'{index} 0' for index in range(1, 10002))
        self.assertEqual(statuses(self.check_file(content))['cal_format'], 'FAIL')

    def test_no_permission(self):
        with self.file(cal()) as path:
            with mock.patch.object(verifier, 'open', side_effect=PermissionError(13, 'Permission denied'), create=True):
                result = data('--cal-file', path)
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn('permission denied', message(result, 'cal_format'))

    def test_other_checks_are_still_made(self):
        found = statuses(self.check_file(b'\0', '--sweep-dbfs', '-3', '--no-phantom-48v', '--mic-type', 'xlr'))
        self.assertEqual((found['measurement_ceiling'], found['phantom_power']), ('FAIL', 'FAIL'))


class CalibrationPath(Case):
    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assert_refused('--cal-file', str(Path(folder) / 'missing.cal'), text='no such regular file')

    def test_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assert_refused('--cal-file', folder, text='no such regular file')

    def test_empty_name(self):
        self.assert_refused('--cal-file', '', text='--cal-file')

    def test_device_and_pipe(self):
        self.assert_refused('--cal-file', os.devnull)
        if hasattr(os, 'mkfifo'):
            with tempfile.TemporaryDirectory() as folder:
                pipe = str(Path(folder) / 'pipe')
                os.mkfifo(pipe)
                self.assert_refused('--cal-file', pipe)

    def test_very_long_name(self):
        self.assert_refused('--cal-file', 'x' * 5000)

    def test_only_the_name_is_shown(self):
        with self.file(cal(), 'my-mic.cal') as path:
            for more in ((), ('--json',)):
                out = call('--cal-file', path, *more)[1]
                self.assertIn('my-mic.cal', out)
                self.assertNotIn(str(Path(path).parent), out)

    def test_odd_name_is_printable(self):
        with self.file(cal(), 'm\u00efc\n90deg.txt') as path:
            done = run('--cal-file', path, env={**os.environ, 'PYTHONIOENCODING': 'ascii'})
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('m\\xefc?90deg.txt', done.stdout)

    def test_file_is_not_changed(self):
        with self.file(cal()) as path:
            before = (Path(path).read_bytes(), os.stat(path).st_mtime_ns)
            data('--cal-file', path)
            self.assertEqual((Path(path).read_bytes(), os.stat(path).st_mtime_ns), before)
            self.assertEqual(os.listdir(Path(path).parent), ['mic.txt'])

    def test_file_repairs_the_truncated_preset(self):
        self.assertEqual(self.check_file(cal(), '--preset', TRUNCATED)['status'], 'PASS')

    def test_no_synthetic_note_with_a_file(self):
        self.assertIn(verifier.SYNTHETIC_NOTE, data()['notes'])
        self.assertNotIn(verifier.SYNTHETIC_NOTE, self.check_file(cal())['notes'])


class Output(Case):
    def test_keys(self):
        for result in data('--all')['results']:
            self.assertEqual(set(result), KEYS)
            self.assertEqual((result['schema_version'], result['applied'], result['live_sound_changed']), (1, False, False))

    def test_keys_of_a_check(self):
        for result in data('--all')['results']:
            for check in result['checks']:
                self.assertEqual(set(check), {'name', 'group', 'status', 'message', 'fix'})
                self.assertEqual(check['fix'] is None, check['status'] == 'PASS')

    def test_every_check_is_there(self):
        self.assertEqual([check['name'] for check in data()['checks']], list(verifier.CHECKS))

    def test_status_is_the_worst_check(self):
        for result in data('--all')['results']:
            self.assertEqual(result['status'], max(statuses(result).values(), key=verifier.STATUSES.index))

    def test_table_and_json_agree(self):
        for name in EXPECTED:
            code, out, err = call('--preset', name)
            result = data('--preset', name)
            self.assertEqual((code, err), (result['exit_code'], ''))
            shown = {check: status for status, check in re.findall(r'^  (PASS|WARN|FAIL)  (\w+):', out, re.M)}
            self.assertEqual(shown, statuses(result))
            self.assertTrue(out.endswith(f"Overall: {result['status']}\n"))

    def test_table_has_inputs_and_safety_note(self):
        out = call()[1]
        for text in ('umik1-room-sweep', '-18.0 dBFS (ceiling -12.0 dBFS)', '-26.0 dBFS (ceiling -20.0 dBFS)',
                     'microphone 48000 Hz, DAC 48000 Hz', 'Safety: Read-only'):
            self.assertIn(text, out)

    def test_table_is_narrow_ascii(self):
        out = call('--all')[1]
        self.assertTrue(out.isascii())
        self.assertLessEqual(max(map(len, out.splitlines())), verifier.WIDTH)

    def test_format_and_json(self):
        self.assertEqual(call('--format', 'json'), call('--json'))
        self.assertEqual(call('--format', 'table'), call())

    def test_same_every_time(self):
        self.assertEqual(call('--all', '--json'), call('--all', '--json'))

    def test_overrides_are_listed(self):
        result = data('--no-phantom-48v', '--averages', '2', '--sens-offset', '0')
        self.assertEqual(result['overrides'], ['averages', 'phantom_48v', 'sens_offset'])
        self.assertIn('Changed: --averages', call('--averages', '2')[1])
        self.assertNotIn('Changed:', call()[1])

    def test_presets_are_not_changed_by_options(self):
        before = data()
        data('--sweep-dbfs', '-3', '--mic-type', 'xlr')
        self.assertEqual(data(), before)

    def test_worst(self):
        self.assertEqual(verifier.worst(['PASS', 'WARN']), 'WARN')
        self.assertEqual(verifier.worst(['WARN', 'FAIL', 'PASS']), 'FAIL')
        self.assertEqual((verifier.worst([]), verifier.worst(['PASS', 'odd'])), ('FAIL', 'FAIL'))

    def test_unconfirmed_result_fails(self):
        with mock.patch.object(verifier.sweep, 'audit_sweep_plan', return_value={'ok': False, 'violations': ['Wrong.']}):
            result = data()
        self.assertEqual(troubles(result), {'advisor_audit': 'FAIL'})


class InvalidInput(Case):
    NUMBERS = ('--sweep-dbfs', '--identify-dbfs', '--ambient-db-spl', '--target-sweep-spl', '--sens-offset')
    WHOLE = ('--mic-rate-hz', '--dac-rate-hz', '--sweep-samples', '--averages')

    def test_nan_and_infinity(self):
        for option in (*self.NUMBERS, *self.WHOLE):
            for value in ('nan', 'inf', '-inf', '-nan', 'Infinity', '1e999'):
                self.assert_refused(f'{option}={value}', text=option)

    def test_no_number(self):
        for option in (*self.NUMBERS, *self.WHOLE):
            for value in ('', 'loud', '1_0', '0x10', '1,5', '\u0661'):
                self.assert_refused(f'{option}={value}', text=option)

    def test_levels_out_of_range(self):
        for value in ('-150.1', '60.1'):
            self.assert_refused(f'--sweep-dbfs={value}', text='must be from -150 to 60 dBFS')
            self.assert_refused(f'--identify-dbfs={value}', text='must be from -150 to 60 dBFS')

    def test_spl_out_of_range(self):
        for option in ('--ambient-db-spl', '--target-sweep-spl'):
            for value in ('-0.1', '150.1'):
                self.assert_refused(f'{option}={value}', text='must be from 0 to 150 dB SPL')

    def test_limits_themselves(self):
        self.assertEqual(data('--ambient-db-spl', '0', '--target-sweep-spl', '150')['status'], 'PASS')
        self.assertEqual(data('--sweep-dbfs', '60', '--identify-dbfs', '-150')['status'], 'FAIL')

    def test_rates_out_of_range(self):
        for option in ('--mic-rate-hz', '--dac-rate-hz'):
            for value in ('0', '-48000', '7999', '768001', '48000.0', '9' * 5000):
                self.assert_refused(f'{option}={value}', text=option)

    def test_sweep_out_of_range(self):
        for value in ('--averages=0', '--averages=257', '--sweep-samples=4095', '--sweep-samples=8388609'):
            self.assert_refused(value)

    def test_offset_out_of_range(self):
        self.assert_refused('--sens-offset', '200.1')

    def test_unknown_choices(self):
        for option in ('--preset', '--orientation', '--mic-type', '--measurement-type', '--format'):
            self.assert_refused(option, 'unknown', text='invalid choice')

    def test_orientation_needs_its_unit(self):
        for value in ('0', '90', '45deg', '90DEG'):
            self.assert_refused('--orientation', value)

    def test_unknown_options(self):
        for args in (('--loud',), ('extra',), ('--sweep', '-20'), ('-x',)):
            self.assert_refused(*args, text='unrecognized')

    def test_missing_values(self):
        for option in ('--preset', '--sweep-dbfs', '--cal-file'):
            code, out, err = call(option)
            self.assertEqual((code, out), (2, ''))
            self.assertRegex(err, ERROR)

    def test_preset_all_and_list_exclude_each_other(self):
        for args in (('--all', '--preset', UMIK), ('--all', '--list-presets'), ('--list-presets', '--preset', UMIK)):
            self.assert_refused(*args, text='not allowed with')

    def test_list_with_an_option(self):
        self.assert_refused('--list-presets', '--sweep-dbfs', '-20', text='--sweep-dbfs: not allowed')

    def test_line_break_in_a_value(self):
        self.assert_refused('--preset', 'a\nb\x1b[31m')

    def test_unexpected_error_has_no_traceback(self):
        with mock.patch.object(verifier, 'evaluate', side_effect=RuntimeError('inside')):
            self.assert_refused(text='RuntimeError')


class Process(Case):
    def test_exit_statuses(self):
        for args, code in (((), 0), (('--preset', RATES), 0), (('--preset', LOUD), 1), (('--list-presets',), 0),
                           (('--all',), 1)):
            done = run(*args)
            self.assertEqual((done.returncode, done.stderr), (code, ''), args)

    def test_invalid_input(self):
        done = run('--preset', 'unknown')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertRegex(done.stderr, ERROR)

    def test_help(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for text in ('--list-presets', '--cal-file', '--no-phantom-48v', '--identify-dbfs', 'Exit status', *EXPECTED):
            self.assertIn(text, done.stdout)

    def test_another_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'own.cal').write_text(cal(), encoding='utf-8')
            done = run('--cal-file', 'own.cal', '--json', cwd=folder)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(strict_json(done.stdout)['calibration']['source'], 'own.cal')
            self.assertEqual(os.listdir(folder), ['own.cal'])

    def test_reader_that_stops_early(self):
        for args, code in ((('--preset', LOUD), 1), (('--json',), 0), (('--all',), 1), (('--list-presets',), 0),
                           (('--help',), 0)):
            with self.subTest(args=args):
                read, write = os.pipe()
                os.close(read)              # before the start, so that the first write fails for certain
                try:
                    done = subprocess.run([sys.executable, '-B', str(SCRIPT), *args], stdin=subprocess.DEVNULL,
                                          stdout=write, stderr=subprocess.PIPE, timeout=120)
                finally:
                    os.close(write)
                self.assertEqual((done.returncode, done.stderr), (code, b''))

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_full_disk(self):
        with open('/dev/full', 'wb') as full:
            done = subprocess.run([sys.executable, '-B', str(SCRIPT)], stdin=subprocess.DEVNULL, stdout=full,
                                  stderr=subprocess.PIPE, text=True, timeout=120)
        self.assertEqual(done.returncode, 2)
        self.assertRegex(done.stderr, ERROR)


class Source(Case):
    # Put together from parts, so that this file does not match itself.
    PATTERN = re.compile('|'.join((r'/ho' r'me/', r'/Us' r'ers/', r'\b19' r'2\.168\.', r'\b1' r'0\.\d+\.\d+\.\d+',
                                   r'\b17' r'2\.(1[6-9]|2\d|3[01])\.', r'\.lo' r'cal\b', r'[\w.]+@[\w-]+\.\w+')))

    def test_pattern(self):
        for value in ('/ho' + 'me/someone', '19' + '2.168.1.2', 'someone@' + 'example.org'):
            self.assertRegex(value, self.PATTERN)

    def test_no_host_values_in_the_files(self):
        for path in (SCRIPT, Path(__file__)):
            self.assertNotRegex(path.read_text(encoding='utf-8'), self.PATTERN)

    def test_no_host_values_in_the_output(self):
        for args in (('--all',), ('--all', '--json'), ('--list-presets',), ('--help',)):
            out = call(*args)[1]
            self.assertNotRegex(out, self.PATTERN)
            self.assertNotIn(str(ROOT), out)

    @functools.cached_property
    def tree(self):
        return ast.parse(SCRIPT.read_text(encoding='utf-8'))

    def test_imports(self):
        found = {alias.name.split('.')[0] for node in ast.walk(self.tree) if isinstance(node, ast.Import)
                 for alias in node.names}
        found |= {node.module.split('.')[0] for node in ast.walk(self.tree) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(found - {'garage_audio'}, sys.stdlib_module_names)
        self.assertFalse(found & {'socket', 'subprocess', 'urllib', 'http', 'ctypes'})

    def test_files_are_only_opened_for_reading(self):
        calls = [node for node in ast.walk(self.tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == 'open']
        self.assertEqual([call.args[1].value for call in calls], ['rb'])

    def test_ceilings_are_not_defined_again(self):
        text = SCRIPT.read_text(encoding='utf-8')
        code = text.split('"""', 2)[2]
        self.assertNotRegex(code, r'-12(\.0)?\b|-20(\.0)?\b(?! \*)')


if __name__ == '__main__':
    unittest.main()
