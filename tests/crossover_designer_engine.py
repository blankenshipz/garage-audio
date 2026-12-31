"""The crossover designer: filters, summation, polarity, safety limits, CamillaDSP output and command line.

Standard library only. No device, sound or network; files only in a temporary directory.
Most tests are written once and expanded by ``cases`` into one method for each combination of values.
"""
import ast
import cmath
import contextlib
import copy
import functools
import io
import itertools
import json
import math
import os
from pathlib import Path
import random
import re
import runpy
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from garage_audio import crossover_advisor, crossover_designer_engine as cde, dsp_linter
from garage_audio.capability_registry import PLAY_CAP_SECONDS

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / 'garage_audio/crossover_designer_engine.py'
GUIDE = ROOT / 'docs/crossover-designer-engine.md'
RATES = (44100, 48000, 96000)
ALIGNMENTS = ('LR2', 'LR4', 'LR8', 'BW2', 'BW4', 'BS2', 'BS4')
KINDS = ('Lowpass', 'Highpass')
CORNERS = {'2.1': [80], '2.2': [90], '2-way-active': [2500], '3-way-active': [300, 4000]}
TOPOLOGIES = tuple(CORNERS)
PRESETS = ('2.1-bookshelf-ported-sub', '2.2-studio-dual-sealed-subs', '2-way-active-monitor', '3-way-active-tower',
           '3-way-active-pa')
NAN, INF = float('nan'), float('inf')


class HOLLOW:
    """Stands for a key that is left out."""


def cases(*axes):
    """Expand a test into one method for every combination of the values of ``axes``."""
    def mark(function):
        function.cases = list(itertools.product(*axes))
        return function
    return mark


def bind(function, values):
    @functools.wraps(function)
    def test(self):
        function(self, *values)
    return test


def label(value):
    text = value.__name__ if callable(value) else str(value)
    return ''.join(char if char.isalnum() else '_' for char in text)


class Case(unittest.TestCase):
    def __init_subclass__(cls):
        super().__init_subclass__()
        for name, function in list(vars(cls).items()):
            if hasattr(function, 'cases'):
                delattr(cls, name)
                for index, values in enumerate(function.cases):
                    full = '__'.join([name, *map(label, values)])
                    if full in vars(cls):   # signs and punctuation are not in the names
                        full += f'__case_{index}'
                    setattr(cls, full, bind(function, values))

    def codes(self, report, status='violations'):
        return {item['code'] for item in report[status]}

    def refused(self, spec, text=''):
        with self.assertRaises(cde.CrossoverDesignError) as caught:
            cde.design_crossover(spec)
        self.assertIn(text, caught.exception.message)


def spec(topology='2-way-active', bands=None, **values):
    result = {'topology': topology, 'crossovers_hz': CORNERS[topology], 'enclosure': 'sealed', **values}
    if bands:
        result['bands'] = bands
    return copy.deepcopy({key: value for key, value in result.items() if value is not HOLLOW})


@functools.lru_cache(maxsize=None)
def _cached(text):
    return cde.design_crossover(json.loads(text))


def design(*args, **values):
    return _cached(json.dumps(spec(*args, **values)))


def report(*args, **values):
    return design(*args, **values).report


def ported(**values):
    return report('2.1', enclosure='ported', **{'port_tuning_hz': 30, 'subsonic_hpf_hz': 21, **values})


def run(*argv):
    """(exit status, stdout, stderr) of the command line."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = cde.main(list(argv))
    return status, out.getvalue(), err.getvalue()


def response(alignment, kind, freq, rate, corner):
    return cde.cascade_response(cde.cascade(cde.alignment_sections(alignment, kind, corner, rate), rate), freq, rate)


def decibels(value):
    return 20 * math.log10(max(abs(value), 1e-15))


# ---- a small YAML reader, for what dump_yaml writes
def scalar(text):
    if text.startswith('"'):
        return ast.literal_eval(text)       # the same escapes
    if text.startswith('['):
        return [scalar(item) for item in text[1:-1].split(', ')] if text != '[]' else []
    if text in ('{}', 'true', 'false', 'null'):
        return {'{}': {}, 'true': True, 'false': False, 'null': None}[text]
    for convert in (int, float):
        with contextlib.suppress(ValueError):
            return convert(text)
    return text


def parse_yaml(text):
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines() if not line.startswith('#')]

    def block(indent):
        result = [] if lines[0][1].startswith('- ') else {}
        while lines and lines[0][0] == indent and lines[0][1].startswith('- ') == isinstance(result, list):
            _, line = lines.pop(0)
            if isinstance(result, list):
                rest = line[2:]
                if ': ' in rest or rest.endswith(':'):
                    lines.insert(0, (indent + 2, rest))
                    result.append(block(indent + 2))
                else:
                    result.append(scalar(rest))
                continue
            key, _, value = line.partition(':')
            result[scalar(key)] = scalar(value.strip()) if value else block(lines[0][0])
        return result
    result = block(0)
    if lines:
        raise AssertionError(f'left over: {lines[0]}')
    return result


# ---- filters -------------------------------------------------------------------------------------
class CoefficientTests(Case):
    @cases(ALIGNMENTS, KINDS, RATES)
    def test_corner_level(self, alignment, kind, rate):
        """-6.02 dB for Linkwitz-Riley and -3.01 dB for the others, exactly at the crossover."""
        expected = 0.5 if alignment.startswith('LR') else math.sqrt(0.5)
        for corner in (80.0, 1000.0, 5000.0):
            self.assertAlmostEqual(abs(response(alignment, kind, corner, rate, corner)), expected, places=9)

    @cases(ALIGNMENTS, KINDS, RATES)
    def test_stable_and_normalized(self, alignment, kind, rate):
        for corner in (20.0, 500.0, 10000.0):
            for item in cde.cascade(cde.alignment_sections(alignment, kind, corner, rate), rate):
                self.assertEqual(item.a0, 1.0)
                self.assertLess(cde.pole_radius(item), 1.0)

    @cases(ALIGNMENTS, KINDS, RATES)
    def test_gain_at_dc_and_nyquist(self, alignment, kind, rate):
        ends = [abs(response(alignment, kind, freq, rate, 1000.0)) for freq in (0.0, rate / 2)]
        passes, stops = ends if kind == 'Lowpass' else reversed(ends)
        self.assertAlmostEqual(passes, 1.0, places=9)
        self.assertLess(stops, 1e-9)

    @cases(ALIGNMENTS, KINDS, RATES)
    def test_coefficients_equal_those_of_the_linter(self, alignment, kind, rate):
        """The filter as it is written to the configuration, read back by dsp_linter's copy of CamillaDSP."""
        edge = cde.Edge(900.0, alignment)
        sections = cde.alignment_sections(alignment, kind, 900.0, rate)
        parsed = []
        for name, entry in cde._filter_entries('x', edge, kind, sections).items():
            found = {'filters': [], 'delays': []}
            parsed += dsp_linter._parse_filter(name, entry, rate, found).sections
            self.assertEqual(found, {'filters': [], 'delays': []})
        mine = sorted((item.b0, item.b1, item.b2, item.a1, item.a2) for item in cde.cascade(sections, rate))
        self.assertEqual(len(mine), len(parsed))
        for ours, theirs in zip(mine, sorted(parsed)):
            for a, b in zip(ours, theirs):
                self.assertAlmostEqual(a, b, places=12)

    @cases(ALIGNMENTS)
    def test_never_above_0_db(self, alignment):
        for kind in KINDS:
            for freq in cde.frequency_grid(12):
                self.assertLessEqual(abs(response(alignment, kind, freq, 48000, 1000.0)), 1 + 1e-9)

    @cases((('LR2', 2, [0.5]), ('LR4', 4, [math.sqrt(0.5)] * 2),
            ('LR8', 8, [0.5411961001461970, 0.5411961001461970, 1.3065629648763766, 1.3065629648763766]),
            ('BW2', 2, [math.sqrt(0.5)]), ('BW4', 4, [0.5411961001461970, 1.3065629648763766]),
            ('BS2', 2, [0.5773502691896257]), ('BS4', 4, [0.5219345816689801, 0.8055382818416658])))
    def test_section_q(self, row):
        name, order, expected = row
        item = cde.ALIGNMENTS[name]
        self.assertEqual(item.order, order)
        for (q, _), wanted in zip(sorted(item.sections), expected, strict=True):
            self.assertAlmostEqual(q, wanted, places=13)

    def test_butterworth_and_linkwitz_sections_stay_at_the_corner(self):
        for name in ('LR2', 'LR4', 'LR8', 'BW2', 'BW4'):
            for item in cde.alignment_sections(name, 'Highpass', 80.0, 48000):
                self.assertEqual(item.freq_hz, 80.0)

    @cases((2, 4))
    def test_bessel_sections_multiply_to_the_bessel_polynomial(self, order):
        corner, product = cde._bessel_corner(order), [1.0]
        for q, scale in cde.ALIGNMENTS[f'BS{order}'].sections:
            natural, wider = scale * corner, [0.0] * (len(product) + 2)
            for index, value in enumerate(product):
                for shift, factor in enumerate((natural ** 2, natural / q, 1.0)):
                    wider[index + shift] += value * factor
            product = wider
        for value, wanted in zip(product, cde.BESSEL_POLYNOMIALS[order], strict=True):
            self.assertAlmostEqual(value, wanted, places=9)

    def test_second_order_bessel_corner_has_a_closed_form(self):
        self.assertAlmostEqual(cde._bessel_corner(2), math.sqrt((math.sqrt(45) - 3) / 2), places=12)

    def test_bessel_low_pass_overshoots_less_than_butterworth(self):
        """Its group delay has no peak before the corner, which is the reason to choose it."""
        def bump(name):
            biquads = cde.cascade(cde.alignment_sections(name, 'Lowpass', 1000.0, 48000), 48000)
            delays = [cde.cascade_group_delay_ms(biquads, freq, 48000) for freq in range(20, 1001, 20)]
            return max(delays) / delays[0]
        self.assertLess(bump('BS4'), 1.002)
        self.assertGreater(bump('BW4'), 1.2)

    @cases(('Peaking', 'Lowshelf', 'Highshelf'), RATES)
    def test_equalizer_equals_that_of_the_linter(self, kind, rate):
        ours = cde.biquad_coefficients(kind, 777.0, 0.7, rate, -5.0)
        theirs = dsp_linter._rbj(kind, 777.0, rate, 0.7, -5.0)
        for a, b in zip((ours.b0, ours.b1, ours.b2, ours.a1, ours.a2), theirs, strict=True):
            self.assertAlmostEqual(a, b, places=12)

    def test_textbook_low_pass(self):
        """1 kHz at 48 kHz with Q 0.7071, from the formulas of the RBJ cookbook written out."""
        omega = 2 * math.pi / 48
        alpha = math.sin(omega) / math.sqrt(2)
        item = cde.biquad_coefficients('Lowpass', 1000.0, math.sqrt(0.5), 48000)
        self.assertAlmostEqual(item.b1, (1 - math.cos(omega)) / (1 + alpha), places=15)
        self.assertAlmostEqual(item.b0, item.b1 / 2, places=15)
        self.assertAlmostEqual(item.a2, (1 - alpha) / (1 + alpha), places=15)

    @cases(((24000.0, 1.0, 'Lowpass'), (0.0, 1.0, 'Lowpass'), (100.0, 0.0, 'Lowpass'), (100.0, 1.0, 'Bandpass')))
    def test_impossible_filter_is_refused(self, row):
        with self.assertRaises(cde.CrossoverDesignError):
            cde.biquad_coefficients(row[2], row[0], row[1], 48000)

    def test_pole_radius_of_an_unstable_filter(self):
        self.assertAlmostEqual(cde.pole_radius(cde.Biquad(1, 0, 0, 1.0, 0.0, 1.21)), 1.1)


