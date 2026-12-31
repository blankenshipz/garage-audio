#!/usr/bin/env python3
"""Synthetic tests of the active speaker alignment engine: physics, safety bounds, input guards, YAML, CLI and docs.

Standard library only. No audio host, sound or network. If the variable CAMILLADSP_BIN names a camilladsp program, or one
is on the PATH, the generated configurations are also checked by it; ``--check`` opens no device.
"""
import cmath
import itertools
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import active_speaker_biamp_alignment_engine as engine  # noqa: E402
from garage_audio.crossover_advisor import filter_response  # noqa: E402
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.active_speaker_biamp_alignment_engine'
DOC = ROOT / 'docs' / 'active-speaker-biamp-alignment-engine.md'
CAMILLADSP = os.environ.get('CAMILLADSP_BIN') or shutil.which('camilladsp')
VERDICTS = {
    'pa-12in-horn-biamp-lr4': 'pass', 'bookshelf-6p5in-dome-biamp': 'pass', 'garage-2way-plus-ported-sub': 'pass',
    'triamp-3way-shop-monitor': 'pass', 'wide-spacing-vertical-lobing-warn': 'warn', 'lr2-polarity-invert-check': 'pass',
    'unsafe-tweeter-hpf-600hz-fail': 'fail', 'unsafe-positive-pad-fail': 'fail'}
USABLE = [name for name, verdict in VERDICTS.items() if verdict != 'fail']
BASE = {'crossover_hz': 2000.0, 'spacing_mm': 0.0, 'woofer_sensitivity_db': 90.0, 'tweeter_sensitivity_db': 90.0}
SUB = engine.preset_values('garage-2way-plus-ported-sub')
THREE = engine.preset_values('triamp-3way-shop-monitor')
STATUS = {'pass': 0, 'warn': 1, 'fail': 2}


def with_(**changes):
    return {**BASE, **changes}


def drivers(values):
    return {row['driver']: row for row in engine.analyze(values)['drivers']}


def junction(values, index=-1):
    return engine.analyze(values)['junctions'][index]


def parse_yaml(text):
    """A strict reader of the block style that the engine emits; anything else raises."""
    lines = [line for line in text.splitlines() if not line.startswith('#')]

    def scalar(token):
        if token.startswith('[') and token.endswith(']'):
            return [scalar(item) for item in token[1:-1].split(', ')]
        if token in ('true', 'false'):
            return token == 'true'
        if re.fullmatch(r'-?\d+', token):
            return int(token)
        if re.fullmatch(r'-?\d+\.\d+', token):
            return float(token)
        if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', token) and token.lower() not in (
                'true', 'false', 'null', 'yes', 'no', 'on', 'off'):
            return token
        raise ValueError(f'not a plain scalar: {token!r}')

    def block(position, indent):
        is_list = lines[position][indent:].startswith('- ')
        result = [] if is_list else {}
        while position < len(lines):
            line = lines[position]
            depth = len(line) - len(line.lstrip(' '))
            if depth < indent:
                break
            if depth != indent:
                raise ValueError(f'indentation: {line!r}')
            body = line[indent:]
            if is_list:
                if not body.startswith('- '):
                    break
                lines[position] = ' ' * (indent + 2) + body[2:]
                item, position = block(position, indent + 2)
                result.append(item)
                continue
            match = re.fullmatch(r'([A-Za-z0-9_]+):(?: (.+))?', body)
            if not match or (key := scalar(match[1])) in result:
                raise ValueError(f'bad or duplicate key: {line!r}')
            if match[2] is None:
                result[key], position = block(position + 1, indent + 2)
            else:
                result[key], position = scalar(match[2]), position + 1
        return result, position

    value, end = block(0, 0)
    if end != len(lines):
        raise ValueError('trailing lines')
    return value


