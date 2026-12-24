"""The phase advisor: summation, polarity, delay, group delay, measured dips and the fail-closed audit.

Standard library only. No device, sound, file output or network.
"""
import ast
import cmath
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from garage_audio import cli, crossover_advisor, phase_advisor as pa
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.ops_mcp.schema import check_schema

ROOT = Path(__file__).resolve().parents[1]
MODULE, DOC = ROOT / 'garage_audio/phase_advisor.py', ROOT / 'docs/phase-advisor.md'
NAN, INF = float('nan'), float('inf')
FULL_SUM_DB = 20 * math.log10(2)
BUTTERWORTH_DB = 10 * math.log10(2)


def summed(topology='LR4', pair='sub_main', **changes):
    corner = 2000 if pair == 'biamp' else 80
    return pa.evaluate_polarity_and_summation(
        {'pair': pair, 'crossover_topology': topology, 'crossover_hz': corner, **changes})


def stereo(**changes):
    return pa.evaluate_polarity_and_summation({'pair': 'stereo', **changes})


def delayed(*sections, **changes):
    return pa.analyze_group_delay({'sections': list(sections), **changes})


def section(kind, topology, freq=80):
    return {'type': kind, 'topology': topology, 'freq_hz': freq}


def measurement(response, low=40.0, high=250.0, points=121):
    rows = []
    for index in range(points):
        freq = low * (high / low) ** (index / (points - 1))
        value = response(freq)
        rows.append({'freq_hz': freq, 'magnitude_db': 20 * math.log10(max(abs(value), 1e-7)),
                     'phase_deg': math.degrees(cmath.phase(value))})
    return rows


def comb(strength, tau_ms=5.0):
    """Direct sound plus one reflection; 5 ms puts the first dip at 100 Hz."""
    return lambda freq: 1 + strength * cmath.exp(-2j * math.pi * freq * tau_ms / 1000)


def peaking_cut(gain_db, q, corner=100.0):
    amp = 10 ** (gain_db / 40)

    def response(freq):
        s = 1j * freq / corner
        return (s * s + s * amp / q + 1) / (s * s + s / (amp * q) + 1)
    return response


def dips(rows):
    return pa.analyze_group_delay({'measured': rows})['measured_dips']


def reports():
    """Honest reports of both functions, good and bad setups alike."""
    for topology in pa.TOPOLOGIES:
        for polarity in pa.POLARITIES:
            for delay in (0, 3.3):
                yield summed(topology, polarity_b=polarity, delay_ms=delay)
    yield stereo()
    yield stereo(polarity_a='inverted', polarity_b='inverted', delay_ms=0.5, level_a_db=-3)
    yield summed('LR2', 'biamp', tweeter_hpf_hz=2500)
    yield summed(measured_phase_difference=[{'freq_hz': 60, 'phase_deg': 70}, {'freq_hz': 100, 'phase_deg': 110}])
    yield delayed(section('highpass', 'LR4'), {'type': 'sealed', 'fc_hz': 45, 'qtc': 0.7})
    yield delayed({'type': 'ported', 'fb_hz': 30}, section('highpass', 'BW4', 25))
    yield delayed({'type': 'allpass', 'order': 2, 'freq_hz': 300, 'q': 4}, measured=measurement(comb(1)))
    yield pa.analyze_group_delay({'measured': measurement(comb(0.5))})


def numbers(value, path=''):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from numbers(item, f'{path}.{key}')
    elif isinstance(value, list):
        for item in value:
            yield from numbers(item, path)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield path, value


class Constants(unittest.TestCase):
    def test_the_tweeter_floor_is_the_one_of_the_crossover_advisor(self):
        self.assertEqual(pa.TWEETER_HPF_FLOOR_HZ, 800)
        self.assertEqual(pa.TWEETER_HPF_FLOOR_HZ, crossover_advisor.TWEETER_HPF_FLOOR_HZ)

    def test_the_module_imports_only_math(self):
        imported = [node for node in ast.walk(ast.parse(MODULE.read_text()))
                    if isinstance(node, (ast.Import, ast.ImportFrom))]
        self.assertEqual([alias.name for node in imported for alias in node.names], ['cmath', 'math'])

    def test_the_filters_are_those_of_the_crossover_advisor(self):
        for topology in pa.ORDERS:
            for kind in ('lowpass', 'highpass'):
                for freq in (10, 63, 80, 200, 1000):
                    with self.subTest(topology=topology, kind=kind, freq=freq):
                        ours = pa._response(topology, kind == 'highpass', 80, freq)
                        theirs = crossover_advisor.filter_response(topology, kind, 80, freq)
                        self.assertAlmostEqual(abs(ours - theirs), 0, 9)


