"""The listening scenes on the ops server (stdlib only).

Worker mode: the dashboard keeps the scenes and runs all six tools, with the code behind the canonical MCP
server, so its rules hold here too: cut-only EQ, a volume that is only lowered, no start of playback.

Local mode (the configuration calls it ``legacy``): custom scenes are kept in this server's ``state_dir``. A
scene is planned on a complete worker configuration (layout, outputs, alignment, protection), and a native
CamillaDSP configuration is none. A translation would be a guess about somebody's crossover and limiter, so
``scene_preview``, ``scene_apply`` and ``scene_revert`` are refused there.
"""
from pathlib import Path

from .. import listening_scenes
from ..capability_registry import CapabilityError
from . import approval, diagnostics, worker_dsp
from .errors import OpsError

WORKER_ONLY = frozenset({'scene_preview', 'scene_apply', 'scene_revert'})
SCENES_FILE = 'listening-scenes.json'  # the name the dashboard uses in its own state directory
LOCAL_NOTE = ('Local mode only keeps scenes. Previewing, applying and reverting one needs worker mode, which has its own '
              'scenes on the dashboard.')


def require_worker(ctx, tool):
    if not ctx.config.worker_mode:
        raise OpsError('worker_not_configured', f'{tool} is not available in local mode: a scene cannot be translated '
                       'faithfully to a native CamillaDSP configuration. Use worker mode (worker.url in the ops server '
                       'configuration)', tool=tool)


# ---- worker mode ---------------------------------------------------------------------------
def _dashboard(ctx, name, args, changes=False):
    try:
        result = diagnostics._dashboard(ctx, name, args)
    except OpsError as error:
        if changes and error.details.get('cause') in ('no_reply', 'invalid_reply'):
            raise OpsError(error.code, f'{error.message}. It is unknown whether {name} was carried out: read scene_list '
                           'and dsp_get_config before another try', **{**error.details, 'outcome': 'unknown'}) from None
        raise
    # Errors inside a result carry advice too; it names tools of the canonical server.
    volume = result.get('volume')
    for error in (result.get('blocked_by'), result.get('custom_scenes_error'),
                  volume.get('error') if isinstance(volume, dict) else None):
        if isinstance(error, dict) and isinstance(error.get('requirements'), list):
            error['requirements'] = [worker_dsp.advice(text) for text in error['requirements'] if isinstance(text, str)]
    return {**result, 'mode': 'worker'}


def _change(ctx, name, args):
    """scene_apply and scene_revert: the dashboard changes the accepted configuration directly."""
    approval.worker(ctx)
    worker_dsp._direct_only(ctx, name, 'Set the values with the other dsp_* tools, or ask the user to do it on the '
                            'dashboard.')
    with ctx.exclusive():
        result = {'ok': True, **_dashboard(ctx, name, args, changes=True)}
        if not result.get('changed'):
            return result
        try:  # the dashboard does not name its proposal, which is what room_revert_correction needs
            state = approval.call(ctx, 'audio.config.get')
        except OpsError:
            state = {}
        same = state.get('revision') is not None and state.get('revision') == result.get('revision')
        result['worker_proposal_id'] = state.get('proposal_id') if same else None
        if isinstance(result.get('undo'), str):
            result['undo'] = worker_dsp.advice(result['undo'])
        return result


# ---- local mode ----------------------------------------------------------------------------
def _store(ctx):
    return listening_scenes.SceneStore(Path(ctx.config.state_dir) / SCENES_FILE)


def _local(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except CapabilityError as error:
        error.requirements = [text.replace('dashboard state directory', 'state_dir of the ops server')
                              for text in error.requirements]
        raise worker_dsp._translated(error) from None


# ---- the tools -----------------------------------------------------------------------------
def scene_list(ctx, args):
    if ctx.config.worker_mode:
        return _dashboard(ctx, 'scene_list', args)
    custom, failure = [], None
    try:
        custom = _local(_store(ctx).read)['scenes']  # an absent file or directory reads as empty; nothing is created
    except OpsError as error:  # a damaged file does not hide the built-in scenes
        failure = error.payload()
    return {'scenes': [listening_scenes.public(scene) for scene in (*listening_scenes.BUILTINS, *custom)],
            'active': None, 'revert_available': False, 'revert': None, 'custom_scenes_error': failure, 'mode': 'local',
            'note': LOCAL_NOTE}


def preview(ctx, args):
    return _dashboard(ctx, 'scene_preview', args)


def save(ctx, args):
    if ctx.config.worker_mode:
        return {'ok': True, **_dashboard(ctx, 'scene_save', args, changes=True)}
    scene = _local(listening_scenes.create, **args)
    with ctx.exclusive():
        created = _local(_store(ctx).save, scene)
    return {'ok': True, 'saved': True, 'created': created, 'scene': listening_scenes.public(scene), 'mode': 'local',
            'note': LOCAL_NOTE}


def delete(ctx, args):
    if ctx.config.worker_mode:
        return {'ok': True, **_dashboard(ctx, 'scene_delete', args, changes=True)}
    store, identifier = _store(ctx), args['id']
    if identifier not in listening_scenes.BUILTIN_IDS:  # refuse an unknown id before the lock creates state_dir
        _local(listening_scenes.find, identifier, _local(store.read)['scenes'])
    else:
        _local(store.delete, identifier)
    with ctx.exclusive():
        scene = _local(store.delete, identifier)
    return {'ok': True, 'deleted': True, 'scene': listening_scenes.public(scene), 'mode': 'local'}


def apply(ctx, args):
    return _change(ctx, 'scene_apply', args)


def revert(ctx, args):
    return _change(ctx, 'scene_revert', args)
