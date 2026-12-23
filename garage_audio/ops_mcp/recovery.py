"""Recovery through the supervisor's sanctioned path only: the service manager on the owner unit.

Never touches containers directly. Refuses while the owner is already retrying
(``backoff``) or waiting out a DHCP outage (``waiting_for_dhcp``, where a restart would
lose the unlimited-retry mode), mid-transition, or has stopped on purpose
(``terminal``/``exhausted``, whose cause must be found first) unless ``force`` is set.
The action rate limit applies even with ``force``, and also when its record is unusable: the
first request then replaces the record and is refused, so the wait is one interval.
"""
import math

from . import health
from .backups import atomic_write_json, read_json, _ensure_private_dir
from .errors import OpsError

ACTIONS_FILE = 'recovery-actions.json'
BUSY_UNIT_STATES = ('activating', 'deactivating', 'reloading')
FUTURE_TOLERANCE = 1.0  # seconds a recorded time may be ahead of the clock (small clock corrections)
START_IS_A_NO_OP = "'start' changes nothing; 'restart' is the action that creates a new generation."


def _last_action(ctx):
    """Return ``(record, usable)``: ``(None, True)`` without a file, ``(None, False)`` for an unusable one."""
    try:
        value = read_json(ctx.config.state_dir / ACTIONS_FILE)
    except FileNotFoundError:
        return None, True
    except (OSError, ValueError, RecursionError, OpsError):
        return None, False
    seconds = value.get('time') if isinstance(value, dict) else None
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        return None, False
    try:
        usable = math.isfinite(seconds) and seconds <= ctx.clock() + FUTURE_TOLERANCE
    except OverflowError:  # an integer beyond the float range
        usable = False
    return (value, True) if usable else (None, False)


def _replace_unusable_record(ctx):
    """Start one interval from now. Returns what went wrong, or None. Call it inside ``ctx.exclusive()``."""
    try:
        atomic_write_json(ctx.config.state_dir / ACTIONS_FILE,
                          {'time': ctx.clock(), 'action': None,
                           'note': 'The previous record was unusable; the rate limit counts from this time.'})
    except OSError as error:
        return (f'{ACTIONS_FILE} could not be replaced ({type(error).__name__}), so recovery stays refused until an '
                "operator removes it from the ops server's state_dir.")
    return None


