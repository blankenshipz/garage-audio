"""CamillaDSP tools: read config/levels, bounded volume/mute and filter edits, backups and restore.

Every change goes through ``apply_config``: under the cross-process write lock it
reads the active config, builds the new one, rejects any *new* speaker-protection
violation, asks CamillaDSP to validate it, saves a backup of the config being
replaced (atomic, timestamped, bounded retention), applies it and reads it back.

This websocket path is the LEGACY path (native installs without the device worker). In worker
mode (``worker.url`` set) the device worker is the only DSP writer: ``dsp_update_peq``,
``dsp_set_channel_delay`` and ``dsp_set_channel_gain`` go to it (worker_dsp.py), the other writes
here are refused and the read tools report ``private_by_design``.

A change applies at once and stays; ``dsp_restore_backup`` undoes it. EQ and channel gain are
cut-only, and no write may remove or weaken an active protection limiter.

With ``require_approval`` every configuration write, unmute and volume increase needs a valid
root-held ``dsp`` approval record (approval.py), and a configuration write is a *trial*: it is noted
in ``state_dir/pending-dsp.json`` before it is sent and, unless ``dsp_confirm_change`` is called within
``limits.confirm_seconds``, the configuration from before the first unconfirmed write is restored
(by a timer, by the next write, or at server start).
"""
import copy
import errno
import logging
import math
import os
import re
import threading
from pathlib import Path

from . import approval, safety
from .backups import ID_PATTERN, atomic_write_json, read_json
from .errors import OpsError, SafetyError

LOG = logging.getLogger('garage_audio.ops_mcp')
NAME_PATTERN = re.compile(r'^[A-Za-z0-9_-]{1,64}$')
OPS_PREFIX = 'ops_'
PENDING_FILE = 'pending-dsp.json'
RETRY_SECONDS = 5.0
# Reading a backup failed for a reason that passes: not a sign that the backup is gone or damaged.
TRANSIENT_ERRNOS = (errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.EIO, errno.EINTR, errno.EAGAIN)
WORKER_TOOLS = ('Use room_propose_peq / room_propose_alignment, then room_apply_correction; '
                'room_revert_correction undoes it and tuning_status shows the state.')
PRIVATE_NOTE = ('Worker mode: the CamillaDSP websocket is private to the device worker by design, so there is no '
                'live DSP readback here. The accepted configuration below is what the worker compiles at the '
                'next Play.')


def _worker_view(ctx, operation):
    """What the dsp_get_* tools return in worker mode instead of a websocket error."""
    return {'dsp_evidence': 'private_by_design', 'mode': 'worker', 'note': PRIVATE_NOTE,
            'worker': _try(lambda: approval.call(ctx, operation))}


def channel_index(ctx, channel, config=None):
    """Pipeline output index for ``channel``.

    With the live ``config``: when it has the worker-compiled ``route`` mixer, the index
    must be one of that mixer's destinations. A filter on an unrouted output would be
    silently inert (e.g. the 0/1/2 map on a graph that routes outputs 3/4/5 as 2/3/4).
    Graphs without a ``route`` mixer (legacy native installs) are not checked.
    """
    index = ctx.config.channels.get(channel)
    if index is None:
        raise OpsError('channel_not_mapped', f'camilladsp.channels.{channel} is not configured; map left/right/sub '
                       'to pipeline output channel indexes first')
    route = ((config or {}).get('mixers') or {}).get('route')
    if isinstance(route, dict) and isinstance(route.get('mapping'), list):
        routed = sorted(row.get('dest') for row in route['mapping']
                        if isinstance(row, dict) and type(row.get('dest')) is int)
        if index not in routed:
            raise OpsError('channel_not_routed', f'camilladsp.channels.{channel} = {index} is not a destination of '
                           f'the live route mixer (routed output indexes: {routed}); fix camilladsp.channels',
                           routed=routed)
    return index


