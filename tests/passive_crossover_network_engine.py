"""Passive crossover, Zobel, L-pad and thermal engine. Synthetic: no audio device, network or host is used."""
import ast
import contextlib
import io
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import passive_crossover_network_engine as engine  # noqa: E402

MODULE = 'garage_audio.passive_crossover_network_engine'
GUIDE = ROOT / 'docs/passive-crossover-network-engine.md'
SOURCE = ROOT / 'garage_audio/passive_crossover_network_engine.py'
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '1', '', [], {}, 1j)
TOPOLOGIES = tuple(engine.PROTOTYPES)
IMPEDANCES = (4, 6, 8, 16)
FREQUENCIES = (800.0, 1600.0, 2500.0, 5000.0)
VERDICTS = {
    'two-way-bookshelf-lr2-2500hz': 'PASS', 'econowave-horn-lpad-1600hz': 'PASS', 'vintage-garage-recap-audit': 'WARN',
    'high-power-pa-shop-monitor': 'PASS', '4ohm-impedance-dip-warning': 'WARN', 'uncompensated-high-le-woofer': 'WARN',
    'undersized-lpad-thermal-fail': 'FAIL', 'unsafe-low-tweeter-hpf-fail': 'FAIL',
    'bessel-studio-nearfield-3000hz': 'PASS'}
UNSAFE = 'unsafe-low-tweeter-hpf-fail'


def net(**values):
    """A lossless network on resistors, so that the textbook response is exact."""
    return {'crossover_hz': 2500.0, 'inductor_dcr_ohm': 0.0, **values}


def ideal(order, alignment, crossover=2500.0, ohm=8, **values):
    profile = engine.validate_profile(net(order=order, alignment=alignment, crossover_hz=crossover, impedance_ohm=ohm,
                                          **values))
    return engine.build_network(profile)


def by_name(values):
    return {name: value for name, _, _, value in values}


def run(*args, stdin=''):
    """(exit code, stdout, stderr) of the command in this process."""
    out, err, old = io.StringIO(), io.StringIO(), sys.stdin
    sys.stdin = io.TextIOWrapper(io.BytesIO(stdin if isinstance(stdin, bytes) else stdin.encode()))
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = engine.main(list(args))
            except SystemExit as stop:
                code = stop.code
    finally:
        sys.stdin = old
    return code, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def close(self, actual, expected, relative=1e-9):
        self.assertTrue(math.isclose(actual, expected, rel_tol=relative, abs_tol=1e-12), f'{actual} != {expected}')

    def refused(self, call, *args, code=None):
        with self.assertRaises(engine.CrossoverEngineError) as caught:
            call(*args)
        if code:
            self.assertEqual(caught.exception.code, code)


class PartValues(Case):
    def test_hand_computed_lowpass(self):
        # order, alignment, fc, R -> parts in mH and uF, worked out by hand to four digits
        for order, alignment, freq, ohm, expected in (
                (1, 'butterworth', 2500, 8, {'L1': 0.5093}),
                (1, 'butterworth', 1000, 4, {'L1': 0.6366}),
                (2, 'linkwitz-riley', 2500, 8, {'L1': 1.0186, 'C2': 3.9789}),
                (2, 'butterworth', 2500, 8, {'L1': 0.7203, 'C2': 5.6270}),
                (2, 'bessel', 2500, 8, {'L1': 0.6935, 'C2': 3.6119}),
                (3, 'butterworth', 2500, 8, {'L1': 0.7639, 'C2': 10.6103, 'L3': 0.2546}),
                (3, 'butterworth', 1000, 4, {'L1': 0.9549, 'C2': 53.0516, 'L3': 0.3183})):
            with self.subTest(order=order, alignment=alignment, freq=freq, ohm=ohm):
                parts = by_name(engine.lowpass_values(order, alignment, freq, ohm))
                self.assertEqual(set(parts), set(expected))
                for name, value in expected.items():
                    self.assertAlmostEqual(parts[name] * (1e3 if name[0] == 'L' else 1e6), value, 3)

    def test_hand_computed_highpass(self):
        for order, alignment, freq, ohm, expected in (
                (1, 'butterworth', 2500, 8, {'C1': 7.9577}),
                (2, 'linkwitz-riley', 2500, 8, {'C1': 3.9789, 'L2': 1.0186}),
                (2, 'butterworth', 2500, 8, {'C1': 5.6270, 'L2': 0.7203}),
                (2, 'bessel', 2500, 8, {'C1': 5.8442, 'L2': 1.1221}),
                (3, 'butterworth', 2500, 8, {'C1': 5.3052, 'L2': 0.3820, 'C3': 15.9155})):
            with self.subTest(order=order, alignment=alignment):
                parts = by_name(engine.highpass_values(order, alignment, freq, ohm))
                self.assertEqual(set(parts), set(expected))
                for name, value in expected.items():
                    self.assertAlmostEqual(parts[name] * (1e3 if name[0] == 'L' else 1e6), value, 3)

    def test_formulas(self):
        factors = {(1, 'butterworth'): (1.0,), (2, 'butterworth'): (1.41421356, 0.70710678),
                   (2, 'linkwitz-riley'): (2.0, 0.5), (2, 'bessel'): (1.36165412, 0.45388471),
                   (3, 'butterworth'): (1.5, 1.33333333, 0.5)}
        for topology, wanted in factors.items():
            for ohm in IMPEDANCES:
                for freq in FREQUENCIES:
                    with self.subTest(topology=topology, ohm=ohm, freq=freq):
                        omega = 2 * math.pi * freq
                        low = [part[3] for part in engine.lowpass_values(*topology, freq, ohm)]
                        high = [part[3] for part in engine.highpass_values(*topology, freq, ohm)]
                        for index, factor in enumerate(wanted):
                            inductor, capacitor = ohm / omega, 1 / (omega * ohm)
                            self.close(low[index], factor * (capacitor if index % 2 else inductor), 1e-5)
                            self.close(high[index], (inductor if index % 2 else capacitor) / factor, 1e-5)

    def test_bessel_polynomial(self):
        # 3 / (s^2 + 3 s + 3) at the stretched frequency has to be the same filter
        first, second = engine.PROTOTYPES[2, 'bessel']
        for ratio in (0.1, 0.5, 1.0, 2.0, 10.0):
            with self.subTest(ratio=ratio):
                s = 1j * ratio * first
                ours = 1 / (1 + first * 1j * ratio + first * second * (1j * ratio) ** 2)
                self.assertAlmostEqual(abs(ours - 3 / (s * s + 3 * s + 3)), 0, 12)

    def test_e12(self):
        for value, expected in ((7.958, 8.2), (0.5093, 0.47), (1.0186, 1.0), (3.979, 3.9), (9.5, 10.0), (0.0999, 0.1),
                                (10.61, 10.0), (53.05, 56.0), (2.4, 2.2), (2.45, 2.7), (0.47, 0.47), (990.0, 1000.0)):
            with self.subTest(value=value):
                self.assertEqual(engine.nearest_e12(value), expected)

    def test_e12_keeps_every_series_value(self):
        for power in (-2, 0, 2):
            for step in engine.E12:
                value = float(f'{step}e{power}')
                with self.subTest(value=value):
                    self.assertEqual(engine.nearest_e12(value), value)

    def test_commercial(self):
        for kind, value, core, expected in (('C', 7.958, 'air', 8.0), ('C', 3.979, 'air', 4.0), ('L', 1.0186, 'air', 1.0),
                                            ('L', 4.4, 'iron', 4.7), ('L', 0.354, 'iron', 0.35), ('L', 0.51, 'iron', 0.5)):
            with self.subTest(kind=kind, value=value, core=core):
                self.assertEqual(engine.nearest_commercial(kind, value, core), expected)
        for table in (engine.FILM_CAPS_UF, engine.AIR_CORES_MH, engine.IRON_CORES_MH):
            self.assertEqual(list(table), sorted(set(table)))

    def test_far_part_warns(self):
        report = engine.design(net(crossover_hz=20000.0, impedance_ohm=4, order=3, values='commercial'))
        self.assertEqual(report['checks']['part_values']['status'], 'WARN')

    def test_polarity(self):
        for order, alignment in TOPOLOGIES:
            with self.subTest(order=order, alignment=alignment):
                report = engine.design(net(order=order, alignment=alignment))
                self.assertEqual(report['tweeter_polarity'], 'inverted' if order == 2 else 'normal')


