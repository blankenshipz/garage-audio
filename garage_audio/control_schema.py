"""Tools that ``ControlBridge`` offers on top of ``capability_registry.REGISTRY`` (stdlib only)."""
from . import playback_schedules
from .capability_registry import (APPLY_NOTE, BOUNDS, CONTROL, EQ_FILTERS, EQ_NOTE, READ, TUNE, CapabilityRegistry,
                                  ToolSpec, obj)
from .listening_scenes import MAX_DESCRIPTION, MAX_DURATION_MINUTES, MAX_NAME, SCENE_ID, VOLUME_CEILING

DIAGNOSTIC_TOOLS = (
    ToolSpec('diagnostics_analyze', 'system',
             'Find why there is no sound, in one call. Reads the device worker, DSP configuration, Music Assistant, '
             'sound cards, measurement and recovery state, and returns the root cause, the evidence and what to do. '
             'Use it first when the user says "no sound" or "playback is not working".',
             obj({'include_logs': {'type': 'boolean', 'description': 'Also look for known fault codes in recent host '
                                   'logs. Default true; needs the host service.'}}),
             READ, 'bridge:diagnostics_analyze'),
    ToolSpec('diagnostics_remediate', 'system',
             'Diagnose, apply only the known-safe fixes, then diagnose again. It can unmute, abort a measurement that '
             'blocks playback, revert a broken configuration trial and request one stack recovery. Returns before, '
             'after and every action taken or skipped.',
             obj({'dry_run': {'type': 'boolean', 'description': 'Only report what would be done. Default false.'}}),
             CONTROL, 'bridge:diagnostics_remediate',
             'Never sets a volume, starts playback, edits EQ or changes a limit. A recovery may restart the stack, '
             'only while nothing plays.'),
)

SCENE_KEY = {'type': 'string', 'pattern': f'^{SCENE_ID}$', 'description': 'A scene id from scene_list.'}
SCENE_TOOLS = (
    ToolSpec('scene_list', 'live_audio',
             'The listening scenes: built-in and custom ones with their settings, the active scene, and whether '
             'scene_revert has a snapshot to return to.', obj(), READ, 'bridge:scene_list'),
    ToolSpec('scene_preview', 'live_audio',
             'Dry run of scene_apply: the exact configuration differences, the volume ceiling, the safety checks, notes '
             'on what is limited or not used, and what would block it. Changes nothing.',
             obj({'id': SCENE_KEY}, ('id',)), READ, 'bridge:scene_preview'),
    ToolSpec('scene_save', 'live_audio',
             'Create a custom listening scene, or replace the custom scene with this id as a whole. Changes no sound. '
             'Everything except id and name is optional; without filters the scene has no correction EQ.',
             obj({'id': {**SCENE_KEY, 'description': 'Lower-case id. The id of a built-in scene is refused.'},
                  'name': {'type': 'string', 'minLength': 1, 'maxLength': MAX_NAME},
                  'description': {'type': 'string', 'minLength': 0, 'maxLength': MAX_DESCRIPTION},
                  'filters': obj({'mains': EQ_FILTERS, 'sub': EQ_FILTERS}),
                  'sub_trim_db': {'type': 'number', 'minimum': BOUNDS['sub_trim_db'][0],
                                  'maximum': BOUNDS['sub_trim_db'][1],
                                  'description': 'Highest subwoofer trim; a lower trim of the user is kept.'},
                  'max_volume_pct': {'type': 'integer', 'minimum': VOLUME_CEILING[0], 'maximum': VOLUME_CEILING[1],
                                     'description': 'scene_apply lowers a higher volume to this; it never raises one.'},
                  'duration_minutes': {'type': 'integer', 'minimum': 1, 'maximum': MAX_DURATION_MINUTES,
                                       'description': 'After this time scene_list reports the scene as expired. '
                                                      'Nothing is changed or stopped by it.'}}, ('id', 'name')),
             CONTROL, 'bridge:scene_save',
             EQ_NOTE + f'Volume ceiling {VOLUME_CEILING[0]} to {VOLUME_CEILING[1]}, duration 1 to '
             f'{MAX_DURATION_MINUTES} minutes (the play cap).'),
    ToolSpec('scene_delete', 'live_audio', 'Delete a custom listening scene for good. Changes no sound. A built-in '
             'scene is refused.', obj({'id': SCENE_KEY}, ('id',)), CONTROL, 'bridge:scene_delete'),
    ToolSpec('scene_apply', 'live_audio',
             'Apply a listening scene. It replaces the correction EQ, also a measured one, sets the subwoofer trim and '
             'lowers a volume above the ceiling of the scene. The state before it is kept for scene_revert.',
             obj({'id': SCENE_KEY}, ('id',)), TUNE, 'bridge:scene_apply',
             'Never starts playback, raises a volume or changes a limit. Applied at once with no approval step. A change '
             'of the configuration stops current playback and takes effect at the next Play; scene_revert undoes it.'),
    ToolSpec('scene_revert', 'live_audio',
             'Return to the DSP configuration from before the last scene_apply (one step). Later DSP changes are undone '
             'too. The volume is not raised again.', obj(), TUNE, 'bridge:scene_revert',
             'Never starts playback. Refused when it would change the layout, outputs, polarity or a bi-amp tweeter '
             'high-pass. ' + APPLY_NOTE),
)

