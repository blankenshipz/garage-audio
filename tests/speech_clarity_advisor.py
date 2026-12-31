"""The speech clarity advisor: validation, room acoustics, STI proxy, levels, cut-only EQ, audit and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/speech_clarity_advisor.py.
"""
import ast
import cmath
import contextlib
import copy
import io
import itertools
import json
import math
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config
from garage_audio import speech_clarity_advisor as sc

MODULE = ROOT / 'garage_audio/speech_clarity_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', '', [2], {}, (1,), 1j, None, 10 ** 400, -10 ** 400)
NOT_NAMES = (0, 1, True, None, '', 'unknown', 'Podcast', [], ['pa'], {}, NAN, b'pa')

# Typed in here on their own.
SPEAKERS = {'bookshelf_wide': 2, 'in_ceiling': 3.5, 'coaxial_monitor': 5.5, 'horn_pa': 12}
NOISES = {'quiet_garage': 35, 'hvac_fan': 48, 'rain_metal_roof': 62, 'dust_collector': 72, 'shop_vac': 78,
          'air_compressor': 82}
MODES = ('podcast', 'sports', 'pa')
RT60S = (0.05, 0.2, 0.4, 0.6, 0.61, 0.8, 0.81, 1, 1.6, 2.5, 5, 20)

ROOM = {'volume_m3': 108, 'rt60_s': 0.5, 'distance_m': 2}
SIDES = {'length_m': 6, 'width_m': 6, 'height_m': 3}
ARGS = ('--volume', '108', '--rt60', '0.5', '--distance', '2')
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'verdict', 'sti',
               'iec_rating', 'sti_with_direct_sound', 'iec_rating_with_direct_sound', 'd50_pct', 'critical_distance_m',
               'drr_db', 'snr_db', 'speech_spl_dba', 'total_speech_spl_dba', 'reverberant_speech_spl_dba',
               'total_speech_source', 'required_spl_dba', 'required_level_1m_dba', 'inputs', 'eq',
               'checks', 'issues', 'recommendations', 'warnings', 'violations', 'safety_note'}


def audit(**changes):
    return sc.audit_speech_clarity(**{**ROOM, **changes})


def check(report, name):
    return next(item['status'] for item in report['checks'] if item['name'] == name)


def advice(report):
    return ' '.join(report['recommendations'])


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = sc.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def response_db(parameters, frequency, rate=48000):
    """The level of a biquad after the Audio EQ Cookbook, on its own."""
    w0, z = 2 * math.pi * parameters['freq'] / rate, cmath.exp(-2j * math.pi * frequency / rate)
    cos, alpha = math.cos(w0), math.sin(w0) / (2 * parameters['q'])
    amp = 10 ** (parameters.get('gain', 0) / 40)
    if parameters['type'] == 'Peaking':
        b = (1 + alpha * amp, -2 * cos, 1 - alpha * amp)
        a = (1 + alpha / amp, -2 * cos, 1 - alpha / amp)
    elif parameters['type'] == 'Highpass':
        b = ((1 + cos) / 2, -(1 + cos), (1 + cos) / 2)
        a = (1 + alpha, -2 * cos, 1 - alpha)
    else:
        root = 2 * math.sqrt(amp) * alpha
        b = (amp * (amp + 1 + (amp - 1) * cos + root), -2 * amp * (amp - 1 + (amp + 1) * cos),
             amp * (amp + 1 + (amp - 1) * cos - root))
        a = (amp + 1 - (amp - 1) * cos + root, 2 * (amp - 1 - (amp + 1) * cos), amp + 1 - (amp - 1) * cos - root)
    top, bottom = (c[0] + c[1] * z + c[2] * z * z for c in (b, a))
    return 20 * math.log10(max(abs(top / bottom), 1e-12))


class Case(unittest.TestCase):
    def refused(self, name, function, *args, **kwargs):
        """The call raises the ValueError of the module, and its message starts with the parameter."""
        with self.assertRaises(ValueError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, sc.SpeechClarityAdvisorError)
        self.assertTrue(str(caught.exception).startswith(name), str(caught.exception))
        return caught.exception

    def refuses_all(self, name, function, values):
        for value in values:
            with self.subTest(value=repr(value)[:40]):
                self.refused(name, function, value)

    def falling(self, values):
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual(len(set(values)), len(values))

    def rising(self, values):
        self.falling(values[::-1])


class VolumeTests(Case):
    def test_product(self):
        self.assertAlmostEqual(sc.room_volume(6, 5, 3), 90)

    def test_order_does_not_matter(self):
        self.assertAlmostEqual(sc.room_volume(6, 5, 3), sc.room_volume(3, 6, 5))

    def test_length_is_validated(self):
        self.refuses_all('length_m', lambda v: sc.room_volume(v, 5, 3), (*NOT_NUMBERS, 0, -1))

    def test_width_is_validated(self):
        self.refuses_all('width_m', lambda v: sc.room_volume(5, v, 3), (*NOT_NUMBERS, 0, -1))

    def test_height_is_validated(self):
        self.refuses_all('height_m', lambda v: sc.room_volume(5, 5, v), (*NOT_NUMBERS, 0, -1))

    def test_too_large_a_product(self):
        self.refused('volume_m3', sc.room_volume, 200, 200, 200)

    def test_too_small_a_product(self):
        self.refused('volume_m3', sc.room_volume, 0.5, 0.5, 0.5)


class PresetTests(Case):
    def test_speaker_values(self):
        self.assertEqual({name: sc.speaker_q(name) for name in SPEAKERS}, SPEAKERS)

    def test_speaker_names(self):
        self.assertEqual(set(sc.SPEAKER_PRESETS), set(SPEAKERS))

    def test_unknown_speaker(self):
        self.refuses_all('speaker', sc.speaker_q, NOT_NAMES)

    def test_speaker_error_lists_the_names(self):
        self.assertIn('horn_pa', str(self.refused('speaker', sc.speaker_q, 'x')))

    def test_noise_values(self):
        self.assertEqual({name: sc.noise_level(name) for name in NOISES}, NOISES)

    def test_noise_names(self):
        self.assertEqual(set(sc.NOISE_PRESETS), set(NOISES))

    def test_unknown_noise(self):
        self.refuses_all('noise', sc.noise_level, NOT_NAMES)

    def test_noise_error_lists_the_names(self):
        self.assertIn('shop_vac', str(self.refused('noise', sc.noise_level, 'x')))

    def test_list_presets(self):
        presets = sc.list_presets()
        self.assertEqual((presets['speakers'], presets['noises'], tuple(presets['modes'])), (SPEAKERS, NOISES, MODES))

    def test_list_presets_is_a_copy(self):
        sc.list_presets()['speakers']['horn_pa'] = 99
        self.assertEqual(sc.speaker_q('horn_pa'), 12)

    def test_presets_are_inside_the_limits(self):
        for name, values in (('q', SPEAKERS), ('ambient_dba', NOISES)):
            low, high, _ = sc.LIMITS[name]
            self.assertTrue(all(low <= value <= high for value in values.values()))

    def test_presets_are_in_the_docstring(self):
        for name in (*SPEAKERS, *NOISES, *MODES):
            self.assertIn(f'``{name}``', sc.__doc__)


