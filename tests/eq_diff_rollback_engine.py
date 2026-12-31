"""Tests of the EQ diff, safety audit, A/B trim and rollback manifest engine. Synthetic: no sound, no device, no network."""
import ast
import contextlib
import copy
import hashlib
import io
import json
import math
import os
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import eq_diff_rollback_engine as engine
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.multi_seat_eq_consensus_engine import parse_emitted_yaml
from garage_audio.target_curves import peaking_response_db

MODULE = 'garage_audio.eq_diff_rollback_engine'
DOC = ROOT / 'docs' / 'eq-diff-rollback-engine.md'
SAFE = ('modal_notch_refinement_safe', 'summer_highshelf_glare_tame_safe', 'ported_sub_subsonic_tightened_safe',
        'identical_noop_config_safe')
UNSAFE = ('unsafe_candidate_positive_boost', 'unsafe_candidate_drops_limiter',
          'unsafe_candidate_lowers_subsonic_below_floor')
FLAGS = ('--allow-safety-regression', '--allow-positive-ab-boost', '--bypass-limiter')
Q = 0.7071
NAN, INF = float('nan'), float('inf')
REPORTS = {}


def report_of(name):
    if name not in REPORTS:
        REPORTS[name] = engine.analyze(name)
    return copy.deepcopy(REPORTS[name])


def biquad(kind, freq, q=Q, gain=None):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, **({} if gain is None else {'gain': gain})}}


def gain(value, **more):
    return {'type': 'Gain', 'parameters': {'gain': value, **more}}


def limiter(value=-1.0):
    return {'type': 'Limiter', 'parameters': {'clip_limit': value}}


def config(*chains, mixers=None, capture=None, clip=-1.0):
    """A configuration with one chain of filters per output, each with its own limiter last."""
    chains = chains or ([biquad('Peaking', 112, 4, -3)],) * 2
    filters, pipeline = {}, [{'type': 'Mixer', 'name': name} for name in mixers or {}]
    for output, chain in enumerate(chains):
        names = []
        for place, item in enumerate([*chain, limiter(clip)]):
            names.append(f'out{output}_{place}')
            filters[names[-1]] = copy.deepcopy(item)
        pipeline.append({'type': 'Filter', 'channels': [output], 'names': names})
    device = {'type': 'Alsa', 'device': 'hw:PLACEHOLDER', 'format': 'S32_LE'}
    value = {'devices': {'samplerate': 48000, 'chunksize': 1024, 'volume_limit': 0.0,
                         'capture': {**device, 'channels': capture or len(chains)},
                         'playback': {**device, 'channels': len(chains)}},
             'filters': filters, 'pipeline': pipeline}
    return {**value, 'mixers': copy.deepcopy(mixers)} if mixers else value


def compare(baseline, candidate, **more):
    return engine.analyze({'baseline': baseline, 'candidate': candidate, **more})


def one_way(source_gain=0.0, **more):
    """A 2 to 2 mixer."""
    return {'route': {'channels': {'in': 2, 'out': 2}, 'mapping': [
        {'dest': index, 'sources': [{'channel': index, 'gain': source_gain, **more}]} for index in range(2)]}}


def cli(*args):
    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


