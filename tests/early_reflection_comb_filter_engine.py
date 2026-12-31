"""Tests of garage_audio.early_reflection_comb_filter_engine. Synthetic: no device, no network, no audio.

The CamillaDSP check unpacks the vendored 4.1.3 binary and libasound into a temporary directory and fails, never
skips, if that cannot run.
"""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import dsp_linter  # noqa: E402
from garage_audio import early_reflection_comb_filter_engine as engine  # noqa: E402

_SPEC = importlib.util.spec_from_file_location('erc_yaml_reader', ROOT / 'examples/dsp-linter/lint_dsp_config.py')
YAML = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(YAML)

MODULE = 'garage_audio.early_reflection_comb_filter_engine'
DOC = ROOT / 'docs/early-reflection-comb-filter-engine.md'
BINARY_SHA = 'e69090287d9af87eeb5720d59cf8ebf8cab1ed3adbe24de1dd60b66a47f5385b'
LIBRARY_SHA = '9dabddc79cc29b4f69058ac7d94ac11e82a4d6d8cc8c9148cb8377705790c7ea'
ENVIRONMENT = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1', 'COLUMNS': '100'}

C20 = 331.3 * math.sqrt(1 + 20 / 273.15)
ROOM = dict(room=(5.0, 4.0, 3.0), speakers=((1.0, 1.0, 1.0),), listener=(3.0, 2.0, 2.0))


def cli(*arguments):
    return subprocess.run([sys.executable, '-m', MODULE, *arguments], cwd=ROOT, env=ENVIRONMENT, text=True,
                          capture_output=True, timeout=120)


