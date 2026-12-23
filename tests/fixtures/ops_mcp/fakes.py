"""Synthetic fakes for the ops MCP tests: no systemd, Docker, Music Assistant or CamillaDSP access."""
import copy
import json
import os
import tempfile
from pathlib import Path

from garage_audio import audio_config, audio_tuning
from garage_audio import measurement_stimulus as stimulus
from garage_audio.control_bridge import ControlBridge
from garage_audio.ops_mcp.clients import Clients
from garage_audio.ops_mcp.config import DEFAULT, Config, _merge
from garage_audio.ops_mcp.context import Context
from garage_audio.ops_mcp.errors import OpsError

READ_ONLY = {'allow_write': False, 'allow_playback': False, 'allow_measure': False}
TOKEN = 'synthetic-test-token-' + 'x' * 32


class Clock:
    """Monotonically increasing fake wall clock (1 ms per call) so ids sort chronologically."""

    def __init__(self, start=1_800_000_000.0):
        self.now = start

    def __call__(self):
        self.now += 0.001
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeSystem:
    def __init__(self, active='active', sub='running', action_exit=0):
        self.active, self.sub, self.action_exit = active, sub, action_exit
        self.actions = []
        self.log_lines = ['2026-11-22T10:00:00 owner started', '2026-11-22T10:00:01 ERROR guard failed',
                          '2026-11-22T10:00:02 ok']
        self.container_list = [{'name': 'ma', 'status': 'running', 'running': True, 'health': 'healthy'},
                               {'name': 'squeezelite', 'status': 'running', 'running': True, 'health': None}]
        self.log_calls = []

    def unit_state(self, unit=None):
        return {'unit': unit or 'garage-audio-network.service', 'ActiveState': self.active, 'SubState': self.sub,
                'NRestarts': '0'}

    def unit_action(self, action):
        self.actions.append(action)
        return {'command': ['systemctl', action, '--no-block', 'garage-audio-network.service'],
                'exit_status': self.action_exit, 'stderr': []}

    def containers(self):
        return copy.deepcopy(self.container_list)

    def unit_logs(self, unit, lines, since=None):
        self.log_calls.append(('unit', unit, lines, since))
        return self.log_lines[-lines:]

    def container_logs(self, name, lines, since=None):
        self.log_calls.append(('container', name, lines, since))
        return self.log_lines[-lines:]


class FakeMA:
    def __init__(self, reachable=True):
        self.reachable = reachable
        self.calls = []
        self.players = [
            {'player_id': 'player-a', 'display_name': 'Garage', 'state': 'idle', 'volume_level': 20,
             'available': True, 'current_media': {'uri': 'library://track/1', 'title': 'Song', 'secret': 'x'},
             'unexpected': 'dropped'},
            {'player_id': 'player-b', 'display_name': 'Bench', 'state': 'playing', 'volume_level': 30}]

    def info(self):
        if not self.reachable:
            raise OpsError('ma_unreachable', 'Music Assistant is not reachable at the configured URL')
        return {'server_version': '2.5.0', 'schema_version': 27}

    def call(self, command, args=None):
        self.calls.append((command, args))
        if not self.reachable:
            raise OpsError('ma_unreachable', 'Music Assistant is not reachable at the configured URL')
        if command == 'players/all':
            return copy.deepcopy(self.players)
        if command == 'player_queues/all':
            return [{'queue_id': 'player-a', 'display_name': 'Garage', 'state': 'idle', 'items': 2,
                     'current_index': 0, 'current_item': {'media_item': {'uri': 'library://track/1', 'name': 'Song'}}}]
        if command == 'player_queues/items':
            return [{'queue_item_id': 'q1', 'name': 'Song', 'duration': 200,
                     'media_item': {'uri': 'library://track/1', 'name': 'Song',
                                    'artists': [{'name': 'Artist', 'uri': 'x'}]}}]
        if command == 'music/search':
            return {'tracks': [{'uri': 'library://track/1', 'name': 'Song', 'item_id': '1', 'provider': 'library',
                                'media_type': 'track'}], 'albums': [], 'unrelated': 'scalar'}
        return None


