"""The DAC clock and buffer engine: latency, clocks, xruns, USB, safety bounds, tuner, YAML and command line.

Synthetic only: nothing here opens a device or a network socket. Expected values are worked out here again. The emitted
YAML is read back with the small parser below and checked with garage_audio.dsp_linter. Run it with
PYTHONPATH=. python3 -B tests/dac_clock_buffer_engine.py.
"""
import ast
import cmath
import contextlib
import dataclasses
import functools
import io
import json
import math
import os
import random
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config
from garage_audio import audio_device
from garage_audio import dac_clock_buffer_engine as engine
from garage_audio import dsp_linter
from garage_audio import sample_rate_advisor

MODULE = ROOT / 'garage_audio/dac_clock_buffer_engine.py'
GUIDE = ROOT / 'docs/dac-clock-buffer-engine.md'
RATES = (44100, 48000, 88200, 96000, 192000)
HOSTS = ('rpi3', 'rpi4', 'rpi5', 'n100', 'x86_desktop')
PASSING = ('umc1820_2_1_48k', 'umc1820_biamp_96k', 'motu_ultralite_mk5_8ch', 'focusrite_18i20_workshop',
           'rpi4_usb1_stereo_48k', 'rpi3_spdif_44k1_to_48k', 'n100_low_latency_tv')
FAILING = {'usb1_bandwidth_overload_fail': 'USB_BANDWIDTH_EXCEEDED',
           'unsafe_fallback_fail': 'UNSAFE_DAC_FALLBACK_FORBIDDEN'}
KERNELS = {'None': 0, 'AsyncPoly': 4, 'VeryFast': 64, 'Fast': 128, 'Balanced': 192, 'Accurate': 256}
NOT_NUMBERS = {'nan': math.nan, 'inf': math.inf, 'minus_inf': -math.inf, 'true': True, 'false': False, 'text': '1',
               'list': [1], 'object': {}, 'huge': 10 ** 400}
BASE = {'host_cpu': 'x86_desktop', 'usb_mode': 'usb2_high_speed', 'samplerate': 48000, 'capture_channels': 2,
        'playback_channels': 2, 'bit_depth': 24, 'chunksize': 1024, 'capture_period_frames': 1024,
        'capture_periods': 2, 'playback_period_frames': 1024, 'playback_periods': 3, 'limiter_dbfs': -1.0}
INDEPENDENT = {'clock_domains': 'independent', 'enable_rate_adjust': True, 'resampler': 'Balanced'}
CUT = {'type': 'Peaking', 'freq_hz': 100.0, 'q': 2.0, 'gain_db': -3.0}
AUDIT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs', 'latency',
              'xrun_margin', 'usb', 'cpu', 'findings', 'recommendations', 'safety_note'}


def make(**values):
    return engine.make_profile({**BASE, **values})


def audit(**values):
    return engine.audit_profile({**BASE, **values})


def codes(report, severity=None):
    return {item['code'] for item in report['findings'] if severity in (None, item['severity'])}


def stages(**values):
    return {item['stage']: item for item in engine.latency_breakdown(make(**values))['stages']}


@functools.cache
def emitted(name, tuned=False):
    return engine.emit_yaml(engine.preset_profile(name), name, tuned)


@functools.cache
def tuned(name):
    return engine.tune_profile(engine.preset_profile(name), name)


# ---- the part of YAML that the engine writes, and nothing more -----------------------------------
def yaml_scalar(text):
    if text.startswith('['):
        if not text.endswith(']'):
            raise ValueError(text)
        return [yaml_scalar(part) for part in text[1:-1].split(', ')] if text != '[]' else []
    if text in ('null', 'true', 'false') or re.fullmatch(r'".*"|-?\d+(\.\d+)?([eE][+-]?\d+)?', text):
        return json.loads(text)
    if not re.fullmatch(r'[A-Za-z]\w*', text) or text.lower() in ('yes', 'no', 'on', 'off', 'y', 'n', 'none',
                                                                       'nan', 'inf'):
        raise ValueError(f'not a plain scalar: {text}')
    return text


def parse_yaml(text):
    lines = [(len(line) - len(line.lstrip()), line.lstrip()) for line in text.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]
    position = 0

    def block(indent):
        nonlocal position
        result = [] if lines[position][1].startswith('- ') else {}
        while position < len(lines) and lines[position][0] == indent:
            content = lines[position][1]
            if isinstance(result, list):
                if not content.startswith('- '):
                    raise ValueError(content)
                lines[position] = indent + 2, content[2:]
                result.append(block(indent + 2))
                continue
            key, _, value = content.partition(':')
            if yaml_scalar(key) in result:
                raise ValueError(f'{key} is there twice')
            position += 1
            if value:
                result[yaml_scalar(key)] = yaml_scalar(value.strip())
            else:
                result[yaml_scalar(key)] = block(lines[position][0])
        if position < len(lines) and lines[position][0] > indent:
            raise ValueError(f'wrong indentation: {lines[position]}')
        return result

    found = block(0)
    if position != len(lines):
        raise ValueError('unread lines')
    return found


def lint(config, layout='stereo'):
    options = {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]} if layout == 'biamp' else {}
    return dsp_linter.lint_dsp_config(config, **options)


class Case(unittest.TestCase):
    def refused(self, call, *parts, code=None):
        with self.assertRaises(engine.DacClockBufferError) as caught:
            call()
        for part in parts:
            self.assertIn(part, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)

    def severity(self, report, code):
        found = {item['severity'] for item in report['findings'] if item['code'] == code}
        self.assertEqual(len(found), 1, (code, report['findings']))
        return found.pop()


def cases(owner, name, table):
    """One test method for every entry of ``table``: {suffix: (function of the test case, arguments ...)}."""
    for suffix, (check, *arguments) in table.items():
        title = f'test_{name}_{re.sub(r"[^0-9a-zA-Z]+", "_", str(suffix)).strip("_")}'
        if hasattr(owner, title):
            raise AssertionError(f'{title} is there twice')

        def method(self, check=check, arguments=arguments):
            check(self, *arguments)
        method.__name__ = title
        setattr(owner, title, method)


# ---- latency -------------------------------------------------------------------------------------
class LatencyTests(Case):
    def test_total_is_the_sum(self):
        found = engine.latency_breakdown(make(**INDEPENDENT, eq_filters=[CUT], output_delays_ms=[1, 2]))
        self.assertAlmostEqual(found['total_ms'], math.fsum(item['ms'] for item in found['stages']), 4)

    def test_order_of_the_stages(self):
        self.assertEqual(list(stages()), ['capture_alsa', 'usb_polling', 'resampler', 'camilladsp_queue',
                                          'target_level_excess', 'dsp_filters', 'alignment_delay', 'playback_alsa'])

    def test_capture_buffer_runs_at_the_capture_rate(self):
        self.assertAlmostEqual(stages(capture_samplerate=44100, resampler='Fast')['capture_alsa']['ms'],
                               2048 / 44.1, 5)

    def test_target_level_inside_the_queue_is_not_counted_twice(self):
        for level in (1024, 2048, 4096):
            self.assertEqual(stages(target_level=level)['target_level_excess']['ms'], 0)

    def test_target_level_beyond_the_queue(self):
        self.assertAlmostEqual(stages(target_level=5120)['target_level_excess']['ms'], 1024 / 48, 5)

    def test_target_level_moves_the_steady_state(self):
        low, high = (engine.latency_breakdown(make(target_level=level))['steady_state_ms'] for level in (1024, 2048))
        self.assertAlmostEqual(high - low, 1024 / 48, 5)

    def test_steady_state(self):
        found = engine.latency_breakdown(make())
        self.assertAlmostEqual(found['steady_state_ms'], 3 * 1024 / 48 + 0.125, 5)
        self.assertLess(found['steady_state_ms'], found['total_ms'])

    def test_alignment_is_the_largest_delay(self):
        self.assertEqual(stages(output_delays_ms=[3.0, 7.5])['alignment_delay']['ms'], 7.5)

    def test_queue_follows_the_queuelimit(self):
        one, four = (stages(queuelimit=value)['camilladsp_queue']['ms'] for value in (1, 4))
        self.assertAlmostEqual(four, 4 * one, 5)

    def test_queuelimit_holds_for_two_queues(self):
        """CamillaDSP makes one queue before and one after the processing, each of queuelimit chunks."""
        self.assertEqual(stages(queuelimit=3)['camilladsp_queue']['samples'], 2 * 3 * 1024)

    def test_accepts_a_dict_and_a_profile(self):
        self.assertEqual(engine.latency_breakdown(BASE), engine.latency_breakdown(make()))


def check_stages(self, rate, usb):
    found = stages(samplerate=rate, usb_mode=usb)
    interval = {'usb1_full_speed': 1.0, 'usb2_high_speed': 0.125}[usb]
    wanted = {'capture_alsa': 2 * 1024e3 / rate, 'usb_polling': interval, 'resampler': 0,
              'camilladsp_queue': 8 * 1024e3 / rate, 'dsp_filters': 0, 'playback_alsa': 3 * 1024e3 / rate}
    for name, value in wanted.items():
        self.assertAlmostEqual(found[name]['ms'], value, 5)
        self.assertAlmostEqual(found[name]['samples'], value * rate / 1000, 2)
    self.assertAlmostEqual(engine.latency_breakdown(make(samplerate=rate, usb_mode=usb))['total_ms'],
                           13 * 1024e3 / rate + interval, 5)


cases(LatencyTests, 'stages', {f'{rate}_{usb}': (check_stages, rate, usb) for rate in RATES
                               for usb in engine.USB_MODES})