class CriticalDistanceTests(Case):
    def test_known_value(self):
        self.assertAlmostEqual(sc.critical_distance(100, 1, 1), 0.57)

    def test_with_directivity(self):
        self.assertAlmostEqual(sc.critical_distance(100, 1, 4), 1.14)

    def test_factor_follows_from_sabine(self):
        self.assertAlmostEqual(sc.CRITICAL_DISTANCE_FACTOR, math.sqrt(24 * math.log(10) / (16 * math.pi * 343)), 3)

    def test_rises_with_q(self):
        self.rising([sc.critical_distance(100, 1, q) for q in (0.1, 1, 2, 5.5, 12, 100)])

    def test_rises_with_volume(self):
        self.rising([sc.critical_distance(v, 1, 2) for v in (1, 50, 100, 1000, 100000)])

    def test_falls_with_rt60(self):
        self.falling([sc.critical_distance(100, t, 2) for t in RT60S])

    def test_four_times_q_doubles(self):
        self.assertAlmostEqual(sc.critical_distance(80, .7, 8), 2 * sc.critical_distance(80, .7, 2))

    def test_volume_is_validated(self):
        self.refuses_all('volume_m3', lambda v: sc.critical_distance(v, 1, 2), (*NOT_NUMBERS, 0, -5, 1e6))

    def test_rt60_is_validated(self):
        self.refuses_all('rt60_s', lambda v: sc.critical_distance(100, v, 2), (*NOT_NUMBERS, 0, -1, 21))

    def test_q_is_validated(self):
        self.refuses_all('q', lambda v: sc.critical_distance(100, 1, v), (*NOT_NUMBERS, 0, -2, 101))


class DrrTests(Case):
    def test_zero_at_the_critical_distance(self):
        self.assertEqual(sc.direct_to_reverberant_ratio(1.5, 1.5), 0)

    def test_doubled_distance(self):
        self.assertAlmostEqual(sc.direct_to_reverberant_ratio(1, 2), -6.0206, 4)

    def test_halved_distance(self):
        self.assertAlmostEqual(sc.direct_to_reverberant_ratio(1, .5), 6.0206, 4)

    def test_matches_the_energy_form(self):
        self.assertAlmostEqual(sc.direct_to_reverberant_ratio(1.3, 4), 10 * math.log10((1.3 / 4) ** 2))

    def test_falls_with_distance(self):
        self.falling([sc.direct_to_reverberant_ratio(1, d) for d in (.1, .5, 1, 3, 10, 200)])

    def test_ten_times_q_is_10_db(self):
        low, high = (sc.direct_to_reverberant_ratio(sc.critical_distance(100, 1, q), 3) for q in (1, 10))
        self.assertAlmostEqual(high - low, 10)

    def test_distance_is_validated(self):
        self.refuses_all('distance_m', lambda v: sc.direct_to_reverberant_ratio(1, v), (*NOT_NUMBERS, 0, -1))

    def test_critical_distance_is_validated(self):
        self.refuses_all('critical_distance_m', lambda v: sc.direct_to_reverberant_ratio(v, 1), (*NOT_NUMBERS, 0, -1))

    def test_the_extremes_fit_the_next_step(self):
        for volume, rt60, q, distance in itertools.product((1, 100000), (.05, 20), (.1, 100), (.1, 200)):
            drr = sc.direct_to_reverberant_ratio(sc.critical_distance(volume, rt60, q), distance)
            self.assertTrue(0 <= sc.compute_d50(rt60, drr) <= 100)
            self.assertTrue(0 <= sc.compute_sti(rt60, 20, drr) <= 1)


class ModulationTests(Case):
    def test_matches_the_formula(self):
        for f, t, snr in itertools.product((.63, 2, 12.5), (.3, 1, 3), (-10, 0, 20)):
            expected = 1 / math.sqrt(1 + (2 * math.pi * f * t / 13.8) ** 2) / (1 + 10 ** (-snr / 10))
            self.assertAlmostEqual(sc.modulation_transfer(f, t, snr), expected)

    def test_zero_snr_halves(self):
        self.assertAlmostEqual(sc.modulation_transfer(1, 1, 0) * 2, sc.modulation_transfer(1, 1, 100))

    def test_falls_with_frequency(self):
        self.falling([sc.modulation_transfer(f, 1, 20) for f in sc.MODULATION_HZ])

    def test_no_direct_sound_is_the_plain_formula(self):
        self.assertAlmostEqual(sc.modulation_transfer(4, 1.2, 10, -200), sc.modulation_transfer(4, 1.2, 10))

    def test_only_direct_sound_leaves_the_noise(self):
        self.assertAlmostEqual(sc.modulation_transfer(4, 1.2, 10, 200), 1 / 1.1)

    def test_direct_sound_never_hurts(self):
        for t, drr in itertools.product(RT60S, (-30, -5, 0, 5, 30)):
            self.assertGreaterEqual(sc.modulation_transfer(4, t, 10, drr) + 1e-12, sc.modulation_transfer(4, t, 10))

    def test_the_frequencies(self):
        self.assertEqual((len(sc.MODULATION_HZ), sc.MODULATION_HZ[0], sc.MODULATION_HZ[-1]), (14, .63, 12.5))

    def test_frequency_is_validated(self):
        self.refuses_all('modulation_hz', lambda v: sc.modulation_transfer(v, 1, 10), (*NOT_NUMBERS, 0, -1))


class StiTests(Case):
    def test_known_value(self):
        def term(f):
            m = 1 / math.sqrt(1 + (2 * math.pi * f / 13.8) ** 2) / (1 + 10 ** -1)
            return max(-15, min(15, 10 * math.log10(m / (1 - m))))
        expected = (sum(map(term, sc.MODULATION_HZ)) / 14 + 15) / 30
        self.assertAlmostEqual(sc.compute_sti(1, 10), expected)

    def test_noise_alone(self):
        self.assertAlmostEqual(sc.compute_sti(.05, 0), .5, 2)

    def test_very_noisy_is_zero(self):
        self.assertEqual(sc.compute_sti(.5, -60), 0)

    def test_very_dry_and_quiet_is_nearly_one(self):
        self.assertGreater(sc.compute_sti(.05, 100), .98)

    def test_only_direct_sound_is_one(self):
        self.assertEqual(sc.compute_sti(5, 100, 200), 1)

    def test_always_inside_0_to_1(self):
        for t, snr, drr in itertools.product(RT60S, (-60, -15, 0, 15, 100), (None, -200, 0, 200)):
            self.assertTrue(0 <= sc.compute_sti(t, snr, drr) <= 1)

    def test_falls_with_rt60(self):
        self.falling([sc.compute_sti(t, 20) for t in RT60S])

    def test_falls_with_rt60_with_direct_sound(self):
        self.falling([sc.compute_sti(t, 20, 0) for t in RT60S])

    def test_rises_with_snr(self):
        self.rising([sc.compute_sti(.6, snr) for snr in (-10, -5, 0, 5, 10, 15, 30)])

    def test_rises_with_drr(self):
        self.rising([sc.compute_sti(1.5, 20, drr) for drr in (-20, -10, 0, 5)])

    def test_equal_bands_are_one_number(self):
        self.assertAlmostEqual(sc.compute_sti(.8, dict.fromkeys(sc.BAND_WEIGHTS, 7)), sc.compute_sti(.8, 7))

    def test_one_band_is_one_number(self):
        self.assertAlmostEqual(sc.compute_sti(.8, {2000: 7}), sc.compute_sti(.8, 7))

    def test_band_names_can_be_texts(self):
        self.assertEqual(sc.compute_sti(.8, {'500': 3, '2000': 9}), sc.compute_sti(.8, {500: 3, 2000: 9}))

    def test_bands_are_weighted(self):
        low, high = sc.compute_sti(.8, 0), sc.compute_sti(.8, 20)
        self.assertAlmostEqual(sc.compute_sti(.8, {500: 0, 2000: 20}), (.11 * low + .19 * high) / .30)

    def test_weights_add_up(self):
        self.assertAlmostEqual(sum(sc.BAND_WEIGHTS.values()), 1)

    def test_a_noisier_band_lowers_it(self):
        bands = dict.fromkeys(sc.BAND_WEIGHTS, 10)
        for band in bands:
            self.assertLess(sc.compute_sti(.8, {**bands, band: 0}), sc.compute_sti(.8, bands))

    def test_bands_are_not_changed(self):
        bands = {'500': 3, 2000: 9}
        sc.compute_sti(.8, bands)
        self.assertEqual(bands, {'500': 3, 2000: 9})

    def test_rt60_is_validated(self):
        self.refuses_all('rt60_s', lambda v: sc.compute_sti(v, 10), (*NOT_NUMBERS, 0, -1))

    def test_snr_is_validated(self):
        self.refuses_all('snr_db', lambda v: sc.compute_sti(1, v), (*NOT_NUMBERS, -61, 101))

    def test_drr_is_validated(self):
        self.refuses_all('drr_db', lambda v: sc.compute_sti(1, 10, v),
                         [v for v in NOT_NUMBERS if v is not None] + [201])

    def test_band_values_are_validated(self):
        self.refuses_all('snr_db[500]', lambda v: sc.compute_sti(1, {500: v}), NOT_NUMBERS)

    def test_unknown_bands(self):
        self.refuses_all('snr_db', lambda key: sc.compute_sti(1, {key: 5}), (0, 501, 500.0, True, None, '', 'x', (1,)))

    def test_a_band_given_twice(self):
        self.refused('snr_db', sc.compute_sti, 1, {500: 1, '500': 2})


