"""Worker-owned declarative configuration. No paths or device bindings from clients.

FILE acceptance is software-only. Hardware apply needs three things the worker checks
itself on every apply: the root-owned tuning policy switch (audio_tuning.load_tuning), a
root-written one-use approval record for the exact proposal id (audio_tuning.Approvals),
and a confirmation inside the policy's dead-man window, else the worker reverts.

``audio.config.apply_direct`` (owner decision: the agent may just make changes) needs neither
the record nor the confirmation. It passes every other gate: a validated, current proposal
inside the cut-only limits, the device policy's outputs and the protection limiter. A policy
file that is unusable, or that explicitly says ``hardware_apply: false``, still refuses it.

Every compiled graph is cut-only (EQ_LIMITS and SHELF_LIMITS, no positive gain anywhere) and ends in the
protection limiter on every routed output; audio_device.hardware_graph refuses one that
does not.
"""
import copy
import hashlib
import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

COMPILER = 'layout-cut-peq-v4'
DEFAULT = {'layout': 'stereo', 'left': 3, 'right': 4, 'sub': None,
           'crossover_hz': 80, 'headroom_db': -6}
# The single source of the peaking limits: EQ_SPEC (schema) and validate_spec are both
# derived from it (and from SHELF_LIMITS for shelves). The gain maximum is exactly 0, so no
# boost can be expressed.
EQ_LIMITS = {'max_filters': 6, 'gain': (-12, 0), 'q': (.5, 10), 'freq': (20, 1000), 'sub_freq_max': 300}
# An optional ``type`` per correction filter; absent means Peaking, and it is never added. Shelves
# have their own limits. Q stays at or below 1/sqrt(2): a second-order shelf is then monotonic, so
# with a gain of at most 0 it never rises above 0 dB. At most one of each shelf per speaker, counted
# in max_filters; a sub takes only a low shelf, at or below sub_freq_max.
FILTER_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')
SHELF_LIMITS = {'gain': (-12, 0), 'q': (.4, .7071), 'low_freq': (20, 500), 'high_freq': (1000, 16000)}
CROSSOVER_LIMITS = {'mains_highpass_hz': (40, 160), 'sub_lowpass_hz': (40, 200)}
ALIGNMENT_LIMITS = {'trim_db': (-24, 0), 'delay_ms': (0, 20)}
# Used when no root-owned tuning policy applies (FILE mode, offline compiles): the same
# values audio_tuning.default_tuning() gives for an absent policy file.
DEFAULT_PROTECTION = {'limiter_db': -1.0, 'soft_clip': False,
                      'mains_highpass_hz': None, 'sub_highpass_hz': 20.0}
PROTECTION_LIMITS = {'mains_highpass_hz': (20, 120), 'sub_highpass_hz': (10, 40)}
# Bi-amp tweeters: the lowest high-pass any proposal may ask for. The policy's optional
# protection key ``tweeter_highpass_hz`` can only raise it (audio_tuning.TWEETER_HIGHPASS_HZ).
# Must equal audio_device.TWEETER_FLOOR_HZ, the same floor checked on the finished graph
# (tests/hardware_profiles.py compares them).
TWEETER_HIGHPASS_MIN_HZ = 800
TWEETER_HIGHPASS_MAX_HZ = 8000
BIAMP_CROSSOVER_LIMITS = {'tweeter_highpass_hz': (TWEETER_HIGHPASS_MIN_HZ, TWEETER_HIGHPASS_MAX_HZ),
                          'woofer_lowpass_hz': (400, 8000)}
# Q of each cascaded second-order section.
CROSSOVER_TYPES = {'LR4': (math.sqrt(.5), math.sqrt(.5)), 'BW2': (math.sqrt(.5),),
                   'BW4': (1 / (2 * math.cos(math.pi / 8)), 1 / (2 * math.cos(3 * math.pi / 8)))}
# Optional top-level keys: absent in existing clients and in accepted v1/v2 state.
OPTIONAL = ('correction', 'crossover', 'sub_alignment', 'mains_delay_ms', 'mains_alignment')
# Two spec forms. Legacy: left/right/sub fields (LEGACY_LAYOUTS). Role-based ("schema": 2):
# an ``outputs`` object with exactly the roles of the layout. Role order is routing order, and
# in hardware mode it must equal the root-owned device policy's ``outputs`` order.
LAYOUTS = {'2.0': ('main_left', 'main_right'),
           '2.1': ('main_left', 'main_right', 'sub_1'),
           '2.2': ('main_left', 'main_right', 'sub_1', 'sub_2'),
           'bi-amp': ('high_left', 'high_right', 'low_left', 'low_right')}
