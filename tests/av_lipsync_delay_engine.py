"""A/V lip-sync delay engine: latency formulas, BT.1359 grades, remedy, refusals, YAML and command line. Synthetic."""
import contextlib
import io
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

from garage_audio import av_lipsync_delay_engine as av
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.subwoofer_excursion_protection_engine import parse_yaml

ROOT = Path(__file__).resolve().parents[1]
MODULE = 'garage_audio.av_lipsync_delay_engine'
PAGE = ROOT / 'docs/av-lipsync-delay-engine.md'
OLED, PROJECTOR = 'oled_game_mode_optical_tight', 'garage_projector_65ms_lag_dsp_delay_capped'
CINEMA, BLUETOOTH = 'cinema_tv_linear_fir_4096_audio_late', 'bluetooth_sbc_sports_tv_out_of_sync'
NEGATIVE, OVER_CAP = 'unsafe_negative_dsp_delay', 'unsafe_dsp_delay_35ms_exceeds_cap'
BAD_NUMBERS = (math.nan, math.inf, -math.inf, True, False, '5', [], 10 ** 400)


def run(*args):
    """(status, stdout, stderr) of a command in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = av.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def at_offset(offset, **values):
    """The report of a plan with this offset: 230 ms of sound and a TV that fits."""
    base = {'source_transport': 'usb_line_in', 'source_transport_ms': 200.0, 'alsa_capture_buf_ms': 0.0,
            'dac_output_buf_ms': 0.0, 'sample_rate_hz': 48000, 'chunksize': 480, 'listener_distance_m': 3.43}
    return av.analyze(**{**base, 'tv_display_lag_ms': 230.0 - offset, **values})     # 200 + 20 + 10 ms


class Base(unittest.TestCase):
    def refused(self, field, **values):
        with self.assertRaises(av.AvLipsyncDelayError) as caught:
            av.analyze(**{'tv_display_lag_ms': 12.0, **values})
        self.assertIn(field, str(caught.exception))


class Formulas(Base):
    def test_fir_4096_at_48k(self):
        self.assertAlmostEqual(av.fir_latency_ms('linear_phase', 4096, 48000), 42.65625, places=9)

    def test_fir_is_taps_minus_one_over_twice_the_rate(self):
        for taps in (1, 2, 511, 1024, 65536):
            for rate in (44100, 48000, 96000):
                self.assertAlmostEqual(av.fir_latency_ms('linear_phase', taps, rate), (taps - 1) / (2 * rate) * 1000)

    def test_fir_zero_taps(self):
        self.assertEqual(av.fir_latency_ms('linear_phase', 0, 48000), 0.0)

    def test_fir_one_tap(self):
        self.assertEqual(av.fir_latency_ms('linear_phase', 1, 48000), 0.0)

    def test_fir_minimum_phase_and_none(self):
        self.assertEqual(av.fir_latency_ms('minimum_phase', 4096, 48000), 0.0)
        self.assertEqual(av.fir_latency_ms('none', 4096, 48000), 0.0)

    def test_fir_halves_at_double_rate(self):
        self.assertAlmostEqual(av.fir_latency_ms('linear_phase', 4096, 96000), 21.328125)

    def test_pipeline_known_values(self):
        for chunk, expected in ((256, 10.6666667), (512, 21.3333333), (1024, 42.6666667), (2048, 85.3333333)):
            self.assertAlmostEqual(av.camilladsp_pipeline_ms(chunk, 48000), expected, places=6)

    def test_pipeline_other_rates(self):
        self.assertAlmostEqual(av.camilladsp_pipeline_ms(1024, 44100), 46.4399093, places=6)
        self.assertAlmostEqual(av.camilladsp_pipeline_ms(1024, 96000), 21.3333333, places=6)

    def test_flight(self):
        self.assertAlmostEqual(av.acoustic_tof_ms(343.0), 1000.0)
        self.assertAlmostEqual(av.acoustic_tof_ms(3.43), 10.0)

    def test_formula_helpers_refuse(self):
        for call in (lambda: av.camilladsp_pipeline_ms(0, 48000), lambda: av.camilladsp_pipeline_ms(256, 0),
                     lambda: av.fir_latency_ms('linear_phase', -1, 48000), lambda: av.fir_latency_ms('x', 1, 48000),
                     lambda: av.acoustic_tof_ms(0), lambda: av.grade_offset(math.nan),
                     lambda: av.recommend_delay(math.inf)):
            with self.assertRaises(av.AvLipsyncDelayError):
                call()


class Breakdown(Base):
    def test_transport_values(self):
        self.assertEqual(av.TRANSPORT_MS, {'optical_toslink': 2, 'hdmi_earc': 4, 'usb_line_in': 3, 'airplay2': 90,
                                           'bluetooth_sbc': 180, 'bluetooth_aptx_ll': 40})
        for name, value in av.TRANSPORT_MS.items():
            report = av.analyze(tv_display_lag_ms=12, source_transport=name)
            self.assertEqual(report['audio_path']['source_transport_ms'], value)

    def test_transport_override(self):
        report = av.analyze(tv_display_lag_ms=12, source_transport='bluetooth_sbc', source_transport_ms=150.5)
        self.assertEqual(report['audio_path']['source_transport_ms'], 150.5)

    def test_transport_override_of_zero(self):
        report = av.analyze(tv_display_lag_ms=12, source_transport_ms=0)
        self.assertEqual(report['audio_path']['source_transport_ms'], 0.0)

    def test_video_total(self):
        report = av.analyze(tv_display_lag_ms=45, hdmi_switch_lag_ms=3.5)
        self.assertEqual(report['video_path']['total_video_ms'], 48.5)

    def test_audio_total_is_the_sum(self):
        for name in av.SAFE_PRESETS:
            path = av.analyze(name)['audio_path']
            total = path.pop('total_audio_ms')
            self.assertAlmostEqual(sum(path.values()), total, places=5)

    def test_offset_is_audio_minus_video(self):
        for name in av.SAFE_PRESETS:
            report = av.analyze(name)
            self.assertAlmostEqual(report['audio_minus_video_ms'], report['audio_path']['total_audio_ms']
                                   - report['video_path']['total_video_ms'], places=5)

    def test_defaults(self):
        inputs = av.analyze(tv_display_lag_ms=12)['inputs']
        self.assertEqual((inputs['hdmi_switch_lag_ms'], inputs['alsa_capture_buf_ms'], inputs['dac_output_buf_ms']),
                         (0.0, 4.0, 4.0))

    def test_buffers_count(self):
        low = av.analyze(tv_display_lag_ms=12, alsa_capture_buf_ms=0, dac_output_buf_ms=0)
        high = av.analyze(tv_display_lag_ms=12, alsa_capture_buf_ms=5, dac_output_buf_ms=7)
        self.assertAlmostEqual(high['audio_minus_video_ms'] - low['audio_minus_video_ms'], 12)

    def test_display_lag_is_required(self):
        with self.assertRaisesRegex(av.AvLipsyncDelayError, 'tv_display_lag_ms'):
            av.analyze()

    def test_largest_allowed_values_are_reported(self):
        report = av.analyze(tv_display_lag_ms=0, chunksize=av.MAX_VALUE, sample_rate_hz=1, fir_mode='linear_phase',
                            fir_taps=av.MAX_VALUE)
        self.assertEqual(report['grade'], 'OUT_OF_SYNC_AUDIO_LATE')

    def test_report_is_plain_json(self):
        for name in av.SAFE_PRESETS:
            report = av.analyze(name)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)


class Grades(Base):
    def test_minus_45_is_acceptable(self):
        self.assertEqual(av.grade_offset(-45.0), 'ACCEPTABLE')

    def test_below_minus_45_is_early(self):
        self.assertEqual(av.grade_offset(-45.001), 'OUT_OF_SYNC_AUDIO_EARLY')

    def test_minus_15_is_ideal(self):
        self.assertEqual(av.grade_offset(-15.0), 'IDEAL_TIGHT')

    def test_below_minus_15_is_acceptable(self):
        self.assertEqual(av.grade_offset(-15.001), 'ACCEPTABLE')

    def test_plus_25_is_ideal(self):
        self.assertEqual(av.grade_offset(25.0), 'IDEAL_TIGHT')

    def test_above_25_is_acceptable(self):
        self.assertEqual(av.grade_offset(25.001), 'ACCEPTABLE')

    def test_plus_125_is_acceptable(self):
        self.assertEqual(av.grade_offset(125.0), 'ACCEPTABLE')

    def test_above_125_is_late(self):
        self.assertEqual(av.grade_offset(125.001), 'OUT_OF_SYNC_AUDIO_LATE')

    def test_zero_is_ideal(self):
        self.assertEqual(av.grade_offset(0), 'IDEAL_TIGHT')

    def test_boundaries_through_analyze(self):
        for offset, grade in ((-45, 'ACCEPTABLE'), (-15, 'IDEAL_TIGHT'), (25, 'IDEAL_TIGHT'), (125, 'ACCEPTABLE'),
                              (-45.01, 'OUT_OF_SYNC_AUDIO_EARLY'), (125.01, 'OUT_OF_SYNC_AUDIO_LATE')):
            with self.subTest(offset=offset):
                report = at_offset(offset)
                self.assertEqual((report['audio_minus_video_ms'], report['grade']), (offset, grade))


class Remedy(Base):
    def test_in_sync_needs_nothing(self):
        report = at_offset(0)
        self.assertEqual((report['recommended_dsp_delay_ms'], report['remaining_tv_audio_delay_ms']), (0, 0))

    def test_small_lead_is_removed(self):
        report = at_offset(-12.5)
        self.assertEqual((report['recommended_dsp_delay_ms'], report['remaining_tv_audio_delay_ms'],
                          report['resulting_offset_ms']), (12.5, 0, 0))

    def test_lead_of_20_is_not_capped(self):
        report = at_offset(-20)
        self.assertEqual((report['recommended_dsp_delay_ms'], report['remaining_tv_audio_delay_ms']), (20, 0))
        self.assertNotIn('DSP_DELAY_CAPPED_AT_20MS', report['flags'])

    def test_larger_lead_goes_to_the_tv(self):
        report = at_offset(-52)
        self.assertEqual((report['recommended_dsp_delay_ms'], report['remaining_tv_audio_delay_ms'],
                          report['resulting_offset_ms'], report['resulting_grade']), (20, 32, -32, 'ACCEPTABLE'))
        self.assertIn('DSP_DELAY_CAPPED_AT_20MS', report['flags'])

    def test_delay_is_always_in_range_and_complete(self):
        for tenth in range(-2000, 2000, 7):
            offset = tenth / 10
            delay, rest = av.recommend_delay(offset)
            self.assertTrue(0 <= delay <= 20 and rest >= 0)
            self.assertAlmostEqual(delay + rest, max(0, -offset))

    def test_late_sound_gets_no_delay(self):
        for offset in (10, 25, 26, 200):
            self.assertEqual(at_offset(offset)['recommended_dsp_delay_ms'], 0)

    def test_no_reductions_up_to_25(self):
        values = {'fir_mode': 'linear_phase', 'fir_taps': 1921, 'source_transport': 'bluetooth_sbc'}
        self.assertEqual(at_offset(5, **values)['latency_reductions'], [])       # the FIR adds 20 ms
        self.assertEqual(at_offset(-60)['latency_reductions'], [])
        self.assertTrue(at_offset(6, **values)['latency_reductions'])

    def reductions(self, **values):
        report = av.analyze(**{'tv_display_lag_ms': 0, **values})
        return {(item['action'], item['to']): item['saves_ms'] for item in report['latency_reductions']}

    def test_fir_saving(self):
        found = self.reductions(fir_mode='linear_phase', fir_taps=4096)
        self.assertEqual(found['minimum_phase_fir', 'minimum_phase'], 42.65625)

    def test_no_fir_saving_without_latency(self):
        for mode, taps in (('none', 4096), ('minimum_phase', 4096), ('linear_phase', 0), ('linear_phase', 1)):
            self.assertNotIn(('minimum_phase_fir', 'minimum_phase'), self.reductions(fir_mode=mode, fir_taps=taps))

    def test_chunk_saving(self):
        self.assertEqual(self.reductions(chunksize=2048), {('reduce_chunksize', 512): 64.0})

    def test_chunk_512_goes_to_256(self):
        self.assertEqual(self.reductions(chunksize=512), {('reduce_chunksize', 256): 10.666667})

    def test_chunk_256_has_no_saving(self):
        self.assertEqual(self.reductions(chunksize=256, listener_distance_m=9.0), {})

    def test_transport_savings(self):
        for name in av.WIRELESS:
            found = self.reductions(source_transport=name)
            for wired in ('optical_toslink', 'hdmi_earc'):
                self.assertEqual(found['wired_transport', wired], av.TRANSPORT_MS[name] - av.TRANSPORT_MS[wired])

    def test_transport_saving_uses_the_override(self):
        found = self.reductions(source_transport='bluetooth_sbc', source_transport_ms=3.0)
        self.assertEqual(found['wired_transport', 'optical_toslink'], 1.0)
        self.assertNotIn(('wired_transport', 'hdmi_earc'), found)

    def test_saving_is_what_a_new_analysis_gives(self):
        before = av.analyze(CINEMA)
        change = {'minimum_phase_fir': 'fir_mode', 'reduce_chunksize': 'chunksize'}
        self.assertEqual(len(before['latency_reductions']), 2)
        for item in before['latency_reductions']:
            after = av.analyze(CINEMA, **{change[item['action']]: item['to']})
            self.assertAlmostEqual(before['audio_minus_video_ms'] - after['audio_minus_video_ms'], item['saves_ms'],
                                   places=5)

    def test_requested_delay_is_used(self):
        report = at_offset(-30, requested_dsp_delay_ms=8)
        self.assertEqual((report['recommended_dsp_delay_ms'], report['applied_dsp_delay_ms'],
                          report['resulting_offset_ms']), (20, 8, -22))
        self.assertTrue(any('22.00 ms' in note for note in report['notes']))

    def test_requested_delay_bounds(self):
        for delay in (0, 20.0):
            self.assertEqual(at_offset(0, requested_dsp_delay_ms=delay)['applied_dsp_delay_ms'], delay)

    def test_requested_delay_can_make_it_late(self):
        report = at_offset(120, requested_dsp_delay_ms=10)
        self.assertEqual((report['grade'], report['resulting_grade']), ('ACCEPTABLE', 'OUT_OF_SYNC_AUDIO_LATE'))


class Flags(Base):
    def test_presets(self):
        self.assertEqual({name: av.analyze(name)['flags'] for name in av.SAFE_PRESETS}, {
            OLED: ['AV_SYNC_IDEAL_TIGHT'],
            PROJECTOR: ['AV_SYNC_ACCEPTABLE', 'DSP_SYNC_DELAY_APPLIED', 'DSP_DELAY_CAPPED_AT_20MS'],
            CINEMA: ['AV_SYNC_ACCEPTABLE', 'LINEAR_PHASE_FIR_LATENCY_WARN'],
            BLUETOOTH: ['OUT_OF_SYNC_AUDIO_LATE', 'WIRELESS_TRANSPORT_LATENCY_WARN']})

    def test_early(self):
        self.assertEqual(at_offset(-80)['flags'], ['OUT_OF_SYNC_AUDIO_EARLY', 'DSP_SYNC_DELAY_APPLIED',
                                                   'DSP_DELAY_CAPPED_AT_20MS'])

    def test_fir_warning_from_20_ms(self):
        for taps, warned in ((1920, False), (1921, True), (1922, True)):
            flags = av.analyze(tv_display_lag_ms=12, fir_mode='linear_phase', fir_taps=taps)['flags']
            self.assertEqual('LINEAR_PHASE_FIR_LATENCY_WARN' in flags, warned)

    def test_wireless_warning(self):
        for name in av.TRANSPORT_MS:
            flags = av.analyze(tv_display_lag_ms=12, source_transport=name)['flags']
            self.assertEqual('WIRELESS_TRANSPORT_LATENCY_WARN' in flags, name in ('airplay2', 'bluetooth_sbc'))

    def test_exactly_one_grade_flag(self):
        for offset in (-100, -45, -20, 0, 25, 60, 126):
            flags = at_offset(offset)['flags']
            self.assertEqual(sum(flag.startswith(('AV_SYNC', 'OUT_OF_SYNC')) for flag in flags), 1)


class Refusals(Base):
    def test_error_is_a_value_error(self):
        self.assertTrue(issubclass(av.AvLipsyncDelayError, ValueError))

    def test_sample_rate(self):
        for value in (0, -48000, 48000.0, None):
            self.refused('sample_rate_hz', sample_rate_hz=value)

    def test_chunksize(self):
        for value in (0, -1, 512.0, None):
            self.refused('chunksize', chunksize=value)

    def test_distance(self):
        for value in (0, 0.0, -3, None):
            self.refused('listener_distance_m', listener_distance_m=value)

    def test_negative_latencies(self):
        for field in av.LATENCIES:
            self.refused(field, **{field: -0.001})

    def test_taps(self):
        for value in (-1, 1.5, None):
            self.refused('fir_taps', fir_taps=value)

    def test_requested_delay(self):
        for value in (-0.001, 20.001, 35):
            self.refused('requested_dsp_delay_ms', requested_dsp_delay_ms=value)

    def test_limiter(self):
        for value in (0, -0.05, 3, -12.1):
            self.refused('limiter_db', limiter_db=value)

    def test_limiter_bounds_are_allowed(self):
        for value in (-12, -0.1):
            self.assertEqual(av.analyze(tv_display_lag_ms=12, limiter_db=value)['inputs']['limiter_db'], value)

    def test_names(self):
        for value in ('wifi', '', None, 3, []):
            self.refused('source_transport', source_transport=value)
            self.refused('fir_mode', fir_mode=value)

    def test_bad_numbers_everywhere(self):
        for field, default in av.DEFAULTS.items():
            if field not in ('source_transport', 'fir_mode'):
                for value in BAD_NUMBERS:
                    with self.subTest(field=field, value=str(value)[:9]):
                        self.refused(field, **{field: value})

    def test_unknown_field_and_preset(self):
        self.refused('volume', volume=3)
        for name in ('nothing', '', []):
            with self.assertRaisesRegex(av.AvLipsyncDelayError, 'preset'):
                av.analyze(name)

    def test_unsafe_presets(self):
        self.assertEqual(av.UNSAFE_PRESETS, (NEGATIVE, OVER_CAP))
        for name in av.UNSAFE_PRESETS:
            for action in (av.analyze, av.emit_camilladsp_yaml):
                with self.assertRaisesRegex(av.AvLipsyncDelayError, 'requested_dsp_delay_ms'):
                    action(name)

    def test_presets_cannot_be_changed_by_a_caller(self):
        av.preset_values(OLED)['chunksize'] = 1
        av.analyze(OLED)['inputs']['chunksize'] = 1
        av.list_presets()[0]['values']['chunksize'] = 1
        self.assertEqual(av.PRESETS[OLED]['chunksize'], 256)


class Yaml(Base):
    def test_linter_passes_every_safe_preset(self):
        for name in av.SAFE_PRESETS:
            report = lint_dsp_config(parse_yaml(av.emit_camilladsp_yaml(name)))
            self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []), name)

    def test_delay_and_limiter(self):
        filters = parse_yaml(av.emit_camilladsp_yaml(PROJECTOR, limiter_db=-3))['filters']
        self.assertEqual(filters['lipsync_delay'],
                         {'type': 'Delay', 'parameters': {'delay': 20.0, 'unit': 'ms', 'subsample': False}})
        self.assertEqual(filters['output_limiter']['parameters']['clip_limit'], -3.0)

    def test_limiter_is_last_on_both_channels(self):
        self.assertEqual(parse_yaml(av.emit_camilladsp_yaml(OLED))['pipeline'], [
            {'type': 'Filter', 'channels': [0, 1], 'names': ['lipsync_delay', 'output_limiter']}])

    def test_rate_and_chunk(self):
        devices = parse_yaml(av.emit_camilladsp_yaml(OLED, sample_rate_hz=96000, chunksize=512))['devices']
        self.assertEqual((devices['samplerate'], devices['chunksize'], devices['volume_limit']), (96000, 512, 0.0))

    def test_requested_delay_is_emitted(self):
        text = av.emit_camilladsp_yaml(OLED, requested_dsp_delay_ms=7.25)
        self.assertIn('      delay: 7.25\n', text)

    def test_tiny_delay_has_no_exponent(self):
        self.assertIn('      delay: 0.00001\n', av.render_camilladsp_yaml(1e-5))

    def test_linter_sees_the_delay(self):
        report = lint_dsp_config(parse_yaml(av.render_camilladsp_yaml(12.5)))
        self.assertEqual([channel['delay_ms'] for channel in report['channels']], [12.5, 12.5])

    def test_render_refuses(self):
        for values in ((-0.1,), (20.1,), (math.nan,), (True,), (5, 0), (5, -12.5), (5, -1, 0), (5, -1, 48000, 0)):
            with self.assertRaises(av.AvLipsyncDelayError):
                av.render_camilladsp_yaml(*values)

    def test_rate_the_linter_does_not_know_is_refused(self):
        with self.assertRaisesRegex(av.AvLipsyncDelayError, 'linter'):
            av.render_camilladsp_yaml(5, sample_rate_hz=100)


class CommandLine(Base):
    def test_json(self):
        for name in av.SAFE_PRESETS:
            status, out, err = run('--preset', name, '--json')
            self.assertEqual((status, err), (0, ''))
            self.assertEqual(json.loads(out), av.analyze(name))

    def test_yaml(self):
        for name in av.SAFE_PRESETS:
            self.assertEqual(run('--preset', name, '--emit-yaml'), (0, av.emit_camilladsp_yaml(name), ''))

    def test_json_with_yaml(self):
        out = json.loads(run('--preset', OLED, '--json', '--emit-yaml')[1])
        self.assertEqual(out['camilladsp_yaml'], av.emit_camilladsp_yaml(OLED))

    def test_unsafe_presets_exit_2(self):
        for name in av.UNSAFE_PRESETS:
            for extra in ((), ('--emit-yaml',)):
                status, out, err = run('--preset', name, *extra)
                self.assertEqual((status, out), (2, ''))
                self.assertRegex(err, r'^error: requested_dsp_delay_ms: [^\n]+\n$')

    def test_unsafe_preset_as_json(self):
        status, out, err = run('--preset', NEGATIVE, '--json')
        self.assertEqual((status, json.loads(out)['ok']), (2, False))
        self.assertTrue(err)

    def test_refused_flags_exit_2(self):
        for flag, value in (('--sample-rate-hz', '0'), ('--chunksize', '0'), ('--listener-distance-m', '0'),
                            ('--tv-display-lag-ms', '-1'), ('--hdmi-switch-lag-ms', '-1'),
                            ('--source-transport-ms', '-1'), ('--alsa-capture-buf-ms', '-1'),
                            ('--dac-output-buf-ms', '-1'), ('--fir-taps', '-1'), ('--requested-dsp-delay-ms', '20.5'),
                            ('--limiter-db', '0'), ('--source-transport', 'wifi'), ('--fir-mode', 'x'),
                            ('--tv-display-lag-ms', 'nan'), ('--tv-display-lag-ms', 'inf'), ('--chunksize', '1.5')):
            status, out, err = run('--preset', OLED, f'{flag}={value}')
            self.assertEqual((status, out), (2, ''), flag)
            self.assertTrue(err.startswith('error: '))

    def test_wrong_arguments_exit_2(self):
        for args in ((), ('--nothing',), ('--preset',), ('--preset', 'nothing')):
            self.assertEqual(run(*args)[0], 2)

    def test_list(self):
        status, out, _ = run('--list-presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(av.PRESETS)))
        self.assertEqual(json.loads(run('--list-presets', '--json')[1]), av.list_presets())

    def test_flags_without_a_preset(self):
        out = json.loads(run('--tv-display-lag-ms', '45', '--fir-mode', 'linear_phase', '--fir-taps', '2048',
                             '--json')[1])
        self.assertEqual(out, av.analyze(tv_display_lag_ms=45, fir_mode='linear_phase', fir_taps=2048))

    def test_flag_replaces_the_preset(self):
        out = json.loads(run('--preset', OLED, '--chunksize', '512', '--json')[1])
        self.assertEqual(out['inputs']['chunksize'], 512)

    def test_as_a_process(self):
        for name, expected in ((OLED, 0), (OVER_CAP, 2)):
            done = subprocess.run([sys.executable, '-m', MODULE, '--preset', name], cwd=ROOT, capture_output=True,
                                  text=True, timeout=60)
            self.assertEqual(done.returncode, expected, done.stderr)


class Guide(Base):
    def test_examples_are_verbatim(self):
        text = PAGE.read_text(encoding='utf-8')
        examples = re.findall(r'^```console\n\$ ([^\n]+)\n(.*?)^```\n\nExit status: `(\d)`$', text, re.M | re.S)
        self.assertEqual(len(examples), text.count('```console'))
        self.assertGreaterEqual(len(examples), 5)
        for command, output, status in examples:
            with self.subTest(command=command):
                self.assertTrue(command.startswith(f'python3 -m {MODULE} '))
                code, out, err = run(*shlex.split(command)[3:])
                self.assertEqual((code, out + err), (int(status), output))


if __name__ == '__main__':
    unittest.main()
