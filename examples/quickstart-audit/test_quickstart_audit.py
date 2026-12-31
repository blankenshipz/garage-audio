#!/usr/bin/env python3
"""Tests of run_quickstart_audit.py. Standard library only.

  python3 -m unittest discover -s examples/quickstart-audit -p 'test_*.py' -v
"""
import ast
import contextlib
import copy
import functools
import getpass
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'quickstart-audit' / 'run_quickstart_audit.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import (crossover_advisor, dsp_linter, hearing_safety_advisor, limiter_advisor,  # noqa: E402
                          loudness_contour_advisor, room_acoustics, thermal_compression_advisor)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load('run_quickstart_audit', SCRIPT)

GARAGE, SHOP, DRIVEWAY, BAY, UNSAFE = NAMES = (
    'weekend-mechanic-2car', 'woodshop-biamp-horns', 'suburban-driveway-quiet-hours', 'summer-detailing-bay-sub',
    'unsafe-diy-rig-caught')
SAFE = NAMES[:4]
MODULES = ('room_modes', 'crossover', 'limiter', 'thermal', 'loudness', 'hearing', 'dsp_linter')
GUARDRAILS = ('cut_only_eq', 'limiter_range', 'tweeter_hpf', 'ported_subsonic_hpf', 'play_cap')
ONE_ERROR = r'\Aerror: [^\n]+\n\Z'


def capture(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = script.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


@functools.lru_cache(maxsize=None)
def cached(*args):
    return capture(*args)


def printed_json(*args):
    code, out, err = cached(*args, '--json')
    assert err == '', err
    return code, json.loads(out)


@functools.lru_cache(maxsize=None)
def _audited(name):
    return json.dumps(script.audit_preset(name))


def audited(name):
    return json.loads(_audited(name))


def changed(name, change):
    """The audit of a persona after ``change`` has altered a copy of it."""
    persona = copy.deepcopy(script.PERSONAS[name])
    change(persona)
    return script.audit_persona(persona)


def statuses(items, key):
    return {item[key]: item['status'] for item in items}


def module(result, name):
    return next(item for item in result['modules'] if item['module'] == name)


def guardrail(result, name):
    return next(item for item in result['guardrails'] if item['guardrail'] == name)


def limiters(config):
    return {name: item for name, item in config['filters'].items() if item['type'] == 'Limiter'}


def parse_yaml(text):
    """The subset of YAML that the script writes: objects, lists of objects and lists of scalars in one line."""
    rows = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
            if line.strip() and not line.startswith('#')]

    def scalar(word):
        if word in ('true', 'false'):
            return word == 'true'
        if re.fullmatch(r'-?\d+', word):
            return int(word)
        if re.fullmatch(r'-?\d+\.\d+', word):
            return float(word)
        return json.loads(word) if word.startswith('"') else word

    def block(indent):
        if rows[0][1].startswith('- '):
            items = []
            while rows and rows[0][0] == indent and rows[0][1].startswith('- '):
                rows[0] = indent + 2, rows[0][1][2:]
                items.append(block(indent + 2))
            return items
        found = {}
        while rows and rows[0][0] == indent and not rows[0][1].startswith('- '):
            key, _, word = rows.pop(0)[1].partition(':')
            word = word.strip()
            if key in found:
                raise ValueError(f'{key} twice')
            if not word:
                found[key] = block(rows[0][0])
            elif word.startswith('['):
                found[key] = [scalar(item.strip()) for item in word[1:-1].split(',') if item.strip()]
            else:
                found[key] = scalar(word)
        return found

    result = block(0)
    if rows:
        raise ValueError(f'left over: {rows[0]}')
    return result


