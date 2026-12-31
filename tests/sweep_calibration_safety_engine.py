"""Tests of garage_audio.sweep_calibration_safety_engine. Synthetic: no device, no network, no audio.

The CamillaDSP check unpacks the vendored 4.1.3 binary and libasound into a temporary directory and fails, never
skips, if that cannot run.
"""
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
from garage_audio import sweep_advisor  # noqa: E402
from garage_audio import sweep_calibration_safety_engine as engine  # noqa: E402

_SPEC = importlib.util.spec_from_file_location('scs_yaml_reader', ROOT / 'examples/dsp-linter/lint_dsp_config.py')
YAML = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(YAML)

MODULE = 'garage_audio.sweep_calibration_safety_engine'
DOC = ROOT / 'docs/sweep-calibration-safety-engine.md'
BINARY_SHA = 'e69090287d9af87eeb5720d59cf8ebf8cab1ed3adbe24de1dd60b66a47f5385b'
LIBRARY_SHA = '9dabddc79cc29b4f69058ac7d94ac11e82a4d6d8cc8c9148cb8377705790c7ea'
ENVIRONMENT = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1', 'COLUMNS': '100'}

FULL, SUB, TWEETER, NOISY, IDENTIFY = SAFE = (
    'full_range_quiet_garage_5s', 'ported_sub_sweep_22hz_to_200hz', 'biamp_tweeter_sweep_1200hz_to_20khz',
    'noisy_shop_hvac_multi_avg', 'channel_identify_pink_tone')
UNSAFE = {'unsafe_sweep_above_minus12_dbfs': 'sweep_ceiling', 'unsafe_identify_above_minus20_dbfs': 'identify_ceiling',
          'unsafe_tweeter_sweep_below_800hz': 'tweeter_floor'}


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
    return [item['code'] for item in report['warnings']]


class Case(unittest.TestCase):
    def refused(self, code, function, *arguments, **values):
        with self.assertRaises(engine.SweepSafetyError) as caught:
            function(*arguments, **values)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        return caught.exception.message

    def refused_cli(self, *arguments):
        status, out, err = call(*arguments)
        self.assertEqual((status, out), (2, ''), arguments)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')


