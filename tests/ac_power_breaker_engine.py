"""Tests of the AC power and breaker engine. Synthetic: no sound, no device, no network."""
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
from garage_audio import ac_power_breaker_engine as power
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.ac_power_breaker_engine'
DOC = ROOT / 'docs' / 'ac-power-breaker-engine.md'
ROOMY, SHOPVAC, TOROIDS, HEATER = SAFE = (
    'modern_class_d_20a_dedicated_safe', 'shared_15a_gfci_shopvac_and_class_ab_capped',
    'triple_toroidal_pa_inrush_sequence_warn', 'shared_15a_space_heater_dedicated_circuit_required')
UNSAFE = OVERLOAD, FULL = 'unsafe_allow_breaker_overload', 'unsafe_nec_fraction_100pct'


def amp(**more):
    return {'name': 'main', 'topology': 'class_d', 'rated_rms_w': 500.0, 'idle_w': 20.0, 'has_toroidal_psu': False,
            **more}


def request(*amps, **more):
    return {'mains_voltage_v': 120.0, 'breaker_amps': 15.0, 'amplifiers': list(amps) or [amp()], **more}


def ported(**more):
    return request(**{'enclosure_type': 'ported', 'fb_hz': 30.0, **more})


def toroids(*rated, **more):
    return request(*(amp(name=f'a{watts}', rated_rms_w=watts, has_toroidal_psu=True) for watts in rated), **more)


def all_gains(text):
    return [float(value) for value in re.findall(r'"gain": (-?[\d.]+(?:e-?\d+)?)', text)]


def load_after(report):
    """The current after the trim, from the inputs and the trim alone."""
    given = report['inputs']
    share = min(1, max(0.05, 10 ** (-given['program_crest_factor_db'] / 10)))
    share *= 10 ** (report['power_cap']['power_cap_trim_db'] / 10)
    watts = sum(item['idle_w'] + item['rated_rms_w'] * share / {'class_d': 0.85, 'class_ab': 0.55, 'class_a': 0.25}[
        item['topology']] for item in given['amplifiers'])
    return (given['shared_workshop_load_w'] + watts / given['power_factor']) / given['mains_voltage_v']


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = power.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class BudgetTests(unittest.TestCase):
    def test_nec_80_percent(self):
        for volts, breaker, amps, va in ((120, 15, 12, 1440), (120, 20, 16, 1920), (230, 13, 10.4, 2392),
                                         (230, 16, 12.8, 2944)):
            found = power.analyze(request(mains_voltage_v=volts, breaker_amps=breaker))['circuit']
            self.assertAlmostEqual(found['safe_continuous_amps'], amps, places=4)
            self.assertAlmostEqual(found['safe_continuous_va'], va, places=4)

    def test_default_fraction_is_80_percent(self):
        self.assertEqual(power.analyze(request())['inputs']['nec_continuous_fraction'], 0.8)

    def test_lower_fraction_lowers_the_budget(self):
        found = power.analyze(request(nec_continuous_fraction=0.5))['circuit']
        self.assertEqual(found['safe_continuous_amps'], 7.5)

    def test_workshop_load(self):
        found = power.analyze(request(shared_workshop_load_w=150))['circuit']
        self.assertEqual((found['workshop_amps'], found['available_audio_amps']), (1.25, 10.75))

    def test_available_audio_can_be_negative(self):
        self.assertEqual(power.analyze(HEATER)['circuit']['available_audio_amps'], -0.5)

    def test_total_and_utilization(self):
        found = power.analyze(request(shared_workshop_load_w=600))['circuit']
        want = 5 + (20 + 500 * 10 ** -0.9 / 0.85) / 108
        self.assertAlmostEqual(found['total_continuous_amps'], want, places=4)
        self.assertAlmostEqual(found['breaker_utilization_pct'], 100 * want / 15, places=3)

    def test_higher_voltage_draws_less(self):
        low, high = (power.analyze(request(mains_voltage_v=volts))['circuit']['audio_amps'] for volts in (120, 240))
        self.assertAlmostEqual(low, 2 * high, places=3)


