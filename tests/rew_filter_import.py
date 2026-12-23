"""Synthetic: garage_audio.rew (parse, describe and the command line). Every fixture here is hand-written, not a REW export."""
import copy
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from garage_audio import profile, rew

ROOT = Path(__file__).resolve().parents[1]
GOOD = 'Filter 1: ON PK Fc 100 Hz Gain -3.0 dB Q 2.0'
EXPORT = '\n'.join([
    'Filter Settings file',
    '',
    'Hand-written fixture',
    'Notes: Filter 99: ON PK Fc 100 Hz Gain 9 dB Q 1',
    'Equaliser: Generic',
    'Filter  1: ON  PK       Fc   41.50 Hz  Gain  -6.20 dB  Q  4.100',
    'Filter  2: OFF PK       Fc   55.00 Hz  Gain   3.00 dB  Q  2.000',
    'Filter  3: ON  PK       Fc   1,250 Hz  Gain  -2.50 dB  Q  1.410',
    'Filter  4: ON\tPK\tFc\t80.0 Hz Gain -20 dB Q 20',
    'Filter  5: OFF None',
    *(f'Filter {n:2}: ON  None   ' for n in range(6, 21)),
    ''])


def pk(freq='100', gain='-3.0', q='2.0', slot=1):
    return f'Filter {slot}: ON PK Fc {freq} Hz Gain {gain} dB Q {q}'