def base_config():
    """A valid CamillaDSP v2/v3-style config with two mains and a sub on outputs 0, 1, 2."""
    return {
        'title': 'synthetic', 'devices': {'samplerate': 48000, 'capture': {'channels': 2},
                                          'playback': {'channels': 4}},
        'filters': {'sub_lowpass': {'type': 'Biquad', 'parameters': {'type': 'Lowpass', 'freq': 80, 'q': 0.707}},
                    'peq_left_1': {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 120, 'q': 2.0,
                                                                     'gain': -3.0}},
                    'not_peq': {'type': 'Gain', 'parameters': {'gain': -1.0}}},
        'mixers': {'to4': {'channels': {'in': 2, 'out': 4}, 'mapping': [
            {'dest': 0, 'sources': [{'channel': 0, 'gain': 0}]},
            {'dest': 1, 'sources': [{'channel': 1, 'gain': 0}]},
            {'dest': 2, 'sources': [{'channel': 0, 'gain': -6}, {'channel': 1, 'gain': -6}]}]}},
        'pipeline': [{'type': 'Mixer', 'name': 'to4'},
                     {'type': 'Filter', 'channels': [0], 'names': ['peq_left_1']},
                     {'type': 'Filter', 'channels': [2], 'names': ['sub_lowpass']}],
    }


class FakeCamilla:
    def __init__(self, config=None, validate='ok', reachable=True):
        self.config = copy.deepcopy(config if config is not None else base_config())
        self.validate = validate  # 'ok' | 'unsupported' | 'reject'
        self.reachable = reachable
        self.volume, self.mute = -20.0, False
        self.events = []
        self.fail_set = False

    def _up(self):
        if not self.reachable:
            raise OpsError('camilladsp_unreachable', 'CamillaDSP websocket is not reachable at the configured address')

    def get_config(self):
        self._up()
        self.events.append('get_config')
        return copy.deepcopy(self.config)

    def validate_config(self, config):
        self._up()
        self.events.append('validate')
        json.dumps(config)
        if self.validate == 'unsupported':
            raise OpsError('camilladsp_unsupported', 'CamillaDSP does not support ValidateConfigJson')
        if self.validate == 'reject':
            raise OpsError('camilladsp_rejected', 'CamillaDSP rejected ValidateConfigJson: Error', reason='bad')

    def set_config(self, config):
        self._up()
        self.events.append('set_config')
        if self.fail_set:
            raise OpsError('camilladsp_rejected', 'CamillaDSP rejected SetConfigJson: Error')
        self.config = copy.deepcopy(json.loads(json.dumps(config)))

    def get_volume(self):
        self._up()
        return self.volume

    def set_volume(self, value):
        self._up()
        self.events.append(('set_volume', value))
        self.volume = value

    def get_mute(self):
        self._up()
        return self.mute

    def set_mute(self, value):
        self._up()
        self.events.append(('set_mute', value))
        self.mute = value

    def get_signal_levels(self):
        self._up()
        return {'playback_rms': [-30.0, -31.0, -28.0, -100.0], 'playback_peak': [-12.0, -13.0, -10.0, -100.0]}

    def get_peaks_since_start(self):
        self._up()
        return {'playback': [-3.0, -3.5, -2.0, -100.0]}

    def get_clipped_samples(self):
        self._up()
        return 0

    def get_state(self):
        self._up()
        return 'Running'

    def get_processing_load(self):
        self._up()
        return 7.5


WORKER_CONFIGURATION = {'layout': 'powered-sub-2.1', 'left': 3, 'right': 4, 'sub': 5,
                        'crossover_hz': 80, 'headroom_db': -6}


