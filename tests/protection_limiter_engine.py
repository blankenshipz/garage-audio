"""The protection limiter engine: excursion physics, ceilings, design, safety rules, CamillaDSP chain and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The excursion is worked out
here again in SI units from the coupled equations of cone and box, and the filters from their poles. Run it with
PYTHONPATH=. python3 -B tests/protection_limiter_engine.py.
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
from garage_audio import protection_limiter_engine as pl

MODULE = ROOT / 'garage_audio/protection_limiter_engine.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '80', 'list': [80],
               'huge': 10 ** 400}
SEALED = {'name': 'test sub', 'role': 'subwoofer', 'pe_rms_w': 200.0, 're_ohm': 3.5, 'z_nom_ohm': 4.0, 'xmax_mm': 12.0,
          'xmech_mm': 18.0, 'sd_cm2': 330.0, 'fs_hz': 30.0, 'qts': 0.45, 'vas_l': 40.0, 'enclosure_type': 'sealed',
          'vb_l': 20.0, 'dac_max_vrms': 2.0, 'amp_gain_db': 20.0, 'amp_rated_watts': 400.0}
PORTED = {**SEALED, 'enclosure_type': 'ported', 'vb_l': 50.0, 'fb_hz': 32.0, 'hpf_hz': 26.0}
BAFFLE = {**SEALED, 'enclosure_type': 'open_baffle', 'vb_l': None}
TWEETER = {'name': 'test tweeter', 'role': 'tweeter', 'pe_rms_w': 20.0, 're_ohm': 5.0, 'z_nom_ohm': 6.0,
           'xmax_mm': 0.4, 'sd_cm2': 7.0, 'fs_hz': 1000.0, 'qts': 0.9, 'vas_l': 0.01, 'enclosure_type': 'sealed',
           'vb_l': 0.05, 'dac_max_vrms': 2.0, 'amp_gain_db': 14.0, 'amp_rated_watts': 50.0, 'hpf_hz': 2500.0}
BOXES = {'sealed': SEALED, 'ported': PORTED, 'open_baffle': BAFFLE}
VERDICTS = {'ported-12in-garage-sub': 'PASS', 'sealed-10in-workbench-sub': 'PASS', 'biamp-dome-tweeter-safe': 'PASS',
            'overpowered-amp-needs-trim': 'WARN', 'low-tuned-sub-near-xmax': 'WARN', 'unprotected-ported-sub': 'FAIL',
            'unprotected-tweeter-500hz': 'FAIL', 'unsafe-limiter-and-playcap': 'FAIL'}
CODES = {'ported-12in-garage-sub': set(), 'sealed-10in-workbench-sub': set(), 'biamp-dome-tweeter-safe': set(),
         'overpowered-amp-needs-trim': {'AMP_HEADROOM_EXCESS', 'EXCURSION_NEAR_XMAX'},
         'low-tuned-sub-near-xmax': {'EXCURSION_NEAR_XMAX'},
         'unprotected-ported-sub': {'UNPROTECTED_PORTED_SUB', 'EXCURSION_OVER_XMECH'},
         'unprotected-tweeter-500hz': {'UNPROTECTED_TWEETER_HPF'},
         'unsafe-limiter-and-playcap': {'UNSAFE_LIMITER_CEILING', 'PLAY_CAP_EXCEEDED'}}
# Custom setups for what has to hold for every design.
CUSTOM = {
    'sealed': SEALED, 'ported': PORTED, 'open_baffle': BAFFLE, 'tweeter': TWEETER,
    'sealed_hot': {**SEALED, 'amp_gain_db': 40.0}, 'ported_hot': {**PORTED, 'amp_gain_db': 40.0},
    'baffle_hot': {**BAFFLE, 'amp_gain_db': 40.0}, 'tweeter_hot': {**TWEETER, 'amp_gain_db': 45.0},
    'ported_excursion_limited': {**PORTED, 'amp_gain_db': 27.0, 'pe_rms_w': 2000.0, 'amp_rated_watts': 2000.0},
    'ported_order_2': {**PORTED, 'hpf_order': 2, 'amp_gain_db': 26.0},
    'ported_lr4': {**PORTED, 'hpf_type': 'linkwitz_riley', 'amp_gain_db': 26.0},
    'ported_no_hpf': {**PORTED, 'hpf_hz': None, 'amp_gain_db': 26.0},
    'ported_low_hpf': {**PORTED, 'hpf_hz': 12.0, 'amp_gain_db': 26.0},
    'ported_low_tuning': {**PORTED, 'fb_hz': 18.0, 'hpf_hz': 16.0}, 'tweeter_no_hpf': {**TWEETER, 'hpf_hz': None},
    'tweeter_order_1': {**TWEETER, 'hpf_order': 1}, 'sealed_hpf': {**SEALED, 'hpf_hz': 25.0, 'amp_gain_db': 32.0},
    'sealed_stated_trim': {**SEALED, 'digital_trim_db': -3.25}, 'woofer': {**SEALED, 'role': 'woofer'},
    'fullrange_ported': {**PORTED, 'role': 'fullrange', 'fb_hz': 60.0, 'hpf_hz': 50.0},
    'quiet': {**SEALED, 'amp_gain_db': 0.0}, 'absurd': {**SEALED, 'dac_max_vrms': 20.0, 'amp_gain_db': 60.0}}
REPORT_KEYS = {'thermal_ceiling_dbfs', 'max_excursion_mm', 'worst_case_freq_hz', 'xmax_margin_db', 'xmech_margin_db',
               'excursion_ceiling_dbfs', 'required_ceiling_dbfs', 'recommended_limiter_dbfs', 'clip_limit_dbfs',
               'recommended_digital_trim_db', 'recommended_amp_gain_reduction_db', 'recommended_subsonic_hpf_hz',
               'attack_ms', 'release_ms', 'dsp_lint_ok', 'dsp_lint_verdict', 'camilladsp_yaml', 'findings', 'verdict'}


def setup(base=SEALED, /, **values):
    return pl.setup_from_dict({**base, **values})


def design(base=SEALED, /, **values):
    return pl.design_protection_limiter({**base, **values})


def codes(report):
    return {item.code for item in report.findings}


def si_excursion_mm(item, freq, v_rms):
    """The peak excursion from force and flow balance, by Cramer's rule."""
    s, sd, ws = 2j * math.pi * freq, item.sd_cm2 / 1e4, 2 * math.pi * item.fs_hz
    stiffness = 1.204 * 343.0 ** 2 * sd ** 2 / (item.vas_l / 1000)
    mass = stiffness / ws ** 2
    bl = math.sqrt(ws * mass * item.re_ohm / item.qts)
    cone = s * s * mass + s * bl ** 2 / item.re_ohm + stiffness
    force = bl * v_rms * math.sqrt(2) / item.re_ohm
    if item.enclosure_type == 'open_baffle':
        return abs(force / cone) * 1000
    air = item.vb_l / 1000 / (1.204 * 343.0 ** 2)
    leak = s * air
    if item.enclosure_type == 'ported':
        wb = 2 * math.pi * item.fb_hz
        leak += wb * air / 7 + wb ** 2 * air / s
    # cone * x + sd * p = force and -s * sd * x + leak * p = 0
    return abs(force * leak / (cone * leak + s * sd * sd)) * 1000


def pole_highpass(freq, corner, order):
    """A Butterworth high-pass from its poles."""
    s, gain = 1j * freq / corner, 1
    for index in range(order):
        gain *= s / (s - cmath.exp(1j * math.pi * (2 * index + order + 1) / (2 * order)))
    return abs(gain)


def parse_yaml(text):
    """The subset of YAML that the engine writes: nested maps, flow lists and one list of steps."""
    def scalar(value):
        if value.startswith('['):
            return [scalar(part.strip()) for part in value[1:-1].split(',')]
        if value in ('true', 'false'):
            return value == 'true'
        for kind in (int, float):
            with contextlib.suppress(ValueError):
                return kind(value)
        return value

    root, step = {}, None
    stack = [(-1, root)]
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        if line == 'pipeline:':
            root['pipeline'] = []
            continue
        if 'pipeline' in root:
            if line.startswith('  - '):
                step = {}
                root['pipeline'].append(step)
            key, value = line[4:].split(': ')
            step[key] = scalar(value)
            continue
        indent, (key, _, value) = len(line) - len(line.lstrip()), line.strip().partition(':')
        while stack[-1][0] >= indent:
            stack.pop()
        if value.strip():
            stack[-1][1][key] = scalar(value.strip())
        else:
            stack[-1][1][key] = {}
            stack.append((indent, stack[-1][1][key]))
    return root


