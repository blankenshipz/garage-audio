"""Calibration files, sweep quality, repeatability of a session and the mic-check command.

Standard library only. No device, sound or network.
"""
import contextlib
import io
import json
import math
from pathlib import Path
import re
import tempfile
import unittest

from garage_audio import cli
from garage_audio import measurement_qa as qa

NAN, INF = math.nan, math.inf
BAD_NUMBERS = (NAN, INF, -INF, True, False, '-6', [-6], {}, 10 ** 400)
SENS = '"Sens Factor =-1.234dB, SERNO: 0000000"'
POINTS = 31
# Written in pieces, so that this file does not match its own patterns.
HOST_SPECIFIC = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/d' r'ev/|/ho' r'me/|/Use' r'rs/|\.ts\.n' r'et|\.loc' r'al\b')


def rows_of(count=POINTS, low=20.0, high=20000.0, offset=0.5):
    """Logarithmically spaced (freq_hz, offset_db) with the exact end points."""
    inner = [(round(low * (high / low) ** (index / (count - 1)), 3), offset) for index in range(1, count - 1)]
    return [(low, offset), *inner, (high, offset)]


def with_offsets(*offsets):
    """The default rows, with these offsets from the tenth row on."""
    rows = rows_of(offset=0.0)
    for index, offset in enumerate(offsets, 10):
        rows[index] = (rows[index][0], offset)
    return rows


def text_of(rows=None, *headers, separator='\t'):
    rows = rows_of() if rows is None else rows
    return '\n'.join([*headers, *(separator.join(map(str, row)) for row in rows)]) + '\n'


def sweep(delta=0.0, **values):
    """A clean sweep whose levels are ``delta`` dB higher; a value of None removes the field."""
    given = {'playback_level_dbfs': -18.0, 'peak_input_dbfs': -12.0 + delta, 'noise_floor_dbfs': -70.0,
             'loopback_drift_ms': 0.1, 'timing_jitter_ms': 0.05, 'thd_pct': 0.5,
             'bands': {name: {'signal_db': -20.0 + delta, 'noise_db': -65.0} for name in qa.BANDS}, **values}
    return {key: value for key, value in given.items() if value is not None}


def statuses(report):
    return {check['name']: check['status'] for check in report['checks']}


class Case(unittest.TestCase):
    def refused(self, function, *args, code='invalid_argument', **options):
        with self.assertRaises(qa.MeasurementQAError) as caught:
            function(*args, **options)
        self.assertEqual(caught.exception.code, code)
        return str(caught.exception)

    def consistent(self, report):
        """What holds for every report, whatever its verdict."""
        self.assertEqual(report['schema_version'], 1)
        self.assertIs(report['applied'], False)
        self.assertEqual(report['ok'], report['verdict'] != 'fail')
        self.assertEqual(report['verdict'],
                         'fail' if report['violations'] else 'warn' if report['warnings'] else 'pass')
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        return report

    def calibration(self, source, **options):
        return self.consistent(qa.audit_calibration_file(source, **options))

    def sweep(self, *args, **values):
        return self.consistent(qa.audit_sweep_quality(sweep(*args, **values)))

    def session(self, sweeps, **options):
        return self.consistent(qa.audit_measurement_session(sweeps, **options))

    def only(self, report, name, status):
        """One check has this status, and it alone decides the verdict."""
        self.assertEqual(statuses(report)[name], status)
        self.assertEqual({key: value for key, value in statuses(report).items()
                          if key != name and value in ('warn', 'fail')}, {})
        self.assertEqual(report['verdict'], status)
        self.assertEqual(bool(report['recommendations']), status != 'pass')


