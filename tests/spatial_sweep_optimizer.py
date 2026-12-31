"""The spatial sweep optimizer: parsers, aggregation, targets, biquads, cut-only search, safety, YAML and command.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/spatial_sweep_optimizer.py.
"""
import ast
import contextlib
import copy
import dataclasses
import functools
import io
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import spatial_sweep_optimizer as so

MODULE = ROOT / 'garage_audio/spatial_sweep_optimizer.py'
NAN, INF = math.nan, math.inf
NOT_NUMBERS = {'nan': NAN, 'inf': INF, 'minus_inf': -INF, 'true': True, 'false': False, 'text': '100', 'none': None,
               'list': [100.0], 'complex': 1j, 'huge_int': 10 ** 400}
STATUS = {'two-car-concrete': 'PASS', 'single-bay-drywall': 'PASS', 'detached-workshop-sub': 'PASS',
          'open-door-breezeway': 'PASS', 'nearfield-workbench': 'PASS', 'large-three-bay-shop': 'PASS',
          'single-mic-warning': 'WARN', 'unsafe-ported-fail': 'FAIL'}
GOOD, WARN, FAIL = 'two-car-concrete', 'single-mic-warning', 'unsafe-ported-fail'
# (mode Hz, ...), (null Hz, position) as built into the presets.
FEATURES = {'two-car-concrete': ((52, 104), (145, 'workbench')),
            'single-bay-drywall': ((63, 126), (220, 'bench_left')),
            'detached-workshop-sub': ((41, 82), (118, 'welding_table')),
            'open-door-breezeway': ((58,), (95, 'apron_edge')),
            'nearfield-workbench': ((180,), (410, 'soldering_station')),
            'large-three-bay-shop': ((36, 72, 108), (160, 'bay2_center')),
            'unsafe-ported-fail': ((45, 90), (130, 'door_side'))}
REPORT_KEYS = {'schema_version', 'kind', 'applied', 'live_sound_changed', 'ok', 'verdict', 'preset', 'reasons',
               'warnings', 'violations', 'settings', 'target', 'position_count', 'positions', 'metrics', 'anomalies',
               'filters', 'limiter_ceiling_dbfs', 'spectrum', 'camilladsp_yaml', 'safety_note'}
POSITION_KEYS = {'name', 'level_offset_db', 'rms_error_before_db', 'rms_error_after_db', 'worst_peak_before_db',
                 'worst_peak_after_db'}
GRID = so.log_grid()
SEARCH = so.optimize_cuts                   # the real one
REW = '* Freq(Hz) SPL(dB) Phase(degrees)\n'


def bell(freq, center, q, gain):
    return gain / (1 + (q * (freq / center - center / freq)) ** 2)


def sweep(name='spot', shape=lambda freq: 80.0, freqs=GRID):
    """A sweep whose level is a function of the frequency."""
    return so.Sweep(name, freqs, tuple(float(shape(freq)) for freq in freqs))


@functools.cache
def _preset(name, settings):
    return so.audit_preset(name, **dict(settings))


def preset(name, **settings):
    """The report of a preset, calculated once. Do not change it."""
    return _preset(name, tuple(sorted(settings.items())))


@functools.cache
def _search(freqs, errors, weights, settings):
    return tuple(SEARCH(freqs, errors, weights, *settings))


def remembered_search(freqs, errors, weights, *settings):
    """The real search, run once per input: many tests look at the same presets, and it is what takes the time."""
    return list(_search(tuple(freqs), tuple(errors), tuple(weights), settings))


def setUpModule():
    patch = mock.patch.object(so, 'optimize_cuts', remembered_search)
    patch.start()
    unittest.addModuleCleanup(patch.stop)


def cut(kind='Peaking', freq_hz=100.0, q=2.0, gain_db=-3.0):
    return so.CutFilter(kind, freq_hz, q, gain_db)


def level(item, freq, rate=48000):
    """The response of one filter in dB, from the complex transfer function."""
    coefficients = so.biquad_coefficients(item.kind, item.freq_hz, item.q, item.gain_db, rate)
    return 20 * math.log10(abs(so.transfer_function(coefficients, freq, rate)))


def read_yaml(text):
    """The small part of YAML that the snippet uses: (filters, pipeline lines)."""
    filters, pipeline, section, current = {}, [], None, None
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        assert '\t' not in line and line == line.rstrip(), line
        indent, body = len(line) - len(line.lstrip()), line.strip()
        if indent == 0:
            section = body
        elif section == 'pipeline:':
            pipeline.append(body)
        elif indent == 2:
            current = filters.setdefault(body.removesuffix(':'), {})
        elif body == 'parameters:':
            current['parameters'] = {}
        else:
            key, value = body.split(': ')
            with contextlib.suppress(ValueError):
                value = json.loads(value)
            (current if indent == 4 else current['parameters'])[key] = value
    return filters, pipeline


def cases(items):
    """Make one test for every item: a dict of name to value, or names that are their own values."""
    pairs = items.items() if isinstance(items, dict) else [(item, item) for item in items]

    def mark(function):
        function.cases = [(re.sub(r'\W+', '_', str(name)), value) for name, value in pairs]
        return function
    return mark


def expand(cls):
    for name, function in list(vars(cls).items()):
        for suffix, value in getattr(function, 'cases', ()):
            def test(self, function=function, value=value):
                function(self, value)
            full = f'{name}_{suffix}'
            assert full not in vars(cls), full
            test.__name__ = full
            setattr(cls, full, test)
        if hasattr(function, 'cases'):
            delattr(cls, name)
    return cls


class Case(unittest.TestCase):
    def refused(self, part, function, *args, error=None, **kwargs):
        with self.assertRaises(ValueError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, error or so.SpatialSweepError)
        self.assertIn(part, str(caught.exception))
        self.assertEqual(str(caught.exception), caught.exception.message)
        return caught.exception

    def folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)


@expand
class SweepTests(Case):
    def test_values(self):
        item = so.Sweep(' bench ', [100, 200], [80, 81.5], [0, -90])
        self.assertEqual((item.name, item.freqs_hz, item.spl_db, item.phase_deg),
                         ('bench', (100.0, 200.0), (80.0, 81.5), (0.0, -90.0)))

    @cases(NOT_NUMBERS)
    def test_bad_frequency(self, value):
        self.refused('freqs_hz[1]', so.Sweep, 'x', [100, value, 300], [80, 80, 80])

    @cases(NOT_NUMBERS)
    def test_bad_level(self, value):
        self.refused('spl_db[1]', so.Sweep, 'x', [100, 200, 300], [80, value, 80])

    @cases(NOT_NUMBERS)
    def test_bad_phase(self, value):
        self.refused('phase_deg[1]', so.Sweep, 'x', [100, 200, 300], [80, 80, 80], [0, value, 0])

    @cases({'equal': [100, 100], 'falling': [200, 100]})
    def test_not_rising(self, freqs):
        self.refused('freqs_hz[1] must be above', so.Sweep, 'x', freqs, [80, 80])

    @cases({'below': [9.99, 100], 'zero': [0, 100], 'negative': [-20, 100], 'above': [100, 30000.1]})
    def test_out_of_range(self, freqs):
        self.refused('10 to 30000 Hz', so.Sweep, 'x', freqs, [80, 80])

    def test_the_range_is_inclusive(self):
        self.assertEqual(so.Sweep('x', [10, 30000], [80, 80]).freqs_hz, (10.0, 30000.0))

    @cases({'none': [], 'one': [100]})
    def test_too_few_points(self, freqs):
        self.refused('must be a list of 2', so.Sweep, 'x', freqs, [80] * len(freqs))

    def test_lengths_differ(self):
        self.refused('same length', so.Sweep, 'x', [100, 200], [80, 80, 80])
        self.refused('same length', so.Sweep, 'x', [100, 200], [80, 80], [0, 0, 0])

    @cases({'empty': '', 'blank': '  ', 'number': 5, 'none': None})
    def test_bad_name(self, name):
        self.refused('name:', so.Sweep, name, [100, 200], [80, 80])

    def test_control_characters_and_long_names(self):
        self.assertEqual(so.Sweep('a\n\x1b[31mb', [100, 200], [80, 80]).name, 'a??[31mb')
        self.assertEqual(len(so.Sweep('a' * 500, [100, 200], [80, 80]).name), so.MAX_NAME)

    def test_frozen(self):
        with self.assertRaises(dataclasses.FrozenInstanceError):
            sweep().name = 'x'

    def test_round_trip(self):
        item = so.Sweep('bench', [100, 200], [80, 81], [0, 10])
        self.assertEqual(so.parse_sweeps(json.dumps(item.to_dict()), 'json'), [item])


