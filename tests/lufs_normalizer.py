"""The LUFS normalizer: trims, true-peak guard, verdicts, safety bounds, CamillaDSP configuration, presets and command.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/lufs_normalizer.py.
"""
import ast
import contextlib
import copy
import dataclasses
import io
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import audio_device
from garage_audio import lufs_normalizer as ln
from garage_audio.dsp_linter import lint_dsp_config

MODULE = ROOT / 'garage_audio/lufs_normalizer.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '-16', 'empty': '',
               'list': [-16.0], 'dict': {}, 'huge_int': 10 ** 400, 'complex': 1j}
STATUS = {'mixed-garage-sources': 'PASS', 'vinyl-anchored-20lufs': 'PASS', 'quiet-hours-night-6db': 'PASS',
          'brickwalled-edm-stream': 'WARN', 'quiet-phono-under-target': 'WARN', 'positive-boost-requested': 'FAIL',
          'unsafe-limiter-0dbfs': 'FAIL', 'play-cap-over-240m': 'FAIL'}
REASONS = {'brickwalled-edm-stream': ['BRICKWALL_THERMAL_WARN'],
           'quiet-phono-under-target': ['UNDER_TARGET_ANALOG_TRIM_NOTE'],
           'positive-boost-requested': ['POSITIVE_GAIN_FORBIDDEN'],
           'unsafe-limiter-0dbfs': ['UNSAFE_LIMITER_CEILING'], 'play-cap-over-240m': ['PLAY_CAP_EXCEEDED']}
# Worked out by hand: the final trims, the effective target, the spread before and the spread after.
EXPECTED = {'mixed-garage-sources': ([-7.5, -2.5, 0], -16, 7.5, 0), 'vinyl-anchored-20lufs': ([0, -6, -11], -20, 11, 0),
            'quiet-hours-night-6db': ([-13, -6, -7], -22, 7, 0), 'brickwalled-edm-stream': ([-10.5, 0], -16, 10.5, 0),
            'quiet-phono-under-target': ([0, -7], -16, 11, 4), 'positive-boost-requested': ([0, -7], -16, 7, 0),
            'unsafe-limiter-0dbfs': ([-7, 0], -16, 7, 0), 'play-cap-over-240m': ([-7, 0], -16, 7, 0)}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'status', 'preset', 'inputs',
               'effective_target_lufs', 'quiet_offset_db', 'limiter_dbfs', 'sources', 'raw_spread_db',
               'normalized_spread_db', 'spread_reduction_db', 'play_cap', 'camilladsp_config', 'camilladsp_yaml',
               'findings', 'recommendations', 'warnings', 'violations', 'not_judged', 'assumptions', 'safety_note'}


def source(name='Pop', lufs=-9.0, peak=-1.0, lra=6.0, **more):
    return {'name': name, 'integrated_lufs': lufs, 'true_peak_dbtp': peak, 'lra_lu': lra, **more}


def audit(*sources, **values):
    return ln.audit_lufs_normalizer(list(sources) or [source()], **values)


def trim(lufs=-9.0, peak=-1.0, manual=None, **values):
    return ln.compute_source_trims([source(lufs=lufs, peak=peak, manual_trim_db=manual)], **values)[0]


def scalar(text):
    try:
        return json.loads(text)
    except ValueError:
        return text


def read_yaml(text):
    """The small part of YAML that the snippet uses."""
    config, section, entry, step = {'filters': {}, 'pipeline': []}, None, None, None
    for line in text.splitlines():
        body, indent = line.strip(), len(line) - len(line.lstrip())
        if line.startswith('#'):
            continue
        if indent == 0:
            section = body.removesuffix(':')
        elif section == 'filters':
            key, value = body.split(':', 1)
            if indent == 2:
                entry = config['filters'][key] = {}
            elif value:
                (entry if indent == 4 else entry['parameters'])[key] = scalar(value.strip())
            else:
                entry[key] = {}
        elif indent == 2:
            step = {'type': body.removeprefix('- type: ')}
            config['pipeline'].append(step)
        elif body == 'names:':
            step['names'] = []
        elif body.startswith('- '):
            step['names'].append(body[2:])
        else:
            step['channels'] = scalar(body.removeprefix('channels: '))
    return config


def gains(config):
    return [item['parameters']['gain'] for item in config['filters'].values() if item['type'] == 'Gain']


def nested(levels):
    return '[' * levels + ']' * levels


