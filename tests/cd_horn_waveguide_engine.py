"""Tests of the CD horn pattern-control and cut-only mass-rolloff EQ engine. Synthetic: no sound, device or network."""
import ast
import contextlib
import io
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
from garage_audio import cd_horn_waveguide_engine as cd
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.cd_horn_waveguide_engine'
DOC = ROOT / 'docs' / 'cd-horn-waveguide-engine.md'
ECONOWAVE = 'econowave_90x50_1600hz_optimal'
PATTERN = 'pa_90x60_high_di_1200hz_pattern_warn'
WIDE = 'wide_120x60_shallow_mouth_garage_coverage'
CLAMPED = 'heavy_diaphragm_low_fmb_clamped_cut'
SAFE = (ECONOWAVE, PATTERN, WIDE, CLAMPED)
UNSAFE = ('unsafe_positive_cd_highshelf_boost', 'unsafe_crossover_600hz')


def inputs(**changes):
    return {**cd.preset_inputs(ECONOWAVE), **changes}


def config_of(value):
    return parse_emitted_yaml(cd.analyze(value)['yaml'])


def lint(config):
    return lint_dsp_config(config, speaker_mode='biamp', tweeter_channels=[2, 3], tweeter_hpf_floor_hz=800.0)


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cd.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class DirectivityTests(unittest.TestCase):
    def test_factor(self):
        self.assertAlmostEqual(cd.directivity_factor(90, 50), 41253 / 4500)

    def test_index_formula(self):
        for h, v in ((90, 50), (90, 60), (120, 60), (60, 40), (20, 15), (180, 180)):
            self.assertAlmostEqual(cd.directivity_index_db(h, v), 10 * math.log10(41253 / (h * v)))

    def test_index_known_value(self):
        self.assertAlmostEqual(cd.directivity_index_db(90, 50), 9.622, places=3)

    def test_half_the_angle_adds_3_db(self):
        self.assertAlmostEqual(cd.directivity_index_db(45, 60) - cd.directivity_index_db(90, 60), 3.0103, places=4)

    def test_index_does_not_depend_on_the_axis(self):
        self.assertEqual(cd.directivity_index_db(90, 40), cd.directivity_index_db(40, 90))

    def test_report_has_both(self):
        report = cd.analyze(WIDE)
        self.assertAlmostEqual(report['directivity_factor'], 41253 / 7200, places=4)
        self.assertAlmostEqual(report['directivity_index_db'], 7.5814, places=3)


class PatternControlTests(unittest.TestCase):
    def test_formula(self):
        for mouth, angle in ((0.305, 90), (0.36, 120), (0.152, 50), (2.0, 20)):
            self.assertAlmostEqual(cd.pattern_control_hz(mouth, angle),
                                   343.0 / (mouth * math.sin(math.radians(angle / 2))))

    def test_known_value(self):
        self.assertAlmostEqual(cd.pattern_control_hz(0.343, 180), 1000.0)

    def test_double_width_halves_the_cutoff(self):
        self.assertAlmostEqual(cd.pattern_control_hz(0.3, 90), 2 * cd.pattern_control_hz(0.6, 90))

    def test_narrow_coverage_needs_a_larger_mouth(self):
        self.assertGreater(cd.pattern_control_hz(0.3, 60), cd.pattern_control_hz(0.3, 90))

    def test_report_uses_width_and_height(self):
        report = cd.analyze(ECONOWAVE)
        self.assertAlmostEqual(report['pattern_control_h_hz'], 343 / (0.305 * math.sin(math.radians(45))), places=3)
        self.assertAlmostEqual(report['pattern_control_v_hz'], 343 / (0.152 * math.sin(math.radians(25))), places=3)

    def test_flag_below_the_cutoff(self):
        report = cd.analyze(inputs(mouth_width_m=0.25))
        self.assertIn(cd.HORN_LOSES_PATTERN_CONTROL_BELOW_XO, report['flags'])
        self.assertFalse(report['horizontal_control_at_crossover'])

    def test_no_flag_exactly_at_the_cutoff(self):
        cutoff = cd.pattern_control_hz(0.305, 90)
        self.assertNotIn(cd.HORN_LOSES_PATTERN_CONTROL_BELOW_XO, cd.analyze(inputs(crossover_hz=cutoff))['flags'])
        self.assertIn(cd.HORN_LOSES_PATTERN_CONTROL_BELOW_XO,
                      cd.analyze(inputs(crossover_hz=cutoff - 0.01))['flags'])

    def test_vertical_loss_is_reported_without_a_flag(self):
        report = cd.analyze(ECONOWAVE)
        self.assertFalse(report['vertical_control_at_crossover'])
        self.assertIn(cd.CD_HORN_OPTIMAL, report['flags'])