class Summation(unittest.TestCase):
    def flat(self, report, level=0.0):
        self.assertTrue(report['ok'])
        self.assertAlmostEqual(report['curve'][0]['freq_hz'], report['reference_hz'] / 4)
        self.assertAlmostEqual(report['curve'][-1]['freq_hz'], report['reference_hz'] * 4)
        for row in report['curve']:
            self.assertAlmostEqual(row['sum_db'], level, delta=0.01, msg=row)
        self.assertAlmostEqual(report['max_sum_db'], level, delta=0.01)
        self.assertAlmostEqual(report['min_sum_db'], level, delta=0.01)
        self.assertEqual(report['verdict'], 'aligned')
        self.assertFalse(report['recommended']['change_needed'])

    def cancels(self, report):
        self.assertEqual(report['verdict'], 'cancellation')
        self.assertGreater(report['null_depth_db'], 60)
        self.assertLess(report['sum_at_crossover_db'], -60)
        self.assertAlmostEqual(abs(report['phase_difference_deg']), 180, 3)
        self.assertTrue(report['out_of_phase_at_crossover'])
        self.assertTrue(any('boost' in line for line in report['recommendations']))

    def test_lr4_is_in_phase_and_flat_with_normal_polarity(self):
        for pair in ('sub_main', 'biamp'):
            report = summed('LR4', pair)
            self.flat(report)
            self.assertAlmostEqual(report['phase_difference_deg'], 0, 3)
        self.cancels(summed('LR4', polarity_b='inverted'))

    def test_lr2_cancels_with_normal_polarity_and_is_flat_inverted(self):
        for pair in ('sub_main', 'biamp'):
            report = summed('LR2', pair)
            self.cancels(report)
            self.assertEqual(report['recommended']['flip_channel'], 'b')
            self.assertIsNone(report['recommended']['delay_channel'])
            self.assertAlmostEqual(report['recommended']['summed_ripple_db'], 0, 2)
            for channel in 'ab':
                self.flat(summed('LR2', pair, **{f'polarity_{channel}': 'inverted'}))

    def test_butterworth_sums_to_3_db_in_the_right_polarity(self):
        for topology, right, wrong in (('BW2', 'inverted', 'normal'), ('BW4', 'normal', 'inverted')):
            with self.subTest(topology):
                report = summed(topology, polarity_b=right)
                self.assertAlmostEqual(report['sum_at_crossover_db'], BUTTERWORTH_DB, 3)
                self.assertEqual(report['verdict'], 'aligned')
                self.assertTrue(any('Linkwitz-Riley' in line for line in report['recommendations']))
                self.cancels(summed(topology, polarity_b=wrong))

    def test_inverting_both_channels_changes_nothing(self):
        self.flat(summed('LR4', polarity_a='inverted', polarity_b='inverted'))
        self.assertFalse(summed('LR4', polarity_a='inverted', polarity_b='inverted')['polarity_inversion_present'])

    def test_stereo(self):
        self.flat(stereo(), FULL_SUM_DB)
        for channel in 'ab':
            report = stereo(**{f'polarity_{channel}': 'inverted'})
            self.cancels(report)
            self.assertTrue(report['polarity_inversion_present'])
            self.assertEqual(report['recommended']['flip_channel'], channel)
            self.assertEqual((report['recommended']['polarity_a'], report['recommended']['polarity_b']),
                             ('normal', 'normal'))
        half_period = stereo(delay_ms=0.5)
        self.cancels(half_period)
        self.assertEqual(half_period['recommended']['delay_channel'], 'a')
        self.assertAlmostEqual(half_period['recommended']['delay_adjust_ms'], 0.5, 3)

    def test_stereo_ignores_the_topology_with_a_warning(self):
        report = stereo(crossover_topology='LR2', crossover_hz=1000)
        self.flat(report, FULL_SUM_DB)
        self.assertTrue(any('crossover_topology' in line for line in report['warnings']))

    def test_a_delayed_pair_follows_the_closed_form(self):
        for delay in (0.1, 0.2, 0.3):
            expected = 20 * math.log10(2 * abs(math.cos(math.pi * delay)))  # at 1 kHz
            self.assertAlmostEqual(stereo(delay_ms=delay)['sum_at_crossover_db'], expected, 3)

    def test_trims(self):
        report = stereo(level_b_db=-20)
        self.assertAlmostEqual(report['sum_at_crossover_db'], 20 * math.log10(1.1), 3)
        self.assertEqual(report['null_depth_db'], 0)

    def test_a_tweeter_without_a_high_pass_is_warned_about(self):
        report = pa.evaluate_polarity_and_summation({'pair': 'biamp', 'crossover_topology': 'none'})
        self.assertTrue(any('800 Hz' in line for line in report['warnings']))


class Optimisation(unittest.TestCase):
    def test_a_late_main_is_met_by_delaying_the_sub(self):
        for delay in (1.7, 3, 5, 6.25):
            with self.subTest(delay):
                best = summed(delay_ms=delay)['recommended']
                self.assertEqual((best['delay_channel'], best['flip_channel']), ('a', None))
                self.assertAlmostEqual(best['delay_adjust_ms'], delay, 3)
                self.assertAlmostEqual(best['sum_at_crossover_db'], 0, 2)
                self.assertLess(best['summed_ripple_db'], 0.01)

    def test_a_late_sub_is_met_by_delaying_the_main(self):
        points = [{'freq_hz': freq, 'phase_deg': 0.36 * freq * 4} for freq in range(20, 325, 5)]  # 4 ms
        report = summed(measured_phase_difference=points)
        self.assertAlmostEqual(report['phase_difference_deg'], 115.2, 2)
        best = report['recommended']
        self.assertEqual((best['delay_channel'], best['flip_channel']), ('b', None))
        self.assertAlmostEqual(best['delay_adjust_ms'], 4, 1)
        self.assertLess(best['summed_ripple_db'], 0.05)

    def test_delay_and_polarity_together(self):
        report = summed('LR2', delay_ms=2)
        best = report['recommended']
        self.assertEqual((best['delay_channel'], best['flip_channel']), ('a', 'b'))
        self.assertAlmostEqual(best['delay_adjust_ms'], 2, 3)
        self.assertLess(best['summed_ripple_db'], 0.01)

    def test_the_recommendation_gives_what_it_promises(self):
        for delay in (0, 1.3, 4.4, 8):
            for topology in pa.ORDERS:
                with self.subTest(topology=topology, delay=delay):
                    best = summed(topology, delay_ms=delay)['recommended']
                    late = delay - best['delay_adjust_ms'] if best['delay_channel'] == 'a' else (
                        delay + best['delay_adjust_ms'])
                    if late < 0:
                        continue  # cannot be written as an input; the audit recomputes it anyway
                    after = summed(topology, delay_ms=late, polarity_a=best['polarity_a'],
                                   polarity_b=best['polarity_b'])
                    self.assertAlmostEqual(after['null_depth_db'], best['null_depth_db'], delta=0.01)
                    self.assertAlmostEqual(after['summed_ripple_db'], best['summed_ripple_db'], delta=0.01)

    def test_never_a_negative_delay_a_boost_or_a_worse_sum(self):
        for topology in pa.TOPOLOGIES:
            for polarity in pa.POLARITIES:
                for delay in (0, 0.4, 2.9, 6.25, 11, 40):
                    with self.subTest(topology=topology, polarity=polarity, delay=delay):
                        report = summed(topology, delay_ms=delay, polarity_a=polarity)
                        best = report['recommended']
                        self.assertGreaterEqual(best['delay_adjust_ms'], 0)
                        self.assertLessEqual(best['delay_adjust_ms'], pa.MAX_ADJUST_MS)
                        self.assertEqual(best['max_eq_gain_db'], 0)
                        self.assertLessEqual(best['null_depth_db'], report['null_depth_db'] + 1)
                        self.assertEqual(best['delay_channel'] is None, best['delay_adjust_ms'] == 0)


