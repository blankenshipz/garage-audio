"""The stimulus audit: levels, clipping, DC offset, ceilings, refusals, CamillaDSP output, command and page.

Synthetic only: nothing here opens a sound device or a network socket. Run it with
python3 -m unittest tests/stimulus_clipping_audit_engine.py.
"""
import ast
import json
import math
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import stimulus_clipping_audit_engine as sca
from garage_audio.dsp_linter import lint_dsp_config

MODULE = 'garage_audio.stimulus_clipping_audit_engine'
SOURCE = ROOT / 'garage_audio/stimulus_clipping_audit_engine.py'
PAGE = ROOT / 'docs/stimulus-clipping-audit-engine.md'
RATE = 48000
SAFE = ('safe_measurement_sine_sweep_minus15dbfs', 'safe_identify_burst_minus22dbfs')
BLOCKED = ('hot_clipped_sweep_blocked', 'dc_offset_fault_hazard', 'low_crest_square_thermal_hazard')
UNSAFE = ('unsafe_allow_above_ceiling', 'unsafe_identify_minus10dbfs')
CEILING, CLIP, DC = 'CEILING_EXCEEDED_BLOCK_PLAYBACK', 'CLIPPING_DETECTED', 'DC_OFFSET_SPEAKER_HAZARD'
CREST, LONG, CLICK = 'LOW_CREST_THERMAL_HAZARD', 'EXCESSIVE_STIMULUS_DURATION', 'HARD_START_STOP_CLICK_RISK'


def amp(dbfs):
    return 10 ** (dbfs / 20)


def sine(dbfs=-20.0, freq=1000.0, count=4800, rate=RATE):
    return [amp(dbfs) * math.sin(2 * math.pi * freq * index / rate) for index in range(count)]


def square(dbfs=-20.0, half=24, cycles=100):
    return ([amp(dbfs)] * half + [-amp(dbfs)] * half) * cycles


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class Case(unittest.TestCase):
    def refused(self, code, samples=None, **options):
        with self.assertRaises(sca.StimulusAuditError) as caught:
            sca.audit_stimulus(sine() if samples is None else samples, **options)
        self.assertEqual(caught.exception.code, code)
        self.assertTrue(caught.exception.message)


class Levels(Case):
    def test_sine_peak(self):
        self.assertAlmostEqual(sca.audit_stimulus(sine(-20))['peak_dbfs'], -20, places=5)

    def test_sine_rms(self):
        self.assertAlmostEqual(sca.audit_stimulus(sine(-20))['rms_dbfs'], -23.0103, places=4)

    def test_sine_crest(self):
        self.assertAlmostEqual(sca.audit_stimulus(sine(-20))['crest_factor_db'], 3.0103, places=4)

    def test_square_crest(self):
        self.assertAlmostEqual(sca.audit_stimulus(square())['crest_factor_db'], 0, places=5)

    def test_crest_does_not_depend_on_level(self):
        for level in (-60, -30, -13):
            self.assertAlmostEqual(sca.audit_stimulus(sine(level))['crest_factor_db'], 3.0103, places=4)

    def test_negative_peak_counts(self):
        self.assertAlmostEqual(sca.audit_stimulus([0.0] * 20 + [-0.1] + [0.0] * 20)['peak_dbfs'], -20, places=5)

    def test_silence_reports_the_floor(self):
        report = sca.audit_stimulus([0.0] * 100)
        for key in ('peak_dbfs', 'rms_dbfs', 'dc_offset_dbfs', 'est_true_peak_dbfs'):
            self.assertEqual(report[key], -200.0)
        self.assertEqual((report['crest_factor_db'], report['flags'], report['status']), (0.0, [], 'pass'))

    def test_to_dbfs(self):
        self.assertEqual(sca.to_dbfs(1.0), 0.0)
        self.assertEqual(sca.to_dbfs(-1.0), 0.0)
        self.assertEqual(sca.to_dbfs(1e-300), -200.0)

    def test_duration_from_samples(self):
        report = sca.audit_stimulus(sine(count=22050), 44100)
        self.assertEqual((report['duration_sec'], report['sample_count']), (0.5, 22050))

    def test_deterministic_and_input_untouched(self):
        samples = sine()
        copy = list(samples)
        self.assertEqual(sca.audit_stimulus(samples), sca.audit_stimulus(tuple(samples)))
        self.assertEqual(samples, copy)