def check_chunk(self, chunk, rate):
    found = stages(chunksize=chunk, samplerate=rate, queuelimit=3)['camilladsp_queue']
    self.assertAlmostEqual(found['ms'], 6000 * chunk / rate, 5)      # one queue on each side of the processing


cases(LatencyTests, 'queue', {f'{chunk}_at_{rate}': (check_chunk, chunk, rate) for chunk in (64, 256, 1024, 4096)
                              for rate in RATES})


class ResamplerTests(Case):
    def test_kernels_of_camilladsp(self):
        found = {name: value[1] for name, value in engine.RESAMPLERS.items() if name != 'Synchronous'}
        self.assertEqual(found, KERNELS)

    def test_synchronous_rounds_up_to_whole_ratios(self):
        # 44100 to 48000 is 147 to 160: blocks of 160 frames, and 4 of them hold half a chunk of 1024.
        self.assertEqual(engine.resampler_delay('Synchronous', 44100, 48000, 1024)[:2], (320, 48000))

    def test_synchronous_of_an_octave(self):
        self.assertEqual(engine.resampler_delay('Synchronous', 48000, 96000, 1024)[0], 256)

    def test_unknown(self):
        for value in ('Best', '', 3, True, [], {'type': 'AsyncSinc'}, {'type': 'AsyncSinc', 'profile': 'Best'}):
            self.refused(lambda: engine.normalize_resampler(value), 'resampler:')

    def test_sections_of_camilladsp(self):
        for name, (section, *_) in engine.RESAMPLERS.items():
            self.assertEqual(engine.normalize_resampler(section), name)

    def test_a_slower_capture_takes_longer(self):
        self.assertGreater(engine.resampler_delay('Accurate', 44100, 96000, 1024)[2],
                           engine.resampler_delay('Accurate', 48000, 96000, 1024)[2])


def check_resampler(self, name, rate):
    frames, base, delay = engine.resampler_delay(name, rate, 48000, 1024)
    self.assertEqual((frames, base), (KERNELS[name] / 2, rate))
    self.assertAlmostEqual(delay, 500 * KERNELS[name] / rate, 9)
    self.assertAlmostEqual(stages(capture_samplerate=rate, resampler=name)['resampler']['ms'], delay, 5)


def check_alias(self, given, name):
    self.assertEqual(engine.normalize_resampler(given), name)


cases(ResamplerTests, 'delay', {f'{name}_from_{rate}': (check_resampler, name, rate) for name in KERNELS
                                for rate in RATES})
cases(ResamplerTests, 'name', {
    f'{index}_{given}': (check_alias, given, name) for index, (given, name) in enumerate((
        (None, 'None'), ('none', 'None'), ('Off', 'None'), ('AsyncSinc', 'Balanced'), ('sinc', 'Balanced'),
        ('FAST', 'Fast'), ('balanced', 'Balanced'), (' accurate ', 'Accurate'), ('synchronous', 'Synchronous'),
        ('asyncpoly', 'AsyncPoly'), ('AsyncSinc/Accurate', 'Accurate'), ('sinc/fast', 'Fast')))})


class FilterDelayTests(Case):
    def test_no_filter(self):
        self.assertEqual(engine.iir_group_delay(make()), 0)

    def test_low_frequencies_take_longer(self):
        low, high = (engine.iir_group_delay(make(playback_channels=3, layout='2.1', crossover_hz=value))
                     for value in (40, 160))
        self.assertAlmostEqual(low / high, 4, 1)

    def test_a_subwoofer_takes_some_ms(self):
        value = stages(playback_channels=3, layout='2.1', crossover_hz=80)['dsp_filters']['ms']
        self.assertTrue(5 < value < 9, value)

    def test_iir_and_fir_add_up(self):
        both = stages(eq_filters=[CUT], fir_taps=1025)['dsp_filters']['samples']
        self.assertAlmostEqual(both, 512 + engine.iir_group_delay(make(eq_filters=[CUT])), 2)

    def test_a_boost_of_any_size_can_still_be_judged(self):
        report = audit(eq_filters=[{**CUT, 'gain_db': 1e308}])
        self.assertEqual(report['status'], 'FAIL')
        self.assertTrue(math.isfinite(report['latency']['total_ms']))

    def test_unknown_biquad(self):
        self.refused(lambda: engine.biquad_coefficients('Magic', 100, 1, 0, 48000), 'kind:')


def check_fir(self, taps, rate):
    self.assertEqual(engine.fir_group_delay(taps), max(0, taps - 1) / 2)
    self.assertAlmostEqual(stages(fir_taps=taps, samplerate=rate)['dsp_filters']['ms'],
                           500 * max(0, taps - 1) / rate, 5)


def check_biquad(self, kind, rate):
    """The coefficients are those of the linter, and the delay is the slope of their phase."""
    (b0, b1, b2), (a0, a1, a2) = engine.biquad_coefficients(kind, 500, 0.7, -4, rate)
    wanted = dsp_linter._rbj(kind, 500, rate, 0.7, -4)
    for one, two in zip((b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0), wanted):
        self.assertAlmostEqual(one, two, 12)

    def response(freq):
        z = cmath.exp(-2j * math.pi * freq / rate)
        return (b0 + z * (b1 + z * b2)) / (a0 + z * (a1 + z * a2))
    for at in (120, 500, 2500):
        slope = cmath.phase(response(at + 0.01) / response(at - 0.01)) / (2 * math.pi * 0.02) * rate
        self.assertAlmostEqual(engine.biquad_group_delay(kind, 500, 0.7, -4, rate, at), -slope, 3)


cases(FilterDelayTests, 'fir', {f'{taps}_taps_{rate}': (check_fir, taps, rate) for taps in (0, 1, 2, 1025, 65537)
                                for rate in RATES})
cases(FilterDelayTests, 'biquad', {f'{kind}_{rate}': (check_biquad, kind, rate) for rate in RATES
                                   for kind in ('Peaking', 'Lowshelf', 'Highshelf', 'Highpass', 'Lowpass')})


# ---- load and margin -----------------------------------------------------------------------------
class LoadTests(Case):
    def test_faster_hosts_have_more_headroom(self):
        loads = [engine.cpu_load_pct(make(host_cpu=host, **INDEPENDENT)) for host in HOSTS]
        self.assertEqual(loads, sorted(loads, reverse=True))

    def test_better_resamplers_cost_more(self):
        loads = [engine.cpu_load_pct(make(host_cpu='rpi3', resampler=name))
                 for name in ('None', 'VeryFast', 'Fast', 'Balanced', 'Accurate')]
        self.assertEqual(loads, sorted(set(loads)))

    def test_fir_costs(self):
        self.assertGreater(engine.cpu_load_pct(make(fir_taps=65536)), engine.cpu_load_pct(make()))

    def test_synchronous_is_lighter_than_accurate(self):
        self.assertLess(engine.cpu_load_pct(make(resampler='Synchronous')),
                        engine.cpu_load_pct(make(resampler='Accurate')))

    def test_small_chunks_wake_up_more_often(self):
        self.assertGreater(engine.cpu_load_pct(make(chunksize=64)), engine.cpu_load_pct(make()))

    def test_overload_fails(self):
        report = audit(host_cpu='rpi3', samplerate=192000, chunksize=4096, playback_period_frames=4096,
                       capture_period_frames=4096, capture_channels=8, resampler='Accurate')
        self.assertGreater(report['cpu']['load_pct'], 100)
        self.assertEqual(self.severity(report, 'XRUN_RISK_HIGH'), 'FAIL')

    def test_little_headroom_warns(self):
        report = audit(host_cpu='rpi3', chunksize=4096, playback_period_frames=4096, capture_period_frames=4096,
                       capture_channels=4, resampler='Accurate')
        self.assertTrue(50 <= report['cpu']['load_pct'] < 80, report['cpu'])
        self.assertEqual((report['status'], codes(report, 'WARN')), ('WARN', {'CPU_HEADROOM_LOW'}))


def check_load(self, host, rate):
    found = engine.cpu_estimate(make(host_cpu=host, samplerate=rate, **INDEPENDENT))
    self.assertAlmostEqual(found['headroom_pct'], 100 - found['load_pct'], 3)
    self.assertEqual(found['headroom_pct_by_rate'][str(rate)], found['headroom_pct'])
    values = [found['headroom_pct_by_rate'][str(value)] for value in RATES]
    self.assertEqual(values, sorted(values, reverse=True))


def check_margin(self, host, rate):
    profile = make(host_cpu=host, samplerate=rate)
    found, limits = engine.xrun_margin(profile), engine.HOSTS[host]
    chunk = 1024e3 / rate
    self.assertAlmostEqual(found['margin_ms'], 2 * chunk - chunk * engine.cpu_load_pct(profile) / 100
                           - limits.jitter_ms - 0.125, 5)
    self.assertEqual(found['wanted_ms'], limits.margin_ms)


def check_minimum(self, host, rate):
    """One chunk below the bound fails, and one on it does not."""
    least = math.ceil(engine.minimum_chunksize(host, rate))
    self.assertAlmostEqual(engine.minimum_chunksize(host, rate), engine.HOSTS[host].min_chunk_48k * rate / 48000)
    values = {'host_cpu': host, 'samplerate': rate, 'playback_period_frames': 4096, 'playback_periods': 4}
    self.assertIn('XRUN_RISK_HIGH', codes(audit(**values, chunksize=least - 1)))
    self.assertNotIn('XRUN_RISK_HIGH', codes(audit(**values, chunksize=least)))


