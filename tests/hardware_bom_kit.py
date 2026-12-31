"""The hardware BOM kit: sample builds, checks, emitted CamillaDSP YAML, command line and guide.

Synthetic, standard library only. Opens no audio device and writes only to a temporary directory.
"""
import ast
import copy
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SCRIPT = ROOT / 'examples/hardware-bom-kit/bom_check.py'
GUIDE = ROOT / 'docs/HARDWARE_BUILD_GUIDES.md'
COMMAND = 'python3 examples/hardware-bom-kit/bom_check.py'

spec = importlib.util.spec_from_file_location('hardware_bom_kit_bom_check', SCRIPT)
kit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kit)

SAMPLES = json.loads((ROOT / 'examples/hardware-bom-kit/sample_builds.json').read_text(encoding='utf-8'))
T1, T2, T3, T4 = VALID = ('tier1_starter_2_0_stereo', 'tier2_workshop_2_1', 'tier3_active_biamp_dual_sub',
                          'tier4_dual_zone_patio')
BAD_DAC, BAD_LOAD = INVALID = ('unsafe_insufficient_dac_channels_biamp', 'unsafe_1ohm_short_and_missing_subsonic')
SAFE, UNSAFE = 'BUILD_COMPATIBLE_AND_SAFE', 'BUILD_INCOMPATIBLE_OR_UNSAFE'


def changed(sample, /, **changes):
    """A copy of a sample; ``dac__uac2=False`` sets build['dac']['uac2']."""
    build = copy.deepcopy(SAMPLES[sample])
    for path, value in changes.items():
        *parents, key = path.split('__')
        target = build
        for parent in parents:
            target = target[parent]
        target[key] = value
    return build


def cli(*args):
    return subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=60)


class Case(unittest.TestCase):
    def codes(self, build, *expected):
        report = kit.check_build(build)
        self.assertEqual(report['issue_codes'], list(expected))
        self.assertEqual(report['status'], UNSAFE if expected else SAFE)
        return report

    def malformed(self, build, text):
        with self.assertRaisesRegex(kit.BuildError, text):
            kit.check_build(build)


class Samples(Case):
    def clean(self, name, outputs):
        self.codes(SAMPLES[name])
        text, report = kit.emit_yaml(SAMPLES[name])
        self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))
        self.assertEqual(len(report['channels']), outputs)
        config = kit.from_yaml(text)
        self.assertEqual(config['devices']['playback']['channels'], SAMPLES[name]['dac']['output_channels'])

    def test_the_six_builds(self):
        self.assertEqual(tuple(SAMPLES), (*VALID, *INVALID))

    def test_tier1_is_clean(self):
        self.clean(T1, 2)

    def test_tier2_is_clean(self):
        self.clean(T2, 3)

    def test_tier3_is_clean(self):
        self.clean(T3, 6)

    def test_tier4_is_clean(self):
        self.clean(T4, 4)

    def test_unsafe_dac_and_tweeter(self):
        self.codes(SAMPLES[BAD_DAC], 'DAC_CHANNELS_INSUFFICIENT', 'TWEETER_HPF_BELOW_800HZ')

    def test_unsafe_load_and_subsonic(self):
        self.codes(SAMPLES[BAD_LOAD], 'SPEAKER_IMPEDANCE_TOO_LOW', 'SUBSONIC_HPF_BELOW_FLOOR')

    def test_topologies_of_the_tiers(self):
        self.assertEqual([SAMPLES[name]['topology'] for name in VALID],
                         ['2.0', '2.1', 'biamp_2way_plus_dual_sub', 'dual_zone_stereo'])

    def test_prices(self):
        self.assertEqual([SAMPLES[name]['approx_total_usd'] for name in VALID], [350, 800, 1800, 1200])

    def test_bom_adds_up(self):
        for name, build in SAMPLES.items():
            with self.subTest(name):
                self.assertEqual(sum(part['approx_usd'] for part in build['bom']), build['approx_total_usd'])

    def test_expected_status(self):
        for name, build in SAMPLES.items():
            with self.subTest(name):
                self.assertEqual(build['expected_status'], SAFE if name in VALID else UNSAFE)


