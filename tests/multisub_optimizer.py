"""Summing several subs, the search for their alignment, its safety limits, the audit and the command.

Standard library only, on calculated rooms and temporary directories. No device, sound or network.
"""
import cmath
import contextlib
import copy
import functools
import io
import json
import math
from pathlib import Path
import re
import tempfile
import unittest

from garage_audio import cli
from garage_audio import multisub_optimizer as ms

FREQS = [20.0, 30.0, 40.0, 50.0, 60.0, 80.0, 100.0, 120.0]
NAN, INF = math.nan, math.inf
BAD_NUMBERS = (NAN, INF, -INF, True, None, '4', [4], {}, 10 ** 400)
BAND = {'type': 'Peaking', 'freq_hz': 45.0, 'gain_db': -6.0, 'q': 4.0}
# Written in pieces, so that this file does not match its own patterns.
HOST_SPECIFIC = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/d' r'ev/|/ho' r'me/|/Use' r'rs/|\.ts\.n' r'et|\.loc' r'al\b')


def curve(gain=1.0, delay_ms=0.0, freqs=FREQS):
    return [complex(gain * cmath.exp(-2j * math.pi * freq * delay_ms / 1000)) for freq in freqs]


def system(*rows, freqs=FREQS):
    return {'freqs_hz': list(freqs), 'responses': [list(row) for row in rows]}


@functools.lru_cache(maxsize=None)
def _plan_text(source, max_peq, ported):
    return json.dumps(ms.optimize_multisub(source, max_peq=max_peq, ported_tuning_hz=ported))


def plan_for(source='living_room_opposing', max_peq=0, ported=None):
    """A fresh copy of a plan that is calculated only once."""
    return json.loads(_plan_text(source, max_peq, ported))


class Case(unittest.TestCase):
    def near(self, value, expected, delta=0.002):
        self.assertAlmostEqual(value, expected, delta=delta)

    def refused(self, function, *args, code=None, **options):
        with self.assertRaises(ms.MultisubError) as caught:
            function(*args, **options)
        if code:
            self.assertEqual(caught.exception.code, code, str(caught.exception))
        return str(caught.exception)

    def assert_safe(self, plan, tunings):
        """The limits, spelled out here again instead of trusting the audit."""
        self.assertIs(plan['applied'], False)
        self.assertEqual(len(plan['subwoofers']), len(tunings))
        self.assertEqual(min(sub['delay_ms'] for sub in plan['subwoofers']), 0)
        self.assertEqual(max(sub['trim_db'] for sub in plan['subwoofers']), 0)
        for sub, tuning in zip(plan['subwoofers'], tunings):
            self.assertTrue(0 <= sub['delay_ms'] <= 25, sub)
            self.assertTrue(-12 <= sub['trim_db'] <= 0, sub)
            self.assertIn(sub['polarity'], ('normal', 'inverted'))
            if tuning is None:
                self.assertIsNone(sub['subsonic_hpf'])
            else:
                self.assertGreaterEqual(sub['subsonic_hpf']['freq_hz'], 15)
                self.near(sub['subsonic_hpf']['freq_hz'], max(15, .7 * tuning), .051)
                self.assertGreaterEqual(sub['subsonic_hpf']['order'], 2)
            for band in sub['peq']:
                self.assertLessEqual(band['gain_db'], 0)
        for band in plan['shared_peq']:
            self.assertTrue(-12 <= band['gain_db'] <= 0 and .5 <= band['q'] <= 10, band)
        self.assertEqual((plan['safety']['ok'], plan['safety']['safe'], plan['safety']['violations']), (True, True, []))


