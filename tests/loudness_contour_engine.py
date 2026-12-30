"""The loudness contour engine: ISO 226 contours, cut-only filters, ladder, exposure, quiet hours, YAML and command.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Contours, filters and doses
are worked out here again and compared with published values or with the DSP linter. Run it with
PYTHONPATH=. python3 -B tests/loudness_contour_engine.py.
"""
import ast
import cmath
import contextlib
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
sys.path.insert(0, str(ROOT))
from garage_audio import audio_config, dsp_linter, hearing_safety_advisor, loudness_contour_advisor
from garage_audio import loudness_contour_engine as engine

MODULE = ROOT / 'garage_audio/loudness_contour_engine.py'
NAN, INF = math.nan, math.inf
RATES = (44100, 48000, 96000)
LEVELS = tuple(float(level) for level in range(45, 100, 5))
FREQUENCIES = (20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000,
               2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500)
# Published levels of the 40 phon contour of ISO 226:2003, rounded to 0.1 dB.
PHON_40 = (99.9, 93.9, 88.2, 82.6, 77.8, 73.1, 68.5, 64.4, 60.6, 56.7, 53.4, 50.4, 47.6, 45.0, 43.1, 41.3, 40.1, 40.0,
           41.8, 42.5, 39.2, 36.5, 35.6, 36.6, 40.0, 45.8, 51.8, 54.3, 51.5)
PRESET_VERDICTS = {'morning-coffee': 'PASS', 'workshop-daytime': 'PASS', 'woodshop-high-noise': 'WARN',
                   'late-night-quiet': 'PASS', 'garage-party-safe': 'WARN', 'ported-sub-cinema': 'PASS',
                   'nearfield-workbench': 'PASS'}
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '1', 'huge': 10 ** 400}
NUMBER_FIELDS = ('target_spl_db', 'reference_spl_db', 'strength', 'limiter_dbfs', 'trim_db', 'delay_ms',
                 'subsonic_hpf_hz', 'session_minutes', 'source_peak_dbfs', 'quiet_max_spl_db')
PORTED = {'enclosure': 'ported', 'port_tuning_hz': 30.0}
NIGHT = {'quiet_start': '22:00', 'quiet_end': '07:00', 'quiet_max_spl_db': 68.0}


def cases(*rows):
    """One test method for every row: a label, or a tuple of a label and the arguments."""
    def mark(function):
        function.rows = [row if isinstance(row, tuple) else (row, row) for row in rows]
        return function
    return mark


def table(*rows):
    """One test method for all rows, with a subtest for each."""
    def wrap(function):
        def test(self):
            for row in rows:
                label, *values = row if isinstance(row, tuple) else (row, row)
                with self.subTest(label):
                    function(self, *values)
        test.__doc__ = function.__doc__
        return test
    return wrap


def expand(cls):
    """Turn every method marked with ``cases`` into separate test methods, each with its label in the name."""
    for name, function in list(vars(cls).items()):
        for label, *values in getattr(function, 'rows', ()):
            made = f"{name}__{re.sub(r'[^A-Za-z0-9]+', '_', str(label)).strip('_')}"
            assert not hasattr(cls, made), made
            setattr(cls, made, lambda self, call=function, args=values: call(self, *args))
        if hasattr(function, 'rows'):
            delattr(cls, name)
    return cls


def band(kind='Peaking', freq=1000.0, q=1.0, gain=-6.0):
    return {'type': kind, 'freq_hz': freq, 'q': q, 'gain_db': gain}


def evaluate(level=65.0, **values):
    return engine.evaluate_level(engine.build_config(**values), level)


def codes(report):
    return {item['code'] for item in report['findings']}


def run(*args, stdin=None):
    """(exit status, stdout, stderr) of the command in this process."""
    out, err = io.StringIO(), io.StringIO()
    source = mock.Mock(buffer=io.BytesIO(stdin or b''))
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, 'stdin', source):
        try:
            status = engine.main([str(arg) for arg in args])
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def read_yaml(text):
    """The block YAML that the engine writes: maps, lists of maps, flow lists and scalars. Anything else fails."""
    rows = []
    for line in text.splitlines():
        if not line or line.startswith('#') or line == '---':
            continue
        body = line.lstrip(' ')
        rows.append((len(line) - len(body), body))

    def scalar(word):
        if word.startswith('"'):
            return json.loads(word)
        if word in ('true', 'false'):
            return word == 'true'
        if re.fullmatch(r'-?[0-9]+', word):
            return int(word)
        if re.fullmatch(r'-?[0-9]+\.[0-9]+', word):
            return float(word)
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', word):
            raise AssertionError(f'not a plain scalar: {word!r}')
        return word

    def block(at, indent):
        if rows[at][1].startswith('- '):
            found = []
            while at < len(rows) and rows[at][0] == indent and rows[at][1].startswith('- '):
                rows[at] = (indent + 2, rows[at][1][2:])
                value, at = block(at, indent + 2)
                found.append(value)
            return found, at
        found = {}
        while at < len(rows) and rows[at][0] == indent and not rows[at][1].startswith('- '):
            key, _, rest = rows[at][1].partition(':')
            key, rest, at = scalar(key), rest.strip(), at + 1
            if key in found:
                raise AssertionError(f'twice: {key}')
            if rest.startswith('['):
                found[key] = [scalar(word) for word in rest[1:-1].split(', ')] if rest != '[]' else []
            elif rest:
                found[key] = scalar(rest)
            else:
                found[key], at = block(at, rows[at][0])
        return found, at

    value, end = block(0, 0)
    if end != len(rows):
        raise AssertionError(f'not read: {rows[end]}')
    return value


class Case(unittest.TestCase):
    def refused(self, call, *args, says='', code=None, **values):
        """Unusable input, exit status 2."""
        with self.assertRaises(engine.LoudnessEngineError) as caught:
            call(*args, **values)
        self.assertEqual(caught.exception.exit_status, 2, caught.exception.message)
        self.assertIn(says, caught.exception.message)
        if code:
            self.assertEqual(caught.exception.code, code)

    def violation(self, code, call, *args, **values):
        """A violated safety limit, exit status 1."""
        with self.assertRaises(engine.SafetyViolation) as caught:
            call(*args, **values)
        self.assertEqual((caught.exception.exit_status, caught.exception.code), (1, code))


@expand
class ContourTest(Case):
    @cases(*((freq, freq, level) for freq, level in zip(FREQUENCIES, PHON_40)))
    def test_published_40_phon_2003(self, freq, level):
        self.assertAlmostEqual(engine.iso226_spl_db(freq, 40), level, delta=0.051)

    @table(*((freq, index) for index, freq in enumerate(FREQUENCIES)))
    def test_2023_inverts_with_formula_2(self, index):
        """Formula (2) of the standard gives back the loudness level that formula (1) started from."""
        freq, alpha, transfer, threshold = engine.ISO226_2023[index]
        for phon in (20, 40, 60, 80, 90):
            level = engine.iso226_spl_db(freq, phon, '2023')
            power = (10 ** (alpha * (level + transfer) / 10) - 10 ** (alpha * (threshold + transfer) / 10))
            back = 100 / 3 * math.log10(power / 4e-10 ** (0.3 - alpha) + 10 ** 0.072)
            self.assertAlmostEqual(back, phon, places=8)

    @table(*FREQUENCIES)
    def test_editions_differ_by_at_most_0_6_db(self, freq):
        """As the foreword of the edition of 2023 says, for the range of both formulas."""
        for phon in range(20, 81, 10):
            gap = abs(engine.iso226_spl_db(freq, phon, '2023') - engine.iso226_spl_db(freq, phon, '2003'))
            self.assertLess(gap, 0.65)

    def test_2003_table_is_the_one_of_the_advisor(self):
        self.assertEqual(engine.ISO226_2003, loudness_contour_advisor.ISO226_TABLE)

    def test_editions_are_not_the_same(self):
        self.assertNotEqual(engine.iso226_spl_db(20, 60, '2003'), engine.iso226_spl_db(20, 60, '2023'))

    @cases('2003', '2023')
    def test_table_has_the_29_bands(self, standard):
        self.assertEqual(tuple(row[0] for row in engine.ISO226_TABLES[standard]), FREQUENCIES)

    def test_2023_threshold_is_the_loudness_of_the_threshold_at_1_khz(self):
        for row in engine.ISO226_2023:
            if row[0] != 1000:
                self.assertAlmostEqual(engine._anchor_spl_db(row, 2.4, '2023'), row[3], places=9)

    @cases('2003', '2023')
    def test_1_khz_is_the_phon(self, standard):
        for phon in (20, 45, 63.7, 95, 100):
            self.assertEqual(engine.iso226_spl_db(1000, phon, standard), phon)

    @cases('2003', '2023')
    def test_contours_rise_with_loudness(self, standard):
        for freq in FREQUENCIES:
            levels = [engine.iso226_spl_db(freq, phon, standard) for phon in range(20, 101, 5)]
            self.assertEqual(levels, sorted(set(levels)))

    @cases('2003', '2023')
    def test_interpolation_is_linear_in_log_frequency(self, standard):
        for low, high in zip(FREQUENCIES, FREQUENCIES[1:]):
            middle = engine.iso226_spl_db(math.sqrt(low * high), 60, standard)
            ends = [engine.iso226_spl_db(freq, 60, standard) for freq in (low, high)]
            self.assertAlmostEqual(middle, sum(ends) / 2, places=9)

    def test_interpolation_at_a_quarter_of_the_way(self):
        ends = [engine.iso226_spl_db(freq, 70) for freq in (100, 125)]
        self.assertAlmostEqual(engine.iso226_spl_db(100 * 1.25 ** 0.25, 70), 0.75 * ends[0] + 0.25 * ends[1], places=9)

    def test_interpolation_is_continuous_at_a_band(self):
        for freq in FREQUENCIES[1:-1]:
            here = engine.iso226_spl_db(freq, 50)
            for near in (freq * (1 - 1e-9), freq * (1 + 1e-9)):
                self.assertAlmostEqual(engine.iso226_spl_db(near, 50), here, places=5)

    @table(('below', 19.99), ('above', 12500.1), ('zero', 0), ('negative', -100), ('nan', NAN), ('bool', True))
    def test_refuses_frequency(self, freq):
        self.refused(engine.iso226_spl_db, freq, 60, says='freq_hz')

    @table(('below', 19.9), ('above', 100.1), ('nan', NAN), ('text', '60'))
    def test_refuses_phon(self, phon):
        self.refused(engine.iso226_spl_db, 100, phon, says='phon')

    @table(('year_as_number', 2003), ('unknown', '1987'), ('empty', ''), ('list', ['2003']))
    def test_refuses_standard(self, standard):
        self.refused(engine.iso226_spl_db, 100, 60, standard, says='standard')


