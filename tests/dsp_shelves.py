"""Cut-only low and high shelves in the worker compiler.

Standard library only, no device. The magnitude checks evaluate the RBJ shelf formulas CamillaDSP uses;
that is arithmetic, not a CamillaDSP run and not a measurement.
"""
import cmath
import copy
import hashlib
import itertools
import json
import math
import unittest

from garage_audio import audio_config
from garage_audio.audio_config import (COMPILER, CONFIGURATION, DEFAULT, EQ_LIMITS, FILTER_TYPES, SHELF_LIMITS,
                                       compile_graph, routed_outputs, validate_spec)
from garage_audio.audio_device import LIMITER, _protected, _tweeters_protected
from garage_audio.audio_measure import CORRECTION_FILTER, measurement_graph

PEAK = {'freq': 100, 'q': 2, 'gain': -6}
LOW = {'type': 'Lowshelf', 'freq': 120, 'q': .7, 'gain': -4}
HIGH = {'type': 'Highshelf', 'freq': 4000, 'q': .7, 'gain': -3}
LEGACY_SUB = dict(DEFAULT, layout='powered-sub-2.1', sub=5)


def roles(layout, **extra):
    return {'schema': 2, 'layout': layout, 'headroom_db': -6,
            'outputs': {role: 3 + index for index, role in enumerate(audio_config.LAYOUTS[layout])}, **extra}


STEREO, TWO_SUBS = roles('2.0'), roles('2.2')
BIAMP = roles('bi-amp', crossover={'tweeter_highpass_hz': 2000})

# sha256 of the whole graph (sorted, compact JSON) compiled by layout-cut-peq-v3 at commit 8e87b8c.
GOLDEN = {
    'legacy stereo': (DEFAULT, '1ca7b0a4ee2d426b1642f74e636f330bb5da713dc8db3b2e04b92cf44f97f9c7'),
    'legacy stereo with cuts': (
        dict(DEFAULT, correction={'left': [PEAK, dict(PEAK, freq=1000, q=.5)], 'right': [dict(PEAK, gain=0)], 'sub': []}),
        'ae4115a77405620364b72f9be60ceb27ee6af9451fe30155ec010ac9bcf7c060'),
    'legacy sub with everything': (
        dict(LEGACY_SUB, crossover={'mains_highpass_hz': 90, 'sub_lowpass_hz': 70}, mains_delay_ms=1.25,
             sub_alignment={'trim_db': -3.5, 'delay_ms': 2.5, 'invert': True},
             correction={'left': [PEAK], 'right': [], 'sub': [dict(PEAK, freq=40, q=10, gain=-12)] * 6}),
        'ad85b92727340f262ea40b95749141619aeded1dc592a06529818f681cd449d6'),
    '2.0': (dict(STEREO, correction={'main_left': [PEAK]}), '8ddce70f8a6c12ebe2a5ce827f7ccc98f0c7ea7b5cc6fee0de58661015f4494e'),
    '2.2': (dict(TWO_SUBS, sub_feed='stereo', correction={'sub_1': [PEAK], 'sub_2': [dict(PEAK, freq=300)]}), 'effa80b4cc1622d132e0cf1ab4e926f6169e245230e0afe678d40e5d3d6fdfa5'),
    'bi-amp': (dict(BIAMP, alignment={'high_left': {'trim_db': -3, 'delay_ms': .2}},
                    correction={'high_left': [PEAK], 'low_right': [PEAK, PEAK]}), '3b9adf91eda2a6f728e6113eb687f0318304100497d7f375408a3736e92a7cb4'),
}


def sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def shelf_db(shelf, freq, rate):
    """Level of an RBJ shelf in dB, with CamillaDSP's ShelfSteepness::Q form: beta = sin(w0) * sqrt(A) / Q."""
    a, w0 = 10 ** (shelf['gain'] / 40), 2 * math.pi * shelf['freq'] / rate
    beta = math.sin(w0) * math.sqrt(a) / shelf['q']
    # The high shelf is the low shelf with the sign of every cosine flipped.
    sign = {'Lowshelf': 1, 'Highshelf': -1}[shelf['type']]
    cos = sign * math.cos(w0)
    b = (a * ((a + 1) - (a - 1) * cos + beta), sign * 2 * a * ((a - 1) - (a + 1) * cos), a * ((a + 1) - (a - 1) * cos - beta))
    den = ((a + 1) + (a - 1) * cos + beta, sign * -2 * ((a - 1) + (a + 1) * cos), (a + 1) + (a - 1) * cos - beta)
    z = cmath.exp(-2j * math.pi * freq / rate)
    return 20 * math.log10(abs((b[0] + b[1] * z + b[2] * z * z) / (den[0] + den[1] * z + den[2] * z * z)))


GRID = [20 * 1200 ** (i / 600) for i in range(600)] + [24000]  # 20 Hz to 24 kHz


def matches(schema, value):
    """Minimal JSON Schema check for the keywords the configuration schemas use."""
    if 'anyOf' in schema: return any(matches(option, value) for option in schema['anyOf'])
    if 'enum' in schema: return value in schema['enum']
    kind = schema['type']
    if kind == 'null': return value is None
    if kind == 'boolean': return type(value) is bool
    if kind == 'array':
        return type(value) is list and len(value) <= schema['maxItems'] and all(matches(schema['items'], v) for v in value)
    if kind == 'object':
        return (type(value) is dict and set(schema.get('required', [])) <= set(value) <= set(schema['properties'])
                and all(matches(schema['properties'][k], v) for k, v in value.items()))
    return (type(value) in ((int,) if kind == 'integer' else (int, float))
            and schema['minimum'] <= value <= schema['maximum'])


def legacy(channel, filters):
    return dict(LEGACY_SUB, correction={**{'left': [], 'right': [], 'sub': []}, channel: filters})


class ExistingConfigurations(unittest.TestCase):
    def test_graphs_without_a_type_are_the_v3_graphs(self):
        self.assertEqual(COMPILER, 'layout-cut-peq-v4')
        for name, (spec, expected) in GOLDEN.items():
            with self.subTest(name):
                self.assertEqual(sha(compile_graph(spec, '/unused')), expected)

    def test_no_type_is_added(self):
        for name, (spec, _) in GOLDEN.items():
            with self.subTest(name): self.assertEqual(validate_spec(spec), spec)

    def test_an_explicit_peaking_type_is_kept_and_compiles_the_same(self):
        plain, typed = dict(STEREO, correction={'main_left': [PEAK]}), \
            dict(STEREO, correction={'main_left': [dict(PEAK, type='Peaking')]})
        self.assertEqual(validate_spec(typed), typed)
        self.assertEqual(compile_graph(typed, '/unused'), compile_graph(plain, '/unused'))


