"""``diagnostics_analyze`` and ``diagnostics_remediate`` on the ops server, in both modes (stdlib only).

Worker mode: the dashboard runs them, with the code behind the canonical MCP server. When the dashboard
does not answer, ``diagnostics_analyze`` falls back to what this server reads itself (that a layer is down is
the diagnosis), but ``diagnostics_remediate`` fails: the request may have arrived, and must not run twice.

Local mode (the configuration calls it ``legacy``): there is no device worker, so the CamillaDSP readings
take its place in the snapshot for ``smart_diagnostics.analyze``. A fix runs only through ``tools.call``, so
the switches of this server and the schema of the tool that does the work still apply.

Neither tool can set a volume, start playback, edit EQ, or change a limit, the protection or the play cap:
``smart_diagnostics.SAFE_FIXES`` holds no such action, and ``LOCAL_FIXES`` maps no other.
"""
from .. import smart_diagnostics
from . import approval, dsp, health, measure, music, worker_dsp
from .errors import OpsError

NOT_LOCAL = {'code': 'not_available_in_local_mode', 'message': 'only the device worker (worker mode) reports this'}
LOCAL_NOTE = ('Local mode has no device worker: where this report says "worker" it means CamillaDSP. A paused or '
              'stalled CamillaDSP gets no audio and counts as off.')
# CamillaDSP processing state -> the worker state that means the same. The states without audio at the input
# count as off, so that a player that is playing then points at the missing stream.
DSP_STATES = {'Running': 'playing', 'Starting': 'playing', 'Paused': 'off', 'Stalled': 'off', 'Inactive': 'off'}
# Safe fix -> the tool of this server that does it in local mode, or why none does.
LOCAL_FIXES = {'audio_mute_set': 'ma_set_mute', 'measurement_abort': 'measure_abort',
               'recovery_run': 'recover_audio_stack', 'dsp_revert': None}
NO_LOCAL_REVERT = ('local mode restores the earlier configuration by itself when a trial ends; dsp_restore_backup '
                   'returns to a backup you choose')
# The diagnosis names tools of the canonical server; these do the same job here.
OPS_TOOLS = {'recovery_run': 'recover_audio_stack', 'recovery_status': 'get_supervisor_state',
             'system_status': 'get_status', 'dsp_status': 'tuning_status', 'logs_read': 'get_recent_logs',
             'measurement_abort': 'measure_abort', 'playback_play': 'ma_player_command',
             'playback_status': 'ma_list_players', 'ma_enrollment_status': 'check_music_assistant',
             'audio_mute_set': 'ma_set_mute'}


# ---- readings of this server ---------------------------------------------------------------
def _read(function):
    value, error = health._safe(function)
    return value if error is None else {'error': error}


def _player(ctx):
    """The one player that feeds the speakers, or an error: never guess between several."""
    players = music.players(ctx, {})['players']
    allowed = ctx.config.ma_players
    if allowed:
        players = [player for player in players if player.get('player_id') in allowed]
    if len(players) == 1:
        return players[0]
    if allowed and not players:
        raise OpsError('ma_player_not_found', 'Music Assistant knows no player in music_assistant.players')
    raise OpsError('ma_not_configured', 'it is not clear which Music Assistant player feeds the speakers; name exactly '
                   'one in music_assistant.players')