class Case(unittest.TestCase):
    def refused(self, name, function, /, *args, **kwargs):
        with self.assertRaises(pl.ProtectionLimiterError) as caught:
            function(*args, **kwargs)
        self.assertTrue(caught.exception.message.startswith(name), caught.exception.message)
        return caught.exception

    def close(self, found, wanted, rel=1e-9):
        self.assertTrue(math.isclose(found, wanted, rel_tol=rel, abs_tol=1e-12), f'{found} is not {wanted}')


def add(case, name, function, *args):
    """One generated test method."""
    name = 'test_' + re.sub(r'\W+', '_', name)
    if hasattr(case, name):
        raise AssertionError(f'{name} is there twice')
    setattr(case, name, lambda self: function(self, *args))


class GridTests(Case):
    GRID = pl.frequency_grid()

    def test_ends(self):
        self.assertEqual((self.GRID[0], self.GRID[-1]), (15.0, 200.0))

    def test_twelfth_octaves(self):
        for low, high in zip(self.GRID[:-2], self.GRID[1:-1]):
            self.close(high / low, 2 ** (1 / 12))

    def test_last_step_is_not_longer(self):
        self.assertTrue(1 < self.GRID[-1] / self.GRID[-2] <= 2 ** (1 / 12))

    def test_count_and_determinism(self):
        self.assertEqual(len(self.GRID), 46)
        self.assertEqual(self.GRID, pl.frequency_grid())

    def test_the_report_uses_it(self):
        self.assertEqual(tuple(freq for freq, _ in design().excursion_sweep), self.GRID)


class PhysicsTests(Case):
    def test_realistic_size(self):
        """10 and 12 inch subwoofers at 20 V: millimetres, and not micrometres or metres."""
        for base in BOXES.values():
            reach = max(pl.excursion_mm(setup(base), freq, 20) for freq in pl.frequency_grid())
            self.assertTrue(3 < reach < 60, reach)

    def test_tweeter_size(self):
        self.assertTrue(0.01 < pl.excursion_mm(setup(TWEETER), 1000, 5) < 2)

    def test_static_displacement_by_hand(self):
        # Cms = 0.04 / (1.204 * 343^2 * 0.033^2) = 2.5931e-4 m/N; sqrt(Cms / (2 pi 30 * 0.45 * 3.5)) = 0.93456 mm/V
        self.assertAlmostEqual(pl.static_displacement_mm(setup(), 1), 0.93456 * math.sqrt(2), 3)

    def test_linear_in_voltage(self):
        self.close(pl.excursion_mm(setup(), 40, 20), 2 * pl.excursion_mm(setup(), 40, 10))

    def test_no_voltage(self):
        self.assertEqual(pl.excursion_mm(setup(), 40, 0), 0)

    def test_transfer_towards_dc(self):
        self.close(abs(pl.displacement_transfer(setup(BAFFLE), 0.01)), 1, 1e-3)
        self.close(abs(pl.displacement_transfer(setup(), 0.01)), 1 / 3, 1e-3)
        self.close(abs(pl.displacement_transfer(setup(PORTED), 0.01)), 1, 1e-3)

    def test_falls_with_12_db_per_octave_at_the_top(self):
        for base in BOXES.values():
            ratio = pl.excursion_mm(setup(base), 2000, 10) / pl.excursion_mm(setup(base), 4000, 10)
            self.close(ratio, 4, 0.01)

    def test_sealed_is_a_second_order_lowpass_at_fc(self):
        alpha = 2.0
        fc, qtc = 30 * math.sqrt(1 + alpha), 0.45 * math.sqrt(1 + alpha)
        for freq in pl.frequency_grid():
            s = 1j * freq / fc
            self.close(abs(pl.displacement_transfer(setup(), freq)), abs(1 / (s * s + s / qtc + 1)) / (1 + alpha))

    def test_sealed_at_fc_is_qtc(self):
        fc = 30 * math.sqrt(3)
        self.close(abs(pl.displacement_transfer(setup(), fc)), 0.45 * math.sqrt(3) / 3)

    def test_open_baffle_at_fs_is_qts(self):
        self.close(abs(pl.displacement_transfer(setup(BAFFLE), 30)), 0.45)

    def test_a_smaller_box_is_stiffer(self):
        found = [pl.excursion_mm(setup(vb_l=size), 15, 10) for size in (5, 10, 20, 40, 80)]
        self.assertEqual(found, sorted(found))

    def test_a_huge_sealed_box_is_free_air(self):
        for freq in (15, 30, 60):
            self.close(pl.excursion_mm(setup(vb_l=1e5), freq, 10), pl.excursion_mm(setup(BAFFLE), freq, 10), 1e-3)

    def test_open_baffle_ignores_the_volume(self):
        self.assertEqual(pl.excursion_mm(setup(BAFFLE, vb_l=10), 30, 10), pl.excursion_mm(setup(BAFFLE), 30, 10))

    def test_ported_well_above_the_tuning_is_sealed(self):
        self.close(pl.excursion_mm(setup(PORTED), 1000, 10), pl.excursion_mm(setup(vb_l=50), 1000, 10), 1e-3)

    def test_ported_unloads_below_the_tuning(self):
        """At a quarter of the tuning the box hardly holds the cone, while the sealed one does."""
        item, sealed = setup(PORTED, vb_l=20, fb_hz=60), setup(vb_l=20)
        self.close(pl.excursion_mm(item, 15, 10), pl.excursion_mm(setup(BAFFLE), 15, 10), 0.15)
        self.assertGreater(pl.excursion_mm(item, 15, 10), 1.5 * pl.excursion_mm(sealed, 15, 10))

    def test_ported_rises_steadily_below_the_tuning(self):
        found = [pl.excursion_mm(setup(PORTED), freq, 10) for freq in (32, 28, 25, 22, 19, 16)]
        self.assertEqual(found, sorted(found))

    def test_notch_is_finite(self):
        # At fb, B = alpha * j * QL, so |1 / (1 - r^2 + j (r / Qts + alpha QL))| with r = fb / fs.
        r = 32 / 30
        self.close(abs(pl.displacement_transfer(setup(PORTED), 32)),
                   1 / math.hypot(1 - r * r, r / 0.45 + 0.8 * 7))

    def test_a_highpass_only_attenuates(self):
        hpf, item = pl.HighPass(26.0), setup(PORTED)
        for freq in pl.frequency_grid():
            self.close(pl.excursion_mm(item, freq, 10, hpf),
                       pl.excursion_mm(item, freq, 10) * pl.hpf_magnitude(freq, 26))

    def test_bad_arguments(self):
        for value in NOT_NUMBERS.values():
            self.refused('freq_hz', pl.displacement_transfer, setup(), value)
            self.refused('v_rms', pl.static_displacement_mm, setup(), value)
        self.refused('freq_hz', pl.displacement_transfer, setup(), 0)
        self.refused('v_rms', pl.static_displacement_mm, setup(), -1)


def _against_si(self, base, freq):
    item = setup(base)
    self.close(pl.excursion_mm(item, freq, 17.0), si_excursion_mm(item, freq, 17.0))


def _notch(self, tuning):
    item = setup(PORTED, fb_hz=tuning, hpf_hz=None)
    grid = [tuning * 2 ** (step / 48) for step in range(-48, 49)]
    found = [pl.excursion_mm(item, freq, 10) for freq in grid]
    lowest = grid[found.index(min(found[24:73]))]
    self.assertLess(abs(math.log2(lowest / tuning)), 1 / 6)
    self.assertLess(pl.excursion_mm(item, tuning, 10), 0.5 * pl.excursion_mm(setup(vb_l=50), tuning, 10))


for _name, _base in BOXES.items():
    for _freq in (15, 18, 22, 26, 32, 40, 55, 80, 120, 200):
        add(PhysicsTests, f'{_name}_against_si_at_{_freq}', _against_si, _base, _freq)
