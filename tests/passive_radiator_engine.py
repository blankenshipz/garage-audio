"""The passive-radiator engine: tuning, mass, displacement, protection, presets, command line.

Synthetic only. The expected physics is worked out here again from the plain formulas.
Run it with PYTHONPATH=. python3 -B tests/passive_radiator_engine.py.
"""
import ast
import contextlib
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
from garage_audio import passive_radiator_engine as pr
from garage_audio import port_velocity_advisor
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = 'garage_audio.passive_radiator_engine'
SOURCE = ROOT / 'garage_audio/passive_radiator_engine.py'
DOC = ROOT / 'docs/passive-radiator-engine.md'
COMPACT = 'compact_12in_dual_12in_pr_26hz_clean'
BENCH = 'under_bench_10in_single_12in_pr_30hz_clean'
MARGINAL = 'marginal_single_10in_pr_trimmed'
MONSTER = 'deep_15in_dual_15in_pr_22hz_garage_monster'
SAFE = (COMPACT, BENCH, MARGINAL, MONSTER)
UNSAFE = {'unsafe_subsonic_below_pr_floor': 'unsafe_subsonic_hpf', 'unsafe_undersized_pr_bottoming': 'unsafe_vd_ratio',
          'unsafe_positive_pr_eq_boost': 'unsafe_positive_eq'}
FLAGS = ('--allow-subsonic-bypass', '--allow-positive-eq', '--bypass-limiter')
# rho c^2 = 1.40 atmospheres: 1.204118 * 343.2146^2
RHO_C2 = 101325 / (287.05 * 293.15) * 331.3 ** 2 * (293.15 / 273.15)
# vd_ratio = pr_xmax_mm / 10, and x_pr = 10 mm at full drive.
BASE = {'vb_liters': 50.0, 'pr_count': 1, 'pr_sd_cm2': 500.0, 'pr_vas_liters': 100.0, 'pr_mmp_g': 300.0,
        'pr_added_mass_g': 100.0, 'pr_xmax_mm': 25.0, 'active_sd_cm2': 500.0, 'active_xmax_mm': 10.0,
        'amp_rms_watts': 300.0, 'active_xmax_watts': 300.0}
POSITIVE = ('vb_liters', 'pr_sd_cm2', 'pr_vas_liters', 'pr_mmp_g', 'pr_xmax_mm', 'active_sd_cm2', 'active_xmax_mm',
            'amp_rms_watts', 'active_xmax_watts')


def base(**values):
    return {**BASE, **values}


def expected_fb(box):
    area = box['pr_sd_cm2'] / 1e4
    mass = (box['pr_mmp_g'] + box['pr_added_mass_g']) / 1000
    stiffness = RHO_C2 * area ** 2 * (box['pr_count'] / (box['vb_liters'] / 1000) + 1 / (box['pr_vas_liters'] / 1000))
    return math.sqrt(stiffness / mass) / (2 * math.pi)


def run(*args):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = pr.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


def options(values):
    return [text for name, value in values.items() for text in ('--' + name.replace('_', '-'), str(value))]


