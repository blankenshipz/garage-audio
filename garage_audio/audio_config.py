"""Worker-owned declarative configuration. No paths or device bindings from clients.

FILE acceptance is software-only. Hardware mutation is deliberately unavailable until
an independent exact-proposal human approval channel exists.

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
           **{f'audio.config.{op}': (['proposal_id'], []) for op in ('validate', 'apply', 'rollback')}}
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
    """Hardware apply is unavailable, so the root-owned device policy selects the layout."""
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


class Configurations:
    def __init__(self, worker):
        self.worker = worker
        self.lock = threading.Lock()
        self.path = worker.evidence / 'accepted-configuration.json'
        self.binding = {'revision': 'file-12-v1' if worker.mode == 'file' else 'hardware-unverified-v1',
                        'kind': worker.mode, 'wiring': 'declared-virtual' if worker.mode == 'file' else 'unverified'}
        default = default_configuration(worker.outputs) if worker.mode == 'hardware' else copy.deepcopy(DEFAULT)
        self.state = {'revision': 0, 'configuration': default, 'previous': None}
        if self.path.exists():
            saved = json.loads(self.path.read_text())
            validate_spec(saved['configuration'])
            if saved.get('previous') is not None: validate_spec(saved['previous'])
            if saved['binding'] != self.binding: raise ValueError('saved binding changed')
            self.state = saved
        self.proposals = {}

    def get(self):
        return copy.deepcopy({**self.state, 'binding': self.binding, 'compiler_revision': COMPILER,
                'capability_revision': 1, 'desired': self.state['configuration'],
                'accepted_for_next_play': self.state['configuration'],
                'loaded': copy.deepcopy(self.worker.loaded_configuration),
                'load_verification': 'owned-process-launched-not-dsp-readback' if self.worker.loaded_configuration else 'not_running',
                'runtime_state': 'not_running' if not self.worker.children else self.worker.state,
                'physically_verified': False, 'hardware_apply_available': False,
                'correction_verification': 'electrical-declaration-only-not-acoustic-proof'})

    def propose(self, spec):
        if len(self.proposals) >= 64: raise ValueError('proposal capacity reached; restart isolated worker')
        spec = validate_spec(spec)
        proposal = {'base_revision': self.state['revision'], 'configuration': spec,
                    'compiler_revision': COMPILER, 'binding': self.binding, 'capability_revision': 1,
                     'diff': {k: {'before': self.state['configuration'].get(k), 'after': spec.get(k)}
                              for k in sorted(set(spec) | set(self.state['configuration']))
                              if spec.get(k) != self.state['configuration'].get(k)},
                    'approval_requirement': 'none-file-only' if self.worker.mode == 'file' else 'independent-human-exact-proposal-required'}
        identity = digest(proposal)
        self.proposals[identity] = {'proposal': proposal, 'validated': False}
        return {'proposal_id': identity, **copy.deepcopy(proposal), 'validated': False}

    def execute(self, operation, args):
        if operation not in SCHEMAS or not isinstance(args, dict) or set(args) != set(SCHEMAS[operation][0]):
            raise ValueError('exact operation arguments required')
        if 'proposal_id' in args and (not isinstance(args['proposal_id'], str) or len(args['proposal_id']) != 64 or any(c not in 'abcdef0123456789' for c in args['proposal_id'])):
            raise ValueError('invalid proposal identity')
        if operation == 'audio.config.get':
            with self.lock: return self.get()
        if operation == 'audio.config.propose':
            with self.lock: return self.propose(args['configuration'])
        identity = args['proposal_id']
        with self.lock:
            record = copy.deepcopy(self.proposals[identity])
            proposal = record['proposal']
            if proposal['base_revision'] != self.state['revision']: raise ValueError('stale proposal')
            if operation == 'audio.config.rollback' and proposal['configuration'] != self.state['previous']:
                raise ValueError('rollback requires a fresh validated proposal matching previous configuration')
        if self.worker.mode != 'file': raise PermissionError('independent human authority and verified hardware binding required')
        with self.worker.children_lock:
            generation = self.worker.stop_generation
        if operation == 'audio.config.validate':
            path = self.worker.evidence / (identity + '.yaml')
            # JSON is a strict YAML subset and needs no additional worker dependency.
            path.write_text(json.dumps(compile_graph(proposal['configuration'], self.worker.evidence / 'configuration-validation.f32'), allow_nan=False))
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
                self.proposals[identity]['validated'] = True
            return {'proposal_id': identity, 'validated': True, 'validator': 'pinned-container-camilladsp', 'physical_verified': False}
        if operation not in ('audio.config.apply', 'audio.config.rollback') or not record['validated']: raise ValueError('validate exact proposal before apply')
        # Quiesce owned children only; discovery, queue and enrollment remain untouched.
        with self.worker.command_lock:
            return self.commit(proposal, identity, generation)

    def commit(self, proposal, identity, generation):
        self.worker.halt('configuration_apply')
        with self.lock:
            if proposal['base_revision'] != self.state['revision']: raise ValueError('stale proposal')
            saved = {'revision': self.state['revision'] + 1, 'configuration': proposal['configuration'],
                     'previous': self.state['configuration'], 'binding': self.binding, 'proposal_id': identity}
            temporary = self.path.with_suffix('.next')
            with open(temporary, 'w') as stream:
                os.chmod(temporary, 0o600)
                json.dump(saved, stream, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            # Slow staging/fsync must not block emergency Stop's state lock.
            # Only atomic publication is inside the short generation transition.
            with self.worker.children_lock:
                if self.worker.stop_generation != generation + 1: raise ValueError('configuration commit cancelled by Stop')
                os.replace(temporary, self.path)
                self.state = saved
            return self.get()