# ---- personas ------------------------------------------------------------------------------------
class PersonaChecks:
    """The same tests for every persona; the subclasses have the name and what is expected."""

    name = None
    status = None
    modules = guardrails = {}

    @property
    def result(self):
        return audited(self.name)

    def test_verdict(self):
        self.assertEqual((self.result['status'], self.result['ok'], self.result['exit_status']),
                         (self.status, self.status != 'FAIL', int(self.status == 'FAIL')))

    def test_expected_status_is_true(self):
        self.assertEqual(self.result['expected_status'], self.status)

    def test_module_results(self):
        self.assertEqual(statuses(self.result['modules'], 'module'), dict(zip(MODULES, self.modules)))

    def test_guardrail_results(self):
        self.assertEqual(statuses(self.result['guardrails'], 'guardrail'), dict(zip(GUARDRAILS, self.guardrails)))

    def test_structure(self):
        result = self.result
        self.assertEqual(set(result['overview']), {'room', 'rig', 'bom_tier', 'problem'})
        self.assertTrue(all(result['overview'].values()))
        self.assertEqual(tuple(item['module'] for item in result['modules']), MODULES)
        self.assertEqual(tuple(item['guardrail'] for item in result['guardrails']), GUARDRAILS)
        for item in result['modules']:
            self.assertEqual(set(item), {'module', 'title', 'status', 'summary', 'figures', 'findings', 'guidance'})
            self.assertTrue(item['summary'])
        for item in result['guardrails']:
            self.assertEqual(set(item), {'guardrail', 'title', 'limit', 'status', 'measured', 'fix'})

    def test_modules_that_do_not_pass_explain_it(self):
        for item in self.result['modules']:
            if item['status'] in ('WARN', 'FAIL'):
                self.assertIn(item['status'], [found['severity'] for found in item['findings']], item['module'])
                self.assertTrue(item['guidance'], item['module'])

    def test_a_fix_only_where_a_guardrail_fails(self):
        for item in self.result['guardrails']:
            self.assertEqual(bool(item['fix']), item['status'] == 'FAIL', item)

    def test_linter_alone_agrees(self):
        persona, result = script.PERSONAS[self.name], self.result
        channels = {}
        for index, label in enumerate(result['camilladsp_config']['mixers']['to_outputs']['labels']):
            channels.setdefault(label.rpartition('_')[0], []).append(index)
        report = script.lint_config(persona, result['camilladsp_config'], channels)
        self.assertEqual(report['verdict'].upper(), module(result, 'dsp_linter')['status'])

    def test_text(self):
        code, out, err = cached('--preset', self.name)
        self.assertEqual((code, err), (int(self.status == 'FAIL'), ''))
        self.assertIn(script.BANNER, out)
        self.assertIn(f'OVERALL VERDICT  {self.status}:', out)
        self.assertIn('ILLUSTRATIVE', out)
        for item in (*self.result['modules'], *self.result['guardrails']):
            self.assertRegex(out, rf"(?m)^  \[{re.escape(item['status'])}\] +{re.escape(item['title'])} ")
        for value in self.result['overview'].values():
            self.assertIn(value, re.sub(r'\s+', ' ', out))

    def test_text_width(self):
        self.assertLessEqual(max(map(len, cached('--preset', self.name)[1].splitlines())), 100)

    def test_json(self):
        code, data = printed_json('--preset', self.name)
        self.assertEqual(code, data['exit_status'])
        self.assertEqual((data['schema_version'], data['mode'], data['status'], data['ok']),
                         (1, 'single', self.status, self.status != 'FAIL'))
        self.assertEqual(data['result'], self.result)
        self.assertEqual(data['guardrails'], self.result['guardrails'])
        self.assertTrue(data['derived']['as_expected'])

    def test_yaml(self):
        code, out, err = cached('--preset', self.name, '--emit-yaml')
        self.assertEqual((code, err), (int(self.status == 'FAIL'), ''))
        self.assertEqual(parse_yaml(out), self.result['camilladsp_config'])


class SafePersonaChecks(PersonaChecks):
    def test_limiter_is_last_on_every_output(self):
        config = self.result['camilladsp_config']
        steps = [step for step in config['pipeline'] if step['type'] == 'Filter']
        self.assertEqual(sorted(channel for step in steps for channel in step['channels']),
                         list(range(config['mixers']['to_outputs']['channels']['out'])))
        for step in steps:
            last = config['filters'][step['names'][-1]]
            self.assertEqual(last['type'], 'Limiter')
            self.assertTrue(-12.0 <= last['parameters']['clip_limit'] <= -0.1)

    def test_no_gain_above_zero(self):
        self.assertLessEqual(max(gain for gain, _ in script.all_gains(self.result['camilladsp_config'])), 0.0)

    def test_yaml_is_marked_as_preview(self):
        out = cached('--preset', self.name, '--emit-yaml')[1]
        self.assertIn('Preview only, not applied', out)
        self.assertNotIn('UNSAFE', out)


class WeekendMechanicTest(SafePersonaChecks, unittest.TestCase):
    name, status = GARAGE, 'WARN'
    modules = 'WARN', 'PASS', 'PASS', 'N/A', 'N/A', 'PASS', 'PASS'
    guardrails = 'PASS', 'PASS', 'N/A', 'N/A', 'PASS'

    def test_axial_mode_of_a_2_car_garage(self):
        figures = module(self.result, 'room_modes')['figures']
        modes = [mode for mode in figures['axial_modes_hz'] if 48 <= mode <= 56.5]
        self.assertEqual(len(modes), 2)
        self.assertAlmostEqual(modes[0], 343 / 6.1, places=2)

    def test_cut_is_on_the_mode(self):
        matched, = module(self.result, 'room_modes')['figures']['cuts_on_modes']
        self.assertLess(matched['gain_db'], 0)
        self.assertAlmostEqual(matched['eq_hz'], matched['mode_hz'], delta=0.5)

    def test_modes_are_those_of_the_advisor(self):
        report = room_acoustics.analyze_room_modes(6.1, 6.1, 2.6)
        texts = [item['message'] for item in module(self.result, 'room_modes')['findings']]
        self.assertEqual(texts[:len(report['warnings'])], report['warnings'])

    def test_session(self):
        self.assertLessEqual(module(self.result, 'hearing')['figures']['play_minutes'], 240)


class WoodshopTest(SafePersonaChecks, unittest.TestCase):
    name, status = SHOP, 'WARN'
    modules = 'WARN', 'PASS', 'PASS', 'N/A', 'N/A', 'WARN', 'PASS'
    guardrails = 'PASS', 'PASS', 'PASS', 'PASS', 'PASS'

    def test_tweeter_highpass(self):
        self.assertEqual(self.result['camilladsp_config']['filters']['tweeter_highpass']['parameters'],
                         {'type': 'LinkwitzRileyHighpass', 'freq': 1600.0, 'order': 4})

    def test_four_outputs(self):
        self.assertEqual(self.result['camilladsp_config']['mixers']['to_outputs']['labels'],
                         ['main_left', 'main_right', 'tweeter_left', 'tweeter_right'])

    def test_hearing_is_that_of_the_advisor(self):
        report = hearing_safety_advisor.audit_hearing_safety(segments=script.PERSONAS[SHOP]['segments'],
                                                            limiter_dbfs=-3.5).to_dict()
        found = module(self.result, 'hearing')
        self.assertEqual(found['figures']['niosh_dose_pct'], report['totals']['niosh_dose_pct'])
        self.assertEqual(found['guidance'], report['recommendations'])

    def test_time_without_music_is_not_playback(self):
        self.assertEqual(script.play_minutes(script.PERSONAS[SHOP]), 180)


