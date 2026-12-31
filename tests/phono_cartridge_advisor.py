"""The phono cartridge advisor: gain, loading, treble, headroom, tonearm, rumble filter, report and command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. The expected numbers are
worked out here from the formulas, not taken from the module. Run it with
PYTHONPATH=. python3 -B tests/phono_cartridge_advisor.py.
"""
import ast
import contextlib
import dataclasses
import io
import itertools
import json
import math
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import phono_cartridge_advisor as pc

MODULE = ROOT / 'garage_audio/phono_cartridge_advisor.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (NAN, INF, -INF, True, False, '5', '', [5], {}, (1,), 1j, 10 ** 400, -10 ** 400)
NOT_NAMES = (0, 1, True, '', 'unknown', 'MM', [], ['mm'], {}, NAN, b'mm')
DBU = 0.7745966692414834

# A chain without any trouble: -18 dBFS nominal in the Scarlett, i.e. +4 dBu.
MM = {'cartridge_type': 'mm', 'rated_output_mv': 5.0, 'preamp_gain_db': 48.0, 'interface': 'scarlett_2i2',
      'coil_inductance_mh': 500.0, 'coil_resistance_ohm': 800.0, 'tonearm_wire_pf': 30.0, 'cable_pf': 100.0,
      'preamp_input_pf': 100.0, 'recommended_min_pf': 100.0, 'recommended_max_pf': 300.0,
      'preamp_input_overload_mv': 100.0, 'tonearm_effective_mass_g': 10.0, 'cartridge_mass_g': 6.0,
      'compliance_cu': 15.0, 'subwoofer_type': 'ported', 'has_rumble_filter': True}
MC = {'cartridge_type': 'mc_low', 'rated_output_mv': 0.5, 'preamp_gain_db': 68.0, 'interface': 'scarlett_2i2',
      'coil_inductance_mh': 0.05, 'coil_resistance_ohm': 10.0, 'load_resistance_ohm': 150.0, 'tonearm_wire_pf': 30.0,
      'cable_pf': 100.0, 'preamp_input_pf': 100.0, 'preamp_input_overload_mv': 10.0, 'tonearm_effective_mass_g': 12.0,
      'cartridge_mass_g': 8.0, 'compliance_cu': 12.0}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'inputs', 'gain',
               'resistive_load', 'capacitive_load', 'headroom', 'tonearm', 'rumble', 'findings', 'recommendations',
               'warnings', 'violations', 'not_judged', 'assumptions', 'safety_note'}
NUMBERS = ('rated_output_mv', 'preamp_gain_db', 'reference_velocity_cm_s', 'adc_full_scale_dbu',
           'nominal_headroom_dbfs', 'coil_inductance_mh', 'coil_resistance_ohm', 'load_resistance_ohm',
           'tonearm_wire_pf', 'cable_pf', 'preamp_input_pf', 'recommended_min_pf', 'recommended_max_pf',
           'preamp_input_overload_mv', 'peak_groove_velocity_cm_s', 'click_above_peak_db', 'tonearm_effective_mass_g',
           'cartridge_mass_g', 'mounting_hardware_g', 'compliance_cu', 'compliance_100hz_cu', 'limiter_dbfs')


def db(ratio):
    return 20 * math.log10(ratio)


def chain(base=MM, **changes):
    """The base values with changes; None takes a value out."""
    return {name: value for name, value in {**base, **changes}.items() if value is not None}


def audit(base=MM, **changes):
    return pc.audit_phono_chain(**chain(base, **changes))


def gain_only(kind='mm', output=5.0, gain=40.0, **more):
    return pc.audit_phono_chain(cartridge_type=kind, rated_output_mv=output, preamp_gain_db=gain, **more)


def response(frequency, henry, coil, load, farad):
    """|H| by hand, as a series impedance into the parallel admittance."""
    omega = 2 * math.pi * frequency
    real, imaginary = 1 + coil / load - omega ** 2 * henry * farad, omega * (henry / load + coil * farad)
    return 1 / math.hypot(real, imaginary)


class Case(unittest.TestCase):
    def codes(self, report):
        return {item.code: item.severity for item in report.findings}

    def finding(self, report, code):
        found = [item for item in report.findings if item.code == code]
        self.assertEqual(len(found), 1, (code, self.codes(report)))
        return found[0]

    def has(self, report, code, severity):
        self.assertEqual(self.codes(report).get(code), severity, self.codes(report))

    def lacks(self, report, *codes):
        self.assertFalse(set(codes) & set(self.codes(report)), self.codes(report))

    def refused(self, name, base=MM, **changes):
        with self.assertRaises(ValueError) as caught:
            audit(base, **changes)
        self.assertIsInstance(caught.exception, pc.PhonoCartridgeAdvisorError)
        self.assertTrue(str(caught.exception).startswith(name + ':'), caught.exception)
        return caught.exception


class TargetTests(Case):
    def test_minus_10_dbv_is_0_316228_v(self):
        self.assertAlmostEqual(gain_only().gain.target_vrms, 0.316228, 6)

    def test_plus_4_dbu_is_1_227653_v(self):
        self.assertAlmostEqual(gain_only(target='pro_plus4dbu').gain.target_vrms, 1.227653, 6)

    def test_plus_4_dbu_reads_back_as_4_dbu(self):
        self.assertAlmostEqual(gain_only(target='pro_plus4dbu').gain.target_dbu, 4.0, 9)

    def test_minus_10_dbv_reads_back_as_minus_10_dbv(self):
        self.assertAlmostEqual(gain_only().gain.target_dbv, -10.0, 9)

    def test_default_without_adc_is_consumer(self):
        self.assertEqual(gain_only().gain.target, 'consumer_minus10dbv')

    def test_default_with_interface_is_adc(self):
        self.assertEqual(gain_only(interface='umc1820').gain.target, 'adc')

    def test_default_with_full_scale_is_adc(self):
        self.assertEqual(gain_only(adc_full_scale_dbu=18).gain.target, 'adc')

    def test_scarlett_full_scale_and_nominal(self):
        self.assertAlmostEqual(gain_only(interface='scarlett_2i2').gain.target_dbu, 22 - 18)

    def test_umc1820_full_scale_and_nominal(self):
        self.assertAlmostEqual(gain_only(interface='umc1820').gain.target_dbu, 11 - 18)

    def test_custom_full_scale_and_nominal(self):
        report = gain_only(adc_full_scale_dbu=16, nominal_headroom_dbfs=-20)
        self.assertAlmostEqual(report.gain.target_vrms, DBU * 10 ** (-4 / 20))

    def test_preset_equals_the_same_custom_adc(self):
        self.assertEqual(gain_only(interface='umc1820').gain, gain_only(adc_full_scale_dbu=11).gain)

    def test_nominal_level_of_a_preset_can_be_changed(self):
        report = gain_only(interface='scarlett_2i2', nominal_headroom_dbfs=-24)
        self.assertAlmostEqual(report.gain.target_dbu, -2)

    def test_line_target_with_adc_still_gives_dbfs(self):
        report = gain_only(target='consumer_minus10dbv', interface='scarlett_2i2')
        self.assertAlmostEqual(report.gain.ideal_gain_db, db(10 ** -0.5 / 0.005))
        self.assertAlmostEqual(report.gain.nominal_dbfs, db(0.5 / DBU) - 22)

    def test_adc_target_without_adc(self):
        self.assertEqual(self.refused('adc_full_scale_dbu', interface=None, target='adc').code, 'missing_field')

    def test_stated_full_scale_replaces_the_one_of_the_preset(self):
        both = gain_only(interface='scarlett_2i2', adc_full_scale_dbu=12)
        alone = gain_only(adc_full_scale_dbu=12)
        self.assertEqual((both.gain, both.headroom, both.findings), (alone.gain, alone.headroom, alone.findings))
        self.assertAlmostEqual(both.gain.target_dbu, 12 - 18)
        self.assertEqual(audit({}, **both.to_dict()['inputs']), both)

    def test_a_stated_full_scale_of_0_dbu_counts(self):
        self.assertAlmostEqual(gain_only(interface='scarlett_2i2', adc_full_scale_dbu=0).gain.target_dbu, -18)

    def test_a_stated_full_scale_does_not_hide_a_wrong_preset(self):
        self.refused('interface', interface='unknown', adc_full_scale_dbu=12)

    def test_headroom_only_for_the_adc_target(self):
        self.refused('nominal_headroom_dbfs', interface=None, nominal_headroom_dbfs=-18)

    def test_list_interfaces(self):
        self.assertEqual({name: item['adc_full_scale_dbu'] for name, item in pc.list_interfaces().items()},
                         {'scarlett_2i2': 22.0, 'umc1820': 11.0})

    def test_list_interfaces_is_a_copy(self):
        pc.list_interfaces()['umc1820']['adc_full_scale_dbu'] = 0
        self.assertEqual(pc.INTERFACES['umc1820']['adc_full_scale_dbu'], 11.0)


