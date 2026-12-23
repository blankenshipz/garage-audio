"""DSP control in worker mode: EQ, level, delay, crossover, snapshots, presets, A/B and speaker identify.

Every change goes to the device worker through the dashboard, as propose, validate and apply. What a
change does to the accepted configuration is decided by ``control_bridge.ControlBridge``, the code
behind the canonical MCP server and the dashboard, so the same request gives the same configuration
everywhere. This module adds the operator's own (tighter) ``limits``, the error codes of this server
and, with ``require_approval``, the reviewed apply (``audio.config.apply``) instead of the direct one.

Snapshots live in the dashboard's private state directory, so those tools are forwarded to it.

Nothing here can loosen a speaker-safety limit: a configuration has no field for the protection
limiter, every value is checked against ``audio_config``'s cut-only limits before it is sent, and the
device worker checks it again.
"""
import copy
import re
from pathlib import Path

from .. import audio_config, dsp_model
from ..audio_measure import IDENTIFY_MAX_DBFS
from ..capability_registry import BOUNDS, CapabilityError
from ..control_bridge import DEFAULT_LEVEL_DBFS, WORKER_HINTS, ControlBridge
from . import approval, measure_io, room, safety
from .backups import atomic_write_json, read_json
from .errors import OpsError, SafetyError

AB_FILE = 'ab-compare.json'
AB_NAMES = {'a': 'the configuration before the change', 'b': 'the changed configuration'}
FILTER_NAME = re.compile(r'([a-z0-9_]+)_correction_([0-9]{1,2})')
FILTER_FIELDS = ('type', 'freq', 'q', 'gain')
SUB_CROSSOVER = ('frequency_hz', 'mains_highpass_hz', 'sub_lowpass_hz')
BIAMP_CROSSOVER = ('tweeter_highpass_hz', 'woofer_lowpass_hz', 'crossover_type')
# One dashboard call that reads, validates and applies takes longer than a single worker operation.
COMPOSITE_TIMEOUT = 60.0
TAKES_EFFECT = 'at the next Play (the worker halts playback on apply and compiles the new graph then)'
# Refusals by a speaker-safety limit; every tool here reports them as ``safety_limit``.
LIMIT_CODES = frozenset({'out_of_range', 'outside_safe_limits', 'tweeter_below_protection_floor'})
UNAVAILABLE_CODES = frozenset({'service_unavailable', 'audio_unavailable', 'authentication_required'})
# The bridge's advice names tools of the canonical server; these are the ones an ops client has.
ADVICE = {
    'dsp_revert': 'room_revert_correction', 'dsp_status': 'dsp_get_config', 'system_status': 'get_status',
    'playback_stop': 'ma_stop_playback', 'measurement_abort': 'measure_abort',
    'audio_layout_apply': 'audio_layout_apply (a tool of the Garage Audio MCP server)',
    'audio_crossover_set': 'dsp_set_crossover', 'audio_biamp_crossover_set': 'dsp_set_crossover',
    'audio_preset_list': 'dsp_preset_list', 'speaker_identify': 'dsp_identify_speaker',
    'system_capabilities': 'the description of this tool',
}


def advice(text):
    return re.sub(r'[a-z]+(?:_[a-z]+)+', lambda match: ADVICE.get(match.group(), match.group()), text)


# ---- errors --------------------------------------------------------------------------------
def _refusal(error, measuring=False):
    """A worker refusal as the error an ops client acts on; any other error is returned unchanged."""
    if error.code != 'worker_rejected':
        return error
    reason = error.details.get('reason')
    if reason in ('stale_proposal', 'unknown_proposal'):
        return _stale()
    known = measure_io.worker_refusal(error) if measuring else room._worker_refusal(error)
    if known is not error or reason not in WORKER_HINTS:
        return known
    return OpsError(error.code, f'{error.message}. {advice(WORKER_HINTS[reason])}', **error.details)


def _stale():
    return OpsError('stale_proposal', 'another change to the worker configuration happened at the same time; nothing '
                    'was applied. Read dsp_get_config, then call the tool again', reason='stale_proposal')


def _translated(error):
    """A ``CapabilityError`` of the bridge or the dashboard as an ``OpsError``."""
    details = dict(error.details)
    if error.requirements:
        details['requirements'] = [advice(item) for item in error.requirements if isinstance(item, str)]
    if error.code in LIMIT_CODES:
        out = SafetyError(error.message)
        details['reason'] = error.code
    elif error.code in UNAVAILABLE_CODES:
        out = OpsError('worker_unavailable', error.message)
        details['cause'] = error.code
    else:
        out = OpsError('invalid_argument' if error.code == 'invalid_arguments' else error.code, error.message)
    out.details.update(details)  # not as keyword arguments: any key may occur
    return out