class PcmInput(Case):
    def test_pcm_matches_float(self):
        pcm = [round(value * 32768) for value in sine(-20)]
        self.assertAlmostEqual(sca.audit_stimulus(pcm, pcm_bits=16)['peak_dbfs'], -20, places=2)

    def test_pcm_full_scale_is_clipped(self):
        for bits in (16, 24, 32):
            full = 2 ** (bits - 1)
            report = sca.audit_stimulus([0] * 20 + [full - 1, -full] + [0] * 20, pcm_bits=bits)
            self.assertEqual(report['clipped_samples'], 2)

    def test_pcm_refusals(self):
        self.refused('sample_out_of_range', [0] * 20 + [32768], pcm_bits=16)
        self.refused('invalid_samples', [0.5] * 20, pcm_bits=16)
        self.refused('invalid_argument', [0] * 20, pcm_bits=8)


class DcOffset(Case):
    def test_offset_value(self):
        report = sca.audit_stimulus([value + 0.01 for value in sine()])
        self.assertAlmostEqual(report['dc_offset'], 0.01, places=6)
        self.assertAlmostEqual(report['dc_offset_dbfs'], -40, places=3)
        self.assertEqual(report['flags'], [DC])

    def test_negative_offset(self):
        report = sca.audit_stimulus([value - 0.01 for value in sine()])
        self.assertLess(report['dc_offset'], 0)
        self.assertIn(DC, report['flags'])

    def test_limit(self):
        self.assertIn(DC, sca.audit_stimulus([0.005] * 64)['flags'])
        self.assertNotIn(DC, sca.audit_stimulus([0.00499] * 64)['flags'])

    def test_blocks(self):
        self.assertFalse(sca.audit_stimulus([0.01] * 64)['playback_allowed'])


class Clipping(Case):
    def test_count_and_longest_run(self):
        samples = [0.0] * 10 + [1.0] * 3 + [0.5] + [-1.0] * 5 + [0.0] * 10
        report = sca.audit_stimulus(samples)
        self.assertEqual((report['clipped_samples'], report['max_consecutive_clipped']), (8, 5))
        self.assertIn(CLIP, report['flags'])

    def test_run_covers_both_signs(self):
        self.assertEqual(sca.audit_stimulus([0.0] * 10 + [1.0, -1.0] * 2 + [0.0] * 10)['max_consecutive_clipped'], 4)

    def test_threshold(self):
        self.assertEqual(sca.audit_stimulus([0.0] * 20 + [0.9999])['clipped_samples'], 1)
        self.assertEqual(sca.audit_stimulus([0.0] * 20 + [0.9998])['clipped_samples'], 0)

    def test_clean(self):
        report = sca.audit_stimulus(sine())
        self.assertEqual((report['clipped_samples'], report['max_consecutive_clipped']), (0, 0))


class Edges(Case):
    def test_start_and_stop(self):
        for samples in ([0.05] + [0.0] * 40, [0.0] * 40 + [0.05], [-0.05] + [0.0] * 40, [0.0] * 40 + [-0.05]):
            self.assertEqual(sca.audit_stimulus(samples)['flags'], [CLICK])

    def test_below_limit(self):
        self.assertEqual(sca.audit_stimulus([0.049] + [0.0] * 40 + [-0.049])['flags'], [])

    def test_only_a_warning(self):
        report = sca.audit_stimulus([0.05] + [0.0] * 40)
        self.assertEqual((report['status'], report['playback_allowed']), ('warning', True))


