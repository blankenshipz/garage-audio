#!/usr/bin/env python3
"""Tests of verify_source_chain.py. Standard library only.

  python3 -m unittest discover -s examples/source-switching -p 'test_*.py'
"""
import ast
import contextlib
import copy
import getpass
import importlib.util
import io
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'source-switching' / 'verify_source_chain.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import audio_device, capability_registry, latency_codec_advisor, smart_diagnostics  # noqa: E402
from garage_audio import source_routing  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load('verify_source_chain', SCRIPT)

SPOTIFY, MA, TV = 'spotify-connect-44k1-to-48k-asyncsinc', 'music-assistant-48k-native', 'airplay-tv-optical-switching'
BLUETOOTH, HUB = 'bluetooth-hot-dj-input-trim', 'usb-hub-small-buffer-xrun-risk'
KARAOKE, MISMATCH = 'tv-karaoke-high-latency', 'resample-disabled-rate-mismatch'
MUTED, WRONG_MAP, STALLED = 'visible-in-spotify-muted-sink', 'wrong-channel-map-no-sound', 'dsp-stalled-no-sound'
# Preset: (status, exit status, the check that decides, the codes that are not PASS)
EXPECTED = {
    SPOTIFY: ('PASS', 0, None, set()),
    MA: ('PASS', 0, None, set()),
    TV: ('WARN', 0, 'sample_rate', {'CAPTURE_RATE_CHANGES'}),
    BLUETOOTH: ('WARN', 0, 'loudness_limiter', {'HOT_SOURCE_LIMITING'}),
    HUB: ('WARN', 0, 'buffer_latency', {'CHUNK_SMALL', 'XRUN_MARGIN_LOW', 'PERIODS_FEW_ON_HUB'}),
    KARAOKE: ('FAIL', 1, 'buffer_latency', {'LATENCY_TOO_HIGH'}),
    MISMATCH: ('FAIL', 1, 'sample_rate', {'RATE_MISMATCH_NO_RESAMPLER'}),
    MUTED: ('FAIL', 1, 'output_routing', {'SINK_MUTED'}),
    WRONG_MAP: ('FAIL', 1, 'output_routing', {'WRONG_OUTPUT_CHANNELS'}),
    STALLED: ('FAIL', 1, 'output_routing', {'DSP_STALLED'})}
CHECK_NAMES = ['sample_rate', 'buffer_latency', 'loudness_limiter', 'output_routing']
ONE_ERROR = r'\Aerror: [^\n]+\n\Z'


def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = script.main([str(arg) for arg in args])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def run(*args, **options):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
                          **{'cwd': ROOT, **options})


def strict_json(text):
    def refuse(name):
        raise ValueError(f'{name} is not JSON')
    return json.loads(text, parse_constant=refuse)


def data(*args):
    code, out, err = call(*args, '--json')
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    result = strict_json(out)
    if result['exit_status'] != code or (code == 1) != (result['status'] == 'FAIL'):
        raise AssertionError(f'exit {code} does not fit the JSON')
    return result


def text(*args):
    """The text output with every run of white space as one space, so that the wrapping does not matter."""
    code, out, err = call(*args)
    if code not in (0, 1) or err:
        raise AssertionError(f'exit {code}: {err}')
    return ' '.join(out.split())


def codes(result, severity=None):
    return {item['code'] for item in result['findings']
            if (item['severity'] != 'PASS' if severity is None else item['severity'] == severity)}


def triage(result):
    return {item['cause']: item['state'] for item in result['checks']['output_routing']['triage']}


class Case(unittest.TestCase):
    maxDiff = None

    def refused(self, *args, says=''):
        for extra in ((), ('--json',)):
            code, out, err = call(*args, *extra)
            self.assertEqual((code, out), (2, ''), args)
            self.assertRegex(err, ONE_ERROR)
            self.assertIn(says, err)

    def severity(self, result, code):
        found = [item['severity'] for item in result['findings'] if item['code'] == code]
        self.assertTrue(found, f'{code} is not in {codes(result, "PASS") | codes(result)}')
        return found[0]