def _step_channels(step):
    if isinstance(step.get('channels'), list):
        return step['channels']
    if isinstance(step.get('channel'), int):
        return [step['channel']]
    return None


def summarize(config):
    filters = config.get('filters') or {}
    pipeline = config.get('pipeline') or []
    devices = config.get('devices') or {}
    return {
        'title': config.get('title'), 'samplerate': devices.get('samplerate'),
        'capture_channels': (devices.get('capture') or {}).get('channels'),
        'playback_channels': (devices.get('playback') or {}).get('channels'),
        'filters': {name: {'type': f.get('type'), 'parameters': f.get('parameters')} for name, f in filters.items()
                    if isinstance(f, dict)},
        'mixers': config.get('mixers') or {},
        'pipeline': pipeline,
    }


def active_config(ctx, _args=None):
    if ctx.config.worker_mode:
        return _worker_view(ctx, 'audio.config.get')
    config = ctx.clients.camilla.get_config()
    return {'config': config, 'limit_violations': safety.audit_config(ctx.config.policy, config),
            'channel_map': ctx.config.channels}


def filters_and_pipeline(ctx, _args=None):
    if ctx.config.worker_mode:
        return _worker_view(ctx, 'audio.config.get')
    config = ctx.clients.camilla.get_config()
    value = summarize(config)
    value['channel_map'] = ctx.config.channels
    value['limit_violations'] = safety.audit_config(ctx.config.policy, config)
    return value


def _try(fn):
    try:
        return fn()
    except OpsError as error:
        return {'error': error.payload()}


def levels(ctx, _args=None):
    if ctx.config.worker_mode:
        return _worker_view(ctx, 'audio.status')
    cam = ctx.clients.camilla
    return {'state': _try(cam.get_state), 'signal_levels': _try(cam.get_signal_levels),
            'peaks_since_start': _try(cam.get_peaks_since_start), 'clipped_samples': _try(cam.get_clipped_samples),
            'processing_load': _try(cam.get_processing_load), 'volume_db': _try(cam.get_volume),
            'mute': _try(cam.get_mute), 'volume_ceiling_db': ctx.config.policy.volume_ceiling_db,
            'note': 'Levels are dBFS. clipped_samples counts samples clipped since CamillaDSP started; a rising '
                    'count means reduce gain/boost or main volume.'}


def _snapshot_volume(ctx):
    cam = ctx.clients.camilla
    volume = _try(cam.get_volume)
    mute = _try(cam.get_mute)
    return (volume if isinstance(volume, (int, float)) and not isinstance(volume, bool) else None,
            mute if isinstance(mute, bool) else None)


def _backup(ctx, config, tool, reason):
    volume, mute = _snapshot_volume(ctx)
    trial = pending(ctx) or {}
    protect = tuple(trial[key] for key in ('backup_id', 'expired_backup_id') if key in trial)
    record = ctx.backups.save({'tool': tool, 'reason': reason, 'config': config, 'volume_db': volume, 'mute': mute},
                              protect=protect)
    return record['id']


# ---- legacy dead-man: an unconfirmed configuration write is restored ---------------------
def _pending_path(ctx):
    return Path(ctx.config.state_dir) / PENDING_FILE


def _is_backup_id(value):
    return isinstance(value, str) and ID_PATTERN.fullmatch(value) is not None


def _load_pending(ctx):
    """(record or None, damaged). A record is usable as long as its ``backup_id`` is valid.

    ``deadline`` is None when it is missing or not a finite number: see ``_remaining``.
    """
    try:
        value = read_json(_pending_path(ctx))
    except FileNotFoundError:
        return None, False
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.EISDIR):
            return None, True
        # It may well be there: never treat a read problem as "no trial".
        raise OpsError('trial_unreadable', 'the record of the unconfirmed DSP change cannot be read; retry',
                       reason=type(error).__name__) from None
    except (OpsError, ValueError):
        return None, True
    if not isinstance(value, dict) or not _is_backup_id(value.get('backup_id')):
        return None, True
    deadline, changes, tool = value.get('deadline'), value.get('changes'), value.get('tool')
    try:
        finite = type(deadline) in (int, float) and math.isfinite(deadline)
    except OverflowError:
        finite = False
    record = {'backup_id': value['backup_id'], 'deadline': deadline if finite else None,
              'changes': changes if type(changes) is int and changes > 0 else 1,
              'tool': tool if isinstance(tool, str) else None}
    if _is_backup_id(value.get('expired_backup_id')):
        record['expired_backup_id'] = value['expired_backup_id']
    return record, False