class RolloffTests(unittest.TestCase):
    def test_one_octave(self):
        self.assertAlmostEqual(cd.mass_rolloff_db(7000, 3500), 6.0206)

    def test_formula(self):
        self.assertAlmostEqual(cd.mass_rolloff_db(13000, 3500), 6.0206 * math.log2(13000 / 3500))

    def test_doubling_the_ratio_adds_6_db(self):
        for upper in (4000, 6000, 9000):
            self.assertAlmostEqual(cd.mass_rolloff_db(2 * upper, 3000) - cd.mass_rolloff_db(upper, 3000), 6.0206)

    def test_shelf_mirrors_the_rolloff(self):
        report = cd.analyze(ECONOWAVE)
        self.assertEqual(report['cd_shelf_cut_db'], -report['rolloff_db'])
        self.assertEqual(report['uncompensated_rolloff_db'], 0)

    def test_shelf_is_clamped(self):
        report = cd.analyze(CLAMPED)
        self.assertGreater(report['rolloff_db'], 12)
        self.assertEqual(report['cd_shelf_cut_db'], -12)
        self.assertAlmostEqual(report['uncompensated_rolloff_db'], report['rolloff_db'] - 12, places=3)
        self.assertIn(cd.CD_ROLLOFF_CLAMPED_TO_MAX_CUT, report['flags'])

    def test_clamp_follows_max_cut(self):
        self.assertEqual(cd.analyze(inputs(max_cd_cut_db=-6))['cd_shelf_cut_db'], -6)
        deep = cd.analyze({**cd.preset_inputs(CLAMPED), 'max_cd_cut_db': -18})
        self.assertNotIn(cd.CD_ROLLOFF_CLAMPED_TO_MAX_CUT, deep['flags'])
        self.assertAlmostEqual(deep['cd_shelf_cut_db'], -deep['rolloff_db'])

    def test_cut_function_never_boosts(self):
        for rolloff in (-3, 0, 5, 30):
            for limit in (-24, -12, 0):
                self.assertLessEqual(cd.cd_shelf_cut_db(rolloff, limit), 0)

    def test_max_cut_zero_leaves_the_shelf_out(self):
        report = cd.analyze(inputs(max_cd_cut_db=0))
        self.assertNotIn(cd.CD_CUT_ONLY_SHELF_ACTIVE, report['flags'])
        self.assertIn(cd.CD_ROLLOFF_CLAMPED_TO_MAX_CUT, report['flags'])
        self.assertNotIn('Lowshelf', report['yaml'])

    def test_predicted_hump(self):
        for name in SAFE:
            report = cd.analyze(name)
            self.assertTrue(2 < report['residual_peak_db'] < 4, name)
            self.assertTrue(report['inputs']['crossover_hz'] < report['residual_peak_hz']
                            < report['inputs']['upper_target_hz'], name)