class RewFilterImport(unittest.TestCase):
    def accept(self, text):
        found = rew.parse(text)
        self.assertLessEqual(len(found), 10)
        for eq in found:
            self.assertEqual(set(eq), {'freq', 'gain', 'q'})
            self.assertTrue(all(type(value) is float and math.isfinite(value) for value in eq.values()))
            self.assertLess(eq['gain'], 0)
        for channel in ('left', 'right', 'sub'):
            candidate = copy.deepcopy(profile.DEFAULT)
            candidate['channels'][channel]['peq'] = found
            self.assertEqual(profile.validate(candidate)['channels'][channel]['peq'], found)
        return found

    def refuse(self, text, reason, slot=None, line=None):
        with self.assertRaises(rew.RewError) as caught:
            rew.parse(text)
        error = caught.exception
        self.assertIsInstance(error, ValueError)
        self.assertIn(reason, str(error))
        self.assertEqual((error.filter, error.line), (slot, line))
        if slot is not None:
            self.assertIn(f'Filter {slot} (line {line}): ', str(error))

    def refuse_slot(self, line, reason):
        """``line`` is for slot 7; put it on line 3, after a good filter."""
        self.refuse(f'header\n{GOOD}\n{line}\n', reason, 7, 3)

    def test_twenty_slot_export(self):
        expected = [{'freq': 41.5, 'gain': -6.2, 'q': 4.1}, {'freq': 1250.0, 'gain': -2.5, 'q': 1.41},
                    {'freq': 80.0, 'gain': -20.0, 'q': 20.0}]
        self.assertEqual(self.accept(EXPORT), expected)
        self.assertEqual(self.accept(EXPORT.replace('\n', '\r\n')), expected)

    def test_forms_accepted_before_are_unchanged(self):
        for line in (GOOD, '  ' + GOOD + ' \t', GOOD.replace(' ', '   ').replace('Filter   1', 'Filter 1'),
                     pk('100.', '-3.', '2.'), pk('0100', '-03', '02')):
            with self.subTest(line=line):
                self.assertEqual(self.accept(line), [{'freq': 100.0, 'gain': -3.0, 'q': 2.0}])
        self.assertEqual(self.accept(pk(gain='-.5', q='.5')), [{'freq': 100.0, 'gain': -0.5, 'q': 0.5}])
        self.assertEqual(self.accept(pk(slot='9' * 5000)), self.accept(GOOD))
        self.assertEqual(len(self.accept(GOOD + '\n' + GOOD)), 2)

    def test_limits_are_inclusive(self):
        for values in (('20', '-20', '0.1'), ('20000', '-0.000001', '20'), ('20,000', '-0.5', '20')):
            with self.subTest(values=values):
                self.assertEqual(len(self.accept(pk(*values))), 1)

    def test_skipped_slots(self):
        for line in ('Filter 7: OFF', 'Filter 7: OFF LS Fc 1,5 Hz Gain 9 dB', 'Filter 7: ON None',
                     pk(gain='0', slot=7), pk(gain='-0.00', slot=7), pk(gain='+0.0', slot=7)):
            with self.subTest(line=line):
                self.assertEqual(self.accept(line + '\n' + GOOD), self.accept(GOOD))
                with self.assertRaises(ValueError) as caught:
                    rew.parse(line)
                self.assertEqual(str(caught.exception), 'no enabled filters')
        self.refuse('', 'no enabled filters')

    def test_other_types_are_refused(self):
        for kind in ('LS', 'HS', 'LP', 'HP', 'LSQ', 'HSQ', 'NO', 'AP', 'Notch', 'Modal', 'pk', 'PEQ'):
            with self.subTest(kind=kind):
                self.refuse_slot(f'Filter 7: ON {kind} Fc 100 Hz Gain -3.0 dB Q 2.0',
                                 'only peaking (PK) cuts can be imported')

    def test_boost_is_refused(self):
        self.refuse('Filter 1: ON PK Fc 100 Hz Gain 2 dB Q 1', 'is a boost; the import is cut-only', 1, 1)
        for gain in ('0.000001', '+3.0', '999999'):
            with self.subTest(gain=gain):
                self.refuse_slot(pk(gain=gain, slot=7), 'is a boost; the import is cut-only')

    def test_out_of_range_is_refused(self):
        for values, reason in ((('19.999', '-3', '1'), 'frequency'), (('20000.1', '-3', '1'), 'frequency'),
                               (('0', '0', '1'), 'frequency'), (('100', '-3', '0.099'), 'Q is outside'),
                               (('100', '-3', '20.01'), 'Q is outside'), (('100', '0', '0'), 'Q is outside'),
                               (('100', '-20.01', '1'), 'gain is below')):
            with self.subTest(values=values):
                self.refuse_slot(pk(*values, slot=7), reason)

    def test_numbers_are_bounded(self):
        for bad in ('1' * 400, '1234567', '1.1234567', '1e2', 'nan', 'inf', '1_0', '0x10', '1.2.3', '.', '-',
                    '--1', '\u0661\u0662', '\uff11'):
            for name in ('freq', 'gain', 'q'):
                with self.subTest(bad=bad[:12], name=name):
                    self.refuse_slot(pk(**{name: bad}, slot=7), 'not a plain number')
        for name in ('freq', 'q'):
            for sign in '+-':
                with self.subTest(name=name, sign=sign):
                    self.refuse_slot(pk(**{name: sign + '20'}, slot=7), 'not a plain number')

    def test_thousands_comma(self):
        for values, freq in ((('1,000', '-3.0', '2'), 1000.0), (('1,000', '-3', '2.0'), 1000.0),
                             (('12,500.25', '-3.0', '2.0'), 12500.25)):
            with self.subTest(values=values):
                self.assertEqual(self.accept(pk(*values))[0]['freq'], freq)

    def test_other_commas_are_refused(self):
        reason = 'export from REW with a point as the decimal sign'
        for values in (('1,000', '-3', '2'), ('1,000.0', '-3', '2'), ('41,5', '-3.0', '2.0'),
                       ('41,50', '-3.0', '2.0'), ('100,000', '-3.0', '2.0'), ('1,0000', '-3.0', '2.0'),
                       ('0,100', '-3.0', '2.0'), ('1,000,000', '-3.0', '2.0'), ('1.000,0', '-3.0', '2.0'),
                       ('1,000.', '-3.0', '2.0'), ('100', '-3,0', '2.0'), ('100', '-3.0', '2,0'),
                       ('1,000', '-3,0', '2.0'), ('100', '0,0', '2.0'), ('100', '-3.0', '2.0,')):
            with self.subTest(values=values):
                self.refuse_slot(pk(*values, slot=7), reason)

    def test_unknown_layout_is_refused(self):
        for body in ('', ' ON', ' on PK', ' ON PK', ' ON PK Fc 100 Hz Gain -3 dB', ' ON None extra',
                     ' ON PK Fc 100 Hz Gain -3 dB BW 0.5', ' ON PK Fc 100 Hz Gain -3 dB Q 2 extra',
                     ' ON PK Fc 100Hz Gain -3 dB Q 2', ' ON PK Fc\u00a0100 Hz Gain -3 dB Q 2'):
            with self.subTest(body=body):
                self.refuse_slot('Filter 7:' + body, 'un')

    def test_near_miss_slots_are_refused(self):
        reason = 'looks like a filter but does not start with "Filter <n>:"'
        for bad in ('Filter 5 ON LS Fc 100 Hz Gain 5 dB Q 1', 'Filter 5 ON PK Fc 100 Hz Gain 5 dB Q 1',
                    'Filter \u0663: ON PK Fc 100 Hz Gain 5 dB Q 1', 'Filter 2\uff1a ON PK Fc 100 Hz Gain 5 dB Q 1',
                    'Filter #2: ON HS Fc 100 Hz Gain 5 dB Q 1', 'Filter 5 ON PK Fc 100 Hz Gain -5 dB Q 1',
                    'Filter 5 OFF PK', 'Filter 5 PK Fc 100 Hz Gain 5 dB Q 1', 'Filter 5', 'Filter5: ON None',
                    'Filter: ON PK', 'Filter two: OFF', '  Filter \uff12 : ON None'):
            for text, line in ((f'{bad}\n{GOOD}', 1), (f'header\n{GOOD}\n{bad}\n', 3)):
                with self.subTest(bad=bad, line=line):
                    self.refuse(text, reason, None, line)
                    self.assertEqual(rew.describe(text), {
                        'ok': False, 'filters': [], 'skipped': [],
                        'error': {'filter': None, 'line': line, 'message': f'Line {line}: {reason}'}})

    def test_ordinary_lines_are_ignored(self):
        for other in ('Filter Settings file', 'Filter', 'Filter type: Generic', 'Filter notes based on a sweep',
                      'Filter OFFSET CONFIG', 'Notes: Filter 99: ON PK Fc 100 Hz Gain 9 dB Q 1',
                      'Room EQ V5.20', 'Dated: 1 Jan 2026 ON', ''):
            for text in (f'{other}\n{GOOD}', f'{GOOD}\n{other}'):
                with self.subTest(text=text):
                    self.assertEqual(self.accept(text), self.accept(GOOD))
                    self.assertEqual(rew.describe(text)['skipped'], [])

    def test_byte_order_mark(self):
        self.assertEqual(self.accept('\ufeff' + GOOD), self.accept(GOOD))
        self.assertEqual(self.accept('\ufeff' + EXPORT), self.accept(EXPORT))
        self.refuse('\ufeff' + pk(gain='2') + '\n' + GOOD, 'is a boost', 1, 1)
        self.refuse('\ufeffFilter 5 ON PK\n' + GOOD, 'looks like a filter', None, 1)

    def test_at_most_ten_filters(self):
        ten = [pk(slot=n) for n in range(1, 11)]
        self.assertEqual(len(self.accept('\n'.join(ten + ['Filter 11: ON None', pk(gain='0', slot=12)]))), 10)
        self.refuse('\n'.join(ten + ['Filter 11: OFF', pk(slot=12)]), 'more than 10 filters', 12, 12)

    def test_text_is_bounded(self):
        self.refuse(GOOD + '\n' + 'x' * 300000, 'larger than 262144 bytes')
        self.refuse(GOOD + '\n' + '\u00e9' * 140000, 'larger than 262144 bytes')
        self.accept(GOOD + '\n' + 'x' * (262144 - len(GOOD) - 1))
        self.accept(GOOD + '\n\ud800')
        for value in (None, GOOD.encode(), 1, [GOOD]):
            with self.subTest(kind=type(value).__name__):
                self.refuse(value, 'must be a string')

    def test_command_line(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as temp:
            temp = Path(temp)
            (temp / 'in.json').write_text(json.dumps(profile.DEFAULT))

            def run(text, output):
                (temp / 'rew.txt').write_text(text)
                return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.rew', str(temp / 'in.json'), 'sub',
                                       str(temp / 'rew.txt'), str(temp / output)], cwd=ROOT, capture_output=True)
            self.assertEqual(run(EXPORT, 'out.json').returncode, 0)
            saved = json.loads((temp / 'out.json').read_text())
            expected = copy.deepcopy(profile.DEFAULT)
            expected['channels']['sub']['peq'] = rew.parse(EXPORT)
            self.assertEqual(saved, expected)
            self.assertNotEqual(run(GOOD, 'out.json').returncode, 0)  # never overwrites
            self.assertEqual(json.loads((temp / 'out.json').read_text()), expected)
            self.assertNotEqual(run(pk(gain='2'), 'boost.json').returncode, 0)
            self.assertFalse((temp / 'boost.json').exists())

    def test_command_line_with_paths_named_like_options(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as temp:
            (Path(temp) / '--check').write_text(json.dumps(profile.DEFAULT))
            (Path(temp) / '-rew').write_text(GOOD)
            done = self.command(temp, '--', '--check', 'sub', '-rew', '-out')
            self.assertEqual(done.returncode, 0, done.stderr)
            saved = json.loads((Path(temp) / '-out').read_text())
            self.assertEqual(saved['channels']['sub']['peq'], rew.parse(GOOD))
            self.assertEqual(self.command(temp, '--check', '-rew').returncode, 0)

    def command(self, cwd, *args):
        return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.rew', *args], cwd=cwd,
                              env={**os.environ, 'PYTHONPATH': str(ROOT)}, capture_output=True, text=True)

    def test_describe_good_text(self):
        found = rew.describe(EXPORT)
        self.assertEqual(found, {
            'ok': True, 'filters': rew.parse(EXPORT), 'error': None,
            'skipped': [{'filter': 2, 'reason': 'the filter is switched off'},
                        {'filter': 5, 'reason': 'the filter is switched off'},
                        *({'filter': n, 'reason': 'the slot is empty'} for n in range(6, 21))]})
        found = rew.describe('\n'.join([GOOD, pk(gain='0', slot=2), 'Filter 1234567: OFF']))
        self.assertEqual(found['skipped'], [{'filter': 2, 'reason': 'the gain is exactly 0 dB'},
                                            {'filter': None, 'reason': 'the filter is switched off'}])

    def test_describe_bad_text(self):
        boost = f'Filter 1: ON None\n{GOOD}\n{pk(gain="2", slot=7)}'
        self.assertEqual(rew.describe(boost), {
            'ok': False, 'filters': [], 'skipped': [{'filter': 1, 'reason': 'the slot is empty'}],
            'error': {'filter': 7, 'line': 3,
                      'message': 'Filter 7 (line 3): is a boost; the import is cut-only'}})
        for text in (None, 1, [GOOD], GOOD.encode(), b'\xff\xfe', '', '\ud800', 'x' * 300000,
                     'Filter 7: OFF', pk(freq='1' * 400), '\n'.join([GOOD] * 11)):
            with self.subTest(text=repr(text)[:20]):
                found = rew.describe(text)
                with self.assertRaises(rew.RewError) as caught:
                    rew.parse(text)
                error = caught.exception
                self.assertEqual((found['ok'], found['filters']), (False, []))
                self.assertEqual(found['error'], {'filter': error.filter, 'line': error.line, 'message': str(error)})

    def test_check(self):
        cases = (
            (EXPORT.encode(), 0, ['Import: PK 1250.0 Hz, gain -2.5 dB, Q 1.41',
                                  'Skipped: Filter 2: the filter is switched off',
                                  'OK: 3 filter(s) can be imported']),
            (b'\xef\xbb\xbf' + GOOD.encode(), 0, ['Import: PK 100.0 Hz, gain -3.0 dB, Q 2.0',
                                                 'OK: 1 filter(s) can be imported']),
            (f'{GOOD}\nFilter 5 ON LS Fc 100 Hz Gain 5 dB Q 1'.encode(), 1,
             ['Refused: Line 2: looks like a filter but does not start with "Filter <n>:"']),
            (GOOD.encode().ljust(262144), 0, ['OK: 1 filter(s) can be imported']),
            (GOOD.encode().ljust(262145), 1, ['Refused: REW filter text is larger than 262144 bytes']),
            (f'{GOOD}\n{pk(gain="2", slot=2)}'.encode(), 1,
             ['Refused: Filter 2 (line 2): is a boost; the import is cut-only']),
            (b'Filter 7: ON \x1b[31mLS\x07 Fc', 1,
             ['Refused: Filter 7 (line 1): only peaking (PK) cuts can be imported']),
            (GOOD.encode() + b'\n\xff', 1, ['Refused: the file is not UTF-8 text']),
            (b'', 1, ['Refused: no enabled filters']))
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as temp:
            path = Path(temp) / 'rew.txt'
            for data, status, lines in cases:
                with self.subTest(data=data[:30], size=len(data)):
                    path.write_bytes(data)
                    done = self.command(temp, '--check', 'rew.txt')
                    self.assertEqual((done.returncode, done.stderr), (status, ''))
                    for line in lines:
                        self.assertIn(line, done.stdout.splitlines())
                    self.assertTrue(done.stdout.replace('\n', '').isprintable())
                    self.assertEqual('Import:' in done.stdout, status == 0)
                    self.assertEqual(path.read_bytes(), data)
                    self.assertEqual(os.listdir(temp), ['rew.txt'])
            for args in (('--check', 'missing.txt'), ('--check', '.'), ('--check',), (),
                         ('--check', 'rew.txt', 'extra'), ('--check', 'sub', 'rew.txt', 'out.json')):
                with self.subTest(args=args):
                    done = self.command(temp, *args)
                    self.assertEqual((done.returncode, done.stdout), (2, ''))
                    self.assertNotIn('Traceback', done.stderr)
                    self.assertEqual(os.listdir(temp), ['rew.txt'])


if __name__ == '__main__':
    unittest.main()