class Physics(Case):
    def test_two_equal_subs_add_6_db(self):
        result = ms.simulate_multisub_response(system([curve()], [curve()]))
        for level in result['seats'][0]['level_db']:
            self.near(level, 20 * math.log10(2))
        for name in ('seat_std_db', 'flatness_std_db', 'spread_db', 'headroom_delta_db', 'summation_loss_db'):
            self.near(result[name], 0)

    def test_cancellation_is_rescued_by_polarity(self):
        data = system([curve()], [curve(-1.0)])
        self.assertLess(max(ms.simulate_multisub_response(data)['mean_db']), -100)
        flipped = ms.simulate_multisub_response(data, [{}, {'polarity': 'inverted'}])
        self.near(min(flipped['mean_db']), 6.021)
        plan = ms.optimize_multisub(data)
        self.assertEqual([sub['polarity'] for sub in plan['subwoofers']], ['normal', 'inverted'])
        self.assertEqual([sub['delay_ms'] for sub in plan['subwoofers']], [0, 0])
        self.near(plan['after']['summation_loss_db'], 0)

    def test_cancellation_is_rescued_by_delay(self):
        # 10 ms is half a period at 50 Hz: a null there, a perfect sum at 100 Hz.
        data = system([curve()], [curve(delay_ms=10)])
        levels = dict(zip(FREQS, ms.simulate_multisub_response(data)['mean_db']))
        self.assertLess(levels[50], -100)
        self.near(levels[100], 6.021)
        aligned = ms.simulate_multisub_response(data, [{'delay_ms': 10}, {}])
        self.near(min(aligned['mean_db']), 6.021)
        plan = ms.optimize_multisub(data)
        self.assertEqual([sub['delay_ms'] for sub in plan['subwoofers']], [10, 0])
        self.near(plan['after']['summation_loss_db'], 0)

    def test_delay_is_an_exact_phase_shift(self):
        result = ms.simulate_multisub_response(system([curve()], [curve()]), [{}, {'delay_ms': 3.7}])
        for freq, level in zip(FREQS, result['mean_db']):
            self.near(level, 20 * math.log10(abs(2 * math.cos(math.pi * freq * .0037))), .001)

    def test_trim_is_exact(self):
        result = ms.simulate_multisub_response(system([curve()], [curve()]), [{}, {'trim_db': -6}])
        self.near(result['mean_db'][0], 20 * math.log10(1 + 10 ** -.3), .001)
        self.near(result['headroom_delta_db'], 20 * math.log10((1 + 10 ** -.3) / 2), .001)

    def test_metrics_by_hand(self):
        # Seats at 0 and 6 dB everywhere, one sub 200 dB down so that it adds nothing.
        silent, loud = 1e-9, 10 ** .3
        result = ms.simulate_multisub_response(system([curve(), curve(loud)], [curve(silent), curve(silent)]))
        for name, expected in (('seat_std_db', 3), ('seat_spread_db', 6), ('spread_db', 6), ('flatness_std_db', 0)):
            self.near(result[name], expected)

    def test_peaking_biquad(self):
        for gain in (-12.0, -6.0, -.5):
            self.near(20 * math.log10(abs(ms.peaking_response(45, gain, 4, 45))), gain, 1e-6)
            self.near(abs(ms.peaking_response(45, gain, 4, 2000)), 1, 1e-3)
            for freq in range(5, 500, 5):
                self.assertLessEqual(abs(ms.peaking_response(45, gain, 4, freq)), 1 + 1e-12)
        plain = system([curve()], [curve()])
        cut = ms.simulate_multisub_response(plain, [{}, {}], shared_peq=[{**BAND, 'freq_hz': 50}])
        self.near(cut['mean_db'][FREQS.index(50)], 6.021 - 6)
        own = ms.simulate_multisub_response(plain, [{'peq': [{**BAND, 'freq_hz': 50}]}, {'peq': None}])
        self.near(own['mean_db'][FREQS.index(50)], 20 * math.log10(1 + 10 ** -.3))

    def test_highpass_biquads(self):
        for (kind, order), corner in (((('ButterworthHighpass'), 2), -3.0103), (('ButterworthHighpass', 4), -3.0103),
                                      (('LinkwitzRileyHighpass', 2), -6.0206), (('LinkwitzRileyHighpass', 4), -6.0206)):
            def level(freq):
                return 20 * math.log10(abs(ms.highpass_response(kind, order, 25, freq)))
            with self.subTest(kind=kind, order=order):
                self.near(level(25), corner, 1e-3)
                self.near(level(1000), 0, .01)
                self.near(level(2.5) - level(1.25), 6.02 * order, .1)

    def test_protection_changes_the_sum(self):
        protected = {'port_tuning_hz': 35, 'subsonic_hpf': ms.subsonic_highpass(35)}
        plain = system([curve()], [curve()])
        result = ms.simulate_multisub_response(plain, [protected, protected])
        self.assertLess(result['mean_db'][0], 0)
        self.near(result['mean_db'][-1], 6.02, .05)
        self.near(result['headroom_delta_db'], 0)  # the baseline is protected too

    def test_both_forms_of_a_curve_and_points_outside(self):
        freqs = [10.0, *FREQS, 200.0]
        values = curve(.5, 4, freqs)
        polar = {'mag_db': [20 * math.log10(abs(value)) for value in values],
                 'phase_deg': [math.degrees(cmath.phase(value)) for value in values]}
        cartesian = {'re': [value.real for value in values], 'im': [value.imag for value in values]}
        first, second = (ms.simulate_multisub_response(system([form], [form], freqs=freqs))
                         for form in (polar, cartesian))
        self.assertEqual(first, second)
        self.assertEqual(first['freqs_hz'], FREQS)
        self.assertIn('2 points outside', first['notes'][0])


