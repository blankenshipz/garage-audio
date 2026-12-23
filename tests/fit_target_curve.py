"""Target curves for the PEQ fit. All curves are SYNTHETIC; standard library only.

When jsonschema is not installed, a small stand-in backed by the repository's own validator lets
the real Application load, as in agent_runtime.py.
"""
import copy
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from acoustic_fixtures import GRID, RATE, room
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import validate

try:
    import jsonschema  # noqa: F401
except ImportError:
    def without_nan(schema, value):
        """value with each NaN replaced by an allowed number: jsonschema lets NaN pass every bound."""
        if isinstance(value, dict):
            known = schema.get('properties', {})
            return {key: without_nan(known.get(key, {}), item) for key, item in value.items()}
        return schema.get('minimum', 0) if isinstance(value, float) and math.isnan(value) else value

    class ValidationError(Exception):
        pass

    class Draft202012Validator:
        def __init__(self, schema):
            self.schema = schema

        def validate(self, value):
            try:
                validate(self.schema, without_nan(self.schema, value))
            except OpsError as error:
                raise ValidationError(str(error)) from None

        def is_valid(self, value):
            try:
                self.validate(value)
            except ValidationError:
                return False
            return True

    module, exceptions = types.ModuleType('jsonschema'), types.ModuleType('jsonschema.exceptions')
    module.Draft202012Validator = Draft202012Validator
    module.exceptions, exceptions.ValidationError = exceptions, ValidationError
    sys.modules.update({'jsonschema': module, 'jsonschema.exceptions': exceptions})

from garage_audio import measurement, target_curve
from garage_audio.application import Application

TARGET = {'low_hz': 40.0, 'high_hz': 640.0, 'tilt_db': -6.0}  # Four octaves.


def in_band(points, target=TARGET):
    return [p['db'] for p in points if target['low_hz'] <= p['frequency_hz'] <= target['high_hz']]


class Validate(unittest.TestCase):
    def test_accepts_the_bounds_and_returns_new_floats(self):
        for target in ({'low_hz': 20, 'high_hz': 20000, 'tilt_db': -12},
                       {'low_hz': 40, 'high_hz': 41.5, 'tilt_db': 12}):
            result = target_curve.validate(target)
            self.assertEqual(result, target)
            self.assertIsNot(result, target)
            self.assertTrue(all(type(value) is float for value in result.values()))

    def test_refuses_the_wrong_shape(self):
        missing = {key: value for key, value in TARGET.items() if key != 'tilt_db'}
        for target in (None, [], 'flat', list(TARGET.items()), {}, missing, {**TARGET, 'extra': 1},
                       {**missing, 'tilt': -6}):
            with self.subTest(target=target), self.assertRaises(ValueError):
                target_curve.validate(target)

    def test_refuses_values_that_are_not_finite_numbers(self):
        for key in TARGET:
            for value in (True, False, None, '100', [100], math.nan, math.inf, -math.inf, 10**400):
                with self.subTest(key=key, value=str(value)[:8]), self.assertRaises(ValueError):
                    target_curve.validate({**TARGET, key: value})

    def test_refuses_values_out_of_bounds(self):
        for change in ({'low_hz': 19.99}, {'high_hz': 20000.1}, {'low_hz': 640}, {'low_hz': 700},
                       {'tilt_db': -12.01}, {'tilt_db': 12.01}):
            with self.subTest(change), self.assertRaises(ValueError):
                target_curve.validate({**TARGET, **change})


class Level(unittest.TestCase):
    def test_tilt_is_the_total_change_across_the_band(self):
        self.assertEqual(target_curve.level_db(TARGET, 40), 0)
        self.assertEqual(target_curve.level_db(TARGET, 640), -6)
        self.assertAlmostEqual(target_curve.level_db(TARGET, 160), -3, places=12)  # The log midpoint.
        self.assertAlmostEqual(target_curve.level_db(TARGET, 80), -1.5, places=12)

    def test_clamped_outside_the_band(self):
        self.assertEqual(target_curve.level_db(TARGET, 20), 0)
        self.assertEqual(target_curve.level_db(TARGET, 20000), -6)

    def test_flat_is_zero_everywhere(self):
        for hz in (20, 160, 20000):
            self.assertEqual(target_curve.level_db(target_curve.FLAT, hz), 0)


