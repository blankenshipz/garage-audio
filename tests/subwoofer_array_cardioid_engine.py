"""Gradient cardioid and end-fire engine: closed forms, refusals, DSP configurations and CLI. Synthetic, stdlib only."""
import contextlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import subwoofer_array_cardioid_engine as engine  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.subwoofer_array_cardioid_engine'
C20 = 331.3 * math.sqrt(1 + 20 / 273.15)
FREQUENCIES = (20.0, 27.5, 35.0, 50.0, 61.0, 80.0, 113.0, 160.0)
LAYOUTS = (
    {'topology': 'gradient-cardioid'}, {'topology': 'endfire-2'}, {'topology': 'endfire-3'},
    {'topology': 'gradient-cardioid', 'layout': 'bi-amp-cardioid', 'tweeter_hpf_hz': 2200.0},
)


def camilladsp():
    found = shutil.which('camilladsp')
    if found:
        return found
    return '/usr/local/bin/camilladsp' if os.path.exists('/usr/local/bin/camilladsp') else None


def run(*arguments):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = engine.main(list(arguments))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def magnitude(topology, freq, angle, spacing=1.4, **values):
    setup = engine.make_setup(topology=topology, spacing_m=spacing, **values)
    return abs(engine.pressure(engine.array_elements(setup), freq, angle, C20))


def read_yaml(text):
    """Reads back the block YAML that the engine writes; there is no YAML package in the standard library."""
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith('#') and line != '---']

    def scalar(value):
        try:
            return json.loads(value)
        except ValueError:
            return value

    def block(index, indent):
        if lines[index].lstrip().startswith('- '):
            result = []
            while index < len(lines) and lines[index].startswith(' ' * indent + '- '):
                item = lines[index][indent + 2:]
                if ':' in item:
                    lines[index] = ' ' * (indent + 2) + item
                    value, index = block(index, indent + 2)
                else:
                    value, index = scalar(item), index + 1
                result.append(value)
            return result, index
        result = {}
        while index < len(lines) and len(lines[index]) - len(lines[index].lstrip()) == indent \
                and not lines[index].lstrip().startswith('- '):
            key, _, value = lines[index].strip().partition(':')
            index += 1
            if value.strip():
                result[key] = scalar(value.strip())
            else:
                result[key], index = block(index, len(lines[index]) - len(lines[index].lstrip()))
        return result, index

    value, end = block(0, 0)
    assert end == len(lines), lines[end]
    return value


