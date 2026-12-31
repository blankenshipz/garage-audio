"""The garage power circuit engine, its presets, command and guide. Synthetic, standard library only; plays nothing."""
import ast
import contextlib
import dataclasses
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import garage_power_circuit_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.garage_power_circuit_engine'
GUIDE = ROOT / 'docs' / 'garage-power-circuit-engine.md'
CLEAN, VAC, COMPRESSOR, EU = ('dedicated_20a_12awg_class_d_clean', 'shared_15a_14awg_shop_vac_trimmed',
                              'garage_20a_compressor_inrush_advisory', 'eu_230v_16a_workshop_clean')
DAISY, OVERFUSED, NO_GFCI = ('unsafe_daisy_chained_power_strips', 'unsafe_20a_breaker_on_14awg_wire',
                             'unsafe_missing_gfci_damp_garage')
BASE = {'breaker_amps': 20.0, 'wire_gauge_awg': 12, 'panel_run_m': 12.0, 'total_amp_rms_watts': 600.0,
        'topology': 'class_d', 'gfci_protected': True}
FLAGS = ('--breaker-amps', '20', '--wire-gauge-awg', '12', '--panel-run-m', '12', '--amp-watts', '600',
         '--topology', 'class_d')


def circuit(**changes):
    return engine.Circuit(**{**BASE, **changes})


def analyze(**changes):
    return engine.analyze_circuit(circuit(**changes))


def preset(name, **changes):
    return engine.analyze_circuit(engine.preset_circuit(name, **changes))


def codes(report):
    return {item.code for item in report.findings}


def run(*arguments):
    """(exit status, standard output, standard error) of the command, in this process."""
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        try:
            status = engine.main(list(arguments))
        except SystemExit as stop:
            status = stop.code
    return status, output.getvalue(), errors.getvalue()


