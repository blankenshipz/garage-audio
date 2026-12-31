"""Subwoofer excursion protection engine: box models, refusals, CamillaDSP output and command line. Synthetic, stdlib only."""
import contextlib
import copy
import io
import itertools
import json
import math
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from garage_audio import driver_excursion_advisor as advisor
from garage_audio import subwoofer_excursion_protection_engine as sub
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

ROOT = Path(__file__).resolve().parents[1]
MODULE = 'garage_audio.subwoofer_excursion_protection_engine'
SEALED, PORTED, BIG = '10in-sealed-compact-garage', '12in-ported-shop', '15in-ported-high-output'
RADIATOR, CHUFFS = '12in-passive-radiator', '12in-ported-small-port-warn'
VERDICTS = {SEALED: 'pass', PORTED: 'pass', BIG: 'pass', RADIATOR: 'pass', CHUFFS: 'warn'}
UNSAFE = {'unsafe-ported-hpf-below-floor': 'subsonic_hpf_hz', 'unsafe-ported-hpf-disabled': 'subsonic_hpf_hz',
          'unsafe-positive-eq': 'eq_gain_db', 'unsafe-shelf-q': 'shelf_q', 'unsafe-limiter': 'limiter_dbfs'}
CAMILLADSP = shutil.which('camilladsp') or shutil.which('/opt/garage-audio/dsp/camilladsp')
PAGE = ROOT / 'docs/subwoofer-excursion-protection-engine.md'


