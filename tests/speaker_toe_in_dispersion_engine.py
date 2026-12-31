"""Speaker toe-in and dispersion engine: geometry, solver, cut-only output, refusals and command line. Synthetic."""
import ast
import contextlib
import io
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

from garage_audio import speaker_toe_in_dispersion_engine as toe
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / 'docs/speaker-toe-in-dispersion-engine.md'
MODULE = 'garage_audio.speaker_toe_in_dispersion_engine'
SAFE = [name for name in toe.PRESETS if not name.startswith('unsafe_')]
UNSAFE = [name for name in toe.PRESETS if name.startswith('unsafe_')]
CROSS, STRAIGHT = 'cross_axis_45deg_time_intensity_workshop', 'straight_ahead_0deg_stereo_collapse_warn'
NARROW, LARGE = 'narrow_60deg_horn_on_axis_trimmed', 'large_10in_woofer_beaming_mismatch_warn'
PORTED = 'ported_35hz_cross_axis_two_car_garage'
NOT_NUMBERS = (True, float('nan'), float('inf'), float('-inf'), '3', [3], {}, 10 ** 400)


def run(*args):
    """(status, stdout, stderr) of a command in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = toe.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def shell(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60)


class Case(unittest.TestCase):
    def refused(self, start, **values):
        with self.assertRaises(toe.ToeInError) as caught:
            toe.analyze(**values)
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))


class Geometry(Case):
    def test_distances_by_hand(self):
        spot = toe.evaluate_spot(0, 6, 4, 0, 90)            # 3-4-5 triangles
        self.assertAlmostEqual(spot['left']['distance_m'], 5)
        self.assertAlmostEqual(spot['right']['distance_m'], 5)

    def test_distances_off_center(self):
        spot = toe.evaluate_spot(-1.5, 3, 2, 0, 90)
        self.assertAlmostEqual(spot['left']['distance_m'], 2)
        self.assertAlmostEqual(spot['right']['distance_m'], math.sqrt(13))

    def test_angle_straight_ahead(self):
        spot = toe.evaluate_spot(0, 4, 2, 0, 90)
        self.assertAlmostEqual(spot['left']['off_axis_deg'], 45)
        self.assertAlmostEqual(spot['right']['off_axis_deg'], 45)

    def test_toe_in_turns_both_inward(self):
        spot = toe.evaluate_spot(0, 4, 2, 45, 90)
        self.assertAlmostEqual(spot['left']['off_axis_deg'], 0)
        self.assertAlmostEqual(spot['right']['off_axis_deg'], 0)

    def test_toe_in_convention_off_center(self):
        spot = toe.evaluate_spot(-1.5, 3, 3, 30, 90)
        self.assertAlmostEqual(spot['left']['off_axis_deg'], 30)     # straight ahead of the left speaker
        self.assertAlmostEqual(spot['right']['off_axis_deg'], 15)    # 45 degrees across

    def test_angle_outside_of_the_speakers(self):
        spot = toe.evaluate_spot(-3, 2, 2, 20, 90)          # 45 degrees outward, aimed 20 inward
        self.assertAlmostEqual(spot['left']['off_axis_deg'], 65)

    def test_level_is_off_axis_plus_distance(self):
        spot = toe.evaluate_spot(0, 6, 4, 0, 90)
        theta = math.degrees(math.atan2(3, 4))
        self.assertAlmostEqual(spot['left']['level_db'], -6 * (theta / 45) ** 2 - 20 * math.log10(5))

    def test_imbalance_by_hand(self):
        spot = toe.evaluate_spot(-1.5, 3, 3, 0, 90)          # 0 and 45 degrees, 3 and 3 * sqrt(2) m
        self.assertAlmostEqual(spot['lr_imbalance_db'], 6 + 20 * math.log10(math.sqrt(2)))
        self.assertEqual(spot['louder_speaker'], 'left')

    def test_arrival_delta(self):
        spot = toe.evaluate_spot(-1.5, 3, 4, 0, 90)          # 4 and 5 m
        self.assertAlmostEqual(spot['arrival_delta_ms'], 1000 / 343)

    def test_toe_in_never_changes_arrival(self):
        self.assertEqual({toe.evaluate_spot(1, 3, 3, angle, 90)['arrival_delta_ms'] for angle in (0, 30, 60)},
                         {toe.evaluate_spot(1, 3, 3, 0, 90)['arrival_delta_ms']})

    def test_center_is_balanced(self):
        for angle in (0, 17, 45, 60):
            spot = toe.evaluate_spot(0, 3, 2.5, angle, 90)
            self.assertEqual((spot['lr_imbalance_db'], spot['arrival_delta_ms'], spot['louder_speaker']), (0, 0, 'equal'))

    def test_sides_mirror(self):
        left, right = (toe.evaluate_spot(x, 3, 2.5, 33, 80) for x in (-1.2, 1.2))
        self.assertAlmostEqual(left['left']['level_db'], right['right']['level_db'])
        self.assertAlmostEqual(left['right']['off_axis_deg'], right['left']['off_axis_deg'])

    def test_no_walk(self):
        report = toe.analyze(lateral_walk_m=0)
        self.assertEqual(report['worst_off_center_imbalance_db'], 0)
        self.assertEqual(report['recommended_toe_in_deg'], toe.solve_toe_in(3, 2.5, 0, 90)['allowed_from_deg'])


class Attenuation(Case):
    def test_on_axis(self):
        self.assertEqual(toe.off_axis_db(0, 90), 0)

    def test_half_beamwidth_is_6_db(self):
        for beam in (30, 60, 90, 120, 160):
            self.assertAlmostEqual(toe.off_axis_db(beam / 2, beam), -6)

    def test_quadratic(self):
        self.assertAlmostEqual(toe.off_axis_db(22.5, 90), -1.5)
        self.assertAlmostEqual(toe.off_axis_db(30, 120), -1.5)

    def test_sign_does_not_matter(self):
        self.assertEqual(toe.off_axis_db(-20, 90), toe.off_axis_db(20, 90))

    def test_never_below_24(self):
        for beam in (30, 60, 90, 160):
            for angle in range(0, 181):
                self.assertGreaterEqual(toe.off_axis_db(angle, beam), -24)
        self.assertAlmostEqual(toe.off_axis_db(180, 30), -24, 6)

    def test_monotonic(self):
        values = [toe.off_axis_db(angle, 60) for angle in range(0, 120)]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_smooth_knee(self):
        knee, step = 45 * math.sqrt(3), 1e-4
        self.assertAlmostEqual(toe.off_axis_db(knee, 90), -18)
        below = (toe.off_axis_db(knee, 90) - toe.off_axis_db(knee - step, 90)) / step
        above = (toe.off_axis_db(knee + step, 90) - toe.off_axis_db(knee, 90)) / step
        self.assertAlmostEqual(below, above, 4)

    def test_bad_angle(self):
        with self.assertRaises(toe.ToeInError):
            toe.off_axis_db(float('nan'), 90)


class Solver(Case):
    ROOMS = ((3, 2.5, 1.5, 90), (4, 3.5, 2, 90), (3.5, 3, 1, 60), (2, 4, 3, 120), (6, 3, 2, 100))

    def test_range_and_center_rolloff(self):
        for room in self.ROOMS:
            found = toe.solve_toe_in(*room)
            self.assertIn(found['recommended_toe_in_deg'], range(56))
            self.assertLessEqual(found['center_rolloff_db'], 3.0)

    def test_matches_brute_force(self):
        for spacing, distance, walk, beam in self.ROOMS:
            options = []
            for angle in range(56):
                center = toe.evaluate_spot(0, spacing, distance, angle, beam)
                if abs(center['left']['off_axis_db']) <= 3:
                    worst = max(toe.evaluate_spot(x, spacing, distance, angle, beam)['lr_imbalance_db'] for x in (-walk, walk))
                    options.append((round(worst, 8), angle))
            self.assertEqual(toe.solve_toe_in(spacing, distance, walk, beam)['recommended_toe_in_deg'], min(options)[1])

    def test_never_worse_than_an_allowed_straight_ahead(self):
        found = toe.solve_toe_in(2, 6, 1, 120)
        self.assertEqual(found['allowed_from_deg'], 0)
        self.assertLessEqual(found['best_worst_imbalance_db'], found['straight_ahead_worst_imbalance_db'])

    def test_improves_the_workshop(self):
        found = toe.solve_toe_in(3, 2.5, 1.5, 90)
        self.assertLess(found['best_worst_imbalance_db'], 1)
        self.assertGreater(found['straight_ahead_worst_imbalance_db'], 10)

    def test_tie_takes_the_smallest_angle(self):
        found = toe.solve_toe_in(2, 6, 0, 120)
        self.assertEqual((found['recommended_toe_in_deg'], found['best_worst_imbalance_db']), (0, 0))

    def test_impossible_center(self):
        found = toe.solve_toe_in(12, 1, 1.5, 30)             # the center is 80 degrees across
        self.assertIsNone(found['recommended_toe_in_deg'])
        self.assertIn('none keeps the center', run('--spacing', '12', '--distance', '1', '--waveguide', '30')[1])

    def test_recommendation_does_not_depend_on_the_toe_in(self):
        self.assertEqual(*(toe.analyze_preset(name)['recommended_toe_in_deg'] for name in (CROSS, STRAIGHT)))

    def test_applying_the_recommendation(self):
        best = toe.analyze_preset(CROSS)
        report = toe.analyze_preset(CROSS, toe_in_deg=best['recommended_toe_in_deg'])
        self.assertEqual(report['worst_off_center_imbalance_db'], best['solver']['best_worst_imbalance_db'])


class Woofer(Case):
    def test_ka_exact(self):
        self.assertAlmostEqual(toe.ka(2000, 200), 2 * math.pi * 2000 / 343 * 0.1)

    def test_beaming_frequency_exact(self):
        self.assertAlmostEqual(toe.beaming_frequency_hz(165), 343 / (math.pi * 0.165))

    def test_ka_is_one_at_the_beaming_frequency(self):
        for size in (75, 165, 254, 380):
            self.assertAlmostEqual(toe.ka(toe.beaming_frequency_hz(size), size), 1)

    def test_report_values(self):
        report = toe.analyze(crossover_hz=2500, woofer_diameter_mm=254)
        self.assertAlmostEqual(report['ka_woofer'], 2 * math.pi * 2500 / 343 * 0.127, 4)
        self.assertAlmostEqual(report['f_beam_hz'], 343 / (math.pi * 0.254), 4)

    def test_flag_on_both_sides_of_the_limit(self):
        limit = 2.2 * toe.beaming_frequency_hz(165)
        flag = 'WOOFER_BEAMING_DIRECTIVITY_MISMATCH_WARN'
        self.assertNotIn(flag, toe.analyze(crossover_hz=limit - 1)['flags'])
        self.assertIn(flag, toe.analyze(crossover_hz=limit + 1)['flags'])


class Shelf(Case):
    def test_cut_only_everywhere(self):
        for beam in range(30, 71):
            shelf = toe.glare_shelf(0, beam)
            self.assertTrue(-3 <= shelf['gain_db'] <= -1)
            self.assertLessEqual(shelf['q'], 0.7071)

    def test_gain_values(self):
        self.assertEqual([toe.glare_shelf(0, beam)['gain_db'] for beam in (30, 50, 60, 70)], [-3, -2, -1.5, -1])

    def test_limits(self):
        self.assertIsNotNone(toe.glare_shelf(5, 70))
        self.assertIsNone(toe.glare_shelf(5.01, 70))
        self.assertIsNone(toe.glare_shelf(5, 70.1))

    def test_corner(self):
        self.assertAlmostEqual(toe.glare_shelf(0, 60)['freq_hz'], 343 / (math.pi * 0.0254), 1)
        self.assertEqual(toe.glare_shelf(0, 60, 75)['freq_hz'], 3000)
        self.assertEqual(toe.glare_shelf(0, 60, 12)['freq_hz'], 8000)
        self.assertEqual(toe.glare_shelf(0, 60, 75, 5000)['freq_hz'], 5000)

    def test_wide_speaker_has_none(self):
        report = toe.analyze(toe_in_deg=31)
        self.assertLess(report['theta_center_deg'], 5)
        self.assertIsNone(report['shelf'])
        self.assertNotIn('glare_trim', report['yaml'])

    def test_narrow_off_axis_has_none(self):
        self.assertIsNone(toe.analyze_preset(NARROW, toe_in_deg=0)['shelf'])

    def test_q_is_used(self):
        self.assertEqual(toe.analyze_preset(NARROW, shelf_q=0.5)['shelf']['q'], 0.5)

    def test_config_refuses_a_boost(self):
        shelf = {**toe.glare_shelf(0, 60), 'gain_db': 0.1}
        with self.assertRaises(toe.ToeInError):
            toe.build_camilladsp_config(20, -1, shelf)

    def test_emitter_refuses_what_the_linter_flags(self):
        config = toe.build_camilladsp_config(20, -1)
        config['pipeline'][1]['names'].remove('limiter')
        with self.assertRaisesRegex(toe.ToeInError, 'dsp_linter'):
            toe.emit_camilladsp_yaml(config)


class Flags(Case):
    def test_cross_axis(self):
        flags = toe.analyze_preset(CROSS)['flags']
        self.assertIn('TIME_INTENSITY_TRADING_ACTIVE', flags)
        self.assertIn('WORKSHOP_COVERAGE_UNIFORM', flags)
        self.assertFalse([flag for flag in flags if flag.endswith('_WARN')])

    def test_cross_axis_beats_straight_ahead(self):
        cross, straight = map(toe.analyze_preset, (CROSS, STRAIGHT))
        self.assertLess(cross['worst_off_center_imbalance_db'] + 1, straight['worst_off_center_imbalance_db'])
        self.assertEqual(cross['solver']['straight_ahead_worst_imbalance_db'], straight['worst_off_center_imbalance_db'])

    def test_straight_ahead(self):
        report = toe.analyze_preset(STRAIGHT)
        self.assertIn('OFF_CENTER_STEREO_COLLAPSE_WARN', report['flags'])
        self.assertNotIn('TIME_INTENSITY_TRADING_ACTIVE', report['flags'])
        self.assertEqual((report['verdict'], report['improvement_over_straight_ahead_db']), ('warn', 0))

    def test_narrow(self):
        self.assertIn('ON_AXIS_BRIGHTNESS_TRIMMED', toe.analyze_preset(NARROW)['flags'])

    def test_large_woofer(self):
        self.assertIn('WOOFER_BEAMING_DIRECTIVITY_MISMATCH_WARN', toe.analyze_preset(LARGE)['flags'])

    def test_no_boost_is_always_there(self):
        for name in SAFE:
            self.assertIn('NO_POSITIVE_OFF_AXIS_BOOST_VERIFIED', toe.analyze_preset(name)['flags'])

    def test_thresholds(self):
        def flags(worst, straight):
            return toe._flags(worst, straight, 1, None)
        self.assertIn('WORKSHOP_COVERAGE_UNIFORM', flags(3.0, 3.0))
        self.assertNotIn('WORKSHOP_COVERAGE_UNIFORM', flags(3.01, 3.01))
        self.assertNotIn('OFF_CENTER_STEREO_COLLAPSE_WARN', flags(4.5, 4.5))
        self.assertIn('OFF_CENTER_STEREO_COLLAPSE_WARN', flags(4.51, 4.51))
        self.assertIn('TIME_INTENSITY_TRADING_ACTIVE', flags(2.0, 3.0))
        self.assertNotIn('TIME_INTENSITY_TRADING_ACTIVE', flags(2.01, 3.0))


class Refusals(Case):
    def test_boost(self):
        self.refused('boost_off_axis_treble', boost_off_axis_treble=True)
        for value in (1, 'yes', None):
            self.refused('boost_off_axis_treble', boost_off_axis_treble=value)

    def test_limits_are_allowed_and_beyond_is_refused(self):
        for name, (low, high, _) in toe.LIMITS.items():
            box = {'enclosure_type': 'ported', 'fb_hz': 20} if name in ('fb_hz', 'sub_hpf_hz') else {}
            for value, beyond in ((low, low - 0.01), (high, high + 0.01)):
                with self.subTest(name=name, value=value):
                    self.assertTrue(toe.analyze(**{**box, name: value})['ok'])
                    self.refused(name, **{**box, name: beyond})

    def test_requested_limits(self):
        self.assertEqual({name: limits[:2] for name, limits in toe.LIMITS.items() if name not in ('fb_hz', 'sub_hpf_hz')}, {
            'speaker_spacing_m': (1, 12), 'listener_distance_m': (1, 12), 'lateral_walk_m': (0, 6), 'toe_in_deg': (0, 60),
            'waveguide_horizontal_deg': (30, 160), 'tweeter_diameter_mm': (12, 75), 'woofer_diameter_mm': (75, 380),
            'crossover_hz': (800, 5000), 'limiter_db': (-12, -0.1)})

    def test_crossover_floor(self):
        self.refused('crossover_hz', crossover_hz=799.999)
        self.refused('crossover_hz', crossover_hz=500)
        self.assertTrue(toe.analyze(crossover_hz=800)['ok'])

    def test_non_positive_distances(self):
        for name in ('speaker_spacing_m', 'listener_distance_m'):
            for value in (0, -3):
                self.refused(name, **{name: value})

    def test_shelf_q(self):
        for value in (0.7072, 1.1, 0.1, 0, -1):
            self.refused('shelf_q', shelf_q=value)
        for value in (0.7071, 0.101):
            self.assertTrue(toe.analyze(shelf_q=value)['ok'])

    def test_not_numbers(self):
        for name in (*toe.LIMITS, 'shelf_q'):
            box = {'enclosure_type': 'ported', 'fb_hz': 20} if name in ('fb_hz', 'sub_hpf_hz') else {}
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused(name, **{**box, name: value})

    def test_enclosure(self):
        for value in ('horn', '', None, 3, ['sealed']):
            self.refused('enclosure_type', enclosure_type=value)

    def test_ported_needs_a_tuning(self):
        self.refused('fb_hz', enclosure_type='ported')

    def test_sealed_has_no_tuning(self):
        self.refused('fb_hz', fb_hz=35)

    def test_ported_floor(self):
        box = {'enclosure_type': 'ported', 'fb_hz': 40}
        self.refused('sub_hpf_hz', **box, sub_hpf_hz=29.99)
        self.assertEqual(toe.analyze(**box, sub_hpf_hz=30)['inputs']['sub_hpf_hz'], 30)
        self.assertEqual(toe.analyze(**box)['inputs']['sub_hpf_hz'], 30)

    def test_low_tuning_keeps_18_hz(self):
        box = {'enclosure_type': 'ported', 'fb_hz': 20}
        self.refused('sub_hpf_hz', **box, sub_hpf_hz=17.9)
        self.assertEqual(toe.analyze(**box)['inputs']['sub_hpf_hz'], 18)

    def test_sealed_floor(self):
        self.refused('sub_hpf_hz', sub_hpf_hz=17.9)
        self.assertTrue(toe.analyze(sub_hpf_hz=18)['ok'])

    def test_unknown_input_and_preset(self):
        self.refused('gain_db', gain_db=3)
        for name in ('nope', None, ['x']):
            with self.assertRaises(toe.ToeInError):
                toe.analyze_preset(name)


class Yaml(Case):
    def test_linter_on_every_safe_preset(self):
        for name in SAFE:
            report = toe.analyze_preset(name)
            fb = report['inputs']['fb_hz']
            ported = {'ported_sub_channels': [0, 1], 'port_tuning_hz': fb} if fb else {}
            lint = lint_dsp_config(parse_emitted_yaml(report['yaml']), speaker_mode='stereo', **ported)
            with self.subTest(name):
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_limiter_ends_both_outputs(self):
        for name in SAFE:
            config = parse_emitted_yaml(toe.analyze_preset(name, limiter_db=-3)['yaml'])
            self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
            for step in config['pipeline']:
                self.assertEqual(step['names'][-1], 'limiter')
            self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -3)

    def test_highpass(self):
        for name, corner in ((CROSS, 20), (PORTED, 26.25)):
            values = parse_emitted_yaml(toe.analyze_preset(name)['yaml'])['filters']['subsonic_highpass']['parameters']
            self.assertEqual((values['type'], values['freq']), ('ButterworthHighpass', corner))

    def test_only_the_narrow_preset_has_a_shelf(self):
        for name in SAFE:
            filters = parse_emitted_yaml(toe.analyze_preset(name)['yaml'])['filters']
            self.assertEqual('glare_trim' in filters, name == NARROW)
            for item in filters.values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)

    def test_response_is_never_above_0_db(self):
        config = parse_emitted_yaml(toe.analyze_preset(NARROW, waveguide_horizontal_deg=30)['yaml'])
        result = analyze_chain_response(config, frequencies_hz=[100, 1000, 3000, 6000, 12000, 20000])
        self.assertTrue(result['ok'])
        self.assertEqual(len(result['channels']), 2)
        for output in result['channels']:
            self.assertLessEqual(output['peak_gain_db'], 0.001)     # from a dense sweep
            self.assertAlmostEqual(output['magnitude_db'][-1], -3, 2)


class CommandLine(Case):
    def test_json(self):
        done = shell('--preset', CROSS, '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        report = json.loads(done.stdout)
        self.assertEqual(report, toe.analyze_preset(CROSS))
        self.assertEqual(set(report['spots']), {'center', 'left_workbench', 'right_car_bay'})
        for key in ('inputs', 'ka_woofer', 'f_beam_hz', 'recommended_toe_in_deg', 'shelf', 'flags', 'solver'):
            self.assertIn(key, report)

    def test_list_presets(self):
        done = shell('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split()[0] for line in done.stdout.splitlines()], list(toe.PRESETS))

    def test_emit_yaml(self):
        done = shell('--preset', NARROW, '--emit-yaml')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(done.stdout, toe.analyze_preset(NARROW)['yaml'])

    def test_unsafe_presets(self):
        self.assertEqual(len(UNSAFE), 2)
        for name in UNSAFE:
            for output in ((), ('--json',), ('--emit-yaml',)):
                done = shell('--preset', name, *output)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertTrue(done.stderr.startswith('error: '))
                self.assertNotIn('Traceback', done.stderr)

    def test_refused_options(self):
        for args in (['--toe-in', '-1'], ['--toe-in', '60.1'], ['--waveguide', '29'], ['--crossover', '799'],
                     ['--crossover', 'nan'], ['--spacing', 'inf'], ['--limiter', '0'], ['--shelf-q', '1.1'],
                     ['--boost-off-axis-treble'], ['--enclosure', 'ported'], ['--enclosure', 'horn'],
                     ['--enclosure', 'ported', '--fb', '40', '--sub-hpf', '29'], ['--lateral-walk', '6.1'],
                     ['--preset', 'nope'], ['--distance', 'far'], ['--nope']):
            with self.subTest(args):
                status, out, err = run(*args)
                self.assertEqual((status, out), (2, ''))
                self.assertIn('error: ', err)

    def test_options_replace_the_preset(self):
        status, out, _ = run('--preset', CROSS, '--toe-in', '0', '--limiter', '-6', '--json')
        report = json.loads(out)
        self.assertEqual((status, report['inputs']['toe_in_deg'], report['inputs']['limiter_db']), (0, 0, -6))

    def test_deterministic(self):
        self.assertEqual(run('--preset', PORTED, '--json'), run('--preset', PORTED, '--json'))


class Repository(Case):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text())
        tests = next(ast.literal_eval(node.value) for node in tree.body
                     if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS')
        self.assertIn('speaker_toe_in_dispersion_engine.py', tests)

    def test_doc(self):
        text = DOC.read_text()
        self.assertNotIn('discussions', text.lower())
        for flag in toe.FLAG_TEXT:
            self.assertIn(flag, text)

    def test_doc_examples_are_verbatim(self):
        found = re.findall(r'```sh\n(python3 -m [^\n]+)\n```\n\n```text\n(.*?)```', DOC.read_text(), re.S)
        self.assertGreaterEqual(len(found), 4)
        for command, expected in found:
            words = shlex.split(command)
            self.assertEqual(words[:3], ['python3', '-m', MODULE])
            _, out, err = run(*words[3:])
            with self.subTest(command):
                self.assertEqual(out + err, expected)


if __name__ == '__main__':
    unittest.main()