class Room(Case):
    def test_deterministic_and_json_ready(self):
        for preset in ms.ROOM_PRESETS:
            data = ms.generate_synthetic_room_responses(preset=preset)
            self.assertEqual(json.dumps(data), json.dumps(ms.generate_synthetic_room_responses(preset=preset)))
            self.assertEqual((data['freqs_hz'][0], data['freqs_hz'][-1]), (20, 120))
            self.assertEqual(ms.simulate_multisub_response(json.loads(json.dumps(data))),
                             ms.simulate_multisub_response(preset))

    def test_axial_mode(self):
        # In 6 m the first length mode is at 28.6 Hz: a peak at the wall, nothing of it in the middle.
        def levels(seat_x):
            data = ms.generate_synthetic_room_responses(
                (6, 4, 2.5), [(0, 2, 1.25), (0, 2, 1.25)], [(seat_x, 2, 1.25)], rt60_s=1.5,
                freqs_hz=[22, 343 / 12, 36])
            return [math.hypot(re, im) for re, im in zip(*data['responses'][0][0].values())]
        wall, middle = levels(6), levels(3)
        self.assertGreater(wall[1], 3 * max(wall[0], wall[2]))
        self.assertGreater(wall[1], 5 * middle[1])

    def test_reciprocal(self):
        points = [(1, 1, .3), (4, 3, 1.1)]
        first = ms.generate_synthetic_room_responses((6, 4, 2.5), points, points)
        self.assertEqual(first['responses'][0][1], first['responses'][1][0])

    def test_preset_in_another_room(self):
        data = ms.generate_synthetic_room_responses((8, 6, 3), preset='garage_dual_corners')
        self.assertEqual(data['room']['dimensions_m'], [8, 6, 3])
        self.assertEqual(data['room']['subs_m'][0], [.4, .36, .36])

    def test_refused(self):
        make, subs, seats = ms.generate_synthetic_room_responses, [(1, 1, 1), (2, 1, 1)], [(3, 3, 1)]
        self.refused(make, code='invalid_room')
        self.refused(make, preset='cathedral', code='unknown_preset')
        self.refused(make, preset=['x'], code='unknown_preset')
        self.refused(make, subs_m=subs, preset='garage_dual_corners', code='invalid_room')
        for size in ((6, 4), (6, 4, 100), (0, 4, 3), 6, 'big', *((6, bad, 3) for bad in BAD_NUMBERS)):
            self.refused(make, size, subs, seats, code='invalid_room')
        self.refused(make, (6, 4, 3), subs[:1], seats, code='invalid_room')
        self.refused(make, (6, 4, 3), subs * 3, seats, code='invalid_room')
        self.refused(make, (6, 4, 3), subs, [], code='invalid_room')
        self.refused(make, (6, 4, 3), subs, seats * 7, code='invalid_room')
        self.refused(make, (6, 4, 3), subs, [(7, 1, 1)], code='invalid_room')
        self.refused(make, (6, 4, 3), subs, seats, rt60_s=0, code='invalid_room')
        self.refused(make, (6, 4, 3), subs, seats, freqs_hz=[10, 20, 30], code='invalid_room')