class Checks(Case):
    def test_channels_needed_by_each_topology(self):
        self.assertEqual({name: len(outputs) for name, outputs in kit.TOPOLOGIES.items()},
                         {'2.0': 2, '2.1': 3, '2.2': 4, 'biamp_2way_plus_sub': 5, 'biamp_2way_plus_dual_sub': 6,
                          'dual_zone_stereo': 4})

    def test_exact_channel_count_passes(self):
        for name, count in ((T1, 2), (T2, 3), (T3, 6), (T4, 4)):
            with self.subTest(name):
                self.codes(changed(name, dac__output_channels=count))

    def test_one_channel_short_fails(self):
        for name, count in ((T1, 1), (T2, 2), (T3, 5), (T4, 3)):
            with self.subTest(name):
                self.codes(changed(name, dac__output_channels=count), 'DAC_CHANNELS_INSUFFICIENT')

    def test_2_2_needs_four(self):
        self.codes(changed(T2, topology='2.2', dac__output_channels=4))
        self.codes(changed(T2, topology='2.2', dac__output_channels=3), 'DAC_CHANNELS_INSUFFICIENT')

    def test_biamp_plus_one_sub_needs_five(self):
        build = changed(T3, topology='biamp_2way_plus_sub', sub__alignment_delay_ms=3.0, dac__output_channels=5)
        self.codes(build)
        build['dac']['output_channels'] = 4
        self.codes(build, 'DAC_CHANNELS_INSUFFICIENT')

    def test_48k_is_required(self):
        self.codes(changed(T1, dac__sample_rates_hz=[44100, 96000]), 'SAMPLE_RATE_48K_UNSUPPORTED')

    def test_48k_alone_is_enough(self):
        self.codes(changed(T1, dac__sample_rates_hz=[48000]))

    def test_impedance_at_the_floor(self):
        self.codes(changed(T1, speakers=[{'name': 'x', 'min_impedance_ohm': 2.0}]))

    def test_impedance_below_the_floor(self):
        self.codes(changed(T1, speakers=[{'name': 'x', 'min_impedance_ohm': 1.99}]), 'SPEAKER_IMPEDANCE_TOO_LOW')

    def test_every_speaker_is_checked(self):
        loads = [{'name': name, 'min_impedance_ohm': ohm} for name, ohm in (('a', 8), ('b', 1), ('c', 0))]
        report = self.codes(changed(T1, speakers=loads), 'SPEAKER_IMPEDANCE_TOO_LOW')
        self.assertEqual(len(report['issues']), 2)

    def test_tweeter_at_800(self):
        self.codes(changed(T3, biamp__tweeter_hpf_hz=800))

    def test_tweeter_below_800(self):
        self.codes(changed(T3, biamp__tweeter_hpf_hz=799.9), 'TWEETER_HPF_BELOW_800HZ')

    def test_tweeter_without_high_pass(self):
        self.codes(changed(T3, biamp={'enabled': True}), 'TWEETER_HPF_BELOW_800HZ')

    def test_biamp_flag_cannot_hide_the_tweeter(self):
        self.codes(changed(T3, biamp={'enabled': False}), 'TWEETER_HPF_BELOW_800HZ', 'TOPOLOGY_MISMATCH')

    def test_tweeter_frequency_is_ignored_without_biamp(self):
        self.codes(changed(T1, biamp={'enabled': False, 'tweeter_hpf_hz': 500}))

    def test_subsonic_floor(self):
        self.assertEqual([kit.subsonic_floor(fb) for fb in (20, 24, 32, 40)], [18.0, 18.0, 24.0, 30.0])

    def test_subsonic_at_the_floor(self):
        self.codes(changed(T2, sub__subsonic_hpf_hz=24))

    def test_subsonic_below_the_floor(self):
        self.codes(changed(T2, sub__subsonic_hpf_hz=23.9), 'SUBSONIC_HPF_BELOW_FLOOR')

    def test_subsonic_18_hz_applies_to_a_low_port(self):
        self.codes(changed(T2, sub__port_tuning_hz=20, sub__subsonic_hpf_hz=17), 'SUBSONIC_HPF_BELOW_FLOOR')
        self.codes(changed(T2, sub__port_tuning_hz=20, sub__subsonic_hpf_hz=18))

    def test_ported_without_tuning(self):
        self.codes(changed(T2, sub__port_tuning_hz=None), 'SUBSONIC_HPF_BELOW_FLOOR')

    def test_ported_without_subsonic(self):
        self.codes(changed(T2, sub__subsonic_hpf_hz=None), 'SUBSONIC_HPF_BELOW_FLOOR')

    def test_sealed_needs_no_subsonic(self):
        self.codes(changed(T2, sub={'present': True, 'enclosure': 'sealed'}))

    def test_limiter_limits(self):
        for value in (-12.0, -0.1):
            with self.subTest(value):
                self.codes(changed(T1, limiter_dbfs=value))

    def test_limiter_out_of_range(self):
        for value in (-12.1, -0.05, 0, 3):
            with self.subTest(value):
                self.codes(changed(T1, limiter_dbfs=value), 'LIMITER_OUT_OF_RANGE')

    def test_delay_limits(self):
        for value in (0, 20):
            with self.subTest(value):
                self.codes(changed(T2, sub__alignment_delay_ms=value))

    def test_delay_out_of_range(self):
        for value in (-0.1, 20.1):
            with self.subTest(value):
                self.codes(changed(T2, sub__alignment_delay_ms=value), 'SUB_DELAY_OUT_OF_RANGE')

    def test_second_sub_delay_is_checked(self):
        self.codes(changed(T3, sub__alignment_delay_ms=[0, 25]), 'SUB_DELAY_OUT_OF_RANGE')

    def test_circuit_at_80_percent(self):
        for amps, watts in ((15, 1440), (20, 1920)):
            with self.subTest(amps):
                self.codes(changed(T1, power__circuit_amps=amps, power__total_load_watts=watts))

    def test_circuit_above_80_percent(self):
        for amps, watts in ((15, 1441), (20, 1921)):
            with self.subTest(amps):
                self.codes(changed(T1, power__circuit_amps=amps, power__total_load_watts=watts),
                           'CIRCUIT_LOAD_EXCEEDS_80_PERCENT')

    def test_positive_zone_trim(self):
        build = changed(T4)
        build['zones'][1]['trim_db'] = 0.5
        self.codes(build, 'POSITIVE_GAIN_NOT_ALLOWED')

    def test_zero_zone_trim(self):
        build = changed(T4)
        build['zones'][1]['trim_db'] = 0
        self.codes(build)

    def test_positive_gains(self):
        for name in ('tweeter_pad', 'sub_trim'):
            with self.subTest(name):
                self.codes(changed(T3, gains_db={name: 1}), 'POSITIVE_GAIN_NOT_ALLOWED')

    def test_topology_mismatch(self):
        for build in (changed(T1, sub=SAMPLES[T2]['sub']), changed(T2, sub={'present': False}),
                      changed(T2, sub__alignment_delay_ms=[1, 2]), changed(T1, zones=SAMPLES[T4]['zones']),
                      changed(T4, zones=None), changed(T1, biamp={'enabled': True, 'tweeter_hpf_hz': 2000})):
            with self.subTest(build['name']):
                self.codes(build, 'TOPOLOGY_MISMATCH')

    def test_all_problems_are_reported_together(self):
        build = changed(BAD_LOAD, limiter_dbfs=0, dac__output_channels=2, dac__sample_rates_hz=[44100],
                        sub__alignment_delay_ms=30, power__total_load_watts=5000, gains_db={'sub_trim': 3})
        self.assertEqual(set(kit.check_build(build)['issue_codes']),
                         set(kit.ISSUE_CODES) - {'TWEETER_HPF_BELOW_800HZ', 'TOPOLOGY_MISMATCH'})

    def test_notes_do_not_fail_a_build(self):
        report = self.codes(changed(T3, dac__uac2=False, biamp__series_protection_capacitor=False))
        self.assertEqual(len(report['notes']), 2)


