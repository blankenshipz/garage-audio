"""The crossover power split engine: filters, spectra, shares, flags, trim, refusals, CamillaDSP YAML, command line.

Synthetic only: nothing here opens a device or a network socket, and all values are made up. Run it with
PYTHONPATH=. python3 -B tests/crossover_power_split_engine.py.
"""
import ast
import contextlib
import io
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
from garage_audio import crossover_power_split_engine as cps
from garage_audio.dsp_linter import analyze_chain_response, lint_dsp_config

MODULE = ROOT / 'garage_audio/crossover_power_split_engine.py'
GUIDE = ROOT / 'docs/crossover-power-split-engine.md'
MUSIC_SAFE = 'three_way_80hz_2400hz_lr4_music_safe'
OVERLOAD = 'two_way_low_1200hz_lr2_tweeter_overload'
EDM = 'edm_three_way_sub_heavy_power_split'
HORN = 'high_fs_horn_tweeter_resonance_warn'
FLAGS = {MUSIC_SAFE: ['CROSSOVER_POWER_SPLIT_SAFE'], OVERLOAD: ['TWEETER_THERMAL_OVERLOAD'],
         EDM: ['CROSSOVER_POWER_SPLIT_SAFE'], HORN: ['TWEETER_RESONANCE_PROXIMITY_WARN']}
UNSAFE = ('unsafe_tweeter_hpf_500hz', 'unsafe_allow_tweeter_overload')
NUMBERS = [name for name, value in cps.DEFAULTS.items() if type(value) is float]


