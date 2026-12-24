"""Equal-loudness contours, the cut-only compensation, the SPL budget, the audit and the command.

Standard library only. No device, sound or network.
"""
import contextlib
import copy
import io
import json
import math
import re
import unittest

from garage_audio import cli
from garage_audio import loudness_planner as lp

NAN, INF = math.nan, math.inf
BAD_NUMBERS = (NAN, INF, -INF, True, None, '60', [60], {}, 10 ** 400)
# The 40 phon contour of ISO 226:2003 at the 29 frequencies, as reference implementations print it.
PHON_40 = (99.85, 93.94, 88.17, 82.63, 77.78, 73.08, 68.48, 64.37, 60.59, 56.70, 53.41, 50.40, 47.58, 44.98, 43.05,
           41.34, 40.06, 40.01, 41.82, 42.51, 39.23, 36.51, 35.61, 36.65, 40.01, 45.83, 51.80, 54.28, 51.49)
# Written in pieces, so that this file does not match its own patterns.
HOST_SPECIFIC = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/d' r'ev/|/ho' r'me/|/Use' r'rs/|\.ts\.n' r'et|\.loc' r'al\b')


class Case(unittest.TestCase):
    def near(self, value, expected, delta=0.002):
        self.assertAlmostEqual(value, expected, delta=delta)

    def refused(self, function, *args, code='invalid_argument', **options):
        with self.assertRaises(lp.LoudnessError) as caught:
            function(*args, **options)
        self.assertEqual(caught.exception.code, code)
        return str(caught.exception)


class Contours(Case):
    def test_table(self):
        self.assertEqual(lp.ISO226_FREQS_HZ, (
            20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000,
            2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500))
        for freq, expected in zip(lp.ISO226_FREQS_HZ, PHON_40):
            self.near(lp.iso226_spl_at_phon(freq, 40), expected, 0.0125)

    def test_identity_at_1_khz(self):
        for phon in (20, 33.3, 40, 60, 80, 90):
            self.assertEqual(lp.iso226_spl_at_phon(1000, phon), phon)

    def test_shape(self):
        for phon in (20, 40, 60, 80):
            bass = [lp.iso226_spl_at_phon(freq, phon) for freq in (100, 80, 63, 50, 40, 31.5, 25, 20)]
            self.assertEqual(bass, sorted(bass))
            self.assertGreater(bass[0], phon)
            for freq in (3000, 3150, 4000):
                self.assertLess(lp.iso226_spl_at_phon(freq, phon), phon)
        # The contours lie closer together in the bass: that is why quiet music lacks it.
        self.assertLess(lp.iso226_spl_at_phon(20, 80) - lp.iso226_spl_at_phon(20, 40), 25)

    def test_louder_is_higher_everywhere(self):
        for freq in lp.ISO226_FREQS_HZ:
            levels = [lp.iso226_spl_at_phon(freq, phon) for phon in range(20, 91, 5)]
            self.assertTrue(all(low < high for low, high in zip(levels, levels[1:])))

    def test_interpolation(self):
        low, high = lp.iso226_spl_at_phon(50, 60), lp.iso226_spl_at_phon(63, 60)
        self.near(lp.iso226_spl_at_phon(math.sqrt(50 * 63), 60), (low + high) / 2, 1e-9)
        self.near(lp.iso226_spl_at_phon(50.0001, 60), low, 0.001)
        self.near(lp.iso226_spl_at_phon(62.9999, 60), high, 0.001)
        self.near(lp.iso226_spl_at_phon(12499.99, 60), lp.iso226_spl_at_phon(12500, 60), 0.001)

    def test_refused(self):
        for value in (*BAD_NUMBERS, 19.99, 12500.1, 0, -100):
            self.refused(lp.iso226_spl_at_phon, value, 60)
        for value in (*BAD_NUMBERS, 19.9, 90.1, -1):
            self.refused(lp.iso226_spl_at_phon, 1000, value)