class Malformed(Case):
    def test_unknown_topology(self):
        for value in ('7.1', '', 2.0, ['2.0']):
            with self.subTest(value):
                self.malformed(changed(T1, topology=value), 'unknown topology')

    def test_missing_fields(self):
        for key in ('name', 'topology', 'dac', 'speakers', 'limiter_dbfs', 'power'):
            build = changed(T1)
            del build[key]
            with self.subTest(key):
                self.malformed(build, f'{key} is missing')

    def test_not_an_object(self):
        for value in ([], 'x', None, 3):
            with self.subTest(value):
                self.malformed(value, 'must be an object')

    def test_unusable_numbers(self):
        for value in (True, '-1', float('nan'), float('inf'), 10 ** 400, [1]):
            with self.subTest(str(value)[:10]):
                self.malformed(changed(T1, limiter_dbfs=value), 'limiter_dbfs')

    def test_flags_must_be_boolean(self):
        self.malformed(changed(T3, biamp__enabled='no'), 'true or false')

    def test_no_speakers(self):
        self.malformed(changed(T1, speakers=[]), 'at least one')

    def test_unknown_enclosure(self):
        self.malformed(changed(T2, sub__enclosure='bandpass'), 'sealed')

    def test_circuit_is_15_or_20(self):
        self.malformed(changed(T1, power__circuit_amps=30), '15 or 20')

    def test_unknown_gain(self):
        self.malformed(changed(T1, gains_db={'bass': -1}), 'unknown entry')

    def test_name_cannot_add_yaml_lines(self):
        self.malformed(changed(T1, name='x\ndevices:'), 'one line')

    def test_several_builds_in_one_file(self):
        self.malformed(SAMPLES, 'several builds')