class Optimize(Case):
    def test_repeatable(self):
        again = ms.optimize_multisub('living_room_opposing', max_peq=3, ported_tuning_hz=[35, None])
        first = ms.optimize_multisub('living_room_opposing', max_peq=3, ported_tuning_hz=[35, None])
        self.assertEqual(json.dumps(first).encode(), json.dumps(again).encode())

    def test_many_points_in_a_very_narrow_band(self):
        # Between two grid points, around a single one, and around two.
        for low, high in ((50.0, 50.3), (20.0, 20.1), (50.0, 51.5), (50.0, 53.0)):
            for count in (97, 200):
                freqs = [low + (high - low) * index / (count - 1) for index in range(count)]
                with self.subTest(low=low, high=high, count=count):
                    data = system([curve(freqs=freqs), curve(.8, 3, freqs)], [curve(.9, 4, freqs), curve(1, 1, freqs)],
                                  freqs=freqs)
                    search = ms._Search(ms._System(data), [None, None], 48000)
                    self.assertTrue(ms.MIN_POINTS <= len(search.freqs) <= ms.SEARCH_POINTS)
                    self.assert_safe(ms.optimize_multisub(data), [None, None])

    def test_less_difference_between_seats(self):
        for name, seat, spread in (('living_room_opposing', .5, 4), ('theater_quad_midpoints', .2, 10)):
            with self.subTest(name):
                plan = plan_for(name)
                self.assertGreater(plan['improvement']['seat_std_db_reduction'], seat)
                self.assertGreater(plan['improvement']['spread_db_reduction'], spread)
                self.assert_safe(plan, [None] * len(plan['subwoofers']))

    def test_seats_come_first_and_a_trade_is_stated(self):
        # Two symmetric corners leave no alignment that also narrows the range by much.
        plan = plan_for('garage_dual_corners')
        self.assertGreater(plan['improvement']['seat_std_db_reduction'], .5)
        for name, label in (('spread_db', 'range from lowest'), ('flatness_std_db', 'flatness')):
            worse = plan['after'][name] > plan['before'][name]
            self.assertEqual(any(label in note and 'got worse' in note for note in plan['notes']), worse)

    def test_numbers_match_a_new_simulation(self):
        for plan in (plan_for(), plan_for('garage_dual_corners', 4, 35.0)):
            source = {'room': plan['source']['room']}
            result = ms.simulate_multisub_response(source, plan)
            for name, value in plan['after'].items():
                self.near(result[name], value, 1e-9)
            for name in ('seat_std_db', 'flatness_std_db', 'spread_db'):
                self.near(plan['improvement'][name + '_reduction'], plan['before'][name] - plan['after'][name])
            self.assertEqual(plan['before']['headroom_delta_db'], 0)

    def test_peq_only_cuts_and_flattens(self):
        without, plan = plan_for('garage_dual_corners', 0, 35.0), plan_for('garage_dual_corners', 4, 35.0)
        self.assertTrue(1 <= len(plan['shared_peq']) <= 4)
        self.assertLess(plan['after']['flatness_std_db'], without['after']['flatness_std_db'])
        self.near(plan['after']['seat_std_db'], without['after']['seat_std_db'])  # the same for all seats
        self.assert_safe(plan, [35, 35])
        self.assertEqual(without['shared_peq'], [])

    def test_ported_forms(self):
        data = system([curve()], [curve(delay_ms=2)])
        for given, tunings in ((35, [35, 35]), ([20, None], [20, None]), ({'sub_2': 50.0}, [None, 50]),
                               (10, [10, 10]), (80, [80, 80])):
            with self.subTest(given):
                plan = ms.optimize_multisub(data, ported_tuning_hz=given)
                self.assert_safe(plan, tunings)
                self.assertEqual([item['subwoofer'] for item in plan['subsonic_filters']],
                                 [index + 1 for index, tuning in enumerate(tunings) if tuning])
        self.assertEqual(ms.subsonic_highpass(20)['freq_hz'], 15)
        self.assertEqual(ms.subsonic_highpass(35)['freq_hz'], 24.5)

    def test_extreme_input_stays_inside_the_limits(self):
        for rows in (([curve()], [curve(delay_ms=60)]), ([curve(100)], [curve(.001)]),
                     ([curve(), curve(delay_ms=9)], [curve(5, 3), curve(-2)], [curve(.1, 24), curve(3, 1)])):
            plan = ms.optimize_multisub(system(*rows), max_peq=6)
            self.assert_safe(plan, [None] * len(rows))
            self.assertLessEqual(plan['after']['seat_std_db'], plan['before']['seat_std_db'])

    def test_many_points(self):
        freqs = [20 + index / 5 for index in range(501)]
        data = system([curve(freqs=freqs)], [curve(delay_ms=6, freqs=freqs)], freqs=freqs)
        plan = ms.optimize_multisub(data)
        self.assertEqual(plan['source']['points'], 501)
        self.near(plan['after']['summation_loss_db'], 0, .01)

    def test_input_is_not_changed(self):
        data = ms.generate_synthetic_room_responses(preset='living_room_opposing')
        before, plan = copy.deepcopy(data), plan_for()
        kept = copy.deepcopy(plan)
        ms.simulate_multisub_response(data, plan)
        ms.audit_multisub_plan(plan)
        self.assertEqual((data, plan), (before, kept))

    def test_refused(self):
        good = system([curve()], [curve()])
        for value in (-1, 7, 1.0, True, None, '2'):
            self.refused(ms.optimize_multisub, good, max_peq=value)
        for value in (0, 5, 300, NAN, 'x', [35], [35, 35, 35], {'other': 35}, [35, True], 10 ** 400):
            self.refused(ms.optimize_multisub, good, ported_tuning_hz=value)
        for value in (0, 48000.0, NAN, '48000', None):
            self.refused(ms.optimize_multisub, good, sample_rate_hz=value)

    def test_refused_responses(self):
        one = curve()
        for data in (None, 5, [], {}, {'responses': []}, {**system([one], [one]), 'extra': 1},
                     system([one]), system(*[[one]] * 5), system([one] * 7, [one] * 7), system([], []),
                     system([one], [one, one]), system([one], [one[:-1]]), system([one], [None]),
                     system([one], [{'mag_db': [0] * 8}]), system([one], [{'re': [0] * 8, 'im': [NAN] * 8}]),
                     system([one], [{'mag_db': [INF] * 8, 'phase_deg': [0] * 8}]), system([one], [[0j] * 8]),
                     system([one], [[complex(NAN, 0)] * 8]), system([one], [one], freqs=FREQS[::-1]),
                     system([one], [one], freqs=[200 + freq for freq in FREQS]),
                     {**system([one], [one]), 'sub_names': ['a', 'a']},
                     {**system([one], [one]), 'seat_names': ['bad\nname']},
                     {**system([one], [one]), 'source': 'synthetic', 'room': 'x'}, {'room': None}, {'room': {'a': 1}}):
            with self.subTest(str(data)[:80]):
                self.refused(ms.optimize_multisub, data)

    def test_simulation_refuses_unsafe_and_foreign_plans(self):
        data = system([curve()], [curve()])
        for entry in ({'trim_db': 1}, {'delay_ms': -1}, {'delay_ms': 26}, {'polarity': 'up'}, {'gain_db': 3},
                      {'port_tuning_hz': 35}, {'peq': [{**BAND, 'gain_db': 1}]}, 5):
            self.refused(ms.simulate_multisub_response, data, [{}, entry], code='unsafe_plan')
        self.refused(ms.simulate_multisub_response, data, 'plan', code='unsafe_plan')
        self.refused(ms.simulate_multisub_response, data, {}, code='unsafe_plan')
        self.refused(ms.simulate_multisub_response, data, [{}, {}], shared_peq=[{**BAND, 'gain_db': .5}],
                     code='unsafe_plan')
        self.refused(ms.simulate_multisub_response, data, [{}] * 3, code='plan_mismatch')
        self.refused(ms.simulate_multisub_response, data, [{'name': 'sub_2'}, {'name': 'sub_1'}], code='plan_mismatch')