def _reply_error(reply):
    """The error in a dashboard reply as ``CapabilityError``. Another process wrote it: check every part."""
    error = reply.get('error') if isinstance(reply.get('error'), dict) else {}
    code, message = error.get('code'), error.get('message')
    details = error.get('details') if isinstance(error.get('details'), dict) else {}
    reason = details.get('reason', error.get('reason'))
    if code == 'audio_operation_rejected':
        reason = reason if isinstance(reason, str) and re.fullmatch('[a-z0-9_]{1,64}', reason) else None
        return _refusal(OpsError('worker_rejected', 'the device worker refused the operation'
                                 + (f' ({reason})' if reason else ''), reason=reason))
    if not isinstance(code, str) or not re.fullmatch('[a-z0-9_.-]{1,80}', code):
        code = 'service_unavailable'
    requirements = error.get('requirements')
    return _translated(CapabilityError(code, message if isinstance(message, str) and message else
                                       'the dashboard refused the operation',
                                       requirements if isinstance(requirements, list) else (), **details))


# ---- the bridge ----------------------------------------------------------------------------
class _AwaitingApproval(Exception):
    """``require_approval``: the worker holds the validated proposal until a human approves it."""


class WorkerBridge(ControlBridge):
    """The shared DSP logic on this server's worker client, for one tool call.

    It remembers the proposal it made, for the reply and the undo, and refuses when the accepted
    configuration changes between its first read and the proposal: a change built on an older
    configuration would silently undo the newer one.
    """

    def __init__(self, ctx):
        super().__init__(self._forward, environ={}, clock=ctx.clock)
        self.ctx, self.client = ctx, approval.worker(ctx)
        self.base = self.proposal = self.applied = None
        self.lost_reply = False

    def tool(self, name, arguments):
        """One tool of the canonical server, with its own argument schema checked first."""
        spec, arguments = self.registry.validate(name, arguments)
        return getattr(self, 'do_' + spec.name)(**arguments)

    def _seen(self, revision):
        if self.base is None:
            self.base = revision
        elif revision != self.base:
            raise _stale()

    def _forward(self, operation, arguments):
        if not operation.startswith('audio.'):  # saved profiles: a list, or a record of the dashboard
            reply = self.client.envelope(operation, arguments)
            if not reply['ok']:
                raise _reply_error(reply)
            return reply
        applying = operation == 'audio.config.apply_direct'
        if applying and self.ctx.config.require_approval:
            operation = 'audio.config.apply'
        try:
            result = self.client.call(operation, arguments)
        except OpsError as error:
            if applying and error.code == 'worker_rejected' and error.details.get('reason') == 'approval_required':
                raise _AwaitingApproval from None
            if applying and error.code != 'worker_rejected':
                result = room._read_back(self.ctx, error, self.proposal['proposal_id'],
                                         self.proposal['configuration'], self.base)
                self.lost_reply = True
            else:
                raise _refusal(error, operation.startswith('audio.measure.')) from None
        if operation == 'audio.config.get':
            self._seen(result.get('revision'))
        elif operation == 'audio.config.propose':
            self._seen(result.get('base_revision', self.base))
            self.proposal = {**copy.deepcopy(arguments), 'proposal_id': result.get('proposal_id'),
                             'diff': result.get('diff')}
        elif applying:
            self.applied = result
        return {'ok': True, 'result': result, 'error': None}

    # ---- EQ, one filter at a time ------------------------------------------------------------
    def eq(self, edit):
        """Rewrite the correction of single speakers. ``edit(spec)`` returns {role: filters}."""
        out = {}

        def mutate(spec, protection):
            edited = edit(spec)
            for role, filters in edited.items():
                converted = dsp_model.peq_to_worker_spec(role, filters, spec, protection)
                room._compatible(converted['incompatibilities'])
                spec = converted['spec']
            out['filters'] = {label: [{'filter': f'{label}_correction_{index}', **item}
                                      for index, item in enumerate(spec.get('correction', {}).get(label, []))]
                              for label in (_label(spec, role) for role in edited)}
            return spec
        return {**self._change(mutate), **out}

    # ---- A/B ---------------------------------------------------------------------------------
    def editable_state(self):
        state = self._dsp_state()
        self._editable(state)
        return state


def _label(spec, role):
    """The name the configuration, and so its compiled filters, use for a speaker role."""
    return role if 'outputs' in spec else audio_config.LEGACY_ROLES[role]


def _run(function, *args):
    try:
        return function(*args)
    except CapabilityError as error:
        raise _translated(error) from None