LAYOUT_ALIASES = {'stereo': '2.0', 'powered-sub-2.1': '2.1'}
LEGACY_LAYOUTS = ('stereo', 'powered-sub-2.1', '2.0', '2.1')
LEGACY_ROLES = {'main_left': 'left', 'main_right': 'right', 'sub_1': 'sub'}
ROLE_ALIASES = {'2.0': {'left': 'main_left', 'right': 'main_right'},
                '2.1': {'left': 'main_left', 'right': 'main_right', 'sub': 'sub_1'},
                '2.2': {'left': 'main_left', 'right': 'main_right', 'sub_left': 'sub_1', 'sub_right': 'sub_2'},
                'bi-amp': {}}
ROLES_REQUIRED = ('layout', 'outputs', 'headroom_db')
ROLES_OPTIONAL = ('schema', 'crossover_hz', 'crossover', 'sub_feed', 'alignment', 'correction')
SUB_FEEDS = ('mono', 'stereo')
RESET_INVALID = 'configuration_reset_invalid'
RESET_OUTPUTS = 'configuration_reset_policy_outputs_changed'
MAX_PROPOSALS = 64
CHANNELS = 12  # outputs of the virtual FILE device; hardware uses the device policy's count
MAX_CHANNELS = 32  # widest device a policy can declare (hardware_profile.POLICY_CHANNELS)
MAX_PENDING = 4  # validated proposals listed by audio.config.get (bounded reply)
MAX_READBACK = 16000  # bytes; the reply envelope must stay inside audio_public.MAX_REPLY
MAX_TRIAL_SECONDS = 3600  # audio_tuning.CONFIRM_SECONDS upper bound; clamps a saved trial
TRIAL_KEYS = frozenset({'proposal_id', 'nonce', 'expires_unix'})
AUDIT_NAME = 'tuning-audit.jsonl'
APPROVAL_REQUIREMENT = {'file': 'none-file-only', 'hardware': 'root-held-record'}


def _range(limits):
    return {'type': 'number', 'minimum': limits[0], 'maximum': limits[1]}


def _filter_limits(kind, sub):
    """{'freq', 'q', 'gain'} limits of one filter type on a sub or on any other speaker."""
    if kind == 'Peaking': limits, freq = EQ_LIMITS, EQ_LIMITS['freq']
    else: limits, freq = SHELF_LIMITS, SHELF_LIMITS['low_freq' if kind == 'Lowshelf' else 'high_freq']
    if sub: freq = (freq[0], min(freq[1], EQ_LIMITS['sub_freq_max']))
    return {'freq': freq, 'q': limits['q'], 'gain': limits['gain']}


def _filter_schema(sub):
    """One alternative per filter type, because each has its own ranges. ``type`` is optional for Peaking only."""
    return {'anyOf': [{'type': 'object', 'additionalProperties': False,
                       'required': ['freq', 'q', 'gain'] + ([] if kind == 'Peaking' else ['type']),
                       'properties': {**{key: _range(limits) for key, limits in _filter_limits(kind, sub).items()},
                                      'type': {'enum': [kind]}}}
                      for kind in FILTER_TYPES if not (sub and kind == 'Highshelf')]}


def _alignment_schema(invert=False):
    return {'type': 'object', 'additionalProperties': False, 'required': list(ALIGNMENT_LIMITS), 'properties': {
        **{k: _range(v) for k, v in ALIGNMENT_LIMITS.items()}, **({'invert': {'type': 'boolean'}} if invert else {})}}


SPEC = {'type': 'object', 'additionalProperties': False, 'required': list(DEFAULT),
        'properties': {'layout': {'enum': list(LEGACY_LAYOUTS)},
                       **{k: {'type': 'integer', 'minimum': 1, 'maximum': MAX_CHANNELS} for k in ('left', 'right')},
                       'sub': {'anyOf': [{'type': 'null'}, {'type': 'integer', 'minimum': 1, 'maximum': MAX_CHANNELS}]},
                       'crossover_hz': {'type': 'number', 'minimum': 40, 'maximum': 160},
                        'headroom_db': {'type': 'number', 'minimum': -60, 'maximum': -6}}}
