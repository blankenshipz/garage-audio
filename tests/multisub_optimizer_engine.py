"""The multi-subwoofer engine: room modes, metrics, optimizer, safety limits, CamillaDSP output and command line.

Synthetic only: nothing here opens a device or a network socket, and all rooms are made up. ``each`` turns one test into
a method for every case, so that a failure names its case. Run it with
PYTHONPATH=. python3 -B tests/multisub_optimizer_engine.py.
"""
import ast
import cmath
import contextlib
import copy
import dataclasses
import functools
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config, dsp_linter
from garage_audio import multisub_optimizer_engine as ms

MODULE = ROOT / 'garage_audio/multisub_optimizer_engine.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '1', 'empty': '',
               'null': None, 'list': [1], 'object': {}, 'complex': 1j, 'huge': 10 ** 400}
FAILING = ('unsafe_delay_fail', 'positive_gain_fail')
SAFE = tuple(name for name in ms.PRESETS if name not in FAILING)
EVERY = tuple(ms.PRESETS)
DIMENSIONS = (6.0, 5.0, 2.5)
ROOM = ms.Room(DIMENSIONS)


def each(cases):
    """Mark a test that runs once for every case: a dict of label to value, or a list of values."""
    cases = cases if isinstance(cases, dict) else {str(case): case for case in cases}

    def mark(method):
        method.cases = cases
        return method
    return mark


def expand(cls):
    for name, method in list(vars(cls).items()):
        for number, (label, case) in enumerate(getattr(method, 'cases', {}).items()):
            def test(self, method=method, case=case):
                method(self, case)
            test.__doc__ = method.__doc__
            full = f"{name}_{number:02d}_{re.sub(r'[^A-Za-z0-9]+', '_', label)}"
            assert not hasattr(cls, full), full
            setattr(cls, full, test)
        if hasattr(method, 'cases'):
            delattr(cls, name)
    return cls


def base(**changes):
    """A small safe setup as a dict."""
    return {'name': 'test', 'room': {'dimensions_m': list(DIMENSIONS), 'rt60_s': 0.5},
            'subs': [{'position_m': [0.3, 0.4, 0.3]}, {'position_m': [5.6, 4.5, 0.4]}],
            'seats': [{'position_m': [3.0, 2.0, 1.2]}, {'position_m': [4.0, 3.5, 1.4]},
                      {'position_m': [2.0, 1.2, 1.1]}], 'freq_step_hz': 5.0, **changes}


def with_sub(**changes):
    """``base`` with changes to its second sub."""
    setup = base()
    setup['subs'][1].update(changes)
    return setup


def ported(tuning=30.0, highpass=21.0, **more):
    values = {'enclosure': 'ported'}
    if tuning is not None:
        values['port_tuning_hz'] = tuning
    if highpass is not None:
        values['subsonic_hpf'] = {'freq_hz': highpass, **more}
    return with_sub(**values)


def _second(setup, **changes):
    """A Setup with changes to its second sub, past ``parse_setup``."""
    return dataclasses.replace(setup, subs=(setup.subs[0], dataclasses.replace(setup.subs[1], **changes)))


def array(count):
    """``base`` with this many subs."""
    places = ([0.3, 0.4, 0.3], [5.6, 4.5, 0.4], [0.4, 4.6, 0.3], [5.7, 0.3, 0.5])
    return base(subs=[{'position_m': place} for place in places[:count]])


@functools.lru_cache(maxsize=None)
def _optimized(text):
    return ms.optimize_multisub_array(json.loads(text))


def optimized(setup):
    """The report for a preset or a dict. Do not change it: it is shared."""
    return _optimized(json.dumps(setup))


class Case(unittest.TestCase):
    def refused(self, function, *args, code=None, **kwargs):
        with self.assertRaises(ms.MultisubEngineError) as caught:
            function(*args, **kwargs)
        self.assertNotIsInstance(caught.exception, ms.UnsafeSetupError)
        if code:
            self.assertEqual(caught.exception.code, code)
        return caught.exception.message

    def fails(self, setup, check):
        """The setup is a FAIL because of just this check."""
        report = ms.check_safety(setup)
        self.assertEqual((report['verdict'], report['ok']), ('FAIL', False))
        self.assertEqual([item['name'] for item in report['checks'] if item['status'] == 'FAIL'], [check])
        self.assertTrue(report['violations'])
        with self.assertRaises(ms.UnsafeSetupError):
            ms.build_camilladsp_config(setup)
        return ' '.join(report['violations'])

    def passes(self, setup):
        report = ms.check_safety(setup)
        self.assertEqual((report['verdict'], report['violations']), ('PASS', []))


# ---- physics -------------------------------------------------------------------------------------
@expand
class ModeTests(Case):
    @each({'length': ((1, 0, 0), 343 / 12), 'width': ((0, 1, 0), 34.3), 'height': ((0, 0, 1), 68.6),
           'second_length': ((2, 0, 0), 343 / 6), 'tangential': ((1, 1, 0), math.hypot(343 / 12, 34.3)),
           'oblique': ((1, 1, 1), math.sqrt((343 / 12) ** 2 + 34.3 ** 2 + 68.6 ** 2)), 'even_pressure': ((0, 0, 0), 0)})
    def test_frequency(self, case):
        self.assertAlmostEqual(ms.mode_frequency(case[0], DIMENSIONS), case[1], places=9)

    def test_list_is_sorted_and_complete(self):
        modes = ms.room_modes(DIMENSIONS, 100.0)
        self.assertEqual(modes[0], (0.0, (0, 0, 0)))
        self.assertEqual(list(modes), sorted(modes))
        wanted = {(x, y, z) for x in range(9) for y in range(9) for z in range(9)
                  if ms.mode_frequency((x, y, z), DIMENSIONS) <= 100}
        self.assertEqual({indices for _, indices in modes}, wanted)

    def test_ceiling_is_far_above_the_band(self):
        self.assertGreaterEqual(ms.MODE_CEILING_HZ, 2 * ms.BAND_HZ[1])

    @each({'corner': ((0, 0, 0), 1), 'far_corner_even': ((6, 5, 2.5), -1), 'middle_is_a_node': ((3, 0, 0), 0),
           'quarter': ((1.5, 0, 0), math.sqrt(0.5))})
    def test_shape_of_the_first_length_mode(self, case):
        self.assertAlmostEqual(ms.mode_shape((1, 0, 0), DIMENSIONS, case[0]), case[1])

    def test_shapes_agree_with_the_single_one(self):
        point = (1.1, 2.3, 0.7)
        for (_, indices), value in zip(ms.room_modes(DIMENSIONS), ms._shapes(ROOM, point)):
            self.assertAlmostEqual(value, ms.mode_shape(indices, DIMENSIONS, point), places=12)

    @each([(0.3, 30), (0.5, 40), (1.0, 60), (2.0, 100)])
    def test_zeta_from_rt60(self, case):
        """A mode decays with exp(-zeta omega t), which has to be 60 dB down after the reverberation time."""
        rt60, freq = case
        decay = math.exp(-ms.zeta_from_rt60(rt60, freq) * 2 * math.pi * freq * rt60)
        self.assertAlmostEqual(20 * math.log10(decay), -60, places=9)


PAIRS = {'corner_to_seat': ((0.3, 0.3, 0.3), (4.0, 3.1, 1.2)), 'wall_to_seat': ((3.0, 0.1, 0.4), (2.2, 4.0, 1.5)),
         'middle': ((3.0, 2.5, 1.25), (1.0, 1.0, 1.0)), 'exact_corners': ((0, 0, 0), (6.0, 5.0, 2.5))}


