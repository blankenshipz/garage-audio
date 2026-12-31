"""Tests of the speaker cable damping engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import io
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import speaker_cable_damping_engine as cable
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.speaker_cable_damping_engine'
DOC = ROOT / 'docs' / 'speaker-cable-damping-engine.md'
SHORT, PATIO, CEILING, PORTED = SAFE = (
    'short_12awg_copper_8ohm_optimal', 'long_patio_18awg_cca_4ohm_ripple_and_loss',
    'ceiling_rafter_16awg_copper_4ohm_moderate', 'ported_sub_14awg_50ft_guarded')
UNSAFE = BOOST, SHORTED = 'unsafe_boost_cable_loss_makeup', 'unsafe_1ohm_short_circuit_load'
COPPER = {10: 0.003277, 12: 0.005211, 14: 0.008286, 16: 0.01317, 18: 0.02095, 20: 0.03331, 22: 0.05296}
DIRECT = ('--run-length-m', '5', '--awg', '12', '--speaker-z-nom-ohm', '8', '--speaker-z-min-ohm', '6.4',
          '--speaker-z-peak-ohm', '40', '--resonance-freq-hz', '55')


def request(**more):
    return {'run_length_m': 5.0, 'awg': 12, 'speaker_z_nom_ohm': 8.0, 'speaker_z_min_ohm': 6.4,
            'speaker_z_peak_ohm': 40.0, 'resonance_freq_hz': 55.0, **more}


def four_ohm(**more):
    return request(**{'speaker_z_nom_ohm': 4.0, 'speaker_z_min_ohm': 3.2, 'speaker_z_peak_ohm': 25.0, **more})


def ported(**more):
    return request(**{'enclosure_type': 'ported', 'fb_hz': 30.0, **more})


def with_total(ohm, **more):
    """A 4 ohm speaker with this R_total: the run length is chosen for it, without an amplifier impedance."""
    return four_ohm(awg=10, amp_output_z_ohm=0, run_length_m=ohm / (2 * COPPER[10]), **more)


def total_for_ripple(ripple, low=3.2, peak=25.0):
    """R_total for a ripple, solved from its definition."""
    k = 10 ** (ripple / 20)
    return low * peak * (k - 1) / (peak - k * low)


def expected_ripple(low, peak, total):
    return 20 * math.log10(peak / (peak + total)) - 20 * math.log10(low / (low + total))


def all_gains(text):
    return [float(value) for value in re.findall(r'"gain": (-?[\d.]+(?:e-?\d+)?)', text)]


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cable.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class WireTests(unittest.TestCase):
    def test_copper_values(self):
        self.assertEqual(cable.COPPER_OHM_PER_M, COPPER)
        for awg, want in COPPER.items():
            self.assertEqual(cable.resistance_per_m(awg), want)

    def test_round_trip_counts_twice(self):
        for awg, per_m in COPPER.items():
            self.assertAlmostEqual(cable.cable_resistance(7.5, awg), 2 * 7.5 * per_m, places=12)
            found = cable.analyze(request(awg=awg))['electrical']
            self.assertAlmostEqual(found['cable_ohm'], 10 * per_m, places=6)

    def test_cca_penalty(self):
        for awg, per_m in COPPER.items():
            self.assertAlmostEqual(cable.resistance_per_m(awg, 'cca'), 1.61 * per_m, places=12)

    def test_cca_in_the_report(self):
        plain, cca = (cable.analyze(request(conductor_material=kind))['electrical'] for kind in ('copper', 'cca'))
        self.assertAlmostEqual(cca['cable_ohm'] / plain['cable_ohm'], 1.61, places=4)
        self.assertLess(cca['df_eff'], plain['df_eff'])

    def test_temperature_derating(self):
        for temp, factor in ((20, 1), (60, 1.1572), (-20, 0.8428), (30, 1.0393)):
            self.assertAlmostEqual(cable.resistance_per_m(16, 'copper', temp), 0.01317 * factor, places=12)

    def test_temperature_in_the_report(self):
        found = cable.analyze(request(ambient_temp_c=45, conductor_material='cca'))['electrical']
        self.assertAlmostEqual(found['cable_ohm'], 10 * 0.005211 * 1.61 * (1 + 0.00393 * 25), places=6)

    def test_thinner_wire_has_more_resistance(self):
        values = [cable.resistance_per_m(awg) for awg in sorted(COPPER)]
        self.assertEqual(values, sorted(values))


class ElectricalTests(unittest.TestCase):
    def test_total_and_damping_factor(self):
        found = cable.analyze(request(amp_output_z_ohm=0.1))['electrical']
        self.assertAlmostEqual(found['total_ohm'], 0.15211, places=6)
        self.assertAlmostEqual(found['df_eff'], 8 / 0.15211, places=4)

    def test_default_amplifier_is_200_at_8_ohm(self):
        self.assertEqual(8 / cable.analyze(request())['inputs']['amp_output_z_ohm'], 200)

    def test_damping_factor_collapses_on_a_long_4_ohm_run(self):
        short, long = (cable.analyze(four_ohm(awg=18, run_length_m=length))['electrical']['df_eff']
                       for length in (1, 30))
        self.assertGreater(short, 40)
        self.assertAlmostEqual(long, 4 / (0.04 + 60 * 0.02095), places=4)
        self.assertLess(long, 4)

    def test_damping_factor_halves_with_the_impedance(self):
        self.assertAlmostEqual(cable.damping_factor(8, 0.2), 2 * cable.damping_factor(4, 0.2), places=12)

    def test_ripple_formula(self):
        for length, awg, low, peak in ((5, 12, 6.4, 40), (30, 18, 3.2, 25), (80, 22, 5, 60), (0.5, 10, 8, 8.5)):
            total = 0.04 + 2 * length * COPPER[awg]
            report = cable.analyze(request(run_length_m=length, awg=awg, speaker_z_min_ohm=low,
                                           speaker_z_peak_ohm=peak))
            self.assertAlmostEqual(report['electrical']['ripple_db'], expected_ripple(low, peak, total), places=4)

    def test_levels_at_peak_and_minimum(self):
        found = cable.analyze(PATIO)['electrical']
        total = 0.04 + 50 * 0.02095 * 1.61 * (1 + 0.00393 * 15)
        self.assertAlmostEqual(found['h_peak_db'], 20 * math.log10(25 / (25 + total)), places=4)
        self.assertAlmostEqual(found['h_min_db'], 20 * math.log10(3.2 / (3.2 + total)), places=4)
        self.assertAlmostEqual(found['ripple_db'], found['h_peak_db'] - found['h_min_db'], delta=1.1e-4)

    def test_flat_impedance_has_no_ripple(self):
        report = cable.analyze(request(speaker_z_min_ohm=8, speaker_z_peak_ohm=8, run_length_m=200, awg=22))
        self.assertEqual((report['electrical']['ripple_db'], report['resonance_trim']), (0, None))

    def test_ripple_grows_with_length(self):
        values = [cable.analyze(request(run_length_m=length))['electrical']['ripple_db'] for length in range(1, 60, 5)]
        self.assertEqual(values, sorted(values))
        self.assertGreater(values[0], 0)

    def test_loss(self):
        found = cable.analyze(four_ohm(run_length_m=20, awg=16))['electrical']
        total = 0.04 + 40 * 0.01317
        self.assertAlmostEqual(found['loss_db'], 20 * math.log10(4 / (4 + total)), places=4)
        self.assertLess(found['loss_db'], 0)

    def test_power(self):
        found = cable.analyze(four_ohm(run_length_m=20, awg=16, amp_power_w=250))['electrical']
        share = (0.04 + 0.5268) / (4 + 0.04 + 0.5268)
        self.assertAlmostEqual(found['power_wasted_pct'], 100 * share, places=4)
        self.assertAlmostEqual(found['watts_lost_in_cable'], 250 * share, places=4)

    def test_power_of_the_cable_alone(self):
        found = cable.analyze(four_ohm(run_length_m=20, awg=16, amp_power_w=250))['electrical']
        self.assertAlmostEqual(found['cable_only_watts'], 250 * 0.5268 / 4.5668, places=4)
        self.assertAlmostEqual(found['cable_only_wasted_pct'], 100 * 0.5268 / 4.5668, places=4)

    def test_default_power(self):
        found = cable.analyze(request())['electrical']
        self.assertEqual(found['watts_lost_in_cable'], found['power_wasted_pct'])


class RecommendationTests(unittest.TestCase):
    def test_is_the_thinnest_that_meets_both_targets(self):
        for nominal, low, peak in ((4, 3.2, 25), (8, 6.4, 40), (8, 8, 8)):
            for length in (1, 3, 5, 10, 15, 20, 40, 100):
                good = [awg for awg, per_m in COPPER.items()
                        if expected_ripple(low, peak, 0.04 + 2 * length * per_m) <= 0.25
                        and nominal / (0.04 + 2 * length * per_m) >= 20]
                found = cable.recommend_copper_awg(length, nominal, low, peak)
                with self.subTest(nominal=nominal, length=length):
                    self.assertEqual((found['min_copper_awg'], found['recommendation_meets_targets']),
                                     (max(good, default=10), bool(good)))

    def test_known_gauges(self):
        self.assertEqual(cable.analyze(request())['recommendation']['min_copper_awg'], 16)
        self.assertEqual(cable.analyze(four_ohm())['recommendation']['min_copper_awg'], 12)

    def test_damping_factor_alone_can_decide(self):
        found = cable.recommend_copper_awg(10, 8, 8, 8)     # no ripple at all
        self.assertEqual(found['min_copper_awg'], 16)

    def test_run_that_is_too_long(self):
        report = cable.analyze(four_ohm(run_length_m=60))
        self.assertEqual(report['recommendation']['min_copper_awg'], 10)
        self.assertIs(report['recommendation']['recommendation_meets_targets'], False)
        self.assertTrue(any('shorter run' in note for note in report['notes']))

    def test_amplifier_that_misses_the_targets_alone(self):
        report = cable.analyze(request(run_length_m=0.1, amp_output_z_ohm=2))
        self.assertIs(report['recommendation']['recommendation_meets_targets'], False)
        self.assertTrue(any('amplifier alone' in note for note in report['notes']))
        self.assertFalse(any('shorter run' in note for note in report['notes']))

    def test_is_for_copper_whatever_is_installed(self):
        self.assertEqual(cable.analyze(request(conductor_material='cca', awg=22))['recommendation'],
                         cable.analyze(request())['recommendation'])

    def test_heat_can_ask_for_a_thicker_gauge(self):
        cold, hot = (cable.recommend_copper_awg(4, 4, 3.2, 25, temp_c=temp)['min_copper_awg'] for temp in (-20, 60))
        self.assertEqual((cold, hot), (14, 12))

    def test_following_it_gives_an_optimal_cable(self):
        awg = cable.analyze(four_ohm(awg=22))['recommendation']['min_copper_awg']
        self.assertIn(cable.CABLE_GAUGE_OPTIMAL, cable.analyze(four_ohm(awg=awg))['flags'])


class TrimTests(unittest.TestCase):
    def test_gain_is_minus_the_ripple(self):
        for length in (15, 30, 100, 200):
            report = cable.analyze(four_ohm(run_length_m=length, awg=16))
            trim = report['resonance_trim']
            self.assertEqual(trim['gain_db'], -report['electrical']['ripple_db'])
            self.assertLess(trim['gain_db'], 0)

    def test_frequency_and_q(self):
        trim = cable.analyze(PATIO)['resonance_trim']
        self.assertEqual((trim['type'], trim['freq_hz'], trim['q']), ('Peaking', 70, 0.7071))

    def test_no_trim_below_half_a_db(self):
        for ripple, want in ((0.1, False), (0.3, False), (0.499, False), (0.501, True), (2, True)):
            report = cable.analyze(with_total(total_for_ripple(ripple)))
            self.assertAlmostEqual(report['electrical']['ripple_db'], ripple, places=4)
            self.assertEqual(report['resonance_trim'] is not None, want, ripple)
            self.assertEqual('"Peaking"' in report['yaml'], want, ripple)

    def test_yaml_has_the_trim(self):
        report = cable.analyze(PATIO)
        values = parse_emitted_yaml(report['yaml'])['filters']['cable_ripple_cut']['parameters']
        self.assertEqual(values, {'type': 'Peaking', 'freq': 70, 'q': 0.7071,
                                  'gain': -report['electrical']['ripple_db']})

    def test_never_positive(self):
        for length in (0.1, 5, 20, 200):
            for awg in COPPER:
                report = cable.analyze(four_ohm(run_length_m=length, awg=awg, conductor_material='cca'))
                self.assertLessEqual((report['resonance_trim'] or {'gain_db': 0})['gain_db'], 0)
                self.assertLessEqual(max(all_gains(report['yaml'])), 0)

    def test_emitted_chain_takes_the_ripple_off_at_the_resonance(self):
        report = cable.analyze(PATIO)
        plain = json.loads(json.dumps(parse_emitted_yaml(report['yaml'])))
        plain['pipeline'][-1]['names'].remove('cable_ripple_cut')
        with_cut, without = (analyze_chain_response(config, frequencies_hz=[70.0])['channels'][0]['magnitude_db'][0]
                             for config in (parse_emitted_yaml(report['yaml']), plain))
        self.assertAlmostEqual(with_cut - without, -report['electrical']['ripple_db'], places=2)


class FlagTests(unittest.TestCase):
    def flags(self, values):
        return set(cable.analyze(values)['flags'])

    def test_optimal(self):
        self.assertIn(cable.CABLE_GAUGE_OPTIMAL, self.flags(with_total(total_for_ripple(0.249))))
        self.assertNotIn(cable.CABLE_GAUGE_OPTIMAL, self.flags(with_total(total_for_ripple(0.251))))

    def test_optimal_needs_the_damping_factor_too(self):
        flat = {'speaker_z_min_ohm': 4, 'speaker_z_peak_ohm': 4}
        self.assertIn(cable.CABLE_GAUGE_OPTIMAL, self.flags(with_total(0.199, **flat)))
        found = self.flags(with_total(0.201, **flat))
        self.assertNotIn(cable.CABLE_GAUGE_OPTIMAL, found)
        self.assertIn(cable.LOW_DAMPING_FACTOR_WARN, found)

    def test_ripple(self):
        self.assertIn(cable.AUDIBLE_IMPEDANCE_RIPPLE_DAMPED, self.flags(with_total(total_for_ripple(0.501))))
        self.assertNotIn(cable.AUDIBLE_IMPEDANCE_RIPPLE_DAMPED, self.flags(with_total(total_for_ripple(0.499))))

    def test_low_damping_factor(self):
        self.assertIn(cable.LOW_DAMPING_FACTOR_WARN, self.flags(with_total(4 / 19.99)))
        self.assertNotIn(cable.LOW_DAMPING_FACTOR_WARN, self.flags(with_total(4 / 20.01)))

    def test_power_loss(self):
        self.assertIn(cable.HIGH_CABLE_POWER_LOSS_WARN, self.flags(with_total(4 / 9 + 0.001)))
        self.assertNotIn(cable.HIGH_CABLE_POWER_LOSS_WARN, self.flags(with_total(4 / 9 - 0.001)))

    def test_values_on_a_threshold_count_as_reached(self):
        self.assertIn(cable.CABLE_GAUGE_OPTIMAL, self.flags(with_total(total_for_ripple(0.25))))
        self.assertIn(cable.AUDIBLE_IMPEDANCE_RIPPLE_DAMPED, self.flags(with_total(total_for_ripple(0.5))))
        self.assertNotIn(cable.LOW_DAMPING_FACTOR_WARN, self.flags(with_total(4 / 20)))
        self.assertIn(cable.HIGH_CABLE_POWER_LOSS_WARN, self.flags(with_total(4 / 9)))

    def test_cca(self):
        self.assertIn(cable.CCA_CONDUCTOR_PENALTY_WARN, self.flags(request(conductor_material='cca')))
        self.assertNotIn(cable.CCA_CONDUCTOR_PENALTY_WARN, self.flags(request()))

    def test_no_boost_is_verified_on_every_result(self):
        for name in SAFE:
            self.assertEqual(cable.analyze(name)['flags'][-1], cable.NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED)

    def test_verdict(self):
        self.assertEqual(cable.analyze(request())['verdict'], 'pass')
        self.assertEqual(cable.analyze(request(conductor_material='cca'))['verdict'], 'warn')

    def test_between_the_thresholds_is_noted(self):
        report = cable.analyze(CEILING)
        self.assertTrue(any('not optimal' in note for note in report['notes']))


class RefusalTests(unittest.TestCase):
    def refused(self, values, field, code=None):
        with self.assertRaises(cable.CableDampingError) as caught:
            cable.analyze(values)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertIn(field, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)

    def test_boost(self):
        for values in (request(), ported(), four_ohm(run_length_m=100), {}):
            self.refused({**values, 'boost_cable_loss_makeup': True}, 'boost_cable_loss_makeup', 'unsafe_request')
        self.assertTrue(cable.analyze(request(boost_cable_loss_makeup=False))['ok'])

    def test_boost_must_be_bool(self):
        for value in (1, 0, 'false'):
            self.refused(request(boost_cable_loss_makeup=value), 'boost_cable_loss_makeup')

    def test_awg(self):
        for value in (0, 8, 11, 13, 24, -12, 12.5):
            self.refused(request(awg=value), 'awg', 'unsafe_request')

    def test_whole_float_awg(self):
        report = cable.analyze(request(awg=12.0))
        self.assertIs(type(report['inputs']['awg']), int)
        self.assertEqual(report, cable.analyze(request()))

    def test_material(self):
        for value in ('silver', 'Copper', 'CCA', '', 1, ['cca']):
            self.refused(request(conductor_material=value), 'conductor_material')

    def test_run_length(self):
        for value in (0, -1, 200.01):
            self.refused(request(run_length_m=value), 'run_length_m', 'unsafe_request')
        self.assertTrue(cable.analyze(request(run_length_m=200))['ok'])

    def test_temperature(self):
        for value in (-20.1, 60.1):
            self.refused(request(ambient_temp_c=value), 'ambient_temp_c')
        for value in (-20, 60):
            self.assertTrue(cable.analyze(request(ambient_temp_c=value))['ok'])

    def test_short_circuit_load(self):
        for value in (-1, 0, 1, 1.49):
            self.refused(request(speaker_z_min_ohm=value), 'speaker_z_min_ohm', 'unsafe_request')
        self.assertTrue(cable.analyze(request(speaker_z_min_ohm=1.5))['ok'])

    def test_minimum_above_nominal(self):
        self.refused(request(speaker_z_min_ohm=8.01), 'above speaker_z_nom_ohm', 'unsafe_request')
        self.assertTrue(cable.analyze(request(speaker_z_min_ohm=8))['ok'])

    def test_peak_below_nominal(self):
        self.refused(request(speaker_z_peak_ohm=7.99), 'below speaker_z_nom_ohm', 'unsafe_request')
        self.assertTrue(cable.analyze(request(speaker_z_peak_ohm=8))['ok'])

    def test_impedances_that_are_typing_errors(self):
        self.refused(request(speaker_z_nom_ohm=0), 'speaker_z_nom_ohm')
        self.refused(request(speaker_z_nom_ohm=101, speaker_z_peak_ohm=200), 'speaker_z_nom_ohm')
        self.refused(request(speaker_z_peak_ohm=1001), 'speaker_z_peak_ohm')

    def test_resonance(self):
        for value in (0, -55, 500.1):
            self.refused(request(resonance_freq_hz=value), 'resonance_freq_hz')

    def test_amplifier_impedance(self):
        for value in (-0.01, 2.01):
            self.refused(request(amp_output_z_ohm=value), 'amp_output_z_ohm', 'unsafe_request')
        for value in (0, 2):
            self.assertTrue(cable.analyze(request(amp_output_z_ohm=value))['ok'])

    def test_power(self):
        for value in (0, -10, 20001):
            self.refused(request(amp_power_w=value), 'amp_power_w')

    def test_limiter(self):
        for value in (-12.01, -0.09, 0, 3):
            self.refused(request(limiter_db=value), 'limiter_db', 'unsafe_request')
        for value in (-12, -0.1):
            config = parse_emitted_yaml(cable.analyze(request(limiter_db=value))['yaml'])
            self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], value)

    def test_enclosure(self):
        for value in ('bandpass', 'Sealed', '', 1):
            self.refused(request(enclosure_type=value), 'enclosure_type')

    def test_ported_without_tuning(self):
        self.refused(ported(fb_hz=None), 'fb_hz', 'missing_field')

    def test_tuning_range(self):
        for value in (0, 5, 120.1):
            self.refused(ported(fb_hz=value), 'fb_hz')

    def test_ported_high_pass_floor(self):
        self.refused(ported(sub_hpf_hz=22.49), '22.5 Hz', 'unsafe_request')
        self.refused(ported(fb_hz=20, sub_hpf_hz=17.9), 'sub_hpf_hz', 'unsafe_request')
        self.assertTrue(cable.analyze(ported(sub_hpf_hz=22.5))['ok'])

    def test_sealed_high_pass_floor(self):
        for value in (0, 17.99):
            self.refused(request(sub_hpf_hz=value), 'sub_hpf_hz', 'unsafe_request')
        self.assertTrue(cable.analyze(request(sub_hpf_hz=18))['ok'])

    def test_high_pass_that_mutes_the_bass(self):
        self.refused(request(sub_hpf_hz=120.1), 'sub_hpf_hz')

    def test_default_high_pass_is_the_floor(self):
        self.assertEqual(cable.analyze(request())['inputs']['sub_hpf_hz'], 18)
        for fb, floor in ((20, 18), (24, 18), (30, 22.5), (40, 30)):
            self.assertEqual(cable.analyze(ported(fb_hz=fb))['inputs']['sub_hpf_hz'], floor)

    def test_not_a_finite_number(self):
        for field in ('run_length_m', 'awg', 'ambient_temp_c', 'speaker_z_nom_ohm', 'speaker_z_min_ohm',
                      'speaker_z_peak_ohm', 'resonance_freq_hz', 'amp_output_z_ohm', 'amp_power_w', 'limiter_db',
                      'fb_hz', 'sub_hpf_hz'):
            for value in (math.nan, math.inf, -math.inf, '12', True, [12], 10 ** 400):
                with self.subTest(field=field, value=str(value)[:9]):
                    self.refused(ported(**{field: value}), field)

    def test_missing_fields(self):
        for field in cable.REQUIRED:
            self.refused(request(**{field: None}), field, 'missing_field')

    def test_unknown_field_and_wrong_type(self):
        self.refused(request(boost_db=3), 'unknown field', 'unknown_field')
        self.refused([1], 'request')

    def test_unknown_preset(self):
        self.refused('no_such_preset', 'preset', 'unknown_preset')

    def test_resistance_of_zero(self):
        self.refused(request(run_length_m=5e-324, amp_output_z_ohm=0), 'request', 'unusable_result')

    def test_tuning_of_a_sealed_box_is_noted(self):
        self.assertTrue(any('fb_hz' in note for note in cable.analyze(request(fb_hz=30))['notes']))


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(cable.PRESETS), SAFE + UNSAFE)
        self.assertEqual([item['name'] for item in cable.list_presets() if item['refused']], list(UNSAFE))

    def test_flags(self):
        last = cable.NO_POSITIVE_LOSS_MAKEUP_BOOST_VERIFIED
        for name, want in (
                (SHORT, [cable.CABLE_GAUGE_OPTIMAL]),
                (PATIO, [cable.AUDIBLE_IMPEDANCE_RIPPLE_DAMPED, cable.LOW_DAMPING_FACTOR_WARN,
                         cable.HIGH_CABLE_POWER_LOSS_WARN, cable.CCA_CONDUCTOR_PENALTY_WARN]),
                (CEILING, []),
                (PORTED, [cable.AUDIBLE_IMPEDANCE_RIPPLE_DAMPED, cable.LOW_DAMPING_FACTOR_WARN])):
            self.assertEqual(cable.analyze(name)['flags'], [*want, last], name)

    def test_ceiling_preset_is_between_the_thresholds(self):
        found = cable.analyze(CEILING)['electrical']
        self.assertTrue(0.25 < found['ripple_db'] < 0.5)
        self.assertGreaterEqual(found['df_eff'], 20)

    def test_ported_preset(self):
        given = cable.analyze(PORTED)['inputs']
        self.assertAlmostEqual(given['run_length_m'], 50 * 0.3048, places=9)
        self.assertGreaterEqual(given['sub_hpf_hz'], max(18, 0.75 * given['fb_hz']))

    def test_unsafe_presets_are_refused_for_their_own_reason(self):
        for name, field in ((BOOST, 'boost_cable_loss_makeup'), (SHORTED, 'speaker_z_min_ohm')):
            with self.assertRaisesRegex(cable.CableDampingError, field):
                cable.analyze(name)

    def test_preset_request_is_a_copy(self):
        cable.preset_request(SHORT)['awg'] = 22
        self.assertEqual(cable.preset_request(SHORT)['awg'], 12)


class YamlTests(unittest.TestCase):
    def test_presets_lint_without_violations_and_warnings(self):
        for name in SAFE:
            with self.subTest(name):
                fb = cable.preset_request(name).get('fb_hz')
                options = {'ported_sub_channels': [0], 'port_tuning_hz': fb} if fb else {}
                report = lint_dsp_config(parse_emitted_yaml(cable.emit_camilladsp_yaml(name)), speaker_mode='2.1',
                                         **options)
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_no_gain_is_positive(self):
        for name in SAFE:
            gains = all_gains(cable.emit_camilladsp_yaml(name))
            self.assertGreaterEqual(len(gains), 2)
            self.assertLessEqual(max(gains), 0)

    def test_limiter_is_last(self):
        for name in SAFE:
            config = parse_emitted_yaml(cable.emit_camilladsp_yaml(name))
            step = config['pipeline'][-1]
            self.assertEqual((step['channels'], step['names'][-1]), ([0], 'limiter'))
            self.assertEqual(set(step['names']), set(config['filters']))

    def test_high_pass_by_enclosure(self):
        sealed, vented = (parse_emitted_yaml(cable.emit_camilladsp_yaml(name))['filters']['subsonic_highpass']
                          for name in (SHORT, PORTED))
        self.assertEqual((sealed['type'], sealed['parameters']['type']), ('Biquad', 'Highpass'))
        self.assertEqual(vented, {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': 24, 'order': 4}})

    def test_devices_are_placeholders(self):
        devices = parse_emitted_yaml(cable.emit_camilladsp_yaml(PATIO))['devices']
        self.assertEqual([devices[side]['device'] for side in ('capture', 'playback')],
                         ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])

    def test_audit_finds_a_boost_and_a_missing_limiter(self):
        text = cable.emit_camilladsp_yaml(PATIO)
        self.assertEqual(cable.audit_yaml(text)[1], [])
        for old, new in (('"q": 0.7071, "gain": -', '"q": 0.7071, "gain": '), (', "limiter"]', ']')):
            self.assertIn(old, text)
            self.assertTrue(cable.audit_yaml(text.replace(old, new))[1])

    def test_audit_checks_the_ported_high_pass(self):
        text = cable.emit_camilladsp_yaml(PORTED)
        self.assertIn('"freq": 24.0', text)
        self.assertTrue(cable.audit_yaml(text.replace('"freq": 24.0', '"freq": 12.0'), 30)[1])

    def test_fails_closed(self):
        with mock.patch.object(cable, 'audit_yaml', return_value=({'verdict': 'fail'}, ['broken.'])):
            with self.assertRaises(cable.CableDampingError) as caught:
                cable.analyze(SHORT)
        self.assertEqual(caught.exception.code, 'lint_failed')

    def test_edges_of_the_inputs_lint_clean(self):
        for values in (four_ohm(run_length_m=200, awg=22, conductor_material='cca', resonance_freq_hz=500),
                       four_ohm(run_length_m=200, awg=22, resonance_freq_hz=1), ported(fb_hz=5.01),
                       ported(fb_hz=120), request(sub_hpf_hz=120)):
            self.assertEqual(cable.analyze(values)['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})


class CliTests(unittest.TestCase):
    def test_json(self):
        code, out, err = cli('--preset', PATIO, '--json')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), cable.analyze(PATIO))

    def test_emit_yaml(self):
        for name in SAFE:
            self.assertEqual(cli('--preset', name, '--emit-yaml'), (0, cable.emit_camilladsp_yaml(name), ''))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(cable.PRESETS)))
        self.assertEqual(json.loads(run_main('--list-presets', '--json')[1])['presets'], cable.list_presets())

    def test_unsafe_presets(self):
        for name in (*UNSAFE, 'no_such_preset'):
            for more in ((), ('--emit-yaml',)):
                code, out, err = cli('--preset', name, *more)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '))
                self.assertNotIn('Traceback', err)

    def test_refusal_as_json(self):
        for name in UNSAFE:
            code, out, err = run_main('--preset', name, '--json')
            found = json.loads(out)
            self.assertEqual((code, found['ok'], found['error']['code']), (2, False, 'unsafe_request'))
            self.assertEqual(err, f"error: {found['error']['message']}\n")

    def test_direct_input(self):
        code, out, _ = run_main(*DIRECT, '--json')
        self.assertEqual((code, json.loads(out)), (0, cable.analyze(request())))

    def test_every_input_has_an_option(self):
        code, out, err = run_main(
            *DIRECT, '--conductor-material', 'cca', '--ambient-temp-c', '-5', '--amp-output-z-ohm', '0.1',
            '--amp-power-w', '50', '--limiter-db', '-3', '--enclosure-type', 'ported', '--fb-hz', '32',
            '--sub-hpf-hz', '25', '--json')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out)['inputs'], cable.parse_request(request(
            conductor_material='cca', ambient_temp_c=-5, amp_output_z_ohm=0.1, amp_power_w=50, limiter_db=-3,
            enclosure_type='ported', fb_hz=32, sub_hpf_hz=25)))

    def test_options_replace_values_of_a_preset(self):
        out = json.loads(run_main('--preset', PATIO, '--awg', '10', '--conductor-material', 'copper', '--json')[1])
        self.assertEqual((out['name'], out['inputs']['awg'], out['inputs']['run_length_m']), ('custom', 10, 25))
        self.assertNotIn(cable.CCA_CONDUCTOR_PENALTY_WARN, out['flags'])

    def test_every_hard_refusal(self):
        for more in (('--boost-cable-loss-makeup',), ('--awg', '13'), ('--awg', '12.5'),
                     ('--conductor-material', 'silver'), ('--run-length-m', '0'), ('--run-length-m', '-3'),
                     ('--run-length-m', '201'), ('--run-length-m', 'nan'), ('--run-length-m', 'abc'),
                     ('--speaker-z-min-ohm', '1.4'), ('--speaker-z-min-ohm', '9'), ('--speaker-z-peak-ohm', '7'),
                     ('--amp-output-z-ohm', '-0.1'), ('--amp-output-z-ohm', '2.1'), ('--limiter-db', '0'),
                     ('--limiter-db', '-13'), ('--ambient-temp-c', '61'), ('--amp-power-w', '0'),
                     ('--resonance-freq-hz', '0'), ('--sub-hpf-hz', '17'), ('--enclosure-type', 'horn'),
                     ('--enclosure-type', 'ported'),
                     ('--enclosure-type', 'ported', '--fb-hz', '40', '--sub-hpf-hz', '29')):
            with self.subTest(more):
                code, out, err = run_main('--preset', SHORT, *more)
                self.assertEqual((code, out), (2, ''))
                self.assertIn('error: ', err)

    def test_nothing_given_and_two_formats(self):
        self.assertEqual(run_main()[0], 2)
        self.assertEqual(run_main('--preset', SHORT, '--json', '--emit-yaml')[0], 2)

    def test_deterministic(self):
        self.assertEqual(cli('--preset', PORTED, '--json'), cli('--preset', PORTED, '--json'))


class RepositoryTests(unittest.TestCase):
    def test_registered_as_a_synthetic_test(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('speaker_cable_damping_engine.py', tests)
        self.assertEqual(tests.count('speaker_cable_damping_engine.py'), 1)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(cable.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))


class GuideTests(unittest.TestCase):
    text = DOC.read_text(encoding='utf-8')

    def rows(self, name):
        table = re.search(rf'<!-- table {name} -->\n(.*?)\n\n', self.text, re.DOTALL)[1]
        return [[cell.strip() for cell in line.strip('|').split('|')] for line in table.splitlines()[2:]]

    def test_no_link_to_a_disabled_feature(self):
        self.assertNotIn('discussions', self.text.lower())

    def test_gauge_table(self):
        rows = self.rows('gauge')
        self.assertGreaterEqual(len(rows), 5)
        for run, *cells in rows:
            for cell, values in zip(cells, (four_ohm, request), strict=True):
                found = cable.analyze(values(run_length_m=float(run.split()[0])))['recommendation']
                want = f"{found['min_copper_awg']} AWG" if found['recommendation_meets_targets'] else 'shorter run'
                self.assertEqual(cell, want, run)

    def test_cca_table(self):
        rows = self.rows('cca')
        self.assertGreaterEqual(len(rows), 4)
        for name, *cells in rows:
            awg, _, kind = name.split()
            found = cable.analyze(four_ohm(run_length_m=10, awg=int(awg), conductor_material=kind.lower()))
            found = found['electrical']
            self.assertEqual(cells, [f"{found['df_eff']:.1f}", f"{found['ripple_db']:.2f} dB",
                                     f"{found['power_wasted_pct']:.1f} %"], name)

    def test_commands_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```', self.text, re.DOTALL)
        self.assertGreaterEqual(len(found), 6)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command.replace('\\\n', ' '))
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
