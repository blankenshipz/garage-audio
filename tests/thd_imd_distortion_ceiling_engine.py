"""The distortion ceiling engine: harmonics, intermodulation, ceilings, protection, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/thd_imd_distortion_ceiling_engine.py.
"""
import ast
import contextlib
import dataclasses
import io
import json
import math
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter
from garage_audio import thd_imd_distortion_ceiling_engine as dc

MODULE = ROOT / 'garage_audio/thd_imd_distortion_ceiling_engine.py'
DOC = ROOT / 'docs/thd-imd-distortion-ceiling-engine.md'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '80', '', [80], {}, 1j, b'80', 10 ** 400)
FULLRANGE, RELIEVED = 'compact_5in_fullrange_imd_warning', 'compact_5in_with_80hz_sub_hpf'
PRO, HORN = 'pro_12in_pa_high_spl', 'biamp_horn_tweeter_clean_ceiling'
STATUS = {FULLRANGE: 'WARN', RELIEVED: 'PASS', PRO: 'PASS', HORN: 'PASS'}
UNSAFE = ('unsafe_tweeter_hpf_500hz', 'unsafe_limiter')
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs',
               'operating_point', 'ceilings', 'highpass_relief', 'safe_settings', 'knee_hz', 'curve', 'findings',
               'recommendations', 'warnings', 'violations', 'assumptions', 'safety_note'}
# Setups besides the presets, whose settings have to pass the linter as well.
VARIANTS = {
    'too_loud': (RELIEVED, {'target_spl_db': 95.0}),
    'absurd': (FULLRANGE, {'target_spl_db': 130.0}),
    'second_order': (RELIEVED, {'hpf_order': 2}),
    'shelf': (RELIEVED, {'shelf_gain_db': -6.0, 'shelf_freq_hz': 200.0}),
    'biamped_ported_woofer': (PRO, {'bi_amped': True, 'tweeter_hpf_hz': 1600.0, 'probe_hz': 4000.0}),
    'biamped_and_loud': (PRO, {'bi_amped': True, 'tweeter_hpf_hz': 800.0, 'target_spl_db': 112.0}),
    'tweeter_at_the_floor': (HORN, {'tweeter_hpf_hz': 800.0, 'target_spl_db': 115.0}),
    'tweeter_shelf': (HORN, {'shelf_gain_db': -24.0, 'shelf_freq_hz': 20.0}),
    'ported_sub': (PRO, {'driver_class': 'subwoofer', 'hpf_hz': 0, 'bass_hz': 25.0, 'port_tuning_hz': 30.0,
                         'subsonic_hpf_hz': 21.0, 'target_thd_pct': 10.0, 'target_spl_db': 85.0, 'probe_hz': 200.0}),
    'low_limiter': (HORN, {'limiter_dbfs': -12.0}),
}


def audit(preset=RELIEVED, **values):
    return dc.audit_distortion_ceiling(preset, **values)


def setup(preset=RELIEVED, **values):
    return audit(preset, **values).setup