class SensitivityTests(unittest.TestCase):
    def test_effective_sensitivity_margin_and_pad(self):
        for name in SAFE:
            report = cd.analyze(name)
            given = report['inputs']
            self.assertAlmostEqual(report['effective_horn_sens_db'],
                                   given['driver_sens_db_1w1m'] + report['cd_shelf_cut_db'], places=3)
            self.assertAlmostEqual(report['sensitivity_margin_db'],
                                   report['effective_horn_sens_db'] - given['woofer_sens_db_1w1m'], places=3)
            self.assertAlmostEqual(report['level_match_pad_db'], -report['sensitivity_margin_db'])

    def test_pad_never_boosts(self):
        for margin in (-20, -0.1, 0, 0.1, 20):
            self.assertLessEqual(cd.level_match_pad_db(margin), 0)
        self.assertEqual(math.copysign(1, cd.level_match_pad_db(0)), 1)

    def test_weak_horn_gets_no_pad_and_a_warning(self):
        report = cd.analyze(inputs(driver_sens_db_1w1m=100))
        self.assertLess(report['sensitivity_margin_db'], 0)
        self.assertEqual(report['level_match_pad_db'], 0)
        self.assertIn(cd.HORN_BELOW_WOOFER_SENS_WARN, report['flags'])
        self.assertNotIn(cd.HORN_SENSITIVITY_SURPLUS_OK, report['flags'])
        self.assertNotIn('horn_level_match', report['yaml'])
        self.assertEqual(report['verdict'], 'warn')

    def test_equal_sensitivity_is_ok(self):
        report = cd.analyze(inputs(driver_sens_db_1w1m=105, woofer_sens_db_1w1m=93, max_cd_cut_db=-12,
                                   mass_breakpoint_hz=2500))
        self.assertEqual(report['sensitivity_margin_db'], 0)
        self.assertIn(cd.HORN_SENSITIVITY_SURPLUS_OK, report['flags'])


class FlagTests(unittest.TestCase):
    def test_optimal_presets(self):
        for name in (ECONOWAVE, WIDE):
            report = cd.analyze(name)
            self.assertEqual(report['flags'], [cd.CD_CUT_ONLY_SHELF_ACTIVE, cd.HORN_SENSITIVITY_SURPLUS_OK,
                                               cd.CD_HORN_OPTIMAL])
            self.assertEqual(report['verdict'], 'pass')

    def test_pattern_preset(self):
        self.assertEqual(cd.analyze(PATTERN)['flags'], [
            cd.CD_CUT_ONLY_SHELF_ACTIVE, cd.HORN_LOSES_PATTERN_CONTROL_BELOW_XO, cd.HORN_SENSITIVITY_SURPLUS_OK])

    def test_clamped_preset(self):
        self.assertEqual(cd.analyze(CLAMPED)['flags'], [
            cd.CD_CUT_ONLY_SHELF_ACTIVE, cd.CD_ROLLOFF_CLAMPED_TO_MAX_CUT, cd.HORN_SENSITIVITY_SURPLUS_OK])

    def test_optimal_excludes_every_warning(self):
        for changes in ({'mouth_width_m': 0.2}, {'max_cd_cut_db': -6}, {'driver_sens_db_1w1m': 95}):
            report = cd.analyze(inputs(**changes))
            self.assertNotIn(cd.CD_HORN_OPTIMAL, report['flags'])
            self.assertEqual(report['verdict'], 'warn')