class CalibrationFormat(Case):
    def test_umik_files(self):
        for orientation in qa.ORIENTATIONS:
            report = self.calibration(text_of(None, SENS, f'* Example microphone, {orientation}'),
                                      expected_orientation=orientation)
            self.assertEqual((report['verdict'], report['warnings'], report['recommendations']), ('pass', [], []))
            self.assertEqual(report['summary'], {
                'row_count': POINTS, 'freq_min_hz': 20.0, 'freq_max_hz': 20000.0, 'max_abs_offset_db': 0.5,
                'max_step_db': 0.0, 'sens_factor_db': -1.234, 'detected_orientation': orientation,
                'expected_orientation': orientation})
            self.assertEqual(set(statuses(report).values()), {'pass'})

    def test_three_columns(self):
        rows = [(*row, -12.5) for row in rows_of()]
        self.assertEqual(self.calibration(text_of(rows)), self.calibration(text_of()))

    def test_one_or_four_columns_are_malformed(self):
        for line in ('500', '500 1 2 3', '500 1 x'):
            with self.subTest(line):
                self.only(self.calibration(text_of() + line + '\n'), 'row_format', 'fail')

    def test_comments_headings_and_blank_lines(self):
        report = self.calibration(text_of(None, '* star', '# hash', '// slashes', '; semicolon', '',
                                          'Freq(Hz) SPL(dB) Phase(degrees)') + '\n* 1 2\n')
        self.assertEqual((report['verdict'], report['summary']['row_count']), ('pass', POINTS))

    def test_separators_and_line_ends(self):
        expected = self.calibration(text_of())
        for separator in (',', ', ', ' , ', '\t', ' ', '   ', ',\t'):
            with self.subTest(separator):
                self.assertEqual(self.calibration(text_of(separator=separator)), expected)
        self.assertEqual(self.calibration('\ufeff' + text_of().replace('\n', '\r\n')), expected)

    def test_decimal_commas_are_malformed(self):
        """1000 0,5 is not an offset of 0 dB and a phase of 5 degrees."""
        rows = [(round(freq), 0.5) for freq, _ in rows_of(23)]
        for separator in ('\t', ' ', ', '):
            for template in ('{}{}0,5', '{}{}0,5{}-12,5'):
                text = '\n'.join(template.format(freq, separator, separator) for freq, _ in rows)
                report = self.calibration(text)
                self.assertEqual((report['verdict'], statuses(report)['row_format']), ('fail', 'fail'), text[:40])
                self.assertEqual(report['summary']['row_count'], 0)
        for line in ('20500 0,5', '20500,5 0.5', '20,500 0.5', '20500 ,5', '20500, 0,5'):
            with self.subTest(line):
                self.only(self.calibration(text_of() + line + '\n'), 'row_format', 'fail')

    def test_three_columns_of_whole_numbers(self):
        """1000,0,5 has two meanings, unless another line has a decimal point."""
        rows = [(round(freq), 0, 5) for freq, _ in rows_of(23)]
        self.only(self.calibration(text_of(rows, separator=',')), 'row_format', 'fail')
        self.assertEqual(self.calibration(text_of([*rows, (20500.5, 0, 5)], separator=','))['verdict'], 'pass')
        self.assertEqual(self.calibration(text_of(rows, separator=', '))['verdict'], 'pass')

    def test_text_with_bad_numbers(self):
        for bad in ('nan', 'inf', '-Infinity', 'True', '1e999', '0x10', '1_0', '--1'):
            with self.subTest(bad):
                report = self.calibration(text_of() + f'20500 {bad}\n')
                self.only(report, 'row_format', 'fail')
                self.assertIn(f'line {POINTS + 1}', report['violations'][0])
                self.assertEqual(report['summary']['row_count'], POINTS)

    def test_non_finite_first_row_is_not_a_heading(self):
        for bad in ('nan 0', 'inf 0', '10 nan', '10 nan 0', '10 nan 0 0', '10 inf 0 0', '16 -inf 0 0', '10,nan,0,0',
                    '10 0 0 NaN 0', '10 1 2 abc', 'x nan 0 0', '10 nan 0 deg'):
            with self.subTest(bad):
                self.only(self.calibration(text_of(None, bad)), 'row_format', 'fail')
        report = self.calibration(text_of(None, '10 inf 0 0', '12.5 nan 0 0', '16 -inf 0 0'))
        self.assertIn('3 malformed or non-finite rows (line 1, 2, 3)', report['violations'][0])

    def test_headings_are_still_headings(self):
        for heading in ('Freq(Hz) SPL(dB) Phase(degrees)', 'Frequency Offset', 'UMIK-1 90 deg', '0 deg', '90 degrees on a stand',
                        SENS, 'Measured 2024 with 3 averages'):
            with self.subTest(heading):
                self.assertEqual(self.calibration(text_of(None, heading))['verdict'], 'pass')

    def test_many_malformed_rows_are_shortened(self):
        text = self.calibration(text_of() + 'x\n' * 9)['violations'][0]
        self.assertIn('9 malformed', text)
        self.assertIn(', ...', text)

    def test_parsed_rows(self):
        rows, expected = rows_of(), self.calibration(text_of())
        for given in (rows, tuple(rows), [list(row) for row in rows], [(*row, 3.0) for row in rows],
                      [{'freq_hz': freq, 'offset_db': offset} for freq, offset in rows],
                      [{'freq_hz': freq, 'offset_db': offset, 'phase_deg': None} for freq, offset in rows],
                      [{'freq_hz': freq, 'offset_db': offset, 'phase_deg': 3} for freq, offset in rows]):
            self.assertEqual(self.calibration(given), expected)

    def test_parsed_rows_with_bad_numbers_are_refused(self):
        for bad in BAD_NUMBERS:
            with self.subTest(repr(bad)[:20]):
                self.assertIn('rows[1].offset_db', self.refused(qa.audit_calibration_file, [(20, 0), (30, bad)]))
                self.assertIn('rows[0].freq_hz', self.refused(qa.audit_calibration_file, [(bad, 0)]))
                self.assertIn('rows[0].phase_deg', self.refused(qa.audit_calibration_file, [(20, 0, bad)]))
                self.refused(qa.audit_calibration_file, [{'freq_hz': 20, 'offset_db': bad}])

    def test_malformed_parsed_rows_are_refused(self):
        for bad in ((20,), (20, 0, 0, 0), {}, {'freq_hz': 20}, {'offset_db': 0}, '20 0', None, 20):
            with self.subTest(bad):
                self.assertIn('rows[0]', self.refused(qa.audit_calibration_file, [bad]))

    def test_other_input_is_refused(self):
        for bad in (None, 5, {}, b'20 0', True):
            self.refused(qa.audit_calibration_file, bad)

    def test_nothing_in_it(self):
        for empty in ('', '* only a comment\n', []):
            report = self.calibration(empty)
            self.only(report, 'row_count', 'fail')
            self.assertEqual(report['summary']['row_count'], 0)
            self.assertIsNone(report['summary']['freq_min_hz'])


class CalibrationOrientation(Case):
    def detected(self, header, expected=None):
        report = self.calibration(text_of(None, header), expected_orientation=expected)
        return report['summary']['detected_orientation'], statuses(report)['orientation']

    def test_spellings(self):
        for orientation, headers in (('0deg', ('* 0deg', '# 0 degrees', '* 0\u00b0', '* on-axis', '* mic_0deg.txt')),
                                     ('90deg', ('* 90deg', '# 90 degrees', '* 90\u00b0', '* vertical', '* 90_deg'))):
            for header in headers:
                with self.subTest(header):
                    self.assertEqual(self.detected(header, orientation), (orientation, 'pass'))

    def test_mismatch(self):
        for found, expected in (('0deg', '90deg'), ('90deg', '0deg')):
            report = self.calibration(text_of(None, f'* {found}'), expected_orientation=expected)
            self.only(report, 'orientation', 'fail')
            self.assertIn(f'Use the {expected} calibration file', report['recommendations'][0])

    def test_unknown_or_both(self):
        for header in ('* no hint', '* 0deg and 90deg', '* 180deg'):
            with self.subTest(header):
                self.assertEqual(self.detected(header, '90deg'), (None, 'warn'))
                self.assertEqual(self.detected(header), (None, 'skipped'))

    def test_without_expectation(self):
        self.assertEqual(self.detected('* 90deg'), ('90deg', 'skipped'))

    def test_expected_values(self):
        for value, orientation in (('0', '0deg'), ('90', '90deg'), (' 90DEG ', '90deg')):
            self.assertEqual(self.calibration('', expected_orientation=value)['summary']['expected_orientation'],
                             orientation)
        for bad in ('45deg', '', 90, 0, True, ['0deg']):
            with self.subTest(bad):
                self.assertIn('expected_orientation',
                              self.refused(qa.audit_calibration_file, text_of(), expected_orientation=bad))


