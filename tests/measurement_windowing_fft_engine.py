"""Tests of the measurement windowing, smoothing and spatial gating engine. Synthetic: no sound, no device."""
import ast
import contextlib
import copy
import io
import json
import math
import re
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import measurement_windowing_fft_engine as mw
from garage_audio.dsp_linter import lint_dsp_config

NAME = 'garage_audio.measurement_windowing_fft_engine'
MODULE = ROOT / 'garage_audio' / 'measurement_windowing_fft_engine.py'
DOC = ROOT / 'docs' / 'measurement-windowing-fft-engine.md'
TWO_CAR, NEARFIELD = 'two_car_5pos_workbench_sweep', 'nearfield_1m_quasi_anechoic_gate'
CORNER, CLEAN = 'high_variance_reflective_corner', 'clean_modal_peak_cut_only'
SAFE = (TWO_CAR, NEARFIELD, CORNER, CLEAN)
UNSAFE = ('unsafe_measurement_above_minus12_dbfs', 'unsafe_reflection_shorter_than_direct')
GRID = mw.log_grid(per_octave=24)
FINE = mw.log_grid(per_octave=96)


def setup_of(*features, **more):
    """One position for each list of (Hz, dB, Q)."""
    rows = features or ([(60, 6, 4)], [(60, 6, 4)])
    return {'freqs_hz': GRID, 'positions': [{'spl_db': mw.synthetic_trace(GRID, row)} for row in rows], **more}


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = mw.main([str(item) for item in args])
    return status, out.getvalue(), err.getvalue()


def spread(freqs, levels, low, high):
    part = [level for freq, level in zip(freqs, levels) if low <= freq <= high]
    return max(part) - min(part)


class Case(unittest.TestCase):
    def refused(self, code, function, *args, **more):
        with self.assertRaises(mw.MeasurementWindowingError) as caught:
            function(*args, **more)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        return caught.exception

    def setup_refused(self, code, **more):
        return self.refused(code, mw.analyze, setup_of(**more))


class Gate(Case):
    def test_gate_time(self):
        self.assertAlmostEqual(mw.first_reflection_gate(1.0, 2.715)['t_win_ms'], 5.0, places=9)

    def test_lowest_valid_frequency_is_the_inverse(self):
        for direct, reflected in ((1.0, 2.6), (0.5, 0.6), (2.4, 9.0)):
            gate = mw.first_reflection_gate(direct, reflected)
            self.assertAlmostEqual(gate['t_win_ms'], 1000 * (reflected - direct) / 343.0)
            self.assertAlmostEqual(gate['f_min_valid_hz'], 1000 / gate['t_win_ms'])

    def test_speed_of_sound(self):
        self.assertAlmostEqual(mw.first_reflection_gate(1, 2, 350)['t_win_ms'], 1000 / 350)
        for value in (0, -343, 299, 371, True, math.nan):
            self.refused('invalid_argument', mw.first_reflection_gate, 1, 2, value)

    def test_a_longer_reflection_reaches_lower(self):
        limits = [mw.first_reflection_gate(1, far)['f_min_valid_hz'] for far in (1.5, 2, 3, 5)]
        self.assertEqual(limits, sorted(limits, reverse=True))

    def test_reflection_not_longer_than_direct(self):
        for reflected in (2.0, 1.5):
            self.refused('invalid_geometry', mw.first_reflection_gate, 2.0, reflected)

    def test_distances_must_be_positive(self):
        for pair in ((0, 1), (-1, 1), (1, 0), (1, -2)):
            self.refused('invalid_argument', mw.first_reflection_gate, *pair)

    def test_distances_must_be_finite_numbers(self):
        for value in (True, math.nan, math.inf, '1', None, 10 ** 400):
            self.refused('invalid_argument', mw.first_reflection_gate, value, 5)
            self.refused('invalid_argument', mw.first_reflection_gate, 1, value)


