"""The phase alignment engine: crossover physics, solver, CamillaDSP output, safety limits, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The filters are worked out
here again from their poles, the sums from complex numbers, and the emitted configuration with the digital filters of
the DSP linter. Run it with PYTHONPATH=. python3 -B tests/phase_alignment_engine.py.
"""
import ast
import cmath
import contextlib
import dataclasses
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter
from garage_audio import phase_alignment_engine as pa

MODULE = ROOT / 'garage_audio/phase_alignment_engine.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '80', 'list': [80],
               'dict': {}, 'huge': 10 ** 400}
TYPES = ('LR2', 'LR4', 'BW2', 'BW4')
# (order, level at the corner, phase of the low-pass at the corner)
CORNERS = {'LR2': (2, 0.5, -90), 'LR4': (4, 0.5, 180), 'BW2': (2, math.sqrt(0.5), -90), 'BW4': (4, math.sqrt(0.5), 180)}
PASSING = ('standard-21-corner-sub', 'plate-amp-dsp-latency-sub', 'inverted-sub-polarity-fix')
WARNING = {'far-rear-sub-over-20ms': {'PHYSICAL_DELAY_EXCEEDS_20MS_WARN'},
           'mismatched-slopes-residual-dip': {'PHASE_CANCELLATION_WARN'}}
FAILING = {'negative-delay-refused': {'NEGATIVE_DELAY_FORBIDDEN'}, 'delay-over-20ms-refused': {'DELAY_CAP_EXCEEDED'},
           'unsafe-limiter-and-playcap': {'UNSAFE_LIMITER_CEILING', 'PLAY_CAP_EXCEEDED'}}
CODES = {**{name: set() for name in PASSING}, **WARNING, **FAILING}
STATUS = {name: 'PASS' if name in PASSING else 'WARN' if name in WARNING else 'FAIL' for name in CODES}
BASE = {'main_distance_m': 2.0, 'sub_distance_m': 3.0}
C = 343.0


def evaluate(**values):
    return pa.evaluate_phase_alignment(**{**BASE, **values})


def shifted(delay_ms, **values):
    """The evaluation with the subwoofer this much later than the mains, by latency."""
    leg = 'sub' if delay_ms >= 0 else 'main'
    return evaluate(sub_distance_m=2.0, **{f'{leg}_dsp_latency_ms': abs(delay_ms), **values})


def measurement(responses):
    return responses.to_dict()


