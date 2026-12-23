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
from garage_audio import measurement_hardware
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
        self.write(DAMAGED, b'{')
        before = self.snapshot()
        for adapter in ('file-null', 'hardware'):
            with self.subTest(adapter):
                self.assert_refused('storage_limit', self.jobs.request, SESSION, 'seat', 'left', adapter)
                self.assertEqual(self.snapshot(), before)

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


if __name__ == '__main__':
    unittest.main()