class GroupDelay(unittest.TestCase):
    OMEGA = 2 * math.pi * 80 / 1000  # per ms

    def dc(self, *sections):
        return delayed(*sections)['group_delay']['dc_group_delay_ms']

    def test_dc_values(self):
        known = {'LR2': (2, 3.978874), 'BW2': (math.sqrt(2), 2.813488), 'LR4': (2 * math.sqrt(2), 5.626977),
                 'BW4': (2 * (math.sin(math.pi / 8) + math.sin(3 * math.pi / 8)), 5.198649)}
        for topology, (factor, value) in known.items():
            for kind in ('lowpass', 'highpass'):
                with self.subTest(topology=topology, kind=kind):
                    self.assertAlmostEqual(self.dc(section(kind, topology)), factor / self.OMEGA, 5)
                    self.assertAlmostEqual(self.dc(section(kind, topology)), value, 5)
        self.assertAlmostEqual(self.dc({'type': 'allpass', 'order': 1, 'freq_hz': 80}), 3.978874, 5)
        self.assertAlmostEqual(self.dc({'type': 'allpass', 'order': 2, 'freq_hz': 80, 'q': 0.5}), 4 / self.OMEGA, 5)
        self.assertAlmostEqual(self.dc({'type': 'sealed', 'fc_hz': 80, 'qtc': 0.8}), 1.25 / self.OMEGA, 5)
        self.assertAlmostEqual(self.dc({'type': 'ported', 'fb_hz': 80}), known['BW4'][0] / self.OMEGA, 5)
        self.assertAlmostEqual(self.dc({'type': 'ported', 'fb_hz': 80, 'ql': 7}),
                               (known['BW4'][0] + 1 / 7) / self.OMEGA, 5)

    def test_second_order_closed_form_over_the_whole_curve(self):
        # tau = (1 + x^2) / Q / ((1 - x^2)^2 + (x / Q)^2) / omega
        for item, q, weight in ((section('lowpass', 'BW2'), math.sqrt(0.5), 1), (section('highpass', 'LR2'), 0.5, 1),
                                (section('lowpass', 'LR4'), math.sqrt(0.5), 2),
                                ({'type': 'sealed', 'fc_hz': 80, 'qtc': 1.1}, 1.1, 1),
                                ({'type': 'allpass', 'order': 2, 'freq_hz': 80, 'q': 3}, 3, 2)):
            for row in delayed(item, points=40)['group_delay']['curve']:
                x = row['freq_hz'] / 80
                expected = weight * (1 + x * x) / q / ((1 - x * x) ** 2 + (x / q) ** 2) / self.OMEGA
                self.assertAlmostEqual(row['group_delay_ms'], expected, delta=1e-4 * expected + 2e-6, msg=item)

    def test_delay_is_the_slope_of_the_phase(self):
        for topology in pa.ORDERS:
            for row in delayed(section('highpass', topology), points=20)['group_delay']['curve']:
                freq, step = row['freq_hz'], row['freq_hz'] * 1e-5
                turn = cmath.phase(pa._response(topology, True, 80, freq + step)
                                   / pa._response(topology, True, 80, freq - step))
                self.assertAlmostEqual(row['group_delay_ms'], -turn / (4 * math.pi * step) * 1000, delta=1e-4)

    def test_a_lossless_ported_box_is_the_b4_alignment(self):
        ported = delayed({'type': 'ported', 'fb_hz': 80})['group_delay']['curve']
        for left, right in zip(ported, delayed(section('highpass', 'BW4'))['group_delay']['curve']):
            self.assertAlmostEqual(left['group_delay_ms'], right['group_delay_ms'], 5)

    def test_sections_add_up_and_cycles_are_f_times_tau(self):
        items = [section('highpass', 'LR4'), section('lowpass', 'BW2', 2000), {'type': 'sealed', 'fc_hz': 40, 'qtc': 1}]
        result = delayed(*items)['group_delay']
        self.assertAlmostEqual(result['dc_group_delay_ms'], sum(self.dc(item) for item in items), 5)
        self.assertEqual(len(result['section_dc_group_delay_ms']), 3)
        for row in result['curve']:
            self.assertAlmostEqual(row['cycles'], row['freq_hz'] * row['group_delay_ms'] / 1000, 4)
            self.assertEqual(row['audible'], row['group_delay_ms'] > row['threshold_ms'])

    def test_thresholds(self):
        for freq, limit in ((20, 50), (50, 20), (100, 10), (625, 1.6), (1000, 1.6), (8000, 1.6)):
            self.assertAlmostEqual(pa._threshold_ms(freq), limit)
        for q, audible in ((4.9, False), (5.2, True)):  # delay at fc is 4 Q / omega: 1.6 ms is reached at Q = 5.03
            report = delayed({'type': 'allpass', 'order': 2, 'freq_hz': 2000, 'q': q})
            self.assertEqual(report['verdict'], 'transient_smear' if audible else 'below_threshold')
            self.assertEqual(bool(report['group_delay']['audible_ranges']), audible)
        for q, audible in ((1.5, False), (1.65, True)):  # one cycle at fc: Q = pi / 2
            report = delayed({'type': 'allpass', 'order': 2, 'freq_hz': 40, 'q': q}, freq_min_hz=40, freq_max_hz=41)
            self.assertEqual(report['verdict'], 'bass_overhang' if audible else 'below_threshold')

    def test_typical_filters(self):
        self.assertEqual(delayed(section('highpass', 'LR4'))['verdict'], 'below_threshold')
        self.assertEqual(delayed(section('highpass', 'LR4', 2000))['verdict'], 'below_threshold')
        report = delayed({'type': 'ported', 'fb_hz': 30}, section('highpass', 'BW4', 25))
        self.assertEqual(report['verdict'], 'bass_overhang')
        self.assertGreater(report['group_delay']['worst']['threshold_ratio'], 1)
        both = delayed({'type': 'ported', 'fb_hz': 30}, section('highpass', 'BW4', 25),
                       {'type': 'allpass', 'order': 2, 'freq_hz': 2000, 'q': 8})
        self.assertEqual(both['verdict'], 'bass_overhang_and_transient_smear')


class MeasuredDips(unittest.TestCase):
    def one(self, rows, kind):
        found = dips(rows)
        self.assertEqual([dip['classification'] for dip in found], [kind], found)
        self.assertAlmostEqual(found[0]['freq_hz'], 100, delta=3)
        advice = pa.analyze_group_delay({'measured': rows})
        self.assertEqual(advice['max_eq_gain_db'], 0)
        self.assertEqual(advice['verdict'], 'not_evaluated')
        for line in advice['recommendations']:
            self.assertNotIn('boost', line.replace('do not boost', ''))
        return found[0]

    def test_a_peaking_cut_is_minimum_phase(self):
        for gain, q in ((-6, 2), (-12, 3), (-20, 5)):
            with self.subTest(gain=gain, q=q):
                dip = self.one(measurement(peaking_cut(gain, q)), 'minimum_phase')
                self.assertAlmostEqual(dip['depth_db'], -gain, delta=1)

    def test_a_weak_reflection_is_minimum_phase(self):
        for strength in (0.5, 0.7, 0.9):
            with self.subTest(strength):
                self.one(measurement(comb(strength)), 'minimum_phase')

    def test_an_equal_or_stronger_reflection_is_not(self):
        for strength in (1, 1.1, 1.5):
            for points in (61, 121, 300):
                with self.subTest(strength=strength, points=points):
                    self.one(measurement(comb(strength), points=points), 'non_minimum_phase')

    def test_a_remaining_time_of_flight_does_not_matter(self):
        for strength, kind in ((0.7, 'minimum_phase'), (1.3, 'non_minimum_phase')):
            late = comb(strength)
            self.one(measurement(lambda freq: late(freq) * cmath.exp(-2j * math.pi * freq * 0.01)), kind)

    def test_excess_phase_can_be_given(self):
        rows = [{'freq_hz': row['freq_hz'], 'magnitude_db': row['magnitude_db'], 'excess_phase_deg': 0.0}
                for row in measurement(peaking_cut(-12, 3))]
        self.one(rows, 'minimum_phase')

    def test_few_points_are_inconclusive(self):
        self.one(measurement(peaking_cut(-12, 12), points=25), 'inconclusive')

    def test_a_flat_measurement_has_no_dip(self):
        report = pa.analyze_group_delay({'measured': measurement(lambda freq: 1)})
        self.assertEqual(report['measured_dips'], [])
        self.assertTrue(report['ok'])