class DrivewayTest(SafePersonaChecks, unittest.TestCase):
    name, status = DRIVEWAY, 'PASS'
    modules = 'N/A', 'N/A', 'PASS', 'N/A', 'PASS', 'PASS', 'PASS'
    guardrails = 'PASS', 'PASS', 'N/A', 'N/A', 'PASS'

    def test_contour_is_that_of_the_advisor(self):
        wanted = loudness_contour_advisor.camilladsp_filters(62.0, 78.0, 55.0, 'sealed', None, -9.0)
        shelves = {name: item for name, item in wanted.items() if item['type'] == 'Biquad'}
        self.assertTrue(shelves)
        self.assertLessEqual(shelves.items(), self.result['camilladsp_config']['filters'].items())

    def test_contour_only_cuts(self):
        for name, item in self.result['camilladsp_config']['filters'].items():
            if name.startswith('loudness'):
                self.assertLess(item['parameters']['gain'], 0)

    def test_midrange_cut(self):
        self.assertGreater(module(self.result, 'loudness')['figures']['midrange_cut_db'], 0)


class DetailingBayTest(SafePersonaChecks, unittest.TestCase):
    name, status = BAY, 'WARN'
    modules = 'WARN', 'PASS', 'PASS', 'PASS', 'N/A', 'PASS', 'PASS'
    guardrails = 'PASS', 'PASS', 'N/A', 'PASS', 'PASS'

    def test_thermal_at_40_c(self):
        figures = module(self.result, 'thermal')['figures']
        self.assertEqual(figures['ambient_temp_c'], 40.0)
        self.assertTrue(40 < figures['coil_temp_c'] < figures['coil_limit_c'])
        self.assertGreater(figures['compression_db'], 0)

    def test_thermal_is_that_of_the_advisor(self):
        given = {key: value for key, value in script.PERSONAS[BAY]['thermal'].items() if key != 'band'}
        figures = module(self.result, 'thermal')['figures']
        report = thermal_compression_advisor.audit_thermal_compression(
            **given, peak_drive_w=figures['peak_drive_w'], session_minutes=210.0, limiter_dbfs=-5.5).to_dict()
        self.assertEqual(figures['coil_temp_c'], report['temperature']['t_vc_c'])

    def test_peak_drive_follows_the_limiter(self):
        def louder(persona):
            persona['bands']['sub']['limiter_dbfs'] = -11.5         # 6 dB down is a quarter of the power
        lower = module(changed(BAY, louder), 'thermal')['figures']['peak_drive_w']
        self.assertAlmostEqual(module(self.result, 'thermal')['figures']['peak_drive_w'] / lower, 10 ** 0.6, places=3)

    def test_subsonic_highpass(self):
        config = self.result['camilladsp_config']
        self.assertEqual(config['filters']['sub_subsonic']['parameters']['freq'], 28.0)
        self.assertEqual(config['pipeline'][-1]['names'][0], 'sub_subsonic')


class UnsafeRigTest(PersonaChecks, unittest.TestCase):
    name, status = UNSAFE, 'FAIL'
    modules = 'WARN', 'FAIL', 'FAIL', 'FAIL', 'N/A', 'FAIL', 'FAIL'
    guardrails = ('FAIL',) * 5

    def test_measured_values(self):
        for name, text in zip(GUARDRAILS, ('+6 dB', 'no limiter', '500 Hz', 'no high-pass', '360 min')):
            self.assertIn(text, guardrail(self.result, name)['measured'])

    def test_every_guardrail_is_failed_in_the_derived_summary(self):
        self.assertEqual(printed_json('--preset', UNSAFE)[1]['derived']['failed_guardrails'], list(GUARDRAILS))

    def test_linter_sees_the_four_mistakes_of_the_configuration(self):
        checks = module(self.result, 'dsp_linter')['figures']['checks']
        self.assertEqual({name for name, status in checks.items() if status == 'fail'},
                         {'cut_only', 'limiter', 'tweeter_highpass', 'subsonic_highpass'})

    def test_limiter_audit_sees_the_missing_protection(self):
        texts = ' '.join(item['message'] for item in module(self.result, 'limiter')['findings'])
        for band in ('main', 'tweeter', 'sub'):
            self.assertIn(f'{band}: limiter.enabled', texts)
        self.assertIn('sub: filters: a ported enclosure needs a high-pass', texts)
        self.assertIn('tweeter: filters: a tweeter needs a high-pass', texts)

    def test_no_claim_that_the_tweeter_corner_was_raised(self):
        self.assertNotIn('raised', json.dumps(module(self.result, 'crossover')))

    def test_thermal_advice_does_not_contradict_the_limiter(self):
        self.assertEqual(module(self.result, 'thermal')['guidance'],
                         ['Set the limiter first, as the limiter module says, and audit again.'])

    def test_thermal_says_that_it_stops_at_the_cap(self):
        self.assertIn('first 240 min', module(self.result, 'thermal')['summary'])

    def test_yaml_is_marked_as_unsafe(self):
        out = cached('--preset', UNSAFE, '--emit-yaml')[1]
        self.assertIn('UNSAFE: DO NOT LOAD', out)
        self.assertIn(', '.join(GUARDRAILS), out)
        self.assertNotIn('Limiter', out)

    def test_text_shows_every_fix(self):
        out = cached('--preset', UNSAFE)[1]
        self.assertEqual(out.count('Fix: '), 5)
        self.assertIn('do NOT power on', out)


