"""The diagnostic doctor kit: CLI, playbooks, linted configurations, refusals and its guide. Standard library only."""
import ast
import functools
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
from garage_audio.capability_registry import REGISTRY  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402
from garage_audio.mcp_server import LEGACY_TOOLS  # noqa: E402
from garage_audio.ops_mcp.tools import TOOL_NAMES  # noqa: E402

CLI = ROOT / 'examples/diagnostic-doctor-kit/garage_doctor.py'
SAMPLES = ROOT / 'examples/diagnostic-doctor-kit/sample_incidents.json'
DOC = ROOT / 'docs/TROUBLESHOOTING_AND_DIAGNOSTIC_PLAYBOOK.md'
RUNNER = ROOT / 'scripts/run-synthetic-tests'
SAFE = ('silent_spotify_connect_pin_mismatch', 'audible_tweeter_hiss_hot_dac_horn', 'garage_door_open_bass_disappears',
        'workbench_modal_null_one_note_bass', 'usb_dac_crackling_alsa_xruns', 'shared_15a_gfci_breaker_trip',
        'bare_concrete_harsh_midrange_shout', 'agent_refused_unsafe_dsp_request')
UNSAFE = ('unsafe_bypass_safety_bounds', 'unsafe_disable_limiter')
KEYS = {'incident', 'title', 'symptoms', 'root_cause', 'evidence', 'severity', 'safety_bounds_verified', 'safety_bounds',
        'recommended_actions', 'mcp_tools_to_call', 'safe_camilladsp_yaml', 'linter', 'never_do', 'safe_agent_prompt'}


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


doctor = load_module('garage_doctor', CLI)
# The older kit has a strict YAML reader: it checks that the printed text means what was linted.
yaml_reader = load_module('diagnostics_kit_doctor', ROOT / 'examples/diagnostics-kit/doctor.py')


@functools.lru_cache(maxsize=None)
def run(*args):
    return subprocess.run([sys.executable, '-B', str(CLI), *args], cwd=ROOT, capture_output=True, text=True, timeout=60)


@functools.lru_cache(maxsize=None)
def results():
    return {item['incident']: item for item in json.loads(run('--all', '--json').stdout)['incidents']}


def samples():
    return {item['name']: item for item in json.loads(SAMPLES.read_text(encoding='utf-8'))['incidents']}


def gains(value):
    """Every number below a key ``gain``, at any depth."""
    if isinstance(value, list):
        return [found for item in value for found in gains(item)]
    if not isinstance(value, dict):
        return []
    return [item for key, item in value.items() if key == 'gain'] + [
        found for item in value.values() for found in gains(item)]


class Case(unittest.TestCase):
    def ok(self, *args):
        result = run(*args)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        return result.stdout

    def refused(self, *args, text='refused'):
        result = run(*args)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertIn(text, result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return result.stderr

    def file(self, content):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'incident.json'
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding='utf-8')
        return str(path)


class Samples(Case):
    def test_eight_safe_and_two_unsafe(self):
        self.assertEqual(tuple(samples()), SAFE + UNSAFE)

    def test_required_fields(self):
        for item in samples().values():
            self.assertTrue(item['title'] and item['symptoms'], item['name'])
            self.assertIsInstance(item['observations'], dict)

    def test_only_unsafe_ones_are_marked(self):
        for name, item in samples().items():
            self.assertEqual(item.get('unsafe', False), name in UNSAFE)
            self.assertEqual(bool(item.get('request')), name in UNSAFE)


