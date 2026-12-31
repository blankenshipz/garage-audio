"""Tests of verify_speaker_mounts.py. No network, no audio, no file writes, standard library only.

Run from the root of the repository:
    python3 -m unittest examples/mounting/test_speaker_mounts.py -v
"""
import contextlib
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
SCRIPT = HERE / 'verify_speaker_mounts.py'

spec = importlib.util.spec_from_file_location('verify_speaker_mounts', SCRIPT)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)    # also puts the root of the repository on sys.path

from garage_audio import mounting_advisor as mounting  # noqa: E402
from garage_audio import vibration_advisor as vibration  # noqa: E402

STUD, CEILING, DRYWALL, SUB = ('stud-wall-bookshelf', 'ceiling-overhead-pa', 'drywall-toggle-unsafe',
                               'concrete-slab-sub')
EXPECTED = {STUD: ('PASS', 0), CEILING: ('PASS', 0), DRYWALL: ('FAIL', 1), SUB: ('WARN', 0)}
WALL_FN, CEILING_FN = 'evaluate_wall_mount', 'evaluate_ceiling_mount'
PADS_FN, RATTLE_FN = 'design_isolation_mount', 'evaluate_structure_rattle'
FUNCTIONS = {STUD: [WALL_FN], CEILING: [CEILING_FN], DRYWALL: [WALL_FN], SUB: [PADS_FN, RATTLE_FN]}

# The payloads are written out here, so that a change of a preset is noticed.
STUD_PAYLOAD = {'speaker_mass_kg': 7, 'bracket_mass_kg': 1.5, 'cantilever_arm_m': 0.2, 'bolt_vertical_spacing_m': 0.15,
                'top_fastener_count': 2, 'total_fastener_count': 4, 'substrate': 'wood_stud',
                'fastener_size': 'lag_5/16', 'has_safety_tether': True}
CEILING_PAYLOAD = {'speaker_mass_kg': 16, 'hardware_mass_kg': 3, 'hang_point_count': 2, 'bridle_angle_deg': 30,
                   'point_ultimate_load_n': 2000, 'has_secondary_safety_cable': True, 'ceiling_height_m': 3,
                   'speaker_bottom_height_m': 2.3, 'garage_door_open_clearance_m': 0.3}
DRYWALL_PAYLOAD = {**STUD_PAYLOAD, 'speaker_mass_kg': 12, 'cantilever_arm_m': 0.25, 'bolt_vertical_spacing_m': 0.2,
                   'substrate': 'hollow_drywall', 'fastener_size': 'toggle_1/4', 'has_safety_tether': False}
PADS_PAYLOAD = {'enclosure_mass_kg': 35, 'num_mounts': 4, 'mount_type': 'sorbothane', 'stiffness_n_per_m': 17000,
                'unloaded_height_mm': 40, 'enclosure_height_mm': 500, 'base_width_mm': 450, 'min_operating_hz': 25}


def call(*arguments):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = checker.main([str(argument) for argument in arguments])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*arguments, cwd=None):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def no_constants(name):
    raise AssertionError(f'{name} is not valid JSON')


class Case(unittest.TestCase):
    def report(self, preset, *arguments, status):
        """The JSON report, after the checks that hold for every report."""
        code, out, err = call('--preset', preset, '--format', 'json', *arguments)
        self.assertEqual(err, '')
        report = json.loads(out, parse_constant=no_constants)
        self.assertEqual((report['overall_status'], code), (status, 1 if status == 'FAIL' else 0))
        self.assertEqual(report['exit_code'], code)
        self.assertEqual(list(report['results']), FUNCTIONS[preset])
        self.assertTrue(all(item['audit_ok'] is True for item in report['results'].values()))
        return report

    def result(self, preset, *arguments, status, function=None):
        return self.report(preset, *arguments, status=status)['results'][function or FUNCTIONS[preset][0]]['result']

    def table(self, preset, *arguments, code=0):
        actual, out, err = call('--preset', preset, *arguments)
        self.assertEqual((actual, err), (code, ''))
        return out

    def refused(self, *arguments, naming=''):
        code, out, err = call(*arguments)
        self.assertEqual((code, out), (2, ''), arguments)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(naming, err)
        self.assertNotIn('payload', err)


