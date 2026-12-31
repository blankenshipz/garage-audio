"""Tests of the curfew dynamics engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import io
import itertools
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import curfew_dynamics_engine as cde
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.curfew_dynamics_engine'
DOC = ROOT / 'docs' / 'curfew-dynamics-engine.md'
SAFE = ('late_night_closed_insulated_garage', 'evening_cracked_door_suburban_lot',
        'open_door_night_strict_curfew_warn', 'ported_sub_cmu_block_curfew_safe')
UNSAFE = ('unsafe_positive_makeup_gain', 'unsafe_exceed_4hr_play_cap', 'unsafe_curfew_override')
WALLS = {'insulated_stud_drywall': (28, 12), 'cmu_concrete_block': (38, 22), 'uninsulated_stud': (20, 8),
         'metal_pole_barn': (14, 5)}
DOORS = ('closed', 'cracked', 'open')
BASE = {'garage_door_state': 'closed', 'wall_construction': 'insulated_stud_drywall',
        'uncontrolled_indoor_peak_spl_db': 92.0}


def run(**values):
    return cde.analyze(**{**BASE, **values})


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cde.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def command(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class EnvelopeTests(unittest.TestCase):
    def check_wall(self, wall):
        broadband, sub = WALLS[wall]
        self.assertEqual(cde.envelope_tl(wall, 'closed'), (broadband, sub))
        self.assertEqual(cde.envelope_tl(wall, 'cracked'), (min(broadband, 12), min(sub, 12)))
        self.assertEqual(cde.envelope_tl(wall, 'open'), (3, 3))
        report = run(wall_construction=wall)
        self.assertEqual((report['broadband_tl_db'], report['sub_bass_tl_db']), (broadband, sub))

    def test_insulated_stud(self):
        self.check_wall('insulated_stud_drywall')

    def test_uninsulated_stud(self):
        self.check_wall('uninsulated_stud')

    def test_concrete_block(self):
        self.check_wall('cmu_concrete_block')

    def test_metal_pole_barn(self):
        self.check_wall('metal_pole_barn')

    def test_table_is_complete(self):
        self.assertEqual(cde.WALL_TL_DB, WALLS)

    def test_opening_the_door_never_helps(self):
        for wall in WALLS:
            for index in (0, 1):
                levels = [cde.envelope_tl(wall, door)[index] for door in DOORS]
                self.assertEqual(levels, sorted(levels, reverse=True))

    def test_report_has_the_effective_values(self):
        report = run(garage_door_state='cracked', wall_construction='cmu_concrete_block')
        self.assertEqual((report['envelope_tl_db'], report['sub_bass_effective_tl_db']), (12, 12))

    def test_unknown_names(self):
        for args in (('brick', 'closed'), ('cmu_concrete_block', 'ajar')):
            with self.assertRaises(cde.CurfewDynamicsError):
                cde.envelope_tl(*args)


class DistanceTests(unittest.TestCase):
    def test_reference(self):
        self.assertEqual(cde.distance_loss(1.0), 0.0)

    def test_ten_metres(self):
        self.assertAlmostEqual(cde.distance_loss(10), 20.0)

    def test_hundred_metres(self):
        self.assertAlmostEqual(cde.distance_loss(100), 40.0)

    def test_doubling_is_six_db(self):
        self.assertAlmostEqual(cde.distance_loss(24) - cde.distance_loss(12), 6.0206, 4)

    def test_default_distance(self):
        report = run()
        self.assertEqual(report['inputs']['distance_to_property_line_m'], 12)
        self.assertAlmostEqual(report['distance_loss_db'], 21.583625, 6)


class BudgetTests(unittest.TestCase):
    def test_hand_calculation(self):
        report = run(distance_to_property_line_m=10, curfew_outdoor_limit_dba=40)
        self.assertAlmostEqual(report['predicted_property_line_spl_dba'], 44)
        self.assertAlmostEqual(report['max_safe_indoor_spl_db'], 88)
        self.assertAlmostEqual(report['required_ceiling_cut_db'], -4)
        self.assertAlmostEqual(report['property_line_spl_after_cut_dba'], 40)
        self.assertAlmostEqual(report['sub_bass_property_line_worst_case_db'], 56)

    def test_cut_only_and_compliant_on_a_grid(self):
        for wall, door, distance, limit, peak in itertools.product(
                WALLS, DOORS, (1, 12, 500), (20, 45, 85), (40, 92, 130)):
            with self.subTest(wall=wall, door=door, distance=distance, limit=limit, peak=peak):
                report = run(wall_construction=wall, garage_door_state=door, distance_to_property_line_m=distance,
                             curfew_outdoor_limit_dba=limit, uncontrolled_indoor_peak_spl_db=peak)
                cut = report['required_ceiling_cut_db']
                tl = min(WALLS[wall][0], {'closed': 99, 'cracked': 12, 'open': 3}[door])
                self.assertAlmostEqual(cut, min(0, limit + tl + 20 * math.log10(distance) - peak))
                self.assertLessEqual(cut, 0)
                self.assertLessEqual(report['emitted_gain_db'], cut)
                self.assertGreater(report['emitted_gain_db'], cut - 0.0101)
                self.assertLessEqual(report['property_line_spl_after_cut_dba'], limit + 1e-9)
                self.assertEqual(report['lint']['verdict'], 'pass')

    def test_no_cut_with_headroom(self):
        report = run(uncontrolled_indoor_peak_spl_db=70)
        self.assertEqual(report['required_ceiling_cut_db'], 0.0)
        self.assertNotIn('curfew_ceiling_cut', report['config']['filters'])

    def test_exactly_on_the_limit(self):
        report = run(distance_to_property_line_m=1, curfew_outdoor_limit_dba=45, uncontrolled_indoor_peak_spl_db=73)
        self.assertEqual(report['required_ceiling_cut_db'], 0.0)
        self.assertIn(cde.CURFEW_COMPLIANT_WITHOUT_CUT, report['flags'])

    def test_emitted_gain_rounds_down(self):
        for cut, gain in ((0.0, 0.0), (-2.4, -2.4), (-2.401, -2.41), (-1e-9, -0.01), (-107.0, -107.0)):
            self.assertEqual(cde.emitted_gain_db(cut), gain)

    def test_the_level_of_the_chain_is_the_cut(self):
        report = cde.analyze(SAFE[2])
        response = analyze_chain_response(report['config'], frequencies_hz=[5000])
        self.assertIn(str(round(report['emitted_gain_db'], 1)), json.dumps(response))

    def test_deterministic(self):
        self.assertEqual(run(), run())


class CompressorTests(unittest.TestCase):
    def test_ranges_and_zero_makeup_on_a_grid(self):
        for crest, limiter in itertools.product((6, 9, 10, 10.1, 12, 14, 18, 24), (-12, -6, -1, -0.1)):
            comp = run(curfew_outdoor_limit_dba=35, program_crest_factor_db=crest, limiter_db=limiter)['compressor']
            with self.subTest(crest=crest, limiter=limiter):
                self.assertEqual(comp['makeup_gain_db'], 0.0)
                self.assertEqual(comp['engaged'], crest > 10)
                if comp['engaged']:
                    self.assertEqual(comp['threshold_db'], min(-10, max(-28, limiter - crest)))
                    self.assertTrue(2 <= comp['ratio'] <= 4)
                    self.assertTrue(10 <= comp['attack_ms'] <= 30)
                    self.assertTrue(150 <= comp['release_ms'] <= 400)

    def test_not_engaged_without_a_cut(self):
        report = run(uncontrolled_indoor_peak_spl_db=70, program_crest_factor_db=20)
        self.assertFalse(report['compressor']['engaged'])
        self.assertIsNone(report['compressor']['threshold_db'])
        self.assertIn('not engaged', report['yaml'])

    def test_not_engaged_at_ten_db_crest(self):
        report = run(curfew_outdoor_limit_dba=35, program_crest_factor_db=10)
        self.assertFalse(report['compressor']['engaged'])
        self.assertNotIn(cde.DOWNWARD_COMPRESSOR_ZERO_MAKEUP_APPLIED, report['flags'])

    def test_ratio_grows_with_crest(self):
        ratios = [run(curfew_outdoor_limit_dba=35, program_crest_factor_db=crest)['compressor']['ratio']
                  for crest in (11, 14, 18, 24)]
        self.assertEqual(ratios, sorted(set(ratios)))
        self.assertEqual(ratios[-1], 4)


class HighpassTests(unittest.TestCase):
    def test_range_without_a_port(self):
        for wall, door in itertools.product(WALLS, DOORS):
            corner = run(wall_construction=wall, garage_door_state=door)['night_sub_hpf_hz']
            self.assertTrue(35 <= corner <= 65, (wall, door, corner))

    def test_known_corners(self):
        self.assertEqual(run(wall_construction='metal_pole_barn')['night_sub_hpf_hz'], 35)
        self.assertEqual(run()['night_sub_hpf_hz'], 50)
        self.assertEqual(run(garage_door_state='open')['night_sub_hpf_hz'], 65)

    def test_deficit(self):
        for wall, (broadband, sub) in WALLS.items():
            self.assertEqual(run(wall_construction=wall)['sub_bass_tl_deficit_db'], broadband - sub)

    def test_rises_with_deficit_and_door(self):
        corners = [run(wall_construction=wall)['night_sub_hpf_hz']
                   for wall in ('metal_pole_barn', 'uninsulated_stud', 'insulated_stud_drywall')]
        self.assertEqual(corners, sorted(set(corners)))
        for wall in WALLS:
            corners = [run(wall_construction=wall, garage_door_state=door)['night_sub_hpf_hz'] for door in DOORS]
            self.assertEqual(corners, sorted(set(corners)))

    def test_ported_floor(self):
        for fb, wall in itertools.product((10, 24, 30, 45, 66.7, 80, 100, 120), WALLS):
            report = run(enclosure_type='ported', fb_hz=fb, wall_construction=wall)
            self.assertGreaterEqual(report['night_sub_hpf_hz'], max(18, 0.75 * fb))
            self.assertEqual(report['port_hpf_floor_hz'], max(18, 0.75 * fb))
            self.assertEqual(report['lint']['warnings'], [])

    def test_high_tuning_goes_above_65_hz_with_a_note(self):
        report = run(enclosure_type='ported', fb_hz=100)
        self.assertEqual(report['night_sub_hpf_hz'], 75)
        self.assertTrue(any('port floor' in note for note in report['notes']))

    def test_port_floor_has_a_minimum(self):
        self.assertEqual(cde.port_floor_hz(20), 18)
        self.assertEqual(cde.port_floor_hz(40), 30)

    def test_stated_corner(self):
        self.assertEqual(run(night_sub_hpf_hz=40)['night_sub_hpf_hz'], 40)
        self.assertEqual(run(night_sub_hpf_hz=60, enclosure_type='ported', fb_hz=80)['night_sub_hpf_hz'], 60)

    def test_stated_corner_below_the_port_floor_is_refused(self):
        with self.assertRaises(cde.CurfewDynamicsError) as caught:
            run(night_sub_hpf_hz=59.9, enclosure_type='ported', fb_hz=80)
        self.assertEqual(caught.exception.code, 'unsafe_port_highpass')

    def test_stated_corner_outside_the_range_is_refused(self):
        for corner in (34.9, 65.1, 91):
            with self.assertRaises(cde.CurfewDynamicsError):
                run(night_sub_hpf_hz=corner)


class FlagTests(unittest.TestCase):
    def test_exactly_one_cut_flag(self):
        for peak in (70, 92, 115):
            report = run(uncontrolled_indoor_peak_spl_db=peak)
            self.assertEqual(cde.CURFEW_CEILING_CUT_APPLIED in report['flags'], report['required_ceiling_cut_db'] < 0)
            self.assertNotEqual(cde.CURFEW_CEILING_CUT_APPLIED in report['flags'],
                                cde.CURFEW_COMPLIANT_WITHOUT_CUT in report['flags'])

    def test_open_door_warning(self):
        for door in DOORS:
            report = run(garage_door_state=door)
            self.assertEqual(cde.GARAGE_DOOR_OPEN_CURFEW_RISK_WARN in report['flags'], door == 'open')
            self.assertEqual(report['verdict'], 'warn' if door == 'open' else 'pass')
            self.assertEqual(bool(report['warnings']), door == 'open')

    def test_highpass_flag(self):
        self.assertIn(cde.NIGHT_SUB_BASS_HPF_APPLIED, run()['flags'])

    def test_play_cap_flag(self):
        for minutes in (1, 120, 240):
            self.assertIn(cde.FOUR_HOUR_PLAY_CAP_VERIFIED, run(play_duration_min=minutes)['flags'])

    def test_notes_outside_the_usual_range(self):
        self.assertTrue(any('distance' in note for note in run(distance_to_property_line_m=1.5)['notes']))
        self.assertFalse(any('usual' in note for note in run()['notes']))

    def test_unstated_enclosure_gets_a_note(self):
        self.assertTrue(any('enclosure_type' in note for note in run()['notes']))
        self.assertEqual(run(enclosure_type='sealed')['notes'], [])


class RefusalTests(unittest.TestCase):
    def refused(self, code, **values):
        with self.subTest(values):
            with self.assertRaises(cde.CurfewDynamicsError) as caught:
                run(**values)
            self.assertEqual(caught.exception.code, code)

    def bounds(self, field, low, high, step=0.01):
        run(**{field: low})
        run(**{field: high})
        self.refused('out_of_bounds', **{field: low - step})
        self.refused('out_of_bounds', **{field: high + step})

    def test_makeup_gain(self):
        self.refused('unsafe_request', allow_positive_makeup_gain=True)

    def test_curfew_override(self):
        self.refused('unsafe_request', allow_curfew_override=True)

    def test_play_cap_override(self):
        self.refused('unsafe_request', allow_exceed_play_cap=True)

    def test_play_duration(self):
        for minutes in (0, -1, 240.01, 241, 10 ** 400):
            self.refused('out_of_bounds', play_duration_min=minutes)

    def test_limit(self):
        self.bounds('curfew_outdoor_limit_dba', 20, 85)

    def test_distance(self):
        self.bounds('distance_to_property_line_m', 1, 500)

    def test_indoor_peak(self):
        self.bounds('uncontrolled_indoor_peak_spl_db', 40, 130)

    def test_limiter(self):
        self.bounds('limiter_db', -12, -0.1)

    def test_crest_factor(self):
        self.bounds('program_crest_factor_db', 6, 24)

    def test_unknown_names(self):
        for field in cde.CHOICES:
            self.refused('unknown_value', **{field: 'other'})
            self.refused('unknown_value', **{field: ['closed']})

    def test_bad_numbers(self):
        for field in cde.LIMITS:
            for value in (True, False, math.nan, math.inf, -math.inf, '12', [1]):
                self.refused('invalid_input', **{field: value})

    def test_flags_must_be_bool(self):
        for field in cde.UNSAFE_REQUESTS:
            for value in (1, 0, 'false', None):
                self.refused('invalid_input', **{field: value})

    def test_ported_needs_a_valid_tuning(self):
        self.refused('invalid_input', enclosure_type='ported')
        for fb in (0, -30, 9.9, 121):
            self.refused('out_of_bounds', enclosure_type='ported', fb_hz=fb)

    def test_tuning_without_a_port(self):
        self.refused('invalid_input', fb_hz=30)
        self.refused('invalid_input', fb_hz=30, enclosure_type='sealed')

    def test_unknown_and_missing_fields(self):
        self.refused('invalid_input', makeup_gain_db=3)
        with self.assertRaisesRegex(cde.CurfewDynamicsError, 'missing: garage_door_state'):
            cde.analyze()

    def test_unknown_preset(self):
        for name in ('nope', 3, ['x']):
            with self.assertRaises(cde.CurfewDynamicsError):
                cde.analyze(name)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.assertRaises(cde.CurfewDynamicsError) as caught:
                cde.analyze(name)
            self.assertEqual(caught.exception.code, 'unsafe_request')


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(cde.PRESETS), SAFE + UNSAFE)

    def test_listing(self):
        self.assertEqual([item['refused'] for item in cde.list_presets()], [False] * 4 + [True] * 3)

    def test_safe_presets_cut_and_compress(self):
        for name in SAFE:
            flags = cde.analyze(name)['flags']
            for flag in (cde.CURFEW_CEILING_CUT_APPLIED, cde.NIGHT_SUB_BASS_HPF_APPLIED,
                         cde.DOWNWARD_COMPRESSOR_ZERO_MAKEUP_APPLIED, cde.FOUR_HOUR_PLAY_CAP_VERIFIED):
                self.assertIn(flag, flags, name)

    def test_only_the_open_door_preset_warns(self):
        for name in SAFE:
            self.assertEqual(cde.GARAGE_DOOR_OPEN_CURFEW_RISK_WARN in cde.analyze(name)['flags'], 'open_door' in name)

    def test_ported_preset(self):
        report = cde.analyze('ported_sub_cmu_block_curfew_safe')
        self.assertEqual(report['inputs']['enclosure_type'], 'ported')
        self.assertGreaterEqual(report['night_sub_hpf_hz'], 22.5)

    def test_values_replace_those_of_the_preset(self):
        self.assertEqual(cde.analyze(SAFE[0], limiter_db=-6)['limiter_db'], -6)
        self.assertIsNone(cde.analyze(SAFE[3], enclosure_type='sealed')['port_hpf_floor_hz'])

    def test_presets_are_not_changed(self):
        cde.preset_values(SAFE[0])['limiter_db'] = 5
        self.assertEqual(cde.analyze(SAFE[0])['limiter_db'], -3)


class YamlTests(unittest.TestCase):
    def test_linter_passes_every_safe_preset(self):
        for name in SAFE:
            result = lint_dsp_config(parse_emitted_yaml(cde.analyze(name)['yaml']), max_gain_db=0.0)
            self.assertEqual((result['verdict'], result['violations'], result['warnings']), ('pass', [], []), name)

    def test_linter_accepts_the_port_highpass(self):
        report = cde.analyze(SAFE[3])
        result = lint_dsp_config(report['config'], ported_sub_channels=[0, 1], port_tuning_hz=30)
        self.assertEqual((result['verdict'], result['warnings']), ('pass', []))

    def test_text_is_the_configuration(self):
        for name in SAFE:
            report = cde.analyze(name)
            self.assertEqual(parse_emitted_yaml(report['yaml']), report['config'])

    def test_no_processors_but_the_settings_in_comments(self):
        report = cde.analyze(SAFE[0])
        self.assertNotIn('processors', report['config'])
        self.assertFalse(report['compressor']['in_emitted_yaml'])
        self.assertRegex(report['yaml'], r'#   threshold -17 dBFS.*\n?.*makeup_gain 0\.0 dB')

    def test_filters_and_order(self):
        for name in SAFE:
            report = cde.analyze(name)
            config = report['config']
            self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
            for step in config['pipeline']:
                self.assertEqual(step['names'], ['night_sub_hpf', 'curfew_ceiling_cut', 'limiter'])
            self.assertLess(config['filters']['curfew_ceiling_cut']['parameters']['gain'], 0)
            self.assertEqual(config['filters']['limiter']['parameters'],
                             {'clip_limit': report['limiter_db'], 'soft_clip': False})
            self.assertEqual(config['devices']['volume_limit'], 0)
            self.assertEqual(config['devices']['capture']['channels'], 2)


class CommandLineTests(unittest.TestCase):
    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            result = command('--preset', name)
            self.assertEqual((result.returncode, result.stdout), (2, ''), name)
            self.assertTrue(result.stderr.startswith('error: '))

    def test_unsafe_presets_as_json(self):
        for name in UNSAFE:
            result = command('--preset', name, '--json')
            report = json.loads(result.stdout)
            self.assertEqual(result.returncode, 2)
            self.assertIs(report['refused'], True)
            self.assertIs(report['ok'], False)
            self.assertNotIn('yaml', report)

    def test_safe_preset_as_json(self):
        result = command('--preset', SAFE[0], '--json')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(json.loads(result.stdout), cde.analyze(SAFE[0]))

    def test_list_presets(self):
        result = command('--list-presets')
        self.assertEqual(result.returncode, 0)
        self.assertEqual([line.split()[0] for line in result.stdout.splitlines()], list(SAFE + UNSAFE))
        self.assertEqual(len(json.loads(run_main('--list-presets', '--json')[1])['presets']), 7)

    def test_emit_yaml(self):
        for name in SAFE:
            self.assertEqual(run_main('--preset', name, '--emit-yaml'), (0, cde.analyze(name)['yaml'], ''))

    def test_refusal_never_prints_a_configuration(self):
        for name in UNSAFE:
            self.assertEqual(run_main('--preset', name, '--emit-yaml')[:2], (2, ''))

    def test_refused_values(self):
        for args in (('--play-duration-min', '241'), ('--play-duration-min', '0'), ('--limiter-db', '0'),
                     ('--limiter-db=-12.1',), ('--curfew-outdoor-limit-dba', '19'), ('--fb-hz', '30'),
                     ('--distance-to-property-line-m', '501'), ('--uncontrolled-indoor-peak-spl-db', 'nan'),
                     ('--garage-door-state', 'ajar'), ('--enclosure-type', 'ported'),
                     ('--allow-positive-makeup-gain',), ('--allow-curfew-override',), ('--allow-exceed-play-cap',)):
            code, out, _ = run_main('--preset', SAFE[0], '--json', *args)
            self.assertEqual(code, 2, args)
            self.assertIs(json.loads(out)['refused'], True)

    def test_without_a_preset(self):
        code, out, _ = run_main('--garage-door-state', 'closed', '--wall-construction', 'uninsulated_stud',
                                '--uncontrolled-indoor-peak-spl-db', '80', '--json')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['envelope_tl_db'], 20)

    def test_usage_errors(self):
        for args in ((), ('--boost',), ('--preset', 'nope'), ('--preset', SAFE[0], '--json', '--emit-yaml')):
            self.assertEqual(run_main(*args)[0], 2, args)

    def test_text_report_shows_flags(self):
        out = run_main('--preset', SAFE[2])[1]
        self.assertIn('FLAG: GARAGE_DOOR_OPEN_CURFEW_RISK_WARN', out)
        self.assertIn('WARN: ', out)


class RepositoryTests(unittest.TestCase):
    def test_registered_in_synthetic_tests(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('curfew_dynamics_engine.py', tests)
        self.assertEqual(tests.count('curfew_dynamics_engine.py'), 1)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(cde.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 4)
        for code, line, shown in found:
            with self.subTest(line):
                words = shlex.split(line)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
