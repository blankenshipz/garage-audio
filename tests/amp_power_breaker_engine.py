"""Tests of garage_audio.amp_power_breaker_engine. Synthetic: no device, no network, no audio."""
import contextlib
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import shlex
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import agent_policy_engine, dsp_linter  # noqa: E402
from garage_audio import amp_power_breaker_engine as engine  # noqa: E402

_SPEC = importlib.util.spec_from_file_location('apb_yaml_reader', ROOT / 'examples/dsp-linter/lint_dsp_config.py')
YAML = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(YAML)

MODULE = 'garage_audio.amp_power_breaker_engine'
DOC = ROOT / 'docs/amp-power-breaker-engine.md'
UNSAFE = ('unsafe_invalid_efficiency', 'unsafe_positive_gain_boost')
SAFE = ('dedicated_20a_class_d_rack', 'shared_15a_with_shop_vac_and_leds', 'summer_40c_class_ab_thermal_derate',
        'space_heater_breaker_overload')
SUMMER, HEATER = SAFE[2], SAFE[3]
AMP = {'amp_class': 'class_ab', 'rated_rms_watts': 100.0, 'channels': 2}


def call(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = engine.main(list(arguments))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def analyze(**values):
    return engine.analyze(**{**AMP, **values})


def codes(report):
    return [item['code'] for item in report['reasons']]


class Case(unittest.TestCase):
    def refused(self, text, code=None, **values):
        with self.assertRaises(engine.AmpPowerBreakerError) as caught:
            analyze(**values)
        self.assertIn(text, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)


class AmplifierPower(Case):
    def test_default_efficiencies(self):
        for name, efficiency in (('class_d', 0.88), ('class_ab', 0.60), ('class_a', 0.25), ('class_h', 0.75)):
            self.assertEqual(analyze(amp_class=name)['inputs']['efficiency'], efficiency)

    def test_crest_factor_scales_the_average(self):
        for crest in (12.0, 6.0, 3.0, 0.5):
            self.assertAlmostEqual(analyze(crest_db=crest)['power']['audio_output_w'], 200 * 10 ** (-crest / 10))

    def test_known_crest_values(self):
        self.assertAlmostEqual(analyze(crest_db=12.0)['power']['audio_output_w'], 12.619, places=3)
        self.assertAlmostEqual(analyze(crest_db=6.0)['power']['audio_output_w'], 50.238, places=3)
        self.assertAlmostEqual(analyze(crest_db=3.0)['power']['audio_output_w'], 100.237, places=3)

    def test_default_crest_is_dynamic_music(self):
        self.assertEqual(analyze()['inputs']['crest_db'], 12.0)

    def test_utilization_and_gain_scale_the_average(self):
        full = analyze()['power']['audio_output_w']
        self.assertAlmostEqual(analyze(utilization=0.25)['power']['audio_output_w'], full / 4)
        self.assertAlmostEqual(analyze(digital_gain_db=-10.0)['power']['audio_output_w'], full / 10)

    def test_ac_input_formula(self):
        power = analyze(crest_db=6.0, efficiency=0.5, quiescent_watts=30.0)['power']
        self.assertAlmostEqual(power['ac_input_w'], power['audio_output_w'] / 0.5 + 30)

    def test_heat_is_input_minus_output(self):
        for name in engine.AMP_CLASSES:
            power = analyze(amp_class=name)['power']
            self.assertAlmostEqual(power['heat_w'], power['ac_input_w'] - power['audio_output_w'])
            self.assertGreater(power['heat_w'], 0)

    def test_class_d_is_cooler_than_class_ab(self):
        for crest in (3.0, 6.0, 12.0):
            for idle in (None, 10.0):
                d, ab = (analyze(amp_class=name, crest_db=crest, quiescent_watts=idle)
                         for name in ('class_d', 'class_ab'))
                self.assertEqual(d['power']['audio_output_w'], ab['power']['audio_output_w'])
                self.assertLess(d['power']['heat_w'], ab['power']['heat_w'])
                self.assertLess(d['thermal']['heatsink_c'], ab['thermal']['heatsink_c'])

    def test_heat_order_of_all_classes(self):
        heat = [analyze(amp_class=name, quiescent_watts=20.0)['power']['heat_w']
                for name in ('class_d', 'class_h', 'class_ab', 'class_a')]
        self.assertEqual(heat, sorted(heat))

    def test_default_idle_draw(self):
        self.assertEqual(analyze()['inputs']['quiescent_watts'], 50.0)
        self.assertEqual(analyze(amp_class='class_d', channels=4)['inputs']['quiescent_watts'], 32.0)
        self.assertEqual(analyze(quiescent_watts=0.0)['inputs']['quiescent_watts'], 0.0)

    def test_class_a_idles_at_its_full_input(self):
        self.assertEqual(analyze(amp_class='class_a')['inputs']['quiescent_watts'], 800.0)

    def test_full_efficiency_leaves_only_idle_heat(self):
        report = analyze(efficiency=1.0, quiescent_watts=10.0)
        self.assertAlmostEqual(report['power']['heat_w'], 10)
        self.assertIsNone(report['trim']['thermal_output_limit_w'])
        json.dumps(report, allow_nan=False)

    def test_power_factor_defaults(self):
        self.assertEqual(analyze()['inputs']['power_factor'], 0.65)
        self.assertEqual(analyze(pfc=True)['inputs']['power_factor'], 0.95)
        self.assertEqual(analyze(pfc=True, power_factor=0.8)['inputs']['power_factor'], 0.8)


class Circuit(Case):
    def test_nec_limits(self):
        self.assertAlmostEqual(engine.nec_limit_a(15), 12.0)
        self.assertAlmostEqual(engine.nec_limit_a(20), 16.0)
        self.assertAlmostEqual(analyze(breaker_a=15)['circuit']['nec_continuous_limit_a'], 12.0)
        self.assertAlmostEqual(analyze(breaker_a=20)['circuit']['nec_continuous_limit_a'], 16.0)

    def test_audio_current_applies_the_power_factor(self):
        report = analyze(power_factor=0.8)
        self.assertAlmostEqual(report['circuit']['audio_continuous_a'], report['power']['ac_input_w'] / (120 * 0.8))

    def test_240_volts_halve_the_current(self):
        low, high = analyze(tools=['shop_vac']), analyze(tools=['shop_vac'], voltage_v=240)
        self.assertAlmostEqual(low['circuit']['total_continuous_a'], 2 * high['circuit']['total_continuous_a'])

    def test_peak_current_is_that_of_the_rated_power(self):
        circuit = analyze(power_factor=1.0, quiescent_watts=0.0)['circuit']
        self.assertAlmostEqual(circuit['audio_peak_a'], 200 / 0.6 / 120)
        self.assertGreater(circuit['audio_peak_a'], circuit['audio_continuous_a'])

    def test_total_is_the_sum(self):
        circuit = analyze(server_dac_watts=78.0, tools=['shop_vac', 'overhead_leds'])['circuit']
        self.assertAlmostEqual(circuit['server_dac_a'], 1.0)
        self.assertAlmostEqual(circuit['total_continuous_a'], circuit['audio_continuous_a'] + 1.0
                               + sum(tool['continuous_a'] for tool in circuit['tools'].values()))
        self.assertAlmostEqual(circuit['nec_margin_a'], 12.0 - circuit['total_continuous_a'])

    def test_every_tool_has_defaults(self):
        self.assertEqual(set(engine.TOOLS), {'air_compressor', 'shop_vac', 'space_heater', 'overhead_leds',
                                             'garage_door_opener', 'battery_charger'})
        for name in engine.TOOLS:
            tool = analyze(tools=[name])['circuit']['tools'][name]
            self.assertGreater(tool['continuous_a'], 0)
            self.assertAlmostEqual(tool['inrush_a'], tool['continuous_a'] * tool['inrush_multiplier'])

    def test_tool_overrides(self):
        tool = analyze(tools={'space_heater': {'watts': 1200, 'inrush_multiplier': 2}})['circuit']['tools'][
            'space_heater']
        self.assertAlmostEqual(tool['continuous_a'], 10.0)
        self.assertAlmostEqual(tool['inrush_a'], 20.0)
        self.assertEqual(engine.TOOLS['space_heater']['watts'], 1500.0)

    def test_space_heater_is_12_5_amps(self):
        self.assertAlmostEqual(analyze(tools=['space_heater'])['circuit']['tools']['space_heater']['continuous_a'],
                               12.5)

    def test_inrush_is_the_sum(self):
        circuit = analyze(tools=['air_compressor', 'shop_vac'], server_dac_watts=60.0)['circuit']
        self.assertAlmostEqual(circuit['inrush_a'], circuit['audio_peak_a'] + circuit['server_dac_a']
                               + sum(tool['inrush_a'] for tool in circuit['tools'].values()))
        self.assertAlmostEqual(circuit['inrush_multiple_of_breaker'], circuit['inrush_a'] / 15)

    def test_trip_risk_levels(self):
        def risk(**values):
            return analyze(**values)['circuit']['trip_risk']
        self.assertEqual(risk(), 'low')
        self.assertEqual(risk(tools={'battery_charger': {'inrush_multiplier': 10}}), 'moderate')
        self.assertEqual(risk(tools=['shop_vac']), 'high')
        self.assertEqual(risk(tools=['air_compressor', 'shop_vac']), 'severe')

    def test_steady_overload_raises_the_risk_without_inrush(self):
        self.assertEqual(analyze(tools={'space_heater': {'watts': 1500}})['circuit']['trip_risk'], 'high')
        self.assertEqual(analyze(tools={'space_heater': {'watts': 1900}})['circuit']['trip_risk'], 'severe')

    def test_voltage_drop_formula(self):
        self.assertAlmostEqual(engine.voltage_drop_v(10, 14, 15), 2 * 10 * 0.008286 * 15)
        self.assertAlmostEqual(engine.voltage_drop_v(16, 12, 30), 2 * 16 * 0.005211 * 30)

    def test_voltage_drop_in_the_report(self):
        circuit = analyze(tools=['shop_vac'], wire_awg=14, run_length_m=12.0)['circuit']
        drop = 2 * circuit['total_continuous_a'] * 0.008286 * 12
        self.assertAlmostEqual(circuit['voltage_drop_v'], drop)
        self.assertAlmostEqual(circuit['voltage_sag_pct'], drop / 120 * 100)

    def test_thicker_wire_and_shorter_run_sag_less(self):
        def sag(**values):
            return analyze(tools=['shop_vac'], **values)['circuit']['voltage_sag_pct']
        self.assertLess(sag(wire_awg=12), sag(wire_awg=14))
        self.assertAlmostEqual(sag(run_length_m=20.0), 2 * sag(run_length_m=10.0))

    def test_sag_above_3_percent_warns(self):
        report = analyze(tools=['shop_vac'], wire_awg=14, run_length_m=40.0)
        self.assertFalse(report['circuit']['within_sag_guideline'])
        self.assertIn('voltage_sag', codes(report))

    def test_wire_must_suit_the_breaker(self):
        self.refused('14 AWG', 'unsafe_wiring', wire_awg=14, breaker_a=20)
        for wire, breaker in ((14, 15), (12, 15), (12, 20)):
            self.assertEqual(analyze(wire_awg=wire, breaker_a=breaker)['inputs']['wire_awg'], wire)


class ThermalAndTrim(Case):
    def check_limits(self, report):
        after = report['after_trim']
        self.assertTrue(after['circuit']['within_nec_limit'])
        self.assertTrue(after['thermal']['within_limit'])

    def test_heatsink_formula(self):
        report = analyze(ambient_c=35.0, heatsink_rth_c_per_w=0.6, max_heatsink_c=75.0)
        expected = 35 + report['power']['heat_w'] * 0.6
        self.assertAlmostEqual(report['thermal']['heatsink_c'], expected)
        self.assertAlmostEqual(report['thermal']['margin_c'], 75 - expected)

    def test_no_trim_when_all_is_well(self):
        trim = analyze()['trim']
        self.assertEqual((trim['status'], trim['trim_db'], trim['limited_by']), ('not_needed', 0.0, None))
        self.assertEqual(math.copysign(1, trim['trim_db']), 1)

    def test_thermal_trim_by_hand(self):
        # 40 C of room over 0.4 C/W is 100 W of heat, less 50 W idle: 50 * 0.6 / 0.4 = 75 W of audio.
        trim = engine.analyze(SUMMER)['trim']
        self.assertAlmostEqual(trim['thermal_output_limit_w'], 75.0)
        self.assertAlmostEqual(trim['exact_trim_db'], 10 * math.log10(75 / (400 * 10 ** -0.6)))
        self.assertEqual((trim['trim_db'], trim['limited_by']), (-1.3, 'thermal'))

    def test_breaker_trim_by_hand(self):
        # 12 A - 10 A = 2 A at 120 V: 240 W, less 40 W idle, at 50 %: 100 W of audio.
        report = analyze(rated_rms_watts=1000.0, crest_db=6.0, efficiency=0.5, quiescent_watts=40.0, power_factor=1.0,
                         heatsink_rth_c_per_w=0.01, tools={'space_heater': {'watts': 1200}})
        self.assertAlmostEqual(report['trim']['breaker_output_limit_w'], 100.0)
        self.assertEqual(report['trim']['limited_by'], 'breaker')
        self.assertEqual(report['trim']['trim_db'], math.floor(100 * math.log10(100 / (2000 * 10 ** -0.6))) / 10)
        self.check_limits(report)

    def test_trim_is_rounded_down(self):
        for ambient in range(36, 54):
            trim = engine.analyze(SUMMER, ambient_c=ambient)['trim']
            if trim['status'] == 'trim_required':
                self.assertLessEqual(trim['trim_db'], trim['exact_trim_db'])
                self.assertLess(trim['exact_trim_db'] - trim['trim_db'], 0.1 + 1e-9)
                self.assertAlmostEqual(trim['trim_db'] * 10, round(trim['trim_db'] * 10))

    def test_both_limits_hold_after_the_trim(self):
        seen = set()
        for ambient in (20, 40, 45, 50):
            for crest in (3.0, 6.0, 12.0):
                for tools in ((), ('shop_vac',), ('overhead_leds', 'shop_vac')):
                    report = engine.analyze(SUMMER, ambient_c=ambient, crest_db=crest, tools=tools, breaker_a=15)
                    seen.add(report['trim']['limited_by'])
                    if report['trim']['status'] != 'unfixable_by_trim':
                        self.check_limits(report)
        self.assertLessEqual({None, 'thermal', 'breaker'}, seen)

    def test_hotter_ambient_never_raises_the_trim(self):
        trims = [engine.analyze(SUMMER, ambient_c=ambient / 2)['trim']['trim_db'] for ambient in range(0, 200)]
        self.assertEqual(trims, sorted(trims, reverse=True))
        self.assertEqual((trims[0], trims[-1]), (0.0, engine.TRIM_FLOOR_DB))
        self.assertGreater(len(set(trims)), 5)

    def test_more_tool_load_never_raises_the_trim(self):
        trims = [analyze(crest_db=3.0, ambient_c=10.0, tools={'space_heater': {'watts': watts}})['trim']['trim_db']
                 for watts in range(800, 1700, 10)]
        self.assertEqual(trims, sorted(trims, reverse=True))
        self.assertEqual((trims[0], trims[-1]), (0.0, engine.TRIM_FLOOR_DB))
        self.assertGreater(len(set(trims)), 5)

    def test_trim_is_never_positive(self):
        for name in SAFE:
            self.assertLessEqual(engine.analyze(name)['trim']['trim_db'], 0.0)

    def test_trim_comes_on_top_of_the_requested_gain(self):
        plain, lowered = engine.analyze(SUMMER)['trim'], engine.analyze(SUMMER, digital_gain_db=-1.0)['trim']
        self.assertAlmostEqual(lowered['exact_trim_db'], plain['exact_trim_db'] + 1)
        self.assertAlmostEqual(lowered['total_gain_db'], plain['total_gain_db'])
        self.assertEqual(engine.analyze(SUMMER, digital_gain_db=-6.0)['trim']['total_gain_db'], -6.0)

    def test_ambient_at_or_above_the_limit(self):
        for ambient in (80.0, 95.0):
            report = engine.analyze(SUMMER, ambient_c=ambient)
            self.assertEqual(report['trim']['status'], 'unfixable_by_trim')
            self.assertEqual(report['trim']['trim_db'], engine.TRIM_FLOOR_DB)
            self.assertIsNone(report['trim']['exact_trim_db'])
            self.assertIn('ambient_too_hot', codes(report))
            self.assertEqual(report['verdict'], 'fail')

    def test_idle_heat_alone_is_too_much(self):
        self.assertIn('idle_too_hot', codes(engine.analyze(SUMMER, ambient_c=65.0)))

    def test_tools_alone_are_too_much(self):
        report = engine.analyze(HEATER)
        self.assertEqual(report['trim']['status'], 'unfixable_by_trim')
        self.assertIn('non_audio_overload', codes(report))
        self.assertFalse(report['after_trim']['circuit']['within_nec_limit'])

    def test_idle_amplifier_tips_the_circuit_over(self):
        self.assertIn('idle_overload', codes(analyze(tools={'space_heater': {'watts': 1430}})))

    def test_a_trim_below_the_floor_is_unfixable(self):
        # 40 mW of audio are left of 1002 W.
        report = analyze(rated_rms_watts=1000.0, crest_db=3.0, efficiency=0.5, quiescent_watts=79.96, ambient_c=40.0,
                         heatsink_rth_c_per_w=0.5)
        self.assertLess(report['trim']['exact_trim_db'], engine.TRIM_FLOOR_DB)
        self.assertEqual((report['trim']['status'], report['trim']['trim_db']),
                         ('unfixable_by_trim', engine.TRIM_FLOOR_DB))
        self.assertIn('trim_too_deep', codes(report))

    def test_class_a_idle_heat(self):
        hot = analyze(amp_class='class_a')
        self.assertEqual(hot['trim']['status'], 'unfixable_by_trim')
        small = analyze(amp_class='class_a', rated_rms_watts=10.0)
        self.assertEqual(small['trim']['status'], 'not_needed')
        self.assertIn('class_a_idle_heat', codes(small))
        self.assertEqual(small['verdict'], 'pass')


class Refusals(Case):
    def test_efficiency(self):
        for value in (0, -0.5, 1.01, 88):
            self.refused('efficiency', efficiency=value)

    def test_non_positive_numbers(self):
        for name in ('rated_rms_watts', 'crest_db', 'heatsink_rth_c_per_w', 'power_factor', 'run_length_m',
                     'utilization'):
            for value in (0, -1.0):
                self.refused(name, **{name: value})

    def test_negative_watts(self):
        self.refused('quiescent_watts', quiescent_watts=-1.0)
        self.refused('server_dac_watts', server_dac_watts=-1.0)

    def test_power_factor_and_utilization_above_1(self):
        self.refused('power_factor', power_factor=1.1)
        self.refused('utilization', utilization=1.1)

    def test_positive_gain(self):
        for value in (0.001, 3.0):
            self.refused('digital_gain_db', digital_gain_db=value)
            self.refused('shelf_gain_db', shelf_gain_db=value)

    def test_shelf_q(self):
        self.refused('shelf_q', shelf_q=0.7072)
        self.refused('shelf_q', shelf_q=0)
        self.assertEqual(analyze(shelf_q=0.7071)['inputs']['shelf_q'], 0.7071)

    def test_limiter(self):
        for value in (0.0, -0.09, -12.1):
            self.refused('limiter_dbfs', limiter_dbfs=value)
        for value in (-12.0, -0.1):
            self.assertEqual(analyze(limiter_dbfs=value)['inputs']['limiter_dbfs'], value)

    def test_limiter_bounds_are_those_of_the_policy_engine(self):
        self.assertIs(engine.LIMITER_DBFS, agent_policy_engine.LIMITER_DBFS)

    def test_amp_class(self):
        for value in ('class_g', 'CLASS_D', '', 1, None, ['class_d']):
            with self.assertRaises(engine.AmpPowerBreakerError):
                engine.analyze(amp_class=value, rated_rms_watts=100.0, channels=2)

    def test_voltage_breaker_and_wire(self):
        for value in (0, -120, 230, '120', True):
            self.refused('voltage_v', voltage_v=value)
        for value in (0, -15, 16, 30, True):
            self.refused('breaker_a', breaker_a=value)
        self.refused('wire_awg', wire_awg=10)

    def test_channels(self):
        for value in (0, -1, 1.5, 2.0, True, 33):
            self.refused('channels', channels=value)

    def test_every_number_refuses_bad_values(self):
        for name in engine.LIMITS:
            for value in (True, False, math.nan, math.inf, -math.inf, '1', [1], 10 ** 400):
                with self.subTest(name=name, value=type(value)):
                    self.refused(name, **{name: value})

    def test_pfc_is_a_flag(self):
        self.refused('pfc', pfc=1)

    def test_tools(self):
        self.refused('tools', 'unknown_field', tools=['laser'])
        self.refused('tools', 'unknown_field', tools={'shop_vac': {'amps': 3}})
        for value in ('shop_vac', ['shop_vac', 'shop_vac'], [3], {'shop_vac': 5}, 7):
            self.refused('tools', tools=value)
        for overrides in ({'watts': 0}, {'watts': True}, {'inrush_multiplier': 0.5}, {'power_factor': 1.5}):
            self.refused('tools.shop_vac', tools={'shop_vac': overrides})

    def test_unknown_and_missing_fields(self):
        self.refused('colour', 'unknown_field', colour='red')
        with self.assertRaises(engine.AmpPowerBreakerError) as caught:
            engine.analyze(amp_class='class_d', channels=2)
        self.assertEqual(caught.exception.code, 'missing_field')

    def test_unknown_preset(self):
        for value in ('nope', 3, ['x']):
            with self.assertRaises(engine.AmpPowerBreakerError):
                engine.analyze(value)

    def test_the_error_is_a_value_error(self):
        self.assertTrue(issubclass(engine.AmpPowerBreakerError, ValueError))

    def test_unsafe_presets(self):
        for name, text in zip(UNSAFE, ('efficiency', 'digital_gain_db')):
            for function in (engine.analyze, engine.dsp_config):
                with self.assertRaisesRegex(engine.AmpPowerBreakerError, text):
                    function(name)


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)

    def test_verdicts(self):
        self.assertEqual([engine.analyze(name)['verdict'] for name in SAFE], ['pass', 'warn', 'warn', 'fail'])

    def test_shared_circuit(self):
        report = engine.analyze(SAFE[1])
        self.assertTrue(report['circuit']['within_nec_limit'])
        self.assertEqual(codes(report), ['breaker_trip_risk', 'voltage_sag'])

    def test_summer_preset_needs_a_trim(self):
        report = engine.analyze(SUMMER)
        self.assertLess(report['trim']['trim_db'], 0)
        self.assertGreater(report['thermal']['heatsink_c'], 80)
        self.assertLessEqual(report['after_trim']['thermal']['heatsink_c'], 80)

    def test_class_d_needs_no_trim_in_the_same_summer(self):
        self.assertEqual(engine.analyze(SUMMER, amp_class='class_d')['trim']['trim_db'], 0.0)

    def test_heater_preset_is_over_the_limit(self):
        self.assertGreater(engine.analyze(HEATER)['circuit']['total_continuous_a'], 12.0)

    def test_values_replace_those_of_the_preset(self):
        self.assertEqual(engine.analyze(HEATER, tools=())['verdict'], 'pass')

    def test_reports_are_deterministic_json(self):
        for name in SAFE:
            first = json.dumps(engine.analyze(name), allow_nan=False)
            self.assertEqual(first, json.dumps(engine.analyze(name), allow_nan=False))


