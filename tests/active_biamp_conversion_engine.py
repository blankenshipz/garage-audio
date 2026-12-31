#!/usr/bin/env python3
"""Synthetic tests of the active bi-amp conversion engine: levels, delays, capacitor, refusals, YAML, CLI and docs.

Standard library only. No audio host, sound or network.
"""
import contextlib
import io
import itertools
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

from garage_audio import active_biamp_conversion_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.active_biamp_conversion_engine'
DOC = ROOT / 'docs' / 'active-biamp-conversion-engine.md'
SAFE = ('econowave_horn_18cm_offset_1600hz_lr4', 'bookshelf_dome_matched_amps_2200hz_lr4',
        'mismatched_pa_woofer_desktop_tweeter_amp', 'low_xo_high_fs_dome_resonance_warn')
UNSAFE = ('unsafe_crossover_550hz_below_floor', 'unsafe_positive_driver_boost')
BASE = {'woofer_sens_db_283v': 90.0, 'tweeter_sens_db_283v': 90.0, 'woofer_amp_gain_db': 26.0, 'tweeter_amp_gain_db': 26.0,
        'woofer_z_ohm': 8.0, 'tweeter_z_ohm': 8.0, 'tweeter_fs_hz': 700.0, 'crossover_hz': 2000.0,
        'crossover_slope': 'LR4', 'acoustic_offset_cm': 0.0}
# The strict reader for the same YAML writer; it raises for anything the writer should not emit.
parse_yaml = runpy.run_path(str(ROOT / 'tests' / 'active_speaker_biamp_alignment_engine.py'))['parse_yaml']


def analyze(**changes):
    return engine.analyze(BASE | changes)


def preset(name, **options):
    return engine.analyze(engine.preset_values(name), **options)


