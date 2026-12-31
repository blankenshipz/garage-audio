"""The zone mixer: matrix validation, summing, priority events, safety checks, CamillaDSP output, presets and command.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Expected numbers are worked
out here, not taken from the module, and compiled graphs are also judged by dsp_linter. Run it with
PYTHONPATH=. python3 -B tests/zone_mixer.py.
"""
import ast
import contextlib
import copy
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config, audio_device, audio_measure, dsp_linter
from garage_audio import zone_mixer as zm
from garage_audio.capability_registry import PLAY_CAP_SECONDS

MODULE = ROOT / 'garage_audio/zone_mixer.py'
NAN, INF = math.nan, math.inf
GOOD = ('workshop-3zone', 'intercom-ducking-rig', 'biamp-shop-sub-headphones', 'measurement-sweep-override')
BAD = {'fail-dac-channel-collision': {'DAC_CHANNEL_COLLISION'}, 'fail-mic-feedback-loop': {'MIC_FEEDBACK_LOOP'},
       'fail-unprotected-tweeter': {'TWEETER_UNPROTECTED'},
       'fail-positive-gain-bad-limiter': {'POSITIVE_SEND_GAIN', 'LIMITER_OUT_OF_RANGE'}}
DUCKING = ('intercom', 'intercom_announce', 'doorbell', 'phone_call')
EVENTS = ('normal', *DUCKING, 'measurement_sweep', 'direct_identify')
NOT_NUMBERS = {'true': True, 'false': False, 'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'text': '-3', 'none': None,
               'list': [-3], 'dict': {}, 'complex': 1j, 'huge_int': 10 ** 400}


def cases(table):
    """One test method for each entry of {name: arguments}, so that each counts and fails on its own."""
    def mark(function):
        function.cases = table if isinstance(table, dict) else {str(item): (item,) for item in table}
        return function
    return mark


def expand(cls):
    for name, function in list(vars(cls).items()):
        table = getattr(function, 'cases', None)
        if table is None:
            continue
        delattr(cls, name)
        for key, args in table.items():
            def method(self, function=function, args=args):
                function(self, *args)
            full = f"{name}__{re.sub(r'[^A-Za-z0-9]+', '_', key)}"
            if hasattr(cls, full):
                raise AssertionError(f'{full} is there twice')
            method.__name__ = full
            setattr(cls, full, method)
    return cls


def source(name='music', kind='spotify', capture=(0, 1), **more):
    return {'id': name, 'kind': kind, 'capture_channels': list(capture), **more}


def zone(name='shop', dac=(0, 1), role='fullrange', **more):
    return {'id': name, 'name': name.title(), 'role': role, 'dac_channels': list(dac), **more}


def send(source_id='music', zone_id='shop', gain=0.0, **more):
    return {'source_id': source_id, 'zone_id': zone_id, 'gain_db': gain, **more}


def matrix(sources=None, zones=None, sends=None, **more):
    return {'name': 'Test', 'sources': [source()] if sources is None else sources,
            'zones': [zone()] if zones is None else zones, 'sends': [send()] if sends is None else sends, **more}


def crowd(count, mode='coherent', gain=0.0, **more):
    """``count`` mono music sources in one mono zone."""
    return matrix([source(f's{i}', capture=[i]) for i in range(max(count, 1))], [zone(dac=[0], **more)],
                  [send(f's{i}', gain=gain) for i in range(count)], summing_mode=mode)


def announce(**more):
    """Music and an intercom in a zone that ducks and in one that does not."""
    return matrix([source(), source('mic', 'intercom', [2])], [zone(**more), zone('yard', [2, 3], duck_subscribe=False)],
                  [send(), send(zone_id='yard'), send('mic')])


def override():
    """Two music sources, a sweep and an identify source in two zones."""
    return matrix([source(), source('more', 'airplay', [2, 3]), source('sweep', 'measurement_sweep', [4]),
                   source('tone', 'direct_identify', [5])], [zone(), zone('bench', [2, 3])],
                  [send(), send('more'), send(zone_id='bench'), send('sweep'), send('sweep', 'bench'),
                   send('tone', 'bench')])


def tweeter(**more):
    return matrix(zones=[zone(role='tweeter', **more)])


def ported(**more):
    return matrix(zones=[zone(dac=[0], role='subwoofer', **{'ported': True, **more})])


def linear(gain_db):
    return 10 ** (gain_db / 20)


def fails(report):
    return {item.code for item in report.findings if item.severity == 'FAIL'}


def warnings(report):
    return {item.code for item in report.findings if item.severity == 'WARN'}