def poles(filter_type):
    """The poles of the low-pass at 1 rad/s."""
    def butterworth(order):
        return [cmath.exp(1j * math.pi * (2 * k + order + 1) / (2 * order)) for k in range(order)]
    order = int(filter_type[2])
    return butterworth(order) if filter_type.startswith('BW') else butterworth(order // 2) * 2


def from_poles(kind, filter_type, ratio):
    s, found = 1j * ratio, 1
    for pole in poles(filter_type):
        found *= (s if kind == 'highpass' else 1) / (s - pole)
    return found


def dip_by_hand(report, delay, target, polarity):
    """The deepest dip below the in-phase sum, straight from complex numbers."""
    dips = []
    for freq, main, sub in zip(report.responses.freqs_hz, report.responses.main, report.responses.sub):
        late = cmath.exp(-2j * math.pi * freq * delay / 1000)
        total = main * (late if target == 'mains' else 1) + polarity * sub * (late if target == 'sub' else 1)
        dips.append(20 * math.log10((abs(main) + abs(sub)) / abs(total)))
    return max(dips)


def read_yaml(text):
    """Just enough YAML for what the engine writes: block maps, lists of maps and lists in brackets."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.startswith('#')]

    def scalar(word):
        if word.startswith('['):
            return [scalar(part.strip()) for part in word[1:-1].split(',')]
        try:
            return json.loads(word)
        except ValueError:
            return word

    def block(indent):
        if lines[0][1].startswith('- '):
            found = []
            while lines and lines[0][0] == indent and lines[0][1].startswith('- '):
                lines[0] = indent + 2, lines[0][1][2:]
                found.append(block(indent + 2))
            return found
        found = {}
        while lines and lines[0][0] == indent and not lines[0][1].startswith('- '):
            key, _, rest = lines.pop(0)[1].partition(':')
            assert key not in found
            found[key] = scalar(rest.strip()) if rest.strip() else block(lines[0][0])
        return found

    found = block(0)
    assert not lines
    return found


def run(*argv, stdin=None):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        with mock.patch.object(sys, 'stdin', mock.Mock(buffer=io.BytesIO(stdin or b''))):
            try:
                status = pa.main(list(argv))
            except SystemExit as leaving:
                status = leaving.code
    return status, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def refused(self, name, function, *args, **kwargs):
        with self.assertRaises(pa.PhaseAlignmentError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertTrue(str(caught.exception).startswith(name), str(caught.exception))
        self.assertNotIn('\n', str(caught.exception))
        return caught.exception

    def near(self, value, wanted, tolerance):
        self.assertLessEqual(abs(value - wanted), tolerance, f'{value} is not {wanted}')

    def failed(self, report, *codes):
        """A FAIL with exactly these codes and nothing to load."""
        self.assertEqual((report.status, report.exit_code, report.ok), ('FAIL', 1, False))
        self.assertEqual({item.code for item in report.findings if item.severity == 'FAIL'}, set(codes))
        self.assertEqual((report.config, report.camilladsp_yaml, report.lint), (None, None, None))

    def loads(self, report):
        """A configuration that is safe by itself, by the linter, and as text."""
        config = report.config
        self.assertEqual((report.lint['verdict'], report.lint['violations'], report.lint['warnings']),
                         ('pass', [], []))
        self.assertTrue(pa.assert_cut_only(config=config))
        self.assertEqual(read_yaml(report.camilladsp_yaml), config)
        for step in config['pipeline'][1:]:
            self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')
        for item in config['filters'].values():
            self.assertLessEqual(item['parameters'].get('gain', 0), 0)
            if item['type'] == 'Delay':
                self.assertTrue(0 < item['parameters']['delay'] <= 20)
                self.assertEqual((item['parameters']['unit'], item['parameters']['subsample']), ('ms', True))
            if item['type'] == 'Limiter':
                self.assertTrue(-12 <= item['parameters']['clip_limit'] <= -0.1)
        return config


# ---- physics -------------------------------------------------------------------------------------
class TransferTests(Case):
    def test_lr2_needs_the_flip_for_a_flat_sum(self):
        for freq in pa.band_frequencies(80):
            high, low = (pa.crossover_transfer(kind, 'LR2', freq, 80) for kind in ('highpass', 'lowpass'))
            self.near(abs(high - low), 1, 1e-12)
        self.near(abs(pa.crossover_transfer('highpass', 'LR2', 80, 80)
                      + pa.crossover_transfer('lowpass', 'LR2', 80, 80)), 0, 1e-12)

    def test_lr4_is_flat_without_a_flip(self):
        for freq in pa.band_frequencies(80):
            self.near(abs(pa.crossover_transfer('highpass', 'LR4', freq, 80)
                          + pa.crossover_transfer('lowpass', 'LR4', freq, 80)), 1, 1e-12)

    def test_butterworth_sums_to_3_db(self):
        for name, sign in (('BW2', -1), ('BW4', 1)):
            total = (pa.crossover_transfer('highpass', name, 80, 80)
                     + sign * pa.crossover_transfer('lowpass', name, 80, 80))
            self.near(20 * math.log10(abs(total)), 3.0103, 1e-4)

    def test_only_the_ratio_counts(self):
        self.assertAlmostEqual(pa.crossover_transfer('lowpass', 'LR4', 40, 80),
                               pa.crossover_transfer('lowpass', 'LR4', 100, 200), places=14)

    def test_unknown_names(self):
        self.refused('kind', pa.crossover_transfer, 'bandpass', 'LR4', 80, 80)
        for name in ('LR3', 'lr4', '', None, 4, ['LR4']):
            self.refused('filter_type', pa.crossover_transfer, 'lowpass', name, 80, 80)


def _add_transfer_tests():
    for name, (order, level, phase) in CORNERS.items():
        def corner_level(self, name=name, level=level):
            for kind in ('highpass', 'lowpass'):
                self.near(abs(pa.crossover_transfer(kind, name, 80, 80)), level, 1e-12)

        def corner_phase(self, name=name, phase=phase):
            low, high = (math.degrees(cmath.phase(pa.crossover_transfer(kind, name, 80, 80)))
                         for kind in ('lowpass', 'highpass'))
            self.near(abs(pa.wrap_deg(low - phase)), 0, 1e-9)
            self.near(abs(pa.wrap_deg(high + phase)), 0, 1e-9)

        def slope(self, name=name, order=order):
            for kind, far, further in (('lowpass', 8000, 16000), ('highpass', 0.8, 0.4)):
                fall = abs(pa.crossover_transfer(kind, name, far, 80)) / abs(
                    pa.crossover_transfer(kind, name, further, 80))
                self.near(20 * math.log10(fall), order * 6.0206, 0.01)

        def between_legs(self, name=name, order=order):
            for freq in (10, 40, 80, 133, 900):
                ratio = (pa.crossover_transfer('highpass', name, freq, 80)
                         / pa.crossover_transfer('lowpass', name, freq, 80))
                self.near(abs(pa.wrap_deg(math.degrees(cmath.phase(ratio)) - (180 if order == 2 else 0))), 0, 1e-9)

        for label, function in (('corner_level', corner_level), ('corner_phase', corner_phase), ('slope', slope),
                                ('phase_between_the_legs', between_legs)):
            setattr(TransferTests, f'test_{name.lower()}_{label}', function)
        for kind in ('highpass', 'lowpass'):
            for ratio in (0.25, 0.5, 0.9, 1.0, 1.7, 3.0):
                def against_poles(self, name=name, kind=kind, ratio=ratio):
                    self.near(abs(pa.crossover_transfer(kind, name, 80 * ratio, 80) - from_poles(kind, name, ratio)),
                              0, 1e-12)
                setattr(TransferTests, f"test_{name.lower()}_{kind}_poles_at_{str(ratio).replace('.', '_')}",
                        against_poles)


_add_transfer_tests()


class PropagationTests(Case):
    def test_half_a_wave_is_opposed(self):
        self.near(abs(pa.propagation_response(100, C / 200) + 1), 0, 1e-12)

    def test_a_quarter_wave_is_90_degrees_late(self):
        self.near(math.degrees(cmath.phase(pa.propagation_response(85.75, 1))), -90, 1e-9)

    def test_only_phase(self):
        for freq in (1, 80, 5000):
            self.near(abs(pa.propagation_response(freq, 3.3, 7)), 1, 1e-12)

    def test_latency_is_distance(self):
        self.near(abs(pa.propagation_response(80, 3.43) - pa.propagation_response(80, 0, 10)), 0, 1e-12)

    def test_speed_of_sound(self):
        self.assertGreater(pa.arrival_ms(3, 0, 331), pa.arrival_ms(3, 0, 343))
        self.near(pa.arrival_ms(3.43, 2.5), 12.5, 1e-12)

    def test_wrap(self):
        for angle, wanted in ((0, 0), (190, -170), (-190, 170), (360, 0), (540, -180), (-180, -180), (179, 179)):
            self.near(pa.wrap_deg(angle), wanted, 1e-12)

    def test_band(self):
        band = pa.band_frequencies(80)
        self.assertEqual((len(band), band[0], band[48], band[-1]), (97, 40, 80, 160))
        steps = [high / low for low, high in zip(band, band[1:])]
        self.near(max(steps), min(steps), 1e-12)

    def test_band_points(self):
        self.assertEqual(len(pa.band_frequencies(80, 3)), 3)
        for points in (0, 2, 96, 1003, 97.0, True, None):
            self.refused('points', pa.band_frequencies, 80, points)


class SynthesisTests(Case):
    def test_default_is_lr4_at_80(self):
        self.assertEqual(pa.synthesize_crossover_responses(), pa.synthesize_crossover_responses(80, 'LR4'))

    def test_family_and_order(self):
        for name in TYPES:
            self.assertEqual(pa.synthesize_crossover_responses(80, name[:2], int(name[2])),
                             pa.synthesize_crossover_responses(80, name))

    def test_order_that_does_not_fit(self):
        self.refused('slope_order', pa.synthesize_crossover_responses, 80, 'LR4', 2)
        for order in (1, 3, 8, True, 4.0, '4'):
            self.refused('slope_order', pa.synthesize_crossover_responses, 80, 'LR', order)

    def test_different_legs(self):
        legs = pa.synthesize_crossover_responses(main_filter_type='BW2', sub_filter_type='LR4')
        self.near(abs(legs.main[48]), math.sqrt(0.5), 1e-12)
        self.near(abs(legs.sub[48]), 0.5, 1e-12)

    def test_polarity_only_changes_the_sign(self):
        plain, flipped = (pa.synthesize_crossover_responses(sub_distance_m=1, sub_polarity=sign) for sign in (1, -1))
        self.assertEqual(plain.main, flipped.main)
        for one, other in zip(plain.sub, flipped.sub):
            self.near(abs(one + other), 0, 1e-15)

    def test_paths(self):
        near, far = (pa.synthesize_crossover_responses(main_distance_m=distance) for distance in (0, 2))
        for freq, one, other in zip(near.freqs_hz, near.main, far.main):
            self.near(abs(one * pa.propagation_response(freq, 2) - other), 0, 1e-12)

    def test_woofer_lowpass_is_late_in_the_bass(self):
        plain, woofer = (pa.synthesize_crossover_responses(main_lowpass_hz=corner) for corner in (None, 800))
        self.near(math.degrees(cmath.phase(woofer.main[48] / plain.main[48])), -2 * math.degrees(
            math.atan2(math.sqrt(2) * 0.1, 1 - 0.01)), 1e-9)

    def test_own_frequencies(self):
        self.assertEqual(pa.synthesize_crossover_responses(freqs_hz=[10, 20]).freqs_hz, (10, 20))

    def test_refused(self):
        for name, value in (('sub_polarity', 0), ('sub_polarity', True), ('sub_polarity', NAN), ('crossover_hz', 5),
                            ('main_filter_type', 'LR8'), ('freqs_hz', [0, 1])):
            self.refused(name, pa.synthesize_crossover_responses, **{name: value})
        self.refused('distance_m', pa.synthesize_crossover_responses, sub_distance_m=-1)


# ---- solver --------------------------------------------------------------------------------------
class MetricTests(Case):
    def test_aligned_lr_is_flat_against_every_reference(self):
        found = shifted(0).baseline
        self.near(found.max_dip_db, 0, 1e-9)
        self.near(found.max_dip_below_flat_db, 0, 1e-9)
        self.assertEqual(found.max_dip_below_incoherent_db, 0)
        self.near(found.sum_at_xo_db, 0, 1e-9)
        self.near(found.incoherent_at_xo_db, -3.0103, 1e-4)

    def test_a_flipped_lr4_cancels_completely(self):
        found = shifted(0, sub_polarity=-1).baseline
        self.assertEqual((found.max_dip_db, found.max_dip_freq_hz), (pa.MAX_DIP_DB, 80))
        self.near(abs(found.phase_error_at_xo_deg), 180, 1e-9)

    def test_equal_levels_90_degrees_apart_are_3_db(self):
        self.near(shifted(3.125).baseline.phase_error_at_xo_deg, -90, 1e-9)
        ones = [1.0] * 97
        found = pa.solve_alignment(pa.CrossoverResponses(pa.band_frequencies(80), tuple(ones), (1j,) * 97), ('mains',),
                                   0.0).metrics
        self.near(found.max_dip_db, 3.0103, 1e-4)
        self.near(found.max_dip_below_incoherent_db, 0, 1e-9)

    def test_dips_against_complex_sums(self):
        for name in CODES:
            report = pa.evaluate_phase_alignment(name)
            found = report.solution
            self.near(report.baseline.max_dip_db, dip_by_hand(report, 0, 'none', 1), 1e-9)
            self.near(found.metrics.max_dip_db,
                      dip_by_hand(report, found.delay_ms, found.delay_target, found.polarity), 1e-9)

    def test_a_magnitude_hole_is_no_phase_dip(self):
        report = shifted(0, main_trim_db=-6, sub_trim_db=-6)
        self.near(report.baseline.max_dip_db, 0, 1e-9)
        self.near(report.baseline.max_dip_below_flat_db, 6, 1e-9)

    def test_curve(self):
        for item in shifted(5).to_dict()['curve']:
            self.assertLessEqual(item['baseline_db'], item['in_phase_db'] + 1e-5)
            self.assertLessEqual(item['incoherent_db'], item['in_phase_db'] + 1e-5)
            self.near(item['aligned_db'], 0, 1e-4)


class SolverTests(Case):
    def test_nothing_to_do(self):
        found = shifted(0).solution
        self.assertEqual((found.delay_target, found.delay_ms, found.polarity), ('none', 0, 1))

    def test_an_inaudible_offset_is_left_alone(self):
        found = shifted(0.1).solution
        self.assertEqual((found.delay_target, found.delay_ms), ('none', 0))
        self.assertLess(found.metrics.max_dip_db, 0.05)

    def test_the_smallest_delay_of_equals(self):
        """Legs that repeat every 5 ms: 3, 8, 13 and 18 ms are the same."""
        band = pa.band_frequencies(80)
        legs = pa.CrossoverResponses(band, (1.0,) * 97, tuple(cmath.exp(-1.2j * math.pi) for _ in band))
        report = pa.solve_alignment(legs, ('mains',))
        self.assertLess(report.delay_ms, 10)

    def test_only_the_early_leg(self):
        for delay in (0.5, 3, 7, 12, 19, 40):
            self.assertIn(shifted(delay).solution.delay_target, ('mains', 'none'))
            self.assertIn(shifted(-delay).solution.delay_target, ('sub', 'none'))

    def test_never_worse_than_doing_nothing(self):
        for delay in range(-40, 41, 4):
            for main in TYPES:
                report = shifted(delay, main_filter_type=main)
                before, after = (item.max_dip_db + item.rms_deviation_db
                                 for item in (report.baseline, report.solution.metrics))
                self.assertLessEqual(after, before + pa.EQUIVALENT_DB + 1e-9)
                self.assertTrue(0 <= report.solution.delay_ms <= 20)

    def test_against_a_brute_force_search(self):
        for main, sub, delay in (('BW2', 'LR4', 2), ('LR4', 'BW2', 0.5), ('BW4', 'LR2', 6), ('LR2', 'BW4', -3)):
            report = shifted(delay, main_filter_type=main, sub_filter_type=sub)
            band, side = pa._Band(report.responses), 1 if delay > 0 else -1
            best = min(band.cost(side * step / 50, sign) for step in range(1001) for sign in (1, -1))
            found = report.solution.metrics
            self.assertLessEqual(found.max_dip_db + found.rms_deviation_db, best + pa.EQUIVALENT_DB + 1e-9)

    def test_a_free_solver_fixes_mismatched_slopes(self):
        """Why the preset for them has a fixed delay: with a free one hardly a dip is left."""
        for delay in (-9, -5, -1, 0, 1, 5, 9):
            for main, sub in (('BW2', 'LR4'), ('LR4', 'BW2')):
                self.assertLess(shifted(delay, main_filter_type=main, sub_filter_type=sub).solution.metrics.max_dip_db,
                                2)

    def test_equal_arrivals_try_both_legs(self):
        self.assertEqual(shifted(0, main_filter_type='BW2').solution.delay_target, 'mains')
        self.assertEqual(shifted(0, sub_filter_type='BW2').solution.delay_target, 'sub')

    def test_fixed_delay(self):
        legs = pa.synthesize_crossover_responses(sub_dsp_latency_ms=5, sub_polarity=-1)
        found = pa.solve_alignment(legs, ('mains',), 5)
        self.assertEqual((found.delay_target, found.delay_ms, found.polarity), ('mains', 5, -1))
        self.near(found.metrics.max_dip_db, 0, 1e-9)

    def test_refused(self):
        legs = pa.synthesize_crossover_responses()
        self.refused('responses', pa.solve_alignment, {})
        for targets in ((), 'mains', ('tweeter',), (1,)):
            self.refused('delay_targets', pa.solve_alignment, legs, targets)
        for delay in (-0.001, 20.001, NAN, True):
            self.refused('fixed_delay_ms', pa.solve_alignment, legs, ('sub',), delay)
        self.refused('responses', pa.solve_alignment, pa.CrossoverResponses((1, 2, 3), (0, 0, 0), (0, 0, 0)))

    def test_requested_delay_is_kept(self):
        report = shifted(4, requested_delay_ms=3)
        self.assertEqual((report.solution.delay_ms, report.solution.delay_target), (3, 'mains'))
        self.near(report.free_solution.delay_ms, 4, 0.05)

    def test_requested_zero_is_none(self):
        report = shifted(4, requested_delay_ms=0)
        self.assertEqual((report.solution.delay_ms, report.solution.delay_target), (0, 'none'))
        self.assertFalse(any(item['type'] == 'Delay' for item in report.config['filters'].values()))

    def test_requested_limits_are_allowed(self):
        for delay in (0, 0.001, 20, 20.0):
            self.assertNotEqual(shifted(4, requested_delay_ms=delay).status, 'FAIL')

    def test_no_free_solution_without_a_request(self):
        self.assertIsNone(shifted(4).free_solution)


def _add_solver_tests():
    for crossover in (50, 80, 120):
        for name in TYPES:
            for delay in (-15.3, -4.082, 1.77, 4.082, 9.37, 19.9):
                def recovers(self, crossover=crossover, name=name, delay=delay):
                    report = shifted(delay, crossover_hz=crossover, main_filter_type=name, sub_filter_type=name)
                    found = report.solution
                    self.near(found.delay_ms, abs(delay), 0.05)
                    self.assertEqual(found.delay_target, 'mains' if delay > 0 else 'sub')
                    self.assertEqual(found.polarity, -1 if name.endswith('2') else 1)
                    self.assertLess(found.metrics.max_dip_db, 0.01)
                    self.near(found.metrics.phase_error_at_xo_deg, 0, 0.1)
                    self.assertEqual(report.status, 'PASS')
                    self.loads(report)
                label = f"{name.lower()}_{crossover}_hz_{str(delay).replace('-', 'minus_').replace('.', '_')}_ms"
                setattr(SolverTests, f'test_recovers_{label}', recovers)
        for name in TYPES:
            def flip(self, crossover=crossover, name=name):
                """Wired the wrong way round for its slope: more than 10 dB come back, from the flip alone."""
                wrong = 1 if name.endswith('2') else -1
                report = shifted(0.5, crossover_hz=crossover, main_filter_type=name, sub_filter_type=name,
                                 sub_polarity=wrong)
                self.assertEqual(report.solution.polarity, -1)
                self.assertGreater(report.dip_improvement_db, 10)
                self.near(report.solution.delay_ms, 0.5, 0.05)
                self.assertIn('sub_polarity_invert', report.config['filters'])
            setattr(SolverTests, f'test_flip_recovers_{name.lower()}_{crossover}_hz', flip)


_add_solver_tests()


# ---- measurement ---------------------------------------------------------------------------------
THIRDS = (25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200)
FINE = tuple(20 * 2 ** (index / 24) for index in range(120))


class MeasurementTests(Case):
    def points(self, freqs=FINE, **values):
        return measurement(pa.synthesize_crossover_responses(freqs_hz=freqs, **values))

    def test_same_as_synthesized(self):
        values = {'main_distance_m': 2, 'sub_distance_m': 3.7, 'sub_dsp_latency_ms': 1}
        direct, measured = evaluate(**values), pa.evaluate_phase_alignment(**self.points(**values))
        self.near(measured.solution.delay_ms, direct.solution.delay_ms, 0.03)
        self.near(measured.baseline.max_dip_db, direct.baseline.max_dip_db, 0.1)
        self.assertEqual(measured.solution.delay_target, 'mains')
        self.assertEqual(measured.status, 'PASS')
        self.loads(measured)

    def test_exact_on_the_grid(self):
        legs = pa.synthesize_crossover_responses(sub_distance_m=2)
        found = pa.measured_responses(80, **measurement(legs))
        for one, other in zip((*legs.main, *legs.sub), (*found.main, *found.sub)):
            self.near(abs(one - other), 0, 1e-9)

    def test_arrival_is_not_known(self):
        report = pa.evaluate_phase_alignment(**self.points())
        self.assertIsNone(report.arrival_delta_ms)
        self.assertIsNone(report.to_dict()['arrival_delta_ms'])
        self.assertEqual(report.to_dict()['source'], 'measured')

    def test_distances_restrict_the_leg(self):
        points = self.points(sub_distance_m=1.4)
        report = pa.evaluate_phase_alignment(**points, main_distance_m=3, sub_distance_m=2)
        self.assertIn(report.solution.delay_target, ('sub', 'none'))
        self.assertLess(report.arrival_delta_ms, 0)

    def test_one_distance_is_not_enough(self):
        error = self.refused('sub_distance_m', pa.evaluate_phase_alignment, **self.points(), main_distance_m=3)
        self.assertEqual(error.code, 'missing_field')

    def test_long_common_delay_does_not_matter(self):
        near, far = (pa.evaluate_phase_alignment(**self.points(main_distance_m=start, sub_distance_m=start + 1.4))
                     for start in (0, 40))
        self.near(near.solution.delay_ms, far.solution.delay_ms, 0.01)

    def test_unwrapped_phase_is_the_same(self):
        points = self.points(sub_distance_m=2)
        turned = {**points, 'sub_phase_deg': [value + 360 * (index % 3)
                                              for index, value in enumerate(points['sub_phase_deg'])]}
        self.near(pa.evaluate_phase_alignment(**points).solution.delay_ms,
                  pa.evaluate_phase_alignment(**turned).solution.delay_ms, 1e-6)

    def test_level_of_the_microphone_does_not_matter(self):
        points = self.points(sub_distance_m=2)
        louder = {**points, **{name: [value + 75 for value in points[name]] for name in ('main_mag_db', 'sub_mag_db')}}
        one, other = (pa.evaluate_phase_alignment(**item) for item in (points, louder))
        self.assertEqual(one.solution.delay_ms, other.solution.delay_ms)
        self.near(one.baseline.max_dip_db, other.baseline.max_dip_db, 1e-9)

    def test_trims_come_on_top(self):
        plain, less = (pa.evaluate_phase_alignment(**self.points(), sub_trim_db=trim) for trim in (0, -6))
        self.near(abs(plain.responses.sub[48]) / abs(less.responses.sub[48]), 10 ** 0.3, 1e-9)

    def test_coarse_points_that_turn_far_are_warned_about(self):
        report = pa.evaluate_phase_alignment(**self.points(THIRDS, sub_distance_m=4))
        self.assertIn('PHASE_RESOLUTION_WARN', report.codes)
        self.assertNotIn('PHASE_RESOLUTION_WARN', pa.evaluate_phase_alignment(**self.points(sub_distance_m=4)).codes)

    def test_polarity_is_in_the_measurement(self):
        self.refused('sub_polarity', pa.evaluate_phase_alignment, **self.points(), sub_polarity=-1)
        self.assertEqual(pa.evaluate_phase_alignment(**self.points(sub_polarity=-1)).solution.polarity, -1)

    def test_has_to_cover_the_band(self):
        for freqs in (FINE[30:], [freq for freq in FINE if freq < 150]):
            self.refused('freqs_hz: must cover', pa.evaluate_phase_alignment, **self.points(freqs))

    def test_gaps(self):
        self.refused('freqs_hz: needs points', pa.evaluate_phase_alignment, **self.points([30, 80, 200]))

    def test_gaps_outside_the_band_do_not_matter(self):
        self.assertTrue(pa.evaluate_phase_alignment(**self.points([1, *FINE, 20000])).ok)

    def test_order_of_frequencies(self):
        points = self.points()
        for freqs in (points['freqs_hz'][::-1], [40] * len(FINE)):
            self.refused('freqs_hz: must rise', pa.evaluate_phase_alignment, **{**points, 'freqs_hz': freqs})

    def test_frequencies_are_positive(self):
        for first in (0, -20):
            points = self.points()
            points['freqs_hz'][0] = first
            self.refused('freqs_hz[0]', pa.evaluate_phase_alignment, **points)


def _add_measurement_tests():
    for name in pa.POINT_LIMITS:
        def missing(self, name=name):
            points = self.points()
            del points[name]
            self.assertEqual(self.refused(name, pa.evaluate_phase_alignment, **points).code, 'missing_field')

        def shorter(self, name=name):
            points = self.points()
            points[name] = points[name][:-1]
            self.refused('main_mag_db' if name == 'freqs_hz' else name, pa.evaluate_phase_alignment, **points)

        def no_list(self, name=name):
            for value in ('12', 5, {}, [], [40], [40] * (pa.MAX_POINTS + 1)):
                self.refused(name, pa.evaluate_phase_alignment, **{**self.points(), name: value})

        for label, function in (('missing', missing), ('shorter', shorter), ('no_list', no_list)):
            setattr(MeasurementTests, f'test_{name}_{label}', function)
        for label, value in NOT_NUMBERS.items():
            def not_a_number(self, name=name, value=value):
                points = self.points()
                points[name][7] = value
                self.refused(f'{name}[7]', pa.evaluate_phase_alignment, **points)
            setattr(MeasurementTests, f'test_{name}_with_{label}', not_a_number)
    for name in TYPES:
        for delay in (-6.0, 3.3, 11.0):
            def solved(self, name=name, delay=delay):
                leg = 'sub' if delay > 0 else 'main'
                report = pa.evaluate_phase_alignment(main_filter_type=name, sub_filter_type=name, **self.points(
                    filter_type=name, **{f'{leg}_dsp_latency_ms': abs(delay)}))
                self.near(report.solution.delay_ms, abs(delay), 0.05)
                self.assertEqual(report.solution.delay_target, 'mains' if delay > 0 else 'sub')
                self.loads(report)
            label = str(delay).replace('-', 'minus_').replace('.', '_')
            setattr(MeasurementTests, f'test_{name.lower()}_{label}_ms', solved)


_add_measurement_tests()


# ---- CamillaDSP ----------------------------------------------------------------------------------
class ConfigTests(Case):
    def test_outputs(self):
        config = self.loads(evaluate())
        self.assertEqual([step.get('channels') for step in config['pipeline']], [None, [0, 1], [2]])
        self.assertEqual(config['devices']['playback']['channels'], 3)

    def test_biamp_outputs(self):
        config = self.loads(evaluate(topology='biamp_21'))
        self.assertEqual([step.get('channels') for step in config['pipeline']], [None, [0, 1], [2, 3], [4]])
        self.assertIn('tweeter_highpass', config['pipeline'][2]['names'])
        self.assertNotIn('tweeter_highpass', config['pipeline'][1]['names'])
        self.assertGreaterEqual(config['filters']['tweeter_highpass']['parameters']['freq'], 800)

    def test_biamp_delay_is_on_all_mains(self):
        config = shifted(5, topology='biamp_21').config
        self.assertEqual(['main_delay' in step['names'] for step in config['pipeline'][1:]], [True, True, False])

    def test_biamp_counts_the_woofer_lowpass(self):
        plain, biamp = shifted(5), shifted(5, topology='biamp_21', tweeter_hpf_hz=800)
        self.assertLess(biamp.solution.delay_ms, plain.solution.delay_ms - 0.4)

    def test_delay_is_on_the_early_leg(self):
        for delay, where in ((5, [True, False]), (-5, [False, True])):
            config = shifted(delay).config
            kinds = [any(config['filters'][name]['type'] == 'Delay' for name in step['names'])
                     for step in config['pipeline'][1:]]
            self.assertEqual(kinds, where)

    def test_the_report_and_the_configuration_have_the_same_delay(self):
        report = shifted(4.0816)
        self.assertEqual(report.config['filters']['main_delay']['parameters']['delay'], report.solution.delay_ms)
        self.assertEqual(report.to_dict()['recommended_delay_ms'], report.solution.delay_ms)

    def test_polarity_is_a_filter_without_gain(self):
        report = shifted(0, sub_polarity=-1)
        self.assertEqual(report.config['filters']['sub_polarity_invert'],
                         {'type': 'Gain', 'parameters': {'gain': 0.0, 'inverted': True, 'scale': 'dB'}})
        self.assertIn('sub_polarity_invert', report.config['pipeline'][2]['names'])
        self.assertNotIn('sub_polarity_invert', report.config['pipeline'][1]['names'])
        self.assertNotIn('sub_polarity_invert', shifted(0).config['filters'])

    def test_peq_and_trims(self):
        peq = [{'freq_hz': 45, 'gain_db': -6, 'q': 4}, {'freq_hz': 90, 'gain_db': -2.5, 'q': 1}]
        report = evaluate(sub_peq=peq, main_peq=peq[:1], sub_trim_db=-4, main_trim_db=-1.5)
        config = self.loads(report)
        self.assertEqual(config['filters']['sub_trim']['parameters']['gain'], -4)
        self.assertEqual(config['filters']['main_trim']['parameters']['gain'], -1.5)
        self.assertEqual(config['filters']['sub_peq_2']['parameters'],
                         {'type': 'Peaking', 'freq': 90, 'gain': -2.5, 'q': 1})

    def test_peq_is_in_the_responses(self):
        plain, cut = evaluate(), evaluate(sub_peq=[{'freq_hz': 80, 'gain_db': -6, 'q': 2}])
        self.near(abs(cut.responses.sub[48] / plain.responses.sub[48]), 10 ** -0.3, 1e-12)
        self.assertNotAlmostEqual(cmath.phase(cut.responses.sub[60]), cmath.phase(plain.responses.sub[60]), places=3)

    def test_the_digital_filters_do_what_was_calculated(self):
        """The emitted filters sum to the predicted level, with the acoustic paths added by hand."""
        for values in ({'sub_distance_m': 3.4}, {'main_filter_type': 'LR2', 'sub_filter_type': 'LR2'},
                       {'main_filter_type': 'BW2'}, {'topology': 'biamp_21', 'sub_distance_m': 4.2},
                       {'sub_peq': [{'freq_hz': 60, 'gain_db': -5, 'q': 3}], 'sub_trim_db': -2},
                       {'main_distance_m': 5}):
            report = evaluate(**values)
            wanted = report.solution.metrics.sum_db
            points = report.responses.freqs_hz[::12]
            channels = dsp_linter.analyze_chain_response(report.config, frequencies_hz=list(points))['channels']
            main, sub = channels[0], channels[-1]
            for index, freq in enumerate(points):
                total = 0
                for channel, way in ((main, report.main_arrival_ms), (sub, report.sub_arrival_ms)):
                    level = 10 ** ((channel['magnitude_db'][index] + 3) / 20)
                    # channel 0 gets one input and the subwoofer both, which are the same signal in the bass
                    total += cmath.rect(level, math.radians(channel['phase_deg'][index])
                                        - 2 * math.pi * freq * way / 1000)
                self.near(20 * math.log10(abs(total)), wanted[12 * index], 0.02)

    def test_sample_rates(self):
        for rate in pa.SAMPLE_RATES_HZ:
            report = evaluate(sample_rate_hz=rate)
            self.assertEqual(self.loads(report)['devices']['samplerate'], rate)

    def test_every_type_and_topology_passes_the_linter(self):
        for main in TYPES:
            for sub in TYPES:
                for topology in pa.TOPOLOGIES:
                    self.loads(shifted(6, main_filter_type=main, sub_filter_type=sub, topology=topology))

    def test_no_exponents_in_the_text(self):
        report = shifted(4, requested_delay_ms=0.00001, sub_trim_db=-0.00001)
        self.assertNotRegex(report.camilladsp_yaml, r'\d[eE][-+]?\d')
        self.loads(report)

    def test_comments_cannot_add_lines(self):
        text = pa.render_camilladsp_yaml(evaluate().config, ['one\ntwo: 3'])
        self.assertEqual(text.splitlines()[0], '# one two: 3')

    def test_build_refuses_unsafe_delays(self):
        setup = pa.AlignmentSetup(**BASE)
        for delay in (-1, 20.001, NAN, True):
            self.refused('delay_ms', pa.build_camilladsp_config, setup, 'mains', delay)
        self.refused('delay_target', pa.build_camilladsp_config, setup, 'mains', 0)
        self.refused('delay_target', pa.build_camilladsp_config, setup, 'none', 1)
        self.refused('delay_target', pa.build_camilladsp_config, setup, 'left', 1)
        self.refused('polarity', pa.build_camilladsp_config, setup, 'none', 0, 0)
        self.refused('setup', pa.build_camilladsp_config, {})

    def test_build_refuses_unsafe_setups(self):
        for values, code in (({'limiter_dbfs': 0}, 'UNSAFE_LIMITER_CEILING'),
                             ({'sub_trim_db': 1}, 'POSITIVE_BOOST_FORBIDDEN'),
                             ({'topology': 'biamp_21', 'tweeter_hpf_hz': 500}, 'UNPROTECTED_TWEETER_HPF')):
            error = self.refused('setup', pa.build_camilladsp_config, pa.AlignmentSetup(**BASE, **values))
            self.assertEqual(error.code, code)

    def test_a_failed_lint_is_a_failure(self):
        real = pa.lint_config

        def broken(setup, config):
            return {**real(setup, config), 'verdict': 'fail', 'violations': ['made up']}
        with mock.patch.object(pa, 'lint_config', broken):
            report = evaluate()
        self.assertEqual((report.status, report.codes, report.config), ('FAIL', ('DSP_LINT_FAILED',), None))
        self.assertIsNone(report.camilladsp_yaml)


class CutOnlyTests(Case):
    def config(self):
        return evaluate(sub_peq=[{'freq_hz': 45, 'gain_db': -6, 'q': 4}]).config

    def boosted(self, config, code='POSITIVE_BOOST_FORBIDDEN'):
        with self.assertRaises(pa.PhaseAlignmentError) as caught:
            pa.assert_cut_only(config=config)
        self.assertEqual(caught.exception.code, code)
        with self.assertRaises(pa.PhaseAlignmentError):
            pa.render_camilladsp_yaml(config)

    def test_good(self):
        self.assertTrue(pa.assert_cut_only())
        self.assertTrue(pa.assert_cut_only([0, -0.0, -12.5], self.config()))
        self.assertTrue(pa.assert_cut_only(-3))

    def test_gains(self):
        for gains in (0.001, [0, 3], (-3, 0.1)):
            self.assertEqual(self.refused('gains_db', pa.assert_cut_only, gains).code, 'POSITIVE_BOOST_FORBIDDEN')

    def test_gains_that_are_no_numbers(self):
        for value in NOT_NUMBERS.values():
            self.refused('gains_db', pa.assert_cut_only, [value])

    def test_gain_filter(self):
        config = self.config()
        config['filters']['sub_trim']['parameters']['gain'] = 0.5
        self.boosted(config)

    def test_peaking_filter(self):
        config = self.config()
        config['filters']['sub_peq_1']['parameters']['gain'] = 3
        self.boosted(config)

    def test_linear_scale(self):
        config = self.config()
        config['filters']['headroom']['parameters']['scale'] = 'linear'
        self.boosted(config)

    def test_mixer_gain(self):
        config = self.config()
        config['mixers']['route']['mapping'][0]['sources'][0]['gain'] = 1
        self.boosted(config)

    def test_mixer_sum(self):
        config = self.config()
        for source in config['mixers']['route']['mapping'][2]['sources']:
            source['gain'] = 0
        self.boosted(config)

    def test_limiter_ceiling(self):
        for ceiling in (0, -0.09, 3, -12.01, NAN, True, None):
            config = self.config()
            config['filters']['final_limiter']['parameters']['clip_limit'] = ceiling
            self.boosted(config, 'UNSAFE_LIMITER_CEILING')

    def test_limiter_has_to_be_last(self):
        config = self.config()
        config['pipeline'][1]['names'].reverse()
        self.boosted(config, 'UNSAFE_LIMITER_CEILING')

    def test_limiter_has_to_be_there(self):
        config = self.config()
        config['pipeline'][2]['names'].pop()
        self.boosted(config, 'UNSAFE_LIMITER_CEILING')

    def test_delay(self):
        for delay, code in ((-0.001, 'NEGATIVE_DELAY_FORBIDDEN'), (20.001, 'DELAY_CAP_EXCEEDED'),
                            *((value, 'invalid_argument') for value in NOT_NUMBERS.values())):
            config = self.config()
            config['filters']['main_delay']['parameters']['delay'] = delay
            self.boosted(config, code)
        for unit in ('samples', 'mm', None):
            config = self.config()
            config['filters']['main_delay']['parameters']['unit'] = unit
            self.boosted(config, 'invalid_argument')
        for delay in (0, 20):
            config = self.config()
            config['filters']['main_delay']['parameters']['delay'] = delay
            self.assertTrue(pa.assert_cut_only(config=config))

    def test_unknown_pipeline_steps(self):
        config = self.config()
        config['pipeline'].append({'type': 'Processor', 'name': 'compressor'})
        self.boosted(config, 'invalid_argument')

    def test_unknown_filters(self):
        for item in ({'type': 'Volume', 'parameters': {}}, {'type': 'Conv', 'parameters': {}},
                     {'type': 'Biquad', 'parameters': {'type': 'Highshelf', 'gain': -1}}):
            config = self.config()
            config['filters']['extra'] = item
            self.refused('filter extra', pa.assert_cut_only, config=config)

    def test_other_shapes(self):
        for config in ({}, [], 'x', 5, {'filters': {}}, {'filters': [], 'pipeline': []}):
            self.refused('config', pa.assert_cut_only, config=config)


# ---- safety limits -------------------------------------------------------------------------------
SAFE = {'requested_delay_ms': (0, 0.5, 20), 'limiter_dbfs': (-12, -6, -0.1), 'main_trim_db': (0, -60),
        'sub_trim_db': (0, -3), 'headroom_db': (0, -12), 'sweep_dbfs': (-12, -40), 'identify_dbfs': (-20, -60),
        'play_cap_minutes': (1, 240)}
UNSAFE = {
    'requested_delay_ms': {'NEGATIVE_DELAY_FORBIDDEN': (-1e-9, -0.01, -2.5, -500),
                           'DELAY_CAP_EXCEEDED': (20.0000001, 20.01, 25, 5000)},
    'limiter_dbfs': {'UNSAFE_LIMITER_CEILING': (-0.099, 0, 3, -12.001, -40)},
    'main_trim_db': {'POSITIVE_BOOST_FORBIDDEN': (1e-6, 3)}, 'sub_trim_db': {'POSITIVE_BOOST_FORBIDDEN': (1e-6, 12)},
    'headroom_db': {'POSITIVE_BOOST_FORBIDDEN': (0.1, 6)},
    'sweep_dbfs': {'UNSAFE_MEASUREMENT_LEVEL': (-11.99, 0, 6)},
    'identify_dbfs': {'UNSAFE_MEASUREMENT_LEVEL': (-19.99, -12, 0)},
    'play_cap_minutes': {'PLAY_CAP_EXCEEDED': (240.01, 300, 1440)}}


class SafetyTests(Case):
    def test_peq_boost(self):
        for name in ('main_peq', 'sub_peq'):
            report = evaluate(**{name: [{'freq_hz': 50, 'gain_db': 0.5, 'q': 1}]})
            self.failed(report, 'POSITIVE_BOOST_FORBIDDEN')
            self.assertIn(f'{name}[0]', report.findings[0].message)

    def test_a_boost_is_not_counted_as_helpful(self):
        plain, boosted = evaluate(), evaluate(sub_trim_db=6, sub_peq=[{'freq_hz': 80, 'gain_db': 9, 'q': 1}])
        for one, other in zip(plain.responses.sub, boosted.responses.sub):
            self.near(abs(one - other), 0, 1e-12)

    def test_tweeter_limit_is_only_for_biamp(self):
        self.assertTrue(evaluate(tweeter_hpf_hz=100).ok)

    def test_tweeter_at_the_floor(self):
        self.assertEqual(evaluate(topology='biamp_21', tweeter_hpf_hz=800).status, 'PASS')

    def test_tweeter_below_the_floor(self):
        for corner in (799.99, 500, 80, 0, -5):
            self.failed(evaluate(topology='biamp_21', tweeter_hpf_hz=corner), 'UNPROTECTED_TWEETER_HPF')

    def test_everything_at_once(self):
        report = evaluate(topology='biamp_21', tweeter_hpf_hz=300, limiter_dbfs=0, sub_trim_db=3, sweep_dbfs=-6,
                          identify_dbfs=-6, play_cap_minutes=500, requested_delay_ms=-1)
        self.failed(report, 'NEGATIVE_DELAY_FORBIDDEN', 'UNSAFE_LIMITER_CEILING', 'POSITIVE_BOOST_FORBIDDEN',
                    'UNSAFE_MEASUREMENT_LEVEL', 'UNPROTECTED_TWEETER_HPF', 'PLAY_CAP_EXCEEDED')

    def test_the_suggestion_stays_safe_after_a_failure(self):
        for delay in (-3, 21, 999):
            report = shifted(5, requested_delay_ms=delay)
            self.near(report.solution.delay_ms, 5, 0.05)

    def test_arrivals_over_20_ms(self):
        for delay, wanted in ((20, False), (20.01, True), (-20.01, True), (60, True), (-20, False)):
            self.assertEqual('PHYSICAL_DELAY_EXCEEDS_20MS_WARN' in shifted(delay).codes, wanted, delay)

    def test_exactly_20_ms_of_distance_is_not_more(self):
        """6.86 m are 20 ms, but 7.86 m less 1 m are 20.000000000000004 ms in floating point."""
        for main in (0, 1, 2, 3):
            report = evaluate(main_distance_m=main, sub_distance_m=main + 6.86)
            self.assertEqual((report.arrival_delta_ms, report.codes), (20, ()), main)

    def test_arrivals_that_differ_by_rounding_are_equal(self):
        """Otherwise only one leg could be delayed, and here that would be the wrong one."""
        report = evaluate(main_distance_m=1, sub_distance_m=0.657, sub_dsp_latency_ms=1, sub_filter_type='BW2')
        self.assertNotEqual(report.sub_arrival_ms, report.main_arrival_ms)
        self.assertEqual((report.arrival_delta_ms, report.solution.delay_target), (0, 'sub'))

    def test_the_cancellation_limit(self):
        for requested in (0, 1, 2, 3, 4, 5, 6):
            report = shifted(3, requested_delay_ms=requested)
            self.assertEqual('PHASE_CANCELLATION_WARN' in report.codes, report.solution.metrics.max_dip_db >= 3)

    def test_constants(self):
        self.assertEqual((pa.MAX_DELAY_MS, pa.LIMITER_DBFS, pa.SWEEP_CEILING_DBFS, pa.IDENTIFY_CEILING_DBFS,
                          pa.TWEETER_FLOOR_HZ, pa.PLAY_CAP_MIN), (20, (-12, -0.1), -12, -20, 800, 240))


def _add_safety_tests():
    for name, values in SAFE.items():
        for index, value in enumerate(values):
            def allowed(self, name=name, value=value):
                report = evaluate(**{name: value})
                self.assertTrue(report.ok, report.codes)
                self.loads(report)
            setattr(SafetyTests, f'test_{name}_allowed_{index}', allowed)
    for name, codes in UNSAFE.items():
        for code, values in codes.items():
            for index, value in enumerate(values):
                def forbidden(self, name=name, value=value, code=code):
                    self.failed(evaluate(**{name: value}), code)
                setattr(SafetyTests, f'test_{name}_{code.lower()}_{index}', forbidden)


_add_safety_tests()


# ---- input ---------------------------------------------------------------------------------------
class InputTests(Case):
    def test_distances_are_needed(self):
        for name in BASE:
            values = {key: value for key, value in BASE.items() if key != name}
            self.assertEqual(self.refused(name, pa.evaluate_phase_alignment, **values).code, 'missing_field')

    def test_unknown_argument(self):
        self.assertEqual(self.refused('sub_delay', evaluate, sub_delay=1).code, 'unknown_field')

    def test_unknown_preset(self):
        for name in ('', 'standard', None.__class__, ['x'], 5, True):
            self.refused('preset', pa.evaluate_phase_alignment, name)

    def test_none_is_not_given(self):
        self.assertEqual(evaluate(crossover_hz=None, sub_peq=None).to_dict(), evaluate().to_dict())

    def test_values_replace_those_of_a_preset(self):
        report = pa.evaluate_phase_alignment('standard-21-corner-sub', sub_distance_m=2.6)
        self.assertEqual(report.solution.delay_target, 'none')

    def test_both_slopes_at_once(self):
        for name in TYPES:
            setup = evaluate(filter_type=name[:2], slope_order=int(name[2])).setup
            self.assertEqual((setup.main_filter_type, setup.sub_filter_type), (name, name))
        setup = evaluate(filter_type='LR4', main_filter_type='BW2').setup
        self.assertEqual((setup.main_filter_type, setup.sub_filter_type), ('BW2', 'LR4'))

    def test_names(self):
        for name in ('main_filter_type', 'sub_filter_type', 'topology'):
            for value in ('', 'LR6', 4, True, ['LR4'], NAN):
                self.refused(name, evaluate, **{name: value})

    def test_polarity(self):
        for value in (0, 2, -1.5, True, False, '1', NAN, [1]):
            self.refused('sub_polarity', evaluate, sub_polarity=value)

    def test_sample_rate(self):
        for value in (0, 47999, 48000.0, True, '48000', NAN):
            self.refused('sample_rate_hz', evaluate, sample_rate_hz=value)

    def test_play_cap_above_zero(self):
        for value in (0, -1):
            self.refused('play_cap_minutes', evaluate, play_cap_minutes=value)

    def test_peq_shapes(self):
        good = {'freq_hz': 50, 'gain_db': -3, 'q': 1}
        for value in ('x', 5, {}, [good] * 17, [5], [{}], [{**good, 'type': 'Highshelf'}], [{'freq_hz': 50}]):
            self.refused('sub_peq', evaluate, sub_peq=value)
        for key in good:
            for value in NOT_NUMBERS.values():
                self.refused(f'sub_peq[0].{key}', evaluate, sub_peq=[{**good, key: value}])

    def test_error_payload(self):
        error = self.refused('crossover_hz', evaluate, crossover_hz=NAN)
        self.assertEqual(pa.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})


def _add_input_tests():
    for name, (low, high, _) in {**pa.LIMITS, **pa.OPTIONAL_LIMITS}.items():
        for label, value in NOT_NUMBERS.items():
            def not_a_number(self, name=name, value=value):
                self.refused(name, evaluate, **{name: value})
            setattr(InputTests, f'test_{name}_is_not_{label}', not_a_number)

        def outside(self, name=name, low=low, high=high):
            for value in (low - 1, high + 1):
                self.refused(name, evaluate, **{name: value})
        setattr(InputTests, f'test_{name}_outside', outside)


_add_input_tests()


# ---- presets and report --------------------------------------------------------------------------
class PresetTests(Case):
    def test_names(self):
        self.assertEqual(list(pa.PRESETS), list(CODES))

    def test_corner_sub(self):
        report = pa.evaluate_phase_alignment('standard-21-corner-sub')
        self.near(report.arrival_delta_ms, 1400 / C, 1e-9)
        self.near(report.solution.delay_ms, 4.08, 0.01)
        self.assertEqual((report.solution.delay_target, report.solution.polarity), ('mains', 1))
        self.assertGreater(report.dip_improvement_db, 3)

    def test_plate_amp(self):
        report = pa.evaluate_phase_alignment('plate-amp-dsp-latency-sub')
        self.near(report.solution.delay_ms, 6.5, 0.005)
        self.assertGreater(report.baseline.max_dip_db, 20)

    def test_inverted(self):
        report = pa.evaluate_phase_alignment('inverted-sub-polarity-fix')
        self.assertEqual((report.solution.delay_target, report.solution.polarity), ('mains', -1))
        self.assertGreater(report.solution.delay_ms, 0)
        self.assertGreater(report.dip_improvement_db, 10)

    def test_far_rear(self):
        report = pa.evaluate_phase_alignment('far-rear-sub-over-20ms')
        self.near(report.arrival_delta_ms, 23.32, 0.01)
        self.assertTrue(0 < report.solution.delay_ms <= 20)

    def test_mismatched(self):
        report = pa.evaluate_phase_alignment('mismatched-slopes-residual-dip')
        self.assertGreaterEqual(report.solution.metrics.max_dip_db, 3)
        self.near(report.solution.delay_ms, report.arrival_delta_ms, 0.01)
        self.assertLess(report.free_solution.metrics.max_dip_db, 0.5)
        self.assertIn('Without the requested delay', report.recommendations()[0])

    def test_copies(self):
        pa.list_presets()['standard-21-corner-sub']['main_distance_m'] = 50
        self.assertEqual(pa.PRESETS['standard-21-corner-sub']['main_distance_m'], 2.6)


def _add_preset_tests():
    for name in CODES:
        label = name.replace('-', '_')

        def verdict(self, name=name):
            report = pa.evaluate_phase_alignment(name)
            self.assertEqual((report.status, set(report.codes)), (STATUS[name], CODES[name]))
            self.assertEqual(report.exit_code, 1 if STATUS[name] == 'FAIL' else 0)

        def configuration(self, name=name):
            report = pa.evaluate_phase_alignment(name)
            if name in FAILING:
                self.failed(report, *CODES[name])
            else:
                self.loads(report)

        def bounds(self, name=name):
            found = pa.evaluate_phase_alignment(name).to_dict()
            self.assertTrue(0 <= found['recommended_delay_ms'] <= 20)
            self.assertIn(found['recommended_polarity'], (1, -1))
            self.assertIn(found['recommended_delay_target'], ('mains', 'sub', 'none'))
            self.near(found['dip_improvement_db'], found['baseline_max_dip_db'] - found['aligned_max_dip_db'], 2e-6)
            self.assertGreater(found['dip_improvement_db'], 0)
            if name in PASSING:
                self.assertLess(found['aligned_max_dip_db'], 0.2)
            for key in ('phase_error_at_xo_deg', 'aligned_phase_error_at_xo_deg'):
                self.assertTrue(-180 <= found[key] <= 180)

        def plain(self, name=name):
            found = pa.evaluate_phase_alignment(name).to_dict()
            self.assertEqual(json.loads(json.dumps(found, allow_nan=False)), found)
            self.assertFalse(found['applied'] or found['live_sound_changed'])

        def replay(self, name=name):
            report = pa.evaluate_phase_alignment(name)
            again = pa.evaluate_phase_alignment(**report.to_dict()['inputs'])
            self.assertEqual({**again.to_dict(), 'preset': name, 'camilladsp_yaml': None},
                             {**report.to_dict(), 'camilladsp_yaml': None})

        def text_run(self, name=name):
            status, out, err = run('--preset', name)
            self.assertEqual((status, err), (1 if name in FAILING else 0, ''))
            self.assertTrue(out.startswith(f'Phase alignment: {STATUS[name]} ({name})'))
            for code in CODES[name]:
                self.assertIn(code, out)

        def json_run(self, name=name):
            status, out, _ = run('--preset', name, '--json')
            self.assertEqual((status, json.loads(out)), (1 if name in FAILING else 0,
                                                         pa.evaluate_phase_alignment(name).to_dict()))

        def yaml_run(self, name=name):
            status, out, _ = run('--preset', name, '--emit-yaml')
            if name in FAILING:
                self.assertEqual(status, 1)
                self.assertTrue(all(line.startswith('#') for line in out.splitlines()))
            else:
                self.assertEqual(status, 0)
                self.assertEqual(dsp_linter.lint_dsp_config(read_yaml(out), speaker_mode='2.1')['violations'], [])

        for kind, function in (('verdict', verdict), ('configuration', configuration), ('bounds', bounds),
                               ('plain_json', plain), ('replay', replay), ('text', text_run), ('json', json_run),
                               ('yaml', yaml_run)):
            setattr(PresetTests, f'test_{label}_{kind}', function)


_add_preset_tests()


# ---- command line --------------------------------------------------------------------------------
class CommandLineTests(Case):
    def given(self, data, *options):
        """main() with these bytes in a file."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'input.json')
            path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
            return run('--input', str(path), *options)

    def rejected(self, result, *texts):
        status, out, err = result
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith('error: ') and err.count('\n') == 1, err)
        for text in texts:
            self.assertIn(text, err)

    def test_all(self):
        status, out, err = run('--all')
        self.assertEqual((status, err), (1, ''))
        for name in CODES:
            self.assertRegex(out, rf'{STATUS[name]}  {name}')

    def test_all_json(self):
        status, out, _ = run('--all', '--json')
        found = json.loads(out)
        self.assertEqual((status, found['status'], found['ok']), (1, 'FAIL', False))
        self.assertEqual({item['preset']: item['status'] for item in found['reports']}, STATUS)

    def test_all_yaml(self):
        status, out, _ = run('--all', '--emit-yaml')
        parts = out.split('\n---\n')
        self.assertEqual((status, len(parts), out.count('pipeline:')), (1, 8, 5))
        self.assertIn('PLAY_CAP_EXCEEDED', parts[-1])

    def test_all_without_a_failure(self):
        with mock.patch.object(pa, 'PRESETS', {name: pa.PRESETS[name] for name in PASSING}):
            self.assertEqual(run('--all')[0], 0)

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual(status, 0)
        for name in CODES:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        self.assertEqual(json.loads(run('--list-presets', '--json')[1]), pa.list_presets())

    def test_unknown_preset(self):
        self.rejected(run('--preset', 'nonsense'), 'preset')

    def test_unknown_preset_json(self):
        status, out, _ = run('--preset', 'nonsense', '--json')
        self.assertEqual((status, json.loads(out)['code']), (2, 'invalid_argument'))

    def test_usage(self):
        for argv in ((), ('--preset',), ('--all', '--list-presets'), ('--nonsense',),
                     ('--all', '--json', '--emit-yaml'), ('--list-presets', '--emit-yaml'),
                     ('--preset', PASSING[0], '--all'), ('extra',)):
            self.rejected(run(*argv))

    def test_help(self):
        status, out, _ = run('--help')
        self.assertEqual(status, 0)
        self.assertIn('--emit-yaml', out)

    def test_input(self):
        status, out, _ = self.given({**BASE, 'filter_type': 'LR', 'slope_order': 2}, '--json')
        self.assertEqual((status, json.loads(out)['inputs']['main_filter_type']), (0, 'LR2'))

    def test_input_with_a_preset(self):
        status, out, _ = self.given({'preset': PASSING[0], 'limiter_dbfs': 0}, '--json')
        self.assertEqual((status, json.loads(out)['preset']), (1, PASSING[0]))

    def test_input_measurement(self):
        points = measurement(pa.synthesize_crossover_responses(sub_dsp_latency_ms=4))
        status, out, _ = self.given(points, '--emit-yaml')
        self.assertEqual(status, 0)
        self.near(read_yaml(out)['filters']['main_delay']['parameters']['delay'], 4, 0.05)

    def test_standard_input(self):
        self.assertEqual(run('--input', '-', stdin=json.dumps(BASE).encode())[0], 0)
        self.rejected(run('--input', '-', stdin=b' ' * (pa.MAX_INPUT_BYTES + 1)), 'larger')

    def test_byte_order_mark(self):
        self.assertEqual(self.given(b'\xef\xbb\xbf' + json.dumps(BASE).encode())[0], 0)

    def test_bad_json(self):
        for data in (b'', b'{', b'{"a": }', b'\xff\xfe', b'nonsense', b"{'a': 1}", b'{"crossover_hz": ' + b'9' * 5000
                     + b'}'):
            self.rejected(self.given(data), 'not valid JSON')

    def test_no_object(self):
        for data in (b'[]', b'5', b'null', b'"text"'):
            self.rejected(self.given(data), 'JSON object')

    def test_repeated_name(self):
        self.rejected(self.given(b'{"crossover_hz": 80, "crossover_hz": 90}'), 'twice')

    def test_size(self):
        text = json.dumps(BASE).encode()
        self.assertEqual(self.given(text.ljust(pa.MAX_INPUT_BYTES))[0], 0)
        self.rejected(self.given(text.ljust(pa.MAX_INPUT_BYTES + 1)), 'larger')

    def test_depth(self):
        def nested(levels):
            return b'{"x": ' + b'[' * (levels - 1) + b']' * (levels - 1) + b'}'
        self.rejected(self.given(nested(pa.MAX_INPUT_DEPTH)), 'not a known argument')
        self.rejected(self.given(nested(pa.MAX_INPUT_DEPTH + 1)), 'nested')
        self.rejected(self.given(nested(400000)), 'nested')

    def test_brackets_in_text_are_no_depth(self):
        self.rejected(self.given({'x': '[' * 50 + '\\"'}), 'not a known argument')

    def test_constants_that_are_not_finite(self):
        for word in (b'NaN', b'Infinity', b'-Infinity', b'1e999', b'-1e999', b'true', b'false'):
            for name in (b'crossover_hz', b'requested_delay_ms', b'limiter_dbfs'):
                data = json.dumps(BASE).encode()[:-1] + b', "' + name + b'": ' + word + b'}'
                self.rejected(self.given(data), 'finite number')

    def test_input_error_as_json(self):
        status, out, _ = self.given(b'{', '--json')
        self.assertEqual((status, json.loads(out)['code']), (2, 'invalid_input'))

    def test_files_that_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as folder:
            pipe = str(Path(folder, 'pipe'))
            os.mkfifo(pipe)
            for path in (folder, pipe, str(Path(folder, 'missing')), 'null\0byte', os.devnull):
                self.rejected(run('--input', path), '--input')

    def test_strange_names_stay_on_one_line(self):
        self.rejected(self.given({'a\nb\x1b[31m': 1}), 'not a known argument')