@expand
class DeltaTest(Case):
    @cases(*((f'{level:g}', level) for level in LEVELS))
    def test_1_khz_is_zero_and_the_moved_curve_is_never_a_boost(self, level):
        for standard in engine.STANDARDS:
            self.assertEqual(engine.contour_delta_db(1000, level, 80, standard), 0.0)
            moved = [engine.shifted_target_db(freq, level, 80, 1.0, standard) for freq in FREQUENCIES]
            self.assertLessEqual(max(moved), 0.0)
            self.assertAlmostEqual(max(moved), 0.0, places=9)

    def test_is_zero_at_the_reference(self):
        for freq in FREQUENCIES:
            self.assertEqual(engine.contour_delta_db(freq, 80, 80), 0.0)

    def test_quiet_listening_needs_more_bass(self):
        values = [engine.contour_delta_db(freq, 60, 80) for freq in FREQUENCIES[:18]]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertGreater(values[0], 9)

    def test_loud_listening_needs_less_bass(self):
        self.assertLess(engine.contour_delta_db(40, 95, 80), -5)

    def test_is_antisymmetric(self):
        for freq in FREQUENCIES:
            self.assertAlmostEqual(engine.contour_delta_db(freq, 60, 85), -engine.contour_delta_db(freq, 85, 60))

    def test_adds_up_over_levels(self):
        parts = engine.contour_delta_db(50, 55, 70) + engine.contour_delta_db(50, 70, 85)
        self.assertAlmostEqual(engine.contour_delta_db(50, 55, 85), parts)

    def test_matches_the_advisor(self):
        for freq in (20, 47, 100, 3000, 12500):
            self.assertAlmostEqual(engine.contour_delta_db(freq, 60, 80),
                                   loudness_contour_advisor.differential_contour_db(freq, 60, 80), places=9)

    def test_default_reference_is_80(self):
        self.assertEqual(engine.contour_delta_db(50, 60), engine.contour_delta_db(50, 60, 80))

    def test_moved_curve_keeps_its_shape(self):
        moved = [engine.shifted_target_db(freq, 60, 80, 0.5) for freq in (50, 1000)]
        self.assertAlmostEqual(moved[0] - moved[1], 0.5 * engine.contour_delta_db(50, 60, 80))

    def test_strength_scales_the_midrange_loss(self):
        full, half = (engine.shifted_target_db(1000, 60, 80, strength) for strength in (1.0, 0.5))
        self.assertAlmostEqual(full, 2 * half)

    def test_strength_zero_is_flat(self):
        self.assertEqual({engine.shifted_target_db(freq, 50, 80, 0) for freq in FREQUENCIES}, {0.0})

    @cases(('target_low', 44.9, 80), ('target_high', 95.1, 80), ('reference_low', 60, 44), ('reference_high', 60, 96))
    def test_refuses_levels(self, target, reference):
        self.refused(engine.contour_delta_db, 100, target, reference)


@expand
class BiquadTest(Case):
    KINDS = [(f'{kind}_{rate}', kind, rate) for kind in engine.BAND_TYPES for rate in RATES]
    BY_KIND = [(kind, kind) for kind in engine.BAND_TYPES]

    def grid(self, rate):
        return [rate / 2 * (index / 400) ** 3 for index in range(401)]

    @cases(*KINDS)
    def test_landmarks(self, kind, rate):
        """The gain at the centre of a peak, half of it at the corner of a shelf, and nothing on the other side."""
        item = band(kind, 1000.0, 0.7, -8.0)
        low, centre, high = (engine.biquad_response_db(item, freq, rate) for freq in (0, 1000, rate / 2))
        expected = {'Peaking': (0, -8, 0), 'Lowshelf': (-8, -4, 0), 'Highshelf': (0, -4, -8)}[kind]
        for found, wanted in zip((low, centre, high), expected):
            self.assertAlmostEqual(found, wanted, places=6)

    @cases(*BY_KIND)
    def test_a_cut_never_rises_above_0_db(self, kind):
        for rate in RATES:
            for freq, q, gain in ((20, 0.7071, -30), (1000, 0.5, -6), (15000, 0.7071, -12), (300, 0.1, -0.1)):
                item = band(kind, freq, q, gain)
                self.assertLessEqual(max(engine.biquad_response_db(item, at, rate) for at in self.grid(rate)), 1e-6)

    @cases(*KINDS)
    def test_agrees_with_the_linter(self, kind, rate):
        graph = {'devices': {'samplerate': rate, 'capture': {'channels': 1}},
                 'filters': {'f': {'type': 'Biquad', 'parameters': {'type': kind, 'freq': 440.0, 'q': 0.6,
                                                                    'gain': -7.5}}},
                 'pipeline': [{'type': 'Filter', 'channels': [0], 'names': ['f']}]}
        points = [20.0, 100.0, 440.0, 2000.0, 15000.0]
        wanted = dsp_linter.analyze_chain_response(graph, frequencies_hz=points)['channels'][0]['magnitude_db']
        for freq, level in zip(points, wanted):
            self.assertAlmostEqual(engine.biquad_response_db(band(kind, 440.0, 0.6, -7.5), freq, rate), level, places=3)

    @cases(*RATES)
    def test_agrees_with_the_impulse_response(self, rate):
        """The transfer function is that of the difference equation that really runs."""
        b0, b1, b2, a1, a2 = engine.biquad_coefficients(band('Peaking', 2000.0, 1.0, -9.0), rate)
        x1 = x2 = y1 = y2 = 0.0
        output = []
        for index in range(1500):
            x = float(index == 0)
            y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x1, x2, y1, y2 = x, x1, y, y1
            output.append(y)
        for freq in (100, 1500, 2000, 9000):
            total = sum(y * cmath.exp(-2j * math.pi * freq / rate * index) for index, y in enumerate(output))
            self.assertAlmostEqual(engine.biquad_response_db(band('Peaking', 2000.0, 1.0, -9.0), freq, rate),
                                   20 * math.log10(abs(total)), places=6)

    @cases(*RATES)
    def test_highpass_is_a_24_db_butterworth(self, rate):
        """Against the closed form of a bilinear Butterworth filter of fourth order."""
        for freq in (5, 10, 20, 30, 45, 200, 5000):
            ratio = math.tan(math.pi * 30 / rate) / math.tan(math.pi * freq / rate)
            found = engine.chain_response_db(freq, subsonic_hpf_hz=30, sample_rate_hz=rate)
            self.assertAlmostEqual(found, -10 * math.log10(1 + ratio ** 8), places=5)

    @cases(*RATES)
    def test_highpass_corner_and_slope(self, rate):
        at = [engine.chain_response_db(freq, subsonic_hpf_hz=40, sample_rate_hz=rate) for freq in (40, 10, 5)]
        self.assertAlmostEqual(at[0], -3.0103, places=4)
        self.assertAlmostEqual(at[1] - at[2], 24.08, delta=0.05)

    def test_highpass_blocks_dc(self):
        self.assertEqual(engine.chain_response_db(0, subsonic_hpf_hz=20), -300.0)

    def test_filters_in_series_add_up(self):
        one, two = band(gain=-3.0), band('Lowshelf', 100.0, 0.5, -4.0)
        self.assertAlmostEqual(engine.chain_response_db(500, [one, two], -2.0),
                               engine.biquad_response_db(one, 500) + engine.biquad_response_db(two, 500) - 2)

    def test_gain_of_zero_is_transparent(self):
        for kind in engine.BAND_TYPES:
            self.assertAlmostEqual(engine.biquad_response_db(band(kind, q=0.7, gain=0.0), 700), 0.0, places=12)

    def test_filters_are_stable(self):
        for kind in engine.BAND_TYPES:
            for rate in RATES:
                *_, a1, a2 = engine.biquad_coefficients(band(kind, 20.0, 0.7, -30.0), rate)
                self.assertTrue(abs(a2) < 1 and abs(a1) < 1 + a2)

    @table(('other_rate', 88200), ('float', 48000.0), ('bool', True), ('text', '48000'), ('zero', 0))
    def test_refuses_sample_rate(self, rate):
        self.refused(engine.biquad_response_db, band(), 100, rate, says='sample_rate_hz')

    def test_refuses_a_frequency_above_half_the_rate(self):
        self.refused(engine.biquad_response_db, band(), 23000, 44100, says='22050')

    @table(('missing', {'type': 'Peaking'}), ('unknown_key', {**band(), 'boost': 1}), ('list', [1]), ('none', None),
           ('type', band('Notch')), ('type_none', band(None)), ('freq', band(freq=5)), ('freq_nan', band(freq=NAN)),
           ('q_zero', band(q=0)), ('q_bool', band(q=True)), ('gain_nan', band(gain=NAN)), ('gain_low', band(gain=-61)),
           ('gain_bool', band(gain=False)))
    def test_refuses_band(self, item):
        self.refused(engine.check_band, item)

    @cases(*((kind, kind) for kind in engine.BAND_TYPES))
    def test_a_boost_is_a_violation(self, kind):
        for gain in (1e-9, 0.1, 6, 1000):
            self.violation('POSITIVE_GAIN', engine.check_band, band(kind, q=0.5, gain=gain))

    @cases('Lowshelf', 'Highshelf')
    def test_a_resonant_shelf_is_a_violation(self, kind):
        self.violation('SHELF_RESONANCE', engine.check_band, band(kind, q=1.0, gain=-6))
        engine.check_band(band(kind, q=0.7071, gain=-6))

    def test_a_resonant_shelf_would_boost(self):
        """Why the Q of a shelf is limited: a cut with a Q of 1.5 rises above 0 dB."""
        section = engine._coefficients('Lowshelf', 1000.0, 1.5, -6.0, 48000)
        self.assertGreater(max(engine._section_db(section, freq, 48000) for freq in range(100, 5000, 50)), 0.5)


