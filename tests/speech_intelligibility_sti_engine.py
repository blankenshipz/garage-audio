#!/usr/bin/env python3
"""Synthetic tests of the speech intelligibility engine: physics, safety bounds, input guards, YAML, CLI and docs.

Standard library only. No audio host, sound or network.
"""
import cmath
import itertools
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from garage_audio import speech_intelligibility_sti_engine as engine  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

MODULE = 'garage_audio.speech_intelligibility_sti_engine'
DOC = ROOT / 'docs' / 'speech-intelligibility-sti-engine.md'
FREQUENCIES = engine.MODULATION_HZ
BASE = {'volume_m3': 80.0, 'rt60_s': 0.8, 'noise_db': [50, 48, 45, 40, 36, 32, 28], 'distance_m': 1.0}


def with_(**changes):
    return {**BASE, **changes}


def classic_ti(rt60, snr, frequency):
    """Houtgast and Steeneken, written out on its own."""
    m = (1 + (2 * math.pi * frequency * rt60 / 13.8) ** 2) ** -0.5 / (1 + 10 ** (-snr / 10))
    return (min(15.0, max(-15.0, 10 * math.log10(m / (1 - m)))) + 15) / 30


def integrated_mtf(rt60, frequency, drr_db):
    """|integral of h(t) e^-j2πft| / integral of h(t): an impulse for the direct sound and an exponential decay of
    the energy (60 dB in rt60), integrated numerically with the midpoint rule."""
    direct = 10 ** (drr_db / 10)
    rate = 13.8 / rt60
    steps, end = 20000, 2.0 * rt60
    width = end / steps
    total, transform = 0.0, 0j
    for index in range(steps):
        t = (index + 0.5) * width
        energy = rate * math.exp(-rate * t) * width     # the reverberant energy is 1
        total += energy
        transform += energy * cmath.exp(-2j * math.pi * frequency * t)
    return abs(direct + transform) / (direct + total)


def parse_yaml(text):
    """A strict reader of the block style that the engine emits; anything else raises."""
    lines = [line for line in text.splitlines() if not line.startswith('#')]

    def scalar(token):
        if token.startswith('['):
            if not token.endswith(']'):
                raise ValueError(token)
            return [scalar(item) for item in token[1:-1].split(', ')]
        if re.fullmatch(r'-?\d+', token):
            return int(token)
        if re.fullmatch(r'-?\d+\.\d+', token):
            return float(token)
        if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', token) and token.lower() not in ('true', 'false', 'null', 'yes',
                                                                                  'no', 'on', 'off'):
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
                rest = body[2:]
                if ':' in rest:
                    lines[position] = ' ' * (indent + 2) + rest
                    item, position = block(position, indent + 2)
                else:
                    item, position = scalar(rest), position + 1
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


