"""Private container audio lifecycle. FILE only until target identity qualification.

Public socket accepts silence/status, the declarative configuration operations
(audio_config) and the worker-run measurement signal (audio_measure); both are gated here,
by root-owned inputs. Event socket is a trusted observer boundary, not proof of who pressed
Play. Neither socket accepts paths, commands, samples or gain policy.
"""
import argparse
import json
import math
import os
from pathlib import Path
import queue
import signal
import socket
import struct
import subprocess
import threading
import time
import uuid
import sys
import stat

RATE = 48000
FILE_CHANNELS = 12  # virtual FILE output; hardware uses the device policy's channel count
WATCHDOG = 3.0
MAX_PLAY = 4 * 3600
CAPTURE_STARTUP_WINDOW = .5  # a capture child that exits within this window failed to connect
MAX_PAUSE = 600
TICKET_SECONDS = 1.5
SIGNAL_INTERVAL = .2  # at most one level read per interval
SIGNAL_TIMEOUT = .2  # longest socket wait of a level read; well inside the 1 s device-check window
SIGNAL_FRESH = 2.0  # an older level snapshot is reported as none
DBFS_FLOOR = -200.0  # CamillaDSP reports digital silence as -1000
GUARDIAN_EXIT_SECONDS = 5  # a faulted guardian ends the process by then, even if its halt hangs
MEASURE_STARTS = ('audio.measure.start', 'audio.measure.start_direct', 'audio.measure.identify_direct')


class GuardViolation(Exception):
    """The running DSP broke a fixed limit. ``code`` is the halt reason."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def fault_reason(error, source=None):
    """Halt reason for an exception in the device monitor; the exception text is never reported.

    ``source`` says what was being checked, 'device' (the lease) or 'dsp' (the CamillaDSP client),
    so that an I/O error of one is not blamed on the other."""
    from .audio_device import DeviceUnavailable
    if isinstance(error, GuardViolation):
        return error.code
    if isinstance(error, DeviceUnavailable):
        return 'device_missing'
    if source != 'dsp':
        if isinstance(error, PermissionError):
            return 'device_permission'
        if isinstance(error, ValueError):
            return 'device_changed'
    if source != 'device' and isinstance(error, OSError):
        return 'dsp_unreachable'
    return 'device_identity_or_dsp_guard_lost'


def routed_levels(values, outputs):
    """dBFS of the routed outputs (1-based) out of one value per device channel, within [-200, 0]."""
    levels = [float(values[output - 1]) for output in outputs[:4]]
    if not all(map(math.isfinite, levels)):
        raise ValueError('finite levels required')
    return [round(min(0.0, max(DBFS_FLOOR, level)), 1) for level in levels]


def line_graph(output, channels=FILE_CHANNELS, outputs=(3, 4)):
    left, right = outputs
    return {'title': f'Garage fixed fullrange OUT{left}/{right} -6dB FILE',
            'devices': {'samplerate': RATE, 'chunksize': 1024,
                        'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                        'playback': {'type': 'File', 'channels': channels,
                                     'filename': str(output), 'format': 'F32_LE'}},
            'filters': {'headroom': {'type': 'Gain', 'parameters': {'gain': -6.0}}},
            'mixers': {'route': {'channels': {'in': 2, 'out': channels}, 'mapping': [
                {'dest': left - 1, 'sources': [{'channel': 0, 'gain': 0}]},
                {'dest': right - 1, 'sources': [{'channel': 1, 'gain': 0}]}]}},
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': ['headroom']},
                         {'type': 'Mixer', 'name': 'route'}]}


def request(path, value):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(4)
        client.connect(str(path))
        client.sendall(json.dumps(value).encode() + b'\n')
        data = b''
        while b'\n' not in data:
            part = client.recv(4096)
            if not part or len(data) > 16384:
                raise RuntimeError('audio IPC reply unavailable')
            data += part
        result = json.loads(data)
        if not result.get('ok'):
            raise RuntimeError(result.get('error', 'audio operation denied'))
        return result['result']


class Spawner:
    """One thread that creates every owned audio child, for as long as the worker lives.

    audio_child sets PR_SET_PDEATHSIG, and Linux sends that signal when the THREAD that created
    the child exits, not only when its process does. A child created by a thread that serves one
    request would be killed as soon as the request was answered. The end of this thread still
    kills the children, and so does the end of the process.

    It holds no reference to the worker and takes none of its locks, so it can never wait for a
    caller."""

    def __init__(self):
        self.jobs = queue.Queue()
        self.lock = threading.Lock()  # orders popen() against close(): no job follows the sentinel
        self.closed = False
        self.thread = threading.Thread(target=self._run, name='audio-spawner', daemon=True)
        self.thread.start()

    def popen(self, *args, **kwargs):
        """subprocess.Popen on the spawner thread: its result, or its exception. Never on the caller's."""
        job = {'args': args, 'kwargs': kwargs, 'done': threading.Event(), 'child': None, 'error': None}
        with self.lock:
            if self.closed or not self.thread.is_alive() or threading.current_thread() is self.thread:
                raise RuntimeError('audio spawner unavailable')
            self.jobs.put(job)
        while not job['done'].wait(.5):
            if not self.thread.is_alive() and not job['done'].is_set():
                raise RuntimeError('audio spawner unavailable')
        if job['error'] is not None:
            raise job['error']
        return job['child']

    def _run(self):
        while self._serve(self.jobs.get()):
            pass

    @staticmethod
    def _serve(job):  # its own frame, so an idle spawner keeps no child or pipe referenced
        if job is None:
            return False
        try:
            job['child'] = subprocess.Popen(*job['args'], **job['kwargs'])
        except BaseException as error:  # the caller's to handle; it must not end this thread
            job['error'] = error
        job['done'].set()
        return True

    def close(self):
        """End the thread after the jobs already accepted. Any child still alive dies with it."""
        with self.lock:
            if not self.closed:
                self.closed = True
                self.jobs.put(None)
        self.thread.join(timeout=2)