# ---- guardrails ----------------------------------------------------------------------------------
class GuardrailCase(unittest.TestCase):
    def check(self, result, name, status):
        self.assertEqual(guardrail(result, name)['status'], status, guardrail(result, name))
        if status == 'FAIL':
            self.assertEqual((result['status'], result['exit_status']), ('FAIL', 1))


class CutOnlyTest(GuardrailCase):
    def eq(self, gain, name=GARAGE):
        return changed(name, lambda persona: persona['eq'][0].update(gain=gain))

    def test_zero_passes(self):
        self.check(self.eq(0.0), 'cut_only_eq', 'PASS')

    def test_a_tenth_above_zero_fails(self):
        result = self.eq(0.1)
        self.check(result, 'cut_only_eq', 'FAIL')
        self.assertIn('+0.1 dB', guardrail(result, 'cut_only_eq')['measured'])

    def test_a_boost_below_the_tolerance_of_the_linter_fails(self):
        self.check(self.eq(0.001), 'cut_only_eq', 'FAIL')

    def test_a_cut_passes(self):
        self.check(self.eq(-0.1), 'cut_only_eq', 'PASS')

    def test_a_boost_hidden_by_a_trim_fails(self):
        # The horns are 12 dB down, so the chain stays below 0 dB in spite of the boost.
        result = changed(SHOP, lambda persona: persona['eq'].append(
            {'band': 'tweeter', 'freq': 8000.0, 'q': 1.0, 'gain': 3.0}))
        self.assertNotEqual(module(result, 'dsp_linter')['figures']['checks']['cut_only'], 'fail')
        self.check(result, 'cut_only_eq', 'FAIL')

    def test_a_mixer_boost_fails(self):
        with mock.patch.object(script, 'SUM_GAIN_DB', 0.5):
            self.check(script.audit_preset(GARAGE), 'cut_only_eq', 'FAIL')

    def test_mixer_sources_that_add_up_fail(self):
        with mock.patch.object(script, 'SUM_GAIN_DB', 0.0):
            result = script.audit_preset(DRIVEWAY)              # has no sum
            self.check(result, 'cut_only_eq', 'PASS')
            self.check(changed(GARAGE, lambda persona: persona.update(eq=[])), 'cut_only_eq', 'FAIL')

    def test_no_configuration_fails(self):
        lint = dsp_linter.lint_dsp_config({})
        self.assertEqual(script.check_cut_only({}, lint)['status'], 'FAIL')


class LimiterRangeTest(GuardrailCase):
    def limited(self, ceiling, band='sub', name=GARAGE):
        return changed(name, lambda persona: persona['bands'][band].update(limiter_dbfs=ceiling))

    def test_lowest_passes(self):
        self.check(self.limited(-12.0), 'limiter_range', 'PASS')

    def test_below_the_lowest_fails(self):
        result = self.limited(-12.1)
        self.check(result, 'limiter_range', 'FAIL')
        self.assertIn('sub: -12.1 dBFS', guardrail(result, 'limiter_range')['measured'])

    def test_highest_passes(self):
        self.check(self.limited(-0.1), 'limiter_range', 'PASS')

    def test_zero_fails(self):
        self.check(self.limited(0.0), 'limiter_range', 'FAIL')

    def test_above_zero_fails(self):
        self.check(self.limited(3.0), 'limiter_range', 'FAIL')

    def test_missing_on_one_band_fails(self):
        result = self.limited(None)
        self.check(result, 'limiter_range', 'FAIL')
        self.assertEqual(guardrail(result, 'limiter_range')['measured'], 'sub: no limiter')

    def test_inside_the_range_but_above_the_driver_limit(self):
        result = self.limited(-0.1)
        self.assertEqual(module(result, 'limiter')['status'], 'FAIL')
        self.assertEqual(result['status'], 'FAIL')

    def test_refused_values_fail_the_module_without_a_crash(self):
        result = self.limited(-12.1, 'main', DRIVEWAY)
        for name in ('loudness', 'hearing'):
            self.assertEqual(module(result, name)['status'], 'FAIL')
            self.assertIn('Refused by the advisor', module(result, name)['summary'])

    def test_limits_are_those_of_the_advisors(self):
        self.assertEqual(script.LIMITER_RANGE_DBFS, (-12.0, -0.1))
        for advisor in (loudness_contour_advisor, thermal_compression_advisor, hearing_safety_advisor):
            self.assertEqual(advisor.LIMITS['limiter_dbfs'][:2], script.LIMITER_RANGE_DBFS)

    def test_a_filter_after_the_limiter_fails(self):
        persona = script.PERSONAS[DRIVEWAY]
        config = audited(DRIVEWAY)['camilladsp_config']
        names = config['pipeline'][-1]['names']
        names.append(names.pop(0))
        channels = {'main': [0, 1]}
        lint = script.lint_config(persona, config, channels)
        self.assertEqual(script.check_limiter(persona, config, channels, lint)['status'], 'FAIL')