class Losses(Case):
    def test_insertion_loss(self):
        for dcr, load, expected in ((0.0, 8.0, 0.0), (0.4, 8.0, 0.42379), (0.8, 8.0, 0.82785), (4.0, 4.0, 6.02060)):
            with self.subTest(dcr=dcr, load=load):
                self.assertAlmostEqual(engine.dcr_insertion_loss_db(dcr, load), expected, 5)

    def test_loss_is_that_of_the_simulation(self):
        for order, count in ((1, 1), (2, 1), (3, 2)):
            for dcr in (0.1, 0.5, 1.0):
                with self.subTest(order=order, dcr=dcr):
                    profile = engine.validate_profile(net(order=order, inductor_dcr_ohm=dcr))
                    point = engine.simulate(engine.build_network(profile), 1.0)
                    self.assertAlmostEqual(-engine.db(point['woofer']), engine.dcr_insertion_loss_db(count * dcr, 8), 4)

    def test_default_dcr(self):
        self.close(engine.default_dcr_ohm(1.0), 0.42)
        self.close(engine.default_dcr_ohm(1.0, 'iron'), 0.15)
        self.close(engine.default_dcr_ohm(4.0, 'iron'), 0.30)

    def test_high_dcr_warns(self):
        for dcr, status in ((0.97, 'PASS'), (0.98, 'WARN')):    # 1 dB is 0.976 ohm at 8 ohm
            with self.subTest(dcr=dcr):
                report = engine.design(net(inductor_dcr_ohm=dcr))
                self.assertEqual(report['checks']['insertion_loss']['status'], status)


class Response(Case):
    def test_level_at_crossover(self):
        for topology in TOPOLOGIES:
            expected = 20 * math.log10(0.5) if topology[1] == 'linkwitz-riley' else 20 * math.log10(math.sqrt(0.5))
            for ohm in IMPEDANCES:
                for freq in FREQUENCIES:
                    with self.subTest(topology=topology, ohm=ohm, freq=freq):
                        point = engine.simulate(ideal(*topology, freq, ohm), freq)
                        self.assertAlmostEqual(engine.db(point['woofer']), expected, 9)
                        self.assertAlmostEqual(engine.db(point['tweeter']), expected, 9)

    def test_slopes(self):
        for topology in TOPOLOGIES:
            network = ideal(*topology)
            for branch, near, far in (('woofer', 2.5e5, 5e5), ('tweeter', 25.0, 12.5)):
                with self.subTest(topology=topology, branch=branch):
                    drop = engine.db(engine.simulate(network, near)[branch]) - engine.db(
                        engine.simulate(network, far)[branch])
                    self.assertAlmostEqual(drop, topology[0] * 20 * math.log10(2), 2)

    def test_butterworth_magnitude(self):
        for order in (1, 2, 3):
            network = ideal(order, 'butterworth')
            for ratio in (0.1, 0.5, 0.9, 1.5, 3.0, 8.0):
                with self.subTest(order=order, ratio=ratio):
                    point = engine.simulate(network, 2500.0 * ratio)
                    self.close(abs(point['woofer']), 1 / math.sqrt(1 + ratio ** (2 * order)))
                    self.close(abs(point['tweeter']), 1 / math.sqrt(1 + ratio ** (-2 * order)))

    def test_sum(self):
        flat = ((1, 'butterworth'), (2, 'linkwitz-riley'), (3, 'butterworth'))
        for topology in flat:
            for ratio in (0.1, 0.5, 1.0, 2.0, 7.0):
                with self.subTest(topology=topology, ratio=ratio):
                    self.assertAlmostEqual(abs(engine.simulate(ideal(*topology), 2500 * ratio)['electrical_sum']), 1, 9)
        # inverted Butterworth has a 3 dB peak; Bessel is 149 degrees apart, 2 * 0.7071 * cos(15.7) = 1.3615
        self.assertAlmostEqual(abs(engine.simulate(ideal(2, 'butterworth'), 2500)['electrical_sum']), math.sqrt(2), 9)
        self.assertAlmostEqual(abs(engine.simulate(ideal(2, 'bessel'), 2500)['electrical_sum']), 1.36165, 4)

    def test_equal_polarity_would_leave_a_null(self):
        for alignment in ('butterworth', 'linkwitz-riley'):
            with self.subTest(alignment=alignment):
                point = engine.simulate(ideal(2, alignment), 2500.0)
                self.assertLess(abs(point['woofer'] - point['tweeter']), 1e-9)

    def test_acoustic_sum_ignores_the_pad(self):
        for loss in (0.0, 3.0, 10.0):
            with self.subTest(loss=loss):
                point = engine.simulate(ideal(2, 'linkwitz-riley', lpad_db=loss), 2500.0)
                self.assertAlmostEqual(engine.db(point['acoustic_sum']), 0, 9)
                self.assertAlmostEqual(engine.db(point['tweeter']), engine.db(0.5) - loss, 9)


