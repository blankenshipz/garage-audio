#!/usr/bin/env python3
"""Offline tests of the first-hour commissioning dry run in examples/first-hour-kit. No device, no network.

  python3 -m unittest tests/first_hour_kit.py
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / 'examples/first-hour-kit/run_commissioning_dry_run.py'
GUIDE = ROOT / 'docs/FIRST_HOUR_COMMISSIONING_GUIDE.md'
sys.dont_write_bytecode = True


def _load():
    spec = importlib.util.spec_from_file_location('first_hour_dry_run', KIT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kit = _load()
SAFE = ('2ch-bookshelf', '2.1-ported-sub', 'biamp-tweeter-woofer')


def stage(report, name):
    return next(item for item in report['stages'] if item['id'] == name)


def failed(report):
    return [item['id'] for item in report['stages'] if item['status'] == 'fail']


def change(preset, path, value):
    """A preset with one value replaced. Every object on the path is copied, so shared outputs stay apart."""
    plan = json.loads(json.dumps(kit.preset_plan(preset)))
    target = plan
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return plan


def drop(preset, path):
    plan = json.loads(json.dumps(kit.preset_plan(preset)))
    target = plan
    for key in path[:-1]:
        target = target[key]
    del target[path[-1]]
    return plan


def band(kind='Peaking', freq=100.0, q=0.7, gain=-3.0):
    return {'type': kind, 'freq': freq, 'q': q, 'gain_db': gain}


def bounds(preset, mutate):
    """Violations of the hard bounds after ``mutate`` changes the configuration of a preset."""
    plan = kit.preset_plan(preset)
    layout, specs = kit.output_specs(plan)
    config = json.loads(json.dumps(kit.build_config(plan)))
    mutate(config)
    tunings = {role: spec['port_tuning_hz'] for role, spec in specs.items() if spec['port_tuning_hz'] is not None}
    return kit.check_hard_bounds(config, layout, tunings)


def run_main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = kit.main(list(argv))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def assertPasses(self, plan):
        report = kit.evaluate(plan)
        self.assertEqual([], [error for item in report['stages'] for error in item['errors']])
        self.assertTrue(report['ok'])

    def assertFails(self, plan, name, text=''):
        report = kit.evaluate(plan)
        self.assertFalse(report['ok'])
        self.assertIsNone(report['rollback_manifest'])
        self.assertIsNone(report['config'])
        self.assertEqual('fail', stage(report, name)['status'], report['stages'])
        self.assertIn(text, '\n'.join(stage(report, name)['errors']))


class Presets(Base):
    def test_preset_names_are_the_documented_four(self):
        self.assertEqual((*SAFE, 'unsafe-commissioning'), kit.PRESETS)

    def test_bookshelf_passes(self):
        self.assertPasses(kit.preset_plan('2ch-bookshelf'))

    def test_ported_sub_passes(self):
        self.assertPasses(kit.preset_plan('2.1-ported-sub'))

    def test_biamp_passes(self):
        self.assertPasses(kit.preset_plan('biamp-tweeter-woofer'))

    def test_unsafe_fails_every_stage(self):
        report = kit.evaluate(kit.preset_plan('unsafe-commissioning'))
        self.assertEqual([item[0] for item in kit.STAGES], failed(report))

    def test_unsafe_names_each_broken_bound(self):
        text = json.dumps(kit.evaluate(kit.preset_plan('unsafe-commissioning'))['stages'])
        for wanted in ('audio_boot_mode', 'docker_device_mode', 'systemd_restart', 'play_cap_minutes',
                       'identify_dbfs', 'sweep_dbfs', 'limiter', 'delay', 'only cut', 'shelf', 'tweeter',
                       'subsonic', 'dsp_linter'):
            with self.subTest(wanted=wanted):
                self.assertIn(wanted, text)

    def test_preset_plan_returns_independent_copies(self):
        plan = kit.preset_plan('2ch-bookshelf')
        plan['outputs']['main_left']['delay_ms'] = 99.0
        self.assertEqual(0.0, kit.preset_plan('2ch-bookshelf')['outputs']['main_left']['delay_ms'])

    def test_unknown_preset_is_a_key_error(self):
        with self.assertRaises(KeyError):
            kit.preset_plan('5.1')

    def test_channel_counts_follow_the_layout(self):
        for name, count in zip(SAFE, (2, 3, 4)):
            with self.subTest(name=name):
                config = kit.build_config(kit.preset_plan(name))
                self.assertEqual(count, config['devices']['playback']['channels'])

    def test_roles_are_those_of_the_audio_config_layouts(self):
        from garage_audio import audio_config
        for layout, (_, routes) in kit.LAYOUTS.items():
            with self.subTest(layout=layout):
                device_layout = {'stereo': '2.0'}.get(layout, layout)     # the device policy calls stereo 2.0
                self.assertEqual(set(audio_config.LAYOUTS[device_layout]), {role for role, _ in routes})

    def test_config_uses_placeholder_devices_only(self):
        for name in SAFE:
            devices = kit.build_config(kit.preset_plan(name))['devices']
            self.assertEqual('hw:CAPTURE_PLACEHOLDER', devices['capture']['device'])
            self.assertEqual('hw:PLAYBACK_PLACEHOLDER', devices['playback']['device'])


class Contract(Base):
    def check(self, key, value, ok):
        plan = change('2ch-bookshelf', ('contract', key), value)
        if ok:
            self.assertPasses(plan)
        else:
            self.assertFails(plan, 'contract', key)

    def test_boot_mode_0644(self):
        self.check('audio_boot_mode', '0644', False)

    def test_boot_mode_integer(self):
        self.check('audio_boot_mode', 0o600, False)

    def test_boot_mode_short_text(self):
        self.check('audio_boot_mode', '600', False)

    def test_device_mode_0600(self):
        self.check('docker_device_mode', '0600', False)

    def test_device_mode_0644(self):
        self.check('docker_device_mode', '0644', False)

    def test_restart_always(self):
        self.check('systemd_restart', 'always', False)

    def test_restart_on_failure(self):
        self.check('systemd_restart', 'on-failure', False)

    def test_restart_boolean_false(self):
        self.check('systemd_restart', False, False)

    def test_play_cap_at_limit(self):
        self.check('play_cap_minutes', 240, True)

    def test_play_cap_shorter(self):
        self.check('play_cap_minutes', 30, True)

    def test_play_cap_over_limit(self):
        self.check('play_cap_minutes', 241, False)

    def test_play_cap_just_over_limit(self):
        self.check('play_cap_minutes', 240.001, False)

    def test_play_cap_zero(self):
        self.check('play_cap_minutes', 0, False)

    def test_play_cap_negative(self):
        self.check('play_cap_minutes', -1, False)

    def test_play_cap_bool(self):
        self.check('play_cap_minutes', True, False)

    def test_play_cap_text(self):
        self.check('play_cap_minutes', '240', False)

    def test_play_cap_nan(self):
        self.check('play_cap_minutes', math.nan, False)

    def test_each_missing_key_fails(self):
        for key in kit.CONTRACT_KEYS:
            with self.subTest(key=key):
                self.assertFails(drop('2ch-bookshelf', ('contract', key)), 'contract', key)

    def test_missing_contract(self):
        self.assertFails(drop('2ch-bookshelf', ('contract',)), 'contract', 'must be an object')

    def test_contract_of_wrong_type(self):
        self.assertFails(change('2ch-bookshelf', ('contract',), ['no']), 'contract', 'must be an object')

    def test_unknown_contract_key(self):
        self.assertFails(change('2ch-bookshelf', ('contract', 'restart_override'), 'always'), 'contract',
                         'unknown key')


class Levels(Base):
    def check(self, key, name, value, ok):
        plan = change('2ch-bookshelf', (key,), value)
        if ok:
            self.assertPasses(plan)
        else:
            self.assertFails(plan, name, key)

    def test_identify_at_ceiling(self):
        self.check('identify_dbfs', 'identify', -20.0, True)

    def test_identify_below_ceiling(self):
        self.check('identify_dbfs', 'identify', -20.01, True)

    def test_identify_just_above_ceiling(self):
        self.check('identify_dbfs', 'identify', -19.99, False)

    def test_identify_full_scale(self):
        self.check('identify_dbfs', 'identify', 0, False)

    def test_identify_positive(self):
        self.check('identify_dbfs', 'identify', 30, False)

    def test_sweep_at_ceiling(self):
        self.check('sweep_dbfs', 'sweep', -12.0, True)

    def test_sweep_below_ceiling(self):
        self.check('sweep_dbfs', 'sweep', -12.01, True)

    def test_sweep_just_above_ceiling(self):
        self.check('sweep_dbfs', 'sweep', -11.99, False)

    def test_sweep_full_scale(self):
        self.check('sweep_dbfs', 'sweep', 0.0, False)

    def test_sweep_ceiling_is_not_the_identify_ceiling(self):
        self.assertFails(change('2ch-bookshelf', ('identify_dbfs',), -12.0), 'identify')

    def test_invalid_levels(self):
        for key, name in (('identify_dbfs', 'identify'), ('sweep_dbfs', 'sweep')):
            for value in (None, True, False, '-30', [], {}, math.nan, math.inf, -math.inf, -10 ** 400):
                with self.subTest(key=key, value=repr(value)[:20]):
                    self.assertFails(change('2ch-bookshelf', (key,), value), name, key)

    def test_missing_levels(self):
        self.assertFails(drop('2ch-bookshelf', ('identify_dbfs',)), 'identify')
        self.assertFails(drop('2ch-bookshelf', ('sweep_dbfs',)), 'sweep')


class Limiter(Base):
    def test_upper_bound(self):
        self.assertPasses(change('2ch-bookshelf', ('limiter_dbfs',), -0.1))

    def test_lower_bound(self):
        self.assertPasses(change('2ch-bookshelf', ('limiter_dbfs',), -12.0))

    def test_above_upper_bound(self):
        self.assertFails(change('2ch-bookshelf', ('limiter_dbfs',), -0.09), 'dsp_config', 'limiter')

    def test_below_lower_bound(self):
        self.assertFails(change('2ch-bookshelf', ('limiter_dbfs',), -12.01), 'dsp_config', 'limiter')

    def test_zero(self):
        self.assertFails(change('2ch-bookshelf', ('limiter_dbfs',), 0.0), 'dsp_config', 'limiter')

    def test_positive_is_also_found_by_the_linter(self):
        self.assertFails(change('2ch-bookshelf', ('limiter_dbfs',), 3.0), 'dsp_config', 'dsp_linter')

    def test_missing(self):
        self.assertFails(drop('2ch-bookshelf', ('limiter_dbfs',)), 'dsp_config', 'limiter_dbfs')

    def test_soft_clip(self):
        errors = bounds('2ch-bookshelf', lambda c: c['filters']['limiter']['parameters'].update(soft_clip=True))
        self.assertIn('limiter', ' '.join(errors))

    def test_limiter_removed_from_one_output(self):
        errors = bounds('2.1-ported-sub', lambda c: c['pipeline'][3]['names'].remove('limiter'))
        self.assertIn('sub_1: exactly one limiter', ' '.join(errors))

    def test_limiter_not_last(self):
        errors = bounds('2ch-bookshelf', lambda c: c['pipeline'][1]['names'].reverse())
        self.assertIn('last filter', ' '.join(errors))

    def test_two_limiters(self):
        errors = bounds('2ch-bookshelf', lambda c: c['pipeline'][1]['names'].append('limiter'))
        self.assertIn('exactly one limiter', ' '.join(errors))


class Equalizer(Base):
    def plan(self, **values):
        return change('2ch-bookshelf', ('outputs', 'main_right', 'eq'), [band(**values)])

    def test_zero_gain(self):
        self.assertPasses(self.plan(gain=0.0))

    def test_small_boost(self):
        self.assertFails(self.plan(gain=0.01), 'dsp_config', 'only cut')

    def test_low_shelf_boost(self):
        self.assertFails(self.plan(kind='Lowshelf', gain=2.0), 'dsp_config', 'only cut')

    def test_high_shelf_boost(self):
        self.assertFails(self.plan(kind='Highshelf', gain=2.0), 'dsp_config', 'only cut')

    def test_shelf_q_at_bound(self):
        self.assertPasses(self.plan(kind='Lowshelf', q=0.7071))

    def test_low_shelf_q_above_bound(self):
        self.assertFails(self.plan(kind='Lowshelf', q=0.7072), 'dsp_config', 'shelf')

    def test_high_shelf_q_above_bound(self):
        self.assertFails(self.plan(kind='Highshelf', q=1.0), 'dsp_config', 'shelf')

    def test_peaking_q_may_be_higher_than_a_shelf_q(self):
        self.assertPasses(self.plan(q=4.0))

    def test_unsupported_types(self):
        for kind in ('LowshelfFO', 'Peak', 'Gain', 'LinkwitzTransform', 'Free', None, 3):
            with self.subTest(kind=kind):
                self.assertFails(self.plan(kind=kind), 'dsp_config', 'type')

    def test_invalid_numbers(self):
        for key in ('freq', 'q', 'gain'):
            for value in (None, True, 'x', math.nan, math.inf, -math.inf):
                with self.subTest(key=key, value=value):
                    self.assertFails(self.plan(**{key: value}), 'dsp_config', 'finite number')

    def test_frequency_range(self):
        for value in (9.9, 20000.1, 0, -100):
            with self.subTest(value=value):
                self.assertFails(self.plan(freq=value), 'dsp_config', 'freq')

    def test_zero_q(self):
        self.assertFails(self.plan(q=0), 'dsp_config', '.q')

    def test_extra_band_key(self):
        bad = dict(band(), slope=12)
        self.assertFails(change('2ch-bookshelf', ('outputs', 'main_left', 'eq'), [bad]), 'dsp_config', 'unknown keys')

    def test_missing_band_key(self):
        for key in ('type', 'freq', 'q', 'gain_db'):
            bad = band()
            del bad[key]
            with self.subTest(key=key):
                self.assertFails(change('2ch-bookshelf', ('outputs', 'main_left', 'eq'), [bad]), 'dsp_config', key[:4])

    def test_band_count_limit(self):
        path = ('outputs', 'main_left', 'eq')
        self.assertPasses(change('2ch-bookshelf', path, [band()] * 6))
        self.assertFails(change('2ch-bookshelf', path, [band()] * 7), 'dsp_config', 'at most')

    def test_eq_not_a_list(self):
        self.assertFails(change('2ch-bookshelf', ('outputs', 'main_left', 'eq'), band()), 'dsp_config', 'list')

    def test_eq_may_be_left_out(self):
        self.assertPasses(drop('2ch-bookshelf', ('outputs', 'main_left', 'eq')))


class Delay(Base):
    def plan(self, value):
        return change('2ch-bookshelf', ('outputs', 'main_left', 'delay_ms'), value)

    def test_zero(self):
        self.assertPasses(self.plan(0))

    def test_at_maximum(self):
        self.assertPasses(self.plan(20.0))

    def test_above_maximum(self):
        self.assertFails(self.plan(20.01), 'dsp_config', 'delay')

    def test_negative(self):
        self.assertFails(self.plan(-0.01), 'dsp_config', 'delay')

    def test_invalid(self):
        for value in (None, True, '1', math.nan, math.inf, -math.inf):
            with self.subTest(value=value):
                self.assertFails(self.plan(value), 'dsp_config', 'delay_ms')

    def test_missing(self):
        self.assertFails(drop('2ch-bookshelf', ('outputs', 'main_left', 'delay_ms')), 'dsp_config', 'delay_ms')

    def test_chained_delays_are_added_up(self):
        def mutate(config):
            config['filters']['extra'] = {'type': 'Delay', 'parameters': {'delay': 15.0, 'unit': 'ms'}}
            config['filters']['main_left_delay']['parameters']['delay'] = 15.0
            config['pipeline'][1]['names'].insert(0, 'extra')
        self.assertIn('add up', ' '.join(bounds('2ch-bookshelf', mutate)))

    def test_delay_in_samples_is_refused(self):
        errors = bounds('2ch-bookshelf', lambda c: c['filters']['main_left_delay']['parameters'].update(unit='samples'))
        self.assertIn('delay', ' '.join(errors))


class Tweeter(Base):
    def plan(self, value, role='high_left'):
        return change('biamp-tweeter-woofer', ('outputs', role, 'highpass_hz'), value)

    def test_at_floor(self):
        self.assertPasses(self.plan(800.0))

    def test_below_floor_on_each_tweeter(self):
        for role in ('high_left', 'high_right'):
            with self.subTest(role=role):
                self.assertFails(self.plan(799.9, role), 'dsp_config', f'{role}: a tweeter needs')

    def test_below_floor_is_also_found_by_the_linter(self):
        self.assertFails(self.plan(100.0), 'dsp_config', 'dsp_linter')

    def test_no_highpass(self):
        self.assertFails(drop('biamp-tweeter-woofer', ('outputs', 'high_right', 'highpass_hz')), 'dsp_config',
                         'high_right: a tweeter needs')

    def test_lowpass_alone_does_not_protect(self):
        plan = drop('biamp-tweeter-woofer', ('outputs', 'high_left', 'highpass_hz'))
        plan['outputs']['high_left']['lowpass_hz'] = 5000.0
        self.assertFails(plan, 'dsp_config', 'high_left: a tweeter needs')

    def test_enclosure_is_refused_on_a_tweeter(self):
        self.assertFails(change('biamp-tweeter-woofer', ('outputs', 'high_left', 'enclosure'), 'sealed'),
                         'dsp_config', 'tweeter takes no')

    def test_swapped_outputs(self):
        plan = kit.preset_plan('biamp-tweeter-woofer')
        outputs = plan['outputs']
        outputs['high_left'], outputs['low_left'] = outputs['low_left'], outputs['high_left']
        self.assertFails(plan, 'dsp_config', 'high_left')

    def test_woofer_with_a_tweeter_highpass(self):
        self.assertFails(change('biamp-tweeter-woofer', ('outputs', 'low_left', 'highpass_hz'), 800.0),
                         'dsp_config', 'swapped')

    def test_woofer_needs_a_lowpass(self):
        self.assertFails(drop('biamp-tweeter-woofer', ('outputs', 'low_right', 'lowpass_hz')), 'dsp_config',
                         'low_right: a woofer or subwoofer needs a low-pass')

    def test_mixer_sends_the_same_capture_channel_to_both_drivers(self):
        mapping = kit.build_config(kit.preset_plan('biamp-tweeter-woofer'))['mixers']['route']['mapping']
        self.assertEqual([0, 1, 0, 1], [row['sources'][0]['channel'] for row in mapping])


class Subsonic(Base):
    def plan(self, tuning, highpass):
        plan = change('2.1-ported-sub', ('outputs', 'sub_1', 'port_tuning_hz'), tuning)
        plan['outputs']['sub_1']['highpass_hz'] = highpass
        return plan

    def test_at_share_of_tuning(self):
        self.assertPasses(self.plan(32.0, 24.0))

    def test_below_share_of_tuning(self):
        self.assertFails(self.plan(32.0, 23.99), 'dsp_config', 'subsonic')

    def test_kit_is_stricter_than_the_linter(self):
        errors = kit.evaluate(self.plan(40.0, 27.0))['stages'][3]['errors']
        self.assertTrue(errors)
        self.assertFalse([text for text in errors if text.startswith('dsp_linter')], errors)

    def test_floor_for_low_tuning(self):
        self.assertPasses(self.plan(20.0, 18.0))

    def test_below_floor_for_low_tuning(self):
        self.assertFails(self.plan(20.0, 17.9), 'dsp_config', '18 Hz')

    def test_no_highpass(self):
        self.assertFails(drop('2.1-ported-sub', ('outputs', 'sub_1', 'highpass_hz')), 'dsp_config', 'subsonic')

    def test_ported_without_tuning(self):
        self.assertFails(drop('2.1-ported-sub', ('outputs', 'sub_1', 'port_tuning_hz')), 'dsp_config',
                         'port_tuning_hz')

    def test_tuning_out_of_range_or_invalid(self):
        for value in (4.9, 200.1, 0, -32, None, True, '32', math.nan, math.inf):
            with self.subTest(value=value):
                self.assertFails(self.plan(value, 25.0), 'dsp_config', 'port_tuning_hz')

    def test_sealed_with_tuning(self):
        self.assertFails(change('2ch-bookshelf', ('outputs', 'main_left', 'port_tuning_hz'), 40.0), 'dsp_config',
                         'only for a ported')

    def test_missing_or_unknown_enclosure(self):
        path = ('outputs', 'sub_1', 'enclosure')
        self.assertFails(drop('2.1-ported-sub', path), 'dsp_config', 'enclosure')
        self.assertFails(change('2.1-ported-sub', path, 'bandpass'), 'dsp_config', 'enclosure')

    def test_ported_main_needs_protection_too(self):
        plan = change('2ch-bookshelf', ('outputs', 'main_right', 'enclosure'), 'ported')
        plan['outputs']['main_right'].update(port_tuning_hz=80.0, highpass_hz=45.0)
        self.assertFails(plan, 'dsp_config', 'main_right: a ported')

    def test_different_tunings_are_each_checked(self):
        plan = change('2ch-bookshelf', ('outputs', 'main_left', 'enclosure'), 'ported')
        plan['outputs']['main_left'].update(port_tuning_hz=40.0, highpass_hz=45.0)
        plan['outputs']['main_right'].update(enclosure='ported', port_tuning_hz=80.0, highpass_hz=45.0)
        errors = '\n'.join(kit.evaluate(plan)['stages'][3]['errors'])
        self.assertIn('main_right: a ported', errors)
        self.assertNotIn('main_left: a ported', errors)


class Routing(Base):
    def test_sub_needs_a_lowpass(self):
        self.assertFails(drop('2.1-ported-sub', ('outputs', 'sub_1', 'lowpass_hz')), 'dsp_config', 'low-pass')

    def test_highpass_must_be_below_lowpass(self):
        self.assertFails(change('2.1-ported-sub', ('outputs', 'sub_1', 'lowpass_hz'), 25.0), 'dsp_config',
                         'below the low-pass')

    def test_omitted_output(self):
        for name in SAFE:
            for role in kit.preset_plan(name)['outputs']:
                with self.subTest(name=name, role=role):
                    self.assertFails(drop(name, ('outputs', role)), 'dsp_config', f'missing {role}')

    def test_mislabelled_output(self):
        plan = kit.preset_plan('2.1-ported-sub')
        plan['outputs']['main_3'] = plan['outputs'].pop('sub_1')
        self.assertFails(plan, 'dsp_config', 'unknown keys')

    def test_extra_output(self):
        plan = change('2ch-bookshelf', ('outputs', 'sub_1'), {'delay_ms': 0})
        self.assertFails(plan, 'dsp_config', 'unknown keys')

    def test_summed_sub_stays_at_unity(self):
        row = kit.build_config(kit.preset_plan('2.1-ported-sub'))['mixers']['route']['mapping'][2]
        self.assertEqual([0, 1], [source['channel'] for source in row['sources']])
        self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in row['sources']), kit.MIX_HEADROOM)

    def test_summed_sub_at_unity_each_is_refused(self):
        def mutate(config):
            for source in config['mixers']['route']['mapping'][2]['sources']:
                source['gain'] = 0.0
        self.assertIn('add up to more than 0 dB', ' '.join(bounds('2.1-ported-sub', mutate)))

    def test_positive_mixer_gain(self):
        errors = bounds('2ch-bookshelf',
                        lambda c: c['mixers']['route']['mapping'][0]['sources'][0].update(gain=6.0))
        self.assertIn('gain above 0 dB', ' '.join(errors))

    def test_nan_mixer_gain(self):
        errors = bounds('2ch-bookshelf',
                        lambda c: c['mixers']['route']['mapping'][0]['sources'][0].update(gain=math.nan))
        self.assertIn('not a number', ' '.join(errors))

    def test_extra_source_on_a_tweeter(self):
        errors = bounds('biamp-tweeter-woofer', lambda c: c['mixers']['route']['mapping'][0]['sources'].append(
            {'channel': 1, 'gain': -6.02}))
        self.assertIn('not fed by', ' '.join(errors))

    def test_swapped_mixer_labels(self):
        errors = bounds('biamp-tweeter-woofer', lambda c: c['mixers']['route']['labels'].reverse())
        self.assertIn('do not match the layout', ' '.join(errors))


class HiddenGain(Base):
    """Gain or processing that the kit never builds must be refused if it is in the configuration."""

    def refuse(self, mutate, preset='2ch-bookshelf'):
        self.assertTrue(bounds(preset, mutate))

    def test_unchanged_configuration_is_clean(self):
        for name in SAFE:
            self.assertEqual([], bounds(name, lambda c: None))

    def test_compressor_processor(self):
        self.refuse(lambda c: c.update(processors={'comp': {'type': 'Compressor',
                                                            'parameters': {'makeup_gain': 24}}}))

    def test_compressor_pipeline_step(self):
        self.refuse(lambda c: c['pipeline'].append({'type': 'Processor', 'name': 'comp'}))

    def test_gain_filter(self):
        self.refuse(lambda c: c['filters'].update(boost={'type': 'Gain', 'parameters': {'gain': 12}}))

    def test_volume_filter(self):
        self.refuse(lambda c: c['filters'].update(vol={'type': 'Volume', 'parameters': {}}))

    def test_volume_limit_in_devices(self):
        self.refuse(lambda c: c['devices'].update(volume_limit=20))

    def test_free_biquad(self):
        self.refuse(lambda c: c['filters'].update(free={'type': 'Biquad', 'parameters': {'type': 'Free'}}))

    def test_second_mixer(self):
        self.refuse(lambda c: c['mixers'].update(boost=c['mixers']['route']))

    def test_crossover_of_another_order(self):
        self.refuse(lambda c: c['filters']['main_left_highpass']['parameters'].update(order=2))

    def test_bypass_step_replacing_a_filter_step(self):
        self.refuse(lambda c: c['pipeline'].__setitem__(1, {'type': 'Filter', 'channels': [0], 'names': [],
                                                            'bypassed': True}))

    def test_unprotected_extra_step(self):
        self.refuse(lambda c: c['pipeline'].append({'type': 'Filter', 'channels': [0], 'names': ['limiter']}))

    def test_unknown_filter_name(self):
        self.refuse(lambda c: c['pipeline'][1]['names'].insert(0, 'missing'))

    def test_malformed_sections_do_not_raise(self):
        for key in ('devices', 'filters', 'mixers', 'pipeline'):
            for value in (None, 1, 'x', []):
                with self.subTest(key=key, value=value):
                    self.refuse(lambda c: c.update({key: value}))


class Linter(Base):
    def test_safe_presets_are_clean(self):
        for name in SAFE:
            with self.subTest(name=name):
                plan = kit.preset_plan(name)
                layout, specs = kit.output_specs(plan)
                tunings = {r: s['port_tuning_hz'] for r, s in specs.items() if s['port_tuning_hz'] is not None}
                self.assertEqual([], kit.lint_config(kit.build_config(plan), layout, tunings))

    def test_linter_is_given_the_biamp_contract(self):
        with mock.patch.object(kit.dsp_linter, 'lint_dsp_config',
                               return_value={'safe': True, 'violations': []}) as lint:
            kit.evaluate(kit.preset_plan('biamp-tweeter-woofer'))
        options = lint.call_args.kwargs
        self.assertEqual('biamp', options['speaker_mode'])
        self.assertEqual(['high_left', 'high_right'], options['tweeter_channels'])
        self.assertEqual(800.0, options['tweeter_hpf_floor_hz'])

    def test_linter_violation_fails_the_stage(self):
        with mock.patch.object(kit.dsp_linter, 'lint_dsp_config',
                               return_value={'safe': False, 'violations': ['planted']}):
            self.assertFails(kit.preset_plan('2ch-bookshelf'), 'dsp_config', 'dsp_linter: planted')

    def test_unsafe_without_violations_still_fails(self):
        with mock.patch.object(kit.dsp_linter, 'lint_dsp_config',
                               return_value={'safe': False, 'violations': []}):
            self.assertFails(kit.preset_plan('2ch-bookshelf'), 'dsp_config', 'not safe')

    def test_linter_crash_fails_closed(self):
        with mock.patch.object(kit.dsp_linter, 'lint_dsp_config', side_effect=RuntimeError('boom')):
            self.assertFails(kit.preset_plan('2ch-bookshelf'), 'dsp_config', 'RuntimeError')


class Rollback(Base):
    def test_digest_is_sha256_of_canonical_config(self):
        for name in SAFE:
            with self.subTest(name=name):
                report = kit.evaluate(kit.preset_plan(name))
                data = json.dumps(report['config'], sort_keys=True, separators=(',', ':')).encode()
                self.assertEqual(hashlib.sha256(data).hexdigest(), report['rollback_manifest']['digest'])
                self.assertEqual(len(data), report['rollback_manifest']['bytes'])

    def test_digest_is_repeatable(self):
        first = kit.evaluate(kit.preset_plan('2.1-ported-sub'))['rollback_manifest']
        self.assertEqual(first, kit.evaluate(kit.preset_plan('2.1-ported-sub'))['rollback_manifest'])

    def test_key_order_does_not_matter(self):
        plan = kit.preset_plan('2ch-bookshelf')
        reordered = dict(reversed(list(plan.items())))
        self.assertEqual(kit.evaluate(plan)['rollback_manifest'], kit.evaluate(reordered)['rollback_manifest'])

    def test_int_and_float_give_the_same_digest(self):
        self.assertEqual(
            kit.evaluate(change('2ch-bookshelf', ('limiter_dbfs',), -3))['rollback_manifest'],
            kit.evaluate(change('2ch-bookshelf', ('limiter_dbfs',), -3.0))['rollback_manifest'])

    def test_changed_value_changes_digest(self):
        self.assertNotEqual(
            kit.evaluate(kit.preset_plan('2ch-bookshelf'))['rollback_manifest']['digest'],
            kit.evaluate(change('2ch-bookshelf', ('limiter_dbfs',), -4.0))['rollback_manifest']['digest'])

    def test_no_manifest_after_an_earlier_failure(self):
        report = kit.evaluate(change('2ch-bookshelf', ('sweep_dbfs',), 0))
        self.assertEqual(['sweep', 'rollback'], failed(report))
        self.assertIsNone(report['rollback_manifest'])

    def test_manifest_says_what_it_does_not_cover(self):
        report = kit.evaluate(kit.preset_plan('2ch-bookshelf'))
        self.assertIn('not the state of any device', report['rollback_manifest']['covers'])

    def test_canonical_bytes_refuses_nan(self):
        with self.assertRaises(ValueError):
            kit.canonical_bytes({'x': math.nan})


class PlanShape(Base):
    def test_schema_version(self):
        for value in (0, 2, '1', 1.0, True, None):
            with self.subTest(value=value):
                self.assertFails(change('2ch-bookshelf', ('schema_version',), value), 'dsp_config', 'schema_version')

    def test_unknown_plan_key(self):
        self.assertFails(change('2ch-bookshelf', ('master_gain_db',), 12), 'dsp_config', 'unknown key')

    def test_layout(self):
        for value in ('mono', '5.1', None, 2, [], {}):
            with self.subTest(value=value):
                self.assertFails(change('2ch-bookshelf', ('layout',), value), 'dsp_config', 'layout')

    def test_sample_rates(self):
        for value in kit.SAMPLE_RATES:
            self.assertPasses(change('2ch-bookshelf', ('sample_rate_hz',), value))
        for value in (0, 22050, 192000, 48000.0, '48000', True, None):
            with self.subTest(value=value):
                self.assertFails(change('2ch-bookshelf', ('sample_rate_hz',), value), 'dsp_config', 'sample_rate_hz')

    def test_outputs_of_wrong_type(self):
        for value in (None, [], 'main_left', 3):
            with self.subTest(value=value):
                self.assertFails(change('2ch-bookshelf', ('outputs',), value), 'dsp_config', 'outputs')

    def test_output_of_wrong_type_or_with_extra_keys(self):
        path = ('outputs', 'main_left')
        self.assertFails(change('2ch-bookshelf', path, []), 'dsp_config', 'must be an object')
        self.assertFails(change('2ch-bookshelf', ('outputs', 'main_left', 'gain_db'), 6), 'dsp_config', 'unknown keys')

    def test_crossover_frequencies_invalid(self):
        for key in ('highpass_hz', 'lowpass_hz'):
            for value in (None, True, '80', 9.0, 20001.0, math.nan, math.inf):
                with self.subTest(key=key, value=value):
                    self.assertFails(change('2.1-ported-sub', ('outputs', 'sub_1', key), value), 'dsp_config', key)

    def test_name_that_is_not_printable_is_left_out(self):
        for value in ('a\x1b[2Jb', 'x' * 129, 5, None):
            with self.subTest(value=repr(value)[:20]):
                self.assertIsNone(kit.evaluate(change('2ch-bookshelf', ('name',), value))['plan'])

    def test_empty_plan_fails_every_stage(self):
        self.assertEqual([item[0] for item in kit.STAGES], failed(kit.evaluate({})))

    def test_report_never_claims_hardware_or_apply(self):
        for name in kit.PRESETS:
            report = kit.evaluate(kit.preset_plan(name))
            self.assertIs(False, report['applied'])
            self.assertIs(False, report['hardware_verified'])
            self.assertIn('does not make real hardware safe', report['notice'])


class WorkerLimits(Base):
    """The equalizer and crossover limits of the device worker (garage_audio.audio_config)."""

    def eq(self, preset, role, *bands):
        return change(preset, ('outputs', role, 'eq'), list(bands))

    def check(self, accepted, refused):
        for plan in accepted:
            self.assertPasses(plan)
        for plan in refused:
            self.assertFails(plan, 'dsp_config', 'device worker')

    def test_equalizer_ranges(self):
        def main(**values):
            return self.eq('2ch-bookshelf', 'main_left', band(**values))
        self.check([main(q=0.5), main(q=10), main(freq=20), main(freq=1000), main(gain=-12),
                    main(kind='Lowshelf', q=0.4, freq=500), main(kind='Highshelf', freq=1000),
                    main(kind='Highshelf', freq=16000)],
                   [main(q=0.49), main(q=10.01), main(freq=19.9), main(freq=1000.1),
                    main(kind='Lowshelf', q=0.39), main(kind='Lowshelf', freq=500.1),
                    main(kind='Highshelf', freq=999), main(kind='Highshelf', freq=16001)])
        self.assertFails(main(gain=-12.01), 'dsp_config', 'from -12 to 0 dB')

    def test_one_shelf_of_each_kind(self):
        for kind, freq in (('Lowshelf', 100), ('Highshelf', 5000)):
            shelf = band(kind=kind, freq=freq)
            self.check([], [self.eq('2ch-bookshelf', 'main_left', shelf, shelf)])

    def test_subwoofer_equalizer(self):
        def sub(**values):
            return self.eq('2.1-ported-sub', 'sub_1', band(**values))
        self.check([sub(freq=300)], [sub(freq=300.1), sub(kind='Highshelf', freq=5000)])

    def test_crossover_corners(self):
        def corner(preset, role, key, value):
            return change(preset, ('outputs', role, key), value)
        sub = lambda value: corner('2.1-ported-sub', 'sub_1', 'lowpass_hz', value)
        woofer = lambda value: corner('biamp-tweeter-woofer', 'low_left', 'lowpass_hz', value)
        tweeter = lambda value: corner('biamp-tweeter-woofer', 'high_left', 'highpass_hz', value)
        mains = lambda value: corner('2.1-ported-sub', 'main_left', 'highpass_hz', value)
        self.check([sub(40), sub(200), woofer(400), woofer(8000), tweeter(8000), mains(40), mains(160)],
                   [sub(39.9), sub(200.1), sub(20000), woofer(399), woofer(8001), woofer(20000), tweeter(8001),
                    mains(39.9), mains(160.1)])

    def test_stereo_mains_highpass_is_not_a_crossover(self):
        self.assertPasses(change('2ch-bookshelf', ('outputs', 'main_left', 'highpass_hz'), 30))


class PlanFiles(Base):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, data):
        path = self.folder / 'plan.json'
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return str(path)


class Loading(PlanFiles):
    def refused(self, data, text):
        with self.assertRaisesRegex(kit.PlanError, text):
            kit.load_plan(self.write(data))

    def test_round_trip(self):
        plan = kit.preset_plan('2.1-ported-sub')
        self.assertEqual(plan, kit.load_plan(self.write(json.dumps(plan))))

    def test_nan_and_infinity_literals(self):
        for token in ('NaN', 'Infinity', '-Infinity'):
            with self.subTest(token=token):
                self.refused('{"sweep_dbfs": %s}' % token, 'not a number')

    def test_overflowing_literal_is_refused_by_the_stage(self):
        text = json.dumps(kit.preset_plan('2ch-bookshelf')).replace('"sweep_dbfs": -18.0', '"sweep_dbfs": -1e999')
        self.assertFails(kit.load_plan(self.write(text)), 'sweep')

    def test_duplicate_key(self):
        self.refused('{"sweep_dbfs": 0, "sweep_dbfs": -18}', 'twice')

    def test_malformed_json(self):
        for text in ('', '{', 'plan', '{"a":1,}'):
            with self.subTest(text=text):
                self.refused(text, 'not valid JSON')

    def test_deep_nesting(self):
        self.refused('[' * 30000, 'not valid JSON|must be a JSON object')

    def test_not_an_object(self):
        for text in ('[]', '3', '"plan"', 'null'):
            with self.subTest(text=text):
                self.refused(text, 'must be a JSON object')

    def test_not_utf8(self):
        self.refused(b'\xff\xfe{}', 'UTF-8')

    def test_too_large(self):
        self.refused(b' ' * (kit.MAX_PLAN_BYTES + 1), 'larger than')

    def test_missing_file(self):
        with self.assertRaisesRegex(kit.PlanError, 'cannot be read'):
            kit.load_plan(str(self.folder / 'absent.json'))

    def test_directory(self):
        with self.assertRaisesRegex(kit.PlanError, 'not a regular file'):
            kit.load_plan(str(self.folder))

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs a FIFO')
    def test_fifo_is_refused_without_blocking(self):
        path = self.folder / 'pipe'
        os.mkfifo(path)
        with self.assertRaisesRegex(kit.PlanError, 'not a regular file'):
            kit.load_plan(str(path))


class CommandLine(PlanFiles):
    def test_exit_codes_of_presets(self):
        for name, wanted in zip(kit.PRESETS, (0, 0, 0, 2)):
            with self.subTest(name=name):
                self.assertEqual(wanted, run_main('--preset', name)[0])

    def test_text_output_lists_five_stages(self):
        out = run_main('--preset', '2ch-bookshelf')[1]
        self.assertEqual(5, len(re.findall(r'^\[\d/5\] PASS', out, re.MULTILINE)))
        self.assertIn('PASS (offline values only)', out)
        self.assertIn(kit.NOTICE, out)

    def test_text_output_of_a_failure(self):
        out = run_main('--preset', 'unsafe-commissioning')[1]
        self.assertIn('FAIL - do not use this plan', out)
        self.assertNotIn('SHA-256 of', out)

    def test_json_output(self):
        code, out, _ = run_main('--preset', 'biamp-tweeter-woofer', '--json')
        report = json.loads(out)
        self.assertEqual((0, True, 5), (code, report['ok'], len(report['stages'])))

    def test_json_output_of_a_failure(self):
        code, out, _ = run_main('--preset', 'unsafe-commissioning', '--json')
        self.assertEqual((2, False, None), (code, json.loads(out)['ok'], json.loads(out)['config']))

    def test_list_presets(self):
        code, out, _ = run_main('--list-presets')
        self.assertEqual(0, code)
        for name in kit.PRESETS:
            self.assertIn(name, out)

    def test_list_presets_json(self):
        self.assertEqual(set(kit.PRESETS), set(json.loads(run_main('--list-presets', '--json')[1])['presets']))

    def test_custom_plan_passes(self):
        path = self.write(json.dumps(kit.preset_plan('2ch-bookshelf')))
        self.assertEqual(0, run_main('--plan', path)[0])

    def test_custom_plan_fails(self):
        path = self.write(json.dumps(change('2ch-bookshelf', ('identify_dbfs',), -6)))
        self.assertEqual(2, run_main('--plan', path)[0])

    def test_unreadable_plan(self):
        code, out, err = run_main('--plan', str(self.folder / 'absent.json'))
        self.assertEqual((2, ''), (code, err))
        self.assertIn('RESULT: FAIL', out)
        self.assertNotIn('Traceback', out)

    def test_unreadable_plan_json(self):
        code, out, _ = run_main('--plan', self.write('{'), '--json')
        self.assertEqual((2, False), (code, json.loads(out)['ok']))

    def test_unexpected_error_fails_closed(self):
        with mock.patch.object(kit, 'evaluate', side_effect=RuntimeError('private detail')):
            code, out, _ = run_main('--preset', '2ch-bookshelf')
        self.assertEqual(2, code)
        self.assertNotIn('private detail', out)

    def test_wrong_arguments_exit_2(self):
        for argv in ((), ('--preset', 'nope'), ('--preset', '2ch-bookshelf', '--list-presets'),
                     ('--pre', '2ch-bookshelf'), ('--apply',)):
            with self.subTest(argv=argv):
                self.assertEqual(2, run_main(*argv)[0])

    def test_real_process(self):
        for name, wanted in (('2ch-bookshelf', 0), ('unsafe-commissioning', 2)):
            done = subprocess.run([sys.executable, '-B', str(KIT), '--preset', name], cwd=self.folder,
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual((wanted, ''), (done.returncode, done.stderr))

    def test_ascii_output_of_a_plan_with_other_characters(self):
        passing = change('2ch-bookshelf', ('name',), 'Gar\u00e4ge')
        failing = change('2ch-bookshelf', ('name',), 'Gar\u00e4ge')
        failing['identify_dbfs'] = -6
        environment = dict(os.environ, PYTHONIOENCODING='ascii')
        for plan, wanted in ((passing, 0), (failing, 2)):
            path = self.write(json.dumps(plan, ensure_ascii=False).encode('utf-8'))
            for extra in ((), ('--json',)):
                with self.subTest(wanted=wanted, extra=extra):
                    done = subprocess.run([sys.executable, '-B', str(KIT), '--plan', path, *extra],
                                          env=environment, capture_output=True, timeout=60)
                    self.assertEqual((wanted, b''), (done.returncode, done.stderr))
                    out = done.stdout.decode('ascii')
                    if extra:
                        self.assertEqual('Gar\u00e4ge', json.loads(out)['plan'])
                    else:
                        self.assertIn(r'Gar\xe4ge', out)

    def test_ascii_output_of_an_error_message(self):
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding='ascii')
        with mock.patch.object(kit, 'evaluate', side_effect=kit.PlanError('Gar\u00e4ge')), \
                contextlib.redirect_stdout(out):
            code = kit.main(['--preset', '2ch-bookshelf'])
            out.flush()
        self.assertEqual(2, code)
        self.assertIn(rb'Gar\xe4ge', raw.getvalue())


class Repository(unittest.TestCase):
    def test_listed_in_the_synthetic_tests(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        TESTS = re.findall(r"^    '(\w+\.py)',$", text, re.MULTILINE)
        self.assertIn("first_hour_kit.py", TESTS)

    def test_kit_imports_only_the_standard_library_and_this_project(self):
        names = re.findall(r'^(?:from|import) (\w+)', KIT.read_text(encoding='utf-8'), re.MULTILINE)
        self.assertEqual([], [n for n in names if n not in sys.stdlib_module_names and n != 'garage_audio'])

    def test_no_discussions_links(self):
        for path in (GUIDE, KIT.parent / 'README.md'):
            self.assertNotIn('/discussions', path.read_text(encoding='utf-8').lower())

    def test_github_links_point_at_this_project(self):
        for path in (GUIDE, KIT.parent / 'README.md'):
            for link in re.findall(r'https://github\.com/[^)\s>]+', path.read_text(encoding='utf-8')):
                with self.subTest(path=path.name, link=link):
                    self.assertRegex(link, r'^https://github\.com/blankenshipz/garage-audio(/(issues|pulls))?$')

    def test_relative_links_resolve(self):
        for path in (GUIDE, KIT.parent / 'README.md'):
            for target in re.findall(r'\]\(([^)#\s]+)(?:#[^)]*)?\)', path.read_text(encoding='utf-8')):
                if not target.startswith('https:'):
                    with self.subTest(path=path.name, target=target):
                        self.assertTrue((path.parent / target).exists())

    def test_guide_states_each_bound(self):
        text = GUIDE.read_text(encoding='utf-8')
        for wanted in ('-20 dBFS', '-12 dBFS', '-0.1', '0.7071', '20.0 ms', '800 Hz', '0.75', '18', '240',
                       '0600', '0444', 'Restart=no', 'SHA-256'):
            with self.subTest(wanted=wanted):
                self.assertIn(wanted, text)

    def test_guide_names_the_tools_that_carry_the_values(self):
        text = GUIDE.read_text(encoding='utf-8')
        ops = (ROOT / 'garage_audio/ops_mcp/tools.py').read_text(encoding='utf-8')
        registry = (ROOT / 'garage_audio/capability_registry.py').read_text(encoding='utf-8')
        for name in ('dsp_set_crossover', 'dsp_set_channel_delay', 'measure_import_calibration'):
            with self.subTest(name=name):
                self.assertIn(name, text)
                self.assertIn(f"Tool('{name}'", ops)
        for name in ('audio_layout_apply', 'audio_crossover_set', 'audio_biamp_crossover_set',
                     'audio_speaker_align_set'):
            with self.subTest(name=name):
                self.assertIn(name, text)
                self.assertIn(f"'{name}'", registry)
        self.assertNotIn("Tool('audio_layout_apply'", ops)

    def test_both_documents_disclose_the_worker_highpass_slope(self):
        for path in (GUIDE, KIT.parent / 'README.md'):
            with self.subTest(path=path.name):
                self.assertIn('12 dB per octave', path.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
