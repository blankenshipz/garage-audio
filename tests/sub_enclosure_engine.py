"""The subwoofer enclosure engine: physics, safety bounds, presets, CamillaDSP configuration and command.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The physics is compared
with values worked out by hand, with the formulas written out again here, and with the circuit model of
enclosure_advisor. ``camilladsp --check`` only runs if the program is on the PATH or named by
CAMILLADSP_BIN; it does not open a device. Run it with PYTHONPATH=. python3 -B tests/sub_enclosure_engine.py.
"""
import ast
import contextlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter, enclosure_advisor
from garage_audio import sub_enclosure_engine as se

MODULE = ROOT / 'garage_audio/sub_enclosure_engine.py'
CAMILLADSP = shutil.which(os.environ.get('CAMILLADSP_BIN') or 'camilladsp')
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '25', 'list': [25],
               'object': {}, 'huge': 10 ** 400, 'minus_huge': -10 ** 400}
# alpha = 60 / 20 = 3, so that Fc = 2 Fs and Qtc = 2 Qts
SEALED = {'enclosure': 'sealed', 'fs_hz': 25.0, 'qts': 0.4, 'qms': 6.0, 'vas_liters': 60.0, 'sd_cm2': 500.0,
          'xmax_mm': 20.0, 'pe_watts': 400.0, 're_ohm': 3.5, 'vb_liters': 20.0}
PORTED = {'enclosure': 'ported', 'fs_hz': 22.0, 'qts': 0.36, 'qms': 6.0, 'vas_liters': 180.0, 'sd_cm2': 830.0,
          'xmax_mm': 18.0, 'pe_watts': 500.0, 're_ohm': 3.4, 'vb_liters': 150.0, 'fb_hz': 24.0, 'port_area_cm2': 325.0,
          'subsonic_hpf_hz': 20.0, 'hpf_type': 'bw4'}
FREQUENCIES = (10, 12.5, 16, 20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200)
STATUS = {'sealed_12in_garage_corner': 'PASS', 'ported_15in_24hz_workshop': 'PASS', 'ported_18in_pa_sub_35hz': 'PASS',
          'compact_8in_bench_sub': 'PASS', 'unprotected_ported_unload_fail': 'FAIL', 'over_excursion_xmax_fail': 'FAIL',
          'port_chuffing_velocity_warn': 'WARN', 'positive_boost_rejected_fail': 'FAIL'}
CODES = {'unprotected_ported_unload_fail': {'UNPROTECTED_PORTED_SUB_FAIL', 'OVER_EXCURSION_XMAX_FAIL'},
         'over_excursion_xmax_fail': {'OVER_EXCURSION_XMAX_FAIL'},
         'positive_boost_rejected_fail': {'POSITIVE_BOOST_REJECTED_FAIL'}}
GOOD = [name for name, status in STATUS.items() if status != 'FAIL']
REPORTS = {}


def cases(rows):
    """One test method for every row: ``rows`` maps a label to the arguments, or is a list of single arguments."""
    rows = rows if isinstance(rows, dict) else {str(row): (row,) for row in rows}

    def mark(function):
        function.rows = rows
        return function
    return mark


def expand(cls):
    for name, function in list(vars(cls).items()):
        if hasattr(function, 'rows'):
            delattr(cls, name)
            for index, (label, row) in enumerate(function.rows.items()):
                def test(self, function=function, row=row):
                    function(self, *row)
                label = ''.join(char if char.isalnum() else '_' for char in label)
                test.__name__ = f'{name}_{index:02}_{label}'
                test.__doc__ = function.__doc__
                setattr(cls, test.__name__, test)
    return cls


def box(base=SEALED, **changes):
    return se.Box(se.resolve_setup(values={**base, **changes}))


def analyze(base, **changes):
    return se.analyze(values={**base, **changes})


def preset(name):
    if name not in REPORTS:
        REPORTS[name] = se.analyze(name)
    return REPORTS[name]


def codes(report, severity='FAIL'):
    return {item['code'] for item in report['findings'] if item['severity'] == severity}


def run(*argv):
    """(exit status, stdout, stderr) of the command, inside this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = se.main(list(argv))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def read_yaml(text):
    """The block YAML that the module writes, read again without its code."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.startswith('#')]

    def block(position, indent):
        found = [] if lines[position][1].startswith('- ') else {}
        while position < len(lines) and lines[position][0] == indent:
            content = lines[position][1]
            if isinstance(found, list):
                lines[position] = (indent + 2, content[2:])
                item, position = block(position, indent + 2)
                found.append(item)
                continue
            key, _, value = content.partition(':')
            position += 1
            if value.strip():
                found[key] = json.loads(value)
            else:
                found[key], position = block(position, lines[position][0])
        return found, position
    return block(0, 0)[0]


@expand
class SealedPhysics(unittest.TestCase):
    def test_compliance_ratio_resonance_and_damping(self):
        made = box()
        self.assertAlmostEqual(made.alpha, 3.0, 12)
        self.assertAlmostEqual(made.fc, 50.0, 12)
        self.assertAlmostEqual(made.qtc, 0.8, 12)

    @cases({'butterworth': (math.sqrt(0.5), 50.0), 'critical': (0.5, 50 * math.sqrt(1 + math.sqrt(2))),
            'q_1': (1.0, 50 * math.sqrt((math.sqrt(5) - 1) / 2)), 'q_0_8': (0.8, 44.86)})
    def test_f3_by_hand(self, qtc, wanted):
        # critically damped: 1/Q^2 - 2 = 2, so F3 = Fc sqrt((2 + sqrt 8) / 2)
        if qtc == 0.5:
            wanted = 50 * math.sqrt((2 + math.sqrt(8)) / 2)
        self.assertAlmostEqual(se.sealed_f3(50.0, qtc), wanted, 2)

    @cases([0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0])
    def test_response_is_3_db_down_at_f3(self, qts):
        made = box(qts=qts)
        self.assertAlmostEqual(made.response_db(made.f3_hz()), -10 * math.log10(2), 9)

    @cases([0.2, 0.3, 0.4, 0.5, 0.6, 0.8])
    def test_response_at_fc_is_qtc_at_90_degrees(self, qts):
        made = box(qts=qts)
        self.assertAlmostEqual(abs(made.response(made.fc)), made.qtc, 12)
        self.assertAlmostEqual(made.phase_deg(made.fc), 90.0, 9)

    @cases(FREQUENCIES)
    def test_response_magnitude(self, freq):
        made, x = box(), freq / 50.0
        self.assertAlmostEqual(abs(made.response(freq)), x * x / math.sqrt((1 - x * x) ** 2 + (x / 0.8) ** 2), 12)

    @cases(FREQUENCIES)
    def test_excursion_formula(self, freq):
        made, x = box(), freq / 50.0
        still = made.static_excursion_mm(100) / 4                       # 1 / (1 + alpha)
        self.assertAlmostEqual(made.excursion_mm(freq, 100), still / math.hypot(1 - x * x, x / 0.8), 10)

    def test_static_excursion_by_hand(self):
        # Cms = 0.06 / (1.204 * 343^2 * 0.05^2), Qes = 0.4 * 6 / 5.6, X0 = sqrt(2 P Cms / (ws Qes))
        cms = 0.06 / (1.204 * 343 ** 2 * 0.0025)
        wanted = 1000 * math.sqrt(2 * 400 * cms / (2 * math.pi * 25 * (2.4 / 5.6)))
        self.assertAlmostEqual(box().static_excursion_mm(400), wanted, 9)
        self.assertAlmostEqual(wanted, 44.87, 2)

    @cases([1.0, 3.5, 6.0, 8.0])
    def test_resistance_does_not_change_excursion_at_a_power(self, ohm):
        self.assertAlmostEqual(box(re_ohm=ohm).excursion_mm(20, 100), box().excursion_mm(20, 100), 10)

    @cases([0.25, 2, 4, 9, 100])
    def test_excursion_scales_with_the_root_of_power(self, factor):
        made = box()
        self.assertAlmostEqual(made.excursion_mm(30, 10 * factor) / made.excursion_mm(30, 10), math.sqrt(factor), 10)

    @cases([10, 25, 50, 80, 160])
    def test_group_delay_is_the_slope_of_the_phase(self, freq):
        made, step = box(), 1e-3
        slope = (made.phase_deg(freq - step) - made.phase_deg(freq + step)) / (2 * step) / 360 * 1000
        self.assertAlmostEqual(made.group_delay_ms(freq), slope, 5)

    def test_group_delay_at_fc_by_hand(self):
        self.assertAlmostEqual(box().group_delay_ms(50.0), 1000 * 2 * 0.8 / (2 * math.pi * 50), 10)

    @cases([5, 10, 20, 40, 80, 160, 1000])
    def test_smaller_boxes_raise_fc_and_hold_the_cone(self, liters):
        small, large = box(vb_liters=liters), box(vb_liters=liters * 2)
        self.assertGreater(small.fc, large.fc)
        self.assertLess(small.excursion_mm(10, 100), large.excursion_mm(10, 100))

    def test_no_port_velocity(self):
        self.assertIsNone(box().port_velocity_mps(20, 100))


