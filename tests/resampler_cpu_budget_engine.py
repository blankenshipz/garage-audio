"""Resampler and CPU budget engine. Synthetic, standard library only; no device is opened and nothing is played."""
import ast
import copy
import itertools
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import resampler_cpu_budget_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.resampler_cpu_budget_engine'
DOC = ROOT / 'docs' / 'resampler-cpu-budget-engine.md'
SAFE, TIGHT, OVERLOAD = 'SAFE_HEADROOM', 'TIGHT_MARGIN_WARN', 'XRUN_RISK_OVERLOAD'
SPOTIFY, HEAVY = 'rpi4_spotify_44k_to_48k_safe', 'rpi4_192k_accurate_fir_overload'
CROSSOVER, LIPSYNC = 'n100_8ch_active_crossover_balanced', 'rpi5_low_latency_tv_lipsync'
PRESETS = {SPOTIFY: SAFE, HEAVY: OVERLOAD, CROSSOVER: SAFE, LIPSYNC: SAFE}
UNSAFE = ('unsafe_chunksize_16', 'unsafe_samplerate_99999')
BUILTIN = ('raspberry_pi_4', 'raspberry_pi_5', 'intel_n100_minipc', 'x86_quad_core_desktop')
BUSY = {'capture_rate_hz': 44100, 'biquad_count_per_ch': 10, 'fir_taps_per_ch': 8192}
CUT = {'type': 'Peaking', 'freq_hz': 63.0, 'q': 2.0, 'gain_db': -4.0}


def loads(**values):
    return engine.stage_loads({**BUSY, **values})


def total(**values):
    return engine.total_cpu_pct({**BUSY, **values})


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, text=True, timeout=60,
                          capture_output=True)


class Case(unittest.TestCase):
    def refused(self, field, **values):
        with self.assertRaises(engine.ResamplerBudgetError) as caught:
            engine.analyze(values)
        self.assertIn(field, caught.exception.message)
        return caught.exception


class Hosts(Case):
    def test_builtin_profiles(self):
        self.assertEqual(tuple(engine.HOSTS), BUILTIN)
        for host in engine.HOSTS.values():
            self.assertGreater(host.single_core_mflops, 0)
            self.assertGreater(host.wakeup_us, 0)

    def test_only_the_pis_are_sbcs(self):
        self.assertEqual([engine.HOSTS[name].is_sbc for name in BUILTIN], [True, True, False, False])

    def test_faster_host_has_lower_load(self):
        found = [total(host=name) for name in BUILTIN]
        self.assertEqual(found, sorted(found, reverse=True))
        self.assertEqual(len(set(found)), 4)

    def test_faster_host_is_lower_in_every_stage(self):
        for slow, fast in itertools.pairwise(BUILTIN):
            for stage, value in loads(host=slow).items():
                self.assertGreater(value, loads(host=fast)[stage], stage)

    def test_custom_scales_with_mflops(self):
        slow = loads(host='custom', single_core_mflops=1000)
        fast = loads(host='custom', single_core_mflops=2000)
        for stage in ('resampler', 'biquad_iir', 'fir_convolution', 'limiter_and_conversion'):
            self.assertAlmostEqual(slow[stage], 2 * fast[stage])
        self.assertEqual(slow['alsa_os_overhead'], fast['alsa_os_overhead'])

    def test_custom_needs_mflops(self):
        self.refused('single_core_mflops', host='custom')

    def test_custom_mflops_must_be_positive(self):
        for value in (0, -1.0, True, '1000', float('nan'), float('inf')):
            self.refused('single_core_mflops', host='custom', single_core_mflops=value)

    def test_tiny_mflops_still_gives_json(self):
        report = engine.analyze({'host': 'custom', 'single_core_mflops': 0.001, **BUSY})
        json.dumps(report, allow_nan=False)
        self.assertFalse(report['recommended_config']['converged'])

    def test_custom_is_treated_as_sbc_unless_told(self):
        values = {'host': 'custom', 'single_core_mflops': 5000, 'chunksize': 128, 'queuelimit': 1}
        self.assertEqual(engine.analyze(values)['classification'], TIGHT)
        self.assertEqual(engine.analyze({**values, 'is_sbc': False})['classification'], SAFE)
        self.refused('is_sbc', **values, is_sbc=1)

    def test_custom_fields_only_for_custom(self):
        self.refused('only for the host custom', single_core_mflops=1000)
        self.refused('only for the host custom', is_sbc=False)

    def test_default_ceiling(self):
        for name in BUILTIN:
            self.assertEqual(engine.parse_config({'host': name}).safe_cpu_ceiling_pct, 60.0)
        self.assertEqual(engine.parse_config({'host': 'custom', 'single_core_mflops': 1}).safe_cpu_ceiling_pct, 60.0)


