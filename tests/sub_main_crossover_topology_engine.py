"""Tests of garage_audio.sub_main_crossover_topology_engine. Synthetic: no device, no network, no audio."""
import contextlib
import copy
import functools
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import dsp_linter  # noqa: E402
from garage_audio import sub_main_crossover_topology_engine as engine  # noqa: E402

_SPEC = importlib.util.spec_from_file_location('smx_yaml_reader', ROOT / 'examples/dsp-linter/lint_dsp_config.py')
YAML = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(YAML)

MODULE = 'garage_audio.sub_main_crossover_topology_engine'
DOC = ROOT / 'docs/sub-main-crossover-topology-engine.md'
ENVIRONMENT = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1', 'COLUMNS': '100'}
SAFE = ('compact_sealed_mains_ported_sub_80hz', 'ported_bookshelf_high_f3_100hz_relief',
        'floorstanding_mains_60hz_lr4', 'asymmetric_bw2_sealed_main_to_lr4')
UNSAFE = ('unsafe_subsonic_below_floor', 'unsafe_negative_delay')
BASE = {'main_f3_hz': 70.0, 'sub_fb_hz': 28.0, 'fc_min_hz': 80.0, 'fc_max_hz': 80.0}
PORTED = {**BASE, 'sub_alignment': 'ported'}
BASE_ARGUMENTS = ('--main-f3-hz', '70', '--sub-fb-hz', '28', '--fc-min-hz', '80', '--fc-max-hz', '80')
FREQS = [80 * 2 ** (n / 6) for n in range(-18, 19)]


def cli(*arguments):
    return subprocess.run([sys.executable, '-m', MODULE, *arguments], cwd=ROOT, env=ENVIRONMENT, text=True,
                          capture_output=True, timeout=120)