def _change(ctx, tool, function):
    """Run ``function(bridge)``, which changes the accepted configuration, and report it like
    ``room_apply_correction`` does. The caller holds ``ctx.exclusive()``."""
    bridge = WorkerBridge(ctx)
    try:
        result = _run(function, bridge)
    except _AwaitingApproval:
        identity = bridge.proposal['proposal_id']
        return {'ok': False, 'status': 'awaiting_human_approval', 'worker_proposal_id': identity,
                'diff': bridge.proposal['diff'], 'command': approval.command('apply', identity),
                'where': approval.WHERE,
                'next': f'Show the user the diff and the command. After they ran it, call {tool} again with the '
                        'same arguments.'}
    extra = {key: result[key] for key in ('filters', 'alignment', 'crossover', 'floor_hz', 'lowered', 'preset', 'notes')
             if key in result}
    if not result['changed']:
        return {'ok': True, 'status': 'unchanged', 'config_revision': result['revision'], 'diff': {}, **extra,
                'note': 'the accepted worker configuration already equals this request'}
    out = _applied(ctx, bridge.proposal['proposal_id'], result['revision'], bridge.proposal['diff'],
                   room._trial_reply(bridge.applied))
    if bridge.lost_reply:
        extra['notes'] = [*extra.get('notes', []), 'The reply to the apply was lost; the worker configuration was '
                                                   'read back and it is this change.']
    return {**out, **extra}


def _applied(ctx, identity, revision, diff, seconds):
    out = {'ok': True, 'status': 'applied', 'worker_proposal_id': identity, 'config_revision': revision, 'diff': diff,
           'takes_effect': TAKES_EFFECT, 'trial_expires_in_seconds': seconds, 'physically_verified': False}
    undo = 'room_revert_correction with worker_proposal_id'
    out['next'] = (f'Applied and kept. Press Play and listen. {undo} undoes it.' if seconds is None else
                   f'This is a trial: within {seconds:g} s listen, then room_confirm_correction with '
                   f'worker_proposal_id keeps it. {undo} undoes it. Without a confirm the worker reverts by itself.')
    return out


def _locked_change(ctx, tool, function):
    approval.worker(ctx)  # legacy mode is refused before the lock creates anything
    with ctx.exclusive():
        return _change(ctx, tool, function)


# ---- EQ, level and delay -------------------------------------------------------------------
def _check_policy(ctx, filters):
    """The operator's own limits; the worker's limits are checked with the whole configuration."""
    policy = ctx.config.policy
    if len(filters) > policy.max_filters_per_channel:
        raise SafetyError(f'{len(filters)} filters are more than limits.max_filters_per_channel',
                          parameter='filters', maximum=policy.max_filters_per_channel)
    for item in filters:
        safety.check_freq(policy, item.get('freq'))
        safety.check_q(policy, item.get('q'))
        safety.check_gain(policy, item.get('gain'))


def _roles(spec, name):
    roles = dsp_model.speakers(spec, name)
    if not roles:
        raise OpsError('channel_not_routed', f'the active layout drives no speaker {name}',
                       routed=list(dsp_model.alignment_of(spec)))
    return roles


def update_peq(ctx, args):
    """Change one correction filter, add one, or replace the whole list of a channel."""
    name, channel, items = args.get('filter'), args.get('channel'), args.get('filters')
    given = {key: args[key] for key in FILTER_FIELDS if key in args}
    index = None
    if items is not None:
        if name is not None or given or channel is None:
            raise OpsError('invalid_argument', 'filters replaces the whole EQ of a channel: give it with channel and '
                           'without filter, type, freq, q and gain')
        _check_policy(ctx, items)
    elif name is not None:
        match = FILTER_NAME.fullmatch(name)
        if match is None:
            raise OpsError('not_found', f'the device worker has no filter {name}: its EQ filters are named '
                           '<speaker>_correction_<number>, for example left_correction_0. To add a filter, leave '
                           'filter out and give channel, freq, q and gain')
        target, index = match.group(1), int(match.group(2))
        if not given:
            raise OpsError('invalid_argument', 'give at least one of type, freq, q and gain')
    elif channel is None:
        raise OpsError('invalid_argument', 'give filter to change a filter, or channel to add one')
    if name is None:
        target = channel
        if items is None and not {'freq', 'q', 'gain'} <= set(given):
            raise OpsError('invalid_argument', 'adding a PEQ filter needs channel, freq, q and gain')

    def edit(spec):
        roles = _roles(spec, target)
        if name is not None and channel is not None and roles != dsp_model.speakers(spec, channel):
            raise OpsError('invalid_argument', f'filter {name} does not belong to channel {channel}')
        if items is not None:
            return {role: items for role in roles}
        out = {}
        for role in roles:
            filters = copy.deepcopy(spec.get('correction', {}).get(_label(spec, role), []))
            if index is None:
                filters.append(dict(given))
            elif index < len(filters):
                filters[index].update(given)
            else:
                raise OpsError('not_found', f'{target} has {len(filters)} EQ filters, so there is no {name}; leave '
                               'filter out and give channel to add one', filters=len(filters))
            out[role] = filters
        if index is not None and len({str(filters[index]) for filters in out.values()}) > 1:
            raise OpsError('invalid_argument', f'{target} drives several speakers with different filters; name one of '
                           'them', speakers=roles)
        for filters in out.values():
            _check_policy(ctx, filters if index is None else [filters[index]])
        return out

    return _locked_change(ctx, 'dsp_update_peq', lambda bridge: bridge.eq(edit))