class FarinaTests(Case):
    def test_sweep_constant(self):
        for duration, start, end in ((5, 20, 20000), (10, 22, 200), (3, 1200, 20000)):
            self.assertAlmostEqual(engine.sweep_constant(duration, start, end), duration / math.log(end / start))

    def test_known_value(self):
        self.assertAlmostEqual(engine.sweep_constant(5, 20, 20000), 0.723824, places=6)

    def test_plan_reports_the_constant(self):
        self.assertAlmostEqual(engine.plan(FULL)['farina']['sweep_constant_s'], 5 / math.log(1000), places=6)

    def test_frequency_at_both_ends(self):
        self.assertAlmostEqual(engine.instantaneous_frequency(0, 5, 20, 20000), 20)
        self.assertAlmostEqual(engine.instantaneous_frequency(5, 5, 20, 20000), 20000, places=6)

    def test_frequency_is_the_geometric_mean_halfway(self):
        self.assertAlmostEqual(engine.instantaneous_frequency(2.5, 5, 20, 20000), math.sqrt(20 * 20000))

    def test_frequency_grows_by_e_in_one_constant(self):
        constant = engine.sweep_constant(5, 20, 20000)
        self.assertAlmostEqual(engine.instantaneous_frequency(constant, 5, 20, 20000), 20 * math.e)

    def test_frequency_outside_the_sweep(self):
        for time in (-0.1, 5.1, math.nan):
            self.refused('invalid_argument', engine.instantaneous_frequency, time, 5, 20, 20000)

    def test_harmonic_lead(self):
        constant = 5 / math.log(1000)
        for order in (2, 3, 4, 5):
            self.assertAlmostEqual(engine.harmonic_lead_s(order, 5, 20, 20000), constant * math.log(order))

    def test_fundamental_has_no_lead(self):
        self.assertEqual(engine.harmonic_lead_s(1, 5, 20, 20000), 0)

    def test_harmonic_lead_is_when_the_sweep_is_k_times_higher(self):
        # The k-th harmonic at time t has the frequency that the sweep reaches lead_k later.
        for order in (2, 3, 4, 5):
            lead = engine.harmonic_lead_s(order, 5, 20, 20000)
            self.assertAlmostEqual(engine.instantaneous_frequency(1 + lead, 5, 20, 20000),
                                   order * engine.instantaneous_frequency(1, 5, 20, 20000))

    def test_plan_lists_the_harmonics(self):
        for name in (FULL, SUB, TWEETER, NOISY):
            report = engine.plan(name)
            given = report['inputs']
            constant = given['duration_s'] / math.log(given['f2_hz'] / given['f1_hz'])
            self.assertEqual([item['order'] for item in report['farina']['harmonics']], [2, 3, 4, 5])
            for item in report['farina']['harmonics']:
                self.assertAlmostEqual(item['lead_s'], constant * math.log(item['order']), places=5)

    def test_invalid_order(self):
        for order in (0, 2.0, True, 101):
            self.refused('invalid_argument', engine.harmonic_lead_s, order, 5, 20, 20000)

    def test_helper_refuses_a_falling_sweep(self):
        self.refused('sweep_range', engine.sweep_constant, 5, 200, 20)

    def test_overlap_with_a_live_room_warns(self):
        report = engine.plan(FULL, rt60_s=1.2)
        self.assertEqual(codes(report), ['harmonic_overlap'])
        self.assertFalse(report['farina']['harmonics'][0]['separated_from_linear_ir'])

    def test_minimum_duration_is_what_clears_the_second_harmonic(self):
        shortest = engine.plan(FULL, rt60_s=1.2)['farina']['min_duration_h2_clear_s']
        self.assertAlmostEqual(shortest, 1.2 * math.log(1000) / math.log(2), places=3)
        self.assertEqual(codes(engine.plan(FULL, rt60_s=1.2, duration_s=shortest + 0.01)), [])
        self.assertEqual(codes(engine.plan(FULL, rt60_s=1.2, duration_s=shortest - 0.01)), ['harmonic_overlap'])

    def test_h2_h3_gap(self):
        farina = engine.plan(FULL)['farina']
        self.assertAlmostEqual(farina['h2_h3_gap_s'], 5 / math.log(1000) * math.log(1.5), places=5)
        self.assertFalse(farina['h2_h3_separated'])
        self.assertTrue(engine.plan(FULL, duration_s=farina['min_duration_h2_h3_clear_s'] + 0.01)
                        ['farina']['h2_h3_separated'])

    def test_tail_level(self):
        second = engine.plan(FULL, rt60_s=1.0)['farina']['harmonics'][0]
        self.assertAlmostEqual(second['tail_at_linear_ir_db'], -60 * second['lead_s'], delta=0.01)


