"""Baffle step and boundary engine. Offline. camilladsp --check uses an installed binary or the one in vendor/dsp."""
import ast
import contextlib
import copy
import hashlib
import io
import itertools
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import baffle_step_boundary_engine as engine  # noqa: E402
from garage_audio import sbir_reflection_advisor as sbir  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = ROOT / 'garage_audio' / 'baffle_step_boundary_engine.py'
VENDOR = ROOT / 'vendor' / 'dsp'
ARCHIVE = 'camilladsp-linux-amd64-v4.1.3.tar.gz'
INSTALLED = Path('/opt/garage-audio/dsp')       # where the container and CI install it
UNSAFE = 'unsafe-boost-attempt'
SAFE = tuple(name for name in engine.PRESETS if name != UNSAFE)
WIDTHS = (0.10, 0.16, 0.20, 0.23, 0.30, 0.46, 1.0)
DISTANCES = (0.05, 0.15, 0.20, 0.30, 0.50, 0.80, 1.20, 2.0, 5.0)
FREQUENCIES = (10, 20, 40, 80, 125, 250, 500, 1000, 4000, 20000)
NAN, INF = math.nan, math.inf
NOT_NUMBERS = (True, False, NAN, INF, -INF, '1', [1], {}, 10 ** 400, 1j)
# Parameter, the values that are safe at the limit and those just outside.
EDGES = (('limiter_dbfs', (-12, -12.0, -6.0, -0.1), (-12.001, -12.1, -0.099, 0, 0.0, 3)),
         ('tweeter_hpf_hz', (800, 800.0, 2000), (799.9, 799.999, 100)),
         ('sub_delay_ms', (0, 0.0, 10, 20, 20.0), (-0.001, -5, 20.001, 25)),
         ('play_minutes', (1, 240, 240.0), (240.001, 241, 1000)),
         ('sweep_ceiling_dbfs', (-12, -12.0, -40), (-11.9, -11.999, 0)),
         ('identify_ceiling_dbfs', (-20, -20.0, -40), (-19.9, -19.999, -12, 0)),
         ('requested_shelf_gain_db', (0, 0.0, -0.1, -12), (0.001, 0.1, 6, 12)))
LAYOUT_VALUES = tuple({'layout': name, **({'tweeter_hpf_hz': 2000.0} if biamped else {}),
                       **({'sub_delay_ms': 7.5} if sub else {})}
                      for name, (biamped, sub) in engine.LAYOUTS.items())


def camilla_environment():
    library = INSTALLED / 'lib'
    return dict(os.environ, LD_LIBRARY_PATH=str(library)) if library.is_dir() else None


def find_camilladsp(folder):
    """(a camilladsp that starts, '') from PATH, the installation or vendor/dsp, or (None, the reasons)."""
    def unpacked():
        data = (VENDOR / ARCHIVE).read_bytes()
        sums = dict(reversed(line.split()) for line in (VENDOR / 'SHA256SUMS').read_text().splitlines())
        if hashlib.sha256(data).hexdigest() != sums[ARCHIVE]:
            raise AssertionError(f'{ARCHIVE} does not match SHA256SUMS')
        path = Path(folder) / 'camilladsp'
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            path.write_bytes(archive.extractfile('camilladsp').read())
        path.chmod(0o700)
        return path

    reasons = []
    for label, locate in (('PATH', lambda: shutil.which('camilladsp')),
                          ('installed', lambda: INSTALLED / 'camilladsp'), ('vendored', unpacked)):
        try:
            path = locate()
            if path is None:
                raise FileNotFoundError('not found')
            done = subprocess.run([str(path), '--version'], capture_output=True, timeout=60, env=camilla_environment())
            if done.returncode == 0:
                return str(path), ''
            reasons.append(f'{label}: exit {done.returncode}')
        except (OSError, subprocess.SubprocessError) as error:
            reasons.append(f'{label}: {type(error).__name__}')
    return None, ', '.join(reasons)


def generate(case, stem, rows, check):
    """One test method ``test_<stem>_<number>_<row>`` for each row, so that unittest counts and names them."""
    for index, row in enumerate(rows):
        def test(self, row=row):
            check(self, *row)

        words = '_'.join(str(item)[:24] for item in row)
        name = f'test_{stem}_{index:03}_' + ''.join(char if char.isalnum() else '_' for char in words)
        test.__name__, test.__qualname__ = name, f'{case.__name__}.{name}'
        test.__doc__ = None
        if hasattr(case, name):
            raise AssertionError(name)
        setattr(case, name, test)