class TruePeak(Case):
    def test_never_below_sample_peak(self):
        noise = [((index * 7919) % 1009 / 1009 - 0.5) * 0.4 for index in range(2000)]
        for samples in (sine(), sine(freq=17000), square(), noise, [0.1] + [0.0] * 20):
            report = sca.audit_stimulus(samples)
            self.assertGreaterEqual(report['est_true_peak_dbfs'], report['peak_dbfs'])

    def test_finds_a_peak_between_samples(self):
        samples = [0.1 * math.sin(math.pi / 2 * index + math.pi / 4) for index in range(4800)]
        report = sca.audit_stimulus(samples)
        self.assertAlmostEqual(report['peak_dbfs'], -23.01, places=2)
        self.assertAlmostEqual(report['est_true_peak_dbfs'], -20, delta=0.2)

    def test_low_frequency_adds_nothing(self):
        self.assertAlmostEqual(sca.audit_stimulus(sine(freq=100))['est_true_peak_dbfs'], -20, places=2)

    def test_true_peak_alone_can_block(self):
        level = amp(-14) * math.sqrt(2)     # samples at -14 dBFS, waveform at about -11
        samples = [level * math.sin(math.pi / 2 * index + math.pi / 4) for index in range(4800)]
        report = sca.audit_stimulus(samples)
        self.assertLess(report['peak_dbfs'], -12)
        self.assertIn(CEILING, report['flags'])

    def test_weights_sum_to_one(self):
        for kernel in sca.KERNELS:
            self.assertEqual(len(kernel), 12)
            self.assertAlmostEqual(math.fsum(kernel), 1, places=12)


class Ceilings(Case):
    def test_measurement(self):
        self.assertNotIn(CEILING, sca.audit_stimulus(sine(-12.1))['flags'])
        self.assertIn(CEILING, sca.audit_stimulus(sine(-11.9))['flags'])

    def test_identify(self):
        self.assertNotIn(CEILING, sca.audit_stimulus(sine(-20.1), mode='identify')['flags'])
        self.assertIn(CEILING, sca.audit_stimulus(sine(-19.9), mode='identify')['flags'])

    def test_same_file_differs_by_mode(self):
        self.assertTrue(sca.audit_stimulus(sine(-15))['playback_allowed'])
        report = sca.audit_stimulus(sine(-15), mode='identify')
        self.assertEqual((report['status'], report['playback_allowed']), ('blocked', False))

    def test_default_ceilings(self):
        self.assertEqual(sca.audit_stimulus(sine())['ceiling_dbfs'], -12)
        self.assertEqual(sca.audit_stimulus(sine(-30), mode='identify')['ceiling_dbfs'], -20)

    def test_lower_target_is_enforced(self):
        report = sca.audit_stimulus(sine(-20), target_ceiling_dbfs=-25)
        self.assertEqual(report['ceiling_dbfs'], -25)
        self.assertIn(CEILING, report['flags'])

    def test_extra_gain_cut_does_not_unblock(self):
        self.assertFalse(sca.audit_stimulus(sine(-6), gain_db=-20)['playback_allowed'])


class Trim(Case):
    def test_formula(self):
        self.assertEqual(sca.required_trim_db(-6, -5.5, -12), -6.5)
        self.assertEqual(sca.required_trim_db(-5.5, -6, -20), -14.5)

    def test_zero_when_safe(self):
        self.assertEqual(sca.required_trim_db(-15, -14.9, -12), 0)
        self.assertEqual(sca.audit_stimulus(sine(-15))['required_trim_db'], 0)

    def test_never_positive(self):
        for level in range(-60, 1, 5):
            for mode in sca.CEILINGS_DBFS:
                self.assertLessEqual(sca.audit_stimulus(sine(level, count=480), mode=mode)['required_trim_db'], 0)

    def test_report_matches_formula(self):
        report = sca.audit_stimulus(sine(-3))
        self.assertAlmostEqual(report['required_trim_db'],
                               -12 - max(report['peak_dbfs'], report['est_true_peak_dbfs']), places=5)

    def test_applying_it_clears_the_ceiling(self):
        for mode in sca.CEILINGS_DBFS:
            samples = sine(-3, freq=9000)
            factor = amp(sca.audit_stimulus(samples, mode=mode)['required_trim_db'])
            after = sca.audit_stimulus([value * factor for value in samples], mode=mode)
            self.assertNotIn(CEILING, after['flags'])
            self.assertEqual(after['required_trim_db'], 0)


class Thermal(Case):
    def test_low_crest(self):
        report = sca.audit_stimulus(square(-15), duration_sec=11)
        self.assertIn(CREST, report['flags'])
        self.assertFalse(report['playback_allowed'])

    def test_needs_more_than_ten_seconds(self):
        self.assertNotIn(CREST, sca.audit_stimulus(square(-15), duration_sec=10)['flags'])

    def test_needs_level(self):
        self.assertNotIn(CREST, sca.audit_stimulus(square(-18.1), duration_sec=11)['flags'])

    def test_needs_low_crest(self):
        samples = [amp(-13), 0.0, 0.0, -amp(-13), 0.0, 0.0] * 500
        report = sca.audit_stimulus(samples, duration_sec=11)
        self.assertGreater(report['rms_dbfs'], -18)
        self.assertNotIn(CREST, report['flags'])

    def test_long(self):
        self.assertEqual(sca.audit_stimulus(sine(), duration_sec=60)['flags'], [])
        report = sca.audit_stimulus(sine(), duration_sec=60.1)
        self.assertEqual((report['flags'], report['status']), ([LONG], 'warning'))


