"""The streaming codec headroom engine: budget, trim, flags, refusals, CamillaDSP output, command line and guide.

Synthetic only: nothing here opens a device or a network socket, and all values are made up.
Run it with PYTHONPATH=. python3 -B tests/streaming_codec_headroom_engine.py.
"""
import ast
import contextlib
import io
import itertools
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import streaming_codec_headroom_engine as sc

MODULE = ROOT / 'garage_audio/streaming_codec_headroom_engine.py'
PAGE = ROOT / 'docs/streaming-codec-headroom-engine.md'
RUNNER = ROOT / 'scripts/run-synthetic-tests'
BASE = {'codec': 'spotify_vorbis_320', 'source_sample_rate_hz': 44100, 'master_sample_peak_dbfs': -0.1,
        'master_lufs': -8.0}
ARGS = ('--codec', 'spotify_vorbis_320', '--source-sample-rate-hz', '44100', '--master-sample-peak-dbfs', '-0.1',
        '--master-lufs', '-8')
NOT_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '-1', None, [-1.0], 1j, 10 ** 400)
SAFE = ('spotify_320_loud_rock_44k_to_48k_trimmed', 'bt_sbc_loud_edm_heavy_isp_and_latency_warn',
        'flac_lossless_dynamic_jazz_48k_native_safe', 'airplay2_alac_ported_sub_guarded')
UNSAFE = ('unsafe_allow_isp_clipping', 'unsafe_positive_makeup_gain')
# name: overshoot dB, HF ceiling Hz, latency ms
TABLE = {'flac_lossless': (0.0, 20000, 15), 'airplay_alac': (0.0, 20000, 2000), 'airplay2_alac': (0.0, 20000, 50),
         'spotify_vorbis_320': (0.8, 20000, 35), 'spotify_vorbis_160': (1.3, 18000, 35),
         'spotify_vorbis_96': (1.8, 15500, 35), 'aac_256': (0.9, 19500, 45), 'aac_128': (1.6, 16500, 55),
         'bt_sbc': (2.0, 16000, 160), 'bt_aptx': (1.1, 19000, 70), 'bt_ldac_990': (0.5, 20000, 110)}


def analyze(**changes):
    return sc.analyze(**{**BASE, **changes})


def preset(name):
    return sc.analyze(**sc.preset_inputs(name))