class GainTests(Case):
    def test_mm_ideal_gain(self):
        self.assertAlmostEqual(gain_only().gain.ideal_gain_db, 36.0206, 4)

    def test_mc_low_ideal_gain(self):
        self.assertAlmostEqual(gain_only('mc_low', 0.3, 60).gain.ideal_gain_db, 60.4576, 4)

    def test_mc_high_ideal_gain(self):
        self.assertAlmostEqual(gain_only('mc_high', 2.0, 44).gain.ideal_gain_db, db(10 ** -0.5 / 0.002))

    def test_mi_ideal_gain(self):
        self.assertAlmostEqual(gain_only('mi', 4.0, 38).gain.ideal_gain_db, db(10 ** -0.5 / 0.004))

    def test_ideal_gain_function(self):
        self.assertAlmostEqual(pc.ideal_gain_db(5, 0.5), 40.0)

    def test_ideal_gain_function_is_finite_for_the_smallest_floats(self):
        for arguments in ((5e-324, 1e6), (1e6, 5e-324), (5e-324, 5e-324)):
            with self.subTest(arguments=arguments):
                self.assertTrue(math.isfinite(pc.ideal_gain_db(*arguments)))

    def test_ideal_gain_function_refuses(self):
        for value in (*NOT_NUMBERS, 0, -1, None):
            for arguments in ((value, 1), (1, value)):
                with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                    pc.ideal_gain_db(*arguments)

    def test_gain_error_is_actual_minus_ideal(self):
        gain = gain_only(gain=40).gain
        self.assertAlmostEqual(gain.gain_error_db, 40 - 36.0206, 4)

    def test_nominal_output(self):
        gain = gain_only(gain=40).gain
        self.assertAlmostEqual(gain.nominal_vrms, 0.5)
        self.assertAlmostEqual(gain.nominal_dbv, db(0.5))
        self.assertAlmostEqual(gain.nominal_dbu, db(0.5 / DBU))

    def test_nominal_dbfs_none_without_adc(self):
        self.assertIsNone(gain_only().gain.nominal_dbfs)

    def test_nominal_dbfs_at_the_ideal_gain(self):
        ideal = gain_only(interface='umc1820').gain.ideal_gain_db
        self.assertAlmostEqual(gain_only(gain=ideal, interface='umc1820').gain.nominal_dbfs, -18)

    def test_mc_loading_loss_reduces_delivered_signal(self):
        gain = audit(MC, load_resistance_ohm=90).gain
        self.assertAlmostEqual(gain.delivered_mv, 0.45)

    def test_mc_loading_loss_raises_ideal_gain(self):
        unloaded = audit(MC, coil_resistance_ohm=None, coil_inductance_mh=None).gain.ideal_gain_db
        self.assertAlmostEqual(audit(MC, load_resistance_ohm=90).gain.ideal_gain_db - unloaded, -db(0.9))

    def test_good_gain_passes(self):
        self.has(audit(), 'GAIN_OK', 'PASS')

    def threshold(self, error):
        ideal = gain_only().gain.ideal_gain_db
        return self.codes(gain_only(gain=ideal + error))

    def test_over_gain_exactly_6_db_passes(self):
        self.assertEqual(self.threshold(6)['GAIN_OK'], 'PASS')

    def test_over_gain_above_6_db_warns(self):
        self.assertEqual(self.threshold(6.01)['OVER_GAIN'], 'WARN')

    def test_over_gain_exactly_12_db_warns(self):
        self.assertEqual(self.threshold(12)['OVER_GAIN'], 'WARN')

    def test_over_gain_above_12_db_fails(self):
        self.assertEqual(self.threshold(12.01)['OVER_GAIN'], 'FAIL')

    def test_under_gain_exactly_6_db_passes(self):
        self.assertEqual(self.threshold(-6)['GAIN_OK'], 'PASS')

    def test_under_gain_above_6_db_warns(self):
        self.assertEqual(self.threshold(-6.01)['UNDER_GAIN'], 'WARN')

    def test_under_gain_exactly_15_db_warns(self):
        self.assertEqual(self.threshold(-15)['UNDER_GAIN'], 'WARN')

    def test_under_gain_above_15_db_fails(self):
        self.assertEqual(self.threshold(-15.01)['UNDER_GAIN'], 'FAIL')

    def test_over_and_under_never_both(self):
        for gain in range(0, 101, 5):
            codes = self.codes(gain_only(gain=gain))
            self.assertEqual(len({'OVER_GAIN', 'UNDER_GAIN', 'GAIN_OK'} & set(codes)), 1)

    def test_advice_names_the_ideal_gain(self):
        self.assertIn('about 36.0 dB', self.finding(gain_only(gain=45), 'OVER_GAIN').recommendation)
        self.assertIn('about 36.0 dB', self.finding(gain_only(gain=25), 'UNDER_GAIN').recommendation)

    def test_peaks_limit_the_recommended_gain(self):
        gain = audit(peak_groove_velocity_cm_s=50).gain
        self.assertTrue(gain.limited_by_peaks)
        self.assertAlmostEqual(gain.recommended_gain_db - gain.ideal_gain_db, -3.0)

    def test_default_peaks_do_not_limit_the_gain(self):
        self.assertFalse(audit().gain.limited_by_peaks)

    def test_recommended_gain_never_above_ideal(self):
        for velocity, full in itertools.product((5, 25, 50, 100), (0, 11, 22, 40)):
            gain = gain_only(adc_full_scale_dbu=full, peak_groove_velocity_cm_s=velocity).gain
            self.assertLessEqual(gain.recommended_gain_db, gain.ideal_gain_db + 1e-9)

    def test_gain_advice_mentions_a_wrong_load(self):
        text = self.finding(audit(MC, load_resistance_ohm=10, preamp_gain_db=50), 'UNDER_GAIN').recommendation
        self.assertIn('correct the load first', text)

    def test_gain_advice_is_plain_with_a_right_load(self):
        self.assertNotIn('load', self.finding(audit(MC, preamp_gain_db=50), 'UNDER_GAIN').recommendation)


class InputMismatchTests(Case):
    def test_mc_low_into_mm_gain_fails(self):
        self.has(gain_only('mc_low', 0.3, 40), 'MC_INTO_MM_INPUT', 'FAIL')

    def test_mm_into_mc_gain_fails(self):
        self.has(gain_only('mm', 5, 60), 'MM_INTO_MC_INPUT', 'FAIL')

    def test_mi_into_mc_gain_fails(self):
        self.has(gain_only('mi', 4, 60), 'MM_INTO_MC_INPUT', 'FAIL')

    def test_mc_high_into_mc_gain_fails(self):
        self.has(gain_only('mc_high', 2.5, 62), 'MM_INTO_MC_INPUT', 'FAIL')

    def test_mc_high_into_mm_gain_passes(self):
        self.lacks(gain_only('mc_high', 2.5, 42), 'MC_INTO_MM_INPUT', 'MM_INTO_MC_INPUT')

    def test_low_output_mi_may_use_60_db(self):
        report = gain_only('mi', 0.4, 60)
        self.has(report, 'GAIN_OK', 'PASS')
        self.lacks(report, 'MM_INTO_MC_INPUT')

    def test_strong_mc_low_with_48_db_passes(self):
        report = gain_only('mc_low', 1.0, 48)
        self.has(report, 'GAIN_OK', 'PASS')
        self.lacks(report, 'MC_INTO_MM_INPUT')

    def test_mc_low_just_above_the_mm_range(self):
        self.lacks(gain_only('mc_low', 0.3, 48.1), 'MC_INTO_MM_INPUT')
        self.has(gain_only('mc_low', 0.3, 48), 'MC_INTO_MM_INPUT', 'FAIL')

    def test_mm_just_below_the_mc_range(self):
        self.lacks(gain_only('mm', 5, 54.9), 'MM_INTO_MC_INPUT')
        self.has(gain_only('mm', 5, 55), 'MM_INTO_MC_INPUT', 'FAIL')

    def test_mismatch_and_gain_advice_name_the_same_gain(self):
        for report in (gain_only('mc_low', 0.3, 40), gain_only('mm', 5, 60)):
            found = {re.search(r'about ([\d.]+) dB', item.recommendation).group(1) for item in report.findings
                     if item.category == 'gain'}
            self.assertEqual(len(found), 1)

    def test_mismatch_makes_the_report_fail(self):
        self.assertEqual(gain_only('mc_low', 0.3, 40).status, 'FAIL')


