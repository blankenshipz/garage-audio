"""Tests of check_sweep_readiness.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/measurement-qa/test_sweep_readiness.py -v
"""
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'check_sweep_readiness.py'

sys.dont_write_bytecode = True      # the script must not leave a cache behind either
spec = importlib.util.spec_from_file_location('check_sweep_readiness', SCRIPT)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)    # also puts the root of the repository on sys.path
from garage_audio import measurement_qa as qa, noise_floor_advisor as nf, sweep_advisor as sa  # noqa: E402

QUIET, XLR, HVAC, CLIPPED = 'quiet-garage-umik1', 'xlr-interface-workshop', 'noisy-hvac-sweep', 'clipped-unsafe-sweep'
VERDICTS = {QUIET: ('PASS', 0), XLR: ('WARN', 0), HVAC: ('WARN', 0), CLIPPED: ('FAIL', 1)}


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


def check(result, name, advisor=None):
    return next(item['status'] for item in result['checks']
                if item['name'] == name and advisor in (None, item['advisor']))


class Case(unittest.TestCase):
    def main(self, *arguments):
        """(exit code, stdout, stderr) without a new process."""
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                code = checker.main(list(map(str, arguments)))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def result(self, *arguments, status=None):
        """The JSON result, after the checks that hold for every one of them."""
        code, out, err = self.main(*arguments, '--json')
        self.assertEqual(err, '')
        result = strict_json(out)
        self.assertEqual((result['exit_code'], result['status'] == 'FAIL'), (code, code == 1))
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        self.assertEqual(result['section_status']['advisor_audit'], 'PASS')
        reports = result['advisors']
        self.assertEqual(reports['sweep_plan'], sa.plan_measurement_sweep(reports['sweep_plan']['inputs']))
        if status is not None:
            self.assertEqual(result['status'], status, result['violations'] + result['warnings'])
        return result

    def refused(self, *arguments, naming=''):
        for output in ((), ('--json',)):
            code, out, err = self.main(*arguments, *output)
            self.assertEqual((code, out), (2, ''), arguments)
            self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
            self.assertIn(naming, err)
            self.assertNotIn('Traceback', err)
            self.assertNotIn('%%', err)