def pending(ctx):
    """The unconfirmed-change record ({backup_id, deadline, tool, changes}) or None."""
    return _load_pending(ctx)[0]


def _set_aside_damaged(ctx):
    """Caller holds ctx.exclusive(). Without a valid backup_id nobody knows what to restore."""
    path = _pending_path(ctx)
    LOG.error('dead-man: %s is damaged, so an unconfirmed DSP change may stay; it is kept as %s.invalid. '
              'dsp_list_backups shows the earlier configurations', path.name, path.name)
    try:
        os.replace(path, path.with_name(path.name + '.invalid'))
    except OSError as error:
        LOG.error('dead-man: %s could not be renamed (%s)', path.name, type(error).__name__)


def _remaining(ctx, record):
    """Seconds left, at most the window; None when the deadline is unusable and must be rewritten.

    A deadline further away than the window means that the clock was set back.
    """
    if record['deadline'] is None:
        return None
    window = ctx.config.policy.confirm_seconds
    remaining = record['deadline'] - ctx.clock()
    return None if remaining > window + 1.0 else min(remaining, window)


def _cancel_timer(ctx):
    timer = getattr(ctx, '_dsp_revert_timer', None)
    if timer is not None:
        timer.cancel()
        ctx._dsp_revert_timer = None


def _clear_pending(ctx):
    try:
        _pending_path(ctx).unlink()
    except FileNotFoundError:
        pass
    _cancel_timer(ctx)


def _arm(ctx, seconds):
    _cancel_timer(ctx)
    timer = threading.Timer(max(0.1, seconds) + 0.5, _timer_fired, [ctx])
    timer.daemon = True
    ctx._dsp_revert_timer = timer
    timer.start()


def _arm_retry(ctx):
    """After a failed restore: try again soon, unless there is certainly no trial any more."""
    try:
        owed = pending(ctx) is not None
    except OpsError:
        owed = True
    if owed:
        _arm(ctx, RETRY_SECONDS)


def _timer_fired(ctx):
    try:
        resume_trial(ctx)
    except OpsError as error:
        LOG.warning('dead-man restore failed (%s); retrying', error.code)
    except Exception:  # noqa: BLE001 - a timer thread must never die silently with a trial pending
        LOG.exception('dead-man restore failed unexpectedly; retrying')


def _note_pending(ctx, backup_id, tool):
    """Caller holds ctx.exclusive(). The first unconfirmed write fixes what an expiry restores."""
    window = ctx.config.policy.confirm_seconds
    current = pending(ctx)
    record = {'backup_id': current['backup_id'] if current else backup_id,
              'deadline': round(ctx.clock() + window, 3), 'tool': tool,
              'changes': current['changes'] + 1 if current else 1}
    atomic_write_json(_pending_path(ctx), record)
    _arm(ctx, window)
    return record


def _put_back_pending(ctx, previous):
    """Caller holds ctx.exclusive(). Undo ``_note_pending`` for a write that was not applied."""
    try:
        if previous is None:
            _clear_pending(ctx)
        else:
            atomic_write_json(_pending_path(ctx), previous)
            remaining = _remaining(ctx, previous)
            _arm(ctx, ctx.config.policy.confirm_seconds if remaining is None else remaining)
    except OSError as error:
        # The newer record restores the same configuration, only later.
        LOG.warning('dead-man: the earlier trial record could not be put back (%s)', type(error).__name__)


