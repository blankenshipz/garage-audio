"""Tests of garage_audio.dsp_profile_safety_diff_engine. Synthetic: no device, no network, no audio."""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import dsp_linter  # noqa: E402
from garage_audio import dsp_profile_safety_diff_engine as engine  # noqa: E402

MODULE = 'garage_audio.dsp_profile_safety_diff_engine'
DOC = ROOT / 'docs/dsp-profile-safety-diff-engine.md'
PROFILES = ROOT / 'examples/dsp-profiles'
ACTIVE = PROFILES / 'active-biamp-dual-sub.yml'
ACTIVE_OPTIONS = dict(speaker_mode='biamp', tweeter_channels=[0, 1], ported_sub_channels=[4, 5], port_tuning_hz=28)
SAFE_PRESETS = ('workshop_to_warm_evening_safe', 'biamp_tweeter_crossover_shift_safe')
UNSAFE_PRESETS = ('unsafe_candidate_positive_boost', 'unsafe_candidate_tweeter_hpf_removed',
                  'unsafe_candidate_limiter_removed')
RATE = 48000


def biquad(kind, freq=1000, **values):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, **values}}


def combo(kind, freq, order):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def limiter(clip=-1.0):
    return {'type': 'Limiter', 'parameters': {'clip_limit': clip}}


def delay(value, unit='ms'):
    return {'type': 'Delay', 'parameters': {'delay': value, 'unit': unit}}


def config(filters=None, *, limit=-1.0, chunksize=1024, rate=RATE):
    """One output with the filters in series and a limiter last."""
    filters = dict(filters or {})
    if limit is not None:
        filters['limit'] = limiter(limit)
    devices = {'samplerate': rate, 'capture': {'channels': 1}, 'playback': {'channels': 1}}
    if chunksize is not None:
        devices['chunksize'] = chunksize
    return {'devices': devices, 'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': [0], 'names': list(filters)}]}


def mono(*gains, **source):
    """Two inputs summed to one output."""
    result = config()
    result['devices']['capture'] = {'channels': 2}
    result['mixers'] = {'sum': {'channels': {'in': 2, 'out': 1}, 'mapping': [
        {'dest': 0, 'sources': [{'channel': index, 'gain': gain, **source} for index, gain in enumerate(gains)]}]}}
    result['pipeline'].insert(0, {'type': 'Mixer', 'name': 'sum'})
    return result


def compare(filters, base=None, options=None, **values):
    return engine.compare_profiles(config(base), config(filters, **values), **(options or {}))


def failed(report):
    return {row['parameter'] for row in report['safety']['parameters'] if row['status'] == 'fail'}


def at(report, freq, field='delta_db', channel=0):
    return next(row[field] for row in report['spectral']['channels'][channel]['response'] if row['freq_hz'] == freq)


def level(spec, *freqs):
    curves, complete = engine.transfer_function(config({'one': spec}), freqs)
    assert complete
    return curves[0][1]


def cli(*args):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *map(str, args)], cwd=ROOT, capture_output=True,
                          text=True, timeout=60)


