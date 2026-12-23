"""Every speaker topology, end to end: configuration, compiled CamillaDSP graph, what it does to a signal.

Standard library only, no device. ``response`` evaluates a compiled graph at one frequency (gains, mixer,
delays and biquads with the coefficients CamillaDSP documents), so crossover slopes, polarity and routing are
checked as behaviour and not only as filter names. The limiter is taken as linear there (it is below its level).
This is arithmetic on the graph, not a CamillaDSP run and not a measurement.
"""
import cmath
import copy
import json
import math
import random
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from garage_audio import audio_config, audio_public, calibration_lifecycle, dsp_model, measurement, profile
from garage_audio.audio_config import (ALIGNMENT_LIMITS, BIAMP_CROSSOVER_LIMITS, CROSSOVER_LIMITS, DEFAULT,
                                       DEFAULT_PROTECTION, EQ_LIMITS, Configurations, compile_graph, output_roles,
                                       routed_outputs, validate_spec)
from garage_audio.audio_container import Worker, line_graph
from garage_audio.audio_device import LIMITER, LIMITER_DB, hardware_graph, with_limiter
from garage_audio.measurement_jobs import JobFailure

RATE = 48000
HUGE = 10 ** 400  # valid JSON, beyond the float range
CUT = {'freq': 100, 'q': 2, 'gain': -6}


def roles_spec(layout, **extra):
    roles = audio_config.LAYOUTS[layout]
    return {'schema': 2, 'layout': layout, 'headroom_db': -6,
            'outputs': {role: 3 + index for index, role in enumerate(roles)}, **extra}


STEREO = roles_spec('2.0')
ONE_SUB = roles_spec('2.1')
TWO_SUBS = roles_spec('2.2')
STEREO_SUBS = roles_spec('2.2', sub_feed='stereo')
LR4 = roles_spec('bi-amp', crossover={'tweeter_highpass_hz': 2000})
BW2 = roles_spec('bi-amp', crossover={'tweeter_highpass_hz': 2000, 'type': 'BW2'})
BW4 = roles_spec('bi-amp', crossover={'tweeter_highpass_hz': 2000, 'type': 'BW4'})
TOPOLOGIES = {'2.0': STEREO, '2.1': ONE_SUB, '2.2 mono': TWO_SUBS, '2.2 stereo': STEREO_SUBS,
              'bi-amp LR4': LR4, 'bi-amp BW2': BW2, 'bi-amp BW4': BW4}
LEGACY_STEREO = dict(DEFAULT)
LEGACY_SUB = dict(DEFAULT, layout='powered-sub-2.1', sub=5)
# No subsonic high-pass: the crossover alone.
BARE = dict(DEFAULT_PROTECTION, sub_highpass_hz=None)


def at(trim=0, delay=0, **extra):
    return {'trim_db': trim, 'delay_ms': delay, **extra}


def everything(spec):
    """``spec`` with a different trim, delay and filter on every speaker."""
    roles = list(spec['outputs'])
    return dict(copy.deepcopy(spec),
                alignment={role: at(-1 - i, .5 + i, **({'invert': True} if role.startswith('sub_') else {}))
                           for i, role in enumerate(roles)},
                correction={role: [dict(CUT, freq=60 + 10 * i)] for i, role in enumerate(roles)})


def chain(graph, output):
    """Filter names on one physical output (1-based) after the mixer, in pipeline order."""
    after = graph['pipeline'][graph['pipeline'].index({'type': 'Mixer', 'name': 'route'}) + 1:]
    return [name for step in after if output - 1 in step['channels'] for name in step['names']]


def biquad(parameters, freq):
    w0 = 2 * math.pi * parameters['freq'] / RATE
    cos, alpha = math.cos(w0), math.sin(w0) / (2 * parameters['q'])
    if parameters['type'] == 'Peaking':
        a = 10 ** (parameters['gain'] / 40)
        b, den = (1 + alpha * a, -2 * cos, 1 - alpha * a), (1 + alpha / a, -2 * cos, 1 - alpha / a)
    else:
        sign = {'Lowpass': -1, 'Highpass': 1}[parameters['type']]
        b = ((1 + sign * cos) / 2, -sign * (1 + sign * cos), (1 + sign * cos) / 2)
        den = (1 + alpha, -2 * cos, 1 - alpha)
    z = cmath.exp(-2j * math.pi * freq / RATE)
    return (b[0] + b[1] * z + b[2] * z * z) / (den[0] + den[1] * z + den[2] * z * z)


def transfer(item, freq):
    kind, parameters = item['type'], item['parameters']
    if kind == 'Gain': return 10 ** (parameters['gain'] / 20) * (-1 if parameters.get('inverted') else 1)
    if kind == 'Delay':
        assert parameters['unit'] == 'ms'
        return cmath.exp(-2j * math.pi * freq * parameters['delay'] / 1000)
    if kind == 'Biquad': return biquad(parameters, freq)
    assert kind == 'Limiter', kind
    return 1


def response(graph, freq, left=1, right=1):
    """{physical output: complex level} for a tone of ``left`` and ``right`` at the two inputs."""
    signal = [left, right]
    for step in graph['pipeline']:
        if step['type'] == 'Mixer':
            mixer = graph['mixers'][step['name']]
            assert mixer['channels']['in'] == len(signal)
            out = [0] * mixer['channels']['out']
            for row in mixer['mapping']:
                out[row['dest']] = sum(signal[s['channel']] * 10 ** (s['gain'] / 20) for s in row['sources'])
            signal = out
        else:
            for channel in step['channels']:
                for name in step['names']: signal[channel] *= transfer(graph['filters'][name], freq)
    return {index + 1: value for index, value in enumerate(signal)}