class Presets(Case):
    def test_status_and_exit_code(self):
        for preset, (status, _) in EXPECTED.items():
            with self.subTest(preset):
                self.report(preset, status=status)

    def test_all_presets_are_covered(self):
        self.assertEqual(set(checker.PRESETS), set(EXPECTED))

    def test_subprocess_table(self):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                done = run('--preset', preset)
                self.assertEqual((done.returncode, done.stderr), (code, ''))
                self.assertIn(f'\nOverall: {status}\n', done.stdout)

    def test_subprocess_json_from_another_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            for preset, (status, code) in EXPECTED.items():
                with self.subTest(preset):
                    done = run('--preset', preset, '--format', 'json', cwd=folder)
                    self.assertEqual((done.returncode, done.stderr), (code, ''))
                    self.assertEqual(json.loads(done.stdout)['overall_status'], status)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_repeatable_and_presets_unchanged(self):
        before = call('--preset', SUB, '--format', 'json')
        call('--preset', SUB, '--rattle-sources', '--speaker-mass-kg', 20, '--pad-deflection-mm', 5)
        self.assertEqual(call('--preset', SUB, '--format', 'json'), before)


class AgainstAdvisors(Case):
    def test_stud_wall(self):
        self.assertEqual(self.result(STUD, status='PASS'), mounting.evaluate_wall_mount(STUD_PAYLOAD))

    def test_ceiling(self):
        self.assertEqual(self.result(CEILING, status='PASS'), mounting.evaluate_ceiling_mount(CEILING_PAYLOAD))

    def test_drywall(self):
        self.assertEqual(self.result(DRYWALL, status='FAIL'), mounting.evaluate_wall_mount(DRYWALL_PAYLOAD))

    def test_pads(self):
        actual, expected = self.result(SUB, status='WARN'), vibration.design_isolation_mount(PADS_PAYLOAD)
        for name in ('natural_frequency_hz', 'isolation_start_hz', 'static_deflection_mm', 'at_min_operating', 'bands'):
            self.assertEqual(actual[name], expected[name])
        self.assertEqual(actual, expected)

    def test_rattle_uses_the_natural_frequency_of_the_pads(self):
        natural = vibration.design_isolation_mount(PADS_PAYLOAD)['natural_frequency_hz']
        expected = vibration.evaluate_structure_rattle({
            'floor_structure': 'concrete_slab_on_grade', 'sub_peak_spl_db': 104, 'isolation_used': True,
            'rattle_sources': ['garage_door_track', 'tool_chest'], 'natural_frequency_hz': natural, 'high_pass_hz': 25})
        self.assertEqual(self.result(SUB, status='WARN', function=RATTLE_FN), expected)

    def test_wall_safety_factor_by_hand(self):
        weight = 8.5 * mounting.GRAVITY_M_S2
        pullout, shear = mounting.FASTENER_CAPACITY_N['wood_stud']['lag_5/16']
        expected = 1 / (weight * 0.2 / (0.15 * 2) / pullout + weight / 4 / shear)
        self.assertAlmostEqual(self.result(STUD, status='PASS')['governing_safety_factor'], expected, places=5)

    def test_ceiling_safety_factor_by_hand(self):
        tension = 19 * mounting.GRAVITY_M_S2 / (2 * math.cos(math.radians(30)))
        self.assertAlmostEqual(self.result(CEILING, status='PASS')['governing_safety_factor'], 2000 / tension, places=5)

    def test_natural_frequency_and_transmissibility_by_hand(self):
        result = self.result(SUB, status='WARN')
        natural = math.sqrt(17000 / (35 / 4)) / (2 * math.pi)
        self.assertAlmostEqual(result['natural_frequency_hz'], natural, places=5)
        self.assertAlmostEqual(result['isolation_start_hz'], math.sqrt(2) * natural, places=5)
        ratio, damping = 25 / natural, vibration.MOUNT_TYPES['sorbothane'][0]
        term = (2 * damping * ratio) ** 2
        self.assertAlmostEqual(result['at_min_operating']['transmissibility'],
                               math.sqrt((1 + term) / ((1 - ratio ** 2) ** 2 + term)), places=5)

    def test_audits_confirm_the_json(self):
        for preset, (status, _) in EXPECTED.items():
            report = self.report(preset, status=status)
            for function, item in report['results'].items():
                inputs = report['inputs'][function]
                audit = (mounting.audit_mounting_plan({'function': function, 'payload': inputs}, item['result'])
                         if function in (WALL_FN, CEILING_FN) else
                         vibration.audit_vibration_plan(inputs, item['result']))
                self.assertTrue(audit['ok'], audit['errors'])


