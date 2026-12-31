"""Dual-sub phase solver: model, search, trims, refusals, DSP configurations, CLI and guide. Synthetic, stdlib only."""
import ast
import cmath
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import dual_sub_phase_solver_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.dual_sub_phase_solver_engine'
DOC = ROOT / 'docs' / 'dual-sub-phase-solver-engine.md'
SEALED = 'matched_dual_sealed_asymmetric_2_5m_vs_5_0m'
PORTED = 'diagonal_dual_ported_30hz_garage_corners'
MIXED = 'mixed_sealed_12_and_ported_15_phase_risk'
CO_LOCATED = 'co_located_front_wall_subs_zero_delay'
UNSAFE = ('unsafe_delay_exceeds_20ms_cap', 'unsafe_ported_hpf_below_floor')
BASE = {'sub1_distance_m': 2.5, 'sub2_distance_m': 4.0}
# A spread of valid setups for the properties that must always hold.
VARIED = (
    BASE,
    {'sub1_distance_m': 6.0, 'sub2_distance_m': 1.5, 'sub1_sens_db': 95.0},
    {'sub1_distance_m': 0.5, 'sub2_distance_m': 7.3, 'crossover_hz': 120.0, 'sub2_sens_db': 86.5},
    {**BASE, 'sub1_enclosure': 'ported', 'sub1_fb_hz': 20.0, 'crossover_hz': 40.0},
    {**BASE, 'sub1_enclosure': 'ported', 'sub1_fb_hz': 24.0, 'sub2_enclosure': 'ported', 'sub2_fb_hz': 42.0},
    {**BASE, 'sub2_enclosure': 'ported', 'sub2_fb_hz': 33.3, 'crossover_hz': 200.0, 'limiter_db': -12.0},
)


def cli(*arguments):
    done = subprocess.run([sys.executable, '-B', '-m', MODULE, *arguments], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)
    return done.returncode, done.stdout, done.stderr


def codes(report):
    return {flag['code'] for flag in report['flags']}


def read_yaml(text):
    """Reads back the block YAML that the engine writes; there is no YAML package in the standard library."""
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith('#') and line != '---']

    def scalar(value):
        try:
            return json.loads(value)
        except ValueError:
            return value

    def block(index, indent):
        if lines[index].lstrip().startswith('- '):
            result = []
            while index < len(lines) and lines[index].startswith(' ' * indent + '- '):
                item = lines[index][indent + 2:]
                if ':' in item:
                    lines[index] = ' ' * (indent + 2) + item
                    value, index = block(index, indent + 2)
                else:
                    value, index = scalar(item), index + 1
                result.append(value)
            return result, index
        result = {}
        while index < len(lines) and len(lines[index]) - len(lines[index].lstrip()) == indent \
                and not lines[index].lstrip().startswith('- '):
            key, _, value = lines[index].strip().partition(':')
            index += 1
            if value.strip():
                result[key] = scalar(value.strip())
            else:
                result[key], index = block(index, len(lines[index]) - len(lines[index].lstrip()))
        return result, index

    value, end = block(0, 0)
    assert end == len(lines), lines[end]
    return value