for _tuning in (20, 25, 30, 35, 45, 60):
    add(PhysicsTests, f'minimum_near_tuning_{_tuning}', _notch, _tuning)


class HighPassTests(Case):
    def test_corner_levels(self):
        for order in (1, 2, 4):
            self.close(pl.hpf_magnitude(40, 40, order), math.sqrt(0.5))
        self.close(pl.hpf_magnitude(40, 40, 4, 'linkwitz_riley'), 0.5)

    def test_lr4_is_two_second_order_butterworths(self):
        for freq in (10, 30, 80, 200):
            self.close(pl.hpf_magnitude(freq, 40, 4, 'linkwitz_riley'), pole_highpass(freq, 40, 2) ** 2)

    def test_default_is_bw4(self):
        self.assertEqual(pl.hpf_magnitude(20, 30), pl.hpf_magnitude(20, 30, 4, 'butterworth'))

    def test_bad_arguments(self):
        for order in (0, 3, 6, 8, True, 4.0, '4', None):
            self.refused('hpf_order', pl.hpf_magnitude, 20, 30, order)
        self.refused('hpf_order', pl.hpf_magnitude, 20, 30, 2, 'linkwitz_riley')
        self.refused('hpf_type', pl.hpf_magnitude, 20, 30, 4, 'bessel')
        self.refused('hpf_hz', pl.hpf_magnitude, 20, 0)
        self.refused('freq_hz', pl.hpf_magnitude, 0, 20)

    def test_against_the_linter(self):
        """The digital filters of CamillaDSP do the same in the bass."""
        for kind in pl.HPF_TYPES:
            config = pl.build_camilladsp_config(-1.0, 0.0, pl.HighPass(26.0, 4, kind))
            freqs = [15.0, 20.0, 26.0, 40.0, 100.0]
            found = dsp_linter.analyze_chain_response(config, frequencies_hz=freqs)['channels'][0]['magnitude_db']
            for freq, level in zip(freqs, found):
                self.assertAlmostEqual(level, 20 * math.log10(pl.hpf_magnitude(freq, 26, 4, kind)), 2)


def _against_poles(self, order, ratio):
    self.close(pl.hpf_magnitude(40 * ratio, 40, order), pole_highpass(40 * ratio, 40, order))


def _slope(self, order, kind):
    fall = 20 * math.log10(pl.hpf_magnitude(2, 100, order, kind) / pl.hpf_magnitude(1, 100, order, kind))
    self.assertAlmostEqual(fall, 6.02 * order, 1)


def _passband(self, order, kind):
    self.close(pl.hpf_magnitude(1e6, 100, order, kind), 1, 1e-6)
    found = [pl.hpf_magnitude(freq, 100, order, kind) for freq in range(10, 1000, 10)]
    self.assertEqual(found, sorted(found))
    self.assertLess(max(found), 1)


for _order in (1, 2, 4):
    for _ratio in (0.25, 0.5, 0.9, 1.5, 4):
        add(HighPassTests, f'butterworth_{_order}_against_poles_{_ratio}', _against_poles, _order, _ratio)
for _order, _kind in ((1, 'butterworth'), (2, 'butterworth'), (4, 'butterworth'), (4, 'linkwitz_riley')):
    add(HighPassTests, f'slope_{_kind}_{_order}', _slope, _order, _kind)
    add(HighPassTests, f'passband_{_kind}_{_order}', _passband, _order, _kind)


class VoltageTests(Case):
    def test_full_scale(self):
        self.close(pl.full_scale_voltage(2, 20), 20)
        self.close(pl.full_scale_voltage(1.5, 0), 1.5)

    def test_by_hand(self):
        # 100 W at 4 ohm are 20 V, exactly the full scale; 25 W are half of it.
        self.close(pl.thermal_ceiling_dbfs(100, 4, 500, 2, 20), 0)
        self.assertAlmostEqual(pl.thermal_ceiling_dbfs(25, 4, 500, 2, 20), -6.0206, 4)

    def test_smaller_power_counts(self):
        self.assertEqual(pl.thermal_ceiling_dbfs(100, 4, 50, 2, 20), pl.thermal_ceiling_dbfs(50, 4, 100, 2, 20))

    def test_limited_by(self):
        self.assertEqual(design(amp_rated_watts=400).thermal_limited_by, 'driver')
        self.assertEqual(design(amp_rated_watts=100).thermal_limited_by, 'amplifier')

    def test_report_voltages(self):
        report = design(amp_rated_watts=100)
        self.close(report.v_thermal_rms, math.sqrt(800))
        self.close(report.v_amp_clip_rms, 20)
        self.close(report.v_safe_rms, 20)
        self.close(report.v_full_scale_rms, 20)

    def test_more_gain_lowers_the_ceiling_by_as_much(self):
        low, high = (design(amp_gain_db=gain).thermal_ceiling_dbfs for gain in (20, 27))
        self.assertAlmostEqual(low - high, 7)

    def test_the_trim_does_not_change_the_ceilings(self):
        plain, trimmed = design(), design(digital_trim_db=-6)
        for name in ('thermal_ceiling_dbfs', 'excursion_ceiling_dbfs', 'required_ceiling_dbfs'):
            self.assertEqual(getattr(plain, name), getattr(trimmed, name))

    def test_trim_and_limiter_are_not_added(self):
        """The limiter comes last: a trim of -6 dB before a limiter at -6 dBFS still lets -6 dBFS through."""
        for limiter, trim, level in ((-6, -6, -6), (-6, 0, -6), (-1, -8, -8), (-8, -1, -8)):
            report = design(limiter_dbfs=limiter, digital_trim_db=trim)
            self.assertEqual(report.drive_level_dbfs, level)
            self.close(report.v_drive_rms, 20 * 10 ** (level / 20))

    def test_bad_arguments(self):
        good = (100, 4, 500, 2, 20)
        names = ('pe_rms_w', 'z_nom_ohm', 'amp_rated_watts', 'dac_max_vrms', 'amp_gain_db')
        for index, name in enumerate(names):
            for value in (*NOT_NUMBERS.values(), -1):
                self.refused(name, pl.thermal_ceiling_dbfs, *good[:index], value, *good[index + 1:])


def _thermal(self, power, ohm, amp, gain):
    wanted = 20 * math.log10(math.sqrt(min(power, amp) * ohm) / (2 * 10 ** (gain / 20)))
    self.close(pl.thermal_ceiling_dbfs(power, ohm, amp, 2, gain), wanted)


for _power in (50, 300):
    for _ohm in (4, 8):
        for _amp in (100, 800):
            for _gain in (14, 32):
                add(VoltageTests, f'ceiling_{_power}w_{_ohm}ohm_{_amp}w_{_gain}db', _thermal, _power, _ohm, _amp, _gain)