class DrawTests(unittest.TestCase):
    def test_efficiencies(self):
        self.assertEqual(power.EFFICIENCY, {'class_d': 0.85, 'class_ab': 0.55, 'class_a': 0.25})

    def test_draw_formula(self):
        for topology, efficiency in power.EFFICIENCY.items():
            found = power.analyze(request(amp(topology=topology)))['amplifiers'][0]
            watts = 20 + 500 * 10 ** -0.9 / efficiency
            self.assertAlmostEqual(found['avg_output_w'], 500 * 10 ** -0.9, places=4)
            self.assertAlmostEqual(found['ac_draw_w'], watts, places=4)
            self.assertAlmostEqual(found['ac_draw_amps'], watts / 108, places=4)

    def test_class_d_draws_least_and_class_a_most(self):
        d, ab, a = (power.analyze(request(amp(topology=kind)))['amplifiers'][0]['ac_draw_amps']
                    for kind in ('class_d', 'class_ab', 'class_a'))
        self.assertLess(d, ab)
        self.assertLess(ab, a)

    def test_power_factor(self):
        full, poor = (power.analyze(request(power_factor=value))['amplifiers'][0]['ac_draw_amps']
                      for value in (1, 0.5))
        self.assertAlmostEqual(poor, 2 * full, places=3)

    def test_idle_amps(self):
        report = power.analyze(request(amp(idle_w=54), amp(name='b', idle_w=108)))
        self.assertEqual(report['circuit']['idle_amps'], 1.5)

    def test_amplifiers_add_up(self):
        report = power.analyze(TOROIDS)
        self.assertAlmostEqual(sum(item['ac_draw_amps'] for item in report['amplifiers']),
                               report['circuit']['audio_amps'], places=3)

    def test_draw_is_idle_plus_variable(self):
        found = power.analyze(SHOPVAC)['circuit']
        self.assertAlmostEqual(found['idle_amps'] + found['variable_audio_amps'], found['audio_amps'], places=3)

    def test_amplifier_without_output_or_idle(self):
        report = power.analyze(request(amp(topology='class_a', rated_rms_w=0, idle_w=0)))
        self.assertEqual(report['circuit']['audio_amps'], 0)
        self.assertNotIn(power.CLASS_A_AB_THERMAL_DRAW_WARN, report['flags'])


class CrestFactorTests(unittest.TestCase):
    def test_fraction(self):
        for crest, want in ((3, 0.501187), (6, 0.251189), (9, 0.125893), (10, 0.1), (12, 0.063096)):
            self.assertAlmostEqual(power.avg_power_fraction(crest), want, places=6)

    def test_clamped_at_5_percent(self):
        for crest in (13.1, 18, 24):
            self.assertEqual(power.avg_power_fraction(crest), 0.05)
        self.assertGreater(power.avg_power_fraction(13), 0.05)

    def test_clamped_at_1(self):
        self.assertEqual(power.avg_power_fraction(-3), 1)

    def test_default_is_9_db(self):
        self.assertEqual(power.analyze(request()), power.analyze(request(program_crest_factor_db=9)))

    def test_compressed_music_draws_more(self):
        values = [power.analyze(request(program_crest_factor_db=crest))['circuit']['audio_amps']
                  for crest in (3, 6, 9, 12)]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual(len(set(values)), 4)