class Band(unittest.TestCase):
    def test_intersection_with_the_analysed_range(self):
        self.assertEqual(target_curve.band(TARGET, 20, 1000), (40, 640))
        self.assertEqual(target_curve.band(TARGET, 50, 300), (50, 300))
        self.assertEqual(target_curve.band(target_curve.FLAT, 20, 300), (20, 300))
        self.assertEqual(target_curve.band(TARGET, 20, 80), (40, 80))  # Exactly one octave.

    def test_under_one_octave_raises(self):
        for lo, hi in ((20, 79), (400, 1000), (700, 2000), (20, 30)):
            with self.subTest(lo=lo, hi=hi), self.assertRaises(ValueError):
                target_curve.band(TARGET, lo, hi)
        with self.assertRaises(ValueError):
            target_curve.band({**TARGET, 'high_hz': 79.0}, 20, 1000)


class Residual(unittest.TestCase):
    def test_curve_equal_to_the_target_is_flat(self):
        for offset in (0, 71.3):
            points = [{'frequency_hz': hz, 'db': target_curve.level_db(TARGET, hz)+offset} for hz in GRID]
            for point in target_curve.residual(points, TARGET):
                self.assertAlmostEqual(point['db'], 0, delta=1e-9)
                self.assertEqual(set(point), {'frequency_hz', 'db'})

    def test_recentred_on_the_band_only(self):
        # A large error outside the band must not move the level inside it.
        points = [{'frequency_hz': hz, 'db': target_curve.level_db(TARGET, hz)+(30 if hz < 40 or hz > 640 else 5)}
                  for hz in GRID]
        result = target_curve.residual(points, TARGET)
        self.assertEqual(len(result), len(points))
        for point in result:
            outside = point['frequency_hz'] < 40 or point['frequency_hz'] > 640
            self.assertAlmostEqual(point['db'], 25 if outside else 0, delta=1e-9)

    def test_range_moves_with_the_level_and_input_is_not_changed(self):
        points = room([(60, 6, .2)], nulls=[(200, -9, .1)])['channels']['left']['points']
        before = copy.deepcopy(points)
        result = target_curve.residual(points, TARGET)
        self.assertEqual(points, before)
        self.assertAlmostEqual(statistics.median(in_band(result)), 0, delta=1e-9)
        self.assertGreater(max(p['spread_db'] for p in points), .1)
        for old, new in zip(points, result):
            self.assertEqual(new['frequency_hz'], old['frequency_hz'])
            self.assertEqual(new['spread_db'], old['spread_db'])
            self.assertAlmostEqual(new['maximum_db']-new['minimum_db'], new['spread_db'], delta=1e-9)
            for key in ('minimum_db', 'maximum_db'):
                self.assertAlmostEqual(new[key]-new['db'], old[key]-old['db'], delta=1e-9)

    def test_no_point_in_the_band_raises(self):
        with self.assertRaises(ValueError):
            target_curve.residual([{'frequency_hz': 30, 'db': 0}], TARGET)

    def test_flat_returns_unchanged_copies(self):
        curve = room([(60, 6, .2)])['channels']['left']
        result = target_curve.residual(curve['points'], target_curve.FLAT)
        self.assertEqual(result, curve['points'])
        self.assertIsNot(result[0], curve['points'][0])
        self.assertEqual(target_curve.residual_curve(curve, target_curve.FLAT), curve)

    def test_whole_curve_shares_one_offset(self):
        curve = room([(60, 6, .2), (150, 5, .3)], tilt_db_per_octave=-1)['channels']['left']
        before = copy.deepcopy(curve)
        result = target_curve.residual_curve(curve, TARGET)
        self.assertEqual(curve, before)
        self.assertEqual(result['points'], target_curve.residual(curve['points'], TARGET))
        self.assertEqual(set(result), set(curve))
        offset = target_curve.centre_db(curve['points'], TARGET)
        self.assertEqual(len(result['position_curves']), 3)
        for old, new in zip(curve['position_curves'], result['position_curves']):
            self.assertEqual((new['file_id'], new['position']), (old['file_id'], old['position']))
            for key in ('points', 'import_points'):
                self.assertEqual(len(new[key]), len(old[key]))
                for was, now in zip(old[key], new[key]):
                    self.assertAlmostEqual(
                        was['db']-now['db'], target_curve.level_db(TARGET, was['frequency_hz'])+offset, delta=1e-9)