def read_yaml(text):
    """The subset of YAML that the engine writes."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()
             if line.strip() and not line.startswith('#')]

    def scalar(value):
        if value.startswith('['):
            return [scalar(item) for item in value[1:-1].split(', ')]
        try:
            return json.loads(value)
        except ValueError:
            return value

    def block(at, indent):
        if lines[at][1].startswith('- '):
            result = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = (indent + 2, lines[at][1][2:])
                item, at = block(at, indent + 2)
                result.append(item)
            return result, at
        result = {}
        while at < len(lines) and lines[at][0] == indent and not lines[at][1].startswith('- '):
            key, _, value = lines[at][1].partition(':')
            at += 1
            if value:
                result[key] = scalar(value.strip())
            else:
                result[key], at = block(at, lines[at][0])
        return result, at

    return block(0, 0)[0]


class Case(unittest.TestCase):
    def refused(self, start, function, *args, **kwargs):
        with self.assertRaises(ValueError) as caught:
            function(*args, **kwargs)
        self.assertIsInstance(caught.exception, engine.BaffleStepBoundaryError)
        self.assertTrue(str(caught.exception).startswith(start), str(caught.exception))
        return caught.exception

    def cuts(self, filters):
        for item in filters:
            self.assertLessEqual(item['gain_db'], 0)
            self.assertGreaterEqual(item['gain_db'], -12)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = engine.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def input_file(self, content):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'input.json'
        path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())
        return str(path)


class BaffleStepTests(Case):
    def test_center(self):
        for width, freq in ((0.23, 500), (0.115, 1000), (0.46, 250), (1.0, 115), (0.20, 575)):
            with self.subTest(width=width):
                self.assertAlmostEqual(engine.baffle_step_frequency_hz(width), freq, places=9)

    def test_edges(self):
        for width in WIDTHS:
            with self.subTest(width=width):
                low, high = engine.baffle_step_edges_hz(width)
                self.assertAlmostEqual(engine.baffle_step_response_db(low, width), 5.4)
                self.assertAlmostEqual(engine.baffle_step_response_db(high, width), 0.6)

    def test_half_of_the_step_at_the_center(self):
        for width in WIDTHS:
            with self.subTest(width=width):
                center = engine.baffle_step_frequency_hz(width)
                self.assertAlmostEqual(engine.baffle_step_response_db(center, width), 3)
                self.assertAlmostEqual(engine.baffle_diffraction_loss_db(center, width), -3)

    def test_lift_falls_and_is_bounded(self):
        for width in WIDTHS:
            values = [engine.baffle_step_response_db(freq, width) for freq in FREQUENCIES]
            for freq, value, after in zip(FREQUENCIES, values, values[1:]):
                with self.subTest(width=width, freq=freq):
                    self.assertTrue(0 < after < value < 6)

    def test_free_standing_low_end_is_down(self):
        self.assertAlmostEqual(engine.baffle_diffraction_loss_db(1, 0.23), -6, places=3)
        self.assertAlmostEqual(engine.baffle_diffraction_loss_db(100000, 0.23), 0, places=3)
        for width, freq in itertools.product(WIDTHS, FREQUENCIES):
            with self.subTest(width=width, freq=freq):
                self.assertLess(engine.baffle_diffraction_loss_db(freq, width), 0)


class LoadingTests(Case):
    def test_order_and_bounds_of_the_regimes(self):
        for distance, freq in itertools.product(DISTANCES, FREQUENCIES):
            with self.subTest(distance=distance, freq=freq):
                gains = [engine.boundary_loading_gain_db(freq, regime, distance) for regime in engine.REGIMES]
                self.assertEqual(gains[0], 0)
                self.assertEqual(gains, sorted(set(gains)))
                for count, gain in enumerate(gains):
                    self.assertLessEqual(gain, 6 * count)

    def test_low_frequency_limit(self):
        for regime, limit in (('free_space', 0), ('half_space', 6), ('quarter_space', 12), ('eighth_space', 18)):
            with self.subTest(regime=regime):
                self.assertAlmostEqual(engine.boundary_loading_gain_db(0.1, regime, 0.1), limit, places=3)

    def test_falls_with_frequency(self):
        for regime, distance in itertools.product(list(engine.REGIMES)[1:], DISTANCES):
            with self.subTest(regime=regime, distance=distance):
                gains = [engine.boundary_loading_gain_db(freq, regime, distance) for freq in FREQUENCIES]
                self.assertEqual(gains, sorted(set(gains), reverse=True))

    def test_falls_with_distance(self):
        for regime, freq in itertools.product(list(engine.REGIMES)[1:], FREQUENCIES):
            with self.subTest(regime=regime, freq=freq):
                gains = [engine.boundary_loading_gain_db(freq, regime, distance) for distance in DISTANCES]
                self.assertEqual(gains, sorted(set(gains), reverse=True))

    def test_half_at_an_eighth_of_the_wavelength(self):
        """The same corner as the low shelf of sbir_reflection_advisor."""
        for distance in DISTANCES:
            with self.subTest(distance=distance):
                self.assertAlmostEqual(engine.boundary_loading_gain_db(343 / (8 * distance), 'half_space', distance), 3)

    def test_free_space_needs_no_distance(self):
        self.assertEqual(engine.boundary_loading_gain_db(50, 'free_space'), 0)
        self.refused('distance_m:', engine.boundary_loading_gain_db, 50, 'half_space')

    def test_bad_regime(self):
        for value in ('corner', None, 1, True, ['half_space']):
            with self.subTest(value=value):
                self.refused('regime:', engine.boundary_loading_gain_db, 50, value, 1)

    def test_regime_of_a_placement(self):
        near = {'front_wall_m': 0.2, 'side_wall_m': 0.3, 'floor_m': 0.5, 'ceiling_m': 0.5}
        for count, regime in ((0, 'free_space'), (1, 'half_space'), (2, 'quarter_space'), (3, 'eighth_space'),
                              (4, 'eighth_space')):
            with self.subTest(count=count):
                loading = engine.analyze_placement(baffle_width_m=0.2, **dict(list(near.items())[:count]))['loading']
                self.assertEqual(loading['regime'], regime)
                self.assertLessEqual(loading['coherent_gain_db'], 18)
                self.assertAlmostEqual(loading['practical_gain_db'], loading['coherent_gain_db'] / 2, places=2)

    def test_the_regime_fits_the_gain(self):
        for name, regime in (('corner-shelf-bookshelf', 'eighth_space'), ('workbench-wall-bracket', 'quarter_space'),
                             ('free-standing-two-car-garage', 'half_space'), ('driveway-open-bay', 'free_space'),
                             ('flush-soffit-woodshop', 'quarter_space'), ('under-cabinet-monitor', 'eighth_space')):
            with self.subTest(name=name):
                self.assertEqual(engine.analyze_placement(name)['loading']['regime'], regime)
        wide = engine.analyze_placement(baffle_width_m=3, mounting='flush')['loading']
        self.assertEqual(wide['regime'], 'half_space')

    def test_flush(self):
        report = engine.analyze_placement(baffle_width_m=0.23, mounting='flush')
        self.assertEqual((report['loading']['regime'], report['boundaries']), ('half_space', []))
        for row in report['curve']:
            with self.subTest(freq=row['freq_hz']):
                self.assertEqual(row['coherent_loading_db'], row['baffle_step_lift_db'])
        self.refused('front_wall_m:', engine.analyze_placement, baffle_width_m=0.2, mounting='flush', front_wall_m=1)


class SbirTests(Case):
    def test_known(self):
        self.assertAlmostEqual(engine.sbir_null_hz(0.5), 171.5)
        self.assertAlmostEqual(engine.sbir_peak_hz(0.5), 343)

    def test_formula_and_the_other_advisor(self):
        speed = sbir.speed_of_sound(20)
        for distance in DISTANCES:
            with self.subTest(distance=distance):
                self.assertAlmostEqual(engine.sbir_null_hz(distance), 343 / (4 * distance))
                self.assertAlmostEqual(engine.sbir_peak_hz(distance), 343 / (2 * distance))
                self.assertAlmostEqual(engine.sbir_null_hz(distance, speed), sbir.quarter_wave_nulls_hz(distance)[0])
                self.assertAlmostEqual(engine.sbir_peak_hz(distance, speed), sbir.half_wave_peaks_hz(distance)[0])

    def test_critical_band(self):
        for name, (freq, critical) in itertools.product(engine.BOUNDARIES, (
                (79.9, False), (80, True), (150, True), (300, True), (300.1, False))):
            with self.subTest(name=name, freq=freq):
                report = engine.analyze_placement(baffle_width_m=0.2, **{name: 343 / (4 * freq)})
                self.assertEqual(report['boundaries'][0]['critical_null'], critical)
                self.assertEqual(report['status'], 'WARN' if critical else 'PASS')

    def test_the_advice_is_to_move(self):
        for name in engine.BOUNDARIES:
            with self.subTest(name=name):
                finding = engine.analyze_placement(baffle_width_m=0.2, **{name: 0.6})['findings'][0]
                self.assertEqual(finding['code'], 'NULL_IN_MID_BASS')
                for text in ('0.20 m', '1.20 m', 'Never boost a null'):
                    self.assertIn(text, finding['recommendation'])

    def test_the_advised_distances_work(self):
        for name, distance in itertools.product(engine.BOUNDARIES, (0.19, 0.20, 1.20, 1.21)):
            with self.subTest(name=name, distance=distance):
                self.assertEqual(engine.analyze_placement(baffle_width_m=0.2, **{name: distance})['status'], 'PASS')


class CompensationTests(Case):
    def test_presets(self):
        for name in SAFE:
            with self.subTest(name=name):
                filters = engine.compensation_filters(name)
                self.cuts(filters)
                self.assertEqual(filters, engine.analyze_placement(name)['compensation']['filters'])

    def test_many_placements(self):
        for front, side, floor, voiced in itertools.product((None, 0.1, 0.4, 1.0, 3.0), (None, 0.2, 0.9),
                                                            (None, 0.15, 1.5), (True, False)):
            with self.subTest(front=front, side=side, floor=floor, voiced=voiced):
                filters = engine.compensation_filters(baffle_width_m=0.2, front_wall_m=front, side_wall_m=side,
                                                      floor_m=floor, voiced_for_free_space=voiced)
                self.cuts(filters)
                for item in filters:
                    self.assertTrue(20 <= item['freq_hz'] <= 500)
                    self.assertLessEqual(item['q'], 0.7 if item['type'] == 'Lowshelf' else 2)

    def test_weak_bass_gets_no_filter(self):
        for voiced, width in itertools.product((True, False), WIDTHS):
            with self.subTest(voiced=voiced, width=width):
                self.assertEqual(engine.compensation_filters(baffle_width_m=width, voiced_for_free_space=voiced), [])

    def test_soffit_fills_the_step_of_an_uncorrected_speaker(self):
        for width in WIDTHS:
            with self.subTest(width=width):
                values = {'baffle_width_m': width, 'mounting': 'flush'}
                self.assertEqual(engine.compensation_filters(voiced_for_free_space=False, **values), [])
                self.assertEqual(engine.compensation_filters(**values)[0]['type'], 'Lowshelf')

    def test_a_corner_is_cut_more_than_a_wall(self):
        wall = engine.compensation_filters(baffle_width_m=0.2, front_wall_m=0.15)[0]
        corner = engine.compensation_filters(baffle_width_m=0.2, front_wall_m=0.15, side_wall_m=0.15, floor_m=0.15)[0]
        self.assertLess(corner['gain_db'], 2.9 * wall['gain_db'])

    def test_peaks(self):
        for values, expected in (({'front_wall_m': 1.0}, [(171.5, -3.0)]),
                                 ({'front_wall_m': 1.0, 'side_wall_m': 1.0}, [(171.5, -4.5)]),
                                 ({'front_wall_m': 1.0, 'side_wall_m': 1.0, 'floor_m': 1.0}, [(171.5, -6.0)]),
                                 ({'front_wall_m': 1.0, 'side_wall_m': 0.5}, [(343.0, -3.0)]),   # a null at 171.5 Hz
                                 ({'front_wall_m': 0.2}, []), ({'front_wall_m': 3.0}, [])):
            with self.subTest(values=values):
                peaks = [(item['freq_hz'], item['gain_db']) for item in
                         engine.compensation_filters(baffle_width_m=0.2, **values) if item['type'] == 'Peaking']
                self.assertEqual(peaks, expected)

    def test_requested_shelf(self):
        for gain in (-0.1, -3, -8.76):
            with self.subTest(gain=gain):
                shelf = engine.compensation_filters('corner-shelf-bookshelf', requested_shelf_gain_db=gain)[0]
                self.assertEqual((shelf['type'], shelf['gain_db']), ('Lowshelf', gain))
        self.assertNotIn('Lowshelf', [item['type'] for item in engine.compensation_filters(
            'corner-shelf-bookshelf', requested_shelf_gain_db=0)])

    def test_a_requested_shelf_is_limited_to_the_lift(self):
        report = engine.analyze_placement(UNSAFE, requested_shelf_gain_db=-12)
        self.assertEqual(report['status'], 'WARN')
        self.assertIn('SHELF_LIMITED', [item['code'] for item in report['findings']])
        self.assertEqual(report['compensation']['filters'][0]['gain_db'], -3.14)
        self.assertLessEqual(3.14, report['loading']['practical_excess_db'])
        for voiced in (True, False):                                # no lift: nothing to cut
            with self.subTest(voiced=voiced):
                self.assertEqual(engine.compensation_filters(baffle_width_m=0.2, voiced_for_free_space=voiced,
                                                             requested_shelf_gain_db=-6), [])

    def test_boosts_are_refused_everywhere(self):
        for name, gain in itertools.product(SAFE, (0.001, 1, 6, 12, 200)):
            with self.subTest(name=name, gain=gain):
                report = engine.analyze_placement(name, requested_shelf_gain_db=gain)
                self.assertEqual((report['status'], report['ok'], report['compensation']['filters'],
                                  report['compensation']['refused']), ('FAIL', False, [], True))
                for function in (engine.compensation_filters, engine.build_camilladsp_config):
                    with self.assertRaises(engine.BaffleStepSafetyError):
                        function(name, requested_shelf_gain_db=gain)

    def test_assert_cut_only(self):
        self.assertEqual(engine.assert_cut_only([{'gain_db': 0}, {'gain_db': -12}]), [{'gain_db': 0}, {'gain_db': -12}])
        for gain in (0.0001, 6, -12.1, *NOT_NUMBERS):
            with self.subTest(gain=gain):
                self.refused('filters[0].gain_db:', engine.assert_cut_only, [{'gain_db': gain}])


class SafetyTests(Case):
    def values(self, name, value):
        values = {'baffle_width_m': 0.2, 'front_wall_m': 0.15, 'layout': 'biamp_sub', 'tweeter_hpf_hz': 2000}
        return {**values, name: value}

    def test_limits(self):
        for name, safe, unsafe in EDGES:
            for value in safe:
                with self.subTest(name=name, safe=value):
                    self.assertEqual(engine.safety_findings(**{name: value}), [])
                    limited = (name, value) == ('requested_shelf_gain_db', -12)      # safe, but deeper than the lift
                    self.assertEqual(engine.analyze_placement(**self.values(name, value))['status'],
                                     'WARN' if limited else 'PASS')
                    engine.build_camilladsp_config(**self.values(name, value))
            for value in unsafe:
                with self.subTest(name=name, unsafe=value):
                    finding, = engine.safety_findings(**{name: value})
                    self.assertEqual(finding['status'], 'FAIL')
                    self.assertTrue(finding['message'].startswith(name))
                    self.assertEqual(engine.analyze_placement(**self.values(name, value))['status'], 'FAIL')
                    self.refused(name, engine.build_camilladsp_config, **self.values(name, value))

    def test_every_limit_is_tested(self):
        self.assertEqual({name for name, *_ in EDGES}, set(engine.SAFETY_LIMITS))

    def test_the_tweeter_highpass_is_mandatory(self):
        for layout in ('biamp', 'biamp_sub'):
            with self.subTest(layout=layout):
                report = engine.analyze_placement(baffle_width_m=0.2, layout=layout)
                self.assertEqual(report['findings'][0]['code'], 'TWEETER_HPF_MISSING')
                self.assertEqual(report['status'], 'FAIL')
                self.refused('tweeter_hpf_hz:', engine.build_camilladsp_config, baffle_width_m=0.2, layout=layout)
        self.assertEqual(len(engine.safety_findings(biamped=True)), 1)

    def test_unused_settings_warn(self):
        for values in ({'tweeter_hpf_hz': 2000}, {'sub_delay_ms': 5}):
            with self.subTest(values=values):
                report = engine.analyze_placement(baffle_width_m=0.2, **values)
                self.assertIn('UNUSED_SETTING', [item['code'] for item in report['findings']])


class InvalidTests(Case):
    def test_not_numbers(self):
        for name, value in itertools.product([name for name in engine.DEFAULTS if name in engine.LIMITS], NOT_NUMBERS):
            with self.subTest(name=name, value=str(value)[:20]):
                self.refused(name + ':', engine.analyze_placement, **{'baffle_width_m': 0.2, name: value})

    def test_out_of_range(self):
        for name in ('baffle_width_m', *engine.BOUNDARIES, 'play_minutes', 'tweeter_hpf_hz', 'speed_of_sound_mps'):
            for value in (0, 0.0, -0.0, -1, 1e9):
                with self.subTest(name=name, value=value):
                    self.refused(name + ':', engine.analyze_placement, **{'baffle_width_m': 0.2, name: value})

    def test_functions(self):
        for value in (*NOT_NUMBERS, None, 0, -1):
            with self.subTest(value=str(value)[:20]):
                self.refused('baffle_width_m:', engine.baffle_step_frequency_hz, value)
                self.refused('freq_hz:', engine.baffle_step_response_db, value, 0.2)
                self.refused('distance_m:', engine.sbir_null_hz, value)
                self.refused('distance_m:', engine.sbir_peak_hz, value)
                self.refused('speed_of_sound_mps:', engine.sbir_null_hz, 1, value)
                self.refused('distance_m:', engine.boundary_loading_gain_db, 50, 'half_space', value or 0)

    def test_choices(self):
        for name in ('mounting', 'layout', 'sample_rate_hz', 'voiced_for_free_space'):
            for value in ('x', 1, 48000.0, [], {}, NAN):
                with self.subTest(name=name, value=value):
                    self.refused(name + ':', engine.analyze_placement, **{'baffle_width_m': 0.2, name: value})

    def test_missing_and_unknown(self):
        self.refused('baffle_width_m:', engine.analyze_placement)
        self.refused('gain:', engine.analyze_placement, 'flush-soffit-woodshop', gain=3)
        self.refused('gain:', engine.safety_findings, gain=3)
        for value in ('x', '', 1, True, []):
            with self.subTest(value=value):
                self.refused('preset:', engine.analyze_placement, value)

    def test_json_input(self):
        limit, depth = engine.MAX_INPUT_BYTES, engine.MAX_INPUT_DEPTH
        for text in ('', '[]', '1', 'null', '{', '{"a": NaN}', '{"a": Infinity}', '{"a": -Infinity}',
                     '{"a": 1, "a": 2}', b'\xff', b'\xef\xbb\xbf{}', '\ud800', '{}' + ' ' * limit,
                     '"' + 'é' * (limit // 2) + '"', '[' * 100000, '[' * 5000, '{"a":' * 5000, '{"a": ' + '9' * 5000,
                     '{"a": ' + '[' * depth + ']' * depth + '}', None, 3):
            with self.subTest(text=str(text)[:20]):
                self.refused('input:', engine.parse_input, text)

    def test_json_limits_are_inclusive(self):
        limit, depth = engine.MAX_INPUT_BYTES, engine.MAX_INPUT_DEPTH - 1
        self.assertEqual(engine.parse_input('{}' + ' ' * (limit - 2)), {})
        self.assertIn('a', engine.parse_input('{"a": ' + '[' * depth + ']' * depth + '}'))
        self.assertEqual(engine.parse_input('{"a": "[[[[[[[[[[[[\\"[[["}'), {'a': '[[[[[[[[[[[["[[['})


class ConfigTests(Case):
    def configs(self):
        for name in SAFE:
            yield name, engine.build_camilladsp_config(name), engine._setup(name, {})['layout']
        for values, rate in itertools.product(LAYOUT_VALUES, engine.SAMPLE_RATES_HZ):
            yield (f"{values['layout']}-{rate}", engine.build_camilladsp_config(
                'corner-shelf-bookshelf', sample_rate_hz=rate, **values), values['layout'])

    def test_linter(self):
        for name, config, layout in self.configs():
            with self.subTest(name=name):
                options = ({'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]} if engine.LAYOUTS[layout][0] else {})
                lint = lint_dsp_config(config, **options)
                self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
                self.assertEqual(len(lint['channels']), config['devices']['playback']['channels'])

    def test_no_output_is_boosted(self):
        for name, config, _ in self.configs():
            with self.subTest(name=name):
                for channel in analyze_chain_response(config)['channels']:
                    self.assertLessEqual(channel['peak_gain_db'], 0.01)
                for item in config['filters'].values():
                    self.assertLessEqual(item['parameters'].get('gain', 0), 0)

    def test_the_text_is_the_same_configuration(self):
        for name, config, _ in self.configs():
            with self.subTest(name=name):
                self.assertEqual(read_yaml(engine.render_yaml(config)), config)

    def test_camilladsp_accepts_it(self):
        with tempfile.TemporaryDirectory() as folder:
            binary, reasons = find_camilladsp(folder)
            if binary is None:
                message = f'camilladsp --check was NOT run ({reasons})'
                print(f'\nSKIP: {message}', file=sys.stderr)
                self.skipTest(message)
            path = Path(folder) / 'config.yml'
            for name, config, _ in self.configs():
                with self.subTest(name=name):
                    path.write_text(engine.render_yaml(config), encoding='utf-8')
                    done = subprocess.run([binary, '--check', str(path)], capture_output=True, text=True, timeout=60,
                                          env=camilla_environment())
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_a_changed_configuration_is_not_rendered(self):
        good = engine.build_camilladsp_config('ceiling-bracket-gym')
        for name, key, value in (('cut_1_lowshelf', 'gain', 0.1), ('cut_2_peaking', 'gain', NAN),
                                 ('output_limiter', 'clip_limit', 0), ('output_limiter', 'clip_limit', -12.1),
                                 ('sub_delay', 'delay', 20.001), ('tweeter_highpass', 'freq', 799.9)):
            with self.subTest(name=name, value=value):
                config = copy.deepcopy(good)
                config['filters'][name]['parameters'][key] = value
                with self.assertRaises(engine.BaffleStepBoundaryError):
                    engine.render_yaml(config)
        unprotected = copy.deepcopy(good)
        unprotected['pipeline'][2]['names'].remove('tweeter_highpass')
        mixed = copy.deepcopy(good)
        mixed['mixers']['outputs']['mapping'][0]['sources'][0]['gain'] = 1
        unlimited = copy.deepcopy(good)
        unlimited['pipeline'][1]['names'].remove('output_limiter')
        for config in (unprotected, mixed, unlimited, None, {}, {'filters': {'a': {}}}):
            with self.subTest(config=str(config)[:20]), self.assertRaises(engine.BaffleStepBoundaryError):
                engine.render_yaml(config)


class PresetTests(Case):
    def test_names(self):
        self.assertLessEqual({'corner-shelf-bookshelf', 'workbench-wall-bracket', 'free-standing-two-car-garage',
                              'flush-soffit-woodshop', 'under-cabinet-monitor', 'ceiling-bracket-gym',
                              'driveway-open-bay', UNSAFE}, set(engine.PRESETS))

    def test_reports(self):
        for name in engine.PRESETS:
            with self.subTest(name=name):
                report = engine.analyze_placement(name)
                self.assertEqual(report['ok'], name != UNSAFE)
                self.assertEqual(report, engine.analyze_placement(name))
                json.dumps(report, allow_nan=False)

    def test_a_copy_is_listed(self):
        engine.list_presets()[UNSAFE]['requested_shelf_gain_db'] = -1
        self.assertEqual(engine.analyze_placement(UNSAFE)['status'], 'FAIL')

    def test_compare(self):
        report = engine.compare_placements({name: {'preset': name} for name in engine.PRESETS})
        self.assertEqual((report['status'], report['placements'][-1]['name']), ('FAIL', UNSAFE))
        order = [engine.STATUSES.index(row['status']) for row in report['placements']]
        self.assertEqual(order, sorted(order))
        for value in (None, {}, [], {'a': 1}, {'': {}}, {'a': {}}, {1: {}}, {'a': {'preset': 1}},
                      {str(index): {} for index in range(65)}):
            with self.subTest(value=str(value)[:20]):
                self.refused('placements', engine.compare_placements, value)


class CliTests(Case):
    def test_exit_status(self):
        for name, command, as_json in itertools.product(engine.PRESETS, ('analyze', 'compare', 'dsp-config'),
                                                        ((), ('--json',))):
            with self.subTest(name=name, command=command, json=as_json):
                code, out, err = self.run_main(command, '--preset', name, *as_json)
                self.assertEqual((code, err), (int(name == UNSAFE), ''))
                self.assertEqual(out, self.run_main(command, '--preset', name, *as_json)[1])
                self.assertNotIn(str(ROOT), out)
                if as_json:
                    json.loads(out)

    def test_other_commands(self):
        for args, code in ((('compare', '--all'), 1), (('presets',), 0), (('presets', '--all'), 0),
                           (('presets', '--preset', UNSAFE), 0), (('thresholds',), 0), (('--help',), 0),
                           (('analyze', '--help'), 0)):
            with self.subTest(args=args):
                self.assertEqual(self.run_main(*args)[::2], (code, ''))
        self.assertEqual(json.loads(self.run_main('presets', '--json')[1]), engine.list_presets())
        self.assertEqual(json.loads(self.run_main('thresholds', '--json')[1]), engine.thresholds())

    def test_a_refused_configuration_is_not_printed(self):
        out = self.run_main('dsp-config', '--preset', UNSAFE)[1]
        self.assertTrue(out.startswith('# REFUSED: requested_shelf_gain_db:'))
        self.assertEqual(out.count('\n'), 1)
        data = json.loads(self.run_main('dsp-config', '--preset', UNSAFE, '--json')[1])
        self.assertEqual((data['config'], data['yaml']), (None, None))

    def test_usage_errors(self):
        for args in ((), ('x',), ('analyze',), ('compare',), ('dsp-config',), ('analyze', '--pre', UNSAFE),
                     ('analyze', '--preset'), ('analyze', '--preset', 'x'), ('thresholds', '--all'),
                     ('analyze', '--all'), ('compare', '--all', '--preset', UNSAFE), ('presets', '--preset', 'x\ny'),
                     ('analyze', '--preset', UNSAFE, '--preset', UNSAFE), ('analyze', '--input', '/nonexistent/x'),
                     ('analyze', '--input', str(ROOT)), ('analyze', '--input', 'a\0b'), ('--jso', 'presets')):
            with self.subTest(args=args):
                code, out, err = self.run_main(*args)
                self.assertEqual((code, out, err.count('\n')), (2, '', 1), err)
                self.assertTrue(err.startswith('error: '))
                self.assertNotIn(str(ROOT), err)

    def test_input(self):
        good = {'baffle_width_m': 0.2, 'front_wall_m': 0.15}
        for content, code in ((good, 0), ({**good, 'side_wall_m': None}, 0), ({'preset': SAFE[0]}, 0),
                              ({'preset': UNSAFE}, 1), ({**good, 'limiter_dbfs': 0}, 1),
                              ({**good, 'requested_shelf_gain_db': 0.1}, 1), ({**good, 'floor_m': True}, 2),
                              ({**good, 'floor_m': 0}, 2), ({**good, 'x': 1}, 2), ({**good, 'values': {}}, 2),
                              ({**good, 'self': 1}, 2), ([], 2), (b'{"baffle_width_m": 1e999}', 2),
                              (b'{"baffle_width_m": NaN}', 2), (b'[' * 1000, 2), (b' ' * 70000, 2)):
            path = self.input_file(content)
            for command, as_json in itertools.product(('analyze', 'dsp-config'), ((), ('--json',))):
                with self.subTest(content=str(content)[:50], command=command, json=as_json):
                    found, out, err = self.run_main(command, '--input', path, *as_json)
                    self.assertEqual((found, err.count('\n')), (code, int(code == 2)), err)
                    self.assertNotIn(path, out + err)
                    if as_json:
                        json.loads(out)

    def test_input_over_a_preset(self):
        path = self.input_file({'requested_shelf_gain_db': -3})
        self.assertEqual(self.run_main('analyze', '--preset', UNSAFE, '--input', path)[0], 0)
        path = self.input_file({'requested_shelf_gain_db': -12})
        self.assertIn('# NOTE: requested_shelf_gain_db: -12 dB',
                      self.run_main('dsp-config', '--preset', UNSAFE, '--input', path)[1])
        self.assertEqual(len(json.loads(self.run_main('dsp-config', '--preset', UNSAFE, '--input', path,
                                                      '--json')[1])['notes']), 1)
        path = self.input_file({'preset': SAFE[0]})
        self.assertEqual(self.run_main('analyze', '--preset', UNSAFE, '--input', path)[0], 2)

    def test_errors_as_json(self):
        empty = self.input_file(b'')
        for args, code in ((('x',), 'usage'), (('analyze', '--pre', UNSAFE), 'usage'), (('compare', '--al'), 'usage'),
                           (('analyze', '--preset'), 'usage'), ((), 'usage'), (('compare',), 'missing_field'),
                           (('analyze',), 'missing_field'), (('analyze', '--preset', 'x'), 'invalid_argument'),
                           (('compare', '--preset', 'x'), 'invalid_argument'),
                           (('compare', '--all', '--input', empty), 'conflict'),
                           (('analyze', '--input', empty), 'invalid_input'),
                           (('compare', '--input', empty), 'invalid_input'),
                           (('dsp-config', '--input', empty), 'invalid_input')):
            with self.subTest(args=args):
                status, out, err = self.run_main(*args, '--json')
                self.assertEqual((status, err.count('\n')), (2, 1), err)
                data = json.loads(out)
                self.assertEqual((set(data), data['code']), ({'code', 'message'}, code))
                self.assertEqual(err, f"error: {data['message']}\n")

    def test_compare_input(self):
        good = {'baffle_width_m': 0.2}
        for content, code in (({'placements': {'a': good, 'é': good}}, 0),
                              ({'placements': {'a': {'preset': UNSAFE}}}, 1),
                              ({'placements': {}}, 2), ({'placements': []}, 2), (good, 2),
                              ({'placements': {'a': {**good, 'floor_m': -1}}}, 2)):
            with self.subTest(content=content):
                self.assertEqual(self.run_main('compare', '--input', self.input_file(content))[0], code)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs named pipes')
    def test_a_named_pipe_does_not_block(self):
        path = self.input_file({}) + '.fifo'
        os.mkfifo(path)
        self.assertEqual(self.run_main('analyze', '--input', path)[0], 2)

    def test_no_stdout(self):
        for name, code in ((SAFE[0], 0), (UNSAFE, 1)):
            with self.subTest(name=name), mock.patch.object(engine.sys, 'stdout', None):
                self.assertEqual(engine.main(['analyze', '--preset', name]), code)


@unittest.skipUnless(os.name == 'posix', 'needs POSIX pipes')
class ClosedPipeTests(Case):
    CASES = ((('analyze', '--preset', SAFE[0]), 0), (('analyze', '--preset', UNSAFE), 1),
             (('analyze', '--preset', UNSAFE, '--json'), 1), (('compare', '--all'), 1),
             (('compare', '--all', '--json'), 1), (('dsp-config', '--preset', 'ceiling-bracket-gym'), 0),
             (('dsp-config', '--preset', UNSAFE), 1), (('presets', '--all'), 0), (('thresholds', '--json'), 0),
             (('--help',), 0), (('dsp-config', '--help'), 0))

    def run_closed(self, args, *streams):
        """The finished module, with a pipe that nobody reads for each of the streams."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            pipes = {name: writer if name in streams else subprocess.PIPE for name in ('stdout', 'stderr')}
            return subprocess.run([sys.executable, '-B', '-m', 'garage_audio.baffle_step_boundary_engine', *args],
                                  text=True, cwd=ROOT, timeout=60, **pipes)
        finally:
            os.close(writer)

    def test_stdout(self):
        for args, code in self.CASES:
            with self.subTest(args=args):
                done = self.run_closed(args, 'stdout')
                self.assertEqual((done.returncode, done.stderr), (code, ''))

    def test_invalid_input_is_silent_too(self):
        for args in ((), ('x',), ('analyze',), ('compare',), ('analyze', '--preset', 'x'), ('analyze', '--input', '/'),
                     ('dsp-config', '--preset', 'x'), ('presets', '--preset', 'x'), ('analyze', '--preset')):
            for as_json in ((), ('--json',)):
                with self.subTest(args=args, json=as_json):
                    done = self.run_closed((*args, *as_json), 'stdout')
                    self.assertEqual((done.returncode, done.stderr), (2, ''))

    def test_an_open_stdout_keeps_the_error_line(self):
        for args, out in ((('analyze',), ''), (('analyze', '--json'), None)):
            with self.subTest(args=args):
                done = self.run_closed(args)
                self.assertEqual((done.returncode, done.stderr),
                                 (2, 'error: preset: --preset or --input is required\n'))
                self.assertEqual(bool(done.stdout), out is None)

    def test_stderr(self):
        for args, code in ((('analyze',), 2), (('x',), 2), (('analyze', '--preset', 'x'), 2), *self.CASES[:2]):
            with self.subTest(args=args):
                self.assertEqual(self.run_closed(args, 'stderr').returncode, code)
                self.assertEqual(self.run_closed(args, 'stdout', 'stderr').returncode, code)


