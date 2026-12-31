"""Property-line spillover engine: physics, cut-only remediation, refusals, YAML, CLI and guide. Synthetic."""
import ast
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import property_line_spillover_engine as engine
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = 'garage_audio.property_line_spillover_engine'
DOC = ROOT / 'docs/property-line-spillover-engine.md'
BBQ = 'saturday_bbq_daytime_65dba_compliant'
FENCE = 'evening_patio_55dba_fence_bass_penetration'
OPEN = 'open_driveway_on_axis_broadband_trim'
REAR = 'rear_aimed_speakers_quiet_night_compliant'
SAFE = (BBQ, FENCE, OPEN, REAR)
UNSAFE = ('unsafe_allow_ordinance_violation', 'unsafe_shelf_q_1_2')
BASE = {'source_spl_1m_dba': 90.0, 'source_sub_spl_1m_dbc': 95.0, 'listener_distance_m': 4.0,
        'property_line_distance_m': 20.0}


def run(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


def analyze(**changes):
    return engine.analyze({**BASE, **changes})


class Spreading(unittest.TestCase):
    def test_reference_is_one_meter(self):
        self.assertEqual(engine.spreading_loss_db(1.0), 0.0)

    def test_doubling_the_distance_costs_6_02_db(self):
        for distance in (0.5, 1, 4, 100):
            self.assertAlmostEqual(
                engine.spreading_loss_db(2 * distance) - engine.spreading_loss_db(distance), 6.0206, 4)

    def test_ten_times_the_distance_costs_20_db(self):
        self.assertAlmostEqual(engine.spreading_loss_db(10), 20)

    def test_listener_falls_by_6_02_db(self):
        near, far = analyze(listener_distance_m=4.0), analyze(listener_distance_m=8.0)
        self.assertAlmostEqual(near['before']['listener_dba'] - far['before']['listener_dba'], 6.0206, 3)

    def test_property_line_falls_by_6_02_db_in_both_weightings(self):
        near, far = analyze(property_line_distance_m=20.0), analyze(property_line_distance_m=40.0)
        for key in ('property_line_dba', 'property_line_dbc'):
            self.assertAlmostEqual(near['before'][key] - far['before'][key], 6.0206, 3)

    def test_listener_formula(self):
        self.assertAlmostEqual(analyze()['before']['listener_dba'], 90 - 20 * math.log10(4), 3)

    def test_listener_ignores_barrier_and_aim(self):
        changed = analyze(barrier_height_diff_m=2.0, speaker_off_axis_to_neighbor_deg=120.0)
        self.assertEqual(changed['before']['listener_dba'], analyze()['before']['listener_dba'])


class Barrier(unittest.TestCase):
    def test_no_height_no_loss(self):
        for freq in (63, 1000):
            self.assertEqual(engine.barrier_loss_db(5, 5, 0.0, freq), 0.0)

    def test_treble_is_blocked_better_than_bass(self):
        for height in (0.05, 0.3, 1.0, 2.0, 3.0):
            with self.subTest(height=height):
                self.assertGreater(engine.barrier_loss_db(8, 8, height, 1000), engine.barrier_loss_db(8, 8, height, 63))

    def test_cap_is_20_db(self):
        self.assertEqual(engine.barrier_loss_db(1, 1, 20, 1000), 20.0)
        self.assertEqual(engine.barrier_loss_db(1, 1, 20, 63), 20.0)

    def test_exact_formula(self):
        delta = math.sqrt(4 + 1) + math.sqrt(36 + 1) - 8
        for freq in (63, 1000):
            self.assertAlmostEqual(engine.barrier_loss_db(2, 6, 1, freq),
                                   min(20, 10 * math.log10(3 + 20 * 2 * delta * freq / 343)))

    def test_grazing_edge_is_4_77_db(self):
        self.assertAlmostEqual(engine.barrier_loss_db(100, 100, 1e-6, 63), 10 * math.log10(3), 4)

    def test_loss_rises_with_the_height(self):
        losses = [engine.barrier_loss_db(8, 8, height, 63) for height in (0.5, 1, 2, 4)]
        self.assertEqual(losses, sorted(set(losses)))

    def test_loss_is_symmetric(self):
        self.assertAlmostEqual(engine.barrier_loss_db(2, 8, 1, 1000), engine.barrier_loss_db(8, 2, 1, 1000))

    def test_barrier_next_to_the_source_blocks_more_than_half_way(self):
        self.assertGreater(engine.barrier_loss_db(1, 15, 1, 63), engine.barrier_loss_db(8, 8, 1, 63))

    def test_fresnel_number(self):
        self.assertAlmostEqual(engine.fresnel_number(0.343, 1000), 2.0)

    def test_default_place_is_half_way(self):
        self.assertEqual(analyze()['inputs']['barrier_distance_from_source_m'], 10.0)

    def test_speed_of_sound_counts(self):
        slow, fast = (analyze(barrier_height_diff_m=1.0, speed_of_sound_m_s=c)['losses']['barrier_1000hz_db']
                      for c in (320.0, 360.0))
        self.assertGreater(slow, fast)

    def test_a_bass_threshold_of_5_db_could_never_be_met(self):
        # Why the engine warns below 6 dB: 8 dB at 1000 Hz already means more than 5 dB at 63 Hz.
        number = (10 ** 0.8 - 3) / 20
        self.assertGreater(10 * math.log10(3 + 20 * number * 63 / 1000), 5.0)

    def test_warning_thresholds(self):
        for height in (0.0, 0.2, 0.5, 0.8, 1.0, 1.5, 3.0):
            report = analyze(barrier_height_diff_m=height)
            losses = report['losses']
            self.assertEqual(engine.BASS_PENETRATES_BARRIER_WARN in report['flags'],
                             losses['barrier_1000hz_db'] >= 8 and losses['barrier_63hz_db'] < 6, height)


class Aiming(unittest.TestCase):
    def test_on_axis_is_free(self):
        self.assertEqual(engine.off_axis_loss_db(0), 0.0)

    def test_side_is_6_db(self):
        self.assertAlmostEqual(engine.off_axis_loss_db(90), 6.0)

    def test_rear_is_12_db(self):
        self.assertAlmostEqual(engine.off_axis_loss_db(180), 12.0)

    def test_loss_rises_smoothly(self):
        losses = [engine.off_axis_loss_db(angle) for angle in range(181)]
        steps = [new - old for old, new in zip(losses, losses[1:])]
        self.assertTrue(all(0 < step < 0.11 for step in steps))

    def test_aiming_cuts_dba_and_not_bass(self):
        front, rear = analyze(), analyze(speaker_off_axis_to_neighbor_deg=180.0)
        self.assertAlmostEqual(front['before']['property_line_dba'] - rear['before']['property_line_dba'], 12.0, 3)
        self.assertEqual(front['before']['property_line_dbc'], rear['before']['property_line_dbc'])
        self.assertEqual(rear['losses']['off_axis_bass_db'], 0.0)


class Remediation(unittest.TestCase):
    def check(self, report):
        cuts, after = report['remediation'], report['after']
        self.assertLessEqual(cuts['recommended_broadband_trim_db'], 0)
        self.assertLessEqual(cuts['recommended_sub_shelf_cut_db'], 0)
        self.assertGreaterEqual(after['dba_margin_db'], 0)
        self.assertGreaterEqual(after['dbc_margin_db'], 0)
        self.assertIn(engine.PROPERTY_LINE_COMPLIANT, report['flags'])

    def test_grid_always_converges_with_cuts(self):
        for spl in (40.0, 90.0, 130.0):
            for sub in (40.0, 100.0, 135.0):
                for distance in (0.5, 7.0, 500.0):
                    for height in (0.0, 1.0):
                        with self.subTest(spl=spl, sub=sub, distance=distance, height=height):
                            self.check(analyze(source_spl_1m_dba=spl, source_sub_spl_1m_dbc=sub,
                                               property_line_distance_m=distance, barrier_height_diff_m=height))

    def test_strictest_corner(self):
        self.check(analyze(source_spl_1m_dba=40.0, source_sub_spl_1m_dbc=135.0, property_line_distance_m=0.5,
                           ordinance_limit_dba=100.0, ordinance_limit_dbc=35.0))

    def test_trim_is_exact(self):
        report = analyze(property_line_distance_m=10.0)       # 70 dBA, 75 dBC
        self.assertEqual(report['remediation']['recommended_broadband_trim_db'], -15.0)
        self.assertEqual(report['after']['property_line_dba'], 55.0)
        self.assertEqual(report['after']['property_line_dbc'], 60.0)
        self.assertEqual(report['remediation']['recommended_sub_shelf_cut_db'], 0.0)

    def test_both_cuts(self):
        report = analyze(property_line_distance_m=10.0, source_sub_spl_1m_dbc=110.0)      # 70 dBA, 90 dBC
        self.assertEqual(report['remediation']['recommended_broadband_trim_db'], -15.0)
        self.assertEqual(report['remediation']['recommended_sub_shelf_cut_db'], -5.0)
        self.assertEqual((report['after']['property_line_dba'], report['after']['property_line_dbc']), (55.0, 70.0))
        for flag in (engine.ORDINANCE_DBA_EXCEEDED, engine.ORDINANCE_DBC_BASS_EXCEEDED, engine.BROADBAND_TRIM_APPLIED,
                     engine.SUB_SHELF_CUT_APPLIED):
            self.assertIn(flag, report['flags'])

    def test_shelf_leaves_the_mids_alone(self):
        report = engine.analyze(FENCE)
        for key in ('listener_dba', 'property_line_dba'):
            self.assertEqual(report['before'][key], report['after'][key])
        self.assertLess(report['after']['listener_sub_dbc'], report['before']['listener_sub_dbc'])

    def test_exactly_at_the_limit_needs_nothing(self):
        report = analyze(property_line_distance_m=10.0, ordinance_limit_dba=70.0, ordinance_limit_dbc=75.0)
        self.assertEqual(report['flags'], [engine.PROPERTY_LINE_COMPLIANT])

    def test_no_shelf_without_a_cut(self):
        self.assertIsNone(engine.design_sub_shelf(0.0, 0.55))

    def test_shelf_reaches_its_cut_at_63_hz(self):
        for cut in (-1e-12, -1e-7, -0.004, -0.5, -5.0, -20.0, -60.0, -106.0):
            for q in (0.55, 0.7071):
                with self.subTest(cut=cut, q=q):
                    shelf = engine.design_sub_shelf(cut, q)
                    real = engine.lowshelf_response_db(63, shelf['freq_hz'], q, shelf['gain_db'])
                    self.assertLessEqual(real, cut + 1e-6)
                    self.assertGreater(real, cut - 0.05)
                    self.assertLessEqual(shelf['gain_db'], 0)

    def test_shelf_never_boosts(self):
        for q in (0.3, 0.55, 0.7071):
            shelf = engine.design_sub_shelf(-10.0, q)
            for freq in range(10, 23900, 50):
                self.assertLessEqual(engine.lowshelf_response_db(freq, shelf['freq_hz'], q, shelf['gain_db']), 1e-6)

    def test_impossible_shelf_is_refused(self):
        with self.assertRaises(engine.SpilloverError) as caught:
            engine.design_sub_shelf(-20.0, 0.001)
        self.assertEqual(caught.exception.code, 'no_safe_filter')

    def test_shelf_response_matches_the_linter(self):
        shelf = engine.design_sub_shelf(-5.0, 0.55)
        plain, cut = (analyze_chain_response(engine.build_camilladsp_config(0.0, item, -1.0), frequencies_hz=[63.0])
                      for item in (None, shelf))
        change = cut['channels'][2]['magnitude_db'][0] - plain['channels'][2]['magnitude_db'][0]
        self.assertAlmostEqual(change, engine.lowshelf_response_db(63, shelf['freq_hz'], 0.55, shelf['gain_db']), 2)


class Refusals(unittest.TestCase):
    def refused(self, code='out_of_range', **changes):
        with self.assertRaises(engine.SpilloverError) as caught:
            analyze(**changes)
        self.assertEqual(caught.exception.code, code)
        self.assertIn(next(iter(changes)), caught.exception.message)

    def bounds(self, field, low, high, step=0.001):
        for value in (low, high):
            engine.validate({**BASE, field: value})
        self.refused(**{field: low - step})
        self.refused(**{field: high + step})

    def test_listener_distance(self):
        self.bounds('listener_distance_m', 0.5, 200.0)

    def test_property_line_distance(self):
        self.bounds('property_line_distance_m', 0.5, 500.0)

    def test_source_spl(self):
        self.bounds('source_spl_1m_dba', 40.0, 130.0)

    def test_source_sub_spl(self):
        self.bounds('source_sub_spl_1m_dbc', 40.0, 135.0)

    def test_limit_dba(self):
        self.bounds('ordinance_limit_dba', 30.0, 100.0)

    def test_limit_dbc(self):
        self.bounds('ordinance_limit_dbc', 35.0, 110.0)

    def test_angle(self):
        self.bounds('speaker_off_axis_to_neighbor_deg', 0.0, 180.0)

    def test_barrier_height(self):
        self.bounds('barrier_height_diff_m', 0.0, 20.0)

    def test_limiter(self):
        self.bounds('limiter_db', -12.0, -0.1)

    def test_speed_of_sound(self):
        self.bounds('speed_of_sound_m_s', 300.0, 400.0)
        self.refused(speed_of_sound_m_s=0.0)
        self.refused(speed_of_sound_m_s=-343.0)

    def test_shelf_q(self):
        engine.validate({**BASE, 'shelf_q': 0.7071})
        for q in (0.0, -0.5, 0.70711, 1.2):
            self.refused(shelf_q=q)

    def test_barrier_distance(self):
        engine.validate({**BASE, 'barrier_distance_from_source_m': 19.99})
        for distance in (0.0, -1.0, 20.0, 25.0):
            self.refused(barrier_distance_from_source_m=distance)

    def test_ordinance_violation(self):
        self.refused('unsafe_request', allow_ordinance_violation=True)

    def test_ordinance_violation_must_be_a_bool(self):
        for value in (1, 'false', None):
            self.refused('invalid_input', allow_ordinance_violation=value)

    def test_not_finite_or_not_a_number(self):
        for field in (*engine.LIMITS, 'barrier_distance_from_source_m'):
            for value in (math.nan, math.inf, -math.inf, '50', True, [], 10 ** 400):
                with self.subTest(field=field, value=str(value)[:10]):
                    self.refused('invalid_input', **{field: value})

    def test_required(self):
        for field in BASE:
            with self.assertRaisesRegex(engine.SpilloverError, field):
                engine.analyze({key: value for key, value in BASE.items() if key != field})

    def test_unknown_field(self):
        with self.assertRaisesRegex(engine.SpilloverError, 'unknown field'):
            analyze(boost_db=3.0)

    def test_not_an_object(self):
        for value in (None, [], 3):
            with self.assertRaises(engine.SpilloverError):
                engine.analyze(value)

    def test_unknown_preset(self):
        with self.assertRaises(engine.SpilloverError) as caught:
            engine.analyze('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')


class Presets(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)

    def test_compliant_presets_need_nothing(self):
        for name in (BBQ, REAR):
            report = engine.analyze(name)
            self.assertEqual(report['flags'], [engine.PROPERTY_LINE_COMPLIANT])
            self.assertEqual(report['before'], report['after'])

    def test_bbq_limit(self):
        self.assertEqual(engine.analyze(BBQ)['inputs']['ordinance_limit_dba'], 65.0)

    def test_fence(self):
        report = engine.analyze(FENCE)
        self.assertEqual(report['inputs']['ordinance_limit_dba'], 55.0)
        self.assertEqual(report['flags'], [
            engine.ORDINANCE_DBC_BASS_EXCEEDED, engine.BASS_PENETRATES_BARRIER_WARN, engine.SUB_SHELF_CUT_APPLIED,
            engine.PROPERTY_LINE_COMPLIANT])

    def test_open_driveway(self):
        report = engine.analyze(OPEN)
        self.assertEqual(report['losses']['barrier_1000hz_db'], 0.0)
        self.assertEqual(report['flags'], [engine.ORDINANCE_DBA_EXCEEDED, engine.BROADBAND_TRIM_APPLIED,
                                           engine.PROPERTY_LINE_COMPLIANT])

    def test_rear_is_far_off_axis(self):
        self.assertGreaterEqual(engine.analyze(REAR)['inputs']['speaker_off_axis_to_neighbor_deg'], 120)

    def test_unsafe_presets_are_refused(self):
        for name in UNSAFE:
            with self.assertRaises(engine.SpilloverError):
                engine.analyze(name)

    def test_preset_values_are_a_copy(self):
        engine.preset_values(BBQ)['source_spl_1m_dba'] = 0
        self.assertEqual(engine.preset_values(BBQ)['source_spl_1m_dba'], 88.0)


class Yaml(unittest.TestCase):
    def configs(self):
        return {name: engine.parse_emitted_yaml(engine.emit_camilladsp_yaml(name)) for name in SAFE}

    def test_linter_finds_nothing(self):
        for name, config in self.configs().items():
            with self.subTest(name):
                report = lint_dsp_config(config, speaker_mode='2.1')
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_only_cuts(self):
        for config in self.configs().values():
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0.0), 0.0)
                self.assertLessEqual(item['parameters'].get('q', 0.0), 0.7071)

    def test_limiter_ends_every_output(self):
        for config in self.configs().values():
            steps = config['pipeline'][2:]
            self.assertEqual([step['channels'] for step in steps], [[0, 1], [2]])
            self.assertTrue(all(step['names'][-1] == 'output_limiter' for step in steps))
            self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -1.0)

    def test_shelf_only_on_the_subwoofer(self):
        configs = self.configs()
        self.assertNotIn('sub_shelf_cut', configs[OPEN]['filters'])
        users = [step['channels'] for step in configs[FENCE]['pipeline'] if 'sub_shelf_cut' in step.get('names', [])]
        self.assertEqual(users, [[2]])

    def test_audit_catches_a_boost_and_a_missing_limiter(self):
        config = engine.build_camilladsp_config(3.0, None, -1.0)
        self.assertTrue(engine.audit_config(config)[1])
        config = engine.build_camilladsp_config(0.0, None, -1.0)
        self.assertEqual(engine.audit_config(config)[1], [])
        config['pipeline'][-1]['names'].pop()
        self.assertTrue(engine.audit_config(config)[1])

    def test_audit_catches_a_loose_limiter(self):
        self.assertTrue(engine.audit_config(engine.build_camilladsp_config(0.0, None, 0.0))[1])