class PresetTest(Case):
    def check_preset(self, name):
        status, code, decides, expected = EXPECTED[name]
        result = data('--preset', name)
        self.assertEqual((result['preset'], result['status'], result['exit_status']), (name, status, code))
        self.assertEqual(codes(result), expected)
        for check, value in result['checks'].items():
            self.assertEqual(value['status'], status if check == decides else 'PASS', check)
        code_of_text, out, err = call('--preset', name)
        self.assertEqual((code_of_text, err), (code, ''))
        self.assertTrue(out.endswith(f'\nSTATUS: {status}\n'))

    def test_spotify(self):
        self.check_preset(SPOTIFY)

    def test_music_assistant(self):
        self.check_preset(MA)

    def test_airplay_tv(self):
        self.check_preset(TV)

    def test_bluetooth(self):
        self.check_preset(BLUETOOTH)

    def test_usb_hub(self):
        self.check_preset(HUB)

    def test_karaoke(self):
        self.check_preset(KARAOKE)

    def test_rate_mismatch(self):
        self.check_preset(MISMATCH)

    def test_muted(self):
        self.check_preset(MUTED)

    def test_wrong_map(self):
        self.check_preset(WRONG_MAP)

    def test_stalled(self):
        self.check_preset(STALLED)

    def test_the_table_is_complete(self):
        self.assertEqual(list(script.PRESETS), list(EXPECTED))
        self.assertEqual({status for status, *_ in EXPECTED.values()}, {'PASS', 'WARN', 'FAIL'})

    def test_every_preset_is_valid(self):
        for preset in script.PRESETS.values():
            script.validate(preset['inputs'])

    def test_every_source_name_is_canonical(self):
        self.assertEqual(set(script.SOURCES), set(source_routing.SPECIFIC_SOURCES))

    def test_default_preset(self):
        self.assertEqual(data(), data('--preset', SPOTIFY))

    def test_presets_as_processes(self):
        for name in (MA, HUB, MUTED):
            done = run('--preset', name)
            self.assertEqual((done.returncode, done.stderr), (EXPECTED[name][1], ''))

    def test_all(self):
        result = data('--all')
        self.assertEqual((result['status'], result['exit_status']), ('FAIL', 1))
        self.assertEqual([(item['preset'], item['status']) for item in result['verifications']],
                         [(name, value[0]) for name, value in EXPECTED.items()])

    def test_all_equals_the_single_results(self):
        for item in data('--all')['verifications']:
            self.assertEqual(item, data('--preset', item['preset']))

    def test_all_as_text(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        for name, value in EXPECTED.items():
            self.assertRegex(out, rf'(?m)^{value[0]} +{name} ')
        self.assertTrue(out.endswith('\nWORST STATUS: FAIL\n'))

    def test_list_presets(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name, value in EXPECTED.items():
            self.assertRegex(out, rf'(?m)^  {name} \[{value[0]}\]')
        self.assertIn('ILLUSTRATIVE', out)

    def test_list_presets_as_json(self):
        code, out, err = call('--list-presets', '--json')
        listing = strict_json(out)
        self.assertEqual((code, err, listing['schema_version'], listing['default']), (0, '', 1, SPOTIFY))
        self.assertEqual({item['preset']: (item['status'], item['exit_status']) for item in listing['presets']},
                         {name: value[:2] for name, value in EXPECTED.items()})


class SampleRateTest(Case):
    def test_mismatch_without_resampler_fails(self):
        for source, dac in ((44100, 48000), (48000, 44100), (96000, 48000), (44100, 88200)):
            result = data('--preset', MA, '--source-rate-hz', source, '--dac-rate-hz', dac)
            self.assertEqual(self.severity(result, 'RATE_MISMATCH_NO_RESAMPLER'), 'FAIL')

    def test_mismatch_fails_even_if_the_capture_rate_is_that_of_the_dac(self):
        result = data('--preset', MA, '--source-rate-hz', 44100, '--capture-rate-hz', 48000)
        self.assertEqual(codes(result), {'RATE_MISMATCH_NO_RESAMPLER'})

    def test_mismatch_is_fixed_by_a_resampler(self):
        self.assertEqual(data('--preset', MISMATCH, '--resampler', 'AsyncSinc/Balanced')['status'], 'PASS')

    def test_mismatch_is_fixed_by_the_dac_rate(self):
        self.assertEqual(data('--preset', MISMATCH, '--dac-rate-hz', 44100)['status'], 'PASS')

    def test_the_remedy_names_the_rate(self):
        found = [item for item in data('--preset', MISMATCH)['findings'] if item['severity'] == 'FAIL']
        self.assertIn('capture_samplerate 44100', found[0]['remedy'])

    def test_good_resamplers_for_44100_to_48000(self):
        for name in ('AsyncSinc', 'AsyncSinc/Balanced', 'AsyncSinc/Accurate'):
            self.assertEqual(data('--resampler', name)['status'], 'PASS', name)

    def test_fast_warns_for_non_integer(self):
        self.assertEqual(codes(data('--resampler', 'AsyncSinc/Fast')), {'RESAMPLER_WEAK'})
        self.assertEqual(codes(data('--resampler', 'AsyncSinc/Fast', '--source-rate-hz', 48000,
                                    '--dac-rate-hz', 44100)), {'RESAMPLER_WEAK'})

    def test_fast_is_fine_for_a_whole_ratio(self):
        self.assertEqual(data('--resampler', 'AsyncSinc/Fast', '--dac-rate-hz', 88200)['status'], 'PASS')

    def test_poly_warns_for_non_integer(self):
        self.assertEqual(codes(data('--resampler', 'AsyncPoly')), {'RESAMPLER_NO_ANTIALIASING'})

    def test_poly_warns_for_a_lower_rate(self):
        result = data('--resampler', 'AsyncPoly', '--source-rate-hz', 96000)
        self.assertEqual(codes(result), {'RESAMPLER_NO_ANTIALIASING'})

    def test_poly_is_fine_for_a_whole_multiple(self):
        self.assertEqual(data('--resampler', 'AsyncPoly', '--dac-rate-hz', 88200)['status'], 'PASS')

    def test_hires_down_to_48000(self):
        result = data('--source-rate-hz', 96000)
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(result['checks']['sample_rate']['chains'][0]['conversion'], 'integer_divisor')

    def test_needless_resampler_warns(self):
        self.assertEqual(codes(data('--preset', MA, '--resampler', 'AsyncSinc')), {'RESAMPLER_NEEDLESS'})

    def test_second_clock_without_rate_adjust_keeps_the_resampler(self):
        result = data('--source', 'optical', '--rate-adjust', 'no')
        self.assertIn('CLOCK_DRIFT', codes(result))
        self.assertNotIn('RESAMPLER_NEEDLESS', codes(result))
        self.assertIn('RESAMPLER_OK', codes(result, 'PASS'))

    def test_a_second_clock_needs_the_resampler(self):
        self.assertEqual(data('--preset', BLUETOOTH, '--input-trim-db', -6)['status'], 'PASS')
        self.assertIn('RESAMPLER_NEEDED_FOR_CLOCK', codes(data('--preset', BLUETOOTH, '--resampler', 'disabled')))

    def test_a_second_clock_without_rate_adjust_fails(self):
        result = data('--preset', BLUETOOTH, '--rate-adjust', 'no')
        self.assertEqual(self.severity(result, 'CLOCK_DRIFT'), 'FAIL')
        self.assertTrue(result['checks']['output_routing']['sound_expected'])

    def test_a_shared_clock_needs_no_rate_adjust(self):
        result = data('--source', 'line_in', '--clock', 'shared', '--rate-adjust', 'no', '--resampler', 'disabled')
        self.assertEqual(result['status'], 'PASS')

    def test_rate_adjust_with_one_clock_warns(self):
        self.assertEqual(codes(data('--rate-adjust')), {'RATE_ADJUST_NEEDLESS'})

    def test_capture_rate_follows_the_source(self):
        for rate in (44100, 48000, 96000):
            chain = data('--source-rate-hz', rate)['checks']['sample_rate']['chains'][0]
            self.assertEqual(chain['capture_rate_hz'], rate)

    def test_wrong_capture_rate_fails(self):
        self.assertEqual(codes(data('--capture-rate-hz', 48000)), {'CAPTURE_RATE_MISMATCH'})

    def test_other_sources_are_judged_too(self):
        result = data('--preset', MA, '--other-source', 'airplay:44100:-14')
        found = [item for item in result['findings'] if item['code'] == 'RATE_MISMATCH_NO_RESAMPLER']
        self.assertEqual([item['source'] for item in found], ['airplay'])
        self.assertTrue(result['checks']['output_routing']['sound_expected'])     # the source that plays is fine

    def test_drift_of_another_source_fails(self):
        self.assertIn('CLOCK_DRIFT', codes(data('--other-source', 'optical:48000:-14')))

    def test_changing_capture_rate_warns(self):
        self.assertIn('CAPTURE_RATE_CHANGES', codes(data('--other-source', 'music_assistant')))
        self.assertNotIn('CAPTURE_RATE_CHANGES', codes(data('--other-source', 'airplay')))

    def test_camilladsp_devices(self):
        devices = data('--target-level', 2048)['checks']['sample_rate']['camilladsp_devices']
        self.assertEqual(devices, {
            'samplerate': 48000, 'capture_samplerate': 44100, 'chunksize': 1024, 'enable_rate_adjust': False,
            'resampler': {'type': 'AsyncSinc', 'profile': 'Balanced'}, 'target_level': 2048})

    def test_camilladsp_devices_without_resampler(self):
        self.assertIsNone(data('--preset', MA)['checks']['sample_rate']['camilladsp_devices']['resampler'])

    def test_resampler_names(self):
        for given, name in (('asyncsinc/fast', 'AsyncSinc/Fast'), ('ASYNCPOLY', 'AsyncPoly'), ('none', 'disabled'),
                            ('off', 'disabled'), ('disabled', 'disabled')):
            self.assertEqual(data('--resampler', given)['inputs']['resampler'], name)

    def test_unknown_resamplers(self):
        for name in ('sox', 'AsyncSinc/Best', 'Synchronous', '', 'AsyncSinc/'):
            self.refused('--resampler', name, says='unknown resampler')

    def test_invalid_rates(self):
        for name in ('--source-rate-hz', '--capture-rate-hz', '--dac-rate-hz'):
            for value in ('0', '-48000', '7999', '384001', 'nan', 'inf', '-inf', '44.1k', '48000.5', ''):
                self.refused(f'{name}={value}', says=name)

    def test_bounds_of_the_rates(self):
        for rate in (8000, 384000):
            self.assertEqual(data('--preset', MA, '--source-rate-hz', rate, '--dac-rate-hz', rate)
                             ['checks']['sample_rate']['status'], 'PASS')


class LatencyTest(Case):
    def figures(self, *args):
        return data(*args)['checks']['buffer_latency']

    def test_stages_of_the_default(self):
        self.assertEqual(self.figures()['stages'], {
            'capture_buffer_ms': 46.439909, 'camilladsp_ms': 42.666667, 'resampler_ms': 2.176871,
            'target_level_extra_ms': 0.0, 'playback_buffer_ms': 64.0})

    def test_total_is_the_sum(self):
        for name in EXPECTED:
            figures = self.figures('--preset', name)
            self.assertAlmostEqual(figures['total_ms'], sum(figures['stages'].values()), 5)

    def test_round_numbers(self):
        figures = self.figures('--preset', MA, '--chunksize', 480, '--period-size', 480, '--playback-periods', 4)
        self.assertEqual(list(figures['stages'].values()), [20.0, 20.0, 0.0, 0.0, 40.0])
        self.assertEqual((figures['total_ms'], figures['xrun_margin_ms']), (80.0, 30.0))

    def test_the_formulas_are_those_of_the_advisor(self):
        report = latency_codec_advisor.budget_chain_latency({
            'transport': 'wired_pcm', 'sample_rate_hz': 48000, 'alsa_period_frames': 1024, 'alsa_periods': 3,
            'dsp_chunksize': 1024})
        stages = self.figures()['stages']
        self.assertEqual((stages['playback_buffer_ms'], stages['camilladsp_ms']),
                         (report['stages']['alsa_buffer'], report['stages']['camilladsp']))

    def test_higher_rate_is_quicker(self):
        slow = self.figures('--preset', MA)['total_ms']
        fast = self.figures('--preset', MA, '--source-rate-hz', 96000, '--dac-rate-hz', 96000)['total_ms']
        self.assertAlmostEqual(slow, 2 * fast, 4)

    def test_better_resampler_takes_longer(self):
        delays = [self.figures('--resampler', f'AsyncSinc/{name}')['stages']['resampler_ms']
                  for name in ('Fast', 'Balanced', 'Accurate')]
        self.assertEqual(delays, sorted(set(delays)))

    def test_target_level_within_the_buffer_adds_nothing(self):
        self.assertEqual(self.figures('--target-level', 3072), self.figures())

    def test_target_level_above_the_buffer(self):
        result = data('--target-level', 3552)
        self.assertEqual(result['checks']['buffer_latency']['stages']['target_level_extra_ms'], 10.0)
        self.assertEqual(codes(result), {'TARGET_LEVEL_TOO_HIGH'})

    def test_chunksize_256_warns_and_257_does_not(self):
        self.assertEqual(codes(data('--preset', MA, '--chunksize', 256)), {'CHUNK_SMALL'})
        self.assertEqual(codes(data('--preset', MA, '--chunksize', 257)), set())

    def test_tiny_chunks_fail_on_a_hub_only(self):
        self.assertEqual(codes(data('--preset', MA, '--chunksize', 64)), {'CHUNK_SMALL'})
        self.assertEqual(codes(data('--preset', MA, '--chunksize', 64, '--usb-hub')), {'CHUNK_TINY_ON_HUB'})
        self.assertEqual(codes(data('--preset', MA, '--chunksize', 65, '--usb-hub')), {'CHUNK_SMALL'})

    def test_large_buffers_are_fine_on_a_hub(self):
        self.assertEqual(data('--usb-hub')['status'], 'PASS')

    def test_two_periods_warn_on_a_hub_only(self):
        self.assertEqual(codes(data('--playback-periods', 2)), set())
        self.assertEqual(codes(data('--playback-periods', 2, '--usb-hub')), {'PERIODS_FEW_ON_HUB'})

    def test_one_period_fails(self):
        for name in ('capture', 'playback'):
            result = data(f'--{name}-periods', 1, '--period-size', 4096)
            self.assertEqual(self.severity(result, 'PERIODS_TOO_FEW'), 'FAIL')

    def test_a_buffer_of_one_chunk_fails(self):
        result = data('--period-size', 512, '--playback-periods', 2, '--capture-periods', 4)
        self.assertEqual(codes(result), {'PLAYBACK_BUFFER_TOO_SMALL'})
        self.assertEqual(result['checks']['buffer_latency']['xrun_margin_ms'], 0)

    def test_margin_bound(self):
        # 2 * 1024 frames less the chunk: 240 frames are 5 ms and 480 frames are 10 ms at 48000 Hz.
        common = ('--preset', MA, '--period-size', 512, '--playback-periods', 4, '--capture-periods', 4)
        self.assertEqual(codes(data(*common, '--chunksize', 1808)), set())
        self.assertEqual(codes(data(*common, '--chunksize', 1809)), {'XRUN_MARGIN_LOW'})
        self.assertEqual(codes(data(*common, '--chunksize', 1568, '--usb-hub')), set())
        self.assertEqual(codes(data(*common, '--chunksize', 1569, '--usb-hub')), {'XRUN_MARGIN_LOW'})

    def test_small_capture_buffer_warns(self):
        result = data('--period-size', 500, '--playback-periods', 5)
        self.assertEqual(codes(result), {'CAPTURE_BUFFER_SMALL'})

    def tv(self, total_ms, use_case='tv'):
        """A wired source at 48000 Hz with exactly this pipeline delay."""
        # Two chunks of 480 frames are 20 ms. The 40 periods, 20 for each buffer, take the rest at 48 frames per ms.
        return data('--preset', MA, '--use-case', use_case, '--chunksize', 480, '--capture-periods', 20,
                    '--playback-periods', 20, '--period-size', (total_ms - 20) * 48 // 40)

    def test_tv_bound_of_150_ms(self):
        result = self.tv(150)
        self.assertEqual((result['checks']['buffer_latency']['total_ms'], codes(result)), (150.0, set()))
        self.assertEqual(codes(self.tv(155)), {'LATENCY_HIGH'})

    def test_tv_bound_of_185_ms(self):
        self.assertEqual(codes(self.tv(185)), {'LATENCY_HIGH'})
        self.assertEqual(codes(self.tv(190)), {'LATENCY_TOO_HIGH'})

    def test_karaoke_bounds(self):
        self.assertEqual(codes(self.tv(50, 'karaoke')), set())
        self.assertEqual(codes(self.tv(55, 'karaoke')), {'LATENCY_HIGH'})
        self.assertEqual(codes(self.tv(150, 'karaoke')), {'LATENCY_HIGH'})
        self.assertEqual(codes(self.tv(155, 'karaoke')), {'LATENCY_TOO_HIGH'})

    def test_music_does_not_need_lip_sync(self):
        self.assertEqual(codes(self.tv(500, 'music')), set())
        self.assertEqual(codes(self.tv(505, 'music')), {'LATENCY_HIGH'})

    def test_karaoke_preset_with_small_buffers(self):
        result = data('--preset', KARAOKE, '--chunksize', 512, '--period-size', 256, '--playback-periods', 4)
        self.assertNotEqual(result['status'], 'FAIL')

    def test_wireless_transport_warns_for_tv_and_is_not_counted(self):
        result = data('--preset', BLUETOOTH, '--input-trim-db', -6, '--use-case', 'tv', '--chunksize', 512,
                      '--period-size', 512)
        figures = result['checks']['buffer_latency']
        self.assertEqual(codes(result), {'TRANSPORT_DELAY'})
        self.assertEqual(figures['transport_nominal_ms'], latency_codec_advisor.TRANSPORT_LATENCY_MS['bt_sbc'])
        self.assertLess(figures['total_ms'], 150)

    def test_wireless_transport_does_not_matter_for_music(self):
        self.assertNotIn('TRANSPORT_DELAY', codes(data()))

    def test_invalid_buffers(self):
        for name in ('--chunksize', '--period-size', '--capture-periods', '--playback-periods', '--target-level'):
            for value in ('0', '-1', '1.5', 'nan', 'inf', '9999999', '99999999999'):
                self.refused(f'{name}={value}', says=name)

    def test_unknown_use_case(self):
        self.refused('--use-case', 'cinema', says='--use-case')


class LoudnessTest(Case):
    def level(self, *args):
        return data(*args)['checks']['loudness_limiter']['levels'][0]

    def test_hot_source_gets_a_cut(self):
        level = self.level('--preset', BLUETOOTH)
        self.assertEqual((level['recommended_trim_db'], level['after_recommended_trim_lufs'], level['limiter_room_db']),
                         (-6.0, -14.0, 7.0))

    def test_the_recommended_trim_solves_it(self):
        for lufs in (-13, -10.37, -8, -3, -0.5, 0):
            for limiter in (-0.1, -1, -6):
                args = ('--source-lufs', lufs, '--limiter-dbfs', limiter)
                trim = data(*args)['recommended_trims_db']['spotify']
                self.assertEqual(data(*args, '--input-trim-db', trim)['checks']['loudness_limiter']['status'], 'PASS')

    def test_no_recommendation_ever_boosts(self):
        for lufs in range(-70, 1, 5):
            for reference in range(-70, 1, 10):
                for limiter in (-12.0, -1.0, -0.1):
                    trim = script.recommended_trim(float(lufs), float(reference), limiter)
                    self.assertTrue(-24 <= trim <= 0, (lufs, reference, limiter, trim))

    def test_the_trim_is_rounded_down(self):
        self.assertEqual(script.recommended_trim(-10.04, -14.0, -1.0), -4.0)
        self.assertEqual(script.recommended_trim(-9.96, -14.0, -1.0), -4.1)

    def test_no_negative_zero(self):
        self.assertNotIn('-0.0', call('--input-trim-db=-0', '--json')[1])
        self.assertNotIn('-0.0', call('--input-trim-db=-0')[1])

    def test_a_quiet_source_is_not_boosted(self):
        result = data('--source-lufs', -23)
        self.assertEqual((result['status'], result['recommended_trims_db']), ('PASS', {'spotify': 0.0}))
        self.assertIn('is not boosted', text('--source-lufs', -23))

    def test_tolerance_of_1_db(self):
        self.assertEqual(codes(data('--source-lufs', -13)), set())
        self.assertEqual(codes(data('--source-lufs', -12.9)), {'HOT_SOURCE'})

    def test_slammed_into_the_limiter(self):
        self.assertEqual(codes(data('--source-lufs', -10)), {'HOT_SOURCE_LIMITING'})

    def test_a_low_limiter_needs_more_cut(self):
        result = data('--limiter-dbfs', -12)
        self.assertEqual(codes(result), {'HOT_SOURCE_LIMITING'})
        self.assertEqual(result['recommended_trims_db'], {'spotify': -8.0})

    def test_a_cut_beyond_the_range(self):
        result = data('--source-lufs', 0, '--reference-lufs', -40)
        self.assertEqual(codes(result), {'TRIM_RANGE_EXCEEDED'})
        self.assertEqual(result['recommended_trims_db'], {'spotify': -24.0})

    def test_jump_between_sources(self):
        result = data('--preset', TV, '--other-source', 'airplay:44100:-16:0', '--reference-lufs', -16)
        self.assertIn('SOURCE_LEVEL_JUMP', codes(result))
        self.assertEqual(result['checks']['loudness_limiter']['spread_db'], 7.0)

    def test_the_remedy_of_a_jump_works(self):
        args = ('--preset', TV, '--reference-lufs', -23, '--other-source', 'airplay:44100:-16')
        trim = data(*args)['recommended_trims_db']['airplay']
        self.assertEqual(data(*args[:-1], f'airplay:44100:-16:{trim}')['checks']['loudness_limiter']['spread_db'], 0)

    def test_spread_of_3_db_is_fine(self):
        self.assertNotIn('SOURCE_LEVEL_JUMP', codes(data('--other-source', 'airplay:44100:-17')))
        self.assertIn('SOURCE_LEVEL_JUMP', codes(data('--other-source', 'airplay:44100:-17.1')))

    def test_every_source_has_a_trim(self):
        self.assertEqual(data('--preset', TV)['recommended_trims_db'], {'optical': 0.0, 'airplay': -7.0})

    def test_positive_trim_is_refused(self):
        for value in ('0.001', '0.1', '3', '+6', '24', '1e999'):
            self.refused('--input-trim-db', value, says='can only cut')

    def test_positive_trim_of_another_source_is_refused(self):
        self.refused('--other-source', 'airplay:44100:-16:3', says='can only cut')

    def test_bounds_of_the_trim(self):
        self.assertEqual(script.TRIM_DB, source_routing.TRIM_DB)
        for value in (-24, 0):
            data('--input-trim-db', value)
        self.refused('--input-trim-db=-24.1', says='--input-trim-db')

    def test_limiter_bounds_are_allowed(self):
        self.assertEqual(script.LIMITER_DB, audio_device.LIMITER_DB)
        self.assertEqual(script.LIMITER_DB, (-12.0, -0.1))
        for value in (-12, -12.0, -6, -0.1):
            self.assertEqual(data('--limiter-dbfs', value)['inputs']['limiter_dbfs'], value)

    def test_limiter_outside_the_bounds(self):
        for value in ('-12.01', '-13', '-0.09', '-0.05', '0', '1', 'nan', 'inf', '-inf'):
            self.refused(f'--limiter-dbfs={value}', says='--limiter-dbfs')

    def test_play_cap_of_240_min(self):
        self.assertEqual(capability_registry.PLAY_CAP_SECONDS, 240 * 60)
        for value in (1, 239, 240):
            self.assertEqual(data('--play-cap-min', value)['status'], 'PASS')

    def test_play_cap_above_240_min(self):
        for value in ('241', '1440', '0', '-1', '239.5', 'nan'):
            self.refused(f'--play-cap-min={value}', says='--play-cap-min')

    def test_invalid_loudness(self):
        for name in ('--source-lufs', '--reference-lufs'):
            for value in ('0.1', '-70.1', 'nan', 'inf', '-inf', 'loud', '1e999', '-1e999'):
                self.refused(f'{name}={value}', says=name)


class RoutingTest(Case):
    def no_sound(self, *args, cause, code):
        result = data('--preset', MA, *args)
        self.assertEqual(self.severity(result, code), 'FAIL')
        self.assertFalse(result['checks']['output_routing']['sound_expected'])
        self.assertEqual([name for name, state in triage(result).items() if state == 'problem'], [cause])

    def test_muted(self):
        self.no_sound('--muted', cause='sink_muted', code='SINK_MUTED')

    def test_dsp_stopped(self):
        self.no_sound('--dsp-state', 'stopped', cause='dsp_not_running', code='DSP_STOPPED')

    def test_dsp_stalled(self):
        self.no_sound('--dsp-state', 'stalled', cause='dsp_not_running', code='DSP_STALLED')

    def test_dsp_not_running(self):
        self.no_sound('--dsp-running', 'no', cause='dsp_not_running', code='DSP_STOPPED')

    def test_receiver_elsewhere(self):
        for sink in ('other', 'none'):
            self.no_sound('--sink', sink, cause='receiver_not_connected', code='RECEIVER_NOT_CONNECTED')

    def test_silent_source(self):
        self.assertEqual(smart_diagnostics.SILENT_DBFS, -80)
        for level in (-80, -120, -200):
            self.no_sound('--signal-dbfs', level, cause='source_silent', code='SOURCE_SILENT')

    def test_a_faint_source_is_not_silent(self):
        self.assertEqual(data('--signal-dbfs', -79.9)['status'], 'PASS')

    def test_wrong_rate(self):
        self.no_sound('--source-rate-hz', 44100, cause='sample_rate_mismatch', code='RATE_MISMATCH_NO_RESAMPLER')
        self.no_sound('--capture-rate-hz', 44100, '--resampler', 'AsyncSinc', cause='sample_rate_mismatch',
                      code='CAPTURE_RATE_MISMATCH')

    def test_empty_map(self):
        self.no_sound('--channel-map', 'none', cause='wrong_channel_map', code='CHANNEL_MAP_EMPTY')

    def test_wrong_outputs(self):
        self.no_sound('--channel-map', '1:5,2:6', cause='wrong_channel_map', code='WRONG_OUTPUT_CHANNELS')

    def test_map_to_a_missing_output(self):
        self.no_sound('--playback-channels', 1, cause='wrong_channel_map', code='CHANNEL_MAP_OUT_OF_RANGE')

    def test_map_from_a_missing_input(self):
        self.no_sound('--channel-map', '1:1,3:2', cause='wrong_channel_map', code='CHANNEL_MAP_OUT_OF_RANGE')

    def test_the_wrong_map_can_be_corrected(self):
        self.assertEqual(data('--preset', WRONG_MAP, '--channel-map', '1:3,2:4')['status'], 'PASS')
        self.assertEqual(data('--preset', WRONG_MAP, '--speaker-outputs', '1,2')['status'], 'PASS')

    def test_the_other_faults_can_be_corrected(self):
        self.assertEqual(data('--preset', MUTED, '--muted', 'no')['status'], 'PASS')
        self.assertEqual(data('--preset', STALLED, '--dsp-running')['status'], 'PASS')

    def test_silent_loudspeaker_warns(self):
        self.assertEqual(codes(data('--speaker-outputs', '1,2,3')), {'SPEAKER_OUTPUT_SILENT'})

    def test_missing_input_warns(self):
        self.assertEqual(codes(data('--channel-map', '1:1,1:2')), {'INPUT_NOT_HEARD'})

    def test_summed_inputs_warn(self):
        result = data('--channel-map', '1:1,2:1', '--speaker-outputs', '1')
        self.assertEqual(codes(result), {'INPUTS_SUMMED'})

    def test_camilladsp_mapping_counts_from_0(self):
        result = data('--channel-map', '2:4,1:3,1:4', '--speaker-outputs', '3,4')
        self.assertEqual(result['checks']['output_routing']['camilladsp_mapping'],
                         [{'dest': 2, 'sources': [0]}, {'dest': 3, 'sources': [1, 0]}])

    def test_several_faults_are_all_named(self):
        result = data('--muted', '--dsp-running', 'no', '--sink', 'none', '--signal-dbfs', -100, '--channel-map',
                      'none', '--resampler', 'disabled')
        self.assertEqual(set(triage(result).values()), {'problem'})

    def test_a_missing_level_is_not_checked(self):
        self.assertEqual(triage(data('--source', 'airplay'))['source_silent'], 'not_checked')

    def test_the_triage_uses_known_root_causes(self):
        for item in data('--preset', MUTED)['checks']['output_routing']['triage']:
            self.assertEqual(item['related_summary'], smart_diagnostics.ROOT_CAUSES[item['related_root_cause']])

    def test_the_triage_is_in_the_text(self):
        out = text('--preset', MUTED)
        self.assertIn('I see Garage Speakers, but hear no sound', out)
        self.assertIn('6. [PROBLEM] Is the ALSA mixer control', out)
        self.assertEqual(out.count('[PROBLEM]'), 1)

    def test_every_failure_has_a_remedy(self):
        for item in data('--all')['verifications']:
            for finding in item['findings']:
                if finding['severity'] != 'PASS':
                    self.assertTrue(finding['remedy'], finding)

    def test_invalid_maps(self):
        for value in ('', '1', '1:2:3', '0:1', '1:0', 'a:b', '1:1,', '-1:2', '1:65', '1:1,1:1', '1.5:2'):
            self.refused(f'--channel-map={value}', says='--channel-map')

    def test_invalid_speaker_outputs(self):
        for value in ('', '0', '65', '1,1', 'left', '1,'):
            self.refused(f'--speaker-outputs={value}', says='--speaker-outputs')

    def test_invalid_channel_counts(self):
        for name in ('--capture-channels', '--playback-channels', '--output-channels'):
            for value in ('0', '-2', '65', 'nan'):
                self.refused(f'{name}={value}', says='channels')

    def test_output_channels_is_the_same_option(self):
        self.assertEqual(data('--output-channels', 4), data('--playback-channels', 4))

    def test_invalid_signal(self):
        for value in ('0.1', '-200.1', 'nan', '-inf'):
            self.refused(f'--signal-dbfs={value}', says='--signal-dbfs')

    def test_unknown_sink_and_state(self):
        self.refused('--sink', 'hdmi', says='--sink')
        self.refused('--dsp-state', 'sleeping', says='--dsp-state')


class OverrideTest(Case):
    def test_an_option_replaces_one_value(self):
        result = data('--preset', MA, '--chunksize', 2048)
        self.assertEqual(result['overrides'], {'chunksize': 2048})
        self.assertEqual(result['inputs'], {**script.PRESETS[MA]['inputs'], 'chunksize': 2048})

    def test_every_option_reaches_the_inputs(self):
        given = {'source_rate_hz': 88200, 'capture_rate_hz': 88200, 'dac_rate_hz': 96000, 'chunksize': 2048,
                 'period_size': 777, 'capture_periods': 5, 'playback_periods': 6, 'target_level': 3000,
                 'source_lufs': -11.5, 'reference_lufs': -15.5, 'input_trim_db': -2.5, 'limiter_dbfs': -3.0,
                 'play_cap_min': 60, 'capture_channels': 4, 'playback_channels': 6, 'signal_dbfs': -9.0,
                 'use_case': 'tv', 'clock': 'shared', 'dsp_state': 'stalled', 'sink': 'other', 'source': 'line_in',
                 'resampler': 'AsyncPoly'}
        args = [f'{script.option(name)}={value}' for name, value in given.items()]
        args += ['--usb-hub', '--muted', '--rate-adjust=yes', '--channel-map=1:5,2:6', '--speaker-outputs=5,6',
                 '--other-source=airplay:48000:-15:-1']
        inputs = data(*args)['inputs']
        self.assertEqual(inputs, {
            **given, 'usb_hub': True, 'muted': True, 'rate_adjust': True, 'channel_map': [[1, 5], [2, 6]],
            'speaker_outputs': [5, 6],
            'other_sources': [{'source': 'airplay', 'rate_hz': 48000, 'lufs': -15.0, 'trim_db': -1.0}]})
        self.assertEqual(set(inputs), set(script.FIELDS))

    def test_source_brings_its_typical_values(self):
        result = data('--source', 'optical')
        self.assertEqual([result['inputs'][name] for name in ('source_rate_hz', 'source_lufs', 'rate_adjust')],
                         [48000, -23.0, True])
        self.assertIn('--source optical also sets', result['notes']['changes'][0])

    def test_given_values_win_over_the_typical_ones(self):
        inputs = data('--source', 'optical', '--source-rate-hz', 96000, '--source-lufs', -20)['inputs']
        self.assertEqual((inputs['source_rate_hz'], inputs['source_lufs']), (96000, -20.0))

    def test_the_same_source_changes_nothing(self):
        result = data('--source', 'spotify')
        self.assertEqual(result['inputs'], data()['inputs'])
        self.assertEqual(result['notes']['changes'], [])

    def test_source_is_taken_out_of_the_others(self):
        result = data('--preset', TV, '--source', 'airplay')
        self.assertEqual(result['inputs']['other_sources'], [])
        self.assertEqual(len(result['notes']['changes']), 2)

    def test_the_text_names_the_changes(self):
        out = text('--source', 'optical')
        self.assertIn('Overrides: --source optical', out)
        self.assertIn('Note: --source optical also sets --source-rate-hz 48000', out)

    def test_other_source_defaults(self):
        self.assertEqual(data('--other-source', 'airplay')['inputs']['other_sources'],
                         [{'source': 'airplay', 'rate_hz': 44100, 'lufs': -16.0, 'trim_db': 0.0}])

    def test_other_source_can_be_repeated_and_replaces(self):
        inputs = data('--preset', TV, '--other-source', 'spotify', '--other-source', 'line_in')['inputs']
        self.assertEqual([item['source'] for item in inputs['other_sources']], ['spotify', 'line_in'])

    def test_other_source_none(self):
        self.assertEqual(data('--preset', TV, '--other-source', 'none')['status'], 'PASS')

    def test_presets_are_not_changed(self):
        before = copy.deepcopy(script.PRESETS)
        data('--preset', TV, '--source', 'airplay', '--channel-map', '1:1')
        data('--all')
        self.assertEqual(script.PRESETS, before)


class InvalidInputTest(Case):
    def test_unknown_preset(self):
        for name in ('x', '', 'SPOTIFY', SPOTIFY[:-1]):
            self.refused('--preset', name, says='--preset')

    def test_unknown_source(self):
        for name in ('any', 'tidal', 'Spotify', ''):
            self.refused('--source', name, says='--source')

    def test_invalid_other_sources(self):
        for value in ('tidal', '', 'airplay:0', 'airplay:nan', 'airplay:44100:5', 'airplay:44100:inf',
                      'airplay:44100:-16:-25', 'airplay:44100:-16:0:0', 'airplay:'):
            self.refused(f'--other-source={value}', says='--other-source')

    def test_a_source_twice(self):
        self.refused('--other-source', 'spotify', says='spotify is there twice')
        self.refused('--other-source', 'airplay', '--other-source', 'airplay', says='airplay is there twice')

    def test_other_source_none_with_a_source(self):
        self.refused('--other-source', 'none', '--other-source', 'airplay', says='none cannot be combined')

    def test_unknown_option(self):
        self.refused('--boost', '3', says='--boost')

    def test_no_abbreviations(self):
        self.refused('--chunk', '512', says='--chunk')

    def test_positional_argument(self):
        self.refused('extra', says='extra')

    def test_missing_value(self):
        self.refused('--chunksize', says='--chunksize')

    def test_all_with_values(self):
        for args in (('--chunksize', '512'), ('--muted',), ('--dsp-running', 'yes'), ('--other-source', 'none')):
            self.refused('--all', *args, says='--all: cannot be combined')
            self.refused('--list-presets', *args, says='--list-presets: cannot be combined')

    def test_modes_exclude_each_other(self):
        self.refused('--all', '--preset', SPOTIFY, says='not allowed with')
        self.refused('--all', '--list-presets', says='not allowed with')

    def test_dsp_running_with_dsp_state(self):
        self.refused('--dsp-running', 'no', '--dsp-state', 'running', says='--dsp-running')

    def test_yes_or_no(self):
        for name in ('--muted', '--usb-hub', '--rate-adjust', '--dsp-running'):
            self.refused(name, 'maybe', says='is not yes or no')

    def test_json_with_format_text(self):
        for args in ((), ('--all',), ('--list-presets',)):
            code, out, err = call(*args, '--json', '--format', 'text')
            self.assertEqual((code, out, err), (2, '', 'error: --json: cannot be combined with --format text\n'))

    def test_unknown_format(self):
        self.refused('--format', 'yaml', says='--format')

    def test_control_characters_stay_on_one_line(self):
        self.refused('--preset', 'a\nb\x1b[31m\rc')
        self.assertNotIn('\x1b', call('--preset', '\x1b[31m')[2])

    def test_the_process_exits_with_2(self):
        for args in (('--limiter-dbfs', '0'), ('--preset', 'x'), ('--play-cap-min', '241', '--json')):
            done = run(*args)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertRegex(done.stderr, ONE_ERROR)

    def test_validate_refuses_other_types(self):
        base = script.PRESETS[SPOTIFY]['inputs']
        for field, value in (
                ('chunksize', True), ('chunksize', 512.0), ('chunksize', None), ('source_lufs', float('nan')),
                ('source_lufs', '-14'), ('limiter_dbfs', float('-inf')), ('muted', 1), ('muted', None),
                ('source', ['spotify']), ('resampler', None), ('channel_map', [[1]]), ('channel_map', None),
                ('channel_map', [[True, 1]]), ('speaker_outputs', []), ('speaker_outputs', (1, 2)),
                ('other_sources', None), ('other_sources', ['airplay']), ('other_sources', [{'source': 'airplay'}])):
            with self.assertRaises(script.SourceChainError, msg=(field, value)) as caught:
                script.validate({**base, field: value})
            self.assertEqual(caught.exception.field, field)

    def test_validate_refuses_other_fields(self):
        base = script.PRESETS[SPOTIFY]['inputs']
        for inputs in ({**base, 'boost_db': 3}, {'source': 'spotify'}, {}, None, []):
            with self.assertRaises(script.SourceChainError):
                script.validate(inputs)


class OutputTest(Case):
    KEYS = ['schema_version', 'kind', 'read_only', 'applied', 'preset', 'description', 'status', 'exit_status',
            'overrides', 'inputs', 'checks', 'findings', 'recommended_trims_db', 'notes']

    def test_keys(self):
        for name in EXPECTED:
            result = data('--preset', name)
            self.assertEqual(list(result), self.KEYS)
            self.assertEqual(list(result['checks']), CHECK_NAMES)
            self.assertEqual(list(result['inputs']), list(script.BASE))

    def test_header(self):
        result = data()
        self.assertEqual((result['schema_version'], result['kind'], result['read_only'], result['applied']),
                         (1, 'source_chain_verification', True, False))

    def test_findings(self):
        for item in data('--all')['verifications']:
            for finding in item['findings']:
                self.assertEqual(list(finding), ['check', 'severity', 'code', 'source', 'message', 'remedy'])
                self.assertIn(finding['check'], CHECK_NAMES)
                self.assertIn(finding['severity'], script.SEVERITIES)
                self.assertRegex(finding['code'], r'\A[A-Z][A-Z_]+\Z')

    def test_the_worst_finding_decides(self):
        for item in data('--all')['verifications']:
            for name, check in item['checks'].items():
                self.assertEqual(check['status'], script.worst(
                    finding['severity'] for finding in item['findings'] if finding['check'] == name))
            self.assertEqual(item['status'], script.worst(check['status'] for check in item['checks'].values()))

    def test_worst(self):
        self.assertEqual([script.worst(items) for items in ([], ['PASS', 'WARN'], ['FAIL', 'WARN', 'PASS'])],
                         ['PASS', 'WARN', 'FAIL'])

    def test_fail_beats_warn(self):
        result = data('--preset', BLUETOOTH, '--muted')
        self.assertEqual((result['status'], codes(result, 'WARN')), ('FAIL', {'HOT_SOURCE_LIMITING'}))

    def test_format_json_is_json(self):
        self.assertEqual(call('--format', 'json'), call('--json'))
        self.assertEqual(call('--format', 'json', '--json'), call('--json'))

    def test_format_text_is_the_default(self):
        self.assertEqual(call('--format', 'text'), call())

    def test_output_is_stable(self):
        self.assertEqual(run('--json').stdout, call('--json')[1])

    def test_text_has_the_four_sections(self):
        for name in EXPECTED:
            out = call('--preset', name)[1]
            places = [out.index(f'\n{number}. {title}: ') for number, title in
                      enumerate(script.CHECKS.values(), 1)]
            places += [out.index('\nFindings:\n'), out.index('\nRecommended input trim (cut-only'),
                       out.index('\nSTATUS: ')]
            self.assertEqual(places, sorted(places))

    def test_text_has_every_finding(self):
        out = text('--preset', HUB)
        for item in data('--preset', HUB)['findings']:
            self.assertIn(f"[{item['severity']}] {item['code']}: {item['message']}", out)

    def test_text_shows_the_trim(self):
        self.assertRegex(call('--preset', BLUETOOTH)[1], r'(?m)^  bluetooth +-6\.0 dB$')

    def test_text_is_plain_and_not_too_wide(self):
        for args in (('--all',), ('--list-presets',), *(('--preset', name) for name in EXPECTED)):
            out = call(*args)[1]
            self.assertTrue(out.isascii())
            self.assertLessEqual(max(map(len, out.splitlines())), script.WIDTH)

    def test_values_are_called_illustrative(self):
        for args in ((), ('--json',), ('--all',), ('--all', '--json'), ('--list-presets',), ('--help',)):
            self.assertIn('illustrative', call(*args)[1].lower())


class BrokenPipeTest(Case):
    def closed_reader(self, *args):
        """(exit status, stderr) with a reader that has gone before anything is written."""
        process = subprocess.Popen([sys.executable, str(SCRIPT), *args], cwd=ROOT, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE)
        process.stdout.close()
        with process.stderr:
            err = process.stderr.read()
        return process.wait(timeout=60), err

    def test_text(self):
        self.assertEqual(self.closed_reader(), (0, b''))

    def test_json(self):
        self.assertEqual(self.closed_reader('--json'), (0, b''))

    def test_all_keeps_the_exit_status(self):
        self.assertEqual(self.closed_reader('--all', '--json'), (1, b''))

    def test_list_presets(self):
        self.assertEqual(self.closed_reader('--list-presets'), (0, b''))

    def test_help(self):
        self.assertEqual(self.closed_reader('--help'), (0, b''))

    def test_reader_stops_after_one_line(self):
        process = subprocess.Popen([sys.executable, str(SCRIPT), '--all', '--json'], cwd=ROOT,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(process.stdout.readline(), b'{\n')
        process.stdout.close()
        with process.stderr:
            self.assertEqual(process.stderr.read(), b'')
        self.assertEqual(process.wait(timeout=60), 1)


class ReadOnlyTest(Case):
    def test_writes_no_file_and_no_bytecode(self):
        folders = (SCRIPT.parent, ROOT / 'garage_audio')
        with tempfile.TemporaryDirectory() as folder:
            before = [sorted(path.rglob('*')) for path in folders]
            env = {'TMPDIR': folder, 'HOME': folder}
            for args in ((), ('--json',), ('--list-presets',), ('--all',), ('--preset', 'x')):
                run(*args, cwd=folder, env=env)
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertEqual([sorted(path.rglob('*')) for path in folders], before)

    def test_bytecode_is_off(self):
        self.assertIn('sys.dont_write_bytecode = True', SCRIPT.read_text(encoding='utf-8'))

    def test_opens_no_file_socket_or_process(self):
        with mock.patch('builtins.open', side_effect=AssertionError), \
                mock.patch('io.open', side_effect=AssertionError), \
                mock.patch('os.open', side_effect=AssertionError), \
                mock.patch.object(subprocess, 'Popen', side_effect=AssertionError), \
                mock.patch.object(socket, 'socket', side_effect=AssertionError):
            for args, code in (((), 0), (('--json',), 0), (('--all',), 1), (('--list-presets',), 0)):
                self.assertEqual(call(*args)[0], code)

    def test_imports_only_the_standard_library_and_garage_audio(self):
        found = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                found |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module.split('.')[0])
                self.assertFalse([alias.name for alias in node.names if alias.name.startswith('_')])
        self.assertLessEqual(found - {'garage_audio'}, set(sys.stdlib_module_names))
        self.assertFalse(found & {'socket', 'subprocess', 'urllib', 'http', 'tempfile', 'shutil'})


class HostValuesTest(Case):
    # Names of accounts and machines that are also plain words in a text.
    PLAIN_WORDS = {'root', 'user', 'runner', 'build', 'test', 'audio', 'garage', 'box', 'speaker', 'localhost'}

    def check(self, content):
        for folder in ('home', 'Users'):
            self.assertNotIn(f'/{folder}/', content)
        self.assertNotIn(str(ROOT), content)
        self.assertIsNone(re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b', content))
        try:
            user = getpass.getuser()
        except (KeyError, OSError):                 # an account without a name
            user = ''
        for name in {user, socket.gethostname()} - {''} - self.PLAIN_WORDS:
            self.assertIsNone(re.search(rf'(?<!\w){re.escape(name)}(?!\w)', content, re.IGNORECASE))

    def test_sources(self):
        pattern = load('check_no_host_values', ROOT / 'scripts' / 'check-no-host-values.py').PATTERN
        for path in (SCRIPT, Path(__file__).resolve()):
            content = path.read_text(encoding='utf-8')
            self.check(content)
            self.assertIsNone(pattern.search(content))

    def test_outputs(self):
        for args in ((), ('--json',), ('--all',), ('--all', '--json'), ('--list-presets',), ('--help',),
                     ('--preset', 'x')):
            self.check(''.join(call(*args)[1:]))

    def test_output_does_not_depend_on_the_account(self):
        done = run('--json', env={'HOME': '/nonexistent/sentinel', 'USER': 'sentinel', 'LOGNAME': 'sentinel'})
        self.assertEqual(done.stdout, call('--json')[1])


class HelpTest(Case):
    def test_exit_statuses(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        self.assertRegex(out, r'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')

    def test_every_option(self):
        out = call('--help')[1]
        for name in (*map(script.option, script.FIELDS), '--dsp-running', '--preset', '--all', '--list-presets',
                     '--json', '--format'):
            self.assertRegex(out, rf'(?m)^  {name}\b')

    def test_every_preset(self):
        out = call('--help')[1]
        for name in EXPECTED:
            self.assertIn(f'\n  {name}: ', out)

    def test_the_examples_of_the_docstring_run(self):
        lines = re.findall(r'(?m)^  python3 examples/source-switching/verify_source_chain\.py ?(.*)$', script.__doc__)
        self.assertGreater(len(lines), 4)
        for line in lines:
            code, out, err = call(*line.split())
            self.assertIn(code, (0, 1))
            self.assertEqual((bool(out), err), (True, ''))


if __name__ == '__main__':
    unittest.main()
