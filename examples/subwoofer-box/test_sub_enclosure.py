"""Tests of verify_sub_enclosure.py. No network, no audio device, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/subwoofer-box/test_sub_enclosure.py -v
"""
import contextlib
import copy
import importlib.util
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'verify_sub_enclosure.py'

sys.dont_write_bytecode = True      # the script must not leave a cache behind either
spec = importlib.util.spec_from_file_location('verify_sub_enclosure', SCRIPT)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)   # also puts the root of the repository on sys.path
from garage_audio import dsp_linter as dl, enclosure_advisor as ea  # noqa: E402

SEALED, PROTECTED, UNPROTECTED = 'sealed-12in-garage', 'ported-15in-protected', 'ported-15in-unprotected'
DRIVERS = {SEALED: 'sealed_sub_12in', PROTECTED: 'ported_sub_15in', UNPROTECTED: 'ported_sub_15in'}
VERDICTS = {SEALED: ('PASS', 0), PROTECTED: ('PASS', 0), UNPROTECTED: ('FAIL', 1)}
NO_PROTECTION = 'NO subsonic high-pass protection'


def run(*arguments, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


def check(report, name):
    return next(item['status'] for item in report['checks'] if item['name'] == name)


class Case(unittest.TestCase):
    def result(self, *arguments, code=0):
        """The JSON result, after the checks that hold for every one of them."""
        done = run(*arguments, '--format', 'json')
        self.assertEqual((done.returncode, done.stderr), (code, ''), done.stdout[:1000])
        result = strict_json(done.stdout)
        self.assertEqual((result['exit_code'], result['status'] == 'FAIL'), (code, code == 1))
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        plan = result['inputs']
        self.assertEqual(result['audit'], ea.audit_enclosure_plan(plan))
        self.assertEqual(result['design'], ea.design_enclosure(**plan))
        linter = result['linter']
        self.assertIs(linter['checked'], plan['alignment'] == 'ported')
        if linter['checked']:
            self.assertEqual(linter['report'], dl.lint_dsp_config(
                linter['config'], ported_sub_channels=[0], port_tuning_hz=plan['fb_hz']))
        return result

    def table(self, *arguments, code=0):
        done = run(*arguments)
        self.assertEqual((done.returncode, done.stderr), (code, ''), done.stdout[:1000])
        return done.stdout

    def refused(self, *arguments, naming='error:'):
        for output in ((), ('--format', 'json')):
            done = run(*arguments, *output)
            self.assertEqual((done.returncode, done.stdout), (2, ''), arguments)
            self.assertIn('error:', done.stderr)
            self.assertIn(naming, done.stderr)
            self.assertNotIn('Traceback', done.stderr)
            self.assertLessEqual(len(done.stderr.splitlines()), 4)


class Presets(Case):
    def test_exit_codes_and_result_lines(self):
        for preset, (status, code) in VERDICTS.items():
            with self.subTest(preset=preset):
                self.assertEqual(self.table('--preset', preset, code=code).splitlines()[-1], f'Result: {status}')
                self.assertEqual(self.result('--preset', preset, code=code)['status'], status)

    def test_the_default_preset_is_the_sealed_one(self):
        self.assertEqual(run().stdout, run('--preset', SEALED).stdout)

    def test_the_presets_are_drivers_of_the_advisor(self):
        self.assertEqual({name: preset['driver'] for name, preset in verifier.PRESETS.items()}, DRIVERS)
        for name, preset in verifier.PRESETS.items():
            self.assertEqual(ea.DRIVER_PRESETS[DRIVERS[name]]['alignment'], preset['alignment'])

    def test_sealed_figures_are_those_of_the_advisor(self):
        figures, direct = self.result('--preset', SEALED)['figures'], ea.design_enclosure('sealed_sub_12in')
        for name in ('qtc', 'fc_hz', 'f3_hz', 'alignment_label', 'vb_liters', 'max_safe_power_watts'):
            self.assertEqual(figures[name], direct[name])
        self.assertEqual(figures['peak_excursion_mm'], direct['excursion']['peak_mm'])
        self.assertAlmostEqual(figures['qtc'], ea.DEFAULT_QTC, places=3)
        self.assertEqual(figures['alignment_label'], 'butterworth')

    def test_sealed_figures_are_those_of_the_formulas(self):
        figures, driver = self.result('--preset', SEALED)['figures'], ea.DRIVER_PRESETS['sealed_sub_12in']
        rise = math.sqrt(driver['vas_liters'] / figures['vb_liters'] + 1)
        self.assertAlmostEqual(figures['fc_hz'], driver['fs_hz'] * rise, places=3)
        self.assertAlmostEqual(figures['qtc'], driver['qts'] * rise, places=3)

    def test_sealed_has_nothing_ported(self):
        result = self.result('--preset', SEALED)
        for name in ('actual_tuning_hz', 'port_velocity_mps', 'chuffing_risk', 'subsonic_hpf_over_tuning'):
            self.assertIsNone(result['figures'][name])
        self.assertTrue({'fb_hz', 'port', 'subsonic_hpf_hz'}.isdisjoint(result['inputs']))
        self.assertEqual((result['linter']['report'], result['linter']['subsonic_highpass']), (None, 'skipped'))
        self.assertEqual(list(result['section_status']), ['enclosure'])

    def test_room_gain_is_a_note_for_sealed_only(self):
        for preset, (_, code) in VERDICTS.items():
            with self.subTest(preset=preset):
                notes = ' '.join(self.result('--preset', preset, code=code)['notes'])
                self.assertEqual('Not calculated by the advisor: room gain' in notes, preset == SEALED)

    def test_protected_figures_are_those_of_the_advisor(self):
        figures, direct = self.result('--preset', PROTECTED)['figures'], ea.design_enclosure('ported_sub_15in')
        for name in ('f3_hz', 'port_velocity_mps', 'subsonic_hpf_hz', 'max_safe_power_watts', 'vb_liters'):
            self.assertEqual(figures[name], direct[name])
        self.assertEqual(figures['actual_tuning_hz'], direct['port']['actual_tuning_hz'])
        self.assertEqual(figures['peak_excursion_mm'], direct['excursion']['peak_mm'])
        self.assertEqual(figures['chuffing_risk'], 'low')

    def test_the_protected_plan_is_the_default_design(self):
        plan, inputs = self.result('--preset', PROTECTED)['inputs'], ea.design_enclosure('ported_sub_15in')['inputs']
        self.assertEqual(plan, {name: inputs[name] for name in plan})
        self.assertEqual(plan['subsonic_hpf_hz'], round(ea.SUBSONIC_FACTOR * plan['fb_hz'], 1))

    def test_the_protected_filter_is_in_the_good_range(self):
        ratio = self.result('--preset', PROTECTED)['figures']['subsonic_hpf_over_tuning']
        self.assertTrue(ea.SUBSONIC_RANGE[0] <= ratio <= ea.SUBSONIC_RANGE[1])


class Unprotected(Case):
    def test_it_is_the_protected_cabinet_without_the_filter(self):
        plan = self.result('--preset', PROTECTED)['inputs']
        del plan['subsonic_hpf_hz'], plan['subsonic_hpf_type']
        self.assertEqual(self.result('--preset', UNPROTECTED, code=1)['inputs'], plan)

    def test_both_modules_fail_it(self):
        result = self.result('--preset', UNPROTECTED, code=1)
        self.assertEqual(result['section_status'], {'enclosure': 'FAIL', 'dsp_chain': 'FAIL'})
        self.assertEqual(check(result['audit'], 'subsonic_filter'), 'fail')
        self.assertEqual(check(result['linter']['report'], 'subsonic_highpass'), 'fail')
        self.assertEqual(result['linter']['subsonic_highpass'], 'fail')

    def test_it_is_flagged(self):
        self.assertIn(NO_PROTECTION, self.result('--preset', UNPROTECTED, code=1)['alert'])
        text = self.table('--preset', UNPROTECTED, code=1)
        self.assertRegex(text, rf'(?m)^!! The ported subwoofer has {NO_PROTECTION}')
        self.assertRegex(text, r'(?m)^  Subsonic filter +MISSING$')

    def test_safe_presets_are_not_flagged(self):
        for preset in (SEALED, PROTECTED):
            self.assertIsNone(self.result('--preset', preset)['alert'])
            self.assertNotIn('!!', self.table('--preset', preset))

    def test_the_figures_are_not_those_with_the_filled_in_filter(self):
        result = self.result('--preset', UNPROTECTED, code=1)
        figures, design, planned = result['figures'], result['design'], result['audit']['recalculated']
        self.assertIs(result['design_filter_filled_in'], True)
        self.assertEqual(design['verdict'], 'pass')         # why the design alone would not do
        self.assertEqual(figures['peak_excursion_mm'], design['excursion']['peak_without_hpf_mm'])
        self.assertGreater(figures['peak_excursion_mm'], figures['xmax_mm'])
        self.assertEqual(figures['port_velocity_mps'], planned['port_velocity_mps'])
        self.assertGreater(figures['port_velocity_mps'], design['port_velocity_mps'])
        self.assertEqual(figures['max_safe_power_watts'], planned['max_safe_power_watts'])
        self.assertIsNone(figures['subsonic_hpf_hz'])

    def test_a_low_power_does_not_help(self):
        result = self.result('--preset', UNPROTECTED, '--power-watts', 1, code=1)
        self.assertEqual(check(result['audit'], 'cone_excursion'), 'pass')
        self.assertIn(NO_PROTECTION, result['alert'])

    def test_no_hpf_is_the_same_as_the_unprotected_preset(self):
        first = self.result('--preset', PROTECTED, '--no-hpf', code=1)
        second = self.result('--preset', UNPROTECTED, code=1)
        for name in ('inputs', 'figures', 'audit', 'linter', 'alert'):
            self.assertEqual(first[name], second[name])

    def test_a_stated_filter_repairs_it(self):
        result = self.result('--preset', UNPROTECTED, '--hpf-hz', 19)
        self.assertEqual((result['status'], result['inputs']['subsonic_hpf_hz']), ('PASS', 19))
        self.assertIs(result['design_filter_filled_in'], False)


class Overrides(Case):
    def test_a_filter_that_is_too_low(self):
        result = self.result('--preset', PROTECTED, '--hpf-hz', 12, code=1)
        self.assertLess(result['figures']['subsonic_hpf_over_tuning'], ea.SUBSONIC_FAIL_FACTOR)
        self.assertEqual(result['section_status'], {'enclosure': 'FAIL', 'dsp_chain': 'FAIL'})
        self.assertIn('no sufficient subsonic high-pass protection: 12 Hz', result['alert'])
        self.assertIn('!! The ported', self.table('--preset', PROTECTED, '--hpf-hz', 12, code=1))

    def test_the_bands_of_the_filter(self):
        tuning = 20.0       # so that the factors give exact values
        low, high = ea.SUBSONIC_RANGE
        for factor, status in ((ea.SUBSONIC_FAIL_FACTOR - 0.001, 'FAIL'), (ea.SUBSONIC_FAIL_FACTOR, 'WARN'),
                               (low - 0.001, 'WARN'), (low, 'PASS'), (ea.SUBSONIC_FACTOR, 'PASS'), (high, 'PASS'),
                               (high + 0.001, 'WARN')):
            with self.subTest(factor=factor):
                result = verifier.evaluate(PROTECTED, port_tuning_hz=tuning, hpf_hz=factor * tuning)
                self.assertEqual(verifier.to_status(check(result['audit'], 'subsonic_filter')), status)
                self.assertEqual((result['status'], result['alert'] is not None), (status, status == 'FAIL'))

    def test_a_filter_that_only_warns(self):
        for hpf in (17, 25):
            with self.subTest(hpf=hpf):
                result = self.result('--preset', PROTECTED, '--hpf-hz', hpf)
                self.assertEqual(result['section_status'], {'enclosure': 'WARN', 'dsp_chain': 'PASS'})
                self.assertEqual((result['status'], result['alert']), ('WARN', None))

    def test_the_port_tuning_moves_the_recommended_filter(self):
        result = self.result('--preset', PROTECTED, '--port-tuning-hz', 30)
        self.assertEqual((result['figures']['actual_tuning_hz'], result['inputs']['subsonic_hpf_hz']), (30, 24))
        self.assertEqual(result['linter']['report']['inputs']['port_tuning_hz'], 30)
        self.assertEqual(result['inputs']['port'], ea.design_enclosure('ported_sub_15in', fb_hz=30)['inputs']['port'])

    def test_a_filter_that_is_too_low_for_another_tuning(self):
        self.result('--preset', PROTECTED, '--hpf-hz', 19)
        self.result('--preset', PROTECTED, '--hpf-hz', 19, '--port-tuning-hz', 30, code=1)

    def test_the_box_of_a_sealed_cabinet(self):
        result = self.result('--box-liters', 20)
        driver = ea.DRIVER_PRESETS['sealed_sub_12in']
        self.assertAlmostEqual(result['figures']['qtc'], 2 * driver['qts'], places=3)      # Vas / Vb is 3
        self.assertEqual(result['figures']['fc_hz'], 2 * driver['fs_hz'])
        self.assertEqual(result['figures']['alignment_label'], 'underdamped')

    def test_a_boomy_box_warns(self):
        result = self.result('--box-liters', 10)
        self.assertGreater(result['figures']['qtc'], ea.MAX_QTC)
        self.assertEqual((result['status'], check(result['audit'], 'response')), ('WARN', 'warn'))

    def test_the_box_of_a_ported_cabinet(self):
        result = self.result('--preset', PROTECTED, '--box-liters', 180)
        direct = ea.design_enclosure('ported_sub_15in', vb_liters=180)
        self.assertEqual((result['figures']['vb_liters'], result['figures']['f3_hz']), (180, direct['f3_hz']))

    def test_the_power_drives_the_port_velocity(self):
        warn, fail = ea.PORT_VELOCITY_MPS
        for watts, risk, status, code in ((100, 'low', 'PASS', 0), (200, 'possible', 'WARN', 0),
                                          (300, 'severe', 'FAIL', 1)):
            with self.subTest(watts=watts):
                result = self.result('--preset', PROTECTED, '--power-watts', watts, code=code)
                velocity = result['figures']['port_velocity_mps']
                self.assertEqual((result['figures']['chuffing_risk'], result['status']), (risk, status))
                self.assertEqual((velocity > warn, velocity > fail), (status != 'PASS', status == 'FAIL'))
                self.assertIsNone(result['alert'])

    def test_power_and_filter_do_not_swap_the_port(self):
        port = verifier.build_plan(PROTECTED)['port']
        for options in ({'power_watts': 2000.0}, {'hpf_hz': 10.0}, {'no_hpf': True}):
            with self.subTest(options=options):
                self.assertEqual(verifier.build_plan(PROTECTED, **options)['port'], port)

    def test_power_above_the_rating(self):
        result = self.result('--power-watts', 301, code=1)
        self.assertEqual(check(result['audit'], 'thermal_power'), 'fail')

    def test_a_filter_on_a_sealed_cabinet_is_reported(self):
        result, plain = self.result('--hpf-hz', 20), self.result()
        self.assertEqual((result['status'], result['figures']['subsonic_hpf_hz']), ('PASS', 20))
        self.assertLess(result['figures']['peak_excursion_mm'], plain['figures']['peak_excursion_mm'])
        self.assertRegex(self.table('--hpf-hz', 20), r'Subsonic filter +20 Hz, stated but not needed')

    def test_the_overrides_are_listed(self):
        self.assertEqual(self.result()['overrides'], {})
        self.assertEqual(self.result('--preset', PROTECTED, '--hpf-hz', 19, '--box-liters', 150)['overrides'],
                         {'hpf_hz': 19, 'box_liters': 150})


class Output(Case):
    def test_json_fields(self):
        for preset, (_, code) in VERDICTS.items():
            result = self.result('--preset', preset, code=code)
            self.assertEqual((result['schema_version'], result['preset']), (verifier.SCHEMA_VERSION, preset))
            for name in ('inputs', 'figures', 'thresholds', 'audit', 'design', 'linter', 'notes', 'section_status'):
                self.assertIn(name, result)

    def test_thresholds_are_those_of_the_modules(self):
        self.assertEqual(self.result()['thresholds'], {
            'port_velocity_warn_mps': ea.PORT_VELOCITY_MPS[0], 'port_velocity_fail_mps': ea.PORT_VELOCITY_MPS[1],
            'subsonic_recommended_factor': ea.SUBSONIC_FACTOR, 'subsonic_good_range': list(ea.SUBSONIC_RANGE),
            'subsonic_fail_factor': ea.SUBSONIC_FAIL_FACTOR, 'linter_subsonic_share': dl.SUBSONIC_SHARE})

    def test_the_documented_thresholds(self):
        self.assertEqual((ea.PORT_VELOCITY_MPS, ea.SUBSONIC_FACTOR, ea.SUBSONIC_RANGE), ((17, 25), 0.8, (0.75, 0.85)))
        self.assertEqual((ea.SUBSONIC_FAIL_FACTOR, dl.SUBSONIC_SHARE), (0.65, 0.65))

    def test_sealed_table(self):
        text = self.table()
        for label in ('Qtc', 'Resonance fc', 'Response f3', 'Cone excursion', 'butterworth', '[SKIPPED] DSP chain',
                      'room gain', ea.SAFETY_NOTE):
            self.assertIn(label, text)
        self.assertNotIn('Port tuning', text)

    def test_ported_table(self):
        text = self.table('--preset', PROTECTED)
        for label in ('Port tuning Fb', 'Port air velocity', 'chuffing risk low', 'Cone excursion', 'Recommended',
                      '[PASS] Enclosure', '[PASS] DSP chain'):
            self.assertIn(label, text)
        self.assertRegex(text, r'(?m)^  PASS +subsonic_highpass: ')

    def test_every_finding_is_in_the_table(self):
        arguments = ('--preset', UNPROTECTED, '--power-watts', 200)
        result, text = self.result(*arguments, code=1), self.table(*arguments, code=1)
        for report in (result['audit'], result['linter']['report']):
            for field in ('violations', 'warnings', 'recommendations'):
                for finding in report[field]:
                    self.assertIn(f'  - {finding}\n', text)

    def test_a_load_is_rounded_up(self):
        self.assertEqual(verifier.rounded_up(17.0001, 'm/s'), '17.01 m/s')
        self.assertEqual(verifier.rounded_up(17.0, 'm/s'), '17 m/s')
        self.assertEqual(verifier.rounded_up(None, 'm/s'), 'none')

    def test_help(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        for text in (*VERDICTS, '--hpf-hz', '--port-tuning-hz', '--box-liters', '--power-watts', '--no-hpf',
                     '--format', 'Exit status'):
            self.assertIn(text, done.stdout)


class DspChain(Case):
    def test_the_configuration(self):
        config = self.result('--preset', PROTECTED)['linter']['config']
        self.assertEqual(config['filters']['subsonic'], {
            'type': 'BiquadCombo', 'parameters': {'type': 'ButterworthHighpass', 'freq': 19.0, 'order': 4}})
        self.assertEqual(config['pipeline'][-1]['names'], ['subsonic', 'sub_lowpass', 'sub_limiter'])

    def test_the_linter_sees_the_filters(self):
        channel, = self.result('--preset', PROTECTED)['linter']['report']['channels']
        self.assertEqual((channel['highpass_hz'], channel['lowpass_hz']), (19, verifier.CROSSOVER_HZ))
        self.assertEqual((channel['role'], channel['label']), ('ported_sub', 'sub'))
        self.assertEqual(channel['limiter_ceiling_db'], verifier.CLIP_LIMIT_DB)
        self.assertLessEqual(channel['peak_gain_db'], 0)

    def test_without_a_filter_only_the_subsonic_check_fails(self):
        report = self.result('--preset', UNPROTECTED, code=1)['linter']['report']
        self.assertNotIn('subsonic', report['channels'][0]['filters'])
        self.assertIsNone(report['channels'][0]['highpass_hz'])
        self.assertEqual([item['name'] for item in report['checks'] if item['status'] == 'fail'],
                         ['subsonic_highpass'])

    def test_both_modules_agree_at_every_tuning(self):
        for tuning in (*ea.FB_HZ, 15.0, 23.456, 45.0, 100.0):
            for factor in (0.6, 0.65, 0.8, 1.0):
                if not ea.SUBSONIC_HPF_HZ[0] <= factor * tuning <= ea.SUBSONIC_HPF_HZ[1]:
                    continue
                with self.subTest(tuning=tuning, factor=factor):
                    result = verifier.evaluate(PROTECTED, port_tuning_hz=tuning, hpf_hz=factor * tuning)
                    failed = check(result['audit'], 'subsonic_filter') == 'fail'
                    self.assertEqual(failed, factor < 0.65)
                    self.assertEqual(result['linter']['report']['verdict'], 'fail' if failed else 'pass')


class Refusals(Case):
    def test_not_finite(self):
        for name in verifier.NUMBERS:
            for value in ('nan', 'inf', '-inf', '1e999'):
                with self.subTest(name=name, value=value):
                    option = verifier.flag(name)
                    self.refused('--preset', PROTECTED, f'{option}={value}', naming=option)

    def test_minus_inf_as_a_separate_word(self):
        self.refused('--hpf-hz', '-inf', naming='--hpf-hz')

    def test_negative_and_zero(self):
        for name in verifier.NUMBERS:
            for value in ('-1', '0', '-0.0'):
                with self.subTest(name=name, value=value):
                    option = verifier.flag(name)
                    self.refused('--preset', PROTECTED, option, value, naming=option)

    def test_not_a_number(self):
        for value in ('low', '', '19Hz', '1,5'):
            with self.subTest(value=value):
                self.refused('--preset', PROTECTED, '--hpf-hz', value, naming='--hpf-hz')

    def test_the_limits_are_those_of_the_advisor(self):
        for name, limits in (('hpf_hz', ea.SUBSONIC_HPF_HZ), ('port_tuning_hz', ea.FB_HZ),
                             ('box_liters', ea.VB_LITERS), ('power_watts', ea.INPUT_POWER_W)):
            for value, accepted in ((limits[0], True), (limits[1], True), (limits[0] - 0.001, False),
                                    (limits[1] + 0.001, False)):
                with self.subTest(name=name, value=value), contextlib.redirect_stderr(io.StringIO()), \
                        contextlib.redirect_stdout(io.StringIO()):
                    arguments = ['--preset', PROTECTED, f'{verifier.flag(name)}={value}']
                    if accepted:
                        self.assertIn(verifier.main(arguments), (0, 1))
                    else:
                        with self.assertRaises(SystemExit) as caught:
                            verifier.main(arguments)
                        self.assertEqual(caught.exception.code, 2)

    def test_unknown_names(self):
        self.refused('--preset', 'ported-18in', naming='--preset')
        done = run('--format', 'yaml')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertIn('--format', done.stderr)
        self.assertNotIn('Traceback', done.stderr)

    def test_unknown_option_stray_word_and_missing_value(self):
        self.refused('--volume', '3')
        self.refused('stray')
        done = run('--hpf-hz')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertNotIn('Traceback', done.stderr)

    def test_options_of_a_ported_cabinet_on_a_sealed_one(self):
        self.refused('--preset', SEALED, '--port-tuning-hz', 25, naming='--port-tuning-hz: preset')
        self.refused('--preset', SEALED, '--no-hpf', naming='--no-hpf: preset')

    def test_a_filter_and_no_filter(self):
        self.refused('--preset', PROTECTED, '--hpf-hz', 19, '--no-hpf', naming='--no-hpf')
        with self.assertRaises(ValueError):
            verifier.build_plan(PROTECTED, hpf_hz=19.0, no_hpf=True)


class FailClosed(unittest.TestCase):
    def main(self, *arguments):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = verifier.main(list(arguments))
        return code, out.getvalue()

    def test_status_words(self):
        self.assertEqual([verifier.to_status(word) for word in ('pass', 'warn', 'fail')], ['PASS', 'WARN', 'FAIL'])
        for word in ('PASS', 'skipped', '', None, True, ['pass']):
            with self.subTest(word=word):
                self.assertEqual(verifier.to_status(word), 'FAIL')

    def test_the_worst_decides(self):
        self.assertEqual(verifier.worst(['WARN', 'PASS']), 'WARN')
        self.assertEqual(verifier.worst(['PASS', 'FAIL', 'WARN']), 'FAIL')
        self.assertEqual((verifier.worst([]), verifier.worst(['PASS', 'fine'])), ('FAIL', 'FAIL'))
        self.assertEqual([verifier.exit_code(status) for status in ('PASS', 'WARN', 'FAIL', None)], [0, 0, 1, 1])

    def test_either_module_alone_can_fail_the_plan(self):
        for module, name in ((ea, 'audit_enclosure_plan'), (dl, 'lint_dsp_config')):
            real = getattr(module, name)

            def failing(*arguments, _real=real, **options):
                return {**_real(*arguments, **options), 'verdict': 'fail'}
            with self.subTest(name=name), mock.patch.object(module, name, failing):
                code, text = self.main('--preset', PROTECTED)
                self.assertEqual((code, text.splitlines()[-1]), (1, 'Result: FAIL'))

    def test_an_audit_that_reads_nothing_fails(self):
        unreadable = ea.audit_enclosure_plan({})
        self.assertIsNone(unreadable['recalculated'])
        with mock.patch.object(ea, 'audit_enclosure_plan', return_value=unreadable):
            for output in ('table', 'json'):
                self.assertEqual(self.main('--preset', PROTECTED, '--format', output)[0], 1)

    def test_an_unexpected_error_is_no_traceback(self):
        with mock.patch.object(ea, 'audit_enclosure_plan', side_effect=RuntimeError('boom')), \
                contextlib.redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as caught:
            verifier.main([])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('RuntimeError', errors.getvalue())
        self.assertNotIn('Traceback', errors.getvalue())

    def test_the_presets_stay_as_they_are(self):
        before = copy.deepcopy((verifier.PRESETS, ea.DRIVER_PRESETS))
        verifier.evaluate(PROTECTED, hpf_hz=12.0, port_tuning_hz=30.0, box_liters=200.0, power_watts=50.0)
        self.assertEqual((verifier.PRESETS, ea.DRIVER_PRESETS), before)


class ReadOnly(unittest.TestCase):
    def test_no_file_is_written(self):
        def files():
            return {path: path.stat().st_mtime_ns for folder in (HERE, ROOT / 'garage_audio')
                    for path in folder.rglob('*')}
        with tempfile.TemporaryDirectory() as folder:
            before = files()
            for arguments in ((), ('--preset', UNPROTECTED, '--format', 'json'), ('--hpf-hz', 'nan')):
                self.assertNotIn('Traceback', run(*arguments, cwd=folder).stderr)
            self.assertEqual(files(), before)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_a_reader_that_stops_early(self):
        process = subprocess.Popen([sys.executable, str(SCRIPT), '--preset', UNPROTECTED, '--format', 'json'],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=ROOT)
        process.stdout.close()
        errors = process.stderr.read()
        process.stderr.close()
        self.assertEqual((process.wait(timeout=60), errors), (1, b''))


if __name__ == '__main__':
    unittest.main()