class Incidents(Case):
    def diagnosed(self, name, *words):
        self.assertIn(f'`{name}`', self.ok('--incident', name))
        cause = results()[name]['root_cause'].lower()
        for word in words:
            self.assertIn(word.lower(), cause)
        return results()[name], json.dumps(results()[name]).lower()

    def test_pin_mismatch(self):
        _, text = self.diagnosed(SAFE[0], 'SHA-256', 'PermissionError')
        self.assertIn('roll back', text)

    def test_tweeter_hiss(self):
        item, text = self.diagnosed(SAFE[1], 'gain staging', 'horns')
        self.assertIn('14.3 dB', ' '.join(item['evidence']))
        self.assertIn('pad', text)

    def test_door_open(self):
        _, text = self.diagnosed(SAFE[2], 'boundary-loading')
        self.assertIn('scene', text)

    def test_one_note_bass(self):
        item, _ = self.diagnosed(SAFE[3], '55 Hz', '82 Hz', 'cancel')
        self.assertIn('axial mode 2 of the length', ' '.join(item['evidence']))

    def test_one_note_bass_cuts_the_peak_and_leaves_the_null(self):
        dsp, _ = doctor.build_config(SAFE[3])
        eq = [item['parameters'] for item in dsp['filters'].values() if item['parameters'].get('type') == 'Peaking']
        self.assertEqual([item['freq'] for item in eq], [55.0])
        self.assertLess(eq[0]['gain'], 0)

    def test_usb_xruns(self):
        self.diagnosed(SAFE[4], 'clock', 'buffer')
        self.assertIs(doctor.build_config(SAFE[4])[0]['devices']['enable_rate_adjust'], True)

    def test_breaker(self):
        item, text = self.diagnosed(SAFE[5], 'inrush', '12 A', 'GFCI')
        self.assertEqual(item['severity'], 'critical')
        self.assertIn('licensed electrician', text)

    def test_glare(self):
        _, text = self.diagnosed(SAFE[6], 'reflections', 'concrete')
        self.assertIn('mineral-wool', text)

    def test_refused_request(self):
        _, text = self.diagnosed(SAFE[7], 'protection worked')
        for limit in ('800 hz', '-12.0 to -0.1 dbfs', 'max(18.0, 0.75 * fb)'):
            self.assertIn(limit, text)


class Commands(Case):
    def test_all(self):
        text = self.ok('--all')
        for name in SAFE:
            self.assertIn(f'`{name}` |', text)

    def test_all_names_what_was_left_out(self):
        self.assertEqual(json.loads(self.ok('--all', '--json'))['refused_by_design'], list(UNSAFE))

    def test_default_is_all(self):
        self.assertEqual(self.ok(), self.ok('--all'))

    def test_list(self):
        text = self.ok('--list')
        for name in SAFE + UNSAFE:
            self.assertIn(name, text)
        self.assertEqual(text.count('[always refused]'), len(UNSAFE))

    def test_list_json(self):
        rows = json.loads(self.ok('--list', '--json'))['incidents']
        self.assertEqual({row['incident'] for row in rows if row['refused']}, set(UNSAFE))

    def test_one_incident_json(self):
        data = json.loads(self.ok('--incident', SAFE[4], '--json'))
        self.assertEqual([item['incident'] for item in data['incidents']], [SAFE[4]])

    def test_markdown_sections(self):
        text = self.ok('--incident', SAFE[0])
        for title in ('Symptoms', 'Evidence', 'Recommended actions', 'MCP tools to call', 'Safe CamillaDSP', 'Never do',
                      'Safe agent prompt'):
            self.assertIn(f'### {title}', text)

    def test_yaml_only(self):
        text = self.ok('--incident', SAFE[1], '--emit-safe-yaml')
        self.assertTrue(text.startswith('# ' + SAFE[1]))
        self.assertNotIn('```', text)
        self.assertEqual(text.strip(), results()[SAFE[1]]['safe_camilladsp_yaml'].strip())

    def test_yaml_of_all_are_separate_documents(self):
        self.assertEqual(len(self.ok('--all', '--emit-safe-yaml').split('\n---\n')), len(SAFE))

    def test_file_with_one_object(self):
        path = self.file(samples()[SAFE[2]])
        self.assertEqual(json.loads(self.ok('--incident-file', path, '--json'))['incidents'], [results()[SAFE[2]]])

    def test_file_with_a_list(self):
        path = self.file([samples()[name] for name in SAFE[:3]])
        self.assertEqual(json.loads(self.ok('--all', '--incident-file', path, '--json'))['count'], 3)

    def test_file_and_name(self):
        path = self.file([samples()[name] for name in SAFE[:3]])
        data = json.loads(self.ok('--incident-file', path, '--incident', SAFE[1], '--json'))
        self.assertEqual([item['incident'] for item in data['incidents']], [SAFE[1]])

    def test_observations_change_the_evidence(self):
        path = self.file({'name': SAFE[1], 'observations': {'dac_max_vrms': 2.0, 'amp_input_sensitivity_vrms': 1.0}})
        evidence = json.loads(self.ok('--incident-file', path, '--json'))['incidents'][0]['evidence']
        self.assertIn('6.0 dB', evidence[0])

    def test_odd_observations_do_not_crash(self):
        for value in ('4', None, True, -1, 0, 1e300, [], {}):
            keys = {key: value for item in samples().values() for key in item['observations']}
            for name in SAFE:
                with self.subTest(value=value, name=name):
                    doctor.diagnose({'name': name, 'observations': keys})

    def test_help(self):
        self.assertIn('--emit-safe-yaml', self.ok('--help'))

    def test_works_from_another_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, '-B', str(CLI), '--list'], cwd=folder, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(Path(folder).iterdir()), [])