EQ_SPEC, SUB_EQ_SPEC = _filter_schema(False), _filter_schema(True)
# Optional for compatibility with existing routing clients and accepted v1 state.
# This is an electrical filter declaration, never measured-source provenance.
SPEC['properties']['correction'] = {'type': 'object', 'additionalProperties': False,
    'required': ['left', 'right', 'sub'], 'properties': {
        channel: {'type': 'array', 'maxItems': EQ_LIMITS['max_filters'], 'items': copy.deepcopy(SUB_EQ_SPEC if channel == 'sub' else EQ_SPEC)}
        for channel in ('left', 'right', 'sub')}}
# Split crossover (LR4 each side). Absent: both corners equal crossover_hz.
SPEC['properties']['crossover'] = {'type': 'object', 'additionalProperties': False,
    'required': list(CROSSOVER_LIMITS), 'properties': {k: _range(v) for k, v in CROSSOVER_LIMITS.items()}}
# Sub level/time/polarity alignment and a mains delay; only with a routed sub. Cut-only trim.
SPEC['properties']['sub_alignment'] = {'type': 'object', 'additionalProperties': False,
    'required': ['trim_db', 'delay_ms', 'invert'], 'properties': {
        **{k: _range(v) for k, v in ALIGNMENT_LIMITS.items()}, 'invert': {'type': 'boolean'}}}
SPEC['properties']['mains_delay_ms'] = _range(ALIGNMENT_LIMITS['delay_ms'])
# Per-speaker trim and delay, with or without a sub; mutually exclusive with mains_delay_ms.
SPEC['properties']['mains_alignment'] = {'type': 'object', 'additionalProperties': False,
    'required': ['left', 'right'], 'properties': {side: _alignment_schema() for side in ('left', 'right')}}


def _roles_schema(item):
    """Object schema with one optional property per role name or alias, over all layouts."""
    names = sorted({name for layout in LAYOUTS for name in (*LAYOUTS[layout], *ROLE_ALIASES[layout])})
    return {'type': 'object', 'additionalProperties': False, 'properties': {name: item(name) for name in names}}


def _role_correction_schema(name):
    channel = 'sub' if name.startswith('sub') else 'left'
    return copy.deepcopy(SPEC['properties']['correction']['properties'][channel])


# The role-based form. Which roles and keys belong to which layout is checked by validate_spec.
ROLE_SPEC = {'type': 'object', 'additionalProperties': False, 'required': list(ROLES_REQUIRED), 'properties': {
    'schema': {'enum': [2]}, 'layout': {'enum': [*LAYOUTS, *LAYOUT_ALIASES]},
    'outputs': _roles_schema(lambda name: {'type': 'integer', 'minimum': 1, 'maximum': MAX_CHANNELS}),
    'headroom_db': dict(SPEC['properties']['headroom_db']),
    'crossover_hz': dict(SPEC['properties']['crossover_hz']),
    'crossover': {'anyOf': [copy.deepcopy(SPEC['properties']['crossover']),
        {'type': 'object', 'additionalProperties': False, 'required': ['tweeter_highpass_hz'],
         'properties': {**{k: _range(v) for k, v in BIAMP_CROSSOVER_LIMITS.items()},
                        'type': {'enum': list(CROSSOVER_TYPES)}}}]},
    'sub_feed': {'enum': list(SUB_FEEDS)},
    'alignment': _roles_schema(lambda name: _alignment_schema(name.startswith('sub'))),
    'correction': _roles_schema(_role_correction_schema)}}
CONFIGURATION = {'anyOf': [SPEC, ROLE_SPEC]}
IDENTITY = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
SCHEMAS = {'audio.config.get': ([], []), 'audio.config.propose': (['configuration'], []),
           **{f'audio.config.{op}': (['proposal_id'], [])
              for op in ('validate', 'apply', 'rollback', 'confirm', 'revert')}}
OPERATION_SCHEMAS = {op: {'type': 'object', 'additionalProperties': False,
    'required': fields[0], 'properties': {k: CONFIGURATION if k == 'configuration' else IDENTITY for k in fields[0]}}
    for op, fields in SCHEMAS.items()}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _finite(value, limits):
    # The comparison alone refuses NaN and infinities; math.isfinite would overflow on a huge integer.
    return type(value) in (int, float) and limits[0] <= value <= limits[1]