class Reports(unittest.TestCase):
    def test_every_report_is_read_only_finite_and_json(self):
        for report in reports():
            with self.subTest(report['inputs']):
                self.assertTrue(report['ok'])
                self.assertIs(report['applied'], False)
                self.assertIs(report['live_sound_changed'], False)
                self.assertEqual(report['max_eq_gain_db'] if report['kind'] == 'group_delay'
                                 else report['recommended']['max_eq_gain_db'], 0)
                self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
                for path, value in numbers(report):
                    self.assertTrue(math.isfinite(value), path)
                    if 'delay' in path.rsplit('.', 1)[-1]:
                        self.assertGreaterEqual(value, 0, path)

    def test_inputs_are_not_changed(self):
        for function, payload in (
                (pa.evaluate_polarity_and_summation,
                 {'pair': 'sub_main', 'crossover_topology': 'LR4', 'crossover_hz': 80, 'tweeter_hpf_hz': None,
                  'measured_phase_difference': [{'freq_hz': 80, 'phase_deg': 90}]}),
                (pa.analyze_group_delay, {'sections': [{'type': 'ported', 'fb_hz': 30, 'ql': None}],
                                          'measured': measurement(comb(1))}),
                (pa.audit_phase_plan, {'summation': summed(), 'eq': [{'freq_hz': 80, 'gain_db': 3, 'q': 1}]})):
            before = copy.deepcopy(payload)
            first = function(payload)
            self.assertEqual(payload, before)
            self.assertEqual(function(payload), first)


class BadInput(unittest.TestCase):
    def refused(self, function, payload):
        report = function(payload)
        self.assertIs(report['ok'], False)
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertTrue(report['errors'] and all(isinstance(line, str) and line for line in report['errors']))
        self.assertNotIn('verdict', report)
        json.dumps(report, allow_nan=False)

    def test_not_an_object(self):
        for payload in (None, 1, True, 'x', [], [{}], {}, {1: 2}, {'unknown': 1}, NAN):
            for function in (pa.evaluate_polarity_and_summation, pa.analyze_group_delay):
                with self.subTest(payload=payload, function=function.__name__):
                    self.refused(function, payload)

    def test_summation(self):
        good = {'pair': 'sub_main', 'crossover_topology': 'LR4', 'crossover_hz': 80}
        self.assertTrue(pa.evaluate_polarity_and_summation(good)['ok'])
        point = {'freq_hz': 80, 'phase_deg': 0}
        for change in ({'pair': 'quad'}, {'pair': ['stereo']}, {'crossover_topology': 'LR8'},
                       {'crossover_topology': None}, {'crossover_hz': None}, {'crossover_hz': 5},
                       {'crossover_hz': '80'}, {'crossover_hz': True}, {'crossover_hz': NAN}, {'crossover_hz': INF},
                       {'crossover_hz': 10 ** 400}, {'delay_ms': -0.001}, {'delay_ms': 201}, {'delay_ms': True},
                       {'level_a_db': 0.1}, {'level_b_db': 3}, {'level_a_db': NAN}, {'polarity_a': 'flipped'},
                       {'polarity_b': True}, {'tweeter_hpf_hz': 2000}, {'gain_db': 0},
                       {'measured_phase_difference': []}, {'measured_phase_difference': 'x'},
                       {'measured_phase_difference': [point, point]}, {'measured_phase_difference': [{'freq_hz': 80}]},
                       {'measured_phase_difference': [{**point, 'extra': 1}]},
                       {'measured_phase_difference': [{**point, 'phase_deg': INF}]}):
            with self.subTest(change):
                self.refused(pa.evaluate_polarity_and_summation, {**good, **change})

    def test_the_tweeter_floor(self):
        good = {'pair': 'biamp', 'crossover_topology': 'LR4', 'crossover_hz': 800}
        self.assertTrue(pa.evaluate_polarity_and_summation(good)['ok'])
        for change in ({'crossover_hz': 799.9}, {'tweeter_hpf_hz': 799.9}, {'crossover_hz': 2000, 'tweeter_hpf_hz': 80}):
            with self.subTest(change):
                self.refused(pa.evaluate_polarity_and_summation, {**good, **change})

    def test_group_delay(self):
        good = section('highpass', 'LR4')
        for sections in ([], 'x', [None], [{}], [{**good, 'type': 'notch'}], [{**good, 'topology': 'none'}],
                         [{**good, 'freq_hz': 0}], [{**good, 'freq_hz': True}], [{**good, 'freq_hz': NAN}],
                         [{**good, 'gain_db': 0}], [good] * 33, [{'type': 'sealed', 'fc_hz': 40}],
                         [{'type': 'sealed', 'fc_hz': 40, 'qtc': 0}], [{'type': 'ported', 'fb_hz': 30, 'ql': 0}],
                         [{'type': 'allpass', 'order': 3, 'freq_hz': 80}],
                         [{'type': 'allpass', 'order': True, 'freq_hz': 80}],
                         [{'type': 'allpass', 'order': 1, 'freq_hz': 80, 'q': 1}],
                         [{'type': 'allpass', 'order': 2, 'freq_hz': 80}]):
            with self.subTest(sections):
                self.refused(pa.analyze_group_delay, {'sections': sections})
        for change in ({'points': 7}, {'points': 513}, {'points': 20.0}, {'points': True}, {'freq_min_hz': 20000},
                       {'freq_max_hz': INF}, {'freq_min_hz': -1}):
            with self.subTest(change):
                self.refused(pa.analyze_group_delay, {'sections': [good], **change})

    def test_measurements(self):
        rows = measurement(comb(1), points=20)
        for bad in ([], rows[:7], rows[::-1], rows * 2, [*rows[:-1], None], [{**rows[0], 'phase_deg': NAN}, *rows[1:]],
                    [{**rows[0], 'excess_phase_deg': 0}, *rows[1:]], [{'freq_hz': 1, 'magnitude_db': 0}, *rows]):
            with self.subTest(str(bad)[:60]):
                self.refused(pa.analyze_group_delay, {'measured': bad})


