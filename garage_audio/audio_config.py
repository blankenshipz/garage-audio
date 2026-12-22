"""Worker-owned declarative configuration. No paths or device bindings from clients.

FILE acceptance is software-only. Hardware apply needs three things the worker checks
itself on every apply: the root-owned tuning policy switch (audio_tuning.load_tuning), a
root-written one-use approval record for the exact proposal id (audio_tuning.Approvals),
and a confirmation inside the policy's dead-man window, else the worker reverts.

``audio.config.apply_direct`` (owner decision: the agent may just make changes) needs neither
the record nor the confirmation. It passes every other gate: a validated, current proposal
inside the cut-only limits, the device policy's outputs and the protection limiter. A policy
file that is unusable, or that explicitly says ``hardware_apply: false``, still refuses it.

Every compiled graph is cut-only (EQ_LIMITS, no positive gain anywhere) and ends in the
protection limiter on every routed output; audio_device.hardware_graph refuses one that
does not.
"""
import copy
import hashlib
import json
import math
import os
import subprocess
import threading
import time
from pathlib import Path

COMPILER = 'layout-cut-peq-v3'
DEFAULT = {'layout': 'stereo', 'left': 3, 'right': 4, 'sub': None,
           'crossover_hz': 80, 'headroom_db': -6}
# The single source of the correction limits: EQ_SPEC (schema) and validate_spec are both
# derived from it. The gain maximum is exactly 0, so no boost can be expressed.
EQ_LIMITS = {'max_filters': 6, 'gain': (-12, 0), 'q': (.5, 10), 'freq': (20, 1000), 'sub_freq_max': 300}
CROSSOVER_LIMITS = {'mains_highpass_hz': (40, 160), 'sub_lowpass_hz': (40, 200)}
ALIGNMENT_LIMITS = {'trim_db': (-24, 0), 'delay_ms': (0, 20)}
# Used when no root-owned tuning policy applies (FILE mode, offline compiles): the same
# values audio_tuning.default_tuning() gives for an absent policy file.
DEFAULT_PROTECTION = {'limiter_db': -1.0, 'soft_clip': False,
                      'mains_highpass_hz': None, 'sub_highpass_hz': 20.0}
PROTECTION_LIMITS = {'mains_highpass_hz': (20, 120), 'sub_highpass_hz': (10, 40)}
# Optional top-level keys: absent in existing clients and in accepted v1/v2 state.
OPTIONAL = ('correction', 'crossover', 'sub_alignment', 'mains_delay_ms')
MAX_PROPOSALS = 64
MAX_PENDING = 4  # validated proposals listed by audio.config.get (bounded reply)
MAX_TRIAL_SECONDS = 3600  # audio_tuning.CONFIRM_SECONDS upper bound; clamps a saved trial
TRIAL_KEYS = frozenset({'proposal_id', 'nonce', 'expires_unix'})
AUDIT_NAME = 'tuning-audit.jsonl'
APPROVAL_REQUIREMENT = {'file': 'none-file-only', 'hardware': 'root-held-record'}


def _range(limits):
    return {'type': 'number', 'minimum': limits[0], 'maximum': limits[1]}


SPEC = {'type': 'object', 'additionalProperties': False, 'required': list(DEFAULT),
        'properties': {'layout': {'enum': ['stereo', 'powered-sub-2.1']},
                       **{k: {'type': 'integer', 'minimum': 1, 'maximum': 12} for k in ('left', 'right')},
                       'sub': {'anyOf': [{'type': 'null'}, {'type': 'integer', 'minimum': 1, 'maximum': 12}]},
                       'crossover_hz': {'type': 'number', 'minimum': 40, 'maximum': 160},
                        'headroom_db': {'type': 'number', 'minimum': -60, 'maximum': -6}}}
EQ_SPEC = {'type': 'object', 'additionalProperties': False, 'required': ['freq', 'q', 'gain'],
           'properties': {key: _range(EQ_LIMITS[key]) for key in ('freq', 'q', 'gain')}}