class Physics(unittest.TestCase):
    def test_weights(self):
        self.assertAlmostEqual(sum(engine.ALPHA) - sum(engine.BETA), 1.0, places=12)
        self.assertEqual((len(engine.ALPHA), len(engine.BETA), len(FREQUENCIES)), (7, 6, 14))
        self.assertAlmostEqual(sum(engine.SII_IMPORTANCE), 1.0, places=12)
        self.assertEqual(engine.SII_IMPORTANCE[0], 0)
        self.assertEqual((FREQUENCIES[0], FREQUENCIES[-1]), (0.63, 12.5))

    def test_speech_spectrum_adds_up_to_the_a_weighted_level(self):
        total = sum(10 ** ((s + a) / 10) for s, a in zip(engine.SPEECH_SPECTRUM_DB, engine.A_WEIGHTING_DB))
        self.assertAlmostEqual(10 * math.log10(total), 0.0, delta=0.1)

    def test_classic_formula_without_direct_sound(self):
        for rt60, snr, f in itertools.product((0.1, 0.4, 1.0, 2.5, 8.0), (-20, -6, 0, 9, 30), FREQUENCIES[::3]):
            with self.subTest(rt60=rt60, snr=snr, f=f):
                self.assertAlmostEqual(engine.transmission_index(engine.mtf(f, rt60, snr)),
                                       classic_ti(rt60, snr, f), places=10)

    def test_direct_sound_against_numeric_integration(self):
        for rt60, drr, f in itertools.product((0.3, 1.2, 3.0), (-10.0, 0.0, 8.0), (0.63, 2.5, 12.5)):
            with self.subTest(rt60=rt60, drr=drr, f=f):
                self.assertAlmostEqual(engine.mtf(f, rt60, None, drr), integrated_mtf(rt60, f, drr), places=3)

    def test_noise_only_apparent_snr_is_the_snr(self):
        for tenth in range(-200, 201, 8):
            snr = tenth / 10
            with self.subTest(snr=snr):
                self.assertAlmostEqual(engine.mti(0.0, snr), min(1.0, max(0.0, (snr + 15) / 30)), places=10)

    def test_direct_sound_limits(self):
        for f, rt60 in itertools.product(FREQUENCIES[::4], (0.5, 2.0)):
            with self.subTest(f=f, rt60=rt60):
                self.assertAlmostEqual(engine.mtf(f, rt60, 6, -200), engine.mtf(f, rt60, 6), places=9)
                self.assertAlmostEqual(engine.mtf(f, rt60, 6, 200), 1 / (1 + 10 ** -0.6), places=9)

    def test_monotonic(self):
        for f in (0.63, 2.0, 12.5):
            for name, series, rising in (
                    ('rt60', [engine.mtf(f, t, 10) for t in (0, 0.2, 0.5, 1, 2, 5, 20)], False),
                    ('snr', [engine.mtf(f, 1.0, s) for s in range(-30, 31, 6)], True),
                    ('drr', [engine.mtf(f, 1.0, 10, d) for d in range(-30, 31, 6)], True)):
                for index, (first, second) in enumerate(zip(series, series[1:])):
                    with self.subTest(f=f, name=name, index=index):
                        self.assertTrue(second >= first if rising else second <= first)

    def test_sti_from_mti(self):
        for step in range(0, 21):
            m = step / 20
            with self.subTest(m=m):
                self.assertAlmostEqual(engine.sti_from_mti([m] * 7), m, places=12)
        single = engine.sti_from_mti([0, 0, 0, 0, 1, 0, 0])
        self.assertAlmostEqual(single, 0.309)
        self.assertEqual(engine.sti_from_mti([0.01, 1, 0, 0, 0, 0, 0]) >= 0, True)
        pair = engine.sti_from_mti([0, 0, 0, 0.5, 0.5, 0, 0])
        self.assertAlmostEqual(pair, 0.5 * (0.233 + 0.309) - 0.011 * 0.5)

    def test_sii(self):
        for snr, expected in ((-40, 0), (-15, 0), (0, 0.5), (7.5, 0.75), (15, 1), (40, 1)):
            with self.subTest(snr=snr):
                self.assertAlmostEqual(engine.sii_from_snr([snr] * 7), expected)
        for index, weight in enumerate(engine.SII_IMPORTANCE):
            snrs = [-15] * 7
            snrs[index] = 15
            with self.subTest(band=index):
                self.assertAlmostEqual(engine.sii_from_snr(snrs), weight)

    def test_critical_distance(self):
        sabine = math.sqrt(24 * math.log(10) / (16 * math.pi * 343))
        for volume, rt60, q in itertools.product((10, 80, 1000), (0.3, 1.0, 3.0), (1, 2, 10)):
            with self.subTest(volume=volume, rt60=rt60, q=q):
                dc = engine.critical_distance(volume, rt60, q)
                self.assertAlmostEqual(dc / math.sqrt(q * volume / rt60), sabine, delta=0.0005)
                self.assertAlmostEqual(engine.direct_to_reverberant_db(dc, dc), 0)
                self.assertAlmostEqual(engine.direct_to_reverberant_db(dc, 2 * dc), -20 * math.log10(2))

    def test_band_levels(self):
        report = engine.analyze(with_(distance_m=2.0, speech_dba_1m=70))
        for index, band in enumerate(report['bands']):
            dc = 0.057 * math.sqrt(2 * 80 / 0.8)
            drr = 20 * math.log10(dc / 2)
            level = (70 + engine.SPEECH_SPECTRUM_DB[index] - 20 * math.log10(2)
                     + 10 * math.log10(1 + 10 ** (-drr / 10)))
            with self.subTest(hz=band['hz']):
                self.assertAlmostEqual(band['speech_db'], level)
                self.assertAlmostEqual(band['snr_db'], level - BASE['noise_db'][index])
                self.assertAlmostEqual(band['critical_distance_m'], dc)

    def test_dry_quiet_close_is_nearly_perfect_and_loud_noise_is_nothing(self):
        self.assertGreater(engine.analyze(with_(rt60_s=0.05, noise_db=[0] * 7, distance_m=0.1))['sti'], 0.98)
        self.assertEqual(engine.analyze(with_(noise_db=[130] * 7))['sti'], 0.0)

    def test_more_noise_never_helps(self):
        for name in engine.PRESETS:
            previous = 1.1
            for shift in (0, 3, 6, 12, 24):
                values = engine.preset_values(name)
                values['noise_db'] = [level + shift for level in values['noise_db']]
                sti = engine.analyze(values)['sti']
                with self.subTest(preset=name, shift=shift):
                    self.assertLessEqual(sti, previous + 1e-12)
                previous = sti

    def test_bottleneck(self):
        cases = ((0.75, 0.9, 0.9, 'none'), (0.9, 0.9, 0.9, 'none'), (0.5, 0.7, 0.55, 'noise'),
                 (0.5, 0.55, 0.7, 'reverberation'), (0.5, 0.6, 0.6, 'both'), (0.5, 0.604, 0.6, 'both'),
                 (0.5, 0.606, 0.6, 'noise'), (0.5, 0.6, 0.606, 'reverberation'), (0.7499, 0.8, 0.75, 'noise'))
        for sti, without_noise, without_reverberation, expected in cases:
            with self.subTest(case=(sti, without_noise, without_reverberation)):
                self.assertEqual(engine.dominant_bottleneck(sti, without_noise, without_reverberation), expected)
        self.assertEqual(engine.analyze(with_(rt60_s=0.1, noise_db=[60] * 7))['bottleneck'], 'noise')
        self.assertEqual(engine.analyze(with_(rt60_s=4.0, noise_db=[0] * 7, distance_m=4))['bottleneck'],
                         'reverberation')

    def test_counterfactuals(self):
        for name in engine.PRESETS:
            report = engine.analyze(engine.preset_values(name))
            bands = report['bands']
            with self.subTest(preset=name):
                self.assertEqual(report['sti_without_noise'],
                                 engine.sti_from_mti([b['mti_without_noise'] for b in bands]))
                for band in bands:
                    self.assertGreaterEqual(band['mti_without_noise'], band['mti'])
                    self.assertGreaterEqual(band['mti_without_reverberation'], band['mti'] - 1e-12)


