"""Shop noise floor, masking and hearing-safety exposure: the engine, its audit and its documentation.

Synthetic only: nothing here opens a sound device or a network socket. Run it with
PYTHONPATH=. python3 -B tests/noise_floor_advisor.py.
"""
import ast
import contextlib
import copy
import io
import itertools
import json
import math
import re
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import cli
from garage_audio import noise_floor_advisor as nf
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

PAGE = ROOT / 'docs/noise-floor-advisor.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '2', [2], {}, 10 ** 400, -10 ** 400)
BANDS = (63, 125, 250, 500, 1000, 2000, 4000, 8000)
FLOOR_CHECKS = ['tool_noise', 'niosh_dose', 'combined_level', 'noise_criterion', 'rumble', 'dynamic_range', 'masking']
SESSION_CHECKS = ['niosh_dose', 'tool_noise', 'segment_levels', 'hearing_protection', 'remaining_time']
GAIN = re.compile(r'trim|gain|boost|cut|volume|^recommended_.*_db$')

# Published NC curves, typed in here on their own.
CURVES = {
    15: (47, 36, 29, 22, 17, 14, 12, 11), 20: (51, 40, 33, 26, 22, 19, 17, 16), 25: (54, 44, 37, 31, 27, 24, 22, 21),
    30: (57, 48, 41, 35, 31, 29, 28, 27), 35: (60, 52, 45, 40, 36, 34, 33, 32), 40: (64, 56, 50, 45, 41, 39, 38, 37),
    45: (67, 60, 54, 49, 46, 44, 43, 42), 50: (71, 64, 58, 54, 51, 49, 48, 47), 55: (74, 67, 62, 58, 56, 54, 53, 52),
    60: (77, 71, 67, 63, 61, 59, 58, 57), 65: (80, 75, 71, 68, 66, 64, 63, 62), 70: (83, 79, 75, 72, 71, 70, 69, 68),
}
PRESETS = {     # dBA, dBC, status with music of 75 dBA for an hour
    'idle_garage': (40.5, 52.6, 'pass'), 'mini_split_hvac': (48.1, 62.7, 'pass'), 'box_fan': (59.0, 65.0, 'pass'),
    'open_bay_street': (61.9, 73.5, 'warn'), 'dust_collector': (86.7, 90.0, 'fail'),
    'air_compressor': (84.6, 90.8, 'fail'), 'table_saw': (98.4, 97.5, 'fail'),
}
LOUD = ('dust_collector', 'air_compressor', 'table_saw')


def floor(ambient=None, **more):
    return nf.evaluate_noise_floor({'ambient_dba': ambient, **more})


def bands(levels, **more):
    return nf.evaluate_noise_floor({'octave_bands_db': levels, **more})


def session(*segments, **more):
    return nf.compute_session_exposure({'segments': list(segments), **more})


def part(minutes, level=40, **more):
    return {'minutes': minutes, 'level_dba': level, **more}


def add(*levels):
    return 10 * math.log10(sum(10 ** (level / 10) for level in levels))


def allowed(level):
    return 480 / 2 ** ((level - 85) / 3)


def weights():
    """A and C weighting from the pole frequencies of IEC 61672-1, at the exact octave centres."""
    def a_curve(f):
        return (12194 ** 2 * f ** 4 / ((f * f + 20.6 ** 2) * (f * f + 12194 ** 2)
                                       * math.sqrt((f * f + 107.7 ** 2) * (f * f + 737.9 ** 2))))

    def c_curve(f):
        return 12194 ** 2 * f * f / ((f * f + 20.6 ** 2) * (f * f + 12194 ** 2))
    centres = [1000 * 10 ** (0.3 * step) for step in range(-4, 4)]
    return [[20 * math.log10(curve(f) / curve(1000)) for f in centres] for curve in (a_curve, c_curve)]


def check(report, name):
    return next(item['status'] for item in report['checks'] if item['name'] == name)


def advice(report):
    return ' '.join(report['recommendations'])