class Fdw(Case):
    def test_window_is_cycles_over_frequency(self):
        for cycles in (6, 15):
            for freq in mw.OCTAVE_BANDS_HZ:
                row = mw.fdw_window(freq, cycles, 10_000)
                self.assertAlmostEqual(row['window_ms'], 1000 * cycles / freq)
                self.assertAlmostEqual(row['resolution_hz'], freq / cycles)
                self.assertEqual(row['limited_by'], 'cycles')

    def test_window_is_capped(self):
        row = mw.fdw_window(63, 6, 5.0)
        self.assertEqual((row['window_ms'], row['resolution_hz'], row['limited_by']), (5.0, 200.0, 'gate'))

    def test_equal_limits_count_as_the_gate(self):
        self.assertEqual(mw.fdw_window(1000, 5, 5.0)['limited_by'], 'gate')

    def test_table_has_the_octave_bands(self):
        rows = mw.gate_report(1, 2.6)['fdw']
        self.assertEqual([row['freq_hz'] for row in rows], [63, 125, 250, 500, 1000, 2000, 4000, 8000])

    def test_longest_window_is_the_gate_by_default(self):
        report = mw.gate_report(1, 2.6)
        self.assertEqual(report['t_max_ms'], report['t_win_ms'])
        self.assertTrue(report['reflection_free'])
        self.assertTrue(all(row['window_ms'] <= report['t_win_ms'] for row in report['fdw']))

    def test_windows_shrink_with_frequency(self):
        windows = [row['window_ms'] for row in mw.gate_report(1, 2.6)['fdw']]
        self.assertEqual(windows, sorted(windows, reverse=True))

    def test_a_longer_window_is_not_reflection_free(self):
        report = mw.gate_report(1, 2.6, t_max_ms=100)
        self.assertFalse(report['reflection_free'])
        self.assertAlmostEqual(report['fdw'][0]['window_ms'], 6000 / 63)

    def test_cycles_must_be_positive(self):
        for value in (0, -6, True, math.nan, math.inf):
            self.refused('invalid_argument', mw.gate_report, 1, 2, fdw_cycles=value)

    def test_longest_window_must_be_positive(self):
        for value in (0, -1, False, math.inf):
            self.refused('invalid_argument', mw.gate_report, 1, 2, t_max_ms=value)


