"""Target curves: built-ins, interpolation, the custom store, the cut-only plan and the command.

Standard library only, on temporary directories. No device, sound or network. Every address, name and
token below is made up; the addresses come from the ranges reserved for documentation.
"""
import contextlib
import copy
import io
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock

from garage_audio import cli, private_records
from garage_audio import target_curves as tc

IDS = ['flat-reference', 'harman-garage', 'warm-low-volume', 'voice-clarity', 'late-night-tamed']
PRIVATE = {
    'IPv4': '192.0.2.44',
    'IPv6': '2001:db8::77',
    'device path': '/dev/snd/pcm0',
    'home': '/home/someone',
    'tailnet name': 'box.tail99.ts.net',
    # Joined here, so that no secret scanner takes this file for a leak.
    'API key': 'sk-' + 'planted0' * 3,
    'GitHub token': 'ghp_' + 'Planted0' * 5,
    'credential': 'password=' + 'planted0',
    'URL credentials': 'https://someone:' + 'planted0@example.com/x',
}
GRID = [20 * 2 ** (i / 24) for i in range(240)]  # 20 Hz to about 19.9 kHz, 24 points per octave


def curve(identifier='my-curve', points=((20, 3), (200, 0), (20000, -3)), **changes):
    return {'id': identifier, 'name': 'My curve', 'description': 'For tests',
            'points': [{'freq_hz': freq, 'db': db} for freq, db in points], **changes}


def response(*bumps, level=80.0, freqs=GRID):
    """A flat response with Gaussian bumps in log frequency: (centre Hz, height dB, width in octaves)."""
    return [level + sum(height * math.exp(-.5 * (math.log2(freq / centre) / width) ** 2)
                        for centre, height, width in bumps) for freq in freqs]


MODES = ((63, 8, .15), (180, 6, .12))


def plan(levels=None, target='flat-reference', freqs=GRID, **options):
    return tc.synthesize_cut_only_peq(freqs, response(*MODES) if levels is None else levels, target, **options)


