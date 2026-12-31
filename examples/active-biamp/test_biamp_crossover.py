#!/usr/bin/env python3
"""Tests of verify_biamp_crossover.py. Standard library only: no network, no audio device.

    python3 -m unittest discover -s examples/active-biamp -p 'test_*.py' -v
"""
import ast
import contextlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'examples' / 'active-biamp' / 'verify_biamp_crossover.py'
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import audio_config, audio_device, crossover_advisor, dsp_linter  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verifier = load('verify_biamp_crossover', SCRIPT)
yaml_reader = load('lint_dsp_config', ROOT / 'examples' / 'dsp-linter' / 'lint_dsp_config.py')

# Preset: (status, the checks that are no PASS). Written by hand.
EXPECTED = {
    'bookshelf-2way-lr4': ('PASS', {}),
    'pa-horn-12in-three-car-shop': ('PASS', {}),
    'active-2way-sub-usb-dac': ('PASS', {}),
    'lr2-inverted-tweeter': ('PASS', {}),
    'lr2-not-inverted': ('WARN', {'summing_polarity': 'WARN'}),
    'no-protection-cap': ('WARN', {'protection_cap': 'WARN'}),
    'tweeter-hpf-600hz': ('FAIL', {'tweeter_highpass': 'FAIL'}),
    'no-tweeter-hpf': ('FAIL', {'tweeter_highpass': 'FAIL', 'tweeter_resonance': 'FAIL'}),
    'dome-lr2-1000hz': ('FAIL', {'tweeter_resonance': 'FAIL'}),
    'party-without-limits': ('FAIL', {'limiter': 'FAIL', 'limiter_order': 'WARN', 'play_cap': 'FAIL'})}
HORN, SUB, LR2 = 'pa-horn-12in-three-car-shop', 'active-2way-sub-usb-dac', 'lr2-inverted-tweeter'
ERROR = r'\Aerror: [^\n]+\n\Z'


def run(*args, **more):
    more = {'cwd': ROOT, 'stdout': subprocess.PIPE, **more}
    return subprocess.run([sys.executable, str(SCRIPT), *args], stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          text=True, timeout=120, **more)


