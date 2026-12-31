"""The sweep advisor: sweep ceilings and SNR, reflection gate, microphone calibration, audit and its page.

Synthetic only: nothing here opens a sound device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/sweep_advisor.py.
"""
import ast
import contextlib
import copy
import inspect
import io
import json
import math
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_measure
from garage_audio import sweep_advisor as sa

PAGE = ROOT / 'docs/sweep-advisor.md'
MODULE = ROOT / 'garage_audio/sweep_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, 10 ** 400, -10 ** 400)
JUNK = (None, [], [1], 'text', '', 0, 1, 1.5, NAN, INF, True, False, (), set(), object(), b'bytes', {}, {1: 2})

# Typed in here on their own.
CEILINGS = {'measurement': -12.0, 'identify': -20.0}
RATES = (44100, 48000, 96000)
SWEEP_LIMITS = {'sweep_level_dbfs': (-150, 60), 'ambient_noise_dba': (0, 150), 'expected_spl_at_mic_dba': (0, 150)}
COUNT_LIMITS = {'sweep_length_samples': (4096, 8388608), 'averages': (1, 256)}
GATE_LIMITS = {'mic_distance_m': (0.05, 20), 'speaker_height_m': (0.01, 20), 'mic_height_m': (0.01, 20),
               'ceiling_height_m': (1, 20), 'nearest_side_wall_m': (0.05, 50), 'driver_diameter_mm': (10, 1000),
               'speed_of_sound_m_s': (300, 360)}
AUDIT_CHECKS = ['structure', 'read_only', 'ceiling', 'figures', 'verdict']

SWEEP = {'mode': 'measurement', 'sweep_level_dbfs': -18, 'sample_rate_hz': 48000, 'sweep_length_samples': 262144,
         'averages': 1, 'ambient_noise_dba': 45, 'expected_spl_at_mic_dba': 75, 'sub_low_hz': 20, 'high_hz': 20000}
GATE = {'mic_distance_m': 1, 'speaker_height_m': 1.2, 'mic_height_m': 1.2, 'ceiling_height_m': 2.7,
        'nearest_side_wall_m': 1.5, 'driver_diameter_mm': 165}
NEAR_WALL = {**GATE, 'nearest_side_wall_m': 0.3}
POINTS = [[10, -1.5], [20, -0.5], [1000, 0], [10000, 1.25], [20000, 3]]
FULL = {'points': POINTS, 'orientation': '0deg', 'measurement_type': 'on_axis_speaker',
        'spl_calibrator_offset_db': 1.5}
TEXT = '"Sens Factor =-1.378dB"\n* a comment\nFreq Correction\n10 -1.5\n20\t-0.5\n\n1000, 0\n20000,3\n'


def sweep(**changes):
    return sa.plan_measurement_sweep({**SWEEP, **changes})


def one_second(snr, **changes):
    """A sweep without processing gain, so the effective SNR is the base SNR."""
    return sweep(**{'sweep_length_samples': 48000, 'ambient_noise_dba': 40, 'expected_spl_at_mic_dba': 40 + snr,
                    **changes})


def gate(**changes):
    return sa.plan_reflection_gate({**GATE, **changes})


def calibrate(points=None, **changes):
    return sa.validate_mic_calibration({'points': POINTS if points is None else points, **changes})


def parse(text, **changes):
    return sa.validate_mic_calibration({'text': text, **changes})


def audit(function, payload, result):
    return sa.audit_sweep_plan({'function': function, 'payload': payload}, result)


def without(payload, *names):
    return {key: item for key, item in payload.items() if key not in names}


def check(report, name):
    return next(item for item in report['checks'] if item['name'] == name)


def status(report, name):
    return check(report, name)['status']


def spots(value, path=()):
    """(path, value) of everything inside."""
    for key, item in value.items() if isinstance(value, dict) else enumerate(value):
        yield (*path, key), item
        if isinstance(item, (dict, list)):
            yield from spots(item, (*path, key))


def put(root, path, value):
    for key in path[:-1]:
        root = root[key]
    root[path[-1]] = value


def remove(root, path):
    for key in path[:-1]:
        root = root[key]
    del root[path[-1]]


