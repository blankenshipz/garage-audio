"""Tests of the passive crossover Zobel, L-pad and shout damping engine. Synthetic: no sound, no device, no network."""
import ast
import copy
import json
import math
import re
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from garage_audio import passive_crossover_network_engine as network
from garage_audio import passive_crossover_zobel_engine as engine
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = 'garage_audio.passive_crossover_zobel_engine'
DOC = ROOT / 'docs' / 'passive-crossover-zobel-engine.md'
SHOUTY = 'passive_8in_high_inductance_no_zobel_trimmed'
ZOBEL = 'passive_6in_with_zobel_clean'
BIAMP = 'active_biamp_2way_tweeter_protected'
HORN = 'hot_horn_tweeter_6db_lpad_matched'
SAFE = (SHOUTY, ZOBEL, BIAMP, HORN)
UNSAFE = ('unsafe_boost_crossover_dip', 'unsafe_500hz_tweeter_crossover')
Error = engine.PassiveCrossoverZobelError
SWEEP = [{'woofer_re_ohm': re_ohm, 'woofer_le_mh': le_mh, 'crossover_hz': freq}
         for re_ohm in (1.5, 3.2, 6.0, 16.0, 32.0) for le_mh in (0.01, 0.3, 1.2, 6.0, 10.0)
         for freq in (800.0, 2500.0, 8000.0)]