class Fixture(unittest.TestCase):
    def test_deterministic_with_small_variation(self):
        shape = {'modes': [(60, 6, .2)], 'nulls': [(200, -9, .1)], 'rolloff_hz': 35}
        first = room(**shape)
        self.assertEqual(first, room(**shape))
        self.assertNotEqual(first, room(**shape, seed=2))
        spread = max(p['spread_db'] for p in first['channels']['left']['points'])
        self.assertTrue(0 < spread < 3, spread)

    def test_one_position_and_the_sub_channel(self):
        curve = room([(60, 6, .2)], positions=1, channel='sub')['channels']['sub']
        self.assertEqual(len(curve['position_curves']), 1)
        self.assertTrue(all(p['spread_db'] == 0 for p in curve['points']))
        self.assertAlmostEqual(curve['points'][-1]['frequency_hz'], 300)
        peak = max(curve['points'], key=lambda p: p['db'])
        self.assertLess(abs(math.log2(peak['frequency_hz']/60)), 1/12)

    def test_tilted_room_matches_the_tilted_target(self):
        target = target_curve.validate({'low_hz': 20, 'high_hz': 1000, 'tilt_db': -6})
        points = room(tilt_db_per_octave=-6/math.log2(50))['channels']['left']['points']
        for point in target_curve.residual(points, target):
            self.assertAlmostEqual(point['db'], 0, delta=1e-9)


# (room, SHA-256 of the proposal as sorted JSON), computed at f447fc4, before propose() knew targets.
PINNED = {
    'modes': ({'modes': [(60, 6, .2), (150, 8, .3)]},
              '10da2be6391c5d4f1b2a8b2d5ce520023c35e0789d0400c9df6a31e5bfc54986'),
    'tilt': ({'modes': [(90, 7, .25)], 'tilt_db_per_octave': -1.5, 'rolloff_hz': 35, 'seed': 2},
             'af60d0bbdb4ec1028cae487c035cd5e33a76df6d0dddeb48fdf076e0dfcc89c0'),
    'null': ({'modes': [(55, 9, .25)], 'nulls': [(110, -12, .1)], 'positions': 4, 'seed': 3, 'channel': 'sub'},
             'efcd2e761abc1448d2430fcd6aa069aea892b6b37c8b23b38595fba84808f923')}


def digest(proposal):
    return hashlib.sha256(json.dumps(proposal, sort_keys=True).encode()).hexdigest()


def target(low, high, tilt):
    return {'low_hz': low, 'high_hz': high, 'tilt_db': tilt}


def fit(analysis, wanted=None):
    (result,) = measurement.propose(analysis, RATE, wanted)['channels'].values()
    return result


def octaves(first, second):
    return abs(math.log2(first/second))


class DefaultFit(unittest.TestCase):
    def test_output_without_a_target_is_pinned(self):
        for name, (shape, expected) in PINNED.items():
            with self.subTest(name):
                analysis = room(**shape)
                proposal = measurement.propose(analysis, RATE)
                if digest(proposal) != expected:
                    def rounded(value):
                        if isinstance(value, float): return round(value, 6)
                        if isinstance(value, dict): return {k: rounded(v) for k, v in value.items()}
                        if isinstance(value, list): return [rounded(v) for v in value]
                        return value
                    import sys
                    print('DIAG', sys.version, digest(rounded(proposal)), file=sys.stderr)
                    print('DIAG', json.dumps({ch: c['peq'] for ch, c in proposal['channels'].items()}), file=sys.stderr)
                self.assertEqual(digest(proposal), expected)
                self.assertEqual(digest(measurement.propose(analysis, RATE, target_curve.FLAT)), expected)
                for channel in proposal['channels'].values(): self.assertNotIn('target', channel['target_fit'])


