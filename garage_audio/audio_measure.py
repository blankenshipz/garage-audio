"""Worker-run measurement stimulus: the only way a sweep or tone reaches the outputs.

The device worker is the only process that opens the DAC, so it renders and plays the
stimulus itself (measurement_stimulus). A client sends a short program of numbers, never
samples, paths or graph fragments. The microphone is recorded elsewhere (host side).

Admission is checked here, in the worker, on every start:
hardware mode needs the root-owned tuning policy switch ``measurement`` and a root-written
``measure`` approval record (audio_tuning); the level cap is the lowest of the worker hard
cap, the policy cap and the record's cap. FILE mode is software-only and needs neither.
``audio.measure.start_direct`` (owner decision: the agent may just measure) needs no record;
the worker hard cap and the policy cap still apply, and a policy file that is unusable or
explicitly says ``measurement: false`` still refuses it.
``audio.measure.identify_direct`` is admitted the same way and plays three short tones on one
speaker role. The client names the role and a level; the worker chooses the frequency, so a
tweeter (or a woofer output that is really wired to one) never gets a low tone.

The stimulus enters a three-input copy of the production graph (logical left, right, sub)
ahead of the same crossover, protection, alignment and limiter, so a measurement sees the
chain music plays through. ``bypass_correction`` removes only the correction filters.

Music always wins: a receiver Play pre-empts a running measurement, and playback is never
interrupted to measure.
"""
import copy
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid

from . import measurement_stimulus as stimulus
from .audio_config import LAYOUTS, TWEETER_HIGHPASS_MIN_HZ, output_roles
from .audio_device import alsa_device, capabilities

SCHEMAS = {'audio.measure.start': (['program', 'bypass_correction'], []),
           'audio.measure.status': ([], []), 'audio.measure.abort': ([], [])}
OPERATION_SCHEMAS = {op: {'type': 'object', 'additionalProperties': False, 'required': fields[0],
                          'properties': {key: stimulus.PROGRAM_SCHEMA if key == 'program' else {'type': 'boolean'}
                                         for key in fields[0]}}
                     for op, fields in SCHEMAS.items()}
DIRECT_START = 'audio.measure.start_direct'
IDENTIFY = 'audio.measure.identify_direct'
HARD_CAP_DBFS = -12.0  # equals audio_tuning.MEASUREMENT_HARD_CAP_DBFS; no policy or approval raises it
IDENTIFY_MAX_DBFS = -20.0  # tighter than HARD_CAP_DBFS; no policy raises it
# Separate from SCHEMAS: that table is the approval-gated surface other modules enumerate.
DIRECT_SCHEMAS = {DIRECT_START: SCHEMAS['audio.measure.start'], IDENTIFY: (['role', 'level_dbfs'], [])}
DIRECT_OPERATION_SCHEMAS = {
    DIRECT_START: OPERATION_SCHEMAS['audio.measure.start'],
    IDENTIFY: {'type': 'object', 'additionalProperties': False, 'required': ['role', 'level_dbfs'], 'properties': {
        'role': {'enum': sorted({role for roles in LAYOUTS.values() for role in roles})},
        'level_dbfs': {'type': 'number', 'minimum': stimulus.MIN_LEVEL_DBFS, 'maximum': IDENTIFY_MAX_DBFS}}}}
IDENTIFY_SUB_HZ = 60.0
IDENTIFY_MAIN_HZ = 440.0
IDENTIFY_CHANNEL, IDENTIFY_UNUSED_CHANNEL = 0, 1  # logical inputs; a sub role is identified on SUB_CHANNEL
LEAD_IN_SECONDS = 0.5  # silence first: the hardware start ramps up from mute over 400 ms
TAIL_SECONDS = 0.25  # silence last, so buffered stimulus is played out before the stream ends
DEADLINE_GRACE = 3.0
MIN_INTERVAL = 2.0  # seconds between the end of one run and the start of the next
STARTUP_WINDOW = 0.2  # a DSP child that exits this soon failed to start
ALSA = alsa_device()  # version 1 device; a loaded policy names its own
CORRECTION_FILTER = re.compile(r'(left|right|sub|(main|high|low)_(left|right)|sub_[12])_correction_\d+')
# A halt for one of these reasons is a deliberate stop, not a fault.
ABORT_REASONS = frozenset({'measurement_aborted', 'measurement_preempted_by_play', 'public_silence_only',
                           'configuration_apply', 'configuration_reverted', 'configuration_trial_expired',
                           'worker_exit', 'worker_closed'})