class TransferFunction(unittest.TestCase):
    def test_peaking_cut_at_63_hz(self):
        report = compare({'cut': biquad('Peaking', 63, q=2.0, gain=-4.0)})
        self.assertAlmostEqual(at(report, 63.0), -4.0, delta=0.01)
        self.assertAlmostEqual(at(report, 1000.0), 0.0, delta=0.01)

    def test_peaking_centre_gain(self):
        for gain in (-12.0, -3.0, 5.0):
            self.assertAlmostEqual(level(biquad('Peaking', 1000, q=3.0, gain=gain), 1000.0)[0], gain, places=3)

    def test_shelves_reach_gain_and_half_gain(self):
        low, middle, high = level(biquad('Lowshelf', 1000, q=0.7071, gain=-6.0), 1.0, 1000.0, 23900.0)
        self.assertAlmostEqual(low, -6.0, places=2)
        self.assertAlmostEqual(middle, -3.0, places=3)
        self.assertAlmostEqual(high, 0.0, places=2)
        low, middle, high = level(biquad('Highshelf', 1000, q=0.7071, gain=-6.0), 1.0, 1000.0, 23900.0)
        self.assertAlmostEqual(low, 0.0, places=2)
        self.assertAlmostEqual(middle, -3.0, places=3)
        self.assertAlmostEqual(high, -6.0, places=2)

    def test_butterworth_corner_for_every_order(self):
        for order in range(1, 9):
            for kind in ('ButterworthHighpass', 'ButterworthLowpass'):
                self.assertAlmostEqual(level(combo(kind, 500, order), 500.0)[0], -3.0103, places=3)

    def test_second_order_highpass_corner(self):
        self.assertAlmostEqual(level(biquad('Highpass', 80, q=math.sqrt(0.5)), 80.0)[0], -3.0103, places=3)

    def test_first_order_highpass_corner(self):
        self.assertAlmostEqual(level(biquad('HighpassFO', 80), 80.0)[0], -3.0103, places=3)

    def test_linkwitz_riley_corner(self):
        for order in (2, 4, 8):
            for kind in ('LinkwitzRileyHighpass', 'LinkwitzRileyLowpass'):
                self.assertAlmostEqual(level(combo(kind, 2000, order), 2000.0)[0], -6.0206, places=3)

    def test_highpass_matches_the_warped_analytic_curve(self):
        # The bilinear transform maps f to tan(pi f / rate), so the digital filter equals the analog one there.
        for freq in (25.0, 60.0, 400.0, 9000.0):
            ratio = math.tan(math.pi * 100 / RATE) / math.tan(math.pi * freq / RATE)
            self.assertAlmostEqual(level(combo('ButterworthHighpass', 100, 4), freq)[0],
                                   -10 * math.log10(1 + ratio ** 8), places=3)

    def test_sections_multiply(self):
        first, second = biquad('Peaking', 63, q=1.0, gain=-3.0), biquad('Peaking', 80, q=1.0, gain=-2.0)
        both = engine.transfer_function(config({'a': first, 'b': second}), [63.0, 80.0])[0][0][1]
        for total, a, b in zip(both, level(first, 63.0, 80.0), level(second, 63.0, 80.0)):
            self.assertAlmostEqual(total, a + b, places=3)

    def test_gain_filter(self):
        self.assertAlmostEqual(at(compare({'g': {'type': 'Gain', 'parameters': {'gain': -2.5}}}), 1000.0), -2.5)

    def test_delay_changes_the_phase_only(self):
        report = compare({'d': delay(1.0)})
        self.assertEqual(report['spectral']['max_abs_delta_db'], 0.0)
        self.assertAlmostEqual(at(report, 250.0, 'candidate_phase_deg'), -90.0, places=3)
        self.assertAlmostEqual(at(report, 250.0, 'baseline_phase_deg'), 0.0, places=3)

    def test_invalid_configuration(self):
        with self.assertRaises(engine.DspProfileSafetyDiffError):
            engine.transfer_function({}, [100.0])


class SpectralReport(unittest.TestCase):
    def test_grid(self):
        self.assertEqual((engine.GRID_HZ[0], engine.GRID_HZ[-1]), (20.0, 20000.0))
        steps = [math.log2(b / a) for a, b in zip(engine.GRID_HZ, engine.GRID_HZ[1:])]
        self.assertLessEqual(max(steps), 1 / 24 + 1e-9)

    def test_named_frequencies_are_reported(self):
        rows = compare({})['spectral']['channels'][0]['response']
        self.assertEqual([row['freq_hz'] for row in rows], list(engine.NAMED_HZ))

    def test_bands(self):
        bands = compare({'cut': biquad('Peaking', 500, q=5.0, gain=-4.0)})['spectral']['channels'][0]['bands']
        self.assertEqual(list(bands), ['sub_bass', 'mid_bass', 'midrange', 'treble'])
        self.assertAlmostEqual(bands['midrange']['max_negative_delta_db'], -4.0, places=3)
        self.assertEqual(bands['midrange']['max_negative_hz'], 500.0)
        self.assertGreater(bands['sub_bass']['max_negative_delta_db'], -0.05)
        self.assertEqual(bands['mid_bass']['delta_at_high_edge_db'], bands['midrange']['delta_at_low_edge_db'])

    def test_mean_delta_of_a_plain_gain(self):
        row = compare({'g': {'type': 'Gain', 'parameters': {'gain': -2.0}}})['spectral']['channels'][0]
        self.assertAlmostEqual(row['mean_delta_db'], -2.0)
        self.assertTrue(all(abs(band['mean_delta_db'] + 2.0) < 1e-6 for band in row['bands'].values()))

    def test_narrow_notch_between_grid_points_is_found(self):
        report = compare({'n': biquad('Peaking', 1015.3, q=400.0, gain=-9.0)})
        self.assertAlmostEqual(report['spectral']['max_negative_delta_db'], -9.0, places=3)
        self.assertEqual(report['verdict'], engine.CAUTION)

    def test_headroom_delta(self):
        report = compare({'g': {'type': 'Gain', 'parameters': {'gain': -2.0}}})
        self.assertAlmostEqual(report['spectral']['headroom_delta_db'], 2.0)

    def test_delta_is_antisymmetric(self):
        a, b = config({'x': biquad('Peaking', 63, q=2.0, gain=-4.0)}), config()
        forth, back = (engine.compare_profiles(*pair)['spectral'] for pair in ((a, b), (b, a)))
        self.assertEqual(forth['max_positive_delta_db'], -back['max_negative_delta_db'])

    def test_levels_below_the_floor_do_not_count(self):
        report = compare({'x': combo('ButterworthHighpass', 10000, 12)}, {'x': combo('ButterworthHighpass', 10000, 16)})
        self.assertEqual(at(report, 20.0), 0.0)

    def test_low_sample_rate_limits_the_grid(self):
        low = config(rate=8000)
        spectral = engine.compare_profiles(low, low)['spectral']
        self.assertLess(spectral['grid']['high_hz'], 4000)
        self.assertIsNotNone(spectral['bands']['treble'])
        self.assertIsNone(spectral['channels'][0]['bands']['treble']['delta_at_high_edge_db'])

    def test_broken_baseline_is_not_called_safe(self):
        report = engine.compare_profiles(config({'d': delay(-1.0)}), config())
        self.assertEqual(report['verdict'], engine.CAUTION)
        self.assertFalse(report['spectral']['available'])
        self.assertFalse(report['rollback_manifest']['baseline_passes_safety'])
        self.assertTrue(any('WARNING' in step for step in report['rollback_manifest']['rollback_steps']))


