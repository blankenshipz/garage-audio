"""The target curve engine: curves, RBJ biquads, cut-only fits, nulls, safety bounds, CamillaDSP output, command line.

Synthetic only: nothing here opens a device or a network socket, and all measurements are made up. The transfer
functions are compared with dsp_linter and with the cookbook formula worked out again here. Run it with
PYTHONPATH=. python3 -B tests/target_curve_engine.py.
"""
import ast
import cmath
import contextlib
import copy
import functools
import io
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config
from garage_audio import dsp_linter
from garage_audio import target_curve_engine as tce

MODULE = ROOT / 'garage_audio/target_curve_engine.py'
DOCUMENT = ROOT / 'docs/target-curve-engine.md'
NAN, INF = math.nan, math.inf
CURVES = ('harman_2018', 'bk_room_tilt', 'flat_studio', 'garage_workshop_clarity', 'quiet_hours_bass_tame',
          'outdoor_open_air')
PRESETS = ('concrete_two_car_garage', 'drywall_workshop', 'open_bay_driveway', 'quiet_hours_sub_boom',
           'corner_loaded_monitors', 'bright_slap_echo_bay')
RATES = (44100, 48000, 96000)
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '-3', 'empty': '',
               'none': None, 'list': [1], 'dict': {}, 'huge': 10 ** 400, 'complex': 1j}
# Name: (values that pass, values that fail).
BOUNDS = {'max_gain_db': ((0.0, 0, -0.0, -1.0), (0.001, 1, 6.0, 1e300)),
          'min_gain_db': ((-0.5, -18.0, -18), (0.1, 3.0)),
          'limiter_ceiling_dbfs': ((-12.0, -0.1, -6, -1.0), (-12.001, -0.099, 0, 0.0, 3.0, -100.0)),
          'sweep_ceiling_dbfs': ((-12.0, -12, -18.0, -60.0), (-11.999, -6.0, 0, 3.0)),
          'identify_ceiling_dbfs': ((-20.0, -20, -24.0, -60.0), (-19.999, -12.0, 0, 3.0)),
          'play_cap_minutes': ((1, 120, 240, 240.0, 90.5), (0, -1, 0.0, 240.001, 241, 100000)),
          'delay_ms': ((0.0, 0, 20, 20.0, 3.25), (-0.001, -1, 20.001, 100))}
FLAGS = {'max_gain_db': '--max-gain-db', 'min_gain_db': '--min-gain-db', 'limiter_ceiling_dbfs': '--limiter-ceiling',
         'sweep_ceiling_dbfs': '--sweep-ceiling', 'identify_ceiling_dbfs': '--identify-ceiling',
         'play_cap_minutes': '--play-cap-minutes', 'delay_ms': '--delay-ms'}


def slug(value):
    return re.sub(r'\W', '_', str(value).replace('-', 'minus_'))


def generated(cls, name, check, *args):
    """Add one test method that calls ``check(self, *args)``."""
    name = f'test_{name}'
    if hasattr(cls, name):
        raise AssertionError(f'{name}: defined twice')

    def test(self):
        check(self, *args)
    test.__name__ = name
    setattr(cls, name, test)


@functools.lru_cache(maxsize=None)
def preset_text(preset, curve):
    return json.dumps(tce.fit_cut_only_peq(tce.get_preset(preset)['points'], curve))


def preset_fit(preset, curve):
    """A fresh copy of a fit that is only calculated once."""
    return json.loads(preset_text(preset, curve))


def grid(count=97):
    return [20 * 1000 ** (index / (count - 1)) for index in range(count)]


def room(*shapes, base=80.0, count=97):
    """A level response with (Hz, dB, Q) shapes, which have the form of a peaking EQ."""
    return [(freq, base + sum(tce.peaking_gain_db(freq, *shape, 96000) for shape in shapes)) for freq in grid(count)]


def cookbook_db(freq, center, gain, q, rate):
    """|H| of the peaking EQ, from the published coefficients."""
    omega, size = 2 * math.pi * center / rate, 10 ** (gain / 40)
    alpha, z = math.sin(omega) / (2 * q), cmath.exp(-2j * math.pi * freq / rate)
    top = (1 + alpha * size) - 2 * math.cos(omega) * z + (1 - alpha * size) * z * z
    bottom = (1 + alpha / size) - 2 * math.cos(omega) * z + (1 - alpha / size) * z * z
    return 20 * math.log10(abs(top / bottom))


def scalar(text):
    try:
        return json.loads(text)
    except ValueError:
        return text