def correction_state(spec, bypass_correction):
    """'none' when the configuration has no correction filters, else 'bypassed' or 'active'."""
    if not any(spec.get('correction', {}).values()):
        return 'none'
    return 'bypassed' if bypass_correction else 'active'


def identify_frequency(spec, role, protection):
    """Tone frequency for identifying one role. In a bi-amp layout no output gets a tone below
    the tweeter floor, whatever its role: the wiring is what is being checked."""
    if role.startswith('sub_'):
        return IDENTIFY_SUB_HZ
    if spec['layout'] != 'bi-amp':
        return IDENTIFY_MAIN_HZ
    corner = spec['crossover']['tweeter_highpass_hz']
    wanted = corner if role.startswith('high_') else min(spec['crossover'].get('woofer_lowpass_hz', corner), corner)
    return max(TWEETER_HIGHPASS_MIN_HZ, protection.get('tweeter_highpass_hz', TWEETER_HIGHPASS_MIN_HZ), wanted)


def measurement_graph(spec, output, protection=None, bypass_correction=False, channels=None, only_role=None):
    """The production graph with a 3-channel stimulus input (logical left, right, sub).

    Each routed output is fed only from its own logical input at 0 dB; everything after the
    route mixer is exactly what ``audio_config.compile_graph`` emits, limiter last. The same
    mono signal on all three inputs equals what production derives from a mono source.

    ``only_role`` isolates one role: it reads input 2 (sub roles) or 0 (others), and every other
    routed output reads input 1, which an identification program leaves silent.
    """
    from .audio_config import CHANNELS, DEFAULT_PROTECTION, compile_graph
    if only_role is not None and only_role not in output_roles(spec):
        raise ValueError('speaker role is not routed')
    graph = compile_graph(spec, output, DEFAULT_PROTECTION if protection is None else protection,
                          CHANNELS if channels is None else channels)
    pipeline = graph['pipeline']
    if pipeline[0].get('names') != ['headroom'] or pipeline[1] != {'type': 'Mixer', 'name': 'route'}:
        raise ValueError('unexpected compiled graph shape')
    graph['title'] = 'Garage measurement ' + spec['layout']
    graph['devices']['capture'] = {'type': 'Stdin', 'channels': stimulus.CHANNELS, 'format': 'F32_LE'}
    pipeline[0]['channels'] = list(range(stimulus.CHANNELS))
    route = graph['mixers']['route']
    route['channels'] = {'in': stimulus.CHANNELS, 'out': route['channels']['out']}

    def source(role):
        if only_role not in (None, role):
            return IDENTIFY_UNUSED_CHANNEL
        if role.startswith('sub_'):
            return stimulus.SUB_CHANNEL
        return IDENTIFY_CHANNEL if only_role is not None or role.endswith('_left') else 1

    # Both subs of a 2.2 share the logical sub input; both ways of a bi-amped speaker share its side.
    route['mapping'] = [{'dest': number - 1, 'sources': [{'channel': source(role), 'gain': 0}]}
                        for role, number in output_roles(spec).items()]
    if bypass_correction:
        dropped = {name for name in graph['filters'] if CORRECTION_FILTER.fullmatch(name)}
        for name in dropped:
            del graph['filters'][name]
        graph['pipeline'] = [step for step in pipeline
                             if step['type'] != 'Filter' or not set(step['names']) <= dropped]
    return graph


def hardware_measurement_graph(graph, outputs, policy=None):
    """Bind a measurement graph to the device through the same checks as playback
    (output map, headroom, limiter last). The stimulus is generated at the device rate and
    paced by the device through the pipe, so the music path's rate adjust and resampler
    (which would bend a sweep's frequency) are off."""
    from .audio_device import hardware_graph
    if capabilities(policy)['samplerate'] != stimulus.RATE:
        raise ValueError(f'measurement needs a {stimulus.RATE} Hz device policy')
    title = graph['title']
    graph = hardware_graph(graph, alsa_device(policy), outputs, policy=policy)
    graph['title'] = title + ' identity-bound'
    devices = graph['devices']
    devices['enable_rate_adjust'] = False
    devices.pop('resampler', None)
    devices.pop('capture_samplerate', None)
    return graph


class Run:
    def __init__(self, generation, program, seconds, revision, correction, nonce, cap):
        self.id = uuid.uuid4().hex
        self.generation = generation  # worker stop generation this run was admitted under
        self.program, self.sha256 = program, stimulus.program_sha256(program)
        self.seconds, self.revision, self.correction = seconds, revision, correction
        self.nonce, self.cap = nonce, cap
        self.go, self.stop = threading.Event(), threading.Event()
        self.fed = False  # the whole stimulus was written and the pipe closed cleanly
        self.clipped = False
        self.running = False
        self.deadline = None