def run(*args):
    """(exit status, stdout, stderr) of the command, in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = dc.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def module(*args):
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.thd_imd_distortion_ceiling_engine', *args],
                          cwd=ROOT, capture_output=True, text=True, timeout=60)


def scalar(text):
    if text.startswith('['):
        return [scalar(item.strip()) for item in text[1:-1].split(',')]
    if text in ('true', 'false'):
        return text == 'true'
    for kind in (int, float):
        with contextlib.suppress(ValueError):
            return kind(text)
    return text


def parse_yaml(text):
    """The small part of YAML that a snippet uses: nested maps, a list of maps, and lists in brackets."""
    root = {}
    stack = [(-1, root)]
    pipeline = None
    for line in text.splitlines():
        line = line.split('  #')[0].rstrip()
        indent, body = len(line) - len(line.lstrip()), line.strip()
        if body == 'pipeline:':
            pipeline = root['pipeline'] = []
            continue
        if pipeline is not None:
            if body.startswith('- '):
                pipeline.append({})
                body = body[2:]
            key, value = body.split(': ', 1)
            pipeline[-1][key] = scalar(value)
            continue
        while stack[-1][0] >= indent:
            stack.pop()
        key, _, value = body.partition(':')
        if value:
            stack[-1][1][key] = scalar(value.strip())
        else:
            stack[-1][1][key] = {}
            stack.append((indent, stack[-1][1][key]))
    return root


class Case(unittest.TestCase):
    def refuses(self, name, call, *args, code=None, **values):
        with self.assertRaises(dc.DistortionCeilingError) as caught:
            call(*args, **values)
        self.assertTrue(caught.exception.message.startswith(name), caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)


class MathTests(Case):
    def test_xmax_alone_is_ten_percent(self):
        self.assertAlmostEqual(dc.thd_percent(*dc.harmonics(1.0)), 10.0)

    def test_the_knee_alone_is_one_percent(self):
        self.assertAlmostEqual(dc.thd_percent(*dc.harmonics(0.0, 1.0)), 1.0)

    def test_harmonics(self):
        second, third = dc.harmonics(0.5, 0.5)
        self.assertAlmostEqual(second, 3.4)
        self.assertAlmostEqual(third, 2.15)

    def test_no_signal_no_distortion(self):
        self.assertEqual(dc.harmonics(0, 0), (0, 0))

    def test_order_of_the_harmonics(self):
        """Twice the excursion doubles H2 and gives four times H3."""
        one, two = dc.harmonics(0.1), dc.harmonics(0.2)
        self.assertAlmostEqual(two[0] / one[0], 2)
        self.assertAlmostEqual(two[1] / one[1], 4)

    def test_thd_is_the_root_of_the_squares(self):
        self.assertAlmostEqual(dc.thd_percent(3, 4), 5)

    def test_sinad_of_one_percent(self):
        self.assertAlmostEqual(dc.sinad_db(1.0), 40, delta=0.01)

    def test_sinad_ends_at_the_noise(self):
        self.assertAlmostEqual(dc.sinad_db(0), 80, delta=0.001)

    def test_sinad_falls_with_thd_and_stays_positive(self):
        values = [dc.sinad_db(item) for item in (0, 0.01, 0.1, 1, 10, 100, 1000)]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertGreater(values[-1], 0)

    def test_excursion_by_hand(self):
        pascal = 20e-6 * 10 ** (94 / 20)
        volume = math.sqrt(2) * pascal / (2 * math.pi * 1.2 * 100 ** 2)
        self.assertAlmostEqual(dc.cone_excursion_mm(94, 100, 200), volume / 0.02 * 1000)

    def test_excursion_rises_as_one_over_f_squared(self):
        self.assertAlmostEqual(dc.cone_excursion_mm(90, 40, 90) / dc.cone_excursion_mm(90, 80, 90), 4)

    def test_excursion_doubles_every_6_db(self):
        self.assertAlmostEqual(dc.cone_excursion_mm(90 + 20 * math.log10(2), 50, 90)
                               / dc.cone_excursion_mm(90, 50, 90), 2)

    def test_a_horn_and_a_larger_cone_relieve(self):
        self.assertAlmostEqual(dc.cone_excursion_mm(110, 1000, 10, 20) * 10, dc.cone_excursion_mm(110, 1000, 10))
        self.assertAlmostEqual(dc.cone_excursion_mm(90, 50, 180) * 2, dc.cone_excursion_mm(90, 50, 90))

    def test_doppler_is_the_rule_of_klipsch(self):
        """0.033 % per inch of peak excursion and Hz."""
        self.assertAlmostEqual(dc.doppler_imd_pct(25.4, 1000) / 1000, 0.033, delta=0.0002)

    def test_doppler_is_linear(self):
        one = dc.doppler_imd_pct(1, 1000)
        self.assertAlmostEqual(dc.doppler_imd_pct(2, 1000), 2 * one)
        self.assertAlmostEqual(dc.doppler_imd_pct(1, 3000), 3 * one)

    def test_amplitude_imd_from_the_polynomial(self):
        """The sidebands of y = x + a x^2 + b x^3 for two tones, from a discrete Fourier transform."""
        size, low, high, a, b, loud, quiet = 1024, 10, 200, 0.1, 0.05, 1.0, 0.01
        wave = [loud * math.cos(2 * math.pi * low * n / size) + quiet * math.cos(2 * math.pi * high * n / size)
                for n in range(size)]
        output = [x + a * x * x + b * x ** 3 for x in wave]

        def line(k):
            return 2 / size * abs(sum(y * complex(math.cos(2 * math.pi * k * n / size),
                                                  math.sin(2 * math.pi * k * n / size))
                                      for n, y in enumerate(output)))
        sidebands = math.sqrt(sum(line(high + k * low) ** 2 for k in (-2, -1, 1, 2))) / quiet
        self.assertAlmostEqual(dc.amplitude_imd_pct(100 * line(2 * low), 100 * line(3 * low)), 100 * sidebands,
                               delta=0.02)

    def test_imd_adds_in_quadrature(self):
        whole = dc.imd_percent(1, 0.5, 2, 1000)
        self.assertAlmostEqual(whole ** 2, dc.amplitude_imd_pct(1, 0.5) ** 2 + dc.doppler_imd_pct(2, 1000) ** 2)

    def test_highpass_at_the_corner(self):
        for order in (2, 4):
            self.assertAlmostEqual(20 * math.log10(dc.highpass_gain(80, 80, order)), -3.01, places=2)
        self.assertAlmostEqual(20 * math.log10(dc.highpass_gain(1600, 1600, 4, True)), -6.02, places=2)

    def test_highpass_slope(self):
        for order in (2, 4):
            fall = 20 * math.log10(dc.highpass_gain(2, 80, order) / dc.highpass_gain(1, 80, order))
            self.assertAlmostEqual(fall, 6.02 * order, delta=0.01)

    def test_highpass_agrees_with_the_linter(self):
        """|H| of the model is that of the filters in the snippet, but for the frequency warping of digital filters."""
        for name in (RELIEVED, PRO, HORN):
            item = setup(name)
            points = [50.0, 80.0, 100.0, 500.0, 1600.0]
            answer = dsp_linter.analyze_chain_response(dc.build_camilladsp_config(item), frequencies_hz=points)
            for freq, level in zip(points, answer['channels'][0]['magnitude_db']):
                self.assertAlmostEqual(20 * math.log10(dc._gain_at(item, freq)), level, delta=0.2)

    def test_subsonic_floor(self):
        self.assertEqual(dc.subsonic_floor_hz(20), 18)
        self.assertAlmostEqual(dc.subsonic_floor_hz(50), 35)

    def test_functions_refuse_what_is_no_number(self):
        for value in NOT_NUMBERS:
            with self.subTest(value=repr(value)[:20]):
                self.refuses('excursion_ratio', dc.harmonics, value)
                self.refuses('thd_pct', dc.sinad_db, value)
                self.refuses('spl_db_1m', dc.cone_excursion_mm, value, 50, 90)
                self.refuses('excursion_mm', dc.doppler_imd_pct, value, 1000)


class MonotonicTests(Case):
    def test_everything_rises_with_the_spl(self):
        for name in STATUS:
            item = setup(name)
            points = [dc.operating_point(item, spl) for spl in range(50, 131, 4)]
            for field in ('thd_pct', 'h2_pct', 'h3_pct', 'imd_pct', 'doppler_imd_pct', 'excursion_ratio'):
                values = [getattr(point, field) for point in points]
                with self.subTest(preset=name, field=field):
                    self.assertTrue(all(one < two for one, two in zip(values, values[1:])))
            sinad = [point.sinad_db for point in points]
            self.assertTrue(all(one > two for one, two in zip(sinad, sinad[1:])))

    def test_thd_rises_with_the_excursion(self):
        values = [dc.thd_percent(*dc.harmonics(step / 20, 0.5)) for step in range(41)]
        self.assertTrue(all(one < two for one, two in zip(values, values[1:])))

    def test_more_xmax_is_cleaner(self):
        values = [audit(FULLRANGE, xmax_mm=item) for item in (3.0, 4.0, 6.0, 10.0)]
        self.assertEqual([item.operating_point.thd_pct for item in values],
                         sorted((item.operating_point.thd_pct for item in values), reverse=True))
        self.assertEqual([item.ceilings.spl_3pct_db for item in values],
                         sorted(item.ceilings.spl_3pct_db for item in values))

    def test_deeper_bass_is_dirtier(self):
        values = [audit(FULLRANGE, bass_hz=item).operating_point.thd_pct for item in (100.0, 80.0, 60.0, 50.0, 40.0)]
        self.assertEqual(values, sorted(values))

    def test_a_higher_corner_relieves_more(self):
        points = [audit(hpf_hz=item).operating_point for item in (60.0, 80.0, 90.0, 100.0, 120.0)]
        for field in ('excursion_ratio', 'imd_pct', 'thd_pct'):
            values = [getattr(point, field) for point in points]
            self.assertEqual(values, sorted(values, reverse=True))

    def test_curve_rises_towards_the_bass_without_a_highpass(self):
        values = [item.thd_pct for item in audit(FULLRANGE).curve]
        self.assertEqual(values, sorted(values, reverse=True))


class ReliefTests(Case):
    def test_an_80_hz_highpass_cuts_the_imd_of_a_5_inch_woofer(self):
        before, after = audit(FULLRANGE).operating_point, audit(RELIEVED).operating_point
        self.assertLess(after.excursion_ratio, before.excursion_ratio / 3)
        self.assertLess(after.doppler_imd_pct, before.doppler_imd_pct / 3)
        self.assertLess(after.imd_pct, before.imd_pct / 3)

    def test_relief_is_the_two_operating_points(self):
        relief = audit(FULLRANGE).highpass_relief
        before, after = audit(FULLRANGE).operating_point, audit(RELIEVED).operating_point
        self.assertEqual((relief.before_hz, relief.after_hz), (None, 80))
        self.assertEqual((relief.imd_pct_before, relief.imd_pct_after), (before.imd_pct, after.imd_pct))
        self.assertEqual((relief.excursion_ratio_before, relief.excursion_ratio_after),
                         (before.excursion_ratio, after.excursion_ratio))
        self.assertAlmostEqual(relief.imd_reduction_pct, 100 * (1 - after.imd_pct / before.imd_pct))

    def test_80_to_100_hz_on_small_woofers(self):
        for area, xmax in ((90.0, 4.0), (135.0, 5.0)):
            for corner in (80.0, 90.0, 100.0):
                with self.subTest(area=area, corner=corner):
                    relief = dc.highpass_relief(setup(FULLRANGE, sd_cm2=area, xmax_mm=xmax), corner)
                    self.assertGreater(relief.imd_reduction_pct, 50)
                    self.assertGreater(relief.ceiling_gain_db, 6)

    def test_a_second_order_highpass_helps_less(self):
        self.assertGreater(audit(hpf_order=2).operating_point.excursion_ratio,
                           audit(hpf_order=4).operating_point.excursion_ratio)

    def test_a_tweeter_is_compared_with_the_floor(self):
        relief = audit(HORN).highpass_relief
        self.assertEqual((relief.before_hz, relief.after_hz), (800, 1600))
        self.assertLess(relief.imd_pct_after, relief.imd_pct_before)

    def test_zero_removes_the_highpass(self):
        self.assertEqual(audit(RELIEVED, hpf_hz=0).operating_point, audit(FULLRANGE).operating_point)

    def test_a_corner_is_needed(self):
        self.refuses('corner_hz', dc.highpass_relief, setup(), None)


class CeilingTests(Case):
    def test_order(self):
        for name, values in [*((name, {}) for name in STATUS), *VARIANTS.values()]:
            with self.subTest(preset=name, values=values):
                tops = audit(name, **values).ceilings
                self.assertLessEqual(tops.spl_1pct_db, tops.spl_3pct_db)
                self.assertLessEqual(tops.spl_3pct_db, tops.spl_10pct_db)

    def test_the_ceiling_has_exactly_this_thd(self):
        for name in STATUS:
            item = setup(name)
            for thd in dc.THD_TARGETS:
                point = dc.operating_point(item, dc.ceiling_spl(item, thd))
                self.assertAlmostEqual(point.thd_pct, thd, places=6)

    def test_margins(self):
        tops = audit().ceilings
        self.assertAlmostEqual(tops.margin_1pct_db, tops.spl_1pct_db - 80)
        self.assertAlmostEqual(tops.margin_10pct_db, tops.spl_10pct_db - 80)
        self.assertEqual(tops.headroom_margin_db, tops.margin_3pct_db)

    def test_headroom_follows_the_target(self):
        for thd, field in ((1, 'margin_1pct_db'), (3, 'margin_3pct_db'), (10, 'margin_10pct_db')):
            tops = audit(target_thd_pct=thd).ceilings
            self.assertEqual(tops.headroom_margin_db, getattr(tops, field))

    def test_twice_the_distance_costs_6_db(self):
        near, far = (audit(listening_distance_m=item).ceilings for item in (1.0, 2.0))
        self.assertAlmostEqual(near.spl_3pct_db - far.spl_3pct_db, 20 * math.log10(2), places=6)

    def test_amplifier(self):
        self.assertAlmostEqual(audit().ceilings.amplifier_max_spl_db,
                               86 + 10 * math.log10(50) - 20 * math.log10(2))
        short = audit(amp_power_w=1.0, target_spl_db=81.0)
        self.assertIn('AMPLIFIER_SHORT', [item.code for item in short.findings])

    def test_knee_frequency(self):
        report = audit(FULLRANGE)
        above = dataclasses.replace(report.setup, bass_hz=report.knee_hz)
        below = dataclasses.replace(report.setup, bass_hz=report.knee_hz / 1.05)
        self.assertLessEqual(dc.operating_point(above).thd_pct, 3)
        self.assertGreater(dc.operating_point(below).thd_pct, 3)
        self.assertIsNone(audit(FULLRANGE, target_spl_db=130.0).knee_hz)

    def test_curve_from_20_hz_to_20_khz(self):
        for name in STATUS:
            report = audit(name)
            self.assertEqual((report.curve[0].freq_hz, report.curve[-1].freq_hz), (20, 20000))
            for point in report.curve:
                self.assertLessEqual(point.ceiling_spl_db, report.ceilings.amplifier_max_spl_db)

    def test_only_the_three_targets(self):
        for value in (2, 0, 3.1, *NOT_NUMBERS):
            self.refuses('target_thd_pct', audit, target_thd_pct=value)


class ProtectionTests(Case):
    def test_limiter(self):
        for value in (0.0, -0.09, 0.1, 3.0, -12.1, -60.0):
            self.refuses('limiter_dbfs', audit, limiter_dbfs=value, code='unsafe_config')
        for value in (-12.0, -0.1):
            self.assertEqual(audit(limiter_dbfs=value).setup.limiter_dbfs, value)

    def test_shelf(self):
        for value in (0.001, 3.0):
            self.refuses('shelf_gain_db', audit, shelf_gain_db=value, code='unsafe_config')
        for value in (0.7072, 1.0):
            self.refuses('shelf_q', audit, shelf_q=value, code='unsafe_config')

    def test_tweeter_highpass_floor(self):
        for value in (20.0, 500.0, 799.9):
            self.refuses('tweeter_hpf_hz', audit, HORN, tweeter_hpf_hz=value, code='unsafe_config')
        self.assertEqual(audit(HORN, tweeter_hpf_hz=800).setup.tweeter_hpf_hz, 800)

    def test_tweeter_highpass_is_mandatory(self):
        self.refuses('tweeter_hpf_hz', audit, RELIEVED, bi_amped=True, code='unsafe_config')
        values = {**dc.PRESETS[HORN]}
        del values['description'], values['tweeter_hpf_hz']
        self.refuses('tweeter_hpf_hz', audit, None, **values, code='unsafe_config')

    def test_subsonic_highpass(self):
        self.refuses('subsonic_hpf_hz', audit, PRO, subsonic_hpf_hz=34.9, code='unsafe_config')
        self.refuses('subsonic_hpf_hz', audit, PRO, port_tuning_hz=20, subsonic_hpf_hz=17.9, code='unsafe_config')
        self.refuses('subsonic_hpf_hz', audit, RELIEVED, port_tuning_hz=45.0, code='unsafe_config')
        self.assertEqual(audit(PRO, subsonic_hpf_hz=35.0).setup.subsonic_hpf_hz, 35)

    def test_fields_that_do_not_belong_together(self):
        self.refuses('hpf_hz', audit, HORN, hpf_hz=80.0)
        self.refuses('port_tuning_hz', audit, HORN, port_tuning_hz=80.0)
        self.refuses('tweeter_hpf_hz', audit, RELIEVED, tweeter_hpf_hz=2000.0)
        self.refuses('subsonic_hpf_hz', audit, RELIEVED, subsonic_hpf_hz=30.0)
        self.refuses('probe_hz', audit, HORN, probe_hz=3000.0)

    def test_every_number_is_checked(self):
        for name in dc.LIMITS:
            low, high, _ = dc.LIMITS[name]
            for value in (*NOT_NUMBERS, low - 0.01, high + 0.01):
                with self.subTest(name=name, value=repr(value)[:20]):
                    self.refuses(name, audit, **{name: value})

    def test_every_optional_number_is_checked(self):
        for name, preset in (('hpf_hz', RELIEVED), ('tweeter_hpf_hz', HORN), ('port_tuning_hz', PRO),
                             ('subsonic_hpf_hz', PRO), ('shelf_freq_hz', RELIEVED)):
            low, high, _ = dc.OPTIONAL_LIMITS[name]
            for value in (*NOT_NUMBERS, low - 0.01, high + 0.01):
                with self.subTest(name=name, value=repr(value)[:20]):
                    self.refuses(name, audit, preset, **{name: value})

    def test_names_and_flags(self):
        for value in ('', 'horn', 1, True, ['woofer'], 'WOOFER'):
            self.refuses('driver_class', audit, driver_class=value)
        for value in (0, 1, 'true', NAN):
            self.refuses('bi_amped', audit, bi_amped=value)
        for value in (3, 8, True, NAN, '4'):
            self.refuses('hpf_order', audit, hpf_order=value)

    def test_unknown_and_missing(self):
        self.refuses('volume', audit, volume=1, code='unknown_field')
        self.refuses('driver_class', audit, None, code='missing_field')
        self.refuses('preset', audit, 'unknown')

    def test_assert_cut_only(self):
        self.assertTrue(dc.assert_cut_only((0, -3.0), 0.7071, -0.1))
        self.refuses('gains_db[1]', dc.assert_cut_only, (0, 0.1))
        self.refuses('gains_db', dc.assert_cut_only, 3)
        self.refuses('shelf_q', dc.assert_cut_only, (), 0.8)
        self.refuses('limiter_dbfs', dc.assert_cut_only, (), None, 0)

    def test_assert_cut_only_scans_a_snippet(self):
        text = audit(target_spl_db=95.0).safe_settings.camilladsp_yaml
        self.assertTrue(dc.assert_cut_only(camilladsp_yaml=text))
        for old, new in (('gain: -', 'gain: '), ('q: 0.7071', 'q: 0.9'), ('clip_limit: -', 'clip_limit: '),
                         ('Lowshelf', 'Peaking'), ('type: Limiter', 'type: Volume'), ('q: 0.7071', 'x: 1'),
                         (', distortion_limiter]', ']')):
            with self.subTest(new=new):
                self.assertIn(old, text)
                self.refuses('camilladsp_yaml', dc.assert_cut_only, camilladsp_yaml=text.replace(old, new))
        self.refuses('camilladsp_yaml', dc.assert_cut_only, camilladsp_yaml=1)


class SettingsTests(Case):
    def cases(self):
        for name, (preset, values) in {**{name: (name, {}) for name in STATUS}, **VARIANTS}.items():
            with self.subTest(case=name):
                yield audit(preset, **values)

    def test_the_linter_accepts_every_snippet(self):
        """The YAML text itself is linted, not the dict that it was made from."""
        for report in self.cases():
            safe, item = report.safe_settings, report.setup
            answer = dsp_linter.lint_dsp_config(parse_yaml(safe.camilladsp_yaml), **dc.lint_options(item))
            self.assertEqual((answer['verdict'], answer['violations'], answer['warnings']), ('pass', [], []))
            self.assertEqual((safe.lint_verdict, safe.lint_violations, safe.lint_warnings), ('pass', 0, 0))

    def test_the_linter_checks_tweeter_and_port(self):
        """The options are not empty: the same check fails without the filter."""
        for name, wanted in ((HORN, 'tweeter_highpass'), (PRO, 'port_subsonic')):
            item = setup(name)
            config = dc.build_camilladsp_config(item)
            for step in config['pipeline']:
                step['names'] = [other for other in step['names'] if other not in (wanted, 'excursion_highpass')]
            self.assertTrue(dsp_linter.lint_dsp_config(config, **dc.lint_options(item))['violations'])

    def test_yaml_is_the_config(self):
        for item in map(setup, STATUS):
            self.assertEqual(parse_yaml(dc.render_camilladsp_yaml(item)), dc.build_camilladsp_config(item))

    def test_settings_are_within_the_bounds(self):
        for report in self.cases():
            safe = report.safe_settings
            self.assertTrue(-12 <= safe.limiter_dbfs <= -0.1)
            self.assertLessEqual(safe.limiter_dbfs, report.setup.limiter_dbfs)
            self.assertLessEqual(safe.trim_db, 0)
            self.assertLessEqual(safe.shelf_gain_db, report.setup.shelf_gain_db)
            self.assertLessEqual(safe.shelf_q, 0.7071)
            self.assertGreaterEqual(safe.highpass_hz or 0, report.setup.corner_hz or 0)

    def test_full_scale_stays_below_the_knee(self):
        """A sine at 0 dBFS after trim and limiter gives at most the target THD."""
        for report in self.cases():
            safe, item = report.safe_settings, report.setup
            loudest = report.ceilings.amplifier_max_spl_db + min(safe.trim_db, safe.limiter_dbfs)
            self.assertLessEqual(loudest, safe.clean_spl_db + 1e-6)
            self.assertEqual(safe.limiter_reaches, safe.trim_db == 0)
            self.assertAlmostEqual(safe.clean_spl_db, dc.ceiling_spl(
                item.with_corner(safe.highpass_hz), item.target_thd_pct))

    def test_the_lowest_corner_that_is_enough(self):
        safe = audit(FULLRANGE, target_spl_db=86.0).safe_settings
        self.assertTrue(safe.target_reached)
        self.assertGreater(safe.highpass_hz, 80)
        for corner in (item for item in dc.HPF_STEPS['midwoofer'] if item < safe.highpass_hz):
            self.assertLess(dc.ceiling_spl(setup(hpf_hz=corner), 3), 86)

    def test_a_clean_setup_keeps_its_highpass(self):
        self.assertEqual(audit(hpf_hz=70.0).safe_settings.highpass_hz, 70)

    def test_a_shelf_only_where_no_highpass_is_enough(self):
        self.assertEqual(audit(FULLRANGE).safe_settings.shelf_gain_db, 0)
        safe = audit(FULLRANGE, target_spl_db=95.0).safe_settings
        self.assertFalse(safe.target_reached)
        self.assertLess(safe.shelf_gain_db, 0)

    def test_a_biamped_woofer_brings_its_tweeter(self):
        preset, values = VARIANTS['biamped_ported_woofer']
        config = parse_yaml(audit(preset, **values).safe_settings.camilladsp_yaml)
        self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
        self.assertIn('tweeter_highpass', config['pipeline'][1]['names'])
        self.assertIn('woofer_lowpass', config['pipeline'][0]['names'])


class VerdictTests(Case):
    def test_limits(self):
        self.assertEqual(dc.distortion_verdict(3.0, 0.7, 10.0), ('PASS', 'PASS', 'PASS'))
        self.assertEqual(dc.distortion_verdict(3.01, 0.71, 10.01), ('WARN', 'WARN', 'WARN'))
        self.assertEqual(dc.distortion_verdict(10.01, 1.01, 99.0), ('FAIL', 'FAIL', 'WARN'))
        self.assertEqual(dc.distortion_verdict(9.0, 0.1, 1.0, 10)[0], 'PASS')

    def test_too_loud_fails(self):
        report = audit(target_spl_db=95.0)
        self.assertEqual((report.status, report.ok), ('FAIL', False))
        self.assertTrue(report.recommendations())

    def test_a_pass_recommends_nothing(self):
        self.assertEqual(audit().recommendations(), ())

    def test_the_warning_names_the_highpass(self):
        self.assertIn('80 Hz', audit(FULLRANGE).recommendations()[0])


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(set(dc.PRESETS), {*STATUS, *UNSAFE})
        self.assertEqual(set(dc.UNSAFE_PRESETS), set(UNSAFE))

    def test_status(self):
        for name, status in STATUS.items():
            self.assertEqual(audit(name).status, status, name)

    def test_unsafe_presets_are_refused(self):
        self.refuses('tweeter_hpf_hz', audit, UNSAFE[0], code='unsafe_config')
        self.refuses('limiter_dbfs', audit, UNSAFE[1], code='unsafe_config')

    def test_the_two_bookshelves_differ_only_in_the_highpass(self):
        one, two = (dict(dc.PRESETS[name]) for name in (FULLRANGE, RELIEVED))
        self.assertEqual(two.pop('hpf_hz'), 80)
        self.assertEqual({**one, 'description': ''}, {**two, 'description': ''})

    def test_the_list_is_a_copy(self):
        dc.list_presets()[PRO]['hpf_hz'] = 1
        self.assertEqual(dc.PRESETS[PRO]['hpf_hz'], 80)

    def test_stated_values_win_and_none_does_not(self):
        self.assertEqual(setup(target_spl_db=70, xmax_mm=None).target_spl_db, 70)
        self.assertEqual(setup(xmax_mm=None).xmax_mm, 4)


class ReportTests(Case):
    def test_keys_and_flags(self):
        report = audit().to_dict()
        self.assertEqual(set(report), REPORT_KEYS)
        self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))

    def test_inputs_give_the_same_report(self):
        for name in STATUS:
            report = audit(name).to_dict()
            again = audit(None, **report['inputs']).to_dict()
            self.assertEqual({**again, 'preset': name}, report)

    def test_plain_json(self):
        for name in STATUS:
            report = audit(name).to_dict()
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            audit().setup.limiter_dbfs = 0


class CommandLineTests(Case):
    def test_safe_presets(self):
        for name, status in STATUS.items():
            code, out, err = run('--preset', name)
            self.assertEqual((code, err), (0, ''))
            self.assertTrue(out.startswith(f'Distortion ceiling: {status} ({name})'))

    def test_json(self):
        for name in STATUS:
            code, out, err = run('--preset', name, '--json')
            self.assertEqual((code, err), (0, ''))
            self.assertEqual(json.loads(out), audit(name).to_dict())

    def test_unsafe_presets(self):
        for name in UNSAFE:
            code, out, err = run('--preset', name)
            self.assertEqual((code, out), (2, ''))
            self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    def test_unsafe_presets_with_json(self):
        for name in UNSAFE:
            code, out, err = run('--preset', name, '--json')
            self.assertEqual((code, json.loads(out)['code']), (2, 'unsafe_config'))
            self.assertTrue(err.startswith('error: '))

    def test_unsafe_options(self):
        for preset, *options in ((RELIEVED, '--limiter-dbfs', '0'), (RELIEVED, '--limiter-dbfs', '-13'),
                                 (RELIEVED, '--shelf-gain-db', '1'), (RELIEVED, '--shelf-q', '0.8'),
                                 (RELIEVED, '--bi-amped'), (HORN, '--tweeter-hpf-hz', '799'),
                                 (PRO, '--subsonic-hpf-hz', '30'), (RELIEVED, '--target-spl-db', 'nan'),
                                 (RELIEVED, '--xmax-mm', 'inf')):
            with self.subTest(options=options):
                self.assertEqual(run('--preset', preset, *options)[0], 2)

    def test_fail_is_one(self):
        self.assertEqual(run('--preset', RELIEVED, '--target-spl-db', '95')[0], 1)

    def test_all(self):
        code, out, _ = run('--all')
        self.assertEqual(code, 0)
        self.assertEqual(out.count('Distortion ceiling: '), 4)
        self.assertEqual(out.count('  REFUSED  '), 2)

    def test_all_json(self):
        code, out, _ = run('--all', '--json')
        answer = json.loads(out)
        self.assertEqual((code, answer['ok'], answer['status']), (0, True, 'WARN'))
        self.assertEqual([item['preset'] for item in answer['reports']], list(STATUS))
        self.assertEqual([item['preset'] for item in answer['refused']], list(UNSAFE))

    def test_all_with_an_unsafe_option(self):
        self.assertEqual(run('--all', '--limiter-dbfs', '0')[0], 2)

    def test_list_presets(self):
        code, out, _ = run('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()[1:]]), (0, list(dc.PRESETS)))
        self.assertEqual(json.loads(run('--list-presets', '--json')[1]), dc.PRESETS)

    def test_an_option_for_every_field(self):
        self.assertEqual({*dc._HELP, 'bi_amped'}, {field.name for field in dataclasses.fields(dc.DistortionSetup)})

    def test_wrong_arguments(self):
        for args in (('--nothing',), ('--preset',), ('--xmax-mm', 'x'), ('--all', '--list-presets'), ()):
            code, out, err = run(*args)
            self.assertEqual((code, out), (2, ''))
            self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    def test_help(self):
        code, out, _ = run('--help')
        self.assertEqual(code, 0)
        self.assertIn('--tweeter-hpf-hz', out)

    def test_as_a_module(self):
        good, bad = module('--preset', RELIEVED, '--json'), module('--preset', UNSAFE[1])
        self.assertEqual((good.returncode, json.loads(good.stdout)['status']), (0, 'PASS'))
        self.assertEqual((bad.returncode, bad.stdout), (2, ''))
        self.assertTrue(bad.stderr.startswith('error: limiter_dbfs'))


class ModuleTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_the_standard_library(self):
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                self.assertTrue(all(item.name in sys.stdlib_module_names for item in node.names))
            elif isinstance(node, ast.ImportFrom):
                self.assertTrue(node.module == 'dsp_linter' and node.level == 1
                                or node.module in sys.stdlib_module_names)

    def test_opens_nothing_and_reads_no_environment(self):
        called = {node.func.id for node in ast.walk(self.TREE)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {'open', 'exec', 'eval', '__import__'})
        used = {node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os'}
        self.assertEqual(used, {'open', 'devnull', 'O_WRONLY', 'dup2', 'close'})

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_the_guide_shows_the_real_output(self):
        """Every command of the guide with a text block after it, as it is printed."""
        text = DOC.read_text(encoding='utf-8')
        found = re.findall(r'```sh\npython3 -m garage_audio\.thd_imd_distortion_ceiling_engine (.*?); echo "exit \$\?"'
                           r'\n```\n\n```text\n(.*?)```', text, re.S)
        self.assertGreaterEqual(len(found), 5)
        for command, shown in found:
            with self.subTest(command=command):
                code, out, err = run(*command.split())
                self.assertEqual(f'{out}{err}exit {code}\n', shown)


if __name__ == '__main__':
    unittest.main()
