"""Cone excursion and Xmax protection engine. Synthetic, standard library only."""
import ast
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import math
import random
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import excursion_xmax_protection_engine as ex
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = 'garage_audio.excursion_xmax_protection_engine'
SUB, PA, SEALED, BOOKSHELF = ex.SAFE_PRESETS
PORTED = (SUB, PA)
UNSAFE = [name for name in ex.PRESETS if name.startswith('unsafe_')]
DOC = ROOT / 'docs/excursion-xmax-protection-engine.md'
DIRECT = ['--enclosure', 'sealed', '--fs', '28', '--qts', '0.45', '--vas', '50', '--sd', '480', '--xmax', '18',
          '--xmech', '28', '--re', '3.6', '--volume', '28', '--power', '500']


def cli(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def run(*args):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = ex.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def values(preset, **changes):
    return {**ex.preset_values(preset), **changes}


def report(preset, **changes):
    return ex.analyze(values(preset, **changes))


def free_x(preset, freq, **changes):
    return ex.excursion_mm(ex.validate(values(preset, **changes)), freq)


def sealed_reference_mm(v, freq):
    """The normalised second-order form: only Fc and Qtc, no Mms, Cms or Bl of the engine."""
    ratio = math.sqrt(1 + v['vas_liters'] / v['net_volume_liters'])
    corner, quality = v['fs_hz'] * ratio, v['qts'] * ratio
    area = v['sd_cm2'] / 1e4
    compliance = v['vas_liters'] / 1000 / (1.204 * 343 ** 2 * area ** 2) / ratio ** 2
    # Bl/Re x Vpeak with Bl^2 = w Mms Re / Qes and Mms = 1 / (w^2 Cms) is sqrt(2 P / (w Cms Qes)).
    force = math.sqrt(2 * v['amp_rms_power_w'] / (2 * math.pi * v['fs_hz'] * compliance * ratio ** 2 * v['qes']))
    u = freq / corner
    return 1000 * force * compliance / math.hypot(1 - u * u, u / quality)


def ported_reference_mm(v, freq):
    """The normalised form: the box stiffness Vas/Vb, multiplied by the impedance of the port resonator."""
    u, h = freq / v['fs_hz'], freq / v['fb_hz']
    area = v['sd_cm2'] / 1e4
    compliance = v['vas_liters'] / 1000 / (1.204 * 343 ** 2 * area ** 2)
    force = math.sqrt(2 * v['amp_rms_power_w'] / (2 * math.pi * v['fs_hz'] * compliance * v['qes']))
    port = complex(-h * h, h / 7)
    box = v['vas_liters'] / v['net_volume_liters'] * port / (1 + port)
    return 1000 * force * compliance / abs(complex(1 - u * u, u / v['qts']) + box)


class Case(unittest.TestCase):
    def refused(self, code=None, preset=SEALED, **changes):
        with self.assertRaises(ex.ExcursionProtectionError) as caught:
            ex.analyze(values(preset, **changes))
        if code:
            self.assertEqual(caught.exception.code, code)
        return caught.exception.message


class DerivedTests(Case):
    def setUp(self):
        self.v = ex.validate(values(SUB))
        self.d = ex.derived_parameters(self.v)

    def test_hand_computed_parameters(self):
        # rho c^2 = 141649.396 Pa; Cms = 0.22 / (141649.396 x 0.0855^2)
        self.assertAlmostEqual(self.d['cms_m_per_n'], 2.12461e-4, delta=1e-8)
        self.assertAlmostEqual(self.d['mms_kg'], 0.20699, delta=1e-4)
        self.assertAlmostEqual(self.d['qms'], 3.99, places=9)
        self.assertAlmostEqual(self.d['bl_tm'], 16.357, delta=0.01)
        self.assertAlmostEqual(self.d['v_peak'], 60.0, places=9)

    def test_resonance_comes_back(self):
        self.assertAlmostEqual(1 / (2 * math.pi * math.sqrt(self.d['mms_kg'] * self.d['cms_m_per_n'])), 24.0)

    def test_qts_comes_back(self):
        damping = self.d['rms_kg_per_s'] + self.d['bl_tm'] ** 2 / self.v['re_ohm']
        self.assertAlmostEqual(math.sqrt(self.d['mms_kg'] / self.d['cms_m_per_n']) / damping, 0.38)

    def test_compliance_ratio_is_the_volume_ratio(self):
        self.assertAlmostEqual(self.d['cms_m_per_n'] / self.d['cmb_m_per_n'], 220 / 140)

    def test_port_resonates_at_fb_with_its_q(self):
        mass, cab, omega = self.d['map_kg_per_m4'], self.d['cab_m3_per_pa'], 2 * math.pi * 28
        self.assertAlmostEqual(1 / math.sqrt(mass * cab), omega)
        self.assertAlmostEqual(omega * mass / self.d['rap_pa_s_per_m3'], 7.0)

    def test_sealed_box_has_no_port_parameters(self):
        self.assertNotIn('map_kg_per_m4', report(SEALED)['derived'])

    def test_report_has_the_derived_parameters(self):
        self.assertLessEqual({'mms_kg', 'cms_m_per_n', 'cmb_m_per_n', 'bl_tm', 'qms', 'v_peak'},
                             set(report(SUB)['derived']))


class PhysicsTests(Case):
    def test_sealed_reference_at_every_frequency(self):
        for name in (SEALED, BOOKSHELF):
            v = values(name)
            for freq in range(15, 121):
                self.assertAlmostEqual(free_x(name, freq), sealed_reference_mm(v, freq), places=8)

    def test_ported_reference_at_every_frequency(self):
        for name in PORTED:
            v = values(name)
            for freq in range(15, 121):
                self.assertAlmostEqual(free_x(name, freq), ported_reference_mm(v, freq), places=8)

    def test_ported_solution_satisfies_both_equations(self):
        v = ex.validate(values(PA))
        d = ex.derived_parameters(v)
        s = 2j * math.pi * 37
        port = d['map_kg_per_m4'] * s * s + d['rap_pa_s_per_m3'] * s
        # From X = 1: Up from the port equation, then the force from the cone equation.
        moved = d['sd_m2'] / d['cab_m3_per_pa'] / (port + 1 / d['cab_m3_per_pa'])
        pressure = (d['sd_m2'] - moved) / d['cab_m3_per_pa']
        cone = (d['mms_kg'] * s * s + (d['rms_kg_per_s'] + d['bl_tm'] ** 2 / v['re_ohm']) * s + 1 / d['cms_m_per_n'])
        force = cone + d['sd_m2'] * pressure
        expected = d['bl_tm'] * d['v_peak'] / v['re_ohm'] / abs(force) * 1000
        self.assertAlmostEqual(free_x(PA, 37), expected, places=9)

    def test_sealed_static_limit(self):
        d = ex.derived_parameters(ex.validate(values(SEALED)))
        stiffness = 1 / d['cms_m_per_n'] + 1 / d['cmb_m_per_n']
        self.assertAlmostEqual(free_x(SEALED, 0.001), d['bl_tm'] * d['v_peak'] / 3.6 / stiffness * 1000, places=5)

    def test_sealed_falls_at_12_db_per_octave_when_mass_controlled(self):
        self.assertAlmostEqual(free_x(SEALED, 2000) / free_x(SEALED, 4000), 4.0, delta=0.01)

    def test_smaller_sealed_box_holds_the_cone_back(self):
        self.assertLess(free_x(SEALED, 20, net_volume_liters=20.0), free_x(SEALED, 20, net_volume_liters=60.0))

    def test_ported_dip_at_fb(self):
        for name in PORTED:
            fb = values(name)['fb_hz']
            at_fb = free_x(name, fb)
            self.assertLess(at_fb, 0.5 * free_x(name, 1.5 * fb))
            self.assertLess(at_fb, 0.5 * free_x(name, 0.75 * fb))

    def test_ported_minimum_is_at_fb(self):
        for name in PORTED:
            fb = values(name)['fb_hz']
            lowest = min(range(15, int(1.5 * fb)), key=lambda freq: free_x(name, freq))
            self.assertLessEqual(abs(lowest - fb), 1)

    def test_ported_unloading_spike_below_fb(self):
        for name in PORTED:
            fb = values(name)['fb_hz']
            self.assertGreater(free_x(name, 0.6 * fb), 4 * free_x(name, fb))

    def test_unloading_rises_steadily_below_fb(self):
        for name in PORTED:
            curve = [free_x(name, freq) for freq in range(15, int(values(name)['fb_hz']) + 1)]
            self.assertEqual(curve, sorted(curve, reverse=True))

    def test_ported_far_above_fb_is_like_sealed(self):
        sealed = free_x(PA, 1000, enclosure_type='sealed', fb_hz=None, subsonic_hpf_hz=None)
        self.assertAlmostEqual(free_x(PA, 1000) / sealed, 1.0, delta=0.01)

    def test_unloaded_ported_moves_more_than_sealed(self):
        sealed = {'enclosure_type': 'sealed', 'fb_hz': None, 'subsonic_hpf_hz': None}
        self.assertGreater(free_x(PA, 20), 1.4 * free_x(PA, 20, **sealed))
        # Toward DC the air spring is gone, which leaves the ratio of the stiffnesses: 1 + Vas / Vb.
        self.assertAlmostEqual(free_x(PA, 0.01) / free_x(PA, 0.01, **sealed), 1 + 75 / 70, places=3)

    def test_excursion_scales_with_the_root_of_the_power(self):
        for name in ex.SAFE_PRESETS:
            for freq in (15, 30, 45, 120):
                self.assertAlmostEqual(free_x(name, freq, amp_rms_power_w=400.0),
                                       2 * free_x(name, freq, amp_rms_power_w=100.0), places=9)


class HighpassTests(Case):
    def test_3_db_at_the_corner(self):
        for order in (2, 4):
            self.assertAlmostEqual(ex.butterworth_highpass(30, 30, order), math.sqrt(0.5))

    def test_an_octave_below(self):
        self.assertAlmostEqual(ex.butterworth_highpass(15, 30, 2), 1 / math.sqrt(17))
        self.assertAlmostEqual(ex.butterworth_highpass(15, 30, 4), 1 / math.sqrt(257))

    def test_never_above_one(self):
        self.assertTrue(all(ex.butterworth_highpass(f, 25, n) <= 1 for f in range(1, 500) for n in (2, 4)))

    def test_fourth_order_protects_more_below_the_corner(self):
        second, fourth = (report(PA, hpf_order=order)['curve'][0]['protected_x_mm'] for order in (2, 4))
        self.assertLess(fourth, second / 4)

    def test_protected_curve_is_the_product(self):
        for name in ex.SAFE_PRESETS:
            result = report(name)
            corner, order = result['inputs']['subsonic_hpf_hz'], result['inputs']['hpf_order']
            for point in result['curve']:
                ratio = (point['freq_hz'] / corner) ** order
                self.assertAlmostEqual(point['protected_x_mm'],
                                       point['unprotected_x_mm'] * ratio / math.sqrt(1 + ratio ** 2), places=6)

    def test_emitted_filters_have_the_modelled_response(self):
        points = [15.0, 25.0, 40.0, 63.0, 120.0]
        for name in ex.SAFE_PRESETS:
            for order in (2, 4):
                v = values(name, hpf_order=order)
                cut = ex.analyze(v)['excursion_ceiling_cut_db']
                response = analyze_chain_response(ex.dsp_config(v), frequencies_hz=points)
                levels = response['channels'][0]['magnitude_db']
                for freq, level in zip(points, levels):
                    expected = 20 * math.log10(ex.butterworth_highpass(freq, v['subsonic_hpf_hz'], order)) + cut
                    self.assertAlmostEqual(level, expected, delta=0.02)


class ReportTests(Case):
    def test_curve_grid(self):
        for name in ex.SAFE_PRESETS:
            self.assertEqual([point['freq_hz'] for point in report(name)['curve']], list(range(15, 121)))

    def test_peaks_are_those_of_the_curve(self):
        for name in ex.SAFE_PRESETS:
            result = report(name)
            for kind in ('unprotected', 'protected'):
                peak = max(result['curve'], key=lambda point: point[f'{kind}_x_mm'])
                self.assertEqual(result[f'{kind}_peak_x_mm'], peak[f'{kind}_x_mm'])
                self.assertEqual(result[f'{kind}_peak_freq_hz'], peak['freq_hz'])

    def test_utilization(self):
        result = report(BOOKSHELF)
        self.assertAlmostEqual(result['xmax_utilization_pct'], result['protected_peak_x_mm'] / 5 * 100, places=5)

    def test_safe_power_formula(self):
        result = report(SUB)
        self.assertAlmostEqual(result['max_excursion_safe_rms_w'], 500 * (14 / result['protected_peak_x_mm']) ** 2,
                               places=4)

    def test_safe_power_does_not_depend_on_the_amplifier(self):
        self.assertAlmostEqual(report(SUB, amp_rms_power_w=100.0)['max_excursion_safe_rms_w'],
                               report(SUB, amp_rms_power_w=1500.0)['max_excursion_safe_rms_w'], places=4)

    def test_safe_power_scales_with_xmax_squared(self):
        self.assertAlmostEqual(report(SUB, xmax_mm=7.0)['max_excursion_safe_rms_w'] * 4,
                               report(SUB, xmax_mm=14.0)['max_excursion_safe_rms_w'], places=4)

    def test_safe_power_reaches_xmax_exactly(self):
        power = report(BOOKSHELF)['max_excursion_safe_rms_w']
        self.assertAlmostEqual(report(BOOKSHELF, amp_rms_power_w=power)['protected_peak_x_mm'], 5.0, places=6)

    def test_cut_formula(self):
        result = report(BOOKSHELF)
        self.assertAlmostEqual(result['excursion_ceiling_cut_db'], 20 * math.log10(5 / result['protected_peak_x_mm']),
                               places=6)
        self.assertLess(result['excursion_ceiling_cut_db'], -6)

    def test_no_cut_within_xmax(self):
        for name in (SUB, PA, SEALED):
            self.assertEqual(report(name)['excursion_ceiling_cut_db'], 0.0)
        self.assertEqual(ex.ceiling_cut_db(5.0, 5.0), 0.0)

    def test_random_speakers_are_cut_only_within_xmax_and_lint_clean(self):
        source = random.Random(385)
        for _ in range(60):
            v = {name: source.uniform(low, high) for name, (low, high, _) in ex.LIMITS.items()}
            v['xmech_mm'] = v['xmax_mm'] + source.uniform(0, 20)
            v['qes'], v['subsonic_hpf_hz'] = None, None
            v['hpf_order'], v['enclosure_type'] = source.choice((2, 4)), source.choice(ex.ENCLOSURES)
            if v['enclosure_type'] == 'sealed':
                v['fb_hz'] = None
            result = ex.analyze(v)
            self.assertLessEqual(result['excursion_ceiling_cut_db'], 0.0)
            self.assertLessEqual(result['controlled_peak_x_mm'], result['inputs']['xmax_mm'] + 1e-7)
            self.assertEqual((result['lint']['violations'], result['lint']['warnings']), ([], []))

    def test_controlled_curve_within_xmax(self):
        for name in ex.SAFE_PRESETS:
            result = report(name, amp_rms_power_w=3000.0)
            self.assertTrue(all(point['controlled_x_mm'] <= result['inputs']['xmax_mm'] for point in result['curve']))
            self.assertAlmostEqual(result['controlled_peak_x_mm'], result['inputs']['xmax_mm'], places=6)

    def test_plain_json(self):
        for name in ex.SAFE_PRESETS:
            result = report(name)
            self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_nothing_is_applied(self):
        result = report(SUB)
        self.assertEqual((result['applied'], result['live_sound_changed'], result['refused']), (False, False, False))

    def test_input_is_not_changed(self):
        v = values(PA, subsonic_hpf_hz=None)
        before = dict(v)
        ex.analyze(v)
        self.assertEqual(v, before)


class FlagTests(Case):
    def test_presets(self):
        ported = ['EXCURSION_WITHIN_XMAX_SAFE', 'PORTED_UNLOADING_BELOW_FB_WARN', 'MECHANICAL_BOTTOMING_RISK_PREVENTED',
                  'PORTED_SUBSONIC_HPF_VERIFIED', 'CUT_ONLY_NO_BOOST_VERIFIED']
        for name, flags in {
                SUB: ported, PA: ported, SEALED: ['EXCURSION_WITHIN_XMAX_SAFE', 'CUT_ONLY_NO_BOOST_VERIFIED'],
                BOOKSHELF: ['EXCURSION_CEILING_CUT_APPLIED', 'MECHANICAL_BOTTOMING_RISK_PREVENTED',
                            'CUT_ONLY_NO_BOOST_VERIFIED']}.items():
            with self.subTest(name):
                self.assertEqual(report(name)['flags'], flags)

    def test_verdicts(self):
        self.assertEqual([report(name)['verdict'] for name in ex.SAFE_PRESETS], ['warn', 'warn', 'pass', 'warn'])

    def test_no_unloading_warning_at_low_power(self):
        self.assertNotIn('PORTED_UNLOADING_BELOW_FB_WARN', report(PA, amp_rms_power_w=10.0)['flags'])

    def test_sealed_never_warns_about_unloading(self):
        flags = report(SEALED, amp_rms_power_w=3000.0)['flags']
        self.assertFalse([flag for flag in flags if flag.startswith('PORTED')])

    def test_within_xmax_and_cut_exclude_each_other(self):
        for power in (10.0, 100.0, 300.0, 1000.0, 3000.0):
            for name in ex.SAFE_PRESETS:
                flags = report(name, amp_rms_power_w=power)['flags']
                self.assertNotEqual('EXCURSION_WITHIN_XMAX_SAFE' in flags, 'EXCURSION_CEILING_CUT_APPLIED' in flags)

    def test_bottoming_depends_on_xmech(self):
        peak = report(SEALED)['unprotected_peak_x_mm']
        self.assertIn('MECHANICAL_BOTTOMING_RISK_PREVENTED',
                      report(SEALED, xmax_mm=peak - 1, xmech_mm=peak - 0.1)['flags'])
        self.assertNotIn('MECHANICAL_BOTTOMING_RISK_PREVENTED',
                         report(SEALED, xmax_mm=peak - 1, xmech_mm=peak + 0.1)['flags'])


class ValidationTests(Case):
    def test_limits_are_accepted_and_what_is_outside_refused(self):
        for name, (low, high, _) in ex.LIMITS.items():
            preset = SUB if name in ('fb_hz',) else SEALED
            for bad in (low - 0.01, high + 0.01):
                with self.subTest(name, bad=bad):
                    self.assertIn(name, self.refused(preset=preset, **{name: bad}))

    def test_range_ends_are_accepted(self):
        for name in ('fs_hz', 'vas_liters', 'sd_cm2', 're_ohm', 'net_volume_liters', 'amp_rms_power_w', 'limiter_db'):
            for end in ex.LIMITS[name][:2]:
                self.assertEqual(report(SEALED, **{name: end})['inputs'][name], end)

    def test_wrong_types(self):
        for name in ex.LIMITS:
            for bad in (True, False, math.nan, math.inf, -math.inf, '30', [30], 10 ** 400):
                with self.subTest(name, bad=str(bad)[:9]):
                    self.assertIn(name, self.refused(preset=SUB, **{name: bad}))

    def test_not_positive(self):
        for name in ex.LIMITS:
            if name != 'limiter_db':
                for bad in (0, -5.0):
                    self.assertIn(name, self.refused(preset=SUB, **{name: bad}))

    def test_missing_fields(self):
        for name in ex.LIMITS:
            if name not in ex.OPTIONAL:
                self.assertIn(name, self.refused(**{name: None}))
        with self.assertRaises(ex.ExcursionProtectionError):
            ex.analyze({})

    def test_enclosure_type(self):
        for bad in ('bandpass', 'Sealed', '', None, 1, ['sealed']):
            self.assertIn('enclosure_type', self.refused(enclosure_type=bad))

    def test_unknown_input_and_not_a_dict(self):
        self.assertIn('unknown input', self.refused(xmax=5))
        for bad in (None, [], 'sealed'):
            with self.assertRaises(ex.ExcursionProtectionError):
                ex.analyze(bad)

    def test_hpf_order(self):
        for bad in (1, 3, 6, 8, 0, True, 4.0, '4', None):
            self.assertIn('hpf_order', self.refused(hpf_order=bad))

    def test_default_order_and_limiter(self):
        v = values(PA)
        self.assertNotIn('hpf_order', v)
        self.assertEqual((ex.validate(v)['hpf_order'], ex.validate(v)['limiter_db']), (4, -1.0))

    def test_qes_default(self):
        result = report(SEALED, qes=None)
        self.assertAlmostEqual(result['inputs']['qes'], 0.495)
        self.assertAlmostEqual(result['derived']['qms'], 11 * 0.45)

    def test_qes_must_be_more_than_qts(self):
        for bad in (0.45, 0.40):
            self.assertIn('Qms', self.refused(qes=bad))

    def test_unknown_preset(self):
        for bad in ('nope', None, 3):
            with self.assertRaises(ex.ExcursionProtectionError):
                ex.preset_values(bad)


class SafetyTests(Case):
    def test_override_flags(self):
        for name in ex.UNSAFE_FLAGS:
            for preset in ex.SAFE_PRESETS:
                self.assertIn(name, self.refused('unsafe_override', preset, **{name: True}))

    def test_override_flags_are_booleans(self):
        for name in ex.UNSAFE_FLAGS:
            for bad in (1, 0, 'false', None):
                self.assertIn(name, self.refused(**{name: bad}))
            self.assertEqual(report(SEALED, **{name: False})['refused'], False)

    def test_xmech_below_xmax(self):
        self.refused('unsafe_xmech', xmech_mm=17.9)
        self.assertEqual(report(SEALED, xmech_mm=18.0)['inputs']['xmech_mm'], 18.0)

    def test_limiter_range(self):
        for bad in (0.0, -0.05, 1.0, -12.1):
            self.assertIn('limiter_db', self.refused(limiter_db=bad))

    def test_ported_needs_fb(self):
        self.assertIn('fb_hz', self.refused(preset=PA, fb_hz=None))

    def test_sealed_has_no_fb(self):
        self.assertIn('fb_hz', self.refused(fb_hz=30.0))

    def test_subsonic_floor(self):
        for fb, floor in ((18.0, 18.0), (24.0, 18.0), (28.0, 21.0), (45.0, 33.75), (75.0, 56.25)):
            self.assertEqual(ex.subsonic_floor_hz(fb), floor)
            self.assertEqual(report(PA, fb_hz=fb, subsonic_hpf_hz=floor)['safety']['subsonic_hpf_hz'], floor)
            self.refused('unsafe_subsonic_hpf', PA, fb_hz=fb, subsonic_hpf_hz=floor - 0.01)

    def test_ported_default_is_the_floor(self):
        self.assertEqual(report(PA, subsonic_hpf_hz=None)['inputs']['subsonic_hpf_hz'], 33.75)

    def test_sealed_subsonic(self):
        self.assertEqual(report(SEALED, subsonic_hpf_hz=None)['inputs']['subsonic_hpf_hz'], 18.0)
        for good in (10.0, 60.0):
            self.assertEqual(report(SEALED, subsonic_hpf_hz=good)['inputs']['subsonic_hpf_hz'], good)
        for bad in (9.9, 60.1):
            self.assertIn('subsonic_hpf_hz', self.refused(subsonic_hpf_hz=bad))


class ConfigTests(Case):
    def test_every_safe_preset_lints_clean(self):
        for name in ex.SAFE_PRESETS:
            for order in (2, 4):
                v = values(name, hpf_order=order)
                port = {'ported_sub_channels': [0, 1], 'port_tuning_hz': v['fb_hz']} if name in PORTED else {}
                lint = lint_dsp_config(ex.dsp_config(v), **port)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_highpass_first_and_limiter_last(self):
        for name in ex.SAFE_PRESETS:
            config = ex.dsp_config(values(name))
            self.assertEqual(len(config['pipeline']), 1)
            kinds = [config['filters'][item]['type'] for item in config['pipeline'][0]['names']]
            self.assertEqual((kinds[0], kinds[-1], kinds.count('Limiter')), ('Biquad', 'Limiter', 1))

    def test_fourth_order_sections(self):
        filters = ex.dsp_config(values(SUB))['filters']
        sections = [item['parameters'] for item in filters.values() if item['type'] == 'Biquad']
        self.assertEqual(sections, [{'type': 'Highpass', 'freq': 24.0, 'q': 0.54119610},
                                    {'type': 'Highpass', 'freq': 24.0, 'q': 1.30656296}])

    def test_second_order_section(self):
        filters = ex.dsp_config(values(BOOKSHELF))['filters']
        self.assertEqual([item['parameters']['q'] for item in filters.values() if item['type'] == 'Biquad'], [0.7071])

    def test_gain_only_when_cut(self):
        for name in ex.SAFE_PRESETS:
            gains = [item['parameters']['gain'] for item in ex.dsp_config(values(name))['filters'].values()
                     if item['type'] == 'Gain']
            self.assertEqual(len(gains), int(name == BOOKSHELF))

    def test_emitted_gain_is_never_above_the_calculated_cut(self):
        for power in (30.0, 77.7, 150.0, 1234.5):
            v = values(BOOKSHELF, amp_rms_power_w=power)
            cut, gain = ex.analyze(v)['excursion_ceiling_cut_db'], \
                ex.dsp_config(v)['filters']['excursion_ceiling_cut']['parameters']['gain']
            self.assertLess(gain, 0)
            self.assertLessEqual(gain, cut + 1e-9)
            self.assertAlmostEqual(gain, cut, delta=2e-4)

    def test_emitted_corner_is_never_below_the_floor(self):
        for fb in (33.3333333, 28.1234567, 74.9999999):
            v = values(PA, fb_hz=fb, subsonic_hpf_hz=None)
            text = ex.render_yaml(ex.dsp_config(v))
            for corner in re.findall(r'freq: (\S+)', text):
                self.assertGreaterEqual(float(corner), 0.75 * fb)

    def test_yaml_text(self):
        for name in ex.SAFE_PRESETS:
            text = ex.render_yaml(ex.dsp_config(values(name)))
            self.assertIn('type: Highpass', text)
            self.assertTrue(all(float(gain) <= 0 for gain in re.findall(r'gain: (\S+)', text)))
            self.assertRegex(text, r'names: \[subsonic_highpass_1, .*limiter\]\n$')
            self.assertEqual(re.findall(r'clip_limit: (\S+)', text), ['-1.0'])

    def test_yaml_keeps_the_filter_q(self):
        text = ex.render_yaml(ex.dsp_config(values(PA)))
        self.assertIn('q: 0.5411961\n', text)
        self.assertIn('q: 1.30656296\n', text)

    def test_yaml_has_placeholder_devices_only(self):
        text = ex.render_yaml(ex.dsp_config(values(PA)))
        self.assertIn('type: Stdin', text)
        self.assertNotIn('device:', text)

    def test_yaml_refuses_unsupported_values(self):
        for bad in ('a: b', '', None):
            with self.assertRaises(ex.ExcursionProtectionError):
                ex.render_yaml({'key': bad})


class CliTests(Case):
    def test_unsafe_presets_exit_2(self):
        self.assertEqual(len(UNSAFE), 3)
        for name in UNSAFE:
            with self.subTest(name):
                result = cli('--preset', name)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn('refused: ', result.stderr)

    def test_unsafe_flags_exit_2(self):
        for name in ex.UNSAFE_FLAGS:
            result = cli('--preset', SEALED, '--' + name.replace('_', '-'))
            self.assertEqual((result.returncode, result.stdout), (2, ''))
            self.assertIn(name, result.stderr)

    def test_unsafe_presets_give_no_yaml(self):
        for name in UNSAFE:
            self.assertEqual(run('--preset', name, '--emit-yaml')[:2], (2, ''))

    def test_unsafe_numbers_exit_2(self):
        for args in (['--limiter', '0'], ['--limiter', '-13'], ['--xmech', '7'], ['--power', '0'], ['--fs', 'nan'],
                     ['--subsonic-hpf', '33.7'], ['--hpf-order', '3'], ['--enclosure', 'open'], ['--qes', '0.3'],
                     ['--power', 'inf'], ['--sd', 'text']):
            with self.subTest(args):
                status, out, err = run('--preset', PA, *args)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err)

    def test_no_arguments_evaluate_the_safe_presets(self):
        result = cli()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(re.findall(r'^(\w+): ', result.stdout, re.MULTILINE), list(ex.SAFE_PRESETS))

    def test_json_of_all(self):
        status, out, _ = run('--json')
        self.assertEqual((status, list(json.loads(out)['presets'])), (0, list(ex.SAFE_PRESETS)))

    def test_json_of_a_preset(self):
        result = cli('--preset', SUB, '--json')
        self.assertEqual(result.returncode, 0)
        found = json.loads(result.stdout)
        self.assertEqual(found['preset'], SUB)
        self.assertEqual({**found, **report(SUB)}, found)

    def test_refusal_as_json(self):
        status, out, _ = run('--preset', UNSAFE[0], '--json')
        self.assertEqual((status, json.loads(out)['error']['code']), (2, 'unsafe_override'))

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(ex.PRESETS)))
        self.assertEqual(list(json.loads(run('--list-presets', '--json')[1])), list(ex.PRESETS))

    def test_emit_yaml(self):
        for name in ex.SAFE_PRESETS:
            self.assertEqual(run('--preset', name, '--emit-yaml'), (0, ex.render_yaml(ex.dsp_config(values(name))), ''))

    def test_emit_yaml_needs_a_speaker(self):
        self.assertEqual(run('--emit-yaml')[:2], (2, ''))

    def test_direct_input(self):
        status, out, _ = run(*DIRECT, '--qes', '0.5', '--subsonic-hpf', '18', '--json')
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)['curve'], report(SEALED)['curve'])

    def test_incomplete_direct_input_is_refused(self):
        status, out, err = run('--enclosure', 'sealed', '--fs', '28')
        self.assertEqual((status, out), (2, ''))
        self.assertIn('qts', err)

    def test_enclosure_overrides_replace_those_of_the_preset(self):
        sealed = json.loads(run('--preset', PA, '--enclosure', 'sealed', '--json')[1])['inputs']
        self.assertEqual((sealed['fb_hz'], sealed['subsonic_hpf_hz']), (None, 18.0))
        self.assertEqual(json.loads(run('--preset', PA, '--fb', '60', '--json')[1])['inputs']['subsonic_hpf_hz'], 45.0)

    def test_json_and_yaml_exclude_each_other(self):
        self.assertEqual(run('--json', '--emit-yaml')[0], 2)


