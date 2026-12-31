"""Bass management sum engine. Offline."""
import ast
import cmath
import copy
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

from garage_audio import bass_management_sum_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

COHERENT = 'lr4_80hz_time_aligned_coherent'
SUCKOUT = 'lr2_vs_lr4_inverted_suckout_fixed'
LATENCY = 'sub_plate_amp_10ms_latency_mains_delayed'
BUMP = 'bw2_overlap_bump_cut_only_trimmed'
SAFE = (COHERENT, SUCKOUT, LATENCY, BUMP)
UNSAFE = ('unsafe_boost_crossover_null', 'unsafe_negative_sub_delay')
Error = engine.BassManagementSafetyError
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '1', [1], 1j, 10 ** 400)
NUMERIC = tuple(engine.LIMITS)


def cli(*arguments):
    return subprocess.run([sys.executable, '-m', 'garage_audio.bass_management_sum_engine', *arguments], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)


def runner_tests():
    text = (ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8')
    found = re.search(r"^TESTS = (\((?:[^()#'\"]|#[^\n]*|'[^'\n]*'|\"[^\"\n]*\")*\))", text, re.M)
    return ast.literal_eval(found[1])


def gains(config):
    for item in config['filters'].values():
        if 'gain' in item['parameters']:
            yield item['parameters']['gain']
    for mixer in config['mixers'].values():
        for target in mixer['mapping']:
            for source in target['sources']:
                yield source['gain']


def db(value):
    return 20 * math.log10(abs(value))


def degrees(value):
    return math.degrees(cmath.phase(value))


class Base(unittest.TestCase):
    def close_angle(self, value, expected, places=6):
        self.assertAlmostEqual((value - expected + 180) % 360 - 180, 0.0, places=places)

    def refused(self, field, **values):
        with self.assertRaises(Error) as caught:
            engine.analyze_sum(**values)
        self.assertTrue(str(caught.exception).startswith(f'{field}:'), caught.exception)

    def refused_cli(self, field, *arguments):
        done = cli(*arguments)
        self.assertEqual((done.returncode, done.stdout), (2, ''), done)
        self.assertIn(field, done.stderr)
        self.assertNotIn('Traceback', done.stderr)


class TransferFunctions(Base):
    def response(self, slope, kind, freq=80.0):
        return engine.electrical_response(freq, 80.0, slope, kind)

    def test_lr4_is_6_db_down_at_the_crossover(self):
        for kind in ('highpass', 'lowpass'):
            self.assertAlmostEqual(abs(self.response('lr4', kind)), 0.5, places=12)

    def test_lr4_is_180_degrees_at_the_crossover(self):
        for kind in ('highpass', 'lowpass'):
            self.close_angle(degrees(self.response('lr4', kind)), 180)

    def test_bw2_is_3_db_down_at_the_crossover(self):
        for kind in ('highpass', 'lowpass'):
            self.assertAlmostEqual(abs(self.response('bw2', kind)), math.sqrt(0.5), places=12)

    def test_bw2_phase_at_the_crossover(self):
        self.close_angle(degrees(self.response('bw2', 'highpass')), 90)
        self.close_angle(degrees(self.response('bw2', 'lowpass')), -90)

    def test_bw4_is_3_db_down_and_180_degrees_at_the_crossover(self):
        for kind in ('highpass', 'lowpass'):
            self.assertAlmostEqual(abs(self.response('bw4', kind)), math.sqrt(0.5), places=12)
            self.close_angle(degrees(self.response('bw4', kind)), 180)

    def test_lr2_is_two_cascaded_first_order_sections(self):
        for kind in ('lowpass', 'highpass'):
            for freq in (20, 80, 300):
                x = freq / 80.0
                expected = 1 / (1 + x * x) if kind == 'lowpass' else x * x / (1 + x * x)
                self.assertAlmostEqual(abs(self.response('lr2', kind, freq)), expected, places=12)
        for kind in ('lowpass', 'highpass'):
            self.assertAlmostEqual(abs(self.response('lr2', kind)), 0.5, places=12)
            self.close_angle(degrees(self.response('lr2', kind)), -90 if kind == 'lowpass' else 90)
        self.assertNotEqual(self.response('lr2', 'lowpass'), self.response('bw2', 'lowpass'))

    def test_butterworth_magnitudes_at_every_frequency(self):
        for slope, order, power in (('bw2', 2, 1), ('bw4', 4, 1), ('lr4', 2, 2)):
            for freq in (5, 40, 63, 80, 125, 400):
                x = freq / 80.0
                self.assertAlmostEqual(abs(self.response(slope, 'lowpass', freq)),
                                       (1 + x ** (2 * order)) ** (-0.5 * power), places=12)
                self.assertAlmostEqual(abs(self.response(slope, 'highpass', freq)),
                                       (1 + x ** (-2 * order)) ** (-0.5 * power), places=12)

    def test_lr4_lowpass_phase_formula(self):
        for freq in (20, 50, 80, 110, 300):
            x = freq / 80.0
            self.close_angle(degrees(self.response('lr4', 'lowpass', freq)),
                             -2 * math.degrees(math.atan2(math.sqrt(2) * x, 1 - x * x)))

    def test_lr4_sum_is_flat(self):
        for freq in engine.frequency_grid(80.0):
            total = self.response('lr4', 'highpass', freq) + self.response('lr4', 'lowpass', freq)
            self.assertAlmostEqual(abs(total), 1.0, places=12)

    def test_bw2_sum_nulls_and_the_flipped_one_is_3_db_high(self):
        high, low = self.response('bw2', 'highpass'), self.response('bw2', 'lowpass')
        self.assertAlmostEqual(abs(high + low), 0.0, places=12)
        self.assertAlmostEqual(db(high - low), 3.0103, places=4)

    def test_bw4_section_q(self):
        self.assertEqual([round(q, 4) for q in engine.BW4_Q], [0.5412, 1.3066])

    def test_natural_rolloff_adds_the_phase_and_level_of_a_bw2_highpass(self):
        without = engine.electrical_response(80.0, 80.0, 'lr4', 'highpass') * cmath.exp(-2j * math.pi * 80 * 3 / 343)
        ratio = engine.mains_response(80.0, mains_natural_f3_hz=65.0) / without
        x = 80 / 65
        self.close_angle(degrees(ratio), 180 - math.degrees(math.atan2(math.sqrt(2) * x, 1 - x * x)))
        self.assertAlmostEqual(abs(ratio), x * x / math.sqrt(1 + x ** 4), places=12)

    def test_natural_rolloff_at_its_corner_is_90_degrees(self):
        value = engine.mains_response(65.0) / engine.electrical_response(65.0, 80.0, 'lr4', 'highpass')
        self.close_angle(degrees(value * cmath.exp(2j * math.pi * 65 * 3 / 343)), 90)

    def test_mains_response_formula(self):
        values = {'mains_distance_m': 4.1, 'current_mains_delay_ms': 3.3, 'speed_of_sound_mps': 340.0}
        for freq in (40.0, 80.0, 160.0):
            s, n = 1j * freq / 80, 1j * freq / 65
            expected = (s * s / (s * s + math.sqrt(2) * s + 1)) ** 2 * n * n / (n * n + math.sqrt(2) * n + 1) \
                * cmath.exp(-2j * math.pi * freq * (4.1 / 340 + 0.0033))
            self.assertAlmostEqual(engine.mains_response(freq, **values), expected, places=12)

    def test_sub_response_formula(self):
        values = {'sub_distance_m': 2.2, 'sub_internal_dsp_latency_ms': 6.0, 'current_sub_delay_ms': 1.5,
                  'current_sub_polarity': 'inverted'}
        for freq in (40.0, 80.0, 160.0):
            s, h = 1j * freq / 80, 1j * freq / 20
            expected = -(1 / (s * s + math.sqrt(2) * s + 1)) ** 2 * h * h / (h * h + math.sqrt(2) * h + 1) \
                * cmath.exp(-2j * math.pi * freq * (2.2 / 343 + 0.0075))
            self.assertAlmostEqual(engine.sub_response(freq, **values), expected, places=12)

    def test_polarity_only_changes_the_sign(self):
        self.assertEqual(engine.sub_response(70.0), -engine.sub_response(70.0, current_sub_polarity='inverted'))

    def test_response_arguments_are_checked(self):
        for arguments in ((80, 80, 'lr8', 'lowpass'), (80, 80, 'lr4', 'bandpass'), (0, 80, 'lr4', 'lowpass'),
                          (math.nan, 80, 'lr4', 'lowpass'), (80, 80, [], 'lowpass')):
            with self.assertRaises(Error):
                engine.electrical_response(*arguments)

    def test_grid(self):
        grid = engine.frequency_grid(80.0)
        self.assertEqual((len(grid), grid[0], grid[24], grid[-1]), (49, 40.0, 80.0, 160.0))
        steps = [high / low for low, high in zip(grid, grid[1:])]
        self.assertAlmostEqual(max(steps), min(steps), places=12)


class Metrics(Base):
    def test_phase_delta_matches_the_responses(self):
        for values in ({}, {'sub_distance_m': 5.5}, {'current_sub_delay_ms': 7.0}, {'mains_slope': 'bw2'}):
            ratio = engine.mains_response(80.0, **values) / engine.sub_response(80.0, **values)
            self.assertAlmostEqual(engine.evaluate_sum(**values)['phase_delta_deg'], abs(degrees(ratio)), places=6)

    def test_phase_delta_is_from_0_to_180(self):
        for step in range(81):
            value = engine.evaluate_sum(current_sub_delay_ms=step * 0.25)['phase_delta_deg']
            self.assertTrue(0 <= value <= 180)

    def test_metrics_match_a_separate_calculation(self):
        values = {'sub_distance_m': 4.4, 'current_mains_delay_ms': 2.0}
        errors = []
        for freq in engine.frequency_grid(80.0):
            one, two = engine.mains_response(freq, **values), engine.sub_response(freq, **values)
            errors.append(db((one + two) / (abs(one) + abs(two))))
        result = engine.evaluate_sum(**values)
        self.assertAlmostEqual(result['max_dip_db'], min(errors), places=9)
        self.assertAlmostEqual(result['rms_flatness_error_db'], math.sqrt(sum(e * e for e in errors) / 49), places=9)

    def test_bump_is_the_highest_sum_level_above_the_passband(self):
        for slope in engine.SLOPES:
            for polarity in engine.POLARITIES:
                values = {'mains_slope': slope, 'sub_slope': slope, 'current_sub_polarity': polarity}
                levels = [db(engine.mains_response(f, **values) + engine.sub_response(f, **values))
                          for f in engine.frequency_grid(80.0)]
                result = engine.evaluate_sum(**values)
                self.assertAlmostEqual(result['max_bump_db'], max(0.0, max(levels)), places=9)
                self.assertGreaterEqual(result['max_bump_db'], 0.0)
                self.assertLessEqual(result['max_dip_db'], 0.0)

    def test_inverted_bw2_pair_shows_a_positive_overlap_bump(self):
        result = engine.evaluate_sum('bw2_overlap_bump_cut_only_trimmed')
        self.assertGreater(result['max_bump_db'], 2.5)

    def test_equal_travel_does_not_matter(self):
        near = engine.evaluate_sum(mains_distance_m=1.0, sub_distance_m=1.0)
        far = engine.evaluate_sum(mains_distance_m=9.0, sub_distance_m=9.0)
        self.assertAlmostEqual(near['rms_flatness_error_db'], far['rms_flatness_error_db'], places=9)

    def test_latency_equals_a_sub_delay(self):
        one = engine.evaluate_sum(sub_internal_dsp_latency_ms=5.0)
        two = engine.evaluate_sum(current_sub_delay_ms=5.0)
        self.assertAlmostEqual(one['rms_flatness_error_db'], two['rms_flatness_error_db'], places=12)

    def test_perfect_null_stays_finite(self):
        report = engine.analyze_sum(mains_slope='bw2', sub_slope='bw2', mains_natural_f3_hz=20.0)
        self.assertTrue(-200 <= report['current']['max_dip_db'] < -40)
        json.dumps(report, allow_nan=False)


class Solver(Base):
    CASES = ({}, {'sub_distance_m': 12.0}, {'mains_distance_m': 12.0}, {'sub_internal_dsp_latency_ms': 15.0},
             {'crossover_hz': 30.0}, {'crossover_hz': 250.0}, {'mains_slope': 'bw4', 'sub_slope': 'lr2'},
             {'mains_distance_m': 15.0, 'sub_distance_m': 0.5}, {'mains_distance_m': 0.5, 'sub_distance_m': 15.0,
                                                                  'sub_internal_dsp_latency_ms': 15.0})

    def test_delays_are_within_bounds_and_on_the_grid(self):
        for values in self.CASES:
            best = engine.solve_alignment(**values)
            for name in ('delay_ms', 'sub_delay_ms', 'mains_delay_ms'):
                self.assertTrue(0.0 <= best[name] <= 20.0, best)
                self.assertEqual(best[name] % 0.25, 0.0)

    def test_only_one_path_is_delayed(self):
        for values in self.CASES:
            best = engine.solve_alignment(**values)
            self.assertEqual(min(best['sub_delay_ms'], best['mains_delay_ms']), 0.0)
            self.assertEqual(max(best['sub_delay_ms'], best['mains_delay_ms']), best['delay_ms'])
            self.assertEqual(best['delayed_path'] == 'none', best['delay_ms'] == 0.0)

    def test_result_is_the_best_of_all_candidates(self):
        values = {'sub_distance_m': 5.0, 'mains_slope': 'bw4'}
        best = engine.solve_alignment(**values)
        errors = [engine.evaluate_sum(**values, current_sub_polarity=polarity, **{field: step * 0.25})
                  ['rms_flatness_error_db'] for polarity in engine.POLARITIES
                  for field in ('current_sub_delay_ms', 'current_mains_delay_ms') for step in range(81)]
        self.assertAlmostEqual(best['rms_flatness_error_db'], min(errors), places=8)

    def test_never_worse_than_an_on_grid_current_setting(self):
        for delay in (0.0, 2.25, 9.5, 20.0):
            values = {'current_sub_delay_ms': delay, 'sub_distance_m': 4.0}
            self.assertLessEqual(engine.solve_alignment(**values)['rms_flatness_error_db'],
                                 engine.evaluate_sum(**values)['rms_flatness_error_db'] + 1e-9)

    def test_recommendation_does_not_depend_on_the_current_delays(self):
        one = engine.solve_alignment(sub_distance_m=5.0)
        two = engine.solve_alignment(sub_distance_m=5.0, current_sub_delay_ms=11.0, current_mains_delay_ms=3.1,
                                     current_sub_polarity='inverted')
        self.assertEqual(one, two)

    def test_closer_sub_is_delayed_by_the_distance(self):
        best = engine.solve_alignment(COHERENT, mains_distance_m=5.0, sub_distance_m=2.0)
        self.assertEqual((best['delayed_path'], best['polarity']), ('sub', 'normal'))
        self.assertAlmostEqual(best['delay_ms'], 3.0 / 343 * 1000, delta=0.5)

    def test_farther_sub_delays_the_mains(self):
        best = engine.solve_alignment(COHERENT, mains_distance_m=2.0, sub_distance_m=5.0)
        self.assertEqual((best['delayed_path'], best['polarity']), ('mains', 'normal'))
        self.assertAlmostEqual(best['delay_ms'], 3.0 / 343 * 1000, delta=0.5)

    def test_out_of_reach_alignment_stays_at_or_below_the_limit(self):
        best = engine.solve_alignment(mains_distance_m=0.5, sub_distance_m=15.0, sub_internal_dsp_latency_ms=15.0)
        self.assertLessEqual(best['delay_ms'], 20.0)

    def test_flipping_the_sub_back(self):
        best = engine.solve_alignment(COHERENT, current_sub_polarity='inverted')
        self.assertEqual(best['polarity'], 'normal')
        self.assertLess(best['rms_flatness_error_db'], 0.1)


class Presets(Base):
    @classmethod
    def setUpClass(cls):
        cls.reports = {name: engine.analyze_sum(name) for name in SAFE}

    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)
        self.assertEqual(tuple(engine.list_presets()), SAFE + UNSAFE)

    def test_coherent(self):
        report = self.reports[COHERENT]
        self.assertEqual(report['flags'], ['CROSSOVER_SUM_COHERENT', 'NO_POSITIVE_NULL_BOOST_VERIFIED'])
        self.assertLess(report['current']['phase_delta_deg'], 5)
        self.assertEqual(report['optimal']['mains_delay_ms'], report['current']['mains_delay_ms'])
        self.assertIsNone(report['overlap_trim'])

    def test_suckout_is_detected(self):
        report = self.reports[SUCKOUT]
        self.assertIn('PHASE_CANCELLATION_SUCKOUT_DETECTED', report['flags'])
        self.assertNotIn('CROSSOVER_SUM_COHERENT', report['flags'])
        self.assertLess(report['current']['max_dip_db'], -9)

    def test_suckout_is_fixed_by_polarity(self):
        report = self.reports[SUCKOUT]
        self.assertIn('POLARITY_INVERSION_RECOMMENDED', report['flags'])
        self.assertEqual(report['optimal']['polarity'], 'normal')
        self.assertGreater(report['optimal']['max_dip_db'], -0.5)

    def test_latency_delays_the_mains(self):
        report = self.reports[LATENCY]
        self.assertEqual((report['optimal']['delayed_path'], report['optimal']['polarity']), ('mains', 'normal'))
        self.assertAlmostEqual(report['optimal']['mains_delay_ms'], 10.0, delta=0.5)
        self.assertEqual(report['optimal']['sub_delay_ms'], 0.0)
        self.assertIn('DELAY_ALIGNMENT_IMPROVES_SUM', report['flags'])

    def test_bump_is_trimmed(self):
        report = self.reports[BUMP]
        self.assertIn('OVERLAP_BUMP_TRIMMED_CUT_ONLY', report['flags'])
        self.assertAlmostEqual(report['overlap_trim']['gain_db'], -3.0, delta=0.1)
        self.assertAlmostEqual(report['sum_level_after_trim_db'], 0.0, places=3)

    def test_every_safe_preset_is_verified_cut_only(self):
        for report in self.reports.values():
            self.assertTrue(report['safe'])
            self.assertIn('NO_POSITIVE_NULL_BOOST_VERIFIED', report['flags'])

    def test_unsafe_presets_raise(self):
        self.refused('boost_crossover_null', preset=UNSAFE[0])
        self.refused('current_sub_delay_ms', preset=UNSAFE[1])

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for extra in ((), ('--json',), ('--emit-yaml',)):
                self.refused_cli('refused:', '--preset', name, *extra)

    def test_unknown_preset(self):
        for name in ('nope', '', 3, []):
            self.refused('preset', preset=name)
        self.refused_cli('preset:', '--preset', 'nope')
        self.refused_cli('preset:', '--preset', '')


