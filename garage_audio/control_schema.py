"""Tools that ``ControlBridge`` offers on top of ``capability_registry.REGISTRY`` (stdlib only)."""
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

# ---- results of the scene tools; the registry has no place for these, the tests check them ----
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


def extend(registry):
    """A new registry with the specs of ``registry`` plus the tools above that it does not have yet."""
    specs = list(registry)
    present = {spec.name for spec in specs}
    return CapabilityRegistry([*specs, *(tool for tool in (*DIAGNOSTIC_TOOLS, *SCENE_TOOLS)
                                          if tool.name not in present)])
