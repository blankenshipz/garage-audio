"""Tests of garage_audio.mic_calibration_file_engine. Synthetic, offline, standard library only."""
import ast
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import mic_calibration_file_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402
from garage_audio.dynamic_range_compressor_engine import parse_yaml  # noqa: E402

Error = engine.MicCalibrationFileError
SAFE = ('umik1_90deg_ceiling_clean', 'umik1_0deg_on_axis_clean', 'orientation_mismatch_0deg_file_at_90deg',
        'corrupted_spike_and_narrow_band')
UNSAFE = ('unsafe_measurement_ceiling_0dbfs', 'unsafe_extreme_45db_corrupted_file')
SENS = '"Sens Factor =-0.985dB, SERNO: 700-0000"\n'
ON_AXIS, CEILING = '0deg_on_axis', '90deg_ceiling_diffuse'


def cal(*rows, sens=0.0):
    return engine.Calibration(rows, sens)


def flat(treble=0.0, sens=0.0):
    """0 dB up to 4 kHz and ``treble`` from 8 kHz on."""
    return cal((20, 0.0), (1000, 0.0), (4000, 0.0), (8000, treble), (20000, treble), sens=sens)


def codes(calibration, mode=ON_AXIS):
    return [item['code'] for item in engine.audit_calibration(calibration, mode)['findings']]


class Case(unittest.TestCase):
    def refused(self, call, *args, text='', **kwargs):
        with self.assertRaises(Error) as caught:
            call(*args, **kwargs)
        self.assertIn(text, str(caught.exception))


class ParserTests(Case):
    ROWS = ((20.0, -1.0, None), (1000.0, 0.0, None), (20000.0, 2.5, None))

    def parse(self, text):
        return engine.parse_calibration_text(text)

    def test_spaces(self):
        self.assertEqual(self.parse('20 -1.0\n  1000    0\n20000 2.5  \n').rows, self.ROWS)

    def test_tabs(self):
        self.assertEqual(self.parse('20\t-1.0\n1000\t0\n20000\t2.5').rows, self.ROWS)

    def test_commas(self):
        self.assertEqual(self.parse('20,-1.0\n1000, 0\n20000 , 2.5\n').rows, self.ROWS)

    def test_crlf(self):
        self.assertEqual(self.parse('20 -1.0\r\n\r\n1000 0\r\n20000 2.5\r\n').rows, self.ROWS)

    def test_byte_order_mark(self):
        self.assertEqual(self.parse('\ufeff20 -1.0\n1000 0\n20000 2.5').rows, self.ROWS)

    def test_comments_and_blank_lines(self):
        self.assertEqual(self.parse('# a\n* b 1 2\n"c"\n\n20 -1.0\n# 30 5\n1000 0\n   \n20000 2.5\n').rows, self.ROWS)

    def test_heading(self):
        self.assertEqual(self.parse('Freq(Hz) SPL(dB)\n20 -1.0\n1000 0\n20000 2.5\n').rows, self.ROWS)

    def test_damaged_first_row_is_no_heading(self):
        self.refused(self.parse, 'x20 1.0\n30 1\n40 1\n50 1', text='line 1: malformed')

    def test_three_columns_with_phase(self):
        found = self.parse('20 -1.0 12.5\n1000 0 0\n20000 2.5 -90\n')
        self.assertEqual([row[2] for row in found.rows], [12.5, 0.0, -90.0])

    def test_three_columns_with_commas(self):
        self.assertEqual(self.parse('20,-1.0,12.5\n1000,0.0,0\n20000,2.5,-90').rows[0], (20.0, -1.0, 12.5))

    def test_scientific_notation(self):
        self.assertEqual(self.parse('2e1 -1.0\n1.0E+3 0\n2.0e4 2.5').rows, self.ROWS)

    def test_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'mic.txt')
            path.write_bytes((SENS + '20\t-1.0\n1000\t0\n20000\t2.5\n').replace('\n', '\r\n').encode())
            found = engine.parse_calibration_file(path)
        self.assertEqual((found.rows, found.sens_factor_db), (self.ROWS, -0.985))

    def test_latin1_comment(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'mic.txt')
            path.write_bytes(b'* 90\xb0\n20 -1.0\n1000 0\n20000 2.5\n')
            self.assertEqual(engine.parse_calibration_file(path).rows, self.ROWS)

    def test_missing_file_and_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            self.refused(engine.parse_calibration_file, Path(folder, 'none.txt'), text='cannot be read')
            self.refused(engine.parse_calibration_file, folder, text='regular file')

    def test_malformed_rows(self):
        for row in ('500', '500 1 2 3', '500 abc', '500 1.0dB', '500,,1', '500.0xx 1', 'word 1'):
            with self.subTest(row):
                self.refused(self.parse, f'20 0.0\n{row}\n1000 0\n20000 0\n', text='line 2: malformed')

    def test_decimal_commas(self):
        for text in ('20,0 -1,5\n1000,0 0,0\n20000,0 1,0', '20,0\t1\n1000,0\t2\n20000,0\t3', '20,0,5\n1000,0,1\n2000,1,5'):
            with self.subTest(text):
                self.refused(self.parse, text, text='malformed')

    def test_nan_and_infinity(self):
        for row in ('nan 0', '500 NaN', '500 inf', '500 -Infinity', '500 0 nan'):
            with self.subTest(row):
                self.refused(self.parse, f'{row}\n1000 0\n2000 0\n20000 0', text='NaN and infinity')
        self.refused(self.parse, '20 0\n1000 1e999\n2000 0', text='too large')

    def test_too_few_rows(self):
        for text in ('', '# nothing\n', '20 0\n1000 0\n'):
            with self.subTest(text):
                self.refused(self.parse, text, text='valid data rows')

    def test_binary_and_oversized(self):
        self.refused(self.parse, '20 0\0\n', text='plain text')
        self.refused(self.parse, '#' * (engine.MAX_BYTES + 1), text='larger than')
        self.refused(self.parse, b'20 0', text='must be text')


