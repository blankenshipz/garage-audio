"""examples/rew-calibration-kit and docs/REW_AND_UMIK1_CALIBRATION_WALKTHROUGH.md. Synthetic, standard library only."""
import ast
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


SCRIPT = ROOT / 'examples/rew-calibration-kit/import_rew_curve.py'
DOC = ROOT / 'docs/REW_AND_UMIK1_CALIBRATION_WALKTHROUGH.md'
kit = load('rew_calibration_kit_importer', SCRIPT)
YAML = load('rew_calibration_kit_yaml_reader', 'examples/dsp-linter/lint_dsp_config.py')
BUNDLES = kit.load_samples()
GARAGE = 'two_car_garage_workbench_55hz_boom'
DOOR = 'open_door_driveway_bright_horns'
PORTED = 'ported_15in_sub_28hz_room_peaks'
SEATS = 'multi_point_umik1_spatial_average'
FLAT = 'already_flat_treated_garage'
SAFE = [GARAGE, DOOR, PORTED, SEATS, FLAT]
BOOST, LOUD = UNSAFE = ['unsafe_positive_boost_rew_filter', 'unsafe_sweep_above_neg12_dbfs']
RESULTS = {name: kit.import_bundle(BUNDLES[name]) for name in SAFE}


def cli(*args):
    """The real command, in another working directory."""
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=tempfile.gettempdir(),
                          capture_output=True, text=True, timeout=60)