def _camilla(ctx, player, notes):
    """The CamillaDSP readings in the form of the worker status."""
    if measure.runtime(ctx).active is not None:
        return {'state': 'measuring'}
    seen = dsp.levels(ctx)
    processing = seen['state']
    if isinstance(processing, dict):
        return processing  # the error of the probe
    if processing not in DSP_STATES:
        raise OpsError('camilladsp_error', 'CamillaDSP reported no known processing state')
    out = {'state': DSP_STATES[processing]}
    notes.append(f'CamillaDSP reports the processing state {processing}.')
    if processing == 'Inactive':  # the same verdict as in health.diagnose
        out['reason'] = 'dsp_unreachable'
        notes.append('An inactive CamillaDSP processes no audio: check its devices and the owner log.')
    signal = seen['signal_levels']
    peaks = signal.get('playback_peak') if isinstance(signal, dict) else None
    peaks = [p for p in peaks if music.number(p) is not None] if isinstance(peaks, list) else []
    if processing == 'Running' and peaks:
        out['signal'] = {'peak_dbfs': peaks}
        # Without a silence threshold CamillaDSP keeps running while nothing plays.
        if max(peaks) <= smart_diagnostics.SILENT_DBFS and player.get('state') not in (None, 'playing'):
            out['state'] = 'off'
    if seen['mute'] is True:
        out['receiver_volume'] = 0
        notes.append('The CamillaDSP main output is muted. Ask the user, then unmute it with dsp_set_mute.')
    return out


def _snapshot(ctx, include_logs=True, worker_error=None):
    """(snapshot, notes). ``worker_error``: worker mode without a dashboard, so CamillaDSP is not probed."""
    notes = []
    player = _read(lambda: _player(ctx))
    snapshot = {'player': player, 'recovery': _read(lambda: health.recovery_status(ctx))}
    if worker_error is not None:
        snapshot.update(dict.fromkeys(('worker', 'config', 'measurement', 'alsa', 'pipewire'), {'error': worker_error}))
    else:
        notes.append(LOCAL_NOTE)
        snapshot.update(worker=_read(lambda: _camilla(ctx, player, notes)),
                        config=_read(lambda: {'trial': dsp.trial_view(ctx)}),
                        alsa={'error': NOT_LOCAL}, pipewire={'error': NOT_LOCAL})
    if include_logs:
        logs = _read(lambda: health.recent_logs(ctx, {'lines': 100, 'errors_only': True}))
        snapshot['logs'] = logs.get('lines', logs)
    return snapshot, notes


def _actions(actions):
    return [{**action, 'ops_tool': OPS_TOOLS.get(action['tool'])} if isinstance(action, dict) and 'tool' in action
            else action for action in actions] if isinstance(actions, list) else []


def _diagnose(ctx, include_logs=True, worker_error=None):
    snapshot, notes = _snapshot(ctx, include_logs, worker_error)
    diagnosis = smart_diagnostics.analyze(snapshot)
    missing = {k: v['error'] for k, v in snapshot.items() if isinstance(v, dict) and set(v) == {'error'}}
    return {**diagnosis, 'unavailable_readings': missing, 'notes': notes}


# ---- worker mode ---------------------------------------------------------------------------
def _dashboard(ctx, name, args):
    reply = approval.worker(ctx).envelope(name, args, timeout=max(worker_dsp.COMPOSITE_TIMEOUT, ctx.config.worker_timeout))
    if not reply['ok']:
        raise worker_dsp._reply_error(reply)
    if not isinstance(reply.get('result'), dict):
        raise OpsError('worker_unavailable', 'the dashboard answered without a result', cause='invalid_reply')
    return reply['result']


# ---- the tools -----------------------------------------------------------------------------
def analyze(ctx, args):
    if ctx.config.worker_mode:
        try:
            result, source, extra = _dashboard(ctx, 'diagnostics_analyze', args), 'dashboard', {}
        except OpsError as error:
            if error.code != 'worker_unavailable':
                raise
            failure = {'code': error.code, 'message': error.message}
            result, source = _diagnose(ctx, args.get('include_logs', True), failure), 'ops_server'
            extra = {'dashboard_error': failure}
            result['notes'].append('The dashboard did not answer, so this report has only the readings of the ops '
                                   'server. The device worker itself may still be running.')
        mode = 'worker'
    else:
        result, source, extra, mode = _diagnose(ctx, args.get('include_logs', True)), 'ops_server', {}, 'local'
    return {**result, 'recommended_actions': _actions(result.get('recommended_actions')), 'mode': mode,
            'source': source, **extra}


