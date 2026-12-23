"""Source routing rules, fleet sync planning and the audit report as ops tools, in both modes (stdlib only).

Like bundles.py, they use the records in this server's ``state_dir`` and nothing else: no sound, no contact with
the dashboard, CamillaDSP or a fleet target. The engines (``source_routing``, ``fleet_profiles``, ``audit_report``)
enforce every limit; this module translates arguments and errors, and holds the write lock of the ops server.
"""
import contextlib
from datetime import datetime
from pathlib import Path

from .. import audit_report, fleet_profiles, playback_schedules, source_routing
from ..capability_registry import CapabilityError
from . import bundles
from .errors import OpsError, SafetyError

# Engine limits of the actions of a rule. A value outside one is a safety refusal, not only a malformed rule.
RULE_LIMITS = {'max_volume_pct': source_routing.VOLUME_PCT, 'default_volume_pct': source_routing.VOLUME_PCT,
               'max_play_minutes': source_routing.PLAY_MINUTES, 'cut_only_trim_db': source_routing.TRIM_DB}
NEVER_SYNCED = 'never_synced'
MAX_HISTORY = fleet_profiles.DEFAULT_MAX_EVENTS
SILENT = {'playback_started': False, 'live_sound_changed': False}


def _state(ctx):
    return Path(ctx.config.state_dir)


def _invalid(message):
    return OpsError('invalid_argument', message)


def _unsafe(code, message, limits):
    """A SafetyError that keeps the code of the engine, as in bundles.py."""
    error = SafetyError(message, safety_limit=True, limits=limits)
    error.code = code
    return error


# ---- source routing ------------------------------------------------------------------------
@contextlib.contextmanager
def _routing(actions=None):
    """Translate the refusals of the routing engine. ``actions`` are the ones the caller wants to store."""
    try:
        yield
    except (source_routing.RoutingError, source_routing.RuleNotFound, OSError) as error:
        payload = source_routing.error_payload(error)
        broken = {field: list(limits) for field, limits in RULE_LIMITS.items()
                  if (actions or {}).get(field) is not None and not limits[0] <= actions[field] <= limits[1]}
        if broken and payload['code'] == 'invalid_rule':
            raise _unsafe(payload['code'], payload['message'], broken) from None
        raise OpsError(payload['code'], payload['message']) from None


def _scene_warnings(ctx, rules):
    """None in worker mode: the dashboard keeps the scenes there, so this server cannot tell which exist."""
    return None if ctx.config.worker_mode else source_routing.scene_warnings(_state(ctx), rules)


def rules_list(ctx, args):
    state = _state(ctx)
    with _routing():
        rules = source_routing.list_rules(state)
        return {'ok': True, 'rule_count': len(rules), 'rules': rules, 'templates': source_routing.list_templates(),
                'conflicts': source_routing.detect_conflicts(state), 'scene_warnings': _scene_warnings(ctx, rules),
                'live_sound_changed': False}


def rule_save(ctx, args):
    if ('rule' in args) == ('template' in args):
        raise _invalid('give either rule or template')
    if 'overrides' in args and 'template' not in args:
        raise _invalid('overrides: only with template')
    state, given = _state(ctx), args.get('rule', args.get('overrides', {}))
    with _routing(given.get('actions')):
        # Checked before the lock, which writes a file.
        rule = (source_routing.validate_rule(given) if 'rule' in args else
                source_routing.from_template(args['template'], given))
        with bundles._exclusive(ctx):
            previous = source_routing.get_rule(state, rule['id'])
            saved = source_routing.upsert_rule(state, rule)
        return {'ok': True, 'created': previous is None, 'rule': saved, 'previous': previous,
                'conflicts': source_routing.detect_conflicts(state), 'scene_warnings': _scene_warnings(ctx, [saved]),
                'live_sound_changed': False}


def rule_delete(ctx, args):
    with _routing(), bundles._exclusive(ctx):
        return {'ok': True, 'deleted': source_routing.delete_rule(_state(ctx), args['rule_id']),
                'live_sound_changed': False}


def _moment(ctx, args):
    """The wall-clock datetime to evaluate: ``now``, or the present, in ``timezone`` or that of this server.

    ``now`` without a UTC offset is a wall-clock time already.
    """
    now, zone = args.get('now'), args.get('timezone')
    try:
        present = playback_schedules.local_time(ctx.clock(), zone)  # also refuses an unknown zone
        if now is None:
            return present.replace(tzinfo=None)
        try:
            if 'T' not in now:  # a date alone is not a moment
                raise ValueError('no time')
            wall_clock = datetime.fromisoformat(now)
        except ValueError:
            raise _invalid('now: must be an ISO 8601 date and time, such as 2026-01-05T22:30:00+01:00') from None
        if wall_clock.utcoffset() is None:
            return wall_clock
        return playback_schedules.local_time(now, zone).replace(tzinfo=None)
    except CapabilityError as error:
        raise OpsError(error.code, error.message, requirements=error.requirements) from None