def _check_output(value, message='invalid output', channels=CHANNELS):
    if type(value) is not int or not 1 <= value <= channels: raise ValueError(message)


def _check_filters(filters, sub):
    if not isinstance(filters, list) or len(filters) > EQ_LIMITS['max_filters']:
        raise ValueError(f'maximum {EQ_LIMITS["max_filters"]} cut filters per channel')
    shelves = set()
    for eq in filters:
        if not isinstance(eq, dict) or set(eq) - {'type'} != {'freq', 'q', 'gain'}: raise ValueError('exact PEQ fields required')
        kind = eq.get('type', 'Peaking')
        if kind not in FILTER_TYPES: raise ValueError('unknown filter type')
        if sub and kind == 'Highshelf': raise ValueError('a sub does not take a Highshelf')
        if not all(_finite(eq[key], limits) for key, limits in _filter_limits(kind, sub).items()):
            raise ValueError('invalid cut-only correction')
        if kind in shelves: raise ValueError('at most one Lowshelf and one Highshelf per speaker')
        if kind != 'Peaking': shelves.add(kind)


def _check_alignment(alignment, message):
    """Cut-only trim and a bounded delay; the caller has checked any ``invert`` key."""
    if not isinstance(alignment, dict) or set(alignment) - {'invert'} != set(ALIGNMENT_LIMITS) \
            or not all(_finite(alignment[key], limits) for key, limits in ALIGNMENT_LIMITS.items()):
        raise ValueError(message)


def _check_sub_crossover(crossover):
    if not isinstance(crossover, dict) or set(crossover) != set(CROSSOVER_LIMITS) \
            or not all(_finite(crossover[key], limits) for key, limits in CROSSOVER_LIMITS.items()):
        raise ValueError('invalid crossover')


def validate_spec(spec, channels=CHANNELS):
    """A checked copy of either spec form. Legacy specs come back unchanged; role-based specs
    come back canonical (schema 2, canonical layout and role names)."""
    if isinstance(spec, dict) and ('schema' in spec or 'outputs' in spec): return _validate_roles(spec, channels)
    if not isinstance(spec, dict) or set(spec) - set(OPTIONAL) != set(DEFAULT): raise ValueError('exact configuration fields required')
    if spec['layout'] not in LEGACY_LAYOUTS: raise ValueError('unknown layout')
    for key in ('left', 'right'): _check_output(spec[key], channels=channels)
    if spec['sub'] is not None: _check_output(spec['sub'], 'invalid sub output', channels)
    for key, lo, hi in [('crossover_hz', 40, 160), ('headroom_db', -60, -6)]:
        if not _finite(spec[key], (lo, hi)): raise ValueError('invalid filter or level')
    outputs = [spec['left'], spec['right']]
    if LAYOUT_ALIASES.get(spec['layout'], spec['layout']) == '2.1':
        if spec['sub'] is None: raise ValueError('explicit powered sub output required')
        outputs.append(spec['sub'])
    elif spec['sub'] is not None: raise ValueError('stereo has no sub output')
    if len(set(outputs)) != len(outputs): raise ValueError('output routes must be unique')
    if 'correction' in spec:
        correction = spec['correction']
        if not isinstance(correction, dict) or set(correction) != {'left', 'right', 'sub'}:
            raise ValueError('exact correction channels required')
        for channel, filters in correction.items():
            _check_filters(filters, channel == 'sub')
            if channel == 'sub' and spec['sub'] is None and filters: raise ValueError('sub correction requires routed sub')
    if any(key in spec for key in ('crossover', 'sub_alignment', 'mains_delay_ms')) and spec['sub'] is None:
        raise ValueError('crossover and alignment require a routed sub')
    if 'crossover' in spec: _check_sub_crossover(spec['crossover'])
    if 'sub_alignment' in spec:
        _check_alignment(spec['sub_alignment'], 'invalid sub alignment')
        if type(spec['sub_alignment'].get('invert')) is not bool: raise ValueError('invalid sub alignment')
    if 'mains_delay_ms' in spec and not _finite(spec['mains_delay_ms'], ALIGNMENT_LIMITS['delay_ms']):
        raise ValueError('invalid mains delay')
    if 'mains_alignment' in spec:
        alignment = spec['mains_alignment']
        if 'mains_delay_ms' in spec: raise ValueError('mains_alignment and mains_delay_ms are mutually exclusive')
        if not isinstance(alignment, dict) or set(alignment) != {'left', 'right'}:
            raise ValueError('exact mains alignment channels required')
        for side in alignment.values():
            _check_alignment(side, 'invalid mains alignment')
            if 'invert' in side: raise ValueError('invalid mains alignment')
    return copy.deepcopy(spec)