@expand
class SynthesisTest(Case):
    @cases(*((f'{level:g}', level) for level in LEVELS))
    def test_every_level_is_cut_only(self, level):
        for standard in engine.STANDARDS:
            for strength in (0.75, 1.0):
                step = evaluate(level, standard=standard, strength=strength)
                self.assertLessEqual(max([step['master_gain_db'], *(item['gain_db'] for item in step['eq_bands'])]), 0)
                self.assertEqual(set(step['verification']), {'44100', '48000', '96000'})
                for check in step['verification'].values():
                    self.assertTrue(check['cut_only'])
                    self.assertLessEqual(check['peak_db'], 1e-6)

    @cases(*((f'{level:g}', level) for level in LEVELS))
    def test_fit(self, level):
        """The error stays small against the size of the correction."""
        fit, peak = (evaluate(level)[key] for key in ('fit', 'peak_delta_db'))
        self.assertLess(fit['rms_error_db'], 0.06 + 0.05 * peak)
        self.assertLess(fit['max_error_db'], 0.15 + 0.2 * peak)

    @cases(*((f'{level:g}', level) for level in LEVELS if level <= 80))
    def test_1_khz_reaches_the_target(self, level):
        step = evaluate(level)
        self.assertAlmostEqual(step['net_gain_1khz_db'], level - 80, delta=0.0011)
        self.assertLessEqual(step['net_gain_1khz_db'], level - 80 + 1e-9)

    @cases(*RATES)
    def test_fit_at_every_sample_rate(self, rate):
        self.assertLess(evaluate(60.0, sample_rate_hz=rate)['fit']['rms_error_db'], 0.45)

    def test_reported_error_is_the_real_one(self):
        """The error again, from the public functions."""
        config = engine.build_config(target_spl_db=60.0)
        step = engine.evaluate_level(config, 60.0)
        offset = 60 - 80 + step['peak_delta_db']
        errors = [engine.chain_response_db(freq, [{key: item[key] for key in ('type', 'freq_hz', 'q', 'gain_db')}
                                                  for item in step['eq_bands']], step['master_gain_db'])
                  - offset - engine.shifted_target_db(freq, 60.0) for freq in engine.FIT_HZ]
        self.assertAlmostEqual(max(map(abs, errors)), step['fit']['max_error_db'], places=5)
        self.assertAlmostEqual(math.sqrt(sum(e * e for e in errors) / len(errors)), step['fit']['rms_error_db'],
                               places=5)

    def test_reported_peak_is_that_of_the_linter(self):
        report = engine.emit_yaml_report(engine.build_config(target_spl_db=60.0))
        channel = dsp_linter.lint_dsp_config(report['config'])['channels'][0]
        self.assertAlmostEqual(channel['peak_gain_db'], report['step']['verification']['48000']['peak_db'], places=2)

    def test_bass_is_cut_less_than_the_midrange(self):
        bands = engine.fit_bands(55.0)
        self.assertGreater(engine.chain_response_db(40, bands), engine.chain_response_db(1000, bands) + 6)

    def test_reference_level_needs_no_filter(self):
        self.assertEqual(engine.fit_bands(80.0), [])

    def test_strength_zero_is_a_plain_volume(self):
        step = evaluate(60.0, strength=0.0)
        self.assertEqual((step['eq_bands'], step['master_gain_db']), ([], -20.0))

    def test_default_strength_is_three_quarters(self):
        self.assertEqual(engine.fit_bands(60.0), engine.fit_bands(60.0, strength=0.75))

    def test_stronger_compensation_cuts_deeper(self):
        cuts = [sum(item['gain_db'] for item in engine.fit_bands(60.0, strength=share)) for share in (0.25, 0.5, 1.0)]
        self.assertEqual(cuts, sorted(cuts, reverse=True))

    def test_result_does_not_change(self):
        first = engine.fit_bands(57.0)
        engine._fit.cache_clear()
        self.assertEqual(engine.fit_bands(57.0), first)

    def test_a_returned_list_is_a_copy(self):
        engine.fit_bands(60.0)[0]['gain_db'] = 12
        self.assertLessEqual(max(item['gain_db'] for item in engine.fit_bands(60.0)), 0)

    def test_target_above_the_reference_is_not_boosted(self):
        step = evaluate(85.0)
        self.assertEqual(step['master_gain_db'], 0.0)
        self.assertLess(step['expected_spl_1khz_db'], 80.1)
        self.assertIn('TARGET_NOT_REACHABLE', codes(step))

    def test_extra_bands_and_trim_cut_further(self):
        plain = evaluate(65.0)
        more = evaluate(65.0, trim_db=-3.0, extra_bands=[band(gain=-4.0)])
        self.assertAlmostEqual(more['net_gain_1khz_db'], plain['net_gain_1khz_db'] - 7, places=5)
        self.assertEqual(more['eq_bands'][-1]['name'], 'extra_1')
        self.assertNotIn('TARGET_NOT_REACHABLE', codes(more))

    def test_a_boost_that_gets_in_is_found(self):
        """The last check does not trust the fit."""
        boosted = [{'name': 'x', **band(gain=9.0)}]
        with mock.patch.object(engine, 'fit_bands', return_value=boosted):
            step = evaluate(80.0)
        self.assertEqual(step['verdict'], 'FAIL')
        self.assertIn('CUT_ONLY_VIOLATION', codes(step))

    def test_a_boost_below_a_volume_cut_is_found_too(self):
        with mock.patch.object(engine, 'fit_bands', return_value=[{'name': 'x', **band(gain=1.0)}]):
            self.assertIn('CUT_ONLY_VIOLATION', codes(evaluate(50.0)))

    def test_verification_finds_a_boost(self):
        checks = engine.verify_cut_only([band(gain=0.001)], 0.0, 20.0)
        self.assertFalse(any(check['cut_only'] for check in checks.values()))