cases(LoadTests, 'headroom', {f'{host}_{rate}': (check_load, host, rate) for host in HOSTS for rate in RATES})
cases(LoadTests, 'margin', {f'{host}_{rate}': (check_margin, host, rate) for host in HOSTS for rate in RATES})
cases(LoadTests, 'smallest_chunk', {f'{host}_{rate}': (check_minimum, host, rate) for host in HOSTS for rate in RATES})


class BufferFindingTests(Case):
    def test_good(self):
        report = audit()
        self.assertEqual((report['status'], self.severity(report, 'XRUN_MARGIN_OK')), ('PASS', 'PASS'))

    def test_heavy_resamplers_need_larger_chunks(self):
        for name, factor in (('Fast', 1), ('Balanced', 1.5), ('Accurate', 2)):
            self.assertEqual(engine.minimum_chunksize('rpi4', 48000, name), 256 * factor)
        self.assertNotIn('XRUN_RISK_HIGH', codes(audit(host_cpu='rpi4', chunksize=256)))
        self.assertIn('XRUN_RISK_HIGH', codes(audit(host_cpu='rpi4', chunksize=256, resampler='Balanced')))

    def test_a_buffer_of_one_chunk_fails(self):
        report = audit(playback_period_frames=512, playback_periods=2)
        self.assertLessEqual(report['xrun_margin']['margin_ms'], 0)
        self.assertEqual(self.severity(report, 'XRUN_RISK_HIGH'), 'FAIL')

    def test_low_margin_warns(self):
        report = audit(host_cpu='rpi4', playback_period_frames=256, playback_periods=5)
        self.assertTrue(0 < report['xrun_margin']['margin_ms'] < 4)
        self.assertEqual(self.severity(report, 'XRUN_MARGIN_LOW'), 'WARN')
        self.assertTrue(report['ok'])

    def test_usb1_has_less_margin(self):
        one, two = (engine.xrun_margin(make(usb_mode=mode))['margin_ms'] for mode in engine.USB_MODES)
        self.assertAlmostEqual(two - one, 0.875, 5)

    def test_single_periods_fail(self):
        for name in ('capture', 'playback'):
            report = audit(**{f'{name}_periods': 1, f'{name}_period_frames': 8192})
            self.assertEqual(self.severity(report, 'XRUN_RISK_HIGH'), 'FAIL')

    def test_small_capture_buffer_warns(self):
        self.assertEqual(self.severity(audit(capture_period_frames=256), 'XRUN_MARGIN_LOW'), 'WARN')

    def test_the_capture_buffer_is_compared_as_time(self):
        self.assertIn('XRUN_MARGIN_LOW', codes(audit(capture_samplerate=96000, resampler='Fast',
                                                     capture_period_frames=512)))
        self.assertNotIn('XRUN_MARGIN_LOW', codes(audit(capture_samplerate=96000, resampler='Fast')))


def check_threshold(self, judge, wanted):
    self.assertEqual({item.code for item in judge()}, {wanted})


def buffers_at(margin_ms, load_pct=1.0):
    return lambda: engine._judge_buffers(make(host_cpu='rpi4'), {'margin_ms': margin_ms, 'wanted_ms': 4.0},
                                         {'load_pct': load_pct})


def usb_at(used_pct, packet=100):
    return lambda: engine._judge_usb(make(), {'payload_mbps': 1.0, 'usable_mbps': 8.5, 'used_pct': used_pct,
                                              'packet_bytes': packet, 'packet_limit_bytes': 1023})


def lipsync_at(total):
    return lambda: engine._judge_lipsync(make(latency_budget_ms=100), {'total_ms': total})


# Exactly on a threshold, and next to it.
cases(BufferFindingTests, 'threshold', {
    'margin_negative': (check_threshold, buffers_at(-1.0), 'XRUN_RISK_HIGH'),
    'margin_zero': (check_threshold, buffers_at(0.0), 'XRUN_RISK_HIGH'),
    'margin_above_zero': (check_threshold, buffers_at(0.000001), 'XRUN_MARGIN_LOW'),
    'margin_below_wanted': (check_threshold, buffers_at(3.999999), 'XRUN_MARGIN_LOW'),
    'margin_wanted': (check_threshold, buffers_at(4.0), 'XRUN_MARGIN_OK'),
    'load_below_warn': (check_threshold, buffers_at(9.0, 49.999), 'XRUN_MARGIN_OK'),
    'load_warn': (check_threshold, buffers_at(9.0, 50.0), 'CPU_HEADROOM_LOW'),
    'load_below_fail': (check_threshold, buffers_at(9.0, 79.999), 'CPU_HEADROOM_LOW'),
    'load_fail': (check_threshold, buffers_at(9.0, 80.0), 'XRUN_RISK_HIGH'),
    'usb_80': (check_threshold, usb_at(80.0), 'USB_BANDWIDTH_OK'),
    'usb_above_80': (check_threshold, usb_at(80.001), 'USB_BANDWIDTH_HIGH'),
    'usb_100': (check_threshold, usb_at(100.0), 'USB_BANDWIDTH_HIGH'),
    'usb_above_100': (check_threshold, usb_at(100.001), 'USB_BANDWIDTH_EXCEEDED'),
    'packet_full': (check_threshold, usb_at(50.0, 1023), 'USB_BANDWIDTH_HIGH'),
    'packet_too_large': (check_threshold, usb_at(50.0, 1024), 'USB_BANDWIDTH_EXCEEDED'),
    'lipsync_85': (check_threshold, lipsync_at(85.0), 'LIPSYNC_LATENCY_OK'),
    'lipsync_above_85': (check_threshold, lipsync_at(85.000001), 'LIPSYNC_LATENCY_WARN'),
    'lipsync_100': (check_threshold, lipsync_at(100.0), 'LIPSYNC_LATENCY_WARN'),
    'lipsync_above_100': (check_threshold, lipsync_at(100.000001), 'LIPSYNC_LATENCY_EXCEEDED')})


def check_target(self, level, queue, good):
    found = codes(audit(target_level=level, queuelimit=queue))
    self.assertEqual('XRUN_RISK_HIGH' not in found, good)


def check_shape(self, chunk, period, wanted):
    report = audit(chunksize=chunk, playback_period_frames=period, playback_periods=16, capture_period_frames=4096)
    self.assertEqual(codes(report, 'WARN'), wanted)
    self.assertNotEqual(report['status'], 'FAIL')


ODD, RATIO = {'NON_POWER_OF_TWO_CHUNKSIZE'}, {'PERIOD_RATIO_WARN'}
cases(BufferFindingTests, 'target_level', {f'{level}_queue_{queue}': (check_target, level, queue, good)
                                           for level, queue, good in (
    (0, 4, False), (1023, 4, False), (1024, 4, True), (2048, 4, True), (4096, 4, True), (4097, 4, False),
    (1024, 1, True), (1025, 1, False), (2048, 2, True), (2049, 2, False))})
cases(BufferFindingTests, 'shape', {f'{chunk}_by_{period}': (check_shape, chunk, period, wanted)
                                    for chunk, period, wanted in (
    (1024, 1024, set()), (1024, 512, set()), (1024, 128, set()), (1024, 2048, RATIO), (1024, 768, RATIO),
    (1000, 500, ODD), (1000, 512, ODD | RATIO), (960, 480, ODD), (1023, 256, ODD | RATIO), (2048, 1024, set()))})


# ---- clocks --------------------------------------------------------------------------------------
class ClockTests(Case):
    def test_the_messages_tell_the_troubles_apart(self):
        text = ' '.join(item['message'] for item in audit(capture_samplerate=44100,
                                                          clock_domains='independent')['findings'])
        self.assertIn('without a resampler', text)
        self.assertIn('enable_rate_adjust is off', text)


def check_clock(self, values, wanted):
    report = audit(**values)
    self.assertEqual(self.severity(report, wanted[0]), wanted[1])
    self.assertEqual('ASRC_RATE_MISMATCH' in codes(report), wanted[0] == 'ASRC_RATE_MISMATCH')


MISMATCH, CLOCK_OK = ('ASRC_RATE_MISMATCH', 'FAIL'), ('CLOCK_OK', 'PASS')
FREE = {'clock_domains': 'independent'}
cases(ClockTests, 'judged', {
    'shared': (check_clock, {}, CLOCK_OK),
    'shared_with_needless_adjust': (check_clock, {'enable_rate_adjust': True}, ('RATE_ADJUST_NEEDLESS', 'WARN')),
    'independent_without_anything': (check_clock, FREE, MISMATCH),
    'independent_with_only_a_resampler': (check_clock, {**FREE, 'resampler': 'Balanced'}, MISMATCH),
    'independent_with_only_adjust': (check_clock, {**FREE, 'enable_rate_adjust': True}, MISMATCH),
    'independent_with_synchronous': (check_clock, {**INDEPENDENT, 'resampler': 'Synchronous'}, MISMATCH),
    'independent_with_both': (check_clock, INDEPENDENT, CLOCK_OK),
    'tunable_with_adjust': (check_clock, {**FREE, 'enable_rate_adjust': True, 'capture_clock_tunable': True}, CLOCK_OK),
    'tunable_without_adjust': (check_clock, {**FREE, 'capture_clock_tunable': True}, MISMATCH)})
cases(ClockTests, 'rates', {
    f'{capture}_to_{rate}_{name}': (check_clock, {'capture_samplerate': capture, 'samplerate': rate, 'resampler': name},
                                    CLOCK_OK if name != 'None' or capture == rate else MISMATCH)
    for capture in RATES for rate in RATES for name in ('None', 'Balanced')})