RULE_KEY = {'type': 'string', 'pattern': f'^{playback_schedules.RULE_ID}$', 'description': 'A rule id from schedule_list.'}
CLOCK_TIME = {'type': 'string', 'pattern': f'^{playback_schedules.HHMM}$'}
SCHEDULE_NOTE = 'Nothing runs by itself: a rule or timer acts only when schedule_evaluate is called with apply=true. '
SCHEDULE_TOOLS = (
    ToolSpec('schedule_list', 'playback',
             'The quiet-hours rules and the stored sleep timer with the time left. schedule_evaluate tells which '
             'rules apply now.', obj(), READ, 'bridge:schedule_list'),
    ToolSpec('schedule_save', 'playback',
             'Create a quiet-hours rule, or replace the rule with this id as a whole. Changes no sound. '
             + SCHEDULE_NOTE + 'An end before the start means the next morning; that part belongs to the day '
             'on which the window starts.',
             obj({'id': {**RULE_KEY, 'description': 'Lower-case id.'},
                  'name': {'type': 'string', 'minLength': 1, 'maxLength': MAX_NAME},
                  'enabled': {'type': 'boolean', 'description': 'Default true.'},
                  'days': {'description': 'Days on which the window starts: "all" or a list.', 'anyOf': [
                      {'type': 'string', 'enum': ['all']},
                      {'type': 'array', 'minItems': 1, 'maxItems': 7, 'uniqueItems': True,
                       'items': {'type': 'string', 'enum': list(playback_schedules.DAYS)}}]},
                  'start_hhmm': {**CLOCK_TIME, 'description': 'Local start time, HH:MM, included.'},
                  'end_hhmm': {**CLOCK_TIME, 'description': 'Local end time, HH:MM, not included. Not equal to the '
                                                            'start.'},
                  'max_volume_pct': {'type': 'integer', 'minimum': VOLUME_CEILING[0], 'maximum': VOLUME_CEILING[1],
                                     'description': 'A higher volume is lowered to this; it never raises one.'},
                  'scene_id': {**SCENE_KEY, 'description': 'Listening scene to apply; an id from scene_list.'},
                  'action': {'type': 'string', 'enum': list(playback_schedules.ACTIONS),
                             'description': 'Default cap_and_scene. stop_playback stops playback and applies no scene.'}},
                 ('id', 'name', 'days', 'start_hhmm', 'end_hhmm')),
             CONTROL, 'bridge:schedule_save',
             f'Volume ceiling {VOLUME_CEILING[0]} to {VOLUME_CEILING[1]}, at most {playback_schedules.MAX_RULES} rules. '
             'A rule never starts playback, raises a volume or changes a limit.'),
    ToolSpec('schedule_delete', 'playback', 'Delete a quiet-hours rule for good. Changes no sound: a volume or scene '
             'that the rule set stays.', obj({'id': RULE_KEY}, ('id',)), CONTROL, 'bridge:schedule_delete'),
    # The access level is that of the strongest effect, a scene; the default is a dry run.
    ToolSpec('schedule_evaluate', 'playback',
             'Which rules apply now, whether the stored sleep timer has expired, and the resulting volume ceiling, scene '
             'and stop or pause. A dry run by default; apply=true carries it out and reports each action as done, '
             'unchanged or skipped with the reason. The lowest ceiling counts and a stop wins.',
             obj({'now': {'type': 'string', 'minLength': 1, 'maxLength': 64,
                          'description': 'Evaluate at this time instead of now: ISO 8601 with a UTC offset.'},
                  'apply': {'type': 'boolean', 'description': 'Carry it out. Default false.'},
                  'timezone': {'type': 'string', 'minLength': 1, 'maxLength': 64,
                               'description': 'IANA time zone of the rules. Default: the zone of the host.'}}),
             TUNE, 'bridge:schedule_evaluate',
             'Never starts playback, raises a volume or changes a limit. A scene that changes the configuration stops '
             'current playback and takes effect at the next Play. Nothing is restored when a window ends.'),
    ToolSpec('sleep_timer_set', 'playback',
             'Store a one-time sleep timer, replacing the stored one. It survives a restart. ' + SCHEDULE_NOTE
             + 'For a timer that stops playback by itself, use playback_sleep_timer_set.',
             obj({'duration_minutes': {'type': 'integer', 'minimum': 1, 'maximum': playback_schedules.MAX_TIMER_MINUTES},
                  'action': {'type': 'string', 'enum': list(playback_schedules.TIMER_ACTIONS),
                             'description': 'Default pause.'},
                  'reason': {'type': 'string', 'minLength': 1, 'maxLength': playback_schedules.MAX_REASON}},
                 ('duration_minutes',)),
             CONTROL, 'bridge:sleep_timer_set',
             f'1 to {playback_schedules.MAX_TIMER_MINUTES} minutes (the play cap, which it does not extend).'),
    ToolSpec('sleep_timer_cancel', 'playback',
             'Remove the stored sleep timer and report whether one was active. The timer of playback_sleep_timer_set '
             'is another one and stays.', obj(), CONTROL, 'bridge:sleep_timer_cancel'),
)

