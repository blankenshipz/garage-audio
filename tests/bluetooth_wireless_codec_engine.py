"""Tests of the wireless codec check. Synthetic, standard library only; nothing is played and no network is used."""
import ast
import copy
import io
import json
import math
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

from garage_audio import bluetooth_wireless_codec_engine as engine  # noqa: E402
from garage_audio import (crossover_advisor, driver_excursion_advisor, hearing_safety_advisor,  # noqa: E402
                          latency_codec_advisor, measurement_qa, sweep_advisor)

MODULE = 'garage_audio.bluetooth_wireless_codec_engine'
DOC = ROOT / 'docs' / 'bluetooth-wireless-codec-engine.md'
Error = engine.BluetoothWirelessCodecError
# Built from nothing, so that no variable of the caller is read.
ENV = {'PATH': os.defpath, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1'}
BLUETOOTH = [name for name, item in engine.CODECS.items() if item['family'] == 'bluetooth']
JUNK = (True, False, '1', '', None, float('nan'), float('inf'), float('-inf'), 10 ** 400, -10 ** 400, [], {}, 1j)
NUMERIC = (*engine.INTEGER_LIMITS, *engine.NUMBER_LIMITS, *engine.SAFETY_LIMITS)


def up(value):
    return math.nextafter(value, math.inf)


def down(value):
    return math.nextafter(value, -math.inf)


def spec(**values):
    return {'codec': 'SBC', **values}


def exact(**values):
    """Chunk 20 ms and ALSA 10 ms, both exact in binary, so that the total can be set to the last bit."""
    return spec(sample_rate_hz=48000, source_rate_hz=48000, chunk_frames=480, period_frames=480, periods=1, **values)


def cli(*args, stdin=b'', cwd=None, **options):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], input=stdin, env=ENV, timeout=60,
                          cwd=cwd or tempfile.gettempdir(), capture_output=True, check=False, **options)


def inside(*args):
    """The command line without a new process: status, stdout, stderr."""
    return engine._run(list(args))