def run_main(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class Case(unittest.TestCase):
    def refused(self, candidate, text='', baseline=None, code='unsafe_candidate', **more):
        with self.assertRaises(engine.EqDiffError) as caught:
            compare(baseline or config(), candidate, **more)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        self.assertIn(text, caught.exception.message)
        return caught.exception


class BiquadTests(unittest.TestCase):
    def level(self, kind, at, freq, q=Q, level=0.0, rate=48000):
        return engine.magnitude_db(kind, [at], freq, q, level, rate)[0]

    def test_peaking_has_its_gain_at_the_center(self):
        for freq, q, level in ((56, 6, -5), (112, 4, -4.5), (1000, 1, -12), (15000, 0.5, -3)):
            self.assertAlmostEqual(self.level('Peaking', freq, freq, q, level), level, places=9)

    def test_peaking_is_flat_at_both_ends(self):
        self.assertAlmostEqual(self.level('Peaking', 0, 100, 4, -6), 0, places=9)
        self.assertAlmostEqual(self.level('Peaking', 24000, 100, 4, -6), 0, places=9)

    def test_peaking_agrees_with_target_curves(self):
        grid = engine.log_grid()
        for freq, q, level in ((56, 6, -5), (900, 1.4, -8.5), (9000, 0.7, -2)):
            for one, two in zip(engine.magnitude_db('Peaking', grid, freq, q, level),
                                peaking_response_db(grid, freq, level, q)):
                self.assertAlmostEqual(one, two, places=9)

    def test_lowshelf_ends_and_middle(self):
        self.assertAlmostEqual(self.level('Lowshelf', 0, 100, Q, -4), -4, places=9)
        self.assertAlmostEqual(self.level('Lowshelf', 100, 100, Q, -4), -2, places=9)
        self.assertAlmostEqual(self.level('Lowshelf', 24000, 100, Q, -4), 0, places=9)

    def test_highshelf_ends_and_middle(self):
        self.assertAlmostEqual(self.level('Highshelf', 0, 4000, Q, -3), 0, places=9)
        self.assertAlmostEqual(self.level('Highshelf', 4000, 4000, Q, -3), -1.5, places=9)
        self.assertAlmostEqual(self.level('Highshelf', 24000, 4000, Q, -3), -3, places=9)

    def test_passes_have_their_q_at_the_corner(self):
        for kind in ('Highpass', 'Lowpass'):
            for q in (0.5, Q, 1.3):
                self.assertAlmostEqual(self.level(kind, 80, 80, q), 20 * math.log10(q), places=9)

    def test_highpass_falls_12_db_per_octave(self):
        self.assertAlmostEqual(self.level('Highpass', 2, 80) - self.level('Highpass', 1, 80), 12.04, places=2)
        self.assertAlmostEqual(self.level('Highpass', 24000, 80), 0, places=9)

    def test_lowpass_falls_12_db_per_octave(self):
        self.assertAlmostEqual(self.level('Lowpass', 2000, 20) - self.level('Lowpass', 1000, 20), -12.04, delta=0.1)
        self.assertAlmostEqual(self.level('Lowpass', 0, 80), 0, places=9)

    def test_known_coefficients(self):
        # fc is a quarter of the rate, so cos = 0 and sin = 1; Q = 0.5 gives alpha = 1.
        self.assertEqual([round(item, 12) + 0.0 for item in engine.biquad_coefficients('Lowpass', 12000, 0.5)],
                         [0.5, 1.0, 0.5, 2.0, 0.0, 0.0])
        self.assertEqual([round(item, 12) + 0.0 for item in engine.biquad_coefficients('Highpass', 12000, 0.5)],
                         [0.5, -1.0, 0.5, 2.0, 0.0, 0.0])

    def test_response_is_complex_with_90_degrees_at_the_corner(self):
        value = engine.biquad_response('Highpass', [80.0], 80.0, Q)[0]
        self.assertIsInstance(value, complex)
        self.assertAlmostEqual(value.real, 0, places=9)
        self.assertAlmostEqual(value.imag, Q, places=9)

    def test_sample_rate_counts(self):
        self.assertAlmostEqual(self.level('Lowpass', 1000, 1000, Q, rate=96000), 20 * math.log10(Q), places=9)
        self.assertNotAlmostEqual(self.level('Lowpass', 15000, 10000, Q, rate=96000),
                                  self.level('Lowpass', 15000, 10000, Q), places=1)

    def test_unknown_kind(self):
        with self.assertRaises(engine.EqDiffError):
            engine.biquad_coefficients('Notch', 100, 1)

    def test_cut_only_filters_at_the_shelf_limit_never_rise(self):
        grid = engine.log_grid()
        for kind in ('Peaking', 'Lowshelf', 'Highshelf'):
            for level in (-0.5, -3, -12):
                self.assertLess(max(engine.magnitude_db(kind, grid, 300, Q, level)), 1e-9)

    def test_every_type_agrees_with_the_linter(self):
        chain = [biquad('Peaking', 112, 4, -3), biquad('Lowshelf', 90, 0.6, -2), biquad('Highshelf', 4000, Q, -3),
                 biquad('Highpass', 30), biquad('Lowpass', 15000), gain(-1.5)]
        grid = list(engine.log_grid(points=60))
        canonical = engine.canonical_config(config(chain, chain))
        wanted = analyze_chain_response(canonical, frequencies_hz=grid)['channels'][0]['magnitude_db']
        channel = engine._walk(canonical, grid)[0][0]
        for one, two in zip(engine._output_db(channel, len(grid)), wanted):
            self.assertAlmostEqual(one, two, delta=1e-3)


class GridAndDifferenceTests(unittest.TestCase):
    def test_grid(self):
        grid = engine.log_grid()
        self.assertEqual((len(grid), grid[0], grid[-1]), (481, 20.0, 20000.0))
        ratios = [high / low for low, high in zip(grid, grid[1:])]
        self.assertAlmostEqual(min(ratios), max(ratios), places=9)

    def test_bands_of_the_specification(self):
        self.assertEqual(engine.BANDS_HZ, {'sub_bass': (20, 80), 'midbass': (80, 250), 'midrange': (250, 2000),
                                           'treble': (2000, 20000)})
        self.assertEqual(engine.PERCEIVED_HZ, (250, 4000))

    def test_every_point_is_in_exactly_one_band(self):
        grid = engine.log_grid()
        for index in (0, 100, 250, 480):
            curve = [0.0] * len(grid)
            curve[index] = 1.0
            means = engine.compare_curves(grid, [0.0] * len(grid), curve)['band_mean_delta_db']
            self.assertEqual(sum(value > 0 for value in means.values()), 1, index)

    def test_flat_offset(self):
        grid = engine.log_grid()
        found = engine.compare_curves(grid, [1.0] * len(grid), [-1.0] * len(grid))
        self.assertEqual(set(found['band_mean_delta_db'].values()), {-2.0})
        self.assertEqual((found['rms_delta_db'], found['perceived_midrange_shift_db']), (2.0, -2.0))
        self.assertEqual((found['max_positive_delta_db'], found['max_positive_delta_hz']), (0.0, None))
        self.assertEqual(found['max_negative_delta_db'], -2.0)

    def test_extremes_and_their_places(self):
        grid = (20.0, 100.0, 1000.0, 20000.0)
        found = engine.compare_curves(grid, [0] * 4, [-3, 0, 2, 0])
        self.assertEqual((found['max_positive_delta_db'], found['max_positive_delta_hz']), (2, 1000.0))
        self.assertEqual((found['max_negative_delta_db'], found['max_negative_delta_hz']), (-3, 20.0))
        self.assertAlmostEqual(found['rms_delta_db'], math.sqrt(13 / 4))

    def test_a_difference_that_is_rounded_to_0_has_no_place(self):
        grid = (20.0, 100.0, 1000.0, 20000.0)
        found = engine.compare_curves(grid, [0] * 4, [4e-5, 0, 0, -4e-5])
        self.assertEqual((found['max_positive_delta_hz'], found['max_negative_delta_hz']), (None, None))
        found = engine.compare_curves(grid, [0] * 4, [6e-5, 0, 0, -6e-5])
        self.assertEqual((found['max_positive_delta_hz'], found['max_negative_delta_hz']), (20.0, 20000.0))

    def test_reports_never_give_a_place_to_0_db(self):
        for name in SAFE:
            report = report_of(name)
            for item in (report['manifest']['diff_summary'], *report['outputs']):
                for key in ('max_positive_delta', 'max_negative_delta'):
                    self.assertEqual(item[f'{key}_db'] == 0, item[f'{key}_hz'] is None, (name, key))

    def test_unusable_curves(self):
        grid = (20.0, 100.0, 1000.0, 20000.0)
        for args in ((grid, [0] * 3, [0] * 4), ((20.0, 100.0), [0, 0], [0, 0]), ((), (), ()), (grid, [0] * 4, [0, 0, 0, NAN])):
            with self.assertRaises(engine.EqDiffError):
                engine.compare_curves(*args)

    def test_gain_step_gives_a_flat_difference(self):
        summary = compare(config([gain(-2)], [gain(-2)]), config([gain(-5)], [gain(-5)]))['manifest']['diff_summary']
        self.assertEqual(set(summary['band_mean_delta_db'].values()), {-3.0})
        self.assertEqual(summary['rms_delta_db'], 3.0)

    def test_added_filter_gives_its_own_response(self):
        report = compare(config([], []), config(*[[biquad('Peaking', 1000, 2, -6)]] * 2))
        curve = engine.magnitude_db('Peaking', engine.log_grid(), 1000, 2, -6)
        summary = report['manifest']['diff_summary']
        self.assertAlmostEqual(summary['max_negative_delta_db'], min(curve), places=4)
        self.assertAlmostEqual(summary['rms_delta_db'], math.sqrt(sum(item ** 2 for item in curve) / len(curve)), places=4)

    def test_each_output_is_reported(self):
        report = compare(config([], []), config([gain(-6)], []))
        self.assertEqual([item['rms_delta_db'] for item in report['outputs']], [6.0, 0.0])
        both = 10 * math.log10((1 + 10 ** -0.6) / 2)
        self.assertAlmostEqual(report['manifest']['diff_summary']['perceived_midrange_shift_db'], both, places=4)

    def test_two_sources_of_one_mixer_add_as_a_power_sum(self):
        found = engine.canonical_config(engine.preset_request(SAFE[2])['baseline'])
        channel = engine._walk(found, [40.0])[0][2]
        self.assertEqual(sorted(channel.legs), [0, 1])
        one = abs(channel.legs[0][0])
        self.assertAlmostEqual(engine._output_db(channel, 1)[0], 20 * math.log10(one * math.sqrt(2)), places=9)


class TrimTests(Case):
    def test_louder_candidate_is_turned_down(self):
        self.assertEqual(engine.ab_trim(1.5), (-1.5, 'candidate'))

    def test_louder_baseline_is_turned_down(self):
        self.assertEqual(engine.ab_trim(-1.5), (-1.5, 'baseline'))

    def test_equal_levels(self):
        for shift in (0, 0.0, -0.0, 1e-9, -1e-9):
            trim, side = engine.ab_trim(shift)
            self.assertEqual((trim, side, math.copysign(1, trim)), (0.0, 'none', 1.0))

    def test_never_above_0(self):
        for step in range(-300, 301):
            self.assertLessEqual(engine.ab_trim(step / 13)[0], 0)

    def test_unusable_shift(self):
        for value in (NAN, INF, -INF, True, None, '1'):
            with self.assertRaises(engine.EqDiffError):
                engine.ab_trim(value)

    def test_trim_makes_the_levels_equal(self):
        quiet, loud = config([gain(-4)], [gain(-4)]), config([gain(-1)], [gain(-1)])
        for baseline, candidate, side in ((quiet, loud, 'candidate'), (loud, quiet, 'baseline')):
            manifest = compare(baseline, candidate)['manifest']
            self.assertEqual((manifest['ab_trim_db'], manifest['ab_trim_applied_to']), (-3.0, side))
            shift = manifest['diff_summary']['perceived_midrange_shift_db']
            self.assertAlmostEqual(shift + (manifest['ab_trim_db'] if side == 'candidate' else -manifest['ab_trim_db']), 0)

    def test_only_the_perceived_range_counts(self):
        manifest = compare(config([], []), config(*[[biquad('Peaking', 30, 8, -6)]] * 2))['manifest']
        self.assertGreater(manifest['ab_trim_db'], -0.01)


class HashTests(unittest.TestCase):
    def test_hash_is_that_of_the_emitted_text(self):
        for name in SAFE:
            report = report_of(name)
            for side in ('baseline', 'candidate'):
                self.assertEqual(report['manifest'][f'{side}_sha256'],
                                 hashlib.sha256(report[f'{side}_yaml'].encode()).hexdigest())

    def test_known_hash(self):
        self.assertEqual(engine.sha256_text('abc'), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')

    def test_repeated_runs_are_equal(self):
        for name in SAFE:
            self.assertEqual(engine.analyze(name), engine.analyze(name))

    def test_other_processes_and_hash_seeds_give_the_same_manifest(self):
        for seed in ('0', '1', '4711'):
            done = subprocess.run([sys.executable, '-m', MODULE, '--preset', SAFE[0], '--emit-rollback-manifest'], cwd=ROOT,
                                  capture_output=True, text=True, timeout=60, env={'PYTHONHASHSEED': seed})
            self.assertEqual((done.returncode, done.stdout), (0, engine.manifest_json(report_of(SAFE[0]))))

    def test_order_of_the_keys_and_the_number_type_do_not_matter(self):
        value = config()
        turned = {key: value[key] for key in reversed(value)}
        turned['filters'] = {key: value['filters'][key] for key in reversed(value['filters'])}
        for item in turned['filters'].values():
            item['parameters'] = {key: float(entry) if type(entry) is int else entry
                                  for key, entry in reversed(item['parameters'].items())}
        self.assertEqual(compare(value, turned)['status'], 'NO_CHANGE')

    def test_defaults_that_are_written_out_do_not_matter(self):
        value = config()
        for item in value['filters'].values():
            if item['type'] == 'Limiter':
                item['parameters']['soft_clip'] = False
        for step in value['pipeline']:
            step['bypassed'] = False
        self.assertEqual(compare(config(), value)['status'], 'NO_CHANGE')

    def test_any_change_changes_the_hash(self):
        for other in (config(*[[biquad('Peaking', 112, 4, -3.01)]] * 2), config(clip=-1.1),
                      config(*[[biquad('Peaking', 112, 4, -3), gain(0, inverted=True)]] * 2)):
            report = compare(config(), other)
            self.assertEqual(report['status'], 'CHANGED')
            self.assertNotEqual(report['manifest']['baseline_sha256'], report['manifest']['candidate_sha256'])

    def test_input_is_not_changed(self):
        one, two = config(), config([gain(-1)], [gain(-1)])
        copies = copy.deepcopy((one, two))
        compare(one, two)
        self.assertEqual((one, two), copies)


class ManifestTests(unittest.TestCase):
    def test_fields(self):
        manifest = report_of(SAFE[0])['manifest']
        self.assertEqual(set(manifest), {'baseline_sha256', 'candidate_sha256', 'diff_summary', 'ab_trim_db',
                                         'ab_trim_applied_to', 'rollback_safe'})
        self.assertIs(manifest['rollback_safe'], True)
        self.assertRegex(manifest['baseline_sha256'], '^[0-9a-f]{64}$')

    def test_text_is_canonical(self):
        for name in SAFE:
            text = engine.manifest_json(report_of(name))
            self.assertEqual(text, json.dumps(json.loads(text), sort_keys=True, separators=(',', ':')) + '\n')
            self.assertNotIn('-0.0,', text)
            self.assertEqual(json.loads(text), report_of(name)['manifest'])

    def test_filter_changes(self):
        found = report_of(SAFE[0])['manifest']['diff_summary']['filters']
        self.assertEqual(found, {'added': ['notch_56'], 'removed': [], 'changed': ['mode_112'], 'routing_changed': True})


class PresetTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tuple(engine.PRESETS), SAFE + UNSAFE)
        self.assertEqual(engine.REFUSED_PRESETS, UNSAFE)

    def test_safe_presets_pass_the_linter_with_nothing_to_say(self):
        for name in SAFE:
            for side in ('baseline', 'candidate'):
                with self.subTest(name, side=side):
                    request = engine.preset_request(name)
                    more = {'ported_sub_channels': [2], 'port_tuning_hz': 28.0} if 'ported_fb_hz' in request else {}
                    found = lint_dsp_config(parse_emitted_yaml(report_of(name)[f'{side}_yaml']), **more)
                    self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))

    def test_safe_presets_have_no_regression_and_no_notice(self):
        for name in SAFE:
            report = report_of(name)
            self.assertEqual((report['verdict'], report['safety_regressions'], report['manifest']['diff_summary']['notices']),
                             ('pass', [], []))
            self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_modal_notch(self):
        manifest = report_of(SAFE[0])['manifest']
        summary = manifest['diff_summary']
        self.assertAlmostEqual(summary['max_negative_delta_db'], -5, delta=0.05)
        self.assertAlmostEqual(summary['max_negative_delta_hz'], 56, delta=0.5)
        self.assertEqual(summary['max_positive_delta_db'], 0)
        self.assertEqual(manifest['ab_trim_applied_to'], 'baseline')
        self.assertLess(manifest['ab_trim_db'], 0)

    def test_modal_notch_filters(self):
        filters = parse_emitted_yaml(report_of(SAFE[0])['candidate_yaml'])['filters']
        self.assertEqual(filters['notch_56']['parameters']['freq'], 56)
        self.assertLess(filters['notch_56']['parameters']['gain'], 0)
        self.assertEqual(filters['mode_112']['parameters']['freq'], 112)

    def test_summer_shelf(self):
        report = report_of(SAFE[1])
        self.assertEqual(parse_emitted_yaml(report['candidate_yaml'])['filters']['glare_shelf']['parameters'],
                         {'type': 'Highshelf', 'freq': 4000.0, 'q': 0.7071, 'gain': -3.0})
        manifest = report['manifest']
        self.assertLess(manifest['diff_summary']['band_mean_delta_db']['treble'], -2)
        self.assertEqual((manifest['ab_trim_applied_to'], manifest['ab_trim_db'] < 0), ('baseline', True))

    def test_ported_sub(self):
        report = report_of(SAFE[2])
        corners = [parse_emitted_yaml(report[f'{side}_yaml'])['filters']['sub_subsonic']['parameters']['freq']
                   for side in ('baseline', 'candidate')]
        self.assertEqual(corners, [21.0, 23.0])
        self.assertEqual(report['speakers'], {'ported_fb_hz': 28.0, 'ported_sub_channels': [2], 'tweeter_channels': []})
        self.assertLess(report['manifest']['diff_summary']['band_mean_delta_db']['sub_bass'], 0)

    def test_noop(self):
        report = report_of(SAFE[3])
        summary, manifest = report['manifest']['diff_summary'], report['manifest']
        self.assertEqual((report['status'], summary['status']), ('NO_CHANGE', 'NO_CHANGE'))
        self.assertEqual(manifest['baseline_sha256'], manifest['candidate_sha256'])
        self.assertEqual(report['baseline_yaml'], report['candidate_yaml'])
        self.assertEqual((manifest['ab_trim_db'], manifest['ab_trim_applied_to'], summary['rms_delta_db'],
                          summary['max_positive_delta_db'], summary['max_negative_delta_db']), (0, 'none', 0, 0, 0))

    def test_unsafe_presets_raise(self):
        for name, text in zip(UNSAFE, ('boosts by 3 dB', 'does not end with a limiter', 'is at 16 Hz')):
            with self.assertRaises(engine.EqDiffError) as caught:
                engine.analyze(name)
            self.assertEqual(caught.exception.code, 'unsafe_candidate')
            self.assertIn(text, caught.exception.message)

    def test_baselines_of_the_unsafe_presets_are_safe(self):
        for name in UNSAFE:
            request = engine.preset_request(name)
            request['candidate'] = request['baseline']
            self.assertEqual(engine.analyze(request)['status'], 'NO_CHANGE')

    def test_presets_are_new_each_time(self):
        engine.preset_request(SAFE[0])['candidate'].clear()
        self.assertTrue(engine.preset_request(SAFE[0])['candidate'])

    def test_unknown(self):
        for name in ('nope', ''):
            with self.assertRaises(engine.EqDiffError) as caught:
                engine.analyze(name)
            self.assertEqual(caught.exception.code, 'unknown_preset')