@expand
class RewTests(Case):
    def parse(self, text):
        return so.parse_sweeps(text, 'rew', 'bench')[0]

    def test_with_phase(self):
        item = self.parse(REW + '20.0 71.5 -170.2\n21.0  72.5\t10\n')
        self.assertEqual((item.name, item.freqs_hz, item.spl_db, item.phase_deg),
                         ('bench', (20.0, 21.0), (71.5, 72.5), (-170.2, 10.0)))

    def test_without_phase(self):
        self.assertIsNone(self.parse('20 71\n21 72\n').phase_deg)

    def test_comments_anywhere(self):
        item = self.parse('* Measurement data\n# note\n\n20 71\n  * more\n   \n21 72\n# end')
        self.assertEqual(item.freqs_hz, (20.0, 21.0))

    @cases({'windows': '\r\n', 'unix': '\n', 'mac': '\r'})
    def test_line_ends(self, end):
        self.assertEqual(self.parse(end.join(['* x', '20 71', '21 72', ''])).spl_db, (71.0, 72.0))

    def test_byte_order_mark(self):
        self.assertEqual(self.parse('\ufeff* x\n20 71\n21 72').spl_db, (71.0, 72.0))

    def test_exponents(self):
        self.assertEqual(self.parse('2.0e1 7.1E+1\n21. .5').spl_db, (71.0, 0.5))

    @cases({'word': 'x 80', 'nan': '30 NaN', 'inf': '30 inf', 'overflow': '30 1e999', 'underscore': '3_0 80',
            'comma': '30,0 80', 'hex': '0x1E 80', 'other_digits': '\u0663\u0660 80'})
    def test_bad_number(self, line):
        self.refused('bench: line 2: must hold finite numbers', self.parse, f'20 71\n{line}\n')

    @cases({'one_column': '30', 'four_columns': '30 80 0 1', 'phase_appears': '30 80 5'})
    def test_bad_columns(self, line):
        self.refused('line 2: must hold freq_hz', self.parse, f'20 71\n{line}\n')

    def test_phase_that_ends(self):
        self.refused('line 2', self.parse, '20 71 5\n30 80\n')

    @cases({'empty': '', 'comments': '* a\n# b\n', 'one_point': '20 71\n'})
    def test_too_few(self, text):
        self.refused('needs at least 2 points', self.parse, text)

    @cases({'equal': '20 71\n20 72', 'falling': '20 71\n19 72'})
    def test_not_rising(self, text):
        self.refused('freqs_hz[1] must be above', self.parse, text)


@expand
class CsvTests(Case):
    def parse(self, text):
        return so.parse_sweeps(text, 'csv', 'bench')[0]

    def test_header(self):
        item = self.parse('freq_hz,spl_db,phase_deg\n20,71,5\n21,72,6\n')
        self.assertEqual((item.freqs_hz, item.spl_db, item.phase_deg), ((20.0, 21.0), (71.0, 72.0), (5.0, 6.0)))

    def test_order_and_other_columns(self):
        item = self.parse('note,SPL_dB,Freq_Hz\nfirst,71,20\n"a, b",72,21\n')
        self.assertEqual((item.freqs_hz, item.spl_db, item.phase_deg), ((20.0, 21.0), (71.0, 72.0), None))

    @cases(['frequency_hz,spl', 'Freq,dB', '"freq_hz","spl_db"', ' frequency , level_db ', 'hz,magnitude_db'])
    def test_header_names(self, header):
        self.assertEqual(self.parse(f'{header}\n20,71\n21,72\n').spl_db, (71.0, 72.0))

    @cases({'two': ('20,71\n21,72', None), 'three': ('20,71,5\n21,72,6', (5.0, 6.0))})
    def test_no_header(self, values):
        self.assertEqual(self.parse(values[0]).phase_deg, values[1])

    def test_comments(self):
        self.assertEqual(self.parse('# made up\n\nfreq_hz,spl_db\n20,71\n* x\n21,72\n').freqs_hz, (20.0, 21.0))

    @cases({'no_level': 'freq_hz,volume', 'no_frequency': 'x,spl_db', 'twice': 'freq_hz,spl_db,spl_db'})
    def test_bad_header(self, header):
        self.refused('the header must name one column', self.parse, f'{header}\n20,71,1\n')

    @cases({'word': '30,x', 'nan': '30,nan', 'inf': '30,-inf', 'empty': '30,', 'true': '30,True'})
    def test_bad_number(self, line):
        self.refused('line 3: must hold finite numbers', self.parse, f'freq_hz,spl_db\n20,71\n{line}\n')

    @cases({'short': '30', 'long': '30,80,1'})
    def test_bad_width(self, line):
        self.refused('line 2: must have 2 columns', self.parse, f'20,71\n{line}\n')

    @cases({'one': '20\n21', 'four': '20,71,0,0\n21,72,0,0'})
    def test_bad_width_without_header(self, text):
        self.refused('line 1', self.parse, text)

    @cases({'empty': '', 'only_header': 'freq_hz,spl_db\n', 'one_point': '20,71'})
    def test_too_few(self, text):
        self.refused('needs at least 2 points', self.parse, text)

    def test_not_rising(self):
        self.refused('must be above', self.parse, '20,71\n19,72')

    def test_oversized_cell(self):
        self.refused('is not valid CSV', self.parse, '20,71\n"' + '1' * 200000 + '",72')


@expand
class JsonTests(Case):
    ONE = {'name': 'bench', 'freqs_hz': [20, 21], 'spl_db': [71, 72]}

    def parse(self, data):
        return so.parse_sweeps(data if type(data) is str else json.dumps(data), 'json', 'file')

    @cases(['positions', 'sweeps'])
    def test_list(self, key):
        found = self.parse({key: [self.ONE, {**self.ONE, 'name': 'door', 'phase_deg': [1, 2]}]})
        self.assertEqual([item.name for item in found], ['bench', 'door'])
        self.assertEqual(found[1].phase_deg, (1.0, 2.0))

    def test_single(self):
        self.assertEqual(self.parse(self.ONE), [so.Sweep('bench', [20, 21], [71, 72])])

    def test_names_that_are_missing(self):
        one = {key: value for key, value in self.ONE.items() if key != 'name'}
        self.assertEqual(self.parse(one)[0].name, 'file')
        self.assertEqual([item.name for item in self.parse({'positions': [one, one]})], ['position_1', 'position_2'])

    def test_other_keys_are_ignored(self):
        self.assertEqual(len(self.parse({**self.ONE, 'note': 'made up'})), 1)

    @cases({'empty': '', 'cut_off': '{"positions": [', 'words': 'freq_hz', 'deep': '[' * 200000})
    def test_not_json(self, text):
        self.refused('file: is not valid JSON', self.parse, text)

    @cases({'list': [], 'number': 5, 'null': None, 'true': True})
    def test_not_an_object(self, data):
        self.refused('must be a JSON object', self.parse, json.dumps(data))

    @cases({'empty': [], 'object': {}, 'null': None, 'text': 'x'})
    def test_bad_list(self, value):
        self.refused('positions must be a list', self.parse, {'positions': value})

    def test_bad_entry(self):
        self.refused('positions[1]: must be an object', self.parse, {'positions': [self.ONE, 5]})

    @cases(['freqs_hz', 'spl_db'])
    def test_missing(self, key):
        entry = {name: value for name, value in self.ONE.items() if name != key}
        self.refused(f'positions[0]: {key} is missing', self.parse, {'positions': [entry]})

    def test_two_forms_at_once(self):
        self.refused('only one of', self.parse, {'positions': [self.ONE], 'sweeps': [self.ONE]})
        self.refused('only one of', self.parse, {**self.ONE, 'positions': [self.ONE]})

    @cases(['NaN', 'Infinity', '-Infinity', 'true', 'false', 'null', '"72"', '1e999'])
    def test_bad_number(self, value):
        self.refused('spl_db[1]', self.parse, f'{{"freqs_hz": [20, 21], "spl_db": [71, {value}]}}')

    @cases(['NaN', 'true'])
    def test_bad_frequency(self, value):
        self.refused('freqs_hz[1]', self.parse, f'{{"freqs_hz": [20, {value}], "spl_db": [71, 72]}}')

    def test_bad_name(self):
        self.refused('name:', self.parse, {**self.ONE, 'name': 5})

    def test_unknown_kind(self):
        self.refused('kind:', so.parse_sweeps, '', 'wav')

    def test_not_a_text(self):
        self.refused('must be a text', so.parse_sweeps, b'20 71', 'rew')


class FileTests(Case):
    def test_three_formats(self):
        folder = self.folder()
        (folder / 'a.TXT').write_text(REW + '20 71 0\n21 72 0\n')
        (folder / 'b.csv').write_text('20,71\n21,72\n')
        (folder / 'c.json').write_text(json.dumps({'positions': [JsonTests.ONE]}))
        (folder / 'readme.md').write_text('not a sweep')
        (folder / 'd.csv').mkdir()
        found = so.load_directory(folder)
        self.assertEqual([item.name for item in found], ['a', 'b', 'bench'])
        self.assertEqual({item.spl_db for item in found}, {(71.0, 72.0)})

    def test_names_become_unique(self):
        folder = self.folder()
        for name in ('x', 'y'):
            (folder / name).mkdir()
            (folder / name / 'bench.csv').write_text('20,71\n21,72\n')
        found = so.load_files([folder / 'x/bench.csv', folder / 'y/bench.csv', folder / 'x/bench.csv'])
        self.assertEqual([item.name for item in found], ['bench', 'bench-2', 'bench-3'])

    def test_a_degree_sign_in_latin_1(self):
        path = self.folder() / 'a.txt'
        path.write_bytes(b'* Phase (\xb0)\n20 71 0\n21 72 0\n')
        self.assertEqual(so.load_files([path])[0].spl_db, (71.0, 72.0))

    def test_an_ellipsis_in_windows_1252_ends_no_line(self):
        path = self.folder() / 'a.txt'
        path.write_bytes(b'* Note: bench\x85 door\r\n20 71\r\n21 72\r\n')
        self.assertEqual(so.load_files([path])[0].spl_db, (71.0, 72.0))

    def test_a_path_without_a_name_is_still_named(self):
        self.refused('.: must be a file', so.load_files, ['.'])
        with contextlib.chdir(self.folder()):
            error = self.refused('has no files of type', so.load_directory, '.')
        self.assertTrue(error.message.startswith('.: '), error.message)

    def test_missing(self):
        error = self.refused('none.csv: is not a file', so.load_files, [self.folder() / 'none.csv'])
        self.assertEqual(error.code, 'file_unreadable')

    def test_a_directory_as_file(self):
        folder = self.folder() / 'x.csv'
        folder.mkdir()
        self.refused('is not a file', so.load_files, [folder])

    def test_unknown_suffix(self):
        self.refused('must be a file of type .json, .csv, .txt', so.load_files, ['sweep.mdat'])

    def test_null_byte_in_a_path(self):
        self.refused('', so.load_files, ['a\0b.csv'])

    def test_too_large(self):
        path = self.folder() / 'a.csv'
        path.write_text('20,71\n21,72\n')
        with mock.patch.object(so, 'MAX_FILE_BYTES', 5):
            self.refused('is larger than 5 bytes', so.load_files, [path])

    def test_empty_directory(self):
        self.refused('has no files of type', so.load_directory, self.folder())

    def test_missing_directory(self):
        self.refused('is not a readable directory', so.load_directory, self.folder() / 'none')

    def test_an_error_names_the_file(self):
        path = self.folder() / 'bad.txt'
        path.write_text('20 71\nx y\n')
        self.refused('bad: line 2', so.load_files, [path])