def cli(*args):
    """(exit status, stdout, stderr) in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = engine.main(list(args))
    return status, out.getvalue(), err.getvalue()


def lint(config):
    return lint_dsp_config(config, speaker_mode='biamp', tweeter_channels=[2, 3], tweeter_hpf_floor_hz=800.0)


class Case(unittest.TestCase):
    def refused(self, code=None, **changes):
        with self.assertRaises(engine.BiampConversionError) as caught:
            analyze(**changes)
        if code:
            self.assertEqual(caught.exception.code, code)
        self.assertNotIn('\n', caught.exception.message)

    def refused_by_cli(self, *args):
        status, out, err = cli('--json', *args)
        self.assertEqual(status, 2)
        payload = json.loads(out)
        self.assertIs(payload['ok'], False)
        self.assertTrue(payload['error']['message'])
        self.assertTrue(err.startswith('refused: '))


class Levels(Case):
    def test_cut_only_for_many_combinations(self):
        for ws, ts, wg, tg in itertools.product((60, 87.3, 96, 125), (60, 90.1, 108, 125), (0, 20, 32.7, 60), (0, 26, 60)):
            with self.subTest(ws=ws, ts=ts, wg=wg, tg=tg):
                report = analyze(woofer_sens_db_283v=ws, tweeter_sens_db_283v=ts, woofer_amp_gain_db=wg,
                                 tweeter_amp_gain_db=tg)
                woofer, tweeter = report['woofer_trim_db'], report['tweeter_trim_db']
                self.assertEqual(max(woofer, tweeter), 0.0)
                self.assertLessEqual(min(woofer, tweeter), 0.0)
                self.assertAlmostEqual(ws + wg + woofer, ts + tg + tweeter, places=8)

    def test_louder_tweeter_is_cut(self):
        report = analyze(tweeter_sens_db_283v=101.5)
        self.assertEqual((report['delta_db'], report['woofer_trim_db'], report['tweeter_trim_db']), (11.5, 0.0, -11.5))

    def test_louder_woofer_is_cut(self):
        report = analyze(woofer_sens_db_283v=97.0)
        self.assertEqual((report['delta_db'], report['woofer_trim_db'], report['tweeter_trim_db']), (-7.0, -7.0, 0.0))

    def test_equal_levels_need_no_trim(self):
        report = analyze()
        self.assertEqual((report['delta_db'], report['woofer_trim_db'], report['tweeter_trim_db']), (0.0, 0.0, 0.0))

    def test_amplifier_gain_counts_like_sensitivity(self):
        self.assertEqual(analyze(woofer_amp_gain_db=32.0)['woofer_trim_db'], -6.0)
        self.assertEqual(analyze(tweeter_amp_gain_db=32.0)['tweeter_trim_db'], -6.0)

    def test_gain_can_cancel_sensitivity(self):
        report = analyze(tweeter_sens_db_283v=100.0, woofer_amp_gain_db=36.0)
        self.assertEqual((report['woofer_trim_db'], report['tweeter_trim_db']), (0.0, 0.0))

    def test_float_noise_is_no_trim(self):
        self.assertNotEqual(90.1 + 26.2, 90.2 + 26.1 + 1e-13)
        report = analyze(woofer_sens_db_283v=90.1, woofer_amp_gain_db=26.2, tweeter_sens_db_283v=90.2 + 1e-13,
                         tweeter_amp_gain_db=26.1)
        self.assertEqual((report['woofer_trim_db'], report['tweeter_trim_db']), (0.0, 0.0))

    def test_no_negative_zero(self):
        for trim in engine.level_trims(90.0, 90.0) + engine.level_trims(80.0, 90.0)[:1]:
            self.assertEqual(math.copysign(1, trim), 1)

    def test_impedance_does_not_change_the_trim(self):
        self.assertEqual(analyze(woofer_z_ohm=4.0, tweeter_z_ohm=16.0)['tweeter_trim_db'], 0.0)


class Delays(Case):
    def test_formula(self):
        for offset, speed in itertools.product((-300, -18, -2.5, 0.1, 5, 18, 400), (331.3, 343.0, 350.0)):
            with self.subTest(offset=offset, speed=speed):
                report = analyze(acoustic_offset_cm=offset, speed_of_sound_m_s=speed)
                self.assertAlmostEqual(max(report['woofer_delay_ms'], report['tweeter_delay_ms']),
                                       abs(offset / 100) / speed * 1000, places=9)

    def test_tweeter_behind_delays_only_the_woofer(self):
        report = analyze(acoustic_offset_cm=18.0)
        self.assertAlmostEqual(report['woofer_delay_ms'], 0.524781, places=6)
        self.assertEqual(report['tweeter_delay_ms'], 0.0)

    def test_woofer_behind_delays_only_the_tweeter(self):
        report = analyze(acoustic_offset_cm=-18.0)
        self.assertAlmostEqual(report['tweeter_delay_ms'], 0.524781, places=6)
        self.assertEqual(report['woofer_delay_ms'], 0.0)

    def test_no_offset_no_delay(self):
        for offset in (0, 0.0, -0.0):
            report = analyze(acoustic_offset_cm=offset)
            self.assertEqual((report['woofer_delay_ms'], report['tweeter_delay_ms']), (0.0, 0.0))

    def test_always_inside_the_bounds(self):
        for offset in range(-680, 681, 40):
            report = analyze(acoustic_offset_cm=offset)
            for name in ('woofer_delay_ms', 'tweeter_delay_ms'):
                self.assertTrue(0.0 <= report[name] <= 20.0)

    def test_exactly_20_ms_is_accepted(self):
        for offset in (686, -686):
            report = engine.analyze(BASE | {'acoustic_offset_cm': offset}, include_yaml=True)
            self.assertEqual(max(report['woofer_delay_ms'], report['tweeter_delay_ms']), 20.0)

    def test_above_20_ms_is_refused(self):
        for offset in (686.1, -686.1, 1e308):
            self.refused('delay_out_of_range', acoustic_offset_cm=offset)

    def test_both_drivers_arrive_together(self):
        for offset in (-30.0, 18.0):
            report = analyze(acoustic_offset_cm=offset)
            self.assertAlmostEqual(report['woofer_delay_ms'], report['tweeter_delay_ms'] + offset / 100 / 343.0 * 1000)


class Capacitor(Case):
    def test_corner(self):
        for crossover, corner in ((800, 350), (874, 350), (875, 350), (876, 350.4), (1600, 640), (10000, 4000)):
            self.assertAlmostEqual(engine.protection_capacitor(8, crossover)['corner_hz'], corner)

    def test_capacitance(self):
        for impedance, crossover in itertools.product((2, 4, 6, 8, 16), (800, 1600, 2500, 10000)):
            with self.subTest(impedance=impedance, crossover=crossover):
                corner = max(350.0, 0.4 * crossover)
                self.assertAlmostEqual(engine.protection_capacitor(impedance, crossover)['capacitance_uf'],
                                       1e6 / (2 * math.pi * impedance * corner), places=9)

    def test_known_value(self):
        self.assertAlmostEqual(preset(SAFE[0])['protection_capacitor']['capacitance_uf'], 31.085, places=3)

    def test_uses_the_impedance_of_the_tweeter(self):
        found = [analyze(tweeter_z_ohm=z)['protection_capacitor']['capacitance_uf'] for z in (4.0, 8.0)]
        self.assertAlmostEqual(found[0], 2 * found[1])
        self.assertEqual(analyze(woofer_z_ohm=4.0)['protection_capacitor']['capacitance_uf'], found[1])

    def test_nearest_standard_value(self):
        for impedance, crossover in itertools.product((2, 3.2, 4, 6, 8, 16, 100), (800, 1500, 2200, 4100, 10000)):
            found = engine.protection_capacitor(impedance, crossover)
            standard = found['nearest_e12_uf']
            self.assertIn(round(standard / 10 ** math.floor(math.log10(standard) + 1e-9), 6), engine.E12)
            self.assertLess(abs(math.log(standard / found['capacitance_uf'])), math.log(1.12))
            self.assertAlmostEqual(found['nearest_e12_corner_hz'], 1e6 / (2 * math.pi * impedance * standard))

    def test_effect_at_the_crossover(self):
        found = engine.protection_capacitor(8, 2000)
        self.assertAlmostEqual(found['loss_at_crossover_db'], 0.6446, places=4)
        self.assertAlmostEqual(found['phase_lead_at_crossover_deg'], 21.801, places=3)

    def test_impedances_that_overflow_are_refused(self):
        for impedance in (1e-320, 1e308):
            self.refused('out_of_range', tweeter_z_ohm=impedance)


class Flags(Case):
    def test_tweeter_pad(self):
        flags = analyze(tweeter_sens_db_283v=93.0)['flags']
        self.assertIn('TWEETER_CUT_PAD_APPLIED', flags)
        self.assertNotIn('WOOFER_CUT_PAD_APPLIED', flags)

    def test_woofer_pad(self):
        flags = analyze(woofer_sens_db_283v=93.0)['flags']
        self.assertIn('WOOFER_CUT_PAD_APPLIED', flags)
        self.assertNotIn('TWEETER_CUT_PAD_APPLIED', flags)

    def test_plain_conversion(self):
        report = analyze()
        self.assertEqual(report['flags'], ['PROTECTION_CAP_RECOMMENDED', 'BIAMP_CONVERSION_SAFE'])
        self.assertEqual(report['warnings'], [])

    def test_horn_alignment_only_for_a_tweeter_behind(self):
        for offset, expected in ((18.0, True), (0.0, False), (-18.0, False)):
            self.assertEqual('HORN_TIME_ALIGNMENT_APPLIED' in analyze(acoustic_offset_cm=offset)['flags'], expected)

    def test_hiss_from_10_db(self):
        for sensitivity, expected in ((99.9, False), (100.0, True), (110.0, True)):
            self.assertEqual('HIGH_TWEETER_TRIM_HISS_BENEFIT' in analyze(tweeter_sens_db_283v=sensitivity)['flags'], expected)

    def test_no_hiss_flag_for_a_woofer_pad(self):
        self.assertNotIn('HIGH_TWEETER_TRIM_HISS_BENEFIT', analyze(woofer_sens_db_283v=110.0)['flags'])

    def test_resonance_below_twice(self):
        for resonance, expected in ((999.0, False), (1000.0, False), (1000.1, True), (3000.0, True)):
            self.assertEqual('TWEETER_RESONANCE_PROXIMITY_WARN' in analyze(tweeter_fs_hz=resonance)['flags'], expected)

    def test_warnings_have_a_flag_and_a_message(self):
        report = analyze(tweeter_sens_db_283v=110.0, tweeter_fs_hz=1500.0)
        self.assertEqual([item['flag'] for item in report['warnings']],
                         ['HIGH_TWEETER_TRIM_HISS_BENEFIT', 'TWEETER_RESONANCE_PROXIMITY_WARN'])
        self.assertIn('less gain', report['warnings'][0]['message'])
        self.assertIn('3000 Hz', report['warnings'][1]['message'])


class Refusals(Case):
    def range_of(self, name, accepted, refused):
        for value in accepted:
            with self.subTest(name=name, accepted=value):
                self.assertTrue(analyze(**{name: value})['ok'])
        for value in refused:
            with self.subTest(name=name, refused=value):
                self.refused('out_of_range', **{name: value})
                self.refused_by_cli(f"--{name.replace('_', '-')}={value}")

    def test_crossover(self):
        self.range_of('crossover_hz', (800, 800.0, 10000), (799.99, 550, 0, -2000, 10000.1))

    def test_woofer_sensitivity(self):
        self.range_of('woofer_sens_db_283v', (60, 125), (59.9, 125.1, -90))

    def test_tweeter_sensitivity(self):
        self.range_of('tweeter_sens_db_283v', (60, 125), (59.9, 125.1, -90))

    def test_woofer_gain(self):
        self.range_of('woofer_amp_gain_db', (0, 60), (-0.1, 60.1))

    def test_tweeter_gain(self):
        self.range_of('tweeter_amp_gain_db', (0, 60), (-0.1, 60.1))

    def test_woofer_impedance(self):
        self.range_of('woofer_z_ohm', (0.5, 16), (0, -8))

    def test_tweeter_impedance(self):
        self.range_of('tweeter_z_ohm', (0.5, 16), (0, -8))

    def test_resonance(self):
        self.range_of('tweeter_fs_hz', (1, 5000), (0, -700, 1e-320))

    def test_speed_of_sound(self):
        self.range_of('speed_of_sound_m_s', (300, 343), (0, -343))

    def test_limiter(self):
        self.range_of('limiter_db', (-12.0, -12, -1, -0.1), (-12.01, -0.09, 0, 3))

    def test_sample_rate(self):
        self.range_of('sample_rate_hz', (44100, 48000.0, 192000), (0, 8000, 48001, 384000))

    def test_delay_by_cli(self):
        self.refused_by_cli('--acoustic-offset-cm=687')
        self.refused_by_cli('--acoustic-offset-cm=-687')

    def test_slopes(self):
        for slope in ('LR2', 'LR4', 'BW4'):
            self.assertTrue(analyze(crossover_slope=slope)['ok'])
        for slope in ('LR8', 'BW2', 'lr4', '', None, 4, ['LR4']):
            self.refused('unknown_slope', crossover_slope=slope)
        self.refused_by_cli('--crossover-slope', 'LR8')

    def test_boost(self):
        for value in (True, 1, 0, 'false', None):
            self.refused('boost_refused', allow_positive_driver_boost=value)
        self.assertTrue(analyze(allow_positive_driver_boost=False)['ok'])
        self.refused_by_cli('--allow-positive-driver-boost')

    def test_what_is_not_a_finite_number(self):
        numbers = [name for name in engine.FIELDS if name not in ('crossover_slope', 'allow_positive_driver_boost')]
        self.assertEqual(len(numbers), 12)
        for name, value in itertools.product(numbers, (math.nan, math.inf, -math.inf, '8', None, True, [8], 10 ** 400)):
            with self.subTest(name=name, value=str(value)[:10]):
                self.refused('invalid_number', **{name: value})

    def test_not_finite_by_cli(self):
        for value in ('nan', 'inf', '-inf', 'loud'):
            self.refused_by_cli(f'--crossover-hz={value}')

    def test_missing_field(self):
        for name in BASE:
            with self.assertRaises(engine.BiampConversionError) as caught:
                engine.analyze({key: value for key, value in BASE.items() if key != name})
            self.assertEqual(caught.exception.code, 'missing_field')

    def test_unknown_field(self):
        self.refused('unknown_field', tweeter_boost_db=3)

    def test_input_that_is_no_dict(self):
        for value in (None, [], 'x'):
            with self.assertRaises(engine.BiampConversionError):
                engine.analyze(value)

    def test_unknown_preset(self):
        for name in ('nope', None, []):
            with self.assertRaises(engine.BiampConversionError):
                engine.preset_values(name)
        self.refused_by_cli('--preset', 'nope')

    def test_input_is_not_changed(self):
        values = dict(BASE)
        engine.analyze(values)
        self.assertEqual(values, BASE)


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)

    def test_econowave(self):
        report = preset(SAFE[0])
        self.assertEqual(report['inputs']['acoustic_offset_cm'], 18.0)
        self.assertEqual(report['tweeter_trim_db'], -12.0)
        self.assertGreater(report['woofer_delay_ms'], 0)
        self.assertIn('HORN_TIME_ALIGNMENT_APPLIED', report['flags'])

    def test_bookshelf(self):
        report = preset(SAFE[1])
        self.assertEqual(report['inputs']['woofer_amp_gain_db'], report['inputs']['tweeter_amp_gain_db'])
        self.assertGreater(report['tweeter_delay_ms'], 0)
        self.assertEqual(report['warnings'], [])

    def test_mismatched(self):
        self.assertEqual(preset(SAFE[2])['woofer_trim_db'], -18.0)

    def test_resonance(self):
        report = preset(SAFE[3])
        self.assertIn('TWEETER_RESONANCE_PROXIMITY_WARN', report['flags'])
        self.assertGreaterEqual(report['inputs']['crossover_hz'], 800)

    def test_unsafe(self):
        for name, code in zip(UNSAFE, ('out_of_range', 'boost_refused'), strict=True):
            with self.assertRaises(engine.BiampConversionError) as caught:
                preset(name)
            self.assertEqual(caught.exception.code, code)

    def test_values_are_a_copy(self):
        engine.preset_values(SAFE[0])['crossover_hz'] = 1.0
        self.assertEqual(engine.preset_values(SAFE[0])['crossover_hz'], 1600.0)


class Configuration(Case):
    def config(self, **changes):
        return engine.dsp_config(BASE | changes)

    def test_presets_pass_the_linter(self):
        for name in SAFE:
            with self.subTest(name=name):
                report = lint(parse_yaml(preset(name, include_yaml=True)['yaml']))
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_text_is_the_configuration(self):
        for name in SAFE:
            report = preset(name, include_yaml=True)
            self.assertEqual(parse_yaml(report['yaml']), report['config'])

    def test_corner_cases_pass_the_linter(self):
        for slope, crossover, offset, woofer, limiter, rate in itertools.product(
                engine.TOPOLOGIES, (800, 10000), (-686, 18), (60, 125), (-12.0, -0.1), (44100, 192000)):
            with self.subTest(slope=slope, crossover=crossover, offset=offset, woofer=woofer, limiter=limiter, rate=rate):
                report = lint(self.config(crossover_slope=slope, crossover_hz=crossover, acoustic_offset_cm=offset,
                                          woofer_sens_db_283v=woofer, limiter_db=limiter, sample_rate_hz=rate))
                self.assertEqual((report['violations'], report['warnings']), ([], []))

    def test_routing(self):
        config = self.config()
        self.assertEqual((config['devices']['capture']['channels'], config['devices']['playback']['channels']), (2, 4))
        self.assertEqual([(row['dest'], [(item['channel'], item['gain']) for item in row['sources']])
                          for row in config['mixers']['drivers']['mapping']],
                         [(0, [(0, 0.0)]), (1, [(1, 0.0)]), (2, [(0, 0.0)]), (3, [(1, 0.0)])])

    def test_pipeline(self):
        mixer, woofer, tweeter = self.config()['pipeline']
        self.assertEqual(mixer, {'type': 'Mixer', 'name': 'drivers'})
        self.assertEqual((woofer['channels'], woofer['names']),
                         ([0, 1], ['woofer_lowpass', 'woofer_trim', 'woofer_delay', 'limiter']))
        self.assertEqual((tweeter['channels'], tweeter['names']),
                         ([2, 3], ['tweeter_highpass', 'tweeter_trim', 'tweeter_delay', 'limiter']))

    def test_crossover_filters(self):
        for slope, family, order in (('LR2', 'LinkwitzRiley', 2), ('LR4', 'LinkwitzRiley', 4), ('BW4', 'Butterworth', 4)):
            filters = self.config(crossover_slope=slope)['filters']
            for name, kind in (('woofer_lowpass', 'Lowpass'), ('tweeter_highpass', 'Highpass')):
                self.assertEqual(filters[name], {'type': 'BiquadCombo', 'parameters': {
                    'type': family + kind, 'freq': 2000.0, 'order': order}})

    def test_trims_delays_and_limiter(self):
        filters = self.config(tweeter_sens_db_283v=101.0, acoustic_offset_cm=34.3, limiter_db=-3.0)['filters']
        self.assertEqual([filters[f'{name}_trim']['parameters']['gain'] for name in ('woofer', 'tweeter')], [0.0, -11.0])
        self.assertEqual([filters[f'{name}_delay']['parameters']['delay'] for name in ('woofer', 'tweeter')], [1.0, 0.0])
        self.assertEqual(filters['limiter'], {'type': 'Limiter', 'parameters': {'clip_limit': -3.0}})

    def test_only_lr2_inverts_the_tweeter(self):
        for slope in engine.TOPOLOGIES:
            filters = self.config(crossover_slope=slope)['filters']
            self.assertIs(filters['woofer_trim']['parameters']['inverted'], False)
            self.assertIs(filters['tweeter_trim']['parameters']['inverted'], slope == 'LR2')

    def test_drivers_add_up_at_the_crossover(self):
        """The polarity is right: Linkwitz-Riley is flat, Butterworth 3 dB up. A wrong one gives a null."""
        for slope, expected in (('LR2', 0.0), ('LR4', 0.0), ('BW4', 3.01)):
            outputs = analyze_chain_response(self.config(crossover_slope=slope), frequencies_hz=[2000.0])['channels']
            total = 0
            for index in (0, 2):
                row = outputs[index]
                total += 10 ** (row['magnitude_db'][0] / 20) * complex(
                    math.cos(math.radians(row['phase_deg'][0])), math.sin(math.radians(row['phase_deg'][0])))
            self.assertAlmostEqual(20 * math.log10(abs(total)), expected, places=1)

    def test_check_refuses_an_unsafe_configuration(self):
        for name, key, value in (('tweeter_highpass', 'freq', 500.0), ('tweeter_trim', 'gain', 3.0),
                                 ('limiter', 'clip_limit', 1.0), ('woofer_delay', 'delay', -1.0)):
            config = self.config()
            config['filters'][name]['parameters'][key] = value
            with self.subTest(name=name), self.assertRaises(engine.BiampConversionError) as caught:
                engine.check_config(config)
            self.assertEqual(caught.exception.code, 'unsafe_config')

    def test_yaml_only_on_request(self):
        report = analyze()
        self.assertNotIn('yaml', report)
        self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})


class CommandLine(Case):
    def test_safe_presets(self):
        for name in SAFE:
            status, out, err = cli('--preset', name)
            self.assertEqual((status, err), (0, ''))
            self.assertTrue(out.startswith(f'SAFE: {name}\n'))

    def test_unsafe_presets(self):
        for name in UNSAFE:
            self.refused_by_cli('--preset', name)

    def test_refusal_without_json(self):
        status, out, err = cli('--preset', UNSAFE[0])
        self.assertEqual((status, out), (2, ''))
        self.assertIn('800', err)

    def test_json(self):
        for name in SAFE:
            status, out, _ = cli('--preset', name, '--json')
            report = json.loads(out, parse_constant=self.fail)
            self.assertEqual((status, report['name'], report['ok']), (0, name, True))
            self.assertNotIn('yaml', report)

    def test_json_with_yaml(self):
        status, out, _ = cli('--json', '--emit-yaml')
        report = json.loads(out)
        self.assertEqual(status, 0)
        self.assertEqual(parse_yaml(report['yaml']), report['config'])

    def test_yaml(self):
        for name in SAFE:
            status, out, _ = cli('--preset', name, '--emit-yaml')
            self.assertEqual(status, 0)
            self.assertEqual(lint(parse_yaml(out))['verdict'], 'pass')

    def test_no_yaml_for_a_refusal(self):
        for name in UNSAFE:
            status, out, _ = cli('--preset', name, '--emit-yaml')
            self.assertEqual((status, out), (2, ''))

    def test_list_presets(self):
        status, out, _ = cli('--list-presets')
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()], [*SAFE, *UNSAFE])

    def test_list_presets_as_json(self):
        status, out, _ = cli('--list-presets', '--json')
        self.assertEqual(status, 0)
        self.assertEqual({row['name']: row['refused'] for row in json.loads(out)['presets']},
                         dict.fromkeys(SAFE, False) | dict.fromkeys(UNSAFE, True))

    def test_default_preset(self):
        self.assertEqual(cli(), cli('--preset', engine.DEFAULT_PRESET))

    def test_overrides(self):
        status, out, _ = cli('--json', '--woofer-sens-db-283v', '90', '--tweeter-sens-db-283v', '91', '--woofer-amp-gain-db',
                             '30', '--tweeter-amp-gain-db', '28', '--woofer-z-ohm', '4', '--tweeter-z-ohm', '6',
                             '--tweeter-fs-hz', '800', '--crossover-hz', '2400', '--crossover-slope', 'BW4',
                             '--acoustic-offset-cm', '-3', '--speed-of-sound-m-s', '340', '--limiter-db', '-2',
                             '--sample-rate-hz', '96000')
        report = json.loads(out)
        self.assertEqual(status, 0)
        self.assertEqual(list(report['inputs'].values()),
                         [90, 91, 30, 28, 4, 6, 800, 2400, 'BW4', -3, 340, -2, 96000, False])
        self.assertTrue(report['name'].endswith(' (changed)'))

    def test_usage_error(self):
        self.refused_by_cli('--nope')

    def test_as_a_process(self):
        for name, expected in ((SAFE[0], 0), (UNSAFE[0], 2), (UNSAFE[1], 2)):
            done = subprocess.run([sys.executable, '-m', MODULE, '--preset', name, '--json'], cwd=ROOT, capture_output=True,
                                  text=True, timeout=60)
            self.assertEqual(done.returncode, expected)
            self.assertIs(json.loads(done.stdout)['ok'], expected == 0)


class Repository(Case):
    def test_registered(self):
        self.assertIn('active_biamp_conversion_engine.py',
                      runpy.run_path(str(ROOT / 'scripts' / 'run-synthetic-tests'))['TESTS'])

    def test_examples_in_the_guide(self):
        """Every console example is real output. A line of '...' stands for lines that were left out."""
        blocks = re.findall(r'```console\n\$ python3 -m (\S+)([^\n]*)\n(.*?)```', DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for module, arguments, shown in blocks:
            with self.subTest(arguments=arguments):
                self.assertEqual(module, MODULE)
                status, out, err = cli(*shlex.split(arguments))
                self.assertEqual(status, 2 if err else 0)
                pattern = '(?:.*\n)*'.join(map(re.escape, re.split(r'^\.\.\.\n', shown, flags=re.M)))
                self.assertIsNotNone(re.fullmatch(pattern, out + err), out + err)


if __name__ == '__main__':
    unittest.main()