class Smoothing(Case):
    @classmethod
    def setUpClass(cls):
        cls.comb = mw.synthetic_trace(FINE, comb=(3.0, 0.6))

    def test_flat_stays_flat(self):
        for fraction in mw.SMOOTHINGS:
            for level in (-37.3, 0.0, 81.7):
                self.assertEqual(mw.smooth(FINE, [level] * len(FINE), fraction), [level] * len(FINE))

    def test_flat_stays_flat_on_a_linear_grid(self):
        freqs = [10.0 * index for index in range(1, 1000)]
        for fraction in mw.SMOOTHINGS:
            self.assertEqual(mw.smooth(freqs, [70.0] * len(freqs), fraction), [70.0] * len(freqs))

    def test_it_averages_power_in_the_exact_window(self):
        for fraction, parts in mw.FRACTIONS.items():
            found = mw.smooth(FINE, self.comb, fraction)
            for index in (0, 300, 700, len(FINE) - 1):
                reach = 2 ** (1 / (2 * parts))
                near = [10 ** (level / 10) for freq, level in zip(FINE, self.comb)
                        if FINE[index] / reach <= freq <= FINE[index] * reach]
                self.assertAlmostEqual(found[index], 10 * math.log10(sum(near) / len(near)), places=6)

    def test_power_and_not_decibels(self):
        freqs = [100, 200, 400, 800, 1000, 1001, 4000, 8000]
        found = mw.smooth(freqs, [0, 0, 0, 0, 0, 10, 0, 0], '1/3')
        self.assertAlmostEqual(found[4], 10 * math.log10(5.5))

    def test_edges_use_the_points_that_exist(self):
        levels = [index / 10 for index in range(len(FINE))]
        found = mw.smooth(FINE, levels, '1/3')
        self.assertGreater(found[0], levels[0])
        self.assertLess(found[-1], levels[-1])

    def test_wider_is_smoother(self):
        spreads = [spread(FINE, mw.smooth(FINE, self.comb, item), 2000, 15000)
                   for item in ('1/48', '1/24', '1/12', '1/6', '1/3')]
        self.assertEqual(spreads, sorted(spreads, reverse=True))
        self.assertLess(spreads[-1], spreads[0] / 2)

    def test_variable_width_at_the_ends(self):
        for freq in (20, 63, 100):
            self.assertEqual(mw.variable_width_octaves(freq), 1 / 48)
        for freq in (1000, 5000, 20000):
            self.assertEqual(mw.variable_width_octaves(freq), 1 / 6)

    def test_variable_width_is_linear_in_logs(self):
        # Halfway in log2(f), halfway in log2(width).
        self.assertAlmostEqual(mw.variable_width_octaves(math.sqrt(100 * 1000)), math.sqrt(1 / 48 / 6))

    def test_variable_width_never_falls(self):
        widths = [mw.variable_width_octaves(freq) for freq in FINE]
        self.assertEqual(widths, sorted(widths))

    def test_variable_is_narrow_in_the_bass_and_wide_above(self):
        levels = [a + b - 80 for a, b in zip(self.comb, mw.synthetic_trace(FINE, [(40, 9, 12)]))]
        found, narrow, wide = (mw.smooth(FINE, levels, item) for item in ('var', '1/48', '1/6'))
        for freq, value, low, high in zip(FINE, found, narrow, wide):
            if freq <= 100:
                self.assertEqual(value, low)
            elif freq >= 1000:
                self.assertEqual(value, high)

    def test_variable_keeps_a_mode_and_removes_comb_hash(self):
        levels = mw.synthetic_trace(FINE, [(40, 9, 12)], (3.0, 0.6))
        found, wide = mw.smooth(FINE, levels, 'var'), mw.smooth(FINE, levels, '1/3')
        self.assertLess(spread(FINE, levels, 30, 50) - spread(FINE, found, 30, 50), 0.2)
        self.assertGreater(spread(FINE, levels, 30, 50) - spread(FINE, wide, 30, 50), 1.0)
        self.assertLess(spread(FINE, found, 4000, 15000), spread(FINE, levels, 4000, 15000) / 2)

    def test_bad_fractions(self):
        for value in ('1/5', '', 'VAR', None, 6, True, ['var']):
            self.refused('invalid_argument', mw.smooth, FINE, self.comb, value)

    def test_bad_traces(self):
        self.refused('grid_mismatch', mw.smooth, FINE, self.comb[:-1], 'var')
        self.refused('invalid_argument', mw.smooth, FINE[::-1], self.comb, 'var')
        self.refused('invalid_argument', mw.smooth, FINE, [math.nan, *self.comb[1:]], 'var')

    def test_summary_has_every_smoothing(self):
        rows = mw.analyze(TWO_CAR)['smoothing']['summary']
        self.assertEqual([row['fraction'] for row in rows], ['none', *mw.SMOOTHINGS])
        found = {row['fraction']: row['peak_to_peak_above_1000_hz_db'] for row in rows}
        self.assertLess(found['1/3'], found['1/12'])
        self.assertEqual(found['var'], found['1/6'])