class TargetFit(unittest.TestCase):
    def test_mode_is_cut_under_a_tilted_target(self):
        analysis = room([(60, 6, .2)])
        before = copy.deepcopy(analysis)
        wanted = target(20, 1000, -3)
        result = fit(analysis, wanted)
        self.assertEqual(analysis, before)
        self.assertTrue(any(octaves(eq['freq'], 60) < 1/12 and eq['gain'] < -1 for eq in result['peq']), result['peq'])
        self.assertLess(result['target_fit']['after']['aggregate_rms_db'],
                        result['target_fit']['before']['aggregate_rms_db'])

    def test_result_shape_and_prediction_of_the_original_curve(self):
        analysis = room([(60, 6, .2)])
        plain, result = measurement.propose(analysis, RATE), measurement.propose(analysis, RATE, target(40, 640, -3))
        self.assertEqual(set(result), set(plain))
        old, new = plain['channels']['left'], result['channels']['left']
        self.assertEqual(set(new), set(old))
        self.assertEqual(set(new['target_fit']), set(old['target_fit']) | {'target'})
        self.assertEqual(new['target_fit']['target'], target(40, 640, -3))
        self.assertEqual(new['target_fit']['target_db'], 0)
        points = analysis['channels']['left']['points']
        self.assertEqual(len(new['predicted_normalized_points']), len(points))  # Not cut to the band.
        for point, predicted in zip(points, new['predicted_normalized_points']):
            self.assertAlmostEqual(predicted['db'], point['db']+measurement.peq_db(
                new['peq'], point['frequency_hz'], RATE), delta=1e-9)

    def test_curve_on_the_target_is_left_alone(self):
        analysis = room(tilt_db_per_octave=-6/math.log2(50))
        self.assertEqual(fit(analysis, target(20, 1000, -6))['peq'], [])
        # A bare slope has no local peak, so it gets no filter under flat either. This room follows the
        # tilt within 2 dB, the threshold for a cut; its bump exceeds that only on top of the slope.
        analysis = room([(60, 1.9, .2)], tilt_db_per_octave=-6/math.log2(50), variation=0)
        self.assertTrue(fit(analysis)['peq'])
        self.assertTrue(fit(analysis, target(20, 1000, 0))['peq'])
        self.assertEqual(fit(analysis, target(20, 1000, -6))['peq'], [])

    def test_mode_outside_the_band_is_ignored(self):
        analysis = room([(50, 8, .2)])
        self.assertTrue(any(octaves(eq['freq'], 50) < 1/12 for eq in fit(analysis)['peq']))
        self.assertEqual(fit(analysis, target(80, 200, 0))['peq'], [])
        both = fit(room([(50, 8, .2), (120, 7, .2)]), target(80, 200, 0))['peq']
        self.assertTrue(both)
        self.assertTrue(all(80 <= eq['freq'] <= 200 for eq in both), both)

    def test_metrics_use_only_the_band(self):
        wanted = target(80, 200, 0)
        quiet, loud = (fit(room(modes, variation=0), wanted)['target_fit']['before']
                       for modes in ([(120, 7, .2)], [(120, 7, .2), (30, 12, .1)]))
        self.assertAlmostEqual(quiet['aggregate_rms_db'], loud['aggregate_rms_db'], delta=1e-6)
        for one, other in zip(quiet['positions'], loud['positions']):
            for key in ('grid_rms_db', 'import_rms_db'): self.assertAlmostEqual(one[key], other[key], delta=1e-6)

    def test_bad_targets_raise(self):
        left, sub = room([(60, 6, .2)]), room([(60, 6, .2)], channel='sub')
        for analysis, wanted in ((left, target(80, 150, 0)), (left, target(600, 5000, 0)), (sub, target(200, 1000, 0)),
                                 (left, target(200, 80, 0)), (left, {}), (left, {**TARGET, 'gain': 3})):
            with self.subTest(wanted=wanted), self.assertRaises(target_curve.TargetError):
                measurement.propose(analysis, RATE, wanted)

    def test_band_without_an_imported_point_raises(self):
        analysis = room([(60, 6, .2)])
        position = analysis['channels']['left']['position_curves'][1]
        position['import_points'] = [p for p in position['import_points'] if not 80 <= p['frequency_hz'] <= 200]
        with self.assertRaisesRegex(target_curve.TargetError, 'imported point'):
            measurement.propose(analysis, RATE, target(80, 200, 0))

    def test_every_filter_is_a_bounded_cut_inside_the_band(self):
        rooms = [{'modes': [(45, 9, .2), (90, 7, .15), (180, 8, .2), (360, 6, .2), (700, 7, .2)]},
                 {'modes': [(60, 14, .3), (130, 10, .3)], 'nulls': [(85, -12, .1)], 'seed': 4},
                 {'modes': [(41, 8, .2), (630, 8, .2)], 'tilt_db_per_octave': -1, 'seed': 5},
                 {'modes': [(70, 8, .25)], 'tilt_db_per_octave': 1.5, 'rolloff_hz': 40, 'seed': 6},
                 {'modes': [(50, 9, .25), (110, 8, .2), (280, 9, .2)], 'channel': 'sub', 'seed': 7},
                 {'modes': [(100, 9, .25)], 'positions': 1, 'seed': 8}]
        targets = [target(*band, tilt) for band in ((20, 20000), (40, 640), (80, 200), (43, 260))
                   for tilt in (-12, -3, 0, 6, 12)]
        filters = 0
        for shape in rooms:
            analysis = room(**shape)
            limit = measurement.channel_freq_max(shape.get('channel', 'left'))
            for wanted in targets:
                with self.subTest(shape=shape, target=wanted):
                    result = fit(analysis, wanted)
                    self.assertLessEqual(len(result['peq']), 4)
                    for eq in result['peq']:
                        self.assertTrue(-6 <= eq['gain'] <= 0, eq)
                        self.assertTrue(wanted['low_hz'] <= eq['freq'] <= min(limit, wanted['high_hz']), eq)
                    self.assertLessEqual(result['maximum_electrical_db'], -5.99)
                    before, after = result['target_fit']['before'], result['target_fit']['after']
                    if result['peq']: self.assertTrue(measurement.fit_nonworsening(before, after))
                    else: self.assertEqual(before, after)
                    filters += len(result['peq'])
        self.assertGreater(filters, len(targets))  # The loop above did check filters.