class TimeOfFlight(unittest.TestCase):
    def test_speed_of_sound(self):
        self.assertAlmostEqual(engine.speed_of_sound(0), 331.3, places=9)
        self.assertAlmostEqual(engine.speed_of_sound(20), 343.21, delta=0.01)
        self.assertAlmostEqual(engine.speed_of_sound(-10), 331.3 * math.sqrt(1 - 10 / 273.15), places=9)

    def test_delay_is_distance_over_speed(self):
        for offset in (1.0, 34.3, 100.0, 343.0):
            found = drivers(with_(tweeter_offset_mm=offset, speed_of_sound_mps=343.0))
            with self.subTest(offset=offset):
                self.assertAlmostEqual(found['woofer']['delay_ms'], offset / 343, places=9)
                self.assertEqual(found['tweeter']['delay_ms'], 0.0)

    def test_the_closer_driver_is_delayed(self):
        self.assertGreater(drivers(with_(woofer_offset_mm=50.0))['tweeter']['delay_ms'], 0)
        self.assertEqual(drivers(with_(woofer_offset_mm=50.0))['woofer']['delay_ms'], 0)

    def test_no_offset_no_delay(self):
        for name, row in drivers(BASE).items():
            with self.subTest(driver=name):
                self.assertEqual(row['delay_ms'], 0.0)
        same = drivers(with_(spacing_mm=400.0, ear_height_m=0.8))          # the ear is midway between both
        self.assertAlmostEqual(same['woofer']['delay_ms'], 0.0, places=9)
        self.assertAlmostEqual(same['tweeter']['delay_ms'], 0.0, places=9)

    def test_height_makes_a_path(self):
        found = drivers(with_(spacing_mm=300.0, listening_distance_m=2.0))
        self.assertAlmostEqual(found['woofer']['path_m'], math.sqrt(4.09), places=12)
        self.assertAlmostEqual(found['tweeter']['delay_ms'],
                               (math.sqrt(4.09) - 2) / engine.speed_of_sound(20) * 1000, places=9)

    def test_colder_air_needs_more_delay(self):
        cold, warm = (drivers(with_(tweeter_offset_mm=100.0, temperature_c=t))['woofer']['delay_ms'] for t in (-10, 35))
        self.assertGreater(cold, warm)

    def test_arrivals_agree_and_no_delay_is_negative(self):
        for a, b, c in itertools.product((-300.0, 0.0, 55.5), repeat=3):
            values = {**THREE, 'woofer_offset_mm': a, 'mid_offset_mm': b, 'tweeter_offset_mm': c}
            rows = drivers(values).values()
            with self.subTest(offsets=(a, b, c)):
                self.assertEqual(min(row['delay_ms'] for row in rows), 0.0)
                self.assertLess(max(row['arrival_ms'] for row in rows) - min(row['arrival_ms'] for row in rows), 1e-9)

    def test_calculated_delay_has_the_same_limit(self):
        self.assertAlmostEqual(drivers(with_(tweeter_offset_mm=6859.9, speed_of_sound_mps=343.0))['woofer']['delay_ms'],
                               20.0, delta=0.001)
        with self.assertRaises(engine.AlignmentError) as caught:
            engine.analyze(with_(tweeter_offset_mm=6860.1, speed_of_sound_mps=343.0))
        self.assertEqual(caught.exception.code, 'delay_out_of_range')


class Pads(unittest.TestCase):
    def test_never_positive_and_levels_match(self):
        for levels in itertools.product((80.0, 87.5, 97.0, 110.0), repeat=3):
            names = ('woofer', 'mid', 'tweeter')
            rows = drivers({**THREE, **{f'{n}_sensitivity_db': v for n, v in zip(names, levels)}})
            with self.subTest(levels=levels):
                self.assertEqual(max(row['pad_db'] for row in rows.values()), 0.0)
                for name, level in zip(names, levels):
                    self.assertAlmostEqual(rows[name]['pad_db'] + level, min(levels), places=9)
                    self.assertAlmostEqual(rows[name]['level_db'], 0.0, places=9)

    def test_sensitivity_at_one_watt(self):
        rows = drivers(with_(sensitivity_basis='1w', woofer_impedance_ohm=4.0))
        self.assertAlmostEqual(rows['woofer']['pad_db'], -10 * math.log10(2), places=9)     # 2.83 V is 2 W in 4 ohm
        self.assertEqual(rows['tweeter']['pad_db'], 0.0)
        self.assertEqual(drivers(with_(woofer_impedance_ohm=4.0))['woofer']['pad_db'], 0.0)