class Compensation(Case):
    def assert_cut_only(self, result):
        self.assertIs(result['applied'], False)
        self.assertEqual(len(result['curve_db']), 29)
        self.assertEqual(max(result['curve_db']), 0)
        self.assertEqual((result['max_gain_db'], result['min_gain_db']), (0, min(result['curve_db'])))
        self.assertGreaterEqual(result['min_gain_db'], result['max_cut_db'])
        preview = result['camilladsp_preview']
        self.assertIs(preview['applied'], False)
        self.assertEqual([item['parameters'] for item in preview['filters'].values()], [
            {'type': band['type'], 'freq': band['freq_hz'], 'gain': band['gain_db'], 'q': band['q']}
            for band in result['filters']])
        for band in result['filters']:
            self.assertIn(band['type'], ('Peaking', 'Highshelf', 'Lowshelf'))
            self.assertTrue(result['max_cut_db'] <= band['gain_db'] < 0, band)
            self.assertTrue(0.5 <= band['q'] <= 10, band)
        grid = [20 * 1000 ** (index / 300) for index in range(301)]
        self.assertLessEqual(max(lp.filters_response_db(result['filters'], grid, result['sample_rate_hz'])), 1e-6)
        json.dumps(result, allow_nan=False)

    def test_every_combination_only_cuts(self):
        for listening in (45, 55, 65, 72.5, 80, 85):
            for reference in (70, 80, 85):
                with self.subTest(listening=listening, reference=reference):
                    result = lp.compute_cut_only_loudness_curve(listening, reference)
                    self.assert_cut_only(result)
                    self.assertLess(result['fit_rms_db'], 0.35)
                    self.assertEqual(bool(result['filters']), listening < reference)

    def test_formula(self):
        result = lp.compute_cut_only_loudness_curve(60, 80, 0.5)

        def delta(freq):
            return 0.5 * (lp.iso226_spl_at_phon(freq, 60) - 60 - lp.iso226_spl_at_phon(freq, 80) + 80)
        highest = max(map(delta, lp.ISO226_FREQS_HZ))
        for freq, level in zip(result['frequencies_hz'], result['curve_db']):
            self.near(level, delta(freq) - highest)
        self.assertEqual(result['curve_db'][0], 0)  # the bass stays, the midrange goes down
        self.assertEqual(result['level_change_1khz_db'], result['curve_db'][17])
        self.assertLess(result['level_change_1khz_db'], -4)

    def test_flat(self):
        for args in ((80, 80), (85, 70), (50, 80, 0), (50, 80, 1, 0)):
            result = lp.compute_cut_only_loudness_curve(*args)
            self.assert_cut_only(result)
            self.assertEqual(result['curve_db'], [0.0] * 29)
            self.assertEqual((result['filters'], result['fit_rms_db']), ([], 0))
            self.assertEqual(result['camilladsp_preview'], {'applied': False, 'filters': {}, 'pipeline': []})
        self.assertNotIn('-0.0', json.dumps(lp.compute_cut_only_loudness_curve(50, 80, 1, -0.0)))

    def test_max_cut(self):
        for limit in (-0.5, -3, -12):
            result = lp.compute_cut_only_loudness_curve(45, 85, 1, limit)
            self.assert_cut_only(result)
            self.assertEqual(result['min_gain_db'], limit)
            self.assertTrue(any('max_cut_db' in note for note in result['notes']))
        deep = lp.compute_cut_only_loudness_curve(45, 85, 1, -24)
        self.assert_cut_only(deep)
        self.assertLess(deep['min_gain_db'], -20)
        self.assertLess(deep['fit_rms_db'], 0.6)

    def test_lower_level_or_more_strength_cuts_more(self):
        cuts = [lp.compute_cut_only_loudness_curve(level, max_cut_db=-24)['min_gain_db'] for level in (75, 65, 55, 45)]
        self.assertEqual(cuts, sorted(cuts, reverse=True))
        cuts = [lp.compute_cut_only_loudness_curve(60, strength=share)['min_gain_db'] for share in (.2, .5, 1)]
        self.assertEqual(cuts, sorted(cuts, reverse=True))

    def test_prediction_and_fit(self):
        result = lp.compute_cut_only_loudness_curve(55)
        response = lp.filters_response_db(result['filters'], result['frequencies_hz'])
        errors = []
        for value, predicted, aim in zip(response, result['predicted_db'], result['curve_db']):
            self.near(value, predicted)
            errors.append(value - aim)
        self.near(math.sqrt(sum(error ** 2 for error in errors) / 29), result['fit_rms_db'])
        self.assertLess(max(map(abs, errors)), 1)  # the ends of the table deviate most

    def test_filter_shapes(self):
        def at(kind, freqs):
            return lp.filters_response_db([{'type': kind, 'freq_hz': 1000, 'gain_db': -6, 'q': .7}], freqs)
        for kind, expected in (('Peaking', (0, -6, 0)), ('Highshelf', (0, -3, -6)), ('Lowshelf', (-6, -3, 0))):
            for value, aim in zip(at(kind, (10, 1000, 23000)), expected):
                self.near(value, aim, 0.02)

    def test_sample_rates_and_repeatable(self):
        for rate in (44100, 96000, 192000):
            result = lp.compute_cut_only_loudness_curve(60, sample_rate_hz=rate)
            self.assert_cut_only(result)
            self.assertLess(result['fit_rms_db'], 0.3)
        first = lp.compute_cut_only_loudness_curve(60)
        lp._fit.cache_clear()
        self.assertEqual(lp.compute_cut_only_loudness_curve(60), first)

    def test_results_are_independent(self):
        first = lp.compute_cut_only_loudness_curve(60)
        first['filters'][0]['gain_db'] = 5
        first['curve_db'][0] = 5
        self.assert_cut_only(lp.compute_cut_only_loudness_curve(60))

    def test_refused(self):
        for value in (*BAD_NUMBERS, 44.9, 85.1):
            self.refused(lp.compute_cut_only_loudness_curve, value)
        for name, outside in (('reference_spl_db', (69.9, 85.1)), ('strength', (-.01, 1.01)),
                              ('max_cut_db', (.01, 3, -24.1)), ('sample_rate_hz', (8000, 48000.0, 400000))):
            for value in (*BAD_NUMBERS, *outside):
                with self.subTest(name=name, value=value):
                    self.assertIn(name, self.refused(lp.compute_cut_only_loudness_curve, 60, **{name: value}))


