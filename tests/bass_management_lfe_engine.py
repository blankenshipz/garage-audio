"""Tests of the bass management engine. Synthetic, standard library only.

Expected numbers are derived here from the textbook formulas (linear amplitudes and analog Butterworth and
Linkwitz-Riley prototypes), not taken from the helpers of the module. Nothing here plays sound or contacts a host.
"""
import ast
import cmath
import contextlib
import io
import itertools
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import bass_management_lfe_engine as bm
from garage_audio import dsp_linter

DOC = ROOT / 'docs/bass-management-lfe-engine.md'
MODULE = 'garage_audio.bass_management_lfe_engine'
NAN, INF = float('nan'), float('inf')
TOPOLOGIES = ('2.1', '2.2-dual-mono', '2.2-stereo', '5.1')
SLOPES = ('LR2', 'LR4', 'BW2', 'BW4')
LFE_AMPLITUDE = math.sqrt(10)      # +10 dB
# mains summed into one sub, and whether an LFE channel is added: the coherent peak as a linear amplitude
PEAKS = {('2.1', False): 2, ('2.1', True): 2 + LFE_AMPLITUDE, ('2.2-dual-mono', False): 2,
         ('2.2-dual-mono', True): 2 + LFE_AMPLITUDE, ('2.2-stereo', False): 1,
         ('2.2-stereo', True): 1 + LFE_AMPLITUDE, ('5.1', True): 5 + LFE_AMPLITUDE}


def analog(slope, kind, corner, freq):
    """The analog prototype response: independent of the digital biquads of the module."""
    s = 1j * freq / corner

    def second(q):
        return (s * s if kind == 'high' else 1) / (s * s + s / q + 1)

    if slope == 'LR2':
        return second(0.5)
    if slope == 'BW2':
        return second(math.sqrt(0.5))
    if slope == 'LR4':
        return second(math.sqrt(0.5)) ** 2
    return second(0.541196100146197) * second(1.3065629648763764)


def analog_loss(slope, inverted, delay_ms, freq, corner=80.0, subsonic=None):
    """Summation loss in dB at one frequency, from the analog prototypes."""
    high = analog(slope, 'high', corner, freq)
    low = analog(slope, 'low', corner, freq) * cmath.exp(-2j * math.pi * freq * delay_ms / 1000)
    if subsonic:
        low *= analog('BW4', 'high', subsonic, freq)
    low = -low if inverted else low
    return -20 * math.log10(max(abs(high + low) / (abs(high) + abs(low)), 1e-6))


def codes(report):
    return [item['code'] for item in report['findings']]


def run(*argv, **kwargs):
    return subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120, **kwargs)