class LinterIntegration(unittest.TestCase):
    def check(self, baseline, candidate, options):
        report = engine.compare_profiles(baseline, candidate, **options)
        for name, value in (('baseline', baseline), ('candidate', candidate)):
            direct = dsp_linter.lint_dsp_config(value, **options)
            row = report['lint'][name]
            self.assertEqual((row['violation_count'], row['warning_count'], row['verdict']),
                             (len(direct['violations']), len(direct['warnings']), direct['verdict']))
            self.assertEqual((row['violations'], row['warnings']), (direct['violations'], direct['warnings']))

    def test_counts_of_every_preset(self):
        for name, preset in engine.PRESETS.items():
            with self.subTest(name):
                self.check(preset['baseline'], preset['candidate'], preset['options'])

    def test_counts_of_guessed_tweeters(self):
        preset = engine.get_preset('biamp_tweeter_crossover_shift_safe')
        self.check(preset['baseline'], preset['candidate'], {'speaker_mode': 'biamp'})

    def test_safe_presets_are_clean(self):
        for name in SAFE_PRESETS:
            preset = engine.get_preset(name)
            for side in ('baseline', 'candidate'):
                with self.subTest(name, side=side):
                    report = dsp_linter.lint_dsp_config(preset[side], **preset['options'])
                    self.assertEqual((report['violations'], report['warnings']), ([], []))

    def test_lint_violation_alone_refuses(self):
        report = compare({'x': biquad('Highpass', 100, q=5.0)})    # a resonance is no stated boost
        self.assertEqual(failed(report), set())
        self.assertEqual(report['verdict'], engine.REFUSE)
        self.assertTrue(report['reasons'][0].startswith('dsp_linter:'))


class Latency(unittest.TestCase):
    def test_1024_to_4096(self):
        report = engine.compare_profiles(config(), config(chunksize=4096))
        self.assertAlmostEqual(report['latency']['baseline']['latency_ms'], 1000 * 1024 / 48000, places=5)
        self.assertEqual(report['latency']['delta_ms'], 64.0)
        self.assertEqual(report['verdict'], engine.CAUTION)

    def test_limit(self):
        for chunk, verdict in ((1024 + 719, engine.SAFE), (1024 + 720, engine.CAUTION), (1024 - 720, engine.CAUTION)):
            self.assertEqual(engine.compare_profiles(config(), config(chunksize=chunk))['verdict'], verdict)

    def test_default_chunksize(self):
        report = engine.compare_profiles(config(chunksize=None), config())
        self.assertEqual(report['latency']['delta_ms'], 0.0)
        self.assertFalse(report['latency']['baseline']['chunksize_stated'])
        self.assertTrue(any('chunksize is missing' in note for note in report['notes']))

    def test_sample_rate_option_is_the_fallback(self):
        value = config()
        del value['devices']['samplerate']
        report = engine.compare_profiles(value, value, sample_rate_hz=96000)
        self.assertAlmostEqual(report['latency']['baseline']['latency_ms'], 1000 * 1024 / 96000, places=5)

    def test_invalid_devices(self):
        for key, value in (('chunksize', 0), ('chunksize', '1024'), ('chunksize', True), ('samplerate', 1),
                           ('samplerate', 48000.0)):
            broken = config()
            broken['devices'][key] = value
            with self.subTest(key, value=value), self.assertRaises(engine.DspProfileSafetyDiffError):
                engine.compare_profiles(config(), broken)