class Audit(Case):
    def setUp(self):
        self.plan = plan_for('garage_dual_corners', 4, 35.0)

    def unsafe(self, plan, text='', **options):
        report = ms.audit_multisub_plan(plan, **options)
        self.assertEqual((report['ok'], report['safe']), (False, False), str(plan)[:200])
        self.assertTrue(any(text in item for item in report['violations']), (text, report['violations']))
        json.dumps(report, allow_nan=False)
        return report

    def bare(self):
        """Only the settings, so that a finding cannot come from the comparison with the preview."""
        return {key: self.plan[key] for key in ('subwoofers', 'shared_peq')}

    def test_safe_plan(self):
        report = ms.audit_multisub_plan(self.plan)
        self.assertEqual((report['safe'], report['violations'], report['checked_subwoofers']), (True, [], 2))
        self.assertEqual(report['checked_peq_bands'], len(self.plan['shared_peq']))
        self.assertTrue(ms.audit_multisub_plan({'ok': True, 'plan': self.plan})['safe'])
        self.assertTrue(ms.audit_multisub_plan(self.bare())['safe'])

    def test_every_unsafe_setting(self):
        highpass = {'type': 'ButterworthHighpass', 'freq_hz': 24.5, 'order': 4}
        for field, values in {
                'delay_ms': (-.01, 25.01, *BAD_NUMBERS), 'trim_db': (.1, -12.1, *BAD_NUMBERS),
                'polarity': ('Normal', '', 0, None, [], NAN), 'enclosure': ('box', None, []),
                'port_tuning_hz': (0, 500, NAN, '35'), 'name': ('', 5, 'a\nb', 'x' * 65), 'peq': (5, 'x', {}, [1]),
                'subsonic_hpf': (None, 5, {}, {**highpass, 'freq_hz': 14.9}, {**highpass, 'freq_hz': 16},
                                 {**highpass, 'freq_hz': 121}, {**highpass, 'order': 1}, {**highpass, 'order': 4.0},
                                 {**highpass, 'type': 'ButterworthLowpass'}, {**highpass, 'bypass': True},
                                 *({**highpass, 'freq_hz': bad} for bad in BAD_NUMBERS))}.items():
            for value in values:
                with self.subTest(field=field, value=str(value)[:60]):
                    plan = copy.deepcopy(self.bare())
                    plan['subwoofers'][1][field] = value
                    self.unsafe(plan, 'subwoofers[1]')
        for field in ('delay_ms', 'trim_db', 'polarity', 'subsonic_hpf'):
            plan = copy.deepcopy(self.bare())
            del plan['subwoofers'][0][field]
            self.unsafe(plan, 'subwoofers[0]')

    def test_every_unsafe_band(self):
        for field, values in {'gain_db': (.5, .001, -12.1, *BAD_NUMBERS), 'q': (.49, 10.1, 0, -1, *BAD_NUMBERS),
                              'freq_hz': (0, 1e5, *BAD_NUMBERS), 'type': ('Lowshelf', None), 'boost': (3,)}.items():
            for value in values:
                with self.subTest(field=field, value=str(value)[:60]):
                    plan = copy.deepcopy(self.bare())
                    plan['shared_peq'] = [{**BAND, field: value}]
                    self.unsafe(plan, 'shared_peq[0]')
                    plan['shared_peq'], plan['subwoofers'][0]['peq'] = [], [{**BAND, field: value}]
                    self.unsafe(plan, 'subwoofers[0].peq[0]')
        self.unsafe({**self.bare(), 'shared_peq': [BAND] * 7}, 'at most 6')

    def test_limits_themselves_are_safe(self):
        plan = self.bare()
        plan['subwoofers'][0].update(delay_ms=25, trim_db=-12, polarity='inverted')
        plan['subwoofers'][1].update(delay_ms=0, trim_db=0)
        plan['shared_peq'] = [{**BAND, 'gain_db': -12, 'q': .5}, {**BAND, 'gain_db': 0, 'q': 10}]
        report = ms.audit_multisub_plan(plan)
        self.assertTrue(report['safe'], report)
        self.assertIn('at most 20 ms', report['warnings'][0])

    def test_ported_subs(self):
        plan = {'subwoofers': [{'delay_ms': 0, 'polarity': 'normal', 'trim_db': 0} for _ in range(2)]}
        report = ms.audit_multisub_plan(plan)
        self.assertTrue(report['safe'])
        self.assertIn('not stated', report['warnings'][0])
        self.unsafe(plan, 'without its subsonic', ported_tuning_hz=35)
        self.unsafe(plan, 'subwoofers[1]: a ported sub', ported_tuning_hz={'sub_2': 35})
        self.unsafe(plan, 'ported_tuning_hz', ported_tuning_hz='x')
        plan['subwoofers'][0]['enclosure'] = 'ported'
        self.unsafe(plan, 'without its subsonic')
        plan['subwoofers'][0].update(enclosure='sealed', port_tuning_hz=35)
        self.unsafe(plan, 'a sealed sub')
        # What the plan claims cannot lower what the caller knows.
        self.assertTrue(ms.audit_multisub_plan(self.plan, ported_tuning_hz=35)['safe'])
        self.unsafe(self.plan, 'too low for a port', ported_tuning_hz=50)

    def test_structure(self):
        for plan in (None, 5, 'plan', [], {}, NAN, True, object(), {'subwoofers': None}, {'subwoofers': {}},
                     {'subwoofers': [None, None]}, {'subwoofers': [{}, {}]}, {'plan': 5}, {1: 2}):
            self.unsafe(plan)
        subs = self.plan['subwoofers']
        for count in (0, 1, 5):
            self.unsafe({'subwoofers': [{**subs[0], 'name': f's{index}'} for index in range(count)]}, 'must be 2 to 4')
        self.unsafe({'subwoofers': [subs[0], subs[0]]}, 'same name')
        self.unsafe({**self.plan, 'applied': True}, 'applied')
        self.unsafe({**self.plan, 'sample_rate_hz': 1}, 'sample_rate_hz')
        self.unsafe({**self.plan, 'extra_filters': [{'gain': 6}]}, 'extra_filters')
        self.unsafe({**self.plan, 'after': {'seat_std_db': NAN}}, 'plan.after.seat_std_db')
        endless = self.bare()
        endless['source'] = endless
        self.unsafe(endless, 'could not be read')

    def test_preview_must_match(self):
        def change(path, value):
            plan = copy.deepcopy(self.plan)
            item = plan['camilladsp']
            for key in path[:-1]:
                item = item[key]
            item[path[-1]] = value
            return plan
        for path, value in ((('applied',), True), (('filters',), None), (('pipeline',), []), (('mixers',), {}),
                            (('filters', 'multisub_1_trim', 'parameters', 'gain'), 6),
                            (('filters', 'multisub_2_delay', 'parameters', 'delay'), -1),
                            (('filters', 'multisub_1_subsonic', 'parameters', 'freq'), 5),
                            (('filters', 'multisub_shared_peq_1', 'parameters', 'gain'), 3),
                            (('filters', 'boost'), {'type': 'Gain', 'parameters': {'gain': 6}}),
                            (('pipeline', 0, 'names'), ['multisub_1_trim'])):
            with self.subTest(path):
                self.unsafe(change(path, value), 'camilladsp')
        self.unsafe({**self.plan, 'subsonic_filters': []}, 'subsonic_filters')