# Optional for compatibility with existing routing clients and accepted v1 state.
# This is an electrical filter declaration, never measured-source provenance.
SPEC['properties']['correction'] = {'type': 'object', 'additionalProperties': False,
    'required': ['left', 'right', 'sub'], 'properties': {
        channel: {'type': 'array', 'maxItems': EQ_LIMITS['max_filters'], 'items': copy.deepcopy(EQ_SPEC)}
        for channel in ('left', 'right', 'sub')}}
SPEC['properties']['correction']['properties']['sub']['items']['properties']['freq']['maximum'] = EQ_LIMITS['sub_freq_max']
# Split crossover (LR4 each side). Absent: both corners equal crossover_hz.
SPEC['properties']['crossover'] = {'type': 'object', 'additionalProperties': False,
    'required': list(CROSSOVER_LIMITS), 'properties': {k: _range(v) for k, v in CROSSOVER_LIMITS.items()}}
# Sub level/time/polarity alignment and a mains delay; only with a routed sub. Cut-only trim.
SPEC['properties']['sub_alignment'] = {'type': 'object', 'additionalProperties': False,
    'required': ['trim_db', 'delay_ms', 'invert'], 'properties': {
        **{k: _range(v) for k, v in ALIGNMENT_LIMITS.items()}, 'invert': {'type': 'boolean'}}}
SPEC['properties']['mains_delay_ms'] = _range(ALIGNMENT_LIMITS['delay_ms'])
IDENTITY = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
SCHEMAS = {'audio.config.get': ([], []), 'audio.config.propose': (['configuration'], []),
           **{f'audio.config.{op}': (['proposal_id'], [])
              for op in ('validate', 'apply', 'rollback', 'confirm', 'revert')}}
OPERATION_SCHEMAS = {op: {'type': 'object', 'additionalProperties': False,
    'required': fields[0], 'properties': {k: SPEC if k == 'configuration' else IDENTITY for k in fields[0]}}
    for op, fields in SCHEMAS.items()}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _finite(value, limits):
    return type(value) in (int, float) and math.isfinite(value) and limits[0] <= value <= limits[1]


def validate_spec(spec):
    if not isinstance(spec, dict) or set(spec) - set(OPTIONAL) != set(DEFAULT): raise ValueError('exact configuration fields required')
    if spec['layout'] not in ('stereo', 'powered-sub-2.1'): raise ValueError('unknown layout')
    for key in ('left', 'right'):
        if type(spec[key]) is not int or not 1 <= spec[key] <= 12: raise ValueError('invalid output')
    if spec['sub'] is not None and (type(spec['sub']) is not int or not 1 <= spec['sub'] <= 12): raise ValueError('invalid sub output')
    for key, lo, hi in [('crossover_hz', 40, 160), ('headroom_db', -60, -6)]:
        if not _finite(spec[key], (lo, hi)): raise ValueError('invalid filter or level')
    outputs = [spec['left'], spec['right']]
    if spec['layout'] == 'powered-sub-2.1':
        if spec['sub'] is None: raise ValueError('explicit powered sub output required')
        outputs.append(spec['sub'])
    elif spec['sub'] is not None: raise ValueError('stereo has no sub output')
    if len(set(outputs)) != len(outputs): raise ValueError('output routes must be unique')
    if 'correction' in spec:
        correction = spec['correction']
        if not isinstance(correction, dict) or set(correction) != {'left', 'right', 'sub'}:
            raise ValueError('exact correction channels required')
        for channel, filters in correction.items():
            if not isinstance(filters, list) or len(filters) > EQ_LIMITS['max_filters']:
                raise ValueError(f'maximum {EQ_LIMITS["max_filters"]} cut filters per channel')
            if channel == 'sub' and spec['sub'] is None and filters: raise ValueError('sub correction requires routed sub')
            limits = dict(EQ_LIMITS, freq=(EQ_LIMITS['freq'][0], EQ_LIMITS['sub_freq_max'])) if channel == 'sub' else EQ_LIMITS
            for eq in filters:
                if not isinstance(eq, dict) or set(eq) != {'freq', 'q', 'gain'}: raise ValueError('exact PEQ fields required')
                if not all(_finite(eq[key], limits[key]) for key in ('freq', 'q', 'gain')):
                    raise ValueError('invalid cut-only correction')
    if any(key in spec for key in ('crossover', 'sub_alignment', 'mains_delay_ms')) and spec['sub'] is None:
        raise ValueError('crossover and alignment require a routed sub')
    if 'crossover' in spec:
        crossover = spec['crossover']
        if not isinstance(crossover, dict) or set(crossover) != set(CROSSOVER_LIMITS) \
                or not all(_finite(crossover[key], limits) for key, limits in CROSSOVER_LIMITS.items()):
            raise ValueError('invalid crossover')
    if 'sub_alignment' in spec:
        alignment = spec['sub_alignment']
        if not isinstance(alignment, dict) or set(alignment) != {'trim_db', 'delay_ms', 'invert'} \
                or type(alignment['invert']) is not bool \
                or not all(_finite(alignment[key], limits) for key, limits in ALIGNMENT_LIMITS.items()):
            raise ValueError('invalid sub alignment')
    if 'mains_delay_ms' in spec and not _finite(spec['mains_delay_ms'], ALIGNMENT_LIMITS['delay_ms']):
        raise ValueError('invalid mains delay')
    return copy.deepcopy(spec)


