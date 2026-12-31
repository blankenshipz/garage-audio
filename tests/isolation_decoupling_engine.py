"""Tests of garage_audio.isolation_decoupling_engine. Synthetic: no device, no network, no audio.

The CamillaDSP check unpacks the vendored 4.1.3 binary and libasound into a temporary directory and fails, never
skips, if that cannot run.
"""
import ast
import contextlib
import copy
import hashlib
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
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import dsp_linter  # noqa: E402
from garage_audio import isolation_decoupling_engine as engine  # noqa: E402

_SPEC = importlib.util.spec_from_file_location('ide_yaml_reader', ROOT / 'examples/dsp-linter/lint_dsp_config.py')
YAML = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(YAML)

MODULE = 'garage_audio.isolation_decoupling_engine'
DOC = ROOT / 'docs/isolation-decoupling-engine.md'
BINARY_SHA = 'e69090287d9af87eeb5720d59cf8ebf8cab1ed3adbe24de1dd60b66a47f5385b'
LIBRARY_SHA = '9dabddc79cc29b4f69058ac7d94ac11e82a4d6d8cc8c9148cb8377705790c7ea'
ENVIRONMENT = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1', 'COLUMNS': '100'}

UNSAFE = ('unsafe_negative_mass', 'unsafe_positive_rattle_boost')
SAFE = tuple(name for name in engine.PRESETS if name not in UNSAFE)
GOOD = 'subwoofer_on_sylomer_concrete_slab'
MONITORS = 'monitors_on_wood_workbench_sorbothane'
FOAM = 'subwoofer_bad_thin_foam_amplifies_45hz'
RATTLING = 'rattling_rollup_door_and_tool_chest'
OWN = {'mass_kg': 20.0, 'delta_static_mm': 4.0, 'zeta': 0.1, 'f_min_operating_hz': 30.0}
ZETAS = (0.0, 0.01, 0.1, 0.3, 0.7071, 1.0, 2.0)
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '5', [5], 10 ** 400)


def cli(*arguments):
    return subprocess.run([sys.executable, '-m', MODULE, *arguments], cwd=ROOT, env=ENVIRONMENT, text=True,
                          capture_output=True, timeout=120)