class Dsp(Case):
    def test_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            for more in ({}, {'shelf_gain_db': -6.0, 'shelf_q': 0.7071}, {'limiter_dbfs': -12.0},
                         {'digital_gain_db': -100.0}):
                with self.subTest(name=name, more=more):
                    result = engine.dsp_config(name, **more)
                    parsed = YAML.parse_yaml(result['yaml'])
                    self.assertEqual(parsed, result['config'])
                    lint = dsp_linter.lint_dsp_config(parsed)
                    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_gain_and_limiter(self):
        filters = engine.dsp_config(SUMMER, limiter_dbfs=-3.0)['config']['filters']
        self.assertEqual(filters['safety_trim']['parameters']['gain'], -1.3)
        self.assertEqual(filters['output_limiter']['parameters']['clip_limit'], -3.0)
        self.assertNotIn('low_shelf_cut', filters)

    def test_the_limiter_is_last(self):
        config = engine.dsp_config(SUMMER, shelf_gain_db=-3.0)['config']
        self.assertEqual(config['pipeline'], [{'type': 'Filter', 'channels': [0, 1], 'names': [
            'safety_trim', 'low_shelf_cut', 'output_limiter']}])

    def test_unfixable_yaml_says_so(self):
        result = engine.dsp_config(HEATER)
        self.assertIn('NO TRIM FIXES THIS', result['yaml'])
        self.assertEqual(result['config']['filters']['safety_trim']['parameters']['gain'], -40.0)

    def test_floats_have_no_exponent(self):
        self.assertEqual(engine.to_yaml({'a': 1e-7, 'b': 1e22, 'c': -1.0}),
                         'a: 0.0000001\nb: 10000000000000000000000.0\nc: -1.0')
        text = engine.dsp_config(SAFE[0], digital_gain_db=-1e-7)['yaml']
        self.assertNotRegex(text, r'gain: \S*[eE]')

    def test_a_linter_finding_is_a_refusal(self):
        lint = dsp_linter.lint_dsp_config
        try:
            dsp_linter.lint_dsp_config = lambda config: {'verdict': 'warn', 'violations': [], 'warnings': ['x']}
            with self.assertRaises(engine.AmpPowerBreakerError) as caught:
                engine.dsp_config(SUMMER)
        finally:
            dsp_linter.lint_dsp_config = lint
        self.assertEqual(caught.exception.code, 'lint_failed')


