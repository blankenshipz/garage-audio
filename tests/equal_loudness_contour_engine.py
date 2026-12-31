"""Equal-loudness contour engine: ISO 226:2023, cut-only filters, limits, CamillaDSP output and command line. Synthetic."""
import contextlib
import copy
import dataclasses
import functools
import io
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from garage_audio import equal_loudness_contour_engine as elc
from garage_audio import loudness_contour_advisor
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config
from garage_audio.dynamic_range_compressor_engine import parse_yaml

ROOT = Path(__file__).resolve().parents[1]
COMMAND = (sys.executable, '-B', '-m', 'garage_audio.equal_loudness_contour_engine')
CAMILLADSP = shutil.which('camilladsp') or shutil.which('/opt/garage-audio/dsp/camilladsp')
ANCHORS = {
    40: {20: 99.74, 50: 77.77, 100: 64.24, 1000: 40.0, 4000: 36.72, 12500: 51.31},
    60: {20: 109.37, 50: 89.93, 100: 78.50, 1000: 60.0, 4000: 57.65, 12500: 68.58},
    80: {20: 118.86, 50: 101.81, 100: 92.46, 1000: 80.0, 4000: 78.45, 12500: 85.61}}
LEVELS = (45, 50, 55, 60, 65, 70, 75, 80, 81.5, 82, 90)
NOT_NUMBERS = (True, False, float('nan'), float('inf'), float('-inf'), '60', '', [60], {}, 10 ** 400)
DENSE = [5 * 4000 ** (step / 700) for step in range(701)]