class Measurements:
    """One measurement at a time. Lock order: worker.command_lock, then
    worker.children_lock, then self.lock."""

    def __init__(self, worker, clock=time.time):
        self.worker = worker
        self.clock = clock  # wall time for approval records; injectable for tests only
        self.lock = threading.Lock()
        self.active = None
        self.last = None
        self.last_end = None
        self.runs = 0

    def execute(self, operation, args):
        direct = operation in DIRECT_SCHEMAS
        fields = DIRECT_SCHEMAS if direct else SCHEMAS
        if operation not in fields or not isinstance(args, dict) or set(args) != set(fields[operation][0]):
            raise ValueError('exact operation arguments required')
        if operation == 'audio.measure.status':
            return self.status()
        if operation == 'audio.measure.abort':
            return self.abort()
        # Serialised with receiver events: a Play can never start underneath a launch.
        with self.worker.command_lock:
            if operation == IDENTIFY:
                return self.identify(args['role'], args['level_dbfs'])
            return self.start(args['program'], args['bypass_correction'], direct)

    def status(self):
        with self.lock:
            run = self.active
            if run is not None:
                return {'state': 'running', 'run_id': run.id, 'clipped': run.clipped,
                        'reason': 'measurement_running' if run.running else 'measurement_starting'}
            if self.last is None:
                return {'state': 'idle', 'run_id': None, 'reason': None, 'clipped': False}
            return dict(self.last)

    def abort(self):
        """Stop the running measurement. Never stops music: the halt is bound to the
        generation the run was admitted under."""
        with self.lock:
            run = self.active
        if run is not None:
            self.worker.halt('measurement_aborted', generation=run.generation)
        return self.status()

    def is_active(self):
        return self.active is not None

    def mark_clipped(self):
        run = self.active
        if run is not None:
            run.clipped = True

    def _admit(self, direct=False):
        """Hardware only: (level cap, approvals, record, protection) from the root-owned inputs."""
        from . import audio_tuning
        worker = self.worker
        try:
            policy = audio_tuning.load_tuning(worker.tuning_policy, owner_uid=worker.tuning_owner_uid)
        except (PermissionError, ValueError, OSError):
            raise PermissionError('tuning policy invalid') from None
        if policy['measurement'] is not True and not (direct and policy['status'] == 'absent'):
            raise PermissionError('measurement disabled by root policy')
        if direct:
            return min(float(policy['measurement_max_dbfs']), HARD_CAP_DBFS), None, None, policy['protection']
        approvals = audio_tuning.Approvals(worker.approvals, ledger=worker.evidence / audio_tuning.LEDGER_NAME,
                                           owner_uid=worker.tuning_owner_uid, clock=self.clock)
        cap = min(float(policy['measurement_max_dbfs']), HARD_CAP_DBFS)
        # A record above the policy cap is not an approval. Of the rest, the most permissive.
        records = [r for r in approvals.records('measure') if r['max_level_dbfs'] <= cap]
        if not records:
            raise PermissionError('human approval required')
        record = max(records, key=lambda item: item['max_level_dbfs'])
        return min(cap, float(record['max_level_dbfs'])), approvals, record, policy['protection']

    def start(self, program, bypass_correction, direct=False):
        """Caller holds worker.command_lock."""
        return self._start(lambda spec, protection: program, bypass_correction, direct)

    def identify(self, role, level):
        """Three tones on one speaker role. Caller holds worker.command_lock."""
        def program(spec, protection):
            if not isinstance(role, str) or role not in output_roles(spec):
                raise ValueError('speaker role is not routed')
            channel = stimulus.SUB_CHANNEL if role.startswith('sub_') else IDENTIFY_CHANNEL
            return stimulus.identify_program(identify_frequency(spec, role, protection), level, channel)
        return self._start(program, False, True, only_role=role)

    def _start(self, build_program, bypass_correction, direct, only_role=None):
        """``build_program(spec, protection)`` returns the program, so a tone that depends on the
        configuration is chosen from the same copy of it that the graph is compiled from."""
        from .audio_config import DEFAULT_PROTECTION
        worker = self.worker
        if type(bypass_correction) is not bool:
            raise ValueError('bypass_correction must be true or false')
        if worker.mode not in ('file', 'hardware'):
            raise PermissionError('measurement needs file or hardware mode')
        cap, approvals, record, protection = HARD_CAP_DBFS, None, None, DEFAULT_PROTECTION
        if worker.mode == 'hardware':
            cap, approvals, record, protection = self._admit(direct)
        if only_role is not None:
            cap = min(cap, IDENTIFY_MAX_DBFS)
        # Generation before configuration: an expiring trial reverts without command_lock, but it
        # bumps the generation first, so a run built from the configuration it replaced is revoked.
        with worker.children_lock:
            state, pending, generation = worker.state, worker.pending_ticket, worker.stop_generation
        with worker.configurations.lock:
            spec = copy.deepcopy(worker.configurations.state['configuration'])
            revision = worker.configurations.state['revision']
        program = stimulus.validate_program(build_program(spec, protection), cap)
        if self.active is not None or state == 'measuring':
            raise PermissionError('measurement already running')
        if state == 'playing':
            raise PermissionError('pause playback first')
        if state != 'off':
            raise PermissionError('playback is paused; stop it first')
        if pending is not None and time.monotonic() < pending[3]:
            raise PermissionError('playback is starting')
        if not worker.network_valid():
            raise RuntimeError('network generation unavailable')
        if self.last_end is not None and time.monotonic() - self.last_end < MIN_INTERVAL:
            raise PermissionError(f'wait {MIN_INTERVAL:g} s between measurement runs')
        if not any(role.startswith('sub_') for role in output_roles(spec)) and stimulus.uses_sub(program):
            raise ValueError('no sub is routed; channel 2 is unavailable')
        index = self.runs + 1
        name = f'{worker.generation}-measure-{index}'
        # FILE renders overwrite one file per worker generation (a render is about 2 MB/s).
        output = worker.evidence / f'{worker.generation}-measure.f32'
        graph = measurement_graph(spec, output, protection, bypass_correction, worker.channels, only_role)
        if worker.mode == 'hardware':
            # Reject an uncommissioned route before any approval is spent or device opened.
            graph = hardware_measurement_graph(graph, worker.outputs, worker.device_policy)
            # One use, recorded durably BEFORE any sound. Up to audio_tuning.MAX_USES per record.
            if not direct and approvals.consume(record['nonce']) is None:
                raise PermissionError('human approval required')
        seconds = round(LEAD_IN_SECONDS + stimulus.program_seconds(program) + TAIL_SECONDS, 3)
        run = Run(generation, program, seconds, revision, correction_state(spec, bypass_correction),
                  None if record is None else record['nonce'], cap)
        with worker.children_lock:
            if worker.stop_generation != generation or worker.state != 'off':
                raise RuntimeError('measurement launch revoked')
            with self.lock:
                self.active = run
                self.runs = index
        if only_role is None:
            self._audit('measure_start', run)
        else:
            self._audit('identify_start', run, role=only_role)
        try:
            self._launch(run, graph, name)
        except BaseException:
            worker.halt('measurement_start_failed')  # a no-op for the run if a Stop already ended it
            raise
        return {'run_id': run.id, 'seconds': run.seconds, 'config_revision': run.revision,
                'correction': run.correction, 'program_sha256': run.sha256}

    def _launch(self, run, graph, name):
        """The DSP half of Worker.start_owned, with the stimulus pipe in place of the capture child."""
        worker = self.worker
        hardware = worker.mode == 'hardware'
        lease = None
        if hardware:
            from .audio_device import DeviceLease
            lease = DeviceLease()
            with worker.children_lock:
                if worker.stop_generation != run.generation:
                    lease.close()
                    raise RuntimeError('device launch revoked')
                worker.device_lease = lease
                worker.last_device_check = time.monotonic()
            lease.verify()
        config = worker.evidence / (name + '.yaml')
        config.write_text(json.dumps(graph, allow_nan=False))  # JSON is valid YAML
        child_env = dict(os.environ, GARAGE_AUDIO_PARENT_PID=str(os.getpid()),
                         LD_LIBRARY_PATH='/opt/garage-audio/dsp/lib')
        options = ['-a', '127.0.0.1', '-p', '1234', '--gain=-90', '--mute'] if hardware else []
        log = open(worker.evidence / (name + '.stderr'), 'ab', buffering=0)
        # Not on this thread: it ends with the request, and the kernel would then kill the child
        # (audio_container.Spawner). A real worker always has spawn_popen; only a test double may not.
        spawn = getattr(worker, 'spawn_popen', None) or subprocess.Popen
        try:
            dsp = spawn([sys.executable, '-m', 'garage_audio.audio_child', 'dsp', *options, str(config)],
                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log, env=child_env,
                        pass_fds=(lease.fd,) if hardware else ())
        finally:
            log.close()
        with worker.children_lock:
            adopted = worker.stop_generation == run.generation
            if adopted:
                worker.children.append(dsp)
        if not adopted:
            dsp.kill()
            dsp.wait(timeout=2)
            dsp.stdin.close()
            raise RuntimeError('child launch revoked')
        # From here the feeder owns the pipe. On hardware it keeps the stream running with
        # silence until the device is unmuted; the device clock paces it through the pipe.
        threading.Thread(target=self._feed, args=(run, dsp.stdin, hardware), daemon=True).start()
        if hardware:
            worker.open_muted_device(lease, run.generation, observed=False)
        end = time.monotonic() + STARTUP_WINDOW
        while time.monotonic() < end:
            if dsp.poll() is not None:
                raise RuntimeError('measurement_child_exited')
            time.sleep(.02)
        with worker.children_lock:
            if worker.stop_generation != run.generation or not worker.network_valid():
                raise RuntimeError('measurement launch revoked')
            worker.state, worker.reason = 'measuring', 'measurement_running'
            run.deadline = time.monotonic() + run.seconds + DEADLINE_GRACE
            run.running = True
            run.go.set()

    def _feed(self, run, pipe, prefeed):
        """Daemon thread: write the stimulus, then close the pipe, which ends CamillaDSP."""
        try:
            block = stimulus.silence(1024)
            while not run.go.is_set():
                if run.stop.is_set():
                    return
                if prefeed:
                    pipe.write(block)
                else:
                    run.go.wait(.02)

            def chunks():
                yield stimulus.silence(int(round(LEAD_IN_SECONDS * stimulus.RATE)))
                yield from stimulus.render(run.program)
                yield stimulus.silence(int(round(TAIL_SECONDS * stimulus.RATE)))
            for chunk in chunks():
                if run.stop.is_set():
                    return
                pipe.write(chunk)
            pipe.flush()
            run.fed = True
        except (OSError, ValueError):
            pass  # the child is gone (halt) or the pipe was closed
        finally:
            try:
                pipe.close()
            except (OSError, ValueError):
                pass

    def guard(self, now):
        """Called by the worker's guardian every loop while the state is 'measuring'."""
        worker = self.worker
        with worker.children_lock:
            state, generation = worker.state, worker.stop_generation
        run = self.active
        if state != 'measuring':
            return  # halted since the guardian looked
        if run is None or not run.running or run.generation != generation:
            worker.halt('measurement_state_lost', generation=generation)
            return
        exited = [child for child in list(worker.children) if child.poll() is not None]
        if exited:
            # Complete only when everything was written and the DSP ended by itself, cleanly.
            complete = run.fed and all(child.returncode == 0 for child in exited)
            worker.halt('measurement_complete' if complete else 'measurement_child_exited',
                        generation=run.generation)
        elif now >= run.deadline:
            worker.halt('measurement_deadline', generation=run.generation)

    def finished(self, reason, generation):
        """Called by Worker.halt after the owned children are gone. ``generation`` is the
        stop generation that halt created: a run admitted at or after it is not its to end."""
        with self.lock:
            run = self.active
            if run is None or run.generation >= generation:
                return
            self.active = None
            run.stop.set()
            state = ('complete' if reason == 'measurement_complete' else
                     'aborted' if reason in ABORT_REASONS else 'failed')
            self.last = {'state': state, 'run_id': run.id, 'reason': reason, 'clipped': run.clipped}
            self.last_end = time.monotonic()
        self._audit('measure_end', run, outcome=state, reason=reason, clipped=run.clipped)

    def _audit(self, op, run, **extra):
        """One JSON line at the start and one at the end of every run. Never blocks the action."""
        from .audio_config import AUDIT_NAME
        try:
            line = json.dumps({'op': op, 'run_id': run.id, 'program_sha256': run.sha256, 'nonce': run.nonce,
                               'cap_dbfs': run.cap, 'revision': run.revision, 'correction': run.correction,
                               'mode': self.worker.mode, 'time': self.clock(), **extra}, allow_nan=False)
            descriptor = os.open(self.worker.evidence / AUDIT_NAME, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(descriptor, line.encode() + b'\n')
            finally:
                os.close(descriptor)
        except (OSError, ValueError, TypeError):
            pass
