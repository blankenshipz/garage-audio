"""End-to-end "why is there no sound" diagnosis and its safe fixes (stdlib only).

``analyze`` is pure: it takes readings that were already gathered and names the failing layer.
``run_safe_remediation`` runs the few fixes on ``SAFE_FIXES`` through a caller-supplied
``execute(tool, arguments)``. No fix sets a volume, starts playback or touches EQ, protection,
limits or the play cap.

Snapshot keys, all optional: ``worker`` (audio.status), ``config`` (audio.config.get), ``player``
and ``queue`` (Music Assistant), ``alsa``, ``pipewire``, ``measurement``, ``recovery`` (the
matching bridge tools), ``logs`` (a list of strings) and ``expected_card`` (the ALSA card id of the
interface, where the caller knows it; the worker does not report it). A reading may be None, or
``{'error': {...}}`` when it failed.
"""
import re

OK, DEGRADED, BLOCKED = 'ok', 'degraded', 'blocked'
_RANK = {BLOCKED: 0, DEGRADED: 1, OK: 2}
MAX_LOG_LINES = 500
SILENT_DBFS = -80  # every output peaks below this: nothing audible reaches the DAC

# Every root cause, in order of priority within one severity: the lower layer explains the higher one.
ROOT_CAUSES = {
    'worker_unreachable': 'The audio worker does not answer, so nothing can play.',
    'worker_standby': 'The audio worker is in standby and has no authority to play.',
    'guardian_fault': 'The safety guardian of the audio worker is not running, so playback is refused.',
    'network_unavailable': 'The audio worker has no admitted network, so no stream can reach it.',
    'dac_missing': 'The audio interface (DAC) is missing, switched off or not the configured one.',
    'policy_stale': 'The device or tuning policy changed or is unusable, so playback is refused.',
    'layout_unconfigured': 'The active speaker layout does not match the device policy, so playback is refused.',
    'capture_connect_failed': 'The audio capture could not connect to the receiver when playback started.',
    'owned_child_exited': 'An audio process (capture or DSP) stopped unexpectedly and playback was halted.',
    'output_fault': 'The audio worker halted its output because of a fault.',
    'measurement_preempting': 'A measurement is using the audio output instead of playback.',
    'receiver_inactive': 'The streaming receiver is not active or not signed in.',
    'muted_or_zero_volume': 'The player is muted or its volume is zero.',
    'stream_not_reaching_worker': 'Music Assistant reports playback, but the audio worker received no Play.',
    'silent_signal': 'Playback runs, but the signal at the outputs is silent.',
    'music_assistant_unavailable': 'Music Assistant or its player is not available.',
    'trial_unconfirmed': 'A sound configuration change is still on trial and has not been confirmed.',
    'signal_unverified': 'Playback runs, but no fresh signal level confirms it.',
    'healthy_playing': 'Audio is playing and a signal reaches the outputs.',
    'playback_paused': 'Playback is paused.',
    'idle_waiting_for_play': 'Everything is ready; nothing is playing. Press Play.',
}
_ORDER = {code: index for index, code in enumerate(ROOT_CAUSES)}

# Halt reasons of the device worker (audio_container) that name a cause.
REASONS = {
    'guardian_fault': 'guardian_fault',
    'device_missing': 'dac_missing', 'device_changed': 'dac_missing',
    'device_policy_changed': 'policy_stale', 'policy_stale': 'policy_stale', 'tuning_policy_invalid': 'policy_stale',
    'speaker_layout_unconfigured': 'layout_unconfigured',
    'capture_connect_failed': 'capture_connect_failed',
    'owned_child_exited': 'owned_child_exited',
    **dict.fromkeys(('child_unreaped', 'child_start_failed', 'output_start_failed', 'observation_watchdog',
                     'child_launch_observation_expired', 'device_monitor_lost', 'device_permission', 'dsp_unreachable',
                     'device_identity_or_dsp_guard_lost'), 'output_fault'),
}
# Faults that a broken trial configuration can cause: the DSP did not start or did not survive.
TRIAL_FAULTS = ('owned_child_exited', 'child_start_failed', 'output_start_failed', 'dsp_unreachable')
_LOG_CODES = re.compile(r'(?<![A-Za-z0-9_])(' + '|'.join(sorted(REASONS, key=len, reverse=True)) + r')(?![A-Za-z0-9_])')