class RepositoryTests(Case):
    def test_registered_in_the_runner(self):
        path = str(ROOT / 'scripts/run-synthetic-tests')
        loader = importlib.machinery.SourceFileLoader('run_synthetic_tests', path)
        spec = importlib.util.spec_from_file_location('run_synthetic_tests', path, loader=loader)
        module = importlib.util.module_from_spec(spec)
        before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            loader.exec_module(module)
        finally:
            sys.dont_write_bytecode = before
        self.assertIn('excursion_xmax_protection_engine.py', module.TESTS)

    def test_only_the_standard_library_is_imported(self):
        for node in ast.walk(ast.parse(Path(ex.__file__).read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                self.assertTrue(all(item.name in sys.stdlib_module_names for item in node.names))
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual((node.level, node.module), (1, 'dsp_linter'))

    def test_documented_commands(self):
        commands = re.findall(rf'<!-- exit (\d) -->\n```sh\npython3 -m {MODULE}([^\n]*)\n```(?:\n\n```\w+\n(.*?)```)?',
                              DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(commands), 5)
        for status, arguments, output in commands:
            with self.subTest(arguments):
                found = run(*shlex.split(arguments))
                self.assertEqual(found[0], int(status))
                if output:
                    self.assertEqual(found[1] + found[2], output)


if __name__ == '__main__':
    unittest.main()
