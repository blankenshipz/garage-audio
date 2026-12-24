"""Transfer functions, safety checks and comparison of CamillaDSP configurations, the command and the harness operations.

Standard library only, on temporary directories. No device, sound or network. The expected responses come from the
analog prototypes and the bilinear transform written here, not from the coefficients of the module.
"""
import cmath
import contextlib
import copy
import io
import itertools
import json
import math
import os
from pathlib import Path
import random
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import cli
from garage_audio import dsp_linter as dl
from garage_audio.agent_harness import OPERATION_SCHEMAS, SCHEMAS, AgentFailure, Store
from garage_audio.audio_config import DEFAULT, compile_graph
from garage_audio.ops_mcp.schema import check_schema

ROOT = Path(__file__).resolve().parents[1]
NAN, INF = math.nan, math.inf
HUGE = 10 ** 400  # an int that no float can hold
BAD_NUMBERS = (True, False, NAN, INF, -INF, HUGE, -HUGE, '900', [900], {})
RATE = 48000
FREQUENCIES = (20, 100, 440, 900, 1000, 1100, 5000, 12_000, 20_000)
ROOT2 = math.sqrt(0.5)
SUB = {**DEFAULT, 'layout': 'powered-sub-2.1', 'sub': 5}
BIAMP = {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6, 'crossover': {'tweeter_highpass_hz': 2000},
         'outputs': {'high_left': 3, 'high_right': 4, 'low_left': 5, 'low_right': 6}}


# ---- configurations ------------------------------------------------------------------------------
def biquad(kind, **parameters):
    return {'type': 'Biquad', 'parameters': {'type': kind, **parameters}}


def combo(kind, **parameters):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, **parameters}}


def gain(value, **parameters):
    return {'type': 'Gain', 'parameters': {'gain': value, **parameters}}


def delay(value, **parameters):
    return {'type': 'Delay', 'parameters': {'delay': value, **parameters}}


def limiter(clip=0.0):
    return {'type': 'Limiter', 'parameters': {'clip_limit': clip}}


def chain(*filters):
    """One channel through these filters, exactly as they are given."""
    named = {f'f{index}': spec for index, spec in enumerate(filters)}
    return {'devices': {'samplerate': RATE, 'capture': {'channels': 1}, 'playback': {'channels': 1}},
            'filters': named, 'pipeline': [{'type': 'Filter', 'channels': [0], 'names': list(named)}]}


def limited(*filters, clip=0.0):
    return chain(*filters, limiter(clip))


def mixed(inputs, outputs, labels=None):
    """A mixer with ``outputs`` as lists of (input, gain in dB) and a limiter behind each."""
    mixer = {'channels': {'in': inputs, 'out': len(outputs)}, 'mapping': [
        {'dest': dest, 'sources': [{'channel': number, 'gain': level} for number, level in sources]}
        for dest, sources in enumerate(outputs)]}
    if labels:
        mixer['labels'] = labels
    return {'devices': {'samplerate': RATE, 'capture': {'channels': inputs}, 'playback': {'channels': len(outputs)}},
            'filters': {'limit': limiter()}, 'mixers': {'mix': mixer},
            'pipeline': [{'type': 'Mixer', 'name': 'mix'},
                         {'type': 'Filter', 'channels': list(range(len(outputs))), 'names': ['limit']}]}


def highpass(freq, q=ROOT2):
    return biquad('Highpass', freq=freq, q=q)


def peaking(level, freq=1000, q=1):
    return biquad('Peaking', freq=freq, q=q, gain=level)


def statuses(report):
    return {check['name']: check['status'] for check in report['checks']}


# ---- independent responses -----------------------------------------------------------------------
def warped(freq, rate=RATE):
    """What the bilinear transform makes of a frequency."""
    return math.tan(math.pi * freq / rate)


def prototype(kind, freq, corner, q=ROOT2, level=0.0):
    """The analog filter with its corner at 1 rad/s, at the point the bilinear transform maps ``freq`` to."""
    s, a = 1j * warped(freq) / warped(corner), 10 ** (level / 40)
    w = math.sqrt(a) / q
    return {
        'Lowpass': lambda: 1 / (s * s + s / q + 1),
        'Highpass': lambda: s * s / (s * s + s / q + 1),
        'Bandpass': lambda: s / q / (s * s + s / q + 1),
        'Notch': lambda: (s * s + 1) / (s * s + s / q + 1),
        'Allpass': lambda: (s * s - s / q + 1) / (s * s + s / q + 1),
        'Peaking': lambda: (s * s + s * a / q + 1) / (s * s + s / (a * q) + 1),
        'Lowshelf': lambda: a * (s * s + w * s + a) / (a * s * s + w * s + 1),
        'Highshelf': lambda: a * (a * s * s + w * s + 1) / (s * s + w * s + a),
        'LowpassFO': lambda: 1 / (s + 1),
        'HighpassFO': lambda: s / (s + 1),
        'AllpassFO': lambda: (1 - s) / (1 + s),
        'LowshelfFO': lambda: a * (a + s) / (1 + a * s),
        'HighshelfFO': lambda: (1 + a * s) / (1 + s / a),
    }[kind]()


class Case(unittest.TestCase):
    def consistent(self, report):
        """What holds for every report with a verdict."""
        self.harmless(report)
        found = {check['status'] for check in report['checks']}
        self.assertLessEqual(found, {'pass', 'warn', 'fail', 'skipped'})
        worst = 'fail' if 'fail' in found else 'warn' if 'warn' in found else 'pass'
        self.assertEqual((report['verdict'], report['ok']), (worst, worst != 'fail'))
        self.assertEqual(bool(report['violations']), worst == 'fail')
        if worst != 'pass':
            self.assertTrue(report['recommendations'])
        return report

    def harmless(self, report):
        self.assertIs(report['applied'], False)
        self.assertIs(report['live_sound_changed'], False)
        self.assertEqual(report['schema_version'], 1)
        json.dumps(report, allow_nan=False)
        return report

    def lint(self, config, **options):
        report = self.consistent(dl.lint_dsp_config(config, **options))
        self.assertIs(report['safe'], report['ok'])
        self.assertEqual([check['name'] for check in report['checks']], list(dl.CHECKS))
        return report

    def judged(self, config, verdict, check=None, text='', **options):
        """The verdict, and the check that is the reason for it."""
        report = self.lint(config, **options)
        self.assertEqual(report['verdict'], verdict, report['violations'] + report['warnings'])
        if check:
            self.assertEqual(statuses(report)[check], verdict, report['checks'])
        self.assertIn(text, ' '.join(report['violations'] + report['warnings']))
        return report

    def diff(self, before, after, **options):
        return self.consistent(dl.diff_dsp_configs(before, after, **options))

    def response(self, config, frequencies=FREQUENCIES, **options):
        return self.harmless(dl.analyze_chain_response(config, frequencies_hz=list(frequencies), **options))

    def refused(self, function, *args, code='invalid_argument', **options):
        with self.subTest(function=function.__name__, options=str(options)[:200]):
            with self.assertRaises(dl.DspLinterError) as caught:
                function(*args, **options)
            self.assertEqual(dl.error_payload(caught.exception), {'code': code, 'message': str(caught.exception)})
            self.assertTrue(str(caught.exception))

    def matches(self, filters, expected, frequencies=FREQUENCIES):
        """The magnitude and the phase of a chain are those of ``expected(freq)``."""
        channel, = self.response(chain(*filters), frequencies)['channels']
        for freq, level, phase in zip(frequencies, channel['magnitude_db'], channel['phase_deg']):
            with self.subTest(filters=str(filters)[:200], freq=freq):
                value = expected(freq)
                self.assertAlmostEqual(level, 20 * math.log10(abs(value)), delta=2e-4)
                turn = (phase - math.degrees(cmath.phase(value)) + 180) % 360 - 180
                self.assertAlmostEqual(turn, 0, delta=2e-4)

    def level(self, spec, freq):
        return self.response(chain(spec), [freq])['channels'][0]['magnitude_db'][0]