def _save_expired(ctx, record):
    """Back up the configuration an expired trial leaves behind, once however often the restore is retried."""
    ident = record.get('expired_backup_id')
    if ident is not None:
        try:
            ctx.backups.get(ident)
            return ident
        except OpsError:
            pass
    ident = _backup(ctx, ctx.clients.camilla.get_config(), 'dsp_trial_expired',
                    f"unconfirmed change expired; restoring {record['backup_id']}")
    try:
        atomic_write_json(_pending_path(ctx), dict(record, expired_backup_id=ident))
    except OSError as error:  # the restore matters more than this note
        LOG.warning('dead-man: the trial record could not be updated (%s)', type(error).__name__)
    return ident


def _baseline(ctx, record):
    """The configuration to restore, or None when its backup was removed or damaged from outside."""
    try:
        config = ctx.backups.get(record['backup_id']).get('config')
    except OpsError as error:
        if (error.code not in ('not_found', 'unreadable', 'invalid_id', 'state_too_large')
                or getattr(error.__context__, 'errno', None) in TRANSIENT_ERRNOS):
            raise
        return None
    return config if isinstance(config, dict) else None


def revert_expired(ctx):
    """Dead-man: restore the configuration from before the unconfirmed change(s) once the window passed.

    Called by the timer, before every write and at server start (``resume_trial``, so a restart inside
    the window still restores). Needs no approval: it only returns to the earlier state.
    """
    if ctx.config.worker_mode:
        return {'reverted': False, 'pending': False}
    record, damaged = _load_pending(ctx)
    if record is None and not damaged:
        return {'reverted': False, 'pending': False}
    remaining = None if damaged else _remaining(ctx, record)
    if remaining is not None and remaining > 0:
        return {'reverted': False, 'pending': True, 'seconds_remaining': round(remaining, 1)}
    with ctx.exclusive():
        record, damaged = _load_pending(ctx)  # re-read under the lock: a confirm may have won
        if damaged:
            _set_aside_damaged(ctx)
        if record is None:
            return {'reverted': False, 'pending': False}
        remaining = _remaining(ctx, record)
        if remaining is None:
            # Written down, so that the deadline cannot slide again.
            remaining = ctx.config.policy.confirm_seconds
            record['deadline'] = round(ctx.clock() + remaining, 3)
            atomic_write_json(_pending_path(ctx), record)
            LOG.warning('dead-man: the trial deadline was unusable (clock set back?); it is now in %.0f s', remaining)
        if remaining > 0:
            return {'reverted': False, 'pending': True, 'seconds_remaining': round(remaining, 1)}
        config = _baseline(ctx, record)
        if config is None:
            _clear_pending(ctx)
            LOG.error('dead-man: backup %s is gone; nothing restored', record['backup_id'])
            return {'reverted': False, 'pending': False, 'error': 'the backup to restore is missing'}
        replaced = _save_expired(ctx, record)
        ctx.clients.camilla.set_config(copy.deepcopy(config))
        _clear_pending(ctx)
    LOG.info('dead-man: unconfirmed DSP change expired; restored backup %s', record['backup_id'])
    return {'reverted': True, 'pending': False, 'restored_from': record['backup_id'], 'backup_id': replaced}


def resume_trial(ctx):
    """Restore an expired trial, or arm the timer for the rest of its window (server start and timer).

    On an error a retry is armed and the error is raised for the caller to log.
    """
    try:
        outcome = revert_expired(ctx)
    except Exception:
        _arm_retry(ctx)
        raise
    if outcome['pending']:
        _arm(ctx, outcome['seconds_remaining'])
    return outcome