def gains(value):
    """Every number under a key that states a gain or a ceiling in a CamillaDSP configuration."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ('gain', 'clip_limit', 'volume_limit'):
                yield item
            yield from gains(item)
    elif isinstance(value, list):
        for item in value:
            yield from gains(item)


def read_yaml(text):
    """Parse the block-style YAML that the module writes. Independent of its writer, and strict."""
    lines = []
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        body = line.lstrip(' ')
        indent = len(line) - len(body)
        while body.startswith('- '):        # a list entry becomes a line with only a dash and its content
            lines.append((indent, '-'))
            body, indent = body[2:], indent + 2
        lines.append((indent, body))

    def scalar(word):
        if word.startswith('"') or word in ('{}', '[]'):
            return json.loads(word)
        if word in ('true', 'false', 'null'):
            return {'true': True, 'false': False, 'null': None}[word]
        if re.fullmatch(r'-?\d+', word):
            return int(word)
        if re.fullmatch(r'-?\d+\.\d+', word):
            return float(word)
        if not re.fullmatch(r'[A-Za-z0-9][\w-]*', word):
            raise AssertionError(f'unexpected plain text {word!r}')
        return word

    def block(at, indent):
        if lines[at][1] == '-':
            found = []
            while at < len(lines) and lines[at] == (indent, '-'):
                item, at = block(at + 1, indent + 2)
                found.append(item)
            return found, at
        if not re.match(r'[\w-]+:( |$)', lines[at][1]):
            return scalar(lines[at][1]), at + 1
        found = {}
        while at < len(lines) and lines[at][0] == indent and lines[at][1] != '-':
            key, _, rest = lines[at][1].partition(':')
            if key in found:
                raise AssertionError(f'{key} is there twice')
            if rest:
                found[key], at = scalar(rest[1:]), at + 1
            else:
                found[key], at = block(at + 1, indent + 2)
        return found, at

    value, at = block(0, 0)
    if at != len(lines):
        raise AssertionError(f'cannot read {lines[at]}')
    return value


class Case(unittest.TestCase):
    maxDiff = None

    def refused(self, value, start=None, event='normal', target=None):
        with self.assertRaises(zm.ZoneMixerError) as caught:
            zm.evaluate_routing(value, event, target)
        self.assertNotIn('\n', caught.exception.message)
        if start is not None:
            self.assertTrue(caught.exception.message.startswith(start), caught.exception.message)
        return caught.exception

    def run_main(self, *args, stdin=''):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch('sys.stdin', io.StringIO(stdin)):
            try:
                code = zm.main(list(args))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def one_error(self, result, code=2):
        self.assertEqual(result[0], code, result)
        self.assertEqual(result[2].count('\n'), 1, result[2])
        self.assertTrue(result[2].startswith('error: '), result[2])


@expand
class SummingTests(Case):
    COUNTS = {f'{mode}_{k}': (k, mode, 20 if mode == 'coherent' else 10)
              for mode in ('coherent', 'uncorrelated') for k in (0, 1, 2, 3, 4, 8)}

    @cases(COUNTS)
    def test_formula(self, k, mode, factor):
        wanted = -factor * math.log10(k) if k > 1 else 0.0
        self.assertAlmostEqual(zm.summing_headroom_db(k, mode), wanted, places=12)

    @cases(COUNTS)
    def test_in_a_zone(self, k, mode, factor):
        state = zm.evaluate_routing(crowd(k, mode)).zone('shop')
        self.assertEqual((state.active_source_count, state.summing_mode), (k, mode))
        wanted = -factor * math.log10(k) if k > 1 else 0.0
        self.assertAlmostEqual(state.summing_db, wanted, places=9)
        for route in state.routes:
            self.assertAlmostEqual(route.gain_db, wanted, places=9)

    @cases([1, 2, 3, 4, 5, 6, 7, 8, 13, 32])
    def test_a_compiled_coherent_sum_stays_at_full_scale(self, k):
        row, = zm.compile_camilladsp(crowd(k))['mixers']['route']['mapping']
        total = sum(linear(item['gain']) for item in row['sources'])
        self.assertLessEqual(total, 1 + 1e-12)
        self.assertGreater(total, 1 - 1e-5)

    @cases([2, 3, 4, 8])
    def test_uncorrelated_warns_with_the_peak(self, k):
        report = zm.evaluate_routing(crowd(k, 'uncorrelated'))
        self.assertEqual((report.verdict, warnings(report)), ('WARN', {'UNCORRELATED_OVERS'}))
        self.assertAlmostEqual(report.zone('shop').bus_peak_dbfs, 10 * math.log10(k), places=5)

    def test_uncorrelated_with_low_sends_passes_with_a_note(self):
        report = zm.evaluate_routing(crowd(4, 'uncorrelated', -7.0))
        self.assertEqual(report.verdict, 'PASS')
        self.assertIn('UNCORRELATED_HEADROOM_OK', {item.code for item in report.findings})

    def test_uncorrelated_with_one_source_says_nothing(self):
        self.assertNotIn('headroom', {item.category for item in zm.evaluate_routing(crowd(1, 'uncorrelated')).findings})

    def test_a_muted_source_does_not_count(self):
        value = crowd(3)
        value['sources'][0]['muted'] = True
        self.assertAlmostEqual(zm.evaluate_routing(value).zone('shop').summing_db, -20 * math.log10(2))

    def test_a_muted_send_does_not_count(self):
        value = crowd(3)
        value['sends'][0]['muted'] = value['sends'][1]['muted'] = True
        self.assertEqual(zm.evaluate_routing(value).zone('shop').summing_db, 0.0)

    def test_zones_count_on_their_own(self):
        report = zm.evaluate_routing(zm.get_preset('workshop-3zone'))
        self.assertEqual([state.active_source_count for state in report.zones], [3, 2, 1])

    def test_idle_special_sources_do_not_count(self):
        self.assertEqual(zm.evaluate_routing(announce()).zone('shop').summing_db, 0.0)

    def test_coherent_is_the_default(self):
        self.assertEqual(zm.matrix_from_dict(matrix()).summing_mode, 'coherent')

    @cases({'bool': (True,), 'negative': (-1,), 'float': (2.0,), 'none': (None,)})
    def test_bad_count(self, value):
        with self.assertRaises(zm.ZoneMixerError):
            zm.summing_headroom_db(value)

    def test_bad_mode(self):
        with self.assertRaises(zm.ZoneMixerError):
            zm.summing_headroom_db(2, 'loud')


@expand
class ChannelMapTests(Case):
    def ways(self, capture, dac, role='fullrange', **more):
        value = matrix([source(capture=capture)], [zone(dac=dac, role=role, **more)])
        return [(way['dac_channel'], way['capture_channel'], round(way['gain_db'], 2))
                for way in zm.evaluate_routing(value).zone('shop').routes[0].channel_map]

    @cases({
        'stereo_to_stereo': ((0, 1), (4, 5), 'fullrange', [(4, 0, 0), (5, 1, 0)]),
        'mono_to_stereo': ((3,), (4, 5), 'fullrange', [(4, 3, 0), (5, 3, 0)]),
        'stereo_to_mono': ((0, 1), (4,), 'fullrange', [(4, 0, -6.02), (4, 1, -6.02)]),
        'mono_to_mono': ((3,), (4,), 'fullrange', [(4, 3, 0)]),
        'stereo_to_2_1': ((0, 1), (0, 1, 2), 'fullrange', [(0, 0, 0), (1, 1, 0), (2, 0, -6.02), (2, 1, -6.02)]),
        'stereo_to_four': ((0, 1), (0, 1, 2, 3), 'headphone', [(0, 0, 0), (1, 1, 0), (2, 0, 0), (3, 1, 0)]),
        'stereo_to_two_subs': ((0, 1), (4, 5), 'subwoofer',
                               [(4, 0, -6.02), (4, 1, -6.02), (5, 0, -6.02), (5, 1, -6.02)]),
        'order_is_kept': ((1, 0), (5, 4), 'fullrange', [(5, 1, 0), (4, 0, 0)])})
    def test_ways(self, capture, dac, role, wanted):
        self.assertEqual(self.ways(capture, dac, role), wanted)

    def test_total_channels_are_inferred(self):
        self.assertEqual(zm.matrix_from_dict(matrix(zones=[zone(dac=[2, 9])])).dac_total_channels, 10)

    def test_total_channels_can_be_larger(self):
        self.assertEqual(zm.compile_camilladsp(matrix(dac_total_channels=12))['devices']['playback']['channels'], 12)

    def test_total_channels_cannot_be_smaller(self):
        self.refused(matrix(zones=[zone(dac=[7])], dac_total_channels=7), 'dac_total_channels:')


@expand
class IdentifyTests(Case):
    @cases([0, 1, 2, 3])
    def test_only_the_target_plays(self, channel):
        report = zm.evaluate_routing(override(), 'direct_identify', channel)
        self.assertEqual((report.target_channel, report.active_channels), (channel, (channel,)))
        self.assertEqual({route.source_id for state in report.zones for route in state.routes}, {'tone'})
        self.assertEqual({item['source_id'] for item in report.silent_sources}, {'music', 'more', 'sweep'})
        self.assertEqual({item['reason'] for item in report.silent_sources}, {'muted_by_direct_identify'})

    @cases([0, 1, 2, 3])
    def test_compiled_for_the_target(self, channel):
        graph = zm.compile_camilladsp(override(), 'direct_identify', channel)
        row, = graph['mixers']['route']['mapping']
        self.assertEqual((row['dest'], [item['channel'] for item in row['sources']]), (channel, [5]))
        self.assertLessEqual(row['sources'][0]['gain'], -20.0)

    @cases([0.0, -5.0, -20.0, -30.0])
    def test_level(self, gain):
        value = override()
        value['sends'][-1]['gain_db'] = gain
        state = zm.evaluate_routing(value, 'direct_identify').zone('bench')
        self.assertAlmostEqual(state.output_peak_dbfs, min(gain, -20.0), places=6)
        self.assertEqual(state.ceiling_dbfs, -20.0)

    def test_default_is_the_zone_with_the_send(self):
        self.assertEqual(zm.evaluate_routing(override(), 'direct_identify').target_channel, 2)

    def test_default_is_else_the_first_zone(self):
        value = matrix([source(), source('tone', 'direct_identify', [2])], [zone(dac=[5, 6]), zone('bench', [0])])
        report = zm.evaluate_routing(value, 'direct_identify')
        self.assertEqual((report.target_channel, report.active_channels), (5, (5,)))

    def test_a_muted_send_is_respected(self):
        value = override()
        value['sends'][-1]['muted'] = True
        report = zm.evaluate_routing(value, 'direct_identify', 2)
        self.assertEqual((report.active_channels, warnings(report)), ((), {'EVENT_SOURCE_MISSING'}))

    def test_a_muted_source_is_respected(self):
        value = override()
        value['sources'][3]['muted'] = True
        report = zm.evaluate_routing(value, 'direct_identify', 2)
        self.assertEqual((report.active_channels, report.verdict), ((), 'WARN'))

    def test_only_the_first_source_plays(self):
        value = override()
        value['sources'].append(source('tone2', 'direct_identify', [6]))
        value['sends'].append(send('tone2', 'bench'))
        report = zm.evaluate_routing(value, 'direct_identify')
        self.assertEqual([route.source_id for route in report.zone('bench').routes], ['tone'])

    def test_a_stereo_source_is_summed(self):
        value = matrix([source('tone', 'direct_identify')], sends=[])
        report = zm.evaluate_routing(value, 'direct_identify', 1)
        self.assertEqual([way['capture_channel'] for way in report.zone('shop').routes[0].channel_map], [0, 1])
        self.assertAlmostEqual(report.zone('shop').output_peak_dbfs, -20.0, places=5)

    def test_a_live_source_without_a_send_can_feed_back_too(self):
        value = matrix([source('tone', 'direct_identify', live_mic=True)], [zone(co_located_mic=True)], [])
        self.assertEqual(zm.evaluate_routing(value).verdict, 'PASS')
        self.assertEqual(fails(zm.evaluate_routing(value, 'direct_identify')), {'MIC_FEEDBACK_LOOP'})

    @cases({'no_zone': (9,), 'negative': (-1,), 'bool': (True,), 'text': ('1',), 'float': (1.0,), 'huge': (10 ** 30,)})
    def test_bad_target(self, target):
        self.refused(override(), 'target_channel:', 'direct_identify', target)

    @cases([event for event in EVENTS if event != 'direct_identify'])
    def test_target_only_for_identify(self, event):
        self.refused(override(), 'target_channel:', event, 0)

    @cases(GOOD)
    def test_presets_mute_all_music(self, name):
        for event in ('direct_identify', 'measurement_sweep'):
            report = zm.evaluate_routing(zm.get_preset(name), event)
            self.assertNotIn('music', {route.purpose for state in report.zones for route in state.routes})
            self.assertLessEqual(len(report.active_channels), 1 if event == 'direct_identify' else 8)

    def test_the_tweeter_keeps_its_highpass(self):
        value = matrix([source('tone', 'direct_identify', [0])], [zone(role='tweeter', hpf_hz=2000.0)], [])
        steps = zm.compile_camilladsp(value, 'direct_identify')['pipeline']
        self.assertEqual(steps[1]['names'], ['shop_hpf', 'shop_hpf'])


@expand
class SweepTests(Case):
    def test_only_the_sweep_plays(self):
        report = zm.evaluate_routing(override(), 'measurement_sweep')
        self.assertEqual({route.source_id for state in report.zones for route in state.routes}, {'sweep'})
        self.assertEqual({item['source_id'] for item in report.silent_sources}, {'music', 'more', 'tone'})

    @cases([0.0, -3.0, -12.0, -18.0])
    def test_level(self, gain):
        value = override()
        value['sends'][3]['gain_db'] = gain
        state = zm.evaluate_routing(value, 'measurement_sweep').zone('shop')
        self.assertAlmostEqual(state.output_peak_dbfs, min(gain, -12.0), places=6)

    @cases({'coherent': ('coherent',), 'uncorrelated': ('uncorrelated',)})
    def test_two_sweeps_stay_below_the_ceiling(self, mode):
        value = override() | {'summing_mode': mode}
        value['sources'].append(source('sweep2', 'measurement_sweep', [6]))
        value['sends'].append(send('sweep2'))
        report = zm.evaluate_routing(value, 'measurement_sweep')
        self.assertLessEqual(report.zone('shop').bus_peak_dbfs, -12.0)
        self.assertEqual(report.zone('shop').summing_mode, 'coherent')

    def test_the_trim_lowers_it_further(self):
        value = override()
        value['zones'][0]['trim_db'] = -6.0
        self.assertAlmostEqual(zm.evaluate_routing(value, 'measurement_sweep').zone('shop').output_peak_dbfs, -18.0)

    def test_without_a_sweep_everything_is_silent(self):
        report = zm.evaluate_routing(matrix(), 'measurement_sweep')
        self.assertEqual((report.active_channels, report.verdict), ((), 'WARN'))
        self.assertEqual(zm.compile_camilladsp(matrix(), 'measurement_sweep')['mixers']['route']['mapping'], [])

    @cases({'sweep': ('measurement_sweep', -12.0), 'identify': ('direct_identify', -20.0)})
    def test_a_ceiling_is_compiled_for_every_zone(self, event, ceiling):
        graph = zm.compile_camilladsp(override(), event)
        for name in ('shop', 'bench'):
            self.assertEqual(graph['filters'][f'{name}_ceiling']['parameters']['clip_limit'], ceiling)
            used = [step['names'] for step in graph['pipeline'] if f'{name}_ceiling' in step.get('names', [])]
            self.assertEqual(used, [[f'{name}_trim', f'{name}_ceiling']])

    @cases([event for event in EVENTS if event not in ('measurement_sweep', 'direct_identify')])
    def test_no_ceiling_otherwise(self, event):
        self.assertFalse([name for name in zm.compile_camilladsp(override(), event)['filters'] if 'ceiling' in name])

    @cases([event for event in EVENTS if event != 'measurement_sweep'])
    def test_a_sweep_never_plays_in_another_event(self, event):
        report = zm.evaluate_routing(override(), event)
        self.assertNotIn('sweep', {route.source_id for state in report.zones for route in state.routes})


@expand
class DuckingTests(Case):
    @cases({f'{event}_{duck}': (event, duck) for event in DUCKING for duck in (-12.0, -18.0, -24.0)})
    def test_music_is_ducked(self, event, duck):
        before = zm.evaluate_routing(announce(duck_db=duck)).zone('shop').routes[0]
        state = zm.evaluate_routing(announce(duck_db=duck), event).zone('shop')
        music, mic = state.routes
        self.assertEqual((music.duck_db, mic.duck_db, music.purpose, mic.purpose), (duck, 0.0, 'music', 'announcement'))
        self.assertTrue(state.ducked)
        self.assertAlmostEqual(music.gain_db, before.gain_db + duck - 20 * math.log10(2))

    @cases(DUCKING)
    def test_an_unsubscribed_zone_is_the_same(self, event):
        self.assertEqual(zm.evaluate_routing(announce(), event).zone('yard'),
                         zm.evaluate_routing(announce()).zone('yard'))

    @cases(DUCKING)
    def test_unsubscribed_even_with_an_intercom_send(self, event):
        value = announce()
        value['sends'].append(send('mic', 'yard'))
        report = zm.evaluate_routing(value, event)
        self.assertEqual(report.zone('yard'), zm.evaluate_routing(value).zone('yard'))
        self.assertEqual(warnings(report), {'ANNOUNCEMENT_NOT_HEARD'})

    @cases(['intercom_announce', 'doorbell', 'phone_call'])
    def test_every_duck_event_routes_like_intercom(self, event):
        for value in (announce(), zm.get_preset('intercom-ducking-rig')):
            self.assertEqual(zm.evaluate_routing(value, event).zones, zm.evaluate_routing(value, 'intercom').zones)

    @cases(DUCKING)
    def test_preset(self, event):
        value = zm.get_preset('intercom-ducking-rig')
        normal, report = zm.evaluate_routing(value), zm.evaluate_routing(value, event)
        self.assertEqual(report.verdict, 'PASS')
        self.assertEqual([state.ducked for state in report.zones], [True, True, False, False])
        for name in ('driveway', 'headphones'):
            self.assertEqual(report.zone(name), normal.zone(name))

    @cases(DUCKING)
    def test_unsubscribed_outputs_compile_to_the_same(self, event):
        def outputs(event):
            graph = zm.compile_camilladsp(zm.get_preset('intercom-ducking-rig'), event)
            return ([row for row in graph['mixers']['route']['mapping'] if row['dest'] >= 4],
                    [step for step in graph['pipeline'][1:] if min(step['channels']) >= 4])
        self.assertEqual(outputs(event), outputs('normal'))

    def test_the_times_are_reported(self):
        value = announce(duck_attack_ms=5.0, duck_hold_ms=0.0, duck_release_ms=250.0)
        self.assertEqual(zm.evaluate_routing(value, 'intercom').zone('shop').duck,
                         {'duck_db': -18.0, 'attack_ms': 5.0, 'hold_ms': 0.0, 'release_ms': 250.0})

    def test_nothing_is_ducked_normally(self):
        state = zm.evaluate_routing(announce()).zone('shop')
        self.assertEqual((state.ducked, state.duck, len(state.routes)), (False, None, 1))

    @cases({'intercom': ('intercom', 'WARN'), 'intercom_announce': ('intercom_announce', 'WARN'),
            'doorbell': ('doorbell', 'PASS'), 'phone_call': ('phone_call', 'PASS')})
    def test_without_an_intercom_source(self, event, verdict):
        report = zm.evaluate_routing(matrix(), event)
        self.assertEqual((report.verdict, report.zone('shop').routes[0].duck_db), (verdict, -18.0))

    def test_a_muted_intercom_is_silent(self):
        value = announce()
        value['sources'][1]['muted'] = True
        report = zm.evaluate_routing(value, 'intercom')
        self.assertEqual(len(report.zone('shop').routes), 1)
        self.assertEqual(report.silent_sources, ({'source_id': 'mic', 'reason': 'muted'},))

    @cases(['spotify', 'airplay', 'phono_aux', 'custom'])
    def test_every_music_kind(self, kind):
        value = announce()
        value['sources'][0]['kind'] = kind
        self.assertEqual(zm.evaluate_routing(value, 'intercom').zone('shop').routes[0].duck_db, -18.0)
        self.assertEqual(zm.evaluate_routing(value, 'measurement_sweep').active_channels, ())

    @cases({'direct_identify': (1,), 'measurement_sweep': (2,), 'intercom': (3,), 'intercom_announce': (3,),
            'doorbell': (3,), 'phone_call': (3,), 'normal': (4,)})
    def test_priority(self, priority):
        event = self.id().rpartition('__')[2]
        self.assertEqual(zm.evaluate_routing(override(), event).to_dict()['priority'], priority)

    @cases({'unknown': ('party',), 'none': (None,), 'list': (['normal'],), 'case': ('NORMAL',)})
    def test_bad_event(self, event):
        self.refused(matrix(), 'active_event:', event)


@expand
class SafetyTests(Case):
    def judge(self, value, *codes):
        report = zm.evaluate_routing(value)
        self.assertEqual(fails(report), set(codes))
        self.assertEqual(report.verdict, 'FAIL' if codes else 'PASS')
        self.assertEqual(report.ok, not codes)
        if codes:
            with self.assertRaises(zm.ZoneMixerError) as caught:
                zm.compile_camilladsp(value)
            self.assertEqual(caught.exception.code, 'unsafe_matrix')
        else:
            zm.compile_camilladsp_yaml(value)
        return report

    @cases({'one': ((0, 1), (1, 2), 1), 'all': ((0, 1), (1, 0), 2), 'mono': ((3,), (3,), 1),
            'three_of_four': ((0, 1, 2, 3), (1, 2, 3, 4), 3)})
    def test_dac_collision(self, first, second, count):
        report = self.judge(matrix(zones=[zone(dac=first), zone('bench', second)]), 'DAC_CHANNEL_COLLISION')
        self.assertEqual(sum(item.code == 'DAC_CHANNEL_COLLISION' for item in report.findings), count)

    def test_dac_collision_of_three_zones(self):
        report = self.judge(matrix(zones=[zone(dac=[0]), zone('b', [0]), zone('c', [0])]), 'DAC_CHANNEL_COLLISION')
        self.assertEqual(report.findings[0].zones, ('shop', 'b', 'c'))

    def test_dac_collision_without_any_send(self):
        self.judge(matrix(zones=[zone(), zone('bench', [0])], sends=[]), 'DAC_CHANNEL_COLLISION')

    def test_no_dac_collision(self):
        self.judge(matrix(zones=[zone(), zone('bench', [2, 3])]))

    def test_shared_capture_channel(self):
        self.judge(matrix([source(), source('sweep', 'measurement_sweep', [1])]), 'CAPTURE_CHANNEL_COLLISION')

    @cases({
        'loop': ({}, {}, {}, True), 'muted_source': ({'muted': True}, {}, {}, False),
        'muted_send': ({}, {'muted': True}, {}, False), 'not_live': ({'live_mic': False}, {}, {}, False),
        'other_room': ({}, {}, {'co_located_mic': False}, False),
        'live_custom': ({'kind': 'custom', 'live_mic': True}, {}, {}, True),
        'plain_custom': ({'kind': 'custom'}, {}, {}, False), 'very_low': ({}, {'gain_db': -100.0}, {}, True),
        'unsubscribed': ({}, {}, {'duck_subscribe': False}, True)})
    def test_feedback(self, mic, way, room, loops):
        value = matrix([source(), source('mic', **{'kind': 'intercom', 'capture': [2], **mic})],
                       [zone(**{'co_located_mic': True, **room})], [send(), send('mic') | way])
        self.judge(value, *(['MIC_FEEDBACK_LOOP'] if loops else []))

    @cases(EVENTS)
    def test_feedback_fails_in_every_event(self, event):
        self.assertEqual(zm.evaluate_routing(zm.get_preset('fail-mic-feedback-loop'), event).verdict, 'FAIL')

    @cases({'none': (None, False), 'zero': (0, False), 'low': (100.0, False), 'just_below': (799.999, False),
            'at': (800.0, True), 'int': (800, True), 'above': (2500.0, True)})
    def test_tweeter_highpass(self, freq, safe):
        self.judge(tweeter(hpf_hz=freq), *([] if safe else ['TWEETER_UNPROTECTED']))

    def test_tweeter_highpass_not_stated(self):
        self.judge(tweeter(), 'TWEETER_UNPROTECTED')

    def test_a_subsonic_filter_does_not_protect_a_tweeter(self):
        self.judge(tweeter(subsonic_hpf_hz=900.0), 'TWEETER_UNPROTECTED')

    @cases(['fullrange', 'subwoofer', 'headphone'])
    def test_other_roles_need_no_highpass(self, role):
        self.judge(matrix(zones=[zone(role=role)]))

    @cases({'below': (40.0, 29.99, False), 'at': (40.0, 30.0, True), 'above': (40.0, 35.0, True),
            'none': (40.0, None, False), 'zero': (40.0, 0, False), 'at_uneven': (33.3, 24.975, True),
            'at_repeating': (30.1, 22.575, True)})
    def test_ported_subsonic(self, tuning, freq, safe):
        self.judge(ported(port_tune_hz=tuning, subsonic_hpf_hz=freq), *([] if safe else ['SUBSONIC_UNPROTECTED']))

    @cases({'none': (None,), 'zero': (0.0,)})
    def test_ported_without_tuning(self, tuning):
        self.judge(ported(port_tune_hz=tuning, subsonic_hpf_hz=30.0), 'PORT_TUNING_MISSING')

    def test_hpf_hz_does_not_stand_for_the_subsonic_one(self):
        self.judge(ported(port_tune_hz=30.0, hpf_hz=30.0), 'SUBSONIC_UNPROTECTED')

    def test_sealed_is_exempt(self):
        self.judge(ported(ported=False))

    @cases({'none': (None, False), 'low': (23.9, False), 'at': (24.0, True)})
    def test_a_stated_tuning_counts_as_ported(self, freq, safe):
        self.judge(ported(ported=False, port_tune_hz=32.0, subsonic_hpf_hz=freq),
                   *([] if safe else ['SUBSONIC_UNPROTECTED']))

    @cases({'low': (-12.0, True), 'high': (-0.1, True), 'middle': (-6.0, True), 'zero': (0.0, False),
            'just_above': (-0.09, False), 'just_below': (-12.01, False), 'below': (-12.1, False),
            'positive': (3.0, False)})
    def test_limiter(self, level, safe):
        self.judge(matrix(zones=[zone(limiter_dbfs=level)]), *([] if safe else ['LIMITER_OUT_OF_RANGE']))

    @cases({'at': (240, True), 'short': (1, True), 'above': (241, False), 'far_above': (10 ** 6, False)})
    def test_play_cap(self, minutes, safe):
        self.judge(matrix([source(max_play_minutes=minutes)]), *([] if safe else ['PLAY_CAP_EXCEEDED']))

    @cases({'zero': (0,), 'negative': (-1,), 'float': (60.0,), 'bool': (True,), 'none': (None,), 'text': ('60',)})
    def test_play_cap_invalid(self, minutes):
        self.refused(matrix([source(max_play_minutes=minutes)]), 'sources[0].max_play_minutes:')

    @cases({'send': ([send(gain=0.1)], {}, 'POSITIVE_SEND_GAIN'),
            'muted_send': ([send(gain=0.1, muted=True)], {}, 'POSITIVE_SEND_GAIN'),
            'trim': ([send()], {'trim_db': 0.001}, 'POSITIVE_TRIM'),
            'duck': ([send()], {'duck_db': 12.0}, 'POSITIVE_DUCK')})
    def test_boost(self, sends, room, code):
        self.judge(matrix(zones=[zone(**room)], sends=sends), code)

    @cases(['PLAY_CAP_EXCEEDED', 'LIMITER_OUT_OF_RANGE', 'POSITIVE_TRIM'])
    def test_every_fault_is_reported(self, code):
        value = matrix([source(max_play_minutes=300)], [zone(limiter_dbfs=0.0, trim_db=1.0)])
        self.assertIn(code, fails(zm.evaluate_routing(value)))


@expand
class CutOnlyTests(Case):
    @cases({key: (value,) for key, value in {
        'gain': {'gain': 0.1}, 'send': {'sends': [{'gain_db': 1}]}, 'trim': {'trim_db': 3.0}, 'duck': {'duck_db': 12},
        'limiter': {'parameters': {'clip_limit': 1.0}}, 'volume_limit': {'devices': {'volume_limit': 6.0}},
        'nan': {'gain': NAN}, 'inf': {'gain': INF}, 'minus_inf': {'gain': -INF}, 'bool': {'gain': True},
        'text': {'gain': '-3'}, 'linear': {'gain': -5.0, 'scale': 'linear'}, 'tiny': {'gain': 1e-12}}.items()})
    def test_refused(self, value):
        with self.assertRaises(zm.ZoneMixerError):
            zm.assert_cut_only(value)

    @cases({'zero': ({'gain': 0.0},), 'negative': ({'gain': -3},), 'none': ({'gain': None},), 'empty': ({},),
            'filter_named_gain': ({'gain': {'parameters': {'gain': -1.0, 'scale': 'dB'}}},),
            'other_numbers': ({'freq': 800.0, 'channels': 8},)})
    def test_accepted(self, value):
        self.assertIs(zm.assert_cut_only(value), value)

    @cases({'plain': ('gain: 3.0',), 'item': ('  - gain: 0.5',), 'quoted_key': ('"gain": 3',),
            'quoted_value': ('"gain": "3"',), 'single_quotes': ("'gain': '3'",), 'json': ('{"gain":3}',),
            'flow': ('x: {freq: 1.0, gain: 2.0}',), 'exponent': ('gain: 1e-3',), 'plus': ('gain: +1',),
            'nan': ('gain: .nan',), 'missing': ('gain:',), 'limiter': ('clip_limit: 0.1',),
            'linear': ('scale: linear',), 'linear_quoted': ('scale: "linear"',), 'volume': ('volume_limit: 3',),
            'comment': ('gain: 3 # -3',), 'later_line': ('a: 1\ngain: -1\nb: {gain: 1}',)})
    def test_yaml_refused(self, text):
        with self.assertRaises(zm.ZoneMixerError):
            zm.assert_cut_only(text)

    @cases({'zero': ('gain: 0.0',), 'negative': ('gain: -3 # was 3',), 'null': ('gain: null',),
            'in_a_text': ('title: "gain: 3"',), 'comment': ('# gain: 3',), 'other_key': ('my_gain: 3',),
            'scale': ('{gain: -1, scale: "dB"}',)})
    def test_yaml_accepted(self, text):
        self.assertEqual(zm.assert_cut_only(text), text)

    @cases({'send': ({'sends': [send(gain=1.0)]},), 'trim': ({'zones': [zone(trim_db=1.0)]},),
            'duck': ({'zones': [zone(duck_db=1.0)]},)})
    def test_matrix_refused(self, change):
        value = zm.matrix_from_dict(matrix() | change)
        for item in (value, value.to_dict(), zm.evaluate_routing(value)):
            with self.assertRaises(zm.ZoneMixerError):
                zm.assert_cut_only(item)

    @cases(GOOD)
    def test_preset_accepted(self, name):
        value = zm.get_preset(name)
        for item in (value, value.to_dict(), zm.evaluate_routing(value, 'intercom')):
            self.assertIs(zm.assert_cut_only(item), item)

    @cases({'number': (3,), 'none': (None,), 'set': ({1},)})
    def test_wrong_type(self, value):
        with self.assertRaises(zm.ZoneMixerError):
            zm.assert_cut_only(value)

    def test_endless(self):
        value = {}
        value['self'] = value
        with self.assertRaises(zm.ZoneMixerError):
            zm.assert_cut_only(value)


@expand
class ValidationTests(Case):
    ZONE_NUMBERS = ('trim_db', 'limiter_dbfs', 'duck_db', 'duck_attack_ms', 'duck_hold_ms', 'duck_release_ms')

    @cases({f'{field}_{name}': (field, value) for field in ZONE_NUMBERS for name, value in NOT_NUMBERS.items()
            if name in ('true', 'nan', 'inf', 'text', 'none', 'huge_int')})
    def test_zone_number(self, field, value):
        self.refused(matrix(zones=[zone(**{field: value})]), f'zones[0].{field}:')

    @cases({f'{field}_{name}': (field, value) for field in ('hpf_hz', 'port_tune_hz', 'subsonic_hpf_hz')
            for name, value in {**NOT_NUMBERS, 'negative': -1.0, 'too_high': 20001, 'tiny': 1e-9}.items()
            if name in ('true', 'nan', 'inf', 'text', 'negative', 'too_high', 'tiny')})
    def test_zone_frequency(self, field, value):
        self.refused(matrix(zones=[zone(**{field: value})]), f'zones[0].{field}:')

    @cases({name: (value,) for name, value in NOT_NUMBERS.items()})
    def test_send_gain(self, value):
        self.refused(matrix(sends=[send(gain=value)]), 'sends[0].gain_db:')

    @cases({'duck_above': ('duck_db', -11.9), 'duck_below': ('duck_db', -24.1), 'duck_zero': ('duck_db', 0.0),
            'attack_zero': ('duck_attack_ms', 0), 'hold_negative': ('duck_hold_ms', -1), 'release_zero': ('duck_release_ms', 0),
            'attack_long': ('duck_attack_ms', 1e9), 'trim_low': ('trim_db', -1000.0), 'role': ('role', 'midrange'),
            'name_empty': ('name', ' '), 'name_lines': ('name', 'a\nb'), 'name_type': ('name', 3),
            'id_space': ('id', 'a b'), 'id_empty': ('id', ''), 'id_newline': ('id', 'shop\n'), 'id_type': ('id', 1),
            'flag_ported': ('ported', 1), 'flag_mic': ('co_located_mic', 'yes'), 'flag_duck': ('duck_subscribe', None),
            'dac_empty': ('dac_channels', []), 'dac_negative': ('dac_channels', [-1]), 'dac_bool': ('dac_channels', [True]),
            'dac_float': ('dac_channels', [1.0]), 'dac_twice': ('dac_channels', [1, 1]), 'dac_text': ('dac_channels', '01'),
            'dac_number': ('dac_channels', 0), 'dac_high': ('dac_channels', [32])})
    def test_zone_value(self, field, value):
        self.refused(matrix(zones=[zone() | {field: value}]), f'zones[0].{field}')

    @cases({'kind': ('kind', 'tape'), 'kind_list': ('kind', ['spotify']), 'channels_3': ('channels', 3),
            'channels_0': ('channels', 0), 'channels_bool': ('channels', True), 'capture_empty': ('capture_channels', []),
            'capture_three': ('capture_channels', [0, 1, 2]), 'capture_twice': ('capture_channels', [1, 1]),
            'capture_bool': ('capture_channels', [False]), 'capture_negative': ('capture_channels', [-1]),
            'live_mic': ('live_mic', 1), 'muted': ('muted', 0), 'id': ('id', '../x')})
    def test_source_value(self, field, value):
        self.refused(matrix([source() | {field: value}]), f'sources[0].{field}')

    def test_channels_must_match(self):
        self.refused(matrix([source(channels=1)]), 'sources[0].capture_channels:')

    @cases({'intercom': ('intercom', {}, True), 'doorbell': ('intercom', {'live_mic': False}, False),
            'music': ('spotify', {}, False), 'karaoke': ('custom', {'live_mic': True}, True),
            'null': ('intercom', {'live_mic': None}, True)})
    def test_live_mic_default(self, kind, more, wanted):
        self.assertIs(zm.matrix_from_dict(matrix([source(kind=kind, **more)])).sources[0].live_mic, wanted)

    @cases({
        'not_a_dict': ([], 'matrix:'), 'none': (None, 'matrix:'), 'name': (matrix() | {'name': ''}, 'name:'),
        'no_sources': (matrix(sources=[]), 'sources:'), 'no_zones': (matrix(zones=[]), 'zones:'),
        'sources_dict': (matrix(sources={}), 'sources:'), 'source_text': (matrix(sources=['music']), 'sources[0]:'),
        'too_many_zones': (matrix(zones=[zone()] * 33), 'zones:'),
        'mode': (matrix(summing_mode='loud'), 'summing_mode:'), 'notes': (matrix(notes=5), 'notes:'),
        'notes_lines': (matrix(notes='a\nb'), 'notes:'),
        'total_bool': (matrix(zones=[zone(dac=[0])], dac_total_channels=True), 'dac_total_channels:'),
        'total_high': (matrix(dac_total_channels=33), 'dac_total_channels:'),
        'same_source': (matrix([source(), source(capture=[2])]), 'sources[1].id:'),
        'same_zone': (matrix(zones=[zone(), zone(dac=[2])]), 'zones[1].id:'),
        'same_send': (matrix(sends=[send(), send(gain=-3.0)]), 'sends[1]:'),
        'no_such_source': (matrix(sends=[send('x')]), 'sends[0].source_id:'),
        'no_such_zone': (matrix(sends=[send(zone_id='x')]), 'sends[0].zone_id:'),
        'unknown_field': (matrix(volume=3), 'matrix:'), 'unknown_zone_field': (matrix(zones=[zone(boost=3)]), 'zones[0].'),
        'long_field': (matrix(**{'x' * 9999: 3}), 'matrix:'),
        'send_muted': (matrix(sends=[send(muted='no')]), 'sends[0].muted:')})
    def test_matrix_value(self, value, start):
        self.assertLess(len(self.refused(value, start).message), 300)

    @cases({f'{part}_{field}': (part, field) for part, fields in {
        'sources': ('id', 'kind', 'capture_channels'), 'zones': ('id', 'name', 'role', 'dac_channels'),
        'sends': ('source_id', 'zone_id')}.items() for field in fields})
    def test_required(self, part, field):
        value = matrix()
        del value[part][0][field]
        self.assertEqual(self.refused(value, f'{part}[0].{field}:').code, 'missing_field')

    @cases([20, 5000, 200000])
    def test_deep_data(self, depth):
        value = []
        for _ in range(depth):
            value = [value]
        for item in (value, matrix(notes=value), matrix(zones=value)):
            self.assertEqual(self.refused(item).code, 'too_deep')

    def test_the_depth_limit_is_exact(self):
        value = 0
        for _ in range(zm.MAX_DEPTH - 1):
            value = [value]
        self.assertIs(zm.assert_cut_only(value), value)
        with self.assertRaises(zm.ZoneMixerError) as caught:
            zm.assert_cut_only([value])
        self.assertEqual(caught.exception.code, 'too_deep')

    def test_large_data(self):
        self.assertEqual(self.refused(matrix(notes=[0] * 60000)).code, 'too_large')

    @cases({'cut': ('{',), 'empty': ('',), 'nan': ('{"name": NaN}',), 'infinity': ('[Infinity]',),
            'same_key': ('{"name": "a", "name": "b"}',), 'long_int': ('1' * 5000,), 'text': ('hello',)})
    def test_bad_json(self, text):
        with self.assertRaises(zm.ZoneMixerError) as caught:
            zm.parse_matrix_json(text)
        self.assertEqual(caught.exception.code, 'invalid_json')

    def test_overflow_in_json(self):
        with self.assertRaises(zm.ZoneMixerError):
            zm.parse_matrix_json(json.dumps(matrix(sends=[send(gain='X')])).replace('"X"', '-1e999'))

    def test_the_input_is_not_changed(self):
        value = matrix()
        before = copy.deepcopy(value)
        zm.compile_camilladsp_yaml(value)
        self.assertEqual(value, before)


@expand
class CompilerTests(Case):
    EVERY = {f'{name}_{event}': (name, event) for name in GOOD for event in EVENTS}

    @cases(EVERY)
    def test_yaml(self, name, event):
        text = zm.compile_camilladsp_yaml(zm.get_preset(name), event)
        graph = read_yaml(text)
        self.assertLessEqual({'devices', 'mixers', 'filters', 'pipeline'}, set(graph))
        found = list(gains(graph))
        self.assertGreater(len(found), 3)
        self.assertFalse([value for value in found if type(value) not in (int, float) or value > 0])
        wanted = zm.compile_camilladsp(zm.get_preset(name), event)
        q = [item['parameters'].pop('q') for part in (graph, wanted) for item in part['filters'].values()
             if 'q' in item['parameters']]
        self.assertFalse([value for value in q if abs(value - math.sqrt(0.5)) > 1e-9])
        self.assertEqual(graph, wanted)

    @cases(EVERY)
    def test_the_linter_finds_nothing_unsafe(self, name, event):
        """An independent check of structure, highest gain of every output, and limiter."""
        options = {'tweeter_channels': [2, 3], 'ported_sub_channels': [4], 'port_tuning_hz': 32.0} \
            if name.startswith('biamp') else {}
        graph = zm.compile_camilladsp(zm.get_preset(name), event)
        report = dsp_linter.lint_dsp_config(graph, **options)
        if not graph['mixers']['route']['mapping']:     # an override without its source: silence, by design
            self.assertIn(event, ('measurement_sweep', 'direct_identify'))
            self.assertEqual(report['violations'], ['No output is routed, so there is nothing to verify.'])
            return
        self.assertEqual(report['violations'], [])
        self.assertTrue(report['safe'])

    @cases(GOOD)
    def test_the_limiter_is_last_on_every_channel(self, name):
        value = zm.get_preset(name)
        for event in EVENTS:
            graph = zm.compile_camilladsp(value, event)
            for item in value.zones:
                for channel in item.dac_channels:
                    last = [step for step in graph['pipeline'][1:] if channel in step['channels']][-1]
                    self.assertEqual(last['names'], [f'{item.id}_limiter'])
                limiter = graph['filters'][f'{item.id}_limiter']
                self.assertEqual(limiter, {'type': 'Limiter', 'parameters': {'clip_limit': item.limiter_dbfs,
                                                                             'soft_clip': False}})

    def test_every_filter_is_used_and_defined(self):
        for name in GOOD:
            graph = zm.compile_camilladsp(zm.get_preset(name), 'direct_identify')
            used = {item for step in graph['pipeline'] for item in step.get('names', [])}
            self.assertEqual(used, set(graph['filters']))

    def test_the_tweeter_guard_of_audio_device_accepts_it(self):
        graph = zm.compile_camilladsp(zm.get_preset('biamp-shop-sub-headphones'))
        self.assertTrue(audio_device._tweeters_protected(graph, [2, 3]))
        self.assertFalse(audio_device._tweeters_protected(graph, [0, 1]))

    def test_filters(self):
        filters = zm.compile_camilladsp(zm.get_preset('biamp-shop-sub-headphones'))['filters']
        self.assertEqual(filters['tweeters_hpf']['parameters']['freq'], 2000.0)
        self.assertEqual(filters['sub_subsonic'], {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': 25.0, 'order': 4}})
        self.assertEqual(filters['sub_trim']['parameters'], {'gain': -4.0, 'inverted': False, 'scale': 'dB'})

    def test_a_silent_channel_has_no_mapping(self):
        rows = zm.compile_camilladsp(zm.get_preset('biamp-shop-sub-headphones'))['mixers']['route']['mapping']
        self.assertEqual([row['dest'] for row in rows], [0, 1, 2, 3, 4, 6, 7])

    @cases(list(BAD))
    def test_unsafe_is_not_compiled(self, name):
        for compiler in (zm.compile_camilladsp, zm.compile_camilladsp_yaml):
            with self.assertRaises(zm.ZoneMixerError) as caught:
                compiler(zm.get_preset(name))
            self.assertEqual(caught.exception.code, 'unsafe_matrix')

    @cases({'quotes': ('He said "gain: 3"',), 'unicode': ('Werkstatt \u00fc \U0001f50a',), 'backslash': ('a\\b',),
            'colon': ('a: b # c',), 'yes': ('yes',), 'number': ('12',), 'single': ("it's",)})
    def test_titles(self, name):
        text = zm.compile_camilladsp_yaml(matrix() | {'name': name})
        self.assertEqual(read_yaml(text)['title'], name)

    @cases({'number': ('1',), 'underscore': ('a_hpf',), 'dash': ('a-b',), 'null': ('null',)})
    def test_zone_ids(self, name):
        value = matrix(zones=[zone(name, [0]), zone('a', [1], hpf_hz=50.0)], sends=[send(zone_id=name)])
        graph = read_yaml(zm.compile_camilladsp_yaml(value))
        self.assertEqual(set(graph['filters']), {f'{name}_trim', f'{name}_limiter', 'a_hpf', 'a_trim', 'a_limiter'})

    def test_the_lowest_gain_is_one_that_camilladsp_takes(self):
        value = crowd(32, gain=-120.0)
        self.assertEqual(min(gains(zm.compile_camilladsp(value, 'intercom'))), -150.0)

    def test_the_text_is_the_same_each_time(self):
        self.assertEqual(*(zm.compile_camilladsp_yaml(zm.get_preset('workshop-3zone')) for _ in range(2)))

    def test_the_duck_times_are_in_a_comment(self):
        text = zm.compile_camilladsp_yaml(zm.get_preset('intercom-ducking-rig'), 'doorbell')
        self.assertIn('# main_shop: music ducked by 18 dB, attack 40 ms, hold 800 ms, release 1200 ms', text)

    @cases({'zero': (0.0, '0.0'), 'minus_zero': (-0.0, '0.0'), 'small': (-1e-6, '-0.000001'), 'int': (3, '3'),
            'bool': (True, 'true'), 'none': (None, 'null'), 'word': ('dB', 'dB'), 'reserved': ('off', '"off"')})
    def test_scalar(self, value, text):
        self.assertEqual(zm.to_yaml({'x': value}), f'x: {text}\n')

    @cases({'nan': (NAN,), 'inf': (INF,), 'object': (object(),)})
    def test_scalar_refused(self, value):
        with self.assertRaises(zm.ZoneMixerError):
            zm.to_yaml({'x': value})


@expand
class PresetTests(Case):
    ALL = {name: (name,) for name in (*GOOD, *BAD)}

    def test_names(self):
        self.assertEqual(list(zm.list_presets()), list(self.ALL))

    @cases(GOOD)
    def test_pass(self, name):
        report = zm.evaluate_routing(zm.get_preset(name))
        self.assertEqual((report.verdict, {item.severity for item in report.findings}), ('PASS', {'PASS'}))

    @cases({name: (name, codes) for name, codes in BAD.items()})
    def test_fail(self, name, codes):
        report = zm.evaluate_routing(zm.get_preset(name))
        self.assertEqual((report.verdict, fails(report)), ('FAIL', codes))
        self.assertEqual(report.findings[0].severity, 'FAIL')

    @cases(ALL)
    def test_json(self, name):
        for event in EVENTS:
            value = zm.evaluate_routing(zm.get_preset(name), event).to_dict()
            self.assertEqual(json.loads(json.dumps(value, allow_nan=False)), value)

    @cases(ALL)
    def test_round_trip(self, name):
        value = zm.get_preset(name)
        self.assertEqual(zm.parse_matrix_json(json.dumps(value.to_dict())), value)
        self.assertEqual(zm.matrix_from_dict(zm.list_presets()[name]['matrix']), value)

    @cases(ALL)
    def test_expected_verdict(self, name):
        self.assertEqual(zm.list_presets()[name]['expected_verdict'], 'PASS' if name in GOOD else 'FAIL')

    def test_workshop_headroom(self):
        report = zm.evaluate_routing(zm.get_preset('workshop-3zone'))
        for state, k in zip(report.zones, (3, 2, 1)):
            self.assertAlmostEqual(state.summing_db, -20 * math.log10(k))
        self.assertEqual(report.active_channels, (0, 1, 2, 3, 4, 5, 6))

    def test_the_list_is_a_copy(self):
        zm.list_presets()['workshop-3zone']['matrix']['zones'].clear()
        self.assertEqual(len(zm.get_preset('workshop-3zone').zones), 3)

    @cases({'unknown': ('x',), 'none': (None,), 'list': ([],)})
    def test_unknown(self, name):
        with self.assertRaises(zm.ZoneMixerError):
            zm.get_preset(name)

    def test_zone_of_a_report(self):
        with self.assertRaises(zm.ZoneMixerError):
            zm.evaluate_routing(matrix()).zone('x')


@expand
class CommandTests(Case):
    @cases({name: (name, int(name in BAD)) for name in (*GOOD, *BAD)})
    def test_preset(self, name, code):
        result = self.run_main('--preset', name)
        self.assertEqual((result[0], result[2]), (code, ''))
        self.assertTrue(result[1].startswith(f"Zone mixer: {'FAIL' if code else 'PASS'}\n"))

    @cases({name: (name,) for name in (*GOOD, *BAD)})
    def test_json(self, name):
        code, out, err = self.run_main('--preset', name, '--json')
        self.assertEqual((json.loads(out), err), (zm.evaluate_routing(zm.get_preset(name)).to_dict(), ''))

    @cases(EVENTS)
    def test_event(self, event):
        code, out, _ = self.run_main('--preset', 'measurement-sweep-override', '--simulate-event', event, '--json')
        self.assertEqual((code, json.loads(out)['event']), (0, event))

    def test_a_warning_is_no_failure(self):
        code, out, _ = self.run_main('--preset', 'workshop-3zone', '--simulate-event', 'direct_identify')
        self.assertEqual((code, out.splitlines()[0]), (0, 'Zone mixer: WARN'))

    def test_target_channel(self):
        code, out, _ = self.run_main('--preset', 'measurement-sweep-override', '--simulate-event', 'direct_identify',
                                     '--target-channel', '3', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['active_channels'], report['override_ceiling_dbfs']), (0, [3], -20.0))

    def test_all(self):
        code, out, err = self.run_main('--all')
        self.assertEqual((code, err, len(re.findall('^== ', out, re.M))), (1, '', 8))

    def test_all_json(self):
        code, out, _ = self.run_main('--all', '--json')
        value = json.loads(out)
        self.assertEqual((code, value['verdict'], list(value['reports'])), (1, 'FAIL', [*GOOD, *BAD]))

    def test_list_presets(self):
        code, out, err = self.run_main('--list-presets')
        self.assertEqual((code, err), (0, ''))
        for name in (*GOOD, *BAD):
            self.assertIn(name, out)

    def test_list_presets_json(self):
        self.assertEqual(json.loads(self.run_main('--list-presets', '--json')[1]), zm.list_presets())

    @cases(GOOD)
    def test_yaml(self, name):
        code, out, err = self.run_main('--preset', name, '--emit-yaml')
        self.assertEqual((code, out, err), (0, zm.compile_camilladsp_yaml(zm.get_preset(name)), ''))

    @cases(list(BAD))
    def test_no_yaml_for_a_failure(self, name):
        result = self.run_main('--preset', name, '--emit-yaml')
        self.one_error(result, 1)
        self.assertEqual(result[1], '')

    def test_yaml_in_json(self):
        out = self.run_main('--preset', GOOD[0], '--emit-yaml', '--json')[1]
        self.assertEqual(json.loads(out)['camilladsp_yaml'], zm.compile_camilladsp_yaml(zm.get_preset(GOOD[0])))

    def test_no_yaml_in_json_for_a_failure(self):
        code, out, _ = self.run_main('--preset', next(iter(BAD)), '--emit-yaml', '--json')
        self.assertEqual((code, json.loads(out)['camilladsp_yaml']), (1, None))

    @cases({'pass': (matrix(), 0), 'warn': (crowd(2, 'uncorrelated'), 0), 'fail': (tweeter(), 1)})
    def test_stdin(self, value, code):
        self.assertEqual(self.run_main('--input', '-', stdin=json.dumps(value))[0], code)

    def file(self, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'matrix.json'
        path.write_bytes(data)
        return str(path)

    @cases({'pass': (matrix(), 0), 'fail': (tweeter(), 1)})
    def test_file(self, value, code):
        self.assertEqual(self.run_main('--input', self.file(json.dumps(value).encode()))[0], code)

    @cases({'missing': (None,), 'not_utf8': (b'\xff\xfe',), 'malformed': (b'{"name":\n',), 'empty': (b'',),
            'too_large': (b' ' * (1024 * 1024 + 1),), 'array': (b'[]',),
            'deep': (b'[' * 100000 + b']' * 100000,), 'deep_objects': (b'{"a":' * 50000 + b'1' + b'}' * 50000,),
            'deep_but_parsed': (b'[' * 500 + b']' * 500,), 'unclosed_deep': (b'[' * 100000,)})
    def test_bad_file(self, data):
        path = str(ROOT / 'tests/no-such-matrix.json') if data is None else self.file(data)
        result = self.run_main('--input', path)
        self.one_error(result)
        self.assertEqual(result[1], '')

    def test_a_folder_is_no_file(self):
        self.one_error(self.run_main('--input', str(ROOT / 'tests')))

    def test_a_bad_file_name(self):
        self.one_error(self.run_main('--input', 'a\0b'))

    def test_an_error_as_json(self):
        result = self.run_main('--input', '-', '--json', stdin='{')
        self.one_error(result)
        self.assertEqual(json.loads(result[1])['error']['code'], 'invalid_json')

    @cases({'nothing': (), 'unknown_option': ('--loud',), 'preset': ('--preset', 'x'), 'no_value': ('--preset',),
            'two': ('--all', '--preset', GOOD[0]), 'event': ('--preset', GOOD[0], '--simulate-event', 'party'),
            'target_text': ('--preset', GOOD[0], '--target-channel', 'x'),
            'target_without_identify': ('--preset', GOOD[0], '--target-channel', '0'),
            'target_nowhere': ('--preset', GOOD[0], '--simulate-event', 'direct_identify', '--target-channel', '31'),
            'target_negative': ('--preset', GOOD[0], '--simulate-event', 'direct_identify', '--target-channel', '-1'),
            'all_yaml': ('--all', '--emit-yaml'), 'all_target': ('--all', '--target-channel', '0'),
            'abbreviation': ('--pre', GOOD[0]), 'lines': ('--preset', GOOD[0], 'a\nb')})
    def test_bad_arguments(self, *args):
        self.one_error(self.run_main(*args))

    def test_the_uncorrelated_note_is_printed(self):
        code, out, _ = self.run_main('--input', '-', stdin=json.dumps(crowd(2, 'uncorrelated')))
        self.assertEqual(code, 0)
        self.assertIn('[WARN] UNCORRELATED_OVERS: 2 sources in zone "shop" are lowered by 3.01 dB each', out)
        self.assertIn('worst-case peak is +3.01 dBFS', out)

    def test_help(self):
        code, out, _ = self.run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('--emit-yaml', out)


@expand
class ProcessTests(Case):
    def start(self, *args, stdout=subprocess.PIPE, **more):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.zone_mixer', *args], cwd=ROOT, stdout=stdout,
                              stderr=subprocess.PIPE, timeout=120, **{'stdin': subprocess.DEVNULL, **more})

    @cases({'pass': (('--preset', GOOD[0]), 0), 'pass_json': (('--preset', GOOD[0], '--json'), 0),
            'fail': (('--preset', 'fail-unprotected-tweeter'), 1),
            'fail_json': (('--preset', 'fail-unprotected-tweeter', '--json'), 1), 'all': (('--all',), 1),
            'all_json': (('--all', '--json'), 1), 'yaml': (('--preset', GOOD[0], '--emit-yaml'), 0),
            'list': (('--list-presets',), 0), 'help': (('--help',), 0)})
    def test_a_closed_pipe_keeps_the_status(self, args, code):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = self.start(*args, stdout=writer)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stderr), (code, b''))

    def test_a_closed_pipe_keeps_the_error(self):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = self.start('--preset', 'x', '--json', stdout=writer)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stderr.count(b'\n')), (2, 1))
        self.assertTrue(done.stderr.startswith(b'error: '))

    def test_deep_json_on_stdin(self):
        done = self.start('--input', '-', stdin=None, input=b'[' * 200000)
        self.assertEqual((done.returncode, done.stdout, done.stderr.count(b'\n')), (2, b'', 1))
        self.assertTrue(done.stderr.startswith(b'error: '))

    def test_a_name_that_the_terminal_cannot_show(self):
        stream = io.TextIOWrapper(io.BytesIO(), encoding='ascii')
        with contextlib.redirect_stdout(stream), \
                mock.patch('sys.stdin', io.StringIO(json.dumps(matrix() | {'name': 'Gar\u00e4ge'}))):
            self.assertEqual(zm.main(['--input', '-', '--emit-yaml']), 0)
        self.assertIn(b'title: "Gar\\xe4ge"\n', stream.buffer.getvalue())


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_no_host_values(self):
        for path in (MODULE, Path(__file__)):
            text = path.read_text(encoding='utf-8').replace(r'/(home|Users)/', '')
            found = re.search(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\bhw:\d|https?:/{2}', text)
            self.assertIsNone(found, path.name)

    def test_the_limits_are_those_of_the_runtime(self):
        self.assertEqual(zm.LIMITER_DBFS, audio_device.LIMITER_DB)
        self.assertEqual(zm.TWEETER_HPF_MIN_HZ, audio_config.TWEETER_HIGHPASS_MIN_HZ)
        self.assertEqual(zm.IDENTIFY_CEILING_DBFS, audio_measure.IDENTIFY_MAX_DBFS)
        self.assertEqual(zm.SWEEP_CEILING_DBFS, audio_measure.HARD_CAP_DBFS)
        self.assertEqual(zm.MAX_CHANNELS, audio_config.MAX_CHANNELS)
        self.assertEqual(zm.MAX_PLAY_MINUTES, PLAY_CAP_SECONDS // 60)

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, ast.FunctionDef) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)


if __name__ == '__main__':
    unittest.main()