def altered(value):
    """Another value, of the same type if that is possible."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)):
        return value + 1
    return value + 'x' if isinstance(value, str) else 'other'


PLANS = (
    ('plan_measurement_sweep', SWEEP),                                                              # 0: pass
    ('plan_measurement_sweep', {**SWEEP, 'expected_spl_at_mic_dba': 55, 'averages': 2}),            # 1: low SNR
    ('plan_measurement_sweep', {**SWEEP, 'sweep_level_dbfs': -6}),                                  # 2: too loud
    ('plan_measurement_sweep', {**SWEEP, 'mode': 'identify', 'sweep_level_dbfs': -15}),             # 3: too loud
    ('plan_measurement_sweep', {**SWEEP, 'expected_spl_at_mic_dba': 40}),                           # 4: buried
    ('plan_reflection_gate', GATE),                                                                 # 5: pass
    ('plan_reflection_gate', NEAR_WALL),                                                            # 6: a gap
    ('validate_mic_calibration', FULL),                                                             # 7: pass
    ('validate_mic_calibration', {'text': TEXT, 'orientation': '90deg',
                                  'measurement_type': 'on_axis_speaker'}),                          # 8: orientation
    ('validate_mic_calibration', {'points': [[100, 25], [50, True]]}),                              # 9: bad content
)
STATUSES = ('pass', 'warn', 'fail', 'fail', 'fail', 'pass', 'warn', 'pass', 'warn', 'fail')


def plan(index):
    function, payload = PLANS[index]
    return function, copy.deepcopy(payload), getattr(sa, function)(payload)


class Case(unittest.TestCase):
    maxDiff = None

    def refuses(self, function, payload, code='invalid_argument', text=''):
        with self.assertRaises(sa.SweepAdvisorError) as caught:
            function(payload)
        self.assertEqual(caught.exception.code, code)
        self.assertIn(text, caught.exception.message)

    def refuses_numbers(self, function, payload, limits):
        """Everything that is not a number, and everything just beyond the limits, for each field."""
        for name, (low, high) in limits.items():
            for bad in (*NOT_NUMBERS, math.nextafter(low, -INF), math.nextafter(high, INF)):
                with self.subTest(name=name, bad=str(bad)[:20]):
                    with self.assertRaises(sa.SweepAdvisorError):
                        function({**payload, name: bad})

    def near(self, value, expected, places=5):
        self.assertAlmostEqual(value, expected, places=places)


class SweepFigureTests(Case):
    def test_duration_is_samples_over_rate(self):
        for rate in RATES:
            for samples in (4096, 48000, 262144, 8388608):
                with self.subTest(rate=rate, samples=samples):
                    self.near(sweep(sample_rate_hz=rate, sweep_length_samples=samples)['duration_s'], samples / rate)

    def test_total_time_counts_the_averages(self):
        self.near(sweep(averages=7)['total_sweep_time_s'], 7 * 262144 / 48000)

    def test_processing_gain_formula(self):
        for rate in RATES:
            for samples, averages in ((4096, 1), (65536, 3), (1048576, 256)):
                with self.subTest(rate=rate, samples=samples, averages=averages):
                    report = sweep(sample_rate_hz=rate, sweep_length_samples=samples, averages=averages)
                    self.near(report['processing_gain_db'],
                              10 * math.log10(samples / rate) + 10 * math.log10(averages))

    def test_one_second_once_has_no_gain(self):
        self.assertEqual(one_second(30)['processing_gain_db'], 0)

    def test_a_shorter_sweep_has_a_negative_gain(self):
        self.near(sweep(sweep_length_samples=4800)['processing_gain_db'], -10)

    def test_doubling_the_length_gives_3_db(self):
        gain = sweep(sweep_length_samples=524288)['processing_gain_db'] - sweep()['processing_gain_db']
        self.near(gain, 3.0103, 4)

    def test_doubling_the_averages_gives_3_db(self):
        gain = sweep(averages=8)['processing_gain_db'] - sweep(averages=4)['processing_gain_db']
        self.near(gain, 3.0103, 4)

    def test_effective_snr_is_base_plus_gain(self):
        report = sweep(averages=4, ambient_noise_dba=51.5)
        self.near(report['base_snr_db'], 23.5)
        self.near(report['effective_snr_db'], 23.5 + 10 * math.log10(262144 / 48000 * 4))

    def test_bandwidth_in_octaves(self):
        self.near(sweep(sub_low_hz=20, high_hz=160)['bandwidth_octaves'], 3)

    def test_the_inputs_are_echoed_and_accepted_again(self):
        report = sweep()
        self.assertEqual(report['inputs'], SWEEP)
        self.assertEqual(sa.plan_measurement_sweep(report['inputs']), report)

    def test_the_payload_is_not_changed(self):
        payload = copy.deepcopy(SWEEP)
        sa.plan_measurement_sweep(payload)
        self.assertEqual(payload, SWEEP)


class CeilingTests(Case):
    def test_the_constants(self):
        self.assertEqual(sa.MEASUREMENT_CEILING_DBFS, -12.0)
        self.assertEqual(sa.IDENTIFY_CEILING_DBFS, -20.0)
        self.assertEqual(sa.CEILINGS_DBFS, CEILINGS)

    def test_the_constants_equal_those_of_the_measurement(self):
        self.assertEqual(sa.MEASUREMENT_CEILING_DBFS, audio_measure.HARD_CAP_DBFS)
        self.assertEqual(sa.IDENTIFY_CEILING_DBFS, audio_measure.IDENTIFY_MAX_DBFS)

    def test_exactly_at_the_ceiling_passes(self):
        for mode, ceiling in CEILINGS.items():
            for level in (ceiling, int(ceiling)):
                with self.subTest(mode=mode, level=level):
                    report = sweep(mode=mode, sweep_level_dbfs=level)
                    self.assertTrue(report['ok'])
                    self.assertEqual(status(report, 'level_ceiling'), 'pass')
                    self.assertEqual((report['max_allowed_level_dbfs'], report['margin_to_ceiling_db']), (ceiling, 0))

    def test_just_above_the_ceiling_fails(self):
        for mode, ceiling in CEILINGS.items():
            for level in (math.nextafter(ceiling, 0), ceiling + 1e-9, ceiling + 0.01, 0, 60):
                with self.subTest(mode=mode, level=level):
                    report = sweep(mode=mode, sweep_level_dbfs=level)
                    self.assertIs(report['ok'], False)
                    self.assertEqual((report['status'], status(report, 'level_ceiling')), ('fail', 'fail'))
                    self.assertTrue(report['violations'])

    def test_minus_15_depends_on_the_mode(self):
        self.assertTrue(sweep(sweep_level_dbfs=-15)['ok'])
        self.assertFalse(sweep(mode='identify', sweep_level_dbfs=-15)['ok'])

    def test_the_margin(self):
        self.assertEqual(sweep(sweep_level_dbfs=-18)['margin_to_ceiling_db'], 6)
        self.assertEqual(sweep(sweep_level_dbfs=-9)['margin_to_ceiling_db'], -3)

    def test_the_advice_is_to_lower_it(self):
        for mode, ceiling in CEILINGS.items():
            text = ' '.join(sweep(mode=mode, sweep_level_dbfs=-3)['recommendations'])
            self.assertIn(f'Lower the sweep to {ceiling:g} dBFS or less', text)

    def test_too_loud_is_judged_as_if_lowered(self):
        report = one_second(40, sweep_level_dbfs=-2)
        self.assertEqual((report['base_snr_db'], report['effective_snr_db']), (40, 40))
        self.assertEqual(report['base_snr_at_allowed_level_db'], 30)
        self.assertEqual(report['effective_snr_at_allowed_level_db'], 30)
        self.assertIn('once lowered to -12 dBFS', check(report, 'effective_snr')['message'])

    def test_too_loud_can_be_buried_once_lowered(self):
        self.assertEqual(status(one_second(8, sweep_level_dbfs=-2), 'ambient_noise'), 'fail')

    def test_within_the_ceiling_both_snrs_agree(self):
        report = sweep(sweep_level_dbfs=-12)
        self.assertEqual(report['base_snr_db'], report['base_snr_at_allowed_level_db'])
        self.assertEqual(report['effective_snr_db'], report['effective_snr_at_allowed_level_db'])

    def test_no_text_names_a_level_above_the_ceiling(self):
        for mode, ceiling in CEILINGS.items():
            for level in (ceiling, ceiling - 20, ceiling + 6):
                for snr in (-5, 0, 3, 15, 30, 60):
                    report = one_second(snr, mode=mode, sweep_level_dbfs=level)
                    for text in report['recommendations']:
                        with self.subTest(mode=mode, level=level, snr=snr, text=text):
                            named = [float(item) for item in re.findall(r'(-?[\d.]+) dBFS', text)]
                            self.assertTrue(all(item <= ceiling for item in named))
                            self.assertNotRegex(text.lower(), r'\b(raise|louder|increase|boost|turn up)\b')


class SnrTests(Case):
    def test_below_25_warns(self):
        report = one_second(24.99)
        self.assertEqual((report['ok'], report['status'], status(report, 'effective_snr')), (True, 'warn', 'warn'))

    def test_from_25_to_35_is_noted_only(self):
        for snr in (25, 30, 34.99):
            with self.subTest(snr=snr):
                report = one_second(snr)
                self.assertEqual((report['status'], report['warnings']), ('pass', []))
                self.assertIn('at least 35 dB is recommended', check(report, 'effective_snr')['message'])
                self.assertTrue(report['recommendations'])
                self.assertTrue(report['options_for_target_snr'])

    def test_from_35_is_fine(self):
        for snr in (35, 60):
            report = one_second(snr)
            self.assertEqual((report['status'], report['recommendations'], report['options_for_target_snr']),
                             ('pass', [], []))
            self.assertNotIn('recommended', check(report, 'effective_snr')['message'])

    def test_not_above_the_ambient_noise_fails(self):
        for snr in (0, -10):
            with self.subTest(snr=snr):
                report = one_second(snr)
                self.assertEqual((report['ok'], status(report, 'ambient_noise')), (False, 'fail'))
                self.assertEqual(report['options_for_target_snr'], [])
                self.assertIn('quieter', ' '.join(report['recommendations']))

    def test_processing_gain_does_not_rescue_a_buried_sweep(self):
        report = one_second(-1, sweep_length_samples=8388608, averages=256)
        self.assertGreater(report['effective_snr_db'], 35)
        self.assertFalse(report['ok'])

    def test_barely_above_the_ambient_noise_warns_only(self):
        report = one_second(0.1)
        self.assertEqual((report['ok'], status(report, 'ambient_noise')), (True, 'pass'))

    def test_the_options_reach_the_target(self):
        for rate in RATES:
            for snr in (1, 10, 24, 34):
                for averages in (1, 3):
                    report = one_second(snr, sample_rate_hz=rate, averages=averages)
                    for option in report['options_for_target_snr']:
                        with self.subTest(rate=rate, snr=snr, averages=averages, option=option):
                            again = sweep(**{**report['inputs'], 'averages': option['averages'],
                                             'sweep_length_samples': option['sweep_length_samples']})
                            self.assertGreaterEqual(again['effective_snr_db'], 35)
                            self.assertEqual(again['effective_snr_db'], option['effective_snr_db'])
                            self.assertEqual(again['duration_s'], option['duration_s'])
                            self.assertEqual(again['total_sweep_time_s'], option['total_sweep_time_s'])

    def test_the_options_have_no_level(self):
        for option in one_second(20)['options_for_target_snr']:
            self.assertEqual(set(option), {'change', 'sweep_length_samples', 'averages', 'duration_s',
                                           'total_sweep_time_s', 'effective_snr_db'})

    def test_longer_or_more_averages(self):
        longer, more = one_second(20)['options_for_target_snr']
        self.assertEqual((longer['change'], longer['averages']), ('longer_sweep', 1))
        self.assertEqual(longer['sweep_length_samples'], 2 ** 21)  # 31.6 s are needed; 2^20 is 21.8 s
        self.assertEqual((more['change'], more['sweep_length_samples'], more['averages']),
                         ('more_averages', 48000, 32))

    def test_both_when_neither_is_enough(self):
        option, = one_second(1)['options_for_target_snr']
        self.assertEqual((option['change'], option['sweep_length_samples']), ('longer_sweep_and_more_averages', 2 ** 23))
        self.assertEqual(option['averages'], math.ceil(10 ** 3.4 / (2 ** 23 / 48000)))

    def test_options_of_a_loud_sweep_are_for_the_allowed_level(self):
        report = one_second(30, sweep_level_dbfs=-2)
        for option in report['options_for_target_snr']:
            quiet = sweep(**{**report['inputs'], 'sweep_level_dbfs': -12, 'averages': option['averages'],
                             'expected_spl_at_mic_dba': 60, 'sweep_length_samples': option['sweep_length_samples']})
            self.assertTrue(quiet['ok'])
            self.assertGreaterEqual(quiet['effective_snr_db'], 35)
        self.assertIn('At the allowed level', ' '.join(report['recommendations']))


class SweepValidationTests(Case):
    def test_every_sample_rate(self):
        for rate in RATES:
            self.assertEqual(sweep(sample_rate_hz=rate)['inputs']['sample_rate_hz'], rate)

    def test_other_sample_rates(self):
        for bad in (0, 8000, 88200, 192000, 48000.0, '48000', True, NAN, INF, [48000], -48000):
            with self.subTest(bad=bad):
                self.refuses(sa.plan_measurement_sweep, {**SWEEP, 'sample_rate_hz': bad}, text='')

    def test_every_field_is_required(self):
        for name in SWEEP:
            with self.subTest(name=name):
                self.refuses(sa.plan_measurement_sweep, without(SWEEP, name), 'missing_field', name)
                self.refuses(sa.plan_measurement_sweep, {**SWEEP, name: None}, 'missing_field', name)

    def test_numbers(self):
        self.refuses_numbers(sa.plan_measurement_sweep, SWEEP, SWEEP_LIMITS)

    def test_the_limits_themselves_are_allowed(self):
        for name, limits in {**SWEEP_LIMITS, **COUNT_LIMITS}.items():
            for value in limits:
                with self.subTest(name=name, value=value):
                    self.assertEqual(sweep(**{name: value})['inputs'][name], value)

    def test_counts(self):
        for name, (low, high) in COUNT_LIMITS.items():
            for bad in (*NOT_NUMBERS, low - 1, high + 1, float(low), low + 0.5):
                with self.subTest(name=name, bad=str(bad)[:20]):
                    with self.assertRaises(sa.SweepAdvisorError):
                        sweep(**{name: bad})

    def test_modes(self):
        for bad in ('', 'Measurement', 'loud', True, 1, NAN, ['measurement'], {}):
            with self.subTest(bad=bad):
                self.refuses(sa.plan_measurement_sweep, {**SWEEP, 'mode': bad})

    def test_band_edges_that_are_no_numbers(self):
        self.refuses_numbers(sa.plan_measurement_sweep, SWEEP, {'sub_low_hz': (0, 24000), 'high_hz': (0, 24000)})

    def test_low_edge_not_below_the_high_edge(self):
        for low, high in ((100, 100), (200, 100), (0, 100)):
            with self.subTest(low=low, high=high):
                self.refuses(sa.plan_measurement_sweep, {**SWEEP, 'sub_low_hz': low, 'high_hz': high}, text='sub_low_hz')

    def test_high_edge_below_nyquist(self):
        for rate in RATES:
            with self.subTest(rate=rate):
                self.assertTrue(sweep(sample_rate_hz=rate, high_hz=rate / 2 - 1)['ok'])
                self.refuses(sa.plan_measurement_sweep, {**SWEEP, 'sample_rate_hz': rate, 'high_hz': rate / 2})
                self.refuses(sa.plan_measurement_sweep, {**SWEEP, 'sample_rate_hz': rate, 'high_hz': rate})

    def test_unknown_field(self):
        self.refuses(sa.plan_measurement_sweep, {**SWEEP, 'force': True}, 'unknown_field', 'force')

    def test_no_dict_for_every_function(self):
        for name in sa._FUNCTIONS:
            for bad in JUNK:
                with self.subTest(name=name, bad=repr(bad)[:30]):
                    with self.assertRaises(sa.SweepAdvisorError):
                        getattr(sa, name)(bad)

    def test_error_payload(self):
        self.assertEqual(sa.error_payload(sa.SweepAdvisorError('no', 'too_large')), {'code': 'too_large', 'message': 'no'})
        self.assertEqual(sa.SweepAdvisorError('no').code, 'invalid_argument')
        self.assertTrue(issubclass(sa.SweepAdvisorError, ValueError))


class GatePhysicsTests(Case):
    ROOMS = (GATE, NEAR_WALL, {**GATE, 'speaker_height_m': 0.4, 'mic_height_m': 1.6, 'mic_distance_m': 2.3},
             {**GATE, 'speaker_height_m': 2.2, 'mic_height_m': 2.4, 'nearest_side_wall_m': 6},
             {**GATE, 'driver_diameter_mm': 460, 'speed_of_sound_m_s': 331.3, 'mic_distance_m': 0.5})

    def test_every_figure_worked_out_again(self):
        for room in self.ROOMS:
            with self.subTest(room=room):
                report = sa.plan_reflection_gate(room)
                d, hs, hm, top, wall, driver = (room[name] for name in GATE)
                speed = room.get('speed_of_sound_m_s', 343)
                direct = math.hypot(d, hs - hm)
                paths = {'floor': math.sqrt(d ** 2 + (hs + hm) ** 2),
                         'ceiling': math.sqrt(d ** 2 + ((top - hs) + (top - hm)) ** 2),
                         'side_wall': math.sqrt(d ** 2 + (2 * wall) ** 2 + (hs - hm) ** 2)}
                self.near(report['direct_path_m'], direct)
                self.assertEqual([item['surface'] for item in report['reflections']], list(paths))
                for item in report['reflections']:
                    path = paths[item['surface']]
                    self.near(item['path_m'], path)
                    self.near(item['excess_m'], path - direct)
                    self.near(item['delay_ms'], (path - direct) / speed * 1000)
                shortest = min(paths.values())
                seconds = (shortest - direct) / speed
                self.near(report['first_reflection_path_m'], shortest)
                self.near(paths[report['first_reflection_surface']], shortest, 9)
                self.near(report['first_reflection_excess_m'], shortest - direct)
                self.near(report['t_gate_ms'], seconds * 1000)
                self.near(report['f_min_gated_hz'], 1 / seconds, 2)
                self.near(report['f_min_high_resolution_hz'], 2 / seconds, 2)
                self.near(report['f_splice_hz'], 109 / (driver / 1000), 2)

    def test_a_floor_bounce_by_hand(self):
        report = gate()                     # 1 m apart, 1.2 m high: 1, 2.4 and 2.6 m
        self.assertEqual((report['direct_path_m'], report['first_reflection_path_m']), (1, 2.6))
        self.assertEqual(report['first_reflection_excess_m'], 1.6)
        self.near(report['t_gate_ms'], 1.6 / 0.343)
        self.near(report['f_min_gated_hz'], 343 / 1.6, 3)

    def test_the_lowest_frequency_is_one_over_the_gate(self):
        for room in self.ROOMS:
            report = sa.plan_reflection_gate(room)
            self.assertTrue(math.isclose(report['f_min_gated_hz'], 1000 / report['t_gate_ms'], rel_tol=1e-4))
            self.assertTrue(math.isclose(report['f_min_high_resolution_hz'], 2 * report['f_min_gated_hz'], rel_tol=1e-4))

    def test_splice_by_driver(self):
        for driver, splice in ((100, 1090), (165, 660.606), (300, 363.333), (460, 236.957)):
            with self.subTest(driver=driver):
                self.assertEqual(gate(driver_diameter_mm=driver)['f_splice_hz'], splice)

    def test_default_speed_of_sound(self):
        self.assertEqual(sa.DEFAULT_SPEED_M_S, 343)
        self.assertEqual(gate(), gate(speed_of_sound_m_s=343))
        self.assertEqual(gate(), gate(speed_of_sound_m_s=None))

    def test_custom_speed_of_sound(self):
        slow, fast = gate(speed_of_sound_m_s=300), gate(speed_of_sound_m_s=360)
        self.near(slow['t_gate_ms'] / fast['t_gate_ms'], 1.2)
        self.assertEqual(slow['f_splice_hz'], fast['f_splice_hz'])

    def test_low_down_the_floor_is_first(self):
        self.assertEqual(gate(speaker_height_m=0.4, mic_height_m=0.4)['first_reflection_surface'], 'floor')

    def test_near_a_wall_the_side_wall_is_first(self):
        report = sa.plan_reflection_gate(NEAR_WALL)
        self.assertEqual(report['first_reflection_surface'], 'side_wall')
        self.near(report['first_reflection_path_m'], math.hypot(1, 0.6))

    def test_high_up_the_ceiling_is_first(self):
        self.assertEqual(gate(speaker_height_m=2.3, mic_height_m=2.3)['first_reflection_surface'], 'ceiling')

    def test_a_tie_goes_to_the_floor(self):
        report = gate(speaker_height_m=1.35, mic_height_m=1.35, nearest_side_wall_m=1.35)
        self.assertEqual(report['first_reflection_surface'], 'floor')

    def test_speaker_and_microphone_can_be_swapped(self):
        one, two = (gate(speaker_height_m=a, mic_height_m=b) for a, b in ((0.7, 1.4), (1.4, 0.7)))
        self.assertEqual(without(one, 'inputs'), without(two, 'inputs'))


class GateSpliceTests(Case):
    def test_an_overlap_passes(self):
        report = gate()
        self.assertEqual((report['status'], report['uncovered_band_hz']), ('pass', None))
        self.assertEqual(report['use_gated_from_hz'], report['f_splice_hz'])

    def test_a_gap_warns(self):
        report = sa.plan_reflection_gate(NEAR_WALL)
        self.assertEqual((report['ok'], report['status'], status(report, 'splice')), (True, 'warn', 'warn'))
        self.assertEqual(report['uncovered_band_hz'], [report['f_splice_hz'], report['f_min_gated_hz']])
        self.assertLess(*report['uncovered_band_hz'])
        self.assertEqual(report['use_gated_from_hz'], report['f_min_gated_hz'])
        self.assertIn('unknown until the gate is longer', ' '.join(report['recommendations']))

    def test_a_larger_driver_opens_a_gap(self):
        self.assertIsNone(gate(driver_diameter_mm=500)['uncovered_band_hz'])        # splice 218.0, gate 214.4
        self.assertEqual(gate(driver_diameter_mm=520)['uncovered_band_hz'], [209.615, 214.375])

    def test_coarse_detail_is_noted(self):
        self.assertIn('Fewer than two cycles', ' '.join(gate(driver_diameter_mm=300)['recommendations']))
        self.assertNotIn('Fewer than two cycles', ' '.join(gate()['recommendations']))

    def test_the_advice_fits_the_surface(self):
        for changes, text in (({'speaker_height_m': 0.2, 'mic_height_m': 0.2}, 'raise both'),
                              ({'speaker_height_m': 2.5, 'mic_height_m': 2.5}, 'lower both'),
                              ({'nearest_side_wall_m': 0.2}, 'away from the side wall')):
            with self.subTest(text=text):
                self.assertIn(text, ' '.join(gate(**changes)['recommendations']))

    def test_gated_data_below_the_limit_is_called_invalid(self):
        self.assertIn('below 214.4 Hz is invalid', ' '.join(gate()['recommendations']))


class GateValidationTests(Case):
    def test_required_fields(self):
        for name in GATE:
            with self.subTest(name=name):
                self.refuses(sa.plan_reflection_gate, without(GATE, name), 'missing_field', name)

    def test_numbers(self):
        self.refuses_numbers(sa.plan_reflection_gate, GATE, GATE_LIMITS)

    def test_zero_and_negative_dimensions(self):
        for name in GATE:
            for bad in (0, -1):
                with self.subTest(name=name, bad=bad):
                    self.refuses(sa.plan_reflection_gate, {**GATE, name: bad}, text=name)

    def test_heights_at_or_above_the_ceiling(self):
        for name in ('speaker_height_m', 'mic_height_m'):
            for bad in (2.7, 2.695, 3):
                with self.subTest(name=name, bad=bad):
                    self.refuses(sa.plan_reflection_gate, {**GATE, name: bad}, text='below ceiling_height_m')

    def test_the_smallest_and_largest_rooms_are_finite(self):
        for changes in ({'mic_distance_m': 20, 'speaker_height_m': 0.01, 'mic_height_m': 0.01},
                        {'mic_distance_m': 0.05, 'speaker_height_m': 10, 'mic_height_m': 10, 'ceiling_height_m': 20,
                         'nearest_side_wall_m': 50}):
            report = gate(**changes)
            self.assertGreater(report['t_gate_ms'], 0)
            self.assertTrue(math.isfinite(report['f_min_gated_hz']))
            self.assertTrue(audit('plan_reflection_gate', {**GATE, **changes}, report)['ok'])

    def test_unknown_field(self):
        self.refuses(sa.plan_reflection_gate, {**GATE, 'rear_wall_m': 2}, 'unknown_field', 'rear_wall_m')


class CalibrationPointTests(Case):
    def test_pairs(self):
        report = calibrate()
        self.assertEqual((report['status'], report['source']), ('pass', 'points'))
        self.assertEqual((report['point_count'], report['valid_point_count']), (5, 5))
        self.assertEqual((report['lowest_frequency_hz'], report['highest_frequency_hz']), (10, 20000))
        self.assertEqual((report['min_correction_db'], report['max_correction_db']), (-1.5, 3))

    def test_dicts_and_tuples_are_the_same(self):
        self.assertEqual(calibrate([{'freq_hz': a, 'correction_db': b} for a, b in POINTS]), calibrate())
        self.assertEqual(calibrate(tuple(map(tuple, POINTS))), calibrate())

    def test_too_few(self):
        for points, count in (([], 0), ([[20, 0]], 1)):
            with self.subTest(count=count):
                report = calibrate(points)
                self.assertEqual((report['ok'], report['point_count'], status(report, 'format')), (False, count, 'fail'))
                self.assertEqual(status(report, 'coverage'), 'skipped')
                self.assertIsNone(report['lowest_frequency_hz'])
                self.assertIsNone(report['max_correction_db'])

    def test_two_are_enough(self):
        self.assertEqual(calibrate([[20, 0], [16000, 0]])['status'], 'pass')

    def test_malformed_points(self):
        for bad in ([], [100], [100, 0, 0], 'ab', 100, None, {}, {'freq_hz': 100}, ['100', 0], [100, None], [100, [0]],
                    {'freq_hz': 100, 'correction_db': 0, 'phase': 1}, [True, 0], [100, False], [NAN, 0], [100, NAN],
                    [INF, 0], [100, -INF], {'freq_hz': 100, 'correction_db': True}):
            with self.subTest(bad=bad):
                report = calibrate([[20, 0], bad, [20000, 0]])
                self.assertEqual((report['ok'], status(report, 'format')), (False, 'fail'))
                self.assertEqual((report['point_count'], report['valid_point_count']), (3, 2))
                self.assertIn('points[1]', report['violations'][0])
                json.dumps(report, allow_nan=False)

    def test_frequencies_that_do_not_rise(self):
        for points in ([[20, 0], [20, 1], [20000, 0]], [[20, 0], [1000, 0], [500, 0], [20000, 0]]):
            with self.subTest(points=points):
                report = calibrate(points)
                self.assertEqual((report['ok'], status(report, 'frequencies')), (False, 'fail'))
                self.assertEqual(report['valid_point_count'], len(points) - 1)

    def test_frequency_range(self):
        for bad in (0, -20, 96000.1, 1e9):
            with self.subTest(bad=bad):
                report = calibrate([*POINTS, [bad, 0]])
                self.assertEqual((report['ok'], status(report, 'frequencies')), (False, 'fail'))
        self.assertTrue(calibrate([*POINTS, [96000, 0]])['ok'])

    def test_correction_limit(self):
        for value in (20, -20):
            self.assertTrue(calibrate([[20, value], [20000, 0]])['ok'])
        for value in (math.nextafter(20, 21), -20.01, 400):
            with self.subTest(value=value):
                report = calibrate([[20, 0], [100, value], [20000, 0]])
                self.assertEqual((report['ok'], status(report, 'corrections')), (False, 'fail'))
                self.assertEqual(report['max_correction_db'], 0)

    def test_only_the_first_troubles_are_listed(self):
        report = calibrate([[20, 30]] * 9)
        self.assertEqual(len([text for text in report['violations'] if 'dB is beyond' in text]), 5)
        self.assertIn('4 more of this kind.', report['violations'])

    def test_coverage(self):
        for low, high, count in ((20, 16000, 0), (20.1, 16000, 1), (20, 15999, 1), (50, 8000, 2)):
            with self.subTest(low=low, high=high):
                report = calibrate([[low, 0], [high, 0]])
                self.assertTrue(report['ok'])
                self.assertEqual(status(report, 'coverage'), 'warn' if count else 'pass')
                self.assertEqual((len(report['warnings']), len(report['recommendations'])), (count, count))

    def test_too_many_points(self):
        many = [[1 + index, 0] for index in range(10001)]
        self.assertEqual(calibrate(many[:-1])['point_count'], 10000)
        self.refuses(sa.validate_mic_calibration, {'points': many}, 'too_large')
        self.refuses(sa.validate_mic_calibration, {'points': [[1, 0]] * 40000}, 'too_large')

    def test_the_points_are_not_repeated(self):
        self.assertFalse({'points', 'text', 'inputs'} & set(calibrate()))


class CalibrationTextTests(Case):
    def test_a_usual_file(self):
        report = parse(TEXT)
        self.assertEqual((report['status'], report['source'], report['point_count']), ('pass', 'text', 4))
        self.assertEqual((report['lowest_frequency_hz'], report['highest_frequency_hz']), (10, 20000))
        self.assertEqual((report['min_correction_db'], report['max_correction_db']), (-1.5, 3))

    def test_separators(self):
        for separator in (' ', '\t', ',', ', ', ' , ', '    ', '\t,\t'):
            with self.subTest(separator=separator):
                report = parse(f'20{separator}-1\n20000{separator}2\n')
                self.assertEqual((report['status'], report['min_correction_db']), ('pass', -1))

    def test_comments(self):
        for mark in '#*";':
            with self.subTest(mark=mark):
                self.assertEqual(parse(f'{mark} 5 5\n20 0\n  {mark}100 zz\n20000 0\n')['point_count'], 2)
                self.assertTrue(parse(f'{mark} 5 5\n20 0\n  {mark}100 zz\n20000 0\n')['ok'])

    def test_blank_lines_and_line_ends(self):
        for end in ('\n', '\r\n', '\r', '\n\n', '\r\n \t\r\n'):
            with self.subTest(end=end):
                report = parse(end.join(('', '20 0', '1000 1', '20000 0', '')))
                self.assertEqual((report['status'], report['point_count']), ('pass', 3))

    def test_byte_order_mark(self):
        self.assertEqual(parse('\ufeff20 0\n20000 0')['point_count'], 2)
        self.assertEqual(parse('\ufeff* title\n20 0\n20000 0')['status'], 'pass')

    def test_headers_come_first_only(self):
        self.assertEqual(parse('Frequency, dB\nfrom the maker\n20 0\n20000 0')['status'], 'pass')
        report = parse('20 0\nFrequency, dB\n20000 0')
        self.assertEqual((report['ok'], report['point_count']), (False, 3))
        self.assertIn('line 2', report['violations'][0])

    def test_sens_factor_lines(self):
        for line in ('Sens Factor =-1.378dB, SERNO: 0000000', '"Sens Factor =1dB"', '1 SENS FACTOR 2'):
            with self.subTest(line=line):
                self.assertEqual(parse(f'20 0\n{line}\n20000 0')['point_count'], 2)
                self.assertTrue(parse(f'{line}\n20 0\n20000 0')['ok'])

    def test_malformed_rows(self):
        for row in ('100', '100 0 0', '100,', '100,,0', '100 zz', '1OO 0', '100;0', '0x64 0', '1_00 0', '100 --1',
                    '100 ' + '1' * 41, '\u0661\u0660\u0660 0'):
            with self.subTest(row=row):
                report = parse(f'20 0\n{row}\n20000 0')
                self.assertEqual((report['ok'], report['point_count'], report['valid_point_count']), (False, 3, 2))
                self.assertIn('line 2', report['violations'][0])

    def test_a_malformed_first_row_is_no_header(self):
        self.assertFalse(parse('10 0 90\n20 0\n20000 0')['ok'])

    def test_nan_and_infinity(self):
        for row in ('100 nan', 'NaN 0', '100 inf', '100 -Infinity', 'inf 0', '100 1e999'):
            with self.subTest(row=row):
                report = parse(f'20 0\n{row}\n20000 0')
                self.assertEqual((report['ok'], status(report, 'format')), (False, 'fail'))
                self.assertIn('NaN or an infinity', report['violations'][0])

    def test_number_forms(self):
        report = parse('+2.0e1 -.5\n2E4 1.\n')
        self.assertEqual((report['status'], report['lowest_frequency_hz'], report['min_correction_db']),
                         ('pass', 20, -0.5))

    def test_empty_or_comments_only(self):
        for text in ('', '\n\n', '# nothing', 'just a title', '\ufeff'):
            with self.subTest(text=text):
                report = parse(text)
                self.assertEqual((report['ok'], report['point_count']), (False, 0))

    def test_one_row(self):
        self.assertFalse(parse('1000 0')['ok'])

    def test_order_range_and_size_of_the_values(self):
        for row, name in (('20 0', 'frequencies'), ('10 0', 'frequencies'), ('0 0', 'frequencies'),
                          ('97000 0', 'frequencies'), ('100 20.5', 'corrections')):
            with self.subTest(row=row):
                self.assertEqual(status(parse(f'20 0\n{row}\n20000 0'), name), 'fail')

    def test_oversized(self):
        self.refuses(sa.validate_mic_calibration, {'text': '#' * (512 * 1024 + 1)}, 'too_large')
        self.refuses(sa.validate_mic_calibration, {'text': '1 0\n' * 10001}, 'too_large')


class CalibrationOptionTests(Case):
    def test_orientation(self):
        for orientation, use, expected in (('0deg', 'on_axis_speaker', 'pass'), ('90deg', 'on_axis_speaker', 'warn'),
                                           ('90deg', 'room_omni', 'pass'), ('0deg', 'room_omni', 'warn')):
            with self.subTest(orientation=orientation, use=use):
                report = calibrate(orientation=orientation, measurement_type=use)
                self.assertEqual((report['ok'], report['status'], status(report, 'orientation')),
                                 (True, expected, expected))
                self.assertEqual(report['expected_orientation'], '0deg' if use == 'on_axis_speaker' else '90deg')

    def test_missing_orientation_is_skipped(self):
        for changes in ({}, {'orientation': '0deg'}, {'measurement_type': 'room_omni'}, {'orientation': None}):
            with self.subTest(changes=changes):
                report = calibrate(**changes)
                self.assertEqual((report['status'], status(report, 'orientation')), ('pass', 'skipped'))

    def test_bad_choices(self):
        for name in ('orientation', 'measurement_type'):
            for bad in ('', '0', '45deg', 0, True, NAN, ['0deg']):
                with self.subTest(name=name, bad=bad):
                    self.refuses(sa.validate_mic_calibration, {**FULL, name: bad})

    def test_spl_offset(self):
        for offset, expected in ((0, 'pass'), (20, 'pass'), (-20, 'pass'), (20.1, 'warn'), (-94, 'warn'), (200, 'warn')):
            with self.subTest(offset=offset):
                report = calibrate(spl_calibrator_offset_db=offset)
                self.assertEqual((report['ok'], status(report, 'spl_offset')), (True, expected))
                self.assertEqual(report['spl_calibrator_offset_db'], offset)
        self.assertEqual(status(calibrate(), 'spl_offset'), 'skipped')

    def test_spl_offset_validation(self):
        self.refuses_numbers(sa.validate_mic_calibration, FULL, {'spl_calibrator_offset_db': (-200, 200)})

    def test_both_or_neither_source(self):
        self.refuses(sa.validate_mic_calibration, {'points': POINTS, 'text': TEXT}, 'conflicting_fields')
        self.refuses(sa.validate_mic_calibration, {}, 'missing_field')
        self.refuses(sa.validate_mic_calibration, {'points': None, 'text': None}, 'missing_field')
        self.assertTrue(sa.validate_mic_calibration({'points': POINTS, 'text': None})['ok'])

    def test_wrong_type_of_the_source(self):
        for payload in ({'points': '20 0'}, {'points': {}}, {'points': 5}, {'text': 5}, {'text': ['20 0']},
                        {'text': True}, {'text': b'20 0'}):
            with self.subTest(payload=payload):
                self.refuses(sa.validate_mic_calibration, payload)

    def test_unknown_field(self):
        self.refuses(sa.validate_mic_calibration, {**FULL, 'path': '/x'}, 'unknown_field', 'path')


class ReportTests(Case):
    def test_the_statuses(self):
        for index, expected in enumerate(STATUSES):
            with self.subTest(index=index):
                report = plan(index)[2]
                self.assertEqual((report['status'], report['ok']), (expected, expected != 'fail'))

    def test_read_only_flags(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            for report in (result, audit(function, payload, result), sa.audit_sweep_plan(None, None)):
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)
                self.assertIn('Read-only', report['safety_note'])

    def test_deterministic_and_plain_json(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            with self.subTest(index=index):
                self.assertEqual(json.dumps(getattr(sa, function)(payload)), json.dumps(result))
                self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
                checked = audit(function, payload, result)
                self.assertEqual(json.loads(json.dumps(checked, allow_nan=False)), checked)

    def test_status_follows_the_checks(self):
        for index in range(len(PLANS)):
            report = plan(index)[2]
            found = {item['status'] for item in report['checks']}
            self.assertEqual(report['status'], 'fail' if 'fail' in found else 'warn' if 'warn' in found else 'pass')
            self.assertEqual(bool(report['violations']), 'fail' in found)
            self.assertEqual(bool(report['warnings']), 'warn' in found)

    def test_results_share_nothing(self):
        first = sweep()
        first['inputs']['mode'] = 'x'
        first['checks'].clear()
        self.assertEqual(sweep()['inputs']['mode'], 'measurement')
        self.assertTrue(sweep()['checks'])


class AuditTests(Case):
    def test_genuine_results(self):
        for index, expected in enumerate(STATUSES):
            with self.subTest(index=index):
                function, payload, result = plan(index)
                report = audit(function, payload, result)
                self.assertTrue(report['ok'], report['errors'])
                self.assertEqual((report['kind'], report['audited_function']), ('audit', function))
                self.assertEqual((report['recomputed_ok'], report['recomputed_status']), (result['ok'], result['status']))
                self.assertEqual(report['status'], 'pass' if expected == 'pass' else 'warn')
                self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)

    def test_after_a_json_round_trip(self):
        for index in range(len(PLANS)):
            inputs, result = json.loads(json.dumps([{'function': PLANS[index][0], 'payload': PLANS[index][1]},
                                                    plan(index)[2]]))
            self.assertTrue(sa.audit_sweep_plan(inputs, result)['ok'])

    def test_whole_numbers_may_lose_their_point(self):
        function, payload, result = plan(0)
        result['base_snr_db'], result['inputs']['sweep_level_dbfs'] = 30, -18
        self.assertTrue(audit(function, payload, result)['ok'])

    def test_the_arguments_are_not_changed(self):
        function, payload, result = plan(2)
        before = copy.deepcopy((payload, result))
        audit(function, payload, result)
        self.assertEqual((payload, result), before)

    def test_every_top_level_field(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            for name in result:
                with self.subTest(index=index, name=name):
                    self.assertFalse(audit(function, payload, {**result, name: altered(result[name])})['ok'])
                    self.assertFalse(audit(function, payload, without(result, name))['ok'])

    def test_every_nested_value(self):
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            for path, value in spots(result):
                with self.subTest(index=index, path=path):
                    changed = copy.deepcopy(result)
                    put(changed, path, altered(value))
                    self.assertFalse(audit(function, payload, changed)['ok'])
                    changed = copy.deepcopy(result)
                    remove(changed, path)
                    self.assertFalse(audit(function, payload, changed)['ok'])

    def test_wrong_types_of_every_value(self):
        for index in (0, 6, 7):
            function, payload, result = plan(index)
            for path, value in spots(result):
                for bad in (NAN, INF, True, [], {}, object()):
                    if value is bad or type(value) is type(bad) and value == bad:
                        continue
                    with self.subTest(index=index, path=path, bad=repr(bad)[:20]):
                        changed = copy.deepcopy(result)
                        put(changed, path, bad)
                        self.assertFalse(audit(function, payload, changed)['ok'])

    def test_which_check_finds_it(self):
        function, payload, result = plan(0)
        for changes, name in (({'kind': 'x'}, 'structure'), ({'extra': 1}, 'structure'), ({'applied': True}, 'read_only'),
                              ({'inputs': {**result['inputs'], 'averages': 2}}, 'structure'),
                              ({'effective_snr_db': 50.0}, 'figures'), ({'warnings': ['x']}, 'verdict')):
            with self.subTest(changes=changes):
                report = audit(function, payload, {**result, **changes})
                self.assertEqual([item['name'] for item in report['checks'] if item['status'] == 'fail'], [name])

    def test_read_only_flags(self):
        for index in (0, 5, 7):
            function, payload, result = plan(index)
            for flag in ('applied', 'live_sound_changed'):
                for bad in (True, 0, None, 'false', []):
                    with self.subTest(index=index, flag=flag, bad=bad):
                        report = audit(function, payload, {**result, flag: bad})
                        self.assertEqual((report['ok'], status(report, 'read_only')), (False, 'fail'))
                report = audit(function, payload, without(result, flag))
                self.assertEqual((report['ok'], status(report, 'read_only')), (False, 'fail'))

    def test_a_hidden_applied_flag(self):
        function, payload, result = plan(0)
        result['checks'][0]['applied'] = True
        self.assertEqual(status(audit(function, payload, result), 'read_only'), 'fail')

    def test_a_disguised_level_above_the_ceiling(self):
        for index, quiet in ((2, -12), (3, -20)):
            function, payload, honest = plan(index)
            forged = sa.plan_measurement_sweep({**payload, 'sweep_level_dbfs': quiet})
            self.assertTrue(forged['ok'])
            forged['inputs']['sweep_level_dbfs'] = float(payload['sweep_level_dbfs'])
            for claim in (forged, {**honest, 'ok': True}, {**honest, 'status': 'pass'},
                          {**honest, 'ok': True, 'status': 'pass', 'violations': []}, {'ok': True}):
                with self.subTest(index=index, claim=str(claim)[:80]):
                    report = audit(function, payload, claim)
                    self.assertEqual((report['ok'], status(report, 'ceiling')), (False, 'fail'))

    def test_the_ceiling_is_checked_without_the_planner(self):
        function, payload, honest = plan(2)
        lying = {**honest, 'ok': True, 'status': 'pass'}
        with mock.patch.dict(sa._FUNCTIONS, {function: lambda payload: copy.deepcopy(lying)}):
            report = audit(function, payload, lying)
        self.assertEqual((report['ok'], status(report, 'ceiling')), (False, 'fail'))

    def test_an_honest_level_above_the_ceiling(self):
        for index in (2, 3):
            report = audit(*plan(index))
            self.assertEqual((report['ok'], report['status'], report['recomputed_ok']), (True, 'warn', False))
            self.assertEqual(status(report, 'ceiling'), 'pass')
            self.assertTrue(any(text.startswith('Stated risk: The sweep level') for text in report['warnings']))

    def test_results_without_a_level_skip_the_ceiling(self):
        for index in (5, 7):
            self.assertEqual(status(audit(*plan(index)), 'ceiling'), 'skipped')

    def test_mismatched_function_or_payload(self):
        for one in range(len(PLANS)):
            for two in range(len(PLANS)):
                if one != two:
                    with self.subTest(one=one, two=two):
                        self.assertFalse(audit(*PLANS[one], plan(two)[2])['ok'])
        self.assertFalse(audit('plan_reflection_gate', SWEEP, sweep())['ok'])

    def test_unknown_function(self):
        for bad in ('audit_sweep_plan', 'open', '', None, 1, True, ['plan_reflection_gate'], {}):
            with self.subTest(bad=bad):
                report = audit(bad, SWEEP, sweep())
                self.assertEqual((report['ok'], report['audited_function']), (False, None))
                self.assertIsNone(report['recomputed_ok'])

    def test_bad_inputs_object(self):
        good = {'function': PLANS[0][0], 'payload': SWEEP}
        for bad in (without(good, 'function'), without(good, 'payload'), {**good, 'more': 1}, {**good, 'payload': []},
                    {**good, 'payload': {}}, {**good, 'payload': {**SWEEP, 'averages': 0}}, SWEEP):
            with self.subTest(bad=bad):
                self.assertFalse(sa.audit_sweep_plan(bad, sweep())['ok'])

    def test_bad_levels_in_the_payload(self):
        for bad in (*NOT_NUMBERS, None):
            with self.subTest(bad=str(bad)[:20]):
                self.assertFalse(audit(PLANS[0][0], {**SWEEP, 'sweep_level_dbfs': bad}, sweep())['ok'])

    def test_junk_never_raises(self):
        for one in JUNK:
            for two in (*JUNK, sweep()):
                with self.subTest(one=repr(one)[:20], two=repr(two)[:20]):
                    report = sa.audit_sweep_plan(one, two)
                    self.assertIs(report['ok'], False)
                    self.assertEqual(report['status'], 'fail')
                    self.assertTrue(report['errors'])
                    self.assertEqual([item['name'] for item in report['checks']], AUDIT_CHECKS)

    def test_cyclic_deep_and_oversized(self):
        cycle, ring, deep = {}, [], []
        cycle['checks'] = cycle
        ring.append(ring)
        for _ in range(5000):
            deep = [deep]
        for bad in (cycle, ring, deep, [0] * 50000, 'x' * 600000, ['x' * 500000] * 5, 1 << 5000):
            with self.subTest(bad=type(bad)):
                self.assertFalse(audit(PLANS[0][0], SWEEP, {**sweep(), 'checks': bad})['ok'])
                self.assertFalse(audit(PLANS[0][0], bad, sweep())['ok'])
                self.assertFalse(sa.audit_sweep_plan(bad, bad)['ok'])

    def test_an_unexpected_error_fails_closed(self):
        with mock.patch.dict(sa._FUNCTIONS, {PLANS[0][0]: mock.Mock(side_effect=RuntimeError('secret'))}):
            report = audit(*PLANS[0], sweep())
        self.assertFalse(report['ok'])
        self.assertIn('RuntimeError', report['errors'][0])
        self.assertNotIn('secret', json.dumps(report))

    def test_a_calibration_with_nan_points_cannot_be_audited(self):
        payload = {'points': [[20, NAN], [20000, 0]]}
        self.assertFalse(audit('validate_mic_calibration', payload, sa.validate_mic_calibration(payload))['ok'])
        payload = {'text': '20 nan\n20000 0'}
        report = audit('validate_mic_calibration', payload, sa.validate_mic_calibration(payload))
        self.assertEqual((report['ok'], report['recomputed_ok']), (True, False))

    def test_the_largest_calibration_can_be_audited(self):
        payload = {'points': [[1 + index, 0] for index in range(10000)]}
        self.assertTrue(audit('validate_mic_calibration', payload, sa.validate_mic_calibration(payload))['ok'])

    def test_errors_equal_violations(self):
        function, payload, result = plan(0)
        report = audit(function, payload, {**result, 'duration_s': 1.0})
        self.assertEqual(report['errors'], report['violations'])
        self.assertIn('duration_s: does not match the recomputed 5.461333', report['errors'][0])


class PurityTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_the_standard_library_is_imported(self):
        names = set()
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                self.fail(f'unexpected import from {node.module}')
        self.assertEqual(names, {'json', 'math', 're'})
        self.assertLessEqual(names, set(sys.stdlib_module_names))

    def test_no_name_that_reaches_outside(self):
        names = {node.id for node in ast.walk(self.TREE) if isinstance(node, ast.Name)}
        names |= {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)}
        self.assertFalse(names & {'open', 'socket', 'subprocess', 'os', 'sys', 'exec', 'eval', '__import__', 'print',
                                  'input', 'environ', 'urlopen', 'Path', 'write', 'write_text', 'system'})

    def test_nothing_is_opened_while_it_runs(self):
        with mock.patch('builtins.open') as opened, mock.patch('socket.socket') as connected, \
                mock.patch('subprocess.Popen') as started:
            for index in range(len(PLANS)):
                self.assertTrue(audit(*plan(index))['ok'])
        for used in (opened, connected, started):
            used.assert_not_called()


class DocumentationTests(Case):
    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.exists() else ''

    def test_the_page_exists(self):
        self.assertTrue(self.TEXT.startswith('# Sweep advisor\n'))

    def test_the_examples_print_what_the_page_shows(self):
        examples = re.findall(r'```python\n(.*?)```\n\n```text\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(examples), 5)
        self.assertEqual(self.TEXT.count('```python'), 5)
        for code, expected in examples:
            with self.subTest(code=code[:200]):
                printed = io.StringIO()
                with contextlib.redirect_stdout(printed):
                    exec(compile(code, str(PAGE), 'exec'), {})
                self.assertEqual(printed.getvalue(), expected)

    def test_every_public_function_with_its_signature(self):
        public = {node.name for node in self.tree() if not node.name.startswith('_')}
        functions = {*sa._FUNCTIONS, 'audit_sweep_plan', 'error_payload'}
        self.assertEqual(public, {*functions, 'SweepAdvisorError'})
        for name in functions:
            with self.subTest(name=name):
                self.assertIn(f'`{name}{inspect.signature(getattr(sa, name))}`', self.TEXT)

    @staticmethod
    def tree():
        return [node for node in PurityTests.TREE.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))]

    def test_the_ceilings_and_the_safety_rules(self):
        for text in ('| `measurement` | -12 dBFS |', '| `identify` | -20 dBFS |', 'It is read-only', 'Start quiet',
                     'Protect your ears', '"applied": false', '"live_sound_changed": false',
                     '109 / driver diameter in m', '10 * log10(T) + 10 * log10(averages)'):
            with self.subTest(text=text):
                self.assertIn(text, self.TEXT)

    def test_the_limits(self):
        for name, (low, high) in {**SWEEP_LIMITS, **COUNT_LIMITS, **GATE_LIMITS}.items():
            with self.subTest(name=name):
                rows = [row for row in self.TEXT.splitlines() if row.startswith('| `') and f'`{name}`' in row]
                self.assertTrue(any(f'{low} to {high}' in row for row in rows), rows)

    def test_the_calculated_tables(self):
        for samples in (65536, 131072, 262144, 524288, 1048576):
            gains = [sweep(sweep_length_samples=samples, averages=count) for count in (1, 2, 4, 8)]
            self.assertIn(f"| {samples} | {gains[0]['duration_s']:.2f} | "
                          f"{' | '.join(format(item['processing_gain_db'], '.1f') for item in gains)} |", self.TEXT)
        for driver in (100, 130, 165, 200, 300, 380, 460):
            self.assertIn(f"| {driver} | {gate(driver_diameter_mm=driver)['f_splice_hz']:.0f} |", self.TEXT)
        for height in (0.5, 0.8, 1.2, 1.5):
            report = gate(speaker_height_m=height, mic_height_m=height, ceiling_height_m=6, nearest_side_wall_m=5)
            self.assertEqual(report['first_reflection_surface'], 'floor')
            self.assertIn(f"| {height} | {report['t_gate_ms']:.2f} | {report['f_min_gated_hz']:.0f} | "
                          f"{report['f_min_high_resolution_hz']:.0f} |", self.TEXT)

    def test_every_name_is_described(self):
        names = {'pass', 'warn', 'fail', 'skipped', 'invalid_argument', 'unknown_field', 'missing_field',
                 'conflicting_fields', 'too_large', 'SweepAdvisorError', 'longer_sweep', 'more_averages',
                 'longer_sweep_and_more_averages', 'floor', 'ceiling', 'side_wall', 'freq_hz', 'correction_db'}
        for index in range(len(PLANS)):
            function, payload, result = plan(index)
            for report in (result, audit(function, payload, result)):
                names |= {report['kind'], *payload, *(item['name'] for item in report['checks'])}
                names |= {key for path, _ in spots(report) for key in path if isinstance(key, str)}
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', self.TEXT)

    def test_links_point_to_existing_targets(self):
        def anchors(text):
            return {re.sub(r'[^\w -]', '', line.lstrip('# ').lower()).replace(' ', '-')
                    for line in text.splitlines() if line.startswith('#')}
        targets = re.findall(r'\]\(([^)]+)\)', self.TEXT)
        self.assertTrue(targets)
        for target in targets:
            with self.subTest(target=target):
                name, _, anchor = target.partition('#')
                path = PAGE.parent / name if name else PAGE
                self.assertTrue(path.is_file())
                if anchor:
                    self.assertIn(anchor, anchors(path.read_text(encoding='utf-8')))

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'sweep_advisor.py'"), 1)
        self.assertIn("    'open_door_advisor.py',\n    'sweep_advisor.py',\n", text)


if __name__ == '__main__':
    unittest.main()
