"""Decay and clarity metrics, echoes, targets, the treatment advice, the before/after comparison and the command.

Standard library only, on synthetic impulse responses and temporary directories. No device, sound or network.
"""
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import random
import re
import tempfile
import unittest
from unittest import mock

from garage_audio import cli
from garage_audio import room_decay as rd

ROOT = Path(__file__).resolve().parents[1]
RATE = 8000
BANDS = rd.OCTAVE_BANDS_HZ
ROOM = {'length_m': 6, 'width_m': 4, 'height_m': 3}
VOLUME, AREA = 72, 108
K = 24 * math.log(10) / 343   # Sabine's constant at 343 m/s
BAD_NUMBERS = (math.nan, math.inf, -math.inf, True, '4', [4], 10 ** 400)
# Written in pieces, so that this file does not match its own patterns.
HOST_SPECIFIC = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/d' r'ev/|/ho' r'me/|/Use' r'rs/|\.ts\.n' r'et|\.loc' r'al\b')
POSITIVE_GAIN = re.compile(r'\+\s*\d+(?:\.\d+)?\s*dB', re.I)
RAISING = re.compile(r'\b(?:boost|rais|increas)', re.I)


def noise(count, seed):
    """Random signs: the energy of every sample is exactly 1 and the spectrum is flat."""
    source = random.Random(seed)
    return [1.0 if source.random() < .5 else -1.0 for _ in range(count)]


def impulse(rt60, *, rate=RATE, seconds=None, floor=0.0, tail=1.0, spikes=(), seed=1):
    """An exponential decay with exactly this RT60, with spikes of (ms, amplitude) and steady noise added.

    With ``tail`` below 1 the reverberation starts that far below the direct sound.
    """
    count = int(rate * (seconds or 1.3 * rt60))
    result = [sign * tail * 10 ** (-3 * index / rate / rt60) for index, sign in enumerate(noise(count, seed))]
    result[0] = 1.0
    for milliseconds, amplitude in spikes:
        result[round(milliseconds * rate / 1000)] += amplitude
    if floor:
        result = [value + floor * sign for value, sign in zip(result, noise(count, seed + 1))]
    return result


def exact_clarity(rt60):
    """C50, C80 and D50 from the energy 10 ** (-6 t / RT60) that is left after t seconds."""
    late50, late80 = 10 ** (-.3 / rt60), 10 ** (-.48 / rt60)
    return {'c50_db': 10 * math.log10((1 - late50) / late50), 'c80_db': 10 * math.log10((1 - late80) / late80),
            'd50_pct': 100 * (1 - late50)}


def untruncated_t20(samples, rate):
    """What a plain backward integration over the whole recording gives."""
    curve, total = [], 0.0
    for value in reversed(samples):
        total += value * value
        curve.append(total)
    curve.reverse()
    points = [(index / rate, level) for index, energy in enumerate(curve)
              if -25 <= (level := 10 * math.log10(energy / curve[0])) <= -5]
    x, y = (sum(column) / len(points) for column in zip(*points))
    return -60 * sum((a - x) ** 2 for a, _ in points) / sum((a - x) * (b - y) for a, b in points)


def band_map(low, mid, high):
    return {**dict.fromkeys(BANDS[:3], low), **dict.fromkeys(BANDS[3:5], mid), **dict.fromkeys(BANDS[5:], high)}