class SensFactorTests(Case):
    def sens(self, line):
        return engine.parse_calibration_text(line + '\n20 0.0\n1000 0\n20000 0\n').sens_factor_db

    def test_quoted_umik_header(self):
        self.assertEqual(self.sens('"Sens Factor =-0.985dB, SERNO: 700-0000"'), -0.985)

    def test_unquoted(self):
        self.assertEqual(self.sens('Sens Factor = 1.25 dB'), 1.25)

    def test_no_space_before_the_serial(self):
        self.assertEqual(self.sens('"Sens Factor =-0.985dB,700-0000"'), -0.985)

    def test_case(self):
        self.assertEqual(self.sens('SENS FACTOR=+2.5DB'), 2.5)
        self.assertEqual(self.sens('sens factor = -.5db'), -0.5)

    def test_hash_comment(self):
        self.assertEqual(self.sens('# Sens Factor = -1.5 dB'), -1.5)

    def test_star_comment(self):
        self.assertEqual(self.sens('* Sens Factor: 3dB'), 3.0)

    def test_after_the_rows(self):
        found = engine.parse_calibration_text('20 0\n1000 0\n20000 0\n# Sens Factor = -2.0 dB')
        self.assertEqual(found.sens_factor_db, -2.0)

    def test_missing(self):
        self.assertIsNone(self.sens('# no such value'))
        self.assertIsNone(self.sens('# the Sens Factor is unknown'))

    def test_unreadable_is_refused_and_not_missing(self):
        for value in ('', 'abc', 'nan dB', 'inf', '-0,985dB', '1.2.3dB'):
            with self.subTest(value):
                self.refused(self.sens, f'"Sens Factor ={value}"', text='Sens Factor must be')

    def test_limit(self):
        self.assertEqual(self.sens('# Sens Factor = -30.0 dB'), -30.0)
        self.refused(self.sens, '# Sens Factor = 30.01 dB', text='sens_factor_db')
        self.refused(self.sens, '# Sens Factor = -45 dB', text='sens_factor_db')

    def test_contradiction(self):
        self.refused(self.sens, '# Sens Factor = 1 dB\n# Sens Factor = 2 dB', text='more than one')