class Model(unittest.TestCase):
    def test_butterworth_corner_is_minus_3_db(self):
        for order in (2, 4):
            self.assertAlmostEqual(20 * math.log10(abs(engine.butterworth_highpass(30, 30, order))), -3.0103, 4)

    def test_butterworth_magnitude_formula(self):
        for order in (2, 4):
            for freq in (10.0, 25.0, 47.0, 160.0):
                expected = 1 / math.sqrt(1 + (30 / freq) ** (2 * order))
                self.assertAlmostEqual(abs(engine.butterworth_highpass(freq, 30, order)), expected, 10)

    def total_rotation(self, enclosure):
        total, last = 0.0, None
        for step in range(1, 4000):
            value = engine.enclosure_response(0.05 * 1.004 ** step, enclosure, 30.0)
            if last is not None:
                total += math.degrees(cmath.phase(value / last))
            last = value
        return abs(total)

    def test_sealed_turns_180_degrees(self):
        self.assertAlmostEqual(self.total_rotation('sealed'), 180, delta=1)

    def test_ported_turns_360_degrees(self):
        self.assertAlmostEqual(self.total_rotation('ported'), 360, delta=1)

    def test_mixed_phase_is_90_at_fb_and_nears_180_below(self):
        setup = engine.make_setup(**BASE, sub2_enclosure='ported', sub2_fb_hz=30.0)
        self.assertAlmostEqual(abs(engine.enclosure_phase_difference_deg(setup, 30.0)), 90, 6)
        self.assertGreater(abs(engine.enclosure_phase_difference_deg(setup, 5.0)), 160)

    def test_propagation_phase(self):
        setup = engine.make_setup(sub1_distance_m=2.0, sub2_distance_m=3.0)
        first, second = (engine.sub_response(setup, sub, 50.0) for sub in ('sub1', 'sub2'))
        self.assertAlmostEqual(engine.phase_difference_deg(first, second), -360 * 50 / 343, 6)

    def test_dsp_delay_equals_the_same_path(self):
        setup = engine.make_setup(sub1_distance_m=2.0, sub2_distance_m=2.0 + 3.43)
        self.assertAlmostEqual(abs(engine.sub_response(setup, 'sub1', 61.0, 10.0)
                                   / engine.sub_response(setup, 'sub2', 61.0) - 1), 0, 9)

    def test_polarity_flips_the_sign(self):
        setup = engine.make_setup(**BASE)
        self.assertAlmostEqual(abs(engine.sub_response(setup, 'sub2', 50.0)
                                   + engine.sub_response(setup, 'sub2', 50.0, 0.0, 'inverted')), 0, 9)

    def test_summation_gain_reference_points(self):
        self.assertAlmostEqual(engine.summation_gain_db(1, 1), 0)
        self.assertAlmostEqual(engine.summation_gain_db(1, 1j), -3.0103, 4)
        self.assertAlmostEqual(engine.summation_gain_db(1, cmath.exp(2j * math.pi / 3)), -6.0206, 4)
        self.assertEqual(engine.summation_gain_db(1, -1), engine.LEVEL_FLOOR_DB)
        self.assertEqual(engine.summation_gain_db(0, 0), engine.LEVEL_FLOOR_DB)

    def test_grid_has_both_ends(self):
        self.assertEqual(engine.frequency_grid(30, 31), [30, 30.5, 31])
        grid = engine.frequency_grid(30.2, 80.0)
        self.assertEqual((grid[0], grid[-1]), (30.2, 80.0))
        self.assertEqual(grid, sorted(set(grid)))

    def test_passband_starts_at_the_highest_subsonic(self):
        self.assertEqual(engine.passband(engine.make_setup(**BASE)), (30.0, 80.0))
        self.assertEqual(engine.passband(engine.make_setup(**BASE, sub2_hpf_hz=36.0)), (36.0, 80.0))


