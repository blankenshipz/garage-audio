"""Directivity, room, overlap, validation, map and audit of the coverage advisor, the command and the harness operations.

Standard library only, on temporary directories. No device, sound or network. The expected numbers are worked out here
from published formulas or tables, not taken from the module.
"""
import contextlib
import copy
import io
import json
import math
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import cli
from garage_audio import coverage_advisor as ca
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

ROOT = Path(__file__).resolve().parents[1]
NAN, INF = math.nan, math.inf
HUGE = 10 ** 400  # an int that no float can hold
BAD_NUMBERS = (True, False, NAN, INF, -INF, HUGE, -HUGE, '2', [2], {})
C = 343.0
BANDS = (250, 500, 1000, 2000, 4000, 8000)
SPEECH = (500, 1000, 2000, 4000)


# ---- layouts -------------------------------------------------------------------------------------
def horn(name='Bench', x=0.3, y=1.5, z=2.2, azimuth=0, elevation=-25, **changes):
    item = {'name': name, 'type': 'waveguide', 'x_m': x, 'y_m': y, 'z_m': z, 'azimuth_deg': azimuth,
            'elevation_deg': elevation, 'horizontal_deg': 90, 'vertical_deg': 60, 'di_db': 8, **changes}
    return {key: value for key, value in item.items() if value is not None}


def piston(name='Shelf', x=0.3, y=1.5, z=1.6, azimuth=0, elevation=0, **changes):
    return {'name': name, 'type': 'piston', 'x_m': x, 'y_m': y, 'z_m': z, 'azimuth_deg': azimuth,
            'elevation_deg': elevation, 'woofer_diameter_mm': 165, 'tweeter_diameter_mm': 25, 'crossover_hz': 2500,
            **changes}


def zone(name='Workbench', x=1.8, y=1.5, ear=1.6, **changes):
    return {'name': name, 'x_m': x, 'y_m': y, 'ear_height_m': ear, **changes}


# A two-car garage: one speaker over the workbench, one over the car, each heard mostly in its own zone.
ROOM = {'length_m': 7, 'width_m': 6, 'height_m': 2.8, 'surface_class': 'treated'}
GOOD = {'room': ROOM,
        'speakers': [horn(), horn('Car bay', 6.7, 4.8, azimuth=180, level_db=-3)],
        'zones': [zone(primary=True), zone('Car hood', 5, 4.8)]}
# Two bookshelf speakers on the end wall, and a bench that is nearer to one of them.
COMBED = {'room': {**ROOM, 'surface_class': 'drywall'},
          'speakers': [piston('Left', y=1, z=2.2), piston('Right', y=5, z=2.2)],
          'zones': [zone(x=2.5, y=2.6, primary=True)]}
# The only speaker looks away from the bench.
DULL = {'room': ROOM, 'speakers': [horn(azimuth=150)], 'zones': [zone(primary=True)]}


def changed(plan, path, value):
    """A copy of the plan with another value at the path, such as ('speakers', 0, 'x_m'); None as value removes it."""
    plan = copy.deepcopy(plan)
    target = plan
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return plan


def without(data, *keys):
    return {name: value for name, value in data.items() if name not in keys}


def scene(speakers, zones, **room):
    return {'room': {'length_m': 40, 'width_m': 40, 'height_m': 12, 'rt60_s': 2, **room}, 'speakers': speakers,
            'zones': zones}


def bands(rows, name):
    return {row['center_hz']: row[name] for row in rows}


def j1(x, steps=2000):
    """Bessel's integral, by the midpoint rule."""
    return math.fsum(math.cos(angle - x * math.sin(angle))
                     for angle in ((index + 0.5) * math.pi / steps for index in range(steps))) / steps


def status(report, name):
    return next(check['status'] for check in report['checks'] if check['name'] == name)


def risky(text):
    """The sentences of an advice that call for more level, or that mention a protection at all.

    Whole words only: "audit it again" is not about gain. A sentence about level has to be a prohibition, and a number
    of decibels above 0 is never fine.
    """
    level = r'\b(boost\w*|louder|gains?|amplify|raise|increase|(turn|turned|push) (it |them )?up|more (level|volume|treble))\b'
    found = []
    for sentence in re.split(r'[.;:](?:\s+|$)', text.lower()):
        decibels = [float(value) for value in re.findall(r'(-?\d+(?:\.\d+)?) ?db\b', sentence)]
        if re.search(level, sentence) and not re.search(r'\b(do not|never|remove every|does not help)\b', sentence) \
                or any(value > 0 for value in decibels) \
                or re.search(r'limiter|protection|bypass|disable|defeat', sentence):
            found.append(sentence)
    return found