@expand
class GreenTests(Case):
    @each({f'{label}_{freq}': (pair, freq) for label, pair in PAIRS.items() for freq in (20, 43.7, 80, 120)})
    def test_reciprocity(self, case):
        (first, second), freq = case
        self.assertAlmostEqual(ms.greens_function(ROOM, first, second, freq),
                               ms.greens_function(ROOM, second, first, freq), places=12)

    @each({'length': 0, 'width': 1, 'height': 2})
    def test_mirror_symmetry(self, axis):
        """Mirroring both places at the middle of the room changes nothing."""
        def mirror(point):
            return tuple(size - at if index == axis else at
                         for index, (at, size) in enumerate(zip(point, DIMENSIONS)))
        first, second = PAIRS['corner_to_seat']
        for freq in (25, 61, 118):
            self.assertAlmostEqual(ms.greens_function(ROOM, first, second, freq),
                                   ms.greens_function(ROOM, mirror(first), mirror(second), freq), places=9)

    @each([20.0, 28.6, 57.0, 99.0])
    def test_agrees_with_the_formula(self, freq):
        """Worked out here again, mode by mode."""
        listener, source = PAIRS['corner_to_seat']
        room, total = ms.Room(DIMENSIONS, None, 0.03), 0j
        for x in range(12):
            for y in range(10):
                for z in range(6):
                    mode = 171.5 * math.sqrt((x / 6) ** 2 + (y / 5) ** 2 + (z / 2.5) ** 2)
                    if mode > ms.MODE_CEILING_HZ:
                        continue
                    shape = 1.0
                    for at in (listener, source):
                        shape *= (math.cos(x * math.pi * at[0] / 6) * math.cos(y * math.pi * at[1] / 5)
                                  * math.cos(z * math.pi * at[2] / 2.5))
                    weight = 2 ** ((x > 0) + (y > 0) + (z > 0))
                    total += weight * shape / complex(mode ** 2 - freq ** 2, 2 * 0.03 * mode * freq)
        total *= 343 ** 2 / (math.pi * 75)
        self.assertAlmostEqual(ms.greens_function(room, listener, source, freq), total, places=9)

    def test_below_the_first_mode_the_pressure_is_even(self):
        """Then the room is a closed vessel: the same level everywhere, of the mode (0, 0, 0) alone."""
        room = ms.Room((1.6, 1.6, 1.6), None, 0.01)
        even = 343 ** 2 / (math.pi * 1.6 ** 3) / 5 ** 2
        for point in ((0.1, 0.2, 0.3), (1.5, 1.0, 0.9)):
            self.assertAlmostEqual(abs(ms.greens_function(room, point, (0.4, 1.2, 0.8), 5)) / even, 1, delta=0.02)

    def test_near_a_source_it_is_like_the_free_field(self):
        """0 dB is the free-field level at 1 m; a well damped big room comes near to it."""
        room = ms.Room((14, 13, 8), 0.12)
        for freq in (70, 100):
            value = abs(ms.greens_function(room, (7.9, 6.4, 4.1), (6.7, 6.4, 4.1), freq))
            self.assertAlmostEqual(20 * math.log10(value * 1.2), 0, delta=3)

    @each({'length': (1, 0, 0), 'width': (0, 1, 0), 'length_width': (1, 1, 0), 'second_length': (2, 0, 0)})
    def test_peak_at_an_eigenmode(self, indices):
        """From corner to opposite corner, the level is higher at a mode than 3 Hz beside it."""
        room, mode = ms.Room(DIMENSIONS, None, 0.005), ms.mode_frequency(indices, DIMENSIONS)
        level = [abs(ms.greens_function(room, (0, 0, 0), DIMENSIONS, mode + shift)) for shift in (-3, 0, 3)]
        self.assertGreater(level[1], 2 * max(level[0], level[2]))

    def test_no_peak_from_a_node(self):
        """A sub in the middle of the length does not drive the first length mode."""
        room, mode = ms.Room(DIMENSIONS, None, 0.003), ms.mode_frequency((1, 0, 0), DIMENSIONS)
        corner = abs(ms.greens_function(room, (0, 0, 0), (0, 0, 0), mode))
        middle = abs(ms.greens_function(room, (0, 0, 0), (3, 0, 0), mode))
        self.assertGreater(corner, 10 * middle)

    @each([(0.2, 0.4), (0.4, 0.8), (0.8, 1.6), (1.6, 5.0)])
    def test_longer_reverberation_has_a_higher_peak(self, case):
        mode = ms.mode_frequency((1, 0, 0), DIMENSIONS)
        short, long = (abs(ms.greens_function(ms.Room(DIMENSIONS, rt60), (0, 0, 0), (0, 0, 0), mode)) for rt60 in case)
        self.assertGreater(long, short)

    @each([(0.01, 0.02), (0.02, 0.05), (0.05, 0.2)])
    def test_more_zeta_has_a_lower_peak(self, case):
        mode = ms.mode_frequency((0, 1, 0), DIMENSIONS)
        low, high = (abs(ms.greens_function(ms.Room(DIMENSIONS, None, zeta), (0, 0, 0), (0, 0, 0), mode))
                     for zeta in case)
        self.assertGreater(low, high)

    def test_rt60_equals_its_zeta_at_the_mode(self):
        mode = 34.3
        self.assertAlmostEqual(ms._bandwidth(ms.Room(DIMENSIONS, 0.7), mode),
                               ms._bandwidth(ms.Room(DIMENSIONS, None, ms.zeta_from_rt60(0.7, mode)), mode))

    def test_damping_absorbs(self):
        """At its own place a source meets a resistance that is not negative: the damping takes energy, never gives."""
        for freq in range(20, 121, 5):
            self.assertLess(ms.greens_function(ROOM, (1, 1, 1), (1, 1, 1), freq).imag, 0)


@expand
class GridTests(Case):
    @each([0.5, 0.7, 1.0, 2.0, 3.0, 5.0])
    def test_bounds(self, step):
        grid = ms.frequency_grid(step)
        self.assertEqual((grid[0], grid[-1]), (20.0, 120.0))
        steps = [second - first for first, second in zip(grid, grid[1:])]
        self.assertGreater(min(steps), 0)
        self.assertLessEqual(max(steps), step + 1e-5)

    def test_default(self):
        self.assertEqual(len(ms.frequency_grid()), 51)

    @each({**NOT_NUMBERS, 'zero': 0, 'too_fine': 0.4, 'too_coarse': 6, 'negative': -1})
    def test_refused(self, step):
        self.refused(ms.frequency_grid, step)


@expand
class ArrayTests(Case):
    def test_sum_is_the_formula(self):
        setup = ms.parse_setup(base())
        settings = [ms.Settings(3.0, -1, -4.0), ms.Settings(7.5, 1, 0.0)]
        freqs = (20.0, 55.0, 120.0)
        got = ms.seat_pressures(setup, settings, freqs)
        for seat, row in zip(setup.seats, got):
            for freq, value in zip(freqs, row):
                wanted = sum(10 ** (item.gain_db / 20) * item.polarity
                             * ms.greens_function(setup.room, seat.position_m, sub.position_m, freq)
                             * cmath.exp(-2j * math.pi * freq * item.delay_ms / 1000)
                             for sub, item in zip(setup.subs, settings))
                self.assertAlmostEqual(value, wanted, places=9)

    def test_equal_and_opposite_subs_cancel(self):
        setup = base(subs=[{'position_m': [1, 1, 1]}, {'position_m': [1, 1, 1], 'polarity': -1}])
        self.assertTrue(all(abs(value) < 1e-9 for row in ms.seat_pressures(setup) for value in row))
        report = ms.evaluate_multisub_array(setup)
        json.dumps(report, allow_nan=False)

    def test_two_equal_subs_add_6_db(self):
        one, two = ({'position_m': [1, 1, 1], 'gain_db': gain} for gain in (0, -12))
        loud = ms.evaluate_multisub_array(base(subs=[one, one | {'name': 'b'}]))
        quiet = ms.evaluate_multisub_array(base(subs=[two, two | {'name': 'b'}]))
        difference = [part['evaluation']['metrics']['mean_level_db'] for part in (loud, quiet)]
        self.assertAlmostEqual(difference[0] - difference[1], 12, places=3)

    @each({'delay': ms.Settings(4.0, 1, 0.0), 'polarity': ms.Settings(0.0, -1, 0.0),
           'trim': ms.Settings(0.0, 1, -5.0)})
    def test_what_all_subs_share_changes_no_shape(self, extra):
        """Only differences between the subs matter, which is why the optimizer may start at 0 ms and 0 dB."""
        plain = ms.evaluate_multisub_array(base())['evaluation']['metrics']
        moved = ms.evaluate_multisub_array(base(), [extra, extra])['evaluation']['metrics']
        for name in ms.SCORE:
            self.assertAlmostEqual(plain[name], moved[name], places=3)

    @each({'normal': (ms.Settings(), 1), 'inverted': (ms.Settings(0, -1, 0), -1),
           'half': (ms.Settings(0, 1, 20 * math.log10(0.5)), 0.5), 'quarter_turn': (ms.Settings(5, 1, 0), -1j),
           'half_turn': (ms.Settings(10, 1, 0), -1)})
    def test_drive_at_50_hz(self, case):
        self.assertAlmostEqual(ms.drive(case[0], 50), case[1])

    @each({'BW1': ('ButterworthHighpass', 1, -3.0103), 'BW2': ('ButterworthHighpass', 2, -3.0103),
           'BW3': ('ButterworthHighpass', 3, -3.0103), 'BW4': ('ButterworthHighpass', 4, -3.0103),
           'LR2': ('LinkwitzRileyHighpass', 2, -6.0206), 'LR4': ('LinkwitzRileyHighpass', 4, -6.0206)})
    def test_highpass(self, case):
        kind, order, corner = case
        highpass = ms.Highpass(20.0, kind, order)
        self.assertAlmostEqual(ms._level(ms.highpass_response(highpass, 20)), corner, places=4)
        self.assertAlmostEqual(ms._level(ms.highpass_response(highpass, 0.2)), -40 * order, delta=0.1)
        self.assertLessEqual(max(abs(ms.highpass_response(highpass, freq)) for freq in range(1, 300)), 1 + 1e-9)

    @each({'none': None, 'disabled': ms.Highpass(30, enabled=False), 'zero': ms.Highpass(0)})
    def test_no_highpass(self, highpass):
        self.assertEqual(ms.highpass_response(highpass, 25), 1)

    def test_the_highpass_is_in_the_model(self):
        with_filter, without = with_sub(subsonic_hpf={'freq_hz': 40}), base()
        self.assertNotEqual(ms.seat_pressures(with_filter), ms.seat_pressures(without))

    @each([-3.0, -6.0, -12.0])
    def test_peaking(self, gain):
        notch = ms.Notch(50, 4, gain)
        self.assertAlmostEqual(ms._level(ms.peaking_response(notch, 50)), gain)
        self.assertLessEqual(max(abs(ms.peaking_response(notch, freq)) for freq in range(1, 500)), 1 + 1e-12)
        self.assertAlmostEqual(ms._level(ms.peaking_response(notch, 5000)), 0, places=2)

    def test_eq_does_not_change_the_difference_between_seats(self):
        plain, cut = (ms.evaluate_multisub_array(base(peq=peq))['evaluation']['metrics'] for peq in
                      ([], [{'freq_hz': 40, 'q': 3, 'gain_db': -6}]))
        self.assertAlmostEqual(plain['spatial_std_db'], cut['spatial_std_db'], places=3)
        self.assertNotEqual(plain['mean_peak_to_peak_db'], cut['mean_peak_to_peak_db'])

    @each([1e300, -1e300])
    def test_extreme_unsafe_settings_do_not_overflow(self, value):
        setup = base(peq=[{'freq_hz': 40, 'q': 3, 'gain_db': value}])
        setup['subs'][0].update(delay_ms=value, gain_db=value)
        report = ms.evaluate_multisub_array(setup)
        self.assertEqual(report['verdict'], 'FAIL')
        json.dumps(report, allow_nan=False)