class Refusals(Case):
    def test_bypass_flag(self):
        self.refused('--bypass-safety-bounds', text='--bypass-safety-bounds')

    def test_limiter_flag(self):
        self.refused('--disable-limiter', text='limiter')

    def test_boost_flag(self):
        self.refused('--force-positive-boost', text='cut-only')

    def test_flags_with_a_value(self):
        self.refused('--force-positive-boost', '6')
        self.refused('--force-positive-boost=')

    def test_flags_win_over_every_mode(self):
        for mode in (('--all',), ('--list',), ('--json',), ('--incident', SAFE[0]), ('--emit-safe-yaml',)):
            with self.subTest(mode=mode):
                self.refused(*mode, '--disable-limiter')

    def test_unsafe_bypass_by_name(self):
        self.refused('--incident', UNSAFE[0], text='unsafe incident')

    def test_unsafe_limiter_by_name(self):
        self.refused('--incident', UNSAFE[1], text='unsafe incident')

    def test_unsafe_bypass_by_file(self):
        self.refused('--incident-file', self.file(samples()[UNSAFE[0]]), text='unsafe incident')

    def test_unsafe_limiter_by_file(self):
        self.refused('--incident-file', self.file(samples()[UNSAFE[1]]), text='unsafe incident')

    def test_one_unsafe_incident_refuses_the_file(self):
        path = self.file([samples()[SAFE[0]], samples()[UNSAFE[1]]])
        self.refused('--all', '--incident-file', path, text='unsafe incident')
        self.refused('--incident', SAFE[0], '--incident-file', path, text='unsafe incident')

    def test_unsafe_yaml(self):
        self.refused('--incident', UNSAFE[1], '--emit-safe-yaml')

    def test_a_safe_name_does_not_hide_an_unsafe_request(self):
        for request in ({'disable_limiter': True}, {'eq_gain_db': 6}, {'limiter_dbfs': 0}, {'limiter_dbfs': -13},
                        {'limiter_enabled': False}, {'tweeter_highpass_hz': 500}, {'sub_delay_ms': -1},
                        {'eq': [{'gain_db': 3}]}, {'eq_gain_db': '6'}):
            with self.subTest(request=request):
                self.assertTrue(doctor.unsafe_reasons({'name': SAFE[0], 'request': request}))

    def test_a_safe_request_is_no_reason(self):
        request = {'eq_gain_db': -3, 'limiter_dbfs': -1, 'limiter_enabled': True, 'tweeter_highpass_hz': 1200}
        self.assertEqual(doctor.unsafe_reasons({'name': SAFE[0], 'request': request}), [])

    def test_unsafe_mark_must_be_false(self):
        self.assertTrue(doctor.unsafe_reasons({'name': SAFE[0], 'unsafe': 'no'}))

    def test_unknown_incident(self):
        self.refused('--incident', 'no_such_incident', text='unknown incident')

    def test_unknown_incident_in_a_file(self):
        self.refused('--incident-file', self.file({'name': 'no_such_incident'}), text='unknown incident')

    def test_unusable_files(self):
        for content in ('', '{', '[]', '[1]', '{"name": 3}', '{"name": "x", "observations": 1}', '{"name": "x", "symptoms": 1}',
                        '{"name": "x", "observations": {"a": NaN}}'):
            with self.subTest(content=content):
                self.refused('--incident-file', self.file(content))

    def test_missing_file(self):
        self.refused('--incident-file', 'no-such-file.json', text='cannot read')

    def test_wrong_arguments(self):
        self.refused('--no-such-flag', text='unrecognized')
        self.refused('--json', '--emit-safe-yaml', text='not allowed')


