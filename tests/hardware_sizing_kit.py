"""The hardware sizing kit: profiles, estimates, verdicts, refusals and its two pages.

Synthetic only: nothing here opens a sound device or a network socket. Run it with
python3 -m unittest tests/hardware_sizing_kit.py.
"""
import ast
import functools
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / 'examples/hardware-sizing-kit'
TOOL, PROFILES, README = KIT / 'sizing_check.py', KIT / 'profiles.json', KIT / 'README.md'
GUIDE = ROOT / 'docs/PERFORMANCE_AND_HARDWARE_SIZING.md'
RUNNER = ROOT / 'scripts/run-synthetic-tests'
# Typed in here on their own, from the weakest to the strongest.
PIS, X86 = ('rpi4_4gb', 'rpi5_8gb'), ('intel_n100_16gb', 'x86_desktop_16gb')
TIERS = PIS + X86
RATES = (44100, 48000, 88200, 96000, 176400, 192000)
RANK = {'PASS': 0, 'WARN': 1, 'OVERLOAD': 2}
KEYS = {'tier', 'tier_name', 'channels', 'samplerate', 'biquads_per_channel', 'fir_taps', 'with_music_assistant',
        'estimated_dsp_cpu_percent', 'total_stack_ram_mb', 'usb_audio_bandwidth_mbps', 'recommended',
        'buffer_latency_ms', 'verdict', 'notes', 'basis'}


@functools.lru_cache(maxsize=None)
def cli(*args):
    return subprocess.run([sys.executable, '-B', str(TOOL), *map(str, args)], cwd=ROOT, capture_output=True,
                          text=True, timeout=30)