def read_yaml(text):
    """The block YAML of the engine, read by indentation and not with its code."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()]

    def scalar(item):
        if item.startswith('['):
            return [scalar(part) for part in item[1:-1].split(', ')]
        if item in ('true', 'false'):
            return item == 'true'
        return ast.literal_eval(item) if re.fullmatch(r'-?\d+(\.\d+)?', item) else item

    def block(at, indent):
        result = [] if lines[at][1].startswith('- ') else {}
        while at < len(lines) and lines[at][0] == indent:
            content = lines[at][1]
            if type(result) is list:
                lines[at] = (indent + 2, content[2:])
                value, at = block(at, indent + 2)
                result.append(value)
                continue
            key, _, rest = content.partition(':')
            if rest:
                result[key], at = scalar(rest.strip()), at + 1
            else:
                result[key], at = block(at + 1, lines[at + 1][0])
        return result, at
    result, end = block(0, 0)
    assert end == len(lines), lines[end]
    return result


class Case(unittest.TestCase):
    def refused(self, code, start, values):
        with self.assertRaises(pr.PassiveRadiatorError) as caught:
            pr.analyze(values)
        self.assertEqual(caught.exception.code, code)
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        with self.assertRaises(pr.PassiveRadiatorError):
            pr.dsp_config(values)

    def close(self, value, expected, relative=1e-9):
        self.assertTrue(math.isclose(value, expected, rel_tol=relative), (value, expected))


class AirTests(Case):
    def test_speed_of_sound_is_that_of_the_port_advisor(self):
        for temperature in (-20, 0, 20, 60):
            self.assertEqual(pr.tuning(base(ambient_temp_c=temperature))['speed_of_sound_mps'],
                             port_velocity_advisor.speed_of_sound(temperature))

    def test_density_at_20_c(self):
        self.assertAlmostEqual(pr.air_density(20), 1.2041, 4)

    def test_density_at_0_c(self):
        self.assertAlmostEqual(pr.air_density(0), 1.2923, 4)

    def test_cold_air_is_denser(self):
        self.assertGreater(pr.air_density(-10), pr.air_density(30))

    def test_stiffness_of_air(self):
        self.assertAlmostEqual(RHO_C2, 141840, delta=5)
        self.close(pr.acoustic_compliance(1000), 1 / RHO_C2)

    def test_tuning_does_not_depend_on_the_temperature(self):
        for temperature in (-20, 0, 40, 60):
            self.close(pr.tuning(base(ambient_temp_c=temperature))['fb_hz'], pr.tuning(BASE)['fb_hz'])

    def test_temperature_limits(self):
        for value in (-20.1, 60.1, math.nan):
            self.refused('invalid_input', 'ambient_temp_c:', base(ambient_temp_c=value))


class TuningTests(Case):
    def test_box_compliance(self):
        self.close(pr.tuning(BASE)['c_ab_m5n'], 0.05 / RHO_C2)

    def test_pr_compliance_per_pr_and_total(self):
        for count in (1, 2):
            tuned = pr.tuning(base(pr_count=count))
            self.close(tuned['c_ap_per_pr_m5n'], 0.1 / RHO_C2)
            self.close(tuned['c_ap_total_m5n'], count * 0.1 / RHO_C2)

    def test_combined_compliance(self):
        self.close(pr.tuning(BASE)['c_combined_m5n'], (1 / 30) / RHO_C2)       # 50 l and 100 l: 33.3 l

    def test_combined_compliance_is_below_both(self):
        tuned = pr.tuning(BASE)
        self.assertLess(tuned['c_combined_m5n'], min(tuned['c_ab_m5n'], tuned['c_ap_total_m5n']))

    def test_series_compliance(self):
        self.assertAlmostEqual(pr.series_compliance(2.0, 2.0), 1.0)
        self.assertAlmostEqual(pr.series_compliance(3.0, 6.0), 2.0)

    def test_resonance(self):
        self.close(pr.resonance_hz(4.0, 0.25), 1 / (2 * math.pi))

    def test_acoustic_mass(self):
        self.close(pr.tuning(BASE)['m_ap_per_pr_kgm4'], 0.4 / 0.05 ** 2)        # 160 kg/m^4

    def test_two_prs_halve_the_acoustic_mass(self):
        tuned = pr.tuning(base(pr_count=2))
        self.close(tuned['m_ap_total_kgm4'], 80)
        self.close(tuned['m_ap_per_pr_kgm4'], 160)

    def test_total_mass(self):
        self.assertEqual(pr.tuning(BASE)['m_total_per_pr_g'], 400.0)

    def test_fb_by_hand(self):
        # sqrt(141840 * 0.05^2 * 30 / 0.4) / 2 pi
        self.assertAlmostEqual(pr.tuning(BASE)['fb_hz'], 25.955, 2)

    def test_fb_against_the_formula(self):
        for count in (1, 2):
            for volume in (20, 45, 120):
                for mass in (0, 80, 500):
                    box = base(pr_count=count, vb_liters=volume, pr_added_mass_g=mass)
                    self.close(pr.tuning(box)['fb_hz'], expected_fb(box))

    def test_fb_of_the_compact_preset_by_hand(self):
        self.assertAlmostEqual(pr.tuning(pr.preset_values(COMPACT))['fb_hz'], 26.01, 2)

    def test_more_mass_lowers_the_tuning(self):
        self.assertLess(pr.tuning(base(pr_added_mass_g=200))['fb_hz'], pr.tuning(BASE)['fb_hz'])

    def test_four_times_the_mass_halves_the_tuning(self):
        self.close(pr.tuning(base(pr_added_mass_g=1300))['fb_hz'], pr.tuning(BASE)['fb_hz'] / 2)

    def test_larger_box_lowers_the_tuning(self):
        self.assertLess(pr.tuning(base(vb_liters=80))['fb_hz'], pr.tuning(BASE)['fb_hz'])

    def test_second_pr_raises_fb(self):
        self.close(pr.tuning(base(pr_count=2))['fb_hz'] / pr.tuning(BASE)['fb_hz'], math.sqrt(50 / 30))

    def test_two_prs_tune_like_one_in_half_the_box(self):
        self.close(pr.tuning(base(pr_count=2))['fb_hz'], pr.tuning(base(vb_liters=25))['fb_hz'])

    def test_count_cancels_in_the_free_air_resonance(self):
        self.assertEqual(pr.tuning(base(pr_count=2))['f_pr_hz'], pr.tuning(BASE)['f_pr_hz'])

    def test_free_air_resonance_by_hand(self):
        self.close(pr.tuning(BASE)['f_pr_hz'], math.sqrt(RHO_C2 * 0.05 ** 2 / 0.1 / 0.4) / (2 * math.pi))

    def test_ratio_of_fb_to_free_air(self):
        tuned = pr.tuning(BASE)
        self.close(tuned['fb_hz'] / tuned['f_pr_hz'], math.sqrt(1 + 100 / 50))

    def test_notch_is_always_below_fb(self):
        for count in (1, 2):
            for vas in (1, 100, 5000):
                tuned = pr.tuning(base(pr_count=count, pr_vas_liters=vas))
                self.assertLess(tuned['f_pr_hz'], tuned['fb_hz'])

    def test_bare_tuning(self):
        self.assertEqual(pr.tuning(BASE)['fb_without_added_mass_hz'], pr.tuning(base(pr_added_mass_g=0))['fb_hz'])

    def test_added_mass_defaults_to_zero(self):
        box = {name: value for name, value in BASE.items() if name != 'pr_added_mass_g'}
        self.assertEqual(pr.tuning(box), pr.tuning(base(pr_added_mass_g=0)))

    def test_tuning_outside_the_model_is_refused(self):
        self.refused('invalid_input', 'fb_hz:', base(pr_added_mass_g=9000))
        self.refused('invalid_input', 'fb_hz:', base(pr_mmp_g=5, pr_added_mass_g=0))


class MassTests(Case):
    def test_round_trip(self):
        for count in (1, 2):
            for target in (15, 20, 22.5, 26, 29.9):
                box = base(pr_count=count, target_fb_hz=target)
                added = pr.recommend_mass(box)['recommended_added_mass_g']
                self.close(pr.tuning({**box, 'pr_added_mass_g': added})['fb_hz'], target, 1e-12)

    def test_round_trip_through_the_rounded_report(self):
        for name in SAFE:
            box = pr.preset_values(name)
            added = pr.analyze(box)['mass']['recommended_added_mass_g']
            self.close(pr.tuning({**box, 'pr_added_mass_g': added})['fb_hz'], box['target_fb_hz'], 1e-6)

    def test_by_hand(self):
        mass = pr.recommend_mass(base(target_fb_hz=20))
        total = RHO_C2 * 0.05 ** 2 * 30 / (40 * math.pi) ** 2 * 1000
        self.close(mass['required_total_mass_g'], total)
        self.close(mass['recommended_added_mass_g'], total - 300)

    def test_compact_preset_by_hand(self):
        mass = pr.recommend_mass(pr.preset_values(COMPACT))
        self.assertAlmostEqual(mass['recommended_added_mass_g'], 346.7, 1)

    def test_present_mass_does_not_matter(self):
        self.assertEqual(pr.recommend_mass(base(target_fb_hz=20)),
                         pr.recommend_mass(base(target_fb_hz=20, pr_added_mass_g=0)))

    def test_lower_target_needs_more(self):
        masses = [pr.recommend_mass(base(target_fb_hz=target))['recommended_added_mass_g'] for target in (28, 25, 20)]
        self.assertEqual(masses, sorted(masses))

    def test_two_prs_need_more_each(self):
        one, two = (pr.recommend_mass(base(target_fb_hz=20, pr_count=count))['required_total_mass_g']
                    for count in (1, 2))
        self.close(two / one, 50 / 30)

    def test_target_above_the_bare_pr(self):
        mass = pr.recommend_mass(base(target_fb_hz=40))
        self.assertEqual(mass['status'], 'REMOVE_MASS_OR_USE_ANOTHER_PR')
        self.assertIsNone(mass['recommended_added_mass_g'])
        self.close(mass['excess_mass_g'], 300 - mass['required_total_mass_g'])

    def test_target_above_the_bare_pr_is_a_warning(self):
        report = pr.analyze(base(target_fb_hz=40))
        self.assertIn('TARGET_ABOVE_BARE_PR', [item['code'] for item in report['findings']])
        self.assertIn('remove mass', ' '.join(report['warnings']))

    def test_target_exactly_at_the_bare_pr(self):
        bare = pr.tuning(BASE)['fb_without_added_mass_hz']
        mass = pr.recommend_mass(base(target_fb_hz=bare))
        self.assertEqual(mass['status'], 'ADD_MASS')
        self.assertAlmostEqual(mass['recommended_added_mass_g'], 0, 6)

    def test_never_negative(self):
        for target in range(10, 101, 5):
            added = pr.recommend_mass(base(target_fb_hz=target))['recommended_added_mass_g']
            self.assertTrue(added is None or added >= 0)

    def test_without_a_target(self):
        mass = pr.recommend_mass(BASE)
        self.assertEqual(mass['status'], 'NO_TARGET')
        self.assertIsNone(mass['recommended_added_mass_g'])

    def test_off_target_is_a_warning(self):
        codes = [item['code'] for item in pr.analyze(base(target_fb_hz=20))['findings']]
        self.assertIn('TUNING_OFF_TARGET', codes)


class DisplacementTests(Case):
    def verdict(self, ratio, **values):
        return pr.analyze(base(pr_xmax_mm=ratio * 10, **values))

    def test_volumes(self):
        moved = pr.displacement(base(pr_count=2))
        self.assertEqual((moved['vd_active_cm3'], moved['vd_pr_total_cm3'], moved['vd_ratio']), (500, 2500, 5))

    def test_safe_at_two(self):
        report = self.verdict(2.0)
        self.assertEqual(report['displacement']['verdict'], 'SAFE')
        self.assertEqual(report['protection']['trim_db'], 0)

    def test_marginal_just_below_two(self):
        report = self.verdict(1.999)
        self.assertEqual(report['displacement']['verdict'], 'MARGINAL_DUAL_PR_RECOMMENDED')
        self.assertEqual(report['protection']['trim_db'], -0.1)

    def test_marginal_at_one_and_a_half(self):
        self.assertEqual(self.verdict(1.5)['displacement']['verdict'], 'MARGINAL_DUAL_PR_RECOMMENDED')

    def test_undersized_just_below_one_and_a_half(self):
        self.assertEqual(self.verdict(1.499)['displacement']['verdict'], 'UNDERSIZED_PR_BOTTOMING_RISK')

    def test_undersized_at_one_is_allowed_with_a_trim(self):
        report = self.verdict(1.0)
        self.assertEqual(report['displacement']['verdict'], 'UNDERSIZED_PR_BOTTOMING_RISK')
        self.assertEqual(report['protection']['trim_db'], -6.1)                 # -6.02, rounded down
        self.assertTrue(report['warnings'])

    def test_refused_below_one(self):
        self.refused('unsafe_vd_ratio', 'vd_ratio:', base(pr_xmax_mm=9.99))

    def test_boundary_with_inexact_numbers(self):
        # 3 * 0.1 is not 0.3 in binary: the ratio must still count as 2.
        report = pr.analyze(base(active_xmax_mm=11.1, pr_xmax_mm=22.2, pr_sd_cm2=333.3, active_sd_cm2=333.3))
        self.assertEqual(report['displacement']['verdict'], 'SAFE')
        self.assertEqual(report['protection']['trim_db'], 0)

    def test_second_pr_doubles_the_ratio(self):
        self.assertEqual(pr.displacement(base(pr_count=2))['vd_ratio'], 2 * pr.displacement(BASE)['vd_ratio'])

    def test_excursion_at_full_drive(self):
        self.close(pr.displacement(BASE)['pr_excursion_peak_mm'], 10)

    def test_two_prs_halve_the_excursion(self):
        self.close(pr.displacement(base(pr_count=2))['pr_excursion_peak_mm'], 5)

    def test_excursion_follows_the_root_of_the_power(self):
        self.close(pr.displacement(base(amp_rms_watts=1200))['pr_excursion_peak_mm'], 20)
        self.close(pr.displacement(base(amp_rms_watts=75))['pr_excursion_peak_mm'], 5)

    def test_excess_excursion_is_flagged_and_trimmed(self):
        report = pr.analyze(base(amp_rms_watts=4800))                           # 40 mm of 25 mm
        self.assertTrue(report['displacement']['pr_exceeds_xmax'])
        self.assertEqual(report['displacement']['verdict'], 'SAFE')
        self.assertEqual(report['protection']['trim_db'], -4.1)                 # -4.08, rounded down
        self.assertIn('PR_OVER_XMAX', [item['code'] for item in report['findings']])

    def test_trimmed_excursion_is_within_xmax(self):
        for watts in (300, 2000, 5000, 20000):
            for xmax in (10, 15, 20, 30):
                moved = pr.analyze(base(amp_rms_watts=watts, pr_xmax_mm=xmax))['displacement']
                self.assertLessEqual(moved['pr_excursion_trimmed_mm'], xmax)

    def test_excursion_at_the_limit_is_not_an_excess(self):
        moved = pr.displacement(base(pr_xmax_mm=20, amp_rms_watts=1200))
        self.assertFalse(moved['pr_exceeds_xmax'])

    def test_trim_is_never_positive(self):
        for ratio in (1, 1.2, 1.7, 2, 3, 10):
            for excursion in (0.1, 5, 10, 50):
                self.assertLessEqual(pr.protection_trim_db(ratio, excursion, 10), 0)

    def test_larger_cut_wins(self):
        self.assertEqual(pr.protection_trim_db(1.0, 5, 10), -6.1)
        self.assertEqual(pr.protection_trim_db(1.9, 40, 10), -12.1)


class SubsonicTests(Case):
    def test_floor(self):
        self.assertEqual([pr.subsonic_floor_hz(fb) for fb in (20, 24, 28, 40)], [18, 18, 21, 30])

    def test_default(self):
        for name in (BENCH, MARGINAL):
            report = pr.analyze(pr.preset_values(name))
            self.close(report['protection']['subsonic_hpf_hz'], 0.78 * report['tuning']['fb_hz'])

    def test_default_is_at_least_18_hz(self):
        report = pr.analyze(base(pr_added_mass_g=600))
        self.assertLess(0.78 * report['tuning']['fb_hz'], 18)
        self.assertEqual(report['protection']['subsonic_hpf_hz'], 18)

    def test_exactly_at_the_floor(self):
        floor = pr.subsonic_floor_hz(pr.tuning(BASE)['fb_hz'])
        self.assertEqual(pr.analyze(base(subsonic_hpf_hz=floor))['lint']['verdict'], 'pass')

    def test_just_below_the_floor(self):
        floor = pr.subsonic_floor_hz(pr.tuning(BASE)['fb_hz'])
        self.refused('unsafe_subsonic_hpf', 'subsonic_hpf_hz:', base(subsonic_hpf_hz=floor - 0.001))

    def test_below_18_hz_with_a_low_tuning(self):
        self.refused('unsafe_subsonic_hpf', 'subsonic_hpf_hz:', base(pr_added_mass_g=1000, subsonic_hpf_hz=17.9))

    def test_zero_is_no_bypass(self):
        self.refused('unsafe_subsonic_hpf', 'subsonic_hpf_hz:', base(subsonic_hpf_hz=0))

    def test_high_corner_is_a_warning(self):
        codes = [item['code'] for item in pr.analyze(base(subsonic_hpf_hz=30))['findings']]
        self.assertIn('SUBSONIC_HIGH', codes)

    def test_written_corner_is_never_below_the_exact_one(self):
        for mass in range(0, 300, 17):
            box = base(pr_added_mass_g=mass)
            corner = pr.dsp_config(box)['filters']['pr_subsonic']['parameters']['freq']
            self.assertGreaterEqual(corner, 0.78 * pr.tuning(box)['fb_hz'] - 1e-7)


class RefusalTests(Case):
    def test_positive_eq(self):
        for value in (0.001, 3, 40, math.inf):
            self.refused('unsafe_positive_eq', 'eq_boost_db:', base(eq_boost_db=value))

    def test_cut_is_added_to_the_trim(self):
        self.assertEqual(pr.analyze(base(eq_boost_db=-3))['protection']['trim_db'], -3)
        self.assertEqual(pr.analyze(base(eq_boost_db=-3, pr_xmax_mm=10))['protection']['trim_db'], -9.1)

    def test_limiter_outside(self):
        for value in (-12.1, -0.09, 0, 1):
            self.refused('unsafe_limiter', 'limiter_dbfs:', base(limiter_dbfs=value))

    def test_limiter_bounds(self):
        for value in (-12.0, -0.1):
            config = pr.dsp_config(base(limiter_dbfs=value))
            self.assertEqual(config['filters']['pr_limiter']['parameters']['clip_limit'], value)

    def test_zero(self):
        for name in POSITIVE:
            with self.subTest(name):
                self.refused('invalid_input', name + ':', base(**{name: 0}))

    def test_negative(self):
        for name in (*POSITIVE, 'pr_added_mass_g', 'target_fb_hz', 'subsonic_hpf_hz'):
            with self.subTest(name):
                self.refused('invalid_input', name + ':', base(**{name: -1.0}))

    def test_not_finite(self):
        for name in pr.LIMITS:
            for value in (math.nan, math.inf, -math.inf):
                with self.subTest(name=name, value=value), self.assertRaises(pr.PassiveRadiatorError):
                    pr.analyze(base(**{name: value}))

    def test_not_a_number(self):
        for name in pr.LIMITS:
            for value in (True, '30', [30], 1j, 10 ** 400):
                with self.subTest(name=name, value=type(value)), self.assertRaises(pr.PassiveRadiatorError):
                    pr.analyze(base(**{name: value}))

    def test_count(self):
        for value in (0, 3, -1, 1.0, True, '2', math.nan):
            self.refused('invalid_input', 'pr_count:', base(pr_count=value))

    def test_required(self):
        for name in (*POSITIVE[:-1], 'pr_count'):
            box = {key: value for key, value in BASE.items() if key != name}
            self.refused('invalid_input', name + ': is required', box)

    def test_unknown_input(self):
        self.refused('invalid_input', 'unknown input', base(allow_positive_eq=True))

    def test_values_must_be_a_dict(self):
        self.refused('invalid_input', 'values:', [1])

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(pr.PassiveRadiatorError, ValueError))

    def test_unsafe_flags_function(self):
        for name in pr.UNSAFE_FLAGS:
            with self.assertRaises(pr.PassiveRadiatorError) as caught:
                pr.refuse_unsafe_flags([name])
            self.assertEqual(caught.exception.code, 'unsafe_override')
        self.assertIsNone(pr.refuse_unsafe_flags([]))


class DspTests(Case):
    def lint(self, config, fb):
        report = lint_dsp_config(config, ported_sub_channels=[0], port_tuning_hz=fb)
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        self.assertIn('subsonic_highpass', json.dumps(report['checks']))

    def test_yaml_of_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name):
                report = pr.analyze(pr.preset_values(name))
                self.lint(read_yaml(report['camilladsp_yaml']), report['tuning']['fb_hz'])

    def test_many_boxes_pass_the_linter(self):
        for xmax in (10, 16, 30):
            for mass in (0, 100, 1000):
                for watts in (100, 5000):
                    box = base(pr_xmax_mm=xmax, pr_added_mass_g=mass, amp_rms_watts=watts)
                    self.lint(pr.dsp_config(box), pr.tuning(box)['fb_hz'])

    def test_linter_would_notice_a_missing_highpass(self):
        config = pr.dsp_config(BASE)
        config['pipeline'][0]['names'].remove('pr_subsonic')
        self.assertEqual(pr.lint_config(config, 26)['verdict'], 'fail')

    def test_order_without_a_trim(self):
        self.assertEqual(pr.dsp_config(BASE)['pipeline'][0]['names'], ['pr_subsonic', 'pr_limiter'])

    def test_order_with_a_trim(self):
        self.assertEqual(pr.dsp_config(base(pr_xmax_mm=16))['pipeline'][0]['names'],
                         ['pr_trim', 'pr_subsonic', 'pr_limiter'])

    def test_highpass(self):
        parameters = pr.dsp_config(BASE)['filters']['pr_subsonic']['parameters']
        self.assertEqual((parameters['type'], parameters['order']), ('ButterworthHighpass', 4))

    def test_default_limiter(self):
        self.assertEqual(pr.dsp_config(BASE)['filters']['pr_limiter']['parameters']['clip_limit'], -1.0)

    def test_yaml_round_trip(self):
        for name in SAFE:
            config = pr.dsp_config(pr.preset_values(name))
            self.assertEqual(read_yaml(pr.render_yaml(config)), config)

    def test_port_advisor_accepts_the_yaml(self):
        for name in SAFE:
            text = pr.analyze(pr.preset_values(name))['camilladsp_yaml']
            self.assertTrue(port_velocity_advisor.assert_cut_only(camilladsp_yaml=text))

    def test_response_never_boosts(self):
        for xmax, gain in ((16, -2.0), (25, 0.0)):
            report = analyze_chain_response(pr.dsp_config(base(pr_xmax_mm=xmax)), frequencies_hz=[10, 20, 1000])
            channel = report['channels'][0]
            self.assertLessEqual(channel['peak_gain_db'], gain + 1e-3)
            self.assertAlmostEqual(channel['magnitude_db'][2], gain, 3)
            self.assertLess(channel['magnitude_db'][0], -20)                    # held back below the tuning


class PresetTests(Case):
    def report(self, name):
        return pr.analyze(pr.preset_values(name))

    def clean(self, name, fb, ratio, corner):
        report = self.report(name)
        self.assertEqual(report['status'], 'CLEAN')
        self.assertEqual(report['warnings'], [])
        self.assertAlmostEqual(report['tuning']['fb_hz'], fb, delta=0.05)
        self.assertGreaterEqual(report['displacement']['vd_ratio'], ratio)
        self.assertEqual(report['displacement']['verdict'], 'SAFE')
        self.assertEqual(report['protection']['trim_db'], 0)
        self.assertFalse(report['displacement']['pr_exceeds_xmax'])
        self.assertAlmostEqual(report['protection']['subsonic_hpf_hz'], corner, delta=0.05)
        self.assertNotIn('Gain', report['camilladsp_yaml'])
        self.assertIn('ButterworthHighpass', report['camilladsp_yaml'])
        self.assertIn('Limiter', report['camilladsp_yaml'])

    def test_names(self):
        self.assertEqual(set(pr.PRESETS), {*SAFE, *UNSAFE})

    def test_compact(self):
        self.clean(COMPACT, 26, 2.2, 20.5)
        self.assertEqual(pr.preset_values(COMPACT)['vb_liters'], 45)

    def test_under_bench(self):
        self.clean(BENCH, 30, 2.0, 23.4)
        self.assertEqual(pr.preset_values(BENCH)['vb_liters'], 32)

    def test_monster(self):
        self.clean(MONSTER, 22, 2.0, 18.0)
        self.assertEqual(pr.preset_values(MONSTER)['vb_liters'], 95)

    def test_marginal(self):
        report = self.report(MARGINAL)
        self.assertEqual(report['status'], 'TRIMMED')
        self.assertAlmostEqual(report['displacement']['vd_ratio'], 1.65, 6)
        self.assertEqual(report['displacement']['verdict'], 'MARGINAL_DUAL_PR_RECOMMENDED')
        self.assertEqual(report['protection']['trim_db'], -1.7)
        self.assertIn('gain: -1.7\n', report['camilladsp_yaml'])
        self.assertTrue(report['camilladsp_yaml'].endswith('names: [pr_trim, pr_subsonic, pr_limiter]\n'))

    def test_unsafe_are_refused_for_their_reason(self):
        for name, code in UNSAFE.items():
            with self.subTest(name), self.assertRaises(pr.PassiveRadiatorError) as caught:
                self.report(name)
            self.assertEqual(caught.exception.code, code)

    def test_values_are_a_copy(self):
        pr.preset_values(COMPACT)['vb_liters'] = 1
        self.assertEqual(pr.preset_values(COMPACT)['vb_liters'], 45)

    def test_unknown_preset(self):
        for name in ('nope', '', None, []):
            with self.assertRaises(pr.PassiveRadiatorError):
                pr.preset_values(name)


class ReportTests(Case):
    def test_plain_json(self):
        report = pr.analyze(BASE)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_marked_as_not_applied(self):
        report = pr.analyze(BASE)
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)

    def test_inputs_give_the_same_report(self):
        report = pr.analyze(pr.preset_values(MARGINAL))
        self.assertEqual(pr.analyze(report['inputs']), report)

    def test_deterministic(self):
        for name in SAFE:
            self.assertEqual(json.dumps(pr.analyze(pr.preset_values(name))),
                             json.dumps(pr.analyze(pr.preset_values(name))))

    def test_input_is_not_changed(self):
        box = dict(BASE)
        pr.analyze(box)
        self.assertEqual(box, BASE)

    def test_only_the_standard_library_and_this_package(self):
        tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for item in node.names:
                    self.assertIn(item.name, sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertTrue(node.level == 1 or node.module in sys.stdlib_module_names)


class CommandLineTests(Case):
    def test_safe_presets(self):
        for name in SAFE:
            status, out, err = run('--preset', name)
            self.assertEqual((status, err), (0, ''))
            self.assertIn(name, out)
            self.assertIn('Vd ratio', out)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            status, out, err = run('--preset', name)
            self.assertEqual((status, out), (2, ''))
            self.assertTrue(err.startswith('refused: '), err)

    def test_unsafe_presets_emit_no_yaml(self):
        for name in UNSAFE:
            self.assertEqual(run('--preset', name, '--emit-yaml')[:2], (2, ''))

    def test_unsafe_flags(self):
        for flag in FLAGS:
            for extra in ((), ('--preset', COMPACT), ('--list-presets',), ('--all-presets',)):
                status, out, err = run(flag, *extra)
                self.assertEqual((status, out), (2, ''))
                self.assertIn(flag, err)

    def test_real_process(self):
        good, bad = cli('--preset', COMPACT), cli('--preset', 'unsafe_undersized_pr_bottoming')
        self.assertEqual((good.returncode, good.stderr), (0, ''))
        self.assertEqual((bad.returncode, bad.stdout), (2, ''))
        self.assertIn('refused', bad.stderr)

    def test_unsafe_flag_in_a_real_process(self):
        for flag in FLAGS:
            self.assertEqual(cli('--preset', COMPACT, flag).returncode, 2)

    def test_same_output_twice(self):
        self.assertEqual(cli('--preset', MARGINAL, '--json').stdout, cli('--preset', MARGINAL, '--json').stdout)

    def test_json(self):
        status, out, _ = run('--preset', COMPACT, '--json')
        report = json.loads(out)
        self.assertEqual((status, report['preset'], report['status']), (0, COMPACT, 'CLEAN'))

    def test_json_refusal(self):
        status, out, err = run('--preset', 'unsafe_positive_pr_eq_boost', '--json')
        self.assertEqual((status, json.loads(out)['error']['code']), (2, 'unsafe_positive_eq'))
        self.assertTrue(err)

    def test_emit_yaml(self):
        for name in SAFE:
            status, out, _ = run('--preset', name, '--emit-yaml')
            self.assertEqual((status, read_yaml(out)), (0, pr.dsp_config(pr.preset_values(name))))

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(pr.PRESETS)))
        self.assertEqual(list(json.loads(run('--list-presets', '--json')[1])), list(pr.PRESETS))

    def test_all_presets(self):
        status, out, _ = run('--all-presets')
        self.assertEqual((status, len(out.splitlines()), out.count('REFUSED')), (0, 7, 3))

    def test_all_presets_json(self):
        status, out, _ = run('--all-presets', '--json')
        rows = {row['preset']: row['ok'] for row in json.loads(out)['reports']}
        self.assertEqual((status, rows), (0, {**dict.fromkeys(SAFE, True), **dict.fromkeys(UNSAFE, False)}))

    def test_own_box(self):
        status, out, err = run(*options(BASE), '--json')
        self.assertEqual((status, err), (0, ''))
        report = json.loads(out)
        self.assertEqual({name: report['inputs'][name] for name in BASE}, BASE)

    def test_short_names(self):
        args = ('--vb 50 --pr-count 1 --pr-sd 500 --pr-vas 100 --pr-mmp 300 --pr-added-mass 100 --pr-xmax 25 '
                '--active-sd 500 --active-xmax 10 --amp-rms 300 --target-fb 26 --subsonic-hpf 21 --limiter -2 '
                '--eq-boost -1 --ambient-temp 10 --json').split()
        status, out, _ = run(*args)
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)['inputs'], {**pr.DEFAULTS, **BASE, 'target_fb_hz': 26.0, 'subsonic_hpf_hz': 21.0,
                                                     'limiter_dbfs': -2.0, 'eq_boost_db': -1.0, 'ambient_temp_c': 10.0})

    def test_unsafe_values(self):
        for args in (('--eq-boost', '1'), ('--limiter', '0'), ('--subsonic-hpf', '10'), ('--vb', '0'), ('--vb', 'nan'),
                     ('--pr-count', '3'), ('--pr-mmp', '-5')):
            self.assertEqual(run('--preset', COMPACT, *args)[:2], (2, ''), args)

    def test_new_tuning_drops_the_highpass_of_the_preset(self):
        report = json.loads(run('--preset', COMPACT, '--pr-added-mass', '0', '--json')[1])
        self.close(report['protection']['subsonic_hpf_hz'], 0.78 * report['tuning']['fb_hz'])

    def test_new_tuning_keeps_a_given_highpass(self):
        self.assertEqual(run('--preset', COMPACT, '--pr-added-mass', '0', '--subsonic-hpf', '20.5')[0], 2)

    def test_bad_usage(self):
        for args in ((), ('--nope',), ('--preset', 'nope'), ('--vb', 'x'), ('--json', '--emit-yaml', '--preset', COMPACT),
                     ('--all-presets', '--vb', '40'), ('--all-presets', '--emit-yaml'), ('--pr-count', '1.5')):
            status, out, err = run(*args)
            self.assertEqual((status, out), (2, ''), args)
            self.assertTrue(err)

    def test_help(self):
        status, out, _ = run('--help')
        self.assertEqual(status, 0)
        for flag in FLAGS:
            self.assertIn(flag, out)


class RepositoryTests(Case):
    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and any(getattr(target, 'id', None) == 'TESTS' for target in node.targets))
        self.assertIn('passive_radiator_engine.py', tests)
        self.assertEqual(tests.count('passive_radiator_engine.py'), 1)

    def test_page_names_every_preset_flag_and_verdict(self):
        text = DOC.read_text(encoding='utf-8')
        for word in (*pr.PRESETS, *FLAGS, pr.SAFE, pr.MARGINAL, pr.UNDERSIZED, '```mermaid'):
            self.assertIn(word, text)

    def test_preset_table_of_the_page(self):
        text = DOC.read_text(encoding='utf-8')
        for name in SAFE:
            report = pr.analyze(pr.preset_values(name))
            trim = report['protection']['trim_db']
            self.assertIn(f"| `{name}` | {report['tuning']['fb_hz']:.2f} Hz | {report['displacement']['vd_ratio']:.2f} | "
                          f"`{report['displacement']['verdict']}` | {f'{trim:.1f} dB' if trim else 'none'} | "
                          f"{report['protection']['subsonic_hpf_hz']:.2f} Hz |", text)

    def test_commands_of_the_page_run(self):
        text = DOC.read_text(encoding='utf-8').replace('\\\n', ' ')
        commands = re.findall(rf'^python3 -m {re.escape(MODULE)} (.+)$', text, re.MULTILINE)
        self.assertGreaterEqual(len(commands), 5)
        for command in commands:
            self.assertEqual(run(*command.split())[0], 0, command)


if __name__ == '__main__':
    unittest.main()