@expand
class PortedPhysics(unittest.TestCase):
    def test_coefficients_by_hand(self):
        # alpha 1, h 1, Qts 0.5, QL 10
        made = box(PORTED, vas_liters=150.0, fb_hz=22.0, qts=0.5, ql=10.0)
        for value, wanted in zip(made.poly, (1.0, 2.1, 3.2, 2.1, 1.0)):
            self.assertAlmostEqual(value, wanted, 12)

    @cases(FREQUENCIES)
    def test_response_magnitude(self, freq):
        made = box(PORTED)
        h, q, ql, w = 24 / 22, 0.36, 7.0, freq / 22
        real = w ** 4 - (1.2 + 1 + h * h + h / (q * ql)) * w * w + h * h
        imag = (h * h / q + h / ql) * w - (1 / q + h / ql) * w ** 3
        self.assertAlmostEqual(abs(made.response(freq)), w ** 4 / math.hypot(real, imag), 12)

    @cases({f'{name}_{freq}': (name, freq) for name in ('sealed', 'ported') for freq in FREQUENCIES})
    def test_agrees_with_the_circuit_model_of_enclosure_advisor(self, name, freq):
        base = SEALED if name == 'sealed' else PORTED
        made = box(base)
        driver = {key: base[key] for key in ('fs_hz', 'qts', 'qms', 'vas_liters', 'sd_cm2', 'xmax_mm', 'pe_watts',
                                             're_ohm')}
        heard, moved, air = enclosure_advisor._respond(enclosure_advisor._motor(driver), base['vb_liters'],
                                                       base.get('fb_hz'), freq)
        self.assertAlmostEqual(abs(made.response(freq)) / heard, 1, 9)
        self.assertAlmostEqual(made.excursion_mm(freq, 1) / (1000 * moved), 1, 9)
        if name == 'ported':
            self.assertAlmostEqual(made.port_velocity_mps(freq, 1) / (air / 0.0325), 1, 9)

    @cases([18, 20, 24, 28, 35, 45])
    def test_the_cone_moves_least_near_the_tuning(self, fb):
        made = box(PORTED, fb_hz=float(fb), ql=100.0)
        at = made.excursion_mm(fb, 100)
        self.assertLess(at, 0.35 * made.excursion_mm(fb * 1.6, 100))
        self.assertLess(at, 0.35 * made.excursion_mm(fb / 1.6, 100))
        grid = [fb * 2 ** (step / 100) for step in range(-50, 51)]
        self.assertAlmostEqual(min(grid, key=lambda f: made.excursion_mm(f, 100)) / fb, 1, delta=0.03)

    def test_without_losses_the_notch_is_deep(self):
        self.assertLess(box(PORTED, ql=100.0).excursion_mm(24, 100), box(PORTED, ql=5.0).excursion_mm(24, 100) / 10)

    def test_the_cone_unloads_below_the_tuning(self):
        made = box(PORTED)
        moved = [made.excursion_mm(freq, 500) for freq in (22, 19, 16, 13, 10)]
        self.assertEqual(moved, sorted(moved))
        self.assertGreater(moved[-1], 3 * moved[0])

    @cases([0.5, 2, 3, 5])
    def test_port_velocity_falls_with_area(self, factor):
        one, other = box(PORTED), box(PORTED, port_area_cm2=325.0 * factor)
        self.assertAlmostEqual(one.port_velocity_mps(24, 100) / other.port_velocity_mps(24, 100), factor, 10)

    @cases([2, 3, 8])
    def test_ports_add_up(self, count):
        many, one = box(PORTED, port_count=count), box(PORTED, port_area_cm2=325.0 * count)
        self.assertAlmostEqual(many.port_velocity_mps(24, 100), one.port_velocity_mps(24, 100), 10)

    @cases([4, 9, 25])
    def test_port_velocity_scales_with_the_root_of_power(self, factor):
        made = box(PORTED)
        self.assertAlmostEqual(made.port_velocity_mps(24, factor) / made.port_velocity_mps(24, 1),
                               math.sqrt(factor), 10)

    def test_port_ratio_at_the_tuning_is_ql(self):
        self.assertAlmostEqual(box(PORTED).port_ratio(24), 7.0, 10)

    @cases(FREQUENCIES)
    def test_port_velocity_from_the_volume_velocity(self, freq):
        made, h, w = box(PORTED), 24 / 22, freq / 22
        ratio = h * h / math.sqrt((h * h - w * w) ** 2 + (w * h / 7) ** 2)
        cone = 0.083 * 2 * math.pi * freq * made.excursion_mm(freq, 500) / 1000
        self.assertAlmostEqual(made.port_velocity_mps(freq, 500), cone * ratio / 0.0325, 9)

    @cases([15, 20, 24, 30, 40, 60])
    def test_f3_is_the_highest_point_3_db_down(self, fb):
        made = box(PORTED, fb_hz=float(fb))
        f3 = made.f3_hz()
        self.assertAlmostEqual(made.response_db(f3), -3.0103, 4)
        self.assertTrue(all(made.response_db(f3 * 2 ** (step / 20)) > -3.0103 for step in range(1, 100)))

    def test_b4_alignment_has_f3_at_fs(self):
        # Lossless fourth-order Butterworth: h = 1, alpha = sqrt 2, Qts = 1 / sqrt(4 + 2 sqrt 2)
        made = box(PORTED, qts=1 / math.sqrt(4 + 2 * math.sqrt(2)), vas_liters=150 * math.sqrt(2), fb_hz=22.0, ql=100.0)
        self.assertAlmostEqual(made.f3_hz() / 22, 1, delta=0.02)
        self.assertLess(made.peak_db(), 0.1)

    @cases([10, 20, 30, 60, 150])
    def test_group_delay_is_the_slope_of_the_phase(self, freq):
        made, step = box(PORTED), 1e-3
        slope = (made.phase_deg(freq - step) - made.phase_deg(freq + step)) / (2 * step) / 360 * 1000
        self.assertAlmostEqual(made.group_delay_ms(freq), slope, 5)

    def test_phase_is_continuous(self):
        made = box(PORTED)
        phases = [made.phase_deg(2 ** (step / 20)) for step in range(200)]
        self.assertEqual(phases, sorted(phases, reverse=True))
        self.assertGreater(phases[0], 340)
        self.assertLess(phases[-1], 10)

    @cases({'boombox': (1.0, 0.38, 3.0, 'boombox'), 'ebs': (0.8, 0.38, 0.0, 'EBS'), 'sbb4': (1.0, 0.3, 0.0, 'SBB4'),
            'sbb4_low': (0.95, 0.3, 0.0, 'SBB4'), 'sbb4_high': (1.05, 0.3, 0.0, 'SBB4'),
            'sc4': (1.1, 0.25, 0.0, 'SC4'), 'qb3': (1.46, 0.25, 0.0, 'QB3'), 'qb3_above': (2.0, 0.25, 0.0, 'QB3'),
            'peak_first': (0.5, 0.3, 6.0, 'boombox')})
    def test_alignment_rules(self, h, qts, peak, wanted):
        self.assertEqual(se.classify_alignment(h, qts, peak)[0], wanted)

    def test_a_small_box_with_a_high_q_is_a_boombox(self):
        self.assertEqual(analyze(PORTED, qts=0.7, vb_liters=60.0)['system']['alignment'], 'boombox')

    @cases([1, 2, 4])
    def test_port_length_gives_the_tuning(self, count):
        made = box(PORTED, port_count=count, port_flared=True)
        length = made.port_length_mm() / 1000 + 1.7 * math.sqrt(0.0325 / math.pi)
        self.assertAlmostEqual(343 / (2 * math.pi) * math.sqrt(count * 0.0325 / (0.15 * length)), 24, 9)