class RatingTests(Case):
    def edge(self, boundary, below, at):
        self.assertEqual(sc.rate_sti(math.nextafter(boundary, 0)), below)
        self.assertEqual(sc.rate_sti(boundary), at)

    def test_zero(self):
        self.assertEqual(sc.rate_sti(0), 'bad')

    def test_030(self):
        self.edge(.30, 'bad', 'poor')

    def test_045(self):
        self.edge(.45, 'poor', 'fair')

    def test_060(self):
        self.edge(.60, 'fair', 'good')

    def test_075(self):
        self.edge(.75, 'good', 'excellent')

    def test_one(self):
        self.assertEqual(sc.rate_sti(1), 'excellent')

    def test_middles(self):
        self.assertEqual([sc.rate_sti(v) for v in (.1, .4, .5, .7, .9)], ['bad', 'poor', 'fair', 'good', 'excellent'])

    def test_validated(self):
        self.refuses_all('sti', sc.rate_sti, (*NOT_NUMBERS, -.01, 1.01))


class D50Tests(Case):
    def test_only_reverberation(self):
        self.assertAlmostEqual(sc.compute_d50(1, -200), 100 * (1 - math.exp(-.69)))

    def test_only_direct_sound(self):
        self.assertAlmostEqual(sc.compute_d50(5, 200), 100)

    def test_at_the_critical_distance(self):
        self.assertAlmostEqual(sc.compute_d50(1, 0), 100 * (2 - math.exp(-.69)) / 2)

    def test_falls_with_rt60(self):
        self.falling([sc.compute_d50(t, -5) for t in RT60S])

    def test_rises_with_drr(self):
        self.rising([sc.compute_d50(1, drr) for drr in (-20, -10, 0, 10, 20)])

    def test_always_a_percentage(self):
        for t, drr in itertools.product(RT60S, (-200, -10, 0, 10, 200)):
            self.assertTrue(0 <= sc.compute_d50(t, drr) <= 100)

    def test_rt60_is_validated(self):
        self.refuses_all('rt60_s', lambda v: sc.compute_d50(v, 0), (*NOT_NUMBERS, 0, -1))

    def test_drr_is_validated(self):
        self.refuses_all('drr_db', lambda v: sc.compute_d50(1, v), NOT_NUMBERS)


class LevelTests(Case):
    def test_default_target_is_15(self):
        self.assertEqual(sc.plan_speech_level(48)['required_spl_dba'], 63)

    def test_target_of_10(self):
        self.assertEqual(sc.plan_speech_level(48, 10)['required_spl_dba'], 58)

    def test_level_at_1m(self):
        self.assertAlmostEqual(sc.plan_speech_level(50, 15, 2)['required_level_1m_dba'], 71.0206, 4)

    def test_closer_than_1m(self):
        self.assertLess(sc.plan_speech_level(50, 15, .5)['required_level_1m_dba'], 65)

    def test_exactly_85_passes(self):
        plan = sc.plan_speech_level(70)
        self.assertEqual((plan['status'], plan['exceeds_fatigue_limit'], plan['recommendations']), ('pass', False, []))

    def test_just_above_85_warns(self):
        plan = sc.plan_speech_level(70.1)
        self.assertEqual((plan['status'], plan['exceeds_fatigue_limit']), ('warn', True))

    def test_a_rounding_error_does_not_warn(self):
        self.assertEqual(sc.plan_speech_level(70.1, 14.9)['status'], 'pass')

    def test_which_noises_are_too_loud(self):
        loud = [name for name in NOISES if sc.plan_speech_level(sc.noise_level(name))['exceeds_fatigue_limit']]
        self.assertEqual(loud, ['dust_collector', 'shop_vac', 'air_compressor'])

    def test_advice_when_too_loud(self):
        text = ' '.join(sc.plan_speech_level(82)['recommendations'])
        for part in ('Do not turn up', 'Reduce the noise', '70.0 dBA', 'closer', 'directional', 'hearing protection'):
            self.assertIn(part, text)

    def test_rises_with_noise(self):
        self.rising([sc.plan_speech_level(v)['required_spl_dba'] for v in NOISES.values()])

    def test_silence_is_allowed(self):
        self.assertEqual(sc.plan_speech_level(0)['required_spl_dba'], 15)

    def test_ambient_is_validated(self):
        self.refuses_all('ambient_dba', sc.plan_speech_level, (*NOT_NUMBERS, -1, 141))

    def test_target_is_validated(self):
        self.refuses_all('target_snr_db', lambda v: sc.plan_speech_level(50, v), (*NOT_NUMBERS, -1, 31))

    def test_distance_is_validated(self):
        self.refuses_all('distance_m', lambda v: sc.plan_speech_level(50, 15, v), (*NOT_NUMBERS, 0, -1))