class HardBounds(unittest.TestCase):
    def refuse(self, report, parameter):
        self.assertEqual(failed(report), {parameter})
        self.assertEqual((report['verdict'], report['exit_code'], report['ok']), (engine.REFUSE, 2, False))
        self.assertFalse(report['safety']['bounds_satisfied'])
        self.assertTrue(any(parameter in reason for reason in report['reasons']))

    def accept(self, report):
        self.assertEqual(failed(report), set())
        self.assertNotEqual(report['verdict'], engine.REFUSE, report['reasons'])

    def test_positive_boost(self):
        for spec in (biquad('Peaking', q=1.0, gain=0.1), biquad('Lowshelf', q=0.7, gain=0.1),
                     biquad('Highshelf', q=0.7, gain=0.1), biquad('LowshelfFO', gain=0.1),
                     {'type': 'Gain', 'parameters': {'gain': 0.1}},
                     {'type': 'Gain', 'parameters': {'gain': -1.1, 'scale': 'linear'}},
                     {'type': 'BiquadCombo', 'parameters': {'type': 'Tilt', 'gain': -1.0}},
                     {'type': 'BiquadCombo', 'parameters': {'type': 'GraphicEqualizer', 'gains': [-1.0, 1.0]}}):
            with self.subTest(spec):
                self.refuse(compare({'x': spec}), 'eq_gain_db')

    def test_boost_covered_by_headroom_is_still_refused(self):
        filters = {'g': {'type': 'Gain', 'parameters': {'gain': -6.0}}, 'x': biquad('Peaking', q=1.0, gain=2.0)}
        report = compare(filters)
        self.assertEqual(report['lint']['candidate']['violation_count'], 0)
        self.refuse(report, 'eq_gain_db')

    def test_zero_gain_is_accepted(self):
        self.accept(compare({'x': biquad('Peaking', q=1.0, gain=0.0)}))

    def test_unused_filter_is_checked(self):
        value = config()
        value['filters']['spare'] = biquad('Peaking', q=1.0, gain=3.0)
        self.refuse(engine.compare_profiles(config(), value), 'eq_gain_db')

    def test_shelf_q(self):
        for kind in ('Lowshelf', 'Highshelf'):
            self.accept(compare({'x': biquad(kind, q=0.7071, gain=-1.0)}))
            report = compare({'x': biquad(kind, q=0.72, gain=-1.0)})
            self.assertIn('shelf_q', failed(report))
            self.assertEqual(report['verdict'], engine.REFUSE)

    def test_five_point_shelf_q(self):
        values = {'type': 'FivePointPeq'}
        for part, freq in zip(('ls', 'p1', 'p2', 'p3', 'hs'), (60, 200, 800, 3000, 9000)):
            values.update({'f' + part: freq, 'q' + part: 0.7, 'g' + part: -1.0})
        self.accept(compare({'x': {'type': 'BiquadCombo', 'parameters': values}}))
        report = compare({'x': {'type': 'BiquadCombo', 'parameters': {**values, 'qhs': 0.9}}})
        self.assertIn('shelf_q', failed(report))

    def test_limiter_too_low(self):
        report = compare({}, limit=-12.5)
        self.assertEqual(failed(report), {'limiter_clip_limit_dbfs', 'limiter_ceiling_dbfs'})
        self.assertEqual(report['verdict'], engine.REFUSE)

    def test_limiter_too_high(self):
        report = compare({}, limit=-0.05)
        self.assertEqual(report['lint']['candidate']['violation_count'], 0)
        self.assertEqual(failed(report), {'limiter_clip_limit_dbfs', 'limiter_ceiling_dbfs'})
        self.assertEqual(report['verdict'], engine.REFUSE)

    def test_limiter_edges(self):
        for clip in (-12.0, -0.1):
            self.accept(compare({}, limit=clip))

    def test_limiter_removed(self):
        report = compare({}, limit=None)
        self.refuse(report, 'limiter_ceiling_dbfs')
        self.assertIn('removed', report['reasons'][0])

    def test_limiter_bypassed(self):
        value = config({'cut': biquad('Peaking', q=1.0, gain=-1.0)})
        value['pipeline'][0]['bypassed'] = True
        self.refuse(engine.compare_profiles(config(), value), 'limiter_ceiling_dbfs')

    def biamp(self, highpass):
        filters = {} if highpass is None else {'hp': combo('LinkwitzRileyHighpass', highpass, 4)}
        return compare(filters, {'hp': combo('LinkwitzRileyHighpass', 2000, 4)},
                       {'speaker_mode': 'biamp', 'tweeter_channels': [0]})

    def test_tweeter_highpass_lowered(self):
        self.refuse(self.biamp(700), 'tweeter_highpass_hz')

    def test_tweeter_highpass_removed(self):
        self.refuse(self.biamp(None), 'tweeter_highpass_hz')

    def test_tweeter_highpass_at_the_floor(self):
        self.accept(self.biamp(800))

    def test_guessed_tweeter_is_checked(self):
        report = compare({}, {'hp': combo('LinkwitzRileyHighpass', 2000, 4)}, {'speaker_mode': 'biamp'})
        self.assertIn('tweeter_highpass_hz', failed(report))

    def test_undeclared_tweeter_gives_a_note(self):
        self.assertTrue(any('No tweeter output' in note for note in compare({})['notes']))

    def ported(self, highpass, tuning):
        filters = {'hp': combo('ButterworthHighpass', highpass, 4)}
        return compare(filters, {'hp': combo('ButterworthHighpass', 30, 4)},
                       {'ported_sub_channels': [0], 'port_tuning_hz': tuning})

    def test_subsonic_share_of_the_tuning(self):
        report = self.ported(27.5, 40)      # dsp_linter accepts from 26 Hz, this engine from 28 Hz
        self.assertEqual(report['lint']['candidate']['violation_count'], 0)
        self.refuse(report, 'subsonic_highpass_hz')
        self.accept(self.ported(28, 40))

    def test_subsonic_absolute_floor(self):
        self.refuse(self.ported(17, 20), 'subsonic_highpass_hz')
        self.accept(self.ported(18, 20))

    def test_subsonic_removed(self):
        report = compare({}, {'hp': combo('ButterworthHighpass', 30, 4)},
                         {'ported_sub_channels': [0], 'port_tuning_hz': 30})
        self.refuse(report, 'subsonic_highpass_hz')

    def test_ported_sub_without_tuning(self):
        report = compare({'hp': combo('ButterworthHighpass', 30, 4)}, options={'ported_sub_channels': [0]})
        self.assertEqual(report['verdict'], engine.REFUSE)

    def test_negative_delay(self):
        report = compare({'d': delay(-0.5)})
        self.assertIn('delay_ms', failed(report))
        self.assertEqual(report['verdict'], engine.REFUSE)
        self.assertFalse(report['spectral']['available'])

    def test_long_delay(self):
        self.refuse(compare({'d': delay(25.0)}), 'delay_ms')
        self.accept(compare({'d': delay(20.0)}))

    def test_delay_units(self):
        for value, unit in ((25000, 'us'), (8575, 'mm'), (1200, 'samples')):
            report = compare({'d': delay(value, unit)})
            self.refuse(report, 'delay_ms')
            row = next(row for row in report['safety']['parameters'] if row['parameter'] == 'delay_ms')
            self.assertAlmostEqual(row['candidate'], 25.0)

    def test_mixer_full_sum(self):
        report = engine.compare_profiles(mono(-6.02, -6.02), mono(0.0, 0.0))
        self.refuse(report, 'mixer_sum_linear')
        row = next(row for row in report['safety']['parameters'] if row['parameter'] == 'mixer_sum_linear')
        self.assertAlmostEqual(row['candidate'], 2.0)

    def test_mixer_usual_mono_sum(self):
        self.accept(engine.compare_profiles(mono(-6.02, -6.02), mono(-6.02, -6.02)))
        self.assertIn('mixer_sum_linear', failed(engine.compare_profiles(mono(-6.02, -6.02), mono(-6.0, -6.0))))

    def test_mixer_linear_scale_and_polarity(self):
        self.accept(engine.compare_profiles(mono(-6.02, -6.02), mono(0.5, 0.5, scale='linear')))
        report = engine.compare_profiles(mono(-6.02, -6.02), mono(0.6, -0.6, scale='linear'))
        self.assertIn('mixer_sum_linear', failed(report))

    def test_unreadable_pipeline_leaves_no_bound_satisfied(self):
        value = config()
        value['pipeline'][0]['names'] = ['missing']
        report = engine.compare_profiles(config(), value)
        self.assertEqual(report['verdict'], engine.REFUSE)
        self.assertFalse(report['safety']['bounds_satisfied'])

    def test_row_has_both_values(self):
        report = compare({}, limit=-3.0)
        row = report['safety']['parameters'][0]
        self.assertEqual((row['baseline'], row['candidate'], row['delta'], row['status']), (-1.0, -3.0, -2.0, 'pass'))