class ResistiveTests(Case):
    def test_ratio(self):
        self.assertAlmostEqual(audit(MC).resistive_load.load_to_coil_ratio, 15)

    def test_attenuation_formula(self):
        for load, coil in ((100, 10), (100, 40), (47000, 800), (10, 10), (1, 20000)):
            self.assertAlmostEqual(pc.divider_attenuation_db(load, coil), db(load / (load + coil)))

    def test_equal_load_costs_6_db(self):
        self.assertAlmostEqual(pc.divider_attenuation_db(40, 40), -6.0206, 4)

    def test_attenuation_is_never_positive(self):
        for load, coil in itertools.product((1, 100, 1e6), (0.1, 10, 20000)):
            self.assertLessEqual(pc.divider_attenuation_db(load, coil), 0)

    def test_loss_is_the_magnitude(self):
        load = audit(MC).resistive_load
        self.assertEqual(load.loss_db, -load.attenuation_db)

    def test_ratio_is_reported_for_all_types(self):
        for kind in pc.CARTRIDGE_TYPES:
            load = audit(cartridge_type=kind, load_resistance_ohm=47000).resistive_load
            self.assertAlmostEqual(load.load_to_coil_ratio, 58.75)

    def test_optimal_range_for_moving_coils(self):
        load = audit(MC).resistive_load
        self.assertEqual((load.optimal_min_ohm, load.optimal_max_ohm), (100, 250))

    def test_no_optimal_range_for_mm(self):
        self.assertIsNone(audit().resistive_load.optimal_min_ohm)

    def test_below_5_times_warns(self):
        self.has(audit(MC, load_resistance_ohm=49.9), 'LOAD_TOO_LOW', 'WARN')

    def test_exactly_5_times_passes(self):
        self.has(audit(MC, load_resistance_ohm=50), 'LOAD_OK', 'PASS')

    def test_exactly_2_times_warns(self):
        self.has(audit(MC, load_resistance_ohm=20), 'LOAD_TOO_LOW', 'WARN')

    def test_below_2_times_fails(self):
        self.has(audit(MC, load_resistance_ohm=19.9), 'LOAD_TOO_LOW', 'FAIL')

    def test_mc_high_low_load(self):
        self.has(audit(MC, cartridge_type='mc_high', load_resistance_ohm=30), 'LOAD_TOO_LOW', 'WARN')

    def test_47k_on_mc_low_warns(self):
        self.has(audit(MC, load_resistance_ohm=47000), 'MC_LOAD_TOO_HIGH', 'WARN')

    def test_10k_on_mc_low_warns(self):
        self.has(audit(MC, load_resistance_ohm=10000), 'MC_LOAD_TOO_HIGH', 'WARN')

    def test_just_below_10k_on_mc_low_passes(self):
        self.has(audit(MC, load_resistance_ohm=9999), 'LOAD_OK', 'PASS')

    def test_47k_on_mc_low_warns_without_the_coil_resistance(self):
        self.has(gain_only('mc_low', 0.3, 60, load_resistance_ohm=47000), 'MC_LOAD_TOO_HIGH', 'WARN')

    def test_10k_within_the_optimal_range_is_not_flagged(self):
        self.has(gain_only('mc_low', 0.3, 60, load_resistance_ohm=12000, coil_resistance_ohm=1000), 'LOAD_OK', 'PASS')

    def test_47k_on_mc_high_passes(self):
        self.has(audit(MC, cartridge_type='mc_high', load_resistance_ohm=47000), 'LOAD_OK', 'PASS')

    def test_advice_names_the_optimal_range(self):
        for load in (10, 47000):
            texts = audit(MC, load_resistance_ohm=load).recommendations()
            self.assertTrue(any('10 to 25 times its coil resistance, 100 to 250 ohm' in text for text in texts))

    def test_following_the_mc_advice_passes(self):
        for load in (100, 250):
            self.has(audit(MC, load_resistance_ohm=load), 'LOAD_OK', 'PASS')

    def test_mm_default_load(self):
        self.assertEqual(audit().resistive_load.load_resistance_ohm, 47000)

    def test_mi_and_mc_high_default_load(self):
        for kind in ('mi', 'mc_high'):
            self.assertEqual(audit(cartridge_type=kind).resistive_load.load_resistance_ohm, 47000)

    def test_mc_low_has_no_default_load(self):
        self.assertEqual(self.refused('load_resistance_ohm', MC, load_resistance_ohm=None).code, 'missing_field')

    def test_mm_into_a_100_ohm_input_fails(self):
        self.has(audit(load_resistance_ohm=100), 'LOAD_TOO_LOW', 'FAIL')

    def test_unusual_mm_load_warns(self):
        for load in (21999, 100001):
            self.has(audit(load_resistance_ohm=load), 'MM_LOAD_UNUSUAL', 'WARN')

    def test_mm_load_limits_pass(self):
        for load in (22000, 100000):
            self.has(audit(load_resistance_ohm=load), 'LOAD_OK', 'PASS')

    def test_low_inductance_mi_may_use_a_low_load(self):
        self.has(audit(cartridge_type='mi', coil_resistance_ohm=10, coil_inductance_mh=1, load_resistance_ohm=1000),
                 'LOAD_OK', 'PASS')

    def test_not_judged_without_the_coil_resistance(self):
        report = gain_only()
        self.assertIsNone(report.resistive_load)
        self.assertTrue(any(text.startswith('resistive_load:') for text in report.not_judged))


class ResonanceMathTests(Case):
    PARTS = (500, 800, 47000, 250)
    SI = (0.5, 800, 47000, 250e-12)

    def test_total_capacitance(self):
        self.assertEqual(pc.total_capacitance_pf(30, 100, 150), 280)

    def test_capacitance_of_the_audit(self):
        self.assertEqual(audit().capacitive_load.total_capacitance_pf, 230)

    def test_a_part_may_be_zero(self):
        self.assertEqual(pc.total_capacitance_pf(0, 100, 0), 100)

    def test_lc_resonance(self):
        self.assertAlmostEqual(pc.lc_resonance_hz(500, 250), 1 / (2 * math.pi * math.sqrt(0.5 * 250e-12)))
        self.assertAlmostEqual(pc.lc_resonance_hz(500, 250), 14235.25, 2)

    def test_four_times_the_capacitance_halves_the_resonance(self):
        self.assertAlmostEqual(pc.lc_resonance_hz(500, 100) / pc.lc_resonance_hz(500, 400), 2)

    def test_audit_uses_the_resonance(self):
        self.assertAlmostEqual(audit().capacitive_load.resonance_hz, pc.lc_resonance_hz(500, 230))

    def test_response_is_0_db_at_1_khz(self):
        self.assertAlmostEqual(pc.rlc_response_db(1000, *self.PARTS), 0)

    def test_response_by_hand(self):
        for frequency in (20, 5000, 10000, 15000, 20000, 100000):
            wanted = db(response(frequency, *self.SI) / response(1000, *self.SI))
            self.assertAlmostEqual(pc.rlc_response_db(frequency, *self.PARTS), wanted, 9)

    def test_audit_reports_10_15_and_20_khz(self):
        load, parts = audit().capacitive_load, (500, 800, 47000, 230)
        self.assertEqual((load.response_10khz_db, load.response_15khz_db, load.response_20khz_db),
                         tuple(pc.rlc_response_db(frequency, *parts) for frequency in (10000, 15000, 20000)))

    def test_peak_is_the_maximum_of_the_response(self):
        for parts in (self.PARTS, (500, 800, 100000, 250), (300, 500, 47000, 600), (900, 1300, 47000, 400)):
            _, frequency, peak = pc.rlc_peak(*parts)
            grid = [pc.rlc_response_db(step, *parts) for step in range(1000, 40000, 50)]
            self.assertGreaterEqual(peak, max(grid) - 1e-9)
            self.assertAlmostEqual(peak, max(grid), 3)
            self.assertAlmostEqual(peak, pc.rlc_response_db(frequency, *parts))

    def test_q(self):
        henry, coil, load, farad = self.SI
        wanted = math.sqrt((1 + coil / load) * henry * farad) / (henry / load + coil * farad)
        self.assertAlmostEqual(pc.rlc_peak(*self.PARTS)[0], wanted)

    def test_peak_of_a_known_q(self):
        # A small coil resistance leaves the textbook low-pass: peak = Q / sqrt(1 - 1 / (4 Q^2)).
        q, _, peak = pc.rlc_peak(1, 0.1, 10000, 100)
        self.assertAlmostEqual(peak, db(q / math.sqrt(1 - 1 / (4 * q * q))), 3)

    def test_no_peak_when_overdamped(self):
        q, frequency, peak = pc.rlc_peak(500, 800, 10000, 250)
        self.assertLess(q, math.sqrt(0.5))
        self.assertEqual((frequency, peak), (None, 0.0))

    def test_more_load_resistance_raises_the_peak(self):
        peaks = [pc.rlc_peak(500, 800, load, 250)[2] for load in (47000, 68000, 100000)]
        self.assertEqual(peaks, sorted(peaks))
        self.assertLess(peaks[0], peaks[2])

    def test_functions_refuse_bad_values(self):
        for value in (*NOT_NUMBERS, 0, -1):
            with self.subTest(value=value):
                for call in (lambda: pc.lc_resonance_hz(value, 100), lambda: pc.lc_resonance_hz(100, value),
                             lambda: pc.rlc_response_db(value, *self.PARTS), lambda: pc.rlc_peak(value, 1, 1, 1),
                             lambda: pc.divider_attenuation_db(value, 1), lambda: pc.divider_attenuation_db(1, value)):
                    self.assertRaises(ValueError, call)