def run(*args):
    """(status, stdout, stderr) of a command in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = sub.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def process(*args, data=None):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, input=data, capture_output=True,
                          text=True, timeout=60)


def setup(preset, **values):
    return sub.analyze(preset, **values)['inputs']


class Case(unittest.TestCase):
    def refused(self, text, function, *args, **values):
        with self.assertRaisesRegex(sub.SubwooferProtectionError, text) as caught:
            function(*args, **values)
        return caught.exception

    def check(self, report, name):
        item, = (item for item in report['findings'] if item['check'] == name)
        return item['verdict']

    def cone(self, values, frequency):
        """Excursion in mm for 1 W."""
        return sub._motion(values, frequency)[0]


class BoxTests(Case):
    def test_closed_box(self):
        self.assertEqual(sub.closed_box(20, 0.4, 30, 10), (40.0, 0.8))

    def test_sealed_matches_the_second_order_highpass(self):
        values = setup(SEALED)
        fc, qtc = sub.closed_box(28, 0.45, 45, 28)
        for f in (10, 25, fc, 80, 120):
            with self.subTest(f=f):
                u = f / fc
                gain = u ** 2 / math.hypot(1 - u ** 2, u / qtc)
                self.assertAlmostEqual(sub._motion(values, f)[2], 85 + 20 * math.log10(gain), 9)

    def test_level_and_excursion_agree_with_the_advisor(self):
        values = setup(SEALED)
        for f in (10, 30, 60, 120):
            with self.subTest(f=f):
                excursion, _, spl = sub._motion(values, f)
                self.assertAlmostEqual(advisor.excursion_for_spl(spl, f, 330), excursion, 9)

    def test_passband_level_is_the_sensitivity(self):
        for preset in VERDICTS:
            with self.subTest(preset=preset):
                values = setup(preset)
                self.assertAlmostEqual(sub._motion(values, 5000)[2], values['sensitivity_db_1w1m'], 1)

    def test_vented_level_falls_with_24_db_per_octave(self):
        # Without losses. The losses of the box make the fall slower far below the tuning.
        with mock.patch.object(sub, 'BOX_LOSS_Q', 1e9):
            for preset, slope in ((PORTED, 24), (RADIATOR, 24)):
                values = {**setup(preset), 'radiator_fs_hz': 0.0}
                fall = sub._motion(values, 1)[2] - sub._motion(values, 0.5)[2]
                self.assertAlmostEqual(fall, slope, delta=0.3)

    def test_sealed_level_falls_with_12_db_per_octave(self):
        values = setup(SEALED)
        self.assertAlmostEqual(sub._motion(values, 1)[2] - sub._motion(values, 0.5)[2], 12, delta=0.1)

    def test_ported_dip_is_at_the_tuning(self):
        for preset in (PORTED, BIG, RADIATOR):
            with self.subTest(preset=preset):
                report = sub.analyze(preset)
                tuning = report['inputs']['port_tuning_hz']
                self.assertAlmostEqual(report['results']['excursion_dip_at_hz'] / tuning, 1, delta=0.06)

    def test_ported_cone_moves_less_at_the_tuning_than_beside_it(self):
        for preset in (PORTED, BIG, RADIATOR):
            with self.subTest(preset=preset):
                values = setup(preset)
                fb = values['port_tuning_hz']
                self.assertLess(self.cone(values, fb), 0.6 * self.cone(values, 1.4 * fb))
                self.assertLess(self.cone(values, fb), 0.3 * self.cone(values, 0.7 * fb))

    def test_ported_cone_unloads_below_the_tuning(self):
        for preset in (PORTED, BIG, RADIATOR):
            with self.subTest(preset=preset):
                values = setup(preset)
                found = [self.cone(values, values['port_tuning_hz'] * share) for share in (1, 0.9, 0.8, 0.7, 0.6, 0.5)]
                self.assertEqual(found, sorted(found))
                self.assertGreater(found[-1], 5 * found[0])

    def test_sealed_against_ported(self):
        ported = setup(PORTED)
        sealed = setup(PORTED, enclosure='sealed')
        self.assertLess(self.cone(ported, 27), 0.5 * self.cone(sealed, 27))
        self.assertGreater(self.cone(ported, 12), 1.5 * self.cone(sealed, 12))

    def test_sealed_excursion_is_flat_at_the_bottom(self):
        values = setup(SEALED)
        self.assertAlmostEqual(self.cone(values, 10) / self.cone(values, 14), 1, delta=0.02)
        self.assertGreater(self.cone(values, 10), 3 * self.cone(values, 90))

    def test_far_below_the_tuning_the_box_has_no_spring(self):
        ported, free = setup(PORTED), setup(PORTED, enclosure='sealed', enclosure_volume_liters=2000)
        self.assertAlmostEqual(self.cone(ported, 0.5) / self.cone(free, 0.5), 1 + 120 / 2000, delta=0.01)

    def test_radiator_resonance_holds_the_cone(self):
        limp, stiff = (setup(RADIATOR, radiator_fs_hz=f) for f in (0, 14))
        self.assertGreater(self.cone(limp, 10), self.cone(stiff, 10))
        self.assertAlmostEqual(abs(sub._vent({**limp}, 0.01)), 1, 5)

    def test_implied_sensitivity(self):
        # The usual formula: 112.1 + 10 log10(9.64e-10 Fs^3 Vas / Qes)
        wanted = 112.1 + 10 * math.log10(9.64e-10 * 24 ** 3 * 120 / 0.38)
        self.assertAlmostEqual(sub.implied_sensitivity_db(24, 0.38, 120), wanted, delta=0.3)


class SignalTests(Case):
    def test_highpass(self):
        for order in (2, 4):
            self.assertAlmostEqual(sub.highpass_db(20, 20, order), -3.0103, 4)
            self.assertAlmostEqual(sub.highpass_db(2, 20, order), -20 * order, 2)
        self.assertEqual(sub.highpass_db(10, 0, 4), 0)

    def test_the_emitted_filters_have_the_response_of_the_model(self):
        points = [10.0, 20.0, 27.0, 40.0, 70.0, 120.0]
        for order in (2, 4):
            values = {'subsonic_hpf_order': order, 'eq_gain_db': -5.0, 'eq_freq_hz': 45.0, 'eq_q': 2.0,
                      'shelf_gain_db': -4.0, 'shelf_freq_hz': 35.0, 'shelf_q': 0.6}
            channel, = analyze_chain_response(sub.dsp_config(PORTED, **values)['camilladsp_config'],
                                              frequencies_hz=points)['channels']
            for f, found in zip(points, channel['magnitude_db']):
                with self.subTest(order=order, f=f):
                    wanted = (sub.highpass_db(f, 24, order) + sub.peaking_db(f, 45, -5, 2)
                              + sub.low_shelf_db(f, 35, -4, 0.6))
                    self.assertAlmostEqual(found, wanted, 2)

    def test_cuts_never_boost(self):
        for f, gain, q in itertools.product((10, 20, 40, 80, 120), (0, -3, -20), (0.1, 0.5, 0.7071)):
            with self.subTest(f=f, gain=gain, q=q):
                self.assertLessEqual(sub.low_shelf_db(f, 40, gain, q), 1e-9)
                self.assertLessEqual(sub.peaking_db(f, 40, gain, q), 1e-9)

    def test_limiter_counts_the_fundamental_of_a_clipped_sine(self):
        self.assertEqual(sub.limited_dbfs(-5, -3), -5)
        self.assertAlmostEqual(sub.limited_dbfs(-3, -3), -3, 9)
        self.assertAlmostEqual(sub.limited_dbfs(100, -3), -3 + 20 * math.log10(4 / math.pi), 4)
        found = [sub.limited_dbfs(level, -6) for level in range(-10, 1)]
        self.assertEqual(found, sorted(found))

    def test_excursion_goes_with_the_root_of_the_power(self):
        one, four = (sub.analyze(PORTED, amp_power_watts=power)['results'] for power in (50, 200))
        self.assertAlmostEqual(four['peak_excursion_mm'] / one['peak_excursion_mm'], 2, 4)
        self.assertAlmostEqual(one['xmax_headroom_db'] - four['xmax_headroom_db'], 6.0206, 3)

    def test_drive_level_is_the_same_as_power(self):
        quiet, small = sub.analyze(PORTED, drive_dbfs=-10), sub.analyze(PORTED, drive_dbfs=-10, amp_power_watts=25)
        self.assertAlmostEqual(quiet['results']['peak_excursion_mm'] / small['results']['peak_excursion_mm'],
                               math.sqrt(10), 4)


class SweepTests(Case):
    def test_range_and_special_points(self):
        for step in sub.SWEEP_POINTS_PER_OCTAVE:
            with self.subTest(step=step):
                found = [point['frequency_hz'] for point in sub.sweep(PORTED, step)['points']]
                self.assertEqual((found[0], found[-1], found), (10, 120, sorted(set(found))))
                self.assertLessEqual({24.0, 27.0}, set(found))

    def test_highpass_only_lowers_the_excursion(self):
        for preset in VERDICTS:
            for point in sub.sweep(preset, 12)['points']:
                with self.subTest(preset=preset, f=point['frequency_hz']):
                    self.assertLessEqual(point['excursion_mm'], point['unprotected_excursion_mm'])

    def test_highpass_saves_the_ported_driver(self):
        for preset in (PORTED, BIG, RADIATOR):
            with self.subTest(preset=preset):
                result = sub.analyze(preset)['results']
                self.assertLess(result['unprotected_xmech_headroom_db'], 0)
                self.assertGreater(result['xmax_headroom_db'], 0)
                self.assertEqual(result['unprotected_peak_excursion_mm_at_hz'], 10)

    def test_headroom(self):
        for point in sub.sweep(PORTED)['points']:
            self.assertAlmostEqual(point['xmax_headroom_db'], 20 * math.log10(14 / point['excursion_mm']), 3)
            self.assertAlmostEqual(point['xmech_headroom_db'], 20 * math.log10(22 / point['excursion_mm']), 3)

    def test_safe_power_reaches_xmax_or_the_rating(self):
        for preset in VERDICTS:
            values = setup(preset)
            for point in sub.sweep(preset)['points']:
                with self.subTest(preset=preset, f=point['frequency_hz']):
                    travel = self.cone(values, point['frequency_hz']) * math.sqrt(point['safe_power_w'])
                    self.assertLessEqual(point['safe_power_w'], values['rated_rms_watts'])
                    self.assertLessEqual(travel, values['xmax_mm'] * (1 + 1e-6))
                    if point['power_limited_by'] == 'xmax':
                        self.assertAlmostEqual(travel, values['xmax_mm'], 3)

    def test_safe_power_is_lowest_below_the_tuning(self):
        result = sub.analyze(PORTED)['results']
        self.assertEqual((result['lowest_safe_power_w_at_hz'], result['safe_power_limited_by']), (10, 'xmax'))

    def test_radiator_limits_the_safe_power(self):
        points = sub.sweep(RADIATOR, radiator_xmax_mm=8)['points']
        self.assertIn('radiator_xmax', {point['power_limited_by'] for point in points})

    def test_highest_amplifier_power_is_exactly_the_limit(self):
        for preset in (SEALED, PORTED, RADIATOR):
            with self.subTest(preset=preset):
                most = sub.analyze(preset)['results']['max_amp_power_w']
                self.assertTrue(sub.analyze(preset, amp_power_watts=most * 0.999)['ok'])
                self.assertFalse(sub.analyze(preset, amp_power_watts=most * 1.001)['ok'])

    def test_advised_amplifier_power_passes(self):
        for preset in (SEALED, PORTED, RADIATOR):
            with self.subTest(preset=preset):
                report = sub.analyze(preset, amp_power_watts=2000)
                self.assertEqual(report['verdict'], 'fail')
                advised = math.floor(report['results']['advised_amp_power_w'])
                self.assertEqual(self.check(sub.analyze(preset, amp_power_watts=advised), 'cone_excursion'), 'pass')

    def test_wrong_steps(self):
        for step in (0, 5, True, 3.0, '3', None):
            with self.subTest(step=step):
                self.refused('points_per_octave', sub.sweep, PORTED, step)


class PortTests(Case):
    def test_velocity_formula(self):
        for point in sub.sweep(PORTED)['points']:
            f, values = point['frequency_hz'], setup(PORTED)
            volume = point['excursion_mm'] / 1000 * 480e-4 * abs(sub._vent(values, f))
            self.assertAlmostEqual(point['port_velocity_mps'], 2 * math.pi * f * volume / 200e-4, 3)
            self.assertAlmostEqual(point['port_mach'], point['port_velocity_mps'] / 343, 5)

    def test_velocity_peaks_near_the_tuning_and_goes_with_one_over_the_area(self):
        wide, narrow = (sub.analyze(PORTED, port_area_cm2=area)['results'] for area in (200, 100))
        self.assertAlmostEqual(narrow['peak_port_velocity_mps'], 2 * wide['peak_port_velocity_mps'], 4)
        self.assertAlmostEqual(wide['peak_port_velocity_mps_at_hz'] / 27, 1, delta=0.1)

    def test_risk_levels(self):
        for mach, risk, verdict in ((0, 'none', 'pass'), (0.0499, 'none', 'pass'), (0.05, 'caution', 'warn'),
                                    (0.0799, 'caution', 'warn'), (0.08, 'chuffing', 'warn'), (0.0999, 'chuffing', 'warn'),
                                    (0.1, 'compression', 'fail'), (1, 'compression', 'fail')):
            with self.subTest(mach=mach):
                self.assertEqual((sub.mach_risk(mach), sub.port_verdict(mach)), (risk, verdict))

    def test_small_port_chuffs(self):
        report = sub.analyze(CHUFFS)
        self.assertEqual((report['results']['port_risk'], self.check(report, 'port_velocity')), ('chuffing', 'warn'))
        self.assertIn('chuffs', ' '.join(item['message'] for item in report['findings']))

    def test_recommended_port_is_quiet(self):
        area = math.floor(sub.analyze(CHUFFS)['results']['quiet_port_area_cm2']) + 1
        self.assertEqual(sub.analyze(CHUFFS, port_area_cm2=area)['results']['port_risk'], 'none')

    def test_tiny_port_fails(self):
        self.assertEqual(self.check(sub.analyze(PORTED, port_area_cm2=30), 'port_velocity'), 'fail')

    def test_only_a_ported_box_has_a_port(self):
        for preset in (SEALED, RADIATOR):
            self.assertNotIn('peak_port_mach', sub.analyze(preset)['results'])
        self.assertIn('peak_radiator_excursion_mm', sub.analyze(RADIATOR)['results'])


class VerdictTests(Case):
    def test_excursion_limits(self):
        for excursion, verdict in ((7.99, 'pass'), (8, 'warn'), (10, 'warn'), (10.01, 'fail')):
            self.assertEqual(sub.excursion_verdict(excursion, 10), verdict)

    def test_mechanical_limit(self):
        self.assertEqual(self.check(sub.analyze(PORTED, xmech_mm=14), 'mechanical_limit'), 'warn')
        self.assertEqual(self.check(sub.analyze(PORTED, amp_power_watts=2000), 'mechanical_limit'), 'fail')

    def test_radiator_limit(self):
        self.assertEqual(self.check(sub.analyze(RADIATOR, radiator_xmax_mm=14), 'radiator_excursion'), 'warn')
        self.assertEqual(self.check(sub.analyze(RADIATOR, radiator_xmax_mm=8), 'radiator_excursion'), 'fail')

    def test_rated_power(self):
        self.assertEqual(self.check(sub.analyze(PORTED, rated_rms_watts=220), 'rated_power'), 'warn')
        self.assertEqual(self.check(sub.analyze(PORTED, rated_rms_watts=150), 'rated_power'), 'fail')

    def test_inconsistent_sensitivity(self):
        self.assertEqual(self.check(sub.analyze(PORTED, sensitivity_db_1w1m=84), 'driver_parameters'), 'warn')

    def test_presets(self):
        self.assertEqual({*VERDICTS, *UNSAFE}, set(sub.PRESETS))
        for preset, verdict in VERDICTS.items():
            with self.subTest(preset=preset):
                self.assertEqual(sub.analyze(preset)['verdict'], verdict)
        for preset, field in UNSAFE.items():
            with self.subTest(preset=preset):
                for action in sub.ACTIONS.values():
                    self.refused(rf'\A{field}: ', action, preset)


class RefusalTests(Case):
    def test_floor(self):
        for tuning, floor in ((10, 18), (25, 18), (27, 18.9), (40, 28), (80, 56)):
            self.assertAlmostEqual(sub.hpf_floor_hz(tuning), floor, 9)

    def test_highpass_at_the_floor_is_accepted_and_below_it_refused(self):
        for preset, tuning in itertools.product((PORTED, RADIATOR), (16, 20, 27, 28.1234567, 30, 40, 70)):
            floor = sub.hpf_floor_hz(tuning)
            values = {'port_tuning_hz': tuning, 'drive_dbfs': -20}
            with self.subTest(preset=preset, tuning=tuning):
                self.assertTrue(sub.dsp_config(preset, subsonic_hpf_hz=floor, **values)['camilladsp_yaml'])
                for corner in (floor - 0.001, 15, 1, -20):
                    error = self.refused('subsonic_hpf_hz: .* refused.*floor', sub.analyze, preset,
                                         subsonic_hpf_hz=corner, **values)
                    self.assertEqual(error.code, 'unsafe_highpass')

    def test_highpass_cannot_be_disabled_or_left_out(self):
        for preset in (PORTED, RADIATOR):
            self.refused('cannot be disabled', sub.analyze, preset, subsonic_hpf_hz=0)
            values = {name: value for name, value in sub.PRESETS[preset][1].items() if name != 'subsonic_hpf_hz'}
            self.refused('is mandatory', sub.analyze, **values)

    def test_sealed_can_go_without_a_highpass(self):
        report = sub.dsp_config(SEALED, subsonic_hpf_hz=0)
        self.assertEqual(list(report['camilladsp_config']['filters']), ['output_limiter'])
        self.assertEqual(report['results']['peak_excursion_mm'], report['results']['unprotected_peak_excursion_mm'])
        self.refused('subsonic_hpf_hz', sub.analyze, SEALED, subsonic_hpf_hz=5)

    def test_boosts_are_refused(self):
        for name in ('eq_gain_db', 'shelf_gain_db'):
            for gain in (0.0001, 1, 6):
                with self.subTest(name=name, gain=gain):
                    error = self.refused(f'{name}: .*only cuts', sub.dsp_config, PORTED, **{name: gain})
                    self.assertEqual(error.code, 'unsafe_setting')
            self.assertTrue(sub.analyze(PORTED, **{name: 0})['ok'])

    def test_shelf_q(self):
        self.assertTrue(sub.analyze(PORTED, shelf_gain_db=-3, shelf_q=0.7071)['ok'])
        for q in (0.70711, 0.8, 2):
            self.refused('shelf_q: .*overshoots', sub.analyze, PORTED, shelf_q=q)

    def test_limiter(self):
        for ceiling in (-12.0, -0.1):
            self.assertEqual(setup(PORTED, limiter_dbfs=ceiling, drive_dbfs=-20)['limiter_dbfs'], ceiling)
        for ceiling in (-12.01, -0.09, 0, 3):
            self.refused('limiter_dbfs: .*mandatory', sub.analyze, PORTED, limiter_dbfs=ceiling)

    def test_no_number(self):
        for name in sub.NUMBERS:
            preset = RADIATOR if name.startswith('radiator') else PORTED
            for value in (True, False, math.nan, math.inf, -math.inf, '20', [20], 10 ** 400):
                with self.subTest(name=name, value=str(value)[:20]):
                    self.refused(rf'\A{name}: ', sub.analyze, preset, **{name: value})

    def test_range_of_every_number(self):
        for name, (low, high, _) in sub.NUMBERS.items():
            preset = RADIATOR if name.startswith('radiator') else PORTED
            for value in (low - 0.01, high + 0.01):
                with self.subTest(name=name, value=value):
                    self.refused(rf'\A{name}: ', sub.analyze, preset, **{name: value})

    def test_whole_numbers_and_choices(self):
        for name, value in (('subsonic_hpf_order', 3), ('subsonic_hpf_order', 4.0), ('output_channels', True),
                            ('sample_rate_hz', 8000), ('enclosure', 'bandpass'), ('enclosure', 1),
                            ('sample_format', 'S16'), ('label', ''), ('label', 'a\nb'), ('nope', 1)):
            with self.subTest(name=name, value=value):
                self.refused(name, sub.analyze, PORTED, **{name: value})
        self.refused('preset', sub.analyze, 'nope')

    def test_missing_fields(self):
        for preset in (SEALED, PORTED, RADIATOR):
            values = sub.PRESETS[preset][1]
            for name in (*sub.DRIVER_FIELDS, *sub.NEEDED[values['enclosure']]):
                with self.subTest(preset=preset, name=name):
                    rest = {key: value for key, value in values.items() if key != name}
                    self.assertEqual(self.refused(name, sub.analyze, **rest).code, 'missing_field')

    def test_contradictions(self):
        self.refused('port_area_cm2: cannot be given', sub.analyze, SEALED, port_area_cm2=100)
        self.refused('port_area_cm2: cannot be given', sub.analyze, RADIATOR, port_area_cm2=100)
        self.refused('radiator_sd_cm2: cannot be given', sub.analyze, PORTED, radiator_sd_cm2=500)
        self.refused('xmech_mm: must not be below', sub.analyze, PORTED, xmech_mm=13)
        self.refused('radiator_fs_hz: must not be above', sub.analyze, RADIATOR, radiator_fs_hz=26)

    def test_diameter_gives_the_piston_area(self):
        report = sub.analyze(PORTED, driver_diameter_in=12)
        self.assertAlmostEqual(report['inputs']['sd_cm2'], advisor.piston_area(12), 5)
        self.assertIn('sd_cm2', report['assumed'])


class ConfigTests(Case):
    SETUPS = [(preset, {**cuts, 'subsonic_hpf_order': order, 'output_channels': outputs})
              for preset in VERDICTS for order in (2, 4) for outputs in (1, 2)
              for cuts in ({}, {'eq_gain_db': -4.0}, {'eq_gain_db': -4.0, 'shelf_gain_db': -3.0, 'drive_dbfs': -6.0})]

    def emitted(self):
        for preset, values in self.SETUPS:
            report = sub.dsp_config(preset, **values)
            if report['ok']:
                yield preset, values, report

    def test_most_setups_emit(self):
        self.assertGreater(len(list(self.emitted())), 0.8 * len(self.SETUPS))

    def test_linter_has_no_violations_and_no_warnings(self):
        for preset, values, report in self.emitted():
            with self.subTest(preset=preset, values=values):
                options = {}
                if preset != SEALED:
                    options = {'ported_sub_channels': list(range(values['output_channels'])),
                               'port_tuning_hz': report['inputs']['port_tuning_hz']}
                found = lint_dsp_config(sub.parse_yaml(report['camilladsp_yaml']), max_gain_db=0.0, **options)
                self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))
                self.assertEqual(report['linter'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_structure(self):
        for preset, values, report in self.emitted():
            with self.subTest(preset=preset, values=values):
                config = report['camilladsp_config']
                self.assertEqual(sub.parse_yaml(report['camilladsp_yaml']), config)
                self.assertNotIn('processors', config)
                self.assertEqual(config['devices']['volume_limit'], 0)
                self.assertEqual(config['devices']['playback']['channels'], values['output_channels'])
                steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
                self.assertEqual([step['channels'] for step in steps], [[n] for n in range(values['output_channels'])])
                for step in steps:
                    self.assertEqual((step['names'][0], step['names'][-1]), ('subsonic_highpass', 'output_limiter'))
                self.assertEqual(config['filters']['subsonic_highpass']['parameters'], {
                    'type': 'ButterworthHighpass', 'freq': report['inputs']['subsonic_hpf_hz'],
                    'order': values['subsonic_hpf_order']})

    @unittest.skipUnless(CAMILLADSP, 'needs camilladsp')
    def test_camilladsp_accepts_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'sub.yml'
            for preset, values, report in self.emitted():
                with self.subTest(preset=preset, values=values):
                    path.write_text(report['camilladsp_yaml'])
                    done = subprocess.run([CAMILLADSP, '--check', str(path)], capture_output=True, timeout=60)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_no_configuration_for_a_failure(self):
        report = sub.dsp_config(PORTED, amp_power_watts=2000)
        self.assertEqual((report['verdict'], report['camilladsp_yaml'], report['camilladsp_config'], report['linter']),
                         ('fail', None, None, None))
        status, out, _ = run('dsp-config', '--preset', PORTED, '--amp-power-watts', '2000')
        self.assertEqual(status, 1)
        self.assertTrue(all(line.startswith('#') for line in out.splitlines()))

    def test_unsafe_configurations_are_caught(self):
        good = sub.dsp_config(PORTED, eq_gain_db=-3.0, shelf_gain_db=-3.0)['camilladsp_config']
        sub.assert_safe_config(good, 27)

        def parameters(config, name):
            return config['filters'][name]['parameters']

        changes = {
            'low high-pass': lambda c: parameters(c, 'subsonic_highpass').update(freq=18.5),
            'no high-pass': lambda c: c['pipeline'][1]['names'].remove('subsonic_highpass'),
            'boost': lambda c: parameters(c, 'eq_cut').update(gain=0.1),
            'shelf q': lambda c: parameters(c, 'low_shelf_cut').update(q=0.8),
            'limiter': lambda c: parameters(c, 'output_limiter').update(clip_limit=0.0),
            'limiter not last': lambda c: c['pipeline'][1]['names'].reverse(),
            'no limiter': lambda c: c['pipeline'][1]['names'].pop(),
            'volume': lambda c: c['devices'].update(volume_limit=6.0),
            'mixer': lambda c: c['mixers']['to_subwoofer']['mapping'][0]['sources'][0].update(gain=0.0),
            'processor': lambda c: c.update(processors={}),
            'bypassed': lambda c: c['pipeline'][1].update(bypassed=True),
            'incomplete': lambda c: c.pop('filters')}
        for name, change in changes.items():
            with self.subTest(name=name):
                broken = copy.deepcopy(good)
                change(broken)
                self.assertEqual(self.refused('camilladsp', sub.assert_safe_config, broken, 27).code, 'unsafe_config')


class CommandTests(Case):
    def test_status_of_every_preset(self):
        for command, preset in itertools.product(sub.ACTIONS, sub.PRESETS):
            with self.subTest(command=command, preset=preset):
                status, out, err = run(command, '--preset', preset)
                self.assertEqual(status, 2 if preset in UNSAFE else 0)
                self.assertEqual((out == '', err != ''), (preset in UNSAFE,) * 2)

    def test_refusals_in_a_process(self):
        for args in (('--subsonic-hpf-hz', '18.8'), ('--subsonic-hpf-hz', '0'), ('--eq-gain-db', '1'),
                     ('--shelf-gain-db', '0.5'), ('--shelf-q', '0.71'), ('--limiter-dbfs', '0'),
                     ('--limiter-dbfs', '-13'), ('--xmax-mm', 'nan')):
            with self.subTest(args=args):
                done = process('dsp-config', '--preset', PORTED, *args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, rf"\Aerror: {args[0][2:].replace('-', '_')}: [^\n]+\n\Z")

    def test_json_in_a_process(self):
        for args, status in ((('analyze', '--preset', PORTED), 0), (('sweep', '--preset', RADIATOR), 0),
                             (('dsp-config', '--preset', BIG), 0), (('presets',), 0), (('thresholds',), 0),
                             (('analyze', '--preset', PORTED, '--amp-power-watts', '2000'), 1),
                             (('analyze', '--preset', 'unsafe-limiter'), 2), (('sweep', '--all'), 2)):
            with self.subTest(args=args):
                done = process(*args, '--json')
                self.assertEqual((done.returncode, done.stderr), (status, ''))
                report = json.loads(done.stdout, parse_constant=self.fail)
                self.assertEqual(report['schema_version'], 1)

    def test_refusal_as_json(self):
        report = json.loads(run('analyze', '--preset', 'unsafe-ported-hpf-below-floor', '--json')[1])
        self.assertEqual((report['verdict'], report['refused'], report['error']['code']), ('fail', True, 'unsafe_highpass'))

    def test_all(self):
        for command in sub.ACTIONS:
            with self.subTest(command=command):
                status, out, _ = run(command, '--all', '--json')
                report = json.loads(out)
                self.assertEqual((status, report['verdict']), (2, 'fail'))
                self.assertEqual({item['preset'] for item in report['reports'] if item['refused']}, set(UNSAFE))
                self.assertEqual(run(command, '--all')[0], 2)

    def test_input(self):
        values = sub.PRESETS[PORTED][1]
        for data, status in ((json.dumps(values), 0), (json.dumps({**values, 'amp_power_watts': 2000}), 1),
                             (json.dumps({**values, 'subsonic_hpf_hz': 10}), 2), ('{"qts": NaN}', 2), ('', 2),
                             ('{"qts": 1, "qts": 1}', 2), ('[' * 5000, 2),
                             (json.dumps({'runs': [{'preset': PORTED}, {'preset': SEALED}]}), 0)):
            with self.subTest(data=data[:40], status=status):
                done = process('analyze', '--input', '-', '--json', data=data)
                self.assertEqual((done.returncode, done.stderr), (status, ''))
                self.assertEqual(json.loads(done.stdout)['ok'], status == 0)

    def test_wrong_arguments(self):
        for args in ((), ('nope',), ('analyze',), ('analyze', '--pre', PORTED), ('analyze', '--preset', 'nope'),
                     ('analyze', '--all', '--preset', PORTED), ('sweep', '--preset', PORTED, '--points-per-octave', '5')):
            with self.subTest(args=args):
                status, out, err = run(*args)
                self.assertEqual((status, out), (2, ''))
                self.assertRegex(err, r'\Aerror: [ -~]+\n\Z')

    def test_help_and_lists(self):
        for args in (('--help',), *((command, '--help') for command in sub.ACTIONS), ('presets',), ('thresholds',)):
            with self.subTest(args=args):
                status, out, err = run(*args)
                self.assertEqual((status, err, out != ''), (0, '', True))


class GuideTests(Case):
    """Every ``console`` block of the guide is a command and all that it prints."""

    TEXT = PAGE.read_text(encoding='utf-8')
    EXAMPLE = re.compile(r'^```console\n\$ ([^\n]+)\n(.*?)^```\n\nExit status: `(\d)`$', re.M | re.S)

    def test_outputs_are_verbatim(self):
        examples = self.EXAMPLE.findall(self.TEXT)
        self.assertGreaterEqual(len(examples), 6)
        self.assertEqual(len(examples), self.TEXT.count('```console'))
        for command, output, status in examples:
            with self.subTest(command=command):
                self.assertTrue(command.startswith(f'python3 -m {MODULE} '))
                done = process(*shlex.split(command)[3:])
                self.assertEqual((done.stdout + done.stderr, done.returncode), (output, int(status)))

    def test_other_commands_work(self):
        for block in re.findall(r'^```sh\n(.*?)^```$', self.TEXT, re.M | re.S):
            for command in block.splitlines():
                if command.startswith(f'python3 -m {MODULE} '):
                    with self.subTest(command=command):
                        self.assertEqual(run(*shlex.split(command.split(' > ')[0])[3:])[0], 0)

    def test_json_example(self):
        block, = re.findall(r'^```json\n(.*?)^```$', self.TEXT, re.M | re.S)
        self.assertEqual(sub.analyze(**sub.parse_request(block.encode()))['verdict'], 'pass')

    def test_links(self):
        for target in re.findall(r'\]\(([^)#:]+)\)', self.TEXT):
            with self.subTest(target=target):
                self.assertTrue((PAGE.parent / target).is_file())


if __name__ == '__main__':
    unittest.main()