def simulate(ctx, args):
    """A dry run. The engine only reads the rules; nothing here can start playback."""
    matrix = args.get('matrix', False)
    if 'now' in args and ('time' in args or 'day' in args):
        raise _invalid('now: cannot be combined with time or day')
    if matrix:
        if 'time' in args:
            raise _invalid('time: with matrix, use times')
        if 'source' in args and 'sources' in args:
            raise _invalid('give either source or sources')
    elif 'source' not in args:
        raise _invalid('source: is required without matrix')
    elif 'sources' in args or 'times' in args:
        raise _invalid('sources and times: only with matrix')
    moment = _moment(ctx, args)
    day = args.get('day', source_routing.DAYS[moment.weekday()])
    with _routing():
        if matrix:
            sources = [args['source']] if 'source' in args else args.get('sources')
            # A given moment is one column; without one the engine has its default times.
            times = args.get('times', [f'{moment:%H:%M}'] if 'now' in args else None)
            result = source_routing.simulate_matrix(_state(ctx), sources, times, day)
        else:
            result = source_routing.evaluate_source(_state(ctx), args['source'],
                                                    args.get('time', f'{moment:%H:%M}'), day)
    return {'ok': True, 'mode': 'matrix' if matrix else 'single', 'timezone': args.get('timezone', 'server local time'),
            **result, 'dry_run': True, **SILENT}


# ---- fleet ---------------------------------------------------------------------------------
@contextlib.contextmanager
def _fleet(code):
    """Translate the refusals of the fleet engine, which have no code of their own. No message has a path."""
    try:
        yield
    except fleet_profiles.TargetNotFound as error:
        raise OpsError('target_not_found', str(error)) from None
    except fleet_profiles.FleetProfileError as error:
        raise OpsError(code, str(error)) from None
    except OSError:
        raise OpsError('storage_failed', 'The private fleet registry cannot be used. The state directory and the file '
                       'must belong to this user, be private and not be links') from None


def _store(ctx):
    """The registry, after one read, so that a damaged file is not reported as a bad argument."""
    store = fleet_profiles.FleetStore(_state(ctx), clock=ctx.clock)
    with _fleet('registry_unreadable'):
        store.load()
    return store


def targets_list(ctx, args):
    if 'history_limit' in args and not args.get('include_history'):
        raise _invalid('history_limit: only with include_history')
    store = _store(ctx)
    with _fleet('invalid_argument'):
        listed = store.list_targets(args.get('tag'))
        events = store.list_sync_history(limit=fleet_profiles.MAX_EVENTS_LIMIT)['events']  # newest first
    latest = {}
    for event in events:
        latest.setdefault(event['target_id'], event)
    targets = [{**target, 'sync_status': latest.get(target['target_id'], {}).get('status', NEVER_SYNCED),
                'last_sync': latest.get(target['target_id'])} for target in listed['targets']]
    result = {'ok': True, **listed, 'targets': targets, 'live_sound_changed': False}
    if args.get('include_history'):
        if 'tag' in args:  # without a tag the log also has the entries of deleted targets
            shown = {target['target_id'] for target in targets}
            events = [event for event in events if event['target_id'] in shown]
        result['history'] = {'total': len(events),
                             'events': events[:args.get('history_limit', fleet_profiles.DEFAULT_HISTORY_LIMIT)]}
    return result


def target_upsert(ctx, args):
    target, lowest = args['target'], fleet_profiles.TWEETER_FLOOR_HZ[0]
    floor = target.get('tweeter_hpf_floor_hz')
    if floor is not None and floor < lowest:
        raise _unsafe('invalid_target', f'tweeter_hpf_floor_hz must be null or at least {lowest:g} Hz, the lowest '
                      'tweeter high-pass this system allows', {'tweeter_hpf_floor_hz': list(fleet_profiles.TWEETER_FLOOR_HZ)})
    with bundles._exclusive(ctx):
        store = _store(ctx)
        with _fleet('invalid_target'):
            created = all(old['target_id'] != target['target_id'] for old in store.load()['targets'])
            saved = store.upsert_target(target)
    return {'ok': True, 'created': created, 'target': saved, 'live_sound_changed': False}


def sync_plan(ctx, args):
    """A bundle that breaks a rule is refused like in bundle_diff; the verdicts are those of the engine."""
    bundle, store = bundles._document(args), _store(ctx)
    with _fleet('invalid_argument'):
        plan = store.plan_bundle_sync(bundle, args.get('target_ids'))
    if not plan['ok']:
        errors = plan['bundle_validation']['errors']
        bundles._result({'ok': False, 'error': {
            'code': 'bundle_invalid', 'details': {'errors': errors},
            'message': f"The bundle is refused: {errors[0]['path'] or 'bundle'}: {errors[0]['message']}",
            'requirements': ['Read the errors of bundle_validate; nothing was changed']}}, bundle)
    return {**plan, 'dry_run': True, 'live_sound_changed': False}


# ---- audit report --------------------------------------------------------------------------
def audit_generate(ctx, args):
    """The report as a result, never as a file. Status, score and counts always cover the whole audit."""
    only, markdown = args.get('domains'), args.get('include_markdown', False)
    if only is not None and markdown:
        raise _invalid('include_markdown: the Markdown has every domain; leave domains out')
    try:
        report = audit_report.generate_audit_report(_state(ctx), include_markdown=markdown)
    except OSError:
        raise OpsError('storage_failed', 'The state directory cannot be read') from None
    sanitization = report['domains']['sanitization']
    if only is not None:
        report['domains'] = {name: section for name, section in report['domains'].items() if name in only}
        report['findings'] = [finding for finding in report['findings'] if finding['domain'] in only]
    return {'ok': True, 'share_safe': sanitization['share_safe'],
            'redactions_applied': sanitization['redactions_applied'], 'domain_filter': only, **report,
            'live_sound_changed': False}
