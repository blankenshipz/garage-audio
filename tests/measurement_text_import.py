"""Text import of REW responses and microphone calibration files. All data is SYNTHETIC."""
import contextlib
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from garage_audio import calibration

RESPONSE = 'rew-response'
MICROPHONE = 'mic-calibration'


def points(*rows):
    return [dict(zip(('frequency_hz', 'db', 'phase_deg'), row)) for row in rows]


# Points and headers are literals captured from the parser before number and layout handling changed.
CAPTURED = {
    'REW tab layout': (
        RESPONSE,
        '* Measurement data measured by REW V5.31\n* Source: USB mic\n'
        '* Freq(Hz)\tSPL(dB)\tPhase(degrees)\n'
        '20.000\t75.100\t-45.0000\n20.500\t75.312\t-46.2500\n1000.0\t80\t1.5e1\n',
        [{'frequency_hz': 20.0, 'db': 75.1, 'phase_deg': -45.0},
         {'frequency_hz': 20.5, 'db': 75.312, 'phase_deg': -46.25},
         {'frequency_hz': 1000.0, 'db': 80.0, 'phase_deg': 15.0}],
        ['* Measurement data measured by REW V5.31', '* Source: USB mic',
         '* Freq(Hz)\tSPL(dB)\tPhase(degrees)']),
    'UMIK': (
        MICROPHONE,
        '"Sens Factor =-1.378dB, SERNO: 7000000"\n'
        '10.054\t-4.2712\n10.179\t-4.1565\n20000.0\t+.5\n',
        [{'frequency_hz': 10.054, 'db': -4.2712}, {'frequency_hz': 10.179, 'db': -4.1565},
         {'frequency_hz': 20000.0, 'db': 0.5}],
        ['"Sens Factor =-1.378dB, SERNO: 7000000"']),
    'Dayton': (
        MICROPHONE,
        '*1000Hz\t-37.5\n20.00\t-1.1\n21.24\t-0.9\n1000.00\t0.0\n',
        [{'frequency_hz': 20.0, 'db': -1.1}, {'frequency_hz': 21.24, 'db': -0.9},
         {'frequency_hz': 1000.0, 'db': 0.0}],
        ['*1000Hz\t-37.5']),
    'BOM and CRLF': (
        RESPONSE,
        '\ufeff20,1.5,-45\r\n\r\nFrequency (Hz), dB\r\n30, 2.5, 90\r\n40 3.\r\n',
        [{'frequency_hz': 20.0, 'db': 1.5, 'phase_deg': -45.0},
         {'frequency_hz': 30.0, 'db': 2.5, 'phase_deg': 90.0}, {'frequency_hz': 40.0, 'db': 3.0}],
        ['Frequency (Hz), dB']),
}