def call(*argv):
    """main() in this process: (status, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = bm.main(list(argv))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def read_yaml(text):
    """The block YAML that the module writes: maps, lists of maps, and JSON values."""
    lines = [line for line in text.split('\n') if line.strip() and not line.startswith(('#', '---'))]

    def block(position, indent):
        if lines[position].lstrip().startswith('- '):
            items = []
            while position < len(lines) and lines[position].startswith(' ' * indent + '- '):
                lines[position] = ' ' * (indent + 2) + lines[position][indent + 2:]
                item, position = block(position, indent + 2)
                items.append(item)
            return items, position
        table = {}
        while position < len(lines) and len(lines[position]) - len(lines[position].lstrip()) == indent \
                and not lines[position].lstrip().startswith('- '):
            key, _, value = lines[position].strip().partition(':')
            position += 1
            if value.strip():
                table[key] = json.loads(value)
            else:
                deeper = len(lines[position]) - len(lines[position].lstrip())
                table[key], position = block(position, deeper)
        return table, position

    value, end = block(0, 0)
    assert end == len(lines), lines[end]
    return value


class HeadroomTests(unittest.TestCase):
    def test_sum_of_every_layout(self):
        for (topology, lfe), peak in PEAKS.items():
            with self.subTest(topology=topology, lfe=lfe):
                report = bm.analyze_design({'topology': topology, 'lfe': lfe})
                head = report['headroom']
                self.assertAlmostEqual(head['correlated_gain_db'], 20 * math.log10(peak), places=3)
                mains = 5 if topology == '5.1' else 1 if topology == '2.2-stereo' else 2
                power = math.sqrt(mains + (10 if lfe else 0))
                self.assertAlmostEqual(head['uncorrelated_gain_db'], 20 * math.log10(power), places=3)
                self.assertLessEqual(head['trim_db'], -20 * math.log10(peak) + 1e-9)
                self.assertGreater(head['trim_db'], -20 * math.log10(peak) - 0.0002)
                self.assertNotIn('DIGITAL_SUM_CLIPPING_FAIL', codes(report))

    def test_published_figures(self):
        for name, value, expected in (
                ('two mains', bm.sum_headroom(2)['correlated_gain_db'], 6.0206),
                ('two mains power', bm.sum_headroom(2)['uncorrelated_gain_db'], 3.0103),
                ('5.1 peak', bm.sum_headroom(5, True)['correlated_gain_db'], 18.2365),
                ('5.1 power', bm.sum_headroom(5, True)['uncorrelated_gain_db'], 11.7609),
                ('2.1 with LFE', bm.sum_headroom(2, True)['correlated_gain_db'], 14.2569),
                ('one and LFE', bm.sum_headroom(1, True)['correlated_gain_db'], 12.3864)):
            with self.subTest(name):
                self.assertAlmostEqual(value, expected, places=2)

    def test_emitted_trims_never_leave_a_sum_above_full_scale(self):
        for mains in range(1, 9):
            for offset in (None, 0.0, 0.1, 3.0, 6.0, 7.77, 9.9999, 10.0):
                with self.subTest(mains=mains, offset=offset):
                    result = bm.sum_headroom(mains, offset is not None, offset or 0.0)
                    total = mains * 10 ** (result['trim_db'] / 20)
                    if offset is not None:
                        total += 10 ** (result['lfe_gain_db'] / 20)
                        self.assertLessEqual(result['lfe_gain_db'], 0.0)
                    self.assertLessEqual(total, 1.0)
                    self.assertGreater(total, 0.9999)
                    self.assertLessEqual(result['trim_db'], 0.0)
                    self.assertEqual(result['trim_db'], round(result['trim_db'], 4))

    def test_minus_six_point_oh_two_still_clips(self):
        report = bm.analyze_design({'sum_trim_db': -6.02})
        self.assertIn('DIGITAL_SUM_CLIPPING_FAIL', codes(report))
        self.assertGreater(2 * 10 ** (-6.02 / 20), 1.0)
        self.assertEqual(report['verdict'], 'fail')

    def test_both_sides_of_the_clipping_limit(self):
        for (topology, lfe), peak in PEAKS.items():
            exact = -20 * math.log10(peak)
            for step, clips in ((-1.0, False), (-0.001, False), (0.001, True), (1.0, True)):
                if exact + step > 0:
                    continue
                with self.subTest(topology=topology, lfe=lfe, step=step):
                    report = bm.analyze_design({'topology': topology, 'lfe': lfe, 'sum_trim_db': exact + step})
                    self.assertEqual('DIGITAL_SUM_CLIPPING_FAIL' in codes(report), clips)

    def test_uncorrelated_figure_never_relaxes_the_trim(self):
        report = bm.analyze_design({'sum_trim_db': -3.0103})
        self.assertIn('DIGITAL_SUM_CLIPPING_FAIL', codes(report))

    def test_lfe_offsets(self):
        for offset in (0, 2.5, 5, 7.5, 10):
            with self.subTest(offset=offset):
                head = bm.analyze_design({'topology': '5.1', 'lfe_offset_db': offset})['headroom']
                self.assertAlmostEqual(head['correlated_gain_db'], 20 * math.log10(5 + 10 ** (offset / 20)), places=3)
                self.assertAlmostEqual(head['lfe_gain_db'] - head['trim_db'], offset, places=3)

    def test_clip_wording_for_a_boosting_lfe_gain(self):
        report = bm.analyze_design({'topology': '5.1', 'sum_trim_db': -5.0})
        self.assertIn('BOOST_GAIN_FAIL', codes(report))
        self.assertIn('DIGITAL_SUM_CLIPPING_FAIL', codes(report))


class BlendTests(unittest.TestCase):
    def test_summation_loss_matches_the_analog_prototypes(self):
        # At 80 Hz the bilinear transform at 48 kHz is all but analog.
        for slope, inverted, delay in itertools.product(SLOPES, (False, True), (0.0, 1.0, 3.0, 6.0, 12.0)):
            with self.subTest(slope=slope, inverted=inverted, delay=delay):
                blend = bm.analyze_design({'slope': slope, 'sub_polarity': 'inverted' if inverted else 'normal',
                                           'sub_delay_ms': delay})['blend']
                grid = [20 * 15 ** (index / 800) for index in range(801)] + [80.0]
                expected = max(analog_loss(slope, inverted, delay, freq) for freq in grid)
                if expected > 30:
                    self.assertGreater(blend['summation_loss_db'], 30)
                else:
                    self.assertAlmostEqual(blend['summation_loss_db'], expected, delta=0.15 + expected / 50)

    def test_correct_polarity_depends_on_the_slope(self):
        right = {'LR2': 'inverted', 'LR4': 'normal', 'BW2': 'inverted', 'BW4': 'normal'}
        for slope, polarity in itertools.product(SLOPES, ('normal', 'inverted')):
            for corner in (40.0, 60.0, 80.0, 100.0):
                with self.subTest(slope=slope, polarity=polarity, corner=corner):
                    report = bm.analyze_design({'slope': slope, 'sub_polarity': polarity, 'crossover_hz': corner})
                    if polarity == right[slope]:
                        self.assertEqual(report['verdict'], 'pass')
                    else:
                        self.assertIn('POLARITY_CANCELLATION_FAIL', codes(report))

    def test_level_at_the_corner(self):
        # LR: both arms at half, in phase. Butterworth: both at 0.707; second order with one inverted +3 dB too.
        for slope, polarity, expected in (('LR2', 'inverted', 0.0), ('LR4', 'normal', 0.0),
                                          ('BW2', 'inverted', 3.0103), ('BW4', 'normal', 3.0103)):
            with self.subTest(slope=slope):
                blend = bm.analyze_design({'slope': slope, 'sub_polarity': polarity})['blend']
                self.assertAlmostEqual(blend['sum_at_crossover_db'], expected, places=2)

    def test_response_table(self):
        blend = bm.analyze_design({})['blend']
        for row in blend['response']:
            with self.subTest(freq=row['freq_hz']):
                high = analog('LR4', 'high', 80, row['freq_hz'])
                low = analog('LR4', 'low', 80, row['freq_hz'])
                self.assertAlmostEqual(row['mains_db'], 20 * math.log10(abs(high)), delta=0.05)
                self.assertAlmostEqual(row['sub_db'], 20 * math.log10(abs(low)), delta=0.05)
                self.assertAlmostEqual(row['sum_db'], 20 * math.log10(abs(high + low)), delta=0.02)

    def test_delay_and_arrival_lead_cancel_each_other(self):
        for value in (0.0, 0.5, 2.0, 7.0, 13.0, 20.0):
            with self.subTest(value=value):
                blend = bm.analyze_design({'sub_delay_ms': value, 'sub_arrival_lead_ms': value})['blend']
                self.assertEqual(blend['summation_loss_db'], 0.0)

    def test_subsonic_filter_is_part_of_the_sum(self):
        for subsonic in (18.0, 22.0, 25.0, 30.0):
            with self.subTest(subsonic=subsonic):
                blend = bm.analyze_design({'subsonic_hz': subsonic})['blend']
                grid = [20 * 15 ** (index / 800) for index in range(801)]
                expected = max(analog_loss('LR4', False, 0, freq, subsonic=subsonic) for freq in grid)
                self.assertGreater(blend['summation_loss_db'], 0.3)
                self.assertAlmostEqual(blend['summation_loss_db'], expected, delta=0.1)

    def test_ripple_is_the_spread_around_the_crossover(self):
        for slope in ('BW4', 'BW2'):
            with self.subTest(slope=slope):
                polarity = 'inverted' if slope == 'BW2' else 'normal'
                blend = bm.analyze_design({'slope': slope, 'sub_polarity': polarity})['blend']
                levels = [20 * math.log10(abs(analog(slope, 'high', 80, f) + analog(slope, 'low', 80, f) *
                                              (-1 if slope == 'BW2' else 1))) for f in range(40, 161)]
                self.assertAlmostEqual(blend['ripple_db'], max(levels) - min(levels), delta=0.05)
                self.assertEqual(blend['band_hz'], [40.0, 160.0])

    def test_band_is_clipped_to_the_analysis_range(self):
        for corner, band in ((40, [20.0, 80.0]), (100, [50.0, 200.0]), (200, [100.0, 300.0])):
            with self.subTest(corner=corner):
                self.assertEqual(bm.analyze_design({'crossover_hz': corner})['blend']['band_hz'], band)

    def test_thresholds_of_the_cancellation_verdict(self):
        for loss, status in ((0, 'pass'), (1.4999, 'pass'), (1.5, 'pass'), (1.5001, 'warn'), (5.9999, 'warn'),
                             (6.0, 'warn'), (6.0001, 'fail'), (120, 'fail')):
            with self.subTest(loss=loss):
                self.assertEqual(bm.cancellation_status(loss), status)

    def test_a_moderate_delay_warns(self):
        report = bm.analyze_design({'sub_delay_ms': 3.0})
        self.assertEqual(report['verdict'], 'warn')
        self.assertIn('POLARITY_CANCELLATION_WARN', codes(report))

    def test_bi_amped_mains_add_their_all_pass_phase(self):
        for corner in (800, 1500, 3000):
            with self.subTest(corner=corner):
                blend = bm.analyze_design({'biamp': True, 'tweeter_hpf_hz': corner})['blend']
                self.assertGreater(blend['summation_loss_db'], 0.0)
                self.assertLess(blend['summation_loss_db'], 0.5)

    def test_bi_amped_mains_follow_the_emitted_chains(self):
        design = {'biamp': True, 'tweeter_hpf_hz': 800}
        config = bm.build_config(design)
        chains = {channel: step['names'] for step in config['pipeline'][1:] for channel in step['channels']}
        labels = config['mixers']['bass_management']['labels']
        arms = bm._arms(bm.normalize_design(design))

        def chain(label, freq):
            total = 1
            for name in chains[labels.index(label)]:
                item = config['filters'][name]
                if item['type'] == 'BiquadCombo':
                    values = item['parameters']
                    self.assertEqual((values['type'][:13], values['order']), ('LinkwitzRiley', 4))
                    total *= analog('LR4', 'high' if values['type'].endswith('Highpass') else 'low',
                                    values['freq'], freq)
            return total

        for freq in (40, 80, 160, 250, 300):
            with self.subTest(freq=freq):
                expected = chain('left_woofer', freq) + chain('left_tweeter', freq)
                self.assertLess(abs(arms(freq)[0] - expected), 0.003)

    def test_sub_eq_is_part_of_the_sub_arm(self):
        base = bm.analyze_design({})['blend']['response']
        cut = {'type': 'Peaking', 'freq_hz': 50, 'q': 4, 'gain_db': -6}
        for row, other in zip(base, bm.analyze_design({'sub_eq': [cut]})['blend']['response']):
            if row['freq_hz'] == 50:
                self.assertAlmostEqual(other['sub_db'], row['sub_db'] - 6, delta=0.001)


class BoundTests(unittest.TestCase):
    def check(self, design, code, fails):
        report = bm.analyze_design(design)
        self.assertEqual(code in codes(report), fails, (design, codes(report)))
        if fails:
            self.assertEqual(report['verdict'], 'fail')
            with self.assertRaises(bm.BassError) as caught:
                bm.build_config(design)
            self.assertEqual(caught.exception.code, 'unsafe_design')

    def test_both_sides_of_every_limit(self):
        shelf = {'type': 'Lowshelf', 'freq_hz': 40, 'q': 0.7, 'gain_db': -3}
        peak = {'type': 'Peaking', 'freq_hz': 40, 'q': 4, 'gain_db': -3}
        biamp = {'biamp': True}
        cases = [
            ('BOOST_GAIN_FAIL', {'sub_eq': [{**peak, 'gain_db': 0}]}, False),
            ('BOOST_GAIN_FAIL', {'sub_eq': [{**peak, 'gain_db': 0.001}]}, True),
            ('BOOST_GAIN_FAIL', {'sub_eq': [{**shelf, 'gain_db': 3}]}, True),
            ('BOOST_GAIN_FAIL', {'sum_trim_db': 0.001}, True),
            ('BOOST_GAIN_FAIL', {'topology': '2.2-stereo', 'sum_trim_db': 0}, False),
            ('SHELF_Q_FAIL', {'sub_eq': [{**shelf, 'q': 0.7071}]}, False),
            ('SHELF_Q_FAIL', {'sub_eq': [{**shelf, 'q': 0.7072}]}, True),
            ('SHELF_Q_FAIL', {'sub_eq': [{**shelf, 'type': 'Highshelf', 'q': 1}]}, True),
            ('SHELF_Q_FAIL', {'sub_eq': [peak]}, False),
            ('LIMITER_RANGE_FAIL', {'limiter_dbfs': -12.0}, False),
            ('LIMITER_RANGE_FAIL', {'limiter_dbfs': -12.001}, True),
            ('LIMITER_RANGE_FAIL', {'limiter_dbfs': -0.1}, False),
            ('LIMITER_RANGE_FAIL', {'limiter_dbfs': -0.099}, True),
            ('LIMITER_RANGE_FAIL', {'limiter_dbfs': 0}, True),
            ('SWEEP_CEILING_FAIL', {'sweep_ceiling_dbfs': -12.0}, False),
            ('SWEEP_CEILING_FAIL', {'sweep_ceiling_dbfs': -11.999}, True),
            ('IDENTIFY_CEILING_FAIL', {'identify_ceiling_dbfs': -20.0}, False),
            ('IDENTIFY_CEILING_FAIL', {'identify_ceiling_dbfs': -19.999}, True),
            ('SUB_DELAY_FAIL', {'sub_delay_ms': 0}, False),
            ('SUB_DELAY_FAIL', {'sub_delay_ms': -0.001}, True),
            ('SUB_DELAY_FAIL', {'sub_delay_ms': 20.0}, False),
            ('SUB_DELAY_FAIL', {'sub_delay_ms': 20.001}, True),
            ('PLAY_CAP_FAIL', {'play_cap_min': 240}, False),
            ('PLAY_CAP_FAIL', {'play_cap_min': 240.001}, True),
            ('TWEETER_HPF_FAIL', biamp, True),
            ('TWEETER_HPF_FAIL', {**biamp, 'tweeter_hpf_hz': 799.999}, True),
            ('TWEETER_HPF_FAIL', {**biamp, 'tweeter_hpf_hz': 800.0}, False),
            ('PORTED_SUBSONIC_FAIL', {'ported_fb_hz': 32}, True),
            ('PORTED_SUBSONIC_FAIL', {'ported_fb_hz': 32, 'subsonic_hz': 22.4}, False),
            ('PORTED_SUBSONIC_FAIL', {'ported_fb_hz': 32, 'subsonic_hz': 22.399}, True),
            ('PORTED_SUBSONIC_FAIL', {'ported_fb_hz': 20, 'subsonic_hz': 18.0}, False),
            ('PORTED_SUBSONIC_FAIL', {'ported_fb_hz': 20, 'subsonic_hz': 17.999}, True),
            ('SUBSONIC_ABOVE_CROSSOVER_FAIL', {'subsonic_hz': 80}, True),
            ('SUBSONIC_ABOVE_CROSSOVER_FAIL', {'subsonic_hz': 30}, False),
            ('HIGH_CROSSOVER_LOCALIZATION_WARN', {'crossover_hz': 100}, False),
        ]
        for code, design, fails in cases:
            with self.subTest(code=code, design=design):
                self.check(design, code, fails)
        self.assertIn('HIGH_CROSSOVER_LOCALIZATION_WARN', codes(bm.analyze_design({'crossover_hz': 100.001})))

    def test_subsonic_floor_of_every_tuning(self):
        for fb in range(15, 81):
            with self.subTest(fb=fb):
                floor = max(18.0, fb * 7 / 10)
                self.assertEqual(bm.subsonic_floor_hz(fb), floor)
                design = {'ported_fb_hz': fb, 'crossover_hz': 120}
                self.assertNotIn('PORTED_SUBSONIC_FAIL', codes(bm.analyze_design({**design, 'subsonic_hz': floor})))
                self.assertIn('PORTED_SUBSONIC_FAIL',
                              codes(bm.analyze_design({**design, 'subsonic_hz': floor - 0.01})))


class AdversarialTests(unittest.TestCase):
    NUMBERS = ('crossover_hz', 'sub_delay_ms', 'sub_arrival_lead_ms', 'sum_trim_db', 'lfe_offset_db', 'ported_fb_hz',
               'subsonic_hz', 'tweeter_hpf_hz', 'limiter_dbfs', 'sweep_ceiling_dbfs', 'identify_ceiling_dbfs',
               'play_cap_min')

    def refused(self, design):
        with self.assertRaises(bm.BassError):
            bm.analyze_design(design)
        with self.assertRaises(bm.BassError):
            bm.build_config(design)

    def test_numbers_that_are_no_numbers(self):
        for field, value in itertools.product(self.NUMBERS, (NAN, INF, -INF, True, False, '1', [1], {}, 10 ** 400,
                                                             -10 ** 400)):
            with self.subTest(field=field, value=type(value).__name__):
                self.refused({'biamp': True, field: value})

    def test_eq_fields(self):
        good = {'type': 'Peaking', 'freq_hz': 40, 'q': 2, 'gain_db': -3}
        for key, value in itertools.product(('freq_hz', 'q', 'gain_db'), (NAN, INF, -INF, True, None, '3')):
            with self.subTest(key=key, value=value):
                self.refused({'sub_eq': [{**good, key: value}]})
        for bad in ([good] * 9, 'x', [1], [{}], [{**good, 'extra': 1}], [{**good, 'type': 'Free'}],
                    [{**good, 'type': ['Peaking']}], {'a': good}):
            with self.subTest(bad=str(bad)[:40]):
                self.refused({'sub_eq': bad})

    def test_wrong_fields(self):
        for design in ([], None, 'x', {'nope': 1}, {'topology': 'mono'}, {'topology': ['2.1']}, {'slope': {}},
                       {'sub_polarity': 0}, {'biamp': 1}, {'lfe': 'yes'}, {'topology': '5.1', 'lfe': False},
                       {'topology': '5.1', 'biamp': True}, {'tweeter_hpf_hz': 2000}, {'crossover_hz': None},
                       {'crossover_hz': 39.9}, {'crossover_hz': 200.1}, {'play_cap_min': 0}, {1: 2}):
            with self.subTest(design=str(design)):
                self.refused(design)

    def load(self, data):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'design.json'
            path.write_bytes(data)
            return call('analyze', '--input', str(path), '--json')

    def test_hostile_files(self):
        deep = 100_000
        for name, data in (
                ('nan', b'{"crossover_hz": NaN}'), ('infinity', b'{"crossover_hz": Infinity}'),
                ('overflow', b'{"crossover_hz": 1e999}'), ('bool', b'{"crossover_hz": true}'),
                ('huge int', b'{"crossover_hz": ' + b'9' * 6000 + b'}'),
                ('deep arrays', b'[' * 30_000), ('deep objects', b'{"a":' * 9 + b'1' + b'}' * 9),
                ('deeper than the parser', b'[' * deep), ('oversized', b'{}' + b' ' * bm.MAX_INPUT_BYTES),
                ('not utf-8', b'\xff\xfe{'), ('not json', b'{'), ('empty', b''), ('a list', b'[]'),
                ('twice', b'{"slope": "LR4", "slope": "LR2"}'), ('unknown', b'{"gain": 1}')):
            with self.subTest(name):
                status, out, err = self.load(data)
                self.assertEqual((status, err), (2, ''))
                self.assertIn('message', json.loads(out))

    def test_recursion_error_does_not_escape(self):
        with mock.patch.object(bm.json, 'loads', side_effect=RecursionError):
            status, out, _ = self.load(b'{}')
        self.assertEqual(status, 2)
        self.assertEqual(json.loads(out)['code'], 'invalid_file')

    def test_depth_counts_outside_strings_only(self):
        for text, depth in (('{}', 1), ('{"a":"[[[[[[[[[["}', 1), ('{"a":"\\"[["}', 1), ('[[[]]]', 3)):
            with self.subTest(text=text):
                self.assertEqual(bm._depth(text), depth)

    def test_unreadable_files(self):
        with tempfile.TemporaryDirectory() as folder:
            fifo = os.path.join(folder, 'pipe')
            os.mkfifo(fifo)
            for path in (folder, fifo, os.path.join(folder, 'missing'), '/dev/zero', 'a\0b'):
                with self.subTest(path=path[-6:]):
                    with self.assertRaises(bm.BassError):
                        bm.load_design(path)


class ConfigTests(unittest.TestCase):
    def verify(self, design):
        """Emit the YAML, read it back and check the text that a user would load."""
        config = read_yaml(bm.config_yaml(design))
        self.assertEqual(config, bm.build_config(design))
        normal = bm.normalize_design(design)
        labels = config['mixers']['bass_management']['labels']
        tweeters = [i for i, label in enumerate(labels) if label.endswith('_tweeter')]
        fb = normal['ported_fb_hz']
        report = dsp_linter.lint_dsp_config(
            config, speaker_mode='biamp' if tweeters else None, tweeter_channels=tweeters or None,
            ported_sub_channels=None if fb is None else [i for i, x in enumerate(labels) if x.startswith('sub')],
            port_tuning_hz=fb)
        self.assertEqual((report['verdict'], report['warnings'], report['violations']), ('pass', [], []))
        for row in config['mixers']['bass_management']['mapping']:
            self.assertLessEqual(math.fsum(10 ** (s['gain'] / 20) for s in row['sources']), 1.0)
            self.assertTrue(all(s['gain'] <= 0 for s in row['sources']))
        for step in config['pipeline'][1:]:
            self.assertEqual(step['names'][-1], 'output_limiter')
        return config

    def test_every_layout_and_slope(self):
        right = {'LR2': 'inverted', 'LR4': 'normal', 'BW2': 'inverted', 'BW4': 'normal'}
        for topology, slope, corner in itertools.product(TOPOLOGIES, SLOPES, (60.0, 80.0, 90.0, 120.0)):
            with self.subTest(topology=topology, slope=slope, corner=corner):
                self.verify({'topology': topology, 'slope': slope, 'sub_polarity': right[slope],
                             'crossover_hz': corner})

    def test_every_protection_combination(self):
        eq = [{'type': 'Peaking', 'freq_hz': 45, 'q': 5, 'gain_db': -4},
              {'type': 'Lowshelf', 'freq_hz': 35, 'q': 0.7071, 'gain_db': -2}]
        for topology, lfe, fb, biamp in itertools.product(
                ('2.1', '2.2-dual-mono', '2.2-stereo'), (False, True), (None, 25, 32, 38), (False, True)):
            design = {'topology': topology, 'lfe': lfe, 'sub_eq': eq, 'sub_delay_ms': 1.0, 'sub_arrival_lead_ms': 1.0}
            if fb:
                design.update(ported_fb_hz=fb, subsonic_hz=bm.subsonic_floor_hz(fb))
            if biamp:
                design.update(biamp=True, tweeter_hpf_hz=800.0)
            with self.subTest(topology=topology, lfe=lfe, fb=fb, biamp=biamp):
                self.verify(design)

    def test_every_preset_that_does_not_fail(self):
        for name in bm.PRESETS:
            design = bm.preset_design(name)
            with self.subTest(name):
                if bm.analyze_design(design)['ok']:
                    self.verify(design)
                else:
                    with self.assertRaises(bm.BassError):
                        bm.config_yaml(design)

    def test_boundary_values_survive_the_text(self):
        for design in ({'limiter_dbfs': -0.1}, {'limiter_dbfs': -12}, {'sum_trim_db': -20 * math.log10(2)},
                       {'topology': '5.1', 'sum_trim_db': -18.23650001}, {'sub_delay_ms': 0.00001,
                        'sub_arrival_lead_ms': 0.00001}, {'ported_fb_hz': 37, 'subsonic_hz': 25.9}):
            with self.subTest(design=design):
                self.verify(design)

    def test_given_trims_are_rounded_toward_more_cut(self):
        config = bm.build_config({'sum_trim_db': -6.02060001})
        self.assertEqual(config['mixers']['bass_management']['mapping'][2]['sources'][0]['gain'], -6.0207)

    def test_sources_of_each_layout(self):
        for topology, expected in (('2.1', [[0, 1, 2]]), ('2.2-dual-mono', [[0, 1, 2], [0, 1, 2]]),
                                   ('2.2-stereo', [[0, 2], [1, 2]]), ('5.1', [[0, 1, 2, 4, 5, 3]])):
            with self.subTest(topology=topology):
                config = bm.build_config({'topology': topology, 'lfe': True})
                mixer = config['mixers']['bass_management']
                found = [[s['channel'] for s in row['sources']]
                         for row in mixer['mapping'] if mixer['labels'][row['dest']].startswith('sub')]
                self.assertEqual(found, expected)

    def test_the_second_check_finds_damage(self):
        design = {'biamp': True, 'tweeter_hpf_hz': 900, 'ported_fb_hz': 32, 'subsonic_hz': 23, 'sub_delay_ms': 1,
                  'sub_arrival_lead_ms': 1,
                  'sub_eq': [{'type': 'Lowshelf', 'freq_hz': 40, 'q': 0.7, 'gain_db': -3}]}
        good = bm.build_config(design)
        self.assertEqual(bm.check_emitted(good, design), [])

        def gain(c):
            c['mixers']['bass_management']['mapping'][4]['sources'][0]['gain'] = -6.0

        def damage(name, key, value):
            return lambda c: c['filters'][name]['parameters'].__setitem__(key, value)

        for index, hurt in enumerate((
                gain, damage('output_limiter', 'clip_limit', 0.0), damage('sub_delay', 'delay', 21),
                damage('sub_eq_1', 'gain', 1.0), damage('sub_eq_1', 'q', 1.0), damage('sub_eq_1', 'gain', NAN),
                damage('tweeter_highpass', 'freq', 700), damage('sub_subsonic', 'freq', 18),
                lambda c: c['pipeline'][-1]['names'].pop(),
                lambda c: c['pipeline'][2]['names'].remove('tweeter_highpass'))):
            with self.subTest(damage=index):
                config = json.loads(json.dumps(good))
                hurt(config)
                self.assertTrue(bm.check_emitted(config, design))

    def test_the_emitter_runs_the_linter(self):
        with mock.patch.object(bm, 'lint_dsp_config', return_value={'violations': ['bad'], 'warnings': []}):
            with self.assertRaises(bm.BassError):
                bm.build_config({})


class CommandLineTests(unittest.TestCase):
    def test_exit_status_of_every_preset_and_command(self):
        failing = {'unattenuated-lr-sum', 'inverted-polarity', 'unsafe-delay'}
        self.assertGreaterEqual(len(bm.PRESETS), 8)
        for name, command, as_json in itertools.product(bm.PRESETS, ('analyze', 'dsp-config'), (False, True)):
            with self.subTest(name=name, command=command, json=as_json):
                status, out, err = call(command, '--preset', name, *(['--json'] if as_json else []))
                self.assertEqual(status, int(name in failing))
                if as_json:
                    json.loads(out)
                    self.assertEqual(err, '')
                elif command == 'dsp-config' and name in failing:
                    self.assertEqual(out, '')
                    self.assertIn('refused:', err)

    def test_high_crossover_warns_with_status_zero(self):
        status, out, _ = call('analyze', '--preset', 'high-crossover')
        self.assertEqual(status, 0)
        self.assertIn('WARN', out)

    def test_all_compare_presets_thresholds(self):
        for argv, status in ((('analyze', '--all'), 1), (('compare', '--all'), 1), (('presets',), 0),
                             (('thresholds',), 0),
                             (('compare', '--preset', 'garage-21-lr4-80', '--preset', 'garage-22-stereo'), 0)):
            for more in ((), ('--json',)):
                with self.subTest(argv=argv, more=more):
                    found, out, err = call(*argv, *more)
                    self.assertEqual((found, err), (status, ''))
                    if more:
                        json.loads(out)

    def test_usage_errors(self):
        for argv in ((), ('analyze',), ('dsp-config',), ('compare',), ('compare', '--preset', 'biamp-21'),
                     ('analyze', '--preset', 'nope'), ('analyze', '--all', '--preset', 'biamp-21'),
                     ('analyze', '--preset', 'biamp-21', '--preset', 'biamp-21'), ('nope',),
                     ('analyze', '--pre', 'biamp-21'), ('dsp-config', '--all'),
                     ('analyze', '--input', '/nonexistent')):
            with self.subTest(argv=argv):
                status, out, err = call(*argv)
                self.assertEqual((status, out), (2, ''))
                self.assertEqual(err.count('\n'), 1)

    def test_input_goes_over_the_preset(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'design.json'
            path.write_text('{"sub_polarity": "inverted"}')
            status, out, _ = call('analyze', '--preset', 'garage-22-stereo', '--input', str(path), '--json')
            self.assertEqual(status, 1)
            self.assertEqual(json.loads(out)['design']['topology'], '2.2-stereo')
            self.assertEqual(call('compare', '--preset', 'biamp-21', '--input', str(path))[0], 1)

    def closed_pipe(self, *argv):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            return subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, stdin=subprocess.DEVNULL,
                                  stdout=writer, stderr=subprocess.PIPE, text=True, timeout=120)
        finally:
            os.close(writer)

    def test_a_closed_pipe_keeps_the_verdict(self):
        for argv, status in (
                (('analyze', '--preset', 'garage-21-lr4-80'), 0), (('analyze', '--preset', 'high-crossover'), 0),
                (('analyze', '--all'), 1), (('analyze', '--preset', 'unsafe-delay', '--json'), 1),
                (('compare', '--all'), 1), (('dsp-config', '--preset', 'biamp-21'), 0),
                (('dsp-config', '--preset', 'unsafe-delay', '--json'), 1), (('presets',), 0), (('thresholds',), 0),
                (('analyze', '--preset', 'nope', '--json'), 2), (('analyze', '--json'), 2), (('--help',), 0),
                (('analyze', '--help'), 0)):
            with self.subTest(argv=argv):
                done = self.closed_pipe(*argv)
                self.assertEqual((done.returncode, done.stderr), (status, ''))

    CLOSED_CASES = (
        (('analyze', '--preset', 'garage-21-lr4-80'), 0), (('dsp-config', '--preset', 'biamp-21'), 0),
        (('--help',), 0), (('analyze', '--help'), 0),
        (('analyze', '--preset', 'unsafe-delay'), 1), (('dsp-config', '--preset', 'unsafe-delay'), 1),
        (('dsp-config', '--preset', 'unsafe-delay', '--json'), 1),
        (('analyze', '--preset', 'nope'), 2), (('analyze', '--preset', 'nope', '--json'), 2),
        (('analyze', '--json'), 2), (('nope',), 2), ((), 2))

    def with_closed(self, closed, *argv):
        """Run with the streams in ``closed`` on one pipe whose reader is gone before the child starts."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            streams = {name: writer if name in closed else subprocess.PIPE for name in ('stdout', 'stderr')}
            return subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT, stdin=subprocess.DEVNULL,
                                  text=True, timeout=120, **streams)
        finally:
            os.close(writer)

    def test_a_closed_stderr_keeps_the_status(self):
        for argv, status in self.CLOSED_CASES:
            with self.subTest(argv=argv):
                normal = run(*argv)
                self.assertEqual(normal.returncode, status)
                if normal.returncode and '--json' not in argv and argv[:3] != ('analyze', '--preset', 'unsafe-delay'):
                    self.assertTrue(normal.stderr)      # an open stderr still gets the error
                done = self.with_closed(('stderr',), *argv)
                self.assertEqual((done.returncode, done.stdout), (status, normal.stdout))

    def test_one_closed_pipe_for_both_streams_keeps_the_status(self):
        for argv, status in self.CLOSED_CASES:
            with self.subTest(argv=argv):
                self.assertEqual(self.with_closed(('stdout', 'stderr'), *argv).returncode, status)

    def test_a_missing_stderr_does_not_move_errors_to_stdout(self):
        for argv, status in self.CLOSED_CASES:
            with self.subTest(argv=argv):
                done = subprocess.run([sys.executable, '-B', '-m', MODULE, *argv], cwd=ROOT,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, timeout=120,
                                      preexec_fn=lambda: os.close(2))
                self.assertEqual((done.returncode, done.stdout), (status, run(*argv).stdout))

    def test_compare_json_keeps_a_repeated_preset(self):
        status, out, _ = call('compare', '--preset', 'biamp-21', '--preset', 'biamp-21', '--preset', 'biamp-21',
                              '--json')
        self.assertEqual(status, 0)
        self.assertEqual(list(json.loads(out)), ['biamp-21', 'biamp-21#2', 'biamp-21#3'])

    def test_a_refusal_labels_warnings_as_warnings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'design.json'
            path.write_text('{"sub_delay_ms": 25, "crossover_hz": 150}')
            status, out, err = call('dsp-config', '--input', str(path))
        self.assertEqual((status, out), (1, ''))
        labels = {line.split(': ')[1]: line.split(': ')[0] for line in err.splitlines()}
        self.assertEqual(labels['SUB_DELAY_FAIL'], 'refused')
        self.assertEqual(labels['HIGH_CROSSOVER_LOCALIZATION_WARN'], 'warning')

    def test_runs_as_a_module(self):
        done = run('analyze', '--preset', 'garage-21-lr4-80')
        self.assertEqual((done.returncode, done.stderr), (0, ''))


class DocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding='utf-8')

    def test_cli_blocks_are_verbatim(self):
        blocks = re.findall(r'```sh\n(.*?)```\n+(?:<!--[^\n]*-->\n+)?```(?:text|yaml|json)\n(.*?)```', self.text, re.S)
        self.assertGreaterEqual(len(blocks), 8)
        for command, expected in blocks:
            with self.subTest(command=command.strip()):
                words = shlex.split(command.strip())
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                status, out, err = call(*words[3:])
                self.assertEqual(out + err, expected)

    def test_documented_bounds_and_links(self):
        for needle in ('-12.0', '-0.1 dBFS', '0.7071', '800 Hz', '240', '20 ms', 'max(18', '/issues', '/pulls'):
            with self.subTest(needle):
                self.assertIn(needle, self.text)
        self.assertNotIn('/discussions', self.text.lower())

    def test_headroom_table(self):
        rows = re.findall(r'^\| (2\.1|2\.2-dual-mono|2\.2-stereo|5\.1) \| (yes|no) \| ([+\d.]+) \| ([+\d.]+) \| '
                          r'(-?[\d.]+) \|', self.text, re.M)
        self.assertEqual(len(rows), len(PEAKS))
        for topology, lfe, peak, power, trim in rows:
            with self.subTest(topology=topology, lfe=lfe):
                linear = PEAKS[topology, lfe == 'yes']
                self.assertAlmostEqual(float(peak), 20 * math.log10(linear), delta=0.005)
                self.assertLessEqual(float(trim), -20 * math.log10(linear))
                self.assertGreater(float(trim), -20 * math.log10(linear) - 0.0002)

    def test_blending_table(self):
        rows = re.findall(r'^\| (LR2|LR4|BW2|BW4) \| (normal|inverted) \| ([+\-\d.]+|null) \| (pass|fail) \|',
                          self.text, re.M)
        self.assertEqual(len(rows), 8)
        for slope, polarity, level, verdict in rows:
            with self.subTest(slope=slope, polarity=polarity):
                total = abs(analog(slope, 'high', 80, 80) + analog(slope, 'low', 80, 80) *
                            (-1 if polarity == 'inverted' else 1))
                if level == 'null':
                    self.assertLess(total, 1e-6)
                else:
                    self.assertAlmostEqual(float(level), 20 * math.log10(total), delta=0.01)
                report = bm.analyze_design({'slope': slope, 'sub_polarity': polarity})
                self.assertEqual(report['verdict'], verdict)


def foreign_imports(source):
    """The imports that are neither standard library nor the in-repo ``from .dsp_linter import``."""
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and (node.level, node.module) != (1, 'dsp_linter'):
            names.append('.' * node.level + (node.module or ''))
    return [name for name in names if name.split('.')[0] not in sys.stdlib_module_names]


class ModuleTests(unittest.TestCase):
    def test_standard_library_only(self):
        self.assertEqual(foreign_imports(Path(bm.__file__).read_text(encoding='utf-8')), [])

    def test_the_import_check_sees_both_forms(self):
        for source, found in (('import numpy', ['numpy']), ('from numpy import array', ['numpy']),
                              ('from scipy.signal import lfilter', ['scipy.signal']),
                              ('from . import measure', ['.']), ('from .measure import x', ['.measure']),
                              ('from .dsp_linter import lint_dsp_config', []), ('from pathlib import Path', [])):
            with self.subTest(source):
                self.assertEqual(foreign_imports(source), found)

    def test_public_names_have_docstrings(self):
        tree = ast.parse(Path(bm.__file__).read_text(encoding='utf-8'))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                with self.subTest(node.name):
                    self.assertTrue(ast.get_docstring(node))


if __name__ == '__main__':
    unittest.main()