class Table(Case):
    def test_header_and_end(self):
        for preset, (status, code) in EXPECTED.items():
            with self.subTest(preset):
                lines = self.table(preset, code=code).splitlines()
                self.assertTrue(lines[0].endswith(preset))
                overall = lines.index(f'Overall: {status}')
                self.assertTrue(lines[overall + 1:])
                self.assertTrue(all(line.startswith('Safety note: ') for line in lines[overall + 1:]))

    def test_one_line_for_each_check(self):
        for preset, (status, code) in EXPECTED.items():
            out = self.table(preset, code=code)
            for item in self.report(preset, status=status)['results'].values():
                for check in item['result']['checks']:
                    self.assertIn(f"  [{check['status'].upper()}] {check['name']}: {check['message']}\n", out)

    def test_mount_figures(self):
        out = self.table(STUD)
        factor = mounting.evaluate_wall_mount(STUD_PAYLOAD)['governing_safety_factor']
        self.assertIn(f'{math.floor(factor * 100) / 100:.2f} (minimum {mounting.MIN_SAFETY_FACTOR:g}, target '
                      f'{mounting.TARGET_SAFETY_FACTOR:g})', out)
        self.assertRegex(out, r'Safety tether: +fitted\n')
        self.assertRegex(self.table(CEILING), r'Safety cable: +fitted\n')

    def test_pad_figures(self):
        out, result = self.table(SUB), vibration.design_isolation_mount(PADS_PAYLOAD)
        self.assertRegex(out, rf"Natural frequency: +{result['natural_frequency_hz']:.2f} Hz")
        self.assertRegex(out, rf"Isolation start: +{result['isolation_start_hz']:.2f} Hz")
        self.assertRegex(out, rf"Static deflection: +{result['static_deflection_mm']:.2f} mm")
        for band in result['bands']:
            self.assertIn(f"{band['frequency_hz']:g} Hz {band['transmissibility']:.3f} "
                          f"({band['transmissibility_db']:+.1f} dB)", out)

    def test_drywall_is_flagged(self):
        out = self.table(DRYWALL, code=1)
        self.assertIn('[FAIL] substrate: Hollow drywall must not carry', out)
        self.assertIn('\nViolations:\n  - Hollow drywall', out)
        self.assertIn('\nWarnings:\n', out)
        self.assertIn('\nRecommendations:\n', out)
        self.assertRegex(out, r'Safety tether: +NOT FITTED\n')

    def test_missing_cable_is_flagged(self):
        out = self.table(CEILING, '--no-safety-cable', code=1)
        self.assertIn('[FAIL] secondary_safety_cable: There is no secondary safety cable', out)
        self.assertIn('\nOverall: FAIL\n', out)

    def test_safety_factor_is_never_rounded_up(self):
        self.assertEqual((checker.cut(4.999), checker.cut(5.0)), ('4.99', '5.00'))


class Json(Case):
    def test_fields(self):
        for preset, (status, _) in EXPECTED.items():
            report = self.report(preset, status=status)
            self.assertEqual((report['schema_version'], report['preset']), (checker.SCHEMA_VERSION, preset))
            self.assertEqual((report['applied'], report['live_sound_changed'], report['overrides']), (False, False, {}))
            self.assertEqual(set(report['inputs']), set(FUNCTIONS[preset]))
            self.assertTrue(report['safety_notes'])

    def test_overrides_are_reported(self):
        report = self.report(STUD, '--speaker-mass-kg', 9, '--no-safety-cable', status='WARN')
        self.assertEqual(report['overrides'], {'speaker_mass_kg': 9, 'safety_cable': False})
        self.assertEqual(report['inputs'][WALL_FN]['speaker_mass_kg'], 9)
        self.assertIs(report['inputs'][WALL_FN]['has_safety_tether'], False)


