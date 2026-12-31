"""Tests of garage_audio.house_curve_target_engine. Synthetic: no device, no network, no audio."""
import contextlib
import functools
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import random
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import dsp_linter  # noqa: E402
from garage_audio import house_curve_target_engine as engine  # noqa: E402

_SPEC = importlib.util.spec_from_file_location('hct_yaml_reader', ROOT / 'examples/dsp-linter/lint_dsp_config.py')
YAML = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(YAML)

MODULE = 'garage_audio.house_curve_target_engine'
DOC = ROOT / 'docs/house-curve-target-engine.md'
ENVIRONMENT = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1', 'COLUMNS': '100'}
DENSE = engine.log_grid(20.0, 20000.0, 96)
UNSAFE = tuple(name for name in engine.PRESETS if name.startswith('unsafe_'))
REQUIRED = {'target_family', 'schroeder_hz', 'filters', 'headroom_cost_db', 'pre_eq_rmse_db', 'post_eq_rmse_db',
            'max_filter_gain_db', 'max_combined_magnitude_db', 'overshoot_free', 'safety_notes'}


@functools.lru_cache(maxsize=None)
def preset(name):
    return engine.camilladsp_config(name)


@functools.lru_cache(maxsize=None)
def family(name):
    return engine.camilladsp_config(target=name)