class FakeWorker:
    """The device worker as the ops server sees it through the dashboard: ``call(operation, args)``.

    Keeps the worker's rules that matter to the ops server (real ``audio_config.validate_spec`` and
    ``measurement_stimulus.validate_program``; policy switch, per-proposal approval, trial, one
    measurement at a time) and refuses with the reason codes of ``audio_public.REJECTION_REASONS``.
    A "human approval" is ``approve(worker_proposal_id)`` / ``measure_grant = True``; the ``*_direct``
    operations need none and are refused only by an owner policy file (``policy_status``, switches).
    """

    def __init__(self, mode='hardware', configuration=None):
        self.mode = mode
        self.reachable = True
        self.state, self.readiness, self.device_mode = 'off', 'waiting_for_play', mode
        self.revision = 1
        self.configuration = copy.deepcopy(configuration or WORKER_CONFIGURATION)
        self.previous = self.proposal_id = self.trial = None
        self.proposals = {}
        self.hardware_apply, self.policy_status = True, 'present'
        self.approved = set()
        self.measurement, self.measure_grant, self.measure_cap = True, True, -12.0
        self.outcome = ('complete', 'measurement_complete', False)   # (state, reason, clipped) of the next run
        self.polls_running = 1          # status polls answered 'running' before the run ends
        self.interval_refusals = 0      # refuse this many starts with measurement_interval first
        self.run = None
        self.last = {'state': 'idle', 'run_id': None, 'reason': None, 'clipped': False}
        self.programs, self.bypass, self.calls = [], [], []
        self.runs = 0
        self.asked = []
        self.agent_reply = {'ok': True, 'error': None, 'result': {'session_id': 'a' * 32, 'reply': 'Done.'}}
        self.tweeter_floor = None       # the optional tweeter floor of the owner's protection policy
        self.profiles = {}              # saved dashboard profiles by id
        self.identified = []            # (role, level) of every speaker_identify
        self.dashboard = None           # see use_dashboard

    def approve(self, proposal_id):
        self.approved.add(proposal_id)

    def _refuse(self, operation, reason):
        raise OpsError('worker_rejected', f'the device worker refused {operation} ({reason})',
                       operation=operation, reason=reason)

    def use_dashboard(self, state_dir):
        """Answer the dashboard's own tools too, with its real code (snapshots are kept in ``state_dir``)."""
        os.chmod(state_dir, 0o700)
        self.dashboard = ControlBridge(self._operation, environ={}, audit_path=Path(state_dir) / 'control-audit.jsonl')
        return self

    def _operation(self, operation, args):
        """``Application.execute`` for the worker operations and the saved profiles."""
        if operation == 'profiles.list':
            return {'ok': True, 'result': list(self.profiles.values()), 'error': None}
        if operation == 'profiles.get':
            found = self.profiles.get(args['id'])
            return {'ok': found is not None, 'result': found, 'error': None if found else {
                'code': 'not_found', 'message': 'Record not found', 'requirements': []}}
        try:
            return {'ok': True, 'result': self.call(operation, args), 'error': None}
        except OpsError as error:
            rejected = error.code == 'worker_rejected'
            return {'ok': False, 'result': None, 'error': {
                'code': 'audio_operation_rejected' if rejected else 'audio_unavailable', 'message': 'refused',
                'requirements': [], **({'reason': error.details['reason']} if rejected else {})}}

    def _get(self):
        pending = [{'proposal_id': i, 'diff': r['diff']} for i, r in self.proposals.items()
                   if r['validated'] and r['base_revision'] == self.revision]
        return copy.deepcopy({
            'revision': self.revision, 'configuration': self.configuration, 'previous': self.previous,
            'proposal_id': self.proposal_id, 'configuration_readback_available': True,
            'hardware_apply_available': self.mode == 'hardware' and self.hardware_apply,
            'tuning_policy_status': self.policy_status if self.mode == 'hardware' else 'not_applicable',
            'approval_requirement': 'root-held-record' if self.mode == 'hardware' else 'none-file-only',
            'measurement_available': self.mode == 'hardware' and self.measurement,
            'protection': {'limiter_db': -1.0, 'soft_clip': False, 'mains_highpass_hz': None, 'sub_highpass_hz': 20.0,
                           **({} if self.tweeter_floor is None else {'tweeter_highpass_hz': self.tweeter_floor})},
            'trial': self.trial, 'pending': pending[-4:]})

    def _revert(self):
        self.configuration, self.previous, self.proposal_id, self.trial = self.previous, None, None, None
        self.revision += 1

    def expire_trial(self):
        """What the worker's dead-man does when nobody confirmed."""
        if self.trial is not None:
            self._revert()

    def envelope(self, operation, args=None, timeout=None):
        """The dashboard's own reply: the on-platform agent, saved profiles and the dashboard's tools."""
        if operation == 'agent_ask':
            assert timeout > 60, timeout
            self.asked.append(args)
            return copy.deepcopy(self.agent_reply)
        if operation.startswith('profiles.'):
            return copy.deepcopy(self._operation(operation, args))
        assert self.dashboard is not None and timeout >= 60, (operation, timeout)
        return self.dashboard.call(operation, args)

    def call(self, operation, args=None):
        args = args or {}
        self.calls.append(operation)
        if not self.reachable:
            raise OpsError('worker_unavailable', 'the device worker could not be reached through the dashboard',
                           cause='audio_unavailable', operation=operation)
        if operation == 'audio.status':
            return {'state': self.state, 'readiness': self.readiness, 'device_mode': self.device_mode,
                    'device_open': self.state != 'off', 'physical_verified': False}
        if operation == 'audio.config.get':
            return self._get()
        if operation == 'audio.config.propose':
            try:
                spec = audio_config.validate_spec(args['configuration'])
            except ValueError:
                self._refuse(operation, 'invalid_arguments')
            diff = {k: {'before': self.configuration.get(k), 'after': spec.get(k)}
                    for k in sorted(set(spec) | set(self.configuration)) if spec.get(k) != self.configuration.get(k)}
            identity = audio_config.digest({'base_revision': self.revision, 'configuration': spec})
            self.proposals.setdefault(identity, {'configuration': spec, 'validated': False,
                                                 'base_revision': self.revision, 'diff': diff})
            return {'proposal_id': identity, 'base_revision': self.revision, 'configuration': spec, 'diff': diff,
                    'validated': self.proposals[identity]['validated']}
        if operation in ('audio.config.validate', 'audio.config.apply', 'audio.config.apply_direct'):
            direct = operation == 'audio.config.apply_direct'
            record = self.proposals.get(args['proposal_id'])
            if record is None:
                self._refuse(operation, 'unknown_proposal')
            if record['base_revision'] != self.revision:
                self._refuse(operation, 'stale_proposal')
            if operation == 'audio.config.validate':
                record['validated'] = True
                return self._get()
            if self.mode == 'hardware':
                if self.policy_status == 'invalid':
                    self._refuse(operation, 'tuning_policy_invalid')
                if not self.hardware_apply and not (direct and self.policy_status == 'absent'):
                    self._refuse(operation, 'hardware_apply_disabled')
            if not record['validated']:
                self._refuse(operation, 'not_validated')
            if self.trial is not None:
                self._refuse(operation, 'trial_pending')
            if self.mode == 'hardware' and not direct:
                if args['proposal_id'] not in self.approved:
                    self._refuse(operation, 'approval_required')
                self.approved.discard(args['proposal_id'])   # an approval is used once
                self.trial = {'proposal_id': args['proposal_id'], 'seconds_remaining': 600.0}
            self.previous, self.configuration = self.configuration, copy.deepcopy(record['configuration'])
            self.proposal_id = args['proposal_id']
            self.revision += 1
            return self._get()
        if operation == 'audio.config.confirm':
            if self.trial is None or self.trial['proposal_id'] != args['proposal_id']:
                self._refuse(operation, 'no_trial_pending')
            self.trial = None
            return self._get()
        if operation == 'audio.config.revert':
            if self.previous is None or args['proposal_id'] != self.proposal_id:
                self._refuse(operation, 'nothing_to_revert')
            self._revert()
            return self._get()
        if operation == 'audio.measure.status':
            if self.run is not None:
                if self.run['polls'] > 0:
                    self.run['polls'] -= 1
                    return {'state': 'running', 'run_id': self.run['run_id'], 'reason': 'measurement_running',
                            'clipped': False}
                state, reason, clipped = self.outcome
                self._end(state, reason, clipped)
            return dict(self.last)
        if operation == 'audio.measure.abort':
            if self.run is not None:
                self._end('aborted', 'measurement_aborted', False)
            return dict(self.last)
        if operation == 'audio.measure.identify_direct':
            if not self.measurement and self.policy_status != 'absent':
                self._refuse(operation, 'measurement_disabled')
            if args['level_dbfs'] > min(-20.0, self.measure_cap):
                self._refuse(operation, 'level_above_cap')
            if args['role'] not in audio_config.output_roles(self.configuration):
                self._refuse(operation, 'role_not_routed')
            if self.state == 'playing':
                self._refuse(operation, 'playback_active')
            self.identified.append((args['role'], args['level_dbfs']))
            return {'run_id': f'{len(self.identified):032x}', 'seconds': 3.5, 'config_revision': self.revision}
        if operation in ('audio.measure.start', 'audio.measure.start_direct'):
            direct = operation == 'audio.measure.start_direct'
            if self.mode == 'hardware' and not self.measurement and not (direct and self.policy_status == 'absent'):
                self._refuse(operation, 'measurement_disabled')
            if self.mode == 'hardware' and not direct and not self.measure_grant:
                self._refuse(operation, 'approval_required')
            try:
                program = stimulus.validate_program(args['program'], self.measure_cap)
            except ValueError as error:
                self._refuse(operation, 'level_above_cap' if 'above the allowed' in str(error)
                             else 'invalid_arguments')
            if self.run is not None:
                self._refuse(operation, 'measurement_running')
            if self.state == 'playing':
                self._refuse(operation, 'playback_active')
            if self.state != 'off':
                self._refuse(operation, 'playback_paused')
            if self.interval_refusals > 0:
                self.interval_refusals -= 1
                self._refuse(operation, 'measurement_interval')
            if self.configuration['sub'] is None and stimulus.uses_sub(program):
                self._refuse(operation, 'no_sub_routed')
            self.runs += 1
            self.programs.append(program)
            self.bypass.append(args['bypass_correction'])
            correction = ('none' if not any((self.configuration.get('correction') or {}).values())
                          else 'bypassed' if args['bypass_correction'] else 'active')
            self.run = {'run_id': f'{self.runs:032x}', 'polls': self.polls_running}
            self.state = 'measuring'
            return {'run_id': self.run['run_id'], 'seconds': round(0.75 + stimulus.program_seconds(program), 3),
                    'config_revision': self.revision, 'correction': correction,
                    'program_sha256': stimulus.program_sha256(program)}
        raise AssertionError(f'unexpected worker operation {operation}')

    def _end(self, state, reason, clipped):
        self.last = {'state': state, 'run_id': self.run['run_id'], 'reason': reason, 'clipped': clipped}
        self.run, self.state = None, 'off'