class EqTests(Case):
    def eqs(self):
        for t, mode, harsh in itertools.product(RT60S, MODES, (False, True)):
            yield sc.recommend_speech_eq(t, mode, harsh)

    def parameters(self, *args, name):
        return sc.recommend_speech_eq(*args)['filters'][name]['parameters']

    def test_a_dry_room_gets_only_the_highpass(self):
        self.assertEqual(sc.recommend_speech_eq(.4)['names'], ['speech_highpass'])

    def test_highpass_by_mode(self):
        self.assertEqual([self.parameters(.4, mode, name='speech_highpass')['freq'] for mode in MODES], [80, 100, 120])

    def test_highpass_in_a_boomy_room(self):
        self.assertEqual([self.parameters(2, mode, name='speech_highpass')['freq'] for mode in MODES], [100, 120, 120])

    def test_highpass_is_80_to_120(self):
        for eq in self.eqs():
            self.assertTrue(80 <= eq['filters']['speech_highpass']['parameters']['freq'] <= 120)

    def test_highpass_has_no_gain(self):
        for eq in self.eqs():
            self.assertNotIn('gain', eq['filters']['speech_highpass']['parameters'])

    def test_mud_cut_starts_above_06(self):
        self.assertNotIn('speech_mud_cut', sc.recommend_speech_eq(.6)['filters'])
        self.assertIn('speech_mud_cut', sc.recommend_speech_eq(.61)['filters'])

    def test_mud_cut_value(self):
        self.assertAlmostEqual(self.parameters(1, name='speech_mud_cut')['gain'], -2.2)

    def test_mud_cut_is_gentle(self):
        for eq in self.eqs():
            if 'speech_mud_cut' in eq['filters']:
                parameters = eq['filters']['speech_mud_cut']['parameters']
                self.assertTrue(-4 <= parameters['gain'] <= -1)
                self.assertTrue(200 <= parameters['freq'] <= 350)

    def test_mud_cut_deepens(self):
        self.falling([self.parameters(t, name='speech_mud_cut')['gain'] for t in (.7, 1, 1.4, 1.6)])

    def test_shelf_only_when_asked(self):
        self.assertNotIn('speech_harshness_cut', sc.recommend_speech_eq(1)['filters'])
        self.assertIn('speech_harshness_cut', sc.recommend_speech_eq(1, 'pa', True)['filters'])

    def test_shelf_values(self):
        parameters = self.parameters(1, 'pa', True, name='speech_harshness_cut')
        self.assertEqual((parameters['type'], parameters['gain']), ('Highshelf', -3))
        self.assertGreater(parameters['freq'], 8000)

    def test_every_gain_is_a_cut(self):
        for eq in self.eqs():
            for entry in eq['filters'].values():
                self.assertLessEqual(entry['parameters'].get('gain', 0), 0)

    def test_no_filter_rises_above_0_db(self):
        frequencies = [20 * 1000 ** (i / 60) for i in range(61)]
        for eq in self.eqs():
            for name, entry in eq['filters'].items():
                peak = max(response_db(entry['parameters'], f) for f in frequencies)
                self.assertLessEqual(peak, 1e-6, name)

    def test_the_test_response_can_see_a_boost(self):
        self.assertAlmostEqual(response_db({'type': 'Peaking', 'freq': 1000, 'q': 1, 'gain': 6}, 1000), 6)
        self.assertGreater(response_db({'type': 'Highpass', 'freq': 100, 'q': 2}, 110), 1)

    def test_camilladsp_form(self):
        for eq in self.eqs():
            for entry in eq['filters'].values():
                self.assertEqual((set(entry), entry['type']), ({'type', 'parameters'}, 'Biquad'))

    def test_names_are_the_filters(self):
        for eq in self.eqs():
            self.assertEqual(eq['names'], list(eq['filters']))
            self.assertEqual(eq['names'], list(eq['reasons']))

    def test_correction_is_accepted_by_the_repository(self):
        for eq in self.eqs():
            audio_config._check_filters(eq['correction'], False)

    def test_correction_leaves_out_the_highpass(self):
        self.assertEqual([item['type'] for item in sc.recommend_speech_eq(1, 'pa', True)['correction']],
                         ['Peaking', 'Highshelf'])

    def test_says_that_it_only_cuts(self):
        eq = sc.recommend_speech_eq(1)
        self.assertEqual((eq['cut_only'], eq['max_gain_db']), (True, 0))

    def test_rt60_is_validated(self):
        self.refuses_all('rt60_s', sc.recommend_speech_eq, (*NOT_NUMBERS, 0, -1))

    def test_mode_is_validated(self):
        self.refuses_all('mode', lambda v: sc.recommend_speech_eq(1, v), NOT_NAMES)

    def test_harsh_highs_is_validated(self):
        self.refuses_all('harsh_highs', lambda v: sc.recommend_speech_eq(1, 'pa', v), (0, 1, None, 'true', [], NAN))


class CutOnlyTests(Case):
    PEAK = {'type': 'Peaking', 'freq': 250, 'q': 1, 'gain': -3}
    SHELF = {'type': 'Highshelf', 'freq': 10000, 'q': .7071, 'gain': -3}
    HIGHPASS = {'type': 'Highpass', 'freq': 100, 'q': .7}

    def check(self, base, **changes):
        return sc.assert_cut_only({'f': {'type': 'Biquad', 'parameters': {**base, **changes}}})

    def unsafe(self, base, field, *values):
        for value in values:
            with self.subTest(field=field, value=repr(value)[:40]):
                error = self.refused(f'filters.f.{field}', self.check, base, **{field: value})
                self.assertEqual(error.code, 'unsafe_filter')

    def test_good_filters_are_returned(self):
        filters = {name: {'type': 'Biquad', 'parameters': item}
                   for name, item in (('a', self.PEAK), ('b', self.SHELF), ('c', self.HIGHPASS))}
        self.assertIs(sc.assert_cut_only(filters), filters)

    def test_empty_is_fine(self):
        self.assertEqual(sc.assert_cut_only({}), {})

    def test_zero_gain_is_fine(self):
        self.check(self.PEAK, gain=0)

    def test_the_deepest_cut_is_fine(self):
        self.check(self.PEAK, gain=-12)

    def test_a_peaking_boost(self):
        self.unsafe(self.PEAK, 'gain', math.nextafter(0, 1), .1, 3, 12)

    def test_a_shelf_boost(self):
        self.unsafe(self.SHELF, 'gain', .001, 6)

    def test_too_deep_a_cut(self):
        self.unsafe(self.PEAK, 'gain', -12.01, -INF)

    def test_gains_that_are_no_numbers(self):
        self.unsafe(self.PEAK, 'gain', NAN, INF, True, False, None, '-3')

    def test_peaking_frequency(self):
        self.unsafe(self.PEAK, 'freq', 19, 1001, NAN)

    def test_peaking_q(self):
        self.unsafe(self.PEAK, 'q', .4, 11, 0)

    def test_shelf_frequency(self):
        self.unsafe(self.SHELF, 'freq', 999, 16001)

    def test_a_resonant_shelf(self):
        self.unsafe(self.SHELF, 'q', .71, 2)

    def test_highpass_frequency(self):
        self.unsafe(self.HIGHPASS, 'freq', 19, 121)

    def test_a_resonant_highpass(self):
        self.unsafe(self.HIGHPASS, 'q', .7072, 5)

    def test_a_highpass_with_a_gain(self):
        self.refused('filters.f', self.check, self.HIGHPASS, gain=-1)

    def test_a_peaking_without_a_gain(self):
        self.refused('filters.f', sc.assert_cut_only,
                     {'f': {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 250, 'q': 1}}})

    def test_an_unknown_field(self):
        self.refused('filters.f', self.check, self.PEAK, slope=6)

    def test_other_filters(self):
        self.refuses_all('filters.f', lambda v: sc.assert_cut_only({'f': v}), (
            None, 1, [], {}, {'type': 'Gain', 'parameters': {'gain': -3}}, {'type': 'Biquad'},
            {'type': 'Biquad', 'parameters': None}, {'type': 'Biquad', 'parameters': {'type': 'Lowshelf'}},
            {'type': 'Biquad', 'parameters': {'type': []}}))

    def test_no_dict(self):
        self.refuses_all('filters', sc.assert_cut_only, (None, [], 1, 'x'))

    def test_bounds_are_those_of_the_repository(self):
        eq, shelf = audio_config.EQ_LIMITS, audio_config.SHELF_LIMITS
        self.assertEqual(sc.EQ_GAIN_DB, eq['gain'])
        self.assertEqual(sc.EQ_GAIN_DB, shelf['gain'])
        self.assertEqual((sc.PEAKING_HZ, sc.PEAKING_Q), (eq['freq'], eq['q']))
        self.assertEqual((sc.HIGHSHELF_HZ, sc.HIGHSHELF_Q), (shelf['high_freq'], shelf['q']))
        self.assertEqual(sc.HIGHPASS_HZ, audio_config.PROTECTION_LIMITS['mains_highpass_hz'])

    def test_a_boost_in_the_module_is_caught(self):
        old, sc.SHELF_GAIN_DB = sc.SHELF_GAIN_DB, 3.0
        try:
            self.refused('filters.speech_harshness_cut.gain', sc.recommend_speech_eq, 1, 'pa', True)
        finally:
            sc.SHELF_GAIN_DB = old


