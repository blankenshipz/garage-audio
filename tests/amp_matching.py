"""Speaker loads, amplifier power, levels, cable losses, the audit, and the amp_match operations of the agent harness.

Standard library only, on a temporary directory. No device, sound or network. Every value is synthetic, and the
expected numbers are worked out here from the formulas, not taken from the module.
"""
import copy
import json
import math
from pathlib import Path
import re
import socket
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import amp_matching as am
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema, validate

ROOT = Path(__file__).resolve().parents[1]
NAN, INF = math.nan, math.inf
HUGE = 10 ** 400  # an int that no float can hold
# None is not in here: from Python it stands for a value that is not known.
BAD_NUMBERS = (True, False, NAN, INF, -INF, -1, -0.5, HUGE, -HUGE, '4', [4], {})
POSITIVE_ONLY = (0, 0.0, *BAD_NUMBERS)

AMP = {'min_rated_impedance_ohm': 4, 'rated_power_8ohm_w': 100, 'rated_power_4ohm_w': 180}
SPEAKER = {'nominal_impedance_ohm': 8, 'rms_power_w': 100, 'sensitivity_db_1w1m': 88}
CABLE = {'awg': 14, 'length': 5}
GOOD = {'amplifier': AMP, 'speakers': [SPEAKER], 'wiring': 'parallel', 'cable': CABLE, 'target_spl_db': 85}


def speaker(ohm=8, **changes):
    return {**SPEAKER, 'nominal_impedance_ohm': ohm, **changes}


def amp(**changes):
    """The amplifier with changes; None removes a field."""
    return {name: value for name, value in {**AMP, **changes}.items() if value is not None}


def without(data, key):
    return {name: value for name, value in data.items() if name != key}


def db(ratio):
    return 10 * math.log10(ratio)


def copper_ohm(awg, metres, resistivity=1.724e-8):
    """The round-trip resistance, from the definition of AWG: 0.005 inch for 36 and 0.46 inch for 0000."""
    diameter = 0.005 * 0.0254 * (0.46 / 0.005) ** ((36 - awg) / 39)
    return resistivity * 2 * metres / (math.pi * (diameter / 2) ** 2)


def statuses(report):
    return {check['name']: check['status'] for check in report['checks']}


class Case(unittest.TestCase):
    def near(self, value, expected, delta=2e-6):
        self.assertAlmostEqual(value, expected, delta=delta)

    def refused(self, function, *args, **options):
        with self.subTest(function=function.__name__, args=str(args)[:200], options=str(options)[:200]):
            with self.assertRaises(am.AmpMatchingError) as caught:
                function(*args, **options)
            self.assertEqual(am.error_payload(caught.exception),
                             {'code': 'invalid_argument', 'message': str(caught.exception)})
            self.assertTrue(str(caught.exception))
            return str(caught.exception)

    def consistent(self, report):
        """What holds for every report."""
        self.assertIs(report['applied'], False)
        self.assertEqual(report['schema_version'], 1)
        found = {check['status'] for check in report['checks']}
        self.assertLessEqual(found, {'pass', 'warn', 'fail', 'skipped'})
        worst = 'fail' if 'fail' in found else 'warn' if 'warn' in found else 'pass'
        self.assertEqual((report['verdict'], report['ok']), (worst, worst != 'fail'))
        self.assertEqual(bool(report['violations']), worst == 'fail')
        self.assertEqual(bool(report['recommendations']), worst != 'pass')
        json.dumps(report, allow_nan=False)
        return report