class Alignment(unittest.TestCase):
    def test_asymmetric_baseline_cancels(self):
        before = engine.solve_alignment(SEALED)['before']
        self.assertLess(before['worst_dip_db'], -20)
        self.assertAlmostEqual(before['worst_dip_hz'], 343 / (2 * 2.5), delta=0.5)

    def test_asymmetric_alignment_restores_6_db(self):
        report = engine.solve_alignment(SEALED)
        self.assertAlmostEqual(report['after']['mean_gain_over_one_sub_db'], 6.02, delta=0.02)
        self.assertLess(report['before']['mean_gain_over_one_sub_db'], 0)
        self.assertGreater(report['summation_improvement_db'], 6)
        self.assertEqual(report['phase_coherence_pct'], 100)

    def test_delay_is_the_path_difference(self):
        for preset in (SEALED, PORTED):
            report = engine.solve_alignment(preset)
            self.assertAlmostEqual(report['solution']['closer_sub_delay_ms'], report['path_difference_ms'],
                                   delta=engine.DELAY_STEP_MS / 2 + 1e-6)
            self.assertEqual(report['solution']['sub2_polarity'], 'normal')

    def test_asymmetric_flags(self):
        self.assertEqual(codes(engine.solve_alignment(SEALED)), {
            'DUAL_SUB_ALIGNMENT_OPTIMAL', 'CLOSER_SUB_DELAY_APPLIED', 'UNALIGNED_PASSBAND_CANCELLATION_SEVERE'})

    def test_ported_flags(self):
        self.assertEqual(codes(engine.solve_alignment(PORTED)), {
            'DUAL_SUB_ALIGNMENT_OPTIMAL', 'CLOSER_SUB_DELAY_APPLIED', 'PORTED_SUBSONIC_GUARD_ACTIVE',
            'UNALIGNED_PASSBAND_CANCELLATION_SEVERE'})

    def test_mixed_flags(self):
        found = codes(engine.solve_alignment(MIXED))
        self.assertLessEqual({'MIXED_SEALED_PORTED_PHASE_RISK', 'PORTED_SUBSONIC_GUARD_ACTIVE'}, found)

    def test_mixed_flag_in_either_order_and_only_then(self):
        for first, second in (('sealed', 'ported'), ('ported', 'sealed'), ('ported', 'ported'), ('sealed', 'sealed')):
            report = engine.solve_alignment(**BASE, sub1_enclosure=first, sub2_enclosure=second, sub1_fb_hz=30.0,
                                            sub2_fb_hz=30.0)
            self.assertEqual('MIXED_SEALED_PORTED_PHASE_RISK' in codes(report), first != second)
            self.assertEqual('PORTED_SUBSONIC_GUARD_ACTIVE' in codes(report), 'ported' in (first, second))

    def test_co_located_needs_nothing(self):
        report = engine.solve_alignment(CO_LOCATED)
        self.assertEqual(report['solution']['closer_sub_delay_ms'], 0)
        self.assertEqual(report['solution']['sub2_polarity'], 'normal')
        self.assertEqual(report['summation_improvement_db'], 0)
        self.assertEqual(codes(report), {'DUAL_SUB_ALIGNMENT_OPTIMAL'})

    def test_polarity_flag_follows_the_solution(self):
        inverted = 0
        for values in (*VARIED, engine.PRESETS[MIXED]):
            values = {key: value for key, value in values.items() if key != 'description'}
            report = engine.solve_alignment(**values)
            is_inverted = report['subs']['sub2']['polarity'] == 'inverted'
            inverted += is_inverted
            self.assertEqual('SUB2_POLARITY_INVERT_BENEFICIAL' in codes(report), is_inverted)
            self.assertEqual(report['subs']['sub1']['polarity'], 'normal')
        self.assertGreater(inverted, 0)

    def test_delay_only_on_the_closer_sub_and_in_range(self):
        for values in VARIED:
            with self.subTest(values=values):
                report = engine.solve_alignment(**values)
                closer = 'sub1' if values['sub1_distance_m'] < values['sub2_distance_m'] else 'sub2'
                other = 'sub2' if closer == 'sub1' else 'sub1'
                self.assertEqual(report['closer_sub'], closer)
                self.assertEqual(report['subs'][other]['delay_ms'], 0)
                self.assertTrue(0 <= report['subs'][closer]['delay_ms'] <= 20)

    def test_tie_goes_to_sub1(self):
        self.assertEqual(engine.solve_alignment(sub1_distance_m=3, sub2_distance_m=3)['closer_sub'], 'sub1')

    def test_swapping_equal_subs_swaps_the_delay(self):
        one = engine.solve_alignment(sub1_distance_m=2, sub2_distance_m=5)
        two = engine.solve_alignment(sub1_distance_m=5, sub2_distance_m=2)
        self.assertEqual(one['subs']['sub1']['delay_ms'], two['subs']['sub2']['delay_ms'])
        self.assertEqual(one['after'], two['after'])

    def test_never_worse_than_the_baseline(self):
        for values in VARIED:
            with self.subTest(values=values):
                setup = engine.make_setup(**values)
                before, after = engine.evaluate(setup), engine.search(setup)
                self.assertGreaterEqual(after['mean_summation_gain_db'], before['mean_summation_gain_db'] - 1e-9)
                self.assertGreaterEqual(after['score'], before['score'] - 1e-9)

    def test_search_finds_the_best_eligible_candidate(self):
        setup = engine.make_setup(MIXED)
        floor = engine.evaluate(setup)['mean_summation_gain_db']
        best = max(item['score'] for polarity in engine.POLARITIES for step in range(81)
                   for item in [engine.evaluate(setup, step * 0.25, polarity)]
                   if item['mean_summation_gain_db'] >= floor - 1e-9)
        self.assertAlmostEqual(engine.search(setup)['score'], best, 8)

    def test_score_is_mean_minus_half_ripple(self):
        result = engine.evaluate(engine.make_setup(**BASE))
        self.assertAlmostEqual(result['score'], result['mean_summation_gain_db'] - 0.5 * result['ripple_db'], 9)

    def test_requested_delay_is_used(self):
        report = engine.solve_alignment(SEALED, requested_delay_ms=3.1)
        self.assertEqual(report['subs']['sub1']['delay_ms'], 3.1)
        self.assertEqual(report['solution']['delay_source'], 'requested')
        self.assertNotIn('DUAL_SUB_ALIGNMENT_OPTIMAL', codes(report))

    def test_requested_delay_can_be_worse(self):
        self.assertLess(engine.solve_alignment(CO_LOCATED, requested_delay_ms=8.0)['summation_improvement_db'], 0)

    def test_severe_flag_needs_a_deep_dip(self):
        report = engine.solve_alignment(sub1_distance_m=3.0, sub2_distance_m=3.5)
        self.assertGreater(report['before']['worst_dip_db'], -4)
        self.assertNotIn('UNALIGNED_PASSBAND_CANCELLATION_SEVERE', codes(report))

    def test_room_modes(self):
        self.assertEqual(engine.solve_alignment(**BASE)['room_length_modes_hz'], [])
        self.assertEqual(engine.solve_alignment(**BASE, room_length_m=3.43)['room_length_modes_hz'],
                         [50.0, 100.0, 150.0])

    def test_deterministic(self):
        self.assertEqual(json.dumps(engine.build_dsp_config(MIXED)), json.dumps(engine.build_dsp_config(MIXED)))


