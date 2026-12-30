"""The stereo imaging engine: physics, judgements, solver, safety bounds, CamillaDSP output, presets and command line.

Synthetic only: nothing here opens a device or a network socket, and all responses are made up. Run it with
PYTHONPATH=. python3 -B tests/stereo_imaging_engine.py.
"""
import ast
import cmath
import contextlib
import copy
import dataclasses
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
from garage_audio import stereo_imaging_engine as si
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = ROOT / 'garage_audio/stereo_imaging_engine.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '1', 'list': [1],
               'huge': 10 ** 400}
STATUS = {'symmetric_studio_clean': 'PASS', 'off_center_workbench_itd_warn': 'WARN',
          'corner_vs_open_bay_ild_warn': 'WARN', 'inverted_polarity_right_fail': 'FAIL',
          'haas_collapse_3ms_warn': 'WARN', 'excessive_delay_fail': 'FAIL', 'positive_trim_boost_fail': 'FAIL',
          'balanced_garage_2_1_recentered': 'PASS'}
CODES = {'symmetric_studio_clean': set(),
         'off_center_workbench_itd_warn': {'HAAS_PRECEDENCE_COLLAPSE_WARN', 'PHANTOM_CENTER_PULL_WARN'},
         'corner_vs_open_bay_ild_warn': {'ASYMMETRIC_BOUNDARY_LOADING_WARN'},
         'inverted_polarity_right_fail': {'LR_POLARITY_INVERTED_FAIL'},
         'haas_collapse_3ms_warn': {'HAAS_PRECEDENCE_COLLAPSE_WARN'},
         'excessive_delay_fail': {'EXCESSIVE_DELAY_FAIL', 'HAAS_PRECEDENCE_COLLAPSE_WARN', 'PHANTOM_CENTER_PULL_WARN',
                                  'ASYMMETRIC_BOUNDARY_LOADING_WARN'},
         'positive_trim_boost_fail': {'POSITIVE_GAIN_FAIL'}, 'balanced_garage_2_1_recentered': set()}
REFUSED = ('excessive_delay_fail', 'positive_trim_boost_fail')
SAFE = tuple(name for name in STATUS if name not in REFUSED)
FREQS = tuple(round(1000 * 2 ** (step / 6), 3) for step in range(-26, 27))
SCALARS = ('t_left_ms', 't_right_ms', 'speed_of_sound_mps', 'half_angle_deg', 'sample_rate_hz', 'limiter_dbfs',
           'sweep_ceiling_dbfs', 'identify_ceiling_dbfs', 'play_cap_minutes', 'left_trim_db', 'right_trim_db',
           'left_delay_ms', 'right_delay_ms')