# ---- USB -----------------------------------------------------------------------------------------
class UsbTests(Case):
    def test_limits_are_those_of_the_advisor(self):
        self.assertEqual([(raw, usable, second, limit) for raw, usable, _, second, limit in engine.USB_MODES.values()],
                         list(sample_rate_advisor.USB_CLASSES.values()))

    def test_capture_off_the_bus_does_not_count(self):
        self.assertAlmostEqual(engine.usb_bandwidth(make(capture_on_usb=False))['payload_mbps'], 2.304)

    def test_every_direction_has_its_own_rate(self):
        found = engine.usb_bandwidth(make(capture_samplerate=96000, resampler='Fast'))
        self.assertAlmostEqual(found['payload_mbps'], 2 * 24 * (0.096 + 0.048))
        self.assertEqual(found['packet_bytes'], 6 * 12)

    def test_the_packet_limit_counts(self):
        # 8.467 Mbit/s would fit, but 1080 bytes do not fit into one frame.
        report = audit(usb_mode='usb1_full_speed', samplerate=88200, capture_on_usb=False, playback_channels=4,
                       bit_depth=24)
        self.assertLess(report['usb']['used_pct'], 100)
        self.assertEqual(self.severity(report, 'USB_BANDWIDTH_EXCEEDED'), 'FAIL')

    def test_nearly_full_warns(self):
        report = audit(usb_mode='usb1_full_speed', capture_channels=4, playback_channels=2)
        self.assertEqual(self.severity(report, 'USB_BANDWIDTH_HIGH'), 'WARN')

    def test_high_speed_can_be_full_too(self):
        report = audit(samplerate=192000, capture_channels=32, playback_channels=32, bit_depth=32)
        self.assertEqual(self.severity(report, 'USB_BANDWIDTH_EXCEEDED'), 'FAIL')

    def test_the_report_names_the_usable_payload(self):
        found = engine.usb_bandwidth(make(usb_mode='usb1_full_speed'))
        self.assertEqual((found['raw_mbps'], found['usable_mbps']), (12, 8.5))


def check_usb(self, mode, rate, bits):
    found = engine.usb_bandwidth(make(usb_mode=mode, samplerate=rate, bit_depth=bits))
    self.assertAlmostEqual(found['payload_mbps'], 4 * bits * rate / 1e6, 6)
    usable = {'usb1_full_speed': 8.5, 'usb2_high_speed': 300}[mode]
    self.assertAlmostEqual(found['used_pct'], 4 * bits * rate / 1e4 / usable, 3)
    report = audit(usb_mode=mode, samplerate=rate, bit_depth=bits)
    self.assertEqual('USB_BANDWIDTH_EXCEEDED' in codes(report, 'FAIL'), 4 * bits * rate / 1e6 > usable)


cases(UsbTests, 'payload', {f'{mode}_{rate}_{bits}': (check_usb, mode, rate, bits) for mode in engine.USB_MODES
                            for rate in RATES for bits in (16, 24, 32)})


# ---- lip-sync ------------------------------------------------------------------------------------
class LipsyncTests(Case):
    TOTAL = engine.latency_breakdown(BASE)['total_ms']

    def test_not_judged_without_a_budget(self):
        self.assertFalse([code for code in codes(audit()) if code.startswith('LIPSYNC')])


def check_budget(self, share, code, severity):
    report = audit(latency_budget_ms=self.TOTAL * share)
    self.assertEqual(self.severity(report, code), severity)


cases(LipsyncTests, 'budget', {
    'exceeded': (check_budget, 0.5, 'LIPSYNC_LATENCY_EXCEEDED', 'FAIL'),
    'just_exceeded': (check_budget, 0.9999, 'LIPSYNC_LATENCY_EXCEEDED', 'FAIL'),
    'exact': (check_budget, 1.0, 'LIPSYNC_LATENCY_WARN', 'WARN'),
    'close': (check_budget, 1.17, 'LIPSYNC_LATENCY_WARN', 'WARN'),
    'enough': (check_budget, 1.18, 'LIPSYNC_LATENCY_OK', 'PASS'),
    'plenty': (check_budget, 5.0, 'LIPSYNC_LATENCY_OK', 'PASS')})