def yaml_reader():
    """The strict YAML reader of the repository."""
    path = ROOT / 'examples' / 'dsp-linter' / 'lint_dsp_config.py'
    spec = importlib.util.spec_from_file_location('power_circuit_yaml', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Case(unittest.TestCase):
    def refused(self, code, **changes):
        with self.assertRaises(engine.UnsafeCircuitError) as caught:
            circuit(**changes)
        self.assertIn(code, caught.exception.codes)
        return caught.exception

    def invalid(self, field, *values):
        for value in values:
            with self.subTest(field=field, value=value):
                with self.assertRaises(engine.GaragePowerCircuitError) as caught:
                    circuit(**{field: value})
                self.assertNotIsInstance(caught.exception, engine.UnsafeCircuitError)
                self.assertIn(field, str(caught.exception))

    def check_config(self, config):
        """Clean for the linter, cut only, limiter last on both channels."""
        report = lint_dsp_config(config)
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        step, = config['pipeline']
        self.assertEqual(step['channels'], [0, 1])
        self.assertEqual(step['names'], list(config['filters']))
        kinds = [config['filters'][name]['type'] for name in step['names']]
        self.assertIn(kinds, (['Limiter'], ['Gain', 'Limiter']))
        self.assertTrue(-12.0 <= config['filters'][step['names'][-1]]['parameters']['clip_limit'] <= -0.1)
        if len(kinds) == 2:
            self.assertLess(config['filters'][step['names'][0]]['parameters']['gain'], 0)


class AudioDrawTests(unittest.TestCase):
    def check(self, topology, efficiency, factor, idle, watts=500.0, crest=12.0, volts=120.0):
        draw = engine.audio_draw(watts, topology, crest, volts)
        average = watts / 10 ** (crest / 10)
        self.assertAlmostEqual(draw.p_avg_w, average)
        self.assertAlmostEqual(draw.wall_cont_w, idle + average / efficiency)
        self.assertAlmostEqual(draw.wall_cont_va, (idle + average / efficiency) / factor)
        self.assertAlmostEqual(draw.i_audio_cont_a, (idle + average / efficiency) / factor / volts)
        self.assertAlmostEqual(draw.wall_peak_w, idle + watts / efficiency)
        self.assertAlmostEqual(draw.i_audio_peak_a, (idle + watts / efficiency) / factor / volts)

    def test_class_d(self):
        self.check('class_d', 0.85, 0.92, 25)

    def test_class_ab(self):
        self.check('class_ab', 0.55, 0.80, 60)

    def test_class_h(self):
        self.check('class_h', 0.72, 0.86, 40)

    def test_at_230_volts(self):
        self.check('class_h', 0.72, 0.86, 40, volts=230.0)

    def test_compressed_music(self):
        self.check('class_ab', 0.55, 0.80, 60, crest=6.0)

    def test_hand_calculated_class_d(self):
        draw = engine.audio_draw(850.0, 'class_d', 10.0)         # 85 W average: 125 W, 135.87 VA, 1.1322 A
        self.assertAlmostEqual(draw.wall_cont_w, 125.0)
        self.assertAlmostEqual(draw.i_audio_cont_a, 1.13225, places=5)
        self.assertAlmostEqual(draw.wall_peak_w, 1025.0)

    def test_default_crest_is_12_db_at_120_v(self):
        self.assertEqual(engine.audio_draw(500, 'class_d'), engine.audio_draw(500, 'class_d', 12.0, 120.0))

    def test_crest_zero_makes_average_and_peak_equal(self):
        draw = engine.audio_draw(500, 'class_ab', 0.0)
        self.assertAlmostEqual(draw.i_audio_cont_a, draw.i_audio_peak_a)

    def test_lower_crest_draws_more(self):
        self.assertGreater(engine.audio_draw(500, 'class_d', 6.0).i_audio_cont_a,
                           engine.audio_draw(500, 'class_d', 12.0).i_audio_cont_a)

    def test_topologies_in_order_of_draw(self):
        d, h, ab = (engine.audio_draw(500, name).i_audio_cont_a for name in ('class_d', 'class_h', 'class_ab'))
        self.assertTrue(d < h < ab)

    def test_current_scales_with_the_voltage(self):
        low, high = (engine.audio_draw(500, 'class_d', 12.0, volts) for volts in (120, 230))
        self.assertAlmostEqual(low.i_audio_cont_a / high.i_audio_cont_a, 230 / 120)
        self.assertEqual(low.wall_cont_w, high.wall_cont_w)

    def test_trim_lowers_audio_but_not_idle_power(self):
        full, cut = engine.audio_draw(500, 'class_ab'), engine.audio_draw(500, 'class_ab', trim_db=-10.0)
        self.assertAlmostEqual((full.wall_cont_w - 60) / 10, cut.wall_cont_w - 60)
        self.assertAlmostEqual((full.wall_peak_w - 60) / 10, cut.wall_peak_w - 60)

    def test_positive_trim_is_refused(self):
        with self.assertRaises(engine.GaragePowerCircuitError):
            engine.audio_draw(500, 'class_ab', trim_db=0.1)

    def test_topology_table(self):
        self.assertEqual({name: tuple(values.values()) for name, values in engine.TOPOLOGIES.items()},
                         {'class_d': (0.85, 0.92, 25.0), 'class_ab': (0.55, 0.80, 60.0), 'class_h': (0.72, 0.86, 40.0)})


class BudgetTests(Case):
    def test_continuous_limits(self):
        for amps, volts, limit in ((15, 120, 12.0), (20, 120, 16.0), (16, 230, 12.8)):
            with self.subTest(amps):
                self.assertAlmostEqual(analyze(breaker_amps=amps, v_nom=volts).budget.continuous_limit_a, limit)

    def test_sums(self):
        report = analyze(shop_continuous_amps=5.0, shop_motor_inrush_amps=10.0)
        budget, draw = report.budget, report.draw
        self.assertAlmostEqual(budget.i_total_cont_a, 5 + draw.i_audio_cont_a)
        self.assertAlmostEqual(budget.utilization_pct, 100 * budget.i_total_cont_a / 16)
        self.assertAlmostEqual(budget.headroom_a, 16 - budget.i_total_cont_a)
        self.assertAlmostEqual(budget.i_motor_start_a, 15 + draw.i_audio_cont_a)
        self.assertAlmostEqual(budget.i_music_peak_a, 5 + draw.i_audio_peak_a)
        self.assertAlmostEqual(budget.i_transient_a, 15 + draw.i_audio_peak_a)

    def test_safe(self):
        report = analyze()
        self.assertEqual((report.risk, report.findings), (engine.SAFE, ()))
        self.assertFalse(report.dedicated_circuit_recommended)

    def shop_for(self, utilization):
        """Shop amps for a share of the 16 A limit."""
        return 16 * utilization / 100 - analyze().draw.i_audio_cont_a

    def test_marginal_from_80_percent_of_the_limit(self):
        for utilization, near in ((79.9, False), (80.0, True), (80.1, True), (100.0, True)):
            with self.subTest(utilization):
                report = analyze(shop_continuous_amps=self.shop_for(utilization), panel_run_m=0.5)
                self.assertEqual('CONTINUOUS_NEAR_LIMIT' in codes(report), near)
                self.assertNotEqual(report.risk, engine.TRIP)

    def test_trip_risk_above_the_limit(self):
        report = analyze(shop_continuous_amps=self.shop_for(100.1))
        self.assertEqual(report.risk, engine.TRIP)
        self.assertIn('CONTINUOUS_OVER_NEC_80', codes(report))
        self.assertLess(report.budget.headroom_a, 0)

    def test_small_motor_is_marginal(self):
        report = analyze(shop_motor_inrush_amps=5.0)
        self.assertEqual((report.risk, codes(report)), (engine.MARGINAL, {'MOTOR_INRUSH_SHARED'}))

    def test_motor_start_over_the_breaker(self):
        report = analyze(shop_motor_inrush_amps=20.0)
        self.assertEqual(report.risk, engine.TRIP)
        self.assertIn('MOTOR_START_OVER_BREAKER', codes(report))

    def test_music_peaks_alone_are_only_marginal(self):
        report = analyze(total_amp_rms_watts=2500.0, panel_run_m=1.0)
        self.assertEqual((report.risk, codes(report)), (engine.MARGINAL, {'MUSIC_PEAK_OVER_BREAKER'}))

    def test_risk_never_falls_with_more_shop_load(self):
        ranks = [engine.RISKS.index(analyze(shop_continuous_amps=float(amps)).risk) for amps in range(0, 25)]
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual({*ranks}, {0, 1, 2})

    def test_recommendation_without_shop_loads_does_not_blame_them(self):
        report = analyze(total_amp_rms_watts=2500.0)
        self.assertNotIn('shop loads', ' '.join(report.recommendations))


class SagTests(Case):
    def test_wire_table(self):
        self.assertEqual({awg: tuple(wire.values()) for awg, wire in engine.WIRES.items()},
                         {14: (8.29, 15.0), 12: (5.21, 20.0), 10: (3.28, 30.0), 8: (2.06, 40.0)})

    def test_round_trip_resistance(self):
        for awg, ohm in ((14, 0.1658), (12, 0.1042), (10, 0.0656), (8, 0.0412)):
            with self.subTest(awg):
                self.assertAlmostEqual(circuit(breaker_amps=15.0, wire_gauge_awg=awg, panel_run_m=10.0).r_line_ohm, ohm)

    def test_sustained_and_worst(self):
        report = analyze(shop_continuous_amps=6.0, shop_motor_inrush_amps=9.0)
        sag, budget = report.sag, report.budget
        for amps, drop, volts, percent, loss in (
                (budget.i_total_cont_a, sag.v_drop, sag.v_sag, sag.sag_pct, sag.sag_headroom_loss_db),
                (budget.i_transient_a, sag.worst_v_drop, sag.worst_v_sag, sag.worst_sag_pct,
                 sag.worst_sag_headroom_loss_db)):
            self.assertAlmostEqual(drop, amps * 2 * 12 * 5.21 / 1000)
            self.assertAlmostEqual(volts, 120 - drop)
            self.assertAlmostEqual(percent, 100 * drop / 120)
            self.assertAlmostEqual(loss, 20 * math.log10(volts / 120))

    def test_loss_is_never_positive(self):
        for name in engine.SAFE_PRESETS:
            sag = preset(name).sag
            self.assertLess(sag.sag_headroom_loss_db, 0)
            self.assertLessEqual(sag.worst_sag_headroom_loss_db, sag.sag_headroom_loss_db)

    def test_longer_run_sags_more(self):
        losses = [analyze(panel_run_m=float(length)).sag.sag_headroom_loss_db for length in (5, 20, 80)]
        self.assertEqual(losses, sorted(losses, reverse=True))

    def test_thicker_wire_sags_less(self):
        sags = [analyze(breaker_amps=15.0, wire_gauge_awg=awg).sag.worst_sag_pct for awg in (14, 12, 10, 8)]
        self.assertEqual(sags, sorted(sags, reverse=True))

    def test_extension_cord_carries_only_the_audio_current(self):
        plain, cord = analyze(shop_continuous_amps=6.0), analyze(
            shop_continuous_amps=6.0, extension_cord_awg=14, extension_cord_m=10.0)
        self.assertAlmostEqual(cord.sag.r_cord_ohm, 0.1658)
        self.assertAlmostEqual(cord.sag.v_drop - plain.sag.v_drop, 0.1658 * plain.draw.i_audio_cont_a)

    def test_extension_cord_default_length(self):
        self.assertEqual(circuit(extension_cord_awg=12).extension_cord_m, 7.5)

    def test_sag_advisory_threshold(self):
        # 3 % of 120 V are 3.6 V.
        length = 3.6 / analyze().budget.i_transient_a / (2 * 5.21) * 1000
        self.assertNotIn('TRANSIENT_VOLTAGE_SAG', codes(analyze(panel_run_m=length * 0.999)))
        self.assertIn('TRANSIENT_VOLTAGE_SAG', codes(analyze(panel_run_m=length * 1.001)))

    def test_impossible_sag_is_refused(self):
        with self.assertRaises(engine.GaragePowerCircuitError) as caught:
            analyze(panel_run_m=150.0, shop_motor_inrush_amps=200.0)
        self.assertEqual(caught.exception.code, 'impossible_sag')


class TrimTests(Case):
    def test_no_trim_below_both_limits(self):
        trim = analyze().trim
        self.assertEqual((trim.trim_required, trim.gain_db, trim.limiter_dbfs, trim.trim_sufficient),
                         (False, 0.0, -1.0, True))

    def test_trim_for_utilization_meets_it_closely(self):
        trim = preset(VAC).trim
        self.assertTrue(trim.trim_required and trim.trim_sufficient)
        self.assertLessEqual(trim.utilization_pct, 80.0)
        self.assertGreater(trim.utilization_pct, 79.0)

    def test_trim_for_sag_alone(self):
        report = analyze(total_amp_rms_watts=1500.0, panel_run_m=40.0)
        self.assertLess(report.budget.utilization_pct, 80)
        self.assertGreater(report.sag.worst_sag_pct, 5)
        self.assertLess(report.trim.gain_db, 0)
        self.assertTrue(report.trim.trim_sufficient)
        self.assertLessEqual(report.trim.worst_sag_pct, 5.0)
        self.assertGreater(report.trim.worst_sag_pct, 4.8)

    def test_trim_for_sag_through_an_extension_cord(self):
        report = analyze(total_amp_rms_watts=1500.0, extension_cord_awg=14, extension_cord_m=30.0)
        self.assertLess(report.trim.gain_db, 0)
        self.assertLessEqual(report.trim.worst_sag_pct, 5.0)

    def test_sag_threshold(self):
        length = 6.0 / analyze().budget.i_transient_a / (2 * 5.21) * 1000
        self.assertFalse(analyze(panel_run_m=length * 0.999).trim.trim_required)
        self.assertTrue(analyze(panel_run_m=length * 1.001).trim.trim_required)

    def test_trim_covers_the_loss_of_the_rail(self):
        for length in (90.0, 110.0, 140.0):
            report = analyze(panel_run_m=length)
            self.assertTrue(report.trim.trim_required)
            self.assertLessEqual(report.trim.gain_db, report.sag.worst_sag_headroom_loss_db)

    def test_shop_loads_beyond_the_limit_cannot_be_trimmed_away(self):
        report = analyze(shop_continuous_amps=18.0)
        self.assertEqual((report.trim.gain_db, report.trim.limiter_dbfs), (-12.0, -12.0))
        self.assertFalse(report.trim.trim_sufficient)
        self.assertIn('TRIM_CANNOT_FIX', codes(report))

    def test_limiter_follows_the_trim(self):
        trim = preset(VAC).trim
        self.assertEqual(trim.limiter_dbfs, trim.gain_db)

    def test_lower_limiter_is_kept(self):
        self.assertEqual(preset(VAC, limiter_dbfs=-6.0).trim.limiter_dbfs, -6.0)

    def test_limiter_is_rounded_down(self):
        self.assertEqual(analyze(limiter_dbfs=-1.01).trim.limiter_dbfs, -1.1)

    def test_highest_limiter(self):
        self.assertEqual(analyze(limiter_dbfs=-0.1).trim.limiter_dbfs, -0.1)

    def test_requested_cut_is_kept(self):
        trim = analyze(requested_boost_db=-3.0).trim
        self.assertEqual((trim.trim_required, trim.gain_db), (False, -3.0))
        self.assertEqual(preset(VAC, requested_boost_db=-1.0).trim.gain_db, -3.9)

    def test_sweep_is_cut_only_and_lints(self):
        for topology in engine.TOPOLOGIES:
            for watts in (100.0, 1000.0, 4000.0):
                for shop in (0.0, 9.0, 15.0):
                    for inrush in (0.0, 40.0):
                        with self.subTest(topology=topology, watts=watts, shop=shop, inrush=inrush):
                            report = analyze(topology=topology, total_amp_rms_watts=watts, shop_continuous_amps=shop,
                                             shop_motor_inrush_amps=inrush)
                            self.assertTrue(-12.0 <= report.trim.gain_db <= 0.0)
                            self.assertTrue(-12.0 <= report.trim.limiter_dbfs <= -0.1)
                            self.assertLessEqual(report.trim.utilization_pct, report.budget.utilization_pct)
                            self.check_config(report.config())


class RefusalTests(Case):
    def test_daisy_chain(self):
        self.refused('daisy_chained_strips', daisy_chained_strips=True)

    def test_thin_extension_cords(self):
        for awg in (15, 16, 18):
            with self.subTest(awg):
                self.refused('undersized_extension_cord', extension_cord_awg=awg)

    def test_thick_extension_cords_are_accepted(self):
        for awg in (14, 12, 10, 8):
            self.assertEqual(circuit(extension_cord_awg=awg).extension_cord_awg, awg)

    def test_missing_gfci(self):
        self.refused('missing_gfci', gfci_protected=False)

    def test_gfci_has_to_be_stated(self):
        values = {key: value for key, value in BASE.items() if key != 'gfci_protected'}
        with self.assertRaises(engine.UnsafeCircuitError):
            engine.Circuit(**values)

    def test_gfci_not_required(self):
        self.assertFalse(circuit(require_gfci=False, gfci_protected=False).gfci_protected)

    def test_breaker_exceeds_wire(self):
        self.assertIn('fire', str(self.refused('breaker_exceeds_wire', wire_gauge_awg=14)))
        self.refused('breaker_exceeds_wire', wire_gauge_awg=14, breaker_amps=16.0, v_nom=230.0)

    def test_15a_breaker_on_14awg_is_accepted(self):
        self.assertEqual(circuit(wire_gauge_awg=14, breaker_amps=15.0).wire_gauge_awg, 14)

    def test_any_boost(self):
        for boost in (0.001, 3.0, 60.0):
            self.refused('positive_boost', requested_boost_db=boost)

    def test_limiter_bypass(self):
        self.refused('limiter_bypass', bypass_limiter=True)

    def test_every_reason_is_listed(self):
        error = self.refused('daisy_chained_strips', daisy_chained_strips=True, gfci_protected=False, wire_gauge_awg=14,
                             bypass_limiter=True)
        self.assertEqual(error.codes, ('daisy_chained_strips', 'missing_gfci', 'breaker_exceeds_wire', 'limiter_bypass'))
        self.assertEqual(error.code, error.codes[0])

    def test_replace_checks_again(self):
        with self.assertRaises(engine.UnsafeCircuitError):
            dataclasses.replace(circuit(), daisy_chained_strips=True)


class InvalidInputTests(Case):
    NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, None, '5', [5], 10 ** 400)

    def test_numbers(self):
        for field in ('panel_run_m', 'total_amp_rms_watts', 'crest_factor_db', 'shop_continuous_amps',
                      'shop_motor_inrush_amps', 'limiter_dbfs', 'requested_boost_db'):
            self.invalid(field, *self.NOT_NUMBERS)

    def test_ranges(self):
        for field, *values in (('panel_run_m', 0, -1, 151), ('total_amp_rms_watts', 0, -5, 20001),
                               ('crest_factor_db', -1, 31), ('shop_continuous_amps', -0.1, 101),
                               ('shop_motor_inrush_amps', -0.1, 201), ('requested_boost_db', -13)):
            self.invalid(field, *values)

    def test_limiter_range(self):
        self.invalid('limiter_dbfs', 0.0, -0.05, -12.1)

    def test_breaker(self):
        self.invalid('breaker_amps', 30, 16, 0, *self.NOT_NUMBERS)

    def test_breaker_has_to_fit_the_voltage(self):
        with self.assertRaises(engine.GaragePowerCircuitError):
            circuit(v_nom=230.0, breaker_amps=20.0)

    def test_voltage(self):
        self.invalid('v_nom', 0, 110, 240, *self.NOT_NUMBERS)

    def test_wire(self):
        self.invalid('wire_gauge_awg', 13, 16, 0, 12.5, *self.NOT_NUMBERS)

    def test_topology(self):
        self.invalid('topology', 'class_a', '', None, 1, ['class_d'])

    def test_flags(self):
        for field in ('require_gfci', 'gfci_protected', 'daisy_chained_strips', 'bypass_limiter'):
            self.invalid(field, 1, 0, 'yes', None)

    def test_extension_cord(self):
        self.invalid('extension_cord_awg', 13, 0, -14, 41, 14.0, True, '14')
        self.invalid('extension_cord_m', 5.0)
        for length in (0, 51, math.nan):
            with self.assertRaises(engine.GaragePowerCircuitError):
                circuit(extension_cord_awg=12, extension_cord_m=length)

    def test_name(self):
        self.invalid('name', '', 'x' * 81, 'a\nb', None)

    def test_unknown_preset(self):
        for name in ('nope', None, ['x']):
            with self.assertRaises(engine.GaragePowerCircuitError):
                engine.preset_circuit(name)


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(engine.SAFE_PRESETS, (CLEAN, VAC, COMPRESSOR, EU))
        self.assertEqual(engine.UNSAFE_PRESETS, (DAISY, OVERFUSED, NO_GFCI))

    def test_clean(self):
        report = preset(CLEAN)
        self.assertEqual((report.risk, report.findings, report.trim.gain_db), (engine.SAFE, (), 0.0))
        self.assertLess(report.budget.utilization_pct, 5)
        self.assertEqual((report.circuit.breaker_amps, report.circuit.wire_gauge_awg, report.circuit.panel_run_m,
                          report.circuit.total_amp_rms_watts), (20, 12, 12, 600))

    def test_clean_has_only_the_limiter(self):
        filters = preset(CLEAN).config()['filters']
        self.assertEqual([item['type'] for item in filters.values()], ['Limiter'])
        self.assertEqual(filters['power_safety_limiter']['parameters']['clip_limit'], -1.0)

    def test_shop_vac(self):
        report = preset(VAC)
        self.assertEqual(report.risk, engine.MARGINAL)
        self.assertTrue(report.dedicated_circuit_recommended)
        self.assertEqual((report.trim.gain_db, report.trim.limiter_dbfs), (-3.9, -3.9))
        self.assertAlmostEqual(report.budget.utilization_pct, 91.7, places=1)
        self.assertLessEqual({'CONTINUOUS_NEAR_LIMIT', 'TRANSIENT_VOLTAGE_SAG'}, codes(report))
        self.assertIn('dedicated circuit', ' '.join(report.recommendations))

    def test_shop_vac_with_dynamic_music_needs_no_trim(self):
        self.assertFalse(preset(VAC, crest_factor_db=12.0).trim.trim_required)

    def test_compressor(self):
        report = preset(COMPRESSOR)
        self.assertEqual((report.risk, codes(report)),
                         (engine.TRIP, {'MOTOR_START_OVER_BREAKER', 'TRANSIENT_VOLTAGE_SAG'}))
        text = ' '.join(report.recommendations)
        self.assertIn('dedicated circuit', text)
        self.assertIn('staggered startup', text)

    def test_europe(self):
        report = preset(EU)
        self.assertEqual((report.risk, report.trim.gain_db, report.circuit.v_nom), (engine.SAFE, 0.0, 230.0))
        self.assertLess(report.budget.i_total_cont_a, 1)

    def test_configs_lint_clean(self):
        for name in engine.SAFE_PRESETS:
            with self.subTest(name):
                self.check_config(preset(name).config())

    def test_unsafe_presets_raise_only_their_own_reason(self):
        for name, code in ((DAISY, 'daisy_chained_strips'), (OVERFUSED, 'breaker_exceeds_wire'),
                           (NO_GFCI, 'missing_gfci')):
            with self.subTest(name), self.assertRaises(engine.UnsafeCircuitError) as caught:
                engine.preset_circuit(name)
            self.assertEqual(caught.exception.codes, (code,))

    def test_list_is_a_copy(self):
        engine.list_presets()[CLEAN]['values']['breaker_amps'] = 99
        self.assertEqual(engine.PRESETS[CLEAN]['values']['breaker_amps'], 20.0)

    def test_modified_preset_is_marked(self):
        self.assertEqual(engine.preset_circuit(CLEAN).name, CLEAN)
        self.assertEqual(engine.preset_circuit(CLEAN, panel_run_m=5.0).name, CLEAN + ' (modified)')