class Spatial(Case):
    def test_energy_average(self):
        found = mw.energy_average([[80.0, 70.0], [80.0, 80.0]])
        self.assertAlmostEqual(found[0], 80.0)
        self.assertAlmostEqual(found[1], 10 * math.log10((1e7 + 1e8) / 2))

    def test_population_deviation(self):
        self.assertEqual(mw.spatial_sigma([[78.0, 80.0], [82.0, 80.0]]), [2.0, 0.0])

    def test_two_positions_are_needed(self):
        for traces in ([], [[80.0, 80.0]]):
            self.refused('too_few_positions', mw.energy_average, traces)
            self.refused('too_few_positions', mw.spatial_sigma, traces)
        self.refused('too_few_positions', mw.analyze, setup_of([(60, 6, 4)]))

    def test_traces_must_have_one_length(self):
        self.refused('grid_mismatch', mw.spatial_sigma, [[80.0, 80.0], [80.0]])

    def test_schroeder_sources(self):
        self.assertEqual(mw.schroeder_frequency(), {'hz': 200.0, 'source': 'default'})
        self.assertEqual(mw.schroeder_frequency(150), {'hz': 150.0, 'source': 'stated'})
        found = mw.schroeder_frequency(rt60_s=0.9, volume_m3=90)
        self.assertAlmostEqual(found['hz'], 200.0)
        self.assertEqual(found['source'], 'rt60_and_volume')
        self.assertEqual(mw.schroeder_frequency(150, 0.9, 90)['source'], 'stated')

    def test_schroeder_refusals(self):
        self.refused('missing_field', mw.schroeder_frequency, rt60_s=0.5)
        self.refused('missing_field', mw.schroeder_frequency, volume_m3=50)
        for args in ((0,), (20_000,), (True,), (None, 0, 50), (None, 0.5, -1), (None, 30, 0.1)):
            self.refused('invalid_argument', mw.schroeder_frequency, *args)

    def test_classification_limits(self):
        self.assertEqual(mw.classify_peak(60, 2.5, 200), mw.MODAL)
        self.assertEqual(mw.classify_peak(60, 2.51, 200), mw.REFLECTION)
        self.assertEqual(mw.classify_peak(200, 0.0, 200), mw.ABOVE_SCHROEDER)
        self.assertEqual(mw.classify_peak(500, 3.0, 200), mw.REFLECTION)


class Features(Case):
    def test_consistent_peak_gets_a_cut(self):
        report = mw.analyze(setup_of())
        band, = report['eq_bands']
        self.assertAlmostEqual(band['freq_hz'], 60, delta=1)
        self.assertAlmostEqual(band['gain_db'], -6, delta=0.2)
        self.assertAlmostEqual(band['q'], 4, delta=0.6)
        self.assertLess(abs(band['predicted_excess_after_db']), 0.2)

    def test_gain_is_minus_the_excess(self):
        for item in mw.analyze(TWO_CAR)['features']:
            self.assertEqual(item['eq_gain_db'], -item['excess_db'] if item['class'] == mw.MODAL else 0.0)

    def test_inconsistent_peak_is_skipped(self):
        report = mw.analyze(setup_of([(60, 14, 4)], [], [(60, 8, 4)]))
        self.assertEqual([item['class'] for item in report['features']], [mw.REFLECTION])
        self.assertEqual((report['eq_bands'], report['verdict']), ([], 'no_eq'))

    def test_peaks_that_only_cross_are_inconsistent(self):
        # Sigma is 0 at the crossing, but neither position has a peak there.
        report = mw.analyze(setup_of([(56, 14, 8)], [(64, 14, 8)]))
        self.assertEqual(report['eq_bands'], [])

    def test_dips_are_never_boosted(self):
        report = mw.analyze(setup_of([(60, -12, 4)], [(60, -12, 4)]))
        item, = report['features']
        self.assertEqual((item['class'], item['eq_gain_db']), (mw.DIP, 0.0))
        self.assertEqual(report['eq_bands'], [])

    def test_peak_above_schroeder_is_not_modal(self):
        report = mw.analyze(setup_of([(400, 6, 4)], [(400, 6, 4)]))
        self.assertEqual([item['class'] for item in report['features']], [mw.ABOVE_SCHROEDER])
        self.assertEqual(report['eq_bands'], [])

    def test_small_peaks_are_ignored(self):
        self.assertEqual(mw.analyze(setup_of([(60, 1.4, 4)], [(60, 1.4, 4)]))['features'], [])

    def test_flat_traces_have_no_features(self):
        report = mw.analyze(setup_of([], []))
        self.assertEqual((report['features'], report['eq_bands']), ([], []))

    def test_close_peaks_share_one_band(self):
        rows = [(60, 8, 12), (68, 6, 12)]
        report = mw.analyze(setup_of(rows, rows))
        self.assertEqual(len(report['eq_bands']), 1)
        self.assertEqual(len(report['suppressed_peaks']), 1)

    def test_strongest_bands_are_kept(self):
        rows = [(30, 4, 6), (60, 8, 6), (120, 6, 6)]
        report = mw.analyze(setup_of(rows, rows, max_bands=2))
        self.assertEqual([round(band['freq_hz'], -1) for band in report['eq_bands']], [60, 120])
        self.assertTrue(any('max_bands' in text for text in report['reasons']))

    def test_q_is_clamped(self):
        rows = [(60, 9, 40)]
        fine = {'freqs_hz': FINE, 'positions': [{'spl_db': mw.synthetic_trace(FINE, rows)}] * 2, 'smoothing': '1/48'}
        fine['positions'] = [{**item, 'name': name} for item, name in zip(fine['positions'], 'ab')]
        self.assertEqual(mw.analyze(fine)['eq_bands'][0]['q'], mw.Q_RANGE[1])

    def test_gated_traces_say_nothing_below_the_gate(self):
        geometry = {'d_direct_m': 1.0, 'd_refl_m': 2.6}
        self.assertEqual(len(mw.analyze(setup_of(geometry=geometry))['eq_bands']), 1)
        report = mw.analyze(setup_of(geometry=geometry, traces_gated=True))
        self.assertEqual([item['class'] for item in report['features']], [mw.BELOW_GATE])
        self.assertEqual(report['eq_bands'], [])

    def test_house_curve_moves_the_target(self):
        rows = [[(30, 6, 0.6)]] * 2
        self.assertTrue(mw.analyze(setup_of(*rows))['eq_bands'])
        trace = mw.synthetic_trace(GRID, rows[0])
        report = mw.analyze(setup_of(*rows, target_db=trace, target_alignment='absolute'))
        self.assertEqual(report['features'], [])

    def test_target_curve_is_interpolated_in_log_frequency(self):
        setup = mw.make_setup(setup_of(target_curve=[[50, 6], [200, 0]]))
        found = dict(zip(setup['freqs_hz'], setup['target']))
        self.assertEqual((found[GRID[0]], found[GRID[-1]]), (6.0, 0.0))
        near = min(GRID, key=lambda freq: abs(freq - 100))
        self.assertAlmostEqual(found[near], 6 - 3 * math.log2(near / 50))

    def test_alignment_ignores_the_level_of_the_measurement(self):
        quiet = setup_of()
        for row in quiet['positions']:
            row['spl_db'] = [level - 25 for level in row['spl_db']]
        self.assertEqual(mw.analyze(quiet)['eq_bands'], mw.analyze(setup_of())['eq_bands'])