class ModuleTests(Case):
    TREE = ast.parse(MODULE.read_text(encoding='utf-8'))

    def test_only_the_standard_library_and_the_linter(self):
        names = {alias.name for node in ast.walk(self.TREE) if isinstance(node, ast.Import) for alias in node.names}
        self.assertLessEqual(names, sys.stdlib_module_names)
        self.assertEqual({node.module for node in ast.walk(self.TREE) if isinstance(node, ast.ImportFrom)},
                         {'__future__', 'dsp_linter'})

    def test_starts_nothing(self):
        names = {node.id for node in ast.walk(self.TREE) if isinstance(node, ast.Name)}
        self.assertFalse(names & {'open', 'exec', 'eval', 'subprocess', 'socket', '__import__'})


# ---- generated tests -----------------------------------------------------------------------------
class GridTests(Case):
    """Filled below, one method for each row."""


def check_sbir(self, distance):
    null, peak = engine.sbir_null_hz(distance), engine.sbir_peak_hz(distance)
    self.assertAlmostEqual(null, 343 / (4 * distance))
    self.assertAlmostEqual(peak, 343 / (2 * distance))
    row, = engine.analyze_placement(baffle_width_m=0.2, front_wall_m=distance)['boundaries']
    self.assertEqual(row['critical_null'], 80 <= null <= 300)
    if distance < 0.20:
        self.assertGreater(null, 428.7)
    if distance > 1.20:
        self.assertLess(null, 71.5)