class Case(unittest.TestCase):
    def codes(self, report, *severities):
        return [item.code for item in report.findings if not severities or item.severity in severities]

    def bad_codes(self, report):
        return self.codes(report, 'WARN', 'FAIL')

    def refused(self, start, function, *args, code=None, **kwargs):
        with self.assertRaises(ln.LufsNormalizerError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertTrue(str(caught.exception).startswith(start), caught.exception)
        self.assertNotIn('\n', str(caught.exception))
        if code is not None:
            self.assertEqual(caught.exception.code, code)

    def lints(self, config):
        result = lint_dsp_config(config)
        checks = {item['name']: item['status'] for item in result['checks']}
        self.assertEqual((result['verdict'], result['violations'], result['warnings']), ('pass', [], []))
        self.assertEqual((checks['cut_only'], checks['limiter']), ('pass', 'pass'))
        return result


class TargetAnchorTests(Case):
    def test_loud_source_is_cut_to_the_target(self):
        item = trim(-9)
        self.assertEqual((item.loudness_trim_db, item.final_trim_db, item.post_trim_lufs), (-7, -7, -16))

    def test_source_at_the_target_is_untouched(self):
        self.assertEqual((trim(-16).final_trim_db, trim(-16).under_target_db), (0, 0))

    def test_quiet_source_gets_no_boost(self):
        item = trim(-20, -4)
        self.assertEqual((item.loudness_trim_db, item.final_trim_db, item.post_trim_lufs), (0, 0, -20))
        self.assertEqual(item.under_target_db, 4)

    def test_zero_is_never_negative_zero(self):
        for item in (trim(-16), trim(-20)):
            self.assertEqual(math.copysign(1, item.final_trim_db), 1)

    def test_default_target(self):
        self.assertEqual(trim().effective_target_lufs, -16)

    def test_stated_target(self):
        self.assertEqual(trim(-9, target_lufs=-23).final_trim_db, -14)

    def test_quiet_offset_lowers_the_target(self):
        item = trim(-9, quiet_offset_db=-6)
        self.assertEqual((item.effective_target_lufs, item.final_trim_db), (-22, -13))

    def test_quiet_offset_brings_a_quiet_source_into_reach(self):
        self.assertEqual(trim(-20, -4, quiet_offset_db=-6).under_target_db, 0)

    def test_decimals_are_clean(self):
        self.assertEqual(trim(-13.3).final_trim_db, -2.7)

    def test_negative_manual_trim_is_added(self):
        item = trim(-9, manual=-2.5)
        self.assertEqual((item.manual_trim_db, item.final_trim_db, item.post_trim_lufs), (-2.5, -9.5, -18.5))

    def test_zero_manual_trim(self):
        self.assertEqual((trim(manual=0).final_trim_db, trim(manual=0).manual_trim_refused), (-7, False))

    def test_refused_manual_trim_counts_as_zero(self):
        item = trim(manual=3)
        self.assertEqual((item.manual_trim_db, item.manual_trim_refused, item.final_trim_db), (0, True, -7))

    def test_order_is_kept(self):
        names = [item.name for item in ln.compute_source_trims([source('b'), source('a')])]
        self.assertEqual(names, ['b', 'a'])

    def test_takes_source_objects(self):
        self.assertEqual(ln.compute_source_trims((ln.SourceLoudness('Pop', -9, -1, 6),)),
                         ln.compute_source_trims([source()]))

    def test_input_is_not_changed(self):
        values = [source(manual_trim_db=3)]
        before = copy.deepcopy(values)
        audit(*values)
        self.assertEqual(values, before)

    def test_under_target_warns(self):
        report = audit(source(lufs=-20, peak=-4))
        self.assertEqual((report.status, self.bad_codes(report)), ('WARN', ['UNDER_TARGET_ANALOG_TRIM_NOTE']))

    def test_under_target_advice(self):
        text = audit(source(lufs=-20, peak=-4)).recommendations()[0]
        for part in ('analog preamplifier by 4 dB', 'quietest', '-20 LUFS'):
            self.assertIn(part, text)

    def test_under_target_advice_counts_the_quiet_offset(self):
        values = [source(lufs=-24, peak=-9)]
        report = audit(*values, quiet_offset_db=-6)
        self.assertIn('lower the target to -18 LUFS', report.recommendations()[0])
        self.assertEqual(audit(*values, quiet_offset_db=-6, target_lufs=-18).status, 'PASS')

    def test_under_target_advice_names_only_a_target_that_is_accepted(self):
        for lufs, named in ((-40, True), (-40.01, False), (-70, False)):
            text = audit(source(lufs=lufs, peak=lufs + 10)).recommendations()[0]
            self.assertEqual('lower the target' in text, named, lufs)
            self.assertIn('quietest', text)

    def test_under_target_by_a_hair(self):
        self.assertIn('UNDER_TARGET_ANALOG_TRIM_NOTE', self.codes(audit(source(lufs=-16.01, peak=-4))))
        self.assertNotIn('UNDER_TARGET_ANALOG_TRIM_NOTE', self.codes(audit(source(lufs=-16, peak=-4))))

    def test_under_target_names_every_source(self):
        report = audit(source('a', -20, -4), source('b', -18, -4), source('c'))
        self.assertEqual([item.source for item in report.findings if item.severity == 'WARN'], ['a', 'b'])

    def test_under_target_source_still_gets_the_peak_guard(self):
        item = trim(-20, 0.5)
        self.assertEqual((item.loudness_trim_db, item.true_peak_guard_db, item.final_trim_db), (0, -1.5, -1.5))


class QuietestAnchorTests(Case):
    def test_anchors_to_the_quietest_source(self):
        items = ln.compute_source_trims([source('v', -20, -4), source('p')], anchor_mode='quietest')
        self.assertEqual([item.final_trim_db for item in items], [0, -11])
        self.assertEqual([item.post_trim_lufs for item in items], [-20, -20])

    def test_target_wins_if_it_is_lower(self):
        self.assertEqual(ln.effective_target_lufs([source()], anchor_mode='quietest'), -16)

    def test_offset_pulls_below_the_quietest(self):
        self.assertEqual(ln.effective_target_lufs([source(lufs=-20, peak=-4)], -16, -6, 'quietest'), -22)

    def test_offset_that_stays_above_the_quietest(self):
        self.assertEqual(ln.effective_target_lufs([source(lufs=-20, peak=-4)], -16, -2, 'quietest'), -20)

    def test_no_under_target_note(self):
        report = audit(source('v', -30, -10), source('p'), anchor_mode='quietest')
        self.assertEqual((report.status, report.normalized_spread_db), ('PASS', 0))

    def test_one_source(self):
        self.assertEqual(trim(-20, -4, anchor_mode='quietest').final_trim_db, 0)

    def test_same_as_target_mode_if_all_are_louder(self):
        sources = [source('a'), source('b', -12)]
        self.assertEqual(ln.compute_source_trims(sources),
                         ln.compute_source_trims(sources, anchor_mode='quietest'))

    def test_never_leaves_a_source_under_the_target(self):
        rng = random.Random(3)
        for _ in range(200):
            sources = [source(str(index), rng.uniform(-60, 0), rng.uniform(-10, 3)) for index in range(4)]
            items = ln.compute_source_trims(sources, anchor_mode='quietest', quiet_offset_db=rng.uniform(-20, 0))
            self.assertTrue(all(item.under_target_db == 0 for item in items))


class SpreadTests(Case):
    def test_raw_and_normalized(self):
        report = audit(source('a', -8), source('b', -15), source('c', -12))
        self.assertEqual((report.raw_spread_db, report.normalized_spread_db), (7, 0))

    def test_under_target_leaves_a_spread(self):
        report = audit(source('a', -8), source('b', -20, -4))
        self.assertEqual((report.raw_spread_db, report.normalized_spread_db), (12, 4))

    def test_one_source_has_none(self):
        self.assertEqual((audit().raw_spread_db, audit().normalized_spread_db), (0, 0))

    def test_boundary(self):
        self.assertIn('RAW_SPREAD_OK', self.codes(audit(source('a', -8.1), source('b', -14.1))))
        self.assertIn('RAW_SPREAD_NOTE', self.codes(audit(source('a', -8.1), source('b', -14.11))))

    def test_note_does_not_change_the_verdict(self):
        report = audit(source('a', -8), source('b', -16))
        self.assertEqual((report.status, 'RAW_SPREAD_NOTE' in self.codes(report)), ('PASS', True))

    def test_note_tells_the_reduction(self):
        report = audit(source('a', -8), source('b', -20, -4))
        text = next(item.message for item in report.findings if item.code == 'RAW_SPREAD_NOTE')
        self.assertIn('8 dB less of a volume shock', text)
        self.assertEqual(report.to_dict()['spread_reduction_db'], 8)

    def test_manual_trim_counts(self):
        self.assertEqual(audit(source('a'), source('b', manual_trim_db=-3)).normalized_spread_db, 3)

    def test_no_improvement_is_not_called_one(self):
        report = audit(source('a', -8), source('b', -16, manual_trim_db=-8))
        self.assertIn('no improvement', next(item.message for item in report.findings
                                             if item.code == 'RAW_SPREAD_NOTE'))


class TruePeakTests(Case):
    def test_guard_adds_to_the_loudness_trim(self):
        item = trim(-15, 1)
        self.assertEqual((item.loudness_trim_db, item.true_peak_guard_db, item.final_trim_db), (-1, -1, -2))
        self.assertEqual(item.post_trim_true_peak_dbtp, -1)

    def test_no_guard_if_the_loudness_trim_is_enough(self):
        self.assertEqual((trim(-9, 1).true_peak_guard_db, trim(-9, 1).post_trim_true_peak_dbtp), (0, -6))

    def test_no_guard_exactly_at_the_ceiling(self):
        self.assertEqual(trim(-16, -1).true_peak_guard_db, 0)

    def test_guard_just_above_the_ceiling(self):
        self.assertEqual(trim(-16, -0.99).true_peak_guard_db, -0.01)

    def test_inter_sample_over(self):
        item = trim(-16, 2.4)
        self.assertEqual((item.true_peak_guard_db, item.post_trim_true_peak_dbtp), (-3.4, -1))

    def test_guarded_source_is_noted(self):
        report = audit(source(lufs=-16, peak=0))
        self.assertEqual((report.status, 'TRUE_PEAK_GUARD_APPLIED' in self.codes(report)), ('PASS', True))

    def test_no_note_without_a_guard(self):
        self.assertNotIn('TRUE_PEAK_GUARD_APPLIED', self.codes(audit()))

    def test_manual_trim_comes_after_the_guard(self):
        item = trim(-16, 0, manual=-2)
        self.assertEqual((item.true_peak_guard_db, item.final_trim_db, item.post_trim_true_peak_dbtp), (-1, -3, -3))

    def test_random_sources_hold_every_promise(self):
        rng = random.Random(7)
        for _ in range(1000):
            ceiling, target, offset = rng.uniform(-6, -0.3), rng.uniform(-30, -5), rng.uniform(-20, 0)
            item = trim(rng.uniform(-60, 3), rng.uniform(-30, 12), rng.choice((None, 5, rng.uniform(-20, 0))),
                        target_lufs=target, max_true_peak_dbtp=ceiling, quiet_offset_db=offset)
            self.assertLessEqual(item.final_trim_db, 0)
            self.assertLessEqual(item.post_trim_true_peak_dbtp, ceiling + 1e-6)
            self.assertLessEqual(item.post_trim_lufs, max(target + offset, item.integrated_lufs) + 1e-6)

    def test_limiter_below_the_peaks_is_noted(self):
        report = audit(source(lufs=-16, peak=-1.5), limiter_dbfs=-3)
        self.assertEqual((report.status, 'LIMITER_BELOW_PEAKS' in self.codes(report)), ('PASS', True))
        self.assertNotIn('LIMITER_BELOW_PEAKS', self.codes(audit(source(lufs=-16, peak=-3), limiter_dbfs=-3)))


def _add_ceiling_tests():
    def make(ceiling):
        def test(self):
            for peak in (-12.0, ceiling, -0.2, 0.0, 1.7):
                item = trim(-16, peak, max_true_peak_dbtp=ceiling)
                self.assertAlmostEqual(item.true_peak_guard_db, min(0, ceiling - peak), 6)
                self.assertLessEqual(item.post_trim_true_peak_dbtp, ceiling)
        return test
    for ceiling in (-6.0, -5.0, -4.0, -3.0, -2.0, -1.5, -1.0, -0.5, -0.3):
        setattr(TruePeakTests, f"test_ceiling_{str(-ceiling).replace('.', '_')}", make(ceiling))


class PeakToLoudnessTests(Case):
    def test_ratio(self):
        self.assertEqual((trim(-9, -0.5).plr_db, trim(-5.5, -0.1).plr_db), (8.5, 5.4))

    def test_below_6_warns(self):
        report = audit(source(lufs=-5.5, peak=-0.1))
        self.assertEqual((report.status, self.bad_codes(report)), ('WARN', ['BRICKWALL_THERMAL_WARN']))

    def test_exactly_6_passes(self):
        for lufs, peak in ((-6, 0), (-6.1, -0.1), (-6.3, -0.3), (-7.7, -1.7)):
            self.assertEqual(audit(source(lufs=lufs, peak=peak)).status, 'PASS', (lufs, peak))

    def test_5_99_warns(self):
        self.assertEqual(audit(source(lufs=-6.09, peak=-0.1)).status, 'WARN')

    def test_the_trims_do_not_change_it(self):
        item = trim(-5, 0.5, manual=-3)
        self.assertAlmostEqual(item.post_trim_true_peak_dbtp - item.post_trim_lufs, item.plr_db)

    def test_advice(self):
        text = audit(source(lufs=-5, peak=-0.1)).recommendations()[0]
        self.assertIn('limiter', text)
        self.assertIn('sessions', text)

    def test_names_the_source(self):
        report = audit(source('a'), source('b', -5, -0.1))
        self.assertEqual([item.source for item in report.findings if item.severity == 'WARN'], ['b'])


class SafetyBoundTests(Case):
    def fails(self, report, code):
        self.assertEqual((report.status, report.ok, self.codes(report, 'FAIL')), ('FAIL', False, [code]))
        self.assertLessEqual(max(gains(ln.camilladsp_config(report))), 0)
        self.lints(ln.camilladsp_config(report))

    def test_manual_boost(self):
        for value in (1e-9, 0.1, 3, 60, 1e300):
            self.fails(audit(source(manual_trim_db=value)), 'POSITIVE_GAIN_FORBIDDEN')

    def test_every_boost_is_named(self):
        report = audit(source('a', manual_trim_db=1), source('b', manual_trim_db=2), source('c'))
        self.assertEqual([item.source for item in report.findings if item.severity == 'FAIL'], ['a', 'b'])

    def test_positive_quiet_offset(self):
        for value in (1e-9, 0.1, 6, 1e300):
            report = audit(quiet_offset_db=value)
            self.fails(report, 'POSITIVE_GAIN_FORBIDDEN')
            self.assertEqual((report.quiet_offset_db, report.effective_target_lufs), (0, -16))

    def test_trims_refuse_a_positive_quiet_offset(self):
        self.refused('quiet_offset_db:', trim, quiet_offset_db=1, code='positive_gain_forbidden')
        self.refused('quiet_offset_db:', ln.effective_target_lufs, [source()], -16, 0.5)

    def test_quiet_offset_of_zero(self):
        self.assertEqual(audit(quiet_offset_db=0).status, 'PASS')

    def test_limiter_too_high_gets_the_usual_one(self):
        for value in (-0.099, -0.05, 0, 0.1, 6, 1e300):
            report = audit(limiter_dbfs=value)
            self.fails(report, 'UNSAFE_LIMITER_CEILING')
            self.assertEqual(report.limiter_dbfs, -1)

    def test_limiter_too_low_gets_the_lowest(self):
        for value in (-12.001, -20, -1e300):
            report = audit(limiter_dbfs=value)
            self.fails(report, 'UNSAFE_LIMITER_CEILING')
            self.assertEqual(report.limiter_dbfs, -12)

    def test_limiter_bounds_pass(self):
        for value in (-12.0, -12, -6, -0.1):
            report = audit(limiter_dbfs=value)
            self.assertEqual((report.status, report.limiter_dbfs), ('PASS', value))

    def test_limiter_bounds_are_those_of_the_device(self):
        self.assertEqual(ln.LIMITER_DB, audio_device.LIMITER_DB)

    def test_play_cap(self):
        for value in (240.001, 241, 300, 1e300):
            self.fails(audit(session_minutes=value), 'PLAY_CAP_EXCEEDED')

    def test_play_cap_bounds_pass(self):
        for value in (0.1, 1, 239.9, 240, 240.0):
            self.assertEqual(audit(session_minutes=value).status, 'PASS')

    def test_session_of_zero_or_less_is_invalid(self):
        for value in (0, 0.0, -0.0, -1, -240):
            self.refused('session_minutes:', audit, session_minutes=value)

    def test_without_a_session(self):
        report = audit().to_dict()
        self.assertEqual(report['play_cap'], {'session_minutes': None, 'play_cap_minutes': 240, 'within_cap': None})
        self.assertIn('session_minutes', report['not_judged'][0])

    def test_all_failures_at_once(self):
        report = audit(source(manual_trim_db=3), quiet_offset_db=3, limiter_dbfs=0, session_minutes=300)
        self.assertEqual(self.codes(report, 'FAIL'), ['POSITIVE_GAIN_FORBIDDEN', 'POSITIVE_GAIN_FORBIDDEN',
                                                      'UNSAFE_LIMITER_CEILING', 'PLAY_CAP_EXCEEDED'])

    def test_failure_wins_over_a_warning(self):
        report = audit(source(lufs=-5, peak=-0.1), session_minutes=300)
        self.assertEqual(report.status, 'FAIL')
        self.assertIn('Keep the session', report.recommendations()[0])


class AssertCutOnlyTests(Case):
    def config(self):
        return ln.camilladsp_config(audit(source('a'), source('b')))

    def test_takes_what_is_safe(self):
        self.assertIsNone(ln.assert_cut_only())
        self.assertIsNone(ln.assert_cut_only([0, -0.0, -3.5], -6, self.config()))
        self.assertIsNone(ln.assert_cut_only(audit().trims))

    def test_refuses_a_positive_trim(self):
        for value in (1e-12, 0.1, 3):
            self.refused('trims[1]:', ln.assert_cut_only, [0, value], code='unsafe_filter')

    def test_refuses_a_positive_offset(self):
        self.refused('quiet_offset_db:', ln.assert_cut_only, [], 0.1)

    def test_refuses_what_is_no_number(self):
        for value in NOT_NUMBERS.values():
            self.refused('trims[0]:', ln.assert_cut_only, [value])
            self.refused('quiet_offset_db:', ln.assert_cut_only, [], value)

    def test_refuses_no_list(self):
        for value in (None, 3, 'x', {}):
            self.refused('trims:', ln.assert_cut_only, value)

    def test_refuses_any_positive_part_of_a_trim(self):
        for key in ('loudness_trim_db', 'true_peak_guard_db', 'manual_trim_db', 'final_trim_db'):
            item = dataclasses.replace(trim(), **{key: 0.5})
            self.refused(f'trims[0].{key}:', ln.assert_cut_only, [item])

    def test_refuses_a_positive_gain_that_is_not_in_use(self):
        config = self.config()
        self.assertNotIn('trim_b', config['pipeline'][0]['names'])
        config['filters']['trim_b']['parameters']['gain'] = 0.1
        self.refused('filters[trim_b].gain:', ln.assert_cut_only, [], 0, config)

    def test_refuses_a_linear_scale(self):
        config = self.config()
        config['filters']['trim_a']['parameters']['scale'] = 'linear'
        self.refused('filters[trim_a]:', ln.assert_cut_only, [], 0, config)

    def test_refuses_an_unsafe_limiter(self):
        for value in (0, -0.05, -12.1, 3, NAN, True, None, '-1'):
            config = self.config()
            config['filters']['lufs_limiter']['parameters']['clip_limit'] = value
            self.refused('filters[lufs_limiter].clip_limit:', ln.assert_cut_only, [], 0, config)

    def test_refuses_a_missing_limiter(self):
        config = self.config()
        del config['filters']['lufs_limiter']
        self.refused('filters:', ln.assert_cut_only, [], 0, config)

    def test_refuses_a_second_limiter(self):
        config = self.config()
        config['filters']['other'] = config['filters']['lufs_limiter']
        self.refused('filters:', ln.assert_cut_only, [], 0, config)

    def test_refuses_another_filter(self):
        config = self.config()
        config['filters']['eq'] = {'type': 'Biquad', 'parameters': {}}
        self.refused('filters[eq]:', ln.assert_cut_only, [], 0, config)

    def test_refuses_a_pipeline_that_does_not_end_with_the_limiter(self):
        for names in ([], ['trim_a'], ['lufs_limiter', 'trim_a'], ['lufs_limiter', 'lufs_limiter'], ['none'], None,
                      [1]):
            config = self.config()
            config['pipeline'][0]['names'] = names
            self.refused('pipeline:', ln.assert_cut_only, [], 0, config)

    def test_refuses_a_bypassed_step(self):
        config = self.config()
        config['pipeline'][0]['bypassed'] = True
        self.refused('pipeline:', ln.assert_cut_only, [], 0, config)

    def test_refuses_other_shapes(self):
        for config in ([], {}, 'x', {'filters': {}}, {'filters': [], 'pipeline': []},
                       {**self.config(), 'mixers': {}}, {**self.config(), 'pipeline': []}):
            self.refused('', ln.assert_cut_only, [], 0, config, code='unsafe_filter')

    def test_a_tampered_report_gives_no_config(self):
        report = audit()
        for bad in (dataclasses.replace(report, trims=(dataclasses.replace(report.trims[0], final_trim_db=2.0),)),
                    dataclasses.replace(report, limiter_dbfs=0.0), dataclasses.replace(report, quiet_offset_db=1.0)):
            for function in (ln.camilladsp_config, ln.camilladsp_yaml, ln.LufsNormalizerReport.to_dict):
                self.refused('', function, bad, code='unsafe_filter')


class CamillaTests(Case):
    def test_config_of_all_sources(self):
        config = ln.camilladsp_config(audit(source('Pop'), source('My Vinyl', -18, -4), anchor_mode='quietest'))
        self.assertEqual(config, {
            'filters': {
                'trim_pop': {'type': 'Gain', 'parameters': {'gain': -9.0, 'inverted': False, 'mute': False}},
                'trim_my_vinyl': {'type': 'Gain', 'parameters': {'gain': 0.0, 'inverted': False, 'mute': False}},
                'lufs_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False}}},
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['trim_pop', 'lufs_limiter']}]})

    def test_config_of_one_source(self):
        config = ln.camilladsp_config(audit(source('a'), source('b', -12)), 'b')
        self.assertEqual((list(config['filters']), gains(config)), (['trim_b', 'lufs_limiter'], [-4]))
        self.assertEqual(config['pipeline'][0]['names'], ['trim_b', 'lufs_limiter'])

    def test_trims_never_add_up(self):
        """Two gains in one step would cut every source by the sum."""
        result = self.lints(ln.camilladsp_config(audit(source('a', -9), source('b', -11), source('c', -10))))
        self.assertEqual([item['peak_gain_db'] for item in result['channels']], [-7, -7])

    def test_linter_sees_the_trim_and_the_limiter(self):
        report = audit(source('a'), source('b', -12), limiter_dbfs=-2.5)
        for item in report.trims:
            for channel in self.lints(ln.camilladsp_config(report, item.name))['channels']:
                self.assertAlmostEqual(channel['peak_gain_db'], item.final_trim_db, 3)
                self.assertEqual(channel['limiter_ceiling_db'], -2.5)

    def test_unknown_source(self):
        for value in ('none', 'POP', '', 1, []):
            self.refused('source_name:', ln.camilladsp_config, audit(), value, code='unknown_source')
            self.refused('source_name:', ln.camilladsp_yaml, audit(), value, code='unknown_source')

    def test_no_report(self):
        for value in (None, {}, audit().to_dict()):
            self.refused('report:', ln.camilladsp_config, value)

    def test_names_are_plain_and_unique(self):
        names = ('a b', 'a-b', 'a b 2', '???', '日本', 'Café', 'x' * 64, 'x' * 63, 'null', '# no: yes')
        report = audit(*(source(name) for name in names))
        found = [item.filter_name for item in report.trims]
        self.assertEqual(found[:6], ['trim_a_b', 'trim_a_b_2', 'trim_a_b_2_2', 'trim_source', 'trim_source_2',
                                     'trim_cafe'])
        self.assertEqual(len(set(found)), len(names))
        for name in found:
            self.assertRegex(name, r'\Atrim_[a-z0-9_]+\Z')
        self.assertEqual(read_yaml(ln.camilladsp_yaml(report)), ln.camilladsp_config(report))

    def test_most_sources(self):
        report = audit(*(source(f'source {index}', -5 - index / 2, 0) for index in range(ln.MAX_SOURCES)))
        self.assertEqual(len(gains(self.lints_all(report))), ln.MAX_SOURCES)

    def lints_all(self, report):
        config = ln.camilladsp_config(report)
        self.lints(config)
        return config

    def test_deepest_possible_cut_lints(self):
        report = audit(source(lufs=3, peak=12, manual_trim_db=-60), target_lufs=-40, quiet_offset_db=-40)
        self.assertEqual(report.trims[0].final_trim_db, -143)
        self.lints_all(report)

    def test_yaml_never_has_an_exponent(self):
        text = ln.camilladsp_yaml(audit(source(lufs=-15.99999, peak=-3)))
        self.assertIn('gain: -0.00001\n', text)

    def test_yaml_names_the_sources(self):
        text = ln.camilladsp_yaml(audit(source('Pop: loud')))
        self.assertIn('#   trim_pop_loud: Pop: loud\n', text)

    def test_yaml_of_a_failure_says_so(self):
        self.assertIn('Verdict FAIL', ln.camilladsp_yaml(audit(limiter_dbfs=0)))
        self.assertNotIn('FAIL', ln.camilladsp_yaml(audit()))

    def test_changing_a_config_does_not_change_the_report(self):
        report = audit()
        ln.camilladsp_config(report)['filters'].clear()
        self.assertEqual(len(ln.camilladsp_config(report)['filters']), 2)


