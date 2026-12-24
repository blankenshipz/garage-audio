"""Ops MCP microphone calibration, sweep quality and measurement session audits, through ``tools.call``.

Synthetic only: the fakes of tests/fixtures/ops_mcp/fakes.py stand in for CamillaDSP, Music Assistant and the
dashboard. Nothing here opens a sound device or a network socket. tests/measurement_qa.py tests the engine. Run it with
PYTHONPATH=. python3 -B tests/ops_mcp_measurement_qa.py.
"""
import ast
import copy
import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import measurement_qa as qa
from garage_audio.capability_registry import REGISTRY
from garage_audio.ops_mcp import discovery, measurement_qa_ops, tools
from garage_audio.ops_mcp.errors import OpsError
from garage_audio.ops_mcp.schema import check_schema

_spec = importlib.util.spec_from_file_location('ops_mcp_fakes', Path(__file__).parent / 'fixtures/ops_mcp/fakes.py')
fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fakes)

CALIBRATION, SWEEP, SESSION = NAMES = ('mic_calibration_audit', 'sweep_quality_audit', 'measurement_session_audit')
FIELDS = {
    CALIBRATION: {'calibration_text', 'points', 'expected_orientation', 'source_name'},
    SWEEP: {'sweep', *qa.SWEEP_OPTIONS, 'bands', 'label'},
    SESSION: {'sweeps', 'calibration_report', 'calibration_text', 'expected_orientation', 'max_std_db', 'outlier_db'}}
NAN, INF = float('nan'), float('inf')
BAD_NUMBERS = ('-18', None, True, NAN, INF, -INF, [1], 1e7)
SENS = '"Sens Factor =-1.234dB, SERNO: 0000000"'
LIMITS = {'std_warn_db': 1.5, 'std_fail_db': 3.0, 'outlier_warn_db': 1.5, 'outlier_fail_db': 3.0}
PATHS = ('/x/y.txt', '/x/y', ' /x/y.txt\n', '~/cal', '~', './cal', '../cal', '.\\cal', '\\\\host\\cal', 'C:\\cal.txt',
         'c:/cal', 'file:umik.cal', 'FILE:///x/y', 'umik-90deg.txt', 'UMIK.CAL', 'cal/umik.txt', '//host/share')


def rows_of(count=31, low=20.0, high=20000.0, offset=0.5):
    """Logarithmically spaced [freq_hz, offset_db] with the exact end points."""
    inner = [[round(low * (high / low) ** (index / (count - 1)), 3), offset] for index in range(1, count - 1)]
    return [[low, offset], *inner, [high, offset]]


def text_of(rows=None, *headers, separator='\t', end='\n'):
    rows = rows_of() if rows is None else rows
    return end.join([*headers, *(separator.join(map(str, row)) for row in rows)]) + end


def sweep(delta=0.0, **values):
    """A clean sweep whose levels are ``delta`` dB higher; a value of None removes the field."""
    given = {'playback_level_dbfs': -18.0, 'peak_input_dbfs': -12.0 + delta, 'noise_floor_dbfs': -70.0,
             'loopback_drift_ms': 0.1, 'timing_jitter_ms': 0.05, 'thd_pct': 0.5,
             'bands': {name: {'signal_db': -20.0 + delta, 'noise_db': -65.0} for name in qa.BANDS}, **values}
    return {key: value for key, value in given.items() if value is not None}


def statuses(report):
    return {check['name']: check['status'] for check in report['checks']}


VALID = {CALIBRATION: {'calibration_text': text_of(None, SENS, '* 90deg'), 'expected_orientation': '90deg'},
         SWEEP: sweep(), SESSION: {'sweeps': [sweep(), sweep(.2), sweep(-.2)]}}