def confirm_change(ctx, _args=None):
    """Keep the unconfirmed configuration change(s). Too late means restored, not kept."""
    approval.legacy_only(ctx, 'dsp_confirm_change', 'Use room_confirm_correction.')
    outcome = revert_expired(ctx)
    if outcome.get('reverted'):
        raise OpsError('trial_expired', 'the confirmation window had passed: the earlier configuration was '
                       'restored', restored_from=outcome['restored_from'])
    with ctx.exclusive():
        record = pending(ctx)
        if record is None:
            raise OpsError('no_trial_pending', 'no unconfirmed DSP change is pending; applied changes already stay')
        _clear_pending(ctx)
    return {'ok': True, 'confirmed': True, 'changes': record.get('changes'),
            'rollback': f"dsp_restore_backup with backup_id={record['backup_id']} returns to the state before"}


def trial_view(ctx):
    try:
        record = None if ctx.config.worker_mode else pending(ctx)
    except OpsError as error:
        return {'error': error.payload()}
    if record is None:
        return None
    remaining = _remaining(ctx, record)
    if remaining is None:
        remaining = ctx.config.policy.confirm_seconds
    return {'backup_id': record['backup_id'], 'changes': record.get('changes'),
            'seconds_remaining': max(0.0, round(remaining, 1)),
            'confirm': 'dsp_confirm_change keeps it; otherwise the earlier configuration is restored'}


def apply_config(ctx, tool, reason, mutate, whole_config=False):
    """Backup-then-apply a config change built by ``mutate(config_copy)``.

    Legacy path only. With ``require_approval`` it needs a valid root-held ``dsp`` approval record and
    starts (or extends) the dead-man trial.

    ``whole_config=True`` is for writes that replace the configuration with one not
    derived from the live config (restore): every filter, processor, pipeline step and
    section in it must be boundable and inside the hard caps, not only the filters that
    differ from live (see ``safety.audit_config``).
    """
    approval.legacy_only(ctx, tool, WORKER_TOOLS)
    approval.require_dsp(ctx, f'{tool} (a DSP configuration write)')
    revert_expired(ctx)  # an expired trial is restored before anything is built on top of it
    policy = ctx.config.policy
    cam = ctx.clients.camilla
    with ctx.exclusive():
        current = cam.get_config()
        candidate = copy.deepcopy(current)
        changed = mutate(candidate)
        if whole_config:
            hard = safety.audit_whole_config(candidate)
            if hard:
                raise SafetyError('configuration rejected: it contains filters, processors or pipeline steps the '
                                  'server cannot bound, or values '
                                  'outside the hard speaker-protection caps; fix it through the reviewed '
                                  'configuration process instead', violations=hard)
        before = set(safety.audit_config(policy, current))
        after = safety.audit_config(policy, candidate)
        # Reject anything new, and any violation on a filter this change touches: an edited
        # filter must end up fully inside the limits even if it was outside them before.
        touched = tuple(f'{name}:' for name in changed)
        new = [p for p in after if p not in before or p.startswith(touched)]
        if new:
            raise SafetyError('change rejected: it would violate speaker-protection limits', violations=new)
        unprotected = safety.lost_limiters(current, candidate)
        if unprotected:
            raise SafetyError('change rejected: it would remove or weaken the protection limiter',
                              channels=unprotected)
        validation = 'ok'
        try:
            cam.validate_config(candidate)
        except OpsError as error:
            if error.code != 'camilladsp_unsupported':
                raise OpsError('config_invalid_for_camilladsp', 'CamillaDSP rejected the candidate configuration',
                               reason=error.details.get('reason')) from None
            validation = 'unavailable (CamillaDSP will still validate on apply)'
        backup_id = _backup(ctx, current, tool, reason)
        # A trial that is still open keeps its rules even if require_approval was switched off since.
        previous, trial = pending(ctx), None
        if ctx.config.require_approval or previous is not None:
            # On disk before anything is sent: a crash after this point still restores.
            try:
                trial = _note_pending(ctx, backup_id, tool)
            except (OSError, RuntimeError) as error:
                _put_back_pending(ctx, previous)
                raise OpsError('trial_not_recorded', 'the trial record could not be written, so the change was not '
                               f'sent; nothing applied, backup {backup_id} kept', backup_id=backup_id,
                               reason=type(error).__name__) from None
        try:
            cam.set_config(candidate)
        except OpsError as error:
            if error.code in ('camilladsp_rejected', 'camilladsp_unsupported'):
                if trial is not None:
                    _put_back_pending(ctx, previous)
                outcome = f'nothing applied, backup {backup_id} kept'
            elif trial is not None:
                outcome = ('it is unknown whether the change was applied. The trial is armed: without '
                           f"dsp_confirm_change backup {trial['backup_id']} is restored automatically")
            else:
                outcome = (f'it is unknown whether the change was applied; check dsp_get_config. Backup {backup_id} '
                           'has the configuration from before')
            raise OpsError(error.code, f'{error.message}; {outcome}', backup_id=backup_id, **error.details) from None
        readback = _try(cam.get_config)
        verified = isinstance(readback, dict) and all(
            (readback.get('filters') or {}).get(name) == (candidate.get('filters') or {}).get(name) for name in changed)
        return {'ok': True, 'backup_id': backup_id,
                'trial': None if trial is None else {
                    'confirm_within_seconds': ctx.config.policy.confirm_seconds,
                    'restores_backup_id': trial['backup_id'],
                    'next': 'dsp_confirm_change keeps this change; without it the configuration from '
                            'before the first unconfirmed change is restored automatically'},
                'changed_filters': changed, 'validation': validation,
                'readback_verified': verified, 'preexisting_limit_violations': sorted(before),
                'rollback': f'dsp_restore_backup with backup_id={backup_id}'}


