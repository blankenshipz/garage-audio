"""CamillaDSP pipeline budget engine. Synthetic, standard library only; no device is opened and nothing is played.

The one external program, ``camilladsp --check``, only runs when it is on PATH; otherwise that test is skipped, which
means NOT RUN and not passed.
"""
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import dsp_pipeline_budget_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.dsp_pipeline_budget_engine'
DOC = ROOT / 'docs' / 'dsp-pipeline-budget-engine.md'
CUT = {'type': 'Peaking', 'freq_hz': 63.0, 'q': 2.0, 'gain_db': -4.0}
LAYOUT_SETTINGS = {
    'stereo': {'layout': 'stereo', 'eq': [CUT]},
    '2.1': {'layout': '2.1', 'port_tuning_hz': 30.0, 'subsonic_hpf_hz': 21.0, 'sub_delay_ms': 2.5, 'eq': [CUT]},
    'biamp': {'layout': 'biamp', 'tweeter_hpf_hz': 2200.0, 'eq': [CUT]},
}
# name: (verdict, exit code)
PRESET_VERDICTS = {
    'n100-2p1-iir-48k': ('pass', 0), 'n100-biamp-fir-48k': ('pass', 0), 'pi5-stereo-iir-48k': ('pass', 0),
    'pi4-heavy-fir-96k-warn': ('warn', 1), 'low-latency-tv-garage': ('pass', 0),
    'oversized-chunk-lipsync-warn': ('warn', 1), 'xrun-overload-192k-fail': ('fail', 2),
    'unsafe-positive-eq-fail': ('fail', 2)}


def cli(*args, **options):
    options.setdefault('capture_output', True)
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, text=True, timeout=60, **options)


def parse_yaml(text):
    """The subset of YAML that the engine writes. Anything else fails."""
    lines = [(len(line) - len(line.lstrip()), line.lstrip()) for line in text.splitlines()
             if line.strip() and not line.startswith('#') and line != '---']

    def scalar(word):
        if word.startswith('['):
            return [scalar(item) for item in word[1:-1].split(', ') if item]
        if word.startswith('"'):
            return json.loads(word)
        if word in ('true', 'false'):
            return word == 'true'
        if re.fullmatch(r'-?\d+', word):
            return int(word)
        if re.fullmatch(r'-?\d+\.\d+', word):
            return float(word)
        return word

    def block(at, indent):
        if lines[at][1].startswith('- '):
            result = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = (indent + 2, lines[at][1][2:])
                item, at = block(at, indent + 2)
                result.append(item)
            return result, at
        result = {}
        while at < len(lines) and lines[at][0] == indent:
            key, colon, rest = lines[at][1].partition(':')
            assert colon and key not in result, lines[at]
            at += 1
            if rest:
                result[key] = scalar(rest.strip())
            else:
                assert lines[at][0] > indent, lines[at]
                result[key], at = block(at, lines[at][0])
        return result, at

    value, end = block(0, 0)
    assert end == len(lines), lines[end]
    return value


def lint_options(settings):
    """Stated here on its own, so that the test does not lean on the options the engine chose."""
    options = {'speaker_mode': settings['layout']}
    if settings['layout'] == 'biamp':
        options['tweeter_channels'] = ['tweeter_left', 'tweeter_right']
    if 'port_tuning_hz' in settings:
        options.update(ported_sub_channels=['sub'], port_tuning_hz=settings['port_tuning_hz'])
    return options