class Ratings(unittest.TestCase):
    def test_both_sides_of_every_boundary(self):
        order = ['BAD', 'POOR', 'FAIR', 'GOOD', 'EXCELLENT']
        for index, floor in enumerate((0.30, 0.45, 0.60, 0.75)):
            for value, rating in ((floor, order[index + 1]), (math.nextafter(floor, 0), order[index]),
                                  (math.nextafter(floor, 1), order[index + 1]), (floor - 1e-4, order[index]),
                                  (floor - 1e-9, order[index])):
                for digits in (3, 6):
                    with self.subTest(value=value, digits=digits):
                        self.assertEqual(engine.rate(value), rating)
                        shown = engine.shown_sti(value, digits)
                        self.assertEqual(engine.rate(shown), rating)
                        self.assertAlmostEqual(shown, value, delta=10 ** -digits + 1e-12)     # one step down, plus float error

    def test_print_never_contradicts(self):
        for step in range(0, 1001):
            for offset in (-0.0004999, 0.0, 0.0004999):
                value = min(1.0, max(0.0, step / 1000 + offset))
                if engine.rate(engine.shown_sti(value)) != engine.rate(value):
                    self.fail(f'{value!r} prints as another rating')


class Bounds(unittest.TestCase):
    def test_every_field_at_and_beyond_both_ends(self):
        for name, (low, high) in engine.LIMITS.items():
            for value, accepted in ((low, True), (high, True), (math.nextafter(low, -math.inf), False),
                                    (math.nextafter(high, math.inf), False)):
                with self.subTest(field=name, value=value):
                    given = [value] * 7 if name == 'noise_db' else value
                    self._check(with_(**{name: given}), accepted, name)

    def test_every_band_of_a_list(self):
        for name in engine.PER_BAND:
            low, high = engine.LIMITS[name]
            for index in range(7):
                for value in (math.nextafter(high, math.inf), float('nan'), True):
                    items = [low] * 7
                    items[index] = value
                    with self.subTest(field=name, index=index, value=value):
                        self._check(with_(**{name: items}), False, f'{name}[{engine.BANDS_HZ[index]}]')

    def test_no_numbers(self):
        for name in engine.LIMITS:
            for value in (True, False, float('nan'), float('inf'), float('-inf'), '1', None, 10 ** 400,
                          -10 ** 400, {}, [1], 1j):
                with self.subTest(field=name, value=str(value)[:20]):
                    self._check(with_(**{name: value}), False, name)

    def _check(self, values, accepted, name):
        if accepted:
            engine.validate(values)
            return
        with self.assertRaises(engine.SpeechSTIError) as caught:
            engine.analyze(values)
        self.assertIn(name, caught.exception.message)
        self.assertNotIn('\n', caught.exception.message)
        with self.assertRaises(engine.SpeechSTIError):
            engine.camilladsp_config(values)

    def test_stated_bounds(self):
        self.assertEqual(engine.LIMITS['limiter_dbfs'], (-12.0, -0.1))
        self.assertEqual(engine.LIMITS['sweep_dbfs'][1], -12.0)
        self.assertEqual(engine.LIMITS['identify_dbfs'][1], -20.0)
        self.assertEqual(engine.LIMITS['tweeter_hpf_hz'][0], 800.0)
        self.assertEqual(engine.LIMITS['sub_delay_ms'], (0.0, 20.0))
        self.assertEqual(engine.LIMITS['play_cap_min'][1], 240.0)
        self.assertEqual((engine.MAX_EQ_GAIN_DB, engine.MAX_SHELF_Q), (0.0, 0.7071))

    def test_structure(self):
        for values in (None, [], 'x', 1):
            with self.subTest(values=values), self.assertRaises(engine.SpeechSTIError):
                engine.analyze(values)
        for name in engine.REQUIRED:
            with self.subTest(missing=name), self.assertRaises(engine.SpeechSTIError):
                engine.analyze({key: value for key, value in BASE.items() if key != name})
        for name in ('gain', 'RT60', 'boost_db', ''):
            with self.subTest(unknown=name), self.assertRaises(engine.SpeechSTIError):
                engine.analyze(with_(**{name: 1}))
        for name, value in (('noise_db', 40), ('noise_db', [40] * 6), ('rt60_s', [1] * 8), ('q', [])):
            with self.subTest(name=name, value=value), self.assertRaises(engine.SpeechSTIError):
                engine.analyze(with_(**{name: value}))

    def test_status(self):
        self.assertEqual(engine.analyze(engine.preset_values('podcast-treated-corner'))['status'], 'pass')
        self.assertEqual(engine.analyze(with_(noise_db=[130] * 7))['status'], 'fail')
        loud = engine.analyze(with_(speech_dba_1m=90, noise_db=[20] * 7, rt60_s=0.3))
        self.assertTrue(loud['warnings'])
        self.assertEqual(loud['status'], 'warn')
        self.assertEqual(engine.analyze(with_(speech_dba_1m=100, noise_db=[20] * 7, rt60_s=0.3))['status'], 'fail')