class CalibrationTests(Case):
    def test_frequencies_not_positive(self):
        for freq in (0, -20.0):
            with self.subTest(freq):
                self.refused(cal, (freq, 0), (100, 0), (1000, 0), text='above 0 Hz')

    def test_duplicate_frequency(self):
        self.refused(cal, (20, 0), (100, 0), (100, 1), text='strictly increasing')

    def test_descending_frequency(self):
        self.refused(cal, (20, 0), (1000, 0), (100, 1), text='strictly increasing')

    def test_correction_limit(self):
        self.assertEqual(cal((20, 30.0), (100, -30.0), (1000, 0)).corrections, [30.0, -30.0, 0.0])
        for value in (30.001, -30.001, 45):
            with self.subTest(value):
                self.refused(cal, (20, 0), (100, value), (1000, 0), text='corr_db')

    def test_values_that_are_no_finite_numbers(self):
        for value in (math.nan, math.inf, -math.inf, True, '1', None, 10 ** 400):
            with self.subTest(value):
                self.refused(cal, (20, 0), (100, value), (1000, 0))
                self.refused(cal, (20, 0), (value, 0), (100000, 0))

    def test_sens_factor(self):
        for value in (math.nan, 31, '1', False):
            with self.subTest(value):
                self.refused(cal, (20, 0), (100, 0), (1000, 0), sens=value)

    def test_shape(self):
        self.refused(engine.Calibration, 'abc', text='list')
        self.refused(cal, (20, 0), (100,), (1000, 0), text='row 2')

    def test_other_types_are_refused(self):
        self.refused(engine.interpolate_correction, [(20, 0)], [100], text='Calibration')


class InterpolationTests(Case):
    CAL = cal((100, 0.0), (1000, 2.0), (10000, -4.0))

    def test_known_points(self):
        self.assertEqual(engine.interpolate_correction(self.CAL, [100, 1000, 10000]), [0.0, 2.0, -4.0])

    def test_geometric_middle_is_the_mean(self):
        found = engine.interpolate_correction(self.CAL, [math.sqrt(1e5), math.sqrt(1e7)])
        self.assertAlmostEqual(found[0], 1.0, 12)
        self.assertAlmostEqual(found[1], -1.0, 12)

    def test_by_hand(self):
        # log10(200 / 100) / log10(1000 / 100) = 0.30103, times 2 dB
        self.assertAlmostEqual(engine.interpolate_correction(self.CAL, [200])[0], 0.60206, 5)

    def test_not_linear_in_hz(self):
        self.assertGreater(engine.interpolate_correction(self.CAL, [550])[0], 1.4)

    def test_ends_are_held(self):
        self.assertEqual(engine.interpolate_correction(self.CAL, [1, 99.9, 10001, 96000]), [0.0, 0.0, -4.0, -4.0])

    def test_any_order(self):
        self.assertEqual(engine.interpolate_correction(self.CAL, [10000, 100]), [-4.0, 0.0])

    def test_bad_frequencies(self):
        for value in (0, -1, math.nan, math.inf, 'a'):
            with self.subTest(value):
                self.refused(engine.interpolate_correction, self.CAL, [value])
        self.refused(engine.interpolate_correction, self.CAL, 100, text='list')