class Summation(unittest.TestCase):
    def test_topologies(self):
        """The levels at the crossover: -6 dB each for Linkwitz-Riley, -3 dB for Butterworth."""
        for topology, normal, inverted in (('LR2', -60, 0), ('LR4', 0, -60), ('LR8', 0, -60), ('BW2', -60, 3.0103),
                                           ('BW4', 3.0103, -60)):
            item = junction(with_(topology=topology))
            with self.subTest(topology=topology):
                self.assertAlmostEqual(item['in_phase_sum_db'], normal, places=3)
                self.assertAlmostEqual(item['inverted_sum_db'], inverted, places=3)
                self.assertEqual(item['polarity'], 'inverted' if topology in ('LR2', 'BW2') else 'normal')
                self.assertEqual(item['recommended_polarity'], item['polarity'])
                self.assertEqual(item['reverse_null_depth_db'], 60.0)
                self.assertAlmostEqual(item['phase_loss_db'], 0.0, places=6)

    def test_linkwitz_riley_is_flat_everywhere(self):
        for topology in ('LR2', 'LR4', 'LR8'):
            self.assertLess(junction(with_(topology=topology))['ripple_db'], 1e-9)
        for index in (0, 1):
            for values in (THREE, SUB):
                for topology in ('LR2', 'LR4', 'LR8'):
                    with self.subTest(topology=topology, index=index):
                        self.assertLess(junction({**values, 'topology': topology}, index)['ripple_db'], 1e-6)

    def test_lr2_needs_inversion(self):
        report = engine.analyze(with_(topology='LR2', polarity='normal'))
        self.assertEqual(report['verdict'], 'fail')
        self.assertEqual(report['junctions'][0]['sum_db'], -60.0)
        self.assertIn('Set the tweeter to inverted polarity relative to the woofer.', report['recommendations'])
        self.assertEqual(engine.analyze(with_(topology='LR2'))['verdict'], 'pass')
        self.assertEqual(engine.analyze(with_(topology='LR4', polarity='inverted'))['verdict'], 'fail')

    def test_null_depth_of_a_phase_error(self):
        for degrees in (5.0, 11.0, 30.0, 90.0, 150.0):
            delay = degrees / 360 / 2000 * 1000
            item = junction(with_(tweeter_delay_ms=delay))
            half = math.radians(degrees / 2)
            with self.subTest(degrees=degrees):
                self.assertAlmostEqual(item['residual_phase_deg'], -degrees, places=6)
                self.assertAlmostEqual(item['phase_deg'], -degrees, places=6)
                self.assertAlmostEqual(item['reverse_null_depth_db'], -20 * math.log10(math.tan(half)), places=6)
                self.assertAlmostEqual(item['phase_loss_db'], -20 * math.log10(math.cos(half)), places=6)

    def test_level_difference_limits_the_null(self):
        item = junction(with_(tweeter_pad_db=-6.0))
        ratio = 10 ** (-6 / 20)
        self.assertAlmostEqual(item['reverse_null_depth_db'], 20 * math.log10((1 + ratio) / (1 - ratio)), places=6)
        self.assertAlmostEqual(item['phase_loss_db'], 0.0, places=6)

    def test_a_whole_period_is_not_aligned(self):
        report = engine.analyze(with_(tweeter_delay_ms=0.5))
        self.assertAlmostEqual(report['junctions'][0]['phase_loss_db'], 0.0, places=6)
        self.assertEqual(report['verdict'], 'fail')

    def test_verdict_limits(self):
        for degrees, verdict in ((10.0, 'pass'), (11.0, 'pass'), (13.0, 'warn'), (119.0, 'warn'), (121.0, 'fail')):
            with self.subTest(degrees=degrees):
                self.assertEqual(engine.analyze(with_(tweeter_delay_ms=degrees / 720))['verdict'], verdict)

    def test_three_ways_polarity(self):
        """In a three-way LR2 the mid is inverted, and the tweeter, inverted twice, is not."""
        for values, flipped in ((THREE, 'mid'), (SUB, 'woofer')):
            rows = drivers({**values, 'topology': 'LR2'})
            self.assertEqual([name for name, row in rows.items() if row['polarity'] == 'inverted'], [flipped])

    def test_phase_match_is_the_phase_of_a_crossover(self):
        """The all-pass equals low-pass plus high-pass: exactly for Linkwitz-Riley, nearly for Butterworth."""
        exact = dict.fromkeys((0.02, 0.1, 0.25, 0.5, 1.0, 3.0), 1e-6)
        near = {0.02: 0.1, 0.1: 1.0, 0.25: 3.0, 0.5: 12.0}      # what matters is well below the upper crossover
        for topology in engine.TOPOLOGIES:
            sign = -1 if topology in engine.INVERTING else 1
            for ratio, tolerance in (near if topology.startswith('BW') else exact).items():
                total = (filter_response(topology, 'lowpass', 1000, 1000 * ratio)
                         + sign * filter_response(topology, 'highpass', 1000, 1000 * ratio))
                match = 1
                for kind, factor, q in engine._PHASE_MATCH[topology]:
                    match *= engine._stage_response(topology, (kind, 1000 * factor, q), 1000 * ratio)
                with self.subTest(topology=topology, ratio=ratio):
                    self.assertAlmostEqual(abs(match), 1.0, places=9)
                    self.assertAlmostEqual(math.degrees(cmath.phase(total / match)), 0, delta=tolerance)