class Case(unittest.TestCase):
    def near(self, value, expected, delta=6e-4):
        self.assertAlmostEqual(value, expected, delta=delta)

    def consistent(self, report):
        """What holds for every report."""
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertEqual(report['schema_version'], 1)
        found = {check['status'] for check in report['checks']}
        self.assertLessEqual(found, {'pass', 'warn', 'fail', 'skipped'})
        worst = 'fail' if 'fail' in found else 'warn' if 'warn' in found else 'pass'
        self.assertEqual((report['verdict'], report['ok']), (worst, worst != 'fail'))
        self.assertEqual(bool(report['violations']), worst == 'fail')
        if worst != 'pass':
            self.assertTrue(report['recommendations'])
        json.dumps(report, allow_nan=False)
        self.never_louder(report)
        return report

    def never_louder(self, report):
        """No gain above 0 dB anywhere, and no advice to boost or to go around a protection."""
        self.assertEqual(report.get('max_recommended_gain_db', 0), 0)

        def walk(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if 'gain' in key or 'boost' in key or key == 'level_db' and 'x_m' in value:
                        self.assertLessEqual(item, 0, key)
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
        walk(report)
        reasons = [reason for item in report.get('adjustments', ()) for reason in item['reasons']]
        for text in (*report['recommendations'], *reasons):
            self.assertEqual(risky(text), [], text)

    def evaluate(self, plan, verdict=None):
        before = copy.deepcopy(plan)
        report = self.consistent(ca.evaluate_coverage(plan))
        self.assertEqual(plan, before)
        self.assertEqual([check['name'] for check in report['checks']], list(ca.EVALUATE_CHECKS))
        if verdict:
            self.assertEqual(report['verdict'], verdict, (report['violations'], report['warnings']))
        return report

    def path(self, speaker, place, **room):
        """The path from one speaker to one zone."""
        return self.evaluate(scene([speaker], [place], **room))['zones'][0]['paths'][0]

    def map(self, plan):
        return self.consistent(ca.build_coverage_map(plan))

    def refused(self, plan, text='', function=ca.evaluate_coverage, code=None):
        with self.subTest(function=function.__name__, plan=str(plan)[:300]):
            with self.assertRaises(ca.CoverageAdvisorError) as caught:
                function(plan)
            error = ca.error_payload(caught.exception)
            self.assertEqual(error, {'code': caught.exception.code, 'message': str(caught.exception)})
            self.assertIn(error['code'], (code,) if code else ('invalid_argument', 'missing_parameter'))
            self.assertIn(text, error['message'])

    def audit(self, plan, verdict, check=None, text=''):
        report = self.consistent(ca.audit_coverage_plan(plan))
        with self.subTest(plan=str(plan)[:300]):
            self.assertEqual([item['name'] for item in report['checks']], list(ca.CHECKS))
            self.assertEqual(report['verdict'], verdict, (report['violations'], report['warnings']))
            if check:
                self.assertEqual(status(report, check), 'fail')
            self.assertIn(text, ' '.join(report['violations']))
        return report


class Advice(Case):
    def test_the_check_finds_bad_advice(self):
        """The check that every report goes through must itself work."""
        for text in ('Boost the treble.', 'Aim it well; boost 4 kHz.', 'Use a gain of 3.', 'Add 6 dB at 8000 Hz.',
                     'Set the EQ to +0.5 dB.', 'Make the speaker louder.', 'Turn it up.', 'Raise the level.',
                     'Do not move it. Increase the volume.', 'Never boost by more than 3 dB.', 'Bypass the limiter.',
                     'Disable the high-pass.', 'Turn off the protection.'):
            with self.subTest(text):
                self.assertTrue(risky(text))
        for text in ('Correct the plan and audit it again before moving anything.', 'Do not boost the treble.',
                     'Evaluate the plan again and use that result unchanged.', 'Cut 4 kHz by -3.5 dB.',
                     'Remove every boost: aim or move the speaker instead. EQ stays at or below 0 dB.'):
            with self.subTest(text):
                self.assertEqual(risky(text), [])

    def test_bad_advice_in_a_report_is_caught(self):
        report = ca.evaluate_coverage(COMBED)
        for change in ({'recommendations': ['Boost 4 kHz.']}, {'max_recommended_gain_db': 1},
                       {'adjustments': [{**report['adjustments'][0], 'reasons': ['louder']}]},
                       {'adjustments': [{**report['adjustments'][0], 'gain_db': 3}]}):
            with self.subTest(change), self.assertRaises(AssertionError):
                self.never_louder({**report, **change})

    def test_the_closing_line(self):
        self.assertIn('never boost', ca.SAFETY_RULE)
        self.assertIn('leave every limiter on', ca.SAFETY_RULE)


# ---- physics -------------------------------------------------------------------------------------
class Room(Case):
    def test_room_constant_and_critical_distance(self):
        """7 x 6 x 2.8 m with 0.8 s: V = 117.6 m3, S = 156.8 m2, a = 0.161 V / (S RT60) = 0.151, R = 27.9 m2."""
        plan = {**GOOD, 'room': {**without(ROOM, 'surface_class'), 'rt60_s': 0.8}}
        report = self.evaluate(plan)
        room = report['room']
        self.near(room['volume_m3'], 117.6)
        self.near(room['surface_area_m2'], 156.8)
        self.assertEqual(room['source'], 'rt60')
        alpha = 24 * math.log(10) / C * 117.6 / (156.8 * 0.8)
        self.near(alpha, 0.151, 0.0005)
        constant = 156.8 * alpha / (1 - alpha)
        self.near(constant, 27.9, 0.05)
        q = 10 ** 0.8
        for row in room['bands']:
            self.near(row['mean_absorption'], alpha, 6e-5)
            self.near(row['rt60_s'], 0.8)
            self.near(row['room_constant_m2'], constant)
        rows = report['speakers'][0]['bands']
        for band in (1000, 2000, 4000, 8000):
            self.near(bands(rows, 'directivity_q')[band], q)
            self.near(bands(rows, 'directivity_index_db')[band], 8)
            self.near(bands(rows, 'critical_distance_m')[band], 0.141 * math.sqrt(q * constant))
        self.near(bands(rows, 'critical_distance_m')[1000], 1.87, 0.005)

    def test_surfaces(self):
        constants = {}
        for name in ca.SURFACE_CLASSES:
            report = self.evaluate({**GOOD, 'room': {**ROOM, 'surface_class': name}})
            self.assertEqual(report['room']['source'], 'surface_class')
            constants[name] = bands(report['room']['bands'], 'room_constant_m2')[1000]
        self.assertEqual(sorted(constants, key=constants.get), ['concrete', 'drywall', 'furnished', 'treated'])
        bare = self.evaluate({**GOOD, 'room': without(ROOM, 'surface_class')})
        self.assertEqual((bare['room']['source'], status(bare, 'room_acoustics')), ('assumed', 'warn'))
        self.assertEqual(bands(bare['room']['bands'], 'room_constant_m2')[1000], constants['concrete'])

    def test_direct_to_reverberant(self):
        for q, distance, rt60 in ((10, 2, 1.0), (10, 4, 1.0), (5, 3, 2.5), (100, 9, 4.0)):
            path = self.path(horn(x=1, z=1.6, elevation=0, di_db=None, q=q), zone(x=1 + distance), rt60_s=rt60)
            volume, area = 40 * 40 * 12, 2 * 1600 + 4 * 40 * 12
            alpha = 24 * math.log(10) / C * volume / (area * rt60)
            expected = 10 * math.log10(q * area * alpha / (1 - alpha) / (16 * math.pi * distance ** 2))
            for band in (1000, 4000):
                self.near(bands(path['bands'], 'direct_to_reverberant_db')[band], expected)

    def test_direct_equals_reverberant_at_the_critical_distance(self):
        rows = self.evaluate(scene([horn(q=10, di_db=None)], [zone()]))['speakers'][0]['bands']
        distance = bands(rows, 'critical_distance_m')[1000]
        path = self.path(horn(x=1, z=1.6, elevation=0, di_db=None, q=10), zone(x=1 + distance))
        self.near(bands(path['bands'], 'direct_to_reverberant_db')[1000], 0, 0.01)  # 0.141 has three digits

    def test_inverse_square(self):
        levels = []
        for distance in (1, 2, 4, 8, 16):
            path = self.path(horn(x=1, z=1.6, elevation=0), zone(x=1 + distance))
            self.near(path['distance_m'], distance)
            self.near(path['distance_level_db'], -20 * math.log10(distance))
            self.near(path['arrival_ms'], distance / C * 1000)
            levels.append(path['level_db'])
        self.near(levels[0], 0)
        for near, far in zip(levels, levels[1:]):
            self.near(near - far, 6.0206, 0.0011)
        self.near(self.path(horn(x=1, z=1.6, elevation=0, level_db=-7.5), zone(x=2))['level_db'], -7.5)


class Directivity(Case):
    ZERO = dict.fromkeys(BANDS, 0)

    def off_axis(self, speaker, degrees, vertical=0):
        """Per band the level off the axis; the speaker is in the middle of a hall and gets turned away."""
        speaker = {**speaker, 'x_m': 20, 'y_m': 20, 'z_m': 1.6, 'azimuth_deg': degrees, 'elevation_deg': vertical}
        path = self.path(speaker, zone(x=22, y=20))
        if not vertical:
            self.near(path['off_axis_deg'], abs(degrees))
            self.near(path['horizontal_deg'], -degrees)
        return bands(path['bands'], 'off_axis_db')

    def test_bessel(self):
        for x, expected in ((0, 0), (0.5, 0.2422684577), (1, 0.4400505857), (3.8317059702, 0), (5, -0.3275791376),
                            (10, 0.0434727462), (20, 0.0668331242), (100, -0.0771453520)):
            self.near(ca._j1(x), expected, 1e-8)
        for x in (0.01, 2.2, 7.7, 11.999, 12, 12.001, 30, 75):
            self.near(ca._j1(x), j1(x), 1e-8)

    def test_on_axis_is_0_db(self):
        for speaker in (piston(), piston(woofer_diameter_mm=380, tweeter_diameter_mm=45), horn(), horn(type='horn')):
            self.assertEqual(self.off_axis(speaker, 0), self.ZERO)

    def test_piston_formula(self):
        for degrees in (15, 30, 45, 60, 90):
            curve = self.off_axis(piston(), degrees)
            for band in BANDS:
                size = 0.165 if band < 2500 else 0.025
                x = 2 * math.pi * size / 2 * band / C * math.sin(math.radians(degrees))
                with self.subTest(band=band, degrees=degrees):
                    self.near(curve[band], max(20 * math.log10(abs(2 * j1(x) / x)), -30))

    def test_large_pistons_beam(self):
        small, large = (self.off_axis(piston(woofer_diameter_mm=size, crossover_hz=5000), 45) for size in (100, 380))
        for band in (500, 1000, 2000):
            self.assertGreater(small[band], large[band] + 0.5)
        self.assertGreater(large[250], -1.5)
        self.assertLess(large[2000], -12)
        dome, cone = (self.off_axis(piston(tweeter_diameter_mm=size), 45) for size in (19, 50))
        self.assertGreater(dome[8000], cone[8000] + 5)
        curve = self.off_axis(piston(), 60)
        self.assertGreater(curve[250], curve[1000])
        self.assertGreater(curve[4000], curve[8000])
        # The tweeter takes over from the woofer at the crossover, and radiates wider there.
        rows = self.evaluate(scene([piston()], [zone()]))['speakers'][0]['bands']
        self.assertEqual(bands(rows, 'source'), {band: 'woofer' if band < 2500 else 'tweeter' for band in BANDS})

    def test_a_horn_holds_what_a_piston_loses(self):
        """45 degrees off: a 90 degree horn loses the same in every band, a cone more and more."""
        cone = self.off_axis(piston(woofer_diameter_mm=300, crossover_hz=8000), 45)
        wide = self.off_axis(horn(horizontal_deg=90), 45)
        self.assertEqual({wide[band] for band in (1000, 2000, 4000, 8000)}, {-6})
        self.assertGreater(cone[500], wide[1000])
        self.assertLess(cone[2000], cone[1000] - 6)
        self.assertLess(cone[2000], wide[2000] - 6)

    def test_piston_directivity(self):
        """Q = (ka)^2 / (1 - J1(2ka) / ka), near 2 for a small source and (ka)^2 for a large one."""
        rows = self.evaluate(scene([piston()], [zone()]))['speakers'][0]['bands']
        for band, q in bands(rows, 'directivity_q').items():
            ka = 2 * math.pi * (0.165 if band < 2500 else 0.025) / 2 * band / C
            self.near(q, ka * ka / (1 - j1(2 * ka) / ka))
            self.assertGreaterEqual(q, 2)

    def test_behind_a_box(self):
        side, back = (self.off_axis(piston(), degrees) for degrees in (90, 180))
        for band in (2000, 4000, 8000):
            self.assertLess(back[band], side[band])
        self.near(back[2000], max(side[2000] - 20, -30))

    def test_horn_is_6_db_down_at_its_edge(self):
        for kind in ('horn', 'waveguide'):
            for wide in (40, 60, 90, 120):
                curve = self.off_axis(horn(type=kind, horizontal_deg=wide), wide / 2)
                for band in (1000, 2000, 4000, 8000):
                    self.near(curve[band], -6)
                self.near(self.off_axis(horn(horizontal_deg=wide), wide / 4)[4000], -1.5)
            self.near(self.off_axis(horn(type=kind), 0, vertical=30)[4000], -6)

    def test_wider_horns_lose_less(self):
        for degrees in (10, 30, 45, 60):
            curves = [self.off_axis(horn(horizontal_deg=wide), degrees)[4000] for wide in (40, 60, 90, 120)]
            self.assertEqual(curves, sorted(curves))
            self.assertLess(curves[1], curves[-1])
            self.assertEqual(self.off_axis(horn(), degrees), self.off_axis(horn(), -degrees))

    def test_horns_lose_control_in_the_bass(self):
        curve = self.off_axis(horn(), 45)
        self.near(curve[500], -1.5)
        self.near(curve[250], -0.375)
        self.near(self.off_axis(horn(pattern_control_hz=2000), 45)[1000], -1.5)

    def test_q_and_di_are_the_same(self):
        one, two = (self.evaluate(scene([speaker], [zone()]))
                    for speaker in (horn(di_db=10), horn(di_db=None, q=10)))
        self.assertEqual((one['speakers'], one['zones']), (two['speakers'], two['zones']))


class Overlap(Case):
    def pair(self, gap_ms, level=0, delay=0, primary=True):
        """Two speakers left and right of a person; the right one is farther by ``gap_ms`` and has ``level`` dB."""
        near, far = 3.0, 3.0 + gap_ms / 1000 * C
        speakers = [horn('Near', 20 - near, 20, 1.6, 0, 0, delay_ms=delay),
                    horn('Far', 20 + far, 20, 1.6, 180, 0)]
        lift = 20 * math.log10(far / near)          # turn down the louder one, so that the levels are as asked
        speakers[0]['level_db'] = min(-lift - level, 0) if lift + level > 0 else 0
        speakers[1]['level_db'] = min(lift + level, 0) if lift + level < 0 else 0
        places = [zone(x=20, y=20, primary=primary)]
        if not primary:                             # nothing is primary unless another zone is
            places.append(zone('Far corner', 20, 21, primary=True))
        return self.evaluate(scene(speakers, places, rt60_s=1.5))

    def state(self, *args, **options):
        rows = self.pair(*args, **options)['zones'][0]['interference']
        return rows[0]['status'] if rows else None

    def test_window(self):
        for gap, expected in ((0.0, None), (0.9, None), (1.1, 'severe'), (5, 'severe'), (15, 'severe'),
                              (34.9, 'severe'), (35.2, None), (45, None)):
            with self.subTest(gap):
                self.assertEqual(self.state(gap), expected)

    def test_levels(self):
        for level, expected in ((0, 'severe'), (-2.9, 'severe'), (-3.1, 'comb'), (-9.9, 'comb'), (-10.1, None),
                                (-20, None)):
            with self.subTest(level):
                self.assertEqual(self.state(5, level), expected)

    def test_the_numbers(self):
        report = self.pair(4)
        row, = report['zones'][0]['interference']
        self.assertEqual(row['speakers'], ['Near', 'Far'])
        self.near(row['arrival_difference_ms'], 4)
        self.near(row['level_difference_db'], 0)
        self.near(row['first_notch_hz'], 125, 0.05)  # half a period late
        self.assertEqual((report['verdict'], status(report, 'interference')), ('fail', 'fail'))
        self.assertIn('severe comb filtering', report['violations'][0])

    def test_severity(self):
        self.assertEqual(status(self.pair(5, -6), 'interference'), 'warn')
        # Next to a zone that is primary, the same trouble is only a warning.
        report = self.pair(5, primary=False)
        self.assertEqual(report['zones'][0]['interference'][0]['status'], 'severe')
        self.assertFalse(any(text.startswith('Workbench: Near') for text in report['violations']))

    def test_delay(self):
        for delay, expected in ((5, None), (5.9, None), (7, 'severe'), (10.5, 'aligned'), (15, 'aligned'),
                                (24.5, 'aligned'), (26, 'severe'), (41, None)):
            with self.subTest(delay):
                self.assertEqual(self.state(5, delay=delay), expected)
        for delay in (5, 15):
            report = self.pair(5, delay=delay)
            self.assertEqual(status(report, 'interference'), 'pass')
            self.assertFalse([text for text in report['warnings'] if 'comb' in text])

    def test_the_suggested_delay_helps(self):
        report = self.pair(8)
        change, = report['adjustments']
        self.assertEqual((change['speaker'], change['toe_in_delta_deg']), ('Near', None))
        self.near(change['delay_fill_ms'], 8, 0.02)
        self.assertEqual((report['projected']['interference_before'], report['projected']['interference_after']), (1, 0))


class Judgement(Case):
    def test_a_good_layout(self):
        report = self.evaluate(GOOD, 'pass')
        self.assertEqual((report['adjustments'], report['projected']), ([], None))
        self.assertEqual([(item['strongest_speaker'], item['primary'], item['intelligibility'])
                          for item in report['zones']], [('Bench', True, 'high'), ('Car bay', False, 'high')])
        self.assertEqual(report, ca.evaluate_coverage(copy.deepcopy(GOOD)))
        json.loads(json.dumps(report))

    def test_intelligibility_bands(self):
        for c50, name in ((20, 'high'), (2, 'high'), (1.99, 'moderate'), (-2, 'moderate'), (-2.01, 'reverberant'),
                          (-7, 'reverberant'), (-7.01, 'poor'), (-40, 'poor')):
            self.assertEqual(ca._intelligibility(c50), name)

    def test_clarity(self):
        """One speaker: C50 = 10 log10((D + R (1 - e)) / (R e)), with e the part after 50 ms."""
        for rt60, expected in ((0.7, 'high'), (1.1, 'moderate'), (2, 'reverberant'), (6, 'poor')):
            item = self.evaluate(scene([horn(x=1, z=1.6, elevation=0)], [zone(x=21)], length_m=30, width_m=20,
                                       height_m=5, rt60_s=rt60))['zones'][0]
            late, values = 10 ** (-6 * 0.05 / rt60), []
            for band in item['bands']:
                if band['center_hz'] in SPEECH:
                    ratio = 10 ** (band['direct_to_reverberant_db'] / 10)
                    values.append(10 * math.log10((ratio + 1 - late) / late))
            self.near(item['clarity_c50_db'], sum(values) / 4, 0.002)
            self.assertEqual(item['intelligibility'], expected)

    def test_dull_zones(self):
        report = self.evaluate(DULL, 'fail')
        self.assertEqual(status(report, 'hf_coverage'), 'fail')
        self.assertLess(report['zones'][0]['hf_drop_4khz_db'], -12)
        change, = report['adjustments']
        self.near(change['toe_in_delta_deg'], -150, 0.1)
        self.assertEqual(report['projected']['verdict'], 'pass')
        # In a zone that is not primary it is a warning.
        plan = {**DULL, 'speakers': [horn(azimuth=0)], 'zones': [zone(primary=True), zone('Door', 0.3, 5)]}
        report = self.evaluate(plan)
        self.assertEqual(status(report, 'hf_coverage'), 'warn')
        # Without any primary zone all of them are.
        plan['zones'][0]['primary'] = False
        self.assertEqual(status(self.evaluate(plan), 'hf_coverage'), 'fail')

    def test_the_limits_of_the_treble(self):
        """A 90 degree horn loses 6 dB at 45 degrees and 12 dB at 45 * sqrt(2) = 63.64 degrees."""
        for degrees, expected in ((44.9, 'pass'), (45.1, 'warn'), (63.6, 'warn'), (63.7, 'fail')):
            plan = scene([horn(x=20, y=20, z=1.6, azimuth=degrees, elevation=0)], [zone(x=22, y=20, primary=True)])
            with self.subTest(degrees):
                self.assertEqual(status(self.evaluate(plan), 'hf_coverage'), expected)
                self.assertEqual(status(ca.audit_coverage_plan(plan), 'hf_coverage'), expected)

    def test_mounting(self):
        for height, expected in ((2.7, 'pass'), (2.71, 'fail'), (0.45, 'pass'), (0.44, 'warn'), (0.15, 'warn'),
                                 (0.14, 'fail')):
            with self.subTest(height):
                report = self.evaluate(changed(GOOD, ('speakers', 0, 'z_m'), height))
                self.assertEqual(status(report, 'mounting'), expected)
        for x, z, expected in ((1.8, 2.05, 'fail'), (1.8, 2.1, 'pass'), (1.55, 1.9, 'fail'), (1.45, 1.9, 'pass')):
            with self.subTest(x=x, z=z):
                report = self.evaluate({**GOOD, 'speakers': [horn(x=x, z=z, elevation=-90)]})
                self.assertEqual(status(report, 'mounting'), expected)
        self.assertTrue(any('safety cable' in text for text in self.evaluate(GOOD)['recommendations']))

    def test_adjustments_can_be_made(self):
        """The projected verdict is what comes out if somebody makes the adjustments."""
        for plan in (COMBED, DULL, changed(GOOD, ('speakers', 0, 'z_m'), 2.75), changed(GOOD, ('speakers', 1, 'z_m'), 0.1)):
            report = self.evaluate(plan)
            self.assertTrue(report['adjustments'])
            plan = copy.deepcopy(plan)
            speakers = {item['name']: item for item in plan['speakers']}
            for change in report['adjustments']:
                item = speakers[change['speaker']]
                if change['toe_in_delta_deg'] is not None:
                    item['azimuth_deg'] = math.remainder(item['azimuth_deg'] + change['toe_in_delta_deg'], 360)
                    item['elevation_deg'] -= change['downward_tilt_delta_deg']
                if change['mounting_height_m'] is not None:
                    item['z_m'] = change['mounting_height_m']
                if change['delay_fill_ms'] is not None:
                    item['delay_ms'] = change['delay_fill_ms']
            after = self.evaluate(plan)
            self.assertEqual(after['verdict'], report['projected']['verdict'])
            self.near(min(item['hf_drop_4khz_db'] for item in after['zones']),
                      report['projected']['worst_hf_drop_after_db'], 0.002)
            self.assertLessEqual(len(after['violations']), len(report['violations']))


class Map(Case):
    PLAN = {'room': ROOM, 'speakers': GOOD['speakers']}

    def test_grid(self):
        report = self.map({**self.PLAN, 'grid_x': 7, 'grid_y': 3, 'zones': GOOD['zones']})
        self.assertEqual(report['grid'], {'columns': 7, 'rows': 3, 'cell_length_m': 1, 'cell_width_m': 2,
                                          'listener_height_m': 1.2})
        self.assertEqual([(cell['row'], cell['column'], cell['x_m'], cell['y_m']) for cell in report['cells']],
                         [(row, column, column + 0.5, 2 * row + 1) for row in range(3) for column in range(7)])
        self.assertEqual(report['zones'], [{'name': 'Workbench', 'row': 0, 'column': 1},
                                           {'name': 'Car hood', 'row': 2, 'column': 5}])
        self.assertEqual(len(self.map(self.PLAN)['cells']), 100)

    def test_deterministic(self):
        first, second = (self.map({**copy.deepcopy(self.PLAN), 'grid_x': 9}) for _ in range(2))
        self.assertEqual(json.dumps(first), json.dumps(second))

    def test_a_cell_is_what_evaluate_gives_there(self):
        report = self.map({**self.PLAN, 'grid_x': 5, 'grid_y': 4, 'listener_height_m': 1.6})
        for cell in report['cells'][::3]:
            item = self.evaluate({**GOOD, 'zones': [zone(x=cell['x_m'], y=cell['y_m'])]})['zones'][0]
            for name in ('spl_db', 'direct_db', 'hf_drop_4khz_db', 'direct_to_reverberant_db'):
                self.near(cell[name], item[name], 0.0011)

    def test_symmetry(self):
        plan = {'room': ROOM, 'speakers': [horn(x=0.2, y=3)], 'grid_x': 6, 'grid_y': 6}
        cells = {(cell['row'], cell['column']): cell['direct_db'] for cell in self.map(plan)['cells']}
        for (row, column), level in cells.items():
            self.near(level, cells[5 - row, column], 0.0011)

    def test_limits(self):
        for name in ('grid_x', 'grid_y'):
            for size in (2, 20):
                self.map({**self.PLAN, 'grid_x': 2, 'grid_y': 2, name: size})
            for size in (0, 1, 21, 10_000, -5, 10.0, *BAD_NUMBERS):
                self.refused({**self.PLAN, name: size}, function=ca.build_coverage_map)
        for height in (0.19, 2.8, 3.1, *BAD_NUMBERS):
            self.refused({**self.PLAN, 'listener_height_m': height}, function=ca.build_coverage_map)

    def test_summary(self):
        report = self.map({'room': ROOM, 'speakers': [piston(y=0.3, z=1.3)], 'grid_x': 12, 'grid_y': 10})
        cells, summary = report['cells'], report['summary']
        direct = [cell['direct_db'] for cell in cells]
        ordered = sorted(direct)
        median = (ordered[59] + ordered[60]) / 2
        self.near(summary['median_direct_db'], median, 0.002)
        self.near(summary['direct_spread_db'], ordered[-1] - ordered[0], 0.002)
        levels = [cell['spl_db'] for cell in cells]
        self.near(summary['spl_spread_db'], max(levels) - min(levels), 0.002)
        drops = [cell['hf_drop_4khz_db'] for cell in cells]
        self.near(summary['worst_hf_drop_4khz_db'], min(drops))
        self.near(summary['mean_hf_drop_4khz_db'], sum(drops) / 120, 0.002)
        ratios = [cell['direct_to_reverberant_db'] for cell in cells]
        self.assertEqual((summary['min_direct_to_reverberant_db'], summary['max_direct_to_reverberant_db']),
                         (min(ratios), max(ratios)))
        for name in ('dead', 'hot'):
            found = [[cell['row'], cell['column']] for cell in cells if cell['spot'] == name]
            self.assertEqual((summary[f'{name}_spots'], summary[f'{name}_spot_count']), (found, len(found)))
        self.assertTrue(summary['hot_spots'])
        for cell in cells:
            difference = cell['direct_db'] - median
            if abs(abs(difference) - 6) > 0.01:
                expected = ('dead' if difference < -6 or cell['hf_drop_4khz_db'] < -12 else
                            'hot' if difference > 6 else None)
                self.assertEqual(cell['spot'], expected, cell)
        self.assertEqual(status(report, 'uniformity'), 'warn')

    def test_dead_spots(self):
        report = self.map({'room': ROOM, 'speakers': [horn(x=3.5, y=3, elevation=0, horizontal_deg=40)]})
        self.assertTrue(report['summary']['dead_spots'])
        self.assertEqual(status(report, 'dead_spots'), 'warn')
        ceiling = [horn(f'Ceiling {x} {y}', x, y, 2.6, 0, -90, horizontal_deg=120, vertical_deg=120)
                   for x in (1.75, 5.25) for y in (1.5, 4.5)]
        report = self.map({'room': ROOM, 'speakers': ceiling, 'grid_x': 4, 'grid_y': 4})
        self.assertEqual((report['verdict'], report['summary']['dead_spot_count']), ('pass', 0))

    def test_under_a_speaker(self):
        """A cell at the place of a speaker counts as 0.3 m away: loud, not infinite."""
        report = self.map({'room': ROOM, 'speakers': [horn(x=1.75, y=1.5, z=1.2, elevation=0)], 'grid_x': 2,
                           'grid_y': 2})
        self.near(report['cells'][0]['direct_db'], -20 * math.log10(0.3))


# ---- validation ----------------------------------------------------------------------------------
class Refused(Case):
    PISTON = {**GOOD, 'speakers': [piston()]}

    def test_numbers(self):
        """The limits of every number, for all three functions."""
        numbers = [(GOOD, ('room', 'length_m'), 0.9, 51), (GOOD, ('room', 'width_m'), 0.9, 51),
                   (GOOD, ('room', 'height_m'), 1.7, 12.1), (GOOD, ('speakers', 0, 'x_m'), -0.1, 7.1),
                   (GOOD, ('speakers', 0, 'y_m'), -0.1, 6.1), (GOOD, ('speakers', 0, 'z_m'), 0, 2.8),
                   (GOOD, ('speakers', 0, 'azimuth_deg'), -181, 181),
                   (GOOD, ('speakers', 0, 'elevation_deg'), -91, 91), (GOOD, ('speakers', 0, 'level_db'), -41, 0.1),
                   (GOOD, ('speakers', 0, 'delay_ms'), -1, 51), (GOOD, ('speakers', 0, 'horizontal_deg'), 9, 181),
                   (GOOD, ('speakers', 0, 'vertical_deg'), 9, 181), (GOOD, ('speakers', 0, 'di_db'), -1, 26),
                   (GOOD, ('speakers', 0, 'pattern_control_hz'), 249, 8001), (GOOD, ('zones', 0, 'x_m'), -0.1, 7.1),
                   (GOOD, ('zones', 0, 'y_m'), -0.1, 6.1), (GOOD, ('zones', 0, 'ear_height_m'), 0.1, 2.8),
                   (self.PISTON, ('speakers', 0, 'woofer_diameter_mm'), 49, 501),
                   (self.PISTON, ('speakers', 0, 'tweeter_diameter_mm'), 9, 201),
                   (self.PISTON, ('speakers', 0, 'crossover_hz'), 299, 8001)]
        for plan, path, low, high in numbers:
            for value in (low, high, *BAD_NUMBERS):
                bad = changed(plan, path, value)
                self.refused(bad)
                self.refused(bad, function=ca.build_coverage_map)
                self.audit(bad, 'fail', 'structure')

    def test_rt60(self):
        room = without(ROOM, 'surface_class')
        for value in (0, -1, 0.09, 15.1, *BAD_NUMBERS):
            self.refused({**GOOD, 'room': {**room, 'rt60_s': value}})
        # Even with nearly everything absorbed, a garage of this size rings longer than this.
        self.refused({**GOOD, 'room': {**room, 'rt60_s': 0.12}}, 'too short')
        self.refused({**GOOD, 'room': {**ROOM, 'rt60_s': 1}}, 'either')
        self.evaluate({**GOOD, 'room': {**room, 'rt60_s': 0.14}})

    def test_choices_and_names(self):
        for value in ('Concrete', '', 'grass', 1, True, ['concrete']):
            self.refused(changed(GOOD, ('room', 'surface_class'), value), 'surface_class')
        for value in ('cone', '', 1, True, ['horn'], {}):
            self.refused(changed(GOOD, ('speakers', 0, 'type'), value), 'type')
        for kind in ('speakers', 'zones'):
            for value in ('', '  ', 'x' * 65, 'a\nb', '\x1b[31m', '\u202e', 1, True, ['x']):
                self.refused(changed(GOOD, (kind, 0, 'name'), value), 'name')
            self.refused(changed(GOOD, (kind, 0, 'name'), f" {GOOD[kind][1]['name']} "), 'different')
        for value in (0, 1, 1.0, 'yes', [], {}):
            self.refused(changed(GOOD, ('zones', 0, 'primary'), value), 'primary')

    def test_missing_and_unknown(self):
        for path in ((), ('room',), ('speakers', 0), ('zones', 0)):
            bad = changed(GOOD, (*path, 'gain_db'), 3)
            self.refused(bad, 'unknown field', code='invalid_argument')
            self.refused(bad, 'unknown field', ca.build_coverage_map)
            self.audit(bad, 'fail', 'structure', 'unknown field')
        for name in GOOD:
            self.refused(without(GOOD, name), name, code='missing_parameter')
        for plan, kind, optional in ((GOOD, 'speakers', ('level_db', 'delay_ms')), (self.PISTON, 'speakers', ()),
                                     (GOOD, 'zones', ('primary',))):
            for name in set(plan[kind][0]) - set(optional):
                bad = copy.deepcopy(plan)
                del bad[kind][0][name]
                self.refused(bad)
        for name in ('length_m', 'width_m', 'height_m'):
            self.refused({**GOOD, 'room': without(ROOM, name)}, name, code='missing_parameter')

    def test_wrong_types(self):
        for value in (None, [], 'x', 1, True, NAN, b'{}', object()):
            self.refused(value)
            self.refused(value, function=ca.build_coverage_map)
        for name in GOOD:
            for value in ('x', 1, True, [], [1], {'x': 1}, [[]]):
                self.refused({**GOOD, name: value})

    def test_types_of_speakers(self):
        self.refused(changed(GOOD, ('speakers', 0, 'woofer_diameter_mm'), 165), 'does not belong')
        self.refused(changed(self.PISTON, ('speakers', 0, 'horizontal_deg'), 90), 'does not belong')
        self.refused(changed(GOOD, ('speakers', 0, 'q'), 6), 'either di_db or q')
        self.refused({**GOOD, 'speakers': [horn(di_db=None)]}, 'either di_db or q')
        self.refused({**GOOD, 'speakers': [piston(woofer_diameter_mm=100, tweeter_diameter_mm=100)]}, 'smaller')

    def test_places(self):
        self.refused({**GOOD, 'speakers': [horn('A'), horn('B')]}, 'same place')
        self.refused({**GOOD, 'speakers': [horn('A'), horn('B', x=0.39)]}, 'same place')
        self.refused({**GOOD, 'zones': [zone('A'), zone('B', y=1.55)]}, 'same place')
        self.refused({**GOOD, 'speakers': [horn(x=1.8, z=1.65)]}, 'same place')
        self.evaluate({**GOOD, 'speakers': [horn('A'), horn('B', x=0.41)]})

    def test_too_many(self):
        speakers = [horn(f'Speaker {index}', y=0.5 + 0.5 * index) for index in range(9)]
        zones = [zone(f'Zone {index}', x=1 + 0.4 * index) for index in range(13)]
        self.evaluate({**GOOD, 'speakers': speakers[:8], 'zones': zones[:12]})
        for bad in ({**GOOD, 'speakers': speakers}, {**GOOD, 'zones': zones}):
            self.refused(bad, 'must be a list of 1 to')
            self.audit(bad, 'fail', 'structure', 'must be a list of 1 to')

    def test_oversized(self):
        deep = {}
        for _ in range(5000):
            deep = {'x': deep}
        ring = []
        ring.append(ring)
        for bad in ({**GOOD, 'zones': [1] * 20_001}, {**GOOD, 'room': 'x' * 600_000}, {**GOOD, 'room': deep},
                    {**GOOD, 'zones': ring}):
            for function in (ca.evaluate_coverage, ca.build_coverage_map):
                with self.assertRaises(ca.CoverageAdvisorError) as caught:
                    function(bad)
                self.assertIn('too large or nested too deeply', str(caught.exception))
            self.assertEqual(ca.audit_coverage_plan(bad)['verdict'], 'fail')


# ---- audit ---------------------------------------------------------------------------------------
class Audit(Case):
    def test_a_clean_plan(self):
        report = self.audit(GOOD, 'pass')
        self.assertEqual((report['evaluation_verdict'], status(report, 'claims')), ('pass', 'skipped'))
        claims = without(ca.evaluate_coverage(GOOD), 'inputs')
        plan = {**GOOD, 'schema_version': 1, 'applied': False, 'live_sound_changed': False, 'adjustments': [],
                'eq': [{'speaker': 'Bench', 'freq_hz': 3150, 'gain_db': -3, 'q': 1.4}, {'freq_hz': 200, 'gain_db': 0}],
                'claimed': claims}
        self.assertEqual({item['status'] for item in self.audit(plan, 'pass')['checks']}, {'pass'})

    def test_results_of_evaluate(self):
        for plan in (GOOD, COMBED, DULL):
            result = json.loads(json.dumps(ca.evaluate_coverage(plan)))
            report = self.audit(result, result['verdict'])
            self.assertEqual((report['evaluation_verdict'], status(report, 'claims')), (result['verdict'], 'pass'))

    def test_adjustments_are_made_first(self):
        for plan in (COMBED, DULL):
            result = self.evaluate(plan, 'fail')
            report = self.audit({**plan, 'adjustments': result['adjustments']}, result['projected']['verdict'])
            self.assertNotEqual(report['verdict'], 'fail')
        change = {'speaker': 'Bench', 'mounting_height_m': 2.0}
        for bad in ([{'speaker': 'Bench'}], [{**change, 'speaker': 'Attic'}], [change, change], [without(change, 'speaker')],
                    [{**change, 'gain_db': 3}], [{**change, 'reasons': [1]}], [{**change, 'reasons': 'x'}], {}, 'x', [1],
                    [{'speaker': 'Bench', 'delay_fill_ms': 51}], [{'speaker': 'Bench', 'mounting_height_m': 2.9}],
                    [{'speaker': 'Bench', 'downward_tilt_delta_deg': 70}],
                    *([{**change, 'toe_in_delta_deg': value}] for value in BAD_NUMBERS)):
            self.audit({**GOOD, 'adjustments': bad}, 'fail', 'structure')
        # Nothing that is empty but not a list slips through.
        for bad in ({}, '', 0, False):
            for name in ('adjustments', 'eq'):
                self.audit({**GOOD, name: bad}, 'fail', 'structure', name)
        # An adjustment that breaks a good layout is found.
        self.audit({**GOOD, 'adjustments': [{'speaker': 'Bench', 'toe_in_delta_deg': 150}]}, 'fail', 'hf_coverage')
        self.audit({**GOOD, 'adjustments': [{'speaker': 'Bench', 'mounting_height_m': 2.75}]}, 'fail', 'mounting')

    def test_marked_as_applied(self):
        result = ca.evaluate_coverage(GOOD)
        for plan in (GOOD, result):
            for name in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 1, 'false'):
                    self.audit({**plan, name: value}, 'fail', 'structure', name)
        for version in (0, 2, True, '1', 1.0):
            self.audit({**GOOD, 'schema_version': version}, 'fail', 'structure', 'schema_version')

    def test_tampered(self):
        result = ca.evaluate_coverage(COMBED)
        for path, value in ((('verdict',), 'pass'), (('ok',), True), (('violations',), []), (('checks',), []),
                            (('checks', 3, 'status'), 'pass'), (('max_recommended_gain_db',), 6.0),
                            (('zones', 0, 'intelligibility'), 'high'), (('zones', 0, 'interference'), []),
                            (('zones', 0, 'paths', 0, 'level_db'), 0.0), (('zones', 0, 'primary'), 1),
                            (('speakers', 0, 'bands', 2, 'critical_distance_m'), 9),
                            (('room', 'bands', 0, 'rt60_s'), 0.2), (('projected',), None),
                            (('adjustments', 0, 'delay_fill_ms'), 20), (('recommendations',), ['Add 6 dB.'])):
            self.audit(changed(result, path, value), 'fail', 'claims', 'does not match')
            if path[0] != 'inputs':
                self.audit({**COMBED, 'claimed': {path[0]: changed(result, path, value)[path[0]]}}, 'fail', 'claims')
        # Another layout below the results of the first.
        self.audit(changed(result, ('inputs', 'speakers', 0, 'x_m'), 0.5), 'fail', 'claims')
        self.audit({**GOOD, 'claimed': {'inputs': ca.evaluate_coverage(COMBED)['inputs']}}, 'fail', 'claims')
        for claimed in ({}, [], 'pass', 1, {'approved': True}):
            self.audit({**GOOD, 'claimed': claimed}, 'fail', 'structure')

    def test_boosts(self):
        for gain in (0.001, 0.5, 3, 40):
            report = self.audit({**GOOD, 'eq': [{'freq_hz': 4000, 'gain_db': -3}, {
                'speaker': 'Bench', 'freq_hz': 8000, 'gain_db': gain, 'q': 1}]}, 'fail', 'eq_cut_only', 'eq[1]: boosts')
            self.assertEqual(report['evaluation_verdict'], 'pass')
        for eq in ('x', {}, [1], [{}], [{'freq_hz': 1000}], [{'freq_hz': 10, 'gain_db': -1}],
                   [{'freq_hz': 1000, 'gain_db': -1, 'speaker': 'Attic'}], [{'freq_hz': 1000, 'gain_db': -1, 'q': 0}],
                   [{'freq_hz': 1000, 'gain_db': -1, 'bypass_limiter': True}],
                   [{'freq_hz': 1000, 'gain_db': -1}] * 33,
                   *([{'freq_hz': 1000, 'gain_db': value}] for value in BAD_NUMBERS)):
            self.audit({**GOOD, 'eq': eq}, 'fail', 'structure')
        self.audit(changed(GOOD, ('speakers', 0, 'level_db'), 3), 'fail', 'structure', 'a boost is refused')

    def test_unsafe_layouts(self):
        for plan, check, text in (
                (changed(GOOD, ('speakers', 0, 'z_m'), 2.75), 'mounting', 'below the ceiling'),
                (changed(GOOD, ('speakers', 0, 'z_m'), 0.1), 'mounting', 'above the garage floor'),
                ({**GOOD, 'speakers': [horn(x=1.7, z=1.9, elevation=-60)]}, 'mounting', 'in the way'),
                (COMBED, 'interference', 'severe comb filtering'), (DULL, 'hf_coverage', 'at 4000 Hz')):
            report = self.audit(plan, 'fail', check, text)
            self.assertEqual(report['evaluation_verdict'], 'fail')
            self.assertEqual(status(report, 'structure'), 'pass')

    def test_never_raises(self):
        class Trap(dict):
            def items(self):
                raise RuntimeError('trap')
        for plan in (None, [], {}, 'x', 1, NAN, True, {1: 2}, {'inputs': None}, {'inputs': GOOD}, {**GOOD, 'x': 1},
                     {**GOOD, 'claimed': {'zones': NAN}}, {**GOOD, 'claimed': {'max_recommended_gain_db': HUGE}},
                     {**GOOD, 'claimed': {'zones': INF}}, {**GOOD, 'room': {1, 2}}, Trap(GOOD, x=1),
                     {**ca.evaluate_coverage(GOOD), 'eq': []}):
            report = self.audit(plan, 'fail', 'structure')
            self.assertIsNone(report['evaluation_verdict'])
            self.assertEqual({item['status'] for item in report['checks'][1:]}, {'skipped'})