@expand
class GridTests(Case):
    def test_default(self):
        self.assertEqual((len(GRID), GRID[0]), (240, 20.0))
        self.assertLessEqual(GRID[-1], 20000)
        self.assertGreater(GRID[-1] * 2 ** (1 / 24), 20000)

    @cases([6, 12, 24, 48, 96])
    def test_spacing(self, points):
        grid = so.log_grid(points_per_octave=points)
        self.assertAlmostEqual(grid[points], 40.0)
        for first, second in zip(grid, grid[1:]):
            self.assertAlmostEqual(math.log2(second / first), 1 / points)

    def test_the_end_belongs_to_it(self):
        self.assertEqual(so.log_grid(100, 400, 6)[-1], 400.0)
        self.assertEqual(len(so.log_grid(100, 400, 6)), 13)

    @cases({'zero': 0, 'five': 5, 'too_many': 97, 'float': 24.0, 'true': True, 'text': '24', 'none': None})
    def test_bad_points(self, value):
        self.refused('points_per_octave:', so.log_grid, points_per_octave=value)

    @cases({'reversed': (200, 100), 'narrow': (100, 150), 'nan': (NAN, 100), 'low': (1, 100)})
    def test_bad_ends(self, ends):
        self.refused('grid:', so.log_grid, *ends)


class ResampleTests(Case):
    def test_original_points(self):
        item = so.Sweep('x', [20, 50, 400, 20000], [70, 75, 60, 80])
        for got, wanted in zip(so.resample(item, item.freqs_hz), item.spl_db):
            self.assertAlmostEqual(got, wanted)

    def test_middle_on_a_log_scale(self):
        self.assertAlmostEqual(so.resample(so.Sweep('x', [100, 400], [70, 80]), [200])[0], 75.0)

    def test_a_slope_stays_a_slope(self):
        item = sweep(shape=lambda freq: 80 - 3 * math.log2(freq / 1000), freqs=(20.0, 33.0, 700.0, 20000.0))
        for freq, got in zip(GRID, so.resample(item, GRID)):
            self.assertAlmostEqual(got, 80 - 3 * math.log2(freq / 1000))

    def test_a_smooth_curve_from_a_finer_grid(self):
        def shape(freq):
            return 80 + bell(freq, 52, 5, 10)
        rows = so.resample(sweep(shape=shape, freqs=so.log_grid(points_per_octave=96)), GRID)
        self.assertLess(max(abs(got - shape(freq)) for freq, got in zip(GRID, rows)), 0.05)

    def test_nothing_is_extrapolated(self):
        item = so.Sweep('bench', [100, 400], [70, 80])
        self.refused('bench: does not cover 99 Hz', so.resample, item, [99])
        self.refused('bench: does not cover 401 Hz', so.resample, item, [401])


class AlignmentTests(Case):
    def test_offsets(self):
        rows = [[80.0] * len(GRID), [77.0] * len(GRID), [86.0] * len(GRID)]
        for got, wanted in zip(so.level_offsets(rows, GRID), (1.0, 4.0, -5.0)):
            self.assertAlmostEqual(got, wanted)

    def test_only_the_reference_band_counts(self):
        row = [80.0 if 300 <= freq <= 2000 else 120.0 for freq in GRID]
        self.assertEqual(so.level_offsets([row, [80.0] * len(GRID)], GRID), [0.0, 0.0])

    def test_the_median_ignores_a_null(self):
        row = [50.0 if 400 <= freq <= 500 else 80.0 for freq in GRID]
        self.assertEqual(so.level_offsets([row, [80.0] * len(GRID)], GRID), [0.0, 0.0])

    def test_another_band(self):
        row = [90.0 if freq < 100 else 80.0 for freq in GRID]
        self.assertEqual(so.level_offsets([row, [80.0] * len(GRID)], GRID, (20, 90)), [-5.0, 5.0])

    def test_empty_band(self):
        self.refused('reference_band_hz', so.level_offsets, [[80.0]], [100.0])

    def test_distance_does_not_change_the_result(self):
        sweeps = so.preset_sweeps(GOOD)
        moved = [dataclasses.replace(item, spl_db=tuple(value + 7 * index for value in item.spl_db))
                 for index, item in enumerate(sweeps)]
        first, second = (so.optimize_spatial_sweeps(item, target='harman_warm') for item in (sweeps, moved))
        self.assertEqual(first['filters'], second['filters'])
        self.assertAlmostEqual(first['metrics']['rms_error_db']['after'], second['metrics']['rms_error_db']['after'])
        change = [old['level_offset_db'] - new['level_offset_db']
                  for old, new in zip(first['positions'], second['positions'])]
        for got, wanted in zip(change, (-10.5, -3.5, 3.5, 10.5)):
            self.assertAlmostEqual(got, wanted, 3)

    def test_offsets_add_up_to_nothing(self):
        for name in STATUS:
            self.assertAlmostEqual(sum(item['level_offset_db'] for item in preset(name)['positions']), 0, 3)


@expand
class AggregationTests(Case):
    @cases({'one': ((80.0,), 80.0), 'equal': ((80.0, 80.0, 80.0), 80.0),
            'ten_db': ((80.0, 90.0), 80 + 10 * math.log10(5.5)), 'half': ((80.0, -200.0), 80 - 10 * math.log10(2)),
            'three': ((0.0, 10.0, 20.0), 10 * math.log10(37)), 'loud': ((5000.0, 5000.0), 5000.0)})
    def test_power_average(self, values):
        self.assertAlmostEqual(so.power_average(values[0]), values[1])

    def test_power_average_is_the_formula(self):
        rows = [71.3, 80.2, 66.6, 79.9]
        self.assertAlmostEqual(so.power_average(rows), 10 * math.log10(sum(10 ** (item / 10) for item in rows) / 4))

    @cases({'one': ((80.0,), 0.0), 'equal': ((80.0, 80.0), 0.0), 'pair': ((78.0, 82.0), 2.0),
            'four': ((0.0, 0.0, 0.0, -12.0), 12 * math.sqrt(3) / 4), 'known': ((2, 4, 4, 4, 5, 5, 7, 9), 2.0)})
    def test_sigma(self, values):
        self.assertAlmostEqual(so.spatial_sigma(values[0]), values[1])

    @cases({'none': (0, 1.0), 'reference': (3, 0.5), 'double': (6, 0.2), 'triple': (9, 0.1), 'half': (1.5, 0.8)})
    def test_coherence(self, values):
        self.assertAlmostEqual(so.modal_coherence(values[0]), values[1])

    def test_coherence_falls(self):
        found = [so.modal_coherence(sigma / 10) for sigma in range(300)]
        self.assertEqual(found, sorted(found, reverse=True))
        self.assertTrue(all(0 < item <= 1 for item in found))

    def test_coherence_with_another_reference(self):
        self.assertAlmostEqual(so.modal_coherence(2, 2), 0.5)

    @cases({'nan': NAN, 'negative': -1, 'true': True})
    def test_bad_sigma(self, value):
        self.refused('sigma_db:', so.modal_coherence, value)

    def test_the_spectrum_holds_the_aggregation(self):
        rows = [so.resample(item, GRID) for item in so.preset_sweeps(GOOD)]
        offsets = so.level_offsets(rows, GRID)
        for index, item in enumerate(preset(GOOD)['spectrum']):
            levels = [row[index] + offset for row, offset in zip(rows, offsets)]
            self.assertAlmostEqual(item['average_db'], so.power_average(levels), 3)
            self.assertAlmostEqual(item['sigma_db'], statistics.pstdev(levels), 3)
            self.assertAlmostEqual(item['coherence'], so.modal_coherence(statistics.pstdev(levels)), 3)
            self.assertAlmostEqual(item['predicted_db'], item['average_db'] + item['eq_db'], 3)

    def test_one_position_is_not_trusted(self):
        report = preset(WARN)
        self.assertEqual({(item['sigma_db'], item['coherence']) for item in report['spectrum']}, {(0.0, 0.5)})