class SetupTests(Case):
    def test_defaults(self):
        item = setup(xmech_mm=None)
        self.assertEqual((item.xmech_mm, item.digital_trim_db, item.limiter_dbfs, item.play_cap_minutes),
                         (15.0, 0.0, None, 180.0))
        self.assertEqual((item.hpf_hz, item.hpf_order, item.hpf_type, item.hpf), (None, None, None, None))

    def test_highpass_defaults(self):
        self.assertEqual((setup(PORTED).hpf_order, setup(PORTED).hpf_type), (4, 'butterworth'))
        self.assertEqual((setup(TWEETER).hpf_order, setup(TWEETER).hpf_type), (4, 'linkwitz_riley'))
        self.assertEqual(setup(TWEETER, hpf_order=2).hpf_type, 'butterworth')

    def test_highpass_fields_without_one(self):
        self.assertIsNone(setup(hpf_order=4, hpf_type='butterworth').hpf)

    def test_ints_become_floats(self):
        self.assertIs(type(setup(pe_rms_w=200).pe_rms_w), float)

    def test_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            setup().qts = 1

    def test_round_trip(self):
        for base in (SEALED, PORTED, BAFFLE, TWEETER):
            self.assertEqual(pl.setup_from_dict(setup(base).to_dict()), setup(base))

    def test_box_rules(self):
        self.refused('vb_l', setup, vb_l=None)
        self.refused('vb_l', setup, PORTED, vb_l=None)
        self.refused('fb_hz', setup, PORTED, fb_hz=None)
        self.refused('fb_hz', setup, fb_hz=30)
        self.refused('fb_hz', setup, BAFFLE, fb_hz=30)

    def test_xmech_below_xmax(self):
        self.refused('xmech_mm', setup, xmech_mm=11.9)
        self.assertEqual(setup(xmech_mm=12).xmech_mm, 12)

    def test_bad_order_and_type(self):
        for value in (0, 3, 8, -2, True, 2.0, '4', NAN):
            self.refused('hpf_order', setup, PORTED, hpf_order=value)
        for value in ('LR4', '', 4, True, []):
            self.refused('hpf_type', setup, PORTED, hpf_type=value)
        self.refused('hpf_order', setup, PORTED, hpf_order=2, hpf_type='linkwitz_riley')

    def test_bad_names(self):
        for value in ('', '  ', 'two\nlines', 'x' * 81, 5, True, ['a'], '\x1b[31m'):
            self.refused('name', setup, name=value)

    def test_bad_choices(self):
        for value in ('', 'Tweeter', 'horn', 1, True, []):
            self.refused('role', setup, role=value)
            self.refused('enclosure_type', setup, enclosure_type=value)

    def test_unknown_field(self):
        self.assertEqual(self.refused("'boost_db'", setup, boost_db=3).code, 'unknown_field')

    def test_not_an_object(self):
        for value in (None, [], 'x', 5):
            self.refused('setup', pl.setup_from_dict, value)
        self.refused('setup', pl.design_protection_limiter, [])

    def test_error_is_a_value_error(self):
        error = self.refused('qts', setup, qts=0)
        self.assertIsInstance(error, ValueError)
        self.assertEqual(pl.error_payload(error), {'code': 'invalid_argument', 'message': error.message})


def _bad_number(self, name, value):
    self.refused(name, setup, PORTED, **{name: value})


def _bad_range(self, name):
    low, high, _ = pl.LIMITS[name]
    self.refused(name, setup, PORTED, **{name: math.nextafter(low, -INF)})
    self.refused(name, setup, PORTED, **{name: math.nextafter(high, INF)})


def _zero_or_less(self, name):
    for value in (0, 0.0, -1, -0.5):
        self.refused(name, setup, PORTED, **{name: value})


def _required(self, name):
    self.assertEqual(self.refused(name, setup, **{name: None}).code, 'missing_field')


for _name in pl.LIMITS:
    for _label, _value in NOT_NUMBERS.items():
        add(SetupTests, f'{_name}_refuses_{_label}', _bad_number, _name, _value)
    add(SetupTests, f'{_name}_range', _bad_range, _name)
    if _name not in ('amp_gain_db', 'digital_trim_db', 'limiter_dbfs'):
        add(SetupTests, f'{_name}_must_be_positive', _zero_or_less, _name)
for _name in ('name', 'role', 'pe_rms_w', 're_ohm', 'z_nom_ohm', 'xmax_mm', 'sd_cm2', 'fs_hz', 'qts', 'vas_l',
              'enclosure_type', 'dac_max_vrms', 'amp_gain_db', 'amp_rated_watts'):
    add(SetupTests, f'{_name}_is_required', _required, _name)


class DesignTests(Case):
    def test_thermal_limited(self):
        report = design(pe_rms_w=50)
        self.assertEqual(report.limited_by, 'thermal')
        self.assertEqual(report.recommended_limiter_dbfs, -3.1)          # sqrt(200) V of 20 V are -3.01 dBFS

    def test_excursion_limited(self):
        report = design(xmax_mm=5, amp_rated_watts=400)
        self.assertEqual(report.limited_by, 'excursion')
        self.assertEqual(report.required_ceiling_dbfs, report.excursion_ceiling_dbfs)

    def test_headroom_limited(self):
        report = design(amp_gain_db=0)
        self.assertEqual((report.limited_by, report.required_ceiling_dbfs, report.recommended_limiter_dbfs),
                         ('headroom', -0.1, -0.1))

    def test_excursion_ceiling_reaches_xmax_exactly(self):
        for base in BOXES.values():
            report, item = design(base), setup(base)
            volts = report.v_full_scale_rms * 10 ** (report.excursion_ceiling_dbfs / 20)
            self.close(max(pl.excursion_mm(item, freq, volts, item.hpf) for freq in pl.frequency_grid()), 12)

    def test_margins(self):
        report = design()
        self.close(report.xmax_margin_db, 20 * math.log10(12 / report.max_excursion_mm))
        self.close(report.xmech_margin_db, 20 * math.log10(18 / report.max_excursion_mm))

    def test_worst_case_is_that_of_the_sweep(self):
        report = design(PORTED)
        self.assertIn((report.worst_case_freq_hz, report.max_excursion_mm), report.excursion_sweep)
        self.assertEqual(report.max_excursion_mm, max(value for _, value in report.excursion_sweep))

    def test_deep_attenuation(self):
        report = design(amp_gain_db=40, xmax_mm=40, xmech_mm=50)         # 28.28 V of 200 V: -16.99 dBFS
        self.assertAlmostEqual(report.required_ceiling_dbfs, -16.9897, 4)
        self.assertEqual((report.recommended_limiter_dbfs, report.recommended_digital_trim_db,
                          report.recommended_amp_gain_reduction_db), (-12.0, -17.0, 5.0))
        self.assertIn('AMP_HEADROOM_EXCESS', codes(report))
        self.assertEqual(report.verdict, 'WARN')

    def test_following_the_amplifier_advice_removes_the_warning(self):
        first = design(amp_gain_db=40, xmax_mm=40, xmech_mm=50)
        gain = 40 - first.recommended_amp_gain_reduction_db
        second = design(amp_gain_db=gain, xmax_mm=40, xmech_mm=50)
        self.assertEqual(second.verdict, 'PASS')
        self.assertEqual((second.recommended_limiter_dbfs, second.recommended_digital_trim_db), (-12.0, 0.0))

    def test_no_amplifier_advice_above_the_lowest_limiter(self):
        self.assertEqual(design().recommended_amp_gain_reduction_db, 0)

    def test_a_limiter_alone_does_not_hold_what_the_highpass_lowered(self):
        """Excursion-limited and ported: without a trim the loud bass passes the limiter at the plain ceiling."""
        base = CUSTOM['ported_excursion_limited']
        report = design(base)
        self.assertEqual(report.limited_by, 'excursion')
        self.assertGreater(report.required_ceiling_dbfs, -12)
        self.assertIn('NEEDS_TRIM_OR_GAIN_REDUCTION', codes(report))
        self.assertEqual(report.recommended_digital_trim_db, report.recommended_limiter_dbfs)
        alone = design(base, limiter_dbfs=report.recommended_limiter_dbfs)
        self.assertGreater(alone.max_excursion_mm, 12)
        self.assertEqual(alone.verdict, 'FAIL')

    def test_sealed_without_a_highpass_needs_no_trim(self):
        report = design(xmax_mm=5)
        self.assertEqual(report.recommended_digital_trim_db, 0)
        self.assertEqual(codes(report), {'EXCURSION_NEAR_XMAX'})

    def test_sweep_level_behind_the_limiter(self):
        item = setup(PORTED, limiter_dbfs=-6, digital_trim_db=-2)
        for freq, reach in pl.design_protection_limiter(item).excursion_sweep:
            level = min(10 ** -0.3, 10 ** -0.1 * pl.hpf_magnitude(freq, 26))
            self.close(reach, pl.excursion_mm(item, freq, 20 * level))

    def test_a_stated_trim_is_kept(self):
        self.assertEqual(design(digital_trim_db=-6).recommended_digital_trim_db, -6)

    def test_a_stated_trim_is_rounded_down(self):
        self.assertEqual(design(digital_trim_db=-3.25).recommended_digital_trim_db, -3.3)

    def test_judged_drive(self):
        self.assertEqual(design().drive_basis, 'recommended_limiter')
        report = design(limiter_dbfs=-4, digital_trim_db=-1)
        self.assertEqual((report.drive_basis, report.drive_limiter_dbfs, report.drive_trim_db),
                         ('configured_limiter', -4, -1))

    def test_configured_over_the_thermal_limit(self):
        report = design(limiter_dbfs=-1, pe_rms_w=50, amp_rated_watts=400)
        self.assertIn('THERMAL_OVERLOAD', codes(report))
        self.assertEqual(report.verdict, 'FAIL')

    def test_configured_over_the_amplifier(self):
        report = design(limiter_dbfs=-1, amp_rated_watts=50, xmax_mm=30, xmech_mm=40)
        self.assertEqual(codes(report), {'AMP_CLIPPING'})
        self.assertEqual(report.verdict, 'WARN')

    def test_configured_over_xmax_and_xmech(self):
        reach = design(limiter_dbfs=-1).max_excursion_mm
        for xmax, xmech, code in ((reach * 0.9, reach * 1.1, 'EXCURSION_OVER_XMAX'),
                                  (reach * 0.8, reach * 0.9, 'EXCURSION_OVER_XMECH')):
            report = design(limiter_dbfs=-1, xmax_mm=xmax, xmech_mm=xmech)
            self.assertEqual((codes(report), report.verdict), ({code}, 'FAIL'))

    def test_near_xmax_limit(self):
        reach = design(limiter_dbfs=-1).max_excursion_mm
        for margin, wanted in ((0.01, {'EXCURSION_NEAR_XMAX'}), (1.49, {'EXCURSION_NEAR_XMAX'}), (1.51, set())):
            self.assertEqual(codes(design(limiter_dbfs=-1, xmax_mm=reach * 10 ** (margin / 20), xmech_mm=30)), wanted)

    def test_applying_the_design_never_fails(self):
        for base in (SEALED, PORTED, BAFFLE, TWEETER, *(CUSTOM[name] for name in CUSTOM if '_hot' in name)):
            first = design(base)
            second = design(base, limiter_dbfs=first.recommended_limiter_dbfs,
                            digital_trim_db=first.recommended_digital_trim_db)
            self.assertNotEqual(second.verdict, 'FAIL', codes(second))
            self.close(second.max_excursion_mm, first.max_excursion_mm)

    def test_highpass_advice(self):
        for tuning, wanted in ((32, 25.6), (40, 32), (22.5, 18), (20, 18), (60, 48)):
            found = pl.recommend_highpass(setup(PORTED, fb_hz=tuning))
            self.assertEqual((found.freq_hz, found.order, found.kind), (wanted, 4, 'butterworth'))
        for stated, wanted in ((None, 2000), (500, 2000), (799.9, 2000), (800, 800), (3000, 3000)):
            found = pl.recommend_highpass(setup(TWEETER, hpf_hz=stated))
            self.assertEqual((found.freq_hz, found.order, found.kind), (wanted, 4, 'linkwitz_riley'))
        self.assertTrue(design(PORTED).recommended_subsonic_hpf_required)
        self.assertFalse(design().recommended_subsonic_hpf_required)
        self.assertFalse(design(BAFFLE).recommended_subsonic_hpf_required)

    def test_times(self):
        report = design(PORTED, hpf_hz=25)
        self.assertEqual((report.attack_ms, report.release_ms), (10, 320))
        report = design(TWEETER)
        self.assertEqual((report.attack_ms, report.release_ms), (0.5, 50))

    def test_arguments(self):
        by_dict = design().to_dict()
        self.assertEqual(pl.design_protection_limiter(setup()).to_dict(), by_dict)
        self.assertEqual(pl.design_protection_limiter(**SEALED).to_dict(), by_dict)
        self.assertEqual(pl.design_protection_limiter(setup(), pe_rms_w=50).setup.pe_rms_w, 50)
        self.assertIsNone(pl.design_protection_limiter(setup(limiter_dbfs=-3), limiter_dbfs=None).setup.limiter_dbfs)
        self.refused('preset', pl.design_protection_limiter, setup(), preset='ported-12in-garage-sub')
        self.refused('name', pl.design_protection_limiter)

    def test_the_input_is_not_changed(self):
        base = dict(PORTED)
        pl.design_protection_limiter(base, amp_gain_db=3)
        self.assertEqual(base, PORTED)

    def test_absurd_attenuation_is_refused(self):
        self.refused('amp_gain_db', design, dac_max_vrms=50, amp_gain_db=60, pe_rms_w=0.01, z_nom_ohm=0.1,
                     xmax_mm=0.01, xmech_mm=0.02, sd_cm2=0.1, vas_l=20000)