class InrushTests(unittest.TestCase):
    def test_formula_and_default_multipliers(self):
        for toroidal, factor in ((True, 6), (False, 2.5)):
            report = power.analyze(request(amp(has_toroidal_psu=toroidal)))
            self.assertEqual(report['inputs']['amplifiers'][0]['inrush_multiplier'], factor)
            self.assertAlmostEqual(report['amplifiers'][0]['peak_inrush_amps'], 270 / 120 * factor, places=4)

    def test_given_multiplier(self):
        report = power.analyze(request(amp(has_toroidal_psu=True, inrush_multiplier=10)))
        self.assertEqual(report['amplifiers'][0]['peak_inrush_amps'], 22.5)

    def test_simultaneous_risk(self):
        report = power.analyze(TOROIDS)
        self.assertIn(power.SIMULTANEOUS_INRUSH_TRIP_RISK, report['flags'])
        self.assertTrue(report['power_on']['sequencing_required'])
        self.assertGreater(report['power_on']['simultaneous_inrush_amps'], 50)

    def test_threshold_is_above_2_5_times_the_breaker(self):
        pair = [amp(name=name, rated_rms_w=750, idle_w=0, inrush_multiplier=6) for name in 'ab']    # 18.75 A each
        self.assertNotIn(power.SIMULTANEOUS_INRUSH_TRIP_RISK, power.analyze(request(*pair))['flags'])
        pair[0]['rated_rms_w'] = 751
        self.assertIn(power.SIMULTANEOUS_INRUSH_TRIP_RISK, power.analyze(request(*pair))['flags'])

    def test_one_amplifier_has_nothing_to_sequence(self):
        report = power.analyze(toroids(4000))
        self.assertGreater(report['power_on']['simultaneous_inrush_amps'], 37.5)
        self.assertNotIn(power.SIMULTANEOUS_INRUSH_TRIP_RISK, report['flags'])
        self.assertTrue(any('soft start' in note for note in report['notes']))

    def test_biggest_toroid_is_last(self):
        self.assertEqual(power.analyze(TOROIDS)['power_on']['order'], ['monitors', 'tops', 'subs'])
        self.assertEqual(power.analyze(toroids(900, 300, 600))['power_on']['order'], ['a300', 'a600', 'a900'])

    def test_others_come_before_every_toroid(self):
        report = power.analyze(request(
            amp(name='toroid', rated_rms_w=100, has_toroidal_psu=True), amp(name='big', rated_rms_w=3000),
            amp(name='small', rated_rms_w=50)))
        self.assertEqual(report['power_on']['order'], ['small', 'big', 'toroid'])

    def test_spacing(self):
        found = power.analyze(TOROIDS)['power_on']
        self.assertEqual((found['spacing_s'], [step['at_s'] for step in found['steps']]), (3, [0, 3, 6]))
        self.assertEqual([step['name'] for step in found['steps']], found['order'])

    def test_order_is_in_the_notes(self):
        self.assertTrue(any('monitors, tops, subs' in note for note in power.analyze(TOROIDS)['notes']))