class EqAuditTests(Case):
    def test_positive_gain_of_every_eq_type(self):
        for kind in ('Peaking', 'Lowshelf', 'Highshelf'):
            for value in (0.01, 3, 24):
                self.refused(config([biquad(kind, 100, Q, value)], []), 'only cuts are allowed')

    def test_a_boost_behind_a_larger_cut_is_refused_too(self):
        self.refused(config([gain(-12), biquad('Peaking', 100, 2, 3)], []), 'boosts by 3 dB')

    def test_0_db_is_allowed(self):
        self.assertTrue(compare(config([], []), config([biquad('Peaking', 100, 2, 0.0)], []))['ok'])

    def test_shelf_q(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.assertTrue(compare(config(), config([biquad(kind, 100, 0.7071, -3)], []))['ok'])
            for q in (0.7072, 1, 5):
                self.refused(config([biquad(kind, 100, q, -3)], []), 'the Q of a shelf')

    def test_positive_gain_filter(self):
        self.refused(config([gain(0.5)], []), 'boosts by 0.5 dB')

    def test_positive_mixer_gain(self):
        self.refused(config([], [], mixers=one_way(1.0)), 'mixer route: input 0 to output 0 boosts by 1 dB')

    def test_mixer_sources_that_add_up_to_a_boost(self):
        mixer = {'sum': {'channels': {'in': 2, 'out': 1}, 'mapping': [
            {'dest': 0, 'sources': [{'channel': 0, 'gain': 0.0}, {'channel': 1, 'gain': 0.0}]}]}}
        self.refused(config([], mixers=mixer, capture=2), 'the chain reaches',
                     baseline=config([], mixers={'sum': {**mixer['sum'], 'mapping': [
                         {'dest': 0, 'sources': [{'channel': 0, 'gain': -6.03}, {'channel': 1, 'gain': -6.03}]}]}}, capture=2))

    def test_resonant_pass_filters(self):
        for kind in ('Highpass', 'Lowpass'):
            self.refused(config([biquad(kind, 100, 4)], []), 'resonance')

    def test_positive_volume_limit(self):
        value = config()
        value['devices']['volume_limit'] = 6.0
        self.refused(value, 'volume_limit: is above 0 dB', baseline=value)

    def test_every_broken_rule_is_listed(self):
        error = self.refused(config([biquad('Highshelf', 100, 2, 3)], [], clip=0.0))
        for text in ('boosts by', 'Q of a shelf', 'dBFS is outside'):
            self.assertTrue(any(text in item for item in error.violations), text)


class LimiterTests(Case):
    def test_range(self):
        for value in (-12.0, -6, -0.1):
            self.assertTrue(compare(config(clip=value), config(clip=value))['ok'])
        for value in (-12.01, -0.09, 0, 3):
            self.refused(config(clip=value), 'is outside -12 to -0.1 dBFS')

    def test_missing_on_one_output(self):
        value = config()
        value['pipeline'][1]['names'].pop()
        del value['filters']['out1_1']
        self.assertIn('output 1: does not end with a limiter.', self.refused(value).violations)

    def test_missing_step_on_one_output(self):
        value = config([], [])
        value['pipeline'].pop()
        del value['filters']['out1_0']
        self.refused(value, 'output 1: does not end with a limiter')

    def test_filter_after_the_limiter(self):
        value = config()
        value['pipeline'][0]['names'].reverse()
        self.refused(value, 'the limiter must be last')

    def test_filter_after_the_limiter_in_a_later_step(self):
        value = config()
        value['filters']['late'] = gain(-1)
        value['pipeline'].append({'type': 'Filter', 'channels': [1], 'names': ['late']})
        self.refused(value, 'filter late follows it')

    def test_second_limiter_after_the_limiter(self):
        value = config()
        value['filters']['late'] = limiter(-0.5)
        value['pipeline'].append({'type': 'Filter', 'names': ['late']})
        self.refused(value, 'the limiter must be last')

    def test_mixer_after_the_limiter(self):
        value = config([], [], mixers=one_way())
        value['pipeline'].append(value['pipeline'].pop(0))
        self.refused(value, 'mixer route follows it')

    def test_unused_limiter(self):
        value = config()
        value['pipeline'][0]['names'].pop()
        self.refused(value, 'out0_1: defined but not used')

    def test_bypassed_step(self):
        value = config()
        value['pipeline'][0]['bypassed'] = True
        self.refused(value, 'a bypassed step protects nothing')

    def test_higher_ceiling_in_range_is_a_notice(self):
        report = compare(config(clip=-6), config(clip=-1))
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('output 0: the limiter ceiling rises from -6 to -1 dBFS.', report['manifest']['diff_summary']['notices'])


class HighpassTests(Case):
    def ported(self, corner, tuning, before=40):
        sides = [config([biquad('Highpass', freq)], []) for freq in (before, corner)]
        return {'baseline': sides[0], 'candidate': sides[1], 'ported_fb_hz': tuning, 'ported_sub_channels': [0]}

    def test_subsonic_floor(self):
        for tuning, floor in ((28, 21), (20, 18), (24, 18), (40, 30)):
            self.assertTrue(engine.analyze(self.ported(floor, tuning))['ok'])
            self.refused(text=f'at least {floor} Hz is needed', **self.ported(floor - 0.1, tuning))

    def test_subsonic_missing(self):
        self.refused(config([], []), 'subsonic high-pass is missing', baseline=config([biquad('Highpass', 25)], []),
                     ported_fb_hz=28, ported_sub_channels=[0])

    def test_without_channels_every_output_is_taken_as_ported(self):
        both = config([biquad('Highpass', 25)], [biquad('Highpass', 25)])
        self.assertEqual(compare(both, both, ported_fb_hz=28)['speakers']['ported_sub_channels'], [0, 1])
        self.refused(config([biquad('Highpass', 25)], []), 'output 1 feeds a ported sub', baseline=both, ported_fb_hz=28)

    def test_unused_highpass_does_not_count(self):
        value = self.ported(25, 28)
        value['candidate']['pipeline'][0]['names'].pop(0)
        self.refused(text='defined but not used', **value)

    def test_highpass_on_the_other_output_does_not_count(self):
        self.refused(config([], [biquad('Highpass', 40)]), 'output 0 feeds a ported sub',
                     baseline=config([biquad('Highpass', 40)], []), ported_fb_hz=28, ported_sub_channels=[0])

    def test_lower_subsonic_above_the_floor_is_a_notice(self):
        report = engine.analyze(self.ported(25, 28))
        self.assertEqual(report['verdict'], 'warn')
        self.assertTrue(any('still at or above its floor' in text for text in report['manifest']['diff_summary']['notices']))

    def test_tweeter_floor(self):
        baseline = config([biquad('Highpass', 2000)], [])
        for freq in (800, 1500):
            self.assertTrue(compare(baseline, config([biquad('Highpass', freq)], []), biamp_tweeter=True,
                                    tweeter_channels=[0])['ok'])
        for chain in ([biquad('Highpass', 799.9)], [], [biquad('Lowpass', 2000)]):
            self.refused(config(chain, []), 'output 0 feeds a tweeter', baseline=baseline, biamp_tweeter=True,
                         tweeter_channels=[0])

    def test_lower_highpass_of_an_undeclared_speaker(self):
        baseline = config([biquad('Highpass', 2000)], [])
        for chain in ([], [biquad('Highpass', 1000)]):
            self.refused(config(chain, []), 'its floor is not known', baseline=baseline)

    def test_an_assumed_ported_sub_does_not_allow_a_lower_highpass(self):
        baseline = config([biquad('Highpass', 3000)], [biquad('Highpass', 25)])
        candidate = config([biquad('Highpass', 25)], [biquad('Highpass', 25)])
        for more in ({}, {'ported_fb_hz': 28}, {'ported_fb_hz': 28, 'ported_sub_channels': [1]}):
            with self.subTest(more):
                error = self.refused(candidate, 'its floor is not known', baseline=baseline, **more)
                self.assertEqual(len(error.violations), 1)
                self.assertTrue(error.violations[0].startswith('output 0: '))

    def test_more_facts_about_other_outputs_never_allow_a_lower_highpass(self):
        baseline = config([biquad('Highpass', 3000)], [biquad('Highpass', 3000)], [biquad('Highpass', 40)])
        candidate = config([biquad('Highpass', 1000)], [biquad('Highpass', 3000)], [biquad('Highpass', 40)])
        tweeter = {'biamp_tweeter': True, 'tweeter_channels': [1]}
        for more in ({}, tweeter, {'ported_fb_hz': 28}, {'ported_fb_hz': 28, **tweeter},
                     {'ported_fb_hz': 28, 'ported_sub_channels': [2]}, {'ported_fb_hz': 28, 'ported_sub_channels': [2], **tweeter}):
            with self.subTest(more):
                self.refused(candidate, 'output 0: the high-pass holds back', baseline=baseline, **more)

    def test_a_listed_output_gets_a_notice_and_keeps_its_own_floor(self):
        baseline = config([biquad('Highpass', 3000)], [biquad('Highpass', 40)])
        lower = config([biquad('Highpass', 1000)], [biquad('Highpass', 25)])
        more = {'biamp_tweeter': True, 'tweeter_channels': [0], 'ported_fb_hz': 28}
        report = compare(baseline, lower, **more, ported_sub_channels=[1])
        self.assertEqual((report['verdict'], len([text for text in report['manifest']['diff_summary']['notices']
                                                  if 'above its floor' in text])), ('warn', 2))
        self.refused(lower, 'output 1: the high-pass holds back', baseline=baseline, **more)     # output 1 is only assumed
        self.refused(config([biquad('Highpass', 700)], [biquad('Highpass', 40)]), 'output 0 feeds a tweeter',
                     baseline=baseline, **more)

    def test_every_output_a_tweeter_leaves_none_for_the_ported_sub(self):
        both = config([biquad('Highpass', 2000)], [biquad('Highpass', 2000)])
        self.refused(both, 'none is left for the ported sub', baseline=both, code='invalid_input', ported_fb_hz=28,
                     biamp_tweeter=True, tweeter_channels=[0, 1])

    def test_highpass_only_on_one_way_of_a_mixer(self):
        def mixed(names):
            value = config([], mixers={'sum': {'channels': {'in': 2, 'out': 1}, 'mapping': [
                {'dest': 0, 'sources': [{'channel': 0, 'gain': -6.03}, {'channel': 1, 'gain': -6.03}]}]}}, capture=2)
            value['filters']['subsonic'] = biquad('Highpass', 25)
            value['pipeline'].insert(0, {'type': 'Filter', 'channels': names, 'names': ['subsonic']})
            return value
        self.assertTrue(compare(mixed([0, 1]), mixed([0, 1]), ported_fb_hz=28)['ok'])
        self.refused(mixed([0]), 'subsonic high-pass is missing', baseline=mixed([0, 1]), ported_fb_hz=28)

    def test_declarations_that_do_not_fit(self):
        value = config()
        for more in ({'biamp_tweeter': True}, {'tweeter_channels': [0]}, {'ported_sub_channels': [0]}, {'biamp_tweeter': 1},
                     {'ported_fb_hz': True}, {'ported_fb_hz': '28'}, {'ported_fb_hz': NAN}, {'ported_fb_hz': 0},
                     {'ported_fb_hz': 28, 'ported_sub_channels': [2]}, {'ported_fb_hz': 28, 'ported_sub_channels': []},
                     {'ported_fb_hz': 28, 'ported_sub_channels': [0], 'biamp_tweeter': True, 'tweeter_channels': [0]}):
            with self.subTest(more):
                self.refused(value, code='invalid_input', **more)


class FailClosedTests(Case):
    def test_filter_types_that_cannot_be_verified(self):
        for item in ({'type': 'Conv', 'parameters': {'type': 'Raw', 'filename': 'x'}}, {'type': 'Volume', 'parameters': {}},
                     {'type': 'Loudness', 'parameters': {'reference_level': -25.0, 'high_boost': 7.0}},
                     {'type': 'Delay', 'parameters': {'delay': 1.0}}, {'type': 'DiffEq', 'parameters': {'a': [1], 'b': [9]}},
                     {'type': 'BiquadCombo', 'parameters': {'type': 'Tilt', 'gain': 6.0}}, {'type': None, 'parameters': {}},
                     {'type': ['Gain'], 'parameters': {'gain': 0}}):
            with self.subTest(item):
                self.refused(config([item], []), 'cannot be verified')

    def test_biquad_types_that_cannot_be_verified(self):
        for kind in ('Free', 'Notch', 'Allpass', 'LinkwitzTransform', 'HighpassFO', 'peaking', None, []):
            with self.subTest(kind):
                self.refused(config([biquad(kind, 100)], []), 'cannot be verified')

    def test_compressor_with_makeup_gain(self):
        value = config()
        value['processors'] = {'comp': {'type': 'Compressor', 'parameters': {'makeup_gain': 20.0}}}
        self.refused(value, "'processors' is not supported")
        del value['processors']
        value['pipeline'].insert(0, {'type': 'Processor', 'name': 'comp'})
        self.refused(value, 'only Filter and Mixer steps')

    def test_unknown_fields(self):
        for change in (lambda value: value.update(title='x'), lambda value: value['devices'].update(resampler={}),
                       lambda value: value['devices']['capture'].update(labels=['a']),
                       lambda value: value['filters']['out0_0'].update(description='x'),
                       lambda value: value['filters']['out0_0']['parameters'].update(slope=6),
                       lambda value: value['filters']['out0_1']['parameters'].update(makeup_gain=9),
                       lambda value: value['pipeline'][0].update(description='x')):
            value = config()
            change(value)
            self.refused(value, 'is not supported')

    def test_values_that_are_no_finite_numbers(self):
        for value in (NAN, INF, -INF, True, False, None, '-3', [-3], 10 ** 400):
            for field in ('gain', 'freq', 'q'):
                with self.subTest(field, value=str(value)[:9]):
                    item = biquad('Peaking', 100, 2, -3)
                    item['parameters'][field] = value
                    self.refused(config([item], []), f'out0_0.{field}: must be a finite number')
            self.refused(config(clip=value), 'clip_limit: must be a finite number')
            self.refused(config([gain(value)], []), 'gain: must be a finite number')

    def test_missing_parameters(self):
        for field in ('type', 'freq', 'q', 'gain'):
            item = biquad('Peaking', 100, 2, -3)
            del item['parameters'][field]
            self.refused(config([item], []))
        self.refused(config([{'type': 'Gain', 'parameters': {}}], []), 'gain: is missing')

    def test_linear_scale(self):
        self.refused(config([gain(0.0, scale='linear')], []), 'scale: must be dB')
        self.refused(config([], [], mixers=one_way(scale='linear')), 'scale: must be dB')

    def test_mute(self):
        self.refused(config([gain(0, mute=True)], []), 'muted')
        self.refused(config([], [], mixers=one_way(mute=True)), 'muted')

    def test_frequency_above_half_the_rate(self):
        value = config([biquad('Peaking', 22000, 2, -3)], [])
        self.assertTrue(compare(config([], []), value)['ok'])
        value['devices']['samplerate'] = 44100
        value['filters']['out0_0']['parameters']['freq'] = 22000
        self.assertTrue(compare(value, value)['ok'])
        value['filters']['out0_0']['parameters']['freq'] = 22050
        self.refused(value, 'out0_0.freq')

    def test_missing_filter_and_mixer(self):
        value = config()
        value['pipeline'][0]['names'].insert(0, 'ghost')
        self.refused(value, 'filter ghost does not exist')
        value = config([], [])
        value['pipeline'].insert(0, {'type': 'Mixer', 'name': 'ghost'})
        self.refused(value, 'mixer ghost does not exist')

    def test_unused_filter_or_mixer_with_the_name_of_a_used_one(self):
        value = config([], [], mixers=one_way())
        value['filters']['route'] = gain(-1)
        self.refused(value, 'filter route: defined but not used')
        value = config([gain(-1)], [])
        value['mixers'] = {'out0_0': one_way()['route']}
        self.refused(value, 'mixer out0_0: defined but not used')

    def test_filter_and_mixer_can_share_a_name_if_both_are_used(self):
        value = config([], [], mixers=one_way())
        value['filters']['route'] = gain(-1)
        value['pipeline'][1]['names'].insert(0, 'route')
        found = parse_emitted_yaml(compare(config([], []), value)['candidate_yaml'])
        self.assertIn('route', found['filters'])
        self.assertIn('route', found['mixers'])

    def test_channels_that_do_not_exist(self):
        for channels in ([2], [-1], [True], [0, 0], [], '0', [0.0]):
            value = config()
            value['pipeline'][0]['channels'] = channels
            self.refused(value, 'pipeline[0].channels')

    def test_mixer_without_a_source_for_an_output(self):
        mixers = one_way()
        mixers['route']['mapping'].pop()
        self.refused(config([], [], mixers=mixers), 'every output needs a source')

    def test_mixer_that_does_not_fit(self):
        value = config([], [], mixers=one_way())
        value['devices']['capture']['channels'] = 3
        self.refused(value, 'does not take the 3 channels')

    def test_names_that_yaml_reads_as_something_else(self):
        for name in ('true', 'NO', 'null', '1e3', 'a: b', 'a\nb', '', 'x' * 65, 7):
            value = config()
            value['filters'][name] = value['filters'].pop('out0_0')
            value['pipeline'][0]['names'][0] = name
            self.refused(value, 'a name: must be a name')

    def test_text_cannot_leave_its_line(self):
        value = config()
        value['devices']['capture']['device'] = 'x"\nfilters: {}'
        self.refused(value, 'printable ASCII')

    def test_configurations_that_are_no_objects(self):
        for value in (None, [], 'x', 3, {}, {'filters': {}}):
            with self.assertRaises(engine.EqDiffError) as caught:
                compare(config(), value)
            self.assertEqual(caught.exception.code, 'unsafe_candidate')

    def test_too_much(self):
        value = config()
        value['pipeline'] = value['pipeline'] * 40
        self.refused(value, 'list of 1 to 64')

    def test_unsafe_baseline(self):
        self.refused(config(), 'baseline refused', baseline=config([gain(3)], []), code='unsafe_baseline')

    def test_different_devices(self):
        value = config()
        value['devices']['samplerate'] = 96000
        self.refused(value, 'devices: differ', code='not_comparable')

    def test_unknown_request_fields(self):
        self.refused(config(), "'force' is not supported", code='invalid_input', force=True)
        for value in (None, 3, [], {}, {'baseline': config()}):
            with self.assertRaises(engine.EqDiffError):
                engine.analyze(value)

    def test_unsafe_fields_of_a_request(self):
        for name in engine.UNSAFE_FLAGS:
            for value in (True, 1, 'false', None):
                self.refused(config(), 'is never allowed', code='unsafe_request', **{name: value})
            self.assertTrue(compare(config(), config(), **{name: False})['ok'])

    def test_louder_candidate_is_a_notice(self):
        report = compare(config([gain(-6)], []), config([gain(-3)], []))
        self.assertEqual((report['verdict'], report['manifest']['ab_trim_applied_to']), ('warn', 'candidate'))
        self.assertIn('output 0: up to 3.00 dB louder', report['manifest']['diff_summary']['notices'][0])

    def test_removed_filter_is_listed(self):
        found = compare(config(), config([], []))['manifest']['diff_summary']
        self.assertEqual(found['filters']['removed'], ['out0_1', 'out1_1'])
        self.assertTrue(found['notices'])


class CommandLineTests(unittest.TestCase):
    def test_safe_presets_give_0(self):
        for name in SAFE:
            code, out, err = cli('--preset', name)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('Safety: 0 regressions; dsp_linter: pass, 0 violations, 0 warnings', out)

    def test_unsafe_presets_give_2_and_print_nothing_else(self):
        for name in UNSAFE:
            code, out, err = cli('--preset', name)
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err.startswith('error: candidate refused: '))

    def test_refused_presets_never_emit(self):
        for name in UNSAFE:
            for option in ('--emit-candidate-yaml', '--emit-rollback-manifest'):
                self.assertEqual(run_main('--preset', name, option)[:2], (2, ''))
            code, out, _ = run_main('--preset', name, '--json')
            found = json.loads(out)
            self.assertEqual((code, set(found), found['ok']), (2, {'ok', 'error'}, False))
            self.assertNotIn('rollback_safe', out)

    def test_unsafe_flags_give_2(self):
        for flag in FLAGS:
            code, out, err = cli('--preset', SAFE[0], flag)
            self.assertEqual((code, out), (2, ''))
            self.assertIn('is never allowed', err)

    def test_unsafe_flags_give_2_with_every_action(self):
        for flag in FLAGS:
            for args in (('--list-presets',), ('--all-presets',), ('--preset', SAFE[3], '--emit-candidate-yaml'),
                         ('--preset', SAFE[3], '--emit-rollback-manifest')):
                self.assertEqual(run_main(*args, flag)[:2], (2, ''))

    def test_unsafe_flags_cannot_be_shortened(self):
        self.assertEqual(run_main('--preset', SAFE[0], '--bypass')[:2], (2, ''))

    def test_json(self):
        code, out, _ = run_main('--preset', SAFE[0], '--json')
        self.assertEqual((code, json.loads(out)), (0, report_of(SAFE[0])))
        self.assertIs(json.loads(out)['applied'], False)
        self.assertIs(json.loads(out)['live_sound_changed'], False)

    def test_emit_candidate_yaml(self):
        for name in SAFE:
            code, out, _ = run_main('--preset', name, '--emit-candidate-yaml')
            self.assertEqual((code, out), (0, report_of(name)['candidate_yaml']))
            self.assertEqual(engine.sha256_text(out), report_of(name)['manifest']['candidate_sha256'])

    def test_emit_rollback_manifest(self):
        for name in SAFE:
            code, out, _ = run_main('--preset', name, '--emit-rollback-manifest')
            self.assertEqual((code, json.loads(out)), (0, report_of(name)['manifest']))

    def test_list_presets(self):
        code, out, _ = cli('--list-presets')
        self.assertEqual((code, [line.split()[0] for line in out.splitlines()]), (0, list(engine.PRESETS)))
        found = json.loads(run_main('--list-presets', '--json')[1])['presets']
        self.assertEqual([item['name'] for item in found if item['refused']], list(UNSAFE))

    def test_all_presets(self):
        code, out, _ = cli('--all-presets', '--json')
        found = json.loads(out)
        self.assertEqual((code, found['ok']), (0, True))
        self.assertEqual([row['outcome'] for row in found['presets']], ['pass'] * 4 + ['refused'] * 3)
        self.assertEqual([row['manifest'] is None for row in found['presets']], [False] * 4 + [True] * 3)

    def test_all_presets_gives_1_if_a_preset_misbehaves(self):
        old = engine.PRESETS[UNSAFE[0]]
        engine.PRESETS[UNSAFE[0]] = engine.PRESETS[SAFE[0]]
        try:
            code, out, _ = run_main('--all-presets')
        finally:
            engine.PRESETS[UNSAFE[0]] = old
        self.assertEqual((code, 'FAIL ' + UNSAFE[0] in out), (1, True))

    def test_a_reader_that_has_left_does_not_change_the_exit_status(self):
        for args, wanted in ((('--preset', UNSAFE[0], '--json'), 2), (('--preset', SAFE[0], '--json', FLAGS[0]), 2),
                             (('--preset', SAFE[0], '--json'), 0), (('--preset', SAFE[0], '--emit-candidate-yaml'), 0),
                             (('--all-presets',), 0)):
            with self.subTest(args):
                read, write = os.pipe()
                os.close(read)              # before the start, so that every write fails
                try:
                    done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, stdout=write,
                                          stderr=subprocess.PIPE, text=True, timeout=60)
                finally:
                    os.close(write)
                self.assertEqual(done.returncode, wanted)
                self.assertNotIn('Traceback', done.stderr)
                self.assertNotIn('BrokenPipe', done.stderr)
                self.assertEqual(done.stderr.startswith('error: '), wanted == 2)

    def test_a_closed_stderr_pipe_does_not_change_the_exit_status(self):
        read, write = os.pipe()
        os.close(read)
        try:
            done = subprocess.run([sys.executable, '-m', MODULE, '--preset', UNSAFE[0]], cwd=ROOT, stdout=subprocess.PIPE,
                                  stderr=write, timeout=60)
        finally:
            os.close(write)
        self.assertEqual((done.returncode, done.stdout), (2, b''))

    def test_usage_errors(self):
        for args in ((), ('--json',), ('--preset', 'nope'), ('--preset',), ('--boost',), ('--all-presets', '--emit-candidate-yaml'),
                     ('--list-presets', '--emit-rollback-manifest'), ('--preset', SAFE[0], '--all-presets'),
                     ('--preset', SAFE[0], '--json', '--emit-candidate-yaml')):
            self.assertEqual(run_main(*args)[0], 2, args)