class Latency(unittest.TestCase):
    def test_hand_computed_values(self):
        self.assertEqual(engine.buffer_latency_ms(1024, 4, 48000), 4096000 / 48000)
        self.assertEqual(engine.buffer_latency_ms(1080, 2, 48000), 45.0)
        self.assertEqual(engine.buffer_latency_ms(4096, 2, 192000), 8192000 / 192000)
        self.assertEqual(engine.fir_group_delay_ms(4801, 48000), 50.0)
        self.assertEqual(engine.fir_group_delay_ms(8821, 44100), 100.0)
        self.assertEqual(engine.fir_group_delay_ms(1, 48000), 0.0)
        self.assertEqual(engine.fir_group_delay_ms(0, 48000), 0.0)
        self.assertEqual(engine.resampler_latency_ms('None', 48000), 0.0)
        self.assertEqual(engine.resampler_latency_ms('Fast', 48000), 64 / 48)
        self.assertEqual(engine.resampler_latency_ms('Balanced', 48000), 2.0)
        self.assertEqual(engine.resampler_latency_ms('Accurate', 96000), 128 / 96)

    def test_total_is_the_sum(self):
        latency = engine.latency_breakdown(engine.Pipeline(chunksize=480, queuelimit=2, fir_taps=961,
                                                           resampler='Balanced'))
        self.assertEqual(latency, {'buffer_ms': 20.0, 'fir_group_delay_ms': 10.0, 'resampler_ms': 2.0,
                                   'total_ms': 32.0})


class Model(unittest.TestCase):
    def test_hand_computed_cpu(self):
        # (20 biquads * 9 + 4 device channels * 10) * 48000 / 1000e6 = 1.056 %; 60 us * 48000 / 1000 = 0.288 %
        pipeline = engine.Pipeline(chunksize=1000, biquads=20)
        self.assertAlmostEqual(engine.estimate_cpu_percent(pipeline, 'raspberry-pi-4'), 1.056 + 0.288, places=12)

    def test_direct_and_partitioned_fir(self):
        self.assertEqual(engine.fir_flops_per_sample(4096, 1024, 'direct'), 8192)
        expected = (2 * 2.5 * 2048 * 11 + 8 * 4 * 1025) / 1024
        self.assertEqual(engine.fir_flops_per_sample(4096, 1024, 'partitioned'), expected)
        self.assertEqual(engine.fir_flops_per_sample(0, 1024, 'direct'), 0)
        self.assertLess(expected, 8192)

    def test_every_cost_adds_cpu_and_faster_tiers_need_less(self):
        base = engine.estimate_cpu_percent(engine.Pipeline(), 'raspberry-pi-4')
        for extra in ({'biquads': 1}, {'fir_taps': 64}, {'resampler': 'Fast'}, {'limiters': 1}, {'compressors': 1},
                      {'mixer_inputs': 2, 'mixer_outputs': 2}, {'capture_channels': 3}, {'chunksize': 512}):
            with self.subTest(extra=extra):
                self.assertGreater(engine.estimate_cpu_percent(engine.Pipeline(**extra), 'raspberry-pi-4'), base)
        loads = [engine.estimate_cpu_percent(engine.Pipeline(biquads=100), tier) for tier in engine.TIERS]
        self.assertEqual(loads, sorted(loads, reverse=True))
        resampled = [engine.estimate_cpu_percent(engine.Pipeline(resampler=name), 'raspberry-pi-4')
                     for name in ('None', 'Fast', 'Balanced', 'Accurate')]
        self.assertEqual(resampled, sorted(resampled))

    def test_memory(self):
        # 4 channels * 1024 * 4 buffers * 8 bytes = 131072; direct FIR 2 * 1000 * 16 = 32000
        pipeline = engine.Pipeline(fir_taps=1000, fir_method='direct')
        self.assertAlmostEqual(engine.estimate_memory_mb(pipeline, 'raspberry-pi-4'), 16.163072, places=9)