class Audit(unittest.TestCase):
    SOUND = {'pair': 'biamp', 'crossover_topology': 'LR4', 'crossover_hz': 2000}

    def safe(self, plan):
        result = pa.audit_phase_plan(plan)
        self.assertEqual(result['violations'], [])
        self.assertIs(result['ok'], True)
        self.assertIs(result['safe'], True)
        return result

    def unsafe(self, plan, text=''):
        result = pa.audit_phase_plan(plan)
        self.assertIs(result['ok'], False)
        self.assertIs(result['safe'], False)
        self.assertIs(result['applied'], False)
        self.assertIs(result['live_sound_changed'], False)
        self.assertTrue(any(text in line for line in result['violations']), result['violations'])
        json.dumps(result, allow_nan=False)

    def plan(self, **changes):
        return {'applied': False, 'live_sound_changed': False, 'summation': {'inputs': dict(self.SOUND)}, **changes}

    def test_honest_reports_pass_also_after_json(self):
        for report in reports():
            with self.subTest(report['inputs']):
                self.safe(report)
                self.safe(json.loads(json.dumps(report)))
                self.safe({report['kind']: report, 'applied': False})

    def test_hand_made_plans_pass(self):
        self.safe(self.plan())
        self.safe(self.plan(schema_version=1, eq=[{'freq_hz': 3000, 'gain_db': -3, 'q': 2}],
                            group_delay={'inputs': {'sections': [section('highpass', 'LR4', 2000)]},
                                         'verdict': 'below_threshold'}))
        self.safe({'inputs': dict(self.SOUND), 'null_depth_db': 0})

    def test_applied_flags(self):
        for flag in ('applied', 'live_sound_changed'):
            for value in (True, 1, 0, None, 'false'):
                with self.subTest(flag=flag, value=value):
                    self.unsafe(self.plan(**{flag: value}), flag)
                    self.unsafe({**summed(), flag: value}, flag)
                    self.unsafe({'summation': {**summed(), flag: value}}, flag)

    def test_negative_delays(self):
        self.unsafe(self.plan(summation={'inputs': {**self.SOUND, 'delay_ms': -1}}), 'negative delay')
        report = summed(delay_ms=5)
        report['recommended']['delay_adjust_ms'] = -5.0
        self.unsafe(report, 'negative delay')

    def test_boosts(self):
        self.unsafe(self.plan(eq=[{'freq_hz': 2000, 'gain_db': 0.1, 'q': 1}]), 'boost')
        self.unsafe(self.plan(summation={'inputs': {**self.SOUND, 'level_b_db': 2}}), 'boost')
        for report in (summed(), delayed(section('highpass', 'LR4'))):
            (report.get('recommended') or report)['max_eq_gain_db'] = 3.0
            self.unsafe(report, 'boost')

    def test_bad_eq(self):
        for eq in (None, {}, 'x', [None], [{}], [{'freq_hz': 80, 'gain_db': -3}], [{'freq_hz': 80, 'gain_db': True, 'q': 1}],
                   [{'freq_hz': 80, 'gain_db': -3, 'q': 1, 'type': 'x'}], [{'freq_hz': 80, 'gain_db': -61, 'q': 1}]):
            with self.subTest(eq):
                self.unsafe(self.plan(eq=eq))

    def test_the_tweeter_high_pass(self):
        for change in ({'crossover_hz': 799}, {'tweeter_hpf_hz': 500}, {'crossover_topology': 'none'}):
            with self.subTest(change):
                self.unsafe(self.plan(summation={'inputs': {**self.SOUND, **change}}), 'high-pass'
                            if 'tweeter_hpf_hz' not in change else 'tweeter_hpf_hz')
        self.safe(self.plan(summation={'inputs': {**self.SOUND, 'crossover_topology': 'none', 'tweeter_hpf_hz': 2000}}))

    def test_severe_cancellation_in_the_planned_configuration(self):
        for change in ({'crossover_topology': 'LR2'}, {'crossover_topology': 'BW2'}, {'polarity_b': 'inverted'},
                       {'delay_ms': 0.25}):
            with self.subTest(change):
                self.unsafe(self.plan(summation={'inputs': {**self.SOUND, **change}}), 'cancellation')
        mild = self.safe(self.plan(summation={'inputs': {**self.SOUND, 'delay_ms': 0.12}}))
        self.assertTrue(mild['warnings'])

    def test_a_report_about_a_cancellation_passes_with_a_warning(self):
        self.assertTrue(self.safe(summed('LR2'))['warnings'])

    def test_tampered_reports(self):
        cases = [(summed('LR2'), 'verdict', 'aligned'), (summed('LR2'), 'null_depth_db', 0.0),
                 (summed('LR2'), 'warnings', []), (summed(), 'channels', None), (summed(), 'curve', []),
                 (summed(), 'recommended', None), (summed(), 'kind', 'group_delay'), (summed(), 'ok', False),
                 (summed(), 'schema_version', 2), (summed(delay_ms=5), 'inputs', summed()['inputs'])]
        overhang = delayed({'type': 'ported', 'fb_hz': 30}, section('highpass', 'BW4', 25))
        cases += [(overhang, 'verdict', 'below_threshold'), (overhang, 'group_delay', None),
                  (overhang, 'recommendations', ['Boost it.'])]
        for report, key, value in cases:
            with self.subTest(key=key, value=value):
                self.unsafe({**report, key: value})
        for key in ('verdict', 'inputs', 'applied', 'recommended', 'null_depth_db'):
            report = summed()
            del report[key]
            with self.subTest(missing=key):
                self.unsafe(report)
        for path in (('dc_group_delay_ms',), ('peak', 'group_delay_ms'), ('curve', 3, 'group_delay_ms')):
            report = copy.deepcopy(overhang)
            target = report['group_delay']
            for step in path[:-1]:
                target = target[step]
            target[path[-1]] += 0.5
            with self.subTest(path):
                self.unsafe(report, 'recomputed')
        self.unsafe(self.plan(summation={'inputs': dict(self.SOUND), 'null_depth_db': 3}), 'recomputed')

    def test_unknown_keys(self):
        self.unsafe(self.plan(note='x'), 'unknown key')
        self.unsafe({**summed(), 'note': 'x'}, 'unknown key')
        self.unsafe(self.plan(summation={'inputs': {**self.SOUND, 'dealy_ms': 1}}), 'unknown key')

    def test_numbers_that_are_none(self):
        for value in (NAN, INF, -INF, True, '0', 10 ** 400):
            for key in ('null_depth_db', 'delay_ms'):
                with self.subTest(key=key, value=str(value)[:10]):
                    claims = {'inputs': dict(self.SOUND)}
                    (claims if key == 'null_depth_db' else claims['inputs'])[key] = value
                    self.unsafe(self.plan(summation=claims))

    def test_oversized_and_nested(self):
        deep = {}
        for _ in range(5000):
            deep = {'x': deep}
        cyclic = {}
        cyclic['summation'] = cyclic
        wide = [[0] * 1000 for _ in range(30)]
        for plan in (deep, cyclic, self.plan(eq=[{}] * 5000), self.plan(eq=wide), {str(key): 0 for key in range(5000)},
                     self.plan(note='x' * 5000), {'x' * 5000: 1}, {1: 2}):
            self.unsafe(plan)

    def test_anything_else_is_unsafe_and_never_raises(self):
        for plan in (None, 0, 1.5, True, 'x', b'x', [], (), {}, set(), object(), {'inputs': None}, {'kind': 'x'},
                     {'kind': []}, {'summation': None}, {'summation': []}, {'group_delay': {'inputs': {}}},
                     {'applied': False}, {'summation': {'inputs': {'pair': object()}}},
                     pa.evaluate_polarity_and_summation({})):
            with self.subTest(str(plan)[:60]):
                self.unsafe(plan)