class Physics(unittest.TestCase):
    def test_gradient_closed_forms(self):
        for spacing in (0.6, 1.0, 1.4, 2.5):
            for freq in FREQUENCIES:
                with self.subTest(spacing=spacing, freq=freq):
                    kd = 2 * math.pi * freq * spacing / C20
                    # The engine rounds delays to 1e-6 ms.
                    self.assertAlmostEqual(magnitude('gradient-cardioid', freq, 0, spacing), 2 * abs(math.sin(kd)), 6)
                    self.assertAlmostEqual(magnitude('gradient-cardioid', freq, 180, spacing), 0, 6)
                    self.assertAlmostEqual(magnitude('gradient-cardioid', freq, 90, spacing),
                                           2 * abs(math.sin(kd / 2)), 6)

    def test_gradient_forward_maximum_null_and_knee(self):
        d = 1.4
        peak = magnitude('gradient-cardioid', C20 / (4 * d), 0, d)
        self.assertAlmostEqual(peak, 2, 6)
        for factor in (0.97, 1.03):
            self.assertLess(magnitude('gradient-cardioid', factor * C20 / (4 * d), 0, d), peak)
        self.assertAlmostEqual(magnitude('gradient-cardioid', C20 / (2 * d), 0, d), 0, 6)
        knee = magnitude('gradient-cardioid', C20 / (6 * d), 0, d)
        self.assertAlmostEqual(20 * math.log10(peak / knee), 1.25, 2)
        report = engine.analyze_array(spacing_m=d)
        self.assertEqual(report['metrics']['headroom']['loss_at_knee_db'], 1.25)
        self.assertEqual(report['metrics']['headroom']['knee_hz'], round(C20 / (6 * d), 2))
        low, high = report['metrics']['forward_bandwidth_hz']
        self.assertAlmostEqual(low, C20 / (8 * d), delta=engine.GRID_STEP_HZ)
        self.assertAlmostEqual(high, 3 * C20 / (8 * d), delta=engine.GRID_STEP_HZ)

    def assert_range(self, found, low, high):
        self.assertIsNotNone(found)
        self.assertAlmostEqual(found[0], low, delta=engine.GRID_STEP_HZ)
        self.assertAlmostEqual(found[1], high, delta=engine.GRID_STEP_HZ)

    def test_forward_range_is_the_lobe_in_the_passband(self):
        for spacing in (1.79, 1.8):
            with self.subTest(spacing):
                metrics = engine.analyze_array(spacing_m=spacing, band_low_hz=30, band_high_hz=70)['metrics']
                self.assert_range(metrics['forward_bandwidth_hz'], C20 / (8 * spacing), 3 * C20 / (8 * spacing))
                self.assertIsNone(metrics['forward_bandwidth_note'])

    def test_forward_range_of_a_spacing_row_contains_the_target(self):
        row = engine.recommend_spacing(frequency_hz=50, topology='gradient-cardioid')['results'][0]
        self.assert_range(row['metrics']['forward_bandwidth_hz'], 25, 75)
        # The target decides, not the passband, which here is around the second lobe.
        row = engine.recommend_spacing(frequency_hz=30, topology='gradient-cardioid', band_low_hz=80,
                                       band_high_hz=100)['results'][0]
        self.assert_range(row['metrics']['forward_bandwidth_hz'], 20, 45)

    def test_forward_range_over_a_sweep_of_spacings(self):
        low, high = 25.0, 45.0
        # From 0.6 m the first maximum is inside the analysed range, so the threshold is that of the closed form.
        for index in range(60, 681):
            spacing = index / 100
            unit = C20 / (8 * spacing)
            lobes = [(max(k * unit, 20.0), min((k + 2) * unit, 160.0)) for k in range(1, 40, 4)]
            shared = [max(min(top, high) - max(bottom, low), 0) for bottom, top in lobes]
            best = max(shared)
            # Where two lobes share the same within the precision of the edges, either is right.
            right = [lobe for lobe, value in zip(lobes, shared) if value > 0 and best - value < 0.02]
            found = engine.analyze_array(spacing_m=spacing, band_low_hz=low, band_high_hz=high)
            found = found['metrics']['forward_bandwidth_hz']
            with self.subTest(spacing):
                if not best:                # close pairs: the first range starts above the passband
                    self.assertIsNone(found)
                    continue
                self.assertTrue(any(abs(found[0] - bottom) <= 0.5 and abs(found[1] - top) <= 0.5
                                    for bottom, top in right), (found, right))

    def test_forward_range_takes_the_lower_of_equals(self):
        metrics = engine.analyze_array(spacing_m=4.0, band_low_hz=20, band_high_hz=160)['metrics']
        # The range from 20 to 32 Hz is cut by the analysis; the whole ones above share as much, so the lowest of them.
        self.assert_range(metrics['forward_bandwidth_hz'], 5 * C20 / 32, 7 * C20 / 32)

    def test_no_forward_range_in_the_passband(self):
        arguments = {'spacing_m': 6.0, 'band_low_hz': 24.0, 'band_high_hz': 33.0}
        metrics = engine.analyze_array(**arguments)['metrics']
        self.assertIsNone(metrics['forward_bandwidth_hz'])
        self.assertIsNone(metrics['forward_bandwidth_limited_by_range'])
        self.assertEqual(metrics['forward_bandwidth_note'], 'no -3 dB range overlaps 24 to 33 Hz')
        cli = ('--spacing', '6', '--band-low', '24', '--band-high', '33')
        self.assertIn('Forward -3 dB      none (no -3 dB range overlaps 24 to 33 Hz)', run('analyze', *cli)[1])
        self.assertIsNone(json.loads(run('analyze', *cli, '--json')[1])['metrics']['forward_bandwidth_hz'])
        self.assertIn('forward -3 dB none (no -3 dB range', run('compare', *cli)[1])

    def test_endfire_forward_range_is_the_analysed_range(self):
        for topology in ('endfire-2', 'endfire-3'):
            metrics = engine.analyze_array(topology=topology, spacing_m=1.4)['metrics']
            self.assertEqual(metrics['forward_bandwidth_hz'], [20.0, 160.0])
            self.assertEqual(metrics['forward_bandwidth_limited_by_range'], [True, True])

    def test_forward_null_has_no_ratio_from_rounding_noise(self):
        report = engine.analyze_array(spacing_m=C20 / 250)
        row = next(item for item in report['levels'] if item['freq_hz'] == 125.0)
        self.assertEqual((row['front_db'], row['rear_db']), (engine.LEVEL_FLOOR_DB, engine.LEVEL_FLOOR_DB))
        self.assertEqual((row['front_to_back_db'], row['capped']), (0.0, False))
        self.assertEqual(engine.front_to_back_db(1e-7, 3e-6), (0.0, False))

    def test_endfire_closed_forms(self):
        d = 1.4
        for freq in FREQUENCIES:
            with self.subTest(freq=freq):
                kd = 2 * math.pi * freq * d / C20
                self.assertAlmostEqual(20 * math.log10(magnitude('endfire-2', freq, 0)), 6.02, 2)
                self.assertAlmostEqual(20 * math.log10(magnitude('endfire-3', freq, 0)), 9.54, 2)
                self.assertAlmostEqual(magnitude('endfire-2', freq, 180), 2 * abs(math.cos(kd)), 6)
                self.assertAlmostEqual(magnitude('endfire-3', freq, 180), abs(1 + 2 * math.cos(2 * kd)), 6)
        self.assertAlmostEqual(magnitude('endfire-2', C20 / (4 * d), 180), 0, 6)

    def test_delays_and_which_sub_is_where(self):
        step = 1.4 / C20 * 1000
        expected = {'gradient-cardioid': [('front', 0.7, 0, False), ('rear', -0.7, 1, True)],
                    'endfire-2': [('front', 0.7, 1, False), ('rear', -0.7, 0, False)],
                    'endfire-3': [('front', 1.4, 2, False), ('middle', 0.0, 1, False), ('rear', -1.4, 0, False)]}
        for topology, subs in expected.items():
            found = engine.array_elements(engine.make_setup(topology=topology, spacing_m=1.4))
            for item, (name, position, steps, inverted) in zip(found, subs, strict=True):
                self.assertEqual((item.name, item.position_m, item.inverted), (name, position, inverted))
                self.assertAlmostEqual(item.delay_ms, steps * step, 5)

    def test_temperature(self):
        self.assertEqual(engine.analyze_array(spacing_m=1.4, temperature_c=0)['speed_of_sound_mps'], 331.3)
        cold = engine.analyze_array(preset='cold-winter-garage-detune-warn')
        expected = 1.4 / C20 * 1000 * (C20 / (331.3 * math.sqrt(1 - 20 / 273.15)) - 1)
        self.assertAlmostEqual(cold['metrics']['delay_error_ms'], expected, 3)
        self.assertLess(cold['metrics']['average_rear_rejection_db'], 30)
        matched = engine.analyze_array(spacing_m=1.4, temperature_c=-20)
        self.assertEqual((matched['status'], matched['metrics']['delay_error_ms']), ('pass', 0.0))

    def test_cap_and_trim(self):
        perfect = engine.analyze_array(spacing_m=1.4)
        self.assertEqual(perfect['metrics']['peak_front_to_back_db'], engine.RATIO_CAP_DB)
        self.assertEqual(perfect['metrics']['average_rear_rejection_db'], engine.RATIO_CAP_DB)
        self.assertTrue(perfect['metrics']['ratio_cap_applied'])
        trimmed = engine.analyze_array(spacing_m=1.4, rear_trim_db=-6)
        self.assertFalse(trimmed['metrics']['ratio_cap_applied'])
        g = 10 ** (-6 / 20)
        self.assertAlmostEqual(magnitude('gradient-cardioid', 50, 180, rear_trim_db=-6), 1 - g, 6)
        json.dumps(perfect, allow_nan=False)
        self.assertEqual(engine.front_to_back_db(0, 0), (0.0, False))
        self.assertEqual(engine.front_to_back_db(0, 1), (-engine.RATIO_CAP_DB, True))

    def test_polar(self):
        report = engine.polar_response(spacing_m=1.4)
        self.assertEqual([row['angle_deg'] for row in report['polar']], list(range(0, 360, 15)))
        rows = {row['angle_deg']: row for row in report['polar']}
        self.assertEqual(rows[0]['relative_db'], [0.0, 0.0, 0.0])
        self.assertEqual(rows[180]['level_db'], [engine.LEVEL_FLOOR_DB] * 3)
        for angle in range(15, 180, 15):
            self.assertEqual(rows[angle]['level_db'], rows[360 - angle]['level_db'])