class RefusalTests(unittest.TestCase):
    def refused(self, code='unsafe_request', **changes):
        with self.assertRaises(cd.CdHornError) as caught:
            cd.analyze(inputs(**changes))
        self.assertEqual(caught.exception.code, code)
        self.assertIn(next(iter(changes)), caught.exception.message)
        # The command line refuses the same value.
        field, value = next(iter(changes.items()))
        if type(value) in (int, float):
            code, out, err = run_main('--preset', ECONOWAVE, f"--{field.replace('_', '-')}={value!r}")
            self.assertEqual((code, out), (2, ''))
            self.assertIn(field, err)

    def accepted(self, **changes):
        report = cd.analyze(inputs(**changes))
        self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_positive_boost(self):
        self.refused(allow_positive_cd_boost=True)
        self.refused('invalid_input', allow_positive_cd_boost='yes')

    def test_crossover_below_800(self):
        for value in (799.999, 600, 0, -1000):
            self.refused(crossover_hz=value)

    def test_crossover_of_exactly_800(self):
        self.accepted(crossover_hz=800)

    def test_breakpoint_not_above_the_crossover(self):
        for value in (1600, 1599, 1000, -1):
            self.refused(mass_breakpoint_hz=value)
        self.accepted(mass_breakpoint_hz=1600.1)

    def test_breakpoint_not_below_the_upper_target(self):
        for value in (13000, 14000):
            self.refused(mass_breakpoint_hz=value)
        self.accepted(mass_breakpoint_hz=12999)

    def test_upper_target(self):
        for value in (22000.1, 30000):
            self.refused(upper_target_hz=value)
        self.accepted(upper_target_hz=22000)

    def test_horizontal_coverage(self):
        for value in (19.9, 180.1, 0, -90):
            self.refused(nominal_h_deg=value)
        for value in (20, 180):
            self.accepted(nominal_h_deg=value)

    def test_vertical_coverage(self):
        for value in (14.9, 180.1, 0):
            self.refused(nominal_v_deg=value)
        for value in (15, 180):
            self.accepted(nominal_v_deg=value)

    def test_mouth_width(self):
        for value in (0, -0.1, 2.001):
            self.refused(mouth_width_m=value)
        for value in (0.01, 2.0):
            self.accepted(mouth_width_m=value)

    def test_mouth_height(self):
        for value in (0, -0.1, 2.001):
            self.refused(mouth_height_m=value)
        for value in (0.01, 2.0):
            self.accepted(mouth_height_m=value)

    def test_shelf_q(self):
        for value in (0, -0.5, 0.7072, 1.0):
            self.refused(shelf_q=value)
        for value in (0.1, 0.7071):
            self.accepted(shelf_q=value)

    def test_max_cut(self):
        for value in (0.1, 6, -24.1):
            self.refused(max_cd_cut_db=value)
        for value in (0, -18, -24):
            self.accepted(max_cd_cut_db=value)

    def test_deepest_cut_lints_clean(self):
        report = cd.analyze(inputs(crossover_hz=800, mass_breakpoint_hz=1000, upper_target_hz=22000, max_cd_cut_db=-24))
        self.assertEqual(report['cd_shelf_cut_db'], -24)
        self.assertEqual(report['lint']['verdict'], 'pass')

    def test_limiter(self):
        for value in (0, -0.09, 1, -12.1):
            self.refused(limiter_db=value)
        for value in (-0.1, -12):
            self.accepted(limiter_db=value)

    def test_implausible_sensitivity(self):
        for value in (59, 131):
            self.refused(driver_sens_db_1w1m=value)
            self.refused(woofer_sens_db_1w1m=value)

    def test_not_finite(self):
        for field in cd.NUMBERS:
            for value in (math.nan, math.inf, -math.inf):
                self.refused('invalid_input', **{field: value})

    def test_not_a_number(self):
        for field in cd.NUMBERS:
            for value in ('90', None, True, [90], 10 ** 400):
                with self.subTest(field=field, value=type(value)), self.assertRaises(cd.CdHornError):
                    cd.validate(inputs(**{field: value}))

    def test_missing_and_unknown_fields(self):
        values = inputs()
        del values['crossover_hz']
        with self.assertRaisesRegex(cd.CdHornError, 'missing crossover_hz'):
            cd.validate(values)
        with self.assertRaisesRegex(cd.CdHornError, 'unknown field highshelf_db'):
            cd.validate(inputs(highshelf_db=6))
        for value in (None, [], 5):
            with self.assertRaises(cd.CdHornError):
                cd.validate(value)

    def test_name_cannot_inject_yaml(self):
        for name in ('x\nfilters:', '', 'a b', None):
            with self.assertRaises(cd.CdHornError):
                cd.analyze(inputs(), name)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.assertRaises(cd.UnsafeRequestError):
                cd.analyze(name)

    def test_unknown_preset(self):
        with self.assertRaises(cd.CdHornError) as caught:
            cd.analyze('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')