class CompensationTests(Case):
    def test_microphone_response_is_subtracted(self):
        row, = engine.compensate_sweep(cal((20, 2.0), (1000, 2.0), (20000, 2.0)), [(1000, 80.0)])
        self.assertEqual((row['corr_db'], row['compensated_db']), (2.0, 78.0))

    def test_sens_factor_is_added(self):
        row, = engine.compensate_sweep(cal((20, 2.0), (1000, 2.0), (20000, 2.0), sens=-0.985), [(1000, 80.0)])
        self.assertEqual(row['compensated_db'], 77.015)

    def test_missing_sens_factor_counts_as_zero(self):
        rows = [(100, 70.0), (5000, 72.0)]
        self.assertEqual(engine.compensate_sweep(flat(1.0, None), rows), engine.compensate_sweep(flat(1.0, 0.0), rows))

    def test_sens_factor_does_not_change_the_shape(self):
        rows = [(50, 70.0), (1000, 72.0), (9000, 65.0)]
        one, two = (engine.compensate_sweep(flat(-3.0, sens), rows) for sens in (0.0, 4.0))
        self.assertEqual({round(b['compensated_db'] - a['compensated_db'], 9) for a, b in zip(one, two)}, {4.0})

    def test_microphone_error_is_undone(self):
        mic = engine.parse_calibration_text(engine.PRESETS[SAFE[0]]['calibration_text'])
        raw = [(freq, 75.0 + corr) for freq, corr, _ in mic.rows]
        for row in engine.compensate_sweep(mic, raw):
            self.assertAlmostEqual(row['compensated_db'], 75.0 - 0.985, 6)

    def test_held_points_are_marked(self):
        rows = engine.compensate_sweep(cal((100, 1.0), (1000, 0.0), (10000, 3.0)), [(50, 0), (100, 0), (20000, 0)])
        self.assertEqual([row['clamped'] for row in rows], [True, False, True])
        self.assertEqual([row['compensated_db'] for row in rows], [-1.0, -1.0, -3.0])

    def test_held_points_are_flagged(self):
        report = engine.analyze(flat(), ON_AXIS, [(10, 70.0)])
        self.assertEqual(report['flags'], ['SWEEP_OUTSIDE_COVERAGE_WARN'])

    def test_bad_sweeps(self):
        for rows in ([], 'abc', [(100,)], [(0, 1)], [(100, math.nan)], [(100, 1), (100, 2)], [(200, 1), (100, 2)]):
            with self.subTest(rows):
                self.refused(engine.compensate_sweep, flat(), rows)

    def test_sweep_text(self):
        self.assertEqual(engine.parse_sweep_text('* REW\n100 70.5 12\n200 71.5 13\n'), [(100.0, 70.5), (200.0, 71.5)])

    def test_sweep_is_optional(self):
        self.assertIsNone(engine.analyze(flat(), ON_AXIS)['compensation']['rows'])


class AuditTests(Case):
    def test_clean(self):
        self.assertEqual(codes(flat()), [])

    def test_coverage_limits_are_accepted(self):
        self.assertEqual(codes(cal((25.0, 0), (1000, 0), (18000.0, 0))), [])

    def test_narrow_at_the_bottom(self):
        self.assertEqual(codes(cal((25.1, 0), (1000, 0), (20000, 0))), ['NARROW_BAND_COVERAGE_WARN'])

    def test_narrow_at_the_top(self):
        self.assertEqual(codes(cal((20, 0), (1000, 0), (17999, 0))), ['NARROW_BAND_COVERAGE_WARN'])

    def test_step_at_the_limit(self):
        self.assertEqual(codes(cal((20, 0.1), (1000, 3.1), (20000, 0.1 + 0.2 + 2.8))), [])

    def test_spike_up_and_down(self):
        mic = cal((20, 0), (500, 3.1), (1000, 0), (20000, 0))
        self.assertEqual(codes(mic), ['CALIBRATION_FILE_SPIKE_WARNING'])
        self.assertEqual([item['delta_db'] for item in engine.audit_calibration(mic, ON_AXIS)['spikes']], [3.1, -3.1])

    def test_extreme(self):
        rows = [(20, -12.1), (30, -9.5), (50, -7), (80, -4.5), (150, -2), (1000, 0), (20000, 0)]
        self.assertEqual(codes(cal(*rows)), ['EXTREME_MIC_CORRECTION_WARN'])
        self.assertEqual(codes(cal((20, -12.0), *rows[1:])), [])

    def test_missing_sens_factor(self):
        self.assertEqual(codes(flat(sens=None)), ['SENS_FACTOR_MISSING_WARN'])
        self.assertEqual(engine.audit_calibration(flat(sens=None))['sens_factor'],
                         {'present': False, 'value_db': None, 'used_db': 0.0})

    def test_zero_sens_factor_is_not_missing(self):
        self.assertTrue(engine.audit_calibration(flat(sens=0.0))['sens_factor']['present'])