class StartupTests(Case):
    def stages(self, **changes):
        return [step['stage'] for step in engine.startup_sequence(circuit(**changes))]

    def test_dsp_first_and_amplifiers_last(self):
        self.assertEqual(self.stages(), ['dac_dsp', 'verify_limiter', 'power_amps', 'raise_level'])

    def test_shop_loads_before_the_amplifiers(self):
        for changes in ({'shop_continuous_amps': 1.0}, {'shop_motor_inrush_amps': 1.0}):
            self.assertEqual(self.stages(**changes),
                             ['dac_dsp', 'verify_limiter', 'shop_loads', 'power_amps', 'raise_level'])

    def test_steps_are_numbered(self):
        self.assertEqual([step['step'] for step in engine.startup_sequence(circuit())], [1, 2, 3, 4])

    def test_amplifiers_are_staggered(self):
        step = next(item for item in engine.startup_sequence(circuit()) if item['stage'] == 'power_amps')
        self.assertIn('one at a time', step['action'])
        self.assertGreater(step['wait_s'], 0)

    def test_motor_rule_is_always_there(self):
        self.assertIn('while the amplifiers are at full level', preset(CLEAN).to_dict()['standing_rules'][0])


class ConfigTests(Case):
    def test_yaml_is_the_configuration(self):
        reader = yaml_reader()
        for name in engine.SAFE_PRESETS:
            with self.subTest(name):
                config, _ = reader.parse_config(engine.emit_camilladsp_yaml(engine.preset_circuit(name)), '.yml')
                self.assertEqual(config, preset(name).config())
                self.check_config(config)

    def test_bounds(self):
        self.check_config(engine.camilladsp_config(0.0, -0.1))
        self.check_config(engine.camilladsp_config(-12.0, -12.0))
        for gain, limiter in ((0.1, -1.0), (-12.1, -1.0), (math.nan, -1.0), (0.0, 0.0), (0.0, -12.1), (0.0, None)):
            with self.subTest(gain=gain, limiter=limiter), self.assertRaises(engine.GaragePowerCircuitError):
                engine.camilladsp_config(gain, limiter)

    def test_tiny_cut_is_not_lost(self):
        config = engine.camilladsp_config(-0.01, -1.0)
        self.assertEqual(config['filters']['power_sag_trim']['parameters']['gain'], -0.1)