class SnrTests(Case):
    def test_level_at_the_microphone(self):
        report = engine.plan(sensitivity_db=90.0, amp_watts=100.0, level_dbfs=-20.0, mic_distance_m=2.0)
        self.assertAlmostEqual(report['microphone']['rms_spl_db'], 90 + 20 - 20 - 20 * math.log10(2), places=3)

    def test_inverse_square(self):
        near, far = (engine.plan(FULL, mic_distance_m=d)['microphone']['rms_spl_db'] for d in (1.0, 2.0))
        self.assertAlmostEqual(near - far, 6.0206, places=3)

    def test_sine_and_pink_crest(self):
        sine = engine.plan(FULL)['microphone']
        self.assertAlmostEqual(sine['peak_spl_db'] - sine['rms_spl_db'], 3.0103, places=3)
        pink = engine.plan(IDENTIFY)['microphone']
        self.assertAlmostEqual(pink['peak_spl_db'] - pink['rms_spl_db'], 12.0, places=3)

    def test_processing_gains(self):
        snr = engine.plan(FULL)['snr']
        self.assertAlmostEqual(snr['duration_gain_db'], 10 * math.log10(5), places=3)
        self.assertAlmostEqual(snr['time_bandwidth_gain_db'], 10 * math.log10(5 * 19980), places=3)

    def test_single_sweep_and_ideal_snr(self):
        report = engine.plan(NOISY)
        snr = report['snr']
        base = report['microphone']['rms_spl_db'] - 48
        self.assertAlmostEqual(snr['signal_over_ambient_db'], base, places=3)
        self.assertAlmostEqual(snr['single_sweep_snr_db'], base + 10, places=3)
        self.assertAlmostEqual(snr['effective_snr_db'], base + 10 + 10 * math.log10(4), places=3)
        self.assertAlmostEqual(snr['ideal_ir_peak_to_noise_db'],
                               base + 10 * math.log10(10 * 19980) + 10 * math.log10(4), places=3)

    def test_agrees_with_the_sweep_advisor(self):
        report = engine.plan(NOISY)
        other = sweep_advisor.plan_measurement_sweep({
            'mode': 'measurement', 'sweep_level_dbfs': -22.0, 'sample_rate_hz': 48000, 'sweep_length_samples': 480000,
            'averages': 4, 'ambient_noise_dba': 48.0, 'expected_spl_at_mic_dba': report['microphone']['rms_spl_db'],
            'sub_low_hz': 20.0, 'high_hz': 20000.0})
        self.assertAlmostEqual(other['effective_snr_db'], report['snr']['effective_snr_db'], places=3)

    def test_ambient_noise_lowers_the_snr_one_to_one(self):
        quiet, fridge, street = (engine.plan(FULL, ambient_dba=a)['snr']['single_sweep_snr_db'] for a in (36., 48., 58.))
        self.assertAlmostEqual(quiet - fridge, 12, places=3)
        self.assertAlmostEqual(fridge - street, 10, places=3)

    def test_three_db_per_doubling(self):
        for count in (1, 2, 4, 8, 16, 32):
            self.assertAlmostEqual(engine.averaging_gain_db(2 * count) - engine.averaging_gain_db(count), 3.0103, places=4)

    def test_averaging_in_the_plan(self):
        two, four = (engine.plan(NOISY, averages=n)['snr']['effective_snr_db'] for n in (2, 4))
        self.assertAlmostEqual(four - two, 3.0103, places=3)

    def test_recommended_averages(self):
        for snr, wanted in ((60, 1), (35, 1), (34.99, 2), (32, 2), (31.9, 4), (29, 4), (20, 32), (17, 64), (-50, 64)):
            self.assertEqual(engine.recommended_averages(snr), wanted, snr)

    def test_recommendation_is_the_default(self):
        report = engine.plan(NOISY)
        self.assertLess(report['snr']['single_sweep_snr_db'], 35)
        self.assertGreaterEqual(report['snr']['effective_snr_db'], 35)
        self.assertEqual((report['averages'], report['snr']['recommended_averages'], report['verdict']), (4, 4, 'pass'))

    def test_too_few_averages_warn(self):
        report = engine.plan(NOISY, averages=1)
        self.assertEqual(codes(report), ['low_snr'])
        self.assertIn('Use 4 averages', report['warnings'][0]['message'])

    def test_hopeless_noise_warns_even_at_the_limit(self):
        report = engine.plan(NOISY, ambient_dba=80.0)
        self.assertEqual((report['averages'], codes(report)), (64, ['low_snr']))
        self.assertNotIn('averages', report['warnings'][0]['message'])

    def test_invalid_averages(self):
        for value in (0, 257, 2.0, True, '4'):
            self.refused('invalid_argument', engine.plan, FULL, averages=value)
            self.refused('invalid_argument', engine.averaging_gain_db, value)

    def test_identify_is_not_averaged(self):
        self.refused('conflict', engine.plan, IDENTIFY, averages=2)
        report = engine.plan(IDENTIFY)
        self.assertEqual((report['averages'], report['farina']), (1, None))

    def test_masked_identify_tone_warns(self):
        self.assertEqual(codes(engine.plan(IDENTIFY, ambient_dba=58.0)), ['identify_masked'])


class MicrophoneTests(Case):
    def test_headroom(self):
        mic = engine.plan(FULL)['microphone']
        self.assertAlmostEqual(mic['headroom_db'], 120 - mic['peak_spl_db'], places=3)

    def test_small_headroom_warns(self):
        peak = engine.plan(FULL)['microphone']['peak_spl_db']
        self.assertEqual(codes(engine.plan(FULL, mic_max_spl_db=peak + 9.9)), ['mic_headroom'])
        self.assertEqual(codes(engine.plan(FULL, mic_max_spl_db=peak + 10.1)), [])

    def test_negative_headroom_is_refused(self):
        peak = engine.plan(FULL)['microphone']['peak_spl_db']
        self.refused('mic_clipping', engine.plan, FULL, mic_max_spl_db=peak - 0.1)
        self.assertEqual(codes(engine.plan(FULL, mic_max_spl_db=peak + 0.1)), ['mic_headroom'])

    def test_exit_codes(self):
        self.assertEqual(call('plan', '--preset', FULL, '--mic-max-spl-db', '90')[0], 1)
        self.refused_cli('plan', '--preset', FULL, '--mic-max-spl-db', '80')

    def test_loud_level_gets_a_hearing_note(self):
        self.assertIn('hearing protection', ' '.join(engine.plan(SUB)['notes']))
        self.assertNotIn('hearing protection', ' '.join(engine.plan(IDENTIFY)['notes']))