class StopbandTests(Case):
    @cases(ALIGNMENTS, KINDS, RATES)
    def test_attenuation_and_slope(self, alignment, kind, rate):
        item = cde.stopband(alignment, kind, 1000.0, rate)
        order = int(alignment[2:])
        self.assertTrue(item['slope_ok'])
        self.assertEqual(item['nominal_db_per_octave'], 6 * order)
        self.assertAlmostEqual(item['slope_db_per_octave'], 6.0206 * order, delta=0.1)
        self.assertEqual(item['octave_hz'], 2000.0 if kind == 'Lowpass' else 500.0)
        self.assertAlmostEqual(item['attenuation_db'], item['expected_db'], places=3)

    @cases((('LR2', 13.98), ('LR4', 24.61), ('LR8', 48.20), ('BW2', 12.30), ('BW4', 24.10), ('BS2', 9.82),
            ('BS4', 13.41)))
    def test_first_octave_on_paper(self, row):
        """At a low corner the digital filter is the analog one, whose attenuation is in every table."""
        for kind in KINDS:
            self.assertAlmostEqual(cde.stopband(row[0], kind, 50.0, 96000)['attenuation_db'], row[1], delta=0.02)

    def test_steeper_near_half_the_sample_rate(self):
        self.assertGreater(cde.stopband('LR4', 'Lowpass', 10000.0, 44100)['attenuation_db'], 40)

    def test_no_octave_above_half_the_sample_rate(self):
        self.assertIsNone(cde.stopband('LR4', 'Lowpass', 12000.0, 44100)['attenuation_db'])

    def test_a_wrong_order_is_noticed(self):
        """The check compares with the stated order and not with the filter itself."""
        shallow = cde.ALIGNMENTS['BW2']
        with mock.patch.dict(cde.ALIGNMENTS, {'BW4': cde.Alignment('Butterworth', 4, shallow.sections)}):
            self.assertFalse(cde.stopband('BW4', 'Highpass', 1000.0, 48000)['slope_ok'])


class GroupDelayTests(Case):
    @cases(ALIGNMENTS, KINDS)
    def test_equals_the_slope_of_the_phase(self, alignment, kind):
        biquads = cde.cascade(cde.alignment_sections(alignment, kind, 1000.0, 48000), 48000)
        for freq in (100.0, 700.0, 1000.0, 3000.0):
            step = freq * 1e-4
            ratio = (cde.cascade_response(biquads, freq + step, 48000)
                     / cde.cascade_response(biquads, freq - step, 48000))
            self.assertAlmostEqual(cde.cascade_group_delay_ms(biquads, freq, 48000),
                                   -cmath.phase(ratio) / (4 * math.pi * step) * 1000, places=6)

    def test_second_order_butterworth_on_paper(self):
        """sqrt(2) / omega at the corner of a second-order Butterworth low-pass."""
        biquads = cde.cascade(cde.alignment_sections('BW2', 'Lowpass', 80.0, 96000), 96000)
        self.assertAlmostEqual(cde.cascade_group_delay_ms(biquads, 80.0, 96000),
                               math.sqrt(2) / (2 * math.pi * 80) * 1000, places=4)

    def test_a_delay_is_added(self):
        plain = report()['crossovers'][0]['group_delay_ms']
        late = report(bands={'woofer': {'offset_ms': 1.5}})['crossovers'][0]
        self.assertAlmostEqual(late['group_delay_ms']['tweeter'], plain['tweeter'] + 1.5, places=3)
        self.assertAlmostEqual(late['group_delay_ms']['woofer'], plain['woofer'], places=3)
        self.assertAlmostEqual(late['system_group_delay_ms'], report()['crossovers'][0]['system_group_delay_ms'] + 1.5,
                               places=3)

    def test_sum_of_lr4_is_the_allpass_on_paper(self):
        """LR4 sums to a second-order allpass, with twice the delay of the Butterworth low-pass."""
        value = report('2.1', sample_rate_hz=96000)['crossovers'][0]['system_group_delay_ms']
        self.assertAlmostEqual(value, 2 * math.sqrt(2) / (2 * math.pi * 80) * 1000, places=3)

    @cases((10, 100, 900))
    def test_a_long_delay_does_not_wrap(self, offset):
        """900 ms is refused, but the report must still say 900 ms."""
        value = report(crossovers_hz=[9000], bands={'woofer': {'offset_ms': offset}})['crossovers'][0]
        self.assertAlmostEqual(value['system_group_delay_ms'], offset + 0.064, delta=0.001)

    def test_none_inside_a_perfect_null(self):
        item = report(alignment='LR2', bands={'tweeter': {'polarity': 'normal'}})['crossovers'][0]
        self.assertIsNone(item['system_group_delay_ms'])