@expand
class LevelAndFilters(unittest.TestCase):
    def test_efficiency_by_hand(self):
        made, qes = box(), 0.4 * 6 / 5.6
        self.assertAlmostEqual(made.eta0, 4 * math.pi ** 2 * 25 ** 3 * 0.06 / (343 ** 3 * qes), 12)
        self.assertAlmostEqual(made.sensitivity_db, 112.1 + 10 * math.log10(made.eta0), 12)

    @cases({'sealed': (SEALED,), 'ported': (PORTED,)})
    def test_level_agrees_with_the_moving_piston(self, base):
        # Far above the bass: p = rho w^2 Sd X_rms / (2 pi) into half space
        made, freq = box(base), 5000.0
        moved = made.excursion_mm(freq, 1) / 1000 / math.sqrt(2)
        pressure = 1.204 * (2 * math.pi * freq) ** 2 * base['sd_cm2'] * 1e-4 * moved / (2 * math.pi)
        self.assertAlmostEqual(made.spl_db(freq, 1, 20 * math.log10(2)), 20 * math.log10(pressure / 20e-6),
                               delta=0.1)

    @cases({'free': ('free_space', 0, 0), 'wall': ('half_space_wall', 6, 5),
            'floor': ('quarter_space_wall_floor', 12, 9), 'corner': ('eighth_space_corner', 18, 12)})
    def test_boundary_gain(self, name, theory, practice):
        self.assertEqual(se.boundary_gain_db(name), theory)
        self.assertEqual(se.boundary_gain_db(name, 'practical'), practice)
        base = analyze(SEALED, placement='free_space')['table']
        for row, free in zip(analyze(SEALED, placement=name)['table'], base):
            self.assertAlmostEqual(row['max_clean_spl_db'] - free['max_clean_spl_db'], theory, 2)
        self.assertLessEqual(se.room_tame_db(name), 0)

    @cases([10, 18, 20, 30, 80])
    def test_filter_gains(self, corner):
        self.assertAlmostEqual(se.highpass_gain(corner, 'bw4', corner), math.sqrt(0.5), 12)
        self.assertAlmostEqual(se.highpass_gain(corner, 'lr4', corner), 0.5, 12)
        for kind in se.HPF_TYPES:
            fall = se.highpass_gain(corner, kind, corner / 40) / se.highpass_gain(corner, kind, corner / 80)
            self.assertAlmostEqual(20 * math.log10(fall), 24.08, 1)
        self.assertEqual(se.highpass_gain(None, 'bw4', corner), 1.0)

    @cases({f'{name}_{freq}': (name, freq) for name in ('port_chuffing_velocity_warn', 'over_excursion_xmax_fail')
            for freq in FREQUENCIES})
    def test_the_clean_level_is_the_least_of_all_limits(self, name, freq):
        setup = se.resolve_setup(name)
        made = se.Box(setup)
        spl, factor, powers = se.clean_limit(made, setup, freq)
        self.assertEqual(powers[factor], min(powers.values()))
        watts = powers[factor]
        self.assertLessEqual(watts, setup['pe_watts'] * (1 + 1e-9))
        self.assertLessEqual(made.excursion_mm(freq, watts), setup['xmax_mm'] * (1 + 1e-9))
        self.assertLessEqual(made.port_velocity_mps(freq, watts), 17.0 * (1 + 1e-9))
        self.assertAlmostEqual(spl, made.spl_db(freq, watts, 12.0), 9)

    def test_every_limit_occurs(self):
        found = {row['limited_by'] for name in ('port_chuffing_velocity_warn', 'over_excursion_xmax_fail')
                 for row in preset(name)['table']}
        self.assertEqual(found, {'thermal_Pe', 'mechanical_Xmax', 'port_velocity_limit'})

    def test_stated_sensitivity_replaces_the_calculated_one(self):
        made = box().model_sensitivity_db
        report = analyze(SEALED, sensitivity_db=made + 1)
        self.assertEqual(report['driver']['sensitivity_source'], 'stated')
        self.assertAlmostEqual(report['table'][-1]['max_clean_spl_db'],
                               analyze(SEALED)['table'][-1]['max_clean_spl_db'] + 1, 2)
        self.assertNotIn('SENSITIVITY_MISMATCH_WARN', codes(report, 'WARN'))
        self.assertIn('SENSITIVITY_MISMATCH_WARN', codes(analyze(SEALED, sensitivity_db=made + 5), 'WARN'))

    @cases([2, 5, 27, 200])
    def test_table_frequencies(self, points):
        found = se.log_frequencies(points)
        self.assertEqual((len(found), found[0], found[-1]), (points, 10.0, 200.0))
        ratios = [b / a for a, b in zip(found, found[1:])]
        self.assertAlmostEqual(max(ratios), min(ratios), 9)

    @cases({str(value): (value,) for value in (0, 1, 201, -5, 2.0, True, None, '27', NAN)})
    def test_table_size_is_checked(self, points):
        with self.assertRaisesRegex(se.SubEnclosureError, '^points: '):
            se.analyze(values=SEALED, points=points)