def validate_protection(protection):
    """Exact protection settings (the tuning policy's ``protection`` object). No "off" for the limiter."""
    from .audio_device import LIMITER_DB
    if not isinstance(protection, dict) or set(protection) != set(DEFAULT_PROTECTION):
        raise ValueError('exact protection fields required')
    if not _finite(protection['limiter_db'], LIMITER_DB) or type(protection['soft_clip']) is not bool:
        raise ValueError('invalid limiter protection')
    for key, limits in PROTECTION_LIMITS.items():
        if protection[key] is not None and not _finite(protection[key], limits):
            raise ValueError('invalid protective high-pass')
    return dict(protection)


def default_configuration(outputs):
    """Before any approved apply, the root-owned device policy selects the layout."""
    if outputs == [3, 4, 5]:
        return dict(DEFAULT, layout='powered-sub-2.1', sub=5)
    return copy.deepcopy(DEFAULT)


def compile_graph(spec, output, protection=DEFAULT_PROTECTION):
    """Pipeline per output: headroom, route, crossover, protection high-pass, alignment,
    cut-only correction, then the protection limiter as the last step on every routed output."""
    from .audio_container import line_graph
    from .audio_device import with_limiter
    spec = validate_spec(spec)
    protection = validate_protection(protection)
    graph = line_graph(output)
    filters, pipeline = graph['filters'], graph['pipeline']
    graph['title'] = 'Garage declarative ' + spec['layout']
    filters['headroom']['parameters']['gain'] = spec['headroom_db']
    mapping = [{'dest': spec[k]-1, 'sources': [{'channel': i, 'gain': 0}]} for i, k in enumerate(('left', 'right'))]
    if spec['sub'] is not None:
        mapping.append({'dest': spec['sub']-1, 'sources': [{'channel': i, 'gain': -6.020599913279624} for i in (0, 1)]})
    graph['mixers']['route']['mapping'] = mapping
    mains = [spec['left']-1, spec['right']-1]
    sub = None if spec['sub'] is None else spec['sub']-1

    def biquad(kind, freq):
        return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': math.sqrt(.5)}}

    def step(channels, names):
        pipeline.append({'type': 'Filter', 'channels': channels, 'names': names})

    if sub is not None:
        crossover = spec.get('crossover', {})
        filters['hp'] = biquad('Highpass', crossover.get('mains_highpass_hz', spec['crossover_hz']))
        filters['lp'] = biquad('Lowpass', crossover.get('sub_lowpass_hz', spec['crossover_hz']))
        step(mains, ['hp', 'hp'])  # LR4: two cascaded Q 0.7071 sections
        step([sub], ['lp', 'lp'])
    if protection['mains_highpass_hz'] is not None:
        filters['protect_main_hp'] = biquad('Highpass', protection['mains_highpass_hz'])
        step(mains, ['protect_main_hp'])
    if sub is not None and protection['sub_highpass_hz'] is not None:
        filters['protect_sub_hp'] = biquad('Highpass', protection['sub_highpass_hz'])
        step([sub], ['protect_sub_hp'])
    if 'sub_alignment' in spec:
        alignment, names = spec['sub_alignment'], ['sub_trim']
        filters['sub_trim'] = {'type': 'Gain', 'parameters': {
            'gain': alignment['trim_db'], 'inverted': alignment['invert'], 'scale': 'dB'}}
        if alignment['delay_ms'] > 0:
            filters['sub_delay'] = {'type': 'Delay', 'parameters': {
                'delay': alignment['delay_ms'], 'unit': 'ms', 'subsample': False}}
            names.append('sub_delay')
        step([sub], names)
    if spec.get('mains_delay_ms', 0) > 0:
        filters['mains_delay'] = {'type': 'Delay', 'parameters': {
            'delay': spec['mains_delay_ms'], 'unit': 'ms', 'subsample': False}}
        step(mains, ['mains_delay'])
    for channel, corrections in spec.get('correction', {}).items():
        names = []
        for index, eq in enumerate(corrections):
            name = f'{channel}_correction_{index}'
            filters[name] = {'type': 'Biquad', 'parameters': {'type': 'Peaking', **eq}}
            names.append(name)
        if names: step([spec[channel]-1], names)
    return with_limiter(graph, protection['limiter_db'], protection['soft_clip'])