class ConfigTests(unittest.TestCase):
    def test_linter_is_clean_for_every_safe_preset(self):
        for name in SAFE:
            report = lint(config_of(name))
            self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []), name)

    def test_shelf_only_cuts(self):
        for name in SAFE:
            report, config = cd.analyze(name), config_of(name)
            shelf = config['filters']['cd_shelf_cut']['parameters']
            self.assertEqual(shelf['type'], 'Lowshelf')
            self.assertLessEqual(shelf['gain'], 0)
            self.assertLessEqual(shelf['q'], 0.7071)
            self.assertEqual(shelf['freq'], report['inputs']['mass_breakpoint_hz'])
            self.assertAlmostEqual(shelf['gain'], report['cd_shelf_cut_db'])

    def test_no_boost_and_no_highshelf_anywhere(self):
        for name in SAFE:
            config = config_of(name)
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                self.assertNotEqual(item['parameters'].get('type'), 'Highshelf')
            for row in config['mixers']['two_way']['mapping']:
                self.assertTrue(all(source['gain'] <= 0 for source in row['sources']))

    def test_no_output_exceeds_unity_at_any_frequency(self):
        grid = [20 * 1000 ** (index / 200) for index in range(201)]
        for name in SAFE:
            result = analyze_chain_response(config_of(name), frequencies_hz=grid)
            for channel in result['channels']:
                self.assertLessEqual(max(value for value in channel['magnitude_db'] if value is not None), 0.01, name)

    def test_horn_highpass(self):
        for name in SAFE:
            config = config_of(name)
            horn = next(step for step in config['pipeline'] if step.get('channels') == [2, 3])
            passes = [config['filters'][item]['parameters'] for item in horn['names']
                      if config['filters'][item]['parameters'].get('type') == 'Highpass']
            self.assertEqual(len(passes), 2)
            for item in passes:
                self.assertGreaterEqual(item['freq'], 800)
                self.assertEqual(item['freq'], cd.preset_inputs(name)['crossover_hz'])

    def test_crossover_is_6_db_down_on_both_sides(self):
        values = inputs(max_cd_cut_db=0, driver_sens_db_1w1m=95)       # neither shelf nor pad
        result = analyze_chain_response(config_of(values), frequencies_hz=[1600.0])
        for channel in result['channels']:
            self.assertAlmostEqual(channel['magnitude_db'][0], -6.02, places=1)

    def test_pad_is_a_cut(self):
        for name in SAFE:
            pad = config_of(name)['filters']['horn_level_match']
            self.assertEqual(pad['type'], 'Gain')
            self.assertLess(pad['parameters']['gain'], 0)

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            config, seen = config_of(name), []
            for step in config['pipeline'][1:]:
                seen += step['channels']
                self.assertEqual(step['names'][-1], 'limiter')
            self.assertEqual(sorted(seen), [0, 1, 2, 3])
            self.assertTrue(-12 <= config['filters']['limiter']['parameters']['clip_limit'] <= -0.1)

    def test_every_filter_is_used(self):
        for name in SAFE:
            config = config_of(name)
            used = {item for step in config['pipeline'][1:] for item in step['names']}
            self.assertEqual(set(config['filters']), used)

    def test_audit_finds_a_broken_configuration(self):
        for name, field, value in (('cd_shelf_cut', 'gain', 3.0), ('cd_shelf_cut', 'q', 1.0),
                                   ('horn_highpass_1', 'freq', 500.0), ('horn_level_match', 'gain', 1.0),
                                   ('limiter', 'clip_limit', 0.0)):
            config = config_of(ECONOWAVE)
            config['filters'][name]['parameters'][field] = value
            self.assertTrue(cd.audit_config(config)[1], (name, field))

    def test_shelf_response(self):
        low, corner, high = cd.shelf_response(config_of(ECONOWAVE), [50.0, 3500.0, 20000.0])
        self.assertAlmostEqual(low, -11.4, places=1)
        self.assertAlmostEqual(corner, -5.7, places=1)
        self.assertAlmostEqual(high, 0.0, places=1)

    def test_emit_helper(self):
        self.assertEqual(cd.emit_camilladsp_yaml(WIDE), cd.analyze(WIDE)['yaml'])

    def test_deterministic(self):
        self.assertEqual(cd.analyze(ECONOWAVE), cd.analyze(ECONOWAVE))