class Cost(Case):
    def test_hand_computed_stages(self):
        found = loads(chunksize=1024, fir_taps_per_ch=0, resampler='Balanced')
        # Pi 4: 1e9 flops a second. 2 channels at 48 kHz are 96000 samples a second.
        self.assertAlmostEqual(found['resampler'], 100 * 2 * 192 * 3 * 96000 / 1e9)
        self.assertAlmostEqual(found['biquad_iir'], 100 * 9 * 10 * 96000 / 1e9)
        self.assertAlmostEqual(found['limiter_and_conversion'], 100 * 28 * 96000 / 1e9)
        self.assertAlmostEqual(found['alsa_os_overhead'], 100 * 60e-6 / (1024 / 48000))
        self.assertEqual(found['fir_convolution'], 0.0)

    def test_hand_computed_fir(self):
        # Chunks of 1024: two FFTs of 2048 points (2.5 n log2 n) and 8 partitions of 1025 bins, 8 flops each.
        per_chunk = 2 * 2.5 * 2048 * 11 + 8 * 8 * 1025
        self.assertAlmostEqual(loads(chunksize=1024)['fir_convolution'], 100 * per_chunk / 1024 * 96000 / 1e9)

    def test_resampler_tiers_ordered(self):
        self.assertEqual(engine.resampler_flops_per_frame('None'), 0)
        found = [engine.resampler_flops_per_frame(name) for name in ('None', 'Fast', 'Balanced', 'Accurate')]
        self.assertEqual(found, sorted(set(found)))

    def test_resampler_tiers_ordered_in_total(self):
        found = [total(resampler=name) for name in ('Fast', 'Balanced', 'Accurate')]
        self.assertEqual(found, sorted(set(found)))

    def test_resampler_inactive_when_rates_match(self):
        for profile in ('None', 'Fast', 'Balanced', 'Accurate'):
            values = {**BUSY, 'capture_rate_hz': 48000, 'resampler': profile}
            self.assertEqual(engine.stage_loads(values)['resampler'], 0.0)
            self.assertEqual(engine.latency_breakdown(values)['resampler_group_delay_ms'], 0.0)
            self.assertFalse(engine.analyze(values)['resampler_active'])

    def test_sample_rate_scaling(self):
        low, high = loads(samplerate_hz=96000), loads(samplerate_hz=192000)
        for stage, value in low.items():
            self.assertAlmostEqual(high[stage], 2 * value, msg=stage)

    def test_every_rate_step_costs_more(self):
        found = [total(capture_rate_hz=176400 if rate != 176400 else 192000, samplerate_hz=rate)
                 for rate in engine.SAMPLE_RATES_HZ]
        self.assertEqual(found, sorted(set(found)))

    def test_channel_scaling(self):
        two, eight = loads(channel_count=2), loads(channel_count=8)
        for stage in ('resampler', 'biquad_iir', 'fir_convolution', 'limiter_and_conversion'):
            self.assertAlmostEqual(eight[stage], 4 * two[stage])
        self.assertEqual(eight['alsa_os_overhead'], two['alsa_os_overhead'])

    def test_biquad_scaling(self):
        self.assertAlmostEqual(loads(biquad_count_per_ch=40)['biquad_iir'], 4 * loads()['biquad_iir'])
        self.assertEqual(loads(biquad_count_per_ch=0)['biquad_iir'], 0.0)

    def test_more_taps_cost_more(self):
        found = [loads(fir_taps_per_ch=taps)['fir_convolution'] for taps in (0, 1024, 8192, 65536, 131072)]
        self.assertEqual(found, sorted(set(found)))

    def test_larger_chunks_make_long_fir_cheaper(self):
        found = [loads(fir_taps_per_ch=65536, chunksize=size)['fir_convolution'] for size in (128, 512, 2048, 8192)]
        self.assertEqual(found, sorted(set(found), reverse=True))

    def test_overhead_is_inverse_to_chunksize(self):
        for size in (64, 256, 1024, 8192):
            self.assertAlmostEqual(loads(chunksize=size)['alsa_os_overhead'],
                                   2 * loads(chunksize=2 * size)['alsa_os_overhead'])

    def test_total_is_the_sum(self):
        report = engine.analyze(BUSY)
        self.assertAlmostEqual(sum(report['cpu']['stages_pct'].values()), report['cpu']['total_pct'], places=3)
        self.assertAlmostEqual(report['cpu']['headroom_to_ceiling_pct'], 60 - report['cpu']['total_pct'], places=3)

    def test_deterministic(self):
        self.assertEqual(engine.analyze(BUSY), engine.analyze(copy.deepcopy(BUSY)))