def db(value):
    return 20 * math.log10(max(abs(value), 1e-12))


class Base(unittest.TestCase):
    def compiled(self, spec, protection=DEFAULT_PROTECTION):
        """Compile and check what holds for every topology."""
        before = copy.deepcopy((spec, protection))
        graph = compile_graph(spec, '/unused', protection)
        self.assertEqual((spec, protection), before)
        json.dumps(graph, allow_nan=False)
        routed = routed_outputs(validate_spec(spec))
        self.assertEqual(graph['pipeline'][:2], [{'type': 'Filter', 'channels': [0, 1], 'names': ['headroom']},
                                                 {'type': 'Mixer', 'name': 'route'}])
        self.assertEqual(graph['mixers']['route']['channels'], {'in': 2, 'out': 12})
        self.assertEqual([row['dest'] + 1 for row in graph['mixers']['route']['mapping']], routed)
        self.assertEqual(graph['pipeline'][-1], {'type': 'Filter', 'names': [LIMITER], 'channels': [n - 1 for n in routed]})
        for number in range(1, 13):
            names = chain(graph, number)
            self.assertEqual((names.count(LIMITER), names[-1:]), (1, [LIMITER]) if number in routed else (0, []))
        used = {name for step in graph['pipeline'] for name in step.get('names', [])}
        self.assertEqual(used, set(graph['filters']))  # nothing dangling, nothing undefined
        for item in graph['filters'].values(): self.assertLessEqual(item['parameters'].get('gain', 0), 0)
        for freq in (10, 80, 1000, 2000, 12000):
            for left, right in ((1, 1), (1, 0), (0, 1), (1, -1)):
                levels = response(graph, freq, left, right)
                for number, value in levels.items():
                    if number not in routed: self.assertEqual(value, 0)
                    self.assertLessEqual(db(value), spec['headroom_db'] + 1e-6)
        return graph

    def level(self, graph, output, freq, expected, places=2, **inputs):
        self.assertAlmostEqual(db(response(graph, freq, **inputs)[output]), expected, places=places)

    def refused(self, spec, text=''):
        with self.assertRaisesRegex(ValueError, text): validate_spec(spec)
        with self.assertRaises(ValueError): compile_graph(spec, '/unused')


class Graphs(Base):
    def test_every_topology_plain_and_with_everything_set(self):
        for name, spec in TOPOLOGIES.items():
            for value in (spec, everything(spec)):
                for protection in (DEFAULT_PROTECTION, BARE, dict(DEFAULT_PROTECTION, mains_highpass_hz=60, limiter_db=-3,
                                                                  soft_clip=True)):
                    with self.subTest(topology=name, protection=protection):
                        graph = self.compiled(value, protection)
                        self.assertEqual(graph['filters'][LIMITER], {'type': 'Limiter', 'parameters': {
                            'clip_limit': protection['limiter_db'], 'soft_clip': protection['soft_clip']}})

    def test_filter_order_on_every_speaker(self):
        """Crossover, protection, trim, delay, correction, limiter."""
        crossover = {'2.0': {}, '2.1': {'main': ['hp', 'hp'], 'sub': ['lp', 'lp']}, '2.2': {'main': ['hp', 'hp'], 'sub': ['lp', 'lp']}}
        protection = dict(DEFAULT_PROTECTION, mains_highpass_hz=60)
        protective = {'main': ['protect_main_hp'], 'low': ['protect_main_hp'], 'sub': ['protect_sub_hp'], 'high': []}
        for name, spec in TOPOLOGIES.items():
            sections = range(1 if name.endswith('BW2') else 2)
            bands = crossover.get(spec['layout'], {'high': [f'tweeter_hp_{i}' for i in sections],
                                                   'low': [f'woofer_lp_{i}' for i in sections]})
            graph = self.compiled(everything(spec), protection)
            for role, output in spec['outputs'].items():
                band = role.split('_')[0]
                with self.subTest(topology=name, role=role):
                    self.assertEqual(chain(graph, output), [*bands.get(band, []), *protective[band], role + '_trim',
                                                            role + '_delay', role + '_correction_0', LIMITER])

    def test_unrouted_outputs_are_silent_wherever_the_speakers_are(self):
        for spec in TOPOLOGIES.values():
            outputs = dict(zip(spec['outputs'], (12, 1, 7, 9)))
            graph = self.compiled(dict(spec, outputs=outputs))
            silent = {number for number, value in response(graph, 1900).items() if value == 0}
            self.assertEqual(silent, set(range(1, 13)) - set(outputs.values()))

    def test_without_the_limiter_no_topology_reaches_a_device(self):
        for name, spec in TOPOLOGIES.items():
            outputs = routed_outputs(spec)
            with self.subTest(name):
                hardware_graph(self.compiled(spec), 'hw:CARD=UMC1820,DEV=0', outputs)
                for damage in (lambda g: g['pipeline'].pop(), lambda g: g['pipeline'][-1]['channels'].pop(),
                               lambda g: g['pipeline'].append({'type': 'Filter', 'names': ['headroom'], 'channels': [2]}),
                               lambda g: g['filters'][LIMITER]['parameters'].update(clip_limit=0)):
                    graph = compile_graph(spec, '/unused')
                    damage(graph)
                    with self.assertRaisesRegex(PermissionError, 'speaker protection missing'):
                        hardware_graph(graph, 'hw:CARD=UMC1820,DEV=0', outputs)