class PowerCapTests(unittest.TestCase):
    def test_no_overload_no_trim(self):
        cap = power.analyze(ROOMY)['power_cap']
        self.assertEqual((cap['power_cap_trim_db'], cap['cap_sufficient'], cap['max_output_power_ratio']),
                         (0, True, 1))

    def test_exact_trim(self):
        report = power.analyze(SHOPVAC)
        idle, variable = 90 / 108, 1200 * 10 ** -0.9 / 0.55 / 108
        ratio = (2 - idle) / variable
        self.assertAlmostEqual(report['power_cap']['max_output_power_ratio'], ratio, places=4)
        self.assertAlmostEqual(report['power_cap']['power_cap_trim_db'], 10 * math.log10(ratio), delta=1.01e-4)
        self.assertLessEqual(report['power_cap']['power_cap_trim_db'], 10 * math.log10(ratio))

    def test_trim_brings_the_load_inside_the_limit(self):
        capped = 0
        for watts in range(0, 1500, 37):
            for topology in power.EFFICIENCY:
                report = power.analyze(request(amp(topology=topology, rated_rms_w=1500), shared_workshop_load_w=watts))
                if power.BREAKER_CONTINUOUS_OVERLOAD_CAPPED in report['flags']:
                    capped += 1
                    self.assertLessEqual(load_after(report), 12 + 1e-9)
                    self.assertGreater(load_after(report), 12 - 1e-3)       # and not quieter than needed
        self.assertGreater(capped, 10)

    def test_resulting_load_is_reported(self):
        for name in SAFE:
            report = power.analyze(name)
            self.assertAlmostEqual(report['power_cap']['resulting_continuous_amps'], load_after(report), places=4)

    def test_trim_is_from_minus_12_to_0(self):
        for watts in range(0, 3000, 97):
            for rated in (0, 10, 900, 20000):
                report = power.analyze(request(amp(rated_rms_w=rated), shared_workshop_load_w=watts))
                self.assertTrue(-12 <= report['power_cap']['power_cap_trim_db'] <= 0)

    def test_exactly_one_load_flag(self):
        kinds = {power.CIRCUIT_HEADROOM_SAFE, power.BREAKER_CONTINUOUS_OVERLOAD_CAPPED,
                 power.DEDICATED_CIRCUIT_REQUIRED}
        seen = set()
        for watts in range(0, 1600, 50):
            found = kinds & set(power.analyze(request(amp(rated_rms_w=1500), shared_workshop_load_w=watts))['flags'])
            self.assertEqual(len(found), 1)
            seen |= found
        self.assertEqual(seen, kinds)

    def test_load_on_the_limit_is_safe(self):
        report = power.analyze(request(amp(rated_rms_w=0, idle_w=0), shared_workshop_load_w=1440))
        self.assertIn(power.CIRCUIT_HEADROOM_SAFE, report['flags'])

    def test_space_heater_needs_another_circuit(self):
        report = power.analyze(HEATER)
        self.assertIn(power.DEDICATED_CIRCUIT_REQUIRED, report['flags'])
        self.assertNotIn(power.BREAKER_CONTINUOUS_OVERLOAD_CAPPED, report['flags'])
        self.assertEqual((report['power_cap']['power_cap_trim_db'], report['power_cap']['cap_sufficient'],
                          report['verdict']), (-12, False, 'fail'))
        self.assertGreater(report['power_cap']['resulting_continuous_amps'], 12)

    def test_no_headroom_at_idle(self):
        report = power.analyze(request(amp(idle_w=1296)))       # 12 A at idle
        self.assertIn(power.DEDICATED_CIRCUIT_REQUIRED, report['flags'])
        self.assertEqual(report['power_cap']['max_output_power_ratio'], 0)

    def test_more_than_12_db_needs_another_circuit(self):
        # Draw above idle: 1 A of 12 A is free, so a ratio of 1/x needs 10 log10(x) dB.
        for need, flag in ((11.9, power.BREAKER_CONTINUOUS_OVERLOAD_CAPPED), (12.1, power.DEDICATED_CIRCUIT_REQUIRED)):
            rated = 10 ** (need / 10) * 108 * 0.85 / 10 ** -0.9
            report = power.analyze(request(amp(rated_rms_w=rated, idle_w=0), shared_workshop_load_w=1320))
            self.assertIn(flag, report['flags'], need)
            self.assertAlmostEqual(report['power_cap']['power_cap_trim_db'], -min(need, 12), delta=1.1e-4)

    def test_amplifiers_too_big_for_any_such_circuit(self):
        report = power.analyze(request(amp(topology='class_a', rated_rms_w=20000), program_crest_factor_db=3))
        self.assertIn(power.DEDICATED_CIRCUIT_REQUIRED, report['flags'])
        self.assertTrue(any('two circuits' in note for note in report['notes']))

    def test_class_ab_cut_is_noted_as_optimistic(self):
        self.assertTrue(any('power meter' in note for note in power.analyze(SHOPVAC)['notes']))


class FlagTests(unittest.TestCase):
    def test_thermal_draw(self):
        for topology, want in (('class_a', True), ('class_ab', True), ('class_d', False)):
            flags = power.analyze(request(amp(topology=topology)))['flags']
            self.assertEqual(power.CLASS_A_AB_THERMAL_DRAW_WARN in flags, want, topology)

    def test_thermal_draw_needs_more_than_half(self):
        pair = [amp(name=name, topology='class_ab') for name in 'ab']
        self.assertNotIn(power.CLASS_A_AB_THERMAL_DRAW_WARN, power.analyze(request(*pair))['flags'])
        pair[0]['rated_rms_w'] = 501
        self.assertIn(power.CLASS_A_AB_THERMAL_DRAW_WARN, power.analyze(request(*pair))['flags'])

    def test_no_bypass_is_verified_on_every_result(self):
        for name in SAFE:
            self.assertEqual(power.analyze(name)['flags'][-1], power.NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED)

    def test_verdict(self):
        self.assertEqual([power.analyze(name)['verdict'] for name in SAFE], ['pass', 'warn', 'warn', 'fail'])