class Lobing(unittest.TestCase):
    # The ear is level with the middle of both drivers, so the design axis is horizontal.
    VALUES = with_(spacing_mm=400.0, ear_height_m=0.8, speed_of_sound_mps=340.0)

    def test_nulls_from_spacing_and_wavelength(self):
        lobe = junction(self.VALUES)['lobing']
        expected = math.degrees(math.asin(0.17 / 2 / 0.4))
        self.assertAlmostEqual(lobe['lobe_tilt_deg'], 0.0, places=6)
        self.assertAlmostEqual(lobe['null_above_deg'], expected, places=6)
        self.assertAlmostEqual(lobe['null_below_deg'], -expected, places=6)
        self.assertAlmostEqual(lobe['first_null_deg'], expected, places=6)
        self.assertAlmostEqual(lobe['spacing_wavelengths'], 0.4 / 0.17, places=9)

    def test_tilt_goes_to_the_late_driver(self):
        for driver, sign in (('tweeter', 1), ('woofer', -1)):
            lobe = junction({**self.VALUES, f'{driver}_delay_ms': 0.05})['lobing']
            with self.subTest(late=driver):
                self.assertAlmostEqual(lobe['lobe_tilt_deg'], sign * math.degrees(math.asin(340 * 0.05e-3 / 0.4)), places=6)

    def test_wrong_polarity_points_a_null_at_the_ear(self):
        lobe = junction({**self.VALUES, 'polarity': 'inverted'})['lobing']
        self.assertAlmostEqual(lobe['first_null_deg'], 0.0, places=6)
        self.assertAlmostEqual(abs(lobe['lobe_tilt_deg']), math.degrees(math.asin(0.17 / 2 / 0.4)), places=6)

    def test_closer_drivers_have_wider_lobes(self):
        near = [junction({**self.VALUES, 'spacing_mm': spacing})['lobing']['first_null_deg']
                for spacing in (800.0, 400.0, 200.0, 100.0)]
        self.assertEqual(sorted(map(abs, near)), list(map(abs, near)))

    def test_no_null_and_no_spacing(self):
        lobe = junction({**self.VALUES, 'spacing_mm': 80.0, 'ear_height_m': 0.96})['lobing']
        self.assertIsNone(lobe['first_null_deg'])
        self.assertAlmostEqual(lobe['lobe_tilt_deg'], 0.0, places=6)
        self.assertIsNone(junction(BASE)['lobing']['lobe_tilt_deg'])

    def test_nulls_are_where_the_paths_differ_by_half_a_wavelength(self):
        """With a recessed horn, checked against distances to a far point instead of the closed form."""
        values = {**self.VALUES, 'tweeter_offset_mm': 150.0, 'listening_distance_m': 50.0}
        report = engine.analyze(values)
        lobe, rows = report['junctions'][0]['lobing'], {row['driver']: row for row in report['drivers']}
        for name in ('null_above_deg', 'null_below_deg'):
            angle = math.radians(lobe[name])
            far = (5000 * math.cos(angle), 0.8 + 5000 * math.sin(angle))
            arrival = [math.hypot(far[0] + row['offset_mm'] / 1000, far[1] - row['height_m']) / 340 + row['delay_ms'] / 1000
                       for row in rows.values()]
            with self.subTest(null=name):
                self.assertAlmostEqual(abs(arrival[0] - arrival[1]) * 2000, 0.5, delta=0.005)

    def test_scope_judges_its_own_part(self):
        values = engine.preset_values('wide-spacing-vertical-lobing-warn')
        self.assertEqual({scope: engine.analyze(values, scope)['verdict'] for scope in (None, 'delay', 'null-check', 'lobing')},
                         {None: 'warn', 'delay': 'pass', 'null-check': 'pass', 'lobing': 'warn'})