class Impedance(Case):
    def test_driver(self):
        for freq, re_ohm, le_mh, expected in ((1000, 6.0, 1.0, complex(6, 6.283185)), (100, 3.0, 0.0, 3 + 0j),
                                              (10000, 4.0, 0.1, complex(4, 6.283185))):
            with self.subTest(freq=freq):
                self.assertAlmostEqual(abs(engine.driver_impedance(freq, re_ohm, le_mh) - expected), 0, 5)

    def test_constant_resistance_networks(self):
        for order in (1, 3):                # both Butterworth networks of odd order are constant-resistance
            for ohm in IMPEDANCES:
                for ratio in (0.01, 0.5, 1.0, 2.0, 8.0):
                    with self.subTest(order=order, ohm=ohm, ratio=ratio):
                        point = engine.simulate(ideal(order, 'butterworth', ohm=ohm), 2500 * ratio)
                        self.assertAlmostEqual(abs(point['impedance'] - ohm), 0, 8)

    def test_ladder_against_direct_formula(self):
        for freq in (50.0, 900.0, 2500.0, 12000.0):
            with self.subTest(freq=freq):
                s = 2j * math.pi * freq
                coil, cap, load = 1e-3, 5e-6, engine.driver_impedance(freq, 6.0, 0.7)
                shunt = 1 / (1 / load + s * cap)
                parts = [{'name': 'L', 'kind': 'L', 'place': 'series', 'si': coil, 'ohm': 0.3},
                         {'name': 'C', 'kind': 'C', 'place': 'shunt', 'si': cap}]
                found = engine.solve_ladder(parts, load, freq)
                total = 0.3 + s * coil + shunt
                self.assertAlmostEqual(abs(found['input'] - total), 0, 9)
                self.assertAlmostEqual(abs(found['transfer'] - shunt / total), 0, 12)
                self.assertAlmostEqual(abs(found['parts']['C'][1] - found['transfer'] * s * cap), 0, 12)
                self.assertAlmostEqual(abs(found['parts']['L'][0] + found['transfer'] - 1), 0, 12)

    def test_thresholds(self):
        for amp, ohm, expected in ((4, 3.2, 'PASS'), (4, 3.1999, 'WARN'), (4, 2.0, 'WARN'), (4, 1.9999, 'FAIL'),
                                   (8, 6.0, 'PASS'), (8, 5.9999, 'WARN'), (8, 4.0, 'WARN'), (8, 3.9999, 'FAIL')):
            with self.subTest(amp=amp, ohm=ohm):
                self.assertEqual(engine.judge_load(ohm, amp), expected)

    def test_dip_in_a_report(self):
        for ohm, amp, expected in ((4, 4, 'PASS'), (6, 8, 'PASS'), (8, 8, 'PASS'), (4, 8, 'WARN')):
            with self.subTest(ohm=ohm, amp=amp):
                report = engine.design(net(order=1, impedance_ohm=ohm, amp_min_load_ohm=amp))
                self.assertAlmostEqual(report['load']['min_ohm'], ohm, 5)
                self.assertEqual(report['load']['status'], expected)
                self.assertEqual(report['checks']['amplifier_load']['status'], expected)
        self.assertEqual(engine.design(net(order=1, impedance_ohm=4, woofer_re_ohm=1.5))['load']['status'], 'FAIL')

    def test_response_rows(self):
        for points in (2, 7, 61, 1000):
            with self.subTest(points=points):
                rows = engine.analyze(net(points=points))['response']
                self.assertEqual((len(rows), rows[0]['freq_hz'], rows[-1]['freq_hz']), (points, 20.0, 20000.0))
                self.assertTrue(all(row['impedance_ohm'] > 0 for row in rows))
        freqs = engine.log_frequencies(31)
        self.close(freqs[1] / freqs[0], freqs[30] / freqs[29])


class Zobel(Case):
    def test_values(self):
        for re_ohm, le_mh, resistor, microfarad in ((6.4, 0.5, 8.0, 7.8125), (6.0, 1.5, 7.5, 26.666667),
                                                    (3.2, 0.32, 4.0, 20.0), (12.8, 2.56, 16.0, 10.0)):
            with self.subTest(re_ohm=re_ohm, le_mh=le_mh):
                found = engine.zobel_values(re_ohm, le_mh)
                self.close(found[0], resistor)
                self.assertAlmostEqual(found[1] * 1e6, microfarad, 5)

    def test_report(self):
        report = engine.zobel({'woofer_re_ohm': 6.4, 'woofer_le_mh': 0.5})
        self.assertEqual((report['zobel']['resistor_ohm'], report['zobel']['capacitor_uf']), (8.0, 7.8125))
        self.assertEqual((report['zobel']['resistor_e12_ohm'], report['zobel']['capacitor_e12_uf']), (8.2, 8.2))
        self.assertIsNone(report['rolloff'])

    def test_first_order_flattens_without_it(self):
        report = engine.zobel(net(order=1, woofer_re_ohm=6.4, woofer_le_mh=1.0))
        rows = report['rolloff']
        self.assertEqual([row['multiple'] for row in rows], [1, 2, 4, 10])
        # far above fc only the two inductances are left: Le / (Le + L)
        self.assertAlmostEqual(rows[-1]['uncompensated_db'], engine.db(1.0 / 1.5093), 1)
        self.assertGreater(rows[-1]['uncompensated_deviation_db'], 15)
        self.assertEqual(report['verdict'], 'PASS')

    def test_it_helps(self):
        for order, alignment in TOPOLOGIES:
            for le_mh in (0.5, 1.0, 2.0):
                with self.subTest(order=order, alignment=alignment, le_mh=le_mh):
                    rows = engine.zobel(net(order=order, alignment=alignment, woofer_re_ohm=6.4,
                                            woofer_le_mh=le_mh))['rolloff']
                    worst = [max(abs(row[f'{side}_deviation_db']) for row in rows)
                             for side in ('uncompensated', 'compensated')]
                    self.assertLess(worst[1], 1.5)
                    self.assertLess(worst[1], worst[0])
                    for row in rows:
                        self.assertAlmostEqual(row['zobel_benefit_db'],
                                               row['uncompensated_deviation_db'] - row['compensated_deviation_db'], 5)

    def test_design_advises_one(self):
        base = net(order=1, woofer_re_ohm=6.4, woofer_le_mh=1.0)
        self.assertEqual(engine.design(base)['checks']['woofer_rolloff']['status'], 'WARN')
        self.assertEqual(engine.design({**base, 'zobel': True})['checks']['woofer_rolloff']['status'], 'PASS')

    def test_resistor_power(self):
        # without a crossover, at 20 kHz: V^2 Rz / (Rz^2 + Xc^2)
        report = engine.zobel({'woofer_re_ohm': 6.4, 'woofer_le_mh': 0.5, 'amp_power_w': 100.0})
        reactance = 1 / (2 * math.pi * 20000 * 7.8125e-6)
        self.assertAlmostEqual(report['resistors'][0]['worst_case_w'], 800 * 8 / (64 + reactance ** 2), 4)