class RefusalTests(unittest.TestCase):
    def refused(self, values, field, code=None):
        with self.assertRaises(power.AcPowerError) as caught:
            power.analyze(values)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertIn(field, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)

    def allowed(self, values):
        self.assertTrue(power.analyze(values)['ok'])

    def test_overload(self):
        for values in (request(), ported(), {}):
            self.refused({**values, 'allow_breaker_overload': True}, 'allow_breaker_overload', 'unsafe_request')
        self.allowed(request(allow_breaker_overload=False))

    def test_overload_must_be_bool(self):
        for value in (1, 0, 'false'):
            self.refused(request(allow_breaker_overload=value), 'allow_breaker_overload')

    def test_nec_fraction(self):
        for value in (-0.1, 0, 0.8001, 1):
            self.refused(request(nec_continuous_fraction=value), 'nec_continuous_fraction', 'unsafe_request')

    def test_mains_voltage(self):
        for value in (0, 89.9, 260.1):
            self.refused(request(mains_voltage_v=value), 'mains_voltage_v', 'unsafe_request')
        for value in (90, 260):
            self.allowed(request(mains_voltage_v=value))

    def test_breaker(self):
        for value in (0, 4.9, 60.1):
            self.refused(request(breaker_amps=value), 'breaker_amps', 'unsafe_request')
        for value in (5, 60):
            self.allowed(request(breaker_amps=value))

    def test_workshop_load(self):
        self.refused(request(shared_workshop_load_w=-0.1), 'shared_workshop_load_w', 'unsafe_request')

    def test_power_factor(self):
        for value in (0, 0.4, 1.01):
            self.refused(request(power_factor=value), 'power_factor', 'unsafe_request')
        for value in (0.41, 1):
            self.allowed(request(power_factor=value))

    def test_crest_factor(self):
        for value in (0, 2.9, 24.1):
            self.refused(request(program_crest_factor_db=value), 'program_crest_factor_db', 'unsafe_request')
        for value in (3, 24):
            self.allowed(request(program_crest_factor_db=value))

    def test_amplifier_list(self):
        for value in ([], {}, 'class_d', 3, [amp(name=str(index)) for index in range(33)]):
            self.refused(request(amplifiers=value), 'amplifiers')

    def test_amplifier_entry(self):
        self.refused(request('class_d'), 'amplifiers[0]')
        self.refused(request(amp(boost=3)), 'unknown field', 'unknown_field')
        for field in power.AMP_REQUIRED:
            self.refused(request(amp(), amp(name='b', **{field: None})), f'amplifiers[1].{field}', 'missing_field')

    def test_topology(self):
        for value in ('class_h', 'Class_D', '', 1, ['class_d']):
            self.refused(request(amp(topology=value)), 'topology')

    def test_amplifier_values(self):
        for field, value in (('rated_rms_w', -1), ('idle_w', -1), ('inrush_multiplier', 0), ('inrush_multiplier', -2),
                             ('rated_rms_w', 20001), ('inrush_multiplier', 101)):
            self.refused(request(amp(**{field: value})), field, 'unsafe_request')
        for value in (1, 'yes'):
            self.refused(request(amp(has_toroidal_psu=value)), 'has_toroidal_psu')

    def test_amplifier_names(self):
        for value in ('', ' ', 'a\nb', '\x1b[31m', 'x' * 65, 5):
            self.refused(request(amp(name=value)), 'name')
        self.refused(request(amp(), amp()), 'different')
        report = power.analyze(request(amp(name=None), amp(name=None)))
        self.assertEqual(report['power_on']['order'], ['amp 1', 'amp 2'])

    def test_limiter(self):
        for value in (-12.01, -0.09, 0, 3):
            self.refused(request(limiter_db=value), 'limiter_db', 'unsafe_request')
        for value in (-12, -0.1):
            config = parse_emitted_yaml(power.analyze(request(limiter_db=value))['yaml'])
            self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], value)

    def test_enclosure(self):
        for value in ('bandpass', 'Sealed', 1):
            self.refused(request(enclosure_type=value), 'enclosure_type')
        self.refused(ported(fb_hz=None), 'fb_hz', 'missing_field')
        for value in (0, 5, 120.1):
            self.refused(ported(fb_hz=value), 'fb_hz')

    def test_high_pass_floor(self):
        self.refused(ported(sub_hpf_hz=22.49), '22.5 Hz', 'unsafe_request')
        self.refused(ported(fb_hz=20, sub_hpf_hz=17.9), 'sub_hpf_hz', 'unsafe_request')
        self.refused(request(sub_hpf_hz=17.9), 'sub_hpf_hz', 'unsafe_request')
        self.refused(request(sub_hpf_hz=120.1), 'sub_hpf_hz')
        self.allowed(ported(sub_hpf_hz=22.5))

    def test_default_high_pass_is_the_floor(self):
        self.assertEqual(power.analyze(request())['inputs']['sub_hpf_hz'], 18)
        for fb, floor in ((20, 18), (24, 18), (30, 22.5), (40, 30)):
            self.assertEqual(power.analyze(ported(fb_hz=fb))['inputs']['sub_hpf_hz'], floor)

    def test_not_a_finite_number(self):
        bad = (math.nan, math.inf, -math.inf, '12', True, [12], 10 ** 400)
        for field in ('mains_voltage_v', 'breaker_amps', 'nec_continuous_fraction', 'shared_workshop_load_w',
                      'power_factor', 'program_crest_factor_db', 'limiter_db', 'fb_hz', 'sub_hpf_hz'):
            for value in bad:
                with self.subTest(field=field, value=str(value)[:9]):
                    self.refused(ported(**{field: value}), field)
        for field in ('rated_rms_w', 'idle_w', 'inrush_multiplier'):
            for value in bad:
                with self.subTest(field=field, value=str(value)[:9]):
                    self.refused(request(amp(**{field: value})), field)

    def test_missing_and_unknown_fields(self):
        for field in power.REQUIRED:
            self.refused(request(**{field: None}), field, 'missing_field')
        self.refused(request(boost_db=3), 'unknown field', 'unknown_field')
        self.refused([1], 'request')
        self.refused('no_such_preset', 'preset', 'unknown_preset')

    def test_tuning_of_a_sealed_box_is_noted(self):
        self.assertTrue(any('fb_hz' in note for note in power.analyze(request(fb_hz=30))['notes']))


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(power.PRESETS), SAFE + UNSAFE)
        self.assertEqual([item['name'] for item in power.list_presets() if item['refused']], list(UNSAFE))

    def test_flags(self):
        last = power.NO_POSITIVE_GAIN_OR_BREAKER_BYPASS_VERIFIED
        for name, want in (
                (ROOMY, [power.CIRCUIT_HEADROOM_SAFE]),
                (SHOPVAC, [power.BREAKER_CONTINUOUS_OVERLOAD_CAPPED, power.CLASS_A_AB_THERMAL_DRAW_WARN]),
                (TOROIDS, [power.CIRCUIT_HEADROOM_SAFE, power.SIMULTANEOUS_INRUSH_TRIP_RISK]),
                (HEATER, [power.DEDICATED_CIRCUIT_REQUIRED])):
            self.assertEqual(power.analyze(name)['flags'], [*want, last], name)

    def test_shopvac_trim_is_between_the_bounds(self):
        self.assertTrue(-12 < power.analyze(SHOPVAC)['power_cap']['power_cap_trim_db'] < 0)

    def test_unsafe_presets_are_refused_for_their_own_reason(self):
        for name, field in ((OVERLOAD, 'allow_breaker_overload'), (FULL, 'nec_continuous_fraction')):
            with self.assertRaisesRegex(power.AcPowerError, field):
                power.analyze(name)

    def test_preset_request_is_a_copy(self):
        power.preset_request(ROOMY)['amplifiers'][0]['idle_w'] = 999
        self.assertEqual(power.preset_request(ROOMY)['amplifiers'][0]['idle_w'], 15)