class Refusals(Case):
    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(mw.MeasurementWindowingError, ValueError))

    def test_measurement_level(self):
        mw.make_setup(setup_of(measurement_dbfs=-12.0))
        for value in (-11.99, 0, 6):
            self.setup_refused('unsafe_level', measurement_dbfs=value)

    def test_limiter(self):
        for value in (-12.0, -0.1):
            self.assertEqual(mw.analyze(setup_of(limiter_dbfs=value))['limiter_dbfs'], value)
        for value in (-12.01, -0.09, 0, 3):
            self.setup_refused('unsafe_limiter', limiter_dbfs=value)

    def test_requested_boost(self):
        self.setup_refused('unsafe_boost', requested_eq=[{'freq_hz': 80, 'q': 2, 'gain_db': 0.1}])

    def test_requested_shelf_q(self):
        shelf = {'type': 'lowshelf', 'freq_hz': 80, 'gain_db': -2}
        self.setup_refused('unsafe_shelf_q', requested_eq=[{**shelf, 'q': 0.71}])
        mw.make_setup(setup_of(requested_eq=[{**shelf, 'q': 0.7071}]))

    def test_requested_eq_is_only_checked(self):
        report = mw.analyze(setup_of([], [], requested_eq=[{'freq_hz': 80, 'q': 2, 'gain_db': -3}]))
        self.assertEqual(report['eq_bands'], [])
        self.assertTrue(any('requested_eq' in text for text in report['reasons']))

    def test_mismatched_grids(self):
        trace = [80.0] * len(GRID)
        other = [freq * 1.01 for freq in GRID]
        for freqs, levels in ((other, trace), (GRID[:-1], trace[:-1])):
            self.refused('grid_mismatch', mw.analyze, {'positions': [
                {'freqs_hz': GRID, 'spl_db': trace}, {'freqs_hz': freqs, 'spl_db': levels}]})

    def test_own_grids_that_agree(self):
        rows = [{'name': name, 'freqs_hz': GRID, 'spl_db': [80.0] * len(GRID)} for name in 'ab']
        self.assertTrue(mw.analyze({'positions': rows})['ok'])

    def test_missing_fields(self):
        self.refused('missing_field', mw.analyze, {'freqs_hz': GRID})
        self.refused('missing_field', mw.analyze, {'positions': [{'spl_db': [80.0] * 9}] * 2})
        self.setup_refused('missing_field', traces_gated=True)
        self.setup_refused('missing_field', geometry={'d_direct_m': 1})

    def test_unknown_keys(self):
        self.setup_refused('unknown_field', boost=True)
        self.setup_refused('unknown_field', geometry={'d_direct_m': 1, 'd_refl_m': 2, 'x': 1})
        value = setup_of()
        value['positions'][0]['gain'] = 1
        self.refused('unknown_field', mw.analyze, value)

    def test_unknown_presets(self):
        for name in ('nope', '', TWO_CAR.upper()):
            self.refused('unknown_preset', mw.analyze, name)

    def test_booleans_and_not_finite_numbers(self):
        for field in ('measurement_dbfs', 'limiter_dbfs', 'crossover_hz', 'schroeder_hz'):
            for value in (True, math.nan, math.inf, -math.inf, '-20'):
                self.setup_refused('invalid_argument', **{field: value})

    def test_bad_levels(self):
        for value in (True, math.nan, math.inf, None, 1e9):
            setup = setup_of()
            setup['positions'][1]['spl_db'][5] = value
            self.refused('invalid_argument', mw.analyze, setup)

    def test_other_bad_values(self):
        for more in ({'max_bands': True}, {'max_bands': -1}, {'max_bands': 11}, {'layout': 'quad'},
                     {'smoothing': '1/7'}, {'traces_gated': 1}, {'target_alignment': 'x'},
                     {'target_curve': [[100, 0], [50, 0]]}, {'name': '../x'}, {'positions': 'ab'}):
            self.setup_refused('invalid_argument', **more)
        self.setup_refused('conflict', target_db=[0.0] * len(GRID), target_curve=[[20, 0], [50, 0]])
        self.refused('invalid_argument', mw.analyze, [])

    def test_duplicate_names(self):
        value = setup_of()
        for row, name in zip(value['positions'], ('Bench', 'bench')):
            row['name'] = name
        self.refused('duplicate_name', mw.analyze, value)

    def test_builder_refuses_a_boost(self):
        self.refused('unsafe_boost', mw.build_config, [{'freq_hz': 60, 'q': 4, 'gain_db': 1}])

    def test_a_linter_warning_is_enough_to_refuse(self):
        lint = {'verdict': 'warn', 'violations': [], 'warnings': ['something']}
        with mock.patch.object(mw, 'lint_dsp_config', return_value=lint):
            self.refused('unsafe_config', mw.dsp_config, CLEAN)
            self.refused('unsafe_config', mw.analyze, CLEAN)