# ---- transfer functions --------------------------------------------------------------------------
class TransferFunctions(Case):
    def test_second_order(self):
        for kind in ('Lowpass', 'Highpass', 'Bandpass', 'Notch', 'Allpass'):
            for corner, q in ((60, ROOT2), (950, 0.5), (3000, 4.0)):
                self.matches([biquad(kind, freq=corner, q=q)], lambda f: prototype(kind, f, corner, q))

    def test_with_gain(self):
        for kind in ('Peaking', 'Lowshelf', 'Highshelf'):
            for corner, q, level in ((80, ROOT2, -6), (1000, 2.0, 4.5), (9000, 0.5, -15)):
                self.matches([biquad(kind, freq=corner, q=q, gain=level)],
                             lambda f: prototype(kind, f, corner, q, level))

    def test_first_order(self):
        for corner in (90, 2500):
            for kind in ('LowpassFO', 'HighpassFO', 'AllpassFO'):
                self.matches([biquad(kind, freq=corner)], lambda f: prototype(kind, f, corner))
            for kind in ('LowshelfFO', 'HighshelfFO'):
                self.matches([biquad(kind, freq=corner, gain=-7)], lambda f: prototype(kind, f, corner, level=-7))

    def test_bandwidth_and_slope(self):
        corner, width, slope, level = 2000, 1.5, 6, -9
        omega, a = 2 * math.pi * corner / RATE, 10 ** (level / 40)
        q = 1 / (2 * math.sinh(math.log(2) / 2 * width * omega / math.sin(omega)))
        for kind in ('Peaking', 'Notch', 'Bandpass', 'Allpass'):
            extra = {'gain': level} if kind == 'Peaking' else {}
            self.matches([biquad(kind, freq=corner, bandwidth=width, **extra)],
                         lambda f: prototype(kind, f, corner, q, level))
        q = 1 / math.sqrt((a + 1 / a) * (12 / slope - 1) + 2)
        for kind in ('Lowshelf', 'Highshelf'):
            self.matches([biquad(kind, freq=corner, slope=slope, gain=level)],
                         lambda f: prototype(kind, f, corner, q, level))

    def test_known_points(self):
        for spec, freq, expected in (
                (peaking(-6), 1000, -6), (peaking(3, 100, 5), 100, 3), (peaking(-6, 1000, 10), 20, 0),
                (highpass(100), 100, -3.0103), (biquad('Lowpass', freq=100, q=ROOT2), 100, -3.0103),
                (biquad('HighpassFO', freq=100), 100, -3.0103), (biquad('LowpassFO', freq=100), 100, -3.0103),
                (highpass(80, 1.3), 80, 20 * math.log10(1.3)),
                (biquad('Lowshelf', freq=1000, q=ROOT2, gain=-8), 5, -8),
                (biquad('Lowshelf', freq=1000, q=ROOT2, gain=-8), 1000, -4),
                (biquad('Highshelf', freq=1000, q=ROOT2, gain=-8), 23_000, -8),
                (biquad('Highshelf', freq=1000, q=ROOT2, gain=-8), 5, 0),
                (combo('LinkwitzRileyHighpass', freq=2000, order=4), 2000, -6.0206),
                (combo('ButterworthLowpass', freq=2000, order=5), 2000, -3.0103)):
            with self.subTest(spec=spec, freq=freq):
                self.assertAlmostEqual(self.level(spec, freq), expected, delta=2e-3)
        self.assertLess(self.level(biquad('Notch', freq=1000, q=2), 1000), -200)

    def test_allpass_changes_only_the_phase(self):
        for spec, phase in ((biquad('Allpass', freq=1000, q=1), 180), (biquad('AllpassFO', freq=1000), 90)):
            channel, = self.response(chain(spec), [10, 1000, 20_000])['channels']
            for level in (*channel['magnitude_db'], channel['peak_gain_db'], channel['min_gain_db']):
                self.assertAlmostEqual(level, 0, delta=1e-4)
            self.assertAlmostEqual(abs(channel['phase_deg'][1]), phase, delta=1e-3)

    def test_free_is_the_same_as_the_biquad_with_its_coefficients(self):
        omega, a = 2 * math.pi * 1000 / RATE, 10 ** (-6 / 40)  # the peaking filter of the RBJ cookbook
        alpha, a0 = math.sin(omega) / 4, 1 + math.sin(omega) / 4 / a
        free = biquad('Free', b0=(1 + alpha * a) / a0, b1=-2 * math.cos(omega) / a0, b2=(1 - alpha * a) / a0,
                      a1=-2 * math.cos(omega) / a0, a2=(1 - alpha / a) / a0)
        self.matches([free], lambda f: prototype('Peaking', f, 1000, 2, -6))
        one, other = (self.response(chain(spec))['channels'][0] for spec in (free, peaking(-6, 1000, 2)))
        self.assertEqual(one['magnitude_db'], other['magnitude_db'])
        self.assertEqual(one['phase_deg'], other['phase_deg'])

    def test_general_notch_and_linkwitz_transform(self):
        def notch(freq, zero=800, pole=1200, q=1.5):
            p = 1j * warped(freq)
            return (p * p + warped(zero) ** 2) / (p * p + p * warped(pole) / q + warped(pole) ** 2)

        spec = {'freq_z': 800, 'freq_p': 1200, 'q_p': 1.5}
        self.matches([biquad('GeneralNotch', **spec)], notch)
        self.matches([biquad('GeneralNotch', **spec, normalize_at_dc=True)],
                     lambda f: notch(f) * (warped(1200) / warped(800)) ** 2)

        def linkwitz(freq, actual=60, q=0.9, target=30, target_q=ROOT2):
            s = 1j * warped(freq) / warped((actual + target) / 2) * (actual + target) / 2
            return (s * s + s * actual / q + actual ** 2) / (s * s + s * target / target_q + target ** 2)

        self.matches([biquad('LinkwitzTransform', freq_act=60, q_act=0.9, freq_target=30, q_target=ROOT2)], linkwitz)

    def test_combinations(self):
        def order4(kind):
            return lambda f: math.prod(prototype(kind, f, 500, 1 / (2 * math.sin(math.pi * k / 8))) for k in (1, 3))

        for kind in ('Highpass', 'Lowpass'):
            self.matches([combo('Butterworth' + kind, freq=500, order=4)], order4(kind))
            self.matches([combo('LinkwitzRiley' + kind, freq=500, order=4)], lambda f: prototype(kind, f, 500) ** 2)
            self.matches([combo('LinkwitzRiley' + kind, freq=500, order=2)],
                         lambda f: prototype(kind + 'FO', f, 500) ** 2)
            self.matches([combo('Butterworth' + kind, freq=500, order=3)],
                         lambda f: prototype(kind, f, 500, 1) * prototype(kind + 'FO', f, 500))
        self.matches([combo('Tilt', gain=6)], lambda f: prototype('Lowshelf', f, 110, 0.35, -3)
                     * prototype('Highshelf', f, 3500, 0.35, 3))
        bands = {'fls': 80, 'qls': 0.7, 'gls': -4, 'fp1': 300, 'qp1': 1, 'gp1': 2, 'fp2': 1000, 'qp2': 2, 'gp2': -3,
                 'fp3': 4000, 'qp3': 0.8, 'gp3': 1, 'fhs': 9000, 'qhs': 0.6, 'ghs': -5}
        self.matches([combo('FivePointPeq', **bands)], lambda f: math.prod(
            prototype(kind, f, bands['f' + name], bands['q' + name], bands['g' + name]) for name, kind in (
                ('ls', 'Lowshelf'), ('p1', 'Peaking'), ('p2', 'Peaking'), ('p3', 'Peaking'), ('hs', 'Highshelf'))))

    def test_gain_delay_and_fir(self):
        self.matches([gain(-6)], lambda f: 10 ** -0.3)
        self.matches([gain(-6, inverted=True)], lambda f: -10 ** -0.3)
        self.matches([gain(0.5, scale='linear')], lambda f: 0.5)
        for value, unit, seconds in ((2.5, 'ms', 0.0025), (12, 'samples', 12 / RATE), (250, 'us', 0.00025)):
            self.matches([delay(value, unit=unit)], lambda f: cmath.exp(-2j * math.pi * f * seconds))
        taps = [0.5, 0.25, -0.1]
        self.matches([{'type': 'Conv', 'parameters': {'type': 'Values', 'values': taps}}],
                     lambda f: sum(tap * cmath.exp(-2j * math.pi * f * n / RATE) for n, tap in enumerate(taps)))
        muted, = self.response(chain(gain(0, mute=True)), [100])['channels']
        self.assertEqual((muted['magnitude_db'], muted['phase_deg']), ([-300], [None]))

    def test_filters_in_series_multiply(self):
        self.matches([gain(-3), highpass(80), peaking(-4, 500, 2), delay(1)],
                     lambda f: 10 ** -0.15 * prototype('Highpass', f, 80) * prototype('Peaking', f, 500, 2, -4)
                     * cmath.exp(-2j * math.pi * f * 0.001))

    def test_ways_through_a_mixer(self):
        """One source adds with its phase, different sources with their magnitudes."""
        self.assertAlmostEqual(self.response(mixed(2, [[(0, -6), (1, -6)]]), [100])['channels'][0]['magnitude_db'][0],
                               0.0206, delta=1e-3)
        config = mixed(2, [[(0, 0), (1, 0)]])  # both inputs carry capture channel 0, one of them late
        split = {'channels': {'in': 1, 'out': 2}, 'mapping': [
            {'dest': dest, 'sources': [{'channel': 0, 'gain': -6.0206}]} for dest in (0, 1)]}
        config['devices']['capture']['channels'] = 1
        config['mixers']['split'], config['filters']['late'] = split, delay(1)
        config['pipeline'][:0] = [{'type': 'Mixer', 'name': 'split'},
                                  {'type': 'Filter', 'channels': [1], 'names': ['late']}]
        channel, = self.response(config, [500, 1000])['channels']
        self.assertLess(channel['magnitude_db'][0], -90)  # half a period late
        self.assertAlmostEqual(channel['magnitude_db'][1], 0, delta=1e-3)

    def test_sample_rate(self):
        config = chain(peaking(-6, 15_000))
        self.assertEqual(self.response(config, sample_rate_hz=96_000)['sample_rate_source'], 'config')
        del config['devices']['samplerate']
        report = self.response(config, [15_000], sample_rate_hz=96_000)
        self.assertEqual((report['sample_rate_hz'], report['sample_rate_source']), (96_000, 'option'))
        self.assertAlmostEqual(report['channels'][0]['magnitude_db'][0], -6, delta=1e-3)

    def test_summary(self):
        report = self.harmless(dl.analyze_chain_response(chain(peaking(-6))))
        self.assertEqual(report['frequencies_hz'][0], 1)
        channel, = report['channels']
        self.assertEqual((channel['min_gain_db'], channel['min_freq_hz']), (-6, 1000))
        self.assertAlmostEqual(channel['band_summary_db']['16000'], 0, delta=0.05)
        self.assertLess(channel['band_summary_db']['1000'], -3)

    def test_what_cannot_be_evaluated_is_said(self):
        report = self.response(chain({'type': 'Conv', 'parameters': {'type': 'Raw', 'filename': 'room.raw'}}))
        self.assertEqual((report['ok'], report['complete']), (False, False))
        self.assertIn('in a file', report['channels'][0]['unevaluated'][0])