@expand
class SafetyBounds(unittest.TestCase):
    @cases({'low': (20.0, 18.0), 'edge': (18 / 0.7, 18.0), '30': (30.0, 21.0), '35': (35.0, 24.5), '50': (50.0, 35.0)})
    def test_highpass_floor(self, fb, floor):
        self.assertAlmostEqual(se.hpf_floor_hz(fb), floor, 9)
        for corner, fails in ((floor, False), (floor + 0.1, False), (floor - 0.01, True), (floor / 2, True)):
            report = analyze(PORTED, fb_hz=fb, subsonic_hpf_hz=corner)
            self.assertEqual('UNPROTECTED_PORTED_SUB_FAIL' in codes(report), fails, corner)
            self.assertFalse(fails and report['camilladsp_yaml'])

    @cases([18, 24, 30, 45, 80])
    def test_a_ported_cabinet_without_a_highpass_fails(self, fb):
        report = analyze(PORTED, fb_hz=float(fb), subsonic_hpf_hz=None, xmax_mm=100.0)
        self.assertEqual(codes(report), {'UNPROTECTED_PORTED_SUB_FAIL'})
        self.assertIsNone(report['config'])

    def test_a_sealed_cabinet_needs_no_highpass(self):
        report = analyze(SEALED)
        self.assertEqual(report['status'], 'PASS')
        self.assertNotIn('subsonic_highpass', report['config']['filters'])

    @cases({f'{field}_{gain}': (field, gain) for field in ('trim_db', 'room_tame_db')
            for gain in (1e-6, 0.01, 0.5, 3, 12, 60)})
    def test_every_boost_fails(self, field, gain):
        for base in (SEALED, PORTED):
            report = analyze(base, **{field: gain})
            self.assertEqual(codes(report), {'POSITIVE_BOOST_REJECTED_FAIL'})
            self.assertIsNone(report['camilladsp_yaml'])

    @cases({f'{field}_{gain}': (field, gain) for field in ('trim_db', 'room_tame_db')
            for gain in (0, -0.0, -0.5, -12, -60)})
    def test_cuts_pass(self, field, gain):
        for base in (SEALED, PORTED):
            report = analyze(base, **{field: gain})
            self.assertEqual(report['status'], 'PASS')
            self.assertLessEqual(report['lint']['peak_gain_db'], 0)

    @cases({str(value): (value, bad) for value, bad in (
        (-12.0, False), (-0.1, False), (-6, False), (-12.01, True), (-0.09, True), (0, True), (0.5, True),
        (-60, True), (6, True))})
    def test_limiter_bounds(self, ceiling, bad):
        report = analyze(PORTED, limiter_dbfs=ceiling)
        self.assertEqual(codes(report), {'LIMITER_OUT_OF_BOUNDS_FAIL'} if bad else set())
        if not bad:
            self.assertEqual(report['config']['filters']['safety_limiter']['parameters']['clip_limit'], ceiling)

    @cases({str(value): (value, bad) for value, bad in (
        (0, False), (20, False), (7.25, False), (-0.001, True), (20.001, True), (-5, True), (500, True))})
    def test_delay_bounds(self, delay, bad):
        self.assertEqual(codes(analyze(PORTED, delay_ms=delay)), {'DELAY_OUT_OF_BOUNDS_FAIL'} if bad else set())

    @cases({str(value): (value, bad) for value, bad in (
        (1, False), (120, False), (240, False), (240.01, True), (241, True), (1440, True))})
    def test_play_cap(self, minutes, bad):
        self.assertEqual(codes(analyze(PORTED, play_minutes=minutes)), {'PLAY_CAP_EXCEEDED_FAIL'} if bad else set())

    @cases({str(amp): (amp, ceiling) for amp, ceiling in (
        (400, -1.0), (100, -1.0), (800, -3.1), (1600, -6.1), (4000, -10.0), (6000, -11.8))})
    def test_limiter_follows_the_amplifier(self, amp, ceiling):
        self.assertAlmostEqual(se.limiter_ceiling_dbfs(400, amp), ceiling, 9)
        self.assertLessEqual(amp * 10 ** (ceiling / 10), 400 * (1 + 1e-9))
        self.assertEqual(analyze(SEALED, amp_watts=amp)['status'], 'PASS')

    def test_a_limiter_that_is_too_high_for_the_driver_fails(self):
        self.assertEqual(codes(analyze(SEALED, amp_watts=800, limiter_dbfs=-1)), {'LIMITER_ABOVE_THERMAL_FAIL'})
        self.assertEqual(codes(analyze(SEALED, amp_watts=20_000)), {'LIMITER_ABOVE_THERMAL_FAIL'})

    def test_more_than_the_rated_power_fails(self):
        self.assertIn('THERMAL_POWER_FAIL', codes(analyze(SEALED, power_watts=401)))
        self.assertEqual(codes(analyze(SEALED, power_watts=400)), set())

    def test_a_low_table_power_does_not_hide_over_excursion(self):
        self.assertIn('OVER_EXCURSION_XMAX_FAIL', codes(analyze(PORTED, xmax_mm=6.0, power_watts=1)))

    def test_cuts_and_limiter_do_not_excuse_over_excursion(self):
        report = analyze(PORTED, xmax_mm=6.0, trim_db=-40, room_tame_db=-12, limiter_dbfs=-12)
        self.assertEqual(codes(report), {'OVER_EXCURSION_XMAX_FAIL'})

    @cases({f'{corner}_{kind}': (corner, kind) for corner in (18, 20, 24) for kind in ('lr4', 'bw4')})
    def test_excursion_is_judged_at_xmax(self, corner, kind):
        values = {'subsonic_hpf_hz': corner, 'hpf_type': kind}
        peak = analyze(PORTED, **values)['excursion']['peak_mm']
        made = box(PORTED)
        for freq in FREQUENCIES:
            self.assertLessEqual(made.excursion_mm(freq, 500) * se.highpass_gain(corner, kind, freq), peak + 1e-3)
        self.assertEqual(codes(analyze(PORTED, xmax_mm=peak * 0.999, **values)), {'OVER_EXCURSION_XMAX_FAIL'})
        self.assertEqual(codes(analyze(PORTED, xmax_mm=peak * 1.001, **values), 'WARN'), {'EXCURSION_MARGIN_WARN'})
        self.assertEqual(analyze(PORTED, xmax_mm=peak * 1.2, **values)['status'], 'PASS')

    def test_the_recommended_highpass_is_enough(self):
        values = {**PORTED, 'xmax_mm': 11.0}
        self.assertIn('OVER_EXCURSION_XMAX_FAIL', codes(se.analyze(values=values)))
        setup = se.resolve_setup(values=values)
        corner = se.recommended_hpf_hz(se.Box(setup), setup)
        self.assertGreater(corner, 20)
        self.assertEqual(codes(se.analyze(values={**values, 'subsonic_hpf_hz': corner})), set())

    @cases({'below': (0.99, False), 'above': (1.01, True)})
    def test_port_velocity_threshold(self, factor, warns):
        peak = analyze(PORTED)['port']['peak_velocity_mps']
        report = analyze(PORTED, port_area_cm2=325.0 * peak / (17.0 * factor))
        self.assertEqual('PORT_CHUFFING_VELOCITY_WARN' in codes(report, 'WARN'), warns)
        self.assertAlmostEqual(report['port']['peak_velocity_mps'], 17 * factor, 2)
        self.assertTrue(report['ok'])

    def test_a_port_without_length_warns(self):
        self.assertIn('PORT_LENGTH_WARN', codes(analyze(PORTED, port_area_cm2=10.0, fb_hz=60.0, subsonic_hpf_hz=42.0),
                                                'WARN'))

    def test_a_high_qtc_warns(self):
        self.assertIn('HIGH_QTC_WARN', codes(analyze(SEALED, qts=0.6, vb_liters=10.0), 'WARN'))

    def test_the_crossover_must_be_above_the_highpass(self):
        self.assertIn('CROSSOVER_BELOW_HPF_FAIL', codes(analyze(PORTED, subsonic_hpf_hz=80, lowpass_hz=80)))

    def test_the_constants_are_the_agreed_ones(self):
        self.assertEqual((se.HPF_FLOOR_HZ, se.HPF_FLOOR_RATIO, se.LIMITER_DBFS, se.DELAY_MS, se.PLAY_CAP_MIN,
                          se.MAX_GAIN_DB, se.PORT_WARN_MPS, se.PORT_WARN_MACH),
                         (18.0, 0.7, (-12.0, -0.1), (0.0, 20.0), 240.0, 0.0, 17.0, 0.05))