class Limits(unittest.TestCase):
    def test_the_limits_themselves(self):
        """Written out: the other tests read these tables, so they would follow a loosened one."""
        self.assertEqual(SHELF_LIMITS, {'gain': (-12, 0), 'q': (.4, .7071), 'low_freq': (20, 500), 'high_freq': (1000, 16000)})
        self.assertEqual(EQ_LIMITS, {'max_filters': 6, 'gain': (-12, 0), 'q': (.5, 10), 'freq': (20, 1000), 'sub_freq_max': 300})
        self.assertEqual(FILTER_TYPES, ('Peaking', 'Lowshelf', 'Highshelf'))
        self.assertLessEqual(SHELF_LIMITS['q'][1], math.sqrt(.5))

    def test_no_shelf_inside_the_limits_exceeds_0_db(self):
        for rate, (kind, band) in itertools.product((48000, 96000), (('Lowshelf', 'low_freq'), ('Highshelf', 'high_freq'))):
            for freq, q, gain in itertools.product(SHELF_LIMITS[band], SHELF_LIMITS['q'], (*SHELF_LIMITS['gain'], -.1, -3)):
                shelf = {'type': kind, 'freq': freq, 'q': q, 'gain': gain}
                with self.subTest(rate=rate, **shelf):
                    validate_spec(dict(STEREO, correction={'main_left': [shelf]}))
                    levels = [shelf_db(shelf, hz, rate) for hz in GRID]
                    self.assertLessEqual(max(levels), .001)
                    self.assertGreaterEqual(min(levels), gain - .001)
                    ordered = levels if kind == 'Lowshelf' else levels[::-1]
                    self.assertTrue(all(b >= a - 1e-6 for a, b in zip(ordered, ordered[1:])), 'not monotonic')

    def test_the_magnitude_check_can_fail_and_has_the_right_shape(self):
        self.assertGreater(max(shelf_db(dict(LOW, q=1.5, gain=-12), hz, 48000) for hz in GRID), .5)
        for shelf, cut, flat in ((LOW, .001, 23999), (HIGH, 23999, .001)):
            self.assertAlmostEqual(shelf_db(shelf, cut, 48000), shelf['gain'], 3)
            self.assertAlmostEqual(shelf_db(shelf, flat, 48000), 0, 3)
            self.assertAlmostEqual(shelf_db(shelf, shelf['freq'], 48000), shelf['gain'] / 2, 6)

    def check(self, accepted, spec, message=''):
        """``validate_spec`` decides; the published schema must agree where it can express the rule."""
        if accepted:
            validate_spec(spec)
            self.assertTrue(matches(CONFIGURATION, spec), 'schema refuses a valid configuration')
        else:
            with self.assertRaisesRegex(ValueError, message): validate_spec(spec)
            with self.assertRaises(ValueError): compile_graph(spec, '/unused')

    def test_accepted_edges(self):
        for shelf, band in ((LOW, 'low_freq'), (HIGH, 'high_freq')):
            for key, limits in (('freq', SHELF_LIMITS[band]), ('q', SHELF_LIMITS['q']), ('gain', SHELF_LIMITS['gain'])):
                for value in limits:
                    with self.subTest(type=shelf['type'], key=key, value=value):
                        self.check(True, legacy('left', [dict(shelf, **{key: value})]))
                        self.check(True, dict(BIAMP, correction={'high_left': [dict(shelf, **{key: value})]}))
        self.check(True, legacy('left', [LOW, HIGH, *[PEAK] * 4]))
        for freq in (20, 300):
            self.check(True, legacy('sub', [dict(LOW, freq=freq)]))
            self.check(True, dict(TWO_SUBS, correction={'sub_2': [dict(LOW, freq=freq)]}))

    def test_refused_values(self):
        bad = [('gain', .1), ('gain', 1e-9), ('gain', -12.1), ('q', .71), ('q', .39)]
        for shelf, freqs in ((LOW, (19, 501, 4000)), (HIGH, (999, 16001, 120))):
            for key, value in [*bad, *(('freq', f) for f in freqs),
                               *((k, v) for k in ('freq', 'q', 'gain') for v in (None, True, '1', float('nan'), -math.inf, 10 ** 400))]:
                spec = legacy('left', [dict(shelf, **{key: value})])
                with self.subTest(type=shelf['type'], key=key, value=str(value)[:20]):
                    self.check(False, spec, 'invalid cut-only correction')
                    self.assertFalse(matches(CONFIGURATION, spec))
        # A shelf's wider range is not open to a peaking filter.
        for eq in (dict(PEAK, freq=4000), dict(PEAK, q=.45), dict(PEAK, type='Peaking', freq=4000)):
            self.check(False, legacy('left', [eq]), 'invalid cut-only correction')
            self.assertFalse(matches(CONFIGURATION, legacy('left', [eq])))

    def test_refused_types_and_fields(self):
        for kind in ('Lowpass', 'Highpass', 'Notch', '', 'lowshelf', 'LowshelfFO', None, 1, ['Lowshelf'], {}):
            with self.subTest(kind=kind):
                spec = legacy('left', [dict(PEAK, type=kind)])
                self.check(False, spec, 'unknown filter type')
                self.assertFalse(matches(CONFIGURATION, spec))
        for eq in (dict(LOW, slope=6), {k: v for k, v in LOW.items() if k != 'q'}, {'type': 'Lowshelf'}):
            with self.subTest(eq=eq): self.check(False, legacy('left', [eq]), 'exact PEQ fields required')

    def test_refused_combinations(self):
        for make in (lambda channel, filters: legacy(channel, filters),
                     lambda channel, filters: dict(TWO_SUBS, correction={'sub_1' if channel == 'sub' else 'main_left': filters})):
            for shelf in (LOW, HIGH):
                self.check(False, make('left', [shelf, PEAK, dict(shelf, gain=-1)]), 'one Lowshelf and one Highshelf')
            self.check(False, make('left', [LOW, HIGH, *[PEAK] * 5]), 'maximum 6')
            self.check(False, make('sub', [LOW, LOW]), 'one Lowshelf and one Highshelf')
            self.check(False, make('sub', [HIGH]), 'Highshelf')
            self.assertFalse(matches(CONFIGURATION, make('sub', [HIGH])))
            self.check(False, make('sub', [dict(LOW, freq=301)]), 'invalid cut-only correction')
            self.assertFalse(matches(CONFIGURATION, make('sub', [dict(LOW, freq=301)])))