class TweeterTest(GuardrailCase):
    def crossed(self, corner):
        return changed(SHOP, lambda persona: persona['crossover'].update(requested_tweeter_hz=corner))

    def test_800_hz_passes(self):
        self.check(self.crossed(800.0), 'tweeter_hpf', 'PASS')

    def test_799_hz_fails(self):
        result = self.crossed(799.0)
        self.check(result, 'tweeter_hpf', 'FAIL')
        self.assertIn('799 Hz', guardrail(result, 'tweeter_hpf')['measured'])

    def test_just_below_800_hz_fails(self):
        self.check(self.crossed(799.99), 'tweeter_hpf', 'FAIL')

    def test_800_hz_is_not_enough_for_a_driver_with_a_high_resonance(self):
        result = self.crossed(800.0)
        self.assertEqual(module(result, 'crossover')['status'], 'FAIL')
        self.assertIn('Raise the tweeter high-pass to at least 1000 Hz.', module(result, 'crossover')['guidance'])

    def test_missing_highpass_fails(self):
        persona, config = script.PERSONAS[SHOP], audited(SHOP)['camilladsp_config']
        config['pipeline'][-1]['names'].remove('tweeter_highpass')
        channels = {'main': [0, 1], 'tweeter': [2, 3]}
        found = script.check_tweeter(persona, config, channels, script.lint_config(persona, config, channels))
        self.assertEqual((found['status'], found['measured']), ('FAIL', 'no high-pass'))

    def test_not_applicable_without_an_active_tweeter(self):
        for name in (GARAGE, DRIVEWAY, BAY):
            self.check(audited(name), 'tweeter_hpf', 'N/A')

    def test_floor_is_that_of_the_advisors(self):
        self.assertEqual({script.TWEETER_HPF_FLOOR_HZ, limiter_advisor.TWEETER_FLOOR_HZ,
                          dsp_linter.DEFAULT_TWEETER_HPF_FLOOR_HZ, crossover_advisor.TWEETER_HPF_FLOOR_HZ}, {800.0})


class SubsonicTest(GuardrailCase):
    def filtered(self, corner):
        return changed(BAY, lambda persona: persona['bands']['sub'].update(subsonic_hpf_hz=corner))

    def test_present_passes(self):
        self.check(self.filtered(28.0), 'ported_subsonic_hpf', 'PASS')

    def test_absent_fails(self):
        result = self.filtered(None)
        self.check(result, 'ported_subsonic_hpf', 'FAIL')
        self.assertIn('no high-pass', guardrail(result, 'ported_subsonic_hpf')['measured'])
        self.assertNotIn('sub_subsonic', result['camilladsp_config']['filters'])

    def test_absent_fails_the_modules_too(self):
        result = self.filtered(None)
        for name in ('crossover', 'limiter', 'dsp_linter'):
            self.assertEqual(module(result, name)['status'], 'FAIL', name)

    def test_exactly_at_the_floor_passes(self):
        self.check(self.filtered(0.75 * 35.0), 'ported_subsonic_hpf', 'PASS')

    def test_below_the_floor_fails(self):
        self.check(self.filtered(26.2), 'ported_subsonic_hpf', 'FAIL')

    def test_ported_woofer_counts_as_well(self):
        self.check(changed(SHOP, lambda persona: persona['bands']['main'].pop('subsonic_hpf_hz')),
                   'ported_subsonic_hpf', 'FAIL')

    def test_not_applicable_to_a_sealed_box(self):
        self.check(audited(GARAGE), 'ported_subsonic_hpf', 'N/A')

    def test_port_tuning(self):
        bands = script.PERSONAS[BAY]['bands']
        self.assertEqual((script.port_tuning_hz(bands['sub']), script.port_tuning_hz(bands['main'])), (35.0, None))


class PlayCapTest(GuardrailCase):
    def played(self, *minutes):
        def change(persona):
            segment, = persona['segments']
            persona['segments'] = [{**segment, 'duration_min': item} for item in minutes]
        return changed(GARAGE, change)

    def test_240_min_pass(self):
        self.check(self.played(240.0), 'play_cap', 'PASS')

    def test_241_min_fail(self):
        result = self.played(241.0)
        self.check(result, 'play_cap', 'FAIL')
        self.assertIn('241 min', guardrail(result, 'play_cap')['measured'])

    def test_just_above_fails_and_shows_it(self):
        found = script.check_play_cap(240.001)
        self.assertEqual((found['status'], found['measured']), ('FAIL', '240.001 min of playback'))

    def test_segments_add_up(self):
        self.check(self.played(121.0, 120.0), 'play_cap', 'FAIL')
        self.check(self.played(120.0, 120.0), 'play_cap', 'PASS')

    def test_the_advisor_only_warns(self):
        self.assertEqual(module(self.played(241.0), 'hearing')['status'], 'WARN')

    def test_cap_is_that_of_the_advisors(self):
        self.assertEqual({script.PLAY_CAP_MIN, loudness_contour_advisor.PLAY_CAP_MIN,
                          thermal_compression_advisor.PLAY_CAP_MIN, crossover_advisor.MAX_PLAY_MINUTES}, {240.0})