class CalibrationLimits(Case):
    def test_row_count(self):
        for count, status in ((20, 'pass'), (19, 'warn'), (10, 'warn'), (9, 'fail'), (2, 'fail')):
            with self.subTest(count):
                self.only(self.calibration(rows_of(count)), 'row_count', status)

    def test_coverage(self):
        for low, status in ((5.0, 'pass'), (20.0, 'pass'), (20.1, 'warn'), (25.0, 'warn'), (25.1, 'fail')):
            with self.subTest(low):
                self.only(self.calibration(rows_of(low=low)), 'coverage_low', status)
        for high, status in ((24000.0, 'pass'), (20000.0, 'pass'), (19999.0, 'warn'), (18000.0, 'warn'),
                             (17999.0, 'fail')):
            with self.subTest(high):
                self.only(self.calibration(rows_of(high=high)), 'coverage_high', status)

    def test_frequencies_have_to_rise(self):
        swapped, duplicate = rows_of(), rows_of()
        swapped[4], swapped[5] = swapped[5], swapped[4]
        duplicate[5] = duplicate[4]
        for rows in (swapped, duplicate):
            for source in (rows, text_of(rows)):
                report = self.calibration(source)
                self.only(report, 'monotonic', 'fail')
                self.assertIn('follows', report['violations'][0])

    def test_frequencies_have_to_be_positive(self):
        for freq in (0.0, -10.0):
            for source in ([(freq, 0.5), *rows_of()], text_of([(freq, 0.5), *rows_of()])):
                report = self.calibration(source)
                self.only(report, 'monotonic', 'fail')
                self.assertIn('is not above 0', report['violations'][0])

    def test_offset_magnitude(self):
        for offset, status in ((15.0, 'pass'), (15.1, 'warn'), (25.0, 'warn'), (25.1, 'fail')):
            for sign in (1, -1):
                with self.subTest(offset * sign):
                    report = self.calibration(rows_of(offset=offset * sign))
                    self.only(report, 'offset_bounds', status)
                    self.assertEqual(report['summary']['max_abs_offset_db'], offset)

    def test_step_between_neighbours(self):
        for step, status in ((3.0, 'pass'), (3.1, 'warn'), (6.0, 'warn'), (6.1, 'fail')):
            for sign in (1, -1):
                with self.subTest(step * sign):
                    report = self.calibration(with_offsets(step * sign))
                    self.only(report, 'offset_steps', status)
                    self.assertEqual(report['summary']['max_step_db'], step)
        self.only(self.calibration(with_offsets(3, 6, 9, 12, 9, 6, 3)), 'offset_steps', 'pass')

    def test_sens_factor(self):
        for value, status in ((15, 'pass'), (15.1, 'warn'), (30, 'warn'), (30.1, 'fail')):
            for sign in (1, -1):
                with self.subTest(value * sign):
                    report = self.calibration(text_of(None, f'Sens Factor = {value * sign} dB'))
                    self.only(report, 'sens_factor', status)
                    self.assertEqual(report['summary']['sens_factor_db'], value * sign)

    def test_sens_factor_spellings(self):
        for header in (SENS, '* Sens Factor: -1.234', '# sensitivity factor -1.234 dB', 'SENS FACTOR=-1.234DB'):
            with self.subTest(header):
                self.assertEqual(self.calibration(text_of(None, header))['summary']['sens_factor_db'], -1.234)

    def test_unusable_sens_factor(self):
        for value in ('-1,234dB', 'nan', 'inf', 'unknown', '', '1e999 dB', '1.2.3 dB'):
            with self.subTest(value):
                report = self.calibration(text_of(None, f'Sens Factor ={value}'))
                self.only(report, 'sens_factor', 'fail')
                self.assertIsNone(report['summary']['sens_factor_db'])

    def test_missing_sens_factor_is_skipped(self):
        self.assertEqual(statuses(self.calibration(text_of()))['sens_factor'], 'skipped')


