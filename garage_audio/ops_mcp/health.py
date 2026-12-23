"""Read-only health: owner recovery state, unit state, heartbeat, containers, MA reachability, logs, diagnose."""
import logging
import re

from .. import audio_recovery
from . import SERVER_NAME, VERSION
from .errors import OpsError

LOG = logging.getLogger('garage_audio.ops_mcp')

SINCE_PATTERN = re.compile(r'^(?:-?[0-9]{1,6}\s?(?:s|sec|min|m|h|hour|hours|d|days)(?:\s?ago)?|today|yesterday|'
                           r'[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?)$')

# audio.status readiness values (audio_public checks the same set). A value in neither group is unverified.
WORKER_READY = ('waiting_for_play', 'awaiting_source', 'playing', 'paused', 'measuring')
WORKER_NOT_READY = {        # readiness -> next step
    'standby': 'The worker keeps the audio device closed on purpose; the owner configuration decides that. Check '
               'there whether standby is intended.',
    'network_unavailable': 'Read get_supervisor_state: the worker has no valid network, and the owner restores the '
                           'network by itself.',
    'observation_unavailable': 'The worker has no fresh player observation: run diagnose again in a few seconds. If '
                               'this stays, read the worker and owner logs.',
    'receiver_unavailable': 'Run check_music_assistant and read the log of the receiver container.',
}


def _strict(fn):
    """Run one probe; return (value, None) or (None, error payload). Only an OpsError is a probe result.

    For single-probe tools and recovery planning: a bug there still ends the call (masked as 'internal').
    """
    try:
        return fn(), None
    except OpsError as error:
        return None, error.payload()


def _safe(fn):
    """Like _strict, but an unexpected exception is a probe result too. For reports built from many probes."""
    try:
        return _strict(fn)
    except Exception as exc:  # one broken probe must not hide the others; the text stays in the server log
        LOG.exception('a health probe failed unexpectedly')
        return None, {'code': 'probe_failed',
                      'message': f'the probe failed unexpectedly ({type(exc).__name__}); see the server log'}


def _error_text(error):
    """The message of a probe error payload; a probe may also return None without any error."""
    return (error or {}).get('message') or 'no details'


def _container_name(container):
    return str(container.get('name') or '(unnamed)')


def recovery_status(ctx):
    """Owner recovery record via audio_recovery.collect_status (read-only, no locks)."""
    root = ctx.config.status_root
    try:
        if not root.is_dir():
            return {'state': 'unavailable', 'explanation': f'status root {root} not found on this host',
                    'restart_guidance': 'Check supervisor.status_root in the ops MCP configuration.'}
        report = audio_recovery.collect_status(root)
    except PermissionError:
        return {'state': 'unavailable', 'explanation': 'cannot read the status root (permission denied)',
                'restart_guidance': 'Run the ops server as an account with read access to the status root.'}
    except OSError:
        return {'state': 'unavailable', 'explanation': 'status root could not be read',
                'restart_guidance': 'Check the status root path and permissions.'}
    # Our configured unit name replaces the module default in guidance text.
    for key in ('explanation', 'restart_guidance'):
        if isinstance(report.get(key), str):
            report[key] = report[key].replace(audio_recovery.SERVICE, ctx.config.unit)
    report['notes'] = [n.replace(audio_recovery.SERVICE, ctx.config.unit) for n in report.get('notes', [])]
    return report


def unit_state(ctx, run=_strict):
    value, error = run(lambda: ctx.clients.system.unit_state())
    return value if value is not None else {'unit': ctx.config.unit, 'error': error}


def containers(ctx, run=_strict):
    value, error = run(lambda: ctx.clients.system.containers())
    return {'containers': value} if value is not None else {'containers': None, 'error': error}


def ma_reachability(ctx, run=_strict):
    value, error = run(lambda: ctx.clients.ma.info())
    return {'url': ctx.config.ma_url, 'reachable': value is not None, 'info': value, 'error': error}


def camilla_reachability(ctx):
    if ctx.config.worker_mode:
        # Never probed: in worker mode the websocket belongs to the device worker alone.
        return {'address': None, 'reachable': None, 'processing_state': None, 'error': None,
                'dsp_evidence': 'private_by_design'}
    state, error = _safe(lambda: ctx.clients.camilla.get_state())
    return {'address': f'{ctx.config.camilla_host}:{ctx.config.camilla_port}', 'reachable': state is not None,
            'processing_state': state, 'error': error}