class LevelsAndSubsonic(unittest.TestCase):
    def test_trims_only_cut(self):
        for first, second in ((90, 90), (95, 90), (88, 93), (90.1, 90.0), (60, 130)):
            with self.subTest(first=first, second=second):
                solution = engine.solve_alignment(**BASE, sub1_sens_db=first, sub2_sens_db=second)['solution']
                trims = solution['sub1_trim_db'], solution['sub2_trim_db']
                self.assertEqual(max(trims), 0.0)
                self.assertLessEqual(min(trims), 0.0)
                self.assertAlmostEqual(first + trims[0], second + trims[1], 3)

    def test_louder_sub_is_the_one_cut(self):
        self.assertEqual(engine.solve_alignment(**BASE, sub1_sens_db=94)['solution']['sub1_trim_db'], -4)
        self.assertEqual(engine.solve_alignment(**BASE, sub2_sens_db=94)['solution']['sub2_trim_db'], -4)

    def test_default_ported_subsonic(self):
        for fb, expected in ((20.0, 18.0), (24.0, 18.0), (30.0, 22.5), (33.3, 24.975), (40.0, 30.0)):
            setup = engine.make_setup(**BASE, sub1_enclosure='ported', sub1_fb_hz=fb)
            self.assertEqual(setup.sub1_hpf_hz, expected)
            self.assertEqual(setup.sub2_hpf_hz, 18.0)

    def test_subsonic_at_the_floor_is_allowed(self):
        setup = engine.make_setup(**BASE, sub1_enclosure='ported', sub1_fb_hz=33.3, sub1_hpf_hz=24.975)
        self.assertEqual(setup.sub1_hpf_hz, 24.975)

    def test_higher_subsonic_is_kept(self):
        self.assertEqual(engine.make_setup(PORTED, sub1_hpf_hz=28.0).sub1_hpf_hz, 28.0)

    def test_sealed_default_f3(self):
        self.assertEqual(engine.make_setup(**BASE).sub1_fb_hz, 30.0)