class StereoAndSubs(Base):
    def test_2_0_is_full_range_and_needs_no_sub(self):
        graph = self.compiled(STEREO)
        self.assertEqual((chain(graph, 3), chain(graph, 4)), ([LIMITER], [LIMITER]))
        for freq in (20, 80, 1000, 20000):
            self.level(graph, 3, freq, -6, left=1, right=0)
            self.level(graph, 4, freq, -6, left=0, right=1)
        self.assertEqual(response(graph, 1000, 1, 0)[4], 0)  # no crosstalk
        for key, value in (('crossover_hz', 80), ('sub_feed', 'mono'), ('crossover', {'mains_highpass_hz': 80, 'sub_lowpass_hz': 80}),
                           ('alignment', {'sub_1': at()}), ('correction', {'sub_1': [CUT]})):
            with self.subTest(key): self.refused(dict(STEREO, **{key: value}))

    def test_2_1_and_2_2_crossover_is_lr4(self):
        for spec in (ONE_SUB, TWO_SUBS):
            graph = self.compiled(dict(spec, crossover_hz=100), BARE)
            self.level(graph, 3, 100, -12.02)  # -6 headroom, -6.02 at the corner of an LR4
            self.level(graph, 5, 100, -12.02)
            for freq in (30, 60, 100, 150, 400):
                levels = response(graph, freq)
                self.assertAlmostEqual(db(levels[3] + levels[5]), -6, places=4)  # the two sides sum flat
            slope = db(response(graph, 12.5)[3]) - db(response(graph, 6.25)[3])
            self.assertAlmostEqual(slope, 24, delta=.1)
        default = self.compiled(ONE_SUB)['filters']
        self.assertEqual((default['hp']['parameters']['freq'], default['lp']['parameters']['freq']), (80, 80))
        split = self.compiled(dict(ONE_SUB, crossover_hz=100, crossover={'mains_highpass_hz': 90, 'sub_lowpass_hz': 70}))['filters']
        self.assertEqual((split['hp']['parameters']['freq'], split['lp']['parameters']['freq']), (90, 70))

    def test_sub_feeds(self):
        for spec, subs in ((ONE_SUB, [5]), (TWO_SUBS, [5, 6]), (dict(TWO_SUBS, sub_feed='mono'), [5, 6])):
            graph = self.compiled(spec, BARE)
            for sub in subs:
                self.level(graph, sub, 5, -6)  # the same signal on both sides: full level, not +6
                self.level(graph, sub, 5, -12.02, left=1, right=0)
                self.level(graph, sub, 5, -12.02, left=0, right=1)
                self.assertEqual(response(graph, 5, 1, -1)[sub], 0)
        graph = self.compiled(STEREO_SUBS, BARE)
        for sub, own, other in ((5, (1, 0), (0, 1)), (6, (0, 1), (1, 0))):
            self.level(graph, sub, 5, -6, left=own[0], right=own[1])
            self.assertEqual(response(graph, 5, *other)[sub], 0)

    def test_each_sub_has_its_own_trim_delay_eq_and_polarity(self):
        plain = response(self.compiled(TWO_SUBS), 100)
        spec = dict(TWO_SUBS, alignment={'sub_1': at(-3, 2, invert=True), 'sub_2': at(-5, 0, invert=False)},
                    correction={'sub_2': [CUT]})
        found = response(self.compiled(spec), 100)
        phase = cmath.exp(-2j * math.pi * 100 * .002)
        self.assertAlmostEqual(found[5] / plain[5], -10 ** (-3 / 20) * phase)
        self.assertAlmostEqual(found[6] / plain[6], 10 ** (-11 / 20))
        self.assertEqual((found[3], found[4]), (plain[3], plain[4]))

    def test_subsonic_and_mains_protection(self):
        graph = self.compiled(TWO_SUBS)
        for sub in (5, 6): self.level(graph, sub, 20, -6 - 3.01, places=1)
        graph = self.compiled(STEREO, dict(DEFAULT_PROTECTION, mains_highpass_hz=60))
        for main in (3, 4): self.level(graph, main, 60, -9.01)


class RoomCorrection(Base):
    def test_a_correction_only_adds_its_own_filters(self):
        """Crossover, tweeter high-pass, protection, alignment and limiter are the same with and without it."""
        protection = dict(DEFAULT_PROTECTION, mains_highpass_hz=30)
        for name, base in (*TOPOLOGIES.items(), ('legacy 2.0', LEGACY_STEREO), ('legacy 2.1', LEGACY_SUB)):
            plain = everything(base) if 'outputs' in base else dict(base)
            plain.pop('correction', None)
            spec, corrected = plain, set()
            for channel in ('left', 'right', 'sub'):
                if not dsp_model.speakers(plain, channel): continue
                result = dsp_model.peq_to_worker_spec(channel, [CUT, dict(CUT, freq=50)], spec, protection)
                self.assertTrue(result['ok'], result)
                spec = result['spec']
                corrected.update(dsp_model.speakers(plain, channel))
            with self.subTest(name):
                self.assertEqual(corrected, set(output_roles(plain)))  # every speaker has a channel
                self.assertEqual({k: v for k, v in spec.items() if k != 'correction'}, validate_spec(plain))
                without, graph = self.compiled(plain, protection), self.compiled(spec, protection)
                added = {key for key in graph['filters'] if '_correction_' in key}
                self.assertEqual(len(added), 2 * len(corrected))
                self.assertEqual({k: v for k, v in graph['filters'].items() if k not in added}, without['filters'])
                self.assertEqual([s for s in graph['pipeline'] if not added & set(s.get('names', []))], without['pipeline'])
                self.assertEqual({k: v for k, v in graph.items() if k not in ('filters', 'pipeline')},
                                 {k: v for k, v in without.items() if k not in ('filters', 'pipeline')})
                for key in added:
                    parameters = graph['filters'][key]['parameters']
                    self.assertEqual(parameters['type'], 'Peaking')
                    self.assertLessEqual(parameters['gain'], 0)
                for output in routed_outputs(plain):  # after everything else, before the limiter
                    names = chain(graph, output)
                    self.assertEqual([key in added for key in names[-3:]], [True, True, False])