class Trim(Base):
    def test_gain_is_the_negative_bump(self):
        for slope in ('bw2', 'bw4'):
            report = engine.analyze_sum(mains_slope=slope, sub_slope=slope, mains_natural_f3_hz=20.0)
            trim, bump = report['overlap_trim'], report['optimal']['overlap_bump_db']
            self.assertGreaterEqual(bump, 1.5)
            self.assertEqual(trim['gain_db'], -min(4.0, bump))
            self.assertEqual((trim['freq_hz'], trim['q'], trim['type']), (80.0, 1.0, 'Peaking'))

    def test_limits_of_the_trim(self):
        setup = engine._setup(None, {})
        for bump, expected in ((0.0, None), (1.4999, None), (1.5, -1.5), (3.0, -3.0), (4.0, -4.0), (9.0, -4.0)):
            trim = engine._trim(setup, {'overlap_bump_db': bump})
            self.assertEqual(trim and trim['gain_db'], expected)

    def test_lr4_needs_no_trim(self):
        self.assertIsNone(engine.overlap_trim(COHERENT))

    def test_no_trim_and_no_boost_for_a_dip(self):
        report = engine.analyze_sum(SUCKOUT)
        self.assertIsNone(report['overlap_trim'])
        self.assertNotIn('overlap_trim', report['camilladsp_config']['filters'])

    def test_trim_is_on_every_output(self):
        for step in engine.build_camilladsp_config(BUMP)['pipeline'][1:]:
            self.assertIn('overlap_trim', step['names'])