class Worker:
    def __init__(self, root, evidence, mode='file', network_lease=None, network_generation=None,
                 qualification_policy=None, qualification_store=None):
        if mode not in ('file', 'hardware', 'scalar', 'standby'):
            raise ValueError('explicit file or hardware mode required')
        self.mode = mode
        self.network_lease = Path(network_lease) if network_lease else None
        self.network_generation = network_generation
        if bool(self.network_lease) != bool(network_generation) or (mode in ('hardware', 'scalar', 'standby') and not self.network_lease):
            raise ValueError('hardware requires explicit generation-bound network admission')
        self.device_lease = None
        self.last_device_check = 0
        self.clipped_start = None
        self.signal = None  # last level snapshot, see read_signal; readback only
        self.last_signal_read = float('-inf')  # not 0: monotonic time starts near 0 at boot
        if (qualification_policy or qualification_store) and mode not in ('scalar', 'standby'):
            raise PermissionError('qualification cannot be bypassed by changing audio mode')
        self.device_policy = None  # root-owned; hardware mode only
        self.device_policy_path = None  # the file device_policy came from; re-checked before every start
        self.load_policy = None  # how it was read; the re-check reads it the same way
        self.outputs = [3, 4]
        from .audio_tuning import TUNING_POLICY
        from .audio_tuning import APPROVALS
        self.tuning_policy = TUNING_POLICY  # root-owned, read-only mount; absent = defaults
        self.approvals = APPROVALS  # root-written approval records, read-only mount
        self.tuning_owner_uid = 0  # required owner of both; another value is for tests only
        if mode == 'hardware':
            from .audio_device import load_policy
            self.device_policy_path, self.load_policy = Path('/device-policy.json'), load_policy
            self.device_policy = load_policy(self.device_policy_path)
            self.outputs = list(self.device_policy['outputs'])
        if mode in ('scalar', 'standby') and any(Path(p).exists() for p in ('/dev/snd', '/host-snd', '/host-asound', '/device-policy.json', '/device-lock')):
            raise PermissionError('scalar mode forbids sound device/policy mounts')
        self.root, self.evidence = Path(root), Path(evidence)
        self.evidence.mkdir(parents=True, exist_ok=True)
        self.generation = uuid.uuid4().hex
        self.epoch = None
        self.sequence = -1
        self.baseline = False
        self.active = False
        self.logged_in = False
        self.volume = None
        self.state = 'off'
        self.reason = 'startup_no_authority'
        self.startup_failed = None  # specific capture/child startup failure for the current start
        self.last_event_received = None  # readback only; never renews playback authority
        self.last_observation = 0
        self.deadline = 0
        self.pause_deadline = 0
        self.children = []
        self.unreaped = []  # killed but not seen to exit; still reported as owned until they do
        self.stuck = []  # those of them that outlived the wait after the kill; no start while one lives
        self._exit = os._exit  # replaced by tests only; see _guardian_fault
        self.loaded_configuration = None
        self.children_lock = threading.Lock()
        self.stop_generation = 0
        self.pending_ticket = None
        self.segment = 0
        self.closed = threading.Event()
        self.scalar = None
        self.scalar_started = None
        self.scalar_terminal = False
        self.qualification = None
        if qualification_policy or qualification_store:
            if mode not in ('scalar', 'standby') or not qualification_policy or not qualification_store:
                raise PermissionError('qualification cannot be bypassed by changing audio mode')
            from .audio_qualification import Qualification
            self.qualification = Qualification(qualification_policy, qualification_store)
            saved = self.qualification.read()
            self.scalar_terminal = saved['terminal']
            self.segment, self.scalar_started = saved['segments'], saved['started']
        if mode == 'standby' and (self.qualification is None or not self.scalar_terminal):
            raise PermissionError('quiet standby requires the consumed qualification ledger')
        if mode == 'scalar':
            if self.qualification is None:
                raise PermissionError('explicit durable root-issued qualification required')
            from .audio_scalar import ScalarBank
            self.scalar = ScalarBank(self.evidence, self.generation)
        # Independent guardian does not acquire the command lock. Durable terminal
        # persistence runs AFTER audio halt and outside the state lock.
        self.command_lock = threading.Lock()
        from .audio_config import Configurations
        self.configurations = Configurations(self)
        from .audio_measure import Measurements
        self.measurements = Measurements(self)  # worker-run stimulus; state 'measuring'
        self.spawner = Spawner()  # before anything can start audio; ended by run()
        self.guardian = threading.Thread(target=self.guard, daemon=True)
        self.guardian.start()
        if mode == 'hardware':
            threading.Thread(target=self.monitor_device, daemon=True).start()

    @property
    def channels(self):
        """Output channel count of the loaded device policy, or of the virtual FILE output."""
        return FILE_CHANNELS if self.device_policy is None else self.device_policy['capabilities']['channels']

    def spawn_popen(self, *args, **kwargs):
        """The only way to create an owned audio child; see Spawner. Raises if its thread is gone."""
        return self.spawner.popen(*args, **kwargs)

    def halt(self, reason, paused=False, generation=None):
        """Stop owned audio. With ``generation``, only if nothing halted since it was read."""
        with self.children_lock:
            if generation is not None and self.stop_generation != generation:
                return
            self.stop_generation += 1
            halted_generation = self.stop_generation
            self.pending_ticket = None
            self.loaded_configuration = None
            self.signal = None  # no levels are reported for stopped audio
            self.state = 'paused' if paused else 'off'
            # A specific startup failure must survive the caller's generic start-failure halts.
            if reason in ('child_start_failed', 'output_start_failed', 'measurement_start_failed',
                          'scalar_start_failed_or_terminal') and self.startup_failed:
                keep = reason == 'child_start_failed'  # start_owned's own halt; its caller's follows
                reason, self.startup_failed = self.startup_failed, self.startup_failed if keep else None
            else:
                self.startup_failed = None
            self.stuck = [child for child in self.stuck if child.poll() is None]
            self.reason = 'child_unreaped' if self.stuck else reason
            children, self.children = self.children, []
            self.unreaped = [child for child in self.unreaped if child.poll() is None] + children
            lease, self.device_lease = self.device_lease, None
            if not paused:
                self.deadline = 0
            else:
                self.pause_deadline = time.monotonic() + MAX_PAUSE
        self.reap(children)
        if lease:
            lease.close()  # after owned DSP exit; child also inherits the exclusive lock
        measurements = getattr(self, 'measurements', None)
        if measurements is not None:
            measurements.finished(reason, halted_generation)  # ends a measurement run, if this halt stopped one

    def reap(self, children):
        """Kill and wait for children already listed in ``unreaped``. One that does not exit stays
        listed, names the halt reason and refuses every start until it is gone."""
        for child in children:
            if child.poll() is None:
                try:
                    child.kill()
                except ProcessLookupError:
                    pass
        for child in children:
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:  # e.g. uninterruptible sleep in a USB driver; SIGKILL is pending
                with self.children_lock:
                    self.stuck.append(child)
                    if self.state not in ('playing', 'measuring'):
                        self.reason = 'child_unreaped'

    def owned_pids(self):
        """Children that may still run, including any that did not exit when killed. The network
        owner reads an empty list as proof of closure, so an unreaped child must stay in it."""
        with self.children_lock:
            self.unreaped = [child for child in self.unreaped if child.poll() is None]
            children = [*self.children, *self.unreaped]
        return [child.pid for child in children if child.poll() is None]

    def release(self, reason):
        """Halt for a receiver-side reason (no Play, lost, stale, invalid message).

        A worker-run measurement is not authorised by the receiver, so losing the receiver
        does not end one. Only a fresh Play (pre-emption), Stop, the guards or its own
        deadline do."""
        if self.measurements.is_active():
            return
        self.halt(reason)

    def guard(self):
        """Guardian thread. It holds the play cap, the watchdog and network revocation, so an
        unexpected error in it ends the process instead of leaving a worker without a guardian."""
        while not self.closed.wait(.05):
            try:
                if self._guard_once(time.monotonic()):
                    break
            except BaseException:  # a stray SystemExit would end only this thread, silently
                self._guardian_fault()
                return
        # Close AUDIO, not the receiver/namespace or public/event server.
        # Stay alive as silent terminal standby until explicit operator stop.
        while not self.closed.wait(.05):
            try:
                if not self.network_valid():
                    self.baseline = False
            except BaseException:
                self._guardian_fault()
                return

    def _guardian_fault(self):
        """Silence what can be silenced, then exit: the network owner closes the generation of a
        dead worker, and the owned children die with their parent (audio_child). The timer ends
        the process if the halt hangs."""
        try:
            timer = threading.Timer(GUARDIAN_EXIT_SECONDS, self._exit, (70,))
            timer.daemon = True
            timer.start()
        except BaseException:
            pass  # e.g. no thread left; the halt below is still tried
        try:
            self.halt('guardian_fault')
        except BaseException:
            pass
        self._exit(70)

    def _guard_once(self, now):
        """One guardian pass. True once a scalar qualification is terminal (silent standby)."""
        with self.children_lock:
            terminal = self.scalar and not self.scalar_valid_locked()
        if terminal:
            self.halt('scalar_reader_loss_or_qualification_expired')
            try:self.qualification.consume()
            except Exception:pass  # record failure cannot reopen the terminal gate
            self.scalar.closed.set()  # final descriptor cleanup has ONE owner: run()
            return True
        if not self.network_valid():
            if self.state != 'off' or self.baseline or self.children:
                self.halt('network_authority_lost')
            self.baseline = False
            if self.network_lease:
                ack = {'generation': self.network_generation, 'state': self.state,
                       'owned_children': self.owned_pids(),
                       'observed': time.monotonic(), 'physical_verified': False}
                temporary = self.evidence/'network-closed.next'
                temporary.write_text(json.dumps(ack))
                os.replace(temporary, self.evidence/'network-closed.json')
        if self.device_lease is not None and now-self.last_device_check > 1:
            self.halt('device_monitor_lost')
        with self.children_lock:  # a state is never seen without the deadline armed with it
            state, deadline, pause_deadline = self.state, self.deadline, self.pause_deadline
        if state in ('playing', 'paused'):
            if now >= deadline:
                self.halt('playback_cap_reached')
            elif state == 'paused' and now >= pause_deadline:
                self.halt('pause_expired')
            elif now - self.last_observation > WATCHDOG:
                self.halt('observation_watchdog')
        if self.state == 'playing' and any(c.poll() is not None for c in self.children):
            self.halt('owned_child_exited')
        if self.state == 'measuring':
            self.measurements.guard(now)  # its own deadline; MAX_PLAY is for music only
        try:
            # Dead-man for an unconfirmed hardware configuration trial (audio_config).
            self.configurations.expire_trial()
        except Exception:
            pass  # already reverted in memory; a storage fault must not stop the guardian
        return False

    def policy_changed(self):
        """Whether the device policy file no longer describes the wiring this worker loaded."""
        if self.device_policy_path is None:
            return False  # no device policy: FILE, scalar and standby modes
        from .audio_device import policy_stale
        return policy_stale(self.device_policy_path, self.device_policy, self.load_policy)

    def refuse(self, code):
        """Refuse a start with a specific reason that survives the caller's generic halt."""
        self.halt(code)
        self.startup_failed = code
        raise PermissionError(code)

    def refuse_without_guardian(self):
        """Before a device is opened or a child started: nothing else enforces the deadlines and
        the watchdog."""
        if not self.guardian.is_alive():
            self.refuse('guardian_fault')

    def refuse_unreaped(self):
        """No start beside a killed child that has not exited. The device lock alone does not
        prevent it: a stuck capture child does not hold it."""
        with self.children_lock:
            stuck = any(child.poll() is None for child in self.stuck)
            exiting = any(child.poll() is None for child in self.unreaped)
        if stuck:
            self.refuse('child_unreaped')
        if exiting:  # another thread's halt is still waiting for it, normally for milliseconds
            raise RuntimeError('previous audio children are still exiting')

    def refuse_changed_policy(self):
        """Before anything is compiled, opened or started: the saved configuration was accepted for
        the loaded policy, and on another layout it could send bass to tweeters. Only a worker
        restart, which resets that configuration, clears this."""
        if self.policy_changed():
            self.refuse('device_policy_changed')

    def start(self):
        self.startup_failed = None
        if self.mode == 'standby':
            raise PermissionError('standby has no audio authority')
        scalar_fd = None
        try:
            if self.scalar:
                self.check_scalar()
                scalar_fd = self.scalar.writer(self.segment+1)
            self.start_owned(scalar_fd)
        except BaseException:
            if self.scalar:
                self.halt('scalar_start_failed_or_terminal')
            raise
        finally:
            if scalar_fd is not None:
                os.close(scalar_fd)

    def start_owned(self, scalar_fd):
        self.startup_failed = None
        if self.mode == 'standby':
            raise PermissionError('standby has no audio authority')
        self.refuse_unreaped()
        if not self.network_valid():
            raise RuntimeError('network generation unavailable')
        with self.children_lock:
            if not self.scalar_valid_locked():
                raise RuntimeError('scalar qualification terminal')
            started_generation = self.stop_generation
            if self.scalar:
                if self.segment >= 8:
                    self.scalar.failed.set()
                    self.scalar_valid_locked()
                    raise RuntimeError('scalar segments exhausted')
                if self.scalar_started is None:
                    # Conservative temporary deadline while durable admission runs.
                    # No fsync/file lock may hold up the audio guardian's state lock.
                    self.scalar_started = time.monotonic()
            self.segment += 1
        if self.scalar:
            saved = self.qualification.admit_segment()  # fsync BEFORE launch, OUTSIDE state lock
            with self.children_lock:
                self.scalar_started = saved['started']
            self.check_scalar(started_generation)
        output = f'/proc/self/fd/{scalar_fd}' if self.scalar else self.evidence / f'{self.generation}-{self.segment}.f32'
        config = self.evidence / f'{self.generation}-{self.segment}.yaml'
        graph = line_graph(output, self.channels, self.outputs[:2])
        loaded_configuration = None
        if self.mode in ('file', 'hardware'):
            from .audio_config import DEFAULT_PROTECTION, compile_graph
            protection = DEFAULT_PROTECTION  # FILE mode: no root policy, default protection
            if self.mode == 'hardware':
                self.refuse_changed_policy()
                # Re-read on every start. A present but unusable policy refuses playback:
                # it must never silently drop an owner-set protective high-pass.
                from .audio_tuning import load_tuning
                try:
                    protection = load_tuning(self.tuning_policy, owner_uid=self.tuning_owner_uid)['protection']
                except (PermissionError, ValueError, OSError):
                    self.startup_failed = 'tuning_policy_invalid'
                    self.halt('tuning_policy_invalid')
                    self.startup_failed = 'tuning_policy_invalid'  # survives the caller's generic halt
                    raise PermissionError('tuning_policy_invalid') from None
            with self.configurations.lock:
                graph = compile_graph(self.configurations.state['configuration'], output, protection,
                                      self.channels)
                loaded_configuration = dict(self.configurations.state['configuration'])
        if self.mode == 'hardware':
            if not self.configurations.matches_policy(loaded_configuration):
                # E.g. a bi-amp policy before its first configuration: no tweeter corner is guessed.
                self.startup_failed = 'speaker_layout_unconfigured'
                self.halt('speaker_layout_unconfigured')
                self.startup_failed = 'speaker_layout_unconfigured'  # survives the caller's generic halt
                raise PermissionError('speaker_layout_unconfigured')
            from .audio_device import DeviceLease, alsa_device, hardware_graph
            # Reject uncommissioned routes before acquiring or opening a device.
            graph = hardware_graph(graph, alsa_device(self.device_policy), self.outputs, policy=self.device_policy)
            self.refuse_without_guardian()
            lease = DeviceLease()
            with self.children_lock:
                if self.stop_generation != started_generation:
                    lease.close()
                    raise RuntimeError('device launch revoked')
                self.device_lease = lease
                self.last_device_check = time.monotonic()
            lease.verify()
        config.write_text(json.dumps(graph, allow_nan=False))  # JSON is valid YAML
        child_env = dict(os.environ, GARAGE_AUDIO_PARENT_PID=str(os.getpid()),
                         LD_LIBRARY_PATH='/opt/garage-audio/dsp/lib')
        capture_log = open(self.evidence / f'{self.generation}-{self.segment}.capture.stderr', 'ab', buffering=0)
        try:
            self.check_scalar(started_generation)
            self.refuse_without_guardian()
            capture = self.spawn_popen([sys.executable, '-m', 'garage_audio.audio_child', 'capture'],
                stdout=subprocess.PIPE, stderr=capture_log, env=child_env)
        finally:
            capture_log.close()
        def adopt(child):
            with self.children_lock:
                if self.stop_generation == started_generation and self.scalar_valid_locked():
                    self.children.append(child)
                    return
                self.unreaped.append(child)  # reported as owned until it has exited
            self.reap([child])
            if child.stdout:
                child.stdout.close()
            raise RuntimeError('child launch revoked')
        adopt(capture)
        try:
            source = capture.stdout
            if self.scalar:
                meter_log = open(self.scalar.root/f'{self.segment}.input.stderr', 'ab', buffering=0)
                try:
                    self.check_scalar(started_generation)
                    meter = self.spawn_popen([sys.executable, '-m', 'garage_audio.audio_child',
                        'scalar-input', str(self.scalar.root/f'{self.segment}.input.jsonl')],
                        stdin=source, stdout=subprocess.PIPE, stderr=meter_log, env=child_env)
                finally:
                    meter_log.close()
                source.close()
                adopt(meter)
                source = meter.stdout
            log = open(self.evidence / f'{self.generation}-{self.segment}.stderr', 'ab', buffering=0)
            try:
                options = [] if self.mode != 'hardware' else ['-a', '127.0.0.1', '-p', '1234', '--gain=-90', '--mute']
                lease_fd = (scalar_fd,) if self.scalar else (() if self.mode == 'file' else (lease.fd,))
                self.check_scalar(started_generation)
                dsp = self.spawn_popen([sys.executable, '-m', 'garage_audio.audio_child', 'dsp', *options, str(config)],
                    stdin=source, stdout=subprocess.DEVNULL, stderr=log,
                    env=child_env, pass_fds=lease_fd)
            finally:
                log.close()
            source.close()
            adopt(dsp)
            if self.mode == 'hardware':
                self.open_muted_device(lease, started_generation)
        except BaseException:
            self.halt('child_start_failed')
            raise
        # A capture that cannot connect (e.g. the PipeWire socket is unreachable) exits within
        # milliseconds and CamillaDSP then finishes silently: never report that as playing.
        failed = self.startup_failure(capture, dsp, started_generation)
        if failed:
            self.startup_failed = failed
            self.halt(failed)
            self.startup_failed = failed  # survives the caller's generic halt; halt() consumes it
            raise RuntimeError(failed)
        with self.children_lock:
            if self.stop_generation != started_generation or not self.scalar_valid_locked() or time.monotonic()-self.last_observation > WATCHDOG or not self.network_valid():
                stale = True
            else:
                stale = False
                self.state, self.reason = 'playing', 'fresh_trusted_receiver_delta'
                self.loaded_configuration = loaded_configuration
                self.deadline = self.deadline or time.monotonic() + MAX_PLAY
        if stale:
            self.halt('child_launch_observation_expired')
            raise RuntimeError('child launch observation expired')

    def startup_failure(self, capture, dsp, generation):
        """Reason code if an owned child exits within the short startup window, else None."""
        end = time.monotonic()+CAPTURE_STARTUP_WINDOW
        while True:
            if capture.poll() is not None:
                return 'capture_connect_failed'
            if dsp.poll() is not None:
                return 'owned_child_exited'
            with self.children_lock:
                if self.stop_generation != generation:
                    return None  # already halted/replaced by its owner; the caller's checks decide
            if time.monotonic() >= end:
                return None
            time.sleep(.02)

    def status(self):
        from .audio_config import routed_outputs
        configuration = self.loaded_configuration or self.configurations.state['configuration']
        outputs = routed_outputs(configuration)
        now = time.monotonic()
        observed = self.baseline and self.last_event_received is not None and 0 <= now-self.last_event_received <= WATCHDOG
        receiver = observed and self.active and self.logged_in
        network = self.network_valid()
        pending = self.pending_ticket
        if self.mode == 'standby' or self.scalar_terminal:
            readiness = 'standby'
        elif not network:
            readiness = 'network_unavailable'
        elif self.state == 'measuring':
            readiness = 'measuring'  # needs no receiver; a fresh Play pre-empts it
        elif not observed:
            readiness = 'observation_unavailable'
        elif not receiver:
            readiness = 'receiver_unavailable'
        elif self.state in ('playing', 'paused'):
            readiness = self.state
        elif pending and now < pending[3]:
            readiness = 'awaiting_source'
        else:
            readiness = 'waiting_for_play'
        # What the public client checks the reported outputs against (audio_public._status).
        device = {} if self.device_policy is None else {
            'policy_outputs': list(self.outputs), 'policy_channels': self.channels}
        return {**device, 'signal': self.signal_status(), 'state': self.state, 'reason': self.reason, 'generation': self.generation,
                'observer_available': bool(observed), 'receiver_available': bool(receiver),
                'readiness': readiness,
                'device_mode': self.mode, 'device_open': self.device_lease is not None,
                # audio_public accepts at most 4. Cutting a longer list never makes it empty.
                'owned_children': self.owned_pids()[:4],
                'guardian_alive': self.guardian.is_alive(),
                'segment': self.segment, 'receiver_volume': self.volume,
                'headroom_db': configuration['headroom_db'], 'outputs': outputs, 'unused_outputs_zero': True,
                'watchdog_seconds': WATCHDOG, 'deadline_remaining': max(0, self.deadline-time.monotonic()),
                'authority_persisted': False, 'physical_verified': False,
                'network_generation': self.network_generation, 'network_admitted': network,
                'scalar_readers_ready': bool(self.scalar and self.scalar.healthy()),
                'scalar_segments_remaining': max(0, 8-self.segment) if self.scalar else None,
                'standby': self.mode == 'standby' or self.scalar_terminal,
                'qualification_attempt': self.qualification.attempt if self.qualification else None,
                'qualification_terminal': self.scalar_terminal,
                'qualification_seconds_remaining': max(0, 300-(time.monotonic()-self.scalar_started))
                    if self.scalar_started is not None else None}

    def signal_status(self):
        """The last level snapshot, or None once it is stale: never old values or zeros."""
        snapshot = self.signal
        if snapshot is None:
            return None
        age = max(0.0, time.monotonic() - snapshot['observed'])
        if age >= SIGNAL_FRESH:
            return None
        return {'age_seconds': round(age, 3), 'clipped_samples': snapshot['clipped_samples'],
                'peak_dbfs': list(snapshot['peak_dbfs']), 'rms_dbfs': list(snapshot['rms_dbfs'])}

    def scalar_valid_locked(self):
        """Latch before halt; every in-flight launch/adoption observes the SAME state lock."""
        if not self.scalar:
            return True  # No new deadline/terminal policy for ordinary hardware/FILE.
        if self.scalar_terminal or self.closed.is_set() or not self.scalar.healthy() or (
                self.scalar_started is not None and time.monotonic()-self.scalar_started >= 300):
            self.scalar_terminal = True
            self.pending_ticket = None
            self.baseline = False
            return False
        return True

    def check_scalar(self, generation=None):
        with self.children_lock:
            valid = self.scalar_valid_locked() and (generation is None or self.stop_generation == generation)
        if not valid:
            self.halt('scalar_launch_revoked')
            raise RuntimeError('scalar qualification terminal or launch revoked')

    def network_valid(self):
        if self.network_lease is None:
            return self.mode == 'file'  # explicit legacy isolated FILE fixture only
        try:
            if (self.network_lease.parent/'revoked.json').exists():
                return False
            info = self.network_lease.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_size > 4096:
                return False
            value = json.loads(self.network_lease.read_text())
            now = time.monotonic()
            return value['generation'] == self.network_generation and value['healthy'] is True \
                and 0 <= now-value['tick'] <= 2 and now < value['expires']
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def open_muted_device(self, lease, started_generation, observed=True):
        """``observed=False`` is the measurement launch: its authority is the root approval,
        not a receiver observation."""
        self.refuse_changed_policy()  # rewritten after the start check? The DSP is still muted at -90
        from camilladsp import CamillaClient
        for _ in range(10):
            client = CamillaClient('127.0.0.1', 1234)
            try:
                client.connect()
                lease.verify()
                if self.device_lease is not lease or self.stop_generation != started_generation:
                    raise RuntimeError('muted device preparation revoked')
                if not self.network_valid():
                    raise RuntimeError('network authority expired during muted preparation')
                if observed and time.monotonic()-self.last_observation > WATCHDOG:
                    raise RuntimeError('fresh receiver observation expired during muted preparation')
                if not client.volume.main_mute() or client.volume.main_volume() != -90:
                    raise RuntimeError('hardware startup mute/-90 not verified')
                self.clipped_start = client.status.clipped_samples()
                self.signal = None  # an earlier Play's levels and clip count are not this one's
                # Fixed unity master,400ms ramp; no source percent mapping or volume restoration.
                client.volume.set_main_mute(False)
                client.volume.set_main_volume(0)
                if client.volume.main_mute() or client.volume.main_volume() > 0:
                    raise RuntimeError('hardware fixed ceiling readback failed')
                self.last_device_check = time.monotonic()
                return
            except OSError:
                time.sleep(.05)
            finally:
                client.disconnect()
        raise RuntimeError('private muted DSP startup unavailable')

    def monitor_device(self):
        from camilladsp import CamillaClient
        while not self.closed.wait(.1):
            lease = self.device_lease
            if lease is None:
                continue
            client = CamillaClient('127.0.0.1', 1234)
            source, clip = 'device', None
            try:
                lease.verify()
                source = 'dsp'
                if self.state not in ('playing', 'measuring'):
                    if self.device_lease is lease:
                        self.last_device_check = time.monotonic()
                    continue
                client.connect()
                clipped = client.status.clipped_samples()
                if self.clipped_start is not None and clipped > self.clipped_start:
                    if self.device_lease is lease:
                        self.measurements.mark_clipped()  # reported by audio.measure.status
                        clip = {'observed': time.monotonic(), 'peak_dbfs': [], 'rms_dbfs': [],
                                'clipped_samples': clipped - self.clipped_start}
                    raise GuardViolation('output_clipped')
                if client.volume.main_volume() > 0:
                    raise GuardViolation('dsp_volume_violation')
                if self.device_lease is lease:
                    self.last_device_check = time.monotonic()
                    self.read_signal(client, lease, clipped)  # last: every guard check is done
            except Exception as error:
                if self.device_lease is lease:
                    self.halt(fault_reason(error, source))
                    if clip and self.device_lease is None:
                        self.signal = clip  # after the halt, which clears it: how much was clipped
            finally:
                client.disconnect()

    def read_signal(self, client, lease, clipped):
        """Best-effort level snapshot for status(). It never raises, and no socket wait
        in it exceeds SIGNAL_TIMEOUT, well inside the guardian's 1 s device-check window."""
        now = time.monotonic()
        if now - self.last_signal_read < SIGNAL_INTERVAL:
            return
        self.last_signal_read = now
        try:
            # The pinned client has no timeout of its own: without this one a silent DSP would
            # hold up the monitor. A timed-out query drops the connection, so disconnect() is quick.
            client._ws.settimeout(SIGNAL_TIMEOUT)
            levels = client.levels.levels()  # one round trip for peak and RMS
            snapshot = {'observed': now, 'clipped_samples': max(0, clipped - (self.clipped_start or 0)),
                        'peak_dbfs': routed_levels(levels['playback_peak'], self.outputs),
                        'rms_dbfs': routed_levels(levels['playback_rms'], self.outputs)}
            if self.device_lease is lease:
                self.signal = snapshot
        except Exception:
            pass  # the last snapshot goes stale by itself

    def event(self, value):
        received = time.monotonic()  # receipt time, not completion of a slow launch
        self.check_scalar()
        if not self.network_valid():
            self.halt('network_authority_lost')
            self.baseline = False
            raise ValueError('current immutable network generation required')
        if set(value) not in ({'epoch', 'sequence', 'kind', 'state', 'active', 'logged_in', 'volume'},
                             {'epoch', 'sequence', 'kind', 'state', 'active', 'logged_in', 'volume', 'ticket'}):
            raise ValueError('exact observer fields required')
        epoch, sequence, kind = value['epoch'], value['sequence'], value['kind']
        if not isinstance(epoch, str) or not 1 <= len(epoch) <= 64 or type(sequence) is not int:
            raise ValueError('invalid epoch/sequence')
        if kind not in ('baseline', 'prepare', 'delta', 'heartbeat', 'lost'):
            raise ValueError('invalid event kind')
        if value['state'] not in ('playing', 'paused', 'idle', 'buffering', 'unknown'):
            raise ValueError('unknown receiver state')
        if type(value['active']) is not bool or type(value['logged_in']) is not bool:
            raise ValueError('explicit auth/device state required')
        volume = value['volume']
        if volume is not None and (type(volume) is not int or not 0 <= volume <= 100):
            raise ValueError('invalid receiver volume')
        if self.mode == 'standby' and kind in ('prepare', 'delta'):
            raise PermissionError('standby has no audio authority')
        if kind == 'baseline':
            self.release('snapshot_not_authority')
            self.epoch, self.sequence, self.baseline = epoch, sequence, True
        elif epoch != self.epoch or sequence <= self.sequence:
            self.release('stale_event')
            self.baseline = False
            raise ValueError('stale observer epoch/sequence')
        else:
            self.sequence = sequence
        self.active, self.logged_in, self.volume = value['active'], value['logged_in'], volume
        if kind == 'lost' or not self.active or not self.logged_in:
            self.release('receiver_or_auth_lost')
            if kind == 'lost':
                self.baseline = False
        elif value['state'] in ('idle', 'unknown'):
            self.release('receiver_stopped_or_unknown')
        elif kind == 'prepare' and value['state'] == 'playing':
            if not self.baseline or volume is None:
                raise ValueError('fresh baseline/current volume required')
            if self.measurements.is_active():
                # A human pressing Play always wins; the ticket below is then issued as usual.
                self.halt('measurement_preempted_by_play')
            with self.children_lock:
                if not self.scalar_valid_locked():
                    raise ValueError('scalar qualification terminal')
                token = uuid.uuid4().hex
                self.pending_ticket = (token, self.epoch, self.stop_generation, time.monotonic()+TICKET_SECONDS)
            self.last_event_received = received
            return dict(self.status(), pending_ticket=token)
        elif kind == 'delta' and value['state'] == 'playing':
            if not self.baseline or volume is None:
                raise ValueError('fresh observer baseline and current volume required')
            if self.measurements.is_active():
                self.halt('measurement_preempted_by_play')  # the stale ticket check below then refuses
            pending, self.pending_ticket = self.pending_ticket, None
            if pending is None or value.get('ticket') != pending[0] or pending[1] != self.epoch \
                    or pending[2] != self.stop_generation or time.monotonic() >= pending[3]:
                raise ValueError('fresh one-use worker ticket required')
            self.last_observation = time.monotonic()
            if self.state != 'playing':
                try:
                    self.start()
                except BaseException:
                    self.halt('output_start_failed')
                    raise
        elif value['state'] == 'paused':
            if self.state == 'playing':
                self.halt('receiver_paused', paused=True)
            else:
                self.pending_ticket = None
        if self.state in ('playing', 'paused'):
            self.last_observation = time.monotonic()
        self.last_event_received = received  # rejected events never renew this metadata
        result = dict(self.status(), control_generation=self.stop_generation)
        pending = self.pending_ticket
        result['pending_ticket'] = pending[0] if pending and time.monotonic() < pending[3] else None
        return result

    def serve(self, path, role, uid, gid):
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o710)
        os.chown(path.parent, os.getuid(), gid)
        path.unlink(missing_ok=True)
        server = socket.socket(socket.AF_UNIX)
        server.bind(str(path))
        os.chown(path, os.getuid(), gid)
        os.chmod(path, 0o660)
        server.listen(8)
        server.settimeout(.2)
        while not self.closed.is_set():
            try:
                client, _ = server.accept()
            except TimeoutError:
                continue
            threading.Thread(target=self.handle_client, args=(client, role, uid), daemon=True).start()
        server.close()

    def handle_client(self, client, role, uid):
            with client:
                client.settimeout(1)
                try:
                    _, peer_uid, _ = struct.unpack('3i', client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    owner_readonly = role == 'public' and peer_uid == 1002 and os.getuid() == 1002
                    if peer_uid != uid and not owner_readonly:
                        raise PermissionError('peer_not_admitted')
                    data = b''
                    while b'\n' not in data:
                        part = client.recv(4096)
                        if not part or len(data) + len(part) > 4096:
                            raise ValueError('bounded JSON frame required')
                        data += part
                    value = json.loads(data)
                    if peer_uid != uid and value not in ({'operation':'audio.status'}, {'operation':'audio.config.get','arguments':{}}):
                        raise PermissionError('device_owner_readonly_operation_required')
                    if role == 'public' and value.get('operation', '').startswith('audio.config.'):
                        operation = value['operation']
                        if set(value) != {'operation', 'arguments'}: raise ValueError('exact configuration frame required')
                        result = self.configurations.execute(operation, value['arguments'])
                    elif role == 'public' and value.get('operation', '').startswith('audio.measure.'):
                        if set(value) != {'operation', 'arguments'}: raise ValueError('exact measurement frame required')
                        if value['operation'] in MEASURE_STARTS:
                            self.refuse_without_guardian()  # all before an approval is spent
                            self.refuse_unreaped()
                            self.refuse_changed_policy()
                        result = self.measurements.execute(value['operation'], value['arguments'])
                    elif role == 'public' and value in ({'operation': 'audio.stop'}, {'operation': 'audio.pause'}):
                        self.halt('public_silence_only')
                        result = self.status()
                    else:
                      with self.command_lock:
                        if role == 'events':
                            result = self.event(value)
                        elif value == {'operation': 'audio.status'}:
                            result = self.status()
                        elif value in ({'operation': 'audio.stop'}, {'operation': 'audio.pause'}):
                            self.halt('public_silence_only')
                            result = self.status()
                        else:
                            raise PermissionError('operation_not_permitted')
                    reply = {'ok': True, 'result': result}
                except Exception as error:
                    if role == 'events':
                        self.release('invalid_observer_message')
                        self.baseline = False
                    reply = {'ok': False, 'error': str(error)[:160]}
                client.sendall(json.dumps(reply).encode() + b'\n')
    def run(self):
        threads = [threading.Thread(target=self.serve, args=(self.root/'public/control.sock', 'public', 1000, 1003)),
                   threading.Thread(target=self.serve, args=(self.root/'events/event.sock', 'events', 1001, 1001))]
        for thread in threads:
            thread.start()
        def stop(*_):
            self.closed.set()
            self.halt('worker_exit')
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        for thread in threads:
            thread.join()
        self.halt('worker_closed')
        self.spawner.close()  # after the halt has reaped the children; refuses any later spawn
        if self.scalar:
            self.scalar.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', default='/run/garage-audio')
    parser.add_argument('--evidence', default='/evidence')
    parser.add_argument('--status', action='store_true')
    parser.add_argument('--mode', choices=('file', 'hardware', 'scalar', 'standby'), default='file')
    parser.add_argument('--qualification-policy', default=os.environ.get('GARAGE_AUDIO_QUALIFICATION_POLICY'))
    parser.add_argument('--qualification-store', default=os.environ.get('GARAGE_AUDIO_QUALIFICATION_STORE'))
    parser.add_argument('--network-lease', default=os.environ.get('GARAGE_AUDIO_NETWORK_LEASE'))
    parser.add_argument('--network-generation', default=os.environ.get('GARAGE_AUDIO_NETWORK_GENERATION'))
    args = parser.parse_args()
    if args.status:
        print(json.dumps(request(Path(args.root)/'public/control.sock', {'operation': 'audio.status'})))
    else:
        Worker(args.root, args.evidence, args.mode, args.network_lease, args.network_generation,
               args.qualification_policy, args.qualification_store).run()


if __name__ == '__main__':
    main()