def ensure_in_pipeline(config, name, index):
    """Make sure filter ``name`` runs on output channel ``index`` (adds an ops step when needed).

    A server-owned (``ops_``) filter ends up in an active step for exactly that channel: it is taken
    out of bypassed steps and steps for other channels, where it would do nothing or the wrong thing.
    Any other filter stays in the active step the operator put it in.
    """
    pipeline = config.setdefault('pipeline', [])
    # Before any step is dropped: it may be the only one that shows the CamillaDSP v2 ``channel`` form.
    legacy = any('channel' in step and 'channels' not in step for step in pipeline if isinstance(step, dict))

    def runs_here(step):
        return not step.get('bypassed') and _step_channels(step) == [index]

    holders = [step for step in pipeline if step.get('type') == 'Filter' and name in (step.get('names') or [])]
    if not name.startswith(OPS_PREFIX) and any(not step.get('bypassed') for step in holders):
        return
    for step in holders:
        if not runs_here(step):
            step['names'] = [n for n in step['names'] if n != name]
    pipeline[:] = [step for step in pipeline if step.get('names') or not any(step is held for held in holders)]
    if any(runs_here(step) for step in holders):
        return
    for step in pipeline:
        names = step.get('names') or []
        if (step.get('type') == 'Filter' and runs_here(step) and names
                and all(n.startswith(OPS_PREFIX) for n in names)):
            names.append(name)
            return
    step = {'type': 'Filter', 'names': [name]}
    if legacy:
        step['channel'] = index
    else:
        step['channels'] = [index]
    pipeline.append(step)


def remove_filters(config, names):
    names = set(names)
    for name in names:
        (config.get('filters') or {}).pop(name, None)
    kept = []
    for step in config.get('pipeline') or []:
        if step.get('type') == 'Filter' and step.get('names'):
            step['names'] = [n for n in step['names'] if n not in names]
            if not step['names']:
                continue
        kept.append(step)
    config['pipeline'] = kept


def _worker_dsp():
    from . import worker_dsp  # late import: worker_dsp imports room, which imports this module
    return worker_dsp