class Refusals(unittest.TestCase):
    def refused(self, code=None, **values):
        for function in (engine.solve_alignment, engine.build_dsp_config):
            with self.subTest(values=values), self.assertRaises(engine.DualSubError) as caught:
                function(**{**BASE, **values})
            self.assertTrue(caught.exception.message)
            if code:
                self.assertEqual(caught.exception.code, code)

    def test_boost(self):
        self.refused('boost_refused', allow_positive_sub_boost=True)
        self.refused('invalid_value', allow_positive_sub_boost='yes')
        self.assertTrue(engine.solve_alignment(**BASE, allow_positive_sub_boost=False)['ok'])

    def test_distances(self):
        for name in ('sub1_distance_m', 'sub2_distance_m'):
            for value in (0, -0.1, 101):
                self.refused(**{name: value})

    def test_missing_distance(self):
        with self.assertRaises(engine.DualSubError) as caught:
            engine.solve_alignment(sub1_distance_m=2)
        self.assertEqual(caught.exception.code, 'missing_parameter')

    def test_path_difference(self):
        self.refused('delay_out_of_range', sub1_distance_m=1.0, sub2_distance_m=1.0 + 6.861)
        report = engine.solve_alignment(sub1_distance_m=1.0, sub2_distance_m=1.0 + 6.86)
        self.assertEqual(report['subs']['sub1']['delay_ms'], 20.0)

    def test_path_difference_uses_the_speed_of_sound(self):
        self.refused('delay_out_of_range', sub1_distance_m=1.0, sub2_distance_m=7.8, speed_of_sound_m_s=330.0)

    def test_requested_delay(self):
        for value in (-0.01, 20.01):
            self.refused('out_of_range', requested_delay_ms=value)
        for value in (0.0, 20.0):
            self.assertEqual(engine.solve_alignment(**BASE, requested_delay_ms=value)['subs']['sub1']['delay_ms'],
                             value)

    def test_ported_needs_its_tuning(self):
        for sub in ('sub1', 'sub2'):
            self.refused('missing_parameter', **{f'{sub}_enclosure': 'ported'})

    def test_tuning_must_be_positive(self):
        for sub in ('sub1', 'sub2'):
            for value in (0, -30, 4.9, 201):
                self.refused('out_of_range', **{f'{sub}_enclosure': 'ported', f'{sub}_fb_hz': value})

    def test_subsonic_below_18(self):
        for sub in ('sub1', 'sub2'):
            self.refused('subsonic_below_floor', **{f'{sub}_hpf_hz': 17.99})
            self.refused('subsonic_below_floor',
                         **{f'{sub}_enclosure': 'ported', f'{sub}_fb_hz': 20.0, f'{sub}_hpf_hz': 17.99})

    def test_ported_subsonic_below_three_quarters(self):
        for sub in ('sub1', 'sub2'):
            self.refused('subsonic_below_floor',
                         **{f'{sub}_enclosure': 'ported', f'{sub}_fb_hz': 32.0, f'{sub}_hpf_hz': 23.99})

    def test_crossover(self):
        for value in (39.9, 200.1):
            self.refused('out_of_range', crossover_hz=value)
        for value in (40.0, 200.0):
            self.assertTrue(engine.solve_alignment(**BASE, crossover_hz=value)['ok'])

    def test_empty_passband(self):
        self.refused('passband_too_narrow', crossover_hz=40.0, sub1_hpf_hz=45.0)

    def test_limiter(self):
        for value in (-12.01, -0.09, 0.0, 3.0):
            self.refused('out_of_range', limiter_db=value)
        for value in (-12.0, -0.1):
            config = engine.build_dsp_config(**BASE, limiter_db=value)['config']
            self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], value)

    def test_enclosure(self):
        for value in ('bandpass', '', 'Sealed', 3):
            self.refused('invalid_value', sub2_enclosure=value)

    def test_room_length(self):
        for value in (0, -6):
            self.refused('out_of_range', room_length_m=value)

    def test_speed_of_sound(self):
        for value in (0, -343, 1e-300):
            self.refused('out_of_range', speed_of_sound_m_s=value)

    def test_not_finite_or_not_a_number(self):
        numeric = [name for name in engine.FIELDS if not name.endswith('enclosure')
                   and name != 'allow_positive_sub_boost']
        for name in numeric:
            for value in (math.nan, math.inf, -math.inf, '3', True, 10 ** 400):
                self.refused('invalid_number', **{name: value})

    def test_unknown_field_and_preset(self):
        self.refused('unknown_field', sub3_distance_m=2)
        for name in ('nope', ['x']):
            with self.assertRaises(engine.DualSubError) as caught:
                engine.solve_alignment(name)
            self.assertEqual(caught.exception.code, 'unknown_preset')