class Case(unittest.TestCase):
    def check(self, tier, *args):
        done = cli('--tier', tier, *args, '--json')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        return json.loads(done.stdout)

    def refused(self, *args):
        done = cli(*args)
        self.assertEqual((done.returncode, done.stdout), (2, ''), args)
        self.assertIn('error:', done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        return done.stderr

    def rises(self, runs):
        """CPU strictly rises, and RAM and the verdict never improve, along the runs."""
        for before, after in zip(runs, runs[1:]):
            self.assertLess(before['estimated_dsp_cpu_percent'], after['estimated_dsp_cpu_percent'])
            self.assertLessEqual(before['total_stack_ram_mb'], after['total_stack_ram_mb'])
            self.assertLessEqual(RANK[before['verdict']], RANK[after['verdict']])


class ProfileTests(Case):
    @classmethod
    def setUpClass(cls):
        cls.text = PROFILES.read_text(encoding='utf-8')
        cls.data = json.loads(cls.text)
        cls.tiers = {tier['id']: tier for tier in cls.data['tiers']}

    def test_schema(self):
        self.assertEqual((self.data['schema'], self.data['schema_version']),
                         ('garage-audio/hardware-sizing-profiles', 1))

    def test_exactly_the_four_tiers(self):
        self.assertEqual([tier['id'] for tier in self.data['tiers']], list(TIERS))

    def test_tiers_have_the_same_fields(self):
        for tier in self.data['tiers']:
            self.assertEqual(set(tier), set(self.data['tiers'][0]))

    def test_full_stack_is_x86_only(self):
        for name, tier in self.tiers.items():
            self.assertIs(tier['full_stack'], name in X86)
            self.assertEqual(tier['arch'], 'x86_64' if name in X86 else 'arm64')

    def test_agrees_with_the_benchmark_tiers(self):
        other = json.loads((ROOT / 'examples/audio-benchmarks/hardware-tiers.json').read_text(encoding='utf-8'))
        full = {tier['id']: tier['full_stack'] for tier in other['tiers']}
        for mine, theirs in zip(TIERS, ('raspberry-pi-4', 'raspberry-pi-5', 'intel-n100-mini-pc',
                                        'repurposed-office-pc')):
            self.assertIs(self.tiers[mine]['full_stack'], full[theirs])

    def test_installed_ram(self):
        self.assertEqual([self.tiers[name]['ram_mb'] for name in TIERS], [4096, 8192, 16384, 16384])

    def test_capacity_rises_with_the_tier(self):
        factors = [self.tiers[name]['dsp_capacity_factor'] for name in TIERS]
        self.assertEqual(factors, sorted(set(factors)))

    def test_limits_never_fall_with_the_tier(self):
        for field in ('max_channels', 'max_safe_samplerate'):
            values = [self.tiers[name][field] for name in TIERS]
            self.assertEqual(values, sorted(values))
        self.assertEqual([self.tiers[name]['max_safe_samplerate'] for name in TIERS], [48000, 96000, 192000, 192000])

    def test_topologies_fit_the_channel_limit(self):
        need = {'2.0': 2, '2.1': 3, '4.2': 6, '8ch-active-biamp': 8}
        for tier in self.tiers.values():
            self.assertEqual(set(tier['topologies']), {t for t, n in need.items() if n <= tier['max_channels']})

    def test_recommended_buffers(self):
        for tier in self.tiers.values():
            self.assertEqual({k: v['chunksize'] for k, v in tier['recommended'].items()},
                             {'48k': 1024, '96k': 2048, '192k': 4096})
            for value in tier['recommended'].values():
                self.assertEqual(set(value), {'chunksize', 'queuelimit', 'resampler'})
                self.assertIn(value['queuelimit'], (2, 3, 4))
                self.assertRegex(value['resampler'], r'^AsyncSinc (Fast|Balanced|Accurate)$')

    def test_budgets(self):
        for tier in self.tiers.values():
            self.assertEqual(set(tier['ram_budget_mb']),
                             {'host_os', 'camilladsp', 'music_assistant', 'dashboard', 'agent_mcp'})
            self.assertTrue(all(value > 0 for value in tier['ram_budget_mb'].values()))
            disk = dict(tier['disk_budget_gb'])
            self.assertGreaterEqual(disk.pop('recommended_free'), sum(disk.values()))

    def test_labelled_as_estimates(self):
        self.assertEqual(self.data['basis'], 'estimate')
        self.assertIn('No machine of any tier was benchmarked', self.data['note'])

    def test_generic(self):
        for pattern in (r'(?:\d{1,3}\.){3}\d{1,3}', r'/(?:home|Users)/', r'(?i)serial|hostname|\.ts\.net',
                        r'(?i)[0-9a-f]{2}(?::[0-9a-f]{2}){5}'):
            self.assertIsNone(re.search(pattern, self.text), pattern)


class ListTests(Case):
    def test_text(self):
        done = cli('--list-tiers')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([line.split()[0] for line in done.stdout.splitlines()], list(TIERS))

    def test_json(self):
        done = cli('--list-tiers', '--json')
        self.assertEqual(done.returncode, 0)
        self.assertEqual([tier['id'] for tier in json.loads(done.stdout)['tiers']], list(TIERS))

    def test_help(self):
        done = cli('--help')
        self.assertEqual(done.returncode, 0)
        for option in ('--tier', '--channels', '--samplerate', '--biquads-per-ch', '--fir-taps', '--with-ma', '--no-ma',
                       '--json', '--list-tiers'):
            self.assertIn(option, done.stdout)


class ResultTests(Case):
    def test_keys_on_every_tier(self):
        for tier in TIERS:
            result = self.check(tier)
            self.assertEqual(set(result), KEYS)
            self.assertEqual(result['tier'], tier)
            self.assertEqual(set(result['recommended']), {'chunksize', 'queuelimit', 'resampler'})

    def test_defaults(self):
        for tier in TIERS:
            result = self.check(tier)
            self.assertEqual([result[key] for key in ('channels', 'samplerate', 'biquads_per_channel', 'fir_taps',
                                                      'with_music_assistant', 'verdict')],
                             [2, 48000, 8, 0, tier in X86, 'PASS'])

    def test_deterministic(self):
        command = [sys.executable, '-B', str(TOOL), '--tier', 'rpi5_8gb', '--fir-taps', '4096', '--json']
        first, second = (subprocess.run(command, capture_output=True, timeout=30).stdout for _ in range(2))
        self.assertTrue(first)
        self.assertEqual(first, second)

    def test_does_not_depend_on_the_directory(self):
        done = subprocess.run([sys.executable, '-B', str(TOOL), '--tier', 'rpi4_4gb', '--json'], cwd='/',
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.stdout, cli('--tier', 'rpi4_4gb', '--json').stdout)

    def test_usb_bandwidth(self):
        for channels, rate, expected in ((2, 48000, 3.072), (8, 48000, 12.288), (2, 44100, 2.8224),
                                         (16, 192000, 98.304)):
            result = self.check('x86_desktop_16gb', '--channels', channels, '--samplerate', rate)
            self.assertAlmostEqual(result['usb_audio_bandwidth_mbps'], expected)

    def test_high_speed_usb_note(self):
        for channels, rate, expected in ((4, 48000, False), (6, 48000, True), (2, 96000, False), (2, 192000, True)):
            notes = self.check('x86_desktop_16gb', '--channels', channels, '--samplerate', rate)['notes']
            self.assertIs(any('high-speed' in note for note in notes), expected, (channels, rate))

    def test_cpu_by_hand(self):
        # 2 capture formats, resampler, and per channel 8 biquads, format, mixer and limiter; then the wake-ups.
        flops = 2 * 10 + 1024 + 4 * (8 * 9 + 10 + 4 + 8)
        expected = 100 * (flops * 48000 / 1e9 + 60e-6 * 48000 / 1024)
        self.assertAlmostEqual(self.check('rpi4_4gb', '--channels', 4)['estimated_dsp_cpu_percent'], expected, places=2)

    def test_chunksize_follows_the_rate(self):
        for tier in TIERS:
            self.assertEqual([self.check(tier, '--samplerate', rate)['recommended']['chunksize'] for rate in RATES],
                             [1024, 1024, 2048, 2048, 4096, 4096])

    def test_buffer_latency(self):
        self.assertEqual(self.check('rpi4_4gb')['buffer_latency_ms'], 85.33)
        self.assertEqual(self.check('x86_desktop_16gb')['buffer_latency_ms'], 42.67)

    def test_music_assistant_costs_ram_and_no_dsp(self):
        for tier in TIERS:
            alone, full = self.check(tier, '--no-ma'), self.check(tier, '--with-ma')
            self.assertEqual(full['total_stack_ram_mb'] - alone['total_stack_ram_mb'], 1024 + 256 + 256)
            self.assertEqual(full['estimated_dsp_cpu_percent'], alone['estimated_dsp_cpu_percent'])

    def test_text_report(self):
        done = cli('--tier', 'intel_n100_16gb', '--channels', 4)
        self.assertEqual(done.returncode, 0)
        self.assertIn('intel_n100_16gb (Intel N100 Mini-PC 16GB): PASS', done.stdout)
        self.assertIn('estimates, not measurements', done.stdout)

    def test_output_has_no_paths(self):
        for args in (('--tier', 'rpi4_4gb'), ('--tier', 'rpi4_4gb', '--json'), ('--list-tiers',)):
            self.assertNotIn(str(ROOT), cli(*args).stdout)


class VerdictTests(Case):
    def test_full_stack_on_a_pi_is_overload(self):
        for tier in PIS:
            result = self.check(tier, '--with-ma')
            self.assertEqual(result['verdict'], 'OVERLOAD')
            self.assertTrue(any('amd64' in note for note in result['notes']))

    def test_full_stack_on_x86_passes_up_to_four_channels(self):
        for tier in X86:
            for channels, verdict in ((2, 'PASS'), (4, 'PASS'), (5, 'WARN'), (8, 'WARN')):
                self.assertEqual(self.check(tier, '--with-ma', '--channels', channels)['verdict'], verdict)

    def test_eight_channels_with_your_own_camilladsp(self):
        self.assertEqual([self.check(tier, '--no-ma', '--channels', 8)['verdict'] for tier in TIERS],
                         ['WARN', 'PASS', 'PASS', 'PASS'])

    def test_rate_above_the_suggestion_warns(self):
        for tier, good, high in (('rpi4_4gb', 48000, 88200), ('rpi5_8gb', 96000, 176400)):
            self.assertEqual(self.check(tier, '--samplerate', good)['verdict'], 'PASS')
            self.assertEqual(self.check(tier, '--samplerate', high)['verdict'], 'WARN')

    def test_fir_goes_through_all_three_verdicts(self):
        for tier in TIERS:
            seen = [self.check(tier, '--no-ma', '--channels', 6, '--fir-taps', taps)['verdict']
                    for taps in (0, 65536, 131072, 262144, 524288, 1048576)]
            self.assertEqual(seen, sorted(seen, key=RANK.get))
            self.assertEqual(seen[0], 'PASS')
        seen = {self.check('rpi4_4gb', '--channels', 6, '--fir-taps', taps)['verdict']
                for taps in (0, 196608, 1048576)}
        self.assertEqual(seen, set(RANK))

    def test_cpu_thresholds(self):
        for taps in range(0, 1048577, 131072):
            result = self.check('rpi4_4gb', '--channels', 6, '--fir-taps', taps)
            cpu = result['estimated_dsp_cpu_percent']
            self.assertEqual(result['verdict'], 'OVERLOAD' if cpu > 80 else 'WARN' if cpu > 50 else 'PASS')

    def test_warnings_have_notes(self):
        for args in (('--channels', 16), ('--samplerate', 192000), ('--with-ma',)):
            result = self.check('rpi4_4gb', *args)
            self.assertNotEqual(result['verdict'], 'PASS')
            self.assertTrue(result['notes'])

    def test_monotonic_in_channels(self):
        for tier in TIERS:
            for stack in ('--with-ma', '--no-ma'):
                self.rises([self.check(tier, stack, '--channels', n) for n in (2, 3, 4, 6, 8, 12, 16)])

    def test_monotonic_in_samplerate(self):
        for tier in TIERS:
            for taps in (0, 1025, 65536):
                self.rises([self.check(tier, '--samplerate', rate, '--fir-taps', taps) for rate in RATES])

    def test_monotonic_in_biquads(self):
        for tier in TIERS:
            self.rises([self.check(tier, '--channels', 8, '--samplerate', 192000, '--biquads-per-ch', n)
                        for n in (0, 1, 8, 32, 128, 256)])

    def test_monotonic_in_fir_taps(self):
        for tier in TIERS:
            self.rises([self.check(tier, '--fir-taps', n) for n in (0, 1, 1025, 4096, 65536, 1048576)])

    def test_monotonic_in_tier(self):
        for args in ((), ('--channels', 8), ('--channels', 16, '--samplerate', 192000), ('--fir-taps', 1048576),
                     ('--channels', 8, '--samplerate', 96000, '--fir-taps', 131072)):
            for stack in ('--with-ma', '--no-ma'):
                runs = [self.check(tier, stack, *args) for tier in reversed(TIERS)]
                for strong, weak in zip(runs, runs[1:]):
                    self.assertLess(strong['estimated_dsp_cpu_percent'], weak['estimated_dsp_cpu_percent'])
                    self.assertLessEqual(RANK[strong['verdict']], RANK[weak['verdict']])

    def test_range_limits_are_accepted(self):
        result = self.check('rpi4_4gb', '--channels', 16, '--samplerate', 192000, '--biquads-per-ch', 256,
                            '--fir-taps', 1048576)
        self.assertEqual(result['verdict'], 'OVERLOAD')


class RefusalTests(Case):
    def test_missing_tier(self):
        self.assertIn('--tier is required', self.refused())
        self.refused('--json')

    def test_unknown_tier(self):
        for tier in ('rpi3', '', 'RPI4_4GB'):
            self.refused('--tier', tier)

    def test_too_few_channels(self):
        for channels in (1, 0, -2):
            self.refused('--tier', 'rpi4_4gb', f'--channels={channels}')

    def test_too_many_channels(self):
        self.refused('--tier', 'rpi4_4gb', '--channels', 17)

    def test_values_that_are_not_whole_numbers(self):
        for option in ('--channels', '--samplerate', '--biquads-per-ch', '--fir-taps'):
            for value in ('2.5', 'nan', 'many', ''):
                self.refused('--tier', 'rpi4_4gb', option, value)

    def test_bad_samplerate(self):
        for rate in (0, 32000, 47999, 384000):
            self.refused('--tier', 'rpi4_4gb', '--samplerate', rate)

    def test_bad_biquads(self):
        for count in (-1, 257):
            self.refused('--tier', 'rpi4_4gb', f'--biquads-per-ch={count}')

    def test_bad_fir_taps(self):
        for count in (-1, 1048577):
            self.refused('--tier', 'rpi4_4gb', f'--fir-taps={count}')

    def test_both_stack_options(self):
        self.assertIn('not allowed with', self.refused('--tier', 'intel_n100_16gb', '--with-ma', '--no-ma'))

    def test_unknown_and_shortened_options(self):
        self.refused('--tier', 'rpi4_4gb', '--apply')
        self.refused('--tier', 'rpi4_4gb', '--chan', 4)


class RepositoryTests(Case):
    @classmethod
    def setUpClass(cls):
        cls.guide, cls.readme = (path.read_text(encoding='utf-8') for path in (GUIDE, README))

    def test_guide_names_every_tier(self):
        for tier in json.loads(PROFILES.read_text(encoding='utf-8'))['tiers']:
            self.assertIn(f"`{tier['id']}`", self.guide)
            self.assertIn(tier['name'], self.guide)

    def test_guide_has_the_calls_to_action(self):
        for text in ('Run the 10-second host sizing check', 'Pick a validated starter blueprint',
                     'Submit your verified hardware tier via PR'):
            self.assertRegex(self.guide, r'(?m)^#+ .*' + re.escape(text) + '$')

    def test_guide_has_the_required_links(self):
        for target in ('../CONTRIBUTING.md', 'https://github.com/blankenshipz/garage-audio/issues',
                       '../examples/hardware-sizing-kit/README.md', 'BENCHMARKS_AND_SYSTEM_SIZING.md',
                       'recipes/stereo-2.0.md'):
            self.assertIn(f']({target})', self.guide)

    def test_relative_links_resolve(self):
        for path, text in ((GUIDE, self.guide), (README, self.readme)):
            targets = [t for t in re.findall(r'\]\(([^)\s]+)\)', text) if not t.startswith(('https://', '#'))]
            self.assertTrue(targets)
            for target in targets:
                self.assertTrue((path.parent / target.partition('#')[0]).is_file(), target)

    def test_no_discussions(self):
        for path in (GUIDE, README, PROFILES, TOOL):
            self.assertNotIn('/discussions', path.read_text(encoding='utf-8').lower(), path.name)

    def test_pages_state_the_limits(self):
        for text in (self.guide, self.readme):
            self.assertIn('x86_64 only', text)
            self.assertRegex(text, r'estimates?, not (?:a )?measurements?')
        self.assertIn('at most four outputs', self.guide)
        self.assertIn('Beyond the Docker stack', self.guide)

    def test_guide_tables_match_the_profiles(self):
        tiers = json.loads(PROFILES.read_text(encoding='utf-8'))['tiers']
        for tier in tiers:
            rows = [line for line in self.guide.splitlines() if line.startswith(f"| `{tier['id']}` |")]
            matrix = next(row for row in rows if tier['name'] in row)
            self.assertIn(f"| {tier['max_safe_samplerate'] // 1000} kHz |", matrix)
            buffers = next(row for row in rows if 'AsyncSinc' in row)
            best = tier['recommended']['48k']
            self.assertIn(f"| {best['queuelimit']} |", buffers)
            self.assertIn(f"`{best['resampler'].split()[1]}`", buffers)
        totals = [sum(tier['ram_budget_mb'][part] for part in
                      (tier['ram_budget_mb'] if tier['full_stack'] else ('host_os', 'camilladsp'))) for tier in tiers]
        self.assertIn('| **Total** | ' + ' | '.join(f'**{total}**' for total in totals) + ' |', self.guide)

    def test_readme_output_is_real(self):
        blocks = re.findall(r'```console\n\$ python3 (\S+) ([^\n]*)\n(.*?)```', self.readme, re.S)
        self.assertGreaterEqual(len(blocks), 4)
        for script, args, output in blocks:
            self.assertEqual(ROOT / script, TOOL)
            self.assertEqual(cli(*shlex.split(args)).stdout, output, args)

    def test_guide_commands_run(self):
        commands = re.findall(r'(?m)^python3 examples/hardware-sizing-kit/sizing_check\.py (.*)$', self.guide)
        self.assertEqual(len(commands), 2)
        for args in commands:
            self.assertEqual(cli(*shlex.split(args)).returncode, 0)

    def test_tool_uses_only_harmless_modules(self):
        tree = ast.parse(TOOL.read_text(encoding='utf-8'), feature_version=(3, 9))
        found = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        found |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertEqual(found, {'argparse', 'json', 'math', 'pathlib', 'sys'})

    def test_registered_once(self):
        self.assertEqual(RUNNER.read_text(encoding='utf-8').count("'hardware_sizing_kit.py'"), 1)


if __name__ == '__main__':
    unittest.main()