def call(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = engine.main(list(arguments))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def points(level, low=20.0, high=20000.0, per_octave=12):
    return [{'freq_hz': f, 'db': level(f)} for f in engine.log_grid(low, high, per_octave)]


def flat():
    return points(lambda f: 80.0)


def bell(freq, gain, q):
    return points(lambda f: engine.magnitude_db('Peaking', freq, gain, q, [f])[0], per_octave=48)


class Case(unittest.TestCase):
    def refused(self, code, **values):
        with self.assertRaises(engine.HouseCurveError) as caught:
            engine.design(**values)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.message

    def refused_cli(self, *arguments, code=None):
        status, out, err = call(*arguments, '--json')
        self.assertEqual(status, 2, arguments)
        self.assertTrue(err.startswith('error: '), err)
        payload = json.loads(out)
        self.assertEqual(set(payload), {'code', 'message'})
        if code:
            self.assertEqual(payload['code'], code)

    def check_cut_only(self, result):
        report = result['report']
        levels = engine.combined_db(report['filters'], DENSE)
        self.assertTrue(report['filters'])
        self.assertLessEqual(max(levels), 0.01)
        self.assertLessEqual(report['max_combined_magnitude_db'], 0.01)
        self.assertLessEqual(report['max_filter_gain_db'], 0.0)
        self.assertIs(report['overshoot_free'], True)
        for f in report['filters']:
            self.assertLessEqual(f['gain_db'], 0.0)
            alone = engine.magnitude_db(f['type'], f['freq'], f['gain_db'], f['q'], DENSE)
            self.assertLessEqual(max(alone), 1e-9)

    def check_q(self, report):
        for f in report['filters']:
            above = f['freq'] >= report['schroeder_hz']
            self.assertEqual(f['region'], 'above_schroeder' if above else 'below_schroeder')
            limit = 0.7071 if f['type'] != 'Peaking' else 1.2 if above else 8.0
            self.assertLessEqual(f['q'], limit, f)


class SchroederTests(Case):
    def test_formula_for_several_rooms(self):
        for volume, rt60 in ((40.0, 0.4), (90.0, 0.7), (95.0, 1.1), (250.0, 2.5), (2000.0, 5.0), (10.0, 0.1)):
            self.assertAlmostEqual(engine.schroeder_hz(volume, rt60), 2000 * math.sqrt(rt60 / volume), places=9)

    def test_known_value(self):
        self.assertAlmostEqual(engine.schroeder_hz(100.0, 1.0), 200.0)

    def test_report_carries_it(self):
        report = preset('two_car_modal_bass_bk_tilt')['report']
        self.assertAlmostEqual(report['schroeder_hz'], 2000 * math.sqrt(0.7 / 90), places=5)

    def test_larger_room_is_lower_and_livelier_room_is_higher(self):
        self.assertLess(engine.schroeder_hz(200, 0.7), engine.schroeder_hz(100, 0.7))
        self.assertGreater(engine.schroeder_hz(100, 1.4), engine.schroeder_hz(100, 0.7))


class BiquadTests(Case):
    def test_response_matches_the_linter(self):
        freqs = (20.0, 63.0, 105.0, 400.0, 3000.0, 15000.0)
        filters = [{'type': 'Peaking', 'freq': 63.0, 'gain_db': -6.0, 'q': 5.0},
                   {'type': 'Lowshelf', 'freq': 80.0, 'gain_db': -4.0, 'q': 0.6},
                   {'type': 'Highshelf', 'freq': 2000.0, 'gain_db': -7.0, 'q': 0.7071}]
        report = engine.design(filters=filters)
        config, _ = engine.config_of(report)
        response = dsp_linter.analyze_chain_response(config, frequencies_hz=list(freqs))
        self.assertEqual(len(response['channels']), 2)
        for channel in response['channels']:
            for got, wanted in zip(channel['magnitude_db'], engine.combined_db(report['filters'], freqs), strict=True):
                self.assertAlmostEqual(got, wanted, delta=1e-3)

    def test_peaking_reaches_its_gain_at_the_center(self):
        self.assertAlmostEqual(engine.magnitude_db('Peaking', 63.0, -7.5, 4.0, [63.0])[0], -7.5, places=9)

    def test_shelf_is_half_the_gain_at_its_frequency(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.assertAlmostEqual(engine.magnitude_db(kind, 1000.0, -6.0, 0.7071, [1000.0])[0], -3.0, places=6)

    def test_shelf_ends(self):
        low, high = engine.magnitude_db('Highshelf', 500.0, -6.0, 0.7071, [1.0, 23999.0])
        self.assertAlmostEqual(low, 0.0, places=3)
        self.assertAlmostEqual(high, -6.0, places=3)
        low, high = engine.magnitude_db('Lowshelf', 500.0, -6.0, 0.7071, [1.0, 23999.0])
        self.assertAlmostEqual(low, -6.0, places=3)
        self.assertAlmostEqual(high, 0.0, places=3)

    def test_zero_gain_is_transparent(self):
        for kind in engine.FILTER_TYPES:
            self.assertLess(max(map(abs, engine.magnitude_db(kind, 300.0, 0.0, 0.7, DENSE))), 1e-9)

    def test_chain_is_the_sum_of_the_levels(self):
        a = {'type': 'Peaking', 'freq': 50.0, 'gain_db': -5.0, 'q': 3.0}
        b = {'type': 'Highshelf', 'freq': 900.0, 'gain_db': -3.0, 'q': 0.5}
        alone = [engine.magnitude_db(f['type'], f['freq'], f['gain_db'], f['q'], DENSE) for f in (a, b)]
        for total, x, y in zip(engine.combined_db([a, b], DENSE), *alone):
            self.assertAlmostEqual(total, x + y, places=9)

    def test_transfer_function_is_complex(self):
        value = engine.transfer('Peaking', 100.0, -6.0, 2.0, [80.0])[0]
        self.assertIsInstance(value, complex)
        self.assertNotAlmostEqual(value.imag, 0.0)

    def test_unknown_type(self):
        with self.assertRaises(engine.HouseCurveError):
            engine.biquad('Notch', 100.0, -3.0, 1.0)


class ShelfOvershootTests(Case):
    def levels(self, kind, gain, q):
        return engine.magnitude_db(kind, 1000.0, gain, q, DENSE)

    def test_negative_shelf_at_the_limit_does_not_overshoot(self):
        for kind in ('Lowshelf', 'Highshelf'):
            for gain in (-1.0, -3.0, -6.0, -8.0, -12.0):
                levels = self.levels(kind, gain, 0.7071)
                self.assertLessEqual(max(levels), 1e-9, (kind, gain))
                self.assertGreaterEqual(min(levels), gain - 1e-9, (kind, gain))

    def test_negative_shelf_above_the_limit_does_overshoot(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.assertGreater(max(self.levels(kind, -6.0, 1.2)), 0.1, kind)
            self.assertLess(min(self.levels(kind, -6.0, 1.2)), -6.1, kind)

    def test_limit_is_monotonic(self):
        levels = self.levels('Highshelf', -6.0, 0.7071)
        self.assertTrue(all(b <= a + 1e-9 for a, b in zip(levels, levels[1:])))

    def test_verify_catches_an_overshooting_chain(self):
        for bad in ({'type': 'Highshelf', 'freq': 100.0, 'gain_db': -6.0, 'q': 1.0},
                    {'type': 'Peaking', 'freq': 100.0, 'gain_db': 0.5, 'q': 1.0},
                    {'type': 'Peaking', 'freq': 1000.0, 'gain_db': -3.0, 'q': 4.0}):
            with self.assertRaises(engine.HouseCurveError) as caught:
                engine._verify([bad], 200.0)
            self.assertEqual(caught.exception.code, 'safety_violation')


class TargetTests(Case):
    def test_highest_point_is_zero(self):
        for name in engine.TARGETS:
            levels = engine.target_db(name, DENSE)
            self.assertLessEqual(max(levels), 1e-9, name)
            self.assertGreater(max(levels), -0.1, name)

    def test_harman_rise(self):
        for name, rise in (('harman_6db', 6.0), ('harman_8db', 8.0)):
            low, mid = engine.target_db(name, (20.0, 1000.0))
            self.assertAlmostEqual(low - mid, rise, delta=0.1)

    def test_harman_rolls_off_gently(self):
        mid, top = engine.target_db('harman_6db', (2000.0, 16000.0))
        self.assertAlmostEqual(mid - top, 1.5, delta=0.1)

    def test_bk_tilt(self):
        levels = engine.target_db('bk_tilt', (20.0, 100.0, 200.0, 1600.0, 16000.0, 20000.0))
        for got, wanted in zip(levels, (0.0, 0.0, -0.8, -3.2, -0.8 * math.log2(160), -0.8 * math.log2(160))):
            self.assertAlmostEqual(got, wanted, places=9)

    def test_toole_slope(self):
        a, b = engine.target_db('toole_in_room', (500.0, 1000.0))
        self.assertAlmostEqual(a - b, 0.5)

    def test_workshop_only_changes_the_treble(self):
        low, corner, top = engine.target_db('garage_workshop_warm', (50.0, 2000.0, 8000.0))
        self.assertEqual((low, corner), (0.0, 0.0))
        self.assertAlmostEqual(top, -3.0)

    def test_late_night_only_changes_the_bass(self):
        low, corner, high = engine.target_db('late_night_bass_tamed', (25.0, 80.0, 500.0))
        self.assertLess(low, -5.0)
        self.assertGreater(corner, -2.0)
        self.assertAlmostEqual(high, 0.0, delta=0.01)

    def test_unknown_family(self):
        with self.assertRaises(engine.HouseCurveError):
            engine.target_db('louder', (100.0,))


class SafePresetTests(Case):
    def check(self, name):
        result = preset(name)
        report = result['report']
        self.check_cut_only(result)
        self.check_q(report)
        self.assertLess(report['post_eq_rmse_db'], report['pre_eq_rmse_db'])
        self.assertGreaterEqual(report['headroom_cost_db'], 0.0)
        self.assertLessEqual(REQUIRED, set(report))

    def test_bright_concrete_garage(self):
        self.check('bright_concrete_garage_harman_6db')

    def test_two_car_modal_bass(self):
        self.check('two_car_modal_bass_bk_tilt')

    def test_workshop_fatigue_tamer(self):
        self.check('workshop_fatigue_tamer')

    def test_late_night(self):
        self.check('late_night_suburban_tamed')

    def test_every_safe_preset_is_covered(self):
        self.assertEqual(set(engine.SAFE_PRESETS), {
            'bright_concrete_garage_harman_6db', 'two_car_modal_bass_bk_tilt', 'workshop_fatigue_tamer',
            'late_night_suburban_tamed'})

    def test_error_drops_by_a_third_or_more(self):
        for name in engine.SAFE_PRESETS:
            report = preset(name)['report']
            self.assertLess(report['post_eq_rmse_db'], 0.67 * report['pre_eq_rmse_db'], name)

    def test_modal_preset_uses_narrow_cuts_below_schroeder(self):
        filters = preset('two_car_modal_bass_bk_tilt')['report']['filters']
        self.assertGreaterEqual(sum(f['q'] > 1.2 and f['region'] == 'below_schroeder' for f in filters), 2)

    def test_values_replace_the_preset(self):
        report = engine.design('workshop_fatigue_tamer', target='bk_tilt', room_volume_m3=100.0, rt60_s=1.0)
        self.assertEqual((report['target_family'], report['schroeder_hz']), ('bk_tilt', 200.0))

    def test_deterministic(self):
        self.assertEqual(engine.design('late_night_suburban_tamed'), preset('late_night_suburban_tamed')['report'])


class FamilyTests(Case):
    def check(self, name):
        self.check_cut_only(family(name))
        report = family(name)['report']
        self.check_q(report)
        self.assertLess(report['post_eq_rmse_db'], report['pre_eq_rmse_db'])

    def test_harman_6db(self):
        self.check('harman_6db')

    def test_harman_8db(self):
        self.check('harman_8db')

    def test_bk_tilt(self):
        self.check('bk_tilt')

    def test_toole_in_room(self):
        self.check('toole_in_room')

    def test_garage_workshop_warm(self):
        self.check('garage_workshop_warm')

    def test_late_night_bass_tamed(self):
        self.check('late_night_bass_tamed')

    def test_every_family_is_covered(self):
        self.assertEqual(set(engine.TARGETS), {'harman_6db', 'harman_8db', 'bk_tilt', 'toole_in_room',
                                               'garage_workshop_warm', 'late_night_bass_tamed'})


class HeadroomTests(Case):
    def test_harman_in_a_flat_room(self):
        for name, rise in (('harman_6db', 6.0), ('harman_8db', 8.0)):
            report = engine.design(target=name, measurement=flat())
            self.assertAlmostEqual(report['headroom_cost_db'], rise, delta=0.5)
            self.assertLess(report['post_eq_rmse_db'], 0.3)

    def test_harman_in_the_default_room(self):
        for name, rise in (('harman_6db', 6.0), ('harman_8db', 8.0)):
            self.assertAlmostEqual(family(name)['report']['headroom_cost_db'], rise, delta=1.5)

    def test_harman_preset(self):
        report = preset('bright_concrete_garage_harman_6db')['report']
        self.assertAlmostEqual(report['headroom_cost_db'], 6.0, delta=1.0)
        self.assertEqual(report['target_bass_rise_db'], 6.0)

    def test_a_shelf_costs_its_depth(self):
        shelf = {'type': 'Highshelf', 'freq': 40.0, 'gain_db': -6.0, 'q': 0.7071}
        self.assertAlmostEqual(engine.headroom_cost_db([shelf]), 6.0, delta=0.01)

    def test_nothing_costs_nothing(self):
        self.assertEqual(engine.headroom_cost_db([]), 0.0)

    def test_a_bass_cut_costs_almost_nothing(self):
        shelf = {'type': 'Lowshelf', 'freq': 50.0, 'gain_db': -6.0, 'q': 0.7071}
        self.assertLess(engine.headroom_cost_db([shelf]), 0.01)


class MeasurementTests(Case):
    def test_level_does_not_matter(self):
        quiet = engine.design(measurement=bell(50.0, 8.0, 5.0))
        loud = engine.design(measurement=[{**p, 'db': p['db'] + 90} for p in bell(50.0, 8.0, 5.0)])
        self.assertEqual(quiet['filters'], loud['filters'])
        self.assertAlmostEqual(quiet['pre_eq_rmse_db'], loud['pre_eq_rmse_db'], places=3)

    def test_hump_is_cut_where_it_is(self):
        report = engine.design(target='garage_workshop_warm', measurement=bell(60.0, 8.0, 5.0), f3_hz=30.0)
        cut = min(report['filters'], key=lambda f: abs(f['freq'] - 60) + (f['type'] != 'Peaking') * 1000)
        self.assertAlmostEqual(cut['freq'], 60.0, delta=2.0)
        self.assertAlmostEqual(cut['gain_db'], -8.0, delta=1.5)
        self.assertAlmostEqual(cut['q'], 5.0, delta=1.0)

    def test_null_gets_no_filter_and_is_reported(self):
        report = engine.design(target='toole_in_room', measurement=bell(70.0, -14.0, 5.0), f3_hz=30.0)
        self.assertFalse([f for f in report['filters'] if f['type'] == 'Peaking' and f['q'] > 1.2])
        self.assertAlmostEqual(report['nulls_not_boosted_hz'][0], 70.0, delta=2.0)
        self.assertIn('not boosted', ' '.join(report['safety_notes']))

    def test_null_does_not_lower_everything_else(self):
        deep = engine.design(target='late_night_bass_tamed', measurement=bell(70.0, -14.0, 5.0), f3_hz=30.0)
        self.assertLess(deep['headroom_cost_db'], 0.5)

    def test_hump_above_schroeder_gets_no_narrow_cut(self):
        report = engine.design(measurement=bell(900.0, 8.0, 6.0))
        self.check_q(report)
        self.assertFalse([f for f in report['filters'] if f['freq'] > 300 and f['q'] > 1.2])

    def test_no_narrow_cut_above_500_hz_in_a_tiny_live_room(self):
        report = engine.design(measurement=bell(800.0, 8.0, 6.0), room_volume_m3=20.0, rt60_s=5.0)
        self.assertEqual(report['schroeder_hz'], 1000.0)
        self.assertFalse([f for f in report['filters'] if f['freq'] > 500 and f['q'] > 1.2])

    def test_already_on_target(self):
        on_target = points(lambda f: engine.target_db('bk_tilt', [f])[0], per_octave=48)
        report = engine.design(target='bk_tilt', measurement=on_target)
        self.assertEqual(report['filters'], [])
        self.assertEqual((report['max_filter_gain_db'], report['headroom_cost_db']), (0.0, 0.0))
        result = engine.camilladsp_config(target='bk_tilt', measurement=on_target)
        self.assertEqual(list(result['config']['filters']), ['output_limiter'])

    def test_random_rooms_never_get_worse_or_overshoot(self):
        rng = random.Random(7)
        for _ in range(12):
            level = {f: rng.uniform(-9, 9) for f in engine.log_grid(20.0, 20000.0, 4)}
            measured = [{'freq_hz': f, 'db': v} for f, v in level.items()]
            result = engine.camilladsp_config(target=rng.choice(list(engine.TARGETS)), measurement=measured,
                                              room_volume_m3=rng.uniform(10, 300), rt60_s=rng.uniform(0.2, 3),
                                              f3_hz=rng.uniform(15, 200))
            self.assertLessEqual(result['report']['post_eq_rmse_db'], result['report']['pre_eq_rmse_db'])
            self.assertLessEqual(max(engine.combined_db(result['report']['filters'], DENSE)), 0.01)
            self.check_q(result['report'])

    def test_interpolation_is_logarithmic(self):
        self.assertAlmostEqual(engine._interpolate([100.0, 400.0], [0.0, 6.0], [200.0])[0], 3.0)
        self.assertEqual(engine._interpolate([100.0, 400.0], [1.0, 6.0], [50.0, 400.0, 900.0]), [1.0, 6.0, 6.0])

    def test_rmse_ignores_an_offset(self):
        self.assertAlmostEqual(engine.rmse_db([5.0, 5.0, 5.0]), 0.0)
        self.assertAlmostEqual(engine.rmse_db([4.0, 6.0]), 1.0)

    def test_evaluation_band(self):
        self.assertEqual(engine.design(f3_hz=20.0)['evaluation_band_hz'], [30.0, 16000.0])
        self.assertEqual(engine.design(f3_hz=55.0)['evaluation_band_hz'], [55.0, 16000.0])

    def test_malformed(self):
        good = flat()
        for bad in ([], 'text', {}, good[:3], good[::-1], [*good, good[-1]], [[20, 0]] * 9,
                    [{**p, 'extra': 1} for p in good], [{'freq_hz': p['freq_hz']} for p in good],
                    [{**good[0], 'db': math.nan}, *good[1:]], [{**good[0], 'db': '3'}, *good[1:]],
                    [{**good[0], 'freq_hz': 0}, *good[1:]], [{**good[0], 'db': True}, *good[1:]]):
            with self.subTest(str(bad)[:50]):
                self.refused('invalid_measurement', measurement=bad)

    def test_has_to_cover_the_band(self):
        self.refused('invalid_measurement', measurement=points(lambda f: 0.0, low=100.0))
        self.refused('invalid_measurement', measurement=points(lambda f: 0.0, high=8000.0))


class RefusalTests(Case):
    def test_unsafe_presets(self):
        self.assertEqual(UNSAFE, ('unsafe_positive_bass_boost', 'unsafe_shelf_q_overshoot'))
        self.refused_cli('--preset', 'unsafe_positive_bass_boost', code='boost_refused')
        self.refused_cli('--preset', 'unsafe_shelf_q_overshoot', code='shelf_q_refused')

    def test_unsafe_presets_give_no_yaml(self):
        for name in UNSAFE:
            status, out, err = call('--preset', name, '--emit-yaml')
            self.assertEqual((status, out), (2, ''))
            self.assertIn('Refused', err)

    def test_allow_boost(self):
        self.refused('boost_refused', allow_boost=True)
        self.refused('invalid_argument', allow_boost='yes')
        self.refused_cli('--allow-boost', code='boost_refused')

    def test_positive_gain(self):
        for gain in ('6', '0.01', 'inf'):
            self.refused_cli('--filter', f'lowshelf:80:{gain}:0.7', code='boost_refused')
        self.refused('boost_refused', filters=[{'type': 'Peaking', 'freq': 50, 'gain_db': 10 ** 400, 'q': 1}])

    def test_shelf_q(self):
        self.refused_cli('--shelf-q', '0.71', code='shelf_q_refused')
        self.refused_cli('--filter', 'highshelf:3000:-3:0.8', code='shelf_q_refused')
        for value in ('0', '-1', 'nan'):
            self.refused_cli('--shelf-q', value)

    def test_shelf_q_at_the_limit_is_accepted(self):
        self.assertEqual(call('--shelf-q', '0.7071', '--filter', 'highshelf:3000:-3:0.7071')[0], 0)

    def test_peaking_q(self):
        self.refused_cli('--filter', 'peaking:60:-3:8.1', code='unsafe_filter')
        self.refused_cli('--filter', 'peaking:1000:-3:1.3', code='unsafe_filter')
        self.assertEqual(call('--filter', 'peaking:60:-3:8')[0], 0)

    def test_limiter_too_low(self):
        self.refused_cli('--limiter-dbfs', '-12.1', code='unsafe_limiter')

    def test_limiter_too_high(self):
        for value in ('-0.05', '0', '3', 'nan'):
            self.refused_cli('--limiter-dbfs', value, code='unsafe_limiter')

    def test_limiter_bounds_are_accepted(self):
        for value in (-12.0, -0.1):
            config = engine.camilladsp_config(limiter_dbfs=value)['config']
            self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], value)

    def test_room_volume(self):
        for value in ('0', '-90', 'nan', 'inf', '5', '1e9'):
            self.refused_cli('--room-volume-m3', value)

    def test_rt60(self):
        for value in ('0', '-1', 'nan', 'inf', '0.01', '60'):
            self.refused_cli('--rt60-s', value)

    def test_f3(self):
        for value in ('0', '-40', 'nan', 'inf', '5', '1000'):
            self.refused_cli('--f3-hz', value)

    def test_values_of_the_wrong_type(self):
        for name in ('room_volume_m3', 'rt60_s', 'f3_hz', 'limiter_dbfs', 'shelf_q'):
            for value in (True, '1', None, [1]):
                with self.subTest(name=name, value=value), self.assertRaises(engine.HouseCurveError):
                    engine.design(**{name: value})

    def test_unknown_names(self):
        self.refused_cli('--preset', 'nothing', code='unknown_preset')
        self.refused_cli('--target', 'nothing', code='unknown_target')
        self.refused('invalid_argument', nonsense=1)
        self.refused('invalid_argument', synthetic_room=())

    def test_malformed_filters(self):
        good = {'type': 'Peaking', 'freq': 60.0, 'gain_db': -3.0, 'q': 2.0}
        for bad in ('text', [good] * 9, [1], [{**good, 'type': 'Notch'}], [{**good, 'type': ['Peaking']}],
                    [{**good, 'freq': 5.0}], [{**good, 'gain_db': -13.0}], [{**good, 'gain_db': math.nan}],
                    [{**good, 'gain': 3.0}]):
            with self.subTest(str(bad)[:60]):
                self.refused('invalid_argument', filters=bad)

    def test_wrong_arguments(self):
        for arguments in (('--nonsense',), ('--f3-hz', 'low'), ('--filter', 'peaking:60:-3'),
                          ('--filter', 'notch:60:-3:1'), ('--filter', 'peaking')):
            status, out, err = call(*arguments)
            self.assertEqual((status, out), (2, ''), arguments)
            self.assertTrue(err.startswith('error: '))


class UserFilterTests(Case):
    def test_kept_as_given(self):
        mine = {'type': 'Peaking', 'freq': 55.0, 'gain_db': -4.0, 'q': 3.0}
        report = engine.design(filters=[mine])
        found = [f for f in report['filters'] if f['source'] == 'user']
        self.assertEqual([{key: f[key] for key in mine} for f in found], [mine])

    def test_a_bad_idea_is_pointed_out(self):
        report = engine.design(target='late_night_bass_tamed', measurement=flat(),
                               filters=[{'type': 'Peaking', 'freq': 1000.0, 'gain_db': -12.0, 'q': 1.2}])
        self.assertGreater(report['post_eq_rmse_db'], report['pre_eq_rmse_db'])
        self.assertIn('away from the target', report['safety_notes'][-1])

    def test_lower_shelf_q_is_respected(self):
        report = engine.design(shelf_q=0.4)
        self.assertTrue(all(f['q'] <= 0.4 for f in report['filters'] if f['type'] != 'Peaking'))


class ConfigurationTests(Case):
    def check_lint(self, result):
        config = YAML.parse_yaml(result['yaml'])
        self.assertEqual(config, result['config'])
        report = dsp_linter.lint_dsp_config(config, speaker_mode='stereo')
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_every_safe_preset_passes_the_linter(self):
        for name in engine.SAFE_PRESETS:
            with self.subTest(name):
                self.check_lint(preset(name))

    def test_every_family_passes_the_linter(self):
        for name in engine.TARGETS:
            with self.subTest(name):
                self.check_lint(family(name))

    def test_limiter_is_last_on_both_outputs(self):
        for name in engine.SAFE_PRESETS:
            step, = preset(name)['config']['pipeline']
            self.assertEqual((step['channels'], step['names'][-1]), ([0, 1], 'output_limiter'))
            self.assertEqual(set(step['names']), set(preset(name)['config']['filters']))

    def test_filters_are_those_of_the_report(self):
        result = preset('two_car_modal_bass_bk_tilt')
        written = [item['parameters'] for item in result['config']['filters'].values() if item['type'] == 'Biquad']
        self.assertEqual(written, [{'type': f['type'], 'freq': f['freq'], 'q': f['q'], 'gain': f['gain_db']}
                                   for f in result['report']['filters']])

    def test_device_names_are_placeholders(self):
        text = preset('workshop_fatigue_tamer')['yaml']
        self.assertEqual(re.findall(r'device: "(.*)"', text), ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])