class CommandLine(Case):
    def check(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'input.json'
            path.write_text(text)
            return call('check', str(path), '--json')

    def test_presets(self):
        status, out, _ = call('presets')
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], list(engine.PRESETS))
        rows = json.loads(call('presets', '--json')[1])
        self.assertEqual([row['name'] for row in rows if row['verdict'] == 'refused'], list(UNSAFE))

    def test_analyze(self):
        for name in SAFE:
            status, out, err = call('analyze', '--preset', name)
            self.assertEqual((status, err), (0, ''))
            self.assertTrue(out.startswith('Verdict: '))

    def test_analyze_json(self):
        status, out, _ = call('analyze', '--preset', SUMMER, '--json')
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out), json.loads(json.dumps(engine.analyze(SUMMER))))

    def test_options_replace_values(self):
        out = call('analyze', '--preset', SUMMER, '--ambient-c', '20', '--tool', 'space_heater=900', '--json')[1]
        inputs = json.loads(out)['inputs']
        self.assertEqual((inputs['ambient_c'], list(inputs['tools'])), (20.0, ['space_heater']))
        self.assertEqual(inputs['tools']['space_heater']['watts'], 900.0)

    def test_no_tools(self):
        self.assertEqual(json.loads(call('analyze', '--preset', HEATER, '--no-tools', '--json')[1])['verdict'], 'pass')
        self.assertEqual(call('analyze', '--preset', HEATER, '--no-tools', '--tool', 'shop_vac')[0], 2)

    def test_analyze_without_a_preset(self):
        status, out, _ = call('analyze', '--amp-class', 'class_h', '--rated-watts', '150', '--channels', '2', '--pfc')
        self.assertEqual(status, 0)
        self.assertIn('class_h, 2 x 150 W', out)

    def test_dsp(self):
        status, out, _ = call('dsp', '--preset', SUMMER)
        self.assertEqual(status, 0)
        self.assertEqual(YAML.parse_yaml(out), engine.dsp_config(SUMMER)['config'])

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for command in ('analyze', 'dsp'):
                status, out, err = call(command, '--preset', name)
                self.assertEqual((status, out), (2, ''))
                self.assertRegex(err, r'\Aerror: .+\n\Z')

    def test_unsafe_options_exit_2(self):
        for option, value in (('--gain-db', '1'), ('--shelf-q', '0.8'), ('--limiter-dbfs', '0'),
                              ('--efficiency', '1.5'), ('--voltage-v', '230'), ('--breaker-a', '30'),
                              ('--crest-db', '0'), ('--ambient-c', 'nan'), ('--rated-watts', 'inf'),
                              ('--amp-class', 'class_x'), ('--channels', 'two'), ('--tool', 'laser'),
                              ('--tool', 'shop_vac=much'), ('--colour', 'red'), ('--wire-awg', '14')):
            with self.subTest(option=option, value=value):
                self.assertEqual(call('analyze', '--preset', SUMMER, option, value)[0], 2)

    def test_refusal_as_json(self):
        status, out, _ = call('analyze', '--preset', UNSAFE[0], '--json')
        self.assertEqual((status, json.loads(out)['code']), (2, 'invalid_argument'))

    def test_no_command_or_a_wrong_one(self):
        self.assertEqual(call()[0], 2)
        self.assertEqual(call('play')[0], 2)

    def test_check(self):
        status, out, _ = self.check(json.dumps({**AMP, 'tools': {'shop_vac': {'watts': 900}}}))
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)['inputs']['tools']['shop_vac']['watts'], 900.0)
        self.assertEqual(self.check(json.dumps({'preset': SUMMER, 'ambient_c': 30}))[0], 0)

    def test_check_refuses(self):
        for text in ('', '[]', '{', '{"preset": null}', '{"preset": "nope"}', '{"colour": 1}', '[' * 60_000,
                     ' ' * 70_000, json.dumps({**AMP, 'crest_db': True}), json.dumps({**AMP, 'crest_db': math.nan}),
                     '{"preset": "%s", "ambient_c": 1, "ambient_c": 2}' % SUMMER,
                     json.dumps({**AMP, 'digital_gain_db': 2})):
            with self.subTest(text=text[:60]):
                self.assertEqual(self.check(text)[0], 2)

    def test_check_without_a_file(self):
        self.assertEqual(call('check', str(ROOT / 'no-such-file.json'))[0], 2)
        self.assertEqual(call('check', str(ROOT))[0], 2)


class Documentation(Case):
    def test_examples_are_what_the_tool_prints(self):
        blocks = re.findall(r'```console\n\$ (.+?)\n(.*?)```', DOC.read_text(), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for command, expected in blocks:
            words = shlex.split(command)
            self.assertEqual(words[:3], ['python3', '-m', MODULE])
            _, out, err = call(*words[3:])
            with self.subTest(command=command):
                self.assertEqual(out + err, expected)

    def test_the_runner_lists_this_file(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text()
        self.assertEqual(text.count("'amp_power_breaker_engine.py',"), 1)


if __name__ == '__main__':
    unittest.main()