def plan(ctx, action='auto', force=False):
    """Decide what a recovery request would do, without doing it (also used by the dry-run tool)."""
    rec = health.recovery_status(ctx)
    state = rec.get('state')
    unit = health.unit_state(ctx)
    active = unit.get('ActiveState')
    reasons, notes = [], []
    if action == 'auto':
        action = 'restart' if active in ('active', 'activating', 'reloading') else 'start'
    if not active:
        notes.append('The unit state could not be read, so the choice between start and restart is a guess. '
                     f'If the unit is in fact running, {START_IS_A_NO_OP}')
    elif active == 'active' and action == 'start':
        notes.append(f'The unit is already active: {START_IS_A_NO_OP}')
    if state == 'backoff':
        msg = ('The owner is in backoff: it is already waiting to retry by itself '
               f"(delay {rec.get('backoff_delay_seconds', '?')} s, retries used {rec.get('retries')}). "
               'Restarting now would reset its bounded retry accounting.')
        (notes if force else reasons).append(msg)
    if state == 'waiting_for_dhcp':
        progress = [f'{label} {rec[key]}{suffix}' for label, key, suffix in (
            ('DHCP outage attempts', 'dhcp_outage_attempts', ''), ('current wait', 'backoff_delay_seconds', ' s'))
            if rec.get(key) is not None]
        msg = ('The owner is in waiting_for_dhcp: it has no DHCP lease, most likely because the router/DHCP server '
               'is down or unreachable. It keeps retrying by itself without a retry-count limit and resumes once a '
               f"lease is obtained{' (' + ', '.join(progress) + ')' if progress else ''}. Restarting now would leave "
               'the DHCP-outage mode, so later lease failures fall back to the bounded retries and can end in a '
               'stopped owner.')
        (notes if force else reasons).append(msg)
    if state == 'waiting_for_device':
        notes.append('The owner is waiting for the audio device, which is unplugged or switched off. It resumes by itself '
                     'within 300 s once the device is back; a restart only helps, to resume at once, after that.')
    if state == 'starting':
        msg = 'A generation is being created or admitted right now; a restart would interrupt it.'
        (notes if force else reasons).append(msg)
    if active in BUSY_UNIT_STATES:
        msg = f'The service manager reports the unit as {active}; a job is already in progress.'
        (notes if force else reasons).append(msg)
    if state in ('terminal', 'exhausted'):
        msg = (f"State '{state}': the owner stopped retrying on purpose ({rec.get('explanation')}). "
               f"Guidance: {rec.get('restart_guidance')} Find and fix the cause first; starting it again "
               'unchanged will fail the same way. Pass force=true only once the cause is addressed.')
        (notes if force else reasons).append(msg)
    if state == 'ready' and action == 'restart':
        notes.append('The stack is ready; a restart interrupts any current playback and creates a new generation.')
    if state in ('unknown', 'unavailable'):
        notes.append('The recovery record is not available; the service manager state is the only evidence.')
    interval = ctx.config.min_action_interval
    last, usable = _last_action(ctx)
    if not usable and interval > 0:
        reasons.append(f'The record of the last recovery action ({ACTIONS_FILE}) is damaged, unreadable or dated in '
                       'the future, so the time since that action is unknown. The first recovery request replaces the '
                       f'record and is refused; another can run {interval:g} s after it (min_action_interval_seconds). '
                       'This is not bypassed by force.')
    if last:
        elapsed = max(0.0, ctx.clock() - last['time'])
        if elapsed < interval:
            wait = round(interval - elapsed, 1)
            what = 'A recovery action ran' if last.get('action') else f'An unusable {ACTIONS_FILE} was replaced'
            reasons.append(f'{what} {elapsed:.0f} s ago; wait {wait} s before another '
                           '(min_action_interval_seconds). This is not bypassed by force.')
    return {'action': action, 'unit': ctx.config.unit, 'recovery_state': state, 'unit_active_state': active,
            'allowed': not reasons, 'refusal_reasons': reasons, 'notes': notes, 'force': force,
            'command': ctx.config.systemctl + [action, '--no-block', ctx.config.unit]}


def _success_message(ctx, decision):
    """Describe a queued action by what it does in the unit state the plan saw."""
    queued = f"Queued 'systemctl {decision['action']}' for {ctx.config.unit}. "
    active = decision['unit_active_state']
    if decision['action'] == 'start' and active == 'active':
        return f'{queued}The unit was already active: {START_IS_A_NO_OP}'
    if decision['action'] == 'start' and not active:
        return (f'{queued}The unit state could not be read before that. If the unit is in fact running, '
                f'{START_IS_A_NO_OP} Otherwise the owner creates one now; check status in ~10-30 s.')
    return f'{queued}The owner now creates a new generation; check status in ~10-30 s.'


def recover(ctx, args):
    action = args.get('action', 'auto')
    force = args.get('force', False)
    with ctx.exclusive():
        decision = plan(ctx, action, force)
        if not decision['allowed']:
            if ctx.config.min_action_interval > 0 and not _last_action(ctx)[1]:
                problem = _replace_unusable_record(ctx)
                if problem:
                    decision['refusal_reasons'].append(problem)
            raise OpsError('recovery_refused', ' '.join(decision['refusal_reasons']), plan=decision)
        _ensure_private_dir(ctx.config.state_dir)
        atomic_write_json(ctx.config.state_dir / ACTIONS_FILE,
                          {'time': ctx.clock(), 'action': decision['action'], 'unit': ctx.config.unit, 'force': force,
                           'recovery_state': decision['recovery_state']})
        result = ctx.clients.system.unit_action(decision['action'])
    ok = result['exit_status'] == 0
    return {'ok': ok, 'plan': decision, 'result': result,
            'message': _success_message(ctx, decision) if ok else
                       'The service manager refused the request (see stderr; the ops server account may lack '
                       'permission to manage the unit, which is an operator setup step).',
            'unit_after': health.unit_state(ctx)}