def nodes(value, key=None):
    yield key, value
    if isinstance(value, dict):
        for name, item in value.items():
            yield from nodes(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from nodes(item, key)


def change(report, path, value):
    """A copy of a report with one value replaced; ``path`` is a tuple of keys and indexes."""
    report = copy.deepcopy(report)
    target = report
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return report


class Base(unittest.TestCase):
    def refused(self, call, *args, code=None):
        with self.assertRaises(nf.NoiseFloorAdvisorError) as caught:
            call(*args)
        if code:
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(nf.error_payload(caught.exception),
                         {'code': caught.exception.code, 'message': caught.exception.message})
        self.assertIsInstance(caught.exception, ValueError)

    def harmless(self, report):
        """Flags false, no boost, finite plain JSON, and a status that agrees with the checks."""
        for key, value in nodes(report):
            if key in ('applied', 'live_sound_changed'):
                self.assertIs(value, False)
            if key and GAIN.search(key) and type(value) in (int, float):
                self.assertLessEqual(value, 0, key)
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        states = {item['status'] for item in report['checks']}
        self.assertEqual(report['status'], next(name for name in ('fail', 'warn', 'pass') if name in states))
        self.assertEqual(report['ok'], report['status'] != 'fail')
        self.assertEqual(bool(report['violations']), report['status'] == 'fail')
        # Playing louder is only ever mentioned to rule it out.
        for text in report['recommendations']:
            for sentence in re.split(r'[.;:] ', text):
                if re.search(r'louder|turn .*up|raise|increase|boost', sentence, re.IGNORECASE):
                    self.assertRegex(sentence, r'(?i)\b(never|not)\b')


class LevelTest(Base):
    def test_two_equal_levels(self):
        for level in (30, 40, 75, 82):
            report = floor(level, target_listening_dba=level)
            self.assertAlmostEqual(report['combined_leq_dba'], level + 3.0103, places=4)

    def test_weighting(self):
        a_curve, c_curve = weights()
        for index in range(8):
            levels = [0] * 8
            levels[index] = 120
            report = bands(levels)
            self.assertAlmostEqual(report['ambient_dba'], 120 + a_curve[index], delta=0.06)
            self.assertAlmostEqual(report['ambient_dbc'], 120 + c_curve[index], delta=0.06)

    def test_weighted_sum(self):
        # By hand: 70 - 26.2 = 43.8, 60 - 0 = 60 and 57 + 1.0 = 58 dBA; 69.2, 60 and 56.2 dBC.
        report = bands([70, 0, 0, 0, 60, 0, 57, 0])
        self.assertAlmostEqual(report['ambient_dba'], add(43.8, 60, 58), places=3)
        self.assertAlmostEqual(report['ambient_dbc'], add(69.2, 60, 56.2), places=3)

    def test_list_and_object_are_the_same(self):
        levels = [50, 51, 52, 53, 54, 55, 56, 57]
        by_name = dict(zip(map(str, BANDS), levels))
        self.assertEqual(bands(levels), bands(by_name))
        self.assertEqual(bands(levels), bands(dict(reversed(by_name.items()))))
        self.assertEqual(bands(tuple(levels))['octave_bands_db'], by_name)

    def test_a_measured_c_level_wins(self):
        report = bands([50] * 8, ambient_dbc=80)
        self.assertEqual(report['ambient_dbc'], 80)
        self.assertAlmostEqual(report['c_minus_a_db'], 80 - report['ambient_dba'], places=5)


class NoiseCriterionTest(Base):
    def test_every_curve_rates_as_itself(self):
        for rating, curve in CURVES.items():
            nc = bands(curve)['nc']
            self.assertEqual((nc['rating'], nc['label'], nc['range']), (rating, f'NC-{rating}', 'rated'))

    def test_between_the_curves(self):
        for (low, start), (_, end) in itertools.pairwise(CURVES.items()):
            for step in range(1, 5):
                levels = [one + (other - one) * step / 5 for one, other in zip(start, end)]
                self.assertEqual(bands(levels)['nc']['rating'], low + step)
                # A little more in one band is the next whole number.
                self.assertEqual(bands([levels[0] + 0.01, *levels[1:]])['nc']['rating'], low + step + 1)

    def test_one_band_governs(self):
        for index, band in enumerate(BANDS):
            for rating, curve in list(CURVES.items())[1:]:
                levels = list(CURVES[15])
                levels[index] = curve[index]
                nc = bands(levels)['nc']
                self.assertEqual((nc['rating'], nc['governing_band_hz']), (rating, band))

    def test_no_band_exceeds_the_rated_curve(self):
        def curve(rating, index):
            low = min(rating // 5 * 5, 65)
            return CURVES[low][index] + (CURVES[low + 5][index] - CURVES[low][index]) * (rating - low) / 5
        for preset in ('idle_garage', 'mini_split_hvac', 'box_fan', 'open_bay_street'):
            report = nf.evaluate_noise_floor({'preset': preset})
            levels = report['octave_bands_db'].values()
            lowest = next(rating for rating in range(15, 71)
                          if all(level <= curve(rating, index) + 1e-9 for index, level in enumerate(levels)))
            self.assertEqual(report['nc']['rating'], lowest)

    def test_outside_of_the_table(self):
        quiet = bands([level - 1 for level in CURVES[15]])['nc']
        self.assertEqual((quiet['rating'], quiet['label'], quiet['range']), (None, 'below NC-15', 'below'))
        loud = bands([*CURVES[70][:3], 72.1, *CURVES[70][4:]])['nc']
        self.assertEqual(loud, {'rating': None, 'label': 'above NC-70', 'range': 'above', 'governing_band_hz': 500})
        self.assertEqual(bands([0] * 8)['nc']['range'], 'below')
        self.assertEqual(bands([140] * 8)['nc']['range'], 'above')

    def test_no_rating_without_bands(self):
        report = floor(50)
        self.assertEqual(set(report['nc'].values()), {None})
        self.assertEqual(check(report, 'noise_criterion'), 'skipped')
        self.assertIsNone(report['octave_bands_db'])
        self.assertIsNone(report['masking_margins'])


class MaskingTest(Base):
    def test_rumble(self):
        for difference, status in ((-3, 'pass'), (0, 'pass'), (20, 'pass'), (20.1, 'warn'), (40, 'warn')):
            report = floor(45, ambient_dbc=45 + difference)
            self.assertAlmostEqual(report['c_minus_a_db'], difference, places=5)
            self.assertEqual(check(report, 'rumble'), status)
            self.assertEqual('rumble' in ' '.join(report['warnings']), status == 'warn')
        # 80 dB at 63 Hz alone: 79.2 dBC against 53.8 dBA.
        report = bands([80, 0, 0, 0, 0, 0, 0, 0])
        self.assertAlmostEqual(report['c_minus_a_db'], 25.4, places=2)
        self.assertEqual(check(report, 'rumble'), 'warn')
        self.assertIsNone(floor(45)['c_minus_a_db'])
        self.assertEqual(check(floor(45), 'rumble'), 'skipped')

    def test_dynamic_range(self):
        for ambient, ceiling, window, status in ((40, 85, 45, 'pass'), (65, 85, 20, 'pass'), (65.1, 85, 19.9, 'warn'),
                                                 (60, 75, 15, 'warn'), (75, 75, 0, 'warn'), (79, 75, -4, 'warn')):
            report = floor(ambient, safe_ceiling_dba=ceiling)
            self.assertAlmostEqual(report['dynamic_range_window_db'], window, places=5)
            self.assertEqual(check(report, 'dynamic_range'), status)

    def test_margins(self):
        levels = [70, 65, 60.1, 50, 40, 30, 20, 80]
        report = bands(levels, target_listening_dba=70)
        self.assertEqual([row['frequency_hz'] for row in report['masking_margins']], list(BANDS))
        for row, level in zip(report['masking_margins'], levels):
            self.assertEqual(row['ambient_db'], level)
            self.assertAlmostEqual(row['margin_db'], 70 - level, places=5)
            self.assertIs(row['masked'], 70 - level < 10)
        self.assertEqual(check(report, 'masking'), 'warn')
        self.assertIn('63, 125, 250, 8000 Hz', ' '.join(report['warnings']))
        self.assertIn('do not play louder', advice(report))

    def test_broadband_margin(self):
        for ambient, status in ((40, 'pass'), (65, 'pass'), (65.1, 'warn'), (75, 'warn'), (79, 'warn')):
            report = floor(ambient, target_listening_dba=75)
            self.assertAlmostEqual(report['broadband_margin_db'], 75 - ambient, places=5)
            self.assertEqual(check(report, 'masking'), status)


class DoseTest(Base):
    def test_allowed_time(self):
        # The noise is 100 dB below the music here, so the music is the combined level.
        for level, minutes in ((79, 1920), (82, 960), (85, 480), (88, 240), (91, 120), (94, 60), (97, 30), (100, 15),
                               (103, 7.5), (106, 3.75)):
            report = floor(0, target_listening_dba=level, session_minutes=60)
            self.assertAlmostEqual(report['niosh_allowed_minutes'], minutes, places=3)
            self.assertAlmostEqual(report['dose_pct'], 100 * 60 / minutes, places=3)

    def test_eight_hours_at_the_limit(self):
        report = session(part(480, 85))
        self.assertEqual((report['dose_pct'], report['twa_dba']), (100, 85))
        self.assertEqual(session(part(240, 88))['dose_pct'], 100)
        self.assertEqual(session(part(240, 85))['dose_pct'], 50)
        self.assertEqual(session(part(960, 82))['dose_pct'], 100)

    def test_noise_and_music_together(self):
        for ambient, target, minutes in ((60, 75, 60), (79, 79, 240), (75, 90, 45), (84, 84, 100)):
            report = floor(ambient, target_listening_dba=target, session_minutes=minutes)
            level = add(ambient, target)
            self.assertAlmostEqual(report['combined_leq_dba'], level, places=5)
            self.assertAlmostEqual(report['niosh_allowed_minutes'], allowed(level), places=3)
            self.assertAlmostEqual(report['dose_pct'], 100 * minutes / allowed(level), places=3)
            left = max(0, allowed(level) - minutes)
            self.assertAlmostEqual(report['remaining_safe_minutes'], left, places=3)
            playback = 0 if report['pause_music_recommended'] else min(left, 240 - minutes)
            self.assertAlmostEqual(report['remaining_playback_minutes'], playback, places=3)

    def test_highest_level_for_the_session(self):
        for minutes, level in ((240, 88), (120, 91), (60, 94), (30, 97), (15, 100), (0.001, 140)):
            self.assertAlmostEqual(floor(40, session_minutes=minutes)['max_leq_for_session_dba'], level, places=5)

    def test_the_cap_of_four_hours(self):
        self.assertEqual(floor(40, session_minutes=240)['remaining_playback_minutes'], 0)
        for minutes in (240.001, 241, 480, 1e9, INF, 10 ** 400):
            self.refused(nf.evaluate_noise_floor, {'ambient_dba': 40, 'session_minutes': minutes})
        self.refused(nf.evaluate_noise_floor, {'ambient_dba': 40, 'session_minutes': 241}, code='too_long')


class VerdictTest(Base):
    def test_dose(self):
        for minutes, status in ((119, 'pass'), (121, 'fail')):
            report = floor(0, target_listening_dba=91, session_minutes=minutes)
            self.assertEqual(check(report, 'niosh_dose'), status)
            self.assertIs(report['ok'], status == 'pass')
            self.assertIs(report['hearing_protection_recommended'], True)

    def test_combined_level(self):
        for target, status in ((84.9, 'pass'), (85, 'warn'), (90, 'warn')):
            report = floor(0, target_listening_dba=target)
            self.assertEqual((check(report, 'combined_level'), report['status']), (status, status))
            self.assertIs(report['hearing_protection_recommended'], status == 'warn')
        report = floor(40, target_listening_dba=78, safe_ceiling_dba=75)
        self.assertEqual(check(report, 'combined_level'), 'warn')
        self.assertIs(report['hearing_protection_recommended'], False)

    def test_loud_tools(self):
        for ambient, loud in ((79.99, False), (80, True), (95, True), (140, True)):
            for target in (30, 75, 110):
                report = floor(ambient, target_listening_dba=target, session_minutes=1)
                self.harmless(report)
                self.assertEqual(check(report, 'tool_noise'), 'fail' if loud else 'pass')
                if loud:
                    self.assertEqual((report['status'], report['recommended_trim_db']), ('fail', -60))
                    self.assertIs(report['pause_music_recommended'], True)
                    self.assertIs(report['hearing_protection_recommended'], True)
                    for text in ('Pause the music', 'wear hearing protection', 'Never turn the speakers up'):
                        self.assertIn(text, advice(report))

    def test_f05_a_pause_leaves_no_playback_and_no_limiter_advice(self):
        # Loud tools, and noise that leaves no room below a low ceiling.
        for ambient, more in ((85, {'target_listening_dba': 75, 'session_minutes': 60}), (80, {}),
                              (75, {'safe_ceiling_dba': 70})):
            with self.subTest(ambient=ambient):
                report = floor(ambient, **more)
                self.assertIs(report['pause_music_recommended'], True)
                self.assertEqual(report['remaining_playback_minutes'], 0)
                self.assertGreater(report['remaining_safe_minutes'], 0)     # of the noise dose, not of music
                self.assertNotIn('limiter', advice(report))
                self.assertIn('Pause the music', advice(report))
                self.assertIs(nf.audit_noise_plan(report)['ok'], True)
                claimed = nf.audit_noise_plan(change(report, ('remaining_playback_minutes',), 180.0))
                self.assertIs(claimed['ok'], False)
        report = floor(60, target_listening_dba=88)
        self.assertIs(report['pause_music_recommended'], False)
        self.assertGreater(report['remaining_playback_minutes'], 0)
        self.assertIn('limiter', advice(report))

    def test_the_trim_is_enough_and_not_more(self):
        for ambient, target, minutes, ceiling in itertools.product((30, 60, 74, 79.9), (60, 75, 88, 110), (30, 240),
                                                                   (70, 80, 85)):
            with self.subTest(ambient=ambient, target=target, minutes=minutes, ceiling=ceiling):
                report = floor(ambient, target_listening_dba=target, session_minutes=minutes, safe_ceiling_dba=ceiling)
                self.harmless(report)
                trim, highest = report['recommended_trim_db'], min(ceiling, 85 + 3 * math.log2(480 / minutes))
                if ambient >= highest:
                    self.assertEqual((trim, report['pause_music_recommended']), (-60, True))
                    self.assertIn('Pause the music', advice(report))
                    continue
                self.assertLessEqual(add(ambient, target + trim), highest + 1e-5)
                if trim:
                    self.assertGreater(add(ambient, target + trim + 0.11), highest)

    def test_known_trim(self):
        report = floor(55, target_listening_dba=88, session_minutes=120)
        self.assertEqual((report['status'], report['recommended_trim_db']), ('warn', -3.1))
        self.assertIn('Lower the playback by at least 3.1 dB', advice(report))
        self.assertEqual(floor(40)['recommended_trim_db'], 0)

    def test_defaults(self):
        report = floor(40)
        self.assertEqual((report['target_listening_dba'], report['session_minutes'], report['safe_ceiling_dba']),
                         (75, 60, 85))
        self.assertEqual(report, floor(40, preset=None, octave_bands_db=None, target_listening_dba=None))
        self.assertEqual([item['name'] for item in report['checks']], FLOOR_CHECKS)

    def test_inputs_are_not_changed(self):
        for call, payload in ((nf.evaluate_noise_floor, {'octave_bands_db': [50] * 8, 'ambient_dbc': 60}),
                              (nf.compute_session_exposure, {'segments': [part(10), {'minutes': 5, 'preset': 'box_fan'}],
                                                             'hearing_protection_nrr': 20})):
            before = copy.deepcopy(payload)
            report = call(payload)
            self.assertEqual(payload, before)
            self.assertEqual(call(report['inputs']), report)
            kept = copy.deepcopy(report)
            nf.audit_noise_plan(report)
            self.assertEqual(report, kept)


class PresetTest(Base):
    def test_presets(self):
        self.assertEqual({item['preset'] for item in nf.noise_presets()}, set(PRESETS))
        a_curve, c_curve = weights()
        for item in nf.noise_presets():
            name = item['preset']
            with self.subTest(name):
                report = nf.evaluate_noise_floor({'preset': name})
                self.harmless(report)
                level_a, level_c, status = PRESETS[name]
                levels = item['octave_bands_db'].values()
                self.assertEqual(list(item['octave_bands_db']), [str(band) for band in BANDS])
                self.assertAlmostEqual(report['ambient_dba'], level_a, delta=0.051)
                self.assertAlmostEqual(report['ambient_dbc'], level_c, delta=0.051)
                self.assertAlmostEqual(item['ambient_dba'], add(*map(sum, zip(levels, a_curve))), delta=0.06)
                self.assertAlmostEqual(item['ambient_dbc'], add(*map(sum, zip(levels, c_curve))), delta=0.06)
                self.assertEqual((item['ambient_dba'], item['ambient_dbc'], item['octave_bands_db']),
                                 (report['ambient_dba'], report['ambient_dbc'], report['octave_bands_db']))
                self.assertEqual(report['status'], status)
                self.assertIs(report['pause_music_recommended'], name in LOUD)
                self.assertIs(item['estimate'], True)
                self.assertIs(report['ambient_is_estimate'], True)
                self.assertIn('sound level meter', advice(report))

    def test_the_list_is_a_copy(self):
        nf.noise_presets()[0]['octave_bands_db']['63'] = 0
        self.assertEqual(nf.noise_presets()[0]['octave_bands_db']['63'], 52)


class SessionTest(Base):
    def test_a_day_in_the_shop(self):
        report = session({'minutes': 30, 'preset': 'dust_collector', 'label': 'collector'},
                         part(90, 44, music_dba=75), {'minutes': 15, 'preset': 'air_compressor'})
        self.harmless(report)
        levels = 86.719184, add(44, 75), 84.558204
        doses = [100 * minutes / allowed(level) for minutes, level in zip((30, 90, 15), levels)]
        for segment, level, dose in zip(report['segments'], levels, doses, strict=True):
            self.assertAlmostEqual(segment['level_dba'], level, places=5)
            self.assertAlmostEqual(segment['dose_pct'], dose, places=4)
            self.assertAlmostEqual(segment['niosh_allowed_minutes'], allowed(level), places=3)
            self.assertEqual(segment['recommended_trim_db'], 0)
        self.assertAlmostEqual(report['dose_pct'], sum(doses), places=4)
        self.assertEqual(report['protected_dose_pct'], report['dose_pct'])
        self.assertAlmostEqual(report['twa_dba'], 85 + 3 * math.log2(sum(doses) / 100), places=4)
        self.assertEqual((report['total_minutes'], report['music_minutes'], report['status']), (135, 90, 'fail'))
        energy = sum(minutes * 10 ** (level / 10) for minutes, level in zip((30, 90, 15), levels)) / 135
        self.assertAlmostEqual(report['average_level_dba'], 10 * math.log10(energy), places=4)
        self.assertEqual([item['label'] for item in report['segments']], ['collector', 'segment 2', 'segment 3'])
        self.assertEqual([item['name'] for item in report['checks']], SESSION_CHECKS)
        self.assertEqual(check(report, 'hearing_protection'), 'skipped')

    def test_twa(self):
        for level, minutes, average in ((85, 480, 85), (88, 240, 85), (94, 480, 94), (85, 240, 82), (91, 60, 82)):
            self.assertAlmostEqual(session(part(minutes, level))['twa_dba'], average, places=5)
        self.assertEqual(session(part(0.001, 0))['twa_dba'], 0)

    def test_dose_is_the_sum(self):
        report = session(part(60, 91), part(30, 94), part(5, 100))         # 50 + 50 + 33.3 %
        self.assertAlmostEqual(report['dose_pct'], 400 / 3, places=4)
        self.assertEqual(check(report, 'niosh_dose'), 'fail')
        self.assertEqual(report['remaining_safe_minutes'], 0)
        self.assertEqual(report['remaining_limited_by'], 'dose')
        self.assertIn('Play no more music today', advice(report))

    def test_derating(self):
        for nrr, reduction in ((0, 0), (5, 0), (7, 0), (8, 0.5), (21, 7), (27, 10), (33, 13), (40, 16.5)):
            report = session(part(60, 90, hearing_protection_nrr=nrr))
            segment = report['segments'][0]
            self.assertEqual(segment['protection_derated_db'], reduction)
            self.assertEqual(segment['protected_level_dba'], 90 - reduction)
            self.assertAlmostEqual(segment['protected_dose_pct'], 100 * 60 / allowed(90 - reduction), places=4)
            self.assertAlmostEqual(segment['dose_pct'], 100 * 60 / allowed(90), places=4)
            self.assertAlmostEqual(report['protected_twa_dba'], report['twa_dba'] - reduction, places=3)
            self.assertEqual(check(report, 'hearing_protection'), 'pass' if nrr > 7 else 'warn')
            self.assertEqual(check(report, 'tool_noise'), 'fail' if 90 - reduction >= 80 else 'pass')
            self.assertIs(report['hearing_protection_recommended'], True)

    def test_default_protection(self):
        report = session(part(10, 90), part(10, 90, hearing_protection_nrr=0), hearing_protection_nrr=27)
        self.assertEqual([item['protected_level_dba'] for item in report['segments']], [80, 90])

    def test_only_safe_with_protection(self):
        report = session(part(120, 92, hearing_protection_nrr=33))
        self.assertAlmostEqual(report['dose_pct'], 100 * 120 / (480 / 2 ** (7 / 3)), places=4)
        self.assertEqual(report['protected_dose_pct'], 6.25)
        self.assertEqual((report['status'], report['pause_music_recommended']), ('warn', False))
        self.assertIn('Without the hearing protection', ' '.join(report['warnings']))

    def test_remaining_minutes(self):
        for segments, target, limits, by in (
                ([part(60, 40, music_dba=70)], 75, (None, 180, 420), 'playback_cap'),
                ([part(400, 40)], 75, (None, 240, 80), 'niosh_day'),
                ([part(240, 85)], 91, (60, 240, 240), 'dose'),
                ([part(500, 40)], 75, (None, 240, 0), 'niosh_day'),
                ([part(240, 40, music_dba=60)], 75, (None, 0, 240), 'playback_cap')):
            report = session(*segments, target_spl_dba=target)
            self.harmless(report)
            found = report['remaining_limits_minutes']
            dose = allowed(target) * (1 - report['protected_dose_pct'] / 100)
            if limits[0] is not None:
                self.assertAlmostEqual(dose, limits[0], places=5)
            self.assertAlmostEqual(found['dose'], dose, places=3)
            self.assertEqual((found['playback_cap'], found['niosh_day']), limits[1:])
            self.assertAlmostEqual(report['remaining_safe_minutes'], min(dose, *limits[1:]), places=3)
            self.assertEqual(report['remaining_limited_by'], by)

    def test_trims(self):
        report = session(part(10, 60, music_dba=75), part(10, 60, music_dba=90), part(10, 40, music_dba=88))
        trims = [item['recommended_trim_db'] for item in report['segments']]
        self.assertEqual(trims, [0, -5.1, -3.1])
        self.assertEqual((report['recommended_trim_db'], report['pause_music_recommended']), (-5.1, False))
        report = session({'minutes': 10, 'preset': 'table_saw', 'music_dba': 80})
        self.assertEqual((report['recommended_trim_db'], report['pause_music_recommended']), (-60, True))
        self.assertIn('Never turn the speakers up', advice(report))

    def test_the_cap_of_four_hours(self):
        self.assertEqual(session(*[part(80, 40, music_dba=60)] * 3)['music_minutes'], 240)
        # Many short segments add up to exactly 240.
        self.assertEqual(session(*[part(7.5, 40, music_dba=60)] * 32)['music_minutes'], 240)
        for segments in ([part(240.01, 40, music_dba=60)], [part(121, 40, music_dba=60)] * 2):
            self.refused(nf.compute_session_exposure, {'segments': segments}, code='too_long')
        self.assertEqual(session(part(720), part(240, music_dba=60))['total_minutes'], 960)
        for segments in ([part(961)], [part(481)] * 2):
            self.refused(nf.compute_session_exposure, {'segments': segments}, code='too_long')


class ValidationTest(Base):
    def test_not_a_payload(self):
        for call in (nf.evaluate_noise_floor, nf.compute_session_exposure):
            for payload in (None, [], (), 'x', 1, True, NAN, {1: 2}, {'note': 1}, {'applied': True}):
                with self.subTest(call=call.__name__, payload=payload):
                    self.refused(call, payload)
            self.refused(call, {}, code='missing_field')
            self.refused(call, {'note': None}, code='unknown_field')

    def test_a_key_too_large_to_name(self):
        # An int key of more than 4300 digits cannot become text; it is still refused as an unknown field.
        for call in (nf.evaluate_noise_floor, nf.compute_session_exposure):
            for payload in ({10 ** 5000: 1, 'ambient_dba': 40}, {'ambient_dba': 40, 10 ** 5000: 1}):
                with self.subTest(call=call.__name__):
                    self.refused(call, payload, code='unknown_field')
        report = nf.evaluate_noise_floor({'preset': 'box_fan'})
        self.assertIs(nf.audit_noise_plan({**report, 10 ** 5000: 1})['ok'], False)

    def test_floor_numbers(self):
        limits = {'ambient_dba': (0, 140), 'target_listening_dba': (30, 110), 'safe_ceiling_dba': (30, 85),
                  'ambient_dbc': (0, 140)}
        for name, (low, high) in limits.items():
            for value in (*NOT_NUMBERS, low - 0.01, high + 0.01):
                with self.subTest(name=name, value=str(value)[:20]):
                    self.refused(nf.evaluate_noise_floor, {'ambient_dba': 40, name: value}, code='invalid_argument')
        for value in (*NOT_NUMBERS, 0, -1, -0.0, 0.0009):
            self.refused(nf.evaluate_noise_floor, {'ambient_dba': 40, 'session_minutes': value})

    def test_the_source_of_the_noise(self):
        sources = {'preset': 'box_fan', 'octave_bands_db': [50] * 8, 'ambient_dba': 50}
        for count in (2, 3):
            for names in itertools.combinations(sources, count):
                self.refused(nf.evaluate_noise_floor, {name: sources[name] for name in names},
                             code='conflicting_fields')
        self.refused(nf.evaluate_noise_floor, {'target_listening_dba': 75}, code='missing_field')
        self.refused(nf.evaluate_noise_floor, dict.fromkeys(sources), code='missing_field')
        for value in ('', 'Box_fan', 'jet', 1, True, [], {}, ['box_fan']):
            self.refused(nf.evaluate_noise_floor, {'preset': value})
            self.refused(nf.compute_session_exposure, {'segments': [{'minutes': 1, 'preset': value}]})

    def test_octave_bands(self):
        good = dict.fromkeys(map(str, BANDS), 50)
        for value in ([], [50] * 7, [50] * 9, '50505050', 50, {}, {**good, '31.5': 50}, {**good, 63: 50},
                      dict.fromkeys(BANDS, 50), {**good, '63': None}, [None] * 8,
                      {key: 50 for key in good if key != '250'},
                      *([50] * 7 + [bad] for bad in (*NOT_NUMBERS, -0.1, 140.1))):
            with self.subTest(str(value)[:60]):
                self.refused(nf.evaluate_noise_floor, {'octave_bands_db': value})
                self.refused(nf.compute_session_exposure, {'segments': [{'minutes': 1, 'octave_bands_db': value}]})

    def test_impossible_c_level(self):
        self.assertEqual(floor(70, ambient_dbc=67)['c_minus_a_db'], -3)
        self.refused(nf.evaluate_noise_floor, {'ambient_dba': 70, 'ambient_dbc': 66.9})
        measured = bands([60] * 8)['ambient_dbc']
        self.harmless(bands([60] * 8, ambient_dbc=measured - 2.9))
        self.refused(nf.evaluate_noise_floor, {'octave_bands_db': [60] * 8, 'ambient_dbc': measured - 3.1})
        self.refused(nf.evaluate_noise_floor, {'preset': 'box_fan', 'ambient_dbc': 65}, code='conflicting_fields')

    def test_segments(self):
        for value in ([], {}, 'x', 1, [None], [[]], [1], [{}], [part(1)] * 33, [{'minutes': 1}], [{'level_dba': 50}],
                      [part(1, preset='box_fan')], [part(1, note=1)], [part(1), part(0)],
                      [part(1, ambient_dba=50)]):
            with self.subTest(str(value)[:60]):
                self.refused(nf.compute_session_exposure, {'segments': value})
        for name, low, high in (('minutes', 0, 960), ('level_dba', 0, 140), ('music_dba', 0, 140),
                                ('hearing_protection_nrr', 0, 40)):
            for value in (*NOT_NUMBERS, low - 0.01, high + 0.01):
                with self.subTest(name=name, value=str(value)[:20]):
                    self.refused(nf.compute_session_exposure, {'segments': [part(1) | {name: value}]})
        for value in ('', 'x' * 65, 'a\nb', '\x00', 1, True, [], {}):
            self.refused(nf.compute_session_exposure, {'segments': [part(1, label=value)]})

    def test_session_numbers(self):
        for name, low, high in (('target_spl_dba', 30, 110), ('hearing_protection_nrr', 0, 40)):
            for value in (*NOT_NUMBERS, low - 0.01, high + 0.01):
                self.refused(nf.compute_session_exposure, {'segments': [part(1)], name: value})

    def test_the_limits_are_accepted(self):
        for ambient, target, minutes in itertools.product((0, 140), (30, 110), (0.001, 240)):
            self.harmless(floor(ambient, target_listening_dba=target, session_minutes=minutes, safe_ceiling_dba=30))
        for level in (0, 140):
            self.harmless(bands([level] * 8))
            self.harmless(session(part(240, level, music_dba=level, hearing_protection_nrr=40), target_spl_dba=110))


class AuditTest(Base):
    @classmethod
    def setUpClass(cls):
        cls.quiet = nf.evaluate_noise_floor({'preset': 'idle_garage'})
        cls.street = nf.evaluate_noise_floor({'preset': 'open_bay_street'})
        cls.trimmed = floor(55, target_listening_dba=88, session_minutes=120)
        cls.saw = nf.evaluate_noise_floor({'preset': 'table_saw'})
        cls.day = session({'minutes': 30, 'preset': 'dust_collector'}, part(90, 44, music_dba=75))
        cls.protected = session(part(120, 92, hearing_protection_nrr=33), part(60, 45, music_dba=90))
        cls.calm = session(part(60, 40, music_dba=70))
        cls.genuine = (cls.quiet, cls.street, cls.trimmed, cls.saw, cls.day, cls.protected, cls.calm,
                       bands([80, 0, 0, 0, 0, 0, 0, 0], ambient_dbc=85))

    def rejected(self, result, name=None):
        """The audit fails, in the check ``name`` if given."""
        audit = nf.audit_noise_plan(result)
        self.harmless(audit)
        self.assertEqual([item['name'] for item in audit['checks']], list(nf.AUDIT_CHECKS))
        self.assertIs(audit['ok'], False)
        if name:
            self.assertEqual(check(audit, name), 'fail')
        return audit

    def test_genuine_results(self):
        self.assertEqual({report['status'] for report in self.genuine}, {'pass', 'warn', 'fail'})
        for report in self.genuine:
            for result in (report, json.loads(json.dumps(report))):
                audit = nf.audit_noise_plan(result)
                self.harmless(audit)
                self.assertIs(audit['ok'], True, audit['violations'])
                self.assertEqual(audit['audited_kind'], report['kind'])
                self.assertEqual(audit['recomputed_status'], report['status'])
                self.assertEqual(audit['status'], 'pass' if report['status'] == 'pass' else 'warn')

    def test_whole_numbers_from_other_json_writers(self):
        def shorten(value):
            if isinstance(value, dict):
                return {key: shorten(item) for key, item in value.items()}
            if isinstance(value, list):
                return [shorten(item) for item in value]
            return int(value) if type(value) is float and value.is_integer() else value
        for report in self.genuine:
            self.assertIs(nf.audit_noise_plan(shorten(report))['ok'], True)

    def test_an_honest_risk_is_passed_on(self):
        for report in (self.saw, self.day):
            audit = nf.audit_noise_plan(report)
            self.assertEqual((audit['ok'], audit['status'], audit['recomputed_status']), (True, 'warn', 'fail'))
            self.assertIn('Stated risk: ', ' '.join(audit['warnings']))
            self.assertIn('Pause the music', advice(audit))

    def test_changed_figures(self):
        for report, path in ((self.saw, ('dose_pct',)), (self.saw, ('combined_leq_dba',)), (self.saw, ('ambient_dba',)),
                             (self.saw, ('niosh_allowed_minutes',)), (self.quiet, ('nc', 'rating')),
                             (self.quiet, ('nc', 'governing_band_hz')), (self.quiet, ('c_minus_a_db',)),
                             (self.quiet, ('octave_bands_db', '63')), (self.quiet, ('remaining_playback_minutes',)),
                             (self.quiet, ('masking_margins', 3, 'margin_db')), (self.day, ('dose_pct',)),
                             (self.day, ('twa_dba',)), (self.day, ('protected_twa_dba',)),
                             (self.day, ('remaining_safe_minutes',)), (self.day, ('segments', 0, 'dose_pct')),
                             (self.protected, ('protected_dose_pct',)),
                             (self.protected, ('segments', 0, 'protection_derated_db')),
                             (self.protected, ('segments', 1, 'recommended_trim_db')),
                             (self.day, ('remaining_limits_minutes', 'playback_cap'))):
            value = report
            for key in path:
                value = value[key]
            for claimed in (value - 0.001, value * 1.0001 if value else -1, None, str(value), False, True, [], {},
                            10 ** 400):
                with self.subTest(path=path, claimed=str(claimed)[:20]):
                    self.rejected(change(report, path, claimed))
            self.rejected(change(report, path, value - 0.001), 'physics')
        self.rejected(change(self.trimmed, ('recommended_trim_db',), 0.0), 'safety_verdict')

    def test_hidden_risks(self):
        for report in (self.street, self.trimmed, self.saw, self.day, self.protected):
            for status in ('pass', None, 'fine', [], 0):
                with self.subTest(kind=report['kind'], status=status):
                    self.rejected(change(report, ('status',), status), 'safety_verdict')
        for report in (self.saw, self.day):
            for name in ('pause_music_recommended', 'hearing_protection_recommended'):
                for claimed in (False, None, 1):
                    self.assertIn('which the result does not state', ' '.join(
                        self.rejected(change(report, (name,), claimed), 'safety_verdict')['violations']))
            whitewashed = {**report, 'ok': True, 'status': 'pass', 'violations': [], 'warnings': [],
                           'pause_music_recommended': False, 'hearing_protection_recommended': False,
                           'checks': [{**item, 'status': 'pass'} for item in report['checks']]}
            audit = self.rejected(whitewashed, 'safety_verdict')
            self.assertEqual(audit['recomputed_status'], 'fail')
            self.assertIn('80 dBA' if report is self.day else 'loud tools', ' '.join(audit['violations']))

    def test_changed_verdicts(self):
        for path, value in ((('ok',), False), (('ok',), 1), (('status',), 'fail'), (('warnings',), []),
                            (('checks', 2, 'status'), 'pass'), (('recommendations',), []), (('checks',), []),
                            (('hearing_protection_recommended',), False), (('pause_music_recommended',), True),
                            (('recommended_trim_db',), -60.0)):
            with self.subTest(path):
                self.rejected(change(self.trimmed, path, value), 'safety_verdict')

    def test_flags(self):
        for report in self.genuine:
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 1, 'false', [], {}):
                    self.rejected(change(report, (flag,), value), 'read_only')
                self.rejected({key: value for key, value in report.items() if key != flag}, 'read_only')
                self.rejected(change(report, ('inputs', flag), True), 'read_only')
                self.rejected(change(report, ('checks', 0, flag), True), 'read_only')

    def test_boosts(self):
        for name in ('gain_db', 'boost_db', 'eq_boost_db', 'volume', 'volume_pct', 'recommended_trim_db', 'cut_db',
                     'recommended_bass_db', 'Volume', 'raise_level', 'turn_up_db', 'makeup'):
            for value in (0.1, 6, True, 10 ** 400):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.rejected({**self.trimmed, name: value}, 'cut_only')
                    self.rejected(change(self.day, ('segments', 1, name), value), 'cut_only')
                    self.rejected(change(self.day, ('checks', 1, name), value), 'cut_only')
        self.rejected({**self.trimmed, 'recommended_trim_db': [3]}, 'cut_only')

    def test_missing_and_unknown_fields(self):
        for report in (self.quiet, self.trimmed, self.day):
            for name in report:
                with self.subTest(kind=report['kind'], name=name):
                    self.rejected({key: value for key, value in report.items() if key != name})
            self.rejected({**report, 'note': 'fine'}, 'structure')
            self.rejected({**report, 'kind': 'audit'}, 'structure')
            self.rejected({**report, 'schema_version': 2}, 'structure')
            self.rejected({**report, 'safety_note': 'All is safe.'}, 'structure')
            self.rejected(change(report, ('inputs', 'note'), 'fine'), 'structure')
            for value in (None, [], {}, 'x'):
                self.rejected({**report, 'inputs': value}, 'structure')
        self.rejected(change(self.quiet, ('nc', 'note'), 'fine'), 'physics')

    def test_changed_inputs(self):
        self.rejected(change(self.saw, ('inputs', 'preset'), 'idle_garage'))
        self.rejected(change(self.quiet, ('inputs', 'preset'), 'table_saw'), 'safety_verdict')
        self.rejected(change(self.trimmed, ('inputs', 'ambient_dba'), 55.1))
        for value in (240.1, 480, NAN, INF, True, '2', 0):
            self.rejected(change(self.trimmed, ('inputs', 'session_minutes'), value), 'structure')
        self.rejected(change(self.trimmed, ('inputs', 'safe_ceiling_dba'), 90.0), 'structure')
        self.rejected(change(self.day, ('inputs', 'segments', 1, 'minutes'), 241.0), 'structure')

    def test_longer_than_the_cap(self):
        longer = {**change(self.quiet, ('inputs', 'session_minutes'), 300.0), 'session_minutes': 300.0}
        self.assertIn('4-hour cap', ' '.join(self.rejected(longer, 'structure')['violations']))

    def test_nan_and_infinity(self):
        for value in (NAN, INF, -INF):
            for path in (('dose_pct',), ('recommended_trim_db',), ('masking_margins', 0, 'margin_db')):
                self.rejected(change(self.quiet, path, value), 'structure')

    def test_size_depth_and_cycles(self):
        deep = []
        for _ in range(5000):
            deep = [deep]
        endless = copy.deepcopy(self.quiet)
        endless['checks'].append(endless)
        around = []
        around.append(around)
        for result in ({**self.quiet, 'note': deep}, endless, {**self.quiet, 'note': around},
                       {**self.quiet, 'note': [0] * 100_000}, {**self.quiet, 'note': 'x' * 100_000},
                       {**self.quiet, 'x' * 1000: 0}, {**self.quiet, **{f'n{number}': 0 for number in range(5000)}}):
            self.rejected(result, 'structure')

    def test_the_largest_day_can_be_audited(self):
        report = session(*[{'minutes': 7, 'octave_bands_db': [70 + index % 9] * 8, 'music_dba': 85, 'label': 'x' * 64}
                           for index in range(32)])
        self.assertIs(nf.audit_noise_plan(report)['ok'], True)

    def test_not_a_result(self):
        class Rude(dict):
            def __iter__(self):
                raise RuntimeError
        for result in (None, True, 0, NAN, '', 'pass', [], [self.quiet], (), {}, {'ok': True, 'status': 'pass'},
                       object(), {1, 2}, b'x', Rude(self.quiet), {**self.quiet, 'note': Rude()}, {**self.quiet, 3: 1},
                       {**self.quiet, 'note': object()}, {**self.quiet, 'kind': []}, nf.audit_noise_plan(self.quiet)):
            with self.subTest(type(result).__name__):
                audit = self.rejected(result, 'structure')
                self.assertIn('skipped', {item['status'] for item in audit['checks']})


class RepositoryTest(Base):
    TEXT = PAGE.read_text(encoding='utf-8') if PAGE.is_file() else ''
    EXAMPLE = re.compile(r'<!-- example: (\w+) -->\n```json\n(.*?)```\n+```json\n(.*?)```', re.DOTALL)

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(), re.MULTILINE)
        self.assertEqual(names.count(Path(__file__).name), 1)

    def test_the_module_only_calculates(self):
        tree = ast.parse(Path(nf.__file__).read_text())
        imports = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(imports, {'math', 're'})
        self.assertFalse([node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)])
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        self.assertFalse(names & {'open', 'exec', 'eval', 'print', '__import__'})

    def contains(self, result, shown, path='result'):
        """Everything shown is in the result; a decimal agrees in the digits that are shown."""
        if isinstance(shown, dict):
            self.assertIsInstance(result, dict, path)
            for key, value in shown.items():
                self.assertIn(key, result, path)
                self.contains(result[key], value, f'{path}.{key}')
        elif isinstance(shown, list):
            self.assertEqual(len(result), len(shown), path)
            for index, (one, other) in enumerate(zip(result, shown)):
                self.contains(one, other, f'{path}[{index}]')
        elif isinstance(shown, Decimal):
            self.assertAlmostEqual(result, float(shown), delta=0.5 * 10 ** shown.as_tuple().exponent + 1e-9, msg=path)
        else:
            self.assertEqual(result, shown, path)
            self.assertEqual(type(result) is bool, type(shown) is bool, path)

    def test_the_examples_in_the_documentation(self):
        examples = self.EXAMPLE.findall(self.TEXT)
        self.assertEqual(len(examples), 9)
        self.assertEqual(self.TEXT.count('```json'), 2 * len(examples), 'a JSON block that is not verified')
        self.assertEqual({name for name, _, _ in examples}, {'evaluate_noise_floor', 'compute_session_exposure'})
        for number, (name, payload, shown) in enumerate(examples):
            with self.subTest(number=number, name=name):
                report = getattr(nf, name)(json.loads(payload))
                self.contains(report, json.loads(shown, parse_float=Decimal))
                self.assertIs(nf.audit_noise_plan(report)['ok'], True)

    def test_the_python_in_the_documentation(self):
        blocks = re.findall(r'```python\n(.*?)```', self.TEXT, re.DOTALL)
        self.assertEqual(len(blocks), 1)
        names = {}
        exec(compile(blocks[0], str(PAGE), 'exec'), names)
        self.assertIs(names['audit']['ok'], True)

    def rows(self, pattern):
        """{name: numbers} of the table rows whose first cell matches."""
        return {name: [float(cell) for cell in cells.split('|')]
                for name, cells in re.findall(rf'^\| {pattern} \| ([-\d. |]+) \|$', self.TEXT, re.MULTILINE)}

    def test_the_tables_in_the_documentation(self):
        self.assertEqual(self.rows(r'NC-(\d+)'), {str(rating): list(curve) for rating, curve in CURVES.items()})
        self.assertEqual(self.rows(r'`(\w+)`'), {
            item['preset']: [*item['octave_bands_db'].values(), round(item['ambient_dba'], 1),
                             round(item['ambient_dbc'], 1)] for item in nf.noise_presets()})
        self.assertEqual(self.rows('([AC])'), {'A': list(nf.A_WEIGHTING_DB), 'C': list(nf.C_WEIGHTING_DB)})

    def test_every_field_is_documented(self):
        report = session(part(1))
        for name in (*floor(40)['inputs'], *report['inputs'], *report['inputs']['segments'][0], *FLOOR_CHECKS,
                     *SESSION_CHECKS, *nf.AUDIT_CHECKS, *PRESETS, 'missing_field', 'unknown_field',
                     'conflicting_fields', 'too_long', 'invalid_argument'):
            self.assertIn(f'`{name}`', self.TEXT)

    def test_the_documentation_does_not_name_a_host(self):
        # scripts/check-no-host-values.py knows the values of real hosts; this page has no address, path or device at all.
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/home/|/dev/|\bhw:|@', self.TEXT))

    def test_the_links_in_the_documentation(self):
        anchors = {re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
                   for title in re.findall(r'^#+ (.+)$', self.TEXT, re.MULTILINE)}
        targets = re.findall(r'\]\(([^)]+)\)', self.TEXT)
        self.assertTrue(targets)
        for target in targets:
            path, _, anchor = target.partition('#')
            with self.subTest(target):
                self.assertTrue((PAGE.parent / path).is_file() if path else anchor in anchors)