class ValidationTests(Case):
    def test_sources_must_be_a_list(self):
        for value in (0, 'x', {}, source(), (), [], True, {source()['name']}):
            self.refused('sources:', ln.audit_lufs_normalizer, value)
            self.refused('sources:', ln.compute_source_trims, value)

    def test_sources_are_required(self):
        self.refused('sources:', ln.audit_lufs_normalizer, code='missing_field')

    def test_too_many_sources(self):
        self.refused('sources:', audit, *(source(str(index)) for index in range(33)))

    def test_a_source_must_be_an_object(self):
        for value in (None, 1, 'x', [], True):
            self.refused('sources[1]:', audit, source(), value)

    def test_every_field_is_required(self):
        for key in source():
            for value in (source(), {**source(), key: None}):
                if value[key] is not None:
                    del value[key]
                self.refused(f'sources[0].{key}: is required', audit, value, code='missing_field')

    def test_unknown_field(self):
        self.refused('sources[0]:', audit, source(boost=3), code='unknown_field')

    def test_unknown_argument(self):
        with self.assertRaises(TypeError):
            audit(boost=3)

    def test_duplicate_names(self):
        for names in (('a', 'a'), ('Pop', 'POP'), ('Straße', 'STRASSE'), ('Caf\u00e9', 'CAFE\u0301')):
            self.refused('sources[1].name:', audit, *map(source, names))

    def test_bad_names(self):
        for value in ('', ' ', ' a', 'a ', 'a\nb', 'a\x00', '\u2028', '\ud800', 'x' * 65, 1, True, [], b'a'):
            self.refused('sources[0].name:', audit, source(value))

    def test_longest_name(self):
        self.assertEqual(audit(source('x' * 64)).trims[0].name, 'x' * 64)

    def test_anchor_mode(self):
        for value in ('', 'TARGET', 'loudest', 1, True, [], {}):
            self.refused('anchor_mode:', audit, anchor_mode=value)
            self.refused('anchor_mode:', trim, anchor_mode=value)

    def test_preset(self):
        for value in ('', 'unknown', 1, True, [], {}):
            self.refused('preset:', ln.audit_lufs_normalizer, preset=value)

    def test_whole_numbers_become_floats(self):
        self.assertIs(type(audit(source(lufs=-9)).setup.sources[0].integrated_lufs), float)

    def test_error_payload(self):
        with self.assertRaises(ln.LufsNormalizerError) as caught:
            audit(target_lufs=0)
        self.assertEqual(ln.error_payload(caught.exception),
                         {'code': 'invalid_argument', 'message': caught.exception.message})