class Safety(unittest.TestCase):
    def refused(self, values, code=None):
        for call in (engine.analyze, engine.dsp_config):
            with self.assertRaises(engine.AlignmentError) as caught:
                call(values)
            self.assertNotIn('\n', caught.exception.message)
            if code:
                self.assertEqual(caught.exception.code, code)

    def test_tweeter_highpass_boundary(self):
        engine.dsp_config(with_(crossover_hz=800.0))
        for value in (math.nextafter(800, 0), 799.99, 600.0, 0.0, -800.0):
            with self.subTest(value=value):
                self.refused(with_(crossover_hz=value), 'out_of_range')

    def test_bounds(self):
        for field, good, bad in (
                ('limiter_dbfs', (-12.0, -0.1), (-12.01, -0.09, 0.0, 3.0)), ('sweep_dbfs', (-12.0,), (-11.99, 0.0)),
                ('identify_dbfs', (-20.0,), (-19.99, 0.0)), ('play_cap_min', (240.0,), (240.01, 0.0, -1.0)),
                ('eq_gain_db', (0.0, -3.0), (0.01, 3.0)), ('shelf_gain_db', (0.0, -3.0), (0.01, 3.0)),
                ('shelf_q', (0.7071,), (math.sqrt(0.5), 1.0)), ('woofer_pad_db', (0.0,), (0.001, 3.0)),
                ('tweeter_pad_db', (0.0,), (0.001, 3.0)), ('woofer_delay_ms', (0.0,), (-0.001, 20.001)),
                ('tweeter_delay_ms', (0.0,), (-0.001, 20.001)), ('subsonic_hpf_hz', (18.0,), (17.99,))):
            for value in good:
                with self.subTest(field=field, good=value):
                    engine.dsp_config(with_(**{field: value}))
            for value in bad:
                with self.subTest(field=field, bad=value):
                    self.refused(with_(**{field: value}), 'out_of_range')
        self.assertEqual(engine.validate(with_(tweeter_delay_ms=20.0))['tweeter_delay_ms'], 20.0)

    def test_subsonic_highpass_of_a_port(self):
        for tuning, floor in ((10.0, 18.0), (25.0, 18.0), (28.0, 19.6), (31.4159265, 21.99114855), (40.0, 28.0)):
            values = {**SUB, 'port_tuning_hz': tuning}
            with self.subTest(tuning=tuning):
                self.assertAlmostEqual(engine.subsonic_floor_hz(tuning), floor, places=9)
                corner = engine.dsp_config(values)['config']['filters']['subsonic_highpass']['parameters']['freq']
                self.assertGreaterEqual(corner, floor - 1e-9)
                self.assertLess(corner, floor + 0.0011)
                engine.dsp_config({**values, 'subsonic_hpf_hz': floor + 1e-6})
                self.refused({**values, 'subsonic_hpf_hz': floor - 0.01}, 'out_of_range')

    def test_every_number_refuses_nonsense(self):
        for name in engine.LIMITS:
            values = dict(THREE if name.startswith(('mid_', 'lower_')) else SUB)
            if name == 'speed_of_sound_mps':
                del values['temperature_c']
            for bad in (math.nan, math.inf, -math.inf, 1e300, -1e300, 10 ** 400, True, '1', None, [], {}):
                with self.subTest(field=name, bad=str(bad)[:10]):
                    self.refused({**values, name: bad})

    def test_other_refusals(self):
        for changes in ({'nope': 1}, {1: 1}, {'topology': 'LR3'}, {'topology': []}, {'layout': 'x'}, {'polarity': 1},
                        {'sample_rate_hz': 1000}, {'sample_rate_hz': True}, {'mid_offset_mm': 0.0}, {'sub_pad_db': 0.0},
                        {'lower_crossover_hz': 80.0}, {'temperature_c': 20.0, 'speed_of_sound_mps': 343.0},
                        {'spacing_mm': 1200.0}, {'woofer_offset_mm': -3000.0}):
            with self.subTest(changes=changes):
                self.refused({**BASE, **changes})
        self.refused({**THREE, 'lower_crossover_hz': 1501.0})
        self.refused({**SUB, 'subsonic_hpf_hz': 41.0})
        for name in BASE:
            with self.subTest(missing=name):
                self.refused({key: value for key, value in BASE.items() if key != name}, 'missing_field')
        for values in (None, [], 'x', 1):
            self.refused(values, 'invalid_input')

    def test_changed_configuration_is_refused(self):
        def change(name, key, value):
            result = engine.dsp_config(SUB)
            result['config']['filters'][name]['parameters'][key] = value
            return result
        for name, key, value in (('sub_level', 'gain', 0.1), ('sub_delay', 'delay', -0.1), ('sub_delay', 'delay', 20.1),
                                 ('limiter', 'clip_limit', 0.0), ('tweeter_highpass_2', 'freq', 600.0),
                                 ('subsonic_highpass', 'freq', 19.0), ('subsonic_highpass', 'q', 1.0)):
            result = change(name, key, value)
            with self.subTest(name=name, value=value), self.assertRaises(engine.AlignmentError):
                engine.check_config(result['config'], result['outputs'], 28.0)