# ---- command line --------------------------------------------------------------------------------
class Command(unittest.TestCase):
    DAY = {'segments': [part(60, 70, label='quiet work', music_dba=72), part(10, 90, hearing_protection_nrr=30)]}
    CALLS = {'floor': (nf.evaluate_noise_floor, {'preset': 'box_fan', 'target_listening_dba': 78}),
             'exposure': (nf.compute_session_exposure, DAY), 'audit': (nf.audit_noise_plan, floor(40))}
    AUDITED = ('floor', 'exposure')
    UNSAFE = (('floor', {'preset': 'table_saw'}), ('floor', {'ambient_dba': 80}),
              ('exposure', {'segments': [part(300, 95)]}), ('audit', {**floor(40), 'recommended_trim_db': 3}),
              ('audit', {'plan': floor(40)}))   # not unwrapped, unlike the audits of power and enclosure
    REFUSED = (*((action, value, 'invalid_argument') for action in ('floor', 'exposure') for value in ([], None, '"x"', 1)),
               ('floor', {}, 'missing_field'), ('exposure', {}, 'missing_field'),
               ('exposure', {'segments': [{'minutes': 5}]}, 'missing_field'),
               ('floor', {'ambient_dba': 40, 'gain_db': 1}, 'unknown_field'),
               ('floor', {'ambient_dba': 40, 'preset': 'box_fan'}, 'conflicting_fields'),
               ('floor', {'ambient_dba': 40, 'session_minutes': 241}, 'too_long'),
               ('floor', {'ambient_dba': NAN}, 'invalid_argument'), ('floor', {'ambient_dba': True}, 'invalid_argument'),
               ('exposure', {'segments': []}, 'invalid_argument'))
    TEXTS = (('floor', {'preset': 'box_fan'}, 0, ('Background noise: 59.0 dBA (typical estimate)', 'Noise criterion: NC-')),
             ('floor', {'preset': 'table_saw'}, 1, ('Pause the music', 'Violation:', 'Status: FAIL')),
             ('exposure', DAY, 0, ('quiet work: 60 minutes', 'behind the protection', 'Daily noise dose:')),
             ('exposure', {'segments': [part(300, 95)]}, 1, ('segment 1', 'Status: FAIL')),
             ('audit', floor(40), 0, ('cut_only', 'Status from the inputs: PASS')),
             ('audit', {}, 1, ('Status from the inputs: NOT KNOWN', 'Violation:', 'Status: FAIL')))

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()

    def file(self, value):
        path = self.directory / f'input-{len(list(self.directory.iterdir()))}.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_one(self, *argv, status=0, stdin=b''):
        """(stdout, stderr), run in this process because that is much faster. No file is written or changed."""
        before = sorted((path, path.read_bytes()) for path in self.directory.iterdir())
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', ['garage-audio', 'noise-floor', *map(str, argv)]), \
                mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(stdin))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main()
            except SystemExit as stop:
                code = stop.code
        self.assertEqual(code, status, (argv, out.getvalue() + err.getvalue()))
        self.assertEqual(sorted((path, path.read_bytes()) for path in self.directory.iterdir()), before)
        return out.getvalue(), err.getvalue()

    def json_one(self, *argv, **options):
        return json.loads(self.run_one(*argv, '--json', **options)[0])

    def test_as_a_process_that_writes_nothing(self):
        work = self.directory / 'work'
        work.mkdir()
        action, (_, value) = next(iter(self.CALLS.items()))
        for argv, expected in (((action, '-'), 0), (('audit', self.file({})), 1), ((action,), 2)):
            done = subprocess.run(
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'noise-floor',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(value), capture_output=True, text=True,
                timeout=60, check=False,
                env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)
            report = json.loads(done.stdout)
            self.assertIs(report['ok'] if expected == 2 else report['ok'], expected == 0)
            self.assertEqual(list(work.iterdir()), [])

    def test_json_is_the_report_of_the_module(self):
        for action, (function, value) in self.CALLS.items():
            expected, path, data = json.loads(json.dumps(function(value))), self.file(value), json.dumps(value).encode()
            for argv, stdin in (((path,), b''), (('--input', path), b''), (('-',), data), (('--input', '-'), data)):
                with self.subTest(action=action, argv=argv):
                    self.assertEqual(self.json_one(action, *argv, stdin=stdin), expected)

    def test_help(self):
        for argv in ((), *((action,) for action in self.CALLS)):
            out, err = self.run_one(*argv, '--help')
            self.assertEqual(err, '')
            self.assertIn(' '.join(('usage: garage-audio noise-floor', *argv)), out)
        self.assertIn('Read-only: writes nothing', ' '.join(self.run_one('--help')[0].split()))

    def test_unreadable_files_are_status_1(self):
        broken = [(self.directory / 'gone.json', 'file_unreadable'), (self.directory, 'file_unreadable'),
                  (self.file('not JSON'), 'invalid_file'), (self.file('[' * 100_000), 'invalid_file'),
                  (self.file(' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)), 'invalid_file')]
        for action in self.CALLS:
            for path, code in broken:
                with self.subTest(action=action, path=path.name):
                    self.assertEqual(self.json_one(action, path, status=1)['error']['code'], code)
            for data in (b'\xff{', b'', b' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)):
                self.assertEqual(self.json_one(action, '-', stdin=data, status=1)['error']['code'], 'invalid_file')
            out, err = self.run_one(action, self.directory / 'gone.json', status=1)
            self.assertEqual(out, '')
            self.assertIn('[file_unreadable]', err)

    def test_usage_errors_are_status_2(self):
        for action, (_, value) in self.CALLS.items():
            path = self.file(value)
            for argv in ((), (path, '--input', path)):
                self.assertEqual(self.json_one(action, *argv, status=2)['error']['code'], 'missing_parameter')
                out, err = self.run_one(action, *argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('[missing_parameter]', err)
            for argv in ((action, path, path), (action, path, '--in', 'x'), (action, path, '--apply')):
                out, err = self.run_one(*argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('usage:', err)
        for argv in ((), ('apply',)):
            out, err = self.run_one(*argv, status=2)
            self.assertEqual(out, '')
            self.assertIn('usage:', err)

    def test_an_unsafe_result_is_status_1(self):
        for action, value in self.UNSAFE:
            with self.subTest(action=action, value=str(value)[:200]):
                report = self.json_one(action, self.file(value), status=1)
                self.assertIs(report['ok'], False)
                self.assertNotIn('error', report)
        for value in ([], {}, None, '"x"', 1):  # for an audit a refused value is a finding
            self.assertIs(self.json_one('audit', self.file(value), status=1)['ok'], False)

    def test_what_is_printed_can_be_audited(self):
        for action in self.AUDITED:
            printed = self.run_one(action, self.file(self.CALLS[action][1]), '--json')[0]
            self.assertIs(self.json_one('audit', '-', stdin=printed.encode())['ok'], True)
            report = json.loads(printed)
            for change in ({'applied': True}, {'live_sound_changed': True}, {'status': 'fine'}):
                with self.subTest(action=action, change=change):
                    self.json_one('audit', self.file({**report, **change}), status=1)

    def test_an_honest_audit_of_too_much_noise_is_status_0(self):
        report = self.json_one('audit', self.file(nf.evaluate_noise_floor({'preset': 'table_saw'})))
        self.assertEqual((report['ok'], report['status'], report['recomputed_status']), (True, 'warn', 'fail'))

    def test_refused_values_are_status_2(self):
        for action, value, code in self.REFUSED:
            with self.subTest(action=action, value=str(value)[:200]):
                self.assertEqual(self.json_one(action, self.file(value), status=2)['error']['code'], code)
                out, err = self.run_one(action, self.file(value), status=2)
                self.assertEqual(out, '')
                self.assertIn(f'[{code}]', err)

    def test_text(self):
        for action, value, status, parts in self.TEXTS:
            with self.subTest(action=action, value=str(value)[:200]):
                out, err = self.run_one(action, self.file(value), status=status)
                self.assertEqual(err, '')
                for part in (*parts, nf.SAFETY_NOTE):
                    self.assertIn(part, out)


# ---- agent harness -------------------------------------------------------------------------------
def bounded(low, high, kind='number'):
    return {'type': kind, 'minimum': low, 'maximum': high}


def choice(*names, kind='string'):
    return {'type': kind, 'enum': list(names)}


OBJECT, OBJECTS, FLAG = {'type': 'object'}, {'type': 'array', 'items': {'type': 'object'}}, {'type': 'boolean'}
LEVEL = bounded(0, 140)
RULES = {   # operation: (required, optional), each with its schema
    'noise_floor.evaluate': ({}, {
        'preset': choice(*PRESETS), 'octave_bands_db': {'anyOf': [{'type': 'object'}, {'type': 'array', 'items': LEVEL}]}, 'ambient_dba': LEVEL,
        'ambient_dbc': LEVEL, 'target_listening_dba': bounded(30, 110), 'session_minutes': bounded(0.001, 240),
        'safe_ceiling_dba': bounded(30, 85)}),
    'noise_floor.session_exposure': ({'segments': OBJECTS}, {'target_spl_dba': bounded(30, 110),
                                                             'hearing_protection_nrr': bounded(0, 40)}),
    'noise_floor.audit_plan': ({'plan': OBJECT}, {})}


def not_valid(rule):
    """Values that a schema like ``rule`` refuses."""
    if 'enum' in rule:
        return None, True, {}, [], '', 'x', 0, 1.5
    if 'anyOf' in rule:  # an object or a list: neither is refused for its shape alone
        return None, 'x', 1, True
    if 'minimum' in rule:
        return (None, 'x', True, {}, [], NAN, INF, -INF, 10 ** 400, rule['minimum'] - 1, rule['maximum'] + 1,
                *((1.5,) if rule['type'] == 'integer' else ()))
    return {'object': (None, 'x', 1, True, [], [{}]), 'array': (None, 'x', 1, True, {}, [1], [None]),
            'boolean': (None, 'x', 0, 1, {}, [])}.get(str(rule['type']), (None, 'x', 1, True, [None], ['x'], [NAN], [141]))


class Harness(unittest.TestCase):
    ARGUMENTS = {'noise_floor.evaluate': {'ambient_dba': 40}, 'noise_floor.session_exposure': {'segments': [part(60, 70)]},
                 'noise_floor.audit_plan': {'plan': floor(40)}}
    FUNCTIONS = {'noise_floor.evaluate': 'evaluate_noise_floor', 'noise_floor.session_exposure': 'compute_session_exposure',
                 'noise_floor.audit_plan': 'audit_noise_plan'}
    LEVELS = [52, 45, 40, 37, 35, 32, 28, 24]
    CASES = (('noise_floor.evaluate', {'octave_bands_db': LEVELS, 'ambient_dbc': 60, 'target_listening_dba': 82.5,
                                       'session_minutes': 120, 'safe_ceiling_dba': 80}, True),
             ('noise_floor.evaluate', {'octave_bands_db': dict(zip(map(str, BANDS), LEVELS))}, True),
             ('noise_floor.evaluate', {'preset': 'table_saw'}, False),
             ('noise_floor.session_exposure', {'segments': [part(60, 70, music_dba=75), part(5, 90, label='saw')],
                                               'target_spl_dba': 70, 'hearing_protection_nrr': 33}, True),
             ('noise_floor.session_exposure', {'segments': [part(300, 95)]}, False),
             ('noise_floor.audit_plan', {'plan': session(part(60, 70))}, True),
             ('noise_floor.audit_plan', {'plan': nf.evaluate_noise_floor({'preset': 'table_saw'})}, True),  # genuine
             ('noise_floor.audit_plan', {'plan': {}}, False))
    REFUSED = (*(('noise_floor.evaluate', args) for args in (
        {}, {'ambient_dba': 40, 'preset': 'box_fan'}, {'preset': 'box_fan', 'ambient_dbc': 60}, {'octave_bands_db': [1] * 7},
        {'octave_bands_db': {}}, {'octave_bands_db': {**dict.fromkeys(map(str, BANDS), 40), '63': NAN}},
        {'octave_bands_db': {**dict.fromkeys(map(str, BANDS), 40), '31': 40}}, {'ambient_dba': 60, 'ambient_dbc': 40})),
               *(('noise_floor.session_exposure', {'segments': segments}) for segments in (
                   [], [{}], [part(5)] * 33, [part(5, NAN)], [part(True)], [part(5, x=1)], [part(961)], [part(5, label='')],
                   [part(5, preset='box_fan')], [part(241, music_dba=70)])))
    AUDITED = 'noise_floor.evaluate'
    BAD_PLANS = ({**floor(40), 'kind': 'x'}, {**floor(40), 'recommended_trim_db': 3}, {**floor(40), 'gain_db': 1},
                 {**floor(40), 'dose_pct': 0}, {'plan': floor(40)})
    NAMED = (*PRESETS, *map(str, BANDS), 'minutes', 'level_dba', 'preset', 'octave_bands_db', 'label', 'music_dba',
             'hearing_protection_nrr', 'pass', 'warn', 'fail')

    @staticmethod
    def direct(operation, args):
        return getattr(nf, Harness.FUNCTIONS[operation])(args['plan'] if operation.endswith('audit_plan') else args)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / 'state'
        self.root.mkdir(mode=0o700)
        self.store = Store(self.root)
        self.addCleanup(self.store.close)
        network = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        self.stored = self.files()

    def files(self):
        return sorted((str(path.relative_to(self.root)), path.read_bytes() if path.is_file() else None)
                      for path in self.root.rglob('*'))

    def run_op(self, operation, **args):
        """The result, without an application; nothing is stored, and the arguments stay as they are."""
        before = repr(args)
        result = self.store.execute(operation, args, None)
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        self.assertEqual(repr(args), before)
        self.assertEqual(self.files(), self.stored)
        return result

    def invalid(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def failure(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(caught.exception.code, 'invalid_request')
        self.assertEqual(self.files(), self.stored)

    def unsafe(self, operation, report):
        """A result of the module that is not safe is never returned."""
        with self.subTest(operation=operation), \
                mock.patch.object(nf, self.FUNCTIONS[operation], return_value=report), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, self.ARGUMENTS[operation], None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('noise_floor.')}, set(RULES))
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'^\| `(noise_floor\.\w+)` \|', contract, re.MULTILINE)), set(RULES))
        for name, (required, optional) in RULES.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(set(schema['required']), set(required))
                self.assertEqual(schema['properties'], {**required, **optional})
                row, = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                _, _, needed, others, _, _ = row.split('|')
                for arguments, cell in ((required, needed), (optional, others)):
                    for argument, rule in arguments.items():
                        self.assertIn(f'`{argument}`', cell)
                        if 'minimum' in rule:
                            self.assertRegex(cell, rf"`{argument}` \({rule['minimum']:.7g} to {rule['maximum']:.7g}[,)]")
                keys = re.search(r'`\{([\w,]+)\}` \|$', row)[1].split(',')
                self.assertEqual(len(keys), len(set(keys)))
                self.assertEqual(set(self.run_op(name, **self.ARGUMENTS[name])), set(keys))

    def test_the_names_in_the_contract(self):
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        section = re.split(r'\n##+ ', contract.split('### Noise floor operations\n')[1])[0]
        for name in self.NAMED:
            self.assertIn(f'`{name}`', section)
        self.assertIn('`garage-audio noise-floor ', section)

    def test_results_are_those_of_the_module(self):
        for operation, args, passed in self.CASES:
            with self.subTest(operation=operation, args=str(args)[:200]):
                result = self.run_op(operation, **args)
                self.assertEqual(result, self.direct(operation, args))
                self.assertIs(result['ok'], passed)

    def test_wrong_arguments_are_refused(self):
        for name, args in self.ARGUMENTS.items():
            required, optional = RULES[name]
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in required:
                self.invalid(name, **{key: value for key, value in args.items() if key != field})
            for field, rule in {**required, **optional}.items():
                for value in not_valid(rule):
                    self.invalid(name, **{**args, field: value})

    def test_a_result_that_is_not_safe_is_never_returned(self):
        for operation, args in self.ARGUMENTS.items():
            honest = self.run_op(operation, **args)
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'no'):
                    self.unsafe(operation, {**honest, flag: value})
            self.unsafe(operation, {key: value for key, value in honest.items() if key != 'live_sound_changed'})
        for trim in (0.1, NAN):
            for operation in ('noise_floor.evaluate', 'noise_floor.session_exposure'):
                honest = self.run_op(operation, **self.ARGUMENTS[operation])
                self.unsafe(operation, {**honest, 'recommended_trim_db': trim})
            self.unsafe(operation, change(honest, ('segments', 0, 'recommended_trim_db'), trim))

    def test_refused_values(self):
        for operation, args in self.REFUSED:
            self.failure(operation, **args)

    def test_bad_plans_are_results(self):
        report = self.run_op(self.AUDITED, **self.ARGUMENTS[self.AUDITED])
        audit = 'noise_floor.audit_plan'
        self.assertIs(self.run_op(audit, plan=report)['ok'], True)
        for plan in ({}, {'x': 1}, {'inputs': None}, {**report, 'applied': True}, {**report, 'live_sound_changed': True},
                     {**report, 'inputs': {}}, {**report, 'unknown': 1}, {**report, 'schema_version': NAN}, *self.BAD_PLANS):
            with self.subTest(str(plan)[:200]):
                result = self.run_op(audit, plan=plan)
                self.assertIs(result['ok'], False)
                self.assertTrue(result['violations'])


if __name__ == '__main__':
    unittest.main()