def check_loading(self, regime, distance, freq):
    count = list(engine.REGIMES).index(regime)
    gain = engine.boundary_loading_gain_db(freq, regime, distance)
    self.assertTrue(0 < gain < 6 * count)
    self.assertGreater(gain, engine.boundary_loading_gain_db(freq, list(engine.REGIMES)[count - 1], distance))
    self.assertGreater(gain, engine.boundary_loading_gain_db(freq * 1.1, regime, distance))
    self.assertGreater(gain, engine.boundary_loading_gain_db(freq, regime, distance * 1.1))


def check_step(self, width, factor):
    center = 115 / width
    lift = engine.baffle_step_response_db(center * factor, width)
    self.assertAlmostEqual(lift, 6 / (1 + factor ** 2))
    self.assertEqual(engine.baffle_diffraction_loss_db(center * factor, width), -lift)


def check_limit(self, name, value, safe):
    values = {'baffle_width_m': 0.2, 'front_wall_m': 0.15, 'layout': 'biamp_sub', 'tweeter_hpf_hz': 2000, name: value}
    code, out, _ = self.run_main('dsp-config', '--json', '--input', self.input_file(values))
    data = json.loads(out)
    self.assertEqual((code, data['ok'], data['config'] is not None), (0, True, True) if safe else (1, False, False))


