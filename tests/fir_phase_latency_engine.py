"""Tests of the FIR phase mode and latency budget engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import io
import itertools
import json
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import fir_phase_latency_engine as fir
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml

MODULE = 'garage_audio.fir_phase_latency_engine'
DOC = ROOT / 'docs' / 'fir-phase-latency-engine.md'
TV, MUSIC, MID_HIGH, PA = SAFE = (
    'tv_lipsync_minimum_phase_iir_safe', 'music_65k_taps_linear_bass_prering_and_latency_warn',
    'mid_high_2048_tap_linear_phase_optimal', 'live_pa_512_tap_insufficient_sub_resolution_warn')
UNSAFE = ('unsafe_biamp_500hz_tweeter_xover', 'unsafe_262k_taps_excessive')
VERIFIED = fir.HARD_SAFETY_BOUNDS_VERIFIED
NOT_NUMBERS = (True, False, float('nan'), float('inf'), float('-inf'), '1000', [1000])


def plan(**more):
    return {'num_taps': 2048, 'phase_mode': 'linear_phase', 'lowest_target_freq_hz': 300.0,
            'use_case': 'music_only', **more}


def report(**more):
    return fir.analyze(plan(**more))


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fir.main(list(args))
    return code, out.getvalue(), err.getvalue()


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def options(values):
    """The command line for a plan."""
    result = []
    for name, value in values.items():
        option = '--' + name.replace('_', '-')
        result += [option] if value is True else [f'{option}={value}']
    return result


def lint_text(text, inputs):
    """The linter on the emitted text, with the options for its outputs."""
    given = {'speaker_mode': 'stereo'}
    if inputs['is_biamp_tweeter']:
        given = {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]}
    if inputs['fb_hz'] is not None:
        given |= {'ported_sub_channels': [0, 1], 'port_tuning_hz': inputs['fb_hz']}
    return lint_dsp_config(parse_emitted_yaml(text), **given)


class LatencyTests(unittest.TestCase):
    def test_linear_phase_is_half_the_filter(self):
        for taps, rate in itertools.product((64, 65, 2048, 131072), fir.SAMPLE_RATES):
            self.assertEqual(fir.fir_latency_ms(taps, rate, 'linear_phase'), ((taps - 1) / (2.0 * rate)) * 1000.0)

    def test_65536_taps_at_48k(self):
        self.assertAlmostEqual(fir.fir_latency_ms(65536, 48000, 'linear_phase'), 682.65625, places=9)

    def test_2048_taps_at_48k(self):
        self.assertAlmostEqual(report()['latency']['fir_latency_ms'], 21.322916667, places=8)

    def test_double_rate_halves_the_delay(self):
        self.assertAlmostEqual(fir.fir_latency_ms(4096, 48000, 'linear_phase'),
                               2 * fir.fir_latency_ms(4096, 96000, 'linear_phase'))

    def test_minimum_phase_has_no_bulk_delay(self):
        for taps in (64, 65536, 131072):
            self.assertEqual(fir.fir_latency_ms(taps, 48000, 'minimum_phase'), 0.0)

    def test_minimum_phase_total_is_the_buffer(self):
        latency = report(phase_mode='minimum_phase')['latency']
        self.assertEqual(latency['total_latency_ms'], latency['buffer_latency_ms'])

    def test_mixed_phase_is_a_quarter_of_the_filter(self):
        self.assertEqual(fir.fir_latency_ms(4801, 48000, 'mixed_phase'), 25.0)

    def test_mixed_phase_is_half_of_linear_phase(self):
        self.assertAlmostEqual(2 * fir.fir_latency_ms(65536, 48000, 'mixed_phase'),
                               fir.fir_latency_ms(65536, 48000, 'linear_phase'))

    def test_buffer(self):
        self.assertAlmostEqual(fir.buffer_latency_ms(1024, 48000), 42.666666667, places=8)
        self.assertAlmostEqual(fir.buffer_latency_ms(64, 192000), 0.666666667, places=8)

    def test_default_chunksize_and_rate(self):
        inputs = report()['inputs']
        self.assertEqual((inputs['dsp_chunksize_samples'], inputs['sample_rate_hz']), (1024, 48000))

    def test_total_is_the_sum(self):
        for mode in fir.PHASE_MODES:
            latency = report(phase_mode=mode)['latency']
            self.assertEqual(latency['total_latency_ms'], latency['fir_latency_ms'] + latency['buffer_latency_ms'])

    def test_helpers_refuse_bad_values(self):
        for call in (lambda: fir.fir_latency_ms(2048, 48000, 'zero_phase'), lambda: fir.fir_latency_ms(1, 48000, 'linear_phase'),
                     lambda: fir.fir_latency_ms(2048, 0, 'linear_phase'), lambda: fir.buffer_latency_ms(0, 48000)):
            self.assertRaises(fir.FirPhaseLatencyError, call)


class ResolutionTests(unittest.TestCase):
    def test_bin_resolution(self):
        self.assertEqual(report()['resolution']['bin_resolution_hz'], 48000 / 2048)
        self.assertEqual(fir.analyze(MUSIC)['resolution']['bin_resolution_hz'], 0.732421875)

    def test_min_taps_for_80_hz(self):
        self.assertEqual(fir.min_taps_for_target(48000, 80.0), 2400)

    def test_min_taps_is_rounded_up(self):
        self.assertEqual(fir.min_taps_for_target(44100, 80.0), 2205)
        self.assertEqual(fir.min_taps_for_target(48000, 70.0), 2743)

    def test_insufficient_only_below_the_minimum(self):
        for taps, short in ((2399, True), (2400, False)):
            flags = report(num_taps=taps, lowest_target_freq_hz=80.0, phase_mode='minimum_phase')['flags']
            self.assertEqual(fir.INSUFFICIENT_TAP_RESOLUTION_WARN in flags, short)
            self.assertEqual(fir.FIR_CONFIG_OPTIMAL in flags, not short)

    def test_recommendation_names_the_taps(self):
        self.assertIn('2400 taps, not 512', ' '.join(fir.analyze(PA)['recommendations']))


class PreRingingTests(unittest.TestCase):
    def test_only_below_150_hz(self):
        for freq, ringing in ((80.0, True), (149.9, True), (150.0, False), (300.0, False)):
            result = report(num_taps=4096, lowest_target_freq_hz=freq)
            self.assertEqual(fir.LINEAR_PHASE_LOW_FREQ_PRERING_WARN in result['flags'], ringing, freq)
            self.assertEqual(result['pre_ring_ms'] > 0, ringing)

    def test_two_periods(self):
        self.assertEqual(report(num_taps=8192, lowest_target_freq_hz=80.0)['pre_ring_ms'], 25.0)

    def test_not_longer_than_the_delay(self):
        result = report(num_taps=1024, lowest_target_freq_hz=40.0)
        self.assertEqual(result['pre_ring_ms'], result['latency']['fir_latency_ms'])

    def test_other_phase_modes_are_not_flagged(self):
        for mode in ('minimum_phase', 'mixed_phase'):
            result = report(num_taps=8192, lowest_target_freq_hz=80.0, phase_mode=mode)
            self.assertNotIn(fir.LINEAR_PHASE_LOW_FREQ_PRERING_WARN, result['flags'])
            self.assertEqual(result['pre_ring_ms'], 0.0)

    def test_iir_is_recommended_even_inside_the_budget(self):
        result = report(num_taps=4096, lowest_target_freq_hz=80.0)
        self.assertNotIn(fir.LATENCY_BUDGET_EXCEEDED_WARN, result['flags'])
        self.assertIn(fir.MINIMUM_PHASE_IIR_RECOMMENDED, result['flags'])
        text = ' '.join(result['recommendations'])
        self.assertIn('below 150 Hz', text)
        self.assertIn('only above 300 Hz', text)

    def test_between_150_and_300_hz_gives_a_hint_without_a_flag(self):
        result = report(num_taps=4096, lowest_target_freq_hz=200.0)
        self.assertEqual(result['flags'], [fir.FIR_CONFIG_OPTIMAL, VERIFIED])
        self.assertIn('only above 300 Hz', result['recommendations'][0])


class BudgetTests(unittest.TestCase):
    def late(self, **more):
        return fir.LATENCY_BUDGET_EXCEEDED_WARN in report(**more)['flags']

    def test_budgets(self):
        self.assertEqual(fir.BUDGET_MS, {'music_only': 500, 'tv_lipsync': 45, 'live_mic_pa': 12})

    def test_tv(self):
        self.assertFalse(self.late(use_case='tv_lipsync', phase_mode='minimum_phase'))
        self.assertTrue(self.late(use_case='tv_lipsync'))

    def test_exactly_on_the_tv_budget_is_inside(self):
        self.assertFalse(self.late(use_case='tv_lipsync', phase_mode='minimum_phase', dsp_chunksize_samples=1080))
        self.assertTrue(self.late(use_case='tv_lipsync', phase_mode='minimum_phase', dsp_chunksize_samples=1081))

    def test_exactly_on_the_live_budget_is_inside(self):
        self.assertFalse(self.late(use_case='live_mic_pa', phase_mode='minimum_phase', dsp_chunksize_samples=288))
        self.assertTrue(self.late(use_case='live_mic_pa', phase_mode='minimum_phase', dsp_chunksize_samples=289))

    def test_mixed_phase_counts(self):
        # 256 samples take 10.67 ms, which leaves 1.33 ms: a quarter of 256 samples.
        more = {'use_case': 'live_mic_pa', 'phase_mode': 'mixed_phase', 'dsp_chunksize_samples': 256,
                'lowest_target_freq_hz': 1000.0}
        self.assertFalse(self.late(num_taps=257, **more))
        self.assertTrue(self.late(num_taps=258, **more))

    def test_max_linear_taps_values(self):
        self.assertEqual(fir.max_linear_phase_taps(48000, 1024, 'music_only'), 43905)
        self.assertEqual(fir.max_linear_phase_taps(48000, 1024, 'tv_lipsync'), 225)
        self.assertEqual(fir.max_linear_phase_taps(48000, 128, 'live_mic_pa'), 641)

    def test_max_linear_taps_is_the_largest_that_fits(self):
        for rate, chunk, use_case in itertools.product(fir.SAMPLE_RATES, (64, 100, 256, 1024), fir.BUDGET_MS):
            most = fir.max_linear_phase_taps(rate, chunk, use_case)
            if most is None or most == 131072:
                continue
            more = {'sample_rate_hz': rate, 'dsp_chunksize_samples': chunk, 'use_case': use_case}
            self.assertFalse(self.late(num_taps=most, **more), more)
            self.assertTrue(self.late(num_taps=most + 1, **more), more)

    def test_max_linear_taps_keeps_the_hard_limit(self):
        self.assertEqual(fir.max_linear_phase_taps(192000, 64, 'music_only'), 131072)

    def test_buffer_alone_over_the_budget(self):
        result = report(use_case='live_mic_pa')
        self.assertIsNone(result['latency']['max_linear_phase_taps'])
        self.assertIn('chunksize of 256 or less, and minimum-phase', result['recommendations'][0])

    def test_recommended_chunksize_fits_and_double_does_not(self):
        for rate, use_case in itertools.product(fir.SAMPLE_RATES, fir.BUDGET_MS):
            size = fir.max_chunksize(rate, use_case)
            self.assertLessEqual(fir.buffer_latency_ms(size, rate), fir.BUDGET_MS[use_case])
            if size < 8192:
                self.assertGreater(fir.buffer_latency_ms(2 * size, rate), fir.BUDGET_MS[use_case])

    def test_late_recommends_minimum_phase_and_taps(self):
        result = report(num_taps=4096, use_case='tv_lipsync', dsp_chunksize_samples=256)
        self.assertIn(fir.MINIMUM_PHASE_IIR_RECOMMENDED, result['flags'])
        self.assertIn('at most 3297 linear-phase taps', result['recommendations'][0])

    def test_no_tap_count_is_advised_that_cannot_reach_the_target(self):
        text = report(num_taps=8192, use_case='tv_lipsync', lowest_target_freq_hz=80.0)['recommendations'][0]
        self.assertNotIn('at most', text)
        self.assertIn('80 Hz needs 2400', text)


class PresetTests(unittest.TestCase):
    def test_flags(self):
        self.assertEqual({name: fir.analyze(name)['flags'] for name in SAFE}, {
            TV: [fir.FIR_CONFIG_OPTIMAL, VERIFIED], MID_HIGH: [fir.FIR_CONFIG_OPTIMAL, VERIFIED],
            MUSIC: [fir.LATENCY_BUDGET_EXCEEDED_WARN, fir.LINEAR_PHASE_LOW_FREQ_PRERING_WARN,
                    fir.MINIMUM_PHASE_IIR_RECOMMENDED, VERIFIED],
            PA: [fir.INSUFFICIENT_TAP_RESOLUTION_WARN, VERIFIED]})

    def test_verdicts(self):
        self.assertEqual([fir.analyze(name)['verdict'] for name in SAFE], ['pass', 'warn', 'pass', 'warn'])

    def test_all_presets_are_covered(self):
        self.assertEqual(tuple(fir.PRESETS), SAFE + UNSAFE)

    def test_unsafe_presets_are_refused(self):
        for name, code in zip(UNSAFE, ('tweeter_protection', 'out_of_range')):
            with self.assertRaises(fir.FirPhaseLatencyError) as caught:
                fir.analyze(name)
            self.assertEqual(caught.exception.code, code)

    def test_preset_values_is_a_copy(self):
        fir.preset_values(TV)['num_taps'] = 1
        self.assertEqual(fir.preset_values(TV)['num_taps'], 4096)

    def test_input_is_not_changed(self):
        values = plan()
        fir.analyze(values)
        self.assertEqual(values, plan())


class RefusalTests(unittest.TestCase):
    def refused(self, **more):
        """Refused from Python, and by the command where it can be typed."""
        values = plan(**more)
        with self.subTest(more):
            with self.assertRaises(fir.FirPhaseLatencyError) as caught:
                fir.analyze(values)
            self.assertNotIn('\n', str(caught.exception))
            if not any(type(value) in (bool, list) for name, value in more.items() if name not in fir.FLAGS):
                code, out, err = run_main(*options({key: value for key, value in values.items() if value is not None}))
                if not any(type(value) is str and value.isdigit() for value in more.values()):
                    self.assertEqual((code, out), (2, ''))
                    self.assertTrue(err.startswith('refused: '), err)

    def test_unsafe_override(self):
        self.refused(allow_unsafe_tweeter_xover=True)
        self.refused(allow_unsafe_tweeter_xover=True, is_biamp_tweeter=True, tweeter_hpf_hz=2000.0)

    def test_biamp_without_a_high_pass(self):
        self.refused(is_biamp_tweeter=True)

    def test_tweeter_high_pass_below_800_hz(self):
        for freq in (-1000.0, 0.0, 500.0, 799.999):
            self.refused(is_biamp_tweeter=True, tweeter_hpf_hz=freq)

    def test_tweeter_high_pass_must_be_a_number(self):
        for value in NOT_NUMBERS:
            self.refused(is_biamp_tweeter=True, tweeter_hpf_hz=value)

    def test_800_hz_is_allowed(self):
        self.assertEqual(report(is_biamp_tweeter=True, tweeter_hpf_hz=800)['inputs']['tweeter_hpf_hz'], 800.0)

    def test_tweeter_high_pass_without_biamp_is_a_conflict(self):
        self.refused(tweeter_hpf_hz=2000.0)

    def test_num_taps(self):
        for value in (0, -64, 63, 131073, 262144, 2048.5, 2048.0, *NOT_NUMBERS):
            self.refused(num_taps=value)

    def test_num_taps_limits_are_allowed(self):
        for value in (64, 131072):
            self.assertIn(VERIFIED, report(num_taps=value)['flags'])

    def test_sample_rate(self):
        for value in (0, 8000, 47999, 176400, 384000, 48000.5, *NOT_NUMBERS):
            self.refused(sample_rate_hz=value)

    def test_phase_mode(self):
        for value in ('', 'zero_phase', 'LINEAR_PHASE', True, 1):
            self.refused(phase_mode=value)

    def test_use_case(self):
        for value in ('', 'gaming', 'TV_LIPSYNC', True, 45):
            self.refused(use_case=value)

    def test_target_too_low(self):
        for value in (-80.0, 0.0, 14.999):
            self.refused(lowest_target_freq_hz=value)
        self.assertEqual(report(lowest_target_freq_hz=15)['resolution']['min_taps_for_target'], 12800)

    def test_target_too_high(self):
        self.refused(lowest_target_freq_hz=48000 / 2.2)
        self.refused(lowest_target_freq_hz=20100.0, sample_rate_hz=44100)
        self.assertTrue(report(lowest_target_freq_hz=21818.0)['ok'])

    def test_target_must_be_a_number(self):
        for value in NOT_NUMBERS:
            self.refused(lowest_target_freq_hz=value)

    def test_chunksize(self):
        for value in (0, 63, 8193, 1024.5, *NOT_NUMBERS):
            self.refused(dsp_chunksize_samples=value)

    def test_limiter(self):
        for value in (-12.001, -0.0999, 0.0, 3.0, *NOT_NUMBERS):
            self.refused(limiter_db=value)

    def test_limiter_limits_are_allowed(self):
        for value in (-12, -0.1):
            self.assertEqual(report(limiter_db=value)['config']['filters']['limiter']['parameters']['clip_limit'], value)

    def test_ported_subsonic_below_the_floor(self):
        self.refused(enclosure_type='ported', fb_hz=40.0, sub_hpf_hz=29.99)
        self.refused(enclosure_type='ported', fb_hz=20.0, sub_hpf_hz=17.9)
        self.assertTrue(report(enclosure_type='ported', fb_hz=40.0, sub_hpf_hz=30.0)['ok'])

    def test_sealed_subsonic_below_18_hz(self):
        self.refused(enclosure_type='sealed', sub_hpf_hz=17.9)
        self.refused(sub_hpf_hz=10.0)

    def test_subsonic_must_be_a_number(self):
        for value in NOT_NUMBERS:
            self.refused(sub_hpf_hz=value)

    def test_ported_needs_a_tuning(self):
        self.refused(enclosure_type='ported')
        for value in (0.0, -30.0, 500.0, *NOT_NUMBERS):
            self.refused(enclosure_type='ported', fb_hz=value)

    def test_tuning_without_a_port_is_a_conflict(self):
        self.refused(fb_hz=30.0)
        self.refused(enclosure_type='sealed', fb_hz=30.0)

    def test_enclosure(self):
        for value in ('open', '', 1):
            self.refused(enclosure_type=value)

    def test_flags_must_be_bools(self):
        for name, value in itertools.product(fir.FLAGS, (0, 1, 'true')):
            with self.assertRaises(fir.FirPhaseLatencyError):
                report(**{name: value})

    def test_required_fields(self):
        for name in fir.REQUIRED:
            self.refused(**{name: None})

    def test_unknown_input(self):
        for values in (plan(boost_db=3), plan() | {1: 2}, None, [], 'nope'):
            with self.assertRaises(fir.FirPhaseLatencyError):
                fir.analyze(values)


class YamlTests(unittest.TestCase):
    def test_presets_pass_the_linter(self):
        for name in SAFE:
            result = fir.analyze(name)
            lint = lint_text(result['yaml'], result['inputs'])
            self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []), name)
            self.assertEqual(result['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_every_corner_of_the_limits_passes_the_linter(self):
        for rate, tweeter, port in itertools.product(fir.SAMPLE_RATES, (None, 800.0, 20000.0),
                                                     (None, (10.0, None), (33.333, None), (120.0, 200.0))):
            more = {'sample_rate_hz': rate}
            if tweeter:
                more |= {'is_biamp_tweeter': True, 'tweeter_hpf_hz': tweeter}
            if port:
                more |= {'enclosure_type': 'ported', 'fb_hz': port[0], 'sub_hpf_hz': port[1]}
            with self.subTest(more):
                result = report(**more)
                self.assertEqual(lint_text(result['yaml'], result['inputs'])['warnings'], [])

    def test_text_is_the_configuration(self):
        for name in SAFE:
            result = fir.analyze(name)
            self.assertEqual(parse_emitted_yaml(result['yaml']), result['config'])

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            config = fir.analyze(name)['config']
            steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
            self.assertTrue(all(step['names'][-1] == 'limiter' for step in steps))
            self.assertIs(config['pipeline'][-1], steps[-1])
            self.assertEqual(sorted(channel for step in steps for channel in step['channels']),
                             list(range(config['devices']['playback']['channels'])))

    def test_no_positive_gain_and_no_fir(self):
        for name in SAFE:
            text = fir.analyze(name)['yaml']
            self.assertTrue(all(float(gain) <= 0 for gain in re.findall(r'"gain": ([^,}]+)', text)))
            self.assertNotIn('"Conv"', text)
            self.assertNotRegex(text, r'\d[eE][-+]?\d')

    def test_ported_floor_is_the_default(self):
        for fb, floor in ((20.0, 18.0), (24.0, 18.0), (32.0, 24.0), (45.0, 33.75)):
            result = report(enclosure_type='ported', fb_hz=fb)
            self.assertEqual(result['inputs']['sub_hpf_hz'], floor)
            self.assertEqual(result['config']['filters']['subsonic_highpass']['parameters']['freq'], floor)

    def test_subsonic_is_never_rounded_below_the_floor(self):
        result = report(enclosure_type='ported', fb_hz=33.33333)
        self.assertGreaterEqual(result['config']['filters']['subsonic_highpass']['parameters']['freq'], 0.75 * 33.33333)

    def test_sealed_and_unknown_boxes_get_18_hz(self):
        for more in ({}, {'enclosure_type': 'sealed'}):
            self.assertEqual(report(**more)['config']['filters']['subsonic_highpass']['parameters']['freq'], 18.0)

    def test_tweeter_high_pass(self):
        config = fir.analyze(MID_HIGH)['config']
        self.assertEqual(config['filters']['tweeter_highpass']['parameters'],
                         {'type': 'LinkwitzRileyHighpass', 'freq': 1800.0, 'order': 4})
        self.assertEqual(config['pipeline'][-1]['names'], ['tweeter_highpass', 'limiter'])

    def test_rate_and_chunksize_are_those_of_the_plan(self):
        devices = report(sample_rate_hz=96000, dsp_chunksize_samples=512)['config']['devices']
        self.assertEqual((devices['samplerate'], devices['chunksize']), (96000, 512))

    def test_an_unsafe_configuration_is_not_returned(self):
        for name, key, value in (('limiter', 'clip_limit', 0.0), ('tweeter_highpass', 'freq', 500.0),
                                 ('subsonic_highpass', 'freq', 10.0)):
            result = fir.analyze(MID_HIGH)
            result['config']['filters'][name]['parameters'][key] = value
            with self.assertRaises(fir.FirPhaseLatencyError):
                fir.check_config(result['config'], result['outputs'])

    def test_a_filter_behind_the_limiter_is_refused(self):
        result = fir.analyze(TV)
        result['config']['pipeline'][-1]['names'].reverse()
        with self.assertRaises(fir.FirPhaseLatencyError):
            fir.check_config(result['config'], result['outputs'])

    def test_serializer_refuses_what_it_cannot_write(self):
        for value in (float('nan'), float('inf'), None, object()):
            with self.assertRaises(fir.FirPhaseLatencyError):
                fir.render_yaml({'devices': {'x': value}})
        self.assertEqual(fir.render_yaml({'devices': {'x': 0.00001}}), 'devices:\n  x: 0.00001\n')


class CommandTests(unittest.TestCase):
    def test_safe_presets_give_0(self):
        for name in SAFE:
            code, out, err = cli('--preset', name)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('dsp_linter: pass, 0 violations, 0 warnings', out)

    def test_unsafe_presets_give_2(self):
        for name in UNSAFE:
            code, out, err = cli('--preset', name)
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err.startswith('refused: '))

    def test_json(self):
        for name in SAFE:
            code, out, _ = run_main('--preset', name, '--json')
            self.assertEqual((code, json.loads(out)), (0, fir.analyze(name)))

    def test_json_says_that_nothing_was_applied(self):
        found = json.loads(cli('--preset', TV, '--json')[1])
        self.assertIs(found['applied'], False)
        self.assertIs(found['live_sound_changed'], False)

    def test_json_refusal(self):
        code, out, err = run_main('--preset', UNSAFE[0], '--json')
        found = json.loads(out)
        self.assertEqual((code, found['refused'], found['error']['code']), (2, True, 'tweeter_protection'))
        self.assertIn(found['error']['message'], err)

    def test_emit_yaml(self):
        for name in SAFE:
            code, out, _ = run_main('--preset', name, '--emit-yaml')
            result = fir.analyze(name)
            self.assertEqual((code, out), (0, result['yaml']))
            self.assertEqual(lint_text(out, result['inputs'])['verdict'], 'pass')

    def test_emit_yaml_of_a_refused_plan_prints_none(self):
        self.assertEqual(run_main('--preset', UNSAFE[0], '--emit-yaml')[:2], (2, ''))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(fir.PRESETS)))
        found = json.loads(run_main('--list-presets', '--json')[1])['presets']
        self.assertEqual(tuple(item['name'] for item in found if item['refused']), UNSAFE)

    def test_all_fields_as_options(self):
        values = {'num_taps': 4096, 'phase_mode': 'mixed_phase', 'lowest_target_freq_hz': 60.0, 'use_case': 'tv_lipsync',
                  'sample_rate_hz': 96000, 'dsp_chunksize_samples': 512, 'limiter_db': -6.0, 'is_biamp_tweeter': True,
                  'tweeter_hpf_hz': 1500.0, 'enclosure_type': 'ported', 'fb_hz': 36.0, 'sub_hpf_hz': 30.0}
        code, out, _ = run_main(*options(values), '--json')
        self.assertEqual((code, json.loads(out)), (0, fir.analyze(values)))

    def test_fields_replace_those_of_the_preset(self):
        found = json.loads(run_main('--preset', MUSIC, '--num-taps', '2400', '--json')[1])
        self.assertEqual((found['inputs']['num_taps'], found['name']), (2400, MUSIC + ' (changed)'))
        found = json.loads(run_main('--preset', PA, '--enclosure-type', 'sealed', '--json')[1])
        self.assertEqual((found['inputs']['fb_hz'], found['inputs']['sub_hpf_hz']), (None, 18.0))

    def test_a_field_cannot_make_a_preset_unsafe(self):
        for args in (('--tweeter-hpf-hz', '500'), ('--allow-unsafe-tweeter-xover',), ('--limiter-db', '0')):
            self.assertEqual(run_main('--preset', MID_HIGH, *args)[0], 2, args)

    def test_usage_errors(self):
        for args in ((), ('--json',), ('--preset', 'nope'), ('--boost',), ('--num-taps', 'many'), ('--num-taps', '2048'),
                     ('--preset', TV, '--json', '--emit-yaml'), ('--list-presets', '--preset', TV)):
            self.assertEqual(run_main(*args)[0], 2, args)


class RepositoryTests(unittest.TestCase):
    def test_registered_in_synthetic_tests(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('fir_phase_latency_engine.py', tests)
        self.assertEqual(tests.count('fir_phase_latency_engine.py'), 1)

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(fir.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```text\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 5)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command.replace('\\\n', ' '))
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