class YamlTests(unittest.TestCase):
    def test_presets_lint_without_violations_and_warnings(self):
        for name in SAFE:
            with self.subTest(name):
                report = lint_dsp_config(parse_emitted_yaml(power.emit_camilladsp_yaml(name)), speaker_mode='stereo')
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_lint_result_is_in_the_report(self):
        for name in SAFE:
            self.assertEqual(power.analyze(name)['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_edges_of_the_inputs_lint_clean(self):
        for values in (ported(fb_hz=5.01), ported(fb_hz=120), request(sub_hpf_hz=120), ported(limiter_db=-12),
                       ported(limiter_db=-0.1, shared_workshop_load_w=1500)):
            self.assertEqual(power.analyze(values)['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_trim_is_there_only_when_needed(self):
        for name, want in ((ROOMY, False), (SHOPVAC, True), (TOROIDS, False), (HEATER, True)):
            report = power.analyze(name)
            filters = parse_emitted_yaml(report['yaml'])['filters']
            self.assertEqual('power_cap_trim' in filters, want, name)
            if want:
                self.assertEqual(filters['power_cap_trim']['type'], 'Gain')
                self.assertEqual(all_gains(report['yaml']), [report['power_cap']['power_cap_trim_db']])

    def test_emitted_chain_is_quieter_by_the_trim(self):
        report = power.analyze(SHOPVAC)
        plain = parse_emitted_yaml(report['yaml'])
        plain['pipeline'][-1]['names'].remove('power_cap_trim')
        with_cut, without = (analyze_chain_response(config, frequencies_hz=[1000.0])['channels'][1]['magnitude_db'][0]
                             for config in (parse_emitted_yaml(report['yaml']), plain))
        self.assertAlmostEqual(with_cut - without, report['power_cap']['power_cap_trim_db'], places=2)

    def test_limiter_is_last_on_both_channels(self):
        for name in SAFE:
            config = parse_emitted_yaml(power.emit_camilladsp_yaml(name))
            step = config['pipeline'][-1]
            self.assertEqual((step['channels'], step['names'][-1]), ([0, 1], 'limiter'))
            self.assertEqual(set(step['names']), set(config['filters']))

    def test_high_pass_by_enclosure(self):
        sealed, vented = (parse_emitted_yaml(power.analyze(values)['yaml'])['filters']['subsonic_highpass']
                          for values in (request(), ported()))
        self.assertEqual(sealed['parameters'], {'type': 'Highpass', 'freq': 18, 'q': 0.7071})
        self.assertEqual(vented['parameters'], {'type': 'ButterworthHighpass', 'freq': 22.5, 'order': 4})

    def test_insufficient_cut_is_marked_in_the_text(self):
        self.assertIn('NOT ENOUGH', power.emit_camilladsp_yaml(HEATER))
        self.assertNotIn('NOT ENOUGH', power.emit_camilladsp_yaml(SHOPVAC))

    def test_audit_finds_a_boost_and_a_missing_limiter(self):
        text = power.emit_camilladsp_yaml(SHOPVAC)
        self.assertEqual(power.audit_yaml(text)[1], [])
        for old, new in (('"gain": -', '"gain": '), (', "limiter"]', ']')):
            self.assertIn(old, text)
            self.assertTrue(power.audit_yaml(text.replace(old, new))[1])

    def test_audit_checks_the_ported_high_pass(self):
        text = power.analyze(ported())['yaml']
        self.assertIn('"freq": 22.5', text)
        self.assertTrue(power.audit_yaml(text.replace('"freq": 22.5', '"freq": 12.0'), 30)[1])

    def test_fails_closed(self):
        with mock.patch.object(power, 'audit_yaml', return_value=({'verdict': 'fail'}, ['broken.'])):
            with self.assertRaises(power.AcPowerError) as caught:
                power.analyze(ROOMY)
        self.assertEqual(caught.exception.code, 'lint_failed')


class CliTests(unittest.TestCase):
    def test_json(self):
        code, out, err = cli('--preset', SHOPVAC, '--json')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), power.analyze(SHOPVAC))

    def test_emit_yaml(self):
        for name in SAFE:
            self.assertEqual(cli('--preset', name, '--emit-yaml'), (0, power.emit_camilladsp_yaml(name), ''))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(power.PRESETS)))
        self.assertEqual(json.loads(run_main('--list-presets', '--json')[1])['presets'], power.list_presets())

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

    def test_every_input_has_an_option(self):
        code, out, err = run_main(
            '--mains-voltage-v', '230', '--breaker-amps', '16', '--nec-continuous-fraction', '0.7',
            '--shared-workshop-load-w', '150', '--power-factor', '0.8', '--program-crest-factor-db', '6',
            '--amps-json', json.dumps([amp(inrush_multiplier=4)]), '--limiter-db', '-3', '--enclosure-type', 'ported',
            '--fb-hz', '32', '--sub-hpf-hz', '25', '--json')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out)['inputs'], power.parse_request(request(
            amp(inrush_multiplier=4), mains_voltage_v=230, breaker_amps=16, nec_continuous_fraction=0.7,
            shared_workshop_load_w=150, power_factor=0.8, program_crest_factor_db=6, limiter_db=-3,
            enclosure_type='ported', fb_hz=32, sub_hpf_hz=25)))

    def test_options_replace_values_of_a_preset(self):
        out = json.loads(run_main('--preset', HEATER, '--shared-workshop-load-w', '0', '--json')[1])
        self.assertEqual((out['name'], out['inputs']['breaker_amps']), ('custom', 15))
        self.assertIn(power.CIRCUIT_HEADROOM_SAFE, out['flags'])

    def test_every_hard_refusal(self):
        for more in (('--allow-breaker-overload',), ('--nec-continuous-fraction', '0.81'),
                     ('--nec-continuous-fraction', '0'), ('--mains-voltage-v', '89'), ('--mains-voltage-v', '261'),
                     ('--mains-voltage-v', 'nan'), ('--mains-voltage-v', 'abc'), ('--breaker-amps', '4'),
                     ('--breaker-amps', '61'), ('--shared-workshop-load-w', '-1'), ('--power-factor', '0.4'),
                     ('--power-factor', '1.1'), ('--program-crest-factor-db', '2'),
                     ('--program-crest-factor-db', '25'), ('--limiter-db', '0'), ('--limiter-db', '-13'),
                     ('--sub-hpf-hz', '17'), ('--enclosure-type', 'horn'), ('--enclosure-type', 'ported'),
                     ('--enclosure-type', 'ported', '--fb-hz', '40', '--sub-hpf-hz', '29'),
                     ('--amps-json', '[]'), ('--amps-json', 'null'), ('--amps-json', '{'),
                     ('--amps-json', '[' * 100000),
                     ('--amps-json', json.dumps([amp(topology='class_h')])),
                     ('--amps-json', json.dumps([amp(idle_w=math.nan)]))):
            with self.subTest(str(more)[:80]):
                code, out, err = run_main('--preset', ROOMY, *more)
                self.assertEqual((code, out), (2, ''))
                self.assertIn('error: ', err)

    def test_nothing_given_and_two_formats(self):
        self.assertEqual(run_main()[0], 2)
        self.assertEqual(run_main('--preset', ROOMY, '--json', '--emit-yaml')[0], 2)

    def test_deterministic(self):
        self.assertEqual(cli('--preset', TOROIDS, '--json'), cli('--preset', TOROIDS, '--json'))