# ---- summation -----------------------------------------------------------------------------------
class SummationTests(Case):
    @cases(('2.1', '2.2', '2-way-active'), ('LR2', 'LR4', 'LR8'), RATES)
    def test_linkwitz_riley_is_flat(self, topology, alignment, rate):
        result = report(topology, alignment=alignment, sample_rate_hz=rate)
        self.assertEqual(result['verdict'], 'pass')
        self.assertLess(result['flatness']['ripple_db'], 0.001)
        self.assertLess(result['flatness']['max_deviation_db'], 0.001)

    @cases(('2.1', '2.2', '2-way-active'), ('BW2', 'BW4'))
    def test_butterworth_rises_3_db(self, topology, alignment):
        result = report(topology, alignment=alignment)
        self.assertAlmostEqual(result['crossovers'][0]['applied_sum_db'], 3.0103, places=3)
        self.assertEqual((result['verdict'], self.codes(result, 'warnings')), ('warn', {'RIPPLE'}))

    @cases((('BS2', 2.681), ('BS4', 1.686)))
    def test_bessel_rises_a_little(self, row):
        result = report(alignment=row[0])
        self.assertAlmostEqual(result['crossovers'][0]['applied_sum_db'], row[1], places=2)
        self.assertEqual(result['polarity']['applied_inverted'], ['tweeter'])

    @cases(ALIGNMENTS, RATES)
    def test_three_ways_stay_in_the_tolerance(self, alignment, rate):
        result = report('3-way-active', alignment=alignment, sample_rate_hz=rate)
        self.assertTrue(result['ok'])
        self.assertLess(result['flatness']['max_deviation_db'], 0.4 if alignment.startswith('LR') else 3.2)

    @cases(ALIGNMENTS)
    def test_three_way_polarity(self, alignment):
        """Second-order filters need the midrange inverted, and the tweeter then is right again."""
        inverted = report('3-way-active', alignment=alignment)['polarity']['applied_inverted']
        self.assertEqual(inverted, ['mid'] if alignment in ('LR2', 'BW2', 'BS2', 'BS4') else [])

    @cases(('2.1', '2.2', '2-way-active'), ('LR2', 'BW2'))
    def test_second_order_cancels_without_inversion(self, topology, alignment):
        role = 'sub' if topology.startswith('2.') else 'tweeter'
        result = report(topology, alignment=alignment, bands={role: {'polarity': 'normal'}})
        item = result['crossovers'][0]
        self.assertFalse(result['ok'])
        self.assertIn('POLARITY_NULL', self.codes(result))
        self.assertTrue(item['null_as_applied'])
        self.assertLess(item['applied_sum_db'], -100)
        self.assertEqual(result['polarity']['recommended_inverted'], [role])
        self.assertIn(f'Change the polarity of the {role}.', result['recommendations'])

    @cases(('2.1', '2.2', '2-way-active'), ('LR2', 'BW2'))
    def test_recommended_polarity_removes_the_null(self, topology, alignment):
        result = report(topology, alignment=alignment)
        item = result['crossovers'][0]
        self.assertTrue(result['ok'])
        self.assertTrue(item['null_without_inversion'])
        self.assertTrue(item['inversion_applied'])
        self.assertFalse(item['null_as_applied'])
        self.assertGreater(item['applied_sum_db'], -0.001)

    @cases(('LR4', 'LR8', 'BW4'))
    def test_inverting_a_fourth_or_eighth_order_cancels(self, alignment):
        result = report(alignment=alignment, bands={'tweeter': {'polarity': 'inverted'}})
        self.assertEqual(result['polarity']['recommended_inverted'], [])
        self.assertIn('POLARITY_NULL', self.codes(result))

    @cases((('LR2', 180), ('LR4', 0), ('LR8', 0), ('BW2', 180), ('BW4', 0)))
    def test_phase_between_the_bands(self, row):
        self.assertAlmostEqual(abs(report(alignment=row[0])['crossovers'][0]['phase_difference_deg']), row[1], places=2)

    def test_worse_polarity_without_a_null_is_a_warning(self):
        result = report(alignment='BS4', bands={'tweeter': {'polarity': 'normal'}})
        self.assertIn('POLARITY_OTHER_IS_BETTER', self.codes(result, 'warnings'))

    def test_the_mains_are_never_inverted_on_their_own(self):
        for topology in ('2.1', '2.2'):
            self.assertEqual(report(topology, alignment='LR2')['polarity']['applied_inverted'], ['sub'])

    def test_stated_polarity_of_the_reference_is_kept(self):
        result = report('2.1', alignment='LR2',
                        bands={'mains': {'polarity': 'inverted'}, 'sub': {'polarity': 'normal'}})
        self.assertEqual(result['polarity']['applied_inverted'], ['mains'])
        self.assertTrue(result['ok'])

    @cases(('woofer', 'tweeter'), ('normal', 'inverted'), ('LR2', 'LR4', 'BW2', 'BW4', 'BS2', 'BS4'))
    def test_auto_goes_with_a_stated_polarity(self, stated, polarity, alignment):
        """A stated polarity of the woofer must not make a null together with the automatic one of the tweeter."""
        result = report(alignment=alignment, bands={stated: {'polarity': polarity}})
        if stated == 'woofer':
            self.assertTrue(result['ok'], result['violations'])
        inverted = set(result['polarity']['applied_inverted'])
        self.assertEqual(stated in inverted, polarity == 'inverted')

    def test_auto_finds_the_best_of_three_ways_around_a_stated_one(self):
        result = report('3-way-active', alignment='LR2', bands={'woofer': {'polarity': 'inverted'}})
        self.assertTrue(result['ok'])
        self.assertEqual(result['polarity'], {'recommended_inverted': ['mid'],
                                              'applied_inverted': ['woofer', 'tweeter']})

    @cases(PRESETS)
    def test_presets_have_the_best_polarity_and_no_ripple(self, name):
        item = cde.design_crossover(cde.preset_spec(name))
        self.assertEqual((item.report['verdict'], item.report['warnings']), ('pass', []))
        self.assertLess(item.report['flatness']['max_deviation_db'], cde.RIPPLE_NOTE_DB)
        roles = [band.role for band in item.system.bands]
        for size in range(len(roles) + 1):
            for inverted in itertools.combinations(roles, size):
                other = cde.flatness(cde._with_polarity(item.system, inverted))['max_deviation_db']
                self.assertGreaterEqual(other, item.report['flatness']['max_deviation_db'] - 1e-6)

    def test_the_dip_of_a_steep_midrange_is_no_fault_of_polarity(self):
        """Why the PA preset has LR4 at 2000 Hz: LR8 there turns the midrange at 300 Hz, and no polarity repairs it."""
        steep = {**cde.preset_spec('3-way-active-pa'), 'alignment': ['LR4', 'LR8']}
        flat = cde.design_crossover(steep).report['flatness']
        self.assertAlmostEqual(flat['max_deviation_db'], 1.37, delta=0.01)
        self.assertAlmostEqual(flat['worst_hz'], 343, delta=2)
        system = cde.resolve_spec(steep)
        for inverted in (('mid',), ('tweeter',), ('mid', 'tweeter')):
            self.assertGreater(cde.flatness(cde._with_polarity(system, inverted))['max_deviation_db'], 5)

    def test_grid(self):
        grid = cde.frequency_grid(48, (1234.5,))
        self.assertEqual((grid[0], grid[-1]), (20.0, 20000.0))
        self.assertIn(1234.5, grid)
        self.assertLessEqual(max(math.log2(b / a) for a, b in itertools.pairwise(grid)), 1 / 48 + 1e-9)

    def test_band_response_is_filters_gain_delay_and_sign(self):
        system = design(alignment='LR2', bands={'tweeter': {'pad_db': -6, 'delay_ms': 0.25}}).system
        got = cde.band_response(system, system.band('tweeter'), [3000.0])[0]
        wanted = (-10 ** (-6 / 20) * response('LR2', 'Highpass', 3000.0, 48000, 2500.0)
                  * cmath.exp(-2j * math.pi * 3000 * 0.00025))
        self.assertAlmostEqual(abs(got - wanted), 0, places=12)

    def test_without_offsets_and_sensitivities_the_sum_is_the_sum_of_the_bands(self):
        system = design('3-way-active', bands={'mid': {'pad_db': -1, 'delay_ms': 0.1}}).system
        freqs = [100.0, 300.0, 4000.0]
        bands = [cde.band_response(system, band, freqs) for band in system.bands]
        for total, *values in zip(cde.summed_response(system, freqs), *bands):
            self.assertAlmostEqual(abs(total - sum(values)), 0, places=12)

    def test_a_wrong_delay_is_seen_in_the_sum(self):
        result = report(bands={'tweeter': {'delay_ms': 0.2, 'polarity': 'normal'}})   # half a period at 2500 Hz
        self.assertIn('POLARITY_NULL', self.codes(result))
        self.assertIn('NOT_FLAT', self.codes(result))

    def test_a_wrong_pad_is_seen_in_the_sum(self):
        self.assertIn('NOT_FLAT', self.codes(report(bands={'tweeter': {'pad_db': -8}})))

    def test_flatness_tolerance_is_an_option(self):
        self.assertIn('NOT_FLAT', self.codes(report(alignment='BW4', flatness_tolerance_db=1)))
        self.assertTrue(report(alignment='BW4', flatness_tolerance_db=4)['ok'])

    def test_passband_starts_above_the_subsonic_filter(self):
        self.assertEqual(ported()['flatness']['low_hz'], 42.0)
        self.assertEqual(report('2.1')['flatness']['low_hz'], 20.0)

    def test_response_table(self):
        table = report('3-way-active')['response']
        self.assertEqual(set(table['bands']), {'woofer', 'mid', 'tweeter'})
        self.assertLessEqual({300.0, 4000.0, 1000.0}, set(table['freq_hz']))
        for band in table['bands'].values():
            self.assertEqual(len(band['magnitude_db']), len(table['freq_hz']))


# ---- matching ------------------------------------------------------------------------------------
class MatchingTests(Case):
    @cases((((87, 91), (0, -4)), ((91, 87), (-4, 0)), ((90, 90), (0, 0)), ((86.5, 108), (0, -21.5)),
            ((88, 90, 92), (0, -2, -4)), ((97, 95, 108), (-2, 0, -13))))
    def test_pads(self, row):
        pads = cde.match_sensitivities(dict(enumerate(row[0])))
        self.assertEqual(tuple(pads.values()), row[1])

    @cases(TOPOLOGIES)
    def test_pads_only_cut_and_the_sum_stays_flat(self, topology):
        roles = [way.role for way in cde.TOPOLOGIES[topology].ways]
        for order in itertools.permutations((84.0, 90.5, 101.0), len(roles)):
            result = report(topology, bands={role: {'sensitivity_db': value} for role, value in zip(roles, order)})
            pads = {band['role']: band['pad_db'] for band in result['bands']}
            self.assertEqual(max(pads.values()), 0.0)
            for role, value in zip(roles, order):
                self.assertAlmostEqual(pads[role], min(order) - value)
            self.assertLess(result['flatness']['max_deviation_db'], 0.3)

    @cases((((0, 0), (0, 0)), ((1, 0), (0, 1)), ((0, 2.5, 1), (2.5, 0, 1.5)), ((-1, 1), (2, 0)), ((20, 0), (0, 20))))
    def test_delays(self, row):
        self.assertEqual(tuple(cde.align_offsets(dict(enumerate(row[0]))).values()), row[1])

    @cases(TOPOLOGIES)
    def test_alignment_keeps_the_sum_flat(self, topology):
        roles = [way.role for way in cde.TOPOLOGIES[topology].ways]
        for depths in itertools.permutations((0, 35, 420), len(roles)):
            result = report(topology, bands={role: {'offset_mm': value} for role, value in zip(roles, depths)})
            delays = [band['delay_ms'] for band in result['bands']]
            self.assertEqual(min(delays), 0.0)
            self.assertLessEqual(max(delays), 20.0)
            self.assertLess(result['flatness']['max_deviation_db'], 0.3)

    def test_millimetres_use_the_speed_of_sound_of_the_linter(self):
        self.assertEqual(cde.SPEED_OF_SOUND_MPS, dsp_linter.SPEED_OF_SOUND_MPS)
        bands = {band['role']: band for band in report(bands={'woofer': {'offset_mm': 34.3}})['bands']}
        self.assertAlmostEqual(bands['tweeter']['delay_ms'], 0.1)

    @cases((('offset_mm', 6860), ('offset_ms', 20)))
    def test_20_ms_is_accepted(self, row):
        self.assertTrue(report(bands={'woofer': {row[0]: row[1]}})['ok'])

    @cases((('offset_mm', 6861), ('offset_ms', 20.001), ('offset_ms', 100)))
    def test_more_than_20_ms_fails(self, row):
        result = report(bands={'woofer': {row[0]: row[1]}})
        self.assertIn('DELAY_RANGE', self.codes(result))

    def test_stated_values_replace_the_calculated_ones(self):
        bands = report(bands={'woofer': {'sensitivity_db': 87, 'offset_ms': 0.3},
                              'tweeter': {'sensitivity_db': 90, 'pad_db': -4, 'delay_ms': 0.31}})['bands']
        self.assertEqual((bands[1]['pad_db'], bands[1]['delay_ms']), (-4, 0.31))

    def test_sensitivity_for_all_bands_or_none(self):
        self.refused(spec(bands={'woofer': {'sensitivity_db': 87}}), 'every band or for none')

    def test_two_units_of_offset(self):
        self.refused(spec(bands={'woofer': {'offset_mm': 1, 'offset_ms': 1}}), 'not both')