def update_peq(ctx, args):
    if ctx.config.worker_mode:
        return _worker_dsp().update_peq(ctx, args)
    if 'filters' in args or 'type' in args:
        raise OpsError('invalid_argument', 'filters and type need worker mode (worker.url); the websocket path edits '
                       'one Peaking filter at a time')
    if 'filter' not in args:
        raise OpsError('invalid_argument', 'filter is required on the websocket path')
    name = args['filter']
    if not NAME_PATTERN.fullmatch(name):
        raise OpsError('invalid_argument', 'filter name must be 1-64 letters, digits, _ or -')
    policy = ctx.config.policy

    def mutate(config):
        filters = config.setdefault('filters', {})
        existing = filters.get(name)
        if existing is None:
            if 'channel' not in args:
                raise OpsError('not_found', f'filter {name} does not exist; pass channel to create it')
            if not all(k in args for k in ('freq', 'q', 'gain')):
                raise OpsError('invalid_argument', 'creating a PEQ filter needs freq, q and gain')
            params = {}
        else:
            params = existing.get('parameters') or {}
            if existing.get('type') != 'Biquad' or params.get('type') != 'Peaking':
                raise OpsError('wrong_filter_type', f'filter {name} is not a Biquad Peaking filter')
        merged = {'freq': args.get('freq', params.get('freq')), 'q': args.get('q', params.get('q')),
                  'gain': args.get('gain', params.get('gain'))}
        checked = safety.check_peq(policy, merged)
        filters[name] = {'type': 'Biquad', 'parameters': checked}
        if existing is None:
            ensure_in_pipeline(config, name, channel_index(ctx, args['channel'], config))
        return [name]

    return apply_config(ctx, 'dsp_update_peq', args.get('reason') or f'PEQ {name}', mutate)


def set_delay(ctx, args):
    if ctx.config.worker_mode:
        return _worker_dsp().set_delay(ctx, args)
    channel = args['channel']
    value = safety.check_delay_ms(ctx.config.policy, args['delay_ms'])
    name = f'{OPS_PREFIX}{channel}_delay'

    def mutate(config):
        index = channel_index(ctx, channel, config)
        config.setdefault('filters', {})[name] = {'type': 'Delay', 'parameters': {'delay': value, 'unit': 'ms',
                                                                                    'subsample': False}}
        ensure_in_pipeline(config, name, index)
        return [name]

    return apply_config(ctx, 'dsp_set_channel_delay', args.get('reason') or f'{channel} delay {value} ms', mutate)


def set_channel_gain(ctx, args):
    if ctx.config.worker_mode:
        return _worker_dsp().set_channel_gain(ctx, args)
    channel = args['channel']
    value = safety.check_channel_gain(ctx.config.policy, args['gain_db'])
    name = f'{OPS_PREFIX}{channel}_gain'

    def mutate(config):
        index = channel_index(ctx, channel, config)
        config.setdefault('filters', {})[name] = {'type': 'Gain', 'parameters': {'gain': value, 'inverted': False,
                                                                                   'scale': 'dB'}}
        ensure_in_pipeline(config, name, index)
        return [name]

    return apply_config(ctx, 'dsp_set_channel_gain', args.get('reason') or f'{channel} gain {value} dB', mutate)


SILENCE_TOOLS = ('The worker has no agent-settable main volume or mute; to silence the system use '
                 'ma_stop_playback or Stop on the dashboard.')


def set_main_volume(ctx, args):
    approval.legacy_only(ctx, 'dsp_set_main_volume', SILENCE_TOOLS)
    value = safety.check_volume(ctx.config.policy, args['volume_db'])
    now = _try(ctx.clients.camilla.get_volume)
    if not (type(now) in (int, float) and value <= now):
        # With require_approval, turning up (or an unknown starting point) needs the human.
        approval.require_dsp(ctx, 'raising the DSP main volume')
    with ctx.exclusive():
        current = ctx.clients.camilla.get_config()
        backup_id = _backup(ctx, current, 'dsp_set_main_volume', args.get('reason') or f'main volume {value} dB')
        ctx.clients.camilla.set_volume(value)
        readback = _try(ctx.clients.camilla.get_volume)
    return {'ok': True, 'volume_db': value, 'readback_db': readback, 'ceiling_db': ctx.config.policy.volume_ceiling_db,
            'backup_id': backup_id}