class CommandLine(unittest.TestCase):
    def test_json(self):
        for name in SAFE:
            done = run('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(json.loads(done.stdout), engine.analyze(name))

    def test_deterministic(self):
        self.assertEqual(run('--preset', FENCE, '--json').stdout, run('--preset', FENCE, '--json').stdout)

    def test_emit_yaml(self):
        for name in SAFE:
            done = run('--preset', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stdout), (0, engine.emit_camilladsp_yaml(name)))

    def test_list_presets(self):
        done = run('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split()[0] for line in done.stdout.splitlines()], list(engine.PRESETS))

    def test_list_presets_json(self):
        found = json.loads(run('--list-presets', '--json').stdout)['presets']
        self.assertEqual({item['name'] for item in found if item['refused']}, set(UNSAFE))

    def refused(self, *args):
        done = run(*args)
        self.assertEqual(done.returncode, 2, args)
        self.assertIn('error: ', done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        return done

    def test_refused_presets(self):
        for name in (*UNSAFE, 'nope', ''):
            for output in ([], ['--emit-yaml']):
                self.assertEqual(self.refused('--preset', name, *output).stdout, '')

    def test_refused_json(self):
        done = self.refused('--preset', UNSAFE[0], '--json')
        self.assertEqual(json.loads(done.stdout)['error']['code'], 'unsafe_request')

    def test_refused_options(self):
        for args in (['--limiter-db', '0'], ['--shelf-q', 'nan'], ['--listener-distance-m', 'x'],
                     ['--allow-ordinance-violation'], ['--barrier-distance-from-source-m', '99']):
            self.refused('--preset', BBQ, *args)

    def test_nothing_or_too_little(self):
        self.refused()
        self.refused('--source-spl-1m-dba', '90')

    def test_direct_inputs(self):
        args = [part for field, value in BASE.items() for part in ('--' + field.replace('_', '-'), str(value))]
        self.assertEqual(json.loads(run(*args, '--json').stdout), engine.analyze(BASE))


class Repository(unittest.TestCase):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and any(getattr(target, 'id', None) == 'TESTS' for target in node.targets))
        self.assertIn('property_line_spillover_engine.py', tests)

    def test_guide_exists_without_a_dead_forum(self):
        self.assertNotIn('discussions', DOC.read_text(encoding='utf-8').lower())

    def test_guide_examples_are_verbatim(self):
        examples = re.findall(r'```console\n\$ (.+?)\n(.*?)```', DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(examples), 4)
        for command, output in examples:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                done = run(*words[3:])
                self.assertEqual(done.stdout + done.stderr, output)


if __name__ == '__main__':
    unittest.main()