@expand
class Inputs(unittest.TestCase):
    @cases({f'{field}_{label}': (field, value) for field in se.NUMBERS for label, value in NOT_NUMBERS.items()})
    def test_what_is_no_number_is_refused(self, field, value):
        with self.assertRaisesRegex(se.SubEnclosureError, f'^{field}: '):
            se.resolve_setup(values={**PORTED, field: value})

    @cases({field: (field,) for field in se.NUMBERS})
    def test_limits(self, field):
        low, high, _ = se.NUMBERS[field]
        for value in (low - max(abs(low), 1) * 1e-3, high * 1.001, -1e9, 1e300):
            with self.assertRaisesRegex(se.SubEnclosureError, f'^{field}: '):
                se.resolve_setup(values={**PORTED, field: value})
        self.assertEqual((se._checked(field, low), se._checked(field, high)), (low, high))

    @cases(['fs_hz', 'qts', 'vas_liters', 'sd_cm2', 'xmax_mm', 'pe_watts', 're_ohm', 'vb_liters', 'fb_hz',
            'port_area_cm2'])
    def test_zero_negative_and_missing(self, field):
        for value in (0, 0.0, -1, -25.0, None):
            with self.assertRaisesRegex(se.SubEnclosureError, f'^{field}: '):
                se.resolve_setup(values={**PORTED, field: value})

    @cases({f'{field}_{index}': (field, value) for field in se.CHOICES
            for index, value in enumerate(('', 'other', 1, True, ['sealed'], {}, NAN))})
    def test_names(self, field, value):
        with self.assertRaisesRegex(se.SubEnclosureError, f'^{field}: '):
            se.resolve_setup(values={**PORTED, field: value})

    @cases({f'{field}_{value}': (field, value) for field, values in (
        ('port_count', (0, 9, -1, 1.0, True, '1')), ('samplerate', (0, 47999, 48000.0, True, '48000')),
        ('port_flared', (0, 1, 'true', 1.0))) for value in values})
    def test_whole_numbers_and_flags(self, field, value):
        with self.assertRaisesRegex(se.SubEnclosureError, f'^{field}: '):
            se.resolve_setup(values={**PORTED, field: value})

    @cases(se.PORT_FIELDS)
    def test_a_sealed_cabinet_has_no_port(self, field):
        value = {'port_count': 1, 'port_flared': False}.get(field, 20.0)
        with self.assertRaisesRegex(se.SubEnclosureError, 'has no port'):
            se.resolve_setup(values={**SEALED, field: value})

    @cases({'unknown': ({'boost_db': 3}, 'unknown_field'), 'number': ({1: 3}, 'unknown_field'),
            'list': ([1], 'invalid_argument'), 'text': ('sealed', 'invalid_argument')})
    def test_structure(self, values, code):
        with self.assertRaises(se.SubEnclosureError) as caught:
            se.resolve_setup(values=values)
        self.assertEqual(caught.exception.code, code)

    @cases({'number': (1,), 'unknown': ('nope',), 'list': ([],), 'flag': (True,)})
    def test_unknown_preset(self, name):
        with self.assertRaisesRegex(se.SubEnclosureError, '^preset: '):
            se.analyze(name)

    def test_q_values_belong_together(self):
        for values in ({'qes': 0.36}, {'qms': 0.3}, {'qes': 0.8, 'qms': 6.0}):
            with self.assertRaises(se.SubEnclosureError):
                se.resolve_setup(values={**PORTED, **values})
        plain = {key: value for key, value in PORTED.items() if key != 'qms'}
        self.assertAlmostEqual(se.resolve_setup(values={**plain, 'qes': 0.45})['qms'], 0.36 * 0.45 / 0.09, 9)
        self.assertEqual(se.resolve_setup(values=plain)['qms'], 5.0)

    @cases({f'{base["enclosure"]}_{side}': (base, side) for base in (SEALED, PORTED) for side in (0, 1)})
    def test_extreme_values_give_finite_reports(self, base, side):
        extreme = {name: se.NUMBERS[name][side] for name in ('fs_hz', 'vas_liters', 'sd_cm2', 'xmax_mm', 'pe_watts',
                                                             're_ohm', 'vb_liters', 'qts')}
        extreme['qms'] = None
        if base is PORTED:
            extreme.update(fb_hz=se.NUMBERS['fb_hz'][side], port_area_cm2=se.NUMBERS['port_area_cm2'][side])
        json.dumps(se.analyze(values={**base, **extreme}), allow_nan=False)


@expand
class InputFile(unittest.TestCase):
    @cases({'array': (b'[]',), 'number': (b'3',), 'null': (b'null',), 'empty': (b'',), 'broken': (b'{"a":',),
            'nan': (b'{"fs_hz": NaN}',), 'infinity': (b'{"fs_hz": Infinity}',), 'minus': (b'{"fs_hz": -Infinity}',),
            'twice': (b'{"fs_hz": 20, "fs_hz": 25}',), 'not_utf8': (b'{"\xff": 1}',),
            'deep_list': (b'{"a":' + b'[' * 9 + b']' * 9 + b'}',), 'very_deep': (b'[' * 60_000,),
            'deep_objects': (b'{"a":' * 9 + b'1' + b'}' * 9,), 'too_large': (b' ' * 65_536 + b'{}',),
            'long_number': (b'{"fs_hz": ' + b'9' * 6000 + b'}',)})
    def test_refused(self, data):
        with self.assertRaises(se.SubEnclosureError) as caught:
            se.parse_input(data)
        self.assertEqual(caught.exception.code, 'invalid_file')

    def test_limits_are_exact(self):
        self.assertEqual(se.parse_input(b'{}' + b' ' * 65_534), {})
        self.assertEqual(se.parse_input(b'{"a":' + b'[' * 7 + b']' * 7 + b'}'), {'a': [[[[[[[]]]]]]]})
        self.assertEqual(se.parse_input(b'{"a": "[[[[[[[[[[[[\\"[[["}'), {'a': '[[[[[[[[[[[["[[['})

    def test_overflowing_number_is_refused_later(self):
        with self.assertRaisesRegex(se.SubEnclosureError, '^fs_hz: '):
            se.analyze(values={**SEALED, **se.parse_input(b'{"fs_hz": 1e999}')})

    def test_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            fifo = os.path.join(folder, 'fifo')
            os.mkfifo(fifo)
            for path in (folder, fifo, os.path.join(folder, 'missing'), 'a\0b'):
                with self.assertRaisesRegex(se.SubEnclosureError, '^--input: '):
                    se.read_input(path)