DIRECT_APPLY = 'audio.config.apply_direct'
# Separate from SCHEMAS: that table is the approval-gated surface other modules enumerate.
DIRECT_SCHEMAS = {DIRECT_APPLY: (['proposal_id'], [])}
DIRECT_OPERATION_SCHEMAS = {DIRECT_APPLY: {'type': 'object', 'additionalProperties': False,
                                           'required': ['proposal_id'], 'properties': {'proposal_id': IDENTITY}}}


class Configurations:
    """Accepted configuration, proposals and (hardware only) the approval-gated trial.

    FILE mode: propose, validate, apply; no approval and no trial.
    Hardware mode: apply additionally needs the root policy switch and a root-written
    approval record for the exact proposal id. The applied configuration is a trial:
    unless ``audio.config.confirm`` arrives inside the policy's ``confirm_seconds`` the
    worker reverts to the previous configuration (``expire_trial``, run by the guardian
    and again at construction, so a restart cannot outlive the window).

    Lock order: worker.command_lock, then self.lock, then worker.children_lock.
    """

    def __init__(self, worker, clock=time.time, monotonic=time.monotonic):
        self.worker = worker
        self.clock, self.monotonic = clock, monotonic  # injectable for tests only
        self.lock = threading.Lock()
        self.path = worker.evidence / 'accepted-configuration.json'
        self.audit_path = worker.evidence / AUDIT_NAME
        self.binding = {'revision': 'file-12-v1' if worker.mode == 'file' else 'hardware-unverified-v1',
                        'kind': worker.mode, 'wiring': 'declared-virtual' if worker.mode == 'file' else 'unverified'}
        default = default_configuration(worker.outputs) if worker.mode == 'hardware' else copy.deepcopy(DEFAULT)
        self.state = {'revision': 0, 'configuration': default, 'previous': None}
        self.trial_deadline = None  # monotonic; set only while a trial is pending
        if self.path.exists():
            saved = json.loads(self.path.read_text())
            validate_spec(saved['configuration'])
            if saved.get('previous') is not None: validate_spec(saved['previous'])
            if saved['binding'] != self.binding: raise ValueError('saved binding changed')
            self.state = saved
        self.proposals = {}
        trial = self.state.get('trial')
        if trial is not None:
            if self.state.get('previous') is None: raise ValueError('saved trial has no previous configuration')
            if worker.mode != 'hardware' or not self._trial_valid(trial):
                # Unreadable trial bookkeeping can never extend a trial: treat it as expired.
                self._expire_at_start()
            else:
                # A wall clock that stepped backwards cannot stretch the window past the cap.
                remaining = min(trial['expires_unix'] - self.clock(), MAX_TRIAL_SECONDS)
                self.trial_deadline = self.monotonic() + remaining
                if remaining <= 0: self._expire_at_start()

    @staticmethod
    def _trial_valid(trial):
        return (isinstance(trial, dict) and set(trial) == TRIAL_KEYS
                and all(type(trial[key]) is str for key in ('proposal_id', 'nonce'))
                and type(trial['expires_unix']) in (int, float) and math.isfinite(trial['expires_unix']))

    def _expire_at_start(self):
        with self.lock:
            try:
                # Nothing is playing yet (the worker is still being constructed): no halt.
                self._revert_locked('expire', 'configuration_trial_expired', halt=False)
            except OSError:
                pass  # reverted in memory; the saved trial is still expired at the next start
        self.worker.reason = 'configuration_trial_expired'

    # Root-owned inputs. Re-read on every use so a fix on the host needs no restart.
    def _policy(self):
        """The tuning policy dict, or None when the file is present but unusable."""
        from .audio_tuning import TUNING_POLICY, load_tuning
        try:
            return load_tuning(getattr(self.worker, 'tuning_policy', TUNING_POLICY),
                               owner_uid=getattr(self.worker, 'tuning_owner_uid', 0))
        except (PermissionError, ValueError, OSError):
            return None

    def _approvals(self):
        from .audio_tuning import APPROVALS, LEDGER_NAME, Approvals
        return Approvals(getattr(self.worker, 'approvals', APPROVALS), ledger=self.worker.evidence / LEDGER_NAME,
                         owner_uid=getattr(self.worker, 'tuning_owner_uid', 0), clock=self.clock)

    def _require_policy_outputs(self, spec):
        outputs = [spec['left'], spec['right']] + ([] if spec['sub'] is None else [spec['sub']])
        if outputs != list(self.worker.outputs):
            raise PermissionError('proposed outputs differ from the root-owned device policy')

    def _audit(self, op, proposal_id, nonce, revision):
        """One JSON line per hardware apply/confirm/revert/expire. Never blocks the action."""
        if self.worker.mode != 'hardware': return
        try:
            line = json.dumps({'op': op, 'proposal_id': proposal_id, 'nonce': nonce,
                               'revision': revision, 'time': self.clock()}, allow_nan=False)
            descriptor = os.open(self.audit_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(descriptor, line.encode() + b'\n')
            finally:
                os.close(descriptor)
        except (OSError, ValueError):
            pass

    def _stage(self, saved):
        temporary = self.path.with_suffix('.next')
        with open(temporary, 'w') as stream:
            os.chmod(temporary, 0o600)
            json.dump(saved, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        return temporary

    def _trial_remaining(self, trial):
        remaining = trial['expires_unix'] - self.clock()
        if self.trial_deadline is not None:
            remaining = min(remaining, self.trial_deadline - self.monotonic())
        return remaining

    def get(self):
        state, mode = self.state, self.worker.mode
        policy = self._policy() if mode == 'hardware' else None
        trial = state.get('trial')
        pending = [{'proposal_id': identity, 'diff': record['proposal']['diff']}
                   for identity, record in self.proposals.items()
                   if record['validated'] and record['proposal']['base_revision'] == state['revision']]
        return copy.deepcopy({**state, 'binding': self.binding, 'compiler_revision': COMPILER,
                'capability_revision': 1, 'desired': state['configuration'],
                'accepted_for_next_play': state['configuration'],
                'loaded': copy.deepcopy(self.worker.loaded_configuration),
                'load_verification': 'owned-process-launched-not-dsp-readback' if self.worker.loaded_configuration else 'not_running',
                'runtime_state': 'not_running' if not self.worker.children else self.worker.state,
                'physically_verified': False,
                'hardware_apply_available': bool(policy and policy['hardware_apply'] is True),
                'tuning_policy_status': 'not_applicable' if mode != 'hardware' else policy['status'] if policy else 'invalid',
                # Display only (dashboard Tuning panel): the measurement switch and the protection
                # the next Play compiles with. None = policy unusable, Play is refused.
                'measurement_available': bool(policy and policy['measurement'] is True),
                'protection': DEFAULT_PROTECTION if mode != 'hardware' else policy['protection'] if policy else None,
                'approval_requirement': APPROVAL_REQUIREMENT.get(mode, 'unavailable'),
                'trial': None if trial is None else {
                    'proposal_id': trial['proposal_id'],
                    'seconds_remaining': max(0.0, round(self._trial_remaining(trial), 1))},
                'pending': pending[-MAX_PENDING:],
                'correction_verification': 'electrical-declaration-only-not-acoustic-proof'})

    def propose(self, spec):
        spec = validate_spec(spec)
        proposal = {'base_revision': self.state['revision'], 'configuration': spec,
                    'compiler_revision': COMPILER, 'binding': self.binding, 'capability_revision': 1,
                     'diff': {k: {'before': self.state['configuration'].get(k), 'after': spec.get(k)}
                              for k in sorted(set(spec) | set(self.state['configuration']))
                              if spec.get(k) != self.state['configuration'].get(k)},
                    'approval_requirement': APPROVAL_REQUIREMENT.get(self.worker.mode, 'unavailable')}
        identity = digest(proposal)
        if identity not in self.proposals:  # proposing the same thing again keeps its validation
            self._evict()
            self.proposals[identity] = {'proposal': proposal, 'validated': False}
        return {'proposal_id': identity, **copy.deepcopy(proposal), 'validated': self.proposals[identity]['validated']}

    def _evict(self):
        """Make room: stale proposals first, then the oldest unvalidated, then the oldest."""
        revision = self.state['revision']
        for identity in [i for i, r in self.proposals.items() if r['proposal']['base_revision'] != revision]:
            del self.proposals[identity]
        while len(self.proposals) >= MAX_PROPOSALS:
            victim = next((i for i, r in self.proposals.items() if not r['validated']), next(iter(self.proposals)))
            del self.proposals[victim]

    def execute(self, operation, args):
        direct = operation == DIRECT_APPLY
        fields = DIRECT_SCHEMAS if direct else SCHEMAS
        if operation not in fields or not isinstance(args, dict) or set(args) != set(fields[operation][0]):
            raise ValueError('exact operation arguments required')
        if 'proposal_id' in args and (not isinstance(args['proposal_id'], str) or len(args['proposal_id']) != 64 or any(c not in 'abcdef0123456789' for c in args['proposal_id'])):
            raise ValueError('invalid proposal identity')
        if operation == 'audio.config.get':
            with self.lock: return self.get()
        if operation == 'audio.config.propose':
            with self.lock: return self.propose(args['configuration'])
        identity = args['proposal_id']
        if operation == 'audio.config.confirm': return self.confirm(identity)
        if operation == 'audio.config.revert': return self.revert(identity)
        hardware = self.worker.mode == 'hardware'
        applying = direct or operation in ('audio.config.apply', 'audio.config.rollback')
        policy = None
        if hardware and applying:
            # First gate, before anything about the proposal: the root-owned switch.
            policy = self._policy()
            if direct and policy is None: raise PermissionError('tuning policy invalid')
            # Direct apply needs no root setup: only an explicit "false" switches it off.
            unset = direct and policy['status'] == 'absent'
            if policy is None or (policy['hardware_apply'] is not True and not unset):
                raise PermissionError('hardware apply disabled by root policy')
        with self.lock:
            if identity not in self.proposals: raise ValueError('unknown proposal')
            record = copy.deepcopy(self.proposals[identity])
            proposal = record['proposal']
            if proposal['base_revision'] != self.state['revision']: raise ValueError('stale proposal')
            if operation == 'audio.config.rollback' and proposal['configuration'] != self.state['previous']:
                raise ValueError('rollback requires a fresh validated proposal matching previous configuration')
        if self.worker.mode not in ('file', 'hardware'): raise PermissionError('independent human authority and verified hardware binding required')
        with self.worker.children_lock:
            generation = self.worker.stop_generation
        if operation == 'audio.config.validate':
            protection = DEFAULT_PROTECTION
            if hardware:
                # No audible effect: nothing is loaded. Checked against what Play would use.
                policy = self._policy()
                if policy is None: raise PermissionError('tuning policy invalid')
                protection = policy['protection']
                self._require_policy_outputs(proposal['configuration'])
            path = self.worker.evidence / (identity + '.yaml')
            # JSON is a strict YAML subset and needs no additional worker dependency.
            path.write_text(json.dumps(compile_graph(proposal['configuration'], self.worker.evidence / 'configuration-validation.f32', protection), allow_nan=False))
            # Pinned container executable, no shell, client paths or DSP fragments.
            result = subprocess.run(['/opt/garage-audio/dsp/camilladsp', '--check', str(path)],
                                    capture_output=True, timeout=10,
                                    env=dict(os.environ, LD_LIBRARY_PATH='/opt/garage-audio/dsp/lib'))
            (self.worker.evidence / (identity + '.validation.stdout')).write_bytes(result.stdout)
            (self.worker.evidence / (identity + '.validation.stderr')).write_bytes(result.stderr)
            if result.returncode: raise ValueError('Camilla validation failed; retained private diagnostics')
            with self.lock:
                if proposal['base_revision'] != self.state['revision']: raise ValueError('stale proposal')
                with self.worker.children_lock:
                    if self.worker.stop_generation != generation: raise ValueError('validation cancelled by Stop')
                if identity not in self.proposals: raise ValueError('unknown proposal')
                self.proposals[identity]['validated'] = True
            return {'proposal_id': identity, 'validated': True, 'validator': 'pinned-container-camilladsp', 'physical_verified': False}
        if not applying or not record['validated']: raise ValueError('validate exact proposal before apply')
        # Quiesce owned children only; discovery, queue and enrollment remain untouched.
        with self.worker.command_lock:
            trial = None
            if hardware:
                with self.lock:
                    if proposal['base_revision'] != self.state['revision']: raise ValueError('stale proposal')
                    if self.state.get('trial') is not None:
                        raise ValueError('configuration trial pending; confirm or revert it first')
                self._require_policy_outputs(proposal['configuration'])  # re-checked by hardware_graph at Play
            if hardware and not direct:
                approvals = self._approvals()
                approval = approvals.find_apply(identity)
                if approval is None: raise PermissionError('human approval required')
                # One use, recorded durably BEFORE anything changes.
                used = approvals.consume(approval['nonce'])
                if used is None or used.get('proposal_id') != identity: raise PermissionError('human approval required')
                trial = {'proposal_id': identity, 'nonce': used['nonce'],
                         'expires_unix': self.clock() + policy['confirm_seconds']}
            return self.commit(proposal, identity, generation, trial,
                               None if policy is None else policy['confirm_seconds'], direct=direct)

    def commit(self, proposal, identity, generation, trial=None, trial_seconds=None, *, direct=False):
        hardware = self.worker.mode == 'hardware'
        if hardware and not direct and (trial is None or trial_seconds is None):
            raise PermissionError('human approval required')
        self.worker.halt('configuration_apply')
        with self.lock:
            if proposal['base_revision'] != self.state['revision']: raise ValueError('stale proposal')
            if self.state.get('trial') is not None: raise ValueError('configuration trial pending; confirm or revert it first')
            saved = {'revision': self.state['revision'] + 1, 'configuration': proposal['configuration'],
                     'previous': self.state['configuration'], 'binding': self.binding, 'proposal_id': identity}
            if hardware: saved['trial'] = None if direct else dict(trial)  # durable: a restart inside the window still reverts
            temporary = self._stage(saved)
            # Slow staging/fsync must not block emergency Stop's state lock.
            # Only atomic publication is inside the short generation transition.
            with self.worker.children_lock:
                if self.worker.stop_generation != generation + 1: raise ValueError('configuration commit cancelled by Stop')
                os.replace(temporary, self.path)
                self.state = saved
                self.trial_deadline = self.monotonic() + trial_seconds if hardware and not direct else None
            if hardware: self._audit('apply_direct' if direct else 'apply', identity,
                                     None if direct else trial['nonce'], saved['revision'])
            return self.get()

    def confirm(self, identity):
        """Keep the trial configuration. Only the exact trial proposal, only inside the window."""
        with self.lock:
            trial = self.state.get('trial')
            if trial is None or trial['proposal_id'] != identity:
                raise ValueError('no trial pending for this proposal')
            if self._trial_remaining(trial) <= 0:
                self._revert_locked('expire', 'configuration_trial_expired')
                raise ValueError('configuration trial expired; reverted')
            saved = dict(self.state, trial=None)
            os.replace(self._stage(saved), self.path)
            self.state, self.trial_deadline = saved, None
            self._audit('confirm', identity, trial['nonce'], saved['revision'])
            return self.get()

    def revert(self, identity):
        """Return to the configuration before the last apply. Needs no approval: it can
        only restore the earlier accepted state, and it can be used once per apply."""
        with self.worker.command_lock:
            with self.lock:
                trial = self.state.get('trial')
                if self.state.get('previous') is None or identity not in (
                        self.state.get('proposal_id'), trial['proposal_id'] if trial else None):
                    raise ValueError('nothing to revert for this proposal')
                self._revert_locked('revert', 'configuration_reverted')
                return self.get()

    def expire_trial(self):
        """Dead-man: revert an unconfirmed trial after its window. Called by the worker's
        guardian every loop, so it never waits for the lock and is free when no trial is pending."""
        if self.trial_deadline is None: return False
        trial = self.state.get('trial')
        if trial is None or self._trial_remaining(trial) > 0: return False
        if not self.lock.acquire(blocking=False): return False  # busy: the next loop retries
        try:
            trial = self.state.get('trial')
            if trial is None or self._trial_remaining(trial) > 0: return False
            self._revert_locked('expire', 'configuration_trial_expired')
            return True
        finally:
            self.lock.release()

    def _revert_locked(self, op, reason, halt=True):
        """Caller holds self.lock. Halting inside the lock bumps the stop generation, so a
        start that compiled the old state is revoked and a later one compiles the reverted
        state. Memory is reverted before the disk so a storage fault cannot keep a trial alive."""
        state = self.state
        trial = state.get('trial')
        reverted = {'revision': state['revision'] + 1, 'configuration': state['previous'],
                    # Not a swap: the reverted configuration must not come back without approval.
                    'previous': None, 'binding': self.binding, 'proposal_id': None,
                    'reverted_from': state.get('proposal_id')}
        if self.worker.mode == 'hardware': reverted['trial'] = None
        try:
            if halt: self.worker.halt(reason)
        finally:
            self.state, self.trial_deadline = reverted, None
            self._audit(op, state.get('proposal_id'), trial['nonce'] if self._trial_valid(trial) else None,
                        reverted['revision'])
            os.replace(self._stage(reverted), self.path)