class LPad(Case):
    def test_known_values(self):
        for ohm, loss, series, parallel in ((8, 3.0, 2.3364, 19.3922), (8, 6.0, 3.9905, 8.0382), (8, 10.0, 5.4702, 3.6999),
                                            (4, 6.0, 1.9953, 4.0191), (16, 20.0, 14.4, 1.7778)):
            with self.subTest(ohm=ohm, loss=loss):
                found = engine.lpad_values(ohm, loss)
                self.assertAlmostEqual(found[0], series, 3)
                self.assertAlmostEqual(found[1], parallel, 3)

    def test_constant_impedance_and_loss(self):
        for ohm in IMPEDANCES:
            for loss in (0.0, 1e-6, 0.5, 1.0, 3.0, 6.0, 12.0, 20.0, 40.0):
                with self.subTest(ohm=ohm, loss=loss):
                    series, parallel = engine.lpad_values(ohm, loss)
                    total = engine.lpad_input_ohm(ohm, series, parallel)
                    self.close(total, ohm)
                    self.assertAlmostEqual(20 * math.log10(total / (total - series)), loss, 9)

    def test_zero(self):
        self.assertEqual(engine.lpad_values(8, 0), (0.0, None))
        report = engine.lpad({'amp_power_w': 100.0})
        self.assertEqual((report['lpad']['needed'], report['lpad']['input_ohm'], report['resistors']), (False, 8.0, []))

    def test_refusals(self):
        for ohm, loss in ((8, -0.1), (8, 40.1), (0, 3), (-8, 3), *((8, bad) for bad in NOT_NUMBERS),
                          *((bad, 3) for bad in NOT_NUMBERS)):
            with self.subTest(ohm=ohm, loss=loss):
                self.refused(engine.lpad_values, ohm, loss)


class Thermal(Case):
    def test_dissipation(self):
        for power in (10.0, 100.0, 500.0):
            for loss in (0.0, 1.0, 3.0, 6.0, 10.0):
                with self.subTest(power=power, loss=loss):
                    series, parallel, tweeter = engine.lpad_dissipation(power, loss)
                    rs, rp = engine.lpad_values(8, loss)
                    square = power * 8
                    self.assertAlmostEqual(series, square / 64 * rs, 9)
                    self.assertAlmostEqual(parallel, (square * 10 ** (-loss / 10) / rp) if rp else 0, 9)
                    self.assertAlmostEqual(series + parallel + tweeter, power, 9)

    def test_judge_rating(self):
        for rating, basis, full, expected in ((25.0, 10.0, 10.0, 'PASS'), (24.99, 10.0, 10.0, 'WARN'),
                                              (10.0, 10.0, 10.0, 'WARN'), (9.99, 10.0, 10.0, 'FAIL'),
                                              (25.0, 10.0, 30.0, 'WARN'), (30.0, 10.0, 30.0, 'PASS')):
            with self.subTest(rating=rating, full=full):
                self.assertEqual(engine.judge_rating(rating, basis, full), expected)

    def test_report(self):
        rows = {row['name']: row for row in engine.lpad({'lpad_db': 6.0, 'amp_power_w': 20.0})['resistors']}
        self.assertAlmostEqual(rows['lpad_series']['worst_case_w'], 9.97626, 4)
        for row in rows.values():
            with self.subTest(name=row['name']):
                self.assertAlmostEqual(row['required_rating_w'], 2.5 * row['worst_case_w'], 4)
                self.assertGreaterEqual(row['recommended_rating_w'], row['required_rating_w'])
                self.assertEqual(row['undersized_common_ratings_w'], [5.0, 10.0])
                self.assertEqual(row['status'], 'SKIPPED')

    def test_continuous_power(self):
        row = engine.lpad({'lpad_db': 6.0, 'amp_power_w': 100.0, 'continuous_power_w': 10.0})['resistors'][0]
        self.close(row['continuous_w'], row['worst_case_w'] / 10, 1e-5)
        self.assertGreaterEqual(row['recommended_rating_w'], row['worst_case_w'])

    def test_small_resistors(self):
        for rating, power, expected in ((5.0, 50.0, 'FAIL'), (10.0, 50.0, 'FAIL'), (5.0, 8.0, 'WARN'),
                                        (10.0, 12.0, 'WARN'), (10.0, 8.0, 'PASS'), (5.0, 4.0, 'PASS')):
            with self.subTest(rating=rating, power=power):
                report = engine.lpad({'lpad_db': 6.0, 'amp_power_w': power, 'lpad_series_rating_w': rating})
                self.assertEqual(report['verdict'], expected)

    def test_too_hot_for_one_part(self):
        self.assertIsNone(engine.lpad({'lpad_db': 20.0, 'amp_power_w': 5000.0})['resistors'][0]['recommended_rating_w'])

    def test_capacitors(self):
        # 1st order on resistors: the capacitor sees almost the full 100 W, 8 ohm peak of 40 V
        for values, expected in (({'cap_voltage_v': 100.0}, 'PASS'), ({'cap_voltage_v': 50.0}, 'WARN'),
                                 ({'cap_voltage_v': 35.0}, 'FAIL'), ({'cap_type': 'polarized_electrolytic'}, 'FAIL'),
                                 ({'cap_type': 'np_electrolytic'}, 'PASS'),
                                 ({'cap_type': 'np_electrolytic', 'cap_age_years': 14.9}, 'PASS'),
                                 ({'cap_type': 'np_electrolytic', 'cap_age_years': 15.0}, 'WARN'),
                                 ({'cap_type': 'film', 'cap_age_years': 40.0}, 'PASS')):
            with self.subTest(values=values):
                report = engine.design(net(order=1, amp_power_w=100.0, **values))
                self.assertAlmostEqual(report['capacitor_peak_v'], 40.0, 1)
                self.assertEqual(report['checks']['capacitors']['status'], expected)
        self.assertEqual(engine.design(net(cap_type='polarized_electrolytic'))['verdict'], 'FAIL')


