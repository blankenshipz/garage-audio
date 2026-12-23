"""Private conversation storage: ownership, modes, links and size bounds. No provider, no network."""
import os
import socket
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio.agent_harness import MAX_ITEMS, MAX_SESSIONS, AgentFailure, Store
from garage_audio.agent_runtime import Run


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='garage-agent-')
        self.store = Store(self.temp.name)
        self.store.environ = {}
        self.network = patch.object(socket.socket, 'connect', side_effect=AssertionError('Outbound network forbidden'))
        self.network.start()
        self.record = self.store.execute('agent.session.create', {}, None)

    def tearDown(self):
        self.network.stop()
        self.store.close()
        self.temp.cleanup()

    def test_stale_cancel_is_refused(self):
        cancelled = self.store.execute('agent.cancel', {'id': self.record['id'], 'expected_version': 1}, None)
        self.assertEqual((cancelled['state'], cancelled['version']), ('cancelled', 2))
        with self.assertRaises(AgentFailure) as error:
            self.store.execute('agent.cancel', {'id': self.record['id'], 'expected_version': 1}, None)
        self.assertEqual(error.exception.code, 'version_conflict')

    def refused_delete(self, code, version=1):
        with self.assertRaises(AgentFailure) as error:
            self.store.execute('agent.session.delete', {'id': self.record['id'], 'expected_version': version}, None)
        self.assertEqual(error.exception.code, code)

    def test_delete_removes_exactly_one_conversation(self):
        other = self.store.execute('agent.session.create', {}, None)
        args = {'id': self.record['id'], 'expected_version': 1}
        self.assertEqual(self.store.execute('agent.session.delete', args, None), {'deleted': True, 'id': self.record['id']})
        self.assertEqual(os.listdir(Path(self.temp.name) / 'agent-sessions'), [other['id'] + '.json'])
        self.assertEqual([r['id'] for r in self.store.execute('agent.session.list', {}, None)], [other['id']])
        self.refused_delete('not_found')

    def test_delete_is_refused_during_a_run_and_for_a_stale_version(self):
        self.refused_delete('version_conflict', 2)
        run = Run(self.record['id'])
        self.store.runs[self.record['id']] = run
        self.refused_delete('agent_busy')
        self.assertEqual(self.store.read(self.record['id']), self.record)
        self.store._release(run)
        self.store.execute('agent.session.delete', {'id': self.record['id'], 'expected_version': 1}, None)

    def test_a_run_never_starts_under_the_application_lock(self):
        with self.assertRaises(ValueError):
            self.store.execute('agent.run', {'id': self.record['id'], 'expected_version': 1, 'message': 'x'}, None)

    def test_unsafe_directory_modes_rejected_without_mutation(self):
        directory = Path(self.temp.name) / 'agent-sessions'
        target = directory / (self.record['id'] + '.json')
        original = target.read_bytes()
        for mode in (0o755, 0o770, 0o701):
            directory.chmod(mode)
            with self.assertRaises(AgentFailure) as error:
                Store(self.temp.name)
            self.assertEqual(error.exception.code, 'storage_invalid')
            with self.assertRaises(AgentFailure):
                self.store.read(self.record['id'])
            with self.assertRaises(AgentFailure):
                self.store.save(self.record)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(directory.stat().st_mode & 0o777, mode)
        directory.chmod(0o700)
        self.assertEqual(self.store.read(self.record['id']), self.record)

    def test_unsafe_record_modes_and_hardlinks_rejected_without_mutation(self):
        target = Path(self.temp.name) / 'agent-sessions' / (self.record['id'] + '.json')
        original = target.read_bytes()
        for mode in (0o644, 0o660, 0o601):
            target.chmod(mode)
            with self.assertRaises(AgentFailure) as error:
                self.store.read(self.record['id'])
            self.assertEqual(error.exception.code, 'storage_invalid')
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(target.stat().st_mode & 0o777, mode)
        target.chmod(0o600)
        linked = Path(self.temp.name) / 'linked.json'
        os.link(target, linked)
        self.assertEqual(target.stat().st_nlink, 2)
        with self.assertRaises(AgentFailure) as error:
            self.store.read(self.record['id'])
        self.assertEqual(error.exception.code, 'storage_invalid')
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(linked.read_bytes(), original)
        self.assertEqual(target.stat().st_ino, linked.stat().st_ino)
        linked.unlink()
        self.assertEqual(self.store.read(self.record['id']), self.record)

    def test_foreign_owner_stat_fixtures_rejected_without_mutation(self):
        target = Path(self.temp.name) / 'agent-sessions' / (self.record['id'] + '.json')
        original = target.read_bytes()
        native_fstat = os.fstat

        def foreign_owner(fd, want_directory):
            info = native_fstat(fd)
            if stat.S_ISDIR(info.st_mode) == want_directory:
                values = list(info)
                values[4] = os.getuid() + 1  # st_uid only; all other native fields retained
                return os.stat_result(values)
            return info

        with patch('garage_audio.agent_harness.os.fstat',
                   side_effect=lambda fd: foreign_owner(fd, True)):
            with self.assertRaises(AgentFailure) as error:
                Store(self.temp.name)
            self.assertEqual(error.exception.code, 'storage_invalid')
        with patch('garage_audio.agent_harness.os.fstat',
                   side_effect=lambda fd: foreign_owner(fd, False)):
            with self.assertRaises(AgentFailure) as error:
                self.store.read(self.record['id'])
            self.assertEqual(error.exception.code, 'storage_invalid')
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(self.store.read(self.record['id']), self.record)

    def test_storage_schema_and_session_bounds(self):
        for operation, args in [('agent.session.get', {'id': '../secret'}),
                                ('agent.status', {'api_key': 'not allowed'}),
                                ('agent.cancel', {'id': self.record['id'], 'expected_version': 0})]:
            with self.assertRaises(ValueError):
                self.store.execute(operation, args, None)
        with self.assertRaises(AgentFailure):
            self.store.save({**self.record, 'items': [{'role': 'user', 'content': 'x'}] * (MAX_ITEMS + 1)})
        for _ in range(MAX_SESSIONS - 1):
            self.store.execute('agent.session.create', {}, None)
        with self.assertRaises(AgentFailure):
            self.store.execute('agent.session.create', {}, None)
        target = Path(self.temp.name) / 'agent-sessions' / (self.record['id'] + '.json')
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        target.unlink()
        target.symlink_to(Path(self.temp.name) / 'outside.json')
        with self.assertRaises(AgentFailure):
            self.store.read(self.record['id'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