class TextImport(unittest.TestCase):
    def parsed(self, text, expected, headers=()):
        result = calibration.parse(text, RESPONSE)
        self.assertEqual(result['points'], expected)
        self.assertEqual(result['headers'], list(headers))

    def refused(self, text, reason):
        with self.assertRaises(ValueError) as caught:
            calibration.parse(text, RESPONSE)
        self.assertEqual(str(caught.exception), reason)

    def test_previously_accepted_files_are_unchanged(self):
        for name, (kind, text, expected, headers) in CAPTURED.items():
            with self.subTest(name):
                result = calibration.parse(text, kind)
                self.assertEqual(set(result), {'format', 'points', 'headers', 'sha256',
                                               'interpretation', 'calibration_applied'})
                self.assertEqual(result['format'], kind)
                self.assertEqual(result['points'], expected)
                self.assertEqual(result['headers'], headers)
                self.assertEqual(result['sha256'], hashlib.sha256(text.encode()).hexdigest())
                self.assertIs(result['calibration_applied'], False)

    def test_comma_separated_rows_that_already_parsed_keep_their_reading(self):
        self.parsed('20,5 75\n30,5 76\n', points((20, 5, 75), (30, 5, 76)))

    def test_semicolon_rows(self):
        self.parsed('20.0;75.1;-45\n30.0; 76.1; -50\n', points((20, 75.1, -45), (30, 76.1, -50)))

    def test_decimal_comma_rows(self):
        expected = points((20, 75.1, -45), (20.5, 76, -46.5))
        self.parsed('20,000 75,1 -45,0\n20,500 76 -46,5\n', expected)
        self.parsed('20,000;75,1;-45,0;\n20,500;76;-46,5;\n', expected)

    def test_decimal_comma_applies_to_the_whole_file(self):
        # The first row alone would read as 20 Hz, 5 dB, 75 degrees.
        self.parsed('20,5 75\n21,5 76,25\n', points((20.5, 75), (21.5, 76.25)))
        self.parsed(',5 75,1\n1 76\n', points((.5, 75.1), (1, 76)))

    def test_semicolon_next_to_a_comma_means_decimal_comma(self):
        self.parsed('20,5;75\n21,5;76\n', points((20.5, 75), (21.5, 76)))

    def test_header_rows(self):
        for header in ('"Frequency (Hz)","SPL (dB)"', 'Hz dB', '!comment', 'Information'):
            with self.subTest(header):
                self.parsed(header + '\n20 1\n30 2\n', points((20, 1), (30, 2)), [header])
        self.parsed('20 1\n!comment\n"note"\n30 2\n', points((20, 1), (30, 2)),
                    ['!comment', '"note"'])

    def test_one_trailing_separator(self):
        self.parsed('20,1,\n30;2;\n40 3 ,\n', points((20, 1), (30, 2), (40, 3)))
        self.refused('20,1,\n30,2,,\n', 'malformed number (line 2)')

    def test_text_after_the_first_row_is_refused(self):
        self.refused('20 1\nHz dB\n30 2\n', 'malformed number (line 2)')
        self.refused('20 1\nend\n30 2\n', 'expected frequency, dB, optional phase (line 2)')

    def test_malformed_numbers(self):
        for row in ('2_0 1', '\uff12\uff10 1', '20 \uff11', '0x14 1', '20 0x1', '20 1e', '20 --1'):
            with self.subTest(row):
                self.refused(row + '\n30 2\n40 3\n', 'malformed number (line 1)')
                self.refused('10 1\n' + row + '\n30 2\n', 'malformed number (line 2)')

    def test_non_finite_values(self):
        for value in ('nan', 'NaN', 'inf', '-inf', 'Infinity', '1e999'):
            with self.subTest(value):
                self.refused(f'20 {value}\n30 2\n40 3\n', 'non-finite measurement (line 1)')
                self.refused(f'{value} 1\n30 2\n40 3\n', 'non-finite measurement (line 1)')

    def test_mixed_decimal_comma_and_csv_is_refused(self):
        reason = 'expected frequency, dB, optional phase (line {})'
        self.refused('20,0 75,1\n30,76\n', reason.format(2))
        self.refused('10,76\n20,0 75,1\n', reason.format(1))
        self.refused('20,0 75,1\n30, 76\n', 'malformed number (line 2)')

    def test_four_columns_are_not_read_as_decimal_comma(self):
        self.refused('20, 75, 1,2\n30, 76, 1,2\n', 'expected frequency, dB, optional phase (line 1)')

    def test_digest_is_of_the_submitted_text(self):
        text = '\ufeffHz;dB\r\n20,5;75,1;\r\n30,5;76,1;\r\n'
        self.assertEqual(calibration.parse(text, RESPONSE)['sha256'],
                         hashlib.sha256(text.encode('utf-8')).hexdigest())

    def test_line_numbers_count_headers_and_blank_lines(self):
        self.refused('\ufeff* note\r\n\r\nHz dB\r\n20 1\r\n20 2\r\n',
                     'frequencies must be strictly increasing (line 5)')

    def test_value_bounds(self):
        self.parsed('1e-3 -300 -360000\n192000 300 360000\n',
                    points((.001, -300, -360000), (192000, 300, 360000)))
        for row in ('0 1', '-1 1', '192000.1 1', '20 300.1', '20 -300.1'):
            with self.subTest(row):
                self.refused(row + '\n', 'measurement outside supported range (line 1)')
        for phase in ('360000.1', '-360000.1'):
            self.refused(f'20 1 {phase}\n', 'phase outside supported range (line 1)')
        self.refused('20 1\n19 1\n', 'frequencies must be strictly increasing (line 2)')

    def test_row_count_bounds(self):
        rows = [f'{i} 1\n' for i in range(1, 20002)]
        self.assertEqual(len(calibration.parse(''.join(rows[:20000]), RESPONSE)['points']), 20000)
        self.refused(''.join(rows), 'too many measurement points (line 20001)')
        for text in ('', 'Hz dB\n', '20 1\n'):
            self.refused(text, 'at least two numeric rows required')

    def test_text_bounds(self):
        rows = '20 1\n30 2\n'
        largest = rows + '#' * (calibration.MAX_TEXT - len(rows))
        self.assertEqual(len(calibration.parse(largest, RESPONSE)['points']), 2)
        for text in (largest + '#', rows + '\x00', rows.encode()):
            self.refused(text, 'invalid or oversized UTF-8 text')
        with self.assertRaisesRegex(ValueError, '^supported formats: rew-response, mic-calibration$'):
            calibration.parse(rows, 'other')