class CliTests(unittest.TestCase):
    def test_json(self):
        for name in SAFE:
            code, out, err = cli('--preset', name, '--json')
            self.assertEqual((code, err), (0, ''))
            self.assertEqual(json.loads(out), cd.analyze(name))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual(code, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], [*SAFE, *UNSAFE])

    def test_list_presets_json(self):
        code, out, _ = run_main('--list-presets', '--json')
        self.assertEqual(code, 0)
        self.assertEqual([item['name'] for item in json.loads(out)['presets'] if item['refused']], list(UNSAFE))

    def test_emit_yaml(self):
        for name in SAFE:
            code, out, err = cli('--preset', name, '--emit-yaml')
            self.assertEqual((code, err), (0, ''))
            report = lint(parse_emitted_yaml(out))
            self.assertEqual((report['violations'], report['warnings']), ([], []))

    def test_unsafe_presets_exit_2_without_a_traceback(self):
        for name in UNSAFE:
            for more in ((), ('--json',), ('--emit-yaml',)):
                code, out, err = cli('--preset', name, *more)
                self.assertEqual(code, 2)
                self.assertTrue(err.startswith('error: '))
                self.assertNotIn('Traceback', err)
                self.assertNotIn('filters:', out)

    def test_unknown_preset_exits_2(self):
        code, out, err = cli('--preset', 'nope')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('preset: must be one of', err)

    def test_json_error(self):
        code, out, _ = run_main('--preset', UNSAFE[1], '--json')
        self.assertEqual((code, json.loads(out)['error']['code']), (2, 'unsafe_request'))

    def test_direct_inputs(self):
        args = [part for field, value in inputs().items() for part in (f"--{field.replace('_', '-')}", str(value))]
        code, out, _ = run_main(*args, '--json')
        self.assertEqual(code, 0)
        report, preset = json.loads(out), cd.analyze(ECONOWAVE)
        self.assertEqual(report['name'], 'custom')
        self.assertEqual(report['inputs'], preset['inputs'])

    def test_a_changed_preset_is_renamed(self):
        code, out, _ = run_main('--preset', ECONOWAVE, '--limiter-db', '-3', '--json')
        self.assertEqual((code, json.loads(out)['name']), (0, ECONOWAVE + '_modified'))
        self.assertEqual(json.loads(out)['inputs']['limiter_db'], -3)

    def test_boost_option_exits_2(self):
        self.assertEqual(run_main('--preset', ECONOWAVE, '--allow-positive-cd-boost')[0], 2)

    def test_usage_errors(self):
        for args in ((), ('--json',), ('--boost',), ('--preset', ECONOWAVE, '--json', '--emit-yaml'),
                     ('--preset', ECONOWAVE, '--shelf-q', 'x'), ('--crossover-hz', '1600'),
                     ('--list-presets', '--preset', ECONOWAVE)):
            self.assertEqual(run_main(*args)[0], 2, args)


class RepositoryTests(unittest.TestCase):
    def test_registered_once(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('cd_horn_waveguide_engine.py', tests)
        self.assertEqual(tests.count('cd_horn_waveguide_engine.py'), 1)
        place = tests.index('group_delay_advisor.py')
        self.assertEqual(tests[place:place + 3],
                         ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(cd.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_guide_exists(self):
        self.assertTrue(DOC.is_file())
        self.assertNotIn('discussions', DOC.read_text(encoding='utf-8').lower())

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 6)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command.replace('\\\n', ' '))
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
