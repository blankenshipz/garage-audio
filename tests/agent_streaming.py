"""Agent state in the shared application: setup readback, reload and disclosure. No provider, no network."""
import json
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from garage_audio.application import Application


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='garage-agent-')
        self.app = Application(self.temp.name, broker=lambda _: {'mute': True})
        connect = socket.socket.connect

        def local_only(sock, address):  # the audio worker is a Unix socket; everything else is network
            if sock.family != socket.AF_UNIX:
                raise AssertionError('No network')
            return connect(sock, address)
        self.network = patch.object(socket.socket, 'connect', local_only)
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.app.agent_harness.close()
        self.temp.cleanup()

    def test_sessions_list_reload_and_setup(self):
        with patch.dict(os.environ, {'MA_TOKEN_FILE': '/not-a-secret-reference'}, clear=True):
            session = self.app.execute('agent.session.create', {})['result']
            run = self.app.execute('agent.run', {'id': session['id'], 'expected_version': 1, 'message': 'hello'})
            self.assertEqual(run['error']['code'], 'agent_not_configured')
            self.assertEqual(self.app.execute('agent.session.list', {})['result'][0]['id'], session['id'])
            self.assertTrue(self.app.execute('agent.cancel', {'id': session['id'], 'expected_version': 1})['ok'])
            self.assertFalse(self.app.execute('agent.config.set', {'enabled': True})['ok'])
            setup = self.app.execute('setup.status', {})['result']
        self.assertEqual(setup['credentials']['music_assistant']['code'], 'credential_invalid')
        self.assertEqual(setup['credentials']['agent'],
                         {'reference': 'application-agent', 'available': False, 'code': 'agent_not_configured'})
        self.assertNotIn('/not-a-secret-reference', json.dumps(setup))
        self.assertFalse(setup['inference_enabled'])
        self.assertTrue(self.app.execute('setup.config.set', {'display_name': 'Workshop'})['ok'])
        self.assertEqual(self.app.execute('setup.config.get', {})['result']['display_name'], 'Workshop')


if __name__ == '__main__':
    unittest.main(verbosity=2)
