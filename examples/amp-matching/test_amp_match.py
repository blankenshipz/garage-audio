"""Tests of verify_amp_match.py. No network, no audio, no file writes, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/amp-matching/test_amp_match.py -v
"""
import ast
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'verify_amp_match.py'

sys.dont_write_bytecode = True     # before the script is loaded
spec = importlib.util.spec_from_file_location('verify_amp_match', SCRIPT)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)    # also puts the root of the repository on sys.path

from garage_audio import amp_matching as advisor  # noqa: E402
from garage_audio import cabling_advisor as cabling  # noqa: E402
from garage_audio import loudness_planner as loudness  # noqa: E402

BOOKSHELF, PA, OVERLOAD, CLIP = ('class-d-bookshelf', 'pro-pa-garage-mains', 'parallel-2ohm-overload',
                                 'underpowered-clip-risk')
EXPECTED = {BOOKSHELF: ('PASS', 0), PA: ('PASS', 0), OVERLOAD: ('FAIL', 1), CLIP: ('WARN', 0)}


def plan(watts_8, watts_4, rms, ohm, sensitivity, count, target, distance, awg, length):
    return {'amplifier': {'rated_power_8ohm_w': watts_8, 'rated_power_4ohm_w': watts_4, 'min_rated_impedance_ohm': 4},
            'speakers': [{'rms_power_w': rms, 'nominal_impedance_ohm': ohm, 'sensitivity_db_1w1m': sensitivity,
                          'count': count}],
            'wiring': 'parallel', 'target_spl_db': target, 'distance_m': distance, 'crest_factor_db': 12,
            'cable': {'awg': awg, 'length': length}}


# The plans are written out here, so that a change of a preset is noticed.
PLANS = {BOOKSHELF: plan(50, 80, 60, 8, 87, 1, 80, 2.5, 16, 3), PA: plan(500, 800, 350, 8, 97, 1, 95, 5, 12, 10),
         OVERLOAD: plan(100, 160, 100, 4, 89, 2, 85, 3, 14, 5), CLIP: plan(18, 25, 60, 8, 84, 1, 82, 4, 16, 5)}

COUNTS = ('--speaker-count', '--speakers-per-string', '--awg')
NUMBERS = ('--amp-watts-8ohm', '--amp-watts-4ohm', '--amp-min-impedance', '--speaker-rms-watts', '--speaker-impedance',
           '--speaker-min-impedance', '--sensitivity', '--target-spl', '--distance', '--crest-factor',
           '--cable-length')

# Option: (lowest and highest value that is accepted, just below and just above, other options that are needed).
LIMITS = {
    '--amp-watts-8ohm': ((0.01, 20000), (0.0099, 20000.1), ('--amp-min-impedance', 8)),
    '--amp-watts-4ohm': ((0.01, 20000), (0.0099, 20000.1), ('--amp-watts-8ohm', 20000)),
    '--amp-min-impedance': ((0.5, 8), (0.499, 8.001), ()),
    '--speaker-rms-watts': ((0.01, 20000), (0.0099, 20000.1), ()),
    '--speaker-impedance': ((0.1, 1000), (0.099, 1000.1), ('--speaker-min-impedance', 0.1)),
    '--speaker-min-impedance': ((0.1, 8), (0.099, 8.001), ()),      # at most the nominal impedance
    '--sensitivity': ((50, 130), (49.9, 130.1), ()),
    '--speaker-count': ((1, 64), (0, 65), ()),
    '--speakers-per-string': ((2, 32), (1, 33), ('--wiring', 'series_parallel', '--speaker-count', 64)),
    '--target-spl': ((30, 140), (29.9, 140.1), ()),
    '--distance': ((0.1, 1000), (0.099, 1000.1), ()),
    '--crest-factor': ((0, 30), (-0.1, 30.1), ()),
    '--awg': ((10, 22), (9, 23), ()),
    '--cable-length': ((0.001, 1000), (0, 1000.1), ())}


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = verifier.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*arguments, cwd=ROOT):
    """The script in a process of its own, without -B, so that it has to keep bytecode away itself."""
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def no_constants(name):
    raise AssertionError(f'{name} is not valid JSON')