# ---- safety --------------------------------------------------------------------------------------
class SafetyTests(Case):
    def test_bounds_are_those_of_the_runtime(self):
        self.assertEqual(engine.LIMITER_DBFS, audio_device.LIMITER_DB)
        self.assertEqual(engine.DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'])
        self.assertEqual(engine.PLAY_CAP_MIN, 240)

    def test_a_forgotten_limiter_fails(self):
        values = {name: value for name, value in BASE.items() if name != 'limiter_dbfs'}
        report = engine.audit_profile(values)
        self.assertEqual(self.severity(report, 'LIMITER_MISSING'), 'FAIL')

    def test_defaults_are_the_safe_ones(self):
        profile = make()
        self.assertEqual((profile.restart_policy, profile.fallback_output, profile.play_cap_min), ('no', 'none', 240))

    def test_restart_and_fallback_are_two_findings(self):
        report = audit(restart_policy='always', fallback_output='hdmi')
        self.assertEqual([item['code'] for item in report['findings'] if item['severity'] == 'FAIL'],
                         ['UNSAFE_DAC_FALLBACK_FORBIDDEN'] * 2)

    def test_capital_letters_are_no_other_policy(self):
        self.assertTrue(audit(restart_policy='No', fallback_output='None')['ok'])

    def test_one_boost_among_cuts_fails(self):
        self.assertIn('EQ_BOOST_FORBIDDEN', codes(audit(eq_filters=[CUT, {**CUT, 'gain_db': 0.01}, CUT])))

    def test_a_resonant_shelf_boosts(self):
        """The refused shelf really boosts, and the allowed one does not."""
        for kind in ('Lowshelf', 'Highshelf'):
            for q, good in ((0.7, True), (0.7071, True), (0.8, False), (4, False)):
                report = audit(eq_filters=[{'type': kind, 'freq_hz': 1000, 'q': q, 'gain_db': -6}])
                self.assertEqual('EQ_BOOST_FORBIDDEN' not in codes(report), good)
                (b0, b1, b2), (a0, a1, a2) = engine.biquad_coefficients(kind, 1000, q, -6, 48000)
                turns = [cmath.exp(-2j * math.pi * 10 ** (step / 200) / 48000) for step in range(200, 860)]
                peak = max(abs((b0 + z * (b1 + z * b2)) / (a0 + z * (a1 + z * a2))) for z in turns)
                self.assertEqual(20 * math.log10(peak) < 0.001, good, (kind, q))

    def test_no_configuration_for_an_unsafe_chain(self):
        for values in ({'limiter_dbfs': None}, {'limiter_dbfs': 0}, {'restart_policy': 'always'},
                       {'eq_filters': [{**CUT, 'gain_db': 1}]}, {'output_delays_ms': [21]}, {'play_cap_min': 241}):
            self.refused(lambda: engine.camilladsp_config({**BASE, **values}), code='unsafe_profile')
            report = engine.emit_yaml({**BASE, **values})
            self.assertEqual((report['ok'], report['yaml'], report['config']), (False, None, None))

    def test_the_tuner_does_not_hide_an_unsafe_chain(self):
        report = engine.tune_profile({**BASE, 'fallback_output': 'hdmi', 'limiter_dbfs': None})
        self.assertFalse(report['ok'])
        self.assertLessEqual({'UNSAFE_DAC_FALLBACK_FORBIDDEN', 'LIMITER_MISSING'}, codes(report, 'FAIL'))
        self.assertEqual(report['tuned_profile']['fallback_output'], 'hdmi')


def check_bound(self, values, code):
    report = audit(**values)
    if code is None:
        self.assertEqual(self.severity(report, 'SAFETY_BOUNDS_OK'), 'PASS')
        self.assertTrue(report['ok'])
    else:
        self.assertEqual((self.severity(report, code), report['status'], report['ok']), ('FAIL', 'FAIL', False))
        self.assertNotIn('SAFETY_BOUNDS_OK', codes(report))


def bounds(field, wrap, code, good, bad):
    return {f'{field}_{str(value).replace("-", "minus_")}': (check_bound, {field: wrap(value)}, wanted)
            for values, wanted in ((good, None), (bad, code)) for value in values}


cases(SafetyTests, 'bound', {
    **bounds('limiter_dbfs', float, 'LIMITER_OUT_OF_BOUNDS', (-12.0, -6.0, -0.5, -0.1),
             (-12.01, -100.0, -0.09, 0.0, 3.0)),
    **bounds('play_cap_min', float, 'PLAY_CAP_OUT_OF_BOUNDS', (0.5, 30.0, 240.0), (0.0, -1.0, 240.01, 1440.0)),
    **bounds('output_delays_ms', lambda value: [0, value], 'DELAY_OUT_OF_BOUNDS', (0.0, 0.01, 10.0, 20.0),
             (-0.01, -5.0, 20.01, 500.0)),
    **bounds('eq_filters', lambda value: [{**CUT, 'gain_db': value}], 'EQ_BOOST_FORBIDDEN', (0.0, -0.1, -24.0, -60.0),
             (0.001, 1.0, 12.0, 200.0)),
    **bounds('restart_policy', str, 'UNSAFE_DAC_FALLBACK_FORBIDDEN', ('no',),
             ('always', 'on-failure', 'on-abnormal', 'on-abort', 'unless-stopped', 'maybe')),
    **bounds('fallback_output', str, 'UNSAFE_DAC_FALLBACK_FORBIDDEN', ('none',),
             ('hdmi', 'headphones', 'analog', 'default', 'auto', 'any'))})


TINY = 5e-324                               # the smallest float above 0
cases(SafetyTests, 'next_float', {
    'limiter_above': (check_bound, {'limiter_dbfs': math.nextafter(-0.1, 0)}, 'LIMITER_OUT_OF_BOUNDS'),
    'limiter_below': (check_bound, {'limiter_dbfs': math.nextafter(-12.0, -13)}, 'LIMITER_OUT_OF_BOUNDS'),
    'delay_above': (check_bound, {'output_delays_ms': [math.nextafter(20.0, 21)]}, 'DELAY_OUT_OF_BOUNDS'),
    'delay_below': (check_bound, {'output_delays_ms': [-TINY]}, 'DELAY_OUT_OF_BOUNDS'),
    'play_cap_above': (check_bound, {'play_cap_min': math.nextafter(240.0, 241)}, 'PLAY_CAP_OUT_OF_BOUNDS'),
    'play_cap_tiny': (check_bound, {'play_cap_min': TINY}, None),
    'boost_tiny': (check_bound, {'eq_filters': [{**CUT, 'gain_db': TINY}]}, 'EQ_BOOST_FORBIDDEN'),
    'boost_minus_zero': (check_bound, {'eq_filters': [{**CUT, 'gain_db': -0.0}]}, None)})


# ---- validation ----------------------------------------------------------------------------------
class ValidationTests(Case):
    def test_required_fields(self):
        for name in BASE:
            if name != 'limiter_dbfs':
                values = {key: value for key, value in BASE.items() if key != name}
                self.refused(lambda: engine.make_profile(values), name, 'required', code='missing_field')

    def test_unknown_field(self):
        self.refused(lambda: make(chunk_size=5), 'chunk_size', code='unknown_field')

    def test_unknown_eq_field(self):
        self.refused(lambda: make(eq_filters=[{**CUT, 'gain': 6}]), 'eq_filters[0]', code='unknown_field')

    def test_missing_eq_field(self):
        self.refused(lambda: make(eq_filters=[{'type': 'Peaking'}]), 'eq_filters[0].freq_hz', code='missing_field')

    def test_not_an_object(self):
        for value in (None, [], 'x', 3, True):
            self.refused(lambda: engine.make_profile(value), 'profile: must be an object')

    def test_the_dataclass_checks_itself(self):
        self.refused(lambda: engine.Profile(**{**BASE, 'chunksize': True}), 'chunksize:')
        self.refused(lambda: dataclasses.replace(make(), limiter_dbfs=math.nan), 'limiter_dbfs:')

    def test_round_trip(self):
        for name in engine.PRESETS:
            profile = engine.preset_profile(name)
            self.assertEqual(engine.make_profile(json.loads(json.dumps(profile.to_dict()))), profile)

    def test_choices(self):
        for name in ('host_cpu', 'usb_mode', 'clock_domains', 'layout'):
            for value in ('unknown', '', None, 1, True, [], {}):
                self.refused(lambda: make(**{name: value}), f'{name}:')

    def test_flags(self):
        for name in ('capture_on_usb', 'capture_clock_tunable', 'enable_rate_adjust'):
            for value in (0, 1, 'true', None):
                self.refused(lambda: make(**{name: value}), f'{name}: must be true or false')

    def test_texts(self):
        for name in ('restart_policy', 'fallback_output'):
            for value in (False, None, 0, '', 'a\nb', 'x' * 129):
                self.refused(lambda: make(**{name: value}), f'{name}:')

    def test_layout_needs_its_outputs(self):
        self.refused(lambda: make(layout='2.1', crossover_hz=80), 'playback_channels:')
        self.refused(lambda: make(layout='biamp', crossover_hz=2000, playback_channels=3), 'playback_channels:')

    def test_crossover(self):
        self.refused(lambda: make(layout='2.1', playback_channels=3), 'crossover_hz:', code='missing_field')
        self.refused(lambda: make(crossover_hz=80), 'no crossover')
        self.refused(lambda: make(layout='biamp', playback_channels=4, crossover_hz=799), 'crossover_hz:')

    def test_too_many(self):
        self.refused(lambda: make(output_delays_ms=[0, 0, 0]), 'output_delays_ms:')
        self.refused(lambda: make(eq_filters=[CUT] * 33), 'eq_filters:')

    def test_error_payload(self):
        self.assertEqual(engine.error_payload(engine.DacClockBufferError('a', 'b')), {'code': 'b', 'message': 'a'})

    def test_no_minus_zero(self):
        self.assertEqual(math.copysign(1, make(output_delays_ms=[-0.0]).output_delays_ms[0]), 1)


def check_refused(self, name, wrap, value):
    self.refused(lambda: make(**{name: wrap(value)}), name)


NUMERIC = {
    **{name: lambda value: value for name in (
        'samplerate', 'capture_samplerate', 'capture_channels', 'playback_channels', 'bit_depth', 'chunksize',
        'queuelimit', 'target_level', 'adjust_period', 'fir_taps', 'capture_periods', 'playback_period_frames',
        'limiter_dbfs', 'play_cap_min', 'latency_budget_ms')},
    'output_delays_ms': lambda value: [value],
    'eq_filters': lambda value: [{**CUT, 'gain_db': value}]}
cases(ValidationTests, 'not_a_number', {f'{name}_{kind}': (check_refused, name, wrap, value)
                                        for name, wrap in NUMERIC.items() for kind, value in NOT_NUMBERS.items()
                                        if kind in ('nan', 'inf', 'minus_inf', 'true', 'false', 'text', 'huge')})
cases(ValidationTests, 'out_of_range', {f'{name}_{value}'.replace('-', 'minus_'): (check_refused, name, NUMERIC[name],
                                                                                   value) for name, value in (
    ('samplerate', 22050), ('samplerate', 48000.0), ('capture_samplerate', 47999), ('capture_channels', 0),
    ('playback_channels', 65), ('bit_depth', 20), ('chunksize', 0), ('chunksize', -1024), ('chunksize', 1024.0),
    ('chunksize', 65537), ('queuelimit', 0), ('target_level', -1), ('adjust_period', 0), ('fir_taps', -1),
    ('capture_periods', 0), ('playback_period_frames', 8), ('latency_budget_ms', 0), ('latency_budget_ms', -5),
    ('eq_filters', -61))})


# ---- presets and reports -------------------------------------------------------------------------
class PresetTests(Case):
    def test_the_names(self):
        self.assertEqual(set(engine.PRESETS), {*PASSING, *FAILING})
        self.assertGreaterEqual(len(engine.PRESETS), 8)

    def test_the_list_is_a_copy(self):
        engine.list_presets()['umc1820_2_1_48k']['eq_filters'][0]['gain_db'] = 9
        self.assertLess(engine.PRESETS['umc1820_2_1_48k']['eq_filters'][0]['gain_db'], 0)

    def test_unknown(self):
        for value in ('unknown', '', None, 1, True, []):
            self.refused(lambda: engine.preset_profile(value), 'preset:')

    def test_the_fallback_example_has_no_other_failure(self):
        report = engine.audit_profile(engine.preset_profile('unsafe_fallback_fail'))
        self.assertEqual(codes(report, 'FAIL'), {'UNSAFE_DAC_FALLBACK_FORBIDDEN'})


def check_passing(self, name):
    report = engine.audit_profile(engine.preset_profile(name), name)
    self.assertEqual((report['status'], report['ok'], report['recommendations']), ('PASS', True, []))


def check_failing(self, name):
    report = engine.audit_profile(engine.preset_profile(name), name)
    self.assertEqual((report['status'], report['ok'], codes(report, 'FAIL')), ('FAIL', False, {FAILING[name]}))
    self.assertTrue(report['recommendations'])


def check_report(self, name):
    report = engine.audit_profile(engine.preset_profile(name), name)
    self.assertEqual((set(report), report['preset']), (AUDIT_KEYS, name))
    self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))
    text = json.dumps(report, allow_nan=False)
    self.assertEqual(json.loads(text), report)
    self.assertEqual(json.dumps(engine.audit_profile(engine.preset_profile(name), name)), text)
    self.assertNotIn('-0.0,', text)


cases(PresetTests, 'passes', {name: (check_passing, name) for name in PASSING})
cases(PresetTests, 'fails', {name: (check_failing, name) for name in FAILING})
cases(PresetTests, 'report', {name: (check_report, name) for name in engine.PRESETS})