def call(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = engine.main(list(arguments))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def records(report, index=0):
    return {record['surface']: record for record in report['speakers'][index]['reflections']}


class GeometryTests(unittest.TestCase):
    def test_hand_computed_reflections(self):
        report = engine.analyze(**ROOM)
        found = records(report)
        direct = math.sqrt(4 + 1 + 1)
        # Images: front (-1,1,1), rear (9,1,1), left (1,-1,1), right (1,7,1), floor (1,1,-1), ceiling (1,1,5).
        expected = {
            'front': ((0.0, 1.25, 1.25), math.sqrt(16 + 1 + 1)),
            'rear': ((5.0, 1 + 2 / 3, 1 + 2 / 3), math.sqrt(36 + 1 + 1)),
            'left': ((1 + 2 / 3, 0.0, 1 + 1 / 3), math.sqrt(4 + 9 + 1)),
            'right': ((2.2, 4.0, 1.6), math.sqrt(4 + 25 + 1)),
            'floor': ((1 + 2 / 3, 1 + 1 / 3, 0.0), math.sqrt(4 + 1 + 9)),
            'ceiling': ((2 + 1 / 3, 1 + 2 / 3, 3.0), math.sqrt(4 + 1 + 9)),
        }
        self.assertEqual(set(found), set(expected))
        for surface, (point, reflected) in expected.items():
            with self.subTest(surface):
                record = found[surface]
                for got, wanted in zip(record['mirror_point_m'], point):
                    self.assertAlmostEqual(got, wanted, delta=1e-4)
                self.assertAlmostEqual(record['reflected_m'], reflected, delta=1e-4)
                self.assertAlmostEqual(record['path_difference_m'], reflected - direct, delta=1e-4)
                self.assertAlmostEqual(record['delay_ms'], 1000 * (reflected - direct) / C20, delta=1e-3)

    def test_level_is_distance_absorption_and_directivity(self):
        record = records(engine.analyze(**ROOM))['floor']
        speaker, listener, point = (1, 1, 1), (3, 2, 2), (1 + 2 / 3, 1 + 1 / 3, 0)
        a = [y - x for x, y in zip(speaker, listener)]
        b = [y - x for x, y in zip(speaker, point)]
        cosine = sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))
        expected = (-20 * math.log10(math.sqrt(14) / math.sqrt(6)) + 10 * math.log10(1 - 0.02) - 6 * (1 - cosine))
        self.assertAlmostEqual(record['level_db'], expected, delta=1e-3)

    def test_aim_changes_only_the_directivity(self):
        plain = records(engine.analyze(**ROOM))['floor']
        down = records(engine.analyze(aims=((1 + 2 / 3, 1 + 1 / 3, 0.0),), **ROOM))['floor']
        self.assertGreater(down['level_db'], plain['level_db'])
        self.assertEqual(down['delay_ms'], plain['delay_ms'])

    def test_mirror_point_property(self):
        speaker, listener = (0.7, 1.9, 0.4), (3.3, 0.6, 2.1)
        for axis, position in ((0, 0.0), (0, 5.0), (1, 0.0), (1, 4.0), (2, 0.0), (2, 3.0)):
            point, image = engine.image_point(speaker, listener, axis, position)
            self.assertAlmostEqual(math.dist(speaker, point) + math.dist(point, listener), image, places=9)
            sines = [abs(end[axis] - position) / math.dist(end, point) for end in (speaker, listener)]
            self.assertAlmostEqual(sines[0], sines[1], places=9)

    def test_bench_counts_only_on_the_surface_and_below_both(self):
        base = dict(room=(5.0, 4.0, 3.0), speakers=((1.0, 2.0, 1.5),), listener=(2.0, 2.0, 1.5))
        record = records(engine.analyze(bench=(1.0, 1.0, 2.0, 1.0, 3.0), **base))['bench']
        self.assertEqual(record['mirror_point_m'], [1.5, 2.0, 1.0])
        self.assertAlmostEqual(record['path_difference_m'], math.sqrt(2) - 1, delta=1e-4)
        for bench in ((1.0, 1.6, 2.0, 1.0, 3.0), (1.5, 1.0, 2.0, 1.0, 3.0), (1.7, 1.0, 2.0, 1.0, 3.0)):
            self.assertNotIn('bench', records(engine.analyze(bench=bench, **base)), bench)

    def test_surface_materials(self):
        for material, absorption in (('concrete', 0.02), ('steel_door', 0.1), ('drywall', 0.05), ('plywood', 0.1),
                                     ('acoustic_panel', 0.9)):
            record = records(engine.analyze(surfaces={'left': material}, **ROOM))['left']
            self.assertAlmostEqual(record['surface_db'], 10 * math.log10(1 - absorption), delta=1e-3)

    def test_comb_values(self):
        notches, peaks = engine.comb(1.0)
        for n, value in enumerate(notches, 1):
            self.assertAlmostEqual(value, (2 * n - 1) * C20 / 2)
        for n, value in enumerate(peaks, 1):
            self.assertAlmostEqual(value, n * C20)
        self.assertAlmostEqual(engine.comb(1.0, 0.0)[0][0], 331.3 / 2)
        self.assertEqual(engine.comb(0.0), ((), ()))
        self.assertEqual(engine.comb(1e-9), ((), ()))
        self.assertEqual(engine.comb(0.001), ((), ()))          # the first notch is far above 20 kHz
        self.assertAlmostEqual(engine.comb(20.0)[0][0], C20 / 40)

    def test_points_close_to_a_surface(self):
        report = engine.analyze(room=(5.0, 4.0, 3.0), speakers=((1.0, 1.0, 0.01),), listener=(3.0, 2.0, 0.01))
        self.assertEqual(records(report)['floor']['notches_hz'], [])

    def test_invalid_values(self):
        cases = (dict(room=(True, 4, 3)), dict(room=(math.nan, 4, 3)), dict(room=(math.inf, 4, 3)),
                 dict(room=('5', 4, 3)), dict(room=(10 ** 400, 4, 3)), dict(speakers=((6, 1, 1),)),
                 dict(listener=(3, 0, 2)), dict(listener=(1.0, 1.0, 1.0)), dict(speakers=()),
                 dict(speakers=((1, 1, 1),) * 3), dict(surfaces={'floor': 'cheese'}), dict(surfaces={'roof': 'drywall'}),
                 dict(temperature_c=True), dict(bench=(1, 2, 1, 0, 1)), dict(aims=((1, 1, 1),)),
                 dict(eq=((100, math.nan),)), dict(nonsense=1))
        for change in cases:
            with self.subTest(change=str(change)[:60]), self.assertRaises(engine.EarlyReflectionError):
                engine.analyze(**{**ROOM, **change})
        with self.assertRaises(engine.EarlyReflectionError):
            engine.analyze(preset='nothing')
        with self.assertRaises(engine.EarlyReflectionError):
            engine.analyze()


    def test_invalid_temperature(self):
        for value in (True, 1000, math.nan, math.inf, 'x', None):
            for path in (0.0, 1.0, 20.0):
                with self.subTest(value=value, path=path), self.assertRaises(engine.EarlyReflectionError):
                    engine.comb(path, value)
        for value in (True, 1000, math.nan, math.inf):
            for function in (engine.analyze, engine.dsp_config):
                with self.subTest(value=value), self.assertRaises(engine.EarlyReflectionError):
                    function('bare-concrete-floor-bounce', temperature_c=value)

    def test_helpers_raise_only_the_engine_error(self):
        point = (1.0, 1.0, 1.0)
        calls = (lambda: engine.classify('a', 1.0), lambda: engine.classify(math.nan, 1.0),
                 lambda: engine.classify(-3.0, math.inf), lambda: engine.image_point(None, point, 0, 0.0),
                 lambda: engine.image_point(point, point, 3, 0.0), lambda: engine.image_point(point, point, 0, 1.0),
                 lambda: engine.image_point(point, (-1.0, 1.0, 1.0), 0, 0.0),
                 lambda: engine.off_axis_db(point, None, point), lambda: engine.off_axis_db((1, 1), point, point),
                 lambda: engine.check_bounds({}), lambda: engine.check_bounds(None),
                 lambda: engine.check_bounds({'devices': {}, 'filters': {'a': 1}, 'pipeline': []}))
        for number, call_it in enumerate(calls):
            with self.subTest(number), self.assertRaises(engine.EarlyReflectionError):
                call_it()

    def test_no_generated_cut_is_left_out_silently(self):
        record = dict(surface='floor', level_db=-3.0, peaks_hz=[400.0], notches_hz=[], distance_db=-9.0)
        speaker = {'speaker': 'left', 'reflections': [record, {**record, 'surface': 'ceiling', 'peaks_hz': [420.0]},
                                                      {**record, 'surface': 'rear', 'peaks_hz': []}]}
        cuts, notes = engine._cuts(speaker, [speaker])
        self.assertEqual([cut[3] for cut in cuts], ['floor'])
        self.assertEqual(len(notes), 2)
        self.assertIn('ceiling peak at 420 Hz', notes[0])
        self.assertIn('left rear: it has no peak', notes[1])