HOST = re.compile(r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.local\b|://|\b([0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b', re.I)


def flat(arrival=5.0, level=80.0, turn=0.0, band=None, extra=0.0, freqs=FREQS):
    """A flat response with a time of flight; ``turn`` deg and ``extra`` dB apply inside ``band`` or everywhere."""
    points = []
    for freq in freqs:
        inside = band is None or band[0] <= freq <= band[1]
        phase = -0.36 * freq * arrival + (turn if inside else 0.0)
        points.append((freq, level + (extra if inside else 0.0), math.remainder(phase, 360.0)))
    return points


def pair(t_left=5.0, t_right=5.0, left=None, right=None, **values):
    return {'t_left_ms': t_left, 't_right_ms': t_right, 'left_response': flat(t_left, **(left or {})),
            'right_response': flat(t_right, **(right or {})), **values}


def analyze(*args, **values):
    return si.analyze_stereo_imaging(**pair(*args, **values))


def solve(*args, **values):
    return si.solve_stereo_recenter(**pair(*args, **values))


def codes(findings):
    return {item.code for item in findings if item.severity != 'INFO'}


def error_of(metrics):
    return sum(item.ild_db ** 2 for item in metrics.bands)


class Case(unittest.TestCase):
    def refused(self, name, function, *args, **kwargs):
        with self.assertRaises(si.StereoImagingError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertTrue(str(caught.exception).startswith(name), str(caught.exception))
        self.assertNotIn('\n', str(caught.exception))
        return caught.exception


def generate(case, prefix, table, check):
    """One test method for each entry of ``table``: {name: arguments}."""
    for name, args in table.items():
        def test(self, args=args):
            check(self, *args)
        name = f'test_{prefix}_' + re.sub(r'\W+', '_', str(name).replace('-', 'minus_').replace('.', 'p'))
        assert not hasattr(case, name), name
        setattr(case, name, test)


# ---- physics -------------------------------------------------------------------------------------
class LevelTests(Case):
    def test_there_are_25_bands_from_63_hz_to_16_khz(self):
        self.assertEqual((len(si.BANDS_HZ), si.BANDS_HZ[0], si.BANDS_HZ[-1]), (25, 63.0, 16000.0))
        for name, exact in zip(si.BANDS_HZ, si.CENTRES_HZ):
            self.assertAlmostEqual(name / exact, 1, delta=0.013)

    def test_the_vocal_and_boundary_bands(self):
        self.assertEqual((si.BANDS_HZ[si.VOCAL_BANDS][0], si.BANDS_HZ[si.VOCAL_BANDS][-1]), (315.0, 2500.0))
        self.assertEqual((si.BANDS_HZ[si.BOUNDARY_BANDS][0], si.BANDS_HZ[si.BOUNDARY_BANDS][-1]), (63.0, 250.0))

    def test_the_sign_is_left_minus_right(self):
        self.assertAlmostEqual(analyze(left={'level': 83}, right={'level': 80}).metrics.broadband_ild_db, 3)
        self.assertAlmostEqual(analyze(left={'level': 80}, right={'level': 83}).metrics.broadband_ild_db, -3)

    def test_a_sloped_response_interpolates_in_log_frequency(self):
        slope = [(freq, 80 + 6 * math.log2(freq / 1000), phase) for freq, _, phase in flat()]
        metrics = si.analyze_stereo_imaging(**{**pair(), 'left_response': slope}).metrics
        for item, centre in zip(metrics.bands[1:-1], si.CENTRES_HZ[1:-1]):
            self.assertAlmostEqual(item.ild_db, 6 * math.log2(centre / 1000), delta=0.08)

    def test_sparse_and_dense_responses_agree(self):
        coarse = [1000 * 2 ** step for step in range(-4, 5)]
        metrics = si.analyze_stereo_imaging(**{**pair(), 'left_response': flat(freqs=coarse)}).metrics
        self.assertAlmostEqual(metrics.broadband_ild_db, 0, places=6)
        self.assertAlmostEqual(metrics.coherence_aligned['broadband'], 1, places=6)

    def test_a_response_of_nominal_octaves_is_enough(self):
        nominal = (63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
        report = si.analyze_stereo_imaging(**{**pair(), 'left_response': flat(freqs=nominal)})
        self.assertEqual(report.status, 'PASS')

    def test_vocal_mean_and_max(self):
        metrics = analyze(left={'band': (900, 1130), 'extra': 6}).metrics
        self.assertGreater(metrics.vocal_max_abs_ild_db, 4)
        self.assertLess(metrics.vocal_mean_abs_ild_db, 1.5)

    def test_boundary_mean_and_max(self):
        metrics = analyze(left={'band': (90, 112), 'extra': 6}).metrics
        self.assertGreater(metrics.boundary_max_abs_ild_db, metrics.boundary_mean_abs_ild_db)

    def test_opposite_differences_do_not_hide_each_other(self):
        left = [(freq, 83 if freq < 950 else 77, phase) for freq, _, phase in flat()]
        metrics = si.analyze_stereo_imaging(**{**pair(), 'left_response': left}).metrics
        self.assertLess(abs(metrics.vocal_ild_db), 0.6)
        self.assertGreater(metrics.vocal_mean_abs_ild_db, 2.5)

    def test_stated_peq_and_trim_count(self):
        metrics = analyze(left_trim_db=-2.0, right_peq=[[1000, 1.5, -6]]).metrics
        self.assertAlmostEqual(metrics.bands[0].ild_db, -2, delta=0.1)
        self.assertAlmostEqual(metrics.bands[12].ild_db, 4, delta=0.3)


def _uniform(self, offset):
    metrics = analyze(left={'level': 80 + offset}).metrics
    for item in metrics.bands:
        self.assertAlmostEqual(item.ild_db, offset, places=6)
    self.assertAlmostEqual(metrics.vocal_ild_db, offset, places=6)
    self.assertAlmostEqual(metrics.boundary_max_abs_ild_db, abs(offset), places=6)


def _one_band(self, index):
    centre = si.CENTRES_HZ[index]
    dense = [20 * 2 ** (step / 24) for step in range(241)]
    left = flat(freqs=dense, band=(centre / 1.1225, centre * 1.1225), extra=5)
    found = si.analyze_stereo_imaging(**{**pair(), 'left_response': left}).metrics.bands
    self.assertEqual(max(range(25), key=lambda at: found[at].ild_db), index)
    self.assertGreater(found[index].ild_db, 4)


generate(LevelTests, 'uniform_offset', {value: (value,) for value in (-12, -3, -0.5, 0, 0.25, 1, 6, 20)}, _uniform)
generate(LevelTests, 'only_band', {f'{band:g}_hz': (index,) for index, band in enumerate(si.BANDS_HZ)}, _one_band)


class TimeTests(Case):
    def test_the_first_arrival(self):
        self.assertEqual(analyze(5, 6).metrics.first_arrival, 'left')
        self.assertEqual(analyze(6, 5).metrics.first_arrival, 'right')
        self.assertEqual(analyze(5, 5).metrics.first_arrival, 'both')

    def test_delay_settings_count(self):
        metrics = analyze(5, 6, left_delay_ms=0.25, right_delay_ms=1.0).metrics
        self.assertAlmostEqual(metrics.itd_ms, 1.75)

    def test_the_required_delay_ignores_the_settings(self):
        self.assertAlmostEqual(analyze(5, 6, left_delay_ms=1.0).required_delay_ms, 1.0)


def _itd(self, left, right, rate):
    metrics = analyze(left, right, sample_rate_hz=rate).metrics
    self.assertAlmostEqual(metrics.itd_ms, right - left, places=6)
    self.assertAlmostEqual(metrics.abs_itd_ms, abs(right - left), places=6)
    self.assertAlmostEqual(metrics.itd_samples, (right - left) * rate / 1000, places=3)
    self.assertAlmostEqual(si.itd_samples(right - left, rate), (right - left) * rate / 1000)


generate(TimeTests, 'itd', {f'{left}_{right}_{rate}': (left, right, rate) for left, right in (
    (5, 5), (5, 5.5), (5.5, 5), (0, 3), (12.3, 1.1)) for rate in (44100, 48000, 96000)}, _itd)


class GeometryTests(Case):
    def test_an_equilateral_triangle(self):
        found = si.geometry_from_positions((-1, 0, 1), (1, 0, 1), (0, -math.sqrt(3), 1))
        self.assertAlmostEqual(found.itd_ms, 0)
        self.assertAlmostEqual(found.half_angle_deg, 30)
        self.assertAlmostEqual(found.left_azimuth_deg, 30)
        self.assertAlmostEqual(found.right_azimuth_deg, -30)
        self.assertAlmostEqual(found.t_left_ms, 2 / 343 * 1000)

    def test_height_counts_for_the_distance_but_not_for_the_angle(self):
        low = si.geometry_from_positions((-1, 0, 1), (1, 0, 1), (0, -2, 1))
        high = si.geometry_from_positions((-1, 0, 3), (1, 0, 3), (0, -2, 1))
        self.assertAlmostEqual(low.half_angle_deg, high.half_angle_deg)
        self.assertAlmostEqual(high.left_distance_m, 3)

    def test_only_one_raised_speaker(self):
        found = si.geometry_from_positions((-1, 0, 1), (1, 0, 2.5), (0, -2, 1))
        self.assertAlmostEqual(found.itd_ms, (math.sqrt(7.25) - math.sqrt(5)) / 343 * 1000, places=6)

    def test_it_does_not_matter_which_way_the_axes_point(self):
        first = si.geometry_from_positions((-1, 0, 1), (1.2, 0, 1), (0.3, -2, 1))
        turned = si.geometry_from_positions((0, 1, 1), (0, -1.2, 1), (2, -0.3, 1))
        mirrored = si.geometry_from_positions((1, 0, 1), (-1.2, 0, 1), (-0.3, -2, 1))
        for other in (turned, mirrored):
            self.assertAlmostEqual(first.itd_ms, other.itd_ms)
            self.assertAlmostEqual(first.left_azimuth_deg, other.left_azimuth_deg)
            self.assertAlmostEqual(first.right_azimuth_deg, other.right_azimuth_deg)

    def test_slower_sound_arrives_later(self):
        args = (-1, 0, 1), (1, 0, 1), (0.5, -2, 1)
        self.assertGreater(abs(si.geometry_from_positions(*args, 331).itd_ms),
                           abs(si.geometry_from_positions(*args, 350).itd_ms))

    def test_a_seat_between_the_speakers(self):
        self.assertAlmostEqual(si.geometry_from_positions((-1, 0, 1), (1, 0, 1), (0.3, 0, 1)).half_angle_deg, 90)

    def test_a_seat_in_line_with_the_speakers(self):
        self.refused('listener_pos_m:', si.geometry_from_positions, (1, 0, 1), (2, 0, 1), (0, 0, 1))

    def test_a_seat_in_the_middle_or_in_a_speaker(self):
        for seat in ((0, 0, 1), (1, 0, 1), (-1, 0, 2)):
            self.refused('listener_pos_m:', si.geometry_from_positions, (-1, 0, 1), (1, 0, 1), seat)

    def test_speakers_at_the_same_place(self):
        self.refused('listener_pos_m:', si.geometry_from_positions, (1, 0, 1), (1, 0, 1), (0, -2, 1))

    def test_positions_in_an_analysis(self):
        report = si.analyze_stereo_imaging('off_center_workbench_itd_warn')
        self.assertEqual((report.geometry.source, report.metrics.first_arrival), ('positions', 'left'))
        self.assertEqual(report.metrics.phantom.half_angle_deg, report.geometry.half_angle_deg)

    def test_times_in_an_analysis(self):
        found = analyze(half_angle_deg=22.5).geometry
        self.assertEqual((found.source, found.half_angle_deg, found.left_distance_m), ('arrival_times', 22.5, None))

    def test_times_and_positions_exclude_each_other(self):
        self.refused('t_left_ms: give either', analyze, left_pos_m=[0, 0, 0])

    def test_one_time_is_not_enough(self):
        self.assertEqual(self.refused('t_left_ms: needs', analyze, t_right_ms=None).code, 'missing_field')

    def test_two_positions_are_not_enough(self):
        self.refused('t_left_ms: needs', analyze, t_left_ms=None, t_right_ms=None, left_pos_m=[0, 0, 0],
                     right_pos_m=[1, 0, 0])

    def test_the_angle_follows_from_the_positions(self):
        self.refused('half_angle_deg:', si.analyze_stereo_imaging, 'symmetric_studio_clean', half_angle_deg=30.0)

    def test_times_replace_the_positions_of_a_preset(self):
        report = si.analyze_stereo_imaging('symmetric_studio_clean', t_left_ms=5, t_right_ms=5)
        self.assertEqual(report.geometry.source, 'arrival_times')


def _bad_position(self, name, value):
    self.refused(name, si.geometry_from_positions, **{
        'left_pos_m': (-1, 0, 1), 'right_pos_m': (1, 0, 1), 'listener_pos_m': (0, -2, 1), name: value})


generate(GeometryTests, 'refuses', {f'{name}_{kind}': (name, (0.5, value, 1) if kind != 'short' else (1, 2))
                                    for name in ('left_pos_m', 'right_pos_m', 'listener_pos_m')
                                    for kind, value in {**NOT_NUMBERS, 'far': 101, 'short': 0}.items()}, _bad_position)


class PhaseTests(Case):
    def test_in_phase(self):
        metrics = analyze().metrics
        for name in si.RANGES_HZ:
            self.assertAlmostEqual(metrics.coherence_aligned[name], 1)
            self.assertAlmostEqual(metrics.coherence_raw[name], 1)

    def test_a_delay_alone_is_no_inversion(self):
        metrics = analyze(5, 8).metrics
        self.assertAlmostEqual(metrics.coherence_aligned['broadband'], 1)
        self.assertLess(abs(metrics.coherence_raw['broadband']), 0.3)

    def test_raw_phase_of_a_short_delay(self):
        """Half a period at 1 kHz: the voices are out of phase there, and the bass is not."""
        raw = analyze(5, 5.5).metrics.coherence_raw
        self.assertGreater(raw['bass'], 0.8)
        self.assertLess(raw['vocal'], 0.1)

    def test_inverted_with_a_delay(self):
        metrics = analyze(5, 8, right={'turn': 180}).metrics
        self.assertAlmostEqual(metrics.coherence_aligned['broadband'], -1)
        self.assertAlmostEqual(metrics.median_phase_deg['broadband'], 180, places=4)

    def test_phase_relative_to_each_arrival(self):
        values = {**pair(5, 8), 'left_response': flat(0), 'right_response': flat(0), 'phase_reference': 'arrival'}
        metrics = si.analyze_stereo_imaging(**values).metrics
        expected = analyze(5, 8).metrics
        self.assertAlmostEqual(metrics.coherence_aligned['broadband'], 1)
        self.assertAlmostEqual(metrics.coherence_raw['broadband'], expected.coherence_raw['broadband'], places=6)

    def test_the_phase_reference_matters(self):
        values = {**pair(5, 8), 'left_response': flat(0), 'right_response': flat(0)}
        self.assertLess(si.analyze_stereo_imaging(**values).metrics.coherence_aligned['broadband'], 0.5)

    def test_unwrapped_phase_is_the_same(self):
        left = [(freq, 80.0, -0.36 * freq * 5) for freq in FREQS]
        metrics = si.analyze_stereo_imaging(**{**pair(), 'left_response': left}).metrics
        self.assertAlmostEqual(metrics.coherence_aligned['broadband'], 1)

    def test_two_inversions_cancel(self):
        metrics = analyze(left_inverted=True, right_inverted=True).metrics
        self.assertAlmostEqual(metrics.coherence_aligned['broadband'], 1)

    def test_a_stated_inversion_counts(self):
        for name in ('left_inverted', 'right_inverted'):
            self.assertAlmostEqual(analyze(**{name: True}).metrics.coherence_aligned['broadband'], -1)

    def test_only_the_treble_is_inverted(self):
        same = analyze(right={'turn': 180, 'band': (3000, 20000)}).metrics.coherence_aligned
        self.assertLess(same['treble'], -0.9)
        self.assertGreater(same['vocal_bass'], 0.9)

    def test_phase_coherence_refuses(self):
        for value in ([], None, 'text', 5, [NAN], [True]):
            self.refused('delta', si.phase_coherence, value)

    def test_phase_coherence_of_a_mix(self):
        self.assertAlmostEqual(si.phase_coherence([0, 180]), 0)
        self.assertAlmostEqual(si.phase_coherence([0, 60]), 0.75)


def _constant_phase(self, turn):
    metrics = analyze(5, 6.2, right={'turn': turn}).metrics
    for name in si.RANGES_HZ:
        self.assertAlmostEqual(metrics.coherence_aligned[name], math.cos(math.radians(turn)), places=6)
        self.assertAlmostEqual(metrics.median_phase_deg[name], abs(turn), places=4)


def _wrap(self, angle, wanted):
    self.assertAlmostEqual(si.wrap_deg(angle), wanted)


generate(PhaseTests, 'constant', {value: (value,) for value in (-179, -90, -45, 30, 60, 90, 120, 135, 150, 180)},
         _constant_phase)
generate(PhaseTests, 'wrap', {angle: (angle, wanted) for angle, wanted in (
    (0, 0), (180, 180), (-180, 180), (181, -179), (-181, 179), (360, 0), (540, 180), (-540, 180), (725, 5))}, _wrap)


class PhantomTests(Case):
    def test_nothing(self):
        found = si.phantom_pull(0, 0)
        self.assertEqual((found.pull_deg, found.magnitude_deg, found.direction), (0, 0, 'center'))

    def test_mirrored(self):
        for itd, ild in ((0.3, 0), (0, 4), (0.2, 3), (0.5, -2), (0.1, -5)):
            self.assertAlmostEqual(si.phantom_pull(itd, ild).pull_deg, -si.phantom_pull(-itd, -ild).pull_deg)

    def test_more_time_never_pulls_less(self):
        found = [si.phantom_pull(step / 100, 0).pull_deg for step in range(200)]
        self.assertEqual(found, sorted(found))

    def test_more_level_never_pulls_less(self):
        for itd in (-0.6, 0, 0.4):
            found = [si.phantom_pull(itd, step / 4).pull_deg for step in range(-100, 100)]
            self.assertEqual(found, sorted(found))

    def test_both_cues_add_up(self):
        both = si.phantom_pull(0.2, 3)
        self.assertAlmostEqual(both.pull_deg, both.itd_alone_deg + both.ild_alone_deg, places=5)

    def test_trading_time_for_level(self):
        """8 dB take back 1 ms."""
        self.assertAlmostEqual(si.phantom_pull(1.0, -8.0).pull_deg, 0)
        self.assertGreater(si.phantom_pull(1.0, -7.9).pull_deg, 0)
        self.assertLess(si.phantom_pull(1.0, -8.1).pull_deg, 0)

    def test_the_precedence_effect_wins_over_a_few_db(self):
        self.assertAlmostEqual(si.phantom_pull(3.0, -4.0).pull_deg, 30)

    def test_the_vocal_ild_is_used(self):
        report = analyze(left={'band': (3500, 20000), 'extra': 9})
        self.assertAlmostEqual(report.metrics.phantom.pull_deg, 0, delta=0.5)


def _pull(self, itd, ild, wanted):
    found = si.phantom_pull(itd, ild, 30)
    self.assertAlmostEqual(found.pull_deg, wanted, places=4)
    self.assertEqual(found.direction, 'left' if wanted > 0 else 'right')


def _clamped(self, half):
    for itd in (-50, -1, 1, 50):
        for ild in (-40, 0, 40):
            self.assertLessEqual(si.phantom_pull(itd, ild, half).magnitude_deg, half + 1e-6)
    self.assertAlmostEqual(si.phantom_pull(50, 40, half).pull_deg, half, places=5)


ROOT_HALF = math.sqrt(0.5)
generate(PhantomTests, 'law', {f'{itd}_ms_{ild}_db': (itd, ild, wanted) for itd, ild, wanted in (
    (1.0, 0, 30), (-1.0, 0, -30), (0.5, 0, 30 * ROOT_HALF), (-0.5, 0, -30 * ROOT_HALF), (0, 16.5, 30),
    (0, -16.5, -30), (0, 8.25, 30 * ROOT_HALF), (2.0, 0, 30), (0, 25, 30), (0.8, 10, 30))}, _pull)
generate(PhantomTests, 'clamped_to', {half: (half,) for half in (5, 15, 22.5, 30, 45, 90)}, _clamped)


class PeakingTests(Case):
    def test_the_centre_has_the_gain(self):
        for gain in (-12, -3, 0):
            self.assertAlmostEqual(20 * math.log10(abs(si.peaking_response(1000, 2, gain, 1000))), gain)

    def test_a_cut_never_boosts(self):
        for freq in FREQS:
            self.assertLessEqual(abs(si.peaking_response(500, 1.5, -9, freq)), 1 + 1e-12)

    def test_it_agrees_with_the_linter(self):
        """The same filter, calculated by the other module."""
        config = si.build_camilladsp_config(si.ChannelChain(peq=((800, 2.5, -7),)), si.ChannelChain())
        points = [50.0, 500.0, 800.0, 1000.0, 9000.0]
        found = analyze_chain_response(config, frequencies_hz=points)['channels'][0]
        for freq, level, phase in zip(points, found['magnitude_db'], found['phase_deg']):
            mine = si.peaking_response(800, 2.5, -7, freq)
            self.assertAlmostEqual(20 * math.log10(abs(mine)), level, places=3)
            self.assertAlmostEqual(math.degrees(cmath.phase(mine)), phase, places=3)


# ---- judgements ----------------------------------------------------------------------------------
class DefectTests(Case):
    def test_a_clean_pair(self):
        report = analyze()
        self.assertEqual((report.status, report.ok, [item.code for item in report.findings]),
                         ('PASS', True, ['STEREO_IMAGE_OK_INFO']))

    def test_every_finding_is_structured(self):
        for name in STATUS:
            for item in si.analyze_stereo_imaging(name).findings:
                self.assertIn(item.severity, ('INFO', 'WARN', 'FAIL'))
                self.assertTrue(item.code.endswith('_' + item.severity), item.code)
                self.assertTrue(item.message and item.metric)
                if item.severity != 'INFO':
                    self.assertTrue(item.recommendation)
                    self.assertIsNotNone(item.threshold)

    def test_treble_alone_is_information(self):
        report = analyze(right={'turn': 180, 'band': (3000, 20000)})
        self.assertEqual(report.status, 'PASS')
        self.assertIn('LOW_PHASE_COHERENCE_INFO', {item.code for item in report.findings})

    def test_bass_and_voices_inverted_but_not_the_treble(self):
        report = analyze(right={'turn': 180, 'band': (20, 3000)})
        self.assertEqual(codes(report.findings), {'LR_POLARITY_INVERTED_FAIL'})
        # The mean over everything is not low enough here, so the finding has to name what was.
        self.assertGreater(report.metrics.coherence_aligned['broadband'], -0.5)
        self.assertEqual((report.findings[0].metric, report.findings[0].threshold), ('median_phase_deg.broadband', 135))
        self.assertGreaterEqual(report.findings[0].value, 135)

    def test_only_bass_and_voices_show_it(self):
        report = analyze(right={'turn': 125, 'band': (20, 3000)})
        self.assertEqual(report.findings[0].metric, 'coherence_aligned.vocal_bass')

    def test_the_level_of_the_whole_speaker_is_mentioned(self):
        found = {item.code: item for item in analyze(left={'level': 84}).findings}
        self.assertIn('level of the whole speaker', found['ASYMMETRIC_BOUNDARY_LOADING_WARN'].message)

    def test_the_louder_side_is_named(self):
        for side in ('left', 'right'):
            text = analyze(**{side: {'level': 82}}).findings[0].message
            self.assertIn(f'louder on the {side}', text)

    def test_the_worst_severity_wins(self):
        self.assertEqual(analyze(5, 7, right={'turn': 180}).status, 'FAIL')


def _threshold(self, values, code, expected):
    self.assertEqual(code in codes(analyze(**values).findings), expected)


HAAS, PULL, WALL, FLIP = ('HAAS_PRECEDENCE_COLLAPSE_WARN', 'PHANTOM_CENTER_PULL_WARN',
                          'ASYMMETRIC_BOUNDARY_LOADING_WARN', 'LR_POLARITY_INVERTED_FAIL')
generate(DefectTests, 'haas', {f'{value}_ms': ({'t_right': 5 + value}, HAAS, abs(value) > 1) for value in (
    -3, -1.01, -1.0, -0.99, 0, 0.5, 0.99, 1.0, 1.01, 3, 19.99)}, _threshold)
generate(DefectTests, 'vocal_pull', {f'{value}_db': (
    {'left': {'level': 80 + value}}, PULL, abs(value) > 1.5) for value in (
    -4, -1.51, -1.5, -1.49, 0, 1.0, 1.49, 1.5, 1.51, 4)}, _threshold)
generate(DefectTests, 'boundary', {f'{value}_db': (
    {'left': {'band': (20, 300), 'extra': value}}, WALL, abs(value) > 3) for value in (
    -8, -3.01, -3.0, -2.99, 0, 1.5, 2.99, 3.0, 3.01, 8)}, _threshold)
generate(DefectTests, 'polarity', {f'{value}_deg': (
    {'right': {'turn': value}, 't_right': 5.7}, FLIP, abs(value) > 120) for value in (
    -180, -135, -121, -119, -90, 0, 45, 90, 119, 121, 134, 136, 180)}, _threshold)


class PresetTests(Case):
    def test_the_names(self):
        self.assertEqual({name: item['expected_status'] for name, item in si.list_presets().items()}, STATUS)

    def test_inputs_are_a_copy(self):
        si.preset_inputs('symmetric_studio_clean').clear()
        self.assertTrue(si.preset_inputs('symmetric_studio_clean'))

    def test_unknown_names(self):
        for value in ('unknown', '', 'SYMMETRIC_STUDIO_CLEAN', 5, True, [], {}):
            self.refused('preset:', si.analyze_stereo_imaging, value)
            self.refused('preset:', si.solve_stereo_recenter, value)

    def test_values_replace_those_of_a_preset(self):
        self.assertEqual(si.analyze_stereo_imaging('haas_collapse_3ms_warn', limiter_dbfs=-3).setup.limiter_dbfs, -3)


def _preset_verdict(self, name):
    report = si.analyze_stereo_imaging(name)
    self.assertEqual((report.status, codes(report.findings)), (STATUS[name], CODES[name]))


def _preset_json(self, name):
    for result in (si.analyze_stereo_imaging(name), si.solve_stereo_recenter(name)):
        found = result.to_dict()
        self.assertEqual(json.loads(json.dumps(found, allow_nan=False)), found)
        self.assertEqual((found['applied'], found['live_sound_changed'], found['preset']), (False, False, name))


def _preset_inputs_again(self, name):
    report = si.analyze_stereo_imaging(name)
    again = si.analyze_stereo_imaging(**report.to_dict()['inputs'])
    self.assertEqual((again.metrics, again.findings), (report.metrics, report.findings))


def _preset_solution(self, name):
    solution = si.solve_stereo_recenter(name)
    self.assertEqual(solution.refused, name in REFUSED)
    self.assertEqual(solution.status, 'FAIL' if name in REFUSED else 'PASS')


for _check in (_preset_verdict, _preset_json, _preset_inputs_again, _preset_solution):
    generate(PresetTests, _check.__name__[1:], {name: (name,) for name in STATUS}, _check)


# ---- solver --------------------------------------------------------------------------------------
class SolverTests(Case):
    def test_a_perfect_pair_needs_nothing(self):
        found = solve()
        self.assertEqual((found.left, found.right), (si.ChannelChain(), si.ChannelChain()))
        self.assertEqual((found.delayed_channel, found.trimmed_channel, found.polarity_changed, found.added_peq_count),
                         (None, None, None, 0))

    def test_the_right_channel_is_inverted(self):
        found = solve(right={'turn': 180})
        self.assertEqual((found.left.inverted, found.right.inverted, found.polarity_changed), (False, True, 'right'))
        self.assertGreater(found.after.coherence_raw['broadband'], 0.99)

    def test_a_stated_inversion_is_taken_back(self):
        for side in ('left', 'right'):
            found = solve(**{f'{side}_inverted': True})
            self.assertEqual((found.left.inverted, found.right.inverted, found.polarity_changed), (False, False, side))

    def test_a_needed_inversion_stays(self):
        found = solve(right={'turn': 180}, right_inverted=True)
        self.assertEqual((found.right.inverted, found.polarity_changed), (True, None))

    def test_no_inversion_for_a_delay(self):
        self.assertIsNone(solve(5, 5.5).polarity_changed)

    def test_no_inversion_for_treble_alone(self):
        self.assertIsNone(solve(right={'turn': 180, 'band': (3000, 20000)}).polarity_changed)

    def test_everything_at_once(self):
        found = solve(5, 9, left={'level': 84}, right={'turn': 180, 'band': None})
        self.assertEqual((found.status, found.delayed_channel, found.trimmed_channel, found.polarity_changed),
                         ('PASS', 'left', 'left', 'right'))

    def test_a_boundary_peak_needs_no_trim(self):
        found = solve(left={'band': (20, 280), 'extra': 6})
        self.assertEqual((found.left.trim_db, found.right.trim_db, found.right.peq), (0, 0, ()))
        self.assertGreater(len(found.left.peq), 0)
        self.assertLess(found.after.boundary_max_abs_ild_db, 1.5)

    def test_peaks_on_both_sides(self):
        found = solve(left={'band': (90, 180), 'extra': 6}, right={'band': (3500, 7000), 'extra': 6})
        self.assertTrue(all(item.freq_hz < 400 for item in found.left.peq) and found.left.peq)
        self.assertTrue(all(item.freq_hz > 1500 for item in found.right.peq) and found.right.peq)

    def test_no_cut_where_the_channel_was_quieter(self):
        for name in SAFE:
            found = si.solve_stereo_recenter(name)
            ild = {round(centre, 1): item.ild_db for centre, item in zip(si.CENTRES_HZ, found.before.metrics.bands)}
            for sign, side in ((1, found.left), (-1, found.right)):
                for item in side.peq:
                    if item.freq_hz in ild and item not in found.before.setup.right_peq:
                        self.assertGreater(sign * ild[item.freq_hz], 0, (name, item))

    def test_stated_trims_and_filters_stay(self):
        found = solve(left={'level': 83}, left_trim_db=-1.0, right_trim_db=-4.0, right_peq=[[60, 2, -3]],
                      left_peq=[[60, 2, -3]])
        self.assertEqual((found.left.trim_db, found.right.trim_db), (-7.0, -4.0))
        self.assertEqual(found.left.peq, (si.PeqFilter(60, 2, -3),))
        self.assertEqual(found.right.peq, (si.PeqFilter(60, 2, -3),))

    def test_stated_delays_are_solved_anew(self):
        found = solve(5, 7, left_delay_ms=9.0, right_delay_ms=4.0)
        self.assertEqual((found.left.delay_ms, found.right.delay_ms), (2.0, 0.0))

    def test_a_channel_never_has_more_than_16_filters(self):
        full = [[60, 2, -0.01]] * 16
        found = solve(left={'band': (90, 180), 'extra': 8}, left_peq=full, right_peq=full)
        self.assertEqual((found.refused, len(found.left.peq)), (False, 16))
        self.assertEqual(found.status, 'WARN')

    def test_a_dead_speaker_is_not_hidden(self):
        found = solve(left={'level': 100}, right={'level': 50})
        self.assertEqual((found.left.trim_db, found.status), (-24.0, 'WARN'))
        self.assertIn(PULL, codes(found.findings))

    def test_the_prediction_is_that_of_an_analysis_with_the_settings(self):
        values = pair(5, 6.2, left={'band': (90, 180), 'extra': 6}, right={'level': 82})
        found = si.solve_stereo_recenter(**values)
        stated = {f'{side}_{name}': getattr(getattr(found, side), name) for side in ('left', 'right')
                  for name in ('trim_db', 'delay_ms', 'inverted', 'peq')}
        self.assertEqual(si.analyze_stereo_imaging(**values, **stated).metrics, found.after)

    def test_improvement(self):
        found = solve(5, 8, left={'level': 83}).improvement()
        self.assertEqual((found['abs_itd_ms']['before'], found['abs_itd_ms']['after']), (3, 0))
        self.assertGreater(found['r_lr_raw']['after'], found['r_lr_raw']['before'])

    def test_a_correction_that_does_not_verify_is_refused(self):
        with mock.patch.object(si, 'verify_camilladsp_yaml', return_value={'ok': False, 'violations': ['made up']}):
            found = solve()
        self.assertEqual((found.refused, found.camilladsp_yaml, found.left), (True, None, None))
        self.assertIn('UNSAFE_CORRECTION_FAIL', codes(found.findings))


def _delay(self, left, right):
    found = solve(left, right)
    wanted = max(right - left, 0), max(left - right, 0)
    self.assertAlmostEqual(found.left.delay_ms, wanted[0], places=4)
    self.assertAlmostEqual(found.right.delay_ms, wanted[1], places=4)
    self.assertEqual(min(found.left.delay_ms, found.right.delay_ms), 0)
    self.assertEqual(found.delayed_channel, 'left' if right > left else 'right')
    self.assertLess(found.after.abs_itd_ms, 0.0001)
    self.assertGreater(found.after.coherence_raw['broadband'], 0.99)


def _too_far(self, left, right):
    found = solve(left, right)
    self.assertEqual((found.refused, found.ok, found.status), (True, False, 'FAIL'))
    self.assertEqual(codes(found.findings), {'EXCESSIVE_DELAY_FAIL'})
    self.assertEqual((found.left, found.right, found.after, found.camilladsp_yaml, found.improvement()), (None,) * 5)


def _trim(self, offset):
    found = solve(left={'level': 80 + offset})
    self.assertAlmostEqual(found.left.trim_db, min(-offset, 0), places=2)
    self.assertAlmostEqual(found.right.trim_db, min(offset, 0), places=2)
    self.assertEqual(found.trimmed_channel, 'left' if offset > 0 else 'right')
    self.assertEqual(found.added_peq_count, 0)
    self.assertLess(abs(found.after.broadband_ild_db), 0.01)


def _bump(self, side, band, extra):
    found = solve(**{side: {'band': band, 'extra': extra}})
    self.assertFalse(found.refused)
    self.assertLess(error_of(found.after), error_of(found.before.metrics) / 4)
    for chain in (found.left, found.right):
        self.assertLessEqual(chain.trim_db, 0)
        self.assertLessEqual(len(chain.peq), si.MAX_ADDED_PEQ)
        self.assertGreaterEqual(sum(item.gain_db for item in chain.peq), -si.MAX_TOTAL_CUT_DB)
        for item in chain.peq:
            self.assertTrue(-si.MAX_CUT_DB <= item.gain_db < 0 and 1.5 <= item.q <= 6, item)


generate(SolverTests, 'delay', {f'{left}_{right}': (left, right) for left, right in (
    (5, 5.01), (5, 6), (6, 5), (0, 19.99), (0, 20), (20, 0), (25.1, 5.1), (3.3333, 7.7777), (12, 2.5))}, _delay)
generate(SolverTests, 'too_far', {f'{left}_{right}': (left, right) for left, right in (
    (0, 20.001), (20.001, 0), (5, 40), (1000, 1))}, _too_far)
generate(SolverTests, 'trim', {value: (value,) for value in (-20, -6, -1.5, -0.5, 0.5, 2, 7.25, 23)}, _trim)
generate(SolverTests, 'bump', {f'{side}_{low}_{high}_{extra}': (side, (low, high), extra)
                               for side in ('left', 'right') for low, high in ((60, 130), (90, 250), (400, 900),
                                                                              (1200, 3000), (5000, 12000))
                               for extra in (3, 6, 10)}, _bump)


# ---- safety --------------------------------------------------------------------------------------
class SafetyTests(Case):
    def test_the_bounds(self):
        self.assertEqual((si.MAX_GAIN_DB, si.DELAY_MS, si.LIMITER_DBFS, si.MAX_SWEEP_DBFS, si.MAX_IDENTIFY_DBFS,
                          si.PLAY_CAP_MIN), (0.0, (0.0, 20.0), (-12.0, -0.1), -12.0, -20.0, 240.0))

    def test_they_agree_with_the_audio_configuration(self):
        from garage_audio.audio_config import ALIGNMENT_LIMITS
        self.assertEqual(si.DELAY_MS, ALIGNMENT_LIMITS['delay_ms'])
        self.assertEqual(si.MAX_GAIN_DB, ALIGNMENT_LIMITS['trim_db'][1])

    def test_the_defaults(self):
        found = analyze().setup
        self.assertEqual((found.sample_rate_hz, found.limiter_dbfs, found.sweep_ceiling_dbfs,
                          found.identify_ceiling_dbfs, found.play_cap_minutes), (48000, -1, -18, -24, 240))

    def test_assert_cut_only(self):
        self.assertTrue(si.assert_cut_only((0, -3), ((100, 2, -1), (200, 2, 0))))
        for trims, peq in (((0.001,), ()), ((), ((100, 2, 0.001),)), ((-1, 5), ())):
            self.assertEqual(self.refused('gain_db:', si.assert_cut_only, trims, peq).code, 'unsafe_gain')

    def test_building_refuses_what_is_unsafe(self):
        good = si.ChannelChain()
        for chain in (si.ChannelChain(trim_db=0.1), si.ChannelChain(peq=((100, 2, 0.1),)),
                      si.ChannelChain(delay_ms=-0.1), si.ChannelChain(delay_ms=20.1), None, {}):
            for both in ((chain, good), (good, chain)):
                with self.assertRaises(si.StereoImagingError):
                    si.build_camilladsp_config(*both)
        for limiter in (0, -0.09, -12.01, NAN, True):
            self.refused('limiter_dbfs:', si.build_camilladsp_config, good, good, 48000, limiter)

    def test_several_violations_are_all_reported(self):
        report = analyze(5, 30, limiter_dbfs=0, left_trim_db=1, right_delay_ms=-1, play_cap_minutes=300,
                         sweep_ceiling_dbfs=-6, identify_ceiling_dbfs=-6)
        self.assertEqual({item.code for item in report.safety_findings}, si.SAFETY_CODES)


def _bound(self, name, value, code):
    values = pair(**{name: value})
    report, solution = si.analyze_stereo_imaging(**values), si.solve_stereo_recenter(**values)
    self.assertEqual({item.code for item in report.safety_findings}, {code} if code else set())
    self.assertEqual(solution.refused, bool(code))
    if code:
        self.assertEqual((report.status, solution.status, solution.camilladsp_yaml), ('FAIL', 'FAIL', None))
        self.assertEqual(report.safety_findings[0].value, si._tidy(float(value) if not isinstance(value, list)
                                                                   else value[0][2], 9))


_BOUNDS = {
    'limiter_dbfs': ('LIMITER_OUT_OF_BOUNDS_FAIL', (-12.0, -6.0, -0.1), (-12.01, -60.0, -0.09, 0, 3)),
    'sweep_ceiling_dbfs': ('SWEEP_CEILING_FAIL', (-12.0, -40.0), (-11.99, 0)),
    'identify_ceiling_dbfs': ('IDENTIFY_CEILING_FAIL', (-20.0, -60.0), (-19.99, 0)),
    'play_cap_minutes': ('PLAY_CAP_FAIL', (240, 1), (240.01, 1000)),
    'left_trim_db': ('POSITIVE_GAIN_FAIL', (0, -3), (1e-6, 0.1, 12)),
    'right_trim_db': ('POSITIVE_GAIN_FAIL', (0, -3), (1e-6, 0.1, 12)),
    'left_peq': ('POSITIVE_GAIN_FAIL', ([[100, 2, 0]], [[100, 2, -3]]), ([[100, 2, 0.01]], [[100, 2, 6]])),
    'right_peq': ('POSITIVE_GAIN_FAIL', ([[100, 2, 0]], [[100, 2, -3]]), ([[100, 2, 0.01]], [[100, 2, 6]]))}
generate(SafetyTests, 'inside', {f'{name}_{index}': (name, value, None) for name, (_, good, _) in _BOUNDS.items()
                                 for index, value in enumerate(good)}, _bound)
generate(SafetyTests, 'outside', {f'{name}_{index}': (name, value, code) for name, (code, _, bad) in _BOUNDS.items()
                                  for index, value in enumerate(bad)}, _bound)
generate(SafetyTests, 'delay', {f'{side}_{value}': (f'{side}_delay_ms', value, code) for side in ('left', 'right')
                                for value, code in ((0, None), (20, None), (20.01, 'EXCESSIVE_DELAY_FAIL'),
                                                    (500, 'EXCESSIVE_DELAY_FAIL'), (-0.01, 'NEGATIVE_DELAY_FAIL'),
                                                    (-5, 'NEGATIVE_DELAY_FAIL'))}, _bound)


# ---- validation ----------------------------------------------------------------------------------
class ValidationTests(Case):
    def test_unknown_arguments(self):
        self.assertEqual(self.refused('volume:', analyze, volume=5).code, 'unknown_field')

    def test_responses_are_required(self):
        self.assertEqual(self.refused('left_response:', si.analyze_stereo_imaging).code, 'missing_field')

    def test_flags_are_bools(self):
        for name in ('left_inverted', 'right_inverted'):
            for value in (0, 1, 'true', []):
                self.refused(f'{name}:', analyze, **{name: value})

    def test_phase_reference(self):
        for value in ('', 'COMMON', 5, True):
            self.refused('phase_reference:', analyze, phase_reference=value)

    def test_sample_rates(self):
        self.assertEqual(analyze(sample_rate_hz=96000.0).setup.sample_rate_hz, 96000)
        for value in (44099, 384001, 48000.5, 0, -48000):
            self.refused('sample_rate_hz:', analyze, sample_rate_hz=value)

    def test_play_cap_above_zero(self):
        for value in (0, -5):
            self.refused('play_cap_minutes:', analyze, play_cap_minutes=value)

    def test_points_can_be_objects(self):
        names = 'freq_hz', 'spl_db', 'phase_deg'
        values = pair()
        values['left_response'] = [dict(zip(names, point)) for point in values['left_response']]
        self.assertEqual(si.analyze_stereo_imaging(**values).metrics, analyze().metrics)

    def test_peq_is_checked(self):
        for value in ('text', 5, {}, [[100, 2]], [[100, 2, -3, 4]], [5], [[10, 2, -3]], [[100, 0, -3]], [[100, 2, -61]],
                      [{'freq_hz': 100, 'q': 2}], [{'freq_hz': 100, 'q': 2, 'gain_db': -3, 'more': 1}],
                      [[100, 2, -1]] * 17):
            self.refused('left_peq', analyze, left_peq=value)

    def test_everything_is_frozen(self):
        report = analyze()
        for item, name in ((report, 'preset'), (report.setup, 'limiter_dbfs'), (report.metrics, 'itd_ms'),
                           (report.findings[0], 'severity')):
            with self.assertRaises(dataclasses.FrozenInstanceError):
                setattr(item, name, 0)

    def test_error_payload(self):
        self.assertEqual(si.error_payload(si.StereoImagingError('text', 'code')), {'code': 'code', 'message': 'text'})


def _bad_scalar(self, name, value):
    self.refused(f'{name}:', si.analyze_stereo_imaging, **{**pair(), name: value})


def _bad_point(self, side, column, value):
    values = pair()
    point = list(values[side][20])
    point[column] = value
    values[side][20] = point
    self.refused(f'{side}[20]', si.analyze_stereo_imaging, **values)


def _bad_peq(self, column, value):
    item = [100, 2, -3]
    item[column] = value
    self.refused('right_peq[0]', analyze, right_peq=[item])


def _bad_response(self, value):
    for side in ('left_response', 'right_response'):
        self.refused(side, si.analyze_stereo_imaging, **{**pair(), side: value})


generate(ValidationTests, 'scalar', {f'{name}_{kind}': (name, value) for name in SCALARS
                                     for kind, value in NOT_NUMBERS.items()}, _bad_scalar)
generate(ValidationTests, 'point', {f'{side}_{column}_{kind}': (side, column, value)
                                    for side in ('left_response', 'right_response') for column in range(3)
                                    for kind, value in NOT_NUMBERS.items()}, _bad_point)
generate(ValidationTests, 'peq', {f'{column}_{kind}': (column, value) for column in range(3)
                                  for kind, value in NOT_NUMBERS.items()}, _bad_peq)
generate(ValidationTests, 'response', {name: (value,) for name, value in {
    'empty': [], 'one_point': flat()[:1], 'text': 'text', 'number': 5, 'object': {}, 'short_point': [[100, 80]] * 3,
    'long_point': [[100, 80, 0, 1]] * 3, 'point_is_none': [None, None], 'falling': flat()[::-1],
    'repeated': [flat()[0], *flat()], 'starts_too_high': flat(freqs=[freq for freq in FREQS if freq > 70]),
    'ends_too_low': flat(freqs=[freq for freq in FREQS if freq < 15000]),
    'hole': flat(freqs=[freq for freq in FREQS if not 400 < freq < 1000]),
    'negative_frequency': [(-5, 80, 0), *flat()], 'too_long': flat()[:1] * (si.MAX_POINTS + 1),
    'other_names': [{'freq': 1, 'spl': 2, 'phase': 3}] * 3}.items()}, _bad_response)


class InputTests(Case):
    def test_round_trip(self):
        values = si.StereoSetup(**si.preset_inputs('positive_trim_boost_fail')).to_dict()
        self.assertEqual(si.parse_input(json.dumps(values)), values)
        self.assertEqual(si.parse_input(json.dumps(values).encode()), values)

    def test_the_size_limit(self):
        limit = si.MAX_INPUT_BYTES
        self.assertEqual(limit, 1024 * 1024)
        self.assertEqual(si.parse_input(b'{}'.ljust(limit)), {})
        self.assertEqual(self.refused('input: larger', si.parse_input, b'{}'.ljust(limit + 1)).code, 'too_large')

    def test_the_depth_limit(self):
        def nested(depth):
            return '{"a":' + '[' * (depth - 1) + ']' * (depth - 1) + '}'
        self.assertIn('a', si.parse_input(nested(32)))
        self.assertEqual(self.refused('input: is nested', si.parse_input, nested(33)).code, 'too_large')
        self.refused('input: is nested', si.parse_input, '[' * 500000)

    def test_brackets_in_texts_do_not_count(self):
        self.assertEqual(si.parse_input(json.dumps({'a': '[' * 100 + '"\\'}))['a'], '[' * 100 + '"\\')

    def test_a_text_without_an_end_is_quick(self):
        self.refused('input: not valid', si.parse_input, b'"' + b'\\"' * 500000)

    def test_a_name_that_is_there_twice(self):
        self.refused('input: not valid', si.parse_input, '{"left_trim_db": 0, "left_trim_db": 3}')

    def test_no_text(self):
        self.refused('input:', si.parse_input, None)


def _bad_json(self, text):
    self.refused('input:', si.parse_input, text)


generate(InputTests, 'refuses', {name: (value,) for name, value in {
    'empty': '', 'list': '[]', 'number': '5', 'null': 'null', 'nan': '{"a": NaN}', 'infinity': '{"a": Infinity}',
    'minus_infinity': '{"a": -Infinity}', 'open': '{"a": 1', 'comma': '{"a": 1,}', 'bytes': b'\xff\xfe',
    'digits': '{"a": ' + '9' * 5000 + '}', 'two_values': '{} {}'}.items()}, _bad_json)


# ---- CamillaDSP ----------------------------------------------------------------------------------
class CamillaTests(Case):
    def setUp(self):
        self.config = si.build_camilladsp_config(si.ChannelChain(-2.0, 1.5, True, ((100, 2, -3),)), si.ChannelChain())

    def violated(self, text, change):
        config = copy.deepcopy(self.config)
        change(config)
        found = si.verify_camilladsp_yaml(config)
        self.assertFalse(found['ok'])
        self.assertIn(text, ' '.join(found['violations']))

    def test_the_filters_and_their_order(self):
        self.assertEqual([step['names'] for step in self.config['pipeline']], [
            ['left_polarity', 'left_trim', 'left_match_1', 'left_delay', 'left_limiter'],
            ['right_trim', 'right_delay', 'right_limiter']])
        self.assertEqual([step['channels'] for step in self.config['pipeline']], [[0], [1]])

    def test_the_parameters(self):
        found = {name: item['parameters'] for name, item in self.config['filters'].items()}
        self.assertEqual(found['left_polarity'], {'gain': 0.0, 'scale': 'dB', 'inverted': True})
        self.assertEqual(found['left_trim']['gain'], -2.0)
        self.assertEqual(found['left_match_1'], {'type': 'Peaking', 'freq': 100.0, 'q': 2.0, 'gain': -3.0})
        self.assertEqual(found['left_delay'], {'delay': 1.5, 'unit': 'ms', 'subsample': True})
        self.assertEqual(found['right_limiter'], {'clip_limit': -1.0, 'soft_clip': False})

    def test_the_text_gives_the_same_configuration(self):
        self.assertEqual(si.parse_camilladsp_yaml(si.render_camilladsp_yaml(self.config)), self.config)

    def test_the_good_configuration(self):
        self.assertEqual(si.verify_camilladsp_yaml(self.config),
                         {'ok': True, 'violations': [], 'warnings': [], 'lint_verdict': 'pass'})

    def test_the_linter_sees_what_was_meant(self):
        found = lint_dsp_config(self.config)['channels']
        self.assertEqual([item['delay_ms'] for item in found], [1.5, 0.0])
        self.assertEqual([item['limiter_ceiling_db'] for item in found], [-1.0, -1.0])

    def test_a_boost_is_found(self):
        for name in ('left_trim', 'left_match_1', 'left_polarity'):
            self.violated('must be 0 dB or below',
                          lambda config: config['filters'][name]['parameters'].update(gain=0.5))

    def test_a_linear_gain_is_found(self):
        self.violated('in dB', lambda config: config['filters']['left_trim']['parameters'].update(scale='linear'))

    def test_wrong_delays_are_found(self):
        for value in (-1.0, 20.1, NAN, True, '1'):
            self.violated('the delay must be',
                          lambda config: config['filters']['left_delay']['parameters'].update(delay=value))

    def test_stacked_delays_are_found(self):
        def change(config):
            config['filters']['left_delay']['parameters']['delay'] = 15.0
            config['pipeline'][0]['names'].insert(0, 'left_delay')
        self.violated('more than 20 ms in all', change)

    def test_wrong_limiters_are_found(self):
        for value in (0.0, -0.05, -12.5):
            self.violated('clip_limit must be',
                          lambda config: config['filters']['right_limiter']['parameters'].update(clip_limit=value))

    def test_a_limiter_that_is_not_last(self):
        self.violated('must end with a limiter', lambda config: config['pipeline'][0]['names'].reverse())
        self.violated('must end with a limiter', lambda config: config['pipeline'][1]['names'].pop())

    def test_a_bypassed_step(self):
        self.violated('not bypassed', lambda config: config['pipeline'][0].update(bypassed=True))

    def test_a_missing_channel(self):
        self.violated('must end with a limiter', lambda config: config['pipeline'].pop())

    def test_a_third_channel(self):
        self.violated('no other', lambda config: config['pipeline'][1].update(channels=[1, 2]))

    def test_other_filters(self):
        self.violated('not written here', lambda config: config['filters'].update(
            extra={'type': 'Biquad', 'parameters': {'type': 'Lowshelf', 'freq': 100.0, 'q': 0.7, 'gain': -3.0}}))

    def test_other_parts(self):
        self.violated('nothing else', lambda config: config.update(mixers={}))

    def test_a_real_device(self):
        self.violated('placeholder', lambda config: config['devices']['capture'].update(device='hw:0'))

    def test_nonsense(self):
        for value in (None, 5, [], {}, {'filters': 5}, '', 'text', {'devices': 1, 'filters': 2, 'pipeline': 3}):
            self.assertFalse(si.verify_camilladsp_yaml(value)['ok'])

    def test_render_needs_a_dict(self):
        self.refused('config:', si.render_camilladsp_yaml, 'text')

    def test_no_host_value_pattern(self):
        """The same pattern as scripts/check-no-host-values.py, which only looks at files."""
        source = (ROOT / 'scripts/check-no-host-values.py').read_text(encoding='utf-8')
        scope = {'__file__': str(ROOT / 'scripts/check-no-host-values.py'), '__name__': 'checker'}
        exec(compile(source, 'check-no-host-values.py', 'exec'), scope)
        for text in (MODULE.read_text(encoding='utf-8'), si.render_camilladsp_yaml(self.config)):
            self.assertIsNone(scope['PATTERN'].search(text))


def _emitted(self, name, limiter, rate):
    found = si.solve_stereo_recenter(name, limiter_dbfs=limiter, sample_rate_hz=rate)
    text = found.camilladsp_yaml
    config = si.parse_camilladsp_yaml(text)
    lint = lint_dsp_config(config, speaker_mode='stereo')
    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
    self.assertEqual(config, si.build_camilladsp_config(found.left, found.right, rate, limiter))
    self.assertEqual(found.verification['ok'], True)
    self.assertEqual(config['devices']['samplerate'], rate)
    self.assertIsNone(HOST.search(text))
    self.assertNotRegex(text, r'gain: [0-9]*[1-9]')
    for item in config['filters'].values():
        values = item['parameters']
        self.assertLessEqual(values.get('gain', 0), 0)
        self.assertTrue(0 <= values.get('delay', 0) <= 20)
        self.assertTrue(-12 <= values.get('clip_limit', -1) <= -0.1)


def _bad_yaml(self, text):
    self.assertEqual(self.refused('camilladsp_yaml:', si.parse_camilladsp_yaml, text).code, 'invalid_yaml')


generate(CamillaTests, 'emitted', {f'{name}_{limiter}_{rate}': (name, limiter, rate) for name in SAFE
                                   for limiter, rate in ((-1.0, 48000), (-0.1, 44100), (-12.0, 96000))}, _emitted)
generate(CamillaTests, 'yaml_refuses', {name: (text,) for name, text in {
    'nothing': '', 'comment': '# only\n', 'tab': 'a:\n\tb: 1\n', 'twice': 'a: 1\na: 2\n', 'no_value': 'a:\n',
    'odd_indent': 'a:\n   b: 1\n', 'anchor': 'a: &x 1\n', 'tag': 'a: !!python 1\n', 'merge': '<<: 1\n',
    'flow_map': 'a: {b: 1}\n', 'nan': 'a: .nan\n', 'list': '- a: 1\n', 'dedent': '  a: 1\nb: 2\n',
    'exponent': 'a: 1e3\n', 'comment_after': 'a: 1 # b\n', 'long': 'a: 1\n' * 5000,
    'deep': '\n'.join('  ' * depth + 'a:' for depth in range(60)) + ' 1\n'}.items()}, _bad_yaml)


# ---- command line --------------------------------------------------------------------------------
def run_main(*argv, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch.object(sys, 'stdin', io.StringIO(stdin or '')):
        try:
            code = si.main(list(argv))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def module(*argv, **options):
    options = {'capture_output': True, **options}
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.stereo_imaging_engine', *argv], cwd=ROOT,
                          text=True, timeout=60, **options)


def left_early(*argv):
    """Run the module with a standard output that nobody reads."""
    read, write = os.pipe()
    os.close(read)
    try:
        return module(*argv, capture_output=False, stdout=write, stderr=subprocess.PIPE)
    finally:
        os.close(write)


class CommandLineTests(Case):
    def bad(self, *argv, stdin=None):
        code, out, err = run_main(*argv, stdin=stdin)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
        self.assertTrue(err.startswith('error: '), err)
        return err

    def file(self, text):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'pair.json'
        path.write_text(text, encoding='utf-8')
        return str(path)

    def test_wrong_arguments(self):
        for argv in ((), ('unknown',), ('analyze',), ('analyze', '--all', '--preset', 'symmetric_studio_clean'),
                     ('analyze', '--pre', 'symmetric_studio_clean'), ('emit-yaml', '--all', '--input', 'x'),
                     ('analyze', '--all', '--limiter-dbfs', 'loud'), ('presets', '--all'), ('two\nlines',)):
            self.bad(*argv)

    def test_unknown_presets(self):
        for command in ('analyze', 'recenter', 'emit-yaml', 'presets'):
            self.assertIn('preset:', self.bad(command, '--preset', 'unknown'))

    def test_help(self):
        for argv in (('--help',), ('analyze', '--help'), ('presets', '--help')):
            code, out, err = run_main(*argv)
            self.assertEqual((code, err), (0, ''))
            self.assertIn('usage:', out)

    def test_presets(self):
        code, out, _ = run_main('presets')
        self.assertEqual(code, 0)
        for name, status in STATUS.items():
            self.assertRegex(out, rf'{status}  {name} ')
        self.assertEqual(json.loads(run_main('presets', '--json')[1]), si.list_presets())

    def test_an_error_with_json(self):
        code, out, err = run_main('analyze', '--preset', 'unknown', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))

    def test_a_missing_file(self):
        self.assertIn('input:', self.bad('analyze', '--input', '/nonexistent/pair.json'))

    def test_a_directory_and_a_device(self):
        for path in (str(ROOT), os.devnull, 'a\0b'):
            self.assertIn('input:', self.bad('analyze', '--input', path))

    def test_a_file_that_is_too_large_or_too_deep(self):
        self.assertIn('larger', self.bad('analyze', '--input', self.file(' ' * (si.MAX_INPUT_BYTES + 1))))
        self.assertIn('nested', self.bad('analyze', '--input', self.file('[' * 40)))

    def test_bad_input(self):
        for text in ('', '[]', '{}', '{"volume": 1}', '{"preset": "symmetric_studio_clean"}', '{"a": NaN}'):
            self.bad('analyze', '--input', '-', stdin=text)

    def test_bool_in_a_file(self):
        values = json.dumps({**pair(), 'left_trim_db': True})
        self.assertIn('left_trim_db:', self.bad('recenter', '--input', self.file(values)))

    def test_options_replace_those_of_a_file(self):
        path = self.file(json.dumps(pair()))
        self.assertEqual(run_main('analyze', '--input', path)[0], 0)
        self.assertEqual(run_main('analyze', '--input', path, '--limiter-dbfs', '0')[0], 1)
        out = run_main('analyze', '--input', path, '--t-right-ms', '7', '--json')[1]
        self.assertEqual(json.loads(out)['metrics']['itd_ms'], 2)

    def test_times_replace_the_positions_of_a_file(self):
        path = self.file(run_main('presets', '--preset', 'symmetric_studio_clean')[1])
        out = run_main('analyze', '--input', path, '--t-left-ms', '5', '--t-right-ms', '6', '--json')[1]
        self.assertEqual(json.loads(out)['geometry']['source'], 'arrival_times')

    def test_all_with_safe_limits_or_not(self):
        self.assertEqual(run_main('analyze', '--all', '--play-cap-minutes', '241')[0], 1)
        self.assertEqual(run_main('analyze', '--all', '--play-cap-minutes', 'nan')[0], 2)

    def test_all_as_yaml(self):
        code, out, err = run_main('emit-yaml', '--all')
        self.assertEqual((code, err), (1, ''))
        self.assertEqual(out.count('\ndevices:'), len(SAFE))
        self.assertEqual(out.count('# Refused:'), len(REFUSED))

    def test_a_refused_configuration_prints_nothing_to_load(self):
        for name in REFUSED:
            code, out, err = run_main('emit-yaml', '--preset', name)
            self.assertEqual((code, out, err.count('\n')), (1, '', 1))
            self.assertIn('refused', err)

    def test_standard_input_as_a_module(self):
        text = json.dumps(si.StereoSetup(**si.preset_inputs('haas_collapse_3ms_warn')).to_dict())
        done = module('analyze', '--input', '-', '--json', input=text)
        self.assertEqual((done.returncode, done.stderr, json.loads(done.stdout)['status']), (0, '', 'WARN'))

    def test_invalid_as_a_module(self):
        done = module('analyze', '--preset', 'unknown')
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1))

    def test_standard_input_that_cannot_be_read(self):
        with open(os.devnull, 'wb') as sink:
            done = module('analyze', '--input', '-', stdin=sink)
        self.assertEqual((done.returncode, done.stdout, done.stderr.count('\n')), (2, '', 1), done.stderr)
        self.assertTrue(done.stderr.startswith('error: input: '), done.stderr)

    def test_control_characters_never_reach_the_terminal(self):
        err = self.bad('analyze', '--input', '-', stdin='{"\\u001b[2J\\u0007\\ud800": 1}')
        self.assertIn('\\x1b[2J\\x07\\ud800: is not a known argument', err)
        self.assertTrue(err.rstrip('\n').isprintable(), ascii(err))

    def test_invalid_values_stay_2_if_the_reader_left(self):
        done = left_early('analyze', '--preset', 'unknown', '--json')
        self.assertEqual((done.returncode, done.stderr.count('\n')), (2, 1), done.stderr)
        self.assertTrue(done.stderr.startswith('error: preset:'), done.stderr)

    def test_a_closed_stdout(self):
        for name, code in (('symmetric_studio_clean', 0), ('inverted_polarity_right_fail', 1)):
            with mock.patch.object(si.sys, 'stdout', None):
                self.assertEqual(si.main(['analyze', '--preset', name]), code)