def read_yaml(text):
    """The small part of YAML that the module writes."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.startswith('#')]

    def block(at, indent):
        if lines[at][1].startswith('- '):
            found = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = indent + 2, lines[at][1][2:]
                item, at = block(at, indent + 2)
                found.append(item)
            return found, at
        found = {}
        while at < len(lines) and lines[at][0] == indent:
            key, _, value = lines[at][1].partition(':')
            value, at = value.strip(), at + 1
            if not value:
                found[key], at = block(at, lines[at][0])
            elif value.startswith('['):
                found[key] = [scalar(item.strip()) for item in value[1:-1].split(',')]
            else:
                found[key] = scalar(value)
        return found, at

    value, end = block(0, 0)
    if end != len(lines):
        raise AssertionError(f'not read to the end: {lines[end]}')
    return value


class Case(unittest.TestCase):
    def refused(self, call, *args, code=None, **options):
        with self.assertRaises(tce.TargetCurveEngineError) as caught:
            call(*args, **options)
        if code:
            self.assertEqual(caught.exception.code, code)
        return caught.exception

    def check_cut_only(self, fit, low=-12.0, q=(0.5, 10.0), most=8):
        self.assertLessEqual(len(fit['filters']), most)
        for item in fit['filters']:
            self.assertLess(item['gain_db'], 0)
            self.assertGreaterEqual(item['gain_db'], low)
            self.assertGreaterEqual(item['q'], q[0])
            self.assertLessEqual(item['q'], q[1])
        for row in fit['predicted_response']:
            self.assertLessEqual(row['eq_db'], 0)


# ---- curves --------------------------------------------------------------------------------------
class CurveTests(Case):
    def test_names(self):
        self.assertEqual(tuple(tce.CURVES), CURVES)

    def test_flat_is_zero(self):
        for freq in grid():
            self.assertEqual(tce.curve_level_db('flat_studio', freq), 0)

    def test_harman_has_a_bass_shelf_and_a_tilt(self):
        self.assertGreater(tce.curve_level_db('harman_2018', 40), 4)
        self.assertLess(tce.curve_level_db('harman_2018', 40) - 6, 0.01)
        self.assertLess(tce.curve_level_db('harman_2018', 15000), -3)

    def test_bk_falls_three_db_per_decade(self):
        self.assertAlmostEqual(tce.curve_level_db('bk_room_tilt', 200) - tce.curve_level_db('bk_room_tilt', 2000), 3)
        self.assertAlmostEqual(tce.curve_level_db('bk_room_tilt', 20) - tce.curve_level_db('bk_room_tilt', 20000), 6)

    def test_garage_holds_back_the_boom(self):
        for freq in (50, 80, 120, 150):
            self.assertLessEqual(tce.curve_level_db('garage_workshop_clarity', freq), -1.5)

    def test_garage_keeps_speech_level(self):
        for freq in (1000, 1500, 2500, 4000):
            self.assertEqual(tce.curve_level_db('garage_workshop_clarity', freq), 0)

    def test_garage_softens_glare(self):
        for freq in (6000, 8000, 12000):
            self.assertLessEqual(tce.curve_level_db('garage_workshop_clarity', freq), -1.5)

    def test_quiet_hours_rolls_off_only_below_80(self):
        levels = [tce.curve_level_db('quiet_hours_bass_tame', freq) for freq in (20, 30, 40, 60, 80)]
        self.assertEqual(levels, sorted(set(levels)))
        self.assertEqual(levels[0], -12)
        self.assertEqual(tce.curve_level_db('quiet_hours_bass_tame', 100), 0)

    def test_outdoor_expects_less_bass(self):
        self.assertLess(tce.curve_level_db('outdoor_open_air', 31.5), tce.curve_level_db('outdoor_open_air', 100) - 4)

    def test_interpolation_is_linear_in_log_frequency(self):
        curve = [(100, 0), (10000, 10)]
        self.assertAlmostEqual(tce.curve_level_db(curve, 1000), 5)
        self.assertAlmostEqual(tce.curve_level_db(curve, 100 * 100 ** .25), 2.5)

    def test_custom_curve_is_level_outside_its_ends(self):
        curve = [(100, -3), (1000, 2)]
        self.assertEqual([tce.curve_level_db(curve, freq) for freq in (1, 20, 100, 1000, 20000, 90000)],
                         [-3, -3, -3, 2, 2, 2])

    def test_custom_forms_are_the_same(self):
        pairs = [[50, 1], [500, -1.5]]
        objects = [{'freq_hz': freq, 'rel_db': level} for freq, level in pairs]
        wanted = 'custom', ((50.0, 1.0), (500.0, -1.5))
        for form in (pairs, tuple(map(tuple, pairs)), objects, {'points': pairs}, {'points': objects}):
            self.assertEqual(tce.resolve_curve(form), wanted)

    def test_custom_limits_are_inclusive(self):
        self.assertEqual(tce.resolve_curve([(20, -24), (20000, 12)])[1], ((20.0, -24.0), (20000.0, 12.0)))

    def test_custom_with_256_points(self):
        self.assertEqual(len(tce.resolve_curve([(20 + index, 0) for index in range(256)])[1]), 256)

    def test_a_frequency_must_be_above_zero(self):
        for freq in (0, -10):
            self.refused(tce.curve_level_db, 'flat_studio', freq, code='out_of_range')

    def test_list_is_a_copy(self):
        tce.list_curves()[0]['points'][0]['rel_db'] = 99
        self.assertEqual(tce.list_curves()[0]['points'][0]['rel_db'], 6)

    def test_custom_curve_drives_a_fit(self):
        fit = tce.fit_cut_only_peq(room((1000, 6, 2)), [(20, 0), (20000, 0)])
        self.assertEqual(fit['target_curve_id'], 'custom')
        self.assertEqual(fit['filters'], tce.fit_cut_only_peq(room((1000, 6, 2)), 'flat_studio')['filters'])


def _curve_valid(self, name):
    points = tce.CURVES[name]['points']
    self.assertEqual((points[0][0], points[-1][0]), (20, 20000))
    self.assertEqual(tce.resolve_curve([list(point) for point in points])[1], points)
    self.assertTrue(tce.CURVES[name]['description'])


def _curve_anchored(self, name):
    self.assertAlmostEqual(tce.curve_level_db(name, 1000), 0, delta=0.05)


def _curve_clamped(self, name):
    points = tce.CURVES[name]['points']
    self.assertEqual(tce.curve_level_db(name, 5), points[0][1])
    self.assertEqual(tce.curve_level_db(name, 48000), points[-1][1])


def _curve_hits_points(self, name):
    for freq, level in tce.CURVES[name]['points']:
        self.assertAlmostEqual(tce.curve_level_db(name, freq), level)


def _curve_between(self, name):
    points = tce.CURVES[name]['points']
    for (low, before), (high, after) in zip(points, points[1:]):
        self.assertAlmostEqual(tce.curve_level_db(name, math.sqrt(low * high)), (before + after) / 2)


def _never_rises(self, name, low):
    levels = [tce.curve_level_db(name, freq) for freq in grid() if freq >= low]
    for before, after in zip(levels, levels[1:]):
        self.assertLessEqual(after, before + 1e-12)


for _name in CURVES:
    generated(CurveTests, f'{_name}_is_valid', _curve_valid, _name)
    generated(CurveTests, f'{_name}_is_zero_at_1_khz', _curve_anchored, _name)
    generated(CurveTests, f'{_name}_is_clamped', _curve_clamped, _name)
    generated(CurveTests, f'{_name}_goes_through_its_points', _curve_hits_points, _name)
    generated(CurveTests, f'{_name}_is_straight_between', _curve_between, _name)
for _name, _low in (('harman_2018', 20), ('bk_room_tilt', 20), ('flat_studio', 20), ('garage_workshop_clarity', 500),
                    ('quiet_hours_bass_tame', 80), ('outdoor_open_air', 125)):
    generated(CurveTests, f'{_name}_never_rises_from_{_low}_hz', _never_rises, _name, _low)

BAD_CURVES = {
    'empty': [], 'one_point': [(100, 0)], 'too_many': [(20 + index, 0) for index in range(257)],
    'unsorted': [(200, 0), (100, 0)], 'repeated': [(100, 0), (100, 1)], 'below_20_hz': [(19.9, 0), (100, 0)],
    'above_20_khz': [(100, 0), (20001, 0)], 'zero_hz': [(0, 0), (100, 0)], 'negative_hz': [(-5, 0), (100, 0)],
    'too_low': [(100, -24.1), (200, 0)], 'too_high': [(100, 12.1), (200, 0)], 'triple': [(100, 0, 0), (200, 0, 0)],
    'flat_list': [100, 0], 'missing_field': [{'freq_hz': 100}, {'freq_hz': 200}], 'none': None, 'number': 5,
    'true': True, 'object_without_points': {'freq_hz': 100}, 'texts': ['ab', 'cd'], 'unknown_name': 'nope',
    'wrong_case': 'HARMAN_2018', 'empty_name': ''}


def _bad_curve(self, curve):
    self.refused(tce.resolve_curve, curve)
    self.refused(tce.fit_cut_only_peq, room(), curve)


def _bad_curve_number(self, value):
    self.refused(tce.resolve_curve, [(value, 0), (20000, 0)], code='invalid_number')
    self.refused(tce.resolve_curve, [(20, 0), (20000, value)], code='invalid_number')
    self.refused(tce.resolve_curve, [{'freq_hz': 20, 'rel_db': value}, (30, 0)], code='invalid_number')


for _name, _value in BAD_CURVES.items():
    generated(CurveTests, f'refuses_custom_{_name}', _bad_curve, _value)
for _name, _value in NOT_NUMBERS.items():
    generated(CurveTests, f'refuses_custom_number_{_name}', _bad_curve_number, _value)


# ---- biquads -------------------------------------------------------------------------------------
class BiquadTests(Case):
    def test_known_coefficients(self):
        # 1 kHz at 48 kHz, -6 dB, Q 1: alpha = sin(pi / 24) / 2, A = 10^(-0.15).
        found = tce.biquad_coefficients(1000, -6, 1, 48000)
        alpha, size = math.sin(math.pi / 24) / 2, 10 ** -.15
        self.assertAlmostEqual(found['b0'], (1 + alpha * size) / (1 + alpha / size), 14)
        self.assertAlmostEqual(found['a2'], (1 - alpha / size) / (1 + alpha / size), 14)
        self.assertEqual(found['b1'], found['a1'])

    def test_opposite_gains_cancel(self):
        for freq in grid(31):
            self.assertAlmostEqual(tce.peaking_gain_db(freq, 800, 7, 2) + tce.peaking_gain_db(freq, 800, -7, 2), 0)

    def test_a_higher_q_is_narrower(self):
        cuts = [tce.peaking_gain_db(1200, 1000, -6, q) for q in (0.5, 1, 2, 4, 8, 12)]
        self.assertEqual(cuts, sorted(cuts))

    def test_shelves_reach_their_gain_at_one_end(self):
        for kind, near, far in (('Lowshelf', 0, 24000), ('Highshelf', 24000, 0)):
            found = tce.biquad_coefficients(500, -6, 0.7, 48000, kind)
            self.assertAlmostEqual(20 * math.log10(abs(tce.biquad_response(found, near))), -6)
            self.assertAlmostEqual(20 * math.log10(abs(tce.biquad_response(found, far))), 0)

    def test_a_steep_cutting_shelf_boosts_next_to_its_corner(self):
        self.assertGreater(tce._highest_db([{'type': 'Lowshelf', 'freq_hz': 200, 'gain_db': -9, 'q': 3}], 48000), 1)

    def test_a_peak_does_not_move_with_the_sample_rate_far_below_it(self):
        for freq in (50, 100, 200):
            values = [tce.peaking_gain_db(freq, 100, -8, 3, rate) for rate in RATES]
            self.assertLess(max(values) - min(values), 0.001)

    def test_nothing_overflows_next_to_the_ends(self):
        for freq in (1e-9, 1e-3, 23999.999, 24000 - 1e-9):
            self.assertAlmostEqual(tce.peaking_gain_db(freq, 1000, -18, 12), 0, 3)


def _biquad(self, center, gain, q, rate):
    found = tce.biquad_coefficients(center, gain, q, rate)
    self.assertAlmostEqual(tce.peaking_gain_db(center, center, gain, q, rate), gain, 9)
    for freq in (0, rate / 2):
        self.assertAlmostEqual(abs(tce.biquad_response(found, freq, rate)), 1, 9)
        self.assertEqual(tce.peaking_gain_db(freq, center, gain, q, rate), 0)
    for freq in grid(25):
        wanted = cookbook_db(freq, center, gain, q, rate)
        self.assertAlmostEqual(tce.peaking_gain_db(freq, center, gain, q, rate), wanted, 8)
        self.assertAlmostEqual(20 * math.log10(abs(tce.biquad_response(found, freq, rate))), wanted, 8)
        self.assertLessEqual(wanted, 1e-9)


def _unity(self, center, q, rate):
    for freq in (0, *grid(15), rate / 2):
        self.assertEqual(tce.peaking_gain_db(freq, center, 0, q, rate), 0)
        self.assertAlmostEqual(tce.biquad_response(tce.biquad_coefficients(center, 0, q, rate), freq, rate), 1, 12)


def _bandwidth(self, center, q, rate):
    """Between the two frequencies at half the gain in dB, tan(pi f / rate) spans tan(pi center / rate) / Q."""
    warped = math.tan(math.pi * center / rate)
    half = (1 / q) / 2
    for sign in (-1, 1):
        edge = warped * (math.sqrt(1 + half * half) + sign * half)
        self.assertAlmostEqual(tce.peaking_gain_db(math.atan(edge) * rate / math.pi, center, -10, q, rate), -5, 6)


def _linter_agrees(self, kind, center, q, rate):
    config = {'devices': {'samplerate': rate, 'capture': {'channels': 1}},
              'filters': {'one': {'type': 'Biquad',
                                  'parameters': {'type': kind, 'freq': center, 'gain': -7.5, 'q': q}}},
              'pipeline': [{'type': 'Filter', 'channels': [0], 'names': ['one']}]}
    freqs = [20.0, center / 2, center, center * 1.5, 15000.0]
    channel = dsp_linter.analyze_chain_response(config, frequencies_hz=freqs)['channels'][0]
    found = tce.biquad_coefficients(center, -7.5, q, rate, kind)
    for freq, level, phase in zip(freqs, channel['magnitude_db'], channel['phase_deg']):
        value = tce.biquad_response(found, freq, rate)
        self.assertAlmostEqual(20 * math.log10(abs(value)), level, delta=1e-4)
        self.assertAlmostEqual(math.degrees(cmath.phase(value)), phase, delta=1e-4)


for _rate in RATES:
    for _center in (40, 1000, 12000):
        for _q in (0.5, 3, 12):
            generated(BiquadTests, f'peaking_{_center}_hz_q_{slug(_q)}_at_{_rate}', _biquad, _center, -9.0, _q, _rate)
        generated(BiquadTests, f'no_gain_is_unity_{_center}_hz_at_{_rate}', _unity, _center, 2, _rate)
        generated(BiquadTests, f'bandwidth_{_center}_hz_at_{_rate}', _bandwidth, _center, 1.7, _rate)
    for _kind in ('Peaking', 'Lowshelf', 'Highshelf'):
        generated(BiquadTests, f'{_kind}_like_the_linter_at_{_rate}', _linter_agrees, _kind, 300.0, 0.7, _rate)


# ---- presets -------------------------------------------------------------------------------------
class PresetTests(Case):
    def test_names(self):
        self.assertEqual(tuple(tce.PRESETS), PRESETS)
        self.assertEqual([preset['id'] for preset in tce.list_presets()], list(PRESETS))

    def test_unknown(self):
        for name in ('nope', '', None, 3, ['drywall_workshop']):
            self.refused(tce.get_preset, name, code='unknown_name')

    def test_a_copy_is_returned(self):
        tce.get_preset(PRESETS[0])['points'][0]['spl_db'] = 999
        self.assertLess(tce.get_preset(PRESETS[0])['points'][0]['spl_db'], 200)


def _preset_shape(self, name):
    preset = tce.get_preset(name)
    freqs = [point['freq_hz'] for point in preset['points']]
    self.assertTrue(48 <= len(freqs) <= 96)
    self.assertEqual((freqs[0], freqs[-1]), (20.0, 20000.0))
    steps = [math.log(after / before) for before, after in zip(freqs, freqs[1:])]
    self.assertLess(max(steps) - min(steps), 0.002)
    self.assertIn(preset['recommended_curve'], CURVES)
    self.assertTrue(preset['description'])
    self.assertTrue(all(20 < point['spl_db'] < 110 for point in preset['points']))


def _preset_room(self, name):
    fit = preset_fit(name, 'flat_studio')
    self.assertGreaterEqual(len(fit['sbir_nulls']), 1)
    self.assertGreater(fit['metrics']['before_max_peak_above_target_db'], 3)


for _name in PRESETS:
    generated(PresetTests, f'{_name}_points', _preset_shape, _name)
    generated(PresetTests, f'{_name}_has_peaks_and_nulls', _preset_room, _name)


# ---- fits of all presets to all curves -------------------------------------------------------------
class CombinationTests(Case):
    pass


def _combination_cut_only(self, preset, curve):
    fit = preset_fit(preset, curve)
    self.assertEqual((fit['verdict'], fit['ok'], fit['applied'], fit['target_curve_id']), ('PASS', True, False, curve))
    self.assertTrue(fit['filters'])
    self.check_cut_only(fit)


def _combination_improves(self, preset, curve):
    found = preset_fit(preset, curve)['metrics']
    self.assertLess(found['after_rms_error_db'], found['before_rms_error_db'])
    self.assertAlmostEqual(found['rms_improvement_db'], found['before_rms_error_db'] - found['after_rms_error_db'],
                           delta=2e-4)
    self.assertLess(found['after_above_target_rms_db'], 0.5 * found['before_above_target_rms_db'])
    self.assertLess(found['after_max_peak_above_target_db'], found['before_max_peak_above_target_db'])


def _combination_response(self, preset, curve):
    """The predicted response, worked out again from the measurement, the curve and the listed filters."""
    fit = preset_fit(preset, curve)
    for point, row in zip(tce.get_preset(preset)['points'], fit['predicted_response'], strict=True):
        freq = point['freq_hz']
        target = tce.curve_level_db(curve, freq) + fit['anchor_offset_db']
        cut = sum(cookbook_db(freq, item['freq_hz'], item['gain_db'], item['q'], 48000) for item in fit['filters'])
        for name, value in (('freq_hz', freq), ('measured_db', point['spl_db']), ('target_db', target), ('eq_db', cut),
                            ('predicted_db', point['spl_db'] + cut), ('error_before_db', point['spl_db'] - target),
                            ('error_after_db', point['spl_db'] + cut - target)):
            self.assertAlmostEqual(row[name], value, delta=2e-4)


def _combination_nulls(self, preset, curve):
    """Nulls are reported, are below the target, and are never raised."""
    fit = preset_fit(preset, curve)
    rows = {round(row['freq_hz'], 2): row for row in fit['predicted_response']}
    for null in fit['sbir_nulls']:
        row = rows[null['freq_hz']]
        self.assertAlmostEqual(-row['error_before_db'], null['depth_db'], delta=0.01)
        self.assertGreaterEqual(null['depth_db'], 4)
        self.assertLessEqual(row['predicted_db'], row['measured_db'])


def _combination_lint(self, preset, curve):
    config = tce.emit_camilladsp_config(preset_fit(preset, curve))
    report = dsp_linter.lint_dsp_config(config, max_gain_db=0.0)
    self.assertEqual((report['verdict'], report['safe'], report['warnings']), ('pass', True, []))
    self.assertEqual([channel['limiter_ceiling_db'] for channel in report['channels']], [-1.0, -1.0])


def _combination_yaml(self, preset, curve):
    fit = preset_fit(preset, curve)
    self.assertEqual(read_yaml(tce.emit_camilladsp_yaml(fit)), tce.emit_camilladsp_config(fit))


for _preset in PRESETS:
    for _curve in CURVES:
        for _name, _check in (('cuts_only', _combination_cut_only), ('improves', _combination_improves),
                              ('response', _combination_response), ('nulls', _combination_nulls),
                              ('lint', _combination_lint), ('yaml', _combination_yaml)):
            generated(CombinationTests, f'{_preset}_to_{_curve}_{_name}', _check, _preset, _curve)


# ---- the solver ----------------------------------------------------------------------------------
class SolverTests(Case):
    def test_finds_the_inverse_of_one_resonance(self):
        fit = tce.fit_cut_only_peq(room((63, 8, 4)), 'flat_studio')
        first = fit['filters'][0]
        self.assertAlmostEqual(first['freq_hz'], 63, delta=1)
        self.assertAlmostEqual(first['gain_db'], -8, delta=0.3)
        self.assertAlmostEqual(first['q'], 4, delta=0.3)
        self.assertLess(fit['metrics']['after_rms_error_db'], 0.1)

    def test_takes_the_most_prominent_peak_first(self):
        fit = tce.fit_cut_only_peq(room((60, 5, 4), (4000, 9, 4)), 'flat_studio')
        self.assertAlmostEqual(fit['filters'][0]['freq_hz'], 4000, delta=80)
        self.assertAlmostEqual(fit['filters'][1]['freq_hz'], 60, delta=2)

    def test_a_level_response_needs_nothing(self):
        fit = tce.fit_cut_only_peq(room(), 'flat_studio')
        self.assertEqual((fit['verdict'], fit['filters'], fit['sbir_nulls']), ('PASS', [], []))
        self.assertEqual(fit['metrics']['after_rms_error_db'], 0)

    def test_a_dip_alone_needs_nothing(self):
        self.assertEqual(tce.fit_cut_only_peq(room((90, -15, 6)), 'flat_studio')['filters'], [])

    def test_a_wide_dip_is_not_a_null(self):
        fit = tce.fit_cut_only_peq(room((90, -9, 0.6)), 'flat_studio')
        self.assertEqual((fit['filters'], fit['sbir_nulls']), ([], []))

    def test_a_falling_end_is_not_a_null(self):
        points = [(freq, 80 - max(0, 60 - freq)) for freq in grid()]
        self.assertEqual(tce.fit_cut_only_peq(points, 'flat_studio')['sbir_nulls'], [])

    def test_a_shallow_dip_is_not_a_null(self):
        self.assertEqual(tce.fit_cut_only_peq(room((150, -3.5, 8)), 'flat_studio')['sbir_nulls'], [])

    def test_a_null_next_to_a_peak(self):
        fit = tce.fit_cut_only_peq(room((60, 9, 4), (110, -16, 7)), 'flat_studio')
        self.check_cut_only(fit)
        self.assertEqual(len(fit['sbir_nulls']), 1)
        self.assertAlmostEqual(fit['filters'][0]['freq_hz'], 60, delta=3)

    def test_two_nulls(self):
        nulls = tce.fit_cut_only_peq(room((110, -14, 7), (330, -10, 7)), 'flat_studio')['sbir_nulls']
        self.assertEqual([round(null['freq_hz'] / 10) for null in nulls], [11, 33])

    def test_a_null_moves_the_median_less_than_the_mean(self):
        median, mean = (tce.fit_cut_only_peq(room((1000, -20, 12)), 'flat_studio', anchor_mode=mode)['anchor_offset_db']
                        for mode in ('band_median', 'band_mean'))
        self.assertAlmostEqual(median, 80, delta=1)
        self.assertLess(mean, median - 1)

    def test_a_null_of_any_depth_is_never_filled(self):
        for depth in (-6, -15, -30, -60):
            for center in (45, 90, 230, 3000):
                with self.subTest(depth=depth, center=center):
                    fit = tce.fit_cut_only_peq(room((63, 8, 4), (center, depth, 8)), 'flat_studio', max_filters=4)
                    self.check_cut_only(fit, most=4)
                    self.assertTrue(any(abs(math.log2(null['freq_hz'] / center)) < 0.1 for null in fit['sbir_nulls']))
                    for row in fit['predicted_response']:
                        self.assertLessEqual(row['predicted_db'], row['measured_db'])

    def test_random_measurements_are_only_cut(self):
        source = random.Random(3)
        for _ in range(12):
            level, points = 80.0, []
            for freq in sorted(10 ** source.uniform(1, 4.6) for _ in range(source.randint(30, 150))):
                level += source.gauss(0, 3)
                points.append((freq, level))
            fit = tce.fit_cut_only_peq(points, source.choice(CURVES), max_filters=4,
                                       sample_rate_hz=source.choice(RATES))
            self.check_cut_only(fit, most=4)
            self.assertEqual(tce.lint_config(tce.emit_camilladsp_config(fit))['verdict'], 'pass')

    def test_what_a_null_note_says(self):
        null, = tce.fit_cut_only_peq(room((110, -14, 5)), 'flat_studio')['sbir_nulls']
        self.assertEqual(null['action'], 'ignored')
        self.assertAlmostEqual(null['estimated_q'], 5, delta=1.5)
        self.assertAlmostEqual(null['path_difference_m'], 343 / 220, delta=0.05)
        for word in ('boost', 'headroom', 'driver', 'amplifier'):
            self.assertIn(word, null['advice'])

    def test_peaks_below_the_prominence_stay(self):
        points = room((63, 3, 4))
        self.assertTrue(tce.fit_cut_only_peq(points, 'flat_studio')['filters'])
        self.assertEqual(tce.fit_cut_only_peq(points, 'flat_studio', min_peak_prominence_db=4)['filters'], [])

    def test_a_peak_deeper_than_the_floor_takes_more_filters(self):
        fit = tce.fit_cut_only_peq(room((63, 16, 3)), 'flat_studio', min_gain_db=-6)
        self.assertGreater(len(fit['filters']), 1)
        self.check_cut_only(fit, low=-6)

    def test_max_gain_is_the_weakest_cut(self):
        fit = tce.fit_cut_only_peq(room((63, 8, 4), (4000, 5, 3)), 'flat_studio', max_gain_db=-3)
        self.assertTrue(fit['filters'])
        self.assertTrue(all(-12 <= item['gain_db'] <= -3 for item in fit['filters']))

    def test_no_filter_above_its_share_of_the_sample_rate(self):
        points = [(freq, 80 + (10 if freq > 15000 else 0)) for freq in grid()]
        fit = tce.fit_cut_only_peq(points, 'flat_studio', sample_rate_hz=44100)
        self.assertTrue(fit['filters'])
        self.assertTrue(all(item['freq_hz'] <= 0.45 * 44100 for item in fit['filters']))

    def test_more_filters_are_never_worse(self):
        points, errors = tce.get_preset('corner_loaded_monitors')['points'], []
        for count in (1, 2, 4, 8, 16):
            fit = tce.fit_cut_only_peq(points, 'flat_studio', max_filters=count)
            errors.append(fit['metrics']['after_rms_error_db'])
        self.assertEqual(errors, sorted(errors, reverse=True))

    def test_a_shorter_fit_is_the_start_of_a_longer_one(self):
        points = tce.get_preset('drywall_workshop')['points']
        short, long = (tce.fit_cut_only_peq(points, max_filters=count)['filters'] for count in (3, 6))
        self.assertEqual(short, long[:3])

    def test_contributions_add_up(self):
        fit = preset_fit('concrete_two_car_garage', 'flat_studio')
        found = fit['metrics']
        self.assertAlmostEqual(sum(item['contribution_rms_reduction_db'] for item in fit['filters']),
                               found['before_above_target_rms_db'] - found['after_above_target_rms_db'], delta=1e-3)
        for item in fit['filters']:
            self.assertGreater(item['contribution_rms_reduction_db'], 0)
            self.assertLess(item['peak_after_db'], item['peak_before_db'])

    def test_filter_fields(self):
        for index, item in enumerate(preset_fit('concrete_two_car_garage', 'flat_studio')['filters'], 1):
            self.assertEqual((item['index'], item['type'], item['sample_rate_hz']), (index, 'Peaking', 48000))
            self.assertEqual(item['coefficients'],
                             tce.biquad_coefficients(item['freq_hz'], item['gain_db'], item['q'], 48000))

    def test_the_same_input_gives_the_same_text(self):
        points = tce.get_preset('bright_slap_echo_bay')['points']
        self.assertEqual(json.dumps(tce.fit_cut_only_peq(points, 'bk_room_tilt')),
                         preset_text('bright_slap_echo_bay', 'bk_room_tilt'))

    def test_the_input_is_not_changed(self):
        points = tce.get_preset('drywall_workshop')['points']
        before = copy.deepcopy(points)
        tce.fit_cut_only_peq(points)
        self.assertEqual(points, before)

    def test_a_level_offset_only_moves_the_anchor(self):
        points = room((63, 8, 4), (900, 4, 3))
        one = tce.fit_cut_only_peq(points, 'flat_studio')
        other = tce.fit_cut_only_peq([(freq, level - 100) for freq, level in points], 'flat_studio')
        self.assertAlmostEqual(one['anchor_offset_db'] - other['anchor_offset_db'], 100, delta=1e-3)
        self.assertEqual(len(one['filters']), len(other['filters']))
        for name in ('freq_hz', 'gain_db', 'q'):
            self.assertAlmostEqual(one['filters'][0][name], other['filters'][0][name], delta=0.02)

    def test_metrics_are_the_plain_rms_for_log_spaced_points(self):
        fit = preset_fit('open_bay_driveway', 'flat_studio')
        errors = [row['error_after_db'] for row in fit['predicted_response']]
        self.assertAlmostEqual(fit['metrics']['after_rms_error_db'],
                               math.sqrt(sum(error * error for error in errors) / len(errors)), delta=0.01)

    def test_linearly_spaced_points_are_weighted(self):
        """A bass peak counts the same, however dense the treble is."""
        shape = 63, 9, 3
        log = tce.fit_cut_only_peq(room(shape, count=300), 'flat_studio')
        linear = tce.fit_cut_only_peq([(freq, 80 + tce.peaking_gain_db(freq, *shape, 96000))
                                       for freq in range(20, 20001, 5)], 'flat_studio')
        self.assertAlmostEqual(log['metrics']['before_rms_error_db'], linear['metrics']['before_rms_error_db'],
                               delta=0.05)
        self.assertAlmostEqual(linear['filters'][0]['freq_hz'], 63, delta=1.5)
        self.assertLess(linear['metrics']['after_rms_error_db'], 0.3)

    def test_points_outside_the_band_are_left_out(self):
        fit = tce.fit_cut_only_peq([(5, 60), (10, 60), *room(), (22000, 40)], 'flat_studio')
        self.assertEqual((fit['points_outside_band'], len(fit['predicted_response'])), (3, 97))

    def test_measurement_forms_are_the_same(self):
        pairs = room((63, 8, 4))
        objects = [{'freq_hz': freq, 'spl_db': level} for freq, level in pairs]
        wanted = tce.fit_cut_only_peq(pairs, max_filters=2)
        for form in (objects, {'points': objects}, tuple(pairs), [list(pair) for pair in pairs]):
            self.assertEqual(tce.fit_cut_only_peq(form, max_filters=2), wanted)

    def test_the_result_is_strict_json(self):
        json.dumps(preset_fit('drywall_workshop', 'harman_2018'), allow_nan=False)

    # Anchors
    def test_anchor_modes_on_known_levels(self):
        """In the anchor band the level climbs evenly from 70 to 80 dB."""
        points = [(20, 70), (500, 70), (2000, 80), (20000, 80)]
        for options, wanted in (({}, 75), ({'anchor_mode': 'band_mean'}, 75),
                                ({'anchor_mode': 'percentile', 'anchor_percentile': 25}, 72.5),
                                ({'anchor_mode': 'percentile', 'anchor_percentile': 75}, 77.5),
                                ({'anchor_mode': 'percentile'}, 75),
                                ({'anchor_band_hz': (2000, 8000)}, 80)):
            with self.subTest(options=options):
                fit = tce.fit_cut_only_peq(points, 'flat_studio', **options)
                self.assertAlmostEqual(fit['anchor_offset_db'], wanted, delta=1e-3)

    def test_the_median_ignores_a_peak_that_moves_the_mean(self):
        median, mean = (tce.fit_cut_only_peq(room((1000, 15, 10)), 'flat_studio', anchor_mode=mode)['anchor_offset_db']
                        for mode in ('band_median', 'band_mean'))
        self.assertGreater(mean, median + 0.5)

    def test_the_anchor_does_not_depend_on_the_spacing(self):
        points = [(20, 70), (500, 70), (2000, 80), (20000, 80)]
        dense = sorted({*points, *((1500 + index, 70 + 10 * math.log(3 + index / 500) / math.log(4))
                                   for index in range(1, 400))})
        self.assertAlmostEqual(tce.fit_cut_only_peq(dense, 'flat_studio')['anchor_offset_db'], 75, delta=0.01)

    def test_a_lower_percentile_cuts_more(self):
        points = tce.get_preset('bright_slap_echo_bay')['points']
        low, high = (tce.fit_cut_only_peq(points, 'flat_studio', anchor_mode='percentile', anchor_percentile=value)
                     for value in (25, 75))
        self.assertLess(low['anchor_offset_db'], high['anchor_offset_db'])
        self.assertGreater(low['metrics']['before_above_target_rms_db'], high['metrics']['before_above_target_rms_db'])

    def test_the_measurement_must_cover_the_anchor_band(self):
        self.refused(tce.fit_cut_only_peq, [(20, 80), (100, 80), (520, 80)], code='invalid_points')

    # Comparison
    def test_compare_has_all_curves(self):
        points = tce.get_preset('open_bay_driveway')['points']
        report = tce.compare_curves(points)
        self.assertEqual([row['target_curve_id'] for row in report['comparison']], list(CURVES))
        for row in report['comparison']:
            self.assertEqual(row['metrics'], preset_fit('open_bay_driveway', row['target_curve_id'])['metrics'])
            self.assertLess(row['deepest_cut_db'], 0)

    def test_compare_refuses(self):
        for curves in ([], ['nope'], ['flat_studio', 'flat_studio'], 'flat_studio', [None], [['flat_studio']]):
            self.refused(tce.compare_curves, room(), curves)


def _with_options(self, options, low, q, most):
    for preset in ('concrete_two_car_garage', 'quiet_hours_sub_boom'):
        fit = tce.fit_cut_only_peq(tce.get_preset(preset)['points'], 'flat_studio', **options)
        self.assertTrue(fit['filters'])
        self.check_cut_only(fit, low, q, most)
        self.assertGreater(fit['metrics']['rms_improvement_db'], 0)
        self.assertEqual(tce.lint_config(tce.emit_camilladsp_config(fit))['verdict'], 'pass')


def _ignores_null(self, freq, depth, q):
    fit = tce.fit_cut_only_peq(room((freq, -depth, q), (45, 7, 4)), 'flat_studio')
    null, = fit['sbir_nulls']
    self.assertAlmostEqual(null['freq_hz'], freq, delta=freq * 0.05)
    self.assertGreater(null['depth_db'], 4)
    self.check_cut_only(fit)
    self.assertFalse([item for item in fit['filters'] if abs(math.log2(item['freq_hz'] / freq)) < 0.2])


for _count in (1, 2, 3, 5, 8, 12, 16):
    generated(SolverTests, f'max_filters_{_count}', _with_options, {'max_filters': _count}, -12, (0.5, 10), _count)
for _low in (-0.5, -3.0, -6.0, -18.0):
    generated(SolverTests, f'min_gain_{slug(_low)}', _with_options, {'min_gain_db': _low}, _low, (0.5, 10), 8)
for _q in ((0.5, 0.5), (0.5, 2.0), (3.0, 5.0), (0.5, 12.0), (12.0, 12.0)):
    generated(SolverTests, f'q_from_{slug(_q[0])}_to_{slug(_q[1])}', _with_options, {'q_min': _q[0], 'q_max': _q[1]},
              -12, _q, 8)
for _mode in tce.ANCHOR_MODES:
    generated(SolverTests, f'anchor_{_mode}', _with_options, {'anchor_mode': _mode}, -12, (0.5, 10), 8)
for _rate in RATES:
    generated(SolverTests, f'sample_rate_{_rate}', _with_options, {'sample_rate_hz': _rate}, -12, (0.5, 10), 8)
for _freq in (90, 180, 400, 3000):
    for _depth, _q in ((8, 5), (20, 8)):
        generated(SolverTests, f'null_{_freq}_hz_{_depth}_db', _ignores_null, _freq, _depth, _q)


# ---- validation ----------------------------------------------------------------------------------
class ValidationTests(Case):
    def test_the_error_names_the_field(self):
        error = self.refused(tce.fit_cut_only_peq, room(), q_min=0.1)
        self.assertTrue(error.message.startswith('q_min:'))
        self.assertIsInstance(error, ValueError)

    def test_numbers_are_checked_before_safety(self):
        self.refused(tce.fit_cut_only_peq, room(), max_gain_db=6, delay_ms=NAN, code='invalid_number')

    def test_frequencies_too_close_for_a_slope(self):
        for freq in (1000.0, 1023.9999999999999):
            after = math.nextafter(freq, INF)
            self.refused(tce.curve_level_db, [(freq, 0), (after, 1)], freq, code='invalid_points')
            points = [(at, 80) for at in grid() if at < 990] + [(freq, 80), (after, 60), (2000, 80), (9000, 80)]
            self.refused(tce.fit_cut_only_peq, points, code='invalid_points')
            points[-3] = freq * (1 + 1e-8), 60
            json.dumps(tce.fit_cut_only_peq(points), allow_nan=False)

    def test_too_many_measured_points(self):
        self.refused(tce.fit_cut_only_peq, [(20 + index / 10, 80) for index in range(20001)], code='invalid_points')


BAD_OPTIONS = {
    'max_filters': (0, 17, -1, 8.0), 'sample_rate_hz': (0, 22050, 47999, 88200, 192000, 48000.0),
    'min_gain_db': (-18.001, -0.499, 0, -100), 'max_gain_db': (-12.001, -20), 'q_min': (0.499, 0, -1, 10.5, 12.1),
    'q_max': (0.4, 12.001, 100), 'min_peak_prominence_db': (0, -1), 'anchor_percentile': (24.9, 75.1, 0, 100),
    'anchor_mode': ('median', '', None, 1, ['band_median']),
    'anchor_band_hz': ((2000, 500), (500, 500), (10, 2000), (500, 30000), (500,), (500, 1000, 2000), 500, None, 'ab')}
BAD_MEASUREMENTS = {
    'empty': [], 'two_points': [(500, 80), (2000, 80)], 'none': None, 'text': 'drywall_workshop', 'number': 80,
    'unsorted': [(20, 80), (2000, 80), (500, 80)], 'repeated': [(20, 80), (500, 80), (500, 80), (2000, 80)],
    'zero_hz': [(0, 80), (500, 80), (2000, 80)], 'negative_hz': [(-1, 80), (500, 80), (2000, 80)],
    'too_loud': [(20, 301), (500, 80), (2000, 80)], 'flat_list': [20, 80, 500, 80],
    'triple': [(20, 80, 0), (500, 80, 0), (2000, 80, 0)], 'object_without_points': {'freq_hz': 20},
    'wrong_field': [{'freq_hz': 20, 'rel_db': 1}] * 3, 'all_outside': [(1, 80), (2, 80), (3, 80), (4, 80)]}


def _bad_option(self, name, value):
    self.refused(tce.fit_cut_only_peq, room(), **{name: value})


def _not_a_number(self, name, value):
    if name == 'anchor_band_hz':
        value = (500, value)
    self.refused(tce.fit_cut_only_peq, room(), **{name: value}, code='invalid_number')


def _bad_measurement(self, value):
    self.refused(tce.fit_cut_only_peq, value)


def _bad_measured_number(self, value):
    self.refused(tce.fit_cut_only_peq, [(20, 80), (500, value), (2000, 80)], code='invalid_number')
    self.refused(tce.fit_cut_only_peq, [(20, 80), {'freq_hz': value, 'spl_db': 80}, (2000, 80)], code='invalid_number')


for _name, _values in BAD_OPTIONS.items():
    for _index, _value in enumerate(_values):
        generated(ValidationTests, f'refuses_{_name}_{_index}_{slug(_value)[:20]}', _bad_option, _name, _value)
for _name in (*BOUNDS, 'q_min', 'q_max', 'min_peak_prominence_db', 'anchor_percentile', 'anchor_band_hz',
              'max_filters', 'sample_rate_hz'):
    for _kind, _value in NOT_NUMBERS.items():
        if _kind != 'huge' or _name not in ('max_filters', 'sample_rate_hz'):     # that is a whole number
            generated(ValidationTests, f'{_name}_is_not_{_kind}', _not_a_number, _name, _value)
for _name, _value in BAD_MEASUREMENTS.items():
    generated(ValidationTests, f'refuses_measurement_{_name}', _bad_measurement, _value)
for _name, _value in NOT_NUMBERS.items():
    generated(ValidationTests, f'refuses_measured_{_name}', _bad_measured_number, _value)


# ---- safety --------------------------------------------------------------------------------------
class SafetyTests(Case):
    POINTS = room((63, 8, 4))
    MANUAL = {'freq_hz': 63, 'gain_db': -8, 'q': 4}

    def failed(self, *names, **options):
        fit = tce.fit_cut_only_peq(self.POINTS, 'flat_studio', **options)
        self.assertEqual((fit['verdict'], fit['ok'], fit['safety']['verdict'], fit['safety']['cut_only']),
                         ('FAIL', False, 'FAIL', False))
        self.assertEqual([check['name'] for check in fit['safety_checks'] if check['status'] == 'fail'], list(names))
        self.assertEqual(len(fit['safety']['failures']), len(names))
        self.assertEqual((fit['filters'], fit['metrics']['filter_count']), ([], 0))
        self.assertTrue(all(row['eq_db'] == 0 for row in fit['predicted_response']))
        with self.assertRaises(tce.SafetyViolation):
            tce.emit_camilladsp_config(fit)
        return fit

    def test_defaults(self):
        safety = tce.fit_cut_only_peq(self.POINTS)['safety']
        self.assertEqual({name: safety[name] for name in ('limiter_ceiling_dbfs', 'sweep_ceiling_dbfs',
                                                          'identify_ceiling_dbfs', 'play_cap_minutes', 'delay_ms')},
                         {'limiter_ceiling_dbfs': -1, 'sweep_ceiling_dbfs': -18, 'identify_ceiling_dbfs': -24,
                          'play_cap_minutes': 120, 'delay_ms': 0})
        self.assertEqual((safety['cut_only'], safety['failures']), (True, []))

    def test_every_violation_is_listed(self):
        self.failed('max_gain_db', 'limiter_ceiling_dbfs', 'delay_ms', 'sweep_ceiling_dbfs', 'identify_ceiling_dbfs',
                    'play_cap_minutes', max_gain_db=3, limiter_ceiling_dbfs=0, delay_ms=-1, sweep_ceiling_dbfs=0,
                    identify_ceiling_dbfs=0, play_cap_minutes=500)

    def test_the_delay_limit_is_that_of_the_runtime(self):
        self.assertEqual(tuple(tce.DELAY_MS), tuple(audio_config.ALIGNMENT_LIMITS['delay_ms']))

    # Manual filters
    def test_manual_filters_replace_the_fit(self):
        fit = tce.fit_cut_only_peq(self.POINTS, 'flat_studio', manual_filters=[self.MANUAL])
        item, = fit['filters']
        self.assertEqual((fit['verdict'], item['freq_hz'], item['gain_db'], item['q']), ('PASS', 63, -8, 4))
        self.assertLess(fit['metrics']['after_rms_error_db'], 0.05)

    def test_no_manual_filters_is_no_equalizer(self):
        fit = tce.fit_cut_only_peq(self.POINTS, manual_filters=[])
        self.assertEqual((fit['verdict'], fit['filters']), ('PASS', []))
        self.assertEqual(tce.lint_config(tce.emit_camilladsp_config(fit))['verdict'], 'pass')

    def test_manual_shelf(self):
        for kind in ('Lowshelf', 'Highshelf'):
            fit = tce.fit_cut_only_peq(self.POINTS, manual_filters=[{**self.MANUAL, 'type': kind, 'q': 0.7}])
            self.assertEqual((fit['verdict'], fit['filters'][0]['type']), ('PASS', kind))
            self.assertEqual(tce.lint_config(tce.emit_camilladsp_config(fit))['verdict'], 'pass')

    def test_manual_steep_shelf_boosts(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.failed('single_filter_response', 'combined_response', manual_filters=[{**self.MANUAL, 'type': kind}])

    def test_a_boost_that_another_filter_hides(self):
        shelf = {'type': 'Highshelf', 'freq_hz': 4300, 'gain_db': -1, 'q': 8}
        fit = self.failed('single_filter_response', manual_filters=[
            shelf, {'type': 'Lowshelf', 'freq_hz': 12000, 'gain_db': -12, 'q': 0.5}])
        together, = (check for check in fit['safety_checks'] if check['name'] == 'combined_response')
        self.assertEqual(together['status'], 'pass')

    def test_what_passes_here_passes_the_linter(self):
        source, passed = random.Random(7), 0
        for _ in range(60):
            rate = source.choice(RATES)
            manual = [{'type': source.choice(tce.FILTER_TYPES), 'freq_hz': 20 * 900 ** source.random(),
                       'gain_db': -12 * source.random() ** 3, 'q': 0.5 * 20 ** source.random() ** 3}
                      for _ in range(source.randint(1, 3))]
            fit = tce.fit_cut_only_peq(self.POINTS, manual_filters=manual, sample_rate_hz=rate)
            if fit['ok']:
                passed += 1
                report = tce.lint_config(tce.emit_camilladsp_config(fit))
                self.assertEqual((report['verdict'], report['warnings']), ('pass', []), manual)
        self.assertGreater(passed, 10)
        self.assertLess(passed, 60)

    def test_the_next_float_after_a_bound_fails(self):
        for name, bound, beyond in (
                ('max_gain_db', 0.0, INF), ('limiter_ceiling_dbfs', -0.1, INF), ('limiter_ceiling_dbfs', -12.0, -INF),
                ('sweep_ceiling_dbfs', -12.0, INF), ('identify_ceiling_dbfs', -20.0, INF),
                ('play_cap_minutes', 240.0, INF), ('play_cap_minutes', 1.0, -INF),
                ('delay_ms', 0.0, -INF), ('delay_ms', 20.0, INF)):
            with self.subTest(name=name, bound=bound):
                self.failed(name, **{name: math.nextafter(bound, beyond)})

    def test_one_boost_between_cuts(self):
        self.failed('manual_filters[1].gain_db', 'single_filter_response',
                    manual_filters=[self.MANUAL, {**self.MANUAL, 'gain_db': 0.5}, self.MANUAL])

    def test_manual_filters_that_are_not_usable(self):
        for value in ({}, 'x', 5, [None], [[63, -8, 4]], [{'freq_hz': 63}], [{**self.MANUAL, 'extra': 1}],
                      [{**self.MANUAL, 'q': 20}], [{**self.MANUAL, 'freq_hz': 10}], [{**self.MANUAL, 'gain_db': -13}],
                      [{**self.MANUAL, 'gain_db': NAN}], [{**self.MANUAL, 'gain_db': True}],
                      [{**self.MANUAL, 'type': 'Highpass'}], [{**self.MANUAL, 'type': None}], [self.MANUAL] * 9):
            with self.subTest(value=value):
                self.refused(tce.fit_cut_only_peq, self.POINTS, manual_filters=value)


def _bound_passes(self, name, value):
    fit = tce.fit_cut_only_peq(self.POINTS, 'flat_studio', max_filters=2, **{name: value})
    self.assertEqual((fit['verdict'], fit['safety']['failures']), ('PASS', []))
    self.assertTrue(fit['filters'])


def _bound_fails(self, name, value):
    fit = self.failed(name, **{name: value})
    check, = (check for check in fit['safety_checks'] if check['status'] == 'fail')
    self.assertEqual(check['value'], value)


def _manual_boost(self, kind, gain):
    names = ['manual_filters[0].gain_db', *(['single_filter_response', 'combined_response'] if gain > 0.01 else [])]
    self.failed(*names, manual_filters=[{'type': kind, 'freq_hz': 100, 'gain_db': gain, 'q': 0.7}])


for _name, (_good, _bad) in BOUNDS.items():
    for _index, _value in enumerate(_good):
        generated(SafetyTests, f'{_name}_allows_{_index}_{slug(_value)}', _bound_passes, _name, _value)
    for _index, _value in enumerate(_bad):
        generated(SafetyTests, f'{_name}_fails_{_index}_{slug(_value)}', _bound_fails, _name, _value)
for _kind in tce.FILTER_TYPES:
    for _gain in (0.001, 0.1, 6.0):
        generated(SafetyTests, f'manual_{_kind}_boost_{slug(_gain)}', _manual_boost, _kind, _gain)


# ---- CamillaDSP ----------------------------------------------------------------------------------
class EmitterTests(Case):
    def setUp(self):
        self.fit = preset_fit('drywall_workshop', 'garage_workshop_clarity')

    def test_structure(self):
        config = tce.emit_camilladsp_config(self.fit)
        self.assertEqual(config['devices']['samplerate'], 48000)
        self.assertEqual([config['devices'][side]['channels'] for side in ('capture', 'playback')], [2, 2])
        self.assertNotIn('alignment_delay', config['filters'])
        step, = config['pipeline']
        self.assertEqual(step['channels'], [0, 1])
        self.assertEqual(step['names'], list(config['filters']))
        self.assertEqual(step['names'][-1], 'safety_limiter')
        self.assertEqual(len(step['names']), len(self.fit['filters']) + 1)

    def test_filters_are_those_of_the_fit(self):
        config = tce.emit_camilladsp_config(self.fit)
        for item in self.fit['filters']:
            self.assertEqual(config['filters'][f"peq_{item['index']:02d}"], {'type': 'Biquad', 'parameters': {
                'type': 'Peaking', 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}})

    def test_the_linter_sees_the_predicted_response(self):
        rows = self.fit['predicted_response']
        channels = dsp_linter.analyze_chain_response(tce.emit_camilladsp_config(self.fit), frequencies_hz=[
            row['freq_hz'] for row in rows])['channels']
        for channel in channels:
            for row, level in zip(rows, channel['magnitude_db'], strict=True):
                self.assertAlmostEqual(row['eq_db'], level, delta=2e-4)

    def test_delay_comes_before_the_limiter(self):
        config = tce.emit_camilladsp_config(self.fit, delay_ms=7.25)
        self.assertEqual(config['pipeline'][0]['names'][-2:], ['alignment_delay', 'safety_limiter'])
        report = tce.lint_config(config)
        self.assertEqual(report['verdict'], 'pass')
        self.assertAlmostEqual(report['channels'][0]['delay_ms'], 7.25)

    def test_overrides_are_checked(self):
        for options in ({'limiter_ceiling_dbfs': 0}, {'limiter_ceiling_dbfs': -12.5}, {'delay_ms': -1},
                        {'delay_ms': 20.5}):
            with self.assertRaises(tce.SafetyViolation) as caught:
                tce.emit_camilladsp_yaml(self.fit, **options)
            self.assertEqual(len(caught.exception.reasons), 1)
        for options in ({'limiter_ceiling_dbfs': NAN}, {'delay_ms': True}):
            self.refused(tce.emit_camilladsp_yaml, self.fit, **options)

    def test_a_changed_fit_is_checked_again(self):
        for name, value, error in (('gain_db', 0.5, tce.SafetyViolation), ('gain_db', -19, tce.TargetCurveEngineError),
                                   ('q', 50, tce.TargetCurveEngineError), ('freq_hz', 5, tce.TargetCurveEngineError),
                                   ('gain_db', NAN, tce.TargetCurveEngineError)):
            with self.subTest(name=name, value=value), self.assertRaises(error):
                fit = copy.deepcopy(self.fit)
                fit['filters'][0][name] = value
                tce.emit_camilladsp_config(fit)

    def test_a_shelf_that_was_put_in_is_checked(self):
        self.fit['filters'][0].update(type='Lowshelf', q=5, gain_db=-12)
        self.fit['filters'] = self.fit['filters'][:1]
        with self.assertRaises(tce.SafetyViolation):
            tce.emit_camilladsp_config(self.fit)

    def test_a_failed_fit_that_claims_filters(self):
        self.fit['verdict'] = 'FAIL'
        with self.assertRaises(tce.SafetyViolation):
            tce.emit_camilladsp_config(self.fit)

    def test_not_a_fit(self):
        for value in (None, {}, [], 'x', {'verdict': 'PASS'}, {**self.fit, 'filters': [{}]}):
            self.refused(tce.emit_camilladsp_config, value)

    def test_a_failed_fit_with_unusable_reasons(self):
        self.fit['verdict'] = 'FAIL'
        for reasons in (None, 5, 'x', [], [None]):
            self.fit['safety']['failures'] = reasons
            with self.subTest(reasons=reasons), self.assertRaises(tce.SafetyViolation) as caught:
                tce.emit_camilladsp_config(self.fit)
            self.assertTrue(all(isinstance(reason, str) for reason in caught.exception.reasons))

    def test_the_curve_name_cannot_add_settings(self):
        for name in ('x\nfilters: {}', 'x\r\u2028a: 1', '', None, 5, ['custom']):
            with self.subTest(name=name):
                self.refused(tce.emit_camilladsp_yaml, {**self.fit, 'target_curve_id': name}, code='unknown_name')
        del self.fit['target_curve_id']
        self.refused(tce.emit_camilladsp_yaml, self.fit, code='unknown_name')

    def test_small_numbers_stay_numbers(self):
        fit = tce.fit_cut_only_peq(SafetyTests.POINTS, delay_ms=1e-5, manual_filters=[
            {'freq_hz': 100, 'gain_db': -1.5e-7, 'q': 1}])
        text = tce.emit_camilladsp_yaml(fit)        # YAML 1.1 reads 1e-05 as a text
        self.assertIn('delay: 1.0e-05\n', text)
        self.assertIn('gain: -1.5e-07\n', text)
        self.assertEqual(read_yaml(text), tce.emit_camilladsp_config(fit))

    def test_the_limiter_is_last_and_every_filter_is_used_once(self):
        for count in (1, 16):
            fit = tce.fit_cut_only_peq(SafetyTests.POINTS, max_filters=16, delay_ms=20, manual_filters=[
                SafetyTests.MANUAL] * count)
            config = read_yaml(tce.emit_camilladsp_yaml(fit))
            step, = config['pipeline']
            self.assertEqual((step['names'], len(step['names'])), (list(config['filters']), count + 2))
            self.assertEqual([name for name, item in config['filters'].items() if item['type'] == 'Limiter'],
                             step['names'][-1:])
            self.assertEqual(tce.lint_config(config)['verdict'], 'pass')

    def test_yaml_quotes_what_is_not_plain(self):
        text = tce.config_to_yaml({'on': 'yes', 'a': 'b: c', 'c': '1', 'd': 1.0, 'e': False, 'f': 1e20, 'g': []})
        self.assertEqual(text.splitlines()[:5], ['"on": "yes"', 'a: "b: c"', 'c: "1"', 'd: 1.0', 'e: false'])
        self.assertNotIn('e+', text)
        self.assertTrue(text.endswith('g: []\n'))

    def test_yaml_ends_with_the_pipeline(self):
        text = tce.emit_camilladsp_yaml(self.fit)
        self.assertTrue(text.isascii())
        self.assertRegex(text, r'names: \[peq_01, .*, safety_limiter\]\n\Z')


def _emit_limiter(self, ceiling):
    fit = tce.fit_cut_only_peq(SafetyTests.POINTS, 'flat_studio', max_filters=2, limiter_ceiling_dbfs=ceiling)
    config = tce.emit_camilladsp_config(fit)
    self.assertEqual(config['filters']['safety_limiter'],
                     {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}})
    self.assertEqual(tce.lint_config(config)['channels'][1]['limiter_ceiling_db'], ceiling)
    self.assertEqual(tce.emit_camilladsp_config(self.fit, limiter_ceiling_dbfs=ceiling)['filters']['safety_limiter'],
                     config['filters']['safety_limiter'])


def _emit_delay(self, delay):
    fit = tce.fit_cut_only_peq(SafetyTests.POINTS, 'flat_studio', max_filters=2, delay_ms=delay)
    config = tce.emit_camilladsp_config(fit)
    self.assertEqual(config['filters']['alignment_delay'],
                     {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms', 'subsample': False}})
    self.assertEqual(tce.lint_config(config)['verdict'], 'pass')
    self.assertEqual(read_yaml(tce.config_to_yaml(config)), config)


def _emit_rate(self, rate):
    config = tce.emit_camilladsp_config(tce.fit_cut_only_peq(SafetyTests.POINTS, max_filters=2, sample_rate_hz=rate))
    self.assertEqual((config['devices']['samplerate'], tce.lint_config(config)['sample_rate_hz']), (rate, rate))


for _value in (-12.0, -6.0, -3.5, -0.1):
    generated(EmitterTests, f'limiter_{slug(_value)}', _emit_limiter, _value)
for _value in (0.05, 1.0, 5.5, 20.0):
    generated(EmitterTests, f'delay_{slug(_value)}', _emit_delay, _value)
for _rate in RATES:
    generated(EmitterTests, f'rate_{_rate}', _emit_rate, _rate)


# ---- JSON ----------------------------------------------------------------------------------------
class JsonTests(Case):
    def test_reads(self):
        self.assertEqual(tce.parse_json(b'\xef\xbb\xbf{"points": [[20, -1.5]]}'), {'points': [[20, -1.5]]})

    def test_depth_limit(self):
        self.assertTrue(tce.parse_json('[' * 32 + ']' * 32))
        self.refused(tce.parse_json, '[' * 33 + ']' * 33, code='too_deep')

    def test_depth_without_recursion(self):
        for text in ('[' * 1000 + ']' * 1000, '{"a":' * 1000 + '1' + '}' * 1000, '[' * 2_000_000, '[{"a":' * 100_000):
            self.refused(tce.parse_json, text, code='too_deep')

    def test_brackets_in_texts_do_not_count(self):
        for text in ('[' * 100, '\\"' + '{' * 100, '\\\\'):
            self.assertEqual(len(tce.parse_json(f'["{text}"]')), 1)

    def test_a_wide_value_is_not_deep(self):
        self.assertEqual(len(tce.parse_json('[' + ','.join(['[]'] * 1000) + ']')), 1000)

    def test_size_limit(self):
        limit = tce.MAX_JSON_BYTES
        self.assertEqual(limit, 2 * 1024 * 1024)
        self.assertEqual(tce.parse_json(' ' * (limit - 1) + '1'), 1)
        self.refused(tce.parse_json, ' ' * limit + '1', code='too_large')
        self.refused(tce.parse_json, '"' + '\u00e9' * (limit // 2) + '"', code='too_large')

    def test_hostile_texts_end_quickly(self):
        for text in ('"' + '\\"' * 900_000, '"' * 2_000_000, '"' + '\\' * 1_999_999):
            self.refused(tce.parse_json, text, code='invalid_json')

    def test_not_json(self):
        for text in ('', '{', '[1,]', "{'a': 1}", '[1] 2', b'\xff\xfe', b'\x80', '\ud800', '1' * 5000):
            with self.subTest(text=text[:10]):
                self.refused(tce.parse_json, text, code='invalid_json')

    def test_not_a_text(self):
        for value in (None, 5, [], {}, bytearray(b'[]')):
            self.refused(tce.parse_json, value, code='invalid_json')

    def test_constants(self):
        for word in ('NaN', 'Infinity', '-Infinity'):
            self.refused(tce.parse_json, f'[[20, {word}]]', code='invalid_number')

    def test_an_overflowing_number_is_refused_as_a_point(self):
        self.refused(tce.fit_cut_only_peq, tce.parse_json('[[20, 80], [500, 1e999], [2000, 80]]'),
                     code='invalid_number')

    def test_repeated_field(self):
        self.refused(tce.parse_json, '{"freq_hz": 1, "freq_hz": 2}', code='invalid_json')


# ---- command line --------------------------------------------------------------------------------
class CommandLineTests(Case):
    PRESET = '--preset', 'drywall_workshop'

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, value, name='input.json'):
        path = self.folder / name
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return str(path)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                status = tce.main(list(args))
            except SystemExit as stop:
                status = stop.code
        return status, out.getvalue(), err.getvalue()

    def good(self, *args):
        status, out, err = self.run_main(*args)
        self.assertEqual((status, err), (0, ''))
        return json.loads(out) if '--json' in args else out

    def bad(self, *args):
        status, out, err = self.run_main(*args)
        self.assertEqual((status, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        return err

    def test_curves(self):
        self.assertEqual(self.good('curves', '--json')['curves'], tce.list_curves())
        text = self.good('curves')
        for name in CURVES:
            self.assertIn(name, text)

    def test_one_curve(self):
        found, = self.good('curves', '--curve', 'bk_room_tilt', '--json')['curves']
        self.assertEqual(found['id'], 'bk_room_tilt')
        self.assertIn('-3.9', self.good('curves', '--curve', 'bk_room_tilt'))
        self.assertIn('curve: must be one of', self.bad('curves', '--curve', 'nope'))

    def test_presets(self):
        self.assertEqual(self.good('presets', '--json')['presets'], tce.list_presets())
        text = self.good('presets')
        for name in PRESETS:
            self.assertIn(name, text)

    def test_one_preset(self):
        found, = self.good('presets', '--preset', 'drywall_workshop', '--json')['presets']
        self.assertEqual(len(found['points']), 72)
        self.assertIn('20000', self.good('presets', '--preset', 'drywall_workshop'))
        self.bad('presets', '--preset', 'nope')

    def test_fit_uses_the_recommended_curve(self):
        self.assertEqual(self.good('fit', *self.PRESET, '--json'),
                         preset_fit('drywall_workshop', 'garage_workshop_clarity'))

    def test_fit_text(self):
        text = self.good('fit', *self.PRESET)
        for part in ('Cut-only fit: PASS', 'garage_workshop_clarity', 'Filters (8, at 48000 Hz)', 'Cancellation nulls',
                     '[PASS] limiter_ceiling_dbfs', 'Read-only'):
            self.assertIn(part, text)

    def test_fit_passes_every_option_on(self):
        fit = self.good('fit', *self.PRESET, '--curve', 'flat_studio', '--max-filters', '3', '--min-gain-db', '-9.5',
                        '--max-gain-db', '-1', '--q-min', '1', '--q-max', '6', '--sample-rate', '96000',
                        '--anchor-mode', 'percentile', '--anchor-percentile', '40', '--limiter-ceiling', '-2',
                        '--sweep-ceiling', '-20', '--identify-ceiling', '-30', '--play-cap-minutes', '60',
                        '--delay-ms', '1.5', '--json')
        self.assertEqual(fit, json.loads(json.dumps(tce.fit_cut_only_peq(
            tce.get_preset('drywall_workshop')['points'], 'flat_studio', max_filters=3, min_gain_db=-9.5,
            max_gain_db=-1, q_min=1, q_max=6, sample_rate_hz=96000, anchor_mode='percentile', anchor_percentile=40,
            limiter_ceiling_dbfs=-2, sweep_ceiling_dbfs=-20, identify_ceiling_dbfs=-30, play_cap_minutes=60,
            delay_ms=1.5))))

    def test_fit_of_a_file(self):
        points = room((63, 8, 4))
        for value in (points, {'points': points}, [{'freq_hz': freq, 'spl_db': level} for freq, level in points]):
            fit = self.good('fit', '--input', self.file(value), '--json')
            self.assertEqual(fit['target_curve_id'], 'harman_2018')
            self.assertEqual(fit['filters'], tce.fit_cut_only_peq(points)['filters'])

    def test_custom_curve(self):
        path = self.file([[20, 3], [20000, -3]])
        self.assertEqual(self.good('fit', *self.PRESET, '--custom-curve', path, '--json')['target_curve_id'], 'custom')
        self.assertIn('target curve custom', self.good('emit-yaml', *self.PRESET, '--custom-curve', path))

    def test_custom_curve_that_is_not_usable(self):
        for value in ([[20, 3]], [[20, 30], [30, 0]], 'NaN', '"flat_studio"', 'null', '{}'):
            self.bad('fit', *self.PRESET, '--custom-curve', self.file(value))

    def test_manual_filters(self):
        item = {'freq_hz': 80, 'gain_db': -5, 'q': 3}
        fit = self.good('fit', *self.PRESET, '--manual-filters', self.file([item]), '--json')
        self.assertEqual([found['freq_hz'] for found in fit['filters']], [80])
        for kind in tce.FILTER_TYPES:
            path = self.file([{**item, 'type': kind, 'gain_db': 1}])
            for command in ('fit', 'emit-yaml'):
                status, out, err = self.run_main(command, *self.PRESET, '--manual-filters', path)
                self.assertEqual((status, err), (1, ''))
                self.assertIn('is a boost', out)
        self.bad('fit', *self.PRESET, '--manual-filters', self.file('null'))

    def test_compare(self):
        report = self.good('compare', *self.PRESET, '--curves', 'flat_studio, harman_2018', '--json')
        self.assertEqual([row['target_curve_id'] for row in report['comparison']], ['flat_studio', 'harman_2018'])
        text = self.good('compare', *self.PRESET, '--max-filters', '2', '--sample-rate', '44100')
        for name in CURVES:
            self.assertIn(name, text)

    def test_compare_refuses(self):
        for curves in ('', 'nope', 'flat_studio,', 'flat_studio,flat_studio'):
            self.bad('compare', *self.PRESET, '--curves', curves)

    def test_emit_yaml(self):
        text = self.good('emit-yaml', *self.PRESET, '--limiter-ceiling', '-3', '--delay-ms', '2.5')
        config = read_yaml(text)
        self.assertEqual(config['filters']['safety_limiter']['parameters']['clip_limit'], -3.0)
        self.assertEqual(config['filters']['alignment_delay']['parameters']['delay'], 2.5)
        self.assertEqual(tce.lint_config(config)['verdict'], 'pass')

    def test_emit_yaml_verified(self):
        self.assertTrue(self.good('emit-yaml', *self.PRESET, '--verify-lint').startswith('# dsp_linter: pass\n'))
        report = self.good('emit-yaml', *self.PRESET, '--verify-lint', '--json')
        self.assertEqual(report['lint'], {'verdict': 'pass', 'safe': True, 'violations': [], 'warnings': []})
        self.assertEqual(read_yaml(report['yaml']), report['config'])

    def test_emit_yaml_without_verification(self):
        self.assertIsNone(self.good('emit-yaml', *self.PRESET, '--json')['lint'])

    def test_emit_yaml_that_the_linter_refuses(self):
        report = {'verdict': 'warn', 'safe': True, 'violations': [], 'warnings': ['Something.']}
        with unittest.mock.patch.object(tce, 'lint_config', return_value=report):
            status, out, _ = self.run_main('emit-yaml', *self.PRESET, '--verify-lint')
        self.assertEqual((status, [line for line in out.splitlines() if line[0] != '#']), (1, []))

    def test_a_refused_configuration_is_only_comments(self):
        status, out, err = self.run_main('emit-yaml', *self.PRESET, '--limiter-ceiling', '0')
        self.assertEqual((status, err), (1, ''))
        self.assertTrue(all(line.startswith('#') for line in out.splitlines()))
        status, out, _ = self.run_main('emit-yaml', *self.PRESET, '--limiter-ceiling', '0', '--json')
        report = json.loads(out)
        self.assertEqual((status, report['verdict'], report['config'], report['yaml']), (1, 'FAIL', None, None))

    def test_wrong_arguments(self):
        for args in ((), ('nope',), ('fit',), ('emit-yaml',), ('compare',), ('fit', '--preset'),
                     ('fit', *self.PRESET, '--x'),
                     ('fit', *self.PRESET, '--input', 'x'), ('fit', *self.PRESET, '--max-filters', '2.5'),
                     ('fit', *self.PRESET, '--max-filters', '17'), ('fit', *self.PRESET, '--sample-rate', '22050'),
                     ('fit', *self.PRESET, '--delay-ms', 'x'), ('fit', *self.PRESET, '--anchor-mode', 'x'),
                     ('fit', *self.PRESET, '--curve', 'flat_studio', '--custom-curve', 'x'),
                     ('fit', *self.PRESET, '--min-gain-db', '-19'), ('fit', *self.PRESET, '--q-max', '13')):
            with self.subTest(args=args):
                self.bad(*args)

    def test_json_error(self):
        status, out, err = self.run_main('fit', '--preset', 'nope', '--json')
        self.assertEqual((status, json.loads(out)['code']), (2, 'unknown_name'))
        self.assertTrue(err.startswith('error: preset:'))

    def test_files_that_are_not_usable(self):
        secret = 'private-folder-name'
        for path in (str(self.folder / secret), str(self.folder), '', 'a\0b', os.devnull):
            with self.subTest(path=path):
                self.assertNotIn(secret, self.bad('fit', '--input', path))
        for text in ('', '[' * 1000 + ']' * 1000, '[[20, 80], [500, NaN], [2000, 80]]', '{"a": 1}',
                     ' ' * (tce.MAX_JSON_BYTES + 1), '[[20, 80], [500, true], [2000, 80]]',
                     '[[20, 80], [500, "80"], [2000, 80]]'):
            with self.subTest(text=text[:20]):
                self.bad('fit', '--input', self.file(text))

    def test_help(self):
        for args in (('--help',), ('fit', '--help'), ('emit-yaml', '-h')):
            self.assertIn('usage:', self.good(*args))


def _json_is_deterministic(self, args):
    one, two = (self.run_main(*args, '--json') for _ in range(2))
    self.assertEqual(one, two)
    self.assertEqual((one[0], one[2]), (0, ''))
    json.loads(one[1], parse_constant=self.fail)


def _cli_fails(self, name, value, command):
    option = f'{FLAGS[name]}={value}'
    status, out, err = self.run_main(command, *self.PRESET, option)
    self.assertEqual((status, err), (1, ''))
    self.assertIn('FAIL', out)
    self.assertIn(name, out)
    status, out, err = self.run_main(command, *self.PRESET, option, '--json')
    self.assertEqual((status, err, json.loads(out)['verdict']), (1, '', 'FAIL'))


def _cli_not_finite(self, name):
    for value in ('nan', 'inf', '-inf', '1e999', 'True', ''):
        self.bad('fit', *self.PRESET, f'{FLAGS[name]}={value}')


for _args in (('curves',), ('presets',), ('fit', *CommandLineTests.PRESET), ('emit-yaml', *CommandLineTests.PRESET),
              ('compare', *CommandLineTests.PRESET, '--curves', 'flat_studio')):
    generated(CommandLineTests, f'{slug(_args[0])}_json_is_deterministic', _json_is_deterministic, _args)
for _name, (_, _bad) in BOUNDS.items():
    generated(CommandLineTests, f'fit_fails_for_{_name}', _cli_fails, _name, _bad[0], 'fit')
    generated(CommandLineTests, f'emit_yaml_fails_for_{_name}', _cli_fails, _name, _bad[-1], 'emit-yaml')
    generated(CommandLineTests, f'{_name}_is_finite', _cli_not_finite, _name)


# ---- a reader that leaves --------------------------------------------------------------------------
class BrokenPipeTests(Case):
    """The exit status is the verdict and stderr stays empty, also if nobody reads the output."""

    def run_closed(self, *args, stderr_too=False):
        read, write = os.pipe()
        os.close(read)                      # no reader from the start, so the outcome does not depend on timing
        try:
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.target_curve_engine', *args], cwd=ROOT,
                                  stdin=subprocess.DEVNULL, stdout=write,
                                  stderr=write if stderr_too else subprocess.PIPE, timeout=60)
        finally:
            os.close(write)
        return done.returncode, done.stderr or b''

    def test_a_reader_that_takes_a_few_lines(self):
        with subprocess.Popen([sys.executable, '-B', '-m', 'garage_audio.target_curve_engine', 'presets', '--json'],
                              cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            for _ in range(5):              # the whole output is larger than a pipe
                process.stdout.readline()
            process.stdout.close()
            self.assertEqual(process.stderr.read(), b'')
            self.assertEqual(process.wait(60), 0)

    def test_streams_closed_from_the_start(self):
        run = [sys.executable, '-B', '-m', 'garage_audio.target_curve_engine']
        for closed, args, status in (('2>&-', ('curves', '--curve', 'nope'), 2), ('2>&-', ('nope',), 2),
                                     ('>&-', ('curves',), 0),
                                     ('>&-', ('fit', *CommandLineTests.PRESET, '--max-gain-db', '3'), 1)):
            with self.subTest(closed=closed, args=args):
                done = subprocess.run(['sh', '-c', f'exec "$@" {closed}', 'sh', *run, *args], cwd=ROOT,
                                      stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (status, b'', b''))

    def test_an_error_with_stderr_closed_too(self):
        for args in (('fit', '--preset', 'nope'), ('fit', '--preset', 'nope', '--json'), ('nope',)):
            self.assertEqual(self.run_closed(*args, stderr_too=True)[0], 2)


_DRYWALL = CommandLineTests.PRESET
for _name, _status, _args in (
        ('pass_text', 0, ('fit', *_DRYWALL)), ('pass_json', 0, ('fit', *_DRYWALL, '--json')),
        ('fail_text', 1, ('fit', *_DRYWALL, '--max-gain-db', '3')),
        ('fail_json', 1, ('fit', *_DRYWALL, '--delay-ms', '21', '--json')),
        ('usage_json', 2, ('fit', '--preset', 'nope', '--json')),
        ('usage_number_json', 2, ('fit', *_DRYWALL, '--delay-ms', 'nan', '--json')),
        ('curves', 0, ('curves',)), ('presets', 0, ('presets', '--json')),
        ('compare', 0, ('compare', *_DRYWALL, '--curves', 'flat_studio')), ('emit_yaml', 0, ('emit-yaml', *_DRYWALL)),
        ('emit_yaml_fail', 1, ('emit-yaml', *_DRYWALL, '--limiter-ceiling', '0')),
        ('help', 0, ('--help',)), ('fit_help', 0, ('fit', '--help'))):
    generated(BrokenPipeTests, f'closed_pipe_{_name}',
              lambda self, args, status: self.assertEqual(self.run_closed(*args), (status, b'')), _args, _status)


# ---- the documentation ---------------------------------------------------------------------------
class DocumentationTests(Case):
    TEXT = DOCUMENT.read_text(encoding='utf-8')
    EXAMPLES = re.findall(r'```sh\npython3 -m garage_audio\.target_curve_engine ([^\n]*); echo "exit \$\?"\n```\n\n'
                          r'```text\n(.*?)```', TEXT, re.S)

    def test_every_output_is_current(self):
        self.assertEqual(len(self.EXAMPLES), self.TEXT.count('echo "exit $?"'))
        self.assertEqual({args.split()[0] for args, _ in self.EXAMPLES},
                         {'curves', 'presets', 'fit', 'compare', 'emit-yaml'})
        with tempfile.TemporaryDirectory() as folder:
            files = dict(re.findall(r'Save this as `([\w.-]+)`:\n\n```json\n(.*?)```', self.TEXT, re.S))
            for name, text in files.items():
                Path(folder, name).write_text(text, encoding='utf-8')
            for args, shown in self.EXAMPLES:
                with self.subTest(args=args):
                    words = [str(Path(folder, word)) if word in files else word for word in args.split()]
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                        status = tce.main(words)
                    self.assertEqual(f'{output.getvalue()}exit {status}\n', shown)

    def test_all_curves_presets_and_options_are_there(self):
        self.assertFalse([name for name in (*CURVES, *PRESETS) if name not in self.TEXT])
        for option in ('--preset', '--input', '--curve', '--custom-curve', '--curves', '--max-filters', '--sample-rate',
                       '--anchor-mode', '--manual-filters', '--verify-lint', '--json',
                       *(option for option, _, _ in tce._FIT_OPTIONS)):
            self.assertIn(f'`{option}', self.TEXT)


# ---- the module ----------------------------------------------------------------------------------
class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        self.assertLessEqual(names, sys.stdlib_module_names)
        local = {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(local, {'dsp_linter'})

    def test_no_host_values(self):
        output = json.dumps([tce.list_curves(), tce.list_presets()])
        for text in (self.TEXT, output, tce.emit_camilladsp_yaml(preset_fit('drywall_workshop', 'flat_studio'))):
            self.assertNotRegex(text, r'\b\d{1,3}(\.\d{1,3}){3}\b|([0-9a-fA-F]{2}:){5}|/home/|hw:')

    def test_line_length(self):
        self.assertLessEqual(max(map(len, self.TEXT.splitlines())), 120)


if __name__ == '__main__':
    unittest.main()