class OrientationTests(Case):
    FLAG = ['ORIENTATION_FILE_MISMATCH_SUSPECTED']

    def test_0deg_file_on_axis(self):
        self.assertEqual(codes(flat(1.0), ON_AXIS), [])

    def test_0deg_file_at_the_ceiling(self):
        self.assertEqual(codes(flat(1.0), CEILING), self.FLAG)

    def test_90deg_file_at_the_ceiling(self):
        self.assertEqual(codes(flat(-2.9), CEILING), [])

    def test_90deg_file_on_axis(self):
        self.assertEqual(codes(flat(-2.9), ON_AXIS), self.FLAG)

    def test_threshold(self):
        self.assertEqual(engine.orientation_signature(flat(-2.0))[1], ON_AXIS)
        self.assertEqual(engine.orientation_signature(flat(-2.01))[1], CEILING)

    def test_offset_is_relative_to_1khz(self):
        shifted = cal((20, 5.0), (1000, 5.0), (4000, 5.0), (8000, 2.0), (20000, 2.0))
        offset, seen = engine.orientation_signature(shifted)
        self.assertAlmostEqual(offset, -3.0, 9)
        self.assertEqual(seen, CEILING)

    def test_mean_over_log_frequency(self):
        # A straight line over log frequency from 0 dB at 8 kHz to -6 dB at 16 kHz has its mean in the middle.
        offset, _ = engine.orientation_signature(cal((20, 0), (1000, 0), (8000, 0), (16000, -6), (20000, -6)))
        self.assertAlmostEqual(offset, -3.0, 9)

    def test_not_judged_without_treble_or_reference(self):
        for mic in (cal((20, 0), (1000, 0), (15000, -9)), cal((1001, 0), (8000, -9), (20000, -9))):
            self.assertEqual(engine.orientation_signature(mic), (None, None))
            self.assertNotIn(self.FLAG[0], codes(mic))
            self.assertIsNone(engine.audit_calibration(mic)['orientation']['matches'])

    def test_unknown_mode(self):
        for mode in ('45deg', '', None, 90, '0DEG_ON_AXIS', []):
            with self.subTest(mode):
                self.refused(engine.audit_calibration, flat(), mode, text='orientation_mode')