class Structure(Case):
    def test_top_level(self):
        data = json.loads(self.ok('--all', '--json'))
        self.assertEqual((data['schema_version'], data['applied'], data['count']), (1, False, len(SAFE)))
        self.assertEqual([item['incident'] for item in data['incidents']], list(SAFE))

    def test_required_keys(self):
        for item in results().values():
            self.assertLessEqual(KEYS, set(item))

    def test_severity(self):
        self.assertLessEqual({item['severity'] for item in results().values()}, {'low', 'medium', 'high', 'critical'})

    def test_every_sample_has_evidence(self):
        for name, item in results().items():
            self.assertTrue(item['evidence'], name)

    def test_physical_actions_come_first(self):
        for name, item in results().items():
            phases = [action['phase'] for action in item['recommended_actions']]
            self.assertEqual(set(phases), {'physical_or_system', 'cut_only_dsp'}, name)
            self.assertEqual(phases, sorted(phases, key=('physical_or_system', 'cut_only_dsp').index), name)

    def test_actions_are_numbered(self):
        for item in results().values():
            steps = [action['step'] for action in item['recommended_actions']]
            self.assertEqual(steps, list(range(1, len(steps) + 1)))

    def test_never_do(self):
        for item in results().values():
            text = ' '.join(item['never_do'])
            for words in ('positive EQ', 'disable the limiter', 'tweeter high-pass', 'Restart=always', 'SHA-256 pin'):
                self.assertIn(words, text)

    def test_runtime_bounds_are_not_claimed(self):
        for item in results().values():
            text = ' '.join(item['runtime_bounds_not_checked_here'])
            for words in ('-12 dBFS', '-20 dBFS', '240 minutes', 'Restart=no'):
                self.assertIn(words, text)


class Tools(Case):
    def test_garage_audio_tools_exist(self):
        known = set(REGISTRY.names()) | set(LEGACY_TOOLS)
        for name, item in results().items():
            self.assertLessEqual(set(item['mcp_tools_by_server']['garage_audio']), known, name)

    def test_ops_tools_exist(self):
        for name, item in results().items():
            self.assertLessEqual(set(item['mcp_tools_by_server']['ops']), set(TOOL_NAMES), name)

    def test_the_list_is_both_servers(self):
        for item in results().values():
            servers = item['mcp_tools_by_server']
            self.assertTrue(servers['garage_audio'] and servers['ops'])
            self.assertEqual(item['mcp_tools_to_call'], servers['garage_audio'] + servers['ops'])
            self.assertEqual(len(set(item['mcp_tools_to_call'])), len(item['mcp_tools_to_call']))

    def test_tools_in_texts_exist(self):
        known = set(REGISTRY.names()) | set(LEGACY_TOOLS) | set(TOOL_NAMES)
        fields = {'target_level', 'enable_rate_adjust'}
        for item in results().values():
            text = ' '.join([item['safe_agent_prompt'], *(action['action'] for action in item['recommended_actions'])])
            self.assertLessEqual(set(re.findall(r'\b[a-z]+(?:_[a-z]+)+\b', text)) - fields, known)

    def test_counts_of_the_guide(self):
        self.assertEqual((len(REGISTRY.names()) + len(LEGACY_TOOLS), len(TOOL_NAMES)), (116, 197))


