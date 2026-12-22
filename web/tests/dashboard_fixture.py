"""Real HTTP/Application server on loopback with a SYNTHETIC audio worker, for browser.test.js.

No device, sound or production state. Usage: dashboard_fixture.py PRIVATE_DIRECTORY TOKEN
Each audio request rereads worker.json, so the test can switch layouts while the page is open.
"""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from garage_audio import audio_public  # noqa: E402
from garage_audio.application import Application  # noqa: E402
from garage_audio.webserver import Server, serve_until_signal  # noqa: E402

LAN = '192.168.1.10'


def main():
    root, token = Path(sys.argv[1]), sys.argv[2]
    os.environ['GARAGE_DEPLOYMENT_MODE'] = 'docker'

    def worker(operation, arguments=None):
        with (root / 'calls.log').open('a') as log:
            log.write(operation + '\n')
        state = json.loads((root / 'worker.json').read_text())
        if operation in ('audio.status', 'audio.stop', 'audio.pause'):
            return state['status']
        if operation == 'audio.config.get':
            return state['config']
        raise audio_public.AudioFailure('audio_operation_rejected', 'Synthetic worker refuses this')

    audio_public.request = worker
    server = Server(('127.0.0.1', 0), Application(root / 'app'), token, Path(__file__).resolve().parents[1],
                    ['placeholder:1'])
    port = server.server_address[1]
    # Loopback-only listener: the browser maps the LAN address here (--host-resolver-rules).
    server.authorities = {f'127.0.0.1:{port}', f'{LAN}:{port}'}
    server.trusted_lan_authority = f'{LAN}:{port}'
    print(port, flush=True)
    serve_until_signal(server)


if __name__ == '__main__':
    main()