class VerdictTests(unittest.TestCase):
    def test_margin_boundary(self):
        self.assertEqual(engine.classify(-6.0, 20.0), 'pass')
        self.assertEqual(engine.classify(-5.999, 20.0), 'warn')

    def test_itdg_boundary(self):
        self.assertEqual(engine.classify(-8.0, 6.0), 'pass')
        self.assertEqual(engine.classify(-8.0, 5.999), 'warn')

    def test_significance_boundary(self):
        self.assertEqual(engine.classify(-10.0, 2.0), 'warn')
        self.assertEqual(engine.classify(-10.001, 2.0), 'pass')

    def test_both_criteria_fail(self):
        self.assertEqual(engine.classify(-5.999, 5.999), 'fail')

    def test_presets(self):
        self.assertEqual(len(engine.PRESETS), 8)
        expected = {'two-car-treated-symmetric': 'pass', 'bare-concrete-floor-bounce': 'fail',
                    'front-wall-sbir-dip': 'warn', 'workbench-nearfield-comb-warn': 'warn',
                    'asymmetric-side-wall-slap': 'fail', 'low-ceiling-garage-warn': 'warn',
                    'steel-door-rear-slap': 'fail', 'unsafe-notch-boost-fail': 'fail'}
        self.assertEqual({name: engine.analyze(name)['verdict'] for name in engine.PRESETS}, expected)

    def test_reported_causes(self):
        def surfaces(name, code='severe_comb'):
            return {f['surface'] for f in engine.analyze(name)['findings'] if f['code'] == code}

        self.assertEqual(surfaces('bare-concrete-floor-bounce'), {'floor'})
        self.assertEqual(surfaces('workbench-nearfield-comb-warn'), {'bench'})
        self.assertEqual(surfaces('low-ceiling-garage-warn'), {'ceiling'})
        self.assertEqual(surfaces('steel-door-rear-slap'), {'rear'})
        self.assertEqual(surfaces('front-wall-sbir-dip', 'sbir_dip'), {'front'})
        self.assertEqual(surfaces('asymmetric-side-wall-slap', 'asymmetry'), {'side walls'})

    def test_repositioning_is_true_at_the_new_position(self):
        for name in engine.PRESETS:
            report = engine.analyze(name)
            for move in report['repositioning']:
                with self.subTest(name=name, move=move['move'], axis=move['axis']):
                    again = engine.analyze(name, speakers=move['speakers_m'], listener=move['listener_m'])
                    self.assertEqual(len([f for f in again['findings'] if f['code'] != 'boost_refused']),
                                     move['findings_after'])
        self.assertTrue(engine.analyze('bare-concrete-floor-bounce')['repositioning'])

    def test_no_move_below_the_bench_top(self):
        for move in engine.analyze('workbench-nearfield-comb-warn')['repositioning']:
            self.assertTrue(all(point[2] > 0.9 for point in (*move['speakers_m'], move['listener_m'])))

    def test_treatment_thickness(self):
        item = engine.analyze('bare-concrete-floor-bounce')['treatments'][0]
        self.assertAlmostEqual(item['min_porous_thickness_m'], C20 / (4 * item['first_notch_hz']), delta=1e-3)
        self.assertIn('Impractically', item['note'])
        self.assertFalse(item['practical'])