SETUP_NUMBERS = ('target_lufs', 'max_true_peak_dbtp', 'quiet_offset_db', 'limiter_dbfs', 'session_minutes')
SOURCE_NUMBERS = ('integrated_lufs', 'true_peak_dbtp', 'lra_lu', 'manual_trim_db')


def _add_validation_tests():
    """One test for every number and every value that is none, and one for each finite bound."""
    def call(name, value):
        return audit({**source(), name: value}) if name in SOURCE_NUMBERS else audit(**{name: value})

    def start(name):
        return f'sources[0].{name}:' if name in SOURCE_NUMBERS else f'{name}:'

    def make_wrong(name, value):
        return lambda self: self.refused(start(name), call, name, value, code='invalid_argument')

    def make_bound(name, bound, step):
        def test(self):
            setup = call(name, bound).setup
            self.assertEqual(getattr(setup.sources[0] if name in SOURCE_NUMBERS else setup, name), bound)
            self.refused(start(name), call, name, bound + step, code='invalid_argument')
        return test

    for name in (*SOURCE_NUMBERS, *SETUP_NUMBERS):
        for label, value in NOT_NUMBERS.items():
            setattr(ValidationTests, f'test_{name}_refuses_{label}', make_wrong(name, value))
        low, high, _ = ln.LIMITS[name]
        if math.isfinite(low) and name != 'session_minutes':
            setattr(ValidationTests, f'test_{name}_lowest', make_bound(name, low, -0.01))
        if math.isfinite(high):
            setattr(ValidationTests, f'test_{name}_highest', make_bound(name, high, 0.01))


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(list(ln.PRESETS), list(STATUS))

    def test_the_list_is_a_copy(self):
        ln.list_presets()['mixed-garage-sources']['sources'][0]['integrated_lufs'] = 0
        self.assertEqual(ln.PRESETS['mixed-garage-sources']['sources'][0]['integrated_lufs'], -8.5)

    def test_a_stated_value_replaces_the_one_of_the_preset(self):
        for name, value in (('unsafe-limiter-0dbfs', {'limiter_dbfs': -1}), ('play-cap-over-240m',
                            {'session_minutes': 240}), ('quiet-phono-under-target', {'anchor_mode': 'quietest'})):
            self.assertEqual(ln.audit_lufs_normalizer(preset=name, **value).status, 'PASS')

    def test_own_sources_replace_those_of_the_preset(self):
        report = ln.audit_lufs_normalizer([source('mine')], preset='quiet-hours-night-6db')
        self.assertEqual(([item.name for item in report.trims], report.effective_target_lufs), (['mine'], -22))

    def test_brickwalled_ratio(self):
        self.assertEqual(ln.audit_lufs_normalizer(preset='brickwalled-edm-stream').trims[0].plr_db, 5.4)


