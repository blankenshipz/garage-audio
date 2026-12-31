"""Tests of the multi-mic spatial averaging and cut-only EQ engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import copy
import io
import json
import math
import os
import re
import shlex
import statistics
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import multi_mic_spatial_averaging_engine as mic
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.multi_mic_spatial_averaging_engine'
DOC = ROOT / 'docs' / 'multi-mic-spatial-averaging-engine.md'
SAFE = ('two_car_garage_6pos_modal_peaks', 'workbench_vs_bay_high_variance', 'deep_sub_null_never_boost',
        'clean_treated_room_baseline')
UNSAFE = ('unsafe_allow_boost_null', 'unsafe_single_mic_rejected')
GRID = mic.PRESET_GRID_HZ
REPORTS = {}


def report_of(name):
    if name not in REPORTS:
        REPORTS[name] = mic.analyze(name)
    return copy.deepcopy(REPORTS[name])


def bell(center, gain, width=0.16):
    return [gain * math.exp(-0.5 * (math.log2(freq / center) / width) ** 2) for freq in GRID]


def request(*curves, **more):
    """A request from one list of deviations from 80 dB per position."""
    curves = curves or (bell(45, 8), bell(45, 7))
    return {'positions': [{'name': f'mic {index}', 'frequencies_hz': list(GRID),
                           'magnitude_db': [80 + value for value in curve]} for index, curve in enumerate(curves)],
            'target_level_db': 80.0, **more}


def kinds(report):
    return [item['classification'] for item in report['anomalies']]


def cli(*args, cwd=ROOT):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=cwd, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = mic.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


@contextlib.contextmanager
def json_file(value):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'input.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        yield str(path)


class StatisticsTests(unittest.TestCase):
    def test_power_average_known_value(self):
        self.assertAlmostEqual(mic.power_average_db([80, 90]), 87.4036, places=4)     # 10 log10(5.5e8)

    def test_power_average_of_zero_and_ten(self):
        self.assertAlmostEqual(mic.power_average_db([0, 10]), 10 * math.log10(5.5), places=12)

    def test_power_average_of_three(self):
        self.assertAlmostEqual(mic.power_average_db([70, 80, 90]), 10 * math.log10((1e7 + 1e8 + 1e9) / 3), places=9)

    def test_magnitude_average_known_value(self):
        self.assertEqual(mic.magnitude_average_db([70, 80, 93]), 81)

    def test_power_is_never_below_magnitude_average(self):
        for step in range(200):
            levels = [80 + 15 * math.sin(step * index + index ** 2) for index in range(1, 8)]
            self.assertGreaterEqual(mic.power_average_db(levels), mic.magnitude_average_db(levels) - 1e-12)

    def test_power_exceeds_magnitude_average_if_levels_differ(self):
        self.assertGreater(mic.power_average_db([80, 81]), mic.magnitude_average_db([80, 81]))

    def test_averages_of_equal_levels_are_equal(self):
        for count in range(2, 13):
            self.assertAlmostEqual(mic.power_average_db([83.7] * count), 83.7, places=10)
            self.assertAlmostEqual(mic.magnitude_average_db([83.7] * count), 83.7, places=10)

    def test_power_average_of_extreme_levels(self):
        self.assertAlmostEqual(mic.power_average_db([200, -200]), 200 - 10 * math.log10(2), places=9)

    def test_a_deep_null_at_one_mic_hardly_moves_the_power_average(self):
        self.assertLess(80 - mic.power_average_db([80, 80, 80, 50]), 1.3)
        self.assertEqual(mic.magnitude_average_db([80, 80, 80, 50]), 72.5)

    def test_sigma_is_the_population_deviation(self):
        self.assertEqual(mic.spatial_sigma_db([78, 82]), 2.0)
        levels = [81.0, 77.5, 90.2, 84.4]
        self.assertAlmostEqual(mic.spatial_sigma_db(levels), statistics.pstdev(levels), places=12)

    def test_sigma_and_spread_of_equal_levels(self):
        self.assertEqual((mic.spatial_sigma_db([80, 80]), mic.spatial_spread_db([80, 80])), (0, 0))

    def test_spread(self):
        self.assertEqual(mic.spatial_spread_db([75, 88, 80]), 13)

    def test_statistics_per_frequency(self):
        found = mic.spatial_statistics([[80, 70], [90, 70]])
        self.assertEqual(found['magnitude_average_db'], [85, 70])
        self.assertEqual(found['sigma_db'], [5, 0])
        self.assertEqual(found['spread_db'], [10, 0])
        self.assertAlmostEqual(found['power_average_db'][0], 87.4036, places=4)

    def test_order_of_the_positions_does_not_matter(self):
        one, two = bell(45, 8), bell(45, 6)
        self.assertEqual(mic.analyze(request(one, two))['curves'], mic.analyze(request(two, one))['curves'])


class TargetTests(unittest.TestCase):
    def test_given_level(self):
        self.assertEqual(mic.analyze(request())['target'], {'level_db': 80.0, 'source': 'given'})

    def test_median_of_the_midband(self):
        value = request()
        del value['target_level_db']
        self.assertEqual(mic.analyze(value)['target'], {'level_db': 80.0, 'source': 'median_200_to_2000_hz'})

    def test_grid_without_midband(self):
        freqs = [20 + 5 * step for step in range(12)]
        value = {'positions': [{'name': name, 'frequencies_hz': freqs, 'magnitude_db': [70] * 12} for name in 'ab']}
        self.assertEqual(mic.analyze(value)['target'], {'level_db': 70.0, 'source': 'median_of_the_grid'})

    def test_target_curve_is_relative_and_interpolated_over_log_frequency(self):
        value = request(target_curve={'frequencies_hz': [40, 160], 'magnitude_db': [6, 0]})
        target = mic.analyze(value)['curves']['target_db']
        self.assertEqual((target[0], target[-1]), (86, 80))
        self.assertAlmostEqual(target[24], 83, places=2)        # 80 Hz, halfway

    def test_a_peak_that_the_target_wants_is_no_anomaly(self):
        self.assertEqual(kinds(mic.analyze(request(target_curve={
            'frequencies_hz': list(GRID), 'magnitude_db': bell(45, 7.5)}))), [])


class ClassificationTests(unittest.TestCase):
    def test_boundaries(self):
        cut, local, null, none = mic.CLASSES
        for deviation, sigma, wanted in (
                (2.5, 2.5, cut), (2.49, 1, none), (8, 2.51, none), (8, 3.5, none), (8, 3.51, local), (0, 3.51, local),
                (-3.9, 9, local), (-4.0, 0, null), (-4.0, 9, null), (-3.99, 0, none), (1.5, 0, none), (1.49, 0, None),
                (0, 0, None), (-1.5, 0, none)):
            with self.subTest(deviation=deviation, sigma=sigma):
                self.assertEqual(mic.classify(deviation, sigma), wanted)

    def test_class_names(self):
        self.assertEqual(mic.CLASSES[:3], ('GLOBAL_MODE_CUT_SAFE', 'LOCAL_INTERFERENCE_DO_NOT_EQ',
                                           'SPATIAL_NULL_NEVER_BOOST'))

    def test_shared_peak(self):
        found, = mic.analyze(request())['anomalies']
        self.assertEqual(found['classification'], mic.GLOBAL_MODE_CUT_SAFE)
        self.assertTrue(found['eq_eligible'])
        self.assertAlmostEqual(found['center_hz'], 45, delta=1)
        self.assertLess(found['low_hz'], found['center_hz'])
        self.assertGreater(found['high_hz'], found['center_hz'])

    def test_peak_at_one_position_only(self):
        report = mic.analyze(request(bell(160, 12), bell(160, 0), bell(160, 0)))
        self.assertIn(mic.LOCAL_INTERFERENCE_DO_NOT_EQ, kinds(report))
        local = next(item for item in report['anomalies']
                     if item['classification'] == mic.LOCAL_INTERFERENCE_DO_NOT_EQ)
        self.assertIn('Do not use a narrow PEQ', local['recommendation'])
        self.assertIn('degrades', local['recommendation'])
        for item in report['filters']:                      # none inside the band of the interference
            self.assertFalse(local['low_hz'] <= item['freq_hz'] <= local['high_hz'])

    def test_interference_is_seen_even_if_the_average_is_on_target(self):
        report = mic.analyze(request(bell(160, 5), bell(160, -5)))
        self.assertTrue(all(abs(value - 80) < 1e-3 for value in report['curves']['magnitude_average_db']))
        self.assertIn(mic.LOCAL_INTERFERENCE_DO_NOT_EQ, kinds(report))
        self.assertEqual(report['filters'], [])

    def test_null(self):
        report = mic.analyze(request(bell(63, -12), bell(63, -10)))
        self.assertIn(mic.SPATIAL_NULL_NEVER_BOOST, kinds(report))
        self.assertEqual(report['filters'], [])
        null = next(item for item in report['anomalies'] if item['classification'] == mic.SPATIAL_NULL_NEVER_BOOST)
        self.assertLessEqual(null['deviation_db'], -4)
        self.assertRegex(null['recommendation'], 'Never boost.*Move the speaker or the sub, or use more than one sub')

    def test_no_anomaly_allows_a_boost(self):
        for name in SAFE:
            self.assertTrue(all(item['max_boost_db'] == 0 for item in report_of(name)['anomalies']))

    def test_small_peak_is_neutral(self):
        report = mic.analyze(request(bell(45, 2), bell(45, 2)))
        self.assertEqual(kinds(report), [mic.NEUTRAL_NO_ACTION])
        self.assertEqual(report['filters'], [])

    def test_high_peak_with_medium_sigma_is_neutral(self):
        flat = [[8 + change] * len(GRID) for change in (-3, 3)]
        report = mic.analyze(request(*flat))
        self.assertEqual((kinds(report), report['filters']), ([mic.NEUTRAL_NO_ACTION], []))

    def test_fields_and_order(self):
        for name in SAFE:
            found = report_of(name)['anomalies']
            self.assertEqual(found, sorted(found, key=lambda item: item['low_hz']))
            for item in found:
                self.assertEqual(set(item), {
                    'classification', 'low_hz', 'high_hz', 'center_hz', 'deviation_db', 'mean_deviation_db',
                    'mean_sigma_db', 'max_sigma_db', 'max_spread_db', 'eq_eligible', 'max_boost_db', 'recommendation'})
                self.assertTrue(item['low_hz'] <= item['center_hz'] <= item['high_hz'])

    def test_warnings_for_interference_and_nulls_only(self):
        self.assertEqual(report_of('two_car_garage_6pos_modal_peaks')['warnings'], [])
        for name in ('workbench_vs_bay_high_variance', 'deep_sub_null_never_boost'):
            report = report_of(name)
            self.assertEqual((report['verdict'], report['ok']), ('warn', True))
            self.assertTrue(report['warnings'])


class FilterTests(unittest.TestCase):
    def check(self, report):
        settings, cuts = report['settings'], [item for item in report['anomalies'] if item['eq_eligible']]
        self.assertLessEqual(len(report['filters']), settings['max_filters'])
        for item in report['filters']:
            self.assertLess(item['gain_db'], 0)
            self.assertGreaterEqual(item['gain_db'], settings['max_cut_db'])
            self.assertTrue(0.5 <= item['q'] <= 10)
            self.assertTrue(any(row['low_hz'] <= item['freq_hz'] <= row['high_hz'] for row in cuts), item)
        self.assertLessEqual(max(report['curves']['eq_db']), 1e-3)
        found = report['prediction']
        self.assertLessEqual(found['rms_error_after_db'], found['rms_error_before_db'])
        self.assertLessEqual(found['peak_excess_after_db'], found['peak_excess_before_db'])
        for item in found['positions']:
            self.assertLessEqual(item['rms_error_after_db'], item['rms_error_before_db'])

    def test_presets(self):
        for name in SAFE:
            with self.subTest(name):
                self.check(report_of(name))

    def test_many_rooms(self):
        for seed in range(25):
            curves = []
            for place in range(2 + seed % 5):
                parts = [bell(30 * 1.9 ** mode, 9 * math.sin(seed * 1.7 + mode) + 2.5 * math.sin(place * 2.1 + seed + mode),
                              0.08 + 0.05 * (mode % 3)) for mode in range(6)]
                curves.append([sum(values) for values in zip(*parts)])
            with self.subTest(seed):
                report = mic.analyze(request(*curves, max_filters=seed % 5, max_cut_db=-float(seed % 7)))
                self.check(report)
                self.assertEqual(report['lint']['verdict'], 'pass')
                self.assertGreaterEqual(min(report['curves']['eq_db']), -float(seed % 7) - 1e-3)

    def test_modal_peaks_are_cut(self):
        report = report_of('two_car_garage_6pos_modal_peaks')
        for center in (45, 90):
            self.assertTrue(any(abs(math.log2(item['freq_hz'] / center)) < 0.1 for item in report['filters']))
        self.assertLess(report['prediction']['rms_error_after_db'], report['prediction']['rms_error_before_db'] / 2)
        self.assertGreater(report['prediction']['peak_excess_reduction_db'], 5)

    def test_flat_room_gets_no_filter(self):
        report = report_of('clean_treated_room_baseline')
        self.assertEqual((report['filters'], report['anomalies']), ([], []))

    def test_filter_count_limits(self):
        for count in (0, 1, 2):
            report = mic.analyze(request(bell(45, 9), bell(45, 8), max_filters=count))
            self.assertLessEqual(len(report['filters']), count)
        self.assertEqual(mic.analyze(request(max_filters=0))['filters'], [])

    def test_max_cut_limits_the_sum_of_the_filters(self):
        report = mic.analyze(request(max_cut_db=-3.0))
        self.assertTrue(report['filters'])
        self.assertGreaterEqual(min(report['curves']['eq_db']), -3.001)

    def test_max_cut_of_zero_gives_no_filter(self):
        self.assertEqual(mic.analyze(request(max_cut_db=0))['filters'], [])

    def test_response_at_the_center_is_the_gain(self):
        self.assertAlmostEqual(mic.filter_response_db([mic.Filter(100, 2, -6)], [100])[0], -6, places=9)

    def test_response_of_no_filters(self):
        self.assertEqual(mic.filter_response_db([], [50, 100]), [0, 0])

    def test_prediction_matches_the_linter_model_of_the_yaml(self):
        report = report_of('two_car_garage_6pos_modal_peaks')
        freqs = report['curves']['frequencies_hz']
        found = analyze_chain_response(parse_emitted_yaml(report['yaml']), frequencies_hz=freqs)
        for channel in found['channels']:
            for one, two in zip(channel['magnitude_db'], report['curves']['eq_db']):
                self.assertAlmostEqual(one, two, delta=0.001)

    def test_eq_does_not_change_sigma(self):
        report = report_of('two_car_garage_6pos_modal_peaks')
        curves = [item['magnitude_db'] for item in mic.preset_request(report['name'])['positions']]
        moved = [[level + change for level, change in zip(curve, report['curves']['eq_db'])] for curve in curves]
        for one, two in zip(mic.spatial_statistics(moved)['sigma_db'], report['curves']['sigma_db']):
            self.assertAlmostEqual(one, two, places=3)

    def test_deterministic(self):
        for name in SAFE:
            self.assertEqual(mic.analyze(name), mic.analyze(name))


class ShelfTests(unittest.TestCase):
    TILTED = [6 / (1 + (freq / 120) ** 4) for freq in GRID]

    def test_useful_shelf_is_emitted_before_the_limiter(self):
        shelf = {'type': 'lowshelf', 'freq_hz': 120, 'q': 0.7071, 'gain_db': -5}
        report = mic.analyze(request(self.TILTED, self.TILTED, shelf=shelf))
        self.assertEqual(report['shelf']['gain_db'], -5)
        config = parse_emitted_yaml(report['yaml'])
        self.assertEqual(config['pipeline'][0]['names'][-2:], ['shelf_cut', 'limiter'])
        self.assertEqual((report['lint']['violations'], report['lint']['warnings']), ([], []))
        self.assertLess(report['prediction']['rms_error_after_db'], report['prediction']['rms_error_before_db'])

    def test_harmful_shelf_is_left_out_with_a_warning(self):
        report = mic.analyze(request(shelf={'type': 'highshelf', 'freq_hz': 2000, 'q': 0.7, 'gain_db': -6}))
        self.assertIsNone(report['shelf'])
        self.assertNotIn('shelf_cut', report['yaml'])
        self.assertTrue(any(text.startswith('shelf: left out') for text in report['warnings']))

    def test_shelf_of_zero_is_not_emitted(self):
        report = mic.analyze(request(shelf={'type': 'lowshelf', 'freq_hz': 100, 'q': 0.7, 'gain_db': 0}))
        self.assertNotIn('shelf_cut', report['yaml'])


class RefusalTests(unittest.TestCase):
    def refused(self, value, text, code=None):
        with self.assertRaises(mic.SpatialAveragingError) as caught:
            mic.analyze(value)
        self.assertRegex(caught.exception.message, text)
        if code:
            self.assertEqual(caught.exception.code, code)
        with json_file(value) as path:
            status, out, err = run_main('--input', path, '--emit-yaml')
        self.assertEqual((status, out), (2, ''))
        self.assertRegex(err, '^error: ')

    def test_position_count(self):
        flat = [0.0] * len(GRID)
        for count in (0, 1, 13):
            value = request()
            value['positions'] = request(*[flat] * count)['positions'] if count else []
            self.refused(value, 'positions: 2 to 12', 'unsafe_request')
        for count in (2, 12):
            self.assertTrue(mic.analyze(request(*[flat] * count))['ok'])

    def test_allow_boost(self):
        self.refused(request(allow_boost=True), 'allow_boost: boosting is never allowed', 'unsafe_request')
        for value in (1, 0, 'yes', None):
            self.refused(request(allow_boost=value), 'allow_boost: must be false')
        self.assertTrue(mic.analyze(request(allow_boost=False))['ok'])

    def test_max_cut(self):
        for value in (0.1, 6, -24.1):
            self.refused(request(max_cut_db=value), 'max_cut_db', 'unsafe_request')

    def test_max_filters(self):
        for value in (-1, 13, 2.0, True, '3'):
            self.refused(request(max_filters=value), 'max_filters', 'unsafe_request')

    def test_limiter(self):
        for value in (0, -0.09, 3, -12.1):
            self.refused(request(limiter_dbfs=value), 'limiter_dbfs', 'unsafe_request')
        for value in (-12, -0.1):
            self.assertIn(f'"clip_limit": {float(value)}', mic.emit_camilladsp_yaml(request(limiter_dbfs=value)))

    def test_shelf(self):
        good = {'type': 'lowshelf', 'freq_hz': 100, 'q': 0.7071, 'gain_db': -3}
        for change, text in (({'q': 0.7072}, 'shelf.q'), ({'q': 0}, 'shelf.q'), ({'gain_db': 0.5}, 'shelf.gain_db'),
                             ({'type': 'peaking'}, 'shelf.type'), ({'freq_hz': 10}, 'shelf.freq_hz')):
            self.refused(request(shelf={**good, **change}), text)
        self.refused(request(shelf={'q': 0.7}), 'is missing', 'missing_field')

    def test_sample_rate(self):
        for value in (44099, 192001, 8000, 48000.5, '48000', True):
            self.refused(request(sample_rate_hz=value), 'sample_rate_hz', 'unsafe_request')
        for value in (44100, 96000, 192000):
            self.assertIn(f'samplerate: {value}', mic.emit_camilladsp_yaml(request(sample_rate_hz=value)))

    def test_mismatched_grids(self):
        value = request()
        value['positions'][1]['frequencies_hz'][5] += 0.01
        self.refused(value, 'differs from positions', 'grid_mismatch')
        value = request()
        for key in ('frequencies_hz', 'magnitude_db'):
            value['positions'][1][key].pop()
        self.refused(value, 'differs from positions', 'grid_mismatch')

    def test_unsorted_and_repeated_frequencies(self):
        for change in (lambda freqs: freqs.reverse(), lambda freqs: freqs.__setitem__(3, freqs[2])):
            value = request()
            for item in value['positions']:
                change(item['frequencies_hz'])
            self.refused(value, 'must rise')

    def test_frequencies_out_of_range(self):
        for index, freq in ((0, 19.9), (-1, 20001)):
            value = request()
            for item in value['positions']:
                item['frequencies_hz'][index] = freq
            self.refused(value, 'from 20 to 20000')

    def test_values_that_are_not_finite(self):
        for bad in (math.nan, math.inf, -math.inf, None, '80', True, 10 ** 400):
            for key in ('frequencies_hz', 'magnitude_db'):
                value = request()
                value['positions'][0][key][4] = bad
                self.refused(value, 'finite number')

    def test_lengths_differ(self):
        value = request()
        value['positions'][0]['magnitude_db'].pop()
        self.refused(value, '120 frequencies but 119 levels')

    def test_too_few_points(self):
        value = request()
        for item in value['positions']:
            item['frequencies_hz'], item['magnitude_db'] = [100, 200], [80, 80]
        self.refused(value, 'list of 8 to 1024')

    def test_duplicate_names(self):
        value = request()
        value['positions'][1]['name'] = 'MIC 0'
        self.refused(value, 'same name', 'duplicate_name')

    def test_names_that_could_break_the_yaml(self):
        for name in ('', 'a\nfilters:', 5, '#x', 'a' * 65):
            self.refused(request(name=name), 'name: must be')

    def test_unknown_and_missing_fields(self):
        self.refused(request(gain_db=3), 'unknown field', 'unknown_field')
        self.refused({}, 'positions: is missing', 'missing_field')
        value = request()
        del value['positions'][0]['magnitude_db']
        self.refused(value, 'is missing', 'missing_field')

    def test_values_that_are_no_request(self):
        for value in (None, 5, [], ()):
            with self.assertRaises(mic.SpatialAveragingError):
                mic.analyze(value)

    def test_builder_refuses_unsafe_filters(self):
        for item in (mic.Filter(100, 1, 0.1), mic.Filter(100, 0.4, -3), mic.Filter(100, 10.1, -3)):
            with self.assertRaises(mic.UnsafeRequestError):
                mic.build_camilladsp_config([item])
        with self.assertRaises(mic.UnsafeRequestError):
            mic.build_camilladsp_config([], shelf=mic.Filter(100, 0.8, -3, 'lowshelf'))
        with self.assertRaises(mic.UnsafeRequestError):
            mic.build_camilladsp_config([], limiter_dbfs=0)


class YamlTests(unittest.TestCase):
    def test_linter_passes_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                report = report_of(name)
                found = lint_dsp_config(parse_emitted_yaml(report['yaml']), speaker_mode='stereo')
                self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))
                self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_limiter_is_last_on_both_outputs_and_no_filter_is_unused(self):
        for name in SAFE:
            config = parse_emitted_yaml(report_of(name)['yaml'])
            self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
            for step in config['pipeline']:
                self.assertEqual(step['names'][-1], 'limiter')
                self.assertEqual(step['names'], list(config['filters']))
            self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -1.0)

    def test_yaml_has_the_reported_filters(self):
        report = report_of('two_car_garage_6pos_modal_peaks')
        values = [item['parameters'] for item in parse_emitted_yaml(report['yaml'])['filters'].values()
                  if item['type'] == 'Biquad']
        self.assertEqual([(item['freq'], item['q'], item['gain']) for item in values],
                         [(item['freq_hz'], item['q'], item['gain_db']) for item in report['filters']])
        self.assertEqual({item['type'] for item in values}, {'Peaking'})

    def test_audit_finds_a_changed_text(self):
        text = report_of('two_car_garage_6pos_modal_peaks')['yaml']
        self.assertEqual(mic.audit_yaml(text)[1], [])
        self.assertTrue(mic.audit_yaml(re.sub(r'"gain": -', '"gain": ', text, count=1))[1])
        self.assertIn('filters: one is not used.', mic.audit_yaml(text.replace('"mode_cut_1", ', ''))[1])
        self.assertIn('pipeline: the limiter must be last.', mic.audit_yaml(
            text.replace('"mode_cut_3", "limiter"', '"limiter", "mode_cut_3"'))[1])


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(mic.PRESETS), SAFE + UNSAFE)

    def test_classes(self):
        cut, local, null, none = mic.CLASSES
        for name, wanted in zip(SAFE, ([cut, cut], [cut, local, local], [cut, none, null], [])):
            self.assertEqual(kinds(report_of(name)), wanted, name)
            self.assertEqual(report_of(name)['classification_counts'], {kind: wanted.count(kind) for kind in mic.CLASSES})

    def test_position_counts(self):
        self.assertEqual([len(mic.preset_request(name)['positions']) for name in mic.PRESETS], [6, 4, 4, 4, 4, 1])

    def test_unsafe_presets_raise(self):
        for name in UNSAFE:
            with self.assertRaises(mic.UnsafeRequestError):
                mic.analyze(name)

    def test_null_preset_stays_unboosted(self):
        report = report_of('deep_sub_null_never_boost')
        self.assertTrue(all(value <= 1e-3 for value in report['curves']['eq_db']))

    def test_presets_are_copies(self):
        mic.preset_request(SAFE[0])['positions'].clear()
        self.assertEqual(len(mic.preset_request(SAFE[0])['positions']), 6)

    def test_unknown(self):
        with self.assertRaises(mic.SpatialAveragingError) as caught:
            mic.analyze('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')


class CommandLineTests(unittest.TestCase):
    def test_safe_presets_give_0(self):
        for name in SAFE:
            code, out, err = cli('--preset', name)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('dsp_linter: pass, 0 violations, 0 warnings', out)

    def test_unsafe_presets_give_2(self):
        for name in UNSAFE:
            code, out, err = cli('--preset', name)
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err.startswith('error: '))

    def test_unsafe_input_file_gives_2(self):
        with json_file(request(limiter_dbfs=0)) as path:
            self.assertEqual(cli('--input', path)[0], 2)

    def test_unknown_preset_gives_2(self):
        code, out, err = cli('--preset', 'nope', '--json')
        self.assertEqual((code, json.loads(out)['error']['code']), (2, 'unknown_preset'))
        self.assertIn('two_car_garage_6pos_modal_peaks', err)

    def test_json(self):
        code, out, _ = cli('--preset', SAFE[0], '--json')
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(set(report), {
            'schema_version', 'applied', 'live_sound_changed', 'ok', 'verdict', 'name', 'positions', 'settings', 'target',
            'curves', 'classification_counts', 'anomalies', 'filters', 'shelf', 'prediction', 'warnings', 'lint',
            'safety_note', 'yaml'})
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertEqual({len(curve) for curve in report['curves'].values()}, {120})
        self.assertEqual(report, report_of(SAFE[0]))

    def test_emit_yaml(self):
        for name in SAFE:
            code, out, _ = run_main('--preset', name, '--emit-yaml')
            self.assertEqual((code, out), (0, report_of(name)['yaml']))
            self.assertEqual(lint_dsp_config(parse_emitted_yaml(out))['warnings'], [])

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(mic.PRESETS)))
        found = json.loads(run_main('--list-presets', '--json')[1])['presets']
        self.assertEqual([item['name'] for item in found if item['refused']], list(UNSAFE))

    def test_input_file(self):
        with json_file(request()) as path:
            code, out, _ = run_main('--input', path, '--json')
        self.assertEqual((code, json.loads(out)), (0, mic.analyze(request())))

    def test_unusable_files(self):
        for text in ('', '{', '[]', '"two_car_garage_6pos_modal_peaks"', '{"positions": NaN}'):
            with json_file(text) as path:
                self.assertEqual(run_main('--input', path)[0], 2, text)
        self.assertEqual(run_main('--input', '/nonexistent/input.json')[0], 2)

    def test_usage_errors(self):
        for args in ((), ('--json',), ('--preset', SAFE[0], '--input', 'x'), ('--boost',),
                     ('--preset', SAFE[0], '--json', '--emit-yaml')):
            self.assertEqual(run_main(*args)[0], 2, args)


class RepositoryTests(unittest.TestCase):
    def test_registered_as_the_last_synthetic_test(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertEqual(tests[-1], Path(__file__).name)
        self.assertEqual(tests.count(Path(__file__).name), 1)
        place = tests.index('group_delay_advisor.py')
        self.assertEqual(tests[place:place + 3],
                         ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(mic.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_commands_in_the_guide_give_the_shown_output(self):
        text = DOC.read_text(encoding='utf-8')
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```', text, re.DOTALL)
        self.assertGreaterEqual(len(found), 4)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))

    def test_example_input_in_the_guide_is_accepted(self):
        example = re.search(r'```json\n(.*?)\n```', DOC.read_text(encoding='utf-8'), re.DOTALL)[1]
        report = mic.analyze(json.loads(example))
        self.assertIn(mic.GLOBAL_MODE_CUT_SAFE, kinds(report))
        self.assertTrue(report['filters'])


if __name__ == '__main__':
    unittest.main()