class Preview(Case):
    def test_filters_and_pipeline(self):
        plan = plan_for('garage_dual_corners', 4, 35.0)
        preview = plan['camilladsp']
        self.assertIs(preview['applied'], False)
        used = [name for step in preview['pipeline'] for name in step['names']]
        self.assertEqual(set(used), set(preview['filters']))
        for index, (step, sub) in enumerate(zip(preview['pipeline'], plan['subwoofers'], strict=True)):
            self.assertEqual((step['type'], step['channels']), ('Filter', [index]))
            first = preview['filters'][step['names'][0]]
            self.assertEqual(first, {'type': 'BiquadCombo', 'parameters': {'type': 'ButterworthHighpass', 'freq': 24.5,
                                                                           'order': 4}})
            filters = [preview['filters'][name] for name in step['names']]
            self.assertEqual([item['parameters'] for item in filters if item['type'] == 'Gain'], [
                {'gain': sub['trim_db'], 'inverted': sub['polarity'] == 'inverted', 'scale': 'dB'}])
            self.assertEqual([item['parameters'] for item in filters if item['type'] == 'Delay'], [
                {'delay': sub['delay_ms'], 'unit': 'ms', 'subsample': True}] if sub['delay_ms'] else [])
            self.assertEqual([item['parameters'] for item in filters if item['type'] == 'Biquad'], [
                {'type': 'Peaking', 'freq': band['freq_hz'], 'gain': band['gain_db'], 'q': band['q']}
                for band in plan['shared_peq']])
        self.assertTrue(any(item['type'] == 'Delay' for item in preview['filters'].values()))