def cli(*args):
    return subprocess.run([sys.executable, '-m', MODULE, *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


def scalar(text):
    if text.startswith('['):
        return [scalar(item) for item in text[1:-1].split(', ')]
    try:
        return json.loads(text)
    except ValueError:
        return text


def parse_yaml(text):
    """The subset of YAML that the engine writes, so that the text itself is what gets checked."""
    lines = [(len(line) - len(line.lstrip()), line.strip()) for line in text.splitlines()]

    def block(at, indent):
        if lines[at][1].startswith('- '):
            items = []
            while at < len(lines) and lines[at][0] == indent and lines[at][1].startswith('- '):
                lines[at] = (indent + 2, lines[at][1][2:])
                item, at = block(at, indent + 2)
                items.append(item)
            return items, at
        found = {}
        while at < len(lines) and lines[at][0] == indent and not lines[at][1].startswith('- '):
            key, _, value = lines[at][1].partition(':')
            assert key not in found, key
            at += 1
            if value:
                found[key] = scalar(value.strip())
            else:
                found[key], at = block(at, lines[at][0])
        return found, at

    config, end = block(0, 0)
    assert end == len(lines), lines[end]
    return config


def gains(config):
    found = [item['parameters']['gain'] for item in config['filters'].values() if 'gain' in item['parameters']]
    return found + [source['gain'] for mixer in config.get('mixers', {}).values()
                    for target in mixer['mapping'] for source in target['sources']]


class ImpedanceTests(unittest.TestCase):
    def test_reactance_is_exact(self):
        self.assertAlmostEqual(engine.analyze()['x_l_ohm'], 2 * math.pi * 2500 * 0.0012, places=12)

    def test_impedance_is_exact(self):
        report = engine.analyze()
        self.assertAlmostEqual(report['z_woofer_at_xo_ohm'], math.sqrt(36 + (6 * math.pi) ** 2), places=10)

    def test_rise_ratio_is_exact(self):
        report = engine.analyze()
        self.assertAlmostEqual(report['z_rise_ratio'], math.sqrt(36 + (6 * math.pi) ** 2) / 6, places=10)

    def test_impedance_over_the_whole_range(self):
        for values in SWEEP:
            with self.subTest(values):
                reactance = 2 * math.pi * values['crossover_hz'] * values['woofer_le_mh'] / 1000
                expected = math.hypot(values['woofer_re_ohm'], reactance)
                report = engine.analyze(**values)
                self.assertAlmostEqual(report['z_woofer_at_xo_ohm'], expected, places=9)
                self.assertAlmostEqual(report['z_rise_ratio'], expected / values['woofer_re_ohm'], places=9)

    def test_ratio_is_never_below_one(self):
        self.assertTrue(all(engine.woofer_impedance(**values)[2] >= 1 for values in SWEEP))

    def test_impedance_rises_with_frequency(self):
        found = [engine.woofer_impedance(6, 1, freq)[1] for freq in (800, 1600, 3200, 6400)]
        self.assertEqual(found, sorted(found))


class ZobelTests(unittest.TestCase):
    def test_resistor_is_exact(self):
        self.assertEqual(engine.analyze()['zobel']['r_z_ohm'], 7.5)

    def test_capacitor_is_exact(self):
        self.assertAlmostEqual(engine.analyze()['zobel']['c_z_uf'], 0.0012 / 7.5 ** 2 * 1e6, places=10)

    def test_network_over_the_whole_range(self):
        for values in SWEEP:
            resistor, capacitor = engine.zobel_network(values['woofer_re_ohm'], values['woofer_le_mh'])
            self.assertAlmostEqual(resistor, 1.25 * values['woofer_re_ohm'], places=12)
            self.assertAlmostEqual(capacitor * resistor ** 2 / 1000, values['woofer_le_mh'], places=10)

    def test_agrees_with_the_network_engine(self):
        resistor, farad = network.zobel_values(6.0, 1.2)
        self.assertAlmostEqual(engine.zobel_network(6.0, 1.2)[0], resistor, places=12)
        self.assertAlmostEqual(engine.zobel_network(6.0, 1.2)[1], farad * 1e6, places=9)

    def test_values_do_not_depend_on_the_crossover(self):
        self.assertEqual(engine.analyze(crossover_hz=1000)['zobel']['c_z_uf'], engine.analyze()['zobel']['c_z_uf'])

    def test_the_network_flattens_the_impedance(self):
        resistor, capacitor = engine.zobel_network(6.0, 1.2)
        for freq in (800, 2500, 8000):
            omega = 2 * math.pi * freq
            coil, zobel = complex(6, omega * 0.0012), complex(resistor, -1e6 / (omega * capacitor))
            self.assertLess(abs(coil * zobel / (coil + zobel)), 1.35 * 6)

    def test_recommended_and_installed(self):
        self.assertEqual([engine.analyze()['zobel'][key] for key in ('recommended', 'installed')], [True, False])
        self.assertEqual([engine.analyze(ZOBEL)['zobel'][key] for key in ('recommended', 'installed')], [False, True])


class ShoutTests(unittest.TestCase):
    def test_formula(self):
        report = engine.analyze()
        self.assertAlmostEqual(report['shout_peak_db'], 20 * math.log10(math.sqrt(report['z_rise_ratio'])), places=12)

    def test_formula_over_the_whole_range(self):
        for values in SWEEP:
            report = engine.analyze(**values)
            ratio = report['z_rise_ratio']
            expected = min(6.0, 20 * math.log10(min(2.0, math.sqrt(ratio)))) if ratio > 1.35 else 0.0
            self.assertAlmostEqual(report['shout_peak_db'], expected, places=12)

    def test_capped_at_six(self):
        self.assertEqual(engine.shout_peak(4.0), 6.0)
        self.assertEqual(engine.shout_peak(1000.0), 6.0)
        self.assertEqual(engine.analyze(woofer_le_mh=10)['shout_peak_db'], 6.0)

    def test_threshold_is_exclusive(self):
        self.assertEqual(engine.shout_peak(1.35), 0.0)
        self.assertGreater(engine.shout_peak(1.3501), 1.3)

    def test_zero_with_a_zobel(self):
        self.assertEqual(engine.analyze(has_zobel_installed=True)['shout_peak_db'], 0.0)

    def test_zero_in_biamp_mode(self):
        self.assertEqual(engine.analyze(active_biamp_mode=True)['shout_peak_db'], 0.0)

    def test_zero_for_a_low_inductance(self):
        report = engine.analyze(woofer_le_mh=0.2)
        self.assertLess(report['z_rise_ratio'], 1.35)
        self.assertEqual(report['shout_peak_db'], 0.0)

    def test_trim_is_the_negative_peak(self):
        report = engine.analyze()
        self.assertEqual(report['shout_trim'], {'type': 'Peaking', 'freq_hz': 2500.0, 'q': 1.0,
                                                'gain_db': -report['shout_peak_db']})

    def test_trim_is_never_a_boost(self):
        for values in SWEEP:
            report = engine.analyze(**values)
            if report['shout_peak_db'] >= 1.2:
                self.assertEqual(report['shout_trim']['gain_db'], -report['shout_peak_db'])
                self.assertLessEqual(report['shout_trim']['gain_db'], 0)
            else:
                self.assertIsNone(report['shout_trim'])

    def test_trim_is_in_the_configuration(self):
        report = engine.analyze()
        parameters = report['camilladsp_config']['filters']['shout_trim']['parameters']
        self.assertEqual(parameters, {'type': 'Peaking', 'freq': 2500.0, 'q': 1.0, 'gain': -report['shout_peak_db']})

    def test_the_chain_really_falls_by_the_peak(self):
        report = engine.analyze()
        response = analyze_chain_response(report['camilladsp_config'], frequencies_hz=[100.0, 2500.0])
        low, crossover = response['channels'][0]['magnitude_db']
        self.assertAlmostEqual(crossover, -report['shout_peak_db'], places=3)
        self.assertAlmostEqual(low, 0.0, delta=0.05)

    def test_no_peaking_filter_without_a_shout(self):
        for name in (ZOBEL, BIAMP, HORN):
            self.assertNotIn('shout_trim', engine.build_camilladsp_config(name)['filters'])


class LpadTests(unittest.TestCase):
    LOSSES = (0.1, 1.0, 3.0, 6.0, 10.0, 15.0, 20.0)

    def test_values_are_exact(self):
        for loss in self.LOSSES:
            for load in (1.5, 4.0, 6.0, 8.0, 32.0):
                with self.subTest(loss=loss, load=load):
                    k = 10 ** (loss / 20)
                    pad = engine.analyze(tweeter_attenuation_db=loss, tweeter_re_ohm=load)['lpad']
                    self.assertAlmostEqual(pad['r_series_ohm'], load * (k - 1) / k, places=9)
                    self.assertAlmostEqual(pad['r_parallel_ohm'] * (k - 1), load, places=9)

    def test_constant_impedance(self):
        for loss in self.LOSSES:
            for load in (1.5, 4.0, 6.0, 8.0, 32.0):
                pad = engine.analyze(tweeter_attenuation_db=loss, tweeter_re_ohm=load)['lpad']
                series, parallel = pad['r_series_ohm'], pad['r_parallel_ohm']
                self.assertAlmostEqual(series + parallel * load / (parallel + load), load, delta=1e-9)
                self.assertAlmostEqual(pad['input_impedance_ohm'], load, delta=1e-9)
                self.assertIs(pad['constant_impedance_verified'], True)

    def test_the_tweeter_really_gets_the_attenuation(self):
        for loss in self.LOSSES:
            series, parallel = engine.lpad_network(6.0, loss)
            load = parallel * 6 / (parallel + 6)
            self.assertAlmostEqual(20 * math.log10(load / (series + load)), -loss, places=9)

    def test_none_at_zero(self):
        self.assertIsNone(engine.analyze()['lpad'])

    def test_a_vanishing_attenuation_does_not_overflow(self):
        for loss in (5e-324, 1e-300, 1e-12):
            self.assertIsNone(engine.lpad_network(6.0, loss))

    def test_a_tiny_attenuation_keeps_the_identity(self):
        self.assertIs(engine.analyze(tweeter_attenuation_db=1e-6)['lpad']['constant_impedance_verified'], True)

    def test_agrees_with_the_network_engine(self):
        for ours, theirs in zip(engine.lpad_network(6.0, 6.0), network.lpad_values(6.0, 6.0)):
            self.assertAlmostEqual(ours, theirs, places=10)

    def test_horn_preset(self):
        pad = engine.analyze(HORN)['lpad']
        self.assertAlmostEqual(pad['r_series_ohm'], 2.99, places=2)
        self.assertAlmostEqual(pad['r_parallel_ohm'], 6.03, places=2)


class ProtectionCapacitorTests(unittest.TestCase):
    def test_corner_is_never_below_the_floor(self):
        for freq in range(800, 8001, 100):
            corner, _ = engine.protection_capacitor(6.0, freq)
            self.assertGreaterEqual(corner, 800.0)
            self.assertEqual(corner, max(800.0, freq / 2))

    def test_capacitor_is_exact(self):
        for freq in (800, 1600, 2000, 8000):
            for load in (1.5, 6.0, 32.0):
                guard = engine.analyze(crossover_hz=freq, tweeter_re_ohm=load)['tweeter_protection']
                self.assertAlmostEqual(guard['c_prot_uf'], 1e6 / (2 * math.pi * load * guard['f_prot_hz']), places=9)

    def test_always_reported_but_only_required_in_biamp_mode(self):
        self.assertEqual([engine.analyze(name)['tweeter_protection']['required'] for name in SAFE],
                         [False, False, True, False])
        self.assertTrue(all(engine.analyze(name)['tweeter_protection']['c_prot_uf'] > 0 for name in SAFE))

    def test_biamp_preset(self):
        guard = engine.analyze(BIAMP)['tweeter_protection']
        self.assertEqual(guard['f_prot_hz'], 1000.0)
        self.assertAlmostEqual(guard['c_prot_uf'], 26.526, places=3)


class FlagTests(unittest.TestCase):
    def test_shouty_preset(self):
        self.assertEqual(engine.analyze(SHOUTY)['flags'], [
            'UNCOMPENSATED_INDUCTANCE_SHOUT_TRIMMED', 'ZOBEL_NETWORK_RECOMMENDED',
            'NO_POSITIVE_CROSSOVER_BOOST_VERIFIED'])

    def test_zobel_preset(self):
        self.assertEqual(engine.analyze(ZOBEL)['flags'],
                         ['IMPEDANCE_WELL_CONTROLLED', 'NO_POSITIVE_CROSSOVER_BOOST_VERIFIED'])

    def test_biamp_preset(self):
        self.assertEqual(engine.analyze(BIAMP)['flags'], [
            'IMPEDANCE_WELL_CONTROLLED', 'ACTIVE_BIAMP_TWEETER_GUARD_ACTIVE', 'NO_POSITIVE_CROSSOVER_BOOST_VERIFIED'])

    def test_horn_preset(self):
        self.assertEqual(engine.analyze(HORN)['flags'], [
            'IMPEDANCE_WELL_CONTROLLED', 'LPAD_SIZED_FOR_TWEETER_MATCH', 'NO_POSITIVE_CROSSOVER_BOOST_VERIFIED'])

    def test_controlled_and_trimmed_exclude_each_other(self):
        for values in SWEEP:
            flags = engine.analyze(**values)['flags']
            self.assertNotEqual('IMPEDANCE_WELL_CONTROLLED' in flags, 'UNCOMPENSATED_INDUCTANCE_SHOUT_TRIMMED' in flags)
            self.assertIn('NO_POSITIVE_CROSSOVER_BOOST_VERIFIED', flags)


class EnclosureTests(unittest.TestCase):
    def test_sealed_default(self):
        self.assertEqual(engine.analyze()['subsonic_highpass_hz'], 20.0)

    def test_ported_default_is_the_floor(self):
        for tuning, floor in ((10, 18.0), (24, 18.0), (30, 22.5), (45, 33.75), (200, 150.0)):
            self.assertEqual(engine.subsonic_floor_hz(tuning), floor)
            self.assertEqual(engine.analyze(enclosure_type='ported', fb_hz=tuning)['subsonic_highpass_hz'], floor)

    def test_ported_below_the_floor_is_refused(self):
        for tuning, corner in ((20, 17.9), (45, 33.7)):
            with self.assertRaisesRegex(Error, '^sub_hpf_hz: '):
                engine.analyze(enclosure_type='ported', fb_hz=tuning, sub_hpf_hz=corner)

    def test_ported_at_and_above_the_floor(self):
        for corner in (33.75, 40):
            report = engine.analyze(enclosure_type='ported', fb_hz=45, sub_hpf_hz=corner)
            self.assertEqual(report['camilladsp_config']['filters']['subsonic_highpass']['parameters']['freq'], corner)

    def test_ported_without_tuning_is_refused(self):
        with self.assertRaisesRegex(Error, '^fb_hz: '):
            engine.analyze(enclosure_type='ported')

    def test_unknown_enclosure_is_refused(self):
        for value in ('horn', '', None, 1, ['ported']):
            with self.assertRaisesRegex(Error, '^enclosure_type: '):
                engine.analyze(enclosure_type=value)

    def test_ported_biamp_passes_the_linter(self):
        report = engine.analyze(BIAMP, enclosure_type='ported', fb_hz=40)
        self.assertEqual(report['linter'], {'verdict': 'pass', 'safe': True, 'violations': [], 'warnings': []})


class RefusalTests(unittest.TestCase):
    def outside(self, name, *values):
        for value in values:
            with self.subTest(name=name, value=value), self.assertRaisesRegex(Error, f'^{name}: '):
                engine.analyze(**{name: value})

    def inside(self, name, *values):
        for value in values:
            self.assertEqual(engine.analyze(**{name: value})['inputs'][name], value)

    def test_boost(self):
        self.outside('boost_crossover_dip', True)

    def test_crossover(self):
        self.outside('crossover_hz', 0, 500, 799.99, 8000.01, -2500)
        self.inside('crossover_hz', 800, 8000)

    def test_woofer_resistance(self):
        self.outside('woofer_re_ohm', 0, 1.49, 32.01)
        self.inside('woofer_re_ohm', 1.5, 32)

    def test_tweeter_resistance(self):
        self.outside('tweeter_re_ohm', 0, 1.49, 32.01)
        self.inside('tweeter_re_ohm', 1.5, 32)

    def test_inductance(self):
        self.outside('woofer_le_mh', 0, 0.0099, 10.01)
        self.inside('woofer_le_mh', 0.01, 10)

    def test_attenuation(self):
        self.outside('tweeter_attenuation_db', -0.01, 20.01)
        self.inside('tweeter_attenuation_db', 0, 20)

    def test_limiter(self):
        self.outside('limiter_db', -12.01, -0.09, 0, 3)
        self.inside('limiter_db', -12, -0.1)

    def test_nan_infinity_and_huge_integers(self):
        for name in engine.LIMITS:
            self.outside(name, math.nan, math.inf, -math.inf, 10 ** 400)

    def test_bools_and_texts_are_no_numbers(self):
        for name in engine.LIMITS:
            self.outside(name, True, False, '6', [6])

    def test_none_is_no_number(self):
        for name in set(engine.LIMITS) - {'fb_hz', 'sub_hpf_hz'}:
            self.outside(name, None)

    def test_numbers_and_texts_are_no_bools(self):
        for name in engine.FLAG_FIELDS:
            self.outside(name, 0, 1, 'false', None)

    def test_unknown_field_and_preset(self):
        with self.assertRaisesRegex(Error, '^gain_db: '):
            engine.analyze(gain_db=3)
        for name in ('nope', '', 5, ['x']):
            with self.assertRaisesRegex(Error, '^preset: '):
                engine.analyze(name)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            for call in (engine.analyze, engine.build_camilladsp_config, engine.render_yaml):
                with self.assertRaises(Error):
                    call(name)

    def test_a_tampered_configuration_is_refused(self):
        good = engine.build_camilladsp_config()
        for change in (lambda c: c['filters']['shout_trim']['parameters'].update(gain=0.1),
                       lambda c: c['pipeline'][0]['names'].remove('output_limiter'),
                       lambda c: c['pipeline'][0]['names'].reverse()):
            config = copy.deepcopy(good)
            change(config)
            with self.assertRaisesRegex(Error, '^config: '):
                engine._assert_config_safe(config, {})


class ConfigTests(unittest.TestCase):
    def test_linter_passes_every_safe_preset(self):
        for name in SAFE:
            with self.subTest(name):
                lint = lint_dsp_config(engine.build_camilladsp_config(name), **engine.lint_options(name))
                self.assertEqual((lint['verdict'], lint['safe'], lint['violations'], lint['warnings']),
                                 ('pass', True, [], []))

    def test_linter_passes_the_emitted_text(self):
        for name in SAFE:
            config = parse_yaml(engine.render_yaml(name))
            self.assertEqual(config, engine.build_camilladsp_config(name))
            self.assertEqual(lint_dsp_config(config, **engine.lint_options(name))['verdict'], 'pass')

    def test_linter_options(self):
        self.assertEqual(engine.lint_options(SHOUTY), {})
        self.assertEqual(engine.lint_options(BIAMP), {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]})
        self.assertEqual(engine.lint_options(ZOBEL), {'ported_sub_channels': [0, 1], 'port_tuning_hz': 45.0})

    def test_no_gain_is_positive(self):
        for values in [*SWEEP, {'active_biamp_mode': True}]:
            self.assertTrue(all(gain <= 0 for gain in gains(engine.build_camilladsp_config(**values))))

    def test_limiter_is_last_on_every_output(self):
        for name in SAFE:
            config = engine.build_camilladsp_config(name, limiter_db=-2.5)
            last = {channel: step['names'][-1] for step in config['pipeline'] if step['type'] == 'Filter'
                    for channel in step['channels']}
            self.assertEqual(last, dict.fromkeys(range(config['devices']['playback']['channels']), 'output_limiter'))
            self.assertEqual(config['filters']['output_limiter'],
                             {'type': 'Limiter', 'parameters': {'clip_limit': -2.5, 'soft_clip': False}})

    def test_tweeter_highpass_only_in_biamp_mode(self):
        for freq in (800, 2000, 8000):
            config = engine.build_camilladsp_config(BIAMP, crossover_hz=freq)
            self.assertEqual(config['filters']['tweeter_highpass']['parameters']['freq'], freq)
            self.assertEqual(config['pipeline'][-1]['channels'], [2, 3])
            self.assertIn('tweeter_highpass', config['pipeline'][-1]['names'])
        for name in (SHOUTY, ZOBEL, HORN):
            self.assertNotIn('tweeter_highpass', engine.build_camilladsp_config(name)['filters'])

    def test_every_filter_is_used(self):
        for name in SAFE:
            config = engine.build_camilladsp_config(name)
            used = {item for step in config['pipeline'] for item in step.get('names', [])}
            self.assertEqual(used, set(config['filters']))

    def test_devices_are_placeholders(self):
        devices = engine.build_camilladsp_config()['devices']
        self.assertEqual([devices[side]['device'] for side in ('capture', 'playback')],
                         ['hw:CAPTURE_PLACEHOLDER', 'hw:PLAYBACK_PLACEHOLDER'])

    def test_presets_are_not_changed_by_use(self):
        before = copy.deepcopy((engine.PRESETS, engine.DEFAULTS))
        engine.analyze(ZOBEL, crossover_hz=3000)['inputs']['crossover_hz'] = 1
        self.assertEqual((engine.PRESETS, engine.DEFAULTS), before)


class CommandLineTests(unittest.TestCase):
    def refused(self, *args):
        for output in ((), ('--json',), ('--emit-yaml',)):
            result = cli(*args, *output)
            self.assertEqual((result.returncode, result.stdout), (2, ''), args)
            self.assertTrue(result.stderr.startswith('refused: '), result.stderr)
            self.assertEqual(result.stderr.count('\n'), 1)

    def test_default_preset(self):
        result = cli()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertIn(f'Preset: {SHOUTY}\n', result.stdout)
        self.assertIn('-5.18 dB at 2500 Hz', result.stdout)

    def test_safe_presets(self):
        for name in SAFE:
            self.assertEqual(cli('--preset', name).returncode, 0)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            self.refused('--preset', name)

    def test_unknown_preset(self):
        self.refused('--preset', 'nope')

    def test_refused_values(self):
        for args in (['--boost-crossover-dip'], ['--crossover-hz', '799'], ['--crossover-hz', '8001'],
                     ['--woofer-re-ohm', '1.4'], ['--woofer-re-ohm', '33'], ['--tweeter-re-ohm', '1.4'],
                     ['--tweeter-re-ohm', '33'], ['--woofer-le-mh', '0.001'], ['--woofer-le-mh', '11'],
                     ['--tweeter-attenuation-db', '-1'], ['--tweeter-attenuation-db', '21'], ['--limiter-db', '0'],
                     ['--limiter-db', '-13'], ['--enclosure-type', 'ported'], ['--enclosure-type', 'horn'],
                     ['--enclosure-type', 'ported', '--fb-hz', '40', '--sub-hpf-hz', '29'],
                     ['--crossover-hz', 'nan'], ['--woofer-le-mh', 'inf']):
            with self.subTest(args):
                result = cli(*args)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertTrue(result.stderr.startswith('refused: '), result.stderr)

    def test_wrong_arguments(self):
        for args in (['--nope'], ['--crossover-hz', 'high'], ['--json', '--emit-yaml']):
            self.assertEqual(cli(*args).returncode, 2)

    def test_list_presets(self):
        result = cli('--list-presets')
        self.assertEqual(result.returncode, 0)
        self.assertEqual([line.split()[:2] for line in result.stdout.splitlines()],
                         [[name, 'safe'] for name in SAFE] + [[name, 'unsafe'] for name in UNSAFE])
        listed = json.loads(cli('--list-presets', '--json').stdout)
        self.assertEqual([item['name'] for item in listed], [*SAFE, *UNSAFE])

    def test_json(self):
        for name in SAFE:
            result = cli('--preset', name, '--json')
            report = json.loads(result.stdout, parse_constant=self.fail)
            self.assertEqual(report, engine.analyze(name))
            self.assertEqual(report['linter'], {'verdict': 'pass', 'safe': True, 'violations': [], 'warnings': []})

    def test_json_fields(self):
        self.assertEqual(set(json.loads(cli('--json').stdout)), {
            'schema_version', 'safe', 'preset', 'inputs', 'x_l_ohm', 'z_woofer_at_xo_ohm', 'z_rise_ratio', 'zobel',
            'shout_peak_db', 'shout_trim', 'lpad', 'tweeter_protection', 'subsonic_highpass_hz', 'flags', 'linter',
            'camilladsp_config'})

    def test_yaml(self):
        for name in SAFE:
            result = cli('--preset', name, '--emit-yaml')
            self.assertEqual((result.returncode, result.stdout), (0, engine.render_yaml(name)))

    def test_every_field_is_an_option(self):
        report = json.loads(cli(
            '--woofer-re-ohm', '4', '--woofer-le-mh', '2', '--crossover-hz', '3000', '--has-zobel-installed',
            '--tweeter-re-ohm', '5', '--tweeter-attenuation-db', '3', '--active-biamp-mode', '--limiter-db', '-3',
            '--enclosure-type', 'ported', '--fb-hz', '40', '--sub-hpf-hz', '35', '--no-boost-crossover-dip',
            '--json').stdout)
        self.assertEqual(report['inputs'], {
            'woofer_re_ohm': 4, 'woofer_le_mh': 2, 'crossover_hz': 3000, 'has_zobel_installed': True,
            'tweeter_re_ohm': 5, 'tweeter_attenuation_db': 3, 'active_biamp_mode': True, 'limiter_db': -3,
            'enclosure_type': 'ported', 'fb_hz': 40, 'sub_hpf_hz': 35, 'boost_crossover_dip': False})

    def test_a_flag_of_a_preset_can_be_switched_off(self):
        result = cli('--preset', ZOBEL, '--no-has-zobel-installed')
        self.assertIn('UNCOMPENSATED_INDUCTANCE_SHOUT_TRIMMED', result.stdout)
        self.assertIn(f'Preset: {ZOBEL} with changed values', result.stdout)


class RepositoryTests(unittest.TestCase):
    def test_registered_in_the_synthetic_runner(self):
        text = (ROOT / 'scripts' / 'run-synthetic-tests').read_text(encoding='utf-8')
        found = re.search(r"^TESTS = (\((?:[^()#'\"]|#[^\n]*|'[^'\n]*'|\"[^\"\n]*\")*\))", text, re.M)
        TESTS = ast.literal_eval(found[1])
        self.assertIn('passive_crossover_zobel_engine.py', TESTS)

    def test_only_the_standard_library_and_this_package(self):
        tree = ast.parse(Path(engine.__file__).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertTrue(all(item.name in sys.stdlib_module_names for item in node.names))
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual((node.level, node.module), (1, 'dsp_linter'))

    def test_preset_names(self):
        self.assertEqual(tuple(engine.PRESETS), (*SAFE, *UNSAFE))
        self.assertIn(engine.DEFAULT_PRESET, SAFE)

    def test_the_guide_shows_the_real_output(self):
        blocks = re.findall(r'```sh\n(python3 -m [^\n]+)\n```\n+```(?:text|yaml)\n(.*?)```',
                            DOC.read_text(encoding='utf-8'), re.S)
        self.assertGreaterEqual(len(blocks), 5)
        for command, output in blocks:
            with self.subTest(command):
                result = cli(*shlex.split(command)[3:])
                self.assertEqual(result.stdout + result.stderr, output)

    def test_the_guide_names_every_preset_flag_and_field(self):
        text = DOC.read_text(encoding='utf-8')
        flags = {flag for name in SAFE for flag in engine.analyze(name)['flags']}
        for word in (*engine.PRESETS, *flags, *engine.DEFAULTS):
            self.assertIn(f'`{word}`', text)


if __name__ == '__main__':
    unittest.main()