class Check(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name) / 'import.txt'

    def run_main(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                status = calibration.main(list(arguments))
            except SystemExit as stopped:  # argparse usage errors
                status = stopped.code
        return status, out.getvalue(), err.getvalue()

    def check(self, content, *arguments):
        self.file.write_bytes(content)
        result = self.run_main('--check', str(self.file), *arguments)
        self.assertEqual(self.file.read_bytes(), content)
        self.assertEqual(list(self.file.parent.iterdir()), [self.file])
        return result

    def test_accepted(self):
        self.assertEqual(self.check(b'Hz dB\n20 1\n19999.95 2\n'), (
            0, 'format: rew-response\npoints: 2\nfrequency range: 20.0 to 19999.95 Hz\n'
               'decimal comma: no\n', ''))
        self.assertEqual(self.check(b'\xef\xbb\xbf20,5;1\r\n30,5;2\r\n40;3\r\n',
                                    '--format', MICROPHONE), (
            0, 'format: mic-calibration\npoints: 3\nfrequency range: 20.5 to 40.0 Hz\n'
               'decimal comma: yes\n', ''))

    def test_refused_with_line(self):
        self.assertEqual(self.check(b'* note\n20 1\n2_1 2\n'),
                         (1, '', 'refused: malformed number (line 3)\n'))
        self.assertEqual(self.check(b'20 1\r\n30 \xff\r\n'),
                         (1, '', 'refused: not UTF-8 text (line 2)\n'))
        self.assertEqual(self.check(b''),
                         (1, '', 'refused: at least two numeric rows required\n'))

    def test_usage_errors(self):
        self.file.write_bytes(b'20 1\n30 2\n')
        for arguments in ((), ('--check',), (str(self.file),),
                          ('--check', str(self.file), '--format', 'other')):
            with self.subTest(arguments):
                status, out, err = self.run_main(*arguments)
                self.assertEqual((status, out), (2, ''))
                self.assertIn('usage: python3 -m garage_audio.calibration', err)

    def test_unreadable_file(self):
        self.assertEqual(self.run_main('--check', str(self.file)),
                         (2, '', 'cannot read file: No such file or directory\n'))
        self.assertEqual(self.run_main('--check', str(self.file.parent)),
                         (2, '', 'cannot read file: Is a directory\n'))

    def test_size_bound(self):
        rows = b'20 1\n30 2\n#'
        largest = rows + b'x' * (calibration.MAX_TEXT - len(rows))
        self.assertEqual(self.check(largest)[0], 0)
        refusal = (1, '', f'refused: file is larger than {calibration.MAX_TEXT} bytes\n')
        self.assertEqual(self.check(largest + b'x'), refusal)
        # The bounded read ends inside a two-byte character.
        self.assertEqual(self.check(largest + '\u00b0'.encode()), refusal)

    def test_read_is_bounded(self):
        source = mock.mock_open(read_data=b'20 1\n30 2\n')
        with mock.patch('builtins.open', source):
            self.assertEqual(self.run_main('--check', 'any')[0], 0)
        source.assert_called_once_with('any', 'rb')
        source().read.assert_called_once_with(calibration.MAX_TEXT + 1)


if __name__ == '__main__':
    unittest.main()