class Case(unittest.TestCase):
    def report(self, preset, *arguments, status=None):
        """The JSON result, after the checks that hold for every result."""
        code, out, err = call('--preset', preset, '--json', *arguments)
        self.assertEqual(err, '')
        result = json.loads(out, parse_constant=no_constants)
        self.assertEqual(code, 1 if result['status'] == 'FAIL' else 0)
        self.assertEqual(result['exit_code'], code)
        self.assertEqual(result['status'], result['advisor']['verdict'].upper())
        self.assertIs(result['audit']['agrees'], True)
        if status:
            self.assertEqual(result['status'], status)
        return result

    def text(self, preset, *arguments, code=0):
        actual, out, err = call('--preset', preset, *arguments)
        self.assertEqual((actual, err), (code, ''))
        return out

    def refused(self, *arguments, naming=''):
        code, out, err = call(*arguments)
        self.assertEqual((code, out), (2, ''), arguments)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(naming, err)
        self.assertNotIn('Traceback', err)


class Presets(Case):
    def test_bookshelf_passes(self):
        result = self.report(BOOKSHELF, status='PASS')
        self.assertEqual((result['advisor']['violations'], result['advisor']['warnings']), ([], []))
        self.assertEqual(result['advisor']['load']['min_impedance_ohm'], 6.4)

    def test_pa_passes(self):
        result = self.report(PA, status='PASS')
        self.assertGreater(result['advisor']['spl']['headroom_db'], 0)

    def test_overload_fails_for_the_load_only(self):
        report = self.report(OVERLOAD, status='FAIL')['advisor']
        self.assertEqual((report['load']['nominal_impedance_ohm'], report['load']['min_impedance_ohm'],
                          report['load']['overload_severity']), (2, 1.6, 'short_circuit'))
        self.assertEqual([check['name'] for check in report['checks'] if check['status'] != 'pass'],
                         ['load_impedance'])

    def test_clip_risk_warns_for_the_headroom_only(self):
        report = self.report(CLIP, status='WARN')['advisor']
        self.assertLess(report['spl']['headroom_db'], 0)
        self.assertEqual([check['name'] for check in report['checks'] if check['status'] != 'pass'], ['headroom'])
        self.assertIn('above the peak rating of the speakers', report['warnings'][0])
        self.assertIn('clips on peaks', report['warnings'][1])

    def test_default_preset(self):
        self.assertEqual(verifier.DEFAULT_PRESET, BOOKSHELF)
        self.assertEqual(call(), call('--preset', BOOKSHELF))
        self.assertEqual(call('--json'), call('--preset', BOOKSHELF, '--json'))

    def test_presets_are_covered_and_documented(self):
        self.assertEqual(set(verifier.PRESETS), set(EXPECTED))
        self.assertIn(f'* {BOOKSHELF} (default): PASS.', verifier.__doc__)
        for preset in (PA, OVERLOAD, CLIP):
            self.assertIn(f'* {preset}: {EXPECTED[preset][0]}.', verifier.__doc__)

    def test_list_presets(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for line, (preset, (status, _)) in zip(out.splitlines(), EXPECTED.items(), strict=True):
            self.assertEqual(line.split()[:2], [preset, status])
            self.assertEqual(line.endswith('(default)'), preset == BOOKSHELF)

    def test_list_presets_json(self):
        code, out, _ = call('--list-presets', '--json')
        listed = {item['preset']: item['status'] for item in json.loads(out)['presets']}
        self.assertEqual((code, listed), (0, {preset: status for preset, (status, _) in EXPECTED.items()}))


class AgainstModules(Case):
    def test_modules_are_the_real_ones(self):
        for module, name in ((verifier.advisor, 'amp_matching'), (verifier.cabling, 'cabling_advisor'),
                             (verifier.loudness, 'loudness_planner')):
            with self.subTest(name):
                self.assertEqual(Path(module.__file__).resolve(), ROOT / 'garage_audio' / f'{name}.py')
        self.assertIs(verifier.advisor, advisor)

    def test_report_is_that_of_the_advisor(self):
        for preset, given in PLANS.items():
            with self.subTest(preset):
                self.assertEqual(self.report(preset)['advisor'], advisor.evaluate_amp_matching(**given))

    def test_audit_is_that_of_the_advisor(self):
        for preset, given in PLANS.items():
            with self.subTest(preset):
                audit = advisor.audit_amp_matching_plan(advisor.evaluate_amp_matching(**given))
                shown = self.report(preset)['audit']
                self.assertEqual({name: audit[name] for name in ('verdict', 'violations', 'warnings')},
                                 {name: shown[name] for name in ('verdict', 'violations', 'warnings')})

    def test_result_passes_an_independent_audit(self):
        for preset, (status, _) in EXPECTED.items():
            with self.subTest(preset):
                audit = advisor.audit_amp_matching_plan(self.report(preset)['advisor'])
                self.assertEqual(audit['verdict'].upper(), status)

    def test_advisor_functions_are_called(self):
        with (mock.patch.object(advisor, 'evaluate_amp_matching', wraps=advisor.evaluate_amp_matching) as evaluate,
              mock.patch.object(advisor, 'audit_amp_matching_plan', wraps=advisor.audit_amp_matching_plan) as audit,
              mock.patch.object(advisor, 'calculate_speaker_load', wraps=advisor.calculate_speaker_load) as load):
            self.report(OVERLOAD)
        self.assertEqual(evaluate.call_args_list[0].kwargs, PLANS[OVERLOAD])
        audit.assert_called_once()
        self.assertEqual([found.args[1] for found in load.call_args_list], ['parallel', 'series', 'series_parallel'])

    def test_wiring_comparison_is_that_of_the_advisor(self):
        rows = self.report(OVERLOAD, '--speaker-count', 4)['wiring_comparison']
        self.assertEqual([row['wiring'] for row in rows], ['parallel', 'series', 'series_parallel'])
        for row in rows:
            with self.subTest(row['wiring']):
                direct = advisor.calculate_speaker_load([{'nominal_impedance_ohm': 4, 'count': 4}], row['wiring'],
                                                        amp_min_impedance_ohm=4)
                self.assertEqual(row['verdict'], direct['verdict'])
                for name in ('nominal_impedance_ohm', 'min_impedance_ohm', 'overload_severity'):
                    self.assertEqual(row[name], direct['load'][name])

    def test_cable_cross_check(self):
        for preset, given in PLANS.items():
            with self.subTest(preset):
                result = self.report(preset)
                load, check = result['advisor']['load'], result['cross_checks']['cable']
                run_report = cabling.evaluate_speaker_run({
                    'awg': given['cable']['awg'], 'length_m': given['cable']['length'],
                    'nominal_impedance_ohm': load['nominal_impedance_ohm'],
                    'min_impedance_ohm': load['min_impedance_ohm'],
                    'amp_damping_factor': load['nominal_impedance_ohm'] / 0.08})
                self.assertIs(check['agrees'], True)
                self.assertEqual(check['verdict'], run_report['verdict'])
                self.assertAlmostEqual(check['round_trip_resistance_ohm'],
                                       result['advisor']['cable']['resistance_ohm'], places=5)

    def test_headroom_cross_check(self):
        for preset, given in PLANS.items():
            with self.subTest(preset):
                result, count = self.report(preset), given['speakers'][0]['count']
                budget = loudness.compute_spl_budget(
                    given['speakers'][0]['sensitivity_db_1w1m'],
                    result['advisor']['power']['safe_peak_power_w'] / count, given['distance_m'], count, 0, 12,
                    given['target_spl_db'])
                check = result['cross_checks']['headroom']
                self.assertIs(check['agrees'], True)
                self.assertEqual(check['headroom_margin_db'], budget['headroom_margin_db'])
                self.assertAlmostEqual(check['headroom_margin_db'], result['advisor']['spl']['headroom_db'], places=2)

    def test_cross_checks_out_of_their_range_do_not_count(self):
        result = self.report(BOOKSHELF, '--speaker-count', 4, '--wiring', 'series')
        for check in result['cross_checks'].values():
            self.assertEqual((check['available'], 'agrees' in check), (False, False))
            self.assertTrue(check['reason'])
        out = self.text(BOOKSHELF, '--speaker-count', 4, '--wiring', 'series')
        self.assertEqual(out.count('[SKIPPED]'), 2)


class FailClosed(Case):
    def fails(self, module, name, change):
        genuine = getattr(module, name)
        with mock.patch.object(module, name, lambda *args, **kwargs: {**genuine(*args, **kwargs), **change}):
            code, out, err = call()
        self.assertEqual((code, err), (1, ''))
        self.assertIn('[DIFFERS]', out)
        self.assertTrue(out.endswith('\nResult: FAIL\n'))

    def test_disagreeing_audit_verdict(self):
        self.fails(advisor, 'audit_amp_matching_plan', {'verdict': 'warn'})

    def test_disagreeing_audit_checks(self):
        self.fails(advisor, 'audit_amp_matching_plan', {'checks': []})

    def test_disagreeing_cable_resistance(self):
        self.fails(cabling, 'evaluate_speaker_run', {'round_trip_resistance_ohm': 1.0})

    def test_disagreeing_damping_factor(self):
        self.fails(cabling, 'evaluate_speaker_run', {'damping_factor_speaker': 1.0})

    def test_disagreeing_headroom(self):
        self.fails(loudness, 'compute_spl_budget', {'headroom_margin_db': 99.0})

    def test_unknown_verdict_is_a_failure(self):
        genuine = advisor.evaluate_amp_matching
        with (mock.patch.object(advisor, 'evaluate_amp_matching',
                                lambda *args, **kwargs: {**genuine(*args, **kwargs), 'verdict': 'odd'}),
              mock.patch.object(verifier, 'audit_agrees', lambda report, audit: True)):
            self.assertEqual(call()[0], 1)

    def test_status_follows_the_advisor_over_a_grid(self):
        seen = set()
        for preset in EXPECTED:
            for wiring in ('parallel', 'series'):
                for count in (1, 2, 4):
                    for target in (60, 85, 110):
                        with self.subTest(preset, wiring=wiring, count=count, target=target):
                            seen.add(self.report(preset, '--wiring', wiring, '--speaker-count', count,
                                                 '--target-spl', target)['status'])
        self.assertEqual(seen, {'PASS', 'WARN', 'FAIL'})


class Overrides(Case):
    def same(self, option, value, part, field, preset=BOOKSHELF):
        """The option changes exactly this field of the plan."""
        changed = json.loads(json.dumps(PLANS[preset]))
        target = {'speaker': changed['speakers'][0], None: changed}.get(part) or changed[part]
        self.assertNotEqual(target.get(field), value)
        target[field] = value
        self.assertEqual(self.report(preset, option, value)['advisor'], advisor.evaluate_amp_matching(**changed))

    def test_amplifier_options(self):
        self.same('--amp-watts-8ohm', 60, 'amplifier', 'rated_power_8ohm_w')
        self.same('--amp-watts-4ohm', 90, 'amplifier', 'rated_power_4ohm_w')
        self.same('--amp-min-impedance', 2, 'amplifier', 'min_rated_impedance_ohm')

    def test_speaker_options(self):
        self.same('--speaker-rms-watts', 45, 'speaker', 'rms_power_w')
        self.same('--speaker-impedance', 6, 'speaker', 'nominal_impedance_ohm')
        self.same('--speaker-min-impedance', 5.5, 'speaker', 'min_impedance_ohm')
        self.same('--sensitivity', 90, 'speaker', 'sensitivity_db_1w1m')
        self.same('--speaker-count', 2, 'speaker', 'count')

    def test_room_and_wiring_options(self):
        self.same('--target-spl', 75, None, 'target_spl_db')
        self.same('--distance', 4, None, 'distance_m')
        self.same('--crest-factor', 15, None, 'crest_factor_db')
        self.same('--wiring', 'series', None, 'wiring', preset=OVERLOAD)

    def test_cable_options(self):
        self.same('--awg', 20, 'cable', 'awg')
        self.same('--cable-length', 25, 'cable', 'length')

    def test_every_option_is_tested_here(self):
        self.assertEqual({verifier.flag(name) for name in verifier.OPTIONS}, {*NUMBERS, *COUNTS, '--wiring'})
        self.assertEqual(set(LIMITS), {*NUMBERS, *COUNTS})

    def test_series_wiring_makes_the_overload_safe(self):
        load = self.report(OVERLOAD, '--wiring', 'series', status='PASS')['advisor']['load']
        self.assertEqual((load['nominal_impedance_ohm'], load['min_impedance_ohm'], load['overload_severity']),
                         (8, 6.4, 'none'))

    def test_series_parallel_and_strings(self):
        arguments = ('--speaker-impedance', 8, '--speaker-count', 6, '--wiring', 'series_parallel')
        self.assertEqual(self.report(PA, *arguments)['advisor']['load']['parallel_strings'], 3)
        load = self.report(PA, *arguments, '--speakers-per-string', 3)['advisor']['load']
        self.assertEqual((load['parallel_strings'], load['nominal_impedance_ohm']), (2, 12))

    def test_stated_minimum_makes_a_4_ohm_speaker_fit(self):
        self.report(BOOKSHELF, '--speaker-impedance', 4, status='FAIL')
        self.report(BOOKSHELF, '--speaker-impedance', 4, '--speaker-min-impedance', 4, status='PASS')

    def test_higher_target_turns_the_clip_risk_into_a_failure(self):
        report = self.report(CLIP, '--target-spl', 88, status='FAIL')['advisor']
        self.assertIn('clips all the time', report['violations'][0])

    def test_stronger_amplifier_and_lower_target_cure_the_clip_risk(self):
        self.report(CLIP, '--target-spl', 70, status='PASS')
        self.report(CLIP, '--amp-watts-8ohm', 200, '--amp-watts-4ohm', 300, '--speaker-rms-watts', 150, status='PASS')

    def test_amplifier_far_too_strong_fails(self):
        self.report(PA, '--speaker-rms-watts', 100, '--target-spl', 80, status='FAIL')

    def test_thin_long_cable(self):
        report = self.report(BOOKSHELF, '--awg', 22, '--cable-length', 15, status='WARN')['advisor']
        self.assertIs(report['cable']['meets_target'], False)
        self.report(BOOKSHELF, '--awg', 22, '--cable-length', 100, status='FAIL')

    def test_amplifier_for_8_ohm_only_loses_the_4_ohm_rating(self):
        result = self.report(BOOKSHELF, '--amp-min-impedance', 8, '--speaker-min-impedance', 8, status='PASS')
        self.assertNotIn('amp_watts_4ohm', result['inputs'])
        self.assertEqual(len(result['notes']), 1)
        self.assertIn('\nNotes:\n', self.text(BOOKSHELF, '--amp-min-impedance', 8, '--speaker-min-impedance', 8))
        self.assertEqual(self.report(BOOKSHELF)['notes'], [])

    def test_overrides_are_reported_and_marked(self):
        result = self.report(BOOKSHELF, '--awg', 14, '--distance', 3)
        self.assertEqual(result['overrides'], {'awg': 14, 'distance': 3})
        self.assertEqual((result['inputs']['awg'], result['inputs']['distance']), (14, 3))
        self.assertEqual(self.text(BOOKSHELF, '--awg', 14, '--distance', 3).count('(given)'), 2)


class Boundaries(Case):
    def test_limits_are_accepted(self):
        for option, (accepted, _, extra) in LIMITS.items():
            for value in accepted:
                with self.subTest(option, value=value):
                    result = self.report(BOOKSHELF, *extra, option, value)
                    self.assertEqual(result['inputs'][option[2:].replace('-', '_')], value)

    def test_just_outside_is_refused(self):
        for option, (_, refused, extra) in LIMITS.items():
            for value in refused:
                with self.subTest(option, value=value):
                    self.refused(*extra, option, value, naming=option)

    def test_load_exactly_at_the_amplifier_minimum(self):
        self.report(BOOKSHELF, '--speaker-min-impedance', 4, status='PASS')
        self.report(BOOKSHELF, '--speaker-min-impedance', 3.999, status='FAIL')

    def test_short_circuit_is_below_half_of_the_minimum(self):
        for ohm, severity in ((2, 'overload'), (1.999, 'short_circuit')):
            report = self.report(BOOKSHELF, '--speaker-min-impedance', ohm, status='FAIL')['advisor']
            self.assertEqual(report['load']['overload_severity'], severity)

    def test_4_ohm_power_step(self):
        self.report(BOOKSHELF, '--amp-watts-4ohm', 105)
        self.refused('--amp-watts-4ohm', 105.1, naming='--amp-watts-4ohm')


class Output(Case):
    def test_json_schema_is_stable(self):
        for preset in EXPECTED:
            with self.subTest(preset):
                result = self.report(preset)
                self.assertEqual(list(result), [
                    'schema_version', 'preset', 'description', 'applied', 'status', 'exit_code', 'overrides', 'inputs',
                    'advisor', 'wiring_comparison', 'audit', 'cross_checks', 'notes', 'safety_note'])
                self.assertEqual((result['schema_version'], result['preset'], result['applied']), (1, preset, False))
                self.assertLessEqual({'verdict', 'load', 'power', 'spl', 'cable', 'checks', 'violations', 'warnings',
                                      'recommendations'}, set(result['advisor']))

    def test_json_is_strict(self):
        genuine = advisor.audit_amp_matching_plan
        with mock.patch.object(advisor, 'audit_amp_matching_plan',
                               lambda plan: {**genuine(plan), 'warnings': [float('nan')]}):
            with self.assertRaises(ValueError):
                call('--json')

    def test_text_has_the_findings_of_the_json(self):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                out, report = self.text(preset, code=code), self.report(preset)['advisor']
                self.assertTrue(out.endswith(f'\nResult: {status}\n'))
                for check in report['checks']:
                    self.assertIn(f"[{check['status'].upper()}] {check['name']}: {check['message']}", out)
                for item in (*report['violations'], *report['warnings'], *report['recommendations']):
                    self.assertIn(f'  - {item}\n', out)

    def test_text_shows_the_figures(self):
        out = self.text(OVERLOAD, code=1)
        for text in (OVERLOAD, verifier.PRESETS[OVERLOAD][0], '2.00 ohm', '1.60 ohm (assumed)', '4.00 ohm',
                     'short_circuit', '80.0 W together, 40.0 W each', '0.40 times the rating', '+1.5 dB', '0.35 dB',
                     '14 AWG copper'):
            with self.subTest(text):
                self.assertIn(text, out)

    def test_wiring_table_only_for_several_speakers(self):
        self.assertNotIn('wired differently', self.text(BOOKSHELF))
        self.assertEqual(self.report(BOOKSHELF)['wiring_comparison'], [])
        out = self.text(OVERLOAD, code=1)
        self.assertRegex(out, r'\n  > parallel +2\.00 ohm +1\.60 ohm  short_circuit +FAIL\n'
                              r'    series +8\.00 ohm +6\.40 ohm  none +PASS\n')

    def test_impossible_wiring_is_left_out(self):
        rows = self.report(OVERLOAD, '--speaker-count', 3)['wiring_comparison']
        self.assertEqual([(row['wiring'], row['selected']) for row in rows], [('parallel', True), ('series', False)])

    def test_repeatable_and_presets_unchanged(self):
        before = call('--preset', OVERLOAD, '--json'), call('--preset', OVERLOAD)
        call('--preset', OVERLOAD, '--wiring', 'series', '--awg', 10, '--amp-min-impedance', 8)
        self.assertEqual((call('--preset', OVERLOAD, '--json'), call('--preset', OVERLOAD)), before)

    def test_no_host_values(self):
        texts = [SCRIPT.read_text(encoding='utf-8')]
        for preset, (_, code) in EXPECTED.items():
            texts += [self.text(preset, code=code), json.dumps(self.report(preset))]
        for text in texts:
            self.assertNotRegex(text, r'\b\d{1,3}(?:\.\d{1,3}){3}\b')
            self.assertNotRegex(text, r'(?i)/home/|\.local\b|\bhw:|password|token|api.?key')
            self.assertNotIn(str(ROOT), text)

    def test_script_is_read_only(self):
        source = SCRIPT.read_text(encoding='utf-8')
        tree = ast.parse(source)
        modules = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(modules, {'argparse', 'json', 'math', 'pathlib', 're', 'sys', 'garage_audio'})
        self.assertIsNone(re.search(r'\bopen\(|\bwrite_|\.write\(|\benviron\b|\beval\(|\bexec\(', source))


class Refused(Case):
    def test_not_finite(self):
        for option in NUMBERS:
            for value in ('nan', 'NaN', 'inf', '-inf', 'Infinity', '-Infinity', '1e400'):
                with self.subTest(option, value=value):
                    self.refused(f'{option}={value}', naming=option)
                    self.refused(option, value, naming=option)

    def test_not_numeric(self):
        for option in NUMBERS:
            for value in ('loud', '', '10W', '1,5', 'None'):
                with self.subTest(option, value=value):
                    self.refused(f'{option}={value}', naming=option)

    def test_counts_must_be_whole(self):
        for option in COUNTS:
            for value in ('nan', 'inf', '1.5', '2.0', 'two', '', '9' * 5000):
                with self.subTest(option, value=value[:10]):
                    self.refused(f'{option}={value}', naming=option)

    def test_negative(self):
        for option in (*NUMBERS, *COUNTS):
            with self.subTest(option):
                self.refused('--wiring', 'series_parallel', '--speaker-count', 4, option, -5, naming=option)

    def test_zero(self):
        for option in (*NUMBERS, *COUNTS):
            if option != '--crest-factor':      # 0 dB is a sine-like signal and allowed
                with self.subTest(option):
                    self.refused('--wiring', 'series_parallel', '--speaker-count', 4, option, 0, naming=option)

    def test_unknown_choices(self):
        self.refused('--preset', 'garage-roof', naming='--preset')
        self.refused('--wiring', 'star', naming='--wiring')

    def test_unknown_abbreviated_and_extra_arguments(self):
        self.refused('--colour', 'red', naming='--colour')
        self.refused('--dist', 3, naming='--dist')
        self.refused('extra', naming='extra')

    def test_missing_values(self):
        for option in ('--preset', '--wiring', *NUMBERS, *COUNTS):
            with self.subTest(option):
                self.refused(option, naming=option)
                self.refused(option, '--json', naming=option)

    def test_contradicting_values(self):
        self.refused('--speaker-impedance', 4, '--speaker-min-impedance', 5, naming='--speaker-min-impedance')
        self.refused('--amp-watts-8ohm', 20, naming='--amp-watts-4ohm')
        self.refused('--amp-min-impedance', 8, '--amp-watts-4ohm', 80, naming='--amp-min-impedance')

    def test_impossible_strings(self):
        self.refused('--wiring', 'series_parallel', naming='--speakers-per-string')
        self.refused('--wiring', 'series_parallel', '--speaker-count', 5, naming='--speakers-per-string')
        self.refused('--wiring', 'series', '--speaker-count', 4, '--speakers-per-string', 2,
                     naming='--speakers-per-string')

    def test_list_presets_takes_no_values(self):
        self.refused('--list-presets', '--awg', 14, naming='--awg')
        self.refused('--list-presets', '--preset', PA, naming='--preset')

    def test_line_break_in_a_value_stays_one_line(self):
        self.refused('one\ntwo', naming='one two')

    def test_messages_name_options_and_not_fields(self):
        for option, (_, refused, extra) in LIMITS.items():
            _, _, err = call(*extra, option, refused[1])
            self.assertNotRegex(err, r'speakers\[|amplifier\.|cable\.|_ohm\b|_db\b|_w\b')


class Process(Case):
    def check_presets(self, folder):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                done = run('--preset', preset, cwd=folder)
                self.assertEqual((done.returncode, done.stderr), (code, ''))
                self.assertTrue(done.stdout.endswith(f'\nResult: {status}\n'))
                done = run('--preset', preset, '--json', cwd=folder)
                self.assertEqual((done.returncode, done.stderr), (code, ''))
                self.assertEqual(json.loads(done.stdout, parse_constant=no_constants)['status'], status)

    def test_from_the_root(self):
        self.check_presets(ROOT)

    def test_from_another_directory_without_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.check_presets(folder)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_output_is_the_same_in_every_process(self):
        self.assertEqual(run('--preset', OVERLOAD, '--json').stdout, call('--preset', OVERLOAD, '--json')[1])
        self.assertEqual(run('--preset', OVERLOAD).stdout, run('--preset', OVERLOAD).stdout)

    def test_invalid_input_has_no_traceback(self):
        for arguments in (('--preset', 'x'), ('--distance', 'nan'), ('--distance', '-inf'), ('--awg', '0'),
                          ('--awg',), ('--bogus',), ('--speaker-min-impedance', '9')):
            with self.subTest(arguments):
                done = run(*arguments)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    def test_help(self):
        done = run('--help')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(run('-h').stdout, done.stdout)
        for name in verifier.OPTIONS:
            self.assertIn(verifier.flag(name), done.stdout)
            self.assertIn(verifier.flag(name), verifier.__doc__)

    def test_no_files_are_written_to_the_repository(self):
        def files():
            return {path: path.stat().st_mtime_ns for folder in (HERE, ROOT / 'garage_audio')
                    for path in folder.rglob('*') if path.is_file()}
        before = files()
        self.assertEqual(run('--preset', PA).returncode, 0)
        self.assertEqual(files(), before)


if __name__ == '__main__':
    unittest.main()
