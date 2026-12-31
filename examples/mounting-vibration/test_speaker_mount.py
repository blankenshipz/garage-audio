"""Tests of verify_speaker_mount.py. No network, no audio, standard library only.

Run from the root of the repository:
    python3 -B -m unittest examples/mounting-vibration/test_speaker_mount.py
"""
import ast
import contextlib
import copy
import importlib.util
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT = HERE / 'verify_speaker_mount.py'

sys.dont_write_bytecode = True      # before the script is loaded
module_spec = importlib.util.spec_from_file_location('verify_speaker_mount', SCRIPT)
verifier = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(verifier)    # also puts the root of the repository on sys.path

from garage_audio import mounting_advisor as mounting  # noqa: E402
from garage_audio import vibration_advisor as vibration  # noqa: E402

SHELF, FLOOR_SUB, MONITOR, HUNG, MASONRY, SHOP, NO_CABLE, DRYWALL, THIN, TRIPOD = (
    'wood-stud-bookshelf', 'isolated-floor-sub', 'workbench-monitor', 'ceiling-pa-safety-cable', 'masonry-long-arm',
    'loud-shop-rattle', 'ceiling-pa-no-cable', 'drywall-anchors', 'thin-pad-sub', 'tripod-tip-over')
EXPECTED = {SHELF: 'PASS', FLOOR_SUB: 'PASS', MONITOR: 'PASS', HUNG: 'PASS', MASONRY: 'WARN', SHOP: 'WARN',
            NO_CABLE: 'FAIL', DRYWALL: 'FAIL', THIN: 'FAIL', TRIPOD: 'FAIL'}
KEYS = {'schema_version', 'applied', 'live_sound_changed', 'preset', 'about', 'status', 'exit_code', 'overrides',
        'sections', 'audits_ok', 'notes', 'safety_notes'}
SECTION_KEYS = {'title', 'function', 'status', 'payload', 'result', 'audit'}
G = mounting.GRAVITY_M_S2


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
    """The script in a process of its own."""
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          cwd=cwd, timeout=60)


def no_constants(name):
    raise AssertionError(f'{name} is not valid JSON')


class Case(unittest.TestCase):
    def report(self, preset, *arguments, status=None):
        """The JSON report. Its status, exit status and audits are always checked."""
        code, out, err = call('--preset', preset, '--json', *arguments)
        self.assertEqual(err, '')
        report = json.loads(out, parse_constant=no_constants)
        self.assertEqual(code, 1 if report['status'] == 'FAIL' else 0)
        self.assertEqual(report['exit_code'], code)
        self.assertTrue(report['audits_ok'])
        if status is not None:
            self.assertEqual(report['status'], status)
        return report

    def section(self, name, preset, *arguments, status=None):
        """(payload, result) of one section."""
        part = self.report(preset, *arguments, status=status)['sections'][name]
        return part['payload'], part['result']

    def refused(self, *arguments, says=''):
        code, out, err = call(*arguments)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(says, err)
        self.assertNotIn('payload', err)

    def check(self, result, name):
        return next(check['status'] for check in result['checks'] if check['name'] == name)