# ---- safety --------------------------------------------------------------------------------------
class TweeterTests(Case):
    @cases(('2-way-active', '3-way-active'), (100, 500, 700, 799, 799.999))
    def test_below_the_floor_fails(self, topology, corner):
        corners = [corner] if topology == '2-way-active' else [min(corner / 2, 200) + 10, corner]
        result = report(topology, crossovers_hz=corners)
        self.assertIn('TWEETER_HPF_BELOW_FLOOR', self.codes(result))
        self.assertEqual(result['dsp_linter']['verdict'], 'fail')

    @cases(('LR2', 'LR4', 'LR8', 'BW2', 'BW4'))
    def test_the_floor_itself_is_accepted(self, alignment):
        self.assertTrue(report(crossovers_hz=[800], alignment=alignment)['ok'])

    @cases(('BS2', 'BS4'))
    def test_bessel_at_the_floor_fails_closed_with_an_explanation(self, alignment):
        result = report(crossovers_hz=[800], alignment=alignment)
        self.assertEqual(self.codes(result), {'DSP_LINTER'})
        self.assertIn('Bessel', ' '.join(result['recommendations']))
        self.assertTrue(report(crossovers_hz=[1300], alignment=alignment)['ok'])

    @cases(('2-way-active', '3-way-active'))
    def test_missing_fails(self, topology):
        result = report(topology, bands={'tweeter': {'highpass': None}})
        self.assertIn('TWEETER_HPF_MISSING', self.codes(result))
        self.assertEqual(result['dsp_linter']['verdict'], 'fail')

    def test_own_highpass_below_the_floor_fails(self):
        result = report(bands={'tweeter': {'highpass': {'freq_hz': 600, 'alignment': 'LR8'}}})
        self.assertIn('TWEETER_HPF_BELOW_FLOOR', self.codes(result))

    @cases(('LR2', 'BW2', 'BS2'), (1300, 1999))
    def test_shallow_and_low_warns(self, alignment, corner):
        result = report(crossovers_hz=[corner], alignment=alignment)
        self.assertTrue(result['ok'])
        self.assertIn('TWEETER_HPF_SHALLOW', self.codes(result, 'warnings'))
        self.assertIn('LR4', ' '.join(result['recommendations']))

    @cases(('LR2', 'BW2', 'BS2'), (1300, 1999))
    def test_shallow_and_low_fails_in_strict_mode(self, alignment, corner):
        result = report(crossovers_hz=[corner], alignment=alignment, strict=True)
        self.assertIn('TWEETER_HPF_SHALLOW', self.codes(result))

    @cases((('LR2', 2000), ('LR4', 1000), ('BW4', 1999), ('LR8', 800)))
    def test_steep_or_high_enough_passes_in_strict_mode(self, row):
        result = report(crossovers_hz=[row[1]], alignment=row[0], strict=True)
        self.assertTrue(result['ok'])
        self.assertNotIn('TWEETER_HPF_SHALLOW', self.codes(result, 'warnings'))

    def test_first_order_fails(self):
        codes = {item.code for item in cde.check_tweeter_highpass(5000.0, 1) if item.status == 'fail'}
        self.assertEqual(codes, {'TWEETER_HPF_ORDER'})

    def test_no_first_order_alignment_exists(self):
        self.assertGreaterEqual(min(item.order for item in cde.ALIGNMENTS.values()), 2)
        for name in ('BW1', 'LR1', 'lr4', ''):
            self.refused(spec(alignment=name), 'alignment')

    def test_mains_with_a_subwoofer_need_no_tweeter_highpass(self):
        self.assertEqual(report('2.1')['verdict'], 'pass')


class SubsonicTests(Case):
    @cases(((20, 18.0), (25, 18.0), (30, 21.0), (40, 28.0), (60, 42.0)))
    def test_floor(self, row):
        self.assertAlmostEqual(cde.subsonic_floor_hz(row[0]), row[1])

    @cases(((20, 17.9), (25, 17.99), (30, 20.9), (40, 27.9), (40, 18), (40, 5)))
    def test_below_the_floor_fails(self, row):
        result = ported(port_tuning_hz=row[0], subsonic_hpf_hz=row[1])
        self.assertIn('SUBSONIC_HPF_BELOW_FLOOR', self.codes(result))

    @cases((20, 24, 28, 30, 35, 40, 45))
    def test_auto_is_the_floor_and_passes(self, tuning):
        result = ported(port_tuning_hz=tuning, subsonic_hpf_hz='auto')
        self.assertTrue(result['ok'], result['violations'])
        self.assertAlmostEqual(result['bands'][0]['subsonic']['freq_hz'], max(18.0, 0.7 * tuning))

    @cases(('2.1', '2.2', '2-way-active', '3-way-active'))
    def test_missing_fails(self, topology):
        result = report(topology, enclosure='ported', port_tuning_hz=35)
        self.assertIn('SUBSONIC_HPF_MISSING', self.codes(result))
        self.assertEqual(result['dsp_linter']['verdict'], 'fail')

    @cases(('2.1', '2.2', '2-way-active', '3-way-active'))
    def test_protects_the_lowest_band_only(self, topology):
        result = report(topology, enclosure='ported', port_tuning_hz=35, subsonic_hpf_hz=25)
        self.assertTrue(result['ok'])
        self.assertEqual([band['role'] for band in result['bands'] if band['subsonic']], [result['bands'][0]['role']])
        roles = [channel['role'] for channel in result['dsp_linter']['channels']]
        self.assertEqual(roles.count('ported_sub'), 1 if topology == '2.1' else 2)

    @cases(('LR2', 'LR4', 'LR8', 'BW2', 'BW4'))
    def test_alignments(self, alignment):
        self.assertTrue(ported(subsonic_alignment=alignment)['ok'])

    @cases((25.111, 30, 41.7, 45, 45.123456, 59.99999))
    def test_the_advised_frequency_is_accepted(self, tuning):
        advice = ported(port_tuning_hz=tuning, subsonic_hpf_hz=10, crossovers_hz=[120])['recommendations'][0]
        value = float(re.search(r'to ([\d.]+) Hz', advice)[1])
        self.assertLess(value - cde.subsonic_floor_hz(tuning), 0.011)
        self.assertNotIn('SUBSONIC_HPF_BELOW_FLOOR', self.codes(
            ported(port_tuning_hz=tuning, subsonic_hpf_hz=value, crossovers_hz=[120])))

    def test_default_is_lr4(self):
        self.assertEqual(ported()['bands'][0]['subsonic']['alignment'], 'LR4')

    def test_first_order_fails(self):
        self.assertEqual([item.code for item in cde.check_subsonic('ported', 30.0, 25.0, 1)], ['SUBSONIC_HPF_ORDER'])

    def test_unknown_tuning_fails(self):
        result = report('2.1', enclosure='ported', subsonic_hpf_hz=25)
        self.assertIn('PORT_TUNING_UNKNOWN', self.codes(result))

    def test_sealed_needs_none_and_may_have_one(self):
        self.assertEqual(report('2.1')['verdict'], 'pass')
        self.assertTrue(report('2.1', subsonic_hpf_hz=15)['ok'])

    def test_unknown_enclosure_warns(self):
        self.assertEqual(self.codes(report('2.1', enclosure=HOLLOW), 'warnings'), {'ENCLOSURE_UNKNOWN'})

    def test_tuning_of_a_sealed_box_is_refused(self):
        self.refused(spec('2.1', port_tuning_hz=30), 'ported')

    def test_auto_without_a_tuning_is_refused(self):
        self.refused(spec('2.1', subsonic_hpf_hz='auto'), 'auto')

    def test_subsonic_above_the_crossover_is_refused(self):
        self.refused(spec('2.1', subsonic_hpf_hz=90), 'below its low-pass')


class LimitTests(Case):
    @cases((0.001, 0.5, 3, 12), ('woofer', 'tweeter'))
    def test_positive_pad_fails(self, gain, role):
        self.assertIn('POSITIVE_GAIN', self.codes(report(bands={role: {'pad_db': gain}})))

    @cases(('Peaking', 'Lowshelf', 'Highshelf'))
    def test_positive_equalizer_fails(self, kind):
        eq = [{'type': kind, 'freq_hz': 500, 'q': 0.7, 'gain_db': 2}]
        self.assertIn('POSITIVE_GAIN', self.codes(report(bands={'woofer': {'eq': eq}})))

    @cases(('Peaking', 'Lowshelf', 'Highshelf'))
    def test_cutting_equalizer_passes_and_is_written(self, kind):
        eq = [{'type': kind, 'freq_hz': 500, 'q': 0.7, 'gain_db': -4}]
        item = design(bands={'woofer': {'eq': eq}})
        self.assertEqual(item.report['verdict'], 'pass')
        config = cde.to_camilladsp_config(item)
        self.assertEqual(config['filters']['woofer_eq_1']['parameters'],
                         {'type': kind, 'freq': 500.0, 'q': 0.7, 'gain': -4.0})
        self.assertLess(item.report['response']['bands']['woofer']['magnitude_db'][
            item.report['response']['freq_hz'].index(500.0)], -1.9)

    @cases((-20, -12.001, -0.099, 0, 1))
    def test_limiter_outside_fails(self, ceiling):
        self.assertIn('LIMITER_RANGE', self.codes(report(limiter_dbfs=ceiling)))

    @cases((-12, -6, -0.1))
    def test_limiter_inside_passes(self, ceiling):
        result = report(limiter_dbfs=ceiling)
        self.assertEqual(result['verdict'], 'pass')
        self.assertEqual({item['limiter_ceiling_db'] for item in result['dsp_linter']['channels']}, {ceiling})

    @cases((-5, -0.001, 20.001, 50))
    def test_delay_outside_fails(self, delay):
        self.assertIn('DELAY_RANGE', self.codes(report(bands={'tweeter': {'delay_ms': delay}})))

    @cases((-10, 0, 240.01, 300, 1440))
    def test_play_cap_outside_fails(self, minutes):
        self.assertIn('PLAY_CAP', self.codes(report(play_minutes=minutes)))

    @cases((0.5, 60, 240))
    def test_play_cap_inside_passes(self, minutes):
        self.assertTrue(report(play_minutes=minutes)['ok'])

    def test_limits_equal_the_ones_the_project_enforces(self):
        self.assertEqual(cde.TWEETER_HPF_FLOOR_HZ, crossover_advisor.TWEETER_HPF_FLOOR_HZ)
        self.assertEqual(cde.TWEETER_HPF_FLOOR_HZ, dsp_linter.DEFAULT_TWEETER_HPF_FLOOR_HZ)
        self.assertEqual(cde.DELAY_MS[1], crossover_advisor.MAX_STORED_DELAY_MS)
        self.assertEqual(cde.MAX_PLAY_MINUTES * 60, PLAY_CAP_SECONDS)
        self.assertGreaterEqual(cde.SUBSONIC_SHARE, dsp_linter.SUBSONIC_SHARE)

    @cases((({'crossovers_hz': [799.99999]}, '799.99999 Hz'), ({'limiter_dbfs': -0.0999999}, '-0.0999999 dBFS'),
            ({'play_minutes': 240.00001}, '240.00001 minutes'),
            ({'bands': {'tweeter': {'delay_ms': 20.000001}}}, '20.000001 ms'),
            ({'bands': {'tweeter': {'pad_db': 1e-7}}}, '1e-07 dB')))
    def test_a_value_just_outside_does_not_read_like_the_limit(self, row):
        result = report(**row[0])
        self.assertIn(row[1], ' '.join(item['message'] for item in result['violations']))

    def test_every_violation_is_reported(self):
        codes = self.codes(report(crossovers_hz=[500], limiter_dbfs=0, play_minutes=500,
                                  bands={'woofer': {'pad_db': 1, 'delay_ms': 30}}))
        self.assertLessEqual({'TWEETER_HPF_BELOW_FLOOR', 'LIMITER_RANGE', 'PLAY_CAP', 'POSITIVE_GAIN', 'DELAY_RANGE'},
                             codes)

    def test_a_linter_that_refuses_fails_closed(self):
        with mock.patch.object(cde, 'lint_dsp_config', side_effect=dsp_linter.DspLinterError('no')):
            result = cde.design_crossover(spec()).report
        self.assertEqual((result['ok'], self.codes(result)), (False, {'DSP_LINTER'}))

    def test_a_linter_that_fails_fails_the_design(self):
        failed = {'ok': False, 'verdict': 'fail', 'violations': ['x'], 'warnings': [], 'recommendations': []}
        with mock.patch.object(cde, 'lint_dsp_config', return_value=failed):
            self.assertFalse(cde.design_crossover(spec()).ok)