class Latency(Case):
    def test_buffer_and_queue(self):
        found = engine.latency_breakdown({'chunksize': 1024, 'queuelimit': 3})
        self.assertAlmostEqual(found['alsa_buffer_ms'], 64.0)
        self.assertAlmostEqual(found['queue_depth_ms'], 1024 * 2 / 48)
        self.assertAlmostEqual(found['chunk_period_ms'], 1024 / 48)
        self.assertAlmostEqual(found['total_round_trip_ms'], 64.0)

    def test_buffer_at_44100(self):
        found = engine.latency_breakdown({'samplerate_hz': 44100, 'capture_rate_hz': 44100, 'chunksize': 512,
                                          'queuelimit': 2})
        self.assertAlmostEqual(found['alsa_buffer_ms'], 23.219954648526)

    def test_queue_of_one_has_no_depth(self):
        self.assertEqual(engine.latency_breakdown({'queuelimit': 1})['queue_depth_ms'], 0.0)

    def test_resampler_delay_is_half_the_sinc_at_the_capture_rate(self):
        for profile, half in (('Fast', 64), ('Balanced', 96), ('Accurate', 128)):
            found = engine.latency_breakdown({'capture_rate_hz': 96000, 'resampler': profile})
            self.assertAlmostEqual(found['resampler_group_delay_ms'], half / 96)

    def test_fir_delay(self):
        self.assertAlmostEqual(engine.latency_breakdown({'fir_taps_per_ch': 4801})['fir_ms'], 50.0)
        self.assertEqual(engine.latency_breakdown({'fir_taps_per_ch': 0})['fir_ms'], 0.0)

    def test_total_does_not_count_the_queue_twice(self):
        found = engine.latency_breakdown({**BUSY, 'queuelimit': 4})
        self.assertAlmostEqual(found['total_round_trip_ms'],
                               found['alsa_buffer_ms'] + found['resampler_group_delay_ms'] + found['fir_ms'])