# ---- reading the snapshot ------------------------------------------------------------------
def _reading(snapshot, key):
    """(value, error code). Anything that is not a usable reading is None."""
    value = snapshot.get(key)
    if not isinstance(value, dict) or not value:
        return None, None
    if set(value) == {'error'}:
        error = value['error']
        return None, _word(error.get('code') if isinstance(error, dict) else error) or 'unavailable'
    return value, None


def _word(value):
    """A code as reported, or None. Free text never enters the diagnosis."""
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', value) else None


def _number(value):
    return value if type(value) in (int, float) and value == value else None


def _action(tool, reason, auto_safe=False, **arguments):
    return {'tool': tool, 'arguments': arguments, 'reason': reason, 'auto_safe': auto_safe}


def _dict(value):
    return value if isinstance(value, dict) else {}


# ---- analysis ------------------------------------------------------------------------------
def analyze(snapshot):
    """The diagnosis of one snapshot. Pure, and never raises on a missing or odd reading."""
    snapshot = _dict(snapshot)
    worker, worker_error = _reading(snapshot, 'worker')
    config, config_error = _reading(snapshot, 'config')
    player, player_error = _reading(snapshot, 'player')
    queue, _ = _reading(snapshot, 'queue')
    alsa, _ = _reading(snapshot, 'alsa')
    measurement, _ = _reading(snapshot, 'measurement')
    recovery, _ = _reading(snapshot, 'recovery')
    pipewire, _ = _reading(snapshot, 'pipewire')
    # pipewire_status repeats the worker's receiver readings: a fallback for fields the worker reading lacks.
    seen = {**_dict((pipewire or {}).get('receiver')), **(worker or {})}
    config, player, queue, recovery = config or {}, player or {}, queue or {}, recovery or {}
    state, reason, readiness = (_word(seen.get(k)) for k in ('state', 'reason', 'readiness'))
    recovery_state = _word(recovery.get('state'))
    ma_state = _word(player.get('state')) or _word(queue.get('state'))
    level, muted = _number(player.get('volume_level')), player.get('volume_muted')
    trial = _dict(config.get('trial'))
    remaining = _number(trial.get('seconds_remaining'))
    playing, idle = state == 'playing', state == 'off'
    measuring = state == 'measuring' or readiness == 'measuring' or (
        state is None and (measurement or {}).get('state') == 'running')
    expected = ma_state == 'playing'  # the user asked for music
    facts = {'worker_state': state, 'worker_reason': reason, 'readiness': readiness, 'player_state': ma_state,
             'volume_level': level, 'muted': muted if isinstance(muted, bool) else None,
             'trial_seconds_remaining': remaining, 'recovery_state': recovery_state}
    causes, evidence, actions = {}, [], []

    def found(code, severity, text, *recommended):
        if code not in causes or _RANK[severity] < _RANK[causes[code]]:
            causes[code] = severity
        evidence.append((_RANK[severity], _ORDER[code], text))
        actions.extend((_RANK[severity], _ORDER[code], action) for action in recommended)

    def note(text):
        evidence.append((3, 0, text))

    def recover(why):
        """One bounded restart: only while the owner calls itself ready and nothing can be interrupted."""
        return _action('recovery_run', why, recovery_state == 'ready' and idle, action='auto', force=False)

    if state is None:
        found('worker_unreachable', BLOCKED, f'The worker status could not be read ({worker_error or "no reading"}).',
              _action('recovery_status', 'See whether the audio stack is running or recovering by itself'))
    standby = seen.get('standby') is True or readiness == 'standby'
    if standby:
        found('worker_standby', BLOCKED, 'The worker reports standby.',
              _action('system_status', 'See which mode the audio service runs in'))
    if seen.get('guardian_alive') is False or (idle and reason == 'guardian_fault'):
        found('guardian_fault', BLOCKED, 'The worker reports that its guardian is not alive.'
              if seen.get('guardian_alive') is False else 'The worker stopped with reason guardian_fault.',
              recover('A new worker starts with a working guardian'))
    offline = not standby and (seen.get('network_admitted') is False or readiness == 'network_unavailable')
    if offline:
        found('network_unavailable', BLOCKED, 'The worker reports that its network is not admitted.',
              recover('A new generation gets a new network admission'))
    if recovery_state == 'waiting_for_dhcp' and not playing:
        found('network_unavailable', BLOCKED, 'The stack waits for a DHCP lease and retries by itself. Check the '
              'router; do not restart the stack.')

    # The interface is opened at Play, so a closed one is a fault only while playing.
    cards = (alsa or {}).get('cards')
    hardware = seen.get('device_mode') == 'hardware'
    held = seen.get('device_open') is True
    card = _word(snapshot.get('expected_card'))
    inspect = _action('hardware_inspect', 'Check the interface: USB cable, power, and that it is the configured one')
    if playing and hardware and seen.get('device_open') is False:
        found('dac_missing', BLOCKED, 'The worker says it is playing but holds no audio interface.', inspect)
    if hardware and not held and isinstance(cards, list):
        if not cards:
            found('dac_missing', BLOCKED, 'The host lists no sound card.', inspect)
        elif card and card not in [c.get('id') for c in cards if isinstance(c, dict)]:
            found('dac_missing', BLOCKED, 'The configured sound card is not among the cards of the host.', inspect)
    if recovery_state == 'waiting_for_device' and not playing:
        found('dac_missing', BLOCKED, 'The stack waits for the audio interface and resumes by itself once it is '
              'connected and switched on.', inspect)

    # A halt reason stays until the next start, so it only counts while the worker is off.
    code = REASONS.get(reason) if idle else None
    retry = _action('playback_play', 'Ask the user, then press Play again; it is the retry')
    if code == 'dac_missing':
        found(code, BLOCKED, f'The worker stopped with reason {reason}.', inspect)
    elif code == 'policy_stale':
        found(code, BLOCKED, f'The worker stopped with reason {reason}.', _action('dsp_status', 'Read the policy '
              'status. The owner must fix the policy file; a changed device policy also needs a worker restart'))
    elif code == 'layout_unconfigured':
        found(code, BLOCKED, f'The worker stopped with reason {reason}.')
    elif code in ('capture_connect_failed', 'owned_child_exited', 'output_fault'):
        found(code, BLOCKED, f'The worker stopped with reason {reason}.', retry,
              _action('logs_read', 'If it happens again, read the errors', errors_only=True))
    policy = _word(config.get('tuning_policy_status'))
    if policy in ('invalid', 'stale', 'policy_stale'):
        found('policy_stale', BLOCKED, f'The tuning policy status is {policy}.',
              _action('dsp_status', 'Read the policy status; the owner must fix or remove the file'))
    if config.get('configuration_required') is True:
        found('layout_unconfigured', BLOCKED, 'The configuration does not match the outputs of the device policy.')
    if 'layout_unconfigured' in causes:
        actions.append((0, _ORDER['layout_unconfigured'], _action(
            'dsp_status', 'Read policy_layout, then set it with audio_layout_apply; bi-amp needs the tweeter '
                          'crossover from the data sheet')))

    if measuring:
        found('measurement_preempting', BLOCKED if expected else DEGRADED, 'A measurement holds the output'
              + (' while Music Assistant reports playback; Play should have ended it.' if expected else '.'),
              _action('measurement_abort', 'It blocks the playback the user asked for' if expected else
                      'Only if the user wants music now; otherwise let it finish', expected))
    if state is not None and not (standby or offline or measuring) and (
            seen.get('receiver_available') is False or readiness in ('receiver_unavailable', 'observation_unavailable')):
        found('receiver_inactive', BLOCKED, 'The worker cannot observe the receiver.'
              if readiness == 'observation_unavailable' or seen.get('observer_available') is False else
              'The receiver is not active or not signed in.',
              _action('spotify_setup_status', 'Check the sign-in, then have the user select this system as the '
                                              'playback device again'))

    if player_error == 'ma_not_configured':
        note('Music Assistant is not configured, so mute and volume could not be checked there.')
    elif player_error:
        found('music_assistant_unavailable', DEGRADED, f'Music Assistant could not be read ({player_error}).',
              _action('ma_enrollment_status', 'Check the connection, token and player'))
    elif player.get('available') is False:
        found('music_assistant_unavailable', DEGRADED, 'Music Assistant reports the player as not available.',
              _action('ma_enrollment_status', 'Check the player'))
    audible_level = level is not None and 0 < level <= 100
    if muted is True:
        found('muted_or_zero_volume', BLOCKED, 'The player is muted.', *([_action(
            'audio_mute_set', 'Unmute; the volume stays as it is', True, muted=False)] if audible_level else []))
    ask = _action('playback_status', 'Ask the user for a volume level, then set exactly that with audio_volume_set')
    if level == 0:
        found('muted_or_zero_volume', BLOCKED, 'The player volume is 0.', ask)
    elif muted is not True and _number(seen.get('receiver_volume')) == 0 and seen.get('receiver_available') is not False:
        found('muted_or_zero_volume', BLOCKED, 'The receiver volume is 0.', ask)

    if trial:
        broken = idle and ((remaining is not None and remaining <= 0) or reason in TRIAL_FAULTS)
        found('trial_unconfirmed', DEGRADED, 'A configuration trial is pending' + (
            '.' if remaining is None else f' with {remaining:g} seconds left.'),
              _action('dsp_revert', 'The trial expired or its audio processing failed; return to the accepted '
                      'configuration' if broken else 'Only if the user does not want the change; it also reverts by '
                      'itself when the trial ends', broken))

    peaks = _dict(seen.get('signal')).get('peak_dbfs')
    peaks = [p for p in peaks if _number(p) is not None] if isinstance(peaks, list) else []
    if playing:
        if not peaks:
            found('signal_unverified', DEGRADED, 'The worker is playing but reports no fresh signal level.',
                  _action('playback_status', 'Read it again in a few seconds'))
        elif max(peaks) <= SILENT_DBFS:
            found('silent_signal', DEGRADED, f'The highest output peak is {max(peaks):g} dBFS.',
                  _action('playback_status', 'Check that the source plays an audible part'))
        else:
            note(f'The highest output peak is {max(peaks):g} dBFS.')
    if not any(rank == BLOCKED for rank in causes.values()):
        if idle and expected and readiness != 'awaiting_source':
            found('stream_not_reaching_worker', BLOCKED, 'Music Assistant is playing while the worker waits for Play.',
                  _action('playback_status', 'Check that the right player and source are selected, then press Play'))
        elif not causes:
            if playing:
                found('healthy_playing', OK, 'The worker is playing with a signal. If the room is still silent, check '
                      'the amplifier, its input and the speaker cables.')
            elif state == 'paused':
                found('playback_paused', OK, 'The worker is paused.')
            else:
                found('idle_waiting_for_play', OK, 'The worker is off and ready'
                      + (', after the 4-hour play cap ended playback.' if reason == 'playback_cap_reached' else '.'))
    if config_error:
        note(f'The sound configuration could not be read ({config_error}).')
    if recovery_state in ('backoff', 'starting', 'stopped', 'terminal', 'exhausted'):
        note(f'The recovery state of the stack is {recovery_state}.')
    logs = snapshot.get('logs')
    mentioned = {m for line in (logs[-MAX_LOG_LINES:] if isinstance(logs, (list, tuple)) else [])
                 if isinstance(line, str) for m in _LOG_CODES.findall(line)}
    for item in sorted(mentioned):  # corroborates only: a log line may be older than the readings
        note(f'Recent logs mention {item}' + (', which agrees with the readings.' if REASONS[item] in causes else
                                              '; the current readings do not show it.'))

    ranked = sorted(causes, key=lambda c: (_RANK[causes[c]], _ORDER[c]))
    unique = []
    for _, _, action in sorted(actions, key=lambda a: a[:2]):
        if not any((a['tool'], a['arguments']) == (action['tool'], action['arguments']) for a in unique):
            unique.append(action)
    return {'healthy': causes[ranked[0]] == OK, 'severity': causes[ranked[0]], 'root_cause': ranked[0],
            'summary': ROOT_CAUSES[ranked[0]],
            'root_causes': [{'code': c, 'severity': causes[c], 'summary': ROOT_CAUSES[c]} for c in ranked],
            'evidence': [text for _, _, text in sorted(evidence, key=lambda e: e[:2])],
            'recommended_actions': unique, 'facts': facts}