def _add_preset_tests():
    def make(name, status):
        def report():
            return ln.audit_lufs_normalizer(preset=name)

        def has_its_status(self):
            self.assertEqual((report().status, report().ok, report().preset), (status, status != 'FAIL', name))

        def has_its_reasons(self):
            self.assertEqual(self.bad_codes(report()), REASONS.get(name, []))

        def has_its_trims(self):
            trims, target, raw, normalized = EXPECTED[name]
            found = report()
            self.assertEqual([item.final_trim_db for item in found.trims], trims)
            self.assertEqual((found.effective_target_lufs, found.raw_spread_db, found.normalized_spread_db),
                             (target, raw, normalized))

        def applies_nothing(self):
            data = report().to_dict()
            self.assertIs(data['applied'], False)
            self.assertIs(data['live_sound_changed'], False)

        def is_cut_only(self):
            config = ln.camilladsp_config(report())
            ln.assert_cut_only(report().trims, report().quiet_offset_db, config)
            self.assertLessEqual(max(gains(config)), 0)

        def lints(self):
            self.lints(ln.camilladsp_config(report()))

        def lints_for_every_source(self):
            for item in report().trims:
                self.lints(ln.camilladsp_config(report(), item.name))

        def yaml_is_the_config(self):
            for item in (None, *(item.name for item in report().trims)):
                self.assertEqual(read_yaml(ln.camilladsp_yaml(report(), item)), ln.camilladsp_config(report(), item))

        def survives_json(self):
            data = report().to_dict()
            self.assertEqual(json.loads(json.dumps(data, allow_nan=False)), data)

        def inputs_give_the_same_report(self):
            again = ln.audit_lufs_normalizer(**json.loads(json.dumps(report().to_dict()['inputs'])))
            self.assertEqual(dataclasses.replace(report(), preset=None), again)

        def exit_status(self):
            code, out, err = run_main('--preset', name)
            self.assertEqual((code, err), (1 if status == 'FAIL' else 0, ''))
            self.assertTrue(out.startswith(f'LUFS normalizer: {status}\n'))

        def json_output(self):
            code, out, err = run_main('--preset', name, '--json')
            self.assertEqual((code, json.loads(out), err), (1 if status == 'FAIL' else 0, report().to_dict(), ''))

        def yaml_output(self):
            code, out, err = run_main('--preset', name, '--emit-yaml')
            self.assertEqual((code, out, err), (1 if status == 'FAIL' else 0, ln.camilladsp_yaml(report()), ''))
        return (has_its_status, has_its_reasons, has_its_trims, applies_nothing, is_cut_only, lints,
                lints_for_every_source, yaml_is_the_config, survives_json, inputs_give_the_same_report, exit_status,
                json_output, yaml_output)

    for name, status in STATUS.items():
        for test in make(name, status):
            setattr(PresetTests, f"test_{name.replace('-', '_')}_{test.__name__}", test)