PIPE_CASES = {
    'pass': (('--preset', PASSING[0]), 0), 'warn': (('--preset', 'far-rear-sub-over-20ms'), 0),
    'fail': (('--preset', 'negative-delay-refused'), 1), 'fail_yaml': (('--preset', 'negative-delay-refused',
                                                                     '--emit-yaml'), 1),
    'pass_yaml': (('--preset', PASSING[0], '--emit-yaml'), 0), 'all_json': (('--all', '--json'), 1),
    'pass_json': (('--preset', PASSING[0], '--json'), 0), 'error_json': (('--preset', 'nonsense', '--json'), 2),
    'usage': (('--nonsense',), 2), 'list': (('--list-presets',), 0), 'help': (('--help',), 0)}


class ProcessTests(Case):
    """The real module in a process of its own, whose reader has already left."""

    def start(self, argv, **streams):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.phase_alignment_engine', *argv], cwd=ROOT,
                              timeout=60, check=False, **streams)

    def test_module(self):
        found = self.start(('--preset', PASSING[0], '--json'), capture_output=True)
        self.assertEqual((found.returncode, found.stderr), (0, b''))
        self.assertEqual(json.loads(found.stdout)['status'], 'PASS')

    def test_closed_stdout(self):
        for argv, status in (PIPE_CASES['pass'], PIPE_CASES['fail']):
            code = ('import os, sys; os.close(1); os.execv(sys.executable, [sys.executable, "-B", "-m", '
                    '"garage_audio.phase_alignment_engine", *sys.argv[1:]])')
            found = subprocess.run([sys.executable, '-c', code, *argv], cwd=ROOT, timeout=60, check=False,
                                   stderr=subprocess.PIPE)
            self.assertEqual((found.returncode, found.stderr), (status, b''))