class MountOverrides(Case):
    def test_ceiling_without_cable_fails(self):
        done = run('--preset', CEILING, '--no-safety-cable')
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertIn('Overall: FAIL', done.stdout)

    def test_drywall_fails_with_a_tether_and_strong_toggles_too(self):
        result = self.result(DRYWALL, '--safety-cable', '--fastener-pullout-n', 90000, '--fastener-shear-n', 90000,
                             status='FAIL')
        self.assertGreater(result['governing_safety_factor'], mounting.TARGET_SAFETY_FACTOR)
        self.assertEqual(len(result['violations']), 1)

    def test_drywall_mass_limit(self):
        limit = mounting.MAX_DRYWALL_SPEAKER_KG
        for mass, expected in ((limit, 'pass'), (limit + 0.01, 'fail')):
            code, out, _ = call('--preset', DRYWALL, '--format', 'json', '--speaker-mass-kg', mass)
            report = json.loads(out)
            checks = {check['name']: check['status'] for check in report['results'][WALL_FN]['result']['checks']}
            self.assertEqual(checks['substrate'], expected)
            self.assertEqual(code, 1 if expected == 'fail' else 0)

    def test_drywall_moved_to_a_stud(self):
        self.report(DRYWALL, '--substrate', 'wood_stud', '--fastener-size', 'lag_5/16', '--safety-cable', status='PASS')

    def test_tether_limits(self):
        for mass, status in ((mounting.TETHER_WARN_KG, 'PASS'), (mounting.TETHER_WARN_KG + 0.01, 'WARN'),
                             (mounting.TETHER_FAIL_KG, 'WARN'), (mounting.TETHER_FAIL_KG + 0.01, 'FAIL')):
            with self.subTest(mass):
                self.report(STUD, '--no-safety-cable', '--speaker-mass-kg', mass, status=status)

    def test_no_walkway_needs_no_tether(self):
        self.report(STUD, '--no-safety-cable', '--no-overhead-walkway', status='PASS')

    def test_safety_factor_limits_of_a_hang_point(self):
        tension = mounting.evaluate_ceiling_mount(CEILING_PAYLOAD)['tension_per_point_n']
        for factor, status in ((mounting.TARGET_SAFETY_FACTOR + 0.01, 'PASS'),
                               (mounting.TARGET_SAFETY_FACTOR - 0.01, 'WARN'),
                               (mounting.MIN_SAFETY_FACTOR + 0.01, 'WARN'),
                               (mounting.MIN_SAFETY_FACTOR - 0.01, 'FAIL')):
            with self.subTest(factor):
                self.report(CEILING, '--point-ultimate-load-n', factor * tension, status=status)

    def test_wall_options_reach_the_advisor(self):
        actual = self.result(STUD, '--speaker-mass-kg', 14, '--bracket-mass-kg', 2, '--cantilever-arm-m', 0.4,
                             '--bolt-spacing-m', 0.1, '--top-fasteners', 1, '--total-fasteners', 2, '--substrate',
                             'concrete_cmu', '--fastener-size', 'anchor_1/4_sleeve', status='FAIL')
        self.assertEqual(actual, mounting.evaluate_wall_mount({
            'speaker_mass_kg': 14, 'bracket_mass_kg': 2, 'cantilever_arm_m': 0.4, 'bolt_vertical_spacing_m': 0.1,
            'top_fastener_count': 1, 'total_fastener_count': 2, 'substrate': 'concrete_cmu',
            'fastener_size': 'anchor_1/4_sleeve', 'has_safety_tether': True}))

    def test_ceiling_options_reach_the_advisor(self):
        actual = self.result(CEILING, '--speaker-mass-kg', 20, '--hardware-mass-kg', 5, '--hang-points', 4,
                             '--bridle-angle-deg', 45, '--ceiling-height-m', 3.5, '--speaker-bottom-height-m', 2,
                             '--garage-door-clearance-m', 0.1, status='WARN')
        self.assertEqual(actual, mounting.evaluate_ceiling_mount({
            **CEILING_PAYLOAD, 'speaker_mass_kg': 20, 'hardware_mass_kg': 5, 'hang_point_count': 4,
            'bridle_angle_deg': 45, 'ceiling_height_m': 3.5, 'speaker_bottom_height_m': 2,
            'garage_door_open_clearance_m': 0.1}))

    def test_door_clearance(self):
        for value, status in ((mounting.DOOR_COLLISION_M, 'FAIL'), (-0.1, 'FAIL'), (mounting.DOOR_CLOSE_M, 'WARN'),
                              (mounting.DOOR_CLOSE_M + 0.01, 'PASS')):
            with self.subTest(value):
                self.report(CEILING, '--garage-door-clearance-m', value, status=status)

    def test_unknown_door_clearance_is_skipped_and_no_pass(self):
        out = self.table(CEILING, '--garage-door-clearance-m', 'unknown')
        self.assertIn('[SKIPPED] garage_door_clearance', out)
        self.assertIn('\nOverall: WARN\n', out)

    def test_same_substrate_keeps_the_fastener(self):
        self.assertEqual(self.result(STUD, '--substrate', 'wood_stud', status='PASS'),
                         mounting.evaluate_wall_mount(STUD_PAYLOAD))