# ---- input ---------------------------------------------------------------------------------------
BAD = (NAN, INF, -INF, True, False, '80', 'abc')
FIELDS = {
    'crossover': lambda value: spec(crossovers_hz=[value]),
    'sample_rate': lambda value: spec(sample_rate_hz=value),
    'limiter': lambda value: spec(limiter_dbfs=value),
    'play_minutes': lambda value: spec(play_minutes=value),
    'tolerance': lambda value: spec(flatness_tolerance_db=value),
    'port_tuning': lambda value: spec('2.1', enclosure='ported', port_tuning_hz=value, subsonic_hpf_hz=25),
    'subsonic': lambda value: spec('2.1', enclosure='ported', port_tuning_hz=30, subsonic_hpf_hz=value),
    'sensitivity': lambda value: spec(bands={'woofer': {'sensitivity_db': 87}, 'tweeter': {'sensitivity_db': value}}),
    'offset_mm': lambda value: spec(bands={'woofer': {'offset_mm': value}}),
    'offset_ms': lambda value: spec(bands={'woofer': {'offset_ms': value}}),
    'pad': lambda value: spec(bands={'tweeter': {'pad_db': value}}),
    'delay': lambda value: spec(bands={'tweeter': {'delay_ms': value}}),
    'eq_gain': lambda value: spec(bands={'woofer': {'eq': [{'freq_hz': 100, 'q': 1, 'gain_db': value}]}}),
    'highpass': lambda value: spec(bands={'tweeter': {'highpass': {'freq_hz': value}}}),
}


class InputTests(Case):
    @cases(tuple(FIELDS), BAD)
    def test_not_a_finite_number(self, name, value):
        self.refused(FIELDS[name](value))

    @cases(('crossover', 'sample_rate', 'limiter', 'play_minutes', 'pad', 'delay', 'eq_gain', 'highpass'))
    def test_null_or_too_large(self, name):
        for value in (None, 10 ** 400, [1], {}):
            self.refused(FIELDS[name](value))

    @cases((8000, 22050, 88200, 192000, 48000.5))
    def test_other_sample_rates(self, rate):
        self.refused(spec(sample_rate_hz=rate), 'sample_rate_hz')

    @cases((('topology', 'mono'), ('topology', None), ('alignment', 'LR6'), ('alignment', 4), ('enclosure', 'open'),
            ('strict', 1), ('strict', 'yes'), ('name', ''), ('name', 'a\nb'), ('name', 7), ('bands', []),
            ('subsonic_alignment', 'X'), ('extra', 1)))
    def test_other_values(self, row):
        self.refused({**spec(), row[0]: row[1]})

    @cases((('polarity', 'reversed'), ('polarity', True), ('eq', 'none'), ('eq', [1]), ('eq', [{'freq_hz': 100}]),
            ('highpass', 2500), ('highpass', {'freq': 2500}), ('gain', 0)))
    def test_other_band_values(self, row):
        self.refused(spec(bands={'tweeter': {row[0]: row[1]}}))

    @cases(('2.1', '2.2', '2-way-active', '3-way-active'))
    def test_number_of_crossovers(self, topology):
        for corners in ([], [100, 200, 300], HOLLOW):
            self.refused(spec(topology, crossovers_hz=corners), 'crossovers_hz')
        self.refused(spec(topology, alignment=['LR4'] * 3), 'alignment')

    def test_crossovers_must_rise(self):
        for corners in ([3000, 300], [3000, 3000]):
            self.refused(spec('3-way-active', crossovers_hz=corners), 'rise')

    def test_band_of_another_topology(self):
        self.refused(spec(bands={'sub': {}}), 'unknown key')

    def test_not_an_object(self):
        for value in (None, [], 'x', 5):
            self.refused(value, 'object')

    def test_the_spec_is_not_changed(self):
        value = cde.preset_spec('3-way-active-pa')
        before = copy.deepcopy(value)
        cde.design_crossover(value)
        self.assertEqual(value, before)

    def test_single_crossover_as_a_number(self):
        self.assertTrue(report(crossovers_hz=2500)['ok'])


# ---- CamillaDSP ----------------------------------------------------------------------------------
class ConfigTests(Case):
    @cases(TOPOLOGIES, ALIGNMENTS)
    def test_linter_passes(self, topology, alignment):
        """Called here directly, not only read from the report."""
        item = design(topology, alignment=alignment)
        config = cde.to_camilladsp_config(item)
        biamp = topology.endswith('active')
        lint = dsp_linter.lint_dsp_config(
            config, speaker_mode='biamp' if biamp else topology,
            tweeter_channels=list(item.system.band('tweeter').channels) if biamp else None)
        self.assertEqual((lint['verdict'], lint['ok'], lint['violations'], lint['warnings']), ('pass', True, [], []))
        self.assertEqual(item.report['dsp_linter']['verdict'], 'pass')

    @cases(PRESETS, RATES)
    def test_presets_pass_at_every_rate(self, name, rate):
        item = cde.design_crossover({**cde.preset_spec(name), 'sample_rate_hz': rate})
        self.assertTrue(item.ok)
        self.assertEqual(item.report['dsp_linter']['verdict'], 'pass')
        self.assertEqual(cde.to_camilladsp_config(item)['devices']['samplerate'], rate)

    @cases(TOPOLOGIES)
    def test_channels_and_labels(self, topology):
        labels = {'2.1': ['L', 'R', 'Sub'], '2.2': ['L', 'R', 'Sub_L', 'Sub_R'],
                  '2-way-active': ['Woofer_L', 'Woofer_R', 'Tweeter_L', 'Tweeter_R'],
                  '3-way-active': ['Woofer_L', 'Woofer_R', 'Mid_L', 'Mid_R', 'Tweeter_L', 'Tweeter_R']}[topology]
        config = cde.to_camilladsp_config(design(topology))
        mixer = config['mixers']['crossover_routing']
        self.assertEqual(mixer['labels'], labels)
        self.assertEqual(mixer['channels'], {'in': 2, 'out': len(labels)})
        self.assertEqual(config['devices']['capture']['channels'], 2)
        self.assertEqual(config['devices']['playback']['channels'], len(labels))
        for row, name in zip(mixer['mapping'], labels, strict=True):
            wanted = [0, 1] if name == 'Sub' else [1 if name.endswith('R') else 0]
            self.assertEqual([source['channel'] for source in row['sources']], wanted)

    @cases(PRESETS)
    def test_the_linter_hears_the_same_levels(self, name):
        """The response of the written configuration, by other code, is H_k of this module."""
        item = cde.design_crossover(cde.preset_spec(name))
        freqs = [25.0, 80.0, 300.0, 1000.0, 2000.0, 8000.0]
        got = dsp_linter.analyze_chain_response(cde.to_camilladsp_config(item), frequencies_hz=freqs)
        for band in item.system.bands:
            wanted = [decibels(value) for value in cde.band_response(item.system, band, freqs)]
            for channel in band.channels:
                for a, b in zip(got['channels'][channel]['magnitude_db'], wanted, strict=True):
                    self.assertAlmostEqual(a, b, places=3)

    @cases(PRESETS)
    def test_order_of_the_pipeline(self, name):
        config = cde.to_camilladsp_config(cde.preset_spec(name))
        self.assertEqual(config['pipeline'][0]['type'], 'Mixer')
        rank = {'Gain': 0, 'BiquadCombo': 1, 'Biquad': 1, 'Delay': 2, 'Limiter': 3}
        for channel in range(config['devices']['playback']['channels']):
            kinds = [config['filters'][name]['type'] for step in config['pipeline'][1:] if channel in step['channels']
                     for name in step['names']]
            self.assertEqual(kinds, sorted(kinds, key=rank.get))
            self.assertEqual((kinds[0], kinds[-1], kinds.count('Limiter')), ('Gain', 'Limiter', 1))

    @cases(PRESETS)
    def test_nothing_boosts(self, name):
        config = cde.to_camilladsp_config(cde.preset_spec(name))
        gains = [item['parameters']['gain'] for item in config['filters'].values() if 'gain' in item['parameters']]
        gains += [source['gain'] for row in config['mixers']['crossover_routing']['mapping']
                  for source in row['sources']]
        self.assertLessEqual(max(gains), 0.0)

    def test_polarity_is_in_the_mixer(self):
        config = cde.to_camilladsp_config(design(alignment='LR2'))
        rows = config['mixers']['crossover_routing']['mapping']
        self.assertEqual([row['sources'][0]['inverted'] for row in rows], [False, False, True, True])

    def test_mono_subwoofer_is_halved(self):
        rows = cde.to_camilladsp_config(design('2.1'))['mixers']['crossover_routing']['mapping']
        self.assertAlmostEqual(sum(10 ** (source['gain'] / 20) for source in rows[2]['sources']), 1.0)

    def test_filter_types(self):
        combo = cde.to_camilladsp_config(design(alignment='LR8'))['filters']['tweeter_highpass']
        self.assertEqual(combo, {'type': 'BiquadCombo', 'parameters': {
            'type': 'LinkwitzRileyHighpass', 'freq': 2500.0, 'order': 8}})
        single = cde.to_camilladsp_config(design(alignment='BS4'))['filters']
        self.assertEqual([single[f'tweeter_highpass_{index}']['type'] for index in (1, 2)], ['Biquad', 'Biquad'])

    def test_unsafe_designs_give_no_configuration(self):
        for function in (cde.to_camilladsp_config, cde.to_yaml):
            with self.assertRaises(cde.CrossoverSafetyError) as caught:
                function(design(crossovers_hz=[600]))
            self.assertTrue(caught.exception.violations)

    def test_the_configuration_is_a_copy(self):
        item = cde.design_crossover(spec())
        cde.to_camilladsp_config(item)['filters'].clear()
        self.assertTrue(cde.to_camilladsp_config(item)['filters'])

    def test_devices_are_placeholders(self):
        devices = cde.to_camilladsp_config(design())['devices']
        for side in ('capture', 'playback'):
            self.assertRegex(devices[side]['device'], '^hw:[A-Z]+_PLACEHOLDER$')