class Command(Case):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()

    def run_cli(self, *argv, status=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(['multisub', *map(str, argv)])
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

    def measured(self):
        def written(delay):
            return {'mag_db': [0.0] * 8, 'phase_deg': [-.36 * freq * delay for freq in FREQS]}
        return self.file('measured.json', {**system([written(0)], [written(5)]), 'sub_names': ['left', 'right']})

    def test_optimize_simulate_audit(self):
        report = self.json_cli('optimize', '--preset', 'living_room_opposing', '--max-peq', 2,
                               '--ported-tuning-hz', '35,none')
        self.assertIs(report['ok'], True)
        self.assert_safe(report['plan'], [35, None])
        path = self.file('plan.json', report)
        simulated = self.json_cli('simulate', '--plan', path)
        self.assertIs(simulated['aligned'], True)
        self.near(simulated['simulation']['seat_std_db'], report['plan']['after']['seat_std_db'])
        self.assertEqual(simulated, self.json_cli('simulate', '--plan', path, '--preset', 'living_room_opposing'))
        audit = self.json_cli('audit', '--file', path)
        self.assertEqual((audit['ok'], audit['safe']), (True, True))
        self.assertIn('Plan is safe', self.run_cli('audit', '--file', path)[0])
        self.assertIn('aligned as planned', self.run_cli('simulate', '--plan', path)[0])

    def test_measured_file(self):
        path = self.measured()
        text = self.run_cli('optimize', '--file', path)[0]
        for part in ('left: delay 5.00 ms', 'right: delay 0.00 ms', 'measured responses', 'Safety audit: passed',
                     'Nothing was applied', 'Cuts only'):
            self.assertIn(part, text)
        self.assertIn('not aligned', self.run_cli('simulate', '--file', path)[0])
        settings = self.file('settings.json', [{'delay_ms': 5}, {}])
        self.near(self.json_cli('simulate', '--file', path, '--plan', settings)['simulation']['spread_db'], 0)

    def test_room(self):
        report = self.json_cli('simulate', '--room', '7x5x2.5')
        self.assertIs(report['aligned'], False)
        self.assertEqual(len(report['simulation']['seats']), 3)
        room = self.file('room.json', {'dimensions_m': [6, 4, 2.5], 'subs_m': [[.3, .3, .3], [5.7, 3.7, .3]],
                                       'seats_m': [[3.5, 2, 1.1], [3.5, 3, 1.1]]})
        text = self.run_cli('optimize', '--file', room)[0]
        self.assertIn('Room 6.00 m x 4.00 m x 2.50 m', text)
        self.assertIn('not measured', text)

    def test_unsafe_plan_is_status_1(self):
        plan = plan_for()
        plan['subwoofers'][0]['trim_db'] = .1
        path = self.file('unsafe.json', plan)
        audit = self.json_cli('audit', '--file', path, status=1)
        self.assertIs(audit['safe'], False)
        text = self.run_cli('audit', '--file', path, status=1)[0]
        self.assertIn('NOT SAFE', text)
        self.assertIn('trim_db', text)
        self.json_cli('audit', '--file', self.file('ported.json', plan_for()), '--ported-tuning-hz', 35, status=1)
        for text in ('[]', '5', 'null', '{"subwoofers": [{"delay_ms": NaN}, {}]}'):
            self.json_cli('audit', '--file', self.file('odd.json', text), status=1)
        self.assertEqual(self.json_cli('simulate', '--plan', path, status=2)['error']['code'], 'unsafe_plan')

    def test_unusable_files_are_status_1(self):
        for path, code in ((self.base / 'missing', 'file_unreadable'), (self.base, 'file_unreadable'),
                           (self.file('text.json', 'not json'), 'invalid_file')):
            for argv in (('optimize', '--file', path), ('simulate', '--file', path), ('simulate', '--plan', path),
                         ('audit', '--file', path)):
                self.assertEqual(self.json_cli(*argv, status=1)['error']['code'], code)
        out, err = self.run_cli('audit', '--file', self.base / 'missing', status=1)
        self.assertEqual(out, '')
        self.assertIn('[file_unreadable]', err)
        self.assertNotIn(str(self.base), err)

    def test_refused_values_are_status_2(self):
        preset = ('--preset', 'living_room_opposing')
        for argv in (('optimize',), ('simulate',), ('optimize', '--room', '6x4'), ('optimize', '--room', '6x4xnan'),
                     ('optimize', '--room', '6x4x900'), ('optimize', '--file', self.measured(), *preset),
                     ('optimize', *preset, '--max-peq', 7), ('optimize', *preset, '--ported-tuning-hz', 'x'),
                     ('optimize', *preset, '--ported-tuning-hz', '35,35,35'),
                     ('optimize', *preset, '--ported-tuning-hz', 'nan'),
                     ('optimize', '--file', self.file('empty.json', {})),
                     ('simulate', '--plan', self.file('list.json', [{}, {}])),
                     ('simulate', *preset, '--plan', self.file('null.json', 'null')),
                     ('simulate', '--plan', self.file('source.json', {'source': {'room': {'x': 1}}}))):
            with self.subTest(argv):
                self.assertIs(self.json_cli(*argv, status=2)['ok'], False)
        for argv in ((), ('apply',), ('audit',), ('optimize', '--preset', 'x'), ('optimize', '--max', 2)):
            self.run_cli(*argv, status=2)

    def test_choices_match_the_module(self):
        for preset in ms.ROOM_PRESETS:
            self.run_cli('simulate', '--preset', preset)

    def test_nothing_host_specific(self):
        self.assertIn('applies nothing', ' '.join(self.run_cli('--help')[0].split()))
        for argv in (('optimize', '--file', self.measured()), ('simulate', '--room', '6x5x2.5')):
            for extra in ((), ('--json',)):
                self.assertIsNone(HOST_SPECIFIC.search(self.run_cli(*argv, *extra)[0]))


if __name__ == '__main__':
    unittest.main()