class SessionTests(Case):
    build = staticmethod(engine.build_measurement_session)

    def test_defaults(self):
        found = self.build()
        self.assertEqual([found[key] for key in ('measurement_ceiling_dbfs', 'gain_db', 'limiter_dbfs',
                                                 'effective_ceiling_dbfs')], [-12.0] * 4)

    def test_ceiling_above_the_limit(self):
        for value in (0, -11.99, -11.9999999, 6, math.nan, math.inf, True, '-12', None):
            with self.subTest(value):
                self.refused(self.build, value, text='measurement_ceiling_dbfs')

    def test_no_boost(self):
        for value in (0.01, 3, math.inf, math.nan):
            with self.subTest(value):
                self.refused(self.build, gain_db=value, text='gain_db')

    def test_limiter_range(self):
        for value in (-12.01, -0.09, 0, 1, math.nan):
            with self.subTest(value):
                self.refused(self.build, limiter_dbfs=value, text='limiter_dbfs')
        for value in (-12.0, -0.1):
            self.assertEqual(self.build(limiter_dbfs=value)['limiter_dbfs'], value)

    def test_a_lower_ceiling_lowers_the_gain(self):
        found = self.build(-20)
        self.assertEqual((found['gain_db'], found['effective_ceiling_dbfs']), (-20.0, -20.0))

    def test_limiter_alone_can_hold_the_ceiling(self):
        self.assertEqual(self.build(gain_db=0)['effective_ceiling_dbfs'], -12.0)

    def test_loud_combinations_are_refused(self):
        self.refused(self.build, gain_db=-3, limiter_dbfs=-1, text='above the measurement ceiling')
        self.refused(self.build, -20, gain_db=-3, text='above the measurement ceiling')

    def test_rounding_never_raises_a_level(self):
        found = self.build(-12.004)
        self.assertEqual(found['gain_db'], -12.01)
        self.assertLessEqual(found['effective_ceiling_dbfs'], found['measurement_ceiling_dbfs'])

    def test_limiter_is_last_and_devices_are_placeholders(self):
        config = self.build()['camilladsp_config']
        self.assertEqual(config['pipeline'][-1]['names'][-1], 'measurement_limiter')
        self.assertEqual(config['devices']['capture']['device'], 'hw:CAPTURE_PLACEHOLDER')
        self.assertEqual(config['devices']['playback']['device'], 'hw:PLAYBACK_PLACEHOLDER')

    def test_yaml_is_the_configuration_and_passes_the_linter(self):
        for options in ({}, {'gain_db': 0}, {'limiter_dbfs': -0.1}, {'measurement_ceiling_dbfs': -33.33}):
            with self.subTest(options):
                found = self.build(**options)
                config = parse_yaml(found['camilladsp_yaml'])
                self.assertEqual(config, found['camilladsp_config'])
                lint = lint_dsp_config(config)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))