class Case(unittest.TestCase):
    MODES = (('local', None, None), ('local, read-only', fakes.READ_ONLY, None), ('worker', None, fakes.FakeWorker),
             ('worker, read-only', fakes.READ_ONLY, fakes.FakeWorker))

    def servers(self):
        """The server in both modes, with and without write access."""
        for name, overrides, worker in self.MODES:
            with self.subTest(server=name):
                yield fakes.Harness(self, overrides, worker=worker() if worker else None)

    def call(self, tool, h=None, **args):
        h, before = h or fakes.Harness(self, fakes.READ_ONLY), repr(args)  # repr: NaN is not equal to itself
        result = tools.call(h.ctx, tool, args)
        json.dumps(result, allow_nan=False)
        self.assertEqual(repr(args), before)
        self.assertIs(result['ok'], True)
        for name in ('applied', 'playback_started', 'live_sound_changed'):
            self.assertIs(result[name], False)
        report = result['report']
        self.assertIs(report['applied'], False)
        self.assertIs(result['safe'], report['ok'])
        self.assertIs(result['safe'], report['verdict'] != 'fail')
        self.silent(h)
        return result

    def report(self, tool, verdict, **args):
        """The report, whose verdict is checked here."""
        report = self.call(tool, **args)['report']
        self.assertEqual(report['verdict'], verdict, report['violations'] + report['warnings'])
        return report

    def refused(self, tool, code='invalid_argument', **args):
        h = fakes.Harness(self, fakes.READ_ONLY)
        with self.assertRaises(OpsError) as caught:
            tools.call(h.ctx, tool, args)
        error = caught.exception
        self.assertEqual(error.code, code, error.message)
        json.dumps(error.payload(), allow_nan=False)
        self.silent(h)
        return error

    def refuse_each(self, tool, bad, **others):
        for field, values in bad.items():
            for value in values:
                with self.subTest(field=field, value=str(value)[:40]):
                    self.assertIn(field, self.refused(tool, **{**others, field: value}).message)

    def refuse_unknown(self, tool, *names, **others):
        for name in names:
            with self.subTest(unknown=name):
                self.assertIn(name, self.refused(tool, **others, **{name: 1}).message)

    def refuse_paths(self, tool, **others):
        """Refused without a look at the file system, and without repeating the path."""
        for path in (*PATHS, str(Path(__file__).resolve())):  # the last one exists
            with self.subTest(path=path):
                h = fakes.Harness(self, fakes.READ_ONLY)
                with mock.patch('builtins.open') as opened, mock.patch('os.open') as os_opened, \
                        mock.patch('io.open') as io_opened, self.assertRaises(OpsError) as caught:
                    tools.call(h.ctx, tool, {**others, 'calibration_text': path})
                for function in (opened, os_opened, io_opened):
                    function.assert_not_called()
                self.assertEqual(caught.exception.code, 'invalid_argument')
                self.assertIn('not a path', caught.exception.message)
                if len(path.strip()) > 1:
                    self.assertNotIn(path.strip(), json.dumps(caught.exception.payload(), ensure_ascii=False))
                self.silent(h)

    def silent(self, h):
        """Nothing was contacted and nothing was stored."""
        self.assertEqual((h.camilla.events, h.ma.calls, h.system.actions), ([], [], []))
        self.assertEqual(getattr(h.worker, 'calls', []), [])
        self.assertFalse(h.state_dir.exists())

    def marked_as_applied(self, tool, function):
        """A report that the engine marks as applied is not returned."""
        report = copy.deepcopy(self.call(tool, **VALID[tool])['report'])
        for value in (True, None, 0):
            with self.subTest(applied=value), \
                    mock.patch.object(qa, function, return_value={**report, 'applied': value}):
                error = self.refused(tool, 'unsafe_parameter', **VALID[tool])
                self.assertEqual(error.details['broken_limits'], ['applied'])