class YamlTests(Case):
    @cases(PRESETS)
    def test_round_trip_of_presets(self, name):
        item = cde.design_crossover(cde.preset_spec(name))
        self.assertEqual(parse_yaml(cde.to_yaml(item)), cde.to_camilladsp_config(item))

    @cases(TOPOLOGIES)
    def test_round_trip_of_bessel(self, topology):
        item = design(topology, alignment='BS4', bands={'mains' if topology in ('2.1', '2.2') else 'woofer': {
            'eq': [{'freq_hz': 120, 'q': 2, 'gain_db': -3}]}})
        self.assertEqual(parse_yaml(cde.to_yaml(item)), cde.to_camilladsp_config(item))

    @cases((('true', '"true"'), ('No', '"No"'), ('null', '"null"'), ('2.1', '"2.1"'), ('', '""'), ('a: b', '"a: b"'),
            ('# x', '"# x"'), ('S32_LE', 'S32_LE'), ('a"b\\', '"a\\"b\\\\"'), ('a\nb', '"a\\U0000000Ab"')))
    def test_strings(self, row):
        self.assertEqual(cde.dump_yaml(row[0]), row[1] + '\n')

    @cases(((True, 'true'), (None, 'null'), (3, '3'), (0.5, '0.5'), (1e-05, '1.0e-05'), (2.5e-07, '2.5e-07'),
            ([], '[]'), ({}, '{}'), ([1, 'a'], '[1, a]')))
    def test_other_values(self, row):
        self.assertEqual(cde.dump_yaml(row[0]), row[1] + '\n')

    @cases((NAN, INF, HOLLOW))
    def test_refuses_what_yaml_cannot_hold(self, value):
        with self.assertRaises(cde.CrossoverDesignError):
            cde.dump_yaml({'a': value})

    def test_refuses_a_key_that_is_not_text(self):
        with self.assertRaises(cde.CrossoverDesignError):
            cde.dump_yaml({1: 2})

    def test_nested_blocks(self):
        value = {'a': [{'b': 1, 'c': [{'d': 'x'}, {'d': 'y', 'e': {}}]}, {'b': 2}], 'f': {'g': [1, 2]}}
        self.assertEqual(parse_yaml(cde.dump_yaml(value)), value)

    def test_no_tabs_or_trailing_spaces(self):
        for line in cde.to_yaml(design('3-way-active')).splitlines():
            self.assertNotIn('\t', line)
            self.assertEqual(line, line.rstrip())

    def test_warnings_are_comments(self):
        text = cde.to_yaml(design(alignment='BW4'))
        self.assertIn('# Warning: The sum is 3.01 dB from flat', text)


# ---- command line --------------------------------------------------------------------------------
FLAGS = ('--topology', '2-way-active', '--crossover', '2500', '--enclosure', 'sealed')