def _add_pipe_tests():
    def broken_pipe():
        reader, writer = os.pipe()
        os.close(reader)
        return writer

    for name, (argv, status) in PIPE_CASES.items():
        def stdout_gone(self, argv=argv, status=status):
            writer = broken_pipe()
            try:
                found = self.start(argv, stdout=writer, stderr=subprocess.PIPE)
            finally:
                os.close(writer)
            self.assertEqual(found.returncode, status)
            self.assertNotIn(b'Traceback', found.stderr)
            self.assertNotIn(b'BrokenPipe', found.stderr)
            self.assertEqual(bool(found.stderr), status == 2)

        def both_gone(self, argv=argv, status=status):
            writer = broken_pipe()
            try:
                self.assertEqual(self.start(argv, stdout=writer, stderr=writer).returncode, status)
            finally:
                os.close(writer)

        setattr(ProcessTests, f'test_broken_stdout_{name}', stdout_gone)
        setattr(ProcessTests, f'test_broken_stdout_and_stderr_{name}', both_gone)


_add_pipe_tests()


# ---- module --------------------------------------------------------------------------------------
class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library_and_the_linter(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom) and not node.level}
        self.assertLessEqual(names, sys.stdlib_module_names)
        self.assertEqual({node.module for node in ast.walk(self.TREE)
                          if isinstance(node, ast.ImportFrom) and node.level}, {'dsp_linter'})
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'http'})

    def test_no_host_values(self):
        for text in (self.TEXT, json.dumps(pa.list_presets()), json.dumps(evaluate().to_dict())):
            self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|://', text))
            self.assertLessEqual(set(re.findall(r'hw:\w+', text)), {'hw:CAPTURE_PLACEHOLDER',
                                                                   'hw:PLAYBACK_PLACEHOLDER'})

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_dataclasses_are_frozen_and_plain(self):
        found = [value for value in vars(pa).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreaterEqual(len(found), 6)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)
            self.assertTrue(callable(item.to_dict), item)

    def test_every_field_is_checked(self):
        """A new number without limits would let NaN or a bool through."""
        checked = {*pa.LIMITS, *pa.OPTIONAL_LIMITS, *pa.POINT_LIMITS, 'main_filter_type', 'sub_filter_type', 'topology',
                   'sub_polarity', 'main_peq', 'sub_peq', 'sample_rate_hz'}
        self.assertEqual({field.name for field in dataclasses.fields(pa.AlignmentSetup)}, checked)


if __name__ == '__main__':
    unittest.main()