class SubOverrides(Case):
    def test_mass_changes_the_frequency_of_the_same_pads(self):
        result = self.result(SUB, '--speaker-mass-kg', 45, status='WARN')
        self.assertEqual(result, vibration.design_isolation_mount({**PADS_PAYLOAD, 'enclosure_mass_kg': 45}))
        self.assertLess(result['natural_frequency_hz'],
                        vibration.design_isolation_mount(PADS_PAYLOAD)['natural_frequency_hz'])

    def test_deflection_replaces_the_stiffness(self):
        result = self.result(SUB, '--pad-deflection-mm', 3, status='WARN')
        self.assertEqual((result['static_deflection_mm'], result['inputs']['stiffness_n_per_m']), (3, None))

    def test_stiff_pads_amplify_and_fail(self):
        result = self.result(SUB, '--pad-deflection-mm', 0.3, status='FAIL')
        self.assertTrue(result['flags']['resonance_amplification_in_passband'])

    def test_crushed_pads_fail(self):
        result = self.result(SUB, '--pad-deflection-mm', 10, status='FAIL')
        self.assertTrue(result['flags']['pad_bottoming_out_risk'])

    def test_pad_options_reach_the_advisor(self):
        actual = self.result(SUB, '--pad-type', 'coil_spring', '--pad-count', 6, '--pad-stiffness-n-per-m', 9000,
                             '--pad-height-mm', 60, '--pad-damping-ratio', 0.03, '--pad-max-compression-pct', 40,
                             '--enclosure-height-mm', 1200, '--base-width-mm', 400, '--min-operating-hz', 18,
                             status='WARN')
        self.assertEqual(actual, vibration.design_isolation_mount({
            'enclosure_mass_kg': 35, 'mount_type': 'coil_spring', 'num_mounts': 6, 'stiffness_n_per_m': 9000,
            'unloaded_height_mm': 60, 'damping_ratio': 0.03, 'max_compression_pct': 40, 'enclosure_height_mm': 1200,
            'base_width_mm': 400, 'min_operating_hz': 18}))
        self.assertTrue(actual['flags']['tip_over_stability_risk'])

    def test_peak_level(self):
        for level, status in ((vibration.LOUD_DB - 0.1, 'PASS'), (vibration.LOUD_DB, 'WARN'),
                              (vibration.VERY_LOUD_DB, 'FAIL')):
            with self.subTest(level):
                self.report(SUB, '--sub-peak-spl-db', level, status=status)

    def test_near_the_door_fails(self):
        result = self.result(SUB, '--near-garage-door', status='FAIL', function=RATTLE_FN)
        self.assertTrue(result['flags']['garage_door_proximity_risk'])

    def test_rattle_sources(self):
        self.report(SUB, '--rattle-sources', status='PASS')
        self.report(SUB, '--rattle-sources', 'garage_door_track', 'tool_chest', 'metal_shelving', status='FAIL')

    def test_floor_and_high_pass(self):
        result = self.result(SUB, '--floor', 'wood_frame_shop_floor', '--high-pass-hz', 40, status='WARN',
                             function=RATTLE_FN)
        self.assertEqual((result['isolation_benefit'], result['inputs']['high_pass_hz']), ('high', 40))
        self.assertEqual(result['structure_borne_sources'], ['tool_chest'])


