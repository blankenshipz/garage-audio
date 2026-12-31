"""Night mode engine: window, compression, trim, refusals, CamillaDSP output and command line. Synthetic, stdlib only."""
import ast
import contextlib
import copy
import io
import itertools
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

from garage_audio import dynamic_range_night_mode_engine as night
from garage_audio.dsp_linter import lint_dsp_config
from garage_audio.dynamic_range_compressor_engine import parse_yaml

ROOT = Path(__file__).resolve().parents[1]
MODULE = 'garage_audio.dynamic_range_night_mode_engine'
DOC = ROOT / 'docs/dynamic-range-night-mode-engine.md'
CINEMA, ROCK, SPORTS, POP = SAFE = (
    'late_night_cinema_20lu_tamed', 'gentle_workshop_live_rock_12lu', 'dialog_focus_sports_commentary',
    'daytime_streaming_pop_bypass')
UNSAFE = ('unsafe_positive_makeup_gain', 'unsafe_ceiling_below_floor')
ACTIVE_MODES = ('gentle_workshop', 'dialog_focus', 'late_night_cinema')
# Programs and rooms for the rules that must hold everywhere.
GRID = [dict(zip(('compression_mode', 'program_lufs', 'program_lra_lu', 'ambient_floor_dba', 'neighbor_ceiling_dba',
                  'nominal_listening_dba'), values))
        for values in itertools.product(night.MODES, (-31.0, -18.0, -8.0), (0.0, 4.0, 12.3, 22.0), (42.0, 58.0),
                                        (68.0, 80.0), (55.0, 75.3))]