class Safety(Case):
    BOUNDARIES = (
        ('crossover_hz', (800.0, 800, 2500.0), (799.9, 799.9999999, 500.0)),
        ('limiter_dbfs', (-12.0, -0.1, -1), (-12.01, -0.09, 0.0, 3.0)),
        ('sweep_dbfs', (-12.0, -30.0), (-11.9, -11.99999, 0.0)),
        ('identify_dbfs', (-20.0, -40.0), (-19.9, -12.0, 0.0)),
        ('sub_delay_ms', (0.0, 20.0, 5), (-0.01, 20.01)),
        ('play_min', (0.0, 240.0, 240), (240.01, 1440.0)))

    def test_boundaries(self):
        for work in (engine.design, engine.analyze, engine.zobel, engine.lpad):
            for name, good, bad in self.BOUNDARIES:
                for value in (*good, *bad):
                    with self.subTest(work=work.__name__, name=name, value=value):
                        report = work(net(**{'woofer_re_ohm': 6.4, 'woofer_le_mh': 0.1, name: value}))
                        self.assertEqual(report['refused'], value in bad)
                        self.assertEqual(report['verdict'] == 'FAIL', value in bad)

    def test_resonance(self):
        for crossover, resonance, bad in ((2000.0, 1000.0, False), (1999.9, 1000.0, True), (2000.0, 1000.1, True),
                                          (800.0, 400.0, False), (800.0, 401.0, True), (799.9, 100.0, True)):
            with self.subTest(crossover=crossover, resonance=resonance):
                report = engine.design(net(crossover_hz=crossover, tweeter_fs_hz=resonance))
                self.assertEqual((report['verdict'] == 'FAIL', report['refused']), (bad, bad))

    def test_eq(self):
        for kind, gain, q, bad in (('Peaking', 0.0, 1.0, False), ('Peaking', -6.0, 5.0, False), ('Peaking', 0.01, 1.0, True),
                                   ('Lowshelf', 0.0, 0.7, False), ('Highshelf', 0.01, 0.7, True),
                                   ('Highshelf', -3.0, 0.7071, False), ('Lowshelf', -3.0, 0.7072, True)):
            with self.subTest(kind=kind, gain=gain, q=q):
                report = engine.design(net(eq=[{'type': kind, 'freq_hz': 1000.0, 'gain_db': gain, 'q': q}]))
                self.assertEqual((report['verdict'] == 'FAIL', report['refused']), (bad, bad))

    def test_a_refused_network_has_no_parts(self):
        for work in (engine.design, engine.analyze, engine.zobel, engine.lpad):
            with self.subTest(work=work.__name__):
                report = work(engine.get_preset(UNSAFE))
                self.assertTrue(report['refused'])
                for name in ('network', 'lowpass', 'highpass', 'zobel', 'lpad', 'resistors', 'response', 'rolloff'):
                    self.assertNotIn(name, report)

    def test_every_bad_filter_counts(self):
        good = {'type': 'Peaking', 'freq_hz': 1000.0, 'gain_db': -1.0}
        report = engine.design(net(eq=[good, good, {**good, 'gain_db': 1.0}]))
        self.assertEqual([report['checks'][f'eq_{index}']['status'] for index in range(3)], ['PASS', 'PASS', 'FAIL'])


class Validation(Case):
    def test_no_numbers(self):
        for name in engine.LIMITS:
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=value):
                    self.refused(engine.design, net(**{name: value}))

    def test_out_of_range(self):
        for name, (low, high, _) in engine.LIMITS.items():
            for value in (low - 1, high * 1.01, 10 ** 400, -10 ** 400):
                with self.subTest(name=name, value=str(value)[:12]):
                    self.refused(engine.check_number, name, value)

    def test_impedances(self):
        for name in ('impedance_ohm', 'tweeter_impedance_ohm', 'amp_min_load_ohm'):
            for value in (0, -8, 5, 8.5, 1e9, *NOT_NUMBERS):
                with self.subTest(name=name, value=value):
                    self.refused(engine.design, net(**{name: value}))

    def test_topologies(self):
        for order in (0, 4, -1, 2.0, True, '2', math.nan, []):
            with self.subTest(order=order):
                self.refused(engine.design, net(order=order), code='unsupported_topology')
        for order, alignment in ((1, 'bessel'), (1, 'linkwitz-riley'), (3, 'bessel'), (3, 'linkwitz-riley')):
            with self.subTest(order=order, alignment=alignment):
                self.refused(engine.design, net(order=order, alignment=alignment), code='unsupported_topology')
        for alignment in ('chebyshev', '', 'Butterworth', 2, True, []):
            with self.subTest(alignment=alignment):
                self.refused(engine.design, net(alignment=alignment))

    def test_other_fields(self):
        shelf = {'type': 'Highshelf', 'freq_hz': 1000.0, 'gain_db': -1.0}
        for values in ({'zobel': 1}, {'zobel': 'yes'}, {'points': 1}, {'points': 1001}, {'points': 5.0}, {'points': True},
                       {'values': 'E12'}, {'inductor_core': 'gold'}, {'cap_type': 'paper'}, {'label': ''}, {'label': 5},
                       {'label': 'a\nb'}, {'label': 'x' * 81}, {'eq': {}}, {'eq': [1]}, {'eq': [{}]}, {'eq': [shelf] * 17},
                       {'eq': [{**shelf, 'type': 'Notch'}]}, {'eq': [{**shelf, 'gain_db': True}]},
                       {'eq': [{**shelf, 'gain_db': math.nan}]}, {'eq': [{**shelf, 'extra': 1}]}, {'unknown': 1}):
            with self.subTest(values=str(values)[:60]):
                self.refused(engine.design, net(**values))
        for profile in (None, [], 'x', 1, {1: 2}):
            with self.subTest(profile=profile):
                self.refused(engine.design, profile)

    def test_missing(self):
        for work, profile in ((engine.design, {}), (engine.analyze, {'crossover_hz': None}), (engine.zobel, {}),
                              (engine.zobel, {'woofer_re_ohm': 6.0}), (engine.design, net(zobel=True)),
                              (engine.design, net(zobel=True, woofer_re_ohm=6.0)), (engine.design, net(woofer_le_mh=1.0)),
                              (engine.design, net(tweeter_le_mh=1.0)), (engine.design, net(cap_voltage_v=100.0)),
                              (engine.lpad, {'lpad_series_rating_w': 5.0}), (engine.lpad, {'continuous_power_w': 5.0})):
            with self.subTest(work=work.__name__, profile=profile):
                self.refused(work, profile, code='missing_field')

    def test_conflicting_values(self):
        self.refused(engine.lpad, {'amp_power_w': 10.0, 'continuous_power_w': 10.1})
        self.refused(engine.zobel, {'woofer_re_ohm': 6.0, 'woofer_le_mh': 0.0})
        self.refused(engine.design, net(zobel=True, woofer_re_ohm=6.0, woofer_le_mh=0.0))

    def test_helpers(self):
        for call, args in ((engine.zobel_values, (6.0, -1.0)), (engine.zobel_values, (0.0, 1.0)),
                           (engine.zobel_values, (True, 1.0)), (engine.lowpass_values, (2, None, 0.0, 8)),
                           (engine.highpass_values, (2, None, 2500.0, 0)), (engine.nearest_e12, (0,)),
                           (engine.nearest_e12, (math.nan,)), (engine.dcr_insertion_loss_db, (-1.0, 8)),
                           (engine.default_dcr_ohm, (0.0,)), (engine.get_preset, ('nope',)), (engine.get_preset, ([],))):
            with self.subTest(call=call.__name__, args=args):
                self.refused(call, *args)

    def test_input_is_not_changed(self):
        profile = engine.get_preset('bessel-studio-nearfield-3000hz')
        engine.analyze(profile)
        self.assertEqual(profile, engine.PRESETS['bessel-studio-nearfield-3000hz'])

    def test_json(self):
        for data in (b'', b'{', b'\xff', b'{"a": NaN}', b'{"a": Infinity}', b'{"a": 1, "a": 2}', b'[' * 100000,
                     b'[' * 33 + b']' * 33, b'{"a":' * 33 + b'1' + b'}' * 33, b' ' * (engine.MAX_INPUT_BYTES + 1),
                     b'1' * 5000):
            with self.subTest(data=data[:20], size=len(data)):
                self.refused(engine.parse_json, data, code='invalid_input')
        self.assertEqual(engine.parse_json(b'[' * 32 + b']' * 32), json.loads('[' * 32 + ']' * 32))
        self.assertEqual(engine.parse_json(rb'{"a": "[[\"[["}'), {'a': '[["[['})
        self.refused(engine.design, engine.parse_json(b'{"crossover_hz": 1e999}'))