def call(*args):
    """(exit status, stdout, stderr) of main() in this process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = verifier.main(list(args))
        except SystemExit as error:
            code = error.code
    return code, out.getvalue(), err.getvalue()


def refuse_constant(name):
    raise AssertionError(f'{name} in the JSON')


def data(*args):
    code, out, err = call('--json', *args)
    if err:
        raise AssertionError(err)
    result = json.loads(out, parse_constant=refuse_constant)
    if code != result['exit_code'] or code != (result['status'] == 'FAIL'):
        raise AssertionError(f"exit {code} with status {result['status']}")
    return result


def sub(*args):
    return data('--preset', SUB, *args)


def item(result, name):
    return next(entry for entry in result['checks'] if entry['name'] == name)


def state(result, name):
    return item(result, name)['status']


def add_cases(prefix, cases):
    """Class decorator: one test method per case, which is (name, function of the test case)."""
    def decorate(cls):
        for name, function in cases:
            method = f"test_{prefix}_{re.sub(r'[^0-9a-zA-Z]+', '_', name).strip('_')}"
            if hasattr(cls, method):
                raise AssertionError(f'two tests are called {method}')
            setattr(cls, method, function)
        return cls
    return decorate


def state_cases(name, rows):
    """Cases of one check: (title, arguments, status)."""
    def case(args, status):
        return lambda self: self.assertEqual(state(data(*args), name), status)
    return [(title, case(args, status)) for title, args, status in rows]


# ---- presets -------------------------------------------------------------------------------------
def preset_case(name):
    def test(self):
        status, trouble = EXPECTED[name]
        done = run('--preset', name)
        self.assertEqual((done.returncode, done.stderr), (int(status == 'FAIL'), ''))
        self.assertEqual(done.stdout.splitlines()[-1], f'Status: {status}')
        result = data('--preset', name)
        self.assertEqual((result['preset'], result['status'], result['expected_status']), (name, status, status))
        self.assertEqual({entry['name']: entry['status'] for entry in result['checks'] if entry['status'] != 'PASS'},
                         trouble)
    return test


def snippet_case(name):
    def test(self):
        code, text, err = call('--preset', name, '--emit-yaml')
        self.assertEqual((code, err), (int(EXPECTED[name][0] == 'FAIL'), ''))
        self.check_snippet(text, data('--preset', name, '--emit-yaml'))
    return test


@add_cases('preset', [(name, preset_case(name)) for name in EXPECTED])
class Presets(unittest.TestCase):
    def test_the_tests_know_every_preset(self):
        self.assertEqual({name: entry['expected'] for name, entry in verifier.PRESETS.items()},
                         {name: status for name, (status, _) in EXPECTED.items()})

    def test_default_preset(self):
        self.assertEqual(call(), call('--preset', 'bookshelf-2way-lr4'))

    def test_list(self):
        code, out, err = call('--list-presets')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual([line.split()[:2] for line in out.splitlines()],
                         [[name, status] for name, (status, _) in EXPECTED.items()])
        self.assertEqual(out.count('(default)'), 1)

    def test_list_as_json(self):
        listing = json.loads(call('--list-presets', '--json')[1])
        self.assertEqual({name: entry['expected_status'] for name, entry in listing['presets'].items()},
                         {name: status for name, (status, _) in EXPECTED.items()})
        self.assertIn(listing['default'], listing['presets'])

    def test_all(self):
        code, out, err = call('--all')
        self.assertEqual((code, err), (1, ''))
        self.assertTrue(out.endswith('Status: FAIL\n'))
        for name, (status, _) in EXPECTED.items():
            self.assertIn(call('--preset', name)[1].strip(), out)
            self.assertIn(f'  {status:<6}{name}\n', out)

    def test_all_as_json(self):
        result = data('--all')
        self.assertEqual(result['presets'], [data('--preset', name) for name in EXPECTED])

    def test_all_passes_without_a_failing_preset(self):
        presets = verifier.PRESETS
        try:
            verifier.PRESETS = {name: presets[name] for name, (status, _) in EXPECTED.items() if status != 'FAIL'}
            self.assertEqual(data('--all')['status'], 'WARN')
        finally:
            verifier.PRESETS = presets


# ---- tweeter protection --------------------------------------------------------------------------
NO_FS = ('--tweeter-fs-hz', 'unknown')


def resonance(slope, corner, fs='1000'):
    return '--slope', slope, '--xo-hz', corner, '--tweeter-fs-hz', fs


@add_cases('floor', state_cases('tweeter_highpass', [
    ('exactly 800', ('--xo-hz', '800'), 'PASS'), ('just below 800', ('--xo-hz', '799.999999'), 'FAIL'),
    ('a hair below 800', ('--xo-hz', '799.9999999999'), 'FAIL'), ('just above 800', ('--xo-hz', '800.001'), 'PASS'),
    ('600', ('--xo-hz', '600'), 'FAIL'), ('lowest input', ('--xo-hz', '20'), 'FAIL'),
    ('exactly 8000', ('--xo-hz', '8000'), 'PASS'), ('above 8000', ('--xo-hz', '8000.1'), 'FAIL'),
    ('disabled', ('--no-tweeter-hpf',), 'FAIL'), ('disabled at a good corner', ('--no-tweeter-hpf', '--xo-hz', '4000'),
                                                 'FAIL'),
    ('enabled again', ('--preset', 'no-tweeter-hpf', '--tweeter-hpf-enabled'), 'PASS'),
    ('low Fs does not lower it', ('--xo-hz', '700', '--tweeter-fs-hz', '200'), 'FAIL'),
    ('unknown Fs does not lower it', ('--xo-hz', '700', *NO_FS), 'FAIL')]))
@add_cases('resonance', state_cases('tweeter_resonance', [
    ('LR4 exactly 2 Fs', resonance('LR4', '2000'), 'PASS'), ('LR4 just below 2 Fs', resonance('LR4', '1999.9'), 'WARN'),
    ('LR4 exactly 1.5 Fs', resonance('LR4', '1500'), 'WARN'),
    ('LR4 just below 1.5 Fs', resonance('LR4', '1499.9'), 'FAIL'),
    ('LR8 exactly 2 Fs', resonance('LR8', '2000'), 'PASS'), ('LR8 below 2 Fs', resonance('LR8', '1800'), 'WARN'),
    ('LR8 below 1.5 Fs', resonance('LR8', '1400'), 'FAIL'),
    ('BW4 exactly 2 Fs', resonance('BW4', '2000'), 'PASS'), ('BW4 below 2 Fs', resonance('BW4', '1800'), 'WARN'),
    ('BW4 below 1.5 Fs', resonance('BW4', '1400'), 'FAIL'),
    ('LR2 exactly 2.5 Fs', resonance('LR2', '2500'), 'PASS'),
    ('LR2 just below 2.5 Fs', resonance('LR2', '2499.9'), 'WARN'),
    ('LR2 exactly 2 Fs', resonance('LR2', '2000'), 'WARN'), ('LR2 just below 2 Fs', resonance('LR2', '1999.9'), 'FAIL'),
    ('BW2 exactly 2.5 Fs', resonance('BW2', '2500'), 'PASS'), ('BW2 exactly 2 Fs', resonance('BW2', '2000'), 'WARN'),
    ('BW2 just below 2 Fs', resonance('BW2', '1999.9'), 'FAIL'),
    ('rounding does not decide', resonance('LR2', '2002.75', '801.1'), 'PASS'),
    ('low Fs above the floor', resonance('LR4', '800', '400'), 'PASS'),
    ('unknown Fs', NO_FS, 'WARN'), ('disabled', ('--no-tweeter-hpf',), 'FAIL'),
    ('disabled and unknown Fs', ('--no-tweeter-hpf', *NO_FS), 'FAIL')]))
class TweeterProtection(unittest.TestCase):
    def test_limits_are_those_of_garage_audio(self):
        self.assertEqual(verifier.FLOOR_HZ, 800)
        self.assertEqual(verifier.FLOOR_HZ, audio_config.TWEETER_HIGHPASS_MIN_HZ)
        self.assertEqual(verifier.CEILING_HZ, audio_config.TWEETER_HIGHPASS_MAX_HZ)
        self.assertEqual(crossover_advisor.TWEETER_FS_FACTOR, 2)

    def test_slope_decides_between_warn_and_fail(self):
        for slope, status in (('LR2', 'FAIL'), ('BW2', 'FAIL'), ('LR4', 'WARN'), ('LR8', 'WARN'), ('BW4', 'WARN')):
            with self.subTest(slope=slope):
                self.assertEqual(state(data(*resonance(slope, '1800')), 'tweeter_resonance'), status)

    def test_unknown_fs_says_what_was_checked(self):
        self.assertIn('only the 800 Hz floor was checked', item(data(*NO_FS), 'tweeter_resonance')['message'])

    def test_good_from(self):
        for args, corner in ((resonance('LR2', '3000'), 2500), (resonance('LR4', '3000'), 2000),
                             (resonance('LR4', '3000', '300'), 800), (NO_FS, 800)):
            with self.subTest(args=args):
                self.assertEqual(data(*args)['computed']['tweeter_hpf_good_from_hz'], corner)

    def test_the_slope_of_the_tweeter_counts(self):
        args = ('--woofer-slope', 'LR4')
        self.assertEqual(state(data(*resonance('LR2', '1800'), *args), 'tweeter_resonance'), 'FAIL')


# ---- capacitor -----------------------------------------------------------------------------------
def cap(value, *more):
    """8 ohm at 2000 Hz: the window is 500 to 1000 Hz, which is 39.79 to 19.89 uF."""
    return '--xo-hz', '2000', '--tweeter-ohm', '8', '--protection-cap-uf', value, *more


@add_cases('cap', state_cases('protection_cap', [
    ('inside', cap('22'), 'PASS'), ('corner just inside one octave', cap('19.9'), 'PASS'),
    ('corner just outside one octave', cap('19.8'), 'WARN'), ('corner just inside two octaves', cap('39.7'), 'PASS'),
    ('corner just outside two octaves', cap('39.9'), 'WARN'), ('far too small', cap('1'), 'WARN'),
    ('far too large', cap('1000'), 'WARN'), ('none', ('--no-protection-cap',), 'WARN'),
    ('polyester', cap('22', '--cap-type', 'polyester_film'), 'PASS'),
    ('non polarized electrolytic', cap('22', '--cap-type', 'non_polarized_electrolytic'), 'PASS'),
    ('polarized', cap('22', '--cap-type', 'polarized_electrolytic'), 'FAIL'),
    ('polarized below the floor', ('--xo-hz', '600', '--cap-type', 'polarized_electrolytic'), 'FAIL'),
    ('polarized without a value', ('--no-protection-cap', '--cap-type', 'polarized_electrolytic'), 'FAIL')]))
class Capacitor(unittest.TestCase):
    def test_formula(self):
        for corner, ohm in ((1000, 8), (1250, 6), (400, 16)):
            with self.subTest(corner=corner, ohm=ohm):
                value = verifier.cap_uf(corner, ohm)
                self.assertAlmostEqual(value * 1e-6, 1 / (2 * math.pi * corner * ohm))
                self.assertAlmostEqual(verifier.cap_corner_hz(value, ohm), corner)

    def test_known_value(self):
        self.assertAlmostEqual(verifier.cap_uf(1000, 8), 19.8944, places=4)

    def test_exact_edges_of_the_window_pass(self):
        for corner in (500, 1000):
            with self.subTest(corner=corner):
                self.assertEqual(state(data(*cap(repr(verifier.cap_uf(corner, 8)))), 'protection_cap'), 'PASS')

    def test_corner_of_the_stated_value(self):
        self.assertAlmostEqual(data(*cap('22'))['computed']['stated_cap_corner_hz'], 1e6 / (2 * math.pi * 22 * 8),
                               places=5)
        self.assertIsNone(data('--no-protection-cap')['computed']['stated_cap_corner_hz'])

    def test_the_recommended_value_is_a_good_one(self):
        for corner in range(800, 8001, 175):
            for ohm in (4, 6, 8, 16):
                values = verifier.merge(verifier.DEFAULT_PRESET, {'xo_hz': float(corner), 'tweeter_ohm': float(ohm)})
                best = verifier.recommend_cap(values)
                with self.subTest(corner=corner, ohm=ohm):
                    self.assertEqual(best['source'], 'passive_crossover_advisor')
                    judged = verifier.check_cap({**values, 'protection_cap_uf': best['standard_uf']}, best)
                    self.assertEqual(judged['status'], 'PASS')

    def test_range_of_the_window(self):
        low, high = data(*cap('22'))['computed']['recommended_cap']['range_uf']
        self.assertAlmostEqual(low, 1e6 / (2 * math.pi * 1000 * 8), places=5)
        self.assertAlmostEqual(high, 1e6 / (2 * math.pi * 500 * 8), places=5)

    def test_formula_for_a_crossover_that_the_advisor_refuses(self):
        best = data('--preset', 'tweeter-hpf-600hz')['computed']['recommended_cap']
        self.assertEqual((best['source'], best['standard_uf']), ('formula', None))
        self.assertAlmostEqual(best['exact_uf'], 1e6 / (2 * math.pi * 0.45 * 600 * 8), places=5)

    def test_a_missing_one_gets_a_recommendation(self):
        self.assertIn('film capacitor of 24 uF', item(data('--no-protection-cap'), 'protection_cap')['message'])


# ---- trims ---------------------------------------------------------------------------------------
@add_cases('trim', state_cases('sensitivity_trim', [
    ('needed cut stated', ('--tweeter-trim-db', '-4'), 'PASS'),
    ('too little cut', ('--tweeter-trim-db', '-3.9'), 'WARN'),
    ('no cut', ('--tweeter-trim-db', '0'), 'WARN'), ('tiny boost', ('--woofer-trim-db', '0.001'), 'FAIL'),
    ('tweeter boost', ('--tweeter-trim-db', '3'), 'FAIL'),
    ('boost of the weaker driver', ('--woofer-trim-db', '4', '--tweeter-trim-db', '0'), 'FAIL'),
    ('same extra cut on both', ('--woofer-trim-db', '-3', '--tweeter-trim-db', '-7'), 'PASS'),
    ('3 dB too much cut', ('--tweeter-trim-db', '-7'), 'PASS'),
    ('more than 3 dB too much cut', ('--tweeter-trim-db', '-7.1'), 'WARN'),
    ('needs exactly 24 dB', ('--tweeter-sens-db', '110'), 'PASS'),
    ('needs more than 24 dB', ('--tweeter-sens-db', '110.1'), 'WARN'),
    ('unknown sub sensitivity', ('--topology', '2way-sub', '--sub-xo-hz', '80'), 'WARN'),
    ('sub boost', ('--preset', SUB, '--sub-trim-db', '1'), 'FAIL')]))
class Trims(unittest.TestCase):
    def trims(self, *args):
        return data(*args)['computed']['trims_db']

    def test_horn_is_cut_by_the_difference(self):
        self.assertEqual(self.trims('--preset', HORN), {'tweeter': -13, 'woofer': 0})

    def test_a_more_sensitive_woofer_is_cut(self):
        self.assertEqual(self.trims('--tweeter-sens-db', '88', '--woofer-sens-db', '94'), {'tweeter': 0, 'woofer': -6})

    def test_equal_sensitivity(self):
        self.assertEqual(self.trims('--tweeter-sens-db', '86'), {'tweeter': 0, 'woofer': 0})

    def test_the_sub_is_the_reference(self):
        self.assertEqual(sub()['computed']['trims_db'], {'tweeter': -6, 'woofer': -3, 'sub': 0})

    def test_a_sensitive_sub_is_cut(self):
        self.assertEqual(sub('--sub-sens-db', '96')['computed']['trims_db'], {'tweeter': -3, 'woofer': 0, 'sub': -6})

    def test_needed_trims_are_never_a_boost(self):
        for tweeter in range(80, 113, 4):
            for woofer in range(80, 113, 4):
                trims = verifier.needed_trims(verifier.merge(verifier.DEFAULT_PRESET, {
                    'tweeter_sens_db': float(tweeter), 'woofer_sens_db': float(woofer)}))
                with self.subTest(tweeter=tweeter, woofer=woofer):
                    self.assertEqual(max(trims.values()), 0)
                    self.assertEqual(tweeter + trims['tweeter'], woofer + trims['woofer'])

    def test_limit_is_that_of_garage_audio(self):
        self.assertEqual(crossover_advisor.TRIM_FLOOR_DB, audio_config.ALIGNMENT_LIMITS['trim_db'][0])

    def test_fractions(self):
        self.assertEqual(self.trims('--tweeter-sens-db', '90.3', '--woofer-sens-db', '86.1')['tweeter'], -4.2)


# ---- summing -------------------------------------------------------------------------------------
def polarity(slope, value):
    return '--slope', slope, '--tweeter-polarity', value


@add_cases('polarity', state_cases('summing_polarity', [
    ('LR2 inverted', polarity('LR2', 'inverted'), 'PASS'), ('LR2 normal', polarity('LR2', 'normal'), 'WARN'),
    ('LR4 normal', polarity('LR4', 'normal'), 'PASS'), ('LR4 inverted', polarity('LR4', 'inverted'), 'WARN'),
    ('LR8 normal', polarity('LR8', 'normal'), 'PASS'), ('LR8 inverted', polarity('LR8', 'inverted'), 'WARN'),
    ('BW2 inverted', polarity('BW2', 'inverted'), 'WARN'), ('BW2 normal', polarity('BW2', 'normal'), 'WARN'),
    ('BW4 normal', polarity('BW4', 'normal'), 'WARN'), ('BW4 inverted', polarity('BW4', 'inverted'), 'WARN'),
    ('different slopes', ('--woofer-slope', 'LR2'), 'WARN')]))
@add_cases('match', state_cases('crossover_match', [
    ('same', ('--woofer-lpf-hz', '2500', '--woofer-slope', 'LR4'), 'PASS'),
    ('gap', ('--woofer-lpf-hz', '2000'), 'WARN'), ('overlap', ('--woofer-lpf-hz', '3000'), 'WARN'),
    ('slopes', ('--woofer-slope', 'BW2'), 'WARN'), ('woofer follows', ('--xo-hz', '3000', '--slope', 'LR8'), 'PASS')]))
class Summing(unittest.TestCase):
    def test_sums_at_the_crossover(self):
        for slope, right, level, source in (
                ('LR2', 'inverted', 0, 'phase_advisor'), ('LR4', 'normal', 0, 'phase_advisor'),
                ('LR8', 'normal', 0, 'filter_response'), ('BW2', 'inverted', 3.0103, 'phase_advisor'),
                ('BW4', 'normal', 3.0103, 'phase_advisor')):
            with self.subTest(slope=slope):
                sums = data('--slope', slope)['computed']['summing']
                wrong = {'normal': 'inverted', 'inverted': 'normal'}[right]
                self.assertEqual(verifier.right_polarity(slope), right)
                self.assertEqual({entry['source'] for entry in sums.values()}, {source})
                self.assertAlmostEqual(sums[right]['sum_at_crossover_db'], level, places=3)
                self.assertAlmostEqual(sums[right]['null_depth_db'], 0, places=3)
                self.assertLess(sums[wrong]['sum_at_crossover_db'], -100)

    def test_polarity_agrees_with_the_crossover_advisor(self):
        for slope in crossover_advisor.SLOPES:
            with self.subTest(slope=slope):
                junction = crossover_advisor.advise_crossover('biamp-2way', slope=slope)['junctions']['main_tweeter']
                self.assertEqual(verifier.right_polarity(slope), junction['recommended_polarity'])

    def test_both_sources_agree(self):
        for slope in ('LR2', 'LR4', 'BW2', 'BW4'):
            for lowpass in (2500.0, 2000.0):
                values = verifier.merge('bookshelf-2way-lr4', {'slope': slope, 'woofer_lpf_hz': lowpass})
                for name in ('normal', 'inverted'):
                    with self.subTest(slope=slope, lowpass=lowpass, polarity=name):
                        advised, topologies = verifier.summing(values, name), verifier.phase.TOPOLOGIES
                        try:
                            verifier.phase.TOPOLOGIES = ()
                            own = verifier.summing(values, name)
                        finally:
                            verifier.phase.TOPOLOGIES = topologies
                        self.assertEqual((advised['source'], own['source']), ('phase_advisor', 'filter_response'))
                        for key in ('sum_at_crossover_db', 'null_depth_db'):
                            self.assertAlmostEqual(advised[key], own[key], places=2)

    def test_lr2_is_explained(self):
        message = item(data('--preset', 'lr2-not-inverted'), 'summing_polarity')['message']
        self.assertIn('180 degrees apart', message)
        self.assertIn('set it to inverted', message)

    def test_butterworth_is_explained(self):
        self.assertIn('+3 dB', item(data('--slope', 'BW4'), 'summing_polarity')['message'])

    def test_gap_and_overlap_are_named(self):
        self.assertIn('a gap', item(data('--woofer-lpf-hz', '2000'), 'crossover_match')['message'])
        self.assertIn('an overlap', item(data('--woofer-lpf-hz', '3000'), 'crossover_match')['message'])


# ---- delays, limiters, play cap, sub -------------------------------------------------------------
@add_cases('delay', state_cases('time_alignment', [
    ('zero', ('--tweeter-delay-ms', '0'), 'PASS'), ('exactly 20 ms', ('--tweeter-delay-ms', '20'), 'PASS'),
    ('above 20 ms', ('--tweeter-delay-ms', '20.01'), 'WARN'), ('woofer', ('--woofer-delay-ms', '21'), 'WARN'),
    ('sub', ('--preset', SUB, '--sub-delay-ms', '25'), 'WARN')]))
@add_cases('limiter', state_cases('limiter', [
    ('exactly minus 0.1', ('--limiter-dbfs', '-0.1'), 'PASS'), ('minus 0.09', ('--limiter-dbfs', '-0.09'), 'FAIL'),
    ('zero', ('--limiter-dbfs', '0'), 'FAIL'), ('positive', ('--limiter-dbfs', '3'), 'FAIL'),
    ('exactly minus 12', ('--limiter-dbfs', '-12'), 'PASS'), ('minus 12.01', ('--limiter-dbfs', '-12.01'), 'FAIL'),
    ('woofer alone', ('--woofer-limiter-dbfs', '0'), 'FAIL'),
    ('tweeter alone', ('--tweeter-limiter-dbfs', '-13'), 'FAIL'),
    ('sub alone', ('--preset', SUB, '--sub-limiter-dbfs', '0'), 'FAIL')]))
@add_cases('limiter_order', state_cases('limiter_order', [
    ('equal', ('--limiter-dbfs', '-2'), 'PASS'), ('tweeter higher', ('--tweeter-limiter-dbfs', '-0.5'), 'WARN'),
    ('tweeter lower', ('--tweeter-limiter-dbfs', '-1.1'), 'PASS'),
    ('woofer more sensitive', ('--tweeter-limiter-dbfs', '-0.5', '--woofer-sens-db', '95'), 'PASS')]))
@add_cases('play_cap', state_cases('play_cap', [
    ('exactly 240', ('--play-cap-min', '240'), 'PASS'), ('just above 240', ('--play-cap-min', '240.01'), 'FAIL'),
    ('300', ('--play-cap-min', '300'), 'FAIL'), ('30', ('--play-cap-min', '30'), 'PASS')]))
@add_cases('sub', state_cases('subwoofer', [
    ('40 Hz', ('--preset', SUB, '--sub-xo-hz', '40'), 'PASS'),
    ('39 Hz', ('--preset', SUB, '--sub-xo-hz', '39'), 'WARN'),
    ('200 Hz', ('--preset', SUB, '--sub-xo-hz', '200'), 'PASS'),
    ('201 Hz', ('--preset', SUB, '--sub-xo-hz', '201'), 'WARN'),
    ('no low-pass', ('--topology', '2way-sub'), 'FAIL'),
    ('exactly one octave of woofer', ('--preset', SUB, '--woofer-lpf-hz', '160'), 'PASS'),
    ('less than one octave of woofer', ('--preset', SUB, '--woofer-lpf-hz', '159'), 'FAIL')]))
class Bounds(unittest.TestCase):
    def test_limits_are_those_of_garage_audio(self):
        self.assertEqual(verifier.LIMITER_DBFS, audio_device.LIMITER_DB)
        self.assertEqual(verifier.LIMITER_DBFS, (-12.0, -0.1))
        self.assertEqual(crossover_advisor.MAX_STORED_DELAY_MS, audio_config.ALIGNMENT_LIMITS['delay_ms'][1])
        self.assertEqual(crossover_advisor.MAX_PLAY_MINUTES, 240)

    def test_the_limiter_of_one_way_counts_more(self):
        inputs = sub('--limiter-dbfs', '-2', '--tweeter-limiter-dbfs', '-5')['inputs']
        self.assertEqual([inputs[f'{way}_limiter_dbfs'] for way in ('tweeter', 'woofer', 'sub')], [-5, -2, -2])

    def test_negative_delay_from_python(self):
        for way in ('tweeter', 'woofer'):
            with self.subTest(way=way), self.assertRaisesRegex(verifier.InputError, 'negative'):
                verifier.make_report('bookshelf-2way-lr4', {f'{way}_delay_ms': -0.1})

    def test_no_sub_check_without_a_sub(self):
        result = sub('--topology', '2way')
        self.assertNotIn('subwoofer', [entry['name'] for entry in result['checks']])
        self.assertFalse([key for key in result['inputs'] if key.startswith('sub_')])


# ---- YAML ----------------------------------------------------------------------------------------
BAD = {
    'everything wrong': ('--no-tweeter-hpf', '--xo-hz', '300', '--limiter-dbfs', '6', '--tweeter-trim-db', '9',
                         '--woofer-trim-db', '9', '--play-cap-min', '999'),
    'above 8000': ('--xo-hz', '12000'), 'limiter too low': ('--limiter-dbfs', '-40'),
    'highest Fs': ('--slope', 'LR2', '--tweeter-fs-hz', '3200'), 'unknown Fs at 100': ('--xo-hz', '100', *NO_FS),
    'sub without low-pass': ('--topology', '2way-sub'), 'woofer squeezed': ('--preset', SUB, '--woofer-lpf-hz', '100'),
    'sub too high': ('--preset', SUB, '--sub-xo-hz', '1000', '--woofer-lpf-hz', '1500'),
    'sub boost': ('--preset', SUB, '--sub-trim-db', '6'), 'tiny delay': ('--tweeter-delay-ms', '0.00001')}


def corrected_case(args):
    return lambda self: self.check_snippet(call(*args, '--emit-yaml')[1], data(*args, '--emit-yaml'))


@add_cases('preset', [(name, snippet_case(name)) for name in EXPECTED])
@add_cases('corrected', [(name, corrected_case(args)) for name, args in BAD.items()])
class Snippet(unittest.TestCase):
    def check_snippet(self, text, report):
        """The text is valid, cut-only and safe, whatever the plan was."""
        self.assertEqual(report['camilladsp_yaml'] + '\n', text)
        gains = [float(value) for value in re.findall(r'\bgain(?:_db)?:\s*(\S+)', text)]
        self.assertGreaterEqual(len(gains), 6)
        self.assertLessEqual(max(gains), 0)

        config = yaml_reader.parse_yaml(text)
        self.assertEqual(config['filters'], report['camilladsp']['filters'])
        for step in config['pipeline'][1:]:
            self.assertEqual(config['filters'][step['names'][-1]]['type'], 'Limiter')
        for name, entry in config['filters'].items():
            parameters = entry['parameters']
            if entry['type'] == 'Limiter':
                self.assertTrue(-12 <= parameters['clip_limit'] <= -0.1, name)
            elif entry['type'] == 'Delay':
                self.assertGreaterEqual(parameters['delay'], 0)
        highpass = config['filters']['tweeter_highpass']['parameters']
        self.assertTrue(800 <= highpass['freq'] <= 8000)
        self.assertGreaterEqual(highpass['order'], 2)
        self.assertIn('tweeter_highpass', config['pipeline'][1]['names'])

        linted = dsp_linter.lint_dsp_config(config, speaker_mode='biamp', tweeter_channels=[0, 1])
        self.assertEqual((linted['safe'], linted['violations']), (True, []))
        self.assertIn(f"# Status of the plan: {report['status']}\n", text)

    def test_the_corrected_plan_has_no_fail(self):
        for name, args in BAD.items():
            with self.subTest(name=name):
                values = verifier.build_parser().parse_args(args)
                preset = values.preset or verifier.DEFAULT_PRESET
                given = {key: value for key, value in vars(values).items() if key in verifier.BASE
                         or key == 'limiter_dbfs'}
                merged = verifier.merge(preset, given)
                needed = verifier.needed_trims(merged)
                trims = {way: (needed[way] or 0.0) if merged[f'{way}_trim_db'] is None else merged[f'{way}_trim_db']
                         for way in verifier.ways(merged)}
                fixed, _ = verifier.safe_values(merged, needed, trims)
                fixed.update(tweeter_hpf_enabled=True, play_cap_min=120.0)
                if fixed['topology'] == '2way':
                    fixed = {key: value for key, value in fixed.items() if not key.startswith('sub_')}
                self.assertNotEqual(verifier.make_report(preset, fixed)['status'], 'FAIL')

    def test_changes_are_listed(self):
        text = call('--preset', 'no-tweeter-hpf', '--xo-hz', '600', '--limiter-dbfs', '0', '--emit-yaml')[1]
        for line in ('# CHANGED: tweeter high-pass: enabled', '# CHANGED: tweeter high-pass in Hz: now 1800, not 600',
                     '# CHANGED: woofer low-pass in Hz: now 1800, not 600',
                     '# CHANGED: tweeter limiter in dBFS: now -0.1, not 0', '# FAIL tweeter_highpass: '):
            self.assertIn(line, text)

    def test_a_plan_without_a_fail_is_not_changed(self):
        for name, (status, _) in EXPECTED.items():
            if status != 'FAIL':
                with self.subTest(name=name):
                    self.assertEqual(data('--preset', name)['camilladsp']['changes'], [])

    def test_stated_values_are_copied(self):
        filters = data('--preset', LR2, '--tweeter-delay-ms', '0.25')['camilladsp']['filters']
        self.assertEqual(filters['tweeter_highpass']['parameters'],
                         {'type': 'LinkwitzRileyHighpass', 'freq': 3000, 'order': 2})
        self.assertEqual(filters['woofer_lowpass']['parameters'],
                         {'type': 'LinkwitzRileyLowpass', 'freq': 3000, 'order': 2})
        self.assertEqual(filters['tweeter_trim']['parameters'], {'gain': -4, 'inverted': True})
        self.assertIs(filters['woofer_trim']['parameters']['inverted'], False)
        self.assertEqual(filters['tweeter_delay']['parameters']['delay'], 0.25)
        self.assertEqual(filters['tweeter_limiter']['parameters']['clip_limit'], -3)

    def test_sub_filters(self):
        chains = sub()['camilladsp']['chains']
        self.assertEqual(chains['sub'], ['sub_lowpass', 'sub_trim', 'sub_delay', 'sub_limiter'])
        self.assertEqual(chains['woofer'][:2], ['woofer_highpass', 'woofer_lowpass'])
        self.assertNotIn('woofer_highpass', data()['camilladsp']['filters'])

    def test_all(self):
        code, out, err = call('--all', '--emit-yaml')
        self.assertEqual((code, err), (1, ''))
        self.assertEqual(out[:-1].split('\n---\n'),
                         [call('--preset', name, '--emit-yaml')[1][:-1] for name in EXPECTED])

    def test_only_with_the_option(self):
        self.assertNotIn('camilladsp_yaml', data())
        self.assertNotIn('pipeline:', call()[1])

    def test_no_exponents(self):
        self.assertEqual([verifier.yaml_scalar(value) for value in (0.00001, 2000.0, -0.1, True, 4, 'ms')],
                         ['0.00001', '2000.0', '-0.1', 'true', '4', 'ms'])


# ---- output and options --------------------------------------------------------------------------
class Output(unittest.TestCase):
    def test_overrides(self):
        for name, text, value in (
                ('xo_hz', '2200', 2200), ('slope', 'LR8', 'LR8'), ('woofer_lpf_hz', '2100', 2100),
                ('woofer_slope', 'BW4', 'BW4'), ('tweeter_fs_hz', '700', 700), ('tweeter_ohm', '4', 4),
                ('protection_cap_uf', '33', 33), ('cap_type', 'polyester_film', 'polyester_film'),
                ('tweeter_sens_db', '95', 95), ('woofer_sens_db', '90', 90), ('sub_sens_db', '91', 91),
                ('tweeter_trim_db', '-5', -5), ('woofer_trim_db', '-1', -1), ('sub_trim_db', '-2', -2),
                ('tweeter_polarity', 'inverted', 'inverted'), ('tweeter_delay_ms', '0.5', 0.5),
                ('woofer_delay_ms', '0.6', 0.6), ('sub_delay_ms', '0.7', 0.7), ('tweeter_limiter_dbfs', '-7', -7),
                ('woofer_limiter_dbfs', '-8', -8), ('sub_limiter_dbfs', '-9', -9), ('sub_xo_hz', '90', 90),
                ('play_cap_min', '60', 60), ('topology', '2way-sub', '2way-sub')):
            with self.subTest(name=name):
                result = sub(verifier.option(name), text)
                self.assertEqual(result['inputs'][name], value)
                self.assertEqual(result['overrides'], {name: value})

    def test_changed_options_are_shown_as_written(self):
        out = call('--no-tweeter-hpf', '--no-protection-cap', '--xo-hz', '3000')[1]
        self.assertIn('Changed by options: --no-tweeter-hpf, --no-protection-cap, --xo-hz\n', out)

    def test_json_and_format_json_are_the_same(self):
        self.assertEqual(call('--json'), call('--format', 'json'))
        self.assertEqual(call('--json'), call('--format', 'json', '--json'))

    def test_format_text_is_the_default(self):
        self.assertEqual(call(), call('--format', 'text'))

    def test_text_and_json_say_the_same(self):
        for name in EXPECTED:
            with self.subTest(name=name):
                (code, out, _), result = call('--preset', name), data('--preset', name)
                self.assertEqual(code, result['exit_code'])
                for entry in result['checks']:
                    self.assertIn(f"  [{entry['status']}] {entry['name']}: {entry['message']}\n", out)

    def test_json_keys(self):
        self.assertEqual(set(data('--emit-yaml')), {
            'schema_version', 'applied', 'preset', 'about', 'expected_status', 'overrides', 'status', 'exit_code',
            'inputs', 'computed', 'checks', 'camilladsp', 'notes', 'safety_note', 'camilladsp_yaml'})
        self.assertIs(data()['applied'], False)

    def test_status_is_the_worst_check(self):
        for args in ((), ('--no-protection-cap',), ('--no-protection-cap', '--no-tweeter-hpf')):
            result = data(*args)
            self.assertEqual(result['status'], verifier.worst(entry['status'] for entry in result['checks']))

    def test_presets_are_not_changed(self):
        before = json.dumps(verifier.PRESETS)
        call('--all', '--emit-yaml')
        call(*BAD['everything wrong'], '--emit-yaml')
        self.assertEqual(json.dumps(verifier.PRESETS), before)

    def test_help(self):
        code, out, err = call('--help')
        self.assertEqual((code, err), (0, ''))
        for part in ('PASS from 2.5 * Fs, WARN from 2.0 * Fs', 'PASS from 2.0 * Fs, WARN from 1.5 * Fs', 'below 800 Hz',
                     '--emit-yaml', 'Exit status'):
            self.assertIn(part, out)

    def test_extreme_values_stay_finite(self):
        for args in (('--xo-hz', '20', '--woofer-lpf-hz', '20000', '--tweeter-ohm', '0.1'),
                     ('--xo-hz', '20000', '--woofer-lpf-hz', '20', '--tweeter-ohm', '200', '--slope', 'LR8'),
                     ('--protection-cap-uf', '0.01', '--tweeter-fs-hz', '20'),
                     ('--protection-cap-uf', '10000', '--tweeter-fs-hz', '3200'),
                     ('--limiter-dbfs=-1e300', '--play-cap-min', '1e6')):
            with self.subTest(args=args):
                data(*args, '--emit-yaml')


INVALID = {
    'unknown preset': ('--preset', 'nope'), 'unknown flag': ('--nope',), 'abbreviated flag': ('--tweeter-fs', '900'),
    'positional': ('extra',), 'missing value': ('--xo-hz',), 'unknown slope': ('--slope', 'LR3'),
    'lower case slope': ('--slope', 'lr4'), 'unknown woofer slope': ('--woofer-slope', 'BW3'),
    'format': ('--format', 'xml'), 'topology': ('--topology', '3way'), 'polarity': ('--tweeter-polarity', 'flipped'),
    'cap type': ('--cap-type', 'tantalum'), 'xo nan': ('--xo-hz', 'nan'), 'xo inf': ('--xo-hz', 'inf'),
    'xo overflow': ('--xo-hz', '1e999'), 'xo negative': ('--xo-hz', '-2500'), 'xo 0': ('--xo-hz', '0'),
    'xo text': ('--xo-hz', 'high'), 'xo empty': ('--xo-hz', ''), 'xo underscore': ('--xo-hz', '2_500'),
    'xo too high': ('--xo-hz', '20001'), 'xo line break': ('--xo-hz', 'a\nb'), 'line break in flag': ('--a\nb',),
    'fs 0': ('--tweeter-fs-hz', '0'), 'fs nan': ('--tweeter-fs-hz', 'nan'), 'fs negative': ('--tweeter-fs-hz', '-900'),
    'fs too high': ('--tweeter-fs-hz', '3201'), 'ohm 0': ('--tweeter-ohm', '0'), 'ohm nan': ('--tweeter-ohm', 'nan'),
    'cap 0': ('--protection-cap-uf', '0'), 'cap negative': ('--protection-cap-uf', '-10'),
    'cap twice': ('--protection-cap-uf', '10', '--no-protection-cap'),
    'sensitivity nan': ('--tweeter-sens-db', 'nan'), 'sensitivity too high': ('--woofer-sens-db', '131'),
    'trim inf': ('--tweeter-trim-db=-inf',), 'delay negative': ('--tweeter-delay-ms', '-0.1'),
    'woofer delay negative': ('--woofer-delay-ms', '-1'), 'delay nan': ('--tweeter-delay-ms', 'nan'),
    'delay inf': ('--tweeter-delay-ms', 'inf'), 'limiter nan': ('--limiter-dbfs', 'nan'),
    'limiter minus inf': ('--limiter-dbfs=-inf',), 'limiter text': ('--tweeter-limiter-dbfs', 'off'),
    'play cap 0': ('--play-cap-min', '0'), 'play cap negative': ('--play-cap-min', '-1'),
    'play cap inf': ('--play-cap-min', 'inf'), 'hpf on and off': ('--tweeter-hpf-enabled', '--no-tweeter-hpf'),
    'sub crossover without a sub': ('--sub-xo-hz', '80'), 'sub sensitivity without a sub': ('--sub-sens-db', '90'),
    'sub option after removing the sub': ('--preset', SUB, '--topology', '2way', '--sub-trim-db', '-1'),
    'json and text': ('--json', '--format', 'text'), 'all and preset': ('--all', '--preset', LR2),
    'all and override': ('--all', '--xo-hz', '2000'), 'list and all': ('--list-presets', '--all'),
    'list and override': ('--list-presets', '--xo-hz', '2000'), 'list and yaml': ('--list-presets', '--emit-yaml')}


def invalid_case(args):
    def test(self):
        code, out, err = call(*args)
        self.assertEqual((code, out), (2, ''))
        self.assertRegex(err, ERROR)
    return test


@add_cases('invalid', [(name, invalid_case(args)) for name, args in INVALID.items()])
class Invalid(unittest.TestCase):
    def test_in_a_process(self):
        for name in ('xo nan', 'unknown preset', 'delay negative', 'sub crossover without a sub', 'all and override'):
            with self.subTest(name=name):
                done = run(*INVALID[name])
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertRegex(done.stderr, ERROR)

    def test_control_characters_are_removed(self):
        self.assertNotIn('\x1b', call('--preset', '\x1b[31mred')[2])


class Process(unittest.TestCase):
    def closed_pipe(self, *args):
        """The exit status and stderr with a stdout that nobody reads."""
        reader, writer = os.pipe()
        os.close(reader)
        try:
            done = run(*args, stdout=writer)
        finally:
            os.close(writer)
        return done.returncode, done.stderr

    def test_closed_pipe_keeps_the_status(self):
        for args, code in (((), 0), (('--no-tweeter-hpf',), 1), (('--all', '--json'), 1), (('--emit-yaml',), 0),
                           (('--list-presets',), 0), (('--help',), 0)):
            with self.subTest(args=args):
                self.assertEqual(self.closed_pipe(*args), (code, ''))

    def test_reader_that_stops_after_a_line(self):
        with subprocess.Popen([sys.executable, str(SCRIPT), '--all', '--json'], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            self.assertEqual(process.stdout.readline(), b'{\n')
            process.stdout.close()
            self.assertEqual(process.stderr.read(), b'')
            self.assertEqual(process.wait(60), 1)

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs /dev/full')
    def test_output_that_cannot_be_written(self):
        with open('/dev/full', 'w', encoding='ascii') as full:
            done = run(stdout=full)
        self.assertEqual(done.returncode, 2)
        self.assertRegex(done.stderr, ERROR)

    def test_other_directory_and_nothing_written(self):
        with tempfile.TemporaryDirectory() as folder:
            for args in ((), ('--json',), ('--emit-yaml',), ('--list-presets',)):
                with self.subTest(args=args):
                    done = run(*args, cwd=folder)
                    self.assertEqual((done.returncode, done.stderr), (0, ''))
                    self.assertEqual(done.stdout, call(*args)[1])
            self.assertEqual(os.listdir(folder), [])

    def test_the_folder_of_the_script_is_unchanged(self):
        def listing():
            return sorted((str(path), path.stat().st_mtime_ns) for path in SCRIPT.parent.rglob('*'))
        before, source = listing(), SCRIPT.read_bytes()
        run('--all', '--emit-yaml')
        self.assertEqual((listing(), SCRIPT.read_bytes()), (before, source))


class Source(unittest.TestCase):
    def test_imports(self):
        names = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names.update(entry.name for entry in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module)
        self.assertEqual(names, {'argparse', 'json', 'math', 'os', 'pathlib', 're', 'sys', 'garage_audio',
                                 'garage_audio.limiter_advisor'})

    def test_opens_only_the_null_device(self):
        calls = [ast.unparse(node) for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8')))
                 if isinstance(node, ast.Call) and re.search(r'open|write|unlink|mkdir|remove', ast.unparse(node.func))]
        self.assertEqual(calls, ['os.open(os.devnull, os.O_WRONLY)'])

    def test_no_values_of_a_host(self):
        for path in (SCRIPT, Path(__file__)):
            with self.subTest(path=path.name):
                text = path.read_text(encoding='utf-8')
                self.assertNotRegex(text, r'/(home|Users|root)/' r'\w')
                self.assertNotRegex(text, r'\b\d{1,3}(\.\d{1,3}){3}\b')
                self.assertNotRegex(text, r'\w\.(local|lan)\b')
                self.assertNotIn(str(ROOT), text)
                self.assertTrue(text.isascii())


if __name__ == '__main__':
    unittest.main()