class Classification(Case):
    def kind(self, cpu=10.0, chunk=10.0, buffer=20.0, sbc=True, ceiling=60.0):
        return engine.classify(cpu, chunk, buffer, is_sbc=sbc, ceiling_pct=ceiling)[0]

    def test_cpu_boundaries(self):
        for cpu, expected in ((60.0, SAFE), (60.001, TIGHT), (80.0, TIGHT), (80.001, OVERLOAD)):
            self.assertEqual(self.kind(cpu), expected, cpu)

    def test_ceiling_is_used(self):
        self.assertEqual(self.kind(31, ceiling=30), TIGHT)
        self.assertEqual(self.kind(29, ceiling=30), SAFE)

    def test_overload_wins_over_a_high_ceiling(self):
        self.assertEqual(self.kind(80, ceiling=90), SAFE)
        self.assertEqual(self.kind(81, ceiling=90), OVERLOAD)

    def test_small_buffer_on_sbc(self):
        self.assertEqual(self.kind(chunk=2, buffer=4.999), TIGHT)
        self.assertEqual(self.kind(chunk=2, buffer=5.0), SAFE)

    def test_small_buffer_on_pc(self):
        self.assertEqual(self.kind(chunk=2, buffer=4.0, sbc=False), SAFE)

    def test_starvation(self):
        for sbc in (True, False):
            self.assertEqual(self.kind(chunk=0.999, buffer=16, sbc=sbc), OVERLOAD)
            self.assertEqual(self.kind(chunk=1.5, buffer=1.999, sbc=sbc), OVERLOAD)
        self.assertEqual(self.kind(chunk=1.0, buffer=2.0, sbc=False), SAFE)

    def test_reasons(self):
        self.assertEqual(engine.classify(10, 10, 20, is_sbc=True), (SAFE, []))
        self.assertEqual(len(engine.classify(99, 0.1, 0.1, is_sbc=True)[1]), 2)

    def test_through_analyze(self):
        self.assertEqual(engine.analyze({'chunksize': 64, 'queuelimit': 1})['classification'], OVERLOAD)
        self.assertEqual(engine.analyze({'chunksize': 64, 'queuelimit': 2})['classification'], TIGHT)
        self.assertEqual(engine.analyze({'chunksize': 64, 'queuelimit': 2, 'host': 'intel_n100_minipc'})
                         ['classification'], SAFE)