@expand
class SubsonicTest(Case):
    def test_sealed_default(self):
        self.assertEqual(engine.build_config().subsonic_hpf_hz, 20.0)

    @cases(('20_int', 20), ('20_float', 20.0), ('25', 25), ('45_5', 45.5))
    def test_sealed_takes(self, corner):
        self.assertEqual(engine.build_config(subsonic_hpf_hz=corner).subsonic_hpf_hz, corner)

    @cases(1, 10, 15, 19.99)
    def test_sealed_below_20_is_a_violation(self, corner):
        self.violation('SUBSONIC_UNSAFE', engine.build_config, subsonic_hpf_hz=corner)

    @cases((20, 20, 16.0), (28, 28, 22.4), (30, 30, 24.0), (33, 33, 26.4), (45.3, 45.3, 36.3))
    def test_ported_default_is_0_8_of_the_tuning(self, tuning, corner):
        found = engine.build_config(enclosure='ported', port_tuning_hz=tuning).subsonic_hpf_hz
        self.assertAlmostEqual(found, corner)
        self.assertGreaterEqual(found, 0.8 * tuning - 1e-6)

    @cases(25, 30, 40, 70)
    def test_ported_limit_is_0_7_of_the_tuning(self, tuning):
        values = {'enclosure': 'ported', 'port_tuning_hz': tuning}
        engine.build_config(**values, subsonic_hpf_hz=0.7 * tuning)
        self.violation('SUBSONIC_UNSAFE', engine.build_config, **values, subsonic_hpf_hz=0.699 * tuning)

    @cases(15, 28, 28.33, 45.3, 100)
    def test_ported_0_69_fails_and_0_70_passes(self, tuning):
        for share, status in ((0.69, 1), (0.70, 0)):
            self.assertEqual(run('emit-yaml', '--enclosure', 'ported', '--port-tuning-hz', tuning,
                                 '--subsonic-hpf-hz', share * tuning)[0], status, share)

    def test_ported_with_a_low_tuning_may_go_below_20(self):
        self.assertEqual(engine.build_config(enclosure='ported', port_tuning_hz=20, subsonic_hpf_hz=15)
                         .subsonic_hpf_hz, 15.0)

    def test_ported_needs_the_tuning(self):
        self.refused(engine.build_config, enclosure='ported', says='port_tuning_hz', code='missing_field')

    def test_sealed_has_no_tuning(self):
        self.refused(engine.build_config, port_tuning_hz=30, says='sealed')

    @table(('unknown', 'open'), ('none', None), ('case', 'Sealed'), ('bool', True))
    def test_refuses_enclosure(self, value):
        self.refused(engine.build_config, enclosure=value, says='enclosure')

    @table(('low', 14.9), ('high', 100.1), ('nan', NAN), ('bool', True), ('text', '30'))
    def test_refuses_tuning(self, value):
        self.refused(engine.build_config, enclosure='ported', port_tuning_hz=value, says='port_tuning_hz')

    def test_above_the_tuning_warns(self):
        self.assertIn('SUBSONIC_ABOVE_TUNING', codes(evaluate(65.0, **PORTED, subsonic_hpf_hz=31)))
        self.assertNotIn('SUBSONIC_ABOVE_TUNING', codes(evaluate(65.0, **PORTED, subsonic_hpf_hz=30)))

    def test_is_in_the_reported_chain(self):
        rows = engine.contour_report(engine.build_config(subsonic_hpf_hz=40))['curve']
        self.assertLess(rows[0]['composite_db'], rows[6]['composite_db'] - 15)

    def test_limit_is_stricter_than_that_of_the_linter(self):
        self.assertGreater(engine.PORTED_HPF_RATIO, dsp_linter.SUBSONIC_SHARE)


@expand
class LadderTest(Case):
    @classmethod
    def setUpClass(cls):
        cls.report = engine.ladder_report(engine.build_config())
        cls.steps = cls.report['steps']

    def test_default_steps(self):
        self.assertEqual([step['level_spl_db'] for step in self.steps], [55, 60, 65, 70, 75, 80, 85])

    def test_step_has_what_is_needed(self):
        for step in self.steps:
            self.assertLessEqual({'eq_bands', 'master_gain_db', 'net_gain_1khz_db', 'peak_response_db', 'headroom_db',
                                  'dose', 'fit', 'verification', 'findings', 'verdict'}, set(step))

    def test_master_gain_rises_to_zero(self):
        gains = [step['master_gain_db'] for step in self.steps]
        self.assertEqual(gains, sorted(gains))
        self.assertEqual(gains[-1], 0.0)

    def test_a_step_is_louder_at_every_frequency(self):
        """No band gets quieter when the volume goes up, up to the reference level."""
        curves = [engine.contour_report(engine.build_config(target_spl_db=level))['curve']
                  for level in (55.0, 65.0, 75.0, 80.0)]
        for low, high in zip(curves, curves[1:]):
            for one, two in zip(low, high):
                self.assertLess(one['composite_db'], two['composite_db'])

    def test_peak_response(self):
        self.assertLessEqual(max(step['peak_response_db'] for step in self.steps), 0.0)

    def test_headroom_is_limiter_minus_peak(self):
        for step in self.steps:
            self.assertAlmostEqual(step['headroom_db'], -1.0 - step['peak_response_db'], places=5)

    def test_headroom_with_a_quieter_source(self):
        step = evaluate(80.0, source_peak_dbfs=-6.0, limiter_dbfs=-2.0)
        self.assertAlmostEqual(step['headroom_db'], 4.0, places=5)
        self.assertNotIn('LIMITER_HEADROOM_LOW', codes(step))

    def test_no_headroom_warns(self):
        self.assertIn('LIMITER_HEADROOM_LOW', codes(evaluate(80.0)))

    def test_custom_steps(self):
        report = engine.ladder_report(engine.build_config(steps_spl_db=[48, 63.5]))
        self.assertEqual([step['requested_spl_db'] for step in report['steps']], [48, 63.5])

    def test_one_step(self):
        self.assertEqual(len(engine.ladder_report(engine.build_config(steps_spl_db=(70,)))['steps']), 1)

    def test_verdict_is_the_worst(self):
        self.assertEqual(self.report['verdict'], 'WARN')
        self.assertEqual([step['verdict'] for step in self.steps[:2]], ['PASS', 'PASS'])
        report = engine.ladder_report(engine.build_config(steps_spl_db=[60, 95], reference_spl_db=95))
        self.assertEqual((report['ok'], report['verdict']), (False, 'FAIL'))

    def test_findings_are_those_of_the_steps(self):
        self.assertEqual(codes(self.report), set().union(*map(codes, self.steps)))

    def test_step_is_the_same_as_the_contour(self):
        contour = engine.contour_report(engine.build_config(target_spl_db=65.0))['step']
        self.assertEqual(contour['eq_bands'], self.steps[2]['eq_bands'])
        self.assertEqual(contour['master_gain_db'], self.steps[2]['master_gain_db'])

    @table(('empty', []), ('text', '55,60'), ('falling', [60, 55]), ('twice', [60, 60]), ('low', [44]), ('high', [96]),
           ('nan', [NAN]), ('bool', [True]), ('nested', [[60]]), ('none', None), ('many', [45 + n for n in range(33)]),
           ('dict', {'a': 60}))
    def test_refuses_steps(self, steps):
        self.refused(engine.build_config, steps_spl_db=steps, says='steps_spl_db')


@expand
class DoseTest(Case):
    @cases(*((f'{level}_{minutes}', level, minutes, dose) for level, minutes, dose in (
        (85, 480, 100), (85, 240, 50), (88, 240, 100), (91, 120, 100), (94, 60, 100), (100, 15, 100), (82, 240, 25),
        (79, 480, 25), (85, 60, 12.5))))
    def test_niosh(self, level, minutes, dose):
        self.assertAlmostEqual(engine.niosh_dose_pct(level, minutes), dose)

    @cases(*((f'{level}_{minutes}', level, minutes, dose) for level, minutes, dose in (
        (90, 480, 100), (90, 240, 50), (95, 240, 100), (100, 120, 100), (105, 60, 100), (85, 480, 50),
        (80, 240, 12.5))))
    def test_osha(self, level, minutes, dose):
        self.assertAlmostEqual(engine.osha_dose_pct(level, minutes), dose)

    def test_agrees_with_the_hearing_advisor(self):
        for level in (85, 92.5, 101):
            self.assertAlmostEqual(engine.niosh_dose_pct(level, 90), hearing_safety_advisor.niosh_dose_pct(level, 1.5),
                                   places=4)
        for level in (90, 97):
            self.assertAlmostEqual(engine.osha_dose_pct(level, 90),
                                   hearing_safety_advisor.osha_pel_dose_pct(level, 1.5), places=4)

    def test_allowed_minutes(self):
        self.assertEqual([engine.niosh_allowed_minutes(level) for level in (85, 88, 82)], [480, 240, 960])
        self.assertEqual([engine.osha_allowed_minutes(level) for level in (90, 95, 85)], [480, 240, 960])

    def test_allowed_minutes_give_100_percent(self):
        for level in (83.3, 90, 99):
            self.assertAlmostEqual(engine.niosh_dose_pct(level, engine.niosh_allowed_minutes(level)), 100)

    @cases(('quiet', 70, 240, None), ('at_80', 80, 240, None), ('above_80', 80.1, 10, 'HEARING_DOSE_WARN'),
           ('half', 85, 240, 'HEARING_DOSE_WARN'), ('just_below_full', 88, 239, 'HEARING_DOSE_WARN'),
           ('full', 88, 240, 'HEARING_DOSE_EXCEEDED'), ('loud', 100, 60, 'HEARING_DOSE_EXCEEDED'),
           ('past_the_cap', 50, 240.1, 'HEARING_DOSE_EXCEEDED'), ('at_the_cap', 50, 240, None))
    def test_judgement(self, level, minutes, code):
        _, findings = engine.judge_dose(level, minutes)
        self.assertEqual([item['code'] for item in findings], [code] if code else [])

    def test_severities(self):
        self.assertEqual(engine.judge_dose(88, 240)[1][0]['severity'], 'FAIL')
        self.assertEqual(engine.judge_dose(85, 240)[1][0]['severity'], 'WARN')

    def test_play_cap_is_four_hours(self):
        self.assertEqual(engine.PLAY_CAP_MIN, 240)

    def test_both_reasons_are_named(self):
        message = engine.judge_dose(95, 300)[1][0]['message']
        self.assertIn('play cap', message)
        self.assertIn('NIOSH', message)

    def test_longest_session(self):
        self.assertEqual(engine.judge_dose(70, 60)[0]['max_session_minutes'], 240)
        self.assertAlmostEqual(engine.judge_dose(91, 60)[0]['max_session_minutes'], 120)

    def test_report_with_another_level(self):
        report = engine.dose_report(engine.build_config(session_minutes=60), 100.0)
        self.assertEqual((report['verdict'], report['dose']['level_db']), ('FAIL', 100.0))

    def test_report_with_the_target(self):
        self.assertEqual(engine.dose_report(engine.build_config(target_spl_db=71))['dose']['level_db'], 71.0)

    def test_every_command_keeps_the_play_cap(self):
        config = engine.build_config(session_minutes=241)
        for make in (engine.contour_report, engine.ladder_report, engine.dose_report, engine.emit_yaml_report):
            self.assertEqual(make(config)['verdict'], 'FAIL')

    @cases(('zero', 0), ('negative', -5), ('over_a_day', 1441), ('nan', NAN), ('bool', True), ('text', '60'))
    def test_refuses_minutes(self, minutes):
        self.refused(engine.niosh_dose_pct, 85, minutes, says='session_minutes')

    @cases(('negative', -1), ('too_loud', 141), ('inf', INF), ('bool', False), ('none', None))
    def test_refuses_level(self, level):
        self.refused(engine.osha_dose_pct, level, 60, says='level_db')