# ---- checks --------------------------------------------------------------------------------------
class Filters(Case):
    FREE = {'b0': 0.1, 'b1': 0, 'b2': 0, 'a1': 0, 'a2': 0}

    def test_poles(self):
        for change in ({'a2': 1}, {'a2': -1}, {'a2': 1.2}, {'a1': 1}, {'a1': -1.6, 'a2': 0.6}, {'a1': 1.9, 'a2': 0.5},
                       {'a1': -3}):
            with self.subTest(change):
                self.judged(limited(biquad('Free', **{**self.FREE, **change})), 'fail', 'filters', 'is unstable')
        for change in ({'a2': 0.9}, {'a1': -1.5, 'a2': 0.6}, {'a1': 0.89}):
            with self.subTest(change):
                config = limited(gain(-20), biquad('Free', **{**self.FREE, **change}))
                self.assertEqual(statuses(self.lint(config))['filters'], 'pass')

    def test_coefficients_are_finite_numbers(self):
        for key in self.FREE:
            for value in (*BAD_NUMBERS, None):
                with self.subTest(key=key, value=str(value)[:20]):
                    self.judged(limited(biquad('Free', **{**self.FREE, key: value})), 'fail', 'filters')

    def test_parameters_out_of_range(self):
        for spec in (highpass(0), highpass(-5), highpass(RATE / 2), highpass(100, 0), highpass(100, -1), highpass(NAN),
                     biquad('Highpass', freq=100), biquad('Peaking', freq=100, q=1), peaking(INF), peaking(True),
                     gain('0'), gain(None), biquad(None), {'type': 'Biquad'}, {}, None, [], 'Gain', limiter(NAN),
                     combo('LinkwitzRileyHighpass', freq=100, order=3), combo('ButterworthLowpass', freq=100, order=0),
                     delay(NAN), delay(1, unit='s'), {'type': 'Conv', 'parameters': {'type': 'Values', 'values': []}}):
            with self.subTest(str(spec)):
                self.judged(limited(spec), 'fail', 'filters')

    def test_an_invalid_filter_that_is_not_used_fails_too(self):
        config = limited(gain(-3))
        config['filters']['spare'] = biquad('Free', **{**self.FREE, 'a2': 2})
        self.judged(config, 'fail', 'filters', 'spare')

    def test_what_cannot_be_evaluated_is_not_passed(self):
        for spec in ({'type': 'Conv', 'parameters': {'type': 'Wav', 'filename': 'room.wav'}},
                     {'type': 'Volume', 'parameters': {'fader': 'Aux1'}}, {'type': 'Loudness', 'parameters': {}},
                     {'type': 'DiffEq', 'parameters': {'a': [1], 'b': [1]}}, {'type': 'New'}, biquad('New')):
            with self.subTest(spec):
                self.judged(limited(spec), 'fail', 'cut_only', 'cannot be verified')
        config = limited(gain(-3))
        config['processors'] = {'press': {'type': 'Compressor', 'parameters': {}}}
        config['pipeline'].insert(0, {'type': 'Processor', 'name': 'press'})
        self.judged(config, 'fail', 'cut_only', 'press')

    def test_unknown_fields_warn(self):
        self.judged(limited(biquad('Peaking', freq=100, q=1, gain=-3, boost=6)), 'warn', 'filters', "'boost'")
        self.judged(limited(biquad('Highpass12dB', freq=100)), 'warn', 'filters', 'read as Highpass')

    def test_negative_delay(self):
        for spec in (delay(-1), delay(-0.001, unit='mm'), delay(-3, unit='samples', subsample=True)):
            with self.subTest(spec):
                self.judged(limited(spec), 'fail', 'delays', 'is negative')
        report = self.judged(limited(delay(2)), 'pass')
        self.assertEqual(report['channels'][0]['delay_ms'], 2)
        self.judged(limited(delay(0)), 'pass')


class CutOnly(Case):
    def test_boosts_fail(self):
        shelf = biquad('Lowshelf', freq=100, q=ROOT2, gain=2)
        for name, filters, peak in (
                ('peaking', [peaking(3)], 3), ('narrow', [peaking(3, 1234.5, 200)], 3), ('gain', [gain(0.1)], 0.1),
                ('low shelf', [shelf], 2), ('stacked shelves', [gain(-3), shelf, shelf], 1),
                ('stacked peaks', [gain(-5), peaking(3), peaking(3)], 1),
                ('high shelf', [biquad('Highshelf', freq=8000, q=ROOT2, gain=2)], 2),
                ('linear', [gain(2, scale='linear')], 6.0206)):
            with self.subTest(name):
                report = self.judged(limited(*filters), 'fail', 'cut_only', 'the limit is 0 dB')
                self.assertAlmostEqual(report['channels'][0]['peak_gain_db'], peak, delta=0.01)

    def test_resonance_of_a_high_or_low_pass(self):
        for kind in ('Highpass', 'Lowpass'):
            for q in (0.75, 1, 3):
                with self.subTest(kind=kind, q=q):
                    report = self.judged(limited(biquad(kind, freq=100, q=q)), 'fail', 'cut_only')
                    peak = 20 * math.log10(q / math.sqrt(1 - 1 / (4 * q * q)))
                    self.assertAlmostEqual(report['channels'][0]['peak_gain_db'], peak, delta=0.002)
            for q in (0.5, ROOT2, 0.7072):
                with self.subTest(kind=kind, q=q):
                    self.judged(limited(biquad(kind, freq=100, q=q)), 'pass')

    def test_a_section_of_a_butterworth_filter_may_peak_alone(self):
        self.judged(limited(highpass(100, 0.5411961), highpass(100, 1.3065630)), 'pass')
        self.judged(limited(combo('ButterworthHighpass', freq=100, order=8)), 'pass')

    def test_a_boost_covered_by_headroom_warns(self):
        report = self.judged(limited(gain(-6), peaking(3)), 'warn', 'cut_only', 'boosts by 3.00 dB on its own')
        self.assertTrue(report['safe'])
        self.assertEqual((report['channels'][0]['peak_gain_db'], report['channels'][0]['peak_freq_hz']), (-3, 1000))
        self.judged(limited(gain(-3), peaking(3)), 'warn', 'cut_only')
        self.judged(limited(gain(-2.9), peaking(3)), 'fail', 'cut_only')

    def test_the_limit(self):
        self.judged(limited(gain(-3)), 'fail', 'cut_only', max_gain_db=-6)
        self.judged(limited(gain(-6)), 'pass', max_gain_db=-6)
        report = self.judged(limited(gain(-6), peaking(9)), 'warn', 'cut_only', max_gain_db=3)
        self.assertIn('not checked to be cut-only', ' '.join(report['recommendations']))

    def test_a_mixer_that_adds_channels(self):
        self.judged(mixed(2, [[(0, 0), (1, 0)]]), 'fail', 'cut_only', '+6.02 dB')
        self.judged(mixed(2, [[(0, -6.0206), (1, -6.0206)]]), 'pass')
        self.judged(mixed(1, [[(0, 3)]]), 'fail', 'cut_only')

    def test_compiled_configurations_pass(self):
        full = {**SUB, 'crossover': {'mains_highpass_hz': 90, 'sub_lowpass_hz': 70}, 'mains_delay_ms': 1.25,
                'sub_alignment': {'trim_db': -3.5, 'delay_ms': 2.5, 'invert': True},
                'correction': {'left': [{'freq': 120, 'q': 4, 'gain': -12}], 'right': [], 'sub': []}}
        for name, spec, outputs, options in (
                ('stereo', DEFAULT, [2, 3], {'speaker_mode': 'stereo'}), ('2.1', SUB, [2, 3, 4], {'speaker_mode': '2.1'}),
                ('2.1 port', SUB, [2, 3, 4], {'ported_sub_channels': [4], 'port_tuning_hz': 30}),
                ('2.1 full', full, [2, 3, 4], {}),
                ('bi-amp', BIAMP, [2, 3, 4, 5], {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]})):
            with self.subTest(name):
                graph = compile_graph(spec, '/unused.f32')
                before = copy.deepcopy(graph)
                report = self.judged(graph, 'pass', **options)
                self.assertEqual(graph, before)
                self.assertEqual([channel['channel'] for channel in report['channels']], outputs)
                self.assertEqual({channel['limiter_ceiling_db'] for channel in report['channels']}, {-1})
                self.assertEqual(self.judged({'config': graph}, 'pass', **options), report)


class Limiter(Case):
    def test_missing(self):
        self.judged(chain(gain(-6)), 'fail', 'limiter', 'has no limiter')
        config = mixed(2, [[(0, 0)], [(1, 0)]])
        config['pipeline'][1]['channels'] = [0]
        report = self.judged(config, 'fail', 'limiter', 'Output 1 has no limiter')
        self.assertEqual([channel['limiter_ceiling_db'] for channel in report['channels']], [0, None])

    def test_bypassed_counts_as_missing(self):
        config = limited(gain(-6))
        config['pipeline'].append({**config['pipeline'][0], 'names': ['f1'], 'bypassed': True})
        config['pipeline'][0]['names'] = ['f0']
        self.judged(config, 'fail', 'limiter', 'has no limiter')

    def test_clip_limit(self):
        self.judged(limited(gain(-6), clip=0.1), 'fail', 'limiter', '+0.1 dBFS')
        for clip in (0, -1, -20):
            report = self.judged(limited(gain(-6), clip=clip), 'pass')
            self.assertEqual(report['channels'][0]['limiter_ceiling_db'], clip)

    def test_what_follows_the_limiter(self):
        for boost in (gain(6), peaking(6)):
            self.judged(chain(gain(-12), limiter(), boost), 'fail', 'limiter', 'raises its ceiling to +6.00 dBFS')
        report = self.judged(chain(gain(-12), limiter(-9), gain(6)), 'warn', 'limiter', 'follow the limiter')
        self.assertAlmostEqual(report['channels'][0]['limiter_ceiling_db'], -3)
        self.assertEqual(statuses(self.lint(chain(gain(-12), limiter(), gain(6), limiter())))['limiter'], 'pass')
        self.judged(chain(limiter(), {'type': 'Volume', 'parameters': {}}), 'fail', 'limiter')