class Presets(Case):
    def verdict(self, preset):
        status, code = VERDICTS[preset]
        done = run('--preset', preset)
        self.assertEqual((done.returncode, done.stderr), (code, ''))
        self.assertEqual(done.stdout.splitlines()[-1], f'Result: {status}')
        self.assertIn(f'Overall: {status}', done.stdout)
        return self.result('--preset', preset, status=status)

    def test_quiet_garage_passes(self):
        result = self.verdict(QUIET)
        self.assertEqual((result['violations'], result['warnings']), ([], []))
        self.assertEqual(result['section_status']['captured_sweep'], 'SKIPPED')

    def test_xlr_workshop_warns_about_the_orientation_only(self):
        result = self.verdict(XLR)
        self.assertEqual(check(result, 'orientation', 'mic_calibration'), 'warn')
        self.assertEqual(len(result['warnings']), 1)

    def test_noisy_hvac_warns_about_the_snr(self):
        result = self.verdict(HVAC)
        self.assertEqual(check(result, 'effective_snr'), 'warn')
        self.assertLess(result['figures']['effective_snr_db'], sa.MIN_SNR_DB)
        self.assertGreater(result['figures']['base_snr_db'], 0)

    def test_clipped_sweep_fails_for_the_level_and_the_clipping(self):
        result = self.verdict(CLIPPED)
        self.assertEqual((check(result, 'level_ceiling'), check(result, 'playback_level'),
                          check(result, 'input_overload')), ('fail',) * 3)

    def test_the_verdicts_cover_every_preset(self):
        self.assertEqual(set(VERDICTS), set(checker.PRESETS))

    def test_the_default_preset(self):
        self.assertEqual(self.main(), self.main('--preset', QUIET))

    def test_list_presets(self):
        code, out, err = self.main('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for preset in VERDICTS:
            self.assertIn(preset, out)

    def test_list_presets_as_json(self):
        listed = strict_json(self.main('--list-presets', '--json')[1])
        self.assertEqual((set(listed['presets']), listed['default']), (set(VERDICTS), QUIET))

    def test_the_presets_stay_as_they_are(self):
        before = copy.deepcopy(checker.PRESETS)
        checker.evaluate(QUIET, sweep_level_dbfs=-30.0, noise_preset='box_fan', averages=3)
        self.assertEqual(checker.PRESETS, before)


class Ceilings(Case):
    def test_exactly_the_measurement_ceiling(self):
        result = self.result('--sweep-level-dbfs', '-12.0', status='PASS')
        self.assertEqual(result['figures']['margin_to_ceiling_db'], 0)

    def test_just_above_the_measurement_ceiling(self):
        for level in ('-11.999', '-11.9999999999'):
            with self.subTest(level=level):
                self.assertEqual(check(self.result('--sweep-level-dbfs', level, status='FAIL'), 'level_ceiling'), 'fail')

    def test_exactly_the_identify_ceiling(self):
        result = self.result('--mode', 'identify', '--sweep-level-dbfs', '-20', status='PASS')
        self.assertEqual(result['figures']['ceiling_dbfs'], sa.IDENTIFY_CEILING_DBFS)

    def test_just_above_the_identify_ceiling(self):
        self.result('--mode', 'identify', '--sweep-level-dbfs', '-19.999', status='FAIL')

    def test_a_measurement_level_is_too_loud_to_identify(self):
        self.result('--mode', 'identify', status='FAIL')

    def test_levels_from_zero_to_the_limit_fail(self):
        for level in (0, 20, sa.LEVEL_DBFS[1]):
            with self.subTest(level=level):
                self.result('--sweep-level-dbfs', level, status='FAIL')

    def test_nothing_makes_up_for_a_level_above_the_ceiling(self):
        self.result('--sweep-level-dbfs', -11, '--ambient-dba', 20, '--averages', 8, '--expected-spl-at-mic-dba', 75,
                    status='FAIL')


class SignalToNoise(Case):
    # 48000 samples at 48 kHz are one second: the processing gain is 0 dB, so the base SNR is the effective one.
    SECOND = ('--sweep-length-samples', 48000, '--averages', 1, '--expected-spl-at-mic-dba', 75)

    def test_exactly_25_db_is_no_warning(self):
        result = self.result(*self.SECOND, '--ambient-dba', 50, status='PASS')
        self.assertEqual(result['figures']['effective_snr_db'], 25)

    def test_just_below_25_db_is_a_warning(self):
        result = self.result(*self.SECOND, '--ambient-dba', 50.01, status='WARN')
        self.assertEqual(check(result, 'effective_snr'), 'warn')

    def test_a_sweep_just_above_the_noise_is_a_warning(self):
        self.assertEqual(self.result(*self.SECOND, '--ambient-dba', 74.9)['section_status']['sweep_plan'], 'WARN')

    def test_a_sweep_buried_in_the_noise_fails(self):
        for ambient in (75, 79):
            with self.subTest(ambient=ambient):
                result = self.result(*self.SECOND, '--ambient-dba', ambient, status='FAIL')
                self.assertEqual((check(result, 'ambient_noise'), check(result, 'tool_noise')), ('fail', 'pass'))

    def test_options_reach_the_target(self):
        options = self.result('--preset', HVAC)['figures']['options_for_target_snr']
        self.assertTrue(options)
        for option in options:
            self.assertGreaterEqual(option['effective_snr_db'], sa.TARGET_SNR_DB)
            result = self.result('--preset', HVAC, '--averages', option['averages'], '--sweep-length-samples',
                                 option['sweep_length_samples'])
            self.assertEqual(result['figures']['effective_snr_db'], option['effective_snr_db'])
            self.assertEqual(result['section_status']['sweep_plan'], 'PASS')

    def test_a_loud_tool_fails(self):
        result = self.result('--noise-preset', 'table_saw', status='FAIL')
        self.assertEqual(result['section_status']['noise_floor'], 'FAIL')

    def test_a_quieter_sweep_is_expected_to_be_quieter_at_the_microphone(self):
        result = self.result('--sweep-level-dbfs', -40)
        self.assertEqual(result['inputs']['expected_spl_at_mic_dba'], 56)
        self.assertTrue(any('was moved' in note for note in result['notes']))
        self.result('--sweep-level-dbfs', sa.LEVEL_DBFS[0], status='FAIL')

    def test_a_stated_expected_level_stays(self):
        result = self.result('--sweep-level-dbfs', -40, '--expected-spl-at-mic-dba', 70)
        self.assertEqual(result['inputs']['expected_spl_at_mic_dba'], 70)
        self.assertFalse(any('was moved' in note for note in result['notes']))


class Captured(Case):
    def judged(self, peak, *more, status=None):
        return self.result('--peak-input-dbfs', peak, *more, status=status)

    def test_a_good_recording(self):
        result = self.judged(-14, '--recorded-noise-floor-dbfs', -58, status='PASS')
        self.assertEqual((result['section_status']['captured_sweep'], result['figures']['recorded_snr_db']), ('PASS', 44))

    def test_the_limits_of_the_peak(self):
        for peak, status in ((-3.01, 'PASS'), (-3, 'WARN'), (-0.51, 'WARN'), (-0.5, 'FAIL'), (1, 'FAIL'),
                             (-35, 'PASS'), (-35.1, 'WARN'), (-45, 'WARN'), (-45.1, 'FAIL')):
            with self.subTest(peak=peak):
                self.judged(peak, '--recorded-noise-floor-dbfs', -90, status=status)

    def test_the_limits_of_the_recorded_snr(self):
        for floor, status in ((-39, 'PASS'), (-38.9, 'WARN'), (-29, 'WARN'), (-28.9, 'FAIL'), (-5, 'FAIL')):
            with self.subTest(floor=floor):
                self.judged(-14, '--recorded-noise-floor-dbfs', floor, status=status)

    def test_drift_jitter_and_distortion(self):
        for option, good, warn, fail in (('--loopback-drift-ms', 0.5, -0.6, 2.1), ('--timing-jitter-ms', -0.5, 0.6, -2.1),
                                         ('--thd-pct', 2, 2.1, 5.1)):
            for value, status in ((good, 'PASS'), (warn, 'WARN'), (fail, 'FAIL')):
                with self.subTest(option=option, value=value):
                    self.judged(-14, option, value, status=status)

    def test_an_unknown_noise_floor_is_skipped(self):
        result = self.judged(-14, status='PASS')
        self.assertEqual(check(result, 'snr'), 'skipped')
        self.assertIsNone(result['figures']['recorded_snr_db'])

    def test_a_recording_needs_its_peak(self):
        for option in ('--recorded-noise-floor-dbfs', '--loopback-drift-ms', '--timing-jitter-ms', '--thd-pct'):
            self.refused(option, 1, naming='--peak-input-dbfs')

    def test_the_clipped_preset_can_be_repaired(self):
        self.result('--preset', CLIPPED, '--sweep-level-dbfs', -18, status='FAIL')
        self.result('--preset', CLIPPED, '--peak-input-dbfs', -14, status='FAIL')
        self.result('--preset', CLIPPED, '--sweep-level-dbfs', -18, '--peak-input-dbfs', -14, status='PASS')


class Calibration(Case):
    def file(self, content, name='mic.txt'):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    def test_a_file_is_judged_like_the_example(self):
        path = self.file(checker.example_calibration('usb', '90deg'))
        result = self.result('--calibration-file', path, status='PASS')
        self.assertEqual(result['advisors'], self.result()['advisors'])
        self.assertNotIn(checker.SYNTHETIC_NOTE, result['notes'])

    def test_the_folder_of_the_file_is_not_shown(self):
        path = self.file(checker.example_calibration('usb', '90deg'))
        for output in ('table', 'json'):
            text = self.main('--calibration-file', path, '--format', output)[1]
            self.assertIn('mic.txt', text)
            self.assertNotIn(str(path.parent), text)

    def test_a_file_that_is_not_what_was_stated_fails(self):
        path = self.file(checker.example_calibration('usb', '0deg'))
        result = self.result('--calibration-file', path, '--cal-orientation', '90deg', status='FAIL')
        self.assertEqual(check(result, 'orientation', 'calibration_file'), 'fail')

    def test_a_file_for_another_measurement_is_a_warning(self):
        path = self.file(checker.example_calibration('usb', '0deg'))
        self.result('--calibration-file', path, status='WARN')
        self.result('--calibration-file', path, '--measurement-type', 'on_axis_speaker', status='PASS')

    def test_a_file_without_an_orientation_is_a_warning(self):
        path = self.file(checker.example_calibration('usb', '90deg').replace(', 90deg', ''))
        result = self.result('--calibration-file', path, status='WARN')
        self.assertEqual(check(result, 'orientation', 'calibration_file'), 'warn')

    def test_a_phase_column_is_allowed(self):
        lines = checker.example_calibration('usb', '90deg').splitlines()
        for separator in ('\t', ', '):
            rows = [separator.join((*line.split('\t'), '-12.5')) for line in lines[1:]]
            result = self.result('--calibration-file', self.file('\n'.join([lines[0], *rows])), status='PASS')
            self.assertEqual(result['advisors']['mic_calibration']['valid_point_count'], len(rows))

    def test_damaged_files_fail(self):
        good = checker.example_calibration('usb', '90deg')
        for content in ('', 'no numbers here\n', good + '30000\tnan\n', good + '10\t0.5\n', good + '30000\n'):
            with self.subTest(content=content[-20:]):
                result = self.result('--calibration-file', self.file(content), status='FAIL')
                self.assertEqual(result['section_status']['calibration'], 'FAIL')

    def test_latin_1_and_a_byte_order_mark(self):
        text = checker.example_calibration('usb', '90deg').replace('90deg', '90\N{DEGREE SIGN}')
        for encoding in ('latin-1', 'utf-8-sig'):
            self.result('--calibration-file', self.file(text.encode(encoding)), status='PASS')

    def test_files_that_cannot_be_read(self):
        folder = self.file('x').parent
        for path in (folder, folder / 'missing.txt', self.file(b'20\t0\0\n'), self.file(b' ' * (qa.MAX_INPUT_BYTES + 1))):
            self.refused('--calibration-file', path, naming='--calibration-file')

    def test_no_calibration(self):
        self.assertEqual(check(self.result('--no-calibration', status='FAIL'), 'calibration_present'), 'fail')
        result = self.result('--no-calibration', '--mic', 'xlr', status='WARN')
        self.assertIsNone(result['advisors']['mic_calibration'])
        self.assertIn('calibration: none', self.main('--no-calibration')[1])

    def test_orientation_and_measurement_type(self):
        for orientation, use, status in (('0deg', 'room_omni', 'WARN'), ('90deg', 'on_axis_speaker', 'WARN'),
                                         ('0deg', 'on_axis_speaker', 'PASS'), ('90deg', 'room_omni', 'PASS')):
            with self.subTest(orientation=orientation, use=use):
                self.result('--cal-orientation', orientation, '--measurement-type', use, status=status)


class Advisors(Case):
    """The results are those of direct calls with the same values, written out here."""

    def test_the_sweep_plan(self):
        result = self.result('--mode', 'identify', '--sweep-level-dbfs', -24, '--ambient-dba', 45, '--averages', 3,
                             '--expected-spl-at-mic-dba', 70, '--sample-rate', 96000, '--sweep-length-samples', 65536,
                             '--start-hz', 30, '--stop-hz', 18000)
        direct = sa.plan_measurement_sweep({
            'mode': 'identify', 'sweep_level_dbfs': -24, 'sample_rate_hz': 96000, 'sweep_length_samples': 65536,
            'averages': 3, 'ambient_noise_dba': 45, 'expected_spl_at_mic_dba': 70, 'sub_low_hz': 30, 'high_hz': 18000})
        self.assertEqual(result['advisors']['sweep_plan'], direct)
        for name in ('margin_to_ceiling_db', 'base_snr_db', 'effective_snr_db', 'options_for_target_snr'):
            self.assertEqual(result['figures'][name], direct[name])

    def test_the_captured_sweep(self):
        result = self.result('--peak-input-dbfs', -2, '--recorded-noise-floor-dbfs', -24, '--thd-pct', 3)
        self.assertEqual(result['advisors']['captured_sweep'], qa.audit_sweep_quality(
            {'playback_level_dbfs': -18, 'peak_input_dbfs': -2, 'noise_floor_dbfs': -24, 'thd_pct': 3}))

    def test_the_noise_floor_of_a_level(self):
        result = self.result('--ambient-dba', 66, '--sweep-length-samples', 4194304, '--averages', 2)
        self.assertEqual(result['advisors']['noise_floor'], nf.evaluate_noise_floor(
            {'ambient_dba': 66, 'target_listening_dba': 78, 'session_minutes': 4194304 / 48000 * 2 / 60}))

    def test_the_noise_floor_of_every_preset(self):
        for item in nf.noise_presets():
            with self.subTest(preset=item['preset']):
                result = self.result('--noise-preset', item['preset'])
                self.assertEqual(result['advisors']['noise_floor'], nf.evaluate_noise_floor(
                    {'preset': item['preset'], 'target_listening_dba': 78, 'session_minutes': 262144 / 48000 / 60}))
                self.assertEqual(result['advisors']['sweep_plan']['inputs']['ambient_noise_dba'], item['ambient_dba'])

    def test_the_calibration(self):
        result, text = self.result('--preset', XLR), checker.example_calibration('xlr', '0deg')
        self.assertEqual(result['advisors']['calibration_file'],
                         qa.audit_calibration_file(text, expected_orientation='0deg'))
        self.assertEqual(result['advisors']['mic_calibration'], sa.validate_mic_calibration(
            {'text': text, 'orientation': '0deg', 'measurement_type': 'room_omni'}))

    def test_the_audits(self):
        result = self.result('--preset', CLIPPED)
        plan = result['advisors']['sweep_plan']
        self.assertEqual(result['audits']['sweep_plan'], sa.audit_sweep_plan(
            {'function': 'plan_measurement_sweep', 'payload': plan['inputs']}, plan))
        self.assertEqual(result['audits']['noise_floor'], nf.audit_noise_plan(result['advisors']['noise_floor']))

    def test_a_result_that_hides_a_level_above_the_ceiling_fails(self):
        real = sa.plan_measurement_sweep
        honest = real(checker.sweep_payload(checker.build_plan(QUIET, {})[0]))
        with mock.patch.object(sa, 'plan_measurement_sweep', return_value=honest):
            result = checker.evaluate(QUIET, sweep_level_dbfs=-3.0)
        self.assertEqual((result['status'], result['section_status']['advisor_audit']), ('FAIL', 'FAIL'))

    def test_unknown_verdicts_fail(self):
        for word in ('ok', '', None, 1, ['pass']):
            self.assertEqual(checker.to_status(word), 'FAIL')
        self.assertEqual(checker.worst([]), 'FAIL')
        self.assertEqual(checker.worst(['SKIPPED']), 'FAIL')
        self.assertEqual(checker.worst(['PASS', 'SKIPPED', 'WARN']), 'WARN')

    def test_the_limits_of_the_options_are_accepted_by_the_advisors(self):
        for option, values in (('--sweep-level-dbfs', sa.LEVEL_DBFS), ('--expected-spl-at-mic-dba', checker.SPL_DBA),
                               ('--ambient-dba', checker.AMBIENT_DBA), ('--averages', sa.AVERAGES),
                               ('--sweep-length-samples', sa.SWEEP_SAMPLES), ('--sample-rate', sa.SAMPLE_RATES_HZ),
                               ('--peak-input-dbfs', sa.LEVEL_DBFS)):
            for value in values:
                with self.subTest(option=option, value=value):
                    self.result(option, value)


class Output(Case):
    def test_the_fields_of_the_json(self):
        result = self.result('--averages', 2, '--ambient-dba', 40)
        self.assertEqual(set(result), {
            'schema_version', 'applied', 'live_sound_changed', 'preset', 'about', 'status', 'exit_code', 'section_status',
            'overrides', 'inputs', 'figures', 'checks', 'violations', 'warnings', 'recommendations', 'notes', 'advisors',
            'audits'})
        self.assertEqual(result['overrides'], ['ambient_dba', 'averages'])
        self.assertEqual(set(result['section_status']), set(checker.SECTIONS))
        self.assertIsNone(result['inputs']['noise_preset'])

    def test_json_and_format_json_are_the_same(self):
        self.assertEqual(self.main('--json'), self.main('--format', 'json'))

    def test_the_table_has_everything_the_json_has(self):
        for preset in VERDICTS:
            result, table = self.result('--preset', preset), self.main('--preset', preset)[1]
            for item in result['checks']:
                self.assertIn(f"{item['name']}: {item['message']}", table)
            for field in ('violations', 'warnings', 'recommendations', 'notes'):
                for text in result[field]:
                    self.assertIn(f'  - {text}', table)

    def test_the_table_has_the_key_figures(self):
        table = self.main('--preset', HVAC)[1]
        for text in ('margin 8 dB', 'Base SNR        19.93 dB', 'Effective SNR   24.29 dB', 'longer sweep: 2097152 samples',
                     'more averages: 131072 samples'):
            self.assertIn(text, table)

    def test_the_help_names_every_option(self):
        code, out, err = self.main('--help')
        self.assertEqual((code, err), (0, ''))
        for option in ('--preset', '--list-presets', '--json', '--mode', '--sweep-level-dbfs', '--ambient-dba',
                       '--ambient-noise-dba', '--expected-spl-at-mic-dba', '--noise-preset', '--mic', '--cal-orientation',
                       '--measurement-type', '--calibration-file', '--no-calibration', '--sample-rate',
                       '--sweep-length-samples', '--sweep-seconds', '--averages', '--start-hz', '--stop-hz',
                       '--peak-input-dbfs', '--recorded-noise-floor-dbfs', '--loopback-drift-ms', '--timing-jitter-ms',
                       '--thd-pct', *VERDICTS):
            self.assertIn(option, out)

    def test_both_names_of_the_ambient_noise(self):
        self.assertEqual(self.main('--ambient-dba', 44), self.main('--ambient-noise-dba', 44))

    def test_seconds_become_samples(self):
        result = self.result('--sweep-seconds', 2.5, '--sample-rate', 44100)
        self.assertEqual((result['inputs']['sweep_length_samples'], result['figures']['duration_s']), (110250, 2.5))


class Refusals(Case):
    NUMBERS = ('--sweep-level-dbfs', '--expected-spl-at-mic-dba', '--ambient-dba', '--start-hz', '--stop-hz',
               '--sweep-seconds', '--sweep-length-samples', '--averages', '--sample-rate', '--peak-input-dbfs',
               '--recorded-noise-floor-dbfs', '--loopback-drift-ms', '--timing-jitter-ms', '--thd-pct')

    def test_not_a_finite_number(self):
        for option in self.NUMBERS:
            for value in ('nan', 'inf', '-inf', '1e999', 'loud', ''):
                with self.subTest(option=option, value=value):
                    self.refused(f'{option}={value}', naming=option)

    def test_minus_infinity_as_a_word_of_its_own(self):
        self.refused('--sweep-level-dbfs', '-inf', naming='--sweep-level-dbfs')

    def test_zero_where_it_is_not_allowed(self):
        for option in ('--start-hz', '--stop-hz', '--sweep-seconds', '--sweep-length-samples', '--averages',
                       '--sample-rate', '--expected-spl-at-mic-dba'):
            self.refused(option, 0, naming=option)

    def test_negative_where_it_is_not_allowed(self):
        for option in ('--start-hz', '--stop-hz', '--sweep-seconds', '--sweep-length-samples', '--averages',
                       '--sample-rate', '--expected-spl-at-mic-dba', '--ambient-dba', '--thd-pct'):
            self.refused(option, -1, naming=option)

    def test_out_of_range(self):
        for option, value in (('--sweep-level-dbfs', -150.1), ('--sweep-level-dbfs', 60.1), ('--ambient-dba', 140.1),
                              ('--expected-spl-at-mic-dba', 29.9), ('--expected-spl-at-mic-dba', 110.1),
                              ('--averages', 257), ('--sweep-length-samples', 4095), ('--sweep-length-samples', 8388609),
                              ('--sample-rate', 22050), ('--sweep-seconds', 0.01), ('--sweep-seconds', 180),
                              ('--stop-hz', 48001), ('--thd-pct', 1e7), ('--peak-input-dbfs', 61)):
            with self.subTest(option=option, value=value):
                self.refused(option, value, naming=option)

    def test_fractions_where_whole_numbers_are_needed(self):
        for option in ('--averages', '--sweep-length-samples', '--sample-rate'):
            self.refused(option, '48000.5', naming=option)

    def test_the_frequency_range(self):
        for arguments in (('--start-hz', 20000), ('--stop-hz', 20), ('--stop-hz', 24000),
                          ('--stop-hz', 22050, '--sample-rate', 44100)):
            self.refused(*arguments, naming='--stop-hz')

    def test_sweeps_that_take_too_long(self):
        self.refused('--averages', 256, '--sweep-length-samples', 8388608, naming='240')

    def test_unknown_names(self):
        for option in ('--preset', '--mode', '--noise-preset', '--mic', '--cal-orientation', '--measurement-type',
                       '--format'):
            self.refused(option, 'bogus', naming=option)

    def test_unknown_options_and_words(self):
        for arguments in (('--bogus',), ('--averag', 2), ('word',), ('--two\nlines',)):
            self.refused(*arguments, naming='unrecognized')

    def test_missing_values(self):
        for option in (*self.NUMBERS, '--preset', '--mode', '--noise-preset', '--mic', '--cal-orientation',
                       '--measurement-type', '--calibration-file'):
            code, out, err = self.main(option)
            self.assertEqual((code, out, err), (2, '', f"error: argument {err[16:err.index(':', 16)]}: expected one "
                                                       'argument\n'))
            self.assertIn(option, err)

    def test_options_that_do_not_go_together(self):
        for arguments in (('--ambient-dba', 40, '--noise-preset', 'box_fan'),
                          ('--sweep-seconds', 2, '--sweep-length-samples', 65536),
                          ('--no-calibration', '--calibration-file', 'mic.txt'),
                          ('--no-calibration', '--cal-orientation', '0deg')):
            self.refused(*arguments, naming='not ')

    def test_an_unexpected_error_is_no_traceback(self):
        with mock.patch.object(sa, 'plan_measurement_sweep', side_effect=RuntimeError('boom')):
            self.refused(naming='RuntimeError')


class CommandLine(unittest.TestCase):
    def test_from_the_root_with_a_relative_path(self):
        done = subprocess.run([sys.executable, 'examples/measurement-qa/check_sweep_readiness.py', '--json'],
                              capture_output=True, text=True, cwd=ROOT, timeout=60)
        self.assertEqual((done.returncode, done.stderr, strict_json(done.stdout)['status']), (0, '', 'PASS'))

    def test_from_another_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            for preset, (_, code) in VERDICTS.items():
                here, there = run('--preset', preset), run('--preset', preset, cwd=folder)
                self.assertEqual((there.returncode, there.stdout, there.stderr), (code, here.stdout, ''))

    def test_errors_of_the_process(self):
        for arguments in (('--sweep-level-dbfs', 'nan'), ('--preset', 'bogus'), ('--bogus',), ('--averages',)):
            done = run(*arguments)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_no_file_is_written(self):
        def files():
            return {path: path.stat().st_mtime_ns for folder in (HERE, ROOT / 'garage_audio')
                    for path in folder.rglob('*')}
        with tempfile.TemporaryDirectory() as folder:
            before = files()
            for arguments in ((), ('--preset', CLIPPED, '--json'), ('--averages', 'nan')):
                self.assertNotIn('Traceback', run(*arguments, cwd=folder).stderr)
            self.assertEqual(files(), before)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_a_reader_that_stops_early(self):
        process = subprocess.Popen([sys.executable, str(SCRIPT), '--preset', CLIPPED, '--json'],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=ROOT)
        process.stdout.close()
        errors = process.stderr.read()
        process.stderr.close()
        self.assertEqual((process.wait(timeout=60), errors), (1, b''))


if __name__ == '__main__':
    unittest.main()