class AutoTune(Case):
    def test_safe_is_unchanged(self):
        for name, kind in PRESETS.items():
            if kind == SAFE:
                report = engine.analyze_preset(name)
                tuned = report['recommended_config']
                self.assertEqual((tuned['changed'], tuned['steps'], tuned['converged']), (False, [], True))
                self.assertEqual(tuned['config'], report['config'])

    def test_overload_preset_converges(self):
        report = engine.analyze_preset(HEAVY)
        tuned = report['recommended_config']
        self.assertEqual(report['classification'], OVERLOAD)
        self.assertEqual((tuned['classification'], tuned['converged']), (SAFE, True))
        self.assertLessEqual(tuned['cpu']['total_pct'], 60)
        config = tuned['config']
        self.assertEqual((config['samplerate_hz'], config['chunksize'], config['resampler'],
                          config['fir_taps_per_ch']), (48000, 1024, 'Balanced', 16384))

    def test_rate_lock_keeps_the_fir_duration(self):
        report = engine.analyze_preset(HEAVY)
        self.assertAlmostEqual(report['latency']['fir_ms'], report['recommended_config']['latency']['fir_ms'],
                               delta=0.02)
        self.assertTrue(any('make them again' in note for note in report['notes']))

    def test_small_buffer_only_grows_as_needed(self):
        tuned = engine.analyze({'chunksize': 64, 'queuelimit': 2})['recommended_config']
        self.assertEqual((tuned['config']['chunksize'], tuned['classification']), (128, SAFE))

    def test_accurate_steps_to_balanced_first(self):
        config, steps = engine.auto_tune({'capture_rate_hz': 44100, 'resampler': 'Accurate', 'channel_count': 7})
        self.assertEqual((config.resampler, config.samplerate_hz), ('Balanced', 48000))
        self.assertEqual(len(steps), 1)

    def test_balanced_steps_to_fast(self):
        config, _ = engine.auto_tune({'capture_rate_hz': 44100, 'channel_count': 12})
        self.assertEqual(config.resampler, 'Fast')
        self.assertEqual(engine.analyze(config)['classification'], SAFE)

    def test_rate_lock_without_a_resampler_adds_one(self):
        config, _ = engine.auto_tune({'samplerate_hz': 192000, 'capture_rate_hz': 192000, 'resampler': 'None',
                                      'fir_taps_per_ch': 131072, 'chunksize': 1024, 'channel_count': 4})
        self.assertEqual((config.samplerate_hz, config.capture_rate_hz), (48000, 192000))
        self.assertNotEqual(config.resampler, 'None')
        self.assertIn('resampler', engine.build_camilladsp_config(config)['devices'])

    def test_not_converged_is_reported_without_yaml(self):
        report = engine.analyze({**BUSY, 'channel_count': 32, 'fir_taps_per_ch': 131072, 'biquad_count_per_ch': 128})
        self.assertFalse(report['recommended_config']['converged'])
        self.assertNotEqual(report['recommended_config']['classification'], SAFE)
        self.assertIsNone(report['yaml'])
        self.assertIsNone(report['lint'])
        self.assertTrue(any('No safe configuration' in note for note in report['notes']))

    def test_every_recommendation_is_within_bounds(self):
        for host, rate, capture, size, queue, taps, channels in itertools.product(
                ('raspberry_pi_4', 'x86_quad_core_desktop'), (44100, 88200, 192000), (44100, 192000),
                (64, 1024, 16384), (1, 16), (0, 131072), (2, 32)):
            values = dict(host=host, samplerate_hz=rate, capture_rate_hz=capture, chunksize=size, queuelimit=queue,
                          fir_taps_per_ch=taps, channel_count=channels, resampler='Accurate')
            tuned, steps = engine.auto_tune(values)
            tuned = engine.dataclasses.asdict(tuned)
            engine.parse_config(tuned)                      # checks every bound again
            self.assertGreaterEqual(tuned['chunksize'], size)
            for field in ('host', 'capture_rate_hz', 'queuelimit', 'channel_count'):
                self.assertEqual(tuned[field], values[field])
            before = engine.total_cpu_pct(values)
            if steps and size == 1024:                      # CPU steps only: each one is lower
                found = [before, *(step['cpu_pct'] for step in steps)]
                self.assertEqual(found, sorted(found, reverse=True))

    def test_limiter_ceiling_and_eq_are_kept(self):
        tuned = engine.analyze_preset(HEAVY, limiter_dbfs=-3.0)['recommended_config']['config']
        self.assertEqual((tuned['limiter_dbfs'], len(tuned['eq'])), (-3.0, 2))