class Verdicts(unittest.TestCase):
    EXPECTED = {
        'gradient-cardioid-house-wall': ('pass', []), 'endfire-2sub-deep-bay': ('pass', []),
        'endfire-3sub-shop-floor': ('pass', []), 'compact-gradient-1m-warn': ('warn', ['LOW_FREQUENCY_LOSS']),
        'cold-winter-garage-detune-warn': ('warn', ['TEMPERATURE_DETUNE']), 'ported-cardioid-subsonic': ('pass', []),
        'excessive-spacing-delay-fail': ('fail', 'delay_out_of_range'),
        'unsafe-positive-trim-fail': ('fail', 'out_of_range'),
    }

    def test_every_preset(self):
        self.assertEqual(set(engine.PRESETS), set(self.EXPECTED))
        for name, (status, detail) in self.EXPECTED.items():
            with self.subTest(name):
                code, out, _ = run('analyze', '--preset', name, '--json')
                report = json.loads(out)
                self.assertEqual(report['status'], status)
                self.assertEqual(code, ('pass', 'warn', 'fail').index(status))
                if status == 'fail':
                    self.assertEqual(report['error']['code'], detail)
                else:
                    self.assertEqual([item['code'] for item in report['findings']], detail)

    def test_other_warnings(self):
        codes = [item['code'] for item in engine.analyze_array(topology='endfire-2', spacing_m=4)['findings']]
        self.assertEqual(codes, ['LOW_REJECTION'])
        codes = [item['code'] for item in engine.analyze_array(spacing_m=2.5)['findings']]
        self.assertIn('FORWARD_RESPONSE', codes)

    def test_headroom_advice_points_the_right_way(self):
        # 35 Hz is below c / (4 d) = 85.8 Hz for 1 m, and above c / (4 d) = 21.4 Hz for 4 m.
        for spacing, advice in ((1.0, 'use a wider spacing'), (4.0, 'use a narrower spacing')):
            findings = {item['code']: item['message'] for item in engine.analyze_array(spacing_m=spacing)['findings']}
            self.assertIn(advice, findings['LOW_FREQUENCY_LOSS'])

    def test_overrides_replace_preset_values(self):
        report = engine.analyze_array(preset='excessive-spacing-delay-fail', spacing_m=1.0)
        self.assertEqual(report['status'], 'pass')

    def test_tables(self):
        report = engine.compare_topologies(preset='excessive-spacing-delay-fail')
        self.assertEqual([row['status'] for row in report['results']], ['warn', 'warn', 'fail'])
        self.assertEqual(report['status'], 'fail')
        self.assertEqual(engine.compare_topologies(spacing_m=1.4, rear_trim_db=-3)['status'], 'pass')
        spacing = engine.recommend_spacing(frequency_hz=60)
        self.assertEqual([row['spacing_m'] for row in spacing['results']],
                         [round(C20 / 240, 3), round(C20 / 240, 3), round(C20 / 360, 3)])
        for table, name in ((engine.compare_topologies, 'layout'), (engine.compare_topologies, 'topology'),
                            (engine.recommend_spacing, 'spacing_m'), (engine.recommend_spacing, 'tweeter_hpf_hz')):
            with self.subTest(name), self.assertRaisesRegex(engine.ArrayError, name):
                table(**{name: 1.0})
        for preset in ('unsafe-positive-trim-fail',):
            for table in (engine.compare_topologies, engine.recommend_spacing):
                with self.assertRaisesRegex(engine.ArrayError, 'rear_trim_db'):
                    table(preset=preset)