class BiAmp(Base):
    def test_routing(self):
        for spec in (LR4, BW2, BW4):
            graph = self.compiled(spec)
            for output, side in ((3, (1, 0)), (4, (0, 1)), (5, (1, 0)), (6, (0, 1))):
                self.assertGreater(abs(response(graph, 2000, *side)[output]), .1)
                self.assertEqual(response(graph, 2000, *side[::-1])[output], 0)

    def test_crossover_shapes(self):
        for spec, corner, order in ((LR4, -6.02, 4), (BW2, -3.01, 2), (BW4, -3.01, 4)):
            graph = self.compiled(spec)
            with self.subTest(spec['crossover'].get('type', 'default')):
                for output in (3, 4, 5, 6): self.level(graph, output, 2000, -6 + corner)
                for freq in (100, 900, 2000, 3000, 9000):
                    levels = {number: value / 10 ** (-6 / 20) for number, value in response(graph, freq).items()}
                    if spec is LR4: self.assertAlmostEqual(abs(levels[3] + levels[5]), 1)
                    else: self.assertAlmostEqual(abs(levels[3]) ** 2 + abs(levels[5]) ** 2, 1)
                # Low frequencies are what destroys a tweeter.
                self.assertAlmostEqual(db(response(graph, 100)[3]) - db(response(graph, 50)[3]), 6.02 * order, delta=.1)
                self.assertLess(db(response(graph, 100)[3]), -6 - 50)
        self.assertLess(abs(response(self.compiled(BW2), 2000)[3] + response(self.compiled(BW2), 2000)[5]), 1e-9)  # documented null

    def test_corners(self):
        graph = self.compiled(dict(LR4, crossover={'tweeter_highpass_hz': 3000, 'woofer_lowpass_hz': 1500, 'type': 'BW4'}))
        self.level(graph, 3, 3000, -9.01)
        self.level(graph, 5, 1500, -9.01)
        low, high = BIAMP_CROSSOVER_LIMITS['tweeter_highpass_hz']
        for corner in (low, high): self.compiled(dict(LR4, crossover={'tweeter_highpass_hz': corner}))
        for corner in (low - 1, high + 1, 0, -2000, None, True, '2000', float('nan'), float('inf'), HUGE):
            with self.subTest(corner=corner): self.refused(dict(LR4, crossover={'tweeter_highpass_hz': corner}))
        for corner in (399, 8001, None):
            with self.subTest(woofer=corner):
                self.refused(dict(LR4, crossover={'tweeter_highpass_hz': 2000, 'woofer_lowpass_hz': corner}))
        for kind in ('LR2', 'lr4', None, 4): self.refused(dict(LR4, crossover={'tweeter_highpass_hz': 2000, 'type': kind}))

    def test_the_tweeter_high_pass_is_mandatory_and_the_policy_floor_binds(self):
        without = {key: value for key, value in LR4.items() if key != 'crossover'}
        self.refused(without, 'tweeter high-pass')
        for crossover in ({}, {'type': 'LR4'}, {'woofer_lowpass_hz': 2000}): self.refused(dict(LR4, crossover=crossover), 'tweeter high-pass')
        for spec in (LR4, BW2, BW4):
            self.compiled(spec, dict(DEFAULT_PROTECTION, tweeter_highpass_hz=2000))
            with self.assertRaisesRegex(ValueError, 'policy floor'):
                compile_graph(spec, '/unused', dict(DEFAULT_PROTECTION, tweeter_highpass_hz=2001))
        for floor in (799, 0, None, HUGE):  # a policy cannot lower or remove it
            with self.subTest(floor=floor), self.assertRaises(ValueError):
                compile_graph(LR4, '/unused', dict(DEFAULT_PROTECTION, tweeter_highpass_hz=floor))

    def test_each_way_is_aligned_alone(self):
        for role, output in LR4['outputs'].items():
            plain = response(self.compiled(LR4), 1500)
            found = response(self.compiled(dict(LR4, alignment={role: at(-4, .25)})), 1500)
            for number in range(3, 7):
                expected = 10 ** (-4 / 20) * cmath.exp(-2j * math.pi * 1500 * .00025) if number == output else 1
                self.assertAlmostEqual(found[number] / plain[number], expected)
            self.refused(dict(LR4, alignment={role: at(invert=True)}), 'invalid alignment')