@expand
class TargetTests(Case):
    @cases(list(so.TARGETS))
    def test_zero_at_1_khz(self, name):
        self.assertEqual(so.target_shape_db(name, 1000), 0.0)
        self.assertEqual(so.target_shape_db(name, 1000, -2.0), 0.0)

    @cases(list(so.TARGETS))
    def test_smooth_and_small(self, name):
        found = [so.target_shape_db(name, freq) for freq in GRID]
        self.assertLess(max(map(abs, found)), 3.5)
        self.assertLess(max(abs(a - b) for a, b in zip(found, found[1:])), 0.1)

    def test_flat(self):
        self.assertEqual({so.target_shape_db('flat', freq) for freq in GRID}, {0.0})

    def test_harman_warm(self):
        found = [so.target_shape_db('harman_warm', freq) for freq in GRID]
        self.assertEqual(found, sorted(found, reverse=True))
        self.assertAlmostEqual(found[0], 3.0, delta=0.3)
        self.assertAlmostEqual(found[-1], -2.0, delta=0.4)
        self.assertAlmostEqual((found[-1] - found[0]) / math.log2(1000), -0.5, delta=0.05)

    def test_workshop_bright(self):
        found = {freq: so.target_shape_db('workshop_bright', freq) for freq in (30, 300, 3000, 15000)}
        self.assertEqual(max(found, key=found.get), 3000)
        self.assertLess(found[30], found[300])

    def test_nearfield_bench(self):
        self.assertLess(so.target_shape_db('nearfield_bench', 30), -0.5)
        self.assertAlmostEqual(so.target_shape_db('nearfield_bench', 7900), 0.0, delta=0.01)
        self.assertAlmostEqual(so.target_shape_db('nearfield_bench', 16000), -1.5, delta=0.01)

    @cases([-3.0, -1.0, -0.5, 0.5, 2.0])
    def test_tilt(self, tilt):
        self.assertAlmostEqual(so.target_shape_db('flat', 2000, tilt), tilt)
        self.assertAlmostEqual(so.target_shape_db('flat', 250, tilt), -2 * tilt)

    def test_the_tilt_is_added(self):
        self.assertAlmostEqual(so.target_shape_db('harman_warm', 4000, -1.0),
                               so.target_shape_db('harman_warm', 4000) - 2)

    @cases({'low': -3.01, 'high': 2.01, 'nan': NAN, 'true': True, 'none': None, 'text': '1'})
    def test_bad_tilt(self, value):
        self.refused('tilt_db_per_oct:', so.target_shape_db, 'flat', 100, value)

    @cases({'unknown': 'house', 'none': None, 'list': ['flat'], 'case': 'Flat', 'empty': ''})
    def test_bad_target(self, value):
        self.refused('target:', so.target_shape_db, value, 100)

    def test_anchor(self):
        self.assertAlmostEqual(so.anchor_db([80, 82, 90], [0, 0, 0]), 81.5)
        self.assertAlmostEqual(so.anchor_db([83, 82, 81], [3, 2, 1]), 79.5)

    def test_the_anchor_ignores_a_deep_dip(self):
        self.assertAlmostEqual(so.anchor_db([80] * 9 + [20], [0] * 10), 79.5)

    @cases(list(so.TARGETS))
    def test_no_target_needs_a_boost(self, name):
        for tilt in (-3.0, 0.0, 2.0):
            report = preset('single-bay-drywall', target=name, tilt_db_per_oct=tilt)
            self.assertTrue(all(item['gain_db'] < 0 for item in report['filters']), report['filters'])
            self.assertLessEqual(max(item['eq_db'] for item in report['spectrum']), 0)
            errors = [item['average_db'] - item['target_db'] for item in report['spectrum']
                      if 25 <= item['freq_hz'] <= 16000]
            self.assertAlmostEqual(statistics.median(errors), so.ANCHOR_HEADROOM_DB, 3)

    def test_a_response_like_the_target_needs_nothing(self):
        for name in so.TARGETS:
            item = sweep(shape=lambda freq: 80 + so.target_shape_db(name, freq))
            report = so.optimize_spatial_sweeps([item, dataclasses.replace(item, name='b')], target=name)
            self.assertEqual((report['filters'], report['anomalies']), ([], []))
            self.assertIn('NO_EQ_NEEDED', [entry['code'] for entry in report['reasons']])


@expand
class BiquadTests(Case):
    """Against properties of the cookbook filters that follow from their definition."""

    SETUPS = {f'{rate}_{freq}_{gain}': (rate, freq, gain)
              for rate in (48000, 96000) for freq in (52.0, 1000.0, 9000.0) for gain in (-3.0, -12.0)}

    @cases(SETUPS)
    def test_peaking(self, values):
        rate, freq, gain = values
        for q in (0.7, 4.0, 12.0):
            item = cut('Peaking', freq, q, gain)
            self.assertAlmostEqual(level(item, freq, rate), gain, 6)
            self.assertAlmostEqual(level(item, 0, rate), 0, 6)
            self.assertAlmostEqual(level(item, rate / 2, rate), 0, 6)

    @cases(SETUPS)
    def test_peaking_bandwidth_and_symmetry(self, values):
        """Half of the dB is reached at two frequencies that are f/Q apart on the warped scale tan(w / 2)."""
        rate, freq, gain = values
        for q in (0.7, 4.0, 12.0):
            center = math.tan(math.pi * freq / rate)
            upper = center * (1 / (2 * q) + math.sqrt(1 + 1 / (4 * q * q)))
            for warped in (upper, center * center / upper):
                edge = math.atan(warped) * rate / math.pi
                self.assertAlmostEqual(level(cut('Peaking', freq, q, gain), edge, rate), gain / 2, 5)

    @cases(SETUPS)
    def test_low_shelf(self, values):
        rate, freq, gain = values
        item = cut('LowShelf', freq, 0.7, gain)
        for at, wanted in ((0, gain), (freq, gain / 2), (rate / 2, 0)):
            self.assertAlmostEqual(level(item, at, rate), wanted, 5)

    @cases(SETUPS)
    def test_high_shelf(self, values):
        rate, freq, gain = values
        item = cut('HighShelf', freq, 0.7, gain)
        for at, wanted in ((0, 0), (freq, gain / 2), (rate / 2, gain)):
            self.assertAlmostEqual(level(item, at, rate), wanted, 5)

    @cases(list(so.KINDS))
    def test_a_cut_never_rises_above_zero(self, kind):
        for rate in so.SAMPLE_RATES:
            for freq in (25.0, 500.0, 16000.0):
                for gain in (-0.5, -6.0, -18.0):
                    found = so.filter_response_db([cut(kind, freq, 0.7, gain)], GRID, rate)
                    self.assertLess(max(found), 1e-6)
                    self.assertGreater(min(found), gain - 1e-6)

    @cases(list(so.KINDS))
    def test_poles_are_inside_the_unit_circle(self, kind):
        for freq in (25.0, 16000.0):
            _, _, _, a1, a2 = so.biquad_coefficients(kind, freq, 0.7, -18.0)
            self.assertLess(abs(a2), 1)
            self.assertLess(abs(a1), 1 + a2)

    def test_no_gain_is_no_filter(self):
        for kind in so.KINDS:
            self.assertAlmostEqual(abs(so.transfer_function(so.biquad_coefficients(kind, 100, 0.7, 0), 90)), 1)

    def test_the_transfer_function_is_complex(self):
        value = so.transfer_function((1, 0, 0, -0.5, 0), 12000)
        self.assertAlmostEqual(value, 1 / (1 - 0.5 * -1j))

    def test_cookbook_coefficients(self):
        """Worked out by hand for w = 90 degrees, Q = 1 and A = 0.5."""
        gain = 40 * math.log10(0.5)
        found = so.biquad_coefficients('Peaking', 12000, 1.0, gain)
        for got, wanted in zip(found, (1.25 / 2, 0, 0.75 / 2, 0, 0)):
            self.assertAlmostEqual(got, wanted)

    def test_filters_add_up(self):
        items = [cut(), cut('LowShelf', 80.0, 0.7, -2.0)]
        for freq, got in zip(GRID, so.filter_response_db(items, GRID)):
            self.assertAlmostEqual(got, sum(level(item, freq) for item in items))

    def test_no_filters(self):
        self.assertEqual(so.filter_response_db([], [100, 200]), [0.0, 0.0])

    def test_unknown_kind(self):
        self.refused('kind:', so.biquad_coefficients, 'Notch', 100, 1, -3)


@expand
class CutOnlyTests(Case):
    def unsafe(self, part, item):
        error = self.refused(part, so.assert_cut_only, [cut(), item], error=so.SpatialSweepSafetyError)
        self.assertIn('filters[1]', error.message)
        self.assertEqual(error.code, 'unsafe_filter')

    def test_safe(self):
        items = [cut(), cut(gain_db=0.0), cut(gain_db=-18.0), cut(q=12.0), cut('LowShelf', q=0.7)]
        self.assertIs(so.assert_cut_only(items), items)
        self.assertEqual(so.assert_cut_only([]), [])

    @cases({'tiny': 1e-9, 'small': 0.1, 'large': 12.0, 'integer': 3, 'too_deep': -18.1, **NOT_NUMBERS})
    def test_gain(self, value):
        self.unsafe('gain_db', cut(gain_db=value))

    @cases({'low': 0.69, 'high': 12.1, 'zero': 0, 'negative': -1.0, **NOT_NUMBERS})
    def test_q(self, value):
        self.unsafe('q must', cut(q=value))

    @cases({'low': 24.9, 'high': 16001.0, **NOT_NUMBERS})
    def test_frequency(self, value):
        self.unsafe('freq_hz', cut(freq_hz=value))

    @cases(['LowShelf', 'HighShelf'])
    def test_a_steep_shelf_would_rise_above_zero(self, kind):
        self.assertGreater(max(level(cut(kind, 1000.0, 2.0, -12.0), freq) for freq in GRID), 0.5)
        self.unsafe('q must', cut(kind, q=1.0))

    @cases({'unknown': 'Notch', 'camilladsp': 'Lowshelf', 'none': None, 'list': []})
    def test_kind(self, value):
        self.unsafe('kind', cut(kind=value))

    @cases({'dict': {'gain_db': -3.0}, 'none': None, 'tuple': ('Peaking', 100.0, 2.0, -3.0)})
    def test_not_a_filter(self, value):
        self.unsafe('must be a CutFilter', value)

    def test_every_way_out_is_guarded(self):
        for function in (so.camilladsp_yaml, lambda items: so.filter_response_db(items, [100])):
            self.refused('gain_db', function, [cut(gain_db=0.1)], error=so.SpatialSweepSafetyError)

    def test_an_iterator_is_refused(self):
        """The check would use it up, and what comes after would see no filters."""
        for function in (so.assert_cut_only, so.camilladsp_yaml, lambda items: so.filter_response_db(items, [100])):
            self.refused('filters: must be a list', function, iter([cut()]), error=so.SpatialSweepSafetyError)

    @cases([-12.0, -6, -0.1])
    def test_limiter(self, value):
        self.assertEqual(so.assert_limiter_ceiling(value), value)

    @cases({'zero': 0.0, 'positive': 1.0, 'near': -0.09, 'low': -12.01, **NOT_NUMBERS})
    def test_bad_limiter(self, value):
        self.refused('limiter_ceiling_dbfs', so.assert_limiter_ceiling, value, error=so.SpatialSweepSafetyError)
        self.refused('limiter_ceiling_dbfs', so.camilladsp_yaml, [], value, error=so.SpatialSweepSafetyError)
        self.refused('limiter_ceiling_dbfs', so.Settings, limiter_ceiling_dbfs=value)


