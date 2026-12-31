"""The calibration verification engine: metrics, grades, findings, refusals, YAML, command line and its page.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
python3 -m unittest tests/calibration_verification_grade_engine.py from the root of the checkout.
"""
import copy
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import calibration_verification_grade_engine as cv
from garage_audio.dsp_linter import lint_dsp_config

PAGE = ROOT / 'docs/calibration-verification-grade-engine.md'
MODULE = ROOT / 'garage_audio/calibration_verification_grade_engine.py'
SAFE = {'clean_grade_a_garage_calibration': ('A', 'ACCEPT_CALIBRATION', []),
        'overcut_regression_rollback': ('FAIL_REGRESS', 'ROLLBACK_IMMEDIATELY',
                                        ['CALIBRATION_REGRESSION_ROLLBACK', 'NEW_DEEP_DIP_INTRODUCED']),
        'mic_shifted_during_verification': ('B', 'RE_MEASURE_MIC_SHIFT',
                                            ['MIC_SHIFT_SUSPECTED', 'NEW_DEEP_DIP_INTRODUCED']),
        'unexpected_boost_mismatch': ('A', 'ACCEPT_WITH_NOTES', ['UNEXPECTED_BOOST_DETECTED'])}
UNSAFE = ('unsafe_positive_eq_filter', 'unsafe_shelf_q_high')
REGRESS, BOOST, DIP = 'CALIBRATION_REGRESSION_ROLLBACK', 'UNEXPECTED_BOOST_DETECTED', 'NEW_DEEP_DIP_INTRODUCED'
SHIFT, COST = 'MIC_SHIFT_SUSPECTED', 'HEADROOM_COST_EXCESSIVE'
# Two points in every band; the last two are from 4000 Hz up.
FREQS = [30, 60, 100, 200, 500, 1000, 5000, 10000]


def cut(**changes):
    return {'name': 'cut', 'freq_hz': 60, 'gain_db': -6, 'q': 2, 'filter_type': 'Peaking', **changes}


def payload(before=0, after=0, **changes):
    """Levels against a target of 0 dB; a single number stands for a flat curve."""
    before, after = ([value] * len(FREQS) if isinstance(value, (int, float)) else list(value)
                     for value in (before, after))
    return {'frequencies_hz': list(FREQS), 'before_db': before, 'after_db': after, 'target_db': [0] * len(FREQS),
            'applied_filters': [cut()], **changes}


def verify(before=0, after=0, **changes):
    return cv.verify_payload(payload(before, after, **changes))


def codes(report):
    return [item['code'] for item in report['findings']]


def finding(report, code):
    return next(item for item in report['findings'] if item['code'] == code)


def scalar(text):
    return json.loads(text) if re.fullmatch(r'".*"|-?\d+(\.\d+)?|true|false', text) else text