def _rounding(self, power):
    """Whatever is rounded, it is rounded to the quiet side."""
    report = design(pe_rms_w=power)
    self.assertLessEqual(report.recommended_limiter_dbfs, report.required_ceiling_dbfs + 1e-6)
    self.assertLess(report.required_ceiling_dbfs - report.recommended_limiter_dbfs, 0.1001)
    self.assertEqual(report.recommended_limiter_dbfs, round(report.recommended_limiter_dbfs, 1))


for _power in (7, 11, 13, 17, 23, 31, 47, 59, 73, 97):
    add(DesignTests, f'limiter_rounds_down_{_power}w', _rounding, _power)


class SafetyTests(Case):
    def test_highpass_exactly_on_its_limit(self):
        for tuning in (20, 26.7, 32, 33.3, 41.1):
            self.assertNotIn('UNPROTECTED_PORTED_SUB', codes(design(PORTED, fb_hz=tuning, hpf_hz=0.75 * tuning)))
            self.assertIn('UNPROTECTED_PORTED_SUB', codes(design(PORTED, fb_hz=tuning, hpf_hz=0.749 * tuning)))

    def test_every_role_in_a_ported_box(self):
        for role in ('subwoofer', 'woofer', 'fullrange'):
            self.assertIn('UNPROTECTED_PORTED_SUB', codes(design(PORTED, role=role, hpf_hz=None)))

    def test_other_boxes_need_no_highpass(self):
        for base in (SEALED, BAFFLE):
            self.assertFalse(codes(design(base, amp_gain_db=10)))

    def test_ported_tweeter(self):
        base = {**TWEETER, 'enclosure_type': 'ported', 'vb_l': 0.5, 'fb_hz': 150}
        self.assertEqual(design(base).verdict, 'PASS')
        self.assertEqual(codes(design(base, hpf_hz=None)) & {'UNPROTECTED_PORTED_SUB', 'UNPROTECTED_TWEETER_HPF'},
                         {'UNPROTECTED_PORTED_SUB', 'UNPROTECTED_TWEETER_HPF'})

    def test_the_corrected_chain_replaces_an_unsafe_highpass(self):
        for base, stated, wanted in ((PORTED, None, 25.6), (PORTED, 12, 25.6), (TWEETER, 500, 2000),
                                     (TWEETER, None, 2000)):
            filters = design(base, hpf_hz=stated).camilladsp_config['filters']
            self.assertEqual(filters['protection_highpass']['parameters']['freq'], wanted)

    def test_a_safe_highpass_is_kept(self):
        filters = design(PORTED, hpf_hz=29.5, hpf_order=2).camilladsp_config['filters']
        self.assertEqual(filters['protection_highpass']['parameters'],
                         {'type': 'ButterworthHighpass', 'freq': 29.5, 'order': 2})

    def test_an_unsafe_limiter_is_never_emitted(self):
        for limiter in (0, 6, -0.05, -12.1, -40):
            found = design(limiter_dbfs=limiter).camilladsp_config['filters']['protection_limiter']
            self.assertTrue(-12 <= found['parameters']['clip_limit'] <= -0.1)

    def test_positive_trim(self):
        for value in (0.1, 3, 1e-9):
            self.refused('digital_trim_db', design, digital_trim_db=value)

    def test_a_refusal_of_the_linter_fails(self):
        bad = {**dsp_linter.lint_dsp_config({}), 'violations': ['made up']}
        with mock.patch.object(pl, 'lint_dsp_config', return_value=bad):
            report = design()
        self.assertEqual((report.verdict, codes(report), report.dsp_lint_ok), ('FAIL', {'DSP_LINT_FAILED'}, False))

    def test_all_violations_together(self):
        report = design(PORTED, hpf_hz=None, limiter_dbfs=0, play_cap_minutes=500)
        self.assertLessEqual({'UNPROTECTED_PORTED_SUB', 'UNSAFE_LIMITER_CEILING', 'PLAY_CAP_EXCEEDED'}, codes(report))

    def test_every_failure_says_what_to_do(self):
        for name in VERDICTS:
            for item in pl.design_protection_limiter(preset=name).findings:
                self.assertTrue(item.message and item.recommendation)