class Yaml(Case):
    def config(self, build):
        return kit.from_yaml(kit.emit_yaml(build)[0])

    def chains(self, config):
        labels = config['mixers']['route']['labels']
        return {labels[step['channels'][0]]: step['names'] for step in config['pipeline'][1:]}

    def test_limiter_is_last_on_every_output(self):
        for name in VALID:
            for label, names in self.chains(self.config(SAMPLES[name])).items():
                with self.subTest(name=name, output=label):
                    self.assertEqual(names[-1], 'output_limiter')
                    self.assertEqual(names.count('output_limiter'), 1)

    def test_every_topology_lints_clean(self):
        one_sub = changed(T3, topology='biamp_2way_plus_sub', sub__alignment_delay_ms=20)
        for build, outputs in ((changed(T2, topology='2.2'), 4), (one_sub, 5)):
            with self.subTest(build['topology']):
                self.assertEqual(len(kit.emit_yaml(build)[1]['channels']), outputs)

    def test_tweeters_have_the_high_pass(self):
        config = self.config(SAMPLES[T3])
        for label in ('tweeter_left', 'tweeter_right'):
            self.assertIn('tweeter_highpass', self.chains(config)[label])
        self.assertGreaterEqual(config['filters']['tweeter_highpass']['parameters']['freq'], 800)

    def test_ported_subs_have_the_subsonic_filter(self):
        chains = self.chains(self.config(SAMPLES[T3]))
        self.assertTrue(all('sub_subsonic' in chains[label] for label in ('sub_1', 'sub_2')))

    def test_linter_checks_tweeters_and_subs(self):
        roles = [channel['role'] for channel in kit.emit_yaml(SAMPLES[T3])[1]['channels']]
        self.assertEqual(roles, ['tweeter', 'tweeter', None, None, 'ported_sub', 'ported_sub'])

    def test_sealed_sub_lints_clean(self):
        config = self.config(changed(T2, sub={'present': True, 'enclosure': 'sealed'}))
        self.assertNotIn('sub_subsonic', config['filters'])

    def test_each_sub_has_its_delay(self):
        filters = self.config(SAMPLES[T3])['filters']
        self.assertEqual([filters[f'delay_sub_{n}']['parameters']['delay'] for n in (1, 2)], [0.0, 4.5])

    def test_each_zone_has_its_trim(self):
        filters = self.config(SAMPLES[T4])['filters']
        self.assertEqual([filters[f'zone_{n}_trim']['parameters']['gain'] for n in (1, 2)], [-3.0, -6.0])

    def test_no_positive_gain(self):
        for name in VALID:
            config = self.config(SAMPLES[name])
            gains = [item['parameters'].get('gain', 0) for item in config['filters'].values()]
            gains += [source['gain'] for item in config['mixers']['route']['mapping'] for source in item['sources']]
            with self.subTest(name):
                self.assertLessEqual(max(gains), 0)

    def test_devices_are_placeholders(self):
        for name in VALID:
            devices = self.config(SAMPLES[name])['devices']
            self.assertEqual((devices['playback']['device'], devices['capture']['device'], devices['samplerate']),
                             ('hw:PLAYBACK_PLACEHOLDER', 'hw:CAPTURE_PLACEHOLDER', 48000))

    def test_unsafe_builds_are_refused(self):
        for name in INVALID:
            with self.subTest(name), self.assertRaises(kit.BuildError):
                kit.emit_yaml(SAMPLES[name])

    def test_unclean_configuration_is_refused(self):
        original = kit.build_config

        def without_limiter(build):
            config = original(build)
            config['pipeline'][1]['names'].remove('output_limiter')
            return config
        kit.build_config = without_limiter
        self.addCleanup(setattr, kit, 'build_config', original)
        with self.assertRaisesRegex(kit.BuildError, 'linter does not pass'):
            kit.emit_yaml(SAMPLES[T1])