class CaptureTests(Case):
    def test_total(self):
        capture = engine.plan(FULL, pre_silence_s=0.7, duration_s=6.0, post_tail_s=2.0)['capture']
        self.assertEqual((capture['total_s'], capture['samples']), (8.7, 417600))

    def test_session_counts_the_averages(self):
        capture = engine.plan(NOISY)['capture']
        self.assertAlmostEqual(capture['session_s'], 4 * (0.5 + 10 + 1.35), places=3)

    def test_default_tail(self):
        for rt60, tail in ((0.2, 1.0), (0.9, 1.35), (2.0, 3.0)):
            self.assertAlmostEqual(engine.plan(FULL, rt60_s=rt60)['capture']['post_tail_s'], tail, places=4)

    def test_short_tail_is_refused(self):
        self.refused('post_tail_too_short', engine.plan, FULL, rt60_s=1.0, post_tail_s=1.49)
        self.refused_cli('plan', '--preset', FULL, '--rt60-s', '1', '--post-tail-s', '1.49')

    def test_exact_tail_is_accepted(self):
        for rt60, tail in ((1.0, 1.5), (1.1, 1.65), (0.7, 1.05)):
            self.assertEqual(engine.plan(FULL, rt60_s=rt60, post_tail_s=tail)['capture']['post_tail_s'], tail)


class CeilingTests(Case):
    def test_ceilings_are_those_of_the_sweep_advisor(self):
        self.assertEqual((engine.MAX_SWEEP_DBFS, engine.MAX_IDENTIFY_DBFS), (-12.0, -20.0))

    def test_sweep_ceiling(self):
        self.assertEqual(engine.plan(FULL, level_dbfs=-12.0)['bounds']['level_margin_db'], 0)
        for level in (-11.999, -6.0, 0.0, 6.0):
            self.refused('sweep_ceiling', engine.plan, FULL, level_dbfs=level)

    def test_identify_ceiling(self):
        self.assertEqual(engine.plan(IDENTIFY, level_dbfs=-20.0)['bounds']['level_margin_db'], 0)
        for level in (-19.999, -12.0, 0.0):
            self.refused('identify_ceiling', engine.plan, IDENTIFY, level_dbfs=level)

    def test_sweep_level_is_too_loud_to_identify(self):
        self.refused('identify_ceiling', engine.plan, FULL, mode='identify')

    def test_cli_refuses_loud_signals(self):
        self.refused_cli('plan', '--preset', FULL, '--level-dbfs', '-11.9')
        self.refused_cli('plan', '--preset', IDENTIFY, '--level-dbfs', '-19.9')
        self.refused_cli('dsp-config', '--preset', FULL, '--level-dbfs', '-11.9')