class Calibration(Case):
    def test_same_result_as_the_engine(self):
        objects = [{'freq_hz': freq, 'offset_db': offset, 'phase_deg': -3} for freq, offset in rows_of()]
        for field, value in (('calibration_text', text_of()), ('calibration_text', text_of(None, SENS, '* 0deg')),
                             ('calibration_text', text_of(separator=', ', end='\r\n')), ('points', rows_of()),
                             ('points', [[*row, 10] for row in rows_of()]), ('points', objects)):
            for options in ({}, {'expected_orientation': '0deg'}):
                with self.subTest(field=field, value=str(value)[:40], options=options):
                    result = self.call(CALIBRATION, **{field: value}, **options)
                    self.assertEqual(result['report'], qa.audit_calibration_file(value, **options))
                    self.assertIs(result['safe'], True)
                    self.assertEqual(result['report']['summary']['row_count'], 31)

    def test_orientation(self):
        for stated in qa.ORIENTATIONS:
            for expected in qa.ORIENTATIONS:
                with self.subTest(stated=stated, expected=expected):
                    report = self.report(CALIBRATION, 'pass' if stated == expected else 'fail',
                                         calibration_text=text_of(None, f'* {stated}'), expected_orientation=expected)
                    self.assertEqual(statuses(report)['orientation'], report['verdict'])
                    self.assertEqual(report['summary']['detected_orientation'], stated)
        self.report(CALIBRATION, 'warn', points=rows_of(), expected_orientation='0deg')

    def test_malformed_rows_are_a_result(self):
        for line in ('500', '500 1 2 3', '500 1 x', '20500 nan', '20500 1e999', '20500 1,5,2,1'):
            with self.subTest(line=line):
                report = self.report(CALIBRATION, 'fail', calibration_text=text_of() + line + '\n')
                self.assertEqual(statuses(report)['row_format'], 'fail')

    def test_number_of_points(self):
        for count, verdict in ((20, 'pass'), (19, 'warn'), (10, 'warn'), (9, 'fail')):
            for args in ({'points': rows_of(count)}, {'calibration_text': text_of(rows_of(count))}):
                with self.subTest(count=count, given=list(args)):
                    self.assertEqual(statuses(self.report(CALIBRATION, verdict, **args))['row_count'], verdict)
        self.report(CALIBRATION, 'fail', points=[])

    def test_implausible_points_are_a_result(self):
        for rows, check in ((rows_of(low=30.0), 'coverage_low'), (rows_of(high=15000.0), 'coverage_high'),
                            (rows_of()[::-1], 'monotonic'), (rows_of(offset=26), 'offset_bounds'),
                            ([*rows_of()[:-1], [20000, 7]], 'offset_steps')):
            with self.subTest(check=check):
                self.assertEqual(statuses(self.report(CALIBRATION, 'fail', points=rows))[check], 'fail')

    def test_paths_are_refused(self):
        self.refuse_paths(CALIBRATION)

    def test_text_that_is_not_a_path(self):
        for text in ('20 0.5', '.5 0.5', '-1.2 3', SENS, '* 90deg', '# umik.txt', '; 0deg', '// 90deg', 'Freq SPL'):
            with self.subTest(text=text):  # a single line is no complete calibration, which is a result
                self.report(CALIBRATION, 'fail', calibration_text=text)
        for end in ('\n', '\r\n', '\r'):
            for header in ('// 90deg', '/x/y.txt 90deg', 'umik-90deg.txt'):
                with self.subTest(end=end, header=header):
                    self.report(CALIBRATION, 'pass', calibration_text=text_of(None, header, end=end),
                                expected_orientation='90deg')

    def test_exactly_one_calibration(self):
        for args in ({}, {'expected_orientation': '0deg'}, {'source_name': 'umik'},
                     {'calibration_text': text_of(), 'points': rows_of()}, {'calibration_text': text_of(), 'points': []}):
            with self.subTest(args=list(args)):
                self.assertIn('exactly one', self.refused(CALIBRATION, **args).message)

    def test_source_name(self):
        for name in ('umik', 'UMIK-1 #7 (90°)', '/x/y.txt', 'x' * 64):  # only a label, also if it looks like a path
            self.assertEqual(self.call(CALIBRATION, points=rows_of(), source_name=name)['source_name'], name)
        self.assertNotIn('source_name', self.call(CALIBRATION, points=rows_of()))
        self.refuse_each(CALIBRATION, {'source_name': ('', 'x' * 65, 'a\nb', '\x1b[31m', 'a\u202eb', 'a\x00', 5, None)},
                         points=rows_of())

    def test_size(self):
        with mock.patch.object(qa, 'MAX_INPUT_BYTES', 1000):
            self.report(CALIBRATION, 'fail', calibration_text='1 1\n' * 250)
            for text in ('1 1\n' * 251, '°\n' * 334):  # bytes, not characters
                self.assertIn('larger than 1000 bytes', self.refused(CALIBRATION, calibration_text=text).message)

    def test_invalid_arguments(self):
        self.refuse_each(CALIBRATION, {'calibration_text': (5, None, True, ['20 0'], {}, '20 0\x00')})
        self.refuse_each(CALIBRATION, {'points': (None, {}, 'text', 5, [1], [None], ['20 0'], [[20, '0']], [[20, None]],
                                                  [[20, True]], [[NAN, 0]])})
        self.refuse_each(CALIBRATION, {'expected_orientation': ('45deg', '', None, 90, '90')}, points=rows_of())
        for row in ([20], [20, 0, 0, 0], [], {'freq_hz': 20}, {'freq_hz': 20, 'offset_db': NAN},
                    {'freq_hz': INF, 'offset_db': 0}, {'freq_hz': 20, 'offset_db': '0'}, [1e7, 0]):
            with self.subTest(row=row):
                self.assertIn('rows[1]', self.refused(CALIBRATION, points=[[10, 0], row]).message)
        self.refuse_unknown(CALIBRATION, 'path', 'file', 'rows', 'apply', points=rows_of())

    def test_an_applied_report_is_not_returned(self):
        self.marked_as_applied(CALIBRATION, 'audit_calibration_file')