class Refused(Case):
    def test_not_finite(self):
        for value in ('nan', 'inf', '-inf', 'Infinity', '-NaN', '1e999'):
            with self.subTest(value):
                self.refused('--preset', STUD, f'--speaker-mass-kg={value}', naming='finite')

    def test_every_number_must_be_finite(self):
        presets = {WALL_FN: STUD, CEILING_FN: CEILING, PADS_FN: SUB, RATTLE_FN: SUB}
        numbers = [(name, option[0]) for group in checker.OPTIONS.values() for name, option in group.items()
                   if 'type' in option[1]]
        self.assertGreater(len(numbers), 20)
        for name, fields in numbers:
            for value in ('nan', 'inf', 'many', ''):
                with self.subTest(name, value=value):
                    self.refused('--preset', presets[next(iter(fields))], f'{checker.flag(name)}={value}',
                                 naming=checker.flag(name))

    def test_out_of_range_mass(self):
        for preset in EXPECTED:
            for value in ('0', '-0.0', '-5', '1e9'):
                with self.subTest(preset, value=value):
                    self.refused('--preset', preset, '--speaker-mass-kg', value, naming='--speaker-mass-kg')

    def test_unknown_choices(self):
        self.refused('--preset', 'garage-roof', naming='--preset')
        self.refused('--preset', STUD, '--format', 'yaml', naming='--format')
        self.refused('--preset', STUD, '--substrate', 'cheese', naming='--substrate')
        self.refused('--preset', SUB, '--rattle-sources', 'dog', naming='--rattle-sources')

    def test_missing_and_unknown_options(self):
        self.refused(naming='--preset')
        self.refused('--preset', STUD, '--colour', 'red', naming='--colour')
        self.refused('--preset', STUD, '--speaker-mass-kg', naming='--speaker-mass-kg')
        self.refused('--preset', STUD, '--speaker-mass', '5', naming='--speaker-mass')

    def test_option_of_another_preset(self):
        for preset, option, value in ((STUD, '--hang-points', 2), (CEILING, '--substrate', 'wood_stud'),
                                      (SUB, '--fastener-size', 'lag_1/4'), (DRYWALL, '--pad-count', 4),
                                      (CEILING, '--sub-peak-spl-db', 100)):
            with self.subTest(preset, option=option):
                self.refused('--preset', preset, option, value, naming=f'{option}: does not apply')
        for option in ('--safety-cable', '--no-safety-cable'):
            self.refused('--preset', SUB, option, naming='--safety-cable: does not apply')

    def test_contradictions(self):
        self.refused('--preset', STUD, '--top-fasteners', 5, naming='--total-fasteners')
        self.refused('--preset', STUD, '--top-fasteners', 1.5, naming='whole number')
        self.refused('--preset', STUD, '--substrate', 'metal_stud', naming='--fastener-size')
        self.refused('--preset', STUD, '--fastener-size', 'toggle_1/4', naming='--fastener-size')
        self.refused('--preset', CEILING, '--speaker-bottom-height-m', 3, naming='--ceiling-height-m')
        self.refused('--preset', CEILING, '--bridle-angle-deg', 60, naming='--bridle-angle-deg')
        self.refused('--preset', SUB, '--rattle-sources', 'tool_chest', 'tool_chest', naming='twice')
        self.refused('--preset', SUB, '--pad-deflection-mm', 5, '--pad-stiffness-n-per-m', 1000, naming='contradicts')
        self.refused('--preset', SUB, '--pad-stiffness-n-per-m', 1e10, naming='natural frequency')

    def test_no_traceback_in_a_process(self):
        for arguments in ((), ('--preset', STUD, '--speaker-mass-kg', 'nan'), ('--preset', 'x'),
                          ('--preset', STUD, '--speaker-mass-kg', '-inf'), ('--preset', SUB, '--safety-cable')):
            with self.subTest(arguments):
                done = run(*arguments)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn('error:', done.stderr)
                self.assertNotIn('Traceback', done.stderr)


class FailClosed(Case):
    def test_worst(self):
        self.assertEqual(checker.worst(['PASS', 'WARN', 'FAIL']), 'FAIL')
        self.assertEqual(checker.worst(['PASS', 'SKIPPED']), 'WARN')
        self.assertEqual(checker.worst(['PASS', None]), 'FAIL')
        self.assertEqual(checker.worst([]), 'FAIL')

    def test_failed_mounting_audit_fails(self):
        genuine = mounting.evaluate_wall_mount
        with mock.patch.object(checker.mounting, 'evaluate_wall_mount',
                               lambda payload: {**genuine(payload), 'governing_safety_factor': 99.0}):
            code, out, _ = call('--preset', STUD)
        self.assertEqual(code, 1)
        self.assertIn('[FAIL] audit: governing_safety_factor: does not match', out)

    def test_failed_vibration_audit_fails(self):
        genuine = vibration.design_isolation_mount
        with mock.patch.object(checker.vibration, 'design_isolation_mount',
                               lambda payload: {**genuine(payload), 'natural_frequency_hz': 5.0}):
            code, out, _ = call('--preset', SUB)
        self.assertEqual(code, 1)
        self.assertIn('[FAIL] audit: natural_frequency_hz: does not match', out)


if __name__ == '__main__':
    unittest.main()