class OneMistakeTest(GuardrailCase):
    """Each mistake of the unsafe rig, alone in a system that is safe otherwise, fails exactly its own guardrail."""

    def only(self, result, name):
        self.assertEqual([item['guardrail'] for item in result['guardrails'] if item['status'] == 'FAIL'], [name])
        self.assertEqual(result['exit_status'], 1)

    def test_boost(self):
        self.only(changed(SHOP, lambda persona: persona['eq'][0].update(gain=6.0)), 'cut_only_eq')

    def test_limiter(self):
        self.only(changed(SHOP, lambda persona: persona['bands']['tweeter'].update(limiter_dbfs=None)),
                  'limiter_range')

    def test_tweeter(self):
        self.only(changed(SHOP, lambda persona: persona['crossover'].update(requested_tweeter_hz=500.0)),
                  'tweeter_hpf')

    def test_subsonic(self):
        self.only(changed(SHOP, lambda persona: persona['bands']['main'].update(subsonic_hpf_hz=None)),
                  'ported_subsonic_hpf')

    def test_session(self):
        self.only(changed(SHOP, lambda persona: persona['segments'][1].update(duration_min=300.0)), 'play_cap')


class FailClosedTest(GuardrailCase):
    def test_impossible_crossover(self):
        result = changed(SHOP, lambda persona: persona['crossover'].update(requested_tweeter_hz=30000.0))
        self.assertIn('Refused', module(result, 'crossover')['summary'])
        self.assertEqual(module(result, 'dsp_linter')['status'], 'FAIL')
        for name in GUARDRAILS[:4]:
            self.check(result, name, 'FAIL')
        json.dumps(result, allow_nan=False)
        script.render_text(result)

    def test_impossible_room(self):
        result = changed(GARAGE, lambda persona: persona['room'].update(length_m=-1.0))
        self.assertEqual((module(result, 'room_modes')['status'], result['status']), ('FAIL', 'FAIL'))

    def test_auditing_changes_no_persona(self):
        before = copy.deepcopy(script.PERSONAS)
        for name in NAMES:
            script.audit_preset(name)
        self.assertEqual(script.PERSONAS, before)


# ---- command line --------------------------------------------------------------------------------
class DefaultTest(unittest.TestCase):
    def test_default_is_the_2_car_garage(self):
        self.assertEqual(cached(), cached('--preset', GARAGE))

    def test_default_json(self):
        self.assertEqual(printed_json()[1]['result']['preset'], GARAGE)

    def test_default_yaml(self):
        self.assertEqual(cached('--emit-yaml'), cached('--preset', GARAGE, '--emit-yaml'))

    def test_header_comes_first(self):
        self.assertEqual(cached()[1].splitlines()[1],
                         'GARAGE AUDIO \N{EM DASH} 60-SECOND ZERO-HARDWARE QUICKSTART AUDIT')

    def test_ascii_apart_from_the_banner(self):
        self.assertTrue(cached('--all')[1].replace(script.BANNER, '').isascii())

    def test_help(self):
        code, out, err = capture('--help')
        self.assertEqual((code, err), (0, ''))
        for name in (*NAMES, '--all', '--list-presets', '--json', '--emit-yaml', 'exit status'):
            self.assertIn(name, out)


class AllTest(unittest.TestCase):
    def test_exit_status(self):
        code, _, err = cached('--all')
        self.assertEqual((code, err), (1, ''))

    def test_personas_in_order(self):
        self.assertEqual(re.findall(r'(?m)^PERSONA  ([a-z0-9-]+):', cached('--all')[1]), list(NAMES))

    def test_summary_table(self):
        summary = cached('--all')[1].split('\nSUMMARY\n')[1]
        for name in NAMES:
            status, code = audited(name)['status'], audited(name)['exit_status']
            self.assertRegex(summary, rf'(?m)^  {name} +{status} +{status} +{code} ')

    def test_the_expected_failure_is_noted(self):
        self.assertIn(script.ALL_NOTE, cached('--all')[1])
        self.assertIn('WORST VERDICT  FAIL, exit status 1', cached('--all')[1])

    def test_width(self):
        self.assertLessEqual(max(map(len, cached('--all')[1].splitlines())), 100)

    def test_json(self):
        code, data = printed_json('--all')
        self.assertEqual((code, data['mode'], data['status'], data['ok'], data['exit_status']),
                         (1, 'all', 'FAIL', False, 1))
        self.assertEqual(data['personas'], [audited(name) for name in NAMES])

    def test_json_derived(self):
        derived = printed_json('--all')[1]['derived']
        self.assertEqual(derived['status_counts'], {'FAIL': 1, 'WARN': 3, 'PASS': 1, 'N/A': 0})
        self.assertEqual((derived['persona_count'], derived['as_expected']), (5, True))

    def test_json_guardrails(self):
        items = printed_json('--all')[1]['guardrails']
        self.assertEqual([item['guardrail'] for item in items], list(GUARDRAILS))
        for item in items:
            self.assertEqual(item['status'], 'FAIL')
            self.assertEqual([name for name, status in item['personas'].items() if status == 'FAIL'], [UNSAFE])

    def test_without_the_unsafe_persona_it_exits_with_0(self):
        payload = script.all_payload([audited(name) for name in SAFE])
        self.assertEqual((payload['status'], payload['exit_status']), ('WARN', 0))