class Flags(Base):
    def test_thresholds_of_every_report(self):
        for slope in engine.SLOPES:
            for delay in (0.0, 3.0, 6.0, 9.0):
                report = engine.analyze_sum(sub_slope=slope, current_sub_delay_ms=delay)
                current, flags = report['current'], report['flags']
                self.assertEqual('CROSSOVER_SUM_COHERENT' in flags,
                                 current['phase_delta_deg'] <= 35 and current['max_dip_db'] > -2.5)
                self.assertEqual('PHASE_CANCELLATION_SUCKOUT_DETECTED' in flags, current['max_dip_db'] <= -4)
                self.assertEqual('POLARITY_INVERSION_RECOMMENDED' in flags,
                                 report['optimal']['polarity'] != current['polarity'])
                self.assertEqual('DELAY_ALIGNMENT_IMPROVES_SUM' in flags, report['delay_improvement_db'] >= 1.5)
                self.assertEqual('OVERLAP_BUMP_TRIMMED_CUT_ONLY' in flags, report['overlap_trim'] is not None)

    def test_a_flip_alone_is_not_a_delay_improvement(self):
        report = engine.analyze_sum(COHERENT, current_sub_polarity='inverted')
        self.assertGreater(report['flatness_improvement_db'], 1.5)
        self.assertNotIn('DELAY_ALIGNMENT_IMPROVES_SUM', report['flags'])

    def test_a_delay_that_is_already_right_is_not_an_improvement(self):
        report = engine.analyze_sum(LATENCY, current_mains_delay_ms=10.25)
        self.assertNotIn('DELAY_ALIGNMENT_IMPROVES_SUM', report['flags'])
        self.assertIn('CROSSOVER_SUM_COHERENT', report['flags'])

    def test_unusual_crossover_is_noted(self):
        for freq, noted in ((30.0, True), (40.0, False), (200.0, False), (250.0, True)):
            notes = engine.analyze_sum(crossover_hz=freq)['notes']
            self.assertEqual(any(note.startswith('crossover_hz') for note in notes), noted)