class PresetTests(Case):
    def test_names(self):
        self.assertEqual([item['name'] for item in engine.list_presets()], [*SAFE, *UNSAFE])
        self.assertEqual([item['name'] for item in engine.list_presets() if item['unsafe']], [*UNSAFE])

    def test_flags(self):
        expected = ([], [], ['ORIENTATION_FILE_MISMATCH_SUSPECTED'],
                    ['NARROW_BAND_COVERAGE_WARN', 'CALIBRATION_FILE_SPIKE_WARNING', 'SWEEP_OUTSIDE_COVERAGE_WARN'])
        for name, flags in zip(SAFE, expected):
            with self.subTest(name):
                report = engine.analyze_preset(name)
                self.assertEqual((report['flags'], report['verdict']), (flags, 'WARN' if flags else 'PASS'))

    def test_yaml_of_every_safe_preset_passes_the_linter(self):
        for name in SAFE:
            with self.subTest(name):
                session = engine.analyze_preset(name)['measurement_session']
                lint = lint_dsp_config(parse_yaml(session['camilladsp_yaml']))
                self.assertEqual((lint['violations'], lint['warnings']), ([], []))
                self.assertEqual(session['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_unsafe(self):
        self.refused(engine.analyze_preset, UNSAFE[0], text='measurement_ceiling_dbfs')
        self.refused(engine.analyze_preset, UNSAFE[1], text='corr_db')

    def test_unknown(self):
        for name in ('nope', None, 1, []):
            with self.subTest(name):
                self.refused(engine.analyze_preset, name, text='unknown preset')

    def test_deterministic_and_never_applied(self):
        for name in SAFE:
            one, two = engine.analyze_preset(name), engine.analyze_preset(name)
            self.assertEqual(json.dumps(one), json.dumps(two))
            self.assertEqual((one['applied'], one['live_sound_changed']), (False, False))


class CommandTests(Case):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.mic_calibration_file_engine', *args], cwd=ROOT,
                              capture_output=True, text=True, timeout=60)

    def good(self, *args):
        done = self.run_cli(*args)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        return done.stdout

    def bad(self, *args, text=''):
        done = self.run_cli(*args)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')
        self.assertIn(text, done.stderr)

    def with_file(self, content, call, *args, **kwargs):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'mic.txt')
            Path(path).write_text(content)
            return call('--input', path, *args, **kwargs)

    def test_list_presets(self):
        lines = self.good('--list-presets').splitlines()
        self.assertEqual([line.split()[0] for line in lines], [*SAFE, *UNSAFE])

    def test_default_preset(self):
        self.assertIn('preset umik1_90deg_ceiling_clean', self.good())

    def test_warnings_exit_0(self):
        self.assertIn('[WARN] CALIBRATION_FILE_SPIKE_WARNING', self.good('--preset', SAFE[3]))

    def test_json(self):
        report = json.loads(self.good('--preset', SAFE[2], '--json'))
        self.assertLessEqual({'schema_version', 'kind', 'preset', 'ok', 'verdict', 'flags', 'findings', 'coverage',
                              'sens_factor', 'orientation', 'compensation', 'measurement_session', 'safety_note'},
                             set(report))
        self.assertEqual((report['preset'], report['sens_factor']['value_db']), (SAFE[2], -0.985))
        self.assertEqual(report['measurement_session']['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})

    def test_emit_yaml_of_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                lint = lint_dsp_config(parse_yaml(self.good('--preset', name, '--emit-yaml')))
                self.assertEqual((lint['violations'], lint['warnings']), ([], []))

    def test_unsafe_presets(self):
        self.bad('--preset', UNSAFE[0], text='measurement_ceiling_dbfs')
        self.bad('--preset', UNSAFE[1], '--json', text='corr_db')
        self.bad('--preset', UNSAFE[0], '--emit-yaml')

    def test_unknown_preset(self):
        self.bad('--preset', 'nope', text='unknown preset')
        self.bad('--preset', '', text='unknown preset')

    def test_input(self):
        report = json.loads(self.with_file('20 0.0\n1000 0\n20000 0\n', self.good, '--json', '--orientation-mode', ON_AXIS))
        self.assertEqual((report['preset'], report['compensation']['rows']), (None, None))
        self.assertEqual(report['flags'], ['SENS_FACTOR_MISSING_WARN'])

    def test_input_and_sweep(self):
        with tempfile.TemporaryDirectory() as folder:
            mic, sweep = Path(folder, 'mic.txt'), Path(folder, 'sweep.txt')
            mic.write_text(SENS + '20 1.0\n1000 1.0\n20000 1.0\n')
            sweep.write_text('100 70.0\n200 71.0\n')
            report = json.loads(self.good('--input', str(mic), '--sweep', str(sweep), '--json'))
        self.assertEqual([row['compensated_db'] for row in report['compensation']['rows']], [68.015, 69.015])

    def test_bad_input(self):
        for content in ('20 0\n1000 0\n', '20 0\n1000 nan\n2000 0\n', '20 0\n10 0\n2000 0\n', '20 0\n1000 31\n2000 0\n',
                        '# Sens Factor = 31 dB\n20 0\n1000 0\n2000 0\n', '20 0\noops\n2000 0\n3000 0\n'):
            with self.subTest(content):
                self.with_file(content, self.bad)
        self.bad('--input', 'does-not-exist.txt', text='cannot be read')

    def test_unsafe_levels(self):
        self.bad('--measurement-ceiling-dbfs', '-11.9', text='measurement_ceiling_dbfs')
        self.bad('--measurement-ceiling-dbfs', 'nan', text='finite')
        self.bad('--gain-db', '0.1', text='gain_db')
        self.bad('--limiter-dbfs', '0', text='limiter_dbfs')
        self.bad('--orientation-mode', 'sideways', text='orientation_mode')

    def test_usage_errors(self):
        self.bad('--nope')
        self.bad('--json', '--emit-yaml')


class RepositoryTests(unittest.TestCase):
    def test_registered_last_in_the_runner(self):
        tree = ast.parse((ROOT / 'scripts/run-synthetic-tests').read_text())
        tests = next(ast.literal_eval(node.value) for node in tree.body
                     if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS')
        self.assertIn('mic_calibration_file_engine.py', tests)
        self.assertLess(tests.index('port_velocity_advisor.py'), tests.index('mic_calibration_file_engine.py'))
        self.assertEqual(tests.count('mic_calibration_file_engine.py'), 1)


if __name__ == '__main__':
    unittest.main()