class DspConfig(unittest.TestCase):
    def check_clean(self, setup, config):
        for options in engine.lint_runs(setup):
            lint = lint_dsp_config(config, **options)
            self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_presets_lint_clean(self):
        for preset in engine.SAFE_PRESETS:
            with self.subTest(preset=preset):
                report = engine.build_dsp_config(preset)
                self.check_clean(engine.make_setup(preset), read_yaml(report['yaml']))
                self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': 0, 'warnings': 0})

    def test_varied_setups_lint_clean(self):
        for values in VARIED:
            with self.subTest(values=values):
                self.check_clean(engine.make_setup(**values), read_yaml(engine.build_dsp_config(**values)['yaml']))

    def test_yaml_reads_back_as_the_config(self):
        for preset in engine.SAFE_PRESETS:
            report = engine.build_dsp_config(preset)
            self.assertEqual(read_yaml(report['yaml']), report['config'])

    def test_two_tunings_are_linted_separately(self):
        runs = engine.lint_runs(engine.make_setup(**VARIED[4]))
        self.assertEqual([(run['ported_sub_channels'], run['port_tuning_hz']) for run in runs],
                         [([2], 24.0), ([3], 42.0)])

    def test_every_ported_sub_is_declared_to_the_linter(self):
        self.assertEqual(engine.lint_runs(engine.make_setup(PORTED)),
                         [{'speaker_mode': '2.2', 'ported_sub_channels': [2, 3], 'port_tuning_hz': 30.0}])

    def test_delay_filter_only_on_the_closer_sub(self):
        for preset, closer in ((SEALED, 'sub1'), (PORTED, 'sub2'), (MIXED, 'sub1'), (CO_LOCATED, 'sub1')):
            filters = engine.build_dsp_config(preset)['config']['filters']
            delays = {name: item['parameters'] for name, item in filters.items() if item['type'] == 'Delay'}
            self.assertEqual(list(delays), [f'{closer}_delay'])
            self.assertEqual(delays[f'{closer}_delay']['unit'], 'ms')
            self.assertTrue(0 <= delays[f'{closer}_delay']['delay'] <= 20)

    def test_gains_never_boost_and_polarity_is_carried_over(self):
        for preset in engine.SAFE_PRESETS:
            report = engine.build_dsp_config(preset)
            for sub in ('sub1', 'sub2'):
                gain = report['config']['filters'][f'{sub}_gain']['parameters']
                self.assertLessEqual(gain['gain'], 0)
                self.assertEqual(gain['inverted'], report['subs'][sub]['polarity'] == 'inverted')

    def test_subsonic_on_every_sub(self):
        for preset in engine.SAFE_PRESETS:
            setup = engine.make_setup(preset)
            config = engine.build_dsp_config(preset)['config']
            for channel, sub in ((2, 'sub1'), (3, 'sub2')):
                names = [name for step in config['pipeline'] if step.get('channels') == [channel]
                         for name in step['names']]
                self.assertIn(f'{sub}_subsonic', names)
                parameters = config['filters'][f'{sub}_subsonic']['parameters']
                self.assertEqual(parameters['type'], 'ButterworthHighpass')
                floor = 18.0
                if getattr(setup, f'{sub}_enclosure') == 'ported':
                    floor = max(18.0, 0.75 * getattr(setup, f'{sub}_fb_hz'))
                self.assertGreaterEqual(parameters['freq'], floor)

    def test_every_output_ends_in_the_limiter(self):
        config = engine.build_dsp_config(MIXED)['config']
        steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
        self.assertEqual([step['channels'] for step in steps], [[0], [1], [2], [3]])
        self.assertTrue(all(step['names'][-1] == 'output_limiter' for step in steps))

    def test_emitted_chain_has_the_solved_relative_phase(self):
        """The filters themselves, evaluated by the linter's own CamillaDSP model, give the modeled phase between subs."""
        setup, report = engine.make_setup(MIXED), engine.build_dsp_config(MIXED)
        response = analyze_chain_response(report['config'], frequencies_hz=[40.0, 60.0])
        phases = [response['channels'][index]['phase_deg'] for index in (2, 3)]
        for freq, first, second in zip(response['frequencies_hz'], *phases):
            electrical = 1
            for sub, delay, sign in (('sub2', 0.0, -1), ('sub1', report['subs']['sub1']['delay_ms'], 1)):
                part = (sign * engine.butterworth_highpass(freq, getattr(setup, f'{sub}_hpf_hz'), 4)
                        * cmath.exp(-2j * math.pi * freq * delay / 1000))
                electrical = electrical * part if sub == 'sub2' else electrical / part
            error = second - first - math.degrees(cmath.phase(electrical))
            self.assertAlmostEqual((error + 180) % 360 - 180, 0, delta=0.5)