@expand
class Presets(unittest.TestCase):
    def test_the_presets(self):
        self.assertEqual({name: values['expected'] for name, values in se.PRESETS.items()}, STATUS)
        se.list_presets()['compact_8in_bench_sub']['fs_hz'] = 1
        self.assertEqual(se.PRESETS['compact_8in_bench_sub']['fs_hz'], 34.0)

    @cases(list(STATUS))
    def test_verdict(self, name):
        report = preset(name)
        self.assertEqual(report['status'], STATUS[name])
        self.assertEqual(report['ok'], STATUS[name] != 'FAIL')
        self.assertEqual(codes(report), CODES.get(name, set()))
        self.assertEqual(report['camilladsp_yaml'] is None, STATUS[name] == 'FAIL')
        self.assertFalse(report['applied'] or report['live_sound_changed'])

    @cases(list(STATUS))
    def test_table(self, name):
        report = preset(name)
        made = se.Box(report['inputs'])
        for row in report['table']:
            self.assertAlmostEqual(row['response_db'], made.response_db(row['freq_hz']), 1)
            self.assertLessEqual(row['excursion_mm'], report['excursion']['peak_mm'] + 1e-3)
            self.assertLessEqual(row['excursion_mm'], row['excursion_unfiltered_mm'])
            self.assertLessEqual(row['hpf_db'], 0)
            self.assertGreater(row['group_delay_ms'], 0)
            self.assertEqual(row['port_velocity_mps'] is None, report['port'] is None)

    def test_the_warning_is_the_port(self):
        self.assertEqual(codes(preset('port_chuffing_velocity_warn'), 'WARN'), {'PORT_CHUFFING_VELOCITY_WARN'})

    def test_none_takes_a_preset_value_away(self):
        report = se.analyze('ported_15in_24hz_workshop', {'subsonic_hpf_hz': None})
        self.assertIn('UNPROTECTED_PORTED_SUB_FAIL', codes(report))


SETUPS = {**{name: (name, {}) for name in GOOD},
          **{f'rate_{rate}': ('ported_15in_24hz_workshop', {'samplerate': rate}) for rate in se.SAMPLE_RATES},
          'plain_sealed': (None, SEALED), 'lr4': (None, {**PORTED, 'hpf_type': 'lr4', 'subsonic_hpf_hz': 18.0}),
          'bounds': (None, {**PORTED, 'trim_db': -60, 'room_tame_db': -12, 'delay_ms': 20, 'limiter_dbfs': -12}),
          'other_bounds': (None, {**PORTED, 'delay_ms': 1e-7, 'limiter_dbfs': -0.1, 'lowpass_hz': 250})}