def compact(diagnosis):
    """The part of a diagnosis worth keeping as a before/after record."""
    return {**{k: diagnosis[k] for k in ('healthy', 'severity', 'root_cause', 'summary')},
            'root_causes': [cause['code'] for cause in diagnosis['root_causes']]}


# ---- remediation ---------------------------------------------------------------------------
def _audible(facts):
    level = _number(facts.get('volume_level'))
    return facts.get('muted') is True and level is not None and 0 < level <= 100


def _broken_trial(facts):
    remaining = _number(facts.get('trial_seconds_remaining'))
    return facts.get('worker_state') == 'off' and (
        (remaining is not None and remaining <= 0) or facts.get('worker_reason') in TRIAL_FAULTS)


# tool: (the only arguments it may run with, causes it may answer, a second check of the facts)
SAFE_FIXES = {
    'measurement_abort': ({}, {'measurement_preempting'}, lambda f: f.get('player_state') == 'playing'),
    'dsp_revert': ({}, {'trial_unconfirmed'}, _broken_trial),
    'audio_mute_set': ({'muted': False}, {'muted_or_zero_volume'}, _audible),
    'recovery_run': ({'action': 'auto', 'force': False}, {'guardian_fault', 'network_unavailable'},
                     lambda f: f.get('recovery_state') == 'ready' and f.get('worker_state') == 'off'),
}