class ListPresetsTest(unittest.TestCase):
    def test_text(self):
        code, out, err = cached('--list-presets')
        self.assertEqual((code, err), (0, ''))
        plain = re.sub(r'\s+', ' ', out)
        for name, persona in script.PERSONAS.items():
            self.assertRegex(out, rf"(?m)^  {name} \[{persona['expected']}\]")
            self.assertIn(persona['description'], plain)
        self.assertIn(f'{GARAGE} [WARN] (default)', out)

    def test_json(self):
        code, data = printed_json('--list-presets')
        self.assertEqual((code, data['mode'], data['default']), (0, 'list-presets', GARAGE))
        self.assertEqual([(item['preset'], item['expected_status'], item['expected_exit_status'])
                          for item in data['personas']],
                         [(name, audited(name)['status'], audited(name)['exit_status']) for name in NAMES])

    def test_exactly_five(self):
        self.assertEqual(tuple(script.PERSONAS), NAMES)


class JsonTest(unittest.TestCase):
    MODES = ((), ('--all',), ('--list-presets',))

    def test_common_fields(self):
        for args in self.MODES:
            data = printed_json(*args)[1]
            self.assertLessEqual({'schema_version', 'mode', 'status', 'ok', 'exit_status', 'guardrails', 'derived'},
                                 set(data))
            self.assertEqual((data['read_only'], data['applied'], data['live_sound_changed']), (True, False, False))
            self.assertIn('ILLUSTRATIVE', data['illustrative'])

    def test_deterministic_between_processes(self):
        for args in self.MODES:
            outputs = {subprocess.run([sys.executable, str(SCRIPT), *args, '--json'], capture_output=True,
                                      env={**os.environ, 'PYTHONHASHSEED': seed}, timeout=60).stdout
                       for seed in ('1', '2')}
            self.assertEqual(outputs, {cached(*args, '--json')[1].encode()})

    def test_strict(self):
        def refuse(word):
            raise AssertionError(word)
        for args in self.MODES:
            json.loads(cached(*args, '--json')[1], parse_constant=refuse)

    def test_no_negative_zero(self):
        self.assertNotRegex(cached('--all', '--json')[1], r'-0\.0\b(?!\d)')


class YamlTest(unittest.TestCase):
    def test_safe_snippets_have_all_parts(self):
        for name in SAFE:
            config = parse_yaml(cached('--preset', name, '--emit-yaml')[1])
            self.assertEqual(set(config), {'mixers', 'filters', 'pipeline'})
            self.assertTrue(limiters(config), name)
            used = {item for step in config['pipeline'] for item in step.get('names', ())}
            self.assertEqual(used, set(config['filters']), name)
            for item in config['filters'].values():
                self.assertLessEqual(item['parameters'].get('gain', 0), 0)

    def test_the_parsed_snippet_passes_the_linter(self):
        for name in SAFE:
            report = dsp_linter.lint_dsp_config(parse_yaml(cached('--preset', name, '--emit-yaml')[1]))
            self.assertEqual(report['verdict'], 'pass', name)

    def test_the_unsafe_snippet_fails_the_linter(self):
        report = dsp_linter.lint_dsp_config(parse_yaml(cached('--preset', UNSAFE, '--emit-yaml')[1]))
        self.assertEqual(report['verdict'], 'fail')

    def test_scalars(self):
        for value, text in ((True, 'true'), (3, '3'), (-6.0, '-6.0'), (0.00001, '0.00001'), ('Filter', 'Filter'),
                            ('main_eq_1', 'main_eq_1'), ('a: b', '"a: b"')):
            self.assertEqual(script._scalar(value), text)

    def test_no_tabs(self):
        for name in NAMES:
            self.assertNotIn('\t', cached('--preset', name, '--emit-yaml')[1])


class InvalidInputTest(unittest.TestCase):
    def refused(self, *args):
        for more in ((), ('--json',)):
            if '--json' in args and more:
                continue
            code, out, err = capture(*args, *more)
            self.assertEqual((code, out), (2, ''), (args, more))
            self.assertRegex(err, ONE_ERROR)
        return err

    def test_unknown_preset(self):
        self.assertIn('--preset', self.refused('--preset', 'no-such-garage'))

    def test_preset_without_a_name(self):
        self.refused('--preset')

    def test_preset_with_control_characters(self):
        self.refused('--preset', 'a\nb\x1b[31m\udcff')

    def test_abbreviated_preset(self):
        self.refused('--preset', 'weekend')

    def test_all_with_preset(self):
        self.refused('--all', '--preset', GARAGE)

    def test_all_with_yaml(self):
        code, out, err = capture('--all', '--emit-yaml')
        self.assertEqual((code, out, err), (2, '', 'error: --emit-yaml: cannot be combined with --all\n'))

    def test_json_with_yaml(self):
        self.assertEqual(self.refused('--json', '--emit-yaml'),
                         'error: --emit-yaml: cannot be combined with --json\n')

    def test_json_with_yaml_and_preset(self):
        self.refused('--preset', UNSAFE, '--json', '--emit-yaml')

    def test_list_with_preset(self):
        self.refused('--list-presets', '--preset', GARAGE)

    def test_list_with_all(self):
        self.refused('--list-presets', '--all')

    def test_list_with_yaml(self):
        self.assertIn('--emit-yaml', self.refused('--list-presets', '--emit-yaml'))

    def test_unknown_flag(self):
        self.assertIn('--loud', self.refused('--loud'))

    def test_abbreviated_flag(self):
        self.refused('--al')

    def test_stray_argument(self):
        self.refused(GARAGE)