class Refusals(Base):
    def edge(self, field, inside, outside, **others):
        for value in inside:
            engine._setup(None, {**others, field: value})
        for value in outside:
            self.refused(field, **{**others, field: value})
            self.refused_cli(field, *(f"--{key.replace('_', '-')}={item}"
                                      for key, item in {**others, field: value}.items()))

    def test_boost(self):
        self.refused('boost_crossover_null', boost_crossover_null=True)
        self.refused_cli('boost_crossover_null', '--boost-crossover-null')

    def test_boost_must_be_a_bool(self):
        for value in (1, 0, 'false', None):
            self.refused('boost_crossover_null', boost_crossover_null=value)

    def test_sub_delay(self):
        self.edge('current_sub_delay_ms', (0, 0.0, 20, 20.0), (-0.001, 20.001))

    def test_mains_delay(self):
        self.edge('current_mains_delay_ms', (0, 0.0, 20, 20.0), (-0.001, 20.001))

    def test_latency(self):
        self.edge('sub_internal_dsp_latency_ms', (0, 15.0), (-0.1, 15.1))

    def test_crossover(self):
        self.edge('crossover_hz', (30.0, 250.0), (29.9, 250.1))

    def test_limiter(self):
        self.edge('limiter_db', (-12.0, -0.1), (-12.1, -0.05, 0.0, 3.0))

    def test_mains_distance(self):
        self.edge('mains_distance_m', (0.5, 15.0), (0.0, -1.0, 0.49, 15.1))

    def test_sub_distance(self):
        self.edge('sub_distance_m', (0.5, 15.0), (0.0, -1.0, 0.49, 15.1))

    def test_natural_f3(self):
        self.edge('mains_natural_f3_hz', (20.0, 120.0), (0.0, -65.0))

    def test_speed_of_sound(self):
        self.edge('speed_of_sound_mps', (331.0, 343.0), (0.0, -343.0))

    def test_slopes(self):
        for field in ('mains_slope', 'sub_slope'):
            self.edge(field, engine.SLOPES, ('lr8', 'LR4', ''))

    def test_polarity(self):
        self.edge('current_sub_polarity', engine.POLARITIES, ('reversed',))

    def test_enclosure(self):
        self.refused('enclosure_type', enclosure_type='bandpass')
        self.refused_cli('enclosure_type', '--enclosure-type', 'bandpass')

    def test_choices_of_another_type(self):
        for field in engine.CHOICES:
            for value in (None, 4, True, ['lr4']):
                self.refused(field, **{field: value})

    def test_ported_without_tuning(self):
        self.refused('fb_hz', enclosure_type='ported')
        self.refused_cli('fb_hz', '--enclosure-type', 'ported')

    def test_ported_subsonic_floor(self):
        self.edge('sub_hpf_hz', (30.0, 35.0), (29.9, 20.0), enclosure_type='ported', fb_hz=40.0)
        self.edge('sub_hpf_hz', (18.0,), (17.9,), enclosure_type='ported', fb_hz=20.0)

    def test_sealed_subsonic_floor(self):
        self.edge('sub_hpf_hz', (18.0, 25.0), (17.9, 0.0, -5.0))

    def test_subsonic_highpass_must_be_below_the_crossover(self):
        self.refused('sub_hpf_hz', sub_hpf_hz=80.0)

    def test_not_a_number(self):
        for field in NUMERIC:
            for value in NOT_NUMBERS:
                self.refused(field, enclosure_type='ported', **{'fb_hz': 28.0, field: value})

    def test_none_is_refused_where_a_number_is_required(self):
        for field in set(NUMERIC) - set(engine.OPTIONAL):
            self.refused(field, **{field: None})

    def test_nan_and_infinity_on_the_command_line(self):
        for value in ('nan', 'inf', '-inf', '1e999'):
            self.refused_cli('crossover_hz', f'--crossover-hz={value}')

    def test_unknown_field(self):
        self.refused('gain_db', gain_db=1.0)

    def test_wrong_arguments(self):
        for arguments in (('--nope',), ('--crossover-hz', 'eighty'), ('--crossover-hz',), ('extra',)):
            self.assertEqual(cli(*arguments).returncode, 2)


