"""FIR convolution, pre-ringing and lip-sync latency engine. Synthetic: no audio device, network or host is used."""
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import fir_convolution_latency_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.fir_convolution_latency_engine'
GUIDE = ROOT / 'docs/fir-convolution-latency-engine.md'
SPOTIFY, TV = 'spotify_iir_low_latency_48k', 'garage_tv_lipsync_check_min_phase'
HEAVY, PI = 'heavy_16k_linear_fir_prering_warning', 'raspberry_pi_96k_cpu_budget_check'
SAFE = {SPOTIFY: 'PASS', TV: 'PASS', HEAVY: 'FAIL', PI: 'WARN'}
UNSAFE = ('unsafe_non_pow2_chunksize', 'unsafe_positive_fir_gain')
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '1', None, [], {}, 1j, 10 ** 400)


def plan(**values):
    return {'num_taps': 16384, 'phase_mode': 'linear_phase', **values}


def peq(**values):
    return {'type': 'Peaking', 'freq_hz': 50.0, 'q': 3.0, 'gain_db': -3.0, **values}


def codes(report):
    return [item['code'] for item in report['flags']]


def run(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


class Case(unittest.TestCase):
    def refused(self, values, field, code='invalid_argument'):
        with self.assertRaises(engine.FirLatencyError) as caught:
            engine.analyze(values)
        self.assertEqual(caught.exception.code, code)
        self.assertIn(field, caught.exception.message)

    def refuse_each(self, field, values, **others):
        for value in values:
            with self.subTest(value=repr(value)[:40]):
                self.refused(plan(**{**others, field: value}), field)


class Resolution(Case):
    def test_df_is_rate_over_taps(self):
        for rate in engine.SAMPLE_RATES_HZ:
            for taps in (64, 1000, 16384, 262144):
                with self.subTest(rate=rate, taps=taps):
                    report = engine.analyze(plan(sample_rate_hz=rate, num_taps=taps))
                    self.assertEqual(report['resolution']['df_hz'], rate / taps)

    def test_max_q_is_target_over_df(self):
        result = engine.analyze(plan(target_modal_hz=42.0))['resolution']
        self.assertAlmostEqual(result['max_resolvable_q_at_target'], 42.0 * 16384 / 48000)

    def test_peak_at_max_q_is_one_step_wide(self):
        q = engine.max_resolvable_q(60.0, 8192, 48000)
        self.assertAlmostEqual(60.0 / q, engine.frequency_resolution_hz(8192, 48000))

    def test_min_taps(self):
        for rate, taps in ((44100, 14700), (48000, 16000), (88200, 29400), (96000, 32000), (192000, 64000)):
            self.assertEqual(engine.min_taps_for_resolution(rate), taps)

    def test_min_taps_rounds_up(self):
        self.assertEqual(engine.min_taps_for_resolution(48000, 7.0), 6858)

    def test_min_taps_is_the_threshold(self):
        self.assertTrue(engine.analyze(plan(num_taps=16000))['resolution']['meets_modal_resolution'])
        self.assertFalse(engine.analyze(plan(num_taps=15999))['resolution']['meets_modal_resolution'])

    def test_coarse_bass_is_flagged(self):
        self.assertIn('COARSE_BASS_RESOLUTION', codes(engine.analyze(plan(num_taps=15999))))
        self.assertNotIn('COARSE_BASS_RESOLUTION', codes(engine.analyze(plan(num_taps=16000))))

    def test_short_filter_above_the_bass_is_fine(self):
        report = engine.analyze(plan(num_taps=1024, lowest_corrected_hz=300.0))
        self.assertEqual(report['flags'], [])

    def test_not_applicable_to_iir(self):
        result = engine.analyze({'phase_mode': 'iir_biquad_only', 'num_taps': 1024})['resolution']
        self.assertFalse(result['applicable'])
        self.assertIsNone(result['df_hz'])
        self.assertIsNone(result['max_resolvable_q_at_target'])


class Latency(Case):
    def test_linear_phase_delay_is_exact(self):
        for rate in engine.SAMPLE_RATES_HZ:
            for taps in (64, 4097, 65536):
                with self.subTest(rate=rate, taps=taps):
                    self.assertEqual(engine.fir_group_delay_ms('linear_phase', taps, rate),
                                     1000.0 * (taps - 1) / (2 * rate))

    def test_16384_taps_at_48k(self):
        self.assertAlmostEqual(engine.fir_group_delay_ms('linear_phase', 16384, 48000), 170.65625, places=9)

    def test_16384_linear_taps_fail_tv_without_any_other_part(self):
        report = engine.analyze(plan(use_case='garage_tv_video', chunksize=16))
        self.assertFalse(report['latency']['pass'])
        self.assertEqual(report['verdict'], 'FAIL')
        self.assertIn('LATENCY_BUDGET_EXCEEDED', codes(report))

    def test_minimum_phase_adds_no_delay(self):
        self.assertEqual(engine.fir_group_delay_ms('minimum_phase', 16384, 48000), 0.0)

    def test_iir_adds_no_delay(self):
        for taps in (None, 0, 16384):
            self.assertEqual(engine.fir_group_delay_ms('iir_biquad_only', taps, 48000), 0.0)

    def test_hybrid_has_the_linear_delay(self):
        self.assertEqual(engine.fir_group_delay_ms('hybrid_min_bass_lin_mid', 4096, 48000),
                         engine.fir_group_delay_ms('linear_phase', 4096, 48000))

    def test_chunk_latency(self):
        self.assertAlmostEqual(engine.chunk_latency_ms(1024, 48000), 21.3333333333)
        self.assertEqual(engine.chunk_latency_ms(960, 96000), 10.0)

    def test_total_is_the_sum_of_the_parts(self):
        latency = engine.analyze(plan(source_codec_ms=10, pipewire_buffer_ms=5.5, dac_ms=1.25))['latency']
        self.assertAlmostEqual(latency['total_ms'], 10 + 5.5 + 1.25 + 1024 / 48 + 170.65625, places=6)

    def test_threshold_itself_passes(self):
        for name, target in engine.LATENCY_TARGETS_MS.items():
            with self.subTest(name=name):
                values = {'sample_rate_hz': 96000, 'chunksize': 512, 'use_case': name}
                chunk = engine.chunk_latency_ms(512, 96000)
                self.assertTrue(engine.analyze({**values, 'dac_ms': target - chunk})['latency']['pass'])
                self.assertFalse(engine.analyze({**values, 'dac_ms': target - chunk + 0.001})['latency']['pass'])

    def test_targets(self):
        self.assertEqual(engine.LATENCY_TARGETS_MS,
                         {'music_streaming': 500.0, 'garage_tv_video': 45.0, 'live_mic_or_gaming': 20.0})

    def test_all_use_cases_are_reported(self):
        latency = engine.analyze(engine.preset_plan(TV))['latency']
        self.assertEqual({name: item['pass'] for name, item in latency['all_use_cases'].items()},
                         {'music_streaming': True, 'garage_tv_video': True, 'live_mic_or_gaming': False})

    def test_live_use(self):
        values = {'use_case': 'live_mic_or_gaming', 'pipewire_buffer_ms': 5.333, 'dac_ms': 1.0}
        self.assertEqual(engine.analyze({**values, 'chunksize': 128})['verdict'], 'PASS')
        self.assertEqual(engine.analyze({**values, 'chunksize': 1024})['verdict'], 'FAIL')

    def test_margin_and_total_without_fir(self):
        latency = engine.analyze(engine.preset_plan(HEAVY))['latency']
        self.assertAlmostEqual(latency['margin_ms'], 45 - latency['total_ms'])
        self.assertAlmostEqual(latency['total_without_fir_delay_ms'], latency['total_ms'] - 170.65625)

    def test_advice_names_the_fir_only_if_it_is_the_cause(self):
        heavy = engine.analyze(engine.preset_plan(HEAVY))
        self.assertIn('minimum_phase', heavy['recommendations'][0])
        codec = engine.analyze({'use_case': 'garage_tv_video', 'source_codec_ms': 150})
        self.assertNotIn('minimum_phase', codec['recommendations'][0])

    def test_channel_delay_over_the_budget_is_flagged(self):
        values = {'use_case': 'garage_tv_video', 'dac_ms': 20.0}
        self.assertEqual(codes(engine.analyze({**values, 'delays_ms': [5.0, 0.0]})), ['CHANNEL_DELAY_OVER_BUDGET'])
        self.assertEqual(codes(engine.analyze({**values, 'delays_ms': [1.0, 0.0]})), [])


class PreRinging(Case):
    def test_time_is_half_a_period(self):
        for freq, expected in ((30.0, 1000 / 60), (125.0, 4.0), (200.0, 2.5)):
            self.assertAlmostEqual(engine.prering_ms(freq), expected)

    def test_linear_phase_below_200_hz_is_flagged(self):
        for freq in (20.0, 125.0, 199.9):
            with self.subTest(freq=freq):
                report = engine.analyze(plan(lowest_corrected_hz=freq))
                self.assertIn('AUDIBLE_PRERINGING_RISK', codes(report))
                self.assertTrue(report['prering']['audible_prering_risk'])

    def test_linear_phase_from_200_hz_is_clean(self):
        for freq in (200.0, 1000.0):
            self.assertNotIn('AUDIBLE_PRERINGING_RISK', codes(engine.analyze(plan(lowest_corrected_hz=freq))))

    def test_other_modes_are_clean(self):
        for mode in engine.PHASE_MODES[1:]:
            with self.subTest(mode=mode):
                report = engine.analyze(plan(phase_mode=mode, lowest_corrected_hz=20.0))
                self.assertNotIn('AUDIBLE_PRERINGING_RISK', codes(report))
                self.assertFalse(report['prering']['audible_prering_risk'])
                self.assertFalse(report['prering']['exceeds_pre_masking'])

    def test_masking_threshold(self):
        self.assertFalse(engine.analyze(plan(lowest_corrected_hz=125.0))['prering']['exceeds_pre_masking'])
        self.assertTrue(engine.analyze(plan(lowest_corrected_hz=124.0))['prering']['exceeds_pre_masking'])

    def test_recommendation(self):
        text = ' '.join(engine.analyze(plan())['recommendations'])
        for word in ('minimum_phase', 'iir_biquad_only', 'Schroeder'):
            self.assertIn(word, text)

    def test_risk_alone_is_a_warning(self):
        self.assertEqual(engine.analyze(plan())['verdict'], 'WARN')


class Cpu(Case):
    def load(self, **values):
        return engine.estimate_cpu_percent(engine.parse_plan(plan(**values)))

    def rising(self, values):
        self.assertEqual(values, sorted(set(values)))

    def test_rises_with_sample_rate(self):
        for mode in engine.PHASE_MODES:
            self.rising([self.load(phase_mode=mode, sample_rate_hz=rate) for rate in engine.SAMPLE_RATES_HZ])

    def test_is_proportional_to_sample_rate(self):
        self.assertAlmostEqual(self.load(sample_rate_hz=96000), 2 * self.load(sample_rate_hz=48000))

    def test_rises_with_channels(self):
        for mode in engine.PHASE_MODES:
            self.rising([self.load(phase_mode=mode, channels=count) for count in (1, 2, 4, 8, 32)])

    def test_each_channel_costs_the_same(self):
        one, two, three = (self.load(channels=count) for count in (1, 2, 3))
        self.assertAlmostEqual(two - one, three - two)

    def test_rises_with_taps(self):
        self.rising([self.load(num_taps=taps) for taps in (1024, 4096, 16384, 65536, 262144)])

    def test_falls_with_chunksize_for_a_long_filter(self):
        self.rising([self.load(num_taps=65536, chunksize=size) for size in (4096, 1024, 256, 64)])

    def test_platform_order(self):
        self.rising([self.load(cpu_platform=name) for name in ('mini_pc_x86', 'raspberry_pi_4', 'low_power_sbc')])

    def test_iir_ignores_taps_and_costs_less(self):
        self.assertEqual(self.load(phase_mode='iir_biquad_only'), self.load(phase_mode='iir_biquad_only', num_taps=64))
        self.assertLess(self.load(phase_mode='iir_biquad_only'), self.load())

    def test_eq_costs(self):
        self.assertGreater(self.load(eq=[peq()]), self.load())

    def test_status_thresholds(self):
        for percent, expected in ((0, 'OK'), (70.0, 'OK'), (70.01, 'WARN'), (90.0, 'WARN'), (90.01, 'CRITICAL')):
            self.assertEqual(engine.cpu_status(percent), expected)

    def test_critical_load_fails(self):
        report = engine.analyze(plan(phase_mode='minimum_phase', sample_rate_hz=192000, num_taps=262144, channels=8))
        self.assertEqual(codes(report), ['CPU_CRITICAL'])
        self.assertEqual(report['verdict'], 'FAIL')
        self.assertGreater(report['cpu']['load_percent'], 100)


class Refusals(Case):
    def test_sample_rate(self):
        self.refuse_each('sample_rate_hz', (0, -48000, 8000, 47999, 176400, 48000.0, *NOT_NUMBERS))

    def test_chunksize_not_a_power_of_two(self):
        self.refuse_each('chunksize', (17, 1000, 1023, 1025, 65535))

    def test_chunksize_range_and_type(self):
        self.refuse_each('chunksize', (0, -1, -1024, 8, 131072, 1024.0, *NOT_NUMBERS))

    def test_taps(self):
        for mode in engine.PHASE_MODES[:3]:
            self.refuse_each('num_taps', (0, -1, 63, 262145, 4096.0, *NOT_NUMBERS), phase_mode=mode)

    def test_taps_limits_are_allowed(self):
        for taps in (64, 262144):
            self.assertEqual(engine.parse_plan(plan(num_taps=taps)).num_taps, taps)

    def test_taps_are_optional_only_for_iir(self):
        self.assertEqual(engine.analyze({})['verdict'], 'PASS')
        self.refused({'phase_mode': 'minimum_phase'}, 'num_taps')
        self.refused({'num_taps': -1}, 'num_taps')

    def test_channels(self):
        self.refuse_each('channels', (0, -1, 33, 2.0, *NOT_NUMBERS))

    def test_frequencies(self):
        for field in ('target_modal_hz', 'lowest_corrected_hz'):
            self.refuse_each(field, (0, -40.0, 9.9, 20001, *NOT_NUMBERS))

    def test_latency_parts(self):
        for field in ('source_codec_ms', 'pipewire_buffer_ms', 'dac_ms'):
            self.refuse_each(field, (-0.001, -5, 5001, *NOT_NUMBERS))

    def test_choices(self):
        for field in ('phase_mode', 'cpu_platform', 'use_case'):
            self.refuse_each(field, ('', 'other', None, 1, True, [], {}))

    def test_positive_fir_gain(self):
        self.refuse_each('fir_gain_db', (0.001, 3.0, -24.1, *NOT_NUMBERS))

    def test_positive_eq_gain(self):
        for kind in engine.EQ_TYPES:
            for gain in (0.01, 6.0, *NOT_NUMBERS):
                self.refused(plan(eq=[peq(type=kind, q=0.7, gain_db=gain)]), 'eq[0].gain_db')

    def test_shelf_q(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.refused(plan(eq=[peq(type=kind, q=0.7072)]), 'eq[0].q')
            self.assertTrue(engine.analyze(plan(eq=[peq(type=kind, q=0.7071)]))['config'])

    def test_eq_shape(self):
        for value in (None, {}, 'x', [peq()] * 17):
            self.refused(plan(eq=value), 'eq')
        self.refused(plan(eq=[None]), 'eq[0]')
        self.refused(plan(eq=[{'type': 'Peaking'}]), 'eq[0]')
        self.refused(plan(eq=[peq(type='Highpass')]), 'eq[0].type')
        self.refused(plan(eq=[peq(boost=1)]), 'boost', 'unknown_field')

    def test_limiter(self):
        self.refuse_each('limiter_dbfs', (0, -0.09, -12.01, 3.0, *NOT_NUMBERS))
        for value in (-12.0, -0.1):
            self.assertTrue(engine.analyze(plan(limiter_dbfs=value))['config'])

    def test_delays(self):
        for value in (-0.001, 20.1, *NOT_NUMBERS):
            self.refused(plan(delays_ms=[0.0, value]), 'delays_ms[1]')
        for value in (None, 1.0, [1.0], [0.0] * 3):
            self.refused(plan(delays_ms=value), 'delays_ms')

    def test_unknown_fields(self):
        self.refused(plan(gain=1), 'gain', 'unknown_field')
        self.refused({1: 2}, 'unknown field', 'unknown_field')

    def test_plan_must_be_an_object(self):
        for value in (None, [], 'x', 1):
            self.refused(value, 'plan')

    def test_unknown_preset(self):
        for name in ('other', None, []):
            with self.assertRaises(engine.FirLatencyError) as caught:
                engine.preset_plan(name)
            self.assertEqual(caught.exception.code, 'unknown_preset')


class Configuration(Case):
    def clean(self, config):
        lint = lint_dsp_config(config)
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))

    def test_every_safe_preset_lints_clean(self):
        for name in SAFE:
            with self.subTest(name=name):
                report = engine.analyze(engine.preset_plan(name))
                self.clean(report['config'])
                self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_every_rate_lints_clean_with_everything_on(self):
        for rate in engine.SAMPLE_RATES_HZ:
            with self.subTest(rate=rate):
                self.clean(engine.build_camilladsp_config(plan(
                    sample_rate_hz=rate, channels=3, fir_gain_db=-2, delays_ms=[0, 1.5, 20],
                    eq=[peq(), peq(type='Lowshelf', q=0.7), peq(type='Highshelf', q=0.5, freq_hz=20000)])))

    def test_devices(self):
        devices = engine.build_camilladsp_config(plan(chunksize=512, channels=4, sample_rate_hz=88200))['devices']
        self.assertEqual((devices['chunksize'], devices['samplerate'], devices['volume_limit']), (512, 88200, 0.0))
        self.assertEqual((devices['capture']['device'], devices['playback']['device']),
                         ('hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'))
        self.assertEqual((devices['capture']['channels'], devices['playback']['channels']), (4, 4))

    def test_limiter_is_last_on_every_channel(self):
        config = engine.build_camilladsp_config(plan(channels=3, limiter_dbfs=-3, eq=[peq()], delays_ms=[1, 0, 2]))
        self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1], [2]])
        self.assertTrue(all(step['names'][-1] == 'limiter' for step in config['pipeline']))
        self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -3.0)

    def test_nothing_boosts(self):
        for name in SAFE:
            for item in engine.build_camilladsp_config(engine.preset_plan(name))['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0.0), 0.0)

    def test_trim_and_delays_are_applied(self):
        config = engine.build_camilladsp_config(plan(fir_gain_db=-4, delays_ms=[0, 2.5]))
        self.assertEqual(config['filters']['trim']['parameters']['gain'], -4.0)
        self.assertEqual([step['names'] for step in config['pipeline']],
                         [['trim', 'limiter'], ['trim', 'delay_1', 'limiter']])

    def test_yaml_says_that_the_fir_is_missing(self):
        self.assertIn('NOT in here', engine.emit_camilladsp_yaml(plan()))
        self.assertNotIn('NOT in here', engine.emit_camilladsp_yaml({}))
        self.assertNotIn('Conv', engine.emit_camilladsp_yaml(plan()))

    def test_yaml_holds_the_requested_chunksize(self):
        self.assertIn('\n  chunksize: 4096\n', engine.emit_camilladsp_yaml(plan(chunksize=4096)))


class Presets(Case):
    def test_verdicts(self):
        self.assertEqual({row['name']: row['verdict'] for row in engine.list_presets()},
                         {**SAFE, **dict.fromkeys(UNSAFE, 'REFUSED')})

    def test_heavy_preset(self):
        report = engine.analyze(engine.preset_plan(HEAVY))
        self.assertEqual(codes(report), ['LATENCY_BUDGET_EXCEEDED', 'AUDIBLE_PRERINGING_RISK'])
        self.assertAlmostEqual(report['latency']['fir_group_delay_ms'], 170.65625)

    def test_pi_preset_warns_for_cpu_only(self):
        self.assertEqual(codes(engine.analyze(engine.preset_plan(PI))), ['CPU_WARN'])

    def test_preset_plan_is_a_copy(self):
        engine.preset_plan(SPOTIFY)['eq'].clear()
        self.assertTrue(engine.preset_plan(SPOTIFY)['eq'])

    def test_report_is_repeatable_and_does_not_change_its_input(self):
        values = engine.preset_plan(HEAVY)
        self.assertEqual(engine.analyze(values), engine.analyze(values))
        self.assertEqual(values, engine.preset_plan(HEAVY))


class CommandLine(Case):
    def with_file(self, text, *args):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'plan.json'
            path.write_text(text, encoding='utf-8')
            return run('--input', str(path), *args)

    def test_json_of_every_safe_preset(self):
        for name, verdict in SAFE.items():
            with self.subTest(name=name):
                result = run('--preset', name, '--json')
                self.assertEqual((result.returncode, result.stderr), (int(verdict == 'FAIL'), ''))
                self.assertEqual(json.loads(result.stdout), engine.analyze(engine.preset_plan(name)))

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            with self.subTest(name=name):
                text, data = run('--preset', name), run('--preset', name, '--json')
                self.assertEqual((text.returncode, text.stdout, data.returncode), (2, '', 2))
                self.assertTrue(text.stderr.startswith('error: '))
                self.assertEqual(json.loads(data.stdout)['error']['code'], 'invalid_argument')
                self.assertEqual(run('--preset', name, '--yaml').stdout, '')

    def test_yaml(self):
        result = run('--preset', HEAVY, '--yaml')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, engine.emit_camilladsp_yaml(engine.preset_plan(HEAVY)))

    def test_list_presets(self):
        self.assertEqual(json.loads(run('--list-presets', '--json').stdout), engine.list_presets())
        text = run('--list-presets')
        self.assertEqual((text.returncode, len(text.stdout.splitlines())), (0, len(engine.PRESETS)))

    def test_input_file(self):
        result = self.with_file(json.dumps(plan(phase_mode='minimum_phase')), '--json')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['inputs']['num_taps'], 16384)

    def test_unsafe_input_files_exit_2(self):
        for text in ('{', '[]', '{"dac_ms": NaN}', '{"other": 1}', '{"chunksize": 1000}', '{"channels": true}',
                     '{"delays_ms": [-1, 0]}', '{"limiter_dbfs": 0}'):
            with self.subTest(text=text):
                result = self.with_file(text)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertNotIn('Traceback', result.stderr)

    def test_wrong_arguments_exit_2(self):
        for args in ((), ('--preset', 'other'), ('--input', '/nonexistent/plan.json'), ('--other',),
                     ('--preset', SPOTIFY, '--json', '--yaml'), ('--preset', SPOTIFY, '--list-presets'),
                     ('--list-presets', '--yaml')):
            with self.subTest(args=args):
                result = run(*args)
                self.assertEqual((result.returncode, len(result.stderr.splitlines())), (2, 1))


class Guide(Case):
    def test_examples_print_what_the_guide_shows(self):
        examples = re.findall(r'```sh\n(python3 -m [^\n]+)\n```\n\n```(?:text|yaml)\n(.*?)```',
                              GUIDE.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(examples), 6)
        for command, shown in examples:
            with self.subTest(command=command):
                python, _, module, *args = shlex.split(command)
                self.assertEqual((python, module), ('python3', MODULE))
                result = run(*args)
                self.assertEqual(result.stdout + result.stderr, shown)

    def test_input_example_is_accepted(self):
        example = re.search(r'```json\n(.*?)```', GUIDE.read_text(encoding='utf-8'), re.S)[1]
        self.assertEqual(engine.analyze(json.loads(example))['verdict'], 'PASS')


if __name__ == '__main__':
    unittest.main()