@expand
class OptimizerTests(Case):
    ONES = [1.0] * len(GRID)

    def cuts(self, shape, weights=None, **settings):
        errors = [shape(freq) for freq in GRID]
        filters = SEARCH(GRID, errors, weights or self.ONES, **settings)
        after = [error + change for error, change in zip(errors, so.filter_response_db(
            filters, GRID, settings.get('sample_rate', 48000)))]
        return filters, errors, after

    def rms(self, values):
        return math.sqrt(statistics.fmean(value * value for value in values))

    @cases([31.5, 52.0, 104.0, 500.0, 4000.0, 12000.0])
    def test_finds_one_mode(self, freq):
        filters, errors, after = self.cuts(lambda f: -level(cut('Peaking', freq, 4.0, -9.0), f))
        main = min(filters, key=lambda item: item.gain_db)
        self.assertAlmostEqual(math.log2(main.freq_hz / freq), 0, delta=0.05)
        self.assertAlmostEqual(main.gain_db, -9, delta=1)
        self.assertLess(self.rms(after), 0.25 * self.rms(errors))
        self.assertLess(max(after), 1.0)

    @cases(so.SAMPLE_RATES)
    def test_two_modes(self, rate):
        filters, _, after = self.cuts(lambda f: bell(f, 52, 5, 10) + bell(f, 104, 6, 7), sample_rate=rate)
        for freq in (52, 104):
            self.assertTrue(any(abs(math.log2(item.freq_hz / freq)) < 0.05 for item in filters))
        self.assertLess(max(after), 1.5)

    def test_a_dip_gets_no_filter(self):
        self.assertEqual(self.cuts(lambda f: -bell(f, 145, 4, 15))[0], [])

    def test_all_below_the_target(self):
        self.assertEqual(self.cuts(lambda f: -3.0)[0], [])

    def test_silence(self):
        self.assertEqual(self.cuts(lambda f: 0.0)[0], [])

    def test_a_low_weight_means_a_smaller_or_later_cut(self):
        def shape(f):
            return bell(f, 52, 5, 8) + bell(f, 400, 5, 8)
        weights = [0.1 if freq > 150 else 1.0 for freq in GRID]
        filters = self.cuts(shape, weights, max_bands=1)[0]
        self.assertAlmostEqual(math.log2(filters[0].freq_hz / 52), 0, delta=0.05)

    def test_no_weight_no_cut(self):
        self.assertEqual(self.cuts(lambda f: bell(f, 52, 5, 8), [0.0] * len(GRID))[0], [])

    @cases([1, 2, 3, 5, 12])
    def test_max_bands(self, count):
        def shape(f):
            return sum(bell(f, center, 8, 8) for center in (40, 90, 200, 450, 1000, 2200, 5000, 11000))
        filters, errors, after = self.cuts(shape, max_bands=count)
        self.assertLessEqual(len(filters), count)
        self.assertGreaterEqual(len(filters), min(count, 8))
        self.assertLess(self.rms(after), self.rms(errors))

    @cases([-0.5, -0.55, -3.0, -3.16, -6.0, -17.96, -18.0])
    def test_max_cut(self, limit):
        filters = self.cuts(lambda f: bell(f, 52, 5, 17), max_cut_db=limit)[0]
        self.assertTrue(filters)
        self.assertGreaterEqual(min(item.gain_db for item in filters), limit)

    def test_shelves(self):
        for kind, freq in (('LowShelf', 100.0), ('HighShelf', 5000.0)):
            filters, _, after = self.cuts(lambda f: -level(cut(kind, freq, 0.7, -6.0), f))
            self.assertIn(kind, {item.kind for item in filters})
            self.assertLess(self.rms(after), 0.5)

    def test_a_high_threshold_stops_the_search(self):
        def shape(f):
            return bell(f, 52, 5, 10) + bell(f, 300, 8, 3)
        few, many = (self.cuts(shape, min_improvement_db=value)[0] for value in (0.5, 0.01))
        self.assertLess(len(few), len(many))

    def test_every_filter_is_worth_it(self):
        """Without any one filter the plain error is larger, so none is there for nothing."""
        for name in STATUS:
            report = preset(name)
            band = [item for item in report['spectrum'] if 25 <= item['freq_hz'] <= 16000]
            freqs, errors = [item['freq_hz'] for item in band], [i['average_db'] - i['target_db'] for i in band]
            items = [so.CutFilter(**item) for item in report['filters']]

            def rest(chosen):
                return self.rms([a + b for a, b in zip(errors, so.filter_response_db(chosen, freqs))])
            for index in range(len(items)):
                self.assertLess(rest(items), rest(items[:index] + items[index + 1:]), (name, index))

    def test_same_input_same_output(self):
        first, second = (self.cuts(lambda f: bell(f, 52, 5, 10))[0] for _ in range(2))
        self.assertEqual(first, second)

    def test_the_input_is_not_changed(self):
        errors = [bell(freq, 52, 5, 10) for freq in GRID]
        before = list(errors)
        SEARCH(GRID, errors, self.ONES)
        self.assertEqual(errors, before)

    @cases({'bands_0': {'max_bands': 0}, 'bands_13': {'max_bands': 13}, 'bands_float': {'max_bands': 2.0},
            'bands_true': {'max_bands': True}, 'cut_positive': {'max_cut_db': 3.0}, 'cut_zero': {'max_cut_db': 0.0},
            'cut_deep': {'max_cut_db': -18.1}, 'cut_nan': {'max_cut_db': NAN}, 'rate': {'sample_rate': 44100},
            'rate_float': {'sample_rate': 48000.0}, 'gain': {'min_improvement_db': 0.0}})
    def test_bad_settings(self, values):
        self.refused(next(iter(values)), SEARCH, GRID, self.ONES, self.ONES, **values)