class Documentation(unittest.TestCase):
    PAGE = DOC.read_text()

    def contains(self, result, shown, path='result'):
        """What is shown must be in the result; lists must have the same length."""
        if isinstance(shown, dict):
            for key, value in shown.items():
                self.assertIn(key, result, path)
                self.contains(result[key], value, f'{path}.{key}')
        elif isinstance(shown, list):
            self.assertEqual(len(result), len(shown), path)
            for left, right in zip(result, shown):
                self.contains(left, right, path)
        elif isinstance(shown, float):
            self.assertAlmostEqual(result, shown, 4, path)
        else:
            self.assertEqual(result, shown, path)

    def test_the_examples_give_the_shown_results(self):
        examples = re.findall(r'<!-- example: (\w+) -->\n+```json\n(.*?)```\n+(?:(?!```).)*?```json\n(.*?)```', self.PAGE,
                              re.DOTALL)
        self.assertEqual(len(examples), self.PAGE.count('<!-- example: '))
        self.assertEqual(2 * len(examples), self.PAGE.count('```json'))
        self.assertEqual({name for name, *_ in examples},
                         {'evaluate_polarity_and_summation', 'analyze_group_delay', 'audit_phase_plan'})
        pairs = set()
        for name, payload, shown in examples:
            with self.subTest(name=name, payload=payload[:80]):
                payload = json.loads(payload)
                pairs.add(payload.get('pair'))
                self.contains(getattr(pa, name)(payload), json.loads(shown))
        self.assertLessEqual({'stereo', 'sub_main', 'biamp'}, pairs)

    def test_the_python_example_runs(self):
        examples = re.findall(r'```python\n(.*?)```', self.PAGE, re.DOTALL)
        self.assertEqual(len(examples), 1)
        exec(compile(examples[0], str(DOC), 'exec'), {'print': lambda *_: None})

    def test_the_dc_table(self):
        for item, shown in ((section('lowpass', 'BW2'), '2.813 ms'), (section('lowpass', 'LR2'), '3.979 ms'),
                            (section('lowpass', 'BW4'), '5.199 ms'), (section('lowpass', 'LR4'), '5.627 ms'),
                            ({'type': 'sealed', 'fc_hz': 80, 'qtc': 0.707}, '2.814 ms with `qtc` 0.707'),
                            ({'type': 'ported', 'fb_hz': 80}, '5.199 ms without `ql`'),
                            ({'type': 'allpass', 'order': 2, 'freq_hz': 80, 'q': 0.7071}, '5.627 ms with `q` 0.7071')):
            self.assertIn(f'| {shown} |', self.PAGE)
            self.assertEqual(f"{delayed(item)['group_delay']['dc_group_delay_ms']:.3f}", shown.split()[0])

    def test_the_safety_rules_and_fields_are_stated(self):
        for text in ('read-only', 'A null is never boosted', '0 dB or less', 'A delay is never negative',
                     '0 ms or more', 'high-pass of at least 800 Hz', '"live_sound_changed": false', 'There is no command'):
            self.assertIn(text, self.PAGE)
        fields = {*pa.SUM_FIELDS, *pa.DELAY_FIELDS, *pa.SECTION_FIELDS,
                  *(name for names in pa.SECTION_FIELDS.values() for name in names)}
        for name in fields:
            self.assertIn(f'`{name}`', self.PAGE)

    def test_the_synthetic_runner_has_this_suite_once(self):
        lines = (ROOT / 'scripts/run-synthetic-tests').read_text().splitlines()
        self.assertEqual(lines.count("    'phase_advisor.py',"), 1)