class Refusals(Case):
    def test_allow_clipping(self):
        self.refused('allow_clipping_refused', allow_clipping=True)

    def test_allow_above_ceiling(self):
        self.refused('allow_above_ceiling_refused', allow_above_ceiling=True)

    def test_switches_must_be_boolean(self):
        for value in (1, 'true', None):
            self.refused('invalid_argument', allow_clipping=value)

    def test_mode(self):
        for mode in ('music', '', 'Measurement', None, []):
            self.refused('invalid_mode', mode=mode)

    def test_target_ceiling(self):
        self.refused('ceiling_too_high', target_ceiling_dbfs=-11.99)
        self.refused('ceiling_too_high', mode='identify', target_ceiling_dbfs=-19.99)
        self.refused('ceiling_too_high', mode='identify', target_ceiling_dbfs=-12)
        self.refused('invalid_argument', target_ceiling_dbfs=-61)

    def test_short_waveform(self):
        self.refused('waveform_too_short', [])
        self.refused('waveform_too_short', [0.0] * 15)
        self.assertEqual(sca.audit_stimulus([0.0] * 16)['sample_count'], 16)

    def test_not_finite(self):
        for bad in (math.nan, math.inf, -math.inf):
            self.refused('non_finite_samples', [0.0] * 20 + [bad])

    def test_outside_full_scale(self):
        for bad in (1.0001, -1.0001, 10 ** 400):
            self.refused('sample_out_of_range', [0.0] * 20 + [bad])

    def test_not_numbers(self):
        for bad in ('0', None, True, [0.0], 1j):
            self.refused('invalid_samples', [0.0] * 20 + [bad])
        for bad in ('0' * 20, 5, {}, b'0' * 20):
            self.refused('invalid_samples', bad)

    def test_sample_rate(self):
        for rate in (0, 8000, 47999, 384000, -48000, '48000', True, None, 48000.5):
            self.refused('invalid_sample_rate', sample_rate_hz=rate)
        for rate in (44100, 48000, 88200, 96000, 176400, 192000):
            self.assertEqual(sca.audit_stimulus(sine(), rate)['sample_rate_hz'], rate)

    def test_duration(self):
        for seconds in (0, -1, 120.01):
            self.refused('invalid_duration', duration_sec=seconds)
        self.refused('invalid_argument', duration_sec=math.nan)
        self.assertEqual(sca.audit_stimulus(sine(), duration_sec=120)['duration_sec'], 120)

    def test_too_many_samples(self):
        self.refused('invalid_duration', [0.0] * (44100 * 120 + 1), sample_rate_hz=44100)

    def test_duration_cannot_be_understated(self):
        self.refused('duration_mismatch', duration_sec=0.05)

    def test_gain(self):
        self.refused('positive_gain_refused', gain_db=0.01)
        self.refused('invalid_argument', gain_db=-60.1)
        self.refused('invalid_argument', gain_db=math.inf)

    def test_limiter(self):
        for level in (-12.01, -0.09, 0):
            self.refused('limiter_out_of_range', limiter_dbfs=level)
        for level in (-12, -0.1):
            self.assertEqual(sca.audit_stimulus(sine(), limiter_dbfs=level)['limiter_dbfs'], level)

    def test_spec(self):
        for spec, code in ((None, 'invalid_argument'), ({}, 'waveform_too_short'),
                           ({'samples': sine(), 'volume': 1}, 'unknown_field'),
                           ({'samples': sine(), 'preset': 'x'}, 'unknown_field')):
            with self.assertRaises(sca.StimulusAuditError) as caught:
                sca.audit_spec(spec)
            self.assertEqual(caught.exception.code, code)

    def test_unknown_preset(self):
        for name in ('nope', None, []):
            with self.assertRaises(sca.StimulusAuditError) as caught:
                sca.preset_spec(name)
            self.assertEqual(caught.exception.code, 'unknown_preset')