class FrequencyTests(Case):
    def test_tweeter_floor_is_never_below_800(self):
        self.assertEqual([engine.tweeter_floor_hz(v) for v in (None, 300, 800, 1200)], [800, 800, 800, 1200])

    def test_tweeter_start(self):
        for protection, start, good in ((None, 800.0, True), (None, 799.9, False), (300.0, 799.9, False),
                                        (1500.0, 1500.0, True), (1500.0, 1499.9, False)):
            values = dict(speaker_type='biamp_tweeter', tweeter_protection_hz=protection, f1_hz=start)
            with self.subTest(**values):
                if good:
                    self.assertEqual(engine.plan(**values)['bounds']['start_floor_hz'], start)
                else:
                    self.refused('tweeter_floor', engine.plan, **values)

    def test_tweeter_floor_holds_for_an_identify_tone(self):
        self.refused('tweeter_floor', engine.plan, IDENTIFY, speaker_type='biamp_tweeter', f1_hz=500.0)

    def test_subsonic_floor(self):
        self.assertEqual([engine.subsonic_floor_hz(v) for v in (20, 30, 40)], [18.0, 21.0, 28.0])

    def test_ported_start(self):
        for tuning, start, good in ((30.0, 21.0, True), (30.0, 20.9, False), (20.0, 18.0, True), (20.0, 17.9, False)):
            values = dict(sub_fb_hz=tuning, f1_hz=start)
            with self.subTest(**values):
                if good:
                    self.assertEqual(engine.plan(SUB, **values)['bounds']['start_floor_hz'], start)
                else:
                    self.refused('subsonic_floor', engine.plan, SUB, **values)

    def test_ported_full_range_speaker(self):
        self.refused('subsonic_floor', engine.plan, FULL, sub_fb_hz=45.0)
        self.assertEqual(engine.plan(FULL, sub_fb_hz=45.0, f1_hz=32.0)['verdict'], 'pass')

    def test_ported_sub_needs_its_tuning(self):
        self.refused('missing_field', engine.plan, speaker_type='ported_sub', f1_hz=30.0)

    def test_options_of_another_speaker(self):
        self.refused('conflict', engine.plan, FULL, tweeter_protection_hz=1200.0)
        self.refused('conflict', engine.plan, TWEETER, sub_fb_hz=30.0)

    def test_order_of_the_frequencies(self):
        for start, end in ((200.0, 200.0), (200.0, 100.0)):
            self.refused('sweep_range', engine.plan, f1_hz=start, f2_hz=end)

    def test_nyquist(self):
        self.refused('nyquist', engine.plan, f2_hz=24000.0)
        self.refused('nyquist', engine.plan, f2_hz=22050.0, sample_rate_hz=44100)
        self.assertEqual(engine.plan(f2_hz=24000.0, sample_rate_hz=96000, rt60_s=0.4)['verdict'], 'pass')

    def test_cli_refuses_unsafe_frequencies(self):
        for arguments in (('--preset', TWEETER, '--f1-hz', '1100'), ('--preset', SUB, '--f1-hz', '20'),
                          ('--preset', FULL, '--f2-hz', '10'), ('--preset', FULL, '--f2-hz', '30000')):
            self.refused_cli('plan', *arguments)


class ValidationTests(Case):
    def test_every_number_must_be_finite_and_in_range(self):
        for name, (low, high, _) in engine.LIMITS.items():
            for value in (math.nan, math.inf, -math.inf, low - 1, high + 1, 10 ** 400, True, '20', [1]):
                with self.subTest(name=name, value=str(value)[:20]):
                    self.refused('invalid_argument', engine.plan, **{name: value})

    def test_choices(self):
        for values in ({'mode': 'loud'}, {'speaker_type': 'horn'}, {'mode': ['identify']}, {'sample_rate_hz': 22050},
                       {'sample_rate_hz': 48000.0}):
            self.refused('invalid_argument', engine.plan, **values)

    def test_unknown_names(self):
        self.refused('unknown_field', engine.plan, levle_dbfs=-20.0)
        for name in ('nope', 3, ['x']):
            self.refused('unknown_preset', engine.plan, name)

    def test_cli_refuses_bad_numbers(self):
        for value in ('nan', 'inf', '-inf', 'loud'):
            self.refused_cli('plan', f'--level-dbfs={value}')

    def test_cli_refuses_bad_arguments(self):
        for arguments in ((), ('sing',), ('plan', '--nope'), ('plan', '--preset', 'nope'), ('plan', '--mode', 'loud'),
                          ('dsp-config', '--eq', '100'), ('dsp-config', '--eq', 'a:b')):
            self.refused_cli(*arguments)

    def test_inputs_are_not_changed(self):
        before = copy.deepcopy((engine.PRESETS, engine.DEFAULTS))
        for name in SAFE:
            engine.dsp_config(name)
        self.assertEqual((engine.PRESETS, engine.DEFAULTS), before)

    def test_deterministic(self):
        for name in SAFE:
            self.assertEqual(engine.dsp_config(name), engine.dsp_config(name))


