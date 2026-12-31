"""The microphone calibration engine: parser, limits, orientation, interpolation, SPL, noise, loopback, DSP, command.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Table cases become one test
method each. Run it with PYTHONPATH=. python3 -B tests/mic_calibration_engine.py.
"""
import contextlib
import copy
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import mic_calibration_engine as mc

NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '-20', 'empty': '',
               'list': [1], 'object': {}, 'huge_int': 10 ** 400}
EXPECTED = {
    'umik1_0deg_garage_clean': ('PASS', None), 'umik1_90deg_room_sweep': ('PASS', None),
    'ecm8000_umc1820_48v_loopback': ('PASS', None), 'high_hvac_noise_floor_warn': ('WARN', 'NOISE_FLOOR_LOW_BAND_WARN'),
    'clipped_preamp_fail': ('FAIL', 'MIC_PREAMP_CLIPPED_FAIL'), 'unsafe_sweep_level_fail': ('FAIL', 'UNSAFE_SWEEP_LEVEL'),
    'corrupt_cal_file_fail': ('FAIL', 'CAL_ROW_MALFORMED_FAIL'),
    'swapped_orientation_warn': ('WARN', 'ORIENTATION_MISMATCH_WARN'), 'usb_clock_drift_warn': ('WARN', 'CLOCK_DRIFT_WARN')}