def call(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = engine.main(list(arguments))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


@functools.cache
def built(preset):
    return engine.dsp_config(preset)


@functools.cache
def full_grid():
    return engine.analyze(main_f3_hz=80.0, sub_fb_hz=25.0)


def db(value):
    return 20 * math.log10(abs(value))


def degrees(value):
    return math.degrees(math.atan2(value.imag, value.real))


def high(family, freq, corner=80.0):
    return engine.electronic_response(family, 'highpass', corner, freq)


def low(family, freq, corner=80.0):
    return engine.electronic_response(family, 'lowpass', corner, freq)


class ElectronicFilterTests(unittest.TestCase):
    def test_linkwitz_riley_is_6_db_down_at_the_corner(self):
        for family in ('LR2', 'LR4', 'LR8'):
            for response in (high, low):
                self.assertAlmostEqual(db(response(family, 80.0)), -6.0206, 3)

    def test_butterworth_is_3_db_down_at_the_corner(self):
        for family in ('BW2', 'BW3', 'BW4'):
            for response in (high, low):
                self.assertAlmostEqual(db(response(family, 80.0)), -3.0103, 3)

    def test_magnitudes_match_the_closed_form(self):
        for family, (order, times) in engine.FAMILIES.items():
            for freq in FREQS:
                expected = (1 + (freq / 80) ** (2 * order)) ** (-times / 2)
                self.assertAlmostEqual(abs(low(family, freq)), expected, 9)

    def test_highpass_mirrors_lowpass(self):
        for family in engine.FAMILIES:
            for freq in FREQS:
                self.assertAlmostEqual(high(family, freq), low(family, 6400 / freq).conjugate(), 9)

    def test_slopes_per_octave(self):
        for family in engine.FAMILIES:
            slope = db(low(family, 80 * 64)) - db(low(family, 80 * 128))
            self.assertAlmostEqual(slope, 6.0206 * int(family[2:]), 1)

    def test_phase_at_the_corner(self):
        for family, expected in (('LR2', 90), ('BW2', 90), ('BW3', 135)):
            self.assertAlmostEqual(degrees(high(family, 80.0)), expected, 6)
            self.assertAlmostEqual(degrees(low(family, 80.0)), -expected, 6)

    def test_lr4_phase_at_the_corner_is_180(self):
        self.assertAlmostEqual(abs(degrees(high('LR4', 80.0))), 180, 6)

    def test_lr4_branches_are_in_phase_everywhere(self):
        for freq in FREQS:
            self.assertAlmostEqual(degrees(high('LR4', freq) / low('LR4', freq)), 0, 6)

    def test_lr4_and_lr8_sum_flat(self):
        for family in ('LR4', 'LR8'):
            for freq in FREQS:
                self.assertAlmostEqual(db(high(family, freq) + low(family, freq)), 0, 9)

    def test_lr2_sums_flat_only_inverted(self):
        for freq in FREQS:
            self.assertAlmostEqual(db(high('LR2', freq) - low('LR2', freq)), 0, 9)
        self.assertLess(abs(high('LR2', 80.0) + low('LR2', 80.0)), 1e-12)

    def test_bw2_cancels_normal_and_peaks_3_db_inverted(self):
        self.assertLess(abs(high('BW2', 80.0) + low('BW2', 80.0)), 1e-12)
        self.assertAlmostEqual(db(high('BW2', 80.0) - low('BW2', 80.0)), 3.0103, 3)

    def test_bw3_sums_flat_in_either_polarity(self):
        for freq in FREQS:
            for sign in (1, -1):
                self.assertAlmostEqual(db(high('BW3', freq) + sign * low('BW3', freq)), 0, 9)

    def test_bw4_peaks_3_db_at_the_corner(self):
        self.assertAlmostEqual(db(high('BW4', 80.0) + low('BW4', 80.0)), 3.0103, 3)

    def test_unknown_family_and_kind(self):
        for arguments in (('LR6', 'highpass'), ('LR4', 'bandpass')):
            with self.assertRaises(engine.CrossoverTopologyError):
                engine.electronic_response(*arguments, 80.0, 80.0)

    def test_wrap(self):
        for angle, expected in ((0, 0), (180, 180), (-180, 180), (190, -170), (-190, 170), (725, 5)):
            self.assertAlmostEqual(engine.wrap_deg(angle), expected)


class AcousticTests(unittest.TestCase):
    def test_every_main_alignment_is_3_db_down_at_f3(self):
        for more in ({}, {'main_q': 'bessel'}, {'main_q': 1.1}, {'main_q': 0.4}, {'main_alignment': 'ported'}):
            setup = engine.make_setup(**{**BASE, **more})
            self.assertAlmostEqual(db(engine.main_acoustic(setup, 70.0)), -3.0103, 3)

    def test_main_slopes(self):
        for alignment, slope in (('sealed', 12.04), ('ported', 24.08)):
            setup = engine.make_setup(**BASE, main_alignment=alignment)
            rise = db(engine.main_acoustic(setup, 2.0)) - db(engine.main_acoustic(setup, 1.0))
            self.assertAlmostEqual(rise, slope, 1)

    def test_named_q(self):
        self.assertAlmostEqual(engine.make_setup(**BASE).main_q, 0.7071, 4)
        self.assertAlmostEqual(engine.make_setup(**BASE, main_q='bessel').main_q, 0.5774, 4)

    def test_sealed_corner(self):
        self.assertAlmostEqual(engine.sealed_corner_hz(70.0, math.sqrt(0.5)), 70.0, 9)
        # A high Q holds the level up, so the resonance is above f3; a low Q droops early.
        self.assertGreater(engine.sealed_corner_hz(70.0, 1.2), 70.0)
        self.assertLess(engine.sealed_corner_hz(70.0, 0.5), 70.0)

    def test_bw2_on_a_sealed_main_is_an_acoustic_lr4(self):
        setup = engine.make_setup(**{**BASE, 'main_f3_hz': 80.0})
        for freq in FREQS:
            self.assertAlmostEqual(engine.main_response(setup, 80.0, 'BW2', freq), high('LR4', freq), 9)

    def test_lr4_on_a_sealed_main_is_9_db_down_and_90_degrees_off(self):
        setup = engine.make_setup(**{**BASE, 'main_f3_hz': 80.0})
        value = engine.main_response(setup, 80.0, 'LR4', 80.0)
        self.assertAlmostEqual(db(value), -9.031, 3)
        self.assertAlmostEqual(degrees(value / high('LR4', 80.0)), 90, 6)

    def test_bw4_on_a_ported_main_is_an_acoustic_lr8(self):
        setup = engine.make_setup(**{**BASE, 'main_f3_hz': 80.0}, main_alignment='ported')
        for freq in FREQS:
            self.assertAlmostEqual(engine.main_response(setup, 80.0, 'BW4', freq), high('LR8', freq), 9)

    def test_sub_box_and_natural_lowpass(self):
        setup = engine.make_setup(**BASE, sub_natural_lpf_hz=2000.0)
        self.assertAlmostEqual(db(engine.sub_acoustic(setup, 28.0)), -3.01, 2)
        setup = engine.make_setup(**BASE, sub_natural_lpf_hz=200.0)
        self.assertAlmostEqual(db(engine.sub_acoustic(setup, 200.0)), -3.01, 2)

    def test_ported_sub_includes_the_subsonic_filter(self):
        setup = engine.make_setup(**PORTED)
        without = low('LR4', 25.0) * engine.sub_acoustic(setup, 25.0)
        expected = without * engine.butterworth(4, 'highpass', 19.6, 25.0)
        self.assertAlmostEqual(engine.sub_response(setup, 80.0, 'LR4', 25.0), expected, 12)


class OptimizerTests(unittest.TestCase):
    def test_default_grid(self):
        self.assertEqual(engine.candidate_frequencies(engine.make_setup(main_f3_hz=70.0, sub_fb_hz=28.0)),
                         [float(freq) for freq in range(50, 141, 5)])

    def test_custom_grid(self):
        setup = engine.make_setup(main_f3_hz=70.0, sub_fb_hz=28.0, fc_min_hz=60, fc_max_hz=66, fc_step_hz=2.5)
        self.assertEqual(engine.candidate_frequencies(setup), [60.0, 62.5, 65.0])

    def test_all_candidates_are_evaluated(self):
        self.assertEqual(full_grid()['candidates_evaluated'], 19 * 6 * 6)

    def test_ranking_is_by_ripple_then_phase(self):
        report = full_grid()
        keys = [(item['ripple_db'], abs(item['phase_mismatch_deg'])) for item in report['ranking']]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(report['best'], report['ranking'][0])

    def test_equal_ripple_is_decided_by_phase(self):
        record = {**full_grid()['best'], 'ripple_db': 0.5}
        items = [{**record, 'phase_mismatch_deg': angle} for angle in (40.0, -10.0, 20.0)]
        self.assertEqual(min(items, key=engine._rank)['phase_mismatch_deg'], -10.0)

    def test_best_beats_a_direct_evaluation_of_others(self):
        best = full_grid()['best']
        for fc in (60.0, 80.0, 100.0):
            for pair in (('LR4', 'LR4'), ('BW2', 'LR4'), ('LR2', 'LR2')):
                other = engine.evaluate_topology(fc, *pair, main_f3_hz=80.0, sub_fb_hz=25.0)
                self.assertLessEqual(best['ripple_db'], other['ripple_db'])

    def test_alignment_lowers_ripple_and_phase_error(self):
        values = {'main_f3_hz': 80.0, 'sub_fb_hz': 25.0}
        before = engine.evaluate_topology(80.0, 'LR4', 'LR4', aligned=False, **values)
        after = engine.evaluate_topology(80.0, 'LR4', 'LR4', **values)
        self.assertLess(after['ripple_db'], before['ripple_db'] - 2)
        self.assertLess(abs(after['phase_mismatch_deg']), abs(before['phase_mismatch_deg']) - 45)

    def test_ideal_lr2_needs_an_inverted_sub(self):
        record = engine.evaluate_topology(100.0, 'LR2', 'LR2', main_f3_hz=15.0, sub_fb_hz=10.0,
                                          sub_natural_lpf_hz=2000.0, delay_ms=0.0)
        self.assertEqual(record['polarity'], 'inverted')

    def test_ideal_lr4_needs_a_normal_sub(self):
        record = engine.evaluate_topology(100.0, 'LR4', 'LR4', main_f3_hz=15.0, sub_fb_hz=10.0,
                                          sub_natural_lpf_hz=2000.0)
        self.assertEqual(record['polarity'], 'normal')
        self.assertLess(record['ripple_db'], 0.5)

    def test_delays_are_within_bounds_and_name_a_branch(self):
        for record in full_grid()['ranking'] + [built(name)['report']['best'] for name in SAFE]:
            self.assertTrue(0.0 <= record['delay_ms'] <= 20.0)
            self.assertEqual(record['delay_branch'] == 'none', record['delay_ms'] == 0)
            self.assertIn(record['delay_branch'], ('none', 'main', 'sub'))
            self.assertTrue(-180 < record['phase_mismatch_deg'] <= 180)

    def test_fixed_delay_and_polarity_are_kept(self):
        for branch in engine.BRANCHES:
            for polarity in engine.POLARITIES:
                best = engine.analyze(**BASE, delay_ms=4.5, delay_branch=branch, polarity=polarity)['best']
                self.assertEqual((best['delay_ms'], best['delay_branch'], best['polarity']), (4.5, branch, polarity))

    def test_delay_sign_matches_an_independent_sum(self):
        # The sub 2 ms late: its phase falls, so the main leads by 360 * 80 Hz * 2 ms = 57.6 degrees more.
        plain = engine.evaluate_topology(80.0, 'LR4', 'LR4', aligned=False, **BASE)
        late = engine.evaluate_topology(80.0, 'LR4', 'LR4', delay_ms=2.0, delay_branch='sub', polarity='normal', **BASE)
        self.assertAlmostEqual(late['phase_mismatch_deg'] - plain['phase_mismatch_deg'], 57.6, 1)

    def test_family_restriction(self):
        best = engine.analyze(**BASE, main_hpf='BW3', sub_lpf=['LR8'])
        self.assertEqual((best['best']['main_hpf'], best['best']['sub_lpf'], best['candidates_evaluated']),
                         ('BW3', 'LR8', 1))


class AsymmetryTests(unittest.TestCase):
    def test_bw2_beats_symmetric_lr4_as_is_near_f3(self):
        for fc in (70.0, 80.0, 90.0):
            values = {'main_f3_hz': 80.0, 'sub_fb_hz': 25.0, 'aligned': False}
            symmetric = engine.evaluate_topology(fc, 'LR4', 'LR4', **values)
            asymmetric = engine.evaluate_topology(fc, 'BW2', 'LR4', **values)
            self.assertLess(asymmetric['ripple_db'], symmetric['ripple_db'] - 2)
            self.assertLess(abs(asymmetric['phase_mismatch_deg']), abs(symmetric['phase_mismatch_deg']) - 60)

    def test_comparison_reports_the_improvement(self):
        compared = built('asymmetric_bw2_sealed_main_to_lr4')['report']['comparison']
        self.assertTrue(compared['within_one_octave_of_f3'])
        self.assertEqual((compared['asymmetric_as_is']['main_hpf'], compared['asymmetric_as_is']['sub_lpf']),
                         ('BW2', 'LR4'))
        self.assertGreater(compared['improvement_as_is']['ripple_db'], 2.5)
        self.assertGreater(compared['improvement_as_is']['phase_deg'], 80)

    def test_an_aligned_symmetric_pair_catches_up_but_needs_the_delay(self):
        # The honest limit of the claim: delay repairs the symmetric pair in the crossover region.
        compared = built('asymmetric_bw2_sealed_main_to_lr4')['report']['comparison']
        self.assertLess(compared['symmetric_aligned']['ripple_db'], 1)
        self.assertGreater(compared['symmetric_aligned']['delay_ms'], 3)
        self.assertLess(compared['asymmetric_aligned']['delay_ms'], 0.1)

    def test_far_above_f3_the_mains_do_not_disturb_lr4(self):
        near = engine.evaluate_topology(80.0, 'LR4', 'LR4', aligned=False, main_f3_hz=80.0, sub_fb_hz=15.0)
        far = engine.evaluate_topology(80.0, 'LR4', 'LR4', aligned=False, main_f3_hz=20.0, sub_fb_hz=15.0)
        self.assertLess(far['ripple_db'], near['ripple_db'])

    def test_octave_flag(self):
        self.assertFalse(built('floorstanding_mains_60hz_lr4')['report']['comparison']['within_one_octave_of_f3'])


class RefusalTests(unittest.TestCase):
    def refused(self, code, *arguments):
        status, out, err = call(*arguments)
        self.assertEqual((status, out), (2, ''), arguments)
        self.assertTrue(err.startswith('error: '), err)
        status, out, _ = call(*arguments, '--json')
        self.assertEqual((status, json.loads(out)['code']), (2, code), arguments)

    def test_subsonic_floor(self):
        for tuning, floor in ((20.0, 18.0), (25.0, 18.0), (40.0, 28.0)):
            self.assertAlmostEqual(engine.subsonic_floor_hz(tuning), floor)
            values = {**PORTED, 'sub_fb_hz': tuning}
            self.assertEqual(engine.make_setup(**values, subsonic_hz=floor).subsonic_hz, floor)
            with self.assertRaises(engine.CrossoverTopologyError) as caught:
                engine.make_setup(**values, subsonic_hz=floor - 0.01)
            self.assertEqual(caught.exception.code, 'subsonic_below_floor')

    def test_default_subsonic_is_never_below_the_floor(self):
        for tenth in range(100, 700):
            setup = engine.make_setup(**{**PORTED, 'sub_fb_hz': tenth / 10})
            self.assertGreaterEqual(setup.subsonic_hz, max(18.0, 0.7 * tenth / 10))

    def test_subsonic_cli(self):
        self.refused('subsonic_below_floor', *BASE_ARGUMENTS, '--sub-alignment', 'ported', '--subsonic-hz', '17.9')

    def test_delay_cli(self):
        for value in ('-0.01', '20.01'):
            self.refused('delay_out_of_range', *BASE_ARGUMENTS, '--delay-ms', value)

    def test_delay_limits_are_allowed(self):
        for value in (0.0, 20.0):
            self.assertEqual(engine.make_setup(**BASE, delay_ms=value).delay_ms, value)

    def test_eq_boost(self):
        for option in ('--eq', '--shelf'):
            self.refused('eq_boost_refused', *BASE_ARGUMENTS, option, '50:0.1')

    def test_shelf_q(self):
        self.refused('out_of_range', *BASE_ARGUMENTS, '--shelf', '50:-3:0.708')
        self.assertEqual(engine.make_setup(**BASE, shelves=[(50, -3, 0.7071)]).shelves, ((50.0, -3.0, 0.7071),))

    def test_limiter(self):
        for value in ('-12.1', '-0.09', '0'):
            self.refused('limiter_out_of_range', *BASE_ARGUMENTS, '--limiter-dbfs', value)
        for value in (-12.0, -0.1):
            self.assertEqual(engine.make_setup(**BASE, limiter_dbfs=value).limiter_dbfs, value)

    def test_non_finite_numbers(self):
        for option in ('--main-f3-hz', '--sub-fb-hz', '--delay-ms', '--limiter-dbfs', '--fc-step-hz', '--main-q'):
            for value in ('nan', 'inf'):
                self.refused('invalid_number', *BASE_ARGUMENTS, option, value)
        self.refused('invalid_number', *BASE_ARGUMENTS, '--sub-alignment', 'ported', '--subsonic-hz', 'nan')

    def test_wrong_types(self):
        for value in (True, '80', [80], 10 ** 400):
            for name in ('main_f3_hz', 'sub_natural_lpf_hz', 'delay_ms'):
                with self.assertRaises(engine.CrossoverTopologyError):
                    engine.make_setup(**{**BASE, name: value})

    def test_out_of_range_crossover(self):
        for option, value in (('--fc-min-hz', '49'), ('--fc-max-hz', '141'), ('--fc-step-hz', '0')):
            self.refused('out_of_range', *BASE_ARGUMENTS, option, value)
        self.refused('invalid_argument', *BASE_ARGUMENTS, '--fc-max-hz', '60')

    def test_unknown_names(self):
        for option in ('--main-alignment', '--sub-alignment', '--main-hpf', '--sub-lpf', '--main-q', '--polarity',
                       '--preset'):
            self.refused('unknown_choice', *BASE_ARGUMENTS, option, 'horn')
        self.refused('unknown_choice', *BASE_ARGUMENTS, '--delay-ms', '1', '--delay-branch', 'horn')

    def test_missing_and_conflicting_values(self):
        self.refused('missing_field')
        self.refused('missing_field', *BASE_ARGUMENTS, '--delay-branch', 'sub')
        self.refused('conflict', *BASE_ARGUMENTS, '--subsonic-hz', '20')
        self.refused('conflict', *BASE_ARGUMENTS, '--main-alignment', 'ported', '--main-q', '0.7')

    def test_unknown_field(self):
        with self.assertRaises(engine.CrossoverTopologyError):
            engine.analyze(**BASE, volume=11)

    def test_parser_errors(self):
        for arguments in (('--nonsense',), ('--main-f3-hz', 'x'), ('--eq', '50'), ('--json', '--yaml')):
            status, out, err = call(*arguments)
            self.assertEqual((status, out), (2, ''))
            self.assertTrue(err.startswith('error: '))

    def test_finished_configurations_are_checked_again(self):
        good = built(SAFE[0])['config']
        engine.check_bounds(good, 28.0)

        def broken(change):
            config = copy.deepcopy(good)
            change(config)
            with self.assertRaises(engine.CrossoverTopologyError) as caught:
                engine.check_bounds(config, 28.0)
            self.assertEqual(caught.exception.code, 'unsafe_config')

        def add(kind, **parameters):
            return lambda config: config['filters'].update(extra={'type': kind, 'parameters': parameters})

        broken(add('Gain', gain=0.1))
        broken(add('Biquad', type='Lowshelf', freq=50.0, q=0.8, gain=-3.0))
        broken(add('Delay', delay=-1.0, unit='ms'))
        broken(add('Delay', delay=21.0, unit='ms'))
        broken(add('Limiter', clip_limit=0.0))
        broken(lambda config: config['pipeline'][1]['names'].pop())
        broken(lambda config: config['pipeline'][3]['names'].remove('sub_subsonic'))
        broken(lambda config: config['filters']['sub_subsonic']['parameters'].update(freq=19.0))
        broken(lambda config: config.pop('filters'))


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)

    def test_crossover_frequencies(self):
        self.assertEqual([built(name)['report']['best']['fc_hz'] for name in SAFE], [80.0, 100.0, 60.0, 80.0])

    def test_predicted_ripple_is_small(self):
        for name in SAFE:
            self.assertLess(built(name)['report']['best']['ripple_db'], 1.5, name)

    def test_floorstanding_is_lr4(self):
        best = built('floorstanding_mains_60hz_lr4')['report']['best']
        self.assertEqual((best['main_hpf'], best['sub_lpf']), ('LR4', 'LR4'))

    def test_relief_crossover_is_better_than_one_at_f3(self):
        name = 'ported_bookshelf_high_f3_100hz_relief'
        at_f3 = engine.analyze(name, fc_min_hz=65.0, fc_max_hz=65.0)['best']
        self.assertLess(built(name)['report']['best']['ripple_db'], at_f3['ripple_db'])

    def test_unsafe_presets_are_refused(self):
        for name, code in zip(UNSAFE, ('subsonic_below_floor', 'delay_out_of_range')):
            for function in (engine.analyze, engine.dsp_config):
                with self.assertRaises(engine.CrossoverTopologyError) as caught:
                    function(name)
                self.assertEqual(caught.exception.code, code)

    def test_values_replace_those_of_a_preset(self):
        self.assertEqual(engine.make_setup(SAFE[0], main_f3_hz=60.0).main_f3_hz, 60.0)