class SpeakerProtection(Case):
    def test_tweeter(self):
        for options in ({'tweeter_channels': [0]}, {'speaker_mode': 'biamp'},
                        {'speaker_mode': 'biamp', 'tweeter_channels': [0]}):
            with self.subTest(options):
                self.judged(limited(gain(-6)), 'fail', 'tweeter_highpass', 'no high-pass', **options)
                self.judged(limited(highpass(500)), 'fail', 'tweeter_highpass', 'only 500 Hz', **options)
                self.judged(limited(highpass(799)), 'fail', 'tweeter_highpass', **options)
        for corner in (800, 2500):
            report = self.judged(limited(highpass(corner)), 'pass', tweeter_channels=[0])
            self.assertEqual((report['channels'][0]['role'], report['channels'][0]['highpass_hz']), ('tweeter', corner))
        self.judged(limited(highpass(1000)), 'fail', 'tweeter_highpass', tweeter_channels=[0], tweeter_hpf_floor_hz=1500)

    def test_guessed_tweeters_only_warn(self):
        self.judged(limited(highpass(2000)), 'warn', 'tweeter_highpass', 'were taken for the tweeters',
                    speaker_mode='biamp')
        self.judged(limited(biquad('Lowpass', freq=2000, q=ROOT2)), 'fail', 'tweeter_highpass', speaker_mode='biamp')

    def biamp(self, *extra, **options):
        """Woofers on outputs 0 and 1 and a tweeter on output 2, crossed over at 2 kHz, and these filters on output 3."""
        config = mixed(2, [[(0, 0)], [(1, 0)], [(0, 0)], [(1, 0)]])
        config['filters'].update(lp=combo('LinkwitzRileyLowpass', freq=2000, order=4),
                                 hp=combo('LinkwitzRileyHighpass', freq=2000, order=4),
                                 **{f'x{index}': spec for index, spec in enumerate(extra)})
        config['pipeline'][1:1] = [
            {'type': 'Filter', 'channels': [0, 1], 'names': ['lp']}, {'type': 'Filter', 'channels': [2], 'names': ['hp']},
            {'type': 'Filter', 'channels': [3], 'names': [f'x{index}' for index in range(len(extra))]}]
        return config

    def test_a_low_pass_does_not_hide_an_unprotected_tweeter(self):
        treble = biquad('LowpassFO', freq=20_000)
        for extra, part in (((treble,), 'Output 3 has no high-pass and a low-pass at 20000 Hz'),
                            ((treble, highpass(100)), 'Output 3 has a high-pass at only 100 Hz'),
                            ((biquad('Lowpass', freq=2900, q=ROOT2),), 'no crossover to a tweeter')):
            with self.subTest(part):
                report = self.judged(self.biamp(*extra), 'fail', 'tweeter_highpass', part, speaker_mode='biamp')
                self.assertEqual(len(report['violations']), 1)
        # A woofer at the crossover, also with some overlap, or below the floor, and a protected tweeter only warn.
        for extra in ((biquad('Lowpass', freq=2000, q=ROOT2),), (biquad('Lowpass', freq=2800, q=ROOT2),),
                      (biquad('Lowpass', freq=700, q=ROOT2),), (treble, highpass(2000))):
            with self.subTest(extra):
                self.judged(self.biamp(*extra), 'warn', 'tweeter_highpass', 'taken for the tweeters', speaker_mode='biamp')
        # What was declared is not guessed.
        self.judged(self.biamp(treble), 'pass', speaker_mode='biamp', tweeter_channels=[2])
        self.judged(self.biamp(treble), 'fail', 'tweeter_highpass', 'Output 3', speaker_mode='biamp',
                    tweeter_channels=[2, 3])
        self.judged(self.biamp(treble, highpass(30)), 'warn', 'tweeter_highpass', speaker_mode='biamp',
                    ported_sub_channels=[3], port_tuning_hz=40)

    def test_a_boost_that_undoes_the_high_pass_of_a_tweeter(self):
        for name, filters in {
                'low shelf': (biquad('HighpassFO', freq=800), gain(-40), biquad('Lowshelf', freq=800, q=.5, gain=40)),
                'shelf first': (gain(-40), biquad('Lowshelf', freq=800, q=.5, gain=40), biquad('HighpassFO', freq=800)),
                'Linkwitz transform': (highpass(800, .7), gain(-53), biquad(
                    'LinkwitzTransform', freq_act=800, q_act=.7, freq_target=40, q_target=.7)),
                'peak': (highpass(2000), gain(-40), peaking(40, 150, 1))}.items():
            with self.subTest(name):
                report = self.judged(limited(*filters, clip=-1), 'fail', 'tweeter_highpass', 'high-pass is undone',
                                     tweeter_channels=[0])
                self.assertIs(report['safe'], False)
                self.assertEqual(statuses(report)['cut_only'], 'warn')  # nothing else would have failed

    def test_a_boost_that_undoes_the_subsonic_high_pass(self):
        options = {'ported_sub_channels': [0], 'port_tuning_hz': 40}
        for filters in ((highpass(26), gain(-30), biquad('Lowshelf', freq=26, q=.5, gain=30)),
                        (highpass(26, .7), gain(-32), biquad('LinkwitzTransform', freq_act=26, q_act=.7, freq_target=5,
                                                             q_target=.7))):
            self.judged(limited(*filters), 'fail', 'subsonic_highpass', 'high-pass is undone', **options)

    def test_real_high_passes_still_pass(self):
        """Every slope at the floor itself, with the cuts, covered boosts and low-passes that usual chains have."""
        def slopes(corner):
            return (biquad('HighpassFO', freq=corner), highpass(corner),
                    combo('LinkwitzRileyHighpass', freq=corner, order=4),
                    combo('ButterworthHighpass', freq=corner, order=8))

        for corner in (800, 2500):
            for slope in slopes(corner):
                for more in ((), (peaking(-6, 3000),), (biquad('Highshelf', freq=5000, q=.7, gain=-4),),
                             (gain(-6), peaking(5, 1000)), (biquad('Lowpass', freq=20_000, q=ROOT2),), (gain(0, mute=True),)):
                    with self.subTest(corner=corner, slope=slope, more=more):
                        report = dl.lint_dsp_config(limited(slope, *more), tweeter_channels=[0])
                        self.assertEqual((statuses(report)['tweeter_highpass'], report['ok']), ('pass', True))
        for tuning, corner in itertools.product((20, 40, 50), (60, 80, 120)):
            for slope in slopes(.65 * tuning):
                for more in ((), (gain(-6), peaking(6, 35))):
                    with self.subTest(tuning=tuning, corner=corner, slope=slope, more=more):
                        report = dl.lint_dsp_config(
                            limited(slope, combo('LinkwitzRileyLowpass', freq=corner, order=4), *more),
                            ported_sub_channels=[0], port_tuning_hz=tuning)
                        self.assertEqual((statuses(report)['subsonic_highpass'], report['ok']), ('pass', True))

    def test_without_a_tweeter_the_check_is_skipped(self):
        for mode in (None, 'stereo', '2.1', '2.2'):
            found = statuses(self.judged(limited(gain(-6)), 'pass', speaker_mode=mode))
            self.assertEqual((found['tweeter_highpass'], found['subsonic_highpass']), ('skipped', 'skipped'))

    def test_labels_and_outputs_that_do_not_exist(self):
        config = mixed(1, [[(0, 0)], [(0, 0)]], ['woofer', 'tweeter'])
        config['filters']['hp'] = highpass(2000)
        config['pipeline'].append({'type': 'Filter', 'channels': [1], 'names': ['hp']})
        config['pipeline'][1:] = config['pipeline'][:0:-1]
        self.judged(config, 'pass', tweeter_channels=['tweeter'])
        self.judged(config, 'fail', 'tweeter_highpass', tweeter_channels=['woofer'])
        for name in (2, 'horn'):
            self.judged(config, 'fail', 'tweeter_highpass', f'Output {name} is not routed', tweeter_channels=[name])

    def test_a_way_around_the_high_pass(self):
        config = mixed(2, [[(0, -6.1), (1, -6.1)]])
        config['filters']['hp'] = highpass(2000)
        config['pipeline'].insert(0, {'type': 'Filter', 'channels': [0], 'names': ['hp']})
        self.judged(config, 'fail', 'tweeter_highpass', 'no high-pass on every way', tweeter_channels=[0])
        config['pipeline'][0]['channels'] = [0, 1]
        self.judged(config, 'pass', tweeter_channels=[0])

    def test_ported_subwoofer(self):
        options = {'ported_sub_channels': [0], 'port_tuning_hz': 40}  # 0.65 * 40 = 26
        self.judged(limited(gain(-6)), 'fail', 'subsonic_highpass', 'no subsonic high-pass', **options)
        self.judged(limited(highpass(25.9)), 'fail', 'subsonic_highpass', '26 Hz is needed', **options)
        self.assertEqual(self.judged(limited(highpass(26)), 'pass', **options)['channels'][0]['role'], 'ported_sub')
        self.judged(limited(highpass(26)), 'fail', 'subsonic_highpass', 'port tuning is not given',
                    ported_sub_channels=[0])
        self.judged(limited(highpass(26)), 'fail', 'subsonic_highpass', 'not routed', ported_sub_channels=[1],
                    port_tuning_hz=40)
        self.judged(compile_graph(SUB, '/unused.f32'), 'fail', 'subsonic_highpass', ported_sub_channels=[4],
                    port_tuning_hz=40)