class Verdicts(unittest.TestCase):
    def test_identical_is_safe(self):
        report = compare({})
        self.assertEqual((report['verdict'], report['exit_code']), (engine.SAFE, 0))
        self.assertTrue(report['rollback_manifest']['identical'])

    def test_spectral_limit(self):
        for gain, verdict in ((-2.99, engine.SAFE), (-3.0, engine.CAUTION)):
            self.assertEqual(compare({'x': biquad('Peaking', q=1.0, gain=gain)})['verdict'], verdict)

    def test_limiter_change_needs_caution(self):
        for clip, word in ((-2.0, 'tightened'), (-0.5, 'loosened')):
            report = compare({}, limit=clip)
            self.assertEqual(report['verdict'], engine.CAUTION)
            self.assertTrue(report['safety']['limiter_threshold_changed'])
            self.assertIn(word, report['reasons'][0])

    def test_renamed_limiter_is_no_threshold_change(self):
        value = config({'other': limiter(-1.0)}, limit=None)
        self.assertEqual(engine.compare_profiles(config(), value)['verdict'], engine.SAFE)

    def test_presets(self):
        verdicts = {name: engine.run_preset(name)['verdict'] for name in engine.PRESETS}
        self.assertEqual(verdicts, {**dict.fromkeys(SAFE_PRESETS, engine.SAFE),
                                    'door_closed_to_door_open_caution': engine.CAUTION,
                                    **dict.fromkeys(UNSAFE_PRESETS, engine.REFUSE)})

    def test_unknown_preset(self):
        with self.assertRaises(engine.DspProfileSafetyDiffError) as caught:
            engine.run_preset('nope')
        self.assertEqual(caught.exception.code, 'unknown_preset')

    def test_invalid_options(self):
        for options in ({'speaker_mode': 'quad'}, {'tweeter_channels': [-1]}, {'port_tuning_hz': math.nan},
                        {'sample_rate_hz': 1}, {'tweeter_channels': [0], 'ported_sub_channels': [0]}):
            with self.subTest(options), self.assertRaises(engine.DspProfileSafetyDiffError):
                compare({}, options=options)

    def test_port_tuning_without_sub_gives_a_note(self):
        self.assertTrue(any('port_tuning_hz' in note for note in compare({}, options={'port_tuning_hz': 30})['notes']))

    def test_inputs_are_not_changed(self):
        preset = engine.get_preset(SAFE_PRESETS[0])
        before = copy.deepcopy(preset)
        engine.compare_profiles(preset['baseline'], preset['candidate'], **preset['options'])
        self.assertEqual(preset, before)