class AuditInputTests(Case):
    def field(self, name, values, **rest):
        for value in values:
            if value is not None:           # None is a value that is not given
                with self.subTest(value=repr(value)[:40]):
                    self.refused(name, audit, **{**rest, name: value})

    def test_volume(self):
        self.field('volume_m3', (*NOT_NUMBERS, 0, -1))

    def test_sides(self):
        for name in SIDES:
            for value in (NAN, INF, True, 0, -1, '3'):
                self.refused(name, audit, volume_m3=None, **{**SIDES, name: value})

    def test_rt60(self):
        self.field('rt60_s', (*NOT_NUMBERS, 0, -1))

    def test_distance(self):
        self.field('distance_m', (*NOT_NUMBERS, 0, -1))

    def test_q(self):
        self.field('q', (*NOT_NUMBERS, 0, -1))

    def test_ambient(self):
        self.field('ambient_dba', (*NOT_NUMBERS, -1))

    def test_target_snr(self):
        self.field('target_snr_db', (*NOT_NUMBERS, -1))

    def test_target_snr_cannot_be_none(self):
        self.refused('target_snr_db', audit, target_snr_db=None)

    def test_speech_level_1m(self):
        self.field('speech_level_1m_dba', (*NOT_NUMBERS, -1))

    def test_speech_spl(self):
        self.field('speech_spl_dba', (*NOT_NUMBERS, -1))

    def test_snr(self):
        self.field('snr_db', (*NOT_NUMBERS, {500: NAN}, {5: 1}))

    def test_speaker(self):
        self.field('speaker', NOT_NAMES)

    def test_noise(self):
        self.field('noise', NOT_NAMES)

    def test_mode(self):
        self.field('mode', NOT_NAMES)

    def test_harsh_highs(self):
        self.field('harsh_highs', (0, 1, 'yes', []))

    def test_rt60_is_required(self):
        self.assertEqual(self.refused('rt60_s', audit, rt60_s=None).code, 'missing_field')

    def test_distance_is_required(self):
        self.assertEqual(self.refused('distance_m', audit, distance_m=None).code, 'missing_field')

    def test_a_room_is_required(self):
        self.assertEqual(self.refused('volume_m3', audit, volume_m3=None).code, 'missing_field')

    def test_every_side_is_required(self):
        for name in SIDES:
            self.refused(name, audit, volume_m3=None, **{**SIDES, name: None})

    def test_volume_and_sides(self):
        self.assertEqual(self.refused('volume_m3', audit, length_m=3).code, 'conflict')

    def test_speaker_and_q(self):
        self.assertEqual(self.refused('q', audit, speaker='horn_pa', q=3).code, 'conflict')

    def test_noise_and_ambient(self):
        self.assertEqual(self.refused('ambient_dba', audit, noise='shop_vac', ambient_dba=3).code, 'conflict')

    def test_two_speech_levels(self):
        for one, two in itertools.combinations(('speech_level_1m_dba', 'speech_spl_dba', 'snr_db'), 2):
            self.assertEqual(self.refused(two, audit, **{one: 60, two: 60}).code, 'conflict')

    def test_positional_arguments_are_refused(self):
        with self.assertRaises(TypeError):
            sc.audit_speech_clarity(100)

    def test_error_payload(self):
        error = self.refused('q', audit, q=0)
        self.assertEqual(sc.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})