# ---- command line --------------------------------------------------------------------------------
class Command(unittest.TestCase):
    SUM = {'pair': 'sub_main', 'crossover_topology': 'LR4', 'crossover_hz': 80}
    CHAIN = {'sections': [section('highpass', 'LR4'), {'type': 'sealed', 'fc_hz': 45, 'qtc': 0.7}], 'points': 30}
    CALLS = {'summation': (pa.evaluate_polarity_and_summation, {**SUM, 'delay_ms': 3.3, 'polarity_b': 'inverted'}),
             'group-delay': (pa.analyze_group_delay, {**CHAIN, 'measured': measurement(comb(1))}),
             'audit': (pa.audit_phase_plan, {'summation': {'inputs': SUM}, 'group_delay': {'inputs': CHAIN}})}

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
        with mock.patch.object(sys, 'argv', ['garage-audio', 'phase', *map(str, argv)]), \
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
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'phase',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(value), capture_output=True, text=True,
                timeout=60, check=False,
                env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)
            self.assertIs(json.loads(done.stdout).get('ok', True), expected == 0)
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
            self.assertIn(' '.join(('usage: garage-audio phase', *argv)), out)
        self.assertIn('writes nothing, plays nothing', ' '.join(self.run_one('--help')[0].split()))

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

    def test_exit_status(self):
        # A computed report is status 0 whatever its verdict.
        rumble = {'sections': [{'type': 'ported', 'fb_hz': 30}, section('highpass', 'BW4', 25)]}
        for action, value, verdict in (('summation', self.SUM, 'aligned'),
                                       ('summation', {**self.SUM, 'polarity_b': 'inverted'}, 'cancellation'),
                                       ('group-delay', self.CHAIN, 'below_threshold'),
                                       ('group-delay', rumble, 'bass_overhang')):
            report = self.json_one(action, self.file(value))
            self.assertEqual((report['ok'], report['verdict']), (True, verdict))
            # What is printed can be audited, and does not pass once it is changed.
            printed = self.run_one(action, self.file(value), '--json')[0]
            self.assertIs(self.json_one('audit', '-', stdin=printed.encode())['ok'], True)
            for change in ({'applied': True}, {'verdict': 'fine'}, {'live_sound_changed': True}):
                self.assertIs(self.json_one('audit', self.file({**report, **change}), status=1)['ok'], False)
        lost = {'summation': {'inputs': {**self.SUM, 'polarity_b': 'inverted'}}}
        for value in ([], {}, None, 'x', 1, lost, {'summation': {'inputs': self.SUM}, 'eq': [
                {'freq_hz': 80, 'gain_db': 6, 'q': 1}]}):
            self.assertIs(self.json_one('audit', self.file(value), status=1)['ok'], False)

    def test_refused_values_are_a_report_with_status_1(self):
        for action, function, values in (
                ('summation', pa.evaluate_polarity_and_summation, (
                    [], {}, None, {'pair': 'sub_main'}, {**self.SUM, 'delay_ms': -1}, {**self.SUM, 'level_a_db': 1},
                    {**self.SUM, 'crossover_hz': True}, {**self.SUM, 'gain_db': 1})),
                ('group-delay', pa.analyze_group_delay, ([], {}, None, {'sections': []}, {'sections': [{}]},
                                                         {**self.CHAIN, 'points': 7}))):
            for value in values:
                report = self.json_one(action, self.file(value), status=1)
                self.assertEqual(report, function(value))
                self.assertIs(report['ok'], False)
                self.assertTrue(report['errors'])
            out, err = self.run_one(action, self.file({}), status=1)
            self.assertEqual(err, '')
            for part in ('Error: ', 'Verdict: FAIL', cli.PHASE_SAFETY_NOTE):
                self.assertIn(part, out)

    def test_text(self):
        flipped = {**self.SUM, 'polarity_b': 'inverted'}
        for action, value, status, parts in (
                ('summation', self.SUM, 0, ('Sum of sub and main at 80 Hz', 'Verdict: aligned')),
                ('summation', flipped, 0, ('With the recommended change', 'Set the main polarity to normal',
                                           'Verdict: cancellation')),
                ('group-delay', self.CHAIN, 0, ('Highest group delay', 'Verdict: below_threshold')),
                ('group-delay', {'measured': measurement(comb(1))}, 0, ('Dip of', 'non_minimum_phase',
                                                                      'Verdict: not_evaluated')),
                ('audit', {'summation': {'inputs': self.SUM}}, 0, ('Verdict: PASS',)),
                ('audit', {'summation': {'inputs': flipped}}, 1, ('Violation:', 'cancellation', 'Verdict: FAIL'))):
            out, err = self.run_one(action, self.file(value), status=status)
            self.assertEqual(err, '')
            for part in (*parts, cli.PHASE_SAFETY_NOTE):
                self.assertIn(part, out)

    def test_text_from_the_file_does_not_control_the_terminal(self):
        out, _ = self.run_one('audit', self.file({'\x1b[2J\nVerdict: PASS': 1}), status=1)
        self.assertNotIn('\x1b', out)
        self.assertNotIn('\nVerdict: PASS', out)


# ---- agent harness -------------------------------------------------------------------------------
REQUIRED = {'phase.polarity_summation': {'pair'}, 'phase.group_delay': set(), 'phase.audit_plan': {'plan'}}
OPTIONAL = {'phase.polarity_summation': {
                'crossover_topology', 'crossover_hz', 'delay_ms', 'polarity_a', 'polarity_b', 'level_a_db', 'level_b_db',
                'tweeter_hpf_hz', 'measured_phase_difference'},
            'phase.group_delay': {'sections', 'freq_min_hz', 'freq_max_hz', 'points', 'measured'},
            'phase.audit_plan': set()}
LIMITS = {'crossover_hz': (20, 20000), 'delay_ms': (0, 200), 'level_a_db': (-60, 0), 'level_b_db': (-60, 0),
          'tweeter_hpf_hz': (800, 20000), 'freq_min_hz': (1, 100000), 'freq_max_hz': (1, 100000), 'points': (8, 512)}
CHOICES = {'pair': ('stereo', 'sub_main', 'biamp'), 'crossover_topology': ('LR2', 'LR4', 'BW2', 'BW4', 'none'),
           'polarity_a': ('normal', 'inverted'), 'polarity_b': ('normal', 'inverted')}
ARRAYS = ('measured_phase_difference', 'sections', 'measured')