def _local_refusal(ctx, tool):
    """Why this server does not run a safe fix in local mode, or None."""
    from . import tools  # tools imports this module
    name = LOCAL_FIXES.get(tool)
    if name is None:
        return {'code': NOT_LOCAL['code'], 'message': NO_LOCAL_REVERT if tool == 'dsp_revert' else
                'this fix has no tool in local mode'}
    if not tools.enabled(ctx.config, tools.BY_NAME[name]):
        return {'code': 'write_disabled', 'message': f'{name} is {tools.gate_message(tools.BY_NAME[name])}'}
    return None


def _execute(ctx, tool, arguments):
    from . import tools
    if tool == 'audio_mute_set':
        arguments = {**arguments, 'player_id': _player(ctx)['player_id']}
    result = tools.call(ctx, LOCAL_FIXES[tool], arguments)
    if result.get('ok') is False:
        return {'ok': False, 'result': None, 'error': {'code': 'fix_failed', 'message': result.get('message')}}
    return {'ok': True, 'result': result, 'error': None}


def _remediate_local(ctx, dry_run):
    refused = {}

    def execute(tool, arguments):
        refused[tool] = _local_refusal(ctx, tool)
        if refused[tool]:
            return {'ok': False}
        try:
            return _execute(ctx, tool, arguments)
        except OpsError as error:
            return {'ok': False, 'result': None, 'error': error.payload()}
    before = _diagnose(ctx)
    outcome = smart_diagnostics.run_safe_remediation(before, execute, dry_run=dry_run)
    taken, skipped = [], []
    for entry in outcome['actions_taken']:
        reason = refused.get(entry['tool'])
        if reason:  # nothing ran, so it is not an action that was taken
            skipped.append({**{k: entry[k] for k in ('tool', 'arguments', 'reason')}, 'skipped': reason['code'],
                            'detail': reason['message']})
        else:
            taken.append({**entry, 'ops_tool': LOCAL_FIXES[entry['tool']]})
    for entry in outcome['actions_skipped']:
        reason = _local_refusal(ctx, entry['tool']) if entry['skipped'] == 'dry_run' else None
        skipped.append({**entry, 'skipped': reason['code'], 'detail': reason['message']} if reason else entry)
    after = _diagnose(ctx) if taken else before
    return {'before': smart_diagnostics.compact(before), 'after': smart_diagnostics.compact(after),
            'dry_run': outcome['dry_run'], 'actions_taken': taken, 'actions_skipped': skipped,
            'resolved': after['healthy'] and not before['healthy'], 'remaining_actions': after['recommended_actions'],
            'audible_playback_claimed': False, 'notes': after['notes']}


def _remediate_worker(ctx, args):
    if not args.get('dry_run', False) and not ctx.config.allow_playback:
        # The dashboard decides which fixes run, and unmuting is one that this server gates more tightly.
        raise OpsError('write_disabled', 'diagnostics_remediate can unmute a player, which needs allow_playback=true in '
                       'the ops server configuration. With dry_run=true it only reports; measure_abort and '
                       'recover_audio_stack work without that switch', tool='diagnostics_remediate')
    try:
        return _dashboard(ctx, 'diagnostics_remediate', args)
    except OpsError as error:
        if error.details.get('cause') != 'no_reply':
            raise
        raise OpsError(error.code, f'{error.message}. It is unknown whether a fix was carried out. Call '
                       'diagnostics_analyze, which also works without the dashboard',
                       **{**error.details, 'outcome': 'unknown'}) from None


def remediate(ctx, args):
    worker = ctx.config.worker_mode
    result = _remediate_worker(ctx, args) if worker else _remediate_local(ctx, args.get('dry_run', False))
    return {**result, 'remaining_actions': _actions(result.get('remaining_actions')),
            'mode': 'worker' if worker else 'local', 'source': 'dashboard' if worker else 'ops_server'}