class Limits(Base):
    def test_the_limits_themselves(self):
        """Written out: the other tests read these tables, so they would follow a loosened one."""
        self.assertEqual(ALIGNMENT_LIMITS, {'trim_db': (-24, 0), 'delay_ms': (0, 20)})
        self.assertEqual(EQ_LIMITS, {'max_filters': 6, 'gain': (-12, 0), 'q': (.5, 10), 'freq': (20, 1000), 'sub_freq_max': 300})
        self.assertEqual(CROSSOVER_LIMITS, {'mains_highpass_hz': (40, 160), 'sub_lowpass_hz': (40, 200)})
        self.assertEqual(BIAMP_CROSSOVER_LIMITS, {'tweeter_highpass_hz': (800, 8000), 'woofer_lowpass_hz': (400, 8000)})
        self.assertEqual(LIMITER_DB, (-12, -.1))

    def test_trim_delay_and_eq_limits_on_every_speaker(self):
        eq = {'freq': 100, 'q': 1, 'gain': -1}
        for name, spec in TOPOLOGIES.items():
            for role in spec['outputs']:
                highest = EQ_LIMITS['sub_freq_max'] if role.startswith('sub_') else EQ_LIMITS['freq'][1]
                ranges = {**{key: ('alignment', limits) for key, limits in ALIGNMENT_LIMITS.items()},
                          'gain': ('correction', EQ_LIMITS['gain']), 'q': ('correction', EQ_LIMITS['q']),
                          'freq': ('correction', (EQ_LIMITS['freq'][0], highest))}
                for key, (section, (low, high)) in ranges.items():
                    def value(number):
                        return dict(spec, **{section: {role: dict(at(), **{key: number}) if section == 'alignment'
                                                       else [dict(eq, **{key: number})]}})
                    with self.subTest(topology=name, role=role, key=key):
                        for number in (low, high): validate_spec(value(number))
                        for number in (low - .01, high + .01, None, True, '1', float('nan'), -float('inf'), HUGE, -HUGE):
                            self.refused(value(number))
                with self.subTest(topology=name, role=role):
                    validate_spec(dict(spec, correction={role: [eq] * EQ_LIMITS['max_filters']}))
                    self.refused(dict(spec, correction={role: [eq] * (EQ_LIMITS['max_filters'] + 1)}), 'maximum 6')
                    self.refused(dict(spec, alignment={role: {'trim_db': 0}}))
                    self.refused(dict(spec, alignment={role: at(gain=1)}))

    def test_headroom_outputs_and_keys(self):
        for name, spec in TOPOLOGIES.items():
            with self.subTest(name):
                for headroom in (-6, -60): self.compiled(dict(spec, headroom_db=headroom))
                for headroom in (-5.99, 0, 6, -60.1, None, True, float('nan'), HUGE, -HUGE): self.refused(dict(spec, headroom_db=headroom))
                roles = list(spec['outputs'])
                for number in (0, 13, -1, 3.0, True, None, '3', HUGE, spec['outputs'][roles[0]]):
                    self.refused(dict(spec, outputs=dict(spec['outputs'], **{roles[-1]: number})))
                for role in roles: self.refused(dict(spec, outputs={r: n for r, n in spec['outputs'].items() if r != role}))
                for extra in ({'mains_delay_ms': 1}, {'mains_alignment': {}}, {'sub_alignment': {}}, {'bypass': True},
                              {'limiter': False}, {'schema': 3}): self.refused(dict(spec, **extra))

    def test_sub_crossover_limits(self):
        good = {key: limits[0] for key, limits in CROSSOVER_LIMITS.items()}
        for spec in (ONE_SUB, TWO_SUBS, STEREO_SUBS, LEGACY_SUB):
            for key, (low, high) in CROSSOVER_LIMITS.items():
                for number in (low, high): validate_spec(dict(spec, crossover=dict(good, **{key: number})))
                for number in (low - 1, high + 1, None, True, HUGE): self.refused(dict(spec, crossover=dict(good, **{key: number})), 'crossover')
            for number in (40, 160): validate_spec(dict(spec, crossover_hz=number))
            for number in (39, 161, None, True, HUGE): self.refused(dict(spec, crossover_hz=number))
            self.refused(dict(spec, crossover={'mains_highpass_hz': 80}), 'crossover')
        self.refused(dict(ONE_SUB, sub_feed='stereo'), 'sub feed')
        self.refused(dict(TWO_SUBS, sub_feed='both'), 'sub feed')

    def test_the_limiter_has_no_off(self):
        for spec in TOPOLOGIES.values():
            for level in LIMITER_DB: self.compiled(spec, dict(DEFAULT_PROTECTION, limiter_db=level))
            for level in (None, False, 0, -12.1, float('nan'), HUGE):
                with self.subTest(level=level), self.assertRaises(ValueError):
                    compile_graph(spec, '/unused', dict(DEFAULT_PROTECTION, limiter_db=level))
            with self.assertRaises(ValueError):
                compile_graph(spec, '/unused', {k: v for k, v in DEFAULT_PROTECTION.items() if k != 'limiter_db'})