class ChangesAndManifest(unittest.TestCase):
    def test_changed_keys(self):
        old = {'a': biquad('Peaking', q=1.0, gain=-1.0), 'b': biquad('Peaking', q=1.0, gain=-1.0)}
        new = {'a': biquad('Peaking', q=1.0, gain=-2.0), 'c': biquad('Peaking', q=1.0, gain=-1.0)}
        changes = compare(new, old, chunksize=512)['changes']
        self.assertEqual([(row['key'], row['change']) for row in changes['filters']],
                         [('a', 'modified'), ('b', 'removed'), ('c', 'added')])
        self.assertEqual(changes['filters'][0]['fields'],
                         [{'key': 'parameters.gain', 'change': 'modified', 'before': -1.0, 'after': -2.0}])
        self.assertEqual(changes['devices'], [{'key': 'chunksize', 'change': 'modified', 'before': 1024, 'after': 512}])
        self.assertEqual([row['key'] for row in changes['other']], ['pipeline'])

    def test_changed_mixer(self):
        report = engine.compare_profiles(mono(-6.02, -6.02), mono(-7.0, -7.0))
        self.assertEqual(report['rollback_manifest']['changed_keys']['mixers']['modified'], ['sum'])

    def test_hash_of_file_bytes(self):
        manifest = engine.compare_profiles(ACTIVE, str(ACTIVE), **ACTIVE_OPTIONS)['rollback_manifest']
        digest = hashlib.sha256(ACTIVE.read_bytes()).hexdigest()
        self.assertEqual((manifest['baseline']['sha256'], manifest['candidate']['sha256']), (digest, digest))
        self.assertEqual(manifest['baseline']['file_name'], ACTIVE.name)
        self.assertTrue(any(digest in step for step in manifest['rollback_steps']))

    def test_comment_changes_the_file_hash_only(self):
        with tempfile.TemporaryDirectory() as folder:
            other = Path(folder, 'other.yml')
            other.write_bytes(ACTIVE.read_bytes() + b'# end\n')
            report = engine.compare_profiles(ACTIVE, other, **ACTIVE_OPTIONS)
        self.assertFalse(report['rollback_manifest']['identical'])
        self.assertFalse(any(report['changes'].values()))

    def test_hash_of_a_dict(self):
        value = config()
        text = json.dumps(value, sort_keys=True, separators=(',', ':'))
        manifest = engine.compare_profiles(value, dict(reversed(value.items())))['rollback_manifest']
        self.assertEqual(manifest['baseline']['sha256'], hashlib.sha256(text.encode()).hexdigest())
        self.assertTrue(manifest['identical'])

    def test_deterministic(self):
        for name in engine.PRESETS:
            self.assertEqual(json.dumps(engine.run_preset(name)), json.dumps(engine.run_preset(name)))

    def test_manifest_hash(self):
        manifest = engine.run_preset(SAFE_PRESETS[0])['rollback_manifest']
        digest = manifest.pop('manifest_sha256')
        self.assertEqual(digest, hashlib.sha256(engine.canonical_json(manifest)).hexdigest())

    def test_refused_manifest_says_so(self):
        steps = engine.run_preset(UNSAFE_PRESETS[0])['rollback_manifest']['rollback_steps']
        self.assertIn('do not apply', steps[1])