class SpeakerLoad(Case):
    def load(self, speakers, *args, **options):
        report = self.consistent(am.calculate_speaker_load(speakers, *args, **options))
        self.assertEqual([check['name'] for check in report['checks']], ['load_impedance'])
        return report['load']

    def test_known_loads(self):
        eight = {'nominal_impedance_ohm': 8}
        for count, wiring, size, nominal, strings in (
                (1, 'parallel', None, 8, 1), (1, 'series', None, 8, 1), (2, 'parallel', None, 4, 2),
                (2, 'series', None, 16, 1), (4, 'parallel', None, 2, 4), (4, 'series_parallel', None, 8, 2),
                (4, 'series_parallel', 2, 8, 2), (6, 'series_parallel', 2, 16 / 3, 3),
                (6, 'series_parallel', 3, 12, 2), (64, 'parallel', None, 0.125, 64)):
            for speakers in ([{**eight, 'count': count}], [eight] * count):
                if len(speakers) > am.MAX_SPEAKER_ENTRIES:
                    continue
                with self.subTest(count=count, wiring=wiring, size=size, entries=len(speakers)):
                    load = self.load(speakers, wiring, size)
                    self.near(load['nominal_impedance_ohm'], nominal)
                    self.near(load['min_impedance_ohm'], 0.8 * nominal)
                    self.near(load['max_impedance_ohm'], 4 * nominal)
                    self.assertIs(load['min_impedance_assumed'], True)
                    self.assertEqual((load['speaker_count'], load['parallel_strings'], load['speakers_per_string']),
                                     (count, strings, count // strings))

    def test_mixed_impedances(self):
        four, eight = {'nominal_impedance_ohm': 4}, {'nominal_impedance_ohm': 8}
        self.near(self.load([four, eight])['nominal_impedance_ohm'], 8 / 3)
        self.near(self.load([four, eight], 'series')['nominal_impedance_ohm'], 12)
        # The order of the list decides which speakers share a string.
        self.near(self.load([four, four, eight, eight], 'series_parallel')['nominal_impedance_ohm'], 16 / 3)
        self.near(self.load([four, eight, four, eight], 'series_parallel')['nominal_impedance_ohm'], 6)
        for wiring, verdict in (('parallel', 'pass'), ('series', 'warn')):
            report = am.calculate_speaker_load([four, eight], wiring, amp_min_impedance_ohm=1)
            self.assertEqual(report['verdict'], verdict)

    def test_stated_minimum(self):
        load = self.load([{'nominal_impedance_ohm': 8, 'min_impedance_ohm': 6, 'max_impedance_ohm': 40, 'count': 2}])
        self.near(load['min_impedance_ohm'], 3)
        self.near(load['max_impedance_ohm'], 20)
        self.assertIs(load['min_impedance_assumed'], False)
        load = self.load([{'nominal_impedance_ohm': 8, 'min_impedance_ohm': 6}, {'nominal_impedance_ohm': 8}])
        self.assertIs(load['min_impedance_assumed'], True)

    def test_overload(self):
        for ohm, minimum, severity in ((8, 4, 'none'), (5, 4, 'none'), (4.99, 4, 'overload'), (4, 4, 'overload'),
                                       (2.5, 4, 'overload'), (2.49, 4, 'short_circuit'), (1, 8, 'short_circuit')):
            with self.subTest(ohm=ohm, minimum=minimum):
                report = am.calculate_speaker_load([{'nominal_impedance_ohm': ohm}], amp_min_impedance_ohm=minimum)
                self.consistent(report)
                self.assertEqual(report['load']['overload_severity'], severity)
                self.assertIs(report['load']['amp_overload'], severity != 'none')
                self.assertEqual(report['verdict'], 'pass' if severity == 'none' else 'fail')
                self.assertEqual('short circuit' in ''.join(report['violations']), severity == 'short_circuit')

    def test_a_minimum_above_the_nominal_impedance_is_refused(self):
        """F-05: it would raise the minimum of the load and so hide an overload."""
        amplifier = amp(rated_power_4ohm_w=160)
        for minimum in (8.01, 10, 12):
            forged = speaker(min_impedance_ohm=minimum, count=3)
            for function, *args in ((am.calculate_speaker_load, [{'nominal_impedance_ohm': 8, 'min_impedance_ohm': minimum}]),
                                    (am.match_amplifier_power, amplifier, [forged]),
                                    (am.evaluate_amp_matching, amplifier, [forged])):
                self.refused(function, *args)
            report = self.consistent(am.audit_amp_matching_plan({'amplifier': amplifier, 'speakers': [forged],
                                                                 'wiring': 'parallel', 'cable': CABLE}))
            self.assertEqual((report['verdict'], statuses(report)['structure']), ('fail', 'fail'))
            self.assertIn('min_impedance_ohm: must not be above the nominal impedance', report['violations'][0])
        for part in (speaker(count=3), speaker(min_impedance_ohm=8, count=3)):
            report = am.match_amplifier_power(amplifier, [part])
            self.assertEqual((statuses(report)['load_impedance'], report['load']['overload_severity']), ('fail', 'overload'))
        self.assertTrue(am.calculate_speaker_load([{'nominal_impedance_ohm': 8, 'min_impedance_ohm': 8}], 'parallel', None,
                                                  8)['ok'])

    def test_the_load_is_never_judged_by_more_than_the_nominal_impedance(self):
        """F-05, the second line of defence: past the check of the speaker, too."""
        forged = {'count': 3, 'nominal_impedance_ohm': 8.0, 'min_impedance_ohm': 12.0, 'max_impedance_ohm': 32.0,
                  'min_impedance_assumed': False}
        findings = am._Findings()
        load = am._load([forged], 'parallel', 1, 4.0, findings)
        self.near(load['min_impedance_ohm'], 8 / 3)
        self.assertEqual((load['overload_severity'], load['amp_overload']), ('overload', True))
        self.assertEqual(findings.verdict()['verdict'], 'fail')

    def test_advice_names_a_safe_wiring(self):
        eight = {'nominal_impedance_ohm': 8, 'count': 4}
        report = am.calculate_speaker_load([eight], amp_min_impedance_ohm=4)
        self.assertIn('series_parallel with 2 speakers in each string', report['recommendations'][0])
        self.assertTrue(am.calculate_speaker_load([eight], 'series_parallel', 2, 4)['ok'])
        report = am.calculate_speaker_load([{'nominal_impedance_ohm': 2}], amp_min_impedance_ohm=4)
        self.assertIn('higher impedance', report['recommendations'][0])

    def test_without_an_amplifier_nothing_is_passed(self):
        report = am.calculate_speaker_load([{'nominal_impedance_ohm': 8}])
        self.assertEqual(statuses(report), {'load_impedance': 'skipped'})
        self.assertIsNone(report['load']['amp_overload'])
        self.assertIsNone(report['load']['overload_severity'])

    def test_wiring_refused(self):
        four = [{'nominal_impedance_ohm': 8, 'count': 4}]
        for wiring in ('', 'Parallel', 'bridge', None, True, 1, ['series']):
            self.refused(am.calculate_speaker_load, four, wiring)
        for size in (0, 1, -2, 3, 4, 33, 2.0, True, '2', NAN, INF, [2]):
            self.refused(am.calculate_speaker_load, four, 'series_parallel', size)
        for wiring in ('series', 'parallel'):
            self.refused(am.calculate_speaker_load, four, wiring, 2)
        self.refused(am.calculate_speaker_load, [{'nominal_impedance_ohm': 8}], 'series_parallel')

    def test_speakers_refused(self):
        eight = {'nominal_impedance_ohm': 8}
        for speakers in (None, [], {}, eight, 'eight', 8, [None], [8], [{}], [eight] * 33, [{**eight, 'count': 65}],
                         [{**eight, 'count': 33}] * 2, [{**eight, 'ohm': 8}], [{**eight, 1: 8}]):
            self.refused(am.calculate_speaker_load, speakers)
        for field in ('nominal_impedance_ohm', 'min_impedance_ohm', 'max_impedance_ohm'):
            for value in (*POSITIVE_ONLY, 0.09, 1001):
                self.refused(am.calculate_speaker_load, [{**eight, field: value}])
        for count in (0, -1, 1.0, True, '1', NAN, INF, HUGE):
            self.refused(am.calculate_speaker_load, [{**eight, 'count': count}])
        for name in ('', '  ', 'a\nb', 'a' * 65, 1, True):
            self.refused(am.calculate_speaker_load, [{**eight, 'name': name}])
        for changes in ({'min_impedance_ohm': 12.1}, {'max_impedance_ohm': 7.9},
                        {'min_impedance_ohm': 10, 'max_impedance_ohm': 9}):
            self.refused(am.calculate_speaker_load, [{**eight, **changes}])
        for minimum in (*POSITIVE_ONLY, 0.49, 8.1):
            self.refused(am.calculate_speaker_load, [eight], amp_min_impedance_ohm=minimum)


class Power(Case):
    def match(self, amplifier=AMP, speakers=(SPEAKER,), *args, **options):
        report = self.consistent(am.match_amplifier_power(amplifier, list(speakers), *args, **options))
        self.assertEqual(statuses(report)['cable'], 'skipped')
        self.assertIsNone(report['cable'])
        # Never more current than at the lowest rating.
        power = report['power']
        self.assertLessEqual(math.sqrt(power['amp_power_w'] / power['amp_load_ohm']), power['max_current_a'] + 1e-5)
        self.near(power['speaker_power_w'], power['amp_power_w'])
        return report

    def test_power_into_a_load(self):
        for ohm, watts, limit in ((8, 100, 'rated'), (4, 180, 'rated'),
                                  (6, 100 * 1.8 ** (math.log(8 / 6) / math.log(2)), 'rated'),
                                  (math.sqrt(32), math.sqrt(100 * 180), 'rated'),
                                  (16, 50, 'voltage'), (32, 25, 'voltage'),
                                  (2, 90, 'current'), (1, 45, 'current')):
            with self.subTest(ohm=ohm):
                power = self.match(speakers=[speaker(ohm)])['power']
                self.near(power['amp_power_w'], watts)
                self.assertEqual(power['limited_by'], limit)
                self.near(power['max_current_a'], math.sqrt(180 / 4))

    def test_power_is_monotonic_between_the_ratings(self):
        values = [self.match(speakers=[speaker(4 + step / 4)])['power']['amp_power_w'] for step in range(17)]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertTrue(all(100 <= value <= 180 for value in values))

    def test_a_single_rating(self):
        only_8 = amp(rated_power_4ohm_w=None)
        for ohm, watts, limit in ((8, 100, 'rated'), (16, 50, 'voltage'), (6, 75, 'current'), (4, 50, 'current')):
            power = self.match(only_8, [speaker(ohm)])['power']
            self.near(power['amp_power_w'], watts)
            self.assertEqual(power['limited_by'], limit)
        report = self.match(only_8, [speaker(6, min_impedance_ohm=5)])
        self.assertIn('no power rating below 8 ohm', ' '.join(report['warnings']))
        only_4 = amp(rated_power_8ohm_w=None)
        self.near(self.match(only_4)['power']['amp_power_w'], 90)

    def test_shares(self):
        for ohms, wiring, watts in (((8, 8), 'parallel', (90, 90)), ((8, 8), 'series', (25, 25)),
                                    ((12, 6), 'parallel', (60, 120)), ((12, 4), 'series', (37.5, 12.5)),
                                    ((8,) * 4, 'series_parallel', (25,) * 4)):
            with self.subTest(ohms=ohms, wiring=wiring):
                report = self.match(speakers=[speaker(ohm) for ohm in ohms], wiring=wiring)
                self.assertEqual(len(report['power']['speakers']), len(watts))
                for entry, expected in zip(report['power']['speakers'], watts):
                    self.near(entry['available_power_w'], expected)
                    self.near(entry['power_ratio'], expected / 100)
        entry, = self.match(speakers=[speaker(count=2)])['power']['speakers']
        self.near(entry['available_power_w'], 90)  # of each, not of both

    def test_too_much_power(self):
        for rms, peak, status in ((100, None, 'pass'), (100 / 1.5, None, 'pass'), (66, None, 'warn'),
                                  (25, None, 'warn'), (24.9, None, 'fail'), (80, 90, 'warn'), (80, 100, 'pass')):
            with self.subTest(rms=rms, peak=peak):
                part = speaker(rms_power_w=rms, **({} if peak is None else {'peak_power_w': peak}))
                report = self.match(speakers=[part])
                self.assertEqual(statuses(report)['amplifier_power'], status)
                self.assertIs(report['power']['overpowered'], status != 'pass')
                self.near(report['power']['safe_continuous_power_w'], min(100, rms))
                self.near(report['power']['safe_peak_power_w'], min(100, peak or 2 * rms))
                if status != 'pass':
                    self.assertIn('overheat', ' '.join(report['violations'] + report['warnings']))

    def test_too_much_power_below_the_lowest_rating(self):
        """F-04: the heat is judged by the full voltage, and the level still by the current of the rating."""
        only_8 = amp(rated_power_4ohm_w=None)
        report = self.match(only_8, [speaker(4, min_impedance_ohm=4, rms_power_w=40)], distance_m=1)
        self.near(report['power']['amp_power_w'], 50)
        self.assertEqual((report['power']['limited_by'], report['power']['overpowered']), ('current', True))
        self.near(report['power']['speakers'][0]['power_ratio'], 1.25)
        self.near(report['spl']['continuous_spl_db'], 88 + db(40))
        self.assertEqual((report['verdict'], statuses(report)['load_impedance']), ('fail', 'pass'))
        self.assertIn('can get 200.0 W, 5.0 times its continuous rating of 40 W', report['violations'][0])
        # 500 W at 8 ohm is up to 2000 W at 2 ohm, so 500 W for each of four.
        four = [speaker(count=4, min_impedance_ohm=8)]
        report = self.match(amp(rated_power_8ohm_w=500, rated_power_4ohm_w=None, min_rated_impedance_ohm=2), four)
        self.near(report['power']['speaker_power_w'], 125)
        self.assertIs(report['power']['overpowered'], True)
        self.assertIn('can get 500.0 W, 5.0 times', report['violations'][0])

    def test_the_most_power_into_a_load(self):
        only_8, both = {8.0: 100.0}, {4.0: 180.0, 8.0: 100.0}
        for ratings, ohm, watts in ((only_8, 8, 100), (only_8, 16, 50), (only_8, 4, 200), (only_8, 2, 400), (both, 4, 180),
                                    (both, 2, 360), (both, 16, 50)):
            self.near(am._most_power(ratings, ohm), watts)
            self.assertGreaterEqual(am._most_power(ratings, ohm), am._amp_power(ratings, ohm)[0])
        # The resistance of a cable counts here too: 192 W are just less than 4 times 48 W, and 200 W are more.
        only = amp(rated_power_4ohm_w=None)
        part = speaker(4, min_impedance_ohm=4, rms_power_w=48)
        self.assertLess(800 * 4 / (4 + copper_ohm(14, 5)) ** 2, 4 * 48)
        for cable, status in ((CABLE, 'warn'), (None, 'fail')):
            report = am.evaluate_amp_matching(only, [part], cable=cable)
            self.assertEqual(statuses(report)['amplifier_power'], status)

    def test_the_weakest_speaker_limits_all(self):
        # In parallel at 4 ohm each gets half, so 20 W for one means 40 W for both.
        report = self.match(speakers=[speaker(), speaker(rms_power_w=20, peak_power_w=30)])
        self.near(report['power']['safe_continuous_power_w'], 40)
        self.near(report['power']['safe_peak_power_w'], 60)
        self.assertEqual(report['verdict'], 'fail')

    def test_too_little_power(self):
        weak = [speaker(rms_power_w=201)]
        report = self.match(speakers=weak)
        self.assertEqual(statuses(report)['amplifier_power'], 'warn')
        self.assertIs(report['power']['underpowered'], True)
        self.assertIn('clip', ' '.join(report['warnings']))
        self.assertIs(self.match(speakers=[speaker(rms_power_w=200)])['power']['underpowered'], False)
        # A target level says more than the rule of thumb.
        self.assertEqual(statuses(self.match(speakers=weak, target_spl_db=80))['amplifier_power'], 'pass')

    def test_level(self):
        report = self.match(distance_m=2, room_gain_db=3)
        level = report['spl']
        self.near(level['distance_attenuation_db'], 6.0206, 1e-4)
        self.near(level['continuous_spl_1m_db'], 108)
        self.near(level['peak_spl_1m_db'], 108)
        self.near(level['continuous_spl_db'], 108 - 6.0206 + 3, 1e-4)
        self.near(level['max_average_spl_db'], 108 - 6.0206 + 3 - 12, 1e-4)
        self.assertIsNone(level['headroom_db'])
        self.near(self.match(distance_m=1)['spl']['continuous_spl_db'], 108)
        self.near(self.match(distance_m=0.5)['spl']['continuous_spl_db'], 108 + 6.0206, 1e-4)
        self.near(self.match()['spl']['distance_attenuation_db'], 20 * math.log10(2.5))
        # The rating of the speaker, not the amplifier, counts for the continuous level.
        level = self.match(speakers=[speaker(rms_power_w=50)], distance_m=1)['spl']
        self.near(level['continuous_spl_db'], 88 + db(50))
        self.near(level['peak_spl_db'], 108)

    def test_level_of_several_speakers(self):
        one = self.match(distance_m=1)['spl']['continuous_spl_db']
        # Two in parallel: 180 W together, and equal speakers add up by power.
        two = self.match(speakers=[speaker(count=2)], distance_m=1)['spl']['continuous_spl_db']
        self.near(two, 88 + db(180))
        self.near(two - one, 2.552725)
        mixed = self.match(speakers=[speaker(), speaker(sensitivity_db_1w1m=98)], distance_m=1)['spl']
        self.near(mixed['continuous_spl_db'], db(90 * 10 ** 8.8 + 90 * 10 ** 9.8))

    def test_sensitivity_at_2v83(self):
        for ohm, change in ((8, 0), (4, -3.0103), (16, 3.0103), (6, -1.249387)):
            part = without(speaker(ohm, sensitivity_db_2v83_1m=91), 'sensitivity_db_1w1m')
            entry, = self.match(speakers=[part])['power']['speakers']
            self.near(entry['sensitivity_db_1w1m'], 91 + change, 1e-4)

    def test_target_level(self):
        # 88 dB at 1 W and 1 m: an average of 88 dB needs 1 W, and peaks 12 dB higher need 15.85 W.
        report = self.match(distance_m=1, target_spl_db=88)
        self.near(report['power']['required_average_power_w'], 1)
        self.near(report['power']['required_peak_power_w'], 10 ** 1.2)
        self.near(report['spl']['headroom_db'], 8)
        self.assertEqual(statuses(report)['headroom'], 'pass')
        self.near(self.match(distance_m=1, target_spl_db=88, crest_factor_db=0)['spl']['headroom_db'], 20)
        for target, status, words in ((96, 'pass', ''), (96.1, 'warn', 'clips on peaks'), (108, 'warn', 'on peaks'),
                                      (108.1, 'fail', 'all the time')):
            with self.subTest(target=target):
                report = self.match(distance_m=1, target_spl_db=target)
                self.assertEqual(statuses(report)['headroom'], status)
                self.assertIn(words, ' '.join(report['violations'] + report['warnings']))
                self.assertIs(report['power']['underpowered'], status != 'pass')

    def test_target_beyond_the_speakers(self):
        weak = [speaker(rms_power_w=40, peak_power_w=50)]
        for target, crest, status in ((88 + db(39), 0, 'pass'), (88 + db(41), 0, 'fail'), (90, 14.9, 'pass'),
                                      (90, 15.1, 'warn')):
            with self.subTest(target=target, crest=crest):
                report = self.match(speakers=weak, distance_m=1, target_spl_db=target, crest_factor_db=crest)
                self.assertEqual(statuses(report)['headroom'], status)
                self.assertIs(report['power']['underpowered'], False)

    def test_an_overload_fails_whatever_the_power_is(self):
        report = self.match(speakers=[speaker(4)])
        self.assertEqual(statuses(report)['load_impedance'], 'fail')
        self.assertEqual(report['verdict'], 'fail')
        self.near(report['power']['amp_power_w'], 180)

    def test_amplifier_refused(self):
        for value in (None, [], 'amp', 100, {}, without(AMP, 'min_rated_impedance_ohm'),
                      {'min_rated_impedance_ohm': 4}, amp(power=100), amp(name=''), amp(name=1),
                      amp(min_rated_impedance_ohm=6), amp(rated_power_4ohm_w=211),
                      amp(damping_reference_ohm=8), amp(damping_factor=100, output_impedance_ohm=0.1),
                      amp(damping_reference_ohm=8, output_impedance_ohm=0.1)):
            self.refused(am.match_amplifier_power, value, [SPEAKER])
        for field in without(dict.fromkeys(am.AMPLIFIER_FIELDS), 'name'):
            for value in POSITIVE_ONLY:
                self.refused(am.match_amplifier_power, amp(**{field: value}), [SPEAKER])
        self.match(amp(rated_power_4ohm_w=210))

    def test_speaker_refused(self):
        for part in (without(SPEAKER, 'rms_power_w'), without(SPEAKER, 'sensitivity_db_1w1m'),
                     speaker(sensitivity_db_2v83_1m=88), speaker(peak_power_w=99), speaker(watts=1)):
            self.refused(am.match_amplifier_power, AMP, [part])
        for field in ('rms_power_w', 'peak_power_w', 'sensitivity_db_1w1m'):
            for value in POSITIVE_ONLY:
                self.refused(am.match_amplifier_power, AMP, [speaker(**{field: value})])
        for value in POSITIVE_ONLY:
            part = without(speaker(sensitivity_db_2v83_1m=value), 'sensitivity_db_1w1m')
            self.refused(am.match_amplifier_power, AMP, [part])

    def test_room_refused(self):
        for field, beyond in (('distance_m', (0, 0.09, 1001)), ('target_spl_db', (0, 29, 141)),
                              ('crest_factor_db', (-0.1, 31)), ('room_gain_db', (-0.1, 13))):
            for value in (*BAD_NUMBERS, *beyond):
                self.refused(am.match_amplifier_power, AMP, [SPEAKER], **{field: value})


class Cable(Case):
    def cable(self, *args, **options):
        report = self.consistent(am.calculate_cable_loss(*args, **options))
        self.assertEqual([check['name'] for check in report['checks']], ['cable'])
        return report['cable']

    def test_resistance(self):
        # Printed tables have 13.17 ohm per km for 16 AWG, 20.95 for 18 and 5.211 for 12.
        for awg, per_km in ((12, 5.211), (16, 13.17), (18, 20.95)):
            self.near(self.cable(awg, 10)['resistance_ohm'], 20 * per_km / 1000, 1e-3)
        for awg in range(10, 23):
            with self.subTest(awg=awg):
                self.near(self.cable(awg, 10)['resistance_ohm'], copper_ohm(awg, 10))
                self.near(self.cable(awg, 10, 'm', 'cca')['resistance_ohm'], copper_ohm(awg, 10, 2.76e-8))
        one, two = self.cable(16, 7), self.cable(16, 14)
        self.near(two['resistance_ohm'], 2 * one['resistance_ohm'])
        self.assertEqual((one['length_m'], one['round_trip_length_m']), (7, 14))
        feet, metres = self.cable(16, 50, 'ft'), self.cable(16, 15.24)
        self.assertEqual(feet, metres)

    def test_cca_needs_a_thicker_cable(self):
        copper, cca = self.cable(16, 10), self.cable(16, 10, conductor_material='cca')
        self.near(cca['resistance_ohm'] / copper['resistance_ohm'], 2.76 / 1.724, 1e-4)
        self.assertGreater(cca['power_loss_db'], copper['power_loss_db'])
        self.assertLess(cca['recommended_awg'], copper['recommended_awg'])

    def test_loss_damping_and_tilt(self):
        ohm = copper_ohm(16, 10)
        cable = self.cable(16, 10, load_impedance_ohm=4, load_min_impedance_ohm=3, load_max_impedance_ohm=20,
                           amp_damping_factor=200)
        self.near(cable['resistance_pct_of_load'], 100 * ohm / 4, 1e-4)
        self.near(cable['power_loss_db'], 20 * math.log10((4 + ohm) / 4))
        self.near(cable['power_loss_pct'], 100 * (1 - (4 / (4 + ohm)) ** 2), 1e-4)
        self.near(cable['power_loss_pct'], 100 * (1 - 10 ** (-cable['power_loss_db'] / 10)), 1e-4)
        self.near(cable['amp_output_impedance_ohm'], 0.04)
        self.near(cable['effective_damping_factor'], 4 / (0.04 + ohm), 1e-4)
        self.near(cable['response_tilt_db'], 20 * math.log10(20 / (20 + ohm) * (3 + ohm) / 3))
        both = ohm + 0.04
        self.near(cable['response_tilt_with_amp_db'], 20 * math.log10(20 / (20 + both) * (3 + both) / 3))

    def test_output_impedance(self):
        for options, ohm, source in (({}, 0.08, 'assumed'), ({'amp_damping_factor': 400}, 0.02, 'damping_factor'),
                                     ({'amp_damping_factor': 400, 'damping_reference_ohm': 4}, 0.01, 'damping_factor'),
                                     ({'amp_output_impedance_ohm': 0.5}, 0.5, 'output_impedance')):
            cable = self.cable(12, 5, **options)
            self.near(cable['amp_output_impedance_ohm'], ohm)
            self.assertEqual(cable['amp_output_impedance_source'], source)
        for options in ({'damping_reference_ohm': 8}, {'amp_damping_factor': 100, 'amp_output_impedance_ohm': 0.1},
                        {'damping_reference_ohm': 8, 'amp_output_impedance_ohm': 0.1}):
            self.refused(am.calculate_cable_loss, 12, 5, **options)

    def test_recommended_gauge(self):
        for length, load, material in ((1, 8, 'copper'), (5, 8, 'copper'), (10, 4, 'copper'), (15, 8, 'cca'),
                                       (30, 4, 'copper'), (60, 4, 'copper'), (500, 2, 'copper')):
            with self.subTest(length=length, load=load, material=material):
                allowed = load * min(0.05, 10 ** (0.5 / 20) - 1)
                resistivity = am.CONDUCTOR_RESISTIVITY[material]
                fitting = [awg for awg in range(10, 23) if copper_ohm(awg, length, resistivity) <= allowed]
                cable = self.cable(16, length, conductor_material=material, load_impedance_ohm=load)
                self.assertEqual(cable['recommended_awg'], max(fitting, default=None))
                self.assertIs(cable['meets_target'], copper_ohm(16, length, resistivity) <= allowed)
                self.near(cable['max_length_m'], allowed / copper_ohm(16, 1, resistivity))
        # Each of the two targets can be the stricter one.
        self.near(self.cable(16, 10, target_loss_db=0.1)['max_length_m'],
                  8 * (10 ** 0.005 - 1) / copper_ohm(16, 1))
        self.near(self.cable(16, 10, target_resistance_pct=1)['max_length_m'], 0.08 / copper_ohm(16, 1))
        longest = self.cable(16, 10)['max_length_m']
        self.assertTrue(self.cable(16, longest - 1e-4)['meets_target'])
        self.assertFalse(self.cable(16, longest + 1e-4)['meets_target'])

    def test_verdicts(self):
        self.assertEqual(am.calculate_cable_loss(14, 5)['verdict'], 'pass')
        report = am.calculate_cable_loss(18, 50, 'ft', load_impedance_ohm=4)
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('Use 12 AWG copper or thicker', report['recommendations'][0])
        report = am.calculate_cable_loss(22, 200)
        self.assertGreater(report['cable']['power_loss_db'], 3)
        self.assertEqual(report['verdict'], 'fail')
        self.assertIsNone(report['cable']['recommended_awg'])
        self.assertIn('too thin', report['recommendations'][0])
        # The loss is fine, but the amplifier has no control over the speaker.
        report = am.calculate_cable_loss(10, 1, amp_output_impedance_ohm=2)
        self.assertEqual(report['verdict'], 'warn')
        self.assertEqual(report['recommendations'], ['Use an amplifier with a lower output impedance.'])

    def test_refused(self):
        for awg in (9, 23, 0, -1, 16.0, True, '16', None, NAN, INF, HUGE):
            self.refused(am.calculate_cable_loss, awg, 10)
        for length in (None, *POSITIVE_ONLY, 1000.1):
            self.refused(am.calculate_cable_loss, 16, length)
        self.refused(am.calculate_cable_loss, 16, 3281, 'ft')
        self.cable(16, 3280, 'ft')
        for value in ('', 'cm', 'M', None, True, 1, ['m']):
            self.refused(am.calculate_cable_loss, 16, 10, value)
        for value in ('', 'silver', 'Copper', None, True, 1, ['copper']):
            self.refused(am.calculate_cable_loss, 16, 10, 'm', value)
        for field in ('load_impedance_ohm', 'load_min_impedance_ohm', 'load_max_impedance_ohm', 'amp_damping_factor',
                      'amp_output_impedance_ohm', 'target_loss_db', 'target_resistance_pct'):
            for value in POSITIVE_ONLY:
                self.refused(am.calculate_cable_loss, 16, 10, **{field: value})
        for value in POSITIVE_ONLY:
            self.refused(am.calculate_cable_loss, 16, 10, amp_damping_factor=100, damping_reference_ohm=value)
        for options in ({'load_impedance_ohm': None}, {'target_loss_db': 3.1}, {'target_resistance_pct': 41},
                        {'load_min_impedance_ohm': 13}, {'load_max_impedance_ohm': 7}):
            self.refused(am.calculate_cable_loss, 16, 10, **options)


class System(Case):
    def test_a_good_system(self):
        report = self.consistent(am.evaluate_amp_matching(**GOOD))
        self.assertEqual(statuses(report), dict.fromkeys(am.CHECKS[1:], 'pass'))
        self.assertEqual((report['violations'], report['warnings'], report['recommendations']), ([], [], []))

    def test_the_cable_takes_its_part(self):
        ohm = copper_ohm(14, 5)
        report = am.evaluate_amp_matching(**GOOD)
        total = 100 * 8 / (8 + ohm)
        power = report['power']
        self.near(power['amp_load_ohm'], 8 + ohm)
        self.near(power['amp_power_w'], total)
        self.near(power['speaker_power_w'], total * 8 / (8 + ohm))
        self.near(power['speaker_power_w'] + power['cable_power_w'], power['amp_power_w'])
        # Alone, the same cable has the same loss.
        alone = am.calculate_cable_loss(14, 5)['cable']
        self.assertEqual(report['cable'], alone)
        self.near(db(100 / power['speaker_power_w']), alone['power_loss_db'], 1e-5)

    def test_a_cable_is_no_protection(self):
        report = self.consistent(am.evaluate_amp_matching(AMP, [speaker(4)], cable={'awg': 22, 'length': 20}))
        self.assertGreater(report['load']['min_impedance_ohm'] + report['cable']['resistance_ohm'], 4)
        self.assertEqual(statuses(report)['load_impedance'], 'fail')

    def test_arguments_are_repeated_and_not_changed(self):
        given = copy.deepcopy(GOOD)
        inputs = am.evaluate_amp_matching(**given)['inputs']
        self.assertEqual(given, GOOD)
        self.assertEqual(set(inputs), set(am.PLAN_FIELDS))
        self.assertEqual({name: inputs[name] for name in GOOD}, GOOD)
        self.assertEqual((inputs['distance_m'], inputs['crest_factor_db'], inputs['room_gain_db']), (2.5, 12, 0))
        self.assertIsNot(inputs['amplifier'], given['amplifier'])

    def test_cable_refused(self):
        for cable in ([], 'cable', 14, True, {}, {'awg': 14}, {'length': 5}, {'awg': None, 'length': 5},
                      {**CABLE, 'awg': 14.0}, {**CABLE, 'length': 0}, {**CABLE, 'length': NAN},
                      {**CABLE, 'gauge': 14}, {**CABLE, 'length_unit': 'cm'}, {**CABLE, 'load_impedance_ohm': 8},
                      {**CABLE, 'target_loss_db': True}, {**CABLE, 'target_resistance_pct': INF}):
            self.refused(am.evaluate_amp_matching, AMP, [SPEAKER], cable=cable)


class Audit(Case):
    def audit(self, plan, verdict):
        with self.subTest(plan=repr(plan)[:200]):
            report = self.consistent(am.audit_amp_matching_plan(plan))
            self.assertEqual(report['verdict'], verdict)
            self.assertEqual(tuple(check['name'] for check in report['checks']), am.CHECKS)
            return report

    def unreadable(self, plan):
        report = self.audit(plan, 'fail')
        if report:
            self.assertEqual(statuses(report), {'structure': 'fail', **dict.fromkeys(am.CHECKS[1:], 'skipped')})
            self.assertEqual(len(report['violations']), 1)
        return report

    def test_pass(self):
        self.audit(GOOD, 'pass')
        self.audit({**GOOD, 'applied': False, 'schema_version': 1}, 'pass')

    def test_warn(self):
        for plan in (without(GOOD, 'cable'), {**GOOD, 'speakers': [speaker(rms_power_w=60)]},
                     {**GOOD, 'cable': {'awg': 18, 'length': 15}},
                     {**GOOD, 'cable': {**CABLE, 'target_loss_db': 1}},
                     {**GOOD, 'cable': {**CABLE, 'target_resistance_pct': 10}},
                     without({**GOOD, 'speakers': [speaker(16, count=2)]}, 'wiring')):
            self.audit(plan, 'warn')
        self.audit(without(GOOD, 'wiring'), 'pass')  # one speaker has nothing to wire

    def test_fail(self):
        for plan, check in (({**GOOD, 'speakers': [speaker(count=2)]}, 'load_impedance'),
                            ({**GOOD, 'speakers': [speaker(rms_power_w=10)]}, 'amplifier_power'),
                            ({**GOOD, 'target_spl_db': 120}, 'headroom'),
                            ({**GOOD, 'cable': {'awg': 22, 'length': 200}}, 'cable')):
            self.assertEqual(statuses(self.audit(plan, 'fail'))[check], 'fail')

    def test_malformed_plans(self):
        loop = {}
        loop['amplifier'] = loop
        deep = []
        for _ in range(5000):
            deep = [deep]

        class Hostile(dict):
            def items(self):
                raise RuntimeError('no')
        for plan in (None, {}, [], [GOOD], 'plan', 1, True, NAN, loop, {'speakers': deep}, Hostile(GOOD),
                     without(GOOD, 'amplifier'), without(GOOD, 'speakers'), {**GOOD, 'amplifier': None},
                     {**GOOD, 'speakers': None}, {**GOOD, 'speakers': {}}, {**GOOD, 'speakers': deep},
                     {**GOOD, 'speakers': [SPEAKER] * 33}, {**GOOD, 'extra': 1}, {**GOOD, 1: 1},
                     {**GOOD, 'applied': True}, {**GOOD, 'applied': 0}, {**GOOD, 'applied': 'false'},
                     {**GOOD, 'schema_version': 2}, {**GOOD, 'schema_version': True},
                     {**GOOD, 'schema_version': 1.0}, {**GOOD, 'wiring': 'star'}, {**GOOD, 'wiring': True},
                     {'inputs': None}, {'inputs': []}, {'inputs': {}}, {'inputs': {**GOOD, 'x': 1}}):
            self.unreadable(plan)
        for field in ('distance_m', 'target_spl_db', 'crest_factor_db', 'room_gain_db', 'speakers_per_string',
                      'cable'):
            for value in (True, NAN, INF, -INF, -1, HUGE, '1', [1]):
                self.unreadable({**GOOD, field: value})
        for value in (True, NAN, INF, -INF, 0, -4, HUGE, '4'):
            self.unreadable({**GOOD, 'amplifier': amp(min_rated_impedance_ohm=value)})
            self.unreadable({**GOOD, 'speakers': [speaker(value)]})
            self.unreadable({**GOOD, 'cable': {**CABLE, 'length': value}})

    def test_a_result_can_be_audited(self):
        report = json.loads(json.dumps(am.evaluate_amp_matching(**GOOD)))
        self.audit(report, 'pass')
        # The verdict of the plan does not count.
        bad = am.evaluate_amp_matching(**{**GOOD, 'speakers': [speaker(count=2)]})
        self.audit({**bad, 'ok': True, 'verdict': 'pass', 'violations': []}, 'fail')

    def test_a_tampered_result(self):
        report = am.evaluate_amp_matching(**GOOD)
        for part, name, value in (('load', 'min_impedance_ohm', 8), ('power', 'speaker_power_w', 50),
                                  ('spl', 'headroom_db', 20), ('cable', 'resistance_ohm', 0.01)):
            tampered = copy.deepcopy(report)
            self.assertNotEqual(tampered[part][name], value)
            tampered[part][name] = value
            self.assertIn(f'{part}: does not match', self.unreadable(tampered)['violations'][0])
            self.unreadable({**report, part: None})
        changed = copy.deepcopy(report)
        changed['inputs']['speakers'][0]['nominal_impedance_ohm'] = 16
        self.unreadable(changed)
        self.unreadable({**report, 'applied': True})
        self.unreadable({**report, 'extra': 1})


# ---- agent harness -------------------------------------------------------------------------------
REQUIRED = {'amp_match.evaluate': ['amplifier', 'speakers'], 'amp_match.cable_loss': ['awg', 'length'],
            'amp_match.audit': ['plan']}
OPTIONAL = {
    'amp_match.evaluate': ['wiring', 'speakers_per_string', 'cable', 'distance_m', 'target_spl_db', 'crest_factor_db',
                           'room_gain_db'],
    'amp_match.cable_loss': ['length_unit', 'conductor_material', 'load_impedance_ohm', 'load_min_impedance_ohm',
                             'load_max_impedance_ohm', 'amp_damping_factor', 'damping_reference_ohm',
                             'amp_output_impedance_ohm', 'target_loss_db', 'target_resistance_pct'],
    'amp_match.audit': []}
# The result keys that API_CONTRACT.md documents.
RESULTS = {
    'amp_match.evaluate': 'applied,schema_version,ok,verdict,inputs,load,power,spl,cable,checks,violations,warnings,'
                          'recommendations',
    'amp_match.cable_loss': 'applied,schema_version,ok,verdict,cable,checks,violations,warnings,recommendations',
    'amp_match.audit': 'applied,schema_version,ok,verdict,checks,violations,warnings,recommendations'}
ARGUMENTS = {'amp_match.evaluate': GOOD, 'amp_match.cable_loss': CABLE, 'amp_match.audit': {'plan': GOOD}}


class Harness(Case):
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
        """The result, which is only advice: nothing is applied or stored, and the arguments stay as they are."""
        before = copy.deepcopy(args)
        result = self.consistent(self.store.execute(operation, args, None))
        self.assertEqual(repr(args), repr(before))
        self.assertEqual(self.files(), self.stored)
        self.assertEqual(set(result), set(RESULTS[operation].split(',')))
        return result

    def failure(self, operation, **args):
        """Accepted by the schema and refused by the calculation."""
        with self.subTest(operation=operation, args=str(args)[:200]):
            with self.assertRaises(AgentFailure) as caught:
                self.store.execute(operation, args, None)
            self.assertEqual(caught.exception.code, 'invalid_request')
            self.assertTrue(caught.exception.message)
            self.assertEqual(self.files(), self.stored)

    def invalid(self, operation, **args):
        """Refused by the schema, before any calculation."""
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('amp_match')}, set(REQUIRED))
        contract = (ROOT / 'API_CONTRACT.md').read_text()
        for name, required in REQUIRED.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(sorted(schema['required']), sorted(required))
                self.assertEqual(set(schema['properties']), {*required, *OPTIONAL[name]})
                rows = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                self.assertEqual(len(rows), 1)
                self.assertIn('`{' + RESULTS[name] + '}`', rows[0])

    def test_dispatch(self):
        for name, args in ARGUMENTS.items():
            result = self.run_op(name, **args)
            self.assertEqual(result['verdict'], 'pass')
            self.assertEqual(result, self.run_op(name, **args))
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in REQUIRED[name]:
                self.invalid(name, **without(args, field))
        self.assertEqual(self.run_op('amp_match.evaluate', **GOOD), am.evaluate_amp_matching(**GOOD))

    def test_a_result_survives_json_and_an_audit(self):
        result = json.loads(json.dumps(self.run_op('amp_match.evaluate', **GOOD)))
        self.assertEqual(self.run_op('amp_match.audit', plan=result)['verdict'], 'pass')

    def test_unsafe_systems_are_results(self):
        short = {**GOOD, 'speakers': [speaker(count=8)]}
        result = self.run_op('amp_match.evaluate', **short)
        self.assertEqual((result['verdict'], result['load']['overload_severity']), ('fail', 'short_circuit'))
        self.assertEqual(self.run_op('amp_match.audit', plan=short)['verdict'], 'fail')
        self.assertEqual(self.run_op('amp_match.cable_loss', awg=22, length=300)['verdict'], 'fail')

    def test_unreadable_plans_are_results(self):
        for plan in ({}, {'amplifier': 1}, {**GOOD, 'distance_m': NAN}, {**GOOD, 'speakers': [{}]},
                     {**GOOD, 'applied': True}):
            self.assertEqual(statuses(self.run_op('amp_match.audit', plan=plan))['structure'], 'fail')
        for plan in (None, [], 'plan', 1, True):
            self.invalid('amp_match.audit', plan=plan)

    def test_nested_values_refused(self):
        for changes in ({'amplifier': {}}, {'amplifier': amp(min_rated_impedance_ohm=True)},
                        {'amplifier': amp(rated_power_8ohm_w=NAN)}, {'amplifier': amp(extra=1)},
                        {'speakers': [{}]}, {'speakers': [speaker(-8)]}, {'speakers': [speaker('8')]},
                        {'speakers': [speaker(count=65)]}, {'speakers': [speaker(extra=1)]},
                        {'cable': {}}, {'cable': {**CABLE, 'awg': 23}}, {'cable': {**CABLE, 'length': INF}},
                        {'speakers_per_string': 2}, {'wiring': 'series_parallel'}):
            self.failure('amp_match.evaluate', **{**GOOD, **changes})
        # In feet the schema allows more than 1000, which is too much in metres.
        self.failure('amp_match.cable_loss', awg=16, length=1001)
        self.run_op('amp_match.cable_loss', awg=16, length=1001, length_unit='ft')
        self.failure('amp_match.cable_loss', **CABLE, damping_reference_ohm=8)
        self.failure('amp_match.cable_loss', **CABLE, load_min_impedance_ohm=20)

    def test_schema_violations(self):
        for field, low, high in (('distance_m', 0.1, 1000), ('target_spl_db', 30, 140), ('crest_factor_db', 0, 30),
                                 ('room_gain_db', 0, 12)):
            for value in (low - 1e-6, high + 1e-6, True, '1', None, [], NAN, INF, -INF, HUGE):
                self.invalid('amp_match.evaluate', **{**GOOD, field: value})
            for value in (low, high):
                self.run_op('amp_match.evaluate', **{**GOOD, field: value})
        for field, low, high in (('load_impedance_ohm', 0.1, 1000), ('amp_damping_factor', 0.1, 100_000),
                                 ('amp_output_impedance_ohm', 1e-5, 100), ('target_loss_db', 0.01, 3),
                                 ('target_resistance_pct', 0.1, 40)):
            for value in (low * 0.99, high * 1.01, True, '1', None, NAN, INF, HUGE):
                self.invalid('amp_match.cable_loss', **CABLE, **{field: value})
            for value in (low, high):
                self.run_op('amp_match.cable_loss', **CABLE, **{field: value})
        for changes in ({'amplifier': []}, {'amplifier': None}, {'speakers': SPEAKER}, {'speakers': []},
                        {'speakers': [1]}, {'speakers': [SPEAKER] * 33}, {'wiring': 'star'}, {'wiring': None},
                        {'cable': None}, {'cable': []}, {'speakers_per_string': 1}, {'speakers_per_string': 33},
                        {'speakers_per_string': 2.0}, {'speakers_per_string': True}):
            self.invalid('amp_match.evaluate', **{**GOOD, **changes})
        for changes in ({'awg': 9}, {'awg': 23}, {'awg': 14.0}, {'awg': True}, {'awg': '14'}, {'length': 0},
                        {'length': -1}, {'length': NAN}, {'length': True}, {'length': 3281}, {'length_unit': 'cm'},
                        {'conductor_material': 'silver'}):
            self.invalid('amp_match.cable_loss', **{**CABLE, **changes})

    def test_an_applied_result_is_never_returned(self):
        with mock.patch.object(am, 'evaluate_amp_matching', return_value={'applied': True}), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute('amp_match.evaluate', copy.deepcopy(GOOD), None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_schemas_are_fast(self):
        largest = {**GOOD, 'speakers': [SPEAKER] * am.MAX_SPEAKER_ENTRIES}
        for name, args in {**ARGUMENTS, 'amp_match.evaluate': largest}.items():
            with self.subTest(name):
                schema, begun = OPERATION_SCHEMAS[name], time.process_time()
                for _ in range(200):
                    validate(schema, args)
                # Usually far below 0.2 s. CPU time, and a wide margin, because the machine may be busy.
                self.assertLess(time.process_time() - begun, 5)


class Repository(unittest.TestCase):
    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(), re.MULTILINE)
        self.assertEqual(names.count(Path(__file__).name), 1)

    def test_the_examples_in_the_documentation(self):
        """Every JSON example that is followed by a result gives that result, as far as it is shown."""
        page = (ROOT / 'docs/amp-matching.md').read_text()
        examples = re.findall(r'<!-- example: (amp_match\.\w+) -->\n+```json\n(.*?)```.*?```json\n(.*?)```', page,
                              re.DOTALL)
        self.assertEqual([name for name, *_ in examples], list(REQUIRED))
        with tempfile.TemporaryDirectory(prefix='garage-automation-') as root:
            store = Store(Path(root).resolve())
            self.addCleanup(store.close)
            for name, args, shown in examples:
                with self.subTest(name):
                    self.contains(store.execute(name, json.loads(args), None), json.loads(shown))

    def contains(self, result, shown):
        if isinstance(shown, dict):
            for key, value in shown.items():
                self.contains(result[key], value)
        else:
            self.assertEqual(result, shown)

    def test_the_links_in_the_documentation(self):
        page = ROOT / 'docs/amp-matching.md'
        text = page.read_text()
        anchors = {re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
                   for title in re.findall(r'^#+ (.+)$', text, re.MULTILINE)}
        for target in re.findall(r'\]\(([^)]+)\)', text):
            path, _, anchor = target.partition('#')
            with self.subTest(target):
                self.assertTrue((page.parent / path).is_file() if path else anchor in anchors)


if __name__ == '__main__':
    unittest.main()