class ReportTests(Case):
    def test_keys(self):
        for report in (audit(), audit(session_minutes=300, limiter_dbfs=0)):
            self.assertEqual(set(report.to_dict()), REPORT_KEYS)

    def test_kind(self):
        report = audit().to_dict()
        self.assertEqual((report['schema_version'], report['kind']), (1, 'lufs_normalizer'))

    def test_inputs_keep_what_was_refused(self):
        report = audit(source(manual_trim_db=3), quiet_offset_db=2, limiter_dbfs=0).to_dict()
        self.assertEqual((report['inputs']['quiet_offset_db'], report['inputs']['limiter_dbfs']), (2, 0))
        self.assertEqual((report['quiet_offset_db'], report['limiter_dbfs']), (0, -1))
        self.assertEqual(report['inputs']['sources'][0]['manual_trim_db'], 3)
        self.assertEqual(report['sources'][0]['manual_trim_db'], 0)

    def test_warnings_and_violations(self):
        report = audit(source(lufs=-5, peak=-0.1), limiter_dbfs=0).to_dict()
        self.assertEqual((len(report['warnings']), len(report['violations']), len(report['recommendations'])),
                         (1, 1, 2))

    def test_a_pass_recommends_nothing(self):
        self.assertEqual(audit().recommendations(), ())

    def parts(self):
        report = audit(session_minutes=60)
        return report, report.setup, report.setup.sources[0], report.trims[0], report.findings[0]

    def test_everything_is_frozen(self):
        for item in self.parts():
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(item, dataclasses.fields(item)[0].name, None)

    def test_every_part_has_a_plain_dict(self):
        for item in self.parts():
            data = item.to_dict()
            self.assertEqual(json.loads(json.dumps(data, allow_nan=False)), data)


def run_main(*argv, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    text = io.TextIOWrapper(io.BytesIO(stdin if isinstance(stdin, bytes) else (stdin or '').encode()))
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, 'stdin', text):
        try:
            code = ln.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class CommandCase(Case):
    def bad(self, *argv, stdin=None):
        code, out, err = run_main(*argv, stdin=stdin)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def report(self, *argv, stdin=None):
        code, out, err = run_main(*argv, '--json', stdin=stdin)
        report = json.loads(out)
        self.assertEqual((code, err), (0 if report['ok'] else 1, ''))
        return report