class TrebleTests(Case):
    def test_typical_mm_passes(self):
        self.has(audit(), 'TREBLE_OK', 'PASS')

    def test_typical_mi_passes(self):
        self.has(audit(cartridge_type='mi'), 'TREBLE_OK', 'PASS')

    def test_peak_warns(self):
        report = audit(load_resistance_ohm=80000)
        self.assertTrue(3 < report.capacitive_load.audible_peak_db <= 6)
        self.has(report, 'TREBLE_PEAK', 'WARN')

    def test_high_peak_fails(self):
        report = audit(load_resistance_ohm=200000, coil_resistance_ohm=300)
        self.assertGreater(report.capacitive_load.audible_peak_db, 6)
        self.has(report, 'TREBLE_PEAK', 'FAIL')

    def test_rolloff_warns(self):
        report = audit(cable_pf=450)
        self.assertTrue(-9 <= report.capacitive_load.response_15khz_db < -4)
        self.has(report, 'TREBLE_ROLLOFF', 'WARN')

    def test_extreme_capacitance_fails(self):
        report = audit(cable_pf=900)
        self.assertLess(report.capacitive_load.response_15khz_db, -9)
        self.has(report, 'TREBLE_ROLLOFF', 'FAIL')

    def test_excess_capacitance_pulls_the_resonance_down(self):
        self.assertLess(audit(cable_pf=900).capacitive_load.resonance_hz, 8000)

    def severity(self, peak, loss):
        load = pc.CapacitiveLoad(200.0, audible_peak_db=peak, response_15khz_db=loss)
        return load.treble_severity()

    def test_peak_limits(self):
        self.assertEqual([self.severity(peak, 0)[0] for peak in (3, 3.01, 6, 6.01)], ['PASS', 'WARN', 'WARN', 'FAIL'])

    def test_rolloff_limits(self):
        self.assertEqual([self.severity(0, loss)[1] for loss in (-4, -4.01, -9, -9.01)],
                         ['PASS', 'WARN', 'WARN', 'FAIL'])

    def test_ultrasonic_peak_counts_only_up_to_20_khz(self):
        load = audit(coil_inductance_mh=100, coil_resistance_ohm=200).capacitive_load
        self.assertGreater(load.peak_hz, 20000)
        self.assertAlmostEqual(load.audible_peak_db, load.response_20khz_db)
        self.assertLess(load.audible_peak_db, load.peak_db)

    def test_no_audible_peak_without_a_peak(self):
        self.assertEqual(audit(load_resistance_ohm=10000).capacitive_load.audible_peak_db, 0)

    def test_peak_advice_reduces_a_high_load_first(self):
        text = self.finding(audit(load_resistance_ohm=90000), 'TREBLE_PEAK').recommendation
        self.assertIn('Set the load to 47000 ohm', text)

    def test_rolloff_advice_raises_a_low_load(self):
        self.assertIn('Raise the load', self.finding(audit(load_resistance_ohm=15000), 'TREBLE_ROLLOFF').recommendation)

    def test_rolloff_advice_reduces_the_capacitance(self):
        self.assertIn('Reduce the capacitance', self.finding(audit(cable_pf=450), 'TREBLE_ROLLOFF').recommendation)

    def test_peak_and_rolloff_share_one_advice(self):
        report = audit(cable_pf=900, coil_resistance_ohm=200)
        self.assertEqual(self.finding(report, 'TREBLE_PEAK').recommendation,
                         self.finding(report, 'TREBLE_ROLLOFF').recommendation)

    def test_scarce_capacitance_is_not_to_be_reduced(self):
        for load in (47000, 30000):
            report = audit(cable_pf=900, coil_resistance_ohm=200, load_resistance_ohm=load, recommended_min_pf=1200,
                           recommended_max_pf=None)
            self.assertFalse([text for text in report.recommendations() if 'Reduce the capacitance' in text])

    def test_scarce_capacitance_with_a_peak_lowers_the_load(self):
        report = audit(coil_inductance_mh=200, coil_resistance_ohm=300, recommended_min_pf=280)
        self.assertIn('33000 ohm', self.finding(report, 'TREBLE_PEAK').recommendation)

    def test_not_judged_without_the_inductance(self):
        report = audit(coil_inductance_mh=None)
        self.assertIsNone(report.capacitive_load.resonance_hz)
        self.assertTrue(any(text.startswith('treble_response:') for text in report.not_judged))


class MovingCoilTrebleTests(Case):
    def test_resonance_is_ultrasonic(self):
        self.assertGreater(audit(MC).capacitive_load.resonance_hz, 1e6)

    def test_passes(self):
        report = audit(MC)
        self.has(report, 'TREBLE_OK', 'PASS')
        self.has(report, 'CAPACITANCE_OK', 'PASS')

    def test_flat_up_to_20_khz(self):
        load = audit(MC).capacitive_load
        for value in (load.response_10khz_db, load.response_15khz_db, load.response_20khz_db):
            self.assertAlmostEqual(value, 0, 1)

    def test_800_pf_is_no_trouble(self):
        self.lacks(audit(MC, cable_pf=800), 'CAPACITANCE_EXTREME', 'TREBLE_ROLLOFF', 'TREBLE_PEAK')

    def test_extreme_capacitance_warns(self):
        self.has(audit(MC, cable_pf=2000), 'CAPACITANCE_EXTREME', 'WARN')

    def test_exactly_1000_pf_passes(self):
        self.has(audit(MC, cable_pf=870), 'CAPACITANCE_OK', 'PASS')

    def test_too_little_capacitance_does_not_matter(self):
        self.has(audit(MC, recommended_min_pf=500), 'CAPACITANCE_OK', 'PASS')

    def test_above_the_maker_maximum_warns(self):
        self.has(audit(MC, recommended_max_pf=200), 'CAPACITANCE_TOO_HIGH', 'WARN')

    def test_maker_maximum_overrides_the_extreme_limit(self):
        self.has(audit(MC, cable_pf=2000, recommended_max_pf=5000), 'CAPACITANCE_OK', 'PASS')

    def test_treble_never_fails_for_moving_coils(self):
        report = audit(MC, coil_inductance_mh=5000)
        self.assertEqual({item.severity for item in report.findings if item.category == 'treble_response'}, {'WARN'})

    def test_rolloff_advice_with_a_low_load(self):
        report = audit(MC, coil_inductance_mh=2, load_resistance_ohm=60)
        self.assertIn('Raise the load', self.finding(report, 'TREBLE_ROLLOFF').recommendation)