def _canonical_roles(value, layout, what):
    """``value`` keyed by canonical role, in routing order; no unknown or doubly named role."""
    if not isinstance(value, dict): raise ValueError(f'invalid {what}')
    found = {}
    for name, item in value.items():
        role = ROLE_ALIASES[layout].get(name, name)
        if role not in LAYOUTS[layout]: raise ValueError(f'{what}: role is not in this layout')
        if role in found: raise ValueError(f'{what}: role named twice')
        found[role] = item
    return {role: found[role] for role in LAYOUTS[layout] if role in found}


def _validate_roles(spec, channels=CHANNELS):
    if not set(ROLES_REQUIRED) <= set(spec) or set(spec) - set(ROLES_REQUIRED) - set(ROLES_OPTIONAL):
        raise ValueError('exact configuration fields required')
    if type(spec.get('schema', 2)) is not int or spec.get('schema', 2) != 2: raise ValueError('unknown configuration schema')
    if not isinstance(spec['layout'], str): raise ValueError('unknown layout')
    layout = LAYOUT_ALIASES.get(spec['layout'], spec['layout'])
    if layout not in LAYOUTS: raise ValueError('unknown layout')
    spec = dict(copy.deepcopy(spec), schema=2, layout=layout)
    outputs = spec['outputs'] = _canonical_roles(spec['outputs'], layout, 'outputs')
    if set(outputs) != set(LAYOUTS[layout]): raise ValueError('every role of the layout needs an output')
    for output in outputs.values(): _check_output(output, channels=channels)
    if len(set(outputs.values())) != len(outputs): raise ValueError('output routes must be unique')
    if not _finite(spec['headroom_db'], (-60, -6)): raise ValueError('invalid filter or level')
    if layout == 'bi-amp':
        crossover = spec.get('crossover')
        if not isinstance(crossover, dict) or 'tweeter_highpass_hz' not in crossover:
            raise ValueError('bi-amp requires an explicit tweeter high-pass')
        if set(crossover) - set(BIAMP_CROSSOVER_LIMITS) - {'type'} \
                or not all(_finite(crossover[key], limits) for key, limits in BIAMP_CROSSOVER_LIMITS.items() if key in crossover) \
                or crossover.get('type', 'LR4') not in tuple(CROSSOVER_TYPES):
            raise ValueError('invalid crossover')
    elif 'crossover' in spec:
        if layout == '2.0': raise ValueError('crossover and alignment require a routed sub')
        _check_sub_crossover(spec['crossover'])
    if 'crossover_hz' in spec:
        if layout not in ('2.1', '2.2'): raise ValueError('crossover_hz requires a routed sub')
        if not _finite(spec['crossover_hz'], (40, 160)): raise ValueError('invalid filter or level')
    if 'sub_feed' in spec and (spec['sub_feed'] not in SUB_FEEDS or layout not in ('2.1', '2.2')
                               or (spec['sub_feed'] == 'stereo' and layout != '2.2')):
        raise ValueError('invalid sub feed')
    if 'alignment' in spec:
        spec['alignment'] = _canonical_roles(spec['alignment'], layout, 'alignment')
        for role, alignment in spec['alignment'].items():
            _check_alignment(alignment, 'invalid alignment')
            if 'invert' in alignment and (not role.startswith('sub_') or type(alignment['invert']) is not bool):
                raise ValueError('invalid alignment')
    if 'correction' in spec:
        spec['correction'] = _canonical_roles(spec['correction'], layout, 'correction')
        for role, filters in spec['correction'].items(): _check_filters(filters, role.startswith('sub_'))
    return spec


def output_roles(spec):
    """{canonical role: physical output (1-based)} of a valid spec of either form, in routing order."""
    if 'outputs' in spec: return dict(spec['outputs'])
    return {role: spec[key] for role, key in LEGACY_ROLES.items() if spec[key] is not None}