class CommandTests(Case):
    @cases(('design', 'verify', 'emit-yaml'), PRESETS, (False, True))
    def test_presets(self, action, preset, as_json):
        status, out, err = run(action, '--preset', preset, *(['--json'] if as_json else []))
        self.assertEqual((status, err), (0, ''))
        if as_json:
            self.assertTrue(json.loads(out)['ok'])
        else:
            self.assertIn('pipeline:' if action == 'emit-yaml' else 'dsp_linter: PASS', out)

    @cases(('design', 'verify', 'emit-yaml'), (False, True))
    def test_violation_is_status_1(self, action, as_json):
        status, out, err = run(action, *FLAGS, '--crossover', '600', *(['--json'] if as_json else []))
        self.assertEqual(status, 1)
        self.assertIn('TWEETER_HPF_BELOW_FLOOR' if as_json or action == 'emit-yaml' else 'Verdict: FAIL', out + err)

    @cases(('design', 'verify', 'emit-yaml'),
           (('--crossover', 'nan'), ('--crossover', 'inf'), ('--crossover', 'True'), ('--crossover', '2_500'),
            ('--limiter', '-inf'), ('--play-minutes', 'x'), ('--pad', 'tweeter'), ('--pad', 'tweeter=nan'),
            ('--delay', 'sub=1'), ('--polarity', 'tweeter=up'), ('--sample-rate', '192000'), ('--topology', '4-way'),
            ('--alignment', 'LR3'), ('--spec', '/nonexistent/spec.json'), ('--unknown',)))
    def test_bad_input_is_status_2(self, action, extra):
        status, out, err = run(action, *FLAGS, *extra)
        self.assertEqual((status, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    @cases(('NaN', 'Infinity', '-Infinity', 'true', 'false', 'null', '"2500"', '1e999'))
    def test_bad_number_in_a_file(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'spec.json')
            path.write_text('{"topology": "2-way-active", "crossovers_hz": [%s]}' % text)
            for action in ('design', 'verify', 'emit-yaml'):
                self.assertEqual(run(action, '--spec', str(path))[0], 2)

    def test_error_as_json(self):
        status, out, err = run('design', '--preset', 'none', '--json')
        self.assertEqual((status, json.loads(out)['error']['code']), (2, 'unknown_preset'))
        self.assertTrue(err)

    def test_no_command(self):
        self.assertEqual(run()[0], 2)

    @cases(('design', 'verify', 'emit-yaml', 'presets'))
    def test_help(self, action):
        status, out, _ = run(action, '--help')
        self.assertEqual(status, 0)
        self.assertIn('usage:', out)

    def test_presets_command(self):
        status, out, _ = run('presets')
        self.assertEqual((status, [line.split()[0] for line in out.splitlines()]), (0, list(PRESETS)))
        listed = json.loads(run('presets', '--json')[1])['presets']
        self.assertEqual([item['name'] for item in listed], list(PRESETS))
        self.assertEqual({item['topology'] for item in listed}, set(TOPOLOGIES))
        for item in listed:
            self.assertTrue(cde.design_crossover(item['spec']).ok)

    def test_flags_describe_a_whole_design(self):
        status, out, _ = run(
            'design', '--json', '--topology', '3-way-active', '--crossover', '300', '3000', '--alignment', 'LR4', 'LR8',
            '--sample-rate', '96000', '--sensitivity', 'woofer=88', '--sensitivity', 'mid=90', '--sensitivity',
            'tweeter=93', '--offset-mm', 'woofer=34.3', '--enclosure', 'ported', '--port-tuning', '40',
            '--subsonic-hpf', 'auto', '--subsonic-alignment', 'BW4', '--limiter', '-3', '--play-minutes', '60',
            '--name', 'Bench')
        result = json.loads(out)
        self.assertEqual((status, result['name'], result['sample_rate_hz']), (0, 'Bench', 96000))
        self.assertEqual([band['pad_db'] for band in result['bands']], [0, -2, -5])
        self.assertEqual([band['delay_ms'] for band in result['bands']], [0, 0.1, 0.1])
        self.assertEqual(result['bands'][0]['subsonic'],
                         {'freq_hz': 28.0, 'alignment': 'BW4', 'slope_db_per_octave': 24})
        self.assertEqual(result['bands'][2]['highpass']['alignment'], 'LR8')

    def test_flags_replace_values_of_a_preset(self):
        out = run('design', '--json', '--preset', '2-way-active-monitor', '--limiter', '-6',
                  '--offset-ms', 'woofer=1')[1]
        result = json.loads(out)
        self.assertEqual((result['limiter_dbfs'], result['bands'][1]['delay_ms']), (-6, 1))

    def test_one_alignment_counts_for_all_crossovers(self):
        status, out, _ = run('design', '--json', '--topology', '3-way-active', '--crossover', '300', '3000',
                             '--alignment', 'LR8', '--enclosure', 'sealed')
        self.assertEqual((status, [item['alignment'] for item in json.loads(out)['crossovers']]), (0, ['LR8', 'LR8']))

    def test_strict_flag(self):
        argv = 'verify', '--topology', '2-way-active', '--crossover', '1500', '--alignment', 'LR2'
        self.assertEqual((run(*argv)[0], run(*argv, '--strict')[0]), (0, 1))

    def test_wrong_polarity_is_status_1(self):
        argv = 'verify', *FLAGS, '--alignment', 'LR2'
        self.assertEqual((run(*argv)[0], run(*argv, '--polarity', 'tweeter=normal')[0]), (0, 1))

    def test_spec_of_a_design_can_be_verified(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'spec.json')
            path.write_text(json.dumps(json.loads(run('design', '--json', '--preset', '3-way-active-pa')[1])['spec']))
            self.assertEqual(run('verify', '--spec', str(path))[0], 0)
            path.write_text('{')
            self.assertEqual(run('verify', '--spec', str(path))[0], 2)

    def test_json_of_emit_yaml(self):
        status, out, _ = run('emit-yaml', '--json', *FLAGS)
        result = json.loads(out)
        self.assertEqual(status, 0)
        self.assertLessEqual({'yaml', 'config', 'linter_report', 'design_summary'}, set(result))
        self.assertEqual(parse_yaml(result['yaml']), result['config'])
        self.assertEqual(result['linter_report']['verdict'], 'pass')

    def test_unsafe_yaml_is_never_written(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'out.yml')
            unsafe = *FLAGS, '--crossover', '600', '--out', str(path)
            status, out, err = run('emit-yaml', *unsafe)
            self.assertEqual((status, out), (1, ''))
            self.assertIn('refused', err)
            result = json.loads(run('emit-yaml', '--json', *unsafe)[1])
            self.assertEqual((result['ok'], result['yaml'], result['config']), (False, None, None))
            self.assertFalse(path.exists())

    def test_out(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'out.yml')
            self.assertEqual(run('emit-yaml', *FLAGS, '--out', str(path)), (0, '', ''))
            self.assertEqual(path.read_text(encoding='utf-8'), run('emit-yaml', *FLAGS)[1])
            self.assertEqual(run('emit-yaml', *FLAGS, '--out', folder)[0], 2)
            self.assertEqual(run('emit-yaml', *FLAGS, '--out', str(Path(folder, 'none', 'out.yml')))[0], 2)
            self.assertEqual(os.listdir(folder), ['out.yml'])

    def test_out_replaces_a_file_as_a_whole_or_not_at_all(self):
        """Half a configuration can lack its limiter, which is the last step."""
        with tempfile.TemporaryDirectory() as folder:
            path, link = Path(folder, 'out.yml'), Path(folder, 'link.yml')
            path.write_text('before')
            path.chmod(0o640)
            link.symlink_to(path)
            with mock.patch.object(cde.os, 'fsync', side_effect=OSError(28, 'No space left on device')):
                self.assertEqual(run('emit-yaml', *FLAGS, '--out', str(path))[0], 2)
            self.assertEqual((path.read_text(), sorted(os.listdir(folder))), ('before', ['link.yml', 'out.yml']))
            self.assertEqual(run('emit-yaml', *FLAGS, '--out', str(link))[0], 0)
            self.assertTrue(link.is_symlink())
            self.assertIn('pipeline:', path.read_text())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)

    def test_out_to_a_device(self):
        self.assertEqual(run('emit-yaml', *FLAGS, '--out', os.devnull)[0], 0)


class Closed(io.StringIO):
    """A pipe whose reader has gone. It has no descriptor."""

    def write(self, text):
        raise BrokenPipeError


PIPES = ((0, ('design', '--preset', '2-way-active-monitor')),
         (0, ('verify', '--json', '--preset', '3-way-active-tower')),
         (0, ('emit-yaml', '--preset', '2.1-bookshelf-ported-sub')), (0, ('presets',)), (0, ('--help',)),
         (0, ('design', '--help')), (1, ('design', *FLAGS, '--crossover', '600')),
         (1, ('verify', '--json', *FLAGS, '--limiter', '0')),
         (1, ('emit-yaml', '--json', *FLAGS, '--crossover', '600')),
         (2, ('design', '--json', '--preset', 'none')))


class PipeTests(Case):
    @cases(PIPES)
    def test_in_process(self, row):
        err = io.StringIO()
        with contextlib.redirect_stdout(Closed()), contextlib.redirect_stderr(err):
            self.assertEqual(cde.main(list(row[1])), row[0])
        self.assertEqual(err.getvalue(), '')

    @cases(PIPES)
    def test_as_a_program(self, row):
        """A real pipe, also for the flush of the interpreter at its end."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.crossover_designer_engine', *row[1]],
                                  stdin=subprocess.DEVNULL, stdout=writer, stderr=subprocess.PIPE, cwd=ROOT, timeout=60)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stderr), (row[0], b''))

    def test_a_full_disk_is_no_verdict(self):
        full = Closed()
        full.write = mock.Mock(side_effect=OSError(28, 'No space left on device'))
        err = io.StringIO()
        with contextlib.redirect_stdout(full), contextlib.redirect_stderr(err):
            self.assertEqual(cde.main(['design', '--preset', '2-way-active-monitor']), 2)
        self.assertIn('cannot be written', err.getvalue())


def program(*argv, **options):
    """The command line as a program of its own."""
    options = {'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE, **options}
    return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.crossover_designer_engine', *argv],
                          stdin=subprocess.DEVNULL, cwd=ROOT, timeout=60, **options)


class ProgramTests(Case):
    PRESET = '--preset', '2-way-active-monitor'

    @cases((('design', 0, 'Verdict: PASS'), ('verify', 0, 'dsp_linter: PASS'), ('emit-yaml', 0, 'pipeline:')))
    def test_pass(self, row):
        done = program(row[0], *self.PRESET)
        self.assertEqual((done.returncode, done.stderr), (row[1], b''))
        self.assertIn(row[2], done.stdout.decode())

    def test_presets(self):
        done = program('presets', '--json')
        self.assertEqual((done.returncode, len(json.loads(done.stdout)['presets'])), (0, len(PRESETS)))

    @cases(('design', 'verify', 'emit-yaml'))
    def test_violation(self, action):
        done = program(action, *self.PRESET, '--crossover', '700')
        self.assertEqual(done.returncode, 1)
        self.assertNotIn(b'Traceback', done.stderr)
        self.assertNotIn(b'pipeline:', done.stdout)

    @cases(('design', 'verify', 'emit-yaml'))
    def test_bad_input(self, action):
        done = program(action, *self.PRESET, '--crossover', 'nan')
        self.assertEqual((done.returncode, done.stdout), (2, b''))
        self.assertRegex(done.stderr.decode(), r'\Aerror: [^\n]+\n\Z')

    @cases(((1, ('emit-yaml', *PRESET, '--limiter', '0')), (2, ('design', '--preset', 'none')), (2, ('none',))))
    def test_broken_stderr_keeps_the_status(self, row):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = program(*row[1], stderr=writer)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stdout), (row[0], b''))

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    @cases((('design', *PRESET), ('design', '--json', '--preset', 'none'), ('emit-yaml', *PRESET), ('--help',)))
    def test_full_disk_has_no_traceback(self, row):
        with open('/dev/full', 'wb') as full:
            done = program(*row, stdout=full)
        self.assertEqual(done.returncode, 2)
        self.assertRegex(done.stderr.decode(), r'\Aerror: [^\n]+\n\Z')

    def test_closed_stderr_does_not_move_errors_to_stdout(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(None):
            self.assertEqual(cde.main(['design', '--preset', 'none']), 2)
        self.assertEqual(out.getvalue(), '')

    def test_a_name_that_the_terminal_cannot_show(self):
        raw = io.BytesIO()
        with contextlib.redirect_stdout(io.TextIOWrapper(raw, encoding='ascii')):
            self.assertEqual(cde.main(['emit-yaml', *self.PRESET, '--name', 'Caf\u00e9 \u2603']), 0)
            self.assertEqual(parse_yaml(raw.getvalue().decode('ascii'))['title'], 'Caf\u00e9 \u2603')


# ---- random specs --------------------------------------------------------------------------------
def random_spec(rng, topology, alignment, rate):
    """A spec that is in every limit. Bessel sections lie below their corner, so those corners are higher."""
    result = {'topology': topology, 'alignment': alignment, 'sample_rate_hz': rate, 'enclosure': 'sealed',
              'limiter_dbfs': rng.uniform(-12.0, -0.1), 'play_minutes': rng.uniform(1, 240),
              'bands': {way.role: {'sensitivity_db': rng.uniform(78, 105), 'offset_ms': rng.uniform(0, 18)}
                        for way in cde.TOPOLOGIES[topology].ways}}
    lowest = 20.0
    if rng.random() < 0.5:
        tuning, subsonic = rng.uniform(20, 45), rng.choice(ALIGNMENTS)
        lowest = max(18.0, 0.7 * tuning) * rng.uniform(1.0, 1.2) * (1.6 if subsonic.startswith('BS') else 1)
        result.update(enclosure='ported', port_tuning_hz=tuning, subsonic_hpf_hz=lowest, subsonic_alignment=subsonic)
    tweeter = rng.uniform(1300 if alignment.startswith('BS') else 800, 5000)
    bass = 5 * lowest + rng.uniform(0, 60)      # a subsonic filter close by would bend the sum
    result['crossovers_hz'] = {'2.1': [bass], '2.2': [bass], '2-way-active': [tweeter],
                               '3-way-active': [bass + 100, max(tweeter, 8 * (bass + 100))]}[topology]
    return result


def random_valid(rng):
    return random_spec(rng, rng.choice(TOPOLOGIES), rng.choice(ALIGNMENTS), rng.choice(RATES))


def lint(item):
    """dsp_linter, called with the outputs as this test knows them and not as the module says."""
    system, config = item.system, parse_yaml(cde.to_yaml(item))
    bass = {'2.1': [2], '2.2': [2, 3]}.get(system.topology, [0, 1])
    tweeters = {'2-way-active': [2, 3], '3-way-active': [4, 5]}.get(system.topology)
    options = {'ported_sub_channels': bass, 'port_tuning_hz': system.port_tuning_hz} if (
        system.enclosure == 'ported') else {}
    return dsp_linter.lint_dsp_config(config, speaker_mode='biamp' if tweeters else system.topology,
                                      tweeter_channels=tweeters, **options)


class Properties(Case):
    def assert_safe(self, item):
        """Everything that is promised about a design that is given out."""
        config = cde.to_camilladsp_config(item)
        self.assertEqual(parse_yaml(cde.to_yaml(item)), config)
        checked = lint(item)
        self.assertEqual((checked['verdict'], checked['ok'], checked['violations']), ('pass', True, []))
        for band in item.report['bands']:
            self.assertLessEqual(band['pad_db'], 0.0)
            self.assertTrue(0.0 <= band['delay_ms'] <= 20.0, band['delay_ms'])
            for row in band['biquads']:
                root = cmath.sqrt(row['a1'] ** 2 - 4 * row['a2'])
                self.assertLess(max(abs(-row['a1'] + root), abs(-row['a1'] - root)) / 2, 1.0)
        for entry in config['filters'].values():
            values = entry['parameters']
            self.assertLessEqual(values.get('gain', 0.0), 0.0)
            self.assertTrue(0.0 <= values.get('delay', 0.0) <= 20.0)
            if entry['type'] == 'Limiter':
                self.assertTrue(-12.0 <= values['clip_limit'] <= -0.1)
        self.assertEqual(config['pipeline'][-1], {
            'type': 'Filter', 'names': ['safety_limiter'],
            'channels': list(range(config['devices']['playback']['channels']))})
        self.assertTrue(0 < item.report['play_minutes'] <= 240)
        json.dumps(item.report, allow_nan=False)


class ValidFuzzTests(Properties):
    @cases(TOPOLOGIES, ALIGNMENTS, RATES)
    def test_valid(self, topology, alignment, rate):
        rng = random.Random(f'valid {topology} {alignment} {rate}')
        for _ in range(3):
            values = random_spec(rng, topology, alignment, rate)
            with self.subTest(values):
                item = cde.design_crossover(values)
                self.assertEqual(item.report['violations'], [])
                self.assert_safe(item)
                bands = item.report['bands']
                self.assertEqual(max(band['pad_db'] for band in bands), 0)
                self.assertEqual(min(band['delay_ms'] for band in bands), 0)
                levels = [band['pad_db'] + band['sensitivity_db'] for band in bands]
                arrivals = [band['delay_ms'] + band['offset_ms'] for band in bands]
                self.assertLess(max(levels) - min(levels), 1e-5)
                self.assertLess(max(arrivals) - min(arrivals), 1e-5)

    def test_the_same_spec_gives_the_same_yaml(self):
        rng = random.Random('same')
        for _ in range(5):
            values = random_valid(rng)
            self.assertEqual(cde.to_yaml(values), cde.to_yaml(json.loads(json.dumps(values))))


def _in_band(rng, values, **changes):
    values['bands'][rng.choice(sorted(values['bands']))].update(changes)


def _low_tweeter(rng, values):
    corner = rng.choice((rng.uniform(100, 799), 799.999999))
    values.update(topology='2-way-active', enclosure='sealed', crossovers_hz=[corner], bands={})
    for key in ('port_tuning_hz', 'subsonic_hpf_hz', 'subsonic_alignment'):
        values.pop(key, None)


def _low_subsonic(rng, values):
    tuning = rng.uniform(20, 60)
    values.update(enclosure='ported', port_tuning_hz=tuning,
                  subsonic_hpf_hz=max(18, 0.7 * tuning) * rng.choice((rng.uniform(0.1, 0.99), 0.999999)))


def _boost(rng, values):
    _in_band(rng, values, eq=[{'type': rng.choice(cde.EQ_KINDS), 'freq_hz': 200, 'q': 0.7,
                               'gain_db': rng.choice((rng.uniform(0.001, 20), 1e-6))}])


# What each one does to a valid spec: a violation with this code.
UNSAFE = {
    'TWEETER_HPF_BELOW_FLOOR': _low_tweeter, 'SUBSONIC_HPF_BELOW_FLOOR': _low_subsonic, 'POSITIVE_GAIN': _boost,
    'POSITIVE_GAIN ': lambda rng, values: _in_band(rng, values, pad_db=rng.uniform(1e-6, 30)),
    'LIMITER_RANGE': lambda rng, values: values.update(limiter_dbfs=rng.choice(
        (rng.uniform(-100, -12.0001), rng.uniform(-0.0999, 20)))),
    'DELAY_RANGE': lambda rng, values: _in_band(rng, values, delay_ms=rng.choice(
        (rng.uniform(20.0001, 900), rng.uniform(-900, -0.0001)))),
    'PLAY_CAP': lambda rng, values: values.update(play_minutes=rng.choice(
        (rng.uniform(240.0001, 1e5), rng.uniform(-1e5, 0), 0)))}
JUNK = (NAN, INF, -INF, True, False, None, '80', '', [], {}, [[]], 1e308, -1e308, 10 ** 400)
NUMBERS = ('sample_rate_hz', 'limiter_dbfs', 'play_minutes', 'flatness_tolerance_db')
BAND_NUMBERS = ('sensitivity_db', 'pad_db', 'delay_ms')
# A spec that cannot be used at all.
UNUSABLE = {
    'number': lambda rng, values: values.update({rng.choice(NUMBERS): rng.choice(JUNK)}),
    'crossover': lambda rng, values: values['crossovers_hz'].__setitem__(-1, rng.choice((*JUNK, -80, 0, 19.9, 1e5))),
    'band number': lambda rng, values: _in_band(rng, values, **{rng.choice(BAND_NUMBERS): rng.choice(JUNK)}),
    'topology': lambda rng, values: values.update(topology=rng.choice(('4-way', '2.0', '', None, 21, ['2.1']))),
    'alignment': lambda rng, values: values.update(alignment=rng.choice(('LR3', 'lr4', 'BW1', '', None, 4, {}))),
    'sample rate': lambda rng, values: values.update(sample_rate_hz=rng.choice((0, -48000, 8000, 88200, 48000.5))),
    'unknown key': lambda rng, values: values.update({f'limiter_{rng.randrange(99)}': -1}),
    'unknown band': lambda rng, values: values['bands'].update(rear={}),
    'missing': lambda rng, values: values.pop(rng.choice(('topology', 'crossovers_hz')))}


class HostileFuzzTests(Properties):
    def command(self, values, folder):
        """The exit status for a spec in a file, with an action chosen by its content."""
        path = Path(folder, 'spec.json')
        path.write_text(json.dumps(values), encoding='utf-8')
        status, out, err = run('emit-yaml', '--spec', str(path))
        self.assertNotIn('Traceback', out + err)
        self.assertEqual((status == 0, status == 0), (bool(out), not err))
        return status, err

    @cases(tuple(UNSAFE), range(12))
    def test_unsafe_is_status_1(self, name, seed):
        rng = random.Random(f'unsafe {name} {seed}')
        values = random_valid(rng)
        UNSAFE[name](rng, values)
        with tempfile.TemporaryDirectory() as folder:
            status, err = self.command(values, folder)
        self.assertEqual(status, 1, err)
        self.assertIn(name.strip(), err)
        with self.assertRaises(cde.CrossoverSafetyError):
            cde.to_yaml(values)

    @cases(tuple(UNUSABLE), range(12))
    def test_unusable_is_status_2(self, name, seed):
        rng = random.Random(f'unusable {name} {seed}')
        values = random_valid(rng)
        UNUSABLE[name](rng, values)
        self.refused(values)
        with tempfile.TemporaryDirectory() as folder:
            status, err = self.command(values, folder)
        self.assertEqual(status, 2, err)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    @cases(range(150))
    def test_anything_is_safe_or_refused(self, seed):
        """Any values in any place: whatever is not refused keeps every promise."""
        rng = random.Random(f'anything {seed}')
        values = random_valid(rng)
        numbers = (0, -0.0, 1e-300, 5e-324, -1, 0.1, 18, 20, 80, 240, 799.9, 800, 2000, 9999, 48000)
        band = rng.choice(sorted(values['bands']))
        for _ in range(rng.randint(1, 3)):
            target, keys = rng.choice(((values, cde.SPEC_KEYS), (values['bands'], (band,)),
                                       (values['bands'].get(band), cde.BAND_KEYS)))
            if isinstance(target, dict):
                target[rng.choice(keys)] = rng.choice((*JUNK, *numbers, *ALIGNMENTS, 'auto', 'inverted', 'ported',
                                                       {'freq_hz': rng.choice(numbers)}, [rng.choice(numbers)]))
            if not isinstance(values['bands'], dict):
                break
        try:
            item = cde.design_crossover(values)
        except cde.CrossoverDesignError as error:
            self.assertTrue(error.message)
            return
        json.dumps(item.report, allow_nan=False)
        if item.ok:
            self.assert_safe(item)
        else:
            with self.assertRaises(cde.CrossoverSafetyError):
                cde.to_yaml(item)


# ---- no values of a host -------------------------------------------------------------------------
HOST_VALUES = (re.compile(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])'), re.compile(r'/(?:home|Users|root)/', re.I),
               re.compile(r'(?<![0-9a-f])[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}(?![0-9a-f])', re.I),
               re.compile(r'\w\.(?:local|lan)\b', re.I),
               runpy.run_path(str(ROOT / 'scripts/check-no-host-values.py'))['PATTERN'])


class HostValueTests(Case):
    def clean(self, text):
        self.assertEqual([pattern.pattern for pattern in HOST_VALUES if pattern.search(text)], [])

    @cases(PRESETS)
    def test_presets(self, name):
        item = cde.design_crossover(cde.preset_spec(name))
        self.clean(cde.to_yaml(item))
        self.clean(json.dumps(item.report))

    def test_random_designs(self):
        rng = random.Random('host')
        for _ in range(10):
            text = cde.to_yaml(random_valid(rng))
            self.clean(text)
            self.assertEqual(set(re.findall(r'device: (.*)', text)),
                             {'"hw:CAPTURE_PLACEHOLDER"', '"hw:PLAYBACK_PLACEHOLDER"'})

    def test_files(self):
        """The check of the repository reads tracked files only, so new ones are read here."""
        for path in (MODULE, GUIDE):
            self.clean(path.read_text(encoding='utf-8'))


# ---- the guide -----------------------------------------------------------------------------------
class GuideTests(Case):
    TEXT = GUIDE.read_text(encoding='utf-8')
    PROGRAM = ['python3', '-m', 'garage_audio.crossover_designer_engine']

    def test_every_command_prints_what_the_guide_shows(self):
        """A console block is a command after "$ " and what it prints; "..." stands for lines left out."""
        blocks = re.findall(r'^```console\n(.*?)^```$', self.TEXT, re.S | re.M)
        self.assertGreaterEqual(len(blocks), 6)
        for block in blocks:
            command, wanted = re.fullmatch(r'\$ ((?:[^\n]*\\\n)*[^\n]*\n)(.*)', block, re.S).groups()
            argv = shlex.split(command.replace('\\\n', ' '))
            with self.subTest(command):
                self.assertEqual(argv[:3], self.PROGRAM)
                _, out, err = run(*argv[3:])
                pattern = '.*'.join(map(re.escape, f'\n{wanted}'.split('\n...\n')))
                self.assertRegex(f'\n{out + err}', re.compile(rf'\A{pattern}\Z', re.S))

    def test_every_other_command_is_accepted(self):
        blocks = re.findall(r'^ *```sh\n(.*?)^ *```$', self.TEXT, re.S | re.M)
        before = os.getcwd()
        with tempfile.TemporaryDirectory() as folder:
            os.chdir(folder)
            try:
                Path('my-speakers.json').write_text(json.dumps(cde.preset_spec('2-way-active-monitor')))
                count = 0
                for line in '\n'.join(blocks).replace('\\\n', ' ').splitlines():
                    argv = shlex.split(line, comments=True)
                    if argv[:3] == self.PROGRAM:
                        count += 1
                        with self.subTest(line):
                            self.assertEqual(run(*argv[3:argv.index('>') if '>' in argv else None])[0], 0)
            finally:
                os.chdir(before)
        self.assertGreater(count, 3)

    def test_python_examples_run(self):
        for block in re.findall(r'^```python\n(.*?)^```$', self.TEXT, re.S | re.M):
            with contextlib.redirect_stdout(io.StringIO()):
                exec(compile(block, str(GUIDE), 'exec'), {})

    def test_every_name_is_in_the_guide(self):
        for name in (*TOPOLOGIES, *ALIGNMENTS, *cde.SPEC_KEYS, *cde.BAND_KEYS):
            self.assertTrue(f'`{name}`' in self.TEXT, name)
        for name in PRESETS:
            self.assertTrue(name in self.TEXT, name)

    def test_the_spec_file_passes(self):
        blocks = re.findall(r'^```json\n(.*?)^```$', self.TEXT, re.S | re.M)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(cde.design_crossover(json.loads(blocks[0])).report['verdict'], 'pass')


class ModuleTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_the_standard_library_and_this_package(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        own = {name for name in names if name.startswith('garage_audio.')}
        self.assertEqual(own, {'garage_audio.dsp_linter', 'garage_audio.target_curves'})
        self.assertLessEqual(names - own, sys.stdlib_module_names)
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'http', 'ctypes'})

    def test_reports_say_that_nothing_was_applied(self):
        result = report()
        self.assertEqual((result['applied'], result['live_sound_changed']), (False, False))
        json.dumps(result, allow_nan=False)

    def test_presets_have_descriptions_and_copies(self):
        cde.preset_spec(PRESETS[0])['bands'].clear()
        self.assertTrue(cde.preset_spec(PRESETS[0])['bands'])
        self.assertEqual(tuple(cde.PRESETS), PRESETS)


if __name__ == '__main__':
    unittest.main()