class CapacitanceRangeTests(Case):
    def test_within(self):
        self.has(audit(), 'CAPACITANCE_OK', 'PASS')

    def test_exact_limits_pass(self):
        self.has(audit(recommended_min_pf=230, recommended_max_pf=230), 'CAPACITANCE_OK', 'PASS')

    def test_above(self):
        report = audit(recommended_max_pf=200)
        self.has(report, 'CAPACITANCE_TOO_HIGH', 'WARN')
        self.assertIn('at least 30 pF', self.finding(report, 'CAPACITANCE_TOO_HIGH').recommendation)

    def test_below(self):
        report = audit(recommended_min_pf=250)
        self.has(report, 'CAPACITANCE_TOO_LOW', 'WARN')
        self.assertIn('Add 20 pF', self.finding(report, 'CAPACITANCE_TOO_LOW').recommendation)

    def test_only_a_minimum(self):
        self.has(audit(recommended_min_pf=250, recommended_max_pf=None), 'CAPACITANCE_TOO_LOW', 'WARN')

    def test_only_a_maximum(self):
        self.has(audit(recommended_min_pf=None, recommended_max_pf=200), 'CAPACITANCE_TOO_HIGH', 'WARN')

    def test_no_range(self):
        report = audit(recommended_min_pf=None, recommended_max_pf=None)
        self.lacks(report, 'CAPACITANCE_OK', 'CAPACITANCE_TOO_HIGH', 'CAPACITANCE_TOO_LOW')
        self.assertIn('capacitance: the range of the maker is not given.', report.not_judged)

    def test_below_without_the_inductance(self):
        report = audit(coil_inductance_mh=None, recommended_min_pf=250)
        self.assertIn('Add 20 pF', self.finding(report, 'CAPACITANCE_TOO_LOW').recommendation)

    def test_no_added_capacitance_if_it_spoils_the_treble(self):
        report = audit(recommended_min_pf=900, recommended_max_pf=1000)
        self.has(report, 'TREBLE_OK', 'PASS')
        self.assertIn('Do not add', self.finding(report, 'CAPACITANCE_TOO_LOW').recommendation)

    def test_minimum_above_maximum(self):
        self.refused('recommended_min_pf', recommended_min_pf=301)

    def test_no_capacitance_at_all_is_refused(self):
        self.refused('total_capacitance_pf', tonearm_wire_pf=0, cable_pf=0, preamp_input_pf=0)

    def test_half_a_group_is_refused(self):
        for name in ('tonearm_wire_pf', 'cable_pf', 'preamp_input_pf'):
            self.assertEqual(self.refused(name, **{name: None}).code, 'missing_field')

    def test_inductance_needs_the_coil_resistance(self):
        self.refused('coil_resistance_ohm', coil_resistance_ohm=None)

    def test_inductance_needs_the_capacitance(self):
        self.refused('cable_pf', tonearm_wire_pf=None, cable_pf=None, preamp_input_pf=None)


class HeadroomTests(Case):
    def test_groove_boost(self):
        for velocity, wanted in ((25, 13.9794), (30, 15.5630), (50, 20.0)):
            self.assertAlmostEqual(pc.groove_boost_db(velocity), wanted, 4)

    def test_groove_boost_with_another_reference(self):
        self.assertAlmostEqual(pc.groove_boost_db(35.4, 3.54), 20)

    def test_cartridge_peak(self):
        self.assertAlmostEqual(gain_only().headroom.cartridge_peak_mv, 30)

    def test_margins(self):
        peaks = gain_only(preamp_input_overload_mv=100).headroom
        self.assertAlmostEqual(peaks.preamp_margin_nominal_db, db(20))
        self.assertAlmostEqual(peaks.preamp_margin_peak_db, db(100 / 30))

    def test_margins_use_the_loaded_output(self):
        self.assertAlmostEqual(audit(MC, load_resistance_ohm=90).headroom.preamp_margin_nominal_db, db(10 / 0.45))

    def overload(self, margin):
        return self.codes(gain_only(preamp_input_overload_mv=30 * 10 ** (margin / 20)))

    def test_margin_of_3_db_passes(self):
        self.assertEqual(self.overload(3)['PREAMP_MARGIN_OK'], 'PASS')

    def test_margin_below_3_db_warns(self):
        self.assertEqual(self.overload(2.99)['PREAMP_MARGIN_LOW'], 'WARN')

    def test_margin_of_0_db_warns(self):
        self.assertEqual(self.overload(0)['PREAMP_MARGIN_LOW'], 'WARN')

    def test_margin_below_0_db_fails(self):
        self.assertEqual(self.overload(-0.01)['PREAMP_OVERLOAD'], 'FAIL')

    def test_overload_not_judged_without_the_value(self):
        report = gain_only()
        self.assertIsNone(report.headroom.preamp_margin_peak_db)
        self.assertTrue(any(text.startswith('preamp_overload:') for text in report.not_judged))

    def test_hot_pressing_overloads_where_a_normal_one_does_not(self):
        self.has(audit(preamp_input_overload_mv=45), 'PREAMP_MARGIN_OK', 'PASS')
        self.has(audit(preamp_input_overload_mv=45, peak_groove_velocity_cm_s=50), 'PREAMP_OVERLOAD', 'FAIL')

    def test_peak_output(self):
        peaks = gain_only().headroom
        self.assertAlmostEqual(peaks.peak_output_vrms, 3.0)
        self.assertAlmostEqual(peaks.peak_output_dbu, db(3 / DBU))

    def test_adc_peak(self):
        self.assertAlmostEqual(gain_only(interface='umc1820').headroom.adc_peak_dbfs, db(3 / DBU) - 11)

    def test_divider_loss_counts_the_same_for_nominal_and_peak(self):
        light = audit(MC, load_resistance_ohm=1000).headroom
        heavy = audit(MC, load_resistance_ohm=20).headroom
        coil = MC['coil_resistance_ohm']
        loss = db((1000 / (1000 + coil)) / (20 / (20 + coil)))
        self.assertAlmostEqual(light.adc_peak_dbfs - heavy.adc_peak_dbfs, loss)
        self.assertAlmostEqual(db(light.cartridge_peak_mv / heavy.cartridge_peak_mv), loss)
        self.assertAlmostEqual(light.peak_output_dbu - heavy.peak_output_dbu, loss)

    def test_adc_not_judged_without_an_adc(self):
        report = gain_only()
        self.assertIsNone(report.headroom.adc_peak_dbfs)
        self.assertTrue(any(text.startswith('adc_headroom:') for text in report.not_judged))

    def adc(self, peak):
        ideal = gain_only(interface='umc1820')
        gain = 40 + peak - ideal.headroom.adc_peak_dbfs
        return self.codes(gain_only(gain=gain, interface='umc1820'))

    def test_adc_peak_of_minus_1_passes(self):
        self.assertEqual(self.adc(-1)['ADC_MARGIN_OK'], 'PASS')

    def test_adc_peak_above_minus_1_warns(self):
        self.assertEqual(self.adc(-0.99)['ADC_MARGIN_LOW'], 'WARN')

    def test_adc_peak_of_0_fails(self):
        self.assertEqual(self.adc(0)['ADC_CLIPPING'], 'FAIL')

    def test_same_gain_clips_the_umc_and_not_the_scarlett(self):
        self.has(gain_only(gain=42, interface='umc1820'), 'ADC_CLIPPING', 'FAIL')
        self.has(gain_only(gain=42, interface='scarlett_2i2'), 'ADC_MARGIN_OK', 'PASS')

    def test_hot_pressing_clips_at_the_nominal_gain(self):
        report = audit(peak_groove_velocity_cm_s=50)
        self.has(report, 'GAIN_OK', 'PASS')
        self.has(report, 'ADC_CLIPPING', 'FAIL')

    def test_clipping_advice_says_that_a_limiter_does_not_help(self):
        text = self.finding(audit(peak_groove_velocity_cm_s=50), 'ADC_CLIPPING').recommendation
        self.assertIn('cannot undo', text)

    def test_low_peak_velocity_warns(self):
        self.has(audit(peak_groove_velocity_cm_s=24.9), 'PEAK_VELOCITY_LOW', 'WARN')

    def test_realistic_peak_velocities_do_not_warn(self):
        for velocity in (25, 50):
            self.lacks(audit(peak_groove_velocity_cm_s=velocity), 'PEAK_VELOCITY_LOW')

    def test_peak_below_the_reference_is_refused(self):
        self.refused('peak_groove_velocity_cm_s', peak_groove_velocity_cm_s=9, reference_velocity_cm_s=10)