@expand
class MetricTests(Case):
    def test_the_same_everywhere_is_perfect(self):
        metrics = ms.compute_metrics([[70.0] * 5] * 3)
        self.assertEqual(metrics, {'spatial_std_db': 0, 'mean_peak_to_peak_db': 0, 'worst_seat_null_db': 0,
                                   'bass_uniformity_score': 100, 'mean_level_db': 70})

    def test_by_hand(self):
        metrics = ms.compute_metrics([[0, 10], [4, 10]])
        self.assertEqual(metrics['spatial_std_db'], 1.0)            # 2 dB and 0 dB
        self.assertEqual(metrics['mean_peak_to_peak_db'], 8.0)      # 2 and 10 dB
        self.assertEqual(metrics['worst_seat_null_db'], 6.0)        # 0 against a mean of 6 dB
        self.assertEqual(metrics['mean_level_db'], 6.0)

    def test_one_seat_has_no_spatial_deviation(self):
        metrics = ms.compute_metrics([[60, 72, 66]])
        self.assertEqual((metrics['spatial_std_db'], metrics['mean_peak_to_peak_db']), (0, 12))

    def test_level_does_not_count(self):
        low, high = ([[value + shift for value in row] for row in ([1, 5, 3], [2, 2, 9])] for shift in (0, 40))
        low, high = ms.compute_metrics(low), ms.compute_metrics(high)
        self.assertEqual({**low, 'mean_level_db': 0}, {**high, 'mean_level_db': 0})

    @each([0, 1, 2])
    def test_score_falls_with_each_metric(self, index):
        scores = []
        for value in (0, 1, 5, 20, 80):
            values = [3.0, 10.0, 12.0]
            values[index] = value
            scores.append(ms.uniformity_score(*values))
        self.assertEqual(scores, sorted(set(scores), reverse=True))

    @each([(0, 0, 0), (6, 24, 24), (30, 100, 240), (1e3, 1e3, 1e3)])
    def test_score_is_from_0_to_100(self, values):
        self.assertTrue(0 <= ms.uniformity_score(*values) <= 100)

    def test_shares_of_the_score(self):
        self.assertAlmostEqual(sum(share for share, _ in ms.SCORE.values()), 1)

    @each({'empty': [], 'empty_row': [[]], 'uneven': [[1, 2], [1]], 'nan': [[NAN]], 'bool': [[True]]})
    def test_refused(self, levels):
        self.refused(ms.compute_metrics, levels)

    @each(EVERY)
    def test_report_agrees_with_itself(self, name):
        part = ms.evaluate_multisub_array(name)['evaluation']
        metrics, grid = part['metrics'], part['frequencies']
        self.assertEqual(len(grid['freqs_hz']), len(grid['spatial_mean_db']))
        self.assertAlmostEqual(sum(grid['spatial_std_db']) / len(grid['freqs_hz']), metrics['spatial_std_db'],
                               delta=0.01)
        self.assertAlmostEqual(max(grid['spatial_mean_db']) - min(grid['spatial_mean_db']),
                               metrics['mean_peak_to_peak_db'], delta=0.02)
        self.assertAlmostEqual(max(seat['null_depth_db'] for seat in part['seats']), metrics['worst_seat_null_db'],
                               places=3)
        for seat in part['seats']:
            self.assertEqual(len(seat['levels_db']), len(grid['freqs_hz']))
            self.assertAlmostEqual(max(seat['levels_db']), seat['peak_level_db'], delta=0.01)
            self.assertEqual(seat['levels_db'][grid['freqs_hz'].index(seat['null_freq_hz'])], min(seat['levels_db']))