# ---- command line --------------------------------------------------------------------------------
class Command(Case):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        self.good, self.bad = self.file(GOOD), self.file(COMBED)

    def file(self, value):
        path = self.directory / f'plan-{len(list(self.directory.iterdir()))}.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_one(self, *argv, status=0, stdin=b''):
        """(stdout, stderr), run in this process because that is much faster. Nothing is written."""
        before = sorted((path, path.read_bytes()) for path in self.directory.iterdir())
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', ['garage-audio', 'coverage', *map(str, argv)]), \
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

    def test_as_a_process(self):
        work = self.directory.parent / (self.directory.name + '-work')
        work.mkdir()
        self.addCleanup(work.rmdir)  # fails if something was written
        for argv, expected in ((('evaluate', '-'), 0), (('audit', self.bad), 1), (('map',), 2)):
            done = subprocess.run(
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'coverage',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(GOOD), capture_output=True, text=True,
                timeout=60, check=False,
                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)
            self.assertIs(json.loads(done.stdout)['ok'], expected == 0)

    def test_json(self):
        plan = {**GOOD, 'grid_x': 4, 'grid_y': 3}
        for action, function, value in (('evaluate', ca.evaluate_coverage, GOOD), ('map', ca.build_coverage_map, plan),
                                        ('audit', ca.audit_coverage_plan, GOOD)):
            expected = function(value)
            for argv, stdin in (((self.file(value),), b''), (('--input', self.file(value)), b''),
                                (('-',), json.dumps(value).encode()), (('--input', '-'), json.dumps(value).encode())):
                self.assertEqual(self.json_one(action, *argv, stdin=stdin), expected)

    def test_verdicts(self):
        warned = self.file({**GOOD, 'room': without(ROOM, 'surface_class')})
        for action in ('evaluate', 'audit'):
            self.assertEqual(self.json_one(action, warned)['verdict'], 'warn')
            self.assertEqual(self.json_one(action, self.bad, status=1)['verdict'], 'fail')
        low = self.file(changed(GOOD, ('speakers', 0, 'z_m'), 0.1))
        self.assertEqual(self.json_one('map', low, status=1)['verdict'], 'fail')
        # For an audit a refused value is a finding.
        for value in ([], {}, {**GOOD, 'applied': True}, changed(GOOD, ('zones', 0, 'x_m'), NAN)):
            self.assertEqual(self.json_one('audit', self.file(value), status=1)['verdict'], 'fail')
        # What evaluate prints can be audited.
        text = self.run_one('evaluate', self.good, '--json')[0]
        self.assertEqual(self.json_one('audit', '-', stdin=text.encode())['verdict'], 'pass')

    def test_text(self):
        for action, path, expected, parts in (
                ('evaluate', self.good, 0, ('Coverage of 2 speakers in 2 zones', 'Workbench (primary)', 'Verdict: PASS')),
                ('evaluate', self.bad, 1, ('Verdict: FAIL', 'Violation: Workbench', 'Adjustments:', 'set the delay to',
                                           'Recommended:')),
                ('map', self.good, 0, ('Direct level in dB at 1.2 m', 'Spread')),
                ('audit', self.good, 0, ('Verdict: PASS', 'eq_cut_only'))):
            out, err = self.run_one(action, path, status=expected)
            self.assertEqual(err, '')
            for part in (*parts, ca.SAFETY_RULE):
                self.assertIn(part, out)

    def test_help(self):
        for argv in ((), ('evaluate',), ('map',), ('audit',)):
            out, err = self.run_one(*argv, '--help')
            self.assertEqual(err, '')
            self.assertIn('usage: garage-audio coverage', out)
        self.assertIn('never suggests a boost', ' '.join(self.run_one('--help')[0].split()))

    def test_unreadable_files_are_status_1(self):
        for action in ('evaluate', 'map', 'audit'):
            for path, code in ((self.directory / 'gone.json', 'file_unreadable'), (self.directory, 'file_unreadable'),
                               (self.file('not JSON'), 'invalid_file'), (self.file('[' * 100_000), 'invalid_file')):
                with self.subTest(action=action, path=path.name):
                    self.assertEqual(self.json_one(action, path, status=1)['error']['code'], code)
            for data in (b'\xff{', b'', b' ' * (ca.MAX_INPUT_BYTES + 1)):
                self.assertEqual(self.json_one(action, '-', stdin=data, status=1)['error']['code'], 'invalid_file')
        out, err = self.run_one('evaluate', self.directory / 'gone.json', status=1)
        self.assertEqual(out, '')
        self.assertIn('[file_unreadable]', err)

    def test_refused_values_are_status_2(self):
        for action in ('evaluate', 'map'):
            for value in ([], {}, changed(GOOD, ('zones', 0, 'x_m'), NAN), {**GOOD, 'gain_db': 1}):
                self.assertIs(self.json_one(action, self.file(value), status=2)['ok'], False)
        self.assertEqual(self.json_one('map', self.file({**GOOD, 'grid_x': 21}), status=2)['error']['code'],
                         'invalid_argument')
        for action in ('evaluate', 'map', 'audit'):
            for argv in ((), (self.good, '--input', self.good)):
                self.assertEqual(self.json_one(action, *argv, status=2)['error']['code'], 'missing_parameter')
        out, err = self.run_one('evaluate', status=2)
        self.assertEqual(out, '')
        self.assertIn('[missing_parameter]', err)

    def test_usage_errors_are_status_2(self):
        for argv in ((), ('apply',), ('evaluate', self.good, self.good), ('evaluate', self.good, '--in', 'x'),
                     ('map', self.good, '--grid-x', 5)):
            out, err = self.run_one(*argv, status=2)
            self.assertEqual(out, '')
            self.assertIn('usage:', err)