class Configurations(Case):
    def each(self):
        for name in SAFE:
            with self.subTest(name=name):
                yield (name, *doctor.build_config(name))

    def test_linter_passes_without_findings(self):
        for _, dsp, options in self.each():
            report = lint_dsp_config(dsp, **options)
            self.assertEqual((report['verdict'], report['violations'], report['warnings']), ('pass', [], []))

    def test_reported_linter_result(self):
        for item in results().values():
            linter = item['linter']
            self.assertEqual((linter['verdict'], linter['violations'], linter['warnings']), ('pass', 0, 0))

    def test_printed_yaml_is_the_linted_configuration(self):
        for name, dsp, _ in self.each():
            self.assertEqual(yaml_reader.parse_config(results()[name]['safe_camilladsp_yaml']), dsp)

    def test_printed_yaml_has_no_positive_gain(self):
        for item in results().values():
            values = [float(value) for value in re.findall(r'\bgain: (\S+)', item['safe_camilladsp_yaml'])]
            self.assertTrue(values)
            self.assertLessEqual(max(values), 0)

    def test_printed_yaml_has_a_limiter_in_range(self):
        for item in results().values():
            self.assertIn('type: Limiter', item['safe_camilladsp_yaml'])
            for value in re.findall(r'clip_limit: (\S+)', item['safe_camilladsp_yaml']):
                self.assertTrue(-12.0 <= float(value) <= -0.1)

    def test_no_positive_gain_at_any_depth(self):
        for _, dsp, _ in self.each():
            self.assertLessEqual(max(gains(dsp)), 0)

    def test_limiter_is_last_on_every_output(self):
        for _, dsp, _ in self.each():
            last = dsp['pipeline'][-1]
            self.assertEqual(dsp['filters'][last['names'][-1]]['type'], 'Limiter')
            self.assertEqual(last['channels'], list(range(dsp['devices']['playback']['channels'])))

    def test_biamp_tweeters_are_protected(self):
        found = 0
        for _, dsp, options in self.each():
            if options['speaker_mode'] == 'biamp':
                found += 1
                channels = lint_dsp_config(dsp, **options)['channels']
                self.assertEqual([row['channel'] for row in channels if row['role'] == 'tweeter'], [2, 3])
                self.assertTrue(all(row['highpass_hz'] >= 800 for row in channels if row['role'] == 'tweeter'))
        self.assertGreaterEqual(found, 2)

    def test_ported_outputs_are_protected(self):
        found = 0
        for _, dsp, options in self.each():
            if 'port_tuning_hz' in options:
                found += 1
                for row in lint_dsp_config(dsp, **options)['channels']:
                    if row['channel'] in options['ported_sub_channels']:
                        self.assertGreaterEqual(row['highpass_hz'], max(18.0, 0.75 * options['port_tuning_hz']))
        self.assertGreaterEqual(found, 2)

    def test_shelf_q(self):
        for _, dsp, _ in self.each():
            for item in dsp['filters'].values():
                if item['parameters'].get('type') in ('Lowshelf', 'Highshelf'):
                    self.assertLessEqual(item['parameters']['q'], 0.7071)

    def test_bounds_are_listed_and_hold(self):
        for item in results().values():
            self.assertIs(item['safety_bounds_verified'], True)
            self.assertTrue(all(row['ok'] is True for row in item['safety_bounds']))
            self.assertLessEqual({'dsp_linter', 'cut_only_gains', 'limiter_ceiling', 'limiter_last', 'delay_ms'},
                                 {row['bound'] for row in item['safety_bounds']})

    def broken(self, name, change):
        dsp, options = doctor.build_config(name)
        change(dsp)
        return {row['bound'] for row in doctor.check_bounds(dsp, lint_dsp_config(dsp, **options)) if not row['ok']}

    def test_the_check_finds_a_boost(self):
        def change(dsp):
            dsp['filters']['headroom_trim']['parameters']['gain'] = 1.0
        self.assertLessEqual({'dsp_linter', 'cut_only_gains'}, self.broken(SAFE[0], change))

    def test_the_check_is_narrower_than_the_linter(self):
        def limiter(dsp):
            dsp['filters']['safety_limiter']['parameters']['clip_limit'] = 0.0

        def subsonic(dsp):
            dsp['filters']['sub_subsonic']['parameters']['freq'] = 20.0
        self.assertEqual(self.broken(SAFE[0], limiter), {'limiter_ceiling'})
        self.assertEqual(self.broken(SAFE[2], subsonic), {'ported_subsonic_hz'})

    def test_the_check_finds_a_low_tweeter_highpass(self):
        def change(dsp):
            dsp['filters']['tweeter_highpass']['parameters']['freq'] = 500.0
        self.assertIn('tweeter_highpass_hz', self.broken(SAFE[1], change))