class CommandTests(Case):
    def test_safe_presets(self):
        for name in engine.SAFE_PRESETS:
            with self.subTest(name):
                status, output, errors = run('--preset', name)
                self.assertEqual((status, errors), (0, ''))
                self.assertIn(preset(name).risk, output)

    def test_unsafe_presets(self):
        for name in engine.UNSAFE_PRESETS:
            for extra in ((), ('--emit-yaml',)):
                with self.subTest(name=name, extra=extra):
                    status, output, errors = run('--preset', name, *extra)
                    self.assertEqual((status, output), (2, ''))
                    self.assertIn('refused', errors)

    def test_refused_flags(self):
        for flag, code in (('--allow-daisy-chain', 'daisy_chained_strips'), ('--bypass-gfci', 'gfci_bypass'),
                           ('--allow-breaker-overload', 'breaker_overload'), ('--bypass-limiter', 'limiter_bypass')):
            for others in ((), ('--preset', CLEAN), ('--all-presets',), ('--list-presets',)):
                with self.subTest(flag=flag, others=others):
                    status, output, errors = run(flag, *others, '--json')
                    self.assertEqual((status, json.loads(output)['codes']), (2, [code]))
                    self.assertIn(flag + ' is refused', errors)

    def test_process_exit_status(self):
        for arguments, expected in ((('--preset', CLEAN), 0), (('--preset', DAISY), 2),
                                    (('--preset', CLEAN, '--bypass-limiter'), 2)):
            with self.subTest(arguments):
                done = subprocess.run([sys.executable, '-B', '-m', MODULE, *arguments], cwd=ROOT, capture_output=True,
                                      timeout=60)
                self.assertEqual(done.returncode, expected)

    def test_explicit_circuit(self):
        status, output, _ = run(*FLAGS, '--gfci-protected', '--json')
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output), analyze().to_dict())

    def test_every_option(self):
        status, output, _ = run(
            '--breaker-amps', '16', '--voltage', '230', '--wire-gauge-awg', '10', '--panel-run-m', '20', '--amp-watts',
            '900', '--topology', 'class_h', '--crest-factor-db', '8', '--shop-continuous-amps', '2',
            '--shop-motor-inrush-amps', '3', '--extension-cord-awg', '12', '--extension-cord-m', '5', '--boost-db', '-2',
            '--limiter-dbfs', '-3', '--no-require-gfci', '--no-gfci-protected', '--json')
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output)['inputs'], {
            'breaker_amps': 16.0, 'v_nom': 230.0, 'wire_gauge_awg': 10, 'panel_run_m': 20.0,
            'total_amp_rms_watts': 900.0, 'topology': 'class_h', 'crest_factor_db': 8.0, 'shop_continuous_amps': 2.0,
            'shop_motor_inrush_amps': 3.0, 'extension_cord_awg': 12, 'extension_cord_m': 5.0,
            'requested_boost_db': -2.0, 'limiter_dbfs': -3.0, 'require_gfci': False, 'gfci_protected': False,
            'daisy_chained_strips': False, 'bypass_limiter': False, 'name': 'custom'})

    def test_unsafe_options(self):
        for extra in ((), ('--gfci-protected', '--daisy-chain'), ('--gfci-protected', '--extension-cord-awg', '16'),
                      ('--gfci-protected', '--boost-db', '1'), ('--gfci-protected', '--wire-gauge-awg', '14')):
            with self.subTest(extra):
                status, output, errors = run(*FLAGS, *extra)
                self.assertEqual((status, output), (2, ''))
                self.assertTrue(errors.startswith('refused: '))

    def test_invalid_options(self):
        for arguments in (('--preset', 'nope'), ('--amp-watts', 'nan'), (*FLAGS, '--amp-watts', 'inf'),
                          (*FLAGS, '--amp-watts', 'x'), ('--unknown',), ('--json', '--emit-yaml'),
                          ('--list-presets', '--all-presets'), ('--all-presets', '--emit-yaml'),
                          ('--all-presets', '--amp-watts', '5')):
            with self.subTest(arguments):
                status, output, errors = run(*arguments)
                self.assertEqual((status, output), (2, ''))
                self.assertEqual(errors.count('\n'), 1)

    def test_missing_options_are_named(self):
        status, _, errors = run('--amp-watts', '500', '--topology', 'class_d')
        self.assertEqual(status, 2)
        self.assertIn('--breaker-amps, --wire-gauge-awg, --panel-run-m', errors)
        self.assertNotIn('--topology', errors)

    def test_preset_with_other_values(self):
        status, output, _ = run('--preset', VAC, '--crest-factor-db', '12', '--json')
        self.assertEqual((status, json.loads(output)['trim']['trim_required']), (0, False))

    def test_preset_cannot_be_made_unsafe(self):
        self.assertEqual(run('--preset', CLEAN, '--no-gfci-protected')[0], 2)

    def test_list_presets(self):
        status, output, _ = run('--list-presets')
        self.assertEqual(status, 0)
        for name in engine.PRESETS:
            self.assertIn(name, output)
        self.assertEqual(json.loads(run('--list-presets', '--json')[1]), engine.list_presets())

    def test_all_presets(self):
        status, output, errors = run('--all-presets')
        self.assertEqual((status, errors), (0, ''))
        self.assertEqual(output.count('REFUSED'), 3)

    def test_all_presets_json(self):
        reports = json.loads(run('--all-presets', '--json')[1])['reports']
        self.assertEqual({item['name']: item['ok'] for item in reports},
                         {name: name in engine.SAFE_PRESETS for name in engine.PRESETS})

    def test_emit_yaml(self):
        status, output, _ = run('--preset', VAC, '--emit-yaml')
        self.assertEqual((status, output), (0, engine.emit_camilladsp_yaml(engine.preset_circuit(VAC))))
        self.assertTrue(output.rstrip().endswith('names: [power_sag_trim, power_safety_limiter]'))

    def test_help(self):
        status, output, _ = run('--help')
        self.assertEqual(status, 0)
        self.assertIn('--allow-breaker-overload', output)


