"""DAC channel routing engine: refusals, mixer math, CamillaDSP output, identify plan and command line. Synthetic, stdlib only."""
import contextlib
import copy
import io
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

from garage_audio import dac_channel_routing_engine as dac
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

ROOT = Path(__file__).resolve().parents[1]
MODULE = 'garage_audio.dac_channel_routing_engine'
PAGE = ROOT / 'docs/dac-channel-routing-engine.md'
STEREO, GARAGE, DUAL = 'stereo_2ch_basic', 'garage_2_1_on_8ch_dac', 'dual_sub_2_2_on_8ch_dac'
BIAMP, PATIO = 'active_biamp_4ch_plus_sub', 'garage_plus_patio_zone_6ch'
SAFE = (STEREO, GARAGE, DUAL, BIAMP, PATIO)
UNSAFE = {'unsafe_channel_collision': 'channel_collision', 'unsafe_unprotected_tweeter': 'tweeter_highpass',
          'unsafe_mono_sum_clipping': 'mono_sum', 'unsafe_identify_too_hot': 'identify_level'}
UNUSED = {STEREO: [], GARAGE: [3, 4, 5, 6, 7], DUAL: [4, 5, 6, 7], BIAMP: [5], PATIO: [5]}


def run(*args):
    """(status, stdout, stderr) of a command in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = dac.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def process(*args, data=None):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *args], cwd=ROOT, input=data, capture_output=True,
                          text=True, timeout=60)


def highpass(freq, **more):
    return {'type': 'highpass', 'freq_hz': freq, **more}


def source(capture=0, gain=0.0, **more):
    return {'capture': capture, 'gain_db': gain, **more}


def one(role='main_l', total=2, **more):
    """A plan with one output on DAC channel 0."""
    return {'total_outputs': total, 'outputs': [{'dac_channel': 0, 'role': role, 'sources': [source()], **more}]}


def sub(**more):
    return one('sub_1', **{'sources': {'mono_sum': [0, 1]}, 'ported': False,
                           'filters': [{'type': 'lowpass', 'freq_hz': 80}], **more})


def ported(corner, fb):
    filters = [{'type': 'lowpass', 'freq_hz': 90}] + ([] if corner is None else [highpass(corner)])
    return sub(ported=True, sub_fb_hz=fb, filters=filters)


class Case(unittest.TestCase):
    def rules(self, plan):
        """The rules that a refused plan violates."""
        with self.assertRaises(dac.DacRoutingError) as caught:
            dac.analyze(plan)
        return [item['rule'] for item in caught.exception.violations]

    def refused(self, plan, *rules):
        self.assertEqual(sorted(self.rules(plan)), sorted(rules))

    def accepted(self, plan):
        report = dac.dsp_config(plan)
        self.assertEqual((report['ok'], report['linter']['violations'], report['linter']['warnings']), (True, [], []))
        return report


class ChannelTests(Case):
    def test_collision(self):
        plan = dac.preset_plan(GARAGE)
        plan['outputs'][2]['dac_channel'] = 0
        self.refused(plan, 'channel_collision')

    def test_collision_names_both_roles(self):
        with self.assertRaisesRegex(dac.DacRoutingError, r'outputs\[2\]\.dac_channel: DAC channel 1 .* by main_r'):
            dac.analyze(preset='unsafe_channel_collision')

    def test_every_further_output_on_a_channel_is_a_collision(self):
        plan = dac.preset_plan(DUAL)
        for output in plan['outputs']:
            output['dac_channel'] = 0
        self.refused(plan, *['channel_collision'] * 3)

    def test_a_muted_output_collides_too(self):
        plan = one()
        plan['outputs'].append({'dac_channel': 0, 'role': 'unused_muted'})
        self.refused(plan, 'channel_collision')

    def test_index_out_of_range(self):
        for channel in (-1, 2, 8, 10 ** 30):
            with self.subTest(channel=channel):
                self.refused(one(dac_channel=channel), 'channel_range')

    def test_last_channel_is_accepted(self):
        for total in (2, 4, 6, 8, 10):
            with self.subTest(total=total):
                report = self.accepted(one(total=total, dac_channel=total - 1))
                self.assertEqual(report['unused_channels'], list(range(total - 1)))

    def test_index_must_be_whole(self):
        for channel in (True, 1.0, '1', None, [1]):
            with self.subTest(channel=channel):
                self.refused(one(dac_channel=channel), 'invalid_value')

    def test_duplicate_role(self):
        plan = dac.preset_plan(DUAL)
        plan['outputs'][1]['role'] = 'main_l'
        self.refused(plan, 'duplicate_role')

    def test_unused_role_can_be_there_twice(self):
        plan = one(total=4)
        plan['outputs'] += [{'dac_channel': channel, 'role': 'unused_muted'} for channel in (1, 3)]
        self.assertEqual(self.accepted(plan)['unused_channels'], [1, 2, 3])

    def test_unknown_role(self):
        for role in ('main_left', '', None, 1, ['main_l']):
            with self.subTest(role=role):
                self.refused(one(role), 'invalid_value')

    def test_capture_out_of_range(self):
        self.refused(one(sources=[source(2)]), 'capture_range')
        self.refused({**one(sources=[source(1)]), 'capture_channels': 1}, 'capture_range')
        self.accepted({**one(sources=[source(3)]), 'capture_channels': 4})

    def test_total_outputs(self):
        for total in (0, -2, 33, True, 2.0, '8', None):
            with self.subTest(total=total):
                self.assertIn('invalid_value', self.rules({**one(), 'total_outputs': total}))

    def test_no_output_in_use(self):
        self.refused({'total_outputs': 2, 'outputs': [{'dac_channel': 0, 'role': 'unused_muted'}]}, 'invalid_value')
        self.refused({'total_outputs': 2, 'outputs': []}, 'invalid_value')


class TweeterTests(Case):
    def test_no_highpass(self):
        self.refused(one('tweeter_l'), 'tweeter_highpass')

    def test_below_the_floor(self):
        for corner in (799.99, 500, 80):
            with self.subTest(corner=corner):
                self.refused(one('tweeter_r', filters=[highpass(corner)]), 'tweeter_highpass')

    def test_exactly_the_floor(self):
        for order in dac.ORDERS:
            for family in dac.FAMILIES:
                with self.subTest(order=order, family=family):
                    self.accepted(one('tweeter_l', filters=[highpass(800, order=order, family=family)]))

    def test_a_lowpass_or_cut_is_no_protection(self):
        self.refused(one('tweeter_l', filters=[{'type': 'lowpass', 'freq_hz': 5000}]), 'tweeter_highpass')
        self.refused(one('tweeter_l', filters=[{'type': 'lowshelf', 'freq_hz': 900, 'gain_db': -40}]),
                     'tweeter_highpass')

    def test_the_highest_corner_counts(self):
        self.accepted(one('tweeter_l', filters=[highpass(100), highpass(2000)]))

    def test_summed_signal(self):
        for sources in ({'mono_sum': [0, 1]}, [source(0, -12), source(1, -12)]):
            with self.subTest(sources=sources):
                self.refused(one('tweeter_l', sources=sources, filters=[highpass(2000)]), 'tweeter_sum')

    def test_a_cut_that_undoes_the_highpass(self):
        filters = [highpass(800, order=2), {'type': 'highshelf', 'freq_hz': 900, 'gain_db': -40}]
        self.assertIn('dsp_linter', self.rules(one('tweeter_l', filters=filters)))

    def test_first_order_is_refused(self):
        self.refused(one('tweeter_l', filters=[highpass(2000, order=1)]), 'invalid_value')

    def test_level_below_the_corner_really_falls(self):
        config = dac.dsp_config(preset=BIAMP)['camilladsp_config']
        channels = analyze_chain_response(config, frequencies_hz=[100.0, 8000.0])['channels']
        for index in (2, 3):
            bass, treble = channels[index]['magnitude_db']
            self.assertLess(bass, -90)
            self.assertAlmostEqual(treble, -4, 1)


class SubsonicTests(Case):
    def test_floor(self):
        self.assertEqual(dac.subsonic_floor_hz(20), 18)
        self.assertAlmostEqual(dac.subsonic_floor_hz(40), 28)

    def test_no_highpass(self):
        self.refused(ported(None, 30), 'subsonic_highpass')

    def test_share_of_the_tuning(self):
        for corner, fb in ((20.9, 30), (27.9, 40), (34.9, 50)):
            with self.subTest(corner=corner, fb=fb):
                self.refused(ported(corner, fb), 'subsonic_highpass')

    def test_exactly_the_share(self):
        for corner, fb in ((21, 30), (28, 40), (18.9, 27), (35, 50)):
            with self.subTest(corner=corner, fb=fb):
                self.accepted(ported(corner, fb))

    def test_floor_of_18_hz(self):
        self.refused(ported(17.9, 20), 'subsonic_highpass')     # 0.7 of the tuning is only 14 Hz
        self.accepted(ported(18, 20))

    def test_every_sub_is_judged_by_its_own_tuning(self):
        plan = dac.preset_plan(DUAL)
        plan['outputs'][3].update(ported=True, sub_fb_hz=40.0, filters=[highpass(22), {'type': 'lowpass', 'freq_hz': 80}])
        self.refused(plan, 'subsonic_highpass')
        plan['outputs'][3]['filters'][0]['freq_hz'] = 28
        self.accepted(plan)

    def test_sealed_needs_none(self):
        self.accepted(sub())

    def test_enclosure_must_be_stated(self):
        plan = sub()
        del plan['outputs'][0]['ported']
        self.refused(plan, 'missing_key')

    def test_tuning_goes_with_ported(self):
        self.refused(sub(ported=True), 'missing_key')
        self.refused(sub(sub_fb_hz=30), 'invalid_value')
        self.refused(one(ported=True), 'invalid_value')

    def test_ported_must_be_a_bool(self):
        self.refused(sub(ported=0), 'invalid_value')


class MixerTests(Case):
    def test_mono_sum_gain(self):
        self.assertEqual(dac.mono_sum_gain_db(2), -6.0206)
        for count in range(1, 33):
            with self.subTest(count=count):
                total = sum(10 ** (dac.mono_sum_gain_db(count) / 20) for _ in range(count))
                self.assertLessEqual(total, 1.0 + 1e-12)
                self.assertGreater(total, 0.9999)

    def test_mono_sum_is_written_out(self):
        plan = self.accepted(sub())['plan']
        self.assertEqual(plan['outputs'][0]['sources'],
                         [{'capture': side, 'gain_db': -6.0206, 'invert': False} for side in (0, 1)])

    def test_zero_plus_zero(self):
        self.refused(sub(sources=[source(0), source(1)]), 'mono_sum')
        self.refused(sub(sources={'mono_sum': [0, 1], 'gain_db': 0}), 'mono_sum')
        self.assertAlmostEqual(20 * math.log10(dac.linear_sum([0, 0])), 6.0206, 4)

    def test_limit_of_the_sum(self):
        for gains, safe in (((-6.0206, -6.0206), True), ((-6.02, -6.02), True), ((-6, -6), False), ((-3, -3), False),
                            ((-3, -12), True), ((0, -60), False), ((-0.1, -40), True), ((-0.05, -40), False), ((-1, -20), True)):
            with self.subTest(gains=gains):
                plan = sub(sources=[source(side, gain) for side, gain in enumerate(gains)])
                self.assertEqual(sum(10 ** (gain / 20) for gain in gains) <= 1.0001, safe)
                self.accepted(plan) if safe else self.refused(plan, 'mono_sum')

    def test_the_sum_counts_on_every_role(self):
        self.refused(one(sources=[source(0), source(1)]), 'mono_sum')

    def test_inverted_inputs_do_not_cancel(self):
        for sides in ((True, False), (False, True), (True, True)):
            with self.subTest(sides=sides):
                gains = [source(side, -3, invert=invert) for side, invert in enumerate(sides)]
                self.refused(sub(sources=gains), 'mono_sum')

    def test_more_inputs(self):
        four = {**sub(sources={'mono_sum': [0, 1, 2, 3]}), 'capture_channels': 4}
        self.assertEqual(self.accepted(four)['plan']['outputs'][0]['sources'][3]['gain_db'], -12.0412)
        self.refused({**four, 'outputs': sub(sources={'mono_sum': [0, 1, 2, 3], 'gain_db': -6.0206})['outputs']}, 'mono_sum')

    def test_a_trim_does_not_excuse_the_sum(self):
        self.refused(sub(sources=[source(0), source(1)], trim_db=-12), 'mono_sum')

    def test_headroom_report(self):
        rows = {row['dac_channel']: row for row in dac.analyze(preset=GARAGE)['headroom']}
        self.assertEqual((rows[0]['linear_sum'], rows[0]['margin_db']), (1.0, 0.0))
        self.assertAlmostEqual(rows[2]['linear_sum'], 1, 5)
        self.assertEqual(rows[2]['worst_case_db'], 0.0)
        row, = dac.analyze(sub(sources=[source(0, -12), source(1, -12)]))['headroom']
        self.assertAlmostEqual(row['linear_sum'], 2 * 10 ** -0.6, 5)
        self.assertAlmostEqual(row['margin_db'], 12 - 6.0206, 3)

    def test_same_capture_twice(self):
        self.refused(sub(sources=[source(0, -7), source(0, -7)]), 'invalid_value')

    def test_sources_are_mandatory(self):
        self.refused(one(sources=[]), 'invalid_value')
        plan = one()
        del plan['outputs'][0]['sources']
        self.refused(plan, 'missing_key')


class MuteTests(Case):
    def test_every_unused_output_is_muted(self):
        for preset in SAFE:
            with self.subTest(preset=preset):
                report = dac.dsp_config(preset=preset)
                mixer = dac.parse_yaml(report['camilladsp_yaml'])['mixers'][dac.MIXER]
                self.assertEqual([row['dest'] for row in mixer['mapping']], list(range(mixer['channels']['out'])))
                self.assertEqual([row['dest'] for row in mixer['mapping'] if row['mute'] is True], UNUSED[preset])
                self.assertTrue(all(row['mute'] == (row['sources'] == []) for row in mixer['mapping']))

    def test_muted_outputs_are_in_no_pipeline_step(self):
        steps = dac.dsp_config(preset=GARAGE)['camilladsp_config']['pipeline']
        self.assertEqual([step['channels'] for step in steps[1:]], [[0], [1], [2]])

    def test_the_linter_sees_no_signal_on_them(self):
        report = lint_dsp_config(dac.dsp_config(preset=GARAGE)['camilladsp_config'])
        self.assertEqual([item['channel'] for item in report['channels']], [0, 1, 2])

    def test_unused_role_takes_no_signal(self):
        for more in ({'sources': [source()]}, {'filters': []}, {'delay_ms': 1}, {'limiter_dbfs': -1}):
            with self.subTest(more=more):
                plan = one()
                plan['outputs'].append({'dac_channel': 1, 'role': 'unused_muted', **more})
                self.refused(plan, 'unused_muted')

    def test_playback_has_every_channel(self):
        for preset in SAFE:
            config = dac.dsp_config(preset=preset)['camilladsp_config']
            self.assertEqual(config['devices']['playback']['channels'], dac.PRESETS[preset][1]['total_outputs'])


class BoundsTests(Case):
    def test_delay(self):
        for value in (0, 0.0, 7.25, 20):
            self.accepted(one(delay_ms=value))
        for value in (-0.001, 20.001, 1e300):
            with self.subTest(value=value):
                self.refused(one(delay_ms=value), 'delay_range')

    def test_limiter(self):
        for value in (-12, -0.1):
            self.accepted(one(limiter_dbfs=value))
        for value in (-12.01, -0.09, 0, 3):
            with self.subTest(value=value):
                self.refused(one(limiter_dbfs=value), 'limiter_range')
                self.assertIn('limiter_range', self.rules({**one(), 'limiter_dbfs': value}))

    def test_limiter_cannot_be_switched_off(self):
        self.refused(one(limiter_dbfs=None), 'invalid_value')

    def test_global_limiter(self):
        report = self.accepted({**one(), 'limiter_dbfs': -4})
        self.assertEqual(report['camilladsp_config']['filters']['out0_limiter']['parameters']['clip_limit'], -4)

    def test_no_gain_above_zero(self):
        self.refused(one(sources=[source(0, 0.01)]), 'cut_only')
        self.refused(one(trim_db=0.01), 'cut_only')
        for kind in ('peaking', 'lowshelf', 'highshelf'):
            with self.subTest(kind=kind):
                self.refused(one(filters=[{'type': kind, 'freq_hz': 100, 'gain_db': 0.01}]), 'cut_only')
                self.accepted(one(filters=[{'type': kind, 'freq_hz': 100, 'gain_db': -3}]))

    def test_shelf_q(self):
        for kind in ('lowshelf', 'highshelf'):
            with self.subTest(kind=kind):
                item = {'type': kind, 'freq_hz': 100, 'gain_db': -6}
                self.accepted(one(filters=[{**item, 'q': 0.7071}]))
                self.refused(one(filters=[{**item, 'q': 0.7072}]), 'shelf_q')

    def test_peaking_q_can_be_higher(self):
        self.accepted(one(filters=[{'type': 'peaking', 'freq_hz': 100, 'gain_db': -6, 'q': 5}]))

    def test_identify_level(self):
        for value in (-20, -24, -60):
            self.accepted({**one(), 'identify_level_dbfs': value})
        for value in (-19.99, -10, 0, 6):
            with self.subTest(value=value):
                self.refused({**one(), 'identify_level_dbfs': value}, 'identify_level')

    def test_numbers_must_be_finite_and_no_bool(self):
        for value in (True, False, math.nan, math.inf, -math.inf, '1', None, [], 10 ** 400):
            for name in ('delay_ms', 'trim_db', 'limiter_dbfs'):
                with self.subTest(value=str(value)[:9], name=name):
                    self.refused(one(**{name: value}), 'invalid_value')
            for name in ('identify_level_dbfs', 'limiter_dbfs', 'sample_rate_hz', 'capture_channels'):
                with self.subTest(value=str(value)[:9], name=name):
                    self.assertIn('invalid_value', self.rules({**one(), name: value}))

    def test_flags_must_be_bools(self):
        self.refused(one(invert=1), 'invalid_value')
        self.refused(one(sources=[source(invert='yes')]), 'invalid_value')

    def test_unknown_keys(self):
        self.refused({**one(), 'limiter': -1}, 'unknown_key')
        self.refused(one(gain_db=-1), 'unknown_key')
        self.refused(one(sources=[source(gain=0.0, mute=True)]), 'unknown_key')
        self.refused(one(filters=[highpass(80, q=1)]), 'unknown_key')
        self.refused(sub(sources={'mono_sum': [0, 1], 'gain': -6}), 'unknown_key')

    def test_missing_keys(self):
        self.refused({}, 'missing_key', 'missing_key')
        self.refused({'total_outputs': 2, 'outputs': [{}]}, *['missing_key'] * 3)
        self.refused(one(filters=[{'type': 'highpass'}]), 'missing_key')

    def test_wrong_types(self):
        for plan in (None, [], 'plan', 1):
            with self.subTest(plan=plan), self.assertRaises(dac.DacRoutingError):
                dac.checked_plan(plan)
        for value in (None, {}, 'x', 1):
            with self.subTest(value=value):
                self.assertIn('invalid_value', self.rules({'total_outputs': 2, 'outputs': value}))
        self.refused({'total_outputs': 2, 'outputs': [1]}, 'invalid_value')
        self.refused(one(filters=[1]), 'invalid_value')
        self.refused(one(sources=[1]), 'invalid_value')

    def test_labels(self):
        for label in ('', ' ', 'a\nb', '\x1b[2J', 'x' * 41, 'Gar\u00e4ge', 5):
            with self.subTest(label=label):
                self.refused(one(label=label), 'invalid_value')

    def test_empty_passband(self):
        self.refused(one(filters=[highpass(200), {'type': 'lowpass', 'freq_hz': 100}]), 'invalid_value')

    def test_all_violations_are_listed(self):
        plan = {'total_outputs': 4, 'identify_level_dbfs': -3, 'outputs': [
            {'dac_channel': 0, 'role': 'tweeter_l', 'sources': [source()], 'delay_ms': 30},
            {'dac_channel': 0, 'role': 'sub_1', 'sources': [source(0), source(1)], 'ported': True, 'sub_fb_hz': 30},
            {'dac_channel': 9, 'role': 'main_l', 'sources': [source(0, 3)], 'limiter_dbfs': 0}]}
        self.refused(plan, 'identify_level', 'delay_range', 'tweeter_highpass', 'channel_collision', 'mono_sum',
                     'subsonic_highpass', 'channel_range', 'cut_only', 'limiter_range')

    def test_error_code(self):
        for plan, code in ((one(delay_ms=30), 'unsafe_plan'), (one(nope=1), 'invalid_input')):
            with self.assertRaises(dac.DacRoutingError) as caught:
                dac.analyze(plan)
            self.assertEqual(caught.exception.code, code)


class ConfigTests(Case):
    def test_linter_on_every_safe_preset(self):
        for preset in SAFE:
            with self.subTest(preset=preset):
                report = dac.dsp_config(preset=preset)
                outputs = report['plan']['outputs']
                tweeters = [item['dac_channel'] for item in outputs if item['role'].startswith('tweeter')]
                subs = [item for item in outputs if item.get('ported')]
                found = lint_dsp_config(
                    dac.parse_yaml(report['camilladsp_yaml']), tweeter_channels=tweeters or None,
                    ported_sub_channels=[item['dac_channel'] for item in subs] or None,
                    port_tuning_hz=subs[0]['sub_fb_hz'] if subs else None)
                self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))
                self.assertEqual((report['verdict'], report['warnings']), ('pass', []))

    def test_yaml_reads_back(self):
        for preset in SAFE:
            with self.subTest(preset=preset):
                report = dac.dsp_config(preset=preset)
                self.assertEqual(dac.parse_yaml(report['camilladsp_yaml']), report['camilladsp_config'])
                self.assertEqual(list(report['camilladsp_config']), ['devices', 'filters', 'mixers', 'pipeline'])

    def test_limiter_is_last_on_every_used_output(self):
        for preset in SAFE:
            config = dac.dsp_config(preset=preset)['camilladsp_config']
            for step in config['pipeline'][1:]:
                kinds = [config['filters'][name]['type'] for name in step['names']]
                with self.subTest(preset=preset, channels=step['channels']):
                    self.assertEqual((kinds[-1], kinds.count('Limiter')), ('Limiter', 1))

    def test_polarity_and_delay(self):
        report = dac.dsp_config(preset=DUAL)
        filters = report['camilladsp_config']['filters']
        self.assertEqual(filters['out3_trim'], {'type': 'Gain', 'parameters': {'gain': -1.5, 'inverted': True}})
        self.assertEqual(filters['out3_delay'], {'type': 'Delay', 'parameters': {'delay': 3.2, 'unit': 'ms'}})
        row = report['alignment'][3]
        self.assertEqual((row['polarity'], row['delay_ms'], row['delay_samples']), ('inverted', 3.2, 154))

    def test_inverted_source(self):
        report = self.accepted(sub(sources=[source(0, -6.0206), source(1, -6.0206, invert=True)]))
        row = report['camilladsp_config']['mixers'][dac.MIXER]['mapping'][0]
        self.assertEqual([item['inverted'] for item in row['sources']], [False, True])
        self.assertEqual(report['alignment'][0]['inverted_captures'], [1])

    def test_devices_are_generic(self):
        devices = dac.dsp_config(preset=STEREO)['camilladsp_config']['devices']
        self.assertEqual((devices['capture']['device'], devices['playback']['device']),
                         ('hw:Loopback,1', 'hw:AudioInterface,0'))
        self.assertEqual(devices['volume_limit'], 0)

    def test_checked_plan_can_be_used_again(self):
        for preset in SAFE:
            with self.subTest(preset=preset):
                plan = dac.analyze(preset=preset)['plan']
                self.assertEqual(dac.checked_plan(json.loads(json.dumps(plan))), plan)

    def test_input_is_not_changed(self):
        plan = dac.preset_plan(DUAL)
        dac.dsp_config(plan)
        self.assertEqual(plan, dac.PRESETS[DUAL][1])

    def test_largest_plan(self):
        roles = [role for role in dac.ROLES if role != dac.UNUSED]
        filters = [highpass(1000, order=8)] + [{'type': 'peaking', 'freq_hz': 3000, 'gain_db': -1}] * (dac.MAX_FILTERS - 1)
        self.accepted({'total_outputs': 32, 'outputs': [
            {'dac_channel': channel, 'role': role, 'sources': [source()], 'filters': filters,
             **({'ported': False} if role in dac.SUBS else {})} for channel, role in enumerate(roles)]})

    def test_warnings_for_what_is_probably_not_meant(self):
        report = self.accepted(sub(filters=[]))
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('no low-pass', report['warnings'][0])

    def test_unsafe_configurations_are_caught(self):
        plan = dac.checked_plan({**dac.preset_plan(BIAMP), 'outputs': [
            *dac.preset_plan(BIAMP)['outputs'][:4], dac.preset_plan(GARAGE)['outputs'][2] | {'dac_channel': 4}]})
        good = dac.build_camilladsp_config(plan)
        dac.assert_safe_config(good, plan)

        def rows(config):
            return config['mixers'][dac.MIXER]['mapping']

        def parameters(config, name):
            return config['filters'][name]['parameters']

        changes = {
            'unmuted': lambda c: rows(c)[5].update(mute=False),
            'unused with a source': lambda c: rows(c)[5].update(sources=[{'channel': 0, 'gain': 0.0}]),
            'no row': lambda c: rows(c).pop(),
            'mono sum': lambda c: rows(c)[4]['sources'][0].update(gain=0.0),
            'boost in the mixer': lambda c: rows(c)[0]['sources'][0].update(gain=1.0),
            'tweeter sum': lambda c: rows(c)[2].update(sources=copy.deepcopy(rows(c)[4]['sources'])),
            'low tweeter high-pass': lambda c: parameters(c, 'out2_f1_highpass').update(freq=700.0),
            'no tweeter high-pass': lambda c: c['pipeline'][3]['names'].pop(0),
            'low subsonic high-pass': lambda c: parameters(c, 'out4_f1_highpass').update(freq=20.0),
            'limiter': lambda c: parameters(c, 'out0_limiter').update(clip_limit=0.0),
            'limiter not last': lambda c: c['pipeline'][1]['names'].reverse(),
            'delay': lambda c: parameters(c, 'out0_delay').update(delay=21.0),
            'delay unit': lambda c: parameters(c, 'out0_delay').update(unit='mm'),
            'trim': lambda c: parameters(c, 'out2_trim').update(gain=1.0),
            'bypassed': lambda c: c['pipeline'][3].update(bypassed=True),
            'second mixer': lambda c: c['pipeline'].append(c['pipeline'][0]),
            'volume': lambda c: c['devices'].update(volume_limit=6.0),
            'processor': lambda c: c.update(processors={}),
            'channels': lambda c: c['devices']['playback'].update(channels=8),
            'incomplete': lambda c: c.pop('filters')}
        for name, change in changes.items():
            with self.subTest(name=name):
                broken = copy.deepcopy(good)
                change(broken)
                with self.assertRaises(dac.DacRoutingError) as caught:
                    dac.assert_safe_config(broken, plan)
                self.assertEqual([item['rule'] for item in caught.exception.violations], ['unsafe_config'])


class IdentifyTests(Case):
    def test_every_channel_once(self):
        for preset in SAFE:
            with self.subTest(preset=preset):
                plan = dac.identify_plan(preset=preset)
                self.assertEqual(sorted(step['dac_channel'] for step in plan['steps']),
                                 list(range(dac.PRESETS[preset][1]['total_outputs'])))
                self.assertEqual([step['step'] for step in plan['steps']], list(range(1, len(plan['steps']) + 1)))

    def test_level(self):
        for level in (None, -20, -40):
            plan = {**dac.preset_plan(GARAGE), **({} if level is None else {'identify_level_dbfs': level})}
            with self.subTest(level=level):
                levels = {step['signal']['peak_dbfs'] for step in dac.identify_plan(plan)['steps'] if step['signal']}
                self.assertEqual(levels, {-24 if level is None else level})

    def test_unused_channels_are_silent_and_first(self):
        steps = dac.identify_plan(preset=GARAGE)['steps']
        self.assertEqual([step['dac_channel'] for step in steps[:5]], UNUSED[GARAGE])
        for step in steps[:5]:
            self.assertIsNone(step['signal'])
            self.assertIn('Silence', step['expect'])
        self.assertTrue(all(step['signal'] for step in steps[5:]))

    def test_tweeters_are_last(self):
        roles = [step['role'] for step in dac.identify_plan(preset=BIAMP)['steps']]
        self.assertEqual(roles[-2:], ['tweeter_l', 'tweeter_r'])

    def test_bands(self):
        signals = {step['role']: step['signal'] for step in dac.identify_plan(preset=BIAMP)['steps']}
        self.assertGreaterEqual(signals['tweeter_l']['highpass_hz'], 2000)
        self.assertLessEqual(signals['sub_1']['lowpass_hz'], 80)

    def test_band_follows_the_filters(self):
        for plan, band in ((one('tweeter_l', filters=[highpass(3500)]), (3500, 10000)),
                           (one('tweeter_l', filters=[highpass(12000)]), (12000, 22000)),
                           (one('tweeter_l', filters=[highpass(900), {'type': 'lowpass', 'freq_hz': 1500}]), (900, 1500)),
                           (ported(35, 50), (35, 80)), (sub(filters=[{'type': 'lowpass', 'freq_hz': 60}]), (30, 60))):
            with self.subTest(band=band):
                signal = dac.identify_plan(plan)['steps'][-1]['signal']
                self.assertEqual((signal['highpass_hz'], signal['lowpass_hz']), band)


class CommandTests(Case):
    def test_status_of_every_preset(self):
        for command in ('analyze', 'audit', 'dsp-config', 'identify-plan'):
            for preset in dac.PRESETS:
                with self.subTest(command=command, preset=preset):
                    status, out, err = run(command, '--preset', preset)
                    self.assertEqual(status, 2 if preset in UNSAFE else 0)
                    self.assertEqual((out == '', err != ''), (preset in UNSAFE,) * 2)

    def test_unsafe_presets_in_a_process(self):
        for preset, rule in UNSAFE.items():
            with self.subTest(preset=preset):
                done = process('dsp-config', '--preset', preset, '--json')
                self.assertEqual((done.returncode, done.stderr), (2, ''))
                report = json.loads(done.stdout)
                self.assertEqual((report['ok'], report['refused'], report['preset']), (False, True, preset))
                self.assertEqual({item['rule'] for item in report['error']['violations']}, {rule})
                self.assertNotIn('camilladsp_yaml', report)

    def test_refusal_as_text_lists_every_rule(self):
        done = process('analyze', '--preset', 'unsafe_unprotected_tweeter')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertTrue(done.stderr.startswith('error: refused, 2 violated rules\n'))
        self.assertEqual(done.stderr.count('[tweeter_highpass]'), 2)

    def test_json_in_a_process(self):
        for args in (('analyze', '--preset', BIAMP), ('dsp-config', '--preset', DUAL),
                     ('identify-plan', '--preset', PATIO), ('presets',), ('thresholds',)):
            with self.subTest(args=args):
                done = process(*args, '--json')
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertEqual(json.loads(done.stdout, parse_constant=self.fail)['schema_version'], 1)

    def test_plan_file(self):
        for data, status in ((json.dumps(sub()), 0), (json.dumps(one(delay_ms=21)), 2), ('', 2), ('[]', 2),
                             ('{"total_outputs": NaN}', 2), ('{"outputs": [], "outputs": []}', 2)):
            with self.subTest(data=data[:40]):
                done = process('analyze', '--plan-file', '-', '--json', data=data)
                self.assertEqual((done.returncode, done.stderr), (status, ''))
                self.assertEqual(json.loads(done.stdout)['ok'], status == 0)

    def test_unusable_files(self):
        for path in ('no-such-plan.json', '.', 'a\0b'):
            with self.subTest(path=path):
                status, out, err = run('analyze', '--plan-file', path)
                self.assertEqual((status, out), (2, ''))
                self.assertIn('plan-file', err)

    def test_parser_limits(self):
        for data in (b'\xff', b'[' * 60000, b' ' * (dac.MAX_INPUT_BYTES + 1), b'{"a": Infinity}'):
            with self.subTest(data=data[:9]), self.assertRaises(dac.DacRoutingError):
                dac.parse_plan(data)
        with self.assertRaises(dac.DacRoutingError):                # an infinity by way of the exponent
            dac.analyze({**one(), **dac.parse_plan(b'{"limiter_dbfs": -1e999}')})

    def test_config_text_is_yaml(self):
        out = run('dsp-config', '--preset', GARAGE)[1]
        self.assertEqual(dac.parse_yaml(out), dac.dsp_config(preset=GARAGE)['camilladsp_config'])

    def test_wrong_arguments(self):
        for args in ((), ('nope',), ('analyze',), ('analyze', '--preset', 'nope'), ('analyze', '--pre', GARAGE),
                     ('analyze', '--preset', GARAGE, '--plan-file', 'x')):
            with self.subTest(args=args):
                status, out, err = run(*args)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err.startswith('error: '))

    def test_help_has_the_exit_status(self):
        for args in (('--help',), ('analyze', '--help'), ('dsp-config', '--help'), ('identify-plan', '--help')):
            with self.subTest(args=args):
                status, out, err = run(*args)
                self.assertEqual((status, err), (0, ''))
                self.assertRegex(' '.join(out.split()), 'Exit status: 0 safe, 2 invalid or unsafe')

    def test_presets(self):
        found = {item['name']: item for item in dac.list_presets()['presets']}
        self.assertEqual({name for name, item in found.items() if item['refused']}, set(UNSAFE))
        for name, rule in UNSAFE.items():
            self.assertEqual(found[name]['violated_rules'], [rule])

    def test_thresholds(self):
        found = dac.thresholds()
        self.assertEqual(found['tweeter_highpass']['min_hz'], 800)
        self.assertEqual(found['subsonic_highpass']['min_hz'], 18)
        self.assertEqual(found['mono_sum']['max_linear_sum'], 1)
        limits = {name: (item['min'], item['max']) for name, item in found['safety_limits'].items()}
        self.assertEqual((limits['delay_ms'], limits['limiter_dbfs'], limits['shelf_q'][1], limits['gain_db'][1],
                          limits['trim_db'][1], limits['identify_level_dbfs'][1]),
                         ((0, 20), (-12, -0.1), 0.7071, 0, 0, -20))


class GuideTests(Case):
    """Every ``console`` block of the guide is a command and all that it prints."""

    TEXT = PAGE.read_text(encoding='utf-8')
    EXAMPLE = re.compile(r'^```console\n\$ ([^\n]+)\n(.*?)^```\n\nExit status: `(\d)`$', re.M | re.S)

    def test_outputs_are_verbatim(self):
        examples = self.EXAMPLE.findall(self.TEXT)
        self.assertGreaterEqual(len(examples), 6)
        self.assertEqual(len(examples), self.TEXT.count('```console'))
        for command, output, status in examples:
            with self.subTest(command=command):
                self.assertTrue(command.startswith(f'python3 -m {MODULE} '))
                done = process(*shlex.split(command)[3:])
                self.assertEqual((done.stdout + done.stderr, done.returncode), (output, int(status)))

    def test_json_example(self):
        block, = re.findall(r'^```json\n(.*?)^```$', self.TEXT, re.M | re.S)
        self.assertEqual(dac.analyze(dac.parse_plan(block.encode()))['verdict'], 'pass')


if __name__ == '__main__':
    unittest.main()