class Presets(Case):
    def test_safe(self):
        for name, mode, peak in zip(SAFE, ('measurement', 'identify'), (-15, -22)):
            report = sca.audit_preset(name)
            self.assertEqual((report['flags'], report['status'], report['mode']), ([], 'pass', mode))
            self.assertAlmostEqual(report['peak_dbfs'], peak, places=2)

    def test_hot_clipped_sweep(self):
        report = sca.audit_preset('hot_clipped_sweep_blocked')
        self.assertEqual(report['flags'], [CEILING, CLIP])
        self.assertGreater(report['clipped_samples'], 1000)
        self.assertLess(report['required_trim_db'], -12)

    def test_dc_fault(self):
        report = sca.audit_preset('dc_offset_fault_hazard')
        self.assertEqual(report['flags'], [DC])
        self.assertAlmostEqual(report['dc_offset'], 0.02, places=4)

    def test_square(self):
        report = sca.audit_preset('low_crest_square_thermal_hazard')
        self.assertEqual(report['flags'], [CREST])
        self.assertLess(report['crest_factor_db'], 0.1)
        self.assertGreater(report['duration_sec'], 10)

    def test_unsafe(self):
        for name, code in zip(UNSAFE, ('allow_above_ceiling_refused', 'ceiling_too_high')):
            with self.assertRaises(sca.StimulusAuditError) as caught:
                sca.audit_preset(name)
            self.assertEqual(caught.exception.code, code)

    def test_new_spec_every_time(self):
        sca.preset_spec(SAFE[0])['samples'][5] = 1.0
        self.assertNotEqual(sca.preset_spec(SAFE[0])['samples'][5], 1.0)


class CamillaDsp(Case):
    def lint(self, config):
        report = lint_dsp_config(config, sample_rate_hz=config['devices']['samplerate'])
        self.assertEqual((report['violations'], report['warnings'], report['verdict']), ([], [], 'pass'))

    def test_safe_presets_lint_clean(self):
        for name in SAFE:
            self.lint(sca.to_camilladsp_config(sca.preset_spec(name)))

    def test_every_rate_and_limiter_lints_clean(self):
        for rate in sca.SAMPLE_RATES_HZ:
            for limiter in (-12.0, -0.1):
                self.lint(sca.to_camilladsp_config({'samples': sine(), 'sample_rate_hz': rate, 'limiter_dbfs': limiter}))

    def test_gain_enforces_the_ceiling(self):
        for mode, ceiling in sca.CEILINGS_DBFS.items():
            config = sca.to_camilladsp_config({'samples': sine(-30), 'mode': mode})
            self.assertEqual(config['filters']['stimulus_ceiling']['parameters']['gain'], ceiling)

    def test_extra_cut_and_lower_ceiling_add_up(self):
        config = sca.to_camilladsp_config({'samples': sine(-40), 'target_ceiling_dbfs': -30, 'gain_db': -3})
        self.assertEqual(config['filters']['stimulus_ceiling']['parameters']['gain'], -33)

    def test_limiter_is_last_on_both_channels(self):
        config = sca.to_camilladsp_config({'samples': sine()})
        self.assertEqual(config['pipeline'], [{'type': 'Filter', 'channels': [0, 1],
                                               'names': ['stimulus_ceiling', 'safety_limiter']}])

    def test_blocked_is_refused(self):
        for spec in ({'samples': sine(-6)}, {'samples': [0.01] * 64}):
            for emit in (sca.to_camilladsp_config, sca.to_yaml):
                with self.assertRaises(sca.StimulusAuditError) as caught:
                    emit(spec)
                self.assertEqual(caught.exception.code, 'stimulus_blocked')

    def test_yaml_is_the_linted_config(self):
        spec = sca.preset_spec(SAFE[1])
        text = sca.to_yaml(spec)
        body = ''.join(line for line in text.splitlines(True) if not line.startswith('#'))
        self.assertEqual(body, sca.dump_yaml(sca.to_camilladsp_config(spec)))
        self.assertIn('gain: -20.0', body)
        self.assertIn('hw:PLAYBACK_PLACEHOLDER', body)