class Config(unittest.TestCase):
    def check(self, values):
        report = engine.dsp_config(values)
        text = engine.format_config(report)
        parsed = parse_yaml(text)
        self.assertEqual(parsed, report['config'])
        options = {'speaker_mode': 'biamp', 'tweeter_channels': report['outputs']['tweeter']}
        if 'port_tuning_hz' in values:
            options |= {'port_tuning_hz': values['port_tuning_hz'],
                        'ported_sub_channels': report['outputs'].get('sub', report['outputs']['woofer'])}
        lint = lint_dsp_config(parsed, **options)
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
        for step in parsed['pipeline'][1:]:
            self.assertEqual(step['names'][-1], 'limiter')
        for entry in parsed['filters'].values():
            self.assertLessEqual(entry['parameters'].get('gain', 0.0), 0.0)
        self.assertNotRegex(text, r'(?i)/home/|\b\d+\.\d+\.\d+\.\d+\b|device:|alsa|hw:')
        return report, text

    def test_every_preset_and_topology(self):
        for name, topology in itertools.product(USABLE, engine.TOPOLOGIES):
            with self.subTest(preset=name, topology=topology):
                self.check({**engine.preset_values(name), 'topology': topology, 'eq_gain_db': -3.0,
                            'shelf_gain_db': -4.0})

    def test_at_the_bounds(self):
        for limiter, crossover, rate in itertools.product((-12.0, -0.1), (800.0, 10000.0), engine.SAMPLE_RATES):
            with self.subTest(limiter=limiter, crossover=crossover, rate=rate):
                self.check(with_(limiter_dbfs=limiter, crossover_hz=crossover, sample_rate_hz=rate))

    def test_layouts(self):
        for name, outputs in (('bookshelf-6p5in-dome-biamp', {'woofer': [0, 1], 'tweeter': [2, 3]}),
                              ('garage-2way-plus-ported-sub', {'woofer': [0, 1], 'tweeter': [2, 3], 'sub': [4]}),
                              ('triamp-3way-shop-monitor', {'woofer': [0, 1], 'mid': [2, 3], 'tweeter': [4, 5]})):
            report, _ = self.check(engine.preset_values(name))
            with self.subTest(preset=name):
                self.assertEqual(report['outputs'], outputs)
                self.assertEqual(report['config']['devices']['playback']['channels'], sum(map(len, outputs.values())))

    def test_polarity_is_a_gain(self):
        report, _ = self.check(engine.preset_values('lr2-polarity-invert-check'))
        filters = report['config']['filters']
        self.assertIs(filters['tweeter_level']['parameters']['inverted'], True)
        self.assertIs(filters['woofer_level']['parameters']['inverted'], False)

    def test_the_filters_do_what_the_model_says(self):
        """The response of the configuration, with the paths and sensitivities put back, is flat at the ear."""
        freqs = [30 * 1.25 ** step for step in range(26)]                  # to 7.9 kHz
        for name, topology in itertools.product(USABLE, ('LR2', 'LR4', 'LR8')):
            values = {**engine.preset_values(name), 'topology': topology}
            report, result = engine.analyze(values), engine.dsp_config(values)
            response = analyze_chain_response(result['config'], frequencies_hz=freqs)['channels']
            subsonic = report['inputs']['subsonic_hpf_hz']
            quietest = min(row['sensitivity_db'] for row in report['drivers'])
            for index, freq in enumerate(freqs):
                total = 0
                for row in report['drivers']:
                    channel = response[result['outputs'][row['driver']][0]]
                    level = channel['magnitude_db'][index] + row['sensitivity_db'] - quietest
                    phase = channel['phase_deg'][index]
                    if phase is not None:
                        total += 10 ** (level / 20) * cmath.exp(
                            1j * (math.radians(phase) - 2 * math.pi * freq * row['flight_ms'] / 1000))
                expected = 0.0 if subsonic is None else -10 * math.log10(1 + (subsonic / freq) ** 4)
                with self.subTest(preset=name, topology=topology, freq=round(freq)):
                    self.assertAlmostEqual(20 * math.log10(abs(total)), expected, delta=0.1)

    def test_failed_alignment_has_no_configuration(self):
        with self.assertRaises(engine.AlignmentError) as caught:
            engine.dsp_config(with_(polarity='inverted'))
        self.assertEqual(caught.exception.code, 'failed_alignment')

    def test_a_warning_is_in_the_text(self):
        _, text = self.check(engine.preset_values('wide-spacing-vertical-lobing-warn'))
        self.assertIn('# WARNING lobing woofer-tweeter', text)

    @unittest.skipUnless(CAMILLADSP, 'no camilladsp program; CAMILLADSP_BIN can name one')
    def test_camilladsp_accepts_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config.yml'
            for name, topology in itertools.product(USABLE, engine.TOPOLOGIES):
                path.write_text(self.check({**engine.preset_values(name), 'topology': topology,
                                            'shelf_gain_db': -2.0})[1])
                done = subprocess.run([CAMILLADSP, '--check', str(path)], capture_output=True, timeout=60)
                with self.subTest(preset=name, topology=topology):
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                    self.assertIn(b'Config is valid', done.stdout + done.stderr)
            path.write_text('filters: 1\n')         # so that a program that accepts everything is noticed
            self.assertNotEqual(subprocess.run([CAMILLADSP, '--check', str(path)], capture_output=True,
                                               timeout=60).returncode, 0)