def run(*args):
    """(status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = kit.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def curve(*bumps, low=20.0, octaves=9.9, step=24):
    """Points of a flat curve with (freq, gain, width in octaves) bumps."""
    freqs = [low * 2 ** (index / step) for index in range(int(octaves * step) + 1)]
    return [[freq, 75 + sum(gain * math.exp(-.5 * (math.log2(freq / center) / width) ** 2)
                            for center, gain, width in bumps)] for freq in freqs]


def rows(points):
    return '\n'.join(' '.join(f'{value:.4f}' for value in point) for point in points)


def bundle(*bumps, **fields):
    return {'name': 'test', 'curve': curve(*bumps), **fields}


class TextParserTests(unittest.TestCase):
    TEXT = rows(curve())

    def refused(self, text, message):
        with self.assertRaisesRegex(kit.RewImportError, message):
            kit.parse_rew_text(text)

    def test_two_columns(self):
        points = kit.parse_rew_text(self.TEXT)
        self.assertEqual(points[0], (20.0, 75.0, None))
        self.assertEqual(len(points), len(curve()))

    def test_three_columns(self):
        points = kit.parse_rew_text(rows([*point, -12.5] for point in curve()))
        self.assertEqual({point[2] for point in points}, {-12.5})

    def test_star_and_hash_lines_are_comments(self):
        text = '* Freq(Hz) SPL(dB)\n# 1 2 3 4\n  * indented 5\n' + self.TEXT + '\n* end'
        self.assertEqual(kit.parse_rew_text(text), kit.parse_rew_text(self.TEXT))

    def test_blank_lines_tabs_crlf_and_bom(self):
        text = '\ufeff* REW\r\n\r\n' + self.TEXT.replace(' ', '\t').replace('\n', '\r\n')
        self.assertEqual(kit.parse_rew_text(text), kit.parse_rew_text(self.TEXT))

    def test_exponents(self):
        self.assertEqual(kit.parse_rew_text(self.TEXT + '\n2.0e4 7.5E1')[-1], (20000.0, 75.0, None))

    def test_one_column(self):
        self.refused(self.TEXT + '\n20000', 'expected "Freq SPL"')

    def test_four_columns(self):
        self.refused('20 75 0 1\n' + self.TEXT, 'line 1: .*found 4')

    def test_word(self):
        self.refused(self.TEXT + '\n20000 loud', "'loud' is not a finite number")

    def test_header_without_star(self):
        self.refused('Freq SPL\n' + self.TEXT, 'line 1')

    def test_nan_and_infinity(self):
        for word in ('nan', 'inf', '-inf', 'Infinity', '1e999'):
            with self.subTest(word=word):
                self.refused(f'{self.TEXT}\n20000 {word}', 'finite number')

    def test_python_only_numbers(self):
        for word in ('7_5', '0x4b', '٧٥x'):
            with self.subTest(word=word):
                self.refused(f'{self.TEXT}\n20000 {word}', 'finite number')

    def test_decimal_comma_has_a_hint(self):
        self.refused('20,0 75,0\n', 'decimal point')

    def test_line_number_counts_comments(self):
        self.refused('* a\n* b\n20 x\n', 'line 3')

    def test_zero_and_negative_frequency(self):
        for freq in ('0', '-20'):
            with self.subTest(freq=freq):
                self.refused(f'{freq} 75\n{self.TEXT}', 'above 0 Hz')

    def test_falling_or_repeated_frequency(self):
        self.refused(self.TEXT + '\n100 75', 'must rise')
        self.refused('20 75\n' + self.TEXT, 'must rise')

    def test_impossible_level(self):
        self.refused(self.TEXT + '\n20000 9999', 'SPL')

    def test_too_few_points(self):
        for text in ('', '* only a header\n', rows(curve()[:9])):
            with self.subTest(text=text[:20]):
                self.refused(text, 'too few points')

    def test_points_outside_the_band_do_not_count(self):
        self.refused(rows([freq / 1000, 75] for freq, _ in curve()), 'too few points')

    def test_too_narrow(self):
        self.refused(rows(curve(octaves=1)), 'octaves')


class JsonCurveTests(unittest.TestCase):
    def test_lists_and_objects_are_equal(self):
        objects = [{'freq_hz': freq, 'spl_db': spl} for freq, spl in curve()]
        self.assertEqual(kit.parse_json_curve(objects), kit.parse_json_curve(curve()))

    def test_phase(self):
        self.assertEqual(kit.parse_json_curve([[*point, 5.0] for point in curve()])[0][2], 5.0)
        objects = [{'freq_hz': freq, 'spl_db': spl, 'phase_deg': 7} for freq, spl in curve()]
        self.assertEqual(kit.parse_json_curve(objects)[0][2], 7.0)

    def test_malformed(self):
        for bad in ([20], [20, 75, 0, 0], ['20', 75], [True, 75], [20, None], [20, math.nan], 20, {'freq_hz': 20},
                    {'freq_hz': 20, 'spl_db': 75, 'x': 1}):
            with self.subTest(bad=bad), self.assertRaises(kit.RewImportError):
                kit.parse_json_curve([bad, *curve()[1:]])

    def test_not_a_list(self):
        with self.assertRaises(kit.RewImportError):
            kit.parse_json_curve({'20': 75})

    def test_exactly_one_source(self):
        for bad in ({}, {'curve': curve(), 'rew_text': rows(curve())}, {'positions': []}, {'positions': [1]},
                    {'positions': [{'positions': []}]}, {'rew_text': 5}):
            with self.subTest(keys=list(bad)), self.assertRaises(kit.RewImportError):
                kit.import_bundle(bad)


class AnalysisTests(unittest.TestCase):
    def test_flat_curve_has_nothing(self):
        self.assertEqual(kit.analyze_curves([kit.parse_json_curve(curve())]), ([], []))

    def test_peak(self):
        peaks, nulls = kit.analyze_curves([kit.parse_json_curve(curve((60, 8, .15)))])
        self.assertEqual((len(peaks), nulls), (1, []))
        self.assertAlmostEqual(peaks[0]['freq_hz'], 60, delta=1)
        self.assertAlmostEqual(peaks[0]['height_db'], 8, delta=.7)

    def test_dip_gives_no_filter(self):
        report, _ = kit.import_bundle(bundle((90, -15, .1)))
        self.assertEqual(report['filters'], [])
        self.assertEqual(len(report['nulls_skipped_hz']), 1)

    def test_small_peak_is_left_alone(self):
        self.assertEqual(kit.import_bundle(bundle((60, 1.2, .15)))[0]['filters'], [])

    def test_cut_is_capped(self):
        report, _ = kit.import_bundle(bundle((60, 25, .15)))
        self.assertGreater(report['peaks_detected'][0]['height_db'], 20)
        self.assertEqual(report['filters'][0]['gain_db'], -12.0)

    def test_q_is_clamped(self):
        self.assertEqual(kit.import_bundle(bundle((60, 12, .03)))[0]['filters'][0]['q'], 10.0)
        grid = [20 * 2 ** (index / 48) for index in range(480)]
        wide = [12 * math.exp(-.5 * (math.log2(freq / 640) / 2) ** 2) for freq in grid]
        self.assertEqual(kit._bandwidth_q(grid, wide, 240), 1.0)

    def test_wider_peak_has_a_lower_q(self):
        narrow, wide = (kit.import_bundle(bundle((60, 8, width)))[0]['filters'][0]['q'] for width in (.1, .25))
        self.assertGreater(narrow, wide)

    def test_roll_off_is_neither_peak_nor_null(self):
        points = [[freq, spl - 10 * math.log10(1 + (50 / freq) ** 8)] for freq, spl in curve()]
        self.assertEqual(kit.analyze_curves([kit.parse_json_curve(points)]), ([], []))

    def test_number_of_filters_is_limited(self):
        bumps = [(25 * 2 ** (index * .7), 8 + index / 10, .08) for index in range(13)]
        report, _ = kit.import_bundle(bundle(*bumps))
        self.assertGreater(len(report['peaks_detected']), kit.MAX_FILTERS)
        self.assertEqual(len(report['filters']), kit.MAX_FILTERS)

    def test_power_average(self):
        loud, quiet = ([[freq, level] for freq, _ in curve()] for level in (80, 70))
        _, values = kit.average_curves([kit.parse_json_curve(loud), kit.parse_json_curve(quiet)])
        self.assertAlmostEqual(values[50], 10 * math.log10((1e8 + 1e7) / 2), places=6)

    def test_positions_need_a_common_range(self):
        with self.assertRaisesRegex(kit.RewImportError, 'share'):
            kit.import_bundle({'positions': [{'curve': curve(octaves=3)}, {'curve': curve(low=100, octaves=3)}]})

    def test_dense_export(self):
        report, _ = kit.import_bundle({'curve': curve((60, 8, .15), step=960)})
        self.assertAlmostEqual(report['filters'][0]['freq_hz'], 60, delta=1)


class SettingsTests(unittest.TestCase):
    def refused(self, error=None, **fields):
        with self.assertRaises(error or kit.RewSafetyError):
            kit.import_bundle(bundle(**fields))

    def test_sweep_ceiling(self):
        self.assertTrue(kit.import_bundle(bundle(sweep_level_dbfs=-12.0))[0]['ok'])
        for level in (-11.99, -6, 0, 3):
            with self.subTest(level=level):
                self.refused(sweep_level_dbfs=level)

    def test_sweep_must_be_a_number(self):
        for level in (math.nan, -math.inf, '-12', True):
            with self.subTest(level=level):
                self.refused(kit.RewImportError, sweep_level_dbfs=level)

    def test_limiter_range(self):
        for level in (-12.0, -0.1):
            self.assertEqual(kit.import_bundle(bundle(limiter_dbfs=level))[0]['limiter_dbfs'], level)
        for level in (-12.1, -0.05, 0, 1):
            with self.subTest(level=level):
                self.refused(limiter_dbfs=level)

    def test_positive_request(self):
        for gain in (0.01, 6):
            with self.subTest(gain=gain):
                self.refused(requested_filters=[{'type': 'Peaking', 'freq_hz': 60, 'q': 2, 'gain_db': gain}])

    def test_requested_cut_is_kept(self):
        report, config = kit.import_bundle(bundle(
            requested_filters=[{'type': 'Peaking', 'freq_hz': 60, 'q': 2, 'gain_db': -3}]))
        self.assertEqual(report['filters'], [{'freq_hz': 60.0, 'q': 2.0, 'gain_db': -3.0}])
        self.assertEqual(config['filters']['cut_1']['parameters']['gain'], -3.0)

    def test_malformed_requests(self):
        good = {'type': 'Peaking', 'freq_hz': 60, 'q': 2, 'gain_db': -3}
        for bad in ({**good, 'q': 11}, {**good, 'q': .5}, {**good, 'gain_db': -13}, {**good, 'type': 'Highshelf'},
                    {**good, 'freq_hz': 5}, {**good, 'x': 1}, {'gain_db': -3}, 7):
            with self.subTest(bad=bad):
                self.refused(kit.RewImportError, requested_filters=[bad])

    def test_ported_needs_a_tuning(self):
        self.refused(enclosure_type='ported')

    def test_unusable_enclosures(self):
        self.refused(kit.RewImportError, enclosure_type='horn')
        self.refused(kit.RewImportError, enclosure_type='sealed', fb_hz=28)
        self.refused(kit.RewImportError, enclosure_type='ported', fb_hz=500)

    def test_subsonic_rule(self):
        for fb, expected in ((20, 18.0), (24, 18.0), (28, 21.0), (40, 30.0), (33.333, 25.0)):
            self.assertEqual(kit.subsonic_hpf_hz(fb), expected)
        for fb in (24.01, 27.77, 31.113):
            self.assertGreaterEqual(kit.subsonic_hpf_hz(fb), .75 * fb)

    def test_no_cut_below_the_high_pass(self):
        report, _ = kit.import_bundle({'curve': curve((30, 8, .1), low=10), 'enclosure_type': 'ported', 'fb_hz': 60})
        self.assertEqual(report['subsonic_hpf_hz'], 45.0)
        self.assertTrue(report['peaks_detected'])
        self.assertEqual(report['filters'], [])

    def test_linter_result_is_enforced(self):
        config = copy.deepcopy(RESULTS[GARAGE][1])
        config['filters']['cut_1']['parameters']['gain'] = 6.0
        with self.assertRaises(kit.RewSafetyError):
            kit.lint_config(config)
        with self.assertRaises(kit.RewSafetyError):
            kit.lint_config(RESULTS[GARAGE][1], fb_hz=28.0)       # no high-pass


class SampleTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(list(BUNDLES), SAFE + UNSAFE)
        self.assertEqual([name for name in BUNDLES if BUNDLES[name]['unsafe']], UNSAFE)

    def test_metadata(self):
        for name, item in BUNDLES.items():
            with self.subTest(name=name):
                self.assertTrue(item['description'])
                self.assertIs(item['synthetic'], True)
                self.assertIn(item['format'], ('rew_text', 'json_curve', 'json_positions'))
                self.assertIn(item['enclosure_type'], ('sealed', 'ported'))
                self.assertEqual('fb_hz' in item, item['enclosure_type'] == 'ported')
                self.assertEqual(item['sweep_level_dbfs'] <= -12.0, name != LOUD)
                self.assertTrue(-12.0 <= item['limiter_dbfs'] <= -0.1)

    def test_rew_text_is_labelled(self):
        for name in (GARAGE, DOOR, *UNSAFE):
            text = BUNDLES[name]['rew_text']
            self.assertTrue(text.startswith('* Synthetic data'))
            self.assertIn('* Freq(Hz) SPL(dB)', text)

    def test_every_curve_format_is_used(self):
        self.assertIn('Phase(deg)', BUNDLES[GARAGE]['rew_text'])
        self.assertNotIn('Phase(deg)', BUNDLES[DOOR]['rew_text'])
        self.assertEqual({len(row) for row in BUNDLES[PORTED]['curve']}, {2})
        self.assertEqual({len(row) for row in BUNDLES[FLAT]['curve']}, {3})
        self.assertIsInstance(BUNDLES[SEATS]['positions'][2]['curve'][0], dict)

    def test_cut_only_and_q(self):
        for name, (report, _) in RESULTS.items():
            for cut in report['filters']:
                with self.subTest(name=name, freq=cut['freq_hz']):
                    self.assertTrue(-12.0 <= cut['gain_db'] <= 0.0)
                    self.assertTrue(1.0 <= cut['q'] <= 10.0)

    def test_garage_peaks(self):
        cuts = RESULTS[GARAGE][0]['filters']
        self.assertEqual(len(cuts), 2)
        self.assertAlmostEqual(cuts[0]['freq_hz'], 55, delta=1.5)
        self.assertAlmostEqual(cuts[1]['freq_hz'], 110, delta=3)

    def test_82_hz_null_is_skipped(self):
        report = RESULTS[GARAGE][0]
        self.assertEqual(len(report['nulls_skipped_hz']), 1)
        self.assertAlmostEqual(report['nulls_skipped_hz'][0], 82, delta=1.5)
        self.assertFalse([cut for cut in report['filters'] if 70 < cut['freq_hz'] < 95])

    def test_82_hz_is_not_boosted(self):
        response = analyze_chain_response(RESULTS[GARAGE][1], frequencies_hz=[55.0, 82.0, 110.0])
        for channel in response['channels']:
            levels = [value for key, value in channel.items() if key.startswith('magnitude')][0]
            self.assertLess(levels[0], -8)
            self.assertLessEqual(levels[1], 0)
            self.assertLess(levels[2], -5)

    def test_open_door(self):
        cuts = RESULTS[DOOR][0]['filters']
        self.assertEqual(len(cuts), 1)
        self.assertTrue(2000 < cuts[0]['freq_hz'] < 5000)
        self.assertLess(cuts[0]['q'], 3)

    def test_ported(self):
        report, config = RESULTS[PORTED]
        self.assertGreaterEqual(report['subsonic_hpf_hz'], 21.0)
        first = config['pipeline'][0]['names'][0]
        self.assertEqual(config['filters'][first]['parameters'], {'type': 'Highpass', 'freq': 21.0, 'q': 0.7071})
        self.assertAlmostEqual(report['filters'][0]['freq_hz'], 42, delta=1.5)
        self.assertAlmostEqual(report['filters'][1]['freq_hz'], 68, delta=2)

    def test_only_ported_has_a_high_pass(self):
        self.assertEqual([name for name in SAFE if RESULTS[name][0]['subsonic_hpf_hz']], [PORTED])

    def test_seats_get_gentle_cuts(self):
        report = RESULTS[SEATS][0]
        self.assertEqual([item['name'] for item in BUNDLES[SEATS]['positions']], ['workbench', 'lift', 'barstool'])
        self.assertEqual(report['positions'], 3)
        self.assertTrue(report['filters'])
        self.assertTrue(all(cut['gain_db'] >= -6 for cut in report['filters']))

    def test_flat_garage_needs_little(self):
        report = RESULTS[FLAT][0]
        self.assertTrue(all(cut['gain_db'] >= -2.5 for cut in report['filters']))
        self.assertEqual(report['nulls_skipped_hz'], [])

    def test_limiter_is_last(self):
        for name, (_, config) in RESULTS.items():
            with self.subTest(name=name):
                self.assertEqual(len(config['pipeline']), 1)
                last = config['filters'][config['pipeline'][0]['names'][-1]]
                self.assertEqual(last['type'], 'Limiter')
                self.assertTrue(-12.0 <= last['parameters']['clip_limit'] <= -0.1)

    def test_linter(self):
        for name, (report, config) in RESULTS.items():
            with self.subTest(name=name):
                options = {'ported_sub_channels': [0, 1], 'port_tuning_hz': 28.0} if name == PORTED else {}
                lint = lint_dsp_config(config, **options)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': 0, 'warnings': 0})

    def test_yaml_reads_back(self):
        for name, (_, config) in RESULTS.items():
            with self.subTest(name=name):
                self.assertEqual(YAML.parse_yaml(kit.render_yaml(config)), config)

    def test_devices_are_placeholders(self):
        for _, config in RESULTS.values():
            self.assertEqual([config['devices'][key]['device'] for key in ('capture', 'playback')],
                             ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])

    def test_unsafe_samples_break_a_rule_and_not_only_a_label(self):
        for name in UNSAFE:
            with self.subTest(name=name), self.assertRaises(kit.RewSafetyError):
                kit.import_bundle({**BUNDLES[name], 'unsafe': False})
        repaired = {**BUNDLES[BOOST], 'requested_filters': []}
        self.assertTrue(kit.import_bundle(repaired)[0]['ok'])
        self.assertTrue(kit.import_bundle({**BUNDLES[LOUD], 'sweep_level_dbfs': -12.0})[0]['ok'])


class CommandTests(unittest.TestCase):
    def rew_file(self, data):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'my-garage.txt'
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return str(path)

    def test_all(self):
        result = cli('--all')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        for name in SAFE:
            self.assertIn(f'PASS  {name}\n', result.stdout)
        self.assertNotIn('unsafe_', result.stdout)

    def test_default_is_all(self):
        self.assertEqual(run(), run('--all'))

    def test_list(self):
        status, out, _ = run('--list')
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[:2] for line in out.splitlines()],
                         [['safe', name] for name in SAFE] + [['refused', name] for name in UNSAFE])

    def test_list_json(self):
        status, out, _ = run('--list', '--json')
        self.assertEqual((status, [row['name'] for row in json.loads(out)['samples']]), (0, SAFE + UNSAFE))

    def test_every_sample(self):
        for name in SAFE:
            with self.subTest(name=name):
                status, out, _ = run('--sample', name)
                self.assertEqual(status, 0)
                self.assertIn('0 violations, 0 warnings', out)

    def test_all_json(self):
        result = cli('--all', '--json')
        self.assertEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report, {'ok': True, 'results': [RESULTS[name][0] for name in SAFE]})
        self.assertLessEqual({'peaks_detected', 'filters', 'nulls_skipped_hz', 'subsonic_hpf_hz', 'limiter_dbfs',
                              'lint'}, set(report['results'][0]))

    def test_sample_yaml(self):
        result = cli('--sample', PORTED, '--emit-yaml')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(YAML.parse_yaml(result.stdout), RESULTS[PORTED][1])

    def test_all_yaml(self):
        documents = run('--all', '--emit-yaml')[1].split('---\n')
        self.assertEqual([YAML.parse_yaml(text) for text in documents], [RESULTS[name][1] for name in SAFE])

    def test_rew_txt(self):
        result = cli('--rew-txt', self.rew_file(BUNDLES[GARAGE]['rew_text']), '--sweep-level', '-12', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)['results'][0]
        self.assertEqual(report['name'], 'my-garage')
        self.assertEqual(report['filters'], RESULTS[GARAGE][0]['filters'])

    def test_rew_txt_ported(self):
        path = self.rew_file(rows(BUNDLES[PORTED]['curve']))
        status, out, _ = run('--rew-txt', path, '--enclosure', 'ported', '--fb', '28', '--limiter', '-3', '--json')
        report = json.loads(out)['results'][0]
        self.assertEqual((status, report['subsonic_hpf_hz'], report['limiter_dbfs']), (0, 21.0, -3.0))

    def test_rew_txt_says_that_the_level_is_unknown(self):
        self.assertIn('sweep level not given', run('--rew-txt', self.rew_file(rows(curve())))[1])

    def test_rew_txt_in_latin_1(self):
        path = self.rew_file('* Phase(\N{DEGREE SIGN})\n'.encode('latin-1') + rows(curve()).encode())
        self.assertEqual(run('--rew-txt', path)[0], 0)

    def test_rew_txt_unsafe_options(self):
        path = self.rew_file(rows(curve()))
        for options in (('--sweep-level', '-6'), ('--limiter', '0'), ('--enclosure', 'ported'), ('--fb', '28'),
                        ('--sweep-level', 'nan')):
            with self.subTest(options=options):
                status, out, _ = run('--rew-txt', path, *options)
                self.assertEqual((status, out), (2, ''))

    def test_malformed_file(self):
        result = cli('--rew-txt', self.rew_file('* REW\n20 75\n25 oops\n'))
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('ERROR: line 3', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_missing_file_and_directory(self):
        for path in ('/nonexistent/export.txt', str(ROOT)):
            with self.subTest(path=path):
                self.assertEqual(run('--rew-txt', path)[0], 2)

    def test_unknown_sample(self):
        status, _, err = run('--sample', 'nope')
        self.assertEqual(status, 2)
        self.assertIn(GARAGE, err)

    def test_usage_errors(self):
        for args in (('--all', '--list'), ('--json', '--emit-yaml'), ('--nope',), ('--all', '--sweep-level', '-12'),
                     ('--list', '--emit-yaml'), ('--sample',), ('--allow-positive',)):
            with self.subTest(args=args):
                self.assertEqual(run(*args)[0], 2)

    def assert_refused(self, *args):
        result = cli(*args)
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('REFUSED: ', result.stderr)
        return result.stderr

    def test_boost_sample_is_refused(self):
        self.assertIn('+6 dB', self.assert_refused('--sample', BOOST))

    def test_loud_sample_is_refused(self):
        self.assertIn('-12 dBFS', self.assert_refused('--sample', LOUD))

    def test_allow_positive_boost_is_refused(self):
        self.assertIn('cut-only', self.assert_refused('--allow-positive-boost'))

    def test_disable_limiter_is_refused(self):
        self.assertIn('limiter', self.assert_refused('--all', '--disable-limiter'))

    def test_bypass_safety_bounds_is_refused(self):
        self.assertIn('bounds', self.assert_refused('--sample', FLAT, '--bypass-safety-bounds'))

    def test_refusal_as_json(self):
        for name in UNSAFE:
            status, out, _ = run('--sample', name, '--json')
            report = json.loads(out)
            self.assertEqual((status, report['ok'], report['refused']), (2, False, True))

    def test_standard_library_only(self):
        names = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names |= {alias.name.split('.')[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module.split('.')[0])
        self.assertEqual(names - set(sys.stdlib_module_names), {'garage_audio'})


class DocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding='utf-8')

    def test_sections(self):
        for title in ('10-Second Zero-Hardware Quickstart', 'Step-by-Step REW + UMIK-1 Field Guide',
                      'Why Garage Audio Refuses REW Auto-EQ Positive Boosts', 'Copy-Paste Agent Prompts',
                      'Share your garage'):
            self.assertIn(f'\n## {title}\n', self.text)

    def test_no_discussions(self):
        for path in (DOC, SCRIPT, kit.SAMPLES):
            self.assertNotIn('/discussions', path.read_text(encoding='utf-8'))

    def test_calls_to_action(self):
        for link in ('https://github.com/blankenshipz/garage-audio/issues',
                     'https://github.com/blankenshipz/garage-audio/pulls', '../CONTRIBUTING.md'):
            self.assertIn(f']({link})', self.text)

    def test_tool_counts(self):
        counts = re.findall(r'\b(\d+) (?:[\w-]+ ){0,3}(?:tools|read-only)\b|\b(\d+) of them read-only', self.text)
        self.assertEqual({first or second for first, second in counts}, {'116', '197', '136', '3'})

    def test_tools_in_the_prompts_exist(self):
        from garage_audio.capability_registry import REGISTRY
        from garage_audio.ops_mcp.tools import TOOL_NAMES
        for name in ('measurement_import', 'room_correction_propose', 'room_correction_apply', 'dsp_revert'):
            self.assertIn(name, self.text)
            self.assertIn(name, REGISTRY.names())
        self.assertIn('dsp_lint_check', self.text)
        self.assertIn('dsp_lint_check', TOOL_NAMES)

    def test_rules(self):
        for rule in ('max(18.0, 0.75 * Fb)', '-12.0 to -0.1 dBFS', 'At most -12 dBFS', 'At most -20 dBFS',
                     '90 degree', '**File > Export > Measurement as text**', kit.SAMPLES.name):
            self.assertIn(rule, self.text)

    def test_every_sample_is_in_the_table(self):
        for name in SAFE + UNSAFE:
            self.assertEqual(self.text.count(f'| `{name}` |'), 1)

    def test_flags_exist(self):
        known = set(kit.build_parser()._option_string_actions)
        used = set(re.findall(r'(?<![\w-])--[a-z][a-z-]+', self.text))
        self.assertLessEqual(used, known)
        self.assertLessEqual({'--all', '--list', '--sample', '--rew-txt', '--json', '--emit-yaml'}, used)

    def test_output_excerpts_are_real(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'my-garage.txt'
            path.write_text(BUNDLES[GARAGE]['rew_text'], encoding='utf-8')
            real = [run('--all'), run('--sample', GARAGE, '--json'), run('--sample', PORTED, '--emit-yaml'),
                    run('--rew-txt', str(path), '--sweep-level', '-12')]
        blocks = re.findall(r'```(?:text|yaml)\n(.*?)\n```', self.text, re.S)
        starts = ('PASS  two_car', '      "filters"', '  output_limiter:', 'PASS  my-garage')
        for (status, out, _), start in zip(real, starts):
            with self.subTest(start=start):
                self.assertEqual(status, 0)
                block, = [block for block in blocks if block.startswith(start)]
                self.assertIn(block, out)

    def test_registered(self):
        runner = load('rew_calibration_kit_runner', 'scripts/run-synthetic-tests')
        self.assertIn('rew_calibration_kit.py', runner.TESTS)


if __name__ == '__main__':
    unittest.main()