class Legacy(Base):
    def test_graphs_are_exactly_the_old_ones(self):
        expected = with_limiter(line_graph('/unused'), -1.0, False)
        expected['title'] = 'Garage declarative stereo'
        self.assertEqual(self.compiled(LEGACY_STEREO), expected)
        q = math.sqrt(.5)
        expected = line_graph('/unused')
        expected['title'] = 'Garage declarative powered-sub-2.1'
        expected['mixers']['route']['mapping'].append(
            {'dest': 4, 'sources': [{'channel': 0, 'gain': -6.020599913279624}, {'channel': 1, 'gain': -6.020599913279624}]})
        expected['filters'].update({name: {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q}} for name, kind, freq in
                                    (('hp', 'Highpass', 80), ('lp', 'Lowpass', 80), ('protect_sub_hp', 'Highpass', 20.0))})
        expected['pipeline'] += [{'type': 'Filter', 'channels': channels, 'names': names} for channels, names in
                                 (([2, 3], ['hp', 'hp']), ([4], ['lp', 'lp']), ([4], ['protect_sub_hp']))]
        self.assertEqual(self.compiled(LEGACY_SUB), with_limiter(expected, -1.0, False))

    def test_both_forms_of_a_configuration_do_the_same(self):
        filters = {'left': [CUT], 'right': [], 'sub': [dict(CUT, freq=50)]}
        pairs = (
            (dict(LEGACY_STEREO, mains_alignment={'left': at(-2, 1), 'right': at(-1, 0)}, correction=dict(filters, sub=[])),
             dict(STEREO, alignment={'left': at(-2, 1), 'right': at(-1, 0)}, correction={'left': [CUT]})),
            (dict(LEGACY_SUB, mains_delay_ms=1.5, sub_alignment=at(-3, .5, invert=True), correction=filters),
             dict(ONE_SUB, alignment={'left': at(0, 1.5), 'right': at(0, 1.5), 'sub': at(-3, .5, invert=True)}, correction=filters)))
        for legacy, roles in pairs:
            self.assertEqual(validate_spec(legacy), legacy)
            old, new = self.compiled(legacy), self.compiled(roles)
            for freq in (20, 50, 80, 100, 5000):
                before, after = response(old, freq, 1, .5), response(new, freq, 1, .5)
                for number in before: self.assertAlmostEqual(before[number], after[number])

    def test_mains_alignment_and_mains_delay_exclude_each_other(self):
        both = {'left': at(-1, 1), 'right': at()}
        for delay in (0, 2):
            self.refused(dict(LEGACY_SUB, mains_alignment=both, mains_delay_ms=delay), 'mutually exclusive')
        for number in (0, 20): validate_spec(dict(LEGACY_SUB, mains_delay_ms=number))
        for number in (-.1, 20.1, None, True, HUGE): self.refused(dict(LEGACY_SUB, mains_delay_ms=number), 'mains delay')
        self.refused(dict(LEGACY_STEREO, mains_delay_ms=1), 'routed sub')


class Profiles(Base):
    BASES = {'2.0 legacy': LEGACY_STEREO, '2.1 legacy': LEGACY_SUB, **TOPOLOGIES}

    def saved(self, with_sub, **channels):
        value = copy.deepcopy(profile.DEFAULT)
        value['channels']['sub']['mute'] = not with_sub
        for name, fields in channels.items(): value['channels'][name].update(fields)
        return value

    def test_round_trip_through_every_topology(self):
        """Every value of the profile is found again in the configuration, and the graph plays it."""
        wanted = {'left': {'gain': -1, 'delay_ms': 3, 'peq': [CUT]}, 'right': {'gain': -2, 'delay_ms': 2.5, 'peq': []},
                  'sub': {'gain': -3, 'delay_ms': 0, 'invert': True, 'peq': [dict(CUT, freq=45)]}}
        for name, base in self.BASES.items():
            base = validate_spec(base)
            with_sub = bool(dsp_model.speakers(base, 'sub'))
            channels = ('left', 'right', 'sub')[:3 if with_sub else 2]
            value = self.saved(with_sub, **{channel: wanted[channel] for channel in channels})
            profile.validate(value)
            untouched = copy.deepcopy((value, base))
            with self.subTest(name):
                result = profile.to_worker_spec(value, base)
                self.assertTrue(result['ok'], result['incompatibilities'])
                self.assertEqual((value, base), untouched)
                json.dumps(result, allow_nan=False)
                spec = result['spec']
                self.assertEqual(output_roles(spec), output_roles(base))
                self.assertEqual(profile.to_worker_spec(value, spec)['diff'], {})
                alignment = dsp_model.alignment_of(spec)
                plain, found = response(self.compiled(base), 45), response(self.compiled(spec), 45)
                for channel in channels:
                    fields = wanted[channel]
                    for role in dsp_model.speakers(spec, channel):
                        self.assertEqual((alignment[role]['trim_db'], alignment[role]['delay_ms']), (fields['gain'], fields['delay_ms']))
                        expected = 10 ** (fields['gain'] / 20) * cmath.exp(-2j * math.pi * 45 * fields['delay_ms'] / 1000)
                        if fields.get('invert'): expected = -expected
                        for item in fields['peq']: expected *= biquad(dict(item, type='Peaking'), 45)
                        output = output_roles(spec)[role]
                        self.assertAlmostEqual(found[output] / plain[output], expected)

    def test_what_does_not_fit_is_reported_by_field(self):
        cases = (({'gain': -25}, 'trim_db', -25), ({'gain': 1}, 'gain', 1), ({'delay_ms': 21}, 'delay_ms', 21),
                 ({'delay_ms': -1}, 'delay_ms', -1), ({'mute': True}, 'mute', True), ({'invert': True}, 'invert', True),
                 ({'peq': [dict(CUT, gain=3)]}, 'gain', 3), ({'peq': [dict(CUT, gain=-13)]}, 'gain', -13),
                 ({'peq': [dict(CUT, freq=1001)]}, 'freq', 1001), ({'peq': [dict(CUT, q=11)]}, 'q', 11),
                 ({'peq': [CUT] * 7}, 'filters', 7), ({'gain': HUGE}, 'gain', HUGE), ({'delay_ms': HUGE}, 'delay_ms', HUGE),
                 ({'peq': [dict(CUT, freq=HUGE)]}, 'freq', HUGE))
        for name, base in self.BASES.items():
            with_sub = bool(dsp_model.speakers(validate_spec(base), 'sub'))
            for fields, field, value in cases:
                with self.subTest(base=name, fields=str(fields)[:60]):
                    result = profile.to_worker_spec(self.saved(with_sub, left=fields), base)
                    self.assertEqual((result['ok'], result['spec']), (False, None))
                    self.assertIn((field, value), [(p['field'], p['value']) for p in result['incompatibilities']])
                    self.assertTrue(all(p['reason'] and p['code'] for p in result['incompatibilities']))
                    json.dumps(result, allow_nan=False)
            mismatch = profile.to_worker_spec(self.saved(not with_sub), base)
            self.assertFalse(mismatch['ok'], name)
            self.assertEqual({p['channel'] for p in mismatch['incompatibilities']}, {'sub'})