@expand
class AnomalyTests(Case):
    def report(self, *shapes, **settings):
        return so.optimize_spatial_sweeps([sweep(f'spot{index}', shape) for index, shape in enumerate(shapes)],
                                          **settings)

    def near(self, report, freq):
        return [item for item in report['anomalies'] if abs(math.log2(item['freq_hz'] / freq)) < 0.08]

    def test_mode(self):
        item, = self.near(self.report(*[lambda f: 80 + bell(f, 52, 5, 9)] * 3), 52)
        self.assertEqual((item['kind'], item['action'], item['coherence'], item['spatially_verified']),
                         ('GLOBAL_ROOM_MODE', 'CUT_FIRST', 1.0, True))
        self.assertEqual(item['positions'], ['spot0', 'spot1', 'spot2'])
        self.assertAlmostEqual(item['deviation_db'], 9.5, delta=0.1)

    def test_null_in_one_spot(self):
        report = self.report(lambda f: 80 - bell(f, 145, 5, 14), *[lambda f: 80] * 3)
        item, = report['anomalies']
        self.assertEqual((item['kind'], item['action'], item['positions']),
                         ('LOCALIZED_SBIR_NULL', 'DO_NOT_BOOST', ['spot0']))
        self.assertLess(item['coherence'], 0.5)
        self.assertLess(item['deviation_db'], -13)
        self.assertEqual(report['filters'], [])

    def test_dip_everywhere(self):
        item, = self.report(*[lambda f: 80 - bell(f, 145, 5, 14)] * 3)['anomalies']
        self.assertEqual((item['kind'], item['action'], len(item['positions'])),
                         ('GLOBAL_DIP_DO_NOT_BOOST', 'DO_NOT_BOOST', 3))

    def test_wide_excess(self):
        item, = self.near(self.report(*[lambda f: 80 + bell(f, 200, 0.7, 6)] * 3), 200)
        self.assertEqual((item['kind'], item['action']), ('BROAD_EXCESS', 'CUT'))
        self.assertGreater(item['bandwidth_octaves'], 1)

    def test_a_peak_above_500_hz_is_no_room_mode(self):
        item, = self.near(self.report(*[lambda f: 80 + bell(f, 2000, 4, 6)] * 3), 2000)
        self.assertEqual((item['kind'], item['action']), ('BROAD_EXCESS', 'CUT'))

    def test_a_peak_in_one_spot_is_not_global(self):
        report = self.report(lambda f: 80 + bell(f, 90, 5, 14), *[lambda f: 80] * 3)
        item, = self.near(report, 90)
        self.assertEqual((item['kind'], item['action'], item['positions']),
                         ('BROAD_EXCESS', 'CUT_WITH_CARE', ['spot0']))

    def test_a_local_peak_is_cut_less_than_a_global_one(self):
        def shape(f):
            return 80 + bell(f, 90, 5, 9)
        shared = self.report(shape, shape, shape, shape)
        average = max(item['average_db'] for item in shared['spectrum'])
        local = self.report(lambda f: 80 + bell(f, 90, 5, 15.0), *[lambda f: 80] * 3)

        def depth(report):
            peak = max(item['average_db'] - item['target_db'] for item in report['spectrum'])
            return -min(item['eq_db'] for item in report['spectrum']) / peak
        self.assertGreater(average, 88)
        self.assertLess(depth(local), depth(shared))

    @cases({'small': 1.9, 'large': 2.3})
    def test_peak_threshold(self, gain):
        """The target lies 0.5 dB below the median."""
        found = self.near(self.report(*[lambda f: 80 + bell(f, 63.5, 6, gain)] * 2), 63.5)
        self.assertEqual(len(found), int(gain > 2))

    def test_dip_threshold(self):
        for gain, count in ((4.2, 0), (4.9, 1)):
            self.assertEqual(len(self.report(*[lambda f: 80 - bell(f, 63.5, 6, gain)] * 2)['anomalies']), count)

    def test_one_position_proves_nothing(self):
        report = self.report(lambda f: 80 + bell(f, 52, 5, 9) - bell(f, 145, 5, 14))
        self.assertEqual([item['kind'] for item in report['anomalies']], ['BROAD_EXCESS', 'GLOBAL_DIP_DO_NOT_BOOST'])
        for item in report['anomalies']:
            self.assertFalse(item['spatially_verified'])
            self.assertIn('not verified', item['message'])

    def test_a_level_plateau_is_one_anomaly(self):
        self.assertEqual(len(self.report(*[lambda f: 86 if 50 <= f <= 80 else 80] * 2)['anomalies']), 1)

    @cases(FEATURES)
    def test_preset_modes(self, values):
        name = next(key for key, value in FEATURES.items() if value == values)
        for freq in values[0]:
            item, = self.near(preset(name), freq)
            self.assertEqual((item['kind'], item['spatially_verified']), ('GLOBAL_ROOM_MODE', True))
            self.assertGreater(item['coherence'], 0.8)

    @cases(FEATURES)
    def test_preset_null_is_never_boosted(self, values):
        name, (freq, spot) = next(key for key, value in FEATURES.items() if value == values), values[1]
        report = preset(name)
        item, = self.near(report, freq)
        self.assertEqual((item['kind'], item['action'], item['positions']),
                         ('LOCALIZED_SBIR_NULL', 'DO_NOT_BOOST', [spot]))
        around = [entry['eq_db'] for entry in report['spectrum'] if abs(math.log2(entry['freq_hz'] / freq)) < 0.3]
        self.assertLessEqual(max(around), 0)

    def test_every_dip_says_do_not_boost(self):
        for name in STATUS:
            for item in preset(name)['anomalies']:
                self.assertEqual(item['deviation_db'] < 0, item['action'] == 'DO_NOT_BOOST')

    def test_breezeway_slap(self):
        item, = self.near(preset('open-door-breezeway'), 2050)
        self.assertEqual(item['kind'], 'BROAD_EXCESS')


@expand
class SafetyTests(Case):
    def judge(self, **settings):
        return {item.code: item.severity for item in so.judge_safety(so.Settings(**settings))}

    def test_nothing_given(self):
        self.assertEqual(self.judge(), {'PLAY_CAP_OK': 'PASS'})

    @cases({'799_9': (799.9, 'TWEETER_HPF_TOO_LOW'), '800': (800.0, 'TWEETER_HPF_OK'),
            '2500': (2500, 'TWEETER_HPF_OK'), '100': (100.0, 'TWEETER_HPF_TOO_LOW')})
    def test_tweeter(self, values):
        self.assertEqual(self.judge(tweeter_hpf_hz=values[0])[values[1]], 'FAIL' if 'LOW' in values[1] else 'PASS')

    @cases({'at_the_limit': (24.0, 32.0, 'SUBSONIC_OK', 'PASS'), 'below': (23.9, 32.0, 'SUBSONIC_TOO_LOW', 'FAIL'),
            'above': (30.0, 32.0, 'SUBSONIC_OK', 'PASS'), 'rounding': (0.75 * 33.3, 33.3, 'SUBSONIC_OK', 'PASS'),
            'no_tuning': (25.0, None, 'SUBSONIC_UNVERIFIED', 'WARN'),
            'no_filter': (None, 32.0, 'SUBSONIC_MISSING', 'FAIL'), 'nothing': (None, None, 'SUBSONIC_MISSING', 'FAIL')})
    def test_ported(self, values):
        corner, tuning, code, severity = values
        found = self.judge(enclosure='ported', subsonic_hpf_hz=corner, port_fb_hz=tuning)
        self.assertEqual(found, {code: severity, 'PLAY_CAP_OK': 'PASS'})

    def test_sealed_needs_no_high_pass(self):
        self.assertEqual(self.judge(enclosure='sealed'), {'PLAY_CAP_OK': 'PASS'})

    @cases({'1': (1, True), '240': (240.0, True), '240_1': (240.1, False), '600': (600, False)})
    def test_play_cap(self, values):
        found = self.judge(play_cap_minutes=values[0])
        self.assertEqual(found, {'PLAY_CAP_OK': 'PASS'} if values[1] else {'PLAY_CAP_EXCEEDED': 'FAIL'})

    @cases([None, 'sealed'])
    def test_a_tuning_needs_a_ported_box(self, enclosure):
        self.refused('port_fb_hz:', so.Settings, enclosure=enclosure, port_fb_hz=32.0)

    @cases(sorted(set(so.LIMITS)))
    def test_numbers(self, name):
        low, high, _ = so.LIMITS[name]
        box = {'enclosure': 'ported'} if name == 'port_fb_hz' else {}
        for value in (low, high):
            self.assertEqual(getattr(so.Settings(**{name: value}, **box), name), value)
        for value in (low - 0.01, high + 0.01, NAN, INF, True, '5', [], 10 ** 400):
            self.refused(f'{name}:', so.Settings, **{name: value}, **box)

    @cases(['reference_band_hz', 'optimize_band_hz'])
    def test_bands(self, name):
        self.assertEqual(getattr(so.Settings(**{name: [100, 1000]}), name), (100.0, 1000.0))
        for value in (None, 5, (100,), (100, 150), (1000, 100), (NAN, 100), (1, 100), (100, 1e5), 'ab'):
            self.refused(f'{name}:', so.Settings, **{name: value})

    def test_enclosure(self):
        for value in ('horn', '', 5, []):
            self.refused('enclosure:', so.Settings, enclosure=value)

    def test_a_violation_fails_the_report(self):
        report = preset(GOOD, tweeter_hpf_hz=700.0)
        self.assertEqual((report['verdict'], report['ok'], report['violations']),
                         ('FAIL', False, ['TWEETER_HPF_TOO_LOW']))

    def test_unverified_is_a_warning(self):
        report = preset(GOOD, enclosure='ported', subsonic_hpf_hz=25.0)
        self.assertEqual((report['verdict'], report['ok'], report['warnings']), ('WARN', True, ['SUBSONIC_UNVERIFIED']))


@expand
class ReportTests(Case):
    def codes(self, report):
        return {item['code'] for item in report['reasons']}

    def pair(self, freqs):
        return [sweep(name, freqs=freqs) for name in 'ab']

    def test_the_verdict_is_the_worst_reason(self):
        for name in STATUS:
            report = preset(name)
            found = {item['severity'] for item in report['reasons']}
            self.assertEqual(report['verdict'], 'FAIL' if 'FAIL' in found else 'WARN' if 'WARN' in found else 'PASS')

    def test_sub_sweeps_cannot_be_aligned(self):
        self.refused('must cover the reference band', so.optimize_spatial_sweeps, self.pair(so.log_grid(20, 200)))

    def test_another_reference_band_helps_sub_sweeps(self):
        report = so.optimize_spatial_sweeps(self.pair(so.log_grid(20, 200)), reference_band_hz=(40, 150))
        self.assertIn('BAND_LIMITED', report['warnings'])
        self.assertLessEqual(report['spectrum'][-1]['freq_hz'], 200)

    def test_only_what_all_sweeps_cover_is_used(self):
        report = so.optimize_spatial_sweeps([sweep('a', freqs=so.log_grid(30, 20000)),
                                             sweep('b', freqs=so.log_grid(20, 5000))])
        freqs = [item['freq_hz'] for item in report['spectrum']]
        self.assertGreaterEqual(freqs[0], 30)
        self.assertLessEqual(freqs[-1], 5000)

    def test_coarse_sweeps(self):
        report = so.optimize_spatial_sweeps([sweep('a'), sweep('b', freqs=(20.0, 20000.0))])
        self.assertEqual((report['verdict'], report['warnings']), ('WARN', ['COARSE_SWEEP']))
        self.assertIn(': b.', next(item['message'] for item in report['reasons'] if item['code'] == 'COARSE_SWEEP'))

    def test_a_band_that_is_not_covered(self):
        self.refused('optimize_band_hz:', so.optimize_spatial_sweeps, self.pair(so.log_grid(200, 3000)),
                     optimize_band_hz=(4000, 16000))

    def test_residual_peak(self):
        report = preset(GOOD, max_bands=1)
        self.assertIn('RESIDUAL_PEAK', report['warnings'])
        self.assertEqual(report['verdict'], 'WARN')

    def test_a_spot_that_gets_worse(self):
        def loud(f):
            return 80 + bell(f, 60, 3, 12)
        report = so.optimize_spatial_sweeps([sweep('a', loud), sweep('b', loud), sweep('c', loud), sweep('quiet')])
        message = next(item['message'] for item in report['reasons'] if item['code'] == 'POSITION_WORSE')
        self.assertIn(': quiet.', message)

    @cases({'none': [], 'dict': {}, 'text': 'x', 'wrong_item': [{'name': 'x'}], 'too_many': [sweep()] * 65})
    def test_bad_sweeps(self, value):
        self.refused('sweeps:', so.optimize_spatial_sweeps, value)

    def test_unknown_setting(self):
        self.refused('boost: is not a known argument', so.optimize_spatial_sweeps, [sweep()], boost=3)

    def test_equal_names(self):
        report = so.optimize_spatial_sweeps([sweep('a'), sweep('a')])
        self.assertEqual([item['name'] for item in report['positions']], ['a', 'a-2'])

    def test_one_equalizer_does_not_change_sigma(self):
        spatial = preset(GOOD)['metrics']['spatial']
        self.assertEqual(spatial['mean_sigma_before_db'], spatial['mean_sigma_after_db'])
        self.assertGreater(spatial['peak_band_reduction_percent'], 80)

    def test_points_per_octave(self):
        report = so.optimize_spatial_sweeps(self.pair(GRID), points_per_octave=12)
        self.assertEqual(len(report['spectrum']), 120)

    def test_extreme_levels(self):
        for value in (-200.0, 250.0):
            json.dumps(so.optimize_spatial_sweeps([sweep('a', lambda f: value), sweep('b')]), allow_nan=False)