def _command(self, command, name):
    refused = name in REFUSED
    code = int(refused if command != 'analyze' else STATUS[name] == 'FAIL')
    got, out, err = run_main(command, '--preset', name)
    self.assertEqual(got, code)
    if command == 'emit-yaml':
        self.assertEqual((bool(out), bool(err)), (not refused, refused))
        if not refused:
            self.assertTrue(si.verify_camilladsp_yaml(out)['ok'])
    else:
        self.assertIn(name, out)
        self.assertIn('Read-only', out)
        self.assertEqual(err, '')


def _command_json(self, command, name):
    got, out, err = run_main(command, '--preset', name, '--json')
    found = json.loads(out)
    status = STATUS[name] if command == 'analyze' else 'FAIL' if name in REFUSED else 'PASS'
    self.assertEqual((got, err, found['status'], found['ok'], found['preset']),
                     (int(status == 'FAIL'), '', status, status != 'FAIL', name))
    if command != 'analyze':
        self.assertEqual(found['camilladsp_yaml'] is None, name in REFUSED)


def _preset_dump(self, name):
    code, out, _ = run_main('presets', '--preset', name)
    again = run_main('analyze', '--input', '-', '--json', stdin=out)
    self.assertEqual((code, json.loads(again[1])['status']), (0, STATUS[name]))