def _limiter(self, value, unsafe):
    self.assertEqual('UNSAFE_LIMITER_CEILING' in codes(design(limiter_dbfs=value)), unsafe)
    if unsafe:
        self.refused('limiter_dbfs', pl.assert_cut_only, 0, value)
        self.assertEqual(design(limiter_dbfs=value).verdict, 'FAIL')
    else:
        self.assertTrue(pl.assert_cut_only(0, value))


def _play_cap(self, minutes, exceeded):
    report = design(play_cap_minutes=minutes)
    self.assertEqual('PLAY_CAP_EXCEEDED' in codes(report), exceeded)
    self.assertEqual(report.verdict, 'FAIL' if exceeded else 'PASS')


def _protected(self, base, code, freq, order, safe):
    report = design(base, hpf_hz=freq, hpf_order=order)
    self.assertEqual(code not in codes(report), safe)
    if not safe:
        self.assertEqual(report.verdict, 'FAIL')


for _value, _unsafe in ((-12, False), (-11.95, False), (-6, False), (-1, False), (-0.1, False), (-0.09, True),
                        (0, True), (3, True), (60, True), (-12.01, True), (-13, True), (-120, True)):
    add(SafetyTests, f'limiter_at_{str(_value).replace("-", "minus_")}', _limiter, _value, _unsafe)
for _minutes, _exceeded in ((1, False), (180, False), (239.9, False), (240, False), (240.01, True), (300, True),
                            (1440, True)):
    add(SafetyTests, f'play_cap_{_minutes}', _play_cap, _minutes, _exceeded)
for _freq, _order, _safe in ((None, None, False), (10, 4, False), (23.9, 4, False), (24, 4, True), (24, 2, True),
                             (26, 1, False), (40, 2, True)):
    add(SafetyTests, f'ported_{_freq}_order_{_order}', _protected, PORTED, 'UNPROTECTED_PORTED_SUB', _freq, _order,
        _safe)
for _freq, _order, _safe in ((None, None, False), (80, 4, False), (500, 4, False), (799.9, 4, False), (800, 4, True),
                             (800, 2, True), (2500, 1, False), (2500, 2, True)):
    add(SafetyTests, f'tweeter_{_freq}_order_{_order}', _protected, TWEETER, 'UNPROTECTED_TWEETER_HPF', _freq, _order,
        _safe)


class CutOnlyTests(Case):
    YAML = pl.render_camilladsp_yaml(pl.build_camilladsp_config(-3.0, -2.0, pl.HighPass(26.0)))

    def bad(self, old, new):
        self.assertIn(old, self.YAML)
        self.refused('camilladsp_yaml', pl.assert_cut_only, camilladsp_yaml=self.YAML.replace(old, new))

    def test_accepts_the_chain(self):
        self.assertTrue(pl.assert_cut_only(-2, -3, self.YAML))
        self.assertTrue(pl.assert_cut_only())

    def test_trim(self):
        for value in (*NOT_NUMBERS.values(), 0.1, 6, None):
            self.refused('digital_trim_db', pl.assert_cut_only, value)

    def test_limiter(self):
        for value in (*NOT_NUMBERS.values(), 0, -0.05, -12.5):
            self.refused('limiter_dbfs', pl.assert_cut_only, 0, value)

    def test_positive_gain(self):
        for value in ('2.0', '+0.5', '1e-3', 'nan', 'inf', '', 'loud', '"3"'):
            self.bad('gain: -2.0', f'gain: {value}')

    def test_clip_limit(self):
        for value in ('0.0', '1', '-12.5', '-0.05', 'nan', ''):
            self.bad('clip_limit: -3.0', f'clip_limit: {value}')

    def test_linear_scale(self):
        self.bad('scale: dB', 'scale: linear')

    def test_boosting_filter_types(self):
        for kind in ('Peaking', 'Lowshelf', 'Highshelf', 'Loudness', 'Volume', 'Conv', 'Tilt'):
            self.bad('type: ButterworthHighpass', f'type: {kind}')

    def test_no_limiter(self):
        self.bad('type: Limiter', 'type: Gain')

    def test_a_commented_limiter_does_not_count(self):
        self.bad('    type: Limiter', '    # type: Limiter')

    def test_the_limiter_must_be_last(self):
        self.bad('protection_trim, protection_limiter]', 'protection_limiter, protection_trim]')

    def test_no_pipeline(self):
        self.refused('camilladsp_yaml', pl.assert_cut_only, camilladsp_yaml=self.YAML.split('pipeline:')[0])

    def test_not_a_text(self):
        for value in (b'', 5, {}, ''):
            self.refused('camilladsp_yaml', pl.assert_cut_only, camilladsp_yaml=value)