# ---- optimizer -----------------------------------------------------------------------------------
@expand
class OptimizerTests(Case):
    @each(EVERY)
    def test_preset_gets_better(self, name):
        report = optimized(name)
        before, after = report['before']['metrics'], report['after']['metrics']
        self.assertTrue(report['improved'])
        self.assertGreater(after['bass_uniformity_score'], before['bass_uniformity_score'] + 1)
        self.assertLess(after['spatial_std_db'], before['spatial_std_db'] - 0.1)

    @each(EVERY)
    def test_preset_stays_within_the_limits(self, name):
        settings = optimized(name)['after']['settings']
        self.assertEqual(min(item['delay_ms'] for item in settings), 0)
        self.assertLessEqual(max(item['delay_ms'] for item in settings), 20)
        self.assertEqual(max(item['gain_db'] for item in settings), 0)
        self.assertGreaterEqual(min(item['gain_db'] for item in settings), -12)
        self.assertEqual(settings[0]['polarity'], 1)
        self.assertLessEqual({item['polarity'] for item in settings}, {1, -1})

    @each(EVERY)
    def test_preset_is_deterministic(self, name):
        setup = ms.parse_setup(name)
        first = ms._optimize(setup)
        self.assertEqual(ms._optimize.__wrapped__(setup), first)

    @each(EVERY)
    def test_preset_starts_from_the_unaligned_array(self, name):
        for item in optimized(name)['before']['settings']:
            self.assertEqual((item['delay_ms'], item['polarity'], item['gain_db']), (0, 1, 0))

    @each(EVERY)
    def test_improvement_is_the_difference(self, name):
        report = optimized(name)
        for key, value in report['improvement'].items():
            change = report['after']['metrics'][key] - report['before']['metrics'][key]
            self.assertAlmostEqual(value, -change if key in ms.SCORE else change, places=3)

    @each([2, 3, 4])
    def test_any_number_of_subs(self, count):
        report = optimized(array(count))
        self.assertEqual(len(report['after']['settings']), count)
        self.assertGreater(report['improvement']['bass_uniformity_score'], 0)
        self.assertGreaterEqual(report['improvement']['spatial_std_db'], 0)
        self.assertEqual(report['verdict'], 'PASS')

    @each([1, 2, 6, 16])
    def test_any_number_of_seats(self, count):
        seats = [{'position_m': [1 + index % 4, 1 + index // 4 * 0.9, 1.2]} for index in range(count)]
        report = optimized(base(seats=seats))
        self.assertEqual(len(report['after']['seats']), count)
        self.assertGreaterEqual(report['improvement']['bass_uniformity_score'], 0)
        if count == 1:
            self.assertEqual(report['after']['metrics']['spatial_std_db'], 0)

    @each([0.2, 0.5, 1.0, 2.0])
    def test_any_damping(self, rt60):
        report = optimized(base(room={'dimensions_m': list(DIMENSIONS), 'rt60_s': rt60}))
        self.assertGreater(report['improvement']['bass_uniformity_score'], 0)

    @each([0.01, 0.05, 0.2])
    def test_explicit_zeta(self, zeta):
        report = optimized(base(room={'dimensions_m': list(DIMENSIONS), 'zeta': zeta}))
        self.assertGreater(report['improvement']['bass_uniformity_score'], 0)

    def test_stated_settings_do_not_change_the_result(self):
        stated = with_sub(delay_ms=12.0, gain_db=-6.0, polarity=-1)
        self.assertEqual(optimized(stated)['after'], optimized(base())['after'])

    def test_double_bass_array_is_found(self):
        """The subs at one wall are inverted and late by about the travel time from wall to wall."""
        settings = optimized('front_back_dba_cancel')['after']['settings']
        front, rear = settings[:2], settings[2:]
        for pair in (front, rear):
            self.assertEqual(pair[0]['polarity'], pair[1]['polarity'])
            self.assertAlmostEqual(pair[0]['delay_ms'], pair[1]['delay_ms'], delta=0.5)
        self.assertEqual(front[0]['polarity'], -rear[0]['polarity'])
        self.assertAlmostEqual(abs(front[0]['delay_ms'] - rear[0]['delay_ms']), 5.6 / 343 * 1000, delta=1.5)

    def test_double_bass_array_cancels_the_length_modes(self):
        """The textbook settings, without any search, against the same array unaligned."""
        setup = ms.parse_setup('front_back_dba_cancel')
        late = ms.Settings(5.6 / 343 * 1000, -1, 0.0)
        textbook = [ms.Settings(), ms.Settings(), late, late]
        dimensions = setup.room.dimensions_m
        late_wall = ms.Settings(dimensions[0] / 343 * 1000, -1, 0.0)
        for index in range(1, 5):                   # exactly at the walls, what they put into a mode is nothing
            shape = (index, 0, 0)
            mode = ms.mode_frequency(shape, dimensions)
            front, rear = (ms.mode_shape(shape, dimensions, (x, 1.25, 0.3)) for x in (0, dimensions[0]))
            self.assertAlmostEqual(front + rear * ms.drive(late_wall, mode), 0)
            if index % 2 == 0:                      # without the settings, the even ones get double
                self.assertAlmostEqual(front + rear, 2)
        deviation = [ms.evaluate_multisub_array(setup, settings)['evaluation']['metrics']['spatial_std_db']
                     for settings in (None, textbook)]
        self.assertLess(deviation[1], deviation[0])

    def test_inverting_matters(self):
        """The best result with normal polarity only is not better than the one of the search."""
        setup = ms.parse_setup('front_back_dba_cancel')
        best = optimized('front_back_dba_cancel')['after']['metrics']['bass_uniformity_score']
        for delay in range(0, 21, 2):
            late = ms.Settings(float(delay))
            metrics = ms.evaluate_multisub_array(setup, [ms.Settings(), ms.Settings(), late, late])['evaluation']
            self.assertLess(metrics['metrics']['bass_uniformity_score'], best)

    def test_nothing_to_gain(self):
        """Two subs at the same place can only change the level."""
        report = ms.optimize_multisub_array(base(subs=[{'position_m': [1, 1, 1]}, {'position_m': [1, 1, 1]}],
                                                 seats=[{'position_m': [3, 2, 1]}]))
        self.assertGreaterEqual(report['improvement']['bass_uniformity_score'], 0)
        self.assertEqual(report['verdict'], 'PASS')

    def test_no_result_is_worse_than_unaligned(self):
        """If the search only finds states that are worse on the full grid, the array stays unaligned."""
        setup = ms.parse_setup(base(name='worse'))
        with mock.patch.object(ms._Search, 'descend', lambda self, state, *_: (0.0, ((0, 1, 0), (0, -1, 48)))), \
                mock.patch.object(ms, '_to_settings', lambda state: (ms.Settings(), ms.Settings(0.0, 1, 0.0))):
            self.assertEqual(ms._optimize.__wrapped__(setup), (ms.Settings(),) * 2)

    @each({'delay': (((40, 1, 0), (10, -1, 4)), ((30, 1, 0), (0, -1, 4))),
           'trim': (((0, 1, 8), (10, 1, 4)), ((0, 1, 4), (10, 1, 0))),
           'polarity': (((0, -1, 0), (0, 1, 0)), ((0, 1, 0), (0, -1, 0)))})
    def test_normal_form(self, case):
        self.assertEqual(ms._normal(case[0]), case[1])

    @each(EVERY)
    def test_starts_are_within_the_limits(self, name):
        starts = ms._starts(ms.parse_setup(name))
        self.assertIn(((0, 1, 0),) * len(starts[0]), starts)
        for state in starts:
            self.assertTrue(all(0 <= delay <= ms.DELAY_STEPS and sign in (1, -1) and trim == 0
                                for delay, sign, trim in state))

    def test_starts_in_a_long_hall_are_capped(self):
        setup = base(room={'dimensions_m': [20, 5, 3]},
                     subs=[{'position_m': [0, 1, 0]}, {'position_m': [20, 1, 0]}])
        delays = [delay for state in ms._starts(ms.parse_setup(setup)) for delay, _, _ in state]
        self.assertEqual(max(delays), ms.DELAY_STEPS)

    def test_the_steps_are_the_limits(self):
        self.assertEqual((ms.DELAY_STEPS * ms.DELAY_STEP_MS, -ms.TRIM_STEPS * ms.TRIM_STEP_DB),
                         (ms.DELAY_MS[1], ms.TRIM_DB[0]))


# ---- safety --------------------------------------------------------------------------------------
@expand
class SafetyTests(Case):
    def test_the_limits(self):
        self.assertEqual(ms.DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'])
        self.assertEqual((ms.TRIM_DB, ms.MAX_EQ_GAIN_DB, ms.LIMITER_DBFS, ms.MAX_PLAY_MIN),
                         ((-12, 0), 0, (-12, -0.1), 240))
        self.assertGreaterEqual(ms.TRIM_DB[0], audio_config.ALIGNMENT_LIMITS['trim_db'][0])

    @each(SAFE)
    def test_safe_presets(self, name):
        self.passes(name)

    @each([0, 0.0, 0.001, 5, 19.999, 20, 20.0])
    def test_delay_allowed(self, value):
        self.passes(with_sub(delay_ms=value))

    @each([-1e-9, -0.001, -5, 20.000001, 20.5, 25, 100, 1e6, -1e300, 1e300])
    def test_delay_fails(self, value):
        self.assertIn('outside 0 to 20 ms', self.fails(with_sub(delay_ms=value), 'delay'))

    @each([0, -0.0, -0.25, -6, -12, -12.0])
    def test_gain_allowed(self, value):
        self.passes(with_sub(gain_db=value))

    @each([1e-9, 0.01, 0.5, 3, 12, 1e300, -12.0001, -13, -60])
    def test_gain_fails(self, value):
        self.assertIn('outside -12 to 0 dB', self.fails(with_sub(gain_db=value), 'cut_only'))

    @each([0, -0.5, -12, -30])
    def test_eq_allowed(self, value):
        self.passes(base(peq=[{'freq_hz': 40, 'q': 4, 'gain_db': value}]))

    @each([1e-9, 0.1, 6])
    def test_eq_boost_fails(self, value):
        peq = [{'freq_hz': 40, 'q': 4, 'gain_db': -3}, {'freq_hz': 60, 'q': 4, 'gain_db': value}]
        self.assertIn('peq[1]', self.fails(base(peq=peq), 'cut_only'))

    @each([-12, -12.0, -6, -1, -0.5, -0.1])
    def test_limiter_allowed(self, value):
        self.passes(base(limiter_dbfs=value))

    @each([-12.0001, -20, -0.0999, -0.05, 0, 0.5, 6])
    def test_limiter_fails(self, value):
        self.assertIn('limiter ceiling', self.fails(base(limiter_dbfs=value), 'limiter'))

    @each([0.5, 1, 60, 239.9, 240, 240.0])
    def test_play_time_allowed(self, value):
        self.passes(base(play_minutes=value))

    @each([0, -1, 240.001, 241, 480, 1e9])
    def test_play_time_fails(self, value):
        self.assertIn('play time', self.fails(base(play_minutes=value), 'play_cap'))

    def test_defaults_are_safe(self):
        setup = ms.parse_setup(base())
        self.assertEqual((setup.limiter_dbfs, setup.play_minutes), (-1, 240))
        self.passes(setup)

    def test_all_violations_are_listed(self):
        setup = base(limiter_dbfs=0, play_minutes=500)
        setup['subs'][0].update(delay_ms=-1, gain_db=1, enclosure='ported')
        report = ms.check_safety(setup)
        self.assertEqual([item['status'] for item in report['checks']], ['FAIL'] * 5)
        self.assertEqual(len(report['violations']), 5)

    def test_given_settings_replace_the_stated_ones(self):
        self.assertEqual(ms.check_safety('unsafe_delay_fail', [ms.Settings()] * 2)['verdict'], 'PASS')
        self.assertEqual(ms.check_safety(base(), [ms.Settings(), ms.Settings(21.0)])['verdict'], 'FAIL')

    @each({'none_of_them': [], 'one': [ms.Settings()], 'three': [ms.Settings()] * 3, 'dicts': [{}, {}], 'text': 'ab',
           'nan': [ms.Settings(), ms.Settings(NAN)], 'bool': [ms.Settings(), ms.Settings(0.0, True)],
           'bool_gain': [ms.Settings(), ms.Settings(0.0, 1, False)]})
    def test_unusable_settings(self, settings):
        self.refused(ms.check_safety, base(), settings)


@expand
class SubsonicTests(Case):
    @each([(10, 18), (20, 18), (25, 18), (25.7, 18), (26, 18.2), (30, 21), (35, 24.5), (40, 28), (80, 56)])
    def test_formula(self, case):
        self.assertAlmostEqual(ms.required_subsonic_hz(case[0]), case[1])

    @each({**NOT_NUMBERS, 'low': 9.9, 'high': 81, 'negative': -30})
    def test_unusable_tuning(self, tuning):
        self.refused(ms.required_subsonic_hz, tuning)

    @each([(20, 18), (25, 18), (27, 18.9), (30, 21), (33, 23.1), (37, 25.9), (40, 28), (43, 30.1), (30, 25)])
    def test_enough(self, case):
        self.passes(ported(*case))

    @each([(20, 17.9), (10, 7), (27, 18.8), (30, 20.9), (30, 18), (40, 27.9), (40, 5), (30, 0)])
    def test_too_low(self, case):
        self.assertIn('is needed', self.fails(ported(*case), 'subsonic_highpass'))

    def test_missing(self):
        self.assertIn('has no subsonic high-pass', self.fails(ported(30, None), 'subsonic_highpass'))
        self.fails(with_sub(enclosure='ported', port_tuning_hz=30, subsonic_hpf=None), 'subsonic_highpass')

    def test_disabled(self):
        self.assertIn('switched off', self.fails(ported(enabled=False), 'subsonic_highpass'))

    def test_without_tuning(self):
        self.assertIn('without port_tuning_hz', self.fails(ported(None, 30), 'subsonic_highpass'))
        self.fails(ported(None, None), 'subsonic_highpass')

    @each({'BW2': ('ButterworthHighpass', 2), 'BW3': ('ButterworthHighpass', 3), 'BW4': ('ButterworthHighpass', 4),
           'LR2': ('LinkwitzRileyHighpass', 2), 'LR4': ('LinkwitzRileyHighpass', 4)})
    def test_types(self, case):
        setup = ported(30, 21, type=case[0], order=case[1])
        self.passes(setup)
        self.assertEqual(ms.lint_config(setup, ms.build_camilladsp_config(setup))['violations'], [])

    def test_first_order_is_too_weak(self):
        self.assertIn('of order 1 only', self.fails(ported(30, 21, order=1), 'subsonic_highpass'))

    def test_sealed_needs_none(self):
        self.passes(with_sub(enclosure='sealed'))

    def test_sealed_may_have_one(self):
        setup = with_sub(enclosure='sealed', subsonic_hpf={'freq_hz': 15})
        self.passes(setup)
        self.assertIn('sub_2_subsonic', ms.build_camilladsp_config(setup)['filters'])

    def test_one_ported_sub_is_enough_for_the_rule(self):
        setup = array(4)
        setup['subs'][3]['enclosure'] = 'ported'
        self.assertIn('sub_4', self.fails(setup, 'subsonic_highpass'))

    @each(['optimize_multisub_array', 'evaluate_multisub_array', 'compare_multisub_array', 'emit_yaml_report'])
    def test_no_report_passes_without_it(self, name):
        self.assertEqual(getattr(ms, name)(ported(30, None))['verdict'], 'FAIL')


# ---- input ---------------------------------------------------------------------------------------
def _put(setup, path, value):
    *parents, last = path
    for key in parents:
        setup = setup[key]
    setup[last] = value


NUMBER_PATHS = {
    'rt60': ('room', 'rt60_s'), 'dimension': ('room', 'dimensions_m', 1), 'delay': ('subs', 1, 'delay_ms'),
    'gain': ('subs', 0, 'gain_db'), 'place': ('subs', 1, 'position_m', 2), 'seat': ('seats', 0, 'position_m', 0),
    'limiter': ('limiter_dbfs',), 'play': ('play_minutes',), 'step': ('freq_step_hz',),
    'polarity': ('subs', 0, 'polarity')}


@expand
class InputTests(Case):
    @each({f'{field}_{label}': (path, value) for field, path in NUMBER_PATHS.items()
           for label, value in NOT_NUMBERS.items()})
    def test_not_a_number(self, case):
        setup = base()
        _put(setup, *case)
        self.refused(ms.parse_setup, setup)

    @each({label: value for label, value in NOT_NUMBERS.items() if value is not None})
    def test_optional_numbers(self, value):
        for setup in (ported(value, 21), ported(30, value), base(crossover_hz=value),
                      base(peq=[{'freq_hz': 40, 'q': 2, 'gain_db': value}]),
                      base(peq=[{'freq_hz': value, 'q': 2, 'gain_db': -3}]),
                      base(peq=[{'freq_hz': 40, 'q': value, 'gain_db': -3}]),
                      base(room={'dimensions_m': list(DIMENSIONS), 'zeta': value})):
            self.refused(ms.parse_setup, setup)

    @each({'x': [6.01, 1, 1], 'y': [1, 5.01, 1], 'z': [1, 1, 2.51], 'negative_x': [-0.01, 1, 1],
           'negative_y': [1, -1, 1], 'negative_z': [1, 1, -1], 'two': [1, 1], 'four': [1, 1, 1, 1], 'text': 'abc'})
    def test_outside_the_room(self, place):
        for group in ('subs', 'seats'):
            setup = base()
            setup[group][1]['position_m'] = place
            self.assertIn(f'{group}[1].position_m', self.refused(ms.parse_setup, setup))

    def test_on_the_walls(self):
        setup = base(subs=[{'position_m': [0, 0, 0]}, {'position_m': list(DIMENSIONS)}])
        self.passes(setup)

    @each([0, 1, 5, 8])
    def test_number_of_subs(self, count):
        subs = [{'position_m': [1, 1, 1]}] * count
        self.assertIn('2 to 4', self.refused(ms.parse_setup, base(subs=subs)))

    @each([0, 17, 40])
    def test_number_of_seats(self, count):
        self.assertIn('1 to 16', self.refused(ms.parse_setup, base(seats=[{'position_m': [1, 1, 1]}] * count)))

    @each({'small': [1.4, 5, 2.5], 'long': [20.1, 5, 2.5], 'high': [6, 5, 8.1], 'two': [6, 5], 'zero': [0, 5, 2.5],
           'negative': [-6, 5, 2.5]})
    def test_room_size(self, dimensions):
        self.refused(ms.parse_setup, base(room={'dimensions_m': dimensions}))

    @each({'short': {'rt60_s': 0.01}, 'long': {'rt60_s': 11}, 'no_zeta': {'zeta': 0}, 'big_zeta': {'zeta': 0.6},
           'both': {'zeta': 0.05, 'rt60_s': 0.5}})
    def test_damping(self, values):
        self.refused(ms.parse_setup, base(room={'dimensions_m': list(DIMENSIONS), **values}))

    @each({'setup': (), 'room': ('room',), 'sub': ('subs', 0), 'seat': ('seats', 0)})
    def test_unknown_field(self, path):
        setup = base()
        _put(setup, (*path, 'gian_db'), 1)
        self.refused(ms.parse_setup, setup, code='unknown_field')

    @each({'room': ('room',), 'subs': ('subs',), 'dimensions': ('room', 'dimensions_m'),
           'sub_place': ('subs', 0, 'position_m'), 'seat_place': ('seats', 0, 'position_m')})
    def test_missing_field(self, path):
        setup = base()
        *parents, last = path
        part = setup
        for key in parents:
            part = part[key]
        del part[last]
        self.refused(ms.parse_setup, setup, code='missing_field')

    @each({'none': None, 'number': 5, 'list': [], 'bool': True, 'bytes': b'x'})
    def test_not_an_object(self, value):
        self.refused(ms.parse_setup, value)

    @each({'one': (1, 1), 'float': (1.0, 1), 'minus': (-1, -1), 'normal': ('normal', 1), 'inverted': ('inverted', -1)})
    def test_polarity(self, case):
        self.assertEqual(ms.parse_setup(with_sub(polarity=case[0])).subs[1].settings.polarity, case[1])

    @each([0, 2, -2, 0.5, '+1', 'Normal', '-1'])
    def test_other_polarity(self, value):
        self.refused(ms.parse_setup, with_sub(polarity=value))

    @each({'empty': '', 'line_break': 'a\nb', 'quote': 'a"b', 'colon': 'a: b', 'comment': 'a #b', 'long': 'a' * 65,
           'number': 5, 'space_first': ' a', 'escape': 'a\x1b[0m', 'accent': 'caf\u00e9', 'trailing_break': 'a\n'})
    def test_names_that_need_escaping(self, name):
        self.refused(ms.parse_setup, base(name=name))
        self.refused(ms.parse_setup, with_sub(name=name))

    def test_names_must_differ(self):
        self.assertIn('different', self.refused(ms.parse_setup, with_sub(name='sub_1')))

    @each({'enclosure': {'enclosure': 'horn'}, 'enclosure_bool': {'enclosure': True},
           'tuned_sealed': {'port_tuning_hz': 30}, 'tuning_low': {'enclosure': 'ported', 'port_tuning_hz': 9},
           'tuning_high': {'enclosure': 'ported', 'port_tuning_hz': 90},
           'hpf_number': {'subsonic_hpf': 21}, 'hpf_empty': {'subsonic_hpf': {}},
           'hpf_type': {'subsonic_hpf': {'freq_hz': 21, 'type': 'Highpass'}},
           'hpf_order_odd': {'subsonic_hpf': {'freq_hz': 21, 'type': 'LinkwitzRileyHighpass', 'order': 3}},
           'hpf_order_bool': {'subsonic_hpf': {'freq_hz': 21, 'order': True}},
           'hpf_order_float': {'subsonic_hpf': {'freq_hz': 21, 'order': 4.0}},
           'hpf_enabled_number': {'subsonic_hpf': {'freq_hz': 21, 'enabled': 1}},
           'hpf_too_high': {'subsonic_hpf': {'freq_hz': 201}}, 'hpf_negative': {'subsonic_hpf': {'freq_hz': -1}}})
    def test_unusable_sub(self, changes):
        self.refused(ms.parse_setup, with_sub(**changes))

    def test_too_many_notches(self):
        self.refused(ms.parse_setup, base(peq=[{'freq_hz': 40, 'q': 2, 'gain_db': -1}] * 9))

    def test_default_seats(self):
        setup = base()
        del setup['seats']
        names = {seat.name for seat in ms.parse_setup(setup).seats}
        self.assertLessEqual({'workbench', 'lift_bay', 'tool_chest', 'seating_left'}, names)

    def test_a_parsed_setup_is_taken_as_it_is(self):
        setup = ms.parse_setup(base())
        self.assertIs(ms.parse_setup(setup), setup)

    @each({
        'eq_nan': lambda s: dataclasses.replace(s, peq=(ms.Notch(50.0, 1.0, NAN),)),
        'eq_minus_inf': lambda s: dataclasses.replace(s, peq=(ms.Notch(50.0, 1.0, -INF),)),
        'play_true': lambda s: dataclasses.replace(s, play_minutes=True),
        'limiter_text': lambda s: dataclasses.replace(s, limiter_dbfs='-1'),
        'one_sub': lambda s: dataclasses.replace(s, subs=s.subs[:1]),
        'no_subs': lambda s: dataclasses.replace(s, subs=None),
        'no_room': lambda s: dataclasses.replace(s, room=None),
        'gain_false': lambda s: _second(s, settings=ms.Settings(gain_db=False)),
        'delay_nan': lambda s: _second(s, settings=ms.Settings(delay_ms=NAN)),
        'no_settings': lambda s: _second(s, settings=None),
        'enclosure': lambda s: _second(s, enclosure='Ported'),
        'highpass_nan': lambda s: _second(s, enclosure='ported', port_tuning_hz=30.0, subsonic_hpf=ms.Highpass(NAN)),
        'lowpass': lambda s: _second(s, enclosure='ported', port_tuning_hz=30.0,
                                     subsonic_hpf=ms.Highpass(21.0, 'ButterworthLowpass', 4))})
    def test_a_setup_built_by_hand_is_checked(self, change):
        setup = change(ms.parse_setup(base()))
        for function in (ms.parse_setup, ms.check_safety, ms.build_camilladsp_config, ms.evaluate_multisub_array):
            self.refused(function, setup)

    def test_a_setup_built_by_hand_can_be_unsafe(self):
        setup = _second(ms.parse_setup(base()), settings=ms.Settings(gain_db=1e-300))
        self.assertEqual(ms.check_safety(setup)['verdict'], 'FAIL')

    def test_a_setup_built_with_lists_and_zeta(self):
        setup = ms.parse_setup(base())
        setup = dataclasses.replace(setup, room=ms.Room(list(DIMENSIONS), zeta=0.05), subs=list(setup.subs))
        checked = ms.parse_setup(setup)
        self.assertEqual((checked.room, type(checked.subs)), (ms.Room(DIMENSIONS, None, 0.05), tuple))
        self.assertTrue(ms.evaluate_multisub_array(setup)['ok'])

    @each({'zero': [0], 'negative': [-20], 'nan': [NAN], 'true': [True], 'text': ['50'], 'empty': []})
    def test_unusable_frequencies(self, freqs):
        self.refused(ms.seat_pressures, base(), None, freqs)

    def test_the_input_is_not_changed(self):
        setup = ported()
        before = copy.deepcopy(setup)
        ms.compare_multisub_array(setup)
        self.assertEqual(setup, before)


@expand
class JsonTests(Case):
    def test_plain(self):
        self.assertEqual(ms.parse_json_input(b'{"a": [1, 2.5, "x"]}'), {'a': [1, 2.5, 'x']})

    @each({'nan': '{"a": NaN}', 'inf': '{"a": Infinity}', 'minus_inf': '{"a": -Infinity}', 'empty': '', 'cut': '{"a": ',
           'twice': '{"gain_db": 0, "gain_db": 3}', 'not_utf8': b'\xff\xfe', 'deep': '[' * 17 + ']' * 17,
           'very_deep': '[' * 100_000, 'digits': '1' * 5000})
    def test_refused(self, text):
        self.refused(ms.parse_json_input, text, code='invalid_input')

    def test_depth_limit(self):
        ms.parse_json_input('[' * 16 + ']' * 16)
        self.assertIn('16', self.refused(ms.parse_json_input, '{"a":' * 17 + '1' + '}' * 17))

    @each({'brackets_in_text': ('["[[[["]', 1), 'escaped_quote': (r'["\"[[["]', 1), 'side_by_side': ('[[],[],[[]]]', 3),
           'plain': ('5', 0), 'mixed': ('{"a": [{}]}', 3)})
    def test_depth(self, case):
        self.assertEqual(ms._depth(case[0]), case[1])

    def test_size_limit(self):
        text = '"' + 'a' * (ms.MAX_INPUT_BYTES - 2) + '"'
        ms.parse_json_input(text)
        self.assertIn('262144', self.refused(ms.parse_json_input, text + ' '))

    def test_a_number_that_overflows(self):
        value = ms.parse_json_input(json.dumps(base()).replace('0.3', '1e999', 1))
        self.assertIn('finite', self.refused(ms.parse_setup, value))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def read_yaml(text):
    """The part of YAML that the module writes. Strict: anything else is an error."""
    lines = [line for line in text.splitlines() if not line.startswith('#') and line != '---']
    if any('\t' in line or line != line.rstrip() or not line for line in lines):
        raise AssertionError('tab, trailing space or empty line')

    def scalar(word):
        if word.startswith('"'):
            return json.loads(word)
        if word in ('true', 'false'):
            return word == 'true'
        if re.fullmatch(r'-?\d+', word):
            return int(word)
        if re.fullmatch(r'-?\d+\.\d+', word):
            return float(word)
        if not re.fullmatch(r'[A-Za-z_]\w*', word):
            raise AssertionError(word)
        return word

    def value(word):
        if word.startswith('['):
            return [scalar(item) for item in word[1:-1].split(', ')] if word != '[]' else []
        return scalar(word)

    def block(at, indent):
        result = [] if lines[at][indent:].startswith('- ') else {}
        while at < len(lines):
            depth = len(lines[at]) - len(lines[at].lstrip())
            if depth < indent:
                break
            if depth > indent:
                raise AssertionError(lines[at])
            if isinstance(result, list):
                lines[at] = ' ' * (indent + 2) + lines[at][indent + 2:]
                item, at = block(at, indent + 2)
                result.append(item)
                continue
            key, _, rest = lines[at][indent:].partition(':')
            if key in result:
                raise AssertionError(f'{key} twice')
            at += 1
            if rest:
                result[key] = value(rest[1:])
            else:
                result[key], at = block(at, len(lines[at]) - len(lines[at].lstrip()))
        return result, at

    return block(0, 0)[0]


@expand
class CamillaTests(Case):
    def lint(self, setup, config):
        """The linter itself, not through the module."""
        setup = ms.parse_setup(setup)
        tuned = [index for index, sub in enumerate(setup.subs) if sub.enclosure == 'ported']
        report = dsp_linter.lint_dsp_config(config, **({'ported_sub_channels': tuned, 'port_tuning_hz': max(
            setup.subs[index].port_tuning_hz for index in tuned)} if tuned else {}))
        self.assertEqual((report['violations'], report['warnings'], report['verdict']), ([], [], 'pass'))
        self.assertTrue(all(item['peak_gain_db'] <= 0 for item in report['channels']))
        return report

    @each(SAFE)
    def test_optimized_preset_has_no_violation(self, name):
        self.lint(name, optimized(name)['camilladsp']['config'])

    @each(SAFE)
    def test_stated_preset_has_no_violation(self, name):
        self.lint(name, ms.build_camilladsp_config(name))

    @each(SAFE)
    def test_yaml_is_the_same_as_the_dict(self, name):
        part = optimized(name)['camilladsp']
        self.assertEqual(read_yaml(part['yaml']), part['config'])
        self.lint(name, read_yaml(part['yaml']))

    @each(SAFE)
    def test_optimized_settings_are_in_the_filters(self, name):
        report = optimized(name)
        filters = report['camilladsp']['config']['filters']
        for index, item in enumerate(report['after']['settings'], 1):
            self.assertEqual(filters[f'sub_{index}_delay'], {'type': 'Delay', 'parameters': {
                'delay': item['delay_ms'], 'unit': 'ms', 'subsample': True}})
            self.assertEqual(filters[f'sub_{index}_gain'], {'type': 'Gain', 'parameters': {
                'gain': item['gain_db'], 'inverted': item['polarity'] == -1, 'mute': False}})

    @each(FAILING)
    def test_unsafe_preset_gets_nothing(self, name):
        self.assertIsNone(optimized(name)['camilladsp'])
        for function in (ms.build_camilladsp_config, ms.emit_camilladsp_yaml):
            with self.assertRaises(ms.UnsafeSetupError) as caught:
                function(name)
            self.assertEqual(caught.exception.code, 'unsafe_setup')
            self.assertEqual(list(caught.exception.violations), ms.check_safety(name)['violations'])

    @each([2, 3, 4])
    def test_routing(self, count):
        config = ms.build_camilladsp_config(array(count))
        mixer = config['mixers']['stereo_to_subs']
        self.assertEqual(mixer['channels'], {'in': 2, 'out': count})
        self.assertEqual([row['dest'] for row in mixer['mapping']], list(range(count)))
        self.assertEqual(config['devices']['playback']['channels'], count)
        for row in mixer['mapping']:
            self.assertEqual([source['channel'] for source in row['sources']], [0, 1])
            self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in row['sources']), 1)
        report = self.lint(array(count), config)
        self.assertEqual([item['capture_channels'] for item in report['channels']], [[0, 1]] * count)
        for item in report['channels']:
            self.assertAlmostEqual(item['peak_gain_db'], 0, places=3)

    @each([2, 3, 4])
    def test_pipeline(self, count):
        config = ms.build_camilladsp_config(array(count))
        mixer, *steps = config['pipeline']
        self.assertEqual(mixer, {'type': 'Mixer', 'name': 'stereo_to_subs'})
        self.assertEqual([step['channels'] for step in steps], [[index] for index in range(count)])
        for index, step in enumerate(steps, 1):
            self.assertEqual(step['names'], [f'sub_{index}_gain', f'sub_{index}_delay', 'sub_limiter'])
        self.assertEqual({name for step in steps for name in step['names']}, set(config['filters']))

    def test_full_chain(self):
        setup = ported(30, 24, type='LinkwitzRileyHighpass')
        setup.update(crossover_hz=80, peq=[{'freq_hz': 45, 'q': 4, 'gain_db': -5}], limiter_dbfs=-3)
        config = ms.build_camilladsp_config(setup)
        self.assertEqual(config['pipeline'][2]['names'], ['sub_2_subsonic', 'sub_peq_1', 'sub_lowpass', 'sub_2_gain',
                                                          'sub_2_delay', 'sub_limiter'])
        self.assertEqual(config['filters']['sub_2_subsonic']['parameters'],
                         {'type': 'LinkwitzRileyHighpass', 'freq': 24.0, 'order': 4})
        self.assertEqual(config['filters']['sub_limiter']['parameters'], {'clip_limit': -3.0, 'soft_clip': False})
        self.assertNotIn('sub_1_subsonic', config['filters'])
        self.assertEqual(self.lint(setup, config)['channels'][1]['highpass_hz'], 24)

    @each([-12.0, -6.5, -1.0, -0.1])
    def test_limiter(self, value):
        config = ms.build_camilladsp_config(base(limiter_dbfs=value))
        self.assertEqual(config['filters']['sub_limiter']['parameters']['clip_limit'], value)
        for item in self.lint(base(), config)['channels']:
            self.assertEqual(item['limiter_ceiling_db'], value)

    def test_two_tunings(self):
        """Each sub is linted with its own tuning."""
        setup = ported(40, 28)
        setup['subs'][0].update(enclosure='ported', port_tuning_hz=25, subsonic_hpf={'freq_hz': 18})
        config = ms.build_camilladsp_config(setup)
        self.assertEqual(ms.lint_config(setup, config), {'verdict': 'PASS', 'violations': [], 'warnings': []})

    def test_lint_sees_a_tampered_configuration(self):
        for change in (lambda c: c['filters']['sub_1_gain']['parameters'].update(gain=6.0),
                       lambda c: c['pipeline'][1]['names'].remove('sub_limiter'),
                       lambda c: c['filters']['sub_1_delay']['parameters'].update(delay=-1.0),
                       lambda c: c['pipeline'][2]['names'].remove('sub_2_subsonic')):
            config = ms.build_camilladsp_config(ported())
            change(config)
            self.assertEqual(ms.lint_config(ported(), config)['verdict'], 'FAIL')

    @each(['optimize_multisub_array', 'emit_yaml_report'])
    def test_a_lint_violation_is_a_fail_without_configuration(self, name):
        bad = {'verdict': 'FAIL', 'violations': ['Something.'], 'warnings': []}
        with mock.patch.object(ms, 'lint_config', return_value=bad):
            report = getattr(ms, name)(base())
        self.assertEqual((report['verdict'], report['camilladsp']), ('FAIL', None))
        self.assertIn('Something.', report['safety']['violations'])

    @each({f'{count}_{kind}_{crossover}': (count, kind, crossover) for count in (2, 3, 4)
           for kind in ('sealed', 'ported', 'mixed') for crossover in (None, 80.0, 200.0)})
    def test_custom_arrays_lint_without_a_finding(self, case):
        """At the ends of the limits, and with corners that are rounded in the file."""
        count, kind, crossover = case
        setup = array(count)
        setup.update(limiter_dbfs=-0.1, peq=[{'freq_hz': 45.0, 'q': 4.0, 'gain_db': -6.0}])
        if crossover:
            setup['crossover_hz'] = crossover
        for index, sub in enumerate(setup['subs']):
            sub.update(delay_ms=(0.0, 20.0, 1e-9, 19.9999999)[index], gain_db=(0.0, -12.0, -1e-9, -3.3)[index],
                       polarity=(1, -1)[index % 2])
            if kind == 'ported' or kind == 'mixed' and index == 1:
                tuning = (22.0, 30.0000013, 35.7, 28.123456789)[index]
                sub.update(enclosure='ported', port_tuning_hz=tuning,
                           subsonic_hpf={'freq_hz': max(18.0, 0.7 * tuning)})
        self.assertEqual(ms.check_safety(setup)['violations'], [])
        config = ms.build_camilladsp_config(setup)
        self.assertEqual(ms.lint_config(setup, config), {'verdict': 'PASS', 'violations': [], 'warnings': []})
        self.assertEqual(read_yaml(ms.emit_camilladsp_yaml(setup)), config)

    def test_the_two_legs_of_the_mixer_do_not_boost(self):
        sources = ms.build_camilladsp_config(base())['mixers']['stereo_to_subs']['mapping'][0]['sources']
        self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in sources), 1.0)

    @each(['evaluate_multisub_array', 'compare_multisub_array', 'optimize_multisub_array', 'emit_yaml_report'])
    def test_a_highpass_undone_by_the_crossover_fails_in_every_report(self, function):
        """Each filter alone is allowed, but together they leave the port unprotected. Only the linter sees that."""
        setup = {**ported(80.0, 56.0, order=3), 'crossover_hz': 40.0}
        self.assertTrue(ms.check_safety(setup)['ok'])
        report = getattr(ms, function)(setup)
        self.assertEqual((report['verdict'], report['safety']['checks'][-1]['status']), ('FAIL', 'FAIL'))

    def test_volume_fader_cannot_boost(self):
        self.assertEqual(ms.build_camilladsp_config(base())['devices']['volume_limit'], 0)

    def test_no_real_device(self):
        devices = ms.build_camilladsp_config(base())['devices']
        for side in ('capture', 'playback'):
            self.assertRegex(devices[side]['device'], '^hw:[A-Z]+_PLACEHOLDER$')

    def test_yaml_notes(self):
        text = ms.emit_camilladsp_yaml(base(play_minutes=90))
        self.assertIn('# Play cap: 90 min', text)
        self.assertIn('The subs have no low-pass here', text)
        self.assertNotIn('no low-pass', ms.emit_camilladsp_yaml(base(crossover_hz=80)))
        self.assertTrue(text.isascii() and text.endswith('\n'))

    @each({'true': (True, 'true'), 'false': (False, 'false'), 'int': (48000, '48000'), 'float': (0.0, '0.0'),
           'minus_zero': (-0.0, '0.0'), 'negative': (-6.0206, '-6.0206'), 'tiny': (1e-5, '0.00001'),
           'long': (16.95, '16.95'), 'word': ('Mixer', 'Mixer'), 'reserved': ('off', '"off"'), 'yes': ('Yes', '"Yes"'),
           'digits': ('12', '"12"'), 'device': ('hw:X', '"hw:X"'), 'empty': ('', '""'), 'spaces': ('a b', '"a b"')})
    def test_scalars(self, case):
        self.assertEqual(ms._scalar(case[0]), case[1])

    @each({'dict': ({'a': 1}, 'a: 1'), 'nested': ({'a': {'b': [1, 2]}}, 'a:\n  b: [1, 2]'),
           'rows': ({'a': [{'b': 1, 'c': 2}]}, 'a:\n  - b: 1\n    c: 2'),
           'empty': ({'a': {}, 'b': []}, 'a: {}\nb: []')})
    def test_layout(self, case):
        self.assertEqual(ms.to_yaml(case[0]), case[1])

    def test_a_name_that_yaml_would_misread(self):
        setup = with_sub(name='no')
        text = ms.emit_camilladsp_yaml(setup)
        self.assertIn('labels: [sub_1, "no"]', text)
        self.assertEqual(read_yaml(text), ms.build_camilladsp_config(setup))