class Harness:
    """Temporary state dir + status root, config from a dict, fakes wired into a Context.

    The configuration is the shipped default: changes apply directly. Pass ``overrides=READ_ONLY``
    for a server with every switch off. ``approvals`` switches ``require_approval`` on and lists the
    human approval records present at the start (legacy mode then needs ``measure`` for audible
    measurement and ``dsp`` for DSP writes); pass ``()`` for none.
    ``worker`` (a FakeWorker) switches the configuration to worker mode.
    """

    def __init__(self, testcase, overrides=None, system=None, ma=None, camilla=None, worker=None,
                 approvals=None):
        temp = tempfile.TemporaryDirectory()
        testcase.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state_dir = self.root / 'state'
        self.status_root = self.root / 'status'
        self.status_root.mkdir()
        self.approvals_dir = self.root / 'approvals'
        self.approvals_dir.mkdir()
        os.chmod(self.approvals_dir, 0o755)
        data = {'state_dir': str(self.state_dir), 'approvals_dir': str(self.approvals_dir),
                'supervisor': {'status_root': str(self.status_root), 'min_action_interval_seconds': 120},
                'camilladsp': {'channels': {'left': 0, 'right': 1, 'sub': 2}}}
        if worker is not None:
            data['worker'] = {'url': 'http://127.0.0.1:8098', 'token_file': str(self.root / 'dashboard-token')}
        if approvals is not None:
            data['require_approval'] = True
        for key, value in (overrides or {}).items():
            if isinstance(value, dict) and isinstance(data.get(key), dict):
                data[key] = {**data[key], **value}
            else:
                data[key] = value
        self.config = Config(_merge(DEFAULT, data))
        self.system = system or FakeSystem()
        self.ma = ma or FakeMA()
        self.camilla = camilla or FakeCamilla()
        self.worker = worker
        self.clock = Clock()
        self.ctx = Context(self.config, Clients(system=self.system, ma=self.ma, camilla=self.camilla,
                                                worker=worker), self.clock)
        # The records are root-owned on a real host; tests own their temporary directory.
        self.ctx.approvals_owner_uid = os.getuid()
        for action in approvals or ():
            self.approve(action)

    def approve(self, action, minutes=20, now=None, **fields):
        """Write a human approval record, as scripts/approve-audio-change would."""
        if action == 'measure':
            fields.setdefault('max_level_dbfs', audio_tuning.MEASUREMENT_HARD_CAP_DBFS)
        record = audio_tuning.new_record(action, minutes, now=now, **fields)
        audio_tuning.write_record(self.approvals_dir, record, owner_uid=os.getuid())
        return record

    def revoke(self):
        for path in self.approvals_dir.iterdir():
            path.unlink()

    def recovery_state(self, state, **extra):
        (self.status_root / 'recovery-state.json').write_text(json.dumps({'schema': 1, 'state': state, **extra}))