class Thresholds(unittest.TestCase):
    def codes(self, cpu=1.0, latency=1.0, mode='video', chunksize=1024, rate=48000):
        return [item['code'] for item in engine.budget_flags(
            cpu_percent=cpu, latency_ms=latency, mode=mode, chunksize=chunksize, sample_rate_hz=rate)]

    def test_cpu_boundaries(self):
        self.assertEqual(self.codes(cpu=50.0), [])
        self.assertEqual(self.codes(cpu=50.0001), ['cpu_high'])
        self.assertEqual(self.codes(cpu=80.0), ['cpu_high'])
        self.assertEqual(self.codes(cpu=80.0001), ['xrun_risk'])

    def test_latency_boundary_and_mode(self):
        self.assertEqual(self.codes(latency=45.0), [])
        self.assertEqual(self.codes(latency=45.0001), ['lip_sync'])
        self.assertEqual(self.codes(latency=500.0, mode='music'), [])

    def test_exact_45_ms_through_the_model(self):
        exact = engine.pipeline_latency(engine.Pipeline(chunksize=1080, mode='video'))
        self.assertEqual((exact['latency']['total_ms'], exact['verdict']), (45.0, 'pass'))
        over = engine.pipeline_latency(engine.Pipeline(chunksize=1081, mode='video'))
        self.assertEqual(over['verdict'], 'warn')

    def test_chunksize_boundaries(self):
        for rate, floor in ((44100, 128), (48000, 128), (96000, 512), (192000, 1024)):
            self.assertEqual(self.codes(chunksize=floor, rate=rate, mode='music'), [])
            self.assertEqual(self.codes(chunksize=floor - 1, rate=rate, mode='music'), ['chunksize_small'])


