"""Room modes, Bonello, SBIR, keep-outs, the search, the safety limits, the presets and the command line of the engine.

Standard library only. No device, sound or network. Every room is synthetic, and the expected numbers are worked out
here from the formulas, not taken from the module. ``@each`` turns every row of a table into a test method of its own,
so that a failure names its row. Reports of the presets are computed once and shared.
"""
import cmath
import contextlib
import dataclasses
import functools
import io
import itertools
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import placement_optimizer_engine as pe

NAN, INF = math.nan, math.inf
OPTIMIZE = pe.optimize_placement             # cached_presets() replaces the one in the module
C = 343.0
SEAT = {'name': 'bench', 'x': 1.45, 'y': 2.4, 'z': 1.2}
SMALL = {'length_m': 3.7, 'width_m': 2.9, 'height_m': 2.4, 'listening_positions': [SEAT], 'grid_step_m': 1.0}
SECOND_SEAT = {'name': 'stool', 'x': 0.9, 'y': 3.1, 'z': 1.0}
POOR_BASELINE = {'left': {'x': 0.6, 'y': 0.6, 'z': 1.2}, 'right': {'x': 2.3, 'y': 0.6, 'z': 1.2},
                 'sub': {'x': 1.45, 'y': 0.4, 'z': 0.25}}
NOT_NUMBERS = {'nan': NAN, 'plus_inf': INF, 'minus_inf': -INF, 'true': True, 'false': False}
NUMERIC_FIELDS = ('length_m', 'width_m', 'height_m', 'wall_alpha', 'floor_alpha', 'ceiling_alpha',
                  'speed_of_sound_mps', 'crossover_hz', 'wall_clearance_m', 'speaker_margin_m', 'grid_step_m',
                  'delay_ms', 'requested_null_boost_db', 'requested_null_boost_hz', 'limiter_dbfs',
                  'sweep_ceiling_dbfs', 'identify_ceiling_dbfs', 'play_cap_minutes')

# name: (status, exit code, codes)
VERDICTS = {
    'standard-2car-garage-21': ('PASS', 0, ('SAFETY_LIMITS_OK', 'MODAL_SPACING_OK', 'PLACEMENT_FOUND',
                                            'SBIR_PASSBAND_CLEAR', 'BASELINE_SBIR_NULL_REMOVED')),
    'single-car-woodshop': ('PASS', 0, ('SAFETY_LIMITS_OK', 'MODAL_SPACING_OK', 'PLACEMENT_FOUND',
                                        'SBIR_PASSBAND_CLEAR', 'BASELINE_SBIR_NULL_REMOVED')),
    'flush-wall-mains-sbir-fix': ('PASS', 0, ('SAFETY_LIMITS_OK', 'MODAL_SPACING_OK', 'PLACEMENT_FOUND',
                                              'SBIR_PASSBAND_CLEAR', 'BASELINE_SBIR_NULL_REMOVED')),
    'cube-garage-modal-cluster': ('WARN', 0, ('SAFETY_LIMITS_OK', 'MODAL_CLUSTER_WARN', 'PLACEMENT_FOUND',
                                              'SBIR_PASSBAND_CLEAR', 'BASELINE_SBIR_NULL_REMOVED')),
    'trapped-sbir-midbass-null': ('WARN', 0, ('SAFETY_LIMITS_OK', 'MODAL_SPACING_OK', 'PLACEMENT_FOUND',
                                              'SEVERE_SBIR_PASSBAND_NULL_WARN')),
    'boost-to-fill-null-refused': ('FAIL', 1, ('NULL_BOOST_FORBIDDEN', 'MODAL_SPACING_OK', 'PLACEMENT_FOUND',
                                               'SBIR_PASSBAND_CLEAR')),
    'impossible-keepout-zones': ('FAIL', 1, ('SAFETY_LIMITS_OK', 'MODAL_SPACING_OK', 'NO_VALID_PLACEMENT_FAIL')),
    'unsafe-limiter-and-playcap': ('FAIL', 1, ('UNSAFE_LIMITER_CEILING', 'PLAY_CAP_EXCEEDED', 'MODAL_SPACING_OK',
                                               'PLACEMENT_FOUND', 'SBIR_PASSBAND_CLEAR'))}
PLACED = tuple(name for name in VERDICTS if name != 'impossible-keepout-zones')
WITH_BASELINE = ('standard-2car-garage-21', 'single-car-woodshop', 'flush-wall-mains-sbir-fix',
                 'cube-garage-modal-cluster')


def each(table):
    """Run the method once per row. A dict gives the names; other rows are named after their values."""
    rows = table.items() if isinstance(table, dict) else ((row, row) for row in table)

    def mark(method):
        method.rows = [(key, row if isinstance(row, tuple) else (row,)) for key, row in rows]
        return method
    return mark


def slug(key):
    text = '_'.join(map(str, key)) if isinstance(key, tuple) else str(key)
    return ''.join(letter if letter.isalnum() else '_' for letter in
                   text.replace('-', 'm' if text[1:2].isdigit() else '_').replace('.', 'p')).lower()


class Case(unittest.TestCase):
    def __init_subclass__(cls, **options):
        super().__init_subclass__(**options)
        for name, method in list(vars(cls).items()):
            for key, row in getattr(method, 'rows', ()):
                full = f'test_{name}__{slug(key)}'
                assert full not in vars(cls), full

                def run(self, method=method, row=row):
                    method(self, *row)
                run.__name__, run.__qualname__ = full, f'{cls.__qualname__}.{full}'
                setattr(cls, full, run)

    def refuses(self, name, call, *values, code=None, **named):
        with self.assertRaises(pe.PlacementOptimizerError) as caught:
            call(*values, **named)
        self.assertTrue(str(caught.exception).startswith(name), str(caught.exception))
        if code:
            self.assertEqual(caught.exception.code, code)


@functools.cache
def preset(name):
    return OPTIMIZE(name)


@functools.cache
def small():
    return pe.optimize_placement(**SMALL)


@functools.cache
def small_with_baseline():
    return pe.optimize_placement(**{**SMALL, 'listening_positions': [SEAT, SECOND_SEAT], 'grid_step_m': 0.4,
                                    'baseline': POOR_BASELINE})


def config(**changes):
    return pe.build_config(**{**SMALL, **changes})


def box(*bounds, name='box'):
    return dict(zip(('name', 'x_min', 'x_max', 'y_min', 'y_max', 'z_min', 'z_max'), (name, *bounds)))


def without(item, key):
    return {name: value for name, value in item.items() if name != key}