class ConfigTests(Case):
    def test_whole_config(self):
        config = pl.build_camilladsp_config(-3, -2, pl.HighPass(2200.0, 4, 'linkwitz_riley'), channels=2)
        self.assertEqual(config, {
            'devices': {'samplerate': 48000, 'chunksize': 1024, 'volume_limit': 0.0,
                        'capture': {'type': 'Stdin', 'channels': 2, 'format': 'S32_LE'},
                        'playback': {'type': 'Stdout', 'channels': 2, 'format': 'S32_LE'}},
            'filters': {
                'protection_highpass': {'type': 'BiquadCombo', 'parameters': {
                    'type': 'LinkwitzRileyHighpass', 'freq': 2200.0, 'order': 4}},
                'protection_trim': {'type': 'Gain', 'parameters': {'gain': -2.0, 'scale': 'dB'}},
                'protection_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -3.0, 'soft_clip': False}}},
            'pipeline': [{'type': 'Filter', 'channels': [0, 1],
                          'names': ['protection_highpass', 'protection_trim', 'protection_limiter']}]})

    def test_limiter_alone(self):
        self.assertEqual(list(pl.build_camilladsp_config(-1)['filters']), ['protection_limiter'])

    def test_bad_arguments(self):
        self.refused('limiter_dbfs', pl.build_camilladsp_config, 0)
        self.refused('limiter_dbfs', pl.build_camilladsp_config, NAN)
        self.refused('digital_trim_db', pl.build_camilladsp_config, -1, 1)
        self.refused('hpf', pl.build_camilladsp_config, -1, 0, 80)
        self.refused('hpf_hz', pl.build_camilladsp_config, -1, 0, pl.HighPass(NAN))
        self.refused('hpf_order', pl.build_camilladsp_config, -1, 0, pl.HighPass(80, 3))
        for value in (0, 3, True, 1.0, None):
            self.refused('channels', pl.build_camilladsp_config, -1, 0, None, value)

    def test_two_channels_pass_the_linter(self):
        for base in (SEALED, PORTED, TWEETER):
            item = setup(base)
            config = pl.build_camilladsp_config(-3, -2, item.hpf, 2)
            self.assertEqual(pl.lint_config(item, config)['verdict'], 'pass')
            self.assertEqual(parse_yaml(pl.render_camilladsp_yaml(config)), config)

    def test_the_linter_knows_the_role(self):
        config = pl.build_camilladsp_config(-3)
        self.assertFalse(pl.lint_config(setup(PORTED), config)['ok'])
        self.assertFalse(pl.lint_config(setup(TWEETER), config)['ok'])
        self.assertTrue(pl.lint_config(setup(), config)['ok'])

    def test_a_changed_config_is_not_rendered(self):
        config = pl.build_camilladsp_config(-3, -2)
        config['filters']['protection_trim']['parameters']['gain'] = 2.0
        self.refused('camilladsp_yaml', pl.render_camilladsp_yaml, config)


ALL = {**{f'custom_{name}': values for name, values in CUSTOM.items()},
       **{name: {key: value for key, value in values.items() if key != 'description'}
          for name, values in pl.PRESETS.items()}}


def _lints(self, values):
    report = pl.design_protection_limiter(values)
    self.assertEqual((report.dsp_lint_ok, report.dsp_lint_verdict, report.dsp_lint['warnings']), (True, 'pass', []))


def _yaml_is_the_config(self, values):
    report = pl.design_protection_limiter(values)
    parsed = parse_yaml(report.camilladsp_yaml)
    self.assertEqual(parsed, report.camilladsp_config)
    names = parsed['pipeline'][-1]['names']
    self.assertEqual(parsed['filters'][names[-1]]['type'], 'Limiter')
    self.assertEqual(set(names), set(parsed['filters']))


def _safe_design(self, values):
    """The invariants of every design, with the level checked again from the emitted chain."""
    report = pl.design_protection_limiter(values)
    limiter, trim = report.recommended_limiter_dbfs, report.recommended_digital_trim_db
    self.assertTrue(-12 <= limiter <= -0.1)
    self.assertLessEqual(trim, 0)
    self.assertEqual(report.clip_limit_dbfs, limiter)
    self.assertTrue(pl.assert_cut_only(trim, limiter, report.camilladsp_yaml))
    self.assertLessEqual(min(trim, limiter), report.required_ceiling_dbfs + 1e-6)
    if report.required_ceiling_dbfs < -12:
        self.assertLessEqual(trim + limiter, report.required_ceiling_dbfs)
        self.assertEqual(limiter, -12)
        self.assertGreater(report.recommended_amp_gain_reduction_db, 0)
        self.assertIn('AMP_HEADROOM_EXCESS', codes(report))
    volts = report.v_full_scale_rms * 10 ** (min(trim, limiter) / 20)
    self.assertLessEqual(volts, report.v_safe_rms * (1 + 1e-6))
    chain = report.camilladsp_config['filters'].get('protection_highpass')
    for freq in pl.frequency_grid():
        through = 1.0
        if chain:
            part = chain['parameters']
            through = pole_highpass(freq, part['freq'], 4 if part['type'][0] == 'B' and part['order'] == 4 else 2)
            through **= 2 if part['type'][0] == 'L' else 1
        level = min(10 ** (limiter / 20), 10 ** (trim / 20) * through)
        self.assertLessEqual(si_excursion_mm(report.setup, freq, report.v_full_scale_rms * level),
                             report.setup.xmax_mm * (1 + 1e-6))


def _json(self, values):
    first = pl.design_protection_limiter(values).to_dict()
    text = json.dumps(first, allow_nan=False)
    self.assertLessEqual(REPORT_KEYS, set(first))
    self.assertEqual(json.loads(text), first)
    self.assertEqual(pl.design_protection_limiter(first['inputs']).to_dict(), first)


for _name, _values in ALL.items():
    add(ConfigTests, f'lints_{_name}', _lints, _values)
    add(ConfigTests, f'yaml_{_name}', _yaml_is_the_config, _values)
    add(DesignTests, f'safe_design_{_name}', _safe_design, _values)
    add(DesignTests, f'json_{_name}', _json, _values)


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(list(pl.PRESETS), list(VERDICTS))

    def test_list_is_a_copy(self):
        pl.list_presets()['ported-12in-garage-sub']['fb_hz'] = 1
        self.assertEqual(pl.PRESETS['ported-12in-garage-sub']['fb_hz'], 32)

    def test_unknown(self):
        for value in ('', 'PORTED', 5, True, []):
            self.refused('preset', pl.design_protection_limiter, preset=value)
            self.refused('preset', pl.preset_setup, value)

    def test_preset_setup(self):
        for name in VERDICTS:
            self.assertEqual(pl.preset_setup(name), pl.design_protection_limiter(preset=name).setup)

    def test_replaced_values(self):
        report = pl.design_protection_limiter(preset='unprotected-ported-sub', hpf_hz=26, limiter_dbfs=None)
        self.assertNotEqual(report.verdict, 'FAIL')
        self.assertEqual(pl.design_protection_limiter(preset='biamp-dome-tweeter-safe', xmax_mm=1).setup.xmech_mm, 1.25)

    def test_ported_sub(self):
        item = pl.preset_setup('ported-12in-garage-sub')
        self.assertEqual((item.fb_hz, item.hpf_hz, item.hpf_order, item.hpf_type), (32, 26, 4, 'butterworth'))

    def test_sealed_sub_has_margin(self):
        self.assertGreater(pl.design_protection_limiter(preset='sealed-10in-workbench-sub').xmax_margin_db, 1.5)

    def test_tweeter_is_thermally_limited(self):
        report = pl.design_protection_limiter(preset='biamp-dome-tweeter-safe')
        self.assertEqual((report.setup.hpf_hz, report.setup.hpf_type, report.limited_by),
                         (2200, 'linkwitz_riley', 'thermal'))

    def test_overpowered_amplifier(self):
        report = pl.design_protection_limiter(preset='overpowered-amp-needs-trim')
        self.assertEqual((report.setup.amp_rated_watts, report.setup.pe_rms_w, report.recommended_limiter_dbfs),
                         (800, 250, -12))
        self.assertLess(report.recommended_digital_trim_db, -12)
        self.assertGreater(report.recommended_amp_gain_reduction_db, 0)

    def test_near_xmax(self):
        report = pl.design_protection_limiter(preset='low-tuned-sub-near-xmax')
        self.assertTrue(0 <= report.xmax_margin_db <= 1.5)
        self.assertAlmostEqual(report.worst_case_freq_hz / report.setup.fb_hz, 0.85, delta=0.05)

    def test_unprotected_sub_goes_beyond_xmech_below_the_tuning(self):
        report = pl.design_protection_limiter(preset='unprotected-ported-sub')
        self.assertGreater(report.max_excursion_mm, report.setup.xmech_mm)
        self.assertLess(report.worst_case_freq_hz, report.setup.fb_hz)
        self.assertIsNone(report.setup.hpf)


def _preset(self, name):
    report = pl.design_protection_limiter(preset=name)
    self.assertEqual((report.verdict, codes(report)), (VERDICTS[name], CODES[name]))
    self.assertEqual((report.preset, report.ok), (name, VERDICTS[name] != 'FAIL'))


class CommandLineTests(Case):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = pl.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def with_file(self, data, *argv):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'setup.json')
            path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
            return self.run_main('--input', str(path), *argv)

    def bad_file(self, data, part):
        code, out, err = self.with_file(data)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertIn(part, err)

    def module(self, *argv, **options):
        options = {'capture_output': True, **options}
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.protection_limiter_engine', *argv], cwd=ROOT,
                              text=True, timeout=60, check=False, **options)

    def test_list_presets(self):
        code, out, err = self.run_main('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name in VERDICTS:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        code, out, _ = self.run_main('--list-presets', '--json')
        self.assertEqual((code, json.loads(out)), (0, pl.list_presets()))

    def test_all(self):
        code, out, _ = self.run_main('--all')
        self.assertEqual(code, 1)
        for name, verdict in VERDICTS.items():
            self.assertRegex(out, rf'(?m)^  {verdict}  {name} ')

    def test_all_json(self):
        code, out, _ = self.run_main('--all', '--json')
        data = json.loads(out)
        self.assertEqual((code, data['ok'], data['verdict']), (1, False, 'FAIL'))
        self.assertEqual({item['preset']: item['verdict'] for item in data['reports']}, VERDICTS)

    def test_all_yaml(self):
        code, out, _ = self.run_main('--all', '--emit-yaml')
        parts = out.split('\n---\n')
        self.assertEqual((code, len(parts)), (1, len(VERDICTS)))
        for name, part in zip(VERDICTS, parts):
            self.assertEqual(parse_yaml(part), pl.design_protection_limiter(preset=name).camilladsp_config)

    def test_failed_yaml_says_so(self):
        out = self.run_main('--preset', 'unprotected-ported-sub', '--emit-yaml')[1]
        self.assertIn('# Not applied. Verdict of the stated setup: FAIL (UNPROTECTED_PORTED_SUB', out)
        self.assertIn('corrected chain', out)

    def test_json_wins_over_yaml_and_contains_it(self):
        out = self.run_main('--preset', 'ported-12in-garage-sub', '--emit-yaml', '--json')[1]
        self.assertIn('pipeline:', json.loads(out)['camilladsp_yaml'])

    def test_text(self):
        out = self.run_main('--preset', 'unprotected-ported-sub')[1]
        for part in ('Driver', 'Box', 'Voltage', 'Excursion', 'Ceilings', 'Limiter', 'Trim', 'High-pass', 'DSP linter',
                     '[FAIL] UNPROTECTED_PORTED_SUB', 'Recommendations:', 'Assumptions:', 'pipeline:', 'Read-only'):
            self.assertIn(part, out)

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        for option in ('--preset', '--all', '--list-presets', '--input', '--json', '--emit-yaml'):
            self.assertIn(option, out)

    def test_input(self):
        for base, code in ((SEALED, 0), (PORTED, 0), (BAFFLE, 0), (TWEETER, 0), ({**PORTED, 'hpf_hz': None}, 1)):
            found, out, _ = self.with_file(base, '--json')
            self.assertEqual(found, code)
            self.assertEqual(json.loads(out), design(base).to_dict())

    def test_input_yaml(self):
        code, out, _ = self.with_file(PORTED, '--emit-yaml')
        self.assertEqual((code, parse_yaml(out)), (0, design(PORTED).camilladsp_config))

    def test_input_values_are_checked(self):
        self.bad_file({**SEALED, 'pe_rms_w': True}, 'pe_rms_w:')
        self.bad_file({**SEALED, 'pe_rms_w': '200'}, 'pe_rms_w:')
        self.bad_file({**SEALED, 'digital_trim_db': 1}, 'digital_trim_db:')
        self.bad_file({**SEALED, 'boost': 1}, "'boost'")
        self.bad_file({}, 'name: is required')

    def test_input_constants(self):
        for text in (b'NaN', b'Infinity', b'-Infinity'):
            self.bad_file(b'{"qts": ' + text + b'}', 'not a finite number')
        self.bad_file(json.dumps(SEALED).replace('0.45', '1e999').encode(), 'qts:')

    def test_input_not_json(self):
        for data in (b'', b'{', b'{"a": }', b'\xff\xfe', b'{} {}', b'name: x'):
            self.bad_file(data, 'not valid JSON')

    def test_input_not_an_object(self):
        for data in (b'[]', b'5', b'null', b'"x"'):
            self.bad_file(data, 'setup: must be an object')

    def test_input_with_a_key_twice(self):
        self.bad_file(b'{"qts": 1, "qts": 2}', 'twice')

    def test_input_size(self):
        text = json.dumps(SEALED).encode()
        self.assertEqual(self.with_file(text.ljust(pl.MAX_INPUT_BYTES))[0], 0)
        self.bad_file(text.ljust(pl.MAX_INPUT_BYTES + 1), 'larger than 262144 bytes')

    def test_input_depth(self):
        self.bad_file(b'[' * 17 + b']' * 17, 'nested deeper than 16')
        self.bad_file(b'[' * 200000, 'nested deeper than 16')
        self.bad_file(b'{"a":' * 17 + b'1' + b'}' * 17, 'nested deeper than 16')
        self.bad_file(b'[' * 16 + b']' * 16, 'must be an object')

    def test_brackets_in_a_text_are_no_depth(self):
        self.assertEqual(self.with_file({**SEALED, 'name': 'sub "' + '[{' * 20})[0], 0)

    def test_input_that_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIn('input: No such file', self.bad('--input', str(Path(folder, 'none.json'))))
            self.assertIn('input: ', self.bad('--input', folder))
            fifo = Path(folder, 'fifo')
            os.mkfifo(fifo)
            self.assertIn('not a regular file', self.bad('--input', str(fifo)))
        self.assertIn('input: is not a usable path', self.bad('--input', 'a\0b'))

    def test_an_error_as_json(self):
        code, out, err = self.run_main('--preset', 'unknown', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))

    def test_wrong_arguments(self):
        for argv in ((), ('--json',), ('--preset',), ('--boost', '3'), ('--all', '--preset', 'x'), ('--pre', 'x'),
                     ('--input',), ('--all', 'two\nlines'), ('--all', '--list-presets')):
            self.bad(*argv)

    def test_unknown_preset(self):
        self.assertIn('error: preset:', self.bad('--preset', 'unknown'))

    def test_as_a_module(self):
        done = self.module('--preset', 'ported-12in-garage-sub')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(self.module('--preset', 'unprotected-ported-sub').returncode, 1)
        self.assertEqual(self.module('--preset', 'unknown').returncode, 2)

    def test_a_reader_that_left(self):
        """A pipe without a reader: no traceback, and the verdict still counts."""
        for argv, code in ((('--preset', 'ported-12in-garage-sub'), 0), (('--all', '--json'), 1),
                           (('--preset', 'unprotected-ported-sub', '--emit-yaml'), 1), (('--list-presets',), 0),
                           (('--help',), 0)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = self.module(*argv, capture_output=False, stdout=write, stderr=subprocess.PIPE)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (code, ''), argv)

    def test_broken_pipe_while_printing(self):
        def broken(*_, file=None, **__):
            if file is not sys.stderr:              # and not for the error on stderr
                raise BrokenPipeError

        for argv, code in ((('--preset', 'ported-12in-garage-sub'), 0), (('--preset', 'unprotected-ported-sub'), 1),
                           (('--list-presets',), 0), (('--preset', 'unknown', '--json'), 2)):
            with open(os.devnull, 'w') as target, mock.patch.object(pl.sys, 'stdout', target), \
                    mock.patch.object(pl, 'print', broken, create=True):
                self.assertEqual(pl.main(list(argv)), code)

    def test_an_error_without_a_reader(self):
        """As with 2>&1 | head: a refusal stays a 2, wherever stderr goes."""
        for argv in (('--preset', 'unknown'), ('--preset', 'unknown', '--json'), ('--boost',)):
            for stdout in ('pipe', 'null'):
                read, write = os.pipe()
                os.close(read)
                try:
                    done = self.module(*argv, capture_output=False, stderr=write,
                                       stdout=write if stdout == 'pipe' else subprocess.DEVNULL)
                finally:
                    os.close(write)
                self.assertEqual(done.returncode, 2, (argv, stdout))

    def test_a_closed_stderr(self):
        with mock.patch.object(pl.sys, 'stderr', None), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pl.main(['--preset', 'unknown']), 2)
        self.assertEqual(out.getvalue(), '')

    def test_a_name_that_the_terminal_cannot_show(self):
        """It is escaped, and does not turn a pass into a traceback."""
        for name, shown in (('K\u00e4lte 12\u2033', 'K\\xe4lte 12\\u2033'), ('plain', 'plain')):
            raw = io.BytesIO()
            with tempfile.TemporaryDirectory() as folder, io.TextIOWrapper(raw, 'ascii') as target:
                path = Path(folder, 'setup.json')
                path.write_text(json.dumps({**SEALED, 'name': name}))
                with mock.patch.object(pl.sys, 'stdout', target):
                    self.assertEqual(pl.main(['--input', str(path)]), 0)
                self.assertIn(shown, raw.getvalue().decode('ascii'))
                self.assertIn('Read-only:', raw.getvalue().decode('ascii'))

    def test_a_closed_stdout(self):
        with mock.patch.object(pl.sys, 'stdout', None):
            self.assertEqual(pl.main(['--preset', 'ported-12in-garage-sub']), 0)
            self.assertEqual(pl.main(['--preset', 'unprotected-ported-sub']), 1)


