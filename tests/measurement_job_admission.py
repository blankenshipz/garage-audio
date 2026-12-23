"""Admission failures and unreadable records are refusals, never crashes. Stand-ins only: no device, no sound.

Standard library only. Drives the real Jobs store with a small stand-in app and verifier.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import measurement_hardware, measurement_route
from garage_audio.human_authority import HumanIdentity
from garage_audio.measurement_jobs import MAX_JOB_BYTES, MAX_JOBS, JobFailure, Jobs, digest

SESSION = 'a'*32
JOB = 'b'*32
DAMAGED = 'e'*32
FAILURES = (
    subprocess.TimeoutExpired(['stand-in'], 1),
    subprocess.CalledProcessError(1, ['stand-in']),
    measurement_hardware.audio_device.DeviceUnavailable('stand-in device not present'),
    IndexError('stand-in'),
    PermissionError('stand-in'),
)


class StandInVerifier:
    def load(self): return {'realm': 'stand-in'}, 'c'*64
    def current(self, identity, fresh=False): return True


class StandInApp:
    human_approval_available = True
    human_approval_unavailable_reason = None

    def __init__(self, root):
        self.root = root
        self.session = {'id': SESSION, 'state': 'planned', 'plan': {'target': 'server-umik-umc', 'sample_rate': 48000,
            'orientation': '90', 'positions': ['seat'], 'channels': ['left']}}

    def read(self, collection, identifier):
        if (collection, identifier) != ('sessions', SESSION): raise ValueError('stand-in session mismatch')
        return self.session


def record(identifier, state='awaiting_human', **changes):
    """The smallest record the store reads, with a grant so that clearing it can be seen."""
    now = time.time()
    return {'id': identifier, 'session_id': SESSION, 'epoch': 'stand-in-earlier-epoch', 'state': state,
            'manifest': {'version': 2, 'adapter': 'file-null'}, 'manifest_sha256': 'd'*64, 'updated_at': now,
            'approval': {'approved': False}, '_grant': {'stand-in': True},
            'history': [{'state': state, 'at': now, 'reason': 'stand-in'}], **changes}


def encoded(value): return json.dumps(value).encode()


def without(key):
    value = record(DAMAGED); del value[key]
    return encoded(value)


UNREADABLE = {
    'empty': b'',
    'invalid JSON': encoded(record(DAMAGED))[:-20],
    'NaN is not JSON': encoded(record(DAMAGED, updated_at=float('nan'))),
    'invalid UTF-8': encoded(record(DAMAGED, note='x')).replace(b'"x"', b'"\xff"'),
    'UTF-16': json.dumps(record(DAMAGED)).encode('utf-16'),
    'deep nesting': b'['*(MAX_JOB_BYTES//2),
    'list': encoded([record(DAMAGED)]),
    'null': b'null',
    **{'no '+key: without(key) for key in ('id', 'state', 'session_id', 'epoch', 'manifest', 'history')},
    'id differs from directory': encoded(record(JOB)),
    'history is not a list': encoded(record(DAMAGED, history={})),
    'history entry is not an object': encoded(record(DAMAGED, history=[{'state': 'awaiting_human'}, 'stand-in'])),
    **{f'state is {value!r}': encoded(record(DAMAGED, state=value)) for value in ([], {}, 1, None)},
    'session_id is not a string': encoded(record(DAMAGED, session_id=1)),
    'epoch is not a string': encoded(record(DAMAGED, epoch=1)),
    'manifest is a list': encoded(record(DAMAGED, manifest=[])),
    'number overflows to infinity': encoded(record(DAMAGED, updated_at='x')).replace(b'"x"', b'1e999'),
    'grant is a list': encoded(record(DAMAGED, 'approved', _grant=['stand-in'])),
    'grant is an empty list': encoded(record(DAMAGED, 'approved', _grant=[])),
}


class StoreCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve(); root.chmod(0o700)
        # Same readiness answer on every machine, including a commissioned one.
        policy = patch.object(measurement_hardware, 'POLICY', root/'no-measurement-policy.json')
        policy.start(); self.addCleanup(policy.stop)
        self.app = StandInApp(root)
        self.jobs = Jobs(self.app, StandInVerifier())

    def assert_no_job(self):
        self.assertEqual([p for p in self.jobs.root.iterdir() if p.is_dir()], [])
        self.assertEqual(list(self.jobs.root.rglob('job.json')), [])

    def write(self, identifier, data):
        directory = self.jobs.root/identifier; directory.mkdir(mode=0o700, exist_ok=True)
        path = directory/'job.json'; path.write_bytes(data); path.chmod(0o600)
        return path

    def identity(self):
        now = time.time()
        return HumanIdentity('operator', 'stand-in', 1, 'c'*64, 'stand-in', now, now+300, time.monotonic())

    def snapshot(self):
        """Every entry below the store with its bytes, except the lock file."""
        return {str(p.relative_to(self.jobs.root)): p.read_bytes() if p.is_file() else None
                for p in self.jobs.root.rglob('*') if p.name != 'jobs.lock'}

    def assert_refused(self, code, call, *arguments):
        with self.assertRaises(JobFailure) as raised: call(*arguments)
        self.assertEqual(raised.exception.code, code)
        return raised.exception


class AdmissionTests(StoreCase):
    def write_approved_job(self):
        """A record that is current in every respect checked before hardware admission."""
        now = time.time()
        manifest = {'version': 4, 'adapter': 'hardware', 'session_revision': digest(self.app.session)}
        identity = {'user': 'operator', 'realm': 'stand-in', 'version': 1, 'verifier_hash': 'c'*64, 'session': 'stand-in',
                    'authenticated_at': now, 'expires_at': now+300, 'authenticated_monotonic': time.monotonic()}
        job = {'id': JOB, 'session_id': SESSION, 'epoch': self.jobs.epoch, 'state': 'approved', 'adapter': 'hardware',
               'manifest': manifest, 'manifest_sha256': digest(manifest), 'manifest_file_sha256': 'd'*64,
               'created_at': now, 'updated_at': now, 'approval': {'approved': True}, 'authority_consumed': False,
               '_grant': {'identity': identity, 'manifest_sha256': digest(manifest), 'expires_at': now+60,
                          'expires_monotonic': time.monotonic()+60, 'consumed': False},
               'history': [{'state': 'approved', 'at': now, 'reason': 'stand-in'}]}
        return self.write(JOB, encoded(job))

    def test_failed_preparation_is_refused_and_leaves_nothing(self):
        requirements = measurement_hardware.readiness()['requirements']
        self.assertTrue(requirements)
        for error in FAILURES:
            with self.subTest(type(error).__name__), \
                    patch.object(measurement_hardware, 'prepare', side_effect=error) as prepare:
                with self.assertRaises(JobFailure) as raised:
                    self.jobs.request(SESSION, 'seat', 'left', 'hardware')
                prepare.assert_called_once()
                self.assertEqual(raised.exception.code, 'hardware_prerequisites_required')
                self.assertEqual(raised.exception.requirements, requirements)
                self.assert_no_job()

    def test_readiness_failing_too_is_still_a_refusal(self):
        # Both the preparation and the readiness report call admission, so one fault can hit both.
        for name in ('admission', 'readiness'):
            for error in (IndexError('stand-in'), subprocess.TimeoutExpired(['stand-in'], 1)):
                with self.subTest(name, error=type(error).__name__), \
                        patch.object(measurement_hardware, name, side_effect=error) as failing:
                    raised = self.assert_refused('hardware_prerequisites_required', self.jobs.request,
                                                 SESSION, 'seat', 'left', 'hardware')
                    self.assertEqual(failing.call_count, 2 if name == 'admission' else 1)
                    self.assertEqual(raised.requirements, [])
                    self.assert_no_job()

    def test_failed_admission_expires_an_approved_job(self):
        for error in FAILURES:
            with self.subTest(type(error).__name__), \
                    patch.object(measurement_hardware, 'admission', side_effect=error) as admission:
                path = self.write_approved_job()
                job = self.jobs.get(JOB)
                admission.assert_called_once()
                self.assertEqual(job['state'], 'expired')
                self.assertFalse(job['approval']['approved'])
                stored = json.loads(path.read_text())
                self.assertEqual(stored['state'], 'expired')
                self.assertIsNone(stored['_grant'])

    def test_plan_without_the_hardware_target_is_still_refused(self):
        del self.app.session['plan']['target']
        with patch.object(measurement_hardware, 'prepare') as prepare, self.assertRaises(JobFailure) as raised:
            self.jobs.request(SESSION, 'seat', 'left', 'hardware')
        self.assertEqual(raised.exception.code, 'plan_required')
        prepare.assert_not_called()
        self.assert_no_job()


class UnreadableRecordTests(StoreCase):
    def test_unreadable_record_is_reported_kept_and_does_not_block_the_store(self):
        for name, data in UNREADABLE.items():
            with self.subTest(name):
                readable = self.write(JOB, encoded(record(JOB)))
                damaged = self.write(DAMAGED, data)
                jobs = Jobs(self.app, StandInVerifier())
                stored = json.loads(readable.read_text())
                self.assertEqual(stored['state'], 'invalidated')
                self.assertIsNone(stored['_grant'])
                for call, arguments in ((jobs.get, ()), (jobs.approve, ('d'*64, self.identity())),
                                        (jobs.execute, ()), (jobs.cancel, ())):
                    error = self.assert_refused('storage_invalid', call, DAMAGED, *arguments)
                    self.assertEqual(error.message, 'Job record unreadable')
                    self.assertEqual(len(error.requirements), 1)
                self.assertIn(DAMAGED, jobs.revoked)  # cancel withdraws authority before it reads.
                self.assertEqual([job['id'] for job in jobs.list()], [JOB])
                self.assertEqual(damaged.read_bytes(), data)
                self.assertEqual([p.name for p in damaged.parent.iterdir()], ['job.json'])

    def test_unreadable_record_keeps_its_slot(self):
        for index in range(MAX_JOBS-1):
            self.write(f'{index:032x}', encoded(record(f'{index:032x}', 'completed')))
        for name, data in UNREADABLE.items():
            self.write(DAMAGED, data)
            before = self.snapshot()
            for adapter in ('file-null', 'hardware'):
                with self.subTest(name, adapter=adapter):
                    self.assert_refused('storage_limit', self.jobs.request, SESSION, 'seat', 'left', adapter)
                    self.assertEqual(self.snapshot(), before)

    def test_approved_record_of_this_epoch_with_a_list_as_grant_is_unreadable(self):
        for grant in (['stand-in'], []):
            with self.subTest(grant=grant):
                data = encoded(record(DAMAGED, 'approved', epoch=self.jobs.epoch, _grant=grant))
                path = self.write(DAMAGED, data)
                for call, arguments in ((self.jobs.get, ()), (self.jobs.approve, ('d'*64, self.identity())),
                                        (self.jobs.execute, ()), (self.jobs.cancel, ())):
                    self.assert_refused('storage_invalid', call, DAMAGED, *arguments)
                self.assertEqual(self.jobs.list(), [])
                self.assertEqual(path.read_bytes(), data)

    def test_record_damaged_while_running_still_stops_the_child(self):
        damaged = self.write(DAMAGED, b'{')
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(child.wait); self.addCleanup(child.kill)
        self.jobs.children[DAMAGED] = child
        lease = (self.jobs.root/'execution.lock').open('a'); self.addCleanup(lease.close)
        self.jobs._monitor(DAMAGED, child, lease, time.monotonic()+30)  # Raises nothing.
        self.assertEqual(child.returncode, -signal.SIGKILL)
        self.assertTrue(lease.closed)
        self.assertEqual(self.jobs.children, {})
        self.assertEqual(damaged.read_bytes(), b'{')


class StoreBehaviourTests(StoreCase):
    def test_restart_invalidates_a_waiting_job_and_clears_its_grant(self):
        path = self.write(JOB, encoded(record(JOB, epoch=self.jobs.epoch)))
        restarted = Jobs(self.app, StandInVerifier())
        self.assertNotEqual(restarted.epoch, self.jobs.epoch)
        stored = json.loads(path.read_text())
        self.assertEqual(stored['state'], 'invalidated')
        self.assertIsNone(stored['_grant'])
        self.assertFalse(stored['approval']['approved'])
        self.assertEqual([entry['state'] for entry in stored['history']], ['awaiting_human', 'invalidated'])
        self.assert_refused('job_state', restarted.approve, JOB, 'd'*64, self.identity())

    def test_full_store_refuses_a_request_and_deletes_nothing(self):
        for index in range(MAX_JOBS):
            self.write(f'{index:032x}', encoded(record(f'{index:032x}', 'completed')))
        before = self.snapshot()
        for adapter in ('file-null', 'hardware'):
            with self.subTest(adapter):
                self.assert_refused('storage_limit', self.jobs.request, SESSION, 'seat', 'left', adapter)
                self.assertEqual(self.snapshot(), before)

    def test_symlink_in_place_of_a_job_directory_is_refused(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as elsewhere:
            target = Path(elsewhere)/'job.json'
            data = encoded(record(JOB)); target.write_bytes(data)
            (self.jobs.root/JOB).symlink_to(elsewhere, target_is_directory=True)
            for call, arguments in ((self.jobs.get, (JOB,)), (self.jobs.approve, (JOB, 'd'*64, self.identity())),
                                    (self.jobs.execute, (JOB,)), (self.jobs.cancel, (JOB,)), (self.jobs.list, ())):
                with self.subTest(call.__name__), self.assertRaisesRegex(ValueError, 'isolated job directory required'):
                    call(*arguments)
            self.assertEqual(target.read_bytes(), data)
            self.assertEqual([p.name for p in Path(elsewhere).iterdir()], ['job.json'])

    def test_oversized_record_is_a_limit_not_an_unreadable_record(self):
        data = encoded(record(JOB)); exact = data+b' '*(MAX_JOB_BYTES-len(data))
        self.write(JOB, exact)
        self.assertEqual(self.jobs.get(JOB)['id'], JOB)
        for name, oversized in (('valid JSON', exact+b' '), ('not JSON', b'['*(MAX_JOB_BYTES+1))):
            with self.subTest(name):
                path = self.write(JOB, oversized)
                self.assert_refused('storage_limit', self.jobs.get, JOB)
                self.assert_refused('storage_limit', self.jobs.list)
                self.assertEqual(path.read_bytes(), oversized)

    def test_approval_needs_the_human_channel(self):
        path = self.write(JOB, encoded(record(JOB))); before = path.read_bytes()
        self.app.human_approval_available = False
        self.assert_refused('human_channel_unavailable', self.jobs.approve, JOB, 'd'*64, self.identity())
        self.assertEqual(path.read_bytes(), before)

    def test_execute_needs_an_approved_job(self):
        for state in ('awaiting_human', 'running', 'completed'):
            with self.subTest(state):
                path = self.write(JOB, encoded(record(JOB, state))); before = path.read_bytes()
                self.assert_refused('human_approval_required', self.jobs.execute, JOB)
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(self.jobs.children, {})

    def test_missing_camilladsp_binary_refuses_a_file_job_and_leaves_nothing(self):
        with patch.object(measurement_route, 'BINARY', self.app.root/'no-camilladsp'):
            self.assert_refused('camilla_file_unavailable', self.jobs.request, SESSION, 'seat', 'left')
        self.assert_no_job()


if __name__ == '__main__':
    unittest.main()