class ClickTests(Case):
    def test_not_judged_unless_given(self):
        report = audit()
        self.assertIsNone(report.headroom.adc_click_dbfs)
        self.lacks(report, 'CLICKS_OK', 'CLICK_ADC_CLIPPING')

    def test_levels(self):
        plain, click = audit().headroom, audit(click_above_peak_db=6).headroom
        self.assertAlmostEqual(click.adc_click_dbfs, plain.adc_peak_dbfs + 6)
        self.assertAlmostEqual(click.preamp_margin_click_db, plain.preamp_margin_peak_db - 6)

    def test_small_clicks_pass(self):
        self.has(audit(click_above_peak_db=1), 'CLICKS_OK', 'PASS')

    def test_clicks_without_any_limit_are_not_judged(self):
        report = gain_only(click_above_peak_db=10)
        self.lacks(report, 'CLICKS_OK', 'CLICK_ADC_CLIPPING', 'CLICK_PREAMP_OVERLOAD')
        self.assertTrue(any(text.startswith('clicks:') for text in report.not_judged))
        self.assertFalse(any(text.startswith('clicks:') for text in gain_only().not_judged))

    def test_passing_clicks_name_only_what_was_judged(self):
        for changes, judged in (({'interface': None}, 'the preamp input.'),
                                ({'preamp_input_overload_mv': None}, 'the ADC.'),
                                ({}, 'the preamp input or the ADC.')):
            with self.subTest(judged=judged):
                text = self.finding(audit(click_above_peak_db=1, **changes), 'CLICKS_OK').message
                self.assertTrue(text.endswith('do not clip ' + judged), text)

    def test_adc_clicks_only_warn(self):
        report = audit(click_above_peak_db=30)
        self.has(report, 'CLICK_ADC_CLIPPING', 'WARN')
        self.has(report, 'CLICK_PREAMP_OVERLOAD', 'WARN')
        self.assertEqual(report.status, 'WARN')

    def test_moderate_clicks_get_a_fitting_gain(self):
        report = audit(click_above_peak_db=6)
        self.assertIn('Lower the gain', self.finding(report, 'CLICK_ADC_CLIPPING').recommendation)
        fixed = audit(click_above_peak_db=6, preamp_gain_db=math.floor(report.gain.recommended_gain_db * 10) / 10)
        self.has(fixed, 'CLICKS_OK', 'PASS')
        self.has(fixed, 'GAIN_OK', 'PASS')

    def test_loud_clicks_do_not_lower_the_gain(self):
        report = audit(click_above_peak_db=30)
        self.assertFalse(report.gain.limited_by_peaks)
        self.assertIn('accept', self.finding(report, 'CLICK_ADC_CLIPPING').recommendation)


class TonearmTests(Case):
    def arm(self, frequency):
        mass = 1e6 / ((2 * math.pi * frequency) ** 2 * 15)
        return audit(tonearm_effective_mass_g=mass - 6.5)

    def test_exact_formula(self):
        wanted = 1 / (2 * math.pi * math.sqrt(16.5e-3 * 15e-3))
        self.assertAlmostEqual(audit().tonearm.resonance_hz, wanted)
        self.assertAlmostEqual(pc.tonearm_resonance_hz(16.5, 15), wanted)

    def test_known_value(self):
        self.assertAlmostEqual(pc.tonearm_resonance_hz(20, 12.665), 10.0, 2)

    def test_159_rule(self):
        self.assertAlmostEqual(pc.tonearm_resonance_hz(18, 20), 159.155 / math.sqrt(360), 3)

    def test_default_hardware_mass(self):
        self.assertEqual(audit().tonearm.total_effective_mass_g, 16.5)

    def test_hardware_mass_counts(self):
        self.assertEqual(audit(mounting_hardware_g=2).tonearm.total_effective_mass_g, 18)

    def test_hardware_mass_may_be_zero(self):
        self.assertEqual(audit(mounting_hardware_g=0).tonearm.total_effective_mass_g, 16)

    def test_ideal_passes(self):
        for frequency in (8, 10, 12):
            self.has(self.arm(frequency), 'ARM_RESONANCE_OK', 'PASS')

    def test_7_to_8_hz_warns(self):
        for frequency in (7, 7.99):
            self.has(self.arm(frequency), 'ARM_RESONANCE_LOW', 'WARN')

    def test_below_7_hz_fails(self):
        self.has(self.arm(6.99), 'ARM_RESONANCE_LOW', 'FAIL')

    def test_12_to_14_hz_warns(self):
        self.has(self.arm(12.01), 'ARM_RESONANCE_HIGH', 'WARN')
        self.has(audit(tonearm_effective_mass_g=5, cartridge_mass_g=4, compliance_cu=15), 'ARM_RESONANCE_HIGH', 'WARN')

    def test_exactly_14_hz_warns_and_above_fails(self):
        for frequency, severity in ((14, 'WARN'), (14.01, 'FAIL')):
            compliance = 1e6 / ((2 * math.pi * frequency) ** 2 * 16.5)
            self.has(audit(compliance_cu=compliance), 'ARM_RESONANCE_HIGH', severity)

    def test_heavy_arm_with_a_soft_cartridge(self):
        self.has(audit(tonearm_effective_mass_g=25, compliance_cu=35), 'ARM_RESONANCE_LOW', 'FAIL')

    def test_light_arm_with_a_stiff_cartridge(self):
        self.has(audit(tonearm_effective_mass_g=6, compliance_cu=5), 'ARM_RESONANCE_HIGH', 'FAIL')

    def test_ideal_mass_range(self):
        arm = audit().tonearm
        self.assertAlmostEqual(pc.tonearm_resonance_hz(arm.ideal_min_mass_g, 15), 12)
        self.assertAlmostEqual(pc.tonearm_resonance_hz(arm.ideal_max_mass_g, 15), 8)

    def test_low_advice_reduces_mass_or_compliance(self):
        text = self.finding(self.arm(6), 'ARM_RESONANCE_LOW').recommendation
        self.assertIn('at most 26.3 g', text)
        self.assertNotIn('heavier', text)

    def test_high_advice_adds_mass_or_compliance(self):
        text = self.finding(audit(compliance_cu=6), 'ARM_RESONANCE_HIGH').recommendation
        self.assertIn('at least 29.4 g', text)
        self.assertNotIn('lighter', text)

    def test_following_the_compliance_advice_passes(self):
        for compliance, code in ((60, 'ARM_RESONANCE_LOW'), (4, 'ARM_RESONANCE_HIGH')):
            text = self.finding(audit(compliance_cu=compliance), code).recommendation
            wanted = float(re.search(r'([\d.]+) cu\.', text).group(1))
            self.has(audit(compliance_cu=wanted), 'ARM_RESONANCE_OK', 'PASS')

    def test_100_hz_compliance(self):
        self.assertAlmostEqual(pc.compliance_10hz_from_100hz(10), 17)
        arm = audit(compliance_cu=None, compliance_100hz_cu=10).tonearm
        self.assertAlmostEqual(arm.compliance_cu, 17)
        self.assertTrue(arm.compliance_estimated_from_100hz)

    def test_10_hz_compliance_is_not_an_estimate(self):
        self.assertFalse(audit().tonearm.compliance_estimated_from_100hz)

    def test_both_compliances_conflict(self):
        self.assertEqual(self.refused('compliance_100hz_cu', compliance_100hz_cu=10).code, 'conflict')

    def test_half_a_group_is_refused(self):
        for name in ('tonearm_effective_mass_g', 'cartridge_mass_g', 'compliance_cu'):
            self.assertEqual(self.refused(name, **{name: None}).code, 'missing_field')

    def test_not_judged_without_values(self):
        report = gain_only()
        self.assertIsNone(report.tonearm)
        self.assertTrue(any(text.startswith('tonearm_resonance:') for text in report.not_judged))