class BoundTests(unittest.TestCase):
    def refused(self, **options):
        with self.assertRaises(engine.EarlyReflectionError, msg=str(options)):
            engine.dsp_config('bare-concrete-floor-bounce', **options)

    def accepted(self, **options):
        return engine.dsp_config('bare-concrete-floor-bounce', **options)

    def test_limiter(self):
        for value in (-12.0, -0.1):
            self.assertEqual(self.accepted(limiter_dbfs=value)['config']['filters']['output_limiter']
                             ['parameters']['clip_limit'], value)
        for value in (-12.001, -0.099, 0.0, True, math.nan):
            self.refused(limiter_dbfs=value)

    def test_eq_gain(self):
        self.accepted(eq=((100.0, 0.0),))
        self.accepted(shelves=((100.0, 0.0),))
        self.refused(eq=((100.0, 0.001),))
        self.refused(shelves=((100.0, 0.001),))
        self.accepted(eq=((100.0, -12.0),))
        self.refused(eq=((100.0, -12.001),))

    def test_shelf_q(self):
        self.accepted(shelves=((100.0, -3.0, 0.7071),))
        self.refused(shelves=((100.0, -3.0, 0.7072),))

    def test_signal_ceilings_and_play_cap(self):
        for name, limit in (('sweep_dbfs', -12.0), ('identify_dbfs', -20.0), ('play_minutes', 240.0)):
            self.accepted(**{name: limit})
            self.refused(**{name: limit + 0.001})

    def test_tweeter_highpass(self):
        self.accepted(layout='biamp', tweeter_hpf_hz=800.0)
        self.refused(layout='biamp', tweeter_hpf_hz=799.999)

    def test_sub_delay(self):
        for value in (0.0, 20.0):
            self.accepted(layout='2.1', sub_delay_ms=value)
        for value in (-0.001, 20.001):
            self.refused(layout='2.1', sub_delay_ms=value)

    def test_subsonic(self):
        for tuning, floor in ((20.0, 18.0), (40.0, 28.0)):
            self.accepted(layout='2.1', port_tuning_hz=tuning, subsonic_hz=floor)
            self.refused(layout='2.1', port_tuning_hz=tuning, subsonic_hz=floor - 0.001)
        self.refused(layout='2.1', subsonic_hz=30.0)

    def test_options_of_another_layout(self):
        self.refused(tweeter_hpf_hz=2000.0)
        self.refused(sub_delay_ms=1.0)
        self.refused(layout='5.1')

    def test_the_whole_chain_is_checked(self):
        good = engine.dsp_config('front-wall-sbir-dip', '2.1', port_tuning_hz=30.0)['config']
        engine.check_bounds(good, ported=[2], port_tuning_hz=30.0)

        def broken(change):
            config = copy.deepcopy(good)
            change(config)
            with self.assertRaises(engine.EarlyReflectionError):
                engine.check_bounds(config, ported=[2], port_tuning_hz=30.0)

        broken(lambda c: c['filters'].update(loud={'type': 'Gain', 'parameters': {'gain': 6}}))
        broken(lambda c: c.update(processors={'boost': {'type': 'Compressor', 'parameters': {'makeup_gain': 9}}}))
        broken(lambda c: c['devices'].update(volume_limit=20))
        broken(lambda c: c['mixers']['layout']['mapping'][0]['sources'][0].update(gain=3.0))
        broken(lambda c: c['mixers']['layout']['mapping'][2]['sources'][0].update(gain=0.0))
        broken(lambda c: c['pipeline'][-1]['names'].remove('output_limiter'))
        broken(lambda c: c['pipeline'][-1]['names'].remove('subsonic'))
        with self.assertRaises(engine.EarlyReflectionError):
            engine.check_bounds(good, tweeters=[2])

    def test_a_lint_warning_refuses(self):
        original = dsp_linter.lint_dsp_config

        def warn(config, **options):
            return {**original(config, **options), 'warnings': ['something']}

        dsp_linter.lint_dsp_config = warn
        try:
            self.refused()
        finally:
            dsp_linter.lint_dsp_config = original

    def test_boost_refused_by_api_and_cli(self):
        report = engine.analyze('unsafe-notch-boost-fail')
        self.assertEqual((report['verdict'], report['refused']), ('fail', True))
        self.assertIn('notch', report['findings'][0]['message'])
        for layout in engine.LAYOUTS:
            with self.assertRaises(engine.EarlyReflectionError) as caught:
                engine.dsp_config('unsafe-notch-boost-fail', layout)
            self.assertEqual(caught.exception.code, 'boost_refused')
            done = cli('dsp-config', '--preset', 'unsafe-notch-boost-fail', '--layout', layout)
            self.assertEqual((done.returncode, done.stdout), (2, ''))
            self.assertIn('Refused', done.stderr)
        for arguments in (('--eq', '100:3'), ('--shelf', '100:0.5')):
            for command in ('analyze', 'dsp-config'):
                status, out, _ = call(command, '--preset', 'two-car-treated-symmetric', *arguments)
                self.assertEqual(status, 2)
                self.assertNotIn('devices:', out)

    def test_cuts_avoid_the_notches_of_other_surfaces(self):
        # A user cut on a notch is allowed, and the configuration says so.
        result = engine.dsp_config('two-car-treated-symmetric', eq=((454.0, -3.0),))
        self.assertIn('lands on a notch', result['yaml'])