# ---- tuner ---------------------------------------------------------------------------------------
class TunerTests(Case):
    def test_repairs_a_bad_chain(self):
        report = engine.tune_profile({**BASE, 'host_cpu': 'rpi4', 'chunksize': 100, 'target_level': 9999,
                                      'playback_periods': 1, 'capture_samplerate': 44100,
                                      'clock_domains': 'independent'})
        self.assertEqual((report['status_before'], report['status']), ('FAIL', 'PASS'))
        self.assertEqual(report['devices']['resampler'], {'type': 'AsyncSinc', 'profile': 'Balanced'})
        self.assertEqual((report['devices']['capture_samplerate'], report['devices']['enable_rate_adjust']),
                         (44100, True))

    def test_no_resampler_where_none_is_needed(self):
        found = engine.tune_profile({**BASE, 'resampler': 'Accurate'})['devices']
        self.assertEqual((found['resampler'], found['enable_rate_adjust']), (None, False))
        self.assertNotIn('capture_samplerate', found)

    def test_a_tunable_clock_needs_no_resampler(self):
        found = engine.tune_profile({**BASE, 'clock_domains': 'independent', 'capture_clock_tunable': True})['devices']
        self.assertEqual((found['resampler'], found['enable_rate_adjust']), (None, True))

    def test_a_shared_clock_with_two_rates_is_resampled_synchronously(self):
        found = engine.tune_profile({**BASE, 'capture_samplerate': 96000})['devices']
        self.assertEqual((found['resampler'], found['enable_rate_adjust']), ({'type': 'Synchronous'}, False))

    def test_a_stated_accurate_resampler_is_kept(self):
        found = engine.tune_profile({**BASE, **INDEPENDENT, 'resampler': 'Accurate'})['devices']
        self.assertEqual(found['resampler']['profile'], 'Accurate')

    def test_takes_a_lower_rate_only_if_needed(self):
        usb1 = {**BASE, 'usb_mode': 'usb1_full_speed'}
        self.assertEqual(engine.tune_profile({**usb1, 'samplerate': 48000})['devices']['samplerate'], 48000)
        self.assertEqual(engine.tune_profile({**usb1, 'samplerate': 96000})['devices']['samplerate'], 48000)
        self.assertEqual(engine.tune_profile({**usb1, 'samplerate': 88200, 'bit_depth': 32})
                         ['devices']['samplerate'], 44100)

    def test_no_rate_repairs_too_many_channels(self):
        report = tuned('usb1_bandwidth_overload_fail')
        self.assertEqual((report['ok'], report['devices']['samplerate']), (False, 48000))
        self.assertEqual(codes(report, 'FAIL'), {'USB_BANDWIDTH_EXCEEDED'})

    def test_an_impossible_budget_fails(self):
        report = engine.tune_profile({**BASE, 'latency_budget_ms': 0.5})
        self.assertIn('LIPSYNC_LATENCY_EXCEEDED', codes(report, 'FAIL'))

    def test_a_tight_budget_gives_smaller_buffers(self):
        totals = [engine.tune_profile({**BASE, 'latency_budget_ms': value})['total_ms'] for value in (20, 40, 200)]
        self.assertEqual(totals, sorted(totals))
        self.assertLess(totals[0], 20)

    def test_changes_are_the_differences(self):
        report = engine.tune_profile({**BASE, 'chunksize': 1000})
        self.assertIn({'field': 'chunksize', 'from': 1000, 'to': report['devices']['chunksize']}, report['changes'])
        self.assertEqual(engine.tune_profile(report['tuned_profile'])['changes'], [])

    def test_only_clock_and_buffer_settings_move(self):
        name = 'umc1820_2_1_48k'
        before, after = engine.preset_profile(name).to_dict(), tuned(name)['tuned_profile']
        moved = {key for key in before if before[key] != after[key]}
        self.assertLessEqual(moved, {'chunksize', 'queuelimit', 'target_level', 'adjust_period', 'capture_periods',
                                     'capture_period_frames', 'playback_periods', 'playback_period_frames'})


def check_tuned(self, name):
    report = tuned(name)
    found = report['devices']
    self.assertEqual(report['ok'], name in PASSING)
    self.assertLessEqual({'samplerate', 'chunksize', 'queuelimit', 'target_level', 'adjust_period',
                          'enable_rate_adjust', 'resampler'}, set(found))
    chunk = found['chunksize']
    self.assertEqual(chunk & (chunk - 1), 0)
    self.assertTrue(chunk <= found['target_level'] <= chunk * found['queuelimit'])
    self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)


def check_tuned_host(self, host, rate):
    report = engine.tune_profile({**BASE, 'host_cpu': host, 'samplerate': rate, 'capture_samplerate': rate,
                                  'clock_domains': 'independent'})
    self.assertEqual(report['status'], 'PASS', report['findings'])
    self.assertGreaterEqual(report['margin_ms'], engine.HOSTS[host].margin_ms)
    self.assertGreaterEqual(report['devices']['chunksize'], engine.minimum_chunksize(
        host, report['devices']['samplerate'], report['tuned_profile']['resampler']))


cases(TunerTests, 'preset', {name: (check_tuned, name) for name in engine.PRESETS})
cases(TunerTests, 'asrc', {f'{host}_{rate}': (check_tuned_host, host, rate) for host in HOSTS for rate in RATES})


# ---- YAML ----------------------------------------------------------------------------------------
class YamlTests(Case):
    def test_the_parser_of_this_test_is_strict(self):
        for text in ('a: 1\na: 2\n', 'a: no\n', 'a: b c\n', 'a:\n  b: 1\n    c: 2\n', 'a: NaN\n'):
            with self.assertRaises(ValueError, msg=text):
                parse_yaml(text)

    def test_texts_that_yaml_would_misread_are_quoted(self):
        for value in ('no', 'null', 'hw:A', 'a b', '1', '', 'x: y', '#', 'ä\n"'):
            config = {'key': value, 'more': [value]}
            self.assertEqual(parse_yaml(engine.render_yaml(config)), config)

    def test_blocks(self):
        config = {'a': {'b': [{'c': 1, 'd': {'e': None}}, {'c': 2.5}], 'f': [1, 2], 'g': [], 'h': True}}
        self.assertEqual(parse_yaml(engine.render_yaml(config)), config)

    def test_small_numbers_are_numbers_in_yaml_1_1_too(self):
        """1e-05 is a text there, because it has no decimal point."""
        text = engine.emit_yaml({**BASE, 'eq_filters': [{**CUT, 'gain_db': -1e-05}],
                                 'output_delays_ms': [1e-05, 1.5e-07]})['yaml']
        for wanted in ('gain: -1.0e-05\n', 'delay: 1.0e-05\n', 'delay: 1.5e-07\n'):
            self.assertIn(wanted, text)
        self.assertEqual(parse_yaml(text)['filters']['eq_1']['parameters']['gain'], -1e-05)

    def test_a_label_cannot_leave_its_comment(self):
        for value in ('x\nvolume_limit: 50', 'a\rb', 'a\u2028b', '', 'x' * 129, 3, True):
            for call in (engine.audit_profile, engine.tune_profile, engine.emit_yaml):
                self.refused(lambda: call(BASE, value), 'preset:')

    def test_random_chains(self):
        """Every chain gives strict JSON, and a configuration only if it cuts, has a limiter and passes the linter."""
        pick = random.Random(211)
        ok = refused = 0
        for _ in range(400):
            layout = pick.choice(list(engine.LAYOUTS))
            low, high = engine.CROSSOVER_HZ.get(layout, (None, None))
            chunk = pick.choice((64, 256, 1000, 1024, 4096))
            values = {
                'host_cpu': pick.choice(HOSTS), 'usb_mode': pick.choice(list(engine.USB_MODES)),
                'samplerate': pick.choice(RATES), 'capture_samplerate': pick.choice((None, *RATES)),
                'capture_channels': pick.randint(1, 4), 'playback_channels': pick.randint(4, 8),
                'bit_depth': pick.choice((16, 24, 32)), 'chunksize': chunk, 'capture_period_frames': chunk,
                'capture_periods': pick.randint(1, 4), 'playback_period_frames': chunk,
                'playback_periods': pick.randint(1, 5), 'queuelimit': pick.randint(1, 4),
                'clock_domains': pick.choice(engine.CLOCK_DOMAINS), 'enable_rate_adjust': pick.random() < 0.5,
                'resampler': pick.choice(list(engine.RESAMPLERS)), 'layout': layout,
                'crossover_hz': low and pick.uniform(low, high), 'limiter_dbfs': pick.uniform(-13, 0.2),
                'eq_filters': [{'type': pick.choice(engine.EQ_TYPES), 'freq_hz': pick.uniform(10, 20000),
                                'q': pick.uniform(0.1, 0.8), 'gain_db': pick.uniform(-24, 0.3)}
                               for _ in range(pick.randint(0, 4))],
                'output_delays_ms': [pick.uniform(-0.2, 20.2) for _ in range(pick.randint(0, 2))]}
            audited = engine.audit_profile(values)
            self.assertEqual(json.loads(json.dumps(audited, allow_nan=False)), audited)
            report = engine.emit_yaml(values)
            self.assertEqual(report['ok'], audited['ok'], report['refused_because'])
            if not report['ok']:
                refused += 1
                self.assertEqual((report['yaml'], report['config']), (None, None))
                continue
            ok += 1
            config = parse_yaml(report['yaml'])
            self.assertEqual(config, report['config'])
            self.assertEqual(lint(config, layout)['violations'], [])
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)
                self.assertTrue(0 <= item['parameters'].get('delay', 0) <= 20)
            self.assertTrue(-12 <= config['filters']['output_limiter']['parameters']['clip_limit'] <= -0.1)
        self.assertGreater(ok, 5)
        self.assertGreater(refused, 5)

    def test_fir_is_said_to_be_missing(self):
        text = engine.emit_yaml({**BASE, 'fir_taps': 1025})['yaml']
        self.assertIn('# NOT INCLUDED: the FIR filter of 1025 taps', text)

    def test_capture_rate_goes_with_the_resampler(self):
        self.assertNotIn('capture_samplerate', emitted('rpi4_usb1_stereo_48k')['config']['devices'])
        self.assertEqual(emitted('rpi3_spdif_44k1_to_48k')['config']['devices']['capture_samplerate'], 44100)

    def test_mono_sum_never_boosts(self):
        self.assertLessEqual(2 * 10 ** (engine.MONO_GAIN_DB / 20), 1)

    def test_mono_capture(self):
        report = engine.emit_yaml({**BASE, 'capture_channels': 1, 'playback_channels': 3, 'layout': '2.1',
                                   'crossover_hz': 80})
        self.assertEqual((report['ok'], report['dsp_linter_verdict']), (True, 'pass'))

    def test_delays_are_written(self):
        filters = emitted('umc1820_2_1_48k')['config']['filters']
        self.assertEqual(filters['delay_main_left']['parameters'], {'delay': 2.5, 'unit': 'ms', 'subsample': False})
        self.assertNotIn('delay_sub', filters)

    def test_tweeters_have_their_highpass(self):
        report = lint(emitted('umc1820_biamp_96k')['config'], 'biamp')
        self.assertEqual([item['highpass_hz'] for item in report['channels'][2:]], [2000, 2000])

    def test_a_failure_of_the_linter_is_a_refusal(self):
        with mock.patch.object(engine.dsp_linter, 'lint_dsp_config',
                               return_value={'verdict': 'fail', 'violations': ['bad']}):
            report = engine.emit_yaml(BASE)
        self.assertEqual((report['ok'], report['status'], report['yaml'], report['refused_because']),
                         (False, 'FAIL', None, ['DSP_LINT_FAILED: bad']))