class SweepQuality(Case):
    def test_clean(self):
        report = self.sweep(label='seat 1')
        self.assertEqual((report['verdict'], report['safety_violation'], report['label']), ('pass', False, 'seat 1'))
        self.assertEqual(set(statuses(report).values()), {'pass'})
        self.assertEqual(report['recommendations'], [])
        self.assertEqual(report['metrics']['broadband_snr_db'], 58.0)
        self.assertEqual(report['band_snr_db'], dict.fromkeys(qa.BANDS, 45.0))
        self.assertEqual(report['metrics']['band_level_db'], dict.fromkeys(qa.BANDS, -20.0))

    def test_playback_ceiling(self):
        self.assertEqual(qa.MAX_PLAYBACK_LEVEL_DBFS, -12.0)
        for level in (-60, -12.0, -12):
            report = self.sweep(playback_level_dbfs=level)
            self.assertEqual((report['verdict'], report['safety_violation']), ('pass', False))
        for level in (-11.9999999, -11.9, 0, 6):
            with self.subTest(level):
                report = self.sweep(playback_level_dbfs=level)
                self.only(report, 'playback_level', 'fail')
                self.assertIs(report['safety_violation'], True)
                self.assertEqual(report['recommendations'], ['Keep sweep playback level at or below -12 dBFS'])

    def test_input_clipping(self):
        for peak, status in ((-3.1, 'pass'), (-3.0, 'warn'), (-0.6, 'warn'), (-0.5, 'fail'), (0, 'fail'), (2, 'fail')):
            with self.subTest(peak):
                report = self.sweep(peak_input_dbfs=peak)
                self.only(report, 'input_overload', status)
                self.assertIs(report['safety_violation'], False)
                if status != 'pass':
                    self.assertEqual(report['recommendations'], ['Lower mic preamp gain'])

    def test_input_too_low(self):
        for peak, status in ((-35, 'pass'), (-35.1, 'warn'), (-45, 'warn'), (-45.1, 'fail')):
            with self.subTest(peak):
                report = self.sweep(peak_input_dbfs=peak, noise_floor_dbfs=-90)
                self.only(report, 'input_level', status)
                if status != 'pass':
                    self.assertEqual(report['recommendations'], ['Raise mic preamp gain or move mic closer'])

    def test_band_snr(self):
        for band in qa.BANDS:
            for snr, status in ((25, 'pass'), (24.9, 'warn'), (15, 'warn'), (14.9, 'fail'), (-5, 'fail')):
                for entry in ({'snr_db': snr}, {'signal_db': 0, 'noise_db': -snr}):
                    with self.subTest(band=band, entry=entry):
                        report = self.sweep(bands={band: entry})
                        self.only(report, f'snr_{band}', status)
                        self.assertEqual(report['band_snr_db'], {band: snr})
                        if status != 'pass':
                            self.assertEqual(report['recommendations'], ['Reduce ambient noise / close garage door'])

    def test_the_worse_of_two_ratios_counts(self):
        for snr, worse in ((10, 10), (50, 40)):
            entry = {'signal_db': -20, 'noise_db': -60, 'snr_db': snr}
            self.assertEqual(self.sweep(bands={'mid': entry})['band_snr_db'], {'mid': worse})

    def test_broadband_snr(self):
        for noise, status in ((-37, 'pass'), (-36.9, 'warn'), (-27, 'warn'), (-26.9, 'fail'), (-5, 'fail')):
            with self.subTest(noise):
                report = self.sweep(noise_floor_dbfs=noise, bands=None)
                self.only(report, 'snr_broadband', status)
                self.assertEqual(report['band_snr_db'], {})

    def test_missing_measurements_are_skipped(self):
        report = self.consistent(qa.audit_sweep_quality({'playback_level_dbfs': -18, 'peak_input_dbfs': -12}))
        self.assertEqual(report['verdict'], 'pass')
        self.assertEqual({name for name, status in statuses(report).items() if status == 'skipped'},
                         {'snr', 'loopback_drift', 'timing_jitter', 'thd'})
        self.assertIsNone(report['metrics']['broadband_snr_db'])
        report = self.sweep(noise_floor_dbfs=None, bands={'mid': {'level_db': -20}})
        self.assertEqual((statuses(report)['snr'], report['metrics']['band_level_db']), ('skipped', {'mid': -20.0}))

    def test_timing(self):
        for key, name in (('loopback_drift_ms', 'loopback_drift'), ('timing_jitter_ms', 'timing_jitter')):
            for value, status in ((0, 'pass'), (.5, 'pass'), (.51, 'warn'), (2, 'warn'), (2.01, 'fail')):
                for sign in (1, -1):
                    with self.subTest(key=key, value=value * sign):
                        report = self.sweep(**{key: value * sign})
                        self.only(report, name, status)
                        self.assertEqual(report['metrics'][key], value * sign)

    def test_distortion(self):
        for thd, status in ((0, 'pass'), (2, 'pass'), (2.1, 'warn'), (5, 'warn'), (5.1, 'fail')):
            with self.subTest(thd):
                self.only(self.sweep(thd_pct=thd), 'thd', status)
        self.assertIn('thd_pct', self.refused(qa.audit_sweep_quality, sweep(thd_pct=-.1)))

    def test_bad_numbers_are_refused(self):
        for key in qa.SWEEP_OPTIONS:
            for bad in BAD_NUMBERS:
                with self.subTest(key=key, bad=repr(bad)[:20]):
                    self.assertIn(key, self.refused(qa.audit_sweep_quality, sweep(**{key: bad})))
        for key in ('signal_db', 'noise_db', 'snr_db', 'level_db'):
            for bad in BAD_NUMBERS:
                entry = {'signal_db': -20, 'noise_db': -60, key: bad}
                self.assertIn(f'bands.mid.{key}', self.refused(qa.audit_sweep_quality, sweep(bands={'mid': entry})))

    def test_required_values(self):
        for key in ('playback_level_dbfs', 'peak_input_dbfs'):
            self.assertIn(key, self.refused(qa.audit_sweep_quality, sweep(**{key: None})))
        for bad in (None, [], 'sweep', 5):
            self.refused(qa.audit_sweep_quality, bad)

    def test_malformed_bands_are_refused(self):
        for bad in ([], 'mid', {'presence': {'snr_db': 40}}, {'mid': 40}, {'mid': {}}, {'mid': {'signal_db': -20}},
                    {'mid': {'noise_db': -60}}):
            with self.subTest(bad):
                self.assertIn('bands', self.refused(qa.audit_sweep_quality, sweep(bands=bad)))

    def test_label(self):
        for given, label in (({'sweep_id': 7}, '7'), ({'sweep_id': 'a'}, 'a'), ({'label': 'b', 'sweep_id': 'a'}, 'b'),
                             ({}, None)):
            self.assertEqual(self.sweep(**given)['label'], label)
        for bad in ('x' * 65, 'two\nlines', 1.5, True, []):
            self.assertIn('label', self.refused(qa.audit_sweep_quality, sweep(label=bad)))

    def test_every_problem_is_reported_once(self):
        report = self.sweep(playback_level_dbfs=-6, peak_input_dbfs=0, noise_floor_dbfs=-10, thd_pct=9,
                            bands={name: {'snr_db': 5} for name in qa.BANDS})
        self.assertEqual(len(report['violations']), 8)
        self.assertEqual(len(report['recommendations']), 4)

    def test_input_is_not_changed(self):
        given = sweep()
        qa.audit_sweep_quality(given)
        self.assertEqual(given, sweep())