def routed_outputs(spec):
    return list(output_roles(spec).values())


def validate_protection(protection):
    """Exact protection settings (the tuning policy's ``protection`` object). No "off" for the limiter."""
    from .audio_device import LIMITER_DB
    if not isinstance(protection, dict) or set(protection) - {'tweeter_highpass_hz'} != set(DEFAULT_PROTECTION):
        raise ValueError('exact protection fields required')
    if not _finite(protection['limiter_db'], LIMITER_DB) or type(protection['soft_clip']) is not bool:
        raise ValueError('invalid limiter protection')
    for key, limits in PROTECTION_LIMITS.items():
        if protection[key] is not None and not _finite(protection[key], limits):
            raise ValueError('invalid protective high-pass')
    # Optional (existing policy files do not have it) but never null: absent means the built-in floor.
    if not _finite(protection.get('tweeter_highpass_hz', TWEETER_HIGHPASS_MIN_HZ),
                   (TWEETER_HIGHPASS_MIN_HZ, TWEETER_HIGHPASS_MAX_HZ)):
        raise ValueError('invalid protective high-pass')
    return dict(protection)


def default_configuration(outputs, layout=None):
    """Before any accepted apply, the root-owned device policy selects the layout.

    Four outputs need the policy's declared layout. A 2.2 policy gets a playable default. A tweeter
    corner is never guessed, so for bi-amp (and for four outputs without a layout) the result is a
    placeholder: stereo on two of the outputs, the woofers for bi-amp. It does not match the policy,
    so Play is refused until an explicit configuration is applied. An empty list (no policy outputs,
    as when a room profile mutes the sub) selects the stereo default."""
    if not outputs: return copy.deepcopy(DEFAULT)
    if len(outputs) not in (2, 3, 4): raise ValueError('2, 3 or 4 policy outputs required')
    if len(outputs) == 4:
        if layout == '2.2':
            return {'schema': 2, 'layout': layout, 'outputs': dict(zip(LAYOUTS[layout], outputs)),
                    'headroom_db': DEFAULT['headroom_db'], 'crossover_hz': DEFAULT['crossover_hz']}
        outputs = outputs[2:] if layout == 'bi-amp' else outputs[:2]
    spec = dict(DEFAULT, left=outputs[0], right=outputs[1])
    return spec if len(outputs) == 2 else dict(spec, layout='powered-sub-2.1', sub=outputs[2])