def call(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = engine.main(list(arguments))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def codes(report):
    return [item['code'] for item in report['findings']]


def rattle(report, name):
    return next(item for item in report['rattles'] if item['mode'] == name)


class Case(unittest.TestCase):
    def refused(self, code=None, function=engine.analyze, *arguments, **values):
        with self.assertRaises(engine.IsolationDecouplingError) as caught:
            function(*arguments, **values)
        self.assertIsInstance(caught.exception, ValueError)
        if code:
            self.assertEqual(caught.exception.code, code)
        return caught.exception

    def refused_everywhere(self, option, value, code=None, preset=GOOD, **more):
        """By analyze, by dsp_config and, with exit status 2 and nothing on stdout, by the command line."""
        name = option.lstrip('-').replace('-', '_')
        for function in (engine.analyze, engine.dsp_config):
            self.refused(code, function, preset, **{name: value}, **more)
        extra = [text for key, item in more.items() for text in (f"--{key.replace('_', '-')}", str(item))]
        for mode in ((), ('--yaml',)):
            status, out, err = call('--preset', preset, option, str(value), *extra, *mode)
            self.assertEqual((status, out), (2, ''), (option, value))
            self.assertTrue(err.startswith('error: '), err)


class NaturalFrequencyTests(Case):
    def test_from_stiffness_and_mass(self):
        for k, m in ((1000.0, 10.0), (104600.0, 32.0), (5e6, 120.0)):
            self.assertAlmostEqual(engine.natural_frequency_from_stiffness_hz(k, m), math.sqrt(k / m) / (2 * math.pi))

    def test_known_value(self):
        self.assertAlmostEqual(engine.natural_frequency_from_stiffness_hz(4 * math.pi ** 2 * 100 * 5, 5), 10.0)

    def test_constant_is_15_76(self):
        self.assertAlmostEqual(engine.FN_CONSTANT, 15.76, places=2)

    def test_from_deflection(self):
        for delta in (0.12, 1.0, 2.5, 4.0, 25.0):
            wanted = 15.76 / math.sqrt(delta)
            self.assertAlmostEqual(engine.natural_frequency_hz(delta) / wanted, 1, places=3)

    def test_both_routes_agree(self):
        for delta in (0.05, 1.0, 7.3, 40.0):
            for mass in (0.5, 9.0, 80.0):
                k = engine.stiffness_from_deflection(delta, mass)
                self.assertAlmostEqual(engine.natural_frequency_from_stiffness_hz(k, mass),
                                       engine.natural_frequency_hz(delta), places=9)

    def test_stiffness_is_weight_over_deflection(self):
        self.assertAlmostEqual(engine.stiffness_from_deflection(1.0, 10.0), 98066.5)
        self.assertAlmostEqual(engine.deflection_from_stiffness(98066.5, 10.0), 1.0)

    def test_report_is_the_same_by_either_route(self):
        first = engine.analyze(**OWN)
        values = {**OWN, 'k_n_per_m': engine.stiffness_from_deflection(4.0, 20.0)}
        del values['delta_static_mm']
        second = engine.analyze(**values)
        self.assertEqual(first, second)
        self.assertAlmostEqual(first['isolator']['f_n_hz'], 7.8805, places=3)

    def test_both_given_must_agree(self):
        k = engine.stiffness_from_deflection(4.0, 20.0)
        engine.analyze(**OWN, k_n_per_m=k * 1.005)
        self.refused('conflict', **OWN, k_n_per_m=k * 1.05)

    def test_softer_is_lower_and_heavier_is_lower(self):
        self.assertLess(engine.natural_frequency_hz(5), engine.natural_frequency_hz(1))
        self.assertLess(engine.natural_frequency_from_stiffness_hz(1e5, 40),
                        engine.natural_frequency_from_stiffness_hz(1e5, 10))


class TransmissibilityTests(Case):
    def test_formula(self):
        for zeta in ZETAS:
            for r in (0.2, 0.9, 1.3, 2.0, 10.0):
                a = (2 * zeta * r) ** 2
                self.assertAlmostEqual(engine.transmissibility(r * 12, 12, zeta),
                                       math.sqrt((1 + a) / ((1 - r * r) ** 2 + a)), places=10)

    def test_crossover_is_zero_db_for_every_damping(self):
        for zeta in ZETAS:
            for natural in (3.0, 9.1, 45.5):
                share = engine.transmissibility(math.sqrt(2) * natural, natural, zeta)
                self.assertAlmostEqual(share, 1.0, places=9)
                self.assertAlmostEqual(engine.isolation_db(share), 0.0, places=8)

    def test_isolation_start(self):
        self.assertAlmostEqual(engine.isolation_start_hz(10.0), 14.1421356, places=6)

    def test_amplifies_at_resonance(self):
        for zeta in ZETAS[1:]:
            self.assertGreater(engine.transmissibility(20, 20, zeta), 1.0)
            self.assertAlmostEqual(engine.transmissibility(20, 20, zeta), math.sqrt(1 + 1 / (4 * zeta * zeta)))

    def test_amplifies_everywhere_below_the_crossover(self):
        for zeta in ZETAS:
            for step in range(1, 141):
                if step != 100 or zeta:
                    self.assertGreater(engine.transmissibility(step / 100 * 20, 20, zeta), 1.0)

    def test_isolates_everywhere_above_the_crossover(self):
        for zeta in ZETAS:
            shares = [engine.transmissibility(step / 100 * 20, 20, zeta) for step in range(142, 3000, 7)]
            self.assertLess(max(shares), 1.0)
            self.assertEqual(shares, sorted(shares, reverse=True))

    def test_static_load_is_transmitted_whole(self):
        self.assertAlmostEqual(engine.transmissibility(0.001, 10, 0.1), 1.0, places=6)

    def test_undamped_rolls_off_12_db_per_octave(self):
        change = engine.isolation_db(engine.transmissibility(800, 5, 0)) \
            - engine.isolation_db(engine.transmissibility(400, 5, 0))
        self.assertAlmostEqual(change, -12.04, places=1)

    def test_damping_lowers_the_peak_and_costs_isolation(self):
        self.assertLess(engine.transmissibility(10, 10, 0.3), engine.transmissibility(10, 10, 0.05))
        self.assertGreater(engine.transmissibility(50, 10, 0.3), engine.transmissibility(50, 10, 0.05))

    def test_undamped_resonance_is_infinite(self):
        self.assertEqual(engine.transmissibility(10, 10, 0), math.inf)

    def test_peak_frequency_is_the_maximum(self):
        for zeta in ZETAS[1:]:
            peak = engine.peak_frequency_hz(10, zeta)
            top = engine.transmissibility(peak, 10, zeta)
            self.assertLessEqual(peak, 10)
            for near in (0.98, 1.02):
                self.assertGreater(top, engine.transmissibility(peak * near, 10, zeta))

    def test_worst_in_band_against_a_scan(self):
        for low, high in ((3, 8), (5, 30), (12, 40), (20, 80)):
            for zeta in ZETAS[1:]:
                scan = max(engine.transmissibility(low + (high - low) * i / 2000, 10, zeta) for i in range(2001))
                self.assertAlmostEqual(engine.worst_in_band(low, high, 10, zeta)[1] / scan, 1, places=3)

    def test_table(self):
        rows = engine.analyze(FOAM)['transmissibility']
        self.assertEqual((rows[0]['freq_hz'], rows[-1]['freq_hz']), (18.0, 250.0))
        for row in rows:
            self.assertEqual(row['attenuation_db'], -row['isolation_db'])
            self.assertAlmostEqual(row['isolation_db'], 20 * math.log10(row['transmissibility']), places=1)
            self.assertEqual(row['zone'] == 'amplification', row['transmissibility'] > 1)

    def test_bad_arguments(self):
        for arguments in ((0, 10, 0.1), (10, 0, 0.1), (-1, 10, 0.1), (10, 10, -0.1), (10, 10, 2.01),
                          (math.nan, 10, 0.1), (10, True, 0.1)):
            self.refused(None, engine.transmissibility, *arguments)


class SizingTests(Case):
    def test_round_trip(self):
        for target in (0.5, 6.0, 10.0, 20.0, 40.0):
            for zeta in ZETAS:
                sizing = engine.size_isolator(target, 28.0, 30.0, zeta)
                level = engine.isolation_db(engine.transmissibility(28.0, sizing['f_n_max_hz'], zeta))
                self.assertAlmostEqual(level, -target, places=7)

    def test_round_trip_through_the_report(self):
        for target in (8.0, 10.0, 20.0):
            sizing = engine.size_isolator(target, 28.0, 30.0, 0.1)
            for mount in ({'delta_static_mm': sizing['delta_req_mm']}, {'k_n_per_m': sizing['k_max_n_per_m']}):
                report = engine.analyze(mass_kg=30.0, zeta=0.1, f_min_operating_hz=28.0, target_db=target, **mount)
                self.assertAlmostEqual(report['operating']['attenuation_db_at_f_min'], target, places=3)
                self.assertNotIn('target_missed', codes(report))

    def test_deflection_and_stiffness_agree(self):
        sizing = engine.size_isolator(10.0, 25.0, 32.0, 0.1)
        self.assertAlmostEqual(engine.stiffness_from_deflection(sizing['delta_req_mm'], 32.0) / sizing['k_max_n_per_m'],
                               1, places=9)

    def test_undamped_closed_form(self):
        # T = 1 / (r^2 - 1), so r^2 = 1 + 10^(target/20).
        self.assertAlmostEqual(engine.required_ratio(20.0, 0.0), math.sqrt(11))

    def test_ratio_is_above_the_crossover(self):
        for zeta in ZETAS:
            self.assertGreater(engine.required_ratio(0.1, zeta), math.sqrt(2))

    def test_more_isolation_lower_bass_or_more_damping_need_more_deflection(self):
        base = engine.size_isolator(10.0, 30.0, 20.0, 0.1)['delta_req_mm']
        for arguments in ((15.0, 30.0, 20.0, 0.1), (10.0, 20.0, 20.0, 0.1), (10.0, 30.0, 20.0, 0.3)):
            self.assertGreater(engine.size_isolator(*arguments)['delta_req_mm'], base)

    def test_deflection_does_not_depend_on_mass_but_stiffness_does(self):
        light, heavy = (engine.size_isolator(10.0, 30.0, mass, 0.1) for mass in (10.0, 40.0))
        self.assertAlmostEqual(light['delta_req_mm'], heavy['delta_req_mm'])
        self.assertAlmostEqual(light['k_max_n_per_m'] * 4, heavy['k_max_n_per_m'])

    def test_stiffer_misses_and_softer_reaches(self):
        needed = engine.size_isolator(10.0, 30.0, 20.0, 0.1)['delta_req_mm']
        for factor, missed in ((0.9, True), (1.1, False)):
            report = engine.analyze(**{**OWN, 'delta_static_mm': needed * factor})
            self.assertEqual('target_missed' in codes(report), missed)
            self.assertEqual(report['operating']['meets_10_db_at_f_min'], not missed)

    def test_per_mount_values(self):
        report = engine.analyze(GOOD, mounts=8)
        self.assertEqual(report['isolator']['load_per_mount_kg'], 4.0)
        self.assertAlmostEqual(report['sizing']['k_max_per_mount_n_per_m'] * 8, report['sizing']['k_max_n_per_m'],
                               places=2)

    def test_advice_follows_the_deflection(self):
        for target, word in ((10.0, 'elastomer'), (25.0, 'springs'), (60.0, 'Not practical')):
            self.assertIn(word, engine.analyze(**OWN, target_db=target)['sizing']['advice'])

    def test_bad_target(self):
        for target in (0, -10, 61, *NOT_NUMBERS):
            self.refused(None, target_db=target, **OWN)


class FamilyTests(Case):
    def test_all_families(self):
        self.assertEqual(set(engine.FAMILIES), {'sorbothane_50_duro', 'neoprene_pad', 'sylomer_elastomer',
                                                'steel_spring_mount', 'rigid_spikes', 'thin_eva_foam'})
        for name, family in engine.FAMILIES.items():
            report = engine.analyze(family=name, mass_kg=20.0, f_min_operating_hz=30.0)
            self.assertEqual(report['isolator']['delta_static_mm'], family['delta_static_mm'])
            self.assertEqual(report['isolator']['zeta'], family['zeta'])

    def test_order_of_the_defaults(self):
        level = {row['family']: row['isolation_db_at_f_min'] for row in engine.analyze(GOOD)['families_at_f_min']}
        self.assertLess(level['steel_spring_mount'], level['sylomer_elastomer'])
        self.assertLess(level['sylomer_elastomer'], level['neoprene_pad'])
        self.assertGreater(level['thin_eva_foam'], 0)
        self.assertGreater(level['rigid_spikes'], 0)

    def test_spikes_couple(self):
        self.assertIn('spikes_couple', codes(engine.analyze(GOOD, family='rigid_spikes')))

    def test_another_family_replaces_the_mount_of_the_preset(self):
        mount = engine.analyze(FOAM, family='steel_spring_mount')['isolator']
        self.assertEqual((mount['delta_static_mm'], mount['zeta'], mount['mass_kg']), (25.0, 0.01, 35.0))

    def test_stiffness_replaces_the_deflection_of_the_preset(self):
        self.assertAlmostEqual(engine.analyze(GOOD, k_n_per_m=32 * 9806.65)['isolator']['delta_static_mm'], 1.0)

    def test_spring_note(self):
        self.assertTrue(any('snubbers' in note for note in engine.analyze(GOOD, family='steel_spring_mount')['notes']))


class AmplificationTests(Case):
    def test_thin_foam_amplifies_40_to_60_hz(self):
        report = engine.analyze(FOAM)
        self.assertEqual(report['verdict'], 'fail')
        self.assertIn('thin_foam', codes(report))
        self.assertIn('amplification_in_band', codes(report))
        self.assertAlmostEqual(report['isolator']['f_n_hz'], 45.5, places=1)
        for freq in range(40, 61):
            self.assertGreater(engine.transmissibility(freq, report['isolator']['f_n_hz'], 0.1), 1.0)
        self.assertGreater(report['isolator']['peak_db'], 12)
        self.assertEqual(report['operating']['amplification_band_hz'], [30.0, report['isolator']['f_iso_start_hz']])

    def test_good_mounts_do_not_amplify(self):
        for name in (GOOD, MONITORS):
            report = engine.analyze(name)
            self.assertEqual((report['verdict'], report['findings']), ('pass', []))
            self.assertIsNone(report['operating']['amplification_band_hz'])
            self.assertTrue(report['operating']['meets_10_db_at_f_min'])

    def test_weak_isolation_is_a_warning(self):
        report = engine.analyze(RATTLING)
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('weak_isolation', codes(report))
        self.assertFalse(report['operating']['meets_10_db_at_f_min'])

    def test_band_ends_inside_the_amplification_zone(self):
        report = engine.analyze(FOAM, f_max_operating_hz=50.0)
        self.assertEqual(report['operating']['amplification_band_hz'], [30.0, 50.0])

    def test_foam_that_isolates_is_not_blamed(self):
        self.assertNotIn('thin_foam', codes(engine.analyze(FOAM, delta_static_mm=5.0)))

    def test_undamped_mount_at_its_resonance(self):
        natural = engine.natural_frequency_hz(1.0)
        report = engine.analyze(mass_kg=10.0, delta_static_mm=1.0, zeta=0.0, f_min_operating_hz=natural)
        self.assertIsNone(report['operating']['isolation_db_at_f_min'])
        json.dumps(report, allow_nan=False)
        self.assertIn('no limit', engine.format_report(report))


class RattleTests(Case):
    def test_modes_have_ranges_and_fixes(self):
        self.assertEqual(set(engine.RATTLE_MODES), {'workbench_top', 'steel_tool_cabinet', 'rollup_garage_door',
                                                    'shelving_rack'})
        for mode in engine.RATTLE_MODES.values():
            self.assertLess(*mode['range_hz'])
            self.assertTrue(mode['fix'])

    def test_all_modes_by_default(self):
        self.assertEqual([item['mode'] for item in engine.analyze(**OWN)['rattles']], list(engine.RATTLE_MODES))

    def test_amplified_bench_is_a_high_risk_with_a_cut(self):
        bench = rattle(engine.analyze(FOAM), 'workbench_top')
        self.assertEqual(bench['risk'], 'high')
        self.assertTrue(40 <= bench['notch']['freq_hz'] <= 60)
        self.assertTrue(bench['notch']['estimated'])
        self.assertLess(bench['notch']['gain_db'], 0)

    def test_found_rattles_get_a_cut_at_their_frequency(self):
        report = engine.analyze(RATTLING)
        for name, freq in (('rollup_garage_door', 38.0), ('steel_tool_cabinet', 92.0)):
            item = rattle(report, name)
            self.assertEqual((item['notch']['freq_hz'], item['notch']['estimated']), (freq, False))
            self.assertEqual(item['risk'], 'moderate')
            self.assertIn('air', item['message'])

    def test_no_cut_without_need(self):
        for name in (GOOD, MONITORS):
            report = engine.analyze(name)
            self.assertTrue(all(item['notch'] is None for item in report['rattles']))
            self.assertNotIn('Peaking', report['camilladsp_yaml'])

    def test_outside_the_band(self):
        report = engine.analyze(**{**OWN, 'f_min_operating_hz': 200.0, 'f_max_operating_hz': 300.0})
        self.assertEqual({item['risk'] for item in report['rattles']}, {'none'})
        self.assertIsNone(rattle(engine.analyze(GOOD, rattles={'shelving_rack': 95.0}), 'shelving_rack')['notch'])

    def test_estimates_at_one_place_become_one_cut(self):
        result = engine.dsp_config(FOAM)
        self.assertEqual([name for name in result['config']['filters'] if name.startswith('rattle')], ['rattle_cut_1'])
        self.assertIn('workbench_top, shelving_rack', result['yaml'])

    def test_a_found_frequency_wins_over_an_estimate(self):
        result = engine.dsp_config(FOAM, rattles={'workbench_top': None, 'shelving_rack': 47.0})
        self.assertEqual(result['config']['filters']['rattle_cut_1']['parameters']['freq'], 47.0)
        self.assertNotIn('rattle_cut_2', result['config']['filters'])

    def test_depth_and_q(self):
        values = engine.dsp_config(RATTLING, notch_gain_db=-7.5, notch_q=10)['config']['filters']['rattle_cut_1']
        self.assertEqual((values['parameters']['gain'], values['parameters']['q']), (-7.5, 10.0))

    def test_zero_depth_means_no_cut(self):
        self.assertNotIn('Peaking', engine.dsp_config(RATTLING, notch_gain_db=0.0)['yaml'])

    def test_bad_rattles(self):
        for value in ('workbench_top', ['car'], {'car': 40.0}, [['workbench_top']], {'workbench_top': 0.0}, 5,
                      {'workbench_top': math.nan}, {'workbench_top': True}, {'workbench_top': 251.0}):
            self.refused(None, engine.analyze, GOOD, rattles=value)


class SafetyTests(Case):
    def test_not_positive(self):
        for option in ('--mass-kg', '--delta-static-mm', '--k-n-per-m', '--f-min-operating-hz'):
            for value in (0.0, -1.0, -0.001):
                self.refused_everywhere(option, value)

    def test_zeta(self):
        for value in (-0.01, 2.01):
            self.refused_everywhere('--zeta', value)
        for value in (0.0, 2.0):
            engine.analyze(GOOD, zeta=value)

    def test_not_finite_not_a_number_and_booleans(self):
        for name in ('mass_kg', 'delta_static_mm', 'k_n_per_m', 'zeta', 'f_min_operating_hz', 'f_max_operating_hz',
                     'notch_gain_db', 'notch_q', 'limiter_dbfs', 'port_tuning_hz', 'subsonic_hz', 'sub_crossover_hz'):
            for value in NOT_NUMBERS:
                self.refused(None, engine.analyze, GOOD, **{name: value})

    def test_not_finite_by_command_line(self):
        for value in ('nan', 'inf', 'text', ''):
            for option in ('--mass-kg', '--delta-static-mm', '--zeta', '--f-min-operating-hz', '--limiter-dbfs'):
                status, out, err = call('--preset', GOOD, option, value)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_helpers_refuse_too(self):
        for function in (engine.natural_frequency_hz,):
            for value in (0, -1, *NOT_NUMBERS):
                self.refused(None, function, value)
        for function in (engine.natural_frequency_from_stiffness_hz, engine.stiffness_from_deflection,
                         engine.deflection_from_stiffness):
            for value in (0, -1, *NOT_NUMBERS):
                self.refused(None, function, value, 10.0)
                self.refused(None, function, 10.0, value)

    def test_rattle_boost(self):
        for value in (0.1, 3.0):
            self.refused_everywhere('--notch-gain-db', value, 'boost_refused')
        self.refused(None, engine.analyze, GOOD, notch_gain_db=-12.1)

    def test_eq_boost(self):
        self.refused('boost_refused', engine.analyze, GOOD, eq=[(50.0, 0.5)])
        self.refused('boost_refused', engine.dsp_config, GOOD, shelves=[(80.0, 0.01)])
        for arguments in (('--eq', '50:3'), ('--shelf', '80:0.5')):
            self.assertEqual(call('--preset', GOOD, *arguments, '--yaml')[:2], (2, ''))

    def test_shelf_q(self):
        engine.dsp_config(GOOD, shelves=[(80.0, -3.0, 0.7071)])
        for q in (0.7072, 1.0, 0.0):
            self.refused(None, engine.dsp_config, GOOD, shelves=[(80.0, -3.0, q)])
        self.assertEqual(call('--preset', GOOD, '--shelf', '80:-3:0.71')[0], 2)

    def test_notch_q(self):
        for value in (3.9, 10.1):
            self.refused_everywhere('--notch-q', value)
            self.refused(None, engine.analyze, GOOD, eq=[(50.0, -3.0, value)])

    def test_limiter(self):
        for value in (0.0, -0.09, -12.01, 3.0):
            self.refused_everywhere('--limiter-dbfs', value)
        for value in (-12.0, -0.1):
            self.assertEqual(engine.dsp_config(GOOD, limiter_dbfs=value)['config']['filters']['output_limiter']
                             ['parameters']['clip_limit'], value)

    def test_subsonic_floor(self):
        self.assertEqual(engine.subsonic_floor_hz(20.0), 18.0)
        self.assertAlmostEqual(engine.subsonic_floor_hz(40.0), 28.0)
        self.refused_everywhere('--subsonic-hz', 17.9, port_tuning_hz=20.0)
        self.refused_everywhere('--subsonic-hz', 27.9, port_tuning_hz=40.0)

    def test_subsonic_at_the_floor_survives_rounding(self):
        for tuning in (15.0, 25.7143, 28.0, 33.33333, 45.0, 99.99999):
            floor = engine.subsonic_floor_hz(tuning)
            for given in (None, floor):
                config = engine.dsp_config(GOOD, port_tuning_hz=tuning, subsonic_hz=given)['config']
                self.assertGreaterEqual(config['filters']['subsonic']['parameters']['freq'], floor)

    def test_subsonic_needs_a_tuning(self):
        self.refused('missing_field', engine.analyze, FOAM, subsonic_hz=20.0)

    def test_missing_and_unknown_values(self):
        for name in OWN:
            self.refused('missing_field', **{key: value for key, value in OWN.items() if key != name})
        self.refused('unknown_field', **OWN, volume=3)
        for name in ('family', 'layout'):
            for value in ('nothing', 5, ['stereo']):
                self.refused(None, **OWN, **{name: value})
        for value in ('nothing', 5, ['x']):
            self.refused(None, engine.analyze, value)

    def test_band_and_mounts(self):
        self.refused(None, **{**OWN, 'f_max_operating_hz': 30.0})
        for value in (0, 65, 4.0, True):
            self.refused(None, **OWN, mounts=value)

    def test_deflection_that_follows_must_be_sane(self):
        self.refused(None, mass_kg=1000.0, k_n_per_m=1.0, zeta=0.1, f_min_operating_hz=30.0)

    def test_malformed_filters(self):
        for value in (5, [5], [(50.0,)], [(50.0, -3.0, 5.0, 1.0)], [(50.0, -1.0)] * 11, [('a', -3.0)]):
            self.refused(None, engine.analyze, GOOD, eq=value)

    def test_crossover_only_with_a_sub(self):
        self.refused('conflict', engine.analyze, MONITORS, sub_crossover_hz=80.0)

    def test_unsafe_presets(self):
        self.refused(None, engine.analyze, 'unsafe_negative_mass')
        self.refused('boost_refused', engine.analyze, 'unsafe_positive_rattle_boost')
        for name in UNSAFE:
            for mode in ((), ('--json',), ('--yaml',)):
                done = cli('--preset', name, *mode)
                self.assertEqual(done.returncode, 2)
                self.assertTrue(done.stderr.startswith('error: '))
                self.assertNotIn('devices', done.stdout)


class ConfigurationTests(Case):
    def setUp(self):
        self.result = engine.dsp_config(GOOD)
        self.config = copy.deepcopy(self.result['config'])

    def unsafe(self):
        self.refused('unsafe_config', engine.check_bounds, self.config, (2,), 28.0)

    def test_the_configuration_itself_is_accepted(self):
        engine.check_bounds(self.config, (2,), 28.0)

    def test_every_output_ends_in_the_limiter(self):
        for name in SAFE:
            config = engine.dsp_config(name)['config']
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            self.assertEqual([step['channels'] for step in steps],
                             [[index] for index in range(config['devices']['playback']['channels'])])
            self.assertTrue(all(step['names'][-1] == 'output_limiter' for step in steps))

    def test_missing_limiter(self):
        self.config['pipeline'][-1]['names'].pop()
        self.unsafe()

    def test_limiter_not_last(self):
        self.config['pipeline'][-1]['names'].reverse()
        self.unsafe()

    def test_boost_and_other_filters(self):
        for item in (engine._biquad('Peaking', 50, 5, 1), engine._biquad('Lowshelf', 50, 0.8, -1),
                     {'type': 'Gain', 'parameters': {'gain': -1}}, {'type': 'Biquad'}, 5):
            self.config['filters']['extra'] = item
            self.unsafe()

    def test_low_or_missing_subsonic(self):
        self.config['filters']['subsonic']['parameters']['freq'] = 19.0
        self.unsafe()
        self.config['pipeline'][-1]['names'].remove('subsonic')
        self.unsafe()

    def test_loud_mixer(self):
        self.config['mixers']['layout']['mapping'][2]['sources'][0]['gain'] = 0.0
        self.unsafe()

    def test_ported_outputs(self):
        self.assertEqual(self.result['lint_options']['ported_sub_channels'], [2])
        self.assertEqual(engine.dsp_config(MONITORS)['lint_options']['ported_sub_channels'], [0, 1])
        self.assertNotIn('subsonic', engine.dsp_config(FOAM)['config']['filters'])

    def test_placeholder_devices(self):
        self.assertEqual(self.config['devices']['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')
        self.assertEqual(self.config['devices']['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')

    def test_linter_refusal_is_passed_on(self):
        original = dsp_linter.lint_dsp_config
        dsp_linter.lint_dsp_config = lambda *a, **k: {'verdict': 'pass', 'violations': [], 'warnings': ['odd']}
        try:
            self.refused('lint_failed', engine.dsp_config, GOOD)
        finally:
            dsp_linter.lint_dsp_config = original

    def test_analyze_has_the_same_configuration(self):
        for name in SAFE:
            report, result = engine.analyze(name), engine.dsp_config(name)
            self.assertEqual((report['camilladsp_config'], report['camilladsp_yaml']),
                             (result['config'], result['yaml']))


class CamillaTests(unittest.TestCase):
    """The YAML text, read back: dsp_linter and the real camilladsp --check."""

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        root = Path(cls.directory.name)
        vendor = ROOT / 'vendor/dsp'
        with tarfile.open(vendor / 'camilladsp-linux-amd64-v4.1.3.tar.gz') as archive:
            binary = archive.extractfile('camilladsp').read()
        package = (vendor / 'libasound2_1.2.8-1+b1_amd64.deb').read_bytes()
        assert package.startswith(b'!<arch>\n')
        offset, data = 8, None
        while offset < len(package):
            name = package[offset:offset + 16].decode().strip().rstrip('/')
            size = int(package[offset + 48:offset + 58])
            if name.startswith('data.tar'):
                data = package[offset + 60:offset + 60 + size]
            offset += 60 + size + size % 2
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            library = archive.extractfile('./usr/lib/x86_64-linux-gnu/libasound.so.2.0.0').read()
        assert hashlib.sha256(binary).hexdigest() == BINARY_SHA
        assert hashlib.sha256(library).hexdigest() == LIBRARY_SHA
        cls.binary = root / 'camilladsp'
        cls.binary.write_bytes(binary)
        cls.binary.chmod(0o700)
        (root / 'libasound.so.2').write_bytes(library)
        cls.environment = {**os.environ, 'LD_LIBRARY_PATH': str(root)}
        version = cls.run_binary('--version')
        assert version.returncode == 0 and version.stdout.startswith('CamillaDSP 4.1.3'), version

    @classmethod
    def run_binary(cls, *arguments):
        return subprocess.run([str(cls.binary), *arguments], env=cls.environment, capture_output=True, text=True,
                              timeout=60)

    def camilla(self, text):
        path = Path(self.directory.name) / 'config.yml'
        path.write_text(text)
        return self.run_binary('--check', str(path))

    def accept(self, text, options):
        parsed = YAML.parse_yaml(text)
        report = dsp_linter.lint_dsp_config(parsed, **options)
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        done = self.camilla(text)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return parsed

    def test_the_check_can_fail(self):
        self.assertNotEqual(self.camilla('devices: {}\n').returncode, 0)

    def test_every_safe_preset(self):
        self.assertEqual(len(SAFE), 4)
        for name in SAFE:
            with self.subTest(name):
                result = engine.dsp_config(name)
                self.assertEqual(self.accept(result['yaml'], result['lint_options']), result['config'])

    def test_presets_with_other_options(self):
        cuts = {'eq': [(18.0, -12.0, 10.0), (1000.0, 0.0, 4.0)], 'shelves': [(20.0, -12.0, 0.4), (500.0, -1.0, 0.7071)]}
        for name in SAFE:
            for options in (cuts, {'layout': 'stereo'}, {'layout': '2.1', 'sub_crossover_hz': 200.0},
                            {'port_tuning_hz': 45.0, 'limiter_dbfs': -12.0}, {'limiter_dbfs': -0.1, 'rattles': []},
                            {'family': 'rigid_spikes', 'notch_gain_db': -12.0}):
                with self.subTest(preset=name, **options):
                    result = engine.dsp_config(name, **options)
                    self.accept(result['yaml'], result['lint_options'])

    def test_every_cut_reaches_every_output(self):
        result = engine.dsp_config(RATTLING, eq=[(55.0, -2.0)], shelves=[(100.0, -3.0)])
        parsed = self.accept(result['yaml'], result['lint_options'])
        for step in parsed['pipeline'][1:]:
            self.assertEqual(step['names'][-5:], ['rattle_cut_1', 'rattle_cut_2', 'user_cut_1', 'user_shelf_1',
                                                  'output_limiter'])

    def test_no_gain_anywhere(self):
        for name in SAFE:
            for gain in re.findall(r'gain: (\S+)', engine.dsp_config(name)['yaml']):
                self.assertLessEqual(float(gain), 0.0)

    def test_yaml_of_the_command_line(self):
        for name in SAFE:
            done = cli('--preset', name, '--yaml')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.accept(done.stdout, engine.dsp_config(name)['lint_options'])


class CommandLineTests(Case):
    def test_safe_presets_exit_0(self):
        for name in SAFE:
            status, out, err = call('--preset', name)
            self.assertEqual((status, err), (0, ''))
            self.assertTrue(out.startswith('Verdict: '))

    def test_json(self):
        for name in SAFE:
            done = cli('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            report = json.loads(done.stdout, parse_constant=self.fail)
            self.assertEqual(report, engine.analyze(name))
            self.assertIs(report['applied'], False)
            self.assertIs(report['live_sound_changed'], False)
            self.assertEqual(report['dsp']['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_json_of_a_refusal(self):
        status, out, _ = call('--preset', 'unsafe_positive_rattle_boost', '--json')
        payload = json.loads(out)
        self.assertEqual((status, payload['refused'], payload['applied'], payload['code']),
                         (2, True, False, 'boost_refused'))

    def test_list_presets(self):
        status, out, _ = call('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(engine.PRESETS)))
        status, out, _ = call('--list-presets', '--json')
        self.assertEqual((status, set(json.loads(out))), (0, set(engine.PRESETS)))
        self.assertEqual(call('--list-presets', '--preset', GOOD)[0], 2)

    def test_own_values(self):
        status, out, _ = call('--mass-kg', '20', '--k-n-per-m', '49033.25', '--zeta', '0.1', '--f-min-operating-hz',
                              '30', '--rattle', 'workbench_top', '--rattle', 'shelving_rack=52', '--mounts', '6',
                              '--eq', '50:-3:5', '--shelf', '80:-2', '--layout', '2.1', '--json')
        report = json.loads(out)
        self.assertEqual((status, report['isolator']['delta_static_mm'], report['isolator']['mounts']), (0, 4.0, 6))
        self.assertEqual([item['found_hz'] for item in report['rattles']], [None, 52.0])
        self.assertIn('user_cut_1', report['camilladsp_config']['filters'])

    def test_overrides_of_a_preset(self):
        self.assertIn('Verdict: PASS', call('--preset', FOAM, '--family', 'sylomer_elastomer')[1])

    def test_wrong_arguments(self):
        for arguments in ((), ('--nothing',), ('--preset', 'x'), ('--preset', GOOD, '--json', '--yaml'),
                          ('--preset', GOOD, '--eq', 'a:b'), ('--preset', GOOD, '--eq', '5'), ('--mass', '5'),
                          ('--preset', GOOD, '--rattle', 'workbench_top=x'), ('--preset', GOOD, '--rattle', 'car'),
                          ('--preset', GOOD, '--mounts', '1.5'), ('--preset', GOOD, '--layout', 'x')):
            status, out, err = call(*arguments)
            self.assertEqual((status, out), (2, ''), arguments)
            self.assertTrue(err.startswith('error: '), err)

    def test_help(self):
        status, out, _ = call('--help')
        self.assertEqual(status, 0)
        for option in ('--preset', '--json', '--yaml', '--list-presets', '--mass-kg'):
            self.assertIn(option, out)

    def test_closed_pipe(self):
        for arguments in (('--preset', GOOD, '--json'), ('--help',)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = subprocess.run([sys.executable, '-m', MODULE, *arguments], cwd=ROOT, env=ENVIRONMENT,
                                      stdout=write, stderr=subprocess.PIPE, text=True, timeout=60)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (0, ''), arguments)


class RepositoryTests(unittest.TestCase):
    def test_standard_library_only_and_no_devices(self):
        names = set()
        for node in ast.walk(ast.parse(Path(engine.__file__).read_text())):
            if isinstance(node, ast.Import):
                names |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module)
        self.assertEqual(names, {'__future__', 'argparse', 'json', 'math', 'os', 'sys', 'garage_audio'})

    def test_presets_are_not_changed_by_a_call(self):
        before = copy.deepcopy(engine.PRESETS)
        for name in SAFE:
            engine.analyze(name, notch_gain_db=-6.0)
        self.assertEqual(engine.PRESETS, before)

    def test_every_console_block_of_the_guide(self):
        blocks = re.findall(r'^```console\n(.*?)^```$', DOC.read_text(), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for block in blocks:
            command, _, expected = block.partition('\n')
            with self.subTest(command):
                self.assertTrue(command.startswith(f'$ python3 -m {MODULE}'), command)
                done = subprocess.run([sys.executable, *shlex.split(command)[2:]], cwd=ROOT, env=ENVIRONMENT,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
                # A line of three dots stands for output that the guide leaves out.
                parts = expected.split('...\n')
                self.assertTrue(done.stdout.startswith(parts[0]), done.stdout)
                self.assertTrue(done.stdout.endswith(parts[-1]), done.stdout)
                position = 0
                for part in parts:
                    position = done.stdout.index(part, position) + len(part)
                if len(parts) == 1:
                    self.assertEqual(done.stdout, expected)


if __name__ == '__main__':
    unittest.main()