class PresetTests(Case):
    def test_all_presets_are_known(self):
        self.assertEqual(set(engine.PRESETS), {*SAFE, *UNSAFE})

    def test_safe_presets(self):
        for name in SAFE:
            self.assertEqual(engine.plan(name)['verdict'], 'pass')
            self.assertEqual(call('plan', '--preset', name)[0], 0)
            self.assertEqual(call('dsp-config', '--preset', name)[0], 0)

    def test_unsafe_presets(self):
        for name, code in UNSAFE.items():
            self.refused(code, engine.plan, name)
            self.refused(code, engine.dsp_config, name)
            self.refused_cli('plan', '--preset', name)
            self.refused_cli('dsp-config', '--preset', name)

    def test_override(self):
        report = engine.plan(FULL, duration_s=8.0)
        self.assertEqual((report['inputs']['duration_s'], report['inputs']['level_dbfs']), (8.0, -18.0))


class ConfigTests(Case):
    """Every kind of configuration, read back from the YAML text: dsp_linter and the engine's own bounds."""
    VARIANTS = [(FULL, {}), (FULL, {'sub_fb_hz': 45.0, 'f1_hz': 40.0}), (SUB, {}), (SUB, {'sub_fb_hz': 25.71}),
                (SUB, {'sub_fb_hz': 15.0}), (TWEETER, {}), (TWEETER, {'tweeter_protection_hz': 300.0}),
                (TWEETER, {'tweeter_protection_hz': 1234.56, 'f1_hz': 2000.0}), (NOISY, {}), (IDENTIFY, {}),
                (IDENTIFY, {'speaker_type': 'biamp_tweeter'}), (FULL, {'sample_rate_hz': 96000, 'limiter_dbfs': -0.1}),
                (FULL, {'eq': ((63.0, -4.0, 4.0),), 'shelves': ((120.0, -3.0, 0.7071),), 'trim_db': -6.0}),
                (TWEETER, {'eq': ((3000.0, -2.0),), 'trim_db': -3.0})]

    def lint(self, result):
        parsed = YAML.parse_yaml(result['yaml'])
        self.assertEqual(parsed, result['config'])
        report = dsp_linter.lint_dsp_config(parsed, **result['lint_options'])
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        return parsed, report

    def test_every_variant_lints_clean(self):
        for name, options in self.VARIANTS:
            with self.subTest(name, **options):
                self.lint(engine.dsp_config(name, **options))

    def test_every_output_ends_in_a_limiter(self):
        for name, options in self.VARIANTS:
            config = engine.dsp_config(name, **options)['config']
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            self.assertEqual([step['channels'] for step in steps],
                             [[index] for index in range(config['devices']['playback']['channels'])])
            for step in steps:
                last = config['filters'][step['names'][-1]]
                self.assertEqual(last['type'], 'Limiter')
                self.assertTrue(-12 <= last['parameters']['clip_limit'] <= -0.1)
                self.assertFalse(last['parameters']['soft_clip'])

    def test_devices(self):
        devices = engine.dsp_config(FULL)['config']['devices']
        self.assertEqual((devices['samplerate'], devices['chunksize']), (48000, 1024))
        self.assertEqual(devices['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')
        self.assertEqual(devices['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')

    def test_tweeters_get_a_highpass_and_woofers_no_signal(self):
        for protection, corner in ((300.0, 800.0), (1200.0, 1200.0)):
            _, report = self.lint(engine.dsp_config(TWEETER, tweeter_protection_hz=protection))
            self.assertEqual([(c['channel'], c['role'], c['highpass_hz']) for c in report['channels']],
                             [(0, 'tweeter', corner), (1, 'tweeter', corner)])

    def test_sub_gets_a_subsonic_highpass_and_the_mains_no_signal(self):
        for tuning, corner in ((30.0, 21.0), (20.0, 18.0), (25.71, 18.0), (31.0, 21.7)):
            _, report = self.lint(engine.dsp_config(SUB, sub_fb_hz=tuning))
            self.assertEqual([(c['channel'], c['role'], c['highpass_hz']) for c in report['channels']],
                             [(2, 'ported_sub', corner)])

    def test_rounding_never_goes_below_the_floor(self):
        for tuning in (26.01, 27.77, 29.99, 31.43):
            values = engine.dsp_config(SUB, sub_fb_hz=tuning, f1_hz=25.0)['config']['filters']['subsonic_highpass']
            self.assertGreaterEqual(values['parameters']['freq'], 0.7 * tuning)

    def test_limiter_range(self):
        for value in (-12.0, -0.1):
            self.lint(engine.dsp_config(FULL, limiter_dbfs=value))
        for value in (-12.1, 0.0, -0.05, 3.0, math.nan):
            self.refused('invalid_argument', engine.dsp_config, FULL, limiter_dbfs=value)
        self.refused_cli('dsp-config', '--preset', FULL, '--limiter-dbfs', '0')

    def test_boosts_are_refused(self):
        for options in ({'eq': ((100.0, 0.1),)}, {'shelves': ((100.0, 3.0),)}, {'trim_db': 0.1}):
            self.refused('boost_refused', engine.dsp_config, FULL, **options)
        self.refused_cli('dsp-config', '--preset', FULL, '--eq', '50:3')
        self.refused_cli('dsp-config', '--preset', FULL, '--trim-db', '1')

    def test_shelf_q(self):
        self.refused('shelf_q', engine.dsp_config, FULL, shelves=((100.0, -3.0, 0.7072),))
        self.refused_cli('dsp-config', '--preset', FULL, '--shelf', '100:-3:1')

    def test_malformed_filters(self):
        for eq in ('x', (1,), ((100.0,),), ((math.nan, -1.0),), ((100.0, -math.inf),), ((100.0, -1.0),) * 21):
            self.refused('invalid_argument', engine.dsp_config, FULL, eq=eq)

    def test_own_bounds_check_sees_every_tampering(self):
        def limiter(c): c['filters']['output_limiter']['parameters']['clip_limit'] = 0.0
        def highpass(c): c['filters']['tweeter_highpass']['parameters']['freq'] = 1100.0
        def boost(c): c['filters']['eq_1']['parameters']['gain'] = 1.0
        def trim(c): c['filters']['measurement_trim']['parameters']['gain'] = 1.0
        def shelf(c): c['filters']['shelf_1']['parameters']['q'] = 1.0
        def mixer(c): c['mixers']['measurement']['mapping'][0]['sources'][0]['gain'] = 0.1
        def order(c): c['pipeline'][1]['names'].reverse()
        def missing(c): c['pipeline'].pop()
        def nan(c): c['filters']['output_limiter']['parameters']['clip_limit'] = math.nan
        def empty(c): c.pop('filters')
        config = engine.dsp_config(TWEETER, eq=((3000.0, -2.0),), shelves=((2000.0, -1.0),), trim_db=-1.0)['config']
        options = {'tweeters': [0, 1], 'tweeter_floor': 1200.0}
        engine.check_bounds(config, **options)
        for change in (limiter, highpass, boost, trim, shelf, mixer, order, missing, nan, empty):
            with self.subTest(change.__name__):
                broken = copy.deepcopy(config)
                change(broken)
                self.refused('bounds', engine.check_bounds, broken, **options)

    def test_own_bounds_check_of_a_ported_box(self):
        config = engine.dsp_config(SUB)['config']
        engine.check_bounds(config, ported=[2], subsonic_floor=21.0)
        self.refused('bounds', engine.check_bounds, config, ported=[2], subsonic_floor=21.1)
        self.refused('bounds', engine.check_bounds, config, ported=[2])

    def test_a_lint_warning_refuses(self):
        original = dsp_linter.lint_dsp_config
        try:
            dsp_linter.lint_dsp_config = lambda *a, **k: {**original(*a, **k), 'warnings': ['made up']}
            self.refused('lint_failed', engine.dsp_config, FULL)
        finally:
            dsp_linter.lint_dsp_config = original

    def test_header_names_level_and_warnings(self):
        text = engine.dsp_config(FULL, rt60_s=1.2)['yaml']
        self.assertIn('peak -18 dBFS (hard ceiling -12 dBFS)', text)
        self.assertIn('# Warning: The second harmonic', text)

    def test_camilladsp_accepts_every_variant(self):
        vendor = ROOT / 'vendor/dsp'
        with tarfile.open(vendor / 'camilladsp-linux-amd64-v4.1.3.tar.gz') as archive:
            binary = archive.extractfile('camilladsp').read()
        package = (vendor / 'libasound2_1.2.8-1+b1_amd64.deb').read_bytes()
        offset, data = 8, None
        while offset < len(package):
            name, size = package[offset:offset + 16].decode().strip(), int(package[offset + 48:offset + 58])
            if name.startswith('data.tar'):
                data = package[offset + 60:offset + 60 + size]
            offset += 60 + size + size % 2
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            library = archive.extractfile('./usr/lib/x86_64-linux-gnu/libasound.so.2.0.0').read()
        self.assertEqual(hashlib.sha256(binary).hexdigest(), BINARY_SHA)
        self.assertEqual(hashlib.sha256(library).hexdigest(), LIBRARY_SHA)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'libasound.so.2').write_bytes(library)
            program, path = root / 'camilladsp', root / 'config.yml'
            program.write_bytes(binary)
            program.chmod(0o700)

            def check(text):
                path.write_text(text)
                return subprocess.run([str(program), '--check', str(path)], capture_output=True, text=True, timeout=60,
                                      env={**os.environ, 'LD_LIBRARY_PATH': str(root)})
            self.assertNotEqual(check('devices: {}\n').returncode, 0)
            for name, options in self.VARIANTS:
                with self.subTest(name, **options):
                    done = check(engine.dsp_config(name, **options)['yaml'])
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class CommandLineTests(Case):
    def test_plan_json(self):
        for name in SAFE:
            status, out, err = call('plan', '--preset', name, '--json')
            self.assertEqual((status, err), (0, ''))
            self.assertEqual(json.loads(out), engine.plan(name))

    def test_dsp_config_json(self):
        result = json.loads(call('dsp-config', '--preset', SUB, '--json')[1])
        self.assertEqual(result, engine.dsp_config(SUB))

    def test_presets_json(self):
        status, out, _ = call('presets', '--json')
        found = {name: item['verdict'] for name, item in json.loads(out).items()}
        self.assertEqual((status, found), (0, {**dict.fromkeys(SAFE, 'pass'), **dict.fromkeys(UNSAFE, 'refused')}))

    def test_thresholds_json(self):
        found = json.loads(call('thresholds', '--json')[1])
        self.assertEqual(found, engine.thresholds())
        self.assertEqual((found['max_sweep_dbfs'], found['max_identify_dbfs'], found['min_tweeter_start_hz'],
                          found['min_subsonic_start_hz'], found['subsonic_share_of_fb'], found['max_shelf_q']),
                         (-12.0, -20.0, 800.0, 18.0, 0.7, 0.7071))

    def test_refusal_json(self):
        for name, code in UNSAFE.items():
            status, out, err = call('plan', '--preset', name, '--json')
            found = json.loads(out)
            self.assertEqual((status, found['verdict'], found['code']), (2, 'refused', code))
            self.assertEqual(err, f"error: {found['message']}\n")

    def test_warning_exit_status(self):
        for command in ('plan', 'dsp-config'):
            self.assertEqual(call(command, '--preset', FULL, '--rt60-s', '1.2')[0], 1)

    def test_every_flag(self):
        flags = [text for name, value in engine.DEFAULTS.items() if value is not None
                 for text in (f"--{name.replace('_', '-')}", str(value))]
        status, out, _ = call('plan', *flags, '--json')
        self.assertEqual((status, {**json.loads(out), 'preset': None}), (0, engine.plan()))

    def test_as_a_program(self):
        done = cli('dsp-config', '--preset', TWEETER, '--eq', '3000:-2:1.5', '--shelf', '2000:-1', '--trim-db', '-3')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        report = dsp_linter.lint_dsp_config(YAML.parse_yaml(done.stdout), speaker_mode='biamp', tweeter_channels=[0, 1],
                                            tweeter_hpf_floor_hz=1200.0)
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        done = cli('plan', '--preset', 'unsafe_sweep_above_minus12_dbfs')
        self.assertEqual((done.returncode, done.stdout), (2, ''))

    def test_help(self):
        for arguments in (('--help',), ('plan', '--help'), ('dsp-config', '--help')):
            self.assertEqual(call(*arguments)[0], 0)

    def test_closed_pipe(self):
        read, write = os.pipe()
        os.close(read)
        try:
            done = subprocess.run([sys.executable, '-m', MODULE, 'plan', '--preset', FULL], cwd=ROOT, env=ENVIRONMENT,
                                  stdout=write, stderr=subprocess.PIPE, text=True, timeout=60)
        finally:
            os.close(write)
        self.assertEqual((done.returncode, done.stderr), (0, ''))


class DocumentationTests(Case):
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