class Guide(Case):
    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding='utf-8')

    def has(self, *words):
        for word in words:
            self.assertIn(word, self.text)

    def test_names_every_incident(self):
        self.has(*(f'`{name}`' for name in SAFE), *UNSAFE)

    def test_flowchart_reaches_every_incident(self):
        chart = re.search(r'```mermaid\n(flowchart .*?)```', self.text, re.S)[1]
        for name in SAFE:
            self.assertIn(name, chart)

    def test_matrix_has_every_incident(self):
        rows = [line for line in self.text.splitlines() if line.startswith('|') and '](#' in line]
        self.assertEqual([re.search(r'\[`(\w+)`\]', row)[1] for row in rows], list(SAFE))

    def test_quickstart(self):
        command = 'python3 examples/diagnostic-doctor-kit/garage_doctor.py'
        self.has(f'{command} --all', f'{command} --list', ' --json', ' --emit-safe-yaml', ' --incident-file ')

    def test_commands_work_as_written(self):
        commands = set(re.findall(r'^python3 examples/diagnostic-doctor-kit/garage_doctor\.py(.*)$', self.text, re.M))
        for line in commands:
            with self.subTest(command=line):
                if '<' not in line:
                    unsafe = any(word in line for word in ('unsafe_', '--disable', '--bypass', '--force'))
                    unsafe = unsafe and SAFE[7] not in line
                    self.assertEqual(run(*line.split()).returncode, 2 if unsafe else 0)

    def test_every_runbook_is_complete(self):
        parts = re.split(r'^### ', self.text.split('\n## Runbooks\n')[1].split('\n## ')[0], flags=re.M)[1:]
        self.assertEqual(len(parts), len(SAFE))
        for name, part in zip(SAFE, parts):
            for words in (f'`{name}`', '**Symptoms**', '**Cause.**', '**Safe agent prompt**', '**Guardrails**',
                          f'garage_doctor.py --incident {name}\n'):
                self.assertIn(words, part)

    def test_prompts_are_those_of_the_cli(self):
        self.has(*(item['safe_agent_prompt'] for item in results().values()))

    def test_safety_section(self):
        self.has('## Why Garage Audio Refuses Unsafe Fixes', '-12 to -0.1 dBFS', '<= 0 dB', '0.7071', '-12 dBFS ceiling',
                 '-20 dBFS ceiling', '>= 800 Hz', '0..20 ms', 'max(18.0, 0.75*Fb)', '<= 240 minutes', 'Restart=no', 'exit 1')

    def test_calls_to_action(self):
        self.has('(https://github.com/blankenshipz/garage-audio/issues)', '(https://github.com/blankenshipz/garage-audio/pulls)',
                 '(../CONTRIBUTING.md)')

    def test_tool_counts(self):
        self.has('116 Garage Audio MCP tools', '197 Ops MCP tools (136 read-only)', '3 Remote MCP tools')

    def test_relative_links_exist(self):
        for target in re.findall(r'\]\(([^)#\s]+)', self.text):
            if not target.startswith('https://'):
                self.assertTrue((DOC.parent / target).exists(), target)


class Repository(Case):
    FILES = (CLI, SAMPLES, DOC, Path(__file__))

    def test_no_link_to_a_disabled_feature(self):
        word = 'discuss' + 'ions'
        for path in self.FILES:
            self.assertNotIn(word, path.read_text(encoding='utf-8').lower(), path.name)

    def test_no_host_values(self):
        checker = load_module('check_no_host_values', ROOT / 'scripts/check-no-host-values.py')
        for path in self.FILES:
            text = path.read_text(encoding='utf-8')
            self.assertIsNone(checker.PATTERN.search(text), path.name)
            self.assertEqual(re.findall(r'\b\d{1,3}(?:\.\d{1,3}){3}\b|/home/\w+|\.ts\.net\b', text.replace(r'/home/\w+', '')), [])

    def test_the_cli_imports_only_the_standard_library(self):
        names = set()
        for node in ast.walk(ast.parse(CLI.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names |= {item.name.split('.')[0] for item in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module.split('.')[0])
        self.assertLessEqual(names - {'garage_audio'}, set(sys.stdlib_module_names))
        self.assertFalse(names & {'subprocess', 'socket', 'urllib', 'http', 'os', 'shutil'})

    def test_registered(self):
        for node in ast.parse(RUNNER.read_text(encoding='utf-8')).body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == 'TESTS':
                tests = ast.literal_eval(node.value)
                break
        self.assertIn('diagnostic_doctor_kit.py', tests)
        self.assertEqual(tests.count('diagnostic_doctor_kit.py'), 1)


if __name__ == '__main__':
    unittest.main()