def run(*args):
    """(status, stdout, stderr) of the command line."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = cps.main(list(args))
        except SystemExit as stop:
            status = stop.code
    return status, out.getvalue(), err.getvalue()


def db(power):
    return 10 * math.log10(power)


class Filters(unittest.TestCase):
    def test_levels_at_the_corner(self):
        for name, level in {'LR2': 0.25, 'LR4': 0.25, 'BW2': 0.5, 'BW4': 0.5}.items():
            self.assertAlmostEqual(cps.highpass_power(1000, 1000, name), level)
            self.assertAlmostEqual(cps.lowpass_power(1000, 1000, name), level)

    def test_slopes_per_octave(self):
        for name, slope in {'LR2': 12.04, 'BW2': 12.04, 'LR4': 24.08, 'BW4': 24.08}.items():
            step = db(cps.highpass_power(20, 5000, name)) - db(cps.highpass_power(10, 5000, name))
            self.assertAlmostEqual(step, slope, places=1)

    def test_butterworth_is_power_complementary(self):
        for name in ('BW2', 'BW4'):
            for freq in (50, 700, 1000, 9000):
                self.assertAlmostEqual(cps.highpass_power(freq, 1000, name) + cps.lowpass_power(freq, 1000, name), 1)

    def test_linkwitz_riley_is_amplitude_complementary(self):
        for name in ('LR2', 'LR4'):
            for freq in (50, 700, 1000, 9000):
                self.assertAlmostEqual(math.sqrt(cps.highpass_power(freq, 1000, name))
                                       + math.sqrt(cps.lowpass_power(freq, 1000, name)), 1)

    def test_steeper_slope_leaks_less_below_the_corner(self):
        for freq in (30, 300, 900):
            self.assertLess(cps.highpass_power(freq, 1000, 'LR4'), cps.highpass_power(freq, 1000, 'LR2'))
            self.assertLess(cps.highpass_power(freq, 1000, 'BW4'), cps.highpass_power(freq, 1000, 'BW2'))


class Spectra(unittest.TestCase):
    def test_pink_is_flat_per_octave(self):
        self.assertEqual({cps.program_octave_power(freq, 'pink_noise') for freq in (20, 1000, 20000)}, {1.0})

    def test_music_power_per_hz_peaks_in_the_bass(self):
        peak = max(range(20, 20000), key=lambda freq: cps.program_octave_power(freq, 'iec_268_1_music') / freq)
        self.assertEqual(peak, 69)

    def test_music_falls_above_1_khz(self):
        levels = [cps.program_octave_power(freq, 'iec_268_1_music') for freq in (1000, 2000, 4000, 8000, 16000)]
        self.assertEqual(levels, sorted(levels, reverse=True))
        self.assertLess(db(levels[-1]), -12)

    def test_edm_bass_is_elevated(self):
        for freq in (45, 60, 90):
            self.assertGreater(db(cps.program_octave_power(freq, 'bass_heavy_edm')
                                  / cps.program_octave_power(1000, 'bass_heavy_edm')), 6)

    def test_unknown_spectrum(self):
        with self.assertRaises(cps.CrossoverPowerSplitError):
            cps.program_octave_power(100, 'white')


class Shares(unittest.TestCase):
    def test_everything_sums_up(self):
        for ways in cps.WAYS:
            for topology in cps.TOPOLOGIES:
                for spectrum in cps.SPECTRA:
                    with self.subTest(ways=ways, topology=topology, spectrum=spectrum):
                        report = cps.evaluate(ways=ways, topology=topology, spectrum=spectrum, total_system_watts=137.0)
                        rows = report['drivers'].values()
                        self.assertEqual(tuple(report['drivers']), cps.WAYS[ways])
                        self.assertAlmostEqual(sum(row['share'] for row in rows), 1, places=12)
                        self.assertAlmostEqual(sum(row['share_pct'] for row in rows), 100, places=10)
                        self.assertAlmostEqual(sum(row['delivered_w'] for row in rows), 137, places=9)

    def test_pink_butterworth_closed_form(self):
        # The integral of x^4 / (1 + x^4) d(ln x) is ln(1 + x^4) / 4.
        low, high = (20 / 2000) ** 4, (20000 / 2000) ** 4
        expected = (math.log1p(high) - math.log1p(low)) / 4 / math.log(1000)
        share = cps.power_shares(ways=2, topology='BW2', spectrum='pink_noise', tweeter_hpf_hz=2000.0)['tweeter']
        self.assertAlmostEqual(share, expected, places=5)

    def test_higher_crossover_unloads_the_tweeter(self):
        for ways in cps.WAYS:
            for topology in cps.TOPOLOGIES:
                for spectrum in cps.SPECTRA:
                    with self.subTest(ways=ways, topology=topology, spectrum=spectrum):
                        found = [cps.power_shares(ways=ways, topology=topology, spectrum=spectrum,
                                                  tweeter_hpf_hz=float(freq))['tweeter']
                                 for freq in (800, 1000, 1200, 1800, 2500, 3500, 6000, 12000)]
                        self.assertTrue(all(a > b for a, b in zip(found, found[1:])), found)

    def test_higher_sub_crossover_loads_the_sub(self):
        found = [cps.power_shares(sub_lpf_hz=float(freq))['sub'] for freq in (40, 60, 80, 120, 200)]
        self.assertEqual(found, sorted(found))

    def test_steeper_slope_puts_less_power_below_the_crossover(self):
        for spectrum in cps.SPECTRA:
            for shallow, steep in (('LR2', 'LR4'), ('BW2', 'BW4')):
                a, b = (cps.evaluate(topology=name, spectrum=spectrum)['tweeter_below_crossover_w']
                        for name in (shallow, steep))
                self.assertLess(b, a)

    def test_lr4_does_not_lower_the_total_tweeter_power(self):
        # LR2 loses more above its corner than it leaks below. The advice must not promise otherwise.
        lr2, lr4 = (cps.power_shares(ways=2, topology=name, spectrum='pink_noise')['tweeter'] for name in ('LR2', 'LR4'))
        self.assertGreater(lr4, lr2)

    def test_edm_loads_the_sub(self):
        for topology in cps.TOPOLOGIES:
            edm, pink = (cps.power_shares(topology=topology, spectrum=name)['sub']
                         for name in ('bass_heavy_edm', 'pink_noise'))
            self.assertGreater(edm, 1.5 * pink)

    def test_shares_do_not_depend_on_level(self):
        a, b = (cps.evaluate(total_system_watts=watts)['drivers']['tweeter']['share'] for watts in (1.0, 900.0))
        self.assertEqual(a, b)

    def test_gain_lowers_the_power(self):
        report = cps.evaluate(gain_db=-10.0)
        self.assertAlmostEqual(report['effective_system_watts'], 10)
        self.assertAlmostEqual(sum(row['delivered_w'] for row in report['drivers'].values()), 10)

    def test_two_way_has_no_sub(self):
        report = cps.evaluate(ways=2, sub_lpf_hz=5000.0)
        self.assertNotIn('sub', report['drivers'])
        self.assertIsNone(report['inputs']['sub_lpf_hz'])


class Judgement(unittest.TestCase):
    def test_utilization_and_headroom(self):
        for row in cps.evaluate()['drivers'].values():
            self.assertAlmostEqual(row['thermal_utilization'], row['delivered_w'] / row['rms_rating_w'])
            self.assertAlmostEqual(row['headroom_db'], db(row['rms_rating_w'] / row['delivered_w']))

    def test_each_overload_flag(self):
        for name in ('sub', 'woofer', 'tweeter'):
            report = cps.evaluate(**{f'{name}_rms_w': 1.0})
            self.assertEqual(report['flags'], [f'{name.upper()}_THERMAL_OVERLOAD'])
            self.assertFalse(report['safe'])
            self.assertLess(report['drivers'][name]['headroom_db'], 0)

    def test_exactly_at_the_rating_is_no_overload(self):
        watts = cps.evaluate()['drivers']['tweeter']['delivered_w']
        report = cps.evaluate(tweeter_rms_w=watts)
        self.assertTrue(report['safe'])
        self.assertEqual(report['recommended_trim_db'], 0)

    def test_resonance_limit(self):
        self.assertIn(cps.RESONANCE_FLAG, cps.evaluate(tweeter_fs_hz=1200.1)['flags'])
        self.assertNotIn(cps.RESONANCE_FLAG, cps.evaluate(tweeter_fs_hz=1200.0)['flags'])
        self.assertEqual(cps.evaluate(tweeter_fs_hz=1200.0)['tweeter_resonance_clearance'], 2)

    def test_shallow_slope_limit(self):
        for name in cps.TOPOLOGIES:
            shallow = name in ('LR2', 'BW2')
            self.assertEqual(cps.SHALLOW_FLAG in cps.evaluate(topology=name, tweeter_fs_hz=961.0)['flags'], shallow)
            self.assertNotIn(cps.SHALLOW_FLAG, cps.evaluate(topology=name, tweeter_fs_hz=960.0)['flags'])

    def test_safe_flag_stands_alone(self):
        for fs in (900.0, 1100.0, 1500.0):
            for topology in cps.TOPOLOGIES:
                report = cps.evaluate(topology=topology, tweeter_fs_hz=fs)
                self.assertEqual(report['safe'], report['flags'] == [cps.SAFE_FLAG])
                self.assertEqual(report['safe'], cps.SAFE_FLAG in report['flags'])


class Trim(unittest.TestCase):
    def test_exact_values(self):
        self.assertEqual(cps.protection_trim_db(1.0), 0)
        self.assertEqual(cps.protection_trim_db(0.2), 0)
        self.assertAlmostEqual(cps.protection_trim_db(2.0), -3.0103, places=4)

    def test_no_trim_inside_the_ratings(self):
        report = cps.evaluate()
        self.assertEqual((report['recommended_trim_db'], report['applied_trim_db']), (0, 0))

    def test_trim_brings_every_driver_inside(self):
        for ways in cps.WAYS:
            for watts in (100.0, 333.0, 1000.0, 5000.0, 20000.0):
                report = cps.evaluate(ways=ways, total_system_watts=watts, tweeter_rms_w=5.0)
                worst = max(row['thermal_utilization'] for row in report['drivers'].values())
                self.assertAlmostEqual(report['recommended_trim_db'], -db(worst))
                self.assertLess(report['applied_trim_db'], report['recommended_trim_db'])
                self.assertAlmostEqual(report['applied_trim_db'], report['recommended_trim_db'], delta=0.0101)
                self.assertTrue(all(row['utilization_after_trim'] < 1 for row in report['drivers'].values()))

    def test_trimmed_level_is_safe_when_evaluated_again(self):
        report = cps.evaluate_preset(OVERLOAD)
        self.assertTrue(cps.evaluate_preset(OVERLOAD, gain_db=report['applied_trim_db'])['safe'])

    def test_advice_for_an_overloaded_tweeter(self):
        text = ' '.join(cps.evaluate_preset(OVERLOAD)['recommendations'])
        self.assertIn('cut only', text)
        self.assertIn('Upgrade LR2 to LR4', text)
        corner = float(re.search(r'raise tweeter_hpf_hz from 1200 to (\d+) Hz', text)[1])
        self.assertTrue(cps.evaluate_preset(OVERLOAD, tweeter_hpf_hz=corner)['safe'])
        self.assertFalse(cps.evaluate_preset(OVERLOAD, tweeter_hpf_hz=corner - 50)['safe'])

    def test_advice_when_no_crossover_is_enough(self):
        text = ' '.join(cps.evaluate_preset(OVERLOAD, tweeter_rms_w=1.0)['recommendations'])
        self.assertIn('Raise it as far as the woofer allows', text)

    def test_no_advice_when_safe(self):
        self.assertEqual(cps.evaluate()['recommendations'], [])


class Refusals(unittest.TestCase):
    """Most tests are added below, one for each value."""

    def refuse(self, field, **values):
        with self.assertRaisesRegex(cps.CrossoverPowerSplitError, f'^{field}: '):
            cps.evaluate(**values)

    def test_not_finite_or_not_a_number(self):
        for name in NUMBERS:
            for value in (math.nan, math.inf, -math.inf, True, '80', None, 10 ** 400):
                with self.subTest(name=name, value=str(value)[:9]):
                    self.refuse(name, **{name: value})

    def test_accepted_edges(self):
        for values in ({'tweeter_hpf_hz': 800.0, 'tweeter_fs_hz': 300.0}, {'limiter_db': -12.0}, {'limiter_db': -0.1},
                       {'sub_lpf_hz': 20.1}, {'gain_db': 0.0}, {'tweeter_fs_hz': 10000.0}):
            with self.subTest(values):
                self.assertEqual(cps.evaluate(**values)['dsp_lint']['verdict'], 'pass')

    def test_floor_also_holds_for_a_three_way(self):
        self.refuse('tweeter_hpf_hz', ways=3, tweeter_hpf_hz=799.0)

    def test_unknown_input(self):
        self.refuse('watts', watts=3)

    def test_unknown_preset(self):
        for name in ('nope', None, 3, []):
            with self.assertRaises(cps.CrossoverPowerSplitError):
                cps.evaluate_preset(name)

    def test_power_and_rating_too_far_apart(self):
        self.refuse('tweeter_rms_w', total_system_watts=1e300, tweeter_rms_w=1e-300)

    def test_unsafe_presets(self):
        for name in UNSAFE:
            with self.assertRaises(cps.CrossoverPowerSplitError):
                cps.evaluate_preset(name)
            status, out, err = run('--preset', name)
            self.assertEqual((status, out), (2, ''))
            self.assertIn('refused: ', err)


REFUSED = {
    'tweeter_hpf_hz': (799.999, 500.0, 0.0, -2400.0, 20000.0), 'sub_lpf_hz': (20.0, 5.0, -80.0, 2400.0, 3000.0),
    'total_system_watts': (0.0, -1.0), 'sub_rms_w': (0.0, -5.0), 'woofer_rms_w': (0.0, -5.0),
    'tweeter_rms_w': (0.0, -5.0), 'tweeter_fs_hz': (0.0, -1.0, 10000.1), 'gain_db': (0.001, 6.0, -60.1),
    'limiter_db': (0.0, -0.09, -12.01, 3.0), 'topology': ('LR8', 'lr4', ''), 'spectrum': ('white', ''),
    'ways': (1, 4, 0), 'allow_unsafe_tweeter_overload': (True,)}


def _add_refusals():
    def add(name, value):
        def test(self):
            self.refuse(name, **{name: value})
            option = '--' + name.replace('_', '-')
            status, out, err = run(option if value is True else f'{option}={value}')
            self.assertEqual((status, out), (2, ''))
            self.assertIn(f'refused: {name}: ', err)
        label = re.sub(r'\W', '_', str(value)) or 'empty'
        setattr(Refusals, f'test_{name}_{label}', test)

    for name, values in REFUSED.items():
        for value in values:
            add(name, value)


_add_refusals()


class CamillaDsp(unittest.TestCase):
    def check(self, report):
        config = report['config']
        lint = lint_dsp_config(config, speaker_mode='biamp', tweeter_channels=report['outputs']['tweeter'],
                               tweeter_hpf_floor_hz=800.0)
        self.assertEqual((lint['verdict'], lint['violations'], lint['warnings']), ('pass', [], []))
        self.assertEqual(report['dsp_lint'], {'verdict': 'pass', 'violations': [], 'warnings': []})
        filters = config['filters']
        self.assertGreaterEqual(filters['tweeter_highpass']['parameters']['freq'], 800)
        for entry in filters.values():
            self.assertLessEqual(entry['parameters'].get('gain', 0), 0)
        self.assertTrue(-12 <= filters['limiter']['parameters']['clip_limit'] <= -0.1)
        for step in config['pipeline'][1:]:
            self.assertEqual(step['names'][-1], 'limiter')

    def test_presets(self):
        for name in FLAGS:
            with self.subTest(name):
                self.check(cps.evaluate_preset(name))

    def test_all_crossovers(self):
        for ways in cps.WAYS:
            for topology in cps.TOPOLOGIES:
                for hpf in (800.0, 2345.6, 9000.0):
                    with self.subTest(ways=ways, topology=topology, hpf=hpf):
                        self.check(cps.evaluate(ways=ways, topology=topology, tweeter_hpf_hz=hpf, limiter_db=-0.1))

    def test_gain_is_the_cut_and_the_trim(self):
        report = cps.evaluate_preset(OVERLOAD, gain_db=-1.0)
        gain = report['config']['filters']['tweeter_trim']['parameters']['gain']
        self.assertAlmostEqual(gain, -1 + report['applied_trim_db'])

    def test_emitted_filters_match_the_model(self):
        for topology in cps.TOPOLOGIES:
            report = cps.evaluate(ways=2, topology=topology)
            response = analyze_chain_response(report['config'], frequencies_hz=[600.0, 1200.0, 2400.0])
            text = json.dumps(response)
            tweeter = response['channels'][report['outputs']['tweeter'][0]]
            points = tweeter.get('response') or tweeter.get('points') or tweeter
            levels = points['magnitude_db'] if type(points) is dict else [item['magnitude_db'] for item in points]
            for freq, level in zip((600.0, 1200.0, 2400.0), levels):
                self.assertAlmostEqual(level, db(cps.highpass_power(freq, 2400.0, topology)), delta=0.3, msg=text[:400])

    def test_second_order_inverts_every_other_way(self):
        for topology in cps.TOPOLOGIES:
            filters = cps.evaluate(topology=topology)['config']['filters']
            found = [filters[f'{name}_trim']['parameters']['inverted'] for name in ('sub', 'woofer', 'tweeter')]
            self.assertEqual(found, [False, topology in ('LR2', 'BW2'), False])

    def test_unsafe_configuration_is_refused(self):
        for name, key, value in (('tweeter_highpass', 'freq', 500.0), ('tweeter_trim', 'gain', 6.0)):
            report = cps.evaluate()
            report['config']['filters'][name]['parameters'][key] = value
            with self.assertRaises(cps.CrossoverPowerSplitError):
                cps.lint_config(report['config'], report['outputs'])

    def test_yaml_round_trip(self):
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML is not installed')
        for name in FLAGS:
            report = cps.evaluate_preset(name)
            self.assertEqual(yaml.safe_load(cps.format_yaml(report)), report['config'])

    def test_yaml_text(self):
        text = cps.evaluate_preset(OVERLOAD)['camilladsp_yaml']
        for line in ('type: LinkwitzRileyHighpass', 'freq: 1200.0', 'gain: -3.21', 'clip_limit: -3.0',
                     'names: [tweeter_highpass, tweeter_trim, limiter]'):
            self.assertIn(line, text)


class Presets(unittest.TestCase):
    def test_names(self):
        self.assertEqual(set(cps.PRESETS), {*FLAGS, *UNSAFE})
        self.assertEqual(cps.DEFAULT_PRESET, MUSIC_SAFE)

    def test_flags(self):
        for name, flags in FLAGS.items():
            self.assertEqual(cps.evaluate_preset(name)['flags'], flags)

    def test_edm_sub_takes_most(self):
        self.assertGreater(cps.evaluate_preset(EDM)['drivers']['sub']['share'], 0.5)

    def test_overrides(self):
        self.assertEqual(cps.evaluate_preset(HORN, tweeter_hpf_hz=2800.0)['flags'], [cps.SAFE_FLAG])


class CommandLine(unittest.TestCase):
    def test_default_preset(self):
        status, out, err = run()
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(out, run('--preset', MUSIC_SAFE)[1])

    def test_json(self):
        for name in FLAGS:
            status, out, _ = run('--preset', name, '--json')
            self.assertEqual(status, 0)
            self.assertEqual(json.loads(out), json.loads(json.dumps(cps.evaluate_preset(name))))

    def test_list_presets(self):
        status, out, _ = run('--list-presets')
        self.assertEqual(status, 0)
        for name in cps.PRESETS:
            self.assertIn(name, out)
        self.assertEqual(set(json.loads(run('--list-presets', '--json')[1])), set(cps.PRESETS))

    def test_emit_yaml(self):
        for name in FLAGS:
            status, out, _ = run('--preset', name, '--emit-yaml')
            self.assertEqual(status, 0)
            self.assertIn(cps.evaluate_preset(name)['camilladsp_yaml'], out)

    def test_overrides(self):
        status, out, _ = run('--ways', '2', '--topology', 'BW4', '--spectrum', 'pink_noise', '--tweeter-hpf-hz', '3000',
                             '--total-system-watts', '50', '--limiter-db=-6', '--json')
        inputs = json.loads(out)['inputs']
        self.assertEqual(status, 0)
        self.assertEqual([inputs[key] for key in ('ways', 'topology', 'spectrum', 'tweeter_hpf_hz',
                                                  'total_system_watts', 'limiter_db')],
                         [2, 'BW4', 'pink_noise', 3000, 50, -6])

    def test_usage_errors(self):
        for args in (['--nope'], ['--ways', 'two'], ['--preset', 'nope'], ['--tweeter-hpf-hz', 'nan'],
                     ['--total-system-watts', 'inf'], ['--emit-yaml', '--tweeter-hpf-hz', '500']):
            status, out, err = run(*args)
            self.assertEqual((status, out), (2, ''))
            self.assertTrue(err)

    def test_as_a_module(self):
        for args, status in (([], 0), (['--preset', UNSAFE[0]], 2)):
            done = subprocess.run([sys.executable, '-B', '-m', 'garage_audio.crossover_power_split_engine', *args],
                                  cwd=ROOT, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, status, done.stderr)


class Repository(unittest.TestCase):
    def test_only_harmless_imports(self):
        names = set()
        for node in ast.walk(ast.parse(MODULE.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names |= {item.name for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module)
        self.assertEqual(names, {'__future__', 'argparse', 'functools', 'json', 'math', 'sys', 'dsp_linter'})

    def test_guide_shows_the_real_output(self):
        blocks = re.findall(r'```console\n\$ python3 -m garage_audio\.crossover_power_split_engine(.*)\n([\s\S]*?)```',
                            GUIDE.read_text(encoding='utf-8'))
        self.assertGreaterEqual(len(blocks), 5)
        for args, shown in blocks:
            with self.subTest(args):
                _, out, err = run(*shlex.split(args))
                self.assertEqual(shown, out + err)

    def test_guide_ratios(self):
        text = GUIDE.read_text(encoding='utf-8')
        for spectrum in cps.SPECTRA:
            for topology in ('LR2', 'LR4'):
                high, low = (100 * cps.power_shares(ways=2, topology=topology, spectrum=spectrum,
                                                    tweeter_hpf_hz=freq)['tweeter'] for freq in (2500.0, 1200.0))
                self.assertIn(f'| `{spectrum}` | {topology} | {high:.1f} % | {low:.1f} % | {low / high:.2f} |', text)


if __name__ == '__main__':
    unittest.main()