def worker_reachability(ctx):
    """Worker mode: the device worker's own status through the dashboard (audio.status)."""
    status, error = _safe(lambda: ctx.clients.worker.call('audio.status', {}))
    return {'reachable': status is not None, 'status': status, 'error': error}


def _recovery_or_unavailable(ctx):
    """recovery_status for the reports. Recovery actions call recovery_status itself, so they still stop on a bug."""
    try:
        return recovery_status(ctx)
    except Exception as exc:
        LOG.exception('the owner recovery record could not be evaluated')
        return {'state': 'unavailable',
                'explanation': f'the recovery record could not be evaluated ({type(exc).__name__}); see the server log',
                'restart_guidance': 'Check the ops server log and the service manager state of the owner unit before '
                                    'restarting anything.'}


def overall_status(ctx):
    status = {'server': {'name': SERVER_NAME, 'version': VERSION}, 'recovery': _recovery_or_unavailable(ctx),
              'owner_unit': unit_state(ctx, _safe), 'containers': containers(ctx, _safe),
              'music_assistant': ma_reachability(ctx, _safe), 'camilladsp': camilla_reachability(ctx),
              'mode': 'worker' if ctx.config.worker_mode else 'legacy',
              'write_enabled': ctx.config.allow_write,
              'playback_enabled': ctx.config.allow_write and ctx.config.allow_playback}
    if ctx.config.worker_mode:
        status['worker'] = worker_reachability(ctx)
    return status


def heartbeat(ctx):
    report = recovery_status(ctx)
    return {k: report.get(k) for k in ('state', 'generation', 'receipt', 'heartbeat_age_seconds', 'state_age_seconds',
                                        'tolerance', 'guard_failure', 'notes')}


def recent_logs(ctx, args):
    source = args.get('source', 'owner')
    lines = min(args.get('lines', 50), ctx.config.max_log_lines)
    since = args.get('since')
    if since is not None and not SINCE_PATTERN.fullmatch(since):
        raise OpsError('invalid_argument', 'since must look like "10 min ago", "2h", "today" or "YYYY-MM-DD HH:MM"')
    errors_only = args.get('errors_only', False)
    if source == 'owner':
        target = ctx.config.unit
        lines_out = ctx.clients.system.unit_logs(target, lines if not errors_only else ctx.config.max_log_lines, since)
    elif source in ctx.config.log_units:
        target = source
        lines_out = ctx.clients.system.unit_logs(target, lines if not errors_only else ctx.config.max_log_lines, since)
    elif source in ctx.config.log_containers:
        target = source
        lines_out = ctx.clients.system.container_logs(target, lines if not errors_only else ctx.config.max_log_lines, since)
    else:
        raise OpsError('invalid_argument', 'unknown log source; use "owner" or a configured logs.units/logs.containers name',
                       allowed=['owner'] + ctx.config.log_units + ctx.config.log_containers)
    if errors_only:
        pattern = re.compile(r'(?i)\b(error|fail|failed|failure|fatal|critical|exception|traceback|denied|refused|'
                             r'timeout|timed out|revoked|terminal|exhausted|stall|oom|killed|xrun|underrun|clipp)')
        lines_out = [line for line in lines_out if pattern.search(line)][-lines:]
    return {'source': target, 'lines': lines_out, 'count': len(lines_out), 'redacted': True,
            'max_lines': ctx.config.max_log_lines}