@expand
class PresetTests(Case):
    def test_all_are_known(self):
        self.assertEqual(set(so.PRESETS), set(STATUS))
        self.assertEqual(set(so.list_presets()), set(STATUS))

    def test_number_of_positions(self):
        self.assertEqual([len(item['positions']) for item in so.list_presets().values()], [4, 3, 5, 4, 3, 6, 1, 3])

    def test_the_list_is_a_copy(self):
        before = copy.deepcopy(so.PRESETS)
        so.list_presets()[GOOD]['settings'].clear()
        self.assertEqual(so.PRESETS, before)

    @cases(list(STATUS))
    def test_verdict(self, name):
        self.assertEqual(preset(name)['verdict'], STATUS[name])

    @cases(list(STATUS))
    def test_gets_better(self, name):
        report = preset(name)
        for key in ('rms_error_db', 'weighted_rms_error_db', 'worst_peak_db'):
            item = report['metrics'][key]
            self.assertLess(item['after'], item['before'], key)
            self.assertAlmostEqual(item['improvement_db'], item['before'] - item['after'], 3)
        for item in report['positions']:
            self.assertEqual(set(item), POSITION_KEYS)
            self.assertLess(item['rms_error_after_db'], item['rms_error_before_db'])
            self.assertLess(item['worst_peak_after_db'], item['worst_peak_before_db'])

    @cases(list(STATUS))
    def test_filters_are_within_the_limits(self, name):
        for rate in so.SAMPLE_RATES:
            report = preset(name, sample_rate=rate)
            self.assertTrue(1 <= len(report['filters']) <= 8)
            for item in report['filters']:
                self.assertTrue(-12 <= item['gain_db'] < 0 and 0.7 <= item['q'] <= 12
                                and 25 <= item['freq_hz'] <= 16000, item)
            self.assertLessEqual(max(item['eq_db'] for item in report['spectrum']), 0)

    @cases(list(STATUS))
    def test_schema(self, name):
        report = preset(name)
        self.assertEqual(set(report), REPORT_KEYS)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        self.assertEqual((report['preset'], report['applied'], report['live_sound_changed']), (name, False, False))
        self.assertEqual(report['ok'], STATUS[name] != 'FAIL')
        self.assertEqual(report['position_count'], len(report['positions']))

    @cases(list(STATUS))
    def test_yaml_holds_the_filters(self, name):
        report = preset(name)
        filters, pipeline = read_yaml(report['camilladsp_yaml'])
        *equalizer, limiter = filters.values()
        self.assertEqual([item['parameters'] for item in equalizer], [
            {'type': so.KINDS[item['kind']], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}
            for item in report['filters']])
        self.assertEqual({item['type'] for item in equalizer}, {'Biquad'})
        self.assertEqual(limiter, {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False}})
        self.assertEqual(pipeline, ['- type: Filter', 'channels: [0, 1]', 'names:', *(f'- {key}' for key in filters)])

    @cases(list(STATUS))
    def test_text(self, name):
        text, report = so.render_text(preset(name)), preset(name)
        for part in (f'Spatial sweep optimizer: {STATUS[name]} ({name})', 'RMS error', 'Worst peak', 'Anomalies:',
                     'Filters:', 'Limiter', 'Checks:', 'Read-only', *(item['name'] for item in report['positions']),
                     *(item['kind'] for item in report['anomalies']), *(item['code'] for item in report['reasons'])):
            self.assertIn(part, text)
        self.assertNotRegex(text, r'\bnan\b|\binf\b|None|-0\.0+\b')

    def test_same_every_time(self):
        with mock.patch.object(so, 'optimize_cuts', SEARCH):
            self.assertEqual(so.audit_preset(GOOD), so.audit_preset(GOOD))

    def test_reasons(self):
        self.assertEqual(preset(WARN)['warnings'], ['SINGLE_POSITION'])
        self.assertEqual(preset(FAIL)['violations'], ['TWEETER_HPF_TOO_LOW', 'SUBSONIC_TOO_LOW'])

    def test_repairs(self):
        report = preset(FAIL, tweeter_hpf_hz=2000.0, subsonic_hpf_hz=25.0)
        self.assertEqual(report['verdict'], 'PASS')

    def test_a_sealed_box_drops_the_tuning_of_the_preset(self):
        self.assertEqual(preset(FAIL, enclosure='sealed')['violations'], ['TWEETER_HPF_TOO_LOW'])

    def test_unknown(self):
        for name in ('garage', '', None, []):
            self.refused('preset:', so.audit_preset, name)
            self.refused('preset:', so.preset_sweeps, name)


@expand
class YamlTests(Case):
    def test_no_filters(self):
        filters, pipeline = read_yaml(so.camilladsp_yaml([]))
        self.assertEqual(list(filters), ['spatial_limiter'])
        self.assertEqual(pipeline[-1], '- spatial_limiter')

    @cases(list(so.KINDS))
    def test_kinds(self, kind):
        text = so.camilladsp_yaml([cut(kind, q=0.7)], -3.0, 96000)
        self.assertIn(f'      type: {so.KINDS[kind]}\n', text)
        self.assertIn('clip_limit: -3.0\n', text)
        self.assertIn('96000 Hz', text)

    def test_no_exponents(self):
        self.assertNotRegex(so.camilladsp_yaml([cut(gain_db=-1e-5)]), r'\de-')

    def test_a_failure_is_on_top(self):
        self.assertIn('# FAIL: do not apply before this is solved: TWEETER_HPF_TOO_LOW, SUBSONIC_TOO_LOW\n',
                      preset(FAIL)['camilladsp_yaml'])
        self.assertNotIn('FAIL', preset(GOOD)['camilladsp_yaml'])

    def test_channels(self):
        self.assertIn('channels: [2]\n', so.camilladsp_yaml([], channels=[2]))
        for value in ([], [-1], [64], [0, 0], [True], '01', None, [0.0]):
            self.refused('channels:', so.camilladsp_yaml, [], channels=value)

    def test_bad_sample_rate(self):
        self.refused('sample_rate:', so.camilladsp_yaml, [], sample_rate=44100)