class Sweep(Case):
    def test_same_result_as_the_engine(self):
        for given in (sweep(), sweep(label='seat 1'), sweep(thd_pct=6), sweep(bands={'bass': {'snr_db': 20}}),
                      {'playback_level_dbfs': -20, 'peak_input_dbfs': -10}):
            with self.subTest(given=str(given)[:60]):
                expected = qa.audit_sweep_quality(given)
                self.assertEqual(self.call(SWEEP, **given)['report'], expected)
                self.assertEqual(self.call(SWEEP, sweep=given)['report'], expected)

    def test_clean_sweep(self):
        report = self.report(SWEEP, 'pass', **sweep(label='seat 1'))
        self.assertEqual((report['safety_violation'], report['label']), (False, 'seat 1'))
        self.assertEqual(set(statuses(report).values()), {'pass'})

    def test_playback_ceiling(self):
        for level in (-60, -12, -12.0):
            for args in (sweep(playback_level_dbfs=level), {'sweep': sweep(playback_level_dbfs=level)}):
                report = self.report(SWEEP, 'pass', **args)
                self.assertEqual((statuses(report)['playback_level'], report['safety_violation']), ('pass', False))
        for level in (-11.9999999, -11.9, -6, 0, 6):
            for args in (sweep(playback_level_dbfs=level), {'sweep': sweep(playback_level_dbfs=level)}):
                with self.subTest(level=level, given=len(args)):
                    result = self.call(SWEEP, **args)  # not a refusal
                    report = result['report']
                    self.assertEqual((result['safe'], result['applied'], report['safety_violation'], report['verdict'],
                                      statuses(report)['playback_level']), (False, False, True, 'fail', 'fail'))

    def test_other_checks(self):
        for check, cases in {
                'input_overload': (({'peak_input_dbfs': -3.1}, 'pass'), ({'peak_input_dbfs': -3}, 'warn'),
                                   ({'peak_input_dbfs': -.5}, 'fail'), ({'peak_input_dbfs': 0}, 'fail')),
                'input_level': (({'peak_input_dbfs': -40, 'noise_floor_dbfs': -90}, 'warn'),
                                ({'peak_input_dbfs': -46, 'noise_floor_dbfs': -90}, 'fail')),
                'snr_broadband': (({'noise_floor_dbfs': -37}, 'pass'), ({'noise_floor_dbfs': -36}, 'warn'),
                                  ({'noise_floor_dbfs': -26}, 'fail')),
                'snr_mid': (({'bands': {'mid': {'snr_db': 20}}}, 'warn'),
                            ({'bands': {'mid': {'signal_db': -30, 'noise_db': -40}}}, 'fail')),
                'loopback_drift': (({'loopback_drift_ms': .5}, 'pass'), ({'loopback_drift_ms': -.6}, 'warn'),
                                   ({'loopback_drift_ms': -2.1}, 'fail')),
                'timing_jitter': (({'timing_jitter_ms': 1}, 'warn'), ({'timing_jitter_ms': 2.1}, 'fail')),
                'thd': (({'thd_pct': 2}, 'pass'), ({'thd_pct': 5}, 'warn'), ({'thd_pct': 5.1}, 'fail'))}.items():
            for change, status in cases:
                with self.subTest(change=change):
                    report = self.report(SWEEP, status, **sweep(**change))
                    self.assertEqual((statuses(report)[check], report['safety_violation']), (status, False))
                    self.assertEqual(bool(report['recommendations']), status != 'pass')

    def test_missing_measurements_are_skipped(self):
        report = self.report(SWEEP, 'pass', playback_level_dbfs=-18, peak_input_dbfs=-12)
        self.assertEqual({name for name, status in statuses(report).items() if status == 'skipped'},
                         {'snr', 'loopback_drift', 'timing_jitter', 'thd'})

    def test_either_sweep_or_values(self):
        for args in ({}, {'sweep': sweep(), 'thd_pct': 1}, {'sweep': sweep(), 'label': 'a'}, {'sweep': {}, 'bands': {}},
                     {'sweep': sweep(), **sweep()}):
            with self.subTest(args=list(args)):
                self.assertIn('either sweep or', self.refused(SWEEP, **args).message)

    def test_required_values(self):
        for name in ('playback_level_dbfs', 'peak_input_dbfs'):
            given = sweep(**{name: None})
            for args in (given, {'sweep': given}, {'sweep': {**given, name: None}}):
                self.assertIn(name, self.refused(SWEEP, **args).message)

    def test_invalid_arguments(self):
        for name in qa.SWEEP_OPTIONS:
            self.refuse_each(SWEEP, {name: BAD_NUMBERS}, **sweep(**{name: None}))
            for value in (value for value in BAD_NUMBERS if value is not None):
                with self.subTest(inside=name, value=value):
                    self.assertIn(name, self.refused(SWEEP, sweep=sweep(**{name: value})).message)
        self.refuse_each(SWEEP, {
            'thd_pct': (-.1,), 'label': ('', 'x' * 65, 'a\nb', 5, None),
            'bands': (None, [], 'bass', {'loud': {'snr_db': 9}}, {'bass': 5}, {'bass': {}}, {'bass': {'signal_db': 1}},
                      {'bass': {'snr_db': NAN}}, {'bass': {'level_db': '5'}})}, **sweep())
        self.refuse_each(SWEEP, {'sweep': (None, [], 'clean', 1)})
        self.refuse_unknown(SWEEP, 'path', 'sweeps', 'sweep_id', 'apply', **sweep())

    def test_an_applied_report_is_not_returned(self):
        self.marked_as_applied(SWEEP, 'audit_sweep_quality')