def diagnose(ctx):
    """Plain-words explanation and suggested next steps built from the read-only probes.

    ``faults`` lists evidence of a problem and ``unverified`` what could not be checked. ``healthy`` needs
    a 'ready' owner and both lists empty. Every fault adds at least one next step.
    """
    status = overall_status(ctx)
    findings, steps, faults, unverified = [], [], [], []
    rec = status['recovery']
    state = rec.get('state')
    findings.append(f"Owner recovery state is '{state}': {rec.get('explanation', '')}")
    if state != 'ready':        # the 'ready' guidance ("No action needed.") is added only to a healthy result
        steps.append(rec.get('restart_guidance') or 'Inspect the owner log.')
        if state in ('unknown', 'unavailable'):
            unverified.append('owner recovery state')
        else:
            faults.append(f"owner recovery state is '{state}'")
    unit = status['owner_unit']
    if 'error' in unit:
        findings.append(f"The service manager state for {ctx.config.unit} could not be read ({_error_text(unit['error'])}).")
        unverified.append(f'service manager state of {ctx.config.unit}')
    elif not unit.get('ActiveState'):
        findings.append(f'The service manager did not report an ActiveState for {ctx.config.unit}.')
        unverified.append(f'service manager state of {ctx.config.unit}')
    else:
        active = unit['ActiveState']
        findings.append(f"Service manager reports {ctx.config.unit} as {active}/{unit.get('SubState')}"
                        f" (restarts: {unit.get('NRestarts', '?')}).")
        if active == 'active' and state in ('terminal', 'exhausted', 'stopped'):
            findings.append('The unit is active but the recovery record says the generation closed; the record may be '
                            'from an earlier invocation. Re-check in a few seconds.')
        if active in ('inactive', 'failed') and state == 'backoff':
            findings.append('The recovery record says backoff but the unit is not running; the owner exited during '
                            'a retry wait. Treat as stopped and use the sanctioned start once the cause is understood.')
        if active == 'active' and state == 'waiting_for_dhcp':
            findings.append('The owner is waiting for a DHCP lease (router/DHCP outage) and keeps retrying by itself.')
            steps.append('Check the router/DHCP server and the carrier link; do not restart the owner.')
        if active in ('inactive', 'failed') and state == 'waiting_for_dhcp':
            findings.append('The recovery record says waiting_for_dhcp but the unit is not running; the owner exited '
                            'while waiting for DHCP. Treat as stopped and use the sanctioned start once the '
                            'router/DHCP server is back.')
        if active not in ('active', 'reloading'):
            faults.append(f'{ctx.config.unit} is {active}')
            if active in ('activating', 'deactivating'):
                steps.append(f'{ctx.config.unit} is changing state: wait, then run diagnose again. If it stays '
                             f'{active}, read the owner log.')
            else:
                steps.append(f'Read the owner log to see why {ctx.config.unit} is {active}; use the sanctioned start '
                             'only once the cause is understood.')
    age = rec.get('heartbeat_age_seconds')
    tolerance = (rec.get('tolerance') or {}).get('effective_seconds')
    if state in ('starting', 'ready') and isinstance(age, (int, float)):
        if not isinstance(tolerance, (int, float)):
            findings.append(f'Guard heartbeat is {age:.1f} s old, but the tolerance setting of this process is invalid, '
                            'so its freshness cannot be judged.')
            unverified.append('guard heartbeat freshness')
        elif age > tolerance:
            findings.append(f'Guard heartbeat is {age:.1f} s old, beyond the {tolerance:g} s tolerance: the guard may be '
                            'stalled (host memory/CPU/IO pressure). The owner unit may use a larger tolerance than '
                            'this process sees.')
            steps.append('Check host pressure (memory, CPU, IO) and the owner log; the owner handles stalls itself. '
                         'The owner unit may use a larger tolerance than this process sees: compare its Environment=.')
            faults.append(f'guard heartbeat is stale ({age:.1f} s old)')
        else:
            findings.append(f'Guard heartbeat is fresh ({age:.1f} s old).')
    if rec.get('guard_failure'):
        failure = rec['guard_failure']
        findings.append(f"Last guard failure: {failure.get('kind')}.")
    cont = status['containers']
    if cont.get('containers') is None:
        findings.append(f"Container states could not be read ({_error_text(cont['error'])}).")
        unverified.append('container states')
    else:
        found = [c for c in cont['containers'] if isinstance(c, dict)]
        # Docker also reports paused and restarting containers as running; the status tells them apart.
        restarting = [_container_name(c) for c in found if c.get('restarting') or c.get('status') == 'restarting']
        down = [_container_name(c) for c in found
                if not c.get('running') or c.get('status') not in (None, 'running', 'restarting')]
        unhealthy = [_container_name(c) for c in found if c.get('health') == 'unhealthy']
        oom = [_container_name(c) for c in found if c.get('oom_killed')]
        if not found:
            findings.append('No stack containers were found (none labelled or configured).')
            if ctx.config.container_label or ctx.config.container_names:
                faults.append('no stack containers were found')
                steps.append('Read the owner log to see why there are no stack containers, and check containers.label / '
                             'containers.names in the ops configuration.')
        elif down:
            findings.append('Containers not running: ' + ', '.join(down) + '.')
            faults.append('containers not running: ' + ', '.join(down))
        elif not restarting:
            findings.append(f"All {len(found)} stack containers are running.")
        if restarting:
            findings.append('Containers restarting: ' + ', '.join(restarting) + '.')
            faults.append('containers restarting: ' + ', '.join(restarting))
        if unhealthy:
            findings.append('Unhealthy containers: ' + ', '.join(unhealthy) + '.')
            faults.append('unhealthy containers: ' + ', '.join(unhealthy))
        if oom:
            findings.append('Containers killed for memory: ' + ', '.join(oom) + '.')
            faults.append('containers killed for memory: ' + ', '.join(oom))
            steps.append('Investigate host memory pressure before restarting anything.')
        if down and state in ('ready', 'starting'):
            steps.append('Containers are owned by the supervisor: do not start/stop them directly; '
                         'let the owner recover or use the sanctioned restart once.')
        elif down:
            steps.append('Containers are owned by the supervisor: leave them to it and follow the owner recovery guidance.')
        if restarting or unhealthy:
            steps.append('Read the container logs and the owner log to see why these containers are restarting or '
                         'unhealthy: ' + ', '.join(dict.fromkeys(restarting + unhealthy)) + '. Leave the containers to '
                         'the supervisor.')
    ma = status['music_assistant']
    findings.append('Music Assistant is reachable.' if ma['reachable'] else
                    f"Music Assistant is not reachable ({_error_text(ma['error'])}).")
    if not ma['reachable']:
        faults.append('Music Assistant is not reachable')
        steps.append('Check that the Music Assistant server is up and that music_assistant.url / '
                     'music_assistant.token_file in the ops configuration are right.')
    dsp = status['camilladsp']
    worker_mode = ctx.config.worker_mode
    if worker_mode:
        worker = status['worker']
        if worker['reachable']:
            seen = worker['status'] if isinstance(worker['status'], dict) else {}
            readiness = seen.get('readiness')
            findings.append(f"The device worker answers through the dashboard (state {seen.get('state')}, "
                            f"readiness {seen.get('readiness')}). The CamillaDSP websocket is private by design in "
                            'worker mode and is not probed.')
            if not isinstance(readiness, str) or readiness not in (*WORKER_READY, *WORKER_NOT_READY):
                findings.append('The device worker reported no known readiness, so it cannot be judged.')
                unverified.append('device worker readiness')
            elif readiness in WORKER_NOT_READY:
                faults.append(f'device worker readiness is {readiness}')
                steps.append(WORKER_NOT_READY[readiness])
            if seen.get('device_mode') == 'file':
                findings.append('The device worker is in file mode: it makes no sound. That is a configuration choice, '
                                'not a fault.')
                steps.append('File mode makes no sound. If sound is expected, check the device mode in the owner '
                             'configuration.')
        else:
            findings.append(f"The device worker did not answer through the dashboard ({_error_text(worker['error'])}).")
            faults.append('the device worker did not answer')
            steps.append('Check that the dashboard and the audio worker containers are running and that '
                         'worker.url / worker.token_file in the ops configuration are right.')
    elif dsp['reachable']:
        processing = dsp['processing_state']
        findings.append(f'CamillaDSP is reachable; processing state {processing}.')
        if processing == 'Paused':
            findings.append('CamillaDSP is paused because its input is silent; that is normal when nothing plays.')
        elif processing == 'Stalled':
            findings.append('CamillaDSP is stalled: it gets no data from its input. That is normal if no source is '
                            'open, and a fault if music should be playing.')
            unverified.append('CamillaDSP processing (Stalled)')
        elif processing == 'Inactive':
            faults.append('CamillaDSP is not processing (Inactive)')
            steps.append('CamillaDSP is not processing; check the capture/playback devices and the owner log.')
        elif processing not in ('Running', 'Starting'):
            findings.append('CamillaDSP reported no known processing state, so it cannot be judged.')
            unverified.append('CamillaDSP state')
    else:
        findings.append(f"CamillaDSP websocket is not reachable ({_error_text(dsp['error'])}). In isolated deployments "
                        'the raw websocket is private by design; that alone is not a fault.')
        unverified.append('CamillaDSP state')
    healthy = state == 'ready' and not faults and not unverified
    if healthy:
        if rec.get('restart_guidance'):
            steps.insert(0, rec['restart_guidance'])
        steps.append('No fault detected. If there is still no sound, check the player volume, mute and the source.')
    elif not faults:
        steps.append('No fault was found, but these could not be checked: ' + '; '.join(unverified) + '.')
    out = {'healthy': healthy, 'faults': faults, 'unverified': unverified, 'summary': ' '.join(findings),
           'findings': findings, 'next_steps': steps, 'evidence': status}
    if worker_mode:
        out['dsp_evidence'] = 'private_by_design'
    return out