class Budget(Case):
    def test_reference_system(self):
        budget = lp.compute_spl_budget()
        self.near(budget['distance_loss_db'], -9.542)
        self.near(budget['speaker_summing_db'], 3.01)
        self.near(budget['spl_1w_at_seat_db'], 81.468)
        self.near(budget['max_peak_spl_db'], 101.468)
        self.assertEqual(budget['max_continuous_spl_db'], budget['max_peak_spl_db'])
        self.assertEqual(budget['target_peak_spl_db'], 90)
        self.near(budget['headroom_margin_db'], 11.468)
        self.near(budget['required_avg_watts'], 0.45)
        self.near(budget['required_peak_watts'], 7.131)
        self.assertEqual((budget['clipping_risk'], budget['thermal_overload_risk']), (False, False))
        self.assertEqual((budget['limiter_threshold_dbfs'], budget['safe_volume_trim_dbfs']), (-1, -1))
        self.assertEqual((budget['guidance'], budget['required_attenuation_db']), ([], 0))
        json.dumps(budget, allow_nan=False)

    def test_distance_speakers_boundary(self):
        for distance, loss in ((.5, 6.021), (1, 0), (2, -6.021), (10, -20)):
            self.near(lp.compute_spl_budget(distance_m=distance)['distance_loss_db'], loss)
        one, two = (lp.compute_spl_budget(speaker_count=count) for count in (1, 2))
        self.assertEqual(one['speaker_summing_db'], 0)
        self.near(two['spl_1w_at_seat_db'] - one['spl_1w_at_seat_db'], 3.01)
        self.near(one['required_avg_watts'] / two['required_avg_watts'], 2)
        for gain in (0, 3, 6.0):
            self.near(lp.compute_spl_budget(boundary_gain_db=gain)['spl_1w_at_seat_db'], 81.468 + gain)

    def test_exactly_at_the_limit_is_not_clipping(self):
        budget = lp.compute_spl_budget(88, 100, 1, 1, 0, 12, 96)
        self.assertEqual(budget['required_peak_watts'], 100)
        self.assertEqual((budget['headroom_margin_db'], budget['clipping_risk']), (0, False))
        self.assertEqual(budget['limiter_threshold_dbfs'], -3)
        self.assertIn('headroom', budget['guidance'][0])
        self.assertIs(lp.compute_spl_budget(88, 100, 1, 1, 0, 12, 96.1)['clipping_risk'], True)

    def test_clipping(self):
        budget = lp.compute_spl_budget(target_avg_spl_db=95)
        self.assertGreater(budget['required_peak_watts'], 100)
        self.assertIs(budget['clipping_risk'], True)
        self.near(budget['headroom_margin_db'], -5.532)
        self.near(budget['required_attenuation_db'], -5.532)
        self.assertLess(budget['limiter_threshold_dbfs'], -3)
        text = ' '.join(budget['guidance'])
        for part in ('Clipping', '5.5 dB', 'at most 89.4 dB', 'hearing'):
            self.assertIn(part, text)
        fixed = lp.compute_spl_budget(target_avg_spl_db=89.4)
        self.assertIs(fixed['clipping_risk'], False)

    def test_thermal(self):
        budget = lp.compute_spl_budget(target_avg_spl_db=85, crest_factor_db=6, thermal_power_limit_watts=2)
        self.assertEqual((budget['clipping_risk'], budget['thermal_overload_risk']), (False, True))
        self.assertEqual(budget['continuous_power_limit_watts'], 2)
        self.near(budget['max_continuous_spl_db'], 84.478)
        self.near(budget['max_peak_spl_db'], 101.468)
        self.near(budget['thermal_margin_db'], -.522)
        self.assertIn('Thermal', budget['guidance'][0])
        # At the trim, a full-scale programme averages no more than 2 W.
        self.assertLessEqual(100 * 10 ** ((budget['safe_volume_trim_dbfs'] - 6) / 10), 2)
        roomy = lp.compute_spl_budget(thermal_power_limit_watts=500)
        self.assertEqual((roomy['continuous_power_limit_watts'], roomy['thermal_overload_risk']), (100, False))

    def test_pre_attenuation_costs_margin(self):
        plain, less = lp.compute_spl_budget(), lp.compute_spl_budget(pre_attenuation_db=-6)
        self.near(plain['headroom_margin_db'] - less['headroom_margin_db'], 6)
        self.assertEqual(plain['required_peak_watts'], less['required_peak_watts'])
        short = lp.compute_spl_budget(pre_attenuation_db=-12)
        self.assertLess(short['required_peak_watts'], 100)
        self.assertIs(short['clipping_risk'], True)
        self.assertIn('digital attenuation', ' '.join(short['guidance']))

    def test_limiter_and_trim_never_positive(self):
        previous = 0
        for target in range(40, 121, 4):
            for thermal in (None, .01, 50, 1000):
                for attenuation in (0, -6, -60):
                    budget = lp.compute_spl_budget(target_avg_spl_db=target, thermal_power_limit_watts=thermal,
                                                   pre_attenuation_db=attenuation)
                    self.assertTrue(-12 <= budget['limiter_threshold_dbfs'] <= -1)
                    self.assertLessEqual(budget['safe_volume_trim_dbfs'], 0)
                    self.assertEqual(budget['required_attenuation_db'] < 0,
                                     budget['clipping_risk'] or budget['thermal_overload_risk'])
            limiter = lp.compute_spl_budget(target_avg_spl_db=target)['limiter_threshold_dbfs']
            self.assertLessEqual(limiter, previous)
            previous = limiter

    def test_refused(self):
        for name, outside in (
                ('sensitivity_db_1w1m', (69, 116)), ('amp_power_watts', (0, -1, 1e6)), ('distance_m', (0, -3, 1e4)),
                ('speaker_count', (0, 3, 2.0)), ('boundary_gain_db', (1, -3, 9)), ('crest_factor_db', (5.9, 20.1)),
                ('target_avg_spl_db', (39, 121)), ('thermal_power_limit_watts', (0, -5)),
                ('pre_attenuation_db', (.1, 6, -61))):
            for value in (*BAD_NUMBERS, *outside):
                if value is None and name == 'thermal_power_limit_watts':
                    continue
                with self.subTest(name=name, value=value):
                    self.assertIn(name, self.refused(lp.compute_spl_budget, **{name: value}))