class UnknownFields(Case):
    def test_misspelled_measurements(self):
        report = self.sweep(noise_floor_dbfs=None, thd_pct=None, bands=None, thd=40, thd_percent=40, noise_floor_db=-11)
        self.only(report, 'unknown_fields', 'warn')
        self.assertEqual(report['warnings'], ["3 unknown fields were not used: 'noise_floor_db', 'thd', 'thd_percent'"])
        self.assertIn('noise_floor_dbfs', report['recommendations'][0])
        self.assertEqual((statuses(report)['snr'], statuses(report)['thd']), ('skipped', 'skipped'))

    def test_also_without_a_value_and_in_a_band(self):
        self.only(self.consistent(qa.audit_sweep_quality({**sweep(), 'thd': None})), 'unknown_fields', 'warn')
        report = self.sweep(bands={'mid': {'snr_db': 40, 'snr': 3}})
        self.assertEqual(report['warnings'], ["1 unknown fields were not used: 'bands.mid.snr'"])

    def test_the_known_ones(self):
        self.assertNotIn('unknown_fields', statuses(self.sweep(label='a', sweep_id='b')))

    def test_names_are_printable_short_and_few(self):
        report = self.consistent(qa.audit_sweep_quality(
            {**sweep(), **{f'{index:03}\n\x1b' + 'x' * 5000: 1 for index in range(100)}, 5: 1}))
        text, = report['warnings']
        self.assertTrue(text.startswith('101 unknown fields') and text.endswith(', ...') and text.isprintable())
        self.assertLess(len(text), 2000)