@expand
class QuietHoursTest(Case):
    @cases(('start', '22:00', True), ('before', '21:59', False), ('midnight', '00:00', True), ('last', '06:59', True),
           ('end', '07:00', False), ('noon', '12:00', False))
    def test_window_over_midnight(self, at, inside):
        self.assertIs(engine.quiet_overlap('22:00', '07:00', at), inside)

    @cases(('before', '12:59', False), ('start', '13:00', True), ('end', '15:00', False), ('night', '02:00', False))
    def test_window_in_the_day(self, at, inside):
        self.assertIs(engine.quiet_overlap('13:00', '15:00', at), inside)

    @cases(('before', '21:59', 'inactive', 75), ('start', '22:00', 'clamped', 68), ('late', '23:59', 'clamped', 68),
           ('midnight', '00:00', 'clamped', 68), ('last', '06:59', 'clamped', 68), ('end', '07:00', 'inactive', 75))
    def test_boundary_of_a_short_session(self, at, status, level):
        step = evaluate(75.0, **NIGHT, at=at, session_minutes=1)
        self.assertEqual((step['quiet_hours'], step['level_spl_db']), (status, level))
        flagged = evaluate(75.0, **NIGHT, at=at, session_minutes=1, quiet_mode='flag')
        self.assertEqual(flagged['verdict'], 'PASS' if status == 'inactive' else 'FAIL')

    def test_two_minutes_from_21_59_touch_the_window(self):
        self.assertEqual(evaluate(75.0, **NIGHT, at='21:59', session_minutes=2)['quiet_hours'], 'clamped')

    def test_session_that_runs_into_the_window(self):
        self.assertFalse(engine.quiet_overlap('22:00', '07:00', '20:00', 120))
        self.assertTrue(engine.quiet_overlap('22:00', '07:00', '20:00', 121))

    def test_clamp(self):
        step = evaluate(75.0, **NIGHT, at='23:00')
        self.assertEqual((step['level_spl_db'], step['requested_spl_db']), (68.0, 75.0))
        self.assertEqual((step['quiet_hours'], step['verdict']), ('clamped', 'WARN'))
        self.assertAlmostEqual(step['net_gain_1khz_db'], -12, delta=0.0011)

    def test_flag(self):
        step = evaluate(75.0, **NIGHT, at='23:00', quiet_mode='flag')
        self.assertEqual((step['level_spl_db'], step['quiet_hours'], step['verdict']), (75.0, 'exceeded', 'FAIL'))
        self.assertIn('QUIET_HOURS_EXCEEDED', codes(step))

    def test_level_at_the_ceiling(self):
        self.assertEqual(evaluate(68.0, **NIGHT, at='23:00')['quiet_hours'], 'within_ceiling')

    def test_outside_the_window(self):
        step = evaluate(75.0, **NIGHT, at='12:00')
        self.assertEqual((step['level_spl_db'], step['quiet_hours'], step['findings']), (75.0, 'inactive', []))

    def test_without_a_time_it_warns(self):
        step = evaluate(75.0, **NIGHT)
        self.assertEqual((step['quiet_hours'], codes(step)), ('unverified', {'QUIET_HOURS_UNVERIFIED'}))

    def test_off(self):
        self.assertEqual(evaluate(75.0, at='23:00')['quiet_hours'], 'off')

    def test_ladder_is_clamped(self):
        report = engine.ladder_report(engine.build_config(**NIGHT, at='23:30'))
        self.assertEqual([step['level_spl_db'] for step in report['steps']], [55, 60, 65, 68, 68, 68, 68])
        self.assertEqual([step['quiet_hours'] for step in report['steps']][2:4], ['within_ceiling', 'clamped'])
        self.assertTrue(report['ok'])

    def test_dose_is_that_of_the_clamped_level(self):
        report = engine.dose_report(engine.build_config(**NIGHT, at='23:30'), 100.0)
        self.assertEqual((report['dose']['level_db'], report['quiet_hours']), (68.0, 'clamped'))

    def test_yaml_is_that_of_the_clamped_level(self):
        loud, limit = (engine.emit_yaml_report(engine.build_config(target_spl_db=level, **NIGHT, at='23:30'))
                       for level in (80.0, 68.0))
        self.assertEqual(loud['config'], limit['config'])

    @cases(('ceiling', {'quiet_max_spl_db': 60}), ('start', {'quiet_start': '21:00'}), ('end', {'quiet_end': '08:00'}),
           ('mode', {'quiet_mode': 'flag'}))
    def test_one_value_switches_it_on_with_defaults(self, values):
        config = engine.build_config(**values)
        for name, value in {**engine.QUIET_DEFAULTS, **values}.items():
            self.assertEqual(getattr(config, name), value)

    @table(('hour', '24:00'), ('minute', '22:60'), ('short', '7:00'), ('number', 22), ('newline', '22:00\n'),
           ('empty', ''), ('other_digits', '٢٢:٠٠'))
    def test_refuses_time(self, value):
        self.refused(engine.build_config, **{**NIGHT, 'quiet_start': value}, says='quiet_start')
        self.refused(engine.build_config, at=value, says='at')

    def test_refuses_an_empty_window(self):
        self.refused(engine.build_config, quiet_start='22:00', quiet_end='22:00', says='quiet_end')

    def test_refuses_mode(self):
        self.refused(engine.build_config, quiet_mode='off', says='quiet_mode')