class CommandLine(Case):
    def input(self, text, *args):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'build.json')
            path.write_text(text, encoding='utf-8')
            return cli('--input', str(path), *args)

    def test_list(self):
        result = cli('--list')
        self.assertEqual(result.returncode, 0)
        for name in SAMPLES:
            self.assertIn(name, result.stdout)

    def test_list_json(self):
        self.assertEqual([row['build'] for row in json.loads(cli('--list', '--json').stdout)], list(SAMPLES))

    def test_valid_builds(self):
        for name in VALID:
            with self.subTest(name):
                result = cli('--build', name)
                self.assertEqual((result.returncode, result.stderr), (0, ''))
                self.assertIn(SAFE, result.stdout)

    def test_invalid_builds(self):
        for name in INVALID:
            with self.subTest(name):
                result = cli('--build', name)
                self.assertEqual(result.returncode, 1)
                for text in (UNSAFE, *kit.check_build(SAMPLES[name])['issue_codes']):
                    self.assertIn(text, result.stdout)

    def test_build_json(self):
        for name, status, code in ((T1, SAFE, 0), (BAD_DAC, UNSAFE, 1)):
            with self.subTest(name):
                result = cli('--build', name, '--json')
                report = json.loads(result.stdout)
                self.assertEqual((result.returncode, report['status']), (code, status))
                self.assertEqual(report['issue_codes'], kit.check_build(SAMPLES[name])['issue_codes'])

    def test_all(self):
        result = cli('--all')
        self.assertEqual(result.returncode, 0)
        self.assertIn('6 of 6 builds have the expected status.', result.stdout)

    def test_all_json(self):
        result = cli('--all', '--json')
        data = json.loads(result.stdout)
        self.assertEqual((result.returncode, data['status'], len(data['builds'])), (0, 'ALL_AS_EXPECTED', 6))

    def test_all_fails_on_an_unexpected_result(self):
        samples = {T1: changed(T1, limiter_dbfs=0)}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'samples.json')
            path.write_text(json.dumps(samples), encoding='utf-8')
            code = ('import runpy, sys; from pathlib import Path; m = runpy.run_path(sys.argv[1]); '
                    "sys.exit(m['check_all'](m['load_json'](sys.argv[2]), False))")
            result = subprocess.run([sys.executable, '-B', '-c', code, str(SCRIPT), str(path)], cwd=ROOT,
                                    capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('0 of 1', result.stdout)

    def test_emit_yaml(self):
        for name in VALID:
            with self.subTest(name):
                result = cli('--build', name, '--emit-yaml')
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout.rstrip('\n'), kit.emit_yaml(SAMPLES[name])[0])
                self.assertEqual(result.stderr, 'dsp_linter: verdict pass, 0 violations, 0 warnings\n')

    def test_emit_yaml_json(self):
        data = json.loads(cli('--build', T1, '--emit-yaml', '--json').stdout)
        self.assertEqual(data['camilladsp_yaml'], kit.emit_yaml(SAMPLES[T1])[0])

    def test_emit_yaml_prints_nothing_for_an_invalid_build(self):
        for name in INVALID:
            for extra in ((), ('--json',)):
                with self.subTest(name=name, extra=extra):
                    result = cli('--build', name, '--emit-yaml', *extra)
                    self.assertEqual((result.returncode, result.stdout), (1, ''))
                    for code in kit.check_build(SAMPLES[name])['issue_codes']:
                        self.assertIn(code, result.stderr)

    def test_input(self):
        self.assertEqual(self.input(json.dumps(SAMPLES[T2])).returncode, 0)
        result = self.input(json.dumps(changed(T2, limiter_dbfs=0)), '--json')
        self.assertEqual((result.returncode, json.loads(result.stdout)['issue_codes']), (1, ['LIMITER_OUT_OF_RANGE']))

    def test_malformed_input(self):
        for text in ('', '{', '[]', '{}', '{"topology": "9.9"}', json.dumps(SAMPLES), '[' * 100000):
            with self.subTest(text[:20]):
                result = self.input(text)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                self.assertTrue(result.stderr.startswith('error: '), result.stderr)

    def test_missing_file(self):
        self.assertEqual(cli('--input', 'no-such-build.json').returncode, 2)

    def test_unknown_build(self):
        result = cli('--build', 'nope')
        self.assertEqual(result.returncode, 2)
        self.assertIn(T1, result.stderr)

    def test_wrong_arguments(self):
        for args in ((), ('--list', '--all'), ('--all', '--emit-yaml'), ('--list', '--emit-yaml')):
            with self.subTest(args):
                self.assertEqual(cli(*args).returncode, 2)