class Config(Base):
    @classmethod
    def setUpClass(cls):
        cls.reports = {name: engine.analyze_sum(name) for name in SAFE}
        cls.configs = {name: report['camilladsp_config'] for name, report in cls.reports.items()}

    def test_linter_has_no_finding(self):
        for name, config in self.configs.items():
            fb = self.reports[name]['inputs']['fb_hz']
            ported = {'ported_sub_channels': [2], 'port_tuning_hz': fb} if fb else {}
            lint = lint_dsp_config(config, speaker_mode='2.1', **ported)
            self.assertEqual((lint['verdict'], lint['safe'], lint['violations'], lint['warnings']),
                             ('pass', True, [], []), name)

    def test_linter_passes_for_every_pair_of_slopes(self):
        for mains in engine.SLOPES:
            for sub in engine.SLOPES:
                report = engine.analyze_sum(mains_slope=mains, sub_slope=sub, enclosure_type='ported', fb_hz=35.0)
                self.assertEqual(report['dsp_linter']['verdict'], 'pass')

    def test_no_gain_is_above_zero(self):
        for config in self.configs.values():
            self.assertLessEqual(max(gains(config)), 0.0)

    def test_limiter_is_last_on_every_output(self):
        for config in self.configs.values():
            covered = []
            for step in config['pipeline'][1:]:
                covered += step['channels']
                self.assertEqual(step['names'][-1], 'output_limiter')
                self.assertEqual(step['names'].count('output_limiter'), 1)
            self.assertEqual(sorted(covered), [0, 1, 2])
            self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], -1.0)

    def test_crossover_filters_match_the_slopes(self):
        names = {'lr2': ('LinkwitzRiley', 2), 'bw2': ('Butterworth', 2), 'lr4': ('LinkwitzRiley', 4),
                 'bw4': ('Butterworth', 4)}
        for slope, (family, order) in names.items():
            filters = engine.build_camilladsp_config(mains_slope=slope, sub_slope=slope)['filters']
            for name, kind in (('mains_highpass', 'Highpass'), ('sub_lowpass', 'Lowpass')):
                self.assertEqual(filters[name]['parameters'], {'type': family + kind, 'freq': 80.0, 'order': order})

    def test_emitted_chain_is_the_modeled_one(self):
        """The level and the relative phase that the linter computes from the config match the recommendation."""
        for name, config in self.configs.items():
            setup, best = self.reports[name]['inputs'], self.reports[name]['optimal']
            freqs = [50.0, 80.0, 125.0]
            left, _, sub = analyze_chain_response(config, frequencies_hz=freqs)['channels']
            for index, freq in enumerate(freqs):
                trim = 0.0
                if self.reports[name]['overlap_trim']:
                    gain = self.reports[name]['overlap_trim']['gain_db']
                    s, a = 1j * freq / 80, 10 ** (gain / 40)
                    trim = db((s * s + s * a + 1) / (s * s + s / a + 1))
                mains = engine.electrical_response(freq, 80.0, setup['mains_slope'], 'highpass')
                self.assertAlmostEqual(left['magnitude_db'][index], db(mains) + trim, places=1)
                lag = -360 * freq * (best['mains_delay_ms'] - best['sub_delay_ms']) / 1000
                low = engine.electrical_response(freq, 80.0, setup['sub_slope'], 'lowpass')
                x = 1j * freq / setup['sub_hpf_hz']
                low *= x * x / (x * x + math.sqrt(2) * x + 1) * (-1 if best['polarity'] == 'inverted' else 1)
                self.close_angle(left['phase_deg'][index] - sub['phase_deg'][index], degrees(mains / low) + lag, 0)

    def test_delay_is_on_the_recommended_path(self):
        for name, path in ((LATENCY, 'mains'), (SUCKOUT, 'sub')):
            config, best = self.configs[name], self.reports[name]['optimal']
            delays = {key: item for key, item in config['filters'].items() if item['type'] == 'Delay'}
            self.assertEqual(list(delays), [f'{path}_delay'])
            self.assertEqual(delays[f'{path}_delay']['parameters'],
                             {'delay': best['delay_ms'], 'unit': 'ms', 'subsample': False})
            self.assertIn(f'{path}_delay', config['pipeline'][1 if path == 'mains' else 2]['names'])

    def test_polarity_filter(self):
        for name, config in self.configs.items():
            inverted = self.reports[name]['optimal']['polarity'] == 'inverted'
            self.assertEqual('sub_polarity' in config['filters'], inverted)
        self.assertEqual(self.configs[BUMP]['filters']['sub_polarity']['parameters'],
                         {'gain': 0.0, 'inverted': True, 'mute': False})
        self.assertIn('sub_polarity', self.configs[BUMP]['pipeline'][2]['names'])

    def test_default_subsonic_highpass(self):
        for values, expected in (({}, 20.0), ({'enclosure_type': 'ported', 'fb_hz': 20.0}, 18.0),
                                 ({'enclosure_type': 'ported', 'fb_hz': 40.0}, 30.0)):
            filters = engine.build_camilladsp_config(**values)['filters']
            self.assertEqual(filters['sub_subsonic_highpass']['parameters']['freq'], expected)

    def test_devices_are_placeholders(self):
        for config in self.configs.values():
            for name in ('capture', 'playback'):
                self.assertEqual(config['devices'][name]['device'], f'hw:{name.upper()}_PLACEHOLDER')

    def test_changed_configs_are_refused(self):
        changes = ((('filters', 'overlap_trim', 'parameters', 'gain'), 3.0),
                   (('filters', 'sub_polarity', 'parameters', 'gain'), 0.1),
                   (('filters', 'mains_delay', 'parameters', 'delay'), -1.0),
                   (('filters', 'mains_delay', 'parameters', 'delay'), 20.5),
                   (('filters', 'output_limiter', 'parameters', 'clip_limit'), 0.0),
                   (('filters', 'sub_subsonic_highpass', 'parameters', 'freq'), 10.0),
                   (('pipeline', 1, 'names'), ['output_limiter', 'mains_highpass']),
                   (('mixers', 'bass_management', 'mapping', 0, 'sources', 0, 'gain'), 1.0))
        for path, value in changes:
            config = copy.deepcopy(self.configs[BUMP])
            target = config
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            with self.assertRaises(Error, msg=path):
                engine.render_yaml(config)

    def test_other_objects_are_not_rendered(self):
        for config in (None, {}, [], {'filters': {}}, 'text'):
            with self.assertRaises(Error):
                engine.render_yaml(config)

    def test_yaml_round_trip_if_pyyaml_is_there(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML is not installed')
        for name, config in self.configs.items():
            text = engine.render_yaml(config, self.reports[name]['inputs']['fb_hz'])
            self.assertEqual(yaml.safe_load(text), config)


class CommandLine(Base):
    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split(':')[0] for line in done.stdout.splitlines()], list(engine.PRESETS))
        self.assertEqual(json.loads(cli('--list-presets', '--json').stdout), engine.list_presets())

    def test_default_preset(self):
        self.assertEqual(json.loads(cli('--json').stdout)['preset'], COHERENT)

    def test_json(self):
        def strict(name):
            raise AssertionError(name)
        for name in SAFE:
            done = cli('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            report = json.loads(done.stdout, parse_constant=strict)
            self.assertEqual(report, engine.analyze_sum(name))
            for state in ('current', 'optimal'):
                self.assertLessEqual({'phase_delta_deg', 'max_dip_db', 'max_bump_db', 'rms_flatness_error_db'},
                                     set(report[state]))
            self.assertEqual(report['dsp_linter'],
                             {'verdict': 'pass', 'safe': True, 'violations': [], 'warnings': []})

    def test_text(self):
        done = cli('--preset', BUMP)
        self.assertEqual(done.returncode, 0)
        for part in ('Current:', 'Optimal:', 'Overlap trim: -2.95 dB at 80 Hz', 'DSP linter: pass',
                     'OVERLAP_BUMP_TRIMMED_CUT_ONLY'):
            self.assertIn(part, done.stdout)

    def test_yaml(self):
        for name in SAFE:
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            for part in ('filters:', 'pipeline:', 'type: Limiter', 'clip_limit: -1.0', 'hw:CAPTURE_PLACEHOLDER'):
                self.assertIn(part, done.stdout)
            for gain in re.findall(r'gain: (\S+)', done.stdout):
                self.assertLessEqual(float(gain), 0.0)

    def test_json_with_yaml(self):
        report = json.loads(cli('--preset', LATENCY, '--json', '--emit-yaml').stdout)
        self.assertEqual(report['camilladsp_yaml'], engine.render_yaml(report['camilladsp_config'], 28.0))

    def test_every_field_is_an_option(self):
        values = {'crossover_hz': 90.0, 'mains_slope': 'bw4', 'sub_slope': 'lr2', 'mains_natural_f3_hz': 50.0,
                  'mains_distance_m': 2.0, 'sub_distance_m': 4.0, 'sub_internal_dsp_latency_ms': 3.0,
                  'current_sub_delay_ms': 1.0, 'current_mains_delay_ms': 2.0, 'current_sub_polarity': 'inverted',
                  'enclosure_type': 'ported', 'fb_hz': 30.0, 'sub_hpf_hz': 25.0, 'limiter_db': -3.0,
                  'speed_of_sound_mps': 340.0}
        arguments = [part for key, item in values.items() for part in (f"--{key.replace('_', '-')}", str(item))]
        inputs = json.loads(cli('--json', *arguments).stdout)['inputs']
        self.assertEqual(inputs, {**values, 'boost_crossover_null': False})


class Repository(Base):
    def test_registered(self):
        TESTS = runner_tests()
        self.assertIn('bass_management_sum_engine.py', TESTS)

    def test_guide_names_every_preset_and_flag(self):
        text = (ROOT / 'docs' / 'bass-management-sum-engine.md').read_text(encoding='utf-8')
        for name in (*engine.PRESETS, 'CROSSOVER_SUM_COHERENT', 'PHASE_CANCELLATION_SUCKOUT_DETECTED',
                     'POLARITY_INVERSION_RECOMMENDED', 'DELAY_ALIGNMENT_IMPROVES_SUM',
                     'OVERLAP_BUMP_TRIMMED_CUT_ONLY', 'NO_POSITIVE_NULL_BOOST_VERIFIED'):
            self.assertIn(name, text)

    def test_output_in_the_guide_is_current(self):
        text = (ROOT / 'docs' / 'bass-management-sum-engine.md').read_text(encoding='utf-8')
        for name in (SUCKOUT, LATENCY, BUMP):
            self.assertIn(engine._report_text(engine.analyze_sum(name)), text)


if __name__ == '__main__':
    unittest.main()