def check_not_a_number(self, name, text):
    path = self.input_file(f'{{"baffle_width_m": 0.2, "layout": "biamp_sub", "{name}": {text}}}'.encode())
    if name == 'baffle_width_m':
        path = self.input_file(f'{{"baffle_width_m": {text}}}'.encode())
    code, out, err = self.run_main('analyze', '--json', '--input', path)
    self.assertEqual((code, err.count('\n')), (2, 1))
    self.assertTrue(json.loads(out)['message'].startswith((name + ':', 'input:')), out)


def random_placement(seed):
    pick = random.Random(seed)
    layout = pick.choice(tuple(engine.LAYOUTS))
    biamped, sub = engine.LAYOUTS[layout]
    values = {'baffle_width_m': pick.uniform(0.03, 3), 'layout': layout, 'limiter_dbfs': pick.uniform(-12, -0.1),
              'mounting': pick.choice(engine.MOUNTINGS), 'voiced_for_free_space': pick.random() < 0.6,
              'speed_of_sound_mps': pick.uniform(300, 370), 'sample_rate_hz': pick.choice(engine.SAMPLE_RATES_HZ)}
    for name in engine.BOUNDARIES:
        if pick.random() < 0.75 and (name, values['mounting']) != ('front_wall_m', 'flush'):
            values[name] = math.exp(pick.uniform(math.log(0.01), math.log(50)))
    if biamped:
        values['tweeter_hpf_hz'] = pick.uniform(800, 10000)
    if sub:
        values.update(sub_delay_ms=pick.uniform(0, 20), sub_crossover_hz=pick.uniform(40, 200))
    if pick.random() < 0.5:
        values['requested_shelf_gain_db'] = pick.uniform(-12, 0)
    return values