# ---- agent harness -------------------------------------------------------------------------------
REQUIRED = {'coverage.evaluate': {'room', 'speakers', 'zones'}, 'coverage.coverage_map': {'room', 'speakers'},
            'coverage.audit_plan': {'plan'}}
OPTIONAL = {'coverage.evaluate': set(), 'coverage.audit_plan': set(),
            'coverage.coverage_map': {'zones', 'grid_x', 'grid_y', 'listener_height_m'}}


class Harness(Case):
    ARGUMENTS = {'coverage.evaluate': GOOD, 'coverage.coverage_map': {'room': ROOM, 'speakers': GOOD['speakers']},
                 'coverage.audit_plan': {'plan': GOOD}}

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
        result = self.consistent(self.store.execute(operation, args, None))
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

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('coverage')}, set(REQUIRED))
        contract = (ROOT / 'API_CONTRACT.md').read_text()
        for name, required in REQUIRED.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(set(schema['required']), required)
                self.assertEqual(set(schema['properties']), required | OPTIONAL[name])
                row, = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                keys = re.search(r'`\{([\w,]+)\}` \|$', row)[1].split(',')
                self.assertEqual(set(self.run_op(name, **self.ARGUMENTS[name])), set(keys))
                for argument in required | OPTIONAL[name]:
                    self.assertIn(f'`{argument}`', row)

    def test_the_schemas_are_flat(self):
        """As the contract says: plain objects, checked by the operation."""
        plain = {'type': 'object'}
        for name, schema in OPERATION_SCHEMAS.items():
            if not name.startswith('coverage.'):
                continue
            for argument, rule in schema['properties'].items():
                if argument in ('room', 'plan'):
                    self.assertEqual(rule, plain)
                elif argument in ('speakers', 'zones'):
                    self.assertEqual(rule, {'type': 'array', 'items': plain, 'minItems': 1,
                                            'maxItems': 8 if argument == 'speakers' else 12})
                else:
                    low, high = (0.2, 3) if argument == 'listener_height_m' else (2, 20)
                    self.assertEqual((rule['minimum'], rule['maximum']), (low, high))

    def test_the_fields_in_the_contract(self):
        contract = (ROOT / 'API_CONTRACT.md').read_text()
        section = contract.split('### Speaker coverage operations')[1].split('\n## ')[0]
        for field in (*ca.ROOM_FIELDS, *ca.SPEAKER_FIELDS, *ca.ZONE_FIELDS, *ca.PLAN_FIELDS, *ca.SURFACE_CLASSES,
                      *ca.SPEAKER_TYPES):
            self.assertIn(f'`{field}`', section)
        self.assertIn('{' + ','.join(ca.ADJUSTMENT_FIELDS) + '}', section)

    def test_results_are_those_of_the_module(self):
        self.assertEqual(self.run_op('coverage.evaluate', **COMBED), ca.evaluate_coverage(COMBED))
        plan = {**GOOD, 'grid_x': 5, 'grid_y': 4, 'listener_height_m': 1.6}
        self.assertEqual(self.run_op('coverage.coverage_map', **plan), ca.build_coverage_map(plan))
        self.assertEqual(self.run_op('coverage.audit_plan', plan=GOOD), ca.audit_coverage_plan(GOOD))
        result = self.run_op('coverage.evaluate', **GOOD)
        self.assertEqual(self.run_op('coverage.audit_plan', plan=result)['verdict'], 'pass')

    def test_unsafe_plans_are_results(self):
        self.assertEqual(self.run_op('coverage.evaluate', **DULL)['verdict'], 'fail')
        for plan in ({}, {'x': 1}, DULL, {**GOOD, 'applied': True}, {**GOOD, 'eq': [{'freq_hz': 80, 'gain_db': 6}]},
                     changed(GOOD, ('room', 'length_m'), True)):
            self.assertEqual(self.run_op('coverage.audit_plan', plan=plan)['verdict'], 'fail')

    def test_refusals(self):
        for name, args in self.ARGUMENTS.items():
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in args:
                self.invalid(name, **without(args, field))
                for value in (None, 'x', 1, True):
                    self.invalid(name, **{**args, field: value})
        for name in ('coverage.evaluate', 'coverage.coverage_map'):
            args = {**GOOD}
            for field, value in (('speakers', []), ('speakers', [1]), ('speakers', [{}] * 9), ('zones', []),
                                 ('zones', [{}] * 13)):
                self.invalid(name, **{**args, field: value})
            for path, value in ((('room', 'length_m'), True), (('room', 'x'), 1), (('zones', 0, 'x_m'), 40),
                                (('speakers', 0, 'level_db'), 1), (('speakers', 0, 'type'), 'cone')):
                self.failure(name, **changed(args, path, value))
        args = self.ARGUMENTS['coverage.coverage_map']
        for field in ('grid_x', 'grid_y'):
            for value in (1, 21, 10.5, *BAD_NUMBERS):
                self.invalid('coverage.coverage_map', **args, **{field: value})
        for value in (0.1, 3.1, *BAD_NUMBERS):
            self.invalid('coverage.coverage_map', **args, listener_height_m=value)
        self.failure('coverage.coverage_map', **args, listener_height_m=2.9)

    def test_a_result_that_is_not_safe_is_never_returned(self):
        for change in ({'applied': True}, {'live_sound_changed': True}, {'max_recommended_gain_db': 1}):
            report = {**ca.evaluate_coverage(GOOD), **change}
            with mock.patch.object(ca, 'evaluate_coverage', return_value=report), \
                    self.assertRaises(AgentFailure) as caught:
                self.store.execute('coverage.evaluate', GOOD, None)
            self.assertEqual(caught.exception.code, 'safety_violation')