def run(*args):
    """Exit status, stdout and stderr of the command line."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = sc.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def refused(self, text, **changes):
        with self.assertRaisesRegex(sc.StreamingCodecHeadroomError, text):
            analyze(**changes)

    def cli_refused(self, text, *args):
        status, out, err = run(*args)
        self.assertEqual((status, out), (2, ''))
        self.assertIn(text, err)


class CodecTable(Case):
    def test_values(self):
        self.assertEqual({name: (c.isp_overshoot_db, c.hf_ceiling_hz, c.latency_ms) for name, c in sc.CODECS.items()},
                         TABLE)

    def test_isp_ranking(self):
        self.assertGreater(sc.codec_isp_db('bt_sbc'), sc.codec_isp_db('spotify_vorbis_320'))
        self.assertGreater(sc.codec_isp_db('spotify_vorbis_320'), sc.codec_isp_db('flac_lossless'))

    def test_sbc_is_the_worst(self):
        self.assertEqual(max(sc.CODECS, key=sc.codec_isp_db), 'bt_sbc')

    def test_vorbis_overshoot_falls_with_bitrate(self):
        values = [sc.codec_isp_db(f'spotify_vorbis_{rate}') for rate in (96, 160, 320)]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_lossless_adds_nothing(self):
        for codec in sc.CODECS.values():
            self.assertEqual(codec.lossless, codec.isp_overshoot_db == 0.0, codec.name)

    def test_bitrates(self):
        lossy = {name: codec.bitrate_kbps for name, codec in sc.CODECS.items() if not codec.lossless}
        self.assertEqual(lossy, {'spotify_vorbis_320': 320, 'spotify_vorbis_160': 160, 'spotify_vorbis_96': 96,
                                 'aac_256': 256, 'aac_128': 128, 'bt_sbc': 328, 'bt_aptx': 352, 'bt_ldac_990': 990})
        for codec in sc.CODECS.values():
            if codec.lossless:
                self.assertTrue(500 <= codec.bitrate_kbps <= 1411, codec.name)

    def test_report_carries_the_codec(self):
        report = analyze(codec='bt_aptx')
        self.assertEqual((report.codec_bitrate_kbps, report.codec_hf_ceiling_hz, report.transport_latency_ms),
                         (352, 19000, 70.0))


class Overshoot(Case):
    def test_master_anchors(self):
        for lufs, expected in ((-40, 0.4), (-18, 0.4), (-16, 0.4), (-12, 0.96), (-11, 1.1), (-6, 1.8), (-3, 1.8)):
            self.assertEqual(sc.master_isp_db(lufs), expected, lufs)

    def test_master_is_monotonic_and_clamped(self):
        values = [sc.master_isp_db(tenth / 10) for tenth in range(-400, -29)]
        self.assertEqual(values, sorted(values))
        self.assertEqual((min(values), max(values)), (0.4, 1.8))

    def test_loud_masters_overshoot_more(self):
        self.assertGreater(sc.master_isp_db(-8), sc.master_isp_db(-12))

    def test_asrc_44_to_48(self):
        self.assertEqual(sc.asrc_isp_db(44100, 48000), 0.7)

    def test_asrc_native(self):
        self.assertEqual(sc.asrc_isp_db(48000, 48000), 0.0)

    def test_asrc_for_every_pair(self):
        for source, rate in itertools.product(sc.SAMPLE_RATES_HZ, repeat=2):
            self.assertEqual(sc.asrc_isp_db(source, rate), 0.0 if source == rate else 0.7)

    def test_asrc_moves_the_prediction(self):
        change = analyze().predicted_true_peak_dbtp - analyze(source_sample_rate_hz=48000).predicted_true_peak_dbtp
        self.assertAlmostEqual(change, 0.7)

    def test_dsp_rate_defaults_to_48k(self):
        self.assertEqual(analyze().dsp_sample_rate_hz, 48000)


class Trim(Case):
    def test_prediction_is_the_sum(self):
        self.assertEqual(analyze().predicted_true_peak_dbtp, 2.92)          # -0.1 + 1.52 + 0.8 + 0.7

    def test_exact_trim(self):
        report = analyze()
        self.assertEqual((report.headroom_trim_db, report.post_trim_true_peak_dbtp), (-3.92, -1.0))

    def test_no_trim_below_the_ceiling(self):
        report = preset(SAFE[2])
        self.assertEqual((report.headroom_trim_db, report.post_trim_true_peak_dbtp), (0.0, -2.6))

    def test_exactly_at_the_ceiling(self):
        report = analyze(codec='flac_lossless', source_sample_rate_hz=48000, master_lufs=-16,
                         master_sample_peak_dbfs=-1.4)
        self.assertEqual((report.predicted_true_peak_dbtp, report.headroom_trim_db), (-1.0, 0.0))

    def test_just_above_the_ceiling(self):
        report = analyze(codec='flac_lossless', source_sample_rate_hz=48000, master_lufs=-16,
                         master_sample_peak_dbfs=-1.3999)
        self.assertEqual(report.headroom_trim_db, -0.01)
        self.assertLess(report.post_trim_true_peak_dbtp, -1.0)

    def test_rounds_down(self):
        report = analyze(master_sample_peak_dbfs=-0.099)                    # needs 3.921
        self.assertEqual(report.headroom_trim_db, -3.93)

    def test_never_positive_and_never_above_the_ceiling(self):
        peaks, loudness = (0.0, -0.1, -0.333, -1.0, -3.1, -6.0, -40.0), (-3.0, -7.0, -9.37, -12.0, -18.0)
        for codec, peak, lufs, rate, ceiling in itertools.product(sc.CODECS, peaks, loudness, (44100, 48000),
                                                                 (-1.0, -1.57, -12.0)):
            report = analyze(codec=codec, master_sample_peak_dbfs=peak, master_lufs=lufs, source_sample_rate_hz=rate,
                             target_true_peak_ceiling_dbtp=ceiling)
            needed = max(0.0, report.predicted_true_peak_dbtp - ceiling)
            self.assertLessEqual(report.headroom_trim_db, 0.0)
            self.assertLessEqual(report.post_trim_true_peak_dbtp, ceiling)
            self.assertAlmostEqual(-report.headroom_trim_db, needed, delta=0.0100001)

    def test_lower_ceiling_needs_more(self):
        self.assertEqual(analyze(target_true_peak_ceiling_dbtp=-3.0).headroom_trim_db, -5.92)

    def test_defaults(self):
        report = analyze()
        self.assertEqual((report.target_true_peak_ceiling_dbtp, report.limiter_db), (-1.0, -1.0))

    def test_inputs_at_the_limits_are_accepted(self):
        for changes in ({'master_sample_peak_dbfs': 0.0}, {'master_sample_peak_dbfs': -40}, {'master_lufs': -3},
                        {'master_lufs': -40}, {'target_true_peak_ceiling_dbtp': -0.1, 'limiter_db': -0.1},
                        {'target_true_peak_ceiling_dbtp': -12, 'limiter_db': -12}):
            with self.subTest(changes):
                sc.emit_camilladsp_yaml(analyze(**changes))


class Flags(Case):
    def test_trimmed(self):
        flags = analyze().flags
        self.assertIn(sc.FLAG_PREVENTED, flags)
        self.assertNotIn(sc.FLAG_SAFE, flags)

    def test_safe(self):
        self.assertEqual(preset(SAFE[2]).flags, ('TRUE_PEAK_HEADROOM_SAFE', 'NO_POSITIVE_MAKEUP_GAIN_VERIFIED'))

    def test_asrc(self):
        self.assertIn('ASRC_RESAMPLING_OVERSHOOT_ACTIVE', analyze().flags)
        self.assertNotIn('ASRC_RESAMPLING_OVERSHOOT_ACTIVE', analyze(source_sample_rate_hz=48000).flags)

    def test_low_bitrate(self):
        flagged = {name for name in sc.CODECS if 'LOW_BITRATE_CODEC_HEADROOM_WARN' in analyze(codec=name).flags}
        self.assertEqual(flagged, {'spotify_vorbis_96', 'aac_128', 'bt_sbc'})

    def test_lipsync(self):
        flagged = {name for name in sc.CODECS if 'BLUETOOTH_A_V_LIPSYNC_WARN' in analyze(codec=name).flags}
        self.assertEqual(flagged, {name for name, row in TABLE.items() if row[2] > 60})
        self.assertLessEqual({'bt_sbc', 'bt_aptx', 'bt_ldac_990'}, flagged)

    def test_cut_only_is_always_there(self):
        for name in sc.CODECS:
            self.assertEqual(analyze(codec=name).flags.count('NO_POSITIVE_MAKEUP_GAIN_VERIFIED'), 1)


class Refusals(Case):
    def test_isp_clipping(self):
        self.refused('allow_isp_clipping', allow_isp_clipping=True)

    def test_makeup_gain(self):
        self.refused('positive_makeup_gain', positive_makeup_gain=True)

    def test_switches_take_only_false(self):
        for value in (1, 0, 'yes', None):
            self.refused('allow_isp_clipping', allow_isp_clipping=value)
            self.refused('positive_makeup_gain', positive_makeup_gain=value)

    def test_unknown_codec(self):
        for value in ('mp3_128', '', 'BT_SBC', None, 5, ['bt_sbc']):
            self.refused('codec', codec=value)

    def test_source_rate(self):
        for value in (0, 22050, 44101, 384000, -48000, '44100', None, True, math.nan, math.inf):
            self.refused('source_sample_rate_hz', source_sample_rate_hz=value)

    def test_dsp_rate(self):
        for value in (0, 32000, 48000.5, '48000', None, math.nan):
            self.refused('dsp_sample_rate_hz', dsp_sample_rate_hz=value)

    def test_sample_peak(self):
        for value in (0.01, 3.0, -40.01):
            self.refused('master_sample_peak_dbfs', master_sample_peak_dbfs=value)

    def test_lufs(self):
        for value in (-2.99, 0.0, -40.01):
            self.refused('master_lufs', master_lufs=value)

    def test_ceiling(self):
        for value in (-0.09, 0.0, 1.0, -12.01):
            self.refused('target_true_peak_ceiling_dbtp', target_true_peak_ceiling_dbtp=value, limiter_db=-0.1)

    def test_ceiling_above_limiter(self):
        self.refused('above limiter_db', target_true_peak_ceiling_dbtp=-1.0, limiter_db=-1.01)

    def test_limiter(self):
        for value in (-0.09, 0.0, 1.0, -12.01):
            self.refused('limiter_db', limiter_db=value)

    def test_not_numbers(self):
        for name in ('master_sample_peak_dbfs', 'master_lufs', 'target_true_peak_ceiling_dbtp', 'limiter_db'):
            for value in NOT_NUMBERS:
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused(name, **{name: value})

    def test_enclosure(self):
        for value in ('bandpass', '', 1, ['ported']):
            self.refused('enclosure_type', enclosure_type=value)

    def test_helpers_check_too(self):
        for call in (lambda: sc.master_isp_db(0.0), lambda: sc.codec_isp_db('x'), lambda: sc.asrc_isp_db(1, 48000),
                     lambda: sc.ported_hpf_floor_hz(math.nan), lambda: sc.preset_inputs('x')):
            self.assertRaises(sc.StreamingCodecHeadroomError, call)

    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(sc.StreamingCodecHeadroomError, ValueError))


class Subsonic(Case):
    def test_floor(self):
        for tuning, floor in ((15.0, 18.0), (24.0, 18.0), (30.0, 22.5), (40.0, 30.0)):
            self.assertEqual(sc.ported_hpf_floor_hz(tuning), floor)

    def test_ported_defaults_to_the_floor(self):
        for tuning in (20.0, 24.0, 33.3, 45.0):
            self.assertEqual(analyze(enclosure_type='ported', fb_hz=tuning).sub_hpf_hz, max(18.0, 0.75 * tuning))

    def test_ported_below_the_floor(self):
        self.refused('sub_hpf_hz', enclosure_type='ported', fb_hz=30.0, sub_hpf_hz=22.49)
        self.refused('sub_hpf_hz', enclosure_type='ported', fb_hz=20.0, sub_hpf_hz=17.9)

    def test_ported_at_the_floor(self):
        self.assertEqual(analyze(enclosure_type='ported', fb_hz=30.0, sub_hpf_hz=22.5).sub_hpf_hz, 22.5)

    def test_ported_needs_the_tuning(self):
        self.refused('fb_hz', enclosure_type='ported')
        self.refused('fb_hz', enclosure_type='ported', sub_hpf_hz=30.0)

    def test_tuning_needs_ported(self):
        self.refused('fb_hz', fb_hz=30.0)
        self.refused('fb_hz', enclosure_type='sealed', fb_hz=30.0)

    def test_bad_numbers(self):
        for value in NOT_NUMBERS + (0.0, -30.0, 500.0):
            if value is not None:
                self.refused('fb_hz', enclosure_type='ported', fb_hz=value)
                self.refused('sub_hpf_hz', sub_hpf_hz=value)

    def test_sealed_and_none_default(self):
        self.assertEqual((analyze().sub_hpf_hz, analyze(enclosure_type='sealed').sub_hpf_hz), (20.0, 20.0))

    def test_written_corner_is_not_below_the_floor(self):
        for tuning in (24.1, 28.7777, 33.3333333, 200.0):
            report = analyze(enclosure_type='ported', fb_hz=tuning)
            freq = sc.camilladsp_config(report)['filters']['subsonic_highpass']['parameters']['freq']
            self.assertGreaterEqual(freq, 0.75 * tuning)
            sc.emit_camilladsp_yaml(report)


class Yaml(Case):
    def test_order_with_a_pad(self):
        step, = sc.camilladsp_config(analyze())['pipeline']
        self.assertEqual(step['names'], ['headroom_pad', 'subsonic_highpass', 'true_peak_limiter'])
        self.assertEqual(step['channels'], [0, 1])

    def test_no_pad_if_none_is_needed(self):
        config = sc.camilladsp_config(preset(SAFE[2]))
        self.assertEqual(config['pipeline'][0]['names'], ['subsonic_highpass', 'true_peak_limiter'])
        self.assertNotIn('headroom_pad', config['filters'])

    def test_values(self):
        config = sc.camilladsp_config(analyze(limiter_db=-0.5, dsp_sample_rate_hz=96000))
        self.assertEqual(config['devices']['samplerate'], 96000)
        self.assertEqual(config['filters']['headroom_pad']['parameters']['gain'], -3.92)
        self.assertEqual(config['filters']['true_peak_limiter']['parameters']['clip_limit'], -0.5)

    def test_neutral_devices(self):
        devices = sc.camilladsp_config(analyze())['devices']
        self.assertEqual((devices['capture']['type'], devices['playback']['type']), ('Stdin', 'Stdout'))

    def test_lints_clean_on_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                report = preset(name)
                result = sc.lint_report_config(report, sc.camilladsp_config(report))
                self.assertEqual((result['verdict'], result['violations'], result['warnings']), ('pass', [], []))

    def test_lints_clean_at_every_rate_and_codec(self):
        for rate, codec in itertools.product(sc.SAMPLE_RATES_HZ, sc.CODECS):
            sc.emit_camilladsp_yaml(analyze(codec=codec, dsp_sample_rate_hz=rate))

    def test_ported_is_linted_with_its_tuning(self):
        report = preset(SAFE[3])
        config = sc.camilladsp_config(report)
        config['filters']['subsonic_highpass']['parameters']['freq'] = 10.0
        self.assertEqual(sc.lint_report_config(report, config)['verdict'], 'fail')

    def test_refuses_what_the_linter_does_not_pass(self):
        clean = {'verdict': 'pass', 'violations': [], 'warnings': []}
        for change in ({'verdict': 'fail'}, {'verdict': 'warn'}, {'violations': ['x']}, {'warnings': ['x']}):
            with mock.patch.object(sc, 'lint_dsp_config', return_value={**clean, **change}):
                with self.assertRaisesRegex(sc.StreamingCodecHeadroomError, 'linter'):
                    sc.emit_camilladsp_yaml(analyze())

    def test_text_has_the_values_of_the_config(self):
        text = sc.emit_camilladsp_yaml(preset(SAFE[3]))
        for line in ('  samplerate: 48000', '      gain: -2.64', '      freq: 25.0', '      clip_limit: -1.0',
                     '    names: [headroom_pad, subsonic_highpass, true_peak_limiter]'):
            self.assertIn(line + '\n', text)

    def test_no_exponents(self):
        report = analyze(limiter_db=-0.1, target_true_peak_ceiling_dbtp=-0.1, master_sample_peak_dbfs=-1e-300)
        self.assertNotRegex(sc.emit_camilladsp_yaml(report), r'\de-?\d')


class Presets(Case):
    def test_names(self):
        self.assertEqual(tuple(sc.PRESETS), SAFE + UNSAFE)

    def test_spotify(self):
        report = preset(SAFE[0])
        self.assertLess(report.headroom_trim_db, 0.0)
        self.assertEqual(report.flags, (sc.FLAG_PREVENTED, sc.FLAG_ASRC, sc.FLAG_CUT_ONLY))

    def test_bluetooth(self):
        report = preset(SAFE[1])
        self.assertEqual(report.headroom_trim_db, -5.4)
        self.assertLessEqual({sc.FLAG_PREVENTED, sc.FLAG_LOW_BITRATE, sc.FLAG_LIPSYNC}, set(report.flags))

    def test_airplay_ported(self):
        report = preset(SAFE[3])
        self.assertEqual(report.enclosure_type, 'ported')
        self.assertGreaterEqual(report.sub_hpf_hz, max(18.0, 0.75 * report.fb_hz))
        self.assertNotIn(sc.FLAG_LIPSYNC, report.flags)

    def test_unsafe_are_refused(self):
        for name in UNSAFE:
            self.assertRaises(sc.StreamingCodecHeadroomError, preset, name)

    def test_inputs_are_a_copy(self):
        sc.preset_inputs(SAFE[0])['codec'] = 'x'
        self.assertEqual(sc.preset_inputs(SAFE[0])['codec'], 'spotify_vorbis_320')


class CommandLine(Case):
    def test_list_presets(self):
        status, out, err = run('--list-presets')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual([line for line in out.splitlines() if not line.startswith(' ')], list(sc.PRESETS))

    def test_list_presets_json(self):
        data = json.loads(run('--list-presets', '--json')[1])
        self.assertEqual([item['name'] for item in data['presets']], list(sc.PRESETS))

    def test_text(self):
        status, out, _ = run('--preset', SAFE[0])
        self.assertEqual(status, 0)
        self.assertIn('-3.92 dB', out)
        self.assertIn(sc.FLAG_PREVENTED, out)

    def test_json(self):
        for name in SAFE:
            status, out, _ = run('--preset', name, '--json')
            self.assertEqual((status, json.loads(out)), (0, preset(name).to_dict()))

    def test_emit_yaml(self):
        for name in SAFE:
            self.assertEqual(run('--preset', name, '--emit-yaml'), (0, sc.emit_camilladsp_yaml(preset(name)), ''))

    def test_json_with_yaml(self):
        data = json.loads(run('--preset', SAFE[0], '--json', '--emit-yaml')[1])
        self.assertEqual(data['camilladsp_yaml'], sc.emit_camilladsp_yaml(preset(SAFE[0])))

    def test_own_values(self):
        self.assertEqual(json.loads(run(*ARGS, '--json')[1]), analyze().to_dict())

    def test_options_replace_preset_values(self):
        data = json.loads(run('--preset', SAFE[0], '--codec', 'bt_sbc', '--json')[1])
        self.assertEqual((data['codec'], data['master_lufs']), ('bt_sbc', -8.0))

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for extra in ((), ('--emit-yaml',)):
                self.cli_refused(name.removeprefix('unsafe_'), '--preset', name, *extra)

    def test_unsafe_switches(self):
        self.cli_refused('allow_isp_clipping', *ARGS, '--allow-isp-clipping')
        self.cli_refused('positive_makeup_gain', *ARGS, '--positive-makeup-gain')

    def test_refused_values(self):
        for option, value in (('codec', 'mp3'), ('source-sample-rate-hz', '22050'), ('dsp-sample-rate-hz', '1'),
                              ('master-sample-peak-dbfs', '0.1'), ('master-sample-peak-dbfs', '-41'),
                              ('master-lufs', '-2'), ('master-lufs', '-41'), ('master-lufs', 'nan'),
                              ('target-true-peak-ceiling-dbtp', '0'), ('target-true-peak-ceiling-dbtp', '-13'),
                              ('target-true-peak-ceiling-dbtp', '-0.5'), ('limiter-db', '0'), ('limiter-db', '-13'),
                              ('enclosure-type', 'horn'), ('enclosure-type', 'ported'), ('sub-hpf-hz', 'inf')):
            with self.subTest(option=option, value=value):
                self.cli_refused('error: ', *ARGS, f'--{option}={value}')

    def test_ported_below_the_floor(self):
        self.cli_refused('sub_hpf_hz', '--preset', SAFE[3], '--sub-hpf-hz', '20')

    def test_missing_values(self):
        self.cli_refused('--codec, --source-sample-rate-hz')
        self.cli_refused('--master-lufs', *ARGS[:-2])

    def test_unknown_preset_and_text_for_a_number(self):
        self.cli_refused('preset', '--preset', 'nope')
        self.cli_refused('invalid', *ARGS, '--limiter-db', 'loud')

    def test_json_refusal(self):
        status, out, err = run('--preset', UNSAFE[0], '--json')
        self.assertEqual((status, json.loads(out)['ok']), (2, False))
        self.assertIn('allow_isp_clipping', err)

    def test_as_a_process(self):
        for name, expected in ((SAFE[0], 0), (UNSAFE[1], 2)):
            result = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.streaming_codec_headroom_engine',
                                     '--preset', name], cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, expected, result.stderr)


class Repository(Case):
    TESTS = next(ast.literal_eval(node.value) for node in ast.parse(RUNNER.read_text(encoding='utf-8')).body
                 if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS')

    def test_registered_once(self):
        self.assertIn('streaming_codec_headroom_engine.py', self.TESTS)
        self.assertEqual(self.TESTS.count('streaming_codec_headroom_engine.py'), 1)

    def test_neighbours_stay_together(self):
        start = self.TESTS.index('group_delay_advisor.py')
        self.assertEqual(self.TESTS[start:start + 3], ('group_delay_advisor.py', 'thermal_compression_advisor.py',
                                                      'port_velocity_advisor.py'))

    def test_standard_library_only(self):
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                self.assertLessEqual({name.name for name in node.names}, sys.stdlib_module_names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                self.assertIn(node.module, sys.stdlib_module_names)

    def test_public_names_have_docstrings(self):
        for node in ast.parse(MODULE.read_text(encoding='utf-8')).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_guide_examples_are_real_output(self):
        blocks = re.findall(r'^```console\n\$ ([^\n]*)\n(.*?)^```$', PAGE.read_text(encoding='utf-8'), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 6)
        for command, shown in blocks:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', 'garage_audio.streaming_codec_headroom_engine'])
                _, out, err = run(*words[3:])
                self.assertEqual(shown, out + err)

    def test_guide_codec_table(self):
        rows = re.findall(r'^\| `(\w+)` \| [^|]+ \| (?:about )?(\d+) \| \+?([\d.]+) \| (\d+)\+? \| (\d+) \|$',
                          PAGE.read_text(encoding='utf-8'), re.M)
        self.assertEqual({row[0]: tuple(map(float, row[1:])) for row in rows},
                         {name: (codec.bitrate_kbps, *TABLE[name]) for name, codec in sc.CODECS.items()})

    def test_guide_links(self):
        for target in re.findall(r'\]\(([^)#]+)', PAGE.read_text(encoding='utf-8')):
            self.assertTrue((PAGE.parent / target).is_file(), target)


if __name__ == '__main__':
    unittest.main()