@expand
class Configuration(unittest.TestCase):
    @cases(SETUPS)
    def test_yaml_is_the_configuration_that_was_linted(self, name, values):
        report = se.yaml_report(name, values)
        config = read_yaml(report['camilladsp_yaml'])
        self.assertEqual(config, report['config'])
        ported = se.resolve_setup(name, values)['enclosure'] == 'ported'
        options = {'ported_sub_channels': ['sub'], 'port_tuning_hz': se.resolve_setup(name, values)['fb_hz']} \
            if ported else {}
        checked = dsp_linter.lint_dsp_config(config, **options)
        self.assertEqual((checked['verdict'], checked['warnings']), ('pass', []))
        names = config['pipeline'][-1]['names']
        self.assertEqual(names[-1], 'safety_limiter')
        self.assertEqual(set(names), set(config['filters']))
        self.assertEqual('subsonic_highpass' in names, name is not None or ported)

    @cases(SETUPS)
    def test_strictly_cut_only(self, name, values):
        config = se.yaml_report(name, values)['config']
        response = dsp_linter.analyze_chain_response(config)
        self.assertLessEqual(max(response['channels'][0]['magnitude_db']), 0.0)
        self.assertLessEqual(response['channels'][0]['peak_gain_db'], 0.0)
        for item in config['filters'].values():
            self.assertLessEqual(item['parameters'].get('gain', 0), 0)
            self.assertNotEqual(item['parameters'].get('type'), 'LinkwitzTransform')

    @cases(SETUPS)
    @unittest.skipUnless(CAMILLADSP, 'camilladsp is not here')
    def test_camilladsp_accepts_it(self, name, values):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'sub.yml')
            path.write_text(se.yaml_report(name, values)['camilladsp_yaml'], encoding='utf-8')
            done = subprocess.run([CAMILLADSP, '--check', str(path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    @cases({'free': ('free_space', 0), 'wall': ('half_space_wall', 0), 'floor': ('quarter_space_wall_floor', -4),
            'corner': ('eighth_space_corner', -7)})
    def test_room_gain_is_cut(self, placement, gain):
        shelf = analyze(SEALED, placement=placement)['config']['filters'].get('room_gain_tame')
        self.assertEqual(shelf['parameters']['gain'] if shelf else 0, gain)

    @cases(GOOD)
    def test_no_host_values(self, name):
        text = preset(name)['camilladsp_yaml']
        self.assertEqual(text.count('PLACEHOLDER'), 2)
        self.assertNotIn('/', text.replace('m/s', ''))

    def test_a_linter_refusal_is_a_failure(self):
        refused = {'ok': False, 'verdict': 'fail', 'violations': ['No.'], 'warnings': [], 'channels': []}
        with mock.patch.object(dsp_linter, 'lint_dsp_config', return_value=refused):
            report = analyze(PORTED)
        self.assertEqual(codes(report), {'DSP_LINT_FAIL'})
        self.assertIsNone(report['camilladsp_yaml'])
        self.assertIsNone(report['config'])


@expand
class Command(unittest.TestCase):
    @cases({f'{command}_{name}': (command, name) for command in ('analyze', 'excursion', 'emit-yaml')
            for name in STATUS})
    def test_presets(self, command, name):
        wanted = 1 if STATUS[name] == 'FAIL' else 0
        status, out, err = run(command, '--preset', name)
        self.assertEqual(status, wanted)
        self.assertEqual(bool(err), command == 'emit-yaml' and wanted == 1)
        self.assertTrue(out)
        if command == 'emit-yaml':
            self.assertEqual('pipeline:' in out, wanted == 0)
        else:
            self.assertIn(f'{name}: {STATUS[name]}', out)
        status, out, _ = run(command, '--preset', name, '--json')
        self.assertEqual((status, json.loads(out)['status']), (wanted, STATUS[name]))

    @cases(['analyze', 'excursion', 'emit-yaml'])
    def test_all(self, command):
        status, out, _ = run(command, '--all', '--json')
        found = json.loads(out)
        self.assertEqual((status, found['ok']), (1, False))
        self.assertEqual({item['preset']: item['status'] for item in found['reports']}, STATUS)
        self.assertEqual(run(command, '--all')[0], 1)

    def test_presets_command(self):
        for options in ((), ('--all',)):
            status, out, err = run('presets', *options)
            self.assertEqual((status, err), (0, ''))
            self.assertTrue(all(name in out for name in STATUS))
        self.assertEqual(set(json.loads(run('presets', '--json')[1])), set(STATUS))
        self.assertEqual(list(json.loads(run('presets', '--preset', 'compact_8in_bench_sub', '--json')[1])),
                         ['compact_8in_bench_sub'])

    def test_presets_command_reports_a_surprise(self):
        with mock.patch.dict(se.PRESETS['compact_8in_bench_sub'], xmax_mm=1.0):
            self.assertEqual(run('presets', '--all')[0], 1)

    def test_excursion_table(self):
        found = json.loads(run('excursion', '--preset', 'ported_15in_24hz_workshop', '--json', '--points', '5')[1])
        self.assertEqual(found['powers_watts'], [1.0, 125.0, 250.0, 500.0])
        self.assertEqual(len(found['table']), 5)
        for row in found['table']:
            self.assertAlmostEqual(row['excursion_mm'][3], 2 * row['excursion_mm'][1], 3)

    def test_input_file_and_precedence(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'sub.json')
            path.write_text(json.dumps(PORTED), encoding='utf-8')
            self.assertEqual(run('analyze', '--input', str(path))[0], 0)
            self.assertEqual(run('analyze', '--input', str(path), '--no-hpf')[0], 1)
            self.assertEqual(run('analyze', '--input', str(path), '--trim-db', '1')[0], 1)
            path.write_text('{"trim_db": -3}', encoding='utf-8')
            report = json.loads(run('analyze', '--preset', 'positive_boost_rejected_fail', '--input', str(path),
                                    '--json')[1])
            self.assertEqual((report['status'], report['inputs']['trim_db']), ('PASS', -3.0))
            for text in ('{"trim_db": true}', '{"trim_db": NaN}', '{"trim_db": 1e999}', '[]', '[' * 20, '{"x": 1}'):
                path.write_text(text, encoding='utf-8')
                status, out, err = run('emit-yaml', '--preset', 'compact_8in_bench_sub', '--input', str(path))
                self.assertEqual((status, out, err.count('\n')), (2, '', 1), text)

    @cases({f'{flag}_{value}': (flag, value) for flag in ('--fs-hz', '--trim-db', '--delay-ms', '--limiter-dbfs')
            for value in ('nan', 'inf', '-inf', 'true', 'x', '', '1e999')})
    def test_bad_numbers(self, flag, value):
        status, out, err = run('analyze', '--preset', 'ported_15in_24hz_workshop', f'{flag}={value}')
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith('error: ') and err.count('\n') == 1)

    @cases({'none': ((),), 'command': (('design',),), 'option': (('analyze', '--nope'),), 'nothing': (('analyze',),),
            'preset': (('analyze', '--preset', 'x'),), 'short': (('analyze', '--pre', 'x'),),
            'all_preset': (('analyze', '--all', '--preset', 'compact_8in_bench_sub'),),
            'all_value': (('analyze', '--all', '--fs-hz', '20'),), 'all_no_hpf': (('analyze', '--all', '--no-hpf'),),
            'all_input': (('excursion', '--all', '--input', 'x'),), 'points': (('analyze', '--all', '--points', '1'),),
            'hpf': (('analyze', '--preset', 'ported_15in_24hz_workshop', '--no-hpf', '--subsonic-hpf-hz', '20'),),
            'missing_file': (('analyze', '--input', '/nonexistent/x.json'),),
            'presets': (('presets', '--preset', 'x'),)})
    def test_wrong_use(self, argv):
        status, out, err = run(*argv)
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith('error: ') and err.count('\n') == 1, err)

    def test_json_error(self):
        status, out, _ = run('analyze', '--json', '--preset', 'x')
        self.assertEqual((status, json.loads(out)['code']), (2, 'invalid_argument'))

    @cases({'main': (('--help',),), **{name: ((name, '--help'),) for name in
                                       ('analyze', 'excursion', 'emit-yaml', 'presets')}})
    def test_help(self, argv):
        status, out, err = run(*argv)
        self.assertEqual((status, err), (0, ''))
        self.assertIn('Exit status', out)


@expand
class Adversarial(unittest.TestCase):
    @cases({'tiny_cabinet': ({'vas_liters': 2000.0, 'vb_liters': 1.0},),
            'small_cabinet': ({'vas_liters': 900.0, 'vb_liters': 2.0},),
            'high_tuning': ({'fs_hz': 5.0, 'fb_hz': 150.0, 'subsonic_hpf_hz': 105.0},)})
    def test_f3_and_peak_of_odd_cabinets(self, changes):
        made = box(PORTED, **changes)
        f3 = made.f3_hz()
        self.assertAlmostEqual(made.response_db(f3), -3.0103, 3)
        self.assertGreater(made.response_db(f3 * 1.05), -3.0103)
        highest = max(made.response_db(2 ** (step / 50)) for step in range(800))
        self.assertGreaterEqual(made.peak_db(), highest - 0.01)

    @cases(GOOD)
    def test_correlated_stereo_is_not_boosted(self, name):
        """The same signal at full scale on both inputs."""
        report = preset(name)
        mapping, = report['config']['mixers']['stereo_to_sub']['mapping']
        gains = [10 ** (source['gain'] / 20) for source in mapping['sources']]
        self.assertEqual([source['channel'] for source in mapping['sources']], [0, 1])
        self.assertLessEqual(sum(gains), 1.0)
        self.assertGreater(sum(gains), 0.99)                            # and hardly any level is lost

    @cases({'ported_15in': ('ported_15in_24hz_workshop', 121.7), 'ported_18in': ('ported_18in_pa_sub_35hz', 122.9),
            'sealed_12in': ('sealed_12in_garage_corner', 122.7)})
    def test_levels_are_plausible(self, name, wanted):
        """Large subwoofers reach about 115 to 125 dB at 1 m next to a surface."""
        report = preset(name)
        near = min(range(27), key=lambda index: abs(report['table'][index]['freq_hz'] - 71))
        self.assertAlmostEqual(report['table'][near]['max_clean_spl_db'], wanted, delta=0.1)
        self.assertTrue(80 < report['driver']['sensitivity_db'] < 100)
        practical = se.analyze(name, {'boundary_model': 'practical'})
        self.assertAlmostEqual(report['table'][near]['max_clean_spl_db'] - practical['table'][near]['max_clean_spl_db'],
                               report['boundary']['theoretical_db'] - report['boundary']['practical_db'], 2)

    @cases({f'{name}_{kind}': (name, kind) for name in GOOD for kind in se.HPF_TYPES})
    def test_rated_power_stays_within_xmax_from_10_hz(self, name, kind):
        setup = se.resolve_setup(name, {'hpf_type': kind})
        made = se.Box(setup)
        for step in range(1301):
            freq = 10 * 20 ** (step / 1300)
            moved = made.excursion_mm(freq, setup['pe_watts']) * se.highpass_gain(setup['subsonic_hpf_hz'], kind, freq)
            self.assertLessEqual(moved, setup['xmax_mm'])

    @cases([0.1, 0.5, 1.0, 6.0])
    def test_the_power_of_the_advice_is_enough(self, xmax):
        values = {**PORTED, 'xmax_mm': xmax}
        text = next(item['recommendation'] for item in se.analyze(values=values)['findings']
                    if item['code'] == 'OVER_EXCURSION_XMAX_FAIL')
        if 'the power to ' in text:
            watts = float(text.split('the power to ')[1].split(' W')[0])
            self.assertEqual(codes(se.analyze(values={**values, 'pe_watts': watts})), set())
        else:
            self.assertIn('even 1 W is too much', text)
            self.assertIn('OVER_EXCURSION_XMAX_FAIL', codes(se.analyze(values={**values, 'pe_watts': 1.0})))

    def test_warnings_go_into_the_yaml(self):
        self.assertIn('# WARN PORT_CHUFFING_VELOCITY_WARN: ', preset('port_chuffing_velocity_warn')['camilladsp_yaml'])
        self.assertNotIn('# WARN', preset('ported_15in_24hz_workshop')['camilladsp_yaml'])

    def test_control_characters_are_not_printed(self):
        with self.assertRaises(se.SubEnclosureError) as caught:
            se.resolve_setup(values={'a\x1b[31m\nb': 1})
        self.assertEqual(caught.exception.message, 'a?[31m b: is not a known field')


PASSING, FAILING = 'ported_15in_24hz_workshop', 'over_excursion_xmax_fail'


@expand
class Process(unittest.TestCase):
    ways = {'module': ('-m', 'garage_audio.sub_enclosure_engine'), 'file': (str(MODULE),)}

    @cases(['module', 'file'])
    def test_both_ways_to_start(self, way):
        for name, wanted in ((PASSING, 0), (FAILING, 1), ('x', 2)):
            done = subprocess.run([sys.executable, '-B', *self.ways[way], 'analyze', '--preset', name], cwd=ROOT,
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, wanted, done.stderr)
            self.assertNotIn('Traceback', done.stderr)

    def test_file_from_another_directory(self):
        done = subprocess.run([sys.executable, '-B', str(MODULE), 'analyze', '--input', '-'], cwd='/',
                              input=json.dumps(PORTED), capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))

    @cases({'help': (('--help',), 0), 'analyze_help': (('analyze', '--help'), 0), 'presets': (('presets',), 0),
            'pass': (('analyze', '--preset', PASSING), 0), 'fail': (('analyze', '--preset', FAILING), 1),
            'json_fail': (('analyze', '--preset', FAILING, '--json'), 1), 'all': (('analyze', '--all'), 1),
            'excursion': (('excursion', '--preset', FAILING), 1), 'yaml': (('emit-yaml', '--preset', PASSING), 0)})
    def test_closed_pipe_keeps_the_verdict(self, argv, wanted):
        """The reader is gone before anything is written, so that every write fails."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', str(MODULE), *argv], stdout=writer, stderr=subprocess.PIPE,
                                  timeout=60)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stderr), (wanted, b''))

    @cases({'yaml_fail': (('emit-yaml', '--preset', FAILING), 1), 'fail': (('analyze', '--preset', FAILING), 1),
            'pass': (('emit-yaml', '--preset', PASSING), 0), 'value': (('analyze', '--preset', 'x'), 2),
            'json_value': (('analyze', '--preset', 'x', '--json'), 2), 'usage': (('analyze', '--nope'), 2),
            'help': (('emit-yaml', '--help'), 0)})
    def test_closed_stderr_keeps_the_verdict(self, argv, wanted):
        for both in (True, False):
            reader, writer = os.pipe()
            os.close(reader)
            try:
                done = subprocess.run([sys.executable, '-B', str(MODULE), *argv], stderr=writer, timeout=60,
                                      stdout=writer if both else subprocess.DEVNULL)
            finally:
                os.close(writer)
            self.assertEqual(done.returncode, wanted, both)

    @unittest.skipUnless(shutil.which('sh'), 'needs sh')
    def test_missing_standard_streams(self):
        def shell(redirect, *argv):
            return subprocess.run(['sh', '-c', f'"$@" {redirect}', 'sh', sys.executable, '-B', str(MODULE), *argv],
                                  capture_output=True, text=True, timeout=60)
        done = shell('<&-', 'analyze', '--input', '-')
        self.assertEqual((done.returncode, done.stderr), (2, 'error: --input: the standard input is closed\n'))
        done = shell('2>&-', 'emit-yaml', '--preset', FAILING)
        self.assertEqual(done.returncode, 1)
        self.assertNotIn('error: ', done.stdout)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    @cases({'yaml': (('emit-yaml', '--preset', PASSING),), 'fail': (('analyze', '--preset', FAILING),),
            'help': (('--help',),)})
    def test_a_full_disk_is_an_error(self, argv):
        with open('/dev/full', 'w', encoding='utf-8') as full:
            done = subprocess.run([sys.executable, '-B', str(MODULE), *argv], stdout=full, stderr=subprocess.PIPE,
                                  text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1), done.stderr)
        self.assertTrue(done.stderr.startswith('error: cannot write the output: '))

    @unittest.skipUnless(shutil.which('bash') and shutil.which('head'), 'needs bash and head')
    @cases({'pass': (('analyze', '--preset', PASSING, '--points', '200', '--json'), 0),
            'fail': (('analyze', '--all', '--points', '200', '--json'), 1), 'help': (('analyze', '--help'), 0)})
    def test_head(self, argv, wanted):
        script = '"$@" | head -n 1 >/dev/null; exit "${PIPESTATUS[0]}"'
        done = subprocess.run(['bash', '-c', script, 'bash', sys.executable, '-B', str(MODULE), *argv],
                              capture_output=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (wanted, b''))

    def test_standard_library_only(self):
        tree = ast.parse(MODULE.read_text(encoding='utf-8'))
        names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))


class Documentation(unittest.TestCase):
    text = (ROOT / 'docs/sub-enclosure-engine.md').read_text(encoding='utf-8')

    def test_every_output_is_the_real_one(self):
        """Each command block that an output follows is run again; stdout comes before stderr."""
        prefix = 'python3 -m garage_audio.sub_enclosure_engine '
        found = re.findall(r'^```sh\n' + re.escape(prefix) + r'([^\n]+)\n```\n\n```(?:text|yaml)\n(.*?)^```$', self.text,
                           re.M | re.S)
        self.assertGreaterEqual(len(found), 7)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'my-sub.json')
            path.write_text(re.search(r'^```json\n(.*?)^```$', self.text, re.M | re.S)[1], encoding='utf-8')
            for command, wanted in found:
                with self.subTest(command):
                    _, out, err = run(*(str(path) if word == path.name else word for word in command.split()))
                    self.assertEqual(out + err, wanted)

    def test_it_names_every_preset_field_and_finding(self):
        source = MODULE.read_text(encoding='utf-8')
        for name in (*se.PRESETS, *se.FIELDS, *re.findall(r"'([A-Z_]+_(?:FAIL|WARN))'", source)):
            self.assertIn(f'`{name}`', self.text)


if __name__ == '__main__':
    unittest.main()