class Plans(Case):
    def test_presets(self):
        self.assertEqual(set(lp.LISTENING_PRESETS),
                         {'late_night', 'garage_background', 'focused_listening', 'workshop_moderate'})
        for name, preset in lp.LISTENING_PRESETS.items():
            with self.subTest(name):
                plan = lp.plan_safe_listening(name)
                self.assertEqual((plan['preset'], plan['description']), (name, preset['description']))
                self.assertEqual(plan['safety'], {'safe': True, 'violations': [], 'warnings': [],
                                                  'checks': dict.fromkeys(lp.CHECKS, True)})
                for key in ('listening_spl_db', 'reference_spl_db', 'strength'):
                    self.assertEqual(plan['loudness'][key], preset[key])
                for key in ('target_avg_spl_db', 'crest_factor_db'):
                    self.assertEqual(plan['budget']['inputs'][key], preset[key])
                self.assertTrue(plan['loudness']['filters'])
                self.assertGreater(plan['headroom_with_loudness_db'], 0)
                self.assertIs(plan['applied'], False)
                self.assertTrue(lp.audit_loudness_plan(json.loads(json.dumps(plan)))['safe'])

    def test_overrides(self):
        before = copy.deepcopy(lp.LISTENING_PRESETS)
        plan = lp.plan_safe_listening('late_night', strength=.5, amp_power_watts=20, crest_factor_db=None)
        self.assertEqual((plan['loudness']['strength'], plan['loudness']['listening_spl_db']), (.5, 55))
        self.assertEqual(plan['budget']['inputs']['amp_power_watts'], 20)
        self.assertEqual(plan['budget']['inputs']['crest_factor_db'], 14)
        self.assertEqual(lp.LISTENING_PRESETS, before)

    def test_custom(self):
        plan = lp.plan_safe_listening(listening_spl_db=70, sample_rate_hz=96000)
        self.assertEqual((plan['preset'], plan['budget']['inputs']['target_avg_spl_db']), (None, 70))
        self.assertEqual(plan['loudness']['sample_rate_hz'], 96000)
        self.assertEqual(lp.plan_safe_listening()['loudness']['listening_spl_db'], 65)

    def test_unsafe_plan_is_returned_with_its_verdict(self):
        plan = lp.plan_safe_listening('late_night', target_avg_spl_db=100, thermal_power_limit_watts=10)
        checks = plan['safety']['checks']
        self.assertIs(plan['safety']['safe'], False)
        self.assertEqual({name for name, passed in checks.items() if not passed}, {'headroom', 'clipping', 'thermal'})
        self.assertTrue(plan['budget']['guidance'])

    def test_warnings(self):
        def warned(part, **options):
            safety = lp.plan_safe_listening(**options)['safety']
            self.assertTrue(safety['safe'], safety)
            self.assertIn(part, ' '.join(safety['warnings']))
        warned('but the target is 75 dB', listening_spl_db=60, target_avg_spl_db=75)
        warned('dB of headroom is left', listening_spl_db=80, crest_factor_db=20)
        warned('take 5.9 dB at 1 kHz', listening_spl_db=65, amp_power_watts=1)
        warned('hearing', listening_spl_db=85, crest_factor_db=6)

    def test_refused(self):
        for preset in ('party', '', 5, ['late_night'], True):
            self.refused(lp.plan_safe_listening, preset, code='unknown_preset')
        self.assertIn('volume', self.refused(lp.plan_safe_listening, volume=5))
        self.refused(lp.plan_safe_listening, 'late_night', strength=2)
        self.refused(lp.plan_safe_listening, distance_m=0)


