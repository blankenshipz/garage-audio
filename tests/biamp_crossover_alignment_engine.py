"""Bi-amp crossover alignment engine. Synthetic, standard library only."""
import ast
import cmath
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import biamp_crossover_alignment_engine as xo
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = 'garage_audio.biamp_crossover_alignment_engine'
SAFE = [name for name in xo.PRESETS if not name.startswith('unsafe_')]
UNSAFE = [name for name in xo.PRESETS if name.startswith('unsafe_')]
PORTED = 'ported_15in_horn_high_sensitivity_pad'
DOC = ROOT / 'docs/biamp-crossover-alignment-engine.md'


def cli(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def run(*args):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = xo.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def read_yaml(text):
    """The block YAML that render_yaml writes, read by indentation and not with its code."""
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
    def refused(self, pattern, code=None, **values):
        with self.assertRaisesRegex(xo.CrossoverAlignmentError, pattern) as caught:
            xo.analyze(values)
        if code:
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(xo.CrossoverAlignmentError):
            xo.dsp_config(values)


class DelayTests(Case):
    def test_speed_of_sound_at_20_c(self):
        self.assertAlmostEqual(xo.speed_of_sound(20.0), 343.2146, 3)

    def test_speed_of_sound_at_0_c(self):
        self.assertEqual(xo.speed_of_sound(0.0), 331.3)

    def test_deep_horn_delays_the_woofer(self):
        report = xo.analyze({'woofer_z_offset_mm': 45, 'tweeter_z_offset_mm': 195})
        self.assertAlmostEqual(report['woofer_delay_ms'], 0.150 / 343.2146 * 1000, 5)
        self.assertEqual(report['tweeter_delay_ms'], 0.0)
        self.assertEqual(report['delta_z_mm'], 150.0)

    def test_flush_dome_delays_the_tweeter(self):
        report = xo.analyze({'woofer_z_offset_mm': 35, 'tweeter_z_offset_mm': 5})
        self.assertAlmostEqual(report['tweeter_delay_ms'], 0.030 / 343.2146 * 1000, 5)
        self.assertEqual(report['woofer_delay_ms'], 0.0)

    def test_equal_depth_needs_no_delay(self):
        report = xo.analyze({'woofer_z_offset_mm': 50, 'tweeter_z_offset_mm': 50})
        self.assertEqual((report['woofer_delay_ms'], report['tweeter_delay_ms']), (0.0, 0.0))

    def test_both_directions_are_symmetric(self):
        self.assertEqual(xo.alignment_delays_ms(10, 90, 340), xo.alignment_delays_ms(90, 10, 340)[::-1])

    def test_delays_stay_in_range_for_every_offset(self):
        for woofer in range(0, 401, 80):
            for tweeter in range(0, 401, 80):
                delays = xo.alignment_delays_ms(woofer, tweeter, xo.speed_of_sound(-10))
                self.assertTrue(all(0 <= delay <= 20 for delay in delays))
                self.assertEqual(min(delays), 0.0)

    def test_delay_above_20_ms_is_refused(self):
        with self.assertRaisesRegex(xo.CrossoverAlignmentError, 'delay'):
            xo.alignment_delays_ms(0, 10_000, 343)

    def test_cold_air_needs_a_longer_delay(self):
        cold, warm = (xo.analyze({'temperature_c': value})['woofer_delay_ms'] for value in (-10, 45))
        self.assertGreater(cold, warm)

    def test_delay_equalises_the_arrivals(self):
        for name in SAFE:
            report = xo.analyze(xo.preset_values(name))
            speed, inputs = report['speed_of_sound_mps'], report['inputs']
            self.assertAlmostEqual(inputs['woofer_z_offset_mm'] / speed + report['woofer_delay_ms'],
                                   inputs['tweeter_z_offset_mm'] / speed + report['tweeter_delay_ms'], 5)


class SummationTests(Case):
    def sums(self, topology, sign):
        return [xo.level_db(low + sign * high) for low, high in
                (xo.crossover_response(topology, freq, 1000) for freq in xo.sweep_hz(1000))]

    def test_lr2_is_flat_only_inverted(self):
        self.assertLess(max(map(abs, self.sums('LR2', -1))), 1e-9)
        self.assertEqual(min(self.sums('LR2', 1)), xo.LEVEL_FLOOR_DB)

    def test_lr4_is_flat_in_phase(self):
        self.assertLess(max(map(abs, self.sums('LR4', 1))), 1e-9)

    def test_lr8_is_flat_in_phase(self):
        self.assertLess(max(map(abs, self.sums('LR8', 1))), 1e-9)

    def test_lr4_and_lr8_cancel_inverted(self):
        for topology in ('LR4', 'LR8'):
            self.assertLess(min(self.sums(topology, -1)), -100)

    def test_every_branch_is_6_db_down_at_the_crossover(self):
        for topology in xo.TOPOLOGIES:
            for branch in xo.crossover_response(topology, 1500, 1500):
                self.assertAlmostEqual(abs(branch), 0.5, 12)

    def test_lr2_prototype(self):
        s = 0.7j
        low, high = xo.crossover_response('LR2', 700, 1000)
        self.assertAlmostEqual(low, 1 / (s + 1) ** 2, 12)
        self.assertAlmostEqual(high, s ** 2 / (s + 1) ** 2, 12)

    def test_lr4_prototype(self):
        s = 1.3j
        low, high = xo.crossover_response('LR4', 1300, 1000)
        section = s * s + math.sqrt(2) * s + 1
        self.assertAlmostEqual(low, 1 / section ** 2, 12)
        self.assertAlmostEqual(high, s ** 4 / section ** 2, 12)

    def test_slopes(self):
        for topology, order in xo.TOPOLOGIES.items():
            low, high = xo.crossover_response(topology, 100_000, 1000)
            self.assertAlmostEqual(xo.level_db(low), max(-20 * order * 2, -120), 1)
            self.assertAlmostEqual(xo.level_db(high), 0, 2)

    def test_sweep_range(self):
        sweep = xo.sweep_hz(1000)
        self.assertEqual((sweep[0], sweep[-1]), (250, 4000))
        self.assertIn(1000, sweep)
        self.assertEqual(sweep, sorted(sweep))

    def test_aligned_presets_are_flat(self):
        for name in SAFE:
            with self.subTest(name):
                report = xo.analyze(xo.preset_values(name))
                self.assertLess(report['aligned_ripple_db'], 0.001)
                self.assertAlmostEqual(report['aligned_level_at_crossover_db'], 0, 3)

    def test_deep_horn_dip_is_recovered(self):
        report = xo.analyze()
        self.assertGreater(report['unaligned_ripple_db'], 20)
        self.assertLess(report['unaligned_level_at_crossover_db'], -15)
        self.assertGreater(report['crossover_dip_recovered_db'], 20)

    def test_recovery_is_the_difference_of_the_ripples(self):
        report = xo.analyze(xo.preset_values(PORTED))
        self.assertAlmostEqual(report['crossover_dip_recovered_db'],
                               report['unaligned_ripple_db'] - report['aligned_ripple_db'], 5)

    def test_unaligned_level_matches_the_phase_formula(self):
        report = xo.analyze()
        phase = 2 * math.pi * 1200 * 0.150 / xo.speed_of_sound(20)
        self.assertAlmostEqual(report['unaligned_level_at_crossover_db'],
                               20 * math.log10(abs(math.cos(phase / 2))), 5)

    def test_equal_depth_recovers_nothing(self):
        report = xo.analyze({'woofer_z_offset_mm': 0, 'tweeter_z_offset_mm': 0})
        self.assertAlmostEqual(report['crossover_dip_recovered_db'], 0, 6)

    def test_flipped_polarity_makes_a_deep_null(self):
        for name in SAFE:
            self.assertLess(xo.analyze(xo.preset_values(name))['polarity_check_null_depth_db'], -60)

    def test_null_check_needs_the_alignment(self):
        inputs = xo.validate({'tweeter_z_offset_mm': 85})
        self.assertGreater(xo.level_db(xo.summed_response(inputs, 1200, polarity=-1)), -10)

    def test_polarity_is_inverted_only_for_lr2(self):
        self.assertEqual([xo.analyze({'topology': name})['tweeter_polarity'] for name in xo.TOPOLOGIES], [-1, 1, 1])

    def test_emitted_filters_sum_flat_with_the_acoustic_offset(self):
        # The digital filters of the configuration, by the linter's model, plus the lag of each driver.
        for name in SAFE:
            values = xo.preset_values(name)
            values.update(woofer_enclosure_type='sealed', woofer_fb_hz=None, woofer_subsonic_hpf_hz=None,
                          woofer_sensitivity_db=95, tweeter_sensitivity_db=95)
            corner, speed = values['crossover_hz'], xo.speed_of_sound(values['temperature_c'])
            points = [corner * 2 ** (step / 6) for step in range(-12, 7)]
            response = analyze_chain_response(xo.dsp_config(values), frequencies_hz=points)
            for index, freq in enumerate(points):
                total = 0
                for channel, depth in ((0, 'woofer_z_offset_mm'), (2, 'tweeter_z_offset_mm')):
                    row = response['channels'][channel]
                    total += cmath.rect(10 ** (row['magnitude_db'][index] / 20), math.radians(
                        row['phase_deg'][index]) - 2 * math.pi * freq * values[depth] / 1000 / speed)
                with self.subTest(name, freq=freq):
                    self.assertAlmostEqual(xo.level_db(total), 0, delta=0.05)


class LobingTests(Case):
    def test_wavelength_and_ratio(self):
        report = xo.analyze({'crossover_hz': 2000, 'driver_spacing_mm': 150})
        self.assertAlmostEqual(report['lambda_xo_mm'], 171.607, 2)
        self.assertAlmostEqual(report['spacing_ratio'], 150 / 171.6073, 5)

    def test_wide_spacing_warns(self):
        report = xo.analyze({'driver_spacing_mm': 400})
        self.assertGreater(report['spacing_ratio'], 1)
        self.assertIn('VERTICAL_COMB_LOBING_WARN', report['flags'])
        self.assertEqual(report['verdict'], 'warn')

    def test_close_spacing_does_not_warn(self):
        report = xo.analyze({'driver_spacing_mm': 200})
        self.assertNotIn('VERTICAL_COMB_LOBING_WARN', report['flags'])
        self.assertEqual(report['verdict'], 'pass')

    def test_warning_limit_is_one_wavelength(self):
        wavelength = xo.speed_of_sound(20) / 1200 * 1000
        for factor, warned in ((0.999, False), (1.001, True)):
            flags = xo.analyze({'driver_spacing_mm': wavelength * factor})['flags']
            self.assertEqual('VERTICAL_COMB_LOBING_WARN' in flags, warned)

    def test_tilt_angle(self):
        report = xo.analyze({'driver_spacing_mm': 300})
        self.assertAlmostEqual(report['unaligned_lobe_tilt_deg'], 30, 4)
        self.assertEqual(report['aligned_lobe_tilt_deg'], 0.0)

    def test_tilt_is_toward_the_late_driver(self):
        self.assertEqual(xo.analyze()['unaligned_lobe_tilt_toward'], 'tweeter')
        report = xo.analyze({'woofer_z_offset_mm': 60, 'tweeter_z_offset_mm': 10})
        self.assertEqual(report['unaligned_lobe_tilt_toward'], 'woofer')
        self.assertLess(report['unaligned_lobe_tilt_deg'], 0)

    def test_tilt_direction_has_equal_arrivals_by_geometry(self):
        report = xo.analyze()
        angle, far = math.radians(report['unaligned_lobe_tilt_deg']), 1e6
        listener = (far * math.cos(angle), far * math.sin(angle))
        # Tweeter above the woofer, 270 mm apart; the depth counts as a lag of 150 mm on the tweeter.
        self.assertAlmostEqual(math.dist(listener, (0, 135)) + 150, math.dist(listener, (0, -135)), 2)

    def test_tilt_is_clamped(self):
        report = xo.analyze({'tweeter_z_offset_mm': 400, 'woofer_z_offset_mm': 0, 'driver_spacing_mm': 100})
        self.assertEqual(report['unaligned_lobe_tilt_deg'], 90.0)
        self.assertTrue(report['unaligned_lobe_tilt_clamped'])

    def test_no_tilt_without_an_offset(self):
        report = xo.analyze({'woofer_z_offset_mm': 9, 'tweeter_z_offset_mm': 9})
        self.assertEqual((report['unaligned_lobe_tilt_deg'], report['unaligned_lobe_tilt_toward']), (0.0, 'none'))


class LevelTests(Case):
    def test_sensitive_horn_is_padded(self):
        report = xo.analyze({'woofer_sensitivity_db': 95, 'tweeter_sensitivity_db': 105})
        self.assertEqual((report['woofer_trim_db'], report['tweeter_pad_db']), (0.0, -10.0))
        self.assertEqual(report['sensitivity_delta_db'], 10.0)

    def test_sensitive_woofer_is_padded(self):
        report = xo.analyze({'woofer_sensitivity_db': 95, 'tweeter_sensitivity_db': 91.5})
        self.assertEqual((report['woofer_trim_db'], report['tweeter_pad_db']), (-3.5, 0.0))
        self.assertNotIn('TWEETER_PADDED_CUT_ONLY', report['flags'])

    def test_equal_sensitivity_needs_no_pad(self):
        self.assertEqual(xo.level_trims_db(90, 90), (0.0, 0.0))

    def test_no_combination_boosts(self):
        for woofer in range(80, 106, 5):
            for tweeter in range(80, 116, 5):
                trims = xo.level_trims_db(woofer, tweeter)
                self.assertLessEqual(max(trims), 0)
                self.assertAlmostEqual(woofer + trims[0], tweeter + trims[1])


class ProtectionTests(Case):
    def test_floor_is_800_hz_for_a_low_fs(self):
        self.assertEqual(xo.tweeter_hpf_floor_hz(350), 800)

    def test_floor_is_twice_fs(self):
        self.assertEqual(xo.tweeter_hpf_floor_hz(950), 1900)

    def test_crossover_on_the_floor_is_accepted(self):
        self.assertEqual(xo.analyze({'crossover_hz': 1900, 'tweeter_fs_hz': 950})['tweeter_hpf_hz'], 1900)
        self.assertEqual(xo.analyze({'crossover_hz': 800, 'tweeter_fs_hz': 400})['tweeter_hpf_hz'], 800)

    def test_crossover_below_twice_fs_is_refused(self):
        self.refused('2 x Fs', 'unsafe_tweeter_hpf', crossover_hz=1899, tweeter_fs_hz=950)

    def test_crossover_below_800_hz_is_refused(self):
        self.refused('crossover_hz', 'unsafe_tweeter_hpf', crossover_hz=799.9, tweeter_fs_hz=300)

    def test_crossover_above_the_range_is_refused(self):
        for value in (6000.1, 10_001, 20_000):
            self.refused('crossover_hz', crossover_hz=value)

    def test_every_unsafe_flag_is_refused(self):
        for name in xo.UNSAFE_FLAGS:
            with self.subTest(name):
                self.refused(name, 'unsafe_override', **{name: True})

    def test_unsafe_flags_must_be_bools(self):
        for value in (1, 0, 'false', None):
            self.refused('omit_tweeter_hpf', omit_tweeter_hpf=value)

    def test_false_flags_are_accepted(self):
        self.assertEqual(xo.analyze(dict.fromkeys(xo.UNSAFE_FLAGS, False))['verdict'], 'pass')

    def test_ported_default_subsonic(self):
        report = xo.analyze({'woofer_enclosure_type': 'ported', 'woofer_fb_hz': 40})
        self.assertEqual(report['woofer_subsonic_hpf_hz'], 30.0)

    def test_ported_default_subsonic_is_at_least_18_hz(self):
        report = xo.analyze({'woofer_enclosure_type': 'ported', 'woofer_fb_hz': 20})
        self.assertEqual(report['woofer_subsonic_hpf_hz'], 18.0)

    def test_low_subsonic_is_refused(self):
        self.refused('0.75 x Fb', 'unsafe_subsonic_hpf', woofer_enclosure_type='ported', woofer_fb_hz=40,
                     woofer_subsonic_hpf_hz=29.9)
        self.refused('woofer_subsonic_hpf_hz', woofer_enclosure_type='ported', woofer_fb_hz=20,
                     woofer_subsonic_hpf_hz=17.9)

    def test_ported_needs_its_tuning(self):
        self.refused('woofer_fb_hz', woofer_enclosure_type='ported')

    def test_sealed_has_no_tuning(self):
        self.refused('woofer_fb_hz', woofer_enclosure_type='sealed', woofer_fb_hz=40)


class InputTests(Case):
    def test_out_of_range_values_are_refused(self):
        for name, (low, high, _) in xo.LIMITS.items():
            for value in (low - 0.01, high + 0.01):
                with self.subTest(name, value=value):
                    self.refused(name, **{name: value})

    def test_non_numbers_are_refused(self):
        for name in xo.LIMITS:
            for value in (math.nan, math.inf, -math.inf, True, False, '100', [1]):
                with self.subTest(name, value=value):
                    self.refused(name, **{name: value})

    def test_missing_required_value_is_refused(self):
        self.refused('tweeter_fs_hz', tweeter_fs_hz=None)

    def test_limiter_bounds(self):
        for value in (-12.0, -0.1):
            self.assertEqual(xo.analyze({'limiter_db': value})['limiter_db'], value)
        for value in (-12.1, 0.0, 3.0):
            self.refused('limiter_db', limiter_db=value)

    def test_spacing_and_offsets_below_zero_are_refused(self):
        for value in (0, -10):
            self.refused('driver_spacing_mm', driver_spacing_mm=value)
        self.refused('woofer_z_offset_mm', woofer_z_offset_mm=-1)
        self.refused('tweeter_z_offset_mm', tweeter_z_offset_mm=-1)

    def test_unknown_topology_is_refused(self):
        for value in ('LR6', 'lr4', 4, None, ['LR4']):
            self.refused('topology', topology=value)

    def test_unknown_enclosure_is_refused(self):
        self.refused('woofer_enclosure_type', woofer_enclosure_type='horn')

    def test_unknown_field_is_refused(self):
        self.refused('unknown input', crossover=1200)

    def test_values_must_be_a_dict(self):
        with self.assertRaises(xo.CrossoverAlignmentError):
            xo.analyze([1])

    def test_input_is_not_changed(self):
        values = {'woofer_enclosure_type': 'ported', 'woofer_fb_hz': 40}
        xo.analyze(values)
        self.assertEqual(values, {'woofer_enclosure_type': 'ported', 'woofer_fb_hz': 40})


class PresetTests(Case):
    def test_required_presets_exist(self):
        for name in ('pa_12in_horn_lr4_aligned', 'bookshelf_6in_dome_lr4_aligned', 'two_way_lr2_inverted_polarity',
                     PORTED, 'unsafe_tweeter_hpf_below_800hz', 'unsafe_omit_tweeter_hpf',
                     'unsafe_positive_woofer_boost'):
            self.assertIn(name, xo.PRESETS)

    def test_unsafe_presets_are_refused(self):
        for name in UNSAFE:
            with self.subTest(name), self.assertRaises(xo.CrossoverAlignmentError):
                xo.analyze(xo.preset_values(name))

    def test_unknown_preset_is_refused(self):
        for name in ('nope', None, []):
            with self.assertRaises(xo.CrossoverAlignmentError):
                xo.preset_values(name)

    def test_safe_presets_are_locked_and_protected(self):
        for name in SAFE:
            flags = xo.analyze(xo.preset_values(name))['flags']
            self.assertIn('BIAMP_TIME_ALIGNED_PHASE_LOCKED', flags)
            self.assertIn('TWEETER_HPF_PROTECTION_VERIFIED', flags)

    def test_pa_flags(self):
        self.assertEqual(xo.analyze()['flags'], [
            'BIAMP_TIME_ALIGNED_PHASE_LOCKED', 'WOOFER_DELAYED_FOR_HORN_DEPTH', 'TWEETER_PADDED_CUT_ONLY',
            'TWEETER_HPF_PROTECTION_VERIFIED'])

    def test_lr2_flag(self):
        for name in SAFE:
            report = xo.analyze(xo.preset_values(name))
            self.assertEqual('LR2_TWEETER_POLARITY_INVERTED' in report['flags'],
                             report['inputs']['topology'] == 'LR2')

    def test_dome_does_not_delay_the_woofer(self):
        self.assertNotIn('WOOFER_DELAYED_FOR_HORN_DEPTH',
                         xo.analyze(xo.preset_values('bookshelf_6in_dome_lr4_aligned'))['flags'])


class ConfigTests(Case):
    def test_yaml_of_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name):
                values = xo.preset_values(name)
                config = read_yaml(xo.render_yaml(xo.dsp_config(values)))
                ported = {'ported_sub_channels': [0, 1], 'port_tuning_hz': values['woofer_fb_hz']} \
                    if values['woofer_fb_hz'] else {}
                lint = lint_dsp_config(config, speaker_mode='biamp', tweeter_channels=[2, 3], **ported)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_linter_passes_at_the_corners_of_the_inputs(self):
        for topology in xo.TOPOLOGIES:
            for corner, fs in ((800, 300), (6000, 2500)):
                for depth in (0, 1, 400):
                    values = {'topology': topology, 'crossover_hz': corner, 'tweeter_fs_hz': fs,
                              'tweeter_z_offset_mm': depth, 'limiter_db': -0.1}
                    with self.subTest(values):
                        self.assertEqual(xo.analyze(values)['lint'], {'verdict': 'pass', 'violations': [],
                                                                      'warnings': []})

    def test_yaml_round_trip(self):
        for name in SAFE:
            config = xo.dsp_config(xo.preset_values(name))
            self.assertEqual(read_yaml(xo.render_yaml(config)), config)

    def test_four_channels(self):
        config = xo.dsp_config()
        self.assertEqual(config['devices']['capture']['channels'], 2)
        self.assertEqual(config['devices']['playback']['channels'], 4)
        self.assertEqual([[source['channel'] for source in item['sources']]
                          for item in config['mixers']['biamp']['mapping']], [[0], [1], [0], [1]])
        self.assertEqual([step.get('channels') for step in config['pipeline']], [None, [0, 1], [2, 3]])

    def test_chain_order(self):
        steps = xo.dsp_config(xo.preset_values(PORTED))['pipeline']
        self.assertEqual(steps[1]['names'], ['woofer_subsonic_highpass', 'woofer_lowpass', 'woofer_delay',
                                             'woofer_level', 'woofer_limiter'])
        self.assertEqual(steps[2]['names'], ['tweeter_highpass', 'tweeter_delay', 'tweeter_level', 'tweeter_limiter'])

    def test_filters_match_the_topology(self):
        for topology, order in xo.TOPOLOGIES.items():
            filters = xo.dsp_config({'topology': topology})['filters']
            self.assertEqual(filters['woofer_lowpass']['parameters'],
                             {'type': 'LinkwitzRileyLowpass', 'freq': 1200.0, 'order': order})
            self.assertEqual(filters['tweeter_highpass']['parameters'],
                             {'type': 'LinkwitzRileyHighpass', 'freq': 1200.0, 'order': order})
            self.assertEqual(filters['tweeter_level']['parameters']['inverted'], topology == 'LR2')
            self.assertFalse(filters['woofer_level']['parameters']['inverted'])

    def test_config_has_the_reported_values(self):
        for name in SAFE:
            values = xo.preset_values(name)
            report, filters = xo.analyze(values), xo.dsp_config(values)['filters']
            for driver, trim in (('woofer', 'woofer_trim_db'), ('tweeter', 'tweeter_pad_db')):
                self.assertEqual(filters[f'{driver}_delay']['parameters']['delay'], report[f'{driver}_delay_ms'])
                self.assertEqual(filters[f'{driver}_level']['parameters']['gain'], report[trim])
                self.assertEqual(filters[f'{driver}_limiter']['parameters']['clip_limit'], report['limiter_db'])

    def test_gains_and_delays_are_safe(self):
        for name in SAFE:
            for item in xo.dsp_config(xo.preset_values(name))['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                self.assertTrue(0 <= item['parameters'].get('delay', 0) <= 20)

    def test_subsonic_only_when_wanted(self):
        self.assertNotIn('woofer_subsonic_highpass', xo.dsp_config()['filters'])
        filters = xo.dsp_config(xo.preset_values(PORTED))['filters']
        self.assertEqual(filters['woofer_subsonic_highpass']['parameters']['freq'], 35.0)


class CliTests(Case):
    def test_default_report(self):
        result = cli()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn(xo.DEFAULT_PRESET, result.stdout)

    def test_json(self):
        result = cli('--preset', PORTED, '--json')
        self.assertEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report['preset'], PORTED)
        self.assertFalse(report['applied'])
        for key in ('verdict', 'inputs', 'woofer_delay_ms', 'tweeter_delay_ms', 'unaligned_ripple_db',
                    'aligned_ripple_db', 'crossover_dip_recovered_db', 'polarity_check_null_depth_db', 'lambda_xo_mm',
                    'spacing_ratio', 'unaligned_lobe_tilt_deg', 'sensitivity_delta_db', 'tweeter_pad_db',
                    'woofer_trim_db', 'flags', 'lint'):
            self.assertIn(key, report)

    def test_list_presets(self):
        result = cli('--list-presets')
        self.assertEqual(result.returncode, 0)
        self.assertEqual([line.split()[0] for line in result.stdout.splitlines()], list(xo.PRESETS))

    def test_list_presets_json(self):
        self.assertEqual(list(json.loads(run('--list-presets', '--json')[1])), list(xo.PRESETS))

    def test_emit_yaml_prints_only_the_yaml(self):
        for name in SAFE:
            status, out, err = run('--preset', name, '--emit-yaml')
            self.assertEqual((status, err), (0, ''))
            self.assertEqual(read_yaml(out), xo.dsp_config(xo.preset_values(name)))

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            with self.subTest(name):
                result = cli('--preset', name, '--emit-yaml')
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn('refused', result.stderr)

    def test_unsafe_flags_exit_2(self):
        for name in xo.UNSAFE_FLAGS:
            with self.subTest(name):
                result = cli('--' + name.replace('_', '-'))
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertIn(name, result.stderr)

    def test_unsafe_numbers_exit_2(self):
        for args in (['--crossover-hz', '700'], ['--crossover-hz', '10001'], ['--crossover-hz', 'nan'],
                     ['--tweeter-fs-hz', '700'], ['--limiter-db', '0'], ['--limiter-db', '-13'],
                     ['--driver-spacing-mm', '0'], ['--woofer-z-offset-mm', '-1'], ['--tweeter-z-offset-mm', '-1'],
                     ['--topology', 'LR3'], ['--crossover-hz', 'text'], ['--preset', 'nope'],
                     ['--preset', PORTED, '--woofer-subsonic-hpf-hz', '30']):
            with self.subTest(args):
                status, out, err = run(*args)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err)

    def test_refusal_as_json(self):
        status, out, _ = run('--preset', 'unsafe_omit_tweeter_hpf', '--json')
        self.assertEqual(status, 2)
        self.assertEqual(json.loads(out)['error']['code'], 'unsafe_override')

    def test_overrides(self):
        report = json.loads(run('--topology', 'LR8', '--crossover-hz', '1500', '--limiter-db', '-3', '--json')[1])
        self.assertEqual((report['inputs']['topology'], report['tweeter_hpf_hz'], report['limiter_db']),
                         ('LR8', 1500.0, -3.0))
        self.assertEqual(report['overrides'], {'topology': 'LR8', 'crossover_hz': 1500.0, 'limiter_db': -3.0})

    def test_enclosure_overrides_replace_those_of_the_preset(self):
        sealed = json.loads(run('--preset', PORTED, '--woofer-enclosure-type', 'sealed', '--json')[1])
        self.assertIsNone(sealed['woofer_subsonic_hpf_hz'])
        tuned = json.loads(run('--preset', PORTED, '--woofer-fb-hz', '60', '--json')[1])
        self.assertEqual(tuned['woofer_subsonic_hpf_hz'], 45.0)

    def test_json_and_yaml_exclude_each_other(self):
        self.assertEqual(run('--json', '--emit-yaml')[0], 2)

    def test_warning_exits_0(self):
        status, out, _ = run('--preset', 'wide_spacing_lr8_lobing_warning')
        self.assertEqual(status, 0)
        self.assertIn('VERTICAL_COMB_LOBING_WARN', out)