class OutputTests(Case):
    def test_json_round_trip(self):
        for name in engine.SAFE_PRESETS:
            report = preset(name).to_dict()
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_nothing_is_applied(self):
        report = preset(VAC).to_dict()
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertIn('licensed electrician', report['safety_note'])

    def test_config_in_json_lints(self):
        for name in engine.SAFE_PRESETS:
            self.check_config(json.loads(run('--preset', name, '--json')[1])['camilladsp_config'])

    def test_refusal_json(self):
        status, output, _ = run('--preset', OVERFUSED, '--json')
        payload = json.loads(output)
        self.assertEqual((status, payload['ok'], payload['unsafe'], payload['code']),
                         (2, False, True, 'breaker_exceeds_wire'))

    def test_no_negative_zero(self):
        self.assertNotRegex(run('--all-presets', '--json')[1], r'-0\.0\b')

    def test_deterministic(self):
        for arguments in (('--all-presets',), ('--all-presets', '--json'), ('--preset', VAC, '--emit-yaml')):
            self.assertEqual(run(*arguments), run(*arguments))

    def test_deterministic_between_processes(self):
        # -R makes the order of sets differ between processes.
        command = [sys.executable, '-B', '-R', '-m', MODULE, '--all-presets', '--json']
        first, second = (subprocess.run(command, cwd=ROOT, capture_output=True, check=True, timeout=60).stdout
                         for _ in range(2))
        self.assertEqual(first, second)
        self.assertEqual(first.decode().replace('\r\n', '\n'), run('--all-presets', '--json')[1])