class RepositoryTests(unittest.TestCase):
    def test_registered_as_a_synthetic_test(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('ac_power_breaker_engine.py', tests)
        self.assertEqual(tests.count('ac_power_breaker_engine.py'), 1)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(power.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))


class GuideTests(unittest.TestCase):
    text = DOC.read_text(encoding='utf-8')

    def rows(self, name):
        table = re.search(rf'<!-- table {name} -->\n(.*?)\n\n', self.text, re.DOTALL)[1]
        return [[cell.strip() for cell in line.strip('|').split('|')] for line in table.splitlines()[2:]]

    def test_circuit_table(self):
        rows = self.rows('circuit')
        self.assertGreaterEqual(len(rows), 4)
        for circuit, amps, watts in rows:
            breaker, volts = map(float, re.fullmatch(r'(\d+) A, (\d+) V', circuit).groups())
            found = power.analyze(request(breaker_amps=breaker, mains_voltage_v=volts))['circuit']
            self.assertEqual((amps, watts), (f"{found['safe_continuous_amps']:.1f} A",
                                             f"{found['safe_continuous_va']:.0f} VA"))

    def test_draw_table(self):
        rows = self.rows('draw')
        self.assertEqual(len(rows), 3)
        for crest, *cells in rows:
            for cell, topology in zip(cells, power.EFFICIENCY, strict=True):
                report = power.analyze(request(amp(topology=topology, rated_rms_w=1000, idle_w=40),
                                               program_crest_factor_db=float(crest.split()[0])))
                self.assertEqual(cell, f"{report['circuit']['audio_amps']:.1f} A")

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