def playback_allowed(ctx):
    return bool(ctx.config.allow_write and ctx.config.allow_playback)


def set_main_mute(ctx, args):
    approval.legacy_only(ctx, 'dsp_set_mute', SILENCE_TOOLS)
    muted = args['muted']
    if not muted and not playback_allowed(ctx):
        # Muting reduces output and only needs allow_write; unmuting can make sound, which is
        # the same authority as starting playback.
        raise OpsError('playback_disabled', 'unmuting is a sound-producing action: it needs allow_write=true and '
                                            'allow_playback=true in the ops server configuration',
                       tool='dsp_set_mute')
    if not muted:
        approval.require_dsp(ctx, 'unmuting the DSP main output')
    with ctx.exclusive():
        current = ctx.clients.camilla.get_config()
        backup_id = _backup(ctx, current, 'dsp_set_mute', args.get('reason') or ('mute' if muted else 'unmute'))
        ctx.clients.camilla.set_mute(muted)
        readback = _try(ctx.clients.camilla.get_mute)
    return {'ok': True, 'muted': muted, 'readback': readback, 'backup_id': backup_id}


def list_backups(ctx, args):
    entries = []
    for ident in ctx.backups.list(args.get('limit', 20)):
        try:
            record = ctx.backups.get(ident)
            config = record.get('config')
            if not isinstance(config, dict) or not isinstance(config.get('filters') or {}, dict):
                raise OpsError('unreadable', 'backup has no usable configuration', id=ident)
        except OpsError as error:
            entries.append({'id': ident, 'error': error.payload()})
            continue
        entries.append({'id': ident, 'tool': record.get('tool'), 'reason': record.get('reason'),
                        'saved_at': record.get('saved_at'), 'volume_db': record.get('volume_db'),
                        'mute': record.get('mute'), 'title': config.get('title'),
                        'filters': len(config.get('filters') or {})})
    return {'backups': entries, 'directory': str(ctx.backups.directory), 'retention': ctx.config.backup_retention}


def restore_backup(ctx, args):
    approval.legacy_only(ctx, 'dsp_restore_backup', 'Use room_revert_correction.')
    record = ctx.backups.get(args['backup_id'])
    config = record.get('config')
    if not isinstance(config, dict):
        raise OpsError('unreadable', 'backup has no configuration')

    def mutate(candidate):
        # Filters whose definition the restore changes must be inside the current limits.
        # Unchanged ones are already live; whole_config=True still requires every filter in
        # the restored config to be boundable and inside the hard caps.
        live = candidate.get('filters') or {}
        target = config.get('filters') or {}
        changed = sorted(name for name in target if target[name] != live.get(name))
        candidate.clear()
        candidate.update(copy.deepcopy(config))
        return changed

    volume = None
    if args.get('restore_volume') and record.get('volume_db') is not None:
        # Checked before anything is applied so a refused volume never leaves a half restore.
        volume = safety.check_volume(ctx.config.policy, record['volume_db'], 'backup volume_db')
    result = apply_config(ctx, 'dsp_restore_backup', f"restore {args['backup_id']}", mutate, whole_config=True)
    result['restored_from'] = args['backup_id']
    if volume is not None:
        # The pre-restore volume/mute were captured in the backup apply_config just wrote.
        with ctx.exclusive():
            ctx.clients.camilla.set_volume(volume)
            result['volume_db'] = volume
            if record.get('mute') is True or (record.get('mute') is False and playback_allowed(ctx)):
                ctx.clients.camilla.set_mute(record['mute'])
                result['mute'] = record['mute']
            elif record.get('mute') is False:
                result['mute_not_restored'] = ('the backup was unmuted; unmuting needs allow_playback=true, so the '
                                               'current mute state was left unchanged')
    return result