def write_private(path, text, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, 'w') as handle:
        handle.write(text)
    os.chmod(path, mode)
    return str(path)


def rew_export(points, header=True):
    lines = ['* Measurement data measured by REW (synthetic)', '* Freq(Hz) SPL(dB) Phase(degrees)'] if header else []
    lines += [f'{f:.3f} {db:.3f} 0.0' for f, db in points]
    return '\n'.join(lines) + '\n'


def synthetic_response(peaks=(), dips=(), f_lo=15.0, f_hi=20000.0, per_octave=48, level=75.0):
    """Log-spaced response: flat ``level`` plus Gaussian (in octaves) peaks/dips of (freq, dB, width_oct)."""
    import math
    count = int(math.log2(f_hi / f_lo) * per_octave) + 1
    out = []
    for i in range(count):
        f = f_lo * 2 ** (i / per_octave)
        db = level
        for f0, height, width in list(peaks) + [(f0, -depth, w) for f0, depth, w in dips]:
            db += height * math.exp(-0.5 * (math.log2(f / f0) / width) ** 2)
        out.append((f, db))
    return out


def crossover_filtered(points, highpass_hz=None, lowpass_hz=None):
    """``points`` through an ideal 4th-order Linkwitz-Riley high-pass and/or low-pass (-6 dB at the corner)."""
    import math
    out = []
    for f, db in points:
        if highpass_hz:
            db -= 20.0 * math.log10(1.0 + (highpass_hz / f) ** 4)
        if lowpass_hz:
            db -= 20.0 * math.log10(1.0 + (f / lowpass_hz) ** 4)
        out.append((f, db))
    return out


def highpassed_main(peaks=(), dips=(), corner_hz=80.0, f_lo=20.0, f_hi=20000.0):
    """A flat main speaker behind an LR4 high-pass (what a 2.1 crossover leaves), plus optional modes."""
    return crossover_filtered(synthetic_response(peaks=peaks, dips=dips, f_lo=f_lo, f_hi=f_hi), highpass_hz=corner_hz)


def lowpassed_sub(peaks=(), dips=(), corner_hz=80.0, f_lo=20.0, f_hi=200.0):
    """A flat subwoofer behind an LR4 low-pass, plus optional modes."""
    return crossover_filtered(synthetic_response(peaks=peaks, dips=dips, f_lo=f_lo, f_hi=f_hi), lowpass_hz=corner_hz)