def check_random(self, seed):
    values = random_placement(seed)
    report = engine.analyze_placement(**values)
    self.assertNotEqual(report['status'], 'FAIL')
    loading, filters = report['loading'], report['compensation']['filters']
    self.cuts(filters)
    excess = engine._excess_db(engine._setup(None, values), engine.SHELF_REFERENCE_HZ)
    for item in filters:
        if item['type'] == 'Lowshelf':
            self.assertLessEqual(-item['gain_db'], excess + 1e-9)
    if values['mounting'] == 'surface':
        limit = 6 * list(engine.REGIMES).index(loading['regime'])
        self.assertLessEqual(abs(loading['coherent_gain_db'] - limit), 3.001)
    config = engine.build_camilladsp_config(**values)
    gains = [item['parameters']['gain'] for item in config['filters'].values() if 'gain' in item['parameters']]
    gains += [source['gain'] for mixer in config.get('mixers', {}).values() for target in mixer['mapping']
              for source in target['sources']]
    self.assertTrue(all(gain <= 0.0 for gain in gains), gains)
    self.assertEqual(read_yaml(engine.render_yaml(config)), config)
    with self.assertRaises(engine.BaffleStepSafetyError):
        engine.build_camilladsp_config(**{**values, 'requested_shelf_gain_db': 0.01})


def check_text(self, name):
    code, out, err = self.run_main('analyze', '--preset', name)
    self.assertEqual((code, err), (int(name == UNSAFE), ''))
    lines = out.splitlines()
    rows = lines[1:lines.index('Checks:')]
    self.assertGreaterEqual(len(rows), 4)
    for row in rows:                                                # label, at least two spaces, value in column 18
        self.assertRegex(row, r'^  (?=.{15} \S)[A-Z][a-z]+(?: [a-z]+)* {2,}\S')
    self.assertEqual(out, '\n'.join(line.rstrip() for line in lines) + '\n')


def check_advice(self, name):
    for item in engine.analyze_placement(name)['findings']:
        text = item['recommendation'] or ''
        self.assertNotIn('boost', text.replace(engine.NO_BOOST, '').lower())
        if item['code'] == 'NULL_IN_MID_BASS':
            self.assertIn(engine.NO_BOOST, text)
            self.assertIn('above 429 Hz', text)
            self.assertIn('below 71 Hz', text)


generate(GridTests, 'sbir', [(step / 100,) for step in (*range(5, 60, 2), *range(60, 200, 7), 250, 500, 1000)],
         check_sbir)
generate(GridTests, 'loading', itertools.product(list(engine.REGIMES)[1:], DISTANCES, (20, 40, 80, 250, 1000)),
         check_loading)
generate(GridTests, 'step', itertools.product(WIDTHS, (0.1, 1 / 3, 1, 3, 10)), check_step)
generate(GridTests, 'limit', [(name, value, safe) for name, good, bad in EDGES
                              for values, safe in ((good, True), (bad, False)) for value in values], check_limit)
generate(GridTests, 'unusable', itertools.product(
    [name for name in engine.DEFAULTS if name in engine.LIMITS],
    ('true', 'NaN', '-Infinity', '1e999', '9' * 400, '"1"', '[1]')), check_not_a_number)
generate(GridTests, 'random', [(seed,) for seed in range(150)], check_random)
generate(GridTests, 'text', [(name,) for name in engine.PRESETS], check_text)
generate(GridTests, 'advice', [(name,) for name in engine.PRESETS], check_advice)


# ---- shelf mode ----------------------------------------------------------------------------------
SHELF_REFUSED = ('unsafe_boost_baffle_step_bass', 'unsafe_shelf_q_1_1')
SHELF_SAFE = tuple(name for name in engine.SHELF_PRESETS if name not in SHELF_REFUSED)
CORNER = 'full_bsc_bookshelf_garage_corner_lowshelf_cut'
SHELF_BASE = {'baffle_width_m': 0.2, 'passive_bsc_db': 6.0, 'placement': 'free_space_4pi', 'wall_distance_m': 2.0}
PORTED = {**SHELF_BASE, 'enclosure_type': 'ported', 'fb_hz': 48.0}
PLACEMENT_MAXIMA = (('free_space_4pi', 0.0, 0.0), ('near_wall_2pi', 4.5, 6.0), ('wall_ceiling_pi', 7.0, 9.0),
                    ('corner_pi_over_2', 9.5, 12.0))
# (passive BSC, placement, wall distance, net tilt, type of the shelf, its gain)
SHELF_EXAMPLES = ((6.0, 'free_space_4pi', 2.0, 0.0, None, None), (6.0, 'near_wall_2pi', 0.15, 4.5, 'Lowshelf', -4.5),
                  (6.0, 'corner_pi_over_2', 0.0, 9.5, 'Lowshelf', -9.0),
                  (0.0, 'near_wall_2pi', 0.0, -1.5, 'Highshelf', -1.5),
                  (0.0, 'free_space_4pi', 1.0, -6.0, 'Highshelf', -6.0),
                  (2.5, 'near_wall_2pi', 0.1, 1.0, None, None), (2.51, 'near_wall_2pi', 0.1, 1.01, 'Lowshelf', -1.01),
                  (5.0, 'free_space_4pi', 1.0, -1.0, None, None),
                  (4.99, 'free_space_4pi', 1.0, -1.01, 'Highshelf', -1.01),
                  (6.0, 'wall_ceiling_pi', 0.3, 3.5, 'Lowshelf', -3.5))
# Fields that are refused, on the command line and by the function.
SHELF_UNSAFE = (*(('shelf_q', value) for value in (0.7072, 1.1, 0.1, 0.0, -0.5)),
                *(('baffle_width_m', value) for value in (0.0799, 1.001, 0.0, -0.2)),
                *(('passive_bsc_db', value) for value in (-0.01, 6.01)),
                *(('wall_distance_m', value) for value in (-0.01, 5.01)),
                *(('limiter_db', value) for value in (-12.01, -0.09, 0.0, 3.0)),
                *(('sub_hpf_hz', value) for value in (35.99, 20.0)))
SHELF_NUMBERS = tuple(engine.SHELF_INPUT_LIMITS)


def shelf_options(values):
    """The fields as command line options."""
    return [f"--{name.replace('_', '-')}={value}" for name, value in values.items()]