class RumbleTests(Case):
    def ported(self, **changes):
        return audit(has_rumble_filter=False, **changes)

    def test_ported_without_a_filter_warns(self):
        self.has(self.ported(), 'RUMBLE_FILTER_MISSING', 'WARN')

    def test_ported_with_a_filter_passes(self):
        report = audit()
        self.has(report, 'RUMBLE_FILTER_PRESENT', 'PASS')
        self.assertIsNone(report.rumble.camilladsp_filters)

    def test_sealed_and_none_pass(self):
        for kind in ('sealed', 'none'):
            report = self.ported(subwoofer_type=kind)
            self.has(report, 'RUMBLE_OK', 'PASS')
            self.assertFalse(report.rumble.recommended)

    def test_low_arm_resonance_warns_for_every_type(self):
        for kind in pc.SUBWOOFER_TYPES:
            self.has(self.ported(subwoofer_type=kind, compliance_cu=40), 'RUMBLE_FILTER_MISSING', 'WARN')

    def test_corner_frequencies(self):
        self.assertEqual(self.ported().rumble.highpass_hz, 20)
        self.assertEqual(self.ported(subwoofer_type='sealed').rumble.highpass_hz, 18)

    def test_filters(self):
        self.assertEqual(self.ported().rumble.camilladsp_filters, {
            'phono_rumble_highpass': {'type': 'BiquadCombo', 'parameters': {
                'type': 'ButterworthHighpass', 'freq': 20.0, 'order': 4}},
            'phono_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False}}})

    def test_filters_have_no_gain(self):
        self.assertNotIn('gain', json.dumps(self.ported().rumble.camilladsp_filters))

    def test_response_never_boosts(self):
        for frequency in (0.5, 5, 10, 18, 20, 30, 100, 1000, 20000):
            for corner in (18, 19, 20):
                self.assertLessEqual(pc.highpass_response_db(frequency, corner), 0)

    def test_response_is_3_db_down_at_the_corner(self):
        self.assertAlmostEqual(pc.highpass_response_db(20, 20), -3.0103, 4)

    def test_response_an_octave_below(self):
        self.assertAlmostEqual(pc.highpass_response_db(10, 20), -10 * math.log10(257))

    def test_attenuation_at_the_arm_resonance(self):
        report = self.ported()
        self.assertAlmostEqual(report.rumble.attenuation_at_arm_resonance_db,
                               -10 * math.log10(1 + (20 / report.tonearm.resonance_hz) ** 8))

    def test_no_attenuation_without_a_tonearm(self):
        self.assertIsNone(gain_only(subwoofer_type='ported').rumble.attenuation_at_arm_resonance_db)

    def test_limiter_bounds_are_allowed(self):
        for ceiling in (-12.0, -0.1):
            filters = self.ported(limiter_dbfs=ceiling).rumble.camilladsp_filters
            self.assertEqual(filters['phono_limiter']['parameters']['clip_limit'], ceiling)

    def test_limiter_outside_is_refused(self):
        for ceiling in (-12.01, -0.09, 0, 1):
            self.refused('limiter_dbfs', limiter_dbfs=ceiling)

    def test_highpass_outside_18_to_20_hz_is_refused(self):
        for corner in (17.9, 20.1, 0, -20, *NOT_NUMBERS):
            with self.assertRaises(ValueError):
                pc.rumble_filters(corner)

    def test_cut_only_refuses_boosts(self):
        for bad in ({'eq': {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 30, 'q': 1, 'gain': 3}}},
                    {'gain': {'type': 'Gain', 'parameters': {'gain': 1}}}, {'x': {}}, {'x': None}, [], None,
                    {'l': {'type': 'Limiter', 'parameters': {'clip_limit': 0.0}}},
                    {'l': {'type': 'Limiter', 'parameters': {}}},
                    {'h': {'type': 'BiquadCombo', 'parameters': {
                        'type': 'ButterworthHighpass', 'freq': 20, 'order': 4, 'gain': 2}}},
                    {'h': {'type': 'BiquadCombo', 'parameters': {
                        'type': 'ButterworthHighpass', 'freq': 20, 'order': 4.0}}},
                    {'l': {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': 'no'}}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pc.assert_cut_only(bad)

    def test_cut_only_accepts_the_proposal(self):
        filters = pc.rumble_filters()
        self.assertIs(pc.assert_cut_only(filters), filters)

    def test_advice_warns_of_a_bass_boost(self):
        text = self.finding(self.ported(), 'RUMBLE_FILTER_MISSING').recommendation
        self.assertIn('cut-only high-pass at 20 Hz', text)
        self.assertIn('Do not make up for it with a bass boost', text)


class ReportTests(Case):
    def test_good_mm_chain_passes(self):
        report = audit()
        self.assertEqual((report.status, report.recommendations(), report.not_judged), ('PASS', (), ()))

    def test_good_mc_chain_passes(self):
        self.assertEqual(audit(MC).status, 'PASS')

    def test_one_warning_warns(self):
        report = audit(has_rumble_filter=False)
        self.assertEqual((report.status, report.ok), ('WARN', True))

    def test_one_failure_fails(self):
        report = audit(has_rumble_filter=False, compliance_cu=60)
        self.assertEqual((report.status, report.ok), ('FAIL', False))

    def test_status_is_the_worst_finding(self):
        for gain, velocity, compliance in itertools.product((30, 48, 70), (20, 30, 50), (5, 15, 60)):
            report = audit(preamp_gain_db=gain, peak_groove_velocity_cm_s=velocity, compliance_cu=compliance)
            self.assertEqual(report.status, max((item.severity for item in report.findings), key=pc.SEVERITIES.index))

    def test_findings_are_complete(self):
        for report in (audit(), audit(MC, load_resistance_ohm=10, preamp_gain_db=30), gain_only()):
            for item in report.findings:
                self.assertRegex(item.code, r'^[A-Z_]+$')
                self.assertIn(item.severity, pc.SEVERITIES)
                self.assertTrue(item.category and item.message.endswith('.') and item.recommendation.endswith('.'))

    def test_codes_are_unique_in_a_report(self):
        report = audit(MC, load_resistance_ohm=10, preamp_gain_db=30, click_above_peak_db=40)
        codes = [item.code for item in report.findings]
        self.assertEqual(len(codes), len(set(codes)))

    def test_failures_come_first(self):
        report = audit(has_rumble_filter=False, compliance_cu=60)
        self.assertIn('Bring the whole mass down', report.recommendations()[0])

    def test_passes_are_not_in_the_recommendations(self):
        self.assertNotIn('No change is needed for this check.', audit(compliance_cu=60).recommendations())

    def test_recommendations_are_never_repeated(self):
        texts = audit(cable_pf=900, coil_resistance_ohm=200).recommendations()
        self.assertEqual(len(texts), len(set(texts)))

    def test_recommendations_never_contradict(self):
        opposites = (('Raise the gain', 'Lower the gain'), ('Raise the load', 'Lower the load'),
                     ('Add ', 'Reduce the capacitance'), ('Add ', 'Take away'), ('mass down', 'mass up'))
        for gain, load, cable, low, velocity, click in itertools.product(
                (30, 40, 46, 50, 60), (5000, 30000, 47000, 150000), (0, 100, 400, 900), (50, 400), (25, 50),
                (None, 10)):
            report = audit(preamp_gain_db=gain, load_resistance_ohm=load, cable_pf=cable, recommended_min_pf=low,
                           recommended_max_pf=500, peak_groove_velocity_cm_s=velocity, click_above_peak_db=click)
            texts = [text for text in report.recommendations() if 'cut-only' not in text]
            for one, other in opposites:
                self.assertFalse(any(text.startswith(one) or f' {one}' in text for text in texts)
                                 and any(other in text for text in texts), texts)

    def test_following_the_gain_advice_ends_the_gain_trouble(self):
        for kind, output, interface, velocity in itertools.product(
                ('mm', 'mc_low'), (0.2, 0.5, 5), ('scarlett_2i2', 'umc1820'), (25, 30, 50)):
            first = gain_only(kind, output, 20, interface=interface, peak_groove_velocity_cm_s=velocity)
            wanted = math.floor(first.gain.recommended_gain_db * 10) / 10
            second = gain_only(kind, output, wanted, interface=interface, peak_groove_velocity_cm_s=velocity)
            self.assertEqual(second.status, 'PASS', self.codes(second))

    def test_report_is_frozen(self):
        report = audit()
        for item in (report, report.chain, report.gain, report.findings[0]):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                item.status = 'PASS'

    def test_keys(self):
        self.assertEqual(set(audit().to_dict()), REPORT_KEYS)

    def test_schema(self):
        report = audit().to_dict()
        self.assertEqual((report['schema_version'], report['kind'], report['applied'], report['live_sound_changed']),
                         (1, 'phono_cartridge', False, False))

    def test_json_round_trip(self):
        for report in (audit(has_rumble_filter=False).to_dict(), audit(MC).to_dict(), gain_only().to_dict()):
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_inputs_give_the_same_report_again(self):
        for report in (audit(), audit(MC, interface=None, adc_full_scale_dbu=16.7), gain_only()):
            self.assertEqual(pc.audit_phono_chain(**json.loads(json.dumps(report.to_dict()))['inputs']), report)

    def test_warnings_and_violations(self):
        report = audit(has_rumble_filter=False, compliance_cu=60)
        found = report.to_dict()
        for name, level in (('warnings', 'WARN'), ('violations', 'FAIL')):
            self.assertEqual(found[name], [item.message for item in report.findings if item.severity == level])

    def test_same_values_same_report(self):
        self.assertEqual(audit(), audit())

    def test_no_minus_zero_in_the_report(self):
        self.assertNotRegex(json.dumps(audit(MC, peak_groove_velocity_cm_s=5).to_dict()), r'-0\.0[,}\]]')

    def test_values_at_the_limits_never_crash(self):
        for name in NUMBERS:
            low, high, _ = pc.LIMITS[name]
            for value in (low, high):
                changes = {name: value}
                if name == 'adc_full_scale_dbu':
                    changes['interface'] = None
                if name == 'compliance_100hz_cu':
                    changes['compliance_cu'] = None
                if name == 'recommended_min_pf':
                    changes['recommended_max_pf'] = 10000
                if name == 'recommended_max_pf':
                    changes['recommended_min_pf'] = 0
                with self.subTest(name=name, value=value):
                    json.dumps(audit(**changes).to_dict(), allow_nan=False)


class ValidationTests(Case):
    def number(self, name):
        """Everything that is no number within the limits of this field is refused by name."""
        low, high, _ = pc.LIMITS[name]
        for value in (*NOT_NUMBERS, math.nextafter(low, -INF), math.nextafter(high, INF), low - 1, high + 1):
            with self.subTest(name=name, value=value):
                self.refused(name, **{name: value})

    def test_required_fields(self):
        for name in ('cartridge_type', 'rated_output_mv', 'preamp_gain_db'):
            self.assertEqual(self.refused(name, **{name: None}).code, 'missing_field')

    def test_none_for_a_field_with_a_default_number(self):
        for name in ('reference_velocity_cm_s', 'peak_groove_velocity_cm_s', 'mounting_hardware_g', 'limiter_dbfs'):
            with self.assertRaisesRegex(ValueError, name):
                pc.audit_phono_chain(**{**MM, name: None})

    def test_unknown_field(self):
        self.assertEqual(self.refused('stylus', stylus=1).code, 'unknown_field')

    def test_zero_is_refused_where_it_makes_no_sense(self):
        for name in ('rated_output_mv', 'reference_velocity_cm_s', 'coil_inductance_mh', 'coil_resistance_ohm',
                     'load_resistance_ohm', 'preamp_input_overload_mv', 'peak_groove_velocity_cm_s',
                     'tonearm_effective_mass_g', 'cartridge_mass_g', 'compliance_cu'):
            self.refused(name, **{name: 0})

    def test_cartridge_type(self):
        for value in NOT_NAMES:
            self.refused('cartridge_type', cartridge_type=value)

    def test_subwoofer_type(self):
        for value in (*NOT_NAMES, 'mm'):
            self.refused('subwoofer_type', subwoofer_type=value)

    def test_interface(self):
        for value in NOT_NAMES:
            self.refused('interface', interface=value)

    def test_target(self):
        for value in NOT_NAMES:
            self.refused('target', target=value)

    def test_rumble_filter_flag(self):
        for value in (0, 1, 'true', '', [], NAN):
            self.refused('has_rumble_filter', has_rumble_filter=value)

    def test_the_dataclass_validates_too(self):
        with self.assertRaises(ValueError):
            pc.PhonoChain('mm', True, 40)

    def test_integers_become_floats(self):
        self.assertIs(type(pc.PhonoChain('mm', 5, 40).rated_output_mv), float)

    def test_error_payload(self):
        error = self.refused('interface', interface='x')
        self.assertEqual(pc.error_payload(error), {'code': 'invalid_argument', 'message': str(error)})

    def test_message_names_the_limits(self):
        self.assertIn('from 0.01 to 50 mV', str(self.refused('rated_output_mv', rated_output_mv=51)))

    def test_all_numbers_are_covered(self):
        fields = {field.name for field in dataclasses.fields(pc.PhonoChain)}
        self.assertEqual(set(NUMBERS), fields & set(pc.LIMITS))


def _add_number_tests():
    for name in NUMBERS:
        def test(self, name=name):
            self.number(name)
        setattr(ValidationTests, f'test_number_{name}', test)


_add_number_tests()


class CommandLineTests(Case):
    MM = ('--cartridge-type', 'mm', '--rated-output-mv', '5', '--preamp-gain-db', '48', '--interface', 'scarlett_2i2')

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = pc.main(list(argv))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def module(self, *argv):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.phono_cartridge_advisor', *argv], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)

    def bad(self, *argv):
        code, out, err = self.run_main(*argv)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def test_pass_exits_0(self):
        code, out, err = self.run_main(*self.MM)
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(out.startswith('Phono chain: PASS\n'))

    def test_warn_exits_0(self):
        code, out, _ = self.run_main(*self.MM, '--subwoofer-type', 'ported')
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith('Phono chain: WARN\n'))

    def test_fail_exits_1(self):
        code, out, _ = self.run_main(*self.MM, '--peak-groove-velocity-cm-s', '50')
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith('Phono chain: FAIL\n'))

    def test_json_is_the_report(self):
        code, out, _ = self.run_main(*self.MM, '--json')
        self.assertEqual((code, json.loads(out)), (0, gain_only(gain=48, interface='scarlett_2i2').to_dict()))

    def test_json_failure_exits_1(self):
        code, out, _ = self.run_main(*self.MM, '--peak-groove-velocity-cm-s', '50', '--json')
        self.assertEqual((code, json.loads(out)['status']), (1, 'FAIL'))

    def test_every_field_has_an_option(self):
        argv = []
        for name, value in MM.items():
            argv += ['--' + name.replace('_', '-')] + ([] if value is True else [str(value)])
        code, out, _ = self.run_main(*argv, '--json')
        self.assertEqual((code, json.loads(out)), (0, audit().to_dict()))

    def test_negative_values(self):
        code, out, _ = self.run_main(*self.MM, '--limiter-dbfs', '-6', '--nominal-headroom-dbfs', '-20', '--json')
        self.assertEqual((code, json.loads(out)['inputs']['limiter_dbfs']), (0, -6))

    def test_full_scale_option_replaces_the_one_of_the_preset(self):
        code, out, err = self.run_main(*self.MM, '--adc-full-scale-dbu', '12', '--json')
        report = json.loads(out)
        self.assertEqual((code, err, report['gain']['target_dbu']), (1, '', -6.0))
        self.assertIn('ADC_CLIPPING', [item['code'] for item in report['findings']])

    def test_text_shows_all_parts(self):
        argv = []
        for name, value in MM.items():
            if value is not True:
                argv += ['--' + name.replace('_', '-'), str(value)]
        out = self.run_main(*argv)[1]
        for part in ('Gain ', 'Nominal output', 'Peak output', 'Preamp margin', 'Resistive load', 'LC resonance',
                     'Treble ', 'Arm resonance', 'Rumble filter', 'Checks:', 'Recommendations:', 'Read-only'):
            self.assertIn(part, out)

    def test_text_lists_what_is_not_judged(self):
        self.assertIn('Not judged:', self.run_main(*self.MM)[1])

    def test_text_marks_an_estimated_compliance(self):
        out = self.run_main(*self.MM, '--tonearm-effective-mass-g', '10', '--cartridge-mass-g', '6',
                            '--compliance-100hz-cu', '10')[1]
        self.assertIn('17 cu (estimated)', out)

    def test_invalid_value(self):
        self.assertIn('rated_output_mv:', self.bad('--cartridge-type', 'mm', '--rated-output-mv', '0',
                                                   '--preamp-gain-db', '40'))

    def test_nan_and_infinity(self):
        for value in ('nan', 'inf', '1e999'):
            self.assertIn('cable_pf:', self.bad(*self.MM, '--cable-pf', value))

    def test_invalid_type(self):
        self.assertIn('cartridge_type:', self.bad(*self.MM, '--cartridge-type', 'laser'))

    def test_missing_required(self):
        self.assertIn('cartridge_type: is required', self.bad())

    def test_not_a_number(self):
        self.bad(*self.MM, '--cable-pf', 'long')

    def test_unknown_option(self):
        self.bad(*self.MM, '--stylus', '1')

    def test_no_abbreviations(self):
        self.bad(*self.MM, '--cable', '100')

    def test_invalid_value_with_json(self):
        code, out, err = self.run_main('--cartridge-type', 'laser', '--rated-output-mv', '5', '--preamp-gain-db', '40',
                                       '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))

    def test_list_interfaces(self):
        code, out, _ = self.run_main('--list-interfaces')
        self.assertEqual(code, 0)
        self.assertIn('umc1820', out)
        self.assertEqual(json.loads(self.run_main('--list-interfaces', '--json')[1]), pc.list_interfaces())

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)

    def test_as_a_module(self):
        done = self.module(*self.MM, '--json')
        self.assertEqual((done.returncode, json.loads(done.stdout)['status'], done.stderr), (0, 'PASS', ''))

    def test_failure_as_a_module(self):
        self.assertEqual(self.module(*self.MM, '--peak-groove-velocity-cm-s', '50').returncode, 1)

    def test_invalid_as_a_module(self):
        done = self.module(*self.MM, '--interface', 'unknown')
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))
        self.assertTrue(done.stderr.startswith('error: interface:'))


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_opens_nothing(self):
        called = {node.func.id for node in ast.walk(self.TREE)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {'open', 'exec', 'eval', '__import__', 'compile', 'input'})

    def test_no_host_values(self):
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\bhw:|://', self.TEXT))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'phono_cartridge_advisor.py'"), 1)


if __name__ == '__main__':
    unittest.main()
