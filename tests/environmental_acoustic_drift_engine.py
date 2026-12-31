#!/usr/bin/env python3
"""Air, notch, delay and door drift, safety refusals and configurations. Synthetic, no network or device."""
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import environment_advisor  # noqa: E402
from garage_audio import environmental_acoustic_drift_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.environmental_acoustic_drift_engine'
GUIDE = ROOT / 'docs/environmental-acoustic-drift-engine.md'
NOTCH = {'freq_hz': 50.0, 'q': 6.0, 'gain_db': -8.0}
BASE = {'live_temp_c': 20.0, 'live_rh_pct': 50.0, 'notches': [NOTCH]}
UNSAFE = ('unsafe_boost_eq', 'unsafe_negative_delay', 'unsafe_limiter')


def run(*args):
    """(exit code, stdout, stderr) of the command line, in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def module(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


class Case(unittest.TestCase):
    def analyze(self, **changes):
        return engine.analyze({**BASE, **changes})

    def refused(self, code=None, **changes):
        with self.assertRaises(engine.EnvironmentalDriftError) as caught:
            engine.full_report({**BASE, **changes})
        self.assertIsInstance(caught.exception, ValueError)
        if code:
            self.assertEqual(caught.exception.code, code)
        return caught.exception.message

    def codes(self, report):
        return {item['code'] for item in report['warnings']}


class SpeedOfSound(Case):
    def test_freezing(self):
        self.assertAlmostEqual(engine.speed_of_sound(0.0, 15.0), 331.3, delta=0.1)

    def test_room_temperature(self):
        self.assertAlmostEqual(engine.speed_of_sound(20.0, 15.0), 343.2, delta=0.3)
        self.assertAlmostEqual(engine.speed_of_sound(20.0, 50.0), 343.85, delta=0.05)

    def test_formula(self):
        vapour = environment_advisor._vapour_percent(30.0, 60.0, 101.325)
        self.assertAlmostEqual(engine.speed_of_sound(30.0, 60.0),
                               331.3 * math.sqrt(1 + 30 / 273.15) * (1 + 0.0016 * vapour))

    def test_agrees_with_the_environment_advisor(self):
        for temp, humidity in ((-10.0, 80.0), (20.0, 50.0), (45.0, 95.0)):
            self.assertAlmostEqual(engine.speed_of_sound(temp, humidity),
                                   environment_advisor._air(temp, humidity, 101.325)['speed'])

    def test_rises_with_temperature(self):
        speeds = [engine.speed_of_sound(temp) for temp in range(-10, 46, 5)]
        self.assertEqual(speeds, sorted(set(speeds)))

    def test_rises_with_humidity(self):
        self.assertGreater(engine.speed_of_sound(35.0, 90.0), engine.speed_of_sound(35.0, 20.0))

    def test_lower_pressure_raises_the_vapour_share(self):
        self.assertGreater(engine.speed_of_sound(30.0, 60.0, 80.0), engine.speed_of_sound(30.0, 60.0, 101.325))

    def test_shift_is_zero_for_the_same_air(self):
        self.assertEqual(self.analyze()['speed_of_sound_shift_pct'], 0.0)

    def test_shift_against_calibration(self):
        report = self.analyze(live_temp_c=-10.0)
        expected = (engine.speed_of_sound(-10.0) / engine.speed_of_sound(20.0) - 1) * 100
        self.assertAlmostEqual(report['speed_of_sound_shift_pct'], expected, places=3)
        self.assertLess(expected, -5.0)

    def test_calibration_is_an_input(self):
        report = self.analyze(cal_temp_c=5.0, cal_rh_pct=70.0)
        self.assertEqual(report['calibration']['speed_of_sound_mps'], round(engine.speed_of_sound(5.0, 70.0), 3))
        self.assertGreater(report['speed_of_sound_shift_pct'], 0.0)

    def test_calibration_defaults(self):
        state = self.analyze(live_temp_c=0.0)['calibration']
        self.assertEqual((state['temp_c'], state['rh_pct'], state['pressure_kpa'], state['door']),
                         (20.0, 50.0, 101.325, 'closed'))


class Absorption(Case):
    def test_iso_table_value(self):
        # ISO 9613-1, table 1: 20 C, 50% RH; the table uses exact midband frequencies, so 1 kHz is the clean one.
        self.assertAlmostEqual(engine.air_absorption_db_per_m(1000.0, 20.0, 50.0), 4.66e-3, delta=0.05e-3)

    def test_positive_everywhere(self):
        for temp in (-10.0, 20.0, 45.0):
            for humidity in (15.0, 95.0):
                for band in engine.BANDS_HZ:
                    self.assertGreater(engine.air_absorption_db_per_m(band, temp, humidity), 0.0)

    def test_rises_with_frequency(self):
        for temp in (-10.0, 20.0, 45.0):
            values = [engine.air_absorption_db_per_m(band, temp, 50.0) for band in engine.BANDS_HZ]
            self.assertEqual(values, sorted(values))

    def test_bands(self):
        rows = self.analyze()['air_absorption']['bands']
        self.assertEqual([row['freq_hz'] for row in rows], [125, 250, 500, 1000, 2000, 4000, 8000, 16000, 20000])

    def test_delta_is_live_minus_calibration_at_the_distance(self):
        report = self.analyze(live_temp_c=0.0, listening_distance_m=5.0)['air_absorption']
        for row in report['bands']:
            expected = 5 * (engine.air_absorption_db_per_m(row['freq_hz'], 0.0)
                            - engine.air_absorption_db_per_m(row['freq_hz'], 20.0))
            self.assertAlmostEqual(row['delta_db'], expected, places=4)

    def test_delta_grows_with_distance(self):
        near, far = (self.analyze(live_temp_c=0.0, listening_distance_m=d)['air_absorption']['bands'][-1]['delta_db']
                     for d in (2.0, 8.0))
        self.assertAlmostEqual(far / near, 4.0, places=2)

    def test_no_delta_for_the_same_air(self):
        self.assertEqual({row['delta_db'] for row in self.analyze()['air_absorption']['bands']}, {0.0})

    def test_frequency_is_checked(self):
        with self.assertRaises(engine.EnvironmentalDriftError):
            engine.air_absorption_db_per_m(float('nan'), 20.0)


class Notches(Case):
    def row(self, **changes):
        return self.analyze(**changes)['notches'][0]

    def test_follows_the_speed_of_sound(self):
        ratio = engine.speed_of_sound(40.0) / engine.speed_of_sound(20.0)
        row = self.row(live_temp_c=40.0)
        self.assertAlmostEqual(row['freq_live_hz'], 50 * ratio, places=2)
        self.assertAlmostEqual(row['shift_hz'], 50 * (ratio - 1), places=3)

    def test_cold_lowers_it(self):
        self.assertLess(self.row(live_temp_c=-10.0)['freq_live_hz'], 50.0)

    def test_bandwidth_of_the_calibrated_filter(self):
        self.assertAlmostEqual(self.row(live_temp_c=0.0)['bandwidth_hz'], 50 / 6, places=3)

    def test_off_peak_on_both_sides_of_half_the_bandwidth(self):
        # Q 10 at 100 Hz: half the bandwidth is 5 Hz.
        notch = {'freq_hz': 100.0, 'q': 10.0, 'gain_db': -6.0, 'axis': 'length'}
        for ratio, drifted in ((1.049, False), (1.051, True), (0.951, False), (0.949, True)):
            with self.subTest(ratio=ratio):
                self.assertIs(engine.retarget_notch(notch, ratio)['off_peak'], drifted)

    def test_off_peak_warning(self):
        narrow = [{**NOTCH, 'q': 15.0}]
        self.assertIn('notch_off_peak', self.codes(self.analyze(live_temp_c=-10.0, notches=narrow)))
        self.assertNotIn('notch_off_peak', self.codes(self.analyze(notches=narrow)))

    def test_axial_modes(self):
        modes = {(axis, order): freq for axis, order, freq in engine.axial_modes([6.0, 5.0, 2.5], 344.0)}
        self.assertAlmostEqual(modes['length', 1], 344 / 12)
        self.assertAlmostEqual(modes['height', 2], 344 / 2.5)
        self.assertEqual(len(modes), 6)

    def test_very_low_modes_are_left_out(self):
        self.assertNotIn(('length', 1), [mode[:2] for mode in engine.axial_modes([20.0, 5.0, 2.5], 344.0)])

    def test_room_dimensions_use_the_calibration_speed(self):
        report = engine.analyze({'live_temp_c': 0.0, 'live_rh_pct': 50.0, 'room_m': [6, 5.5, 2.6]})
        self.assertEqual(report['notches'][0]['freq_cal_hz'], round(engine.speed_of_sound(20.0) / 12, 2))
        self.assertEqual(report['notches'][0]['freq_live_hz'], round(engine.speed_of_sound(0.0) / 12, 2))

    def test_config_uses_the_live_frequency(self):
        report = engine.full_report({**BASE, 'live_temp_c': 0.0})
        self.assertEqual(report['dsp']['config']['filters']['mode_1']['parameters']['freq'],
                         report['notches'][0]['freq_live_hz'])


class Door(Case):
    def gain(self, **changes):
        return self.analyze(**changes)['notches'][0]['gain_live_db']

    def test_scales(self):
        self.assertEqual([self.gain(live_door=door) for door in ('closed', 'half_open', 'open')], [-8.0, -6.0, -4.0])

    def test_only_the_length_is_relaxed(self):
        self.assertEqual(self.gain(live_door='open', notches=[{**NOTCH, 'axis': 'width'}]), -8.0)

    def test_broad_cuts_are_not_relaxed(self):
        self.assertEqual(self.gain(live_door='open', notches=[{**NOTCH, 'q': 1.0}]), -8.0)

    def test_relative_to_the_door_at_calibration(self):
        self.assertEqual(self.gain(cal_door='open', live_door='open'), -8.0)
        self.assertEqual(self.gain(cal_door='open', live_door='closed'), -8.0)
        self.assertAlmostEqual(self.gain(cal_door='half_open', live_door='open'), -5.33)

    def test_never_a_boost_and_never_deeper(self):
        for door in engine.DOOR_GAIN_SCALE:
            for cal_door in engine.DOOR_GAIN_SCALE:
                for gain in (0.0, -0.001, -3.0, -24.0):
                    live = self.gain(live_door=door, cal_door=cal_door, notches=[{**NOTCH, 'gain_db': gain}])
                    self.assertLessEqual(live, 0.0)
                    self.assertGreaterEqual(live, round(gain, 2))

    def test_warning_when_the_door_changed(self):
        self.assertIn('door_changed', self.codes(self.analyze(live_door='half_open')))
        self.assertNotIn('door_changed', self.codes(self.analyze(live_door='open', cal_door='open')))


class Delay(Case):
    def alignment(self, **changes):
        return self.analyze(**changes)['alignment']

    def test_formula(self):
        item = self.alignment(live_temp_c=0.0, sub_distance_m=5.0, main_distance_m=2.0, calibrated_delay_ms=8.0)
        expected = 3 * (1 / engine.speed_of_sound(0.0) - 1 / engine.speed_of_sound(20.0)) * 1000
        self.assertAlmostEqual(item['delta_delay_ms'], expected, places=4)
        self.assertAlmostEqual(item['delay_ms'], 8 + expected, places=4)
        self.assertFalse(item['clamped'])

    def test_sign(self):
        self.assertGreater(self.alignment(live_temp_c=0.0, path_diff_m=3.0)['delta_delay_ms'], 0.0)
        self.assertLess(self.alignment(live_temp_c=40.0, path_diff_m=3.0)['delta_delay_ms'], 0.0)

    def test_path_difference_equals_distances(self):
        self.assertEqual(self.alignment(live_temp_c=0.0, path_diff_m=1.5),
                         self.alignment(live_temp_c=0.0, sub_distance_m=4.0, main_distance_m=2.5))

    def test_nearer_subwoofer_carries_the_delay(self):
        # 3 m at the calibration speed is a perfect alignment; it must stay perfect in the cold.
        perfect = [3 / engine.speed_of_sound(temp) * 1000 for temp in (20.0, 0.0)]
        item = self.alignment(live_temp_c=0.0, path_diff_m=-3.0, calibrated_delay_ms=perfect[0])
        self.assertEqual(item['delay_channel'], 'sub')
        self.assertAlmostEqual(item['delay_ms'], perfect[1], places=3)

    def test_perfect_alignment_stays_perfect_for_the_mains(self):
        perfect = [3 / engine.speed_of_sound(temp) * 1000 for temp in (20.0, 40.0)]
        item = self.alignment(live_temp_c=40.0, path_diff_m=3.0, calibrated_delay_ms=perfect[0])
        self.assertAlmostEqual(item['delay_ms'], perfect[1], places=3)

    def test_clamped_at_zero(self):
        report = self.analyze(live_temp_c=40.0, path_diff_m=3.0)
        self.assertEqual((report['alignment']['delay_ms'], report['alignment']['clamped']), (0.0, True))
        self.assertLess(report['alignment']['unclamped_ms'], 0.0)
        self.assertIn('delay_clamped', self.codes(report))

    def test_clamped_at_twenty(self):
        item = self.alignment(live_temp_c=-10.0, path_diff_m=10.0, calibrated_delay_ms=20.0)
        self.assertEqual((item['delay_ms'], item['clamped']), (20.0, True))

    def test_always_within_bounds(self):
        for temp in (-10.0, 45.0):
            for path in (-30.0, 0.0, 30.0):
                for delay in (0.0, 20.0):
                    for channel in ('mains', 'sub'):
                        item = self.alignment(live_temp_c=temp, path_diff_m=path, calibrated_delay_ms=delay,
                                              delay_channel=channel)
                        self.assertTrue(0.0 <= item['delay_ms'] <= 20.0)

    def test_the_delay_is_on_its_channel_only(self):
        for path, channel in ((2.0, 0), (-2.0, 2)):
            profile = {**BASE, 'path_diff_m': path, 'calibrated_delay_ms': 5.0}
            steps = engine.dsp_config(profile)['config']['pipeline'][1:]
            self.assertEqual([step['channels'][0] for step in steps if 'alignment_delay' in step['names']], [channel])


class Protection(Case):
    def limiter(self, **changes):
        return self.analyze(**changes)['protection']['limiter_dbfs']

    def test_cold_soak_below_five_degrees(self):
        self.assertIn('cold_soak', self.codes(self.analyze(live_temp_c=4.9)))
        self.assertNotIn('cold_soak', self.codes(self.analyze(live_temp_c=5.0)))

    def test_cold_advice_and_headroom(self):
        report = self.analyze(live_temp_c=-5.0)
        self.assertIn('Warm up gently', ' '.join(report['recommendations']))
        self.assertEqual(report['protection']['limiter_dbfs'], -4.0)

    def test_hot_garage_above_35_degrees(self):
        self.assertIn('hot_garage', self.codes(self.analyze(live_temp_c=35.1)))
        self.assertNotIn('hot_garage', self.codes(self.analyze(live_temp_c=35.0)))

    def test_derating_grows_from_one_to_three_db(self):
        self.assertEqual(self.limiter(live_temp_c=35.0), -3.0)
        self.assertEqual(self.limiter(live_temp_c=40.0), -5.0)
        self.assertEqual(self.limiter(live_temp_c=45.0), -6.0)

    def test_limiter_stays_within_bounds(self):
        for temp in (-10.0, 20.0, 45.0):
            for wanted in (-12.0, -11.0, -0.1):
                self.assertTrue(-12.0 <= self.limiter(live_temp_c=temp, limiter_dbfs=wanted) <= -0.1)

    def test_says_when_no_derating_is_left(self):
        self.assertIn('limiter_at_minimum', self.codes(self.analyze(live_temp_c=45.0, limiter_dbfs=-12.0)))

    def test_subsonic_floor(self):
        self.assertEqual(engine.subsonic_floor_hz(20.0), 18.0)
        self.assertAlmostEqual(engine.subsonic_floor_hz(40.0), 28.0)

    def test_subsonic_covers_the_live_tuning(self):
        hot = self.analyze(live_temp_c=45.0, port_tuning_hz=40.0)['protection']
        self.assertGreaterEqual(hot['subsonic_hz'], 0.7 * hot['port_tuning_live_hz'] - 0.01)
        self.assertGreaterEqual(self.analyze(live_temp_c=-10.0, port_tuning_hz=40.0)['protection']['subsonic_hz'], 28.0)

    def test_no_subsonic_without_a_port(self):
        self.assertIsNone(self.analyze()['protection']['subsonic_hz'])


class Refusals(Case):
    def test_boosts(self):
        self.refused('boost_refused', notches=[{**NOTCH, 'gain_db': 0.1}])
        self.refused('boost_refused', room_gain_db=1.0)
        self.refused('boost_refused', shelves=[{'type': 'Highshelf', 'freq_hz': 8000, 'q': 0.5, 'gain_db': 2}])

    def test_steep_shelf(self):
        self.refused('out_of_range', shelves=[{'type': 'Lowshelf', 'freq_hz': 80, 'q': 0.71, 'gain_db': -2}])

    def test_delays(self):
        for value in (-0.01, 20.01):
            self.refused('out_of_range', calibrated_delay_ms=value)

    def test_limiter(self):
        for value in (0.0, -0.05, -12.1):
            self.refused('out_of_range', limiter_dbfs=value)

    def test_subsonic(self):
        self.refused('unsafe_subsonic', port_tuning_hz=40.0, subsonic_hz=27.9)
        self.refused('unsafe_subsonic', subsonic_hz=17.0)
        self.refused('unsafe_subsonic', subsonic_hz=90.0)

    def test_climate(self):
        for name, values in (('temp_c', (-10.1, 45.1)), ('rh_pct', (14.9, 95.1)), ('pressure_kpa', (59.0, 111.0))):
            for prefix in ('cal', 'live'):
                for value in values:
                    with self.subTest(name=name, prefix=prefix, value=value):
                        self.refused('out_of_range', **{f'{prefix}_{name}': value})

    def test_not_finite(self):
        for value in (math.nan, math.inf, -math.inf, 10 ** 400):
            for name in ('live_temp_c', 'limiter_dbfs', 'path_diff_m', 'room_gain_db'):
                self.refused(**{name: value})

    def test_wrong_types(self):
        for name in ('live_temp_c', 'live_rh_pct', 'calibrated_delay_ms', 'limiter_dbfs'):
            for value in (True, '20', [20], {}):
                self.refused('invalid_argument', **{name: value})
        for changes in ({'notches': 'x'}, {'notches': [1]}, {'shelves': {}}, {'room_m': 5, 'notches': None},
                        {'label': 5}, {'notches': [{**NOTCH, 'q': True}]}):
            self.refused('invalid_argument', **changes)

    def test_door(self):
        for value in ('ajar', '', True, ['open']):
            self.refused('unknown_choice', live_door=value)

    def test_unknown_fields(self):
        self.refused('unknown_field', volume=3)
        self.refused('unknown_field', notches=[{**NOTCH, 'boost': 1}])

    def test_missing_fields(self):
        self.refused('missing_field', live_temp_c=None)
        self.refused('missing_field', sub_distance_m=3.0)
        self.refused('missing_field', notches=[{'freq_hz': 50}])

    def test_contradictions(self):
        self.refused('conflict', room_m=[6, 5, 2.5])
        self.refused('conflict', path_diff_m=1.0, sub_distance_m=3.0, main_distance_m=2.0)

    def test_profile_must_be_an_object(self):
        for value in (None, [], 'x'):
            with self.assertRaises(engine.EnvironmentalDriftError):
                engine.analyze(value)

    def test_too_many_filters(self):
        self.refused(notches=[NOTCH] * 17)

    def test_assert_safe_filters(self):
        def item(kind, **values):
            return {'x': {'type': kind, 'parameters': values}}
        for filters in (item('Biquad', type='Peaking', freq=50, q=2, gain=1.0),
                        item('Biquad', type='Highshelf', freq=50, q=0.8, gain=-1.0),
                        item('Delay', delay=-1.0, unit='ms'), item('Delay', delay=21.0, unit='ms'),
                        item('Delay', delay=1.0, unit='samples'), item('Limiter', clip_limit=0.0), item('Limiter'),
                        item('BiquadCombo', type='ButterworthHighpass', freq=20.0, order=4),
                        item('Gain', gain=6.0)):
            with self.subTest(filters=filters), self.assertRaises(engine.EnvironmentalDriftError):
                engine.assert_safe_filters(filters, 40.0)
        safe = item('Biquad', type='Peaking', freq=50, q=2, gain=-1.0)
        self.assertIs(engine.assert_safe_filters(safe), safe)


class Configuration(Case):
    def check(self, result):
        lint = lint_dsp_config(result['config'], **result['lint']['options'])
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
        config = result['config']
        engine.assert_safe_filters(config['filters'])
        steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
        self.assertEqual(sorted(channel for step in steps for channel in step['channels']), [0, 1, 2])
        for step in steps:
            self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')

    def test_safe_presets_pass_the_linter(self):
        for name in engine.SAFE_PRESETS:
            with self.subTest(name=name):
                self.check(engine.dsp_config(engine.get_preset(name)))

    def test_extremes_pass_the_linter(self):
        for temp in (-10.0, 45.0):
            for door in engine.DOOR_GAIN_SCALE:
                with self.subTest(temp=temp, door=door):
                    self.check(engine.dsp_config({
                        'live_temp_c': temp, 'live_rh_pct': 95.0, 'live_door': door, 'room_m': [6, 5.5, 2.6],
                        'room_q': 30.0, 'room_gain_db': -24.0, 'path_diff_m': -4.0, 'calibrated_delay_ms': 20.0,
                        'port_tuning_hz': 45.0,
                        'shelves': [{'type': 'Lowshelf', 'freq_hz': 100, 'q': 0.7071, 'gain_db': -6}]}))

    def test_minimal_profile(self):
        self.check(engine.dsp_config({'live_temp_c': 20, 'live_rh_pct': 50}))

    def test_subsonic_is_fourth_order_on_the_subwoofer(self):
        config = engine.dsp_config({**BASE, 'port_tuning_hz': 40.0})['config']
        self.assertEqual(config['filters']['subsonic']['parameters'],
                         {'type': 'ButterworthHighpass', 'freq': 28.0, 'order': 4})
        self.assertEqual([step['channels'] for step in config['pipeline'][1:] if 'subsonic' in step['names']], [[2]])

    def test_yaml(self):
        text = engine.dsp_config(BASE)['yaml']
        self.assertTrue(text.startswith('# Made by garage_audio.environmental_acoustic_drift_engine.'))
        self.assertIn('\n---\ndevices:\n', text)
        self.assertIn('hw:PLAYBACK_PLACEHOLDER', text)

    def test_input_is_not_changed(self):
        profile = engine.get_preset('summer_door_open_workshop')
        engine.full_report(profile)
        self.assertEqual(profile, engine.PRESETS['summer_door_open_workshop'])


class CommandLine(Case):
    def test_json(self):
        code, out, err = run('--preset', 'winter_cold_soak_closed', '--json')
        report = json.loads(out)
        self.assertEqual((code, err, report['schema_version']), (0, '', engine.SCHEMA_VERSION))
        self.assertTrue(report['notches'][1]['off_peak'])

    def test_list_presets(self):
        code, out, _ = run('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(engine.PRESETS)))
        rows = json.loads(run('--list-presets', '--json')[1])['presets']
        self.assertEqual({row['name'] for row in rows if row['refused']}, set(UNSAFE))

    def test_all(self):
        code, out, _ = run('--all', '--json')
        report = json.loads(out)
        self.assertEqual((code, set(report['reports']), set(report['refused'])),
                         (0, set(engine.SAFE_PRESETS), set(UNSAFE)))
        self.assertEqual(run('--all')[0], 0)

    def test_emit_yaml(self):
        for name in engine.SAFE_PRESETS:
            code, out, _ = run('--preset', name, '--emit-yaml')
            self.assertEqual((code, out), (0, engine.dsp_config(engine.get_preset(name))['yaml']))
        self.assertEqual(run('--all', '--emit-yaml')[1].count('---\n'), len(engine.SAFE_PRESETS))

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            with self.subTest(name=name):
                code, out, err = run('--preset', name, '--json')
                self.assertEqual((code, out), (2, ''))
                self.assertEqual(set(json.loads(err)['error']), {'code', 'message'})

    def test_every_error_is_json_with_json(self):
        for args in ((), ('--preset', 'nope'), ('--live-temp-c', 'abc'), ('--what',), ('--live-temp-c', 'nan'),
                     ('--live-temp-c', '20', '--live-rh-pct', '50', '--live-door', 'ajar'),
                     ('--live-temp-c', '20', '--live-rh-pct', '50', '--notch', '50:6'),
                     ('--live-temp-c', '20', '--live-rh-pct', '50', '--notch', '50:6:3'),
                     ('--all', '--live-temp-c', '20')):
            with self.subTest(args=args):
                code, out, err = run('--json', *args)
                self.assertEqual((code, out), (2, ''))
                self.assertIn('message', json.loads(err)['error'])

    def test_options(self):
        code, out, _ = run('--live-temp-c', '-5', '--live-rh-pct', '80', '--notch', '40:8:-6', '--notch',
                           '60:5:-3:width', '--shelf', 'Highshelf:9000:0.6:-1', '--live-door', 'open', '--json')
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual([row['gain_live_db'] for row in report['notches']], [-3.0, -3.0])
        self.assertEqual(report['shelves'][0]['q'], 0.6)

    def test_options_replace_those_of_a_preset(self):
        code, out, _ = run('--preset', 'mild_baseline_closed', '--room-m', '6:5:2.5', '--path-diff-m', '-1', '--json')
        report = json.loads(out)
        self.assertEqual((code, len(report['notches']), report['alignment']['path_diff_m']), (0, 6, -1.0))

    def test_as_a_module(self):
        result = module('--preset', 'mild_baseline_closed', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['engine'], engine.ENGINE)

    def test_module_refuses(self):
        for args in (('--preset', 'unsafe_boost_eq'), ('--preset', 'unsafe_limiter'),
                     ('--preset', 'mild_baseline_closed', '--calibrated-delay-ms', '21')):
            with self.subTest(args=args):
                result = module(*args)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertNotIn('Traceback', result.stderr)


class Guide(Case):
    def test_examples_are_the_real_output(self):
        blocks = re.findall(r'```console\n\$ python3 -m (\S+) ([^\n]*)\n(.*?)```', GUIDE.read_text(encoding='utf-8'),
                            re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for name, args, shown in blocks:
            with self.subTest(args=args):
                _, out, err = run(*shlex.split(args))
                self.assertEqual(name, MODULE)
                self.assertEqual(out + err, shown)


if __name__ == '__main__':
    unittest.main()