class ShelfTests(Case):
    def unsafe(self, start, **values):
        self.assertIsInstance(self.refused(start, engine.analyze_shelf, **values), engine.BaffleStepSafetyError)

    def test_no_loss_of_loading_up_to_15_cm(self):
        for (name, most, _), distance in itertools.product(PLACEMENT_MAXIMA, (0, 0.0, 0.05, 0.1499, 0.15)):
            with self.subTest(name=name, distance=distance):
                self.assertEqual(engine.shelf_boundary_gain_db(name, distance), most)

    def test_loading_falls_smoothly(self):
        for name, most, _ in PLACEMENT_MAXIMA[1:]:
            gains = [engine.shelf_boundary_gain_db(name, step / 1000) for step in range(150, 5001)]
            self.assertTrue(all(0 < after < before for before, after in itertools.pairwise(gains)))
            self.assertLess(max(before - after for before, after in itertools.pairwise(gains)), 0.01 * most)
            self.assertAlmostEqual(engine.shelf_boundary_gain_db(name, 0.30), most / 2)
            self.assertLess(gains[-1], 0.3)

    def test_loading_rises_with_every_boundary(self):
        for distance in (0.0, 0.15, 0.5, 2.0, 5.0):
            gains = [engine.shelf_boundary_gain_db(name, distance) for name, _, _ in PLACEMENT_MAXIMA]
            self.assertEqual(gains[0], 0.0)
            self.assertTrue(all(low < high for low, high in itertools.pairwise(gains)))

    def test_boundary_frequency(self):
        for width, distance, expected in ((0.2, 0.0, 343 / 0.6), (0.2, 0.15, 343 / 0.6), (0.5, 0.1, 230.0),
                                          (0.2, 1.0, 85.75), (1.0, 5.0, 17.15)):
            with self.subTest(width=width, distance=distance):
                self.assertAlmostEqual(engine.shelf_boundary_frequency_hz(width, distance), expected)

    def test_shelf_frequencies(self):
        low = engine.analyze_shelf(**{**SHELF_BASE, 'placement': 'corner_pi_over_2', 'wall_distance_m': 0.5})
        self.assertAlmostEqual(low['filters'][0]['freq_hz'], low['f_boundary_hz'], places=3)
        self.assertAlmostEqual(low['f_boundary_hz'], 171.5)
        high = engine.analyze_shelf(**{**SHELF_BASE, 'passive_bsc_db': 0})
        self.assertAlmostEqual(high['filters'][0]['freq_hz'], high['f_bs_hz'], places=3)

    def test_corner_warning(self):
        for bsc, placement, expected in ((2.5, 'corner_pi_over_2', True), (2.49, 'corner_pi_over_2', False),
                                         (6.0, 'corner_pi_over_2', True), (6.0, 'wall_ceiling_pi', False)):
            with self.subTest(bsc=bsc, placement=placement):
                report = engine.analyze_shelf(**{**SHELF_BASE, 'passive_bsc_db': bsc, 'placement': placement,
                                                 'wall_distance_m': 0.1})
                self.assertEqual(engine.CORNER_LOADING_HEAVY_TRIM_WARN in report['flags'], expected)
                self.assertEqual(report['status'], 'WARN' if expected else 'PASS')

    def test_a_boost_is_refused(self):
        self.unsafe('boost_baffle_step_bass', **SHELF_BASE, boost_baffle_step_bass=True)
        for name in SHELF_SAFE:
            self.unsafe('boost_baffle_step_bass', preset=name, boost_baffle_step_bass=True)
        for value in (1, 0, 'false'):
            self.refused('boost_baffle_step_bass', engine.analyze_shelf, **SHELF_BASE, boost_baffle_step_bass=value)
        self.assertTrue(engine.analyze_shelf(**SHELF_BASE, boost_baffle_step_bass=False)['ok'])

    def test_limits_are_inclusive(self):
        for name, values in (('baffle_width_m', (0.08, 1, 1.0)), ('passive_bsc_db', (0, 6)),
                             ('shelf_q', (0.101, 0.7071)), ('wall_distance_m', (0, 5)),
                             ('limiter_db', (-12, -0.1)), ('sub_hpf_hz', (36, 36.0))):
            for value in values:
                with self.subTest(name=name, value=value):
                    self.assertEqual(engine.analyze_shelf(**{**PORTED, name: value})['inputs'][name], value)

    def test_not_usable(self):
        for name, value in itertools.product(('placement', 'enclosure_type', 'preset'), ('x', '', 1, True, ['x'], {})):
            with self.subTest(name=name, value=value):
                self.refused(name, engine.analyze_shelf, **{**SHELF_BASE, name: value})
        for name in engine.SHELF_REQUIRED:
            with self.subTest(missing=name):
                values = {key: value for key, value in SHELF_BASE.items() if key != name}
                self.assertEqual(self.refused(name, engine.analyze_shelf, **values).code, 'missing_field')
        self.assertEqual(self.refused('x', engine.analyze_shelf, **SHELF_BASE, x=1).code, 'unknown_field')

    def test_ported_subsonic_floor(self):
        for tuning, floor in ((10, 18), (20, 18), (24, 18), (30, 22.5), (48, 36), (120, 90)):
            with self.subTest(tuning=tuning):
                self.assertEqual(engine.subsonic_floor_hz(tuning), floor)
                report = engine.analyze_shelf(**{**PORTED, 'fb_hz': tuning})
                self.assertEqual(report['config']['filters']['subsonic_highpass']['parameters'],
                                 {'type': 'ButterworthHighpass', 'freq': floor, 'order': 4})
                self.unsafe('sub_hpf_hz', **{**PORTED, 'fb_hz': tuning, 'sub_hpf_hz': floor - 0.01})
        self.assertEqual(self.refused('fb_hz', engine.analyze_shelf, **{**PORTED, 'fb_hz': None}).code, 'missing_field')

    def test_sealed(self):
        report = engine.analyze_shelf(**SHELF_BASE, fb_hz=40)
        self.assertEqual(report['config']['filters']['subsonic_highpass']['parameters']['freq'], 18.0)
        self.assertTrue(any(note.startswith('fb_hz is not used') for note in report['notes']))

    def test_presets_are_apart(self):
        self.assertFalse(set(engine.SHELF_PRESETS) & set(engine.PRESETS))
        self.assertEqual(engine.list_presets(), engine.PRESETS)
        self.assertEqual(engine.list_shelf_presets(), engine.SHELF_PRESETS)
        engine.list_shelf_presets()[SHELF_REFUSED[0]]['boost_baffle_step_bass'] = False
        self.unsafe('boost_baffle_step_bass', preset=SHELF_REFUSED[0])
        self.unsafe('shelf_q', preset=SHELF_REFUSED[1])
        self.refused('preset: corner-shelf-bookshelf is a placement', engine.analyze_shelf, 'corner-shelf-bookshelf')
        self.refused('preset', engine.analyze_placement, CORNER)

    def test_preset_strategies(self):
        found = {name: (engine.analyze_shelf(name)['net_bass_tilt_db'], engine.analyze_shelf(name)['strategy'])
                 for name in SHELF_SAFE}
        self.assertEqual(list(found.values()), [(0.0, 'flat'), (9.5, 'lowshelf_cut'), (-6.0, 'highshelf_cut'),
                                                (1.5, 'lowshelf_cut')])

    def test_camilladsp_accepts_it(self):
        with tempfile.TemporaryDirectory() as folder:
            binary, reasons = find_camilladsp(folder)
            if binary is None:
                self.skipTest(f'camilladsp --check was NOT run ({reasons})')
            path = Path(folder) / 'config.yml'
            for name in SHELF_SAFE:
                with self.subTest(name=name):
                    path.write_text(self.run_main('--preset', name, '--emit-yaml')[1], encoding='utf-8')
                    done = subprocess.run([binary, '--check', str(path)], capture_output=True, text=True, timeout=60,
                                          env=camilla_environment())
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_registered(self):
        tree = ast.parse((ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8'))
        TESTS = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)}
        self.assertTrue('baffle_step_boundary_engine.py' in TESTS)


class ShelfCliTests(Case):
    def test_list_presets(self):
        code, out, err = self.run_main('--list-presets')
        self.assertEqual((code, err, [line.split()[0] for line in out.splitlines()]),
                         (0, '', list(engine.SHELF_PRESETS)))
        self.assertEqual(json.loads(self.run_main('--list-presets', '--json')[1]), engine.list_shelf_presets())
        for args in (('--preset', CORNER), ('--emit-yaml',), ('--shelf-q', '0.5')):
            self.assertEqual(self.run_main('--list-presets', *args)[:2], (2, ''))

    def test_order_name_and_equals_sign(self):
        expected = self.run_main('--preset', CORNER, '--json')
        self.assertEqual(expected[0], 0)
        for args in (('--json', '--preset', CORNER), ('--json', f'--preset={CORNER}'),
                     ('shelf', '--preset', CORNER, '--json')):
            self.assertEqual(self.run_main(*args), expected)

    def test_options_replace_the_preset(self):
        out = self.run_main('--preset', CORNER, '--wall-distance-m', '0.3', '--limiter-db', '-3', '--json')[1]
        report = json.loads(out)
        self.assertEqual((report['net_bass_tilt_db'], report['inputs']['limiter_db']), (4.75, -3.0))

    def test_only_fields(self):
        code, out, err = self.run_main(*shelf_options(PORTED), '--sub-hpf-hz=40', '--shelf-q=0.5', '--json')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), engine.analyze_shelf(**PORTED, sub_hpf_hz=40, shelf_q=0.5))

    def test_boost_option(self):
        for args in (('--preset', CORNER), shelf_options(SHELF_BASE)):
            code, out, err = self.run_main(*args, '--boost-baffle-step-bass')
            self.assertEqual((code, out), (2, ''))
            self.assertTrue(err.startswith('error: boost_baffle_step_bass: is refused'))

    def test_usage_errors(self):
        for args in (('shelf',), ('--preset',), ('--preset', 'x'), ('--preset', 'corner-shelf-bookshelf'),
                     ('--pre', CORNER), ('--preset', CORNER, 'analyze'), ('--preset', CORNER, '--shelf-q', 'x'),
                     ('--preset', CORNER, '--placement', 'x'), ('--preset', CORNER, '--enclosure-type', 'x'),
                     ('--preset', CORNER, '--shelf-q', 'nan'), ('--preset', CORNER, '--limiter-db=-inf'),
                     ('--preset', CORNER, '--json', '--emit-yaml'), ('--shelf-q', '0.5')):
            with self.subTest(args=args):
                code, out, err = self.run_main(*args)
                self.assertEqual((code, err.count('\n'), err[:7]), (2, 1, 'error: '), err)
                self.assertEqual(out == '', '--json' not in args)

    def test_without_arguments_as_before(self):
        text = 'the following arguments are required: COMMAND'
        self.assertEqual(self.run_main(), (2, '', f'error: {text}\n'))
        code, out, err = self.run_main('--json')
        self.assertEqual((code, json.loads(out), err), (2, {'code': 'usage', 'message': text}, f'error: {text}\n'))

    def test_the_commands_are_as_before(self):
        for args, code in ((('analyze', '--preset', SAFE[0]), 0), (('analyze', '--preset', UNSAFE), 1),
                           (('dsp-config', '--preset', SAFE[0]), 0), (('compare', '--all'), 1), (('presets',), 0),
                           (('thresholds',), 0), (('analyze', '--preset', CORNER), 2), (('--help',), 0),
                           (('shelf', '--help'), 0), (('--preset', CORNER, '--help'), 0)):
            with self.subTest(args=args):
                self.assertEqual(self.run_main(*args)[0], code)
        self.assertNotIn(CORNER, self.run_main('presets')[1])

    def test_as_a_process(self):
        for args, code in ((('--preset', CORNER, '--json'), 0), (('--preset', SHELF_REFUSED[0]), 2)):
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.baffle_step_boundary_engine', *args],
                                  capture_output=True, text=True, cwd=ROOT, timeout=60)
            self.assertEqual((done.returncode, done.stdout, done.stderr), self.run_main(*args))
            self.assertEqual(done.returncode, code)

    def test_documented_output(self):
        text = (ROOT / 'docs' / 'baffle-step-boundary-engine.md').read_text(encoding='utf-8')
        section = text.split('\n## Shelf mode\n')[1].split('\n## ')[0]
        blocks = re.findall(r'```sh\npython3 -m garage_audio\.baffle_step_boundary_engine ([^\n]*); echo "exit \$\?"\n'
                            r'```\n\n```text\n(.*?)```', section, re.DOTALL)
        self.assertGreaterEqual(len(blocks), 6)
        self.assertEqual(len(blocks), section.count('```sh\n'))
        for command, expected in blocks:
            with self.subTest(command=command):
                code, out, err = self.run_main(*command.split())
                self.assertEqual(f'{out}{err}exit {code}\n', expected)