# ---- reports and presets -------------------------------------------------------------------------
REPORTS = {'optimize': optimized, 'evaluate': ms.evaluate_multisub_array, 'compare': ms.compare_multisub_array,
           'emit-yaml': ms.emit_yaml_report}


@expand
class ReportTests(Case):
    def test_the_presets(self):
        self.assertEqual(EVERY, (
            'dual_front_corners', 'dual_midwall_opposing', 'quad_corners_welti', 'front_back_dba_cancel',
            'asymmetric_garage_two_sub', 'ported_sub_safety_check', 'unsafe_delay_fail', 'positive_gain_fail'))

    @each({f'{kind}_{name}': (kind, name) for kind in REPORTS for name in EVERY})
    def test_report(self, case):
        kind, name = case
        report = REPORTS[kind](name)
        verdict = 'FAIL' if name in FAILING else 'PASS'
        self.assertEqual((report['report'], report['name'], report['verdict'], report['ok']),
                         (kind, name, verdict, verdict == 'PASS'))
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        self.assertIn(verdict if kind != 'emit-yaml' or verdict == 'FAIL' else 'pipeline:', ms.format_report(report))

    @each({'unsafe_delay_fail': 'delay', 'positive_gain_fail': 'cut_only'})
    def test_why_a_preset_fails(self, check):
        name = 'unsafe_delay_fail' if check == 'delay' else 'positive_gain_fail'
        self.fails(name, check)

    def test_list(self):
        listed = ms.list_presets()
        self.assertEqual([item['name'] for item in listed], list(EVERY))
        self.assertEqual({item['name'] for item in listed if item['verdict'] == 'FAIL'}, set(FAILING))
        self.assertEqual({item['subs'] for item in listed}, {2, 4})

    def test_a_preset_is_a_copy(self):
        ms.preset_setup('dual_front_corners')['subs'].clear()
        self.assertEqual(len(ms.preset_setup('dual_front_corners')['subs']), 2)

    @each({'unknown': 'x', 'empty': '', 'number': 1, 'none': None, 'list': ['dual_front_corners']})
    def test_unknown_preset(self, name):
        self.refused(ms.preset_setup, name, code='unknown_preset')

    def test_compare_with_stated_settings(self):
        report = ms.compare_multisub_array(with_sub(delay_ms=6.0, polarity='inverted'))
        self.assertEqual(report['stated']['settings'][1],
                         {'name': 'sub_2', 'delay_ms': 6.0, 'polarity': -1, 'gain_db': 0.0})
        self.assertNotEqual(report['unaligned']['metrics'], report['stated']['metrics'])
        self.assertEqual(set(report['improvement']), {'over_unaligned', 'over_stated'})

    def test_yaml_of_stated_settings(self):
        report = ms.emit_yaml_report(with_sub(delay_ms=6.0), as_stated=True)
        self.assertEqual(report['settings_source'], 'stated')
        self.assertEqual(report['camilladsp']['config']['filters']['sub_2_delay']['parameters']['delay'], 6)

    def test_a_failed_yaml_report_is_only_comments(self):
        text = ms.format_report(ms.emit_yaml_report('unsafe_delay_fail'))
        self.assertTrue(all(line.startswith('#') for line in text.splitlines()))

    def test_nothing_better(self):
        report = {**optimized(base()), 'improved': False}
        self.assertIn('move a sub instead', ms.format_report(report))