# ---- repository ----------------------------------------------------------------------------------
class Repository(Case):
    PAGE = ROOT / 'docs/coverage-advisor.md'

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(), re.MULTILINE)
        self.assertEqual(names.count(Path(__file__).name), 1)

    def test_the_commands_in_the_documentation(self):
        """Every command that is followed by its output prints that, with the files that the page shows."""
        text = self.PAGE.read_text()
        files = dict(re.findall(r'<!-- file: ([\w-]+\.json) -->\n+```json\n(.*?)```', text, re.DOTALL))
        examples = re.findall(r'<!-- output: exit (\d) -->\n+```sh\ngarage-audio (.*?)\n```\n+```text\n(.*?)```', text,
                              re.DOTALL)
        self.assertEqual({shlex.split(command)[1] for _, command, _ in examples}, {'evaluate', 'map', 'audit'})
        with tempfile.TemporaryDirectory(prefix='garage-automation-') as directory:
            for name, content in files.items():
                (Path(directory) / name).write_text(content)
            for expected, command, shown in examples:
                argv = [str(Path(directory) / word) if word in files else word for word in shlex.split(command)]
                out = io.StringIO()
                with self.subTest(command), mock.patch.object(sys, 'argv', ['garage-audio', *argv]), \
                        contextlib.redirect_stdout(out):
                    self.assertEqual(cli.main(), int(expected))
                    self.assertEqual(out.getvalue(), shown + ca.SAFETY_RULE + '\n')

    def test_the_operations_in_the_documentation(self):
        examples = re.findall(r'<!-- example: (coverage\.\w+) (\w+) -->\n+```json\n(.*?)```', self.PAGE.read_text(),
                              re.DOTALL)
        self.assertEqual({name for name, *_ in examples}, set(REQUIRED))
        with tempfile.TemporaryDirectory(prefix='garage-automation-') as root:
            store = Store(Path(root).resolve())
            self.addCleanup(store.close)
            for name, verdict, args in examples:
                with self.subTest(name):
                    self.assertEqual(store.execute(name, json.loads(args), None)['verdict'], verdict)

    def test_the_fields_in_the_documentation(self):
        text = self.PAGE.read_text()
        for name in (*ca.ROOM_FIELDS, *ca.SPEAKER_FIELDS, *ca.ZONE_FIELDS, *ca.PLAN_FIELDS, *ca.MAP_FIELDS,
                     *ca.ADJUSTMENT_FIELDS, *ca.CHECKS, *ca.SURFACE_CLASSES, *ca.SPEAKER_TYPES, 'uniformity',
                     'dead_spots'):
            self.assertIn(f'`{name}`', text)

    def test_the_links_in_the_documentation(self):
        text = self.PAGE.read_text()
        anchors = {re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
                   for title in re.findall(r'^#+ (.+)$', text, re.MULTILINE)}
        for target in re.findall(r'\]\(([^)]+)\)', text):
            path, _, anchor = target.partition('#')
            with self.subTest(target):
                self.assertTrue((self.PAGE.parent / path).is_file() if path else anchor in anchors)


if __name__ == '__main__':
    unittest.main()