class Dsp(Case):
    def test_safe_presets_pass_the_linter(self):
        for name in SAFE:
            for layout in mw.LAYOUTS:
                with self.subTest(name=name, layout=layout):
                    result = mw.dsp_config({**mw.preset_setup(name), 'layout': layout})
                    lint = lint_dsp_config(mw.parse_emitted_yaml(result['yaml']), speaker_mode=layout)
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_only_cuts_and_a_limiter_at_the_end(self):
        for name in SAFE:
            config = mw.parse_emitted_yaml(mw.dsp_config(name)['yaml'])
            for item in config['filters'].values():
                if item['type'] == 'Biquad':
                    self.assertEqual(item['parameters']['type'], 'Peaking')
                    self.assertLessEqual(item['parameters']['gain'], 0.0)
            self.assertTrue(-12 <= config['filters']['limiter']['parameters']['clip_limit'] <= -0.1)
            for step in config['pipeline'][-config['devices']['playback']['channels']:]:
                self.assertEqual(step['names'][-1], 'limiter')

    def test_emitted_text_is_the_configuration(self):
        result = mw.dsp_config(TWO_CAR)
        self.assertEqual(mw.parse_emitted_yaml(result['yaml']), result['config'])

    def test_no_exponents(self):
        for name in SAFE:
            self.assertIsNone(re.search(r'\d[eE][-+]?\d', mw.dsp_config(name)['yaml']))

    def test_stereo_has_nothing_but_cuts_and_limiter(self):
        config = mw.dsp_config({**mw.preset_setup(CLEAN), 'layout': 'stereo'})['config']
        self.assertEqual(list(config['filters']), ['modal_cut_1', 'limiter'])
        self.assertNotIn('mixers', config)

    def test_devices_are_placeholders(self):
        devices = mw.dsp_config(CLEAN)['config']['devices']
        self.assertEqual((devices['capture']['device'], devices['playback']['device']),
                         ('hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'))