class RepositoryTests(unittest.TestCase):
    def test_registered_in_synthetic_tests(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        TESTS = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], 'id', None) == 'TESTS')
        self.assertIn('eq_diff_rollback_engine.py', TESTS)
        self.assertEqual(TESTS.count('eq_diff_rollback_engine.py'), 1)
        place = TESTS.index('group_delay_advisor.py')
        self.assertEqual(TESTS[place:place + 3],
                         ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))

    def test_module_imports_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        names = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'random', 'time', 'datetime'})
        self.assertTrue(all(node.level == 1 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)))

    def test_commands_in_the_guide_give_the_shown_output(self):
        found = re.findall(r'<!-- exit (\d) -->\n```sh\n(.*?)\n```\n\n```(?:text|json|yaml)\n(.*?)\n```',
                           DOC.read_text(encoding='utf-8'), re.DOTALL)
        self.assertGreaterEqual(len(found), 5)
        for code, command, shown in found:
            with self.subTest(command):
                words = shlex.split(command)
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = run_main(*words[3:])
                self.assertEqual((status, (out + err).rstrip('\n')), (int(code), shown))

    def test_python_example_in_the_guide_runs(self):
        example = re.search(r'```python\n(.*?)\n```', DOC.read_text(encoding='utf-8'), re.DOTALL)[1]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(example, str(DOC), 'exec'), {})
        self.assertEqual(out.getvalue(), 'CHANGED -1.5 baseline\nunsafe_candidate\n')

    def test_guide_names_every_preset_option_and_limit(self):
        text = DOC.read_text(encoding='utf-8')
        for word in (*engine.PRESETS, *FLAGS, '--all-presets', '--list-presets', '--json', '0.7071', '-12.0', '-0.1', '800',
                     '```mermaid', 'max(18, 0.75 * fb)'):
            self.assertIn(word, text)


if __name__ == '__main__':
    unittest.main()