class Presets(unittest.TestCase):
    def test_verdicts(self):
        self.assertEqual(list(engine.PRESETS), list(VERDICTS))
        for name, verdict in VERDICTS.items():
            with self.subTest(preset=name):
                if name.startswith('unsafe'):
                    with self.assertRaises(engine.AlignmentError):
                        engine.analyze(engine.preset_values(name))
                else:
                    self.assertEqual(engine.analyze(engine.preset_values(name))['verdict'], verdict)

    def test_unsafe_presets_have_only_the_one_fault(self):
        for name, repair in (('unsafe-tweeter-hpf-600hz-fail', {'crossover_hz': 2500.0}),
                             ('unsafe-positive-pad-fail', {'woofer_pad_db': 0.0})):
            with self.subTest(preset=name):
                self.assertEqual(engine.analyze({**engine.preset_values(name), **repair})['verdict'], 'pass')

    def test_copies_and_unknown(self):
        engine.preset_values(USABLE[0])['crossover_hz'] = 1.0
        self.assertEqual(engine.preset_values(USABLE[0])['crossover_hz'], 1200.0)
        for name in ('nope', None, []):
            with self.subTest(name=name), self.assertRaises(engine.AlignmentError):
                engine.preset_values(name)

    def test_deterministic(self):
        for name in USABLE:
            self.assertEqual(engine.analyze(engine.preset_values(name)), engine.analyze(engine.preset_values(name)))
        self.assertEqual(run_cli('dsp-config', '--preset', USABLE[3]).stdout,
                         run_cli('dsp-config', '--preset', USABLE[3]).stdout)


ENVIRONMENT = {'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1'}


def run_cli(*args, stdin=b''):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, env=ENVIRONMENT, input=stdin,
                          capture_output=True, timeout=60)