def check_yaml(self, name, use_tuned):
    report = emitted(name, use_tuned)
    self.assertTrue(report['ok'], report['refused_because'])
    config = parse_yaml(report['yaml'])
    self.assertEqual(config, report['config'])
    self.assertEqual(list(config), ['devices', 'filters', 'mixers', 'pipeline'])
    found = lint(config, engine.PRESETS[name].get('layout', 'stereo'))
    self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))


def check_yaml_safety(self, name):
    config = emitted(name)['config']
    self.assertEqual(config['devices']['volume_limit'], 0)
    for item in config['filters'].values():
        self.assertLessEqual(item['parameters'].get('gain', 0), 0)
    last = config['pipeline'][-1]
    self.assertEqual((last['names'], last['channels']),
                     (['output_limiter'], list(range(config['devices']['playback']['channels']))))
    self.assertTrue(-12 <= config['filters']['output_limiter']['parameters']['clip_limit'] <= -0.1)
    self.assertEqual([config['devices'][side]['device'] for side in ('capture', 'playback')],
                     ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])
    text = emitted(name)['yaml']
    self.assertIn('Restart=no', text)
    self.assertIn('Play cap: 240 minutes', text)


def check_yaml_devices(self, name):
    wanted = tuned(name)['devices']
    found = emitted(name, True)['config']['devices']
    self.assertEqual({key: found[key] for key in wanted}, wanted)


def check_refusal(self, name, use_tuned):
    report = emitted(name, use_tuned)
    self.assertEqual((report['ok'], report['status'], report['yaml'], report['config']), (False, 'FAIL', None, None))
    self.assertTrue(any(FAILING[name] in text for text in report['refused_because']))


BOTH = {'as_stated': False, 'tuned': True}
cases(YamlTests, 'linted', {f'{name}_{word}': (check_yaml, name, value) for name in PASSING
                            for word, value in BOTH.items()})
cases(YamlTests, 'safety', {name: (check_yaml_safety, name) for name in PASSING})
cases(YamlTests, 'devices', {name: (check_yaml_devices, name) for name in PASSING})
cases(YamlTests, 'refused', {f'{name}_{word}': (check_refusal, name, value) for name in FAILING
                             for word, value in BOTH.items()})


# ---- command line --------------------------------------------------------------------------------
def run_main(*argv, stdin=b''):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch.object(engine.sys, 'stdin', mock.Mock(buffer=io.BytesIO(stdin))):
        try:
            code = engine.main([str(item) for item in argv])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def closed_pipe(*argv, error_too=False):
    """(exit status, stderr) with a stdout, or both, that nobody reads."""
    reader, writer = os.pipe()
    os.close(reader)
    try:
        done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.dac_clock_buffer_engine', *argv],
                              stdin=subprocess.DEVNULL, stdout=writer, stderr=writer if error_too else subprocess.PIPE,
                              text=True, cwd=ROOT, timeout=60)
    finally:
        os.close(writer)
    return done.returncode, done.stderr