@expand
class BoundsTest(Case):
    @cases(*NUMBER_FIELDS)
    def test_not_a_number(self, field):
        for name, value in NOT_NUMBERS.items():
            with self.subTest(name):
                self.refused(engine.build_config, **{field: value}, says=f'{field}: must be a finite number')

    @cases(('lowest', -12), ('middle', -6.5), ('highest', -0.1))
    def test_limiter_inside(self, value):
        self.assertEqual(engine.build_config(limiter_dbfs=value).limiter_dbfs, value)

    @cases(('below', -12.01), ('just_below', -12.001), ('above', -0.09), ('just_above', -0.099), ('zero', 0),
           ('positive', 3))
    def test_limiter_outside(self, value):
        self.violation('LIMITER_OUT_OF_BOUNDS', engine.build_config, limiter_dbfs=value)

    @cases(('none', 0), ('middle', 7.25), ('highest', 20))
    def test_delay_inside(self, value):
        self.assertEqual(engine.build_config(delay_ms=value).delay_ms, value)

    @cases(('negative', -0.01), ('tiny_negative', -1e-12), ('above', 20.01), ('just_above', 20.000001),
           ('far_above', 1000))
    def test_delay_outside(self, value):
        self.violation('DELAY_OUT_OF_BOUNDS', engine.build_config, delay_ms=value)

    def test_message_does_not_round_a_value_onto_the_limit(self):
        for call, value in ((engine.check_delay_ms, 20.000001), (engine.check_limiter_dbfs, -12.0000001)):
            with self.assertRaises(engine.SafetyViolation) as caught:
                call(value)
            self.assertIn(f': {value} ', caught.exception.message)

    def test_delay_limit_is_that_of_the_runtime(self):
        self.assertEqual(engine.DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'])

    @cases(('tiny', 1e-12), ('one', 1), ('large', 100))
    def test_positive_trim(self, value):
        self.violation('POSITIVE_GAIN', engine.build_config, trim_db=value)

    def test_positive_extra_band(self):
        self.violation('POSITIVE_GAIN', engine.build_config, extra_bands=[band(), band(gain=0.5)])

    def test_positive_master_gain(self):
        self.violation('POSITIVE_GAIN', engine.chain_response_db, 100, [], 0.1)

    def test_trim_too_low(self):
        self.refused(engine.build_config, trim_db=-61, says='trim_db')

    @cases(('target_low', 'target_spl_db', 44), ('target_high', 'target_spl_db', 96),
           ('strength_low', 'strength', -0.1), ('strength_high', 'strength', 1.1),
           ('source_high', 'source_peak_dbfs', 0.1), ('minutes_zero', 'session_minutes', 0),
           ('hpf_zero', 'subsonic_hpf_hz', 0),
           ('hpf_high', 'subsonic_hpf_hz', 201))
    def test_outside_the_model(self, field, value):
        self.refused(engine.build_config, **{field: value}, says=field)

    @table(('zero', 0), ('many', 33), ('float', 2.0), ('bool', True), ('none', None))
    def test_refuses_channels(self, value):
        self.refused(engine.build_config, channels=value, says='channels')

    @table(('dict', {}), ('none', None), ('many', [band()] * 17), ('text', 'x'))
    def test_refuses_extra_bands(self, value):
        self.refused(engine.build_config, extra_bands=value, says='extra_bands')

    def test_unknown_field(self):
        self.refused(engine.build_config, gain_boost=3, says="'gain_boost'")

    def test_config_cannot_be_changed(self):
        with self.assertRaises(AttributeError):
            engine.build_config().trim_db = 6.0

    def test_minus_zero_is_zero(self):
        self.assertEqual(math.copysign(1, engine.build_config(trim_db=-0.0).trim_db), 1)

    def test_error_payloads(self):
        violation = engine.error_payload(engine.SafetyViolation('x: y', 'POSITIVE_GAIN'))
        self.assertEqual(violation, {'ok': False, 'verdict': 'FAIL', 'code': 'POSITIVE_GAIN', 'message': 'x: y'})
        self.assertEqual(engine.error_payload(engine.LoudnessEngineError('x'))['verdict'], 'ERROR')


@expand
class JsonTest(Case):
    def test_object(self):
        self.assertEqual(engine.parse_json_config(b'{"target_spl_db": 60}'), {'target_spl_db': 60})

    @cases(('nan', '{"a": NaN}'), ('inf', '{"a": Infinity}'), ('minus_inf', '{"a": -Infinity}'), ('list', '[1]'),
           ('number', '1'), ('empty', ''), ('cut_off', '{"a": 1'), ('twice', '{"a": 1, "a": 2}'),
           ('twice_inside', '{"a": {"b": 1, "b": 2}}'), ('two_values', '{} {}'), ('bad_utf8', b'{"a": "\xff"}'),
           ('surrogate', '{"a": "\ud800"}'), ('digits', '{"a": ' + '9' * 5000 + '}'))
    def test_refuses(self, data):
        self.refused(engine.parse_json_config, data, code='invalid_json')

    def test_overflow_is_not_finite(self):
        values = engine.parse_json_config('{"target_spl_db": 1e999}')
        self.refused(engine.build_config, **values, says='finite')

    def nested(self, levels):
        return '{"a": ' + '[' * (levels - 1) + ']' * (levels - 1) + '}'

    def test_depth_limit(self):
        engine.parse_json_config(self.nested(32))
        self.refused(engine.parse_json_config, self.nested(33), code='json_too_deep')

    def test_depth_far_beyond_the_parser(self):
        self.refused(engine.parse_json_config, '[' * 500_000, code='json_too_deep')

    def test_brackets_in_texts_do_not_count(self):
        value = {'a': '[' * 100 + '"\\' + '{' * 100}
        self.assertEqual(engine.parse_json_config(json.dumps(value)), value)

    def test_size_limit(self):
        head, tail = '{"a": "', '"}'
        fits = head + 'x' * (engine.MAX_JSON_BYTES - len(head) - len(tail)) + tail
        self.assertEqual(len(engine.parse_json_config(fits)['a']), engine.MAX_JSON_BYTES - 9)
        self.refused(engine.parse_json_config, fits + ' ', code='json_too_large')

    def test_limits(self):
        self.assertEqual((engine.MAX_JSON_BYTES, engine.MAX_JSON_DEPTH), (1 << 20, 32))

    def test_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'x.json')
            path.write_text('{"strength": 1}')
            self.assertEqual(engine.load_json_config(str(path)), {'strength': 1})
            path.write_bytes(b' ' * (engine.MAX_JSON_BYTES + 1))
            self.refused(engine.load_json_config, str(path), code='json_too_large')

    @cases(('missing', 'missing.json'), ('directory', '.'), ('null_byte', 'a\0b'))
    def test_refuses_path(self, name):
        with tempfile.TemporaryDirectory() as folder:
            self.refused(engine.load_json_config, os.path.join(folder, name), code='file_unreadable')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs named pipes')
    def test_a_named_pipe_does_not_block(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'pipe')
            os.mkfifo(path)
            self.refused(engine.load_json_config, path, code='file_unreadable')


@expand
class YamlTest(Case):
    def emitted(self, **values):
        report = engine.emit_yaml_report(engine.build_config(**values))
        self.assertTrue(report['ok'], report['findings'])
        return read_yaml(report['yaml']), report

    def lint(self, graph, **options):
        found = dsp_linter.lint_dsp_config(graph, **options)
        self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))
        return found

    @cases(*((f'{level:g}', level) for level in LEVELS if level < 95))
    def test_every_level_passes_the_linter(self, level):
        graph, report = self.emitted(target_spl_db=level, session_minutes=30, strength=1.0)
        self.assertEqual(graph, report['config'])
        for channel in self.lint(graph)['channels']:
            self.assertLessEqual(channel['peak_gain_db'], 1e-4)
            self.assertEqual(channel['limiter_ceiling_db'], -1.0)

    @cases(*RATES)
    def test_every_sample_rate_passes_the_linter(self, rate):
        found = self.lint(self.emitted(sample_rate_hz=rate)[0])
        self.assertEqual((found['sample_rate_hz'], found['sample_rate_source']), (rate, 'config'))

    @cases(20, 28, 45, 90)
    def test_ported_passes_the_linter(self, tuning):
        graph, _ = self.emitted(enclosure='ported', port_tuning_hz=tuning)
        found = self.lint(graph, ported_sub_channels=[0, 1], port_tuning_hz=tuning)
        self.assertEqual(found['channels'][0]['role'], 'ported_sub')

    def test_2023_passes_the_linter(self):
        self.lint(self.emitted(standard='2023')[0])

    def test_everything_at_once_passes_the_linter(self):
        graph, _ = self.emitted(trim_db=-2.5, delay_ms=20, limiter_dbfs=-12, channels=4,
                                extra_bands=[band(), band('Lowshelf', 80.0, 0.7, -3.0)])
        found = self.lint(graph)
        self.assertEqual(len(found['channels']), 4)
        self.assertEqual(found['channels'][3]['delay_ms'], 20.0)

    def test_order_of_the_pipeline(self):
        graph, _ = self.emitted(delay_ms=3)
        names = graph['pipeline'][0]['names']
        self.assertEqual((names[0], names[-3:]), ('subsonic_highpass',
                                                  ['master_gain', 'alignment_delay', 'output_limiter']))
        self.assertEqual(names, list(graph['filters']))

    def test_highpass(self):
        self.assertEqual(self.emitted(subsonic_hpf_hz=35)[0]['filters']['subsonic_highpass'], {
            'type': 'BiquadCombo', 'parameters': {'type': 'ButterworthHighpass', 'freq': 35.0, 'order': 4}})

    def test_limiter(self):
        self.assertEqual(self.emitted(limiter_dbfs=-4.5)[0]['filters']['output_limiter'], {
            'type': 'Limiter', 'parameters': {'clip_limit': -4.5, 'soft_clip': False}})

    def test_delay_only_if_wanted(self):
        self.assertNotIn('alignment_delay', self.emitted()[0]['filters'])
        delay = self.emitted(delay_ms=1.25)[0]['filters']['alignment_delay']['parameters']
        self.assertEqual(delay, {'delay': 1.25, 'unit': 'ms', 'subsample': False})

    def test_master_gain(self):
        graph, report = self.emitted(trim_db=-1)
        self.assertEqual(graph['filters']['master_gain']['parameters'], {
            'gain': report['step']['master_gain_db'], 'inverted': False, 'mute': False, 'scale': 'dB'})

    def test_no_gain_is_positive(self):
        graph, _ = self.emitted(target_spl_db=50)
        gains = [item['parameters']['gain'] for item in graph['filters'].values() if 'gain' in item['parameters']]
        self.assertGreater(len(gains), 3)
        self.assertLessEqual(max(gains), 0)

    def test_devices_are_placeholders(self):
        devices = self.emitted(channels=3)[0]['devices']
        for name in ('capture', 'playback'):
            self.assertEqual(devices[name]['device'], f'hw:{name.upper()}_PLACEHOLDER')
            self.assertEqual(devices[name]['channels'], 3)

    def test_nothing_is_written_for_a_failure(self):
        report = engine.emit_yaml_report(engine.build_config(session_minutes=300))
        self.assertEqual((report['ok'], report['yaml'], report['config'], report['linter']), (False, None, None, None))

    def test_a_refusal_of_the_linter_counts(self):
        with mock.patch.object(engine, 'lint_dsp_config',
                               return_value={'verdict': 'fail', 'violations': ['Bad.'], 'warnings': []}):
            report = engine.emit_yaml_report(engine.build_config())
        self.assertEqual((report['ok'], report['yaml'], report['config']), (False, None, None))
        self.assertIn('LINTER_REJECTED', codes(report))

    def test_warnings_are_comments(self):
        text = engine.emit_yaml_report(engine.build_config(target_spl_db=85, reference_spl_db=90))['yaml']
        self.assertRegex(text, r'(?m)^# WARN HEARING_DOSE_WARN: ')

    def test_is_plain_ascii_without_tabs(self):
        text = self.emitted()[1]['yaml']
        self.assertTrue(text.isascii() and '\t' not in text and text.endswith('\n'))

    def test_is_repeatable(self):
        self.assertEqual(self.emitted()[1]['yaml'], self.emitted()[1]['yaml'])

    @table(('small', 1e-05, '0.000010000000'), ('float', 20.0, '20.0'), ('int', 4, '4'), ('minus_zero', -0.0, '0.0'),
           ('true', True, 'true'), ('false', False, 'false'), ('name', 'dB', 'dB'), ('yes', 'yes', '"yes"'),
           ('null', 'null', '"null"'), ('colon', 'hw:0', '"hw:0"'), ('digits', '12', '"12"'), ('empty', '', '""'),
           ('quote', 'a"b', '"a\\"b"'), ('newline', 'a\nb', '"a\\nb"'))
    def test_scalar(self, value, text):
        self.assertEqual(engine.to_yaml({'k': value}), f'k: {text}\n')

    @cases(('nan', {'a': NAN}), ('inf', {'a': [INF]}), ('none', {'a': None}), ('list', [1]), ('empty', {}))
    def test_refuses_to_write(self, value):
        self.refused(engine.to_yaml, value, says='yaml')

    def test_nested_lists(self):
        value = {'a': [{'b': 1, 'c': {'d': [1, 2]}}, {'b': 2, 'c': {'d': [3]}}], 'e': 'x'}
        self.assertEqual(read_yaml(engine.to_yaml(value)), value)