class Filters(unittest.TestCase):
    def refused(self, name, entry):
        with self.assertRaises(engine.SpeechSTIError):
            engine.assert_safe_filters({name: entry})

    def test_unsafe(self):
        def biquad(kind, **changes):
            parameters = {'type': kind, 'freq': 200.0, 'q': 0.7, 'gain': -3.0, **changes}
            if kind == 'Highpass':
                del parameters['gain']
            return {'type': 'Biquad', 'parameters': parameters}

        for kind in ('Peaking', 'Lowshelf', 'Highshelf'):
            for gain in (math.nextafter(0, 1), 0.01, 3.0, float('nan'), float('inf'), True, False, '0', None,
                         10 ** 400):
                with self.subTest(kind=kind, gain=str(gain)[:20]):
                    self.refused('eq', biquad(kind, gain=gain))
            with self.subTest(kind=kind):
                engine.assert_safe_filters({'eq': biquad(kind, gain=0.0)})
        for kind in ('Highpass', 'Lowshelf', 'Highshelf'):
            engine.assert_safe_filters({'eq': biquad(kind, q=0.7071)})
            for q in (math.sqrt(0.5), math.nextafter(0.7071, 1), 1.0, float('nan'), True):
                with self.subTest(kind=kind, q=q):
                    self.refused('eq', biquad(kind, q=q))
        for limit in (-0.09, 0.0, 3.0, -12.01, float('nan'), False):
            with self.subTest(limit=limit):
                self.refused('limiter', {'type': 'Limiter', 'parameters': {'clip_limit': limit}})
        for delay in (-0.001, 20.001, float('inf'), True):
            with self.subTest(delay=delay):
                self.refused('sub_delay', {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms'}})
        for freq, kind in ((799.999, 'Highpass'), (100.0, 'Highpass'), (2000.0, 'Lowpass'), (True, 'Highpass')):
            with self.subTest(tweeter=freq, kind=kind):
                self.refused('tweeter_highpass', {'type': 'BiquadCombo', 'parameters': {
                    'type': 'LinkwitzRiley' + kind, 'freq': freq, 'order': 4}})
        self.refused('tweeter_highpass', biquad('Highpass'))
        for entry in ({'type': 'Gain', 'parameters': {'gain': 3}}, {'type': 'Conv', 'parameters': {}},
                      biquad('Linkwitz'), {'type': 'Biquad'}, None):
            with self.subTest(entry=entry):
                self.refused('x', entry)

    def test_eq_of_every_room(self):
        for rt125, rt250 in itertools.product((0.05, 0.6, 0.61, 1.0, 1.5, 1.51, 5.0, 20.0), repeat=2):
            filters = engine.eq_filters(with_(rt60_s=[rt125, rt250, 1, 1, 1, 1, 1]))
            with self.subTest(rt125=rt125, rt250=rt250):
                self.assertEqual('boom_cut' in filters, max(rt125, rt250) > 0.6)
                self.assertEqual('low_shelf_cut' in filters, rt125 > 1.5)
                for entry in filters.values():
                    parameters = entry['parameters']
                    self.assertLessEqual(parameters.get('gain', 0.0), 0.0)
                    if parameters['type'] != 'Peaking':
                        self.assertLessEqual(parameters['q'], 0.7071)
                    self.assertLess(parameters['freq'], 301)


class Yaml(unittest.TestCase):
    def check(self, values):
        config = engine.camilladsp_config(values)
        text = engine.render_yaml(config)
        parsed = parse_yaml(text)
        self.assertEqual(parsed, config)
        inputs = engine.validate(values)
        options = {}
        if inputs['tweeter_hpf_hz'] is not None:
            options = {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]}
        report = lint_dsp_config(parsed, **options)
        self.assertEqual((report['violations'], report['warnings'], report['verdict']), ([], [], 'pass'))
        for step in parsed['pipeline'][1:]:
            self.assertEqual(step['names'][-1], 'limiter')
        self.assertNotRegex(text, r'(?i)/home/|\b\d+\.\d+\.\d+\.\d+\b|device:|alsa|hw:')
        return parsed

    def test_every_preset(self):
        for name in engine.PRESETS:
            with self.subTest(preset=name):
                self.check(engine.preset_values(name))

    def test_layouts_at_the_bounds(self):
        for tweeter, delay, limiter in itertools.product((None, 800.0, 10000.0), (None, 0.0, 0.00001, 20.0),
                                                         (-12.0, -0.1)):
            values = with_(limiter_dbfs=limiter, rt60_s=2.0)
            if tweeter is not None:
                values['tweeter_hpf_hz'] = tweeter
            if delay is not None:
                values['sub_delay_ms'] = delay
            with self.subTest(tweeter=tweeter, delay=delay, limiter=limiter):
                parsed = self.check(values)
                outputs = 2 + (2 if tweeter else 0) + (delay is not None)
                self.assertEqual(parsed['devices']['playback']['channels'], outputs)

    def test_render_refuses_a_changed_configuration(self):
        config = engine.camilladsp_config(BASE)
        config['mixers']['outputs']['mapping'][0]['sources'][0]['gain'] = 0.1
        with self.assertRaises(engine.SpeechSTIError):
            engine.render_yaml(config)

    def test_the_test_reader_is_strict(self):
        for text in ('a: 1\na: 2', 'a: 1e-05', 'a:  1', 'a: [1', 'a: true'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_yaml(text)


class Json(unittest.TestCase):
    def test_refused(self):
        deep = 100000
        cases = [b'', b'{', b'[]', b'1', b'null', b'"x"', b'{"a":NaN}', b'{"a":Infinity}', b'{"a":-Infinity}',
                 b'{"a":1,"a":2}', b'{"a":{"b":1,"b":1}}', b'\xff{}', b'[' * deep + b']' * deep,
                 b'{"a":' * 9 + b'1' + b'}' * 9, b'[' * 60000, b'{"a":' + b'1' * 5000 + b'}',
                 b' ' * engine.MAX_JSON_BYTES + b'{}', b'{}x']
        for data in cases:
            with self.subTest(data=data[:30], size=len(data)):
                with self.assertRaises(engine.SpeechSTIError) as caught:
                    engine.parse_json(data)
                self.assertNotIn('\n', caught.exception.message)

    def test_at_the_limits(self):
        self.assertEqual(engine.parse_json(b'{}'.ljust(engine.MAX_JSON_BYTES)), {})
        self.assertTrue(engine.parse_json(b'{"a":' * 8 + b'1' + b'}' * 8))
        self.assertEqual(engine.parse_json(b'{"a":"[[[[[[[[[[\\"{{"}')['a'], '[[[[[[[[[["{{')
        self.assertEqual(engine.parse_json(json.dumps(BASE).encode()), BASE)

    def test_overflowing_literals_are_no_values(self):
        for literal in ('1e999', '-1e999', '1' + '0' * 400, 'true', '"80"'):
            data = json.dumps(BASE).replace('80.0', literal).encode()
            with self.subTest(literal=literal[:10]), self.assertRaises(engine.SpeechSTIError):
                engine.analyze(engine.parse_json(data))


class Presets(unittest.TestCase):
    def test_presets(self):
        self.assertGreaterEqual(len(engine.PRESETS), 8)
        for name in engine.PRESETS:
            with self.subTest(preset=name):
                report = engine.analyze(engine.preset_values(name))
                json.dumps(engine._rounded(report), allow_nan=False)
                self.assertIs(report['applied'], False)
                self.assertEqual(report['rating'], engine.rate(report['sti']))

    def test_copies_and_unknown(self):
        engine.preset_values('podcast-box-fan')['noise_db'][0] = 999
        self.assertEqual(engine.PRESETS['podcast-box-fan']['values']['noise_db'][0], 55)
        for name in ('nope', None, [], 'PODCAST-BOX-FAN'):
            with self.subTest(name=name), self.assertRaises(engine.SpeechSTIError):
                engine.preset_values(name)


def run_cli(*args, stdin=b''):
    env = {'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1'}
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, env=env, input=stdin,
                          capture_output=True, timeout=60)


class Cli(unittest.TestCase):
    def test_exit_status_and_json(self):
        for args, status in ((('analyze', '--preset', 'podcast-treated-corner'), 0),
                             (('analyze', '--preset', 'woodshop-dust-collector'), 1), (('analyze', '--all'), 1),
                             (('compare', '--preset', 'podcast-treated-corner', '--preset', 'podcast-box-fan'), 0),
                             (('compare', '--all'), 1), (('dsp-config', '--preset', 'garage-gym-coach'), 0),
                             (('presets',), 0), (('thresholds',), 0)):
            for extra in ((), ('--json',)):
                with self.subTest(args=args, extra=extra):
                    done = run_cli(*args, *extra)
                    self.assertEqual((done.returncode, done.stderr), (status, b''))
                    if extra:
                        json.loads(done.stdout)

    def test_errors_are_one_line(self):
        for args in ((), ('nope',), ('analyze',), ('analyze', '--preset', 'nope'), ('analyze', '--preset'),
                     ('analyze', '--input', '/nonexistent\nfile'), ('compare', '--preset', 'podcast-box-fan'),
                     ('analyze', '--all', '--preset', 'podcast-box-fan'), ('dsp-config',),
                     ('compare', '--input', '-', '--input', '-')):
            for extra in ((), ('--json',)):
                with self.subTest(args=args, extra=extra):
                    done = run_cli(*args, *extra)
                    self.assertEqual(done.returncode, 2)
                    self.assertEqual(len(done.stderr.splitlines()), 1, done.stderr)
                    self.assertNotIn(b'Traceback', done.stderr)
                    if extra:
                        self.assertIn('message', json.loads(done.stdout)['error'])

    def test_input_replaces_preset_values_and_is_guarded(self):
        done = run_cli('analyze', '--preset', 'podcast-box-fan', '--input', '-', '--json',
                       stdin=b'{"distance_m": 0.2}')
        self.assertEqual(json.loads(done.stdout)['distance_m'], 0.2)
        for data in (b'{"limiter_dbfs": 0}', b'[' * 50000, b'{"a":NaN}', b'x' * 70000):
            with self.subTest(data=data[:20]):
                done = run_cli('dsp-config', '--preset', 'podcast-box-fan', '--input', '-', stdin=data)
                self.assertEqual((done.returncode, done.stdout), (2, b''))
                self.assertEqual(len(done.stderr.splitlines()), 1)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'room.json'
            path.write_text(json.dumps(BASE))
            self.assertIn(run_cli('analyze', '--input', str(path)).returncode, (0, 1))


class BrokenPipe(unittest.TestCase):
    def closed(self, args, stream):
        """Run with a pipe nobody reads as ``stream``; the reader is gone before the program starts."""
        read, write = os.pipe()
        os.close(read)
        env = {'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1'}
        try:
            streams = {'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE, stream: write}
            return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, env=env, timeout=60, **streams)
        finally:
            os.close(write)

    def test_status_is_kept_and_stderr_silent(self):
        for args, status in ((('analyze', '--preset', 'podcast-treated-corner'), 0), (('presets',), 0),
                             (('--help',), 0), (('dsp-config', '--preset', 'garage-gym-coach', '--json'), 0),
                             (('analyze', '--preset', 'woodshop-dust-collector'), 1),
                             (('compare', '--all', '--json'), 1),
                             (('analyze', '--preset', 'nope', '--json'), 2)):
            with self.subTest(args=args):
                done = self.closed(args, 'stdout')
                self.assertEqual(done.returncode, status)
                expected = b"error: preset:" if status == 2 else b''
                self.assertTrue(done.stderr.startswith(expected) and (status == 2 or done.stderr == b''), done.stderr)

    def test_closed_stderr(self):
        done = self.closed(('analyze', '--preset', 'nope'), 'stderr')
        self.assertEqual((done.returncode, done.stdout), (2, b''))


class Docs(unittest.TestCase):
    def test_output_blocks_are_real(self):
        """Each ```console block is '$ command' followed by exactly what that command prints."""
        blocks = re.findall(r'^```console\n\$ ([^\n]+)\n(.*?)^```$', DOC.read_text(), re.M | re.S)
        self.assertGreaterEqual(len(blocks), 4)
        for command, expected in blocks:
            words = shlex.split(command)
            with self.subTest(command=command):
                self.assertEqual(words[:3], ['python3', '-m', MODULE])
                done = run_cli(*words[3:])
                self.assertEqual((done.stdout + done.stderr).decode(), expected)

    def test_links_and_claims(self):
        text = DOC.read_text()
        self.assertIn('](speech-clarity-advisor.md)', text)
        self.assertNotIn('/discussions', text.lower())
        for name in engine.PRESETS:
            with self.subTest(preset=name):
                self.assertIn(name, text)


if __name__ == '__main__':
    unittest.main()