class CamillaTests(unittest.TestCase):
    """Every layout, parsed from the YAML text: dsp_linter and the real camilladsp --check."""

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        root = Path(cls.directory.name)
        vendor = ROOT / 'vendor/dsp'
        with tarfile.open(vendor / 'camilladsp-linux-amd64-v4.1.3.tar.gz') as archive:
            binary = archive.extractfile('camilladsp').read()
        package = (vendor / 'libasound2_1.2.8-1+b1_amd64.deb').read_bytes()
        assert package.startswith(b'!<arch>\n')
        offset, data = 8, None
        while offset < len(package):
            name = package[offset:offset + 16].decode().strip().rstrip('/')
            size = int(package[offset + 48:offset + 58])
            if name.startswith('data.tar'):
                data = package[offset + 60:offset + 60 + size]
            offset += 60 + size + size % 2
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            library = archive.extractfile('./usr/lib/x86_64-linux-gnu/libasound.so.2.0.0').read()
        assert hashlib.sha256(binary).hexdigest() == BINARY_SHA
        assert hashlib.sha256(library).hexdigest() == LIBRARY_SHA
        cls.binary = root / 'camilladsp'
        cls.binary.write_bytes(binary)
        cls.binary.chmod(0o700)
        (root / 'libasound.so.2').write_bytes(library)
        cls.environment = {**os.environ, 'LD_LIBRARY_PATH': str(root)}
        version = cls.run_binary('--version')
        assert version.returncode == 0 and version.stdout.startswith('CamillaDSP 4.1.3'), version

    @classmethod
    def run_binary(cls, *arguments):
        return subprocess.run([str(cls.binary), *arguments], env=cls.environment, capture_output=True, text=True,
                              timeout=60)

    def camilla(self, text):
        path = Path(self.directory.name) / 'config.yml'
        path.write_text(text)
        return self.run_binary('--check', str(path))

    def test_the_check_can_fail(self):
        self.assertNotEqual(self.camilla('devices: {}\n').returncode, 0)

    def test_every_layout(self):
        variants = [('stereo', {}), ('stereo', {'port_tuning_hz': 45.0}), ('2.1', {}),
                    ('2.1', {'port_tuning_hz': 30.0, 'sub_delay_ms': 20.0}), ('2.1', {'sub_delay_ms': 0.0004}),
                    ('2.1', {'port_tuning_hz': 25.71, 'sub_crossover_hz': 200.0}), ('biamp', {}),
                    ('biamp', {'port_tuning_hz': 50.0, 'tweeter_hpf_hz': 800.0}),
                    ('stereo', {'eq': ((454.0, -3.0),), 'shelves': ((120.0, -4.0, 0.7071),), 'limiter_dbfs': -0.1})]
        setups = [(name, {}) for name in engine.PRESETS if name != 'unsafe-notch-boost-fail']
        setups.append((None, ROOM))             # one speaker, own room
        count = 0
        for preset, room in setups:
            for layout, options in variants:
                with self.subTest(preset=preset, layout=layout, **options):
                    result = engine.dsp_config(preset, layout, **options, **room)
                    parsed = YAML.parse_yaml(result['yaml'])
                    self.assertEqual(parsed, result['config'])
                    report = dsp_linter.lint_dsp_config(parsed, **result['lint_options'])
                    self.assertEqual((report['verdict'], report['warnings']), ('pass', []))
                    done = self.camilla(result['yaml'])
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                    count += 1
        self.assertEqual(count, len(setups) * len(variants))

    def chains(self, result):
        """Per output, the (type, freq, gain) of its Biquads in the emitted YAML, which lints and passes CamillaDSP."""
        parsed = YAML.parse_yaml(result['yaml'])
        report = dsp_linter.lint_dsp_config(parsed, **result['lint_options'])
        self.assertEqual((report['verdict'], report['warnings']), ('pass', []))
        done = self.camilla(result['yaml'])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        found = []
        for step in parsed['pipeline']:
            if step['type'] != 'Filter':
                continue
            self.assertEqual(step['names'][-1], 'output_limiter')
            values = [parsed['filters'][name]['parameters'] for name in step['names']]
            found.append([(v['type'], v['freq'], v['gain']) for v in values if 'gain' in v])
        return found

    def test_every_requested_cut_reaches_every_output(self):
        # Below, at and above the crossover of the layout, and the ends of the allowed ranges, all at once.
        cases = (('stereo', {}, (20.0, 50.0, 80.0, 200.0, 1000.0)),
                 ('2.1', {'sub_crossover_hz': 80.0}, (20.0, 50.0, 80.0, 200.0, 1000.0)),
                 ('2.1', {'sub_crossover_hz': 200.0, 'port_tuning_hz': 30.0}, (20.0, 199.0, 200.0, 201.0)),
                 ('biamp', {'tweeter_hpf_hz': 800.0}, (20.0, 500.0, 800.0, 1000.0)),
                 ('biamp', {'port_tuning_hz': 50.0}, (20.0, 1000.0)))
        shelves = ((20.0, -2.0), (80.0, -3.0), (500.0, -12.0))
        for layout, options, frequencies in cases:
            eq = tuple((freq, -1.0 - number) for number, freq in enumerate(frequencies))
            wanted = [('Peaking', *item) for item in eq] + [('Lowshelf', *item) for item in shelves]
            with self.subTest(layout=layout, **options):
                found = self.chains(engine.dsp_config('two-car-treated-symmetric', layout, eq=eq, shelves=shelves,
                                                      **options))
                self.assertEqual(len(found), {'stereo': 2, '2.1': 3, 'biamp': 4}[layout])
                for output, chain in enumerate(found):
                    self.assertEqual(chain, wanted, output)

    def test_generated_cuts_are_in_the_outputs_of_their_side(self):
        # asymmetric-side-wall-slap: 689 Hz on the left, 186 Hz on the right.
        left, right = ('Peaking', 689, -3.0), ('Peaking', 186, -3.0)
        cases = (('stereo', {}, [[left], [right]]),
                 ('2.1', {'sub_crossover_hz': 80.0}, [[left], [right], []]),
                 ('2.1', {'sub_crossover_hz': 200.0}, [[left], [right], []]),
                 ('biamp', {'tweeter_hpf_hz': 800.0}, [[left], [right], [left], [right]]))
        for layout, options, wanted in cases:
            with self.subTest(layout=layout, **options):
                result = engine.dsp_config('asymmetric-side-wall-slap', layout, **options)
                found = [[(kind, round(freq), gain) for kind, freq, gain in chain] for chain in self.chains(result)]
                self.assertEqual(found, wanted)
                below = options.get('sub_crossover_hz') == 200.0
                self.assertEqual('right 186 Hz cut is at or below the crossover' in result['yaml'], below)
                self.assertNotIn('left 689 Hz cut is at or below', result['yaml'])

    def test_cli_yaml(self):
        for layout in engine.LAYOUTS:
            done = cli('dsp-config', '--preset', 'bare-concrete-floor-bounce', '--layout', layout)
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            speakers = {'2.1': [], 'stereo': [], 'biamp': [0, 1]}[layout]
            report = dsp_linter.lint_dsp_config(YAML.parse_yaml(done.stdout), speaker_mode=layout,
                                                tweeter_channels=speakers or None)
            self.assertEqual((report['verdict'], report['warnings']), ('pass', []))
            self.assertEqual(self.camilla(done.stdout).returncode, 0)