class Bounds(unittest.TestCase):
    def accepted(self, **values):
        return engine.make_setup(**{'spacing_m': 1.4, **values})

    def refused(self, name, **values):
        with self.assertRaisesRegex(engine.ArrayError, name):
            self.accepted(**values)

    def test_every_numeric_limit_at_inside_and_outside(self):
        # What a field needs beside its own value to be usable.
        context = {'port_tuning_hz': {'enclosure': 'ported', 'crossover_hz': 160.0},
                   'subsonic_hz': {'crossover_hz': 160.0},
                   'tweeter_hpf_hz': {'layout': 'bi-amp-cardioid'},
                   'temperature_c': {'delay_temperature_c': 20.0}}
        ends = {'band_low_hz': {'band_high_hz': 160.0}, 'band_high_hz': {'band_low_hz': 20.0}}
        for name, (low, high, _) in engine.LIMITS.items():
            extra = {**context.get(name, {}), **ends.get(name, {})}
            step = 0.001
            good = [low, low + step, high - step, high]
            if name == 'band_low_hz':
                good = [low, low + step, high - step]      # it must stay below band_high_hz
            if name == 'band_high_hz':
                good = [low + step, high - step, high]
            if name == 'spacing_m':
                good = [low, low + step]                    # far below the maximum the 20 ms delay limit refuses
                self.refused('outside 0.0 to 20.0 ms', spacing_m=high)
            for value in good:
                with self.subTest(name=name, value=value):
                    self.assertEqual(getattr(self.accepted(**{**extra, name: value}), name), value)
            for value in (low - step, high + step, float('nan'), float('inf'), float('-inf'), True, '1'):
                with self.subTest(name=name, value=value):
                    self.refused(name, **{**extra, name: value})

    def test_eq_and_shelf_limits(self):
        for field, limits, base in (('eq', engine.EQ_LIMITS, {}), ('shelves', engine.SHELF_LIMITS, {'type': 'low'})):
            item = {**base, 'freq_hz': 50.0, 'q': 0.7, 'gain_db': -3.0}
            for name, (low, high, _) in limits.items():
                for value in (low, low + 0.0001, high - 0.0001, high):
                    with self.subTest(field=field, name=name, value=value):
                        self.accepted(**{field: [{**item, name: value}]})
                for value in (low - 0.0001, high + 0.0001, float('nan'), True):
                    with self.subTest(field=field, name=name, value=value):
                        self.refused(f'{field}.*{name}', **{field: [{**item, name: value}]})
            self.refused(field, **{field: [item] * (engine.MAX_FILTERS_EACH + 1)})
            self.refused(field, **{field: [{'gain_db': -1.0}]})
        self.assertEqual(engine.MAX_SHELF_Q, 0.7071)

    def test_hard_safety_bounds_as_literals(self):
        """Written out, so that a looser engine.LIMITS or constant fails here."""
        eq = {'freq_hz': 50.0, 'q': 0.7, 'gain_db': -3.0}
        shelf = {'type': 'low', **eq}
        biamp = {'layout': 'bi-amp-cardioid'}
        ported = {'enclosure': 'ported', 'port_tuning_hz': 30.0}
        low_port = {'enclosure': 'ported', 'port_tuning_hz': 20.0}
        for name, accepted, refused in (
                ('tweeter_hpf_hz', {**biamp, 'tweeter_hpf_hz': 800.0}, {**biamp, 'tweeter_hpf_hz': 799.999}),
                ('limiter_dbfs', {'limiter_dbfs': -12.0}, {'limiter_dbfs': -12.001}),
                ('limiter_dbfs', {'limiter_dbfs': -0.1}, {'limiter_dbfs': -0.099}),
                ('rear_trim_db', {'rear_trim_db': 0.0}, {'rear_trim_db': 0.001}),
                ('gain_db', {'eq': [{**eq, 'gain_db': 0.0}]}, {'eq': [{**eq, 'gain_db': 0.001}]}),
                ('gain_db', {'shelves': [{**shelf, 'gain_db': 0.0}]}, {'shelves': [{**shelf, 'gain_db': 0.001}]}),
                ('q', {'shelves': [{**shelf, 'q': 0.7071}]}, {'shelves': [{**shelf, 'q': 0.7072}]}),
                ('sweep_ceiling_dbfs', {'sweep_ceiling_dbfs': -12.0}, {'sweep_ceiling_dbfs': -11.999}),
                ('identify_ceiling_dbfs', {'identify_ceiling_dbfs': -20.0}, {'identify_ceiling_dbfs': -19.999}),
                ('subsonic_hz', {**ported, 'subsonic_hz': 21.0}, {**ported, 'subsonic_hz': 20.999}),
                ('subsonic_hz', {**low_port, 'subsonic_hz': 18.0}, {**low_port, 'subsonic_hz': 17.999}),
                ('play_cap_min', {'play_cap_min': 240.0}, {'play_cap_min': 240.001})):
            with self.subTest(name, accepted=accepted):
                self.accepted(**accepted)
                self.refused(name, **refused)
        for value in (0.0, 20.0):
            self.assertEqual(engine.check_delay_ms(value), value)
        for value in (-0.001, 20.001):
            with self.subTest(delay=value), self.assertRaises(engine.ArrayError):
                engine.check_delay_ms(value)

    def test_emitted_values_do_not_cross_a_bound_by_rounding(self):
        config = engine.build_dsp_config(spacing_m=1.4, enclosure='ported', port_tuning_hz=33.33333,
                                         subsonic_hz=23.333331)['config']
        self.assertEqual(config['filters']['sub_subsonic']['parameters']['freq'], 23.333331)
        for corner in (800.00004, 2000.00004):
            report = engine.build_dsp_config(spacing_m=1.4, layout='bi-amp-cardioid', tweeter_hpf_hz=corner)
            self.assertEqual(report['config']['filters']['tweeter_highpass']['parameters']['freq'], corner)
            self.assertEqual(read_yaml(report['yaml']), report['config'])

    def test_delay_limit(self):
        for value in (0.0, 0.000001, 19.999999, 20.0):
            self.assertEqual(engine.check_delay_ms(value), value)
        for value in (-0.000001, 20.000001, float('nan'), float('inf'), True):
            with self.subTest(value), self.assertRaises(engine.ArrayError):
                engine.check_delay_ms(value)
        for topology, steps in (('gradient-cardioid', 1), ('endfire-2', 1), ('endfire-3', 2)):
            at = 0.020 * C20 / steps
            for spacing in (at, at - 0.001):
                with self.subTest(topology=topology, spacing=spacing):
                    delays = [item.delay_ms for item in
                              engine.array_elements(self.accepted(topology=topology, spacing_m=spacing))]
                    self.assertLessEqual(max(delays), 20.0)
            self.refused('outside 0.0 to 20.0 ms', topology=topology, spacing_m=at + 0.001)

    def test_dimensions(self):
        for value in (0, 0.0, -1.0, float('nan'), float('inf'), True, None):
            with self.subTest(value):
                self.refused('spacing_m', spacing_m=value)

    def test_ported_subsonic_floor(self):
        for fb, floor in ((20.0, 18.0), (30.0, 21.0), (50.0, 35.0)):
            ported = {'enclosure': 'ported', 'port_tuning_hz': fb}
            self.assertEqual(self.accepted(**ported).subsonic_hz, floor)
            for value in (floor, floor + 0.001):
                self.accepted(**ported, subsonic_hz=value)
            self.refused('subsonic_hz', **ported, subsonic_hz=floor - 0.001)
        self.refused('port_tuning_hz', enclosure='ported')
        self.refused('port_tuning_hz', port_tuning_hz=30.0)
        self.refused('subsonic_hz', subsonic_hz=80.0)

    def test_combinations(self):
        self.refused('tweeter_hpf_hz', layout='bi-amp-cardioid')
        self.refused('tweeter_hpf_hz', tweeter_hpf_hz=2000.0)
        self.refused('rear_trim_db', topology='endfire-2', rear_trim_db=-1.0)
        self.refused('layout', layout='2.3')
        self.refused('layout', topology='endfire-3', layout='2.2')
        self.refused('layout', topology='endfire-2', layout='bi-amp-cardioid', tweeter_hpf_hz=2000.0)
        self.refused('band_low_hz', band_low_hz=90.0)
        self.refused('not a known', nonsense=1)
        self.refused('preset', preset='nope')

    def test_cli_refusals_emit_no_config(self):
        for arguments in (('--spacing', 'nan'), ('--spacing', '1.4', '--limiter', '0'),
                          ('--spacing', '1.4', '--rear-trim', '0.1'), ('--spacing', '1.4', '--play-cap', '241'),
                          ('--spacing', '1.4', '--sweep-ceiling', '-11.9'),
                          ('--spacing', '1.4', '--identify-ceiling', '-19.9'),
                          ('--spacing', '1.4', '--shelf', 'low:40:0.708:-3'), ('--spacing', '1.4', '--eq', '40:2:1'),
                          ('--preset', 'excessive-spacing-delay-fail'), ()):
            with self.subTest(arguments):
                code, out, err = run('dsp-config', *arguments)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.startswith('error: '), err)
                code, out, _ = run('dsp-config', *arguments, '--json')
                self.assertNotIn('config', json.loads(out))

    def test_cli_rejects_wrong_arguments(self):
        for arguments in (('analyze', '--eq', 'x'), ('analyze', '--shelf', 'low:1'), ('nothing',),
                          ('compare', '--layout', '2.2'), ('spacing', '--spacing', '1')):
            with self.subTest(arguments):
                code, out, err = run(*arguments)
                self.assertEqual((code, out), (2, ''))
                self.assertEqual(len(err.splitlines()), 1)


