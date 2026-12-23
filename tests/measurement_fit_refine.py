"""Joint refinement of the greedy PEQ fit. All curves are SYNTHETIC; standard library only."""
import copy
import itertools
import math
import time
import unittest
from unittest import mock

from garage_audio import measurement

RATE = 48000
GRID = [20*50**(i/240) for i in range(241)]
# A few accepted steps may each use the 1e-9 dB tolerance of fit_nonworsening.
TOLERANCE = 1e-6


def bump(frequency, height, centre, width):
    return height*math.exp(-(math.log2(frequency/centre)/width)**2)


def skewed(frequency):
    """One peak with a long upper skirt: the best single cut is not centred on the maximum."""
    return bump(frequency, 7, 100, .15) + bump(frequency, 5, 130, .3)


def crowded(frequency):
    """Four peaks, close enough for their cuts to overlap."""
    return (bump(frequency, 8, 45, .2) + bump(frequency, 7, 75, .2)
            + bump(frequency, 9, 130, .25) + bump(frequency, 6, 215, .2))


def analysis(*shapes, channel='left'):
    """The real analysis of one synthetic response per position."""
    positions = [f'p{index}' for index in range(len(shapes))]
    files = [{'id': position, 'sha256': position, 'format': 'rew-response',
              'points': [{'frequency_hz': hz, 'db': 70+shape(hz)} for hz in GRID],
              'metadata': {'source': 'synthetic', 'channel': channel, 'position': position, 'sample_rate': RATE,
                           'orientation': '90', 'calibration_sha256': 'a'*64, 'calibration_applied': True,
                           'timing_reference': 'synthetic', 'timing_quality': 'unknown'}}
             for position, shape in zip(positions, shapes)]
    return measurement.analyze({'files': files, 'plan': {
        'sample_rate': RATE, 'orientation': '90', 'channels': [channel], 'positions': positions}})


def propose(analyzed, channel='left'):
    return measurement.propose(analyzed, RATE)['channels'][channel]


def greedy(analyzed, channel='left'):
    """The same proposal without the refinement."""
    with mock.patch.object(measurement, 'refine', lambda curve, filters, rate, freq_max: filters):
        return propose(analyzed, channel)


def octaves(first, second):
    return abs(math.log2(first['freq']/second['freq']))


CASES = {
    'one skewed peak': ('left', (skewed,)),
    'four overlapping peaks': ('left', (crowded,)),
    'positions that differ': ('left', (skewed, lambda f: bump(f, 8, 108, .25), lambda f: bump(f, 6, 96, .3))),
    'crowded at two positions': ('left', (crowded, lambda f: crowded(f*1.03)*.9)),
    'sub near its upper limit': ('sub', (lambda f: bump(f, 8, 250, .12) + bump(f, 6, 330, .3),)),
}