# ---- input ---------------------------------------------------------------------------------------
class Input(Case):
    def test_options(self):
        good = limited(gain(-6))
        bad = {'sample_rate_hz': (*BAD_NUMBERS, 7999, 768_001, 48000.0, None),
               'tweeter_hpf_floor_hz': (*BAD_NUMBERS, 799.99, 500, 20_001, None),
               'port_tuning_hz': (*BAD_NUMBERS, 4.9, 201), 'max_gain_db': (*BAD_NUMBERS[2:], True, -60.1, 12.1, None),
               'speaker_mode': (True, 1, '', '5.1', ['biamp']),
               'tweeter_channels': ([], [True], [-1], [64], [1.0], [None], [''], ['a\n'], 0, 'left', {}, [0] * 65),
               'ported_sub_channels': ([], [False], [NAN], 1)}
        for field, values in bad.items():
            for value in values:
                self.refused(dl.lint_dsp_config, good, **{field: value})
                self.refused(dl.diff_dsp_configs, good, good, **{field: value})
        self.refused(dl.lint_dsp_config, good, tweeter_channels=[0], ported_sub_channels=[0], port_tuning_hz=30)

    def test_response_options(self):
        good = limited(gain(-6))
        for value in (*BAD_NUMBERS, 7999, 768_001):
            self.refused(dl.analyze_chain_response, good, sample_rate_hz=value)
        for value in ([], 100, 'x', [100] * 513, [24_001], [0], [-1], *([item] for item in BAD_NUMBERS)):
            self.refused(dl.analyze_chain_response, good, frequencies_hz=value)

    MALFORMED = (None, [], 'config', '', 5, True, NAN, {}, {'config': None}, {'config': {}}, {'config': [1]},
                 {'pipeline': []}, {'pipeline': {}}, {'filters': []}, {'filters': None, 'pipeline': 'x'},
                 {'devices': 3}, {'devices': {'samplerate': True}}, {'devices': {'samplerate': NAN}},
                 {'devices': {'samplerate': HUGE}}, {'devices': {'capture': {'channels': HUGE}}},
                 {'devices': {'capture': {'channels': 2}}, 'mixers': 1, 'pipeline': [{'type': 'Mixer', 'name': 'm'}]},
                 {'devices': {'capture': {'channels': 1}}, 'pipeline': [{'type': 'Filter', 'names': ['gone']}]},
                 {'devices': {'capture': {'channels': 1}}, 'pipeline': [None]},
                 {'devices': {'capture': {'channels': 1}}, 'filters': {1: gain(0)}})

    def test_malformed_configurations_fail(self):
        for value in self.MALFORMED:
            with self.subTest(str(value)[:100]):
                report = self.judged(value, 'fail', 'structure')
                self.assertEqual(report['channels'], [])
                self.refused(dl.analyze_chain_response, value, code='invalid_config')
                self.assertEqual(self.diff(limited(), value)['verdict'], 'fail')
        for change in ({'channels': [1]}, {'channels': [0, 0]}, {'channels': [True]}, {'names': 'f0'}, {'type': 'X'},
                       {'extra': 1}, {'bypassed': 'no'}):
            config = limited(gain(-6))
            config['pipeline'][0].update(change)
            self.judged(config, 'fail', 'structure')

    def test_a_filter_repeated_thousands_of_times_is_refused_quickly(self):
        config = {'devices': {'capture': {'channels': 3}}, 'filters': {'b': peaking(-1)},
                  'pipeline': [{'type': 'Filter', 'names': ['b'] * 64}] * 256}
        self.assertLess(len(json.dumps(config)), 100_000)
        start = time.process_time()         # not the time that other programs take
        report = self.judged(config, 'fail', 'structure', 'too many filters on one way')
        self.assertLess(time.process_time() - start, 2)  # about 0.2 s; it was 8.5 s
        self.assertEqual(report['channels'], [])

    def test_filters_on_one_way_up_to_the_limit(self):
        def repeated(count, more=()):
            config = limited(peaking(-.001))
            config['pipeline'] = [{'type': 'Filter', 'channels': [0], 'names': names} for names in (
                *[['f0'] * 64] * (count // 64), ['f0'] * (count % 64), [*more, 'f1'])]
            return config

        self.assertIs(dl.lint_dsp_config(repeated(dl.MAX_PATH_NAMES))['ok'], True)
        self.judged(repeated(dl.MAX_PATH_NAMES, ['f0']), 'fail', 'structure', 'too many filters on one way')

    def test_nothing_routed(self):
        self.judged(mixed(1, [[]]), 'fail', 'structure', 'No output is routed')

    def test_playback_channels(self):
        config = limited(gain(-6))
        config['devices']['playback']['channels'] = 2
        self.judged(config, 'warn', 'structure', 'playback device has 2')

    JUNK = (None, True, False, 0, -1, 1, 0.5, 1e308, -1e308, NAN, INF, -INF, HUGE, '', 'Gain', '\ud800', '\0', [], [[]],
            {}, {'type': 'Free'}, [None], [0, 0], {'channels': 1})

    def damage(self, rng, value):
        """Replace, remove or copy something at a random place."""
        while True:
            keys = list(value) if isinstance(value, dict) else list(range(len(value)))
            key = rng.choice(keys)
            if isinstance(value[key], (dict, list)) and value[key] and rng.random() < 0.85:
                value = value[key]
                continue
            action = rng.random()
            if action < 0.2:
                del value[key]
            elif action < 0.3 and isinstance(value, list):
                value.append(copy.deepcopy(value[key]))
            else:
                value[key] = copy.deepcopy(rng.choice(self.JUNK))
            return

    def test_damaged_configurations(self):
        rng = random.Random(20)
        rich = limited(gain(-9), highpass(900), peaking(-3), delay(1, subsample=True), combo('Tilt', gain=2),
                       biquad('Free', b0=0.5, b1=0, b2=0, a1=-0.5, a2=0.1),
                       combo('GraphicEqualizer', gains=[-1, 0, 2]),
                       {'type': 'Conv', 'parameters': {'type': 'Values', 'values': [0.5, 0.2]}})
        bases = (rich, compile_graph(SUB, '/unused.f32'), mixed(2, [[(0, -7), (1, -7)], [(1, 0)]], ['a', 'b']))
        verdicts = set()
        for number in range(300):
            config = copy.deepcopy(bases[number % len(bases)])
            for _ in range(rng.randint(1, 3)):
                self.damage(rng, config)
            with self.subTest(number=number, config=repr(config)[:1500]):
                before = repr(config)
                report = self.lint(config, tweeter_channels=[0], ported_sub_channels=[1], port_tuning_hz=30)
                verdicts.add(self.lint(config)['verdict'])
                self.assertEqual(repr(config), before)
                try:
                    self.response(config, [100, 1000])
                except dl.DspLinterError as error:
                    self.assertEqual(error.code, 'invalid_config')
                    self.assertEqual(report['verdict'], 'fail')
                if number % 5 == 0:
                    self.diff(bases[number % len(bases)], config)
        self.assertEqual(verdicts, {'pass', 'warn', 'fail'})  # the damage is neither too small nor too large


# ---- diff ----------------------------------------------------------------------------------------
class Diff(Case):
    BASE = limited(gain(-6))

    def test_no_change(self):
        report = self.diff(self.BASE, copy.deepcopy(self.BASE))
        self.assertEqual((report['verdict'], report['safer_or_equal']), ('pass', True))
        self.assertEqual((report['max_boost_delta_db'], report['max_cut_delta_db']), (0, 0))
        self.assertEqual(report['changes'], {'added': [], 'removed': [], 'changed': [], 'pipeline_changed': False})

    def test_signs(self):
        louder = self.diff(self.BASE, limited(gain(-6), peaking(3)))
        self.assertAlmostEqual(louder['max_boost_delta_db'], 3, delta=1e-3)
        self.assertEqual(louder['max_cut_delta_db'], 0)
        self.assertEqual((louder['verdict'], louder['safer_or_equal']), ('warn', False))
        self.assertEqual((louder['before_verdict'], louder['after_verdict']), ('pass', 'warn'))
        row, = louder['channels']
        self.assertAlmostEqual(row['max_boost_freq_hz'], 1000, delta=1)
        self.assertEqual((row['peak_gain_before_db'], row['peak_gain_after_db']), (-6, -3))
        quieter = self.diff(self.BASE, limited(gain(-6), peaking(-4)))
        self.assertAlmostEqual(quieter['max_cut_delta_db'], -4, delta=1e-3)
        self.assertAlmostEqual(quieter['max_boost_delta_db'], 0, delta=1e-3)
        self.assertEqual((quieter['verdict'], quieter['safer_or_equal']), ('pass', True))

    def test_violations(self):
        bad = limited(gain(-6), peaking(9))
        worse = self.diff(self.BASE, bad)
        self.assertEqual((worse['verdict'], worse['before_verdict'], worse['after_verdict']), ('fail', 'pass', 'fail'))
        self.assertEqual((len(worse['new_violations']), worse['resolved_violations']), (1, []))
        self.assertIn('+3.00 dB', worse['new_violations'][0])
        self.assertIs(worse['safer_or_equal'], False)
        better = self.diff(bad, self.BASE)
        self.assertEqual((better['verdict'], better['safer_or_equal']), ('pass', True))
        self.assertEqual((better['new_violations'], better['resolved_violations']), ([], worse['new_violations']))
        same = self.diff(bad, limited(gain(-6), peaking(8)))  # the same violation with another number is not new
        self.assertEqual((same['verdict'], same['new_violations'], same['resolved_violations']), ('fail', [], []))

    def test_options_apply_to_both(self):
        report = self.diff(limited(highpass(900)), limited(highpass(1000)), tweeter_channels=[0],
                           tweeter_hpf_floor_hz=950)
        self.assertEqual((report['before_verdict'], report['after_verdict']), ('fail', 'pass'))
        self.assertIn('900 Hz', report['resolved_violations'][0])
        self.assertIs(report['safer_or_equal'], True)

    def test_a_higher_limiter(self):
        report = self.diff(limited(gain(-6), clip=-6), limited(gain(-6), clip=-1))
        self.assertEqual((report['verdict'], report['safer_or_equal']), ('warn', False))
        self.assertEqual(statuses(report)['limiter'], 'warn')
        self.assertIs(self.diff(limited(gain(-6), clip=-1), limited(gain(-6), clip=-6))['safer_or_equal'], True)

    def test_an_output_that_is_new(self):
        one, two = mixed(2, [[(0, 0)], []]), mixed(2, [[(0, 0)], [(1, 0)]])
        row = self.diff(one, two)['channels'][1]
        self.assertEqual((row['routed_before'], row['routed_after'], row['max_boost_delta_db']), (False, True, 120))
        self.assertEqual(self.diff(two, one)['channels'][1]['max_cut_delta_db'], -120)

    def test_changes_and_sample_rate(self):
        after = limited(gain(-7), peaking(-1))
        after['devices']['samplerate'] = 96_000
        report = self.diff(self.BASE, after)
        self.assertEqual(report['changes'], {'added': ['f2'], 'removed': [], 'changed': ['f0', 'f1'],
                                             'pipeline_changed': True})
        self.assertIn('from 48000 to 96000 Hz', ' '.join(report['warnings']))

    def test_one_that_cannot_be_evaluated(self):
        for before, after, verdict in ((None, self.BASE, 'warn'), (self.BASE, {}, 'fail'), ([], 'x', 'fail')):
            report = self.diff(before, after)
            self.assertEqual((report['verdict'], report['safer_or_equal']), (verdict, False))
            self.assertEqual((report['max_boost_delta_db'], report['max_cut_delta_db'], report['changes'],
                              report['channels']), (None, None, None, []))


# ---- command -------------------------------------------------------------------------------------
class Command(Case):
    GOOD, BAD, COVERED = limited(gain(-6)), limited(peaking(3)), limited(gain(-6), peaking(3))

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        self.good, self.bad, self.covered = map(self.file, (self.GOOD, self.BAD, self.COVERED))

    def file(self, value):
        path = self.directory / f'config-{len(list(self.directory.iterdir()))}.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_one(self, *argv, status=0, stdin=b''):
        """(stdout, stderr), run in this process because that is much faster. Nothing is written."""
        before = sorted((path, path.read_bytes()) for path in self.directory.iterdir())
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', ['garage-audio', 'lint-dsp', *map(str, argv)]), \
                mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(stdin))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main()
            except SystemExit as stop:
                code = stop.code
        self.assertEqual(code, status, (argv, out.getvalue() + err.getvalue()))
        self.assertEqual(sorted((path, path.read_bytes()) for path in self.directory.iterdir()), before)
        return out.getvalue(), err.getvalue()

    def json_one(self, *argv, **options):
        return json.loads(self.run_one(*argv, '--json', **options)[0])

    def test_as_a_process(self):
        work = self.directory.parent / (self.directory.name + '-work')
        work.mkdir()
        self.addCleanup(work.rmdir)  # fails if something was written
        for argv, status in ((('check', '-'), 0), (('check', self.bad), 1), (('check',), 2)):
            done = subprocess.run(
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'lint-dsp',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(self.GOOD), capture_output=True, text=True,
                timeout=60, check=False,
                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (status, ''), argv)
            self.assertIs(json.loads(done.stdout)['ok'], status == 0)

    def test_check(self):
        self.assertEqual(self.json_one('check', self.good), dl.lint_dsp_config(self.GOOD))
        self.assertEqual(self.json_one('check', '--config', self.good), dl.lint_dsp_config(self.GOOD))
        self.assertEqual(self.json_one('check', self.covered)['verdict'], 'warn')
        self.assertEqual(self.json_one('check', self.bad, status=1), dl.lint_dsp_config(self.BAD))
        self.assertEqual(self.json_one('check', '-', stdin=json.dumps(self.GOOD).encode())['verdict'], 'pass')
        options = {'speaker_mode': 'biamp', 'tweeter_channels': [0, 'horn'], 'tweeter_hpf_floor_hz': 900,
                   'ported_sub_channels': [1], 'port_tuning_hz': 30, 'max_gain_db': -1, 'sample_rate_hz': 44_100}
        report = self.json_one('check', self.good, '--speaker-mode', 'biamp', '--tweeter-channel', 0,
                               '--tweeter-channel', 'horn', '--tweeter-hpf-floor', 900, '--ported-sub-channel', 1,
                               '--port-tuning-hz', 30, '--max-gain-db', -1, '--sample-rate', 44_100, status=1)
        self.assertEqual(report, dl.lint_dsp_config(self.GOOD, **options))
        self.assertEqual(report['inputs'], options)

    def test_response(self):
        report = self.json_one('response', self.covered, '--frequencies-hz', 100, '--frequencies-hz', 1000)
        self.assertEqual(report, dl.analyze_chain_response(self.COVERED, frequencies_hz=[100, 1000]))
        unknown = self.file(limited({'type': 'Volume', 'parameters': {}}))
        self.assertIs(self.json_one('response', unknown, status=1)['complete'], False)
        self.assertEqual(self.json_one('response', self.file({}), status=1)['error']['code'], 'invalid_config')

    def test_diff(self):
        self.assertEqual(self.json_one('diff', self.good, self.covered), dl.diff_dsp_configs(self.GOOD, self.COVERED))
        self.assertEqual(self.json_one('diff', self.good, self.bad, status=1)['verdict'], 'fail')
        self.assertIs(self.json_one('diff', self.bad, '-', stdin=json.dumps(self.GOOD).encode())['safer_or_equal'], True)

    def test_text(self):
        for argv, status, parts in (
                (('check', self.good), 0, ('Output 0: peak -6.00 dB', 'Verdict: PASS')),
                (('check', self.bad), 1, ('Verdict: FAIL', 'Violation: Output 0', 'Recommended:')),
                (('response', self.covered), 0, ('Response at 48000 Hz', 'peak -3.00 dB at 1000 Hz')),
                (('diff', self.good, self.bad), 1, ('Before: PASS, after: FAIL', 'New violation:',
                                                  'Safer or equal: no'))):
            out, err = self.run_one(*argv, status=status)
            self.assertEqual(err, '')
            for part in (*parts, dl.SAFETY_RULE):
                self.assertIn(part, out)

    def test_unreadable_files_are_status_1(self):
        for path, code in ((self.directory / 'gone.json', 'file_unreadable'), (self.directory, 'file_unreadable'),
                           (self.file('not JSON'), 'invalid_file'), (self.file('[' * 100_000), 'invalid_file')):
            for argv in (('check', path), ('response', path), ('diff', self.good, path)):
                with self.subTest(argv):
                    self.assertEqual(self.json_one(*argv, status=1)['error']['code'], code)
        self.assertEqual(self.json_one('check', '-', stdin=b'\xff{', status=1)['error']['code'], 'invalid_file')
        large = b' ' * (dl.MAX_INPUT_BYTES + 1)
        self.assertEqual(self.json_one('check', '-', stdin=large, status=1)['error']['code'], 'invalid_file')
        out, err = self.run_one('check', self.directory / 'gone.json', status=1)
        self.assertEqual(out, '')
        self.assertIn('[file_unreadable]', err)

    def test_refused_values_are_status_2(self):
        for argv, code in ((('check',), 'missing_parameter'), (('check', self.good, '--config', self.good), 'missing_parameter'),
                           (('check', self.good, '--tweeter-hpf-floor', 500), 'invalid_argument'),
                           (('check', self.good, '--sample-rate', 100), 'invalid_argument'),
                           (('check', self.good, '--sample-rate', 48000.5), 'invalid_argument'),
                           (('check', self.good, '--max-gain-db', 'nan'), 'invalid_argument'),
                           (('check', self.good, '--port-tuning-hz', 'inf'), 'invalid_argument'),
                           (('response', self.good, '--frequencies-hz', 30_000), 'invalid_argument'),
                           (('diff', '-', '-'), 'invalid_argument')):
            with self.subTest(argv):
                self.assertEqual(self.json_one(*argv, status=2)['error']['code'], code)

    def test_usage_errors_are_status_2(self):
        for argv in ((), ('apply',), ('diff', self.good), ('check', self.good, '--speaker-mode', '5.1'),
                     ('check', self.good, '--max-gain-db', 'x'), ('check', self.good, '--tweeter', 0),
                     ('response', self.good, '--tweeter-channel', 0)):
            out, err = self.run_one(*argv, status=2)
            self.assertEqual(out, '')
            self.assertIn('usage:', err)


# ---- command line with JSON input ----------------------------------------------------------------
class JsonCommand(unittest.TestCase):
    """garage-audio dsp-linter: like lint-dsp, with the configuration and the options in one JSON object."""
    GOOD, BAD, COVERED = limited(gain(-6)), limited(peaking(3)), limited(gain(-6), peaking(3))
    OPTIONS = {'speaker_mode': 'biamp', 'tweeter_channels': [0, 'horn'], 'tweeter_hpf_floor_hz': 900,
               'ported_sub_channels': [1], 'port_tuning_hz': 30, 'max_gain_db': -1, 'sample_rate_hz': 44_100}
    CALLS = {'check': (lambda value: dl.lint_dsp_config(**value), {'config': GOOD}),
             'response': (lambda value: dl.analyze_chain_response(**value), {'config': COVERED,
                                                                              'frequencies_hz': [100, 1000]}),
             'diff': (lambda value: dl.diff_dsp_configs(**value), {'before_config': GOOD, 'after_config': COVERED})}
    OPERATIONS = {'check': 'dsp_lint.check', 'response': 'dsp_lint.chain_response', 'diff': 'dsp_lint.diff'}
    UNSAFE = (('check', {'config': BAD}), ('check', {'config': GOOD, **OPTIONS}), ('check', {'config': {}}),
              ('check', {'config': 'x'}), ('diff', {'before_config': GOOD, 'after_config': BAD}),
              ('response', {'config': limited({'type': 'Volume', 'parameters': {}})}))
    REFUSED = (*((action, value, 'invalid_argument') for action in CALLS for value in ([], None, '"x"', 1)),
               *((action, {}, 'missing_field') for action in CALLS), ('diff', {'before_config': GOOD}, 'missing_field'),
               ('check', {'config': None}, 'missing_field'), ('check', GOOD, 'unknown_field'),
               ('check', {'config': GOOD, 'frequencies_hz': [100]}, 'unknown_field'),
               ('response', {'config': GOOD, 'max_gain_db': 0}, 'unknown_field'),
               ('check', {'config': GOOD, 'tweeter_hpf_floor_hz': 500}, 'invalid_argument'),
               ('check', {'config': GOOD, 'sample_rate_hz': 48000.5}, 'invalid_argument'),
               ('check', {'config': GOOD, 'max_gain_db': NAN}, 'invalid_argument'),
               ('check', {'config': GOOD, 'speaker_mode': '5.1'}, 'invalid_argument'),
               ('check', {'config': GOOD, 'tweeter_channels': [0], 'ported_sub_channels': [0]}, 'invalid_argument'),
               ('response', {'config': GOOD, 'frequencies_hz': [30_000]}, 'invalid_argument'))

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()

    def file(self, value):
        path = self.directory / f'input-{len(list(self.directory.iterdir()))}.json'
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path

    def run_one(self, *argv, status=0, stdin=b''):
        """(stdout, stderr), run in this process because that is much faster. No file is written or changed."""
        before = sorted((path, path.read_bytes()) for path in self.directory.iterdir())
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', ['garage-audio', 'dsp-linter', *map(str, argv)]), \
                mock.patch.object(sys, 'stdin', types.SimpleNamespace(buffer=io.BytesIO(stdin))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main()
            except SystemExit as stop:
                code = stop.code
        self.assertEqual(code, status, (argv, out.getvalue() + err.getvalue()))
        self.assertEqual(sorted((path, path.read_bytes()) for path in self.directory.iterdir()), before)
        return out.getvalue(), err.getvalue()

    def json_one(self, *argv, **options):
        return json.loads(self.run_one(*argv, '--json', **options)[0])

    def test_as_a_process_that_writes_nothing(self):
        work = self.directory / 'work'
        work.mkdir()
        action, (_, value) = next(iter(self.CALLS.items()))
        for argv, expected in (((action, '-'), 0), (('check', self.file({'config': self.BAD})), 1), ((action,), 2)):
            done = subprocess.run(
                [sys.executable, '-c', 'import sys; from garage_audio import cli; sys.exit(cli.main())', 'dsp-linter',
                 *map(str, argv), '--json'], cwd=work, input=json.dumps(value), capture_output=True, text=True,
                timeout=60, check=False,
                env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': str(ROOT), 'HOME': str(work)})
            self.assertEqual((done.returncode, done.stderr), (expected, ''), argv)
            report = json.loads(done.stdout)
            self.assertIs(report['ok'] if expected == 2 else report['ok'], expected == 0)
            self.assertEqual(list(work.iterdir()), [])

    def test_json_is_the_report_of_the_module(self):
        for action, (function, value) in self.CALLS.items():
            expected, path, data = json.loads(json.dumps(function(value))), self.file(value), json.dumps(value).encode()
            for argv, stdin in (((path,), b''), (('--input', path), b''), (('-',), data), (('--input', '-'), data)):
                with self.subTest(action=action, argv=argv):
                    self.assertEqual(self.json_one(action, *argv, stdin=stdin), expected)

    def test_help(self):
        for argv in ((), *((action,) for action in self.CALLS)):
            out, err = self.run_one(*argv, '--help')
            self.assertEqual(err, '')
            self.assertIn(' '.join(('usage: garage-audio dsp-linter', *argv)), out)
        self.assertIn('Read-only: writes nothing', ' '.join(self.run_one('--help')[0].split()))

    def test_unreadable_files_are_status_1(self):
        broken = [(self.directory / 'gone.json', 'file_unreadable'), (self.directory, 'file_unreadable'),
                  (self.file('not JSON'), 'invalid_file'), (self.file('[' * 100_000), 'invalid_file'),
                  (self.file(' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)), 'invalid_file')]
        for action in self.CALLS:
            for path, code in broken:
                with self.subTest(action=action, path=path.name):
                    self.assertEqual(self.json_one(action, path, status=1)['error']['code'], code)
            for data in (b'\xff{', b'', b' ' * (cli.MAX_ADVISOR_INPUT_BYTES + 1)):
                self.assertEqual(self.json_one(action, '-', stdin=data, status=1)['error']['code'], 'invalid_file')
            out, err = self.run_one(action, self.directory / 'gone.json', status=1)
            self.assertEqual(out, '')
            self.assertIn('[file_unreadable]', err)

    def test_usage_errors_are_status_2(self):
        for action, (_, value) in self.CALLS.items():
            path = self.file(value)
            for argv in ((), (path, '--input', path)):
                self.assertEqual(self.json_one(action, *argv, status=2)['error']['code'], 'missing_parameter')
                out, err = self.run_one(action, *argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('[missing_parameter]', err)
            for argv in ((action, path, path), (action, path, '--in', 'x'), (action, path, '--apply')):
                out, err = self.run_one(*argv, status=2)
                self.assertEqual(out, '')
                self.assertIn('usage:', err)
        for argv in ((), ('apply',)):
            out, err = self.run_one(*argv, status=2)
            self.assertEqual(out, '')
            self.assertIn('usage:', err)

    def test_the_same_as_lint_dsp(self):
        def lint(*argv):
            out = io.StringIO()
            with mock.patch.object(sys, 'argv', ['garage-audio', 'lint-dsp', *map(str, argv)]), \
                    contextlib.redirect_stdout(out):
                return cli.main(), out.getvalue()

        for config in (self.GOOD, self.BAD, self.COVERED, {}):
            path = self.file(config)
            status = lint('check', path)[0]
            for more in ((), ('--json',)):
                for action, value, files in (('check', {'config': config}, (path,)), ('diff', {
                        'before_config': config, 'after_config': config}, (path, path))):
                    with self.subTest(action=action, config=str(config)[:200], more=more):
                        self.assertEqual((status, self.run_one(action, self.file(value), *more, status=status)[0]),
                                         lint(action, *files, *more))
        path = self.file(self.COVERED)
        self.assertEqual((0, self.run_one('response', self.file({'config': self.COVERED}))[0]), lint('response', path))
        self.assertEqual((1, self.run_one('check', self.file({'config': self.GOOD, **self.OPTIONS}), status=1)[0]),
                         lint('check', self.file(self.GOOD), '--speaker-mode', 'biamp', '--tweeter-channel', 0,
                              '--tweeter-channel', 'horn', '--tweeter-hpf-floor', 900, '--ported-sub-channel', 1,
                              '--port-tuning-hz', 30, '--max-gain-db', -1, '--sample-rate', 44_100))

    def test_the_same_as_the_harness(self):
        with tempfile.TemporaryDirectory(prefix='garage-automation-') as root:
            store = Store(Path(root).resolve())
            self.addCleanup(store.close)
            for action, (_, value) in self.CALLS.items():
                with self.subTest(action):
                    self.assertEqual(self.json_one(action, self.file(value)),
                                     store.execute(self.OPERATIONS[action], value, None))

    def test_an_unsafe_result_is_status_1(self):
        for action, value in self.UNSAFE:
            with self.subTest(action=action, value=str(value)[:200]):
                report = self.json_one(action, self.file(value), status=1)
                self.assertIs(report['ok'], False)
                self.assertNotIn('error', report)
                self.assertEqual(report, self.CALLS[action][0](value))

    def test_a_configuration_without_a_response_is_status_1(self):
        path = self.file({'config': {}})
        self.assertEqual(self.json_one('response', path, status=1)['error']['code'], 'invalid_config')
        out, err = self.run_one('response', path, status=1)
        self.assertEqual(out, '')
        self.assertIn('[invalid_config]', err)

    def test_null_is_not_given(self):
        value = {'config': self.GOOD, 'max_gain_db': None, 'speaker_mode': None}
        self.assertEqual(self.json_one('check', self.file(value)), dl.lint_dsp_config(self.GOOD))

    def test_refused_values_are_status_2(self):
        for action, value, code in self.REFUSED:
            with self.subTest(action=action, value=str(value)[:200]):
                self.assertEqual(self.json_one(action, self.file(value), status=2)['error']['code'], code)
                out, err = self.run_one(action, self.file(value), status=2)
                self.assertEqual(out, '')
                self.assertIn(f'[{code}]', err)

    def test_the_contract_describes_the_command(self):
        contract = (ROOT / 'API_CONTRACT.md').read_text(encoding='utf-8')
        section = re.split(r'\n##+ ', contract.split('### DSP configuration lint operations\n')[1])[0]
        for part in ('`garage-audio dsp-linter check`', '`response`', '`diff`', 'lint-dsp`', 'read-only'):
            self.assertIn(part, section)


# ---- agent harness -------------------------------------------------------------------------------
JUDGE = {'sample_rate_hz', 'speaker_mode', 'tweeter_channels', 'tweeter_hpf_floor_hz', 'ported_sub_channels',
         'port_tuning_hz', 'max_gain_db'}
REQUIRED = {'dsp_lint.check': {'config'}, 'dsp_lint.chain_response': {'config'},
            'dsp_lint.diff': {'before_config', 'after_config'}}
OPTIONAL = {'dsp_lint.check': JUDGE, 'dsp_lint.chain_response': {'sample_rate_hz', 'frequencies_hz'},
            'dsp_lint.diff': JUDGE}


class Harness(Case):
    GOOD, BAD = limited(gain(-6)), limited(peaking(3))
    ARGUMENTS = {'dsp_lint.check': {'config': GOOD}, 'dsp_lint.chain_response': {'config': GOOD},
                 'dsp_lint.diff': {'before_config': GOOD, 'after_config': GOOD}}

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='garage-automation-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / 'state'
        self.root.mkdir(mode=0o700)
        self.store = Store(self.root)
        self.addCleanup(self.store.close)
        network = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        self.stored = self.files()

    def files(self):
        return sorted((str(path.relative_to(self.root)), path.read_bytes() if path.is_file() else None)
                      for path in self.root.rglob('*'))

    def run_op(self, operation, **args):
        """The result; nothing is stored, and the arguments stay as they are."""
        before = repr(args)
        result = self.harmless(self.store.execute(operation, args, None))
        self.assertEqual(repr(args), before)
        self.assertEqual(self.files(), self.stored)
        return result

    def invalid(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(ValueError) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(str(caught.exception), 'Invalid agent operation arguments')

    def failure(self, operation, **args):
        with self.subTest(operation=operation, args=str(args)[:200]), self.assertRaises(AgentFailure) as caught:
            self.store.execute(operation, args, None)
        self.assertEqual(caught.exception.code, 'invalid_request')

    def test_exactly_the_documented_operations(self):
        for names in (SCHEMAS, OPERATION_SCHEMAS):
            self.assertEqual({name for name in names if name.startswith('dsp_lint')}, set(REQUIRED))
        contract = (ROOT / 'API_CONTRACT.md').read_text()
        for name, required in REQUIRED.items():
            with self.subTest(name):
                schema = OPERATION_SCHEMAS[name]
                check_schema(schema)
                self.assertIs(schema['additionalProperties'], False)
                self.assertEqual(set(schema['required']), required)
                self.assertEqual(set(schema['properties']), required | OPTIONAL[name])
                row, = [line for line in contract.splitlines() if line.startswith(f'| `{name}` |')]
                keys = re.search(r'`\{([\w,]+)\}` \|$', row)[1].split(',')
                self.assertEqual(set(self.run_op(name, **self.ARGUMENTS[name])), set(keys))

    def test_results_are_those_of_the_module(self):
        options = {'tweeter_channels': [0], 'tweeter_hpf_floor_hz': 1000, 'max_gain_db': -3, 'sample_rate_hz': 44_100}
        self.assertEqual(self.run_op('dsp_lint.check', config=self.GOOD, **options),
                         dl.lint_dsp_config(self.GOOD, **options))
        self.assertEqual(self.run_op('dsp_lint.chain_response', config=self.GOOD, frequencies_hz=[100]),
                         dl.analyze_chain_response(self.GOOD, frequencies_hz=[100]))
        self.assertEqual(self.run_op('dsp_lint.diff', before_config=self.GOOD, after_config=self.BAD, **options),
                         dl.diff_dsp_configs(self.GOOD, self.BAD, **options))

    def test_unsafe_configurations_are_results(self):
        for config in (self.BAD, {}, {'pipeline': 1}, limited(gain(NAN)), chain(gain(-6))):
            self.assertEqual(self.run_op('dsp_lint.check', config=config)['verdict'], 'fail')
            self.assertEqual(self.run_op('dsp_lint.diff', before_config=self.GOOD, after_config=config)['verdict'], 'fail')

    def test_refusals(self):
        for name, args in self.ARGUMENTS.items():
            self.invalid(name, **args, unknown=1)
            self.invalid(name, **args, applied=True)
            for field in args:
                self.invalid(name, **{key: value for key, value in args.items() if key != field})
                for value in (None, [], 'x', 1, True):
                    self.invalid(name, **{**args, field: value})
            for value in (*BAD_NUMBERS, 7999, 768_001, None):
                self.invalid(name, **args, sample_rate_hz=value)
        for name in ('dsp_lint.check', 'dsp_lint.diff'):
            args = self.ARGUMENTS[name]
            for field, values in {'tweeter_hpf_floor_hz': (799, 20_001, True, NAN), 'port_tuning_hz': (4, 201, True),
                                  'max_gain_db': (13, -61, True, INF), 'speaker_mode': ('5.1', None, 1),
                                  'tweeter_channels': ([], [True], [-1], [64], [''], 0, None)}.items():
                for value in values:
                    self.invalid(name, **args, **{field: value})
            self.failure(name, **args, tweeter_channels=[0], ported_sub_channels=[0])
        for value in ([], [True], [NAN], ['100'], [0], 100, None, [100] * 513):
            self.invalid('dsp_lint.chain_response', config=self.GOOD, frequencies_hz=value)
        self.failure('dsp_lint.chain_response', config=self.GOOD, frequencies_hz=[30_000])
        self.failure('dsp_lint.chain_response', config={})

    def test_a_result_marked_as_applied_is_never_returned(self):
        for change in ({'applied': True}, {'live_sound_changed': True}):
            report = {**dl.lint_dsp_config(self.GOOD), **change}
            with mock.patch.object(dl, 'lint_dsp_config', return_value=report), \
                    self.assertRaises(AgentFailure) as caught:
                self.store.execute('dsp_lint.check', {'config': self.GOOD}, None)
            self.assertEqual(caught.exception.code, 'safety_violation')


# ---- repository ----------------------------------------------------------------------------------
class Repository(Case):
    PAGE = ROOT / 'docs/dsp-linter.md'

    def test_the_synthetic_runner_has_this_file(self):
        names = re.findall(r"^    '(\w+\.py)',$", (ROOT / 'scripts/run-synthetic-tests').read_text(), re.MULTILINE)
        self.assertEqual(names.count(Path(__file__).name), 1)

    def test_the_commands_in_the_documentation(self):
        """Every command that is followed by its output prints that, with the files that the page shows."""
        text = self.PAGE.read_text()
        files = dict(re.findall(r'<!-- file: ([\w-]+\.json) -->\n+```json\n(.*?)```', text, re.DOTALL))
        examples = re.findall(r'<!-- output: exit (\d) -->\n+```sh\ngarage-audio (.*?)\n```\n+```text\n(.*?)```', text,
                              re.DOTALL)
        self.assertEqual({shlex.split(command)[1] for _, command, _ in examples}, {'check', 'response', 'diff'})
        with tempfile.TemporaryDirectory(prefix='garage-automation-') as directory:
            for name, content in files.items():
                (Path(directory) / name).write_text(content)
            for status, command, shown in examples:
                argv = [str(Path(directory) / word) if word in files else word for word in shlex.split(command)]
                out = io.StringIO()
                with self.subTest(command), mock.patch.object(sys, 'argv', ['garage-audio', *argv]), \
                        contextlib.redirect_stdout(out):
                    self.assertEqual(cli.main(), int(status))
                    self.assertEqual(out.getvalue(), shown + dl.SAFETY_RULE + '\n')

    def test_the_operations_in_the_documentation(self):
        examples = re.findall(r'<!-- example: (dsp_lint\.\w+) -->\n+```json\n(.*?)```.*?```json\n(.*?)```',
                              self.PAGE.read_text(), re.DOTALL)
        self.assertEqual({name for name, *_ in examples}, set(REQUIRED))
        with tempfile.TemporaryDirectory(prefix='garage-automation-') as root:
            store = Store(Path(root).resolve())
            self.addCleanup(store.close)
            for name, args, shown in examples:
                with self.subTest(name):
                    self.contains(store.execute(name, json.loads(args), None), json.loads(shown))

    def contains(self, result, shown):
        if isinstance(shown, dict):
            for key, value in shown.items():
                self.contains(result[key], value)
        elif isinstance(shown, list) and shown and isinstance(shown[0], dict):
            self.assertEqual(len(result), len(shown))
            for one, other in zip(result, shown):
                self.contains(one, other)
        else:
            self.assertEqual(result, shown)

    def test_the_links_in_the_documentation(self):
        text = self.PAGE.read_text()
        anchors = {re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
                   for title in re.findall(r'^#+ (.+)$', text, re.MULTILINE)}
        for target in re.findall(r'\]\(([^)]+)\)', text):
            path, _, anchor = target.partition('#')
            with self.subTest(target):
                self.assertTrue((self.PAGE.parent / path).is_file() if path else anchor in anchors)


if __name__ == '__main__':
    unittest.main()