class RepositoryTests(unittest.TestCase):
    @staticmethod
    def registered():
        text = (ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8')
        for node in ast.parse(text).body:
            if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS':
                return ast.literal_eval(node.value)
        raise AssertionError('no TESTS tuple')

    def test_registered(self):
        TESTS = self.registered()
        self.assertIn('garage_power_circuit_engine.py', TESTS)
        self.assertEqual(TESTS.count('garage_power_circuit_engine.py'), 1)

    def test_neighbours_are_untouched(self):
        TESTS = self.registered()
        start = TESTS.index('group_delay_advisor.py')
        self.assertEqual(TESTS[start:start + 3], ('group_delay_advisor.py', 'thermal_compression_advisor.py',
                                                  'port_velocity_advisor.py'))

    def test_only_the_standard_library(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for item in node.names:
                    self.assertIn(item.name.partition('.')[0], sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom):
                self.assertTrue(node.level == 1 or node.module.partition('.')[0] in sys.stdlib_module_names)

    def test_no_host_values(self):
        pattern = runpy.run_path(str(ROOT / 'scripts' / 'check-no-host-values.py'))['PATTERN']
        for path in (Path(engine.__file__), GUIDE, Path(__file__)):
            text = path.read_text(encoding='utf-8')
            self.assertIsNone(pattern.search(text), path.name)
            self.assertNotRegex(text, r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])')


class GuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text(encoding='utf-8')

    def test_examples_are_real_output(self):
        examples = re.findall(rf'```sh\npython3 -m {re.escape(MODULE)} ([^\n]*)\n```\n\n```(?:text|yaml)\n(.*?)\n```',
                              self.text, re.S)
        self.assertEqual(len(examples), 6)
        for command, expected in examples:
            with self.subTest(command):
                _, output, errors = run(*shlex.split(command))
                self.assertEqual((output + errors).rstrip('\n'), expected)

    def test_names_everything(self):
        for name in (*engine.PRESETS, *engine.RISKS, *engine.TOPOLOGIES):
            self.assertIn(f'`{name}`', self.text)
        for flag in re.findall(r'--[a-z][a-z-]+', run('--help')[1]):
            if flag != '--help':
                self.assertIn(flag, self.text)

    def test_names_every_code(self):
        source = Path(engine.__file__).read_text(encoding='utf-8')
        found = re.findall(r"Finding\('(\w+)'", source) + re.findall(r"yield \('(\w+)'", source)
        self.assertEqual(len(found), 13)
        for code in (*found, *(reason[0] for reason in engine._REFUSED_FLAGS.values())):
            self.assertIn(f'`{code}`', self.text)

    def test_diagram_and_disclaimer(self):
        self.assertIn('```mermaid', self.text)
        self.assertIn('licensed electrician', self.text)

    def test_python_example_runs(self):
        code = re.search(r'```python\n(.*?)```', self.text, re.S)[1]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exec(compile(code, 'guide', 'exec'), {})
        self.assertTrue(output.getvalue().startswith('MARGINAL_DEDICATED_RECOMMENDED -3.9 -3.9\n'))


if __name__ == '__main__':
    unittest.main()