ENV = {'PATH': os.defpath, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1'}


def table(cases):
    """One test method per case: {name: arguments}."""
    def mark(function):
        function.cases = cases
        return function
    return mark


def expand(cls):
    for name, function in list(vars(cls).items()):
        cases = getattr(function, 'cases', None)
        if cases is None:
            continue
        delattr(cls, name)
        for index, (label, arguments) in enumerate(cases.items()):
            full = f"{name}__{index:02d}_{re.sub(r'[^0-9A-Za-z]+', '_', str(label))}"
            assert not hasattr(cls, full), full
            arguments = arguments if isinstance(arguments, tuple) else (arguments,)
            setattr(cls, full, lambda self, _f=function, _a=arguments: _f(self, *_a))
    return cls


def rows(low=20.0, high=20000.0, count=31, value=lambda freq: 0.0):
    grid = [low * (high / low) ** (i / (count - 1)) for i in range(count)]
    grid[-1] = high
    return [(freq, value(freq)) for freq in grid]


def text(points=None, header='* synthetic, 0deg', sep='\t'):
    points = rows() if points is None else points
    return '\n'.join([header, *(sep.join(repr(float(value)) for value in row) for row in points)]) + '\n'


def treble(db):
    """Flat to 8 kHz, then a straight line over octaves that reaches ``db`` at 20 kHz."""
    return lambda freq: 0.0 if freq <= 8000 else db * math.log2(freq / 8000) / math.log2(2.5)


def codes(report):
    return [item['code'] for item in report['findings']]


def validate(source, expected=None):
    return mc.validate_calibration(source, expected_orientation=expected)


def chain(**values):
    return mc.verify_measurement_chain({'sweep_level_dbfs': -18.0, **values})


def bands(snr=50.0, **changed):
    return {str(band): {'signal_dbfs': -40.0, 'noise_dbfs': -40.0 - changed.get(f'b{band}', snr)}
            for band in mc.OCTAVE_BANDS_HZ}


def loop(arrivals, **values):
    return chain(loopback={'sample_rate_hz': 48000, 'arrivals_samples': arrivals, **values})


def run(*argv):
    """(exit status, stdout, stderr) of main()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = mc.main(list(argv))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def command(*argv):
    return [sys.executable, '-B', '-m', 'garage_audio.mic_calibration_engine', *argv]


class Case(unittest.TestCase):
    def refused(self, function, *args, code=None, **kwargs):
        with self.assertRaises(mc.MicCalibrationError) as caught:
            function(*args, **kwargs)
        if code:
            self.assertEqual(caught.exception.code, code)
        return caught.exception


@expand
class Parser(Case):
    @table({
        'plain': ('"Sens Factor =-1.2345dB, SERNO: 7001234"', -1.2345, '7001234', None),
        'spaces': ('"Sens Factor = -1.2345 dB , SERNO : 7001234"', -1.2345, '7001234', None),
        'no_quotes': ('Sens Factor =-1.2345dB, SERNO: 7001234', -1.2345, '7001234', None),
        'starred': ('* Sens Factor =-1.2345dB, SERNO: 7001234', -1.2345, '7001234', None),
        'lower_case': ('"sens factor =-1.2345db, serno: 7001234"', -1.2345, '7001234', None),
        'positive': ('"Sens Factor =+0.5dB, SERNO: 7001234"', 0.5, '7001234', None),
        'again': ('"Sens Factor =-.378dB, AGain =18dB, SERNO: 7001234"', -0.378, '7001234', None),
        'dashed_serial': ('"Sens Factor =1dB, SERNO: 700-1234"', 1.0, '700-1234', None),
        'ninety': ('"Sens Factor =-1.35dB, SERNO: 7001234, 90deg"', -1.35, '7001234', '90deg'),
        'ninety_space': ('"Sens Factor =-1.35dB, SERNO: 7001234, 90 deg"', -1.35, '7001234', '90deg'),
        'ninety_sign': ('"Sens Factor =-1.35dB, 90\u00b0"', -1.35, None, '90deg'),
        'zero': ('"Sens Factor =-1.35dB, 0deg"', -1.35, None, '0deg'),
        'zero_degrees': ('"Sens Factor =-1.35dB, 0 degrees"', -1.35, None, '0deg'),
        'no_unit': ('"Sens Factor =-1.35"', -1.35, None, None),
        'colon': ('"Sensitivity Factor: -1.35 dB"', -1.35, None, None)})
    def test_umik_header(self, header, sens, serial, orientation):
        cal = mc.parse_calibration(text(header=header))
        self.assertEqual((cal['sens_factor_db'], cal['serial'], cal['orientation']), (sens, serial, orientation))
        self.assertEqual(cal['vendor'], 'minidsp')
        self.assertEqual(len(cal['points']), 31)

    def test_again(self):
        self.assertEqual(mc.parse_calibration(text(header='"Sens Factor =-1dB, AGain =18dB"'))['again_db'], 18.0)

    @table({'umik1': ('* UMIK-1', 'minidsp', 'UMIK-1'), 'umik2': ('* miniDSP umik 2', 'minidsp', 'UMIK-2'),
            'emm6': ('* Dayton EMM-6', 'dayton', 'EMM-6'), 'imm6': ('* iMM-6', 'dayton', 'iMM-6'),
            'ecm8000': ('* Behringer ECM8000', 'behringer', 'ECM8000'), 'rew': ('* Saved by REW V5.31', 'rew', None),
            'other': ('* some microphone', None, None), 'sens_only': ('"Sens Factor =1dB"', 'minidsp', None)})
    def test_vendor(self, header, vendor, model):
        cal = mc.parse_calibration(text(header=header))
        self.assertEqual((cal['vendor'], cal['model'], cal['format']), (vendor, model, vendor or 'generic'))

    def test_dayton_sensitivity_line(self):
        cal = mc.parse_calibration(text(header='*1000Hz\t-37.6'))
        self.assertEqual(cal['sensitivity_1khz_db'], -37.6)
        self.assertEqual(len(cal['points']), 31)

    @table({sign: sign for sign in ('*', '#', ';', '//', '"', '!')})
    def test_comment_sign(self, sign):
        cal = mc.parse_calibration(f'{sign} 5 5\n20 1.0\n{sign} 7 7\n30 2.0\n')
        self.assertEqual(cal['points'], [(20.0, 1.0, None), (30.0, 2.0, None)])
        self.assertEqual(cal['malformed_lines'], [])

    @table({'tab': ('20\t1.5\n', 'tab'), 'space': ('20 1.5\n', 'space'), 'spaces': ('  20    1.5  \n', 'space'),
            'comma': ('20,1.5\n', 'comma'), 'comma_space': ('20, 1.5\n', 'comma'), 'comma_wide': ('20 , 1.5\n', 'comma')})
    def test_delimiter(self, line, name):
        cal = mc.parse_calibration('\n' + line)
        self.assertEqual((cal['points'], cal['delimiter']), ([(20.0, 1.5, None)], name))

    def test_mixed_delimiters(self):
        self.assertEqual(mc.parse_calibration('20 1.5\n30,1.5\n')['delimiter'], 'mixed')

    @table({'tab': '20.0\t1.5\t-3.0\n', 'space': '20.0 1.5 -3\n', 'comma': '20.0,1.5,-3\n', 'comma_space': '20, 1.5, -3\n'})
    def test_phase(self, line):
        cal = mc.parse_calibration(line)
        self.assertEqual((cal['points'], cal['phase_rows']), ([(20.0, 1.5, -3.0)], 1))

    @table({'crlf': '\r\n', 'cr': '\r', 'lf': '\n', 'blank_lines': '\n\n \n'})
    def test_line_ends(self, end):
        self.assertEqual(len(mc.parse_calibration(text().replace('\n', end))['points']), 31)

    def test_bom_in_text(self):
        self.assertEqual(mc.parse_calibration('\ufeff' + text(header='"Sens Factor =1dB"'))['sens_factor_db'], 1.0)

    def test_exponent(self):
        self.assertEqual(mc.parse_calibration('2.0E+01 -1e-1\n')['points'], [(20.0, -0.1, None)])

    def test_plain_heading_before_rows(self):
        cal = mc.parse_calibration('Freq(Hz) SPL(dB)\n20 1.0\n')
        self.assertEqual((cal['malformed_lines'], cal['header_lines']), ([], 1))

    def test_heading_after_rows_is_damage(self):
        self.assertEqual(mc.parse_calibration('20 1.0\nFreq dB\n')['malformed_lines'], [2])

    @table({'one_column': '20', 'four_columns': '20 1 2 3', 'text': '20 abc', 'decimal_comma': '20,5 -1,2',
            'two_points': '20 1.2.3', 'hex': '20 0x10', 'too_big': '20 1e7', 'underscore': '2_0 1.0', 'arabic': '20 \u0661'})
    def test_malformed(self, line):
        cal = mc.parse_calibration(f'10 1.0\n{line}\n')
        self.assertEqual((cal['malformed_lines'], len(cal['points'])), ([2], 1))

    @table({'nan': '20 nan', 'inf': '20 inf', 'minus_inf': '20 -Infinity', 'freq': 'NaN 1.0', 'overflow': '20 1e999',
            'phase': '20 1.0 nan'})
    def test_non_finite(self, line):
        cal = mc.parse_calibration(f'10 1.0\n{line}\n')
        self.assertEqual((cal['non_finite_lines'], len(cal['points'])), ([2], 1))
        self.assertIn('CAL_NON_FINITE_FAIL', codes(validate(cal)))

    def test_ambiguous_decimal_comma(self):
        self.assertEqual(mc.parse_calibration('1000,0,5\n2000,0,6\n')['malformed_lines'], [1, 2])
        self.assertEqual(mc.parse_calibration('1000.0,0,5\n')['malformed_lines'], [])

    @table({'none': ('* nothing', None, None, False), 'both': ('* 0deg and 90deg', None, None, True),
            'not_a_part': ('* 190deg', None, None, False), 'not_ten': ('* 10deg', None, None, False)})
    def test_orientation_note(self, header, orientation, origin, ambiguous):
        cal = mc.parse_calibration(text(header=header))
        self.assertEqual((cal['orientation'], cal['orientation_source'], cal['orientation_ambiguous']),
                         (orientation, origin, ambiguous))

    def test_orientation_argument(self):
        self.assertEqual(mc.parse_calibration(text(header='* x'), orientation='90')['orientation'], '90deg')
        self.assertEqual(mc.parse_calibration(text(), orientation='90deg')['orientation'], '0deg')

    @table({'word': 'up', 'number': 90, 'bool': True, 'empty': '', 'list': []})
    def test_bad_orientation(self, value):
        self.refused(mc.parse_calibration, text(), orientation=value, code='unknown_orientation')

    @table({'none': None, 'number': 5, 'bytes': b'20 1\n', 'list': [[20, 1]], 'bool': True})
    def test_not_text(self, value):
        self.refused(mc.parse_calibration, value, code='not_text')

    def test_bad_source(self):
        self.refused(mc.parse_calibration, text(), source='url')

    def test_nul(self):
        self.refused(mc.parse_calibration, '20 1\0\n', code='invalid_file')

    def test_size_guard(self):
        self.refused(mc.parse_calibration, '*' * mc.MAX_CAL_BYTES + '\n', code='too_large')

    def test_row_guard(self):
        fine = ''.join(f'{i} 0\n' for i in range(1, mc.MAX_ROWS + 1))
        self.assertEqual(len(mc.parse_calibration(fine)['points']), mc.MAX_ROWS)
        self.refused(mc.parse_calibration, fine + '99999 0\n', code='too_large')

    def test_one_line_text_with_source(self):
        self.assertEqual(len(mc.parse_calibration('20 1', source='text')['points']), 1)


class Files(Case):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def file(self, data, name='mic.txt'):
        path = self.dir / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def test_path_object(self):
        self.assertEqual(len(mc.parse_calibration(self.file(text()))['points']), 31)

    def test_path_text(self):
        self.assertEqual(mc.parse_calibration(str(self.file(text())))['file_name'], 'mic.txt')

    def test_bom(self):
        cal = mc.parse_calibration(self.file(b'\xef\xbb\xbf' + text(header='"Sens Factor =2dB"').encode()))
        self.assertEqual(cal['sens_factor_db'], 2.0)

    def test_latin1_degree(self):
        self.assertEqual(mc.parse_calibration(self.file(text(header='* 90\u00b0').encode('latin-1')))['orientation'], '90deg')

    def test_orientation_from_file_name(self):
        cal = mc.parse_calibration(self.file(text(header='* x'), '7001234_90deg.txt'))
        self.assertEqual((cal['orientation'], cal['orientation_source']), ('90deg', 'file_name'))

    def test_header_wins_over_file_name(self):
        self.assertEqual(mc.parse_calibration(self.file(text(), 'x_90deg.txt'))['orientation'], '0deg')

    def test_missing(self):
        self.refused(mc.parse_calibration, self.dir / 'no.txt', code='io_error')

    def test_folder(self):
        self.refused(mc.parse_calibration, self.dir, code='invalid_file')

    def test_fifo_does_not_block(self):
        os.mkfifo(self.dir / 'pipe')
        self.refused(mc.parse_calibration, self.dir / 'pipe', code='invalid_file')

    def test_empty_name(self):
        self.refused(mc.parse_calibration, '', code='io_error')

    def test_nul_in_name(self):
        self.refused(mc.parse_calibration, 'a\0b', code='io_error')

    def test_binary(self):
        self.refused(mc.parse_calibration, self.file(b'20 1\n\0\0'), code='invalid_file')

    def test_too_large(self):
        self.refused(mc.parse_calibration, self.file(b'*' * (mc.MAX_CAL_BYTES + 1)), code='too_large')

    def test_empty_file_fails(self):
        self.assertIn('CAL_TOO_FEW_ROWS_FAIL', codes(validate(self.file(b''))))

    def test_nothing_is_written(self):
        path = self.file(text())
        before = path.read_bytes()
        run('validate-cal', '--input', str(path))
        self.assertEqual((os.listdir(self.dir), path.read_bytes()), (['mic.txt'], before))


@expand
class Validation(Case):
    def test_clean(self):
        report = validate(text(), '0deg')
        self.assertEqual((report['status'], report['exit_code'], report['findings'], report['applied']), ('PASS', 0, [], False))

    @table({'20.0': (20.0, None), '10': (10.0, None), '20.001': (20.001, 'WARN'), '25': (25.0, 'WARN'),
            '25.001': (25.001, 'FAIL'), '100': (100.0, 'FAIL')})
    def test_coverage_low(self, low, severity):
        found = codes(validate(text(rows(low=low))))
        self.assertEqual([code for code in found if 'LOW' in code], [f'CAL_COVERAGE_LOW_{severity}'] if severity else [])
        self.assertEqual('CAL_EXTRAPOLATED' in found, severity is not None)

    @table({'20000': (20000.0, None), '24000': (24000.0, None), '19999': (19999.0, 'WARN'), '18000': (18000.0, 'WARN'),
            '17999': (17999.0, 'FAIL'), '10000': (10000.0, 'FAIL')})
    def test_coverage_high(self, high, severity):
        found = codes(validate(text(rows(high=high))))
        self.assertEqual([code for code in found if 'HIGH' in code], [f'CAL_COVERAGE_HIGH_{severity}'] if severity else [])

    @table({'31': (31, None), '20': (20, None), '19': (19, 'WARN'), '10': (10, 'WARN'), '9': (9, 'FAIL'), '2': (2, 'FAIL')})
    def test_row_count(self, count, severity):
        found = [code for code in codes(validate(text(rows(count=count)))) if 'ROWS' in code]
        self.assertEqual(found, [f'CAL_TOO_FEW_ROWS_{severity}'] if severity else [])

    @table({'same': 0.0, 'down': -5.0, 'tiny': -1e-6})
    def test_not_monotonic(self, change):
        points = rows()
        points[9] = (points[8][0] + change, 0.0)
        report = validate(text(points))
        self.assertIn('CAL_NOT_MONOTONIC_FAIL', codes(report))
        self.assertEqual(report['exit_code'], 1)

    @table({'zero': 0.0, 'negative': -20.0})
    def test_frequency_not_positive(self, freq):
        self.assertIn('CAL_NOT_MONOTONIC_FAIL', codes(validate(text([(freq, 0.0), *rows()]))))

    @table({'15': (15.0, None), 'minus_15': (-15.0, None), '15.01': (15.01, 'WARN'), 'minus_15.01': (-15.01, 'WARN'),
            '25': (25.0, 'WARN'), '25.01': (25.01, 'FAIL'), 'minus_30': (-30.0, 'FAIL')})
    def test_correction_size(self, value, severity):
        found = codes(validate(text(rows(value=lambda freq: value))))
        self.assertEqual(found, [f'CAL_CORRECTION_SIZE_{severity}'] if severity else [])

    @table({'3': (3.0, None), '3.01': (3.01, 'WARN'), '6': (6.0, 'WARN'), '6.01': (6.01, 'FAIL'), 'minus_4': (-4.0, 'WARN')})
    def test_correction_step(self, value, severity):
        points = rows()
        points[12] = (points[12][0], value)
        self.assertEqual(codes(validate(text(points))), [f'CAL_CORRECTION_STEP_{severity}'] if severity else [])

    @table({'15': ('-15', None), '15.1': ('15.1', 'WARN'), '30': ('-30', 'WARN'), '30.1': ('30.1', 'FAIL')})
    def test_sens_factor(self, value, severity):
        found = codes(validate(text(header=f'"Sens Factor ={value}dB, 0deg"')))
        self.assertEqual(found, [f'CAL_SENS_FACTOR_{severity}'] if severity else [])

    @table({'missing': '"Sens Factor ="', 'word': '"Sens Factor =abc dB"', 'nan': '"Sens Factor =nan dB"',
            'comma': '"Sens Factor =-1,35dB"', 'overflow': '"Sens Factor =1e999dB"', 'unit': '"Sens Factor =5mV"'})
    def test_sens_factor_invalid(self, header):
        report = validate(text(header=header))
        self.assertIn('CAL_SENS_FACTOR_INVALID_FAIL', codes(report))
        self.assertIsNone(report['calibration']['sens_factor_db'])

    def test_no_rows(self):
        report = validate('* nothing\n')
        self.assertEqual((report['status'], codes(report)), ('FAIL', ['CAL_TOO_FEW_ROWS_FAIL']))

    def test_malformed_names_lines(self):
        report = validate(text() + 'x y\n' * 7)
        message = report['findings'][0]['message']
        self.assertTrue(message.endswith('33, 34, 35, 36, 37, ...'), message)

    def test_summary(self):
        cal = validate(text(rows(value=treble(-2.0))))['calibration']
        self.assertEqual((cal['row_count'], cal['freq_min_hz'], cal['freq_max_hz']), (31, 20.0, 20000.0))
        self.assertAlmostEqual(cal['max_abs_correction_db'], 2.0)

    def test_report_is_strict_json(self):
        json.dumps(validate(text() + '30 nan\n'), allow_nan=False)

    @table({'empty': {}, 'points': {'points': []}, 'none': None, 'number': 5})
    def test_not_a_calibration(self, value):
        self.refused(validate, value)


@expand
class Damage(Case):
    """What a broken download, an editor or a hostile file does to a calibration."""
    @table({'malformed': 'x y', 'non_finite': '30000 1e400', 'order': '30 0.0', 'negative': '-20 0.0', 'arabic': '\u0662\u0660 1'})
    def test_few_rows_of_a_damaged_file_fail(self, line):
        self.assertIn('CAL_TOO_FEW_ROWS_FAIL', codes(validate(text(rows(count=12)) + line + '\n')))

    @table({'high': {'high': 17000.0}, 'low': {'low': 26.0}})
    def test_few_rows_of_a_truncated_file_fail(self, span):
        self.assertIn('CAL_TOO_FEW_ROWS_FAIL', codes(validate(text(rows(count=15, **span)))))

    def test_few_rows_of_a_whole_file_warn(self):
        report = validate(text(rows(count=12)))
        self.assertEqual((report['status'], codes(report)), ('WARN', ['CAL_TOO_FEW_ROWS_WARN']))

    def test_enough_rows_of_a_damaged_file_are_not_few(self):
        self.assertEqual(codes(validate(text() + 'x y\n')), ['CAL_ROW_MALFORMED_FAIL'])

    @table({'1': (1.0, None), '1.01': (1.01, 'WARN'), '3': (3.0, 'WARN'), '3.01': (3.01, 'FAIL'), '7': (7.0, 'FAIL')})
    def test_hole(self, octaves, severity):
        points = [row for row in rows(count=91) if not 100 < row[0] < 100 * 2 ** octaves]
        points = [row for row in points if row[0] != 100] + [(100.0, 0.0), (100 * 2 ** octaves, 0.0)]
        report = validate(text(sorted(set(points))))
        self.assertEqual(codes(report), [f'CAL_COVERAGE_GAP_{severity}'] if severity else [])

    def test_hole_gives_no_compensation(self):
        points = [(20.0 + i, 0.0) for i in range(30)] + [(20000.0, 0.0)]
        report = mc.compensate_sweep(mc.parse_calibration(text(points)), [1000.0], [70.0])
        self.assertEqual((report['status'], report['points']), ('FAIL', []))

    def test_phase_missing_on_some_rows(self):
        points = [(freq, 0.0, 1.0) for freq, _ in rows()]
        self.assertEqual(codes(validate(text(points))), [])
        points[-1] = points[-1][:2]
        self.assertEqual(codes(validate(text(points))), ['CAL_PHASE_INCOMPLETE_WARN'])

    @table({'letters': '20.0xx 1.0', 'sign': '-20abc 1.0', 'dot': '.5abc 1.0'})
    def test_damaged_first_row_is_no_heading(self, line):
        cal = mc.parse_calibration(f'{line}\n30 1.0\n')
        self.assertEqual((cal['malformed_lines'], cal['header_lines']), ([1], 0))

    @table({'denormal': '1e-320 0', 'below': '9e-7 0'})
    def test_tiny_frequency(self, line):
        cal = mc.parse_calibration(f'{line}\n20 0\n')
        self.assertEqual((cal['malformed_lines'], len(cal['points'])), ([1], 1))

    def test_smallest_frequency_interpolates(self):
        cal = mc.parse_calibration(f'{mc.MIN_FREQ_HZ!r} 0\n1e6 12\n')
        self.assertAlmostEqual(mc.interpolate_correction(cal, [1.0])[0], 6.0)

    @table({'empty': '', 'comments': '* a\n# b\n', 'blank': '\n \r\n\t\n', 'web_page': '<!DOCTYPE html>\n<html><body>Sign in</body>\n'})
    def test_no_rows(self, content):
        self.assertEqual(codes(validate(mc.parse_calibration(content, source='text'))), ['CAL_TOO_FEW_ROWS_FAIL'])

    @table({'digits': ('', '1' * 300000 + 'x 1'), 'serial': ('* serial' + ' ' * 300000 + '?', ''),
            'again': ('* AGain' + ' ' * 300000 + '?', ''), 'at_1khz': ('* 1000 Hz ' + '1' * 300000 + 'x', ''),
            'sens': ('* sens' + ' ' * 300000 + '?', ''), 'sens_number': ('* Sens Factor =' + '1' * 300000 + 'x', ''),
            'spaces': ('', '1' + ' ' * 300000 + 'x')})
    def test_long_line_is_quick(self, header, tail):
        # Quadratic matching needs minutes here; a separate process, so that a regression fails instead of hanging.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'mic.txt')
            path.write_text(text(header=header or '* x') + tail + '\n', encoding='utf-8')
            done = subprocess.run(command('validate-cal', '--input', str(path)), cwd=ROOT, env=ENV, capture_output=True,
                                  text=True, timeout=20)
        self.assertIn(done.returncode, (0, 1))
        self.assertEqual(done.stderr, '')


@expand
class Orientation(Case):
    @table({'rise': (3.0, '0deg'), 'fall': (-3.0, '90deg'), 'flat': (0.0, None), 'little': (1.4, None),
            'little_fall': (-1.4, None), 'above': (1.6, '0deg'), 'below': (-1.6, '90deg')})
    def test_signature(self, db, orientation):
        points = rows(low=20, high=20000, count=200, value=treble(db))
        found = mc.orientation_signature(mc.parse_calibration(text(points)))
        self.assertEqual(found['orientation'], orientation)
        self.assertAlmostEqual(found['rise_db'], db, delta=0.02)

    @table({'ends_early': (20.0, 15000.0), 'starts_late': (9000.0, 20000.0)})
    def test_signature_needs_treble(self, low, high):
        found = mc.orientation_signature(mc.parse_calibration(text(rows(low=low, high=high))))
        self.assertEqual(found, {'rise_db': None, 'orientation': None})

    # treble, what the file says, how it is used, mismatch
    @table({
        'agree_0': (3.0, '0deg', '0deg', False), 'agree_90': (-3.0, '90deg', '90deg', False),
        'declared_90_used_0': (-3.0, '90deg', '0deg', True), 'declared_0_used_90': (3.0, '0deg', '90deg', True),
        'flat_declared_differs': (0.0, '0deg', '90deg', True), 'flat_agrees': (0.0, '90deg', '90deg', False),
        'undeclared_rise_used_90': (2.0, None, '90deg', True), 'undeclared_fall_used_0': (-2.0, None, '0deg', True),
        'undeclared_rise_used_0': (2.0, None, '0deg', False), 'undeclared_fall_used_90': (-2.0, None, '90deg', False),
        'undeclared_flat': (0.0, None, '90deg', False), 'undeclared_unused': (3.0, None, None, False),
        'weak_against_declared': (2.0, '90deg', '90deg', False), 'strong_against_declared': (3.0, '90deg', '90deg', True),
        'strong_fall_against_declared': (-3.0, '0deg', None, True), 'declared_only': (3.0, '0deg', None, False)})
    def test_mismatch(self, db, declared, used, mismatch):
        report = validate(text(rows(count=61, value=treble(db)), header=f"* {declared or 'x'}"), used)
        self.assertEqual('ORIENTATION_MISMATCH_WARN' in codes(report), mismatch)
        self.assertEqual(report['status'], 'WARN' if mismatch else 'PASS')
        self.assertEqual('ORIENTATION_NOT_STATED' in codes(report), declared is None and not mismatch)

    def test_ambiguous(self):
        self.assertIn('ORIENTATION_AMBIGUOUS', codes(validate(text(header='* 0deg, 90deg'))))

    def test_bad_expected(self):
        self.refused(validate, text(), 'sideways', code='unknown_orientation')


@expand
class Interpolation(Case):
    CAL = {'points': [(100.0, 0.0, None), (1000.0, 10.0, None), (10000.0, -10.0, None)]}

    @table({'first': (100.0, 0.0), 'middle': (1000.0, 10.0), 'last': (10000.0, -10.0),
            'log_midpoint': (math.sqrt(100 * 1000), 5.0), 'log_midpoint_down': (math.sqrt(1000 * 10000), 0.0),
            'tenth': (100 * 10 ** 0.1, 1.0), 'quarter': (1000 * 10 ** 0.25, 5.0), 'octave': (200.0, 10 * math.log10(2)),
            'below': (20.0, 0.0), 'far_below': (0.001, 0.0), 'above': (20000.0, -10.0), 'far_above': (999999.0, -10.0),
            'just_below': (99.999, 0.0), 'just_above': (10000.001, -10.0)})
    def test_value(self, freq, value):
        self.assertAlmostEqual(mc.interpolate_correction(self.CAL, [freq])[0], value, places=9)

    def test_not_linear_in_hz(self):
        self.assertGreater(mc.interpolate_correction(self.CAL, [550.0])[0], 7.0)

    def test_nodes_are_exact(self):
        points = rows(count=97, value=lambda freq: math.sin(freq))
        cal = mc.parse_calibration(text(points))
        self.assertEqual(mc.interpolate_correction(cal, [point[0] for point in points]), [point[1] for point in points])

    def test_log_line_is_exact_everywhere(self):
        cal = mc.parse_calibration(text(rows(count=7, value=lambda freq: 2 * math.log10(freq))))
        freqs = [20 * 1.07 ** i for i in range(100)]
        for freq, value in zip(freqs, mc.interpolate_correction(cal, freqs)):
            self.assertAlmostEqual(value, 2 * math.log10(freq), places=9)

    def test_never_beyond_the_values(self):
        values = mc.interpolate_correction(self.CAL, [10 ** (i / 20) for i in range(-20, 110)])
        self.assertTrue(all(-10 <= value <= 10 for value in values))

    def test_flags(self):
        self.assertEqual(mc.extrapolated_flags(self.CAL, [99.0, 100.0, 5000.0, 10000.0, 10001.0]),
                         [True, False, False, False, True])

    def test_one_point(self):
        self.assertEqual(mc.interpolate_correction({'points': [(1000.0, 2.0)]}, [1.0, 1000.0, 1e5]), [2.0] * 3)

    def test_unsorted_request(self):
        self.assertEqual(mc.interpolate_correction(self.CAL, [1000.0, 100.0]), [10.0, 0.0])

    @table(NOT_NUMBERS)
    def test_bad_frequency(self, value):
        self.refused(mc.interpolate_correction, self.CAL, [value])

    @table({'zero': 0.0, 'negative': -100.0})
    def test_frequency_not_positive(self, value):
        self.refused(mc.interpolate_correction, self.CAL, [value])

    @table({'none': None, 'empty': [], 'number': 5.0, 'text': '100', 'too_many': [1.0] * (mc.MAX_POINTS + 1)})
    def test_bad_frequency_list(self, value):
        self.refused(mc.interpolate_correction, self.CAL, value)

    @table({'no_points': {'points': []}, 'order': {'points': [(2.0, 0.0), (1.0, 0.0)]}, 'nan': {'points': [(1.0, NAN)]},
            'zero': {'points': [(0.0, 1.0)]}, 'short': {'points': [(1.0,)]}, 'none': None, 'missing': {}})
    def test_unusable_calibration(self, cal):
        self.refused(mc.interpolate_correction, cal, [100.0])


@expand
class Compensation(Case):
    def test_file_value_is_subtracted(self):
        cal = text(rows(value=lambda freq: 2.0))
        point = mc.compensate_sweep(cal, [1000.0], [70.0])['points'][0]
        self.assertEqual((point['corrected_db'], point['correction_db'], point['cut_eq_db']), (68.0, -2.0, 0.0))

    def test_flattens_the_microphone(self):
        response = treble(3.0)
        points = rows(value=response)
        report = mc.compensate_sweep(text(points), [p[0] for p in points], [80 + p[1] for p in points])
        for point in report['points']:
            self.assertAlmostEqual(point['corrected_db'], 80.0)

    @table({'rise': lambda f: 5 * f / 20000, 'fall': lambda f: -5 * f / 20000, 'zero': lambda f: 0.0, 'plus': lambda f: 9.0,
            'minus': lambda f: -9.0, 'wave': lambda f: 2 * math.sin(math.log(f)), 'treble_up': treble(4.0),
            'treble_down': treble(-4.0), 'bass': lambda f: -100 / f, 'offset': lambda f: 7 + math.cos(math.log(f)),
            'tiny': lambda f: 1e-12 * f, 'thirds': lambda f: math.log(f) / 3})
    def test_never_a_boost(self, value):
        freqs = [15 * 1.083 ** i for i in range(95)]
        report = mc.compensate_sweep(text(rows(count=61, value=value)), freqs, [0.0] * len(freqs))
        gains = [point['cut_eq_db'] for point in report['points']]
        self.assertEqual((max(gains), report['max_cut_eq_db'], len(gains)), (0.0, 0.0, 95))
        corrections = [point['correction_db'] for point in report['points']]
        self.assertEqual(report['makeup_db'], max(corrections))
        for gain, correction in zip(gains, corrections):
            self.assertAlmostEqual(gain, correction - max(corrections))

    @table({name: name for name in EXPECTED})
    def test_presets_never_boost(self, name):
        cal = mc.parse_calibration(mc.preset_spec(name)['calibration_text'])
        report = mc.compensate_sweep(cal, [20.0, 1000.0, 20000.0], [0.0] * 3)
        self.assertEqual(bool(report['points']), name != 'corrupt_cal_file_fail')
        self.assertTrue(all(point['cut_eq_db'] <= 0 for point in report['points']))

    def test_extrapolation_is_flagged(self):
        report = mc.compensate_sweep(text(), [10.0, 1000.0, 30000.0], [0.0] * 3)
        self.assertEqual([point['extrapolated'] for point in report['points']], [True, False, True])
        self.assertEqual((report['status'], codes(report)), ('WARN', ['COMPENSATION_EXTRAPOLATED_WARN']))

    def test_unusable_calibration_gives_nothing(self):
        report = mc.compensate_sweep(text(rows(high=5000)), [1000.0], [0.0])
        self.assertEqual((report['status'], report['points'], report['makeup_db'], report['max_cut_eq_db']), ('FAIL', [], None, None))
        self.assertIn('NOT_COMPENSATED', codes(report))

    def test_orientation_is_judged(self):
        self.assertIn('ORIENTATION_MISMATCH_WARN', codes(
            mc.compensate_sweep(text(), [1000.0], [0.0], expected_orientation='90deg')))

    @table(NOT_NUMBERS)
    def test_bad_level(self, value):
        self.refused(mc.compensate_sweep, text(), [1000.0], [value])

    def test_lengths_differ(self):
        self.refused(mc.compensate_sweep, text(), [1000.0], [0.0, 1.0], code='wrong_length')

    def test_frequencies_must_rise(self):
        self.refused(mc.compensate_sweep, text(), [1000.0, 1000.0], [0.0, 1.0])


@expand
class Spl(Case):
    # calibrator, tone, rms, SPL
    @table({'94': (94, -22.0, -30.0, 86.0), '114': (114, -2.0, -30.0, 86.0), 'float_94': (94.0, -40.0, -20.0, 114.0),
            '114_quiet': (114.0, -20.5, -74.5, 60.0), 'tone_itself': (94, -17.3, -17.3, 94.0)})
    def test_calibrator(self, level, tone, rms, spl):
        result = chain(rms_dbfs=rms, calibrator={'level_db_spl': level, 'measured_dbfs': tone})['spl']
        self.assertAlmostEqual(result['spl_db'], spl)
        self.assertEqual((result['basis'], result['offset_db']), ('calibrator', level - tone))

    # Sens Factor, nominal reading at 94 dB SPL, rms, SPL
    @table({'nominal': (0.0, None, -18.0, 94.0), 'negative': (-1.2345, None, -18.0, 95.2345),
            'positive': (2.0, None, -18.0, 92.0), 'quiet': (-1.0, None, -58.0, 55.0), 'own_nominal': (0.5, -30.0, -29.5, 94.0)})
    def test_sens_factor(self, sens, nominal, rms, spl):
        report = chain(rms_dbfs=rms, sens_factor_db=sens, dbfs_at_94db_spl=nominal)
        self.assertAlmostEqual(report['spl']['spl_db'], spl)
        self.assertIn('SPL_ESTIMATE_ONLY', codes(report))
        self.assertEqual(report['spl']['basis'], 'sens_factor_nominal_unverified')

    def test_same_as_the_measurement_tools(self):
        from garage_audio.ops_mcp import measure
        self.assertAlmostEqual(mc.spl_offset_from_sens_factor(-1.35), measure.spl_offset(
            {'dbfs_at_94db_spl': -18.0}, {'sensitivity_factor_db': -1.35}))

    def test_sens_factor_of_the_file(self):
        report = chain(rms_dbfs=-18.0, calibration_text=text(header='"Sens Factor =-2dB, 0deg"'))
        self.assertEqual(report['spl']['spl_db'], 96.0)

    def test_field_wins_over_file(self):
        report = chain(rms_dbfs=-18.0, sens_factor_db=1.0, calibration_text=text(header='"Sens Factor =-2dB, 0deg"'))
        self.assertEqual(report['spl']['spl_db'], 93.0)

    def test_other_model_needs_its_nominal(self):
        cal = text(header='"Sens Factor =-2dB, 0deg, UMIK-2"')
        self.assertIsNone(chain(rms_dbfs=-18.0, calibration_text=cal)['spl']['spl_db'])
        self.assertEqual(chain(rms_dbfs=-18.0, calibration_text=cal, dbfs_at_94db_spl=-20.0)['spl']['spl_db'], 98.0)

    def test_microphone_on_a_preamp_needs_its_nominal(self):
        xlr = {'type': 'xlr', 'phantom_48v': True}
        self.assertIsNone(chain(sens_factor_db=-1.0, rms_dbfs=-30.0, microphone=xlr)['spl']['basis'])
        self.assertEqual(chain(sens_factor_db=-1.0, rms_dbfs=-30.0, microphone=xlr, dbfs_at_94db_spl=-40.0)['spl']['spl_db'], 105.0)

    def test_calibrator_wins_and_disagreement(self):
        report = chain(rms_dbfs=-18.0, sens_factor_db=0.0, calibrator={'level_db_spl': 94, 'measured_dbfs': -22.0})
        self.assertEqual(report['spl']['spl_db'], 98.0)
        self.assertIn('SPL_REFERENCE_DISAGREE_WARN', codes(report))

    def test_disagreement_at_the_limit(self):
        report = chain(sens_factor_db=0.0, calibrator={'level_db_spl': 94, 'measured_dbfs': -21.0})
        self.assertNotIn('SPL_REFERENCE_DISAGREE_WARN', codes(report))

    def test_no_reference(self):
        report = chain(rms_dbfs=-18.0)
        self.assertIsNone(report['spl']['spl_db'])
        self.assertIn('SPL_NOT_CALIBRATED', codes(report))

    @table({'clipped': (-0.5, True), 'loud': (-0.6, False), 'quiet': (-70.0, False), 'lost': (-70.1, True)})
    def test_tone_level(self, tone, warned):
        report = chain(calibrator={'level_db_spl': 94, 'measured_dbfs': tone})
        self.assertEqual('CALIBRATOR_LEVEL_IMPLAUSIBLE_WARN' in codes(report), warned)

    @table({'104': 104, '0': 0, '93.99': 93.99, 'text': '94', 'true': True, 'none': None, 'nan': NAN})
    def test_calibrator_level(self, level):
        self.refused(chain, calibrator={'level_db_spl': level, 'measured_dbfs': -20.0})

    @table({'no_tone': {'level_db_spl': 94}, 'no_level': {'measured_dbfs': -20}, 'list': [94, -20], 'number': 94,
            'extra': {'level_db_spl': 94, 'measured_dbfs': -20, 'x': 1}})
    def test_calibrator_object(self, value):
        self.refused(chain, calibrator=value)


@expand
class Levels(Case):
    @table({'-12.0': (-12.0, True), '-12_int': (-12, True), '-60': (-60.0, True), '-11.9999999999': (-11.9999999999, False),
            'next_float': (math.nextafter(-12.0, 0), False), '-11.9': (-11.9, False), '-6': (-6.0, False), '0': (0.0, False),
            '3': (3.0, False)})
    def test_sweep_ceiling(self, level, safe):
        report = chain(sweep_level_dbfs=level)
        self.assertEqual(('UNSAFE_SWEEP_LEVEL' in codes(report), report['exit_code']), (not safe, int(not safe)))

    @table({'-20.0': (-20.0, True), '-20_int': (-20, True), '-40': (-40.0, True), '-19.9999999999': (-19.9999999999, False),
            'next_float': (math.nextafter(-20.0, 0), False), '-19': (-19.0, False), '-12': (-12.0, False), '0': (0, False)})
    def test_identify_ceiling(self, level, safe):
        report = chain(identify_level_dbfs=level)
        self.assertEqual(('UNSAFE_IDENTIFY_LEVEL' in codes(report), report['exit_code']), (not safe, int(not safe)))

    @table({'-0.5': (-0.5, True), '-0.51': (-0.51, False), 'next_float': (math.nextafter(-0.5, -1), False), '0': (0.0, True),
            '-0.1': (-0.1, True), '1': (1.0, True), '-14': (-14.0, False)})
    def test_clipping(self, peak, clipped):
        report = chain(peak_dbfs=peak)
        self.assertEqual(('MIC_PREAMP_CLIPPED_FAIL' in codes(report), report['exit_code']), (clipped, int(clipped)))

    @table({'above': (-10.0, -14.0, True), 'same': (-14.0, -14.0, False), 'below': (-30.0, -14.0, False)})
    def test_rms_above_peak(self, rms, peak, warned):
        self.assertEqual('LEVELS_INCONSISTENT_WARN' in codes(chain(rms_dbfs=rms, peak_dbfs=peak)), warned)

    def test_message_does_not_round_onto_the_limit(self):
        message = chain(sweep_level_dbfs=-11.99999999)['findings'][0]['message']
        self.assertIn('-11.99999999 dBFS', message)

    def test_constants(self):
        self.assertEqual((mc.SWEEP_CEILING_DBFS, mc.IDENTIFY_CEILING_DBFS, mc.EQ_MAX_GAIN_DB, mc.LIMITER_RANGE_DBFS,
                          mc.DELAY_RANGE_MS, mc.MAX_PLAY_MINUTES), (-12.0, -20.0, 0.0, (-12.0, -0.1), (0.0, 20.0), 240.0))


@expand
class Noise(Case):
    @table({'15': (15.0, 'SNR_LOW_WARN'), '14.99': (14.99, 'SNR_INSUFFICIENT_FAIL'), '0': (0.0, 'SNR_INSUFFICIENT_FAIL'),
            'negative': (-5.0, 'SNR_INSUFFICIENT_FAIL'), '24.99': (24.99, 'SNR_LOW_WARN'), '25': (25.0, None),
            '60': (60.0, None)})
    def test_broadband(self, snr, code):
        report = chain(rms_dbfs=-30.0, noise_rms_dbfs=-30.0 - snr)
        self.assertAlmostEqual(report['snr']['overall_db'], snr)
        self.assertEqual([item for item in codes(report) if item.startswith('SNR')], [code] if code else [])

    def test_rounding_noise_on_the_limit(self):
        self.assertNotIn('SNR_INSUFFICIENT_FAIL', codes(chain(rms_dbfs=-20.1, noise_rms_dbfs=-35.1)))

    @table({str(band): band for band in mc.OCTAVE_BANDS_HZ})
    def test_band_fails(self, band):
        report = chain(bands=bands(**{f'b{band}': 14.9}))
        self.assertIn('SNR_INSUFFICIENT_FAIL', codes(report))
        self.assertAlmostEqual(report['snr']['bands_db'][str(band)], 14.9)

    @table({str(band): band for band in mc.OCTAVE_BANDS_HZ})
    def test_band_at_the_limit(self, band):
        report = chain(bands=bands(**{f'b{band}': 15.0}))
        self.assertEqual(report['status'], 'WARN')
        self.assertNotIn('SNR_INSUFFICIENT_FAIL', codes(report))

    @table({'hvac': (20.0, 22.0, True), 'only_63': (20.0, 50.0, True), 'only_125': (50.0, 20.0, True),
            'clean': (50.0, 50.0, False), 'weaker_but_good': (31.0, 35.0, False), 'at_30': (30.0, 50.0, False),
            'below_30': (29.9, 50.0, True)})
    def test_rumble(self, low, high, warned):
        report = chain(bands=bands(b63=low, b125=high))
        self.assertEqual('NOISE_FLOOR_LOW_BAND_WARN' in codes(report), warned)

    @table({'10_below': (28.0, 18.0, True), '9.9_below': (28.0, 18.1, False)})
    def test_rumble_is_relative(self, mid, low, warned):
        report = chain(bands=bands(snr=mid, b63=low))
        self.assertEqual('NOISE_FLOOR_LOW_BAND_WARN' in codes(report), warned)
        thin = next(item['message'] for item in report['findings'] if item['code'] == 'SNR_LOW_WARN')
        self.assertEqual('63 Hz' in thin, not warned)       # named once: as rumble or as a thin band

    def test_overall_is_a_power_sum(self):
        self.assertAlmostEqual(chain(bands=bands(snr=33.0))['snr']['overall_db'], 33.0)
        two = {'500': {'signal_dbfs': -40, 'noise_dbfs': -80}, '1000': {'signal_dbfs': -40, 'noise_dbfs': -60}}
        self.assertAlmostEqual(chain(bands=two)['snr']['overall_db'],
                               10 * math.log10(2) - 10 * math.log10(10 ** -4 + 10 ** -2))

    def test_very_low_levels_do_not_underflow(self):
        quiet = {'500': {'signal_dbfs': -250, 'noise_dbfs': -300}}
        self.assertAlmostEqual(chain(bands=quiet)['snr']['overall_db'], 50.0)

    def test_missing_bands(self):
        levels = bands()
        del levels['63']
        self.assertIn('SNR_BANDS_MISSING_WARN', codes(chain(bands=levels)))

    @table({'empty': {}, 'list': [], 'unknown_band': {'100': {'signal_dbfs': 0, 'noise_dbfs': 0}}, 'no_noise':
            {'63': {'signal_dbfs': 0}}, 'number': {'63': 20}, 'extra': {'63': {'signal_dbfs': 0, 'noise_dbfs': 0, 'snr': 1}},
            'bool': {'63': {'signal_dbfs': True, 'noise_dbfs': 0}}, 'text': {'63': {'signal_dbfs': 0, 'noise_dbfs': '-60'}}})
    def test_bad_bands(self, value):
        self.refused(chain, bands=value)

    def test_noise_needs_signal(self):
        self.refused(chain, noise_rms_dbfs=-80.0, code='missing_field')


@expand
class Loopback(Case):
    @table({'same': ([500, 500, 500], None), 'one_sample': ([500, 501, 500], None), 'above_one': ([500, 501.1, 500], 'WARN'),
            'ten': ([500, 510, 500], 'WARN'), 'above_ten': ([500, 510.1, 500], 'FAIL'), 'far': ([500, 4000, 500], 'FAIL'),
            'two_sweeps': ([500, 503], 'WARN'), 'negative': ([-3, 0, -3], 'WARN')})
    def test_jitter(self, arrivals, severity):
        report = loop(arrivals)
        self.assertEqual([code for code in codes(report) if 'LOOPBACK' in code],
                         [f'LOOPBACK_JITTER_{severity}'] if severity else [])
        self.assertEqual(report['loopback']['spread_samples'], round(max(arrivals) - min(arrivals), 6))

    @table({'up': (1.0, 'WARN'), 'down': (-1.0, 'WARN'), 'fast': (3.0, 'FAIL'), 'fast_down': (-3.0, 'FAIL'),
            'slow': (0.1, None), 'at_ten': (2.0, 'WARN'), 'at_one': (0.2, None)})
    def test_drift(self, slope, severity):
        report = loop([500 + slope * index for index in range(6)])
        found = [code for code in codes(report) if 'DRIFT' in code or 'JITTER' in code]
        self.assertEqual(found, [f'CLOCK_DRIFT_{severity}'] if severity else [])
        self.assertAlmostEqual(report['loopback']['drift_samples_per_sweep'], slope)

    @table({'50_ppm': (24.0, 50.0), 'minus_50': (-24.0, -50.0), '1_ppm': (0.48, 1.0), 'none': (0.0, 0.0)})
    def test_ppm(self, slope, ppm):
        report = loop([500 + slope * index for index in range(6)], sweep_interval_s=10.0)
        self.assertAlmostEqual(report['loopback']['drift_ppm'], ppm)

    def test_no_ppm_without_interval(self):
        self.assertIsNone(loop([1, 2, 3, 4])['loopback']['drift_ppm'])

    def test_three_sweeps_are_no_trend(self):
        self.assertIn('LOOPBACK_JITTER_WARN', codes(loop([500, 502, 504])))

    def test_scatter_is_no_trend(self):
        self.assertFalse(loop([500, 505, 499, 506, 500, 505])['loopback']['clock_drift'])

    def test_drift_with_jitter(self):
        found = codes(loop([500, 512, 521, 533, 540, 552]))
        self.assertIn('CLOCK_DRIFT_FAIL', found)
        self.assertIn('LOOPBACK_JITTER_WARN', found)

    @table({'48000': 48000, '44100': 44100, '96000': 96000.0})
    def test_milliseconds(self, rate):
        report = chain(loopback={'sample_rate_hz': rate, 'arrivals_ms': [10.0, 10.1, 10.0]})
        self.assertAlmostEqual(report['loopback']['spread_samples'], rate / 10000)
        self.assertAlmostEqual(report['loopback']['spread_ms'], 0.1)

    @table({'one': {'sample_rate_hz': 48000, 'arrivals_samples': [1]}, 'none': {'sample_rate_hz': 48000},
            'no_rate': {'arrivals_samples': [1, 1]}, 'both': {'sample_rate_hz': 48000, 'arrivals_samples': [1, 1],
                                                              'arrivals_ms': [1, 1]},
            'rate_0': {'sample_rate_hz': 0, 'arrivals_samples': [1, 1]},
            'rate_true': {'sample_rate_hz': True, 'arrivals_samples': [1, 1]},
            'nan': {'sample_rate_hz': 48000, 'arrivals_samples': [1, NAN]},
            'bool': {'sample_rate_hz': 48000, 'arrivals_samples': [1, True]},
            'text': {'sample_rate_hz': 48000, 'arrivals_samples': [1, '1']},
            'interval_0': {'sample_rate_hz': 48000, 'arrivals_samples': [1, 1], 'sweep_interval_s': 0},
            'too_many': {'sample_rate_hz': 48000, 'arrivals_samples': [1] * 1001}, 'list': [1, 2],
            'unknown': {'sample_rate_hz': 48000, 'arrivals_samples': [1, 1], 'x': 1}})
    def test_bad(self, value):
        self.refused(chain, loopback=value)


@expand
class DspAndMicrophone(Case):
    @table({
        'eq_0': ('eq_gains_db', [0.0], None), 'eq_cut': ('eq_gains_db', [-3, -99.0], None), 'eq_none': ('eq_gains_db', [], None),
        'eq_tiny_boost': ('eq_gains_db', [-3.0, 1e-9], 'EQ_BOOST_FORBIDDEN'), 'eq_boost': ('eq_gains_db', [3], 'EQ_BOOST_FORBIDDEN'),
        'limiter_low': ('limiter_dbfs', -12.0, None), 'limiter_high': ('limiter_dbfs', -0.1, None),
        'limiter_mid': ('limiter_dbfs', -3, None), 'limiter_too_low': ('limiter_dbfs', -12.0001, 'LIMITER_OUT_OF_RANGE'),
        'limiter_too_high': ('limiter_dbfs', -0.0999, 'LIMITER_OUT_OF_RANGE'), 'limiter_0': ('limiter_dbfs', 0, 'LIMITER_OUT_OF_RANGE'),
        'delay_0': ('delays_ms', [0.0], None), 'delay_20': ('delays_ms', [0, 20.0], None), 'delay_none': ('delays_ms', [], None),
        'delay_too_long': ('delays_ms', [20.0001], 'DELAY_OUT_OF_RANGE'), 'delay_negative': ('delays_ms', [1, -0.0001], 'DELAY_OUT_OF_RANGE'),
        'play_240': ('play_minutes', 240, None), 'play_1': ('play_minutes', 1, None),
        'play_too_long': ('play_minutes', 240.001, 'PLAY_CAP_EXCEEDED'), 'play_0': ('play_minutes', 0, 'PLAY_CAP_EXCEEDED'),
        'play_negative': ('play_minutes', -1, 'PLAY_CAP_EXCEEDED')})
    def test_limit(self, field, value, code):
        report = chain(dsp={field: value})
        self.assertEqual([item for item in codes(report) if item != 'SPL_NOT_CALIBRATED'], [code] if code else [])
        self.assertEqual(report['exit_code'], int(code is not None))

    @table({f'{field}_{name}': (field, value) for field in ('limiter_dbfs', 'play_minutes') for name, value in NOT_NUMBERS.items()})
    def test_not_a_number(self, field, value):
        self.refused(chain, dsp={field: value})

    @table({f'{field}_{name}': (field, value) for field in ('eq_gains_db', 'delays_ms') for name, value in NOT_NUMBERS.items()})
    def test_not_a_number_in_list(self, field, value):
        self.refused(chain, dsp={field: [-1.0, value]})

    @table({'list': [], 'unknown': {'eq': [1]}, 'gain_no_list': {'eq_gains_db': 3.0}, 'long': {'delays_ms': [0] * 257}})
    def test_bad_dsp(self, value):
        self.refused(chain, dsp=value)

    @table({'xlr_on': ('xlr', True, None), 'xlr_off': ('xlr', False, 'PHANTOM_POWER_MISSING_FAIL'),
            'xlr_unknown': ('xlr', None, 'PHANTOM_POWER_MISSING_WARN'), 'usb_off': ('usb', False, None),
            'usb_on': ('usb', True, 'PHANTOM_POWER_UNNEEDED_WARN'), 'usb_unknown': ('usb', None, None)})
    def test_phantom_power(self, kind, phantom, code):
        found = [item for item in codes(chain(microphone={'type': kind, 'phantom_48v': phantom})) if 'PHANTOM' in item]
        self.assertEqual(found, [code] if code else [])

    @table({'type': {'type': 'dynamic'}, 'no_type': {'phantom_48v': True}, 'number': {'type': 'xlr', 'phantom_48v': 1},
            'text': {'type': 'xlr', 'phantom_48v': 'true'}, 'list_type': {'type': []}, 'list': []})
    def test_bad_microphone(self, value):
        self.refused(chain, microphone=value)


@expand
class Spec(Case):
    FIELDS = ('sweep_level_dbfs', 'identify_level_dbfs', 'rms_dbfs', 'peak_dbfs', 'noise_rms_dbfs', 'sens_factor_db',
              'dbfs_at_94db_spl')

    @table({f'{field}_{name}': (field, value) for field in FIELDS for name, value in NOT_NUMBERS.items()})
    def test_not_a_number(self, field, value):
        self.refused(chain, **{'rms_dbfs': -30.0, field: value})

    @table({'list': [], 'none': None, 'text': '{}', 'empty': {}, 'null_level': {'sweep_level_dbfs': None},
            'unknown': {'sweep_level_dbfs': -20, 'sweep_level': -3}, 'number_key': {'sweep_level_dbfs': -20, 5: 1},
            'name': {'sweep_level_dbfs': -20, 'name': 5}, 'name_control': {'sweep_level_dbfs': -20, 'name': 'a\nb'},
            'name_long': {'sweep_level_dbfs': -20, 'name': 'a' * 201},
            'orientation': {'sweep_level_dbfs': -20, 'expected_orientation': 'up'},
            'calibration': {'sweep_level_dbfs': -20, 'calibration_text': 5}, 'far': {'sweep_level_dbfs': 1e5}})
    def test_bad_spec(self, spec):
        self.refused(mc.verify_measurement_chain, spec)

    def test_not_judged(self):
        self.assertIn('clipping', chain()['not_judged'])
        self.assertEqual(mc.verify_measurement_chain(mc.preset_spec('ecm8000_umc1820_48v_loopback'))['not_judged'], [])

    def test_calibration_text_is_never_a_path(self):
        report = chain(calibration_text=str(ROOT / 'README.md'))
        self.assertIn('CAL_TOO_FEW_ROWS_FAIL', codes(report))
        self.assertEqual((report['calibration']['file_name'], report['calibration']['row_count']), (None, 0))

    def test_input_is_not_changed(self):
        spec = mc.preset_spec('umik1_0deg_garage_clean')
        before = copy.deepcopy(spec)
        mc.verify_measurement_chain(spec)
        self.assertEqual(spec, before)

    @table({'malformed': ('{"a": ', 'invalid_json'), 'empty': ('', 'invalid_json'), 'nan': ('{"a": NaN}', 'not_finite'),
            'infinity': ('{"a": -Infinity}', 'not_finite'), 'twice': ('{"a": 1, "a": 2}', 'invalid_json'),
            'array': ('[]', 'not_an_object'), 'digits': ('{"a": ' + '9' * 6000 + '}', 'invalid_json'),
            'deep': ('[' * 100000, 'too_deep'), 'deep_objects': ('{"a":' * 5000, 'too_deep'),
            'depth_17': ('{"a":' + '[' * 16 + ']' * 16 + '}', 'too_deep'), 'trailing': ('{} x', 'invalid_json')})
    def test_bad_json(self, source, code):
        self.refused(mc.load_spec, source, code=code)

    def test_json_depth_limit_is_allowed(self):
        self.assertEqual(list(mc.load_spec('{"a":' + '[' * 15 + ']' * 15 + '}')), ['a'])

    def test_brackets_in_text_are_no_depth(self):
        self.assertEqual(mc.load_spec(json.dumps({'a': '"[{\\' * 100})), {'a': '"[{\\' * 100})

    def test_json_size(self):
        self.refused(mc.load_spec, ' ' * (mc.MAX_JSON_BYTES + 1), code='too_large')


@expand
class Presets(Case):
    def test_names(self):
        self.assertEqual(set(mc.PRESETS), set(EXPECTED))

    @table({name: (name, *expected) for name, expected in EXPECTED.items()})
    def test_verdict(self, name, status, code):
        report = mc.verify_measurement_chain(mc.preset_spec(name))
        self.assertEqual((report['status'], mc.list_presets()[name]['expected_status']), (status, status))
        problems = [item['code'] for item in report['findings'] if item['severity'] != 'INFO']
        self.assertEqual(code in problems if code else not problems, True)
        if name == 'corrupt_cal_file_fail':
            self.assertEqual({item['severity'] for item in report['findings']} - {'INFO'}, {'FAIL'})
        else:
            self.assertEqual(problems, [code] if code else [])

    def test_only_the_unsafe_one_is_above_the_ceiling(self):
        above = [name for name in mc.PRESETS if mc.preset_spec(name)['sweep_level_dbfs'] > -12.0]
        self.assertEqual(above, ['unsafe_sweep_level_fail'])

    def test_copies(self):
        mc.preset_spec('clipped_preamp_fail')['dsp']['eq_gains_db'].append(9.0)
        self.assertNotIn(9.0, mc.preset_spec('clipped_preamp_fail')['dsp']['eq_gains_db'])

    @table({'unknown': 'x', 'none': None, 'list': [], 'empty': ''})
    def test_unknown(self, name):
        self.refused(mc.preset_spec, name, code='unknown_preset')


@expand
class Command(Case):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def file(self, content, name='input.txt'):
        path = self.dir / name
        path.write_text(content, encoding='utf-8')
        return str(path)

    @table({name: (name, status) for name, (status, _) in EXPECTED.items()})
    def test_check_chain_preset(self, name, status):
        code, out, err = run('check-chain', '--preset', name)
        self.assertEqual((code, err), (int(status == 'FAIL'), ''))
        self.assertTrue(out.startswith(f'check-chain {name}: {status}\n'), out[:80])

    @table({f'{action}_{name}': (action, name) for action in ('check-chain', 'validate-cal', 'compensate') for name in EXPECTED})
    def test_json_preset(self, action, name):
        code, out, err = run(action, '--preset', name, '--json')
        report = json.loads(out, parse_constant=self.fail)
        self.assertEqual((report['exit_code'], report['check'], report['preset'], err), (code, action, name, ''))
        self.assertIs(report['applied'], False)
        self.assertEqual(code, int(report['status'] == 'FAIL'))
        self.assertTrue(all(item['code'] and item['severity'] in ('INFO', 'WARN', 'FAIL') for item in report['findings']))

    @table({action: action for action in ('check-chain', 'validate-cal', 'compensate')})
    def test_all(self, action):
        code, out, err = run(action, '--all')
        self.assertEqual((code, err), (1, ''))
        self.assertIn('Overall: FAIL', out)
        code, out, _ = run(action, '--all', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['exit_code'], [item['preset'] for item in report['results']]), (1, 1, list(mc.PRESETS)))

    def test_presets(self):
        code, out, _ = run('presets')
        self.assertEqual(code, 0)
        self.assertTrue(all(name in out for name in EXPECTED))
        self.assertEqual(set(json.loads(run('presets', '--json')[1])['presets']), set(EXPECTED))

    def test_preset_round_trip(self):
        path = self.file(run('presets', '--preset', 'high_hvac_noise_floor_warn')[1])
        code, out, _ = run('check-chain', '--input', path, '--json')
        self.assertEqual((code, json.loads(out)['status']), (0, 'WARN'))

    def test_validate_file(self):
        code, out, err = run('validate-cal', '--input', self.file(text()), '--expected-orientation', '0deg')
        self.assertEqual((code, err), (0, ''))
        self.assertIn('validate-cal: PASS', out)

    def test_validate_warn_is_0(self):
        code, out, _ = run('validate-cal', '--input', self.file(text()), '--expected-orientation', '90')
        self.assertEqual(code, 0)
        self.assertIn('ORIENTATION_MISMATCH_WARN', out)

    def test_validate_fail_is_1(self):
        self.assertEqual(run('validate-cal', '--input', self.file(text(rows(high=9000))))[0], 1)

    def test_orientation_option(self):
        path = self.file(text(header='* x'))
        report = json.loads(run('validate-cal', '--input', path, '--orientation', '90deg', '--json')[1])
        self.assertEqual((report['calibration']['orientation'], report['calibration']['orientation_source']), ('90deg', 'argument'))

    def test_expected_orientation_replaces_that_of_the_spec(self):
        report = json.loads(run('check-chain', '--preset', 'umik1_0deg_garage_clean', '--expected-orientation', '90deg', '--json')[1])
        self.assertIn('ORIENTATION_MISMATCH_WARN', codes(report))

    @table({'2': 2, '31': None, '2000': 2000})
    def test_points(self, count):
        extra = [] if count is None else ['--points', str(count)]
        report = json.loads(run('compensate', '--preset', 'umik1_0deg_garage_clean', '--json', *extra)[1])
        self.assertEqual(len(report['points']), count or 31)
        self.assertEqual((report['points'][0]['freq_hz'], report['points'][-1]['freq_hz']), (20.0, 20000.0))
        self.assertLessEqual(max(point['cut_eq_db'] for point in report['points']), 0.0)

    def test_sweep_file(self):
        cal, sweep = self.file(text(rows(value=lambda freq: 1.5))), self.file('100 70.0\n1000 80.0\n', 'sweep.txt')
        report = json.loads(run('compensate', '--input', cal, '--sweep', sweep, '--json')[1])
        self.assertEqual([point['corrected_db'] for point in report['points']], [68.5, 78.5])

    @table({'damaged': '100 70\nx y z q\n', 'empty': '* none\n', 'nan': '100 nan\n', 'order': '100 1\n50 1\n'})
    def test_bad_sweep_file(self, content):
        code, out, err = run('compensate', '--input', self.file(text()), '--sweep', self.file(content, 'sweep.txt'))
        self.assertEqual((code, out, err.count('\n')), (2, '', 1))

    def test_utf8_bom_and_crlf_file(self):
        path = self.dir / 'mic.txt'
        path.write_bytes(b'\xef\xbb\xbf' + text().replace('\n', '\r\n').encode())
        self.assertEqual(run('validate-cal', '--input', str(path), '--expected-orientation', '0deg')[0], 0)

    @table({'dup_key': '{"sweep_level_dbfs": -20, "sweep_level_dbfs": -5}', 'null': '{"sweep_level_dbfs": null}',
            'nested_nan': '{"sweep_level_dbfs": -20, "dsp": {"delays_ms": [NaN]}}',
            'nested_true': '{"sweep_level_dbfs": -20, "dsp": {"eq_gains_db": [true]}}',
            'text_top': '"x"', 'null_top': 'null', 'utf16': '\0{'})
    def test_refused_json_file(self, content):
        code, out, err = run('check-chain', '--input', self.file(content))
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    @table({'none': (), 'unknown': ('fix',), 'input_and_preset': ('check-chain', '--input', 'x', '--preset', 'y'),
            'empty_input': ('check-chain', '--input', ''), 'no_source': ('check-chain',), 'two_sources': ('check-chain', '--all', '--preset', 'x'),
            'abbreviated': ('check-chain', '--al'), 'unknown_preset': ('check-chain', '--preset', 'x'),
            'unknown_preset_list': ('presets', '--preset', 'x'), 'unknown_option': ('check-chain', '--all', '--ceiling', '0'),
            'missing_file': ('check-chain', '--input', '/nonexistent/x.json'), 'folder': ('validate-cal', '--input', '/'),
            'points_1': ('compensate', '--all', '--points', '1'), 'points_2001': ('compensate', '--all', '--points', '2001'),
            'points_text': ('compensate', '--all', '--points', 'many'), 'points_float': ('compensate', '--all', '--points', '5.5'),
            'orientation': ('validate-cal', '--all', '--expected-orientation', '45deg'),
            'line_break': ('check-chain', '--all', 'a\nb'), 'no_value': ('check-chain', '--preset'),
            'both_sweep_points': ('compensate', '--all', '--points', '5', '--sweep', 'x')})
    def test_usage(self, *argv):
        code, out, err = run(*argv)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')

    @table({'malformed': '{"sweep_level_dbfs": ', 'nan': '{"sweep_level_dbfs": NaN}', 'overflow': '{"sweep_level_dbfs": -1e999}',
            'true': '{"sweep_level_dbfs": true}', 'text': '{"sweep_level_dbfs": "-20"}', 'deep': '[' * 50000, 'array': '[]',
            'unknown': '{"sweep_level_dbfs": -20, "x": 1}', 'big_int': '{"sweep_level_dbfs": -1' + '0' * 400 + '}'})
    def test_bad_json_file(self, content):
        path = self.file(content)
        code, out, err = run('check-chain', '--input', path)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        code, out, _ = run('check-chain', '--input', path, '--json')
        self.assertEqual((code, json.loads(out)['exit_code'], json.loads(out)['status']), (2, 2, 'ERROR'))

    @table({name: (name,) for name in ((), ('check-chain',), ('validate-cal',), ('compensate',), ('presets',))})
    def test_help(self, argv):
        code, out, err = run(*argv, '--help')
        self.assertEqual((code, err), (0, ''))
        self.assertIn('usage:', out)


class Docs(Case):
    """docs/mic-calibration-engine.md says what the engine does."""
    text = (ROOT / 'docs/mic-calibration-engine.md').read_text(encoding='utf-8')

    def test_outputs_are_verbatim(self):
        blocks = re.findall(r'```sh\npython3 -m garage_audio\.mic_calibration_engine ([^\n]*); echo "exit \$\?"\n```\n\n'
                            r'```text\n(.*?)```', self.text, re.S)
        self.assertGreaterEqual(len(blocks), 10)
        for arguments, shown in blocks:
            with self.subTest(arguments):
                code, out, _ = run(*arguments.split())
                self.assertEqual(f'{out}exit {code}\n', shown)

    def test_every_finding_code_is_explained(self):
        source = Path(mc.__file__).read_text(encoding='utf-8')
        found = set(re.findall(r"findings\.add\('\w+', '([A-Z_]+)'", source))
        stems = set(re.findall(r"'((?:CAL|LOOPBACK|CLOCK)_[A-Z_]+)'", source)) - found      # _judge_limits adds the suffix
        self.assertIn('CAL_SENS_FACTOR', stems)
        found |= {f'{stem}_{end}' for stem in stems for end in ('WARN', 'FAIL')}
        found |= {'PHANTOM_POWER_MISSING_WARN', 'PHANTOM_POWER_MISSING_FAIL'}
        self.assertGreater(len(found), 40)
        self.assertEqual([code for code in sorted(found) if f'`{code}`' not in self.text], [])

    def test_every_preset_field_and_option_is_named(self):
        for name in (*mc.PRESETS, *mc._CHAIN_KEYS, '--input', '--preset', '--all', '--json', '--expected-orientation',
                     '--orientation', '--sweep', '--points'):
            self.assertIn(name, self.text)


@expand
class Process(Case):
    @table({'pass': (('check-chain', '--preset', 'umik1_0deg_garage_clean'), 0),
            'warn': (('check-chain', '--preset', 'high_hvac_noise_floor_warn', '--json'), 0),
            'fail': (('check-chain', '--preset', 'unsafe_sweep_level_fail'), 1),
            'validate': (('validate-cal', '--preset', 'corrupt_cal_file_fail'), 1),
            'compensate': (('compensate', '--preset', 'umik1_90deg_room_sweep'), 0), 'presets': (('presets',), 0),
            'all': (('check-chain', '--all', '--json'), 1)})
    def test_module(self, argv, status):
        done = subprocess.run(command(*argv), cwd=ROOT, env=ENV, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (status, ''))
        self.assertTrue(done.stdout)

    def test_usage_error(self):
        done = subprocess.run(command('check-chain', '--preset', 'x'), cwd=ROOT, env=ENV, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')

    @table({'pass': (('check-chain', '--preset', 'umik1_0deg_garage_clean'), 0),
            'warn': (('check-chain', '--preset', 'swapped_orientation_warn', '--json'), 0),
            'fail': (('check-chain', '--preset', 'clipped_preamp_fail'), 1), 'all': (('check-chain', '--all', '--json'), 1),
            'large': (('compensate', '--preset', 'umik1_0deg_garage_clean', '--points', '2000', '--json'), 0),
            'validate': (('validate-cal', '--preset', 'corrupt_cal_file_fail'), 1), 'presets': (('presets',), 0),
            'help': (('--help',), 0)})
    def test_closed_pipe(self, argv, status):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run(command(*argv), cwd=ROOT, env=ENV, stdout=writer, stderr=subprocess.PIPE, timeout=60)
        finally:
            os.close(writer)
        self.assertEqual((done.returncode, done.stderr), (status, b''))

    def test_closed_pipe_with_an_error(self):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run(command('check-chain', '--preset', 'x', '--json'), cwd=ROOT, env=ENV, stdout=writer,
                                  stderr=subprocess.PIPE, text=True, timeout=60)
        finally:
            os.close(writer)
        self.assertEqual(done.returncode, 2)
        self.assertRegex(done.stderr, r'\Aerror: [^\n]+\n\Z')     # its own line, nothing about the pipe


if __name__ == '__main__':
    unittest.main()
