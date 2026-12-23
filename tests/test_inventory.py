"""Every tests/*.py file is classified, so a new test cannot be forgotten. Synthetic, standard library only.

Groups:
  synthetic   the TESTS tuple in scripts/run-synthetic-tests (parsed, not repeated here)
  dependency  the python-dependency-tests job in .github/workflows/ci.yml (parsed too)
  LIVE        contacts a host, Docker or a browser; never run it without reading it
  HELPERS     used by other tests, not run alone; *_fixture.py and *_fixtures.py match by name
  UNREVIEWED  not promoted yet: not read closely, or blocked by the reason next to the name;
              this list may only shrink

A new test normally goes into the runner or the CI job and needs no edit here.
This file only reads the others. It never imports or runs them.
"""
import ast
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = 'scripts/run-synthetic-tests'
WORKFLOW = '.github/workflows/ci.yml'
JOB = 'python-dependency-tests'

LIVE = (
    'audio_boot_live.py',
    'audio_config_transport.py',
    'audio_network.py',
    'audio_network_live.py',
    'audio_receiver_metadata.py',
    'connect_daemon_observation.py',
    'connect_installed_readback.py',
    'normal_fault_runner.py',
    'normal_transport_file.py',
    'run_audio_container_file.py',
    'run_spotify_protocol.py',
    'spotify_socket_soloist.py',
)
# Imported by another test, or started by one inside its container.
HELPERS = (
    'audio_container_journey.py',
    'connect_combined_host.py',
    'connect_combined_worker.py',
    'ma_bridge_worker.py',
    'measurement_job_receipts.py',
    'normal_ma_worker.py',
)
HELPER_PATTERN = re.compile(r'_fixtures?\.py$')
UNREVIEWED = (
    'agent_streaming.py',
    'audio_boot_settings.py',
    'audio_config.py',
    'audio_config_render.py',
    'audio_config_tools.py',
    'audio_config_transactions.py',
    'audio_device_metadata.py',
    'audio_observer_compose.py',
    'audio_observer_trace.py',
    'audio_pending.py',
    'audio_qualification.py',
    'audio_readiness.py',
    'audio_receiver_scan.py',
    'audio_review_fixes.py',
    'audio_scalar.py',
    'audio_scalar_races.py',
    'audio_source_readback.py',
    'audio_squeez_witness.py',
    'audio_zero_file.py',
    'cli_transport_barrier.py',
    'commissioning_proof.py',
    'connect_cancel_file.py',
    'connect_clock_ownership.py',
    'connect_native_file.py',
    'connect_private_volume.py',
    'dashboard_sessions.py',  # synthetic; needs jsonschema, so it belongs in the CI job
    'dashboard_status_latency.py',
    'hardware_capabilities.py',
    'helper_muted_review.py',
    'ma_bridge_file.py',
    'ma_enrollment.py',
    'ma_enrollment_installer.py',
    'ma_provider_context.py',
    'mcp_client.py',
    'measurement_camilla.py',
    'measurement_correction.py',
    'measurement_human_channel.py',
    'measurement_job_lifecycle.py',
    'measurement_jobs.py',
    'measurement_jobs_http_mcp.py',
    'measurement_mcp.py',
    'measurement_workflow.py',
    'music_transport.py',
    'music_transport_file.py',
    'native.py',
    'native_playback.py',
    'normal_line_guards.py',
    'normal_line_render.py',
    'normal_policy.py',
    'oauth_flow.py',
    'offline.py',
    'policy_namespace.py',
    'private_records.py',  # synthetic; needs jsonschema, so it belongs in the CI job
    'producer.py',
    'remote_mcp.py',
    'remote_oauth.py',
    'room_profiles_domain.py',  # needs jsonschema and PIL, and a macOS-only temporary directory
    'run_audio_next.py',
    'runtime_readback.py',
    'safety.py',
    'speaker_controls.py',
    'speaker_file.py',
    'speaker_guardian.py',
    'speaker_http.py',
    'speaker_logout.py',
    'speaker_review_fixes.py',
    'spotify_setup.py',
    'spotify_setup_compat.py',
    'spotify_socket_guard.py',
    'squeez_gain_writer.py',
    'test_active_control.py',
    'test_connect_adapter.py',
    'test_connect_authority.py',
    'test_connect_lease.py',
    'test_connect_runtime.py',
    'trusted_lan.py',  # synthetic; needs jsonschema, so it belongs in the CI job
    'webserver_lifecycle.py',  # synthetic; needs jsonschema, so it belongs in the CI job
)
# Lower this whenever a file leaves UNREVIEWED. Never raise it: classify the new file instead.
UNREVIEWED_MAX = 77