def run(*args):
    """(status, stdout, stderr) of a command in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = night.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def results(preset=None, **values):
    return night.analyze(preset, **values)['results']


class Case(unittest.TestCase):
    def refused(self, text, code=None, **values):
        """The request is refused by the API, and with exit status 2 by the command."""
        with self.assertRaisesRegex(night.NightModeError, text) as caught:
            night.analyze(**values)
        if code:
            self.assertEqual(caught.exception.code, code)
        args = []
        for name, value in values.items():
            option = '--' + name.replace('_', '-')
            args.append(option if value is True else f'{option}={value}')
        status, out, err = run(*args, '--json')
        self.assertEqual((status, err), (2, ''))
        report = json.loads(out)
        self.assertEqual((report['ok'], report['refused']), (False, True))
        self.assertEqual(report['error'], {'code': caught.exception.code, 'message': caught.exception.message})
        self.assertNotIn('camilladsp_yaml', report)


class WindowTests(Case):
    def test_known_windows(self):
        for ceiling, floor, wanted in ((72, 42, 20), (68, 58, 0), (80, 50, 20), (74.5, 50, 14.5)):
            with self.subTest(ceiling=ceiling, floor=floor):
                self.assertAlmostEqual(night.usable_window_db(ceiling, floor), wanted)

    def test_window_is_never_negative(self):
        self.assertEqual(night.usable_window_db(60, 58), 0.0)
        self.assertEqual(results(ambient_floor_dba=65)['usable_window_db'], 0.0)

    def test_window_is_reported(self):
        self.assertEqual([results(name)['usable_window_db'] for name in SAFE], [20, 20, 14, 27])

    def test_narrow_flag_is_strictly_below_15(self):
        for ceiling, wanted in ((67, False), (66.9, True), (80, False)):
            with self.subTest(ceiling=ceiling):
                flags = night.analyze(ambient_floor_dba=42, neighbor_ceiling_dba=ceiling)['flags']
                self.assertEqual(night.NARROW_DYNAMIC_WINDOW_WARN in flags, wanted)

    def test_narrow_flag_applies_to_bypass_too(self):
        self.assertIn(night.NARROW_DYNAMIC_WINDOW_WARN, night.analyze(POP, neighbor_ceiling_dba=70)['flags'])

    def test_window_refuses_what_is_not_a_number(self):
        for bad in (math.nan, math.inf, True, '70', None):
            with self.subTest(bad=bad), self.assertRaises(night.NightModeError):
                night.usable_window_db(bad, 42)


class PeakTests(Case):
    def test_uncompressed_peak(self):
        self.assertAlmostEqual(results(CINEMA)['uncompressed_peak_spl_dba'], 62 + (-1 + 24))

    def test_excess_over_the_ceiling(self):
        self.assertAlmostEqual(results(CINEMA)['neighbor_ceiling_excess_db'], 85 - 72)

    def test_excess_can_be_negative(self):
        self.assertAlmostEqual(results(POP)['neighbor_ceiling_excess_db'], -2)

    def test_compressed_peak_is_peak_plus_reduction(self):
        for values in GRID:
            with self.subTest(values):
                found = results(**values)
                self.assertAlmostEqual(found['compressed_peak_spl_dba'],
                                       found['uncompressed_peak_spl_dba'] + found['max_gr_db'], 5)

    def test_static_peak_has_no_compression(self):
        self.assertAlmostEqual(results(ROCK)['static_peak_spl_dba'], 72 + (-1 - 2.5 + 18))

    def test_static_peak_is_held_by_the_limiter(self):
        self.assertAlmostEqual(results(CINEMA, limiter_db=-6)['static_peak_spl_dba'], 62 + (-6 + 24))

    def test_static_peak_above_the_ceiling_is_a_warning(self):
        self.assertTrue(any('Without the compressor' in text for text in night.analyze(CINEMA)['warnings']))
        self.assertEqual(night.analyze(POP)['warnings'], [])


class CompressionTests(Case):
    def test_gain_reduction_curve(self):
        for level, threshold, ratio, wanted in ((-1, -28, 4.5, -21), (-1, -18, 2, -8.5), (-30, -28, 4.5, 0),
                                                (-28, -28, 4.5, 0), (0, -20, 1, 0), (0, -20, 20, -19)):
            with self.subTest(level=level, threshold=threshold, ratio=ratio):
                self.assertAlmostEqual(night.gain_reduction_db(level, threshold, ratio), wanted)

    def test_gain_reduction_is_never_above_0(self):
        for level, threshold, ratio in itertools.product((-60, -20, -6, 0, 5), (-30, -15, -6), (1, 1.5, 4.5, 20)):
            with self.subTest(level=level, threshold=threshold, ratio=ratio):
                self.assertLessEqual(night.gain_reduction_db(level, threshold, ratio), 0.0)

    def test_max_reduction_is_never_above_0(self):
        for values in GRID:
            with self.subTest(values):
                self.assertLessEqual(results(**values)['max_gr_db'], 0.0)

    def test_base_ratios(self):
        self.assertEqual({name: mode['ratio'] for name, mode in night.MODES.items()},
                         {'bypass': 1.0, 'gentle_workshop': 2.0, 'dialog_focus': 3.5, 'late_night_cinema': 4.5})

    def test_presets_keep_their_base_ratio(self):
        for name, ratio in zip(SAFE, (4.5, 2.0, 3.5, 1.0)):
            with self.subTest(name):
                found = night.analyze(name)['compressor']
                self.assertEqual((found['ratio'], found['ratio_source']), (ratio, 'mode'))

    def test_threshold_follows_the_program(self):
        for mode, wanted in (('gentle_workshop', -20), ('dialog_focus', -18), ('late_night_cinema', -24)):
            with self.subTest(mode):
                found = night.analyze(compression_mode=mode, program_lufs=-20)['compressor']
                self.assertEqual(found['threshold_dbfs'], wanted)

    def test_threshold_is_held_within_its_range(self):
        for lufs, wanted in ((-60, -30), (-40, -30), (-1, -6)):
            with self.subTest(lufs=lufs):
                found = night.analyze(program_lufs=lufs)['compressor']
                self.assertEqual(found['threshold_dbfs'], wanted)

    def test_times_suit_the_mode(self):
        times = {name: (mode['attack_ms'], mode['release_ms']) for name, mode in night.MODES.items()}
        self.assertEqual(max(times, key=lambda name: times[name][0]), 'dialog_focus')
        self.assertEqual(max(times, key=lambda name: times[name][1]), 'late_night_cinema')

    def test_overrides_are_used(self):
        stated = {'threshold_dbfs': -20.0, 'ratio': 8.0, 'attack_ms': 5.0, 'release_ms': 900.0}
        found = night.analyze(CINEMA, **stated)['compressor']
        self.assertEqual({name: found[name] for name in stated}, stated)
        self.assertEqual(found['ratio_source'], 'stated')

    def test_bypass_changes_nothing(self):
        for lra in (0.0, 5.0, 12.3, 21.7):
            with self.subTest(lra=lra):
                report = night.analyze(POP, program_lra_lu=lra)
                self.assertEqual(report['results']['compressed_lra_lu'], lra)
                self.assertEqual(report['results']['max_gr_db'], 0.0)
                self.assertEqual(report['compressor']['ratio'], 1.0)

    def test_bypass_is_not_raised_for_a_narrow_window(self):
        found = night.analyze(POP, program_lra_lu=20, neighbor_ceiling_dba=60)
        self.assertEqual(found['compressor']['ratio'], 1.0)
        self.assertIs(found['results']['lra_fits_window'], False)

    def test_bypass_refuses_another_ratio(self):
        self.refused('ratio: must be 1 with', compression_mode='bypass', ratio=2.0)
        self.assertEqual(night.analyze(POP, ratio=1)['compressor']['ratio'], 1.0)

    def test_soft_clip_is_off(self):
        for name in SAFE:
            self.assertIs(night.analyze(name)['compressor']['soft_clip'], False)

    def test_idle_compressor_is_a_warning(self):
        report = night.analyze(program_lufs=-30, program_true_peak_dbfs=-20, threshold_dbfs=-10)
        self.assertEqual(report['results']['max_gr_db'], 0.0)
        self.assertIn('The program never reaches the threshold.', report['warnings'])


class LoudnessRangeTests(Case):
    def test_known_ranges(self):
        # Cinema: from -34 to -14, so 6 LU are below the threshold of -28 and 14 above it.
        for name, wanted in ((CINEMA, 6 + 14 / 4.5), (ROCK, 6 + 6 / 2), (SPORTS, 7 + 3 / 3.5), (POP, 5)):
            with self.subTest(name):
                self.assertAlmostEqual(results(name)['compressed_lra_lu'], wanted, 5)

    def test_never_wider_than_the_program(self):
        for values in GRID:
            with self.subTest(values):
                self.assertLessEqual(results(**values)['compressed_lra_lu'], values['program_lra_lu'])

    def test_agrees_with_the_gain_curve(self):
        for lufs, lra, ratio in itertools.product((-31, -20, -10), (0, 5, 14, 30), (1, 2, 4.5, 6)):
            with self.subTest(lufs=lufs, lra=lra, ratio=ratio):
                quiet, loud = night.loudness_ends_dbfs(lufs, lra, -1)
                ends = [level + night.gain_reduction_db(level, -22, ratio) for level in (quiet, loud)]
                self.assertAlmostEqual(night.compressed_lra_lu(quiet, lra, -22, ratio), ends[1] - ends[0])

    def test_more_ratio_is_a_narrower_range(self):
        found = [results(CINEMA, ratio=ratio)['compressed_lra_lu'] for ratio in (1, 2, 4, 8, 20)]
        self.assertEqual(found, sorted(set(found), reverse=True))

    def test_loud_end_is_never_above_the_true_peak(self):
        self.assertEqual(night.loudness_ends_dbfs(-10, 22, -1), (-23, -1))
        self.assertEqual(night.loudness_ends_dbfs(-24, 20, -1), (-34, -14))

    def test_all_of_the_range_above_the_threshold(self):
        self.assertAlmostEqual(results(program_lufs=-12, program_lra_lu=6, threshold_dbfs=-30, ratio=3)
                               ['compressed_lra_lu'], 2)

    def test_reduction_is_the_difference(self):
        found = results(CINEMA)
        self.assertAlmostEqual(found['lra_reduction_lu'], 20 - found['compressed_lra_lu'], 5)


class RatioFitTests(Case):
    def test_raised_to_fit(self):
        # A window of 9 dB leaves 3 dB for the 14 LU above the threshold: 14 / 3, rounded up.
        report = night.analyze(CINEMA, ambient_floor_dba=53)
        self.assertEqual(report['compressor']['ratio'], 4.67)
        self.assertEqual(report['compressor']['ratio_source'], 'raised_to_fit_window')
        self.assertLessEqual(report['results']['compressed_lra_lu'], 9)
        self.assertIs(report['results']['lra_fits_window'], True)

    def test_at_most_6(self):
        report = night.analyze(CINEMA, ambient_floor_dba=60)
        self.assertEqual(report['compressor']['ratio'], 6.0)
        self.assertIs(report['results']['lra_fits_window'], False)
        self.assertTrue(any('wider than the usable window' in text for text in report['warnings']))

    def test_fits_or_is_at_the_maximum(self):
        for values in GRID:
            if values['compression_mode'] == 'bypass':
                continue
            with self.subTest(values):
                report = night.analyze(**values)
                ratio = report['compressor']['ratio']
                self.assertTrue(report['compressor']['base_ratio'] <= ratio <= 6)
                if not report['results']['lra_fits_window']:
                    quiet = report['results']['quiet_end_dbfs']
                    self.assertTrue(ratio == 6 or quiet + values['program_lra_lu']
                                    <= report['compressor']['threshold_dbfs'] + 1e-6)

    def test_no_ratio_helps_below_the_threshold(self):
        self.assertEqual(night.fitted_ratio(2.0, -30, 5, -20, 3), 2.0)

    def test_stated_ratio_is_not_raised(self):
        self.assertEqual(night.analyze(CINEMA, ambient_floor_dba=60, ratio=2)['compressor']['ratio'], 2.0)


class MakeupGainTests(Case):
    def test_always_exactly_0(self):
        for values in GRID:
            with self.subTest(values):
                found = night.analyze(**values)['compressor']['makeup_gain_db']
                self.assertEqual((found, math.copysign(1, found)), (0.0, 1.0))

    def test_positive_gain_is_refused(self):
        for gain in (1e-9, 0.1, 6.0, 40.0):
            with self.subTest(gain=gain):
                self.refused('makeup_gain_db', 'unsafe_makeup_gain', makeup_gain_db=gain)

    def test_negative_gain_is_refused(self):
        self.refused('makeup_gain_db', 'unsafe_makeup_gain', makeup_gain_db=-3.0)

    def test_permission_for_positive_gain_is_refused(self):
        self.refused('never allowed', 'unsafe_makeup_gain', allow_positive_makeup_gain=True)

    def test_permission_must_be_a_bool(self):
        for bad in (1, 0, 'false'):
            with self.subTest(bad=bad), self.assertRaisesRegex(night.NightModeError, 'must be false'):
                night.analyze(allow_positive_makeup_gain=bad)

    def test_explicit_0_is_accepted(self):
        self.assertEqual(night.analyze(CINEMA, makeup_gain_db=0, allow_positive_makeup_gain=False), night.analyze(CINEMA))


class TrimTests(Case):
    def test_known_trim(self):
        found = results(ROCK)
        self.assertAlmostEqual(found['recommended_trim_db'], -2.5)
        self.assertAlmostEqual(found['final_peak_spl_dba'], 78)

    def test_no_trim_at_or_below_the_ceiling(self):
        self.assertEqual(night.ceiling_trim_db(78, 78), 0.0)
        self.assertEqual(night.ceiling_trim_db(60, 78), 0.0)

    def test_trim_is_rounded_away_from_0(self):
        self.assertEqual(night.ceiling_trim_db(80.001, 78), -2.01)
        self.assertEqual(night.ceiling_trim_db(80.01, 78), -2.01)

    def test_final_peak_is_within_the_ceiling(self):
        applied = 0
        for values in GRID:
            with self.subTest(values):
                found = results(**values)
                applied += found['recommended_trim_db'] < 0
                self.assertLessEqual(found['recommended_trim_db'], 0.0)
                self.assertLessEqual(found['final_peak_spl_dba'], values['neighbor_ceiling_dba'] + 1e-6)
                self.assertIs(found['ceiling_met'], True)
                if found['recommended_trim_db'] < 0:       # and no more is cut than needed
                    self.assertGreater(found['final_peak_spl_dba'], values['neighbor_ceiling_dba'] - 0.0101)
        self.assertGreater(applied, 20)

    def test_trim_works_for_bypass(self):
        report = night.analyze(POP, neighbor_ceiling_dba=75)
        self.assertAlmostEqual(report['results']['recommended_trim_db'], -8)
        self.assertIn(night.NEIGHBOR_CEILING_TRIM_APPLIED, report['flags'])

    def test_trim_limit(self):
        report = night.analyze(POP, nominal_listening_dba=110, ambient_floor_dba=20, neighbor_ceiling_dba=30)
        self.assertEqual(report['results']['recommended_trim_db'], -40.0)
        self.assertIs(report['results']['ceiling_met'], False)
        self.assertTrue(any('Turn down the amplifier' in text for text in report['warnings']))
        self.assertIn('ceiling NOT MET', night.format_report(report))

    def test_trim_counts_for_the_quiet_passages(self):
        found = results(ROCK)
        self.assertAlmostEqual(found['quiet_passage_spl_dba'], 72 - 6 - 2.5)
        self.assertAlmostEqual(found['quiet_margin_db'], 15.5)

    def test_quiet_margin_warning(self):
        report = night.analyze(CINEMA, ambient_floor_dba=43)
        self.assertTrue(any('do not add makeup gain' in text for text in report['warnings']))
        self.assertFalse(any('makeup' in text for text in night.analyze(CINEMA)['warnings']))


class FlagTests(Case):
    def test_presets(self):
        active, wide, trim, narrow, zero = (
            night.NIGHT_MODE_COMPRESSION_ACTIVE, night.WIDE_CINEMA_LRA_TAMED, night.NEIGHBOR_CEILING_TRIM_APPLIED,
            night.NARROW_DYNAMIC_WINDOW_WARN, night.ZERO_MAKEUP_CUT_ONLY_VERIFIED)
        for name, wanted in zip(SAFE, ([active, wide, zero], [active, wide, trim, zero], [active, narrow, zero],
                                       [night.COMPRESSION_BYPASSED, zero])):
            with self.subTest(name):
                self.assertEqual(night.analyze(name)['flags'], wanted)

    def test_wide_range_starts_at_12(self):
        for lra, wanted in ((11.9, False), (12, True), (22, True)):
            with self.subTest(lra=lra):
                self.assertEqual(night.WIDE_CINEMA_LRA_TAMED in night.analyze(program_lra_lu=lra)['flags'], wanted)

    def test_wide_range_is_not_tamed_by_bypass(self):
        self.assertNotIn(night.WIDE_CINEMA_LRA_TAMED, night.analyze(POP, program_lra_lu=20)['flags'])

    def test_rules_everywhere(self):
        for values in GRID:
            with self.subTest(values):
                report = night.analyze(**values)
                flags = report['flags']
                self.assertIn(night.ZERO_MAKEUP_CUT_ONLY_VERIFIED, flags)
                self.assertNotEqual(night.NIGHT_MODE_COMPRESSION_ACTIVE in flags, night.COMPRESSION_BYPASSED in flags)
                self.assertEqual(night.COMPRESSION_BYPASSED in flags, values['compression_mode'] == 'bypass')
                self.assertEqual(night.NEIGHBOR_CEILING_TRIM_APPLIED in flags,
                                 report['results']['recommended_trim_db'] < 0)

    def test_ratio_of_1_is_a_bypass(self):
        self.assertIn(night.COMPRESSION_BYPASSED, night.analyze(CINEMA, ratio=1)['flags'])


class RefusalTests(Case):
    """Each case is checked with the API and with the command, which must give exit status 2."""

    def outside(self, name, *values):
        for value in values:
            with self.subTest(value=value):
                self.refused(name, 'out_of_range', **{name: value})

    def test_ratio(self):
        self.outside('ratio', 0.99, 0.0, -2.0, 20.01)

    def test_attack(self):
        self.outside('attack_ms', 0.0, -1.0, 1000.1)

    def test_release(self):
        self.outside('release_ms', 0.0, -1.0, 5000.1)

    def test_threshold(self):
        self.outside('threshold_dbfs', -30.1, -5.9, 0.0)

    def test_ambient_floor(self):
        self.outside('ambient_floor_dba', 9.9, 100.1)

    def test_neighbor_ceiling(self):
        self.outside('neighbor_ceiling_dba', 115.1)

    def test_ceiling_must_be_above_the_floor(self):
        for ceiling in (42.0, 41.9, 30.0):
            with self.subTest(ceiling=ceiling):
                self.refused('above ambient_floor_dba', 'ceiling_below_floor', neighbor_ceiling_dba=ceiling)

    def test_loudness_range(self):
        self.outside('program_lra_lu', -0.1, 40.1)

    def test_loudness(self):
        self.outside('program_lufs', 0.1, -60.1)

    def test_true_peak(self):
        self.outside('program_true_peak_dbfs', 0.1, 3.0)

    def test_true_peak_below_the_loudness(self):
        self.refused('must not be below program_lufs', program_lufs=-10.0, program_true_peak_dbfs=-12.0)

    def test_limiter(self):
        self.outside('limiter_db', 0.0, -0.09, -12.1)

    def test_nominal_level(self):
        self.outside('nominal_listening_dba', 29.9, 115.1)

    def test_mode(self):
        for mode in ('', 'loud', 'BYPASS'):
            with self.subTest(mode=mode):
                self.refused('must be one of bypass', 'unknown_compression_mode', compression_mode=mode)
        for mode in (1, ['bypass'], True):
            with self.subTest(mode=mode), self.assertRaises(night.NightModeError):
                night.analyze(compression_mode=mode)

    def test_sample_rate(self):
        self.refused('sample_rate', sample_rate=22050)
        for bad in (48000.0, True, '48000'):
            with self.subTest(bad=bad), self.assertRaises(night.NightModeError):
                night.analyze(sample_rate=bad)

    def test_not_finite(self):
        for name, bad in itertools.product((*night.LIMITS, 'makeup_gain_db'), (math.nan, math.inf, -math.inf)):
            with self.subTest(name=name, bad=bad):
                self.refused(f'{name}: must be a finite number', 'invalid_argument', **{name: bad})

    def test_bools_and_other_types_are_no_numbers(self):
        for name, bad in itertools.product((*night.LIMITS, 'makeup_gain_db'), (True, False, '1', [1], 10 ** 400)):
            with self.subTest(name=name, bad=str(bad)[:8]):
                with self.assertRaisesRegex(night.NightModeError, f'{name}: must be a finite number'):
                    night.analyze(**{name: bad})

    def test_limits_themselves_are_accepted(self):
        for name, (low, high, _) in night.LIMITS.items():
            for value in (low, high):
                if name in night.ABOVE_ZERO and value == low:
                    value = 0.001
                values = {'ambient_floor_dba': 10, 'neighbor_ceiling_dba': 115, 'program_lufs': -60,
                          'program_true_peak_dbfs': 0, name: value}
                if name == 'neighbor_ceiling_dba' and value == low:
                    continue                        # it cannot be above any floor
                with self.subTest(name=name, value=value):
                    self.assertIs(night.analyze(**values)['ok'], True)

    def test_unknown_field_and_preset(self):
        with self.assertRaises(night.NightModeError) as caught:
            night.analyze(boost_db=3)
        self.assertEqual(caught.exception.code, 'unknown_field')
        with self.assertRaises(night.NightModeError) as caught:
            night.analyze('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')


class ConfigTests(Case):
    def test_presets_pass_the_linter(self):
        for name in SAFE:
            with self.subTest(name):
                report = lint_dsp_config(parse_yaml(night.analyze(name)['camilladsp_yaml']), max_gain_db=0.0)
                self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_all_requests_pass_the_linter(self):
        for values in GRID:
            with self.subTest(values):
                self.assertEqual(night.analyze(**values)['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_every_sample_rate(self):
        for rate in night.SAMPLE_RATES:
            config = parse_yaml(night.analyze(sample_rate=rate)['camilladsp_yaml'])
            self.assertEqual(config['devices']['samplerate'], rate)

    def test_no_processor_and_no_boost(self):
        for name in SAFE:
            with self.subTest(name):
                config = parse_yaml(night.analyze(name)['camilladsp_yaml'])
                self.assertEqual(set(config), {'devices', 'filters', 'pipeline'})
                self.assertEqual(config['devices']['volume_limit'], 0.0)
                gains = [item['parameters']['gain'] for item in config['filters'].values() if item['type'] == 'Gain']
                self.assertEqual(gains[0], 0.0)
                self.assertLessEqual(max(gains), 0.0)

    def test_limiter_is_last_on_every_output(self):
        config = parse_yaml(night.analyze(ROCK, limiter_db=-3)['camilladsp_yaml'])
        self.assertEqual([step['channels'] for step in config['pipeline']], [[0], [1]])
        for step in config['pipeline']:
            self.assertEqual(step['names'], ['compressor_worst_case', 'neighbor_ceiling_trim', 'output_limiter'])
        self.assertEqual(config['filters']['output_limiter'],
                         {'type': 'Limiter', 'parameters': {'clip_limit': -3.0, 'soft_clip': False}})

    def test_trim_is_in_the_filters_only_if_needed(self):
        self.assertIn('gain: -2.5\n', night.analyze(ROCK)['camilladsp_yaml'])
        self.assertNotIn('neighbor_ceiling_trim', night.analyze(CINEMA)['camilladsp_yaml'])

    def test_comments_say_that_it_does_not_compress(self):
        for name in SAFE:
            self.assertIn('# THIS CONFIGURATION DOES NOT COMPRESS', night.analyze(name)['camilladsp_yaml'])

    def test_compressor_settings_in_the_comments(self):
        text = night.analyze(CINEMA)['camilladsp_yaml']
        lines = [line[2:] for line in text.splitlines() if line.startswith('# ')]
        block = parse_yaml('\n'.join(lines[lines.index('processors:'):]))
        self.assertEqual(block['processors']['night_compressor'], {'type': 'Compressor', 'parameters': {
            'channels': 2, 'attack': 0.01, 'release': 0.6, 'threshold': -28.0, 'factor': 4.5, 'makeup_gain': 0.0}})
        self.assertNotIn('processors', night.analyze(POP)['camilladsp_yaml'])

    def test_unsafe_configurations_are_not_accepted(self):
        good = night.build_config(48000, -2.0, -1.0)
        night.assert_safe_config(good)

        def changed(change):
            config = copy.deepcopy(good)
            change(config)
            return config

        for change in (
                lambda c: c['filters']['compressor_worst_case']['parameters'].update(gain=0.1),
                lambda c: c['filters']['compressor_worst_case']['parameters'].update(scale='linear'),
                lambda c: c['filters']['output_limiter']['parameters'].update(clip_limit=0.0),
                lambda c: c['filters']['output_limiter']['parameters'].update(soft_clip=True),
                lambda c: c['pipeline'][1]['names'].pop(), lambda c: c['pipeline'].pop(),
                lambda c: c['devices'].update(volume_limit=6.0), lambda c: c.pop('filters'),
                lambda c: c.update(processors={'x': {'type': 'Compressor', 'parameters': {}}})):
            with self.assertRaises(night.NightModeError) as caught:
                night.assert_safe_config(changed(change))
            self.assertEqual(caught.exception.code, 'unsafe_config')


class PresetTests(Case):
    def test_names(self):
        self.assertEqual(tuple(night.PRESETS), SAFE + UNSAFE)

    def test_unsafe_presets_are_refused(self):
        for name, code in zip(UNSAFE, ('unsafe_makeup_gain', 'ceiling_below_floor')):
            with self.subTest(name):
                self.refused('', code, preset=name)

    def test_values_replace_those_of_a_preset(self):
        self.assertEqual(night.analyze(CINEMA, program_lra_lu=14)['inputs']['program_lra_lu'], 14.0)
        self.assertEqual(night.analyze(CINEMA)['inputs']['program_lra_lu'], 20.0)

    def test_none_is_not_stated(self):
        self.assertEqual(night.analyze(CINEMA, ratio=None), night.analyze(CINEMA))

    def test_same_input_gives_the_same_report(self):
        for name in SAFE:
            self.assertEqual(night.analyze(name), night.analyze(name))


class CommandLineTests(Case):
    def test_safe_presets_give_0(self):
        for name in SAFE:
            with self.subTest(name):
                status, out, err = run('--preset', name)
                self.assertEqual((status, err), (0, ''))
                self.assertIn('pass, 0 violations, 0 warnings', out)

    def test_unsafe_presets_give_2(self):
        for name in UNSAFE:
            with self.subTest(name):
                status, out, err = run('--preset', name)
                self.assertEqual((status, out), (2, ''))
                self.assertTrue(err.startswith('REFUSED: '))

    def test_default_is_a_movie_at_night(self):
        status, out, _ = run('--json')
        self.assertEqual((status, json.loads(out)), (0, night.analyze()))
        self.assertEqual(json.loads(out)['inputs']['compression_mode'], 'late_night_cinema')

    def test_json(self):
        for name in SAFE:
            with self.subTest(name):
                status, out, _ = run('--preset', name, '--json')
                self.assertEqual((status, json.loads(out)), (0, night.analyze(name)))

    def test_emit_yaml(self):
        for name in SAFE:
            with self.subTest(name):
                status, out, _ = run('--preset', name, '--emit-yaml')
                self.assertEqual((status, out), (0, night.analyze(name)['camilladsp_yaml']))

    def test_emit_yaml_prints_nothing_if_refused(self):
        status, out, err = run('--preset', UNSAFE[0], '--emit-yaml')
        self.assertEqual((status, out), (2, ''))
        self.assertIn('REFUSED', err)

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual((status, tuple(line.split()[0] for line in out.splitlines())), (0, SAFE + UNSAFE))

    def test_list_presets_json(self):
        found = json.loads(run('--list-presets', '--json')[1])['presets']
        self.assertEqual(tuple(item['name'] for item in found if item['refused']), UNSAFE)

    def test_every_field_has_an_option(self):
        text = run('--help')[1]
        for name in night.FIELDS:
            self.assertIn('--' + name.replace('_', '-'), text)

    def test_options_reach_the_engine(self):
        status, out, _ = run('--preset', ROCK, '--ratio', '3', '--limiter-db', '-2', '--sample-rate', '96000', '--json')
        self.assertEqual((status, json.loads(out)),
                         (0, night.analyze(ROCK, ratio=3, limiter_db=-2, sample_rate=96000)))

    def test_usage_errors(self):
        for args in (('--boost',), ('--ratio', 'x'), ('--json', '--emit-yaml'), ('--preset', CINEMA, '--list-presets'),
                     ('--preset', 'nope'), ('extra',)):
            with self.subTest(args=args):
                self.assertEqual(run(*args)[0], 2)

    def test_exit_status_of_the_process(self):
        for name, wanted in ((CINEMA, 0), (UNSAFE[0], 2), (UNSAFE[1], 2)):
            with self.subTest(name):
                done = subprocess.run([sys.executable, '-B', '-m', MODULE, '--preset', name, '--json'], cwd=ROOT,
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual((done.returncode, json.loads(done.stdout)['ok']), (wanted, wanted == 0))


class RepositoryTests(Case):
    def test_registered_once(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8'))
        tests = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertEqual(tests.count(Path(__file__).name), 1)

    def test_commands_in_the_guide_give_the_shown_output(self):
        text = DOC.read_text(encoding='utf-8')
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```(?:text|json|yaml)\n(.*?)\n```', text, re.S)
        self.assertGreaterEqual(len(found), 5)
        self.assertEqual(len(found), text.count('<!-- exit '))
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))


if __name__ == '__main__':
    unittest.main()