class CommandLineTests(Case):
    def test_json(self):
        for name in engine.SAFE_PRESETS:
            status, out, err = call('--preset', name, '--json')
            report = json.loads(out, parse_constant=self.fail)
            self.assertEqual((status, err), (0, ''))
            self.assertLessEqual(REQUIRED, set(report))
            self.assertLessEqual({'type', 'freq', 'gain_db', 'q', 'region'}, set(report['filters'][0]))

    def test_emit_yaml(self):
        status, out, _ = call('--preset', 'late_night_suburban_tamed', '--emit-yaml')
        self.assertEqual((status, out), (0, preset('late_night_suburban_tamed')['yaml'] + '\n'))

    def test_emit_yaml_in_json(self):
        status, out, _ = call('--preset', 'late_night_suburban_tamed', '--emit-yaml', '--json')
        self.assertEqual((status, json.loads(out)['yaml']), (0, preset('late_night_suburban_tamed')['yaml']))

    def test_text(self):
        status, out, _ = call('--preset', 'workshop_fatigue_tamer')
        self.assertEqual(status, 0)
        for part in ('Schroeder frequency: 244.9 Hz', 'Headroom cost', 'no overshoot', 'Filters:'):
            self.assertIn(part, out)

    def test_list_presets(self):
        status, out, _ = call('--list-presets')
        self.assertEqual(status, 0)
        for name in (*engine.PRESETS, *engine.TARGETS):
            self.assertIn(name, out)
        listed = json.loads(call('--list-presets', '--json')[1])
        self.assertEqual((set(listed['presets']), set(listed['targets'])), (set(engine.PRESETS), set(engine.TARGETS)))

    def test_options(self):
        status, out, _ = call('--target', 'bk_tilt', '--room-volume-m3', '100', '--rt60-s', '1', '--f3-hz', '50',
                              '--limiter-dbfs', '-3', '--json')
        report = json.loads(out)
        self.assertEqual(status, 0)
        self.assertEqual([report[key] for key in ('target_family', 'schroeder_hz', 'f3_hz', 'limiter_dbfs')],
                         ['bk_tilt', 200.0, 50.0, -3.0])

    def test_measurement_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'seat.json')
            path.write_text(json.dumps(flat()))
            status, out, _ = call('--measurement', str(path), '--json')
            self.assertEqual((status, json.loads(out)['response_source']), (0, 'measurement'))
            for text in ('null', '{}', '[1', '[]'):
                path.write_text(text)
                self.refused_cli('--measurement', str(path))
            self.refused_cli('--measurement', str(Path(directory, 'missing.json')), code='file_unreadable')

    def test_process_exit_status(self):
        for name, status in (('workshop_fatigue_tamer', 0), ('unsafe_shelf_q_overshoot', 2)):
            done = subprocess.run([sys.executable, '-m', MODULE, '--preset', name], cwd=ROOT, env=ENVIRONMENT,
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, status, done.stderr)

    def test_help(self):
        status, out, _ = call('--help')
        self.assertEqual(status, 0)
        self.assertIn('--emit-yaml', out)


class DocumentationTests(Case):
    def test_every_console_block(self):
        blocks = re.findall(r'^```console\n(.*?)^```$', DOC.read_text(), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 4)
        for block in blocks:
            command, _, expected = block.partition('\n')
            with self.subTest(command):
                self.assertTrue(command.startswith(f'$ python3 -m {MODULE}'), command)
                _, out, err = call(*shlex.split(command)[4:])
                self.assertEqual(out + err, expected)

    def test_tables_name_everything(self):
        text = DOC.read_text()
        for name in (*engine.PRESETS, *engine.TARGETS):
            self.assertIn(f'`{name}`', text)


if __name__ == '__main__':
    unittest.main()