# ---- results of the scene and schedule tools; the registry has no place for these, the tests check them ----
_TEXT, _FLAG, _NUMBER, _OBJECT, _LIST = ({'type': t} for t in ('string', 'boolean', 'number', 'object', 'array'))
_MAYBE_NUMBER, _MAYBE_FLAG, _MAYBE_OBJECT = ({'type': [t, 'null']} for t in ('number', 'boolean', 'object'))
_TEXTS = {'type': 'array', 'items': _TEXT}


def _result(**properties):
    return obj(properties, tuple(properties))


_SCENE = _result(id=_TEXT, name=_TEXT, description=_TEXT, kind={'type': 'string', 'enum': ['builtin', 'custom']},
                 filters=_result(mains=_LIST, sub=_LIST), sub_trim_db=_MAYBE_NUMBER, max_volume_pct=_MAYBE_NUMBER,
                 duration_minutes=_MAYBE_NUMBER)
_ACTIVE = {**_result(id=_TEXT, name=_TEXT, applied_at=_NUMBER, expires_at=_MAYBE_NUMBER, expired=_FLAG,
                     max_volume_pct=_MAYBE_NUMBER, matches_configuration=_MAYBE_FLAG), 'type': ['object', 'null']}
_REVERT = {**_result(id=_TEXT, captured_at=_NUMBER, previous_scene={'type': ['string', 'null']}),
           'type': ['object', 'null']}
_SUMMARY = _result(scene={'type': ['string', 'null']}, correction=_OBJECT, sub_trim_db=_MAYBE_NUMBER)
_VOLUME = {**_result(ceiling=_NUMBER, current=_MAYBE_NUMBER, lowered_to=_MAYBE_NUMBER, error=_MAYBE_OBJECT),
           'type': ['object', 'null']}
_CHANGE = {'changed': _FLAG, 'revision': _NUMBER, 'diff': _OBJECT, 'before': _SUMMARY, 'after': _SUMMARY,
           'playback_started': _FLAG, 'physically_verified': _FLAG}