class Hardening(Case):
    """Regressions of the review."""
    def test_judgements_do_not_pass_nonsense(self):
        # NaN fails every comparison, so it used to be a PASS
        for bad in (*NOT_NUMBERS, -1.0, None, 10 ** 400):
            for call, args in ((engine.judge_load, (bad,)), (engine.judge_rating, (bad, 1.0, 1.0)),
                               (engine.judge_rating, (5.0, bad, 1.0)), (engine.judge_rating, (5.0, 1.0, bad)),
                               (engine.lpad_dissipation, (bad, 3.0)), (engine.lpad_input_ohm, (bad, 1.0, 1.0)),
                               (engine.lpad_input_ohm, (8.0, bad, 1.0)), (engine.driver_impedance, (bad, 6.0)),
                               (engine.driver_impedance, (1000.0, bad)), (engine.driver_impedance, (1000.0, 6.0, bad)),
                               (engine.nearest_commercial, ('C', bad)), (engine.nearest_commercial, (bad, 1.0))):
                with self.subTest(call=call.__name__, args=str(args)[:60]):
                    self.refused(call, *args)
        self.refused(engine.lpad_input_ohm, 8.0, 1.0, math.nan)
        self.refused(engine.nearest_commercial, 'L', 1.0, 'gold')

    def test_rounded_parts_below_the_tweeter_limit_warn(self):
        for values, corner, status in (
                ({'crossover_hz': 800.0}, 800.0, 'PASS'),
                ({'crossover_hz': 800.0, 'values': 'e12'}, 800 * 24.8680 / 27, 'WARN'),
                ({'crossover_hz': 900.0, 'values': 'e12'}, 900 * 22.1049 / 22, 'PASS'),
                ({'crossover_hz': 2000.0, 'tweeter_fs_hz': 1000.0}, 2000.0, 'PASS'),
                ({'crossover_hz': 2000.0, 'tweeter_fs_hz': 1000.0, 'values': 'e12'}, 2000 * 9.9472 / 10, 'WARN')):
            with self.subTest(values=values):
                report = engine.design(net(order=1, **values))
                self.assertFalse(report['refused'])
                self.assertEqual(report['checks']['built_hpf']['status'], status)
                self.assertAlmostEqual(report['checks']['built_hpf']['value'], corner, 1)

    def test_built_corner_is_exact_for_exact_parts(self):
        for topology in TOPOLOGIES:
            for ohm in IMPEDANCES:
                for freq in FREQUENCIES:
                    with self.subTest(topology=topology, ohm=ohm, freq=freq):
                        check = engine.design(net(order=topology[0], alignment=topology[1], impedance_ohm=ohm,
                                                  crossover_hz=freq))['checks']['built_hpf']
                        self.assertEqual((check['status'], check['value']), ('PASS', freq))

    def test_part_commands_state_their_scope(self):
        for name, verdict in VERDICTS.items():
            for action, scope in (('zobel', 'Zobel network only'), ('lpad', 'L-pad only')):
                with self.subTest(name=name, action=action):
                    report = json.loads(run(action, '--preset', name, '--json')[1])
                    self.assertEqual((report['scope'], report['network_verdict']), (scope, verdict))
                    lines = run(action, '--preset', name)[1].splitlines()
                    self.assertTrue(lines[0].startswith(f"{report['verdict']} ({scope}): "))
                    self.assertEqual(lines[1], f'Whole network: {verdict}'
                                     + ('' if verdict == 'PASS' else '; run design for the reasons'))
        self.assertIsNone(engine.lpad({'lpad_db': 3.0})['network_verdict'])
        self.assertNotIn('Whole network', run('lpad', '--attenuation-db', '3')[1])

    def test_part_commands_advise_the_ratings_of_design(self):
        # lpad used to take the nominal load only and advised 25 W where design advised 50 W
        for name in VERDICTS:
            if name != UNSAFE:
                rows = {row['name']: row for row in engine.design(engine.get_preset(name))['resistors']}
                for work in (engine.lpad, engine.zobel):
                    for row in work(engine.get_preset(name))['resistors']:
                        if row['name'] in rows:
                            with self.subTest(name=name, row=row['name']):
                                self.assertEqual(row, rows[row['name']])

    def test_a_missing_rating_is_said_to_be_not_judged(self):
        report = engine.zobel(engine.get_preset('uncompensated-high-le-woofer'))
        self.assertEqual(report['checks']['zobel']['status'], 'SKIPPED')
        self.assertTrue(report['checks']['zobel']['message'].endswith('not judged, as no rating is given'))

    def test_full_disk(self):
        if not Path('/dev/full').exists():
            self.skipTest('no /dev/full')
        for args in (('thresholds',), ('design', '--preset', 'nope', '--json')):
            with self.subTest(args=args), open('/dev/full', 'wb') as full:
                done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, stdout=full,
                                      stderr=subprocess.PIPE, timeout=60)
                self.assertEqual((done.returncode, done.stderr), (2, b'error: output: cannot be written\n'))


class Presets(Case):
    def test_verdicts(self):
        self.assertEqual(set(engine.PRESETS), set(VERDICTS))
        for name, verdict in VERDICTS.items():
            for work in (engine.design, engine.analyze):
                with self.subTest(name=name, work=work.__name__):
                    report = work(engine.get_preset(name))
                    self.assertEqual(report['verdict'], verdict)
                    json.dumps(report, allow_nan=False)

    def test_reasons(self):
        # each counterexample fails or warns for just the reason in its name
        for name, expected in (('vintage-garage-recap-audit', {'capacitors'}),
                               ('4ohm-impedance-dip-warning', {'amplifier_load'}),
                               ('uncompensated-high-le-woofer', {'woofer_rolloff'}),
                               ('undersized-lpad-thermal-fail', {'lpad_series', 'lpad_parallel', 'zobel'}),
                               (UNSAFE, {'tweeter_hpf', 'tweeter_fs'})):
            with self.subTest(name=name):
                checks = engine.design(engine.get_preset(name))['checks']
                self.assertEqual({key for key, item in checks.items() if item['status'] in ('WARN', 'FAIL')}, expected)

    def test_copies(self):
        engine.get_preset(UNSAFE)['crossover_hz'] = 1.0
        self.assertEqual(engine.PRESETS[UNSAFE]['crossover_hz'], 500.0)

    def test_compare(self):
        good = 'two-way-bookshelf-lr2-2500hz'
        for before, after, verdict, result in ((UNSAFE, good, 'PASS', 'better'), (good, UNSAFE, 'FAIL', 'worse'),
                                               (good, good, 'PASS', 'same verdict')):
            with self.subTest(before=before, after=after):
                report = engine.compare(engine.get_preset(before), engine.get_preset(after))
                self.assertEqual((report['verdict'], report['result']), (verdict, result))