class Presets(Case):
    def test_listing(self):
        found = {item['name']: item['verdict'] for item in mw.list_presets()}
        self.assertEqual(found, {TWO_CAR: 'eq_candidates', NEARFIELD: 'no_eq', CORNER: 'no_eq',
                                 CLEAN: 'eq_candidates', **dict.fromkeys(UNSAFE, 'refused')})

    def test_two_car(self):
        report = mw.analyze(TWO_CAR)
        self.assertEqual(len(report['positions']), 5)
        self.assertEqual([round(band['freq_hz']) for band in report['eq_bands']], [38, 71])
        self.assertIn(mw.DIP, [item['class'] for item in report['features']])

    def test_corner(self):
        report = mw.analyze(CORNER)
        self.assertEqual(report['features'][0]['class'], mw.REFLECTION)
        self.assertGreater(report['features'][0]['sigma_db'], 2.5)
        self.assertLess(report['features'][0]['freq_hz'], report['schroeder']['hz'])
        self.assertEqual(report['eq_bands'], [])

    def test_clean(self):
        band, = mw.analyze(CLEAN)['eq_bands']
        self.assertAlmostEqual(band['freq_hz'], 55, delta=1)
        self.assertLess(band['gain_db'], -6)

    def test_nearfield(self):
        report = mw.analyze(NEARFIELD)
        self.assertAlmostEqual(report['gate']['f_min_valid_hz'], 343 / 1.6, places=3)
        self.assertEqual(report['eq_bands'], [])

    def test_unsafe(self):
        self.refused('unsafe_level', mw.analyze, UNSAFE[0])
        self.refused('invalid_geometry', mw.dsp_config, UNSAFE[1])

    def test_same_input_same_result_and_input_unchanged(self):
        value = mw.preset_setup(TWO_CAR)
        before = copy.deepcopy(value)
        self.assertEqual(mw.analyze(value), mw.analyze(TWO_CAR))
        self.assertEqual(value, before)