_CHANGE_EXTRA = {'playback_stopped': _FLAG, 'takes_effect': _TEXT, 'undo': _TEXT}  # only with a real change


def _change_result(**properties):
    required = {**_CHANGE, **properties}
    return obj({**required, **_CHANGE_EXTRA}, tuple(required))


SCENE_OUTPUTS = {
    'scene_list': _result(scenes={'type': 'array', 'items': _SCENE}, active=_ACTIVE, revert_available=_FLAG,
                          revert=_REVERT, custom_scenes_error=_MAYBE_OBJECT),
    'scene_preview': _result(scene=_SCENE, can_apply=_FLAG, blocked_by=_MAYBE_OBJECT, would_change=_FLAG,
                             diff=_OBJECT, before=_SUMMARY, after={**_SUMMARY, 'type': ['object', 'null']},
                             volume=_VOLUME, safety=_result(passed=_FLAG, checks=_TEXTS, problems=_TEXTS),
                             notes=_TEXTS, would_stop_playback=_FLAG, would_start_playback=_FLAG),
    'scene_save': _result(saved=_FLAG, created=_FLAG, scene=_SCENE),
    'scene_delete': _result(deleted=_FLAG, scene=_SCENE),
    'scene_apply': _change_result(scene=_SCENE, snapshot_id={'type': ['string', 'null']}, volume=_VOLUME,
                                  notes=_TEXTS),
    'scene_revert': _change_result(reverted=_FLAG, snapshot_id=_TEXT, active=_ACTIVE),
}

_MAYBE_TEXT = {'type': ['string', 'null']}
_RULE = _result(id=_TEXT, name=_TEXT, enabled=_FLAG, days=_TEXTS, start_hhmm=_TEXT, end_hhmm=_TEXT,
                max_volume_pct=_MAYBE_NUMBER, scene_id=_MAYBE_TEXT, action=_TEXT)
_TIMER = _result(duration_minutes=_NUMBER, started_at=_NUMBER, expires_at=_NUMBER, action=_TEXT, reason=_MAYBE_TEXT,
                 active=_FLAG, expired=_FLAG, remaining_seconds=_NUMBER)
_MAYBE_TIMER = {**_TIMER, 'type': ['object', 'null']}
_ACTION = _result(
    action={'type': 'string', 'enum': ['playback_stop', 'playback_pause', 'volume_cap', 'scene_apply']},
    status={'type': 'string', 'enum': ['planned', 'done', 'unchanged', 'skipped']},
    sources=_TEXTS, reason=_MAYBE_TEXT, error=_MAYBE_OBJECT)

SCHEDULE_OUTPUTS = {
    'schedule_list': _result(rules={'type': 'array', 'items': _RULE}, sleep_timer=_MAYBE_TIMER, timezone=_TEXT,
                             schedules_error=_MAYBE_OBJECT),
    'schedule_save': _result(saved=_FLAG, created=_FLAG, rule=_RULE, notes=_TEXTS),
    'schedule_delete': _result(deleted=_FLAG, rule=_RULE),
    'schedule_evaluate': _result(evaluated_at=_TEXT, timezone=_TEXT, applied=_FLAG,
                                 active_rules={'type': 'array', 'items': _RULE}, sleep_timer=_MAYBE_TIMER,
                                 sleep_timer_cleared=_FLAG, volume_ceiling_pct=_MAYBE_NUMBER, scene_id=_MAYBE_TEXT,
                                 playback_action={'type': ['string', 'null'], 'enum': ['stop', 'pause', None]},
                                 actions={'type': 'array', 'items': _ACTION}, notes=_TEXTS, playback_started=_FLAG),
    'sleep_timer_set': _result(replaced=_FLAG, sleep_timer=_TIMER),
    'sleep_timer_cancel': _result(was_active=_FLAG, removed=_MAYBE_TIMER),
}


def extend(registry):
    """A new registry with the specs of ``registry`` plus the tools above that it does not have yet."""
    specs = list(registry)
    present = {spec.name for spec in specs}
    return CapabilityRegistry([*specs, *(tool for tool in (*DIAGNOSTIC_TOOLS, *SCENE_TOOLS, *SCHEDULE_TOOLS)
                                          if tool.name not in present)])