class Harness(unittest.TestCase):
    SUM, CHAIN = Command.SUM, Command.CHAIN
    ARGUMENTS = {'phase.polarity_summation': SUM, 'phase.group_delay': CHAIN,
                 'phase.audit_plan': {'plan': {'summation': {'inputs': SUM}}}}
    FUNCTIONS = {'phase.polarity_summation': pa.evaluate_polarity_and_summation,
                 'phase.group_delay': pa.analyze_group_delay, 'phase.audit_plan': pa.audit_phase_plan}
    CASES = [('phase.polarity_summation', pa.evaluate_polarity_and_summation, {'pair': 'stereo', 'delay_ms': 0.5}),
             ('phase.polarity_summation', pa.evaluate_polarity_and_summation, {
                 **SUM, 'crossover_topology': 'LR2', 'level_b_db': -3, 'measured_phase_difference': [
                     {'freq_hz': 60, 'phase_deg': 70}, {'freq_hz': 100, 'phase_deg': 110}]}),
             ('phase.polarity_summation', pa.evaluate_polarity_and_summation, {
                 'pair': 'biamp', 'crossover_topology': 'BW4', 'crossover_hz': 2000, 'tweeter_hpf_hz': 2500}),
             ('phase.group_delay', pa.analyze_group_delay, {**CHAIN, 'freq_min_hz': 30, 'freq_max_hz': 300}),
             ('phase.group_delay', pa.analyze_group_delay, {'measured': measurement(comb(0.5))}),
             ('phase.audit_plan', pa.audit_phase_plan, {'plan': summed('LR2')}),
             ('phase.audit_plan', pa.audit_phase_plan, {'plan': {}})]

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

    def unsafe(self, operation, function, report):
        """A result of the module that is not safe is never returned."""
        with self.subTest(operation=operation), mock.patch.object(pa, function.__name__, return_value=report), \
                self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, self.ARGUMENTS[operation], None)
        self.assertEqual(caught.exception.code, 'safety_violation')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('phase.')}, set(REQUIRED))
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        self.assertEqual(set(re.findall(r'^\| `(phase\.\w+)` \|', contract, re.MULTILINE)), set(REQUIRED))
        for name, required in REQUIRED.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(set(schema['required']), required)
                self.assertEqual(set(schema['properties']), required | OPTIONAL[name])
                row, = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                _, _, needed, optional, _, _ = row.split('|')
                for arguments, cell in ((required, needed), (OPTIONAL[name], optional)):
                    for argument in arguments:
                        self.assertIn(f'`{argument}`', cell)
                keys = re.search(r'`\{([\w,]+)\}` \|$', row)[1].split(',')
                self.assertEqual(len(keys), len(set(keys)))
                self.assertEqual(set(self.run_op(name, **self.ARGUMENTS[name])), set(keys))

    def test_the_schemas_are_flat(self):
        """As the contract says: plain objects, checked by the operation."""
        for name in REQUIRED:
            for argument, rule in OPERATION_SCHEMAS[name]['properties'].items():
                with self.subTest(name=name, argument=argument):
                    if argument in LIMITS:
                        self.assertEqual((rule['minimum'], rule['maximum']), LIMITS[argument])
                    elif argument in CHOICES:
                        self.assertEqual(rule, {'type': 'string', 'enum': list(CHOICES[argument])})
                    elif argument in ARRAYS:
                        self.assertEqual(rule, {'type': 'array', 'items': {'type': 'object'}})
                    elif argument == 'notes':
                        self.assertEqual((rule['type'], rule['maxLength']), ('string', 500))
                    else:
                        self.assertEqual(rule, {'type': 'object'})

    def test_the_fields_in_the_contract(self):
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        section = re.split(r'\n##+ ', contract.split('### Phase and polarity operations\n')[1])[0]
        for field in (*(f'`{name}`' for name in (
                *pa.SUM_FIELDS, *pa.DELAY_FIELDS, *pa.SECTION_FIELDS, *pa.PAIRS, *pa.TOPOLOGIES, *pa.POLARITIES,
                *(name for names in pa.SECTION_FIELDS.values() for name in names), 'aligned', 'partial_loss', 'cancellation',
                'below_threshold', 'bass_overhang', 'transient_smear', 'bass_overhang_and_transient_smear',
                'not_evaluated', *pa._DIP_ADVICE)), '{' + ','.join(pa.EQ_FIELDS) + '}'):
            self.assertIn(field, section)

    def test_results_are_those_of_the_module(self):
        for operation, function, args in self.CASES:
            payload = args['plan'] if set(args) == {'plan'} else args
            with self.subTest(operation=operation, args=str(args)[:200]):
                self.assertEqual(self.run_op(operation, **args), function(payload))

    def test_wrong_arguments_are_refused(self):
        for name, args in self.ARGUMENTS.items():
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in REQUIRED[name]:
                self.invalid(name, **{key: value for key, value in args.items() if key != field})
            for field in REQUIRED[name] | OPTIONAL[name]:
                if field in LIMITS:
                    low, high = LIMITS[field]
                    wrong = (None, 'x', True, {}, [], NAN, INF, -INF, 10 ** 400, low - 1, high + 1)
                elif field in CHOICES or field == 'notes':
                    wrong = (None, 1, True, {}, [], '', 'x' * 501)
                elif field in ARRAYS:
                    wrong = (None, 'x', 1, True, {}, [1], [None])
                else:
                    wrong = (None, 'x', 1, True, [], [{}])
                for value in wrong:
                    self.invalid(name, **{**args, field: value})

    def test_a_result_that_is_not_safe_is_never_returned(self):
        for operation, function in self.FUNCTIONS.items():
            honest = self.run_op(operation, **self.ARGUMENTS[operation])
            for flag in ('applied', 'live_sound_changed'):
                for value in (True, None, 0, 'no'):
                    self.unsafe(operation, function, {**honest, flag: value})
            self.unsafe(operation, function, {key: value for key, value in honest.items()
                                              if key != 'live_sound_changed'})
        name, function = 'phase.polarity_summation', pa.evaluate_polarity_and_summation
        honest = function(self.SUM)
        for change in ({'max_eq_gain_db': 1}, {'delay_adjust_ms': -0.1}, {'delay_adjust_ms': 20.1},
                       {'delay_adjust_ms': NAN}):
            self.unsafe(name, function, {**honest, 'recommended': {**honest['recommended'], **change}})
        self.unsafe('phase.group_delay', pa.analyze_group_delay,
                    {**pa.analyze_group_delay(self.CHAIN), 'max_eq_gain_db': 1})

    def test_refused_values(self):
        for args in ({'pair': 'sub_main'}, {'pair': 'sub_main', 'crossover_topology': 'LR4'},
                     {**self.SUM, 'tweeter_hpf_hz': 2000}, {**self.SUM, 'pair': 'biamp'},
                     *({**self.SUM, 'measured_phase_difference': rows} for rows in (
                         [], [{}], [{'freq_hz': 80, 'phase_deg': True}], [{'freq_hz': 80, 'phase_deg': NAN}],
                         [{'freq_hz': 80, 'phase_deg': 1, 'x': 1}], [{'freq_hz': 80, 'phase_deg': 1}] * 2))):
            self.failure('phase.polarity_summation', **args)
        for args in ({}, {'sections': []}, {'sections': [{}]}, {'sections': [{'type': 'comb'}]}, {'points': 10},
                     {'sections': [{**section('highpass', 'LR4'), 'gain_db': 1}]},
                     {'sections': [section('highpass', 'LR4')] * 33},
                     {'sections': [section('highpass', 'LR4', True)]}, {'measured': measurement(comb(1), points=7)},
                     {**self.CHAIN, 'freq_min_hz': 300, 'freq_max_hz': 30}):
            self.failure('phase.group_delay', **args)

    def test_bad_plans_are_results(self):
        report = summed()
        for plan in ({}, {'x': 1}, {'summation': None}, {**report, 'applied': True},
                     {**report, 'live_sound_changed': True}, {**report, 'verdict': 'cancellation'},
                     {**report, 'null_depth_db': NAN}, {'summation': {'inputs': {**self.SUM, 'polarity_b': 'inverted'}}},
                     {'summation': {'inputs': self.SUM}, 'eq': [{'freq_hz': 80, 'gain_db': 6, 'q': 1}]},
                     {'summation': {'inputs': {**self.SUM, 'delay_ms': -1}}}):
            result = self.run_op('phase.audit_plan', plan=plan)
            self.assertIs(result['ok'], False)
            self.assertTrue(result['violations'])
        lost = self.run_op('phase.polarity_summation', **{**self.SUM, 'polarity_b': 'inverted'})
        self.assertEqual((lost['ok'], lost['verdict']), (True, 'cancellation'))
        for result in (lost, self.run_op('phase.group_delay', **self.CHAIN)):
            self.assertIs(self.run_op('phase.audit_plan', plan=result)['ok'], True)


if __name__ == '__main__':
    unittest.main()