def runner_tuple(name):
    """A top-level tuple of strings in the runner, which has no .py suffix and is not imported."""
    text = (ROOT / RUNNER).read_text(encoding='utf-8')
    # Ends at the first closing parenthesis that is not inside a comment or a string.
    found = re.search(rf"^{name} = (\((?:[^()#'\"]|#[^\n]*|'[^'\n]*'|\"[^\"\n]*\")*\))", text, re.M)
    if not found:
        raise AssertionError(f'{RUNNER}: no {name} = ( ... ) block')
    return ast.literal_eval(found[1])


def dependency_tests():
    """tests/<name>.py entries in the one CI job, not in the rest of the workflow or in comments."""
    text = (ROOT / WORKFLOW).read_text(encoding='utf-8')
    job = re.search(rf'^  {JOB}:[^\n]*\n(.*?)(?=^ {{0,2}}[^\s#]|\Z)', text, re.M | re.S)
    if not job:
        raise AssertionError(f'{WORKFLOW}: no {JOB} job')
    code = re.sub(r'(^|\s)#[^\n]*', r'\1', job[1])
    return set(re.findall(r'\btests/([\w-]+\.py)\b', code))


class Inventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = {path.name: path for path in (ROOT / 'tests').glob('*.py')}
        cls.synthetic = set(runner_tuple('TESTS'))
        cls.dependency = dependency_tests()
        cls.variables = runner_tuple('LIVE_VARIABLES')

    def none(self, names, message):
        if names:
            self.fail(f"{message}: {', '.join(sorted(names))}")

    def test_parsed_lists_are_not_empty(self):
        self.assertIn(Path(__file__).name, self.synthetic)
        self.assertTrue(self.dependency, f'{WORKFLOW}: no tests/*.py entry found in {JOB}')
        self.assertTrue(self.variables, f'{RUNNER}: LIVE_VARIABLES is empty')

    def test_every_file_is_classified(self):
        known = self.synthetic | self.dependency | {*LIVE, *HELPERS, *UNREVIEWED}
        self.none({name for name in self.files if name not in known and not HELPER_PATTERN.search(name)},
                  f'unclassified; add to TESTS in {RUNNER}, to {JOB} in {WORKFLOW}, '
                  'or to LIVE or HELPERS in tests/test_inventory.py')

    def test_live_and_unreviewed_files_are_not_run_automatically(self):
        for group, names in (('LIVE', LIVE), ('UNREVIEWED', UNREVIEWED)):
            for where, listed in ((RUNNER, self.synthetic), (WORKFLOW, self.dependency)):
                with self.subTest(group=group, where=where):
                    self.none(set(names) & listed, f'in {group} but also run by {where}')

    def test_literal_groups_do_not_overlap(self):
        names = [*LIVE, *HELPERS, *UNREVIEWED]
        self.none({name for name in names if names.count(name) > 1}, 'listed more than once in this file')

    def test_every_listed_file_exists(self):
        listed = self.synthetic | self.dependency | {*LIVE, *HELPERS, *UNREVIEWED}
        self.none(listed - set(self.files), 'listed but missing from tests/')

    def test_files_that_name_a_live_variable_are_live(self):
        """A file that is run automatically may use a name as test data, but may not read the variable."""
        names = '|'.join(map(re.escape, self.variables))
        mention = re.compile(rf'\b(?:{names})\b')
        read = re.compile(rf"""(?:(?<![\w.])(?:os\.)?environ(?:\.\w+\(|\[)|\bgetenv\()\s*['"](?:{names})['"]"""
                          rf"""|['"](?:{names})['"]\s+(?:not\s+)?in\s+(?:os\.)?environ\b""")
        automatic = self.synthetic | self.dependency
        wrong = set()
        for name, path in self.files.items():
            if name not in LIVE and (read if name in automatic else mention).search(path.read_text(encoding='utf-8')):
                wrong.add(name)
        self.none(wrong, 'uses a variable that switches live checks on, so it belongs in LIVE')

    def test_unreviewed_only_shrinks(self):
        self.assertLessEqual(len(UNREVIEWED), UNREVIEWED_MAX,
                             'UNREVIEWED grew; read the new file and classify it instead of raising the limit')


if __name__ == '__main__':
    unittest.main()