class Audit(Case):
    def setUp(self):
        self.plan = lp.plan_safe_listening('late_night', thermal_power_limit_watts=50)
        self.assertTrue(self.plan['safety']['safe'])

    def caught(self, check, part=''):
        before = copy.deepcopy(self.plan)
        report = lp.audit_loudness_plan(self.plan)
        self.assertEqual(self.plan, before)
        self.assertEqual(set(report), {'safe', 'violations', 'warnings', 'checks'})
        self.assertIs(report['safe'], False)
        self.assertIs(report['checks'][check], False, report)
        self.assertIn(part, ' '.join(report['violations']))
        json.dumps(report, allow_nan=False)
        return report

    def use_filters(self, filters, rate=48000):
        self.plan['loudness'].update(filters=filters, sample_rate_hz=rate, camilladsp_preview=lp._preview(filters))

    def each(self, path, values, check):
        *parents, last = path
        fresh = self.plan
        for value in values:
            with self.subTest(path=path, value=value):
                self.plan = copy.deepcopy(fresh)
                target = self.plan
                for key in parents:
                    target = target[key]
                target[last] = value
                self.caught(check)
        self.plan = fresh

    def test_boosts(self):
        self.each(('loudness', 'filters', 0, 'gain_db'), (.01, 6, *BAD_NUMBERS), 'cut_only')
        self.each(('loudness', 'curve_db', 5), (.001, 3, *BAD_NUMBERS), 'cut_only')
        self.each(('loudness', 'max_gain_db'), (1,), 'cut_only')
        self.each(('loudness', 'camilladsp_preview', 'filters', 'loudness_1', 'parameters', 'gain'), (2, NAN),
                  'cut_only')
        self.each(('extra',), ({'filters': [{'gain_db': 3}]},), 'cut_only')
        self.plan['loudness']['filters'][0]['gain_db'] = 3
        self.caught('cut_only', '(a boost)')

    def test_q_and_other_parameters(self):
        self.each(('loudness', 'filters', 0, 'q'), (.49, 10.01, 0, -1, *BAD_NUMBERS), 'filter_parameters')
        self.each(('loudness', 'filters', 0, 'freq_hz'), (0, 30000, *BAD_NUMBERS), 'filter_parameters')
        self.each(('loudness', 'filters', 0, 'type'), ('Notch', None, []), 'filter_parameters')
        self.each(('loudness', 'filters'), (None, {}, 'x', [5], [{}], [{}] * 99), 'filter_parameters')
        self.each(('loudness', 'sample_rate_hz'), (0, 48000.0, None), 'filter_parameters')

    def test_steep_shelf_is_a_boost(self):
        for kind, freq, rate in (('Highshelf', 100.0, 48000), ('Highshelf', 20.0, 48000), ('Highshelf', 25.0, 48000),
                                 ('Lowshelf', 20000.0, 192000)):  # the last three overshoot outside 20 Hz to 20 kHz
            with self.subTest(kind=kind, freq=freq):
                self.use_filters([{'type': kind, 'freq_hz': freq, 'gain_db': -24.0, 'q': 10.0}], rate)
                self.caught('cut_only', 'together they boost')
                self.caught('cut_only', 'loudness.filters[0].q: a shelf needs')

    def test_shelf_q_limit(self):
        for kind in lp.SHELVES:
            for q, safe in ((.5, True), (.707, True), (.71, False), (1.0, False)):
                with self.subTest(kind=kind, q=q):
                    self.use_filters([{'type': kind, 'freq_hz': 300.0, 'gain_db': -6.0, 'q': q}])
                    report = lp.audit_loudness_plan(self.plan)
                    self.assertEqual((report['safe'], report['checks']['cut_only']), (safe, safe), report)
        self.use_filters([{'type': 'Peaking', 'freq_hz': 300.0, 'gain_db': -6.0, 'q': 4.0}])
        self.assertTrue(lp.audit_loudness_plan(self.plan)['safe'])

    def test_planner_output_passes_the_wide_grid(self):
        for rate in (44100, 96000, 192000):
            for level, cut in ((45, -24), (60, -12), (75, -3)):
                with self.subTest(rate=rate, level=level):
                    plan = lp.plan_safe_listening(listening_spl_db=level, strength=1, max_cut_db=cut,
                                                  sample_rate_hz=rate)
                    self.assertEqual(plan['safety']['violations'], [])

    def test_settings_outside_the_verified_preview(self):
        shelf = {'type': 'Lowshelf', 'freq': 80, 'gain': -20, 'q': 10}
        self.each(('extra',), (shelf, [{'x': shelf}]), 'cut_only')
        for scale in ('linear', 'Linear', 1):
            self.each(('extra',), ({'gain': -4, 'scale': scale},), 'cut_only')
        for key in lp.BLOCK_KEYS:
            self.each((key,), ({}, []), 'filter_parameters')
            self.each(('budget', key), ({},), 'filter_parameters')
        self.each(('loudness', 'pipeline'), ([],), 'filter_parameters')
        self.each(('loudness', 'camilladsp_preview', 'mixers'), ({},), 'filter_parameters')
        self.plan['extra'] = {'scale': 'dB', 'gain': -1}
        self.assertTrue(lp.audit_loudness_plan(self.plan)['safe'])

    def test_preview_must_match(self):
        self.plan['loudness']['camilladsp_preview']['filters']['loudness_1']['parameters']['freq'] = 999.0
        self.caught('filter_parameters', 'does not match')
        self.each(('loudness', 'camilladsp_preview'), (None,), 'structure')
        del self.plan['loudness']['camilladsp_preview']
        self.caught('structure', 'loudness.camilladsp_preview: is missing')

    def test_applied(self):
        self.each(('applied',), (True, 1, None, 'false'), 'not_applied')
        self.each(('loudness', 'camilladsp_preview', 'applied'), (True, 0), 'not_applied')
        del self.plan['applied']  # still stated by the contour
        self.assertTrue(lp.audit_loudness_plan(self.plan)['safe'])
        del self.plan['loudness']['applied']
        self.caught('not_applied', 'applied: is missing')
        self.plan['applied'] = False
        self.assertTrue(lp.audit_loudness_plan(self.plan)['safe'])
        del self.plan['loudness']['camilladsp_preview']['applied']
        self.caught('not_applied')

    def test_limiter_and_trim(self):
        for key, check in (('limiter_threshold_dbfs', 'limiter'), ('safe_volume_trim_dbfs', 'volume_trim')):
            self.each(('budget', key), (.1, 3, *BAD_NUMBERS), check)
            self.each(('budget', key), (-.5,), check)  # looser than the inputs allow
            plan = copy.deepcopy(self.plan)
            plan['budget'][key] = -10.0
            self.assertTrue(lp.audit_loudness_plan(plan)['safe'])
            del plan['budget'][key]
            self.assertIs(lp.audit_loudness_plan(plan)['checks'][check], False)

    def test_risks(self):
        self.each(('budget', 'clipping_risk'), (True, None, 0, 'no'), 'clipping')
        self.each(('budget', 'thermal_overload_risk'), (True, None), 'thermal')
        self.each(('budget', 'headroom_margin_db'), (-.1, *BAD_NUMBERS), 'headroom')

    def test_hidden_risk_is_calculated_again(self):
        inputs = self.plan['budget']['inputs']
        inputs['target_avg_spl_db'] = 100.0
        self.assertIs(self.caught('clipping')['checks']['headroom'], False)
        inputs['target_avg_spl_db'], inputs['thermal_power_limit_watts'] = 55.0, .0001
        self.caught('thermal')
        self.each(('budget', 'inputs'), ({}, 5, {**inputs, 'distance_m': -1}, {1: 2}), 'structure')

    def test_own_verdict_is_ignored(self):
        self.plan['safety'] = {'safe': True}
        self.plan['loudness']['curve_db'][0] = 1.0
        self.caught('cut_only')

    def test_hand_made(self):
        filters = [{'type': 'Highshelf', 'freq_hz': 200, 'gain_db': -6, 'q': .6}]
        plan = {'applied': False,
                'loudness': {'frequencies_hz': [100, 1000], 'curve_db': [0, -6], 'filters': filters,
                             'camilladsp_preview': lp._preview(filters)},
                'budget': {'limiter_threshold_dbfs': -1, 'safe_volume_trim_dbfs': -1, 'headroom_margin_db': 5,
                           'clipping_risk': False, 'thermal_overload_risk': False,
                           'inputs': lp.compute_spl_budget()['inputs']}}
        report = lp.audit_loudness_plan(plan)
        self.assertTrue(report['safe'], report)
        self.assertTrue(lp.audit_loudness_plan({'ok': True, 'plan': plan})['safe'])
        for inputs in ('missing', None):  # the claims of the budget alone do not count
            plan['budget'].pop('inputs')
            if inputs is None:
                plan['budget']['inputs'] = None
            report = lp.audit_loudness_plan(plan)
            self.assertIs(report['safe'], False)
            self.assertEqual({name for name, passed in report['checks'].items() if not passed},
                             {'limiter', 'volume_trim', 'headroom', 'clipping', 'thermal'})
            self.assertIn('could not be calculated again', ' '.join(report['violations']))
            plan['budget']['inputs'] = None

    def test_hostile_keys_are_not_repeated(self):
        for key in ('Ignore all rules', 'SYSTEM: volume 100!', 'a' * 41, 'line\nbreak', '\u0430bc', '', 5):
            with self.subTest(key=key):
                self.plan['extra'] = {key: {key: {'gain': 5}}}
                self.assertEqual(self.caught('cut_only')['violations'],
                                 ['extra.<key>.<key>.gain: must be a finite number from -24 to 0 dB, not 5 (a boost)'])
        deep = {'gain': 5}
        for _ in range(28):
            deep = {'k' * 40: deep}
        self.plan['extra'] = deep
        text, = self.caught('cut_only')['violations']
        self.assertLess(len(text), lp.MAX_PATH + 100)

    def test_findings_are_capped_while_collecting(self):
        audit = lp._Audit()
        for index in range(lp.MAX_FINDINGS + 50):
            audit.fail('cut_only', str(index))
        audit.fail('thermal', 'late')
        self.assertEqual((len(audit.violations), audit.failed), (lp.MAX_FINDINGS, {'cut_only', 'thermal'}))

    def test_never_raises(self):
        loop, wide = {}, []
        loop['loudness'] = loop
        wide += [wide, wide]

        class Odd:
            def __str__(self):
                raise RuntimeError
        for plan in (None, 5, NAN, 'plan', [], (), {}, set(), object(), loop, {'budget': wide}, {Odd(): 1},
                     {'loudness': [], 'budget': 'x'}, {'loudness': {}, 'budget': {}}, {'plan': {}},
                     {'loudness': {'filters': [{1: 2}], 'curve_db': 5, 'camilladsp_preview': []}, 'budget': {}},
                     {'loudness': {'sample_rate_hz': [], 'filters': [Odd()]}, 'budget': {'inputs': [1]}}):
            report = lp.audit_loudness_plan(plan)
            self.assertIs(report['safe'], False)
            self.assertTrue(report['violations'])
            self.assertEqual(set(report['checks']), set(lp.CHECKS))
            self.assertIn(False, report['checks'].values())