class CommandLineTests(Case):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)

    def file(self, content):
        path = self.folder / f'{self.id()}.json'
        path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
        return path

    def bad(self, *argv, stdin=b'', part=''):
        """Status 2, nothing on stdout and one line on stderr; with --json the error on stdout as well."""
        code, out, err = run_main(*argv, stdin=stdin)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: ') and part in err, err)

    def test_input_file(self):
        code, out, err = run_main('audit', '--input', self.file(BASE), '--json')
        self.assertEqual((code, err, json.loads(out)), (0, '', engine.audit_profile(BASE)))

    def test_standard_input(self):
        code, out, _ = run_main('tune', '--input', '-', '--json', stdin=json.dumps(BASE).encode())
        self.assertEqual((code, json.loads(out)), (0, engine.tune_profile(BASE)))

    def test_input_that_fails(self):
        self.assertEqual(run_main('audit', '--input', self.file({**BASE, 'limiter_dbfs': 0}))[0], 1)

    def test_input_that_only_warns(self):
        code, out, _ = run_main('audit', '--input', self.file({**BASE, 'chunksize': 1000}))
        self.assertEqual(code, 0)
        self.assertIn('[WARN] NON_POWER_OF_TWO_CHUNKSIZE', out)

    def test_emit_from_input(self):
        code, out, _ = run_main('emit-yaml', '--input', self.file(BASE))
        self.assertEqual((code, lint(parse_yaml(out))['verdict']), (0, 'pass'))

    def test_a_refused_yaml_has_only_comments(self):
        code, out, err = run_main('emit-yaml', '--preset', 'unsafe_fallback_fail')
        self.assertEqual((code, err), (1, ''))
        self.assertTrue(all(line.startswith('#') for line in out.splitlines()))
        self.assertIn('UNSAFE_DAC_FALLBACK_FORBIDDEN', out)

    def test_emit_tuned(self):
        code, out, _ = run_main('emit-yaml', '--preset', 'umc1820_2_1_48k', '--tuned')
        self.assertEqual((code, out), (0, emitted('umc1820_2_1_48k', True)['yaml']))

    def test_presets(self):
        code, out, _ = run_main('presets')
        self.assertEqual((code, [name for name in engine.PRESETS if name not in out]), (0, []))

    def test_presets_json(self):
        code, out, _ = run_main('presets', '--json')
        self.assertEqual((code, json.loads(out)['presets']), (0, engine.PRESETS))

    def test_budget(self):
        code, out, _ = run_main('tune', '--preset', 'rpi4_usb1_stereo_48k', '--latency-budget-ms', '60', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['latency_budget_ms']), (0, 60))
        self.assertLess(report['total_ms'], 60)

    def test_budget_that_cannot_be_kept(self):
        self.assertEqual(run_main('tune', '--preset', 'rpi4_usb1_stereo_48k', '--latency-budget-ms', '1')[0], 1)

    def test_help(self):
        for argv in (('--help',), ('audit', '--help')):
            code, out, err = run_main(*argv)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('usage:', out)

    def test_help_into_a_stream(self):
        stream = io.StringIO()
        engine._parser().print_help(stream)
        self.assertIn('Exit status', stream.getvalue())

    def test_unknown_preset(self):
        self.bad('audit', '--preset', 'unknown', part='preset:')

    def test_json_error(self):
        code, out, err = run_main('audit', '--preset', 'unknown', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))

    def test_missing_file(self):
        self.bad('audit', '--input', self.folder / 'none.json', part='input:')

    def test_a_folder(self):
        self.bad('audit', '--input', self.folder, part='input:')

    def test_a_null_byte_in_the_path(self):
        self.bad('audit', '--input', 'a\0b', part='input:')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs a named pipe')
    def test_a_named_pipe_does_not_block(self):
        os.mkfifo(self.folder / 'pipe')
        self.bad('audit', '--input', self.folder / 'pipe', part='not a regular file')

    def test_size_limit(self):
        text = json.dumps(BASE).encode()
        exact = text + b' ' * (256 * 1024 - len(text))
        self.assertEqual(run_main('audit', '--input', self.file(exact))[0], 0)
        self.bad('audit', '--input', self.file(exact + b' '), part='larger than')
        self.bad('audit', '--input', '-', stdin=exact + b' ', part='larger than')

    def test_depth_limit(self):
        self.assertEqual(engine.parse_json(b'[' * 20 + b']' * 20), json.loads('[' * 20 + ']' * 20))
        for data in (b'[' * 21 + b']' * 21, b'{"a":' * 21 + b'1' + b'}' * 21, b'[' * 200000):
            self.bad('audit', '--input', self.file(data), part='nested deeper')

    def test_brackets_in_texts_are_no_depth(self):
        self.assertEqual(engine.parse_json(json.dumps(['["\\' * 30]).encode()), ['["\\' * 30])

    def test_a_closed_stdout(self):
        """Python sets sys.stdout to None then."""
        for name, code in (('umc1820_2_1_48k', 0), ('unsafe_fallback_fail', 1)):
            with mock.patch.object(engine.sys, 'stdout', None):
                self.assertEqual(engine.main(['audit', '--preset', name]), code)

    def test_as_a_module(self):
        done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.dac_clock_buffer_engine', 'audit', '--preset',
                               'usb1_bandwidth_overload_fail'], capture_output=True, text=True, cwd=ROOT, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertIn('USB_BANDWIDTH_EXCEEDED', done.stdout)

    def test_broken_pipe_while_printing(self):
        def broken(*_, file=None, **__):
            if file is None:                        # and not for the error on stderr
                raise BrokenPipeError

        for argv, code in ((('audit', '--preset', 'umc1820_2_1_48k'), 0), (('audit', '--all'), 1), (('presets',), 0),
                           (('audit', '--preset', 'unknown', '--json'), 2)):
            with open(os.devnull, 'w') as target, mock.patch.object(engine.sys, 'stdout', target), \
                    mock.patch.object(engine, 'print', broken, create=True):
                self.assertEqual(engine.main(list(argv)), code)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_a_full_disk_is_no_verdict(self):
        for name in ('umc1820_2_1_48k', 'unsafe_fallback_fail'):
            with open('/dev/full', 'w') as full:
                done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.dac_clock_buffer_engine', 'emit-yaml',
                                       '--preset', name], stdout=full, stderr=subprocess.PIPE, text=True, cwd=ROOT,
                                      timeout=60)
            self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1), done.stderr)
            self.assertTrue(done.stderr.startswith('error: output: '), done.stderr)

    def test_a_closed_stderr_does_not_send_errors_to_stdout(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(engine.sys, 'stderr', None):
            self.assertEqual(engine.main(['emit-yaml', '--preset', 'unknown']), 2)
        self.assertEqual(out.getvalue(), '')

    @unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
    def test_an_error_without_any_reader(self):
        self.assertEqual(closed_pipe('audit', '--preset', 'unknown', error_too=True)[0], 2)


def check_command(self, action, name, as_json):
    code, out, err = run_main(action, '--preset', name, *(['--json'] if as_json else []))
    self.assertEqual((code, err), (0 if name in PASSING else 1, ''))
    if as_json:
        report = json.loads(out)
        self.assertEqual((report['ok'], report['preset']), (name in PASSING, name))
    else:
        self.assertIn(name if name in PASSING else FAILING[name], out)


def check_all(self, action, as_json):
    code, out, err = run_main(action, '--all', *(['--json'] if as_json else []))
    self.assertEqual((code, err), (1, ''))
    if as_json:
        report = json.loads(out)
        self.assertEqual((report['status'], [item['preset'] for item in report['reports']]),
                         ('FAIL', list(engine.PRESETS)))
        self.assertEqual(run_main(action, '--all', '--json')[1], out)
    else:
        self.assertIn('Summary:', out)


def check_usage(self, argv):
    self.bad(*argv)


def check_input(self, data, part):
    self.bad('audit', '--input', self.file(data), part=part)


def check_pipe(self, argv, code):
    self.assertEqual(closed_pipe(*argv), (code, ''))


def raw(name, literal):
    """BASE as JSON with one value written as it is."""
    values = {key: value for key, value in BASE.items() if key != name}
    return (json.dumps(values)[:-1] + f', "{name}": {literal}}}').encode()


cases(CommandLineTests, 'run', {f'{action}_{name}_{"json" if as_json else "text"}': (
                                    check_command, action, name, as_json)
                                for action in ('audit', 'tune', 'emit-yaml') for name in (
    'umc1820_2_1_48k', 'n100_low_latency_tv', *FAILING) for as_json in (False, True)})
cases(CommandLineTests, 'all', {f'{action}_{"json" if as_json else "text"}': (check_all, action, as_json)
                                for action in ('audit', 'tune') for as_json in (False, True)})
cases(CommandLineTests, 'usage', {
    'no_command': (check_usage, ()), 'unknown_command': (check_usage, ('play',)),
    'nothing_to_audit': (check_usage, ('audit',)), 'nothing_to_tune': (check_usage, ('tune',)),
    'nothing_to_emit': (check_usage, ('emit-yaml',)), 'emit_all': (check_usage, ('emit-yaml', '--all')),
    'two_sources': (check_usage, ('audit', '--all', '--preset', 'umc1820_2_1_48k')),
    'preset_and_input': (check_usage, ('audit', '--input', '-', '--preset', 'umc1820_2_1_48k')),
    'unknown_option': (check_usage, ('audit', '--all', '--loud')),
    'shortened_option': (check_usage, ('audit', '--pre', 'umc1820_2_1_48k')),
    **{f'budget_{index}': (check_usage, ('tune', '--all', f'--latency-budget-ms={value}'))
       for index, value in enumerate(('nan', 'inf', '-inf', 'True', '0', '-3', '1e999', 'x', ''))}})
cases(CommandLineTests, 'input', {
    'nan': (check_input, raw('limiter_dbfs', 'NaN'), 'NaN'),
    'infinity': (check_input, raw('limiter_dbfs', 'Infinity'), 'Infinity'),
    'minus_infinity': (check_input, raw('play_cap_min', '-Infinity'), '-Infinity'),
    'overflow': (check_input, raw('play_cap_min', '1e999'), 'play_cap_min:'),
    'true': (check_input, raw('chunksize', 'true'), 'chunksize:'),
    'false': (check_input, raw('limiter_dbfs', 'false'), 'limiter_dbfs:'),
    'huge': (check_input, raw('play_cap_min', '1' + '0' * 400), 'play_cap_min:'),
    'too_many_digits': (check_input, raw('chunksize', '1' * 5000), 'not valid JSON'),
    'twice': (check_input, json.dumps(BASE).encode()[:-1] + b', "limiter_dbfs": -3}', 'twice'),
    'empty': (check_input, b'', 'not valid JSON'), 'text': (check_input, b'devices:', 'not valid JSON'),
    'cut_off': (check_input, b'{"a": ', 'not valid JSON'), 'not_utf8': (check_input, b'"\xff"', 'not valid JSON'),
    'list': (check_input, b'[]', 'must be an object'), 'unknown_field': (check_input, raw('volume', '3'), 'volume')})
if os.name == 'posix':
    cases(CommandLineTests, 'reader_that_left', {
        'audit_pass': (check_pipe, ('audit', '--preset', 'umc1820_2_1_48k'), 0),
        'audit_pass_json': (check_pipe, ('audit', '--preset', 'umc1820_2_1_48k', '--json'), 0),
        'audit_fail': (check_pipe, ('audit', '--preset', 'unsafe_fallback_fail'), 1),
        'audit_all_json': (check_pipe, ('audit', '--all', '--json'), 1),
        'tune_pass': (check_pipe, ('tune', '--preset', 'rpi4_usb1_stereo_48k'), 0),
        'tune_fail': (check_pipe, ('tune', '--preset', 'usb1_bandwidth_overload_fail'), 1),
        'emit_pass': (check_pipe, ('emit-yaml', '--preset', 'rpi4_usb1_stereo_48k'), 0),
        'emit_fail': (check_pipe, ('emit-yaml', '--preset', 'unsafe_fallback_fail'), 1),
        'invalid_json': (check_pipe, ('audit', '--preset', 'unknown', '--json'), 2),
        'presets': (check_pipe, ('presets',), 0), 'help': (check_pipe, ('--help',), 0)})


class GuideTests(Case):
    """docs/dac-clock-buffer-engine.md says what the engine does."""
    TEXT = GUIDE.read_text(encoding='utf-8')

    def test_outputs_are_verbatim(self):
        """Every command that is followed by an output prints exactly that, with that exit status."""
        found = re.findall(r'```sh\npython3 -m garage_audio\.dac_clock_buffer_engine ([^\n]*); echo "exit \$\?"\n```\n+'
                           r'```(?:text|yaml)\n(.*?)```', self.TEXT, re.S)
        self.assertGreaterEqual(len(found), 5)
        profile = re.search(r'```json\n(.*?)```', self.TEXT, re.S)[1].encode()
        for command, wanted in found:
            command, _, source = command.partition(' < ')
            code, out, err = run_main(*shlex.split(command), stdin=profile if source else b'')
            self.assertEqual(f'{err}{out}exit {code}\n', wanted, command)

    def test_every_code_and_field_is_documented(self):
        found = set(re.findall(r"'([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)'", MODULE.read_text(encoding='utf-8')))
        self.assertGreaterEqual(found, {
            'XRUN_RISK_HIGH', 'XRUN_MARGIN_LOW', 'ASRC_RATE_MISMATCH', 'USB_BANDWIDTH_EXCEEDED', 'LIPSYNC_LATENCY_WARN',
            'LIPSYNC_LATENCY_EXCEEDED', 'NON_POWER_OF_TWO_CHUNKSIZE', 'PERIOD_RATIO_WARN',
            'UNSAFE_DAC_FALLBACK_FORBIDDEN'})
        names = {*found, *(field.name for field in dataclasses.fields(engine.Profile)), *engine.PRESETS, *AUDIT_KEYS}
        self.assertEqual({name for name in names if f'`{name}`' not in self.TEXT}, set())


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')

    def test_only_the_standard_library(self):
        for node in ast.walk(ast.parse(self.TEXT)):
            names = ([item.name for item in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) and not node.level and node.module else [])
            for name in names:
                self.assertIn(name.split('.')[0], sys.stdlib_module_names)

    def test_no_network_no_processes_no_environment(self):
        for word in ('subprocess', 'socket', 'environ', 'getenv', 'os.system', 'urllib'):
            self.assertNotIn(word, self.TEXT)

    def test_public_names_have_docstrings(self):
        for node in ast.parse(self.TEXT).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_lines_are_short_enough(self):
        self.assertEqual([number for number, line in enumerate(self.TEXT.splitlines(), 1) if len(line) > 120], [])

    def test_the_synthetic_runner_has_this_suite_once(self):
        runner = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertEqual(runner.count("'dac_clock_buffer_engine.py',"), 1)


if __name__ == '__main__':
    unittest.main()