class CommandLineTests(CommandCase):
    PRESET = ('--preset', 'mixed-garage-sources')

    def test_list_presets(self):
        code, out, err = run_main('--list-presets')
        self.assertEqual((code, err, len(out.splitlines())), (0, '', 9))
        for name in STATUS:
            self.assertIn(name, out)

    def test_list_presets_as_json(self):
        self.assertEqual(json.loads(run_main('--list-presets', '--json')[1]), ln.list_presets())

    def test_all(self):
        code, out, err = run_main('--all')
        self.assertEqual((code, err), (1, ''))
        for name, status in STATUS.items():
            self.assertRegex(out, rf'\[{status}\] {name}\b')

    def test_all_as_json(self):
        code, out, _ = run_main('--all', '--json')
        result = json.loads(out)
        self.assertEqual((code, result['ok'], result['status'], result['applied'], result['live_sound_changed']),
                         (1, False, 'FAIL', False, False))
        self.assertEqual({item['preset']: item['status'] for item in result['reports']}, STATUS)

    def test_all_succeeds_if_no_preset_fails(self):
        good = {name: values for name, values in ln.PRESETS.items() if STATUS[name] != 'FAIL'}
        with mock.patch.object(ln, 'PRESETS', good):
            self.assertEqual(run_main('--all')[0], 0)

    def test_all_and_list_take_nothing_else(self):
        for start in ('--all', '--list-presets'):
            for more in (('--emit-yaml',), ('--target-lufs', '-20'), ('--anchor-mode', 'target')):
                self.assertIn(start, self.bad(start, *more))

    def test_target(self):
        self.assertEqual(self.report(*self.PRESET, '--target-lufs', '-20')['effective_target_lufs'], -20)

    def test_quiet_offset(self):
        self.assertEqual(self.report(*self.PRESET, '--quiet-offset-db', '-6')['effective_target_lufs'], -22)

    def test_positive_quiet_offset(self):
        report = self.report(*self.PRESET, '--quiet-offset-db', '3')
        self.assertEqual((report['status'], max(gains(report['camilladsp_config']))), ('FAIL', 0))

    def test_true_peak_ceiling(self):
        report = self.report(*self.PRESET, '--max-true-peak-dbtp', '-3')
        self.assertEqual([item['true_peak_guard_db'] for item in report['sources']], [0, 0, -1.5])

    def test_anchor_mode(self):
        self.assertEqual(self.report('--preset', 'quiet-phono-under-target', '--anchor-mode', 'quietest')['status'],
                         'PASS')

    def test_limiter(self):
        for value, status in (('-12', 'PASS'), ('-0.1', 'PASS'), ('0', 'FAIL'), ('-12.1', 'FAIL')):
            self.assertEqual(self.report(*self.PRESET, '--limiter-dbfs', value)['status'], status)

    def test_session(self):
        for value, status in (('240', 'PASS'), ('240.5', 'FAIL')):
            self.assertEqual(self.report(*self.PRESET, '--session-minutes', value)['status'], status)

    def test_yaml_of_one_source(self):
        code, out, _ = run_main(*self.PRESET, '--emit-yaml', '--source', 'Podcast')
        self.assertEqual((code, gains(read_yaml(out))), (0, [0]))
        self.lints(read_yaml(out))

    def test_yaml_of_an_unknown_source(self):
        self.assertIn('source_name:', self.bad(*self.PRESET, '--emit-yaml', '--source', 'none'))

    def test_source_needs_yaml(self):
        self.bad(*self.PRESET, '--source', 'Podcast')

    def test_json_and_yaml_exclude_each_other(self):
        self.bad(*self.PRESET, '--json', '--emit-yaml')

    def test_text_shows_all_parts(self):
        out = run_main('--preset', 'quiet-phono-under-target')[1]
        for part in ('Target', 'True-peak ceiling', 'Limiter', 'Spread', 'Play cap', 'Quiet Phono Aux', 'Checks:',
                     'Recommendations:', 'Assumptions:', 'CamillaDSP:', 'Read-only'):
            self.assertIn(part, out)

    def test_text_has_no_negative_zero(self):
        values = [source(lufs=-15.998, peak=-1.5), source('b', -16, -0.998), source('c', -16, -3, manual_trim_db=-0.004)]
        code, out, _ = run_main('--input', '-', stdin=json.dumps(values))
        self.assertEqual(code, 0)
        self.assertNotRegex(out, r'-0\.00\b')

    def test_text_shows_a_quiet_offset_of_negative_zero_as_0(self):
        self.assertIn('quiet offset 0 dB', run_main(*self.PRESET, '--quiet-offset-db=-0.0')[1])

    def test_nothing_given(self):
        self.assertIn('sources:', self.bad())

    def test_unknown_preset(self):
        self.assertIn('preset:', self.bad('--preset', 'unknown'))

    def test_unknown_anchor_mode(self):
        self.assertIn('anchor_mode:', self.bad(*self.PRESET, '--anchor-mode', 'loudest'))

    def test_not_a_number(self):
        self.bad(*self.PRESET, '--target-lufs', 'low')

    def test_wrong_arguments(self):
        for argv in (('--boost', '3'), ('--pre', 'x'), ('--preset',), ('stray',), (*self.PRESET, '--all'),
                     (*self.PRESET, '--input', '-'), (*self.PRESET, 'two\nlines')):
            self.bad(*argv)

    def test_invalid_value_with_json(self):
        code, out, err = run_main(*self.PRESET, '--target-lufs', '0', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))
        self.assertTrue(err.startswith('error: target_lufs:'))

    def test_help(self):
        code, out, _ = run_main('--help')
        self.assertEqual(code, 0)
        self.assertIn('Exit status', out)


def _add_option_tests():
    def make(name):
        def test(self):
            for value in ('nan', 'inf', '-inf', '1e999'):
                self.assertIn(f'{name}:', self.bad(*self.PRESET, f"--{name.replace('_', '-')}={value}"))
        return test
    for name in SETUP_NUMBERS:
        setattr(CommandLineTests, f'test_{name}_is_finite', make(name))


class InputTests(CommandCase):
    DATA = {'sources': [source(), source('Vinyl', -20, -4)], 'target_lufs': -18, 'session_minutes': 60}

    def path(self, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name, 'sources.json')
        path.write_bytes(data)
        return str(path)

    def test_file(self):
        report = self.report('--input', self.path(json.dumps(self.DATA).encode()))
        self.assertEqual((report['status'], [item['final_trim_db'] for item in report['sources']]), ('WARN', [-9, 0]))

    def test_stdin(self):
        report = self.report('--input', '-', stdin=json.dumps(self.DATA))
        self.assertEqual(report, ln.audit_lufs_normalizer(**self.DATA).to_dict())

    def test_text_stdin(self):
        with mock.patch.object(sys, 'stdin', io.StringIO(json.dumps(self.DATA))):
            self.assertEqual(ln._read_input('-'), self.DATA)

    def test_closed_stdin(self):
        with mock.patch.object(sys, 'stdin', None):
            self.refused('input:', ln._read_input, '-')

    def test_list_of_sources(self):
        self.assertEqual(self.report('--input', '-', stdin=json.dumps([source()]))['status'], 'PASS')

    def test_options_replace_the_file(self):
        report = self.report('--input', '-', '--target-lufs', '-20', stdin=json.dumps(self.DATA))
        self.assertEqual((report['effective_target_lufs'], report['inputs']['session_minutes']), (-20, 60))

    def test_inputs_of_a_report(self):
        for name in STATUS:
            first = self.report('--preset', name)
            again = self.report('--input', '-', stdin=json.dumps(first['inputs']))
            self.assertEqual({**first, 'preset': None}, again)

    def test_positive_manual_trim_fails(self):
        self.assertEqual(run_main('--input', '-', stdin=json.dumps([source(manual_trim_db=1)]))[0], 1)

    def test_byte_order_mark(self):
        self.assertEqual(self.report('--input', '-', stdin=b'\xef\xbb\xbf' + json.dumps(self.DATA).encode())['ok'],
                         True)

    def test_not_json(self):
        for text in ('', '{', 'x', '{"sources": [}', b'\xff\xfe\xfd', '9' * 5000):
            self.assertIn('not valid JSON', self.bad('--input', '-', stdin=text))

    def test_nan_and_infinity(self):
        for value in ('NaN', 'Infinity', '-Infinity'):
            text = json.dumps(self.DATA).replace('-18', value)
            self.assertIn('NaN and infinities', self.bad('--input', '-', stdin=text))

    def test_number_that_overflows(self):
        self.assertIn('target_lufs:', self.bad('--input', '-', stdin=json.dumps(self.DATA).replace('-18', '-1e999')))

    def test_wrong_types(self):
        for name in ('target_lufs', 'limiter_dbfs', 'session_minutes', 'anchor_mode'):
            for value in (True, 'x', [], {}):
                self.assertIn(f'{name}:', self.bad('--input', '-', stdin=json.dumps({**self.DATA, name: value})))

    def test_other_top_level(self):
        for text in ('1', '"x"', 'null', 'true'):
            self.assertIn('must be an object', self.bad('--input', '-', stdin=text))

    def test_no_sources(self):
        for text in ('{}', '[]', '{"sources": []}', '{"sources": null}', '{"sources": {}}'):
            self.assertIn('sources:', self.bad('--input', '-', stdin=text))

    def test_unknown_field(self):
        self.assertIn('unknown field', self.bad('--input', '-', stdin=json.dumps({**self.DATA, 'boost_db': 3})))

    def test_duplicate_field(self):
        text = '{"limiter_dbfs": 0, "limiter_dbfs": -1, "sources": []}'
        self.assertIn('twice', self.bad('--input', '-', stdin=text))

    def test_duplicate_source(self):
        self.assertIn('duplicate', self.bad('--input', '-', stdin=json.dumps([source(), source()])))

    def test_deepest_nesting_that_is_read(self):
        self.assertNotIn('nested', self.bad('--input', '-', stdin=nested(32)))

    def test_too_deep(self):
        for levels in (33, 500, 100_000):
            self.assertIn('nested deeper than 32', self.bad('--input', '-', stdin=nested(levels)))

    def test_too_deep_objects(self):
        for levels in (33, 50_000):
            self.assertIn('nested deeper', self.bad('--input', '-', stdin='{"a":' * levels + '1' + '}' * levels))

    def test_too_large(self):
        text = json.dumps(self.DATA)
        self.assertIn('larger than', self.bad('--input', '-', stdin=text + ' ' * ln.MAX_INPUT_BYTES))
        self.assertIn('larger than', self.bad('--input', self.path(b' ' * (ln.MAX_INPUT_BYTES + 1))))

    def test_largest_size(self):
        self.assertTrue(self.report('--input', '-', stdin=json.dumps(self.DATA).ljust(ln.MAX_INPUT_BYTES))['ok'])

    def test_missing_file(self):
        self.assertIn('input:', self.bad('--input', self.path(b'') + '.none'))

    def test_folder(self):
        self.assertIn('input:', self.bad('--input', str(Path(self.path(b'')).parent)))

    def test_null_byte_in_the_path(self):
        self.assertIn('not a usable path', self.bad('--input', 'a\0b'))

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs named pipes')
    def test_named_pipe_does_not_hang(self):
        path = self.path(b'') + '.pipe'
        os.mkfifo(path)
        self.assertIn('not a regular file', self.bad('--input', path))


@unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
class ProcessTests(Case):
    COMMAND = (sys.executable, '-B', '-m', 'garage_audio.lufs_normalizer')

    def run_module(self, *argv, **options):
        return subprocess.run([*self.COMMAND, *argv], cwd=ROOT, text=True, timeout=60,
                              **{'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE, **options})

    def closed(self, *argv, **options):
        """A run in which nobody reads stdout."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            return self.run_module(*argv, stdout=writer, **options)
        finally:
            os.close(writer)

    def test_as_a_module(self):
        for name, code in (('mixed-garage-sources', 0), ('brickwalled-edm-stream', 0), ('unsafe-limiter-0dbfs', 1)):
            done = self.run_module('--preset', name, '--json')
            self.assertEqual((done.returncode, done.stderr, json.loads(done.stdout)['status']),
                             (code, '', STATUS[name]))

    def test_stdin(self):
        done = self.run_module('--input', '-', input=json.dumps([source()]))
        self.assertEqual((done.returncode, done.stderr), (0, ''))

    def test_deep_json(self):
        done = self.run_module('--input', '-', input=nested(400_000))
        self.assertEqual((done.returncode, done.stdout, done.stderr),
                         (2, '', 'error: input: is nested deeper than 32 levels\n'))

    def test_closed_pipe_keeps_0(self):
        for argv in (('--preset', 'mixed-garage-sources'), ('--list-presets',), ('--help',),
                     ('--preset', 'brickwalled-edm-stream', '--json')):
            done = self.closed(*argv)
            self.assertEqual((done.returncode, done.stderr), (0, ''), argv)

    def test_closed_pipe_keeps_1(self):
        for argv in (('--all',), ('--all', '--json'), ('--preset', 'play-cap-over-240m'),
                     ('--preset', 'positive-boost-requested', '--emit-yaml')):
            done = self.closed(*argv)
            self.assertEqual((done.returncode, done.stderr), (1, ''), argv)

    def test_closed_pipe_keeps_2(self):
        done = self.closed('--preset', 'unknown', '--json')
        self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1), done.stderr)
        self.assertTrue(done.stderr.startswith('error: preset:'))

    def test_closed_pipe_for_errors_too(self):
        for argv in (('--preset', 'unknown'), ('--preset', 'unknown', '--json'), ('--boost',)):
            self.assertEqual(self.closed(*argv, stderr=subprocess.STDOUT).returncode, 2, argv)

    def test_reader_that_takes_one_line(self):
        for argv, code in ((('--preset', 'mixed-garage-sources', '--json'), 0), (('--all', '--json'), 1)):
            with subprocess.Popen([*self.COMMAND, *argv], cwd=ROOT, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as process:
                head = subprocess.run(['head', '-n', '1'], stdin=process.stdout, capture_output=True, timeout=60)
                process.stdout.close()
                self.assertEqual((process.stderr.read(), process.wait(60), head.stdout), (b'', code, b'{\n'))

    def test_closed_streams(self):
        for name, code in (('mixed-garage-sources', 0), ('unsafe-limiter-0dbfs', 1), ('unknown', 2)):
            with mock.patch.object(sys, 'stdout', None), mock.patch.object(sys, 'stderr', None):
                self.assertEqual(ln.main(['--preset', name]), code)

    def test_output_that_is_not_utf_8(self):
        raw = io.BytesIO()
        with mock.patch.object(sys, 'stdout', io.TextIOWrapper(raw, encoding='ascii')):
            ln._emit('Café')
            self.assertEqual(raw.getvalue(), b'Caf\\xe9\n')


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'http', 'ctypes'})

    def test_runs_nothing_and_writes_nothing(self):
        called = {node.func.id for node in ast.walk(self.TREE)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        self.assertFalse(called & {'open', 'exec', 'eval', '__import__', 'compile', 'input'})
        self.assertNotIn('environ', self.TEXT)

    def test_no_host_values(self):
        """The pattern is put together from parts, so that it does not find itself."""
        pattern = '|'.join((r'\b\d{1,3}(\.\d{1,3}){3}\b', '/' + r'(home|Users)/\w', r'\.ts' + r'\.net', r'\bhw' + ':',
                            ':' + '//', r'\b[0-9a-f]{2}(:[0-9a-f]{2}){5}\b'))
        for path in (MODULE, Path(__file__)):
            self.assertIsNone(re.search(pattern, path.read_text(encoding='utf-8'), re.IGNORECASE), path.name)

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen(self):
        found = [value for value in vars(ln).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertEqual(len(found), 5)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)


_add_ceiling_tests()
_add_validation_tests()
_add_preset_tests()
_add_option_tests()


if __name__ == '__main__':
    unittest.main()