@expand
class PresetTest(Case):
    def test_names(self):
        self.assertEqual(set(engine.PRESETS), set(PRESET_VERDICTS))
        self.assertGreaterEqual(len(engine.PRESETS), 6)

    @cases(*PRESET_VERDICTS.items())
    def test_contour(self, verdict):
        name = self._testMethodName.split('__')[1].replace('_', '-')
        self.assertEqual(engine.contour_report(engine.build_config(name))['verdict'], verdict)

    @cases(*PRESET_VERDICTS)
    def test_ladder(self, name):
        report = engine.ladder_report(engine.build_config(name))
        self.assertTrue(report['ok'])
        for step in report['steps']:
            self.assertLessEqual(step['peak_response_db'], 0)
            self.assertNotIn('TARGET_NOT_REACHABLE', codes(step))

    @cases(*PRESET_VERDICTS)
    def test_yaml_passes_the_linter(self, name):
        config = engine.build_config(name)
        graph = read_yaml(engine.emit_yaml_report(config)['yaml'])
        ported = config.enclosure == 'ported'
        found = dsp_linter.lint_dsp_config(graph, ported_sub_channels=[0, 1] if ported else None,
                                           port_tuning_hz=config.port_tuning_hz)
        self.assertEqual(found['verdict'], 'pass')

    @cases(*PRESET_VERDICTS)
    def test_yaml_in_every_enclosure_and_with_delay_has_no_warning(self, name):
        for box in ({'enclosure': 'sealed'}, {**PORTED, 'subsonic_hpf_hz': None}, {**PORTED, 'subsonic_hpf_hz': 21.0}):
            for delay in (0.0, 20.0):
                with self.subTest(box=box, delay=delay):
                    config = engine.build_config(name, **box, delay_ms=delay)
                    ported = config.enclosure == 'ported'
                    found = dsp_linter.lint_dsp_config(
                        read_yaml(engine.emit_yaml_report(config)['yaml']),
                        ported_sub_channels=[0, 1] if ported else None, port_tuning_hz=config.port_tuning_hz)
                    self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))
                    self.assertEqual({channel['delay_ms'] for channel in found['channels']}, {delay})

    @cases(*PRESET_VERDICTS)
    def test_dose_is_below_half(self, name):
        dose = engine.dose_report(engine.build_config(name))['dose']
        self.assertLess(dose['niosh_dose_pct'], 50)
        self.assertTrue(dose['within_play_cap'])

    def test_a_value_replaces_that_of_the_preset(self):
        self.assertEqual(engine.build_config('morning-coffee', strength=0.2).strength, 0.2)

    def test_a_sealed_box_drops_the_port(self):
        config = engine.build_config('ported-sub-cinema', enclosure='sealed')
        self.assertEqual((config.port_tuning_hz, config.subsonic_hpf_hz), (None, 20.0))

    @cases(('unknown', 'x'), ('number', 1), ('list', ['morning-coffee']))
    def test_refuses(self, name):
        self.refused(engine.build_config, name, says='preset')

    def test_the_list_is_a_copy(self):
        engine.list_presets()['morning-coffee']['steps_spl_db'].append(99)
        self.assertNotIn(99, engine.PRESETS['morning-coffee']['steps_spl_db'])


@expand
class CommandTest(Case):
    COMMANDS = ('contour', 'ladder', 'dose', 'emit-yaml')

    @cases(*COMMANDS)
    def test_text(self, command):
        status, out, err = run(command, '--target-spl', 65, '--steps', '60,65')
        self.assertEqual((status, err), (0, ''))
        self.assertIn('cut-only' if command == 'emit-yaml' else 'Verdict: PASS', out.replace('Cut', 'cut'))
        self.assertNotIn('-0.00 ', out)

    @cases(*COMMANDS)
    def test_json(self, command):
        status, out, err = run(command, '--json')
        report = json.loads(out)
        self.assertEqual((status, err, report['ok'], report['schema_version']), (0, '', True, 1))
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)

    @cases(*COMMANDS)
    def test_failure_is_1(self, command):
        for more in ((), ('--json',)):
            status, out, err = run(command, '--session-minutes', 300, *more)
            self.assertEqual(status, 1)
            if more:
                self.assertEqual((json.loads(out)['verdict'], err), ('FAIL', ''))
            elif command == 'emit-yaml':
                self.assertEqual(out, '')
                self.assertRegex(err, r'\Aerror: nothing was written: HEARING_DOSE_EXCEEDED: [^\n]+\n\Z')
            else:
                self.assertIn('FAIL HEARING_DOSE_EXCEEDED', out)

    @cases(*COMMANDS)
    def test_violated_limit_is_1(self, command):
        for more in (('--limiter-dbfs', 0), ('--trim-db', 1), ('--delay-ms', 21), ('--delay-ms', '-1'),
                     ('--subsonic-hpf-hz', 12), ('--band', 'Peaking:100:1:3')):
            status, out, err = run(command, *more)
            self.assertEqual(status, 1, more)
            self.assertIn('FAIL', out + err.replace('error', 'FAIL'))
            status, out, err = run(command, *more, '--json')
            self.assertEqual((status, json.loads(out)['verdict'], err), (1, 'FAIL', ''))

    @cases(*COMMANDS)
    def test_unusable_input_is_2(self, command):
        for more in (('--target-spl', 'nan'), ('--trim-db', 'inf'), ('--limiter-dbfs', 'True'), ('--steps', '60,x'),
                     ('--sample-rate-hz', 22050), ('--unknown', 1), ('--preset', 'x'), ('--band', 'Peaking:1'),
                     ('--channels', '1.5'), ('--target', 60), ('--steps', 'nan')):
            status, out, err = run(command, *more)
            self.assertEqual((status, out), (2, ''), more)
            self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    def test_unusable_input_as_json(self):
        status, out, err = run('contour', '--target-spl', 20, '--json')
        self.assertEqual((status, json.loads(out)['verdict']), (2, 'ERROR'))
        self.assertTrue(err.startswith('error: target_spl_db'))

    @cases(('none', ()), ('unknown', ('play',)), ('short', ('cont',)))
    def test_refuses_command(self, args):
        self.assertEqual(run(*args)[0], 2)

    def test_help(self):
        for args in (('--help',), *((command, '--help') for command in (*self.COMMANDS, 'presets'))):
            status, out, err = run(*args)
            self.assertEqual((status, err), (0, ''))
            self.assertIn('usage: python3 -m garage_audio.loudness_contour_engine', out)

    def test_presets(self):
        status, out, _ = run('presets')
        self.assertEqual(status, 0)
        for name in engine.PRESETS:
            self.assertIn(f'{name}: ', out)

    def test_presets_as_json(self):
        self.assertEqual(json.loads(run('presets', '--json')[1])['presets'], engine.list_presets())

    def test_one_preset(self):
        self.assertEqual(list(json.loads(run('presets', 'morning-coffee', '--json')[1])['presets']), ['morning-coffee'])
        self.assertEqual(run('presets', 'x')[0], 2)

    def test_every_option_arrives(self):
        given = {'--target-spl': 60, '--reference-spl': 82, '--strength': 0.5, '--standard': '2023',
                 '--sample-rate-hz': 96000, '--enclosure': 'ported', '--port-tuning-hz': 30, '--subsonic-hpf-hz': 25,
                 '--limiter-dbfs': -3, '--trim-db': -2, '--delay-ms': 4, '--source-peak-dbfs': -1, '--channels': 3,
                 '--session-minutes': 50, '--steps': '50,60', '--quiet-start': '21:00', '--quiet-end': '06:00',
                 '--quiet-max-spl': 66, '--quiet-mode': 'flag', '--at': '12:00', '--band': 'Peaking:63:4:-3'}
        status, out, _ = run('contour', *(part for pair in given.items() for part in pair), '--json')
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)['inputs'], {
            'target_spl_db': 60, 'reference_spl_db': 82, 'strength': 0.5, 'standard': '2023', 'sample_rate_hz': 96000,
            'enclosure': 'ported', 'port_tuning_hz': 30, 'subsonic_hpf_hz': 25, 'limiter_dbfs': -3, 'trim_db': -2,
            'delay_ms': 4, 'source_peak_dbfs': -1, 'channels': 3, 'session_minutes': 50, 'steps_spl_db': [50, 60],
            'quiet_start': '21:00', 'quiet_end': '06:00', 'quiet_max_spl_db': 66, 'quiet_mode': 'flag', 'at': '12:00',
            'extra_bands': [{'type': 'Peaking', 'freq_hz': 63, 'q': 4, 'gain_db': -3}]})

    def test_emitted_text_is_the_yaml(self):
        out = run('emit-yaml')[1]
        self.assertEqual(out, json.loads(run('emit-yaml', '--json')[1])['yaml'])
        self.assertEqual(dsp_linter.lint_dsp_config(read_yaml(out))['verdict'], 'pass')

    def test_config_from_stdin(self):
        status, out, _ = run('contour', '--config', '-', '--json', stdin=b'{"target_spl_db": 58, "standard": "2023"}')
        inputs = json.loads(out)['inputs']
        self.assertEqual((status, inputs['target_spl_db'], inputs['standard']), (0, 58, '2023'))

    def test_order_of_preset_config_and_options(self):
        data = b'{"preset": "morning-coffee", "strength": 0.4, "limiter_dbfs": -5}'
        inputs = json.loads(run('contour', '--config', '-', '--strength', 0.6, '--json', stdin=data)[1])['inputs']
        self.assertEqual([inputs[key] for key in ('target_spl_db', 'limiter_dbfs', 'strength')], [62, -5, 0.6])

    @cases(('nan', b'{"strength": NaN}', 2), ('bool', b'{"strength": true}', 2), ('text', b'{"strength": "1"}', 2),
           ('null', b'{"strength": null}', 2), ('unknown', b'{"boost": 1}', 2), ('not_json', b'x', 2),
           ('deep', b'[' * 40, 2), ('large', b' ' * (2 << 20), 2), ('preset', b'{"preset": 3}', 2),
           ('boost', b'{"trim_db": 0.5}', 1), ('limiter', b'{"limiter_dbfs": -13}', 1), ('fine', b'{}', 0),
           ('band', b'{"extra_bands": [{"type": "Peaking", "freq_hz": 50, "q": 2, "gain_db": 1}]}', 1))
    def test_config_status(self, data, status):
        self.assertEqual(run('contour', '--config', '-', stdin=data)[0], status)

    @cases(*NUMBER_FIELDS, 'port_tuning_hz', 'channels', 'sample_rate_hz', 'steps_spl_db')
    def test_config_refuses_bools_and_infinities(self, field):
        for word in ('true', 'false', 'NaN', 'Infinity', '-Infinity', '1e999', '-1e999'):
            value = f'[{word}]' if field == 'steps_spl_db' else word
            box = ', "enclosure": "ported"' if field == 'port_tuning_hz' else ''
            status, out, err = run('dose', '--config', '-', stdin=f'{{"{field}": {value}{box}}}'.encode())
            self.assertEqual((status, out), (2, ''), word)
            self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    @cases('target-spl', 'reference-spl', 'strength', 'limiter-dbfs', 'trim-db', 'delay-ms', 'subsonic-hpf-hz',
           'session-minutes', 'source-peak-dbfs', 'quiet-max-spl', 'level-db', 'steps')
    def test_options_refuse_nan_and_infinities(self, option):
        for word in ('nan', 'inf', '-inf', '1e999', 'true'):
            status, out, err = run('dose', f'--{option}={word}')
            self.assertEqual((status, out), (2, ''), word)
            self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    @cases(('limiter_low', 'limiter-dbfs', -12, -12.001), ('limiter_high', 'limiter-dbfs', -0.1, -0.099),
           ('limiter_zero', 'limiter-dbfs', -0.1, 0.0), ('delay_low', 'delay-ms', 0, -0.001),
           ('delay_high', 'delay-ms', 20, 20.001), ('play_cap', 'session-minutes', 240, 240.1),
           ('trim', 'trim-db', 0, 0.001))
    def test_last_allowed_and_first_refused(self, option, allowed, refused):
        for command in self.COMMANDS:
            self.assertEqual(run(command, f'--{option}={allowed}', '--steps=65')[0], 0)
            self.assertEqual(run(command, f'--{option}={refused}', '--steps=65')[0], 1)

    def test_missing_file(self):
        status, out, err = run('dose', '--config', 'does/not/exist.json')
        self.assertEqual((status, out), (2, ''))
        self.assertIn('No such file', err)

    def test_dose_level(self):
        status, out, _ = run('dose', '--level-db', 91, '--session-minutes', 120)
        self.assertEqual(status, 1)
        self.assertIn('NIOSH (85 dB, 3 dB): 100 %', out)
        self.assertEqual(run('contour', '--level-db', 91)[0], 2)

    def test_error_has_no_control_characters(self):
        self.assertNotIn('\x1b', run('contour', '--preset', 'a\x1b[31m')[2])