class YamlSubset(unittest.TestCase):
    def test_active_biamp_dual_sub(self):
        value = engine.load_config(ACTIVE)
        self.assertEqual(value['devices']['samplerate'], 48000)
        self.assertEqual(value['devices']['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')
        self.assertEqual(value['filters']['sub_1_peq_1']['parameters'],
                         {'type': 'Peaking', 'freq': 38, 'q': 5.0, 'gain': -4.0})
        self.assertIs(value['filters']['output_limiter']['parameters']['soft_clip'], True)
        mixer = value['mixers']['stereo_to_biamp_dual_sub']
        self.assertEqual(mixer['labels'][4:], ['sub_1', 'sub_2'])
        self.assertEqual(mixer['mapping'][5], {'dest': 5, 'sources': [{'channel': 0, 'gain': -6.02},
                                                                      {'channel': 1, 'gain': -6.02}]})
        self.assertEqual(len(value['pipeline']), 7)
        self.assertEqual(value['pipeline'][5]['channels'], [4])

    def test_every_example_profile_is_safe_against_itself(self):
        paths = sorted(PROFILES.glob('*.yml'))
        self.assertGreaterEqual(len(paths), 3)
        for path in paths:
            options = ACTIVE_OPTIONS if path == ACTIVE else {}
            with self.subTest(path.name):
                self.assertEqual(engine.compare_profiles(path, path, **options)['verdict'], engine.SAFE)

    def test_scalars(self):
        value = engine.parse_yaml('a: -6.02\nb: 1.0e-3\nc: true\nd: null\ne: ~\nf:\ng: "x # y"  # note\n'
                                  "h: 'it''s'\ni: hw:0,0\nj: +5\nk: 1e3\nl: no\nm: a#b\nn: 'true'\no: \"\\u0041\"\n")
        self.assertEqual(value, {'a': -6.02, 'b': 0.001, 'c': True, 'd': None, 'e': None, 'f': None, 'g': 'x # y',
                                 'h': "it's", 'i': 'hw:0,0', 'j': 5, 'k': 1000.0, 'l': 'no', 'm': 'a#b', 'n': 'true',
                                 'o': 'A'})
        self.assertIs(type(value['j']), int)

    def test_collections(self):
        text = ('---\nlist:\n- dest: 0\n  sources:\n    - channel: 0\n      gain: -3\n    - {channel: 1, gain: -3.5}\n'
                '- dest: 1\nempty: []\nnone: {}\nflow: [0, 1,\n  2]  # over two lines\n'
                '"key": {"a":"b", c: [x, "y, z"]}\n')
        self.assertEqual(engine.parse_yaml(text), {
            'list': [{'dest': 0, 'sources': [{'channel': 0, 'gain': -3}, {'channel': 1, 'gain': -3.5}]}, {'dest': 1}],
            'empty': [], 'none': {}, 'flow': [0, 1, 2], 'key': {'a': 'b', 'c': ['x', 'y, z']}})

    def test_refused(self):
        for text in ('', '# only a comment', 'a: 1\na: 2', 'a: [1, 2', 'a: {b: 1', 'a: &x 1', 'a: *x', 'a: !t 1',
                     'a: |\n  x', 'a: "x', '\ta: 1', 'a: 1\n---\nb: 2', 'a: 1\n   b: 2', 'a: b: c', 'a: 0x10',
                     'a: .inf', 'a: .nan', '<<: 1', 'a: [1] 2', 'a: {b: 1, b: 2}', 'a: 1\nb'):
            with self.subTest(text), self.assertRaises(engine.DspProfileSafetyDiffError):
                engine.parse_yaml(text)

    def test_damaged_text_never_crashes(self):
        source, dice = ACTIVE.read_text()[1200:], random.Random(1)
        for _ in range(300):
            start = dice.randrange(len(source) - 300)
            letters = list(source[start:start + 300])
            for _ in range(4):
                letters[dice.randrange(300)] = dice.choice('[]{}:,-#\'" \n&\\')
            try:
                engine.parse_yaml(''.join(letters))
            except engine.DspProfileSafetyDiffError:
                pass

    def test_deep_nesting(self):
        with self.assertRaises(engine.DspProfileSafetyDiffError):
            engine.parse_yaml('a: ' + '[' * 50_000 + ']' * 50_000)


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name, data):
        path = self.folder / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def test_json_and_wrapped_config(self):
        plain = self.write('a.json', json.dumps(config()))
        wrapped = self.write('b.yml', json.dumps({'config': config()}))
        self.assertEqual(engine.load_config(plain), engine.load_config(wrapped))
        self.assertEqual(engine.compare_profiles(plain, wrapped)['verdict'], engine.SAFE)

    def test_unusable_files(self):
        for name, data in (('a.yml', b'\xff\xfe'), ('b.json', '{'), ('c.yml', '- 1'), ('d.json', '{"a": 1, "a": 2}'),
                           ('e.json', '{"a": NaN}'), ('f.json', '{"a": 1' + '0' * 400 + '}'), ('g.yml', 'a: 1e999')):
            with self.subTest(name), self.assertRaises(engine.DspProfileSafetyDiffError):
                engine.load_config(self.write(name, data))
        for path in (self.folder, self.folder / 'missing.yml'):
            with self.assertRaises(engine.DspProfileSafetyDiffError) as caught:
                engine.load_config(path)
            self.assertEqual(caught.exception.code, 'file_unreadable')

    def test_unusable_values(self):
        for value in (None, 1, [], {1: 2}, {'a': math.inf}, {'a': object()}):
            with self.subTest(value), self.assertRaises(engine.DspProfileSafetyDiffError):
                engine.load_config(value)