class CommandLineTests(unittest.TestCase):
    def test_exit_codes(self):
        for name, status in (('two-car-treated-symmetric', 0), ('low-ceiling-garage-warn', 1),
                             ('steel-door-rear-slap', 2), ('unsafe-notch-boost-fail', 2)):
            for command in ('analyze', 'reflections', 'comb', 'mirrors'):
                self.assertEqual(call(command, '--preset', name)[0], status, (command, name))
            self.assertEqual(cli('analyze', '--preset', name).returncode, status)
        self.assertEqual(call('presets')[0], 0)
        self.assertEqual(call('thresholds')[0], 0)
        for arguments in ((), ('nothing',), ('analyze',), ('analyze', '--room', '1'), ('analyze', '--preset', 'x'),
                          ('compare', '--preset', 'two-car-treated-symmetric'), ('analyze', '--eq', 'a:b'),
                          ('analyze', '--surface', 'floor')):
            status, out, err = call(*arguments)
            self.assertEqual((status, out), (2, ''), arguments)
            self.assertTrue(err.startswith('error: '), err)
        self.assertEqual(call('--help')[0], 0)
        self.assertIn('front-left floor corner', ' '.join(call('--help')[1].split()))
        self.assertIn('front-left floor corner', ' '.join(call('analyze', '--help')[1].split()))

    def test_own_room(self):
        status, out, _ = call('reflections', '--room', '5', '4', '3', '--speaker', '1', '1', '1', '--listener', '3',
                              '2', '2', '--surface', 'floor=acoustic_panel', '--aim', '3', '2', '2', '--bench', '0.5',
                              '0', '5', '0', '4', '--temperature-c', '10', '--json')
        report = json.loads(out)
        self.assertEqual(status, engine.EXIT_CODES[report['verdict']])
        self.assertIn('bench', records(report))
        self.assertEqual(records(report)['floor']['material'], 'acoustic_panel')

    def test_compare(self):
        status, out, _ = call('compare', '--preset', 'bare-concrete-floor-bounce', '--against',
                              'two-car-treated-symmetric', '--json')
        report = json.loads(out)
        self.assertEqual((status, report['before']['verdict'], report['after']['verdict']), (0, 'fail', 'pass'))
        status, out, _ = call('compare', '--preset', 'front-wall-sbir-dip', '--move-speaker', '1.2', '2.1', '1.2',
                              '--move-speaker', '1.2', '3.9', '1.2', '--move-listener', '2.3', '3', '1.2')
        self.assertEqual(status, 0, out)

    def test_json_of_every_command(self):
        preset = ('--preset', 'two-car-treated-symmetric')
        for arguments in (('analyze', *preset), ('reflections', *preset), ('comb', *preset), ('mirrors', *preset),
                          ('compare', *preset, '--against', 'two-car-treated-symmetric'), ('dsp-config', *preset),
                          ('presets',), ('thresholds',)):
            status, out, _ = call(*arguments, '--json')
            self.assertEqual(status, 0, arguments)
            json.loads(out, parse_constant=self.fail)
        status, out, _ = call('dsp-config', '--preset', 'unsafe-notch-boost-fail', '--json')
        self.assertEqual((status, json.loads(out)['code']), (2, 'boost_refused'))

    def test_closed_pipe(self):
        for arguments, status in ((('analyze', '--preset', 'steel-door-rear-slap', '--json'), 2),
                                  (('dsp-config', '--preset', 'two-car-treated-symmetric'), 0), (('--help',), 0),
                                  (('comb', '--help'), 0)):
            read, write = os.pipe()
            os.close(read)
            try:
                done = subprocess.run([sys.executable, '-m', MODULE, *arguments], cwd=ROOT, env=ENVIRONMENT,
                                      stdout=write, stderr=subprocess.PIPE, text=True, timeout=60)
            finally:
                os.close(write)
            self.assertEqual((done.returncode, done.stderr), (status, ''), arguments)


class DocumentationTests(unittest.TestCase):
    def test_every_console_block(self):
        blocks = re.findall(r'^```console\n(.*?)^```$', DOC.read_text(), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for block in blocks:
            command, _, expected = block.partition('\n')
            with self.subTest(command):
                self.assertTrue(command.startswith(f'$ python3 -m {MODULE}'), command)
                done = subprocess.run([sys.executable, *shlex.split(command)[2:]], cwd=ROOT, env=ENVIRONMENT,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
                self.assertEqual(done.stdout, expected)


if __name__ == '__main__':
    unittest.main()