class PresetTests(Case):
    def preset(self, name):
        code, out, err = call('--preset', name)
        self.assertEqual((code, err), (1 if EXPECTED[name] == 'FAIL' else 0, ''))
        self.assertIn(f'\nStatus: {EXPECTED[name]}\n', out)
        self.assertTrue(out.endswith(f'Result: {EXPECTED[name]}\n'))
        report = self.report(name, status=EXPECTED[name])
        self.assertEqual(report['preset'], name)
        return report['sections']

    def test_wood_stud_bookshelf(self):
        self.assertEqual(self.check(self.preset(SHELF)['wall']['result'], 'safety_tether'), 'pass')

    def test_isolated_floor_sub(self):
        sections = self.preset(FLOOR_SUB)
        self.assertEqual([part['status'] for part in sections.values()], ['PASS', 'PASS'])

    def test_workbench_monitor(self):
        self.assertFalse(any(self.preset(MONITOR)['isolation']['result']['flags'].values()))

    def test_ceiling_pa_safety_cable(self):
        self.assertEqual({check['status'] for check in self.preset(HUNG)['ceiling']['result']['checks']}, {'pass'})

    def test_masonry_long_arm(self):
        factor = self.preset(MASONRY)['wall']['result']['governing_safety_factor']
        self.assertTrue(5 <= factor < 10)

    def test_loud_shop_rattle(self):
        sections = self.preset(SHOP)
        self.assertEqual([part['status'] for part in sections.values()], ['PASS', 'WARN'])

    def test_ceiling_pa_no_cable_fails_for_the_cable_alone(self):
        result = self.preset(NO_CABLE)['ceiling']['result']
        self.assertEqual([check['name'] for check in result['checks'] if check['status'] != 'pass'],
                         ['secondary_safety_cable'])

    def test_drywall_anchors(self):
        result = self.preset(DRYWALL)['wall']['result']
        self.assertEqual([check['status'] for check in result['checks']], ['fail', 'fail', 'warn'])

    def test_thin_pad_sub(self):
        result = self.preset(THIN)['isolation']['result']
        self.assertTrue(result['at_min_operating']['amplifies'])
        self.assertTrue(result['flags']['underloaded_mount_stiff'])

    def test_tripod_tip_over(self):
        self.assertEqual(self.check(self.preset(TRIPOD)['stand']['result'], 'tip_over'), 'fail')

    def test_the_tests_know_every_preset(self):
        self.assertEqual({name: preset['expected'] for name, preset in verifier.PRESETS.items()}, EXPECTED)

    def test_every_status_and_section_has_a_preset(self):
        self.assertEqual(set(EXPECTED.values()), set(verifier.STATUSES))
        self.assertEqual({section for preset in verifier.PRESETS.values() for section in preset['sections']},
                         set(verifier.SECTIONS))

    def test_default_preset(self):
        self.assertEqual(call(), call('--preset', SHELF))