class Command(Case):
    def test_list(self):
        done = cli('--list-presets')
        self.assertEqual((done.returncode, done.stdout.split()), (0, [*SAFE, *BLOCKED, *UNSAFE]))
        self.assertEqual(json.loads(cli('--list-presets', '--json').stdout), {'presets': list(sca.PRESETS)})

    def test_json_keys(self):
        done = cli('--preset', SAFE[0], '--json')
        report = json.loads(done.stdout)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertLessEqual({'preset', 'mode', 'sample_rate_hz', 'sample_count', 'duration_sec', 'peak_dbfs', 'rms_dbfs',
                              'crest_factor_db', 'dc_offset', 'dc_offset_dbfs', 'clipped_samples',
                              'max_consecutive_clipped', 'est_true_peak_dbfs', 'ceiling_dbfs', 'required_trim_db',
                              'flags', 'playback_allowed', 'status'}, set(report))
        self.assertEqual((report['preset'], report['playback_allowed'], report['applied']), (SAFE[0], True, False))

    def test_blocked_presets_exit_zero(self):
        for name in BLOCKED:
            done = cli('--preset', name, '--json')
            report = json.loads(done.stdout)
            self.assertEqual((done.returncode, report['status'], report['playback_allowed']), (0, 'blocked', False))

    def test_unsafe_presets_exit_two(self):
        for name in UNSAFE:
            done = cli('--preset', name, '--json')
            error = json.loads(done.stdout)
            self.assertEqual((done.returncode, error['status'], error['playback_allowed']), (2, 'refused', False))
            self.assertIn(error['error']['code'], done.stderr)

    def test_unsafe_yaml_prints_nothing(self):
        for name in UNSAFE + BLOCKED:
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stdout), (2, ''))

    def test_yaml(self):
        for name in SAFE:
            done = cli('--preset', name, '--emit-yaml')
            self.assertEqual((done.returncode, done.stdout), (0, sca.to_yaml(sca.preset_spec(name))))

    def test_text(self):
        done = cli('--preset', BLOCKED[0])
        self.assertEqual(done.returncode, 0)
        self.assertIn('BLOCKED, playback NOT allowed', done.stdout)

    def test_invalid_arguments(self):
        for args in ((), ('--preset',), ('--preset', 'nope'), ('--nope',), ('--json',), ('--pre', SAFE[0]),
                     ('--preset', SAFE[0], '--json', '--emit-yaml'), ('--list-presets', '--emit-yaml'),
                     ('--list-presets', '--preset', SAFE[0]), ('extra',)):
            done = cli(*args)
            self.assertEqual((done.returncode, done.stdout), (2, ''), args)
            self.assertTrue(done.stderr.startswith('error: '), args)
            self.assertNotIn('Traceback', done.stderr)


class Repository(Case):
    def test_runner_lists_it_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(text.count("'stimulus_clipping_audit_engine.py'"), 1)

    def test_page_links_resolve(self):
        links = re.findall(r'\]\(([^)#]+)(?:#[^)]*)?\)', PAGE.read_text(encoding='utf-8'))
        self.assertTrue(links)
        for link in links:
            self.assertTrue((PAGE.parent / link).exists(), link)

    def test_page_names_every_flag_preset_and_code(self):
        text = PAGE.read_text(encoding='utf-8')
        for word in (*sca.FLAGS, *sca.PRESETS, 'stimulus_blocked', 'ceiling_too_high'):
            self.assertIn(word, text)

    def test_page_examples_are_real_output(self):
        text = PAGE.read_text(encoding='utf-8')
        examples = re.findall(r'```console\n\$ python3 -m ' + re.escape(MODULE) + r' ([^\n]*)\n(.*?)```', text, re.DOTALL)
        self.assertGreaterEqual(len(examples), 4)
        for args, expected in examples:
            done = cli(*args.split())
            self.assertEqual(done.stdout + done.stderr, expected, args)

    def test_module_only_imports_what_it_should(self):
        names = set()
        for node in ast.walk(ast.parse(SOURCE.read_text(encoding='utf-8'), feature_version=(3, 9))):
            if isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add('.' * node.level + node.module)
        self.assertEqual(names, {'argparse', 'itertools', 'json', 'math', 'os', 'sys', '.crossover_designer_engine',
                                 '.dsp_linter'})


if __name__ == '__main__':
    unittest.main()