class ShelfGridTests(Case):
    """Filled below, one method for each row."""


def check_shelf_width(self, width):
    self.assertEqual(engine.analyze_shelf(**{**SHELF_BASE, 'baffle_width_m': width})['f_bs_hz'], round(115 / width, 6))


def check_shelf_maximum(self, placement, most, theoretical):
    report = engine.analyze_shelf(**{**SHELF_BASE, 'placement': placement, 'wall_distance_m': 0.15})
    self.assertEqual((report['boundary_gain_db'], report['max_boundary_gain_db'],
                      report['theoretical_max_boundary_gain_db']), (most, most, theoretical))


def check_shelf_example(self, bsc, placement, distance, tilt, kind, gain):
    report = engine.analyze_shelf(**{**SHELF_BASE, 'passive_bsc_db': bsc, 'placement': placement,
                                     'wall_distance_m': distance})
    self.assertEqual(report['net_bass_tilt_db'], tilt)
    self.assertEqual([(item['type'], item['gain_db']) for item in report['filters']], [(kind, gain)] if kind else [])
    self.assertEqual(report['flags'][0], {None: 'BAFFLE_AND_BOUNDARY_BALANCED',
                                          'Lowshelf': 'BOUNDARY_BASS_BLOAT_LOWSHELF_CUT',
                                          'Highshelf': 'BAFFLE_STEP_LOSS_HIGHSHELF_CUT'}[kind])


def check_shelf_unsafe(self, name, value):
    values = {**PORTED, name: value}
    self.assertIsInstance(self.refused(f'{name}: ', engine.analyze_shelf, **values), engine.BaffleStepSafetyError)
    for output in ((), ('--emit-yaml',)):
        code, out, err = self.run_main(*shelf_options(values), *output)
        self.assertEqual((code, out, err.count('\n')), (2, '', 1))
        self.assertTrue(err.startswith(f'error: {name}: '), err)
    code, out, _ = self.run_main(*shelf_options(values), '--json')
    self.assertEqual((code, json.loads(out)['code']), (2, 'unsafe'))


def check_shelf_not_a_number(self, name):
    for value in NOT_NUMBERS:
        with self.subTest(value=str(value)[:10]):
            reason = 'is refused' if value == 10 ** 400 else 'must be a finite number'      # finite, but out of range
            self.refused(f'{name}: {reason}', engine.analyze_shelf, **{**PORTED, name: value})


def check_shelf_safe(self, report):
    """No boost anywhere, not in a filter and not in the whole chain, and a clean linter."""
    given, config = report['inputs'], report['config']
    ported = ({'ported_sub_channels': [0, 1], 'port_tuning_hz': given['fb_hz']}
              if given['enclosure_type'] == 'ported' else {})
    lint = lint_dsp_config(config, **ported)
    self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
    self.assertEqual(report['lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})
    for channel in lint['channels']:
        self.assertLessEqual(channel['peak_gain_db'], 0.01)
    self.assertLessEqual(len(report['filters']), 1)
    for item in config['filters'].values():
        self.assertLessEqual(item['parameters'].get('gain', 0), 0)
        self.assertLessEqual(item['parameters'].get('q', 0), 0.7071)
    names = config['pipeline'][-1]['names']
    self.assertEqual((names[0], names[-1]), ('subsonic_highpass', 'output_limiter'))
    self.assertEqual(config['filters']['output_limiter']['parameters']['clip_limit'], given['limiter_db'])
    self.assertIn(engine.NO_POSITIVE_BAFFLE_STEP_BOOST_VERIFIED, report['flags'])
    self.assertEqual(read_yaml(report['yaml']), config)
    self.assertEqual((report['applied'], report['live_sound_changed']), (False, False))


def check_shelf_preset(self, name):
    report = engine.analyze_shelf(name)
    check_shelf_safe(self, report)
    code, out, err = self.run_main('--preset', name, '--json')
    self.assertEqual((code, json.loads(out), err), (0, report, ''))
    code, out, err = self.run_main('--preset', name, '--emit-yaml')
    self.assertEqual((code, read_yaml(out), err), (0, report['config'], ''))
    code, out, err = self.run_main('--preset', name)
    self.assertEqual((code, err), (0, ''))
    self.assertTrue(all(f'[{flag}]' in out for flag in report['flags']))


def check_shelf_refused_preset(self, name, *output):
    code, out, err = self.run_main('--preset', name, *output)
    self.assertEqual((code, err.count('\n')), (2, 1))
    self.assertEqual(json.loads(out)['code'] if '--json' in output else out, 'unsafe' if '--json' in output else '')


def check_shelf_random(self, seed):
    pick = random.Random(seed)
    ported = pick.random() < 0.5
    check_shelf_safe(self, engine.analyze_shelf(
        baffle_width_m=pick.uniform(0.08, 1), passive_bsc_db=pick.uniform(0, 6),
        placement=pick.choice(list(engine.SHELF_PLACEMENTS)),
        wall_distance_m=pick.choice((0, 0.2, 1)) * pick.uniform(0, 5), shelf_q=pick.uniform(0.11, 0.7071),
        limiter_db=pick.uniform(-12, -0.1),
        **({'enclosure_type': 'ported', 'fb_hz': pick.uniform(10, 120)} if ported else {})))


generate(ShelfGridTests, 'width', [(width,) for width in (0.08, 0.115, 0.18, 0.2, 0.23, 0.46, 1.0)], check_shelf_width)
generate(ShelfGridTests, 'maximum', PLACEMENT_MAXIMA, check_shelf_maximum)
generate(ShelfGridTests, 'example', SHELF_EXAMPLES, check_shelf_example)
generate(ShelfGridTests, 'unsafe', SHELF_UNSAFE, check_shelf_unsafe)
generate(ShelfGridTests, 'unusable', [(name,) for name in SHELF_NUMBERS], check_shelf_not_a_number)
generate(ShelfGridTests, 'preset', [(name,) for name in SHELF_SAFE], check_shelf_preset)
generate(ShelfGridTests, 'refused', [(name, *output) for name in SHELF_REFUSED
                                     for output in ((), ('--json',), ('--emit-yaml',))], check_shelf_refused_preset)
generate(ShelfGridTests, 'random', [(seed,) for seed in range(40)], check_shelf_random)


if __name__ == '__main__':
    unittest.main()
