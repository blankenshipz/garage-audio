"""Measurement audio I/O backends (stdlib only).

``ProcessCapture`` runs the operator-configured player and recorder argv (no shell) as
child processes of this server, e.g. ``pw-play``/``pw-record`` or ``aplay``/``arecord``.
The player must target the stack's sink that feeds CamillaDSP (config validation refuses
raw ALSA/DAC devices), so the supervisor keeps DAC ownership and the DSP limits,
crossovers and volume ceiling apply to every measurement signal.

Abort and timeouts only ever signal the ``Popen`` objects this backend started (never a
process group, a name match or a pid read from elsewhere).

``WorkerCapture`` is the worker-mode backend: the device worker plays the stimulus (it owns
the DAC) and this server only runs the recorder argv.

``PhoneCaptureBackend`` is a design stub for a phone-browser capture page (see
docs/ops-mcp-measurement.md); it refuses with ``not_implemented``.
"""
import os
import signal
import subprocess
import sys
import threading
import time

from .clients import redact, run_argv
from .errors import OpsError, SafetyError

POLL_S = 0.02
STOP_GRACE_S = 2.0
KILL_GRACE_S = 1.0
STDERR_TAIL = 2048
_ENV_KEYS = ('HOME', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS', 'PIPEWIRE_REMOTE', 'PULSE_SERVER')


def child_env():
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'LC_ALL': 'C'}
    for key in _ENV_KEYS:
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def fill(argv, values):
    """Substitute {file}/{rate}/{channels}/{seconds} placeholders in each argument (no shell)."""
    out = []
    for item in argv:
        for key, value in values.items():
            item = item.replace('{' + key + '}', str(value))
        out.append(item)
    return out