def _align(ctx, tool, channel, field, value):
    return _locked_change(ctx, tool, lambda bridge: bridge.tool(
        'audio_speaker_align_set', {'speakers': {channel: {field: value}}}))


def set_delay(ctx, args):
    value = safety.check_delay_ms(ctx.config.policy, args['delay_ms'])
    return _align(ctx, 'dsp_set_channel_delay', args['channel'], 'delay_ms', value)


def set_channel_gain(ctx, args):
    value = safety.check_channel_gain(ctx.config.policy, args['gain_db'])
    return _align(ctx, 'dsp_set_channel_gain', args['channel'], 'trim_db', value)


# ---- crossover -----------------------------------------------------------------------------
def set_crossover(ctx, args):
    sub, biamp = ([key for key in keys if key in args] for keys in (SUB_CROSSOVER, BIAMP_CROSSOVER))
    if sub and biamp:
        raise OpsError('invalid_argument', 'give the corners of a subwoofer crossover or those of a bi-amp crossover, '
                       'not both', subwoofer=sub, bi_amp=biamp)
    name = 'audio_biamp_crossover_set' if biamp else 'audio_crossover_set'
    return _locked_change(ctx, 'dsp_set_crossover', lambda bridge: bridge.tool(name, args))


# ---- snapshots (kept by the dashboard) -------------------------------------------------------
def _dashboard(ctx, name, args):
    """One tool of the dashboard itself, with its result."""
    client = approval.worker(ctx)
    try:
        reply = client.envelope(name, args, timeout=max(COMPOSITE_TIMEOUT, ctx.config.worker_timeout))
    except OpsError as error:
        if error.details.get('cause') == 'no_reply' and name != 'dsp_snapshot_list':
            raise OpsError(error.code, f'{error.message}. It is unknown whether {name} was carried out: read '
                           'dsp_snapshot_list and dsp_get_config', **{**error.details, 'outcome': 'unknown'}) from None
        raise
    if not reply['ok']:
        raise _reply_error(reply)
    if not isinstance(reply.get('result'), dict):
        raise OpsError('worker_unavailable', 'the dashboard answered without a result', cause='invalid_reply')
    return reply['result']


def snapshot_list(ctx, _args=None):
    return _dashboard(ctx, 'dsp_snapshot_list', {})


def snapshot_save(ctx, args):
    return {'ok': True, **_dashboard(ctx, 'dsp_snapshot_save', args)}


def snapshot_delete(ctx, args):
    return {'ok': True, **_dashboard(ctx, 'dsp_snapshot_delete', args)}


def _direct_only(ctx, tool, instead):
    if ctx.config.require_approval:
        raise OpsError('not_available_with_approval', f'{tool} has no reviewed form: it would be carried out '
                       f'directly, which require_approval forbids. {instead}', tool=tool)


def snapshot_restore(ctx, args):
    approval.worker(ctx)
    _direct_only(ctx, 'dsp_snapshot_restore', 'Set the values with the other dsp_* tools, or ask the user to restore '
                 'the snapshot on the dashboard.')
    with ctx.exclusive():
        result = _dashboard(ctx, 'dsp_snapshot_restore', args)
        extra = {'snapshot': result.get('snapshot')}
        if not result.get('changed'):
            return {'ok': True, 'status': 'unchanged', 'config_revision': result.get('revision'), 'diff': {}, **extra,
                    'note': 'the accepted worker configuration already equals this snapshot'}
        try:  # the dashboard does not name its proposal, which is what an undo needs
            state = approval.call(ctx, 'audio.config.get')
        except OpsError:
            state = {}
        identity = state.get('proposal_id') if state.get('revision') == result.get('revision') else None
        out = _applied(ctx, identity, result.get('revision'), result.get('diff'), None)
        if identity is None:
            out['next'] = ('Applied and kept, but its worker_proposal_id could not be read. proposal_id in '
                           'dsp_get_config is what room_revert_correction needs.')
        return {**out, **extra}