def run(*args):
    """(status, stdout, stderr) of a command in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        status = elc.main(list(args))
    return status, out.getvalue(), err.getvalue()


def shell(*args):
    return subprocess.run([*COMMAND, *args], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)


def cuts(filters):
    return [entry['parameters'] for entry in filters.values() if entry['type'] == 'Biquad']


class Case(unittest.TestCase):
    def refused(self, start, function, *args, **values):
        with self.assertRaises(elc.EqualLoudnessContourError) as caught:
            function(*args, **values)
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        return caught.exception

    def finding(self, report, check):
        item, = (item for item in report.findings if item.check == check)
        return item.verdict


class ContourTests(Case):
    def test_anchors(self):
        for phon, wanted in ANCHORS.items():
            for freq, level in wanted.items():
                with self.subTest(phon=phon, freq=freq):
                    self.assertAlmostEqual(elc.iso226_spl_db(freq, phon), level, delta=0.01)

    def test_table(self):
        self.assertEqual(len(elc.ISO226_TABLE), 29)
        self.assertEqual(elc.ANCHORS_HZ, tuple(sorted(elc.ANCHORS_HZ)))
        self.assertEqual((elc.ISO226_TABLE[0], elc.ISO226_TABLE[-1]),
                         ((20.0, 0.635, -31.5, 78.1), (12500.0, 0.354, -3.5, 12.3)))

    def test_1_khz_is_the_phon(self):
        for phon in (20, 33.3, 40, 60, 80, 90):
            self.assertEqual(elc.iso226_spl_db(1000, phon), phon)

    def test_formula_agrees_with_the_definition_at_1_khz(self):
        row = (1000.0001, *elc.ISO226_TABLE[17][1:])
        for phon in (20, 40, 60, 80, 90):
            self.assertAlmostEqual(elc._anchor_spl_db(row, phon), phon, delta=0.05)

    def test_low_frequencies_rise(self):
        for phon in (40, 60, 80):
            levels = [elc.iso226_spl_db(freq, phon) for freq in elc.ANCHORS_HZ if freq <= 500]
            self.assertEqual(levels, sorted(levels, reverse=True))
            self.assertGreater(levels[0], phon + 35)

    def test_bass_contours_are_closer_together(self):
        self.assertLess(elc.iso226_spl_db(20, 80) - elc.iso226_spl_db(20, 40), 20)

    def test_interpolation_over_log_frequency(self):
        middle = (elc.iso226_spl_db(100, 60) + elc.iso226_spl_db(125, 60)) / 2
        self.assertAlmostEqual(elc.iso226_spl_db((100 * 125) ** 0.5, 60), middle, 9)

    def test_continuous_at_the_anchors(self):
        for freq in elc.ANCHORS_HZ[1:]:
            with self.subTest(freq=freq):
                at = elc.iso226_spl_db(freq, 50)
                self.assertAlmostEqual(elc.iso226_spl_db(freq * (1 - 1e-9), 50), at, 5)
                self.assertAlmostEqual(elc.iso226_spl_db(freq * (1 + 1e-9), 50), at, 5)

    def test_extension_is_held_and_flagged(self):
        for freq in (12501, 16000, 20000):
            self.assertEqual(elc.iso226_spl_db(freq, 60), elc.iso226_spl_db(12500, 60))
            self.assertFalse(elc.within_iso226(freq, 60))
        self.assertTrue(elc.within_iso226(12500, 80))
        self.assertTrue(elc.within_iso226(4000, 90))
        self.assertFalse(elc.within_iso226(5000, 80.1))
        self.assertTrue(any('beyond ISO 226' in note for note in elc.analyze(60).notes))
        self.assertTrue(any('Above 80 phon' in note for note in elc.analyze(60).notes))
        self.assertFalse(any('Above 80 phon' in note for note in elc.analyze(60, 80).notes))

    def test_limits(self):
        for freq in (19.9, 20001, 0, -5):
            self.refused('freq_hz: ', elc.iso226_spl_db, freq, 60)
        for phon in (19.9, 90.1):
            self.refused('phon: ', elc.iso226_spl_db, 1000, phon)

    def test_not_numbers(self):
        for value in (*NOT_NUMBERS, None):
            with self.subTest(value=str(value)[:9]):
                self.refused('freq_hz: ', elc.iso226_spl_db, value, 60)
                self.refused('phon: ', elc.iso226_spl_db, 1000, value)
                self.refused('listening_spl_db: ', elc.differential_db, 100, value)


class TargetTests(Case):
    def test_differential_formula(self):
        for freq in (20, 90, 1000, 7000, 15000):
            wanted = (elc.iso226_spl_db(freq, 55) - 55) - (elc.iso226_spl_db(freq, 82) - 82)
            self.assertAlmostEqual(elc.differential_db(freq, 55), wanted, 9)

    def test_differential_is_zero_at_1_khz_and_at_the_reference(self):
        self.assertEqual(elc.differential_db(1000, 50, 85), 0)
        self.assertEqual(elc.differential_db(40, 82, 82), 0)

    def test_target_peaks_at_zero(self):
        for level in LEVELS:
            for edge in (20, 31.5, 47, 80):
                with self.subTest(level=level, edge=edge):
                    found = [elc.target_db(freq, level, 82, edge) for freq in DENSE if freq >= 20]
                    self.assertLessEqual(max(found), 0)
                    self.assertAlmostEqual(elc.target_db(edge, level, 82, edge), 0, 9)

    def test_midrange_cut_is_the_target_at_1_khz(self):
        for level in (45, 60, 75):
            self.assertAlmostEqual(elc.midrange_cut_db(level), -elc.target_db(1000, level), 9)

    def test_midrange_cut_grows_as_the_level_drops(self):
        for reference in (75, 82, 90):
            found = [elc.midrange_cut_db(level / 2, reference) for level in range(90, 2 * reference + 1)]
            self.assertTrue(all(low > high for low, high in zip(found, found[1:])))
            self.assertEqual(found[-1], 0)

    def test_realized_cut_grows_as_the_level_drops(self):
        for reference in (75, 82, 90):
            found = [-elc.filter_response_db(elc.camilladsp_filters(level, reference), 1000)
                     for level in range(45, reference + 1)]
            self.assertTrue(all(low > high for low, high in zip(found, found[1:])))

    def test_flat_at_and_above_the_reference(self):
        for level, reference in ((82, 82), (85, 82), (90, 75)):
            with self.subTest(level=level, reference=reference):
                report = elc.analyze(level, reference)
                self.assertEqual(list(report.camilladsp_config['filters']), ['output_limiter'])
                self.assertEqual((report.midrange_cut_db, report.restoration_error.overall_rms_db), (0, 0))
                self.assertTrue(all(point.realized_db == point.target_db == 0 for point in report.points))
                self.assertEqual(self.finding(report, 'listening_level'), 'warn' if level > reference else 'pass')

    def test_a_higher_edge_costs_less_midrange(self):
        found = [elc.midrange_cut_db(55, 82, edge) for edge in (20, 31.5, 50, 80)]
        self.assertEqual(found, sorted(found, reverse=True))


class FilterTests(Case):
    def test_every_filter_only_cuts(self):
        for level in LEVELS:
            for rate in elc.SAMPLE_RATES:
                with self.subTest(level=level, rate=rate):
                    filters = elc.camilladsp_filters(level, sample_rate_hz=rate)
                    self.assertTrue(all(item['gain'] < 0 for item in cuts(filters)))
                    self.assertTrue(all(item['q'] <= 0.7071 for item in cuts(filters) if 'shelf' in item['type']))
                    self.assertEqual([entry['type'] for entry in filters.values()].count('Limiter'), 1)

    def test_realized_response_is_never_above_zero(self):
        for level in LEVELS:
            for tuning in (None, 40):
                with self.subTest(level=level, tuning=tuning):
                    filters = elc.camilladsp_filters(level, port_tuning_hz=tuning)
                    self.assertLessEqual(max(elc._response(filters, 48000, freq) for freq in DENSE), 1e-9)

    def test_response_agrees_with_the_linter(self):
        frequencies = [20.0, 31.5, 100.0, 440.0, 1000.0, 3000.0, 8000.0, 16000.0, 20000.0]
        for rate in (44100, 48000, 96000):
            report = elc.analyze(50, port_tuning_hz=40, sample_rate_hz=rate)
            chain = analyze_chain_response(report.camilladsp_config, frequencies_hz=frequencies)
            levels = chain['channels'][0]['magnitude_db']
            for freq, level in zip(frequencies, levels):
                with self.subTest(rate=rate, freq=freq):
                    mine = elc.filter_response_db(report.camilladsp_config['filters'], freq, rate)
                    self.assertAlmostEqual(mine, level, 3)

    def test_fit_is_close(self):
        for reference in (75, 82, 90):
            for level in (45, 55, 65, 75):
                for edge in (20, 31.5, 80):
                    with self.subTest(reference=reference, level=level, edge=edge):
                        error = elc.analyze(level, reference, low_edge_hz=edge).restoration_error
                        self.assertLess(error.overall_rms_db, 0.6)
                        self.assertLess(max(error.bass_rms_db, error.mid_rms_db, error.treble_rms_db), 1)

    def test_restoration_error_is_the_rms_of_the_difference(self):
        report = elc.analyze(55)
        filters, points = report.camilladsp_config['filters'], elc._grid(31.5, 20000)
        squares = [(elc.filter_response_db(filters, freq) - elc.target_db(freq, 55)) ** 2 for freq in points[::4]]
        self.assertAlmostEqual((sum(squares) / len(squares)) ** 0.5, report.restoration_error.overall_rms_db, delta=0.03)

    def test_limiter_bounds(self):
        for value in (-12, -12.0, -3, -0.1):
            filters = elc.camilladsp_filters(60, limiter_dbfs=value)
            self.assertEqual(filters['output_limiter']['parameters']['clip_limit'], value)
        for value in (-12.1, -0.09, 0, 1):
            self.refused('limiter_dbfs: ', elc.camilladsp_filters, 60, limiter_dbfs=value)
        self.assertEqual(elc.camilladsp_filters(60)['output_limiter']['parameters']['clip_limit'], -1.0)

    def test_assert_cut_only_refuses(self):
        good = elc.camilladsp_filters(55, port_tuning_hz=40)
        self.assertIs(elc.assert_cut_only(good), good)
        for name, key, value in (
                ('loudness_shelf_1', 'gain', 0.1), ('loudness_mid', 'gain', 3), ('loudness_shelf_1', 'q', 0.7072),
                ('loudness_shelf_1', 'gain', float('nan')), ('loudness_mid', 'gain', True), ('loudness_mid', 'q', 0),
                ('loudness_mid', 'type', 'Lowpass'), ('loudness_mid', 'type', ['Peaking']), ('loudness_mid', 'freq', 0),
                ('loudness_mid', 'slope', 6), ('subsonic_highpass', 'type', 'LinkwitzRileyLowpass'),
                ('subsonic_highpass', 'order', 3), ('output_limiter', 'clip_limit', 0.0),
                ('output_limiter', 'clip_limit', -12.5), ('output_limiter', 'soft_clip', 1)):
            with self.subTest(name=name, key=key, value=value):
                bad = copy.deepcopy(good)
                bad[name]['parameters'][key] = value
                self.assertEqual(self.refused(f'filters[{name}]: ', elc.assert_cut_only, bad).code, 'unsafe_filter')

    def test_exactly_one_limiter_at_the_end(self):
        good = elc.camilladsp_filters(55)
        limiter = good['output_limiter']
        missing = {name: entry for name, entry in good.items() if name != 'output_limiter'}
        for bad in (missing, {**good, 'second': limiter}, {'output_limiter': limiter, **missing}, {}, None, []):
            self.refused('filters: ', elc.assert_cut_only, bad)

    def test_gain_filter_is_refused(self):
        bad = {'volume': {'type': 'Gain', 'parameters': {'gain': 0.0}}, **elc.camilladsp_filters(55)}
        self.refused('filters[volume]: ', elc.assert_cut_only, bad)

    def test_results_are_independent_copies(self):
        elc.camilladsp_filters(55)['loudness_mid']['parameters']['gain'] = 9
        self.assertLess(elc.camilladsp_filters(55)['loudness_mid']['parameters']['gain'], 0)


class SubsonicTests(Case):
    def test_required_frequency(self):
        for tuning, wanted in ((10, 18), (20, 18), (25, 18), (30, 21), (40, 28), (50, 35), (120, 84)):
            self.assertAlmostEqual(elc.required_subsonic_hpf_hz(tuning), wanted, 6)
        for tuning in (9.9, 121):
            self.refused('port_tuning_hz: ', elc.required_subsonic_hpf_hz, tuning)

    def test_inserted_for_a_ported_box(self):
        for level in (55, 82):                  # also without any compensation
            report = elc.analyze(level, port_tuning_hz=40)
            name, entry = next(iter(report.camilladsp_config['filters'].items()))
            self.assertEqual((name, entry['parameters']),
                             ('subsonic_highpass', {'type': 'ButterworthHighpass', 'freq': 28.0, 'order': 4}))
            self.assertEqual(self.finding(report, 'subsonic_highpass'), 'pass')

    def test_verdicts(self):
        for stated, tuning, wanted in ((28, 40, 'pass'), (27.9, 40, 'warn'), (19.6, 40, 'warn'), (19.5, 40, 'fail'),
                                       (40, 40, 'pass'), (41, 40, 'warn'), (18, 20, 'pass'), (17, 20, 'warn'),
                                       (12, 20, 'fail'), (18, 12, 'pass')):
            with self.subTest(stated=stated, tuning=tuning):
                self.assertEqual(elc.subsonic_verdict(stated, tuning), wanted)
                report = elc.analyze(60, port_tuning_hz=tuning, subsonic_hpf_hz=stated)
                self.assertEqual((self.finding(report, 'subsonic_highpass'), report.verdict), (wanted, wanted))
                self.assertGreaterEqual(report.subsonic_hpf_hz, max(18, 0.7 * tuning) - 1e-6)
                self.assertGreaterEqual(report.subsonic_hpf_hz, stated)

    def test_without_a_tuning(self):
        report = elc.analyze(60)
        self.assertIsNone(report.subsonic_hpf_hz)
        self.assertTrue(report.not_judged[0].startswith('port_tuning_hz'))
        self.assertEqual(elc.analyze(60, subsonic_hpf_hz=25).subsonic_hpf_hz, 25)

    def test_low_edge_follows_the_tuning(self):
        for values, wanted in (({}, 31.5), ({'port_tuning_hz': 45}, 45), ({'port_tuning_hz': 12}, 20),
                               ({'port_tuning_hz': 110}, 80), ({'port_tuning_hz': 45, 'low_edge_hz': 30}, 30)):
            self.assertEqual(elc.analyze(60, **values).low_edge_hz, wanted)


class ReportTests(Case):
    def test_headroom(self):
        for level in LEVELS[:9]:
            with self.subTest(level=level):
                report = elc.analyze(level)
                room = report.headroom
                self.assertGreaterEqual(room.headroom_delta_db, 0)
                self.assertLessEqual(room.required_volume_db, 0)        # never more than at the reference level
                self.assertAlmostEqual(room.required_volume_db, level - 82 + report.realized_midrange_cut_db, 9)
                self.assertAlmostEqual(room.headroom_remaining_db, -1 - room.peak_dbfs, 9)
        self.assertEqual(self.finding(elc.analyze(82, program_peak_dbfs=0), 'headroom'), 'warn')

    def test_deep_cut_verdicts(self):
        self.assertEqual(self.finding(elc.analyze(55), 'midrange_cut'), 'pass')
        self.assertEqual(self.finding(elc.analyze(45), 'midrange_cut'), 'warn')
        self.assertEqual(self.finding(elc.analyze(45, 90, low_edge_hz=20), 'midrange_cut'), 'fail')

    def test_report_is_frozen_plain_json(self):
        for report in (elc.analyze(55, port_tuning_hz=35), elc.volume_ladder()):
            found = report.to_dict()
            self.assertEqual(json.loads(json.dumps(found, allow_nan=False)), found)
            with self.assertRaises(dataclasses.FrozenInstanceError):
                report.verdict = 'pass'

    def test_same_input_same_result(self):
        self.assertEqual(elc.analyze(57.3).to_dict(), elc.analyze(57.3).to_dict())

    def test_presets(self):
        self.assertEqual([(item['label'], item['listening_spl_db']) for item in elc.list_presets()],
                         [('Late-Night', 55), ('Background', 65), ('Workshop', 75), ('Reference', 82)])
        for item in elc.list_presets():
            report = elc.analyze(preset=item['name'])
            self.assertEqual((report.verdict, report.inputs['listening_spl_db']), ('pass', item['listening_spl_db']))
        self.assertEqual(elc.analyze(50, preset='workshop').inputs['listening_spl_db'], 50)

    def test_ladder(self):
        ladder = elc.volume_ladder(port_tuning_hz=30)
        found = [step.midrange_cut_db for step in ladder.steps]
        self.assertEqual(found, sorted(found, reverse=True))
        self.assertEqual((len(set(found)), found[-1], ladder.verdict), (4, 0, 'pass'))
        for step in ladder.steps:
            self.assertIn('subsonic_highpass', step.filters)
            elc.assert_cut_only(step.filters)

    def test_ladder_with_another_reference(self):
        self.assertEqual([step.verdict for step in elc.volume_ladder(75).steps], ['pass', 'pass', 'pass', 'warn'])
        self.assertGreater(elc.volume_ladder(90).steps[-1].midrange_cut_db, 0)
        self.refused('preset: ', elc.volume_ladder, preset='workshop')

    def test_invalid_values(self):
        wrong = {'listening_spl_db': (44.9, 90.1), 'reference_spl_db': (74.9, 90.1), 'port_tuning_hz': (0, 500),
                 'subsonic_hpf_hz': (9, 121), 'low_edge_hz': (19, 81), 'limiter_dbfs': (-13, 0),
                 'program_peak_dbfs': (-41, 0.1)}
        for name, values in wrong.items():
            for value in (*values, *NOT_NUMBERS):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refused(f'{name}: ', elc.analyze, **{'listening_spl_db': 60, name: value})

    def test_invalid_choices(self):
        for value in ('party', '', 'Workshop', 1, True, ['workshop']):
            self.refused('preset: ', elc.analyze, preset=value)
        for value in (22050, 48000.0, '48000', True, None):
            self.refused('sample_rate_hz: ', elc.analyze, 60, sample_rate_hz=value)
        self.assertEqual(self.refused('listening_spl_db: ', elc.analyze).code, 'missing_field')
        self.assertTrue(issubclass(elc.EqualLoudnessContourError, ValueError))


class ConfigTests(Case):
    def reports(self):
        for level in (45, 55, 65, 75, 82, 90):
            for values in ({}, {'port_tuning_hz': 35}, {'port_tuning_hz': 35, 'subsonic_hpf_hz': 12},
                           {'limiter_dbfs': -12, 'sample_rate_hz': 96000}):
                with self.subTest(level=level, values=values):
                    yield elc.analyze(level, **values)

    def test_yaml_reads_back(self):
        for report in self.reports():
            self.assertEqual(parse_yaml(report.camilladsp_yaml), report.camilladsp_config)

    def test_linter(self):
        for report in self.reports():
            options = {}
            if report.inputs['port_tuning_hz']:
                options = {'ported_sub_channels': [0, 1], 'port_tuning_hz': report.inputs['port_tuning_hz']}
            found = lint_dsp_config(parse_yaml(report.camilladsp_yaml), **options)
            self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))

    def test_unsafe_configurations_are_refused(self):
        good = elc.analyze(55).camilladsp_config
        for change in (lambda c: c['devices'].update(volume_limit=3.0), lambda c: c.pop('pipeline'),
                       lambda c: c['pipeline'][0]['names'].pop(), lambda c: c['pipeline'][0].update(channels=[0]),
                       lambda c: c['pipeline'][0].update(bypassed=True), lambda c: c.update(mixers={}),
                       lambda c: c['filters']['loudness_mid']['parameters'].update(gain=1.0)):
            bad = copy.deepcopy(good)
            change(bad)
            with self.assertRaises(elc.EqualLoudnessContourError):
                elc.camilladsp_yaml(bad)
        for bad in (None, [], 'text', {}):
            self.refused('config: ', elc.assert_safe_config, bad)

    @unittest.skipUnless(CAMILLADSP, 'needs camilladsp')
    def test_camilladsp_accepts_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'config.yml')
            for report in self.reports():
                path.write_text(report.camilladsp_yaml)
                done = subprocess.run([CAMILLADSP, '--check', str(path)], stdin=subprocess.DEVNULL, capture_output=True,
                                      timeout=60)
                self.assertEqual(done.returncode, 0, (done.stdout + done.stderr).decode())


class CommandTests(Case):
    def test_json(self):
        done = shell('--preset', 'late-night', '--port-tuning-hz', '35', '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(json.loads(done.stdout), elc.analyze(preset='late-night', port_tuning_hz=35).to_dict())

    def test_json_error(self):
        done = shell('--listening-spl-db', '20', '--json')
        self.assertEqual((done.returncode, done.stderr), (2, ''))
        found = json.loads(done.stdout)
        self.assertFalse(found['ok'])
        self.assertTrue(found['error']['message'].startswith('listening_spl_db: '))

    def test_text_error(self):
        done = shell('--preset', 'party')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertTrue(done.stderr.startswith('error: preset: '))
        self.assertEqual(len(done.stderr.splitlines()), 1)

    def test_bad_arguments(self):
        for args in ((), ('--listening-spl-db', 'loud'), ('--listening-spl-db', 'nan'), ('--listening-spl-db', 'inf'),
                     ('--nothing',), ('--ladder', '--yaml'), ('--ladder', '--preset', 'workshop'),
                     ('--list-presets', '--preset', 'workshop'), ('--preset', 'workshop', '--sample-rate-hz', '1')):
            with self.subTest(args=args):
                status, out, _ = run(*args, '--json')
                self.assertEqual((status, json.loads(out)['ok']), (2, False))
                status, out, err = run(*args)
                self.assertEqual((status, out, err[:7]), (2, '', 'error: '))

    def test_list_presets(self):
        status, out, _ = run('--list-presets', '--json')
        self.assertEqual((status, json.loads(out)['presets']), (0, elc.list_presets()))
        self.assertEqual(len(run('--list-presets')[1].splitlines()), 4)

    def test_ladder(self):
        status, out, _ = run('--ladder', '--json')
        self.assertEqual((status, json.loads(out)), (0, elc.volume_ladder().to_dict()))
        self.assertIn('Late-Night', run('--ladder')[1])

    def test_yaml(self):
        status, out, _ = run('--preset', 'background', '--yaml')
        self.assertEqual((status, out), (0, elc.analyze(65).camilladsp_yaml))

    def test_fail_is_exit_status_1(self):
        args = ('--preset', 'late-night', '--port-tuning-hz', '40', '--subsonic-hpf-hz', '12')
        self.assertEqual(run(*args)[0], 1)
        status, out, _ = run(*args, '--json')
        self.assertEqual((status, json.loads(out)['verdict']), (1, 'fail'))


SAFE_2003 = ('late_night_wrenching_58db_from_80db', 'early_morning_coffee_65db_from_82db', 'daytime_reference_80db_bypass',
             'ultra_quiet_50db_clamped_cut')
ACTIVE_2003 = tuple(name for name in SAFE_2003 if 'bypass' not in name)
UNSAFE_2003 = ('unsafe_positive_bass_boost', 'unsafe_shelf_q_1_1')
LATE, COFFEE, DAYTIME, ULTRA = SAFE_2003


@functools.lru_cache(maxsize=None)
def _low_volume(listening, reference, values):
    return elc.low_volume_compensation_2003(listening, reference, **dict(values))


def low_volume(listening=None, reference=None, **values):
    """A report of the low-volume mode. Reports are shared between tests, so do not change them."""
    return _low_volume(listening, reference, tuple(values.items()))


class Contour2003Tests(Case):
    def test_2003_table_has_the_29_third_octaves(self):
        self.assertEqual(tuple(row[0] for row in elc.ISO226_2003_TABLE), elc.ANCHORS_HZ)
        self.assertEqual(len(elc.ISO226_2003_TABLE), 29)

    def test_2003_table_agrees_with_the_other_module(self):
        self.assertEqual(elc.ISO226_2003_TABLE, loudness_contour_advisor.ISO226_TABLE)

    def test_2003_table_is_not_the_2023_one(self):
        self.assertNotEqual(elc.ISO226_2003_TABLE, elc.ISO226_TABLE)
        self.assertEqual(elc.ISO226_2003_TABLE[0], (20.0, 0.532, -31.6, 78.5))
        self.assertEqual(elc.ISO226_2003_TABLE[-1], (12500.0, 0.301, -3.1, 12.3))

    def test_2003_1_khz_is_the_phon(self):
        for phon in (20, 40, 58, 80, 90, 115):
            self.assertEqual(elc.iso226_2003_spl_db(1000, phon), phon)

    def test_2003_formula_agrees_at_1_khz(self):
        row = (1000.0001, *elc.ISO226_2003_TABLE[17][1:])
        for phon in (20, 40, 60, 80, 90):
            self.assertAlmostEqual(elc._anchor_2003_spl_db(row, phon), phon, delta=0.03)

    def test_2003_formula_is_the_one_of_the_standard(self):
        for freq, af, lu, tf in elc.ISO226_2003_TABLE:
            if freq != 1000:
                part = 4.47e-3 * (10 ** (0.025 * 60) - 1.15) + (0.4 * 10 ** (((tf + lu) / 10) - 9)) ** af
                self.assertAlmostEqual(elc.iso226_2003_spl_db(freq, 60), 10 / af * math.log10(part) - lu + 94, 9)

    def test_2003_known_levels(self):
        for phon, freq, wanted in ((40, 20, 99.85), (40, 100, 64.37), (60, 100, 78.67), (80, 100, 92.48)):
            self.assertAlmostEqual(elc.iso226_2003_spl_db(freq, phon), wanted, delta=0.1)

    def test_2003_bass_contours_rise(self):
        levels = [elc.iso226_2003_spl_db(freq, 58) for freq in elc.ANCHORS_HZ if freq <= 500]
        self.assertEqual(levels, sorted(levels, reverse=True))

    def test_2003_contour_limits(self):
        for freq in (19.9, 20001, True, float('nan')):
            self.refused('freq_hz: ', elc.iso226_2003_spl_db, freq, 60)
        for phon in (19.9, 115.1, True, float('inf')):
            self.refused('phon: ', elc.iso226_2003_spl_db, 100, phon)

    def test_2003_deficit_formula(self):
        lp = elc.iso226_2003_spl_db
        for freq in (40, 90, 3000, 10000):
            self.assertAlmostEqual(elc.deficit_2003_db(freq, 58, 80), (lp(freq, 58) - 58) - (lp(freq, 80) - 80), 9)

    def test_2003_deficit_is_zero_at_1_khz_and_at_the_reference(self):
        self.assertEqual(elc.deficit_2003_db(1000, 50, 80), 0)
        self.assertEqual(elc.deficit_2003_db(40, 80, 80), 0)

    def test_2003_bass_deficit_grows_as_the_level_drops(self):
        for freq in (40, 63, 100, 120):
            found = [elc.deficit_2003_db(freq, level, 80) for level in range(80, 20, -2)]
            self.assertTrue(all(low < high for low, high in zip(found, found[1:])))

    def test_2003_deeper_bass_loses_more(self):
        found = [elc.deficit_2003_db(freq, 58, 80) for freq in (40, 63, 100, 200, 400)]
        self.assertEqual(found, sorted(found, reverse=True))


class LowVolumeTests(Case):
    def check_safe(self, report):
        gains = cuts(report['filters'])
        self.assertTrue(all(item['gain'] <= 0 for item in gains))
        self.assertTrue(all(0 < item['q'] <= 0.7071 for item in gains if 'shelf' in item['type']))
        self.assertTrue(all(point['target_db'] <= 0 and point['filters_db'] <= 1e-9 for point in report['curve']))
        self.assertIn('SAFE_CUT_ONLY_VERIFIED', report['flags'])

    def test_safe_presets_only_cut(self):
        for name in SAFE_2003:
            with self.subTest(name=name):
                self.check_safe(low_volume(preset=name))

    def test_sweep_of_levels_and_strengths_only_cuts(self):
        for level in (20.1, 40, 60, 77, 115):
            for strength in (0, 0.5, 1):
                with self.subTest(level=level, strength=strength):
                    self.check_safe(low_volume(level, 80, compensation_strength=strength))

    def test_sweep_of_shelf_q_only_cuts(self):
        for q in (0.1, 0.5, 0.7071):
            report = low_volume(40, 85, shelf_q=q, max_cut_db=-18)
            self.check_safe(report)
            self.assertEqual({item['q'] for item in cuts(report['filters']) if 'shelf' in item['type']}, {q})

    def test_dense_response_is_never_above_zero(self):
        for name in SAFE_2003:
            filters = low_volume(preset=name)['filters']
            self.assertLessEqual(max(elc._response(filters, 48000, freq) for freq in DENSE), 1e-9)

    def test_filters_never_cut_deeper_than_the_target(self):
        for name in ACTIVE_2003:
            report = low_volume(preset=name)
            lowest = min(elc._response(report['filters'], 48000, freq) for freq in DENSE)
            self.assertGreaterEqual(lowest, report['deepest_target_cut_db'] - 0.001)

    def test_target_formula(self):
        report = low_volume(58, 80, max_cut_db=-18)
        peak = elc.deficit_2003_db(40, 58, 80)
        for point in report['curve']:
            wanted = 0.7 * (elc.deficit_2003_db(point['freq_hz'], 58, 80) - peak) if point['freq_hz'] >= 40 else 0
            self.assertAlmostEqual(point['target_db'], wanted, 5)

    def test_target_peaks_at_zero_and_cuts_the_midrange(self):
        for name in ACTIVE_2003:
            report = low_volume(preset=name)
            self.assertEqual(max(point['target_db'] for point in report['curve']), 0)
            self.assertLess(report['bands']['midrange']['target_db'], -4)

    def test_bands(self):
        bands = low_volume(preset=LATE)['bands']
        self.assertEqual({name: (band['from_hz'], band['to_hz']) for name, band in bands.items()},
                         {'bass': (40, 120), 'midrange': (300, 4000), 'air': (6000, 12500)})
        self.assertGreater(bands['bass']['deficit_db'], 5)
        self.assertLess(abs(bands['midrange']['deficit_db']), 1)

    def test_band_deficit_grows_as_the_level_drops(self):
        found = [low_volume(level, 80)['bands']['bass']['deficit_db'] for level in (75, 65, 55, 45)]
        self.assertEqual(found, sorted(found))

    def test_residual_is_small(self):
        for name in SAFE_2003:
            self.assertLess(low_volume(preset=name)['residual_rms_db'], 0.3)

    def test_bass_restoration_and_net_reduction(self):
        for name in ACTIVE_2003:
            report = low_volume(preset=name)
            bass, mid = (report['bands'][band]['filters_db'] for band in ('bass', 'midrange'))
            self.assertAlmostEqual(report['perceived_bass_restoration_db'], bass - mid, 5)
            self.assertAlmostEqual(report['net_spl_reduction_db'], -mid, 5)
            self.assertGreater(report['perceived_bass_restoration_db'], 3)

    def test_quieter_restores_more_bass(self):
        found = [low_volume(level, 80, max_cut_db=-18)['perceived_bass_restoration_db'] for level in (75, 65, 55, 45)]
        self.assertEqual(found, sorted(found))

    def test_active_flags(self):
        self.assertEqual(low_volume(preset=LATE)['flags'], ['QUIET_LISTENING_COMPENSATION_ACTIVE', 'SAFE_CUT_ONLY_VERIFIED'])

    def test_bypass_preset(self):
        report = low_volume(preset=DAYTIME)
        self.assertTrue(report['bypassed'])
        self.assertEqual(report['flags'], ['COMPENSATION_BYPASSED_NEAR_REF', 'SAFE_CUT_ONLY_VERIFIED'])
        self.assertEqual(list(report['filters']), ['output_limiter'])
        self.assertEqual((report['net_spl_reduction_db'], report['residual_rms_db']), (0, 0))

    def test_bypass_begins_2_db_below_the_reference(self):
        for level, wanted in ((77.9, False), (78, True), (80, True), (95, True)):
            with self.subTest(level=level):
                self.assertEqual(low_volume(level, 80)['bypassed'], wanted)

    def test_bypass_is_flat(self):
        self.assertTrue(all(point['target_db'] == point['filters_db'] == 0 for point in low_volume(78, 80)['curve']))

    def test_clamp_preset(self):
        report = low_volume(preset=ULTRA)
        self.assertIn('DEEP_NIGHT_CUT_CLAMPED', report['flags'])
        self.assertLess(report['required_deepest_cut_db'], -9)
        self.assertAlmostEqual(min(point['target_db'] for point in report['curve']), -9, 5)

    def test_clamp_scales_the_whole_curve(self):
        free, held = low_volume(50, 80, compensation_strength=1, max_cut_db=-18), low_volume(preset=ULTRA)
        self.assertNotIn('DEEP_NIGHT_CUT_CLAMPED', free['flags'])
        share = -9 / free['deepest_target_cut_db']
        self.assertAlmostEqual(held['effective_strength'], share, 5)
        for one, two in zip(free['curve'], held['curve']):
            self.assertAlmostEqual(one['target_db'] * share, two['target_db'], 4)

    def test_clamp_follows_max_cut(self):
        for limit in (-3, -6, -12):
            report = low_volume(45, 85, compensation_strength=1, max_cut_db=limit)
            self.assertAlmostEqual(report['deepest_target_cut_db'], limit, 6)

    def test_max_cut_of_zero_is_flat(self):
        report = low_volume(50, 80, max_cut_db=0)
        self.assertEqual(list(report['filters']), ['output_limiter'])
        self.assertEqual(report['flags'], ['DEEP_NIGHT_CUT_CLAMPED', 'SAFE_CUT_ONLY_VERIFIED'])

    def test_strength_scales_the_target(self):
        half, full = (low_volume(60, 80, compensation_strength=value, max_cut_db=-18) for value in (0.5, 1))
        for one, two in zip(half['curve'], full['curve']):
            self.assertAlmostEqual(one['target_db'], two['target_db'] / 2, 5)

    def test_strength_of_zero_is_flat(self):
        report = low_volume(50, 80, compensation_strength=0)
        self.assertEqual((list(report['filters']), report['flags']), (['output_limiter'], ['SAFE_CUT_ONLY_VERIFIED']))

    def test_default_values(self):
        inputs = low_volume(58)['inputs']
        self.assertEqual((inputs['reference_spl_db'], inputs['compensation_strength'], inputs['max_cut_db']), (80, 0.7, -9))

    def test_sub_f3_flag(self):
        self.assertIn('SUB_ROLLOFF_PROTECTED', low_volume(58, 80, sub_f3_hz=50)['flags'])
        self.assertNotIn('SUB_ROLLOFF_PROTECTED', low_volume(58, 80)['flags'])

    def test_sub_f3_holds_the_target_below(self):
        report = low_volume(58, 80, sub_f3_hz=50)
        self.assertTrue(all(point['target_db'] == 0 for point in report['curve'] if point['freq_hz'] <= 50))
        self.assertTrue(all(point['target_db'] < 0 for point in report['curve'] if point['freq_hz'] > 50))

    def test_higher_sub_f3_costs_less_midrange(self):
        found = [low_volume(58, 80, sub_f3_hz=f3)['net_spl_reduction_db'] for f3 in (30, 50, 80)]
        self.assertEqual(found, sorted(found, reverse=True))

    def test_sub_f3_outside_of_the_band_is_noted(self):
        for f3, edge in ((5, 20), (500, 120)):
            report = low_volume(58, 80, sub_f3_hz=f3)
            self.assertEqual(report['low_edge_hz'], edge)
            self.assertTrue(any('sub_f3_hz is outside' in note for note in report['notes']))

    def test_limiter(self):
        for limit in (-12, -3, -0.1):
            report = low_volume(58, 80, limiter_dbfs=limit)
            self.assertEqual(report['filters']['output_limiter']['parameters']['clip_limit'], limit)
            self.assertEqual(report['camilladsp_config']['pipeline'][-1]['names'][-1], 'output_limiter')

    def test_report_is_plain_json(self):
        for name in SAFE_2003:
            report = low_volume(preset=name)
            self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_given_values_replace_those_of_the_preset(self):
        self.assertEqual(low_volume(60, preset=LATE)['inputs']['listening_spl_db'], 60)

    def test_presets_do_not_collide(self):
        self.assertFalse(set(elc.PRESETS) & set(elc.LOW_VOLUME_2003_PRESETS))
        self.assertEqual(set(elc.LOW_VOLUME_2003_PRESETS), {*SAFE_2003, *UNSAFE_2003})
        self.assertEqual(list(elc.PRESETS), ['late-night', 'background', 'workshop', 'reference'])

    def test_linter_is_clean_on_every_safe_preset(self):
        for name in SAFE_2003:
            with self.subTest(name=name):
                found = lint_dsp_config(parse_yaml(low_volume(preset=name)['camilladsp_yaml']))
                self.assertEqual((found['verdict'], found['violations'], found['warnings']), ('pass', [], []))

    def test_linter_is_clean_at_other_sample_rates(self):
        for rate in (44100, 96000, 192000):
            found = lint_dsp_config(low_volume(55, 80, sample_rate_hz=rate)['camilladsp_config'])
            self.assertEqual((found['violations'], found['warnings']), ([], []))

    def test_yaml_reads_back(self):
        for name in SAFE_2003:
            report = low_volume(preset=name)
            self.assertEqual(parse_yaml(report['camilladsp_yaml']), report['camilladsp_config'])

    @unittest.skipUnless(CAMILLADSP, 'needs camilladsp')
    def test_camilladsp_accepts_the_low_volume_presets(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'config.yml')
            for name in SAFE_2003:
                path.write_text(low_volume(preset=name)['camilladsp_yaml'])
                done = subprocess.run([CAMILLADSP, '--check', str(path)], stdin=subprocess.DEVNULL, capture_output=True,
                                      timeout=60)
                self.assertEqual(done.returncode, 0, (done.stdout + done.stderr).decode())


class LowVolumeRefusalTests(Case):
    def refuses(self, name, *values):
        for value in values:
            with self.subTest(name=name, value=value):
                self.refused(f'{name}: ', elc.low_volume_compensation_2003, **{'listening_spl_db': 58, name: value})

    def refuses_command(self, *args):
        done = shell('--mode', 'iso226-2003', *args)
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertTrue(done.stderr.startswith('error: '), done.stderr)

    def test_levels(self):
        for name in ('listening_spl_db', 'reference_spl_db'):
            self.refuses(name, 20, 20.0, 0, -5, 115.1)

    def test_strength(self):
        self.refuses('compensation_strength', -0.01, 1.01)

    def test_max_cut(self):
        self.refuses('max_cut_db', 0.1, -18.1)

    def test_shelf_q(self):
        self.refuses('shelf_q', 0.7072, 1.1, 0, -0.5, 0.09)

    def test_limiter(self):
        self.refuses('limiter_dbfs', 0, -0.09, -12.1)

    def test_sub_f3(self):
        self.refuses('sub_f3_hz', 0, -30)

    def test_boost(self):
        self.refuses('allow_positive_bass_boost', True, 1, 'no')

    def test_not_numbers(self):
        for name in ('listening_spl_db', 'reference_spl_db', 'compensation_strength', 'max_cut_db', 'shelf_q', 'sub_f3_hz',
                     'limiter_dbfs'):
            self.refuses(name, *NOT_NUMBERS)

    def test_presets(self):
        for name in (*UNSAFE_2003, 'party', 'late-night', True):
            with self.assertRaises(elc.EqualLoudnessContourError):
                elc.low_volume_compensation_2003(preset=name)
        self.assertEqual(self.refused('listening_spl_db: ', elc.low_volume_compensation_2003).code, 'missing_field')

    def test_command_boost(self):
        self.refuses_command('--listening-spl-db', '58', '--allow-positive-bass-boost')

    def test_command_listening_too_low(self):
        self.refuses_command('--listening-spl-db', '20')

    def test_command_listening_too_high(self):
        self.refuses_command('--listening-spl-db', '115.5')

    def test_command_reference_too_low(self):
        self.refuses_command('--listening-spl-db', '58', '--reference-spl-db', '20')

    def test_command_reference_too_high(self):
        self.refuses_command('--listening-spl-db', '58', '--reference-spl-db', '116')

    def test_command_strength(self):
        self.refuses_command('--listening-spl-db', '58', '--compensation-strength', '1.5')
        self.refuses_command('--listening-spl-db', '58', '--compensation-strength', '-0.5')

    def test_command_max_cut(self):
        self.refuses_command('--listening-spl-db', '58', '--max-cut-db', '1')
        self.refuses_command('--listening-spl-db', '58', '--max-cut-db', '-19')

    def test_command_shelf_q(self):
        self.refuses_command('--listening-spl-db', '58', '--shelf-q', '0.71')
        self.refuses_command('--listening-spl-db', '58', '--shelf-q', '0')

    def test_command_limiter(self):
        self.refuses_command('--listening-spl-db', '58', '--limiter-dbfs', '0')
        self.refuses_command('--listening-spl-db', '58', '--limiter-dbfs', '-13')

    def test_command_sub_f3(self):
        self.refuses_command('--listening-spl-db', '58', '--sub-f3-hz', '0')

    def test_command_nan_and_inf(self):
        self.refuses_command('--listening-spl-db', 'nan')
        self.refuses_command('--listening-spl-db', '58', '--max-cut-db=-inf')

    def test_command_unsafe_presets(self):
        for name in UNSAFE_2003:
            self.refuses_command('--preset', name)

    def test_command_unsafe_preset_as_json(self):
        done = shell('--preset', UNSAFE_2003[0], '--json')
        self.assertEqual((done.returncode, json.loads(done.stdout)['ok']), (2, False))

    def test_command_unsafe_preset_emits_no_yaml(self):
        done = shell('--preset', UNSAFE_2003[1], '--emit-yaml')
        self.assertEqual((done.returncode, done.stdout), (2, ''))


class LowVolumeCommandTests(Case):
    def test_json(self):
        done = shell('--preset', LATE, '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(json.loads(done.stdout), low_volume(preset=LATE))

    def test_text(self):
        done = shell('--preset', ULTRA)
        self.assertEqual(done.returncode, 0)
        self.assertIn('DEEP_NIGHT_CUT_CLAMPED', done.stdout)

    def test_options_reach_the_engine(self):
        done = shell('--mode', 'iso226-2003', '--listening-spl-db', '55', '--reference-spl-db', '85', '--shelf-q', '0.6',
                     '--compensation-strength', '0.4', '--max-cut-db', '-5', '--sub-f3-hz', '45', '--limiter-dbfs', '-2',
                     '--json')
        self.assertEqual(json.loads(done.stdout), low_volume(55, 85, shelf_q=0.6, compensation_strength=0.4, max_cut_db=-5,
                                                             sub_f3_hz=45, limiter_dbfs=-2))

    def test_new_options_select_the_mode(self):
        status, out, _ = run('--listening-spl-db', '58', '--compensation-strength', '0.5', '--json')
        self.assertEqual((status, json.loads(out)['standard']), (0, 'ISO 226:2003'))

    def test_without_new_options_it_is_the_old_mode(self):
        status, out, _ = run('--listening-spl-db', '58', '--json')
        self.assertEqual((status, json.loads(out)['kind']), (0, 'equal_loudness_contour'))
        self.assertEqual(run('--mode', 'iso226-2023', '--listening-spl-db', '58', '--json')[1], out)

    def test_options_of_both_modes_are_refused(self):
        for args in (('--preset', LATE, '--port-tuning-hz', '35'), ('--preset', 'late-night', '--shelf-q', '0.5'),
                     ('--mode', 'iso226-2003', '--ladder'), ('--mode', 'iso226-2023', '--preset', LATE),
                     ('--mode', 'iso226-2003', '--preset', 'workshop')):
            with self.subTest(args=args):
                status, out, err = run(*args)
                self.assertEqual((status, out), (2, ''))
                self.assertIn('cannot be used in the mode', err)

    def test_emit_yaml(self):
        done = shell('--preset', LATE, '--emit-yaml')
        self.assertEqual((done.returncode, done.stdout), (0, low_volume(preset=LATE)['camilladsp_yaml']))

    def test_emit_yaml_lints_clean_for_every_safe_preset(self):
        for name in SAFE_2003:
            found = lint_dsp_config(parse_yaml(run('--preset', name, '--emit-yaml')[1]))
            self.assertEqual((found['violations'], found['warnings']), ([], []))

    def test_emit_yaml_is_yaml_in_the_old_mode(self):
        self.assertEqual(run('--preset', 'background', '--emit-yaml'), run('--preset', 'background', '--yaml'))

    def test_list_presets_shows_both(self):
        done = shell('--list-presets')
        self.assertEqual(done.returncode, 0)
        for name in elc.PRESETS:
            self.assertIn(name, done.stdout)
        for name in elc.LOW_VOLUME_2003_PRESETS:
            self.assertIn(name, done.stderr)

    def test_list_presets_as_json_has_both(self):
        found = json.loads(run('--list-presets', '--json')[1])
        self.assertEqual(found['presets'], elc.list_presets())
        self.assertEqual(found['low_volume_2003_presets'], elc.list_low_volume_2003_presets())

    def test_list_presets_of_one_mode(self):
        status, out, err = run('--list-presets', '--mode', 'iso226-2003')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual([line.split()[0] for line in out.splitlines()], list(elc.LOW_VOLUME_2003_PRESETS))


if __name__ == '__main__':
    unittest.main()