class AuditTests(Case):
    def test_keys(self):
        self.assertEqual(set(audit()), REPORT_KEYS)

    def test_a_good_room_passes(self):
        report = audit()
        self.assertEqual((report['status'], report['ok'], report['issues']), ('pass', True, []))
        self.assertEqual(report['recommendations'], [])

    def test_nothing_is_applied(self):
        self.assertEqual((audit()['applied'], audit()['live_sound_changed']), (False, False))

    def test_defaults(self):
        inputs = audit()['inputs']
        self.assertEqual((inputs['speaker'], inputs['noise'], inputs['target_snr_db'], inputs['mode']),
                         ('bookshelf_wide', 'quiet_garage', 15, 'podcast'))

    def test_sides_equal_the_volume(self):
        sides = audit(volume_m3=None, **SIDES)
        self.assertEqual({k: v for k, v in sides.items() if k != 'checks'},
                         {k: v for k, v in audit().items() if k != 'checks'})

    def test_preset_equals_its_values(self):
        one, two = audit(speaker='horn_pa', noise='hvac_fan'), audit(q=12, ambient_dba=48)
        self.assertEqual((two['inputs'].pop('speaker'), two['inputs'].pop('noise')), (None, None))
        del one['inputs']['speaker'], one['inputs']['noise']
        self.assertEqual(one, two)

    def test_values_match_the_functions(self):
        report = audit(q=4, rt60_s=1)
        critical = sc.critical_distance(108, 1, 4)
        drr = sc.direct_to_reverberant_ratio(critical, 2)
        self.assertAlmostEqual(report['critical_distance_m'], critical, 5)
        self.assertAlmostEqual(report['drr_db'], drr, 5)
        self.assertAlmostEqual(report['d50_pct'], sc.compute_d50(1, drr), 5)
        self.assertAlmostEqual(report['sti'], sc.compute_sti(1, report['snr_db']), 5)
        self.assertAlmostEqual(report['sti_with_direct_sound'], sc.compute_sti(1, report['snr_db'], drr), 5)
        self.assertEqual(report['iec_rating'], sc.rate_sti(report['sti']))
        self.assertEqual(report['eq'], sc.recommend_speech_eq(1))

    def test_level_drops_with_distance(self):
        self.assertAlmostEqual(audit()['speech_spl_dba'], 75 - 6.0206, 4)

    def test_snr_from_the_level_at_the_listener(self):
        self.assertEqual(audit(speech_spl_dba=60, noise='hvac_fan')['snr_db'], 12)

    def test_snr_given(self):
        report = audit(snr_db=20)
        self.assertEqual((report['snr_db'], report['speech_spl_dba']), (20, 55))

    def test_snr_bands(self):
        report = audit(snr_db={500: 0, 2000: 20})
        self.assertAlmostEqual(report['snr_db'], .19 * 20 / .3, 5)
        self.assertAlmostEqual(report['sti'], sc.compute_sti(.5, {500: 0, 2000: 20}), 5)

    def test_longer_rt60_lowers_the_sti(self):
        self.falling([audit(rt60_s=t)['sti'] for t in RT60S])

    def test_longer_rt60_lowers_the_d50(self):
        self.falling([audit(rt60_s=t)['d50_pct'] for t in RT60S])

    def test_distance_lowers_the_sti(self):
        for name in ('sti', 'sti_with_direct_sound', 'd50_pct', 'drr_db', 'snr_db'):
            self.falling([audit(distance_m=d, noise='hvac_fan')[name] for d in (.5, 1, 2, 4, 8)])

    def test_noise_lowers_the_sti(self):
        self.falling([audit(ambient_dba=level)['sti'] for level in (35, 48, 55, 62, 68, 72)])

    def test_noise_presets_never_raise_the_sti(self):
        values = [audit(noise=name)['sti'] for name in NOISES]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_louder_speech_raises_the_sti(self):
        self.rising([audit(speech_level_1m_dba=v, noise='hvac_fan')['sti'] for v in (50, 60, 70, 80)])

    def test_q_raises_the_critical_distance(self):
        for name in ('critical_distance_m', 'drr_db', 'd50_pct', 'sti_with_direct_sound'):
            self.rising([audit(speaker=speaker, rt60_s=1.2)[name] for speaker in SPEAKERS])

    def test_q_never_lowers_the_sti(self):
        self.assertEqual(len({audit(speaker=speaker)['sti'] for speaker in SPEAKERS}), 1)

    def test_fair_warns(self):
        report = audit(rt60_s=1)
        self.assertEqual((report['iec_rating'], report['status'], report['ok']), ('fair', 'warn', True))

    def test_poor_warns(self):
        report = audit(rt60_s=2)
        self.assertEqual((report['iec_rating'], check(report, 'intelligibility')), ('poor', 'warn'))

    def test_bad_fails(self):
        report = audit(rt60_s=6)
        self.assertEqual((report['iec_rating'], report['status'], report['ok']), ('bad', 'fail', False))

    def test_speech_below_the_noise_fails(self):
        self.assertEqual(check(audit(snr_db=-.1), 'signal_to_noise'), 'fail')

    def test_speech_as_loud_as_the_noise_warns(self):
        self.assertEqual(check(audit(snr_db=0), 'signal_to_noise'), 'warn')

    def test_the_target_exactly_passes(self):
        self.assertEqual(check(audit(snr_db=15), 'signal_to_noise'), 'pass')

    def test_just_below_the_target_warns(self):
        self.assertEqual(check(audit(snr_db=14.9), 'signal_to_noise'), 'warn')

    def test_loud_noise_warns_about_the_level(self):
        for name in ('dust_collector', 'shop_vac', 'air_compressor'):
            report = audit(noise=name)
            self.assertEqual(check(report, 'playback_level'), 'warn')
            self.assertIn('Reduce the noise at its source', advice(report))

    def test_never_turn_up_above_the_limit(self):
        for name, snr in itertools.product(NOISES, (-10, 0, 10)):
            report = audit(noise=name, snr_db=snr)
            if report['required_spl_dba'] > 85:
                self.assertNotIn('Raise the speech', advice(report))
            else:
                self.assertIn('Raise the speech', advice(report))

    def test_a_dry_room_with_loud_noise_never_says_raise(self):
        # A low target keeps the required level below 85 dBA, but a clear voice would still need more than that.
        for ambient, target in itertools.product((70.1, 72, 78, 82, 95), (0, 10, 15)):
            report = audit(ambient_dba=ambient, snr_db=-5, target_snr_db=target)
            self.assertIn('Reduce the noise at its source', report['issues'][0]['recommendation'])
            self.assertNotIn('raise the level', advice(report))

    def test_a_dry_room_with_little_noise_says_raise(self):
        for ambient in (35, 69.9):
            self.assertIn('raise the level of the speech', advice(audit(ambient_dba=ambient, snr_db=-5)))

    def test_speech_that_is_already_too_loud(self):
        report = audit(speech_spl_dba=94.9)
        self.assertEqual(check(report, 'playback_level'), 'warn')
        self.assertIn('Turn down', advice(report))

    def test_too_loud_near_the_speaker(self):
        report = audit(noise='rain_metal_roof', distance_m=5)
        self.assertGreater(report['required_level_1m_dba'], 85)
        self.assertIn('anyone near the speaker', advice(report))

    def test_low_d50_warns(self):
        report = audit(rt60_s=3, distance_m=5)
        self.assertLess(report['d50_pct'], 50)
        self.assertEqual(check(report, 'early_energy'), 'warn')

    def test_absorption_advice(self):
        self.assertIn(f'about {math.ceil(.161 * 108 * (1 / .6 - 1 / 1.2))} m^2', advice(audit(rt60_s=1.2)))

    def test_no_absorption_advice_in_a_dry_room(self):
        self.assertNotIn('absorption', advice(audit(noise='shop_vac')))

    def test_closer_advice(self):
        self.assertIn('outside the critical distance', advice(audit(rt60_s=1.5)))

    def test_no_closer_advice_inside_the_critical_distance(self):
        self.assertNotIn('outside the critical distance', advice(audit(rt60_s=1.5, distance_m=.3)))

    def test_directional_advice_not_for_a_horn(self):
        self.assertIn('such as a horn', advice(audit(rt60_s=1.5)))
        self.assertNotIn('such as a horn', advice(audit(rt60_s=1.5, speaker='horn_pa', distance_m=5)))

    def test_low_target_is_advised_against(self):
        self.assertIn('A target SNR of 5 dB is low', advice(audit(target_snr_db=5)))
        self.assertNotIn('A target SNR', advice(audit(target_snr_db=10)))

    def test_listener_outside_the_room(self):
        report = audit(volume_m3=None, **SIDES, distance_m=9.1)
        self.assertEqual(check(report, 'geometry'), 'warn')

    def test_listener_in_the_corner(self):
        self.assertEqual(check(audit(volume_m3=None, **SIDES, distance_m=9), 'geometry'), 'pass')

    def test_failures_come_first_in_the_advice(self):
        report = audit(rt60_s=.5, noise='air_compressor', distance_m=6)
        first = next(item for item in report['issues'] if item['severity'] == 'fail')
        self.assertEqual(report['recommendations'][0], first['recommendation'])

    def test_issues_have_advice(self):
        for t, noise in itertools.product((.5, 1, 6), NOISES):
            for issue in audit(rt60_s=t, noise=noise)['issues']:
                self.assertTrue(issue['recommendation'], issue)

    def test_advice_is_not_repeated(self):
        for t, noise in itertools.product((.5, 1, 6), NOISES):
            found = audit(rt60_s=t, noise=noise)['recommendations']
            self.assertEqual(len(found), len(set(found)))

    def test_status_follows_the_checks(self):
        for t, noise, distance in itertools.product((.3, 1, 6), NOISES, (.5, 3, 12)):
            report = audit(rt60_s=t, noise=noise, distance_m=distance)
            levels = {item['status'] for item in report['checks']}
            expected = 'fail' if 'fail' in levels else 'warn' if 'warn' in levels else 'pass'
            self.assertEqual((report['status'], report['ok']), (expected, expected != 'fail'))
            self.assertEqual(bool(report['violations']), expected == 'fail')

    def test_cut_only_across_many_audits(self):
        for t, noise, speaker, mode, harsh in itertools.product((.3, .9, 4), NOISES, SPEAKERS, MODES, (False, True)):
            eq = audit(rt60_s=t, noise=noise, speaker=speaker, mode=mode, harsh_highs=harsh)['eq']
            sc.assert_cut_only(eq['filters'])
            for entry in (*[item['parameters'] for item in eq['filters'].values()], *eq['correction']):
                self.assertLessEqual(entry.get('gain', 0), 0)

    def test_json(self):
        for changes in ({}, {'q': 3}, {'snr_db': {500: 3}}, {'rt60_s': 9, 'noise': 'shop_vac', 'harsh_highs': True}):
            report = audit(**changes)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_the_extremes_work(self):
        for volume, t, q, distance, ambient, speech in itertools.product(
                (1, 100000), (.05, 20), (.1, 100), (.1, 200), (0, 140), (0, 140)):
            json.dumps(audit(volume_m3=volume, rt60_s=t, q=q, distance_m=distance, ambient_dba=ambient,
                             speech_level_1m_dba=speech), allow_nan=False)

    def test_the_same_every_time(self):
        self.assertEqual(audit(rt60_s=1), audit(rt60_s=1))

    def test_a_report_can_be_changed_safely(self):
        report = audit(rt60_s=1)
        before = copy.deepcopy(report)
        report['eq']['filters'].clear()
        report['recommendations'].clear()
        self.assertEqual(audit(rt60_s=1), before)


F26 = ('--length', '12', '--width', '4', '--height', '2.5', '--rt60', '0.5', '--distance', '12', '--speaker',
       'horn_pa', '--speech-level-1m', '106', '--mode', 'pa')
F26_VOLUME = ('--volume', '100', '--rt60', '0.5', '--distance', '20', '--speech-level-1m', '110', '--speaker',
              'horn_pa')
RAISE = ('raise the speech', 'raise the level')


def raises(report):
    """Whether any advice is to raise the speech."""
    texts = (*report['recommendations'], *(str(issue['recommendation']) for issue in report['issues']))
    return any(part in text.lower() for part in RAISE for text in texts)


