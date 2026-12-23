"""Hardware admission failures are refusals, never crashes. Stand-ins only: no device, no sound.

Standard library only. Drives the real Jobs store with a small stand-in app and verifier.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio import measurement_hardware
from garage_audio.measurement_jobs import JobFailure, Jobs, digest

SESSION = 'a'*32
JOB = 'b'*32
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


class AdmissionTests(unittest.TestCase):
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
        directory = self.jobs.root/JOB; directory.mkdir(mode=0o700, exist_ok=True)
        path = directory/'job.json'; path.write_text(json.dumps(job)); path.chmod(0o600)
        return path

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


if __name__ == '__main__':
    unittest.main()