class CommandLine(unittest.TestCase):
    def test_exit_codes_of_the_presets(self):
        for name in engine.PRESETS:
            result = cli('preset', name, '--json')
            report = json.loads(result.stdout)
            with self.subTest(name):
                self.assertEqual(result.returncode, 2 if name in UNSAFE_PRESETS else 0)
                self.assertEqual(report, json.loads(json.dumps(engine.run_preset(name))))
                self.assertEqual(result.stderr, '')

    def test_presets_list(self):
        rows = json.loads(cli('presets', '--json').stdout)['presets']
        self.assertEqual([row['name'] for row in rows], list(engine.PRESETS))
        text = cli('presets')
        self.assertEqual((text.returncode, len(text.stdout.splitlines())), (0, len(engine.PRESETS)))

    def test_unknown_preset(self):
        result = cli('preset', 'nope', '--json')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'unknown_preset')

    def test_errors_are_json_on_stderr_without_json(self):
        result = cli('compare', 'missing-a.yml', 'missing-b.yml')
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertEqual(json.loads(result.stderr)['error']['code'], 'file_unreadable')

    def test_bad_option(self):
        for extra in (['--speaker-mode', 'quad'], ['--tweeter-channel', 'x'], ['--port-tuning-hz', 'nan'], ['--what']):
            result = cli('compare', ACTIVE, ACTIVE, '--json', *extra)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(json.loads(result.stdout)['ok'])

    def test_compare_files(self):
        options = ['--speaker-mode', 'biamp', '--tweeter-channel', '0', '1', '--ported-sub-channel', '4',
                   '--ported-sub-channel', '5', '--port-tuning-hz', '28']
        with tempfile.TemporaryDirectory() as folder:
            changed = Path(folder, 'candidate.yml')
            changed.write_text(ACTIVE.read_text().replace('      freq: 2000\n', '      freq: 700\n', 1))
            good = cli('compare', ACTIVE, ACTIVE, *options, '--json')
            bad = cli('compare', ACTIVE, changed, *options, '--json')
        self.assertEqual(good.returncode, 0, good.stdout)
        self.assertEqual(json.loads(good.stdout)['inputs']['ported_sub_channels'], [4, 5])
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(failed(json.loads(bad.stdout)), {'tweeter_highpass_hz'})

    def test_manifest_only(self):
        result = cli('compare', ACTIVE, ACTIVE, '--manifest')
        manifest = json.loads(result.stdout)
        self.assertEqual(manifest['baseline']['sha256'], hashlib.sha256(ACTIVE.read_bytes()).hexdigest())
        both = json.loads(cli('compare', ACTIVE, ACTIVE, '--manifest', '--json').stdout)
        self.assertEqual(both['rollback_manifest'], manifest)

    def test_document_shows_the_real_output(self):
        blocks = re.findall(r'```console\n(.*?)```', DOC.read_text(), re.S)
        self.assertGreaterEqual(len(blocks), 3)
        for block in blocks:
            command, expected = block.split('\n', 1)
            words = shlex.split(command.removeprefix('$ '))
            self.assertEqual(words[:3], ['python3', '-m', MODULE])
            with self.subTest(command):
                self.assertEqual(cli(*words[3:]).stdout, expected)


if __name__ == '__main__':
    unittest.main()