class Graphs(unittest.TestCase):
    def test_compiled_parameters_and_names(self):
        for spec in (legacy('left', [PEAK, LOW, HIGH]), dict(BIAMP, correction={'high_left': [PEAK, LOW, HIGH]})):
            channel = 'left' if 'left' in spec else 'high_left'
            before = copy.deepcopy(spec)
            graph = compile_graph(spec, '/unused')
            self.assertEqual(spec, before)
            for index, parameters in enumerate((dict(PEAK, type='Peaking'), LOW, HIGH)):
                name = f'{channel}_correction_{index}'
                self.assertTrue(CORRECTION_FILTER.fullmatch(name))
                self.assertEqual(graph['filters'][name], {'type': 'Biquad', 'parameters': parameters})

    def test_measurement_bypass_removes_shelves(self):
        spec = dict(BIAMP, correction={'high_left': [LOW, HIGH], 'low_right': [LOW]})
        plain = measurement_graph(BIAMP, '/unused')
        self.assertEqual(measurement_graph(spec, '/unused', bypass_correction=True), plain)
        self.assertNotEqual(measurement_graph(spec, '/unused'), plain)

    def test_speaker_protection_holds_with_shelves_on_every_bi_amp_output(self):
        spec = dict(BIAMP, correction={role: [LOW, HIGH] for role in BIAMP['outputs']})
        graph = compile_graph(spec, '/unused')
        self.assertTrue(_protected(graph, [n - 1 for n in routed_outputs(spec)]))
        tweeters = [spec['outputs'][role] - 1 for role in ('high_left', 'high_right')]
        self.assertTrue(_tweeters_protected(graph, tweeters))
        for role, output in spec['outputs'].items():
            names = [name for step in graph['pipeline'][2:] if output - 1 in step['channels'] for name in step['names']]
            crossover = 'tweeter_hp' if role.startswith('high_') else 'woofer_lp'
            self.assertEqual(names, [f'{crossover}_0', f'{crossover}_1', f'{role}_correction_0', f'{role}_correction_1', LIMITER])
        # A shelf is not a high-pass: with the crossover gone the check must fail.
        graph['pipeline'] = [step for step in graph['pipeline'] if 'tweeter_hp_0' not in step.get('names', [])]
        self.assertFalse(_tweeters_protected(graph, tweeters))


if __name__ == '__main__':
    unittest.main()