class Refusals(Case):
    def test_sample_rates(self):
        for field in ('samplerate_hz', 'capture_rate_hz'):
            for value in (0, 32000, 99999, 384000, 48000.0, '48000', True, None, float('nan')):
                self.refused(field, **{field: value})

    def test_every_supported_rate_is_accepted(self):
        for rate in (44100, 48000, 88200, 96000, 176400, 192000):
            engine.parse_config({'samplerate_hz': rate, 'capture_rate_hz': rate})

    def test_chunksize(self):
        for value in (0, 16, 63, 32768, 1000, 1025, -64, 1024.0, '1024', True, None):
            self.refused('chunksize', chunksize=value)
        for value in (64, 16384):
            engine.parse_config({'chunksize': value})

    def test_whole_number_limits(self):
        for field, low, high in (('queuelimit', 1, 16), ('channel_count', 1, 32), ('biquad_count_per_ch', 0, 128),
                                 ('fir_taps_per_ch', 0, 131072)):
            for value in (low - 1, high + 1, 2.0, '2', True, float('inf')):
                self.refused(field, **{field: value})
            for value in (low, high):
                self.assertEqual(getattr(engine.parse_config({field: value}), field), value)

    def test_ceiling(self):
        for value in (0, -1, 90.001, float('nan'), float('inf'), '60', None, True):
            self.refused('safe_cpu_ceiling_pct', safe_cpu_ceiling_pct=value)
        engine.parse_config({'safe_cpu_ceiling_pct': 90})

    def test_limiter(self):
        for value in (0, -0.05, 1, -12.1, float('nan'), float('-inf'), '-1', None, True):
            self.refused('limiter_dbfs', limiter_dbfs=value)
        for value in (-12, -0.1):
            engine.parse_config({'limiter_dbfs': value})

    def test_unknown_names(self):
        for value in ('raspberry_pi_3', '', None, 4, ['raspberry_pi_4']):
            self.refused('host', host=value)
        for value in ('VeryFast', 'balanced', None, {}):
            self.refused('resampler', resampler=value)

    def test_conversion_needs_a_resampler(self):
        self.refused('resampler', capture_rate_hz=44100, resampler='None')

    def test_positive_gain(self):
        for kind in ('Peaking', 'Lowshelf', 'Highshelf'):
            for gain in (0.001, 3.0, float('nan'), True):
                self.refused('gain_db', eq=[{**CUT, 'type': kind, 'q': 0.7, 'gain_db': gain}])
        engine.parse_config({'eq': [{**CUT, 'gain_db': 0}]})

    def test_shelf_q(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.refused('.q', eq=[{**CUT, 'type': kind, 'q': 0.7072}])
            engine.parse_config({'eq': [{**CUT, 'type': kind, 'q': 0.7071}]})

    def test_eq_form(self):
        for value in ('x', {}, [1], [{}], [{**CUT, 'extra': 1}], [{**CUT, 'type': 'Highpass'}], [CUT] * 17):
            self.refused('eq', eq=value)
        self.refused('biquad_count_per_ch', eq=[CUT, CUT], biquad_count_per_ch=1)

    def test_eq_sets_the_default_count(self):
        self.assertEqual(engine.parse_config({'eq': [CUT, CUT]}).biquad_count_per_ch, 2)

    def test_unknown_field_and_wrong_type(self):
        self.refused('boost_db', boost_db=3)
        for value in ([], 'x', 1):
            with self.assertRaises(engine.ResamplerBudgetError):
                engine.analyze(value)

    def test_unsafe_presets(self):
        for name in (*UNSAFE, 'nope', None):
            with self.assertRaises(engine.ResamplerBudgetError):
                engine.analyze_preset(name)

    def test_api_builders_refuse_too(self):
        for call in (engine.stage_loads, engine.auto_tune, engine.build_camilladsp_config, engine.emit_camilladsp_yaml):
            with self.assertRaises(engine.ResamplerBudgetError):
                call({'chunksize': 16})


class Yaml(Case):
    def lint(self, config):
        report = lint_dsp_config(config)
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_presets_lint_clean(self):
        for name in PRESETS:
            report = engine.analyze_preset(name)
            self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})
            self.lint(engine.parse_emitted_yaml(report['yaml']))

    def test_requested_pipelines_lint_clean(self):
        for name in PRESETS:
            self.lint(engine.parse_emitted_yaml(engine.emit_camilladsp_yaml(engine.preset_values(name))))

    def test_reads_back(self):
        config = engine.preset_values(SPOTIFY)
        self.assertEqual(engine.parse_emitted_yaml(engine.emit_camilladsp_yaml(config)),
                         engine.build_camilladsp_config(config))

    def test_devices(self):
        devices = engine.build_camilladsp_config(engine.preset_values(SPOTIFY))['devices']
        self.assertEqual((devices['samplerate'], devices['capture_samplerate'], devices['chunksize'],
                          devices['queuelimit']), (48000, 44100, 1024, 4))
        self.assertEqual(devices['resampler'], {'type': 'AsyncSinc', 'profile': 'Balanced'})
        self.assertIn('PLACEHOLDER', devices['capture']['device'])
        self.assertIn('PLACEHOLDER', devices['playback']['device'])

    def test_no_resampler_when_rates_match(self):
        devices = engine.build_camilladsp_config({'resampler': 'Accurate'})['devices']
        self.assertNotIn('resampler', devices)
        self.assertNotIn('capture_samplerate', devices)

    def test_limiter_is_last_on_every_channel(self):
        config = engine.build_camilladsp_config(engine.preset_values(CROSSOVER))
        self.assertEqual([step['channels'] for step in config['pipeline']], [[index] for index in range(8)])
        for step in config['pipeline']:
            self.assertEqual(step['names'], ['eq_1', 'eq_2', 'limiter'])
        self.assertEqual(config['filters']['limiter']['parameters']['clip_limit'], -1.0)

    def test_gains_only_cut(self):
        for name in PRESETS:
            for item in engine.build_camilladsp_config(engine.preset_values(name))['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0.0), 0.0)

    def test_largest_configuration(self):
        self.lint(engine.parse_emitted_yaml(engine.emit_camilladsp_yaml(
            {'channel_count': 32, 'eq': [{**CUT, 'freq_hz': 20000.0, 'q': 0.1, 'gain_db': -24.0}] * 16})))

    def test_omissions_are_named(self):
        report = engine.analyze_preset(HEAVY)
        self.assertEqual(len(report['yaml_omits']), 2)
        self.assertIn('# NOT in this file: 8 of 10 budgeted biquads', report['yaml'])
        self.assertIn('Do not connect a tweeter', report['yaml'])
        self.assertNotIn('NOT in this file', engine.emit_camilladsp_yaml({'eq': [CUT]}))

    def test_parser_refuses_other_yaml(self):
        for text in ('just text', 'a: 1\na: 2', 'a:', 'a: 1\n  b: 2'):
            with self.assertRaises(engine.ResamplerBudgetError):
                engine.parse_emitted_yaml(text)


class CommandLine(Case):
    def test_presets_exit_0(self):
        for name, kind in PRESETS.items():
            found = cli('--preset', name)
            self.assertEqual((found.returncode, found.stderr), (0, ''))
            self.assertIn(kind, found.stdout.splitlines()[0])
            self.assertIn('not measurements', found.stdout)

    def test_unsafe_presets_exit_2(self):
        for name in UNSAFE:
            for extra in ((), ('--json',), ('--emit-yaml',)):
                found = cli('--preset', name, *extra)
                self.assertEqual(found.returncode, 2)
                self.assertTrue(found.stderr.startswith('refused: '))
                self.assertNotIn('devices:', found.stdout)

    def test_unknown_preset(self):
        found = cli('--preset', 'nope')
        self.assertEqual((found.returncode, found.stdout), (2, ''))
        self.assertIn('unsafe_chunksize_16', found.stderr)

    def test_json(self):
        report = json.loads(cli('--preset', HEAVY, '--json').stdout)
        self.assertEqual(report, engine.analyze_preset(HEAVY))
        self.assertLessEqual({'schema_version', 'host', 'config', 'cpu', 'latency', 'classification', 'reasons',
                              'recommended_config', 'yaml', 'lint', 'notes', 'estimate_note'}, set(report))
        self.assertEqual(set(report['cpu']['stages_pct']), {
            'resampler', 'biquad_iir', 'fir_convolution', 'limiter_and_conversion', 'alsa_os_overhead'})
        self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))

    def test_json_refusal(self):
        found = cli('--preset', UNSAFE[0], '--json')
        report = json.loads(found.stdout)
        self.assertEqual((report['ok'], report['refused'], report['error']['code']), (False, True, 'invalid_argument'))

    def test_emit_yaml(self):
        for name in PRESETS:
            found = cli('--preset', name, '--emit-yaml')
            self.assertEqual((found.returncode, found.stdout), (0, engine.analyze_preset(name)['yaml']))

    def test_emit_yaml_refused_when_not_converged(self):
        found = cli('--preset', HEAVY, '--channel-count', '32', '--fir-taps-per-ch', '131072', '--emit-yaml')
        self.assertEqual((found.returncode, found.stdout), (2, ''))
        self.assertIn('no safe configuration', found.stderr)

    def test_list_presets(self):
        found = cli('--list-presets')
        self.assertEqual(found.returncode, 0)
        rows = {line.split()[0]: line.split()[1] for line in found.stdout.splitlines()}
        self.assertEqual(rows, {**PRESETS, **dict.fromkeys(UNSAFE, 'REFUSED')})
        listed = json.loads(cli('--list-presets', '--json').stdout)['presets']
        self.assertEqual([row['name'] for row in listed], list(rows))

    def test_overrides(self):
        found = json.loads(cli('--preset', SPOTIFY, '--host', 'raspberry_pi_5', '--chunksize', '512', '--json').stdout)
        self.assertEqual((found['config']['host'], found['config']['chunksize']), ('raspberry_pi_5', 512))

    def test_unsafe_overrides_exit_2(self):
        for option, value in (('--chunksize', '16'), ('--chunksize', '1000'), ('--host', 'toaster'),
                              ('--host', 'custom'), ('--samplerate-hz', '99999'), ('--capture-rate-hz', '8000'),
                              ('--queuelimit', '17'), ('--channel-count', '33'), ('--resampler', 'Best'),
                              ('--biquad-count-per-ch', '129'), ('--fir-taps-per-ch', '131073'),
                              ('--safe-cpu-ceiling-pct', '91'), ('--limiter-dbfs', '0'), ('--limiter-dbfs', 'nan'),
                              ('--chunksize', 'many')):
            self.assertEqual(cli('--preset', SPOTIFY, f'{option}={value}').returncode, 2, (option, value))

    def test_bad_arguments_exit_2(self):
        for args in ((), ('--nope',), ('--json',), ('--preset', SPOTIFY, '--input', 'x'),
                     ('--preset', SPOTIFY, '--json', '--emit-yaml'), ('--list-presets', '--chunksize', '64')):
            self.assertEqual(cli(*args).returncode, 2, args)

    def test_input_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'pipeline.json')

            def run(text, *args):
                Path(path).write_text(text)
                return cli('--input', path, *args)

            custom = {'host': 'custom', 'single_core_mflops': 3000, 'is_sbc': False, 'eq': [CUT]}
            found = run(json.dumps(custom), '--json')
            self.assertEqual(json.loads(found.stdout), engine.analyze(custom))
            self.assertEqual(run(json.dumps(custom), '--host', 'raspberry_pi_4').returncode, 0)
            for text in ('{', '[]', '{"chunksize": 16}', '{"limiter_dbfs": NaN}', '{"what": 1}',
                         json.dumps({'eq': [{**CUT, 'gain_db': 2.0}]})):
                self.assertEqual(run(text).returncode, 2, text)
            self.assertEqual(cli('--input', os.path.join(folder, 'missing.json')).returncode, 2)


class Repository(Case):
    def test_registered_last_in_the_runner(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text())
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertEqual(tests[-1], 'resampler_cpu_budget_engine.py')
        self.assertEqual(tests.count(tests[-1]), 1)

    def test_only_offline_imports(self):
        tree = ast.parse(Path(engine.__file__).read_text())
        names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertEqual(names, {'dataclasses', 'json', 'sys'})

    def test_documented_examples_are_verbatim(self):
        blocks = re.findall(r'```console\n(.*?)```', DOC.read_text(), re.S)
        self.assertGreaterEqual(len(blocks), 4)
        for block in blocks:
            command, _, expected = block.partition('\n')
            words = shlex.split(command.removeprefix('$ '))
            self.assertEqual(words[:3], ['python3', '-m', MODULE])
            found = cli(*words[3:])
            self.assertEqual(found.stdout + found.stderr, expected, command)

    def test_documented_bounds(self):
        text = DOC.read_text()
        for word in (*BUILTIN, *PRESETS, *UNSAFE, SAFE, TIGHT, OVERLOAD, '131072', '16384', '0.7071'):
            self.assertIn(word, text)


if __name__ == '__main__':
    unittest.main()