class Operation(unittest.TestCase):
    """calibration.propose with target_curve; no broker call and no sound."""
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        def forbidden(_): raise AssertionError('offline workflow must never call DSP')
        self.app = Application(temporary.name, forbidden)
        self.id = self.op('calibration.plan', name='synthetic only', channels=['left'], positions=['seat'])['id']
        text = '\n'.join(f'{hz:.8f} {70+8*math.exp(-(math.log2(hz/100)/.25)**2):.8f}' for hz in GRID)
        self.op('measurements.import', session_id=self.id, filename='seat.txt', format='rew-response', text=text,
                metadata={'source': 'synthetic', 'position': 'seat', 'channel': 'left', 'sample_rate': RATE,
                          'orientation': '90', 'calibration_sha256': 'a'*64, 'calibration_applied': True,
                          'timing_reference': 'synthetic', 'timing_quality': 'unknown'})
        self.op('calibration.analyze', id=self.id)

    def op(self, operation, **args):
        answer = self.app.execute(operation, args)
        self.assertTrue(answer['ok'], answer)
        return answer['result']

    def stored(self):
        return self.app.path('sessions', self.id).read_bytes()

    def test_without_the_argument_the_record_is_as_before(self):
        analyzed = json.loads(self.stored())
        self.op('calibration.propose', id=self.id)
        expected = {**analyzed, 'proposal': measurement.propose(analyzed['analysis'], RATE),
                    'state': 'proposed', 'sound_disabled': True}
        self.assertEqual(json.loads(self.stored()), expected)
        self.assertNotIn('target', expected['proposal']['channels']['left']['target_fit'])

    def test_valid_target_is_stored(self):
        analysis = json.loads(self.stored())['analysis']
        self.op('calibration.propose', id=self.id, target_curve=target(40, 640, -3))
        proposal = json.loads(self.stored())['proposal']
        self.assertEqual(proposal, measurement.propose(analysis, RATE, target(40, 640, -3)))
        self.assertEqual(proposal['channels']['left']['target_fit']['target'], target(40, 640, -3))
        self.assertTrue(proposal['channels']['left']['peq'])

    def test_refused_target_stores_nothing(self):
        def refused(code, wanted):
            before = self.stored()
            answer = self.app.execute('calibration.propose', {'id': self.id, 'target_curve': wanted})
            self.assertFalse(answer['ok'])
            self.assertEqual(answer['error']['code'], code)
            self.assertEqual(self.stored(), before)
        for _ in range(2):  # Once without and once with an earlier proposal.
            for wanted in (target(200, 80, 0), target(100, 100, 0), target(80, 150, 0), target(600, 5000, 0),
                           target(40, 640, math.nan)):
                with self.subTest(wanted=wanted): refused('target_invalid', wanted)
            # The argument schema refuses these first, as for every other operation.
            for wanted in (None, 'flat', {}, {**TARGET, 'gain': 3}, target(10, 640, 0), target(40, 640, 13)):
                with self.subTest(wanted=wanted): refused('invalid_arguments', wanted)
            self.op('calibration.propose', id=self.id)

    def test_other_failures_are_not_blamed_on_the_target(self):
        before = self.stored()
        for failure in (ValueError('electrical headroom validation failed'), ValueError('math domain error')):
            with self.subTest(str(failure)), patch.object(measurement, 'fit_metrics', side_effect=failure):
                answer = self.app.execute('calibration.propose', {'id': self.id, 'target_curve': target(40, 640, -3)})
                self.assertFalse(answer['ok'])
                self.assertNotEqual(answer['error']['code'], 'target_invalid')
                self.assertEqual(self.stored(), before)


if __name__ == '__main__':
    unittest.main()