class Catalog(unittest.TestCase):
    NAMES = ('SBC', 'AAC', 'aptX', 'aptX_HD', 'aptX_LL', 'aptX_Adaptive', 'LDAC_330', 'LDAC_660', 'LDAC_990',
             'AirPlay_1', 'AirPlay_2', 'Spotify_Connect_320', 'Snapcast_FLAC', 'Music_Assistant_PCM')

    def test_names_are_exact(self):
        self.assertEqual(tuple(engine.CODECS), self.NAMES)

    def test_every_codec_has_sound_fields(self):
        for name, item in engine.CODECS.items():
            checks = {
                'family': item['family'] in ('bluetooth', 'airplay', 'spotify', 'lan'),
                'bitrate': type(item['bitrate_kbps']) is int and item['bitrate_kbps'] > 0,
                'lossless': type(item['lossless']) is bool,
                'depth': item['max_bit_depth'] in (16, 24),
                'rates': list(item['sample_rates_hz']) == sorted(set(item['sample_rates_hz'])),
                'latency': 0 < item['latency_ms'] <= 2000,
                'sensitivity': 0.5 <= item['rf_sensitivity'] <= 2,
                'note': bool(item['note'])}
            for check, passed in checks.items():
                with self.subTest(codec=name, check=check):
                    self.assertTrue(passed)

    def test_every_bluetooth_codec_is_lossy(self):
        for name in (*BLUETOOTH, 'Spotify_Connect_320'):
            with self.subTest(codec=name):
                self.assertFalse(engine.CODECS[name]['lossless'])
        self.assertEqual(len(BLUETOOTH), 9)

    def test_facts(self):
        self.assertEqual(engine.CODECS['AirPlay_1']['sample_rates_hz'], (44100,))
        self.assertEqual(engine.CODECS['AirPlay_1']['max_bit_depth'], 16)
        self.assertTrue(engine.CODECS['AirPlay_1']['lossless'])
        self.assertEqual(engine.CODECS['Spotify_Connect_320']['sample_rates_hz'], (44100,))
        self.assertEqual(engine.CODECS['Spotify_Connect_320']['bitrate_kbps'], 320)

    def test_shared_nominal_latencies_match_the_neighbour(self):
        shared = {'SBC': 'bt_sbc', 'AAC': 'bt_aac', 'aptX_LL': 'bt_aptx_ll', 'LDAC_990': 'bt_ldac',
                  'AirPlay_2': 'airplay2', 'Spotify_Connect_320': 'spotify_connect', 'Snapcast_FLAC': 'snapcast'}
        for name, transport in shared.items():
            with self.subTest(codec=name):
                self.assertEqual(engine.CODECS[name]['latency_ms'],
                                 latency_codec_advisor.TRANSPORT_LATENCY_MS[transport])

    def test_shared_nominal_bitrates_match_the_neighbour(self):
        shared = {'SBC': 'bt_sbc', 'AAC': 'bt_aac', 'aptX_HD': 'bt_aptx_hd', 'aptX_LL': 'bt_aptx_ll',
                  'LDAC_330': 'bt_ldac_330', 'LDAC_990': 'bt_ldac_990', 'AirPlay_2': 'alac_airplay',
                  'Spotify_Connect_320': 'spotify_320_ogg', 'Snapcast_FLAC': 'flac_44k_16',
                  'Music_Assistant_PCM': 'pcm_48k_24'}
        for name, other in shared.items():
            with self.subTest(codec=name):
                self.assertEqual(engine.CODECS[name]['bitrate_kbps'], latency_codec_advisor.CODECS[other][0])

    def test_safety_limits_match_the_originals(self):
        self.assertEqual(engine.LIMITER_DBFS, driver_excursion_advisor.LIMITER_DBFS)
        self.assertEqual(engine.MAX_SWEEP_DBFS, measurement_qa.MAX_PLAYBACK_LEVEL_DBFS)
        self.assertEqual(engine.MAX_IDENTIFY_DBFS, sweep_advisor.IDENTIFY_CEILING_DBFS)
        self.assertEqual(engine.MAX_PLAY_CAP_MIN, hearing_safety_advisor.MAX_PLAYBACK_DURATION_MIN)
        self.assertEqual(engine.MIN_TWEETER_HPF_HZ, crossover_advisor.TWEETER_HPF_FLOOR_HZ)
        self.assertEqual((engine.MAX_EQ_GAIN_DB, engine.SUB_DELAY_MS), (0.0, (0.0, 20.0)))

    def test_standard_library_only_and_no_device_or_network(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        names = {alias.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                 for alias in node.names}
        self.assertEqual(names, {'argparse', 'json', 'math', 'os', 'sys'})


class LipSync(unittest.TestCase):
    def test_verdict_at_both_bounds_in_both_directions(self):
        cases = ((0.0, 'PASS'), (down(45.0), 'PASS'), (45.0, 'PASS'), (up(45.0), 'WARN'), (down(125.0), 'WARN'),
                 (125.0, 'WARN'), (up(125.0), 'FAIL'), (44.9999, 'PASS'), (45.0001, 'WARN'), (124.9999, 'WARN'),
                 (125.0001, 'FAIL'), (10000.0, 'FAIL'))
        for value, verdict in cases:
            for sign in (1, -1):
                with self.subTest(total=sign * value):
                    self.assertEqual(engine.lip_sync_verdict(sign * value), verdict)

    def test_verdict_refuses_junk(self):
        for value in JUNK:
            with self.subTest(value=type(value).__name__), self.assertRaises(Error):
                engine.lip_sync_verdict(value)

    def test_whole_chain_at_the_bounds(self):
        # (codec latency, video offset, total); 30 ms comes from the chunk and the ALSA buffer.
        cases = ((90.0, -75.0, 45.0, 'PASS', 'WARN'), (200.0, -105.0, 125.0, 'WARN', 'FAIL'),
                 (0.0, -75.0, -45.0, 'PASS', 'WARN'), (0.0, -155.0, -125.0, 'WARN', 'FAIL'))
        for codec_ms, offset, total, at, beyond in cases:
            away, towards = (up, down) if total > 0 else (down, up)
            for value, verdict in ((towards(offset), None), (offset, at), (away(offset), beyond)):
                with self.subTest(total=total, offset=value):
                    latency = engine.analyze(exact(codec_latency_ms=codec_ms, video_offset_ms=value))['latency']
                    if verdict is None:
                        self.assertLess(abs(latency['total_ms']), abs(total))
                        verdict = at
                    self.assertEqual(latency['lip_sync'], verdict)
                    if value == offset:
                        self.assertEqual(latency['total_ms'], total)

    def test_formulas(self):
        for rate in (44100, 48000, 96000):
            for chunk, period, periods, taps in ((1, 1, 1, 0), (512, 256, 3, 1), (1024, 512, 4, 2),
                                                 (4096, 1024, 2, 65537)):
                with self.subTest(rate=rate, chunk=chunk, taps=taps):
                    latency = engine.analyze(spec(sample_rate_hz=rate, chunk_frames=chunk, period_frames=period,
                                                  periods=periods, fir_taps=taps, video_offset_ms=-7))['latency']
                    self.assertAlmostEqual(latency['chunk_ms'], 2000 * chunk / rate)
                    self.assertAlmostEqual(latency['fir_ms'], max(0, taps - 1) * 500 / rate)
                    self.assertAlmostEqual(latency['alsa_buffer_ms'], 1000 * period * periods / rate)
                    self.assertAlmostEqual(latency['total_ms'], 220 + 2000 * chunk / rate
                                           + max(0, taps - 1) * 500 / rate + 1000 * period * periods / rate - 7)

    def test_video_offset_is_signed(self):
        base = engine.analyze(spec())['latency']['total_ms']
        for offset in (-5000.0, -200.0, -1.0, 0.0, 1.0, 200.0, 5000.0):
            with self.subTest(offset=offset):
                self.assertAlmostEqual(engine.analyze(spec(video_offset_ms=offset))['latency']['total_ms'],
                                       base + offset)

    def test_other_latencies_refuse_negatives(self):
        for field in ('codec_latency_ms', 'chunk_frames', 'period_frames', 'periods', 'fir_taps', 'sub_delay_ms',
                      'distance_m'):
            for value in (-1, -1000000):
                with self.subTest(field=field, value=value), self.assertRaises(Error):
                    engine.analyze(spec(**{field: value}))

    def test_early_audio_gets_a_delay_advice(self):
        for offset, status in ((-500.0, 'FAIL'), (-320.0, 'WARN')):
            with self.subTest(offset=offset):
                report = engine.analyze(spec(video_offset_ms=offset))
                self.assertEqual((report['latency']['direction'], report['latency']['lip_sync']), ('early', status))
                self.assertIn('Delay the whole audio chain', report['recommendations'][0])

    def test_use_cases(self):
        for use in engine.USE_CASES:
            with self.subTest(use=use):
                report = engine.analyze(spec(use_case=use, source_format='mp3'))
                self.assertEqual(report['latency']['judged'], use != 'music')
                self.assertEqual(report['status'], 'WARN' if use == 'music' else 'FAIL')
                self.assertEqual(report['latency']['lip_sync'], 'FAIL')


class Path_(unittest.TestCase):
    def test_every_codec_and_source(self):
        for name, item in engine.CODECS.items():
            for source, lossless in engine.SOURCE_FORMATS.items():
                with self.subTest(codec=name, source=source):
                    rate = item['sample_rates_hz'][0]
                    report = engine.analyze({'codec': name, 'source_format': source, 'source_rate_hz': rate,
                                             'sample_rate_hz': rate})
                    path = report['path']
                    passed_on = name == 'Spotify_Connect_320' and source == 'ogg_vorbis'
                    self.assertEqual(path['path_lossless'], lossless and item['lossless'])
                    self.assertEqual(path['reencoded'], not lossless and not item['lossless'] and not passed_on)
                    self.assertFalse(path['resampled'])
                    codes = [finding['code'] for finding in report['findings']]
                    self.assertEqual('lossy_reencode' in codes, path['reencoded'])
                    self.assertEqual('path_lossless' in codes, path['path_lossless'])

    def test_lossless_claim_leaves_out_dsp_processing(self):
        # A long FIR filter and a cut change samples, so the report must not call the sound at the DAC bit-perfect.
        for spec in ({'fir_taps': 65536}, {'eq_gain_db': -6.0}, {}):
            with self.subTest(spec=spec):
                report = engine.analyze({'codec': 'AirPlay_2', 'source_rate_hz': 44100, 'sample_rate_hz': 44100,
                                         **spec})
                message, = [item['message'] for item in report['findings'] if item['code'] == 'path_lossless']
                self.assertNotIn('up to the DAC', message)
                self.assertIn('DSP processing', message)
                self.assertIn('not judged', message)

    def test_bit_depth_and_dynamic_range(self):
        for name, item in engine.CODECS.items():
            for source in (16, 24, 32):
                for dac in (16, 24):
                    with self.subTest(codec=name, source=source, dac=dac):
                        path = engine.analyze({'codec': name, 'source_bit_depth': source,
                                               'dac_bit_depth': dac})['path']
                        depth = min(source, dac, item['max_bit_depth'])
                        self.assertEqual(path['path_bit_depth'], depth)
                        self.assertEqual(path['bit_depth_reduced'], depth < source)
                        self.assertEqual(path['dynamic_range_db'], round(6.02 * depth + 1.76, 2))

    def test_resampling(self):
        cases = (('SBC', 48000, 48000, False, 48000), ('SBC', 96000, 48000, True, 48000),
                 ('AirPlay_2', 48000, 48000, True, 44100), ('AirPlay_2', 44100, 48000, True, 44100),
                 ('AirPlay_2', 44100, 44100, False, 44100), ('aptX_Adaptive', 44100, 48000, True, 48000),
                 ('LDAC_990', 96000, 48000, True, 96000), ('LDAC_990', 176400, 96000, True, 96000))
        for codec, source, dsp, resampled, rate in cases:
            with self.subTest(codec=codec, source=source, dsp=dsp):
                path = engine.analyze({'codec': codec, 'source_rate_hz': source, 'sample_rate_hz': dsp})['path']
                self.assertEqual((path['resampled'], path['codec_rate_hz']), (resampled, rate))

    def test_effective_bitrate(self):
        cases = (('SBC', 48000, 16, 328), ('LDAC_990', 48000, 24, 990), ('Music_Assistant_PCM', 44100, 16, 1411.2),
                 ('Music_Assistant_PCM', 96000, 24, 4608), ('Spotify_Connect_320', 44100, 16, 320))
        for codec, rate, bits, kbps in cases:
            with self.subTest(codec=codec, rate=rate):
                path = engine.analyze({'codec': codec, 'source_rate_hz': rate, 'sample_rate_hz': rate,
                                       'source_bit_depth': bits})['path']
                self.assertEqual(path['effective_bitrate_kbps'], kbps)


class Radio(unittest.TestCase):
    LINKS = ('bluetooth', 'wired', 'wifi_2g4', 'wifi_5g')

    def test_distance_never_lowers_the_score(self):
        for codec in engine.CODECS:
            for link in self.LINKS:
                with self.subTest(codec=codec, link=link):
                    scores = [engine.dropout_score(codec, link, d) for d in (0, 0.1, 1, 3, 8, 16, 24, 30, 100, 1000)]
                    self.assertEqual(scores, sorted(scores))
                    self.assertTrue(all(0 <= score <= 100 for score in scores))

    def test_interference_never_lowers_the_score(self):
        steps = {'wifi_overlap': ('none', 'partial', 'heavy'), 'microwave': ('off', 'on'), 'opener': ('off', 'on'),
                 'metal_door': ('none', 'between')}
        for link in self.LINKS:
            for field, values in steps.items():
                for distance in (0, 5, 20):
                    with self.subTest(link=link, field=field, distance=distance):
                        scores = [engine.dropout_score('SBC', link, distance, **{field: value}) for value in values]
                        self.assertEqual(scores, sorted(scores))

    def test_five_ghz_and_wired_are_not_charged_for_two_point_four(self):
        for field, value in (('wifi_overlap', 'heavy'), ('microwave', 'on'), ('opener', 'on')):
            for link in ('wired', 'wifi_5g'):
                with self.subTest(field=field, link=link):
                    self.assertEqual(engine.dropout_score('AirPlay_2', link, 10, **{field: value}),
                                     engine.dropout_score('AirPlay_2', link, 10))
            with self.subTest(field=field, link='wifi_2g4'):
                self.assertGreater(engine.dropout_score('AirPlay_2', 'wifi_2g4', 10, **{field: value}),
                                   engine.dropout_score('AirPlay_2', 'wifi_2g4', 10))

    def test_warning_threshold(self):
        for distance, severity in ((down(16.0), 'PASS'), (16.0, 'WARN'), (up(16.0), 'WARN')):
            with self.subTest(distance=distance):
                report = engine.analyze(spec(distance_m=distance, use_case='music'))
                self.assertEqual(report['findings'][-1]['severity'], severity)

    def test_weak_ldac_preset_warns_for_dropouts(self):
        report = engine.analyze(preset='ldac990_weak_signal')
        self.assertIn(('rf_dropout', 'WARN'), [(f['code'], f['severity']) for f in report['findings']])
        self.assertEqual(report['status'], 'WARN')

    def test_link_must_fit_the_codec(self):
        for codec, item in engine.CODECS.items():
            for link in self.LINKS:
                with self.subTest(codec=codec, link=link):
                    if (item['family'] == 'bluetooth') == (link == 'bluetooth'):
                        self.assertEqual(engine.analyze({'codec': codec, 'link': link})['rf']['link'], link)
                    else:
                        with self.assertRaises(Error):
                            engine.analyze({'codec': codec, 'link': link})


class Bounds(unittest.TestCase):
    def check(self, field, value, allowed):
        with self.subTest(field=field, value=value):
            if allowed:
                self.assertEqual(engine.analyze(spec(**{field: value}))['inputs'][field], value)
            else:
                with self.assertRaises(Error) as caught:
                    engine.analyze(spec(**{field: value}))
                self.assertEqual(caught.exception.code, 'out_of_range')
                self.assertIn(field, caught.exception.message)

    def test_safety_bounds(self):
        upper = {'eq_gain_db': 0.0, 'limiter_dbfs': -0.1, 'sweep_dbfs': -12.0, 'identify_dbfs': -20.0,
                 'sub_delay_ms': 20.0, 'play_cap_min': 240.0}
        lower = {'limiter_dbfs': -12.0, 'tweeter_hpf_hz': 800.0, 'sub_delay_ms': 0.0}
        for field, bound in upper.items():
            self.check(field, bound, True)
            self.check(field, down(bound), True)
            self.check(field, up(bound), False)
            self.check(field, bound + 1, False)
        for field, bound in lower.items():
            self.check(field, bound, True)
            self.check(field, up(bound), True)
            self.check(field, down(bound), False)
            self.check(field, bound - 1, False)
        self.check('play_cap_min', 0, False)
        self.check('play_cap_min', 5e-324, True)
        self.check('play_cap_min', -5e-324, False)

    def test_number_bounds(self):
        for field, (low, high) in engine.NUMBER_LIMITS.items():
            for value, allowed in ((low, True), (up(low), True), (down(low), False), (high, True),
                                   (down(high), True), (up(high), False)):
                self.check(field, value, allowed)

    def test_integer_bounds(self):
        for field, (low, high) in engine.INTEGER_LIMITS.items():
            for value, allowed in ((low, True), (low + 1, True), (low - 1, False), (high, True),
                                   (high - 1, True), (high + 1, False), (10 ** 400, False)):
                self.check(field, value, allowed)

    def test_integer_fields_refuse_floats(self):
        for field, (low, _) in engine.INTEGER_LIMITS.items():
            with self.subTest(field=field), self.assertRaises(Error):
                engine.analyze(spec(**{field: float(low + 1)}))

    def test_junk_in_every_numeric_field(self):
        for field in NUMERIC:
            for value in JUNK:
                if value is None and field in engine.OPTIONAL:
                    continue
                with self.subTest(field=field, value=repr(value)[:20]), self.assertRaises(Error):
                    engine.analyze(spec(**{field: value}))

    def test_optional_fields_accept_none(self):
        for field in engine.OPTIONAL:
            with self.subTest(field=field):
                self.assertIsNone(engine.analyze(spec(**{field: None}))['inputs'][field])

    def test_unknown_names_and_types(self):
        cases = [spec(gain=1), spec(**{'x\n' * 100: 1}), {1: 2}, {'codec': 'LDAC'}, {'codec': 'sbc'},
                 {'codec': ['SBC']}, {'codec': 1}, {}, [], 'SBC', 5, True, spec(use_case='cinema'),
                 spec(source_format='midi'), spec(microwave=True), spec(metal_door=1)]
        for index, value in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(Error) as caught:
                engine.analyze(value)
            self.assertNotIn('\n', caught.exception.message)
            self.assertLess(len(caught.exception.message), 400)

    def test_unknown_preset(self):
        for preset in ('nope', '', 1, ['x']):
            with self.subTest(preset=preset), self.assertRaises(Error):
                engine.analyze(spec(), preset)


class Reports(unittest.TestCase):
    def test_presets_have_the_named_results(self):
        self.assertGreaterEqual(len(engine.PRESETS), 8)
        for preset, status in (('sbc_garage_tv', 'FAIL'), ('ldac990_weak_signal', 'WARN'),
                               ('airplay_high_fir', 'FAIL')):
            with self.subTest(preset=preset):
                self.assertEqual(engine.analyze(preset=preset)['status'], status)
        for preset in ('sbc_garage_tv', 'airplay_high_fir'):
            with self.subTest(preset=preset, reason='lip_sync'):
                self.assertIn(('lip_sync', 'FAIL'), [(f['code'], f['severity'])
                                                     for f in engine.analyze(preset=preset)['findings']])

    def test_every_report_is_marked_and_safe(self):
        for preset in engine.PRESETS:
            for make in (engine.analyze, engine.compare, engine.recommend):
                with self.subTest(preset=preset, make=make.__name__):
                    report = make(preset=preset)
                    self.assertIs(report['applied'], False)
                    self.assertIs(report['live_sound_changed'], False)
                    self.assertNotIn('boost', json.dumps(report, allow_nan=False).lower())
            with self.subTest(preset=preset, check='status and safety'):
                report = engine.analyze(preset=preset)
                severities = [finding['severity'] for finding in report['findings']]
                self.assertEqual(report['status'], max(severities, key=('PASS', 'WARN', 'FAIL').index))
                self.assertEqual(report['safety'], {name: engine.DEFAULTS[name] for name in engine.SAFETY_LIMITS})

    def test_spec_and_presets_are_not_changed(self):
        given, before = spec(distance_m=4), copy.deepcopy(engine.PRESETS)
        first = engine.analyze(given, 'sbc_garage_tv')
        self.assertEqual(given, spec(distance_m=4))
        self.assertEqual(first, engine.analyze(given, 'sbc_garage_tv'))
        self.assertEqual(engine.PRESETS, before)

    def test_compare_and_recommend(self):
        for preset in engine.PRESETS:
            with self.subTest(preset=preset):
                table, ranked = engine.compare(preset=preset), engine.recommend(preset=preset)
                self.assertEqual([row['codec'] for row in table['rows']], list(engine.CODECS))
                self.assertEqual(ranked['best'], ranked['rows'][0]['codec'])
                self.assertEqual(ranked['status'], ranked['rows'][0]['status'])
        self.assertEqual(engine.compare()['status'], 'FAIL')
        self.assertEqual(engine.compare(spec(link='wired'))['rows'][-1]['link'], 'wired')
        impossible = engine.recommend(spec(video_offset_ms=5000))
        self.assertEqual(impossible['status'], 'FAIL')
        self.assertIn('No codec passes', impossible['advice'])
        for bad in ([], 'x', {'codec': 'nope'}):
            with self.subTest(bad=bad), self.assertRaises(Error):
                engine.compare(bad)

    def test_audit_accepts_real_reports(self):
        for preset in engine.PRESETS:
            with self.subTest(preset=preset):
                report = json.loads(json.dumps(engine.analyze(preset=preset)))
                self.assertEqual(engine.audit_codec_plan(report)['violations'], [])

    def test_audit_finds_every_changed_field(self):
        report = engine.analyze(preset='sbc_garage_tv')
        for name in report:
            changed = copy.deepcopy(report)
            changed[name] = 'changed'
            removed = copy.deepcopy(report)
            del removed[name]
            for label, value in (('changed', changed), ('removed', removed)):
                with self.subTest(name=name, label=label):
                    self.assertFalse(engine.audit_codec_plan(value)['ok'])

    def test_audit_never_raises(self):
        loop = engine.analyze(spec())
        loop['findings'] = [loop]
        for index, value in enumerate((None, 1, [], {}, 'x', {'inputs': 1}, loop,
                                       {**engine.analyze(spec()), 'applied': 0},
                                       {**engine.analyze(spec()), 'status': float('nan')},
                                       {**engine.analyze(spec()), 1: object()})):
            with self.subTest(index=index):
                self.assertFalse(engine.audit_codec_plan(value)['ok'])


class InputFile(unittest.TestCase):
    def refused(self, data, code):
        with self.assertRaises(Error) as caught:
            engine.parse_input(data)
        self.assertEqual(caught.exception.code, code)

    def test_refusals(self):
        cases = (
            (b'', 'bad_json'), (b'{', 'bad_json'), (b'{"a":1} x', 'bad_json'), (b'[]', 'not_an_object'),
            (b'1', 'not_an_object'), (b'"x"', 'not_an_object'), (b'null', 'not_an_object'),
            (b'\xff\xfe', 'bad_encoding'), (b'{"a":NaN}', 'not_finite'), (b'{"a":Infinity}', 'not_finite'),
            (b'{"a":-Infinity}', 'not_finite'), (b'{"a":1,"a":2}', 'duplicate_key'),
            (b'{"a":{"b":1,"b":1}}', 'duplicate_key'), (b'{"a":' + b'9' * 6000 + b'}', 'bad_json'),
            (b'[' * 9 + b']' * 9, 'too_deep'), (b'{"a":' * 5000, 'too_deep'), (b'[' * 60000, 'too_deep'),
            (b' ' * (engine.MAX_INPUT_BYTES + 1), 'too_large'))
        for data, code in cases:
            with self.subTest(data=data[:20], code=code):
                self.refused(data, code)

    def test_limits_are_inclusive(self):
        self.assertIn('a', engine.parse_input(b'{"a":' + b'[' * 7 + b']' * 7 + b'}'))
        self.assertEqual(engine.parse_input(b'{}'.ljust(engine.MAX_INPUT_BYTES)), {})

    def test_brackets_in_text_are_not_depth(self):
        self.assertEqual(engine.parse_input(b'{"a":"\\"[[[[[[[[[[[["}')['a'], '"[[[[[[[[[[[[')

    def test_bool_and_huge_numbers_in_json(self):
        for field in NUMERIC:
            for text in ('true', 'false', '1e999', '1' + '0' * 400, '"3"'):
                with self.subTest(field=field, text=text[:8]), self.assertRaises(Error):
                    engine.analyze(engine.parse_input(f'{{"codec":"SBC","{field}":{text}}}'.encode()))

    def test_command_line_with_files(self):
        with tempfile.TemporaryDirectory() as folder:
            files = {'good': b'{"codec":"aptX_LL","use_case":"music"}', 'deep': b'[' * 50000,
                     'large': b' ' * 100000, 'utf8': b'\xff', 'dup': b'{"codec":"SBC","codec":"SBC"}',
                     'nan': b'{"codec":"SBC","distance_m":NaN}', 'bad': b'{"codec":"XYZ"}'}
            for name, data in files.items():
                Path(folder, name).write_bytes(data)
            for name in (*files, 'missing', '.', 'x\0y'):
                for flags in ((), ('--json',)):
                    with self.subTest(name=name, flags=flags):
                        path = name if '\0' in name else str(Path(folder, name))
                        status, out, err = inside('analyze', '--input', path, *flags)
                        self.assertEqual(status, 0 if name == 'good' else 2)
                        if flags:
                            self.assertIs(json.loads(out)['applied'], False)
                        if status:
                            self.assertEqual(err.count('\n'), 1)
                            self.assertNotIn(folder, err + out)

    def test_stdin_is_bounded(self):
        for data, status in ((b'{"codec":"AAC","use_case":"music","source_format":"aac"}', 0),
                             (b' ' * 500000, 2), (b'[' * 500000, 2), (b'', 2), (b'\xff', 2)):
            with self.subTest(data=data[:10]):
                done = cli('analyze', '--input', '-', stdin=data)
                self.assertEqual(done.returncode, status, done.stderr)
                self.assertEqual(done.stderr.count(b'\n'), 1 if status else 0)

    def test_endless_input_stops(self):
        if not os.path.exists('/dev/zero'):
            self.skipTest('no /dev/zero')
        done = cli('analyze', '--input', '/dev/zero')
        self.assertEqual(done.returncode, 2)
        self.assertIn(b'larger than', done.stderr)


class CommandLine(unittest.TestCase):
    def test_json_is_valid_for_every_command_and_preset(self):
        calls = [(command, '--preset', name) for command in ('analyze', 'compare', 'recommend')
                 for name in engine.PRESETS]
        calls += [('analyze', '--all'), ('compare',), ('recommend',), ('presets',), ('thresholds',)]
        for call in calls:
            with self.subTest(call=call):
                status, out, err = inside(*call, '--json')
                data = json.loads(out, parse_constant=self.fail)
                self.assertEqual(err, '')
                self.assertEqual(status, 1 if data.get('status') == 'FAIL' else 0)

    def test_json_is_valid_for_errors(self):
        calls = ((), ('nope',), ('analyze',), ('analyze', '--codec', 'x'), ('analyze', '--preset', 'x'),
                 ('analyze', '--preset', 'sbc_garage_tv', '--all'), ('analyze', '--bogus'),
                 ('analyze', '--codec', 'SBC', '--periods', '2.5'), ('presets', '--preset', 'x'),
                 ('analyze', '--codec', 'SBC', '--distance-m', 'nan'), ('compare', '--all'),
                 ('analyze', '--codec', 'SBC', '--fir-taps', '9' * 6000), ('analyze', '--cod', 'SBC'))
        for call in calls:
            with self.subTest(call=call[:3]):
                status, out, err = inside(*call, '--json')
                self.assertEqual(status, 2)
                self.assertIs(json.loads(out)['ok'], False)
                self.assertEqual(err.count('\n'), 1)
                self.assertTrue(err.startswith('error: '))
                self.assertEqual(inside(*call)[:2], (2, ''))

    def test_every_field_has_an_option(self):
        for name in engine.DEFAULTS:
            with self.subTest(name=name):
                value = {'codec': 'SBC', 'link': 'bluetooth', 'codec_latency_ms': 1, 'tweeter_hpf_hz': 900,
                         }.get(name, engine.DEFAULTS[name])
                status, out, err = inside('analyze', '--codec', 'SBC', f"--{name.replace('_', '-')}={value}", '--json')
                self.assertIn(status, (0, 1), err)
                self.assertEqual(json.loads(out)['inputs'][name], value)

    def test_exit_codes(self):
        for args, status in (((('analyze', '--preset', 'ma_wired_flac')), 0),
                             (('analyze', '--preset', 'ldac990_weak_signal'), 0),
                             (('analyze', '--preset', 'sbc_garage_tv'), 1), (('analyze',), 2)):
            with self.subTest(args=args):
                self.assertEqual(cli(*args).returncode, status)

    def test_help(self):
        for args in (('--help',), ('analyze', '--help'), ('thresholds', '-h')):
            with self.subTest(args=args):
                status, out, err = inside(*args)
                self.assertEqual((status, err), (0, ''))
                self.assertIn('usage:', out)


class BrokenPipe(unittest.TestCase):
    CALLS = (
        (0, ('thresholds',)), (0, ('presets', '--json')), (0, ('--help',)), (0, ('analyze', '--help')),
        (0, ('analyze', '--preset', 'ma_wired_flac')), (0, ('recommend', '--preset', 'ma_wired_flac', '--json')),
        (1, ('analyze', '--preset', 'sbc_garage_tv')), (1, ('analyze', '--all')), (1, ('analyze', '--all', '--json')),
        (1, ('compare', '--json')), (2, ('analyze', '--json')), (2, ('analyze', '--codec', 'x', '--json')))

    def run_closed(self, args, streams, **options):
        """Run with the given streams on a pipe whose reader has already left."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            pipes = {name: writer if name in streams else subprocess.PIPE for name in ('stdout', 'stderr')}
            return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], env=ENV, timeout=60,
                                  cwd=tempfile.gettempdir(), check=False, **pipes, **options)
        finally:
            os.close(writer)

    def test_closed_stdout_keeps_the_verdict(self):
        for status, args in self.CALLS:
            with self.subTest(args=args):
                done = self.run_closed(args, ('stdout',))
                self.assertEqual(done.returncode, status, done.stderr)
                self.assertNotIn(b'Traceback', done.stderr)
                self.assertNotIn(b'Exception ignored', done.stderr)
                self.assertEqual(done.stderr.count(b'\n'), 1 if status == 2 else 0)

    def test_closed_stderr_and_stdout_on_the_error_path(self):
        for streams in (('stderr',), ('stdout', 'stderr')):
            for args in (('analyze',), ('analyze', '--json'), ('bogus',)):
                with self.subTest(streams=streams, args=args):
                    self.assertEqual(self.run_closed(args, streams).returncode, 2)

    def test_stream_that_does_not_exist(self):
        for fd, status, args in ((1, 0, ('thresholds',)), (1, 1, ('analyze', '--preset', 'sbc_garage_tv')),
                                 (2, 2, ('analyze',)), (1, 2, ('analyze',))):
            with self.subTest(fd=fd, args=args):
                done = subprocess.run([sys.executable, '-B', '-m', MODULE, *args], env=ENV, timeout=60,
                                      cwd=tempfile.gettempdir(), capture_output=True, check=False,
                                      preexec_fn=lambda: os.close(fd))
                self.assertEqual(done.returncode, status, done.stderr)
                self.assertNotIn(b'Traceback', done.stderr)

    def test_reader_that_leaves_after_one_line(self):
        with subprocess.Popen([sys.executable, '-B', '-m', MODULE, 'analyze', '--all', '--json'], env=ENV,
                              cwd=tempfile.gettempdir(), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            process.stdout.readline()
            process.stdout.close()
            error = process.stderr.read()
            self.assertEqual((process.wait(timeout=60), error), (1, b''))

    def test_full_disk_is_not_success(self):
        if not os.path.exists('/dev/full'):
            self.skipTest('no /dev/full')
        with open('/dev/full', 'wb') as full:
            done = subprocess.run([sys.executable, '-B', '-m', MODULE, 'thresholds'], env=ENV, timeout=60,
                                  cwd=tempfile.gettempdir(), stdout=full, stderr=subprocess.PIPE, check=False)
        self.assertEqual((done.returncode, done.stderr), (2, b'error: cannot write the output\n'))


class Guide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding='utf-8')

    def rows(self, header):
        table = self.text.split(header, 1)[1].split('\n\n', 1)[0].strip().split('\n')[1:]
        return {cells[0].strip('`'): cells[1:] for cells in
                ([cell.strip() for cell in line.strip('|').split('|')] for line in table)}

    def test_every_output_block_is_real(self):
        blocks = re.findall(r'^```console\n\$ (.*?)\n(.*?)^```$', self.text, re.M | re.S)
        self.assertGreaterEqual(len(blocks), 6)
        self.assertEqual(len(blocks), self.text.count('```console'))
        for command, expected in blocks:
            with self.subTest(command=command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                done = cli(*words[3:])
                self.assertEqual(done.stdout.decode(), expected)
                self.assertEqual(done.stderr, b'')

    def test_quick_start_commands_run(self):
        block = re.search(r'^```bash\n(.*?)^```$', self.text, re.M | re.S)[1]
        for line in block.strip().split('\n'):
            with self.subTest(line=line):
                self.assertIn(inside(*shlex.split(line)[3:])[0], (0, 1))

    def test_codec_table(self):
        rows = self.rows('| Codec | Transport | kbps | Lossless | Max bits | Sample rates (Hz) | Latency |')
        self.assertEqual(list(rows), list(engine.CODECS))
        for name, item in engine.CODECS.items():
            with self.subTest(codec=name):
                self.assertEqual(rows[name], [
                    item['family'], str(item['bitrate_kbps']), 'yes' if item['lossless'] else 'no',
                    str(item['max_bit_depth']), ', '.join(map(str, item['sample_rates_hz'])),
                    f"{item['latency_ms']:g} ms"])

    def test_latency_table(self):
        rows = self.rows('| Codec | Total | TV verdict |')
        self.assertEqual(list(rows), list(engine.CODECS))
        for name in engine.CODECS:
            with self.subTest(codec=name):
                latency = engine.analyze({'codec': name})['latency']
                self.assertEqual(rows[name], [f"{latency['total_ms']:.1f} ms", latency['lip_sync']])

    def test_field_table_names_every_field(self):
        table = self.text.split('| Field | Values | Default |', 1)[1].split('\n\n', 1)[0]
        safety = self.text.split('| Field | Allowed, bounds included | Default |', 1)[1].split('\n\n', 1)[0]
        for name in engine.DEFAULTS:
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', safety if name in engine.SAFETY_LIMITS else table)

    def test_examples_run(self):
        data = re.search(r'^```json\n(.*?)^```$', self.text, re.M | re.S)[1]
        self.assertEqual(engine.analyze(engine.parse_input(data.encode()))['status'], 'WARN')
        code = re.search(r'^```python\n(.*?)^```$', self.text, re.M | re.S)[1]
        output, previous = io.StringIO(), sys.stdout
        sys.stdout = output
        try:
            exec(compile(code, str(DOC), 'exec'), {})
        finally:
            sys.stdout = previous
        self.assertIn('True', output.getvalue())

    def test_links(self):
        self.assertIn('](https://github.com/blankenshipz/garage-audio/issues)', self.text)
        self.assertIn('](https://github.com/blankenshipz/garage-audio/pulls)', self.text)
        self.assertNotIn('discussions', self.text.lower())


if __name__ == '__main__':
    unittest.main()
