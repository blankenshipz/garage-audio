"""Tests of garage_audio.speaker_impedance_amp_damping_engine. Synthetic: no device, no network, no audio."""
import cmath
import contextlib
import copy
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import dsp_linter  # noqa: E402
from garage_audio import speaker_impedance_amp_damping_engine as engine  # noqa: E402

_SPEC = importlib.util.spec_from_file_location('sia_yaml_reader', ROOT / 'examples/dsp-linter/lint_dsp_config.py')
YAML = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(YAML)

MODULE = 'garage_audio.speaker_impedance_amp_damping_engine'
DOC = ROOT / 'docs/speaker-impedance-amp-damping-engine.md'
ENVIRONMENT = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1', 'COLUMNS': '100'}
SAFE = ('two_car_14awg_8ohm_bookshelf', 'long_rafter_18awg_cca_warning', 'reactive_4ohm_tower_epdr',
        'patio_parallel_pair_safe_2ohm_amp')
UNSAFE = ('parallel_pair_on_8ohm_amp', 'unsafe_limiter')
CURVE = dict(nominal_ohm=8.0, z_min_ohm=6.0, z_min_freq_hz=200.0, z_peak_ohm=30.0, fs_or_fb_hz=50.0, max_phase_deg=45.0)


def call(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = engine.main(list(arguments))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def codes(report):
    return {item['code'] for item in report['findings']}


class Case(unittest.TestCase):
    def refused(self, code, function, *arguments, **values):
        with self.assertRaises(engine.SpeakerImpedanceError) as caught:
            function(*arguments, **values)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return caught.exception.message


class WireTests(Case):
    def test_copper_table_matches_the_wire_formula(self):
        for awg in engine.AWGS:
            diameter = 0.000127 * 92 ** ((36 - awg) / 39)
            self.assertAlmostEqual(engine.wire_ohm_per_m(awg) * math.pi * diameter ** 2 / 4 / 1.7241e-8, 1, delta=0.002)

    def test_round_trip_14awg(self):
        self.assertAlmostEqual(engine.cable_resistance(14, 15.24), 2 * 50 * 2.525 / 1000, places=9)

    def test_cca_ratio(self):
        for awg in engine.AWGS:
            self.assertAlmostEqual(engine.wire_ohm_per_m(awg, 'cca') / engine.wire_ohm_per_m(awg), 1 / 0.63)

    def test_cca_is_like_copper_two_gauges_thinner(self):
        for awg in (10, 12, 14, 16, 18, 20):
            self.assertAlmostEqual(engine.wire_ohm_per_m(awg, 'cca') / engine.wire_ohm_per_m(awg + 2), 1, delta=0.01)

    def test_thinner_is_worse(self):
        values = [engine.cable_resistance(awg, 10.0) for awg in engine.AWGS]
        self.assertEqual(values, sorted(values))

    def test_resistance_and_inductance_scale_with_length(self):
        self.assertAlmostEqual(engine.cable_resistance(16, 30.0), 3 * engine.cable_resistance(16, 10.0))
        self.assertAlmostEqual(engine.cable_inductance(16, 30.0), 3 * engine.cable_inductance(16, 10.0))

    def test_zero_length(self):
        self.assertEqual((engine.cable_resistance(14, 0), engine.cable_inductance(14, 0)), (0, 0))

    def test_inductance_is_that_of_zip_cord(self):
        for awg in engine.AWGS:
            self.assertTrue(0.4e-6 < engine.cable_inductance(awg, 1.0) < 1.0e-6)

    def test_invalid_wire(self):
        for values in ((13, 1.0, 'copper'), (14.0, 1.0, 'copper'), (True, 1.0, 'copper'), (14, 1.0, 'silver'),
                       (14, -1.0, 'copper'), (14, math.nan, 'copper'), (14, 1.0, None)):
            self.refused('invalid_argument', engine.cable_resistance, *values)

    def test_feet_and_metres_agree(self):
        feet, metres = engine.analyze(length_ft=50.0), engine.analyze(length_m=15.24)
        self.assertEqual(feet['cable'], metres['cable'])


class DampingTests(Case):
    def test_amp_output_impedance(self):
        self.assertAlmostEqual(engine.amp_output_ohm(200), 0.04)

    def test_effective_damping_factor(self):
        self.assertAlmostEqual(engine.effective_damping_factor(8.0, 0.04, 0.16), 40.0)

    def test_no_cable_gives_the_rated_factor(self):
        self.assertAlmostEqual(engine.effective_damping_factor(8.0, engine.amp_output_ohm(150), 0.0), 150.0)

    def test_no_source_impedance_is_refused(self):
        self.refused('invalid_argument', engine.effective_damping_factor, 8.0, 0.0, 0.0)

    def test_report_uses_the_same_formula(self):
        report = engine.analyze(awg=16, length_m=10.0, damping_factor_rated=80.0)
        self.assertAlmostEqual(report['cable']['effective_damping_factor'],
                               8 / (0.1 + 2 * 10 * 4.016 / 304.8), places=4)

    def test_parallel_speakers_halve_it(self):
        one, two = (engine.analyze(speakers_in_parallel=count, amp_min_rated_ohm=2.0)['cable'] for count in (1, 2))
        self.assertAlmostEqual(one['effective_damping_factor'], 2 * two['effective_damping_factor'], places=3)

    def test_insertion_loss(self):
        decibels, percent = engine.insertion_loss(8.0, 0.8)
        self.assertAlmostEqual(decibels, 20 * math.log10(1.1))
        self.assertAlmostEqual(percent, 100 * (1 - 1 / 1.21))
        self.assertAlmostEqual(percent, 100 * (1 - 10 ** (-decibels / 10)))

    def test_no_cable_no_loss(self):
        self.assertEqual(engine.insertion_loss(8.0, 0.0), (0, 0))


class RippleTests(Case):
    def test_divider(self):
        self.assertAlmostEqual(engine.divider_db(8 + 0j, 8 + 0j), -20 * math.log10(2))
        self.assertAlmostEqual(engine.divider_db(3 + 4j, 1 - 1j), 20 * math.log10(5 / 5))

    def test_divider_refuses_zero(self):
        self.refused('invalid_argument', engine.divider_db, 0j, 1 + 0j)
        self.refused('invalid_argument', engine.divider_db, 1 + 0j, -1 + 0j)

    def test_two_point_ripple(self):
        result = engine.response_ripple([(50.0, 30 + 0j), (200.0, 6 + 0j)], 0.1, 0.5)
        self.assertAlmostEqual(result['ripple_db'], 20 * math.log10((30 / 30.6) / (6 / 6.6)))
        self.assertEqual((result['lowest_hz'], result['highest_hz']), (200.0, 50.0))

    def test_flat_load_has_no_ripple_without_inductance(self):
        self.assertAlmostEqual(engine.response_ripple([(20.0, 8 + 0j), (2e4, 8 + 0j)], 0.1, 0.5)['ripple_db'], 0)

    def test_inductance_counts(self):
        result = engine.response_ripple([(20.0, 8 + 0j), (2e4, 8 + 0j)], 0.0, 0.0, 20e-6)
        level = [-20 * math.log10(abs(8 + 2j * math.pi * freq * 20e-6) / 8) for freq in (20, 2e4)]
        self.assertAlmostEqual(result['ripple_db'], level[0] - level[1])

    def test_report_matches_an_independent_calculation(self):
        report = engine.analyze(awg=18, length_m=20.0, **CURVE)
        curve, cable = engine.ImpedanceCurve(**CURVE), report['cable']
        levels = []
        for freq in curve.frequencies:
            load = cmath.rect(curve.magnitude(freq), math.radians(curve.phase_deg(freq)))
            source = 0.08 + 2 * 20 * 6.385 / 304.8 + 2j * math.pi * freq * engine.cable_inductance(18, 20.0)
            levels.append(20 * math.log10(abs(load / (load + source))))
        self.assertAlmostEqual(cable['ripple_db'], max(levels) - min(levels), places=4)

    def test_longer_cable_more_ripple(self):
        values = [engine.analyze(length_m=length)['cable']['ripple_db'] for length in (0.0, 5.0, 20.0, 60.0)]
        self.assertEqual(values, sorted(set(values)))


class ImpedanceTests(Case):
    def setUp(self):
        self.curve = engine.ImpedanceCurve(**CURVE)

    def test_anchors(self):
        self.assertAlmostEqual(self.curve.magnitude(50.0), 30.0)
        self.assertAlmostEqual(self.curve.magnitude(200.0), 6.0)
        self.assertAlmostEqual(self.curve.magnitude(20000.0), 12.0)

    def test_stays_between_minimum_and_peak(self):
        values = [self.curve.magnitude(freq) for freq in self.curve.frequencies]
        self.assertAlmostEqual(min(values), 6.0)
        self.assertAlmostEqual(max(values), 30.0)

    def test_rises_toward_20_khz(self):
        values = [self.curve.magnitude(freq) for freq in self.curve.frequencies if freq >= 200]
        self.assertEqual(values, sorted(values))

    def test_smooth(self):
        values = [self.curve.magnitude(freq) for freq in self.curve.frequencies]
        self.assertLess(max(abs(math.log(b / a)) for a, b in zip(values, values[1:])), 0.1)

    def test_phase_is_bounded_and_reaches_the_bound(self):
        phases = [abs(self.curve.phase_deg(freq)) for freq in self.curve.frequencies]
        self.assertAlmostEqual(max(phases), 45.0)

    def test_phase_signs(self):
        self.assertGreater(self.curve.phase_deg(40.0), 0)
        self.assertLess(self.curve.phase_deg(70.0), 0)
        self.assertGreater(self.curve.phase_deg(5000.0), 0)
        self.assertEqual((self.curve.phase_deg(50.0), self.curve.phase_deg(200.0)), (0, 0))

    def test_complex_value(self):
        value = self.curve.impedance(70.0)
        self.assertAlmostEqual(abs(value), self.curve.magnitude(70.0))
        self.assertAlmostEqual(math.degrees(cmath.phase(value)), self.curve.phase_deg(70.0))

    def test_invalid_curves(self):
        for change in ({'z_peak_ohm': 6.0}, {'z_peak_ohm': 5.0}, {'z_min_freq_hz': 55.0}, {'max_phase_deg': 90.0},
                       {'z_min_ohm': 0.0}, {'fs_or_fb_hz': math.inf}, {'nominal_ohm': '8'}, {'nominal_ohm': True},
                       {'z_peak_ohm': 10 ** 400}):
            with self.subTest(change):
                self.refused('invalid_argument', engine.analyze, **{**CURVE, **change})

    def test_extreme_valid_curves(self):
        for change in ({'z_min_freq_hz': 20000.0}, {'fs_or_fb_hz': 20.0}, {'max_phase_deg': 0.0}, {'z_peak_ohm': 6.06},
                       {'max_phase_deg': 85.0}):
            with self.subTest(change):
                self.assertIn(engine.analyze(**{**CURVE, **change})['verdict'], ('pass', 'warn'))


class EpdrTests(Case):
    def test_resistive(self):
        self.assertEqual(engine.epdr(8.0, 0.0), 8.0)

    def test_known_angles(self):
        self.assertAlmostEqual(engine.epdr(8.0, 30.0), 8 * math.sqrt(3) / 3)
        self.assertAlmostEqual(engine.epdr(4.0, 45.0), 4 * (math.sqrt(2) - 1))

    def test_sign_does_not_matter(self):
        self.assertAlmostEqual(engine.epdr(6.0, -40.0), engine.epdr(6.0, 40.0))

    def test_falls_with_the_angle(self):
        values = [engine.epdr(8.0, angle) for angle in range(0, 91, 10)]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_invalid(self):
        for values in ((0.0, 10.0), (-4.0, 10.0), (8.0, 91.0), (8.0, math.nan)):
            self.refused('invalid_argument', engine.epdr, *values)

    def test_minimum_of_the_report(self):
        curve, amp = engine.ImpedanceCurve(**CURVE), engine.analyze(**CURVE)['amplifier']
        values = {freq: engine.epdr(curve.magnitude(freq), curve.phase_deg(freq)) for freq in curve.frequencies}
        self.assertAlmostEqual(amp['epdr_min_ohm'], min(values.values()), places=4)
        self.assertAlmostEqual(amp['epdr_min_hz'], min(values, key=values.get), places=4)

    def test_without_phase_it_is_the_impedance_minimum(self):
        amp = engine.analyze(**{**CURVE, 'max_phase_deg': 0.0})['amplifier']
        self.assertEqual((amp['epdr_min_ohm'], amp['epdr_min_hz']), (6.0, 200.0))

    def test_8_ohm_speaker_below_a_4_ohm_rating(self):
        report = engine.analyze(z_min_ohm=4.6, z_min_freq_hz=130.0, z_peak_ohm=20.0, max_phase_deg=60.0)
        self.assertGreater(report['amplifier']['z_eff_min_ohm'], 4.0)
        self.assertLess(report['amplifier']['epdr_min_ohm'], 4.0)
        self.assertIn('epdr_below_rating', codes(report))


class LoadTests(Case):
    def test_parallel_collapse(self):
        one = engine.analyze(amp_min_rated_ohm=2.0, **CURVE)['amplifier']
        for count in (2, 3):
            many = engine.analyze(amp_min_rated_ohm=2.0, speakers_in_parallel=count, **CURVE)['amplifier']
            for name in ('z_eff_min_ohm', 'z_eff_nominal_ohm', 'epdr_min_ohm'):
                self.assertAlmostEqual(many[name] * count, one[name], places=3)
            self.assertAlmostEqual(many['peak_current_a'], count * one['peak_current_a'], places=3)

    def test_below_2_ohm_is_always_refused(self):
        message = self.refused('unsafe_load', engine.analyze, speakers_in_parallel=4, amp_min_rated_ohm=0.5)
        self.assertIn('hard floor of 2 ohm', message)

    def test_exactly_2_ohm_is_allowed(self):
        engine.analyze(z_min_ohm=6.0, speakers_in_parallel=3, amp_min_rated_ohm=2.0)
        self.refused('unsafe_load', engine.analyze, z_min_ohm=5.99, speakers_in_parallel=3, amp_min_rated_ohm=2.0)

    def test_amplifier_rating(self):
        engine.analyze(z_min_ohm=4.0, amp_min_rated_ohm=4.0)
        self.refused('unsafe_load', engine.analyze, z_min_ohm=3.9, amp_min_rated_ohm=4.0)

    def test_every_function_refuses_the_load(self):
        for function in (engine.analyze, engine.recommend, engine.dsp_config):
            self.refused('unsafe_load', function, 'parallel_pair_on_8ohm_amp')

    def test_peak_current_from_power(self):
        amp = engine.analyze(amp_power_w=100.0, z_min_ohm=6.4)['amplifier']
        self.assertAlmostEqual(amp['rated_voltage_v'], math.sqrt(800), places=4)
        self.assertAlmostEqual(amp['peak_current_a'], 40 / 6.4, places=4)
        self.assertAlmostEqual(amp['epdr_equivalent_current_a'], 40 / amp['epdr_min_ohm'], places=3)

    def test_voltage_instead_of_power(self):
        self.assertEqual(engine.analyze(amp_rated_voltage_v=20.0)['amplifier'],
                         engine.analyze(amp_power_w=50.0)['amplifier'])

    def test_current_limits(self):
        self.assertIn('peak_current', codes(engine.analyze(amp_max_peak_current_a=4.0)))
        self.assertNotIn('peak_current', codes(engine.analyze(amp_max_peak_current_a=5.0)))
        amp = engine.analyze(**CURVE)['amplifier']
        between = (amp['peak_current_a'] + amp['epdr_equivalent_current_a']) / 2
        self.assertIn('epdr_current', codes(engine.analyze(amp_max_peak_current_a=between, **CURVE)))

    def test_invalid_counts(self):
        for count in (0, -1, 1.5, 17, True):
            self.refused('invalid_argument', engine.analyze, speakers_in_parallel=count)

    def test_conflicts_and_unknown_names(self):
        self.refused('conflict', engine.analyze, length_m=1.0, length_ft=3.0)
        self.refused('conflict', engine.analyze, amp_power_w=1.0, amp_rated_voltage_v=3.0)
        self.refused('invalid_argument', engine.analyze, colour='red')
        self.refused('unknown_preset', engine.analyze, 'nope')

    def test_a_value_replaces_the_other_unit_of_a_preset(self):
        report = engine.analyze(SAFE[0], length_m=3.0, amp_rated_voltage_v=10.0)
        self.assertEqual((report['setup']['length_m'], report['setup']['amp_rated_voltage_v']), (3.0, 10.0))


class RecommendTests(Case):
    def test_the_thinnest_that_meets_both_targets(self):
        for length in (3.0, 7.62, 15.0, 24.0):
            report = engine.recommend(length_m=length, damping_factor_rated=400.0)
            for material, best in report['min_awg_by_material'].items():
                good = [row['awg'] for row in report['gauges'] if row['material'] == material
                        and row['loss_z_min_db'] <= 0.5 and row['ripple_db'] <= 0.25]
                self.assertEqual(best, max(good, default=None))

    def test_length_and_cca_need_thicker_wire(self):
        short, long = (engine.recommend(length_m=length)['min_awg'] for length in (3.0, 12.0))
        self.assertGreater(short, long)
        both = engine.recommend(length_m=5.0)['min_awg_by_material']
        self.assertGreater(both['copper'], both['cca'])

    def test_none_qualifies(self):
        report = engine.recommend(length_m=100.0)
        self.assertIsNone(report['min_awg'])
        self.assertIn('No copper gauge', report['advice'])

    def test_amplifier_alone_breaks_the_target(self):
        report = engine.recommend(length_m=1.0, damping_factor_rated=10.0)
        self.assertIsNone(report['min_awg'])
        self.assertIn('amplifier alone', report['advice'])

    def test_copper_instead_of_cca(self):
        self.assertIn('use 10 AWG copper', engine.recommend('long_rafter_18awg_cca_warning')['advice'])


class BoundTests(Case):
    def test_limiter(self):
        for value in (-12.0, -0.1):
            self.assertEqual(engine.dsp_config(limiter_dbfs=value)['config']['filters']['output_limiter']['parameters']
                             ['clip_limit'], value)
        for value in (-12.01, -0.09, 0.0, 3.0, math.nan):
            self.refused('unsafe_dsp', engine.dsp_config, limiter_dbfs=value)

    def test_cut_only(self):
        engine.dsp_config(eq=[(100.0, 0.0, 1.0), (200.0, -3.0, 2.0)])
        for gain in (0.001, 6.0, math.inf):
            self.refused('unsafe_dsp', engine.dsp_config, eq=[(100.0, gain, 1.0)])
            self.refused('unsafe_dsp', engine.dsp_config, shelves=[('Lowshelf', 100.0, gain, 0.7)])

    def test_shelf_q(self):
        for kind in engine.SHELVES:
            engine.dsp_config(shelves=[(kind, 200.0, -3.0, 0.7071)])
            self.refused('unsafe_dsp', engine.dsp_config, shelves=[(kind, 200.0, -3.0, 0.7072)])

    def test_malformed_filters(self):
        for values in ({'eq': 5}, {'eq': [(1.0, 2.0)]}, {'eq': [None]}, {'shelves': [('Peaking', 100.0, -1.0, 0.7)]},
                       {'eq': [(100.0, -1.0, 1.0)] * 17}):
            self.refused('invalid_argument', engine.dsp_config, **values)

    def test_subsonic_floor(self):
        self.assertEqual(engine.subsonic_floor_hz(20.0), 18.0)
        self.assertAlmostEqual(engine.subsonic_floor_hz(40.0), 28.0)

    def test_subsonic_is_added_and_checked(self):
        for tuning in (15.0, 25.7, 33.33, 40.0, 100.0):
            filters = engine.dsp_config(port_tuning_hz=tuning)['config']['filters']
            self.assertGreaterEqual(filters['subsonic']['parameters']['freq'], max(18.0, 0.7 * tuning))
        self.refused('unsafe_dsp', engine.dsp_config, port_tuning_hz=40.0, subsonic_hz=27.9)
        self.refused('unsafe_dsp', engine.dsp_config, port_tuning_hz=20.0, subsonic_hz=17.0)
        self.refused('missing_field', engine.dsp_config, subsonic_hz=30.0)

    def test_analyze_refuses_unsafe_dsp_too(self):
        for function in (engine.analyze, engine.recommend, engine.dsp_config):
            self.refused('unsafe_dsp', function, 'unsafe_limiter')

    def test_the_finished_configuration_is_checked(self):
        good = engine.dsp_config(port_tuning_hz=40.0, eq=[(100.0, -3.0, 1.0)],
                                 shelves=[('Lowshelf', 100.0, -3.0, 0.7)])['config']
        engine.check_bounds(good, 40.0)

        def broken(change):
            config = copy.deepcopy(good)
            change(config)
            self.refused('unsafe_config', engine.check_bounds, config, 40.0)

        broken(lambda c: c['filters']['output_limiter']['parameters'].update(clip_limit=0.0))
        broken(lambda c: c['filters']['user_1']['parameters'].update(gain=0.1))
        broken(lambda c: c['filters']['user_2']['parameters'].update(q=0.8))
        broken(lambda c: c['filters']['subsonic']['parameters'].update(freq=27.0))
        broken(lambda c: c['filters'].update(boost={'type': 'Gain', 'parameters': {'gain': 6.0}}))
        broken(lambda c: c['pipeline'].pop())
        broken(lambda c: c['pipeline'][0]['names'].reverse())
        broken(lambda c: c.update(mixers={}))
        broken(lambda c: c.pop('devices'))


class DspTests(Case):
    def lint(self, result):
        parsed = YAML.parse_yaml(result['yaml'])
        self.assertEqual(parsed, result['config'])
        report = dsp_linter.lint_dsp_config(parsed, **result['lint_options'])
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_presets_pass_the_linter(self):
        for name in SAFE:
            with self.subTest(name):
                self.lint(engine.dsp_config(name))

    def test_full_chain_passes_the_linter(self):
        self.lint(engine.dsp_config(SAFE[1], port_tuning_hz=38.0, eq=[(3000.0, -2.5, 4.0)],
                                    shelves=[('Lowshelf', 90.0, -2.0, 0.6), ('Highshelf', 8000.0, -1.5, 0.7071)]))

    def test_compensation_flattens_the_peak(self):
        result = engine.dsp_config(SAFE[1])
        cut = result['config']['filters']['impedance_peak_cut']['parameters']
        self.assertEqual(cut['freq'], 55.0)
        self.assertAlmostEqual(cut['gain'], -engine.analyze(SAFE[1])['cable']['ripple_db'], delta=0.05)
        self.assertNotIn('impedance_peak_cut', engine.dsp_config(SAFE[0])['config']['filters'])


class PresetTests(Case):
    def test_verdicts(self):
        verdicts = {name: item['verdict'] for name, item in engine.list_presets()['presets'].items()}
        self.assertEqual(verdicts, dict(zip(SAFE + UNSAFE, ('pass', 'warn', 'warn', 'pass', 'refused', 'refused'))))

    def test_rafter_warnings(self):
        self.assertEqual(codes(engine.analyze(SAFE[1])),
                         {'insertion_loss', 'response_ripple', 'damping_factor', 'cca'})

    def test_tower_warning(self):
        report = engine.analyze(SAFE[2])
        self.assertEqual(codes(report), {'epdr_below_rating'})
        self.assertGreater(report['amplifier']['z_eff_min_ohm'], 2.0)

    def test_patio_pair(self):
        self.assertEqual(engine.analyze(SAFE[3])['amplifier']['z_eff_min_ohm'], 3.2)


class CommandLineTests(Case):
    def test_exit_codes(self):
        for command in ('analyze', 'recommend', 'dsp-config', 'presets'):
            for name in SAFE + UNSAFE:
                with self.subTest((command, name)):
                    self.assertEqual(call(command, '--preset', name)[0], 2 if name in UNSAFE else 0)

    def test_json_of_every_command(self):
        for command in ('analyze', 'recommend', 'dsp-config', 'presets'):
            status, out, err = call(command, '--preset', SAFE[1], '--json')
            self.assertEqual((status, err, json.loads(out)['schema_version']), (0, '', engine.SCHEMA_VERSION))

    def test_json_equals_the_api(self):
        self.assertEqual(json.loads(call('analyze', '--awg', '16', '--length-ft', '30', '--json')[1]),
                         engine.analyze(awg=16, length_ft=30.0))

    def test_json_refusal(self):
        status, out, err = call('analyze', '--preset', UNSAFE[0], '--json')
        self.assertEqual((status, json.loads(out)['code']), (2, 'unsafe_load'))
        self.assertTrue(err.startswith('error: Refused'))

    def test_argument_errors(self):
        for arguments in ((), ('nope',), ('analyze', '--awg', 'x'), ('analyze', '--awg', '13'),
                          ('dsp-config', '--eq', '100:3:1'), ('dsp-config', '--eq', '100'),
                          ('dsp-config', '--shelf', 'mid:100:-3:0.7'), ('dsp-config', '--limiter-dbfs', '0'),
                          ('dsp-config', '--shelf', 'low:100:-3:1'), ('presets', '--preset', 'nope'),
                          ('analyze', '--nominal-ohm', 'nan')):
            with self.subTest(arguments):
                status, out, err = call(*arguments)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_filters_from_the_command_line(self):
        status, out, _ = call('dsp-config', '--eq', '120:-3:2', '--shelf', 'high:8000:-2:0.7')
        filters = YAML.parse_yaml(out)['filters']
        self.assertEqual(status, 0)
        self.assertEqual(filters['user_1']['parameters'], {'type': 'Peaking', 'freq': 120.0, 'q': 2.0, 'gain': -3.0})
        self.assertEqual(filters['user_2']['parameters']['type'], 'Highshelf')

    def test_as_a_module(self):
        done = subprocess.run([sys.executable, '-m', MODULE, 'analyze', '--preset', UNSAFE[1]], cwd=ROOT,
                              env=ENVIRONMENT, text=True, capture_output=True, timeout=120)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertIn('limiter_dbfs', done.stderr)


class DocumentationTests(unittest.TestCase):
    def test_every_console_block(self):
        blocks = re.findall(r'^```console\n(.*?)^```$', DOC.read_text(), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for block in blocks:
            command, _, expected = block.partition('\n')
            with self.subTest(command):
                self.assertTrue(command.startswith(f'$ python3 -m {MODULE}'), command)
                done = subprocess.run([sys.executable, *shlex.split(command)[2:]], cwd=ROOT, env=ENVIRONMENT,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
                self.assertEqual(done.stdout, expected)


if __name__ == '__main__':
    unittest.main()
