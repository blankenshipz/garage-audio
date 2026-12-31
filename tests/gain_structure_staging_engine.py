"""Tests of the gain structure staging engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import copy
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
from garage_audio import gain_structure_staging_engine as gain
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.gain_structure_staging_engine'
DOC = ROOT / 'docs' / 'gain-structure-staging-engine.md'
KNOB = 'balanced_4v_dac_pro_amp_knob_trim'
FIXED = 'hot_4v_dac_fixed_gain_consumer_amp_digital_trimmed'
HORN = 'high_eff_horn_noisy_pa_amp_hiss_warn'
WEAK = 'weak_1v_consumer_dac_pro_amp_underdriven'
SAFE = (KNOB, FIXED, HORN, WEAK)
UNSAFE = ('unsafe_allow_amp_input_clipping', 'unsafe_positive_digital_gain_boost')
# 200 W into 8 ohm are 40 V; 2 V in, so a gain of 20; DAC noise 20 uV, amplifier noise 40 V - 100 dB = 400 uV.
BASE = {'dac_max_output_vrms': 2.0, 'dac_dynamic_range_db': 100.0, 'amp_input_sensitivity_vrms': 2.0,
        'amp_rated_power_w': 200.0, 'amp_snr_db': 100.0, 'speaker_z_ohm': 8.0, 'speaker_sensitivity_db_1w1m': 87.0,
        'listening_distance_m': 2.0}


def analyze(**more):
    return gain.analyze(**{**BASE, **more})


def cli(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def strict(text):
    def refuse(name):
        raise AssertionError(f'{name} is not strict JSON')
    return json.loads(text, parse_constant=refuse)


class VoltageTests(unittest.TestCase):
    def test_full_power_voltage(self):
        self.assertAlmostEqual(analyze()['v_amp_max_vrms'], 40.0, places=12)

    def test_full_power_voltage_at_4_ohm(self):
        self.assertAlmostEqual(analyze(amp_rated_power_w=400, speaker_z_ohm=4)['v_amp_max_vrms'], 40.0, places=12)

    def test_voltage_gain_linear(self):
        self.assertAlmostEqual(analyze()['amp_voltage_gain_linear'], 20.0, places=12)

    def test_voltage_gain_db(self):
        self.assertAlmostEqual(analyze()['amp_voltage_gain_db'], 26.020599913, places=8)

    def test_voltage_gain_of_a_consumer_amp(self):
        # sqrt(800) / 0.775 = 36.4958
        self.assertAlmostEqual(gain.evaluate(FIXED)['amp_voltage_gain_db'], 31.244866, places=5)

    def test_no_excess_when_matched(self):
        self.assertEqual(analyze()['excess_dac_gain_db'], 0.0)

    def test_excess_of_twice_the_voltage(self):
        self.assertAlmostEqual(analyze(dac_max_output_vrms=4)['excess_dac_gain_db'], 6.020599913, places=8)

    def test_excess_of_4_v_into_1v4(self):
        self.assertAlmostEqual(gain.evaluate(KNOB)['excess_dac_gain_db'], 9.118639, places=5)

    def test_excess_of_4_v_into_0v775(self):
        self.assertAlmostEqual(gain.evaluate(FIXED)['excess_dac_gain_db'], 14.255166, places=5)

    def test_clip_point_is_minus_excess(self):
        for name in (KNOB, FIXED, HORN):
            found = gain.evaluate(name)
            self.assertEqual(found['amp_clip_point_dbfs'], -found['excess_dac_gain_db'])

    def test_no_clip_point_when_underdriven(self):
        self.assertIsNone(gain.evaluate(WEAK)['amp_clip_point_dbfs'])

    def test_no_clip_point_when_matched(self):
        self.assertIsNone(analyze()['amp_clip_point_dbfs'])

    def test_underdriven_power(self):
        found = analyze(dac_max_output_vrms=1)          # half the voltage is a quarter of the power
        self.assertAlmostEqual(found['max_reachable_power_w'], 50.0, places=9)
        self.assertAlmostEqual(found['unreached_headroom_db'], 6.020599913, places=8)

    def test_weak_preset_power(self):
        self.assertAlmostEqual(gain.evaluate(WEAK)['max_reachable_power_w'], 300 / 1.96, places=9)

    def test_reachable_power_is_never_above_the_rating(self):
        found = analyze(dac_max_output_vrms=8)
        self.assertEqual(found['max_reachable_power_w'], 200.0)
        self.assertEqual(found['unreached_headroom_db'], 0.0)


class NoiseTests(unittest.TestCase):
    def test_noise_voltages(self):
        found = analyze()
        self.assertAlmostEqual(found['v_noise_dac_vrms'], 20e-6, places=15)
        self.assertAlmostEqual(found['v_noise_amp_vrms'], 400e-6, places=15)

    def test_noise_adds_as_power(self):
        # 20 uV * 20 = 400 uV from the DAC, and 400 uV from the amplifier
        self.assertAlmostEqual(analyze()['v_noise_total_vrms'], 400e-6 * math.sqrt(2), places=15)

    def test_hiss_at_1m(self):
        # 3.2e-7 V^2 / 8 ohm = 4e-8 W = -73.9794 dB; 87 dB - 73.9794
        self.assertAlmostEqual(analyze()['hiss_spl_1m_db'], 13.0206, places=4)

    def test_hiss_at_2m(self):
        self.assertAlmostEqual(analyze()['hiss_spl_db'], 7.0, places=4)

    def test_only_amp_noise_matters_with_a_quiet_dac(self):
        self.assertAlmostEqual(analyze(dac_dynamic_range_db=150)['hiss_spl_1m_db'], 10.0104, places=3)

    def test_double_distance_is_6_db(self):
        near, far = analyze(listening_distance_m=2), analyze(listening_distance_m=4)
        self.assertAlmostEqual(near['hiss_spl_db'] - far['hiss_spl_db'], 6.0206, places=4)

    def test_closer_than_1m_counts_as_1m(self):
        found = analyze(listening_distance_m=0.5)
        self.assertEqual(found['hiss_spl_db'], found['hiss_spl_1m_db'])

    def test_sensitivity_adds_db_for_db(self):
        self.assertAlmostEqual(analyze(speaker_sensitivity_db_1w1m=104)['hiss_spl_db'], 24.0, places=4)

    def test_horn_hisses_and_bookshelf_does_not(self):
        chain = {'amp_snr_db': 90.0}
        horn = analyze(**chain, speaker_sensitivity_db_1w1m=104)
        shelf = analyze(**chain, speaker_sensitivity_db_1w1m=87)
        self.assertIn(gain.AUDIBLE_TWEETER_HISS_WARN, horn['flags'])
        self.assertNotIn(gain.AUDIBLE_TWEETER_HISS_WARN, shelf['flags'])

    def test_horn_preset_value(self):
        # DAC: 4 V - 110 dB = 12.649 uV * 45.175 = 571.4 uV; amplifier: 63.246 V - 90 dB = 2000 uV
        power = ((4 * 10 ** -5.5 * math.sqrt(4000) / 1.4) ** 2 + 4000 * 1e-9) / 8
        expected = 104 + 10 * math.log10(power) - 20 * math.log10(2.5)
        self.assertAlmostEqual(gain.evaluate(HORN)['hiss_spl_db'], expected, places=9)
        self.assertAlmostEqual(expected, 33.372, places=3)

    def test_knob_lowers_only_the_dac_noise(self):
        found = analyze(dac_max_output_vrms=4)
        # before: 40 uV * 20 = 800 uV; after the trim 400 uV, next to 400 uV of the amplifier
        self.assertAlmostEqual(found['hiss_spl_after_action_db'], 7.0, places=4)
        self.assertGreater(found['hiss_spl_db'], found['hiss_spl_after_action_db'])
        self.assertEqual(found['hiss_spl_after_action_db'], found['hiss_spl_after_action_fixed_dac_floor_db'])

    def test_digital_ceiling_reports_both_views_of_the_dac_noise(self):
        found = analyze(dac_max_output_vrms=4, amp_has_input_attenuator=False)
        self.assertAlmostEqual(found['hiss_spl_after_action_db'], 7.0, places=4)
        self.assertEqual(found['hiss_spl_after_action_fixed_dac_floor_db'], found['hiss_spl_db'])
        self.assertTrue(any('keeps its analog noise floor' in note for note in found['notes']))

    def test_hiss_flag_uses_the_untrimmed_value(self):
        found = analyze(dac_max_output_vrms=8, dac_dynamic_range_db=90, amp_snr_db=120, speaker_sensitivity_db_1w1m=97)
        self.assertGreater(found['hiss_spl_db'], 25)
        self.assertLess(found['hiss_spl_after_action_db'], 25)
        self.assertIn(gain.AUDIBLE_TWEETER_HISS_WARN, found['flags'])


class StagingTests(unittest.TestCase):
    def test_knob_first(self):
        found = gain.analyze(KNOB)
        self.assertIn(gain.ANALOG_ATTENUATOR_TRIM_RECOMMENDED, found['flags'])
        self.assertEqual(found['analog_attenuator_trim_db'], -found['excess_dac_gain_db'])
        self.assertEqual(found['digital_ceiling_trim_db'], 0.0)
        self.assertNotIn('digital_ceiling', found['config']['filters'])

    def test_digital_ceiling_without_a_knob(self):
        found = gain.analyze(FIXED)
        self.assertIn(gain.DIGITAL_CEILING_TRIM_APPLIED, found['flags'])
        self.assertEqual(found['digital_ceiling_trim_db'], -found['excess_dac_gain_db'])
        self.assertEqual(found['analog_attenuator_trim_db'], 0.0)
        self.assertEqual(found['config']['filters']['digital_ceiling']['parameters']['gain'],
                         found['digital_ceiling_trim_db'])
        self.assertEqual(found['residual_amp_overdrive_db'], 0.0)

    def test_digital_ceiling_is_capped_and_says_so(self):
        found = analyze(dac_max_output_vrms=15, amp_input_sensitivity_vrms=0.5, amp_has_input_attenuator=False)
        self.assertEqual(found['digital_ceiling_trim_db'], -18.0)
        self.assertAlmostEqual(found['residual_amp_overdrive_db'], 20 * math.log10(30) - 18, places=9)
        self.assertEqual(found['verdict'], 'warn')
        self.assertTrue(any('inline attenuator' in text for text in found['warnings']))

    def test_underdrive_is_never_boosted(self):
        for knob in (True, False):
            found = gain.analyze(WEAK, amp_has_input_attenuator=knob)
            self.assertIn(gain.DAC_UNDERDRIVES_AMP_HEADROOM_INFO, found['flags'])
            self.assertEqual(found['digital_ceiling_trim_db'], 0.0)
            self.assertNotIn('digital_ceiling', found['config']['filters'])

    def test_optimal(self):
        self.assertEqual(analyze()['flags'],
                         [gain.GAIN_STRUCTURE_OPTIMAL, gain.NO_POSITIVE_DIGITAL_BOOST_VERIFIED])

    def test_not_optimal_with_hiss(self):
        flags = analyze(amp_snr_db=80, speaker_sensitivity_db_1w1m=104)['flags']
        self.assertNotIn(gain.GAIN_STRUCTURE_OPTIMAL, flags)
        self.assertIn(gain.AUDIBLE_TWEETER_HISS_WARN, flags)

    def test_thresholds(self):
        for excess, flag in ((0.49, gain.GAIN_STRUCTURE_OPTIMAL), (0.51, gain.ANALOG_ATTENUATOR_TRIM_RECOMMENDED),
                             (-0.99, gain.GAIN_STRUCTURE_OPTIMAL), (-1.01, gain.DAC_UNDERDRIVES_AMP_HEADROOM_INFO)):
            with self.subTest(excess=excess):
                self.assertEqual(analyze(dac_max_output_vrms=2 * 10 ** (excess / 20))['flags'][0], flag)

    def test_small_excess_is_not_trimmed(self):
        found = analyze(dac_max_output_vrms=2 * 10 ** (0.4 / 20), amp_has_input_attenuator=False)
        self.assertEqual(found['digital_ceiling_trim_db'], 0.0)
        self.assertEqual(found['residual_amp_overdrive_db'], 0.0)       # the limiter at -1 dBFS covers it

    def test_no_boost_is_verified_for_every_safe_preset(self):
        for name in SAFE:
            self.assertIn(gain.NO_POSITIVE_DIGITAL_BOOST_VERIFIED, gain.analyze(name)['flags'])

    def test_out_of_nominal_is_noted(self):
        found = analyze(dac_max_output_vrms=18)
        self.assertTrue(any('dac_max_output_vrms' in note and 'nominal' in note for note in found['notes']))
        self.assertEqual(analyze()['notes'], [])


class ConfigTests(unittest.TestCase):
    def test_lint_is_clean_for_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                given = gain.validate_inputs(name)
                more = ({'ported_sub_channels': [0, 1], 'port_tuning_hz': given['fb_hz']}
                        if given['enclosure_type'] == 'ported' else {})
                found = lint_dsp_config(gain.build_camilladsp_config(name), speaker_mode='stereo', **more)
                self.assertEqual((found['verdict'], found['safe'], found['violations'], found['warnings']),
                                 ('pass', True, [], []))

    def test_no_gain_above_zero(self):
        for name in SAFE:
            for item, value in gain.emitted_gains_db(gain.build_camilladsp_config(name)).items():
                self.assertLessEqual(value, 0.0, (name, item))

    def test_limiter_is_last_on_both_channels(self):
        for name in SAFE:
            config = gain.build_camilladsp_config(name)
            self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
            for step in config['pipeline']:
                self.assertEqual(step['names'][-1], 'limiter')
                self.assertEqual(step['names'][0], 'subsonic_highpass')

    def test_limiter_level(self):
        for level in (-12.0, -3.5, -0.1):
            config = gain.build_camilladsp_config(**BASE, limiter_db=level)
            self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], level)

    def highpass(self, **more):
        config = gain.build_camilladsp_config(**{**BASE, **more})
        return config['filters']['subsonic_highpass']['parameters']['freq']

    def test_default_highpass(self):
        self.assertEqual(self.highpass(), 20.0)
        self.assertEqual(self.highpass(enclosure_type='sealed'), 20.0)

    def test_ported_highpass_follows_the_tuning(self):
        self.assertEqual(self.highpass(enclosure_type='ported', fb_hz=40), 30.0)
        self.assertEqual(self.highpass(enclosure_type='ported', fb_hz=20), 20.0)

    def test_ported_floor(self):
        self.assertEqual(gain.subsonic_floor_hz('ported', 40), 30.0)
        self.assertEqual(gain.subsonic_floor_hz('ported', 20), 18.0)
        self.assertEqual(gain.subsonic_floor_hz('sealed'), 18.0)
        self.assertEqual(self.highpass(enclosure_type='ported', fb_hz=40, sub_hpf_hz=30), 30.0)

    def test_tampered_config_is_refused(self):
        def boost(config):
            config['filters']['digital_ceiling']['parameters']['gain'] = 3.0

        def limiter_first(config):
            config['pipeline'][0]['names'].reverse()

        def hot_limiter(config):
            config['filters']['limiter']['parameters']['clip_limit'] = 0.0

        def low_highpass(config):
            config['filters']['subsonic_highpass']['parameters']['freq'] = 10.0

        def no_highpass(config):
            config['pipeline'][1]['names'].remove('subsonic_highpass')

        for change in (boost, limiter_first, hot_limiter, low_highpass, no_highpass):
            with self.subTest(change.__name__):
                config = copy.deepcopy(gain.build_camilladsp_config(FIXED))
                change(config)
                with self.assertRaises(gain.UnsafeGainStructureError):
                    gain.assert_config_safe(config)

    def test_yaml_reads_back_as_the_linted_dict(self):
        for name in SAFE:
            self.assertEqual(parse_emitted_yaml(gain.emit_camilladsp_yaml(name)), gain.build_camilladsp_config(name))

    def test_only_placeholder_devices(self):
        devices = gain.build_camilladsp_config(KNOB)['devices']
        self.assertEqual(devices['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')
        self.assertEqual(devices['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')


class RefusalTests(unittest.TestCase):
    def refused(self, **more):
        """Both the function and the command line refuse it."""
        with self.assertRaises(gain.GainStructureError):
            analyze(**more)
        args = []
        for key, value in {**BASE, **more}.items():
            option = '--' + key.replace('_', '-')
            args += [option] if value is True else [f'{option}={value}']
        done = cli(*args)
        self.assertEqual(done.returncode, 2, (more, done.stderr))
        self.assertEqual(done.stdout, '')
        self.assertIn(next(iter(more)), done.stderr)

    def test_amp_clipping(self):
        self.refused(allow_amp_input_clipping=True)

    def test_digital_boost(self):
        self.refused(positive_digital_gain_boost=True)

    def test_dac_zero(self):
        self.refused(dac_max_output_vrms=0)

    def test_dac_negative(self):
        self.refused(dac_max_output_vrms=-2)

    def test_dac_too_high(self):
        self.refused(dac_max_output_vrms=20.1)

    def test_amp_sensitivity_zero(self):
        self.refused(amp_input_sensitivity_vrms=0)

    def test_amp_sensitivity_too_high(self):
        self.refused(amp_input_sensitivity_vrms=10.1)

    def test_power_zero(self):
        self.refused(amp_rated_power_w=0)

    def test_power_too_high(self):
        self.refused(amp_rated_power_w=20001)

    def test_impedance_too_low(self):
        self.refused(speaker_z_ohm=1.4)

    def test_impedance_too_high(self):
        self.refused(speaker_z_ohm=33)

    def test_dynamic_range_too_low(self):
        self.refused(dac_dynamic_range_db=59)

    def test_dynamic_range_too_high(self):
        self.refused(dac_dynamic_range_db=151)

    def test_snr_too_low(self):
        self.refused(amp_snr_db=49)

    def test_snr_too_high(self):
        self.refused(amp_snr_db=141)

    def test_speaker_sensitivity_too_low(self):
        self.refused(speaker_sensitivity_db_1w1m=69)

    def test_speaker_sensitivity_too_high(self):
        self.refused(speaker_sensitivity_db_1w1m=126)

    def test_distance_zero(self):
        self.refused(listening_distance_m=0)

    def test_distance_too_far(self):
        self.refused(listening_distance_m=31)

    def test_limiter_too_high(self):
        self.refused(limiter_db=0.0)

    def test_limiter_too_low(self):
        self.refused(limiter_db=-12.1)

    def test_unknown_enclosure(self):
        self.refused(enclosure_type='bandpass')

    def test_ported_without_tuning(self):
        with self.assertRaisesRegex(gain.UnsafeGainStructureError, 'fb_hz'):
            analyze(enclosure_type='ported')
        self.assertEqual(cli('--enclosure-type', 'ported').returncode, 2)

    def test_ported_highpass_below_the_floor(self):
        self.refused(sub_hpf_hz=29.9, enclosure_type='ported', fb_hz=40)

    def test_highpass_below_18_hz(self):
        self.refused(sub_hpf_hz=17.9)

    def test_tuning_of_a_sealed_box(self):
        self.refused(fb_hz=40, enclosure_type='sealed')

    def test_nan_and_infinity_on_the_command_line(self):
        self.refused(dac_max_output_vrms=math.nan)
        self.refused(amp_snr_db=math.inf)

    def test_non_numbers_in_every_field(self):
        for field in (*gain.HARD_LIMITS, 'sub_hpf_hz', 'fb_hz'):
            for value in (math.nan, math.inf, -math.inf, True, False, '2', [2], 10 ** 400):
                with self.subTest(field=field, value=str(value)[:10]), self.assertRaises(gain.GainStructureError):
                    analyze(**{'enclosure_type': 'ported', 'fb_hz': 40, field: value})

    def test_flags_must_be_bools(self):
        for field in ('amp_has_input_attenuator', 'allow_amp_input_clipping', 'positive_digital_gain_boost'):
            for value in (0, 1, 'yes', None):
                with self.subTest(field=field, value=value), self.assertRaises(gain.GainStructureError):
                    analyze(**{field: value})

    def test_hard_limits_themselves_are_accepted(self):
        for field, limits in gain.HARD_LIMITS.items():
            for value in limits:
                with self.subTest(field=field, value=value):
                    self.assertTrue(analyze(**{field: value})['ok'])

    def test_missing_and_unknown_fields(self):
        with self.assertRaisesRegex(gain.GainStructureError, 'missing'):
            gain.analyze(dac_max_output_vrms=2)
        with self.assertRaisesRegex(gain.GainStructureError, 'unknown'):
            analyze(gain_db=3)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.assertRaises(gain.UnsafeGainStructureError):
                gain.analyze(name)
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertIn('never allowed', done.stderr)

    def test_unknown_preset(self):
        for name in ('nope', ['nope']):
            with self.assertRaises(gain.GainStructureError):
                gain.analyze(name)
        self.assertEqual(cli('--preset', 'nope').returncode, 2)


class CommandLineTests(unittest.TestCase):
    def test_default_preset(self):
        done = cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout.startswith(KNOB))

    def test_list_presets(self):
        done = cli('--list-presets')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split()[0] for line in done.stdout.splitlines()], [*SAFE, *UNSAFE])

    def test_list_presets_json(self):
        found = strict(cli('--list-presets', '--json').stdout)['presets']
        self.assertEqual([item['name'] for item in found if item['refused']], list(UNSAFE))

    def test_json_of_every_safe_preset(self):
        expected = {KNOB: gain.ANALOG_ATTENUATOR_TRIM_RECOMMENDED, FIXED: gain.DIGITAL_CEILING_TRIM_APPLIED,
                    HORN: gain.AUDIBLE_TWEETER_HISS_WARN, WEAK: gain.DAC_UNDERDRIVES_AMP_HEADROOM_INFO}
        for name, flag in expected.items():
            with self.subTest(name):
                done = cli('--preset', name, '--json')
                self.assertEqual(done.returncode, 0, done.stderr)
                found = strict(done.stdout)
                self.assertEqual(found, gain.analyze(name))
                self.assertIn(flag, found['flags'])
                self.assertEqual(found['lint'], {'verdict': 'pass', 'safe': True, 'violations': [], 'warnings': []})
                self.assertFalse(found['applied'])

    def test_json_refusal(self):
        done = cli('--limiter-db', '0', '--json')
        self.assertEqual(done.returncode, 2)
        self.assertEqual(strict(done.stdout)['error']['code'], 'unsafe_request')

    def test_emit_yaml(self):
        done = cli('--preset', FIXED, '--emit-yaml')
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout, gain.emit_camilladsp_yaml(FIXED))
        self.assertIn('digital_ceiling', done.stdout)

    def test_single_values_win_over_the_preset(self):
        found = strict(cli('--preset', KNOB, '--no-amp-has-input-attenuator', '--limiter-db', '-3', '--json').stdout)
        self.assertIn(gain.DIGITAL_CEILING_TRIM_APPLIED, found['flags'])
        self.assertEqual(found['inputs']['limiter_db'], -3.0)

    def test_replacing_a_ported_box_drops_its_tuning(self):
        found = gain.analyze(HORN, enclosure_type='sealed')
        self.assertIsNone(found['inputs']['fb_hz'])
        self.assertEqual(found['inputs']['sub_hpf_hz'], 20.0)


class RepositoryTests(unittest.TestCase):
    def test_registered_in_synthetic_tests(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('gain_structure_staging_engine.py', tests)
        self.assertEqual(tests.count('gain_structure_staging_engine.py'), 1)

    def test_presets_are_as_documented(self):
        self.assertEqual(tuple(gain.PRESETS), (*SAFE, *UNSAFE))
        text = DOC.read_text(encoding='utf-8')
        for name in (*gain.PRESETS, gain.GAIN_STRUCTURE_OPTIMAL, gain.ANALOG_ATTENUATOR_TRIM_RECOMMENDED,
                     gain.DIGITAL_CEILING_TRIM_APPLIED, gain.DAC_UNDERDRIVES_AMP_HEADROOM_INFO,
                     gain.AUDIBLE_TWEETER_HISS_WARN, gain.NO_POSITIVE_DIGITAL_BOOST_VERIFIED):
            self.assertIn(name, text)

    def test_doc_examples_are_verbatim(self):
        blocks = re.findall(r'<!-- exit (\d) -->\n```sh\n(.+?)\n```\n(?:\n```(?:text|yaml)\n(.+?)\n```)?',
                            DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for status, command, output in blocks:
            with self.subTest(command):
                words = shlex.split(command.replace('\\\n', ' '))
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(gain.main(words[3:]), int(status))
                if output:
                    self.assertEqual((out.getvalue() + err.getvalue()).strip(), output)


if __name__ == '__main__':
    unittest.main()