def _all(self, command):
    code, out, err = run_main(command, '--all', '--json')
    found = json.loads(out)
    self.assertEqual((code, err, found['status'], found['ok']), (1, '', 'FAIL', False))
    self.assertEqual([item['preset'] for item in found['reports']], list(STATUS))
    self.assertEqual(run_main(command, '--all')[0], 1)


def _as_a_module(self, name, code):
    done = module('analyze', '--preset', name, '--json')
    self.assertEqual((done.returncode, done.stderr, json.loads(done.stdout)['status']), (code, '', STATUS[name]))


def _left_early(self, code, *argv):
    done = left_early(*argv)
    self.assertEqual((done.returncode, done.stderr), (code, ''))


def _option(self, name):
    option = '--' + name.replace('_', '-')
    for value in ('nan', 'inf', '-inf', '1e9'):
        self.assertIn(f'error: {name}:', self.bad('analyze', '--preset', 'haas_collapse_3ms_warn', f'{option}={value}'))


_COMMANDS = ('analyze', 'recenter', 'emit-yaml')
_EACH = {f'{command}_{name}': (command, name) for command in _COMMANDS for name in STATUS}
generate(CommandLineTests, 'text', _EACH, _command)
generate(CommandLineTests, 'json', _EACH, _command_json)
generate(CommandLineTests, 'dump', {name: (name,) for name in STATUS}, _preset_dump)
generate(CommandLineTests, 'all', {command: (command,) for command in _COMMANDS}, _all)
generate(CommandLineTests, 'module', {name: (name, code) for name, code in (
    ('symmetric_studio_clean', 0), ('corner_vs_open_bay_ild_warn', 0), ('inverted_polarity_right_fail', 1))},
         _as_a_module)