class Guide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text(encoding='utf-8')

    def test_tiers(self):
        for heading in ('Build Tier 1 — Starter 2.0 Stereo Garage (~$350)',
                        'Build Tier 2 — Workshop 2.1 Powerhouse (~$800)',
                        'Build Tier 3 — Enthusiast Active 2-Way Bi-Amp + Dual-Sub (~$1,800)',
                        'Build Tier 4 — Indoor/Outdoor Driveway & Patio Dual-Zone (~$1,200)'):
            with self.subTest(heading):
                self.assertIn(f'\n## {heading}\n', self.text)

    def test_names_every_build_code_and_topology(self):
        for name in (*SAMPLES, *kit.ISSUE_CODES, *kit.TOPOLOGIES, SAFE, UNSAFE):
            with self.subTest(name):
                self.assertIn(name, self.text)

    def test_part_prices_match_the_samples(self):
        sections = re.split(r'^## ', self.text, flags=re.M)
        for number, name in enumerate(VALID, 1):
            section = next(part for part in sections if part.startswith(f'Build Tier {number} '))
            prices = [int(price) for price in re.findall(r'\| (\d+) \|$', section, re.M)]
            with self.subTest(name):
                self.assertEqual(prices, [part['approx_usd'] for part in SAMPLES[name]['bom']])

    def test_commands(self):
        for option in ('--list', '--build', '--all', '--input', '--emit-yaml'):
            with self.subTest(option):
                self.assertIn(f'{COMMAND} {option}' if option != '--emit-yaml' else option, self.text)

    def test_pasted_output_is_real(self):
        blocks = re.findall(rf'^```console\n\$ {re.escape(COMMAND)} ([^\n]*)\n(.*?)\n```$', self.text, re.M | re.S)
        self.assertGreaterEqual(len(blocks), 6)
        for args, shown in blocks:
            result = cli(*args.split())
            actual = (result.stdout + result.stderr).splitlines()
            with self.subTest(args):
                if '[...]' in shown:
                    rest = iter(actual)
                    self.assertTrue(all(line in rest for line in shown.splitlines() if line != '[...]'))
                else:
                    self.assertEqual(shown.splitlines(), actual)

    def test_calls_to_action(self):
        for link in ('https://github.com/blankenshipz/garage-audio/pulls',
                     'https://github.com/blankenshipz/garage-audio/issues', '../CONTRIBUTING.md'):
            self.assertIn(f']({link})', self.text)
        self.assertNotIn('/discussions', self.text)

    def test_relative_links_resolve(self):
        targets = [target for target in re.findall(r'\]\(([^)\s]+)\)', self.text) if not target.startswith('https://')]
        self.assertTrue(targets)
        for target in targets:
            with self.subTest(target):
                name = target.partition('#')[0]
                self.assertTrue(not name or (GUIDE.parent / name).is_file())


class Registration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = (ROOT / 'scripts/run-synthetic-tests').read_text(encoding='utf-8')
        cls.tests = next(ast.literal_eval(node.value) for node in ast.parse(text).body
                         if isinstance(node, ast.Assign) and node.targets[0].id == 'TESTS')

    def test_registered_once(self):
        self.assertEqual(self.tests.count('hardware_bom_kit.py'), 1)

    def test_neighbors_stay_together(self):
        start = self.tests.index('group_delay_advisor.py')
        self.assertEqual(self.tests[start:start + 3],
                         ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py'))


if __name__ == '__main__':
    unittest.main()