class DspConfig(unittest.TestCase):
    VARIANTS = (
        {}, {'enclosure': 'ported', 'port_tuning_hz': 30.0},
        {'eq': [{'freq_hz': 45.0, 'q': 4.0, 'gain_db': -6.0}],
         'shelves': [{'type': 'low', 'freq_hz': 40.0, 'q': 0.7071, 'gain_db': -4.0}], 'limiter_dbfs': -12.0},
    )

    def configurations(self):
        for layout in LAYOUTS:
            for variant in self.VARIANTS:
                values = {'spacing_m': 1.4, **layout, **variant}
                with self.subTest(**layout, variant=sorted(variant)):
                    yield values, engine.build_dsp_config(**values)

    def test_linter_passes_without_warnings_and_yaml_is_the_config(self):
        for values, report in self.configurations():
            config = report['config']
            self.assertEqual(read_yaml(report['yaml']), config)
            for options in (engine.lint_options(engine.make_setup(**values)), {}):
                lint = lint_dsp_config(config, **options)
                self.assertEqual((lint['verdict'], lint['warnings']), ('pass', []), lint['checks'])

    def test_every_gain_path_is_cut_only_and_limited(self):
        for _, report in self.configurations():
            config = report['config']
            self.assertNotIn('processors', config)
            for spec in config['filters'].values():
                self.assertIn(spec['type'], ('BiquadCombo', 'Biquad', 'Gain', 'Delay', 'Limiter'))
                self.assertLessEqual(spec['parameters'].get('gain', 0), 0)
            for row in config['mixers']['array_mixer']['mapping']:
                self.assertLessEqual(sum(10 ** (source['gain'] / 20) for source in row['sources']), 1.0)
            steps = config['pipeline'][1:]
            self.assertEqual([step['channels'][0] for step in steps],
                             list(range(config['devices']['playback']['channels'])))
            for step in steps:
                self.assertEqual(step['names'][-1], 'output_limiter')
            for channel in analyze_chain_response(config)['channels']:
                self.assertLessEqual(channel['peak_gain_db'], 0.0)

    def test_filters(self):
        report = engine.build_dsp_config(spacing_m=1.4, rear_trim_db=-2.5)
        config = report['config']
        self.assertEqual(config['mixers']['array_mixer']['labels'], ['left', 'right', 'sub_front', 'sub_rear'])
        self.assertEqual(config['filters']['sub_rear_gain']['parameters'],
                         {'gain': -2.5, 'inverted': True, 'scale': 'dB'})
        self.assertNotIn('sub_front_gain', config['filters'])
        self.assertEqual(config['filters']['sub_rear_delay']['parameters'],
                         {'delay': round(1.4 / C20 * 1000, 6), 'unit': 'ms', 'subsample': True})
        self.assertIn('sub_subsonic', config['pipeline'][3]['names'])
        biamp = engine.build_dsp_config(spacing_m=1.4, **LAYOUTS[3])['config']
        for step in (biamp['pipeline'][2], biamp['pipeline'][4]):
            self.assertEqual(step['names'], ['tweeter_highpass', 'output_limiter'])
        self.assertEqual(biamp['filters']['tweeter_highpass']['parameters']['freq'], 2200.0)

    def test_warn_config_says_so_and_a_linter_refusal_gives_no_config(self):
        code, out, _ = run('dsp-config', '--preset', 'compact-gradient-1m-warn')
        self.assertEqual(code, 1)
        self.assertIn('# WARNING LOW_FREQUENCY_LOSS', out)
        with mock.patch.object(engine, 'lint_dsp_config', return_value={'verdict': 'warn', 'checks': []}):
            code, out, err = run('dsp-config', '--spacing', '1.4')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('linter', err)

    @unittest.skipUnless(camilladsp(), 'camilladsp is not installed: its check is not run')
    def test_camilladsp_check(self):
        for _, report in self.configurations():
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder, 'config.yml')
                path.write_text(report['yaml'] + '\n', encoding='utf-8')
                result = subprocess.run([camilladsp(), '--check', str(path)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class CommandLine(unittest.TestCase):
    def test_every_command_in_text_and_json(self):
        for command in ('analyze', 'polar', 'compare', 'dsp-config', 'spacing', 'presets', 'thresholds'):
            arguments = [command] + ([] if command in ('spacing', 'presets', 'thresholds') else ['--spacing', '1.4'])
            with self.subTest(command):
                code, out, err = run(*arguments)
                self.assertEqual((code, err), (0, ''))
                self.assertTrue(out)
                code, out, _ = run(*arguments, '--json')
                self.assertEqual(code, 0)
                json.loads(out, parse_constant=lambda text: self.fail(f'{text} in JSON'))

    def test_broken_pipe(self):
        for arguments, expected in ((['polar', '--spacing', '1.4'], 0),
                                    (['dsp-config', '--preset', 'compact-gradient-1m-warn'], 1)):
            with self.subTest(arguments):
                read, write = os.pipe()
                os.close(read)                              # the reader has gone before the first byte
                try:
                    result = subprocess.run([sys.executable, '-B', '-m', MODULE, *arguments], cwd=ROOT,
                                            stdout=write, stderr=subprocess.PIPE, text=True, timeout=60)
                finally:
                    os.close(write)
                self.assertEqual((result.returncode, result.stderr), (expected, ''))


if __name__ == '__main__':
    unittest.main()