class CommandLine(Case):
    def test_presets(self):
        for name, verdict in VERDICTS.items():
            for action in ('design', 'analyze', 'zobel', 'lpad'):
                for extra in ((), ('--json',)):
                    with self.subTest(name=name, action=action, extra=extra):
                        code, out, err = run(action, '--preset', name, *extra)
                        self.assertEqual(err, '')
                        if action in ('design', 'analyze'):
                            self.assertEqual(code, int(verdict == 'FAIL'))
                        if extra:
                            self.assertEqual(code, int(json.loads(out)['verdict'] == 'FAIL'))
                        else:
                            self.assertEqual(out.startswith('FAIL'), code == 1)

    def test_all_and_lists(self):
        for args, expected in ((('design', '--all'), 1), (('analyze', '--all'), 1), (('zobel', '--all'), 1),
                               (('lpad', '--all'), 1), (('compare', '--all'), 1), (('presets',), 0),
                               (('presets', '--all'), 0), (('presets', '--preset', UNSAFE), 0), (('thresholds',), 0)):
            for extra in ((), ('--json',)):
                with self.subTest(args=args, extra=extra):
                    code, out, err = run(*args, *extra)
                    self.assertEqual((code, err), (expected, ''))
                    if extra:
                        self.assertEqual(json.loads(out)['schema_version'], 1)

    def test_options(self):
        report = json.loads(run('design', '--order', '1', '--crossover-hz', '2500', '--impedance-ohm', '8', '--json')[1])
        self.assertAlmostEqual(report['lowpass'][0]['exact'], 0.509296, 6)
        self.assertAlmostEqual(report['highpass'][0]['exact'], 7.957747, 6)
        for args, expected in (
                (('zobel', '--re-ohm', '6.4', '--le-mh', '0.5'), 0), (('lpad', '--attenuation-db', '6'), 0),
                (('design', '--crossover-hz', '800'), 0), (('design', '--crossover-hz', '799.9'), 1),
                (('design', '--crossover-hz', '2500', '--limiter-dbfs', '-12.01'), 1),
                (('design', '--crossover-hz', '2500', '--limiter-dbfs', '-12'), 0),
                (('design', '--crossover-hz', '2500', '--eq', 'Peaking:3000:0.01:1'), 1),
                (('design', '--crossover-hz', '2500', '--eq', 'Peaking:3000:-3'), 0),
                (('design', '--preset', 'uncompensated-high-le-woofer', '--zobel'), 0),
                (('design', '--preset', UNSAFE, '--crossover-hz', '2500'), 0)):
            with self.subTest(args=args):
                self.assertEqual(run(*args)[0], expected)

    def test_usage_errors(self):
        for args in ((), ('nope',), ('design', '--cross', '2500'), ('design', '--pre', UNSAFE), ('design', '--order', 'x'),
                     ('design', '--preset', UNSAFE, '--all'), ('compare',), ('thresholds', '--all'),
                     ('design', '--eq', 'Peaking'), ('design', '--eq', 'Peaking:1:x')):
            with self.subTest(args=args):
                code, out, err = run(*args)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1))

    def test_invalid_values(self):
        for args in (('design',), ('design', '--crossover-hz', 'nan'), ('design', '--crossover-hz', 'inf'),
                     ('design', '--crossover-hz', '2500', '--impedance-ohm', '0'), ('design', '--preset', 'nope'),
                     ('design', '--crossover-hz', '2500', '--order', '4'), ('design', '--all', '--order', '1'),
                     ('compare', '--preset', UNSAFE), ('design', '--input', 'does-not-exist.json')):
            with self.subTest(args=args):
                code, out, err = run(*args)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1))
                code, out, err = run(*args, '--json')
                self.assertEqual((code, err), (2, ''))
                self.assertIn('code', json.loads(out)['error'])

    def test_input(self):
        text = json.dumps(net())
        self.assertEqual(run('design', '--input', '-', stdin=text)[0], 0)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'network.json'
            path.write_text(text, encoding='utf-8')
            self.assertEqual(run('analyze', '--input', str(path))[0], 0)
            self.assertEqual(run('analyze', '--input', folder)[0], 2)
        both = json.dumps({'before': net(), 'after': net(crossover_hz=500.0)})
        self.assertEqual(run('compare', '--input', '-', stdin=both)[0], 1)
        for data in ('[]', '{', '{"before": {}}', '[' * 5000, b'\xff', ' ' * (engine.MAX_INPUT_BYTES + 1),
                     '{"crossover_hz": "2500"}', '{"crossover_hz": true}', '{"crossover_hz": NaN}'):
            for action in ('design', 'compare'):
                with self.subTest(data=data[:24], action=action):
                    self.assertEqual(run(action, '--input', '-', stdin=data)[0], 2)

    def test_help(self):
        for args in (('--help',), ('design', '--help'), ('compare', '--help')):
            with self.subTest(args=args):
                code, out, err = run(*args)
                self.assertEqual((code, err), (0, ''))
                self.assertIn('usage:', out)


class Process(Case):
    def command(self, *args, **options):
        return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, timeout=60, stdin=subprocess.DEVNULL,
                              **options)

    def test_closed_reader(self):
        for args, expected in ((('presets',), 0), (('thresholds', '--json'), 0), (('--help',), 0),
                               (('design', '--preset', 'two-way-bookshelf-lr2-2500hz'), 0),
                               (('design', '--preset', 'vintage-garage-recap-audit'), 0),
                               (('analyze', '--preset', UNSAFE), 1),
                               (('analyze', '--preset', 'undersized-lpad-thermal-fail', '--points', '1000', '--json'), 1),
                               (('compare', '--all'), 1), (('design', '--preset', 'nope', '--json'), 2)):
            with self.subTest(args=args):
                reader, writer = os.pipe()
                os.close(reader)
                try:
                    done = self.command(*args, stdout=writer, stderr=subprocess.PIPE)
                finally:
                    os.close(writer)
                self.assertEqual((done.returncode, done.stderr), (expected, b''))

    def test_closed_stderr_reader(self):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = self.command('design', '--preset', 'nope', stdout=subprocess.PIPE, stderr=writer)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stdout), (2, b''))

    def test_exit_codes(self):
        for args, expected in ((('design', '--preset', 'two-way-bookshelf-lr2-2500hz'), 0), (('lpad', '--all'), 1),
                               (('design',), 2)):
            with self.subTest(args=args):
                done = self.command(*args, capture_output=True)
                self.assertEqual(done.returncode, expected)
                self.assertNotIn(b'Traceback', done.stderr)

    def test_standard_library_only(self):
        for node in ast.walk(ast.parse(SOURCE.read_text(encoding='utf-8'))):
            names = [item.name for item in node.names] if isinstance(node, ast.Import) else (
                [node.module] if isinstance(node, ast.ImportFrom) else [])
            for name in names:
                with self.subTest(name=name):
                    self.assertIn(name.split('.')[0], sys.stdlib_module_names)