class RepositoryTests(Case):
    def test_registered_in_the_runner(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', '') == 'TESTS')
        self.assertIn('biamp_crossover_alignment_engine.py', tests)
        at = tests.index('group_delay_advisor.py')
        self.assertEqual(tests[at:at + 3], ('group_delay_advisor.py', 'thermal_compression_advisor.py',
                                            'port_velocity_advisor.py'))

    def test_only_the_standard_library_is_imported(self):
        tree = ast.parse(Path(xo.__file__).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertTrue(all(item.name in sys.stdlib_module_names for item in node.names))
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual((node.level, node.module), (1, 'dsp_linter'))

    def test_documented_commands(self):
        text = DOC.read_text(encoding='utf-8')
        commands = re.findall(rf'<!-- exit (\d) -->\n```sh\npython3 -m {MODULE}([^\n]*)\n```(?:\n\n```text\n(.*?)```)?',
                              text, re.DOTALL)
        self.assertGreaterEqual(len(commands), 4)
        for status, arguments, output in commands:
            with self.subTest(arguments):
                found = run(*shlex.split(arguments))
                self.assertEqual(found[0], int(status))
                if output:
                    self.assertEqual(found[1] + found[2], output)

    def test_document_links_resolve(self):
        for target in re.findall(r'\]\(([^)#]+)[^)]*\)', DOC.read_text(encoding='utf-8')):
            if '://' not in target:
                self.assertTrue((DOC.parent / target).exists(), target)


if __name__ == '__main__':
    unittest.main()