class ListTests(Case):
    def test_text(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual({line.split()[0]: line.split()[1] for line in out.splitlines()}, EXPECTED)

    def test_text_marks_one_default(self):
        self.assertEqual(call('--list-presets')[1].count('(default)'), 1)

    def test_json(self):
        code, out, err = call('--list-presets', '--json')
        self.assertEqual((code, err), (0, ''))
        listed = json.loads(out)
        self.assertEqual(listed['schema_version'], verifier.SCHEMA_VERSION)
        self.assertEqual({item['preset']: item['expected_status'] for item in listed['presets']}, EXPECTED)
        self.assertEqual([item['preset'] for item in listed['presets'] if item['default']], [SHELF])

    def test_not_with_preset(self):
        self.refused('--list-presets', '--preset', SHELF, says='not allowed with')

    def test_not_with_a_value(self):
        self.refused('--list-presets', '--arm', '0.3', says='--arm: does not apply')


class WallTests(Case):
    def wall(self, *arguments, preset=SHELF, status=None):
        return self.section('wall', preset, *arguments, status=status)

    def exact(self, factor, *arguments, status):
        """A wall whose tension and shear factors are both 2 * factor, so that the combined one is ``factor``."""
        weight = 10 * G
        return self.wall('--speaker-mass', 10, '--bracket-mass', 0, '--arm', 0.2, '--bolt-spacing', 0.2,
                         '--top-fasteners', 1, '--total-fasteners', 2, '--fastener-pullout', 2 * factor * weight,
                         '--fastener-shear', factor * weight, *arguments, status=status)[1]

    def test_speaker_mass(self):
        payload, result = self.wall('--speaker-mass', 60, status='FAIL')
        self.assertEqual((payload['speaker_mass_kg'], result['total_mass_kg']), (60, 61.5))

    def test_bracket_mass(self):
        self.assertEqual(self.wall('--bracket-mass', 3)[1]['total_mass_kg'], 9.5)

    def test_arm(self):
        self.assertEqual(self.wall('--arm', 1.2, status='WARN')[0]['cantilever_arm_m'], 1.2)

    def test_bolt_spacing(self):
        self.assertEqual(self.wall('--bolt-spacing', 0.03, status='WARN')[0]['bolt_vertical_spacing_m'], 0.03)

    def test_fastener_counts(self):
        before, after = self.wall()[1], self.wall('--top-fasteners', 2, '--total-fasteners', 4)[1]
        for figure in ('tension_per_top_fastener_n', 'shear_per_fastener_n'):
            self.assertAlmostEqual(after[figure], before[figure] / 2, places=5)

    def test_more_top_fasteners_turn_masonry_into_a_pass(self):
        self.wall('--top-fasteners', 3, '--total-fasteners', 6, preset=MASONRY, status='PASS')

    def test_fastener_size(self):
        self.assertEqual(self.wall('--fastener-size', 'lag_3/8')[1]['pullout_capacity_n'], 4000)

    def test_bigger_anchor_turns_masonry_into_a_pass(self):
        self.wall('--fastener-size', 'anchor_3/8_sleeve', preset=MASONRY, status='PASS')

    def test_substrate_with_size(self):
        payload, result = self.wall('--substrate', 'metal_stud', '--fastener-size', 'metal_toggle_1/4')
        self.assertEqual((payload['substrate'], result['pullout_capacity_n']), ('metal_stud', 800))

    def test_substrate_with_stated_capacities(self):
        payload, result = self.wall('--substrate', 'concrete_cmu', '--fastener-pullout', 5000,
                                    '--fastener-shear', 6000)
        self.assertNotIn('fastener_size', payload)
        self.assertEqual((result['pullout_capacity_source'], result['shear_capacity_source']), ('stated', 'stated'))

    def test_substrate_alone_never_assumes_a_capacity(self):
        self.refused('--substrate', 'concrete_cmu', says='without --fastener-size, both --fastener-pullout')

    def test_one_stated_capacity_replaces_the_table(self):
        result = self.wall('--fastener-pullout', 900)[1]
        self.assertEqual((result['pullout_capacity_n'], result['pullout_capacity_source'],
                          result['shear_capacity_source']), (900, 'stated', 'lookup'))

    def test_drywall_turns_the_default_into_a_fail(self):
        self.wall('--substrate', 'hollow_drywall', '--fastener-size', 'toggle_1/4', status='FAIL')

    def test_a_stud_and_a_tether_repair_the_drywall_preset(self):
        self.wall('--substrate', 'wood_stud', '--fastener-size', 'lag_5/16', '--safety-tether', preset=DRYWALL,
                  status='PASS')

    def test_no_tether_warns_above_people(self):
        self.assertEqual(self.check(self.wall('--no-safety-tether', status='WARN')[1], 'safety_tether'), 'warn')

    def test_no_overhead_walkway_lifts_the_warnings(self):
        self.wall('--no-overhead-walkway', '--no-safety-tether', status='PASS')
        self.wall('--no-overhead-walkway', preset=MASONRY, status='PASS')

    def test_overhead_walkway_on(self):
        self.assertIs(self.wall('--no-overhead-walkway', '--overhead-walkway')[0]['overhead_walkway'], True)

    def test_factor_of_exactly_5_warns(self):
        self.assertEqual(self.exact(5, status='WARN')['governing_safety_factor'], 5)

    def test_factor_just_below_5_fails(self):
        self.exact(4.9999, status='FAIL')

    def test_factor_of_exactly_10_passes(self):
        self.assertEqual(self.exact(10, status='PASS')['governing_safety_factor'], 10)

    def test_factor_just_below_10_warns(self):
        self.exact(9.9999, status='WARN')

    def test_combined_factor_governs(self):
        result = self.exact(7, status='WARN')
        self.assertEqual((result['tension_safety_factor'], result['shear_safety_factor']), (14, 14))

    def test_drywall_of_exactly_3_kg_is_not_refused_outright(self):
        result = self.wall('--speaker-mass', 3, '--bracket-mass', 0.2, '--arm', 0.05, preset=DRYWALL)[1]
        self.assertEqual(self.check(result, 'substrate'), 'pass')

    def test_drywall_above_3_kg_fails_whatever_the_factor_is(self):
        result = self.wall('--speaker-mass', 3.01, '--bracket-mass', 0, '--arm', 0.02, '--fastener-pullout', 1e5,
                           '--fastener-shear', 1e5, preset=DRYWALL, status='FAIL')[1]
        self.assertGreater(result['governing_safety_factor'], 1000)
        self.assertEqual(self.check(result, 'substrate'), 'fail')

    def tether(self, mass):
        result = self.wall('--speaker-mass', mass, '--arm', 0.1, '--no-safety-tether')[1]
        return self.check(result, 'safety_tether')

    def test_tether_boundary_at_5_kg(self):
        self.assertEqual((self.tether(5), self.tether(5.01)), ('pass', 'warn'))

    def test_tether_boundary_at_15_kg(self):
        self.assertEqual((self.tether(15), self.tether(15.01)), ('warn', 'fail'))


class CeilingTests(Case):
    def ceiling(self, *arguments, preset=HUNG, status=None):
        return self.section('ceiling', preset, *arguments, status=status)

    def straight(self, factor, status):
        """One vertical hang point with exactly this safety factor."""
        result = self.ceiling('--speaker-mass', 10, '--hardware-mass', 0, '--hang-points', 1, '--bridle-angle', 0,
                              '--point-ultimate-load', factor * 10 * G, status=status)[1]
        self.assertAlmostEqual(result['governing_safety_factor'], factor, places=6)

    def test_speaker_and_hardware_mass(self):
        self.assertEqual(self.ceiling('--speaker-mass', 20, '--hardware-mass', 4)[1]['total_mass_kg'], 24)

    def test_hang_points(self):
        before, after = self.ceiling()[1], self.ceiling('--hang-points', 4)[1]
        self.assertAlmostEqual(after['tension_per_point_n'], before['tension_per_point_n'] / 2, places=5)

    def test_bridle_angle_raises_the_tension(self):
        self.assertGreater(self.ceiling('--bridle-angle', 55)[1]['tension_per_point_n'],
                           self.ceiling()[1]['tension_per_point_n'])

    def test_bridle_angle_limit(self):
        self.ceiling('--bridle-angle', 59.9)
        self.refused('--preset', HUNG, '--bridle-angle', 60, says='--bridle-angle: must be below 60')

    def test_weak_points_fail(self):
        self.ceiling('--point-ultimate-load', 300, status='FAIL')

    def test_safety_cable_repairs_the_preset(self):
        self.ceiling('--safety-cable', preset=NO_CABLE, status='PASS')

    def test_no_safety_cable_fails_whatever_the_factor_is(self):
        self.ceiling('--no-safety-cable', '--point-ultimate-load', 1e6, status='FAIL')

    def test_heights(self):
        payload, _ = self.ceiling('--ceiling-height', 4, '--speaker-bottom-height', 3.2, status='PASS')
        self.assertEqual((payload['ceiling_height_m'], payload['speaker_bottom_height_m']), (4, 3.2))

    def test_head_clearance_boundary(self):
        self.ceiling('--speaker-bottom-height', 2.1, status='PASS')
        self.ceiling('--speaker-bottom-height', 2.09, status='WARN')

    def test_the_speaker_must_be_below_the_ceiling(self):
        self.refused('--preset', HUNG, '--speaker-bottom-height', 3, says='must be below --ceiling-height')

    def test_door_clearance_of_exactly_5_cm_fails(self):
        self.ceiling('--door-clearance', 0.05, status='FAIL')
        self.ceiling('--door-clearance', 0.051, status='WARN')

    def test_door_clearance_of_exactly_15_cm_warns(self):
        self.ceiling('--door-clearance', 0.15, status='WARN')
        self.ceiling('--door-clearance', 0.151, status='PASS')

    def test_door_overlap_fails(self):
        self.ceiling('--door-clearance', -0.1, status='FAIL')

    def test_unknown_door_clearance_is_skipped_and_noted(self):
        report = self.report(HUNG, '--door-clearance', 'unknown', status='PASS')
        self.assertEqual(self.check(report['sections']['ceiling']['result'], 'garage_door_clearance'), 'skipped')
        self.assertTrue(any('garage_door_clearance' in note for note in report['notes']))

    def test_factor_boundary_at_5(self):
        self.straight(5, 'WARN')
        self.straight(4.9999, 'FAIL')

    def test_factor_boundary_at_10(self):
        self.straight(10, 'PASS')
        self.straight(9.9999, 'WARN')


class StandTests(Case):
    def stand(self, *arguments, status=None):
        return self.section('stand', TRIPOD, *arguments, status=status)

    def pushed(self, factor):
        """20 kg on a round plate of 0.5 m, pushed at 1 m so that the factor is ``factor``."""
        return ('--speaker-mass', 10, '--stand-mass', 10, '--speaker-cg-height', 1, '--stand-cg-height', 0.2,
                '--base-radius', 0.5, '--base-type', 'round_plate', '--bump-force', 20 * G * 0.5 / factor)

    def test_every_option(self):
        payload, _ = self.stand(*self.pushed(3), status='PASS')
        self.assertEqual({key: payload[key] for key in payload if key != 'lateral_bump_force_n'},
                         {'speaker_mass_kg': 10, 'stand_mass_kg': 10, 'speaker_cg_height_m': 1,
                          'stand_cg_height_m': 0.2, 'base_radius_m': 0.5, 'base_type': 'round_plate'})

    def test_boundary_at_1_5(self):
        self.stand(*self.pushed(1.5), status='WARN')
        self.stand(*self.pushed(1.4999), status='FAIL')

    def test_boundary_at_2_5(self):
        self.stand(*self.pushed(2.5), status='PASS')
        self.stand(*self.pushed(2.4999), status='WARN')

    def test_ballast_and_a_wide_plate_repair_the_preset(self):
        self.stand('--stand-mass', 25, '--base-type', 'square_plate', status='PASS')

    def test_a_tripod_has_half_the_lever_arm(self):
        tripod, plate = self.stand()[1], self.stand('--base-type', 'round_plate')[1]
        self.assertEqual(tripod['effective_lever_arm_m'] * 2, plate['effective_lever_arm_m'])


class IsolationTests(Case):
    def pads(self, *arguments, preset=FLOOR_SUB, status=None):
        return self.section('isolation', preset, *arguments, status=status)

    def test_enclosure_mass_changes_the_deflection(self):
        before, after = self.pads(preset=MONITOR)[1], self.pads('--enclosure-mass', 16, preset=MONITOR)[1]
        self.assertAlmostEqual(after['static_deflection_mm'], 2 * before['static_deflection_mm'], places=5)

    def test_mounts(self):
        self.assertEqual(self.pads('--mounts', 6)[1]['mass_per_mount_kg'], 5)

    def test_too_many_mounts_make_them_rigid(self):
        result = self.pads('--mounts', 12, preset=MONITOR, status='WARN')[1]
        self.assertTrue(result['flags']['underloaded_mount_stiff'])

    def test_mount_type_sets_its_defaults(self):
        for kind, (damping, compression) in vibration.MOUNT_TYPES.items():
            with self.subTest(kind):
                inputs = self.pads('--mount-type', kind)[1]['inputs']
                self.assertEqual((inputs['damping_ratio'], inputs['max_compression_pct']), (damping, compression))

    def test_softer_and_taller_pads_repair_the_thin_pads(self):
        self.pads('--stiffness', 35000, '--pad-height', 40, preset=THIN, status='PASS')

    def test_deflection_replaces_the_stiffness_of_the_preset(self):
        payload, result = self.pads('--deflection', 2.5, status='PASS')
        self.assertNotIn('stiffness_n_per_m', payload)
        self.assertEqual(result['static_deflection_mm'], 2.5)

    def test_agreeing_stiffness_and_deflection(self):
        self.pads('--stiffness', 35000, '--deflection', 2.1)

    def test_contradicting_stiffness_and_deflection(self):
        self.refused('--preset', FLOOR_SUB, '--stiffness', 35000, '--deflection', 5, says='contradicts --stiffness')

    def test_damping(self):
        self.assertEqual(self.pads('--damping', 0.15, status='PASS')[1]['damping_ratio'], 0.15)

    def test_damping_boundary(self):
        self.pads('--damping', 0.25, status='PASS')
        self.pads('--damping', 0.26, status='WARN')

    def test_thin_pads_bottom_out(self):
        self.assertTrue(self.pads('--pad-height', 8, status='FAIL')[1]['flags']['pad_bottoming_out_risk'])

    def test_compression_of_exactly_the_limit_passes(self):
        result = self.pads('--pad-height', 20, '--deflection', 4, status='PASS')[1]
        self.assertEqual(result['static_compression_pct'], 20)
        self.pads('--pad-height', 20, '--deflection', 4.01, status='FAIL')

    def test_max_compression(self):
        self.pads('--max-compression', 5, status='FAIL')

    def test_tall_enclosure_on_soft_mounts(self):
        soft = ('--deflection', 3, '--base-width', 400)
        self.pads(*soft, '--enclosure-height', 1000, status='PASS')     # exactly 2.5 times
        self.pads(*soft, '--enclosure-height', 1001, status='WARN')

    def test_deflection_of_exactly_1_mm_is_not_rigid(self):
        self.pads('--deflection', 1, status='PASS')
        self.pads('--deflection', 0.99, status='WARN')

    def test_isolation_starts_at_sqrt_2_times_the_natural_frequency(self):
        result = self.pads()[1]
        self.assertAlmostEqual(result['isolation_start_hz'], math.sqrt(2) * result['natural_frequency_hz'], places=5)

    def test_min_frequency_boundary(self):
        start = self.pads()[1]['isolation_start_hz']
        self.assertAlmostEqual(self.pads('--min-frequency', start, status='PASS')[1]
                               ['at_min_operating']['transmissibility'], 1, places=5)
        self.pads('--min-frequency', start - 0.001, status='FAIL')


class RattleTests(Case):
    def rattle(self, *arguments, preset=SHOP, status=None):
        return self.section('rattle', preset, *arguments, status=status)

    def test_floor(self):
        self.assertEqual(self.rattle('--floor', 'suspended_concrete')[1]['isolation_benefit'], 'moderate')

    def test_peak_spl_boundaries(self):
        for level, status in ((99.9, 'PASS'), (100, 'WARN'), (109.9, 'WARN'), (110, 'FAIL')):
            with self.subTest(level):
                self.rattle('--peak-spl', level, status=status)

    def test_sources_replace_those_of_the_preset(self):
        payload, _ = self.rattle('--rattle-source', 'drywall_studs', status='WARN')
        self.assertEqual(payload['rattle_sources'], ['drywall_studs'])

    def test_three_sources_fail(self):
        self.rattle('--rattle-source', 'drywall_studs', '--rattle-source', 'tool_chest', '--rattle-source',
                    'metal_shelving', status='FAIL')

    def test_no_source(self):
        self.assertEqual(self.rattle('--rattle-source', 'none', status='PASS')[1]['source_count'], 0)

    def test_none_with_another_source(self):
        self.refused('--preset', SHOP, '--rattle-source', 'none', '--rattle-source', 'tool_chest', says='none')

    def test_source_twice(self):
        self.refused('--preset', SHOP, *('--rattle-source', 'tool_chest') * 2, says='--rattle-source: must not')

    def test_near_garage_door(self):
        self.rattle('--near-garage-door', preset=FLOOR_SUB, status='WARN')
        self.rattle('--near-garage-door', '--no-near-garage-door', preset=FLOOR_SUB, status='PASS')

    def test_high_pass(self):
        advice = 'A high-pass filter helps'
        self.assertTrue(any(advice in text for text in self.rattle('--high-pass', 35)[1]['recommendations']))
        self.assertFalse(any(advice in text for text in self.rattle('--high-pass', 36)[1]['recommendations']))

    def test_high_pass_none(self):
        self.assertIsNone(self.rattle('--high-pass', 'none')[1]['inputs']['high_pass_hz'])

    def test_natural_frequency_comes_from_the_isolation_section(self):
        sections = self.report(SHOP, '--stiffness', 20000)['sections']
        self.assertEqual(sections['rattle']['payload']['natural_frequency_hz'],
                         sections['isolation']['result']['natural_frequency_hz'])
        self.assertIs(sections['rattle']['payload']['isolation_used'], True)

    def test_stiff_mounts_amplify_the_rattle_band(self):
        result = self.rattle('--stiffness', 400000, status='FAIL')[1]
        self.assertTrue(result['flags']['mount_amplifies_rattle_band'])

    def test_extreme_stiff_and_soft_mounts_clamp_for_rattle_instead_of_exiting_2(self):
        lo_hz, hi_hz = vibration.NATURAL_HZ
        for preset in (FLOOR_SUB, SHOP):
            for stiffness, bound in (('1e8', hi_hz), ('1', lo_hz)):
                with self.subTest(preset=preset, stiffness=stiffness):
                    text_code, text_out, text_err = call('--preset', preset, '--stiffness', stiffness)
                    json_code, json_out, json_err = call('--preset', preset, '--stiffness', stiffness, '--json')
                    self.assertEqual((text_code, json_code), (1, 1))
                    self.assertEqual((text_err, json_err), ('', ''))
                    self.assertIn('Status: FAIL', text_out)
                    data = json.loads(json_out)
                    self.assertEqual(data['status'], 'FAIL')
                    self.assertEqual(data['exit_code'], 1)
                    self.assertTrue(data['audits_ok'])
                    self.assertEqual(data['sections']['isolation']['status'], 'FAIL')
                    self.assertEqual(data['sections']['rattle']['payload']['natural_frequency_hz'], bound)
                    self.assertTrue(any('clamped the isolation natural frequency' in n for n in data['notes']))

    def test_full_stiffness_range_never_exits_2_with_rattle_section(self):
        for preset in (FLOOR_SUB, SHOP):
            for exponent in range(0, 11):
                stiffness = str(10 ** exponent)
                with self.subTest(preset=preset, stiffness=stiffness):
                    code, out, err = call('--preset', preset, '--stiffness', stiffness, '--json')
                    self.assertIn(code, (0, 1), f'unexpected exit {code}: {err}')
                    self.assertEqual(err, '')
                    data = json.loads(out)
                    self.assertTrue(data['audits_ok'])
                    self.assertEqual(data['exit_code'], code)


class InvalidInputTests(Case):
    def test_nan_and_infinities(self):
        for value in ('nan', 'NaN', 'inf', '-inf', '1e999'):
            with self.subTest(value):
                self.refused(f'--arm={value}', says='must be a finite number')

    def test_every_number_refuses_nan_and_text(self):
        for group in verifier.OPTIONS.values():
            for option, (fields, arguments, _) in group.items():
                if 'type' in arguments:
                    preset = next(name for name in EXPECTED if set(fields) & set(verifier.PRESETS[name]['sections']))
                    for value in ('nan', 'many', ''):
                        with self.subTest(option=option, value=value):
                            self.refused('--preset', preset, f'{option}={value}', says=option)

    def test_every_number_but_the_door_clearance_refuses_a_negative(self):
        for group in verifier.OPTIONS.values():
            for option, (fields, arguments, _) in group.items():
                if 'type' in arguments and option != '--door-clearance':
                    preset = next(name for name in EXPECTED if set(fields) & set(verifier.PRESETS[name]['sections']))
                    with self.subTest(option):
                        self.refused('--preset', preset, option, '-1', says=option)

    def test_zero_mass(self):
        self.refused('--speaker-mass', 0, says='--speaker-mass: must be a number from')

    def test_count_must_be_whole(self):
        self.refused('--top-fasteners', '1.5', says='must be a whole number')

    def test_more_top_than_total_fasteners(self):
        self.refused('--top-fasteners', 5, says='--total-fasteners: must be at least --top-fasteners')

    def test_fastener_of_another_substrate(self):
        self.refused('--fastener-size', 'toggle_1/4', says='--fastener-size: is not known for wood_stud')

    def test_unknown_choices(self):
        for option, preset in (('--substrate', SHELF), ('--fastener-size', SHELF), ('--base-type', TRIPOD),
                               ('--mount-type', THIN), ('--floor', SHOP), ('--rattle-source', SHOP)):
            with self.subTest(option):
                self.refused('--preset', preset, option, 'cheese', says='invalid choice')

    def test_unknown_preset(self):
        self.refused('--preset', 'cheese', says='invalid choice')

    def test_unknown_option(self):
        self.refused('--cheese', says='unrecognized arguments')

    def test_abbreviated_option(self):
        self.refused('--speaker', 5, says='unrecognized arguments')

    def test_positional_argument(self):
        self.refused('cheese', says='unrecognized arguments')

    def test_missing_value(self):
        self.refused('--arm', says='expected one argument')

    def test_line_breaks_stay_on_one_line(self):
        self.refused('--arm', 'a\nb')
        self.refused('--bad\noption')

    def test_every_option_is_refused_where_it_does_not_fit(self):
        samples = {'--safety-tether': (), '--overhead-walkway': (), '--safety-cable': (), '--near-garage-door': ()}
        for option, fields in verifier.FIELDS_OF.items():
            arguments = next(group[option][1] for group in verifier.OPTIONS.values() if option in group)
            value = samples.get(option, (arguments.get('choices', ('1',))[0],))
            for preset, spec in verifier.PRESETS.items():
                if not set(fields) & set(spec['sections']):
                    with self.subTest(option=option, preset=preset):
                        self.refused('--preset', preset, option, *value, says=f'{option}: does not apply')

    def test_invalid_input_with_json_prints_no_json(self):
        self.refused('--json', '--arm', '-1', says='--arm')


class AdvisorTests(Case):
    def test_results_are_those_of_the_advisors(self):
        for name in EXPECTED:
            for section, part in self.report(name)['sections'].items():
                with self.subTest(preset=name, section=section):
                    module = vibration if section in ('isolation', 'rattle') else mounting
                    self.assertEqual(part['result'], getattr(module, part['function'])(part['payload']))

    def test_mounting_audits_are_those_of_the_advisor(self):
        for name in (SHELF, HUNG, TRIPOD):
            for part in self.report(name)['sections'].values():
                self.assertEqual(part['audit'], mounting.audit_mounting_plan(
                    {'function': part['function'], 'payload': part['payload']}, part['result']))

    def test_vibration_audits_are_those_of_the_advisor(self):
        for part in self.report(SHOP)['sections'].values():
            self.assertEqual(part['audit'], vibration.audit_vibration_plan(part['payload'], part['result']))

    def test_every_audit_is_ok_and_agrees_on_the_status(self):
        for name in EXPECTED:
            for part in self.report(name)['sections'].values():
                self.assertTrue(part['audit']['ok'])
                self.assertEqual(part['audit']['errors'], [])
                self.assertEqual(part['status'], verifier.STATUS_OF[part['result']['status']])

    def failed_audit(self, module, function, preset):
        with mock.patch.object(module, function, return_value={'ok': False, 'errors': ['tampered']}):
            code, out, _ = call('--preset', preset, '--json')
            text = call('--preset', preset)[1]
        self.assertEqual((code, json.loads(out)['status'], json.loads(out)['audits_ok']), (1, 'FAIL', False))
        self.assertIn('Audit: FAILED: tampered', text)

    def test_a_failed_mounting_audit_is_a_fail(self):
        self.failed_audit(mounting, 'audit_mounting_plan', SHELF)

    def test_a_failed_vibration_audit_is_a_fail(self):
        self.failed_audit(vibration, 'audit_vibration_plan', MONITOR)

    def test_an_unknown_verdict_is_a_fail(self):
        changed = {**mounting.evaluate_wall_mount(verifier.PRESETS[SHELF]['sections']['wall']), 'status': 'great'}
        with mock.patch.object(mounting, 'evaluate_wall_mount', return_value=changed), \
                mock.patch.object(mounting, 'audit_mounting_plan', return_value={'ok': True, 'errors': []}):
            self.assertEqual(verifier.verify(SHELF)['status'], 'FAIL')

    def test_overrides_never_change_the_presets(self):
        before = copy.deepcopy(verifier.PRESETS)
        self.report(SHOP, '--rattle-source', 'none', '--deflection', 3)
        self.report(SHELF, '--substrate', 'concrete_cmu', '--fastener-size', 'anchor_1/4_sleeve')
        self.assertEqual(verifier.PRESETS, before)

    def test_every_option_names_a_field_of_its_advisor(self):
        fields = {'wall': mounting._WALL_FIELDS, 'ceiling': mounting._CEILING_FIELDS,
                  'stand': mounting._STAND_FIELDS, 'isolation': vibration._MOUNT_FIELDS,
                  'rattle': vibration._RATTLE_FIELDS}
        covered = {section: set() for section in fields}
        for targets in verifier.FIELDS_OF.values():
            for section, field in targets.items():
                covered[section].add(field)
        covered['rattle'] |= {'isolation_used', 'natural_frequency_hz'}     # from the isolation section
        self.assertEqual(covered, {section: set(names) for section, names in fields.items()})


class OutputTests(Case):
    def test_json_schema(self):
        for name in EXPECTED:
            with self.subTest(name):
                report = self.report(name)
                self.assertEqual(set(report), KEYS)
                self.assertEqual(report['schema_version'], 1)
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)
                self.assertEqual(list(report['sections']), list(verifier.PRESETS[name]['sections']))
                for part in report['sections'].values():
                    self.assertEqual(set(part), SECTION_KEYS)

    def test_json_names_the_overrides(self):
        self.assertEqual(self.report(SHELF, '--arm', 0.3, '--no-safety-tether')['overrides'],
                         {'--arm': 0.3, '--safety-tether': False})

    def test_text_names_the_overrides(self):
        self.assertIn('Given by options: --arm\n', call('--arm', 0.3)[1])

    def test_text_shows_every_check_and_audit(self):
        out = call('--preset', SHOP)[1]
        for part in self.report(SHOP)['sections'].values():
            for check in part['result']['checks']:
                self.assertIn(f"[{check['status']}] {check['name']}: {check['message']}", out)
        self.assertEqual(out.count('Audit: ok'), 2)

    def test_text_rounds_the_isolation_bounds_to_their_safe_side(self):
        self.assertIn('at most 92527 N/m, at least 0.80 mm deflection', call('--preset', FLOOR_SUB)[1])

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for word in (*EXPECTED, *verifier.FIELDS_OF):
            self.assertIn(word, out)


class ScriptTests(Case):
    def test_exit_statuses_of_the_process(self):
        self.assertEqual([run('--preset', name).returncode for name in (SHELF, MASONRY, DRYWALL)], [0, 0, 1])
        refused = run('--arm', 'nan')
        self.assertEqual((refused.returncode, refused.stdout, refused.stderr.count('\n')), (2, '', 1))

    def test_runs_from_another_directory(self):
        done = run('--json', cwd=HERE)
        self.assertEqual((done.returncode, done.stderr, json.loads(done.stdout)['status']), (0, '', 'PASS'))

    def test_writes_no_files(self):
        before = sorted(HERE.rglob('*'))
        run('--preset', SHOP)
        self.assertEqual(sorted(HERE.rglob('*')), before)
        with mock.patch('builtins.open', side_effect=AssertionError('opens a file')):
            self.assertEqual(call('--preset', SHOP)[0], 0)

    def test_imports_only_the_standard_library_and_the_advisors(self):
        names = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module)
        self.assertEqual(names, {'argparse', 'json', 'math', 'pathlib', 're', 'sys', 'garage_audio'})


if __name__ == '__main__':
    unittest.main()