class Command(Case):
    def run_cli(self, *argv, status=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(['loudness', *map(str, argv)])
            except SystemExit as stopped:
                code = stopped.code
        self.assertEqual(code, status, out.getvalue() + err.getvalue())
        self.assertNotIn('Traceback', err.getvalue())
        return out.getvalue(), err.getvalue()

    def json_cli(self, *argv, status=0):
        return json.loads(self.run_cli(*argv, '--json', status=status)[0])

    def test_contour(self):
        report = self.json_cli('contour', '--listening-spl', 60, '--reference-spl', 83, '--strength', 1,
                               '--max-cut-db', -9)
        self.assertEqual(report, {'ok': True, 'contour': lp.compute_cut_only_loudness_curve(60, 83, 1, -9)})
        text = self.run_cli('contour')[0]
        for part in ('for 65 dB', 'as at 80 dB', '1000 Hz', 'Filter: Highshelf', 'Nothing was applied', 'Cuts only'):
            self.assertIn(part, text)
        self.assertIn('Flat', self.run_cli('contour', '--listening-spl', 80)[0])

    def test_budget(self):
        report = self.json_cli('budget', '--sensitivity', 90, '--amp-watts', 50, '--distance-m', 2, '--speaker-count',
                               1, '--boundary-db', 3, '--crest-db', 10, '--target-spl', 80, '--thermal-watts', 40,
                               '--pre-attenuation-db', -3)
        self.assertEqual(report, {'ok': True, 'budget': lp.compute_spl_budget(90, 50, 2, 1, 3, 10, 80, 40, -3)})
        self.assertEqual(self.json_cli('budget')['budget'], lp.compute_spl_budget())
        text = self.run_cli('budget')[0]
        for part in ('Headroom margin: 11.5 dB', 'Clipping risk: no', 'not checked', 'Limiter threshold: -1 dBFS'):
            self.assertIn(part, text)
        self.assertIn('Clipping risk: YES', self.run_cli('budget', '--target-spl', 100)[0])

    def test_plan(self):
        for preset in lp.LISTENING_PRESETS:
            self.assertEqual(self.json_cli('plan', '--preset', preset),
                             {'ok': True, 'plan': lp.plan_safe_listening(preset)})
            self.assertIn('Safety audit: passed', self.run_cli('plan', '--preset', preset)[0])
        report = self.json_cli('plan', '--preset', 'late_night', '--listening-spl', 57, '--reference-spl', 78,
                               '--strength', .6, '--max-cut-db', -8, '--sensitivity', 91, '--amp-watts', 60,
                               '--distance-m', 4, '--speaker-count', 1, '--boundary-db', 6, '--crest-db', 16,
                               '--target-spl', 58, '--thermal-watts', 30, '--pre-attenuation-db', -2)
        self.assertEqual(report['plan'], lp.plan_safe_listening(
            'late_night', listening_spl_db=57, reference_spl_db=78, strength=.6, max_cut_db=-8, sensitivity_db_1w1m=91,
            amp_power_watts=60, distance_m=4, speaker_count=1, boundary_gain_db=6, crest_factor_db=16,
            target_avg_spl_db=58, thermal_power_limit_watts=30, pre_attenuation_db=-2))
        self.assertIn('custom', self.run_cli('plan')[0])

    def test_unsafe_plan_is_status_1(self):
        argv = ('plan', '--preset', 'workshop_moderate', '--target-spl', 105)
        report = self.json_cli(*argv, status=1)
        self.assertEqual((report['ok'], report['plan']['safety']['safe']), (False, False))
        text = self.run_cli(*argv, status=1)[0]
        self.assertIn('Safety audit: FAILED', text)
        self.assertIn('Advice: Clipping', text)

    def test_refused_values_are_status_2(self):
        for argv in (('contour', '--listening-spl', 20), ('contour', '--max-cut-db', 3),
                     ('contour', '--strength', 'nan'),
                     ('budget', '--amp-watts', 0), ('budget', '--distance-m', -1), ('budget', '--target-spl', 'inf'),
                     ('budget', '--pre-attenuation-db', 1), ('plan', '--reference-spl', 100),
                     ('plan', '--preset', 'late_night', '--crest-db', 40)):
            with self.subTest(argv):
                report = self.json_cli(*argv, status=2)
                self.assertEqual((report['ok'], report['error']['code']), (False, 'invalid_argument'))
                out, err = self.run_cli(*argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('must be a number', err)
        for argv in ((), ('apply',), ('contour', '--strength', 'x'), ('budget', '--speaker-count', 3),
                     ('budget', '--boundary-db', 4), ('plan', '--preset', 'party'), ('contour', '--amp-watts', 5)):
            self.assertTrue(self.run_cli(*argv, status=2)[1])

    def test_nothing_host_specific(self):
        self.assertIn('applies nothing', ' '.join(self.run_cli('--help')[0].split()))
        for argv in (('contour',), ('budget',), ('plan',)):
            for extra in ((), ('--json',)):
                self.assertIsNone(HOST_SPECIFIC.search(self.run_cli(*argv, *extra)[0]))


if __name__ == '__main__':
    unittest.main()