generate(CommandLineTests, 'reader_left', {'_'.join(argv).replace('--', ''): (code, *argv) for code, *argv in (
    (0, '--help'), (0, 'analyze', '--help'), (0, 'presets'), (0, 'presets', '--json'),
    (0, 'presets', '--preset', 'symmetric_studio_clean'), (0, 'analyze', '--preset', 'symmetric_studio_clean'),
    (0, 'analyze', '--preset', 'haas_collapse_3ms_warn', '--json'),
    (1, 'analyze', '--preset', 'inverted_polarity_right_fail'), (1, 'analyze', '--all', '--json'),
    (0, 'recenter', '--preset', 'corner_vs_open_bay_ild_warn'), (1, 'recenter', '--preset', 'excessive_delay_fail'),
    (0, 'emit-yaml', '--preset', 'corner_vs_open_bay_ild_warn'), (1, 'emit-yaml', '--all'))}, _left_early)
generate(CommandLineTests, 'option_refuses', {name: (name,) for name in si._OPTIONS}, _option)


class GuideTests(Case):
    TEXT = (ROOT / 'docs/stereo-imaging-engine.md').read_text(encoding='utf-8')

    def test_every_output_in_the_guide_is_real(self):
        found = re.findall(r'```sh\npython3 -m garage_audio\.stereo_imaging_engine ([^\n]*); echo "exit \$\?"\n```\n+'
                           r'```(?:text|yaml)\n(.*?)```', self.TEXT, re.S)
        self.assertGreaterEqual(len(found), 6)
        self.assertEqual(self.TEXT.count('echo "exit $?"'), len(found))
        for command, shown in found:
            with self.subTest(command):
                code, out, err = run_main(*command.split())
                self.assertEqual(shown, f'{out}{err}exit {code}\n')

    def test_the_example_file_in_the_guide(self):
        text = re.search(r"<<'JSON'\n(.*?)JSON\n", self.TEXT, re.S)[1]
        code, out, err = run_main('recenter', '--input', '-', '--json', stdin=text)
        self.assertEqual((code, err, json.loads(out)['status']), (0, '', 'PASS'))


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library_and_the_linter(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom) and not node.level}
        self.assertLessEqual(names, sys.stdlib_module_names)
        self.assertEqual({node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)
                          and node.level}, {'dsp_linter'})

    def test_it_does_not_read_the_environment(self):
        self.assertNotRegex(self.TEXT, r'environ|getenv|subprocess|socket')

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_every_dataclass_is_frozen_and_plain(self):
        found = [value for value in vars(si).values() if isinstance(value, type) and dataclasses.is_dataclass(value)]
        self.assertGreaterEqual(len(found), 9)
        for item in found:
            self.assertTrue(item.__dataclass_params__.frozen, item)
            self.assertTrue(callable(item.to_dict), item)

    def test_the_synthetic_runner_has_this_suite_once(self):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        self.assertIn("    'thermal_compression_advisor.py',\n    'stereo_imaging_engine.py',\n", text)
        self.assertEqual(text.count("'stereo_imaging_engine.py'"), 1)


if __name__ == '__main__':
    unittest.main()