class CommandLine(Case):
    def test_presets(self):
        status, out, _ = run_main('presets')
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], list(mw.PRESETS))
        self.assertEqual(len(json.loads(run_main('presets', '--json')[1])['presets']), 6)

    def test_analyze_json(self):
        for name in SAFE:
            status, out, err = run_main('analyze', '--preset', name, '--json')
            self.assertEqual((status, err), (0, ''))
            self.assertEqual(json.loads(out), mw.analyze(name))

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for command in ('analyze', 'dsp', 'smooth'):
                status, out, err = run_main(command, '--preset', name)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_refusal_as_json(self):
        status, out, _ = run_main('analyze', '--preset', UNSAFE[0], '--json')
        value = json.loads(out)
        self.assertEqual((status, value['ok'], value['verdict'], value['error']['code']),
                         (2, False, 'refused', 'unsafe_level'))

    def test_gate(self):
        status, out, _ = run_main('gate', '--direct', 1, '--reflection', 2.6, '--fdw-cycles', 15, '--json')
        value = json.loads(out)
        self.assertEqual((status, value['fdw_cycles']), (0, 15.0))
        self.assertAlmostEqual(value['f_min_valid_hz'], 1000 / value['t_win_ms'])

    def test_gate_refusals(self):
        for args in ((2, 1), (0, 1), (-1, 1), ('nan', 1), (1, 'inf'), ('x', 1)):
            self.assertEqual(run_main('gate', '--direct', args[0], '--reflection', args[1])[0], 2)
        self.assertEqual(run_main('gate', '--direct', 1, '--reflection', 2, '--fdw-cycles', 0)[0], 2)

    def test_smooth(self):
        for fraction in mw.SMOOTHINGS:
            status, out, _ = run_main('smooth', '--preset', CLEAN, '--fraction', fraction, '--json')
            value = json.loads(out)
            self.assertEqual((status, value['fraction']), (0, fraction))
            self.assertEqual(len(value['smoothed_db']), len(value['freqs_hz']))
        self.assertEqual(run_main('smooth', '--preset', CLEAN, '--fraction', '1/5')[0], 2)

    def test_dsp(self):
        status, out, _ = run_main('dsp', '--preset', CLEAN)
        self.assertEqual((status, out), (0, mw.dsp_config(CLEAN)['yaml']))
        self.assertIn('"channels": 2', run_main('dsp', '--preset', CLEAN, '--layout', 'stereo')[1])
        self.assertEqual(run_main('dsp', '--preset', CLEAN, '--layout', 'quad')[0], 2)

    def test_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'garage.json'
            path.write_text(json.dumps(mw.preset_setup(CLEAN)))
            self.assertEqual(json.loads(run_main('check', path, '--json')[1]), mw.analyze(CLEAN))
            self.assertEqual(run_main('dsp', '--input', path)[1], mw.dsp_config(CLEAN)['yaml'])
            for text in ('{', '[]', '"clean_modal_peak_cut_only"', '{"positions": []}', '{"x": 1}',
                         json.dumps({**mw.preset_setup(CLEAN), 'limiter_dbfs': 0}), json.dumps(setup_of(
                             measurement_dbfs=math.nan))):
                path.write_text(text)
                self.assertEqual(run_main('check', path)[0], 2, text[:40])
            self.assertEqual(run_main('check', folder)[0], 2)
            self.assertEqual(run_main('check', Path(folder) / 'none.json')[0], 2)

    def test_usage_errors(self):
        for args in ((), ('nope',), ('analyze',), ('gate',), ('analyze', '--preset', 'nope')):
            self.assertEqual(run_main(*args)[0], 2)


class Files(unittest.TestCase):
    def test_standard_library_only(self):
        allowed = set(sys.stdlib_module_names)
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                self.assertTrue({item.name.split('.')[0] for item in node.names} <= allowed)
            elif isinstance(node, ast.ImportFrom):
                self.assertTrue(node.level == 1 or node.module.split('.')[0] in allowed)

    def test_examples_of_the_guide(self):
        """Every command of the guide gives the text below it; "..." stands for lines that were left out."""
        text = DOC.read_text(encoding='utf-8')
        found = re.findall(r'<!-- exit (\d) -->\n```sh\npython3 -m ' + re.escape(NAME)
                           + r' ([^\n]+)\n```\n\n```(?:text|yaml|json)\n(.*?)\n```', text, re.S)
        self.assertGreaterEqual(len(found), 6)
        self.assertEqual(len(found), text.count('<!-- exit'))
        for status, command, shown in found:
            with self.subTest(command=command):
                code, out, err = run_main(*shlex.split(command))
                self.assertEqual(code, int(status))
                rest = out + err
                for part in re.split(r'^\.\.\.$\n?', shown + '\n', flags=re.M):
                    self.assertIn(part, rest)
                    rest = rest.split(part, 1)[1] if part else rest


if __name__ == '__main__':
    unittest.main()