class Stopped(Exception):
    """Raised inside a run when abort or the watchdog deadline stopped the children."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class CaptureBackend:
    """Interface: play a WAV through the stack sink while recording the measurement microphone."""

    name = 'base'
    provides_timing = True

    def play_and_record(self, *, play_file, record_file, rate, out_channels, capture_channels, play_seconds,
                        preroll, tail, should_stop, deadline):
        raise NotImplementedError

    def record(self, *, record_file, rate, capture_channels, seconds, should_stop, deadline):
        raise NotImplementedError

    def stop(self):
        """Stop only the children this backend started. Returns the number signalled."""
        return 0


class PhoneCaptureBackend(CaptureBackend):
    """Design stub: a server-hosted page records with MediaRecorder and uploads the file.

    Lower accuracy (uncalibrated, AGC/noise suppression in the browser pipeline), no
    sample-accurate timing (no loopback or shared clock), magnitude only.
    """

    name = 'phone'
    provides_timing = False

    def _refuse(self):
        raise OpsError('not_implemented', 'phone-microphone capture is a documented design stub and is not '
                       'implemented; use a USB or interface measurement microphone (measurement.capture="process")')

    def play_and_record(self, **_kwargs):
        self._refuse()

    def record(self, **_kwargs):
        self._refuse()


class ProcessCapture(CaptureBackend):
    name = 'process'

    def __init__(self, play_argv, record_argv, workdir_stderr=None):
        self.play_argv = play_argv
        self.record_argv = record_argv
        self._lock = threading.Lock()
        self._children = []
        self._stderr_dir = workdir_stderr

    # -- process handling ------------------------------------------------------------------
    def _spawn(self, argv, label, values, stderr_path):
        command = fill(argv, values)
        fd = os.open(stderr_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=fd,
                                    env=child_env(), start_new_session=True, close_fds=True)
        except FileNotFoundError:
            raise OpsError('command_missing', f'{label} command {os.path.basename(command[0])} is not installed '
                           'or not on PATH') from None
        except OSError:
            raise OpsError('command_failed', f'{label} command could not be started') from None
        finally:
            os.close(fd)
        with self._lock:
            self._children.append(proc)
        return proc

    @staticmethod
    def _tail(path):
        try:
            with open(path, 'rb') as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                handle.seek(max(0, size - STDERR_TAIL))
                text = handle.read().decode('utf-8', 'replace')
        except OSError:
            return ''
        return ' | '.join(redact(text)[-5:])[-600:]

    @staticmethod
    def _signal(proc, sig):
        if proc.poll() is None:
            try:
                proc.send_signal(sig)  # Popen guards against pid reuse until it is reaped
            except ProcessLookupError:
                pass

    def _terminate(self, proc, graceful):
        """Stop one child we started: SIGINT (recorder finalises its file) -> SIGTERM -> SIGKILL."""
        sequence = ([signal.SIGINT, signal.SIGTERM] if graceful else [signal.SIGTERM]) + [signal.SIGKILL]
        for sig in sequence:
            if proc.poll() is not None:
                break
            self._signal(proc, sig)
            try:
                proc.wait(timeout=STOP_GRACE_S if sig == signal.SIGINT else KILL_GRACE_S)
            except subprocess.TimeoutExpired:
                continue
        if proc.poll() is None:
            proc.wait(timeout=KILL_GRACE_S)

    def stop(self):
        with self._lock:
            children = [p for p in self._children if p.poll() is None]
        for proc in children:
            self._signal(proc, signal.SIGTERM)
        return len(children)

    def _reap_all(self):
        with self._lock:
            children, self._children = self._children, []
        for proc in children:
            if proc.poll() is None:
                self._terminate(proc, graceful=False)

    @staticmethod
    def _wait(seconds, should_stop, deadline, watch=None, until_exit=None):
        """Sleep up to ``seconds`` while polling abort/deadline. Returns early when ``until_exit`` exits."""
        end = time.monotonic() + seconds
        while True:
            if should_stop():
                raise Stopped('aborted')
            now = time.monotonic()
            if now >= deadline:
                raise Stopped('timeout')
            if until_exit is not None and until_exit.poll() is not None:
                return 'exited'
            if watch is not None and watch.poll() is not None:
                return 'watch_exited'
            if now >= end:
                return 'elapsed'
            time.sleep(min(POLL_S, max(0.0, end - now)))

    def _recorder_failed(self, recorder, rec_err, when, should_stop):
        """Raise for a recorder that exited by itself (an abort signals the children too: that is no failure)."""
        if should_stop():
            raise Stopped('aborted')
        raise OpsError('capture_failed', f'the recorder exited {when}: '
                       + (self._tail(rec_err) or f'exit status {recorder.returncode}'))

    def _finish_recording(self, recorder, rec_err, tail, should_stop, deadline):
        """Record the tail, then stop the recorder. It may end by itself here ({seconds}), but only cleanly;
        its status after our own SIGINT says nothing about the recording."""
        if self._wait(tail, should_stop, deadline, watch=recorder) == 'watch_exited' and recorder.returncode != 0:
            self._recorder_failed(recorder, rec_err, 'before the end of the recording', should_stop)
        self._terminate(recorder, graceful=True)

    # -- runs ----------------------------------------------------------------------------
    def play_and_record(self, *, play_file, record_file, rate, out_channels, capture_channels, play_seconds,
                        preroll, tail, should_stop, deadline):
        base = os.path.dirname(play_file)
        rec_err, play_err = os.path.join(base, 'recorder.err'), os.path.join(base, 'player.err')
        total = preroll + play_seconds + tail
        try:
            recorder = self._spawn(self.record_argv, 'recorder', {'file': record_file, 'rate': rate,
                                   'channels': capture_channels, 'seconds': int(total + 1.999)}, rec_err)
            if self._wait(preroll, should_stop, deadline, watch=recorder) == 'watch_exited':
                raise OpsError('capture_failed', 'the recorder exited before playback started: '
                               + (self._tail(rec_err) or f'exit status {recorder.returncode}'))
            player = self._spawn(self.play_argv, 'player', {'file': play_file, 'rate': rate,
                                 'channels': out_channels, 'seconds': int(play_seconds + 1.999)}, play_err)
            if self._wait(play_seconds + 30.0, should_stop, deadline, watch=recorder,
                          until_exit=player) == 'watch_exited':
                self._recorder_failed(recorder, rec_err, 'during playback', should_stop)  # finally stops the player
            if player.returncode != 0:
                raise OpsError('playback_failed', 'the player failed (is the stack sink available?): '
                               + (self._tail(play_err) or f'exit status {player.returncode}'))
            self._finish_recording(recorder, rec_err, tail, should_stop, deadline)
            return {'status': 'ok', 'recorder_exit': recorder.returncode}
        except Stopped as stopped:
            self._reap_all()
            return {'status': stopped.reason}
        finally:
            self._reap_all()

    def record(self, *, record_file, rate, capture_channels, seconds, should_stop, deadline):
        base = os.path.dirname(record_file)
        rec_err = os.path.join(base, 'recorder.err')
        try:
            recorder = self._spawn(self.record_argv, 'recorder', {'file': record_file, 'rate': rate,
                                   'channels': capture_channels, 'seconds': int(seconds + 1.999)}, rec_err)
            if self._wait(seconds, should_stop, deadline, watch=recorder) == 'watch_exited' \
                    and recorder.returncode not in (0, None):
                raise OpsError('capture_failed', 'the recorder failed: '
                               + (self._tail(rec_err) or f'exit status {recorder.returncode}'))
            self._terminate(recorder, graceful=True)
            return {'status': 'ok', 'recorder_exit': recorder.returncode}
        except Stopped as stopped:
            self._reap_all()
            return {'status': stopped.reason}
        finally:
            self._reap_all()


WORKER_POLL_S = 0.1
WORKER_STATUS_GRACE_S = 5.0      # beyond the run length the worker reported
WORKER_INTERVAL_RETRIES = 8      # the worker enforces a pause between runs; wait for it, bounded
WORKER_INTERVAL_WAIT_S = 0.5


def worker_refusal(error):
    """A worker refusal to start a measurement as the error the agent should act on."""
    from . import approval  # late import: approval imports nothing from here, keep this module light
    reason = error.details.get('reason') if error.code == 'worker_rejected' else None
    if reason == 'approval_required':
        return approval.required('measure', 'an audible measurement')
    if reason in ('measurement_disabled', 'tuning_policy_invalid'):
        return OpsError('measurement_disabled', 'the owner tuning policy on the audio host '
                        f'({approval.POLICY_FILE}) switches measurement off or is invalid. The owner sets '
                        '"measurement": true or fixes the file (scripts/check-host-config --tuning)', reason=reason)
    if reason in ('playback_active', 'playback_paused', 'playback_starting'):
        return OpsError('stack_busy', 'music is playing or paused on the worker: press Stop on the dashboard (or '
                        'ma_stop_playback) first. A measurement never interrupts playback.', reason=reason)
    if reason in ('measurement_running', 'measurement_interval'):
        return OpsError('busy', 'the device worker is already running a measurement; wait or call measure_abort',
                        reason=reason)
    if reason == 'level_above_cap':
        return SafetyError('the requested level is above the level the worker allows (the lowest of its hard cap, '
                           'the owner policy cap and, with require_approval, the approval record)', reason=reason)
    if reason == 'no_sub_routed':
        return OpsError('invalid_argument', 'the accepted worker configuration routes no sub; measure left/right',
                        reason=reason)
    if reason == 'network_unavailable':
        return OpsError('stack_not_ready', 'the device worker has no valid network generation', reason=reason)
    return error


class WorkerCapture(ProcessCapture):
    """Worker mode: the device worker plays the stimulus program; this server only records the microphone.

    Sequence: start the recorder, wait the pre-roll, start the run (``start_operation``), poll
    ``audio.measure.status`` until the run ends, wait the tail, stop the recorder. Any outcome
    other than ``complete`` (aborted, failed, clipped, a Play that pre-empted the run) discards
    the recording. ``stop()`` asks the worker to abort and stops the recorder. A start whose reply was
    lost or unusable may still be playing, so it is aborted once; a refused start never is (the
    running measurement then belongs to someone else).
    """

    name = 'worker'

    def __init__(self, call, record_argv, program, bypass_correction, not_before=None, sleep=time.sleep,
                 start_operation='audio.measure.start_direct'):
        super().__init__(None, record_argv)
        self.start_operation = start_operation   # audio.measure.start needs an approval record
        self.call = call
        self.program = program
        self.bypass_correction = bool(bypass_correction)
        self.not_before = not_before   # monotonic time before which the worker would refuse a new run
        self.sleep = sleep
        self.run_id = None
        self.start_unknown = False     # a start was sent, but not whether it started a run
        self.finished_at = None

    def _abort_worker(self):
        with self._lock:
            unknown, self.start_unknown = self.start_unknown, False
        if self.run_id is None and not unknown:
            return False
        try:
            self.call('audio.measure.abort', {})
        except OpsError:
            return False
        return True

    def stop(self):
        signalled = super().stop()
        return signalled + (1 if self._abort_worker() else 0)

    def _start(self, should_stop, deadline):
        for _ in range(WORKER_INTERVAL_RETRIES):
            refused = False
            try:
                return self._started(self.call(self.start_operation, {'program': self.program,
                                                                      'bypass_correction': self.bypass_correction}))
            except OpsError as error:
                refused = error.code == 'worker_rejected'
                if not refused or error.details.get('reason') != 'measurement_interval':
                    raise worker_refusal(error) from None
            finally:
                self.start_unknown = not refused and self.run_id is None
            self._wait(WORKER_INTERVAL_WAIT_S, should_stop, deadline)
        raise OpsError('busy', 'the device worker kept refusing a new measurement run (interval); retry shortly')

    def _started(self, reply):
        """The checked start reply. Keeps a valid run_id even if the rest is unusable, so the run is aborted."""
        reply = reply if isinstance(reply, dict) else {}
        run_id, seconds = reply.get('run_id'), reply.get('seconds')
        if isinstance(run_id, str) and run_id:
            self.run_id = run_id
        if self.run_id is None or isinstance(seconds, bool) or not isinstance(seconds, (int, float)) \
                or not 0 < seconds <= sys.float_info.max \
                or not {'config_revision', 'correction', 'program_sha256'} <= set(reply):
            raise OpsError('measurement_failed', 'the device worker sent an unusable reply to the measurement start; '
                           'the worker was asked to abort and the recording was discarded')
        return reply

    def play_and_record(self, *, play_file, record_file, rate, out_channels, capture_channels, play_seconds,
                        preroll, tail, should_stop, deadline):
        base = os.path.dirname(record_file)
        rec_err = os.path.join(base, 'recorder.err')
        self.run_id, self.start_unknown, done = None, False, False
        try:
            if self.not_before is not None:
                self._wait(max(0.0, self.not_before - time.monotonic()), should_stop, deadline)
            budget = max(1.0, deadline - time.monotonic())
            recorder = self._spawn(self.record_argv, 'recorder', {'file': record_file, 'rate': rate,
                                   'channels': capture_channels, 'seconds': int(budget + 1.999)}, rec_err)
            if self._wait(preroll, should_stop, deadline, watch=recorder) == 'watch_exited':
                raise OpsError('capture_failed', 'the recorder exited before the measurement started: '
                               + (self._tail(rec_err) or f'exit status {recorder.returncode}'))
            started = self._start(should_stop, deadline)
            limit = time.monotonic() + float(started['seconds']) + WORKER_STATUS_GRACE_S
            while True:
                if self._wait(WORKER_POLL_S, should_stop, deadline, watch=recorder) == 'watch_exited':
                    raise OpsError('capture_failed', 'the recorder exited during the measurement: '
                                   + (self._tail(rec_err) or f'exit status {recorder.returncode}'))
                status = self.call('audio.measure.status', {})
                if status.get('run_id') != self.run_id:
                    raise OpsError('measurement_failed', 'the device worker no longer reports this run (another '
                                   'run replaced it); the recording was discarded')
                if status.get('state') != 'running':
                    break
                if time.monotonic() >= limit:
                    raise Stopped('timeout')
            done, self.finished_at = True, time.monotonic()
            if status.get('state') != 'complete' or status.get('clipped'):
                code = 'measurement_aborted' if status.get('state') == 'aborted' else 'measurement_failed'
                raise OpsError(code, f"the device worker ended the run as {status.get('state')!r}"
                               + (' with clipped output samples' if status.get('clipped') else '')
                               + '; the recording was discarded', reason=status.get('reason'),
                               clipped=bool(status.get('clipped')))
            self._finish_recording(recorder, rec_err, tail, should_stop, deadline)
            return {'status': 'ok', 'recorder_exit': recorder.returncode,
                    'worker': {'run_id': started['run_id'], 'config_revision': started['config_revision'],
                               'correction': started['correction'], 'program_sha256': started['program_sha256']}}
        except Stopped as stopped:
            self._discard(done, record_file)
            return {'status': stopped.reason}
        except BaseException:
            self._discard(done, record_file)
            raise
        finally:
            self._reap_all()

    def _discard(self, done, record_file):
        if not done and self._abort_worker():
            self.finished_at = time.monotonic()
        self._reap_all()
        try:
            os.unlink(record_file)
        except OSError:
            pass


def list_capture_devices(argvs, runner=run_argv):
    """Run the configured read-only device listing commands (bounded, redacted output)."""
    out = []
    for argv in argvs:
        try:
            code, stdout, stderr = runner(argv, 5)
        except OpsError as error:
            out.append({'command': argv, 'error': error.payload()})
            continue
        lines = [line for line in redact(stdout or stderr) if line.strip()][:80]
        out.append({'command': argv, 'exit_status': code, 'lines': lines})
    return out