def walk(value, path=()):
    """Every (path, leaf) of a JSON-like value."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from walk(item, (*path, key))
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from walk(item, path)
    else:
        yield path, value


class Base(unittest.TestCase):
    def refused(self, function, *args, code='invalid_argument', **kwargs):
        with self.assertRaises(rd.RoomDecayError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return str(caught.exception)

    def near(self, value, expected, share):
        self.assertIsNotNone(value)
        self.assertAlmostEqual(value, expected, delta=share * abs(expected))

    def assert_no_boost_text(self, text):
        self.assertIsNone(POSITIVE_GAIN.search(text), text)
        for sentence in re.split(r'[.;\n]\s', text):
            if RAISING.search(sentence):
                self.assertRegex(sentence, r'(?i)\b(?:never|not)\b')

    def assert_safe(self, advice):
        """Cuts apart from room work, no gain above 0 dB, and no advice to raise anything."""
        self.assertEqual(advice['max_recommended_eq_gain_db'], 0.0)
        self.assertIn('Never boost', advice['safety_rule'])
        for path, value in walk(advice):
            if any('gain' in str(key) or 'boost' in str(key) for key in path):
                self.assertIn(type(value), (int, float), path)
                self.assertLessEqual(value, 0, path)
            if isinstance(value, str):
                self.assert_no_boost_text(value)
        for item in advice['dsp_cut_only_candidates']:
            self.assertIn(item['band_hz'], rd.LOW_BANDS_HZ)
            self.assertIn('cut', item['filter'])
            self.assertEqual(item['max_gain_db'], 0.0)
            self.assertEqual(item['suggested_gain_db'], [-6.0, 0.0])
            self.assertIn('does not shorten the RT60', item['limits'])
            self.assertNotIn('eq_can_fix', item)
        for item in advice['physical_treatment_required']:
            self.assertIs(item['eq_can_fix'], False)
            self.assertFalse([key for key in item if 'gain' in key or 'filter' in key])
        issues = {item['issue'] for item in advice['physical_treatment_required']}
        self.assertEqual(issues, {item['id'] for item in advice['diagnoses']} | {'acoustic_null'})
        self.assert_no_boost_text(rd.format_report('treatment', {'advice': advice}))


class ExactDecay(Base):
    def test_known_rt60(self):
        for rt60 in (.4, .8, 1.5):
            with self.subTest(rt60):
                result = rd.analyze_impulse_response(impulse(rt60), RATE)
                for name in ('edt_s', 't20_s', 't30_s', 'rt60_s'):
                    self.near(result[name], rt60, .002)
                for name, value in exact_clarity(rt60).items():
                    self.assertAlmostEqual(result[name], value, delta=.02, msg=name)
                self.assertEqual((result['rt60_metric'], result['confidence'], result['clarity_source']),
                                 ('t30', 'high', 'measured'))
                self.assertGreater(result['r_squared'], .9999)
                self.assertTrue(all(value > .9999 for value in result['r_squared_by_metric'].values()))
                self.assertAlmostEqual(result['curvature_pct'], 0, delta=.2)

    def test_theoretical_clarity(self):
        for rt60 in (.2, .4, .8, 1.5, 5):
            for name, value in exact_clarity(rt60).items():
                self.assertAlmostEqual(rd.theoretical_clarity(rt60)[name], value, delta=.00051)

    def test_sample_rate_does_not_matter(self):
        self.near(rd.analyze_impulse_response(impulse(.5, rate=16000), 16000)['rt60_s'], .5, .002)

    def test_level_and_polarity_do_not_matter(self):
        samples = impulse(.4)
        expected = rd.analyze_impulse_response(samples, RATE)
        self.assertEqual(rd.analyze_impulse_response([-1024 * value for value in samples], RATE), expected)

    def test_silence_around_the_response_is_ignored(self):
        samples = impulse(.4)
        padded = [0.0] * 400 + samples + [0.0] * 4000
        self.assertEqual(rd.analyze_impulse_response(padded, RATE), rd.analyze_impulse_response(samples, RATE))
        self.assertEqual(rd.analyze_decay(padded, RATE)['broadband']['onset_ms'], 50)

    def test_input_is_not_changed(self):
        samples = impulse(.4)
        before = list(samples)
        rd.analyze_decay(samples, RATE)
        self.assertEqual(samples, before)

    def test_two_slopes_are_not_called_certain(self):
        samples = [math.copysign(math.hypot(a, .05 * b), a) for a, b in zip(impulse(.3, seconds=2), impulse(
            1.5, seconds=2))]
        profile = rd.analyze_decay(samples, RATE)
        self.assertLess(profile['broadband']['edt_s'], profile['broadband']['t30_s'])
        self.assertGreater(profile['broadband']['curvature_pct'], 10)
        self.assertNotEqual(profile['broadband']['confidence'], 'high')
        self.assertIn('not straight', ' '.join(profile['notes']))

    def test_energy_decay_curve(self):
        curve = rd.energy_decay_curve(impulse(.8), RATE, points=50)
        self.assertLessEqual(len(curve), 50)
        self.assertEqual(curve[0], {'time_s': 0, 'level_db': 0})
        for point in curve:
            self.assertAlmostEqual(point['level_db'], -60 * point['time_s'] / .8, delta=.1)


class NoiseFloor(Base):
    def test_truncation_keeps_the_rt60(self):
        for rt60 in (.4, .8, 1.5):
            for floor in (.001, .003):
                with self.subTest(rt60=rt60, floor=floor):
                    result = rd.analyze_impulse_response(impulse(rt60, seconds=2.5 * rt60, floor=floor), RATE)
                    for name in ('edt_s', 't20_s', 't30_s', 'rt60_s'):
                        self.near(result[name], rt60, .02)
                    self.assertEqual((result['rt60_metric'], result['confidence']), ('t30', 'high'))
                    self.assertAlmostEqual(result['c50_db'], exact_clarity(rt60)['c50_db'], delta=.1)

    def test_a_plain_integration_would_blow_up(self):
        samples = impulse(.8, seconds=3, floor=.01)
        self.assertGreater(untruncated_t20(samples, RATE), 1.2)
        self.near(untruncated_t20(impulse(.8), RATE), .8, .01)   # the reference itself is sound
        self.near(rd.analyze_impulse_response(samples, RATE)['rt60_s'], .8, .02)

    def test_the_length_of_the_noise_does_not_matter(self):
        for seconds in (1.5, 3, 6):
            with self.subTest(seconds):
                self.near(rd.analyze_impulse_response(impulse(.6, seconds=seconds, floor=.003), RATE)['rt60_s'],
                          .6, .02)

    def test_little_range_falls_back_to_t20(self):
        result = rd.analyze_impulse_response(impulse(.8, seconds=2, floor=.01), RATE)
        self.assertIsNone(result['t30_s'])
        self.assertEqual((result['rt60_metric'], result['confidence']), ('t20', 'medium'))
        self.assertAlmostEqual(result['dynamic_range_db'], 40, delta=2)

    def test_too_little_range_is_refused(self):
        for seconds, code in ((.05, 'no_decay'), (.15, 'insufficient_decay')):   # 4 dB and 11 dB of decay
            self.refused(rd.analyze_impulse_response, impulse(.8, seconds=seconds), RATE, code=code)
        result = rd.analyze_impulse_response(impulse(.8, seconds=.2), RATE)     # 15 dB
        self.assertEqual((result['rt60_metric'], result['confidence']), ('edt', 'low'))

    def test_noise_alone_gives_no_confident_answer(self):
        with self.assertRaises(rd.RoomDecayError) as caught:
            rd.analyze_impulse_response(noise(8000, 5), RATE)
        self.assertIn(caught.exception.code, ('no_decay', 'insufficient_decay'))


class Echoes(Base):
    FLUTTER = [(12 * number, .6 * .8 ** number) for number in range(1, 8)]

    def detect(self, *spikes):
        return rd.detect_echoes(impulse(.5, tail=.03, spikes=spikes), RATE)

    def test_clean_decay_has_none(self):
        for samples in (impulse(.5), impulse(.5, tail=.03), impulse(1.5, seed=4)):
            report = rd.detect_echoes(samples, RATE)
            self.assertEqual((report['slap_echo_risk'], report['flutter_echo_risk'], report['slap'],
                              report['flutter']), ('none', 'none', None, None))

    def test_slap(self):
        for delay, amplitude, risk in ((40, .5, 'high'), (60, .2, 'medium'), (120, .5, 'high')):
            with self.subTest(delay):
                report = self.detect((delay, amplitude))
                self.assertEqual((report['slap_echo_risk'], report['flutter_echo_risk']), (risk, 'none'))
                self.assertAlmostEqual(report['slap']['delay_ms'], delay, delta=.13)
                self.assertAlmostEqual(report['slap']['relative_db'], 20 * math.log10(amplitude), delta=1.5)
                self.assertAlmostEqual(report['slap']['surface_distance_m'], .343 * delay / 2, delta=.05)
                self.assertEqual(len(report['reflections']), 1)

    def test_an_early_reflection_is_listed_but_is_no_slap(self):
        report = self.detect((10, .6))
        self.assertEqual(report['slap_echo_risk'], 'none')
        self.assertAlmostEqual(report['reflections'][0]['delay_ms'], 10, delta=.13)
        self.assertAlmostEqual(report['reflections'][0]['extra_path_m'], 3.43, delta=.05)

    def test_flutter(self):
        report = self.detect(*self.FLUTTER)
        self.assertEqual((report['slap_echo_risk'], report['flutter_echo_risk']), ('none', 'high'))
        flutter = report['flutter']
        self.assertAlmostEqual(flutter['period_ms'], 12, delta=.05)
        self.assertAlmostEqual(flutter['frequency_hz'], 1000 / 12, delta=.4)
        self.assertAlmostEqual(flutter['surface_distance_m'], 2.06, delta=.02)
        self.assertAlmostEqual(flutter['relative_db'], 20 * math.log10(.48), delta=1)
        self.assertGreaterEqual(flutter['repeat_count'], 6)

    def test_slap_and_flutter_together(self):
        report = self.detect((80, .4), *self.FLUTTER[:5])
        self.assertAlmostEqual(report['slap']['delay_ms'], 80, delta=.13)
        self.assertAlmostEqual(report['flutter']['period_ms'], 12, delta=.05)

    def test_uneven_reflections_are_no_flutter(self):
        self.assertIsNone(self.detect((11, .5), (31, .4), (77, .4))['flutter'])

    def test_profile_and_reloaded_profile_keep_the_echoes(self):
        profile = rd.analyze_decay(impulse(.5, tail=.03, spikes=[(80, .4), *self.FLUTTER[:5]]), RATE)
        self.assertEqual(profile['echoes']['slap_echo_risk'], 'high')
        again = rd.load_profile(json.loads(json.dumps(profile)))
        self.assertAlmostEqual(again['echoes']['slap']['delay_ms'], 80, delta=.13)
        self.assertAlmostEqual(again['echoes']['flutter']['period_ms'], 12, delta=.05)


class OctaveBandsOfAnImpulse(Base):
    def test_valid_bands_and_nyquist(self):
        for rate, skipped in ((8000, [4000, 8000]), (16000, [8000])):
            with self.subTest(rate):
                result = rd.analyze_octave_bands(impulse(.8, rate=rate), rate)
                self.assertEqual(result['skipped_bands'], [{'center_hz': center, 'reason': 'too_close_to_nyquist'}
                                                           for center in skipped])
                self.assertEqual([band['center_hz'] for band in result['bands']],
                                 [center for center in BANDS if center not in skipped])
                self.assertTrue(all(center < .85 * rate / 2 for center in BANDS if center not in skipped))
                for band in result['bands']:
                    # Random noise scatters more in a narrow band: 50 ms hold only bandwidth x 0.05 independent
                    # values. Three standard deviations of the C50 are allowed.
                    self.near(band['rt60_s'], .8, .2 if band['center_hz'] <= 125 else .08)
                    scatter = 10 / math.log(10) / math.sqrt(band['center_hz'] / math.sqrt(2) * .05)
                    self.assertAlmostEqual(band['c50_db'], exact_clarity(.8)['c50_db'], delta=3 * scatter)
                    self.assertGreater(band['r_squared'], .98)
                    self.assertIsNone(band['note'])

    def test_each_band_has_its_own_decay(self):
        times = {125: 1.2, 500: .8, 2000: .4}
        samples = [sum(10 ** (-3 * index / RATE / rt60) * math.cos(2 * math.pi * center * index / RATE)
                       for center, rt60 in times.items()) for index in range(int(1.6 * RATE))]
        bands = {band['center_hz']: band for band in rd.analyze_octave_bands(samples, RATE)['bands']}
        for center, rt60 in times.items():
            with self.subTest(center):
                self.near(bands[center]['rt60_s'], rt60, .05)

    def test_a_band_shorter_than_its_filter_is_not_guessed(self):
        bands = rd.analyze_octave_bands(impulse(.05, seconds=.2), RATE)['bands']
        self.assertIsNone(bands[0]['rt60_s'])
        self.assertIsNotNone(bands[0]['note'])
        self.near(bands[-1]['rt60_s'], .05, .2)

    def test_profile(self):
        profile = rd.analyze_decay(impulse(.5), RATE, room_type='living_room')
        self.assertEqual((profile['source'], profile['room_type']), ('impulse_response', 'living_room'))
        self.assertEqual(profile['target']['broadband_status'], 'within_target')
        self.near(profile['summary']['mid_rt60_s'], .5, .08)
        self.assertEqual(len(profile['skipped_bands']), 2)


class GivenBands(Base):
    TIMES = {63: 1.2, 125: .9, 250: .6, 500: .5, 1000: .7, 2000: .5, 4000: .4, 8000: .3}

    def test_averages_and_ratios(self):
        summary = rd.analyze_band_rt60(self.TIMES)['summary']
        self.assertEqual(summary, {'low_rt60_s': .9, 'mid_rt60_s': .6, 'high_rt60_s': .4, 'bass_ratio': 1.5,
                                   'treble_ratio': .667})

    def test_mid_bands_stand_for_the_whole_range(self):
        whole = rd.analyze_band_rt60(self.TIMES)['broadband']
        self.assertEqual((whole['rt60_s'], whole['rt60_metric'], whole['clarity_source']),
                         (.6, 'mid_band_mean', 'estimated_from_rt60'))
        self.assertAlmostEqual(whole['c50_db'], exact_clarity(.6)['c50_db'], delta=.001)

    def test_given_broadband_and_clarity(self):
        profile = rd.analyze_band_rt60({500: {'rt60_s': .5, 'c50_db': 4}}, broadband={'t20_s': .55, 'c80_db': 9})
        self.assertEqual((profile['broadband']['rt60_s'], profile['broadband']['rt60_metric'],
                          profile['broadband']['c80_db']), (.55, 't20', 9))
        self.assertEqual((profile['bands'][0]['c50_db'], profile['bands'][0]['clarity_source']), (4, 'measured'))

    def test_spellings_of_a_band(self):
        profile = rd.analyze_band_rt60({'1k': .5, '125 Hz': .6, 500.0: .4, ' 2000hz ': .3})
        self.assertEqual([band['center_hz'] for band in profile['bands']], [125, 500, 1000, 2000])

    def test_missing_groups_have_no_ratio(self):
        summary = rd.analyze_band_rt60({125: .6})['summary']
        self.assertEqual((summary['low_rt60_s'], summary['mid_rt60_s'], summary['bass_ratio'],
                          summary['treble_ratio']), (.6, None, None, None))

    def test_kinds_of_input(self):
        expected = rd.analyze_band_rt60(self.TIMES)
        texts = {str(center): value for center, value in self.TIMES.items()}
        rows = [{'center_hz': center, 'rt60_s': value} for center, value in self.TIMES.items()]
        for data in (texts, {'bands': texts}, {'bands': rows}, {'profile': {'bands': texts}},
                     {'room_type': 'garage', **texts}):
            self.assertEqual(rd.load_profile(data), expected)
        self.assertEqual(rd.load_profile({'bands': texts, 'room_type': 'workshop'})['room_type'], 'workshop')
        self.assertEqual(rd.load_profile({'bands': texts, 'room_type': 'workshop'}, room_type='garage')['room_type'],
                         'garage')

    def test_reloading_a_profile_keeps_its_numbers(self):
        for profile in (rd.analyze_decay(impulse(.5), RATE), rd.analyze_band_rt60(self.TIMES)):
            again = rd.load_profile(json.loads(json.dumps(profile)))
            self.assertEqual(again['source'], profile['source'])
            self.assertEqual(again['summary'], profile['summary'])
            self.assertEqual(again['target'], profile['target'])


class RoomEstimate(Base):
    def details(self, *args, **options):
        profile = rd.estimate_room_decay(*args, **options)
        return profile, {row['center_hz']: row for row in profile['room']['bands']}

    def test_uniform_absorption(self):
        profile, rows = self.details(6, 4, 3, surface=.2)
        self.assertEqual((profile['room']['volume_m3'], profile['room']['surface_area_m2']), (VOLUME, AREA))
        for center in BANDS:
            self.assertAlmostEqual(rows[center]['sabine_rt60_s'], K * VOLUME / (AREA * .2), delta=.0001)
            self.assertAlmostEqual(rows[center]['eyring_rt60_s'], K * VOLUME / (-AREA * math.log(.8)), delta=.0001)
        self.assertEqual(profile['source'], 'room_estimate')
        self.assertAlmostEqual(profile['broadband']['rt60_s'], rows[500]['eyring_rt60_s'])
        self.assertIn('estimate', ' '.join(profile['notes']))

    def test_concrete_with_air(self):
        _, rows = self.details(6, 4, 3, surface='concrete')
        self.assertAlmostEqual(rows[1000]['sabine_rt60_s'], K * VOLUME / (AREA * .02 + 4 * .001 * VOLUME), delta=.0002)

    def test_floor_walls_and_ceiling_are_weighted_by_area(self):
        _, rows = self.details(6, 4, 3, surface='drywall')
        self.assertAlmostEqual(rows[1000]['mean_absorption'], (24 * .02 + 24 * .05 + 60 * .05) / AREA, delta=.0001)

    def test_eyring_is_never_longer_and_surfaces_are_ordered(self):
        times = []
        for surface in ('concrete', 'drywall', 'furnished', 'treated'):
            profile, rows = self.details(6, 4, 3, surface=surface)
            self.assertTrue(all(row['eyring_rt60_s'] <= row['sabine_rt60_s'] for row in rows.values()))
            times.append(profile['broadband']['rt60_s'])
        self.assertEqual(times, sorted(times, reverse=True))

    def test_refused(self):
        for room in ((0, 4, 3), (-6, 4, 3), (6, 4, None), (None, None, None), (math.nan, 4, 3), (6, math.inf, 3)):
            with self.subTest(room):
                self.refused(rd.estimate_room_decay, *room)
        self.refused(rd.estimate_room_decay, 6, 4, 3, surface='velvet', code='unknown_surface')
        self.refused(rd.estimate_room_decay, 6, 4, 3, surface=1.0)


class Targets(Base):
    LIMITS = {'garage': (.3, .7), 'living_room': (.3, .6), 'studio_control': (.2, .35), 'home_theater': (.2, .4),
              'workshop': (.4, .9)}

    def test_every_room_type(self):
        self.assertEqual(set(rd.ROOM_TYPES), set(self.LIMITS))
        for room_type, (low, high) in self.LIMITS.items():
            with self.subTest(room_type):
                target = rd.target_envelope(room_type)
                self.assertEqual((target['rt60_min_s'], target['rt60_max_s']), (low, high))
                self.assertEqual([band['center_hz'] for band in target['bands']], list(BANDS))
                for center in (500, 1000):
                    band = target['bands'][BANDS.index(center)]
                    self.assertEqual((band['rt60_min_s'], band['rt60_max_s']), (low, high))
                self.assertGreater(target['bands'][0]['rt60_max_s'], high)
                self.assertLess(target['bands'][-1]['rt60_min_s'], low)

    def test_status_per_band_and_score(self):
        for room_type, (low, high) in self.LIMITS.items():
            with self.subTest(room_type):
                middle = rd.analyze_band_rt60(dict.fromkeys(BANDS, (low + high) / 2), room_type=room_type)['target']
                self.assertEqual({band['status'] for band in middle['bands']}, {'within_target'})
                self.assertEqual(middle['compliance_score'], 100)
                result = rd.analyze_band_rt60({500: 2 * high, 1000: high, 2000: low / 2 * .9}, room_type=room_type)
                self.assertEqual([band['status'] for band in result['target']['bands']],
                                 ['too_live', 'within_target', 'too_dead'])
                self.assertAlmostEqual(result['target']['compliance_score'], 100 * (.5 + 1 + .5) / 3, delta=.5)
                self.assertIs(result['target']['compliant'], False)

    def test_same_room_different_verdicts(self):
        status = {room_type: rd.analyze_band_rt60({500: .38, 1000: .38}, room_type=room_type)['target'][
            'broadband_status'] for room_type in self.LIMITS}
        self.assertEqual(status, {'garage': 'within_target', 'living_room': 'within_target',
                                  'studio_control': 'too_live', 'home_theater': 'within_target',
                                  'workshop': 'too_dead'})

    def test_compliant_needs_clarity_too(self):
        good = rd.analyze_band_rt60(dict.fromkeys(BANDS, .4))['target']
        self.assertIs(good['compliant'], True)
        bad = rd.analyze_band_rt60(dict.fromkeys(BANDS, .4), broadband={'rt60_s': .4, 'c50_db': -3})['target']
        self.assertIs(bad['clarity_met']['c50_db'], False)
        self.assertIs(bad['compliant'], False)

    def test_unknown_room_type(self):
        for name in ('attic', '', 4, []):
            self.refused(rd.target_envelope, name, code='unknown_room_type')
            self.refused(rd.load_profile, {'125': .5, 'room_type': name}, code='unknown_room_type')


class Treatment(Base):
    def advise(self, data=None, *, room=True, **options):
        advice = rd.recommend_treatments(data, **(ROOM if room else {}), **options)
        self.assert_safe(advice)
        self.assertEqual([item['priority'] for item in advice['treatments']],
                         list(range(1, len(advice['treatments']) + 1)))
        ranks = [rd.SEVERITIES[item['severity']] for item in advice['treatments']]
        self.assertEqual(ranks, sorted(ranks))
        return advice, {item['id']: item for item in advice['diagnoses']}, {
            item['type']: item for item in advice['treatments']}

    def test_concrete_garage(self):
        advice, found, treatments = self.advise(surface='concrete')
        self.assertEqual(advice['source'], 'room_estimate')
        self.assertEqual(found['reflective_liveliness']['severity'], 'high')
        self.assertIs(found['flutter_echo_risk']['evidence']['measured'], False)
        self.assertEqual(len(found['flutter_echo_risk']['evidence']['pairs']), 3)
        self.assertLessEqual({'bass_trap', 'broadband_absorption', 'ceiling_cloud', 'diffusion'}, set(treatments))
        self.assertGreaterEqual(treatments['broadband_absorption']['thickness_mm'][0], 100)

    def test_bass_overhang(self):
        advice, found, treatments = self.advise(band_map(1.2, .5, .45))
        self.assertEqual(found['bass_overhang']['evidence']['bass_ratio'], 2.4)
        self.assertGreaterEqual(treatments['bass_trap']['thickness_mm'][0], 150)
        self.assertIn('corner', treatments['bass_trap']['placement'])
        self.assertEqual([item['band_hz'] for item in advice['dsp_cut_only_candidates']], [63, 125, 250])
        self.assertIn(57.17, advice['dsp_cut_only_candidates'][0]['likely_modes_hz'])   # 343 / (2 * 3 m)

    def test_bass_ratio_limit(self):
        self.assertNotIn('bass_overhang', self.advise(band_map(.54, .4, .4))[1])      # exactly 1.35
        found = self.advise(band_map(.56, .4, .4))[1]
        self.assertEqual(found['bass_overhang']['severity'], 'low')   # only the ratio is off

    def test_over_damped_highs(self):
        advice, found, treatments = self.advise(band_map(.6, .55, .2))
        self.assertEqual(found['over_damped_highs']['evidence']['treble_ratio'], .364)
        self.assertIn('restore_reflections', treatments)
        self.assertNotIn('broadband_absorption', treatments)
        self.assertEqual(advice['dsp_cut_only_candidates'], [])
        self.assertNotIn('over_damped_highs', self.advise(band_map(.6, .5, .35))[1])  # exactly 0.70

    def test_bass_traps_do_not_absorb_treble_that_is_missing(self):
        treatments = self.advise(band_map(1.2, .5, .2))[2]
        self.assertIn('reflective face', treatments['bass_trap']['title'])
        high = treatments['bass_trap']['estimated_impact']['eyring']['high_rt60_s']
        self.assertAlmostEqual(high['change_s'], 0, delta=.01)

    def test_dead_room_gets_no_more_absorption(self):
        _, found, treatments = self.advise(band_map(.15, .15, .15))
        self.assertIn('over_damped_room', found)
        self.assertEqual(set(treatments), {'restore_reflections'})

    def test_measured_echoes(self):
        samples = impulse(.5, tail=.03, spikes=[(80, .4), *Echoes.FLUTTER[:5]])
        advice, found, treatments = self.advise({'samples': samples, 'sample_rate_hz': RATE})
        self.assertAlmostEqual(found['slap_echo']['evidence']['delay_ms'], 80, delta=.13)
        self.assertAlmostEqual(found['flutter_echo']['evidence']['period_ms'], 12, delta=.05)
        self.assertIs(found['flutter_echo']['evidence']['measured'], True)
        self.assertNotIn('flutter_echo_risk', found)   # it was measured, so there is no guess
        self.assertIn('broadband_absorption', treatments)
        self.assertIn('diffusion', treatments)
        self.assertLessEqual({'slap_echo', 'flutter_echo'},
                             {item['issue'] for item in advice['physical_treatment_required']})

    def test_poor_clarity(self):
        _, found, treatments = self.advise(
            {'bands': band_map(.5, .5, .5), 'broadband': {'rt60_s': .5, 'c50_db': -2, 'c80_db': 1, 'd50_pct': 39}})
        self.assertEqual(set(found), {'poor_speech_clarity', 'muddy_music_clarity'})
        self.assertEqual(found['poor_speech_clarity']['evidence']['source'], 'measured')
        self.assertIn('broadband_absorption', treatments)

    def test_good_room_needs_nothing(self):
        advice, found, treatments = self.advise(band_map(.45, .4, .35))
        self.assertEqual((found, treatments, advice['estimated_result']), ({}, {}, None))
        self.assertIn('no treatment is needed', rd.format_report('treatment', {'advice': advice}))

    def test_estimated_effect_adds_up(self):
        advice, _, _ = self.advise(band_map(2.0, 2.0, 2.0))
        # The same calculation by hand at 1 kHz: panels and traps absorb everything there, diffusers 15%.
        bare = -math.expm1(-K * VOLUME / 2 / AREA)
        added = sum(item['area_m2'] * ((.15 if item['type'] == 'diffusion' else 1) - bare)
                    for item in advice['treatments'])
        row = next(row for row in advice['estimated_result']['bands'] if row['center_hz'] == 1000)
        self.assertEqual(row['before_rt60_s'], 2)
        self.near(row['sabine_rt60_s'], K * VOLUME / (K * VOLUME / 2 + added), .01)
        self.near(row['eyring_rt60_s'], K * VOLUME / (-AREA * math.log(1 - bare - added / AREA)), .01)

    def test_estimated_effect_is_a_chain_of_reductions(self):
        advice, _, _ = self.advise(band_map(2.0, 2.0, 2.0))
        result = advice['estimated_result']
        for formula in ('sabine', 'eyring'):
            for name, value in result['before'][formula].items():
                for item in advice['treatments']:
                    step = item['estimated_impact'][formula][name]
                    self.assertEqual(step['before_s'], value)
                    self.assertLessEqual(step['after_s'], value)
                    self.assertAlmostEqual(step['change_s'], step['after_s'] - step['before_s'], delta=.0002)
                    value = step['after_s']
                self.assertEqual(result['after'][formula][name], value)
                self.assertLess(value, result['before'][formula][name])
        self.assertLess(result['after']['eyring']['broadband_rt60_s'], .7)
        self.assertEqual(result['bands_still_above_target_hz'], [63])
        self.assertIn('63 Hz', ' '.join(advice['notes']))

    def test_without_dimensions_there_is_no_estimate(self):
        advice, _, _ = self.advise(band_map(2.0, 2.0, 2.0), room=False)
        self.assertIsNone(advice['estimated_result'])
        for item in advice['treatments']:
            self.assertEqual((item['area_m2'], item['estimated_impact']), (None, None))
        self.assertIn('Without room dimensions', ' '.join(advice['notes']))

    def test_safe_for_every_room_type_and_shape_of_decay(self):
        for room_type in rd.ROOM_TYPES:
            for surface in rd.SURFACES:
                with self.subTest(room_type=room_type, surface=surface):
                    self.advise(room_type=room_type, surface=surface)
            for times in ((3, 1, .3), (.1, .1, .1), (.3, 1, 3), (1, .3, .1), (.1, .5, .5)):
                for room in (True, False):
                    with self.subTest(room_type=room_type, times=times, room=room):
                        self.advise(band_map(*times), room=room, room_type=room_type)

    def test_very_short_decay_in_a_large_room(self):
        large = {'length_m': 50, 'width_m': 50, 'height_m': 50}
        advice = rd.recommend_treatments({'500': 0.02}, **large)
        self.assert_safe(advice)
        self.assertGreater(advice['estimated_result']['before']['eyring']['broadband_rt60_s'], 0)

    def test_a_room_with_too_many_modes_still_gets_advice(self):
        large = {'length_m': 50, 'width_m': 50, 'height_m': 50}
        with self.assertRaises(rd.RoomAcousticsError):
            rd.analyze_room_modes(*large.values(), max_freq_hz=rd.LOW_BANDS_HZ[-1] * math.sqrt(2), rt60_s=5)
        advice = rd.recommend_treatments({'125': 8, '250': 8, '500': 5, '1000': 5}, **large)
        self.assert_safe(advice)
        self.assertTrue(advice['treatments'])
        self.assertTrue(advice['dsp_cut_only_candidates'])
        self.assertTrue(all(cut['likely_modes_hz'] == [] for cut in advice['dsp_cut_only_candidates']))

    def test_refused(self):
        self.refused(rd.recommend_treatments)
        self.refused(rd.recommend_treatments, length_m=6)
        self.refused(rd.recommend_treatments, band_map(1, 1, 1), surface='concrete')
        self.refused(rd.recommend_treatments, band_map(1, 1, 1), surface='velvet', **ROOM, code='unknown_surface')
        self.refused(rd.recommend_treatments, [1, 2], code='invalid_profile')
        self.refused(rd.recommend_treatments, room_type='attic', **ROOM, code='unknown_room_type')


class Comparison(Base):
    BEFORE, AFTER = band_map(1.5, 1.2, 1.0), band_map(.75, .6, .5)

    def test_improvement(self):
        result = rd.compare_decay_profiles(self.BEFORE, self.AFTER)
        self.assertEqual(result['verdict'], 'improved')
        self.assertEqual([band['change_s'] for band in result['bands']], [-.75] * 3 + [-.6] * 2 + [-.5] * 3)
        self.assertTrue(all(band['change_pct'] == -50 for band in result['bands']))
        self.assertEqual(result['broadband'], {'before_s': 1.2, 'after_s': .6, 'change_s': -.6, 'change_pct': -50})
        old, new = exact_clarity(1.2), exact_clarity(.6)
        for name in old:
            self.assertGreater(result['clarity'][name]['change'], 0)
            self.assertAlmostEqual(result['clarity'][name]['change'], new[name] - old[name], delta=.002)
        self.assertIs(result['clarity']['measured'], False)
        compliance = result['compliance']
        # 250 Hz ends at 0.75 s, within its 0.77 s.
        self.assertEqual(compliance['bands_newly_compliant_hz'], list(BANDS))
        self.assertEqual(compliance['bands_regressed_hz'], [])
        self.assertEqual((compliance['compliant_before'], compliance['score_after']), (False, 100))
        self.assertAlmostEqual(compliance['score_change'], 100 - compliance['score_before'], delta=.05)

    def test_regression(self):
        result = rd.compare_decay_profiles(self.AFTER, self.BEFORE)
        self.assertEqual(result['verdict'], 'regressed')
        self.assertEqual(result['compliance']['bands_regressed_hz'], list(BANDS))
        self.assertEqual(result['compliance']['bands_newly_compliant_hz'], [])
        self.assertLess(result['clarity']['c50_db']['change'], 0)

    def test_mixed(self):
        result = rd.compare_decay_profiles(band_map(1.5, .5, .5), band_map(.7, .5, .1))
        self.assertEqual(result['verdict'], 'mixed')
        self.assertEqual(result['compliance']['bands_newly_compliant_hz'], [63, 125, 250])
        self.assertEqual(result['compliance']['bands_regressed_hz'], [2000, 4000, 8000])
        self.assertEqual(result['bass_ratio'], {'before': 3, 'after': 1.4, 'change': -1.6})
        self.assertEqual(result['treble_ratio'], {'before': 1, 'after': .2, 'change': -.8})

    def test_unchanged(self):
        result = rd.compare_decay_profiles(self.BEFORE, self.BEFORE)
        self.assertEqual(result['verdict'], 'unchanged')
        self.assertEqual(result['compliance']['score_change'], 0)

    def test_closer_without_reaching_the_target(self):
        result = rd.compare_decay_profiles({500: 3}, {500: 1.5})
        self.assertEqual((result['verdict'], result['compliance']['bands_newly_compliant_hz'],
                          result['compliance']['bands_closer_hz']), ('improved', [], [500]))

    def test_impulse_responses(self):
        old, new = ({'samples': impulse(rt60), 'sample_rate_hz': RATE} for rt60 in (1.2, .5))
        result = rd.compare_decay_profiles(old, new, room_type='living_room')
        self.assertEqual((result['room_type'], result['verdict']), ('living_room', 'improved'))
        self.assertIs(result['clarity']['measured'], True)
        self.assertAlmostEqual(result['broadband']['change_s'], -.7, delta=.005)
        self.assertAlmostEqual(result['clarity']['d50_pct']['change'],
                               exact_clarity(.5)['d50_pct'] - exact_clarity(1.2)['d50_pct'], delta=.1)

    def test_room_type_of_before_is_used_for_both(self):
        result = rd.compare_decay_profiles({'bands': {500: .38}, 'room_type': 'studio_control'},
                                           {'bands': {500: .38}, 'room_type': 'garage'})
        self.assertEqual(result['room_type'], 'studio_control')
        self.assertEqual(result['bands'][0]['status_after'], 'too_live')

    def test_only_common_bands(self):
        result = rd.compare_decay_profiles({125: 1, 500: 1}, {500: .5, 2000: .5})
        self.assertEqual([band['center_hz'] for band in result['bands']], [500])
        self.refused(rd.compare_decay_profiles, {125: 1}, {500: 1}, code='no_common_bands')

    def test_different_sources_are_noted(self):
        result = rd.compare_decay_profiles(rd.estimate_room_decay(6, 4, 3), self.AFTER)
        self.assertIn('Before is from room estimate', ' '.join(result['notes']))

    def test_input_is_not_changed(self):
        before = copy.deepcopy(self.BEFORE)
        rd.compare_decay_profiles(self.BEFORE, self.AFTER)
        rd.recommend_treatments(self.BEFORE)
        self.assertEqual(self.BEFORE, before)


class BadInput(Base):
    def test_samples(self):
        for value in (*BAD_NUMBERS, None):
            with self.subTest(str(value)[:9]):
                self.refused(rd.analyze_decay, [1, .5, value, .1], RATE, code='invalid_samples')
        for samples in ([], None, 'abc', {}, 4):
            self.refused(rd.analyze_decay, samples, RATE, code='invalid_samples')
        self.refused(rd.analyze_decay, [0.0] * 100, RATE, code='silent_impulse')
        self.refused(rd.analyze_decay, [1.0], RATE, code='no_decay')
        with mock.patch.object(rd, 'MAX_SAMPLES', 10):
            self.refused(rd.analyze_decay, [1.0] * 11, RATE, code='invalid_samples')

    def test_sample_rate(self):
        for rate in (*BAD_NUMBERS, None, 0, -8000, 7999, 384001):
            for function in (rd.analyze_impulse_response, rd.analyze_octave_bands, rd.detect_echoes, rd.analyze_decay,
                             rd.energy_decay_curve):
                with self.subTest(function=function.__name__, rate=str(rate)[:9]):
                    self.refused(function, [1.0, .5], rate)

    def test_band_values(self):
        for value in (*BAD_NUMBERS, -.5, 0, 31):
            with self.subTest(str(value)[:9]):
                self.refused(rd.analyze_band_rt60, {500: value}, code='invalid_profile')
                self.refused(rd.analyze_band_rt60, {500: {'rt60_s': value}}, code='invalid_profile')
                self.refused(rd.analyze_band_rt60, {500: .5}, broadband={'rt60_s': value}, code='invalid_profile')
        for value in (*BAD_NUMBERS, -1, 101):
            self.refused(rd.analyze_band_rt60, {500: {'rt60_s': .5, 'd50_pct': value}}, code='invalid_profile')

    def test_band_maps(self):
        for bands in ({}, None, [], 'x', {440: .5}, {'x': .5}, {True: .5}, {'nan': .5}, {'1k': .5, 1000: .5},
                      {500: None}, {500: {}}, {500: {'rt60_s': .5, 'confidence': 'sure'}},
                      {500: {'rt60_s': .5, 'rt60_metric': 'x'}}):
            with self.subTest(bands):
                self.refused(rd.analyze_band_rt60, bands, code='invalid_profile')

    def test_documents(self):
        for data in (None, [], 'x', 4, {}, {'hello': 1}, {'bands': [4]}, {'bands': [{'rt60_s': 1}]},
                     {'bands': [{'center_hz': 500, 'rt60_s': 1}] * 2}, {'bands': {'500': .5}, 'echoes': 4},
                     {'bands': {'500': .5}, 'echoes': {'reflections': [4]}},
                     {'bands': {'500': .5}, 'echoes': {'reflections': [{'delay_ms': math.nan, 'relative_db': 0}]}}):
            with self.subTest(data):
                self.refused(rd.load_profile, data, code='invalid_profile')
        self.refused(rd.load_profile, {'samples': [1, .5]}, code='invalid_samples')

    def test_theoretical_clarity_and_points(self):
        for value in (*BAD_NUMBERS, None, -1, 0):
            self.refused(rd.theoretical_clarity, value)
        self.refused(rd.energy_decay_curve, impulse(.4), RATE, points=1)


class CommandLine(Base):
    ROOM = ('--length', 6, '--width', 4, '--height', 3)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()

    def run_cli(self, *argv, status=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(['decay', *map(str, argv)])
            except SystemExit as stopped:
                code = stopped.code
        self.assertEqual(code, status, out.getvalue() + err.getvalue())
        self.assertNotIn('Traceback', err.getvalue())
        return out.getvalue(), err.getvalue()

    def json_cli(self, *argv, status=0):
        return json.loads(self.run_cli(*argv, '--json', status=status)[0])

    def file(self, name, value):
        path = self.base / name
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    def impulse_file(self):
        return self.file('impulse.json', {'samples': impulse(.8), 'sample_rate_hz': RATE})

    def bands_file(self, name='bands.json', times=(1.5, 1.2, 1.0)):
        return self.file(name, {'bands': {str(key): value for key, value in band_map(*times).items()}})

    def test_analyze_impulse(self):
        path = self.impulse_file()
        report = self.json_cli('analyze', '--input', path, '--room-type', 'workshop')
        self.assertIs(report['ok'], True)
        self.near(report['profile']['broadband']['rt60_s'], .8, .002)
        self.assertEqual(report['profile']['room_type'], 'workshop')
        text = self.run_cli('analyze', '--input', path)[0]
        for part in ('RT60: 0.80 s', 'high confidence', 'too live', 'C50 1.4 dB', 'Skipped', '4000 Hz',
                     'Slap echo risk: none', 'Never boost'):
            self.assertIn(part, text)

    def test_analyze_room_in_meters_and_feet(self):
        meters = self.json_cli('analyze', *self.ROOM, '--surface', 'concrete')['profile']
        self.assertEqual(meters, rd.estimate_room_decay(6, 4, 3, surface='concrete'))
        size = [value / .3048 for value in (6, 4, 3)]
        feet = self.json_cli('analyze', '--units', 'ft', '--length', size[0], '--width', size[1], '--height', size[2],
                             '--surface', 'concrete')['profile']
        self.assertEqual(feet, meters)
        self.assertIn('(19.7 ft)', self.run_cli('analyze', *self.ROOM)[0])

    def test_printed_profile_is_accepted_again(self):
        path = self.file('profile.json', self.json_cli('analyze', '--input', self.impulse_file()))
        self.near(self.json_cli('analyze', '--input', path)['profile']['broadband']['rt60_s'], .8, .002)
        self.assertIs(self.json_cli('treatment', '--input', path)['ok'], True)

    def test_compare(self):
        files = '--before', self.bands_file(), '--after', self.bands_file('after.json', (.75, .6, .5))
        result = self.json_cli('compare', *files)['comparison']
        self.assertEqual((result['verdict'], result['broadband']['change_s']), ('improved', -.6))
        text = self.run_cli('compare', *files)[0]
        for part in ('judged as garage: improved', '1.20 s -> 0.60 s (-0.60 s, -50%)', 'too live -> within target',
                     'Now within target: 63 Hz', 'C50'):
            self.assertIn(part, text)

    def test_treatment(self):
        advice = self.json_cli('treatment', '--input', self.bands_file(), *self.ROOM)['advice']
        self.assert_safe(advice)
        self.assertIsNotNone(advice['estimated_result'])
        text = self.run_cli('treatment', '--input', self.bands_file(), *self.ROOM)[0]
        self.assert_no_boost_text(text)
        for part in ('Nothing was applied', 'Corner bass traps', 'With EQ, cuts only:', 'Not with EQ:', '(Sabine)',
                     '-6 to 0 dB'):
            self.assertIn(part, text)
        self.assert_safe(self.json_cli('treatment', *self.ROOM, '--surface', 'concrete')['advice'])

    def test_unusable_files_are_status_1(self):
        for path, code in ((self.base / 'missing', 'file_unreadable'), (self.base, 'file_unreadable'),
                           (self.file('broken', '{"bands": '), 'invalid_file'), (self.file('empty', ''),
                                                                               'invalid_file')):
            for argv in (('analyze', '--input', path), ('treatment', '--input', path),
                         ('compare', '--before', path, '--after', self.bands_file()),
                         ('compare', '--before', self.bands_file(), '--after', path)):
                with self.subTest(code=code, argv=argv[:2]):
                    report = self.json_cli(*argv, status=1)
                    self.assertEqual((report['ok'], report['error']['code']), (False, code))
        out, err = self.run_cli('analyze', '--input', self.base / 'missing', status=1)
        self.assertEqual(out, '')
        self.assertIn('[file_unreadable]', err)

    def test_file_too_large(self):
        with mock.patch.object(rd, 'MAX_INPUT_BYTES', 10):
            report = self.json_cli('analyze', '--input', self.bands_file(), status=1)
        self.assertEqual(report['error']['code'], 'invalid_file')

    def test_refused_values_are_status_2(self):
        bands = self.bands_file()
        for argv, code in (
                (('analyze',), 'invalid_argument'), (('treatment',), 'invalid_argument'),
                (('analyze', '--length', 6), 'invalid_argument'),
                (('analyze', '--input', bands, *self.ROOM), 'invalid_argument'),
                (('treatment', '--input', bands, '--surface', 'concrete'), 'invalid_argument'),
                (('analyze', *self.ROOM[:4], '--height', 'nan'), 'invalid_argument'),
                (('analyze', *self.ROOM[:4], '--height', 0), 'invalid_argument'),
                (('analyze', *self.ROOM[:4], '--height', 'inf', '--units', 'ft'), 'invalid_argument'),
                (('analyze', '--input', self.file('shape', '[]')), 'invalid_profile'),
                (('analyze', '--input', self.file('negative', {'500': -1})), 'invalid_profile'),
                (('analyze', '--input', self.file('nan', '{"500": NaN}')), 'invalid_profile'),
                (('analyze', '--input', self.file('none', {'samples': [], 'sample_rate_hz': RATE})),
                 'invalid_samples'),
                (('analyze', '--input', self.file('rate', {'samples': [1, .5], 'sample_rate_hz': 10})),
                 'invalid_argument')):
            with self.subTest(argv):
                self.assertEqual(self.json_cli(*argv, status=2)['error']['code'], code)
        self.assertIn('[invalid_argument]', self.run_cli('analyze', status=2)[1])

    def test_usage_errors_are_status_2(self):
        for argv in ((), ('nothing',), ('compare',), ('compare', '--before', 'x'), ('analyze', '--len', 6),
                     ('analyze', '--length', 'x'), ('analyze', *self.ROOM, '--units', 'cm'),
                     ('analyze', *self.ROOM, '--surface', 'velvet'), ('treatment', *self.ROOM, '--room-type', 'attic')):
            with self.subTest(argv):
                self.run_cli(*argv, status=2)

    def test_help(self):
        self.assertIn('EQ is never raised', ' '.join(self.run_cli('--help')[0].split()))

    def test_choices_match_the_module(self):
        for room_type in rd.ROOM_TYPES:
            self.run_cli('analyze', *self.ROOM, '--room-type', room_type)
        for surface in rd.SURFACES:
            self.run_cli('analyze', *self.ROOM, '--surface', surface)

    def test_nothing_host_specific(self):
        path = self.bands_file()
        texts = [self.run_cli(*argv, *extra)[0] for extra in ((), ('--json',)) for argv in (
            ('analyze', '--input', path), ('compare', '--before', path, '--after', path),
            ('treatment', '--input', path, *self.ROOM))]
        texts.append(self.run_cli('analyze', '--input', self.base / 'missing', status=1)[1])
        texts += [(ROOT / name).read_text() for name in ('garage_audio/room_decay.py', 'tests/room_decay.py')]
        for text in texts:
            self.assertIsNone(HOST_SPECIFIC.search(text))
            self.assertNotIn(str(self.base), text)


if __name__ == '__main__':
    unittest.main()