class Session(Case):
    def test_number_of_sweeps(self):
        for count in (2, 16):
            report = self.session([sweep()] * count)
            self.assertEqual((report['sweep_count'], len(report['sweep_reports'])), (count, count))
            self.assertIs(report['ready_for_peq'], True)
        for count in (0, 1, 17):
            self.assertIn('2 to 16', self.refused(qa.audit_measurement_session, [sweep()] * count))
        for bad in (None, {}, 'sweeps', 5):
            self.refused(qa.audit_measurement_session, bad)

    def test_repeatable(self):
        report = self.session((sweep(), sweep(.2), sweep(-.2)))
        self.assertEqual((report['verdict'], report['ready_for_peq'], report['safety_violation']),
                         ('pass', True, False))
        self.assertEqual((report['outlier_sweeps'], report['calibration_verdict']), ([], None))
        self.assertEqual(report['repeatability'], {
            name: {'std_dev_db': .2, 'median_db': -20.0, 'sweep_count': 3, 'status': 'pass'} for name in qa.BANDS})

    def test_standard_deviation(self):
        for delta, status in ((.75, 'pass'), (.8, 'warn'), (1.5, 'warn'), (1.6, 'fail')):  # they are 2 d apart
            with self.subTest(delta):  # the sample standard deviation of -d, 0 and d is d
                report = self.session([sweep(-delta), sweep(), sweep(delta)])
                self.assertEqual({(entry['std_dev_db'], entry['status']) for entry in report['repeatability'].values()},
                                 {(delta, status)})
                self.assertEqual((report['verdict'], report['ready_for_peq']), (status, status != 'fail'))

    def test_more_sweeps_do_not_hide_how_far_they_are_apart(self):
        for levels, status in (((-20, -15), 'fail'), ((-20, -20, -15, -15), 'fail'), ((-20,) * 8 + (-14.2,) * 8, 'fail'),
                               ((-20, -20, -17, -17), 'warn'), ((-20, -20, -18.5, -18.5), 'pass')):
            with self.subTest(levels):
                report = self.session([sweep(peak_input_dbfs=level, bands=None) for level in levels])
                self.assertEqual((report['repeatability']['broadband']['status'], report['verdict']), (status, status))
                self.assertIs(report['ready_for_peq'], status != 'fail')
        report = self.session([sweep(peak_input_dbfs=level, bands=None) for level in (-20, -20, -15, -15)])
        self.assertIn('Sweeps are up to 5 dB apart, with a standard deviation of 2.88675 dB (broadband)',
                      report['violations'])

    def test_without_any_noise_figure_it_is_not_ready(self):
        bare = {'playback_level_dbfs': -12, 'peak_input_dbfs': -10}
        level_only = {**bare, 'bands': {'mid': {'level_db': -20}}}
        for sweeps in ([bare] * 2, [bare] * 16, [level_only] * 2):
            report = self.session(sweeps)
            self.assertEqual((report['ok'], report['verdict'], report['ready_for_peq']), (True, 'warn', False))
            self.assertEqual(report['warnings'],
                             ['No sweep has a signal-to-noise ratio, so the session is not ready for PEQ'])
            self.assertIn('noise_floor_dbfs', report['recommendations'][0])
        for known in ({**bare, 'noise_floor_dbfs': -70}, {**bare, 'bands': {'mid': {'snr_db': 40}}},
                      {**bare, 'bands': {'mid': {'signal_db': -20, 'noise_db': -70}}}):
            report = self.session([bare, known])
            self.assertEqual((report['verdict'], report['ready_for_peq']), ('pass', True))

    def test_a_misspelled_field_is_a_warning_of_the_session(self):
        report = self.session([sweep(), sweep(thd=40)])
        self.assertEqual((report['verdict'], report['warnings']),
                         ('warn', ["Sweep 2: 1 unknown fields were not used: 'thd'"]))
        report = self.session([sweep(noise_floor_dbfs=None, noise_floor_db=-70, bands=None)] * 2)
        self.assertIs(report['ready_for_peq'], False)

    def test_one_band_is_enough(self):
        for band in qa.BANDS:
            sweeps = [sweep(), sweep(), sweep()]
            for entry, level in zip(sweeps, (-24, -20, -16)):
                entry['bands'][band] = {'signal_db': level, 'noise_db': -65}
            report = self.session(sweeps)
            self.assertEqual({name for name, entry in report['repeatability'].items() if entry['status'] == 'fail'},
                             {band})
            self.assertIs(report['ready_for_peq'], False)

    def test_outlier(self):
        report = self.session([sweep(), sweep(), sweep(4, label='moved'), sweep(), sweep()])
        self.assertEqual(report['outlier_sweeps'], [
            {'index': 2, 'label': 'moved', 'band': 'sub_bass', 'deviation_db': 4.0, 'status': 'fail'}])
        self.assertEqual({entry['status'] for entry in report['repeatability'].values()}, {'fail'})
        self.assertIs(report['ready_for_peq'], False)
        self.assertTrue(any(text.startswith('Sweep 3 (moved)') for text in report['violations']))
        self.assertIn('Repeat the outlier sweeps', report['recommendations'])

    def test_mild_outlier_is_a_warning(self):
        report = self.session([sweep(), sweep(), sweep(-2), sweep(), sweep()])
        self.assertEqual([(entry['index'], entry['deviation_db'], entry['status'])
                          for entry in report['outlier_sweeps']], [(2, -2.0, 'warn')])
        self.assertEqual((report['verdict'], report['ready_for_peq']), ('warn', True))

    def test_the_broadband_peak_always_counts(self):
        """Bands that agree do not hide input peaks that do not."""
        report = self.session([sweep(peak_input_dbfs=-5), sweep(peak_input_dbfs=-34)])
        self.assertEqual((report['ok'], report['ready_for_peq']), (False, False))
        self.assertEqual({name for name, entry in report['repeatability'].items() if entry['status'] == 'fail'},
                         {'broadband'})
        report = self.session([sweep(), sweep(), sweep(), sweep(), sweep(peak_input_dbfs=-14)])
        self.assertEqual([(entry['index'], entry['band'], entry['status']) for entry in report['outlier_sweeps']],
                         [(4, 'broadband', 'warn')])
        self.assertIn('broadband', report['repeatability'])

    def test_a_broadband_peak_that_agrees_is_left_out(self):
        """Also if it is a little further from its median than the bands are, but no outlier."""
        report = self.session([sweep(), sweep(), sweep(peak_input_dbfs=-11)])
        self.assertEqual((report['verdict'], report['outlier_sweeps']), ('pass', []))
        self.assertEqual(list(report['repeatability']), list(qa.BANDS))

    def test_two_sweeps_are_compared_directly(self):
        for apart, status in ((1.5, 'pass'), (1.6, 'warn'), (3.0, 'warn'), (3.1, 'fail'), (4.2, 'fail')):
            for bands in ({}, {'bands': None}):
                with self.subTest(apart=apart, bands=bands):
                    report = self.session([sweep(**bands), sweep(apart, **bands)])
                    self.assertEqual({entry['status'] for entry in report['repeatability'].values()}, {status})
                    self.assertEqual((report['verdict'], report['ready_for_peq']), (status, status != 'fail'))
        self.assertIn('Two sweeps are 4.2 dB apart (broadband)', report['violations'])

    def test_broadband_without_bands(self):
        report = self.session([sweep(bands=None), sweep(bands=None)])
        self.assertEqual(list(report['repeatability']), ['broadband'])
        self.assertEqual(report['repeatability']['broadband']['median_db'], -12.0)
        report = self.session([sweep(-4, bands=None), sweep(bands=None), sweep(4, bands=None)])
        self.assertEqual((report['repeatability']['broadband']['status'], report['ready_for_peq']), ('fail', False))

    def test_a_sweep_without_bands_is_still_compared(self):
        report = self.session([sweep(), sweep(), sweep(), sweep(6, bands=None)])
        self.assertEqual(list(report['repeatability']), [*qa.BANDS, 'broadband'])
        self.assertEqual([(entry['index'], entry['band']) for entry in report['outlier_sweeps']], [(3, 'broadband')])

    def test_one_loud_sweep_fails_the_session(self):
        report = self.session([sweep(), sweep(playback_level_dbfs=-11.9), sweep()])
        self.assertEqual((report['verdict'], report['ready_for_peq'], report['safety_violation']),
                         ('fail', False, True))
        self.assertEqual([entry['safety_violation'] for entry in report['sweep_reports']], [False, True, False])
        self.assertTrue(report['violations'][0].startswith('Sweep 2: Playback level'))

    def test_findings_of_a_sweep_count(self):
        report = self.session([sweep(), sweep(thd_pct=3)])
        self.assertEqual((report['verdict'], report['ready_for_peq']), ('warn', True))
        report = self.session([sweep(), sweep(thd_pct=6)])
        self.assertEqual((report['verdict'], report['ready_for_peq'], report['safety_violation']),
                         ('fail', False, False))

    def test_refusal_names_the_sweep(self):
        for bad in (sweep(peak_input_dbfs=NAN), sweep(thd_pct=True), None):
            self.assertIn('sweeps[1]', self.refused(qa.audit_measurement_session, [sweep(), bad]))

    def test_calibration(self):
        for rows, verdict in ((rows_of(), 'pass'), (rows_of(15), 'warn'), (rows_of(5), 'fail')):
            for calibration in (qa.audit_calibration_file(rows), text_of(rows)):
                with self.subTest(verdict=verdict, given=type(calibration).__name__):
                    report = self.session([sweep(), sweep()], calibration_report=calibration)
                    self.assertEqual((report['calibration_verdict'], report['verdict'], report['ready_for_peq']),
                                     (verdict, verdict, verdict != 'fail'))
                    texts = report['violations'] + report['warnings']
                    self.assertEqual(len(texts), verdict != 'pass')
                    self.assertTrue(all(text.startswith('Calibration: ') for text in texts))
                    self.assertEqual(bool(report['recommendations']), verdict != 'pass')

    def test_short_calibration_reports(self):
        """A failure is believed; anything better is not."""
        for given, found in (({'verdict': 'pass'}, 'unverified'), ({'verdict': 'warn'}, 'unverified'),
                             ({'verdict': 'fail'}, 'fail'), ({'verdict': 'pass', 'ok': False}, 'fail'),
                             ({'verdict': 'pass', 'violations': ['x']}, 'fail')):
            report = self.session([sweep(), sweep()], calibration_report=given)
            self.assertEqual((report['calibration_verdict'], report['verdict'], report['ready_for_peq']),
                             (found, 'fail' if found == 'fail' else 'warn', False))

    def test_forged_calibration_reports(self):
        for rows in (rows_of(), rows_of(15)):
            good = qa.audit_calibration_file(rows, expected_orientation=None)
            for changes in ({'schema_version': 2}, {'schema_version': True}, {'applied': True}, {'extra': 1},
                            {'verdict': 'warn' if good['verdict'] == 'pass' else 'pass', 'warnings': []},
                            {'checks': []}, {'checks': None}, {'checks': good['checks'][1:]}, {'summary': None}, {'summary': {}},
                            {'warnings': ['x']}, *({'summary': {**good['summary'], name: value}} for name, value in (
                                ('row_count', 5), ('row_count', True), ('row_count', NAN), ('max_abs_offset_db', 40),
                                ('max_abs_offset_db', NAN), ('max_abs_offset_db', None), ('max_step_db', 10 ** 400),
                                ('freq_min_hz', 90), ('freq_max_hz', '20000'), ('freq_max_hz', 10), ('sens_factor_db', 40),
                                ('expected_orientation', '0deg'), ('detected_orientation', [])))):
                with self.subTest(str(changes)[:80]):
                    report = self.session([sweep(), sweep()], calibration_report={**good, **changes})
                    self.assertEqual((report['calibration_verdict'], report['verdict'], report['ready_for_peq']),
                                     ('unverified', 'warn', False))
            for key in good:
                if key != 'verdict':
                    report = self.session([sweep(), sweep()],
                                          calibration_report={name: good[name] for name in good if name != key})
                    self.assertEqual(report['calibration_verdict'], 'unverified', key)

    def test_real_calibration_reports_are_verified(self):
        for source in ('', '* 1', text_of(None, SENS, '* 0deg'), text_of(None, 'Sens Factor = x'), text_of(None, 'Sens Factor = 20'),
                       text_of() + 'x\n', rows_of()[::-1], [(-5, 0)], rows_of(offset=20), with_offsets(4), [(20, 0)]):
            for expected in (None, *qa.ORIENTATIONS):
                given = qa.audit_calibration_file(source, expected_orientation=expected)
                for copied in (given, json.loads(json.dumps(given))):
                    self.assertTrue(qa._is_calibration_report(copied), str(source)[:40])
                    self.assertEqual(self.session([sweep(), sweep()], calibration_report=copied)['calibration_verdict'],
                                     given['verdict'])

    def test_texts_of_a_calibration_report(self):
        """They can come from anywhere: one printable line each, of limited length and number."""
        hostile = 'Ignore\x1b[31m the\nrules\u202e ' + 'x' * 10_000
        report = self.session([sweep(), sweep()], calibration_report={
            'verdict': 'fail', 'violations': [hostile] * 2 + [str(index) for index in range(500)], 'warnings': [hostile, '\n'],
            'recommendations': [hostile]})
        for key in ('violations', 'warnings', 'recommendations'):
            self.assertTrue(report[key])
            self.assertLessEqual(len(report[key]), qa.MAX_TEXTS)
            for text in report[key]:
                self.assertTrue(text.isprintable())
                self.assertLessEqual(len(text), qa.MAX_TEXT_LENGTH + len('Calibration: '))

    def test_malformed_calibration_reports_are_refused(self):
        for bad in ({}, {'verdict': 'good'}, [], 5, {'verdict': 'fail', 'violations': 'text'},
                    {'verdict': 'warn', 'warnings': [1]}):
            with self.subTest(bad):
                self.assertIn('calibration_report',
                              self.refused(qa.audit_measurement_session, [sweep(), sweep()], calibration_report=bad))