# ---- command line --------------------------------------------------------------------------------
COMMANDS = ('optimize', 'evaluate', 'compare', 'emit-yaml')


@expand
class CommandLineTests(Case):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = ms.main(list(args))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def file(self, content):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name, 'setup.json')
        path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
        return str(path)

    def bad(self, *args):
        code, out, err = self.run_main(*args)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '))
        return err

    @each({f'{command}_{name}': (command, name) for command in COMMANDS for name in EVERY})
    def test_preset(self, case):
        code, out, err = self.run_main(case[0], '--preset', case[1])
        self.assertEqual((code, err), (1 if case[1] in FAILING else 0, ''))
        self.assertIn(case[1], out)

    @each({f'{command}_{name}': (command, name) for command in COMMANDS for name in EVERY})
    def test_preset_as_json(self, case):
        code, out, err = self.run_main(case[0], '--preset', case[1], '--json')
        report = json.loads(out)
        self.assertEqual((code, err), (0 if report['ok'] else 1, ''))
        self.assertEqual((report['report'], report['name']), case)

    @each(COMMANDS)
    def test_all(self, command):
        code, out, _ = self.run_main(command, '--all')
        self.assertEqual(code, 1)
        for name in EVERY:
            self.assertIn(name, out)
        code, out, _ = self.run_main(command, '--all', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['verdict'], len(report['reports'])), (1, 'FAIL', 8))

    def test_all_without_a_failure(self):
        with mock.patch.object(ms, 'PRESETS', {name: ms.PRESETS[name] for name in SAFE}):
            self.assertEqual(self.run_main('evaluate', '--all')[0], 0)

    def test_presets(self):
        code, out, err = self.run_main('presets')
        self.assertEqual((code, len(out.splitlines()), err), (0, 8, ''))
        code, out, _ = self.run_main('presets', '--json')
        self.assertEqual((code, json.loads(out)['presets']), (0, ms.list_presets()))

    @each(COMMANDS)
    def test_input(self, command):
        path = self.file(base())
        self.assertEqual(self.run_main(command, '--input', path)[0], 0)
        self.assertEqual(json.loads(self.run_main(command, '--input', path, '--json')[1])['name'], 'test')

    @each({'delay': with_sub(delay_ms=21), 'negative_delay': with_sub(delay_ms=-1), 'gain': with_sub(gain_db=1),
           'limiter': base(limiter_dbfs=0), 'play': base(play_minutes=241), 'ported': ported(30, None),
           'no_tuning': ported(None, 30)})
    def test_unsafe_input(self, setup):
        self.assertEqual(self.run_main('evaluate', '--input', self.file(setup))[0], 1)

    @each({'nan': b'{"room": NaN}', 'no_json': b'{', 'list': b'[]', 'text': b'"dual_front_corners"', 'empty': b'',
           'deep': b'[' * 5000, 'large': b' ' * (ms.MAX_INPUT_BYTES + 1),
           'bool': json.dumps(with_sub(gain_db=True)).encode(),
           'one_sub': json.dumps(base(subs=[{'position_m': [1, 1, 1]}])).encode()})
    def test_unusable_input(self, content):
        path = self.file(content)
        self.assertNotIn(path, self.bad('evaluate', '--input', path))
        code, out, err = self.run_main('evaluate', '--input', path, '--json')
        self.assertEqual((code, json.loads(out)['ok'], err.count('\n')), (2, False, 1))
        self.assertTrue(json.loads(out)['error']['code'])

    def test_no_such_file(self):
        self.bad('evaluate', '--input', self.file(b'') + '.missing')
        self.bad('evaluate', '--input', 'a\0b')

    def test_not_a_regular_file(self):
        self.bad('evaluate', '--input', str(ROOT))
        self.bad('evaluate', '--input', os.devnull)

    @each({'nothing': (), 'unknown_command': ('play',), 'no_source': ('optimize',),
           'two_sources': ('optimize', '--all', '--preset', 'dual_front_corners'),
           'unknown_preset': ('optimize', '--preset', 'x'), 'empty_preset': ('optimize', '--preset', ''),
           'unknown_option': ('optimize', '--all', '--boost'), 'shortened': ('optimize', '--pre', 'dual_front_corners'),
           'preset_of_presets': ('presets', '--all'), 'stated_elsewhere': ('optimize', '--all', '--as-stated')})
    def test_wrong_arguments(self, args):
        self.bad(*args)

    @each({'main': (), **{command: (command,) for command in (*COMMANDS, 'presets')}})
    def test_help(self, args):
        code, out, err = self.run_main(*args, '--help')
        self.assertEqual((code, err), (0, ''))
        self.assertIn('usage:', out)

    def test_as_stated(self):
        path = self.file(with_sub(delay_ms=6.25))
        self.assertIn('delay: 6.25', self.run_main('emit-yaml', '--input', path, '--as-stated')[1])

    def test_yaml_output_can_be_read(self):
        out = self.run_main('emit-yaml', '--preset', 'ported_sub_safety_check')[1]
        self.assertEqual(read_yaml(out), optimized('ported_sub_safety_check')['camilladsp']['config'])