class Refusals(unittest.TestCase):
    BAD = (math.nan, math.inf, -math.inf, True, False, None, '1', [1], {}, 1e300, -1e300)

    def refused(self, **settings):
        with self.assertRaises(engine.BudgetError, msg=settings):
            engine.parse_settings(settings)

    def bounds(self, build, good, bad):
        for value in good:
            with self.subTest(value=value):
                engine.parse_settings(build(value))
        for value in bad:
            with self.subTest(value=value):
                self.refused(**build(value))

    def test_limiter(self):
        self.bounds(lambda v: {'limiter_dbfs': v}, (-12, -0.1, -11.999, -0.101),
                    (-12.001, -0.0999, 0, 3, *self.BAD))

    def test_eq_is_cut_only(self):
        for kind in engine.EQ_TYPES:
            q = 0.7 if 'shelf' in kind else 2.0
            self.bounds(lambda v: {'eq': [{'type': kind, 'freq_hz': 100, 'q': q, 'gain_db': v}]},
                        (0, -0.001, -24), (0.001, 3, -24.001, *self.BAD))

    def test_shelf_q(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.bounds(lambda v: {'eq': [{'type': kind, 'freq_hz': 100, 'q': v, 'gain_db': -3}]},
                        (0.1, 0.7071), (0.70711, 0.707107, 1, 0, -0.5, *self.BAD))

    def test_eq_shape(self):
        self.bounds(lambda v: {'eq': v}, ([], [CUT] * 16),
                    ([CUT] * 17, [{**CUT, 'makeup_gain_db': 6}], [{'type': 'Peaking'}], ['x'], 'eq', None, 5,
                     [{**CUT, 'type': 'Free'}], [{**CUT, 'type': ['Peaking']}], [{**CUT, 'freq_hz': 0}]))

    def test_no_field_that_adds_gain(self):
        for field in ('makeup_gain_db', 'mixer_gain_db', 'trim_db', 'gain_db', 'compressor'):
            self.refused(**{field: 3.0})

    def test_session_ceilings(self):
        self.bounds(lambda v: {'sweep_ceiling_dbfs': v}, (-12, -12.001, -120), (-11.999, 0, -121, *self.BAD))
        self.bounds(lambda v: {'identify_ceiling_dbfs': v}, (-20, -20.001), (-19.999, -12, *self.BAD))
        self.bounds(lambda v: {'play_minutes': v}, (1, 239.999, 240), (240.001, 241, 0, -1, *self.BAD))

    def test_tweeter_highpass(self):
        self.refused(layout='biamp')
        self.bounds(lambda v: {'layout': 'biamp', 'tweeter_hpf_hz': v}, (800, 800.001, 20000),
                    (799.999, 0, 20001, *self.BAD))
        self.refused(layout='stereo', tweeter_hpf_hz=2000)
        self.refused(layout='2.1', tweeter_hpf_hz=2000)

    def test_sub_delay(self):
        self.bounds(lambda v: {'layout': '2.1', 'sub_delay_ms': v}, (0, 0.001, 19.999, 20),
                    (-0.001, 20.001, *(value for value in self.BAD if value is not None)))
        self.refused(layout='stereo', sub_delay_ms=1)

    def test_subsonic_highpass(self):
        for tuning, floor in ((20.0, 18.0), (30.0, 21.0), (40.0, 28.0), (80.0, 56.0)):
            self.bounds(lambda v: {'layout': '2.1', 'port_tuning_hz': tuning, 'subsonic_hpf_hz': v},
                        (floor, floor + 0.001), (floor - 0.001, 0, -30, None, math.nan, True))
        self.refused(layout='2.1', subsonic_hpf_hz=17.999)
        self.refused(layout='2.1', subsonic_hpf_hz=80, crossover_hz=80)
        self.bounds(lambda v: {'layout': '2.1', 'port_tuning_hz': v, 'subsonic_hpf_hz': 60}, (10, 80),
                    (9.999, 80.001, True, math.nan))

    def test_crossover_and_layout(self):
        self.bounds(lambda v: {'layout': '2.1', 'crossover_hz': v}, (40, 200), (39.999, 200.001, True, math.nan))
        self.bounds(lambda v: {'layout': v}, ('stereo', '2.1'), ('5.1', None, 2.1, True, [], {}))
        for value in (5, 'stereo', [1]):
            with self.assertRaises(engine.BudgetError):
                engine.parse_settings(value)

    def test_pipeline_values(self):
        limits = {'chunksize': (16, 65536), 'queuelimit': (1, 64), 'capture_channels': (1, 32),
                  'playback_channels': (1, 32), 'biquads': (0, 4096), 'fir_taps': (0, 1048576),
                  'fir_channels': (1, 32), 'limiters': (0, 64), 'compressors': (0, 64)}
        for field, (low, high) in limits.items():
            for value in (low, high):
                engine.Pipeline(**{field: value})
            for value in (low - 1, high + 1, -1, 10 ** 30, 2.0, True, math.nan, math.inf, '4', None):
                if field == 'fir_channels' and value == 0:
                    continue
                with self.subTest(field=field, value=value), self.assertRaises(engine.BudgetError):
                    engine.Pipeline(**{field: value})
        for bad in ({'sample_rate_hz': 47999}, {'sample_rate_hz': 48000.0}, {'sample_rate_hz': True},
                    {'resampler': 'fast'}, {'resampler': None}, {'fir_method': 'fft'}, {'mode': 'tv'},
                    {'mixer_inputs': 2}, {'mixer_outputs': 2}, {'fir_taps': 4, 'fir_channels': 0}):
            with self.subTest(bad=bad), self.assertRaises(engine.BudgetError):
                engine.Pipeline(**bad)
        for bad in ('pi', None, ['raspberry-pi-4']):
            with self.assertRaises(engine.BudgetError):
                engine.analyze_pipeline(engine.Pipeline(), bad)


class Config(unittest.TestCase):
    def check(self, settings, tier, rate):
        text = engine.emit_camilladsp_yaml(settings, tier, rate)
        config = parse_yaml(text)
        self.assertEqual(config, engine.build_camilladsp_config(settings, tier, rate))
        report = lint_dsp_config(config, **lint_options(settings))
        self.assertEqual((report['verdict'], report['warnings'], report['violations']), ('pass', [], []))
        self.assertEqual((config['devices']['chunksize'], config['devices']['queuelimit']),
                         engine.tier_buffers(tier, rate))
        self.assertNotIn('processors', config)
        for filters in config['filters'].values():
            self.assertLessEqual(filters['parameters'].get('gain', 0), 0)
        for mixer in config.get('mixers', {}).values():
            for row in mixer['mapping']:
                self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in row['sources']), 1.0)
        for step in config['pipeline']:
            if step['type'] == 'Filter':
                self.assertEqual(step['names'][-1], 'limiter')
        return config

    def test_every_layout_on_every_tier_and_rate(self):
        for layout, settings in LAYOUT_SETTINGS.items():
            for tier in engine.TIERS:
                for rate in engine.SAMPLE_RATES_HZ:
                    with self.subTest(layout=layout, tier=tier, rate=rate):
                        self.check(settings, tier, rate)

    def test_extreme_settings_still_lint_clean(self):
        shelves = [{'type': kind, 'freq_hz': freq, 'q': 0.7071, 'gain_db': -24}
                   for kind, freq in (('Lowshelf', 100), ('Highshelf', 8000))]
        for settings in ({'layout': 'biamp', 'tweeter_hpf_hz': 800, 'limiter_dbfs': -0.1},
                         {'layout': '2.1', 'crossover_hz': 40, 'sub_delay_ms': 20, 'limiter_dbfs': -12},
                         {'layout': '2.1', 'crossover_hz': 200, 'sub_delay_ms': 0, 'eq': shelves}):
            with self.subTest(settings=settings):
                self.check(settings, 'raspberry-pi-4', 48000)

    def test_biamp_tweeters_have_highpass_and_limiter(self):
        config = self.check(LAYOUT_SETTINGS['biamp'], 'raspberry-pi-5', 48000)
        steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
        for step in steps[2:]:
            self.assertEqual(step['names'][0], 'tweeter_highpass')
            self.assertEqual(step['names'][-1], 'limiter')
        self.assertEqual(config['filters']['tweeter_highpass']['parameters']['freq'], 2200.0)

    def test_the_linter_gate_refuses(self):
        # A planted linter report: a warning alone, without any violation, already means no configuration.
        original = engine.lint_config
        engine.lint_config = lambda settings, config: {'verdict': 'warn', 'violations': [], 'warnings': ['planted']}
        try:
            with self.assertRaisesRegex(engine.BudgetError, 'planted'):
                engine.emit_camilladsp_yaml({})
        finally:
            engine.lint_config = original

    def test_sub_delay_and_subsonic_are_on_the_sub_output_only(self):
        config = parse_yaml(engine.emit_camilladsp_yaml(LAYOUT_SETTINGS['2.1'], 'raspberry-pi-5'))
        chains = {step['channels'][0]: step['names'] for step in config['pipeline'] if step['type'] == 'Filter'}
        self.assertEqual(config['mixers']['layout']['labels'], ['left', 'right', 'sub'])
        self.assertEqual(chains[2][0], 'sub_subsonic')
        self.assertIn('sub_delay', chains[2])
        for channel in (0, 1):
            self.assertNotIn('sub_delay', chains[channel])
            self.assertNotIn('sub_subsonic', chains[channel])
        delays = [name for name, item in config['filters'].items() if item['type'] == 'Delay']
        self.assertEqual(delays, ['sub_delay'])
        self.assertEqual(config['filters']['sub_delay']['parameters']['delay'], 2.5)
        self.assertEqual(config['filters']['sub_subsonic']['parameters'],
                         {'type': 'ButterworthHighpass', 'freq': 21.0, 'order': 4})

    def test_omissions_of_a_workload(self):
        report = engine.dsp_config_report({}, workload={'compressors': 4, 'capture_channels': 8, 'biquads': 40})
        for words in ('40 of 40 budgeted biquads', '4 of 4 budgeted compressors', '6 of 8 budgeted capture channels'):
            self.assertIn(words, report['omitted'])
        self.assertEqual((report['verdict'], len(report['omitted'])), ('pass', 3))
        # Nothing is listed when the configuration holds all of it.
        self.assertEqual(engine.dsp_config_report({}, workload={'limiters': 2})['omitted'], [])
        self.assertEqual(engine.dsp_config_report({})['omitted'], [])
        self.assertIn('the Fast resampler', engine.dsp_config_report({}, workload={'resampler': 'Fast'})['omitted'])

    def test_library_builders_say_they_do_not_check_the_budget(self):
        for function in (engine.build_camilladsp_config, engine.emit_camilladsp_yaml):
            self.assertIn('NOT the CPU or latency budget', function.__doc__)
            self.assertIn('dsp_config_report', function.__doc__)

    def test_unknown_pipeline_keys_are_refused_by_name(self):
        for call in (lambda: engine.dsp_config_report({}, workload={'biquad': 1}),
                     lambda: engine.preset_pipeline('pi5-stereo-iir-48k', biquad=1)):
            with self.assertRaisesRegex(engine.BudgetError, "unknown field 'biquad'"):
                call()
        with self.assertRaisesRegex(engine.BudgetError, "unknown field 'name'"):
            engine.preset_pipeline('pi5-stereo-iir-48k', name='x')
        for workload in ([], 'biquads', 5, {1: 2}):
            with self.subTest(workload=workload), self.assertRaises(engine.BudgetError):
                engine.dsp_config_report({}, workload=workload)

    @unittest.skipUnless(shutil.which('camilladsp'), 'NOT RUN: camilladsp is not on PATH')
    def test_camilladsp_check(self):
        with tempfile.TemporaryDirectory() as folder:
            for layout, settings in LAYOUT_SETTINGS.items():
                for tier in engine.TIERS:
                    path = Path(folder) / f'{layout}-{tier}.yml'
                    path.write_text(engine.emit_camilladsp_yaml(settings, tier), encoding='utf-8')
                    done = subprocess.run(['camilladsp', '--check', str(path)], capture_output=True, text=True,
                                          timeout=30)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class CommandLine(unittest.TestCase):
    def test_all_presets(self):
        self.assertEqual(set(engine.PRESETS), set(PRESET_VERDICTS))
        for name, (verdict, code) in PRESET_VERDICTS.items():
            with self.subTest(name=name):
                done = cli('analyze', '--preset', name, '--json')
                self.assertEqual(done.returncode, code, done.stderr)
                self.assertEqual(json.loads(done.stdout)['verdict'], verdict)
                self.assertNotIn('Traceback', done.stderr)
        listed = json.loads(cli('presets', '--json').stdout)['presets']
        self.assertEqual({item['name']: item['verdict'] for item in listed},
                         {name: verdict for name, (verdict, _) in PRESET_VERDICTS.items()})

    def test_verdicts_come_from_the_model(self):
        self.assertEqual(cli('analyze', '--preset', 'xrun-overload-192k-fail', '--tier', 'x86-64-desktop',
                             '--fir-taps', '0', '--resampler', 'None').returncode, 0)
        self.assertEqual(cli('analyze', '--preset', 'oversized-chunk-lipsync-warn', '--mode', 'music').returncode, 0)

    def test_every_subcommand_with_json(self):
        for args in (['analyze'], ['latency'], ['compare'], ['dsp-config'], ['tiers'], ['presets'], ['thresholds']):
            with self.subTest(args=args):
                done = cli(*args, '--json')
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertIsInstance(json.loads(done.stdout), dict)
                self.assertTrue(cli(*args).stdout)

    def test_compare_takes_the_worst_tier(self):
        done = cli('compare', '--preset', 'pi4-heavy-fir-96k-warn', '--json')
        report = json.loads(done.stdout)
        self.assertEqual(done.returncode, 1)
        self.assertEqual([item['verdict'] for item in report['tiers']], ['warn', 'pass', 'pass', 'pass'])

    def test_dsp_config_output_is_the_yaml(self):
        done = cli('dsp-config', '--layout', 'biamp', '--tweeter-hpf-hz', '2200', '--eq', 'Peaking:63:2:-4',
                   '--tier', 'intel-n100-mini-pc')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        config = parse_yaml(done.stdout)
        self.assertEqual(lint_dsp_config(config, **lint_options(LAYOUT_SETTINGS['biamp']))['verdict'], 'pass')
        self.assertEqual(config['devices']['chunksize'], 512)

    def test_dsp_config_warning_has_yaml_and_exit_1(self):
        done = cli('dsp-config', '--sample-rate', '44100', '--mode', 'video')
        self.assertEqual(done.returncode, 1)
        self.assertIn('pipeline', parse_yaml(done.stdout))
        self.assertIn('lip_sync', done.stderr)

    def test_dsp_config_follows_the_analysis_of_every_preset(self):
        # name: (exit code, layout settings for the linter or None without YAML, words about what the YAML omits)
        expected = {
            'n100-2p1-iir-48k': (0, {'layout': '2.1'}, ['6 of 15 budgeted biquads']),
            'n100-biamp-fir-48k': (0, {'layout': 'biamp'}, ['4096 taps on each of 4', 'chunksize 1024 x queuelimit 2']),
            'pi5-stereo-iir-48k': (0, {'layout': 'stereo'}, ['18 of 20 budgeted biquads']),
            'pi4-heavy-fir-96k-warn': (1, {'layout': 'stereo'}, [
                '131072 taps on each of 6', 'chunksize 1024 x queuelimit 4', '4 of 6 budgeted playback channels',
                '4 of 6 budgeted limiters', '12 of 12 budgeted mixer cells']),
            'low-latency-tv-garage': (0, {'layout': 'stereo'}, [
                '12 of 12 budgeted biquads', 'chunksize 256 x queuelimit 2']),
            'oversized-chunk-lipsync-warn': (1, {'layout': 'stereo'}, [
                '12 of 12 budgeted biquads', 'chunksize 4096 x queuelimit 4']),
            'xrun-overload-192k-fail': (2, None, []),
            'unsafe-positive-eq-fail': (2, None, []),
        }
        self.assertEqual(set(expected), set(engine.PRESETS))
        for name, (code, settings, words) in expected.items():
            with self.subTest(name=name):
                plain, as_json = cli('dsp-config', '--preset', name), cli('dsp-config', '--preset', name, '--json')
                self.assertEqual((plain.returncode, as_json.returncode), (code, code), plain.stderr)
                report = json.loads(as_json.stdout)
                self.assertNotIn('Traceback', plain.stderr + as_json.stderr)
                if settings is None:
                    self.assertEqual((plain.stdout, report['refused']), ('', True))
                    self.assertNotIn('yaml', report)
                    self.assertNotIn('config', report)
                    self.assertIn('refused:', plain.stderr)
                    continue
                for text in (plain.stdout, report['yaml']):
                    lint = lint_dsp_config(parse_yaml(text), **lint_options(settings))
                    self.assertEqual((lint['verdict'], lint['warnings']), ('pass', []))
                self.assertEqual('not in the YAML' in plain.stderr, bool(words))
                self.assertEqual(bool(report['omitted']), bool(words))
                for word in words:
                    self.assertIn(word, plain.stderr)
                    self.assertIn(word, ' '.join(report['omitted']))
                for flag in report['flags']:
                    self.assertIn(flag['code'], plain.stderr)
                self.assertEqual(bool(report['flags']), code == 1)

    def test_dsp_config_judges_the_preset_with_its_overrides(self):
        # A preset that only warns fails at a higher sample rate, though the configuration alone would pass.
        done = cli('dsp-config', '--preset', 'pi4-heavy-fir-96k-warn', '--sample-rate', '192000', '--json')
        self.assertEqual(done.returncode, 2)
        report = json.loads(done.stdout)
        self.assertEqual((report['error']['code'], report['budget']['verdict']), ('budget_fail', 'pass'))
        self.assertNotIn('yaml', report)
        self.assertEqual(cli('dsp-config', '--preset', 'pi4-heavy-fir-96k-warn', '--tier', 'x86-64-desktop').returncode,
                         0)
        self.assertEqual(cli('dsp-config', '--preset', 'xrun-overload-192k-fail', '--tier', 'x86-64-desktop').stdout,
                         '')
        done = cli('dsp-config', '--preset', 'oversized-chunk-lipsync-warn', '--mode', 'music')
        self.assertEqual(done.returncode, 0)
        self.assertIn('not in the YAML', done.stderr)
        # Safe settings given instead of the unsafe ones of the preset are what counts.
        done = cli('dsp-config', '--preset', 'unsafe-positive-eq-fail', '--eq', 'Peaking:63:2:-3')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('gain: -3.0', done.stdout)
        # A layout with more outputs than the preset is judged with those outputs.
        report = json.loads(cli('dsp-config', '--preset', 'low-latency-tv-garage', '--layout', 'biamp',
                                '--tweeter-hpf-hz', '2200', '--json').stdout)
        meant = report['workload_budget']['pipeline']
        self.assertEqual((meant['playback_channels'], meant['mixer_outputs'], meant['limiters']), (4, 4, 4))

    def test_refused_settings_give_no_yaml(self):
        for args in (['--preset', 'unsafe-positive-eq-fail'],
                     ['--preset', 'unsafe-positive-eq-fail', '--layout', '2.1'],
                     ['--layout', 'biamp'], ['--layout', 'biamp', '--tweeter-hpf-hz', '799'],
                     ['--eq', 'Peaking:63:2:3'], ['--limiter-dbfs', 'nan'], ['--limiter-dbfs', '0'],
                     ['--play-minutes', 'inf'], ['--layout', '2.1', '--sub-delay-ms', '-1']):
            with self.subTest(args=args):
                done = cli('dsp-config', *args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn('refused:', done.stderr)
                self.assertNotIn('Traceback', done.stderr)
                done = cli('dsp-config', *args, '--json')
                report = json.loads(done.stdout)
                self.assertEqual((done.returncode, report['refused']), (2, True))
                self.assertNotIn('yaml', report)

    def test_bad_input_is_one_message(self):
        for args in (['analyze', '--preset', 'nope'], ['analyze', '--chunksize', 'x'], ['analyze', '--chunksize', '0'],
                     ['analyze', '--chunksize', '9' * 5000], ['analyze', '--sample-rate', '12345'],
                     ['analyze', '--tier', 'pi'], ['dsp-config', '--eq', 'Peaking:1'], ['nothing'], [],
                     ['latency', '--mixer-inputs', '2']):
            with self.subTest(args=args[:2]):
                done = cli(*args)
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertEqual(len(done.stderr.strip().splitlines()), 1, done.stderr[:500])
                self.assertNotIn('Traceback', done.stderr)

    def test_broken_pipe(self):
        for args, code in ((['presets'], 0), (['dsp-config'], 0), (['analyze', '--preset',
                           'xrun-overload-192k-fail', '--json'], 2), (['--help'], 0)):
            with self.subTest(args=args):
                reader, writer = os.pipe()
                os.close(reader)
                try:
                    done = cli(*args, capture_output=False, stdout=writer, stderr=subprocess.PIPE)
                finally:
                    os.close(writer)
                self.assertEqual((done.returncode, done.stderr), (code, ''))

    def test_deterministic(self):
        for args in (['compare', '--preset', 'n100-2p1-iir-48k', '--json'], ['dsp-config', '--layout', '2.1']):
            self.assertEqual(cli(*args).stdout, cli(*args).stdout)


class Documentation(unittest.TestCase):
    def test_console_blocks(self):
        blocks = re.findall(r'^```console\n(.*?)^```$', DOC.read_text(encoding='utf-8'), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 7)
        for block in blocks:
            command, rest = block.split('\n', 1)
            output, status = rest.rsplit('$ echo $?\n', 1)
            with self.subTest(command=command):
                words = shlex.split(command.removeprefix('$ '))
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                done = cli(*words[3:], capture_output=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                self.assertEqual((done.stdout, done.returncode), (output, int(status)))


if __name__ == '__main__':
    unittest.main()