class Session(Case):
    def session(self, verdict, sweeps=None, **args):
        result = self.call(SESSION, sweeps=[sweep(), sweep()] if sweeps is None else sweeps, **args)
        report = result['report']
        self.assertEqual(report['verdict'], verdict, report['violations'] + report['warnings'])
        self.assertEqual(result['limits'], LIMITS)
        self.assertIs(report['ready_for_peq'], verdict != 'fail')
        return report

    def test_same_result_as_the_engine(self):
        for sweeps, verdict in ((VALID[SESSION]['sweeps'], 'pass'), ([sweep(bands=None)] * 2, 'pass'),
                                ([sweep(), sweep(thd_pct=3)], 'warn'), ([sweep(), sweep(thd_pct=6)], 'fail')):
            with self.subTest(verdict=verdict):
                self.assertEqual(self.session(verdict, sweeps), qa.audit_measurement_session(sweeps))

    def test_without_a_noise_figure_it_is_not_ready(self):
        result = self.call(SESSION, sweeps=[{'playback_level_dbfs': -12, 'peak_input_dbfs': -10}] * 2)
        self.assertEqual((result['safe'], result['report']['verdict'], result['report']['ready_for_peq']),
                         (True, 'warn', False))
        self.assertIn('No sweep has a signal-to-noise ratio', result['report']['warnings'][0])

    def test_a_misspelled_field_is_reported(self):
        report = self.session('warn', [sweep(), {**sweep(), 'thd': 40}])
        self.assertIn("'thd'", report['warnings'][0])

    def test_outlier(self):
        report = self.session('fail', [sweep(), sweep(), sweep(4, label='moved'), sweep(), sweep()])
        self.assertEqual(report['outlier_sweeps'], [
            {'index': 2, 'label': 'moved', 'band': 'sub_bass', 'deviation_db': 4.0, 'status': 'fail'}])
        self.assertEqual({entry['status'] for entry in report['repeatability'].values()}, {'fail'})

    def test_standard_deviation(self):
        for delta, status in ((.75, 'pass'), (.8, 'warn'), (1.5, 'warn'), (1.6, 'fail')):  # they are 2 d apart
            with self.subTest(delta=delta):  # the sample standard deviation of -d, 0 and d is d
                report = self.session(status, [sweep(-delta), sweep(), sweep(delta)])
                self.assertEqual({(entry['std_dev_db'], entry['status']) for entry in report['repeatability'].values()},
                                 {(delta, status)})

    def test_a_loud_sweep_fails_the_session(self):
        for level in (-11.9, 0):
            report = self.session('fail', [sweep(), sweep(playback_level_dbfs=level), sweep()])
            self.assertIs(report['safety_violation'], True)
            self.assertEqual([item['safety_violation'] for item in report['sweep_reports']], [False, True, False])
        self.assertIs(self.session('pass', [sweep(playback_level_dbfs=-12)] * 2)['safety_violation'], False)

    def test_calibration_report(self):
        for count, verdict in ((31, 'pass'), (15, 'warn'), (5, 'fail')):
            result = json.loads(json.dumps(self.call(CALIBRATION, points=rows_of(count))))
            for given in (result, result['report']):
                with self.subTest(verdict=verdict, whole=given is result):
                    report = self.session(verdict, calibration_report=given)
                    self.assertEqual(report['calibration_verdict'], verdict)
                    self.assertEqual(report, qa.audit_measurement_session([sweep()] * 2,
                                                                         calibration_report=result['report']))
        self.assertIsNone(self.session('pass')['calibration_verdict'])

    def test_forged_calibration_report(self):
        for given in ({'verdict': 'pass'}, {'verdict': 'pass', 'ok': True}, {'report': {'verdict': 'pass'}},
                      {**qa.audit_calibration_file(rows_of(offset=26)), 'verdict': 'pass', 'ok': True, 'violations': []}):
            with self.subTest(given=str(given)[:60]):
                report = self.call(SESSION, sweeps=[sweep()] * 2, calibration_report=given)['report']
                self.assertEqual((report['calibration_verdict'], report['verdict'], report['ready_for_peq']),
                                 ('unverified', 'warn', False))

    def test_calibration_text(self):
        text = text_of(None, SENS, '* 90deg')
        for options, verdict in (({}, 'pass'), ({'expected_orientation': '90deg'}, 'pass'),
                                 ({'expected_orientation': '0deg'}, 'fail')):
            with self.subTest(options=options):
                report = self.session(verdict, calibration_text=text, **options)
                self.assertEqual(report['calibration_verdict'], verdict)
                self.assertEqual(report, qa.audit_measurement_session(
                    [sweep()] * 2, calibration_report=qa.audit_calibration_file(text, **options)))
        self.assertTrue(report['violations'][0].startswith('Calibration: Orientation'))
        self.session('fail', calibration_text=text + '500 x\n')

    def test_malformed_calibration_reports(self):
        good = qa.audit_calibration_file(rows_of())
        self.refuse_each(SESSION, {'calibration_report': (
            None, [], 'pass', 5, {}, {'verdict': 'good'}, {'verdict': None}, {'verdict': ['pass']}, {'report': None},
            {'report': 'text'}, {'report': []}, {'report': {}}, {'report': {'report': good}}, {**good, 'report': 1},
            {'verdict': 'fail', 'violations': 'text'}, {'verdict': 'warn', 'warnings': [1]})}, **VALID[SESSION])

    def test_other_reports_are_no_calibration(self):
        for tool in (SWEEP, SESSION):
            result = self.call(tool, **VALID[tool])
            self.refuse_each(SESSION, {'calibration_report': (result, result['report'])}, **VALID[SESSION])

    def test_one_source_of_the_calibration(self):
        report, valid = qa.audit_calibration_file(rows_of()), VALID[SESSION]
        self.assertIn('at most one', self.refused(SESSION, **valid, calibration_report=report,
                                                  calibration_text=text_of()).message)
        for args in ({}, {'calibration_report': report}):
            self.assertIn('needs calibration_text',
                          self.refused(SESSION, **valid, expected_orientation='0deg', **args).message)

    def test_paths_are_refused(self):
        self.refuse_paths(SESSION, **VALID[SESSION])

    def test_number_of_sweeps(self):
        for count in (2, 16):
            self.assertEqual(self.session('pass', [sweep()] * count)['sweep_count'], count)
        for count in (0, 1, 17):
            with self.subTest(count=count):
                self.assertIn('2 to 16', self.refused(SESSION, sweeps=[sweep()] * count).message)

    def test_limits_are_fixed(self):
        self.assertEqual(measurement_qa_ops.LIMITS, LIMITS)
        for args in ({'max_std_db': 3.0}, {'outlier_db': 3}, {'max_std_db': 3, 'outlier_db': 3.0}):
            self.session('pass', **args)
        self.refuse_each(SESSION, {name: (0, 1.5, 2.9, 3.1, 100, -3, '3', None, True, NAN, INF)
                                   for name in ('max_std_db', 'outlier_db')}, **VALID[SESSION])
        self.call(SESSION, **VALID[SESSION])['limits'].update(std_fail_db=99)  # a copy
        self.session('pass')

    def test_invalid_arguments(self):
        self.assertIn('sweeps', self.refused(SESSION).message)
        self.refuse_each(SESSION, {'sweeps': (None, {}, 'sweeps', 5, [1, 2], [sweep(), None])})
        for bad in ({}, sweep(peak_input_dbfs=NAN), sweep(thd_pct=True), sweep(playback_level_dbfs=None),
                    sweep(playback_level_dbfs='-18'), sweep(bands={'loud': {}}), sweep(label='a\nb')):
            with self.subTest(bad=str(bad)[:60]):
                self.assertIn('sweeps[1]', self.refused(SESSION, sweeps=[sweep(), bad]).message)
        self.refuse_each(SESSION, {'calibration_text': (5, None, []), 'expected_orientation': ('45deg', None, 0)},
                         **{**VALID[SESSION], 'calibration_text': text_of()})
        self.refuse_unknown(SESSION, 'path', 'points', 'sweep', 'apply', **VALID[SESSION])

    def test_an_applied_report_is_not_returned(self):
        self.marked_as_applied(SESSION, 'audit_measurement_session')