def cli(*arguments, stdin=None):
    """(exit code, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    data = stdin if isinstance(stdin, bytes) else (stdin or '').encode()
    with (contextlib.redirect_stdout(out), contextlib.redirect_stderr(err),
          mock.patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(data), encoding='utf-8'))):
        code = pe.main(list(arguments))
    return code, out.getvalue(), err.getvalue()


def _from_cache(preset):                    # the name of the argument is part of the interface
    return globals()['preset'](preset)


def cached_presets():
    """Let main() use the shared reports of the presets."""
    return mock.patch.object(pe, 'optimize_placement', _from_cache)


# ---- modes ---------------------------------------------------------------------------------------
class ModeFormula(Case):
    @each({'length': ((1, 0, 0), 343 / 2 / 5), 'width': ((0, 1, 0), 343 / 2 / 4), 'height': ((0, 0, 1), 343 / 2 / 2.5),
           'second_length': ((2, 0, 0), 343 / 5), 'third_width': ((0, 3, 0), 3 * 343 / 8)})
    def axial(self, order, expected):
        self.assertAlmostEqual(pe.mode_frequency(*order, 5, 4, 2.5), expected, places=9)

    @each([(1, 1, 0), (1, 0, 1), (0, 1, 1), (2, 1, 0), (0, 2, 3), (1, 1, 1), (2, 1, 1), (3, 2, 1)])
    def combined(self, nx, ny, nz):
        expected = C / 2 * math.sqrt((nx / 5) ** 2 + (ny / 4) ** 2 + (nz / 2.5) ** 2)
        self.assertAlmostEqual(pe.mode_frequency(nx, ny, nz, 5, 4, 2.5), expected, places=9)

    def test_three_four_five_triangle(self):
        self.assertAlmostEqual(pe.mode_frequency(1, 1, 0, 4, 3, 2.5, 336), 70)  # 168 * 5 / 12

    def test_order_zero_is_the_pressure_mode(self):
        self.assertEqual(pe.mode_frequency(0, 0, 0, 5, 4, 2.5), 0)

    def test_scales_with_the_speed_of_sound(self):
        self.assertAlmostEqual(pe.mode_frequency(1, 2, 1, 5, 4, 3, 350) / pe.mode_frequency(1, 2, 1, 5, 4, 3, 343),
                               350 / 343)

    def test_halves_in_a_room_twice_the_size(self):
        self.assertAlmostEqual(pe.mode_frequency(1, 2, 1, 10, 8, 6), pe.mode_frequency(1, 2, 1, 5, 4, 3) / 2)

    @each({'axial_x': (1, 0, 0, 'axial'), 'axial_y': (0, 3, 0, 'axial'), 'axial_z': (0, 0, 2, 'axial'),
           'tangential_xy': (1, 1, 0, 'tangential'), 'tangential_xz': (2, 0, 1, 'tangential'),
           'tangential_yz': (0, 1, 1, 'tangential'), 'oblique': (1, 2, 3, 'oblique')})
    def kind(self, nx, ny, nz, expected):
        self.assertEqual(pe.classify_mode(nx, ny, nz), expected)

    def test_kind_of_the_pressure_mode_is_refused(self):
        self.refuses('nx', pe.classify_mode, 0, 0, 0)

    @each({'negative': -1, 'fraction': 1.0, 'bool': True, 'text': '1', 'none': (None,)})
    def bad_order(self, value):
        for index, name in enumerate(('nx', 'ny', 'nz')):
            orders = [1, 1, 1]
            orders[index] = value
            self.refuses(name, pe.mode_frequency, *orders, 5, 4, 3)

    @each({'length': 0, 'width': 1, 'height': 2, 'speed': 3})
    def bad_size(self, index):
        name = ('length_m', 'width_m', 'height_m', 'speed_of_sound_mps')[index]
        for value in (0, -1, NAN, INF, True, '4'):
            sizes = [5, 4, 3, C]
            sizes[index] = value
            self.refuses(name, pe.mode_frequency, 1, 0, 0, *sizes)


class RoomModes(Case):
    ROOM = 6.4, 6.1, 2.8

    @classmethod
    def setUpClass(cls):
        cls.modes = pe.room_modes(*cls.ROOM)

    def test_same_as_a_brute_force_list(self):
        expected = []
        for order in itertools.product(range(13), repeat=3):
            value = C / 2 * math.sqrt(sum((n / size) ** 2 for n, size in zip(order, self.ROOM)))
            if 20 <= value <= 250:
                expected.append(order)
        self.assertCountEqual([mode.order for mode in self.modes], expected)

    def test_sorted_by_frequency(self):
        found = [mode.frequency_hz for mode in self.modes]
        self.assertEqual(found, sorted(found))

    def test_equal_frequencies_are_sorted_by_order(self):
        self.assertEqual([mode.order for mode in pe.room_modes(4, 4, 4)[:3]], [(0, 0, 1), (0, 1, 0), (1, 0, 0)])

    def test_within_20_to_250_hz(self):
        self.assertGreaterEqual(self.modes[0].frequency_hz, 20)
        self.assertLessEqual(self.modes[-1].frequency_hz, 250)

    def test_no_pressure_mode(self):
        self.assertNotIn((0, 0, 0), [mode.order for mode in pe.room_modes(5, 4, 3, low_hz=0)])

    def test_each_order_once(self):
        self.assertEqual(len({mode.order for mode in self.modes}), len(self.modes))

    def test_all_three_kinds(self):
        self.assertEqual({mode.kind for mode in self.modes}, {'axial', 'tangential', 'oblique'})

    def test_frequencies_follow_the_formula(self):
        for mode in self.modes:
            self.assertAlmostEqual(mode.frequency_hz, pe.mode_frequency(*mode.order, *self.ROOM), places=9)

    def test_limits_belong_to_the_range(self):
        # c / 2 / L = 25 Hz and 50 Hz are exact here.
        found = pe.room_modes(8, 1.5, 1.5, 400, 25, 50)
        self.assertEqual([mode.order for mode in found], [(1, 0, 0), (2, 0, 0)])

    def test_mode_below_20_hz_is_left_out(self):
        self.assertNotIn((1, 0, 0), [mode.order for mode in pe.room_modes(10, 4, 3)])  # 17.15 Hz

    def test_swapped_axes_have_the_same_frequencies(self):
        first, second = (sorted(mode.frequency_hz for mode in pe.room_modes(*room)) for room in ((5, 4, 3), (3, 5, 4)))
        self.assertEqual(len(first), len(second))
        for one, two in zip(first, second):
            self.assertAlmostEqual(one, two)

    def test_too_many_modes_are_refused(self):
        self.refuses('high_hz', pe.room_modes, 20, 20, 20, C, 20, 20000)

    def test_negative_low_limit_is_refused(self):
        self.refuses('low_hz', pe.room_modes, 5, 4, 3, C, -1)

    def test_empty_range(self):
        self.assertEqual(pe.room_modes(5, 4, 3, C, 20, 21), ())


class Reverberation(Case):
    def setUp(self):
        self.room = pe.reverberation(6, 5, 3, 0.1, 0.05, 0.2)
        self.absorption = 66 * 0.1 + 30 * 0.05 + 30 * 0.2       # walls 2 * (6 + 5) * 3

    def test_volume(self):
        self.assertAlmostEqual(self.room.volume_m3, 90)

    def test_surface(self):
        self.assertAlmostEqual(self.room.surface_m2, 126)

    def test_mean_alpha(self):
        self.assertAlmostEqual(self.room.mean_alpha, self.absorption / 126)

    def test_sabine(self):
        self.assertAlmostEqual(self.room.rt60_sabine_s, 0.161 * 90 / self.absorption)

    def test_eyring(self):
        self.assertAlmostEqual(self.room.rt60_s, 0.161 * 90 / (-126 * math.log(1 - self.absorption / 126)))

    def test_eyring_is_shorter_than_sabine(self):
        self.assertLess(self.room.rt60_s, self.room.rt60_sabine_s)

    def test_schroeder(self):
        self.assertAlmostEqual(self.room.schroeder_hz, 2000 * math.sqrt(self.room.rt60_s / 90))

    def test_schroeder_by_hand(self):
        self.assertAlmostEqual(pe.schroeder_frequency(0.5, 50), 200)

    def test_full_absorber_has_no_reverberation(self):
        room = pe.reverberation(6, 5, 3, 1, 1, 1)
        self.assertEqual((room.rt60_s, room.schroeder_hz), (0, 0))

    def test_more_absorption_is_shorter(self):
        self.assertLess(pe.reverberation(6, 5, 3, 0.4).rt60_s, pe.reverberation(6, 5, 3, 0.1).rt60_s)

    def test_schroeder_without_volume_is_refused(self):
        self.refuses('volume_m3', pe.schroeder_frequency, 0.5, 0)

    def test_negative_rt60_is_refused(self):
        self.refuses('rt60_s', pe.schroeder_frequency, -0.1, 50)

    @each(['wall_alpha', 'floor_alpha', 'ceiling_alpha'])
    def alpha_out_of_range(self, name):
        for value in (0, -0.1, 1.01, NAN, True):
            self.refuses(name, pe.reverberation, 6, 5, 3, **{name: value})


class Coupling(Case):
    ROOM = 6.0, 4.0, 2.5                     # length, width, height
    A, B = pe.Point(0.7, 1.1, 0.4), pe.Point(2.9, 4.3, 1.6)

    @each([(1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0), (2, 1, 0), (1, 2, 1), (3, 3, 2)])
    def symmetric(self, *order):
        self.assertAlmostEqual(pe.modal_coupling(order, self.A, self.B, *self.ROOM),
                               pe.modal_coupling(order, self.B, self.A, *self.ROOM), places=12)

    @each([1, 3, 5, 7])
    def odd_order_has_a_node_in_the_middle(self, order):
        middle = pe.Point(2.0, 3.0, 1.25)
        for axis in range(3):
            orders = [0, 0, 0]
            orders[axis] = order
            self.assertAlmostEqual(pe.modal_coupling(orders, middle, self.B, *self.ROOM), 0, places=12)

    @each([2, 4, 6])
    def even_order_has_an_antinode_in_the_middle(self, order):
        self.assertAlmostEqual(abs(pe.mode_shape((order, 0, 0), pe.Point(1, 3.0, 1), *self.ROOM)), 1, places=12)

    def test_first_order_runs_along_the_length(self):
        self.assertAlmostEqual(pe.mode_shape((1, 0, 0), pe.Point(0.3, 1.5, 0.9), *self.ROOM), math.cos(math.pi / 4))

    def test_second_order_runs_along_the_width(self):
        self.assertAlmostEqual(pe.mode_shape((0, 1, 0), pe.Point(1.0, 0.3, 0.9), *self.ROOM), math.cos(math.pi / 4))

    def test_third_order_runs_along_the_height(self):
        self.assertAlmostEqual(pe.mode_shape((0, 0, 1), pe.Point(0.3, 0.9, 0.625), *self.ROOM), math.cos(math.pi / 4))

    def test_corner_drives_every_mode_fully(self):
        for order in itertools.product(range(4), repeat=3):
            self.assertEqual(pe.mode_shape(order, pe.Point(0, 0, 0), *self.ROOM), 1)

    def test_opposite_walls_have_opposite_signs_for_an_odd_order(self):
        self.assertAlmostEqual(pe.modal_coupling((1, 0, 0), pe.Point(1, 0, 1), pe.Point(1, 6, 1), *self.ROOM), -1)

    def test_never_above_one(self):
        for order in itertools.product(range(4), repeat=3):
            self.assertLessEqual(abs(pe.modal_coupling(order, self.A, self.B, *self.ROOM)), 1)


class Response(Case):
    def test_grid(self):
        grid = pe.frequency_grid()
        self.assertEqual((grid[0], grid[-1]), (20, 250))
        self.assertAlmostEqual(grid[24], 40)
        self.assertTrue(all(low < high for low, high in zip(grid, grid[1:])))

    def test_grid_of_whole_octaves_has_no_double_end(self):
        self.assertEqual(pe.frequency_grid(20, 80, 1), (20, 40, 80))

    @each({'equal': (50, 50), 'reversed': (80, 40)})
    def grid_without_a_range(self, low, high):
        self.refuses('low_hz', pe.frequency_grid, low, high)

    @each([30, 46.4, 80, 133, 249])
    def follows_the_green_function(self, frequency):
        settings = config()
        size, volume = (3.7, 2.9, 2.4), 3.7 * 2.9 * 2.4
        source, seat = pe.Point(0.4, 0.5, 1.1), settings.listening_positions[0]
        damping = 6.908 / pe.reverberation(*size).rt60_s
        wave, total = 2 * math.pi * frequency / C, 0
        for order in itertools.product(range(9), repeat=3):
            square = sum((math.pi * n / side) ** 2 for n, side in zip(order, size))
            if math.sqrt(square) * C / 2 / math.pi <= 300:
                shape = math.prod(math.cos(n * math.pi * a / side) * math.cos(n * math.pi * b / side)
                                  for n, side, a, b in zip(order, size, (source.y, source.x, source.z),
                                                           (seat.y, seat.x, seat.z)))
                total += 2 ** sum(n > 0 for n in order) * shape / (square - wave ** 2 + 2j * wave * damping / C)
        expected = 20 * math.log10(4 * math.pi * cmath.polar(total)[0] / volume)
        self.assertAlmostEqual(pe.modal_response_db(settings, [source], [frequency])['bench'][0], expected, places=6)

    def test_source_and_listener_can_be_swapped(self):
        one = config(listening_positions=[{'name': 'a', 'x': 0.5, 'y': 0.6, 'z': 1.0}])
        two = config(listening_positions=[{'name': 'a', 'x': 2.0, 'y': 3.0, 'z': 0.4}])
        for first, second in zip(pe.modal_response_db(one, [pe.Point(2.0, 3.0, 0.4)])['a'],
                                 pe.modal_response_db(two, [pe.Point(0.5, 0.6, 1.0)])['a']):
            self.assertAlmostEqual(first, second, places=9)

    def test_two_sources_in_one_place_are_as_loud_as_one(self):
        point = pe.Point(0.5, 0.5, 1)
        self.assertEqual(pe.modal_response_db(config(), [point, point]), pe.modal_response_db(config(), [point]))

    def test_every_listener_has_a_curve(self):
        found = pe.modal_response_db(config(listening_positions=[SEAT, SECOND_SEAT]), [pe.Point(0.5, 0.5, 1)])
        self.assertEqual(list(found), ['bench', 'stool'])
        self.assertEqual({len(curve) for curve in found.values()}, {len(pe.frequency_grid())})


# ---- Bonello -------------------------------------------------------------------------------------
class BonelloCheck(Case):
    @each({'two_car': (6.4, 6.1, 2.8), 'woodshop': (6.0, 3.4, 2.6), 'one_car': (6.5, 4.2, 2.7), 'large': (7, 5, 3)})
    def rectangular_room_passes(self, *room):
        found = pe.bonello_check(*room)
        self.assertFalse(found.flagged)
        self.assertEqual((found.significant_decreases, found.clusters), ((), ()))

    @each({'cube_3': (3, 3, 3), 'cube_4': (4, 4, 4), 'nearly_a_cube': (4, 4, 3.9), 'square': (5, 5, 2.5),
           'square_6': (6, 6, 3), 'double_length': (8, 4, 2.7)})
    def regular_room_is_flagged(self, *room):
        self.assertTrue(pe.bonello_check(*room).flagged)

    @each({'cube': ((4, 4, 4), True), 'square': ((5, 5, 2.5), True), 'rectangular': ((7, 5, 3), False)})
    def finding(self, room, flagged):
        report = pe.optimize_placement(length_m=room[0], width_m=room[1], height_m=room[2], grid_step_m=1.0, top_n=1,
                                       listening_positions=[{'name': 'seat', 'x': 1.8, 'y': 2.9, 'z': 1.2}])
        self.assertEqual('MODAL_CLUSTER_WARN' in report.codes, flagged)
        self.assertEqual('MODAL_SPACING_OK' in report.codes, not flagged)

    def test_monotonic_room_has_no_decrease(self):
        found = pe.bonello_check(7, 5, 3)
        counts = [band.count for band in found.bands]
        self.assertEqual(counts, sorted(counts))
        self.assertEqual(found.decreases, ())

    def test_cube_stacks_the_first_axial_modes(self):
        cluster = pe.bonello_check(4, 4, 4).clusters[0]
        self.assertEqual({mode.order for mode in cluster}, {(1, 0, 0), (0, 1, 0), (0, 0, 1)})

    def test_bands_are_third_octaves(self):
        bands = pe.bonello_check(6, 5, 3).bands
        self.assertEqual([band.nominal_hz for band in bands], [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250])
        for band in bands:
            self.assertAlmostEqual(band.high_hz / band.low_hz, 10 ** 0.1)

    def test_bands_join(self):
        bands = pe.bonello_check(6, 5, 3).bands
        for low, high in zip(bands, bands[1:]):
            self.assertAlmostEqual(low.high_hz, high.low_hz)

    def test_counts_match_the_modes(self):
        found = pe.bonello_check(6, 5, 3)
        for band in found.bands:
            modes = [mode for mode in pe.room_modes(6, 5, 3, C, 10, 300)
                     if band.low_hz <= mode.frequency_hz < band.high_hz]
            self.assertEqual(band.count, len(modes))

    @each({'cube': (4, 4, 4), 'two_car': (6.4, 6.1, 2.8), 'square': (5, 5, 2.5)})
    def decreases_are_the_lower_counts(self, *room):
        found = pe.bonello_check(*room)
        expected = [high.nominal_hz for low, high in zip(found.bands, found.bands[1:]) if high.count < low.count]
        self.assertEqual(list(found.decreases), expected)
        self.assertLessEqual(set(found.significant_decreases), set(expected))

    def test_single_lost_mode_is_not_significant(self):
        found = pe.bonello_check(6, 3.4, 2.6)
        self.assertTrue(found.decreases)
        self.assertFalse(found.significant_decreases)


# ---- boundaries ----------------------------------------------------------------------------------
class Boundaries(Case):
    @each({'front': 1.0, 'rear': 5.0, 'left': 0.8, 'right': 3.2, 'floor': 1.2, 'ceiling': 1.5})
    def distance(self, expected):
        name = self._testMethodName.split('__')[1]
        found = pe.boundary_distances(pe.Point(0.8, 1.0, 1.2), 6.0, 4.0, 2.7)
        self.assertAlmostEqual(found[name], expected)

    def test_six_boundaries(self):
        self.assertEqual(tuple(pe.boundary_distances(pe.Point(1, 1, 1), 6, 4, 3)),
                         ('front', 'rear', 'left', 'right', 'floor', 'ceiling'))

    @each({'0p70_m': (0.70, 122.5), '0p65_m': (0.65, 131.923), '1_m': (1.0, 85.75), '0p343_m': (0.343, 250.0),
           '0p15_m': (0.15, 571.667)})
    def quarter_wave(self, distance, expected):
        self.assertAlmostEqual(pe.quarter_wave_null_hz(distance), expected, places=3)

    @each({'0p70_m': (0.70, 245.0), '1_m': (1.0, 171.5), '2_m': (2.0, 85.75)})
    def half_wave(self, distance, expected):
        self.assertAlmostEqual(pe.half_wave_reinforcement_hz(distance), expected)

    def test_reinforcement_is_an_octave_above_the_null(self):
        self.assertAlmostEqual(pe.half_wave_reinforcement_hz(0.83), 2 * pe.quarter_wave_null_hz(0.83))

    def test_speed_of_sound(self):
        self.assertAlmostEqual(pe.quarter_wave_null_hz(1, 360), 90)

    @each({'quarter': 'quarter_wave_null_hz', 'half': 'half_wave_reinforcement_hz'})
    def bad_distance(self, function):
        for value in (0, -1, NAN, INF, True, '1'):
            self.refuses('distance_m', getattr(pe, function), value)
        self.refuses('speed_of_sound_mps', getattr(pe, function), 1, 0)

    @each({'0p05': 0.05, '0p12': 0.12, '0p3': 0.3, '0p75': 0.75, '0p99': 0.99})
    def notch(self, alpha):
        self.assertAlmostEqual(pe.notch_depth_db(alpha), 20 * math.log10(1 - math.sqrt(1 - alpha)))

    def test_notch_by_hand(self):
        self.assertAlmostEqual(pe.notch_depth_db(0.75), 20 * math.log10(0.5))

    def test_full_absorber_has_no_notch(self):
        self.assertEqual(pe.notch_depth_db(1), 0)

    def test_notch_is_limited(self):
        self.assertEqual(pe.notch_depth_db(1e-6), -60)
        self.assertEqual(pe.notch_depth_db(1e-300), -60)

    def test_more_absorption_is_shallower(self):
        depths = [pe.notch_depth_db(alpha / 20) for alpha in range(1, 21)]
        self.assertEqual(depths, sorted(depths))

    @each({'zero': 0, 'negative': -0.1, 'above_one': 1.1, 'nan': NAN, 'bool': True})
    def bad_alpha(self, value):
        self.refuses('alpha', pe.notch_depth_db, value)


class SbirNulls(Case):
    ROOM = {'length_m': 6.5, 'width_m': 4.2, 'height_m': 2.7, 'listening_positions': [
        {'name': 'seat', 'x': 2.1, 'y': 3.6, 'z': 1.5}]}

    def nulls(self, x=2.1, y=0.7, z=1.2, **changes):
        settings = pe.build_config(**{**self.ROOM, **changes})
        return {item.boundary: item for item in pe.sbir_nulls(pe.Point(x, y, z), settings)}

    def test_front_wall_at_70_cm(self):
        front = self.nulls()['front']
        self.assertAlmostEqual(front.null_hz, 122.5)
        self.assertAlmostEqual(front.reinforce_hz, 245)
        self.assertTrue(front.in_passband and front.severe)

    def test_all_six_walls_use_their_own_distance(self):
        distances = {'front': 0.7, 'rear': 5.8, 'left': 1.0, 'right': 3.2, 'floor': 1.2, 'ceiling': 1.5}
        for name, item in self.nulls(x=1.0).items():
            self.assertAlmostEqual(item.distance_m, distances[name])
            self.assertAlmostEqual(item.null_hz, 343 / 4 / distances[name])

    def test_alpha_of_each_surface(self):
        found = self.nulls(wall_alpha=0.2, floor_alpha=0.03, ceiling_alpha=0.4)
        self.assertEqual({name: item.alpha for name, item in found.items()},
                         {**dict.fromkeys(('front', 'rear', 'left', 'right'), 0.2), 'floor': 0.03, 'ceiling': 0.4})

    # null = 343 / (4 * y)
    @each({'inside': (1.0, 80, True), 'at_crossover': (343 / 320, 80, True), 'just_below_crossover': (1.08, 80, False),
           'at_250_hz': (0.343, 80, True), 'above_250_hz': (0.342, 80, False), 'high_crossover': (0.7, 130, False),
           'low_crossover': (1.6, 50, True)})
    def passband(self, distance, crossover, inside):
        front = self.nulls(y=distance, crossover_hz=crossover)['front']
        self.assertEqual((front.in_passband, front.severe), (inside, inside))

    def test_flush_mounting_moves_the_null_out(self):
        front = self.nulls(y=0.15)['front']
        self.assertAlmostEqual(front.null_hz, 343 / 0.6)
        self.assertFalse(front.in_passband or front.severe)

    @each(['floor', 'ceiling'])
    def not_judged(self, name):
        item = self.nulls(z=1.35, floor_alpha=0.05, ceiling_alpha=0.05)[name]
        self.assertAlmostEqual(item.null_hz, 343 / 5.4)
        item = self.nulls(z=0.9 if name == 'floor' else 1.8, floor_alpha=0.05, ceiling_alpha=0.05)[name]
        self.assertTrue(item.in_passband)
        self.assertFalse(item.severe)

    # -10 dB is at alpha = 1 - (1 - 10 ** -0.5) ** 2 = 0.5325
    @each({'below': (0.53, True), 'above': (0.54, False), 'full': (1.0, False)})
    def absorber(self, alpha, severe):
        front = self.nulls(wall_alpha=alpha)['front']
        self.assertTrue(front.in_passband)
        self.assertEqual(front.severe, severe)

    def test_at_the_wall_there_is_no_null(self):
        front = self.nulls(y=0)['front']
        self.assertEqual((front.null_hz, front.reinforce_hz, front.in_passband, front.severe),
                         (None, None, False, False))


# ---- keep-outs -----------------------------------------------------------------------------------
class KeepOuts(Case):
    BOX = pe.Box('bench', 1.0, 2.0, 1.0, 2.0, 0.0, 1.0)

    @each({'inside': (1.5, 1.5, 0.5), 'on_x_min': (1.0, 1.5, 0.5), 'on_x_max': (2.0, 1.5, 0.5),
           'on_y_min': (1.5, 1.0, 0.5), 'on_y_max': (1.5, 2.0, 0.5), 'on_z_min': (1.5, 1.5, 0.0),
           'on_z_max': (1.5, 1.5, 1.0), 'corner': (2.0, 2.0, 1.0)})
    def in_the_box(self, *point):
        self.assertTrue(pe.in_box(pe.Point(*point), self.BOX))

    @each({'left': (0.99, 1.5, 0.5), 'right': (2.01, 1.5, 0.5), 'front': (1.5, 0.99, 0.5), 'rear': (1.5, 2.01, 0.5),
           'above': (1.5, 1.5, 1.01)})
    def next_to_the_box(self, *point):
        self.assertFalse(pe.in_box(pe.Point(*point), self.BOX))
        self.assertTrue(pe.in_box(pe.Point(*point), self.BOX, 0.1))

    def test_margin_belongs_to_the_box(self):
        self.assertTrue(pe.in_box(pe.Point(2.1, 1.5, 0.5), self.BOX, 0.1))
        self.assertFalse(pe.in_box(pe.Point(2.11, 1.5, 0.5), self.BOX, 0.1))

    def reason(self, *point, **changes):
        return pe.blocking_reason(pe.Point(*point), config(**changes))

    @each({'inside': (0.6, 0.6, 0.5, 'keep_out:shelf'), 'surface': (0.8, 0.6, 0.5, 'keep_out:shelf'),
           'margin': (0.89, 0.6, 0.5, 'keep_out:shelf'), 'outside_margin': (0.95, 0.6, 0.5, None),
           'above': (0.6, 0.6, 1.2, None)})
    def reason_of_a_keep_out(self, x, y, z, expected):
        self.assertEqual(self.reason(x, y, z, keep_outs=[box(0.4, 0.8, 0.4, 0.8, 0, 1, name='shelf')]), expected)

    def test_no_margin(self):
        shelf = [box(0.4, 0.8, 0.4, 0.8, 0, 1)]
        self.assertIsNone(self.reason(0.81, 0.6, 0.5, keep_outs=shelf, speaker_margin_m=0))

    def test_overlapping_boxes_name_the_first(self):
        boxes = [box(0.4, 0.9, 0.4, 0.9, 0, 1, name='one'), box(0.6, 1.2, 0.6, 1.2, 0, 1, name='two')]
        self.assertEqual(self.reason(0.7, 0.7, 0.5, keep_outs=boxes), 'keep_out:one')
        self.assertEqual(self.reason(1.1, 1.1, 0.5, keep_outs=boxes), 'keep_out:two')

    @each({'negative_x': (-0.1, 1, 1), 'behind_x': (3.0, 1, 1), 'behind_y': (1, 3.8, 1), 'above': (1, 1, 2.5)})
    def outside_the_room(self, *point):
        self.assertEqual(self.reason(*point), 'room')

    @each({'left': (0.05, 1, 1), 'right': (2.85, 1, 1), 'front': (1, 0.05, 1), 'rear': (1, 3.65, 1)})
    def too_close_to_a_wall(self, *point):
        self.assertEqual(self.reason(*point), 'wall_clearance')

    def test_exact_clearance_is_enough(self):
        self.assertIsNone(self.reason(0.1, 0.1, 1))

    def test_floor_needs_no_clearance(self):
        self.assertIsNone(self.reason(0.5, 0.5, 0))

    def test_too_close_to_a_listener(self):
        self.assertEqual(self.reason(1.45, 2.0, 1.2), 'listener:bench')
        self.assertIsNone(self.reason(1.45, 1.9, 1.2))

    @each(PLACED)
    def every_result_is_free(self, name):
        report = preset(name)
        for item in report.placements:
            for point in (item.left, item.right, item.sub):
                self.assertIsNone(pe.blocking_reason(point, report.config))

    @each({'one_box': [box(0, 2.9, 0, 3.7, 0, 2.4)],
           'two_boxes': [box(0, 2.9, 0, 2, 0, 2.4, name='a'), box(0, 2.9, 2, 3.7, 0, 2.4, name='b')],
           'overlapping': [box(0, 2.9, 0, 2.5, 0, 2.4, name='a'), box(0, 2.9, 1.5, 3.7, 0, 2.4, name='b')],
           'mains_only': [box(0, 2.9, 0, 3.7, 0.8, 2.4)],
           'subwoofer_only': [box(0, 2.9, 0, 3.7, 0, 0.5)]})
    def blocked_room_fails(self, boxes):
        report = pe.optimize_placement(**SMALL, keep_outs=boxes)
        self.assertIn('NO_VALID_PLACEMENT_FAIL', report.codes)
        self.assertEqual((report.status, report.exit_code, report.best, report.placements), ('FAIL', 1, None, ()))
        self.assertEqual(report.candidates['pairs_usable'], 0)

    def test_blocked_room_with_a_baseline(self):
        report = pe.optimize_placement(**SMALL, keep_outs=[box(0, 2.9, 0, 3.7, 0, 2.4)], baseline=POOR_BASELINE)
        self.assertIn('NO_VALID_PLACEMENT_FAIL', report.codes)
        self.assertIs(report.baseline_feasible, False)
        self.assertIsNone(report.variance_improvement_db)


# ---- search --------------------------------------------------------------------------------------
class Search(Case):
    def test_same_result_in_a_small_room(self):
        self.assertEqual(small().to_dict(), pe.optimize_placement(**SMALL).to_dict())

    def test_same_result_for_a_preset(self):
        self.assertEqual(preset('single-car-woodshop'), pe.optimize_placement('single-car-woodshop'))

    def test_order_of_the_keep_outs_does_not_matter(self):
        boxes = [box(0.1, 0.6, 0.1, 0.6, 0, 2, name='a'), box(2.2, 2.8, 3, 3.6, 0, 2, name='b')]
        first, second = (pe.optimize_placement(**SMALL, keep_outs=order) for order in (boxes, boxes[::-1]))
        self.assertEqual(first.placements, second.placements)

    @each(WITH_BASELINE)
    def spread_gets_smaller(self, name):
        report = preset(name)
        self.assertGreater(report.variance_improvement_db, 0)
        self.assertAlmostEqual(report.variance_improvement_db, report.baseline.std_db - report.best.std_db)

    @each(WITH_BASELINE)
    def null_gets_shallower(self, name):
        report = preset(name)
        self.assertGreater(report.null_improvement_db, 0)
        self.assertAlmostEqual(report.null_improvement_db, report.best.worst_null_db - report.baseline.worst_null_db)

    @each(PLACED)
    def delay_is_in_range(self, name):
        for item in preset(name).placements:
            self.assertTrue(0 <= item.delay_ms <= 20)

    @each(PLACED)
    def delay_follows_the_paths(self, name):
        report = preset(name)
        best, seat = report.best, report.config.listening_positions[0]
        mains = statistics.fmean(math.dist(dataclasses.astuple(point), (seat.x, seat.y, seat.z))
                                 for point in (best.left, best.right))
        sub = math.dist(dataclasses.astuple(best.sub), (seat.x, seat.y, seat.z))
        self.assertAlmostEqual(best.path_difference_m, sub - mains)
        self.assertAlmostEqual(best.delay_ms, abs(sub - mains) / 343 * 1000)
        self.assertEqual(best.delayed, 'mains' if sub > mains else 'sub')

    @each(PLACED)
    def residual_cuts_are_never_a_boost(self, name):
        cuts = preset(name).peak_cuts
        self.assertTrue(cuts)
        self.assertLessEqual(len(cuts), 6)
        for cut in cuts:
            self.assertTrue(-12 <= cut.gain_db <= -3)
            self.assertTrue(1 <= cut.q <= 10)
            self.assertTrue(20 <= cut.frequency_hz <= min(250, preset(name).reverberation.schroeder_hz))

    @each(PLACED)
    def mains_are_mirrored(self, name):
        report = preset(name)
        for item in report.placements:
            self.assertAlmostEqual(item.left.x + item.right.x, report.config.width_m)
            self.assertEqual((item.left.y, item.left.z), (item.right.y, item.right.z))
            self.assertGreaterEqual(item.right.x - item.left.x, 0.8 - 1e-9)

    @each(PLACED)
    def ranked_by_severe_nulls_and_score(self, name):
        ranks = [(item.severe_nulls, item.score) for item in preset(name).placements]
        self.assertEqual(len(ranks), 3)
        self.assertEqual(ranks, sorted(ranks))

    def test_score_formula(self):
        for item in small_with_baseline().placements:
            self.assertAlmostEqual(item.score, item.std_db + 0.25 * abs(item.worst_null_db) + 0.1 * item.delay_ms)

    def test_never_ranks_below_a_usable_baseline(self):
        report = small_with_baseline()
        self.assertTrue(report.baseline_feasible)
        self.assertLessEqual((report.best.severe_nulls, report.best.score),
                             (report.baseline.severe_nulls, report.baseline.score))

    def test_best_as_baseline_is_kept(self):
        best = small().best
        points = {name: dataclasses.asdict(getattr(best, name)) for name in ('left', 'right', 'sub')}
        report = pe.optimize_placement(**SMALL, baseline=points)
        self.assertTrue(report.baseline_feasible)
        self.assertEqual(report.best, best)
        self.assertAlmostEqual(report.variance_improvement_db, 0)

    def test_blocked_baseline_does_not_take_part(self):
        report = pe.optimize_placement(**SMALL, baseline=POOR_BASELINE,
                                       keep_outs=[box(0.5, 0.7, 0.5, 0.7, 0, 2.4)])
        self.assertIs(report.baseline_feasible, False)
        self.assertNotIn(pe.Point(0.6, 0.6, 1.2), [item.left for item in report.placements])

    def test_no_improvement_without_a_baseline(self):
        self.assertIsNone(small().baseline)
        self.assertIsNone(small().variance_improvement_db)
        self.assertIsNone(small().null_improvement_db)

    def test_single_seat_has_no_spread(self):
        self.assertEqual(small().best.std_db, 0)

    @each([1, 2, 10])
    def top_n(self, count):
        report = pe.optimize_placement(**SMALL, top_n=count)
        self.assertEqual(len(report.placements), count)
        self.assertEqual(report.best, small().best)

    def test_regions_are_kept(self):
        report = pe.optimize_placement(**SMALL, main_region=box(0.3, 0.5, 0.4, 0.6, 1, 1.2),
                                       sub_region=box(0.2, 1, 0.2, 0.4, 0.3, 0.3))
        for item in report.placements:
            self.assertTrue(0.3 <= item.left.x <= 0.5 and 0.4 <= item.left.y <= 0.6 and 1 <= item.left.z <= 1.2)
            self.assertTrue(0.2 <= item.sub.x <= 1 and 0.2 <= item.sub.y <= 0.4 and item.sub.z == 0.3)

    def test_flush_region_removes_the_null_at_122_hz(self):
        report = preset('flush-wall-mains-sbir-fix')
        before, after = (next(item for item in side.sbir_left if item.boundary == 'front')
                         for side in (report.baseline, report.best))
        self.assertAlmostEqual(before.null_hz, 122.5)
        self.assertTrue(before.severe)
        self.assertLess(after.distance_m, 0.2)
        self.assertGreater(after.null_hz, 250)
        self.assertFalse(after.severe)
        self.assertEqual(report.best.severe_nulls, 0)

    def test_pairs_above_the_delay_cap_are_ruled_out(self):
        # The subwoofer is about 2 m and the mains are about 12 m away: 29 ms.
        report = pe.optimize_placement(
            length_m=15, width_m=4, height_m=2.6, listening_positions=[{'name': 'seat', 'x': 2, 'y': 2, 'z': 1.2}],
            main_region=box(0.5, 1, 14, 14.5, 1, 1), sub_region=box(0.5, 1, 0.2, 0.4, 0.3, 0.3))
        self.assertGreater(report.candidates['mains_usable'], 0)
        self.assertGreater(report.candidates['subs_usable'], 0)
        self.assertEqual(report.candidates['pairs_usable'], 0)
        self.assertIn('NO_VALID_PLACEMENT_FAIL', report.codes)

    def test_average_reference(self):
        seats = [SEAT, SECOND_SEAT]
        report = pe.optimize_placement(**{**SMALL, 'listening_positions': seats}, alignment_reference='average')
        middle = [statistics.fmean(seat[axis] for seat in seats) for axis in 'xyz']
        best = report.best
        mains = statistics.fmean(math.dist(dataclasses.astuple(point), middle) for point in (best.left, best.right))
        self.assertAlmostEqual(best.path_difference_m, math.dist(dataclasses.astuple(best.sub), middle) - mains)

    def test_response_covers_the_range(self):
        response = small().response
        self.assertEqual((response['frequency_hz'][0], response['frequency_hz'][-1]), (20, 250))
        self.assertEqual(len(response['level_db']['bench']), len(response['frequency_hz']))

    @each({'equal': (2.0, 2.0, 0, 'none'), 'sub_nearer': (3.43, 1.715, 5, 'sub'),
           'mains_nearer': (1.0, 4.43, 10, 'mains')})
    def alignment(self, main, sub, delay, delayed):
        found = pe.alignment_delay(main, sub)
        self.assertAlmostEqual(found[0], delay)
        self.assertEqual(found[1], delayed)

    def test_alignment_refuses_a_negative_path(self):
        self.refuses('main_path_m', pe.alignment_delay, -1, 2)
        self.refuses('sub_path_m', pe.alignment_delay, 1, -2)

    def test_cut_only_returns_floats(self):
        self.assertEqual(pe.assert_cut_only([0, -3]), (0.0, -3.0))

    @each({'small': 0.01, 'large': 6})
    def cut_only_refuses(self, gain):
        self.refuses('gain_db', pe.assert_cut_only, [-3, gain], code='positive_gain')

    def test_cut_only_refuses_nan(self):
        self.refuses('gain_db', pe.assert_cut_only, [NAN])


# ---- safety --------------------------------------------------------------------------------------
class Safety(Case):
    @each({
        'null_boost': ('NULL_BOOST_FORBIDDEN', 'requested_null_boost_db', 6),
        'tiny_null_boost': ('NULL_BOOST_FORBIDDEN', 'requested_null_boost_db', 0.01),
        'gain': ('POSITIVE_GAIN_FORBIDDEN', 'requested_peq_gains_db', [3]),
        'one_gain_of_many': ('POSITIVE_GAIN_FORBIDDEN', 'requested_peq_gains_db', [-3, 0, 0.1]),
        'limiter_low': ('UNSAFE_LIMITER_CEILING', 'limiter_dbfs', -12.01),
        'limiter_high': ('UNSAFE_LIMITER_CEILING', 'limiter_dbfs', -0.09),
        'limiter_zero': ('UNSAFE_LIMITER_CEILING', 'limiter_dbfs', 0.0),
        'limiter_positive': ('UNSAFE_LIMITER_CEILING', 'limiter_dbfs', 3),
        'delay': ('DELAY_CAP_EXCEEDED', 'delay_ms', 20.01),
        'long_delay': ('DELAY_CAP_EXCEEDED', 'delay_ms', 500),
        'negative_delay': ('NEGATIVE_DELAY_FORBIDDEN', 'delay_ms', -0.01),
        'sweep': ('UNSAFE_MEASUREMENT_LEVEL', 'sweep_ceiling_dbfs', -11.9),
        'sweep_zero': ('UNSAFE_MEASUREMENT_LEVEL', 'sweep_ceiling_dbfs', 0),
        'identify': ('UNSAFE_MEASUREMENT_LEVEL', 'identify_ceiling_dbfs', -19.9),
        'identify_at_the_sweep_limit': ('UNSAFE_MEASUREMENT_LEVEL', 'identify_ceiling_dbfs', -12),
        'play_cap': ('PLAY_CAP_EXCEEDED', 'play_cap_minutes', 240.1),
        'long_play_cap': ('PLAY_CAP_EXCEEDED', 'play_cap_minutes', 1440)})
    def unsafe(self, code, name, value):
        found = pe.check_safety(config(**{name: value}))
        self.assertEqual([(item.severity, item.code) for item in found], [('FAIL', code)])

    @each({'no_null_boost': ('requested_null_boost_db', 0), 'null_cut': ('requested_null_boost_db', -3),
           'cuts': ('requested_peq_gains_db', [0, -1, -12]), 'limiter_low': ('limiter_dbfs', -12.0),
           'limiter_high': ('limiter_dbfs', -0.1), 'no_delay': ('delay_ms', 0.0), 'delay': ('delay_ms', 20.0),
           'sweep': ('sweep_ceiling_dbfs', -12.0), 'identify': ('identify_ceiling_dbfs', -20.0),
           'play_cap': ('play_cap_minutes', 240)})
    def allowed(self, name, value):
        self.assertEqual(pe.check_safety(config(**{name: value})), ())

    def test_defaults_are_safe(self):
        self.assertEqual(pe.check_safety(config()), ())

    def test_every_violation_is_listed(self):
        found = pe.check_safety(config(
            requested_null_boost_db=6, requested_peq_gains_db=[1], limiter_dbfs=0, delay_ms=21, sweep_ceiling_dbfs=0,
            identify_ceiling_dbfs=0, play_cap_minutes=300))
        self.assertEqual([item.code for item in found], [
            'NULL_BOOST_FORBIDDEN', 'POSITIVE_GAIN_FORBIDDEN', 'UNSAFE_LIMITER_CEILING', 'DELAY_CAP_EXCEEDED',
            'UNSAFE_MEASUREMENT_LEVEL', 'UNSAFE_MEASUREMENT_LEVEL', 'PLAY_CAP_EXCEEDED'])

    def test_message_names_the_place_of_the_boost(self):
        found = pe.check_safety(config(requested_null_boost_db=6, requested_null_boost_hz=95))
        self.assertIn('+6 dB at 95 Hz', found[0].message)

    def test_unsafe_value_fails_the_report(self):
        report = pe.optimize_placement(**SMALL, delay_ms=-1)
        self.assertEqual((report.status, report.ok, report.exit_code), ('FAIL', False, 1))
        self.assertIn('NEGATIVE_DELAY_FORBIDDEN', report.codes)
        self.assertNotIn('SAFETY_LIMITS_OK', report.codes)


# ---- presets -------------------------------------------------------------------------------------
class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(pe.PRESETS), tuple(VERDICTS))

    @each(VERDICTS)
    def verdict(self, status, code, codes):
        name = tuple(VERDICTS)[[slug(key) for key in VERDICTS].index(self._testMethodName.split('__', 1)[1])]
        report = preset(name)
        self.assertEqual((report.status, report.exit_code, report.codes), (status, code, codes))
        self.assertEqual((report.preset, report.ok), (name, code == 0))

    @each(tuple(VERDICTS))
    def json_report(self, name):
        found = preset(name).to_dict()
        text = json.dumps(found, allow_nan=False)
        self.assertEqual(json.loads(text), found)
        self.assertEqual((found['kind'], found['preset']), ('placement_optimization', name))
        self.assertEqual((found['applied'], found['live_sound_changed']), (False, False))

    @each(tuple(VERDICTS))
    def command_line(self, name):
        with cached_presets():
            code, out, err = cli('--preset', name)
        self.assertEqual((code, err), (VERDICTS[name][1], ''))
        self.assertTrue(out.startswith(f'Placement: {VERDICTS[name][0]} ({name})\n'))
        for finding in VERDICTS[name][2]:
            self.assertIn(f'] {finding}: ', out)

    def test_list_is_a_copy(self):
        pe.list_presets()['single-car-woodshop']['listening_positions'].clear()
        self.assertTrue(pe.PRESETS['single-car-woodshop']['listening_positions'])

    def test_unknown_preset(self):
        for name in ('no-such-preset', '', 3, ['single-car-woodshop']):
            self.refuses('preset', pe.optimize_placement, name, code='unknown_preset')

    def test_values_replace_those_of_the_preset(self):
        self.assertEqual(pe.build_config('single-car-woodshop', height_m=2.9).height_m, 2.9)

    def test_trapped_null_is_at_132_hz(self):
        report = preset('trapped-sbir-midbass-null')
        front = next(item for item in report.best.sbir_left if item.boundary == 'front')
        self.assertAlmostEqual(front.null_hz, 343 / 2.6)
        self.assertEqual(report.best.severe_nulls, 2)
        self.assertTrue(any('Do not boost' in text for text in report.recommendations))

    def test_report_is_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            small().preset = 'other'


# ---- validation ----------------------------------------------------------------------------------
class Validation(Case):
    @each({(field, kind): (field, value) for field in NUMERIC_FIELDS for kind, value in NOT_NUMBERS.items()})
    def not_a_number(self, field, value):
        self.refuses(f'{field}: ', pe.build_config, **{**SMALL, field: value})

    @each(NUMERIC_FIELDS)
    def text_and_huge_integer(self, field):
        for value in ('1', [1], 10 ** 400):
            self.refuses(f'{field}: ', pe.build_config, **{**SMALL, field: value})

    @each([(name, value) for name in ('length_m', 'width_m', 'height_m') for value in (0, -3.0, 1.4, 20.1)])
    def room_size(self, name, value):
        self.refuses(f'{name}: ', pe.build_config, **{**SMALL, name: value})

    @each([(name, value) for name in ('wall_alpha', 'floor_alpha', 'ceiling_alpha') for value in (0, -0.1, 1.5)])
    def absorption(self, name, value):
        self.refuses(f'{name}: ', pe.build_config, **{**SMALL, name: value})

    @each({'speed_low': ('speed_of_sound_mps', 299), 'speed_high': ('speed_of_sound_mps', 401),
           'crossover_low': ('crossover_hz', 39), 'crossover_high': ('crossover_hz', 201),
           'clearance': ('wall_clearance_m', -0.1), 'margin': ('speaker_margin_m', -0.1),
           'step_low': ('grid_step_m', 0.05), 'step_zero': ('grid_step_m', 0),
           'boost_hz': ('requested_null_boost_hz', 0),
           'play_cap_zero': ('play_cap_minutes', 0), 'play_cap_negative': ('play_cap_minutes', -5),
           'top_zero': ('top_n', 0), 'top_high': ('top_n', 11), 'top_bool': ('top_n', True),
           'top_float': ('top_n', 2.0),
           'reference': ('alignment_reference', 'nearest')})
    def out_of_range(self, name, value):
        self.refuses(f'{name}: ', pe.build_config, **{**SMALL, name: value})

    def test_room_volume(self):
        self.refuses('length_m', pe.build_config, **{**SMALL, 'length_m': 20, 'width_m': 20})

    @each({'x_low': ('x', -0.1), 'x_high': ('x', 2.91), 'y_low': ('y', -0.1), 'y_high': ('y', 3.71),
           'z_low': ('z', -0.1), 'z_high': ('z', 2.41), 'nan': ('x', NAN), 'inf': ('y', INF), 'bool': ('z', True)})
    def coordinates(self, axis, value):
        self.refuses(f'listening_positions[0].{axis}: ', pe.build_config,
                     **{**SMALL, 'listening_positions': [{**SEAT, axis: value}]})
        for part in ('left', 'right', 'sub'):
            points = {**POOR_BASELINE, part: {**POOR_BASELINE[part], axis: value}}
            self.refuses(f'baseline.{part}.{axis}: ', pe.build_config, **SMALL, baseline=points)

    @each({'none': [], 'too_many': [{**SEAT, 'name': f'seat {index}'} for index in range(9)], 'no_list': 'bench',
           'same_name': [SEAT, SEAT], 'no_object': [3], 'no_name': [without(SEAT, 'name')],
           'empty_name': [{**SEAT, 'name': ' '}], 'control_character': [{**SEAT, 'name': 'a\x1b[2J'}],
           'long_name': [{**SEAT, 'name': 'a' * 65}], 'unknown_key': [{**SEAT, 'w': 1}],
           'missing_y': [without(SEAT, 'y')]})
    def listeners(self, value):
        self.refuses('listening_positions', pe.build_config, **{**SMALL, 'listening_positions': value})

    @each({'x_inverted': (1, 0.5, 0, 1, 0, 1), 'y_inverted': (0, 1, 2, 1, 0, 1), 'z_inverted': (0, 1, 0, 1, 2, 1),
           'x_flat': (1, 1, 0, 1, 0, 1), 'outside_x': (0, 3, 0, 1, 0, 1), 'outside_y': (0, 1, 0, 3.8, 0, 1),
           'outside_z': (0, 1, 0, 1, 0, 2.5), 'negative': (-0.1, 1, 0, 1, 0, 1), 'nan': (NAN, 1, 0, 1, 0, 1),
           'inf': (0, INF, 0, 1, 0, 1), 'bool': (False, 1, 0, 1, 0, 1)})
    def keep_out(self, *bounds):
        self.refuses('keep_outs[0].', pe.build_config, **SMALL, keep_outs=[box(*bounds)])

    def test_too_many_keep_outs(self):
        self.refuses('keep_outs', pe.build_config, **SMALL, keep_outs=[box(0, 1, 0, 1, 0, 1)] * 33)

    @each(['main_region', 'sub_region'])
    def region(self, name):
        self.refuses(f'{name}.x_min', pe.build_config, **SMALL, **{name: box(1, 0.5, 0, 1, 0, 1)})
        self.assertEqual(getattr(config(**{name: box(1, 1, 0, 1, 0, 1)}), name).x_max, 1)

    @each(NOT_NUMBERS)
    def requested_gain(self, value):
        self.refuses('requested_peq_gains_db[1]: ', pe.build_config, **SMALL, requested_peq_gains_db=[-1, value])

    def test_unknown_argument(self):
        self.refuses("'colour'", pe.build_config, **SMALL, colour='red', code='unknown_field')

    @each(['length_m', 'width_m', 'height_m', 'listening_positions'])
    def required(self, name):
        self.refuses(f'{name}: ', pe.build_config, **without(SMALL, name), code='missing_field')

    def test_incomplete_baseline(self):
        self.refuses('baseline.sub', pe.build_config, **SMALL, baseline=without(POOR_BASELINE, 'sub'),
                     code='missing_field')

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(pe.PlacementOptimizerError, ValueError))


# ---- command line --------------------------------------------------------------------------------
class CommandLine(Case):
    def error(self, arguments, code, stdin=None):
        """Exit code 2 with the message on stderr, and with --json the code of the error on stdout."""
        status, out, err = cli(*arguments, stdin=stdin)
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith('error: '))
        self.assertEqual(err.count('\n'), 1)
        status, out, _ = cli(*arguments, '--json', stdin=stdin)
        found = json.loads(out)
        self.assertEqual((status, found['status'], found['ok'], found['error']['code']), (2, 'ERROR', False, code))

    def test_all_as_json(self):
        code, out, err = cli('--all', '--json')
        found = json.loads(out)
        self.assertEqual((code, err, found['status'], found['ok']), (1, '', 'FAIL', False))
        self.assertEqual({item['preset']: item['status'] for item in found['reports']},
                         {name: verdict[0] for name, verdict in VERDICTS.items()})

    def test_all_as_text(self):
        with cached_presets():
            code, out, _ = cli('--all')
        self.assertEqual(code, 1)
        summary = out.split('Summary:\n')[1].splitlines()
        self.assertEqual([line.split()[:2] for line in summary], [[item[0], name] for name, item in VERDICTS.items()])

    def test_all_without_a_fail(self):
        good = {name: pe.PRESETS[name] for name in ('single-car-woodshop', 'cube-garage-modal-cluster')}
        with cached_presets(), mock.patch.object(pe, 'PRESETS', good):
            self.assertEqual(cli('--all')[0], 0)

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual(code, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()[1:]], list(VERDICTS))

    def test_list_presets_as_json(self):
        code, out, _ = cli('--list-presets', '--json')
        self.assertEqual((code, list(json.loads(out))), (0, list(VERDICTS)))

    def test_preset_as_json(self):
        with cached_presets():
            code, out, _ = cli('--preset', 'single-car-woodshop', '--json')
        self.assertEqual((code, json.loads(out)), (0, preset('single-car-woodshop').to_dict()))

    def test_input_from_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'room.json')
            path.write_text(json.dumps(SMALL), encoding='utf-8')
            code, out, err = cli('--input', str(path), '--json')
        self.assertEqual((code, err, json.loads(out)), (0, '', small().to_dict()))

    def test_input_from_stdin(self):
        code, out, _ = cli('--input', '-', '--json', stdin=json.dumps(SMALL))
        self.assertEqual((code, json.loads(out)), (0, small().to_dict()))

    def test_input_as_text(self):
        code, out, _ = cli('--input', '-', stdin=json.dumps(SMALL))
        self.assertEqual((code, out.splitlines()[0]), (0, 'Placement: WARN'))

    def test_input_with_a_preset(self):
        code, out, _ = cli('--input', '-', '--json', stdin='{"preset": "impossible-keepout-zones"}')
        self.assertEqual((code, json.loads(out)['preset']), (1, 'impossible-keepout-zones'))

    def test_input_with_an_unsafe_value(self):
        code, out, _ = cli('--input', '-', stdin=json.dumps({**SMALL, 'limiter_dbfs': 0}))
        self.assertEqual(code, 1)
        self.assertIn('[FAIL] UNSAFE_LIMITER_CEILING', out)

    def test_unknown_preset(self):
        self.error(['--preset', 'no-such-preset'], 'unknown_preset')

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            self.error(['--input', str(Path(folder, 'missing.json'))], 'unreadable')

    def test_folder_as_input(self):
        with tempfile.TemporaryDirectory() as folder:
            self.error(['--input', folder], 'unreadable')

    @each({'empty': '', 'broken': '{"length_m": ', 'trailing': '{} {}', 'list': '[]', 'number': '3', 'null': 'null',
           'nan': '{"length_m": NaN}', 'infinity': '{"length_m": Infinity}',
           'minus_infinity': '{"length_m": -Infinity}',
           'same_key_twice': '{"length_m": 5, "length_m": 6}', 'not_utf8': b'{"a": "\xff"}'})
    def invalid_json(self, text):
        self.error(['--input', '-'], 'invalid_json', stdin=text)

    def test_number_beyond_the_float_range(self):
        self.error(['--input', '-'], 'invalid_value', stdin=json.dumps(SMALL).replace('3.7', '1e999'))

    def test_json_size(self):
        self.error(['--input', '-'], 'json_size', stdin='{}' + ' ' * (256 * 1024))

    def test_json_size_of_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'large.json')
            path.write_bytes(b' ' * (256 * 1024 + 1))
            self.error(['--input', str(path)], 'json_size')

    def test_json_at_the_size_limit(self):
        self.assertEqual(pe.parse_json('{}' + ' ' * (256 * 1024 - 2)), {})

    @each({'lists': '{"a": ' + '[' * 12 + ']' * 12 + '}', 'objects': '{"a": ' * 13 + '1' + '}' * 13,
           'very_deep': '[' * 100000})
    def json_depth(self, text):
        self.error(['--input', '-'], 'json_depth', stdin=text)

    def test_json_at_the_depth_limit(self):
        self.assertIn('a', pe.parse_json('{"a": ' + '[' * 11 + ']' * 11 + '}'))

    def test_brackets_in_a_text_are_no_depth(self):
        self.assertEqual(pe.parse_json(json.dumps({'a': '[{"\\' * 50})), {'a': '[{"\\' * 50})

    @each({'none': [], 'two_modes': ['--all', '--list-presets'], 'unknown': ['--all', '--loud'],
           'no_value': ['--preset'], 'abbreviated': ['--pre', 'single-car-woodshop'], 'extra': ['--all', 'more']})
    def wrong_arguments(self, arguments):
        self.error(arguments, 'invalid_arguments')

    def test_help(self):
        code, out, _ = cli('--help')
        self.assertEqual(code, 0)
        self.assertIn('--list-presets', out)

    @each(NUMERIC_FIELDS)
    def bool_in_json(self, field):
        for value in (True, False):
            self.error(['--input', '-'], 'invalid_value', stdin=json.dumps({**SMALL, field: value}))

    @each({'room': {'length_m': 0}, 'listener': {'listening_positions': [{**SEAT, 'x': 9}]},
           'baseline': {'baseline': {**POOR_BASELINE, 'sub': {'x': 1, 'y': 9, 'z': 0}}},
           'keep_out': {'keep_outs': [box(1, 0.5, 0, 1, 0, 1)]}, 'alpha': {'wall_alpha': 1.5}})
    def invalid_values(self, changes):
        self.error(['--input', '-'], 'invalid_value', stdin=json.dumps({**SMALL, **changes}))


class LeftReader:
    """A stream whose reader has gone, at the write or only at the flush."""
    encoding = 'utf-8'

    def __init__(self, at):
        self.at = at

    def write(self, text):
        if self.at == 'write':
            raise BrokenPipeError
        return len(text)

    def flush(self):
        raise BrokenPipeError


class BrokenPipe(Case):
    RUNS = {'pass': (['--preset', 'single-car-woodshop'], 0), 'warn': (['--preset', 'cube-garage-modal-cluster'], 0),
            'fail': (['--preset', 'impossible-keepout-zones'], 1), 'all': (['--all'], 1),
            'invalid': (['--preset', 'no-such-preset'], 2), 'wrong_arguments': (['--loud'], 2),
            'list': (['--list-presets'], 0)}

    @each({(name, at): (*run, at) for name, run in RUNS.items() for at in ('write', 'flush')})
    def verdict_stays(self, arguments, expected, at):
        with cached_presets():
            for extra in ([], ['--json']):
                with (mock.patch.object(sys, 'stdout', LeftReader(at)),
                      mock.patch.object(sys, 'stderr', io.StringIO())):
                    self.assertEqual(pe.main(arguments + extra), expected)

    def test_stderr_without_a_reader(self):
        with mock.patch.object(sys, 'stderr', LeftReader('write')):
            self.assertEqual(pe.main(['--preset', 'no-such-preset']), 2)

    def test_closed_stdout(self):
        with mock.patch.object(sys, 'stdout', None):
            self.assertEqual(pe.main(['--list-presets']), 0)

    @each({'warn': ('trapped-sbir-midbass-null', 0), 'fail': ('impossible-keepout-zones', 1),
           'invalid': ('nothing', 2)})
    def real_pipe(self, name, expected):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-m', 'garage_audio.placement_optimizer_engine', '--json',
                                   '--preset', name], cwd=ROOT, stdout=writer, stderr=subprocess.PIPE, text=True,
                                  timeout=60)
        finally:
            os.close(writer)
        self.assertEqual(done.returncode, expected)
        self.assertNotIn('Traceback', done.stderr)
        self.assertNotIn('BrokenPipe', done.stderr)


if __name__ == '__main__':
    unittest.main()