class HearingSafetyTests(Case):
    def judged(self, *argv):
        code, out, err = run(*argv, '--json')
        self.assertEqual(err, '')
        return code, json.loads(out)

    def test_a_long_bay_with_a_horn_fails(self):
        code, report = self.judged(*F26)
        self.assertEqual((code, report['status'], report['ok'], check(report, 'playback_level')),
                         (1, 'fail', False, 'fail'))
        self.assertAlmostEqual(report['speech_spl_dba'], 84.416, 3)
        self.assertAlmostEqual(report['drr_db'], -11.872, 3)
        self.assertAlmostEqual(report['reverberant_speech_spl_dba'], 96.288, 2)
        self.assertAlmostEqual(report['total_speech_spl_dba'], 96.561, 2)
        self.assertEqual(report['total_speech_source'], 'direct_plus_reverberant')

    def test_the_failure_names_both_levels_and_the_remedies(self):
        report = self.judged(*F26)[1]
        for part in ('96.6 dBA', 'direct + reverberant', '84.4 dBA'):
            self.assertIn(part, report['violations'][0])
        for part in ('Turn down', 'less than 85 dBA in total', 'reduce the noise', 'closer', 'absorption',
                     'hearing protection'):
            self.assertIn(part, report['recommendations'][0])

    def test_the_text_report_shows_the_total(self):
        code, out, _ = run(*F26)
        self.assertEqual(code, 1)
        self.assertRegex(out, r'Direct speech +84\.4 dBA')
        self.assertRegex(out, r'Total speech +96\.6 dBA at the listener \(direct \+ reverberant\)')
        self.assertRegex(run(*ARGS, '--speech-spl', '60')[1], r'Total speech +60\.0 dBA .*as stated')

    def test_a_longer_rt60_is_louder(self):
        code, report = self.judged(*F26, '--rt60', '1.0')
        self.assertEqual((code, check(report, 'playback_level')), (1, 'fail'))
        self.assertAlmostEqual(report['total_speech_spl_dba'], 99.4, 1)

    def test_only_the_volume_given(self):
        code, report = self.judged(*F26_VOLUME)
        self.assertEqual((code, check(report, 'playback_level')), (1, 'fail'))
        self.assertLess(report['speech_spl_dba'], 85)

    def test_140_dba_fails(self):
        code, report = self.judged('--volume', '100', '--rt60', '0.5', '--distance', '2', '--speech-spl', '140')
        self.assertEqual((code, report['ok'], check(report, 'playback_level')), (1, False, 'fail'))

    def test_boundaries_of_a_stated_level(self):
        for speech, level in ((84.999, 'pass'), (85, 'warn'), (85.001, 'warn'), (94.999, 'warn'), (95, 'fail'),
                              (95.001, 'fail')):
            with self.subTest(speech):
                self.assertEqual(check(audit(speech_spl_dba=speech), 'playback_level'), level)
                self.assertEqual(check(audit(ambient_dba=40, snr_db=speech - 40), 'playback_level'), level)

    def test_boundaries_of_a_calculated_total(self):
        added = audit()['total_speech_spl_dba'] - 75
        for total, level in ((84.99, 'pass'), (85.01, 'warn'), (94.99, 'warn'), (95.01, 'fail')):
            with self.subTest(total):
                report = audit(speech_level_1m_dba=total - added)
                self.assertAlmostEqual(report['total_speech_spl_dba'], total, 4)
                self.assertEqual(check(report, 'playback_level'), level)

    def test_a_rounding_error_does_not_decide(self):
        self.assertEqual(check(audit(speech_spl_dba=85 - 1e-9), 'playback_level'), 'warn')
        self.assertEqual(check(audit(speech_spl_dba=95 - 1e-9), 'playback_level'), 'fail')

    def test_a_stated_level_is_already_the_total(self):
        for changes in ({'speech_spl_dba': 84}, {'snr_db': 49}):
            report = audit(distance_m=9, **changes)
            self.assertLess(report['drr_db'], -10)
            self.assertEqual((report['total_speech_spl_dba'], report['speech_spl_dba']), (84, 84))
            self.assertEqual(report['total_speech_source'], 'stated_at_listener')
            self.assertLess(report['reverberant_speech_spl_dba'], 84)
            self.assertEqual(check(report, 'playback_level'), 'pass')

    def test_at_the_critical_distance_the_room_adds_3_db(self):
        report = audit(distance_m=sc.critical_distance(108, .5, 2))
        self.assertAlmostEqual(report['total_speech_spl_dba'] - report['speech_spl_dba'], 10 * math.log10(2), 4)
        self.assertAlmostEqual(report['reverberant_speech_spl_dba'], report['speech_spl_dba'], 4)

    def test_near_the_speaker_the_room_adds_little(self):
        report = audit(distance_m=.2, speaker='horn_pa')
        self.assertGreater(report['drr_db'], 20)
        self.assertTrue(0 < report['total_speech_spl_dba'] - report['speech_spl_dba'] < .05)

    def test_far_away_the_total_no_longer_falls(self):
        near, far = (audit(distance_m=d)['total_speech_spl_dba'] for d in (20, 200))
        self.assertAlmostEqual(near, far, 1)

    def test_the_total_is_the_energy_sum(self):
        for changes in ({}, {'distance_m': 9}, {'distance_m': .3}, {'rt60_s': 5}, {'q': 100}):
            report = audit(**changes)
            parts = (report['speech_spl_dba'], report['reverberant_speech_spl_dba'])
            self.assertAlmostEqual(report['total_speech_spl_dba'],
                                   10 * math.log10(sum(10 ** (level / 10) for level in parts)), 4)

    def test_the_levels_are_finite_at_the_extremes(self):
        for volume, t, q, distance, speech in itertools.product((1, 100000), (.05, 20), (.1, 100), (.1, 200),
                                                                ('speech_level_1m_dba', 'speech_spl_dba')):
            for level in (0, 140):
                report = audit(volume_m3=volume, rt60_s=t, q=q, distance_m=distance, **{speech: level})
                for name in ('total_speech_spl_dba', 'reverberant_speech_spl_dba'):
                    self.assertTrue(math.isfinite(report[name]))
                self.assertGreaterEqual(report['total_speech_spl_dba'], report['speech_spl_dba'])