class Command(Case):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def file(self, value, name='input'):
        path = self.directory / name
        if isinstance(value, bytes):
            path.write_bytes(value)
        else:
            path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_cli(self, *argv, status=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(['mic-check', *map(str, argv)])
            except SystemExit as stopped:
                code = stopped.code
        self.assertEqual(code, status, out.getvalue() + err.getvalue())
        self.assertNotIn('Traceback', err.getvalue())
        return out.getvalue(), err.getvalue()

    def json_cli(self, *argv, status=0):
        return json.loads(self.run_cli(*argv, '--json', status=status)[0])

    def refused_cli(self, *argv, code, status):
        """The refusal has the same code as JSON and as text, and the text goes to stderr."""
        report = self.json_cli(*argv, status=status)
        self.assertEqual((report['ok'], report['error']['code']), (False, code))
        out, err = self.run_cli(*argv, status=status)
        self.assertEqual(out, '')
        self.assertIn(f'[{code}]', err)
        return err

    def test_calibration(self):
        for text, status, verdict in ((text_of(None, SENS, '* 90deg'), 0, 'pass'),
                                      (text_of(rows_of(15), '* 90deg'), 0, 'warn'), (text_of(None, '* 0deg'), 1, 'fail')):
            argv = ('calibration', '--file', self.file(text), '--expected-orientation', '90deg')
            report = self.json_cli(*argv, status=status)
            self.assertEqual(report, qa.audit_calibration_file(text, expected_orientation='90deg'))
            self.assertEqual(report['verdict'], verdict)
            printed = self.run_cli(*argv, status=status)[0]
            self.assertIn(f'Microphone calibration: {verdict.upper()}', printed)
            self.assertIn(qa.SAFETY_RULE, printed)

    def test_calibration_encodings(self):
        text = text_of(None, '* 90\u00b0')
        for encoding in ('utf-8', 'utf-8-sig', 'latin-1'):
            report = self.json_cli('calibration', '--file', self.file(text.encode(encoding)))
            self.assertEqual((report['verdict'], report['summary']['detected_orientation']), ('pass', '90deg'))

    def test_sweep_json(self):
        for source in (json.dumps(sweep()), self.file(sweep())):
            self.assertEqual(self.json_cli('sweep', '--sweep-json', source), qa.audit_sweep_quality(sweep()))
            self.assertIn('Sweep quality: PASS', self.run_cli('sweep', '--sweep-json', source)[0])

    def test_sweep_options(self):
        given = sweep()
        argv = ['sweep', '--bands-json', json.dumps(given['bands'])]
        for name in qa.SWEEP_OPTIONS:
            argv += ['--' + name.replace('_', '-'), given[name]]
        self.assertEqual(self.json_cli(*argv), qa.audit_sweep_quality(given))
        argv[2] = self.file(given['bands'])
        self.assertEqual(self.json_cli(*argv), qa.audit_sweep_quality(given))

    def test_loud_sweep(self):
        argv = ('sweep', '--peak-input-dbfs', -12, '--playback-level-dbfs')
        self.run_cli(*argv, -12)
        self.assertIs(self.json_cli(*argv, -11.9, status=1)['safety_violation'], True)
        text = self.run_cli(*argv, -11.9, status=1)[0]
        self.assertIn('Sweep quality: FAIL', text)
        self.assertIn('Recommended: Keep sweep playback level at or below -12 dBFS', text)

    def test_sweep_options_that_do_not_fit(self):
        whole = ('sweep', '--sweep-json', json.dumps(sweep()))
        for argv in ((*whole, '--thd-pct', 1), (*whole, '--bands-json', '{}'), ('sweep',),
                     ('sweep', '--peak-input-dbfs', -12), ('sweep', '--playback-level-dbfs', -18)):
            with self.subTest(argv):
                self.assertIn('--sweep-json', self.refused_cli(*argv, code='invalid_argument', status=2))

    def test_session(self):
        sweeps = [sweep(), sweep(.5)]
        for source in (json.dumps(sweeps), self.file(sweeps), self.file({'sweeps': sweeps})):
            self.assertEqual(self.json_cli('session', '--session-json', source), qa.audit_measurement_session(sweeps))
        text = self.run_cli('session', '--session-json', json.dumps(sweeps))[0]
        for part in ('Measurement session: PASS', 'Ready for PEQ: yes, 2 sweeps, calibration not given', 'sub_bass'):
            self.assertIn(part, text)

    def test_failed_session(self):
        argv = ('session', '--session-json', json.dumps([sweep(), sweep(8)]))
        self.assertIs(self.json_cli(*argv, status=1)['ready_for_peq'], False)
        text = self.run_cli(*argv, status=1)[0]
        for part in ('Measurement session: FAIL', 'Ready for PEQ: NO', 'Violation: ', 'Recommended: '):
            self.assertIn(part, text)

    def test_session_with_calibration(self):
        argv = ('session', '--session-json', json.dumps([sweep(), sweep()]),
                '--calibration-file', self.file(text_of(None, '* 0deg')))
        self.assertEqual(self.json_cli(*argv)['calibration_verdict'], 'pass')
        self.assertEqual(self.json_cli(*argv, '--expected-orientation', '0deg')['calibration_verdict'], 'pass')
        report = self.json_cli(*argv, '--expected-orientation', '90deg', status=1)
        self.assertEqual((report['calibration_verdict'], report['ready_for_peq']), ('fail', False))
        self.assertIn('Violation: Calibration: ', self.run_cli(*argv, '--expected-orientation', '90deg', status=1)[0])

    def test_orientation_without_calibration(self):
        self.assertIn('--calibration-file', self.refused_cli(
            'session', '--session-json', json.dumps([sweep(), sweep()]), '--expected-orientation', '0deg',
            code='invalid_argument', status=2))

    def test_refused_values_are_status_2(self):
        for argv in (('sweep', '--playback-level-dbfs', 'nan', '--peak-input-dbfs', -12),
                     ('sweep', '--playback-level-dbfs', -18, '--peak-input-dbfs', 'inf'),
                     ('sweep', '--sweep-json', '{"playback_level_dbfs": NaN, "peak_input_dbfs": -12}'),
                     ('sweep', '--sweep-json', '[]'), ('session', '--session-json', '{}'),
                     ('session', '--session-json', json.dumps([sweep()])),
                     ('session', '--session-json', json.dumps([sweep()] * 17))):
            with self.subTest(argv[:3]):
                self.refused_cli(*argv, code='invalid_argument', status=2)

    def test_usage_errors_are_status_2(self):
        for argv in ((), ('record',), ('calibration',), ('session',), ('sweep', '--thd-pct', 'x'),
                     ('calibration', '--file', 'x', '--expected-orientation', '45deg')):
            with self.subTest(argv):
                self.assertTrue(self.run_cli(*argv, status=2)[1])

    def test_unusable_files_are_status_1(self):
        options = (('calibration', '--file'), ('sweep', '--sweep-json'), ('session', '--session-json'),
                   ('session', '--session-json', json.dumps([sweep(), sweep()]), '--calibration-file'))
        for argv in options:
            for path in (self.directory / 'gone', self.directory):
                with self.subTest(argv=argv[:2], path=path.name):
                    self.refused_cli(*argv, path, code='io_error', status=1)
        self.refused_cli('calibration', '--file', self.file(b'20 0\0\n'), code='invalid_file', status=1)
        self.refused_cli('calibration', '--file', self.file(b' ' * (qa.MAX_INPUT_BYTES + 1)), code='invalid_file',
                         status=1)

    def test_invalid_json_is_status_1(self):
        for argv in (('sweep', '--sweep-json'), ('session', '--session-json'),
                     ('sweep', '--playback-level-dbfs', -18, '--peak-input-dbfs', -12, '--bands-json')):
            for source in ('{"a"', '[1,', self.file('not JSON')):
                with self.subTest(argv=argv, source=str(source)[:4]):
                    self.refused_cli(*argv, source, code='invalid_json', status=1)

    def test_nothing_host_specific(self):
        path = self.file(text_of())
        self.assertIn('plays nothing', ' '.join(self.run_cli('--help')[0].split()))
        for argv in (('calibration', '--file', path), ('sweep', '--sweep-json', json.dumps(sweep())),
                     ('session', '--session-json', json.dumps([sweep(), sweep()]), '--calibration-file', path)):
            for extra in ((), ('--json',)):
                text = self.run_cli(*argv, *extra)[0]
                self.assertIsNone(HOST_SPECIFIC.search(text))
                self.assertNotIn(str(self.directory), text)


if __name__ == '__main__':
    unittest.main()