class ProcessCase(unittest.TestCase):
    def run_script(self, *args, **options):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
                              encoding='utf-8', **options)


class ExitStatusTest(ProcessCase):
    def test_exit_statuses(self):
        for args, code in (((), 0), (('--preset', UNSAFE), 1), (('--all',), 1), (('--list-presets',), 0),
                           (('--nope',), 2)):
            self.assertEqual(self.run_script(*args).returncode, code, args)

    def test_ascii_terminal(self):
        done = self.run_script(env={**os.environ, 'PYTHONIOENCODING': 'ascii'})
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('GARAGE AUDIO - 60-SECOND', done.stdout)


class BrokenPipeTest(unittest.TestCase):
    def closed(self, *args):
        """(exit status, stderr) with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, str(SCRIPT), *args], stdout=writer, stderr=subprocess.PIPE,
                                  text=True, timeout=60)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_exit_0(self):
        for args in ((), ('--json',), ('--emit-yaml',), ('--list-presets',), ('--list-presets', '--json')):
            self.assertEqual(self.closed(*args), (0, ''), args)

    def test_exit_1(self):
        for args in (('--preset', UNSAFE), ('--preset', UNSAFE, '--emit-yaml'), ('--all',), ('--all', '--json')):
            self.assertEqual(self.closed(*args), (1, ''), args)

    def test_exit_2(self):
        code, err = self.closed('--preset', 'x')
        self.assertEqual(code, 2)
        self.assertRegex(err, ONE_ERROR)

    def test_help(self):
        self.assertEqual(self.closed('--help'), (0, ''))

    def test_reader_that_stops_early(self):
        """Like head: the report is longer than the pipe holds, so the script is still writing."""
        child = subprocess.Popen([sys.executable, str(SCRIPT), '--all', '--json'], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE)
        self.assertEqual(child.stdout.readline(), b'{\n')
        child.stdout.close()
        err = child.stderr.read()
        child.stderr.close()
        self.assertEqual((child.wait(timeout=60), err), (1, b''))


class ReadOnlyTest(ProcessCase):
    def test_creates_no_files(self):
        def tree(path):
            return {str(item) for item in path.rglob('*')}
        before = tree(SCRIPT.parent), tree(ROOT / 'garage_audio')
        with tempfile.TemporaryDirectory() as folder:
            work = {**os.environ, 'TMPDIR': folder, 'HOME': folder}
            work.pop('PYTHONDONTWRITEBYTECODE', None)
            for args in ((), ('--all',), ('--all', '--json'), ('--list-presets',), ('--emit-yaml',), ('--nope',)):
                self.run_script(*args, cwd=folder, env=work)
            self.assertEqual(os.listdir(folder), [])
        self.assertEqual((tree(SCRIPT.parent), tree(ROOT / 'garage_audio')), before)

    def test_opens_no_file_or_socket(self):
        with mock.patch('builtins.open', side_effect=AssertionError('open')), \
                mock.patch.object(socket, 'socket', side_effect=AssertionError('socket')), \
                mock.patch.object(subprocess, 'Popen', side_effect=AssertionError('process')):
            self.assertEqual(capture('--all')[0], 1)

    def test_bytecode_is_switched_off_before_the_import(self):
        source = SCRIPT.read_text(encoding='utf-8')
        self.assertLess(source.index('sys.dont_write_bytecode = True'), source.index('from garage_audio import'))

    def test_only_the_standard_library_and_garage_audio(self):
        for path in (SCRIPT, Path(__file__)):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                names = ([item.name for item in node.names] if isinstance(node, ast.Import) else
                         [node.module] if isinstance(node, ast.ImportFrom) else [])
                for name in names:
                    self.assertIn(name.split('.')[0], {*sys.stdlib_module_names, 'garage_audio'})


class HostValuesTest(unittest.TestCase):
    PATTERNS = (r'\b\d{1,3}(\.\d{1,3}){3}\b', r'/(home|Users|root|mnt|media)/', r'\b[0-9a-f]{2}(:[0-9a-f]{2}){5}\b',
                r'[\w.]+@[\w-]+\.\w+')

    def clean(self, text):
        for pattern in self.PATTERNS:
            self.assertIsNone(re.search(pattern, text, re.IGNORECASE), pattern)
        self.assertNotIn(str(ROOT), text)
        for value in (socket.gethostname(), getpass.getuser()):
            if len(value) > 5 and value not in ('runner', 'localhost'):         # a short one can be a plain word
                self.assertNotIn(value, text)

    def test_script(self):
        self.clean(SCRIPT.read_text(encoding='utf-8'))

    def test_outputs(self):
        for args in (('--all',), ('--all', '--json'), ('--list-presets',), ('--list-presets', '--json'),
                     *(('--preset', name, '--emit-yaml') for name in NAMES)):
            self.clean(cached(*args)[1])


if __name__ == '__main__':
    unittest.main()