class Base(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.state = self.base / 'state'
        self.path = self.state / 'target-curves.json'

    def refused(self, function, *args, code='invalid_curve', **kwargs):
        with self.assertRaises(tc.TargetCurveError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return str(caught.exception)

    def plant(self, data):
        self.state.mkdir(mode=0o700, exist_ok=True)
        self.path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.path.chmod(0o600)


class Builtins(Base):
    def test_ids(self):
        self.assertEqual([item['id'] for item in tc.list_builtin_curves()], IDS)

    def test_are_valid_and_normalized(self):
        for item in tc.list_builtin_curves():
            with self.subTest(item['id']):
                self.assertEqual(tc.validate_curve(item), item)
                self.assertTrue(item['description'])

    def test_cover_the_audible_range(self):
        for item in tc.list_builtin_curves():
            self.assertEqual((item['points'][0]['freq_hz'], item['points'][-1]['freq_hz']), (20, 20000))

    def test_flat_is_flat(self):
        self.assertEqual(set(tc.evaluate_target_curve('flat-reference', GRID)), {0.0})

    def test_harman_shelf_and_slope(self):
        levels = tc.evaluate_target_curve('harman-garage', GRID)
        self.assertEqual(levels, sorted(levels, reverse=True))
        self.assertEqual(tc.evaluate_target_curve('harman-garage', [20, 60, 20000]), [4, 4, -2])

    def test_low_volume_lifts_bass_and_presence(self):
        bass, middle, presence = tc.evaluate_target_curve('warm-low-volume', [40, 1000, 6000])
        self.assertGreater(bass, middle)
        self.assertGreater(presence, middle)

    def test_roll_offs(self):
        for identifier, corner in (('voice-clarity', 100), ('late-night-tamed', 100)):
            low = tc.evaluate_target_curve(identifier, [20, 30, 50, 80])
            self.assertEqual(low, sorted(low))
            self.assertLess(low[0], -6)
            self.assertEqual(tc.evaluate_target_curve(identifier, [corner, 1000]), [0, 0])

    def test_are_smooth(self):
        for item in tc.list_builtin_curves():
            levels = tc.evaluate_target_curve(item, GRID)
            self.assertLess(max(abs(b - a) for a, b in zip(levels, levels[1:])) * 24, 12, item['id'])

    def test_callers_get_copies(self):
        tc.list_builtin_curves()[0]['points'][0]['db'] = 9
        tc.resolve_target_curve('flat-reference')['points'][0]['db'] = 9
        self.assertEqual(tc.evaluate_target_curve('flat-reference', [20]), [0])


class Evaluation(Base):
    def test_exact_at_points(self):
        self.assertEqual(tc.evaluate_target_curve(curve(), [20, 200, 20000]), [3, 0, -3])

    def test_midpoint_in_log_frequency(self):
        value, = tc.evaluate_target_curve(curve(points=((100, 0), (10000, 10))), [1000])
        self.assertAlmostEqual(value, 5)

    def test_edges_hold(self):
        self.assertEqual(tc.evaluate_target_curve(curve(points=((100, 2), (1000, -4))), [1, 99, 1001, 90000]),
                         [2, 2, -4, -4])

    def test_order_of_frequencies_is_free(self):
        self.assertEqual(tc.evaluate_target_curve(curve(), [20000, 20]), [-3, 3])

    def test_bad_frequencies(self):
        for value in (0, -1, math.nan, math.inf, '100', True, None):
            with self.subTest(value):
                self.refused(tc.evaluate_target_curve, curve(), [value], code='invalid_argument')

    def test_custom_id_needs_the_store(self):
        tc.save_curve(self.state, curve())
        self.assertEqual(tc.evaluate_target_curve('my-curve', [20], self.state), [3])
        self.refused(tc.evaluate_target_curve, 'my-curve', [20], code='unknown_target')

    def test_resolve(self):
        self.assertEqual(tc.resolve_target_curve('harman-garage')['id'], 'harman-garage')
        self.assertEqual(tc.resolve_target_curve(curve())['points'][0], {'freq_hz': 20.0, 'db': 3.0})
        self.refused(tc.resolve_target_curve, 'nothing', self.state, code='unknown_target')
        self.refused(tc.resolve_target_curve, 7)


class Validation(Base):
    def test_ids(self):
        for value in ('', 'Upper', '-first', '_first', 'a b', 'a/b', '../x', 'a' * 65, 'a\n', 'ä', 5, None):
            with self.subTest(value):
                self.refused(tc.validate_curve, curve(value))
        tc.validate_curve(curve('0a_b-c'))

    def test_point_lists(self):
        for points in (None, {}, [], [{'freq_hz': 20, 'db': 0}], 'text', [1, 2]):
            with self.subTest(points):
                self.refused(tc.validate_curve, {**curve(), 'points': points})
        many = [(20 + i, 0) for i in range(tc.MAX_POINTS + 1)]
        self.refused(tc.validate_curve, curve(points=many))
        tc.validate_curve(curve(points=many[1:]))

    def test_frequencies(self):
        for points in (((200, 0), (100, 0)), ((100, 0), (100, 0)), ((19.9, 0), (100, 0)), ((20, 0), (20001, 0)),
                       ((20, 0), (math.nan, 0)), ((20, 0), (math.inf, 0)), ((True, 0), (100, 0)), (('20', 0), (100, 0))):
            with self.subTest(points):
                self.refused(tc.validate_curve, curve(points=points))

    def test_offsets(self):
        for db in (-18.1, 12.1, math.nan, -math.inf, '0', None, False, 10 ** 400):
            with self.subTest(str(db)[:10]):
                self.refused(tc.validate_curve, curve(points=((20, db), (100, 0))))
        tc.validate_curve(curve(points=((20, -18), (100, 12))))

    def test_fields(self):
        self.refused(tc.validate_curve, [])
        self.refused(tc.validate_curve, {**curve(), 'gain': 3})
        self.refused(tc.validate_curve, {key: value for key, value in curve().items() if key != 'name'})
        self.refused(tc.validate_curve, {**curve(), 'points': [{'freq_hz': 20, 'db': 0, 'q': 1}, {'freq_hz': 30, 'db': 0}]})

    def test_text_limits(self):
        for changes in ({'name': ''}, {'name': '  '}, {'name': 'x' * 121}, {'name': 5}, {'name': 'a\x1b[1m'},
                        {'description': 'x' * 501}, {'description': None}):
            with self.subTest(changes):
                self.refused(tc.validate_curve, curve(**changes))

    def test_description_is_optional(self):
        item = curve()
        del item['description']
        self.assertEqual(tc.validate_curve(item)['description'], '')

    def test_private_text_is_refused_and_not_repeated(self):
        for label, value in PRIVATE.items():
            for field in ('name', 'description'):
                with self.subTest(label, field=field):
                    self.assertNotIn(value, self.refused(tc.validate_curve, curve(**{field: f'at {value} here'})))

    def test_private_id(self):
        self.refused(tc.validate_curve, curve('sk-' + 'planted0' * 3))

    def test_private_text_in_points(self):
        for value in PRIVATE.values():
            message = self.refused(tc.validate_curve, curve(points=((value, 0), (100, 0))))
            self.assertNotIn(value, message)
            message = self.refused(tc.validate_curve, {**curve(), 'points': [{'freq_hz': 20, 'db': 0, value: 1}] * 2})
            self.assertNotIn(value, message)


class Store(Base):
    def test_missing_file_is_empty(self):
        self.assertEqual(tc.list_custom_curves(self.state), [])
        self.state.mkdir()
        self.assertEqual(tc.list_custom_curves(self.state), [])
        self.assertEqual(list(self.state.iterdir()), [])

    def test_save_list_replace_delete(self):
        saved = tc.save_curve(self.state, curve())
        self.assertEqual(tc.list_custom_curves(self.state), [saved])
        tc.save_curve(self.state, curve(name='Second'))
        self.assertEqual([item['name'] for item in tc.list_custom_curves(self.state)], ['Second'])
        self.assertEqual(tc.delete_curve(self.state, 'my-curve')['name'], 'Second')
        self.assertEqual(tc.list_custom_curves(self.state), [])

    def test_list_curves_marks_the_origin(self):
        tc.save_curve(self.state, curve())
        self.assertEqual([(item['id'], item['builtin']) for item in tc.list_curves(self.state)],
                         [(identifier, True) for identifier in IDS] + [('my-curve', False)])

    def test_file_format_and_modes(self):
        tc.save_curve(self.state, curve())
        data = json.loads(self.path.read_text())
        self.assertEqual((data['schema_version'], len(data['curves'])), (1, 1))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        self.assertEqual(os.listdir(self.state), ['target-curves.json'])

    def test_write_is_atomic(self):
        tc.save_curve(self.state, curve())
        before = self.path.read_bytes()
        with mock.patch.object(private_records.os, 'replace', side_effect=OSError(28, 'No space')):
            with self.assertRaises(OSError):
                tc.save_curve(self.state, curve('other'))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(os.listdir(self.state), ['target-curves.json'])

    def test_file_and_directory_are_synced_around_the_rename(self):
        events, sync, replace = [], os.fsync, os.replace

        def fsync(fd):
            events.append('directory' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file')
            sync(fd)

        def rename(*args, **kwargs):
            events.append('replace')
            replace(*args, **kwargs)
        with mock.patch.object(private_records.os, 'fsync', fsync), \
                mock.patch.object(private_records.os, 'replace', rename):
            tc.save_curve(self.state, curve())
        self.assertEqual(events, ['file', 'replace', 'directory'])

    def test_builtins_are_protected(self):
        for identifier in IDS:
            self.refused(tc.save_curve, self.state, curve(identifier), code='builtin_protected')
            self.refused(tc.delete_curve, self.state, identifier, code='builtin_protected')
        self.assertFalse(self.path.exists())

    def test_limit(self):
        for number in range(tc.MAX_CURVES):
            tc.save_curve(self.state, curve(f'c{number}'))
        self.refused(tc.save_curve, self.state, curve('more'), code='curve_limit')
        tc.save_curve(self.state, curve('c0', name='Replaced'))  # replacing is still possible
        self.assertEqual(len(tc.list_custom_curves(self.state)), 32)

    def test_delete_unknown(self):
        self.refused(tc.delete_curve, self.state, 'nothing', code='unknown_target')
        self.assertFalse(self.state.exists())
        self.assertNotIn('192.0.2.44', self.refused(tc.delete_curve, self.state, '192.0.2.44', code='unknown_target'))

    def test_damaged_file_is_never_overwritten(self):
        good = tc.validate_curve(curve())
        for data in (b'', b'{', b'\xff\xfe', b'[]', {'curves': []}, {'schema_version': 2, 'curves': []},
                     {'schema_version': True, 'curves': []}, {'schema_version': 1, 'curves': {}},
                     {'schema_version': 1, 'curves': [good, good]}, {'schema_version': 1, 'curves': [curve('flat-reference')]},
                     {'schema_version': 1, 'curves': [{**good, 'points': []}]},
                     {'schema_version': 1, 'curves': [{**good, 'id': f'c{i}'} for i in range(33)]}):
            with self.subTest(str(data)[:60]):
                self.plant(data)
                before = self.path.read_bytes()
                self.refused(tc.list_custom_curves, self.state, code='store_unreadable')
                self.refused(tc.save_curve, self.state, curve(), code='store_unreadable')
                self.refused(tc.delete_curve, self.state, 'my-curve', code='store_unreadable')
                self.assertEqual(self.path.read_bytes(), before)

    def test_file_open_to_others_or_linked_is_refused(self):
        tc.save_curve(self.state, curve())
        self.path.chmod(0o644)
        self.refused(tc.list_custom_curves, self.state, code='store_unreadable')
        self.path.rename(self.base / 'elsewhere')
        self.path.symlink_to(self.base / 'elsewhere')
        self.refused(tc.list_custom_curves, self.state, code='store_unreadable')

    def test_builtins_work_with_a_damaged_store(self):
        self.plant(b'{')
        self.assertEqual(tc.resolve_target_curve('flat-reference', self.state)['id'], 'flat-reference')

    def test_busy(self):
        with mock.patch.object(tc, '_lock', side_effect=tc.RoutingError('busy', 'state_busy')):
            self.refused(tc.save_curve, self.state, curve(), code='state_busy')


class Measurement(Base):
    def test_both_forms(self):
        expected = ([20.0, 30.0, 40.0], [1.0, 2.0, 3.0])
        bands = [{'freq_hz': freq, 'db': db} for freq, db in zip(*expected)]
        self.assertEqual(tc.load_measurement({'freqs_hz': [20, 30, 40], 'db': [1, 2, 3]}), expected)
        self.assertEqual(tc.load_measurement({'bands': bands}), expected)
        self.assertEqual(tc.load_measurement({'id': 'x', 'label': 'Garage', 'metrics': {}, 'bands': bands}), expected)

    def test_refusals(self):
        for value in (None, [], {}, {'db': [1]}, {'bands': 5}, {'bands': [1, 2, 3]}, {'bands': [{'freq_hz': 1}] * 3},
                      {'bands': [], 'db': []}, {'freqs_hz': 5, 'db': 5}, {'freqs_hz': [1, 2, 3], 'db': [1, 2]},
                      {'freqs_hz': [1, 2], 'db': [1, 2]}, {'freqs_hz': [1, 3, 2], 'db': [0, 0, 0]},
                      {'freqs_hz': [1, 2, 2], 'db': [0, 0, 0]}, {'freqs_hz': [0, 1, 2], 'db': [0, 0, 0]},
                      {'freqs_hz': [1, 2, 3], 'db': [0, math.nan, 0]}, {'freqs_hz': [1, 2, '3'], 'db': [0, 0, 0]}):
            with self.subTest(value):
                self.refused(tc.load_measurement, value, code='invalid_measurement')

    def test_too_many_points(self):
        size = tc.MAX_MEASUREMENT_POINTS + 1
        self.refused(tc.load_measurement, {'freqs_hz': list(range(1, size + 1)), 'db': [0] * size},
                     code='invalid_measurement')


class Filter(unittest.TestCase):
    def test_gain_at_centre_and_nothing_far_away(self):
        centre, low, high = tc.peaking_response_db([100, 1, 24000], 100, -6, 4)
        self.assertAlmostEqual(centre, -6, places=6)
        self.assertAlmostEqual(low, 0, places=2)
        self.assertEqual(high, 0)

    def test_half_gain_at_the_bandwidth_edges(self):
        octaves = .5
        q = math.sqrt(2 ** octaves) / (2 ** octaves - 1)
        for level in tc.peaking_response_db([100 * 2 ** -.25, 100 * 2 ** .25], 100, -8, q):
            self.assertAlmostEqual(level, -4, places=2)


class Synthesis(Base):
    def check_safe(self, result, *, floor=20, ceiling=20000, max_cut=-12.0, q=(0.5, 10)):
        for band, item in zip(result['bands'], result['camilladsp_filters'], strict=True):
            self.assertLessEqual(band['gain_db'], 0)
            self.assertGreaterEqual(band['gain_db'], max_cut)
            self.assertTrue(q[0] <= band['q'] <= q[1])
            self.assertTrue(floor <= band['freq_hz'] <= ceiling)
            self.assertEqual(item['parameters']['gain'], band['gain_db'])
        curves = result['predicted_curve']
        for before, after in zip(curves['before_db'], curves['after_db'], strict=True):
            self.assertLessEqual(after, before + 1e-9)

    def test_room_modes_are_cut(self):
        result = plan()
        self.check_safe(result)
        self.assertLess(result['after_rms_error_db'], result['before_rms_error_db'] / 3)
        self.assertLess(result['max_peak_after_db'], 1.5)
        for centre, height, _ in MODES:
            band = min(result['bands'], key=lambda item: abs(math.log2(item['freq_hz'] / centre)))
            self.assertLess(abs(math.log2(band['freq_hz'] / centre)), 1 / 12)
            self.assertAlmostEqual(band['gain_db'], -height, delta=.6)

    def test_dips_never_give_boosts(self):
        levels = response((50, -30, .1), (100, -25, .2), (900, -20, .1), (63, 8, .1), (3000, -15, .5))
        for target in IDS:
            with self.subTest(target):
                self.check_safe(plan(levels, target, max_bands=16))

    def test_only_dips_give_no_band(self):
        result = plan(response((60, -20, .2), (3000, -12, .2)))
        self.assertEqual((result['bands'], result['camilladsp_filters'], result['improvement_db']), ([], [], 0))

    def test_peak_next_to_a_dip_is_still_cut(self):
        result = plan(response((63, 8, .12), (80, -20, .1)))
        self.assertAlmostEqual(result['bands'][0]['freq_hz'], 63, delta=3)

    def test_flat_gives_no_band(self):
        result = plan([80.0] * len(GRID))
        self.assertEqual((result['bands'], result['alignment_offset_db'], result['before_rms_error_db']), ([], 80, 0))

    def test_measurement_equal_to_target(self):
        levels = [70 + db for db in tc.evaluate_target_curve('harman-garage', GRID)]
        self.assertEqual(plan(levels, 'harman-garage')['bands'], [])

    def test_alignment_ignores_the_level_and_bass_peaks(self):
        for level in (-40.0, 0.0, 95.0):
            result = plan(response((63, 20, .5), level=level))
            self.assertAlmostEqual(result['alignment_offset_db'], level, delta=.01)

    def test_alignment_falls_back_without_a_midrange(self):
        freqs = [40, 50, 63, 80, 100]
        self.assertEqual(plan([70, 70, 78, 70, 71], freqs=freqs)['alignment_offset_db'], 70)

    def test_reference_level(self):
        result = plan([80.0] * len(GRID), reference_level_db=77)
        self.assertEqual((result['alignment_offset_db'], result['max_peak_before_db']), (77, 3))
        self.assertTrue(result['bands'])
        self.assertEqual(plan(reference_level_db=100)['bands'], [])

    def test_cut_is_clamped(self):
        levels = response((63, 30, .2))
        self.check_safe(plan(levels))
        self.assertEqual(plan(levels)['bands'][0]['gain_db'], -12)
        self.check_safe(plan(levels, max_cut_db=-4.5), max_cut=-4.5)
        self.assertEqual(plan(levels, max_cut_db=-4.5)['bands'][0]['gain_db'], -4.5)

    def test_clamped_cuts_are_not_stacked_on_one_frequency(self):
        result = plan(response((63, 30, .2)), max_bands=16)
        centres = [band['freq_hz'] for band in result['bands']]
        self.assertEqual(len(centres), len(set(centres)))
        self.assertGreaterEqual(result['safety_checks']['max_combined_cut_db'], -15)

    def test_shallow_cut_limit_below_the_peak_threshold(self):
        result = plan(max_cut_db=-1.0)
        self.assertEqual({band['gain_db'] for band in result['bands']}, {-1.0})

    def test_q_is_clamped(self):
        narrow, wide = response((100, 9, .01)), response((100, 9, 2))
        self.assertEqual(plan(narrow)['bands'][0]['q'], 8)
        self.assertEqual(plan(narrow, q_range=(1, 3))['bands'][0]['q'], 3)
        self.assertEqual(plan(wide, reference_level_db=80)['bands'][0]['q'], .7)

    def test_wide_peak_has_lower_q(self):
        self.assertLess(plan(response((100, 8, .4)))['bands'][0]['q'], plan(response((100, 8, .1)))['bands'][0]['q'])

    def test_frequency_bounds(self):
        result = plan(min_freq_hz=100, max_freq_hz=1000)
        self.check_safe(result, floor=100, ceiling=1000)
        self.assertAlmostEqual(result['bands'][0]['freq_hz'], 180, delta=5)
        self.assertEqual(result['analysed_range_hz'], [100, 1000])

    def test_tweeter_floor(self):
        levels = response((700, 8, .3), (3000, 8, .15))
        self.assertTrue(any(band['freq_hz'] < 800 for band in plan(levels)['bands']))
        result = plan(levels, tweeter_floor_hz=1000)
        self.assertTrue(result['bands'])
        self.check_safe(result, floor=1000)
        self.assertIs(result['safety_checks']['tweeter_floor_preserved'], True)

    def test_tweeter_floor_does_not_lower_the_minimum(self):
        self.assertEqual(plan(min_freq_hz=2000, tweeter_floor_hz=800)['analysed_range_hz'][0], 2000)

    def test_tweeter_floor_below_800_is_refused(self):
        for value in (799.9, 0, -1, math.nan):
            self.refused(plan, tweeter_floor_hz=value, code='invalid_argument')

    def test_max_bands(self):
        levels = response(*((60 * 2 ** i, 6, .1) for i in range(8)))
        self.assertEqual(len(plan(levels, max_bands=3)['bands']), 3)
        self.assertEqual(plan(levels, max_bands=0)['bands'], [])
        self.assertGreaterEqual(len(plan(levels)['bands']), 7)

    def test_highest_peak_comes_first(self):
        self.assertAlmostEqual(plan(max_bands=1)['bands'][0]['freq_hz'], 63, delta=2)

    def test_min_peak(self):
        levels = response((63, 3, .15))
        self.assertTrue(plan(levels)['bands'])
        self.assertEqual(plan(levels, min_peak_db=3.5)['bands'], [])

    def test_bad_options(self):
        for options in ({'max_bands': -1}, {'max_bands': 17}, {'max_bands': 2.0}, {'max_bands': True},
                        {'max_cut_db': 0}, {'max_cut_db': 3}, {'max_cut_db': -12.1}, {'max_cut_db': math.nan},
                        {'min_freq_hz': 19}, {'max_freq_hz': 20001}, {'min_freq_hz': 500, 'max_freq_hz': 500},
                        {'max_freq_hz': 900, 'tweeter_floor_hz': 1000}, {'q_range': (.4, 8)}, {'q_range': (1, 11)},
                        {'q_range': (5, 2)}, {'q_range': 3}, {'sample_rate_hz': 8000}, {'sample_rate_hz': 1e6},
                        {'min_peak_db': 0}, {'min_peak_db': -1}, {'reference_level_db': math.inf}):
            with self.subTest(options):
                self.refused(plan, code='invalid_argument', **options)

    def test_bad_measurements(self):
        for freqs, levels in (([20, 30], [0, 0]), ([20, 30, 40], [0, 0]), ([40, 30, 20], [0] * 3),
                              ([-1, 30, 40], [0] * 3), ([20, 30, 40], [0, math.inf, 0]), ([21, 22, 23], [0] * 3)):
            with self.subTest(freqs):
                self.refused(tc.synthesize_cut_only_peq, freqs, levels, 'flat-reference', code='invalid_measurement')

    def test_deterministic_and_inputs_untouched(self):
        freqs, levels, target = list(GRID), response(*MODES, (400, -9, .1)), curve()
        copies = copy.deepcopy((freqs, levels, target))
        self.assertEqual(json.dumps(plan(levels, target, freqs)), json.dumps(plan(levels, target, freqs)))
        self.assertEqual((freqs, levels, target), copies)

    def test_rough_input_ends_and_stays_safe(self):
        state, levels = 1, []
        for _ in GRID:  # a fixed pseudo-random sequence
            state = state * 1103515245 % 2 ** 31 + 12345
            levels.append(state % 4000 / 100)
        self.check_safe(plan(levels, max_bands=16, min_peak_db=.1))

    def test_result_shape(self):
        result = plan()
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        self.assertEqual(result['target_id'], 'flat-reference')
        self.assertEqual({len(values) for values in result['predicted_curve'].values()}, {len(GRID)})
        self.assertEqual(result['camilladsp_filters'][0], {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': result['bands'][0]['freq_hz'], 'gain': result['bands'][0]['gain_db'],
            'q': result['bands'][0]['q']}})
        self.assertEqual({band['filter_type'] for band in result['bands']}, {'Peaking'})
        checks = result['safety_checks']
        self.assertEqual((checks['cut_only_verified'], checks['max_cut_db'], checks['band_count']),
                         (True, -12, len(result['bands'])))
        self.assertAlmostEqual(result['improvement_db'],
                               result['before_rms_error_db'] - result['after_rms_error_db'], places=6)

    def test_prediction_is_the_sum_of_the_filters(self):
        result = plan()
        expected = result['predicted_curve']['before_db']
        for band in result['bands']:
            change = tc.peaking_response_db(GRID, band['freq_hz'], band['gain_db'], band['q'])
            expected = [level + part for level, part in zip(expected, change)]
        for got, want in zip(result['predicted_curve']['after_db'], expected):
            self.assertAlmostEqual(got, want, delta=.002)

    def test_final_check_refuses_a_boost(self):
        band = {'freq_hz': 100.0, 'gain_db': .1, 'q': 1.0}
        self.refused(tc._verify, [band], -12, 20, 20000, tc.Q, None, code='safety_violation')
        self.refused(tc._verify, [{**band, 'gain_db': -1}], -12, 20, 20000, tc.Q, 800, code='safety_violation')

    def test_custom_target(self):
        tc.save_curve(self.state, curve())
        self.assertEqual(plan(target='my-curve', state_dir=self.state), plan(target=curve()))


class CommandLine(Base):
    def run_cli(self, *argv, status=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(['target', *map(str, argv)])
            except SystemExit as stopped:
                code = stopped.code
        self.assertEqual(code, status, out.getvalue() + err.getvalue())
        return out.getvalue(), err.getvalue()

    def json_cli(self, action, *argv, status=0):
        return json.loads(self.run_cli(action, *argv, '--state-dir', self.state, '--json', status=status)[0])

    def file(self, name, value):
        path = self.base / name
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    def measurement(self):
        return self.file('measurement.json', {'freqs_hz': GRID, 'db': response(*MODES)})

    def test_list(self):
        report = self.json_cli('list')
        self.assertEqual((report['ok'], report['builtin_count'], report['custom_count']), (True, 5, 0))
        self.assertIn('harman-garage  (built-in)', self.run_cli('list', '--state-dir', self.state)[0])
        self.assertFalse(self.state.exists())

    def test_save_show_delete(self):
        path = self.file('curve.json', curve())
        self.assertTrue(self.json_cli('save', '--file', path)['created'])
        self.assertFalse(self.json_cli('save', '--file', path)['created'])
        shown = self.json_cli('show', 'my-curve')['curve']
        self.assertEqual((shown['builtin'], len(shown['points'])), (False, 3))
        self.assertEqual(self.json_cli('delete', 'my-curve')['deleted']['id'], 'my-curve')
        self.assertEqual(self.json_cli('delete', 'my-curve', status=2)['error']['code'], 'unknown_target')

    def test_text_output(self):
        path, state = self.file('curve.json', curve()), ('--state-dir', self.state)
        self.assertEqual(self.run_cli('save', '--file', path, *state)[0], 'Added my-curve.\n')
        self.assertIn('200 Hz', self.run_cli('show', 'my-curve', *state)[0])
        self.assertEqual(self.run_cli('delete', 'my-curve', *state)[0], 'Deleted my-curve.\n')
        text = self.run_cli('synthesize', '--measurement', self.measurement(), '--target', 'flat-reference', *state)[0]
        self.assertIn('Nothing was applied', text)
        self.assertIn('RMS error', text)

    def test_state_directory_from_the_environment(self):
        tc.save_curve(self.state, curve())
        with mock.patch.dict(os.environ, {'GARAGE_DASHBOARD_DATA_DIR': str(self.state)}):
            self.assertIn('my-curve', self.run_cli('list')[0])

    def test_builtins_are_protected(self):
        path = self.file('curve.json', curve('flat-reference'))
        self.assertEqual(self.json_cli('save', '--file', path, status=2)['error']['code'], 'builtin_protected')
        self.assertEqual(self.json_cli('delete', 'flat-reference', status=2)['error']['code'], 'builtin_protected')

    def test_synthesize_both_forms(self):
        flat = self.json_cli('synthesize', '--measurement', self.measurement(), '--target', 'flat-reference')
        self.assertEqual(flat['plan'], plan())
        bands = [{'freq_hz': freq, 'db': db} for freq, db in zip(GRID, response(*MODES))]
        path = self.file('snapshot.json', {'id': 'x', 'label': 'Garage', 'bands': bands})
        self.assertEqual(self.json_cli('synthesize', '--measurement', path, '--target', 'flat-reference'), flat)

    def test_synthesize_options(self):
        report = self.json_cli(
            'synthesize', '--measurement', self.measurement(), '--target', 'harman-garage', '--max-bands', 2,
            '--max-cut-db', '-3', '--min-freq', 40, '--max-freq', 5000, '--tweeter-floor', 900, '--reference-level', 70,
            '--sample-rate', 96000, '--min-peak', 2)
        self.assertEqual(report['plan'], plan(
            target='harman-garage', max_bands=2, max_cut_db=-3.0, min_freq_hz=40, max_freq_hz=5000, tweeter_floor_hz=900,
            reference_level_db=70, sample_rate_hz=96000, min_peak_db=2))

    def test_refused_values_are_status_2(self):
        measurement = self.measurement()
        for argv in (('--target', 'nothing'), ('--target', 'flat-reference', '--max-cut-db', '3'),
                     ('--target', 'flat-reference', '--tweeter-floor', '500'),
                     ('--target', 'flat-reference', '--max-bands', '99')):
            with self.subTest(argv):
                self.assertFalse(self.json_cli('synthesize', '--measurement', measurement, *argv, status=2)['ok'])

    def test_usage_errors_are_status_2(self):
        for argv in ((), ('show',), ('save',), ('synthesize',), ('list', '--jso'), ('nothing',)):
            self.run_cli(*argv, status=2)

    def test_bad_files(self):
        for path, code, status in ((self.base / 'missing', 'file_unreadable', 1), (self.base, 'file_unreadable', 1),
                                   (self.file('bad', '{'), 'invalid_file', 2), (self.file('deep', '[' * 200000), 'invalid_file', 2),
                                   (self.file('big', ' ' * (tc.MAX_MEASUREMENT_BYTES + 1)), 'invalid_file', 2)):
            with self.subTest(path.name):
                report = self.json_cli('synthesize', '--measurement', path, '--target', 'flat-reference', status=status)
                self.assertEqual(report['error']['code'], code)
        _, err = self.run_cli('save', '--file', self.base / 'missing', '--state-dir', self.state, status=1)
        self.assertIn('[file_unreadable]', err)
        self.assertNotIn('Traceback', err)

    def test_damaged_store_is_status_1(self):
        self.plant(b'{')
        self.assertEqual(self.json_cli('list', status=1)['error']['code'], 'store_unreadable')

    def test_state_that_is_no_directory_is_status_1(self):
        self.file('state', 'text')
        self.assertEqual(self.json_cli('list', status=1)['error']['code'], 'storage_failed')


if __name__ == '__main__':
    unittest.main()