# ---- presets -------------------------------------------------------------------------------
def preset_list(ctx, _args=None):
    return _run(WorkerBridge(ctx).do_audio_preset_list)


def preset_apply(ctx, args):
    return _locked_change(ctx, 'dsp_preset_apply', lambda bridge: bridge.tool('audio_preset_apply', args))


# ---- A/B comparison ------------------------------------------------------------------------
def _ab_path(ctx):
    return Path(ctx.config.state_dir) / AB_FILE


def _ab_load(ctx):
    """{'a': digest, 'b': digest} of the open comparison, or None (also when the note is damaged)."""
    try:
        value = read_json(_ab_path(ctx))
    except (OSError, ValueError, OpsError):
        return None
    usable = isinstance(value, dict) and set(value) == {'a', 'b'} and all(isinstance(v, str) for v in value.values())
    return value if usable else None


def ab_compare(ctx, args):
    """Switch between the configuration before the last change (A) and the changed one (B).

    The worker keeps exactly one earlier configuration, so A and B are always its active and previous
    one. The note in ``state_dir`` only remembers which is which; when the worker no longer has this
    pair, the comparison is over and nothing is applied.
    """
    action = args['action']
    approval.worker(ctx)
    with ctx.exclusive():
        state = _run(WorkerBridge(ctx).editable_state)
        active, other = (audio_config.digest(state[key]) if isinstance(state.get(key), dict) else None
                         for key in ('configuration', 'previous'))
        pair = _ab_load(ctx)
        current = pair is not None and other is not None and {active, other} == set(pair.values())
        if action == 'start':
            if other is None:
                raise OpsError('nothing_to_compare', 'there is no earlier configuration to compare with; make one DSP '
                               'change first')
            if not current:
                pair = {'a': other, 'b': active}
                atomic_write_json(_ab_path(ctx), pair)
        elif pair is None:
            raise OpsError('no_comparison', 'no A/B comparison is open; call dsp_ab_compare with action start first')
        elif not current:
            _ab_path(ctx).unlink(missing_ok=True)
            raise OpsError('comparison_changed', 'the worker configuration was changed outside this comparison, so it '
                           'is over; nothing was applied. Start a new one')
        playing = 'a' if active == pair['a'] else 'b'
        diff = dsp_model.diff_specs(state['previous'], state['configuration'])  # inactive -> active
        out = {'ok': True, 'status': 'unchanged', 'config_revision': state.get('revision')}
        if action == 'toggle' or (action == 'revert' and playing == 'b'):
            def swap(bridge):
                bridge._seen(state.get('revision'))  # exactly the pair checked above
                return bridge.tool('audio_ab_compare', {'action': 'swap'})
            out = _change(ctx, 'dsp_ab_compare', swap)
            if not out['ok']:
                return {**out, 'action': action, 'active': playing}
            playing, diff = 'b' if playing == 'a' else 'a', out['diff']
        ended = action in ('keep', 'revert')
        if ended:
            _ab_path(ctx).unlink(missing_ok=True)
        out.update(action=action, active=playing, active_is=AB_NAMES[playing], comparison_open=not ended, diff=diff,
                   loudness_matched=False)
        if not ended:
            out['next'] = ('Press Play and listen; toggle switches to the other one. keep ends the comparison with the '
                           'active one, revert ends it with A. Levels are not matched, and the louder one often seems '
                           'better.')
        return out


# ---- speaker identify ----------------------------------------------------------------------
def identify_speaker(ctx, args):
    """Three short tones on one speaker. The worker picks the frequency; no argument can."""
    approval.worker(ctx)
    ceiling = min(IDENTIFY_MAX_DBFS, ctx.config.measure_policy.sweep_level_max_dbfs)
    level = safety.check_range('level_dbfs', args.get('level_dbfs', min(DEFAULT_LEVEL_DBFS, ceiling)),
                               BOUNDS['identify_level_dbfs'][0], ceiling)
    _direct_only(ctx, 'dsp_identify_speaker', 'Use measure_level_check or measure_sweep, which ask for approval.')
    with ctx.exclusive():
        run = _run(WorkerBridge(ctx).tool, 'speaker_identify', {'speaker': args['speaker'], 'level_dbfs': level})
    return {'ok': True, 'status': 'playing', **run, 'level_dbfs': level,
            'next': 'Ask the user which speaker they heard. measure_abort stops the tones.'}