@expand
@unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
class ProcessTest(Case):
    COMMAND = (sys.executable, '-B', '-m', 'garage_audio.loudness_contour_engine')

    def closed(self, *args, streams=('stdout',)):
        """(exit status, what the other streams got) with a stdout, stderr or both that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([*self.COMMAND, *args], text=True, cwd=ROOT, timeout=60, **{
                name: writer if name in streams else subprocess.PIPE for name in ('stdout', 'stderr')})
        finally:
            os.close(writer)
        return done.returncode, (done.stdout or '') + (done.stderr or '')

    @cases(('contour', 0, 'contour'), ('ladder_json', 0, 'ladder', '--json'), ('emit_yaml', 0, 'emit-yaml'),
           ('presets', 0, 'presets'), ('help', 0, '--help'), ('help_of_a_command', 0, 'ladder', '--help'),
           ('dose_failed', 1, 'dose', '--level-db', '100'), ('ladder_failed', 1, 'ladder', '--session-minutes', '241'),
           ('violation', 1, 'contour', '--trim-db', '1'),
           ('violation_json', 1, 'emit-yaml', '--delay-ms', '30', '--json'),
           ('unusable_json', 2, 'contour', '--strength', 'nan', '--json'))
    def test_closed_pipe_keeps_the_verdict(self, status, *args):
        self.assertEqual(self.closed(*args), (status, ''))

    def test_closed_pipe_does_not_hide_an_error_that_stdout_never_got(self):
        status, err = self.closed('contour', '--strength', 'nan')
        self.assertEqual(status, 2)
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    @cases(('violation', 1, 'emit-yaml', '--trim-db', '1'), ('failed', 1, 'emit-yaml', '--session-minutes', '241'),
           ('unusable', 2, 'contour', '--strength', 'nan'), ('usage', 2, 'contour', '--unknown'))
    def test_closed_stderr_keeps_the_verdict(self, status, *args):
        for streams in (('stderr',), ('stdout', 'stderr')):
            self.assertEqual(self.closed(*args, streams=streams), (status, ''))

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_full_disk_is_2_without_a_traceback(self):
        for args in (('emit-yaml',), ('dose', '--level-db', '100')):
            with open('/dev/full', 'w', encoding='ascii') as full:
                done = subprocess.run([*self.COMMAND, *args], stdout=full, stderr=subprocess.PIPE, text=True, cwd=ROOT,
                                      timeout=60)
            self.assertEqual(done.returncode, 2)
            self.assertRegex(done.stderr, r'\Aerror: the output cannot be written: [^\n]+\n\Z')

    def test_reader_that_leaves_early(self):
        """More than a pipe holds, so that the reader leaves in the middle of the report."""
        steps = ','.join(str(45 + index) for index in range(32))
        with subprocess.Popen([*self.COMMAND, 'ladder', '--steps', steps, '--json'], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, cwd=ROOT) as process:
            self.assertEqual(process.stdout.read(1), b'{')
            process.stdout.close()
            err = process.stderr.read()
            self.assertEqual((process.wait(60), err), (0, b''))

    def test_runs_as_a_module(self):
        done = subprocess.run([*self.COMMAND, 'dose'], capture_output=True, text=True, cwd=ROOT, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('Verdict: PASS', done.stdout)


class SourceTest(Case):
    SOURCE = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(SOURCE)

    def test_imports_only_the_standard_library_and_the_linter(self):
        names = set()
        for node in ast.walk(self.TREE):
            if isinstance(node, ast.Import):
                names |= {item.name for item in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level:
                self.assertEqual(node.module, 'dsp_linter')
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module)
        self.assertLessEqual(names, set(sys.stdlib_module_names))
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'http', 'shutil', 'ctypes'})

    def test_opens_only_the_stated_file_and_the_null_device(self):
        used = [node.attr for node in ast.walk(self.TREE) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'os']
        self.assertEqual(used.count('open'), 2)
        self.assertLessEqual(set(used), {'open', 'fdopen', 'fstat', 'devnull', 'O_RDONLY', 'O_WRONLY', 'dup2', 'close'})

    def test_does_not_read_the_clock_or_the_environment(self):
        self.assertNotRegex(self.SOURCE, r'environ|getenv|datetime|import time|expanduser|gethostname')

    def test_has_no_address_or_home_path(self):
        self.assertNotRegex(self.SOURCE, r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/(?:home|Users)/|(?:[0-9a-f]{2}:){5}[0-9a-f]{2}')


if __name__ == '__main__':
    unittest.main()