def read_yaml(text):
    """The block-style YAML the engine writes, read without its own code."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.startswith('#')]

    def block(at):
        indent, is_list = lines[at][0], lines[at][1].startswith('- ')
        found = [] if is_list else {}
        while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- ') == is_list:
            content = lines[at][1]
            if is_list:
                if re.match(r'- \w+:', content):
                    lines[at] = indent + 2, content[2:]
                    item, at = block(at)
                else:
                    item, at = scalar(content[2:]), at + 1
                found.append(item)
                continue
            key, value = content.split(':', 1)
            if value:
                found[key], at = scalar(value.strip()), at + 1
            else:
                found[key], at = block(at + 1)
        return found, at

    config, end = block(0)
    assert end == len(lines), lines[end]
    return config


def run(*arguments):
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.calibration_verification_grade_engine',
                           *arguments], cwd=ROOT, capture_output=True, text=True, timeout=60)


class Case(unittest.TestCase):
    def refused(self, code, *args, **changes):
        with self.assertRaises(cv.CalibrationVerificationError) as caught:
            verify(*args, **changes)
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception, ValueError)
        return caught.exception.message


class Metrics(Case):
    def test_rms_by_hand(self):
        self.assertAlmostEqual(cv.rms_error_db([3, -4, 0, 0], [0, 0, 0, 0]), 2.5)

    def test_rms_is_against_the_target(self):
        self.assertAlmostEqual(cv.rms_error_db([81, 79], [80, 80]), 1)

    def test_peak_excess_by_hand(self):
        self.assertEqual(cv.peak_excess_db([83, 70], [80, 65]), 5)

    def test_peak_excess_is_never_negative(self):
        self.assertEqual(cv.peak_excess_db([1, 2], [5, 5]), 0)

    def test_helpers_refuse_a_length_mismatch(self):
        for function in (cv.rms_error_db, cv.peak_excess_db):
            for values in (([], []), ([1], [1, 2])):
                with self.assertRaises(cv.CalibrationVerificationError):
                    function(*values)

    def test_full_band_by_hand(self):
        # before: (2 * 36 + 2 * 4) / 8 = 10; after: 8 * 1 / 8 = 1
        full = verify([6, 6, 2, 2, 0, 0, 0, 0], [1, -1] * 4)['full_band']
        self.assertAlmostEqual(full['before_rms_db'], 3.1623)
        self.assertEqual((full['after_rms_db'], full['rms_improvement_db']), (1, 2.1623))
        self.assertEqual((full['before_peak_excess_db'], full['after_peak_excess_db'], full['points']), (6, 1, 8))

    def test_every_band_by_hand(self):
        bands = verify([6, 8, 3, 3, 1, -1, 0, 0], [1, 1, 0, 0, 1, -1, 1, -1])['bands']
        expected = {'sub_bass': (7.0711, 1, 6.0711, 8, 1), 'midbass': (3, 0, 3, 3, 0), 'midrange': (1, 1, 0, 1, 1),
                    'treble': (0, 1, -1, 0, 1)}
        for name, values in expected.items():
            self.assertEqual(tuple(bands[name][key] for key in (
                'before_rms_db', 'after_rms_db', 'rms_improvement_db', 'before_peak_excess_db',
                'after_peak_excess_db')), values, name)

    def test_band_edges(self):
        for freq, name in ((20, 'sub_bass'), (79.99, 'sub_bass'), (80, 'midbass'), (249.9, 'midbass'),
                           (250, 'midrange'), (1999, 'midrange'), (2000, 'treble'), (20000, 'treble')):
            self.assertEqual(cv.band_of(freq), name, freq)

    def test_band_of_refuses_what_is_outside(self):
        for freq in (19.9, 20001, math.nan):
            with self.assertRaises(cv.CalibrationVerificationError):
                cv.band_of(freq)

    def test_empty_band_is_null(self):
        report = verify(frequencies_hz=[300, 400, 500, 600, 700, 800, 900, 1000])
        for name in ('sub_bass', 'midbass', 'treble'):
            item = report['bands'][name]
            self.assertEqual(item['points'], 0)
            self.assertEqual({value for key, value in item.items() if key.endswith('_db')}, {None})
        self.assertEqual(report['bands']['midrange']['points'], 8)

    def test_the_points_of_the_bands_add_up(self):
        for name in SAFE:
            report = cv.verify_preset(name)
            self.assertEqual(sum(item['points'] for item in report['bands'].values()), report['full_band']['points'])

    def test_a_common_offset_changes_nothing(self):
        one, two = verify(4, 1), verify(84, 81, target_db=[80] * 8)
        self.assertEqual(one['full_band'], two['full_band'])


class Grades(Case):
    def test_score_by_hand(self):
        self.assertEqual(cv.score_calibration(2, 3), 86)
        self.assertEqual(cv.score_calibration(2, -1), 78)

    def test_the_improvement_is_held_to_5_db(self):
        self.assertEqual(cv.score_calibration(3, 5), cv.score_calibration(3, 20))
        self.assertEqual(cv.score_calibration(3, -5), cv.score_calibration(3, -20))

    def test_the_score_stays_from_0_to_100(self):
        self.assertEqual((cv.score_calibration(0, 5), cv.score_calibration(50, 0)), (100, 0))

    def test_thresholds(self):
        for score, grade in ((100, 'A'), (90, 'A'), (89.9, 'B'), (75, 'B'), (74.9, 'C'), (60, 'C'), (59.9, 'D'),
                             (0, 'D')):
            self.assertEqual(cv.grade_for_score(score), grade, score)

    def test_grade_refuses_what_is_no_score(self):
        for score in (-1, 101, math.nan, None):
            with self.assertRaises(cv.CalibrationVerificationError):
                cv.grade_for_score(score)

    def test_grade_a_is_accepted(self):
        report = verify(3, 1)
        self.assertEqual((report['score'], report['grade'], report['recommended_action']),
                         (94, 'A', 'ACCEPT_CALIBRATION'))

    def test_grade_b_is_accepted(self):
        report = verify(3, 2)
        self.assertEqual((report['score'], report['grade'], report['recommended_action']),
                         (82, 'B', 'ACCEPT_CALIBRATION'))

    def test_grade_c_has_notes(self):
        report = verify(4, 3.5)
        self.assertEqual((report['score'], report['grade'], report['recommended_action'], report['findings']),
                         (66, 'C', 'ACCEPT_WITH_NOTES', []))
        self.assertIn('Grade C', ' '.join(report['notes']))

    def test_grade_d_has_notes(self):
        report = verify(6, 5)
        self.assertEqual((report['score'], report['grade'], report['recommended_action']),
                         (52, 'D', 'ACCEPT_WITH_NOTES'))

    def test_a_regression_fails_with_a_capped_score(self):
        report = verify(0, 1)
        self.assertEqual((report['score'], report['grade'], report['recommended_action']),
                         (40, 'FAIL_REGRESS', 'ROLLBACK_IMMEDIATELY'))

    def test_a_worse_band_is_noted(self):
        report = verify([8, 8, 0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 1, 1, 0, 0])
        self.assertIn('midrange', ' '.join(report['notes']))
        self.assertEqual(report['recommended_action'], 'ACCEPT_CALIBRATION')


class Findings(Case):
    def test_regression_only_above_half_a_db(self):
        self.assertNotIn(REGRESS, codes(verify(1, 1.5)))
        self.assertIn(REGRESS, codes(verify(1, 1.51)))

    def test_regression_is_critical(self):
        self.assertEqual(finding(verify(0, 1), REGRESS)['severity'], 'critical')

    def test_boost_only_above_the_limit(self):
        base = [-4, -4, 0, 0, 0, 0, 0, 0]
        self.assertNotIn(BOOST, codes(verify(base, [-2.5, -2.5, 0, 0, 0, 0, 0, 0])))
        self.assertIn(BOOST, codes(verify(base, [-2.5, -2.4, 0, 0, 0, 0, 0, 0])))

    def test_boost_limit_is_not_a_float_accident(self):
        self.assertGreater(2.2 - 0.7, 1.5)
        self.assertNotIn(BOOST, codes(verify(0.7, 2.2)))

    def test_boost_names_the_worst_point(self):
        item = finding(verify([-6, -6, -6, 0, 0, 0, 0, 0], [-4, -3, 0, 0, 0, 0, 0, 0]), BOOST)
        self.assertEqual((item['worst_freq_hz'], item['worst_db'], item['affected_freq_hz']), (100, 6, [30, 60, 100]))

    def test_boost_gives_notes(self):
        self.assertEqual(verify(-3, 0)['recommended_action'], 'ACCEPT_WITH_NOTES')

    def test_dip_at_both_limits(self):
        after = [0, -4, 0, 0, 0, 0, 0, 0]
        self.assertIn(DIP, codes(verify([9, -0.5, 0, 0, 0, 0, 0, 0], after)))
        self.assertNotIn(DIP, codes(verify([9, -0.6, 0, 0, 0, 0, 0, 0], after)))
        self.assertNotIn(DIP, codes(verify([9, 0, 0, 0, 0, 0, 0, 0], [0, -3.9, 0, 0, 0, 0, 0, 0])))

    def test_an_old_dip_is_not_new(self):
        dip = [9, -10, 0, 0, 0, 0, 0, 0]
        self.assertNotIn(DIP, codes(verify(dip, [0, -10, 0, 0, 0, 0, 0, 0])))

    def test_dip_names_the_worst_point(self):
        item = finding(verify([12, 12, 0, 0, 0, 0, 0, 0], [0, 0, -5, -6, 0, 0, 0, 0]), DIP)
        self.assertEqual((item['worst_freq_hz'], item['worst_db'], item['affected_freq_hz']), (200, -6, [100, 200]))

    def test_mic_shift_in_both_directions(self):
        for level in (3.1, -3.1):
            report = verify([9, 9, 9, 9, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0, level, level])
            self.assertIn(SHIFT, codes(report))
            self.assertEqual(report['recommended_action'], 'RE_MEASURE_MIC_SHIFT')

    def test_mic_shift_only_above_the_limit(self):
        self.assertNotIn(SHIFT, codes(verify([9, 9, 0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0, -3, -3])))

    def test_mic_shift_from_one_point(self):
        item = finding(verify([9, 9, 0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0, 0, -3.5]), SHIFT)
        self.assertEqual((item['max_abs_shift_db'], item['mean_abs_shift_db']), (3.5, 1.75))

    def test_a_treble_filter_explains_the_shift(self):
        curves = [0, 0, 0, 0, 0, 0, 5, 5], [0] * 8
        self.assertNotIn(SHIFT, codes(verify(*curves, applied_filters=[cut(freq_hz=2000)])))
        self.assertIn(SHIFT, codes(verify(*curves, applied_filters=[cut(freq_hz=1999)])))

    def test_mic_shift_counts_from_4000_hz(self):
        curves = [0, 0, 0, 0, 0, 0, 5, 0], [0] * 8
        below, at = (list(FREQS) for _ in range(2))
        below[6], at[6] = 3999, 4000
        self.assertNotIn(SHIFT, codes(verify(*curves, frequencies_hz=below)))
        self.assertIn(SHIFT, codes(verify(*curves, frequencies_hz=at)))

    def test_no_treble_points_no_mic_shift(self):
        report = verify(9, 0, frequencies_hz=[30, 40, 50, 60, 70, 80, 90, 100])
        self.assertNotIn(SHIFT, codes(report))

    def test_rollback_wins_over_the_mic_shift(self):
        report = verify(0, 5)
        self.assertTrue({REGRESS, SHIFT, BOOST} <= set(codes(report)))
        self.assertEqual(report['recommended_action'], 'ROLLBACK_IMMEDIATELY')

    def test_mic_shift_wins_over_notes(self):
        report = verify([9, 9, 9, 9, 0, 0, 0, 0], [0, 0, 0, 0, 2, 0, 4, 4])
        self.assertTrue({SHIFT, BOOST} <= set(codes(report)))
        self.assertEqual(report['recommended_action'], 'RE_MEASURE_MIC_SHIFT')

    def test_headroom_cost_only_above_the_limit(self):
        treble = [cut(freq_hz=3000)]
        self.assertNotIn(COST, codes(verify(12, 0, applied_filters=treble)))
        report = verify(12.5, 0, applied_filters=treble)
        self.assertEqual(codes(report), [COST])
        self.assertEqual(report['recommended_action'], 'ACCEPT_WITH_NOTES')

    def test_headroom_cost_by_hand(self):
        # Louder points do not count against the cuts: (8 + 4) / 8.
        report = verify([8, 4, -1, 0, 0, 0, 0, 0], 0, applied_filters=[cut(), cut(name='b', gain_db=-2.5)])
        self.assertEqual(report['headroom'], {'mean_attenuation_db': 1.5, 'limit_db': 12, 'total_filter_cut_db': 8.5})


class Refusals(Case):
    def test_too_few_points(self):
        short = {name: [30, 40, 50, 60] for name in ('frequencies_hz', 'before_db', 'after_db', 'target_db')}
        self.refused('too_few_points', **short)
        five = {name: [30, 40, 50, 60, 70] for name in short}
        self.assertEqual(verify(**five)['full_band']['points'], 5)

    def test_length_mismatch(self):
        for name in cv.CURVES:
            self.assertIn(name, self.refused('length_mismatch', **{name: [0] * 7}))

    def test_not_increasing(self):
        for third in (60, 50):
            self.refused('not_increasing', frequencies_hz=[30, 60, third, 200, 500, 1000, 5000, 10000])

    def test_frequencies_out_of_range(self):
        for first in (-5, 0, 19.9):
            self.refused('frequency_out_of_range', frequencies_hz=[first, *FREQS[1:]])
        for last in (20001, 24000, 96000):
            self.refused('frequency_out_of_range', frequencies_hz=[*FREQS[:-1], last], sample_rate=192000)

    def test_the_limits_of_the_range_are_allowed(self):
        self.assertTrue(verify(frequencies_hz=[20, *FREQS[1:-1], 20000]))

    def test_filter_frequency_out_of_range(self):
        for freq in (0, -10, 20001, 24000):
            self.refused('frequency_out_of_range', applied_filters=[cut(freq_hz=freq)])

    def test_positive_eq_option(self):
        for value in (True, 1, 0, None, 'false'):
            self.refused('positive_eq_not_allowed', allow_positive_eq_filters=value)
        self.assertTrue(verify(allow_positive_eq_filters=False))

    def test_positive_gain(self):
        for gain in (0.001, 3, 100):
            for kind in ('Peaking', 'LowShelf', 'HighShelf'):
                self.refused('positive_gain', applied_filters=[cut(gain_db=gain, q=0.5, filter_type=kind)])

    def test_shelf_q(self):
        for kind in ('LowShelf', 'HighShelf', 'lowshelf', 'highshelf', 'Lowshelf', 'LOWSHELF'):
            self.refused('shelf_q_too_high', applied_filters=[cut(filter_type=kind, q=0.7072)])
            self.assertTrue(verify(applied_filters=[cut(filter_type=kind, q=0.7071)]))

    def test_limiter(self):
        for level in (0, -0.05, -12.1, 3):
            self.refused('limiter_out_of_range', limiter_dbfs=level)
        for level in (-0.1, -12):
            self.assertEqual(verify(limiter_dbfs=level)['limiter_dbfs'], level)

    def test_sample_rate(self):
        for rate in (0, -48000, 8000, 47999, 384000, '48000', None, True, math.nan, []):
            self.refused('invalid_sample_rate', sample_rate=rate)

    def test_no_numbers_in_the_curves(self):
        for name in ('frequencies_hz', *cv.CURVES):
            for value in (math.nan, math.inf, -math.inf, None, '1', True, [1], 10 ** 400):
                self.refused('not_a_number', **{name: [value, *FREQS[1:]]})

    def test_no_numbers_in_a_filter_or_the_limiter(self):
        for value in (math.nan, -math.inf, None, '-3', True):
            for key in ('freq_hz', 'gain_db', 'q'):
                self.refused('not_a_number', applied_filters=[cut(**{key: value})])
            self.refused('not_a_number', limiter_dbfs=value)

    def test_malformed_filters(self):
        missing = cut()
        del missing['q']
        for item in (None, [], 'cut', {}, missing, cut(extra=1), cut(name=''), cut(name=5), cut(name='a\nb'),
                     cut(name='x' * 65), cut(filter_type='Highpass'), cut(filter_type=None), cut(filter_type=[])):
            self.refused('malformed_filter', applied_filters=[item])

    def test_filter_names_are_different(self):
        self.refused('malformed_filter', applied_filters=[cut(), cut()])

    def test_filter_limits(self):
        for change in ({'q': 0}, {'q': -1}, {'q': 31}, {'gain_db': -41}):
            self.refused('out_of_range', applied_filters=[cut(**change)])

    def test_lists_are_lists(self):
        for name in ('frequencies_hz', *cv.CURVES, 'applied_filters'):
            for value in (None, 'text', {}, 5):
                self.refused('invalid_type', **{name: value})

    def test_too_many_filters(self):
        self.refused('too_many_entries', applied_filters=[cut(name=str(index)) for index in range(49)])

    def test_payload_fields(self):
        self.refused('unknown_field', volume=1)
        values = payload()
        del values['target_db']
        with self.assertRaises(cv.CalibrationVerificationError) as caught:
            cv.verify_payload(values)
        self.assertEqual(cv.error_payload(caught.exception),
                         {'code': 'missing_field', 'message': 'target_db: is required'})
        for value in (None, [], 'text'):
            with self.assertRaises(cv.CalibrationVerificationError):
                cv.verify_payload(value)

    def test_unknown_preset(self):
        for name in ('nope', '', None, [], 5):
            with self.assertRaises(cv.CalibrationVerificationError) as caught:
                cv.verify_preset(name)
            self.assertEqual(caught.exception.code, 'unknown_preset')

    def test_unsafe_presets(self):
        for name, code in zip(UNSAFE, ('positive_gain', 'shelf_q_too_high')):
            with self.assertRaises(cv.CalibrationVerificationError) as caught:
                cv.verify_preset(name)
            self.assertEqual(caught.exception.code, code)


class Yaml(Case):
    def assert_clean(self, report):
        config = read_yaml(report['camilladsp_yaml'])
        self.assertEqual(config, report['camilladsp_config'])
        lint = lint_dsp_config(config)
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
        self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})
        return config

    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name):
                self.assert_clean(cv.verify_preset(name))

    def test_rollback_has_no_eq(self):
        report = cv.verify_preset('overcut_regression_rollback')
        filters = self.assert_clean(report)['filters']
        self.assertEqual([item['type'] for item in filters.values()], ['Gain', 'Limiter'])
        self.assertEqual(filters['rollback_unity']['parameters'], {'gain': 0.0, 'scale': 'dB'})
        self.assertEqual(report['yaml_kind'], 'rollback')
        self.assertNotRegex(report['camilladsp_yaml'], 'Biquad|overcut|Peaking|shelf')

    def test_the_other_actions_keep_the_filters(self):
        for name in SAFE:
            if name != 'overcut_regression_rollback':
                report = cv.verify_preset(name)
                filters = report['camilladsp_config']['filters']
                self.assertEqual(report['yaml_kind'], 'verified_filters')
                self.assertEqual(list(filters), ['eq_01_slab_mode_48', 'eq_02_door_mode_130', 'output_limiter'])
                self.assertEqual(filters['eq_01_slab_mode_48']['parameters'],
                                 {'type': 'Peaking', 'freq': 48.0, 'gain': -9.0, 'q': 2.0})

    def test_the_limiter_is_last_on_both_channels(self):
        for name in SAFE:
            step, = cv.verify_preset(name)['camilladsp_config']['pipeline']
            self.assertEqual((step['channels'], step['names'][-1]), ([0, 1], 'output_limiter'))

    def test_the_limiter_is_never_rounded_up(self):
        for level, written in ((-0.1, -0.1), (-0.104, -0.11), (-0.29, -0.29), (-11.999, -12), (-12, -12)):
            config = self.assert_clean(verify(limiter_dbfs=level))
            self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], written)

    def test_every_sample_rate(self):
        for rate in cv.SAMPLE_RATES_HZ:
            shelves = [cut(name='low', filter_type='lowshelf', q=0.7071, freq_hz=20),
                       cut(name='high', filter_type='HighShelf', q=0.7071, freq_hz=20000), cut(name='zero', gain_db=0)]
            config = self.assert_clean(verify(applied_filters=shelves, sample_rate=rate))
            self.assertEqual(config['devices']['samplerate'], rate)
            self.assertEqual([item['parameters'].get('type') for item in config['filters'].values()],
                             ['Lowshelf', 'Highshelf', 'Peaking', None])

    def test_no_filters_and_the_most_filters(self):
        self.assertEqual(list(self.assert_clean(verify(applied_filters=[]))['filters']), ['output_limiter'])
        many = [cut(name=f'f{index}', freq_hz=30 + index * 123.4567) for index in range(48)]
        self.assertEqual(len(self.assert_clean(verify(applied_filters=many))['filters']), 49)

    def test_awkward_names_stay_text(self):
        names = ['true', 'null', '1e5', 'output_limiter', 'a: b #c', 'a_ b _c', "it's", 'Tür']
        config = self.assert_clean(verify(applied_filters=[cut(name=name) for name in names]))
        self.assertEqual(len(config['filters']), len(names) + 1)
        for name in config['filters']:
            self.assertRegex(name, r'\A[a-z][A-Za-z0-9_]*\Z')

    def test_the_device_names_are_placeholders(self):
        self.assertEqual(set(re.findall(r'hw:\w+', cv.verify_preset('clean_grade_a_garage_calibration')[
            'camilladsp_yaml'])), {'hw:PLAYBACK_PLACEHOLDER', 'hw:CAPTURE_PLACEHOLDER'})

    def test_an_unsafe_configuration_is_not_given_out(self):
        config = cv.build_camilladsp_config([cut()])
        config['filters']['eq_01_cut']['parameters']['gain'] = 3.0
        with self.assertRaises(cv.CalibrationVerificationError):
            cv.lint_config(config)
        with self.assertRaises(cv.CalibrationVerificationError):
            cv.build_camilladsp_config([cut(gain_db=3)], rollback=True)


class Presets(Case):
    def test_expected_results(self):
        for name, expected in SAFE.items():
            report = cv.verify_preset(name)
            self.assertEqual((report['grade'], report['recommended_action'], codes(report)), expected, name)

    def test_names(self):
        self.assertEqual(tuple(cv.list_presets()), (*SAFE, *UNSAFE))

    def test_deterministic_and_not_changed(self):
        before = copy.deepcopy(cv.PRESETS)
        for name in SAFE:
            self.assertEqual(json.dumps(cv.verify_preset(name)), json.dumps(cv.verify_preset(name)))
        self.assertEqual(cv.PRESETS, before)

    def test_the_input_is_not_changed(self):
        values = payload(4, 1)
        before = copy.deepcopy(values)
        cv.verify_payload(values)
        self.assertEqual(values, before)

    def test_nothing_is_applied(self):
        report = cv.verify_preset('clean_grade_a_garage_calibration')
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)


class CommandLine(Case):
    def run_input(self, text, *arguments):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'sweep.json')
            Path(path).write_text(text, encoding='utf-8')
            return run('--input', path, *arguments)

    def test_safe_presets_exit_0(self):
        for name, (grade, action, _) in SAFE.items():
            done = run('--preset', name)
            self.assertEqual((done.returncode, done.stderr), (0, ''), name)
            self.assertIn(f'Calibration: {grade}, ', done.stdout)
            self.assertIn(action, done.stdout)

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for option in ((), ('--emit-yaml',)):
                done = run('--preset', name, *option)
                self.assertEqual((done.returncode, done.stdout), (2, ''), name)
                self.assertTrue(done.stderr.startswith('error: applied_filters['))

    def test_json_structure(self):
        done = run('--preset', 'overcut_regression_rollback', '--json')
        report = json.loads(done.stdout)
        self.assertEqual((done.returncode, report), (0, cv.verify_preset('overcut_regression_rollback')))
        self.assertTrue({'grade', 'score', 'recommended_action', 'full_band', 'bands', 'headroom', 'findings', 'notes',
                         'camilladsp_yaml', 'camilladsp_config', 'lint', 'applied_filters'} <= set(report))
        self.assertEqual(list(report['bands']), ['sub_bass', 'midbass', 'midrange', 'treble'])
        for item in report['findings']:
            self.assertTrue({'code', 'severity', 'message'} <= set(item))

    def test_json_error(self):
        done = run('--preset', 'unsafe_shelf_q_high', '--json')
        self.assertEqual((done.returncode, json.loads(done.stdout)['error']['code']), (2, 'shelf_q_too_high'))

    def test_emit_yaml(self):
        for name in SAFE:
            done = run('--preset', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stdout), (0, cv.verify_preset(name)['camilladsp_yaml']))

    def test_json_wins_over_emit_yaml(self):
        done = run('--preset', 'clean_grade_a_garage_calibration', '--json', '--emit-yaml')
        self.assertEqual(json.loads(done.stdout)['grade'], 'A')

    def test_list_presets(self):
        done = run('--list-presets')
        self.assertEqual(done.returncode, 0)
        for name in (*SAFE, *UNSAFE):
            self.assertIn(name, done.stdout)
        self.assertEqual(json.loads(run('--list-presets', '--json').stdout), cv.list_presets())

    def test_wrong_arguments_exit_2(self):
        for arguments in ((), ('--preset', 'nope'), ('--preset',), ('--nope',),
                          ('--preset', 'overcut_regression_rollback', '--input', 'x.json')):
            self.assertEqual(run(*arguments).returncode, 2, arguments)

    def test_input_file(self):
        done = self.run_input(json.dumps(payload(3, 1)), '--json')
        self.assertEqual((done.returncode, json.loads(done.stdout)), (0, verify(3, 1)))

    def test_unsafe_input_files_exit_2(self):
        for changes in ({'allow_positive_eq_filters': True}, {'applied_filters': [cut(gain_db=1)]},
                        {'applied_filters': [cut(q=1, filter_type='HighShelf')]}, {'limiter_dbfs': 0},
                        {'sample_rate': 22050}, {'before_db': [0]}, {'frequencies_hz': FREQS[::-1]},
                        {'frequencies_hz': [10, *FREQS[1:]]}, {'before_db': [math.nan] * 8}):
            done = self.run_input(json.dumps(payload(**changes)))
            self.assertEqual((done.returncode, done.stdout), (2, ''), changes)
            self.assertNotIn('Traceback', done.stderr)

    def test_unusable_input_files_exit_2(self):
        for text in ('', 'no json', '[]', '5'):
            self.assertEqual(self.run_input(text).returncode, 2, text)
        self.assertEqual(run('--input', 'does/not/exist.json').returncode, 2)


class Repository(Case):
    def test_registered_as_the_last_entry(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        names = re.findall(r"^    '([\w.]+)',$", text.split('TESTS = (', 1)[1].split('\n)', 1)[0], re.M)
        self.assertEqual(names[-1], 'calibration_verification_grade_engine.py')
        self.assertEqual(names.count(names[-1]), 1)
        self.assertIn("    'group_delay_advisor.py',\n    'thermal_compression_advisor.py',\n"
                      "    'port_velocity_advisor.py',\n", text)

    def test_the_examples_of_the_page_are_real(self):
        found = re.findall(r'```sh\npython3 -m garage_audio\.calibration_verification_grade_engine ([^\n]+)\n```\n\n'
                           r'```(?:text|yaml)\n(.*?)```', PAGE.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(found), 5)
        for arguments, output in found:
            done = run(*arguments.split())
            self.assertEqual(done.stdout + done.stderr, output, arguments)

    def test_the_input_example_of_the_page_works(self):
        text = re.search(r'```json\n(.*?)```', PAGE.read_text(encoding='utf-8'), re.S)[1]
        self.assertEqual(cv.verify_payload(json.loads(text))['grade'], 'A')

    def test_the_page_names_every_code(self):
        page = PAGE.read_text(encoding='utf-8')
        for word in (REGRESS, BOOST, DIP, SHIFT, COST, 'FAIL_REGRESS', *cv.BANDS[0][:1], *SAFE, *UNSAFE):
            self.assertIn(word, page)
        self.assertNotIn('/discussions', page)


if __name__ == '__main__':
    unittest.main()