class Refine(unittest.TestCase):
    def assertBounds(self, filters, freq_max):
        for eq in filters:
            self.assertEqual(set(eq), {'freq', 'q', 'gain'})
            self.assertTrue(-6 <= eq['gain'] <= 0, eq)
            self.assertTrue(.5 <= eq['q'] <= 10, eq)
            self.assertTrue(20 <= eq['freq'] <= freq_max, eq)
        for first, second in itertools.combinations(filters, 2):
            self.assertGreaterEqual(octaves(first, second), .5)

    def test_every_case_improves_without_worsening_a_position(self):
        for name, (channel, shapes) in CASES.items():
            with self.subTest(name):
                analyzed = analysis(*shapes, channel=channel)
                before, after = greedy(analyzed, channel), propose(analyzed, channel)
                self.assertTrue(before['peq'])
                self.assertEqual(len(after['peq']), len(before['peq']))
                self.assertBounds(after['peq'], 300 if channel == 'sub' else 1000)
                old, new = before['target_fit']['after'], after['target_fit']['after']
                self.assertLess(new['aggregate_rms_db'], old['aggregate_rms_db']-1e-3)
                self.assertEqual(len(new['positions']), len(shapes))
                for was, now in zip(old['positions'], new['positions']):
                    for key in ('grid_rms_db', 'import_rms_db'):
                        self.assertLessEqual(now[key], was[key]+TOLERANCE)
                # The reported fit is the fit of the returned filters.
                self.assertEqual(new, measurement.fit_metrics(analyzed['channels'][channel], after['peq'], RATE))
                self.assertLessEqual(after['maximum_electrical_db'], -5.99)

    def test_offset_peak_moves_towards_the_better_centre(self):
        analyzed = analysis(skewed)
        self.assertGreater(propose(analyzed)['peq'][0]['freq'], greedy(analyzed)['peq'][0]['freq'])

    def test_step_that_worsens_one_position_is_refused(self):
        # The aggregate gains from a deeper cut; the second position is already flat at 100 Hz.
        def curve(*levels):
            points = [[{'frequency_hz': hz, 'db': bump(hz, level, 100, .25)} for hz in GRID] for level in levels]
            return {'points': points[0], 'position_curves': [
                {'file_id': str(i), 'position': str(i), 'points': p, 'import_points': p} for i, p in enumerate(points)]}
        start = [{'freq': 100, 'q': 2.8, 'gain': -2}]
        self.assertLess(measurement.refine(curve(8), start, RATE, 1000)[0]['gain'], -3)
        both = curve(8, 0)
        result = measurement.refine(both, start, RATE, 1000)
        for was, now in zip(measurement.fit_metrics(both, start, RATE)['positions'],
                            measurement.fit_metrics(both, result, RATE)['positions']):
            self.assertLessEqual(now['grid_rms_db'], was['grid_rms_db']+TOLERANCE)

    def test_deterministic_and_input_not_changed(self):
        analyzed = analysis(*CASES['crowded at two positions'][1])
        curve, start = analyzed['channels']['left'], greedy(analyzed)['peq']
        saved = copy.deepcopy((curve, start))
        first = measurement.refine(curve, start, RATE, 1000)
        self.assertEqual(first, measurement.refine(curve, start, RATE, 1000))
        self.assertNotEqual(first, start)
        self.assertEqual((curve, start), saved)
        self.assertEqual(propose(analyzed), propose(analyzed))

    def test_no_filter_stays_no_filter(self):
        analyzed = analysis(lambda f: 0)
        self.assertEqual(measurement.refine(analyzed['channels']['left'], [], RATE, 1000), [])
        result = propose(analyzed)
        self.assertEqual(result, greedy(analyzed))
        self.assertEqual(result['peq'], [])
        self.assertFalse(result['useful_cut_available'])
        self.assertEqual(result['target_fit']['before'], result['target_fit']['after'])

    def pulled(self, start, shape, freq_max=1000):
        """Refine from a start whose optimum lies outside a bound."""
        points = [{'frequency_hz': hz, 'db': shape(hz)} for hz in GRID]
        curve = {'points': points, 'position_curves': [
            {'file_id': 'a', 'position': 'a', 'points': points, 'import_points': points}]}
        result = measurement.refine(curve, start, RATE, freq_max)
        self.assertEqual(len(result), len(start))
        self.assertBounds(result, freq_max)
        return result

    def test_bounds_hold_when_the_optimum_is_outside(self):
        cut = {'freq': 100, 'q': 3, 'gain': -5.9}
        self.assertEqual(self.pulled([cut], lambda f: bump(f, 20, 100, .3))[0]['gain'], -6)
        self.assertEqual(self.pulled([dict(cut, gain=-.1)], lambda f: -bump(f, 10, 100, .3))[0]['gain'], 0)
        self.assertEqual(self.pulled([dict(cut, q=.55)], lambda f: 6)[0]['q'], .5)
        self.assertEqual(self.pulled([dict(cut, q=9.5)], lambda f: bump(f, 6, 100, .02))[0]['q'], 10)
        self.assertEqual(self.pulled([dict(cut, freq=20.3)], lambda f: 9 if f < 21 else 0)[0]['freq'], 20)

    def test_sub_frequency_limit(self):
        start, shape = [{'freq': 295, 'q': 3, 'gain': -5}], lambda f: bump(f, 8, 360, .25)
        self.assertEqual(self.pulled(start, shape, 300)[0]['freq'], 300)
        self.assertGreater(self.pulled(start, shape, 1000)[0]['freq'], 300)

    def test_propose_passes_the_role_limit(self):
        for channel, limit in (('sub', 300), ('left', 1000)):
            with mock.patch.object(measurement, 'refine', wraps=measurement.refine) as refine:
                propose(analysis(skewed, channel=channel), channel)
            self.assertEqual([call.args[3] for call in refine.call_args_list], [limit])

    def test_filters_stay_half_an_octave_apart(self):
        # Both filters are drawn to the single peak between them.
        start = [{'freq': 82, 'q': 3, 'gain': -4}, {'freq': 122, 'q': 3, 'gain': -4}]
        alone = [self.pulled([eq], lambda f: bump(f, 9, 100, .2))[0] for eq in start]
        self.assertLess(octaves(*alone), .5)
        self.assertGreaterEqual(octaves(*self.pulled(start, lambda f: bump(f, 9, 100, .2))), .5)

    def test_at_most_eight_passes(self):
        # The optimum is two octaves away: without the cap the search would go on.
        points = [{'frequency_hz': hz, 'db': bump(hz, 9, 400, 1)} for hz in GRID]
        curve = {'points': points, 'position_curves': [
            {'file_id': str(i), 'position': str(i), 'points': points, 'import_points': points[i:]} for i in range(2)]}
        start = [{'freq': 100, 'q': 1, 'gain': -4}]

        def passes(limit=None):
            """The result and the number of passes; each pass steps the three parameters of the one filter."""
            with mock.patch.object(measurement, 'refine_steps', wraps=measurement.refine_steps) as steps, \
                    mock.patch.object(measurement, 'REFINE_PASSES', limit or measurement.REFINE_PASSES):
                result = measurement.refine(curve, start, RATE, 1000)
            self.assertEqual(steps.call_count % 3, 0)
            return result, steps.call_count//3
        capped, count = passes()
        self.assertEqual(count, 8)
        self.assertLessEqual(octaves(capped[0], start[0]), 8/24+1e-4)
        free, count = passes(200)
        self.assertTrue(8 < count < 200, count)
        # From a converged result, one pass without an improvement ends the search.
        start = free
        self.assertEqual(passes(), (free, 1))

    def test_values_are_floats(self):
        # The greedy fit may start from an integer, and every bound is one.
        for eq in self.pulled([{'freq': 100, 'q': 3, 'gain': -6}], lambda f: bump(f, 20, 100, .3)):
            self.assertEqual({type(value) for value in eq.values()}, {float})
        for value, key in ((20, 'freq'), (1000, 'freq'), (.5, 'q'), (10, 'q'), (-6, 'gain'), (0, 'gain')):
            for step in measurement.refine_steps(value, key, 1000):
                self.assertIs(type(step), float, (key, value))

    def test_prepared_series_match_fit_metrics(self):
        # Two positions share their import frequencies; the third has its own.
        curve = analysis(skewed, crowded, skewed)['channels']['left']
        other = curve['position_curves'][2]
        other['import_points'] = [{**p, 'frequency_hz': p['frequency_hz']*1.001} for p in other['import_points'][::2]]
        filters = [{'freq': 20, 'q': 10, 'gain': -6}, {'freq': 100, 'q': 2.8, 'gain': -3.3},
                   {'freq': 400, 'q': .5, 'gain': 0}, {'freq': 1000, 'q': 1.7, 'gain': -.25}]
        for rate in (44100, 48000, 96000):
            fit = measurement.FitSeries(curve, rate)
            self.assertEqual(len(fit.grids), 3)
            responses = [fit.responses(eq) for eq in filters]
            for eq, response in zip(filters, responses):
                # peq_db itself is only good to a few 1e-9 dB at 20 Hz and a high rate.
                for hz, db in zip((p['frequency_hz'] for p in curve['points']), response(0)):
                    self.assertAlmostEqual(db, measurement.peq_db([eq], hz, rate), delta=1e-8)
            for count in range(1, len(filters)+1):
                expected = measurement.fit_metrics(curve, filters[:count], rate)
                expected = [expected['aggregate_rms_db']] + [
                    p[key] for key in ('grid_rms_db', 'import_rms_db') for p in expected['positions']]
                actual = list(measurement.series_rms(fit.residual(responses[:count-1]), responses[count-1]))
                self.assertEqual(len(actual), len(expected))
                for was, now in zip(expected, actual):
                    self.assertAlmostEqual(was, now, delta=1e-9)

    def test_series_rule_matches_fit_nonworsening(self):
        def metrics(values):
            return {'aggregate_rms_db': values[0], 'positions': [
                {'grid_rms_db': values[1], 'import_rms_db': values[2]}]}
        before = [2., 1., 1.5]
        for change in itertools.product((-1e-3, -1e-7, 0, 5e-10, 1e-8), repeat=3):
            after = [value+step for value, step in zip(before, change)]
            result = measurement.series_nonworsening(before, iter(after))
            self.assertEqual(result, after if measurement.fit_nonworsening(metrics(before), metrics(after)) else None)

    def test_dense_multi_position_curve_is_fast(self):
        # 8 positions x 4000 points, each on its own frequencies: nothing can be shared.
        grid = analysis(crowded)['channels']['left']['points']
        curve = {'points': grid, 'position_curves': [
            {'file_id': str(i), 'position': str(i), 'points': grid, 'import_points': [
                {'frequency_hz': hz, 'db': crowded(hz)-4} for hz in
                (20*50**((k+i/8)/4000) for k in range(4000))]} for i in range(8)]}
        start = [{'freq': 50, 'q': 3, 'gain': -2}, {'freq': 130, 'q': 3, 'gain': -2}]
        begun = time.process_time()
        before = measurement.fit_metrics(curve, start, RATE)
        reference = time.process_time()-begun
        begun = time.process_time()
        result = measurement.refine(curve, start, RATE, 1000)
        spent = time.process_time()-begun
        # CPU time against one plain evaluation, so that a slow or busy machine does not matter.
        self.assertLess(spent, 8*reference)
        self.assertNotEqual(result, start)
        after = measurement.fit_metrics(curve, result, RATE)
        self.assertLess(after['aggregate_rms_db'], before['aggregate_rms_db'])
        for was, now in zip(before['positions'], after['positions']):
            for key in ('grid_rms_db', 'import_rms_db'):
                self.assertLessEqual(now[key], was[key]+TOLERANCE)


if __name__ == '__main__':
    unittest.main()