@expand
class CommandTests(Case):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = so.main(list(args))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def good(self, *args, code=0):
        got, out, err = self.run_main(*args)
        self.assertEqual((got, err), (code, ''))
        return out

    def data(self, *args, code=0):
        return json.loads(self.good(*args, '--json', code=code))

    def bad(self, *args):
        code, out, err = self.run_main(*args)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, r'\Aerror: [^\n]+\n\Z')
        return err

    @cases(list(STATUS))
    def test_preset(self, name):
        code = int(STATUS[name] == 'FAIL')
        self.assertEqual(self.data('--preset', name, code=code), preset(name))
        self.assertEqual(self.good('--preset', name, code=code), so.render_text(preset(name)) + '\n')
        self.assertEqual(self.good('--preset', name, '--emit-yaml', code=code), preset(name)['camilladsp_yaml'])

    def test_all(self):
        data = self.data('--all', code=1)
        self.assertEqual({item['preset']: item['verdict'] for item in data['reports']}, STATUS)
        self.assertEqual((data['ok'], data['verdict']), (False, 'FAIL'))

    def test_all_as_text(self):
        out = self.good('--all', code=1)
        for name, verdict in STATUS.items():
            self.assertIn(f'Spatial sweep optimizer: {verdict} ({name})', out)
        self.assertTrue(out.endswith('All presets: FAIL\n'))

    def test_all_as_yaml(self):
        parts = self.good('--all', '--emit-yaml', code=1).split('---\n')
        self.assertEqual(len(parts), len(STATUS))
        for part, name in zip(parts, STATUS):
            self.assertTrue(part.startswith(f'# {name}: {STATUS[name]}\n'))
            self.assertIn('spatial_limiter', read_yaml(part)[0])

    def test_all_repaired(self):
        out = self.data('--all', '--enclosure', 'sealed', '--tweeter-hpf-hz', '2000')
        self.assertEqual(out['verdict'], 'WARN')

    def test_list_presets(self):
        out = self.good('--list-presets')
        for name in STATUS:
            self.assertIn(name, out)
        self.assertEqual(set(self.data('--list-presets')), set(STATUS))

    def test_help(self):
        out = self.good('--help')
        for option in ('--list-presets', '--preset', '--all', '--files', '--input-dir', '--target',
                       '--tilt-db-per-oct', '--max-bands', '--max-cut-db', '--sample-rate', '--limiter-ceiling-dbfs',
                       '--play-cap-minutes', '--tweeter-hpf-hz', '--enclosure', '--port-fb-hz', '--subsonic-hpf-hz',
                       '--emit-yaml', '--json', 'Exit status'):
            self.assertIn(option, out)

    def files(self):
        folder = self.folder()
        first, second, third = so.preset_sweeps('single-bay-drywall')
        rows = list(zip(first.freqs_hz, first.spl_db))
        (folder / 'bench_left.txt').write_text(REW + ''.join(f'{f!r} {level!r} 0.0\n' for f, level in rows))
        rows = list(zip(second.freqs_hz, second.spl_db))
        (folder / 'bench_right.csv').write_text('freq_hz,spl_db\n' + ''.join(f'{f!r},{x!r}\n' for f, x in rows))
        (folder / 'door_center.json').write_text(json.dumps(third.to_dict()))
        return folder

    def test_files_and_directory_give_the_same_as_the_preset(self):
        folder = self.files()
        wanted = {**preset('single-bay-drywall', enclosure='sealed'), 'preset': None}
        paths = [str(folder / name) for name in ('bench_left.txt', 'bench_right.csv', 'door_center.json')]
        self.assertEqual(self.data('--files', *paths, '--enclosure', 'sealed'), wanted)
        self.assertEqual(self.data('--files', paths[0], '--files', *paths[1:], '--enclosure', 'sealed'), wanted)
        self.assertEqual(self.data('--input-dir', str(folder), '--enclosure', 'sealed'), wanted)

    def test_one_file_warns(self):
        folder = self.files()
        self.assertEqual(self.data('--files', str(folder / 'bench_left.txt'))['warnings'], ['SINGLE_POSITION'])

    @cases({'target': ('--target', 'workshop_bright'), 'tilt': ('--tilt-db-per-oct', -0.8),
            'max_bands': ('--max-bands', 2), 'max_cut': ('--max-cut-db', -4.0), 'rate': ('--sample-rate', 96000),
            'limiter': ('--limiter-ceiling-dbfs', -3.0), 'play_cap': ('--play-cap-minutes', 120.0),
            'tweeter': ('--tweeter-hpf-hz', 1800.0), 'enclosure': ('--enclosure', 'sealed')})
    def test_option(self, values):
        option, value = values
        data = self.data('--preset', 'single-bay-drywall', option, str(value))
        self.assertEqual(data['settings'][option[2:].replace('-', '_')], value)

    def test_options_of_the_ported_box(self):
        data = self.data('--preset', GOOD, '--enclosure', 'ported', '--port-fb-hz', '30', '--subsonic-hpf-hz', '22.5')
        self.assertIn('SUBSONIC_OK', [item['code'] for item in data['reasons']])

    def test_the_limits_reach_the_filters(self):
        data = self.data('--preset', GOOD, '--max-bands', '2', '--max-cut-db', '-4')
        self.assertLessEqual(len(data['filters']), 2)
        self.assertGreaterEqual(min(item['gain_db'] for item in data['filters']), -4)

    def test_the_limiter_reaches_the_yaml(self):
        self.assertIn('clip_limit: -6.5\n', self.good('--preset', GOOD, '--limiter-ceiling-dbfs=-6.5', '--emit-yaml'))

    @cases({'tweeter': ('--tweeter-hpf-hz', '799'), 'play_cap': ('--play-cap-minutes', '241'),
            'missing_high_pass': ('--enclosure', 'ported')})
    def test_unsafe_option_fails(self, values):
        self.assertFalse(self.data('--preset', GOOD, *values, code=1)['ok'])

    @cases({'target': ('--target', 'loud'), 'tilt': ('--tilt-db-per-oct', '2.5'), 'bands_0': ('--max-bands', '0'),
            'bands_13': ('--max-bands', '13'), 'bands_text': ('--max-bands', '2.5'), 'cut': ('--max-cut-db', '-19'),
            'boost': ('--max-cut-db', '3'), 'rate': ('--sample-rate', '44100'),
            'limiter': ('--limiter-ceiling-dbfs', '0'), 'limiter_low': ('--limiter-ceiling-dbfs', '-12.5'),
            'play_cap': ('--play-cap-minutes', '0'), 'tweeter': ('--tweeter-hpf-hz', '-5'),
            'enclosure': ('--enclosure', 'horn'), 'port': ('--port-fb-hz', '32'),
            'subsonic': ('--subsonic-hpf-hz', '1000'), 'nan': ('--tilt-db-per-oct', 'nan'),
            'inf': ('--max-cut-db=-inf',), 'word': ('--tweeter-hpf-hz', 'high'), 'no_value': ('--target',),
            'unknown': ('--boost', '3'), 'short': ('--tar', 'flat'), 'two_sources': ('--all',),
            'extra': ('something',)})
    def test_bad_option(self, values):
        self.bad('--preset', GOOD, *values)

    def test_no_source(self):
        self.bad()
        self.bad('--json')

    def test_unknown_preset(self):
        self.assertIn('preset:', self.bad('--preset', 'garage\n\x1b[31m'))

    def test_bad_files(self):
        folder = self.folder()
        self.assertIn('none.csv', self.bad('--files', str(folder / 'none.csv')))
        self.assertIn('has no files', self.bad('--input-dir', str(folder)))
        self.bad('--files')
        for name, text in (('a.csv', ''), ('b.json', '{'), ('c.txt', '20 NaN\n21 70\n'), ('d.txt', '30 70\n20 70\n')):
            (folder / name).write_text(text)
            self.assertIn(name[0], self.bad('--files', str(folder / name)))

    def test_an_error_with_json(self):
        code, out, err = self.run_main('--preset', GOOD, '--max-bands', '0', '--json')
        self.assertEqual((code, json.loads(out)['code'], err.count('\n')), (2, 'invalid_argument', 1))
        self.assertTrue(err.startswith('error: max_bands:'))

    def test_a_closed_stdout(self):
        """Python sets sys.stdout to None then."""
        for name, code in ((GOOD, 0), (FAIL, 1)):
            with mock.patch.object(so.sys, 'stdout', None):
                self.assertEqual(so.main(['--preset', name]), code)


@unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
@expand
class ProcessTests(Case):
    COMMAND = (sys.executable, '-B', '-m', 'garage_audio.spatial_sweep_optimizer')

    def closed(self, *args):
        """(exit status, stderr) with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = subprocess.run([*self.COMMAND, *args], stdout=writer, stderr=subprocess.PIPE, text=True, cwd=ROOT,
                                  timeout=60)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    @cases({f'{name}_{kind}': (('--preset', name, *more), code)
            for name, code in ((GOOD, 0), (WARN, 0), (FAIL, 1))
            for kind, more in (('text', ()), ('json', ('--json',)), ('yaml', ('--emit-yaml',)))})
    def test_a_reader_that_left_keeps_the_verdict(self, values):
        self.assertEqual(self.closed(*values[0]), (values[1], ''))

    @cases({'list': ('--list-presets',), 'list_json': ('--list-presets', '--json'), 'help': ('--help',), 'h': ('-h',)})
    def test_a_reader_that_left(self, args):
        self.assertEqual(self.closed(*args), (0, ''))

    def test_a_reader_that_left_all(self):
        self.assertEqual(self.closed('--all', '--json'), (1, ''))

    def test_a_reader_that_left_with_invalid_input(self):
        for more in ((), ('--json',)):
            code, err = self.closed('--preset', GOOD, '--max-bands', '0', *more)
            self.assertEqual(code, 2)
            self.assertRegex(err, r'\Aerror: max_bands:[^\n]+\n\Z')

    def test_a_reader_that_leaves_in_the_middle(self):
        """More than a pipe holds, so that the write is under way when the reader goes."""
        with subprocess.Popen([*self.COMMAND, '--all', '--json'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=ROOT) as process:
            self.assertEqual(process.stdout.read(1), b'{')
            process.stdout.close()
            self.assertEqual((process.stderr.read(), process.wait(60)), (b'', 1))

    def test_as_a_module(self):
        done = subprocess.run([*self.COMMAND, '--preset', FAIL, '--json'], capture_output=True, text=True, cwd=ROOT,
                              timeout=60)
        self.assertEqual((done.returncode, done.stderr), (1, ''))
        self.assertEqual(json.loads(done.stdout), preset(FAIL))


class ModuleTests(Case):
    TEXT = MODULE.read_text(encoding='utf-8')
    TREE = ast.parse(TEXT)

    def test_only_the_standard_library(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, sys.stdlib_module_names)
        self.assertFalse(names & {'socket', 'subprocess', 'urllib', 'http', 'ctypes'})

    def test_no_host_values(self):
        pattern = r'\b\d{1,3}(\.\d{1,3}){3}\b|/(home|Users)/|\.ts\.net|\bhw:|://|\b([0-9a-f]{2}:){5}[0-9a-f]{2}\b'
        self.assertIsNone(re.search(pattern, self.TEXT, re.IGNORECASE))
        for name in STATUS:
            self.assertIsNone(re.search(pattern, json.dumps(preset(name)), re.IGNORECASE))

    def test_public_names_have_docstrings(self):
        for node in self.TREE.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                self.assertTrue(ast.get_docstring(node), node.name)

    def test_errors(self):
        self.assertTrue(issubclass(so.SpatialSweepSafetyError, so.SpatialSweepError))
        self.assertTrue(issubclass(so.SpatialSweepError, ValueError))
        self.assertEqual(so.error_payload(so.SpatialSweepSafetyError('x')), {'code': 'unsafe_filter', 'message': 'x'})


if __name__ == '__main__':
    unittest.main()