class Server(Case):
    def test_every_tool_in_every_mode(self):
        for h in self.servers():
            enabled = {item['name']: item for item in tools.describe(h.config)}
            for name in NAMES:
                with self.subTest(name=name):
                    self.assertIs(enabled[name]['enabled'], True)
                    self.assertIs(enabled[name]['annotations']['readOnlyHint'], True)
                    self.assertIs(enabled[name]['annotations']['openWorldHint'], False)
                    self.assertIs(self.call(name, h, **VALID[name])['safe'], True)

    def test_registration_and_schemas(self):
        listed = {item['name']: item for item in tools.registry()}
        order = list(tools.TOOL_NAMES)
        first = order.index('gain_staging_audit') + 1
        self.assertEqual(tuple(order[first:first + len(NAMES)]), NAMES)
        for name, fields in FIELDS.items():
            with self.subTest(name=name):
                schema, text = tools.BY_NAME[name].schema, json.dumps(tools.BY_NAME[name].schema)
                self.assertEqual((listed[name]['access'], listed[name]['canonical']), ('read', None))
                self.assertNotIn(name, REGISTRY.names())  # the canonical server and the agent do not have them
                check_schema(schema)
                self.assertEqual(set(schema['properties']), fields)
                self.assertIs(schema['additionalProperties'], False)
                for keyword in ('"pattern"', '"maxItems"', '"minItems"'):
                    self.assertNotIn(keyword, text)
                self.assertEqual(text.count('"properties"'), 1)  # nested objects are open: the engine checks them
                self.assertTrue(all(item.get('description') for item in schema['properties'].values()))
                self.assertIn(tools.PLAN_NOTE, tools.BY_NAME[name].description)

    def test_system_capabilities(self):
        for h in self.servers():
            acoustics = tools.call(h.ctx, 'system_capabilities', {'domain': 'acoustics'})['domains']['acoustics']
            self.assertIn('measurement quality', acoustics['title'])
            listed = {tool['name']: tool for tool in acoustics['tools']}
            for name in NAMES:
                self.assertEqual(sum(name in names for _, names in discovery.DOMAINS.values()), 1)
                self.assertEqual((listed[name]['access'], listed[name]['available_in_current_mode'],
                                  listed[name]['enabled'], listed[name]['reason']), ('read', True, True, None))

    def test_the_module_opens_no_file(self):
        tree = ast.parse(Path(measurement_qa_ops.__file__).read_text(encoding='utf-8'))
        used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        used |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
        used |= {alias.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                 for alias in node.names}
        self.assertEqual(used & {'open', 'os', 'io', 'pathlib', 'Path', 'read_text', 'read_bytes', 'run_action',
                                 '_read_file', '_read_calibration', '_read_json'}, set())


if __name__ == '__main__':
    unittest.main()