def compile_graph(spec, output, protection=DEFAULT_PROTECTION, channels=CHANNELS):
    """Pipeline per output: headroom, route, crossover, protection high-pass, alignment,
    cut-only correction, then the protection limiter as the last step on every routed output."""
    from .audio_container import line_graph
    from .audio_device import with_limiter
    spec = validate_spec(spec, channels)
    protection = validate_protection(protection)
    graph = line_graph(output, channels)
    filters, pipeline = graph['filters'], graph['pipeline']
    graph['title'] = 'Garage declarative ' + spec['layout']
    filters['headroom']['parameters']['gain'] = spec['headroom_db']
    legacy = 'outputs' not in spec
    channels = {role: number - 1 for role, number in output_roles(spec).items()}
    subs = [channels[role] for role in channels if role.startswith('sub_')]
    highs = [channels[role] for role in channels if role.startswith('high_')]
    lows = [channels[role] for role in channels if role.startswith(('main_', 'low_'))]  # carry the lowest non-sub band

    def sources(role):
        if role.startswith('sub_') and spec.get('sub_feed', 'mono') == 'mono':
            return [{'channel': i, 'gain': -6.020599913279624} for i in (0, 1)]
        return [{'channel': 0 if role.endswith('_left') or role == 'sub_1' else 1, 'gain': 0}]

    graph['mixers']['route']['mapping'] = [{'dest': dest, 'sources': sources(role)} for role, dest in channels.items()]

    def biquad(kind, freq, q=math.sqrt(.5)):
        return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q}}

    def step(channels, names):
        pipeline.append({'type': 'Filter', 'channels': channels, 'names': names})

    def align(channels, name, alignment):
        names = [name + '_trim']
        filters[name + '_trim'] = {'type': 'Gain', 'parameters': {
            'gain': alignment['trim_db'], 'inverted': alignment.get('invert', False), 'scale': 'dB'}}
        if alignment['delay_ms'] > 0:
            filters[name + '_delay'] = {'type': 'Delay', 'parameters': {
                'delay': alignment['delay_ms'], 'unit': 'ms', 'subsample': False}}
            names.append(name + '_delay')
        step(channels, names)

    if subs:
        crossover, corner = spec.get('crossover', {}), spec.get('crossover_hz', DEFAULT['crossover_hz'])
        filters['hp'] = biquad('Highpass', crossover.get('mains_highpass_hz', corner))
        filters['lp'] = biquad('Lowpass', crossover.get('sub_lowpass_hz', corner))
        step(lows, ['hp', 'hp'])  # LR4: two cascaded Q 0.7071 sections
        step(subs, ['lp', 'lp'])
    if highs:
        crossover = spec['crossover']
        corner = crossover['tweeter_highpass_hz']
        if corner < protection.get('tweeter_highpass_hz', TWEETER_HIGHPASS_MIN_HZ):
            raise ValueError('tweeter high-pass is below the protection policy floor')
        for group, name, kind, freq in ((highs, 'tweeter_hp', 'Highpass', corner),
                                        (lows, 'woofer_lp', 'Lowpass', crossover.get('woofer_lowpass_hz', corner))):
            sections = CROSSOVER_TYPES[crossover.get('type', 'LR4')]
            for index, q in enumerate(sections): filters[f'{name}_{index}'] = biquad(kind, freq, q)
            step(group, [f'{name}_{index}' for index in range(len(sections))])
    if protection['mains_highpass_hz'] is not None:
        filters['protect_main_hp'] = biquad('Highpass', protection['mains_highpass_hz'])
        step(lows, ['protect_main_hp'])
    if subs and protection['sub_highpass_hz'] is not None:
        filters['protect_sub_hp'] = biquad('Highpass', protection['sub_highpass_hz'])
        step(subs, ['protect_sub_hp'])
    if 'sub_alignment' in spec: align(subs, 'sub', spec['sub_alignment'])
    if spec.get('mains_delay_ms', 0) > 0:
        filters['mains_delay'] = {'type': 'Delay', 'parameters': {
            'delay': spec['mains_delay_ms'], 'unit': 'ms', 'subsample': False}}
        step(lows, ['mains_delay'])
    for side in ('left', 'right'):
        if 'mains_alignment' in spec: align([spec[side] - 1], side, spec['mains_alignment'][side])
    for role, alignment in spec.get('alignment', {}).items(): align([channels[role]], role, alignment)
    for channel, corrections in spec.get('correction', {}).items():
        names = []
        for index, eq in enumerate(corrections):
            name = f'{channel}_correction_{index}'
            filters[name] = {'type': 'Biquad', 'parameters': {'type': 'Peaking', **eq}}  # eq's own type wins
            names.append(name)
        if names: step([spec[channel] - 1 if legacy else channels[channel]], names)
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

    A saved state that is unusable, or that no longer matches the device policy's outputs and
    layout, is moved aside at construction and the policy default is used; ``reset_reason`` says why.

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
        default = (default_configuration(worker.outputs, self._policy_layout()) if worker.mode == 'hardware'
                   else copy.deepcopy(DEFAULT))
        self.state = {'revision': 0, 'configuration': default, 'previous': None}
        self.trial_deadline = None  # monotonic; set only while a trial is pending
        self.reset_reason = None  # why the saved state was set aside; cleared by the next apply
        if self.path.exists(): self._load_saved()
        self.proposals = {}
        trial = self.state.get('trial')
        if trial is not None:
            if worker.mode != 'hardware' or not self._trial_valid(trial):
                # Unreadable trial bookkeeping can never extend a trial: treat it as expired.
                self._expire_at_start()
            else:
                # A wall clock that stepped backwards cannot stretch the window past the cap.
                remaining = min(trial['expires_unix'] - self.clock(), MAX_TRIAL_SECONDS)
                self.trial_deadline = self.monotonic() + remaining
                if remaining <= 0: self._expire_at_start()

    def _load_saved(self):
        """Adopt the saved state, or keep the default and move the file aside (never deleted)."""
        reason, suffix = RESET_INVALID, f'invalid-{int(self.clock())}'
        try:
            saved = json.loads(self.path.read_text())
            # The device policy may name another device by now. Its limits apply on propose and
            # Play; a saved route that no longer fits must not stop the worker from starting.
            saved['configuration'] = validate_spec(saved['configuration'], MAX_CHANNELS)  # canonical role names
            if saved.get('previous') is not None: saved['previous'] = validate_spec(saved['previous'], MAX_CHANNELS)
            if saved['binding'] != self.binding: raise ValueError('saved binding changed')
            if type(saved['revision']) is not int or saved['revision'] < 0: raise ValueError('invalid saved revision')
            if not isinstance(saved.get('proposal_id'), (str, type(None))): raise ValueError('invalid saved proposal')
            # Such a trial could be neither kept (unconfirmed) nor reverted.
            if saved.get('trial') is not None and saved.get('previous') is None:
                raise ValueError('saved trial has no previous configuration')
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass
        else:
            # FILE mode has no device policy: any valid virtual route is kept.
            if self.worker.mode != 'hardware' or self.matches_policy(saved['configuration']):
                self.state = saved
                return
            reason, suffix = RESET_OUTPUTS, f"superseded-{saved['revision']}"
        base = target = self.path.with_name(f'{self.path.name}.{suffix}')
        attempt = 0
        while os.path.lexists(target):  # never overwrite an earlier one
            attempt += 1
            target = base.with_name(f'{base.name}-{attempt}')
        try:
            os.replace(self.path, target)
        except OSError:
            pass  # the default is used regardless; the next start or apply deals with the file
        self.reset_reason = self.worker.reason = reason
        self._audit(reason, None, None, self.state['revision'])

    @staticmethod
    def _trial_valid(trial):
        return (isinstance(trial, dict) and set(trial) == TRIAL_KEYS
                and all(type(trial[key]) is str for key in ('proposal_id', 'nonce'))
                and _finite(trial['expires_unix'], (0, sys.float_info.max)))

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

    def _policy_layout(self):
        """The device policy's speaker layout; None without a policy (FILE mode)."""
        from .hardware_profile import policy_layout
        return policy_layout(self.worker.device_policy)

    def _layout_matches(self, spec):
        return self._policy_layout() in (None, LAYOUT_ALIASES.get(spec['layout'], spec['layout']))

    def matches_policy(self, spec):
        """Whether a valid spec has exactly the device policy's outputs and speaker layout."""
        return routed_outputs(spec) == list(self.worker.outputs) and self._layout_matches(spec)

    def _require_policy_outputs(self, spec):
        if routed_outputs(spec) != list(self.worker.outputs):
            raise PermissionError('proposed outputs differ from the root-owned device policy')
        # The same four sockets can be 2.2 or bi-amp: a 2.2 graph would send bass to tweeters.
        if not self._layout_matches(spec):
            raise PermissionError('proposed layout differs from the root-owned device policy')

    def _audit(self, op, proposal_id, nonce, revision):
        """One JSON line per hardware apply/confirm/revert/expire/reset. Never blocks the action."""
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
        result = copy.deepcopy({**state, 'binding': self.binding, 'compiler_revision': COMPILER,
                'capability_revision': 1, 'reset_reason': self.reset_reason, 'desired': state['configuration'],
                'accepted_for_next_play': state['configuration'],
                'loaded': copy.deepcopy(self.worker.loaded_configuration),
                'load_verification': 'owned-process-launched-not-dsp-readback' if self.worker.loaded_configuration else 'not_running',
                'runtime_state': 'not_running' if not self.worker.children else self.worker.state,
                'physically_verified': False,
                'policy_layout': self._policy_layout(),
                # True: the placeholder of a bi-amp policy (or a stale route); Play is refused.
                'configuration_required': mode == 'hardware' and not self.matches_policy(state['configuration']),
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
        # Four-role diffs are large: list fewer (the newest) rather than overflow the reply.
        while result['pending'] and len(json.dumps(result).encode()) > MAX_READBACK: del result['pending'][0]
        return result

    def propose(self, spec):
        spec = validate_spec(spec, self.worker.channels)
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
            path.write_text(json.dumps(compile_graph(proposal['configuration'], self.worker.evidence / 'configuration-validation.f32', protection, self.worker.channels), allow_nan=False))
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
                self.state, self.reset_reason = saved, None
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