class RaiseAdviceTests(Case):
    def test_a_high_target_is_not_met_by_raising(self):
        report = audit(volume_m3=100, distance_m=3, ambient_dba=60, target_snr_db=30, speech_spl_dba=62)
        self.assertIn('Do not turn up to 90.0 dBA', advice(report))
        self.assertIn('Reduce the noise at its source', report['issues'][0]['recommendation'])
        self.assertFalse(raises(report))

    def test_no_raise_past_85_in_total(self):
        # 77 dBA of direct sound would do, but with the room that is more than 85 dBA.
        report = audit(distance_m=5, ambient_dba=62)
        self.assertLess(report['required_spl_dba'], 85)
        self.assertLess(report['total_speech_spl_dba'], 85)
        self.assertIn('More level is no way out', advice(report))
        self.assertIn('absorption', advice(report))
        self.assertFalse(raises(report))

    def test_no_raise_when_already_at_85(self):
        report = audit(distance_m=9, ambient_dba=66, speech_level_1m_dba=92)
        self.assertGreaterEqual(report['total_speech_spl_dba'], 85)
        self.assertEqual(check(report, 'signal_to_noise'), 'warn')
        self.assertFalse(raises(report))

    def test_no_raise_past_85_at_1_m(self):
        report = audit(volume_m3=100000, rt60_s=.2, distance_m=9, ambient_dba=52)
        self.assertLess(report['total_speech_spl_dba'] + 15 - report['snr_db'], 85)
        self.assertGreater(report['required_level_1m_dba'], 85)
        self.assertIn('anyone near the speaker', advice(report))
        self.assertFalse(raises(report))

    def test_raise_is_still_advised_where_it_is_safe(self):
        report = audit(noise='hvac_fan', speech_level_1m_dba=60)
        self.assertIn('Raise the speech by 9.0 dB to 63.0 dBA', advice(report))

    def test_never_by_0_db(self):
        for missing in (1e-6, .0206, .049, .05, .051, .06, .1):
            for target in (5, 10, 15):
                with self.subTest(missing=missing, target=target):
                    report = audit(snr_db=target - missing, target_snr_db=target)
                    self.assertNotIn('by 0.0 dB', json.dumps(report))
                    self.assertEqual(check(report, 'signal_to_noise'), 'pass' if missing < .05 else 'warn')
                    message = next(c['message'] for c in report['checks'] if c['name'] == 'signal_to_noise')
                    if check(report, 'signal_to_noise') == 'warn':
                        self.assertLess(float(message.split()[3]), target)

    def test_just_missed_by_a_level_at_1_m(self):
        report = audit(ambient_dba=54)
        self.assertLess(report['snr_db'], 15)
        self.assertEqual((check(report, 'signal_to_noise'), report['recommendations']), ('pass', []))

    def test_raise_and_do_not_turn_up_never_together(self):
        seen = set()
        for t, distance, ambient, target, (name, level) in itertools.product(
                (.3, .6, 1.5), (.5, 2, 9), (35, 50, 60, 69.99, 72, 85), (0, 10, 15, 30),
                (*(('speech_level_1m_dba', v) for v in (50, 75, 84, 95, 110)),
                 *(('speech_spl_dba', v) for v in (40, 62, 80, 84.9, 85, 96)), ('snr_db', -5), ('snr_db', 9.97))):
            report = audit(rt60_s=t, distance_m=distance, ambient_dba=ambient, target_snr_db=target, **{name: level})
            text = advice(report)
            seen.add(raises(report))
            self.assertNotIn('by 0.0 dB', text)
            if raises(report):
                for part in ('Do not turn up', 'Turn down', 'More level is no way out', 'near the speaker'):
                    self.assertNotIn(part, text)
                self.assertEqual(check(report, 'playback_level'), 'pass')
                self.assertLess(report['total_speech_spl_dba'], 85)
                self.assertLess(report['total_speech_spl_dba'] + max(0, target - report['snr_db']), 85)
        self.assertEqual(seen, {True, False})


class CommandLineTests(Case):
    def test_pass(self):
        code, out, err = run(*ARGS)
        self.assertEqual((code, err), (0, ''))
        self.assertIn('Speech clarity: PASS', out)

    def test_warn_is_0(self):
        code, out, _ = run(*ARGS, '--noise', 'rain_metal_roof')
        self.assertEqual(code, 0)
        self.assertIn('Speech clarity: WARN', out)

    def test_fail_is_1(self):
        code, out, _ = run(*ARGS, '--noise', 'air_compressor')
        self.assertEqual(code, 1)
        self.assertIn('Speech clarity: FAIL', out)

    def test_json_is_the_report(self):
        code, out, _ = run(*ARGS, '--json')
        self.assertEqual((code, json.loads(out)), (0, audit()))

    def test_every_option(self):
        code, out, _ = run('--length', '6', '--width', '6', '--height', '3', '--rt60', '1', '--distance', '3',
                           '--q', '4', '--ambient', '50', '--target-snr', '12', '--speech-level-1m', '80',
                           '--mode', 'pa', '--harsh-highs', '--json')
        self.assertEqual(json.loads(out), sc.audit_speech_clarity(
            **SIDES, rt60_s=1, distance_m=3, q=4, ambient_dba=50, target_snr_db=12, speech_level_1m_dba=80, mode='pa',
            harsh_highs=True))
        self.assertEqual(code, 0)

    def test_speech_spl_and_snr(self):
        self.assertEqual(json.loads(run(*ARGS, '--speech-spl', '60', '--json')[1]), audit(speech_spl_dba=60))
        self.assertEqual(json.loads(run(*ARGS, '--snr', '-3', '--json')[1]), audit(snr_db=-3))

    def test_every_preset(self):
        for speaker, noise in itertools.product(SPEAKERS, NOISES):
            code, out, _ = run(*ARGS, '--speaker', speaker, '--noise', noise, '--json')
            self.assertEqual(json.loads(out)['inputs']['q'], SPEAKERS[speaker])
            self.assertEqual(code, 0 if json.loads(out)['ok'] else 1)

    def test_text_shows_the_values(self):
        out = run(*ARGS, '--rt60', '1.5', '--harsh-highs')[1]
        for part in ('STI', 'D50', 'Critical distance', 'DRR', 'SNR', 'Highpass 100 Hz', 'Peaking 250 Hz', 'Highshelf',
                     'Recommendations:', 'Read-only'):
            self.assertIn(part, out)

    def test_list_presets(self):
        code, out, _ = run('--list-presets')
        self.assertEqual(code, 0)
        for name in (*SPEAKERS, *NOISES, *MODES):
            self.assertIn(name, out)

    def test_list_presets_as_json(self):
        code, out, _ = run('--list-presets', '--json')
        self.assertEqual((code, json.loads(out)), (0, sc.list_presets()))

    def test_invalid_values_are_2(self):
        for name, *argv in (('rt60_s', '--rt60', 'nan'), ('rt60_s', '--rt60', '0'), ('distance_m', '--distance', '-1'),
                            ('distance_m', '--distance', 'inf'), ('speaker', '--speaker', 'x'),
                            ('noise', '--noise', 'x'), ('mode', '--mode', 'x'), ('q', '--q', '0'),
                            ('ambient_dba', '--ambient', '-1')):
            with self.subTest(argv=argv):
                code, out, err = run(*ARGS, *argv)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith(f'error: {name}'), err)

    def test_invalid_values_as_json(self):
        code, out, err = run(*ARGS, '--q', '0', '--json')
        self.assertEqual((code, err, json.loads(out)['code']), (2, '', 'invalid_argument'))

    def test_missing_values_are_2(self):
        for argv in ((), ('--volume', '100'), ARGS[:4], ARGS[2:], ('--length', '4', *ARGS[2:])):
            self.assertEqual(run(*argv)[0], 2)

    def test_conflicts_are_2(self):
        self.assertEqual(run(*ARGS, '--noise', 'shop_vac', '--ambient', '50')[0], 2)

    def test_wrong_arguments_are_2(self):
        for argv in (('--rt60', 'abc'), ('--unknown',), ('--vol', '5'), ('extra',)):
            self.assertEqual(run(*ARGS, *argv)[0], 2)

    def test_help(self):
        code, out, _ = run('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)

    def test_as_a_module(self):
        done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.speech_clarity_advisor', *ARGS, '--json'],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, json.loads(done.stdout)), (0, audit()))

    def test_exit_status_as_a_module(self):
        done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.speech_clarity_advisor'],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 2)


class ModuleTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_imports(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(names, {'argparse', 'json', 'math', 'sys'})
        self.assertFalse([node for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)])

    def test_opens_nothing(self):
        called = {node.func.id for node in ast.walk(self.TREE)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {'open', 'exec', 'eval', '__import__', 'compile'})

    def test_public_functions_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_the_docstring_has_the_formulas(self):
        text = ' '.join(sc.__doc__.split())
        for part in ('0.057 * sqrt(Q * V / RT60)', '20 log10(d_c / d)', '24 * ln(10) / (16 * pi * c)', 'on the axis',
                     'no certified IEC 60268-16', 'exp(-13.8 * 0.05 / RT60)', '-12 to 0 dB'):
            self.assertIn(part, text)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'speech_clarity_advisor.py'"), 1)


if __name__ == '__main__':
    unittest.main()
