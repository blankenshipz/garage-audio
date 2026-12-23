"""Portable profile bundles (``garage_audio.profile_bundles``) as ops tools, in both modes (stdlib only).

They read and write the records stored in this server's ``state_dir`` and nothing else: no sound, no contact
with the dashboard or CamillaDSP. In worker mode the dashboard keeps its own scenes and snapshots, which are
not in these bundles. The engine enforces every limit and saves the previous files before a change; this
module only translates arguments and errors, and holds the write lock of the ops server.
"""
import contextlib
from pathlib import Path

from .. import profile_bundles as engine
from .errors import OpsError, SafetyError

MODES, MAX_NAME = engine.MODES, engine.MAX_NAME
# Codes of the engine for a broken speaker-safety or privacy rule (docs/profile-bundles.md, "Safety rules").
SAFETY_CODES = frozenset({'eq_boost', 'trim_boost', 'headroom_weakened', 'limiter_weakened', 'tweeter_highpass_low',
                          'duration_out_of_range', 'volume_ceiling_out_of_range', 'host_specific'})


def _document(args):
    """The bundle itself. The engine also takes a path, which a client must not be able to have opened."""
    if not isinstance(args.get('bundle'), dict):
        raise OpsError('invalid_argument', 'bundle: must be an object')
    return args['bundle']


def _result(report, bundle=None):
    """The report of the engine, or its refusal with the code, message and requirements it gave."""
    if report['ok']:
        return {**report, 'live_sound_changed': False}
    error = report['error']
    # The errors in a refusal are cut after a number of them; the summary of a validation has every code.
    unsafe = error['code'] == 'bundle_invalid' and SAFETY_CODES.intersection(
        engine.validate_bundle(bundle)['safety_summary']['violations'])
    out = SafetyError(error['message']) if unsafe else OpsError(error['code'], error['message'])
    out.code = error['code']
    out.details.update(error.get('details', {}))
    out.details['requirements'] = error['requirements']
    if unsafe:
        out.details['safety_limit'] = True
    raise out


def _exclusive(ctx):
    """Keep scene_save and the like out, and refuse a ``state_dir`` that is not private.

    A missing directory has no records to protect. The lock would create it even for a bundle that is refused.
    """
    return ctx.exclusive() if Path(ctx.config.state_dir).exists() else contextlib.nullcontext()


def _counts(sections, kinds):
    return {section: {name: len(change[key]) for name, key in kinds.items()} for section, change in sections.items()}


def export_bundle(ctx, args):
    return _result(engine.export_bundle(Path(ctx.config.state_dir), args.get('bundle_name')))


def validate_bundle(ctx, args):
    """An invalid bundle is a result here, not a refusal: ``valid`` is false and ``errors`` says why."""
    report = engine.validate_bundle(_document(args))
    return {**report, 'valid': report['ok'], 'live_sound_changed': False}


def diff_bundle(ctx, args):
    bundle, mode = _document(args), args.get('mode', 'merge')
    if mode not in MODES:
        raise OpsError('invalid_argument', f'mode: must be one of {list(MODES)}')
    result = _result(engine.diff_bundle(Path(ctx.config.state_dir), bundle), bundle)
    # The engine compares for both modes at once; only replace deletes what the bundle does not have.
    kinds = {'added': 'added', 'updated': 'updated', 'unchanged': 'unchanged', 'removed': 'removed_if_replace'}
    counts = _counts(result['sections'], kinds)
    if mode == 'merge':
        for count in counts.values():
            count['removed'] = 0
    return {**result, 'mode': mode, 'would_apply': counts}


def import_bundle(ctx, args):
    bundle = _document(args)
    with _exclusive(ctx):
        report = engine.import_bundle(Path(ctx.config.state_dir), bundle, args.get('mode', 'merge'))
    result = _result(report, bundle)
    return {**result, 'applied': _counts(result['changes'], {kind: kind for kind in (
        'added', 'updated', 'unchanged', 'removed')})}


def rollback_bundle(ctx, args):
    with _exclusive(ctx):
        report = engine.rollback_import(Path(ctx.config.state_dir), args['backup_id'])
    return _result(report)
