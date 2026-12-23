"""The guided room-tuning workflow (``garage_audio.guided_tuning``) as ops tools, in both modes (stdlib only).

The session and its profiles are in ``guided-tuning`` below this server's ``state_dir``. Every call uses the
offline adapter, as the command line does: it plays nothing, contacts nothing and leaves the live sound as it
is. The engine enforces every limit (levels, cut-only EQ, tweeter floor, limiter, a baseline before any
candidate) and locks its own directory; this module only translates arguments, errors and the next step.
"""
from pathlib import Path

from .. import guided_tuning as engine
from ..capability_registry import CapabilityError
from .backups import _ensure_private_dir
from .errors import OpsError, SafetyError

DIRECTORY = 'guided-tuning'
SLOTS = engine.SLOTS
# The operation the engine names as the next step -> the tool that does it here.
TOOLS = {'start_session': 'guided_tuning_start', 'advance_step': 'guided_tuning_next', 'set_ab_slot': 'guided_tuning_ab',
         'cancel_session': 'guided_tuning_cancel'}


def _error(error):
    """The refusal with its own code, message and requirements; a safety limit stays recognizable by type."""
    out = SafetyError(error.message) if isinstance(error, engine.SafetyError) else OpsError(error.code, error.message)
    out.code = error.code
    out.details.update(error.details)
    out.details['requirements'] = list(error.requirements)
    if isinstance(error, engine.SafetyError):
        out.details['safety_limit'] = True
    return out


def _run(ctx, function, *args, **kwargs):
    try:
        status = function(Path(ctx.config.state_dir) / DIRECTORY, *args, **kwargs)
    except CapabilityError as error:
        raise _error(error) from None
    action = status['next_action']
    # The engine names a shell command, but the command line keeps its session in another directory.
    status['next_action'] = {'tool': TOOLS[action['operation']], 'description': action['description']}
    return {**status, 'live_sound_changed': False}


def start(ctx, args):
    if Path(ctx.config.state_dir).exists():  # the engine creates a missing one, private
        _ensure_private_dir(Path(ctx.config.state_dir))
    return _run(ctx, engine.start_session, **args)


def status(ctx, args):
    return _run(ctx, engine.get_status)


def advance(ctx, args):
    return _run(ctx, engine.advance_step, args.get('input'))


def select(ctx, args):
    return _run(ctx, engine.set_ab_slot, args['slot'])


def commit(ctx, args):
    return _run(ctx, engine.commit_session, args.get('profile_name'))


def rollback(ctx, args):
    return _run(ctx, engine.rollback_session)


def cancel(ctx, args):
    return _run(ctx, engine.cancel_session)