def _exit_code(self, name, option):
    code, out, err = self.run_main('--preset', name, *option)
    self.assertEqual((code, err), (1 if VERDICTS[name] == 'FAIL' else 0, ''))
    self.assertIn(VERDICTS[name], out)


for _name in VERDICTS:
    add(PresetTests, f'verdict_{_name}', _preset, _name)
    for _option in ((), ('--json',), ('--emit-yaml',)):
        add(CommandLineTests, f'preset_{_name}{"_".join(_option)}', _exit_code, _name, _option)


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library_and_the_linter(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        modules = {(node.level, node.module) for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names | {name for level, name in modules if not level}, sys.stdlib_module_names)
        self.assertEqual({name for level, name in modules if level}, {'dsp_linter'})

    def test_no_environment_and_no_processes(self):
        used = {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'fdopen', 'fstat', 'devnull', 'O_WRONLY', 'O_RDONLY', 'O_NONBLOCK', 'dup2',
                                'close'})

    def test_no_host_values(self):
        for text in (self.TEXT, json.dumps(pl.list_presets())):
            self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\bhw:|://', text))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_dataclasses_are_frozen(self):
        for item in (pl.DriverProtectionSetup, pl.HighPass, pl.Finding, pl.ProtectionLimiterReport):
            self.assertTrue(item.__dataclass_params__.frozen)


if __name__ == '__main__':
    unittest.main()