def _refusal(action, codes, facts, done):
    """Why this action may not run by itself, or None. ``auto_safe`` alone is never enough."""
    tool = action.get('tool')
    if not isinstance(tool, str) or tool not in SAFE_FIXES:
        return 'not_allowlisted'
    if action.get('auto_safe') is not True:
        return 'not_auto_safe'
    arguments, answers, check = SAFE_FIXES[tool]
    given = action.get('arguments')
    if given != arguments or any(type(given[k]) is not type(v) for k, v in arguments.items()):
        return 'arguments_not_allowed'
    if not answers & codes or not check(facts):
        return 'not_supported_by_evidence'
    return 'already_attempted' if tool in done else None


def run_safe_remediation(diagnosis, execute, *, dry_run=False):
    """Run the safe fixes of ``diagnosis``, each at most once. ``execute`` returns {ok, result, error}."""
    diagnosis = _dict(diagnosis)
    causes, planned = diagnosis.get('root_causes'), diagnosis.get('recommended_actions')
    codes = {_word(_dict(cause).get('code')) for cause in causes} if isinstance(causes, list) else set()
    facts, done, taken, skipped = _dict(diagnosis.get('facts')), set(), [], []
    for action in planned if isinstance(planned, list) else []:
        action = _dict(action)
        entry = {k: action.get(k) for k in ('tool', 'arguments', 'reason')}
        refusal = _refusal(action, codes, facts, done)
        if refusal or dry_run:
            skipped.append({**entry, 'skipped': refusal or 'dry_run'})
            continue
        done.add(action['tool'])
        try:
            reply = _dict(execute(action['tool'], dict(action['arguments'])))
        except Exception:  # one failed fix does not stop the others, and its text is not repeated
            reply = {'error': {'code': 'execution_failed', 'message': 'The fix could not be run'}}
        taken.append({**entry, 'ok': reply.get('ok') is True, 'result': reply.get('result'), 'error': reply.get('error')})
    return {'dry_run': bool(dry_run), 'actions_taken': taken, 'actions_skipped': skipped}