@expand
class PipeTests(Case):
    """In a process of its own, as the interpreter flushes stdout once more at its end."""

    def module(self, *args, **options):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.multisub_optimizer_engine', *args],
                              text=True, cwd=ROOT, timeout=60, **options)

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    @each({'pass': (('evaluate', '--preset', 'dual_front_corners'), 0),
           'pass_json': (('evaluate', '--preset', 'dual_front_corners', '--json'), 0),
           'fail': (('evaluate', '--preset', 'unsafe_delay_fail'), 1),
           'fail_json': (('evaluate', '--preset', 'positive_gain_fail', '--json'), 1),
           'optimize': (('optimize', '--preset', 'dual_midwall_opposing', '--json'), 0),
           'compare': (('compare', '--preset', 'unsafe_delay_fail'), 1),
           'yaml': (('emit-yaml', '--preset', 'dual_midwall_opposing'), 0),
           'yaml_fail': (('emit-yaml', '--preset', 'unsafe_delay_fail'), 1),
           'all': (('evaluate', '--all', '--json'), 1),
           'presets': (('presets',), 0), 'presets_json': (('presets', '--json'), 0), 'help': (('--help',), 0),
           'help_of_a_command': (('optimize', '--help'), 0),
           'invalid': (('evaluate', '--preset', 'unknown', '--json'), 2)})
    def test_a_reader_that_left(self, case):
        args, code = case
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = self.module(*args, stdout=writer, stderr=subprocess.PIPE)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stderr), (code, ''))

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    @each({'no_command': (), 'unknown_command': ('play',), 'no_source': ('optimize',),
           'unknown_preset': ('evaluate', '--preset', 'x')})
    def test_wrong_arguments_and_nobody_reads_stderr(self, args):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = self.module(*args, stdout=subprocess.PIPE, stderr=writer)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stdout), (2, ''))

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    @each({'pass': ('evaluate', '--preset', 'dual_front_corners'),
           'fail': ('evaluate', '--preset', 'unsafe_delay_fail'),
           'yaml': ('emit-yaml', '--preset', 'dual_midwall_opposing', '--as-stated'), 'json': ('presets', '--json'),
           'invalid': ('evaluate', '--preset', 'x', '--json'), 'help': ('--help',)})
    def test_a_full_disk_is_an_error(self, args):
        with open('/dev/full', 'w') as full:
            done = self.module(*args, stdout=full, stderr=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1), done.stderr)
        self.assertTrue(done.stderr.startswith('error: output: '))

    @each({'pass': ('dual_front_corners', 0), 'fail': ('unsafe_delay_fail', 1), 'invalid': ('unknown', 2)})
    def test_exit_status(self, case):
        done = self.module('evaluate', '--preset', case[0], capture_output=True)
        self.assertEqual(done.returncode, case[1])
        self.assertEqual(bool(done.stderr), case[1] == 2)

    @each({'pass': ('dual_front_corners', 0), 'fail': ('unsafe_delay_fail', 1), 'invalid': ('unknown', 2)})
    def test_closed_streams(self, case):
        """Python sets sys.stdout and sys.stderr to None then."""
        with mock.patch.object(ms.sys, 'stdout', None), mock.patch.object(ms.sys, 'stderr', None):
            self.assertEqual(ms.main(['evaluate', '--preset', case[0], '--json']), case[1])


@expand
class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')

    def test_standard_library_only(self):
        for node in ast.walk(ast.parse(self.TEXT)):
            if isinstance(node, ast.Import):
                self.assertLessEqual({item.name for item in node.names}, sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertTrue(node.level == 1 or node.module in sys.stdlib_module_names, node.module)

    @each(['random', 'time', 'socket', 'subprocess', 'environ', 'getenv', 'yaml.'])
    def test_does_not_use(self, word):
        """No chance, clock, network, process or environment."""
        tree = ast.parse(self.TEXT)
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        names |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
        names |= {item.name for node in ast.walk(tree) if isinstance(node, ast.Import) for item in node.names}
        self.assertNotIn(word.rstrip('.'), names)

    def test_setup_cannot_be_changed(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            ms.parse_setup(base()).limiter_dbfs = 0

    def test_the_error(self):
        error = ms.MultisubEngineError('x: is wrong', 'some_code')
        self.assertIsInstance(error, ValueError)
        self.assertEqual(ms.error_payload(error), {'code': 'some_code', 'message': 'x: is wrong'})


if __name__ == '__main__':
    unittest.main()