class Guide(Case):
    """Every output and every table of numbers in the guide is what the engine gives."""
    WANTED = {
        'presets': 0, 'thresholds': 0, 'compare --all': 1, 'design --preset two-way-bookshelf-lr2-2500hz': 0,
        'zobel --preset two-way-bookshelf-lr2-2500hz': 0, 'zobel --preset uncompensated-high-le-woofer': 0,
        'design --input my-speaker.json': 0, 'lpad --preset econowave-horn-lpad-1600hz': 0,
        'lpad --preset undersized-lpad-thermal-fail': 1, 'analyze --preset econowave-horn-lpad-1600hz --points 13': 0,
        'design --preset vintage-garage-recap-audit --cap-type polarized_electrolytic': 1,
        'compare --input recap.json': 0, f'design --preset {UNSAFE}': 1, 'zobel --re-ohm 6.4 --le-mh 0.5 --json': 0,
        'design --crossover-hz 2500 --impedance-ohm 5 --json': 2}
    NAMES = {'1st order Butterworth': (1, 'butterworth'), '2nd order Linkwitz-Riley': (2, 'linkwitz-riley'),
             '2nd order Butterworth': (2, 'butterworth'), '2nd order Bessel': (2, 'bessel'),
             '3rd order Butterworth': (3, 'butterworth')}

    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text(encoding='utf-8')
        cls.examples = re.findall(rf'^```sh\npython3 -m {re.escape(MODULE)} ([^\n]*)\n```\n\n```(?:text|json)\n(.*?)^```$',
                                  cls.text, re.M | re.S)

    def rows(self, heading):
        """The cells of every table row under a heading."""
        part = self.text.split(f'\n### {heading}\n', 1)[1].split('\n#', 1)[0]
        return [[cell.strip() for cell in line.strip('|').split('|')] for line in part.splitlines() if line[:1] == '|']

    def test_outputs_are_verbatim(self):
        self.assertEqual(sorted(command for command, _ in self.examples), sorted(self.WANTED))
        # no output block may escape the comparison: only the two input files are left over
        self.assertEqual(len(re.findall(r'^```(?:text|json)$', self.text, re.M)), len(self.examples) + 2)
        with tempfile.TemporaryDirectory() as folder:
            for name in ('my-speaker', 'recap'):
                own = re.search(rf'`{name}\.json`[^\n]*\n\n```json\n(.*?)^```$', self.text, re.M | re.S)[1]
                (Path(folder) / f'{name}.json').write_text(own, encoding='utf-8')
            for command, output in self.examples:
                with self.subTest(command=command):
                    done = subprocess.run([sys.executable, '-m', MODULE, *shlex.split(command)], cwd=folder, timeout=60,
                                          env={**os.environ, 'PYTHONPATH': str(ROOT)}, capture_output=True)
                    self.assertEqual((done.returncode, done.stderr), (self.WANTED[command], b''))
                    self.assertEqual(done.stdout.decode(), output)

    def test_other_commands_run(self):
        commands = {*re.findall(rf'^python3 -m {re.escape(MODULE)} ([a-z][^\n]*)$', self.text, re.M)} - set(self.WANTED)
        self.assertTrue(commands)
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(run(*shlex.split(command))[::2], (0, ''))

    def test_part_table(self):
        def shown(values):
            return ', '.join(f"{name} {value * (1e3 if kind == 'L' else 1e6):.3f}" for name, kind, _, value in values)
        rows = [row for row in self.rows('Part values') if row[0] in self.NAMES and len(row) == 4]
        self.assertEqual(len(rows), 10)
        for name, ohm, low, high in rows:
            with self.subTest(name=name, ohm=ohm):
                values = (*self.NAMES[name], 2500, int(ohm))
                self.assertEqual((low, high), (shown(engine.lowpass_values(*values)),
                                               shown(engine.highpass_values(*values))))

    def test_formula_table(self):
        rows = [row for row in self.rows('Part values') if row[0] in self.NAMES and len(row) == 5]
        self.assertEqual(len(rows), 5)
        for name, low, high, level, polarity in rows:
            topology = self.NAMES[name]
            for cell, values in ((low, engine.lowpass_values), (high, engine.highpass_values)):
                for formula, (part, kind, _, value) in zip(cell.split(', '), values(*topology, 2500, 8), strict=True):
                    with self.subTest(name=name, part=part):
                        found = re.fullmatch(rf'{part} = ' + (r'([\d.]+ )?R / w' if kind == 'L' else
                                                               r'([\d.]+) / \(w R\)'), formula)
                        omega = 5000 * math.pi
                        self.close(float(found[1] or 1) * (8 / omega if kind == 'L' else 1 / (omega * 8)), value, 1e-4)
            with self.subTest(name=name):
                self.assertEqual(level, '-6 dB' if topology[1] == 'linkwitz-riley' else '-3 dB')
                self.assertEqual(polarity, 'inverted' if engine.tweeter_inverted(*topology) else 'normal')

    def test_zobel_lpad_and_derating_tables(self):
        rows = self.rows('Zobel network')[2:]
        self.assertEqual(len(rows), 7)
        for row in rows:
            with self.subTest(row=row):
                ohm, farad = engine.zobel_values(float(row[0]), float(row[1]))
                self.assertEqual(row[2:], [f'{ohm:.2f}', f'{farad * 1e6:.2f}', f'{engine.nearest_e12(ohm):g}',
                                           f'{engine.nearest_e12(farad * 1e6):g}'])
        rows = self.rows('L-pad')[2:]
        self.assertEqual(len(rows), 8)
        for row in rows:
            with self.subTest(row=row):
                loss = float(row[0].removesuffix(' dB'))
                self.assertEqual(row[1:], [*(f'{ohm:.2f}' for load in (8, 4) for ohm in engine.lpad_values(load, loss)),
                                           *(f'{watt:.1f}' for watt in engine.lpad_dissipation(100, loss))])
        rows = [[float(cell.removesuffix(' W')) for cell in row] for row in self.rows('Resistor ratings')
                if row[0][0].isdigit()]
        self.assertEqual(len(rows), 7)
        for heat, least, size in rows:
            with self.subTest(heat=heat):
                self.assertEqual(least, 2.5 * heat)
                self.assertEqual(size, min(item for item in engine.RESISTOR_RATINGS_W if item >= least))

    def test_presets_codes_and_links(self):
        self.assertEqual({row[0].strip('`'): row[1] for row in self.rows('Presets')[2:]}, VERDICTS)
        source = SOURCE.read_text(encoding='utf-8')
        for code in ('invalid_argument', *re.findall(r"'([a-z]+_[a-z]+|conflict)'\)", ''.join(
                re.findall(r'CrossoverEngineError\(.*', source)))):
            with self.subTest(code=code):
                self.assertIn(f'`{code}`', self.text)
        self.assertNotIn('discussions', self.text.lower())


if __name__ == '__main__':
    unittest.main()