class CommandLine(unittest.TestCase):
    def test_safe_presets_exit_0(self):
        for preset in engine.SAFE_PRESETS:
            code, out, err = cli('--preset', preset)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('Dual-sub alignment: PASS', out)

    def test_unsafe_presets_exit_2(self):
        for preset in UNSAFE:
            for extra in ((), ('--emit-yaml',)):
                code, out, err = cli('--preset', preset, *extra)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_json(self):
        code, out, _ = cli('--preset', SEALED, '--json')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), engine.solve_alignment(SEALED))

    def test_json_refusal(self):
        code, out, err = cli('--preset', UNSAFE[0], '--json')
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)['error']['code'], 'delay_out_of_range')
        self.assertIn('20 ms', err)

    def test_emit_yaml(self):
        code, out, _ = cli('--preset', MIXED, '--emit-yaml')
        self.assertEqual(code, 0)
        self.assertEqual(read_yaml(out), engine.build_dsp_config(MIXED)['config'])

    def test_emit_yaml_with_json(self):
        code, out, _ = cli('--preset', PORTED, '--emit-yaml', '--json')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['lint']['verdict'], 'pass')

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual(code, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], list(engine.PRESETS))

    def test_list_presets_json(self):
        rows = json.loads(cli('--list-presets', '--json')[1])['presets']
        self.assertEqual({row['name'] for row in rows if not row['safe']}, set(UNSAFE))
        self.assertEqual({row['name'] for row in rows if row['safe']}, {SEALED, PORTED, MIXED, CO_LOCATED})

    def test_direct_input(self):
        code, out, _ = cli('--sub1-distance-m', '4', '--sub2-distance-m', '2', '--json')
        self.assertEqual((code, json.loads(out)['closer_sub']), (0, 'sub2'))

    def test_options_replace_preset_values(self):
        code, out, _ = cli('--preset', SEALED, '--crossover-hz', '60', '--json')
        self.assertEqual((code, json.loads(out)['passband_hz']), (0, [30.0, 60.0]))

    def test_invalid_input_exits_2(self):
        for arguments in (('--preset', 'nope'), (), ('--bogus',), ('--preset', SEALED, '--allow-positive-sub-boost'),
                          ('--preset', SEALED, '--limiter-db', '0'), ('--preset', SEALED, '--crossover-hz', 'nan'),
                          ('--preset', SEALED, '--requested-delay-ms=-1'),
                          ('--preset', SEALED, '--sub1-enclosure', 'horn')):
            with self.subTest(arguments=arguments):
                code, out, err = cli(*arguments)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.strip())

    def test_output_is_deterministic(self):
        self.assertEqual(cli('--preset', MIXED, '--json'), cli('--preset', MIXED, '--json'))


class Repository(unittest.TestCase):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and any(getattr(target, 'id', None) == 'TESTS' for target in node.targets))
        self.assertEqual(tests.count('dual_sub_phase_solver_engine.py'), 1)

    def test_guide_has_no_forbidden_link(self):
        self.assertNotIn('discussions', DOC.read_text(encoding='utf-8').lower())

    def test_guide_names_every_flag_and_preset(self):
        text = DOC.read_text(encoding='utf-8')
        source = Path(engine.__file__).read_text(encoding='utf-8')
        for name in (*engine.PRESETS, *re.findall(r"add\('([A-Z0-9_]+)'", source)):
            self.assertIn(name, text)

    def test_guide_shows_the_real_output(self):
        examples = re.findall(r'```sh\n(.*?)\n```\n\n```text\n(.*?)```', DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(examples), 6)
        for command, expected in examples:
            with self.subTest(command=command):
                done = subprocess.run(['bash', '-c', command], cwd=ROOT, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, timeout=60)
                self.assertEqual(done.stdout, expected)


if __name__ == '__main__':
    unittest.main()