class Cli(unittest.TestCase):
    def test_exit_status_of_every_preset_and_command(self):
        for command in ('analyze', 'delay', 'null-check', 'lobing', 'dsp-config'):
            for name, verdict in VERDICTS.items():
                if verdict == 'warn' and command in ('delay', 'null-check'):
                    verdict = 'pass'                # only its lobing is wrong
                with self.subTest(command=command, preset=name):
                    done = run_cli(command, '--preset', name, '--json')
                    self.assertEqual(done.returncode, STATUS[verdict], done.stderr)
                    report = json.loads(done.stdout)
                    self.assertEqual((report['verdict'], report['refused']), (verdict, verdict == 'fail'))
                    self.assertEqual(done.stderr.count(b'\n'), verdict == 'fail')

    def test_other_commands(self):
        one, warn = ('--preset', USABLE[0]), ('--preset', 'wide-spacing-vertical-lobing-warn')
        for args, status in ((('presets',), 0), (('thresholds',), 0), (('compare', '--all'), 2),
                             (('compare', *one, *one), 0), (('compare', *one, *warn), 1),
                             (('compare', *one, '--topologies'), 0),
                             (('compare', *one, *warn, '--limiter-dbfs', '0'), 2),
                             (('analyze', *one, '--polarity', 'inverted'), 2),
                             (('null-check', *one, '--polarity', 'inverted'), 2),
                             (('delay', *one, '--woofer-delay-ms', '0'), 1)):
            for extra in ((), ('--json',)):
                with self.subTest(args=args, extra=extra):
                    done = run_cli(*args, *extra)
                    self.assertEqual((done.returncode, done.stderr), (status, b''))
                    if extra:
                        json.loads(done.stdout, parse_constant=self.fail)
        rows = json.loads(run_cli('presets', '--json').stdout)['presets']
        self.assertEqual({row['name']: row['verdict'] for row in rows}, VERDICTS)

    def test_errors_are_one_line(self):
        name = ('--preset', USABLE[0])
        for args in ((), ('nope',), ('analyze',), ('analyze', '--preset', 'nope'), ('analyze', '--preset'),
                     ('analyze', *name, *name), ('analyze', *name, '--nope'), ('compare', *name),
                     ('compare', '--all', *name), ('compare', *name, *name, '--topologies'),
                     ('analyze', '--input', '/nonexistent\nfile'), ('analyze', *name, '--spacing-mm', 'x'),
                     ('analyze', *name, '--crossover-hz', 'nan'), ('dsp-config', *name, '--spacing-mm', 'inf'),
                     ('lobing', *name, '--crossover-hz', '1e999'), ('delay', *name, '--tweeter-pad-db', '1')):
            for extra in ((), ('--json',)):
                with self.subTest(args=args, extra=extra):
                    done = run_cli(*args, *extra)
                    self.assertEqual(done.returncode, 2)
                    self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
                    self.assertNotIn(b'Traceback', done.stderr)
                    if extra:
                        self.assertIn('message', json.loads(done.stdout)['error'])
                    else:
                        self.assertEqual(done.stdout, b'')

    def test_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'speaker.json'
            path.write_text(json.dumps(BASE))
            self.assertEqual(run_cli('analyze', '--input', str(path)).returncode, 0)
            done = run_cli('analyze', '--input', str(path), '--crossover-hz', '3000', '--json')     # the option wins
            self.assertEqual(json.loads(done.stdout)['inputs']['crossover_hz'], 3000.0)
        done = run_cli('delay', '--preset', USABLE[0], '--input', '-', '--json', stdin=b'{"speed_of_sound_mps": 340}')
        self.assertEqual(json.loads(done.stdout)['speed_of_sound_mps'], 340.0)
        for data in (b'', b'{', b'[]', b'null', b'\xff', b'{"spacing_mm": NaN}', b'{"spacing_mm": 1e999}',
                     b'[' * 50000, b' ' * 70000 + b'{}', b'{"x": 1}'):
            with self.subTest(data=data[:20]):
                done = run_cli('analyze', '--preset', USABLE[0], '--input', '-', stdin=data)
                self.assertEqual((done.returncode, done.stdout), (2, b''))
                self.assertEqual(len(done.stderr.splitlines()), 1)


class BrokenPipe(unittest.TestCase):
    def test_status_is_kept_and_stderr_silent(self):
        for args, status in ((('analyze', '--preset', USABLE[0]), 0), (('presets',), 0), (('--help',), 0),
                             (('dsp-config', '--preset', USABLE[3], '--json'), 0), (('compare', '--all'), 2),
                             (('lobing', '--preset', 'wide-spacing-vertical-lobing-warn'), 1)):
            read, write = os.pipe()
            os.close(read)                          # the reader is gone before the program starts
            try:
                done = subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, env=ENVIRONMENT, timeout=60,
                                      stdout=write, stderr=subprocess.PIPE)
            finally:
                os.close(write)
            with self.subTest(args=args):
                self.assertEqual((done.returncode, done.stderr), (status, b''))

    @unittest.skipUnless(os.path.exists('/dev/full'), 'no /dev/full')
    def test_full_disk(self):
        with open('/dev/full', 'wb') as full:
            done = subprocess.run([sys.executable, '-m', MODULE, 'presets'], cwd=ROOT, env=ENVIRONMENT, timeout=60,
                                  stdout=full, stderr=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stderr), (2, b'refused: output: cannot be written\n'))


class Docs(unittest.TestCase):
    def test_output_blocks_are_real(self):
        """Each ```console block is '$ command' followed by exactly what that command prints."""
        blocks = re.findall(r'^```console\n\$ ([^\n]+)\n(.*?)^```$', DOC.read_text(), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 6)
        for command, expected in blocks:
            words = shlex.split(command)
            with self.subTest(command=command):
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                done = run_cli(*words[3:])
                self.assertEqual((done.stdout + done.stderr).decode(), expected)

    def test_names(self):
        text = DOC.read_text()
        for name in (*engine.PRESETS, *engine.LAYOUTS, *engine.TOPOLOGIES):
            with self.subTest(name=name):
                self.assertIn(name, text)
        for name in engine.FIELDS:
            short = re.sub(r'^(sub|woofer|mid|tweeter)_(?=(offset|sensitivity|impedance|delay|pad)_)', 'DRIVER_', name)
            with self.subTest(field=name):
                self.assertIn(f'`{short}`', text)


if __name__ == '__main__':
    unittest.main()