class ConfigTests(unittest.TestCase):
    def test_yaml_of_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            result = built(name)
            parsed = YAML.parse_yaml(result['yaml'])
            self.assertEqual(parsed, result['config'], name)
            report = dsp_linter.lint_dsp_config(parsed, **result['lint_options'])
            self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []), name)

    def test_linter_gets_the_port_tuning(self):
        self.assertEqual(built(SAFE[0])['lint_options']['port_tuning_hz'], 28.0)
        self.assertEqual(built(SAFE[0])['lint_options']['ported_sub_channels'], [2])
        self.assertIsNone(built('floorstanding_mains_60hz_lr4')['lint_options']['port_tuning_hz'])

    def test_limiter_is_last_in_every_chain(self):
        for name in SAFE:
            steps = [step for step in built(name)['config']['pipeline'] if step['type'] == 'Filter']
            self.assertEqual([step['channels'] for step in steps], [[0], [1], [2]])
            self.assertTrue(all(step['names'][-1] == 'output_limiter' for step in steps))

    def test_every_family_makes_a_clean_configuration(self):
        for family in engine.FAMILIES:
            result = engine.dsp_config(**PORTED, main_hpf=family, sub_lpf=family)
            self.assertEqual(result['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})
            order = result['config']['filters']['mains_highpass']['parameters']['order']
            self.assertEqual(order, int(family[2:]))

    def test_delay_and_polarity_reach_the_right_outputs(self):
        for branch, channels in (('main', {0, 1}), ('sub', {2})):
            config = engine.dsp_config(**BASE, delay_ms=3.0, delay_branch=branch, polarity='inverted')['config']
            steps = config['pipeline'][1:]
            self.assertEqual({step['channels'][0] for step in steps if f'{branch}_delay' in step['names']}, channels)
            self.assertEqual({step['channels'][0] for step in steps if 'sub_polarity' in step['names']}, {2})

    def test_cuts_are_on_every_output(self):
        result = engine.dsp_config(**BASE, eq=[(60, -4, 3)], shelves=[(90, -2)])
        for step in result['config']['pipeline'][1:]:
            self.assertEqual(step['names'][-3:], ['eq_1', 'shelf_1', 'output_limiter'])
        self.assertEqual(result['lint']['warnings'], [])

    def test_predicted_electronics_match_the_digital_filters(self):
        config = built('asymmetric_bw2_sealed_main_to_lr4')['config']
        response = dsp_linter.analyze_chain_response(config, frequencies_hz=[40.0, 80.0, 160.0])
        for channel, family, kind in ((0, 'BW2', high), (2, 'LR4', low)):
            for value, freq in zip(response['channels'][channel]['magnitude_db'], (40.0, 80.0, 160.0)):
                self.assertAlmostEqual(value, db(kind(family, freq)), delta=0.03)


class CommandLineTests(unittest.TestCase):
    def test_json(self):
        done = cli('--preset', SAFE[0], '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        report = json.loads(done.stdout)
        self.assertEqual(report['best'], built(SAFE[0])['report']['best'])
        self.assertEqual(report['lint']['verdict'], 'pass')
        self.assertEqual(report['config'], built(SAFE[0])['config'])

    def test_yaml(self):
        for name in SAFE:
            self.assertEqual(call('--preset', name, '--yaml'), (0, built(name)['yaml'] + '\n', ''))

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for output in ((), ('--yaml',)):
                done = cli('--preset', name, *output)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn('error: ', done.stderr)
                self.assertNotIn('Traceback', done.stderr)

    def test_list_presets(self):
        status, out, _ = call('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(engine.PRESETS)))
        self.assertEqual(list(json.loads(call('--list-presets', '--json')[1])), list(engine.PRESETS))

    def test_all_options(self):
        status, out, _ = call(
            '--main-alignment', 'sealed', '--main-f3-hz', '75', '--main-q', 'bessel', '--sub-alignment', 'ported',
            '--sub-fb-hz', '30', '--sub-natural-lpf-hz', '300', '--fc-min-hz', '70', '--fc-max-hz', '90',
            '--fc-step-hz', '10', '--main-hpf', 'BW2', '--main-hpf', 'LR4', '--sub-lpf', 'LR4', '--subsonic-hz', '22',
            '--limiter-dbfs', '-3', '--eq', '55:-4:3', '--shelf', '90:-2', '--json')
        report = json.loads(out)
        self.assertEqual((status, report['candidates_evaluated'], report['inputs']['main_q']), (0, 6, 0.5774))

    def test_help(self):
        status, out, _ = call('--help')
        self.assertEqual(status, 0)
        self.assertIn('--list-presets', out)


class DocumentationTests(unittest.TestCase):
    def test_every_console_block(self):
        blocks = re.findall(r'^```console\n(.*?)^```$', DOC.read_text(encoding='utf-8'), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for block in blocks:
            command, _, expected = block.partition('\n')
            with self.subTest(command):
                self.assertTrue(command.startswith(f'$ python3 -m {MODULE}'), command)
                done = subprocess.run([sys.executable, *shlex.split(command)[2:]], cwd=ROOT, env=ENVIRONMENT,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
                self.assertEqual(done.stdout, expected)


if __name__ == '__main__':
    unittest.main()