class SavedState(unittest.TestCase):
    """FILE mode, the only one that runs four-speaker topologies today: accept, restart, play the same graph."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.worker = Worker(holder.name, Path(holder.name) / 'evidence')
        self.addCleanup(self.worker.halt, 'test_exit')
        self.worker.closed.set()

    def test_every_topology_is_accepted_and_survives_a_restart(self):
        store = self.worker.configurations
        for name, base in (*TOPOLOGIES.items(), ('legacy 2.1', LEGACY_SUB)):
            spec = everything(base) if 'outputs' in base else base
            with self.subTest(name):
                args = {'proposal_id': store.execute('audio.config.propose', {'configuration': spec})['proposal_id']}
                with patch('garage_audio.audio_config.subprocess.run',
                           return_value=subprocess.CompletedProcess([], 0, b'', b'')) as check:
                    store.execute('audio.config.validate', args)
                checked = json.loads(Path(check.call_args.args[0][-1]).read_text())
                self.assertEqual(checked['pipeline'][-1]['names'], [LIMITER])
                store.execute('audio.config.apply', args)
                self.assertEqual(self.worker.status()['outputs'], routed_outputs(spec))
                restarted = Configurations(self.worker)
                self.assertIsNone(restarted.reset_reason)
                self.assertEqual(restarted.state, store.state)
                self.assertEqual(compile_graph(restarted.state['configuration'], '/unused'), compile_graph(spec, '/unused'))


class Refused(Exception):
    """The worker answered with a refusal; nothing changed."""


class LostReply(Exception):
    """The worker did the work, but its answer never arrived."""


class CorrectionJournal(unittest.TestCase):
    """The room-correction journal against the real configuration store, with refusals, lost replies and resets."""
    SID = 'a' * 32
    COMMITS = ('audio.config.apply', 'audio.config.apply_direct', 'audio.config.rollback')

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root, self.count, self.fault, self.commits = Path(holder.name), 0, None, []
        for target in (patch.object(audio_public, 'request', side_effect=self.request),
                       patch.object(audio_config.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, b'', b''))):
            target.start()
            self.addCleanup(target.stop)
        self.reset_worker()
        self.session = {'id': self.SID, 'state': 'proposed', 'plan': {}, 'files': [], 'analysis': {}, 'proposal': {
            'analysis_revision': measurement.ANALYSIS_REVISION, 'source': 'synthetic', 'channels': {'left': {'peq': [CUT]}}}}
        self.saves = 0

    # The parts of Application that the module uses.
    def read(self, collection, identifier):
        return copy.deepcopy(self.session)

    def save(self, collection, session):
        self.session, self.saves = copy.deepcopy(session), self.saves + 1

    def session_view(self, session):
        return session

    def reset_worker(self):
        """A worker whose saved state was set aside: the default configuration at revision 0."""
        self.count += 1
        worker = Worker(self.root / str(self.count), self.root / f'{self.count}-evidence')
        worker.closed.set()
        self.addCleanup(worker.halt, 'test_exit')
        self.store = worker.configurations

    def request(self, operation, args=None):
        commit = operation in self.COMMITS
        if commit and self.fault == 'refuse':
            raise Refused(operation)
        # FILE mode has no direct operation; the journal does not depend on the difference.
        result = self.store.execute({'audio.config.apply_direct': 'audio.config.apply'}.get(operation, operation), args or {})
        if commit:
            self.commits.append((self.count, args['proposal_id']))
            if self.fault == 'lose':
                raise LostReply(operation)
        return result

    def op(self, name, fault=None):
        self.fault = fault
        try:
            return calibration_lifecycle.execute('calibration.correction.' + name, {'id': self.SID}, self)
        finally:
            self.fault = None

    def refused(self, name, code):
        revision = self.store.state['revision']
        with self.assertRaises(JobFailure) as caught:
            self.op(name)
        self.assertEqual((caught.exception.code, self.store.state['revision']), (code, revision))

    def shown(self):
        saves, state = self.saves, self.op('get')['transaction']['state']
        self.assertEqual(self.saves, saves)  # a read never writes the journal
        return state

    def other(self, **change):
        """Another client applies its own configuration, without a correction."""
        spec = {k: v for k, v in self.store.state['configuration'].items() if k != 'correction'}
        identity = {'proposal_id': self.store.propose(dict(spec, **change))['proposal_id']}
        self.store.execute('audio.config.validate', identity)
        self.store.execute('audio.config.apply', identity)

    def test_a_refused_apply_can_be_repeated(self):
        for steps in (('apply_direct',), ('prepare', 'apply')):
            with self.subTest(steps):
                self.session.pop('correction_transaction', None)
                for step in steps[:-1]:
                    self.op(step)
                with self.assertRaises(Refused):
                    self.op(steps[-1], 'refuse')
                self.assertEqual(self.session['correction_transaction']['state'], 'apply_requested')
                self.assertEqual(self.shown(), 'prepared')
                self.refused('rollback', 'correction_not_applied')
                self.assertEqual(self.op(steps[-1])['transaction']['state'], 'accepted_for_next_play')
                self.op('rollback')

    def test_an_apply_whose_reply_was_lost_is_rolled_back_not_repeated(self):
        before = copy.deepcopy(self.store.state['configuration'])
        with self.assertRaises(LostReply):
            self.op('apply_direct', 'lose')
        self.assertEqual(self.shown(), 'apply_requested')
        self.refused('apply', 'correction_stale')
        self.refused('apply_direct', 'transaction_active')
        self.assertEqual(self.op('rollback')['transaction']['state'], 'rolled_back')
        self.assertEqual((self.store.state['configuration'], len(self.commits)), (before, 2))

    def test_a_rollback_whose_reply_was_lost_is_finished(self):
        self.op('apply_direct')
        with self.assertRaises(LostReply):
            self.op('rollback', 'lose')
        self.assertEqual(self.shown(), 'rolled_back')
        revision = self.store.state['revision']
        self.assertEqual(self.op('rollback')['transaction']['rollback_revision'], revision)
        self.assertEqual(self.store.state['revision'], revision)  # nothing was applied twice
        self.assertEqual(self.op('apply_direct')['transaction']['state'], 'accepted_for_next_play')

    def test_a_revert_after_the_rollback_is_not_reported_as_rolled_back(self):
        self.op('apply_direct')
        self.op('rollback')
        self.store.execute('audio.config.revert', {'proposal_id': self.store.state['proposal_id']})
        self.assertTrue(self.store.state['configuration']['correction']['left'])
        self.assertEqual(self.shown(), 'superseded')
        self.refused('rollback', 'correction_stale')
        self.other()
        self.assertEqual(self.op('apply_direct')['transaction']['state'], 'accepted_for_next_play')

    def test_a_refused_rollback_can_be_repeated(self):
        self.op('apply_direct')
        with self.assertRaises(Refused):
            self.op('rollback', 'refuse')
        self.assertEqual(self.shown(), 'rollback_requested')
        self.refused('apply_direct', 'transaction_active')
        self.assertEqual(self.op('rollback')['transaction']['state'], 'rolled_back')

    def test_a_worker_reset_does_not_keep_the_journal_active(self):
        for others in range(3):  # 1: the new worker reaches the same revision with another configuration
            with self.subTest(others):
                self.reset_worker()
                self.op('apply_direct')
                self.reset_worker()
                for index in range(others):
                    self.other(headroom_db=-7 - index)
                self.assertEqual(self.shown(), 'superseded')
                self.refused('rollback', 'correction_stale')
                self.assertEqual(self.op('apply_direct')['transaction']['state'], 'accepted_for_next_play')

    def test_without_a_configuration_readback_nothing_is_concluded(self):
        self.op('apply_direct')
        rejected = audio_public.AudioFailure('audio_operation_rejected', 'rejected')
        with patch.object(audio_public, 'request', side_effect=[rejected, {'device_mode': 'file'}]):
            self.assertEqual(self.op('get')['transaction']['state'], 'accepted_for_next_play')

    def test_any_sequence_of_faults_can_be_recovered(self):
        for seed in range(60):
            rng, trace = random.Random(seed), []
            self.reset_worker()
            self.session.pop('correction_transaction', None)
            for _ in range(12):
                step = rng.choice(('prepare', 'apply', 'apply_direct', 'rollback', 'rollback', 'other', 'revert', 'reset'))
                fault = rng.choice((None, None, 'refuse', 'lose'))
                trace.append((step, fault))
                try:
                    if step == 'other':
                        self.other(headroom_db=rng.choice((-7, -8, -9)))
                    elif step == 'reset':
                        self.reset_worker()
                    elif step == 'revert':
                        self.store.execute('audio.config.revert', {'proposal_id': self.store.state.get('proposal_id') or 'b' * 32})
                    else:
                        self.op(step, fault)
                except (JobFailure, Refused, LostReply, ValueError, PermissionError):
                    pass
            # Afterwards: an active correction is undone by its journal, or by an operator who edits the filters.
            with self.subTest(seed=seed, trace=trace):
                try:
                    self.op('rollback')
                except (JobFailure, ValueError):  # ValueError: the worker has no previous configuration after a revert
                    self.other()
                self.assertFalse(any((self.store.state['configuration'].get('correction') or {}).values()))
                self.assertEqual(self.op('apply_direct')['transaction']['state'], 'accepted_for_next_play')
                self.assertEqual(self.op('rollback')['transaction']['state'], 'rolled_back')
        self.assertEqual(len(self.commits), len(set(self.commits)))  # no proposal was ever applied twice


if __name__ == '__main__':
    unittest.main()
